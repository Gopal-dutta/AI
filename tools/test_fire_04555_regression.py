"""Fire ILA integrity regression (the AKG/DL/26-27/04555 failure SHAPE) -- offline.

Synthetic, generic fixtures that reproduce every failure the real Fire pilot showed,
never the real case's storage:

  A  party: an insurer's name line that runs into the next page's header and policy
     wording ("... Limited Page 2 of 4 AGREED BANK CLAUSE ...") never becomes an address
  B  claim number: the one the correspondence pairs with THIS policy ('/'-separated
     public-sector numbers), never the related policy's; "Awaited" only as a display
     fallback, never in front of a sourced value
  C  policy particulars: the primary policy's own printed total (words + digits), its
     schedule items from the table GEOMETRY (accepted only when they add up to that
     total), its grounded deductible clause; a related policy kept separate, its Sum
     Insured never added; a duplicated cover flagged as possible concurrent cover
  D  schedule documents ranked by the schedule facts they carry: a claim summary that
     quotes the policy number never supplies the risk location
  E  the Fire composer: TOTAL SUM INSURED / items / excess / related policy; every
     survey date; an instruction dated AFTER the survey never "caused" it; the
     statement's own author, never the survey contact; a possible electrical source
     never a confirmed short circuit; estimate never "LOSS CLAIMED"; LOR "will be
     shared" never "has been shared"; a population and its subsets one line (33, of
     which 3 + 9, never 45); installed extinguishers / hose reels never damaged
     items; "might have been heat affected" kept as written
  F  renderers: a long AFFECTED ITEMS spanning pages renders (no LayoutError), and the
     PDF and DOCX carry the same text
  G  cost: GET /report/prefetch is a READ -- 50 polls make zero provider calls and
     change nothing on disk, concurrent polls generate nothing, an explicit narrative
     request generates exactly once (also under concurrency), a Fire narrative with a
     legitimately blank key is never regenerated, and the DOCX + PDF of one report
     share ONE narrative
  H  engine: v1 stays the default, v2 is selected only explicitly, /api/health
     reports the mode without a secret, P8 p8.7 / P9 p9.5 / +policy_engine.v2.p9.a87
     unchanged
  Z  zero network / provider calls; no case literal in the production code

    venv\\Scripts\\python.exe tools\\test_fire_04555_regression.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import glob
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

NET = {"net": 0, "provider": 0}


def _boom(*a, **k):
    NET["net"] += 1
    raise RuntimeError("network call attempted in an offline suite")


def _pboom(*a, **k):
    NET["provider"] += 1
    raise RuntimeError("provider call attempted in an offline suite")


import socket  # noqa: E402
socket.socket.connect = _boom
socket.socket.connect_ex = _boom
socket.create_connection = _boom
urllib.request.urlopen = _boom

TMP = Path(tempfile.mkdtemp(prefix="fire04555_reg_"))
for _k, _sub in (("REPORTS_DIR", "reports"), ("UPLOAD_DIR", "uploads"),
                 ("DOC_REPO_DIR", "doc_repo"), ("FIELD_CACHE_DIR", "field_cache"),
                 ("OCR_CACHE_DIR", "ocr_cache")):
    os.environ[_k] = str(TMP / _sub)
os.environ["USE_REPO_PIPELINE"] = "true"
os.environ["LLM_MODE"] = "cloud"
os.environ["CLOUD_LLM_PROVIDER"] = "anthropic"
SECRET = "sk-ant-TEST-SECRET-must-never-appear-0000"
os.environ["ANTHROPIC_API_KEY"] = SECRET
os.environ["OPENAI_API_KEY"] = SECRET + "-oa"
os.environ.pop("POLICY_ENGINE", None)
import backend.env_loader as _EL  # noqa: E402
_EL.load_project_env = lambda *a, **k: None

import httpx  # noqa: E402
httpx.post = httpx.get = _boom
import backend.llm.router as LR  # noqa: E402
LR._cloud_complete = LR._openai_complete = LR._claude_complete = _pboom

from backend.rag import report_text as RT  # noqa: E402
from backend.rag import repo_fill as RF  # noqa: E402
from backend.rag import report_prefetch as RP  # noqa: E402
from backend.rag import policy_particulars as PP  # noqa: E402
from backend.rag import repo_narrative as RN  # noqa: E402
from backend.rag import derived_version as DV  # noqa: E402
from backend.api import report as R  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  ok   " if cond else "  FAIL ") + label)
    if not cond:
        CHECKS[1] += 1


def flat(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


# ═══ fixtures ════════════════════════════════════════════════════════════════
POL_A, POL_B = "900201/11/2026/105", "900201/48/2027/90"
CLM_A, CLM_B = "800014/11/2027/00030015", "800014/48/2027/00030034"
INSURER_NAME = "The Qzz General Insurance Company Limited"
CASE_DIR = TMP / "uploads" / "ZQX_FIRE_REG_A"
CASE_DIR.mkdir(parents=True, exist_ok=True)


def draw_pdf(path, pages):
    """A DIGITAL schedule: every string at its own position (x, y from the top)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=A4)
    _, H = A4
    for page in pages:
        c.setFont("Helvetica", 9)
        for x, y, txt, right in page:
            (c.drawRightString if right else c.drawString)(x, H - y, txt)
        c.showPage()
    c.save()


ITEMS = [("Plant & Machinery,lift,gen.set,painting", "70,00,000"),
         ("Stock of new cars", "4,20,00,000"), ("customer cars", "1,50,00,000"),
         ("AUTO SPARE PARTS CAR", "1,50,00,000"),
         ("Building incl. false ceiling &", "6,50,00,000"),
         ("Furniture, Fixtures & Fittings", "70,00,000"), ("PLATE GLASS", "50,00,000")]
_ys = [77, 150, 161, 171, 192, 213, 224]
page2 = [(59, y, lab, False) for (lab, _), y in zip(ITEMS, _ys)]
page2 += [(428.6, y, amt, True) for (_, amt), y in zip(ITEMS, _ys)]
page2 += [(59, 87, "booth,compressor,SERVER ROOM,AC,", False),
          (59, 98, "COMPUTERS,CAR LIFT,2 POST LIFT,CCTV CAMERA,", False),
          (59, 182, "ACCSS,LIBRICANTS", False), (59, 203, "boundary wall", False),
          # the premium schedule: another column, never Sum Insured
          (43, 263, "TOTAL PREMIUM", False), (200, 263, "1,51,320", True),
          (43, 294, "ADD: SGST", False), (200, 294, "13,619", True),
          (43, 321, "TOTAL AMOUNT", False), (200, 321, "1,78,558", True),
          (35, 408, "Total Sum Insured In Words : Indian Rupees Fifteen Crores Sixty Lakhs Only", False),
          (34, 445, "Excess / Deductible:", False),
          (39, 471, "1. 5% of each claim subjectto minimum of 10000 INR.", False),
          (39, 482, "2. For Terrorism Risk, the excess shall be as per the Clause attached to this policy.", False),
          (44, 525, "1.AGREED BANK CLAUSE", False),
          (44, 635, "8.Exclusions:5.Loss, damage to any electrical machine by short circuiting, arcing", False)]
