"""Policy golden specification — loader and validator (P0A.1).

Shared by tools/test_policy_golden_spec.py and tools/policy_scorecard.py.
Offline, stdlib + jsonschema (declared in requirements-dev.txt); imports nothing
from backend/.

    backend/data/policy_ontology.json   the ONE source of every enum
                              kind=control -> closed enum
                              kind=domain  -> listed value OR {value, recognition: unknown}
    golden.schema.json        structure; {"x-ontology": KEY} nodes resolved from the ontology
    load_golden(path)         golden with policy_truth_ref inlined (scenario goldens share
                              one policy truth file)
    validate(golden)          -> list of error strings ([] = valid)

semantic_errors() adds what a JSON schema cannot express: ids that must exist,
derivation-role limits, the must_never_be_primary_si gate on the expected answer,
unknown-term discipline, and "a printed heading is not cover" for engaged sections.
For a NORMATIVE golden it also runs sufficiency_errors(), the golden-sufficiency guard
(P6 normalisation): a definite contractual result needs evidence of the kind it needs in
the golden's OWN truth — never a program / section family name.
"""
from __future__ import annotations

import copy
import io
import json
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple

import jsonschema

GOLDEN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "policy")
# The production ontology is the ONE source (P1 moved it out of tools/).
ONTOLOGY_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "backend", "data", "policy_ontology.json")
# Read as DATA by the sufficiency guard: the same phrase / peril / stage / interest tables the engine reads.
TAXONOMY_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "backend", "data", "policy_taxonomy.json")
SCHEMA_PATH = os.path.join(GOLDEN_DIR, "golden.schema.json")


def _load(path: str) -> Any:
    with io.open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_ontology() -> Dict[str, Any]:
    return {k: v for k, v in _load(ONTOLOGY_PATH).items()
            if isinstance(v, dict) and "values" in v}


def resolved_schema(ontology: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    onto = ontology or load_ontology()
    schema = copy.deepcopy(_load(SCHEMA_PATH))

    def walk(node):
        if isinstance(node, dict):
            if "x-ontology" in node:
                key = node["x-ontology"]
                if key not in onto:
                    raise KeyError("schema references unknown ontology key %r" % key)
                ent = onto[key]
                if ent["kind"] == "domain":
                    return {"anyOf": [{"enum": list(ent["values"])},
                                      {"$ref": "#/$defs/unknown_term"}]}
                return {"enum": list(ent["values"])}
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


def load_golden(path: str) -> Dict[str, Any]:
    """A golden with its policy_truth_ref (relative to the golden file) inlined."""
    g = _load(path)
    ref = g.get("policy_truth_ref")
    if ref:
        g = dict(g)
        g["policy_truth"] = _load(os.path.join(os.path.dirname(path), ref))
        del g["policy_truth_ref"]
    return g


def _term(v: Any) -> str:
    return v["value"] if isinstance(v, dict) else str(v or "")


def semantic_errors(g: Dict[str, Any], ontology: Dict[str, Any]) -> List[str]:
    errs: List[str] = []
    pt, ed = g.get("policy_truth") or {}, g.get("expected_derivation") or {}
    values = {v["vid"]: v for v in pt.get("values") or []}
    pids = {p["pid"] for p in pt.get("provisions") or []}
    sections = {s["sid"]: s for s in pt.get("sections") or []}
    known_ids = set(values) | pids | set(sections)

    # An unknown domain term must really be unknown: a listed value is written plainly.
    # ponytail: checked against the union of all domain lists, per-field lists if a
    # collision between two domains ever matters.
    listed = set()
    for ent in ontology.values():
        if ent["kind"] == "domain":
            listed |= set(ent["values"])

    def scan(node, path):
        if isinstance(node, dict):
            if node.get("recognition") == "unknown" and set(node) == {"value", "recognition"}:
                if node["value"] in listed:
                    errs.append("%s: %r is a listed ontology value; write it plainly"
                                % (path, node["value"]))
                return
            for k, v in node.items():
                scan(v, path + "/" + k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                scan(v, "%s/%d" % (path, i))
    scan(g, "")

    for s in ed.get("applicable_sections") or []:
        sec = sections.get(s["sid"])
        if sec is None:
            errs.append("applicable section %r not in policy_truth.sections" % s["sid"])
        elif sec["insuring_status"] != "granted":
            errs.append("applicable section %r has insuring_status %s — a printed heading is not cover"
                        % (s["sid"], sec["insuring_status"]))
    for vid in (ed.get("operative_value") or {}).get("vids") or []:
        if vid not in values:
            errs.append("operative_value vid %r not in policy_truth.values" % vid)

    never = set(ontology["never_operative_primary"]["values"])
    banned = {x.strip().lower() for x in g.get("must_never_be_primary_si") or []}
    for r in ed.get("derivation_roles") or []:
        v = values.get(r["vid"])
        if v is None:
            errs.append("derivation_roles vid %r not in policy_truth.values" % r["vid"])
            continue
        if r["role"] in ("operative_primary", "operative_primary_candidate"):
            if v["value_concept"] in never:
                errs.append("%s has value_concept %s and cannot be %s"
                            % (r["vid"], v["value_concept"], r["role"]))
            if v["label"].strip().lower() in banned:
                errs.append("%s (%s) is in must_never_be_primary_si but is %s"
                            % (r["vid"], v["label"], r["role"]))

    for key in ("sublimits", "addons", "exclusions", "warranties", "section_decisions"):
        for item in ed.get(key) or []:
            ref = item.get("vid") or item.get("pid") or item.get("sid")
            if ref not in known_ids:
                errs.append("%s refers to %r, not in policy_truth" % (key, ref))
    exc = ed.get("excess") or {}
    for ref in ([exc.get("vid")] if exc.get("vid") else []) + list(exc.get("candidates") or []):
        if ref not in values:
            errs.append("excess refers to %r, not in policy_truth.values" % ref)
    for rel in pt.get("relations") or []:
        for end in ("source", "target"):
            if rel[end] not in known_ids:
                errs.append("relation %s %r not in policy_truth" % (end, rel[end]))
    if normative(g):
        errs += sufficiency_errors(g, ontology)
    return errs


def normative(g: Dict[str, Any]) -> bool:
    """A synthetic golden, or a real golden whose review status is 'confirmed' (a DRAFT is advisory)."""
    return g.get("kind") == "synthetic" or (g.get("review") or {}).get("status") == "confirmed"


def load_taxonomy() -> Dict[str, Any]:
    return _load(TAXONOMY_PATH)


def _txv(tax: Dict[str, Any], key: str) -> Any:
    ent = tax[key]
    return ent["values"] if isinstance(ent, dict) and "values" in ent else ent


def _norm(s: Any) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in str(s or "").lower().replace("&", " and ")).split())


