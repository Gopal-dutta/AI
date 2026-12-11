"""tools/test_fire_ila_narrative_engine.py -- TASK 10A / 10B (2026-10-16), offline, synthetic.

Zero provider / network calls (every provider entry point and the socket layer poisoned);
storage is a temporary tree; no real case, insurer or insured.

  N  FILE NAMES ARE NEVER EVIDENCE (10B): a document's type is its CONTENT's alone (the
     same text under any name, a mail named 'Policy', a statement named 'Survey Report',
     a damage list named 'FIRE ...'); a disagreement is kept for the surveyor
     (DOCUMENT_TYPE_REVIEW), the name never rewritten; a reused document keeps its
     extracted type; the Fire legacy page selectors ask the content; the extraction and
     narrative prompts say a name is no evidence; an attribution names a document by its
     content label first; the rating-conflict line names each document by its kind.
  R  THE REAL PATH, SWAPPED NAMES: one Fire case through the real prefetch -> explicit
     narrative -> GET -> generation -> DOCX + PDF under honest names and under misleading /
     swapped names: the same types, the same printed report, no file name printed.
  P  THE EVIDENCE PACKAGE (10A-A/B): chronology with sources, statements with content /
     verification / use, our survey record and its reliability, the inventory reported vs
     ours, other documents' damage, the policy terms, the unresolved conflicts; each source
     named by its kind; the section responsibilities; the package reaches the prompts.
  C  CROSS-SECTION CONSISTENCY (10A-C): the eight checks fire on the defect and stay silent
     on a clean report; findings are surveyor notes, never printed.
  D  NARRATIVE VERIFICATION (10A-D): the claimed source beside where a claim is recorded;
     a surveyor's own text reviewed by the whole guard and never changed.
  F  SCENARIOS (10A-F): transformer impact, machinery-breakdown-related loss, fire-damaged
     stock, flood, several assets and locations, conflicting accounts -- each through the
     read-path guard, the composer and the consistency check.
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                    # noqa: E402

BASE = Path(tempfile.mkdtemp(prefix="fire_narrative_engine_"))
FX.offline(str(BASE))
for _d in ("doc_repo", "field_cache", "storage", "uploads", "reports", "report_count"):
    (BASE / _d).mkdir(exist_ok=True)
os.environ.update(DOC_REPO_DIR=str(BASE / "doc_repo"), FIELD_CACHE_DIR=str(BASE / "field_cache"),
                  STORAGE_DIR=str(BASE / "storage"), POLICY_ENGINE="v1")
import backend.db.user_overrides_db as UO              # noqa: E402
UO._DB_PATH = str(BASE / "storage" / "chat.db")         # never the real overrides store
import backend.rag.report_prefetch as RP               # noqa: E402
RP._report_count_dir = lambda sid: str(BASE / "report_count" / sid)
import backend.rag.business_lookup as BL               # noqa: E402
BL.lookup_insured_business = lambda name: ""
import backend.llm.router as RT                         # noqa: E402
import backend.rag.doc_repo as DR                       # noqa: E402
from backend.api import report as R                     # noqa: E402
from backend.rag import (fire_evidence as FE, narrative_guard as NG, repo_fill as RF,  # noqa: E402
                         repo_narrative as RN, statement_fidelity as SF)

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def codes(findings, section=None):
    return {f["code"] for f in findings if section is None or f["section"] == section}


# ── synthetic case builder (no real case, insurer or insured) ────────────────
def mkrepo(docs):
    """docs: {name: dict(type, text, fields, roles)} -> a stored repo's shape."""
    documents, by_field, bundle = {}, {}, []
    for fn, d in docs.items():
        f = d.get("fields") or {}
        documents[fn] = {"doc_type": d["type"], "fields": f, "source_roles": d.get("roles") or [],
                         "field_pages": {k: "1" for k in f}}
        for k, v in f.items():
            by_field.setdefault(k, []).append({"value": v, "source": fn, "pages": "1", "doc_type": d["type"]})
        bundle.append("===== DOCUMENT: %s (TYPE: %s) =====\n[p1]\n%s" % (fn, d["type"], d["text"]))
    return {"documents": documents, "by_field": by_field,
            "doc_types": {fn: d["type"] for fn, d in docs.items()}, "_cache_bundle": "\n".join(bundle)}


API = ("date_of_loss", "date_of_intimation", "date_of_survey", "cause_of_loss_brief", "location_of_loss",
       "insured", "insurer", "policy_no", "type_of_policy", "policy_period")


def case_fields(**over):
    f = {"ref_no": "SYN/FIRE/NE/0001", "insured": "M/s. Qzeta Power Supply Limited",
         "insurer": "Qzeta General Insurance Limited", "policy_no": "QZ/SFSP/2026/0042",
         "type_of_policy": "Standard Fire and Special Perils Policy",
         "policy_period": "01-04-2026 to 31-03-2027", "lor_date": ""}
    f.update(over)
    return f


def case_prov(fields):
    return {k: {"source": "website_api"} for k in API if fields.get(k)}


def read_path(repo, fields, prov, sid="syn_fire_ne"):
    """The Fire ILA's ONE read-path evidence contract (report._guard_fire_narrative) over
    an in-memory repo, then the composer: (fields after the guard, composed model)."""
    picked = RF.pick_loss_item_list(repo)
    if picked:
        fields[RF.AFFECTED_ITEMS_STRUCTURED_KEY] = picked[1]
    with patch.object(DR, "load_repo", lambda *a, **k: copy.deepcopy(repo)):
        R._guard_fire_narrative(sid, fields, prov)
    model = R.compose_fire_ila({"raw_fields": R._apply_fmt(dict(fields)), "field_provenance": prov,
                                "photo_paths": []})
    return fields, model


def findings_of(model):
    return json.loads(model["values"].get(FE.FINDINGS_KEY) or "[]")


_INTERNAL = ("statement_id", "content", "verification", "draft", "key", "kind", "num", "id")


def printed(model):
    """Every string the client's report prints from the model (a statement block's
    review state and record id are internal and never printed)."""
    def walk(o):
        if isinstance(o, str):
            return o
        if isinstance(o, dict):
            return " ".join(walk(v) for k, v in o.items() if k not in _INTERNAL)
        if isinstance(o, (list, tuple)):
            return " ".join(walk(v) for v in o)
        return ""
    return walk([model.get("page1"), model.get("sections") or []])


# ═════════════════════════════════════════════════════════════════════════════
print("N  file names are never evidence")
MAIL_TXT = ("From: Qz Claims Desk\nSent: 03 October 2026 11:20\nTo: Property Claims\n"
            "Subject: Claim intimation - flood loss at warehouse\nDear Sir, We hereby appoint you to "
            "carry out the survey of the captioned claim. The insured reported that on 01-10-2026 flood "
            "water entered the warehouse at Plot 4, Qzpur Industrial Area, damaging stored cartons of "
            "packaged food.\nRegards, Claims Desk")
POLICY_TXT = ("POLICY SCHEDULE\nStandard Fire and Special Perils Policy\nPolicy No: QZ/SFSP/2026/0042\n"
              "Insured Name: Qzeta Foods Private Limited\nPeriod of Insurance: 01-04-2026 to 31-03-2027\n"
              "Risk Location: Plot 4, Qzpur Industrial Area\nSum Insured: Stock Rs. 50,00,000\n"
              "Excess: 5% of claim amount subject to minimum Rs. 10,000\nWarranties and exclusions as per "
              "policy wordings.")
