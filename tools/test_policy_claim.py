"""P5 — the Claim Model (S7): backend/policy_engine/claim.py, backend/data/perils.json,
backend/data/claim_signals.json.

CLAIM FACTS ONLY: what the claim evidence says happened — never whether a policy
responds. Offline: providers poisoned, sockets blocked; the real corpus is the stored
v1 claim-side field sets (storage/doc_repo) and the stored website-API records.

  A  reference data: perils.json / claim_signals.json generic, open, no cover
  E  event model: several events, relations, never flattened
  P  cause vs peril: verbatim kept, candidates only, unknown stays verbatim
  F  reported vs confirmed technical failure
  K  conflicting cause statements: no winner
  D  dates: roles never substituted, ambiguity kept, conflicts, chronology
  L  locations: roles, precision, conflicts
  S  subjects, identifiers, incomplete serials
  I  MD / BI, damaged interest vs claimed interest
  V  claim values, salvage, recovery
  X  expense lifecycle (incurred / claimed / supported)
  Q  quantities: approximate, conflicting tallies
  O  overloading arithmetic (physical facts, no effect)
  B  BI / SCADA facts
  H  photographs: observation without causal inference
  T  third-party property, transhipment, loss phase
  N  policy independence; claim facts never policy facts
  J  model validation + JSON round trip
  C  real corpus (stored claim-side field sets + API records)
  Z  no coverage vocabulary, no case literal, offline, v1 default, unwired

    venv\\Scripts\\python.exe tools\\test_policy_claim.py
"""
from __future__ import annotations

import ast
import dataclasses
import glob
import inspect
import io
import json
import logging
import os
import re
import socket
import sys
import typing

sys.stdout.reconfigure(encoding="utf-8")
logging.disable(logging.CRITICAL)


def _boom(*a, **k):
    raise AssertionError("network / provider access attempted — this suite must be offline")


socket.socket.connect = _boom
socket.socket.connect_ex = _boom
socket.create_connection = _boom

_TOOLS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TOOLS)
sys.path.insert(0, _ROOT)

from backend.llm import router as _RT  # noqa: E402
_RT._cloud_complete = _RT._openai_complete = _RT._claude_complete = _boom

from backend.policy_engine import claim as CL  # noqa: E402
from backend.policy_engine import model as M  # noqa: E402
from backend.policy_engine import ontology as O  # noqa: E402
from backend.policy_engine.ontology import UnknownTerm  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


def raises(fn, label, exc=(ValueError,), needle=None):
    try:
        fn()
    except exc as e:  # noqa: PERF203
        ok(needle is None or needle.lower() in str(e).lower(), label + ("" if needle is None else " [%s]" % needle))
        return
    ok(False, label + " (no error raised)")


def src(cat, doc=None, page=1, quote=None, speaker=None):
    return {"category": cat, "document_id": doc or cat + ".pdf", "page": page, "quote": quote, "speaker": speaker}


def build(*sts):
    cm = CL.build_claim_model(list(sts))
    rt = M.ClaimModel.from_dict(json.loads(json.dumps(cm.to_dict())))
    assert rt.to_dict() == cm.to_dict(), "round trip"
    return cm


def perils_of(c):
    return [p.peril if isinstance(p.peril, str) else p.peril.to_dict() for p in c.peril_candidates]


def kinds(cm, what):
    return [getattr(x, "kind") for x in getattr(cm, what)]


def codes(cm):
    return sorted(c.reason_code for c in cm.conflicts)


# ═══ A — reference data ═════════════════════════════════════════════════════
print("\nA  perils.json / claim_signals.json")
PER = CL.perils()
SIG = CL.signals()
_pv = [e["peril"] for e in PER["perils"]]
ok(len(_pv) == len(set(_pv)) and set(_pv) <= set(O.values("normalized_peril")),
   "A  every peril is a listed normalized_peril, once (%d)" % len(_pv))
_al = [a for e in PER["perils"] for a in e["aliases"]]
ok(len(_al) == len(set(_al)) and all(a == a.lower().strip() and a for a in _al),
   "A  aliases are unique lower-case plain phrases (%d)" % len(_al))
ok(all(set(e) == {"peril", "aliases"} for e in PER["perils"]),
   "A  a peril entry carries ONLY the peril and its aliases (no cover, family, section or policy mapping)")
_raw_ref = io.open(CL.PERILS_PATH, encoding="utf-8").read() + io.open(CL.SIGNALS_PATH, encoding="utf-8").read()
_cover = re.compile(r"\b(covered|not covered|admissib\w*|inadmissib\w*|exclusion|excluded|warranty|breach|"
                    r"sum insured|deductible|sub.?limit|add.?on|STFI|AOG|SFSP|IAR|CAR|EAR|MCE|ALOP|MLOP|Section\s+[IVX\d])\b",
                    re.I)
ok(not _cover.search(re.sub(r'"_doc":\s*\[[^\]]*\]', "", _raw_ref)),
   "A  no cover / exclusion / admissibility / policy-family / section wording in the reference data %s"
   % _cover.findall(re.sub(r'"_doc":\s*\[[^\]]*\]', "", _raw_ref))[:5])
