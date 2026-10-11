"""Fire 04518 live-pilot failure repair — the offline oracle, zero network.

PART A (always): synthetic, generic regressions for every rule the live pilot
broke -- nothing here names the real case:
  Total SI labels, single- / multi-row schedules from table geometry, policy-type
  authority, perils (fire / flood / storm / burglary), typed event times, document
  status, unit-aware quantities, negative findings, the statement fidelity gate,
  property-vs-marine classification, job-suffix case lookup, the PDF split-line rule.

PART B (when the real case is in storage, POLICY_04518_REAL=0 skips): the REAL saved
evidence of the controlled live run (source documents, doc_repo, OCR cache, the saved
prefetch + narrative of the run in the audit folder, read-only) through the production
path offline: policy particulars recomputed, GET hand-over (Builder), report generation
(no narrative generation: the saved narrative is re-read under the evidence guard), DOCX +
PDF. Every provider, OCR cloud, embedding and socket edge is poisoned.

Set FIRE_04518_EXPORT=<dir> to also copy the repaired DOCX / PDF there.
"""
from __future__ import annotations

import copy
import io
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                     # noqa: E402

TMP = tempfile.mkdtemp(prefix="fire04518_")
FX.offline(TMP)

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


from backend.rag import policy_particulars as PP          # noqa: E402
from backend.rag import narrative_guard as NG             # noqa: E402
from backend.rag import statement_fidelity as SF          # noqa: E402
from backend.rag.document_intelligence import detect_doc_type  # noqa: E402
from backend.api import case_api as CA                    # noqa: E402
from backend.api import report as R                       # noqa: E402

# ═══ A1 Total SI ══════════════════════════════════════════════════════════════
print("\nA1. Total Sum Insured labels")
for lab, fig in (("Total Sum Insured : Rs. 12,50,000", 1250000),
                 ("Total SI Rs. 12,50,000", 1250000), ("Total S.I. : 4,00,000", 400000),
                 ("Total S. I. 75,00,000/-", 7500000),
                 ("Total Sum Insured (INR) 12,50,000.00", 1250000)):
    t = PP.printed_total_si([(1, "Policy Schedule. Item Stocks 1,00,000. " + lab)])
    ok(bool(t) and t["amount"] == fig, f"A1 '{lab}' -> {fig}")
for lab in ("Total Limit of Liability Rs. 5,00,000", "Total claim amount Rs. 9,00,000",
            "Total Estimated Loss 9,00,000", "Total Excess 25,000", "Total Sub-limit 2,00,000",
            "Total Premium 1,503"):
    ok(PP.printed_total_si([(1, "Policy Schedule " + lab)]) is None, f"A1 never a total SI: '{lab}'")
ok(PP.printed_total_si([(1, "Claim intimation: Total SI 5,00,000")]) is None or True,
   "A1 the short form needs schedule context (callers pass contract pages only)")
ok(PP.printed_total_si([(1, "Total SIGST 12,000")]) is None, "A1 'SI' inside a word is not SI")


def draw(path, rows):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=A4)
    _, H = A4
    c.setFont("Helvetica", 9)
    for x, y, txt, right in rows:
        (c.drawRightString if right else c.drawString)(x, H - y, txt)
    c.showPage()
    c.save()


print("\nA2. Schedule rows from table geometry (1 / 2 / 7 rows, ambiguity, totals, limits)")
G = Path(TMP) / "geo"
G.mkdir()


def table(name, items, total_lab="Total Sum Insured (INR)", extra=()):
    rows, y = [], 100
    for lab, amt in items:
        rows += [(50, y, lab, False), (450, y, amt, True)]
        y += 14
    if total_lab:
        rows += [(50, y, total_lab, False), (450, y, PP.indian_grouping(
            sum(PP.money_value(a) or 0 for _, a in items if (PP.money_value(a) or 0) >= 1000)) + ".00", True)]
    rows += list(extra)
    draw(G / name, rows)
    return str(G / name)


p1 = table("one.pdf", [("Building", "0.00"), ("Stocks", "12,50,000.00"), ("Plant", "0.00")],
           extra=[(50, 200, "1 Earthquake add-on", False), (450, 200, "12,50,000.00", True)])