JIR_TXT = ("JOINT INSPECTION REPORT\nDate of survey: 05-10-2026\nPlace held at: Plot 4, Qzpur Industrial "
           "Area\nHeld in presence of: Mr. Qzam Rao, Store Manager\nObservations: water mark at 2 feet on the "
           "warehouse walls; 120 cartons of packaged food found wet and damaged; 40 cartons on the upper "
           "racks intact.")
STMT_TXT = ("Statement of eyewitness\nI am the store manager of the warehouse. On 01-10-2026 at about 6:00 AM "
            "I noticed water entering the warehouse from the main shutter. I informed the owner on phone. "
            "I did not see the water level myself after 8:00 AM.")
LIST_TXT = ("List of damaged items furnished by the insured\n1. Packaged food cartons - 120 Nos - wet and "
            "damaged\n2. Carton labels - 300 Nos - wet")
DMG_FIRE_TXT = ("Name & Address of Owner/Occupier - Description of internal content/property damaged - "
                "Freeze 2 Nos 95000/- Approx, Almira 7 Nos, TV 2 Nos, Furniture approx.")
CONTENT = {"MAIL": MAIL_TXT, "POLICY": POLICY_TXT, "JIR": JIR_TXT, "STMT": STMT_TXT, "LIST": LIST_TXT}
NAMES = ["mail.pdf", "Policy Schedule.pdf", "JIR.pdf", "Statement.jpg", "Claim Bill.pdf", "FIRE FIR.pdf",
         "Survey Report.jpg", "x.pdf", "Minutes of meeting.pdf", "Deputation Mail.pdf"]
for key, txt in CONTENT.items():
    types = {n: DR.classify_document(txt, n) for n in NAMES}
    ok(len(set(types.values())) == 1, "N1 %s content: the same type under every file name (%s)"
       % (key, sorted(set(types.values()))))
ok(DR.classify_document(MAIL_TXT, "Policy Schedule.pdf") == "INTIMATION",
   "N1 a mail trail named 'Policy Schedule' is the correspondence it is")
ok(DR.classify_document(JIR_TXT, "Claim Bill.pdf") == "JIR", "N1 a joint inspection named 'Claim Bill' is a JIR")
ok(DR.classify_document(STMT_TXT, "Survey Report.jpg") == "STATEMENT",
   "N1 a statement named 'Survey Report' is a statement, never a survey record")
ok(DR.classify_document(DMG_FIRE_TXT, "FIRE BOKAQZ.pdf") != "POLICE",
   "N1 a damage list named 'FIRE ...' is never a police record ('fir' in 'fire')")
_HEADLESS_JIR = ("Date of survey: 05-10-2026\nHeld in presence of: Mr. Qzam Rao\nObservations and findings: "
                 "cartons wet; racks intact.")              # a scan whose title line was cut off
ok({DR.classify_document(_HEADLESS_JIR, n) for n in ("scan_0001.pdf", "Policy.pdf", "Statement.jpg")} == {"JIR"},
   "N1 a scanned joint inspection with its heading cut off is typed by its content, whatever its name")
ok(DR.classify_document("Some notes without any signal.", "Policy.pdf") == "GENERAL",
   "N1 no content signal -> GENERAL, whatever the name ('Policy.pdf')")
ok(DR.classify_document("ELECTRICITY BILL Bill Number: 9 Bill Date: 08-Aug-2026 Amount payable 3759",
                        "x.pdf") == "INVOICE", "N1 a bill is typed INVOICE by its own content")
ok(DR.filename_type_hint("Deputation Mail.pdf") == "INTIMATION" and DR.filename_type_hint("x.pdf") == "",
   "N2 the file-name hint is computed apart (provenance only)")
_notes = RF.doc_type_review_notes({"_doc_type_review": {
    "Policy Schedule.pdf": {"type": "INTIMATION", "content": "INTIMATION", "name_hint": "POLICY"},
    "FIRE QZ.pdf": {"type": "POLICE", "content": "GENERAL", "name_hint": ""}}})
ok(len(_notes) == 2 and all(n.startswith(RF.DOC_TYPE_REVIEW_TAG) and ";" not in n for n in _notes),
   "N2 one DOCUMENT_TYPE_REVIEW note per disagreeing document, one line each")
ok("file name suggests POLICY, which decides nothing" in _notes[1] or
   "file name suggests POLICY, which decides nothing" in _notes[0], "N2 the name's suggestion is named, not used")
ok(any("content now reads as GENERAL" in n and "re-extraction re-types it" in n for n in _notes),
   "N2 a stored type the content no longer supports is named, kept until re-extraction")
_q = DR._build_doc_question("GENERAL", "Survey Report.jpg", fire=True)
ok("FILE NAME IS NEVER EVIDENCE" in _q and "'Survey Report.jpg'" in _q,
   "N3 Fire: the extraction prompt keeps the name as provenance and says it is no evidence")
ok(DR._build_doc_question("GENERAL", "Survey Report.jpg").startswith(
    "This document was auto-classified as: GENERAL (file: Survey Report.jpg), but do NOT let that limit you."),
   "N3 other report families: the extraction question is unchanged")
_pol = "Policy No: QZ/1. Sum insured: Rs. 5,00,000."
ok(DR.classify_document(_pol, "intimation mail.pdf") == "POLICY"
   and DR.classify_document(_pol, "intimation mail.pdf", content_only=False) == "INTIMATION",
   "N3 Fire types by content (POLICY); other families keep the original name-assisted classifier")
ok("FILE NAME is an upload label" in RN._FIRE_EVIDENCE_RULE and "SOURCE AUTHORITY" in RN._FIRE_EVIDENCE_RULE,
   "N3 every Fire prose prompt: a name is no evidence; an insured account is what the insured reported")
# the Fire legacy page selectors ask the content; every other family keeps its keywords
_pages = [("Claim Bill.pdf", 1, JIR_TXT), ("Survey Report.jpg", 1, STMT_TXT)]
_kinds = RP._doc_kinds(_pages)
ok(_kinds == {"Claim Bill.pdf": "JIR", "Survey Report.jpg": "STATEMENT"}, "N4 content kinds: %s" % _kinds)
ok(RP._legacy_kind("Claim Bill.pdf", ("jir", "survey"), _kinds, RP._SURVEY_KINDS)
   and not RP._legacy_kind("Survey Report.jpg", ("jir", "survey"), _kinds, RP._SURVEY_KINDS),
   "N4 Fire: the JIR named 'Claim Bill' is the survey record, the statement named 'Survey Report' is not")
ok(RP._legacy_kind("Survey Report.jpg", ("jir", "survey"), None, RP._SURVEY_KINDS)
   and not RP._legacy_kind("Claim Bill.pdf", ("jir", "survey"), None, RP._SURVEY_KINDS),
   "N4 other report families: the legacy file-name keywords, unchanged")
# OUR survey record is decided by content: a JIR / MOM, or a list recording what was
# physically verified during our visit -- never a mail that asks for a joint inspection
_osr = NG.our_survey_records(
    {"a.pdf": "GENERAL", "b.pdf": "INTIMATION", "c.pdf": "JIR", "d.pdf": "MOM", "e.pdf": "GENERAL"},
    [("a.pdf", 1, "Claim bill. Physically verified damage list during our visit: E-rickshaw partially damaged."),
     ("b.pdf", 1, "Kindly carry out a joint inspection and verify the loss during the survey."),
     ("e.pdf", 1, "List of damaged items furnished by the insured. Batteries were not physically verified "
                  "during our inspection; please ensure the stock is checked during the survey.")],
    unreliable={"d.pdf"})
ok(_osr == {"a.pdf", "c.pdf"}, "N5 our survey record by content: the verification list and the JIR, never the mail, "
   "never an unreliable transcription, never a list that NEGATES or REQUESTS a verification (%s)" % sorted(_osr))