def _found(words: List[str], phrase: str) -> List[int]:
    pw = _norm(phrase).split()
    return [i for i in range(len(words) - len(pw) + 1) if pw and words[i:i + len(pw)] == pw]


def _has(text: Any, phrases: List[str]) -> bool:
    w = _norm(text).split()
    return any(_found(w, p) for p in phrases)


def _grant_reading(text: Any, tax: Dict[str, Any]) -> Tuple[Set[str], bool, bool]:
    """(peril groups named, all-risks basis, legal-liability grant) — the golden's own policy wording read
    literally, clause by clause, each clause only up to its first exclusion marker. An INDEPENDENT reading
    of the same reference tables the engine uses (the guard imports nothing from backend/)."""
    groups: Set[str] = set()
    all_risks = liability = False
    marks = [_norm(m).split() for m in _txv(tax, "wording_exclusion_markers")]
    for clause in re.split(r"[.;:\n\r]+", str(text or "")):
        w = _norm(clause).split()
        cut = next((i for i in range(len(w)) if any(w[i:i + len(m)] == m or (len(m) == 1 and w[i].startswith(m[0]))
                                                    for m in marks)), len(w))
        head = " ".join(w[:cut])
        for ent in _txv(tax, "stated_peril_signals"):
            if _has(head, ent["signals"]):
                groups |= set(ent["groups"])
        all_risks = all_risks or _has(head, _txv(tax, "all_risks_signals"))
        liability = liability or _has(head, _txv(tax, "liability_signals"))
    return groups, all_risks, liability


_OUTSIDE_PERIOD = ("before_inception", "after_expiry", "in_break")


def period_position(state: Dict[str, Any], loss_date: Optional[str]) -> Optional[str]:
    """Where the loss date lies against the golden's policy state — in_period / in_extension / before_inception /
    after_expiry / in_break; 'conflict' when a stated status and the printed dates disagree; None when the golden
    does not establish it. The engine's validity reading, done independently."""
    stated = state.get("status_at_loss")
    per = state.get("period") or []
    if len(per) == 2 and loss_date:
        ld = loss_date[:10]
        if any(len(bp) == 2 and bp[0][:10] <= ld <= bp[1][:10] for bp in state.get("break_periods") or []):
            computed = "in_break"
        elif ld < per[0][:10]:
            computed = "before_inception"
        elif ld > per[1][:10]:
            computed = "after_expiry"
        else:
            computed = "in_period"
        if stated == "in_extension" and computed in ("after_expiry", "in_period"):
            return "in_extension"
        return "conflict" if stated not in (None, "unresolved", computed) else computed
    if loss_date and stated not in (None, "unresolved"):
        return stated
    return None