page1 = [(136, 12, INSURER_NAME, False),
         (73, 55, "QZZ BHARAT LAGHU UDYAM SURAKSHA POLICY POLICY SCHEDULE", False),
         (34, 93, "Policy No : " + POL_A, False),
         (34, 129, "Insured's Name : M/S Q.Z.AUTO SALES P.LTD", False),
         (34, 375, "Period of Insurance : FROM 00:00 ON 14/12/2025 TO MIDNIGHT OF 13/12/2026", False),
         (43, 568, "Risk Description : Motor Vehicle showroom including sales and service", False),
         (46, 586, "Sum Insured : 15,60,00,000", False),
         (501, 722, "Page 1 of 4", False)]
page2.insert(0, (136, 12, INSURER_NAME + " Page 2 of 4", False))
draw_pdf(CASE_DIR / "qz_policy_blus.pdf", [page1, page2])
draw_pdf(CASE_DIR / "qz_policy_glass.pdf", [[
    (136, 12, INSURER_NAME, False), (60, 40, "PLATE GLASS INSURANCE POLICY SCHEDULE", False),
    (34, 70, "Policy No. : " + POL_B, False),
    (34, 90, "Period of Insurance FROM 00:00 ON 21/05/2026 TO MIDNIGHT OF 20/05/2027", False),
    (34, 110, "Total Sum Insured In Words : Indian Rupees Fifty-Five Lakhs Only", False),
    (34, 130, "Value of Glass", False), (428.6, 130, "55,00,000.00", True)]])


def pdf_pages(name):
    import pdfplumber
    with pdfplumber.open(str(CASE_DIR / name)) as pdf:
        return [(i, p.extract_text() or "") for i, p in enumerate(pdf.pages, start=1)]


MAIL = (
    "From: Qzz Claims Sent: Monday, October 5, 2026 6:41 PM Subject: RE: [DEPUTATION] Policy No "
    + POL_A + " Dear Sir, We wish to inform you that as per your instruction survey has been carried "
    "out on 02.10.2026, 03.10.2026 & 04.10.2026 and we are in receipt of some documents. Our ILA & "
    "LOR will be shared soon. From: Qzz Insurer Sent: 01 October 2026 13:21 Subject: Fire claim "
    "claim number " + CLM_A + " Dear sir, kindly depute a surveyor. 1- Bharat Laghu Udyam Suraksha "
    "Claim Number " + CLM_A + " Policy No. " + POL_A + " Policy period From 00:00 On 14/12/2025 To "
    "Midnight of 13/12/2026 Sum Insured Rs.15,60,00,000/- Date of Loss 01/10/2026 Approx 4:30 am. "
    "Nature of Loss Fire Estimated Loss Above ₹10 Crore 2-Plate Glass Claim Number " + CLM_B
    + " Policy No. " + POL_B + " Policy period From 00:00 21/05/2026 to Midnight of 20/05/2027 Sum "
    "Insured Rs.55,00,000/- Date of Loss 01/10/2026 Approx 4:30 am. Estimated Loss Approx ₹ "
    "40,00,000/-")
SUMMARY = ("1- Bharat Laghu Udyam Suraksha | Claim Number | " + CLM_A + " | Policy No. | " + POL_A
           + " | Policy period | From 00:00 On 14/12/2025 to Midnight of 13/12/2026 | Place of loss | "
           "Qzz Nagar Qzzpur")
JIR = ("Minutes of meeting JOINT SITE INSPECTION E. First Floor - Rear Partition - Spare Store "
       "Area. Fire/smoke was reportedly first observed coming from this area. Two electrical power "
       "points were found completely fire damaged. These may require further examination with "
       "respect to the possible source of fire initiation. G. Roof Top. 33 vehicles were observed "
       "parked on the roof, out of which 3 Nos. were totally damaged and 9 Nos. were partially "
       "damaged. 3 Nos. air compressors might have been heat affected and require inspection. "
       "Statement: I am working as security guard. At about 4:50 am I saw smoke.")
PAGES = ([("qz_policy_blus.pdf", p, t) for p, t in pdf_pages("qz_policy_blus.pdf")]
         + [("qz_policy_glass.pdf", p, t) for p, t in pdf_pages("qz_policy_glass.pdf")]
         + [("qz_mail.pdf", 1, MAIL), ("qz_claim_summary.jpeg", 1, SUMMARY), ("qz_jir.pdf", 1, JIR)])

EXCESS_WORDING = ("Excess / Deductible: The following minimum deductibles are applicable ¿ 1. 5% of "
                  "each claim subjectto minimum of 10000 INR. 2. For Terrorism Risk, the excess "
                  "shall be as per the Clause attached to this policy.")
ROUTE_READ = {"read": True, "role": "schedule"}