_ev_f = NG.Evidence([("e.pdf", 1, "List of damaged items: shelves wet.")], doc_types={"e.pdf": "GENERAL"},
                    fire_ila=True)
ok("OBSERVATION_UNSUPPORTED" in str(NG._findings("We observed that the shelves were wet.", _ev_f, {"flood"},
                                                 "fire_observations")[2]),
   "N5 Fire: our observation with no survey record of ours goes in EVERY case (not only an unreliable one)")
_ev_e = NG.Evidence([("e.pdf", 1, "List of damaged items: shelves wet.")], doc_types={"e.pdf": "GENERAL"})
ok("OBSERVATION_UNSUPPORTED" not in str(NG._findings("We observed that the shelves were wet.", _ev_e, {"flood"},
                                                     "ila_occurrence")[2]),
   "N5 other report families: the observation rule is the Fire ILA's own, unchanged")
# an attribution names a document by its CONTENT label first
_docs_n = {"Joint Inspection Report.pdf": "INTIMATION", "notes.pdf": "JIR"}
for names, label in ((_docs_n, "misleading"), ({"mail.pdf": "INTIMATION", "notes.pdf": "JIR"}, "honest")):
    mail = next(n for n, t in names.items() if t == "INTIMATION")
    ev = NG.Evidence([(mail, 1, "The insured informed that the roof sheets collapsed at two locations."),
                      ("notes.pdf", 1, "Joint inspection held. Water mark on walls.")],
                     doc_types=names, doc_labels={n: ("claim intimation" if t == "INTIMATION"
                                                      else "joint inspection report")
                                                  for n, t in names.items()}, fire_ila=True)
    s, why = NG._check_attribution("As recorded in the joint inspection report, the roof sheets collapsed at "
                                   "two locations.", ev)
    ok("claim intimation" in s and "ATTRIBUTION_CORRECTED" in str(why),
       "N6 (%s names) the attribution is checked against the document whose CONTENT is a JIR: %r" % (label, s))
# the rating-conflict line names each document by its kind
_line = R._fire_conflict_line([{"unit": "RPM", "readings": [{"value": "2950", "docs": ["memo.pdf"]},
                                                           {"value": "2900", "docs": ["quote.pdf"]}],
                                "labels": {"memo.pdf": "claim intimation", "quote.pdf": "invoice"}}])
ok("(claim intimation)" in _line and "(invoice)" in _line and ".pdf" not in _line,
   "N7 a rating conflict names its documents by kind, never by file name: %r" % _line)


# ═════════════════════════════════════════════════════════════════════════════
print("R  the real path under honest and misleading / swapped file names")
STMT_ANSWER = {"found": True, "source_pages": "1", "speaker_role": "Store Manager", "speaker_name": "",
               "source_language": "English",
               "transcription_original": STMT_TXT.split("\n", 1)[1],
               "translation_english": STMT_TXT.split("\n", 1)[1], "unreadable_spans": [],
               "confidence": "high"}
POLICY_FACTS = {"policy_no": "QZ/SFSP/2026/0042", "policy_period": "01-04-2026 to 31-03-2027",
                "insured": "Qzeta Foods Private Limited", "insurer": "Qzeta General Insurance Limited",
                "type_of_policy": "Standard Fire and Special Perils Policy",
                "risk_location": "Plot 4, Qzpur Industrial Area"}
ANSWERS = {
    "MAIL": {"date_of_loss": "01-10-2026", "cause_of_loss_short": "Flood water entered the warehouse",
             "location_of_loss": "Plot 4, Qzpur Industrial Area"},
    "POLICY": POLICY_FACTS,
    "JIR": {"date_of_survey": "05-10-2026", "place_held_at": "Plot 4, Qzpur Industrial Area",
            "item_quantities": [{"item": "Packaged food cartons", "quantity": "120", "unit": "Nos",
                                 "condition": "Wet and damaged"},
                                {"item": "Packaged food cartons (upper racks)", "quantity": "40", "unit": "Nos",
                                 "condition": "Intact"}]},
    "STMT": {"statement_by": "Store Manager", "statement_summary": "water entered the warehouse"},
    "LIST": {"item_quantities": [{"item": "Packaged food cartons", "quantity": "120", "unit": "Nos",
                                  "condition": "Wet"},
                                 {"item": "Carton labels", "quantity": "300", "unit": "Nos", "condition": "Wet"}]},
}
POLICY_STRUCTURE = {"facts": POLICY_FACTS, "sum_insured_rows": [
    {"description": "Stock", "amount": "50,00,000", "level": 1, "section": "Section I", "value_kind": "main_si"}],
    "excess": [{"claim_type": "All claims", "text": "5% of claim amount subject to minimum Rs. 10,000",
                "section": "Section I"}]}
NARRATIVE = {
    "fire_circumstances": ("The insured reported that on 01-10-2026 flood water entered the warehouse at "
                           "Plot 4, Qzpur Industrial Area, damaging stored cartons of packaged food."),
    "fire_nature_extent": ("The cartons of packaged food were wet and damaged, as recorded in the joint "
                           "inspection report."),
    "fire_observations": ("- As recorded in the joint inspection report, a water mark was noted at 2 feet on the "
                          "warehouse walls.\n- The cartons on the upper racks were recorded as intact."),
    "fire_pp_cause": ("The claim documents report that flood water entered the warehouse. The cause as reported "
                      "requires confirmation from the remaining documents."),
}


class ContentRouter:
    """Recorded answers: an extraction is answered for the document the prompt hands
    over (by the name the prompt quotes, mapped to its CONTENT), a narrative section by
    its own heading. Counts every call; nothing is invented."""

    def __init__(self, names):
        self.by_name = {n: k for k, n in names.items()}
        self.names, self.calls, self.unknown = names, [], []

    def complete(self, prompt, task="deep", max_tokens=2048, system="", **kw):
        return self.cached_complete(prompt, "", task, max_tokens, system)

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        p = str(prompt)
        self.calls.append(p[:100])
        if "TRANSCRIBE the written STATEMENT" in p:
            return json.dumps(dict(STMT_ANSWER, source_document=self.names["STMT"]))
        if "FIRE REPORT FACTS" in p:
            return "{}"
        if p.startswith("Read the WHOLE policy schedule") or p.startswith("Read the policy schedule"):
            return json.dumps(POLICY_STRUCTURE)
        if "CIRCUMSTANCES OF LOSS" in p and "Write the" in p:
            return NARRATIVE["fire_circumstances"]
        if "NATURE & EXTENT OF DAMAGE" in p and "Write the" in p:
            return NARRATIVE["fire_nature_extent"]
        if "OBSERVATIONS & FINDINGS" in p and "Write the" in p:
            return NARRATIVE["fire_observations"]
        if "'CAUSE OF LOSS' for the POLICY PURVIEW" in p:
            return NARRATIVE["fire_pp_cause"]
        for name, key in self.by_name.items():
            if ("'%s'" % name) in p:
                return json.dumps(ANSWERS[key])
        if "You are re-checking which rows" in p or p.startswith(("Extract specifics from documents",
                                                                    "Extract one report field")):
            return ""
        if "'About the Insured'" in p:
            return ""
        self.unknown.append(p[:160])
        return ""


