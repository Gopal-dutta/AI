"""Synthetic Fire case for the incremental-ingestion / Re-Extract / multi-visit pass, offline.

The REAL path with every external edge stubbed:
  POST /upload (the endpoint itself)  -> ingestion (text extraction, chunking, a FAKE
  embedding model, a local Qdrant in a temp folder) -> the upload's background report work
  -> the prefetch (build_repo, fill, relevance, the common narrative) -> the explicit
  narrative -> GET -> generation -> DOCX + PDF.
The provider is a scripted router: an extraction is answered for the document the prompt
names, a narrative section by its heading, and every call is counted by KIND. The scripted
"model" writes from what the prompt / cached bundle actually carries (a section mentions a
fact only when the evidence it is handed holds it), so a stale input shows in the output.
Nothing here names a real case, insurer or insured; nothing touches real storage.
"""
from __future__ import annotations

import asyncio
import copy
import io
import json
import os
import re
import sys
import tempfile
import threading
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _report_quality_fixture as FX                      # noqa: E402

BASE = Path(tempfile.mkdtemp(prefix="akg_incremental_"))
FX.offline(str(BASE))
for _d in ("doc_repo", "field_cache", "storage", "uploads", "reports", "report_count", "vector_db", "ocr_cache"):
    (BASE / _d).mkdir(exist_ok=True)
os.environ.update(
    DOC_REPO_DIR=str(BASE / "doc_repo"), FIELD_CACHE_DIR=str(BASE / "field_cache"),
    STORAGE_DIR=str(BASE / "storage"), VECTOR_DB_DIR=str(BASE / "vector_db"),
    OCR_CACHE_DIR=str(BASE / "ocr_cache"), POLICY_ENGINE="v1", LLM_MODE="cloud",
    QDRANT_MODE="local", AUTO_SUMMARY_ENABLED="false", LIGHT_INGEST="true",
    REPORT_PREFETCH_ENABLED="true", REPORT_PREFETCH_LAZY="false", OCR_CLOUD_PROVIDER="none",
    LLM_LEDGER_ENABLED="false", STRICT_PROVIDER_SINGLE_ATTEMPT="0")

import backend.db.chat_db as CDB                          # noqa: E402
import backend.db.user_overrides_db as UO                 # noqa: E402
import backend.db.report_jobs_db as JDB                   # noqa: E402
for _m in (CDB, UO, JDB):
    _m._DB_PATH = str(BASE / "storage" / "chat.db")       # never the real chat / overrides store
import backend.rag.report_prefetch as RP                  # noqa: E402
RP._report_count_dir = lambda sid: str(BASE / "report_count" / sid)
import backend.rag.business_lookup as BL                  # noqa: E402
BL.lookup_insured_business = lambda name: ""
import backend.llm.router as RT                           # noqa: E402
import backend.rag.ingestion as ING                       # noqa: E402
import backend.rag.doc_repo as DR                         # noqa: E402
import backend.api.upload as U                            # noqa: E402
from backend.api import report as R                       # noqa: E402
from backend.rag.embedding_factory import get_embed_dim   # noqa: E402


# ── the fake embedding model: deterministic vectors, every text counted ──────
class FakeEmbed:
    def __init__(self):
        self.texts = []

    def get_text_embedding_batch(self, texts, **_k):
        self.texts.extend(texts)
        dim = get_embed_dim()
        out = []
        for t in texts:
            h = abs(hash(t)) % 997
            v = [0.0] * dim
            v[h % dim] = 1.0
            v[(h * 7 + 3) % dim] = 0.5
            out.append(v)
        return out

    def get_query_embedding(self, text):
        return self.get_text_embedding_batch([text])[0]

    get_text_embedding = get_query_embedding


EMBED = FakeEmbed()
ING.get_embedding_model = lambda: EMBED


