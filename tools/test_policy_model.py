"""P1 — Policy Intelligence Engine data model (backend/policy_engine) round-trip suite.

Offline: no provider, OCR, embedding, website-API or network call.

  G  every golden (examples / synthetic / cases) loads into PolicyModel + ClaimModel +
     Derivation, passes check_links, and round-trips through JSON text unchanged
  R  required round trips: unknown program family, unknown subject matter,
     multi-currency values, zero vs NIL vs blank vs NOT COVERED, floater /
     shared-location, MD + BI sections, item-level MB schedule, unresolved endorsement
  V  vocabulary: control closed, domain open, no nearest-match coercion
  I  invariants: origin vs derivation, value_concept vs derivation_role, currency
     grounded or unknown, claim-side amounts never policy values, typed endorsement
     effects, heading presence independent of insuring status, plural sections
  S  structural separation of policy facts / claim facts / derivation
  F  POLICY_ENGINE flag defaults to v1; nothing in the pipeline imports the engine yet
  Z  offline; no case literal or insurer branch in production code

    venv\\Scripts\\python.exe tools\\test_policy_model.py
"""
from __future__ import annotations

import glob
import io
import json
import os
import re
import socket
import sys
import typing

sys.stdout.reconfigure(encoding="utf-8")


def _boom(*a, **k):
    raise AssertionError("network access attempted — this suite must be offline")


socket.socket.connect = _boom
socket.socket.connect_ex = _boom
socket.create_connection = _boom

_TOOLS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TOOLS)
sys.path.insert(0, _ROOT)
sys.path.insert(0, _TOOLS)

from backend.policy_engine import model as M, ontology as O  # noqa: E402
from backend.policy_engine import engine_version, enabled  # noqa: E402
from backend.policy_engine.ontology import OntologyError, UnknownTerm  # noqa: E402
import policy_golden as PG  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


def raises(fn, label, exc=(M.ModelError, OntologyError), needle=""):
    try:
        fn()
    except exc as e:
        ok(not needle or needle in str(e), label + ("" if not needle or needle in str(e) else "  -> %s" % e))
        return
    except Exception as e:  # noqa: BLE001
        ok(False, label + "  -> wrong exception %s: %s" % (type(e).__name__, e))
        return
    ok(False, label + "  -> accepted")


def rt(cls, obj):
    """dict -> JSON text -> dict -> object; returns the reloaded object."""
    return cls.from_dict(json.loads(json.dumps(obj.to_dict(), ensure_ascii=False)))


POL = lambda **k: M.Origin(source_type="policy_document", document_id="schedule.pdf", **k)  # noqa: E731
INR = M.Currency(code="INR", status="explicit", evidence=M.Evidence(page=2, quote="Sum Insured (Rs.)"))
UNK = M.Currency.unknown()


def V(vid, label, amount, concept, sid="S1", **kw):
    kw.setdefault("value_state", "figure")
    kw.setdefault("limit_type", "monetary")
    kw.setdefault("currency", INR)
    kw.setdefault("origin", POL(page=2))
    return M.Value(vid=vid, label=label, amount=amount, value_concept=concept, sid=sid, **kw)


def SEC(sid, interest="material_damage", status="granted", family="property_damage", **kw):
    return M.Section(sid=sid, title="Section " + sid, family=family, interest=interest,
                     insuring_status=status, heading_present=kw.pop("heading_present", True), **kw)


def OV(**kw):
    kw.setdefault("reason_code", "MEASURES_DAMAGED_INTEREST")
    return M.OperativeValue(**kw)


# ═══ G — every golden becomes a model and round-trips ═══════════════════════
print("\nG  goldens -> production model")
files = [p for sub in ("examples", "synthetic", "cases")
         for p in sorted(glob.glob(os.path.join(PG.GOLDEN_DIR, sub, "*.json")))
         if not os.path.basename(p).startswith("policy_")]