def real_run(names, sid):
    folder = BASE / "uploads" / sid
    folder.mkdir(parents=True)
    for key, name in names.items():
        (folder / name).write_text(CONTENT[key], encoding="utf-8")
    router = ContentRouter(names)
    RT.get_router = lambda *a, **k: router
    out = RP.precompute_report_assets(sid, None, include_observation=True, department="Fire",
                                      report_type="ILA", sub_type="Fire")
    args = dict(report_type="ILA", sub_type="Fire", department="Fire")
    R.prepare_report_narrative(sid, **args)
    handed = R.get_prefetch_status(sid, **args)["prefetch"]["fields"]
    before = len(router.calls)
    req = R.ReportRequest(session_id=sid, manual_fields=copy.deepcopy(handed), header_overrides={}, **args)
    report = R._generate_report_impl(req)["report"]
    docx = R._render_docx(copy.deepcopy(report), sid)
    pdf = R._render_pdf(copy.deepcopy(report), sid)
    repo = DR.load_repo(sid) or {}
    return dict(status=out.get("status"), router=router, handed=handed, report=report,
                model=R.compose_fire_ila(copy.deepcopy(report)), repo=repo, reads=len(router.calls) - before,
                docx=FX.docx_text(docx), pdf=FX.pdf_text(pdf))


HONEST = {"MAIL": "01-Intimation Mail.txt", "POLICY": "02-Policy Schedule.txt", "JIR": "03-JIR.txt",
          "STMT": "04-Statement.txt", "LIST": "05-List of damaged items.txt"}
SWAPPED = {"MAIL": "Fire Survey Report.txt", "POLICY": "Statement of the guard.txt", "JIR": "Claim Bill.txt",
           "STMT": "Policy copy.txt", "LIST": "JIR final.txt"}
runs = {}
for label, names in (("honest", HONEST), ("swapped", SWAPPED)):
    runs[label] = real_run(names, "syn_ne_" + label)
    ok(runs[label]["status"] == "ready", "R1 %s: prefetch ready" % label)
    ok(not runs[label]["router"].unknown, "R1 %s: only scripted prompt families %s"
       % (label, runs[label]["router"].unknown[:2]))
    ok(runs[label]["reads"] == 0, "R1 %s: GET / generation / rendering make no provider call" % label)
types = {lbl: {k: (r["repo"].get("documents") or {}).get(n, {}).get("doc_type")
               for k, n in (HONEST if lbl == "honest" else SWAPPED).items()} for lbl, r in runs.items()}
ok(types["honest"] == types["swapped"], "R2 every document gets the same type under either naming: %s" % types)
ok(types["swapped"]["JIR"] == "JIR" and types["swapped"]["MAIL"] == "INTIMATION"
   and types["swapped"]["STMT"] == "STATEMENT" and types["swapped"]["POLICY"] == "POLICY",
   "R2 types follow content: %s" % types["swapped"])


def norm(t, sid):
    return re.sub(r"\s+", " ", str(t or "").replace(sid, "SID")).strip()


_a = norm(printed(runs["honest"]["model"]), "syn_ne_honest")
_b = norm(printed(runs["swapped"]["model"]), "syn_ne_swapped")
_i = next((i for i, (x, y) in enumerate(zip(_a, _b)) if x != y), min(len(_a), len(_b)))
ok(_a == _b, "R3 the composed Fire ILA prints the same report under either naming (first difference: %r vs %r)"
   % (_a[max(0, _i - 80):_i + 80], _b[max(0, _i - 80):_i + 80]))
ok(norm(runs["honest"]["docx"], "syn_ne_honest") == norm(runs["swapped"]["docx"], "syn_ne_swapped"),
   "R3 the DOCX text is the same under either naming")
ok(norm(runs["honest"]["pdf"], "syn_ne_honest") == norm(runs["swapped"]["pdf"], "syn_ne_swapped"),
   "R3 the PDF text is the same under either naming")
for lbl, names in (("honest", HONEST), ("swapped", SWAPPED)):
    txt = runs[lbl]["docx"] + "\n" + runs[lbl]["pdf"] + "\n" + printed(runs[lbl]["model"])
    leaked = [n for n in names.values() if n in txt or os.path.splitext(n)[0] in txt]
    ok(not leaked, "R4 %s: no file name printed in the report %s" % (lbl, leaked))
sec = {s["key"]: s for s in runs["swapped"]["model"]["sections"]}
ok("eyewitness" in sec and any("I noticed water entering the warehouse" in " ".join(b.get("quote") or [])
                               for b in sec["eyewitness"].get("blocks") or []),
   "R5 the statement named 'Policy copy' is quoted as the statement it is")
cov = str(runs["swapped"]["handed"].get("_coverage_notes") or "")
ok(RF.DOC_TYPE_REVIEW_TAG in cov and "Claim Bill.txt" in cov,
   "R6 the misleading names are named to the surveyor (DOCUMENT_TYPE_REVIEW)")
ok(RF.DOC_TYPE_REVIEW_TAG not in str(runs["honest"]["handed"].get("_coverage_notes") or ""),
   "R6 honest names: no type review note")
pkg = json.loads(runs["swapped"]["handed"].get(FE.PACKAGE_KEY) or "{}")
ok(pkg.get("survey", {}).get("our_observation_allowed") is True
   and [r["label"] for r in pkg["survey"]["records"]] == ["joint inspection report"],
   "R7 the survey record is the document whose CONTENT is a JIR (named 'Claim Bill')")
ok(all(e.get("label") not in SWAPPED.values() for e in pkg.get("chronology") or []),
   "R7 every chronology source is named by its kind, never its file name")


# ═════════════════════════════════════════════════════════════════════════════
print("P  the evidence package and the section responsibilities")
TX_DOCS = {
    "mail.pdf": dict(type="INTIMATION", text=(
        "From: Qz Claims\nSent: 29 September 2026 10:15\nTo: Surveyors\nSubject: Claim intimation\nWe hereby "
        "appoint you to survey the loss. The insured reported that on 28-09-2026 at about 10:30 PM a loaded truck "
        "hit the transformer pole at the sub-station, damaging the 63 kVA transformer."),
        fields={"cause_of_loss_short": "Loaded truck hit the transformer pole", "date_of_loss": "28-09-2026"}),
    "notes.pdf": dict(type="JIR", text=(
        "JOINT INSPECTION REPORT Date of survey: 02-10-2026. In presence of Mr. Qzam Rao, Senior Executive. "
        "63 kVA transformer tilted; HT Bushing 3 Nos broken; transformer oil leaked; LT Terminal Box bend."),
        fields={"date_of_survey": "02-10-2026", "item_quantities": [
            {"item": "HT Bushing", "quantity": "3", "unit": "Nos", "condition": "Broken"},
            {"item": "Transformer oil", "condition": "Leaked"},
            {"item": "LT Terminal Box", "quantity": "1", "unit": "No", "condition": "Bend"}]}),
    "list.pdf": dict(type="GENERAL", roles=["INVENTORY"], text=(
        "List of damaged items furnished by the insured: Radiator fins - damaged; Breather - damaged; HT Bushing "
        "3 Nos broken."),
        fields={"item_quantities": [{"item": "Radiator fins", "condition": "Damaged"},
                                    {"item": "Breather", "condition": "Damaged"},
                                    {"item": "HT Bushing", "quantity": "3", "condition": "Broken"}]}),
}
tx_repo = mkrepo(TX_DOCS)
tx_fields = case_fields(date_of_loss="28-09-2026", date_of_intimation="29-09-2026", date_of_survey="02-10-2026",
                        cause_of_loss_brief="FIRE", location_of_loss="Sub-station Ward 7, Qzcity",
                        fire_loss_location="Sub-station Ward 7, Qzcity")
tx_fields["policy_particulars"] = json.dumps({"primary": {"scope_restrictions": [
    {"subject": "T&D lines", "text": "Warranted that T&D lines are not covered", "page": 2}]}})