def make_repo():
    docs = {
        "qz_policy_blus.pdf": ("POLICY", {
            "insured": "M/S Q.Z.AUTO SALES P.LTD\nQZZ NAGAR, QZZPUR ROAD QZZPUR 248001",
            "insurer": INSURER_NAME + "\nQzz Insurance Company CBO 1 Qzzpur Jeevan Building QZZPUR 248001",
            "policy_no": POL_A, "policy_period": "FROM 00:00 ON 14/12/2025 TO MIDNIGHT OF 13/12/2026",
            "risk_location": "QZZ NAGAR QZZPUR ROAD QZZPUR 248001",
            "occupancy": "Motor Vehicle showroom including sales and service"}, ROUTE_READ),
        "qz_policy_glass.pdf": ("POLICY", {
            "insurer": "Qzz Insurance Company\nCBO 1 Qzzpur", "policy_no": POL_B,
            "policy_period": "FROM 00:00 ON 21/05/2026 TO MIDNIGHT OF 20/05/2027"}, ROUTE_READ),
        # a claim summary S0 read as a 'schedule': it quotes the policy, it is not one
        "qz_claim_summary.jpeg": ("POLICY", {
            "policy_no": POL_A, "policy_period": "From 00:00 On 14/12/2025 to Midnight of 13/12/2026",
            "risk_location": "Qzz Nagar Qzzpur"}, ROUTE_READ),
        "qz_mail.pdf": ("POLICY", {"date_of_loss": "01/10/2026 Approx 4:30 am.",
                                   "date_of_survey": "02.10.2026, 03.10.2026 & 04.10.2026"},
                        {"read": False, "role": "claim_form"}),
        "qz_jir.pdf": ("MOM", {"statement_by": "Security Guard", "time_of_loss": "about 4:50 AM",
                               "date_of_loss": "30/09/2026 at night / 01/10/2026 Approx 4:30 am",
                               "held_in_presence_of": "Contact Persons: Qz Owner, Mr. Qz Contact"},
                       None),
    }
    documents, by_field = {}, {}
    for fn, (dt, f, rt) in docs.items():
        documents[fn] = {"doc_type": dt, "fields": json.loads(json.dumps(f))}
        if rt is not None:
            documents[fn]["policy_route"] = rt
        for k, v in f.items():
            by_field.setdefault(k, []).append({"value": v, "source": fn, "doc_type": dt})
    documents["qz_policy_blus.pdf"]["policy_read"] = {"policy": {"provisions": [{
        "pid": "x1", "title": "Excess / Deductible", "provision_type": "deductible_clause",
        "wording_status": "present", "wording": EXCESS_WORDING,
        "origin": {"grounding": "verified", "page": 2}}], "values": []}}
    bundle = "\n".join(f"===== DOCUMENT: {fn} (TYPE: {documents[fn]['doc_type']}) =====\n{t}"
                       for fn, _, t in PAGES)
    return {"documents": documents, "by_field": by_field,
            "doc_types": {fn: d["doc_type"] for fn, d in documents.items()},
            "_cache_bundle": bundle, "built_at": "2026-10-06T00:00:00"}


REPO = make_repo()

# ═══ A party ══════════════════════════════════════════════════════════════════
print("\nA. Insurer identity never absorbs policy wording")
_dirty = INSURER_NAME + " Page 2 of 4 AGREED BANK CLAUSE Terrorism Damage Cover Endorsement Terrorism"
ok(RT.split_party(_dirty) == (INSURER_NAME, ""), "A1 a page marker + clause list after the legal form is no address")
ok(RT.merge_party("The Qzz General Insurance Co. Ltd", "M/s. X Ltd\nPage 2 of 4 AGREED BANK CLAUSE Terrorism")
   == "The Qzz General Insurance Co. Ltd", "A2 merge keeps the authoritative name and drops the clause 'address'")
ok(RT.split_party("Qzz Forgings Ltd-Unit-II\nPlot 7, Sector 9")[1] == "Unit-II, Plot 7, Sector 9",
   "A3 a real address tail is still kept (Unit / Plot)")
ok(RP._strict_addr_clean(" Page 2 of 4 AGREED BANK CLAUSE Terrorism Damage Cover Endorsement") == "",
   "A4 the legacy address cleaner stops at a page marker / policy heading")
ok(RP._strict_addr_clean("Qzz Building, CBO 1 Qzzpur 248001 Page 3 of 4 CLAUSE").startswith("Qzz Building"),
   "A5 ... and keeps the address before it")

# ═══ B claim number ═══════════════════════════════════════════════════════════
print("\nB. Claim number precedence")
_full = "\n\n".join(t for _, _, t in PAGES)
_f = {"policy_no": POL_A}
RP._extract_insurer_claim_no_impl(_full, _f)
ok(_f.get("insurer_claim_no") == CLM_A, "B1 the claim paired with THIS policy ('/'-separated) is read")
_f = {"policy_no": POL_B}
RP._extract_insurer_claim_no_impl(_full, _f)
ok(_f.get("insurer_claim_no") == CLM_B, "B2 the related policy's claim is its own, never the primary's")
_f = {"policy_no": "900201/99/2026/1"}
RP._extract_insurer_claim_no_impl(_full, _f)
ok(not _f.get("insurer_claim_no"), "B3 a claim paired with ANOTHER policy is never borrowed")
_one = {"policy_no": "QZ-1"}
RP._extract_insurer_claim_no_impl("Subject: claim number 123456/11/2027/0001 dear sir", _one)
ok(_one.get("insurer_claim_no") == "123456/11/2027/0001", "B4 a single unpaired '/'-number in a one-policy case")

# ═══ C policy particulars ═════════════════════════════════════════════════════
print("\nC. Policy particulars: own total, items, excess, related policy")
PPD = PP.build_policy_particulars(REPO, PAGES, POL_A, str(CASE_DIR))
prim = PPD["primary"] or {}
ok(prim.get("policy_no") == POL_A and prim.get("source_document") == "qz_policy_blus.pdf",
   "C1 the primary policy is the case's policy, read from the printed schedule")
ok((prim.get("total_si") or {}).get("figure") == "15,60,00,000"
   and (prim.get("total_si") or {}).get("method") == "words+figure",
   "C2 total Sum Insured = the policy's own total (in words AND digits)")
_items = [(i["description"], i["amount"]) for i in prim.get("items") or []]
ok(len(_items) == 7 and sum(i["value"] for i in prim["items"]) == 156000000,
   "C3 seven schedule items, adding up to the printed total")
ok(("Building incl. false ceiling & boundary wall", "6,50,00,000") in _items
   and ("PLATE GLASS", "50,00,000") in _items and _items[0][1] == "70,00,000"
   and "CCTV CAMERA" in _items[0][0],
   "C4 each item paired with its OWN row's amount (multi-line labels joined)")
ok(not any(a in ("1,51,320", "13,619", "1,78,558") for _, a in _items),
   "C5 the premium column is never a Sum Insured")
ok(prim.get("excess") == ["1. 5% of each claim subjectto minimum of 10000 INR.",
                          "2. For Terrorism Risk, the excess shall be as per the Clause attached to this policy."],
   "C6 the grounded deductible clause, every item as printed")
ok(prim.get("claim_no") == CLM_A, "C7 the primary's claim number")
rel = PPD["related"]
ok(len(rel) == 1 and rel[0]["policy_no"] == POL_B and rel[0]["claim_no"] == CLM_B
   and (rel[0].get("total_si") or {}).get("figure") == "55,00,000",
   "C8 the related policy kept separate with its own claim and Sum Insured")
ok(rel and rel[0].get("overlap") == [{"primary_item": "PLATE GLASS", "primary_si": "50,00,000"}]
   and any(n.startswith("CONCURRENT_COVER_POSSIBLE") for n in PPD["notes"]),
   "C9 the duplicated plate-glass cover is flagged as possible concurrent cover")