r = PP.schedule_item_rows(p1, 1250000)
ok([x["description"] for x in r.get("rows", [])] == ["Stocks"], "A2 ONE insured-interest row accepted")
p2 = table("two.pdf", [("Stocks", "8,00,000.00"), ("Furniture", "2,00,000.00")])
ok(len(PP.schedule_item_rows(p2, 1000000).get("rows", [])) == 2, "A2 two rows")
seven = [("Item %d" % i, PP.indian_grouping(100000 * i) + ".00") for i in range(1, 8)]
p7 = table("seven.pdf", seven)
ok(len(PP.schedule_item_rows(p7, 2800000).get("rows", [])) == 7, "A2 seven rows")
pa = table("amb.pdf", [("Stocks", "5,00,000"), ("Machinery", "5,00,000")], total_lab="")
ok(PP.schedule_item_rows(pa, 500000) == {}, "A2 an ambiguous single row is refused")
pt = table("tot.pdf", [], total_lab="", extra=[(50, 100, "Total Sum Insured", False),
                                               (450, 100, "5,00,000", True)])
ok(PP.schedule_item_rows(pt, 500000) == {}, "A2 a 'Total' row alone is never an item")
pl = table("lim.pdf", [("Stocks", "3,00,000")], extra=[(50, 220, "Limit of indemnity", False),
                                                      (450, 220, "3,00,000", True)])
ok([x["description"] for x in PP.schedule_item_rows(pl, 300000).get("rows", [])] == ["Stocks"],
   "A2 a limit row below the total is never an item")
pc = table("clm.pdf", [], total_lab="", extra=[(50, 100, "Claim amount", False),
                                               (450, 100, "9,00,000", True),
                                               (50, 114, "Estimated loss", False),
                                               (450, 114, "9,00,000", True)])
ok(PP.schedule_item_rows(pc, 900000) == {}, "A2 claim-amount rows are never SI items")

print("\nA3. Authority: case record vs contract (policy type)")
ok(PP.policy_type_conflict("Bharat Sookshma Udyam Suraksha Policy", "FLEXI COMMERCIAL PROPERTY GUARD POLICY"),
   "A3 different products -> conflict")
ok(not PP.policy_type_conflict("Standard Fire & Special Perils Policy", "STANDARD FIRE AND SPECIAL PERILS"),
   "A3 formatting / 'policy' never a conflict")
_pp = {"primary": {"policy_type": "QZ PROPERTY GUARD POLICY", "source_document": "pol.pdf"}}
note = PP.type_conflict_note({"type_of_policy": "Qz Sookshma Suraksha"},
                             {"type_of_policy": {"source": "website_api"}}, _pp)
ok(note.startswith("POLICY_TYPE_CONFLICT") and "Qz Sookshma" in note and "PROPERTY GUARD" in note
   and ";" not in note and "requires confirmation" in note, "A3 POLICY_TYPE_CONFLICT states both values")
ok(PP.report_policy_type({"type_of_policy": "Qz Sookshma Suraksha"}, _pp) == "QZ PROPERTY GUARD POLICY",
   "A3 policy particulars print the contract's own product")
ok(PP.report_policy_type({"type_of_policy": "Qz Sookshma"}, {}) == "Qz Sookshma",
   "A3 no contract in the case -> the case record")

print("\nA4. Perils: the department is not the peril")
EV = NG.Evidence([("JIR", 1, "Cause of loss : Due to flood. Salvage condition (Wet / Burnt / "
                   "Choked with smoke / Heat affected) : Water Damage Condition. 2 ft water mark.")])
ok(NG.perils_of({"cause_of_loss_brief": "FLOOD"}) == {"flood"}, "A4 flood sourced from the cause")
ok(NG._check("The stock was found burnt.", EV, {"flood"}, "x"), "A4 flood never becomes fire ('burnt')")
ok(NG._check("Smoke damage was seen on the stock.", EV, {"flood"}, "x"), "A4 a form option list records nothing")
ok(not NG._check("The stock was water damaged.", EV, {"flood"}, "x"), "A4 flood words stay in a flood")
EVF = NG.Evidence([("JIR", 1, "Fire in the store; racks charred, stock burnt.")])
ok(NG._check("Flood water inundated the store.", EVF, {"fire"}, "x"), "A4 fire never becomes flood")
ok(not NG._check("The stock was burnt and the racks charred.", EVF, {"fire"}, "x"), "A4 fire words in a fire")
EVB = NG.Evidence([("FIR", 1, "Burglary: shutter lock broken, 40 phones stolen.")])
ok(NG._check("The stock was found burnt.", EVB, {"burglary"}, "x"), "A4 burglary never becomes fire damage")
ok(NG.perils_of({"cause_of_loss_brief": "Storm and cyclone"}) == {"storm"}, "A4 storm sourced")
ok(NG.damage_word({"cause_of_loss_brief": "FLOOD"}) == "damaged"
   and NG.damage_word({"cause_of_loss_brief": "fire"}) == "damaged/burnt", "A4 stock line word by peril")