ok(len(files) >= 24, "G  goldens found: %d" % len(files))
for p in files:
    name = os.path.relpath(p, PG.GOLDEN_DIR)
    try:
        g = PG.load_golden(p)
        pm = M.PolicyModel.from_dict(g["policy_truth"])
        cm = M.ClaimModel.from_dict(g["claim_truth"])
        dv = M.Derivation.from_dict(g["expected_derivation"])
        links = M.check_links(pm, dv)
        same = rt(M.PolicyModel, pm) == pm and rt(M.ClaimModel, cm) == cm and rt(M.Derivation, dv) == dv
        ok(same and not links, "G  %s loads, links and round-trips%s" % (name, "" if not links else " %s" % links))
    except Exception as e:  # noqa: BLE001
        ok(False, "G  %s: %s: %s" % (name, type(e).__name__, e))

# ═══ R — required round trips ═══════════════════════════════════════════════
print("\nR  required round trips")
unk_prog = M.PolicyModel(program_family=UnknownTerm("renewable_energy_package"), recognition_level="fully_unknown",
                         sections=[SEC("S1", family=UnknownTerm("battery_storage_damage"))])
back = rt(M.PolicyModel, unk_prog)
ok(back == unk_prog and isinstance(back.program_family, UnknownTerm) and back.program_family.value == "renewable_energy_package",
   "R  unknown program family round-trips verbatim as UnknownTerm")
ok(unk_prog.to_dict()["program_family"] == {"value": "renewable_energy_package", "recognition": "unknown"},
   "R  ... serialised as {value, recognition: unknown}")

unk_subj = M.PolicyModel(program_family="industrial_all_risks", recognition_level="known_family_unknown_section",
                         sections=[SEC("S1", subject_matters=[UnknownTerm("battery_energy_storage_system"), "plant_machinery"])],
                         values=[V("v1", "BESS container", 45000000, "policy_si",
                                   subject_matter=UnknownTerm("battery_energy_storage_system"),
                                   property_category=UnknownTerm("electrolyser"))])
back = rt(M.PolicyModel, unk_subj)
ok(back == unk_subj and back.values[0].subject_matter == UnknownTerm("battery_energy_storage_system")
   and back.sections[0].subject_matters[1] == "plant_machinery",
   "R  unknown subject matter / property category round-trip; known ones stay plain strings")

usd = M.Currency(code="USD", status="explicit", evidence=M.Evidence(page=3, quote="Imported machinery (USD)"))
multi = M.PolicyModel(program_family="erection_all_risks", recognition_level="known_family",
                      sections=[SEC("S1", family="erection_material_damage")],
                      values=[V("v1", "Imported machinery", 2500000, "si_component", currency=usd),
                              V("v2", "Indigenous machinery", 180000000, "si_component"),
                              V("v3", "Erection cost", 30000000, "si_component", currency=UNK)])
back = rt(M.PolicyModel, multi)
ok(back == multi and [v.currency.code for v in back.values] == ["USD", "INR", None]
   and all(v.converted_amount is None and v.exchange_rate is None for v in back.values),
   "R  multi-currency values round-trip; nothing converted; a figure without marker stays currency unknown")
raises(lambda: V("v9", "x", 1000, "si_component", currency=usd, converted_amount=210000000).validate("x"),
       "R  a converted amount without a stated exchange rate is rejected", needle="exchange rate")
conv = V("v9", "x", 1000, "si_component", currency=usd, converted_amount=85000,
         exchange_rate=M.ExchangeRate(rate=85.0, evidence=M.Evidence(page=3, quote="at exchange rate 85")))
ok(rt(M.Value, conv) == conv, "R  ... accepted and round-trips when the policy states the rate")

states = [V("z0", "Zero", 0, "policy_si", value_state="declared_zero", raw="0.00"),
          V("z1", "Nil", None, "policy_si", value_state="nil", raw="NIL", currency=UNK),
          V("z2", "Blank", None, "policy_si", value_state="blank", raw="", currency=UNK),
          V("z3", "Not covered", None, "policy_si", value_state="not_covered", raw="NOT COVERED", currency=UNK)]
zp = M.PolicyModel(program_family="standard_fire_special_perils", recognition_level="known_family",
                   sections=[SEC("S1")], values=states)