ok(PP.schedule_item_rows(str(CASE_DIR / "qz_policy_blus.pdf"), 156000001) == {},
   "C10 rows that do not add up to the printed total are never accepted")
_noisy = PP.build_policy_particulars(REPO, PAGES, "", str(CASE_DIR))
ok((_noisy["primary"] or {}).get("source_document") == "qz_policy_blus.pdf",
   "C11 with no case policy number the printed schedule (not the claim summary) is primary")

# ═══ D schedule ranking ═══════════════════════════════════════════════════════
print("\nD. Schedule documents ranked by the schedule facts they carry")
ok("qz_mail.pdf" not in RF._schedule_docs(REPO), "D1 a document S0 did not read as a contract is claim evidence")
ok(RF.schedule_order(REPO, RF._schedule_docs(REPO))[0] == "qz_policy_blus.pdf",
   "D2 the printed schedule ranks first")
_ff, _fp = {}, {}
RF.fill_fire_fields(REPO, _ff, _fp)
ok(_ff.get("fire_risk_location") == "QZZ NAGAR QZZPUR ROAD QZZPUR 248001",
   "D3 the risk location comes from the printed schedule, never a claim summary")
ok(_ff.get("fire_statement_by") == "Security Guard" and "4:30" in _ff.get("fire_time_intimated", ""),
   "D4 the statement's own author and the intimated time are kept as separate facts")
_idf, _idp = {"policy_no": POL_A, "policy_period": "From 14 Dec 2025 To 13 Dec 2026",
              "date_of_loss": "01 Oct 2026"}, {}
RF.apply_policy_identity(REPO, _idf, _idp)
ok(json.loads(_idf["_policy_identity"]).get("schedule_doc") == "qz_policy_blus.pdf",
   "D5 the policy identity reads the printed schedule")

# ═══ the narrative, through the real generator (the cause guard included) ═══
print("\nE0. The Fire narrative: a possible electrical source is never a confirmed cause")


class ScriptRouter:
    calls = 0

    def cached_complete(self, prompt, **kw):
        ScriptRouter.calls += 1
        if "'CAUSE OF LOSS' for the POLICY PURVIEW" in prompt:
            return ("The loss appears to have originated from an electrical short circuit in the "
                    "spare store area. Two electrical power points near the entry were found "
                    "completely fire damaged.")
        if "CIRCUMSTANCES OF LOSS" in prompt:
            return ("At about 4:50 AM the security guard noticed smoke.\n\nThe fire is stated to have "
                    "originated in the spare store area, originating from an electrical fault.")
        if "STATEMENT OF EYEWITNESS" in prompt:
            return "I am working as a security guard. At about 4:50 am I saw smoke."
        if "NATURE & EXTENT OF DAMAGE" in prompt:
            return "The fire scorched the store; three vehicles were totally damaged."
        if "OBSERVATIONS & FINDINGS" in prompt:
            return "- Two electrical power points were found completely fire damaged.\n- The roof held 33 vehicles."
        return json.dumps({"affected_premises": "affected showroom premises",
                           "actual_premises_use": "being used as an automobile showroom",
                           "insured_business_short": "automobile dealership",
                           "loss_nature": "fire damage", "occupancy_conforms": "yes",
                           "property_match": {"insured_category": "", "damaged_items": "vehicles",
                                              "comes_under_definition": "undetermined",
                                              "excluded_items": ""}})


_nar = RN.generate_narrative(REPO, dict(_ff, date_of_loss="01 Oct 2026"), ScriptRouter(),
                             sub_type="Fire", cache_bundle=REPO["_cache_bundle"], only_missing=False,
                             depth="ila", keys=set(RN.FIRE_NARRATIVE_KEYS))
NF = _nar.get("fields") or {}
ok("short circuit" not in NF.get("fire_pp_cause", "").lower()
   and "electrical fault" not in NF.get("fire_circumstances", "").lower(),
   "E0a no section names a technical cause the claim documents never state")
ok(RN.FIRE_CAUSE_OPEN in NF.get("fire_pp_cause", "") and "power points" in NF.get("fire_pp_cause", ""),
   "E0b the cause section says the cause is not established, the observation kept")
ok("short circuiting" in REPO["_cache_bundle"] and "short circuit" not in
   RN._claim_evidence_text(REPO, REPO["_cache_bundle"]).lower(),
   "E0c the policy's own exclusion wording is never evidence of a cause")
_kept, _gone = RN.fire_cause_guard("The fire was caused by a short circuit.", "the fire service recorded a short circuit", True)
ok(not _gone, "E0d a cause a claim document DOES state is kept")
ok(RN.fire_cause_guard("", "x")[0] == "", "E0e empty text stays empty")

# ═══ the report fields (the prefetch output shape) ═══════════════════════════
AFFECTED = "\n".join([
    "<b>Ground Floor – Front Partition – Showroom</b>",
    "• Glass door (approximately 3.5 × 2.58 m) — 1 No. (damaged to facilitate entry for firefighting)",
    "• Vehicle (Reg. No. QZ 01A0001) — 1 No. (total damaged, parked on the side setback area)",
    "<b>Ground Floor – Rear Workshop</b>",
    "• Hyundai Venue (white color) — 2 Nos. (new cars, partially burnt and damaged)",
    "• Two-post hydraulic lift — 1 No. (near the entrance, partially scorched and may require repair)",
    "<b>First Floor – Rear Partition – Spare Store Area</b>",
    "• Two-side-open racks (extending up to the roof) — 5 Nos. (material was stacked)",
    "• Desktops — 2 Nos. (stated to be damaged; remnants could not be identified)",
    "• Glass cladding (approximately 17.6 × 3 m) (damaged on the S-W and N-E sides)",
    "<b>Second Floor – Rear Partition – Paint Shop</b>",
    "• CCTV camera — 1 No. (fire damaged)",
    "• Fire extinguishers — 2 Nos.",
    "<b>Second Floor – Front Partition – Body Shop</b>",
    "• Fire extinguishers — 3 Nos. (installed at the entry)",
    "• Hose reel box — 1 No. (installed at the entry)",
    "• Ceiling tube lights — 12 Nos. (heat damaged)",
    "<b>Roof Top</b>",
    "• Vehicles — 33 Nos. (parked on the roof, awaiting repair)",
    "• Vehicles — 3 Nos. (totally damaged)",
    "• Vehicles — 9 Nos. (partially damaged)",
    "• Air compressors — 3 Nos. (might have been heat affected and require inspection to ascertain repairability)",
] + [f"• Repaired bumper set {i} — 1 No. (repair inventory, completely fire damaged, rack {i} of the store)"
     for i in range(1, 46)])            # long enough to span more than one PDF page

