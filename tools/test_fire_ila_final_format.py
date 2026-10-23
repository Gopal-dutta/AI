"""tools/test_fire_ila_final_format.py -- the 2026-10-22 final Fire ILA format pass, offline.

  A  document-led narration is named for review (one sentence MINOR, two or more MAJOR);
     the composer's own purview sentences never compare documents; the prompts forbid it
  B  document comparisons: DOCUMENT_COMPARISON_LEAKAGE (MAJOR)
  C  repetition: the same finding in other words is removed (the fuller one kept); a point
     with another status (observed / reported / not) or a unique fact never is; Fire only
  D  observations: the 5-7 / up to 10 guide reaches the model; ten model points all print
  E  insurer office: the appointing mail's signature first, else the policy-handling office;
     the surveyor's / a broker's / the insured's / the loss address never; two appointing
     offices -> conflict -> the red slot; page 1 == Policy Particulars; Fire only
  F  LOSS CLAIMED: the case record's estimatedLoss (case_api -> md_intimated_loss), never a
     document figure; no estimate -> the formal claim named for review, else the red slot
  G  STATUS: the one standard sentence, the LOR date its only variable (a Builder field), the
     red slot otherwise; a record contradicting it -> STATUS_TEMPLATE_REVIEW (MAJOR)
  H  DECLARATION: the exact two paragraphs, after STATUS and any added section, static (no
     Builder edit / hide reaches it), printed by both renderers
  I  numbering: purview points i.. sequential (an added point continues them), heading order
  J  photographs: the page-1 photograph FRAME on every report (DOCX exact row + cantSplit +
     fixed width, empty unless a page-1 photo is chosen, contained; PDF the same bordered
     frame; never pushes page 1 over), end grid 2 x 2 per page in four EQUAL slots of the
     full page geometry (FIRE_PHOTO_ROW_MM, enlarged from 88 mm) that never split,
     contain-fit (aspect kept), the page-1 photo never repeated in the grid, the sign-off
     with a one-row last grid and opening the final page after a full one, the
     DECLARATION's last paragraph with the sign-off when there are no photographs;
     0 / 0+p1 / 1 / 2 / 3 / 4 / 5 / 8 / 9 / 12 photos through ReportLab AND a local Word
     (FIRE_FORMAT_WORD=0 skips Word): same page count, DECLARATION < PHOTOGRAPHS < sign-off
  K  policy: the schedule's section entries against the date of loss (an addition after
     the loss never counted, several never added blindly, a theft reads Burglary), another
     section's excess never printed for this loss, an edited SI table never overridden
  L  statement: an unnamed maker is not a client-facing note
  M  other report families unchanged (Engineering render, party resolution, the guard)
Zero network / provider calls.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
from tools import _report_quality_fixture as FX  # noqa: E402

TMP = Path(FX.tmpdir("fire_final_format_"))
FX.offline(str(TMP))
from backend.api import report as R  # noqa: E402
from backend.rag import fire_evidence as FE, narrative_guard as NG  # noqa: E402
from backend.rag import party_resolver as PR, policy_particulars as PP  # noqa: E402
from backend.rag import repo_narrative as RN, statement_fidelity as SF  # noqa: E402

CHECKS, FAILS = 0, []
MM = 72 / 25.4


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def section(title, fn):
    print("\n" + title)
    try:
        fn()
    except Exception as e:                          # a crash is a failure, never a pass
        import traceback
        traceback.print_exc()
        ok(False, "%s crashed: %s: %s" % (title, type(e).__name__, e))


def model(prov_over=None, drop=(), report_over=None, **over):
    f = copy.deepcopy(FX.FIRE_FIELDS)
    for k in drop:
        f.pop(k, None)
    f.update(over)
    p = copy.deepcopy(FX.FIRE_PROV)
    p.update(prov_over or {})
    rep = {"raw_fields": R._apply_fmt(f), "field_provenance": p}
    rep.update(report_over or {})
    return R.compose_fire_ila(rep)


def sec(m, key):
    return next((s for s in m["sections"] if s and s.get("key") == key), None)


def rows(m, key):
    return {r["label"]: r for r in sec(m, key)["rows"]}


def findings(m):
    return json.loads(m["values"].get(FE.FINDINGS_KEY) or "[]")


# The user's DECLARATION, verbatim (2026-10-22 instruction).
DECLARATION = (
    "We hereby declare that the claims undertaken by “M/s AKG Insurance Surveyors & Loss Assessors Pvt. "
    "Ltd.” are managed in compliance with the Regulation as amended by the Authority. We confirm that all "
    "core activities pertaining to claims management including physical survey and loss assessment are "
    "managed by authorized Surveyors and Loss Assessors, duly licensed by IRDAI. However, where necessary, "
    "relevant expertise and/or resources are engaged by the entity to manage professional delivery of "
    "services as per the duties and responsibilities of SLA, laid down by the Regulator.",
    "This report is issued without prejudice and is subject to terms and condition of the subject policy "
    "of Insurance issued to and held by the Insured and reserving our rights to alter/amend unintended "
    "error, if any.")
STATUS_STD = ("We have shared our List of preliminary required documents (LOR) with the insured vide email "
              "dated {date} and the same are yet to be submitted by the insured.")


# ═══ A / B document-led narration and comparisons ════════════════════════════
def a_b():
    led = ["As per JIR, nine modules were damaged.", "The meeting minutes state that the panels were removed.",
           "The joint inspection report records a bent structure.", "As per the claim form the loss occurred.",
           "According to the documents, the structure was bent.", "A claim document states that the controller failed.",
           "The annexure records the location.", "As recorded in the joint inspection report, the box was bent."]
    natural = ["As informed by the beneficiary's representative, on 22-05-2026 heavy rainfall occurred.",
               "The insured reported that all nine modules were damaged.",
               "A police report was lodged and a panchanama was drawn up on 23-05-2026.",
               "During our inspection, the supporting structure was found in an incomplete condition.",
               "The risk location was printed in the policy schedules as 'As per annexure'."]
    ok(all(FE._DOC_LED_RE.search(s) for s in led), "A document-led sentences are recognised (incl. 'as recorded in')")
    ok(not any(FE._DOC_LED_RE.search(s) for s in natural),
       "A natural attribution, a procedural act and a quoted policy wording are not document-led")
    cmp_ = ["One document states nine modules whereas another states eight.",
            "The incident date remains inconsistent between these records.",
            "The available claim records differ on the date.",
            "The joint inspection report and minutes have unreliable transcriptions, so we cannot state it."]
    ok(all(FE._DOC_COMPARE_RE.search(s) for s in cmp_), "B document comparisons are recognised")

    def chk(nature):
        return {f["code"]: f["severity"] for f in FE.check([{"key": "nature", "paras": [nature]}], [], {}, pkg={})}
    one = chk("As per JIR, nine modules were damaged. The structure was bent.")
    two = chk("As per JIR, nine modules were damaged. The meeting minutes state that the structure was bent.")
    three = chk("The incident date remains inconsistent between these records.")
    ok(one.get("DOCUMENT_REFERENCE") == "minor" and "ROUTINE_DOCUMENT_ATTRIBUTION" not in one,
       "A one document-led sentence: a MINOR review item (it may be the indispensable one)")
    ok(two.get("ROUTINE_DOCUMENT_ATTRIBUTION") == "major", "A routine document-led prose: MAJOR (blocks FINAL)")
    ok(three.get("DOCUMENT_COMPARISON_LEAKAGE") == "major", "B a comparison of records: MAJOR")
    # the composer's own place purview states both readings without naming documents
    inc = json.dumps([{"document": "jir.pdf", "doc_type": "JIR", "pages": "1",
                       "value": "Qzz Godown, Plot 44, Qzz Nagar, Faridabad"}])
    pur = " ".join(sec(model(_incident_locations=inc), "purview")["subsections"][2]["paras"])
    ok("Qzz Godown" in pur and "requires confirmation" in pur and not FE._DOC_LED_RE.search(pur)
       and not re.search(r"claim documents|case record|joint inspection report", pur),
       "A the place purview states both readings in plain words: %r" % pur[-200:])
    p = RN._p_fire_circumstances("F", "Fire")
    ok("never the structure of the prose" in p and "As per" in p and "the insured reported" in p,
       "A the Fire prompts forbid document-led prose and ask for natural attribution")


# ═══ C / D repetition and the observation count ═════════════════════════════
A_PT = ("• Upon inspection, the solar module supporting structure was observed in an incomplete condition, "
        "with structural members exposed. The beneficiary reported bending/damage to the structure. The extent "
        "of structural damage, repairability and replacement requirements remain subject to technical verification.")
B_PT = ("• On inspection of the solar module-mounting structure, the installation was observed in an incomplete "
        "condition, with the supporting framework and associated structural members exposed. The beneficiary "
        "reported bending and damage to the structure during the incident. The extent of deformation, "
        "repairability and requirement for replacement of individual structural members remain subject to "
        "detailed technical verification.")


def c_d():
    out, recs = NG.drop_repeats("\n".join([A_PT, B_PT, "• The pump controller could not be inspected."]), [],
                                "fire_observations", [])
    ok(B_PT in out and A_PT not in out and len(recs) == 1 and recs[0]["reason"].startswith(NG.REPEAT_TAG),
       "C two points describing the same structure in other words: the fuller one stays")
    nat = ("The spare parts stock in the first-floor store was burnt, the roof sheets above it collapsed and the "
           "workshop walls carried heavy soot.")
    sp = []
    NG.drop_repeats(nat, [], "fire_nature_extent", sp)
    out2, _ = NG.drop_repeats("• We observed that the spare parts stock in the first-floor store was burnt.\n"
                              "• The roof sheets require replacement.", [], "fire_observations", sp)
    ok("We observed that the spare parts stock" in out2,
       "C our observation of a fact another section states is a different finding (status kept)")
    neg_a = "The supporting structure at the pump installation site in the village was damaged by the storm."
    neg_b = "The supporting structure at the pump installation site in the village was not damaged by the storm."
    out3, _ = NG.drop_repeats(neg_a + "\n" + neg_b, [], "fire_observations", [])
    ok(neg_a in out3 and neg_b in out3, "C a negated point is never a repeat of the affirmative one")
    out4, _ = NG.drop_repeats("\n".join([A_PT, B_PT]), [], "ila_occurrence")
    ok(A_PT in out4 and B_PT in out4, "C outside the Fire ILA the semantic rule does not run (other families unchanged)")
    p = RN._p_fire_observations("F", "Fire")
    ok("5-7" in p and "up to 10" in p and RN._OBS_COUNT_RULE in p and "never a quota" in p,
       "D the Fire guide (normally 5-7, up to 10) reaches the model beside the shared rule")
    ok("5-7" not in RN._p_ila_occurrence("F", "Solar"), "D the Engineering prompt keeps its own rule")
    ten = "\n".join("- Distinct finding number %d about component %s of the installation." % (i, chr(65 + i))
                    for i in range(10))
    m = model(fire_observations=ten, prov_over={"fire_observations": {"source": "fire_narrative"}})
    ok(len([x for x in sec(m, "observations")["items"] if "Distinct finding" in x]) == 10,
       "D ten distinct model points all print (no deterministic cap)")


# ═══ E insurer office ═══════════════════════════════════════════════════════
MAIL = ("From: Qzz Claims Officer/Delhi HUB/Claims <officer@qzzinsure.example>\nSent: Tuesday, October 13, 2026 10:56 AM\n"
        "To: Surveyor <s@akg.example>\nSubject: Claim 123\nDear Sir,\nWe hereby appoint you to carry out the survey.\n"
        "Caringly Yours,\nQzz Officer\nSenior Executive - Commercial Claims\nQzz General Insurance Limited\n"
        "Block No. 4, 7th Floor, Qzz Tower – 15,\nShivaji Marg, New Delhi – 110015\nEmail: officer@qzzinsure.example\n")
AKG_SIG = ("From: Our Director\nSent: 13 October 2026\nWarm Regards,\nAKG Insurance Surveyor and Loss Assessors Pvt. "
           "Ltd.\nISO 9001:2015 Certified Company\nCorporate Office: 14 A, Factory Road, C Block Basement, Ring Road, "
           "New Delhi - 110029\n")
POLICY = ("Qzz General Insurance Limited\nRegistered and Head Office: Qzz House, Airport Road, Pune - 411006\n"
          "Policy issuing office and Correspondence address for communication:\nQzz General Insurance Limited, 2F-09, "
          "Second Floor, Qzz Galleria, Sector 48, Sohna Road, Gurgaon - 122002\n")


def _resolve(texts, fire=True, docs=None):
    repo = {"documents": docs or {d: {"doc_type": "GENERAL", "fields": {}} for d in texts}}
    f = {"insurer": "Qzz General Insurance Limited", "insured": "M/s. Qzz Traders Pvt. Ltd.\nPlot 1, Qzz Road, "
         "Faridabad 121004", "policy_no": "P-1", "location_of_loss": "Qzz Village, Beed"}
    p = {k: {"source": "website_api"} for k in f}
    PR.apply(f, p, repo, {"insurer": "Qzz General Insurance Limited", "insured": f["insured"]}, texts, fire=fire)
    return f, p


def e():
    f, p = _resolve({"mail.pdf": AKG_SIG + MAIL, "policy.pdf": POLICY})
    ok(f["insurer"].endswith("Shivaji Marg, New Delhi – 110015") and "Factory Road" not in f["insurer"],
       "E the appointing mail's signature office is the addressee: %r" % f["insurer"])
    ok((p.get("insurer_address") or {}).get("basis", {}).get("address_type") == "appointment"
       and p["insurer_address"]["basis"]["source_document"] == "mail.pdf",
       "E the selected address and its source are stored internally")
    # the policy read extracts the insurer's issuing office (as the pipeline does)
    pol_doc = {"policy.pdf": {"doc_type": "POLICY", "fields": {
        "policy_no": "P-1", "insurer": "Qzz General Insurance Limited\n2F-09, Second Floor, Qzz Galleria, "
                                       "Sector 48, Sohna Road, Gurgaon - 122002"}}}
    f2, _ = _resolve({"policy.pdf": POLICY}, docs=pol_doc)
    ok("Sohna Road" in f2["insurer"] and "Pune" not in f2["insurer"],
       "E no appointment mail: the policy's issuing office, never the registered office: %r" % f2["insurer"])
    f2b, _ = _resolve({"policy.pdf": POLICY, "mail.pdf": MAIL}, docs=dict(pol_doc, **{
        "mail.pdf": {"doc_type": "GENERAL", "fields": {}}}))
    ok(f2b["insurer"].endswith("Shivaji Marg, New Delhi – 110015"),
       "E the appointing office outranks the policy's issuing office (the office handling this claim)")
    f3, _ = _resolve({"akg.pdf": AKG_SIG})
    ok("Factory Road" not in f3["insurer"], "E the surveyor's own office is never the insurer's")
    other = MAIL.replace("Block No. 4, 7th Floor, Qzz Tower – 15,\nShivaji Marg, New Delhi – 110015",
                         "6th Floor, Qzz Place, Boring Road\nPatna – 800001")
    f4, _ = _resolve({"mail1.pdf": MAIL, "mail2.pdf": other})
    ok(f4["insurer"].strip() == "Qzz General Insurance Limited" and "INSURER_ADDRESS_CONFLICT" in f4.get("_fact_conflicts", ""),
       "E two appointing offices that differ: no guess, a conflict for the surveyor")
    m = model(insurer="Qzz General Insurance Limited")
    ok(m["page1"]["insurer_lines"] == ["Qzz General Insurance Limited", R.FIRE_USER_FILL],
       "E no established office: the red slot under the name on page 1")
    pol = rows(m, "policy_particulars")["INSURER"]["value"]
    ok(pol == "\n".join(m["page1"]["insurer_lines"]), "E page 1 and Policy Particulars print the same insurer lines")
    m2 = model()
    ok(rows(m2, "policy_particulars")["INSURER"]["value"] == "\n".join(m2["page1"]["insurer_lines"])
       and "Barakhamba Road" in "\n".join(m2["page1"]["insurer_lines"]),
       "E a resolved address prints identically on page 1 and in Policy Particulars")
    ok(any(x["code"] == "UNRESOLVED_REPORT_PLACEHOLDER" and x["section"] == "policy_particulars"
           for x in findings(m)), "E a missing insurer address blocks FINAL until completed")
    f5, _ = _resolve({"mail.pdf": MAIL}, fire=False)
    ok("Shivaji Marg" not in f5["insurer"], "E other report families: no appointment tier (unchanged)")


# ═══ F LOSS CLAIMED ═══════════════════════════════════════════════════════════
def f_():
    from backend.api.case_api import _map_api_to_report_fields
    mapped = _map_api_to_report_fields({"estimatedLoss": "171395", "insurerName": "Qzz General Insurance Limited"})
    ok(mapped.get("md_intimated_loss") == "171,395.00", "F case_api maps estimatedLoss to md_intimated_loss")
    m = model(md_intimated_loss=mapped["md_intimated_loss"], claim_bill_amount="2,00,000",
              prov_over={"claim_bill_amount": {"source": "repo:bill.pdf"}})
    c = {k: v["value"] for k, v in rows(m, "claim_details").items()}
    ok(c["LOSS CLAIMED"] == "Rs. 1,71,395", "F LOSS CLAIMED prints the case record's estimated loss exactly")
    ok("2,00,000" not in c["LOSS CLAIMED"] and any(e["field"].startswith("Formal claim (retained")
                                                  for e in m["provenance"]),
       "F a document's claim figure never replaces it (kept in its own field / provenance)")
    m2 = model(md_intimated_loss="99,99,999", prov_over={"md_intimated_loss": {"source": "repo:ocr.pdf"}})
    ok(rows(m2, "claim_details")["LOSS CLAIMED"]["value"] == R.FIRE_USER_FILL,
       "F an OCR / document estimate is never the case record's: the red slot")
    m3 = model(drop=("md_intimated_loss",))
    ok(rows(m3, "claim_details")["LOSS CLAIMED"]["value"] == R.FIRE_USER_FILL
       and any(x["code"] == "UNRESOLVED_REPORT_PLACEHOLDER" and x["section"] == "claim_details"
               for x in findings(m3)), "F no estimate: flagged for review, no invented amount")
    ov = json.dumps({"md_intimated_loss": {"value": "1,80,000", "api_value": "10,40,00,000", "basis": "insurer mail",
                                           "by": "QA", "at": "2026-10-22T10:00:00"}})
    ok(rows(model(_api_display_overrides=ov), "claim_details")["LOSS CLAIMED"]["value"] == "Rs. 1,80,000",
       "F only an attributed override record prints another value")
    ok(R._FIRE_KEY_ROW.get("md_intimated_loss") == ("claim_details", "LOSS CLAIMED"),
       "F the Builder's Loss Claimed field is the case record's estimate")


# ═══ G STATUS ═════════════════════════════════════════════════════════════════
def g():
    ok(R.FIRE_LOR_STATUS == STATUS_STD, "G the standard sentence is exactly the instructed wording")
    st = " ".join(sec(model(), "status")["paras"])
    ok(st == STATUS_STD.format(date="[To Be Filled By User]"), "G no LOR date: the red slot, nothing added: %r" % st)
    st2 = " ".join(sec(model(lor_date="07 Oct 2026"), "status")["paras"])
    ok(st2 == STATUS_STD.format(date="07-10-2026"), "G the LOR date on record fills the slot")
    from frontend.views.report import schema as SCH
    fin = dict(SCH.fire_field_sections()["5. FINAL DETAILS"])
    ok("lor_date" in fin and "fire_status" in fin, "G the Builder exposes the LOR date as its own field")
    m = model(documents_collected="• Claim form\n• Stock register",
              prov_over={"documents_collected": {"source": "repo:mail.pdf"}})
    rv = [x for x in findings(m) if x["code"] == "STATUS_TEMPLATE_REVIEW"]
    ok(rv and rv[0]["severity"] == "major" and "Claim form" in rv[0]["detail"],
       "G documents recorded as collected contradict 'yet to be submitted': a MAJOR review item")
    ok(" ".join(sec(m, "status")["paras"]) == STATUS_STD.format(date="[To Be Filled By User]"),
       "G ... and nothing is added to the printed STATUS")
    m2 = model(fire_status="The insured has submitted the claim form; the stock register is awaited.",
               documents_collected="• Claim form", prov_over={"fire_status": {"source": "manual"},
                                                              "documents_collected": {"source": "repo:mail.pdf"}})
    ok(not any(x["code"] == "STATUS_TEMPLATE_REVIEW" for x in findings(m2)),
       "G the surveyor's own STATUS wording stands (no template warning)")


# ═══ H DECLARATION / I numbering ═════════════════════════════════════════════
def h_i():
    ok(tuple(R.FIRE_DECLARATION) == DECLARATION, "H the declaration is the instructed text, two paragraphs")
    m = model(report_over={"custom_sections": [{"id": "x1", "name": "Additional notes",
                                                  "rows": [{"label": "Note", "value": "Site visited twice."}]}],
                           "hidden_sections": ["5. FINAL DETAILS"]})
    keys = [s["key"] for s in m["sections"]]
    ok(keys[-1] == "declaration" and sec(m, "declaration")["paras"] == list(DECLARATION),
       "H DECLARATION closes the body, after an added section; hiding FINAL DETAILS never removes it: %s" % keys)
    m2 = model()
    keys2 = [s["key"] for s in m2["sections"]]
    ok(keys2[-2:] == ["status", "declaration"], "H STATUS then DECLARATION")
    ok(sec(m2, "declaration")["title"] == "DECLARATION:", "H the heading, exactly 'DECLARATION:'")
    nums = [x["num"] for x in sec(m2, "purview")["subsections"]]
    ok(nums == ["i.", "ii.", "iii.", "iv.", "v.", "vi."], "I purview points are numbered in sequence: %s" % nums)
    m3 = model(report_over={"custom_fields": {"4. POLICY PURVIEW": [{"key": "c1", "label": "Average", "value": "Not applied"}]}})
    nums3 = [x["num"] for x in sec(m3, "purview")["subsections"]]
    ok(nums3 == ["i.", "ii.", "iii.", "iv.", "v.", "vi.", "vii."] and len(set(nums3)) == len(nums3),
       "I an added purview point continues the sequence, no duplicate: %s" % nums3)
    titles = [s["title"] for s in m2["sections"]]
    ok(len(titles) == len(set(titles)), "I no section heading repeats")


# ═══ J photographs ══════════════════════════════════════════════════════════
SIZES = [(1600, 1200), (1200, 1600), (1000, 1000), (2000, 800), (900, 1600), (1600, 900)]


def photos(n):
    from PIL import Image, ImageDraw
    out = []
    for i in range(n):
        w, h = SIZES[i % len(SIZES)]
        p = TMP / "photos" / ("P%02d_%dx%d.jpg" % (i + 1, w, h))
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            im = Image.new("RGB", (w, h), (80 + 25 * (i % 6), 140, 210 - 20 * (i % 6)))
            d = ImageDraw.Draw(im)
            d.rectangle([0, 0, w - 1, h - 1], outline=(255, 0, 0), width=10)
            im.save(p, "JPEG", quality=80)
        out.append(str(p))
    return out


def render(n, p1=False, tag=""):
    ph = photos(n + (1 if p1 else 0))
    f = copy.deepcopy(FX.FIRE_FIELDS)
    for k, v in FX.FIRE_NARRATIVE.items():
        f[k] = v if isinstance(v, str) else json.dumps(v)
    rep = {"department": "Fire", "report_type": "ILA", "sub_type": "Fire", "case_id": "FMT",
           "raw_fields": R._apply_fmt(f), "field_provenance": copy.deepcopy(FX.FIRE_PROV), "photo_paths": ph,
           "header_overrides": {"page1_photo": ph[0]} if p1 else {}, "sections": {}}
    d = Path(R._render_docx(copy.deepcopy(rep), "FMT"))
    p = Path(R._render_pdf(copy.deepcopy(rep), "FMT"))
    dd, pp = TMP / ("%s.docx" % tag), TMP / ("%s.pdf" % tag)
    d.replace(dd)
    p.replace(pp)
    return dd, pp, ph


def word_pdf(docx):
    if os.getenv("FIRE_FORMAT_WORD", "1") == "0":
        return None
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return None
    out = Path(docx).with_suffix(".word.pdf")
    pythoncom.CoInitialize()
    try:
        w = win32com.client.DispatchEx("Word.Application")
    except Exception:
        return None
    try:
        w.Visible = False
        w.DisplayAlerts = 0
        d = w.Documents.Open(str(Path(docx).resolve()), ReadOnly=True, AddToRecentFiles=False)
        d.SaveAs2(str(out.resolve()), FileFormat=17)
        d.Close(False)
    finally:
        w.Quit()
    return out


def photo_rects(pdf):
    """Per page: the photographs' rectangles (mm) -- never the banners, the logo or the stamp."""
    import fitz
    pages = []
    with fitz.open(str(pdf)) as doc:
        for pg in doc:
            rs = []
            for im in pg.get_images(full=True):
                for r in pg.get_image_rects(im[0]):
                    x0, y0, x1, y1 = (v / MM for v in r)
                    if (x1 - x0) > 205 or (x1 - x0) < 35:       # a banner / a logo / the stamp
                        continue
                    rs.append((x0, y0, x1, y1))
            pages.append({"rects": rs, "text": pg.get_text()})
    return pages