class _SyncThread:
    """upload.py's background report work runs inline: a test then sees its result."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, **_k):
        self._t, self._a, self._k = target, args, kwargs or {}

    def start(self):
        if self._t:
            self._t(*self._a, **self._k)

    def join(self, *_a):
        return None


U.threading = types.SimpleNamespace(Thread=_SyncThread, Lock=threading.Lock, RLock=threading.RLock)


# ── the synthetic case (no real case, insurer or insured) ─────────────────────
INSURED = "Qzeta Agro Processors Private Limited"
INSURER = "Qzeta General Insurance Limited"
POLICY_NO = "QZ/SFSP/2026/7711"
PLACE = "Plot 12, Qzpur Industrial Estate, Qzpur 400701"

MAIL = ("From: Qz Claims Desk\nSent: 21 July 2026 10:05\nTo: Property Claims Surveyors\n"
        "Subject: Claim intimation - fire loss at Qzeta Agro Processors\nDear Sir, We hereby appoint you to "
        "carry out the survey of the captioned claim under policy " + POLICY_NO + ". The insured reported "
        "that on 20-07-2026 at about 2:30 PM a fire occurred in the rooftop solar inverter room at " + PLACE
        + ", affecting the inverter and solar modules.\nRegards, Claims Desk")
POLICY = ("POLICY SCHEDULE\nStandard Fire and Special Perils Policy\nPolicy No: " + POLICY_NO + "\n"
          "Insured Name: " + INSURED + "\nPeriod of Insurance: 01-04-2026 to 31-03-2027\n"
          "Risk Location: " + PLACE + "\nOccupancy: Agro processing unit\n"
          "Sum Insured: Building Rs. 2,00,00,000; Plant and Machinery including rooftop solar plant "
          "Rs. 1,50,00,000; Stock Rs. 50,00,000\nExcess: 5% of claim amount subject to minimum Rs. 10,000\n"
          "Warranties and exclusions as per policy wordings.")
JIR1 = ("JOINT INSPECTION REPORT\nDate of survey: 25-07-2026\nPlace held at: " + PLACE + "\n"
        "Held in presence of: Mr. Qzaran Mehta, Plant Manager\nObservations: the 50 kW solar inverter was found "
        "burnt externally; 8 Nos solar PV modules were found damaged with cracked glass and burn marks; the "
        "walls of the inverter room were covered with soot; the internal condition of the inverter could "
        "not be verified as the unit had not been dismantled; testing of the inverter is pending.")
STATEMENT = ("Statement of eyewitness\nI am the plant manager of the unit. On 20-07-2026 at about 2:30 PM I "
             "noticed smoke coming out of the rooftop inverter room. I switched off the main breaker and "
             "informed the fire brigade. I did not see any flames myself.")
JIR2 = ("JOINT INSPECTION REPORT (RE-INSPECTION)\nDate of survey: 06-08-2026\nPlace held at: " + PLACE + "\n"
        "Held in presence of: Mr. Qzaran Mehta, Plant Manager\nObservations: the inverter was dismantled in "
        "our presence and its IGBT power module and DC capacitor bank were found burnt internally; on "
        "re-inspection 12 Nos solar PV modules were found damaged in total, 4 more modules with micro-cracks "
        "identified by EL testing; the insured has ordered a replacement inverter and its installation is "
        "pending.")
MOM3 = ("MINUTES OF MEETING\nDate of meeting: 20-08-2026\nPlace held at: " + PLACE + " (site)\n"
        "Persons present: Mr. Qzaran Mehta, Plant Manager, representing the insured\nDiscussion: we visited "
        "the site and verified that the replacement inverter had been installed; its commissioning test "
        "remains pending; the damaged inverter and the 12 damaged modules were kept aside as salvage.")
CALL_NOTE = ("From: Qz Claims Desk\nSent: 10 August 2026 16:40\nTo: Property Claims Surveyors\n"
             "Subject: Telephonic discussion\nDear Sir, Further to our telephonic discussion today, we propose "
             "to visit the site again on 28-08-2026.\nRegards, Claims Desk")

DOCS = {
    "01-Claim intimation.txt": MAIL,
    "02-Policy schedule.txt": POLICY,
    "03-JIR first visit.txt": JIR1,
    "04-Statement of plant manager.txt": STATEMENT,
    "05-JIR second visit.txt": JIR2,
    "06-MOM third visit.txt": MOM3,
    "07-Telephonic note.txt": CALL_NOTE,
}
FIRST = ("01-Claim intimation.txt", "02-Policy schedule.txt", "03-JIR first visit.txt",
         "04-Statement of plant manager.txt")
# Five more claim-side documents (kept apart from DOCS, so the sections that upload every
# DOCS entry are unchanged): with FIRST and the telephonic note they make a TEN-document
# first upload; the second JIR is the eleventh.
MORE_DOCS = {
    "08-Claim form.txt": ("CLAIM FORM - FIRE\nPolicy No: " + POLICY_NO + "\nName of the insured: " + INSURED
                          + "\nDate of loss: 20-07-2026\nAmount claimed: Rs. 16,80,000\nDescription of loss: fire "
                          "in the rooftop solar inverter room; solar inverter and solar PV modules damaged."),
    "09-Fire brigade report.pdf": ("FIRE BRIGADE REPORT\nQzpur Fire Station\nReport No: FB/QZ/2026/118\nCall "
                                   "received: 20-07-2026 at 2:42 PM\nFire tender arrived: 3:01 PM\nFire "
                                   "extinguished: 3:35 PM\nPremises: rooftop inverter room at " + PLACE + "\n"
                                   "Remarks: fire confined to the inverter room."),
    "10-Repair quotation.txt": ("QUOTATION\nQzolar Power Services\nQuotation No: QPS/Q/2026/052 dated "
                                "28-07-2026\nFor: " + INSURED + "\nRepair / replacement of the damaged 50 kW "
                                "solar inverter and solar PV modules\nTotal quoted amount: Rs. 14,20,000"),
    "11-Inverter purchase invoice.txt": ("TAX INVOICE\nQzolar Systems\nInvoice No: QZ-INV-4471\nInvoice Date: "
                                         "12-02-2024\nBuyer: " + INSURED + "\n50 kW grid-tied solar inverter, "
                                         "1 No\nInvoice amount: Rs. 4,85,000"),
    "12-Electrical contractor letter.txt": ("Qzap Electricals\nTo: " + INSURED + "\nSubject: Inspection of the "
                                            "rooftop solar installation\nDate: 23-07-2026\nWe inspected the "
                                            "rooftop solar installation after the fire. The AC distribution "
                                            "board and the earthing were found intact. The inverter is to be "
                                            "inspected by the OEM."),
}
TEN = FIRST + ("07-Telephonic note.txt",) + tuple(MORE_DOCS)

_ITEMS1 = [{"item": "Solar PV module", "quantity": "8", "unit": "Nos",
            "condition": "Damaged - cracked glass and burn marks", "verification_status": "OBSERVED"},
           {"item": "Solar inverter 50 kW", "quantity": "1", "unit": "No", "condition": "Burnt externally",
            "verification_status": "OBSERVED"}]
_ITEMS2 = [{"item": "Solar PV module", "quantity": "12", "unit": "Nos",
            "condition": "Damaged - 4 more modules with micro-cracks identified by EL testing",
            "verification_status": "OBSERVED"},
           {"item": "Solar inverter 50 kW", "quantity": "1", "unit": "No",
            "condition": "Dismantled - burnt internally", "verification_status": "OBSERVED"},
           {"item": "IGBT power module", "quantity": "1", "unit": "No", "condition": "Burnt internally",
            "verification_status": "OBSERVED"},
           {"item": "DC capacitor bank", "quantity": "1", "unit": "Set", "condition": "Burnt internally",
            "verification_status": "OBSERVED"}]
ANSWERS = {
    "01-Claim intimation.txt": {"date_of_loss": "20-07-2026", "intimation_date": "21-07-2026",
                                "cause_of_loss_short": "Fire in the rooftop solar inverter room",
                                "location_of_loss": PLACE, "time_of_loss": "about 2:30 PM"},
    "03-JIR first visit.txt": {"date_of_survey": "25-07-2026", "place_held_at": PLACE,
                               "held_in_presence_of": "Mr. Qzaran Mehta, Plant Manager",
                               "date_of_loss": "20-07-2026", "item_quantities": _ITEMS1},
    "04-Statement of plant manager.txt": {"statement_by": "Plant Manager",
                                          "statement_summary": "noticed smoke from the inverter room"},
    "05-JIR second visit.txt": {"date_of_survey": "06-08-2026", "place_held_at": PLACE,
                                "held_in_presence_of": "Mr. Qzaran Mehta, Plant Manager",
                                "item_quantities": _ITEMS2},
    "06-MOM third visit.txt": {"meeting_date": "20-08-2026", "survey_locations": [PLACE],
                               "attendees": [{"name": "Qzaran Mehta", "designation": "Plant Manager",
                                              "representing": "the insured"}],
                               "decisions": ["replacement inverter installed; commissioning test pending"]},
    "07-Telephonic note.txt": {"intimation_date": "10-08-2026"},
    "08-Claim form.txt": {"claim_bill_amount": "16,80,000", "date_of_loss": "20-07-2026"},
    "09-Fire brigade report.pdf": {"key_values": {"Report No": "FB/QZ/2026/118",
                                                  "Call received": "20-07-2026 at 2:42 PM",
                                                  "Fire extinguished": "3:35 PM"}},
    "10-Repair quotation.txt": {"repair_estimate": "14,20,000", "invoice_no": "QPS/Q/2026/052",
                                "supplier": "Qzolar Power Services"},
    "11-Inverter purchase invoice.txt": {"invoice_no": "QZ-INV-4471", "invoice_date": "12-02-2024",
                                         "invoice_amount": "4,85,000", "supplier": "Qzolar Systems"},
    "12-Electrical contractor letter.txt": {"key_values": {"Inspection date": "23-07-2026",
                                                           "AC distribution board": "found intact"}},
}
POLICY_FACTS = {"policy_no": POLICY_NO, "policy_period": "01-04-2026 to 31-03-2027", "insured": INSURED,
                "insurer": INSURER, "type_of_policy": "Standard Fire and Special Perils Policy",
                "risk_location": PLACE, "occupancy": "Agro processing unit"}
POLICY_STRUCTURE = {"facts": POLICY_FACTS, "sum_insured_rows": [
    {"description": "Building", "amount": "2,00,00,000", "level": 1, "section": "Section I",
     "value_kind": "main_si"},
    {"description": "Plant and Machinery including rooftop solar plant", "amount": "1,50,00,000", "level": 1,
     "section": "Section I", "value_kind": "main_si"},
    {"description": "Stock", "amount": "50,00,000", "level": 1, "section": "Section I", "value_kind": "main_si"}],
    "excess": [{"claim_type": "All claims", "text": "5% of claim amount subject to minimum Rs. 10,000",
                "section": "Section I"}]}
STATEMENT_ANSWER = {"found": True, "statements": [{
    "maker_name": "", "maker_role": "Plant Manager", "statement_date": "", "source_language": "English",
    "segments": [{"page": 1, "kind": "heading", "original": "Statement of eyewitness",
                  "english": "Statement of eyewitness", "unclear": []},
                 {"page": 1, "kind": "body", "original": STATEMENT.split("\n", 1)[1],
                  "english": STATEMENT.split("\n", 1)[1], "unclear": []}]}],
    "pages_without_statement_text": []}

API = {"ref_no": "SYN/FIRE/INC/0001", "insured": "M/s. " + INSURED, "insurer": INSURER,
       "policy_no": POLICY_NO, "type_of_policy": "Standard Fire and Special Perils Policy",
       "policy_period": "01-04-2026 to 31-03-2027", "date_of_loss": "20-07-2026",
       "date_of_intimation": "21-07-2026", "date_of_survey": "25-07-2026", "cause_of_loss_brief": "Fire",
       "location_of_loss": PLACE, "md_intimated_loss": "18,50,000", "_api_claim_type": "FIRE"}


def _visit_block(prompt: str) -> list:
    """The visit dates a prompt's SURVEY VISITS block lists, one per visit ([] when the
    prompt carries no such block)."""
    m = re.search(r"SURVEY VISITS[^\n]*\n((?:- .*\n?)+)", prompt)
    return re.findall(r"^- \w+ visit on (\d{2}-\d{2}-\d{4})", m.group(1), re.M) if m else []


class Router:
    """Scripted provider. `kind` of every call is recorded; the answer is written from
    what the request carries (prompt + cached bundle), never from the test's knowledge."""

    def __init__(self):
        self.calls = []
        self.prompts = []           # (kind, prompt) of every call
        self.requests = []          # (kind, prompt, cached context) of every call
        self.unknown = []
        self.fail_once = set()      # kinds answered "" once (an incomplete provider reply)

    def kinds(self, prefix=""):
        return [c for c in self.calls if c.startswith(prefix)]

    def complete(self, prompt, task="deep", max_tokens=2048, system="", **kw):
        return self.cached_complete(prompt, "", task, max_tokens, system)

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        p, ctx = str(prompt), str(cache_context or "")
        seen = p + "\n" + ctx

        def rec(kind, answer):
            self.calls.append(kind)
            self.prompts.append((kind, p))
            self.requests.append((kind, p, ctx))
            if kind in self.fail_once:
                self.fail_once.discard(kind)
                return ""
            return answer
        if "TRANSCRIBE the written STATEMENT" in p:
            return rec("narrative:statement", json.dumps(STATEMENT_ANSWER))
        if p.startswith("Read the WHOLE policy schedule") or p.startswith("Read the policy schedule"):
            return rec("policy_read", json.dumps(POLICY_STRUCTURE))
        if "You are re-checking which rows" in p:
            return rec("relevance", "")
        if p.startswith("Write 'About the Insured'"):
            more = (" The unit operates a rooftop solar plant whose inverter was later dismantled for inspection."
                    if "IGBT" in seen else "")
            return rec("narrative:about", "%s is engaged in agro processing at %s.%s" % (INSURED, PLACE, more))
        if "FIRE REPORT FACTS" in p:
            return rec("narrative:fire_semantic", json.dumps({
                "affected_premises": "affected rooftop inverter room", "actual_premises_use":
                "being used as an agro processing unit", "insured_business_short": "agro processing unit",
                "loss_nature": "fire damage", "occupancy_conforms": "yes",
                "property_match": {"insured_category": "", "damaged_items": "", "comes_under_definition": "",
                                   "excluded_items": ""}}))
        if "CIRCUMSTANCES OF LOSS" in p and "Write the" in p:
            txt = ("On 20-07-2026 at about 2:30 PM, the plant manager noticed smoke coming out of the rooftop "
                   "inverter room, switched off the main breaker and informed the fire brigade.")
            if "IGBT" in seen:
                txt += (" The inverter was subsequently dismantled, and a replacement inverter was ordered by "
                        "the insured.")
            return rec("narrative:fire_circumstances", txt)
        if "NATURE & EXTENT OF DAMAGE" in p and "Write the" in p:
            if "IGBT" in seen:
                txt = ("The 50 kW solar inverter was burnt, with its IGBT power module and DC capacitor bank "
                       "burnt internally, and 12 Nos solar PV modules were damaged, including 4 modules with "
                       "micro-cracks identified by EL testing.")
            else:
                txt = ("The 50 kW solar inverter was burnt externally and 8 Nos solar PV modules were damaged "
                       "with cracked glass and burn marks; the internal condition of the inverter could not "
                       "be verified.")
            return rec("narrative:fire_nature_extent", txt)
        if "OBSERVATIONS & FINDINGS" in p and "Write the" in p:
            visits = _visit_block(p)
            lines = []
            if len(visits) >= 2:
                ords = ("first", "second", "third", "fourth")
                for i, d in enumerate(dict.fromkeys(visits)):
                    if d == "25-07-2026":
                        what = ("we examined the affected inverter room and recorded the external burning of "
                                "the solar inverter and the damage to 8 Nos solar PV modules")
                    elif d == "06-08-2026":
                        what = ("we inspected the dismantled inverter and observed that its IGBT power module "
                                "and DC capacitor bank were burnt internally, and 12 Nos solar PV modules were "
                                "found damaged in total")
                    else:
                        what = ("we verified that the replacement inverter had been installed; its "
                                "commissioning test remains pending")
                    lines.append("During our %s visit on %s, %s." % (ords[i], d, what))
            lines.append("We observed that the walls of the inverter room were covered with soot.")
            if "IGBT" in seen:
                lines.append("The insured has ordered a replacement inverter.")
            else:
                lines.append("The internal condition of the inverter could not be verified as the unit had not "
                             "been dismantled, and testing of the inverter is pending.")
            return rec("narrative:fire_observations", "\n".join("- " + x for x in lines))
        if "'CAUSE OF LOSS' for the POLICY PURVIEW" in p:
            return rec("narrative:fire_pp_cause",
                       "The insured reported a fire in the rooftop inverter room; the exact cause has not been "
                       "established and requires confirmation.")
        named = re.search(r"its upload file name is '([^']+)'", p) or re.search(r"text of '([^']+)'", p)
        if named:
            name = named.group(1)
            return rec("extract:" + name, json.dumps(ANSWERS.get(name) or {"key_values": {"read": name}}))
        if p.startswith(("Extract specifics from documents", "Extract one report field")):
            return rec("legacy", "")
        self.unknown.append(p[:160])
        return rec("unknown", "")


