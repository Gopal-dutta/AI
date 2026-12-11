"""tools/test_fire1_real_document_generalization.py -- FIRE-1 real-document corrections, offline.

Generalised rules exposed by the first controlled real Fire ILA validation, proven on
SYNTHETIC, unrelated claim identities (Fire / property, Engineering / equipment, Marine /
stock-transit) -- never on the real case's names, places, numbers or wording. Zero provider /
network calls; pure functions plus synthetic repo dicts.

  R1  fact-level reliability: one misread name is a FIELD defect, never a systemic one
  R2  canonical entity reconciliation (OCR variant vs different entity, fail closed)
  R3  source authority vs OCR quality (our survey record keeps its observations)
  R4  incident / authority record taxonomy (multilingual; application != FIR)
  R5  affected-item row roles (form labels never property groups)
  R6  [unclear] only for unreadable source content
  R7  approximate money equivalence
  R8  approximate time equivalence
  R9  structured location comparison
  R10 date / year contradiction
  R11 person / role reconciliation
  R12 procedural action claims attributed to us
  R13 final prose sanitation
  R14 multilingual PDF font run (every Indic block)
  R15 statement heading vs maker identity
  R16 pending status facts
  R17 shared-evidence path facts (GEF shadow-only contract unchanged)
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

# provider safety: any accidental model call fails loudly
from backend.llm import router as _router            # noqa: E402
for _n in ("_cloud_complete", "_openai_complete", "_claude_complete"):
    if hasattr(_router, _n):
        setattr(_router, _n, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("PROVIDER CALL IN OFFLINE TEST")))

from backend.rag import evidence_normalize as EN      # noqa: E402
from backend.rag import entity_reconcile as ER2       # noqa: E402
from backend.rag import incident_taxonomy as IT       # noqa: E402
from backend.rag import evidence_reconcile as ER      # noqa: E402
from backend.rag import affected_items as AI          # noqa: E402
from backend.rag import fire_ila_intelligence as FII  # noqa: E402
from backend.rag import statement_fidelity as SF      # noqa: E402
from backend.rag import fire_ila_statement as FIS     # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


# three unrelated synthetic identities
FIRE = dict(insured="M/s Qzalpha Polymers Pvt Ltd", misread="Qzalpna Polymers", place="Plot 17, Ambad MIDC, Nashik 422010")
ENG = dict(insured="M/s Vertex Turbines LLP", misread="Vertcx Turbines", place="SF 221, Kurichi Road, Coimbatore 641014")
MAR = dict(insured="M/s Kestrel Exports Pvt Ltd", misread="Kestrcl Exports", place="Shed 4, Kandla Port, Gandhidham 370210")


def repo_for(ident, jir_type="JIR", extra_docs=None):
    """A synthetic case repo: a digital policy, a handwritten (OCR) survey record whose
    insured name is misread in ONE word, and its observations."""
    jir_text = ("JOINT INSPECTION REPORT\nName of Insured | %s\nFull Address of Loss Location | %s, %s\n"
                "Place of Survey | %s\n\nObservations & Findings:\nDuring the inspection of the affected premises, "
                "it was observed that the stock was found in a burnt condition and the machines were found damaged."
                % (ident["misread"], ident["misread"], ident["place"], ident["place"].split(",")[-1].strip()))
    pol_text = "POLICY SCHEDULE\nInsured: %s\nRisk location: %s" % (ident["insured"], ident["place"])
    bundle = ("=== DOCUMENT: survey.pdf (type: %s) ===\n--- page 1 ---\n%s\n"
              "=== DOCUMENT: policy.pdf (type: POLICY) ===\n--- page 1 ---\n%s\n" % (jir_type, jir_text, pol_text))
    docs = {
        "survey.pdf": {"doc_type": jir_type, "fields": {
            "insured": ident["misread"], "location_of_loss": "%s, %s" % (ident["misread"], ident["place"]),
            "place_held_at": ident["place"].split(",")[-1].strip(),
            "key_values": {"Name of Insured": ident["misread"]}}},
        "policy.pdf": {"doc_type": "POLICY", "fields": {"insured": ident["insured"], "risk_location": ident["place"]}},
    }
    docs.update(extra_docs or {})
    return {"documents": docs, "_page_kinds": {"survey.pdf": {"1": "ocr"}, "policy.pdf": {"1": "digital"}},
            "_cache_bundle": bundle}


# ── R1 / R2 / R3 ────────────────────────────────────────────────────────────
for label, ident in (("fire", FIRE), ("engineering", ENG), ("marine", MAR)):
    repo = repo_for(ident)
    rec = ER.document_reliability(repo, {"insured": ident["insured"]})["survey.pdf"]
    ok(rec["reliable"] and rec["observations_reliable"] and rec["basis"] == "field",
       "R1 %s: one misread insured word is a FIELD defect (document stays reliable)" % label)
    ok(ident["misread"].split()[0].lower() in rec["uncertain_words"],
       "R1 %s: the misread word is marked uncertain" % label)
    mis = ER.entity_misreadings(repo, {"insured": ident["insured"]}).get("survey.pdf") or []
    ok(bool(mis) and mis[0]["canonical"] == ER2.core_tokens(ident["insured"])[0],
       "R2 %s: canonical entity resolved from the stronger sources" % label)
    txt, ch = ER2.canonicalize_text("A fire was reported at %s, %s." % (ident["misread"], ident["place"]),
                                    [(mis[0]["misread"], mis[0]["canonical"])], mis[0]["context"])
    ok(ER2.core_tokens(ident["insured"])[0] in txt.lower() and ident["misread"].split()[0] not in txt and ch,
       "R2 %s: the misread name prints as the canonical entity, the variant kept in the change record" % label)

# systemic: most readings uncorroborated -> still unreliable (names AND observations)
bad = repo_for(FIRE)
bad["documents"]["survey.pdf"]["fields"].update({"place_held_at": "Colony Zyxwv Qwerty", "statement_by": "Mr Plkjh Mnbvc"})
bad["documents"]["survey.pdf"]["fields"]["location_of_loss"] = "Zxcvb Lkjhg Poiuy"
r = ER.document_reliability(bad, {"insured": FIRE["insured"]})["survey.pdf"]
ok(not r["reliable"] and not r["observations_reliable"] and r["basis"] == "systemic",
   "R1 a systemically uncorroborated transcription stays unreliable for names and observations")
# document order does not change the verdict
rev = repo_for(ENG)
rev["documents"] = dict(reversed(list(rev["documents"].items())))
ok(ER.document_reliability(rev, {"insured": ENG["insured"]})["survey.pdf"]["basis"] == "field",
   "R1 document order changes nothing")
# R2 negatives: different entities never merged; strong disagreement fails closed
ok(ER2.same_entity("ABC Industries Pvt Ltd", "ABC Industries Pvt. Ltd."), "R2 legal-form / punctuation variants are one entity")
ok(ER2.variant_of("ABC lndustries Pvt Ltd", "ABC Industries Pvt Ltd") == ("lndustries", "industries"),
   "R2 l/I OCR confusion is a variant")
ok(not ER2.same_entity("ABC Industries", "ABC Industrial Services"), "R2 'ABC Industries' != 'ABC Industrial Services'")
ok(not ER2.same_entity("ABC Industries", "ABC Industrial"), "R2 a different ending is a different word")
ok(not ER2.same_entity("Kestrel Exports", "Kestrel Exporters"), "R2 an inserted morpheme is a different word")
ok(not ER2.same_entity("Unit 12 Traders", "Unit 13 Traders"), "R2 digits never vary")
amb = ER2.resolve([{"value": "Orion Cables Ltd", "kind": "policy_digital", "source": "p"},
                   {"value": "Orient Cables Ltd", "kind": "registration", "source": "g"}])
ok(amb["status"] in ("AMBIGUOUS",) and not amb["canonical"], "R2 two strong disagreeing sources fail closed (AMBIGUOUS)")
corro = ER2.resolve([{"value": "Nimbus Agro Pvt Ltd", "kind": "api", "source": "api"},
                     {"value": "NIMBUS AGRO PRIVATE LIMITED", "kind": "digital", "source": "gst"}])
ok(corro["status"] == "RESOLVED" and not corro["variants"], "R2 two-source corroboration resolves with no variant")
ok(ER2.canonicalize_text("Lotus Road near the Qzalpna temple", [("qzalpna", "qzalpha")], ["polymers"])[1] == [],
   "R2 a look-alike word away from the entity's other words is never touched")

# R3: our own survey record's agentless observation is ours; elsewhere never
q = "During the inspection of the affected premises, it was observed that the transformer was found in a burnt condition"
ok(FII._observation(q, author_ours=True) == "ours", "R3 our record: 'it was observed that ... burnt' is our observation")
ok(FII._observation(q, author_ours=False) == "", "R3 another party's record: the same sentence is never ours")
ok(FII._observation("As per the insured, the panels were found burnt", True) == "insured",
   "R3 attributed clause stays the insured's in our record")
ok(FII._observation("The cargo was found wet by the surveyor of the carrier", True) == "",
   "R3 a named other actor is never ours")
ok(FII._observation("The invoice was found damaged", True) == "", "R3 a document observed is no damage observation")
ok(FII._item_in("Building roof", "the building root was found burnt") and not FII._item_in("Building roof", "the stock"),
   "R3 item-in-observation matching tolerates one OCR letter, never a different item")
row = {"source_document": "survey.pdf", "item": "Compressor", "condition": "burnt"}
docs = {"survey.pdf": {"doc_type": "JIR", "fields": {}}}
ins = [{"document": "survey.pdf", "quote": "it was observed that the compressor was found burnt", "status": "SURVEY_RECORDED"}]
ok(FII.damage_status(row, docs, ins)["damage_status"] == "OBSERVED_AFFECTED", "R3 our record's observation -> OBSERVED_AFFECTED")
docs2 = {"survey.pdf": {"doc_type": "CLAIM_FORM", "fields": {}}}
ok(FII.damage_status(row, docs2, ins)["damage_status"] != "OBSERVED_AFFECTED",
   "R3 a claim form's row is never our observation (safety direction preserved)")

# ── R4 incident taxonomy ────────────────────────────────────────────────────
T = IT.classify_record
ok(T("To,\nThe Station House Officer,\nSadar Police Station\nSub: application regarding fire at our godown\n"
     "I, the applicant, request necessary action.")["kind"] == "APPLICATION_TO_POLICE", "R4 English application to police")
ok(T("सेवा में,\nथानाध्यक्ष महोदय,\nथाना कोतवाली\nविषय: आग के संबंध में प्रार्थना पत्र\nप्रार्थी")["kind"] == "APPLICATION_TO_POLICE",
   "R4 Hindi application (प्रार्थना पत्र) to police")
r = T("मैं ... बयान देता हूँ कि ... रूबरू\n\n(हस्ताक्षर)\nउप निरीक्षक\nथाना सदर")
ok(r["kind"] == "STATEMENT_BEFORE_POLICE" and not r["observation_by_authority"],
   "R4 Hindi statement recorded before police is the declarant's account, never a police observation")
r = T("આ મારી જાહેરાત છે ... રૂબરૂ\n\nએ.એસ.આઇ.\nકલોલ પોલીસ સ્ટેશન")
ok(r["kind"] == "STATEMENT_BEFORE_POLICE", "R4 Gujarati declaration before an ASI (unrelated station)")
ok(T("FIR No. 214/2026 registered u/s 285 BNS at PS Hadapsar\nSHO Hadapsar Police Station")["kind"] == "FIR",
   "R4 a registered FIR")
ok(T("We request you to register an FIR regarding the theft.\nTo, The SHO, Police Station Hadapsar\napplicant")["kind"]
   == "APPLICATION_TO_POLICE", "R4 a request to register an FIR stays an application")
ok(T("GD Entry No. 31 dated 02-03-2026\nPolice Station Salt Lake\nSI on duty")["kind"] == "GD", "R4 GD entry")
ok(T("NCR No. 77/2026\nPolice Station Andheri\nASI")["kind"] == "NCR", "R4 NCR")
ok(T("This is to certify that the fire tenders of Fire Station Vashi attended the call.\nStation Fire Officer")["kind"]
   == "FIRE_BRIGADE_REPORT", "R4 fire brigade certificate")
ok(T("The fire brigade was informed by a neighbour at 11 pm.")["kind"] == "FIRE_BRIGADE_INTIMATION", "R4 fire brigade intimation")
ok(T("Documents required: FIR copy, fire brigade report, newspaper cutting")["kind"] == "NONE",
   "R4 a list of documents to be collected is no record")
r = T("Sub: incident\n(stamp) Police Station Rampur\nASI\nentry made")
ok(r["kind"] in ("POLICE_OTHER_OFFICIAL_RECORD", "STATEMENT_BEFORE_POLICE", "GD", "DD") and r["authority"] == "police",
   "R4 police authority with no determinable subtype keeps police authority")
ok(T("आम्ही घडलेल्या नुकसानाची माहिती ग्राम पंचायत कार्यालयात नोंदवली आहे. आमच्या शेतात")["kind"] == "NONE",
   "R4 a first-person account that mentions the village office is no authority record")
ok(T("ग्रामपंचायत कार्यालय, रामपूर ता. सिन्नर\nदाखला\nसरपंच")["kind"] == "OTHER_AUTHORITY_RECORD",
   "R4 a local authority's own letterhead record is one (reviewed)")
r = T("પ્રતિશ્રી,\nઆ અરજી ...\nઅરજદાર")
ok(r["kind"] == "APPLICATION_TO_AUTHORITY" and r["review"], "R4 an application with an illegible addressee is reviewed, never an FIR")
ok(T("પ્રતિશ્રી,\nUnited Insurance Co\nવિષય : પોલિસી નંબર 123\nવિનંતી")["kind"] == "NONE",
   "R4 'પોલિસી' (policy) in a letter to the insurer is no police record")

# ── R5 / R6 affected-item roles and [unclear] ───────────────────────────────
for lab in ("Type of loss", "Observations & Findings", "Damage Details", "Nature of Loss", "Inspection Findings",
            "Equipment Details", "Remarks"):
    ok(AI.label_role(lab) == "FIELD_LABEL" and AI.group_heading(lab) == "", "R5 '%s' is form structure, never a group" % lab)
ok(AI.label_role("Total") == "TOTAL", "R5 'Total' is a total")
ok(AI.group_heading("Motor Set 40 kW Sr No 77002") and AI.label_role("S. No.") == "FIELD_LABEL",
   "R5 a property heading carrying a serial number stays a group; a bare 'S. No.' column is structure")
for lab in ("Godown stock — not physically verified", "Electrical items", "Plant & Machinery", "Cargo - cartons"):
    ok(AI.group_heading(lab) == lab, "R5 '%s' stays a property group" % lab)
src = [{"item": "Inverter 50 kW", "group": "Equipment Details", "condition": "burnt"},
       {"item": "Damage Details", "group": ""},
       {"item": "Cartons of garments", "group": "Godown stock", "condition": "wet"}]
rows = AI.rows_from_source(src)
ok([r["item"] for r in rows] == ["Inverter 50 kW", "Cartons of garments"] and rows[0]["category"] == "" and
   rows[1]["category"] == "Godown stock", "R5 table rows: label dropped as group, a bare label row out, property group kept")
ok([r["item"] for r in AI.rows_from_source([{"item": "Total books", "quantity": "40"}])] == ["Total books"],
   "R5 a separately sourced total row keeps its own handling (never silently dropped)")
ok("Equipment Details" not in AI.rows_to_text(rows), "R5 the text form prints no form label")
m = AI.mark_unclear([{"item": "Printer", "condition": "Extent unverified"},
                     {"item": "Cable", "condition": "Reported: Rnage xyz"},
                     {"item": "Panel", "condition": "Observed: burnt"}])
ok(AI.UNCLEAR not in m[0]["condition"], "R6 a status label alone is never [unclear]")
ok(AI.UNCLEAR in m[1]["condition"], "R6 an unreadable SOURCE reading after a label is still marked [unclear]")
ok(AI.UNCLEAR not in m[2]["condition"], "R6 a readable condition is never marked")

# ── R7 money ────────────────────────────────────────────────────────────────
ok(EN.money_relation("Rs. 12,00,000", "about 12 lakh") == EN.COMPATIBLE, "R7 Rs 12,00,000 ~ about 12 lakh: compatible approximation")
ok(EN.money_relation("₹12,00,000", "Rs. 1,200,000") == EN.EQUAL, "R7 Indian vs Western grouping: equal")
ok(EN.money_relation("INR 12.0 lakh", "₹12,00,000") == EN.EQUAL, "R7 INR 12.0 lakh == ₹12,00,000 (both exact)")
ok(EN.money_relation("about ₹12 lakh", "Rs. 12,18,450") == EN.COMPATIBLE, "R7 approximate vs exact within tolerance: compatible, not equal")
ok(EN.money_relation("Rs. 12,00,000", "Rs. 12,18,450") == EN.DIFFERENT, "R7 two exact different amounts differ")
ok(EN.money_relation("approx 3.5 crore", "Rs. 2,10,00,000") == EN.DIFFERENT, "R7 a materially different value is never collapsed")
ok(EN.money_relation("Rs. 8 to 10 lakh", "Rs. 9,40,000") == EN.COMPATIBLE, "R7 a range contains the figure")
ok(EN.money_relation("5 units", "Rs. 5") == EN.UNKNOWN, "R7 a count is never money")
_cd = [{"key": "claim_details", "rows": [{"label": "LOSS CLAIMED", "value": "Rs 75,000"}]}]
_c = lambda raw: [d["code"] for d in FII.report_sections(_cd, raw)[1]]
ok("CLAIM_AMOUNT_CONFIRMATION_REQUIRED" not in _c({"md_intimated_loss": "Rs 75,000", "_amount_discrepancies":
   "ITEM_LIST_NOT_RECONCILED: the list was taken from a.pdf; these quantities appear only in b.pdf - pump: 1"}),
   "R7 an item-list note (with ';' inside it) never disputes the claim amount")
ok("CLAIM_AMOUNT_CONFIRMATION_REQUIRED" in _c({"md_intimated_loss": "Rs 75,000", "_amount_discrepancies": "source disagreement"}),
   "R7 an amount discrepancy still disputes the claim amount")
from backend.rag.repo_fill import _amount_value  # noqa: E402
ok(_amount_value("approximately 12 lakh rupees") == 1200000 and _amount_value("Rs. 1.5 crore") == 15000000,
   "R7 lakh / crore amounts are rupees, never the bare figure")

# ── R8 time ─────────────────────────────────────────────────────────────────
ok(EN.time_relation("10 PM", "22:00") == EN.EQUAL, "R8 10 PM == 22:00")
ok(EN.time_relation("around 10:00 PM", "approximately 2200 hrs") == EN.COMPATIBLE, "R8 approximate readings compatible")
ok(EN.time_relation("around 10 at night", "10:00 PM") == EN.COMPATIBLE, "R8 '10 at night' ~ 10:00 PM")
ok(EN.time_relation("22:00", "02:00") == EN.DIFFERENT, "R8 22:00 vs 02:00 differ")
ok(EN.time_relation("10:00", "22:00") == EN.COMPATIBLE, "R8 an unknown meridiem is compatible, never equal")
ok(EN.time_relation("10:00 AM", "10:00 PM") == EN.DIFFERENT, "R8 AM vs PM differ")
ok(EN.time_relation("4:50 AM", "5:30 AM") == EN.DIFFERENT, "R8 no false precision: exact 4:50 vs 5:30 differ")
ok(EN.parse_time("21/10/2026") is None, "R8 a date fragment is no time")

# ── R9 location ─────────────────────────────────────────────────────────────
C = EN.compare_locations
ok(C("Plot 17, Ambad MIDC, Nashik 422010", "Plot No. 17, Ambad M.I.D.C., Nashik - 422010")["status"] == EN.MATCH,
   "R9 punctuation / abbreviation differences: MATCH")
ok(C("Plot 17, Ambad MIDC, Nashik 422010", "Plot 17, Ambad MIDC, Nashik 422011")["status"] == EN.MATERIAL,
   "R9 a different PIN is never MATCH")
ok(C("Survey 221, Kurichi Road, Coimbatore 641014", "Kurichi Road, Coimbatore",
     others=["SF 221 Kurichi Road Coimbatore 641021"])["status"] == EN.MATERIAL,
   "R9 a PIN another record of the same premises gives differently is a material difference")
ok(C("Shed 4, Kandla Port, Gandhidham 370210", "Kandla Port, Gandhidham")["status"] == EN.PARTIAL,
   "R9 a less specific reading: COMPATIBLE_PARTIAL")
ok(C("", "Kandla Port")["status"] == EN.INSUFFICIENT, "R9 a blank side: INSUFFICIENT_DATA")
ok(C("Unit 9, Lake View Complex, MG Road, Mysuru District, Karnataka - 570001",
     "Unit 9, Lake View Complex, MG Road, Karnataka")["status"] == EN.MATCH,
   "R9 the same premises number with district / PIN omitted is the same place (MATCH)")
ok(C("Plot 9, Sector 5, Noida 201301", "Plot 12, Sector 5, Noida 201301")["status"] == EN.MATERIAL, "R9 premises numbers differ")

# ── R10 date / year ─────────────────────────────────────────────────────────
yc = EN.year_conflicts([("app.pdf", 2, "दिनांक १४/०३/२०२५ को आग लगी")], "14 Mar 2026")
ok(len(yc) == 1 and yc[0]["written"] == "14/03/2025", "R10 a Devanagari-digit date with the wrong year is named (source kept)")
ok(EN.year_conflicts([("x", 1, "on 14-03-2026")], "2026-03-14") == [], "R10 the same date is no conflict")
ok(EN.year_conflicts([("x", 1, "invoice dated 02-01-2019")], "14-03-2026") == [], "R10 an unrelated older date is no conflict")
ok(EN.parse_date("20 Oct 2026") == (20, 10, 2026) and EN.parse_date("October 20, 2026") == (20, 10, 2026),
   "R10 month-name canonical dates are read")

# ── R11 person / role ───────────────────────────────────────────────────────
conf = EN.person_role_conflicts("Rohan Mehta", "Proprietor", [("gst.pdf", "Name of Proprietor: Suresh Mehta"),
                                                               ("letter.pdf", "The unit is owned by my father.")])
ok({c["kind"] for c in conf} == {"other_person_in_role", "owned_by_another"}, "R11 another person in the role + own words -> conflict")
ok(EN.person_role_conflicts("Rohan Mehta", "Proprietor", [("gst.pdf", "Name of Proprietor: Rohan Mehta")]) == [],
   "R11 corroborating role evidence -> no conflict")
ok(EN.person_role_conflicts("Anil Rao", "Security Guard", [("x", "owned by my father")]) == [],
   "R11 a non-ownership role is never checked by proximity")
conf = EN.person_role_conflicts("Dev Patil", "Director", [("jir.pdf", "Representative: Dev Patil / Manager")])
ok(conf and conf[0]["kind"] == "non_owner_relation", "R11 a non-owner relation beside the name -> conflict")
rec = {"speaker_name": "Rohan Mehta", "speaker_role": "Proprietor", "role_conflict": [{"document": "g"}],
       "translation_english": "I am the proprietor of Nimbus Agro."}
ok(SF.maker_description(rec, "M/s Nimbus Agro") == "Rohan Mehta", "R11 a contradicted role is not printed; the name stands")
rec.pop("role_conflict")
ok("Proprietor" in SF.maker_description(rec, "M/s Nimbus Agro"), "R11 an uncontradicted role still prints")

# ── R12 procedural claims ───────────────────────────────────────────────────
secs = [{"key": "preamble", "kind": "paras", "paras": ["During the survey, we took photographs evidencing the damage and "
                                                         "explained the list of required documents."]},
        {"key": "status", "kind": "paras", "paras": ["We have shared our List of preliminary required documents (LOR)."]}]
out, d = FII.procedural_claims(secs, {})
ok(out[0]["paras"] == ["During the survey, we took photographs evidencing the damage."] and len(d) == 1,
   "R12 an unevidenced 'explained the documents' clause is removed, the evidenced clause kept")
ok(out[1]["paras"] == secs[1]["paras"], "R12 approved static STATUS wording is never touched")
out, d = FII.procedural_claims(secs, {FII.OUR_ACTS_KEY: json.dumps({"explain": [{"document": "LOR"}]})})
ok(out[0]["paras"] == secs[0]["paras"] and not d, "R12 with our LOR on record the clause stands")
out, d = FII.procedural_claims([{"key": "observations", "kind": "bullets", "items": ["We collected copies of the invoices."]}], {})
ok(out[0]["items"] == [] and d, "R12 'we collected copies' with no record of ours is withheld")
out, d = FII.procedural_claims([{"key": "preamble", "kind": "paras", "paras": ["During the survey, we explained the list."]}],
                               {}, protected_sections=("preamble",))
ok(out[0]["paras"] == ["During the survey, we explained the list."], "R12 a surveyor-typed section is never touched")
out, d = FII.procedural_claims([{"key": "construction", "kind": "paras", "paras": [""]}], {})
ok(out[0]["paras"] == [""] and not d, "R12 a deliberately blank section keeps its one empty line")
acts = FII._listed_after("LIST OF DOCUMENTS COLLECTED:\n\nSigned By (Insured / Representative):\nName: X")
ok(not acts.get("collect"), "R12 an empty 'documents collected' heading lists nothing")
acts = FII._listed_after("List of documents required:\n1. Claim form\n2. Repair estimate\nSignature: Y")
ok(acts.get("request") == ["1. Claim form", "2. Repair estimate"], "R12 a filled documents list is evidence of our request")

# ── R13 sanitation ──────────────────────────────────────────────────────────
S = FII.sanitize_prose
ok(S("The unit is a partnership, as recorded in its deed attached as.") == "The unit is a partnership, as recorded in its deed.",
   "R13 a dangling 'attached as.' is removed")
ok(S("The shed is single-storey.. A shed is recorded. A shed is recorded.") == "The shed is single-storey. A shed is recorded.",
   "R13 double period and an exact repeated sentence")
ok(S("Damage to panels () was recorded and.") == "Damage to panels was recorded.", "R13 empty parentheses and an orphan conjunction")
ok(S("“\"Shree Ganesh\" Estate, Pune”") == "“‘Shree Ganesh’ Estate, Pune”", "R13 a source quote inside our quotes becomes single quotes")
ok(S("Total of Rs. 4,50,000 ... was claimed.") == "Total of Rs. 4,50,000 ... was claimed.", "R13 an ellipsis and figures are untouched")
sec = FII.sanitize_sections([{"key": "eyewitness", "kind": "statement", "paras": ["I saw it.. really"]},
                             {"key": "about", "kind": "paras", "paras": ["Text attached as."]}])
ok(sec[0]["paras"] == ["I saw it.. really"] and sec[1]["paras"] == ["Text."], "R13 testimony is never sanitised")

# ── R14 PDF Indic run ───────────────────────────────────────────────────────
src = (ROOT / "backend" / "api" / "report.py").read_text(encoding="utf-8")
m = re.search(r'_DEV_RUN_RE = re\.compile\(r"([^"]+)"\)', src)
rx = re.compile(m.group(1)) if m else None
ok(rx is not None and all(rx.search(s) for s in ("વાસુદેવ", "রহিম", "ਸਿੰਘ", "முருகன்", "రాము", "ಕುಮಾರ್", "മോഹൻ", "ଓଡ଼ିଆ", "राम")),
   "R14 the PDF font run covers every Indic block (Gujarati, Bengali, Gurmukhi, Tamil, Telugu, Kannada, Malayalam, Odia, Devanagari)")
ok(rx is not None and not rx.search("Plain English 123"), "R14 Latin text is never wrapped")
try:
    import tempfile
    import fitz
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    from backend.api import report as _R
    if _R._register_dev_font():
        _tmp = tempfile.mkdtemp()
        _pdf = _tmp + "/indic.pdf"
        _txt = "Maker: રમેશ પટેલ / রহিম / ਸਿੰਘ"
        SimpleDocTemplate(_pdf).build([Paragraph(_R._dev_font_wrap(_txt), getSampleStyleSheet()["Normal"])])
        _doc = fitz.open(_pdf)
        _out = _doc[0].get_text()
        _fonts = " ".join(f[3] for f in _doc[0].get_fonts())
        ok(all(ch in _out for ch in ("ર", "র", "ਸ")) and any(x in _fonts for x in ("Nirmala", "AKGDev", "Mangal", "Noto")),
           "R14 a rendered PDF carries Gujarati / Bengali / Gurmukhi glyphs through the Unicode font (no empty boxes)")
    else:
        print("  skip R14 PDF render: no Unicode Indic font on this host (rendering flagged, never stripped)")
except Exception as _e:   # pragma: no cover - environment
    ok(False, "R14 PDF render probe failed: %s" % _e)

# ── R15 statement heading vs maker ──────────────────────────────────────────
view = {"record": {"source_language": "Gujarati", "speaker_name": "રમેશ પટેલ", "translation_english": "We lost stock.",
                   "segments": [{"page": 1, "kind": "body", "original": "અમારો સ્ટોક બળી ગયો", "english": "We lost stock."}]},
        "verification": "PENDING_REVIEW", "text": "We lost stock."}
c = FIS.compose(view)
ok(not re.search(r"[ऀ-෿]", c["intro"][0]), "R15 a source-script maker name never heads the block")
view["record"]["segments"][0]["original"] = "આ મારી જાહેરાત ... રૂબરૂ\nએ.એસ.આઇ.\nવડોદરા પોલીસ સ્ટેશન"
view["record"]["speaker_name"] = "Ramesh Patel"
c = FIS.compose(view)
ok(c["title"] == "Declaration recorded before Police" and c["intro"] == ["Declaration of Ramesh Patel recorded before Police."],
   "R15 a declaration before police keeps that identity with the maker the record names")
view["record"]["segments"][0]["original"] = "To,\nThe SHO, Police Station Rampur\nSub: application\napplicant"
view["record"]["speaker_name"] = ""
c = FIS.compose(view)
ok(c["title"] == "Application to Police" and c["intro"] == ["Application to Police."],
   "R15 an unidentified maker is not promoted into the heading")

# ── R16 status facts ────────────────────────────────────────────────────────
st = IT.status_facts([("jir.pdf", 3, "The forensic team collected samples from the site. The FSL report is awaited."),
                      ("mail.pdf", 1, "OEM inspection pending for the inverter."),
                      ("x.pdf", 1, "The fire brigade report is awaited.")])
ok({s["kind"] for s in st} >= {"SAMPLE_COLLECTED", "FORENSIC_REPORT_AWAITED", "FIRE_BRIGADE_REPORT_AWAITED"},
   "R16 sample collected / laboratory / fire brigade report awaited are status facts")
ok(all(s.get("document") and s.get("excerpt") for s in st), "R16 every status fact keeps its own source location")
ok(IT.status_facts([("a", 1, "Samples of wallpaper designs were shown to the customer.")]) == [],
   "R16 an unrelated 'samples' sentence is no status fact")
from backend.rag import narrative_guard as NG  # noqa: E402
ev = NG.Evidence([("jir.pdf", 1, "Insured Qzalpna Polymers")], fire_ila=True, uncertain_words=["qzalpna"])
ok(ev.name_supported("Forensic Science Laboratory") and not ev.name_supported("Qzalpna Polymers"),
   "R16 a generic institution type is no proper name; a misread word supports no name")

# ── R17 shared evidence path (GEF contract) ─────────────────────────────────
from backend.rag import evidence_shadow  # noqa: E402
import os  # noqa: E402
os.environ.pop("GEF_SHADOW_ENABLED", None)
ok(not evidence_shadow.enabled(), "R17 GEF stays shadow-only by default (never read by the report path)")
fii_src = (ROOT / "backend" / "rag" / "fire_ila_intelligence.py").read_text(encoding="utf-8")
ok("evidence_shadow" not in fii_src and "evidence_foundation" not in fii_src,
   "R17 no second Fire-specific evidence store: the corrections use the shared normalisers")
for mod in ("evidence_normalize", "entity_reconcile", "incident_taxonomy"):
    s = (ROOT / "backend" / "rag" / (mod + ".py")).read_text(encoding="utf-8")
    ok("router" not in s and "requests" not in s and "httpx" not in s and "open(" not in s,
       "R17 %s is pure (no provider, network or file access)" % mod)

# no claim literal of the real regression case anywhere in the new modules / this suite
_lits = [bytes.fromhex(h).decode() for h in ("4d616468757269", "4d61646877", "4768756d61", "426f70616c", "5661737564657620",
                                             "3035303839")]
for f in ("backend/rag/evidence_normalize.py", "backend/rag/entity_reconcile.py", "backend/rag/incident_taxonomy.py",
          "tools/test_fire1_real_document_generalization.py"):
    s = (ROOT / f).read_text(encoding="utf-8")
    ok(not any(x in s for x in _lits), "no real-case literal in %s" % f)

print("\nfire1 real-document generalization: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