def docx_photo_tables(path):
    """Every photo table: the grids (2 columns, drawings) and the page-1 frame (ONE cell of
    exact height -- empty or holding the chosen photo)."""
    from docx import Document
    from docx.oxml.ns import qn
    out = []
    for t in Document(str(path)).tables:
        drw = [x for x in t._tbl.iter(qn("w:drawing"))]
        rows_ = t.rows
        heights = [int(h.get(qn("w:val"))) for r in rows_ if r._tr.trPr is not None
                   for h in r._tr.trPr.findall(qn("w:trHeight")) if h.get(qn("w:hRule")) == "exact"]
        frame = len(t.columns) == 1 and len(rows_) == 1 and len(heights) == 1
        if not drw and not frame:
            continue
        lay = t._tbl.tblPr.find(qn("w:tblLayout"))
        cells = [c for r in rows_ for c in r._tr.iter(qn("w:tc"))]
        out.append({"cols": len(t.columns), "rows": len(rows_), "drawings": len(drw),
                    "cant_split": all(r._tr.trPr is not None and r._tr.trPr.find(qn("w:cantSplit")) is not None
                                      for r in rows_),
                    "exact": all(any(h.get(qn("w:hRule")) == "exact" for h in r._tr.trPr.findall(qn("w:trHeight")))
                                 for r in rows_ if r._tr.trPr is not None),
                    "heights_mm": [round(h / 1440 * 25.4, 1) for h in heights],
                    "grid_mm": [round(int(g.get(qn("w:w"))) / 1440 * 25.4, 1)
                                for g in t._tbl.tblGrid.findall(qn("w:gridCol"))],
                    "fixed": lay is not None and lay.get(qn("w:type")) == "fixed",
                    "text": "".join(x.text or "" for x in t._tbl.iter(qn("w:t"))),
                    "paras": [len(list(c.iter(qn("w:p")))) for c in cells],
                    "extents": [(int(e.get("cx")), int(e.get("cy"))) for e in t._tbl.iter(
                        "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}extent")]})
    return out


