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
                 claim stating its interest did not occur / is not claimed) — an unknown is never a 'no' (A25)"""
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

    def of_kind(stated_perils: Any) -> bool:
        """The claim's peril is of the kind of a stated peril: it belongs to every group that peril belongs to."""
        for s in stated_perils or []:
            sg = set(pgr.get(s, {}).get("direct", [])) if isinstance(s, str) else set()
            if peril_known and (s == peril or (sg and sg <= claim_groups)):
                return True
        return False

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
        for v in vals.values():
            if v["value_concept"] == "addon_limit" and in_section(v, sid) and granting(v):
                scope |= {s for a in extends if _has(v["label"], a["signals"]) for s in a.get("stages", [])}
        if stage_known:
            return stage in scope
        return bool(placed) and placed <= scope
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
        if not sm or not items:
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
        sc = sec.get("scopes") or {}
        stated_perils = sc.get("peril_scope") or [p for pr in provs.values() if present(pr) and pr["provision_type"] in insuring
                                                  and pr.get("sid") == sid for p in (pr.get("scopes") or {}).get("peril_scope") or []]
        if stated_perils and peril_known:
            return True
        if sc.get("stage_scope") and stage_known:
            return True
        return peril_known and any(v["value_concept"] == "cover_indicator" and v["value_state"] in denies_st
                                   and in_section(v, sid) and from_policy(v) for v in vals.values())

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
                if s["role"] == "primary" and s["sid"] in secs and not within_stage(s["sid"]):
                    err("%s: its cover runs in a stage scope (stated or its family's candidate regime); the claim neither states "
                        "a loss stage inside it nor places the property wholly inside it — the stage is never answered "
                        "silently (A35)" % s["sid"])
            elif not any(grant_evidence(p) for p in physical):
                err("%s (%s): its cover follows material-damage cover, and no material-damage section carries grant evidence "
                    "for this loss" % (s["sid"], s["role"]))
    # period — admissibility is never concluded past an input the golden does not supply
    if adm in ("prima_facie_admissible", "mixed"):
        st = pt.get("state") or {}
        if not (len(st.get("period") or []) == 2 or st.get("status_at_loss") not in (None, "unresolved")):
            err("prima facie admissibility needs the policy period (policy_truth.state): an input the golden does not "
                "supply is never 'ok'")
        if not ct.get("loss_date"):
            err("prima facie admissibility needs the loss date")
    # liability / consequential response — on a stated loss of that interest
    for s in apps:
        if s["role"] == "liability" and not (stated("liability", "occurred", "true")
                                             or any(affected_interest(a) == "liability" for a in affected)):
            err("%s: a liability section responds only to a STATED third-party loss" % s["sid"])
        if s["role"] == "consequential" and not (stated(s["interest"], "occurred", "true") or stated("business_interruption", "occurred", "true")
                                                 or stated(s["interest"], "claimed", "true")
                                                 or any(affected_interest(a) == "business_interruption" for a in affected)):
            err("%s: a consequential section responds only to a STATED interruption" % s["sid"])
    # exclusions — a definite effect reads the exclusion's own wording; a definite engagement a stated cause
    cause_known = peril_known or bool(interests)
    for x in ed.get("exclusions") or []:
        pr = provs.get(x["pid"])
        if x["effect"] in ("excludes", "restricts") and not worded(pr):
            err("exclusion %s: a definite effect (%s) needs the exclusion's own wording in policy_truth" % (x["pid"], x["effect"]))
        if x["engagement"] in ("direct", "not_triggered") and not cause_known and not (pr and pr.get("sid") and negated(pr["sid"])):
            err("exclusion %s: a definite engagement (%s) needs the claim's stated cause — an unknown cause decides nothing"
                % (x["pid"], x["engagement"]))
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
    for d in ed.get("section_decisions") or []:
        if d["engaged"] == "false" and d.get("reason_code") == "STAGE_NOT_TRIGGERED" and not (
                ((secs.get(d["sid"]) or {}).get("scopes") or {}).get("stage_scope") and stage_known):
            err("section %s: 'outside its stage scope' needs a stated stage scope and the claim's stated loss stage" % d["sid"])
    ex = ed.get("excess") or {}
    if ex.get("status") == "selected" and (len(ex.get("candidates") or []) >= 2 or ex.get("reason_code") == "SPECIFIC_PERIL_OVERRIDES") \
            and not (peril_known or stage_known):
        err("excess: choosing one provision among several needs the claim's stated peril or stage")
    # add-ons — a trigger needs the grant and the cover (or an evidenced expense)
    expense = [e for e in ct.get("expense_heads") or [] if "true" in (e.get("incurred"), e.get("claimed"))]
    for a in ed.get("addons") or []:
        if a["state"] not in ("triggered_not_claimed", "claimed_pending_support", "applicable"):
            continue
        v, pr = vals.get(a["pid"]), provs.get(a["pid"])
        granted = (v is not None and from_policy(v) and ((v["value_state"] == "figure" and (v["amount"] is None or v["amount"] > 0))
                                                        or v["value_state"] in grants_st)) or present(pr)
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