back = rt(M.PolicyModel, zp)
ok(back == zp and [(v.value_state, v.amount) for v in back.values]
   == [("declared_zero", 0.0), ("nil", None), ("blank", None), ("not_covered", None)],
   "R  zero vs NIL vs blank vs NOT COVERED stay four distinct states (0 is not None)")

floater = M.PolicyModel(
    program_family="floater", recognition_level="known_family",
    sections=[SEC("S1", subject_matters=["stock"], coverage_basis=["floater"])],
    values=[V("v1", "Stock floater", 200000000, "policy_si", coverage_basis="floater"),
            V("v2", "Limit any one location", 80000000, "sublimit", aggregation_basis="any_one_location")],
    locations=[M.Location(loc_id="L%d" % i, kind="warehouse", address="Warehouse %d" % i, origin=POL(page=1)) for i in (1, 2, 3)],
    location_groups=[M.LocationGroup(group_id="LG1", members=["L1", "L2", "L3"])],
    relations=[M.Relation(type="shares_floater_si", source="LG1", target="v1", strength="strong", evidence=["label"]),
               M.Relation(type="limits", source="v2", target="v1", strength="strong", evidence=["label"])])
ok(rt(M.PolicyModel, floater) == floater, "R  floater: locations, location group, shares_floater_si + limits round-trip")
raises(lambda: M.PolicyModel.from_dict(dict(floater.to_dict(), location_groups=[{"group_id": "LG1", "members": ["L1", "v1"]}])),
       "R  ... a location group containing a non-location is rejected", needle="not locations")

mdbi = M.PolicyModel(program_family="industrial_all_risks", recognition_level="known_family",
                     sections=[SEC("S1"), SEC("S2", interest="business_interruption", family="business_interruption")],
                     values=[V("v1", "Plant & Machinery", 500000000, "policy_si", subject_matter="plant_machinery"),
                             V("v2", "Gross profit", 150000000, "policy_si", sid="S2", subject_matter="gross_profit")])
mdbi_d = M.Derivation(applicable_sections=[M.SectionEngagement(sid="S1", interest="material_damage", role="primary"),
                                           M.SectionEngagement(sid="S2", interest="business_interruption", role="consequential")],
                      coverage_status="covered", claim_admissibility="prima_facie_admissible",
                      operative_value=OV(status="resolved", vids=["v1"]),
                      derivation_roles=[M.RoleAssignment(vid="v1", role="operative_primary", reason_code="MEASURES_DAMAGED_INTEREST"),
                                        M.RoleAssignment(vid="v2", role="competitor", reason_code="BI_NOT_MD")])
ok(rt(M.PolicyModel, mdbi) == mdbi and rt(M.Derivation, mdbi_d) == mdbi_d and not M.check_links(mdbi, mdbi_d),
   "R  one policy with MD + BI sections; one occurrence engages both (plural applicable_sections)")
mdbi.sections[1].insuring_status = "not_applicable_to_policy"
ok(any("not cover" in e for e in M.check_links(mdbi, mdbi_d)), "R  ... engaging a BI section the policy does not grant is flagged")

mb = M.PolicyModel(
    program_family="machinery_breakdown", recognition_level="known_family",
    documents=[M.PolicyDocument(doc="schedule.pdf", role="schedule"),
               M.PolicyDocument(doc="annexure.pdf", role="annexure", subrole="insured_item_list")],
    sections=[SEC("S1", family="machinery_breakdown", subject_matters=["plant_machinery"])],
    values=[V("v1", "Machinery breakdown total", 5000000, "policy_si"),
            V("v2", "Motor 55 kW", 400000, "policy_si", item_id="M-101", subject_matter="plant_machinery",
              property_category="induction_motor", origin=POL(page=1))],
    subjects=[M.SubjectItem(subj_id="i1", sid="S1", subject_matter="plant_machinery", property_category="induction_motor",
                            identifiers=M.Identifiers(machine_no="M-101", serial_number="SN-0001", make="Maker", capacity="55 kW",
                                                      aliases=["M 101"]),
                            value_vid="v2", origin=POL(page=1))],
    relations=[M.Relation(type="component_of", source="v2", target="v1", strength="candidate", evidence=["same_section"])])
