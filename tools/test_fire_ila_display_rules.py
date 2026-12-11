"""tools/test_fire_ila_display_rules.py -- the Fire ILA display rules of 2026-10-15, offline.

Zero provider / network calls. Synthetic fixtures through the REAL path (prepare ->
GET hand-over -> generation -> DOCX + PDF) where the rule is a report rule.

  A  API DISPLAY PRECEDENCE (Fire ILA only): a present case-record (website API) value
     stays in its designated display field -- policy period, policy type, place of
     loss, dates, cause, the intimated estimate -- whatever a document, a cached field
     or a Builder value says; the documentary reading is kept (provenance, the policy
     analysis, a conflict for the release gate); only an explicit attributed override
     record prints another value; a blank API value locks nothing; the API payload is
     never changed. Engineering keeps its rules (the schedule's period prints).
  B  INLINE CAPITALISATION (Fire ILA only): a shouted address / person / business /
     bank segment inside a mixed-case sentence takes natural capitalisation in the
     Builder hand-over, the model, DOCX and PDF; identifiers, acronyms, units and the
     quoted statement are untouched; Engineering prose keeps the sentence rule.
  C  ALIGNMENT (Fire ILA only): narrative bodies, bullet bodies, purview prose and the
     quoted statement are LEFT-aligned in DOCX and PDF; headings, the page-1 box and
     tables keep theirs; the Engineering DOCX keeps its justified body.
  D  STATEMENT ATTRIBUTION + COMPLETENESS: a figure only the claim bill / the case record
     states is never attributed to the statement; conflicting timings; a range is one
     figure; an UNACCOUNTED / INCOMPLETE statement supports no summary but keeps its
     section with specific labels; a COMPLETE pending statement supports attributed
     draft summaries; ordinary cleanup never changes the quotation; FINAL is refused.
  E  STATEMENT-ONLY NARRATIVE CLAIMS WITH NO FIGURE: a model sentence restating what only
     the written statement records (two of its fact words in one statement sentence, not
     only place names, or a clock time only the statement states) is withheld when the
     statement supports nothing, attributed to it when it does, never 'our observation';
     a claim document recording the fact keeps it; one shared word or two place names
     never decide; a surveyor's edit prints as typed and is named for review (Builder
     read and generation); the statement section and its quotation are untouched.
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                    # noqa: E402

TMP = FX.tmpdir("fire_display_")
FX.offline(TMP)
from backend.api import report as R                      # noqa: E402
from backend.rag import narrative_guard as NG            # noqa: E402
from backend.rag import statement_fidelity as SF         # noqa: E402
from backend.rag import report_text as RT                # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def texts(H, rep):
    dx, pf = H.render(rep)
    return FX.flat(FX.docx_text(dx)), FX.flat(FX.pdf_text(pf)), dx, pf


def claim_rows(rep):
    m = rep["fire_ila"]
    sec = next(s for s in m["sections"] if s["key"] == "claim_details")
    return {r["label"]: r["value"] for r in sec["rows"]}


def pol_rows(rep):
    sec = next(s for s in rep["fire_ila"]["sections"] if s["key"] == "policy_particulars")
    return {r["label"]: r["value"] for r in sec["rows"]}


def purview(rep):
    sec = next(s for s in rep["fire_ila"]["sections"] if s["key"] == "purview")
    return {x["title"]: " ".join(x["paras"]) for x in sec["subsections"]}


# ═══ A. API display precedence ═══════════════════════════════════════════════
print("A. API display precedence (Fire ILA)")
API_PERIOD, DOC_PERIOD = "From 01-04-2026 To 31-03-2027", "From 01-07-2025 To 30-06-2026"
API_TYPE, DOC_TYPE = "Bharat Laghu Udyam Suraksha Policy", "Standard Fire and Special Perils Policy"
API_PLACE = "Qzz Rewinding Works, Plot 77, Qzz Industrial Area, Faridabad"
DOC_PLACE = "Plot 9, Sector 4, Faridabad, Haryana 121004"
case = FX.fire_case()
F, P = case["fields"], case["prov"]
api_before = copy.deepcopy({k: F.get(k) for k in R.FIRE_API_DISPLAY_KEYS})
# the policy schedule's period replaced the API value (the common identity rule of an
# older prefetch) -- the API value survives only in provenance
F["policy_period"] = DOC_PERIOD
P["policy_period"] = {"source": "repo:" + FX.FIRE_POLICY_FILE, "rule": "policy schedule period",
                      "replaced_value": API_PERIOD, "replaced_source": "website_api"}
F["_policy_identity"] = json.dumps({"policy_no": F["policy_no"], "period": ["01-07-2025", "30-06-2026"],
                                    "replaced_period": API_PERIOD, "validity": "unresolved",
                                    "references": [], "loss_date": "30-09-2026"})
# the contract prints another product
pp = json.loads(F["policy_particulars"])
pp["primary"].update(policy_type=DOC_TYPE, source_document=FX.FIRE_POLICY_FILE)
F["policy_particulars"] = json.dumps(pp)
# the case record's loss address is the repairer; a claim document records the premises
F["location_of_loss"], P["location_of_loss"] = API_PLACE, {"source": "website_api"}
F["fire_loss_location"], P["fire_loss_location"] = DOC_PLACE, {"source": "repo:" + FX.FIRE_JIR_FILE}
F["cause_of_loss_brief"], P["cause_of_loss_brief"] = "FLOOD", {"source": "website_api"}
api_payload = copy.deepcopy({k: F[k] for k in ("location_of_loss", "cause_of_loss_brief", "insurer_claim_no")})
H = FX.Harness(case, "zqx_fire_api_display")
H.prepare_narrative()
handed = H.handed()
ok("01-04-2026" in handed["policy_period"] and "2027" in handed["policy_period"],
   "A1 the Builder is handed the API period in its field: %r" % handed["policy_period"])
ok(handed["type_of_policy"] == API_TYPE and handed["location_of_loss"] == API_PLACE
   and handed["cause_of_loss_brief"].lower() == "flood", "A1 type / place / cause handed as the case record's")
ok("FACT_CONFLICT: place of loss (case record / claim documents)" in handed.get("_fact_conflicts", ""),
   "A1 the documents' place of loss is a conflict on the Builder's screen")
rep = H.generate(dict(handed))
c, pol, pur = claim_rows(rep), pol_rows(rep), purview(rep)
dtx, ptx, dx, pf = texts(H, rep)
ok(pol["PERIOD OF INSURANCE"] == "From 01-04-2026 To 31-03-2027",
   "A2 PERIOD OF INSURANCE prints the case record's period: %r" % pol["PERIOD OF INSURANCE"])
ok("01-04-2026" in dtx and "01-04-2026" in ptx, "A2 ... in DOCX and PDF")
val = pur.get("POLICY VALIDITY", "")
ok("case record states the period of insurance as 01-04-2026 to 31-03-2027" in val
   and "policy schedule supplied" in val and "01-07-2025 to 30-06-2026" in val
   and "falls within the period stated by the case record only" in val
   and "cannot be established" in val and "the policy states" not in val.lower(),
   "A3 validity states both periods, never 'the policy states' an API value: %r" % val[:240])
ok(rep["field_provenance"]["policy_period"].get("displaced_value", "").endswith("30-06-2026")
   or "30-06-2026" in json.dumps(rep["field_provenance"]["policy_period"]),
   "A3 the schedule's period kept in provenance")
box = dict(rep["fire_ila"]["page1"]["box"])
ok(API_TYPE.lower() in box["POLICY TYPE & NO."].lower() and DOC_TYPE.lower() not in box["POLICY TYPE & NO."].lower(),
   "A4 POLICY TYPE & NO. shows the case record's product: %r" % box["POLICY TYPE & NO."])
ok(c["PLACE OF LOSS"].startswith("Qzz Rewinding Works") and "Sector 4" not in c["PLACE OF LOSS"],
   "A5 PLACE OF LOSS prints the case record's place: %r" % c["PLACE OF LOSS"])
ok("intimated as “%s”" % R._fire_addr(API_PLACE) in pur["PLACE (RISK LOCATION)"]
   and "while the incident is reported at" in pur["PLACE (RISK LOCATION)"]
   and "claim documents" not in pur["PLACE (RISK LOCATION)"]
   and "requires confirmation" in pur["PLACE (RISK LOCATION)"]
   and "which matches" not in pur["PLACE (RISK LOCATION)"],
   "A5 the place purview states both readings and concludes nothing")
ok(c["CAUSE OF LOSS"].lower() == "flood", "A6 FLOOD stays in the designated API cause field")
fc = rep["raw_fields"].get("_fact_conflicts", "")
ok("FACT_CONFLICT: place of loss (case record / claim documents)" in fc, "A7 place conflict kept for the gate")
try:
    H.generate(dict(handed), finalize=True)
    ok(False, "A7 FINAL refused while the place of loss is unreconciled")
except Exception as e:
    ok(getattr(e, "status_code", 0) == 409, "A7 FINAL refused while the place of loss is unreconciled")
# a Builder value typed over API fields, and a header echo: never displaces the API value
typed = dict(handed, date_of_loss="29-09-2026", policy_period="From 01-07-2025 To 30-06-2026",
             cause_of_loss_brief="Fire due to short circuit", type_of_policy=DOC_TYPE)
rep2 = H.generate(typed, header={"policy_no": "QZ/OTHER/9999"})
c2, pol2 = claim_rows(rep2), pol_rows(rep2)
ok(c2["DATE OF LOSS"] == "30-09-2026" and c2["CAUSE OF LOSS"].lower() == "flood"
   and pol2["PERIOD OF INSURANCE"] == "From 01-04-2026 To 31-03-2027",
   "A8 Builder values never displace the case record's date / cause / period")
box2 = dict(rep2["fire_ila"]["page1"]["box"])
ok(FX.FIRE_FIELDS["policy_no"] in box2["POLICY TYPE & NO."] and "QZ/OTHER" not in box2["POLICY TYPE & NO."]
   and API_TYPE.lower() in box2["POLICY TYPE & NO."].lower(),
   "A8 a header echo never displaces the case record's policy number / type")
cov = rep2["raw_fields"].get("_coverage_notes", "")
ok(cov.count("API_DISPLAY_KEPT") >= 3 and "29-09-2026" in cov,
   "A8 each typed value is named to the surveyor (API_DISPLAY_KEPT)")
ok(rep2["field_provenance"]["date_of_loss"].get("displaced_value") == "29-09-2026",
   "A8 the typed value kept in provenance")
# an explicit attributed override prints, bound to the API value
ovr = {"date_of_loss": {"value": "29-09-2026", "api_value": FX.FIRE_FIELDS["date_of_loss"],
                        "basis": "insurer's written correction", "by": "QZ Surveyor", "at": "2026-10-15T11:00:00"}}
rep3 = H.generate(dict(handed, _api_display_overrides=json.dumps(ovr)))
ok(claim_rows(rep3)["DATE OF LOSS"] == "29-09-2026"
   and rep3["field_provenance"]["date_of_loss"]["source"] == "authorized_override"
   and rep3["field_provenance"]["date_of_loss"]["by"] == "QZ Surveyor",
   "A9 an explicit attributed override prints, auditable")
# idempotence + a cached field restoration never overrides
f_again = dict(rep["raw_fields"])
p_again = copy.deepcopy(rep["field_provenance"])
ok(R.fire_api_display(f_again, p_again) == [] and f_again == rep["raw_fields"], "A10 idempotent")
f_cache, p_cache = {"date_of_loss": ""}, {"date_of_loss": {"source": "website_api"}}
R._fill_from_field_cache(f_cache, p_cache, {"date_of_loss": "01-01-2020"})
R.fire_api_display(f_cache, p_cache)
ok(f_cache["date_of_loss"] == "01-01-2020" and p_cache["date_of_loss"]["source"] == "field_cache",
   "A11 a blank API value locks nothing (blank is not zero, nothing invented)")
f_c2 = {"date_of_loss": "02-02-2020"}
p_c2 = {"date_of_loss": {"source": "field_cache", "original_value": "30-09-2026"}}
R.fire_api_display(f_c2, p_c2)
ok(f_c2["date_of_loss"] == "02-02-2020", "A11 a cached value with no API behind it is not 'restored' from guesswork")
f_amt = {"md_intimated_loss": "10,40,00,000", "claim_bill_amount": "7,29,585"}
p_amt = {"md_intimated_loss": {"source": "website_api"}, "claim_bill_amount": {"source": "repo:bill.pdf"}}
R.fire_api_display(f_amt, p_amt)
ok(f_amt["claim_bill_amount"] == "7,29,585" and f_amt["md_intimated_loss"] == "10,40,00,000",
   "A12 no value crosses amount roles (estimate vs formal claim)")
ok({k: case["fields"][k] for k in api_payload} == api_payload, "A13 the prefetch / API payload is never changed")
ok(FX.NET["calls"] == 0, "A zero provider / network calls")
# Engineering: the common rule stays (the schedule's period prints, no API display rule)
ecase = FX.eng_case("ILA")
ecase["fields"]["policy_period"] = DOC_PERIOD
ecase["prov"]["policy_period"] = {"source": "repo:" + FX.ENG_POLICY_FILE, "replaced_value": API_PERIOD,
                                  "replaced_source": "website_api"}
EH = FX.Harness(ecase, "zqx_eng_api_display")
EH.prepare_narrative()
erep = EH.generate(dict(EH.handed()))
edx, epf = EH.render(erep)
etx = FX.flat(FX.docx_text(edx))
ok("01-07-2025" in etx and "01-04-2026" not in etx and "fire_ila" not in erep,
   "A14 Engineering ILA unchanged: the schedule's period prints")
# display precedence is not verification: the case record's place of loss equals the
# policy's risk address while a claim document records the incident elsewhere, or no
# claim document records the site at all -- the analysis concludes neither
for _inc, _want in (([{"document": "07-Fire Service Report.pdf", "doc_type": "GENERAL", "pages": "1",
                       "value": "Qzz Godown, Plot 44, Qzz Nagar, Faridabad"}],
                     "the incident is also reported at “Qzz Godown, Plot 44, Qzz Nagar, Faridabad”"),
                    ([], "the site of the incident is not separately recorded")):
    pcase = FX.fire_case()
    PF, PP = pcase["fields"], pcase["prov"]
    PF["location_of_loss"], PP["location_of_loss"] = PF["fire_risk_location"], {"source": "website_api"}
    PF["_incident_locations"] = json.dumps(_inc)
    m15 = R.compose_fire_ila({"raw_fields": R._apply_fmt(dict(PF)), "field_provenance": PP})
    pur15 = {x["title"]: " ".join(x["paras"]) for s in m15["sections"] if s["key"] == "purview"
             for x in s["subsections"]}
    rows15 = {r["label"]: r["value"] for s in m15["sections"] if s["key"] == "claim_details" for r in s["rows"]}
    pl = pur15["PLACE (RISK LOCATION)"]
    ok(rows15["PLACE OF LOSS"].startswith("Plot 9, Sector 4") and _want in pl and "matches" not in pl
       and pl.count("occurred at") == pl.count("Whether the loss occurred at the insured risk location "
                                               "requires confirmation"),
       "A15 the case record's place is displayed, never taken as where the loss occurred (%s): %r"
       % ("a document records another site" if _inc else "no document records the site", pl[-170:]))
    ok(not re.search(r"\b(?:is|are|stands)\s+covered\b|\bfalls\s+within\s+the\s+cover", pur15["PROPERTY (ITEM COVERED)"]),
       "A15 ... and display precedence is never proof of cover: %r" % pur15["PROPERTY (ITEM COVERED)"][-160:])

# ═══ B. Inline capitalisation ════════════════════════════════════════════════
print("\nB. Inline capitalisation (Fire ILA)")
ADDR = "A/C NO- 508/2, AT- QZZA BUXAR ROAD, FLAT NO - 03, QZZIT COMPLEX, PAKRI, QZZRAH, BIHAR, 802301"
OBS_BAD = ("We inspected the insured's outlet located at %s, in the presence of the proprietor." % ADDR)
OBS_NAME = ("The invoices are in the name of QZNISH KUMAR QZIRAJ trading as QZTYUSH TRADERS, "
            "with GSTIN 10AEXPN8541E3ZA and a SGL MAKE 2100 KW generator.")
OBS_NAME_RP = ("The invoices are in the name of QZNISH KUMAR QZIRAJ trading as QZTYUSH TRADERS, "
               "with GSTIN 10AEXPN8541E3ZA.")
ok(RT.deshout_segments(OBS_BAD) == ("We inspected the insured's outlet located at A/C No- 508/2, At- Qzza "
                                    "Buxar Road, Flat No - 03, Qzzit Complex, Pakri, Qzzrah, Bihar, 802301, "
                                    "in the presence of the proprietor."),
   "B1 an uppercase address under 70% of its sentence takes natural capitalisation")
nm = RT.deshout_segments(OBS_NAME)
ok("Qznish Kumar Qziraj trading as Qztyush Traders" in nm and "GSTIN 10AEXPN8541E3ZA" in nm
   and "SGL MAKE 2100 KW" in nm, "B2 names restyled; GSTIN, identifier, acronym, rating kept: %r" % nm)
ok(RT.deshout_segments("QZUNION BANK QZKRI CHOWK ARA is named in the policy.")
   == "Qzunion Bank Qzkri Chowk Ara is named in the policy.", "B3 a bank / branch name")
for s in ("The CCTV DVR and HDFC BANK record were seen.", "A lone SHOUT stays.",
          "Policy No. 12345/11/2026/000123 issued.", "Mixed Case Stays Mixed."):
    ok(RT.deshout_segments(s) == s, "B4 untouched: %r" % s)
ok(RT.deshout_segments(RT.deshout_segments(OBS_BAD)) == RT.deshout_segments(OBS_BAD), "B5 idempotent")
bcase = FX.fire_case()
bcase["router"] = FX.ScriptRouter()
_obs = FX.FIRE_NARRATIVE["fire_observations"]
# (first: Observations prints at most ten points -- fire_ila_contract)
FX.FIRE_NARRATIVE["fire_observations"] = "- " + OBS_BAD + "\n- " + OBS_NAME_RP + "\n" + _obs
INV = "06-Invoice.pdf"
bcase["repo"]["documents"][INV] = {"doc_type": "INVOICE"}
bcase["repo"]["_cache_bundle"] += ("\n===== DOCUMENT: %s (TYPE: INVOICE) =====\n[p1]\nInvoices in the name of "
                                   "QZNISH KUMAR QZIRAJ trading as QZTYUSH TRADERS, GSTIN 10AEXPN8541E3ZA. Outlet "
                                   "inspected at %s in the presence of the proprietor.\n" % (INV, ADDR))
try:
    BH = FX.Harness(bcase, "zqx_fire_casing")
    BH.prepare_narrative()
    bh = BH.handed()
    brep = BH.generate(dict(bh))
    bdtx, bptx, _, _ = texts(BH, brep)
finally:
    FX.FIRE_NARRATIVE["fire_observations"] = _obs
want = "At- Qzza Buxar Road, Flat No - 03, Qzzit Complex"
obs_items = " ".join(next(s for s in brep["fire_ila"]["sections"] if s["key"] == "observations")["items"])
ok(want in bh.get("fire_observations_final", "") and want in obs_items and want in bdtx and want in bptx,
   "B6 Builder == model == DOCX == PDF for the restyled address")
ok("Qztyush Traders" in bdtx and "GSTIN 10AEXPN8541E3ZA" in bptx and "QZTYUSH" not in bdtx + bptx,
   "B6 ... and the business name, its GSTIN untouched")
quote = " ".join(b for sec in brep["fire_ila"]["sections"] if sec["key"] == "eyewitness"
                 for blk in R._statement_blocks(sec) for b in blk.get("quote") or [])
ok(quote == " ".join(R._fire_statement_paras(FX.STATEMENT_EN)), "B7 the quoted statement is untouched")
ok(any(lbl in bdtx for lbl in ("CLAIM DETAILS", "POLICY PARTICULARS")), "B8 upper-case headings kept")
ok(R._style_value("about_the_insured", OBS_BAD) == OBS_BAD and R._style_value("ila_occurrence", OBS_BAD) == OBS_BAD,
   "B9 non-Fire prose keys keep the whole-sentence rule (no segment restyle)")
edited = dict(bh, fire_observations_final="• " + OBS_BAD)
erep2 = BH.generate(edited)
# 2026-11-21 (D3): an edited Observations section is stored and printed AS TYPED -- verbatim
# paragraphs, never re-itemised -- so the typed text is read from `paras`, not `items`.
obs2 = next(s for s in erep2["fire_ila"]["sections"] if s["key"] == "observations")
ok(obs2.get("verbatim") and "items" not in obs2 and ADDR in " ".join(obs2.get("paras") or []),
   "B10 a surveyor's own edit prints as typed")
# About the Insured is the SHARED narrative (an Engineering report of the same case reads
# it): the Fire ILA restyles its own presentation -- the Builder's copy and the report --
# never the stored value, never another family's report
ABOUT = ("Qzvolt Motors is a proprietorship concern engaged in the sale of electric scooters, with its "
         "principal place of business at FLAT NO - 03, QZZIT COMPLEX, PAKRI, QZZRAH, BIHAR 802301, and is "
         "registered under GST as 07QZZPQ1234Q1Z5.")
WANT_A = "Flat No - 03, Qzzit Complex, Pakri, Qzzrah, Bihar 802301"
GST_DOC = "06-GST Certificate.pdf"
GST_TXT = ("\n===== DOCUMENT: %s (TYPE: GENERAL) =====\n[p1]\nGST registration certificate: Qzvolt Motors, "
           "proprietorship, sale of electric scooters; principal place of business FLAT NO - 03, QZZIT COMPLEX, "
           "PAKRI, QZZRAH, BIHAR 802301; GSTIN 07QZZPQ1234Q1Z5.\n" % GST_DOC)
acase = FX.fire_case()
acase["fields"]["about_the_insured"] = ABOUT
acase["repo"]["documents"][GST_DOC] = {"doc_type": "GENERAL"}
acase["repo"]["_cache_bundle"] += GST_TXT
AH = FX.Harness(acase, "zqx_fire_about")
AH.prepare_narrative()
ah = AH.handed()
ok(WANT_A in ah["about_the_insured"] and "07QZZPQ1234Q1Z5" in ah["about_the_insured"]
   and "GST" in ah["about_the_insured"], "B11 the Fire Builder is handed About the Insured in natural "
   "capitalisation, GSTIN / acronym untouched: %r" % ah["about_the_insured"][60:200])
arep = AH.generate(dict(ah))
about_m = " ".join(next(s for s in arep["fire_ila"]["sections"] if s["key"] == "about")["paras"])
adtx, aptx, _, _ = texts(AH, arep)
ok(WANT_A in about_m and WANT_A in adtx and WANT_A in aptx and "QZZIT" not in adtx + aptx
   and "07QZZPQ1234Q1Z5" in adtx and "07QZZPQ1234Q1Z5" in aptx, "B11 Builder == model == DOCX == PDF")
ok(str((arep["field_provenance"].get("about_the_insured") or {}).get("source")) not in ("manual", "user", "user_saved"),
   "B11 the handed copy posted back is not a surveyor edit")
ok("QZZIT COMPLEX" in arep["raw_fields"]["about_the_insured"] and acase["fields"]["about_the_insured"] == ABOUT,
   "B11 the shared stored narrative is not re-cased (prefetch / report data keep the source text)")
arep2 = AH.generate(dict(ah, about_the_insured=ABOUT))
ok("FLAT NO - 03, QZZIT COMPLEX" in " ".join(next(s for s in arep2["fire_ila"]["sections"]
                                                  if s["key"] == "about")["paras"]),
   "B11 a surveyor's own About the Insured prints as typed")
ecase2 = FX.eng_case("ILA")
ecase2["fields"]["about_the_insured"] = ABOUT
ecase2["repo"]["documents"][GST_DOC] = {"doc_type": "GENERAL"}
ecase2["repo"]["_cache_bundle"] += GST_TXT
EH2 = FX.Harness(ecase2, "zqx_eng_about")
EH2.prepare_narrative()
erep3 = EH2.generate(dict(EH2.handed()))
ok("FLAT NO - 03, QZZIT COMPLEX" in FX.flat(FX.docx_text(EH2.render(erep3)[0])),
   "B11 the Engineering ILA of the same text is unchanged (the whole-sentence rule only)")

# ═══ C. Alignment ════════════════════════════════════════════════════════════
print("\nC. Alignment")
import docx                                             # noqa: E402
from docx.enum.text import WD_ALIGN_PARAGRAPH as AL     # noqa: E402
d = docx.Document(str(texts(BH, brep)[2]))
body_al, head_al = [], []
for t in d.tables:
    if len(t.columns) == 1 and len(t.rows) > 1:
        for row in t.rows[1:]:
            for p in row.cells[0].paragraphs:
                if p.text.strip():
                    body_al.append(p.alignment)
        head_al += [p.alignment for p in t.rows[0].cells[0].paragraphs if p.text.strip()]
ok(body_al and AL.JUSTIFY not in body_al, "C1 Fire DOCX: no narrative body paragraph is justified (%d checked)"
   % len(body_al))
ok(any(a == AL.CENTER for a in head_al) or not head_al, "C2 band headings keep their alignment")
ok(not any(p.text.count("  ") for p in d.paragraphs), "C3 no repeated spaces in DOCX paragraphs")
import fitz                                             # noqa: E402
with fitz.open(str(texts(BH, brep)[3])) as pdoc:
    # a left-aligned line is set with single word spaces: the gap between two words of a
    # narrative line never exceeds ~2 space widths (a justified line stretched them)
    gaps = []
    for pg in pdoc:
        for b in pg.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                sp = [s for s in ln["spans"] if s["text"].strip()]
                for s in sp:
                    if len(s["text"]) > 60 and abs(s["size"] - R.REPORT_FONT_PT) < 2:
                        words = pg.get_text("words", clip=fitz.Rect(s["bbox"]))
                        for a, b2 in zip(words, words[1:]):
                            if abs(a[1] - b2[1]) < 1:
                                gaps.append((b2[0] - a[2]) / max(s["size"], 1))
ok(gaps and max(gaps) < 0.7, "C4 PDF: no stretched word gap in a narrative line (max %.2f em over %d gaps)"
   % (max(gaps or [0]), len(gaps)))
from reportlab.lib.enums import TA_JUSTIFY, TA_LEFT       # noqa: E402
src = (ROOT / "backend" / "api" / "report.py").read_text(encoding="utf-8")
fire_pdf = src[src.index("def _fire_pdf_story"):src.index("def fire_survey_acts")]
ok('"fz_j", parent=S["body"], alignment=TA_LEFT' in fire_pdf and 'S["obsb_bullet"], S["obsb"])' not in fire_pdf,
   "C5 Fire PDF narrative styles are left-aligned (paragraphs, bullets, purview, quote)")
ed = docx.Document(str(edx))
eng_al = [p.alignment for t in ed.tables for row in t.rows for cell in row.cells for p in cell.paragraphs
          if len(p.text) > 120]
ok(AL.JUSTIFY in eng_al or any(p.alignment == AL.JUSTIFY for p in ed.paragraphs),
   "C6 the Engineering DOCX keeps its justified body")

# ═══ D. Statement attribution and completeness ═══════════════════════════════
print("\nD. Statement attribution and completeness")
STMT = ("I am the guard. On 04-10-2026 at about 5:00 AM I saw smoke from the godown. I called the "
        "owner and he reached within 5 to 3 minutes. The loss is about 974135 rupees.")
docs = [("qz-intimation.pdf", 1, "Fire intimation: fire noticed on 04-10-2026; the guard informed the owner "
         "who reached in 10, 15 minutes."),
        ("qz-bill.pdf", 1, "Claim bill total 7,29,585 for stock."),
        ("qz-jir.pdf", 1, "Joint inspection held on 06-10-2026. Stock burnt.")]
labels = {"qz-intimation.pdf": "claim intimation", "qz-bill.pdf": "claim bill", "qz-jir.pdf": "joint inspection report"}
ev = NG.Evidence(docs, fire_ila=True, testimony=[("qz-stmt.pdf", 1, STMT)], doc_labels=labels,
                 values=["13,00,000"])
out = lambda s, k="fire_nature_extent": NG.guard_text(s, ev, {"fire"}, k)[0]
ok(out("According to the written statement on record, the claimed loss is Rs. 7,29,585.")
   .startswith("As recorded in the claim bill") or not out(
       "According to the written statement on record, the claimed loss is Rs. 7,29,585."),
   "D1 a bill-only amount is never the statement's: %r"
   % out("According to the written statement on record, the claimed loss is Rs. 7,29,585."))
ok("statement" not in out("According to the written statement on record, the estimated loss is Rs. 13,00,000.").lower(),
   "D2 an API-only number is never attributed to the statement")
s3 = out("According to the written statement on record, the owner reached the site within 5–10 minutes.")
ok("statement" not in s3.lower() and "5–10" not in s3, "D3 a timing the statement does not state: %r" % s3)
ok(not out("The owner reached the site within 5 to 10 minutes."),
   "D3 an unattributed range no document states is removed (5 and 10 found apart are not '5 to 10')")
s4 = out("According to the written statement on record, the owner reached within 5 to 3 minutes.")
ok("statement on record" in s4 and "5 to 3" in s4, "D4 the statement's own timing, attributed, stays")
s5 = out("According to the claim intimation, the owner reached the site within 5–10 minutes.")
ok(not s5 or "statement" not in s5.lower(), "D5 never moved onto the statement by word share: %r" % s5)
ev5 = NG.Evidence(docs + [("qz-form.pdf", 1, "Damage Acceserios 30 Pcs (not verified); Battery 6 PC; "
                           "charger 15 pcs; wire clip 200 Pcs (not verified)")],
                  fire_ila=True, testimony=[("qz-stmt.pdf", 1, STMT)],
                  doc_labels=dict(labels, **{"qz-form.pdf": "claim form"}))
s5b = NG.guard_text("As recorded in the claim intimation, 30 pieces of accessories, 6 batteries, 15 chargers "
                    "and 200 wire clips were also affected but not verified.", ev5, {"fire"}, "fire_observations")[0]
ok(s5b.startswith("As recorded in the claim form, 30 pieces"), "D5b a wrong attribution moves to the ONE "
   "document that records the figures and words (OCR spelling / plural tolerated): %r" % s5b[:70])
s6 = out("According to the written statement on record, the loss is about Rs. 9,74,135.")
ok("9,74,135" in s6 and "statement" in s6, "D6 a figure the statement does state stays attributed: %r" % s6)
# a statement that supports nothing (UNACCOUNTED / INCOMPLETE): every citation shape is
# re-attributed only to a document that RECORDS the fact (figures and words), else removed
evp = NG.Evidence(docs + [("qz-mom.pdf", 1, "The owner was at the Pakri outlet, about 2 km away, when "
                           "neighbours informed him of the fire.")],
                  fire_ila=True, doc_labels=dict(labels, **{"qz-mom.pdf": "minutes of meeting"}),
                  statement_pending=True)
outp = lambda s: NG.guard_text(s, evp, {"fire"}, "fire_pp_cause")[0]
for s in ("He further stated that the godown was engulfed in smoke when he arrived.",
          "The statement records that several vehicles had been reduced to ash.",
          "According to the written statement on record, the owner reached within 5 to 3 minutes."):
    ok(outp(s) == "", "D6a an unusable statement supplies nothing, however cited: %r" % s[:50])
s6b = outp("According to the written statement on record, the owner was at the Pakri outlet about 2 km "
           "away when neighbours informed him of the fire.")
ok(s6b.startswith("As recorded in the ") and "statement" not in s6b.lower(), "D6b re-attributed to the document that records "
   "the whole fact: %r" % s6b[:80])
s6c = outp("According to the written statement on record, the owner was at his other outlet at Qzz Chowk "
           "about 2 km away and reached quickly.")
ok(s6c == "" or "claim intimation" not in s6c, "D6c never credited to a document holding only one of its "
   "figures: %r" % s6c[:80])
# a distance / duration needs its unit on record: an amount '100' elsewhere is not '100 metres'
evq = NG.Evidence(docs + [("qz-quote.pdf", 1, "Repair quotation: 100 units of wire, Rs. 2,000.")],
                  fire_ila=True, doc_labels=labels, statement_pending=True)
ok(not NG.guard_text("The showroom and godown are approximately 100 metres apart.", evq, {"fire"},
                     "fire_circumstances")[0], "D6d '100 metres' with only an amount / count 100 on record: removed")
evq2 = NG.Evidence(docs + [("qz-site.pdf", 1, "Site sketch: showroom and godown 100 metres apart.")],
                   fire_ila=True, doc_labels=labels, statement_pending=True)
ok(NG.guard_text("The showroom and godown are approximately 100 metres apart.", evq2, {"fire"},
                 "fire_circumstances")[0], "D6d ... kept where a document records 100 metres")
# the fact ledger's STATEMENT entries are testimony, never case-record values
_led = json.dumps([{"source": "qz-stmt.pdf", "value": "reached within 5 to 10 minutes, 100 metres apart"},
                   {"source": "qz-jir.pdf", "value": "Joint inspection held on 06-10-2026"}])
_fl = {"fire_statement": json.dumps({"statements": [{"source_document": "qz-stmt.pdf", "source_pages": "1",
                                                    "translation_english": STMT}]}),
       "_canonical_fact_ledger": _led}
_evl = NG.evidence_for({"_cache_bundle": "===== DOCUMENT: qz-jir.pdf (TYPE: JIR) =====\n[p1]\nJoint "
                                         "inspection held on 06-10-2026.\n"}, _fl, prov={})
ok((5.0, 10.0) not in _evl.ranges and (100.0, "m") not in _evl.unit_figures and _evl.statement_pending,
   "D6e the ledger's statement entries never become case-record evidence")
# completeness: UNACCOUNTED / INCOMPLETE support nothing; COMPLETE pending supports drafts
def views(content, approved=False):
    rec = {"statement_id": "s1", "source_document": "qz-stmt.pdf", "source_pages": "1-2",
           "source_language": "Hindi", "transcription_original": "x", "translation_english": STMT}
    if content == "COMPLETE":
        rec["completeness"] = "COMPLETE"
    elif content == "INCOMPLETE":
        rec["completeness"] = "INCOMPLETE"
        rec["missing_pages"] = [2]
    f = {"fire_statement": json.dumps({"statements": [rec]})}
    return f
for content, supports in (("UNACCOUNTED", False), ("INCOMPLETE", False), ("COMPLETE", True)):
    vs = SF.verified_statement(views(content))
    ok(bool(vs) == supports, "D7 %s statement %s attributed summaries" % (content, "supports" if supports else
                                                                           "supports no"))
v_un = SF.statement_views(views("UNACCOUNTED"))[0]
ok(any(b[0] == "STATEMENT_COMPLETENESS_UNACCOUNTED" for b in v_un["blockers"])
   and any(b[0] == "STATEMENT_REVIEW_REQUIRED" for b in v_un["blockers"]),
   "D8 an UNACCOUNTED statement blocks FINAL with its own reason")
# the real path: an older record (UNACCOUNTED) keeps its full section with specific labels
# no stored source text for the statement: its coverage can never be checked (an older
# record of an image-only source) -- completeness UNACCOUNTED
ucase = FX.fire_case(statement_answer=FX.STATEMENT_HI_ANSWER, statement_source="Statement page image.")
UH = FX.Harness(ucase, "zqx_fire_unaccounted")
UH.prepare_narrative()
uh = UH.handed()
cont = SF.container(uh.get("fire_statement"))
for r in cont["statements"]:
    r.pop("completeness", None)
    r.setdefault("fidelity", {}).pop("complete_source_coverage", None)
uh["fire_statement"] = json.dumps(cont, ensure_ascii=False)
# an OLDER record: the saved narrative asset itself carries no completeness account (a
# posted copy of the record is never an edit)
import glob                                              # noqa: E402
import os                                                # noqa: E402
_ap = glob.glob(os.path.join(TMP, "uploads", "zqx_fire_unaccounted", "reports", "ILA.narrative.json"))[0]
_asset = json.load(open(_ap, encoding="utf-8"))
_ac = SF.container(_asset.get("fire_statement"))
for r in _ac["statements"]:
    r.pop("completeness", None)
    r.setdefault("fidelity", {}).pop("complete_source_coverage", None)
_asset["fire_statement"] = (json.dumps(_ac, ensure_ascii=False)
                            if isinstance(_asset.get("fire_statement"), str) else _ac)
json.dump(_asset, open(_ap, "w", encoding="utf-8"), ensure_ascii=False)
urep = UH.generate(dict(uh))
sec = next(s for s in urep["fire_ila"]["sections"] if s["key"] == "eyewitness")
blk = R._statement_blocks(sec)[0]
keys = [s["key"] for s in urep["fire_ila"]["sections"]]
ok(keys.index("circumstances") < keys.index("eyewitness") < keys.index("nature"),
   "D9 CIRCUMSTANCES -> STATEMENT OF EYEWITNESS -> NATURE & EXTENT")
ok(" ".join(blk["quote"]) == " ".join(R._fire_statement_paras(FX.STATEMENT_HI_EN)),
   "D9 the full English statement between Quote and Unquote, never a summary")
# the narrative contract (2026-11-20): no completeness / translation status prints in the issued
# report; the specific status stays in the block's review notes for the Builder and the release gate
ok(any("Completeness not established" in n for n in blk.get("review_notes") or []) and not blk["note"]
   and not any("unreadable or unclear" in n for n in blk["note"])
   and "[unclear]" in " ".join(blk["quote"]) and blk.get("draft") is True,
   "D9 completeness not established kept for review (never printed), the unclear passage; a draft in its record: %r" % blk.get("review_notes"))
try:
    UH.generate(dict(uh), finalize=True)
    ok(False, "D10 FINAL refused for an UNACCOUNTED statement")
except Exception as e:
    ok(getattr(e, "status_code", 0) == 409 and "STATEMENT_COMPLETENESS_UNACCOUNTED" in json.dumps(
        getattr(e, "detail", "")), "D10 FINAL refused for an UNACCOUNTED statement")
# ordinary cleanup never changes the quotation (casing, money, dates, segment restyle)
q0 = "I SAW 974135 RUPEES OF STOCK AT A/C NO- 508/2, AT- QZZA BUXAR ROAD on 04/10/2026."
ok(R._style_value("fire_eyewitness", q0) == q0 and R._fire_statement_paras(q0) == [q0],
   "D11 the quotation survives ordinary narrative cleanup unchanged")
ok(FX.NET["calls"] == 0, "D zero provider / network calls")

# ═══ E. Statement-only narrative claims with no figure ═══════════════════════
print("\nE. Statement-only narrative claims (no numbers, no technical units)")
STMT_E = ("I reached the store room after the call. I saw thick black smoke rising from the rear shed. "
          "A small fire extinguisher kept in the shed melted in the fire. My shop, store and shed are all "
          "taken on rent. At about 9.30 pm the night watchman locked the gate.")
CLAIM_E = [("qz-intimation.pdf", 1, "Fire intimation: fire at the insured's premises; stock damaged."),
           ("qz-list.pdf", 1, "Damaged items list: 9 cartons and 30 packets of stock damaged.")]
LBL_E = {"qz-intimation.pdf": "claim intimation", "qz-list.pdf": "list of damaged items"}
evE = NG.Evidence(CLAIM_E, fire_ila=True, statement_pending=True, statement_text=STMT_E, doc_labels=LBL_E)


def gE(s, ev=None, k="fire_circumstances"):
    return NG.guard_text(s, ev or evE, {"fire"}, k)


SMOKE = "On arrival, thick black smoke was seen rising from the rear shed."
EXT = "The shed had a small fire extinguisher, which was lost during the fire."
for s in (SMOKE, EXT):
    new, recs = gE(s)
    why = " ".join(str(r.get("reason") or "") for r in recs)
    ok(not NG.claim_figures(s) and new == "" and NG.TESTIMONY_ONLY in why,
       "E1 a figure-free sentence only the unusable statement records is withheld: %r -> %r" % (s[:40], why[:110]))
_godown = NG.Evidence(CLAIM_E, fire_ila=True, statement_pending=True, doc_labels=LBL_E, statement_text=(
    "After that I saw that fire had broken out in the warehouse and a large cloud of smoke was rising."))
ok(gE("Upon arrival, the insured observed that the godown was filled with thick smoke.", _godown)[0] == "",
   "E1 the same fact in other words (a godown IS a warehouse) is still the statement's")
evE2 = NG.Evidence(CLAIM_E + [("qz-brigade.pdf", 1, "Fire service report: thick black smoke was rising from the "
                                                    "rear shed when the crew arrived.")],
                   fire_ila=True, statement_pending=True, statement_text=STMT_E,
                   doc_labels=dict(LBL_E, **{"qz-brigade.pdf": "fire service report"}))
ok(gE(SMOKE, evE2)[0] == SMOKE, "E2 a claim document recording the same fact keeps the sentence")
for s, why in (("Smoke was seen near the ceiling of the shop during our inspection.", "one shared word"),
               ("The insured's shop and store were not part of our inspection.", "two place names only")):
    ok(gE(s)[0] == s, "E3 never decided by %s: %r" % (why, s))
s5 = "The incident began at about 9:30 PM."
new5, recs5 = gE(s5)
ok(new5 == "" and "21:30" in " ".join(str(r.get("reason") or "") for r in recs5),
   "E4 a clock time only the statement states is withheld -- 9 and 30 found elsewhere (a carton / packet "
   "count) do not support it")
evE4 = NG.Evidence(CLAIM_E + [("qz-intim2.pdf", 1, "Fire noticed at 21:30 hrs by the neighbours.")],
                   fire_ila=True, statement_pending=True, statement_text=STMT_E, doc_labels=LBL_E)
ok(gE(s5, evE4)[0] == s5, "E4 ... and kept where a claim document records that time")
ok(gE("The fire reportedly spread from the rear shed with thick black smoke.")[0] == "",
   "E5 a vague attribution ('reportedly') to an unusable statement supports nothing")
evU = NG.Evidence(CLAIM_E, fire_ila=True, testimony=[("qz-stmt.pdf", 1, STMT_E)], doc_labels=LBL_E)
new6, recs6 = gE(SMOKE, evU)
ok(new6 == "According to the written statement on record, on arrival, thick black smoke was seen rising "
          "from the rear shed." and any(str(r.get("reason") or "").startswith(NG.TESTIMONY_ATTRIBUTED)
                                       for r in recs6),
   "E6 a usable (COMPLETE / verified) statement: the unattributed fact stands only as its account: %r" % new6)
s6b = "The insured stated that thick black smoke was rising from the rear shed."
ok(gE(s6b, evU)[0] == s6b, "E6 an attributed statement fact stays as written")
ok(gE("We observed thick black smoke rising from the rear shed.", evU)[0] == "",
   "E6 a statement-only fact is never 'our observation', and never 'the statement says we observed'")
# the policy as READ is a source of About the Insured (never of a loss fact): a financier the
# statement also names, with no policy text in the narrative bundle
_fe = {"fire_statement": json.dumps({"statements": [{"source_document": "qz-stmt.pdf", "source_pages": "1",
                                                     "translation_english": STMT_E + " I took a cash credit loan "
                                                     "from Qzbank Nagar branch."}]}),
       "fire_eyewitness": STMT_E + " I took a cash credit loan from Qzbank Nagar branch.",
       "policy_particulars": json.dumps({"primary": {"financiers": ["Qzbank Nagar branch (cash credit)"]}})}
_evp = NG.evidence_for({"_cache_bundle": "===== DOCUMENT: qz-intimation.pdf (TYPE: INTIMATION) =====\n[p1]\n"
                                         "Fire intimation: fire at the insured's premises.\n"}, _fe, prov={},
                       fire_ila=True)
FIN = "The insured has a cash credit loan from Qzbank Nagar branch."
ok(NG.guard_text(FIN, _evp, {"fire"}, "about_the_insured")[0] == FIN
   and NG.guard_text(FIN, _evp, {"fire"}, "fire_circumstances")[0] == "",
   "E1 the policy's own particulars support About the Insured, never a loss section")
evN = NG.Evidence(CLAIM_E, fire_ila=False, statement_pending=True, statement_text=STMT_E)
ok(NG.guard_text(SMOKE, evN, {"fire"}, "ila_occurrence")[0] == SMOKE,
   "E7 other report families are unchanged (no statement contract there)")
f9 = {"fire_circumstances": SMOKE + " " + EXT, "_coverage_notes": "OTHER_NOTE: kept"}
NG.apply(f9, {"fire_circumstances": {"source": "manual"}}, evE)
ok(f9["fire_circumstances"] == SMOKE + " " + EXT and f9["_coverage_notes"].count(NG.EDIT_TAG) == 2
   and "OTHER_NOTE: kept" in f9["_coverage_notes"] and NG.NOTE_TAG not in f9["_coverage_notes"],
   "E8 a surveyor's edit is never rewritten; each statement-only sentence is named for review")
NG.apply(f9, {"fire_circumstances": {"source": "manual"}}, evE)
ok(f9["_coverage_notes"].count(NG.EDIT_TAG) == 2, "E8 ... its notes replaced, never accumulated")
f10 = {"fire_observations_final": "• " + SMOKE}
NG.review_edits(f10, {"fire_observations_final": {"source": "manual"}}, evE)
ok(NG.EDIT_TAG in f10.get("_coverage_notes", "") and f10["fire_observations_final"] == "• " + SMOKE,
   "E8 ... the Builder's Observations text too")
# the real path: an older statement record (completeness UNACCOUNTED) and a model sentence
# restating, with no figure, what only that statement records
KEYS_S = "The shutter keys were handed over to the manager."
_circ = FX.FIRE_NARRATIVE["fire_circumstances"]
FX.FIRE_NARRATIVE["fire_circumstances"] = _circ + "\n\n" + KEYS_S
try:
    vcase = FX.fire_case(statement_answer=FX.STATEMENT_HI_ANSWER, statement_source="Statement page image.")
    VH = FX.Harness(vcase, "zqx_fire_stmt_only")
    VH.prepare_narrative()
    _vp = glob.glob(os.path.join(TMP, "uploads", "zqx_fire_stmt_only", "reports", "ILA.narrative.json"))[0]
    _va = json.load(open(_vp, encoding="utf-8"))
    _vc = SF.container(_va.get("fire_statement"))
    for r in _vc["statements"]:
        r.pop("completeness", None)
        r.setdefault("fidelity", {}).pop("complete_source_coverage", None)
    _va["fire_statement"] = (json.dumps(_vc, ensure_ascii=False)
                             if isinstance(_va.get("fire_statement"), str) else _vc)
    json.dump(_va, open(_vp, "w", encoding="utf-8"), ensure_ascii=False)
    vh = VH.handed()
    cont_v = SF.container(vh.get("fire_statement"))
    for r in cont_v["statements"]:
        r.pop("completeness", None)
        r.setdefault("fidelity", {}).pop("complete_source_coverage", None)
    vh["fire_statement"] = json.dumps(cont_v, ensure_ascii=False)
    vrep = VH.generate(dict(vh))
    vdtx, vptx, _, _ = texts(VH, vrep)
    circ_m = " ".join(next(s for s in vrep["fire_ila"]["sections"] if s["key"] == "circumstances")["paras"])
    ok("shutter keys" not in (vh.get("fire_circumstances") or "").lower() and "shutter keys" not in circ_m.lower()
       and "shutter keys" not in vdtx.lower() and "shutter keys" not in vptx.lower(),
       "E9 withheld everywhere: Builder, model, DOCX, PDF")
    _rm = (vrep["raw_fields"].get("_narrative_removed") or "") + (vrep["raw_fields"].get("_coverage_notes") or "")
    ok("shutter keys" in _rm.lower() and ("TESTIMONY_ONLY_UNVERIFIED" in _rm or "TESTIMONY_UNVERIFIED" in _rm),
       "E9 ... and recorded for review (removal record, surveyor note)")
    vsec = next(s for s in vrep["fire_ila"]["sections"] if s["key"] == "eyewitness")
    vblk = R._statement_blocks(vsec)[0]
    ok(" ".join(vblk["quote"]) == " ".join(R._fire_statement_paras(FX.STATEMENT_HI_EN))
       and vblk.get("draft") is True and any("Completeness not established" in n for n in vblk.get("review_notes") or [])
       and not vblk["note"],
       "E9 the statement section keeps the complete candidate translation, a draft in its record")
    # a COMPLETE (English, read word for word) statement: the same sentence is its account
    ccase = FX.fire_case()
    CH = FX.Harness(ccase, "zqx_fire_stmt_attr")
    CH.prepare_narrative()
    ch = CH.handed()
    crep = CH.generate(dict(ch))
    cdtx, cptx, _, _ = texts(CH, crep)
    attr = "According to the written statement on record, the shutter keys were handed over to the manager."
    ok(attr in (ch.get("fire_circumstances") or "") and attr in FX.flat(cdtx) and attr in FX.flat(cptx),
       "E10 a usable statement: printed attributed to it, Builder == DOCX == PDF")
    # the surveyor types the same fact as established: printed as typed, named for review --
    # in the Builder (a saved edit, read) and at generation (the release record)
    import backend.db.user_overrides_db as UO              # noqa: E402
    _typed_c = "The fire was first seen in the rear store. " + KEYS_S
    _get = UO.get_overrides
    UO.get_overrides = lambda *a, **k: {"report_field_overrides": {"fire:ILA": {"fire_circumstances": _typed_c}}}
    try:
        vh2 = VH.handed()
    finally:
        UO.get_overrides = _get
    ok(NG.EDIT_TAG in (vh2.get("_coverage_notes") or "") and "shutter keys" in (vh2.get("_coverage_notes") or ""),
       "E11 a saved surveyor edit stating a statement-only fact is named in the Builder's reconciliation notes")
    erep9 = VH.generate(dict(vh, fire_circumstances=_typed_c))
    circ9 = " ".join(next(s for s in erep9["fire_ila"]["sections"] if s["key"] == "circumstances")["paras"])
    rev9 = erep9["release"].get("narrative_edit_review") or []
    ok(KEYS_S in circ9 and any("shutter keys" in r["text"] for r in rev9)
       and NG.EDIT_TAG in (erep9["raw_fields"].get("_coverage_notes") or ""),
       "E11 at generation: printed as typed, recorded for review (release record + surveyor note)")
finally:
    FX.FIRE_NARRATIVE["fire_circumstances"] = _circ
ok(FX.NET["calls"] == 0, "E zero provider / network calls")

print("\nfire ila display rules: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