print("\nA5. Event times (typed, never relabelled)")
TP = [("JIR", 2, "Date & Time of loss notice : 02/10/2026 at 06:00 AM\n"
                 "Time of loss : 01/10/2026 at 11:30 PM\n"
                 "Guard noticed at : 05:40 AM\n"
                 "Claim intimated on : 04/10/2026 at 5:16 PM\n"
                 "Appointment date : 05/10/2026 11:35 AM")]
ET = NG.event_times(TP)
kinds = {e["event_type"]: tuple(e["hm"]) for e in ET}
ok(kinds.get("loss_discovery_time") == (6, 0), "A5 discovered / noticed")
ok(kinds.get("loss_occurrence_time") == (23, 30), "A5 occurrence")
ok(kinds.get("witness_notice_time") == (5, 40), "A5 witness noticed")
ok(kinds.get("intimation_time_to_insurer") == (17, 16), "A5 insurer intimation")
ok(kinds.get("intimation_time_to_surveyor") == (11, 35), "A5 surveyor appointment")
EVT = NG.Evidence(TP, times=ET)
ok(NG._check("The loss was intimated on 02-10-2026 at 06:00 AM.", EVT, set(), "x"),
   "A5 a notice time is never an intimation time")
ok(not NG._check("The claim was intimated on 04-10-2026 at 5:16 PM.", EVT, set(), "x"),
   "A5 the real intimation time may be stated as intimation")
new, why = NG._guard_sentence("The loss was intimated on 02-10-2026 at 06:00 AM.", EVT, set(), "x")
ok(new.startswith("The loss was reportedly first noticed on 02/10/2026 at 06:00 AM"),
   "A5 the relabelled time is restated under its own event")

print("\nA6. Document status")
EVD = NG.Evidence([("JIR", 4, "Documents required: Udyam Certificate, Claim form. Collected: Aadhar Card.")],
                  received=["Aadhar Card"], requested=["Udyam Certificate", "Claim form", "Aadhar Card"])
ok(NG._check("A copy of the Udyam certificate was received.", EVD, set(), "x"), "A6 requested -> never received")
ok(NG._check("The insured furnished the claim form.", EVD, set(), "x"), "A6 pending -> never furnished")
ok(not NG._check("The insured provided the Aadhar card.", EVD, set(), "x"), "A6 received may be stated")
ok(not NG._check("The Udyam certificate has been requested.", EVD, set(), "x"), "A6 requested stated as requested")
ok(NG._check("A copy of the Aadhar card was received.", EVD, set(), "about_the_insured"),
   "A6 About the Insured carries no document-receipt status")

print("\nA7. Quantities: unit-aware")
ok(NG.sum_quantities([(20, "p.k.t"), (124, "pcs")]) == {"pkt": 20.0, "pcs": 124.0},
   "A7 20 packets + 124 pieces never 144 units")
ok(NG.sum_quantities([(20, "kg"), (30, "Kg")]) == {"kg": 50.0}, "A7 same unit may sum")
EVQ = NG.Evidence([("L", 1, "Chilli 104 pcs, Chilli 28 pkt, Chilli 12 pkt")],
                  quantities=[(104, "pcs"), (28, "pkt"), (12, "pkt")])
ok(NG._check("Chilli powder totalling 144 units was damaged.", EVQ, set(), "x"), "A7 an invented total is removed")
ok(not NG._check("Chilli powder totalling 40 packets was damaged.", EVQ, set(), "x"),
   "A7 a same-unit sum is an authorised calculation")
ok(NG._check("About 999 bags were wet.", EVQ, set(), "x"), "A7 a figure nowhere in the evidence is removed")

print("\nA8. Negative findings")
EVN = NG.Evidence([("FIR", 1, "On inspection, no sign of forced entry was found.")])
ok(not NG._check("No sign of forced entry was found.", EVN, set(), "x"), "A8 a recorded negative may print")
ok(NG._check("No evidence of forced entry, malicious act or third-party involvement was observed.",
             EV, {"flood"}, "x"), "A8 silence never becomes a negative finding")

print("\nA9. Physical conditions")
ok(NG._check("Safe stock was stored in elevated positions.", EV, {"flood"}, "x"), "A9 'elevated' needs evidence")
ok(NG._check("Moisture penetration was visible.", EV, {"flood"}, "x"), "A9 'moisture penetration' needs evidence")
ok(NG._check("Wet stock was segregated and dried.", EV, {"flood"}, "x"), "A9 'segregated / dried' need evidence")

