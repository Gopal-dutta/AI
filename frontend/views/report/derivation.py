"""frontend/views/report/derivation.py — the Policy derivation panel (surveyor only, VIEW ONLY).

Under POLICY_ENGINE=v2 the prefetch writes `_policy_derivation`: the whole
claim-to-policy derivation the backend already decided, plus an id index. This
panel READS that JSON and presents it. It never creates, completes, re-orders
or second-guesses it: no derivation, classification, selection, excess or Sum
Insured choice, limit engagement or coverage / admissibility logic lives here.
Every status is printed exactly as stored; the id index supplies DISPLAY labels
only; an unknown id is shown as the id. Nothing here contacts the backend,
writes to the field map or offers a control that would select anything —
surveyor selections stay in the existing candidate panels.

Pure part: `parse_policy_derivation`, `label_for`, `build_derivation_view`,
`view_lines` (deterministic, never mutate their input). Render part: `render`.
"""
from __future__ import annotations

import copy
import html
import json
from typing import Any, Dict, List, Optional

import streamlit as st

PANEL_TITLE = "Policy derivation — surveyor only"
UNREADABLE = "Derivation data could not be read"
UNAVAILABLE = "Policy derivation unavailable"


# ── pure: parse ──────────────────────────────────────────────────────────────
def parse_policy_derivation(raw: Any) -> Dict[str, Any]:
    """-> {"state": absent | unreadable | failed | ok, "error": str, "blob": dict|None}.
    absent is the normal v1 state; failed is the engine's own fail-closed record."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {"state": "absent", "error": "", "blob": None}
    try:
        blob = json.loads(raw) if isinstance(raw, str) else copy.deepcopy(raw)
    except (TypeError, ValueError):
        return {"state": "unreadable", "error": "", "blob": None}
    if not isinstance(blob, dict):
        return {"state": "unreadable", "error": "", "blob": None}
    if "error" in blob:
        return {"state": "failed", "error": " ".join(str(blob.get("error") or "").split()), "blob": blob}
    if not isinstance(blob.get("derivation"), dict):
        return {"state": "unreadable", "error": "", "blob": None}
    return {"state": "ok", "error": "", "blob": blob}


def label_for(ids: Any, rid: Any) -> Optional[str]:
    """The index's own label for an id, or None (the caller shows the id itself — never a guess)."""
    ent = ids.get(str(rid)) if isinstance(ids, dict) else None
    lab = ent.get("label") if isinstance(ent, dict) else None
    return str(lab) if lab not in (None, "") else None


# ── pure: view model ─────────────────────────────────────────────────────────
def _ref(ids: dict, rid: Any) -> Dict[str, Any]:
    ent = ids.get(str(rid)) if isinstance(ids, dict) else None
    out = {"id": str(rid), "label": label_for(ids, rid)}
    if isinstance(ent, dict):
        out["raw"] = ent.get("raw")
        out["detail"] = {k: v for k, v in ent.items() if k not in ("label", "raw") and v not in (None, "", [])}
    return out


def _lst(x: Any) -> list:
    return x if isinstance(x, list) else []


def _trail(d: Any) -> Dict[str, Any]:
    """A DerivationInfo, every non-empty key kept verbatim (reason codes, policy / claim /
    relation / mapping ids, inputs, missing, notes, method, status, confidence)."""
    return {k: v for k, v in d.items() if v not in (None, "", [], {})} if isinstance(d, dict) else {}


def _pick(rec: dict, keys) -> Dict[str, Any]:
    return {k: rec.get(k) for k in keys if rec.get(k) not in (None, "", [], {})}