def p1_frame(pdf):
    """Page 1: the bounding box (mm) of the page-1 photograph frame's borders, or None."""
    import fitz
    with fitz.open(str(pdf)) as doc:
        pg = doc[0]
        # the frame's own tall border segments (Word draws each side apart, ReportLab a box);
        # the identification block's borders are short
        rs = [d["rect"] for d in pg.get_drawings() if d["rect"].height / MM >= R.FIRE_P1_PHOTO_MIN_MM - 2]
    if not rs:
        return None
    return tuple(round(v / MM, 1) for v in (min(r.x0 for r in rs), min(r.y0 for r in rs),
                                            max(r.x1 for r in rs), max(r.y1 for r in rs)))


def order_ok(pages):
    txt = "\n".join(p["text"] for p in pages)
    lines = [ln.strip() for ln in txt.split("\n")]
    pos = {k: next((i for i, ln in enumerate(lines) if ln == k), -1)
           for k in ("STATUS", "DECLARATION:", "PHOTOGRAPHS")}
    sign = next((i for i, ln in enumerate(lines) if ln.startswith("Issued Without Prejudice")), -1)
    return pos, sign


def j():
    from PIL import Image
    ratio = {}
    slot_w = (210 - 2 * 10 * R.REPORT_MARGIN_CM) / 2           # half the content width (93 mm)
    for n, p1 in ((0, False), (0, True), (1, False), (2, False), (3, False), (4, True), (5, False),
                  (8, True), (9, False), (12, True)):
        tag = "n%02d%s" % (n, "_p1" if p1 else "")
        dx, pdf, ph = render(n, p1, tag)
        for x in ph:
            with Image.open(x) as im:
                ratio[x] = im.size[0] / im.size[1]
        grid_photos = ph[1:] if p1 else ph
        last_n = len(grid_photos) % 4 or 4
        alone = bool(grid_photos) and not R.fire_signoff_with_grid(last_n)
        tabs = docx_photo_tables(dx)
        grid_tabs = [t for t in tabs if t["cols"] == 2]
        p1_tabs = [t for t in tabs if t["cols"] == 1]
        ok(sum(t["drawings"] for t in grid_tabs) == len(grid_photos)
           and all(t["drawings"] <= 4 and t["rows"] <= 2 for t in grid_tabs)
           and len(grid_tabs) == (len(grid_photos) + 3) // 4,
           "J %s DOCX: one 2-column table per page of photos, at most 2 x 2, every photo once" % tag)
        ok(all(t["cant_split"] and t["exact"] for t in tabs),
           "J %s DOCX: photo rows are exact-height and never split" % tag)
        # four EQUAL slots of the full page geometry: half the content width, FIRE_PHOTO_ROW_MM high
        ok(all(t["fixed"] and all(abs(g - slot_w) < 0.2 for g in t["grid_mm"]) and len(t["grid_mm"]) == 2
               and all(abs(h - R.FIRE_PHOTO_ROW_MM) < 0.2 for h in t["heights_mm"]) for t in grid_tabs)
           and R.FIRE_PHOTO_ROW_MM >= 115 and 2 * R.FIRE_PHOTO_ROW_MM + R.FIRE_PHOTO_HEAD_MM <= R.FIRE_PHOTO_BODY_MM,
           "J %s DOCX: every grid cell %.0f x %.0f mm (equal, the largest the page body takes): %s" % (
               tag, slot_w, R.FIRE_PHOTO_ROW_MM, [(t["grid_mm"], t["heights_mm"]) for t in grid_tabs]))
        # the page-1 photograph FRAME on every report: a fixed-width cell of exact height,
        # holding the chosen photo or nothing (no icon, no placeholder text) -- a picture
        # inserted there in Word fits the cell
        ok(len(p1_tabs) == 1 and p1_tabs[0]["drawings"] == (1 if p1 else 0) and p1_tabs[0]["fixed"]
           and p1_tabs[0]["heights_mm"][0] >= R.FIRE_P1_PHOTO_MIN_MM and not p1_tabs[0]["text"].strip()
           and p1_tabs[0]["paras"] == [1] and abs(p1_tabs[0]["grid_mm"][0] - 2 * slot_w) < 0.2,
           "J %s DOCX: the page-1 photograph frame, %s: %s" % (
               tag, "holding the chosen photo" if p1 else "empty", p1_tabs))
        # contain-fit: the drawing's own extent keeps the photo's aspect ratio
        exts = [e for t in tabs for e in t["extents"]]
        want = ([ratio[ph[0]]] if p1 else []) + [ratio[x] for x in grid_photos]
        ok(len(exts) == len(want) and all(abs((cx / cy) / r - 1) < 0.02 for (cx, cy), r in zip(exts, want)),
           "J %s DOCX: every photo keeps its aspect ratio (no stretching)" % tag)
        for label, path in (("PDF", pdf), ("Word", word_pdf(dx))):
            if path is None:
                continue
            pages = photo_rects(path)
            p1_imgs = pages[0]["rects"]
            later = [p["rects"] for p in pages[1:]]
            ok(len(p1_imgs) == (1 if p1 else 0) and all(r[3] < 262 for r in p1_imgs),
               "J %s %s: the page-1 photo is on page 1, above the footer (%s)" % (tag, label, p1_imgs))
            fr = p1_frame(path)
            ok(fr is not None and fr[2] - fr[0] >= 180 and fr[3] - fr[1] >= R.FIRE_P1_PHOTO_MIN_MM and fr[3] < 263
               and all(fr[0] - 0.5 <= r[0] and r[2] <= fr[2] + 0.5 and fr[1] <= r[1] and r[3] <= fr[3] for r in p1_imgs),
               "J %s %s: the bordered page-1 frame under POLICY TYPE & NO., inside the margins, above the footer"
               "%s: %s" % (tag, label, " (the photo inside it)" if p1 else "", fr))
            ok(all(len(r) <= 4 for r in later) and sum(len(r) for r in later) == len(grid_photos),
               "J %s %s: at most four photographs per page, every photo printed once" % (tag, label))
            # print order and aspect: row by row (a row's photos share their centre line), left to right
            got = [(r[2] - r[0]) / (r[3] - r[1]) for pg in later
                   for r in sorted(pg, key=lambda q: (round((q[1] + q[3]) / 2), q[0]))]
            exp = [ratio[x] for x in grid_photos]
            ok(len(got) == len(exp) and all(abs(a / b - 1) < 0.03 for a, b in zip(got, exp)),
               "J %s %s: photos print in order, each keeping its aspect ratio" % (tag, label))
            ok(all(r[2] - r[0] <= slot_w + 0.5 and r[3] - r[1] <= R.FIRE_PHOTO_ROW_MM + 0.5 for pg in later for r in pg),
               "J %s %s: every photo inside its slot (contain-fit)" % (tag, label))
            # enlarged: a photo fills its slot along its binding dimension (never the old 88 mm slot)
            fill = R.FIRE_PHOTO_PAD_MM * 2 + 1.5
            ok(all((r[2] - r[0]) >= slot_w - fill or (r[3] - r[1]) >= R.FIRE_PHOTO_ROW_MM - fill
                   for pg in later for r in pg),
               "J %s %s: every grid photo fills its slot's width or height" % (tag, label))
            pos, sign = order_ok(pages)
            ok(pos["STATUS"] < pos["DECLARATION:"] and (pos["PHOTOGRAPHS"] == -1 if not grid_photos
                                                       else pos["DECLARATION:"] < pos["PHOTOGRAPHS"] < sign)
               and sign > pos["DECLARATION:"],
               "J %s %s: STATUS < DECLARATION < PHOTOGRAPHS < sign-off %s %s" % (tag, label, pos, sign))
            last = pages[-1]
            if alone:
                # a full last grid fills its page: the sign-off opens the final page, below the
                # running header only -- the photographs end on the page before, whole
                ok("Issued Without Prejudice" in last["text"] and not last["rects"]
                   and "PHOTOGRAPHS" not in last["text"] and "DECLARATION" not in last["text"]
                   and len(pages[-2]["rects"]) == last_n,
                   "J %s %s: after a full last grid the sign-off opens the final page" % (tag, label))
            else:
                ok("Issued Without Prejudice" in last["text"] and (last["rects"] or "This report is issued without "
                                                                     "prejudice" in last["text"].replace("\n", " ")),
                   "J %s %s: the sign-off shares its page with the last photographs / the DECLARATION's close"
                   % (tag, label))
            ok(all(len(p["text"].strip()) > 20 or p["rects"] for p in pages), "J %s %s: no blank page" % (tag, label))
            if label == "Word":
                # the two engines wrap body text slightly differently (and a short table now
                # moves whole in both), so the TEXT pages may differ by one; the photo pages --
                # what the 2 x 2 slot geometry decides -- must be identical
                grid = lambda pgs: [len(p["rects"]) for p in pgs[1:] if p["rects"]]
                ok(grid(pages) == grid(photo_rects(pdf)) and len(pages) - len(grid(pages)) >= 2,
                   "J %s: Word and ReportLab lay the photo pages out alike (%s)" % (tag, grid(pages)))