FIELDS = {
    "ref_no": "AKG/QZ/26-27/99901", "akg_ref": "AKG/QZ/26-27/99901",
    "insurer": "M/s. The Qzz General Insurance Co. Ltd\nPage 2 of 4 AGREED BANK CLAUSE Terrorism Damage Cover",
    "insured": "Q.Z Auto Sales\nQZZ NAGAR, QZZPUR ROAD QZZPUR 248001",
    "policy_no": POL_A, "type_of_policy": "Bharat Laghu Udyam Suraksha (Blus) Policy",
    "policy_period": "From 14 Dec 2025 To 13 Dec 2026",
    "date_of_loss": "01 Oct 2026", "date_of_intimation": "05 Oct 2026",
    "date_of_survey": "02.10.2026, 03.10.2026 & 04.10.2026",
    "location_of_loss": "Qzz Nagar Qzzpur", "cause_of_loss_brief": "FIRE",
    "md_intimated_loss": "104000000", "insurer_claim_no": "",
    "held_in_presence_of": "Qz Contact (9999999999)", "intimate_person": "Qzz Official",
    "affected_items_specification": AFFECTED,
    "fire_policy_occupancy": "Motor Vehicle showroom including sales and service",
    PP.PARTICULARS_KEY: PP.dumps(PPD),
    "_derived_version": DV.current_version(),
}
FIELDS.update({k: v for k, v in _ff.items() if k in ("fire_risk_location", "fire_statement_by",
                                                     "fire_time_intimated", "fire_time_of_loss")})
PROV = {k: {"source": "website_api"} for k in ("ref_no", "insurer", "insured", "policy_no",
                                              "type_of_policy", "policy_period", "date_of_loss",
                                              "date_of_intimation", "location_of_loss",
                                              "cause_of_loss_brief", "md_intimated_loss",
                                              "held_in_presence_of", "intimate_person")}
PROV["date_of_survey"] = {"source": "repo:qz_mail.pdf"}
NARR = {k: v for k, v in NF.items() if k in RN.FIRE_NARRATIVE_KEYS}
NARR["fire_eyewitness"] = NF.get("fire_eyewitness") or "I am working as a security guard."


def write_prefetch(sid, fields, prov):
    d = TMP / "uploads" / sid
    d.mkdir(parents=True, exist_ok=True)
    slot = {"status": "ready", "updated_at": "2026-10-06T00:00:00", "department": "Fire",
            "report_type": "ILA", "sub_type": "Fire", "fields": fields, "field_provenance": prov,
            "detailed_observations": {}}
    (d / ".ingestion_meta.json").write_text(json.dumps(
        {"files": {}, "profiles": {}, "report_prefetches": {"fire": slot}, "report_prefetch": slot}),
        encoding="utf-8")


GEN = []


def fake_gen(req, flds, keys, depth):
    """The report-type narrative generator, counted. A Fire case WITHOUT an eyewitness
    statement legitimately leaves fire_eyewitness blank."""
    GEN.append((req.session_id, req.report_type, tuple(keys)))
    out = {k: v for k, v in NARR.items() if k in keys}
    if req.session_id.endswith("_NOSTMT"):
        out.pop("fire_eyewitness", None)
    return {"fields": out}


R._gen_report_narrative = fake_gen


def tree_hash():
    h = hashlib.sha256()
    for p in sorted(glob.glob(str(TMP / "**" / "*"), recursive=True)):
        if os.path.isfile(p) and "generated" not in p and not p.endswith((".pdf", ".docx")):
            h.update(p.encode())
            h.update(Path(p).read_bytes())
    return h.hexdigest()


# ═══ G cost: the GET is a read ═══════════════════════════════════════════════
print("\nG. GET /report/prefetch is a READ; one explicit generation; DOCX + PDF share it")
SID = "ZQX_FIRE_REG_A"
write_prefetch(SID, dict(FIELDS), dict(PROV))
_h0 = tree_hash()
for _ in range(50):
    _pf = R.get_prefetch_status(SID, "ILA", "Fire", "Fire")["prefetch"]
ok(not GEN and NET["provider"] == 0, "G1 50 polls with NO narrative saved: zero generations, zero provider calls")
ok(_pf.get("narrative_status") == "missing", "G2 the read says the narrative is missing (the Builder asks once)")
ok(tree_hash() == _h0, "G3 50 polls change nothing on disk")
_errs = []


def _poll():
    try:
        for _ in range(10):
            R.get_prefetch_status(SID, "ILA", "Fire", "Fire")
    except Exception as e:                  # pragma: no cover
        _errs.append(e)


_ts = [threading.Thread(target=_poll) for _ in range(8)]
[t.start() for t in _ts]
[t.join() for t in _ts]
ok(not GEN and not _errs, "G4 80 concurrent polls generate nothing")
_ps = [threading.Thread(target=lambda: R.prepare_report_narrative(SID, "ILA", "Fire", "Fire"))
       for _ in range(5)]
[t.start() for t in _ps]
[t.join() for t in _ps]
ok(len(GEN) == 1, "G5 five concurrent EXPLICIT narrative requests generate exactly once (got %d)" % len(GEN))
_h1 = tree_hash()
for _ in range(50):
    _pf = R.get_prefetch_status(SID, "ILA", "Fire", "Fire")["prefetch"]
ok(len(GEN) == 1 and _pf.get("narrative_status") == "ready" and tree_hash() == _h1,
   "G6 50 polls after the asset exists: zero generations, the asset served, nothing changed on disk")
ok(_pf["fields"].get(R.NARRATIVE_ASSET_KEY, "").startswith(R._NARRATIVE_ASSET_VERSION["fire_ila"] + ":"),
   "G7 the served asset carries its completion marker")
# a Fire case with NO eyewitness statement: a blank key is a finished asset, never a reason to pay again
SID2 = "ZQX_FIRE_REG_B_NOSTMT"
write_prefetch(SID2, dict(FIELDS, ref_no="AKG/QZ/26-27/99902", akg_ref="AKG/QZ/26-27/99902"), dict(PROV))
GEN.clear()
R.prepare_report_narrative(SID2, "ILA", "Fire", "Fire")
for _ in range(50):
    _pf2 = R.get_prefetch_status(SID2, "ILA", "Fire", "Fire")["prefetch"]
    R.prepare_report_narrative(SID2, "ILA", "Fire", "Fire")