tx_prov = case_prov(tx_fields)
picked = RF.pick_loss_item_list(tx_repo)
tx_fields[RF.AFFECTED_ITEMS_STRUCTURED_KEY] = picked[1]
pk = FE.package(tx_repo, tx_fields, tx_prov)
ev_names = [(c["event"], c["value"], c["label"], c["kind"]) for c in pk["chronology"]]
ok(("Loss occurred (date)", "28-09-2026", "case record", "case record") in ev_names
   and any(e[0] == "Loss occurred (date)" and e[2] == "claim intimation" and e[3] == "reported" for e in ev_names),
   "P1 chronology: the case record's date AND the intimation's, each with its source and kind")
ok(any(e[0].startswith("Survey assigned") and e[1] == "29-09-2026" for e in ev_names),
   "P1 chronology: the appointing mail's own date")
ok([NG.dates_in(c["value"])[:1] for c in pk["chronology"]] == sorted(NG.dates_in(c["value"])[:1]
                                                                      for c in pk["chronology"]),
   "P1 chronology in date order")
ok(pk["survey"]["our_observation_allowed"] and pk["survey"]["records"][0]["label"] == "joint inspection report",
   "P2 our survey record: the joint inspection report, reliable")
inv_src = {r["label"] for r in pk["inventory"]}
other = {r["item"] for r in pk["other_damage"]}
ok(picked[1] == "notes.pdf" and inv_src == {"joint inspection report"}
   and {r["kind"] for r in pk["inventory"]} == {FE.OURS},
   "P3 the inventory is the printed list, recorded at our joint inspection")
ok({"Radiator fins", "Breather"} <= other and all(r["kind"] == FE.REPORTED for r in pk["other_damage"]),
   "P3 the insured's list is OTHER DAMAGE, reported, never merged: %s" % sorted(other))
ok(any(m["kind"] == FE.REPORTED and "truck" in m["value"].lower() for m in pk["mechanism"])
   and any(m["kind"] == FE.RECORD and "display value" in m.get("note", "") for m in pk["mechanism"]),
   "P4 mechanism as reported, the case record's cause a display value")
ok(pk["policy"]["scope_restrictions"][0]["subject"] == "T&D lines", "P5 the schedule's scope restriction is carried")
txt = FE.render(pk, "fire_nature_extent")
ok("SECTION RESPONSIBILITY: " + FE.RESPONSIBILITY["fire_nature_extent"] in txt and "[reported]" in txt
   and "INVENTORY" in txt and "OTHER DAMAGE RECORDED" in txt, "P6 Nature's package: its job, the inventory, other damage")
ok("FILE NAME IS AN UPLOAD LABEL" in txt and all(("file '%s'" % n) in txt or n not in txt for n in TX_DOCS),
   "P6 a file name appears only as a provenance tag (file '...')")
ok(FE.render(pk, "about_the_insured") == "" and "CHRONOLOGY" in FE.render(pk, "fire_circumstances")
   and "CHRONOLOGY" not in FE.render(pk, "fire_nature_extent"),
   "P6 each section is given what its job needs (no chronology for Nature)")


class Capture:
    def __init__(self):
        self.prompts = []

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        self.prompts.append(str(prompt))
        return ""

    def complete(self, prompt, **kw):
        return self.cached_complete(prompt)


cap = Capture()
_repo = dict(copy.deepcopy(tx_repo), _prov=tx_prov)
RN.generate_narrative(_repo, dict(tx_fields), cap, sub_type="Fire", cache_bundle=_repo["_cache_bundle"],
                      only_missing=False, keys={"fire_circumstances", "fire_nature_extent", "fire_observations",
                                                "fire_pp_cause"})
heads = {k: next((p for p in cap.prompts if marker in p), "") for k, marker in (
    ("fire_circumstances", "CIRCUMSTANCES OF LOSS"), ("fire_nature_extent", "NATURE & EXTENT OF DAMAGE"),
    ("fire_observations", "OBSERVATIONS & FINDINGS"), ("fire_pp_cause", "'CAUSE OF LOSS' for the POLICY PURVIEW"))}
ok(all("EVIDENCE PACKAGE" in p and "SECTION RESPONSIBILITY: " + FE.RESPONSIBILITY[k] in p for k, p in heads.items()),
   "P7 each Fire prose prompt carries the evidence package and its own responsibility")
ok("Survey assigned to us" in heads["fire_circumstances"] and "OTHER DAMAGE RECORDED" in heads["fire_nature_extent"],
   "P7 the circumstances prompt gets the chronology, Nature the inventory")
ok(FX.NET["calls"] == 0, "P7 zero network")


# ═════════════════════════════════════════════════════════════════════════════
print("C  cross-section consistency (the eight checks)")


def secs(circ="", nature="", obs=(), cause="", purview_extra="", items="", claim_rows=()):
    return [{"key": "claim_details", "kind": "table",
             "rows": [{"label": "AFFECTED ITEMS", "value": items}] + [{"label": a, "value": b} for a, b in claim_rows]},
            {"key": "circumstances", "kind": "paras", "paras": [circ] if circ else []},
            {"key": "nature", "kind": "paras", "paras": [nature] if nature else []},
            {"key": "observations", "kind": "bullets", "items": list(obs)},
            {"key": "purview", "kind": "subsections", "subsections": [
                {"num": "i.", "title": "CAUSE OF LOSS", "paras": [cause] if cause else []},
                {"num": "iv.", "title": "PROPERTY (ITEM COVERED)", "paras": [purview_extra] if purview_extra else []}]}]


ROWS = [{"item": "HT Bushing", "quantity": "3 Nos", "condition": "Broken", "specification": "63 kVA transformer"},
        {"item": "Transformer oil", "condition": "Leaked"},
        {"item": "LT Terminal Box", "quantity": "1 No", "condition": "Bend"}]
# 2026-10-22: a consistent report states the facts, never organised around document names
clean = secs(circ="On 28-09-2026, a loaded truck reportedly hit the transformer pole.",
             nature="The HT bushings of the 63 kVA transformer were broken and its oil leaked. Its LT terminal box showed bending.",
             obs=["The LT terminal box was bent."],
             cause="It is reported that a truck hit the transformer pole. The peril requires "
                   "confirmation.",
             purview_extra="Warranted that T&D lines are not covered - its application to this loss requires "
                           "confirmation.",
             items="HT Bushing, Transformer oil, LT Terminal Box",
             claim_rows=[("DATE OF LOSS", "28-09-2026")])
pk_clean = dict(pk, other_damage=[])
ok(FE.check(clean, ROWS, tx_fields, pk_clean) == [], "C0 a consistent report: no finding %s"
   % FE.check(clean, ROWS, tx_fields, pk_clean))
f1 = FE.check(secs(nature="The 100 kVA transformer's HT bushings were broken.", items="HT Bushing",
                   claim_rows=[("DATE OF LOSS", "28-09-2026")]), ROWS, tx_fields, pk_clean)
ok("CAPACITY_DIFFERS" in codes(f1), "C1 a capacity the table does not state is named: %s" % f1)
f1b = FE.check(secs(nature="The 63 kVA transformer's HT bushings were broken.", items="HT Bushing"),
               ROWS, dict(tx_fields, fire_spec_conflicts=json.dumps([{"unit": "kVA", "readings": [
                   {"value": "63", "docs": ["a"]}, {"value": "100", "docs": ["b"]}]}])), pk_clean)
ok("CAPACITY_DIFFERS" not in codes(f1b), "C1 a rating the documents dispute is a recorded conflict, not a finding")
f1c = FE.check(secs(circ="The vehicle RS-19-GC-1716 hit the pole.", items="HT Bushing",
                    claim_rows=[("VEHICLE", "RJ-19-GC-1716")]), ROWS, tx_fields, pk_clean)
