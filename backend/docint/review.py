"""DOCINT-P3 surveyor document review: immutable, attributed decision events + a derived review projection.

Decisions are an APPEND-ONLY event log per case (`<DOCINT_DIR>/<case>-review.json`, atomic write under the store
lock) -- never written into a card, a GEF fact, a report field or a saved report. GEF stays the one canonical
evidence foundation: an event REFERENCES a canonical fact (fact id, source record id, document version, content
hash, locator, dependency fingerprint) and records what the reviewer saw (displayed value, effective state).

Actor identity is NEVER a request field. A write needs a reviewer token (Authorization: Bearer ...) whose SHA-256 is
registered in the operator registry (`DOCINT_REVIEW_OPERATORS`, default `<DOCINT_DIR>/review_operators.json`:
{"operators": [{"actor_id", "token_sha256", "cases": ["*" | case id], "active": true}]}); the actor id comes from
that registry and the case must be in the operator's scope. No registry -> every write is refused
(REVIEW_AUTH_NOT_CONFIGURED). This is LOCAL operator authentication, not production authentication: production
authentication / claim-document authorization remain a deployment blocker.

Actions: ACCEPT, CORRECT (a human value: MANUAL provenance, never SOURCE_EXACT), REJECT, REVIEW_NEEDED,
SELECT_CANDIDATE, RESOLVE_CONFLICT, WITHDRAW (of one's own earlier decision on the same target). Every write is
validated atomically before append: authenticated + authorised actor, a reason, the target fact is CURRENT canonical
evidence of that document version and content hash, the displayed value matches the fact, and the optimistic
concurrency token equals the target's current projection token -- otherwise nothing is written and an explicit
conflict is returned (never latest-writer-wins). A repeated request id with the same payload returns the original
event (idempotent); with another payload it is refused.

The projection is derived on read: per target, the effective decision and whether it is CURRENT or STALE (the fact
is no longer active, or its dependency fingerprint / content hash changed since the decision). A CORRECT / REJECT /
WITHDRAW / RESOLVE_CONFLICT also invalidates the derived results (incl. approved-report dependencies) that read the
fact, through the existing `state.invalidate` -- approved report FILES are never touched. Acceptance of a reading
authorises no arithmetic, tax treatment, coverage, stock existence, assessed loss or payment
(LINE_ARITHMETIC_AUTHORITY_RESTRICTED / DOCUMENT_WIDE_AUTHORITY_RESTRICTED unchanged).
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Dict, List, Optional

from backend.docint.schemas import canonical_json, sha

REVIEW_SCHEMA_VERSION = "docint-review-1.1"   # 1.1: SELECT_CANDIDATE / RESOLVE_CONFLICT bind an EXISTING current candidate
#      reading (the fact or a member of its GEF conflict group) by identity; novel text is a CORRECT (manual) entry only
ACTIONS = ("ACCEPT", "CORRECT", "REJECT", "REVIEW_NEEDED", "SELECT_CANDIDATE", "RESOLVE_CONFLICT", "WITHDRAW")
INVALIDATING = ("CORRECT", "REJECT", "WITHDRAW", "RESOLVE_CONFLICT", "SELECT_CANDIDATE")
NO_DECISION = "NO_DECISION"


class ReviewError(Exception):
    def __init__(self, status: int, code: str, detail: str = "", **extra):
        super().__init__(code)
        self.status, self.code, self.detail, self.extra = status, code, detail, extra

    def body(self):
        return dict(code=self.code, detail=self.detail, **self.extra)


def _dir() -> str:
    from backend.rag.ingestion import PROJECT_ROOT
    d = os.getenv("DOCINT_DIR", "./storage/docint")
    return d if os.path.isabs(d) else os.path.join(PROJECT_ROOT, d)


def review_path(case_id: str) -> str:
    from backend.rag.ingestion import sanitize_id
    return os.path.join(_dir(), "%s-%s-review.json" % (sanitize_id(case_id)[:40], sha(case_id)[:24]))


def operators_path() -> str:
    return os.getenv("DOCINT_REVIEW_OPERATORS") or os.path.join(_dir(), "review_operators.json")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def authenticate(token: Optional[str], case_id: str) -> Dict[str, Any]:
    """The registered operator a bearer token belongs to, authorised for this case -- or a ReviewError."""
    path = operators_path()
    try:
        with open(path, encoding="utf-8") as f:
            reg = json.load(f)
    except FileNotFoundError:
        raise ReviewError(403, "REVIEW_AUTH_NOT_CONFIGURED", "no reviewer operator registry: review writes disabled")
    except (OSError, ValueError):
        raise ReviewError(503, "REVIEW_AUTH_UNAVAILABLE", "the reviewer operator registry cannot be read")
    if not token:
        raise ReviewError(401, "REVIEW_ACTOR_NOT_AUTHENTICATED", "a reviewer token is required")
    th = token_hash(token)
    op = next((o for o in reg.get("operators") or [] if o.get("token_sha256") == th and o.get("active", True)), None)
    if op is None:
        raise ReviewError(401, "REVIEW_ACTOR_NOT_AUTHENTICATED", "unknown or inactive reviewer token")
    scope = op.get("cases") or []
    if "*" not in scope and case_id not in scope:
        raise ReviewError(403, "REVIEW_CASE_NOT_AUTHORIZED", "this reviewer is not authorised for the case")
    return dict(actor_id=op["actor_id"], authorization=dict(registry=os.path.basename(path), cases=scope,
                                                             token_sha256_prefix=th[:12]),
                test_actor=bool(op.get("test_actor")))


def _load(case_id: str) -> Dict[str, Any]:
    try:
        with open(review_path(case_id), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    if d.get("case_id") not in (None, case_id):
        d = {}
    d.setdefault("case_id", case_id)
    d.setdefault("schema_version", REVIEW_SCHEMA_VERSION)
    d.setdefault("events", [])
    return d


def target_key(t: Dict[str, Any]) -> str:
    """A decision target: one canonical fact of one physical document version (or a conflict / candidate group)."""
    return sha(t.get("document_version_id") or "", t.get("fact_id") or "", t.get("group_id") or "")[:24]


def _token(events: List[Dict[str, Any]]) -> str:
    """The target's optimistic-concurrency token: its latest event id, or NO_DECISION."""
    return events[-1]["event_id"] if events else NO_DECISION