ROUTER = Router()
RT.get_router = lambda *a, **k: ROUTER


def write_api(sid: str, **over) -> None:
    """The case record (`_api_fields.json`). Each case gets its own reference: the field
    cache is keyed by it, and two test cases must never share one."""
    folder = Path(ING.session_upload_dir(sid))
    folder.mkdir(parents=True, exist_ok=True)
    mapped = dict(API, ref_no="SYN/FIRE/INC/" + sid, **over)
    (folder / "_api_fields.json").write_text(json.dumps({"mapped_fields": mapped, "raw_summary": {
        "claimType": "FIRE"}}), encoding="utf-8")


def _drive(coro):
    """Run a coroutine that never suspends (no event loop: the socket layer is poisoned,
    and a Windows event loop opens a loopback socket pair)."""
    try:
        coro.send(None)
    except StopIteration as stop:
        return stop.value
    raise AssertionError("the coroutine suspended")


def _run_tasks(bt) -> None:
    for t in list(getattr(bt, "tasks", []) or []):
        res = t.func(*t.args, **t.kwargs)
        if asyncio.iscoroutine(res):
            _drive(res)


class _Upload:
    """The part of starlette's UploadFile the endpoint reads."""

    def __init__(self, name: str, data: bytes):
        self.filename, self._data = name, data

    async def read(self, *_a):
        return self._data