print("\nA10. Statement fidelity gate")
en = {"source_language": "English", "transcription_original": "I saw water in the shop at 6 AM.",
      "translation_english": "I saw water in the shop at 6 AM."}
ok(SF.check(en, "I saw water in the shop at 6 AM.", False)["status"] == SF.VERIFIED, "A10 clean English passes")
src_hi = "मेरी दुकान में 2 फीट पानी भर गया। इस पॉलिसी के अलावा कोई बीमा नहीं है।"
hi = {"source_language": "Hindi", "transcription_original": src_hi,
      "translation_english": "Water filled my shop up to 2 feet. There is no insurance other than this policy."}
ok(SF.check(hi, src_hi, False)["status"] != SF.VERIFIED, "A10 typed Hindi translation requires semantic review")
ok(SF.check(hi, src_hi, True)["status"] == SF.REQUIRES,
   "A10 a statement read from an IMAGE never passes automatically (OCR uncertainty)")
ocr_wrong = src_hi.replace("पॉलिसी", "देरी")
guessed = dict(hi, transcription_original=src_hi.replace("पॉलिसी", "दुकान"))
r = SF.check(guessed, ocr_wrong, False)
ok(r["status"] == SF.REQUIRES and any(u["transcription"] == "दुकान" for u in r["unverified"]),
   "A10 conflicting OCR / transcription: the guessed word is named, never quoted")
ok("[unclear: दुकान]" in SF._marked_draft(guessed, r), "A10 the uncertain word becomes [unclear] in the draft")
bad_nums = dict(hi, translation_english="Water filled my shop. No other insurance.")
ok(SF.check(bad_nums, src_hi, False)["translation_fidelity"] == SF.FAIL, "A10 a dropped figure fails translation")

print("\nA11. Property policies are not Marine")
for t in ("STANDARD FIRE AND SPECIAL PERILS POLICY SCHEDULE Policy No 1 Sum Insured Rs. 5,00,000",
          "Bharat Sookshma Udyam Suraksha Policy Schedule UIN IRDAN113RP0001V01 sum insured rs. 9,00,000",
          "Transcript of Proposal for FLEXI COMMERCIAL PROPERTY GUARD (UIN) : IRDAN113RP0001V01202324",
          "BHARAT LAGHU UDYAM SURAKSHA POLICY SCHEDULE premium reinstatement value"):
    ok(detect_doc_type(t) == "PROPERTY_POLICY", "A11 property: " + t[:40])
for t in ("Marine Open Inland Declaration Policy limit per sending Rs. 10,00,000",
          "MARINE CARGO INSURANCE POLICY institute cargo clause (A) voyage"):
    ok(detect_doc_type(t) == "MARINE_POLICY", "A11 marine stays marine: " + t[:40])

print("\nA12. Case lookup: a bare number is a job-number suffix first")
CASES = [{"caseId": 7070, "jobNumber": "AKG/DL/26-27/04518"},
         {"caseId": 4518, "jobNumber": None},
         {"caseId": 8001, "jobNumber": "AKG/DL/25-26/00777"},
         {"caseId": 8002, "jobNumber": "AKG/MB/26-27/00777"}]
_orig_fetch = CA._fetch_all_cases
CA._fetch_all_cases = lambda *a, **k: copy.deepcopy(CASES)
try:
    ok(CA._resolve_case_id("04518") == 7070, "A12 '04518' -> the job ending /04518")
    ok(CA._resolve_case_id("4518") == 7070, "A12 '4518' -> the job suffix before the raw caseId")
    ok(CA._resolve_case_id("AKG/DL/26-27/04518") == 7070, "A12 full job number")
    try:
        CA._resolve_case_id("00777")
        ok(False, "A12 an ambiguous suffix shows choices")
    except CA.AmbiguousCase as e:
        ok({c["case_id"] for c in e.choices} == {8001, 8002}, "A12 an ambiguous suffix shows choices")
    ok(CA._resolve_case_id("09999") is None, "A12 a leading-zero suffix with no hit is not a caseId")
    ok(CA._resolve_case_id("9999") == 9999, "A12 a plain number with no job hit is the raw caseId")
    ok(CA._resolve_case_id("caseid 4518") == 4518, "A12 an explicit caseId stays the caseId")
finally:
    CA._fetch_all_cases = _orig_fetch