def _effective(events: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The decision in force: the latest event, a WITHDRAW reinstating whatever preceded the withdrawn one."""
    live = []
    for e in events:
        if e["action"] == "WITHDRAW":
            live = [x for x in live if x["event_id"] != e.get("withdraws")]
        else:
            live.append(e)
    return live[-1] if live else None


def projection(case_id: str, evidence_facts: Optional[List[Dict[str, Any]]] = None,
               cards: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Per target: history, effective decision, CURRENT / STALE against the current canonical evidence."""
    d = _load(case_id)
    facts = {f["fact_id"]: f for f in evidence_facts or []}
    versions = {(c.get("identification") or {}).get("name"): (c.get("document_version_id"),
                                                             (c.get("identification") or {}).get("sha256"))
                for c in cards or []}
    by: Dict[str, List[Dict[str, Any]]] = {}
    for e in d["events"]:
        by.setdefault(e["target_key"], []).append(e)
    out = {}
    for k, evs in by.items():
        eff = _effective(evs)
        t = evs[0]["target"]
        f = facts.get(t.get("fact_id"))
        reasons = []
        if evidence_facts is not None:
            if f is None:
                reasons.append("SOURCE_FACT_NO_LONGER_ACTIVE")
            elif eff and f.get("dependency_fingerprint") != eff["target"].get("dependency_fingerprint"):
                reasons.append("SOURCE_DEPENDENCY_CHANGED")
            v = versions.get(t.get("document"))
            if cards is not None and (v is None or v[0] != t.get("document_version_id")):
                reasons.append("DOCUMENT_VERSION_CHANGED" if v else "DOCUMENT_NOT_ACTIVE")
            sc = (eff or {}).get("selected_candidate") or {}
            if sc and sc.get("fact_id") != t.get("fact_id"):
                cf = facts.get(sc.get("fact_id"))
                if cf is None:
                    reasons.append("SELECTED_CANDIDATE_NO_LONGER_ACTIVE")
                elif cf.get("dependency_fingerprint") != sc.get("dependency_fingerprint"):
                    reasons.append("SELECTED_CANDIDATE_CHANGED")
        interp = None
        if eff:
            if eff["action"] == "CORRECT":
                interp = dict(value=eff["corrected"].get("value"), unit=eff["corrected"].get("unit"),
                              role=eff["corrected"].get("role"), provenance="MANUAL", source_value=t.get("original_value"))
            elif eff["action"] == "ACCEPT":
                interp = dict(value=t.get("original_value"), provenance="REVIEWED_SOURCE_READING",
                              verification_state_unchanged=True)
            elif eff["action"] in ("SELECT_CANDIDATE", "RESOLVE_CONFLICT"):
                sc = eff.get("selected_candidate")
                # review 1.1: only a bound existing candidate is a reviewed SOURCE reading; an older event that bound none
                # is shown as the reviewer's unverified selection, never as a source reading
                interp = dict(value=(sc or {}).get("value", eff.get("selected_value")),
                              provenance="REVIEWED_SOURCE_READING" if sc else "UNBOUND_SELECTION_NOT_SOURCE",
                              candidate_fact_id=(sc or {}).get("fact_id"), candidate_document=(sc or {}).get("source_document"),
                              verification_state_unchanged=True)
        out[k] = dict(target_key=k, target=t, token=_token(evs), events=[e["event_id"] for e in evs],
                      effective=eff, effective_action=(eff or {}).get("action", NO_DECISION), interpretation=interp,
                      state="STALE" if reasons else "CURRENT", stale_reasons=reasons)
    return dict(case_id=case_id, schema_version=REVIEW_SCHEMA_VERSION, targets=out, event_count=len(d["events"]),
                authority="review decisions record a surveyor's reading; they authorise no financial or claim decision")


def candidates(fact: Dict[str, Any], evidence_facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The readings a surveyor may SELECT for a target: the target fact itself and every CURRENT fact of its GEF conflict
    group in this case's canonical evidence -- each an existing source reading with its own identity."""
    grp = fact.get("conflict_group")
    return [fact] + [f for f in evidence_facts if grp and f.get("conflict_group") == grp and f["fact_id"] != fact["fact_id"]]


def _readings(f: Dict[str, Any]) -> set:
    return {str(v) for v in (f.get("value"), f.get("raw_text"), f.get("normalized_value")) if v not in (None, "")}


def _bind_candidate(action: str, fact: Dict[str, Any], req: Dict[str, Any],
                    evidence_facts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """review 1.1 (IA-08): the candidate a SELECT_CANDIDATE / RESOLVE_CONFLICT names must be a current candidate reading
    of the target (by `selected_fact_id`, else by its exact value); anything else is refused -- a value of the reviewer's
    own is a manual correction (CORRECT), never a 'reviewed source reading'. Returns the bound candidate."""
    if action == "RESOLVE_CONFLICT" and not fact.get("conflict_group"):
        raise ReviewError(409, "NO_CONFLICT_TO_RESOLVE", "the fact is in no current conflict group: accept, reject or "
                          "correct it instead")
    cands = candidates(fact, evidence_facts)
    sel_id = str(req.get("selected_fact_id") or "").strip()
    sel_val = str(req.get("selected_value") or "").strip()
    if not sel_id and not sel_val:
        raise ReviewError(422, "CANDIDATE_REQUIRED", "a candidate selection names the selected candidate (selected_fact_id "
                          "or its exact value)")
    if sel_id:
        chosen = next((c for c in cands if c["fact_id"] == sel_id), None)
        if chosen is None:
            raise ReviewError(409, "CANDIDATE_NOT_FOUND", "the selected fact is not a current candidate reading of this "
                              "target; a value of your own is a manual correction (action CORRECT)",
                              candidates=[dict(fact_id=c["fact_id"], value=c.get("value")) for c in cands])
        if sel_val and sel_val not in _readings(chosen):
            raise ReviewError(409, "CANDIDATE_VALUE_MISMATCH", "the selected value is not the selected candidate's reading")
        return chosen
    chosen = next((c for c in cands if sel_val in _readings(c)), None)
    if chosen is None:
        raise ReviewError(409, "CANDIDATE_NOT_FOUND", "the selected value is not a current candidate reading of this "
                          "target; a value of your own is a manual correction (action CORRECT)",
                          candidates=[dict(fact_id=c["fact_id"], value=c.get("value")) for c in cands])
    return chosen


def decision_index(proj: Dict[str, Any]):
    """review 1.1 (IA-09): the targets with a decision in force, found by fact identity (GEF fact id / source record id)
    or, for a value projected without its fact id, by its document + value + exact place (cell, else page + line/row)."""
    by_id, by_loc = {}, {}
    for t in proj.get("targets", {}).values():
        if not t.get("effective"):
            continue
        tg = t["target"]
        for k in (tg.get("source_record_id"), tg.get("fact_id")):
            if k:
                by_id[k] = t
        loc = tg.get("locator") or {}
        cell = loc.get("source_cell") or loc.get("cell")
        for v in {str(x) for x in (tg.get("original_value"), tg.get("raw_text")) if x not in (None, "")}:
            if cell:
                by_loc[(tg.get("document"), v, "cell", str(cell))] = t
            if loc.get("page") is not None and loc.get("row") is not None:
                by_loc[(tg.get("document"), v, "place", str(loc.get("page")), str(loc.get("row")))] = t
    return by_id, by_loc


def find_decision(x: Dict[str, Any], index) -> Optional[Dict[str, Any]]:
    by_id, by_loc = index
    t = by_id.get(x.get("fact_id")) or by_id.get(x.get("source_record_id"))
    if t:
        return t
    d, cell = x.get("document"), x.get("source_cell") or x.get("cell")
    places = [p for p in (x.get("row"), x.get("line")) if p is not None]
    for v in {str(y) for y in (x.get("value"), x.get("raw_text")) if y not in (None, "")}:
        keys = [(d, v, "cell", str(cell))] if cell else []
        if x.get("page") is not None:
            keys += [(d, v, "place", str(x.get("page")), str(p)) for p in places]
        for key in keys:
            if key in by_loc:
                return by_loc[key]
    return None


def decision_note(t: Dict[str, Any]) -> Dict[str, Any]:
    e = t["effective"]
    return dict(action=e["action"], actor_id=e["actor_id"], time=e["time"], state=t["state"],
                stale_reasons=list(t["stale_reasons"]), reason=e["reason"], event_id=e["event_id"],
                target_key=t["target_key"], corrected_value=(e.get("corrected") or {}).get("value"),
                selected_value=((t.get("interpretation") or {}).get("value")
                                if e["action"] in ("SELECT_CANDIDATE", "RESOLVE_CONFLICT") else None),
                interpretation=t.get("interpretation"), test_actor=bool(e.get("test_actor")))


def _effective_value(x: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A compared value as the surveyor's CURRENT decision leaves it: a correction's manual value, a bound candidate's
    reading, nothing for a rejected reading, the source reading otherwise (a STALE decision changes nothing)."""
    r = x.get("review")
    if not r or r["state"] != "CURRENT":
        return dict(x, provenance=x.get("provenance") or "SOURCE")
    if r["action"] == "CORRECT":
        return dict(x, value=r["corrected_value"], raw_text=r["corrected_value"], provenance="MANUAL",
                    source_value=x.get("value"))
    if r["action"] == "REJECT":
        return None
    if r["action"] in ("SELECT_CANDIDATE", "RESOLVE_CONFLICT") and (r.get("interpretation") or {}).get(
            "provenance") == "REVIEWED_SOURCE_READING":
        return dict(x, value=r["selected_value"], provenance="REVIEWED_SOURCE_READING", source_value=x.get("value"))
    return dict(x, provenance="SOURCE")


def annotate(payload: Dict[str, Any], proj: Dict[str, Any]) -> Dict[str, Any]:
    """review 1.1 (IA-09): attach every decision in force BESIDE the source values of a comparison (or any payload of
    located source values) -- the original value is never rewritten. A compared row whose value carries a CURRENT
    correction / candidate / rejection gains a `reviewed_view`: the same comparison on the values as the decisions leave
    them (manual entries labelled MANUAL, diagnostic only). The payload records the review revision it was built on."""
    from backend.docint.compare import value_compare
    idx = decision_index(proj)
    used: Dict[str, Dict[str, Any]] = {}

    def walk(o):
        if isinstance(o, dict):
            if "document" in o and "value" in o and not isinstance(o.get("value"), (dict, list)):
                t = find_decision(o, idx)
                if t:
                    o["review"] = decision_note(t)
                    used[t["target_key"]] = t
            for v in list(o.values()):
                walk(v)
            vals = o.get("values")
            if isinstance(vals, list) and "status" in o and any(isinstance(v, dict) and v.get("review") for v in vals):
                eff = [e for e in (_effective_value(v) for v in vals if isinstance(v, dict)) if e is not None]
                if any(e.get("provenance") != "SOURCE" for e in eff) or len(eff) < len(vals):
                    view = dict(values=[dict(document=e.get("document"), value=e.get("value"), provenance=e["provenance"],
                                             source_value=e.get("source_value"), where=e.get("where")) for e in eff],
                                note="the comparison on the values as the surveyor's current decisions leave them; the source "
                                     "readings above are unchanged; a manual entry is not a document's value; diagnostic only")
                    view.update(value_compare(eff) if len(eff) >= 2 else dict(status="NOT_COMPARABLE"))
                    o["reviewed_view"] = view
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(payload)
    payload["review"] = dict(schema_version=REVIEW_SCHEMA_VERSION, decision_revision=proj.get("event_count", 0),
                             decisions=[dict(decision_note(t), document=t["target"].get("document"),
                                             fact_id=t["target"].get("fact_id"), original_value=t["target"].get("original_value"),
                                             locator=t["target"].get("locator")) for t in used.values()],
                             authority=proj.get("authority"))
    return payload


def history(case_id: str) -> List[Dict[str, Any]]:
    return _load(case_id)["events"]


def _payload_fp(req: Dict[str, Any]) -> str:
    keep = {k: req.get(k) for k in ("target", "action", "corrected", "reason", "basis", "expected_token",
                                     "displayed_value", "effective_state", "withdraws", "selected_value",
                                     "selected_fact_id", "supporting_evidence_ids")}
    return sha(canonical_json(keep))


def submit(case_id: str, token: Optional[str], req: Dict[str, Any], *, evidence_facts: List[Dict[str, Any]],
           cards: List[Dict[str, Any]], claim_revision: Optional[int] = None) -> Dict[str, Any]:
    """Validate and append ONE decision event atomically; returns {event, target, idempotent}."""
    from backend.rag.atomic_state import state_lock, write_json
    from backend.docint import state as dstate
    for forged in ("actor", "actor_id", "user", "reviewer"):
        if forged in req:
            raise ReviewError(400, "ACTOR_FIELD_NOT_ACCEPTED", "the actor comes from the authenticated session only")
    actor = authenticate(token, case_id)
    action = str(req.get("action") or "").upper()
    if action not in ACTIONS:
        raise ReviewError(422, "INVALID_ACTION", "action must be one of %s" % ", ".join(ACTIONS))
    reason = str(req.get("reason") or "").strip()
    if not reason:
        raise ReviewError(422, "REASON_REQUIRED", "every decision needs a reason")
    t = dict(req.get("target") or {})
    fact = next((f for f in evidence_facts if f["fact_id"] == t.get("fact_id")), None)
    if fact is None:
        raise ReviewError(409, "TARGET_NOT_CURRENT_EVIDENCE", "the fact is not current canonical evidence of this case")
    card = next((c for c in cards if (c.get("identification") or {}).get("name") == fact["source_document"]), None)
    if card is None or t.get("document") not in (None, fact["source_document"]):
        raise ReviewError(409, "TARGET_DOCUMENT_MISMATCH", "the fact does not belong to the named document")
    cur_vid, cur_hash = card.get("document_version_id"), (card.get("identification") or {}).get("sha256")
    if t.get("document_version_id") != cur_vid or t.get("original_hash") != cur_hash:
        raise ReviewError(409, "STALE_DOCUMENT_VERSION", "the document version / content hash reviewed is not current",
                          current_version=cur_vid, current_hash=cur_hash)
    shown = req.get("displayed_value")
    if shown is not None and str(shown) not in (str(fact.get("value")), str(fact.get("raw_text")),
                                                str(fact.get("normalized_value"))):
        raise ReviewError(409, "DISPLAYED_VALUE_MISMATCH", "the value reviewed is not the canonical fact's value")
    corrected = req.get("corrected") or {}
    if action == "CORRECT" and not str(corrected.get("value") or "").strip():
        raise ReviewError(422, "CORRECTED_VALUE_REQUIRED", "a correction states the corrected value")
    chosen = _bind_candidate(action, fact, req, evidence_facts) if action in ("SELECT_CANDIDATE", "RESOLVE_CONFLICT") \
        else None
    current_ids = {f["fact_id"] for f in evidence_facts}
    unknown = [i for i in req.get("supporting_evidence_ids") or [] if i not in current_ids]
    if unknown:
        raise ReviewError(409, "SUPPORTING_EVIDENCE_NOT_CURRENT", "supporting evidence must be current canonical evidence "
                          "of this case", unknown=unknown[:10])
    target = dict(document=fact["source_document"], document_version_id=cur_vid, original_hash=cur_hash,
                  fact_id=fact["fact_id"], source_record_id=fact.get("source_record_id"), fact_key=fact.get("fact_key"),
                  locator=fact.get("locator"), original_value=fact.get("value"), raw_text=fact.get("raw_text"),
                  original_role=fact.get("source_role"), dependency_fingerprint=fact.get("dependency_fingerprint"),
                  extraction_dependency=fact.get("extraction_dependency"),
                  logical_unit_id=t.get("logical_unit_id"), group_id=t.get("group_id"))
    key = target_key(target)
    path = review_path(case_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with state_lock(path):
        d = _load(case_id)
        rid = str(req.get("request_id") or "")
        fp = _payload_fp(req)
        if rid:
            prior = next((e for e in d["events"] if e.get("request_id") == rid), None)
            if prior is not None:
                if prior["payload_fingerprint"] == fp and prior["actor_id"] == actor["actor_id"]:
                    return dict(event=prior, idempotent=True, target_key=prior["target_key"])
                raise ReviewError(409, "REQUEST_ID_REUSED", "this request id was used for a different decision")
        evs = [e for e in d["events"] if e["target_key"] == key]
        current = _token(evs)
        if str(req.get("expected_token") or "") != current:
            raise ReviewError(409, "CONCURRENT_DECISION_CONFLICT", "the target changed since it was reviewed: "
                              "review it again", current_token=current)
        withdraws = None
        if action == "WITHDRAW":
            eff = _effective(evs)
            if not eff or eff["actor_id"] != actor["actor_id"]:
                raise ReviewError(409, "NOTHING_TO_WITHDRAW", "only one's own decision in force can be withdrawn")
            withdraws = eff["event_id"]
        seq = len(d["events"]) + 1
        event = dict(event_id=sha(case_id, key, seq, fp, actor["actor_id"])[:24], sequence=seq, case_id=case_id,
                     target_key=key, target=target, action=action, predecessor=current if evs else None,
                     withdraws=withdraws, corrected=dict(value=str(corrected.get("value")), unit=corrected.get("unit"),
                                                         role=corrected.get("role"), provenance="MANUAL")
                     if action == "CORRECT" else None,
                     selected_value=(str(chosen.get("value")) if chosen else req.get("selected_value")),
                     selected_candidate=dict(fact_id=chosen["fact_id"], source_document=chosen.get("source_document"),
                                             source_record_id=chosen.get("source_record_id"),
                                             source_hash=chosen.get("source_hash"), locator=chosen.get("locator"),
                                             value=chosen.get("value"), raw_text=chosen.get("raw_text"),
                                             dependency_fingerprint=chosen.get("dependency_fingerprint"),
                                             conflict_group=chosen.get("conflict_group")) if chosen else None,
                     reason=reason, basis=req.get("basis"),
                     supporting_evidence_ids=list(req.get("supporting_evidence_ids") or []),
                     displayed_value=shown, effective_state_seen=req.get("effective_state"),
                     actor_id=actor["actor_id"], authorization=actor["authorization"], test_actor=actor["test_actor"],
                     time=dstate.now(), request_id=rid or None, payload_fingerprint=fp, claim_revision=claim_revision,
                     schema_version=REVIEW_SCHEMA_VERSION)
        d["events"].append(event)
        write_json(path, d)
    invalidated = _invalidate(case_id, fact["fact_id"], claim_revision) if action in INVALIDATING else []
    return dict(event=event, idempotent=False, target_key=key, invalidated_results=invalidated)


def _invalidate(case_id, fact_id, revision) -> List[str]:
    """Mark the derived results that read this fact STALE (report dependencies STALE_DUE_TO_NEW_EVIDENCE) in the DOCINT
    store; nothing else in the store and no report file is changed. No store yet -> nothing to invalidate."""
    from backend.rag.atomic_state import state_lock, write_json
    from backend.docint import state as dstate
    from backend.docint.service import store_path
    path = store_path(case_id)
    if not os.path.exists(path):
        return []
    with state_lock(path):
        with open(path, encoding="utf-8") as f:
            stored = json.load(f)
        rec = stored.get("reconciliation") or {}
        affected = dstate.invalidate(rec, [fact_id], revision or stored.get("revision", 0))
        if affected:
            write_json(path, stored)
    return affected