# ═══ K policy ═════════════════════════════════════════════════════════════════
SCHED = [{"coverage": "Fire", "description": "Fire and Allied Perils", "amount": 100000000, "figure": "10,00,00,000",
          "effective_date": "", "entry_role": "base_schedule_entry", "location_reference": False, "page": 2},
         {"coverage": "Fire", "description": "Fire -Effective date 08 May 2026 (Risk location as per annexure)",
          "amount": 5000000, "figure": "50,00,000", "effective_date": "08 May 2026",
          "entry_role": "dated_schedule_entry", "location_reference": True, "page": 2},
         {"coverage": "Burglary", "description": "Burglary", "amount": 2000000, "figure": "20,00,000",
          "effective_date": "", "entry_role": "base_schedule_entry", "location_reference": False, "page": 2},
         {"coverage": "Burglary", "description": "Burglary -Effective date 08 May 2026", "amount": 100000,
          "figure": "1,00,000", "effective_date": "08 May 2026", "entry_role": "dated_schedule_entry",
          "location_reference": True, "page": 2}]


def k():
    s = PP.fire_schedule_summary({"coverage_schedule": SCHED}, "22-05-2026")
    ok(s["total"] == 105000000 and s["rows"][1]["in_force"], "K an addition in force on the date of loss is counted")
    s2 = PP.fire_schedule_summary({"coverage_schedule": SCHED}, "01-05-2026")
    ok(s2["total"] == 100000000 and not s2["rows"][1]["in_force"], "K an addition dated after the loss is never counted")
    two = SCHED[:2] + [dict(SCHED[1], effective_date="09 June 2026", amount=7, figure="7")]
    ok(PP.fire_schedule_summary({"coverage_schedule": two}, "30-06-2026")["total"] is None,
       "K several additions in force are never added blindly")
    ok(PP.fire_schedule_summary({"coverage_schedule": SCHED}, "22-05-2026", "Burglary")["total"] == 2100000,
       "K a theft reads the Burglary section, never the Fire figures")
    pp = {"primary": {"coverage_schedule": SCHED, "total_si": None, "items": [], "excess": [],
                      "recorded_excess": [
                          {"condition": "Excess of INR 5,000 for each claim", "page": 7, "section_hint": ""},
                          {"condition": "ing transmission lines , Excess 10% of the claim amount subject to a minimum "
                                        "of Rs.10000/-", "page": 8, "section_hint": "Burglary"},
                          {"condition": "Section 10 a: Public Liability -Excess :0.5% of limit of indemnity",
                           "page": 8, "section_hint": "Public Liability"}]}}
    m = model(policy_particulars=json.dumps(pp), fire_excess_rows="[]", fire_si_rows="[]", date_of_loss="22-05-2026")
    pol = rows(m, "policy_particulars")
    ok(pol["TOTAL SUM INSURED"]["value"] == "Rs. 10,50,00,000" and pol["SUM INSURED"]["table"]["total"] == "Rs. 10,50,00,000",
       "K TOTAL SUM INSURED = base + the addition in force (Fire only)")
    ok("SUM INSURED OF THE AFFECTED LOCATION" in pol and "annexure" in pol["SUM INSURED OF THE AFFECTED LOCATION"]["value"],
       "K the policy's overall figures are never the affected location's own Sum Insured")
    ex = pol["EXCESS"]["value"]
    ok("5,000" in ex and "10%" not in ex and "0.5%" not in ex and "transmission" not in ex,
       "K another section's excess (Burglary, Public Liability) never prints for this loss: %r" % ex)
    ok(any(e["field"].startswith("Excess (recorded; another section") for e in m["provenance"]),
       "K ... it stays in the record")
    refv = "• Fire (sum insured): Rs. 10,00,00,000\n• Public Liability (sum insured): Rs. 40,000"
    m3 = model(policy_particulars=json.dumps(pp), fire_excess_rows="[]", fire_si_rows="[]",
               date_of_loss="22-05-2026", policy_reference_values=refv)
    ok(not any(k_.startswith("RECORDED POLICY VALUES") for k_ in rows(m3, "policy_particulars")),
       "K beside the schedule's own entries the recorded values are never listed again")
    m4 = model(fire_excess_rows="[]", fire_si_rows="[]", policy_reference_values=refv)
    ok(any(k_.startswith("RECORDED POLICY VALUES") for k_ in rows(m4, "policy_particulars")),
       "K ... with no schedule table they still stand in for it, labelled")
    m2 = model(policy_particulars=json.dumps(pp), date_of_loss="22-05-2026",
               prov_over={"fire_si_rows": {"source": "manual"}})
    ok(rows(m2, "policy_particulars")["TOTAL SUM INSURED"]["value"] != "Rs. 10,50,00,000",
       "K an edited Sum Insured table is the surveyor's: never replaced by the schedule reading")
    # 2026-10-23: the total and the open location figure are POLICY PARTICULARS rows (above);
    # the provision paragraph is the ONE standard reserve sentence and repeats neither
    prov_txt = " ".join(sec(m, "provision")["paras"])
    ok(prov_txt == R.FIRE_PROVISION_TEXT.format(amount="Rs. " + R._FIRE_SLOT)
       and "10,50,00,000" not in prov_txt and "annexure" not in prov_txt,
       "K the provision paragraph never repeats the Sum Insured: %r" % prov_txt)
    hint = PP.excess_section_hint("Excess 10% of the claim amount subject to a minimum of Rs.10000/-",
                                  "Special Conditions Section 2: Burglary:- Extension - Theft excluded, Excess 10% "
                                  "of the claim amount subject to a minimum of Rs.10000/- for each claim")
    ok(hint == "Burglary", "K a clause is attributed to the section heading printed before it")
    ok(PP.excess_section_hint("Excess of INR 5,000 for each claim",
                              "Special Exclusions Deductibles - Excess of INR 5,000 for each claim") == "",
       "K a general deductible names no section")