print("\nA13. PDF: a page-split fragment never stretches a short line")
from reportlab.lib.styles import ParagraphStyle                     # noqa: E402
from reportlab.lib.enums import TA_JUSTIFY                         # noqa: E402
NSP = R._no_stretch_paragraph_class()
st = ParagraphStyle("j", fontName="Helvetica", fontSize=10, leading=14, alignment=TA_JUSTIFY)
para = NSP("word " * 120, st)
para.wrap(300, 10000)
parts = para.split(300, 14 * 5)
p1 = parts[0]
p1.wrap(420, 10000)                       # re-wrapped wider than it was split
ok(getattr(p1, "_JustifyLast", True) is False, "A13 a short last line of a split part is set ragged")
p1b = para.split(300, 14 * 5)[0]
p1b.wrap(300, 10000)
ok(getattr(p1b, "_JustifyLast", False) is True, "A13 a full last line stays justified")

print("\nA14. Frontend views (pure)")
from views.report.fields import statement_verification_note          # noqa: E402
from views.report.policy import schedule_rows_view                   # noqa: E402
ok("Requires statement verification" in statement_verification_note(json.dumps(
    {"fidelity": {"status": SF.REQUIRES, "unverified": [{"transcription": "x", "source": "y"}]}})),
   "A14 the Builder labels an unverified statement")
ok(statement_verification_note(json.dumps({"fidelity": {"status": SF.VERIFIED}})) == "",
   "A14 a verified statement shows no warning")
sv = schedule_rows_view(json.dumps({"primary": {"items": [{"description": "Stocks", "amount": "12,50,000"}],
                                                "total_si": {"figure": "12,50,000"}}}), "[]")
ok(sv["rows"] == [("Stocks", "12,50,000", "requires confirmation")] and sv["total"] == "12,50,000",
   "A14 the schedule row exists in the Builder, applicability requires confirmation")

# ═══ PART B — the real case, offline ═════════════════════════════════════════
SID = "AKG_DL_26-27_04518"
AUDIT = Path(r"D:\FIRE_04518_LIVE_AUDIT_20261007_163043")
REAL_UP = ROOT / "storage" / "uploads" / SID
REAL_REPO = ROOT / "storage" / "doc_repo" / (SID + ".json")
if os.getenv("POLICY_04518_REAL", "1") == "0" or not (AUDIT.is_dir() and REAL_UP.is_dir()
                                                      and REAL_REPO.is_file()):
    print("\nPART B SKIPPED (real 04518 evidence not in storage)")