def _payload(name: str, text) -> bytes:
    """The uploaded bytes: a '.pdf' name gets a one-page DIGITAL PDF of its text (read by the
    real PDF path and the OCR engine's content cache), anything else its UTF-8 text."""
    if isinstance(text, bytes):
        return text
    if not name.lower().endswith(".pdf"):
        return text.encode("utf-8")
    if (name, text) not in _PDF_BYTES:          # once: a PDF carries its own id / timestamp
        import fitz
        doc = fitz.open()
        doc.new_page().insert_text((56, 72), text, fontsize=10)
        _PDF_BYTES[(name, text)] = doc.tobytes()
    return _PDF_BYTES[(name, text)]


_PDF_BYTES: dict = {}


def upload(sid: str, names, contents=None) -> dict:
    """POST /upload with these files (the endpoint itself), then the background task."""
    from fastapi import BackgroundTasks
    files = [_Upload(n, _payload(n, (contents or {}).get(n, DOCS.get(n, MORE_DOCS.get(n, ""))))) for n in names]
    bt = BackgroundTasks()
    out = _drive(U.upload_files(bt, session_id=sid, files=files))
    _run_tasks(bt)
    return out


ARGS = dict(report_type="ILA", sub_type="Fire", department="Fire")


def read(sid: str) -> dict:
    """GET /report/prefetch/{sid} (a read)."""
    return R.get_prefetch_status(sid, **ARGS)["prefetch"]


