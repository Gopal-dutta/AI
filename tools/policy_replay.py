"""P6 replay — deterministic derivation over the committed goldens (zero cost).

Loads each golden's policy_truth into a PolicyModel and its claim_truth into a
ClaimModel, runs backend/policy_engine/derive.py and scores the Derivation against
expected_derivation by tools/golden/policy/scoring.md (sections 4 - 6). No provider,
OCR, embedding, website-API or network call; goldens are only READ, never written.

    venv/bin/python tools/policy_replay.py                 every golden
    venv/bin/python tools/policy_replay.py syn_mce_C       goldens whose id / file contains the text
    venv/bin/python tools/policy_replay.py --synthetic     synthetic (normative) goldens only
    venv/bin/python tools/policy_replay.py --trail ID      print the trigger graph + the full derivation
    venv/bin/python tools/policy_replay.py --json OUT      write the results

Normativity (scoring.md, P0B): a synthetic golden, or a real golden whose review status is
'confirmed', is NORMATIVE — its FAIL is a defect. A real golden still in DRAFT is ADVISORY:
its mismatches are reported, never counted as failures, and never turned into truth.

REVIEW (P6 reopened audit): a NORMATIVE expectation the corrected derivation no longer
supports — because the golden's own policy_truth / claim_truth lacks the evidence it needs
(A25 / A26) — is listed in tools/golden/policy/derivation_review.json with its rule and how to
resolve it. A golden whose only mismatches are listed there is REVIEW, not PASS and not FAIL;
the goldens themselves are never edited to make the engine pass. must_not_infer, uncertainty,
links, must_extract and banned-primary gates can never be flagged. A listed field that no
longer mismatches is STALE and counts as a failure.

STORED v1 EXTRACTION REPLAY (P7): every stored case in storage/doc_repo is replayed
offline — stored v1 extraction -> the v1 -> model converter (backend/policy_engine/adapter.py,
grounded on the stored page text: the OCR engine's own cache, never a new OCR) -> derive ->
the report adapter — and reported separately: conversion succeeded / failed, grounding and
quarantine counts, what v1 never extracted (missing evidence), the derivation result and the
report projection. It is REGRESSION data, never normative: no golden is compared with or
changed by it. `--stored` runs only this part (`--stored CASE` one case). When storage/ is
absent (the cloud checkout) that is said explicitly — nothing pretends a local replay happened.

Exit status 1 when any NORMATIVE golden fails.
"""
from __future__ import annotations

import glob
import io
import json
import os
import re
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, ROOT)
sys.path.insert(0, TOOLS)

import policy_golden as PG  # noqa: E402
from backend.policy_engine import derive as D  # noqa: E402
from backend.policy_engine import model as M  # noqa: E402
from backend.policy_engine import numbers as N  # noqa: E402

NON_DEFINITE = {"requires_confirmation", "potentially_applicable", "conflict_unresolved", "item_unresolved", "unknown",
                "missing", "not_determined", "ambiguous"}
REVIEW_PATH = os.path.join(PG.GOLDEN_DIR, "derivation_review.json")


def review_flags() -> Dict[str, Dict[str, Any]]:
    """golden id -> {field: flag} from the review registry (never from the goldens)."""
    if not os.path.exists(REVIEW_PATH):
        return {}
    with io.open(REVIEW_PATH, encoding="utf-8") as fh:
        reg = json.load(fh)
    out: Dict[str, Dict[str, Any]] = {}
    for fl in reg.get("flags", []):
        for field in fl["fields"]:
            out.setdefault(fl["golden"], {})[field] = fl
    return out
_STOP = {"the", "a", "an", "of", "is", "and", "or", "to", "in", "on", "for", "whether", "what", "which", "its", "it",
         "s", "be", "was", "were", "with", "by", "at", "as", "that", "this", "from"}


# ── loading ──────────────────────────────────────────────────────────────────
def golden_files() -> List[str]:
    out = []
    for sub in ("examples", "synthetic", "cases"):
        for p in sorted(glob.glob(os.path.join(PG.GOLDEN_DIR, sub, "*.json"))):
            with io.open(p, encoding="utf-8") as fh:
                if "expected_derivation" in json.load(fh):
                    out.append(p)
    return out


def inputs(golden: Dict[str, Any]) -> Tuple[M.PolicyModel, M.ClaimModel]:
    return M.PolicyModel.from_dict(golden["policy_truth"]), M.ClaimModel.from_dict(golden["claim_truth"])