# ═══ N affected items ═════════════════════════════════════════════════════════
def n_():
    from backend.rag import repo_fill as RF
    snap = ROOT / "tools/fixtures/fire_ila_20261022/04936.json"
    if not snap.exists():
        print("  (frozen snapshot absent: skipped)")
        return
    repo = json.loads(snap.read_text(encoding="utf-8"))["repo"]
    src = RF.pick_loss_item_list(copy.deepcopy(repo))[1]
    rows_ = RF._fire_source_item_rows(copy.deepcopy(repo), {RF.AFFECTED_ITEMS_STRUCTURED_KEY: src}, {})
    names = " | ".join(str(r.get("item") or "").lower() for r in rows_)
    ok(not re.search(r"tree|vegetable|mango|crop|roof", names),
       "N a newspaper report of area storm damage never adds trees / crops / roofs to the table: %s" % names)
    ok("controller" in names and "solar" in names and "structure" in names,
       "N the intimated controller and the modules / structure stay: %s" % names)
    other = FE.package(copy.deepcopy(repo), {RF.AFFECTED_ITEMS_STRUCTURED_KEY: src}, {}).get("other_damage") or []
    ok(not any(re.search(r"tree|vegetable|mango|crop|roof", str(r.get("item")), re.I) for r in other),
       "N the cross-check's 'other documents' damage' never lists a newspaper's area damage: %s"
       % [r.get("item") for r in other])
    ok(FE._words("solar panels") == FE._words("Solar modules") and FE._words("control panel") != FE._words("module"),
       "N a solar panel is a solar module in the table cross-check (a control panel stays a panel)")
    from backend.rag import affected_items as AI
    cats = [(r["item"], r["category"]) for r in AI.rows_from_source(rows_)]
    ok(cats[0][1] == "Not physically verified" and all(c == AI.OTHER_GROUP for _, c in cats[1:]),
       "N a row with no verification status never sits under another row's status heading: %s" % cats)
    snap2 = ROOT / "tools/fixtures/fire_ila_20261022/04990.json"
    if snap2.exists():
        repo2 = json.loads(snap2.read_text(encoding="utf-8"))["repo"]
        src2 = RF.pick_loss_item_list(copy.deepcopy(repo2))[1]
        r2 = RF._fire_source_item_rows(copy.deepcopy(repo2), {RF.AFFECTED_ITEMS_STRUCTURED_KEY: src2}, {})
        conds = [r["condition"] for r in r2]
        ok(conds and all("as recorded in" not in c for c in conds) and all(r["condition_sources"] for r in r2)
           and not any(re.search(r"(?:^|; )damaged(?:;|$)", c) for c in conds),
           "N each distinct condition once, plainly; which document records which stays on the row: %s" % conds)