ok("IDENTIFIER_VARIANT" in codes(f1c), "C1 an identifier read two ways across sections is named")
pk_other = dict(pk_clean, other_damage=[{"item": "Radiator fins", "condition": "Damaged", "label": "inventory",
                                         "kind": FE.REPORTED, "document": "list.pdf"},
                                        {"item": "HT Bushings", "condition": "Broken", "label": "inventory",
                                         "kind": FE.REPORTED, "document": "list.pdf"}])
f2 = FE.check(secs(nature="The radiator fins were damaged.", items="HT Bushing"), ROWS, tx_fields, pk_other)
ok("NATURE_COMPONENT_NOT_IN_TABLE" in codes(f2) and "COMPONENT_NOT_IN_TABLE" in codes(f2),
   "C2/C3 a component only another list records: named in Nature (unattributed) and missing from the table")
ok(not any("HT Bushings" in f["detail"] for f in f2 if f["code"] == "COMPONENT_NOT_IN_TABLE"),
   "C3 'HT Bushings' is the table's 'HT Bushing' (inflection), never an omission")
f2b = FE.check(secs(nature="As per the list of damaged items furnished by the insured, the radiator fins were "
                           "damaged.", items="HT Bushing"), ROWS, tx_fields, pk_other)
ok("NATURE_COMPONENT_NOT_IN_TABLE" not in codes(f2b), "C2 the same component attributed to its document is fine")
pk_nosurvey = dict(pk_clean, survey=dict(pk_clean["survey"], our_observation_allowed=False))
f4 = FE.check(secs(obs=["We observed that the bushings were broken."]), ROWS, tx_fields, pk_nosurvey)
ok("OBSERVATION_WITHOUT_SURVEY_RECORD" in codes(f4), "C4 our observation without a survey record of ours is named")
ok("OBSERVATION_WITHOUT_SURVEY_RECORD" not in codes(FE.check(secs(obs=["We observed that the bushings were "
                                                                      "broken."]), ROWS, tx_fields, pk_clean)),
   "C4 with our reliable survey record: no finding")
sup = {"version": NG.VERSION, "sentences": [
    {"section": "fire_observations", "status": "kept", "text": "The truck hit the pole at full speed.",
     "claims": [{"support_type": "SUPPORTED", "source_document": "mail.pdf"}]},
    {"section": "fire_observations", "status": "kept", "text": "As reported, the truck hit the pole.",
     "claims": [{"support_type": "SUPPORTED", "source_document": "mail.pdf"}]},
    {"section": "fire_nature_extent", "status": "kept", "text": "The HT bushings were broken.",
     "claims": [{"support_type": "SUPPORTED", "source_document": "notes.pdf"}]}]}
f5 = FE.check(clean, ROWS, dict(tx_fields, _narrative_support=json.dumps(sup)), pk_clean)
ok([f["detail"][:40] for f in f5 if f["code"] == "ALLEGATION_AS_FINDING"]
   == ["'The truck hit the pole at full speed.' "], "C5 only the unattributed reported account is named: %s" % f5)
f6 = FE.check(secs(cause="The peril requires confirmation.", items="HT Bushing"), ROWS, tx_fields, pk_clean)
ok("POLICY_TERM_NOT_ADDRESSED" in codes(f6), "C6 a scope restriction the purview never addresses is named")
pk_terms = dict(pk_clean, policy=dict(pk_clean["policy"], applicable_terms=[
    {"list": "exclusions", "name": "Electrical breakdown exclusion"}]))
f6b = FE.check(clean, ROWS, tx_fields, pk_terms)
ok(any("Electrical breakdown exclusion" in f["detail"] for f in f6b), "C6 an exclusion judged to apply must be addressed")
f7 = FE.check(secs(circ="The loss occurred on 27-09-2026 when the truck hit the pole.", items="HT Bushing",
                   claim_rows=[("DATE OF LOSS", "28-09-2026")]), ROWS, tx_fields, pk_clean)
ok("DATE_OF_LOSS_DIFFERS" in codes(f7), "C7 an occurrence dated off the date of loss is named")
f7b = FE.check(secs(circ="The loss occurred on 27-09-2026.", claim_rows=[("DATE OF LOSS", "28-09-2026")]),
               ROWS, dict(tx_fields, _fact_conflicts="FACT_CONFLICT: date of loss - 27-09-2026 (a) / 28-09-2026 (b)"),
               pk_clean)
ok("DATE_OF_LOSS_DIFFERS" not in codes(f7b), "C7 a date the documents dispute is already a named conflict")
f7c = FE.check(secs(nature="The HT bushing was damaged, 5 Nos in all.", items="HT Bushing"), ROWS, tx_fields, pk_clean)
ok("QUANTITY_DIFFERS" in codes(f7c), "C7 a quantity the table states differently is named")
f8 = FE.check(secs(circ="On 28-09-2026 a truck hit the pole.", nature="On 28-09-2026 the transformer was damaged.",
                   claim_rows=[("DATE OF LOSS", "28-09-2026")]), ROWS, tx_fields, pk_clean)
ok("CHRONOLOGY_REPEATED" in codes(f8, "nature"), "C8 the dated incident retold in Nature is named")
ROWS4 = ROWS + [{"item": "Radiator fins", "condition": "Damaged"}]
f8b = FE.check(secs(obs=["The HT bushing, the transformer oil, the LT terminal box and the radiator fins were "
                         "damaged."]), ROWS4, tx_fields, pk_clean)
ok("INVENTORY_REPEATED" in codes(f8b, "observations"), "C8 a section re-listing the table is named")
print("     findings:", f8b)
lines = FE.note_lines(f8b)
ok(lines and all(l.startswith(FE.TAG) and ";" not in l for l in lines), "C9 one '; '-free surveyor note per finding")
_wn = FE.with_notes("OTHER: x; NARRATIVE_CONSISTENCY: old", f8b)
ok(_wn.startswith("OTHER: x; NARRATIVE_CONSISTENCY: ") and "NARRATIVE_CONSISTENCY: old" not in _wn
   and _wn.count(FE.TAG) == len(f8b),
   "C9 the check replaces its own notes, keeps every other")


# ═════════════════════════════════════════════════════════════════════════════
print("D  narrative verification: claimed source, surveyor edits reviewed")
ev = NG.Evidence([("notes.pdf", 1, "Joint inspection: HT bushing broken, oil leaked."),
                  ("mail.pdf", 1, "The insured reported that a truck hit the pole.")],
                 doc_types={"notes.pdf": "JIR", "mail.pdf": "INTIMATION"},
                 doc_labels={"notes.pdf": "joint inspection report", "mail.pdf": "claim intimation"}, fire_ila=True)
_, recs = NG.guard_text("As recorded in the joint inspection report, the HT bushing was broken.", ev, {"impact"},
                        "fire_nature_extent")
kept = [r for r in recs if r["status"] == "kept"]
ok(kept and kept[0].get("claimed_source") == "joint inspection report"
   and kept[0].get("recorded_in") == ["joint inspection report"] and kept[0].get("recorded_docs") == ["notes.pdf"],
   "D1 the sentence's claimed source beside the documents whose text records it: %s"
   % ({k: kept[0].get(k) for k in ("claimed_source", "recorded_in", "recorded_docs")} if kept else None))
edit = "We observed that the transformer burnt completely in the fire."
fe = {"fire_observations": edit, "cause_of_loss_brief": "Truck hit the pole"}
pv = {"fire_observations": {"source": "manual"}}
rr = NG.review_edits(fe, pv, NG.Evidence([("mail.pdf", 1, "The insured reported that a truck hit the pole.")],
                                         doc_types={"mail.pdf": "INTIMATION"}, fire_ila=True))