ok(len(GEN) == 1 and not str(_pf2["fields"].get("fire_eyewitness") or "").strip()
   and _pf2.get("narrative_status") == "ready",
   "G8 a legitimately blank narrative key is never regenerated (50 polls + 50 explicit requests: 1 generation)")
# an asset written under OLDER Fire narrative rules is never reused
SID3 = "ZQX_FIRE_REG_C"
write_prefetch(SID3, dict(FIELDS, ref_no="AKG/QZ/26-27/99903", akg_ref="AKG/QZ/26-27/99903"), dict(PROV))
(TMP / "uploads" / SID3 / "reports").mkdir(parents=True, exist_ok=True)
(TMP / "uploads" / SID3 / "reports" / "ILA.json").write_text(json.dumps({"fields": {
    "fire_pp_cause": "The loss originated from an electrical short circuit."}}), encoding="utf-8")
GEN.clear()
_pf3 = R.get_prefetch_status(SID3, "ILA", "Fire", "Fire")["prefetch"]
ok("short circuit" not in str(_pf3["fields"].get("fire_pp_cause") or "")
   and _pf3.get("narrative_status") == "stale"
   and _pf3.get("narrative_reason") == "NARRATIVE_RULES_CHANGED" and not GEN,
   "G9 a stale (unmarked) Fire narrative is not served as current, the read says why "
   "(STALE, older rules) and generates nothing")
# DOCX + PDF of one report share ONE narrative, also when both jobs run at once
SID4 = "ZQX_FIRE_REG_D"
write_prefetch(SID4, dict(FIELDS, ref_no="AKG/QZ/26-27/99904", akg_ref="AKG/QZ/26-27/99904"), dict(PROV))
GEN.clear()
_reports = []

# Narrative is explicitly prepared before either renderer assembles the report.
R._resolve_narrative(R.ReportRequest(session_id=SID4, department="Fire", report_type="ILA"),
                     dict(FIELDS, ref_no="AKG/QZ/26-27/99904", akg_ref="AKG/QZ/26-27/99904"),
                     dict(PROV), {}, generate=True)


def _gen_job():
    _reports.append(R._generate_report_impl(R.ReportRequest(
        session_id=SID4, department="Fire", report_type="ILA", sub_type="Fire",
        header_overrides={}))["report"])


_js = [threading.Thread(target=_gen_job) for _ in range(2)]
[t.start() for t in _js]
[t.join() for t in _js]
ok(len(GEN) == 1 and len(_reports) == 2, "G10 two concurrent report jobs (DOCX + PDF) pay for ONE narrative")
_jobs_cause = {flat(r["raw_fields"].get("fire_pp_cause")) for r in _reports}
ok(len(_jobs_cause) == 1, "G11 ... and both carry the same narrative text")
ok(all(r.get("generation_meta", {}).get("policy_engine_mode") == "v1" for r in _reports),
   "G12 every generated report records the engine that produced its data")
ok(NET["provider"] == 0 and NET["net"] == 0, "G13 zero provider / network calls in the cost section")

# ═══ E the composer ═══════════════════════════════════════════════════════════
print("\nE. The Fire composer")
REP = _reports[0]
M = R.compose_fire_ila(dict(REP, header_overrides={"insurer_claim_no": "Awaited",
                                                    "insurer": FIELDS["insurer"]}))
SEC = {s["key"]: s for s in M["sections"]}
CLAIM = {r["label"]: r["value"] for r in SEC["claim_details"]["rows"]}
POL = {r["label"]: r for r in SEC["policy_particulars"]["rows"]}
PUR = {s["title"]: " ".join(s["paras"]) for s in SEC["purview"]["subsections"]}
ok(M["page1"]["claim_no"] == CLM_A, "E1 a sourced claim number beats 'Awaited' (header echo included)")
# 2026-10-22: no established office address -> the red slot under the name (the
# surveyor confirms the office), never a page marker or clause text
ok(M["page1"]["insurer_lines"] == ["The Qzz General Insurance Co. Ltd", R.FIRE_USER_FILL],
   "E2 the insurer header carries no page marker / clause text: %r" % M["page1"]["insurer_lines"])
ok(POL["TOTAL SUM INSURED"]["value"] == "Rs. 15,60,00,000", "E3 TOTAL SUM INSURED = the policy's own total")
_tbl = POL["SUM INSURED"].get("table") or {}
ok(len(_tbl.get("rows") or []) == 7 and _tbl.get("total") == "Rs. 15,60,00,000"
   and ["Plate Glass", "Rs. 50,00,000", False] in _tbl["rows"],
   "E4 the schedule's item-wise Sum Insured, with its own total")
ok(POL["EXCESS"]["value"].startswith("1. 5% of each claim") and "Terrorism" in POL["EXCESS"]["value"]
   and "To Be Filled" not in POL["EXCESS"]["value"], "E5 the policy's deductible clause as printed")
_rel = [r["value"] for r in SEC["policy_particulars"]["rows"] if r["label"] == "RELATED POLICY"]
_rel_evidence = M["values"].get("fire_related_policies", "")
ok(not _rel and POL_B in _rel_evidence and CLM_B in _rel_evidence and "Rs. 55,00,000" in _rel_evidence
   and "not added" in _rel_evidence and "concurrent cover" in _rel_evidence,
   "E6 no related-policy row; separate evidence retained, never added, overlap flagged")
_txt = json.dumps(M, ensure_ascii=False)
ok("16,15,00,000" not in _txt and "16,10,00,000" not in _txt and "1,05,00,000" not in _txt,
   "E7 no Sum Insured is ever summed across the two policies (15.60 Cr + 55 L, 50 L + 55 L)")
ok(CLAIM["DATE OF SURVEY"].startswith("02-10-2026, 03-10-2026 & 04-10-2026"),
   "E8 every survey day printed")
ok(R._fire_dates("02/03-Oct-2026") == "02-10-2026 & 03-10-2026"
   and R._fire_dates("2 & 3 Oct 2026") == "02-10-2026 & 03-10-2026"
   and R._fire_dates("02-10-2026 to 04-10-2026") == "02-10-2026 to 04-10-2026"
   and R._fire_dates("02/03/2026") == "02-03-2026",
   "E8b day lists against one month are each a date, a range stays a range, dd/mm/yyyy untouched")