# ═══ O a stale echo of server-derived data never wins ════════════════════════
def o_():
    case = FX.fire_case()
    jir = case["repo"]["documents"]["03-JIR_final scan.pdf"]
    jir["source_roles"] = ["SURVEY_OBSERVATION"]
    jir.setdefault("fields", {})["item_quantities"] = [
        {"item": "Spare parts stock", "quantity": "1", "unit": "lot", "condition": "burnt"},
        {"item": "Roof sheets", "condition": "collapsed"}]
    # the per-field index exactly as doc_repo.build_repo writes it
    case["repo"].setdefault("by_field", {}).setdefault("item_quantities", []).append(
        {"value": jir["fields"]["item_quantities"], "source": "03-JIR_final scan.pdf", "pages": "1",
         "source_roles": jir["source_roles"], "fact_status": "RECORDED_IN_DOCUMENT", "doc_type": "JIR"})
    from backend.rag import repo_fill as RF
    case["fields"][RF.AFFECTED_ITEMS_STRUCTURED_KEY] = "03-JIR_final scan.pdf"   # the prefetch's chosen list
    H = FX.Harness(case, "fmt_echo")
    H.prepare_narrative()
    handed = dict(H.handed())
    fresh_rows, marker = handed.get("fire_item_rows_source"), handed.get("narrative_asset")
    ok(bool(fresh_rows) and bool(marker), "O the hand-over carries the read-time item rows and the narrative marker")
    stale = dict(handed)
    rows_ = json.loads(fresh_rows)
    stale["fire_item_rows_source"] = json.dumps(rows_[:1] + [dict(rows_[0], item="Qzz stale row")])
    stale["narrative_asset"] = "fire-n1:ILA"
    stale["_appointment_evidence"] = "[]"
    rep = H.generate(stale)
    raw, prov_ = rep["raw_fields"], rep["field_provenance"]
    ok(raw.get("fire_item_rows_source") == fresh_rows
       and str((prov_.get("fire_item_rows_source") or {}).get("source") or "") != "manual",
       "O a posted / DB-saved copy of the item evidence is an echo, never a manual edit")
    ok(raw.get("narrative_asset") == marker, "O the narrative's own marker is never replaced by an older echo")
    ok(raw.get("_appointment_evidence") != "[]",
       "O read-time evidence keeps the current reading, never the echo")
    ok(FX.NET["calls"] == 0, "O zero provider / network calls")