back = rt(M.PolicyModel, mb)
ok(back == mb and back.subjects[0].identifiers.machine_no == "M-101" and back.documents[1].subrole == "insured_item_list",
   "R  item-level MB schedule: subject item with identifiers + its own value round-trip")

endo = M.PolicyModel(
    program_family="industrial_all_risks", recognition_level="known_family",
    documents=[M.PolicyDocument(doc="schedule.pdf", role="schedule"),
               M.PolicyDocument(doc="endorsement.pdf", role="endorsement", subrole="extension_of_policy")],
    sections=[SEC("S1")],
    values=[V("v1", "Plant & Machinery", 200000000, "policy_si"),
            V("v2", "Applicable sum insured during extension period", 50000000, "policy_si",
              origin=M.Origin(source_type="endorsement", document_id="endorsement.pdf", page=2))],
    relations=[M.Relation(type="modifies", source="v2", target="v1", strength="unresolved", scope_match="unproven",
                          evidence=["same_policy_number", "later_document_date"])])
ok(rt(M.PolicyModel, endo) == endo, "R  unresolved endorsement relationship round-trips (strength unresolved, scope unproven)")
raises(lambda: M.Relation.from_dict({"type": "modifies", "source": "v2", "target": "v1", "strength": "strong",
                                     "evidence": ["same_policy_number", "later_document_date"]}),
       "R  ... the same relation claimed 'strong' on policy number + date alone is rejected", needle="effective period")
full = M.Relation(type="supersedes", source="v2", target="v1", strength="strong",
                  effective=M.EffectiveWindow(from_="2026-06-01", to=None), scope_match="confirmed",
                  wording_support="the sum insured under Section I is revised to")
ok(rt(M.Relation, full) == full and full.to_dict()["effective"] == {"from": "2026-06-01"},
   "R  ... a fully evidenced effect round-trips ('from' key preserved)")

# ═══ V — vocabulary ═════════════════════════════════════════════════════════
print("\nV  vocabulary")
ok(O.term("subject_matter", "stock") == "stock" and O.term("subject_matter", "hydrogen_compressor") == UnknownTerm("hydrogen_compressor"),
   "V  term(): listed -> plain string, unseen -> UnknownTerm (no nearest match)")
ok(O.term("subject_matter", "stocks") == UnknownTerm("stocks"),
   "V  a near-miss ('stocks') is NOT coerced to 'stock'")
raises(lambda: M.Section.from_dict(dict(SEC("S1").to_dict(), family="battery_storage_damage")),
       "V  a bare unseen domain string is rejected (it would pose as known)", needle="recognition")
raises(lambda: M.Section.from_dict(dict(SEC("S1").to_dict(), family={"value": "property_damage", "recognition": "unknown"})),
       "V  a listed domain value dressed as unknown is rejected", needle="plainly")
raises(lambda: M.Value.from_dict(dict(V("v1", "x", 1, "policy_si").to_dict(), value_concept={"value": "new_thing", "recognition": "unknown"})),
       "V  a control vocabulary (value_concept) never accepts an unknown term")
raises(lambda: V("v1", "x", 1, "primary_si").validate("v"), "V  'primary_si' is not a value_concept", needle="closed vocabulary")
raises(lambda: M.Derivation.from_dict(dict(mdbi_d.to_dict(), claim_admissibility="not_admissible")),
       "V  absolute 'not_admissible' is not a state (prima facie only)")
raises(lambda: M.Value.from_dict(dict(V("v1", "x", 1, "policy_si").to_dict(), colour="red")), "V  unknown keys are rejected", needle="unknown key")

# ═══ I — invariants ════════════════════════════════════════════════════════
print("\nI  invariants")
raises(lambda: M.Origin.from_dict({"source_type": "derived_deterministically"}), "I  a derived state is not an origin source_type")
raises(lambda: M.Origin.from_dict({"source_type": "arithmetic"}), "I  a derivation method is not an origin source_type")
raises(lambda: M.DerivationInfo.from_dict({"method": "arithmetic"}), "I  a non-direct derivation must name its inputs", needle="input")
ok(rt(M.DerivationInfo, M.DerivationInfo(method="ontology_mapping", inputs=["claim:cause"], output="flood_inundation")) is not None,
   "I  an ontology mapping with inputs round-trips")