_pre = SEC["preamble"]["paras"][0]
# 2026-10-14 (Fire ILA statement / evidence-role pass): the case record's INTIMATION
# date is not a deputation mail's date -- with no appointment mail on record the
# preamble names no mail date at all (it used to print the intimation date as one).
ok("vide email dated" not in _pre and "05-10-2026" not in _pre
   and "02-10-2026, 03-10-2026 & 04-10-2026" in _pre,
   "E9 an intimation date is never stated as an appointment mail's date")
_apm = R.compose_fire_ila(dict(REP, raw_fields=dict(REP["raw_fields"], _appointment_evidence=json.dumps(
    [{"date": "05-10-2026", "document": "qz_mail.pdf", "page": 1, "excerpt": "appoint you"}]))))
_pre2 = [s for s in _apm["sections"] if s["key"] == "preamble"][0]["paras"][0]
ok(_pre2.startswith("We carried out physical inspection") and "02-10-2026, 03-10-2026 & 04-10-2026" in _pre2
   and "formal appointment from your office was received vide email dated 05-10-2026" in _pre2
   and "Pursuant to" not in _pre2, "E9b an appointment mail dated after the survey never 'caused' it")
ok("eyewitness" not in SEC,
   "E10 narrative-only testimony without a source statement record is omitted")
ok("short circuit" not in PUR["CAUSE OF LOSS"].lower() and RN.FIRE_CAUSE_OPEN in PUR["CAUSE OF LOSS"],
   "E11 cause of loss stays 'not established'")
# 2026-10-22: Claim Details closes with LOSS CLAIMED and PROVISION AMOUNT only; LOSS
# CLAIMED is the case record's estimated loss (it is also the Insured's Claim figure)
_ins = " ".join(SEC["insured_claim"]["paras"])
ok(R.FIRE_EST_LOSS_LABEL not in CLAIM and CLAIM.get("LOSS CLAIMED") == "Rs. 10,40,00,000"
   and "an estimated loss of Rs. 10,40,00,000" in _ins and list(CLAIM)[-2:] == ["LOSS CLAIMED", "PROVISION AMOUNT"],
   "E12 LOSS CLAIMED is the case record's estimated loss, as the Insured's Claim states it")
_est = R.compose_fire_ila(dict(REP, raw_fields=dict(REP["raw_fields"], claim_bill_amount="98,00,000")))
_c2 = {r["label"]: r["value"] for r in _est["sections"][0]["rows"]}
_i2 = " ".join(p for s in _est["sections"] if s["key"] == "insured_claim" for p in s["paras"])
ok(_c2.get("LOSS CLAIMED") == "Rs. 10,40,00,000" and R.FIRE_EST_LOSS_LABEL not in _c2
   and "an estimated loss of Rs. 10,40,00,000" in _i2
   and any("98,00,000" in str(e["value"]) and e["field"].startswith("Formal claim (retained")
           for e in _est["provenance"]),
   "E13 a claim bill never replaces the case record's estimate; it stays in its own field / provenance")
# 2026-10-22: STATUS is the standard LOR sentence; 'LOR will be shared' in a mail never
# supplies its date -- the red slot does, completed before a FINAL issue
ok(SEC["status"]["paras"] == [R.FIRE_LOR_STATUS.format(date=R._FIRE_SLOT)],
   "E14 'LOR will be shared' never supplies the LOR date: the red slot stands in")
_lor = R.compose_fire_ila(dict(REP, raw_fields=dict(REP["raw_fields"], lor_date="07 Oct 2026")))
ok(any("vide email dated 07-10-2026" in p for s in _lor["sections"] if s["key"] == "status"
       for p in s["paras"]), "E15 an LOR date on record prints the shared sentence with that date")
_aff = CLAIM["AFFECTED ITEMS"]
ok("33 Nos. (parked on the roof, awaiting repair), of which 3 Nos. totally damaged and 9 Nos. "
   "partially damaged" in _aff and "Vehicles — 3 Nos." not in _aff
   and not re.search(r"\b45\b", " ".join(ln for ln in _aff.splitlines() if "Repaired bumper" not in ln)),
   "E16 roof: 33 vehicles, of which 3 totally and 9 partially damaged -- never 45")
ok("extinguisher" not in _aff.lower() and "hose reel" not in _aff.lower() and "racks" not in _aff.lower(),
   "E17 installed / present-only equipment is never an affected item")
ok("might have been heat affected and require inspection" in _aff,
   "E18 'might have been heat affected / requires inspection' kept as written")
ok("Two-post hydraulic lift" in _aff and "Glass door" in _aff, "E19 harmed items all kept")
ok("PLATE GLASS" in PUR["PROPERTY (ITEM COVERED)"] and "Glass door" in PUR["PROPERTY (ITEM COVERED)"]
   and "subject to verification" in PUR["PROPERTY (ITEM COVERED)"]
   and "covered under the policy" not in PUR["PROPERTY (ITEM COVERED)"],
   "E20 property: affected items related to the schedule's own items, no coverage verdict")
ok("customer cars" in PUR["INSURABLE INTEREST"] and "to be confirmed" in PUR["INSURABLE INTEREST"]
   and "subject to verification" in PUR["INSURABLE INTEREST"]
   and "AGREED BANK CLAUSE".lower() not in PUR["INSURABLE INTEREST"].lower()  # no financier printed
   and not re.search(r"(?i)\b(?:is|are) the owners?\b|\bowned by\b|\bbelongs? to\b", PUR["INSURABLE INTEREST"]),
   "E21 insurable interest: what the policy establishes, ownership never asserted")
_bf = R.fire_builder_fields(REP["raw_fields"], REP["field_provenance"])
ok(_bf.get("fire_total_sum_insured") == "Rs. 15,60,00,000"
   and "fire_pp_cause" in json.loads(_bf.get("_fire_seed") or "{}"),
   "E22 the Builder is handed what the report prints, every value seeded")
# an autosave of what the Builder was handed never stands in front of a newer value
_req = R.ReportRequest(session_id=SID4, department="Fire", report_type="ILA", sub_type="Fire")
_cur = dict(REP["raw_fields"])
_sent = dict(_bf, fire_pp_cause="OLD handed narrative: a short circuit",
             _fire_seed=json.dumps(dict(json.loads(_bf["_fire_seed"]),
                                        fire_pp_cause=R._fire_fp("OLD handed narrative: a short circuit"))))
_edited = R._apply_builder_edits(_req, _cur, {}, _sent)
ok("fire_pp_cause" not in _edited and "short circuit" not in _cur.get("fire_pp_cause", ""),
   "E23 an untouched autosave (fingerprint == seed) is not an edit")