def prepare(sid: str, regenerate: bool = False) -> dict:
    """POST /report/prefetch/{sid}/narrative (the explicit, billed action)."""
    return R.prepare_report_narrative(sid, regenerate=regenerate, **ARGS)["prefetch"]


def refresh(sid: str, force: bool = False) -> dict:
    """POST /report/prefetch/{sid}/refresh (force=True is the Re-Extract button)."""
    from fastapi import BackgroundTasks
    bt = BackgroundTasks()
    out = R.refresh_prefetch(sid, bt, department="Fire", report_type="ILA", sub_type="Fire", force=force)
    _run_tasks(bt)
    return out


def generate(sid: str, manual=None, finalize: bool = False) -> dict:
    handed = read(sid).get("fields") or {}
    req = R.ReportRequest(session_id=sid, manual_fields=copy.deepcopy(manual if manual is not None else handed),
                          header_overrides={}, finalize=finalize, **ARGS)
    rep = R._generate_report_impl(req)["report"]
    docx = R._render_docx(copy.deepcopy(rep), sid)
    pdf = R._render_pdf(copy.deepcopy(rep), sid)
    return dict(report=rep, model=rep.get("fire_ila") or {}, docx=FX.docx_text(docx), pdf=FX.pdf_text(pdf),
                docx_path=docx, pdf_path=pdf)