def _excess(ids: dict, e: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(e, dict):
        return None
    out = _pick(e, ("status", "missing_fact", "reason_code", "why"))
    out["selected"] = _ref(ids, e["vid"]) if e.get("vid") else None
    out["section"] = _ref(ids, e["sid"]) if e.get("sid") else None
    out["candidates"] = [_ref(ids, c) for c in _lst(e.get("candidates"))]
    out["computation"] = _trail(e.get("computation"))
    out["rejected"] = [dict(_pick(r, ("reason_code", "why")), ref=_ref(ids, r.get("ref")))
                       for r in _lst(e.get("rejected")) if isinstance(r, dict)]
    out["trail"] = _trail(e.get("derivation"))
    return out


def _derivation_view(d: dict, ids: dict) -> Dict[str, Any]:
    ov = d.get("operative_value") if isinstance(d.get("operative_value"), dict) else {}
    recs = lambda key: [r for r in _lst(d.get(key)) if isinstance(r, dict)]     # noqa: E731
    v = {
        "coverage_status": d.get("coverage_status"),
        "claim_admissibility": d.get("claim_admissibility"),
        "confidence": d.get("confidence"),
        "operative": dict(_pick(ov, ("status", "reason_code", "why", "missing_fact")),
                          values=[_ref(ids, x) for x in _lst(ov.get("vids"))], trail=_trail(ov.get("derivation"))),
        "applicable_sections": [dict(_pick(s, ("interest", "role")), section=_ref(ids, s.get("sid")))
                                for s in recs("applicable_sections")],
        "section_decisions": [dict(_pick(s, ("engaged", "coverage", "role", "reason_code", "why")),
                                   section=_ref(ids, s.get("sid")), trail=_trail(s.get("derivation")))
                              for s in recs("section_decisions")],
        "subjects": [dict(_pick(s, ("subject", "status", "interest", "description", "event_id", "reason_code", "why")),
                          values=[_ref(ids, x) for x in _lst(s.get("vids"))],
                          sections=[_ref(ids, x) for x in _lst(s.get("sids"))], trail=_trail(s.get("derivation")))
                     for s in recs("subject_values")],
        "limits": [dict(_pick(s, ("state", "limit_kind", "relationship", "trigger", "amount", "raw", "reason_code",
                                  "why")),
                        limit=_ref(ids, s.get("vid")), currency=_trail(s.get("currency")), scope=_trail(s.get("scope")),
                        trail=_trail(s.get("derivation")))
                   for s in recs("sublimits")],
        "excess": _excess(ids, d.get("excess")),
        "excesses": [x for x in (_excess(ids, e) for e in _lst(d.get("excesses"))) if x],
        "addons": [dict(_pick(a, ("state", "reason_code", "why")), provision=_ref(ids, a.get("pid")),
                        dims=dict(a.get("dims") or {}) if isinstance(a.get("dims"), dict) else {},
                        trail=_trail(a.get("derivation")))
                   for a in recs("addons")],
        "exclusions": [dict(_pick(x, ("engagement", "effect", "reason_code", "why")), present=x.get("present"),
                            provision=_ref(ids, x.get("pid")), trail=_trail(x.get("derivation")))
                       for x in recs("exclusions")],
        "warranties": [dict(_pick(w, ("applicable", "compliance", "provision_type", "reason_code", "why")),
                            present=w.get("present"), consequence_known=w.get("consequence_known"),
                            provision=_ref(ids, w.get("pid")),
                            evidence=[_ref(ids, x) for x in _lst(w.get("evidence_ids"))],
                            trail=_trail(w.get("derivation")))
                       for w in recs("warranties")],
        "missing": [dict(_pick(m, ("fact", "resolves", "reason_code")), ids=[_ref(ids, x) for x in _lst(m.get("ids"))])
                    for m in recs("missing_information")],
        "trigger": [dict(step=t.get("step"), value=t.get("value"), origin=_trail(t.get("origin")),
                         trail=_trail(t.get("derivation")))
                    for t in recs("trigger_graph")],
        "admissibility_inputs": [dict(_pick(a, ("check", "outcome", "reason_code", "why")),
                                      ids=[_ref(ids, x) for x in _lst(a.get("ids"))])
                                 for a in recs("admissibility_inputs")],
        "findings": [dict(_pick(f, ("reason_code", "why")), ids=[_ref(ids, x) for x in _lst(f.get("ids"))])
                     for f in recs("findings")],
        "roles": [dict(_pick(r, ("role", "reason_code", "why")), value=_ref(ids, r.get("vid")))
                  for r in recs("derivation_roles")],
        "valuation": _trail(d.get("valuation")),
        "participation": _trail(d.get("participation")),
        "claim_value_ids": list(_lst(d.get("claim_value_ids"))),
        "events": [],
    }
    for e in recs("events"):
        sub = e.get("derivation") if isinstance(e.get("derivation"), dict) else {}
        v["events"].append({"event_id": e.get("event_id"), "event_type": e.get("event_type"),
                            "relations": list(_lst(e.get("relations"))), "view": _derivation_view(sub, ids)})
    return v


def build_derivation_view(raw: Any) -> Dict[str, Any]:
    """The presentation model of `_policy_derivation`. Pure; the input is never modified."""
    p = parse_policy_derivation(raw)
    if p["state"] != "ok":
        return {"state": p["state"], "error": p["error"]}
    blob = p["blob"]
    ids = blob.get("ids") if isinstance(blob.get("ids"), dict) else {}
    view = _derivation_view(blob["derivation"], ids)
    view.update(state="ok", error="", stage=blob.get("stage"), engine=blob.get("engine"),
                blob_coverage_status=blob.get("coverage_status"), blob_claim_admissibility=blob.get("claim_admissibility"),
                conversion=blob.get("conversion") if isinstance(blob.get("conversion"), dict) else {},
                claim_key=blob.get("claim_key"), loss_date=blob.get("loss_date"), raw=blob)
    return view


# ── pure: text lines (markdown) ──────────────────────────────────────────────
def _e(x: Any) -> str:
    return html.escape(str(x if x is not None else ""))


def _val(x: Any) -> str:
    """A stored value as text, verbatim (a list / object is shown as its compact JSON)."""
    if isinstance(x, (dict, list)):
        return json.dumps(x, ensure_ascii=False, sort_keys=True)
    return "" if x is None else str(x)


def _r(ref: Dict[str, Any]) -> str:
    lab = ref.get("label")
    raw = ref.get("raw")
    s = ("**%s** `%s`" % (_e(lab), _e(ref["id"]))) if lab else "`%s`" % _e(ref["id"])
    return s + (" — %s" % _e(raw) if raw not in (None, "") else "")


def confidence_text(c: Any) -> str:
    """The STORED confidence; medium visibly reads as confirmation required (plan §17 Q9)."""
    if c in (None, ""):
        return "not stated"
    return "medium — confirmation required" if c == "medium" else str(c)


def _why(rec: Dict[str, Any]) -> List[str]:
    out = []
    if rec.get("reason_code"):
        out.append("reason `%s`" % _e(rec["reason_code"]))
    if rec.get("why"):
        out.append(_e(rec["why"]))
    return out


def _trail_text(t: Dict[str, Any]) -> str:
    return "; ".join("%s: %s" % (k, _e(_val(v))) for k, v in sorted(t.items()))


def _item(head: str, parts: List[str], trail: Optional[Dict[str, Any]] = None) -> List[str]:
    lines = ["- " + head + ("  \n  " + " · ".join(p for p in parts if p) if any(parts) else "")]
    if trail:
        lines.append("  <small>%s</small>" % _trail_text(trail))
    return lines


def view_lines(v: Dict[str, Any]) -> Dict[str, List[str]]:
    """{group title: markdown lines} for one derivation view (or one event's view), in the
    panel's order. Empty groups are omitted; a record is never dropped from a group."""
    g: Dict[str, List[str]] = {}
    ov = v["operative"]
    lines = ["Status: `%s`" % _e(ov.get("status") or "not stated")]
    for ref in ov["values"]:
        lines.append("- " + _r(ref))
    lines += ["  \n".join(_why(ov))] if _why(ov) else []
    if ov.get("missing_fact"):
        lines.append("Missing fact: %s" % _e(ov["missing_fact"]))
    if ov.get("trail"):
        lines.append("<small>%s</small>" % _trail_text(ov["trail"]))
    g["Operative insured value"] = lines
    sec = []
    for s in v["applicable_sections"]:
        sec += _item(_r(s["section"]), ["interest `%s`" % _e(s["interest"]) if s.get("interest") else "",
                                        "role `%s`" % _e(s["role"]) if s.get("role") else ""])
    for s in v["section_decisions"]:
        sec += _item(_r(s["section"]), ["engaged `%s`" % _e(s.get("engaged")),
                                        "coverage `%s`" % _e(s["coverage"]) if s.get("coverage") else "",
                                        "role `%s`" % _e(s["role"]) if s.get("role") else ""] + _why(s), s["trail"])
    for s in v["subjects"]:
        sec += _item("Subject `%s`%s" % (_e(s.get("subject")), " — %s" % _e(s["description"]) if s.get("description")
                                         else ""),
                     ["mapping `%s`" % _e(s.get("status")),
                      "event `%s`" % _e(s["event_id"]) if s.get("event_id") else "",
                      "values: " + ", ".join(_r(x) for x in s["values"]) if s["values"] else "",
                      "sections: " + ", ".join(_r(x) for x in s["sections"]) if s["sections"] else ""] + _why(s),
                     s["trail"])
    for a in v["admissibility_inputs"]:
        sec += _item("Admissibility check `%s`: `%s`" % (_e(a.get("check")), _e(a.get("outcome"))),
                     _why(a) + (["ids: " + ", ".join(_r(x) for x in a["ids"])] if a["ids"] else []))
    if sec:
        g["Sections and subjects"] = sec
    lim = []
    for s in v["limits"]:
        cur = s["currency"].get("code") if s["currency"] else None
        lim += _item(_r(s["limit"]), ["state `%s`" % _e(s.get("state")),
                                      "kind `%s`" % _e(s["limit_kind"]) if s.get("limit_kind") else "",
                                      "relationship `%s`" % _e(s["relationship"]) if s.get("relationship") else "",
                                      "trigger %s" % _e(s["trigger"]) if s.get("trigger") else "",
                                      "amount %s%s" % (_e(_val(s["amount"])), " %s" % _e(cur) if cur else "")
                                      if s.get("amount") is not None else "",
                                      "printed %s" % _e(s["raw"]) if s.get("raw") else "",
                                      "scope %s" % _e(_val(s["scope"])) if s["scope"] else ""] + _why(s), s["trail"])
    if lim:
        g["Applicable limits / sub-limits"] = lim
    exc = []
    for tag, e in [("Excess decision", v["excess"])] + [("Excess decision (part)", x) for x in v["excesses"]]:
        if not e:
            continue
        exc += _item("%s: `%s`" % (tag, _e(e.get("status") or "not stated")),
                     ["selected " + _r(e["selected"]) if e["selected"] else "",
                      "section " + _r(e["section"]) if e["section"] else "",
                      "missing fact: %s" % _e(e["missing_fact"]) if e.get("missing_fact") else ""] + _why(e),
                     e["trail"])
        exc += ["  - candidate " + _r(c) for c in e["candidates"]]
        exc += ["  - rejected " + _r(r["ref"]) + (" · " + " · ".join(_why(r)) if _why(r) else "") for r in e["rejected"]]
        if e["computation"]:
            exc.append("  - computation <small>%s</small>" % _trail_text(e["computation"]))
    if exc:
        g["Excess"] = exc
    add = []
    for a in v["addons"]:
        dims = ", ".join("%s `%s`" % (_e(k), _e(a["dims"][k])) for k in
                         [k for k in ("granted", "triggered", "incurred", "claimed", "supported", "assessed")
                          if k in a["dims"]] + sorted(k for k in a["dims"] if k not in
                                                      ("granted", "triggered", "incurred", "claimed", "supported",
                                                       "assessed")))
        add += _item(_r(a["provision"]), ["state `%s`" % _e(a.get("state")), dims] + _why(a), a["trail"])
    if add:
        g["Add-on covers"] = add
    exl = []
    for x in v["exclusions"]:
        exl += _item(_r(x["provision"]), ["present `%s`" % _e(x.get("present")),
                                          "engagement `%s`" % _e(x.get("engagement")),
                                          "effect `%s`" % _e(x.get("effect"))] + _why(x), x["trail"])
    if exl:
        g["Exclusions"] = exl
    war = []
    for w in v["warranties"]:
        war += _item(_r(w["provision"]), ["type `%s`" % _e(w["provision_type"]) if w.get("provision_type") else "",
                                          "present `%s`" % _e(w.get("present")),
                                          "applicable `%s`" % _e(w.get("applicable")),
                                          "compliance `%s`" % _e(w.get("compliance")),
                                          "consequence known `%s`" % _e(w.get("consequence_known"))] + _why(w)
                     + (["evidence: " + ", ".join(_r(x) for x in w["evidence"])] if w["evidence"] else []), w["trail"])
    if war:
        g["Warranties / conditions"] = war
    mis = []
    for m in v["missing"]:
        mis += _item(_e(m.get("fact") or "(fact not named)"),
                     ["resolves: %s" % _e(m["resolves"]) if m.get("resolves") else "",
                      "reason `%s`" % _e(m["reason_code"]) if m.get("reason_code") else "",
                      "ids: " + ", ".join(_r(x) for x in m["ids"]) if m["ids"] else ""])
    if mis:
        g["Missing information"] = mis
    fnd = []
    for f in v["findings"]:
        fnd += _item("`%s`" % _e(f.get("reason_code")), ([_e(f["why"])] if f.get("why") else [])
                     + (["ids: " + ", ".join(_r(x) for x in f["ids"])] if f["ids"] else []))
    if fnd:
        g["Findings"] = fnd
    ctx = ["- valuation <small>%s</small>" % _trail_text(v["valuation"])] if v["valuation"] else []
    ctx += ["- participation <small>%s</small>" % _trail_text(v["participation"])] if v["participation"] else []
    ctx += ["- claim values: " + ", ".join("`%s`" % _e(x) for x in v["claim_value_ids"])] if v["claim_value_ids"] else []
    if ctx:
        g["Valuation / participation"] = ctx
    trg = []
    for i, t in enumerate(v["trigger"], 1):
        trail = dict(t["trail"])
        if t["origin"]:
            trail["origin"] = t["origin"]
        trg += _item("%d. `%s`: %s" % (i, _e(t.get("step")), _e(_val(t.get("value")))), [], trail)
    if trg:
        g["Trigger graph"] = trg
    return g


def technical_lines(v: Dict[str, Any]) -> List[str]:
    """Engine / stage, claim key, loss date and the conversion summary, verbatim."""
    conv = v.get("conversion") or {}
    out = ["- engine `%s` · stage %s" % (_e(v.get("engine")), _e(v.get("stage"))),
           "- claim key `%s` · loss date `%s`" % (_e(v.get("claim_key")), _e(v.get("loss_date")))]
    if conv.get("stats"):
        out.append("- conversion: <small>%s</small>" % _e(_val(conv["stats"])))
    out += ["- limitation: %s" % _e(x) for x in _lst(conv.get("limitations"))]
    return out


# ── render ───────────────────────────────────────────────────────────────────
def _chip(label: str, value: Any) -> str:
    tone = {"requires_confirmation": "pill-warn", "conflict_unresolved": "pill-warn", "item_unresolved": "pill-warn",
            "medium — confirmation required": "pill-warn", "mixed": "pill-info"}.get(str(value), "")
    return '<span class="pill %s">%s: %s</span> ' % (tone, _e(label), _e(value if value not in (None, "") else "—"))


def _summary_html(v: Dict[str, Any]) -> str:
    return "".join([_chip("Coverage", v.get("coverage_status")), _chip("Admissibility", v.get("claim_admissibility")),
                    _chip("Confidence", confidence_text(v.get("confidence")))])


def _groups(v: Dict[str, Any], with_expanders: bool) -> None:
    for title, lines in view_lines(v).items():
        body = "\n".join(lines)
        if with_expanders:
            with st.expander(title, expanded=title == "Operative insured value"):
                st.markdown(body, unsafe_allow_html=True)
        else:
            st.markdown("**%s**\n\n%s" % (_e(title), body), unsafe_allow_html=True)


def render(fields: Dict[str, Any]) -> None:
    """Show the panel for `fields["_policy_derivation"]`; nothing at all when it is absent (v1)."""
    v = build_derivation_view((fields or {}).get("_policy_derivation"))
    if v["state"] == "absent":
        return
    st.markdown('<div class="section-header">%s</div>' % _e(PANEL_TITLE), unsafe_allow_html=True)
    if v["state"] == "unreadable":
        st.warning(UNREADABLE)
        return
    if v["state"] == "failed":
        st.warning("%s — nothing was selected automatically.\n\n%s" % (UNAVAILABLE, v["error"] or "no detail"))
        return
    st.caption("The structured policy / claim derivation the backend recorded. Read only: it is never "
               "printed in the client's report and nothing here selects a value.")
    st.markdown(_summary_html(v) + _chip("Policy source", v.get("stage")), unsafe_allow_html=True)
    if v["events"]:
        st.caption("This claim has %d events; each keeps its own result." % len(v["events"]))
    _groups(v, with_expanders=True)
    for ev in v["events"]:
        with st.expander("Event %s%s — coverage %s, admissibility %s" % (
                ev["event_id"], " (%s)" % _val(ev["event_type"]) if ev.get("event_type") else "",
                ev["view"].get("coverage_status") or "—", ev["view"].get("claim_admissibility") or "—")):
            st.markdown(_summary_html(ev["view"]), unsafe_allow_html=True)
            if ev["relations"]:
                st.caption("Recorded relations: " + ", ".join(str(r) for r in ev["relations"]))
            _groups(ev["view"], with_expanders=False)
    with st.expander("Technical details", expanded=False):
        st.markdown("\n".join(technical_lines(v)), unsafe_allow_html=True)
        if v["roles"]:
            st.markdown("\n".join("- %s: role `%s`" % (_r(r["value"]), _e(r.get("role"))) for r in v["roles"]),
                        unsafe_allow_html=True)
        st.json(v["raw"], expanded=False)