_sent2 = dict(_bf, fire_pp_cause="Surveyor's own wording.")
ok("fire_pp_cause" in R._apply_builder_edits(_req, dict(REP["raw_fields"]), {}, _sent2),
   "E24 a real edit still wins")

# ═══ F renderers ══════════════════════════════════════════════════════════════
print("\nF. PDF + DOCX: long content paginates, both carry the same text")
import fitz  # noqa: E402
from docx import Document  # noqa: E402
_layout_err = None
try:
    PDF = R._render_pdf(REP, SID4)
    DOCX = R._render_docx(REP, SID4)
except Exception as e:                                   # pragma: no cover
    _layout_err = e
ok(_layout_err is None, "F1 the long Fire ILA renders: no LayoutError / Flowable too large (%s)" % _layout_err)
if _layout_err is None:
    ok(str(TMP) in os.path.abspath(PDF) and str(TMP) in os.path.abspath(DOCX),
       "F2 rendered into the suite's temp folder only")
    _doc = fitz.open(PDF)
    PDF_TXT = flat(" ".join(p.get_text() for p in _doc))
    _pages_with_items = [i for i, p in enumerate(_doc) if "Repaired bumper set" in p.get_text()]
    ok(len(set(_pages_with_items)) >= 2, "F3 AFFECTED ITEMS spans more than one PDF page")
    ok("Repaired bumper set 45" in PDF_TXT and "Repaired bumper set 1 " in PDF_TXT,
       "F4 nothing of the long list is truncated")
    _d = Document(DOCX)
    _parts = [p.text for p in _d.paragraphs]
    for t in _d.tables:
        for row in t.rows:
            for cell in row.cells:
                _parts += [p.text for p in cell.paragraphs]
                for t2 in cell.tables:
                    for r2 in t2.rows:
                        for c2 in r2.cells:
                            _parts += [p.text for p in c2.paragraphs]
    DOCX_TXT = flat(" ".join(_parts))
    for probe in (CLM_A, "Rs. 15,60,00,000", "Rs. 6,50,00,000", POL_B,
                  "of which 3 Nos. totally damaged and 9 Nos. partially damaged",
                  "02-10-2026, 03-10-2026 & 04-10-2026", R.FIRE_LOR_STATUS.format(date=R._FIRE_SLOT),
                  "1. 5% of each claim", "Pursuant to the instructions received from your office",
                  RN.FIRE_CAUSE_OPEN, "Repaired bumper set 45"):
        ok(flat(probe) in PDF_TXT and flat(probe) in DOCX_TXT, "F5 PDF == DOCX: %s" % probe[:60])
    ok("RELATED POLICY" not in PDF_TXT and "RELATED POLICY" not in DOCX_TXT
       and CLM_B not in PDF_TXT and CLM_B not in DOCX_TXT,
       "F5 no separate policy particulars row in either renderer; evidence remains internal")
    for bad in ("Page 2 of 4", "short circuit", "Awaited", "extinguisher",
                "ESTIMATED LOSS (AS INTIMATED)", "Hose reel"):
        ok(bad.lower() not in PDF_TXT.lower() and bad.lower() not in DOCX_TXT.lower(),
           "F6 neither prints %r" % bad)

# ═══ H engine ═════════════════════════════════════════════════════════════════
print("\nH. Policy engine mode, versions, health")
from backend.policy_engine import engine_version  # noqa: E402
from backend.policy_engine import extract as EX, mapping as MP  # noqa: E402
os.environ.pop("POLICY_ENGINE", None)
ok(engine_version() == "v1" and DV.engine_status()["policy_engine_mode"] == "v1"
   and DV.current_version() == DV.DERIVED_VERSION, "H1 v1 is the default (POLICY_ENGINE unset)")
os.environ["POLICY_ENGINE"] = "v2"
ok(engine_version() == "v2" and DV.engine_status()["policy_engine_mode"] == "v2"
   and DV.current_version() == DV.DERIVED_VERSION + DV.ENGINE_V2_SUFFIX,
   "H2 v2 only when explicitly selected; its stamp carries the engine suffix")
os.environ.pop("POLICY_ENGINE", None)
ok(EX.EXTRACT_VERSION == "p8.7" and MP.MAPPING_VERSION == "p9.5"
   and DV.ENGINE_V2_SUFFIX == "+policy_engine.v2.p9.a87"
   and DV.ENGINE_V2_VERSIONS == (EX.EXTRACT_VERSION, MP.MAPPING_VERSION),
   "H3 P8 p8.7 / P9 p9.5 / +policy_engine.v2.p9.a87 unchanged; the reported versions are the engine's")
from backend.api import health as HE  # noqa: E402
_hh = HE.health()
_hj = json.dumps(_hh)
ok(_hh.get("policy_engine_mode") == "v1" and _hh.get("policy_extract_version") == "p8.7"
   and _hh.get("policy_mapping_version") == "p9.5"
   and _hh.get("policy_engine_suffix") == DV.ENGINE_V2_SUFFIX and _hh.get("cloud_llm_provider"),
   "H4 /api/health states the engine mode and versions")
ok(SECRET not in _hj and "TEST-SECRET" not in _hj, "H5 /api/health leaks no key value")
os.environ["POLICY_ENGINE"] = "v2"
ok(HE.health().get("policy_engine_mode") == "v2", "H6 /api/health follows an explicit v2")
os.environ.pop("POLICY_ENGINE", None)

# ═══ Z ═══════════════════════════════════════════════════════════════════════
print("\nZ. Offline, generic")
_src = ""
for p in ("backend/rag/policy_particulars.py", "backend/api/report.py", "backend/rag/repo_fill.py",
          "backend/rag/report_prefetch.py", "backend/rag/repo_narrative.py", "backend/rag/report_text.py",
          "backend/api/health.py", "backend/api/upload.py", "backend/rag/derived_version.py",
          "backend/rag/doc_repo.py", "frontend/services/workspace.py"):
    _src += (ROOT / p).read_text(encoding="utf-8")
for lit in ("04555", "253201", "250014", "B.M.AUTO", "B.M Auto", "BM Hyundai", "Subhash", "Dehradun",
            "Saharanpur", "Rashid", "Ajmani", "Virmani"):
    ok(lit.lower() not in _src.lower(), "Z1 no case literal %r in the production code" % lit)
ok(NET["net"] == 0 and NET["provider"] == 0 and ScriptRouter.calls == 6,
   "Z2 zero network / provider calls (the narrative ran on the scripted router: 6 sections)")

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
print("network calls: %d  provider calls: %d" % (NET["net"], NET["provider"]))
sys.exit(1 if CHECKS[1] else 0)