ok("derivation_role" not in {f.name for f in M.Value.__dataclass_fields__.values()},
   "I  Value has no derivation_role field (roles live only in the Derivation)")
raises(lambda: M.Value.from_dict(dict(V("v1", "x", 1, "policy_si").to_dict(), derivation_role="operative_primary")),
       "I  a derivation_role on a stored value is rejected", needle="derivation_role")
raises(lambda: M.Currency.from_dict({"code": "INR", "status": "explicit", "evidence": None}),
       "I  explicit currency without evidence (a default) is rejected", needle="never a default")
raises(lambda: M.Currency.from_dict({"code": "INR", "status": "unknown", "evidence": None}), "I  unknown currency with a code is rejected")
raises(lambda: M.Currency.from_dict({"code": "Rs", "status": "explicit", "evidence": {"quote": "Rs."}}),
       "I  a non-ISO currency code is rejected")
raises(lambda: V("v1", "Sum insured claimed", 80000000, "policy_si",
                 origin=M.Origin(source_type="claim_document", document_id="claim_form.pdf")).validate("v"),
       "I  a policy_si grounded only in a claim document is rejected", needle="claim-side")
raises(lambda: V("v1", "Reserve", 60000000, "sublimit", origin=M.Origin(source_type="website_api")).validate("v"),
       "I  a sublimit grounded only in the website API is rejected")
raises(lambda: M.ClaimValue.from_dict({"label": "x", "amount": 1, "value_concept": "policy_si", "origin": {"source_type": "claim_document"}}),
       "I  a claim-side amount can never be policy_si")
raises(lambda: M.ClaimValue.from_dict({"label": "x", "amount": 1, "value_concept": "claim_value", "origin": {"source_type": "policy_document"}}),
       "I  a claim-side amount attributed to a policy source is rejected")
raises(lambda: M.Section.from_dict({k: v for k, v in SEC("S1").to_dict().items() if k != "heading_present"}),
       "I  heading_present is required", needle="heading_present")
ok(rt(M.Section, SEC("S1", status="zero_si", heading_present=True)).insuring_status == "zero_si",
   "I  heading printed + zero SI is representable (the two are independent)")
raises(lambda: M.Provision.from_dict({"pid": "x", "title": "Memo 6", "provision_type": "memorandum",
                                      "wording_status": "referenced_unavailable", "wording": "catalogue text",
                                      "origin": {"source_type": "policy_document"}}),
       "I  referenced-but-unavailable wording can never be filled in", needle="never filled")
raises(lambda: M.Phase.from_dict({"name": "testing_commencement", "allowed_duration": "1 month", "actual_from": "2026-03-01"}),
       "I  an actual phase period without its own evidence is rejected", needle="allowed duration")
raises(lambda: M.Derivation.from_dict(dict(mdbi_d.to_dict(), applicable_section="S1")), "I  singular applicable_section is rejected")
raises(lambda: M.OperativeValue.from_dict({"status": "conflict_unresolved", "vids": ["v1"], "reason_code": "SI_CONFLICT"}),
       "I  conflict_unresolved names at least two values")
raises(lambda: M.AddonDecision.from_dict({"pid": "v8", "state": "triggered_not_claimed", "reason_code": "NOT_CLAIMED",
                                          "dims": {"claimed": "maybe"}}), "I  add-on dimensions are tri-state")
sc = M.Scopes(stage_scope=["pre_despatch", "port_warehouse"], stage_boundary=["site_storage", UnknownTerm("yard_buffer")])
ok(rt(M.Scopes, sc) == sc and isinstance(rt(M.Scopes, sc).stage_boundary[1], UnknownTerm),
   "I  a stated stage scope with its BOUNDARY round-trips (an unseen boundary stage stays verbatim)")
raises(lambda: M.Scopes.from_dict({"stage_boundary": ["testing"]}),
       "I  a stage boundary without the stated stage scope it is the edge of is rejected", needle="stage_scope")