# ═══ L statement / M other families ══════════════════════════════════════════
def l_m():
    intro = SF.introduction({}, [])
    ok(intro == "A written statement was obtained, as per which the sequence of loss is quoted as under:",
       "L an unnamed maker is simply not named (no client-facing note)")
    ok(SF.introduction({"speaker_role": "Mother"}, []) == intro,
       "L a kinship word ('Mother') is never printed as the maker's name")
    dev = {"speaker_name": "सुनीता रामराव पाटील", "speaker_role": "Mother",
           "translation_english": "[unclear] - Sunita Ramrao Patil. The plant is in my son's name, Ganesh "
                                  "Sunita Patil."}
    ok(SF.introduction(dev, []).startswith("The written statement of Sunita Ramrao Patil was obtained"),
       "L a source-script name takes the Latin spelling the statement's own English text gives it")
    ok(SF.maker_name_latin({"translation_english": "Sir, I, Qzam Rao, resident of Qzz village."}) == "Qzam Rao",
       "L a salutation before 'I, <name>' does not hide the maker")
    H = FX.Harness(FX.eng_case(), "fmt_eng")
    H.prepare_narrative()
    rep = H.generate(dict(H.handed()))
    dx, pdf = H.render(rep)
    dt, pt = FX.flat(FX.docx_text(dx)), FX.flat(FX.pdf_text(pdf))
    ok("We hereby declare that the claims undertaken" not in dt and "We hereby declare that the claims undertaken"
       not in pt and "fire_ila" not in rep, "M an Engineering ILA prints no Fire declaration")
    ok(FX.NET["calls"] == 0, "M zero provider / network calls")


section("A / B. Document-led narration and comparisons", a_b)
section("C / D. Repetition and the observation count", c_d)
section("E. Insurer office", e)
section("F. LOSS CLAIMED", f_)
section("G. STATUS", g)
section("H / I. DECLARATION and numbering", h_i)
section("J. Photographs (DOCX structure, ReportLab and Word pages)", j)
section("K. Policy Sum Insured and excess", k)
section("N. Affected items (supplementary components)", n_)
section("O. Server-derived evidence vs a stale Builder echo", o_)
section("L / M. Statement intro and other report families", l_m)

print("\nfire ila final format: %d checks, %d failed" % (CHECKS, len(FAILS)))
if FAILS:
    for f in FAILS:
        print("  FAILED:", f)
    sys.exit(1)