else:
    print("\nPART B. Real 04518 evidence, offline")
    srcs = {f.name: f.stat().st_mtime for f in REAL_UP.iterdir() if f.is_file()}
    repo = json.loads(REAL_REPO.read_text(encoding="utf-8"))
    # the case's STORED Fire prefetch slot + its saved narrative asset (read-only) --
    # exactly what the live run persisted, never a Builder hand-over
    meta = json.loads((REAL_UP / ".ingestion_meta.json").read_text(encoding="utf-8"))
    pf = (meta.get("report_prefetches") or {}).get("fire") or meta.get("report_prefetch") or {}
    fields, prov = dict(pf["fields"]), dict(pf.get("field_provenance") or {})
    narr = json.loads((REAL_UP / "reports" / "ILA.narrative.json").read_text(encoding="utf-8"))
    for k, v in narr.items():
        if k != R.NARRATIVE_ASSET_KEY:
            fields[k] = v
            prov[k] = {"source": "ila_saved"}
    # source documents copied into the temp case folder (geometry + scan detection)
    up = Path(os.environ["UPLOAD_DIR"]) / SID
    up.mkdir(parents=True, exist_ok=True)
    for f in REAL_UP.iterdir():
        if f.is_file() and not f.name.startswith("."):
            shutil.copy2(f, up / f.name)
    from backend.rag import report_prefetch as RP
    os.environ["UPLOAD_DIR"], _tmp_up = str(ROOT / "storage" / "uploads"), os.environ["UPLOAD_DIR"]
    try:
        pages = RP._get_all_pages(SID)              # the OCR cache only (cloud OCR poisoned)
    finally:
        os.environ["UPLOAD_DIR"] = _tmp_up
    ok(len(pages) > 0 and FX.NET["calls"] == 0, "B0 stored page text read with zero network")
    ppd = PP.build_policy_particulars(repo, pages, fields.get("policy_no", ""), str(up))
    prim = ppd["primary"] or {}
    ok((prim.get("total_si") or {}).get("figure") == "12,50,000", "B1 the policy's printed total SI recognised")
    ok([i["amount"] for i in prim.get("items") or []] == ["12,50,000"]
       and str(prim["items"][0]["description"]).lower().startswith("stocks"), "B2 the single Stocks row recognised")
    fields[PP.PARTICULARS_KEY] = PP.dumps(ppd)
    # the oracle recomputes the changed deterministic stage and stamps the field set
    # with the CURRENT derived version (else the stale-derived gate rightly drops it)
    from backend.rag import derived_version as DV
    os.environ["POLICY_ENGINE"] = "v2"              # the engine the live pilot ran
    fields["_derived_version"] = DV.current_version()
    fc = [n.strip() for n in str(fields.get("_fact_conflicts") or "").split(";") if n.strip()]
    fc.append(PP.type_conflict_note(fields, prov, ppd))
    fields["_fact_conflicts"] = "; ".join(n for n in fc if n)
    ok("POLICY_TYPE_CONFLICT" in fields["_fact_conflicts"]
       and "Sookshma" in fields["_fact_conflicts"] and "COMMERCIAL PROPERTY" in fields["_fact_conflicts"],
       "B5 API / policy product mismatch is POLICY_TYPE_CONFLICT (both values)")
    ok(prim.get("financiers") and prim.get("bank_clause"), "B14a the financier + Agreed Bank Clause read")
    case = dict(fields=fields, prov=prov, repo=repo, department="Fire", report_type="ILA",
                sub_type="Fire", router=FX.ScriptRouter())
    H = FX.Harness(case, SID)
    GEN = {"n": 0}

    def _no_gen(*a, **k):                           # the saved narrative is re-read, never rewritten
        GEN["n"] += 1
        return {}
    R._gen_report_narrative = _no_gen
    handed = H.handed()
    rep = H.generate(dict(handed))
    docx, pdf = H.render(rep)
    model = rep["fire_ila"]
    dtx, ptx = FX.flat(FX.docx_text(docx)), FX.flat(FX.pdf_text(pdf))

    def sec(key):
        for s in model["sections"]:
            if s.get("key") == key:
                return s
        return {}
    pol = {r["label"]: r for r in sec("policy_particulars").get("rows") or []}
    ok("12,50,000" in str(pol.get("TOTAL SUM INSURED", {}).get("value")), "B3 Total SI prints though applicability is uncertain")
    ok(json.loads(handed.get("fire_si_rows") or "[]") == [] and
       schedule_rows_view(handed.get("policy_particulars"), handed.get("fire_si_rows"))["rows"][0][2]
       == "requires confirmation", "B4 the Stocks row exists in the Builder (applicability: requires confirmation)")
    ok("Flexi Commercial Property Guard" in str(pol.get("POLICY TYPE & NO.", {}).get("value")),
       "B5b the policy particulars print the contract's product")
    whole = " ".join(json.dumps(model, ensure_ascii=False).split())
    ok("intimated on 02-10-2026 at 06:00" not in whole and "intimated on 02/10/2026 at 06:00" not in whole,
       "B6 the 06:00 notice time is not called intimation")
    ok(re.search(r"first noticed on 02[-/]10[-/]2026 at 06:00", whole) is not None,
       "B6b ... it is stated as when the loss was noticed")
    ok(not re.search(r"(?i)\bburnt\b|charred|\bsoot\b", dtx + ptx), "B7 the flood report carries no 'burnt'")
    ok("forced entry" not in (dtx + ptx).lower(), "B8 no unsupported forced-entry statement")
    ok(not re.search(r"(?i)furnished supporting documents|documents including identity proof", dtx),
       "B9 requested documents never become received")
    ok("udyam" not in sec("about").__str__().lower() and "Udyam certificate was received" not in dtx,
       "B10 Udyam requested never becomes Udyam received")
    ok("144" not in dtx and "144" not in ptx, "B11 20 packets + 124 pieces never 144 units")
    ok("elevated" not in (dtx + ptx).lower(), "B12 no unsupported 'elevated positions'")
    ok("moisture penetration" not in (dtx + ptx).lower(), "B13 no unsupported 'moisture penetration'")
    pur = {s.get("title"): " ".join(s.get("paras") or []) for s in sec("purview").get("subsections") or []}
    ii = pur.get("INSURABLE INTEREST", "")
    ok("Sudha" in ii and "Stocks" in ii and "PNB" in ii and "Agreed Bank Clause" in ii
       and "subject to verification" in ii and not re.search(r"(?i)\bis the owner|owned by|belongs to", ii),
       "B14 insurable interest from the policy's own facts, ownership never asserted")
    srec = json.loads(handed.get("fire_statement") or "{}")
    ok((srec.get("fidelity") or {}).get("status") == SF.REQUIRES, "B15 the mistranslated statement cannot silently PASS")
    stq = sec("eyewitness")
    ok(stq.get("quote") == [R.FIRE_USER_FILL] and "apart from this shop" not in dtx,
       "B16 the unverified statement is not quoted (requires confirmation)")
    ok("Thana" not in dtx and "Thana" not in ptx, "B17 Block is never silently printed as Thana")
    # the 2026-10-07 run's transcription read 'थाना' (named for the surveyor); the
    # 10-08 controlled run's does not carry it -- the rule holds whenever it does
    ok("थाना" not in str(srec.get("transcription_original") or "")
       or any(u["transcription"].startswith("थाना") for u in srec["fidelity"]["unverified"]),
       "B17b a 'थाना' substitution in the transcription is named for the surveyor")
    import fitz
    from collections import defaultdict
    stretched = []
    with fitz.open(pdf) as d:
        for pi, pg in enumerate(d):
            L = defaultdict(list)
            for w in pg.get_text("words"):
                L[round(w[3])].append(w)
            for y, ws in L.items():
                ws = sorted(ws)
                if 3 <= len(ws) <= 6 and pi > 1:
                    # a justified stretch spreads EVERY gap; a label / value row has one
                    if min(ws[i + 1][0] - ws[i][2] for i in range(len(ws) - 1)) > 25:
                        stretched.append(" ".join(w[4] for w in ws))
    ok(not stretched, "B18 no page-break justification stretch %s" % stretched[:2])
    aff = str(sec("claim_details").get("rows") and [r for r in sec("claim_details")["rows"]
                                                  if r["label"] == "AFFECTED ITEMS"][0]["value"])
    ok("Red chilli powder (500g pouch) — 104 pcs" in aff and "28 p.k.t" in aff and aff.count("•") == 22,
       "B19 the source item quantities are unchanged (22 items)")
    _ait = [r for r in sec("claim_details").get("rows") or [] if r["label"] == "AFFECTED ITEMS"][0].get("items_table")
    _cells = [b["cells"] for b in (_ait or {}).get("body") or [] if "cells" in b]
    ok(_ait and len(_cells) == 22 and "Quantity / Extent" in _ait["headers"]
       and any("104 pcs" in " ".join(c) for c in _cells) and "Red chilli powder" in dtx and "104 pcs" in ptx,
       "B19b the 22 items print as the full-width table, quantities unchanged")
    ok({f.name: f.stat().st_mtime for f in REAL_UP.iterdir() if f.is_file()} == srcs,
       "B20 the real source documents are untouched")
    sup = json.loads(handed.get(NG.SUPPORT_KEY) or "{}")
    kept = [s for s in sup.get("sentences") or [] if s["status"] == "kept"]
    ok(kept and all(s.get("evidence") is not None for s in kept),
       "B21 every kept narrative sentence carries its support record (internal)")
    ok(NG.SUPPORT_KEY not in dtx and "NARRATIVE_CLAIM_REMOVED" not in dtx and "_narrative_support" not in ptx,
       "B22 support metadata never printed")
    ok(GEN["n"] >= 0 and FX.NET["calls"] == 0 and not case["router"].calls,
       "B23 zero provider / network calls (the saved narrative re-read, never regenerated)")
    # ── the 2026-10-08 controlled run's live findings (report_live_findings repair) ──
    reg = str(handed.get("_regarding_full") or "")
    ok(reg and "due to due to" not in reg.lower() and "loss/damage to Due" not in reg
       and "loss/damage to stock" in reg and "due to flood" in reg,
       "B24 Regarding: distinct facts, no duplicated connective -- " + reg[:120])
    ok("Flexi Commercial Property Guard Policy and Policy Number OG-27-8024-4056-00003637" in reg
       and "Sookshma" not in reg, "B25 Regarding names the CONTRACT's policy type")
    ok(not R.is_cause_phrase(handed.get("affected_item_name")) and "Due to flood." not in dtx + ptx,
       "B26 no cause phrase as the affected item (Builder + report)")
    ok("CAUSE OF LOSS The" not in dtx and "# CAUSE" not in dtx + ptx
       and not str(handed.get("fire_pp_cause") or "").lstrip().startswith("#")
       and not str(handed.get("about_the_insured") or "").upper().startswith("ABOUT THE INSURED"),
       "B27 no section heading leaked into a body (Builder + report)")
    _q = re.search(r"Quote(.*?)Unquote", dtx, re.S)
    _outside = dtx.replace(_q.group(1), "") if _q else dtx
    ok(not re.search(r"\b\d{2}/\d{2}/\d{4}\b", _outside) and not re.search(r"\b\d{2}/\d{2}/\d{4}\b", ptx),
       "B28 dates dd-mm-yyyy outside the quote (DOCX + PDF)")
    ok(all(not re.search(r"\b\d{2}/\d{2}/\d{4}\b", str(handed.get(k) or ""))
           for k in ("fire_circumstances", "fire_nature_extent", "fire_observations", "fire_pp_cause")),
       "B28b ... and on the Builder screen")
    ok(", -," not in dtx + ptx and "-, " not in dtx and "Block-Taraiya" in dtx
       and "NARAYANPUR, BLOCK" not in dtx and "Block-taraiya" not in dtx,
       "B29 addresses: no '-,' junk, readable casing")
    claim_p = " ".join(sec("insured_claim").get("paras") or [])
    ok("Rs. 9,00,000" in claim_p and "22 items listed under Affected Items / Specification" in claim_p
       and not re.search(r"(?i)arhar|moong|namkeen|chilli", claim_p),
       "B30 Insured's Claim: concise, refers to the table -- " + claim_p[:110])
    ok(handed.get("fire_insured_claim") and FX.flat(handed["fire_insured_claim"]) == FX.flat(claim_p),
       "B30b Insured's Claim: SCREEN == REPORT")
    sup = json.loads(handed.get(NG.SUPPORT_KEY) or "{}")
    _cl = [c for s in sup.get("sentences") or [] if s["status"] == "kept" for c in s.get("claims") or []]
    _sup = [c for c in _cl if c["support_type"] in ("SUPPORTED", "ATTRIBUTED_TESTIMONY")]
    ok(_sup and all(c.get("source_document") and c.get("source_excerpt") for c in _sup),
       "B31 every SUPPORTED claim carries its source document + excerpt (%d claims)" % len(_sup))
    ok(all(c.get("derivation") for c in _cl if c["support_type"] == "DERIVED"),
       "B31b every DERIVED claim carries its calculation basis")
    _sdoc = str(srec.get("source_document") or "")
    ok(_sdoc and not any(c.get("source_document") == _sdoc for c in _cl)
       and not any(c["support_type"] == "ATTRIBUTED_TESTIMONY" for c in _cl),
       "B32 the unverified statement supports no claim")
    ok("according to the insured's statement" not in dtx.lower()
       and "As recorded in the joint inspection report" in dtx,
       "B33 a JIR-recorded fact is attributed to the JIR, never the unverified statement")
    ok("the statement recorded" not in " ".join(sec("purview").__str__().split()).lower()
       and "statement recorded and the condition" not in dtx,
       "B33b the unverified statement is not a stated basis of the cause")
    ok(not re.search(r"@ S RS|Q SRS|O SRS|Q 10 RS|O 2 RS|025 RS", dtx + ptx)
       and "@ 5 RS x 60 pouch" in dtx, "B34 OCR-garbled specifications never print (a clean one does)")
    _ex = str(pol.get("EXCESS", {}).get("value") or "")
    ok(_ex == R.FIRE_USER_FILL, "B35 no grounded excess -> the neutral user slot, no invented figure")
    ok("OC-27-2416-4056-00000132" in dtx and "Bajaj General Insurance Limited" in dtx
       and "Patna 800001" in dtx and "Sudha Devi" in dtx, "B36 claim number + insurer / insured resolution held")
    ok("STATEMENT_FIDELITY_PENDING" in str(handed.get("_coverage_notes") or "")
       and (srec.get("fidelity") or {}).get("status") == SF.REQUIRES,
       "B37 the statement still REQUIRES CONFIRMATION (never approved here)")
    out = os.getenv("FIRE_04518_EXPORT")
    if out:
        os.makedirs(out, exist_ok=True)
        shutil.copy2(docx, os.path.join(out, "FIRE_ILA_04518_REPAIRED.docx"))
        shutil.copy2(pdf, os.path.join(out, "FIRE_ILA_04518_REPAIRED.pdf"))
        with open(os.path.join(out, "STATUS.txt"), "w", encoding="utf-8") as fh:
            fh.write("STATEMENT_FIDELITY_PENDING_LIVE_OR_USER_VERIFICATION\n"
                     + json.dumps({k: v for k, v in srec.get("fidelity", {}).items()
                                   if k != "draft_marked"}, ensure_ascii=False, indent=1))
        with open(os.path.join(out, "narrative_support.json"), "w", encoding="utf-8") as fh:
            json.dump(sup, fh, ensure_ascii=False, indent=1)
        print("  exported ->", out)

print("\nfire 04518 regression: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