_INTERNAL = ("statement_id", "content", "verification", "draft", "key", "kind", "num", "id")


def printed(model) -> str:
    """Every string the client's report prints from the Fire ILA model."""
    def walk(o):
        if isinstance(o, str):
            return o
        if isinstance(o, dict):
            return " ".join(walk(v) for k, v in o.items() if k not in _INTERNAL)
        if isinstance(o, (list, tuple)):
            return " ".join(walk(v) for v in o)
        return ""
    return re.sub(r"\s+", " ", walk([model.get("page1"), model.get("sections") or []])).strip()


def section(model, key) -> str:
    for s in model.get("sections") or []:
        if s.get("key") == key:
            return printed({"sections": [s]})
    return ""


def snapshot(sid: str, gen: dict) -> dict:
    """What a comparison reads: the printed report, its sections, the DOCX / PDF text and
    the facts that matter (affected items, survey visits, chronology, policy)."""
    rep = gen["report"]
    raw = rep.get("raw_fields") or {}
    return {"printed": printed(gen["model"]),
            "sections": {s.get("key"): printed({"sections": [s]}) for s in gen["model"].get("sections") or []},
            "docx": FX.flat(gen["docx"]).replace(sid, "SID"), "pdf": FX.flat(gen["pdf"]).replace(sid, "SID"),
            "facts": {k: raw.get(k) for k in ("fire_affected_items", "date_of_survey", "about_the_insured",
                                              "fire_circumstances", "fire_nature_extent", "fire_observations",
                                              "affected_items_rows", "_survey_visits")}}


def fresh_sid(label: str) -> str:
    return "syn_inc_" + label