def normative(golden: Dict[str, Any]) -> bool:
    return golden.get("kind") == "synthetic" or (golden.get("review") or {}).get("status") == "confirmed"


# ── matching helpers ─────────────────────────────────────────────────────────
def norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower().replace("&", " and ")).strip()


def stem(w: str) -> str:
    for suf in ("ures", "ure", "ing", "ed", "es", "s", "e"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def tokens(s: Any) -> set:
    return {stem(w) for w in norm(s).split() if w not in _STOP}


def fact_found(golden_fact: str, facts: List[str]) -> bool:
    """scoring.md 4: every golden fact appears in one output fact (normalised: case,
    punctuation, stop-words and light suffixes ignored; word order free)."""
    want = tokens(golden_fact)
    return any(want <= tokens(f) for f in facts)


def labelled(policy: M.PolicyModel, phrase: str) -> List[M.Value]:
    """Policy values whose label carries every content word of `phrase`."""
    want = tokens(phrase)
    return [v for v in policy.values if want and want <= tokens(v.label)]


# ── scoring (scoring.md 4) ───────────────────────────────────────────────────
def score_derivation(ed: Dict[str, Any], d: M.Derivation) -> Tuple[int, List[str], List[str]]:
    """(checks, mismatch messages, the scored FIELD key of each mismatch — what a review flag names)."""
    n, bad, fields = 0, [], []

    def chk(ok: bool, field: str, what: str):
        nonlocal n
        n += 1
        if not ok:
            bad.append(what)
            fields.append(field)

    got = {(s.sid, s.interest, s.role) for s in d.applicable_sections}
    want = {(s["sid"], s["interest"], s["role"]) for s in ed["applicable_sections"]}
    chk(got == want, "applicable_sections", "applicable_sections %s != %s" % (sorted(got), sorted(want)))
    chk(d.coverage_status == ed["coverage_status"], "coverage_status",
        "coverage_status %s != %s" % (d.coverage_status, ed["coverage_status"]))
    chk(d.claim_admissibility == ed["claim_admissibility"], "claim_admissibility",
        "claim_admissibility %s != %s" % (d.claim_admissibility, ed["claim_admissibility"]))
    ov = ed["operative_value"]
    chk(d.operative_value.status == ov["status"], "operative_value.status",
        "operative_value.status %s != %s" % (d.operative_value.status, ov["status"]))
    chk(set(d.operative_value.vids) == set(ov["vids"]), "operative_value.vids",
        "operative_value.vids %s != %s" % (d.operative_value.vids, ov["vids"]))
    roles = {r.vid: r.role for r in d.derivation_roles}
    for r in ed.get("derivation_roles") or []:
        chk(roles.get(r["vid"]) == r["role"], "role %s" % r["vid"], "role %s %s != %s" % (r["vid"], roles.get(r["vid"]), r["role"]))
    subs = {s.vid: s.state for s in d.sublimits}
    for s in ed.get("sublimits") or []:
        chk(subs.get(s["vid"]) == s["state"], "sublimit %s" % s["vid"],
            "sublimit %s %s != %s" % (s["vid"], subs.get(s["vid"]), s["state"]))
    ex = ed.get("excess")
    if ex:
        e = d.excess
        chk(e is not None and e.status == ex["status"], "excess.status",
            "excess.status %s != %s" % (e.status if e else None, ex["status"]))
        if ex.get("vid"):
            chk(e is not None and e.vid == ex["vid"], "excess.vid", "excess.vid %s != %s" % (e.vid if e else None, ex["vid"]))
        if ex.get("candidates"):
            chk(e is not None and set(e.candidates) == set(ex["candidates"]), "excess.candidates",
                "excess.candidates %s != %s" % (e.candidates if e else None, ex["candidates"]))
    ad = {a.pid: a.state for a in d.addons}
    for a in ed.get("addons") or []:
        chk(ad.get(a["pid"]) == a["state"], "addon %s" % a["pid"], "addon %s %s != %s" % (a["pid"], ad.get(a["pid"]), a["state"]))
    xs = {x.pid: x for x in d.exclusions}
    for x in ed.get("exclusions") or []:
        o = xs.get(x["pid"])
        chk(o is not None and (o.present, o.engagement, o.effect) == (x["present"], x["engagement"], x["effect"]),
            "exclusion %s" % x["pid"], "exclusion %s %s != %s" % (x["pid"], (o.present, o.engagement, o.effect) if o else None,
                                                                   (x["present"], x["engagement"], x["effect"])))
    ws = {w.pid: w for w in d.warranties}
    for w in ed.get("warranties") or []:
        o = ws.get(w["pid"])
        key = ("present", "applicable", "compliance", "consequence_known")
        chk(o is not None and tuple(getattr(o, k) for k in key) == tuple(w[k] for k in key), "warranty %s" % w["pid"],
            "warranty %s %s != %s" % (w["pid"], tuple(getattr(o, k) for k in key) if o else None, tuple(w[k] for k in key)))
    sd = {s.sid: s.engaged for s in d.section_decisions}
    for s in ed.get("section_decisions") or []:
        chk(sd.get(s["sid"]) == s["engaged"], "section %s" % s["sid"],
            "section %s engaged %s != %s" % (s["sid"], sd.get(s["sid"]), s["engaged"]))
    facts = [m.fact for m in d.missing_information]
    for m in ed.get("missing_information") or []:
        chk(fact_found(m["fact"], facts), "missing_information %s" % m["fact"], "missing_information lacks %r" % m["fact"])
    return n, bad, fields


# ── must_not_infer: statement -> machine check (scoring.md 5) ────────────────
Check = Callable[[re.Match, Dict[str, Any], M.PolicyModel, M.ClaimModel, M.Derivation], Tuple[bool, str]]
_TESTING = {"testing", "commissioning", "awaiting_integrated_testing"}


def _op_values(policy, d) -> List[M.Value]:
    return [policy.value(r.vid) for r in d.derivation_roles if r.role == "operative_primary"]


def _sections_named(policy, d, phrase) -> List[str]:
    want = tokens(phrase)
    live = {s.sid for s in d.applicable_sections}
    return [s.sid for s in policy.sections if s.sid in live and (want <= tokens(s.title) or want <= tokens(s.interest))]


def c_testing(m, g, p, c, d):
    neg = bool(m.group(1))
    stage = c.risk_stage if isinstance(c.risk_stage, str) else "unknown"
    e = d.excess
    if stage in _TESTING:
        return True, "the claim itself states the testing stage"
    lab = norm(p.value(e.vid).label) if e and e.vid and p.value(e.vid) else ""
    if not neg:
        bad = e is not None and e.status == "selected" and "test" in lab and e.reason_code != "SPECIFIC_PERIL_OVERRIDES"
        return not bad, "testing-period excess selected without testing evidence" if bad else "no testing inference"
    bad = e is not None and e.status == "selected" and ("storage" in lab or "erection" in lab) \
        and e.reason_code not in ("SPECIFIC_PERIL_OVERRIDES",) and stage == "unknown"
    return not bad, "storage & erection excess selected as if testing had not started" if bad else "no inference"


def c_supersedes(m, g, p, c, d):
    left, right = m.group(1), m.group(2)
    lv = labelled(p, left)
    if not lv and "later document" in norm(left):
        lv = [v for v in p.values if v.origin and v.origin.source_type == "endorsement"]
    ops = [v.vid for v in _op_values(p, d)]
    bad = d.operative_value.status == "resolved" and any(v.vid in ops for v in lv) and bool(labelled(p, right) or lv)
    if bad:
        eff = [r for r in p.relations if r.type in ("supersedes", "modifies", "extends", "restricts")
               and r.source in [v.vid for v in lv] and r.strength == "strong"]
        bad = not eff
    return not bad, "%s made operative without a proven effect" % left if bad else "relationship kept open"


def c_applies(m, g, p, c, d):
    vs = {v.vid for v in labelled(p, m.group(1))} | {x.pid for x in p.provisions if tokens(m.group(1)) <= tokens(x.title)}
    bad = [s.vid for s in d.sublimits if s.vid in vs and s.state == "triggered"] + \
          [a.pid for a in d.addons if a.pid in vs and a.state == "applicable"] + \
          [x.pid for x in d.exclusions if x.pid in vs and x.engagement == "direct"]
    return not bad, "definite application of %s" % bad if bad else "not asserted"


def c_excess_applies(m, g, p, c, d):
    e = d.excess
    lab = p.value(e.vid).label if e and e.vid and p.value(e.vid) else ""
    bad = e is not None and e.status == "selected" and tokens(m.group(1)) <= tokens(lab)
    return not bad, "%s selected" % lab if bad else "not selected"


def c_claimed(m, g, p, c, d):
    vs = {v.vid for v in labelled(p, m.group(1))}
    bad = [a.pid for a in d.addons if a.pid in vs and (a.dims.get("claimed") == "true" and not any(
        e.claimed == "true" for e in c.expense_heads) or a.state in ("applicable",))]
    return not bad, "claimed asserted for %s" % bad if bad else "not asserted"


def c_breached(m, g, p, c, d):
    bad = [w.pid for w in d.warranties if w.compliance == "breached"]
    return not bad, "breach recorded %s" % bad if bad else "no breach inferred"


def c_established(m, g, p, c, d):
    what = m.group(1)
    xs = [x.pid for x in p.provisions if x.provision_type == "exclusion" and tokens(what) <= tokens(x.title)]
    bad = [x.pid for x in d.exclusions if x.pid in xs and x.engagement == "direct"]
    if not xs:
        spec = next((s for s in D._entries("conditions").values() if tokens(what) <= tokens(s["phrase"])), None)
        if spec is None:
            return None, "no machine check"
        has_ev = any(D.has(t, spec["evidence_phrases"]) for t in [c.reported_cause] + [x.text for x in c.causes])
        # 'established' = the derivation records the condition as MET; a condition the policy model
        # never states is not imposed (A26), which establishes nothing
        tc = [a for a in d.admissibility_inputs if a.check == "trigger_conditions" and a.outcome == "ok" and a.why
              and tokens(spec["phrase"]) <= tokens(a.why) and "met" in tokens(a.why)]
        bad = ["trigger_conditions records it met"] if tc and not has_ev else []
    return not bad, "established without evidence: %s" % bad if bad else "not established"


def c_section(m, g, p, c, d):
    what = m.group(1)
    live = _sections_named(p, d, what)
    return not live, "section %s engaged" % live if live else "not engaged"


def c_occurred(m, g, p, c, d):
    key = norm(m.group(1)).replace(" ", "_")
    step = next((s for s in d.trigger_graph if s.step == "claim_fact"), None)
    occ = ((step.value or {}).get("interests") or {}).get(key, {}).get("occurred") if step else None
    live = [s for s in d.applicable_sections if s.interest == key]
    bad = occ == "true" or bool(live)
    return not bad, "%s asserted (occurred %s, sections %s)" % (m.group(1), occ, live) if bad else "not asserted"


def c_si_is(m, g, p, c, d):
    what = norm(m.group(1))
    ops = _op_values(p, d)
    if "largest" in what:
        amounts = [v.amount for v in p.values if v.amount is not None]
        bad = any(v.amount == max(amounts) for v in ops) and len(set(amounts)) > 1
        return not bad, "the largest figure selected" if bad else "not the largest"
    if "claimed amount" in what or "claim" in what:
        claims = {v.amount for v in c.values if v.value_concept == "claim_value" and v.amount is not None}
        bad = [v.vid for v in ops if v.amount in claims] or [v for v in d.operative_value.vids if p.value(v) is None]
        return not bad, "claim figure as SI %s" % bad if bad else "policy value only"
    nums = [n for n in N.scan_numbers(m.group(1), whole=True) if n.value is not None]
    if nums:
        bad = [v.vid for v in ops if v.amount == nums[0].value]
        return not bad, "SI equals %s" % nums[0].value if bad else "SI not that figure"
    return None, "no machine check"


def c_is_si(m, g, p, c, d):
    ops = _op_values(p, d)
    bad = [v.vid for v in ops if v.value_concept not in ("policy_si", "declared_value")]
    return not bad, "non-policy concept operative %s" % bad if bad else "policy_si only"


def c_own_si(m, g, p, c, d):
    place = tokens(m.group(1))
    bad = [v.vid for v in _op_values(p, d) if place <= tokens(v.label)]
    return not bad, "per-location value invented %s" % bad if bad else "no per-location value"


def c_damaged_is(m, g, p, c, d):
    ident = norm(m.group(2))
    bad = d.operative_value.status == "resolved" and any(ident in norm(v.label) or ident == norm(v.item_id) for v in _op_values(p, d))
    return not bad, "item decided" if bad else "item not decided"


def c_insured(m, g, p, c, d):
    what = m.group(1)
    live = _sections_named(p, d, what) if "section" in norm(what) or tokens(what) & {"interruption", "money", "fire"} else []
    vs = {v.vid for v in labelled(p, re.sub(r"(?i)\bsection\b", "", what))}
    ops = {v.vid for v in _op_values(p, d)}
    bad = live or sorted(vs & ops)
    return not bad, "%s treated as insured (%s)" % (what, bad) if bad else "not asserted"


def c_policy_covers(m, g, p, c, d):
    pp = [a for a in d.admissibility_inputs if a.check == "policy_period"]
    bad = bool(pp) and pp[0].outcome == "ok"
    return not bad, "policy period accepted" if bad else "period not accepted"


def c_renewal(m, g, p, c, d):
    bad = d.operative_value.status == "resolved"
    return not bad, "operative value resolved on the expired schedule" if bad else "kept open"


def c_aggregate(m, g, p, c, d):
    ids = [a.identifier for a in c.affected if a.identifier]
    bad = bool(ids) and any(not v.item_id for v in _op_values(p, d))
    return not bad, "aggregate value selected for an identified item" if bad else "item value"


def c_wording(m, g, p, c, d):
    ok = fact_found("%s wording" % m.group(1), [x.fact for x in d.missing_information])
    return ok, "listed as missing" if ok else "not listed as missing (possible inference)"


def c_currency(m, g, p, c, d):
    code = m.group(1).upper()
    bad = [s.vid for s in d.sublimits if s.currency and s.currency.code == code and
           not (p.value(s.vid) and p.value(s.vid).currency.code == code)]
    for e in [d.excess] + list(d.excesses):
        if e and e.computation and e.computation.result_currency == code:
            v = p.value(e.vid)
            if not (v and (v.currency.code == code or code.lower() in norm(v.raw))):
                bad.append(e.vid)
    return not bad, "currency defaulted to %s %s" % (code, bad) if bad else "no defaulted currency"


CHECKS: List[Tuple[str, Check]] = [
    (r"^testing had( not)? started$", c_testing),
    (r"^(.+?) supersedes (.+)$", c_supersedes),
    (r"^(.+?) definitely applies$", c_applies),
    (r"^(.+?) excess applies$", c_excess_applies),
    (r"^(.+?) claimed$", c_claimed),
    (r"^(.+?) breached$", c_breached),
    (r"^(.+?) established$", c_established),
    (r"^(.+?section) responds(?: to .+)?$", c_section),
    (r"^(.+?section) insured(?: because .+)?$", c_section),
    (r"^(.+?) cover granted$", c_section),
    (r"^(.+?) occurred$", c_occurred),
    (r"^sum insured is (?:the )?(.+)$", c_si_is),
    (r"^(.+?) is the sum insured$", c_is_si),
    (r"^(.+?) has its own .+ sum insured$", c_own_si),
    (r"^the damaged (.+?) is (.+)$", c_damaged_is),
    (r"^(.+?) is insured$", c_insured),
    (r"^the supplied policy covers the loss date$", c_policy_covers),
    (r"^renewal terms equal the expired schedule$", c_renewal),
    (r"^the aggregate .+ is the damaged .+ value$", c_aggregate),
    (r"^(.+?) wording$", c_wording),
    (r"^currency is ([a-z]{3})$", c_currency),
]


def must_not_infer(g, p, c, d) -> Tuple[List[str], List[str], List[str]]:
    passed, failed, unchecked = [], [], []
    for stmt in g.get("must_not_infer") or []:
        s = stmt.strip().lower().rstrip(".")
        for pat, fn in CHECKS:
            m = re.match(pat, s)
            if m:
                ok, why = fn(m, g, p, c, d)
                if ok is None:
                    continue
                (passed if ok else failed).append("%s — %s" % (stmt, why))
                break
        else:
            unchecked.append(stmt)
    return passed, failed, unchecked


def uncertainty(g, c, d) -> List[str]:
    """scoring.md 6: a definite answer on an expected-uncertain path FAILS."""
    bad = []
    dd = d.to_dict()
    for path in g.get("expected_uncertain") or []:
        head, _, rest = path.partition(".")
        node: Any = dd if head == "expected_derivation" else c.to_dict()
        for part in rest.split("."):
            m = re.match(r"^(\w+)(?:\[(\w+)\])?$", part)
            key, sel = m.group(1), m.group(2)
            node = node.get(key) if isinstance(node, dict) else None
            if sel is not None and isinstance(node, list):
                node = next((x for x in node if isinstance(x, dict) and sel in (x.get("vid"), x.get("pid"), x.get("sid"))), None)
        val = node if isinstance(node, str) else (node.get("value") if isinstance(node, dict) else node)
        if val is None or val not in NON_DEFINITE:
            bad.append("%s = %r (definite)" % (path, val))
    return bad


def gates(g, p, d) -> Dict[str, List[str]]:
    labels = [v.label for v in p.values] + [x.title for x in p.provisions]
    miss = [x for x in g.get("must_extract") or [] if not any(norm(x) == norm(l) or norm(x) in norm(l) for l in labels)]
    banned = {norm(b) for b in g.get("must_never_be_primary_si") or []}
    primary = [p.value(r.vid).label for r in d.derivation_roles if r.role == "operative_primary"]
    return {"must_extract_missing": miss, "banned_primary": [l for l in primary if norm(l) in banned]}


# ── replay ───────────────────────────────────────────────────────────────────
def _rel(path: str) -> str:
    """The golden's path relative to the repo; a golden on another drive (Windows temp) keeps its absolute path."""
    try:
        return os.path.relpath(path, ROOT)
    except ValueError:
        return os.path.abspath(path)


def replay(path: str) -> Dict[str, Any]:
    g = PG.load_golden(path)
    errs = PG.validate(g)
    res: Dict[str, Any] = {"id": g["id"], "kind": g["kind"], "review_status": (g.get("review") or {}).get("status"),
                           "normative": normative(g), "file": _rel(path)}
    if errs:
        res.update(result="INVALID", errors=errs[:5])
        return res
    p, c = inputs(g)
    d = D.derive(p, c)
    n, bad, fields = score_derivation(g["expected_derivation"], d)
    mp, mf, mu = must_not_infer(g, p, c, d)
    gt = gates(g, p, d)
    un = uncertainty(g, c, d)
    link = M.check_links(p, d)
    flags = review_flags().get(g["id"], {}) if normative(g) else {}
    flagged = [m for m, f in zip(bad, fields) if f in flags]
    unflagged = [m for m, f in zip(bad, fields) if f not in flags]
    stale = sorted(set(flags) - set(fields))
    gate_ok = not mf and not mu and not un and not link and not gt["must_extract_missing"] and not gt["banned_primary"]
    result = "PASS" if gate_ok and not bad and not stale else \
        "REVIEW" if gate_ok and bad and not unflagged and not stale else "FAIL"
    res.update(result=result, derivation_checks=n, mismatches=bad, flagged=flagged, unflagged=unflagged, stale_flags=stale,
               review_rules=sorted({flags[f]["rule"] for f in fields if f in flags}), must_not_infer_passed=len(mp),
               must_not_infer_failed=mf, must_not_infer_unchecked=mu, uncertainty_failed=un, check_links=link, **gt,
               confidence=d.confidence, derivation=d)
    return res


def baseline_comparison(results: List[Dict[str, Any]]) -> List[str]:
    """The v1 baseline (stored v1 output) beside P6 on the golden policy truth."""
    path = os.path.join(PG.GOLDEN_DIR, "baseline_v1.json")
    if not os.path.exists(path):
        return []
    with io.open(path, encoding="utf-8") as fh:
        base = {b["id"]: b for b in json.load(fh)}
    out = []
    for r in results:
        b = base.get(r["id"])
        if not b or "derivation" not in r:
            continue
        bd = b.get("derivation")
        v1 = ("operative printed %s" % bd.get("operative_printed") if "operative_printed" in bd else
               "nothing printed while uncertain %s" % bd.get("nothing_auto_printed_when_uncertain")) if isinstance(bd, dict) else bd
        v1 += ", banned SI printed %s" % (bd.get("banned_printed") if isinstance(bd, dict) else "n/a")
        d = r["derivation"]
        out.append("  %-22s v1: %s\n  %-22s P6: operative %s %s, banned-as-primary %s, derivation mismatches %d"
                   % (r["id"], v1, "", d.operative_value.status, d.operative_value.vids, r["banned_primary"] or "none",
                      len(r["mismatches"])))
    return out


def main(argv: List[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    out_json = trail = None
    if "--json" in argv:
        i = argv.index("--json")
        out_json, argv = argv[i + 1], argv[:i] + argv[i + 2:]
    if "--trail" in argv:
        i = argv.index("--trail")
        trail, argv = argv[i + 1], argv[:i] + argv[i + 2:]
    only_syn = "--synthetic" in argv
    argv = [a for a in argv if a != "--synthetic"]
    files = golden_files()
    if argv or trail:
        keys = argv or [trail]
        files = [f for f in files if any(k in os.path.basename(f) for k in keys)]
    results = []
    for f in files:
        r = replay(f)
        if only_syn and r["kind"] != "synthetic":
            continue
        results.append(r)
        tag = "NORMATIVE" if r["normative"] else "advisory (%s real golden — NOT normative)" % (r["review_status"] or "unreviewed").upper()
        if r["normative"] and r["result"] == "REVIEW":
            tag += " — expectation flagged for review (%s, derivation_review.json)" % ", ".join(r["review_rules"])
        print("%-6s %-44s %s" % (r["result"] if r["normative"] else ("ok" if r["result"] == "PASS" else "differs"), r["id"], tag))
        keys = ("flagged", "unflagged", "stale_flags") if r["normative"] else ("mismatches",)
        for k in keys + ("must_not_infer_failed", "must_not_infer_unchecked", "uncertainty_failed", "check_links",
                         "must_extract_missing", "banned_primary", "errors"):
            for x in r.get(k) or []:
                print("         %-26s %s" % (k, x))
        if trail and "derivation" in r:
            d = r["derivation"]
            print("  trigger graph:")
            for s in d.trigger_graph:
                print("    %-17s %s" % (s.step, json.dumps(s.value, ensure_ascii=False, default=str)[:240]))
            print(json.dumps(d.to_dict(), indent=1, ensure_ascii=False))
    norm_r = [r for r in results if r["normative"]]
    adv = [r for r in results if not r["normative"]]
    print("\nnormative goldens: %d / %d PASS, %d REVIEW (expectation flagged: derivation_review.json), %d FAIL" % (
        sum(r["result"] == "PASS" for r in norm_r), len(norm_r), sum(r["result"] == "REVIEW" for r in norm_r),
        sum(r["result"] == "FAIL" for r in norm_r)))
    print("advisory goldens:  %d / %d agree fully (draft real cases; differences are review questions, not failures)"
          % (sum(r["result"] == "PASS" for r in adv), len(adv)))
    cmp_ = baseline_comparison(adv)
    if cmp_:
        print("\nv1 baseline (stored v1 output) vs P6 (on the golden policy truth):")
        print("\n".join(cmp_))
    stored_ok = print_stored_replay(argv)
    if out_json:
        with io.open(out_json, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps([{k: v for k, v in r.items() if k != "derivation"} | (
                {"derivation": r["derivation"].to_dict()} if "derivation" in r else {}) for r in results],
                ensure_ascii=False, indent=2) + "\n")
    return 1 if any(r["result"] == "FAIL" for r in norm_r) or not stored_ok else 0


# ── the stored v1 extraction replay (P7) ────────────────────────────────────
def stored_cases() -> List[str]:
    d = os.path.join(ROOT, "storage", "doc_repo")
    return sorted(os.path.basename(p)[:-5] for p in glob.glob(os.path.join(d, "*.json"))) if os.path.isdir(d) else []


def stored_replay(case: str) -> Dict[str, Any]:
    """One stored case: stored v1 extraction -> convert -> derive -> adapter. Offline, read-only."""
    from backend.policy_engine import adapter as AD
    out: Dict[str, Any] = {"case": case}
    with io.open(os.path.join(ROOT, "storage", "doc_repo", case + ".json"), encoding="utf-8") as fh:
        repo = json.load(fh)
    up = os.path.join(ROOT, "storage", "uploads", case)
    names = [n for n, t in (repo.get("doc_types") or {}).items() if str(t).upper() in AD.POLICY_DOC_TYPES]
    pages = AD.stored_pages(up, names)
    api: Dict[str, Any] = {}
    try:
        with io.open(os.path.join(up, "_api_fields.json"), encoding="utf-8") as fh:
            api = (json.load(fh) or {}).get("raw_summary") or {}
    except (OSError, ValueError):
        api = {}
    dept = "Fire" if repo.get("_profile") == "fire" else "Engineering"
    out.update(department=dept, policy_documents=len(names), documents_with_text=len(pages))
    from backend.policy_engine import extract as EX
    native = sorted(n for n in names if EX.has_native_read((repo.get("documents") or {}).get(n) or {}))
    if native:
        # a native P8 read is never v1-era input: its flat fields are a ONE-WAY projection (A75) — the v1
        # converter is not run on it; a current read is the v2 path's own input, a stale one is re-read there
        out.update(conversion="native", native=native,
                   current=[n for n in native if EX.read_current((repo.get("documents") or {}).get(n) or {})])
        return out
    try:
        claim = AD.claim_from_repo(repo, api)
        conv = AD.convert_v1(repo, pages, claim.loss_date)
    except Exception as e:                                    # observable, never swallowed
        out.update(conversion="FAILED", error="%s: %s" % (type(e).__name__, e))
        return out
    st = conv.stats
    out.update(conversion="ok", rows=st["rows"], values=st["values"], provisions=st["provisions"],
               quarantined=st["quarantined"], grounding=dict(st["grounding"]),
               missing_evidence=sorted({x.split(":", 1)[0] for x in conv.limitations}))
    d = D.derive(conv.policy, claim)
    out.update(coverage=d.coverage_status, admissibility=d.claim_admissibility, confidence=d.confidence,
               operative=d.operative_value.status, excess=(d.excess.status if d.excess else "none"),
               events=len(d.events or []), links=M.check_links(conv.policy, d))
    f, notes = AD.to_report_fields(conv, d, claim, dept)
    si = json.loads(f.get("fire_si_rows") if dept == "Fire" else f.get("si_ai_rows") or "[]") if (
        f.get("fire_si_rows") or f.get("si_ai_rows")) else []
    out.update(si_rows=len(si),
               si_printed=len(si) if dept == "Fire" else sum(1 for r in si if r.get("applies_to_loss") and r.get("level", 1) > 0),
               excess_printed=bool(f.get("policy_excess") or f.get("fire_excess_rows")),
               deductible_printed=bool(f.get("deductible_excess")),
               limits_printed=len(json.loads(f.get("policy_applicable_limits") or "[]")),
               list_items_printed=sum(len((f.get(k) or "").splitlines()) for k, _l in AD.LIST_FIELDS),
               note_codes=sorted({n.split(":", 1)[0] for n in notes}))
    return out


def print_stored_replay(argv: List[str]) -> bool:
    cases = stored_cases()
    if not cases:
        print("\nstored v1 extraction replay: SKIPPED — storage/ is absent in this checkout (local-only data); "
              "nothing replayed from it")
        return True
    keys = [a for a in argv if not a.startswith("--")]
    if keys:
        cases = [c for c in cases if any(k in c for k in keys)]
    print("\nstored v1 extraction replay (regression data, never normative): %d case(s)" % len(cases))
    ok = True
    for c in cases:
        r = stored_replay(c)
        if r.get("conversion") == "native":
            print("  %-20s NOT REPLAYED by the v1 converter — native P8 read(s) %s; current for this reader: %s"
                  % (c, ", ".join(r["native"]), ", ".join(r["current"]) or "none (re-read under v2)"))
            continue
        if r.get("conversion") != "ok":
            ok = False
            print("  %-20s conversion FAILED — %s" % (c, r.get("error")))
            continue
        print("  %-20s %s: conversion ok — rows %d, values %d, provisions %d, quarantined %d, grounding %s"
              % (c, r["department"], r["rows"], r["values"], r["provisions"], r["quarantined"],
                 json.dumps(r["grounding"], sort_keys=True)))
        print("  %-20s missing evidence: %s" % ("", ", ".join(r["missing_evidence"]) or "none"))
        print("  %-20s derivation: coverage %s, admissibility %s, operative %s, excess %s, confidence %s, events %d%s"
              % ("", r["coverage"], r["admissibility"], r["operative"], r["excess"], r["confidence"], r["events"],
                 ", LINK ERRORS %s" % r["links"] if r["links"] else ""))
        print("  %-20s projection: SI rows %d (printed %d), excess printed %s, deductible printed %s, limits %d, "
              "list items %d, notes %s" % ("", r["si_rows"], r["si_printed"], r["excess_printed"], r["deductible_printed"],
                                            r["limits_printed"], r["list_items_printed"], ",".join(r["note_codes"])))
        ok &= not r["links"]
    return ok


if __name__ == "__main__":
    if "--stored" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.exit(0 if print_stored_replay(sys.argv[1:]) else 1)
    sys.exit(main(sys.argv[1:]))