ok(not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", _raw_ref), "A  no control characters in the reference data")
_lits = [p for p in (r"AKG", r"/26-27/", r"\b0\d{4}\b", r"\d{6,}", r"New India", r"Bajaj", r"IFFCO", r"Tokio", r"ICICI",
                     r"HDFC", r"Reliance", r"Tata AIG", r"Rukura", r"Musaposh", r"Sundargarh", r"Trufrost", r"Voltas")
         if re.search(p, _raw_ref + io.open(os.path.join(_ROOT, "backend", "policy_engine", "claim.py"),
                                            encoding="utf-8").read())]
ok(not _lits, "A  no case / insurer / insured / place literal in claim.py or its reference data %s" % _lits)
ok(set(SIG["default_status"]) == set(O.values("claim_source_category"))
   and set(SIG["default_status"].values()) <= set(O.values("claim_fact_status")),
   "A  every source category has a default evidentiary status (describes provenance, not truth)")
ok("confirmed" not in SIG["default_status"].values(), "A  no source is 'confirmed' by default")
ok(set(SIG["doc_type_category"].values()) <= set(O.values("claim_source_category"))
   and not set(SIG["doc_type_category"]) & set(SIG["refused_doc_types"]),
   "A  reader doc types map to source categories; policy doc types are refused, never mapped")
ok(set(SIG["phase_aliases"]) <= set(O.values("risk_stage")), "A  phase aliases name listed risk stages")
ok(all(e["family"] in O.values("subject_matter") and e.get("category", "pv_module") in O.values("property_category")
       for e in SIG["subject_aliases"]), "A  subject aliases give listed family / category CANDIDATES")
ok(not any("cable" in a for e in SIG["subject_aliases"] for a in e["aliases"]),
   "A  no family asserted for cable (an open insurance question stays open)")
ok(set(SIG["identifier_labels"]) <= set(O.values("identifier_kind")), "A  identifier labels use identifier kinds")
for k in ("expense_amount_kind", "salvage_amount_kind", "recovery_amount_kind"):
    ok(set(SIG[k].values()) <= set(O.values("claim_amount_kind")), "A  %s -> claim amount kinds" % k)
ok(not set(O.values("claim_amount_kind")) & set(O.values("policy_side_concepts")),
   "A  no claim amount kind is a policy-side value concept")
ok(O.kind("claim_event_type") == "domain" and O.kind("claim_source_category") == "control"
   and O.kind("cause_status") == "control", "A  event type open; provenance / statuses closed")

# ═══ E — event model ════════════════════════════════════════════════════════
print("\nE  events")
# fixture 1 — single accident, single damaged item
f1 = build({"kind": "event", "event": "E1", "event_type": "accident",
            "description": "the truck carrying the transformer met with an accident on the highway",
            "source": src("insured_statement", "claim_form.pdf")},
           {"kind": "date", "role": "occurrence", "raw": "18/03/2026 at about 11:40 PM", "source": src("claim_form")},
           {"kind": "location", "role": "incident", "raw": "NH 48, near toll plaza km 212", "source": src("claim_form")},
           {"kind": "subject", "ref": "T", "description": "Power transformer Sr. No. TR4471", "source": src("claim_form")},
           {"kind": "cause", "level": "reported_cause", "text": "truck overturned while negotiating a sharp curve",
            "source": src("driver_statement", "driver.pdf", speaker="driver")},
           {"kind": "value", "amount_kind": "claim_value", "raw": "Rs. 12,50,000/-", "source": src("claim_form")})
ok(len(f1.events) == 1 and f1.events[0].event_type == "accident" and f1.events[0].cause_status == "single",
   "E  fixture 1: one event, typed, one cause statement")
ok(perils_of(f1.causes[0]) == ["overturning"] and f1.causes[0].text == "truck overturned while negotiating a sharp curve",
   "E  fixture 1: peril candidate 'overturning' beside the verbatim wording")
ok(f1.dates[0].normalized == "2026-03-18" and f1.dates[0].time == "23:40" and f1.loss_date == "2026-03-18",
   "E  fixture 1: occurrence date + time (11:40 PM -> 23:40)")
ok(f1.locations[0].precision == "approximate", "E  fixture 1: 'near' -> approximate location")
s1 = f1.subjects[0]
ok(s1.family_candidates == ["plant_machinery"] and s1.category_candidates == ["transformer"]
   and [(i.kind, i.raw, i.partial) for i in s1.identifiers] == [("serial_number", "TR4471", False)]
   and s1.identity_status == "identified", "E  fixture 1: subject verbatim + family / category candidates + serial")
ok(f1.values[0].amount == 1250000.0 and f1.values[0].value_concept == "claim_value"
   and f1.values[0].currency.code == "INR" and f1.values[0].raw == "Rs. 12,50,000/-",
   "E  fixture 1: claim value parsed, raw kept, currency from its own marker")
ok(f1.risk_stage == "unknown" and f1.events[0].phase_status == "unknown", "E  fixture 1: no phase evidence -> unknown")

# fixture 2 / 21 — accident followed by a distinct post-accident theft
f2 = build({"kind": "event", "event": "E1", "event_type": "accident", "source": src("police_record", "fir.pdf")},
           {"kind": "event", "event": "E2", "event_type": "theft", "source": src("police_record", "fir.pdf")},
           {"kind": "relation", "relation": "theft_after_event", "from": "E1", "to": "E2"},
           {"kind": "date", "event": "E1", "role": "occurrence", "raw": "2026-05-10", "source": src("police_record", "fir.pdf")},
           {"kind": "date", "event": "E2", "role": "discovery", "raw": "2026-05-11", "source": src("police_record", "fir.pdf")},
           {"kind": "cause", "event": "E1", "text": "the truck overturned on the road", "source": src("police_record", "fir.pdf")},
           {"kind": "cause", "event": "E2", "text": "cartons were stolen from the overturned truck during the night",
            "source": src("police_record", "fir.pdf")},
           {"kind": "subject", "event": "E1", "ref": "G", "description": "cartons of packed goods", "source": src("carrier_document")},
           {"kind": "subject", "event": "E2", "ref": "G", "description": "cartons of packed goods", "source": src("police_record", "fir.pdf")},
           {"kind": "quantity", "event": "E1", "subject": "G", "role": "damaged", "raw": "40 cartons", "source": src("survey_observation")},
           {"kind": "quantity", "event": "E2", "subject": "G", "role": "stolen", "raw": "25 cartons", "source": src("police_record", "fir.pdf")})
e1, e2 = f2.events
ok([e.event_id for e in f2.events] == ["E1", "E2"] and e1.event_type == "accident" and e2.event_type == "theft",
   "E  fixture 2/21: accident and post-accident theft are two events")
ok(perils_of(f2.causes[0]) == ["overturning"] and perils_of(f2.causes[1]) == ["theft_burglary", "overturning"],
   "E  fixture 2/21: each event keeps its own cause statements")
ok(e1.peril_candidates == ["overturning"] and "theft_burglary" in e2.peril_candidates and "theft_burglary" not in e1.peril_candidates,
   "E  fixture 2/21: the theft peril does not leak into the accident event")
ok([(r.relation, r.from_event, r.to_event) for r in f2.event_relations] == [("theft_after_event", "E1", "E2")],
   "E  fixture 2/21: relation theft_after_event E1 -> E2")
ok(len(f2.subjects) == 1 and f2.subjects[0].event_ids == ["E1", "E2"] and len(f2.quantities) == 2
   and {q.event_id for q in f2.quantities} == {"E1", "E2"}, "E  one subject in both events; damaged vs stolen counts kept per event")
ok(f2.reported_cause == "" and f2.normalized_peril == "unknown",
   "E  the one-line brief is NOT flattened from two events (reported_cause empty, peril unknown)")
raises(lambda: CL.build_claim_model([{"kind": "relation", "relation": "causes", "from": "E1", "to": "E9"},
                                     {"kind": "event", "event": "E1"}]),
       "E  a relation to an unknown event is refused", needle="unknown event")
raises(lambda: M.EventRelation.from_dict({"relation": "causes", "from": "E1", "to": "E1"}), "E  an event never relates to itself")
raises(lambda: M.EventRelation.from_dict({"relation": "covered_by", "from": "E1", "to": "E2"}),
       "E  relation types are a closed generic list")

# ═══ P — cause vs peril ═════════════════════════════════════════════════════
print("\nP  cause vs peril")
f3 = build({"kind": "cause", "text": "rain entered through the torn tarpaulin and wetted the cartons",
            "source": src("survey_observation", "survey.pdf")},
           {"kind": "attribute", "attribute": "tarpaulin_condition", "raw": "torn at two places", "source": src("survey_observation", "survey.pdf")})
ok(perils_of(f3.causes[0]) == ["rain", "water_ingress"], "P  fixture 3: 'rain entered' -> rain + water ingress candidates")
ok(f3.causes[0].text == "rain entered through the torn tarpaulin and wetted the cartons" and f3.causes[0].status == "observed",
   "P  fixture 3: wording verbatim; a survey observation is 'observed'")
ok(f3.attributes[0].raw == "torn at two places" and f3.attributes[0].number is None,
   "P  fixture 3: tarpaulin condition recorded as a fact, never a contractual effect")
pc = CL.peril_candidates("fire due to short circuit in the panel", "c")
ok([p.peril for p in pc] == ["fire", "short_circuit"] and all(p.derivation.method == "ontology_mapping" for p in pc),
   "P  several candidates in wording order; derivation ontology_mapping names its input")
ok([p.peril for p in CL.peril_candidates("no fire was seen; the motor winding burnt", "c")] == ["mechanical_electrical_breakdown"],
   "P  a negated alias ('no fire') is not a candidate")
ok([p.peril for p in CL.peril_candidates("Transformer No 2 caught fire", "c")] == ["fire"]
   and [p.peril for p in CL.peril_candidates("Transformer No. 2 caught fire", "c")] == ["fire"],
   "P  'No 2' is a number abbreviation, never a negation")
ok([p.peril for p in CL.peril_candidates("heavy rainfall", "c")] == ["rain"]
   and [p.peril for p in CL.peril_candidates("the rainfall data", "c")] == ["rain"]
   and not [p for p in CL.peril_candidates("shortfall in production", "c") if p.peril == "accidental_damage"],
   "P  aliases match on word boundaries ('fall' never inside 'shortfall')")
# fixture 19 — unknown peril retained verbatim
f19 = build({"kind": "cause", "text": "commissioning delayed because a supplier delivered late", "source": src("claim_form")})
u = f19.causes[0].peril_candidates[0].peril
ok(isinstance(u, UnknownTerm) and u.value == "commissioning delayed because a supplier delivered late",
   "P  fixture 19: no alias -> the verbatim wording, recognition unknown (never the nearest peril)")
ok(f19.to_dict()["normalized_peril"] == {"value": "commissioning delayed because a supplier delivered late",
                                         "recognition": "unknown"}, "P  fixture 19: the brief keeps the unknown term verbatim")
ok(f19.risk_stage == "unknown", "P  'commissioning delayed' is not phase evidence (no 'during commissioning')")
raises(lambda: M.PerilCandidate.from_dict({"peril": "gremlins", "derivation": {"method": "ontology_mapping", "inputs": ["c"]}}),
       "P  an unseen peril as a bare string is rejected (would pose as known)")

# ═══ F — reported vs confirmed technical failure ═══════════════════════════
print("\nF  reported vs confirmed")
f4 = build({"kind": "cause", "level": "reported_cause", "text": "front main bearing failure",
            "source": src("insured_statement", "site_email.pdf")},
           {"kind": "pending", "text": "OEM report awaited", "source": src("insured_statement", "site_email.pdf")})
ok(f4.causes[0].status == "reported" and f4.events[0].confirmation_status == "pending_confirmation"
   and "CONFIRMATION_PENDING" in f4.uncertainty and perils_of(f4.causes[0]) == ["mechanical_electrical_breakdown"],
   "F  fixture 4: site-reported bearing failure stays reported; OEM pending -> pending_confirmation")
f4b = build({"kind": "cause", "level": "technical_cause", "text": "IGBT flashover suspected, OEM report awaited",
             "source": src("oem_report", "oem_prelim.pdf")})
ok(f4b.causes[0].status == "pending_confirmation" and f4b.events[0].confirmation_status == "pending_confirmation",
   "F  an OEM statement that is itself pending is never 'confirmed'")
f5 = build({"kind": "cause", "level": "reported_cause", "text": "generator tripped", "source": src("scada", "scada.csv")},
           {"kind": "cause", "level": "rca_conclusion", "text": "generator winding failure due to insulation breakdown",
            "source": src("oem_report", "oem_rca.pdf")})
ok(f5.causes[1].status == "confirmed" and f5.events[0].confirmation_status == "confirmed" and f5.causes[0].status == "documented",
   "F  fixture 5: an OEM RCA conclusion is confirmed (a claim fact); the SCADA trip stays documented")
raises(lambda: CL.build_claim_model([{"kind": "cause", "level": "technical_cause", "text": "bearing failure",
                                      "status": "confirmed", "source": src("insured_statement")}]),
       "F  'confirmed' asserted by the insured is refused", needle="confirm")
raises(lambda: CL.build_claim_model([{"kind": "cause", "level": "reported_cause", "text": "bearing failure",
                                      "status": "confirmed", "source": src("oem_report")}]),
       "F  'confirmed' needs a technical / RCA-level statement", needle="confirm")
ok(M.CauseStatement.from_dict(f5.causes[1].to_dict()).status == "confirmed", "F  a confirmed OEM cause round-trips")

# ═══ K — conflicting cause statements ═══════════════════════════════════════
print("\nK  conflicting causes")
f10 = build({"kind": "cause", "text": "truck overturned while avoiding an animal", "source": src("driver_statement", "driver.pdf", speaker="driver")},
            {"kind": "cause", "text": "the truck collided with a stationary trailer due to over speeding",
             "source": src("police_record", "fir.pdf")},
            {"kind": "cause", "level": "observed_mechanism", "text": "vehicle found overturned on the roadside",
             "source": src("survey_observation", "survey.pdf")})
ok(f10.events[0].cause_status == "conflict_unresolved" and codes(f10) == ["CAUSE_CONFLICT"]
   and set(f10.conflicts[0].member_ids) == {"C1", "C2"}, "K  fixture 10: driver vs police -> conflict_unresolved, both members")
ok(len(f10.causes) == 3 and f10.reported_cause == "" and {c.level for c in f10.causes} == {"reported_cause", "observed_mechanism"},
   "K  fixture 10: all three statements kept; the survey observation is a different level; no winner in the brief")
ok([c.status for c in f10.causes] == ["reported", "documented", "observed"],
   "K  driver / police / surveyor are different evidentiary levels (never merged)")
f10b = build({"kind": "cause", "text": "an animal suddenly crossed the road", "source": src("driver_statement", "d.pdf")},
             {"kind": "cause", "text": "driver lost control due to speeding", "source": src("police_record", "fir.pdf")})
ok(f10b.events[0].cause_status == "not_comparable" and not f10b.conflicts and len(f10b.causes) == 2,
   "K  two differently worded unknown causes: not comparable, both kept, nothing chosen")
f10c = build({"kind": "cause", "text": "flood water entered the stores", "source": src("insured_statement", "a.pdf")},
             {"kind": "cause", "text": "heavy flooding in the area", "source": src("police_record", "b.pdf")})
ok(f10c.events[0].cause_status == "consistent" and not f10c.conflicts, "K  two sources naming the same peril: consistent")
f10d = build({"kind": "cause", "level": "loss_category", "text": "THEFT", "source": src("api", "website_api")},
             {"kind": "cause", "text": "unknown persons entered the premises by bending the fencing", "source": src("joint_inspection")})
ok(f10d.normalized_peril == "unknown" and len(f10d.causes) == 2,
   "K  the brief never prefers the one recognised peril over an unrecognised statement")
ok(build({"kind": "cause", "text": "stock stolen", "source": src("claim_form")},
         {"kind": "cause", "level": "loss_category", "text": "THEFT", "source": src("api", "website_api")}).normalized_peril
   == "theft_burglary", "K  every statement naming the same one peril -> that peril in the brief")

# ═══ D — dates ══════════════════════════════════════════════════════════════
print("\nD  dates / chronology")
f11 = build({"kind": "date", "role": "occurrence", "raw": "14/08/2026", "source": src("claim_form")},
            {"kind": "date", "role": "occurrence", "raw": "15/08/2026", "source": src("police_record", "fir.pdf")},
            {"kind": "date", "role": "intimation", "raw": "20/08/2026", "source": src("email_intimation")})
ok(codes(f11) == ["DATE_CONFLICT"] and f11.loss_date is None and len(f11.dates) == 3,
   "D  fixture 11: two occurrence dates -> DATE_CONFLICT, both kept, no loss date chosen")
ok([(c.date, c.role, bool(c.conflict_ids)) for c in f11.chronology] ==
   [("2026-08-14", "occurrence", True), ("2026-08-15", "occurrence", True), ("2026-08-20", "intimation", False)],
   "D  fixture 11: chronology keeps both dates with the conflict attached")
ok(any(k.kind == "elapsed_days" and k.status == "inputs_conflicting" for k in f11.calculations),
   "D  fixture 11: elapsed days is not computed from conflicting inputs")
f26 = build({"kind": "date", "role": "occurrence", "raw": "2026-09-02", "source": src("insured_statement")},
            {"kind": "date", "role": "discovery", "raw": "2026-09-05", "source": src("insured_statement")})
ok(f26.loss_date == "2026-09-02" and [d.role for d in f26.dates] == ["occurrence", "discovery"]
   and any(k.formula == "occurrence -> discovery" and k.result == "3" for k in f26.calculations),
   "D  fixture 26: discovery kept apart from occurrence (3 days later); the loss date is the occurrence")
f27 = build({"kind": "date", "role": "occurrence", "raw": "5th August 2026", "source": src("claim_form")},
            {"kind": "date", "role": "intimation", "raw": "3rd September 2026", "source": src("email_intimation")})
ok(f27.loss_date == "2026-08-05" and any(k.formula == "occurrence -> intimation" and k.result == "29" and k.status == "computed"
                                         for k in f27.calculations),
   "D  fixture 27: intimation 29 days after occurrence; the intimation date never becomes the loss date")
ok(not any("delay" in json.dumps(k.to_dict()).lower() for k in f27.calculations),
   "D  fixture 27: elapsed days is a fact, no delay judgement")
f27b = build({"kind": "date", "role": "occurrence", "raw": "05.08.2026", "source": src("claim_form")},
             {"kind": "date", "role": "intimation", "raw": "03.09.2026", "source": src("email_intimation")})
ok(f27b.loss_date is None and f27b.dates[0].candidates == ["2026-05-08", "2026-08-05"]
   and "DATE_PARSE_AMBIGUOUS" in f27b.uncertainty
   and any(k.kind == "elapsed_days" and k.status == "unresolved" for k in f27b.calculations),
   "D  '05.08.2026' with no stated order stays ambiguous (both readings), nothing computed")
f27c = build({"kind": "date", "role": "occurrence", "raw": "05.08.2026", "order": "dmy", "source": src("claim_form")})
ok(f27c.loss_date == "2026-08-05", "D  an order the reader established (dmy) resolves it")
fT = build({"kind": "date", "role": "occurrence", "raw": "2026-06-01", "source": src("claim_form", "cf.pdf")},
           {"kind": "time", "role": "occurrence", "raw": "02:15 hrs", "source": src("claim_form", "cf.pdf")})
ok(len(fT.dates) == 1 and fT.dates[0].time == "02:15", "D  a time from the same document joins its date")
fT2 = build({"kind": "date", "role": "occurrence", "raw": "2026-06-01", "source": src("claim_form")})
ok(fT2.dates[0].time is None and fT2.dates[0].precision == "day", "D  date known, time unknown")
ok(CL.parse_time("18.08.2026") is None and CL.parse_time("at 10.30 pm") == "22:30" and CL.parse_time("14:05") == "14:05"
   and CL.parse_time("12:10 AM") == "00:10" and CL.parse_time("13:00 PM") is None,
   "D  time parsing: a bare 'HH.MM' is not a time; am / pm honoured; impossible 12-hour times rejected")
fM = build({"kind": "date", "role": "occurrence", "raw": "August 2026", "source": src("claim_form")})
ok(fM.dates[0].precision == "month" and fM.loss_date == "2026-08" and not fM.chronology[0].order_known,
   "D  a month-precision date stays month precision (never padded to a day)")

# ═══ L — locations ══════════════════════════════════════════════════════════
print("\nL  locations")
f9 = build({"kind": "location", "role": "incident", "raw": "Warehouse 2, Industrial Area Phase 1", "source": src("claim_form")},
           {"kind": "location", "role": "survey", "raw": "Insured's head office", "source": src("survey_observation")},
           {"kind": "location", "role": "repair_workshop", "raw": "authorised service centre", "source": src("estimate")},
           {"kind": "location", "role": "storage", "raw": "Warehouse 5, Industrial Area Phase 1", "source": src("claim_form")})
ok([l.role for l in f9.locations] == ["incident", "survey", "repair_workshop", "storage"] and not f9.conflicts
   and f9.loss_location == "Warehouse 2, Industrial Area Phase 1",
   "L  fixture 9: incident / survey / repair / storage places kept apart, never substituted")
f9b = build({"kind": "location", "role": "incident", "raw": "Warehouse 2, Industrial Area", "source": src("claim_form")},
            {"kind": "location", "role": "incident", "raw": "Warehouse 5, Industrial Area", "source": src("police_record")})
ok(codes(f9b) == ["LOCATION_CONFLICT"] and all(l.precision == "conflicting" for l in f9b.locations)
   and f9b.loss_location is None, "L  two incident places -> LOCATION_CONFLICT, precision conflicting, no loss location chosen")
f9c = build({"kind": "location", "role": "incident", "raw": "Village Alpha, Block B, District C", "source": src("joint_inspection")},
            {"kind": "location", "role": "incident", "raw": "Village Alpha", "source": src("api", "website_api")})
ok(not f9c.conflicts, "L  the same place stated more and less fully is not a conflict")
f9d = build({"kind": "location", "role": "site", "raw": "WTG No. 23, hill top", "source": src("insured_statement")},
            {"kind": "location", "role": "incident", "raw": "", "source": src("claim_form")})
ok(f9d.locations[0].site_identifier == "23" and f9d.locations[1].precision == "unknown",
   "L  a site identifier is read from the wording; an empty place is 'unknown'")

# ═══ S — subjects / identifiers ═════════════════════════════════════════════
print("\nS  subjects / items / serials")
f8 = build(*[{"kind": "subject", "ref": r, "description": d, "source": src("joint_inspection", "jir.pdf")}
             for r, d in (("a", "Inverter 110 kW"), ("b", "Apples in cold store"), ("c", "Printer, model HP-4410"))],
           *[{"kind": "quantity", "subject": r, "role": "damaged", "raw": q, "source": src("joint_inspection", "jir.pdf")}
             for r, q in (("a", "2 Nos"), ("b", "about 800 crates"), ("c", "1 No"))])
ok(len(f8.subjects) == 3 and len(f8.affected) == 3 and [a.item for a in f8.affected] ==
   ["Inverter 110 kW", "Apples in cold store", "Printer, model HP-4410"], "S  fixture 8: three damaged items, verbatim")
ok(f8.subjects[0].category_candidates == ["inverter"] and f8.subjects[1].family_candidates == []
   and f8.to_dict()["affected"][1]["subject_matter"] == {"value": "Apples in cold store", "recognition": "unknown"},
   "S  unknown subject matter stays verbatim (apples are never forced into a family)")
ok(f8.subjects[2].identifiers[0].kind == "model" and f8.subjects[2].identifiers[0].raw == "HP-4410",
   "S  a model number is an identifier, not an amount")
f24 = build({"kind": "subject", "ref": "i", "description": "String inverter Sr. No. 44XX91 (last digits illegible)",
             "source": src("survey_observation")})
ok(f24.subjects[0].identifiers[0].partial and f24.subjects[0].identity_status == "item_unresolved"
   and "ITEM_IDENTITY_PARTIAL" in f24.uncertainty and f24.affected[0].identifier is None,
   "S  fixture 24: an incomplete serial -> item_unresolved, kept, never completed")
f24b = build({"kind": "subject", "ref": "g", "description": "Generator", "identifiers": [{"kind": "serial_number", "raw": "GN-4471"}],
              "source": src("claim_form")},
             {"kind": "subject", "ref": "g", "description": "Generator set", "identifiers": [{"kind": "serial_number", "raw": "GN-4417"}],
              "source": src("oem_report")})
ok(f24b.subjects[0].identity_status == "conflicting" and codes(f24b) == ["IDENTIFIER_CONFLICT"]
   and [i.raw for i in f24b.subjects[0].identifiers] == ["GN-4471", "GN-4417"] and f24b.subjects[0].other_descriptions == ["Generator set"],
   "S  two serials for one subject -> IDENTIFIER_CONFLICT, both kept, both descriptions kept")
ok(CL.identifiers_in("Vehicle No. MH12AB3456, LR No. 5521") and
   [(i.kind, i.raw) for i in CL.identifiers_in("Vehicle No. MH12AB3456, LR No. 5521")] ==
   [("lr_gr_number", "5521"), ("vehicle_number", "MH12AB3456")], "S  vehicle / LR numbers read as identifiers")
ok(not CL.identifiers_in("model of the machine was old"), "S  a label with no identifier-shaped value yields nothing")
raises(lambda: CL.build_claim_model([{"kind": "quantity", "subject": "zz", "role": "damaged", "raw": "2", "source": src("claim_form")}]),
       "S  a fact about an undescribed subject is refused", needle="subject")

# ═══ I — MD / BI, damaged interest vs claimed interest ══════════════════════
print("\nI  MD / BI")
f6 = build({"kind": "event", "event": "E1", "event_type": "breakdown", "source": src("insured_statement")},
           {"kind": "event", "event": "E2", "event_type": "shutdown", "source": src("scada", "scada.csv")},
           {"kind": "relation", "relation": "bi_results_from_md", "from": "E1", "to": "E2"},
           {"kind": "interest", "event": "E1", "interest": "material_damage", "occurred": True, "claimed": True, "source": src("claim_form")},
           {"kind": "interest", "event": "E2", "interest": "business_interruption", "occurred": True, "claimed": True, "source": src("claim_form")},
           {"kind": "value", "event": "E1", "amount_kind": "repair_estimate", "raw": "Rs 18,00,000", "source": src("estimate")},
           {"kind": "value", "event": "E2", "amount_kind": "bi_claim_value", "raw": "Rs 9,40,000", "source": src("claim_form")})
ok([(i.interest, i.occurred, i.claimed) for i in f6.interests] ==
   [("material_damage", "true", "true"), ("business_interruption", "true", "true")] and f6.bi_loss == "true",
   "I  fixture 6: MD and BI are separate interests, each with its own facts")
ok(kinds(f6, "values") == ["repair_estimate", "bi_claim_value"] and {v.event_id for v in f6.values} == {"E1", "E2"},
   "I  fixture 6: repair estimate and BI claim value kept apart, per event")
f7 = build({"kind": "subject", "ref": "g", "description": "WTG generator", "source": src("oem_report")},
           {"kind": "interest", "interest": "material_damage", "occurred": True, "claimed": False, "source": src("claim_form")},
           {"kind": "interest", "interest": "business_interruption", "occurred": True, "claimed": True, "source": src("claim_form")})
md = next(i for i in f7.interests if i.interest == "material_damage")
ok(md.occurred == "true" and md.claimed == "false" and len(f7.subjects) == 1,
   "I  fixture 7: physical damage retained although only BI is claimed (claim scope != loss scope)")
f7b = build({"kind": "interest", "interest": "business_interruption", "occurred": True, "source": src("scada")})
ok(f7b.interests[0].claimed == "unknown" and len(f7b.interests) == 1, "I  'claimed' is never inferred; MD is never inferred from BI")
f7c = build({"kind": "interest", "interest": "material_damage", "claimed": True, "source": src("claim_form")},
            {"kind": "interest", "interest": "material_damage", "claimed": False, "source": src("insured_statement", "letter.pdf")},
            {"kind": "interest", "interest": "material_damage", "claimed": True, "source": src("email_intimation")})
ok(f7c.interests[0].claimed == "unknown" and codes(f7c) == ["FACT_CONFLICT"],
   "I  contradictory 'claimed' statements -> FACT_CONFLICT; the field stays unknown (a later statement never wins)")
raises(lambda: M.ClaimInterest.from_dict({"interest": "sum_insured"}), "I  claim interests use the closed interest vocabulary")

# ═══ V — values / salvage / recovery ════════════════════════════════════════
print("\nV  values / salvage / recovery")
f16 = build({"kind": "value", "amount_kind": "repair_estimate", "raw": "Rs. 4,80,000", "source": src("estimate")},
            {"kind": "value", "amount_kind": "invoice_value", "raw": "Rs. 4,62,500", "source": src("invoice")})
ok([(v.kind, v.value_concept, v.normalized) for v in f16.values] ==
   [("repair_estimate", "claim_value", "480000"), ("invoice_value", "invoice_value", "462500")] and not f16.conflicts,
   "V  fixture 16: estimate and invoice are different concepts — both kept, no conflict")
f16b = build({"kind": "value", "amount_kind": "claim_value", "raw": "Rs 2,00,00,000", "source": src("email_intimation")},
             {"kind": "value", "amount_kind": "claim_value", "raw": "1,80,00,000", "source": src("claim_form")})
ok(codes(f16b) == ["VALUE_CONFLICT"] and len(f16b.values) == 2 and f16b.values[1].currency is None,
   "V  the same kind stated differently -> VALUE_CONFLICT; an unmarked figure gets no currency")
f17 = build({"kind": "subject", "ref": "m", "description": "motor 55 kW", "source": src("claim_form")},
            {"kind": "attribute", "subject": "m", "attribute": "repair_disposition", "raw": "repairable by rewinding",
             "source": src("estimate", "workshop.pdf")},
            {"kind": "attribute", "subject": "m", "attribute": "repair_disposition", "raw": "beyond economical repair, replacement needed",
             "source": src("insured_statement")},
            {"kind": "value", "subject": "m", "amount_kind": "repair_estimate", "raw": "Rs 85,000", "source": src("estimate", "workshop.pdf")},
            {"kind": "value", "subject": "m", "amount_kind": "replacement_estimate", "raw": "Rs 3,10,000", "source": src("quotation")})
ok([a.normalized for a in f17.attributes] == ["repair", "replacement"] and codes(f17) == ["REPAIR_REPLACEMENT_CONFLICT"]
   and kinds(f17, "values") == ["repair_estimate", "replacement_estimate"],
   "V  fixture 17: repair vs replacement disagreement recorded; both estimates kept")
f15 = build(*[{"kind": "salvage", "salvage": k, "amount_raw": a, "source": src(c)} for k, a, c in (
    ("offered", "Rs 50,000", "insurer_record"), ("buyer_offer", "Rs 55,000", "quotation"),
    ("approved_offer", "Rs 55,000", "insurer_record"), ("assessment_deduction", "Rs 50,000", "survey_observation"))],
            {"kind": "salvage", "salvage": "realized", "amount_raw": "Rs 52,000", "date_raw": "2026-10-04", "source": src("invoice")},
            {"kind": "salvage", "salvage": "retained_by_insured", "raw": "insured retained the damaged cable scrap",
             "source": src("insured_statement")})
ok(kinds(f15, "salvage") == ["offered", "buyer_offer", "approved_offer", "assessment_deduction", "realized", "retained_by_insured"]
   and kinds(f15, "values") == ["salvage_offer", "salvage_buyer_offer", "salvage_approved_offer", "salvage_deduction", "salvage_realized"],
   "V  fixture 15: offer / buyer offer / approved offer / realised / deduction never collapsed")
ok(not [c for c in f15.conflicts if c.reason_code == "VALUE_CONFLICT"], "V  fixture 15: different salvage kinds are not a conflict")
ok(f15.salvage[4].date_id and next(d for d in f15.dates if d.date_id == f15.salvage[4].date_id).role == "disposal",
   "V  fixture 15: the realised salvage carries its disposal date")
fR = build({"kind": "recovery", "recovery": "fir", "reference": "FIR 112/2026", "date_raw": "2026-05-12", "source": src("police_record")},
           {"kind": "recovery", "recovery": "carrier_claim_lodged", "raw": "monetary claim lodged on the transporter",
            "amount_raw": "Rs 1,20,000", "source": src("carrier_document")},
           {"kind": "recovery", "recovery": "transporter_damage_certificate", "reference": "DC-19", "source": src("carrier_document")},
           {"kind": "recovery", "recovery": "recovery_received", "amount_raw": "Rs 40,000", "source": src("insurer_record")})
ok(kinds(fR, "recoveries") == ["fir", "carrier_claim_lodged", "transporter_damage_certificate", "recovery_received"]
   and kinds(fR, "values") == ["recovery_claimed", "recovery_received"]
   and next(d for d in fR.dates if d.date_id == fR.recoveries[0].date_id).role == "police_report",
   "V  recovery facts recorded (FIR date is a police-report date, never the loss date); no legal conclusion")
ok(fR.loss_date is None and "LOSS_DATE_MISSING" in fR.uncertainty, "V  no occurrence date stated -> LOSS_DATE_MISSING")

# ═══ X — expense lifecycle ══════════════════════════════════════════════════
print("\nX  expenses")
f22 = build({"kind": "expense", "head": "debris_removal", "incurred": True, "claimed": False, "amount_raw": "Rs 40,000",
             "source": src("invoice")})
e22 = f22.expense_heads[0]
ok((e22.head, e22.incurred, e22.claimed, e22.supported) == ("debris_removal", "true", "false", "unknown")
   and f22.values[0].kind == "debris_cost" and e22.value_ids == [f22.values[0].value_id],
   "X  fixture 22: debris incurred, not claimed; amount kept as a claim-side cost")
f23 = build({"kind": "expense", "head": "professional_fees", "claimed": True, "supported": False, "source": src("claim_form")},
            {"kind": "expense", "head": "escalation", "claimed": True, "label": "20% extra due to price hike", "source": src("estimate")})
ok([(e.head, e.incurred, e.claimed, e.supported) for e in f23.expense_heads] ==
   [("professional_fees", "unknown", "true", "false"), ("escalation", "unknown", "true", "unknown")],
   "X  fixture 23: claimed but unsupported; incurred never inferred from claimed")
f23b = build({"kind": "expense", "head": "air freight charter", "incurred": True, "source": src("invoice")})
ok(f23b.to_dict()["expense_heads"][0]["head"] == {"value": "air freight charter", "recognition": "unknown"},
   "X  an unseen expense head stays verbatim")
ok(not any(k in json.dumps(f22.to_dict()) for k in ("responds", "applies", "granted")),
   "X  no add-on response is stated — lifecycle facts only")

# ═══ Q — quantities ═════════════════════════════════════════════════════════
print("\nQ  quantities")
f12 = build({"kind": "subject", "ref": "c", "description": "DC cable 4 sq mm", "source": src("joint_inspection")},
            {"kind": "quantity", "subject": "c", "role": "stolen", "raw": "approximately 3,500 metres", "source": src("joint_inspection")})
q = f12.quantities[0]
ok((q.quantity, q.uom, q.exactness, q.status) == ("3500", "metres", "approximate", "approximate"),
   "Q  fixture 12: approximate quantity keeps its figure, unit and approximation")
ok(f12.subjects[0].family_candidates == [], "Q  cable gets no subject-family candidate (left open)")
f13 = build({"kind": "subject", "ref": "a", "description": "crates of fruit", "source": src("carrier_document")},
            {"kind": "quantity", "subject": "a", "role": "dispatched", "raw": "990 crates", "source": src("carrier_document", "lr.pdf")},
            {"kind": "quantity", "subject": "a", "role": "recovered", "raw": "642 crates", "source": src("survey_observation", "site_note.pdf")},
            {"kind": "quantity", "subject": "a", "role": "damaged", "raw": "45 crates", "source": src("survey_observation", "site_note.pdf")})
t = next(k for k in f13.calculations if k.kind == "quantity_tally")
ok(t.result == "348" and t.status == "unresolved" and t.reason_code == "QUANTITY_TALLY_UNRESOLVED" and len(f13.quantities) == 3,
   "Q  fixture 13: 990 dispatched / 642 recovered / 45 broken: difference 348 kept, overlap unknown -> unresolved, all facts kept")
f13b = build({"kind": "quantity", "role": "dispatched", "raw": "100 bags", "source": src("carrier_document")},
             {"kind": "quantity", "role": "received", "raw": "90 bags", "source": src("delivery_record")},
             {"kind": "quantity", "role": "short", "raw": "10 bags", "source": src("delivery_record")})
ok(next(k for k in f13b.calculations if k.kind == "quantity_tally").status == "consistent",
   "Q  a printed shortage equal to the difference is consistent")
f13c = build({"kind": "quantity", "role": "dispatched", "raw": "990 crates", "source": src("carrier_document", "lr.pdf")},
             {"kind": "quantity", "role": "dispatched", "raw": "1,000 crates", "source": src("invoice", "inv.pdf")},
             {"kind": "quantity", "role": "received", "raw": "642 crates", "source": src("delivery_record")})
ok("QUANTITY_CONFLICT" in codes(f13c) and next(k for k in f13c.calculations if k.kind == "quantity_tally").status
   == "inputs_conflicting", "Q  two dispatch counts -> QUANTITY_CONFLICT; the tally is not forced")

# ═══ O — overloading arithmetic ═════════════════════════════════════════════
print("\nO  overloading arithmetic")
f18 = build({"kind": "attribute", "attribute": "gvw", "raw": "16,200 kg", "source": src("carrier_document", "rc.pdf")},
            {"kind": "attribute", "attribute": "unladen_weight", "raw": "5,700 kg", "source": src("carrier_document", "rc.pdf")},
            {"kind": "attribute", "attribute": "actual_load", "raw": "14.3 MT", "source": src("carrier_document", "weighbridge.pdf")})
calc = {k.kind: k for k in f18.calculations}
ok((calc["payload"].result, calc["payload"].unit) == ("10500", "kg") and calc["excess_load"].result == "3800"
   and calc["excess_load_percentage"].result == "36.19" and all(k.status == "computed" for k in calc.values()),
   "O  fixture 18: payload 10,500 kg, excess 3,800 kg, 36.19 %")
ok(all(k.derivation.method == "arithmetic" and k.inputs for k in f18.calculations)
   and calc["payload"].input_values == {"A1": "16,200 kg", "A2": "5,700 kg"},
   "O  every calculation names its inputs and keeps them verbatim")
ok(not re.search(r"breach|overload\w*\"?\s*:\s*true|tolerance|admissib|inadmissib|violat", json.dumps(f18.to_dict()), re.I),
   "O  no breach / tolerance / admissibility conclusion anywhere")
f18b = build({"kind": "attribute", "attribute": "gvw", "raw": "16,200", "source": src("carrier_document")},
             {"kind": "attribute", "attribute": "unladen_weight", "raw": "5.7 t", "source": src("carrier_document")})
ok(f18b.calculations[0].status == "units_incompatible" and f18b.calculations[0].result is None,
   "O  a unitless figure is never assumed to share the other's unit")
f18c = build({"kind": "attribute", "attribute": "gvw", "raw": "16,200 kg", "source": src("carrier_document", "rc.pdf")},
             {"kind": "attribute", "attribute": "gvw", "raw": "18,500 kg", "source": src("police_record", "fir.pdf")},
             {"kind": "attribute", "attribute": "unladen_weight", "raw": "5,700 kg", "source": src("carrier_document", "rc.pdf")})
ok(f18c.calculations[0].status == "inputs_conflicting" and "FACT_CONFLICT" in codes(f18c),
   "O  two GVW readings -> no payload computed, conflict recorded")

# ═══ B — BI / SCADA ═════════════════════════════════════════════════════════
print("\nB  BI / SCADA")
f29 = build({"kind": "event", "event": "E1", "event_type": "shutdown", "source": src("scada", "scada.csv")},
            {"kind": "date", "role": "shutdown_start", "raw": "2026-07-01 14:20", "source": src("scada", "scada.csv")},
            {"kind": "date", "role": "restart", "raw": "2026-07-26 09:05", "source": src("scada", "scada.csv")},
            {"kind": "attribute", "attribute": "pre_loss_generation", "raw": "1,250 MWh", "source": src("scada", "scada.csv")},
            {"kind": "attribute", "attribute": "ppa_tariff", "raw": "Rs 3.45 per kWh", "source": src("claim_form")},
            {"kind": "value", "amount_kind": "bi_claim_value", "raw": "Rs 43,12,500", "source": src("claim_form")})
ok([(d.role, d.normalized, d.time) for d in f29.dates] == [("shutdown_start", "2026-07-01", "14:20"), ("restart", "2026-07-26", "09:05")],
   "B  fixture 29: shutdown and restart dates + times from SCADA")
ok([k.result for k in f29.calculations if k.formula == "shutdown_start -> restart"] == ["25"],
   "B  fixture 29: 25 days elapsed (fact); no BI payable is computed")
ok({k.kind for k in f29.calculations} <= {"elapsed_days"} and f29.attributes[0].number == "1250" and f29.attributes[0].unit == "MWh",
   "B  fixture 29: generation / tariff inputs preserved; no indemnity arithmetic")
ok(f29.loss_date is None, "B  a shutdown start is never taken as the occurrence date")

# ═══ H — photographs ════════════════════════════════════════════════════════
print("\nH  photographs")
f28 = build({"kind": "photo", "photo_id": "IMG_0412", "timestamp_raw": "2026-09-09 10:14", "location_raw": "boundary, gate 2",
             "subject_text": "fence", "observation": "a cut opening in the boundary fence near gate 2",
             "source": src("photograph", "IMG_0412.jpg")})
ok(len(f28.photos) == 1 and f28.photos[0].observation == "a cut opening in the boundary fence near gate 2"
   and f28.photos[0].date == "2026-09-09" and f28.photos[0].time == "10:14",
   "H  fixture 28: photo metadata + observation verbatim")
ok(not f28.causes and all(not e.peril_candidates for e in f28.events),
   "H  fixture 28: a photograph creates no cause statement and no peril (no causal inference)")
ok([c.label for c in f28.chronology] == ["photograph"], "H  the photo timestamp is in the chronology")

# ═══ T — third party, transhipment, phase ═══════════════════════════════════
print("\nT  third party / transhipment / phase")
f30 = build({"kind": "event", "event": "E1", "event_type": "third_party_damage", "source": src("insured_statement")},
            {"kind": "cause", "text": "crane boom fell on the neighbouring house", "source": src("insured_statement")},
            {"kind": "subject", "ref": "h", "description": "neighbour's house (third party property)", "source": src("survey_observation")},
            {"kind": "interest", "interest": "liability", "occurred": True, "source": src("insured_statement")})
ok(f30.third_party_damage == "true" and f30.subjects[0].family_candidates == ["third_party_property"]
   and perils_of(f30.causes[0]) == ["accidental_damage"], "T  fixture 30: third-party property damage event recorded")
f14 = build({"kind": "event", "event": "E1", "event_type": "accident", "source": src("police_record")},
            {"kind": "event", "event": "E2", "event_type": "transhipment", "source": src("carrier_document")},
            {"kind": "relation", "relation": "follows", "from": "E1", "to": "E2"},
            {"kind": "attribute", "event": "E2", "attribute": "transhipment", "raw": "goods transhipped to alternate vehicle at the spot",
             "source": src("carrier_document")},
            {"kind": "attribute", "event": "E2", "attribute": "alternate_vehicle", "raw": "RJ14GB7788", "source": src("carrier_document")},
            {"kind": "quantity", "event": "E2", "role": "transhipped", "raw": "180 bags", "source": src("carrier_document")})
ok(isinstance(f14.events[1].event_type, UnknownTerm) and f14.events[1].event_type.value == "transhipment"
   and f14.attributes[1].raw == "RJ14GB7788" and f14.attributes[1].number is None
   and f14.quantities[0].role == "transhipped" and f14.quantities[0].event_id == "E2",
   "T  fixture 14: transhipment after the accident is its own event; vehicle number never read as a figure")
f25 = build({"kind": "cause", "text": "stock found damaged in the godown", "source": src("insured_statement")})
ok(f25.events[0].phase_status == "unknown" and f25.risk_stage == "unknown", "T  fixture 25: loss phase unknown when unstated")
f25b = build({"kind": "cause", "text": "pump seized during the testing run", "source": src("insured_statement")})
ok(f25b.risk_stage == "testing" and f25b.events[0].phases[0].matched == "testing run",
   "T  phase from claim evidence ('testing run'), with its wording")
f25c = build({"kind": "cause", "text": "damaged during unloading at site", "source": src("insured_statement", "a.pdf")},
             {"kind": "cause", "text": "found damaged while in transit", "source": src("carrier_document", "b.pdf")})
ok(f25c.events[0].phase_status == "conflicting" and "PHASE_CONFLICT" in codes(f25c) and f25c.risk_stage == "unknown",
   "T  two phases stated -> conflicting, both kept")

# ═══ N — policy independence; claim facts never policy facts ════════════════
print("\nN  policy independence / separation")
ok(list(inspect.signature(CL.build_claim_model).parameters) == ["statements"],
   "N  build_claim_model takes the claim statements only — no policy input exists")
_cl_tree = ast.parse(io.open(os.path.join(_ROOT, "backend", "policy_engine", "claim.py"), encoding="utf-8").read())
_cl_imp = {(n.module or "") for n in ast.walk(_cl_tree) if isinstance(n, ast.ImportFrom)} | \
          {a.name for n in ast.walk(_cl_tree) if isinstance(n, ast.Import) for a in n.names}
ok(not {"backend.policy_engine.reconcile", "backend.policy_engine.state", "backend.policy_engine.grounding",
        "backend.policy_engine.layout", "backend.policy_engine.roles"} & _cl_imp,
   "N  claim.py reads no policy stage (layout / grounding / reconcile / state / roles)")
FIX20 = [{"kind": "cause", "text": "flood water entered the site stores after heavy rain", "source": src("joint_inspection", "jir.pdf")},
         {"kind": "subject", "ref": "p", "description": "pipes stored at site", "source": src("joint_inspection", "jir.pdf")},
         {"kind": "value", "amount_kind": "claim_value", "raw": "Rs 43,79,69,332", "source": src("claim_form")},
         {"kind": "date", "role": "occurrence", "raw": "2026-07-02", "source": src("claim_form")}]
before = CL.build_claim_model(FIX20).to_dict()
from backend.policy_engine import layout as LY  # noqa: E402
from backend.policy_engine import reconcile as RC  # noqa: E402
for pol in (["SCHEDULE\nSum Insured: Rs 43,79,69,332\nPerils: Fire, Flood, Storm\nMarine-cum-Erection"],
            ["POLICY SCHEDULE\nMachinery Breakdown\nSum Insured Rs 5,00,000\nFlood excluded"]):
    RC.reconcile([LY.parse_document("pol", [{"page_no": 1, "text": pol[0], "method": "plumber"}])])
    ok(CL.build_claim_model(FIX20).to_dict() == before,
       "N  fixture 20: the same claim normalises identically under a different policy context (%s...)" % pol[0][:22].replace("\n", " "))
ok(before["values"][0]["value_concept"] == "claim_value",
   "N  a claim figure equal to a policy figure stays claim_value (never policy_si)")
raises(lambda: CL.statements_from_fields("Policy.PDF", "POLICY", {"estimated_loss": "5,00,000"}),
       "N  a policy document is never claim evidence", needle="CLAIM_SOURCE_NOT_CLAIM")
raises(lambda: M.ClaimSource.from_dict({"category": "claim_form", "source_type": "policy_document", "document_id": "x"}),
       "N  a claim source can never be a policy / endorsement document")
raises(lambda: M.ClaimValue.from_dict({"label": "x", "amount": 1, "value_concept": "policy_si", "kind": "claim_value",
                                       "origin": {"source_type": "claim_document"}}), "N  a claim amount can never be policy_si")
raises(lambda: M.ClaimValue.from_dict({"label": "x", "amount": 1, "value_concept": "claim_value", "kind": "sublimit",
                                       "origin": {"source_type": "claim_document"}}), "N  claim amount kinds are closed (no sublimit)")
raises(lambda: M.ClaimValue.from_dict({"label": "x", "amount": 1, "value_concept": "claim_value", "kind": "invoice_value",
                                       "origin": {"source_type": "claim_document"}}),
       "N  a claim amount's kind and concept agree", needle="concept")

# ═══ J — model validation + JSON ════════════════════════════════════════════
print("\nJ  model / serialisation")
ALL = [f1, f2, f3, f4, f5, f6, f7, f8, f9, f10, f11, f12, f13, f14, f15, f16, f17, f18, f19, f22, f23, f24, f25, f26, f27,
       f28, f29, f30]
ok(all(M.ClaimModel.from_dict(json.loads(json.dumps(m.to_dict()))).to_dict() == m.to_dict() for m in ALL),
   "J  every fixture model round-trips through JSON unchanged (%d)" % len(ALL))
ok(all(CL.build_claim_model(FIX20).key == CL.build_claim_model(FIX20).key for _ in range(2)) and len(before["key"]) == 16,
   "J  the claim key is a stable hash of the claim facts")
ok(len({m.key for m in ALL}) == len(ALL), "J  different claims, different keys")
_g = json.loads(json.dumps(f2.to_dict()))
_g["events"][0]["cause_ids"] = ["C99"]
raises(lambda: M.ClaimModel.from_dict(_g), "J  a dangling fact id is rejected", needle="C99")
_g = json.loads(json.dumps(f2.to_dict()))
_g["dates"][1]["date_id"] = _g["dates"][0]["date_id"]
raises(lambda: M.ClaimModel.from_dict(_g), "J  duplicate fact ids are rejected", needle="duplicate")
_g = json.loads(json.dumps(f11.to_dict()))
_g["conflicts"][0]["member_ids"] = ["D1"]
raises(lambda: M.ClaimModel.from_dict(_g), "J  a conflict names at least two facts or its one subject", needle="conflict")
raises(lambda: M.ClaimDate.from_dict({"date_id": "D1", "role": "loss", "raw": "x"}), "J  date roles are closed (no generic 'loss')")
raises(lambda: M.QuantityFact.from_dict({"quantity_id": "Q1", "role": "dispatched", "raw": "10", "quantity": "10",
                                         "exactness": "roughly"}), "J  exactness is closed")
raises(lambda: M.Calculation.from_dict({"calc_id": "K1", "kind": "breach_check", "formula": "x", "status": "computed",
                                        "derivation": {"method": "arithmetic", "inputs": ["A1"]}}),
       "J  calculation kinds are closed (no breach check)")
ok(M.ClaimModel.from_dict({"loss_date": "2026-09-01", "reported_cause": "fire", "normalized_peril": "fire",
                           "affected": [], "risk_stage": "operational"}).reported_cause == "fire",
   "J  the P1 claim_truth shape still loads (additive change)")
_fields = set()


def _walk(cls, seen=None):
    seen = seen or set()
    if cls in seen:
        return
    seen.add(cls)
    for f in dataclasses.fields(cls):
        for k in ("control", "domain"):
            if f.metadata.get(k):
                _fields.add(f.metadata[k])
        for t in [typing.get_type_hints(cls)[f.name]] + list(typing.get_args(typing.get_type_hints(cls)[f.name])):
            for x in [t] + list(typing.get_args(t)):
                if isinstance(x, type) and dataclasses.is_dataclass(x):
                    _walk(x, seen)


_walk(M.ClaimModel)
_decisions = {"coverage_status", "claim_admissibility", "derivation_role", "operative_value_status", "excess_status",
              "sublimit_state", "addon_state", "exclusion_engagement", "exclusion_effect", "warranty_compliance",
              "section_role", "insuring_status", "limit_type", "policy_side_concepts"}
ok(not _fields & _decisions, "J  no ClaimModel field uses a coverage / admissibility / SI / excess vocabulary %s"
   % sorted(_fields & _decisions))

# ═══ R — generic regressions found on the real corpus ═══════════════════════
print("\nR  real-corpus classes as synthetic regressions")
r1 = build({"kind": "date", "role": "occurrence", "raw": "18.08.2026", "source": src("joint_inspection", "jir.pdf")},
           {"kind": "date", "role": "occurrence", "raw": "18th of August 2026", "source": src("meeting_record", "mom.pdf")},
           {"kind": "date", "role": "occurrence", "raw": "August 2026", "source": src("insured_statement", "letter.pdf")})
ok(not r1.conflicts and r1.loss_date == "2026-08-18" and r1.dates[1].precision == "day",
   "R  '18th of August 2026' is a day; a month reading compatible with the day is not a conflict")
r2 = build({"kind": "value", "amount_kind": "invoice_value", "raw": "Rs 80,22,553", "source": src("invoice", "inv_a.pdf")},
           {"kind": "value", "amount_kind": "invoice_value", "raw": "Rs 60,00,315", "source": src("invoice", "inv_b.pdf")},
           {"kind": "date", "role": "invoice", "raw": "14-10-2025", "source": src("invoice", "inv_a.pdf")},
           {"kind": "date", "role": "invoice", "raw": "22-07-2025", "source": src("invoice", "inv_b.pdf")},
           {"kind": "date", "role": "survey", "raw": "2026-09-08", "source": src("meeting_record", "mom.pdf")},
           {"kind": "date", "role": "survey", "raw": "2026-09-11", "source": src("joint_inspection", "jir.pdf")})
ok(not r2.conflicts and len(r2.values) == 2 and len(r2.dates) == 4,
   "R  two invoices / two survey visits are separate facts, not conflicts (only singular claim facts conflict)")
r3 = build({"kind": "cause", "text": "Reportedly fire due to short circuit in the electrical panel", "source": src("email_intimation", "a.pdf")},
           {"kind": "cause", "text": "probable electric short circuit", "source": src("police_record", "b.pdf")},
           {"kind": "cause", "level": "loss_category", "text": "FIRE", "source": src("api", "website_api")},
           {"kind": "cause", "level": "loss_category", "text": "BREAKDOWN", "source": src("claim_form", "c.pdf")})
ok(not [c for c in r3.conflicts if set(c.member_ids) & {"C1", "C2"}]
   and r3.reported_cause == "" and r3.causes[0].status == "reported",
   "R  'fire due to short circuit' joins fire and short circuit (one causal account, no conflict)")
ok([c.level for c in r3.causes][2:] == ["loss_category", "loss_category"]
   and [c.member_ids for c in r3.conflicts if c.reason_code == "CAUSE_CONFLICT"] in ([], [["C3", "C4"]]),
   "R  a registered loss category is its own level, never compared with a narrative cause")
r3b = build({"kind": "cause", "level": "loss_category", "text": "FIRE", "source": src("api", "website_api")},
            {"kind": "cause", "level": "loss_category", "text": "THEFT", "source": src("claim_form", "c.pdf")})
ok(r3b.events[0].cause_status == "conflict_unresolved", "R  two different loss categories still conflict (within their level)")
r4 = build({"kind": "date", "role": "occurrence", "raw": "04/09/2026 Date To: 05/09/2026", "source": src("police_record")})
ok(r4.dates[0].normalized is None and r4.dates[0].candidates == ["2026-04-09", "2026-09-04", "2026-05-09", "2026-09-05"]
   and r4.loss_date is None, "R  a from / to date field keeps every reading and no single value")
r5 = build({"kind": "location", "role": "incident", "raw": "Vill Sherpur Khelmau, Haridwar 247665", "source": src("joint_inspection", "a.pdf")},
           {"kind": "location", "role": "incident", "raw": "Hill Shrepur Khelmau Narsan Haridwar 274665", "source": src("joint_inspection", "b.pdf")},
           {"kind": "location", "role": "incident", "raw": "Haridwar, Uttarakhand", "source": src("email_intimation", "c.pdf")})
ok(not r5.conflicts and all(l.precision != "conflicting" for l in r5.locations) and r5.loss_location is None,
   "R  OCR / spelling variants and shorter addresses are not a conflict; no single place is chosen either")

r6 = build({"kind": "subject", "ref": "c", "description": "cash (currency notes)", "source": src("insured_statement")},
           {"kind": "quantity", "subject": "c", "role": "stolen", "raw": "340000 INR", "source": src("insured_statement")})
ok((r6.quantities[0].quantity, r6.quantities[0].uom) == ("340000", "INR") and r6.subjects[0].family_candidates == ["money"],
   "R  a counted sum of money keeps its figure and currency as the unit")
ok([p.peril for p in CL.peril_candidates("some unknown person opened the box and took away the cash", "c")] == ["theft_burglary"]
   and isinstance(CL.peril_candidates("unknown persons entered the premises by bending the fencing", "c")[0].peril, UnknownTerm),
   "R  'took away' is theft wording; mere entry is not forced to a peril (stays verbatim)")
ok(CL.build_claim_model([{"kind": "quantity", "role": "damaged", "raw": "One", "source": src("claim_form")}]).quantities[0].exactness
   == "unknown", "R  a quantity in words is kept verbatim, figure unknown (never guessed)")

# ═══ C — real corpus ════════════════════════════════════════════════════════
print("\nC  real corpus: stored claim-side field sets + API records")
repos = sorted(glob.glob(os.path.join(_ROOT, "storage", "doc_repo", "*.json")))
stats = {"cases": 0, "docs": 0, "refused": 0, "statements": 0, "events": 0, "dates": 0, "causes": 0, "known": 0, "unknown": 0,
         "subjects": 0, "quantities": 0, "values": 0, "conflicts": {}, "ambiguous_dates": 0, "api": 0}
if not repos:
    print("  SKIP  no storage/doc_repo on this machine")
healthy, isolated, separate, kept = True, True, True, True
for p in repos:
    try:
        repo = json.load(io.open(p, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        continue
    case = os.path.basename(p)[:-5]
    sts = []
    for name, d in (repo.get("documents") or {}).items():
        stats["docs"] += 1
        try:
            got = CL.statements_from_fields(name, d.get("doc_type"), d.get("fields") or {}, d.get("field_pages") or {})
        except CL.ClaimInputError:
            stats["refused"] += 1
            continue
        f = d.get("fields") or {}
        n_items = len([r for r in (f.get("item_quantities") or []) if isinstance(r, dict) and not CL._blank(r.get("item"))])
        kept &= sum(1 for s in got if s["kind"] == "subject" and "#item" not in s.get("ref", "")) == n_items
        kept &= sum(1 for s in got if s["kind"] == "cause") == sum(1 for k in ("cause_of_loss_short", "cause_of_loss_brief")
                                                                   if not CL._blank(f.get(k)))
        sts += got
    api_p = os.path.join(_ROOT, "storage", "uploads", case, "_api_fields.json")
    if os.path.exists(api_p):
        raw_api = json.load(io.open(api_p, encoding="utf-8")).get("raw_summary") or {}
        got = CL.statements_from_api(raw_api)
        stats["api"] += 1
        sts += got
    if not sts:
        continue
    stats["cases"] += 1
    stats["statements"] += len(sts)
    try:
        cm = CL.build_claim_model(sts)
        again = CL.build_claim_model(list(sts))
    except Exception as e:  # noqa: BLE001
        healthy = False
        print("        %s: %s" % (case, e))
        continue
    healthy &= M.ClaimModel.from_dict(json.loads(json.dumps(cm.to_dict()))).to_dict() == cm.to_dict() and again.key == cm.key
    separate &= all(v.value_concept not in O.values("policy_side_concepts") and v.origin.source_type not in ("policy_document", "endorsement")
                    for v in cm.values)
    separate &= all(d.role != "occurrence" or d.label in ("date_of_loss", "dateLoss") for d in cm.dates)
    isolated &= all(s.document_id == "website_api" or s.document_id in (repo.get("documents") or {})
                    for x in cm.dates + cm.causes + cm.values for s in x.sources)
    gp = glob.glob(os.path.join(_TOOLS, "golden", "policy", "cases", case + ".json"))
    if gp:      # draft goldens are advisory, never normative: printed, not asserted
        gl = json.load(io.open(gp[0], encoding="utf-8")).get("claim_truth", {}).get("loss_date")
        print("        advisory  %s loss date %s vs draft golden %s%s" % (case, cm.loss_date, gl, "" if cm.loss_date == gl else "  <- differs"))
    stats["events"] += len(cm.events)
    stats["dates"] += len(cm.dates)
    stats["ambiguous_dates"] += sum(1 for d in cm.dates if d.raw and d.normalized is None)
    stats["causes"] += len(cm.causes)
    stats["known"] += sum(1 for c in cm.causes if any(O.is_known(x.peril) for x in c.peril_candidates))
    stats["unknown"] += sum(1 for c in cm.causes if not any(O.is_known(x.peril) for x in c.peril_candidates))
    stats["subjects"] += len(cm.subjects)
    stats["quantities"] += len(cm.quantities)
    stats["values"] += len(cm.values)
    for c in cm.conflicts:
        stats["conflicts"][c.reason_code] = stats["conflicts"].get(c.reason_code, 0) + 1
        if c.reason_code == "DATE_CONFLICT":
            ds = [d for d in cm.dates if d.date_id in c.member_ids]
            separate &= all(d.role in CL._SINGULAR_DATES for d in ds)
            separate &= any(not CL._compatible(a.normalized, z.normalized) for a in ds for z in ds) or \
                len({d.time for d in ds if d.time}) > 1
if repos:
    print("        " + json.dumps(stats))
    ok(stats["cases"] >= 1 and healthy, "C  %d real cases build, validate, round-trip and hash stably" % stats["cases"])
    ok(stats["refused"] >= 1, "C  %d policy-classified documents refused as claim evidence" % stats["refused"])
    ok(separate, "C  every real claim value is claim-side; only a loss-date field ever yields an occurrence date")
    ok(isolated, "C  every fact cites a document of its own case (or the API)")
    ok(kept, "C  every item row and every cause wording the reader found became a claim fact (nothing dropped)")

# ═══ Z — vocabulary / offline / literals / unwired ══════════════════════════
print("\nZ  no coverage decision / offline / unwired")
FORBID = re.compile(r"cover(ed|age)|admissib|applicab|breach|exclu|operative|primary_si|responds|winner|choose|deductible|"
                    r"sublimit|policy_si|sum_insured|warrant", re.I)
idents = set()
for node in ast.walk(_cl_tree):
    if isinstance(node, ast.Name):
        idents.add(node.id)
    elif isinstance(node, ast.Attribute):
        idents.add(node.attr)
    elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        idents.add(node.name)
    elif isinstance(node, ast.arg):
        idents.add(node.arg)
ok(not sorted(i for i in idents if FORBID.search(i)),
   "Z  claim.py: no coverage / admissibility / SI / excess / breach identifier %s" % sorted(i for i in idents if FORBID.search(i)))
ok(all(m.startswith("backend.policy_engine") or m in ("__future__", "re", "io", "json", "os", "hashlib", "decimal",
                                                      "functools", "typing", "datetime") for m in _cl_imp),
   "Z  claim.py imports no provider / pipeline / network module %s" % sorted(_cl_imp))
_out = json.dumps([m.to_dict() for m in ALL])
ok(not re.search(r"\"(covered|not_covered|admissible|inadmissible|applicable_si|applicable_excess|breach|excluded|"
                 r"exclusion_applies|addon_responds|prima_facie\w*)\"", _out),
   "Z  no coverage / admissibility value in any fixture model")
from backend.policy_engine import engine_version  # noqa: E402
_old = os.environ.pop("POLICY_ENGINE", None)
ok(engine_version() == "v1", "Z  POLICY_ENGINE still defaults to v1")
if _old is not None:
    os.environ["POLICY_ENGINE"] = _old
_imp = [p for p in glob.glob(os.path.join(_ROOT, "backend", "**", "*.py"), recursive=True)
        if os.sep + "policy_engine" + os.sep not in p and "policy_engine" in io.open(p, encoding="utf-8", errors="ignore").read()]
_imp += [p for p in glob.glob(os.path.join(_ROOT, "frontend", "**", "*.py"), recursive=True)
         if "policy_engine" in io.open(p, encoding="utf-8", errors="ignore").read()]
ok(not _imp, "Z  nothing in the pipeline / frontend imports the engine (v2 unwired) %s" % _imp)
ok(not hasattr(CL, "classify") and "router" not in io.open(os.path.join(_ROOT, "backend", "policy_engine", "claim.py"),
                                                            encoding="utf-8").read(),
   "Z  no classifier / provider path in P5 (the optional call is deferred)")

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