def sufficiency_errors(g: Dict[str, Any], ontology: Dict[str, Any],
                       taxonomy: Optional[Dict[str, Any]] = None) -> List[str]:
    """THE GOLDEN-SUFFICIENCY GUARD (P6 normalisation). A NORMATIVE golden may assert a definite contractual
    result only when its OWN policy_truth / claim_truth carries evidence of the KIND that result needs. A
    program / section family name is never such evidence: reference taxonomy may propose a candidate, it never
    creates a grant, exclusion, condition, breach, stage scope or section response (A26).

    Structural and generic: it reads record kinds — a cover indicator, present insuring wording, a stated
    scope, present provision wording, a stated claim fact — and names no golden, case, insurer or family.
    The replay (tools/policy_replay.py) then proves the engine reaches the result FROM that evidence.

      grant      coverage 'covered' / prima facie admissibility: every applicable primary / liability section
                 carries grant evidence (indicator granting it, present insuring wording or stated peril scope,
                 a granted peril extension); a consequential / extension section's material-damage cover does
      period     prima facie admissibility (or a mixture): the policy period and the loss date are supplied
      liability  a liability section applies only on a stated third-party loss; a consequential one on stated BI
      exclusion  a definite effect needs the exclusion's own wording; a definite engagement a stated cause
      warranty   never an expected breach; 'verified' needs an observed fact; a known consequence its wording
      stage      a stage-specific limit result needs the stated loss stage, and a limit 'as per' a named clause
                 that clause's wording + stated stage scope; a stage-scoped section decision a stated scope
      add-on     a triggered state needs the extension granted and its section's cover evidenced (or an expense)
      negative   a section 'not engaged' / coverage 'not_granted' needs, per section, a stated negating fact
                 (not insured, a stated scope + the claim fact it is compared with, a denying indicator, the
                 claim stating its interest did not occur / is not claimed) — an unknown is never a 'no' (A25)

    DIRECTION, never presence (A44 – A47): evidence counts only when it points the way the expectation does —
    a scope negates only when the claim fact is definitively OUTSIDE it (inside / possible / boundary / unknown
    never negate); a denying indicator only for the loss's own peril; an interest is never a cause; the loss
    date must lie where the expected admissibility says; a positive never stands against a negating fact."""
    tax = taxonomy or load_taxonomy()
    errs: List[str] = []
    pt, ct, ed = g.get("policy_truth") or {}, g.get("claim_truth") or {}, g.get("expected_derivation") or {}
    secs = {s["sid"]: s for s in pt.get("sections") or []}
    vals = {v["vid"]: v for v in pt.get("values") or []}
    provs = {p["pid"]: p for p in pt.get("provisions") or []}
    insuring = set(_txv(tax, "insuring_provision_types"))
    extending = set(_txv(tax, "peril_extension_provision_types"))
    grants_st, denies_st = set(tax["indicator_states"]["grants"]), set(tax["indicator_states"]["denies"])
    kinds = {i: k for k, ints in tax["interest_kinds"].items() if k != "_doc" for i in ints}
    subj_int = {k: v for k, v in tax["subject_interest"].items() if k != "_doc"}
    parents = {k: set(v) for k, v in tax["subject_parents"].items() if k != "_doc"}
    policy_src = set(ontology["policy_sources"]["values"])

    def err(msg: str) -> None:
        errs.append("sufficiency: " + msg)

    def from_policy(rec: Dict[str, Any]) -> bool:
        return (rec.get("origin") or {}).get("source_type") in policy_src

    def present(pr: Optional[Dict[str, Any]]) -> bool:
        return bool(pr) and pr.get("wording_status") == "present" and from_policy(pr)

    def worded(pr: Optional[Dict[str, Any]]) -> bool:
        return present(pr) and bool((pr.get("wording") or "").strip())

    def in_section(rec: Dict[str, Any], sid: Optional[str]) -> bool:
        return rec.get("sid") in (None, sid)

    physical = [sid for sid, s in secs.items() if kinds.get(s["interest"]) == "physical" and s["insuring_status"] == "granted"]
    pgr = {k: v for k, v in tax["peril_groups"].items() if k != "_doc"}
    peril = ct.get("normalized_peril")
    peril_known = isinstance(peril, str) and peril != "unknown"
    claim_groups = set(pgr.get(peril, {}).get("direct", [])) if peril_known else set()
    stage = ct.get("risk_stage")
    stage_known = isinstance(stage, str) and stage not in set(_txv(tax, "neutral_stages"))

    claim_possible = set(pgr.get(peril, {}).get("possible", [])) if peril_known else set()

    def peril_fit(stated_perils: Any) -> str:
        """yes | maybe | no | unknown — the claim's peril against a STATED peril scope (claim-peril terms): inside
        when it belongs to every group a stated peril belongs to; maybe when only its POSSIBLE groups complete
        that (the wording decides); no otherwise — a shared umbrella never reaches a sibling (A39). An unknown
        peril is 'unknown', never 'no' (A25)."""
        if not peril_known:
            return "unknown"
        fit = "no"
        for s in stated_perils or []:
            sg = set(pgr.get(s, {}).get("direct", [])) if isinstance(s, str) else set()
            if s == peril or (sg and sg <= claim_groups):
                return "yes"
            if sg and sg <= claim_groups | claim_possible:
                fit = "maybe"
        return fit

    def of_kind(stated_perils: Any) -> bool:
        return peril_fit(stated_perils) == "yes"

    def granting(v: Dict[str, Any]) -> bool:
        return from_policy(v) and (v["value_state"] in grants_st or (v["value_state"] == "figure"
                                                                    and (v["amount"] is None or v["amount"] > 0)))

    def grant_evidence(sid: Optional[str], liability_role: bool = False) -> List[str]:
        """Records of policy_truth that grant THIS loss's peril for the section (or state an all-risks / a
        legal-liability grant): read literally from the golden's own indicators, wording and stated scopes."""
        ids = []
        for v in vals.values():
            if not in_section(v, sid) or not granting(v):
                continue
            if v["value_concept"] == "cover_indicator" and v["value_state"] in grants_st:
                named = {x for ent in tax["cover_indicator_signals"] if _has(v["label"], ent["signals"]) for x in ent["groups"]}
                if named & claim_groups:
                    ids.append(v["vid"])
            elif v["value_concept"] == "addon_limit" and _grant_reading(v["label"], tax)[0] & claim_groups:
                ids.append(v["vid"])
        for pr in provs.values():
            if not present(pr) or not in_section(pr, sid):
                continue
            if pr["provision_type"] in insuring:
                named, all_risks, liability = _grant_reading(pr.get("wording"), tax)
                if all_risks or named & claim_groups or (liability_role and liability) \
                        or of_kind((pr.get("scopes") or {}).get("peril_scope")):
                    ids.append(pr["pid"])
            elif pr["provision_type"] in extending and \
                    _grant_reading("%s. %s" % (pr["title"], pr.get("wording") or ""), tax)[0] & claim_groups:
                ids.append(pr["pid"])
        if sid and of_kind(((secs.get(sid) or {}).get("scopes") or {}).get("peril_scope")):
            ids.append(sid)
        return ids

    # the claim's own wording placing the property (the taxonomy's placing facts, intersected — A42), and a
    # transit peril placing it in a conveyance
    texts = [ct.get("reported_cause") or ""] + [a.get("item") or "" for a in ct.get("affected") or []]
    guards = [_norm(x).split() for x in _txv(tax, "position_guards")]
    placed: Optional[Set[str]] = None
    for kind, spec in tax["position_signals"].items():
        if kind == "_doc":
            continue
        hit = False
        for t in texts:
            for clause in re.split(r"[.;:,\n\r]+", t):
                w = _norm(clause).split()
                hit = hit or any(not any(w[max(0, i - len(gd)):i] == gd for gd in guards)
                                 for p in spec["phrases"] for i in _found(w, p))
        if hit:
            placed = set(spec["stages"]) if placed is None else placed & set(spec["stages"])
    if peril_known and peril in _txv(tax, "transit_perils"):
        conv = set(_txv(tax, "conveyance_stages"))
        placed = conv if placed is None else placed & conv
    regimes = {k: set(v) for k, v in tax["regimes"].items() if k != "_doc"}
    families = {k: v for k, v in tax["section_families"].items() if k != "_doc"}
    extends = [a for a in tax["addons"] if a.get("extends_scope")]

    def stage_fit(scope: Set[str]) -> str:
        """yes | no | unknown — the loss stage against a set of stages: from the stated loss stage, else the
        claim's placing facts (wholly inside / wholly outside); otherwise unknown, never 'no' (A25)."""
        if stage_known:
            return "yes" if stage in scope else "no"
        if placed:
            return "yes" if placed <= scope else "no" if not placed & scope else "unknown"
        return "unknown"

    def outside_stages(literal: Set[str], boundary: Set[str]) -> bool:
        """The loss is DEFINITIVELY outside a stated stage scope: outside its literal stages AND its boundary (a
        boundary stage is the wording's question, 'maybe' — A23)."""
        return bool(literal) and stage_fit(literal | boundary) == "no"

    def ext_stages(sid: str) -> Set[str]:
        """Stages a granted extension of the section literally adds to its scope."""
        return {s for v in vals.values() if v["value_concept"] == "addon_limit" and in_section(v, sid) and granting(v)
                for a in extends if _has(v["label"], a["signals"]) for s in a.get("stages", [])}

    def sec_stages(sid: str) -> Tuple[Set[str], Set[str]]:
        """(literal stages incl. granted extensions, boundary) the section STATES; empty when it states none."""
        sc = (secs.get(sid) or {}).get("scopes") or {}
        stated = {s for s in sc.get("stage_scope") or [] if isinstance(s, str)}
        if not stated:
            return set(), set()
        stated |= ext_stages(sid)
        return stated, {s for s in sc.get("stage_boundary") or [] if isinstance(s, str)} - stated

    def within_stage(sid: str) -> bool:
        """The loss lies within the section's stage scope — stated, or its family's candidate regime (which may
        route, never answer the stage): a stated loss stage inside it, or placing facts wholly inside it."""
        sec = secs[sid]
        stated = {s for s in (sec.get("scopes") or {}).get("stage_scope") or [] if isinstance(s, str)}
        fam = sec.get("family")
        regime = (families.get(fam) or {}).get("regime") if isinstance(fam, str) else None
        scope = set(stated or regimes.get(regime, set()))
        if not scope:
            return True
        return stage_fit(scope | ext_stages(sid)) == "yes"
    interests = {i["interest"]: i for i in ct.get("interests") or []}
    brief = {"liability": "third_party_damage", "business_interruption": "bi_loss"}

    def stated(interest: str, dim: str, value: str) -> bool:
        if (interests.get(interest) or {}).get(dim) == value:
            return True
        return dim == "occurred" and interest in brief and ct.get(brief[interest]) == value

    def affected_interest(a: Dict[str, Any]) -> str:
        sm = a.get("subject_matter")
        return subj_int.get(sm, "material_damage") if isinstance(sm, str) else "material_damage"

    affected = ct.get("affected") or []

    def outside_subjects(sec: Dict[str, Any]) -> bool:
        """Every damaged item of the section's interest is a stated subject matter the section does not insure."""
        key = "money" if sec["interest"] == "money" else "material_damage"
        sm = {x for x in sec.get("subject_matters") or [] if isinstance(x, str)}
        items = [a for a in affected if affected_interest(a) == key]
        if not sm or not items or sm <= set(_txv(tax, "transit_subject_matters")):
            # a transit section insuring cargo may insure any property while carried: never 'outside' (A47)
            return False
        for a in items:
            f = a.get("subject_matter")
            if not isinstance(f, str) or f in sm or parents.get(f, set()) & sm or any(f in parents.get(s, set()) for s in sm):
                return False
        return True

    def negated(sid: str) -> bool:
        """A stated fact makes the section definitively not respond to this claim (A25: never an unknown)."""
        sec = secs.get(sid)
        if sec is None or sec["insuring_status"] != "granted":
            return True
        kind, ints = kinds.get(sec["interest"]), sec["interest"]
        if kind == "physical":
            key = "money" if ints == "money" else "material_damage"
            if stated(key, "occurred", "false") or stated(key, "claimed", "false") or outside_subjects(sec):
                return True
        elif kind == "liability":
            if stated("liability", "occurred", "false") or stated("liability", "claimed", "false"):
                return True
        elif kind == "consequential":
            if stated(ints, "occurred", "false") or stated("business_interruption", "occurred", "false") \
                    or stated(ints, "claimed", "false") or stated("material_damage", "occurred", "false"):
                return True
        # A44: a stated scope negates only when the claim fact is DEFINITIVELY outside EVERY stated scope of the
        # section (its own + its insuring provisions'); inside / maybe / boundary / unknown never negate
        stated_perils = stated_peril_scope(sid)
        if stated_perils and peril_fit(stated_perils) == "no":
            return True
        if outside_stages(*sec_stages(sid)):
            return True
        # A45: a denying indicator negates only when it names THIS loss's peril and nothing grants it
        return bool(denying(sid)) and not grant_evidence(sid)

    def stated_peril_scope(sid: str) -> List[Any]:
        sc = (secs.get(sid) or {}).get("scopes") or {}
        return list(sc.get("peril_scope") or []) + [p for pr in provs.values() if present(pr) and pr["provision_type"] in insuring
                                                    and in_section(pr, sid) for p in (pr.get("scopes") or {}).get("peril_scope") or []]

    def denying(sid: str) -> List[str]:
        """Denying cover indicators of the section whose label names a group THIS loss's peril belongs to."""
        return [v["vid"] for v in vals.values() if v["value_concept"] == "cover_indicator" and v["value_state"] in denies_st
                and in_section(v, sid) and from_policy(v)
                and {x for ent in tax["cover_indicator_signals"] if _has(v["label"], ent["signals"]) for x in ent["groups"]}
                & claim_groups]

    def limit_stages(v: Dict[str, Any], refs: List[Dict[str, Any]]) -> Tuple[Set[str], Set[str]]:
        """(literal, boundary) stage scope of a limit: its own stated scope, else the stated scope of the worded
        clause it names, else the carriage words of its own label (a per-conveyance limit runs in a conveyance)."""
        for sc in [v.get("scopes") or {}] + [pr.get("scopes") or {} for pr in refs if worded(pr)]:
            lit = {x for x in sc.get("stage_scope") or [] if isinstance(x, str)}
            if lit:
                return lit, {x for x in sc.get("stage_boundary") or [] if isinstance(x, str)} - lit
        if _has(v.get("label"), tax["limit_kind_signals"].get("conveyance", [])):
            return set(_txv(tax, "conveyance_stages")), set(_txv(tax, "boundary_stages"))
        return set(), set()

    def excess_alternatives(v: Dict[str, Any]) -> List[List[str]]:
        """The selected excess's own scope as alternatives, each a list of dimension fits (yes / maybe / no /
        unknown): its stated scopes, else its label read literally — a peril word only beside a condition marker,
        '/'-separated parts alternatives. Empty when nothing in it states a scope."""
        sc = v.get("scopes") or {}
        stated_p = [x for x in sc.get("peril_scope") or [] if isinstance(x, str)]
        lit = {x for x in sc.get("stage_scope") or [] if isinstance(x, str)}
        if stated_p or lit:
            return [([peril_fit(stated_p)] if stated_p else []) + ([stage_fit(lit)] if lit else [])]
        text = str(v.get("label") or "")
        for sep in _txv(tax, "scope_alternative_separators"):
            text = text.replace(sep, "\x1f")
        mk = tax["excess_condition_markers"]
        alts = []
        for seg in text.split("\x1f"):
            w = _norm(seg).split()
            groups: Set[str] = set()
            for ent in _txv(tax, "excess_peril_signals"):
                for sig in ent["signals"]:
                    n = len(_norm(sig).split())
                    for i in _found(w, sig):
                        before = " ".join(w[max(0, i - 4):i])
                        if any(x in mk["after"] for x in w[i + n:i + n + 3]) or any(before.endswith(_norm(b)) for b in mk["before"]):
                            groups |= set(ent["groups"])
            stages = {s for ent in _txv(tax, "excess_stage_signals") if _has(seg, ent["signals"]) for s in ent["stages"]}
            dims = ([("yes" if groups & claim_groups else "no") if peril_known else "unknown"] if groups else []) \
                + ([stage_fit(stages)] if stages else [])
            if dims:
                alts.append(dims)
        return alts

    apps = ed.get("applicable_sections") or []
    cov, adm = ed.get("coverage_status"), ed.get("claim_admissibility")

    # grant — a definite coverage result reads the policy, never a family name; and never the stage silently
    if cov == "covered" or adm == "prima_facie_admissible":
        if not apps:
            err("coverage 'covered' / prima facie admissibility with no applicable section")
        for s in apps:
            if s["role"] in ("primary", "liability"):
                if s["role"] == "primary" and not peril_known:
                    err("%s: 'covered' needs the claim's stated peril — an unknown cause is never covered" % s["sid"])
                elif not grant_evidence(s["sid"], s["role"] == "liability"):
                    err("%s (%s): the expected cover rests on no grant evidence for THIS loss (%s) in policy_truth — a cover "
                        "indicator naming its peril, present insuring wording naming it (or an all-risks / legal-liability "
                        "grant), a stated peril scope of its kind, or a granted peril extension is needed; a program / "
                        "section family name is never evidence" % (s["sid"], secs.get(s["sid"], {}).get("family"), peril))
                if s["role"] == "primary" and denying(s["sid"]):
                    err("%s: 'covered' while an indicator denies cover for this loss's peril (%s) — a clash is the "
                        "wording's to settle (A45)" % (s["sid"], ", ".join(denying(s["sid"]))))
                if s["role"] == "primary" and s["sid"] in secs and not within_stage(s["sid"]):
                    err("%s: its cover runs in a stage scope (stated or its family's candidate regime); the claim neither states "
                        "a loss stage inside it nor places the property wholly inside it — the stage is never answered "
                        "silently (A35)" % s["sid"])
            elif not any(grant_evidence(p) for p in physical):
                err("%s (%s): its cover follows material-damage cover, and no material-damage section carries grant evidence "
                    "for this loss" % (s["sid"], s["role"]))
    # period — admissibility is never concluded past an input the golden does not supply, and the inputs it does
    # supply must point the way the expectation does (A47)
    st = pt.get("state") or {}
    position = period_position(st, ct.get("loss_date"))
    if adm in ("prima_facie_admissible", "mixed"):
        if not (len(st.get("period") or []) == 2 or st.get("status_at_loss") not in (None, "unresolved")):
            err("prima facie admissibility needs the policy period (policy_truth.state): an input the golden does not "
                "supply is never 'ok'")
        if not ct.get("loss_date"):
            err("prima facie admissibility needs the loss date")
        if position == "conflict":
            err("the stated status at loss and the printed period / loss date disagree — admissibility is not concluded")
        elif position in _OUTSIDE_PERIOD:
            err("'%s' with the loss outside the policy period (%s)" % (adm, position))
    # a loss before inception / after expiry leaves the OPERATIVE policy unconfirmed (a renewal may be it): it
    # supports neither direction; only a break period the policy states is a definite period failure
    if adm == "prima_facie_not_admissible" and position != "in_break" and cov not in ("not_granted", "excluded"):
        err("'prima facie not admissible' needs a stated basis: the loss in a stated break period, or coverage "
            "'not_granted' / 'excluded' — the period position here is %s (before inception / after expiry leaves the "
            "operative policy unconfirmed)" % (position or "not established"))
    # positive responses — never against a stated negating fact (A47)
    for sid in dict.fromkeys([s["sid"] for s in apps] + [d["sid"] for d in ed.get("section_decisions") or []
                                                         if d["engaged"] == "true"]):
        if sid in secs and negated(sid):
            err("%s: expected to respond, but a stated fact rules it out for this claim (its insuring status, a stated "
                "scope the claim falls outside, a denying indicator for this peril, or the interest stated not lost)" % sid)
    # liability / consequential response — on a stated loss of that interest
    for s in apps:
        if s["role"] == "liability" and not (stated("liability", "occurred", "true")
                                             or any(affected_interest(a) == "liability" for a in affected)):
            err("%s: a liability section responds only to a STATED third-party loss" % s["sid"])
        if s["role"] == "consequential" and not (stated(s["interest"], "occurred", "true") or stated("business_interruption", "occurred", "true")
                                                 or stated(s["interest"], "claimed", "true")
                                                 or any(affected_interest(a) == "business_interruption" for a in affected)):
            err("%s: a consequential section responds only to a STATED interruption" % s["sid"])
    # exclusions — a definite effect reads the exclusion's own wording; a definite engagement the claim fact the
    # exclusion turns on (A46: an interest exclusion the interest, any other the stated CAUSE — an interest is not
    # a cause), in the direction expected (A47)
    for x in ed.get("exclusions") or []:
        pr = provs.get(x["pid"])
        eng = x["engagement"]
        if x["effect"] in ("excludes", "restricts") and not worded(pr):
            err("exclusion %s: a definite effect (%s) needs the exclusion's own wording in policy_truth" % (x["pid"], x["effect"]))
        if x["effect"] in ("excludes", "restricts") and eng != "direct":
            err("exclusion %s: effect '%s' needs engagement 'direct', not '%s'" % (x["pid"], x["effect"], eng))
        if eng not in ("direct", "not_triggered"):
            continue
        if pr and pr.get("sid") in secs and negated(pr["sid"]):
            if eng == "direct":
                err("exclusion %s: 'direct' in a section a stated fact rules out for this claim" % x["pid"])
            continue
        text = "%s. %s" % ((pr or {}).get("title") or "", (pr or {}).get("wording") or "")
        concepts = [c for c in tax["exclusions"] if _has(text, c["signals"])]
        ei = {i for c in concepts for i in c.get("engaging_interests") or []}
        if ei:
            if eng == "direct" and not any(stated(i, "claimed", "true") for i in ei):
                err("exclusion %s: 'direct' needs the interest it turns on (%s) stated as claimed" % (x["pid"], ", ".join(sorted(ei))))
            if eng == "not_triggered" and not all(stated(i, "claimed", "false") or stated(i, "occurred", "false") for i in ei):
                err("exclusion %s: 'not_triggered' needs the interest it turns on (%s) stated not lost / not claimed"
                    % (x["pid"], ", ".join(sorted(ei))))
            continue
        if not peril_known:
            err("exclusion %s: a definite engagement (%s) needs the claim's stated cause — an unknown cause decides nothing, "
                "and a known interest is not a cause" % (x["pid"], eng))
            continue
        named = {grp for ent in _txv(tax, "stated_peril_signals") if _has(text, ent["signals"]) for grp in ent["groups"]}
        ep = {p for c in concepts for p in c.get("engaging_perils") or []}
        connects = peril in ep or bool(named & claim_groups)
        mechanism = [w for c in concepts if peril in (c.get("engaging_perils") or []) for w in c.get("cause_phrases") or []]
        if eng == "direct" and not connects:
            err("exclusion %s: 'direct' but its own text names nothing the claim's cause (%s) belongs to" % (x["pid"], peril))
        elif eng == "direct" and mechanism and not _has(ct.get("reported_cause"), mechanism):
            err("exclusion %s: 'direct' needs the stated cause to show the mechanism it turns on" % x["pid"])
        if eng == "not_triggered" and not (concepts or named):
            err("exclusion %s: 'not_triggered' for an exclusion nothing in its own text characterises — its wording decides"
                % x["pid"])
        elif eng == "not_triggered" and (connects or named & claim_possible):
            err("exclusion %s: 'not_triggered' but its own text names the claim's cause (%s)" % (x["pid"], peril))
    if cov == "excluded" and not any(x["effect"] == "excludes" for x in ed.get("exclusions") or []):
        err("coverage 'excluded' needs an expected exclusion whose effect is 'excludes'")
    # warranties / conditions — presence is not breach; compliance is observed, a consequence is worded
    for w in ed.get("warranties") or []:
        pr = provs.get(w["pid"])
        if w["compliance"] == "breached":
            err("warranty %s: a breach is never inferred — a golden may not expect one" % w["pid"])
        if w["compliance"] == "verified":
            err("warranty %s: 'verified' compliance needs an OBSERVED claim fact, which claim_truth does not carry" % w["pid"])
        if w["applicable"] in ("true", "false") and not present(pr):
            err("warranty %s: a definite applicability needs the provision present in policy_truth" % w["pid"])
        if w["applicable"] == "true" and pr and pr.get("sid") in secs and negated(pr["sid"]):
            err("warranty %s: 'applicable' in a section a stated fact rules out for this claim" % w["pid"])
        if w.get("consequence_known") and not worded(pr):
            err("warranty %s: a known consequence needs the provision's own wording" % w["pid"])
    # stage-specific responses — a stated stage, and a named clause's own stated scope
    for s in ed.get("sublimits") or []:
        if s["state"] in ("triggered", "not_triggered") and s.get("reason_code") in ("STAGE_NOT_TRIGGERED", "LOCATION_NOT_TRIGGERED"):
            v = vals.get(s["vid"]) or {}
            if not stage_known:
                err("sublimit %s: a stage-specific result (%s) needs the claim's stated loss stage" % (s["vid"], s["state"]))
            refs = [pr for pr in provs.values() if _norm(pr["title"]) and _norm(pr["title"]) in _norm(v.get("label"))]
            if refs and not ((v.get("scopes") or {}).get("stage_scope") or any(
                    worded(pr) and (pr.get("scopes") or {}).get("stage_scope") for pr in refs)):
                err("sublimit %s: its stage result rests on the clause it names (%s), whose wording and stated stage scope "
                    "policy_truth does not carry — a catalogue regime is a candidate only" % (s["vid"], ", ".join(pr["pid"] for pr in refs)))
                continue
            lit, bnd = limit_stages(v, refs)
            if not lit:
                err("sublimit %s: a stage / location result needs the limit's stated stage scope (its own, the clause it "
                    "names, or its label's own carriage words) — claim_truth carries no loss location to compare" % s["vid"])
            elif s["state"] == "not_triggered" and not outside_stages(lit, bnd):
                err("sublimit %s: 'not_triggered' but the loss is not definitively outside its stage scope (%s; boundary %s)"
                    % (s["vid"], ", ".join(sorted(lit)), ", ".join(sorted(bnd)) or "none"))
            elif s["state"] == "triggered" and stage_fit(lit) != "yes":
                err("sublimit %s: 'triggered' but the loss is not inside its stage scope" % s["vid"])
    for d in ed.get("section_decisions") or []:
        if d["engaged"] == "false" and d.get("reason_code") == "STAGE_NOT_TRIGGERED" and not outside_stages(*sec_stages(d["sid"])):
            err("section %s: 'outside its stage scope' needs a stated stage scope and a claim stage definitively outside it "
                "(a boundary or unknown stage is open)" % d["sid"])
    ex = ed.get("excess") or {}
    if ex.get("status") == "selected" and (len(ex.get("candidates") or []) >= 2 or ex.get("reason_code") == "SPECIFIC_PERIL_OVERRIDES") \
            and not (peril_known or stage_known):
        err("excess: choosing one provision among several needs the claim's stated peril or stage")
    if ex.get("status") == "selected" and ex.get("vid") in vals:
        alts = excess_alternatives(vals[ex["vid"]])
        if alts and not any(all(f == "yes" for f in a) for a in alts):
            err("excess %s: selected, but no alternative of its own scope reaches this loss (peril %s, stage %s)"
                % (ex["vid"], peril if peril_known else "unknown", stage if stage_known else "unknown"))
    # add-ons — a trigger needs the grant and the cover (or an evidenced expense); a state never contradicts them
    expense = [e for e in ct.get("expense_heads") or [] if "true" in (e.get("incurred"), e.get("claimed"))]
    for a in ed.get("addons") or []:
        v, pr = vals.get(a["pid"]), provs.get(a["pid"])
        granted = (v is not None and from_policy(v) and ((v["value_state"] == "figure" and (v["amount"] is None or v["amount"] > 0))
                                                        or v["value_state"] in grants_st)) or present(pr)
        if a["state"] == "not_granted" and granted:
            err("add-on %s: 'not_granted' but policy_truth grants it" % a["pid"])
        if a["state"] == "triggered_not_claimed":
            label = "%s %s" % ((v or {}).get("label") or "", (pr or {}).get("title") or "")
            heads = {ad.get("expense_head") for ad in tax["addons"] if _has(label, ad["signals"])}
            if any(e["head"] in heads and e.get("claimed") == "true" for e in ct.get("expense_heads") or []):
                err("add-on %s: 'triggered_not_claimed' but its expense is stated as claimed" % a["pid"])
        if a["state"] not in ("triggered_not_claimed", "claimed_pending_support", "applicable"):
            continue
        if not granted:
            err("add-on %s: '%s' needs the extension granted in policy_truth" % (a["pid"], a["state"]))
        sid = (v or pr or {}).get("sid")
        if not (grant_evidence(sid) if sid else any(grant_evidence(p) for p in physical)) and not expense:
            err("add-on %s: '%s' — its trigger (insured damage) needs its section's cover evidenced, or an evidenced "
                "expense" % (a["pid"], a["state"]))
        if a["state"] in ("claimed_pending_support", "applicable") and not any(e.get("claimed") == "true" for e in expense):
            err("add-on %s: '%s' needs the expense stated as claimed" % (a["pid"], a["state"]))
    # negative results — a stated fact, never an unknown (A25)
    for d in ed.get("section_decisions") or []:
        if d["engaged"] == "false" and not negated(d["sid"]):
            err("section %s: 'not engaged' needs a stated negating fact (not insured, a stated scope + the claim fact it is "
                "compared with, a denying indicator, or the claim stating its interest did not occur / is not claimed)" % d["sid"])
    if cov == "not_granted":
        for sid in secs:
            if not negated(sid):
                err("coverage 'not_granted': section %s has no stated negating fact — an unknown is never a 'no'" % sid)
    return errs


def validate(g: Dict[str, Any], ontology: Optional[Dict[str, Any]] = None,
             schema: Optional[Dict[str, Any]] = None) -> List[str]:
    onto = ontology or load_ontology()
    sch = schema or resolved_schema(onto)
    validator = jsonschema.Draft202012Validator(sch)
    errs = ["%s: %s" % ("/".join(map(str, e.absolute_path)) or "<root>", e.message)
            for e in sorted(validator.iter_errors(g), key=lambda e: list(map(str, e.absolute_path)))]
    return errs or semantic_errors(g, onto)