ok(fe["fire_observations"] == edit, "D2 the surveyor's own text is never changed")
ok(rr and all(r["status"] == "review" for r in rr) and NG.EDIT_TAG in fe.get("_coverage_notes", ""),
   "D2 its unsupported claims are named for review (NARRATIVE_EDIT_REVIEW): %s" % [r["reason"][:50] for r in rr])


# ═════════════════════════════════════════════════════════════════════════════
print("F  scenarios through the read-path guard, the composer and the check")


def scenario(name, docs, fields, narrative, expect_removed=(), expect_kept=(), expect_codes=(), absent_codes=(),
             expect_conflict=None):
    repo = mkrepo(docs)
    f = case_fields(**fields)
    # the documented cause as the prefetch's exact-field filler maps it (fill_exact_fields)
    f.setdefault("cause_of_loss_short", next((d["fields"]["cause_of_loss_short"] for d in docs.values()
                                              if (d.get("fields") or {}).get("cause_of_loss_short")), ""))
    f.update(narrative)
    prov = case_prov(f)
    RF.reconcile_facts(repo, f, prov)          # the prefetch's COMMON reconciliation (fill_exact_fields)
    f2, model = read_path(repo, f, prov)
    rm = json.loads(f2.get(NG.REMOVED_KEY) or "[]")
    removed_txt = " ".join(r.get("text", "") for r in rm)
    for frag in expect_removed:
        ok(frag in removed_txt, "%s: removed - %s" % (name, frag))
    out = printed(model)
    for frag in expect_kept:
        ok(frag in re.sub(r"\s+", " ", out), "%s: printed - %s" % (name, frag))
    for frag in expect_removed:
        ok(frag not in re.sub(r"\s+", " ", out), "%s: never printed - %s" % (name, frag))
    fs = findings_of(model)
    for c in expect_codes:
        ok(c in codes(fs), "%s: finding %s (%s)" % (name, c, sorted(codes(fs))))
    for c in absent_codes:
        ok(c not in codes(fs), "%s: no %s finding" % (name, c))
    if expect_conflict:
        ok(expect_conflict in str(f2.get("_fact_conflicts") or ""), "%s: conflict named - %s" % (name, expect_conflict))
    ok(FE.TAG not in out and "NARRATIVE_CLAIM_REMOVED" not in out, "%s: no surveyor note is printed" % name)
    return f2, model, fs


# F1 transformer impact: the department is not the peril, the insured's list is other damage
scenario("F1 transformer impact", TX_DOCS,
         dict(date_of_loss="28-09-2026", date_of_intimation="29-09-2026", date_of_survey="02-10-2026",
              cause_of_loss_brief="FIRE", location_of_loss="Sub-station Ward 7, Qzcity",
              fire_loss_location="Sub-station Ward 7, Qzcity"),
         {"fire_circumstances": ("As reported in the claim intimation, on 28-09-2026 at about 10:30 PM a loaded truck "
                                 "hit the transformer pole at the sub-station. The transformer then caught fire and "
                                 "burnt completely."),
          "fire_nature_extent": "The radiator fins and the breather were damaged.",
          "fire_observations": "- As recorded in the joint inspection report, the HT bushings were broken.",
          "fire_pp_cause": "The claim documents report that a loaded truck hit the transformer pole."},
         expect_removed=("caught fire and burnt completely",),
         expect_kept=("a loaded truck hit the transformer pole",),
         expect_codes=("COMPONENT_NOT_IN_TABLE", "NATURE_COMPONENT_NOT_IN_TABLE", "ALLEGATION_AS_FINDING"),
         expect_conflict="cause of loss (peril)")

# F2 machinery-breakdown-related property loss: a cause only the insured reports stays reported
MB_DOCS = {
    "intimation.pdf": dict(type="INTIMATION", text=(
        "From: Qz Claims\nSent: 11 October 2026 09:00\nTo: Surveyors\nSubject: Claim intimation\nThe insured "
        "reported that on 10-10-2026 the 75 kW pump motor stopped and its winding burnt due to an internal "
        "electrical fault."), fields={"cause_of_loss_short": "Winding burnt due to internal electrical fault",
                                      "date_of_loss": "10-10-2026"}),
    "repairer.pdf": dict(type="GENERAL", roles=["TECHNICAL_REPORT"], text=(
        "Repairer's inspection report: 75 kW pump motor - stator winding burnt; bearings worn. Rewinding required."),
        fields={"item_quantities": [{"item": "Stator winding", "condition": "Burnt"},
                                    {"item": "Bearings", "condition": "Worn"}]}),
}
scenario("F2 MB-related loss", MB_DOCS,
         dict(date_of_loss="10-10-2026", date_of_intimation="11-10-2026", cause_of_loss_brief="Fire",
              location_of_loss="Pump house, Qzpur", fire_loss_location="Pump house, Qzpur"),
         {"fire_circumstances": ("As reported in the claim intimation, on 10-10-2026 the pump motor stopped and its "
                                 "winding burnt."),
          "fire_nature_extent": "The stator winding of the 75 kW pump motor was burnt and its bearings were worn.",
          "fire_observations": "- We observed that the winding had melted completely.",
          "fire_pp_cause": "The motor failed because of an internal electrical fault."},
         expect_removed=("We observed that the winding had melted completely",),
         expect_codes=("ALLEGATION_AS_FINDING",))

# F3 fire-damaged stock: our joint inspection records the damage; a damage detail beyond it goes
STOCK_DOCS = {
    "jir.pdf": dict(type="JIR", text=(
        "JOINT INSPECTION REPORT Date of survey: 06-10-2026. Fire in the godown. Readymade garments stock burnt "
        "- 40 bundles; cardboard cartons burnt - 25 Nos; steel racks - 4 Nos damaged."),
        fields={"date_of_survey": "06-10-2026", "item_quantities": [
            {"item": "Readymade garments stock", "quantity": "40", "unit": "bundles", "condition": "Burnt"},
            {"item": "Cardboard cartons", "quantity": "25", "unit": "Nos", "condition": "Burnt"},
            {"item": "Steel racks", "quantity": "4", "unit": "Nos", "condition": "Damaged"}]}),
    "mail.pdf": dict(type="INTIMATION", text=(
        "From: Qz Claims\nSent: 05 October 2026 08:00\nTo: Surveyors\nSubject: Fire claim\nThe insured reported a "
        "fire in the godown on 04-10-2026."), fields={"cause_of_loss_short": "Fire in the godown",
                                                       "date_of_loss": "04-10-2026"}),
}
scenario("F3 fire stock", STOCK_DOCS,
         dict(date_of_loss="04-10-2026", date_of_intimation="05-10-2026", date_of_survey="06-10-2026",
              cause_of_loss_brief="Fire", location_of_loss="Godown, Qzpur", fire_loss_location="Godown, Qzpur"),
         {"fire_circumstances": "As reported in the claim intimation, a fire broke out in the godown on 04-10-2026.",
          "fire_nature_extent": ("As recorded in the joint inspection report, the readymade garments stock and the "
                                 "cardboard cartons were burnt and the steel racks were damaged."),
          "fire_observations": ("- We observed that the steel racks were damaged.\n- The garments were charred "
                                "beyond recognition and had melted into lumps."),
          "fire_pp_cause": "The documents record a fire in the godown; its cause is not established."},
         expect_removed=("charred beyond recognition",),
         expect_kept=("the steel racks were damaged",),
         absent_codes=("OBSERVATION_WITHOUT_SURVEY_RECORD", "COMPONENT_NOT_IN_TABLE"))