raises(lambda: M.Scopes.from_dict({"stage_scope": ["testing"], "stage_boundary": ["testing"]}),
       "I  a stage named literally AND at the boundary is rejected", needle="never both")
ok(M.Derivation.from_dict(dict(mdbi_d.to_dict(), coverage_status="mixed", claim_admissibility="mixed")).coverage_status == "mixed",
   "I  'mixed' (C10, internal) is a coverage / admissibility result the model carries")
bad_role = M.Derivation(coverage_status="covered", claim_admissibility="prima_facie_admissible",
                        operative_value=OV(status="resolved", vids=["v2"]),
                        derivation_roles=[M.RoleAssignment(vid="v2", role="operative_primary", reason_code="MEASURES_DAMAGED_INTEREST")])
ok(any("cannot be" in e for e in M.check_links(floater, bad_role)), "I  a sublimit as operative_primary is flagged")

# ═══ S — structural separation ═════════════════════════════════════════════
print("\nS  separation")


def _types(cls, seen=None):
    seen = seen if seen is not None else set()
    for tp in typing.get_type_hints(cls).values():
        for a in [tp] + list(typing.get_args(tp)) + [x for arg in typing.get_args(tp) for x in typing.get_args(arg)]:
            if isinstance(a, type) and issubclass(a, M._Rec) and a not in seen:
                seen.add(a)
                _types(a, seen)
    return seen


_pt, _ct, _dt = _types(M.PolicyModel), _types(M.ClaimModel), _types(M.Derivation)
ok(M.ClaimValue not in _pt and M.ClaimModel not in _pt, "S  policy facts cannot hold claim values")
ok(M.Value not in _ct and M.Section not in _ct, "S  claim facts cannot hold policy values or sections")
ok(M.Value not in _dt and M.ClaimValue not in _dt and M.Section not in _dt,
   "S  the derivation refers to policy / claim records by id only (no embedded facts)")

# ═══ F — flag ══════════════════════════════════════════════════════════════
print("\nF  POLICY_ENGINE flag")
_old = os.environ.pop("POLICY_ENGINE", None)
ok(engine_version() == "v1" and not enabled(), "F  default is v1")
os.environ["POLICY_ENGINE"] = "v2"
ok(engine_version() == "v2" and enabled(), "F  POLICY_ENGINE=v2 enables the engine")
os.environ["POLICY_ENGINE"] = "banana"
ok(engine_version() == "v1", "F  an unrecognised value falls back to v1")
os.environ.pop("POLICY_ENGINE", None)
if _old is not None:
    os.environ["POLICY_ENGINE"] = _old
_importers = [p for p in glob.glob(os.path.join(_ROOT, "backend", "**", "*.py"), recursive=True)
              if os.sep + "policy_engine" + os.sep not in p
              and "policy_engine" in io.open(p, encoding="utf-8", errors="ignore").read()]
ok(not _importers, "F  nothing in the pipeline imports the engine yet (P7 wires it) %s" % _importers)

# ═══ Z — offline, no case literals ═════════════════════════════════════════
print("\nZ  offline / hard-coding audit")
_src = "".join(io.open(p, encoding="utf-8").read()
               for p in glob.glob(os.path.join(_ROOT, "backend", "policy_engine", "*.py")))
_src += io.open(O.ONTOLOGY_PATH, encoding="utf-8").read()
_bad = [pat for pat in (r"AKG", r"/26-27/", r"\b0\d{4}\b", r"\d{7,}", r"New India", r"Bajaj", r"SBI General", r"IFFCO",
                        r"Universal MEP", r"Sanskriti", r"Rukura", r"Sundargarh", r"SU-12")
        if re.search(pat, _src, re.I)]
ok(not _bad, "Z  no case / insurer / insured / asset literal in backend/policy_engine or the ontology %s" % _bad)
ok(not re.search(r"if .*(insurer|insured_name|policy_no)\s*==", _src), "Z  no insurer- or case-specific branch")
ok(not any(m.startswith(("backend.llm", "backend.rag", "backend.ocr", "backend.api")) for m in sys.modules),
   "Z  the model imports no pipeline / provider module")

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