# F4 flood: no survey record of ours -> no observation of ours; fire language for a flood goes
FLOOD_DOCS = {
    "mail.pdf": dict(type="INTIMATION", text=(
        "From: Qz Claims\nSent: 02 October 2026 12:00\nTo: Surveyors\nSubject: Flood claim\nThe insured reported "
        "that flood water entered the shop on 01-10-2026 and damaged the stock of footwear."),
        fields={"cause_of_loss_short": "Flood water entered the shop", "date_of_loss": "01-10-2026"}),
    "list.pdf": dict(type="GENERAL", roles=["INVENTORY"], text=(
        "List of damaged items: Footwear stock - 60 pairs - wet; Display shelves - 2 Nos - wet."),
        fields={"item_quantities": [{"item": "Footwear stock", "quantity": "60", "unit": "pairs", "condition": "Wet"},
                                    {"item": "Display shelves", "quantity": "2", "unit": "Nos", "condition": "Wet"}]}),
}
_, fmodel, _ = scenario(
    "F4 flood", FLOOD_DOCS,
    dict(date_of_loss="01-10-2026", date_of_intimation="02-10-2026", cause_of_loss_brief="Flood",
         location_of_loss="Shop 3, Qzpur Market", fire_loss_location="Shop 3, Qzpur Market"),
    {"fire_circumstances": "As reported in the claim intimation, flood water entered the shop on 01-10-2026.",
     "fire_nature_extent": ("As per the list of damaged items furnished by the insured, the footwear stock and the "
                            "display shelves were wet. The stock was burnt and covered in soot."),
     "fire_observations": "- We observed a water mark at 3 feet on the shop walls.",
     "fire_pp_cause": "The documents report that flood water entered the shop."},
    expect_removed=("The stock was burnt and covered in soot", "We observed a water mark"),
    expect_kept=("the footwear stock and the display shelves were wet",))

# F5 several assets and locations: both transformers in the table, no false capacity finding
MULTI_DOCS = {
    "jir.pdf": dict(type="JIR", text=(
        "JOINT INSPECTION REPORT Date of survey: 09-10-2026. Site A: 63 kVA transformer - HT bushing broken. "
        "Site B: 100 kVA transformer - radiator damaged."),
        fields={"date_of_survey": "09-10-2026", "item_quantities": [
            {"item": "63 kVA transformer HT bushing", "category": "Site A", "condition": "Broken"},
            {"item": "100 kVA transformer radiator", "category": "Site B", "condition": "Damaged"}]}),
    "mail.pdf": dict(type="INTIMATION", text=(
        "From: Qz Claims\nSent: 08 October 2026 10:00\nTo: Surveyors\nSubject: Claim\nThe insured reported storm "
        "damage at two sub-stations on 07-10-2026."), fields={"cause_of_loss_short": "Storm damage",
                                                                "date_of_loss": "07-10-2026"}),
}
scenario("F5 several assets / locations", MULTI_DOCS,
         dict(date_of_loss="07-10-2026", date_of_intimation="08-10-2026", date_of_survey="09-10-2026",
              cause_of_loss_brief="Storm", location_of_loss="Sub-stations A and B, Qzpur",
              fire_loss_location="Sub-stations A and B, Qzpur"),
         {"fire_circumstances": "As reported in the claim intimation, a storm damaged two sub-stations on 07-10-2026.",
          "fire_nature_extent": ("As recorded in the joint inspection report, the HT bushing of the 63 kVA "
                                 "transformer at site A was broken and the radiator of the 100 kVA transformer at "
                                 "site B was damaged."),
          "fire_observations": "- As recorded in the joint inspection report, both sites were inspected.",
          "fire_pp_cause": "The documents report storm damage at two sub-stations."},
         expect_kept=("63 kVA transformer at site A", "100 kVA transformer at site B"),
         absent_codes=("CAPACITY_DIFFERS", "COMPONENT_NOT_IN_TABLE"))

# F6 conflicting accounts: two documents date the loss differently -- named, never chosen
CONF_DOCS = {
    "mail.pdf": dict(type="INTIMATION", text=(
        "From: Qz Claims\nSent: 29 September 2026 10:00\nTo: Surveyors\nSubject: Claim\nThe insured reported "
        "that the shutter was found broken on 28-09-2026."), fields={"date_of_loss": "28-09-2026",
                                                                       "cause_of_loss_short": "Shutter broken"}),
    "police.pdf": dict(type="POLICE", text=(
        "FIRST INFORMATION REPORT FIR No 12/2026. The complainant stated that the shutter was broken on the night "
        "of 27-09-2026."), fields={"date_of_loss": "27-09-2026", "cause_of_loss_short": "Shutter broken"}),
}
_f6, _m6, _fs6 = scenario(
    "F6 conflicting accounts", CONF_DOCS,
    dict(date_of_loss="28-09-2026", date_of_intimation="29-09-2026", cause_of_loss_brief="Burglary",
         location_of_loss="Shop 9, Qzpur", fire_loss_location="Shop 9, Qzpur"),
    {"fire_circumstances": ("As reported in the claim intimation, the shutter was found broken on 28-09-2026; the "
                            "police complaint records the night of 27-09-2026."),
     "fire_nature_extent": "The shutter of the shop was broken.",
     "fire_observations": "- The police complaint records the shutter as broken.",
     "fire_pp_cause": "The documents differ on the date of the incident, which requires confirmation."},
    expect_conflict="date of loss")
pk6 = json.loads(_f6.get(FE.PACKAGE_KEY) or "{}")
dated = {(c["value"], c["label"]) for c in pk6.get("chronology") or [] if c["event"] == "Loss occurred (date)"}
ok({("28-09-2026", "claim intimation"), ("27-09-2026", "police complaint")} <= dated,
   "F6 the package keeps both dates with their sources, never one chosen: %s" % sorted(dated))
ok("DATE_OF_LOSS_DIFFERS" not in codes(_fs6),
   "F6 a date the documents dispute is already a named conflict, not a consistency finding")
ok(any("date of loss" in str(c).lower() for c in pk6.get("conflicts") or []),
   "F6 the conflict reaches the package the narrative is written from")


# ═════════════════════════════════════════════════════════════════════════════
print("W  wiring: the Builder hand-over and the client's report")
c = FX.fire_case()
handed = R.fire_builder_fields(dict(c["fields"], **{FE.PACKAGE_KEY: json.dumps(pk_clean)}), c["prov"])
ok(FE.FINDINGS_KEY in handed and isinstance(json.loads(handed[FE.FINDINGS_KEY]), list),
   "W1 the Builder is handed the consistency findings")
ok({FE.FINDINGS_KEY, FE.PACKAGE_KEY} <= R._JSON_PAYLOAD_KEYS,
   "W1 the package and the findings are machine records (never formatted as report text)")
_ev_src = __import__("inspect").getsource(NG.evidence_for)
ok("_fire_evidence_package" in _ev_src and "_narrative_consistency" in _ev_src,
   "W2 the package and its findings are never a source a claim is located in")
_fe_src = __import__("inspect").getsource(FE)
for lit in ("04508", "04516", "Bikaner", "BIKANER", "Dilip", "Jaipur", "MUR/12", "RJ-19"):
    ok(lit not in _fe_src, "W3 no case literal %r in fire_evidence" % lit)

print("\nFire ILA narrative engine: %d checks, %d failed" % (CHECKS, len(FAILS)))
for f in FAILS:
    print("  FAILED:", f)
sys.exit(1 if FAILS else 0)
