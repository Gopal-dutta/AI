"""tools/test_realtest_fixes.py — the real-API regression findings, offline.

A first real end-to-end run exposed eight GLOBAL defects. Each is pinned here
on SYNTHETIC data (no case literal, no real document), with every provider,
OCR and network entry point poisoned:

  A  policy applicability sees the section's own terms (Fire `section_terms`)
  B  a long structured affected-item line stays a specification
  C  person-name completion through honorifics / S/O / D/O / W/O / commas
  D  Builder provenance: only a CHANGED value is a user edit
  E  Sarvam page alignment: separators split deterministically, ambiguity marked
  F  every provider call is attributed to a case or explicitly to _system
  G  client text: no extraction language, no empty annexure, identifiers kept

    venv\\Scripts\\python.exe tools\\test_realtest_fixes.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import json
import os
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

CALLS = {"net": 0, "provider": 0}


def _boom(*a, **k):
    CALLS["net"] += 1
    raise RuntimeError("network call attempted in an offline suite")


def _pboom(*a, **k):
    CALLS["provider"] += 1
    raise RuntimeError("provider call attempted in an offline suite")


import socket  # noqa: E402
socket.socket.connect = _boom
socket.socket.connect_ex = _boom
socket.create_connection = _boom
urllib.request.urlopen = _boom

_TMP = Path(tempfile.mkdtemp(prefix="realtest_fixes_"))
for _k, _sub in (("REPORTS_DIR", "reports"), ("UPLOAD_DIR", "uploads"),
                 ("DOC_REPO_DIR", "doc_repo"), ("FIELD_CACHE_DIR", "field_cache"),
                 ("OCR_CACHE_DIR", "ocr_cache")):
    os.environ[_k] = str(_TMP / _sub)
import backend.env_loader as _EL  # noqa: E402
_EL.load_project_env = lambda *a, **k: None

import backend.llm.router as LR  # noqa: E402
_REAL_CLAUDE = LR._claude_complete
LR._cloud_complete = LR._openai_complete = LR._claude_complete = _pboom
LR._LEDGER_DIR = _TMP / "llm_ledger"
LR._record_spend = lambda cost: 0.0          # never touch the real spend file
try:
    import backend.rag.embedding_factory as EF
    EF._OpenAIEmbedding._call = _pboom
except Exception:
    pass
import backend.ocr.sarvam_ocr as SO  # noqa: E402
_REAL_RUN_JOB = SO._run_one_job
SO._run_one_job = _pboom
SO._cache_put = lambda *a, **k: None

import backend.rag.repo_fill as RF  # noqa: E402
import backend.rag.doc_repo as DR  # noqa: E402
import backend.rag.report_text as RT  # noqa: E402
from backend.rag import report_prefetch as RP  # noqa: E402
from backend.api import report as R  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    if cond:
        print("  ok   " + label)
    else:
        CHECKS[1] += 1
        print("  FAIL " + label)


class _StubRouter:
    """Answers cached_complete with a scripted reply; records every prompt."""

    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def cached_complete(self, prompt, **kw):
        self.prompts.append(prompt)
        return self.reply(prompt) if callable(self.reply) else self.reply


def make_repo(docs):
    documents, by_field = {}, {}
    for fn, (dt, f) in docs.items():
        documents[fn] = {"doc_type": dt, "fields": json.loads(json.dumps(f))}
        for k, v in f.items():
            by_field.setdefault(k, []).append({"value": json.loads(json.dumps(v)),
                                               "source": fn, "doc_type": dt})
    return {"documents": documents, "by_field": by_field,
            "doc_types": {fn: dt for fn, (dt, _) in docs.items()}, "_cache_bundle": ""}


# ═══ A — applicability sees the section's own evidence ═══════════════════════
print("\nA. Policy applicability: section evidence")
SEC_M, SEC_B, SEC_F = "3. Cash Cover", "2. Burglary", "1. Fire and Allied Perils"


def _ps():
    return {
        "sum_insured_rows": [
            {"description": SEC_F, "amount": "5,00,000", "level": 0, "section": SEC_F,
             "value_kind": "main_si", "source_pages": "1"},
            {"description": SEC_B, "amount": "2,00,000", "level": 0, "section": SEC_B,
             "value_kind": "main_si", "source_pages": "1"},
            {"description": SEC_M, "amount": "1,00,000", "level": 0, "section": SEC_M,
             "value_kind": "main_si", "source_pages": "2"},
            {"description": "Any one transit limit", "amount": "1,00,000", "level": 1,
             "section": SEC_M, "value_kind": "sub_limit", "source_pages": "2"},
        ],
        "excess": [{"claim_type": "Theft", "text": "5% of claim", "section": SEC_B}],
        "section_terms": [
            {"section": SEC_M, "kind": "cover_wording",
             "text": "Cash in transit between the insured's premises and the bank",
             "source_pages": "2"},
            {"section": SEC_M, "kind": "condition",
             "text": "Cash above a stated amount to be carried in the insured's own vehicle",
             "source_pages": "2"},
            {"section": "9. Unrelated Section", "kind": "clause", "text": "Unrelated wording"},
        ],
    }


def _verdicts(prompt):
    rows = []
    for line in prompt.split("===== POLICY ROWS (id :: label) =====")[1].split("=====")[0].splitlines():
        rid = line.split(" :: ")[0].strip()
        if not rid:
            continue
        label = line.lower()
        val = (True if "cash cover" in label or "transit" in label
               else "uncertain" if "burglary" in label or "theft" in label else False)
        rows.append({"id": rid, "applies_to_loss": val, "relevance": "judged"})
    return json.dumps({"rows": rows})


ps = _ps()
rt = _StubRouter(_verdicts)
DR.rejudge_policy_relevance(ps, "===== REPORTED LOSS =====\nCash lost in transit", rt,
                            fn="schedule.pdf", profile="fire")
p0 = rt.prompts[0]
ev = p0.split("===== POLICY SECTION EVIDENCE")[1] if "===== POLICY SECTION EVIDENCE" in p0 else ""
ok(bool(ev) and "Cash in transit between" in ev and "own vehicle" in ev,
   "A1 the section's cover wording and condition reach the relevance call")
ok("Unrelated wording" not in ev, "A2 terms of a section no judged row belongs to are not sent")
ok("section_terms" not in "".join(l for l in p0.split("===== POLICY ROWS")[1].split("=====")[0].splitlines()
                                  if l.startswith("section_terms")) and
   not any(l.startswith("section_terms:") for l in p0.split("===== POLICY ROWS")[1]
           .split("===== POLICY SECTION")[0].splitlines()),
   "A3 section terms are evidence, never rows to judge")
ok("1,00,000" not in p0 and "5,00,000" not in p0, "A4 no declared amount reaches the classifier")
si = ps["sum_insured_rows"]
ok(si[2]["applies_to_loss"] is True and si[3]["applies_to_loss"] is True,
   "A5 evidence-supported section judged applicable")
ok(si[1]["applies_to_loss"] == "uncertain", "A6 genuinely undecided stays uncertain")
ok(si[0]["applies_to_loss"] is False, "A7 unrelated section stays excluded")
ctx = RF.si_context(ps)
ok(RF.si_decision(si[2], ctx)[0] == RF.APPLICABLE
   and RF.si_decision(si[1], ctx)[0] != RF.APPLICABLE
   and RF.si_decision(si[0], ctx)[0] == RF.NOT_APPLICABLE,
   "A8 three states preserved through si_decision")
evi = si[2].get("section_evidence") or []
ok(len(evi) == 2 and all(e["document"] == "schedule.pdf" and e["pages"] == "2" for e in evi),
   "A9 provenance: each term the verdict used, with document and pages")
ok("section_evidence" not in si[0], "A10 no evidence stamped where none was shown")
sel = RF.policy_selection_entry(si[2], "sum_insured", RF.APPLICABLE, "x")
ok(sel.get("evidence") == evi, "A11 the evidence travels into _policy_selection")

eng = _ps()
eng.pop("section_terms")
rt2 = _StubRouter(_verdicts)
DR.rejudge_policy_relevance(eng, "loss", rt2, fn="eng.pdf")
ok("POLICY SECTION EVIDENCE" not in rt2.prompts[0],
   "A12 a policy with no section terms (Engineering) sends the prompt unchanged")

fire_reply = json.dumps({"facts": {"policy_no": "X"}, "sum_insured_rows": _ps()["sum_insured_rows"],
                         "section_terms": _ps()["section_terms"][:2], "clauses": [{"name": "general"}]})
got, complete = DR.extract_policy_structure("s.pdf", "", _StubRouter(fire_reply),
                                            window=(1, 2, "text"), return_status=True,
                                            profile="fire")
ok(complete and len(got.get("section_terms") or []) == 2 and "clauses" not in got,
   "A13 the Fire read keeps section terms and still drops general clauses (no dump)")
ok("section_terms" in DR._FIRE_POLICY_QUESTION and "sub_limit" in DR._FIRE_POLICY_QUESTION,
   "A14 the Fire question asks for section terms and section sub-limits")
m = DR._merge_policy_structure({}, {"section_terms": _ps()["section_terms"]})
ok(len(m["section_terms"]) == 3, "A15 distinct section terms survive the window merge")

# ═══ B — structured affected item survives ═══════════════════════════════════
print("\nB. Affected items: a long structured line stays a specification")
CTX = ("withdrawn by cheque no. 000111 from account no. 222333444 at the branch; kept in the "
       "vehicle's storage box; found missing on return from a nearby shop at about 1 PM")
repo = make_repo({"claim.pdf": ("INTIMATION", {"item_quantities": [
    {"item": "Currency notes", "quantity": "Rs. 1,20,000", "condition": "Reported stolen", "context": CTX}]})})
f, p = {}, {}
RF.fill_exact_fields(repo, f, p)
spec = f.get("affected_items_specification", "")
ok("Currency notes" in spec and "000111" in spec and len(spec) > R._NARR_BULLET_LEN,
   "B1 the structured builder wrote a long, context-rich line")
ok(f.get(RF.AFFECTED_ITEMS_STRUCTURED_KEY) == "claim.pdf", "B2 marked as structured, with its source")
narr, sp = R._affected_items_split(f)
ok(narr == "" and "Currency notes" in sp, "B3 not demoted to narrative")
ok("Currency notes" in R._compose_affected_items(f), "B4 Engineering cell prints the item")
fire = R.compose_fire_ila({"raw_fields": R._apply_fmt(dict(f)), "field_provenance": p})
ok("Currency notes" in fire["values"]["fire_affected_items"],
   "B5 Fire AFFECTED ITEMS prints the item, not the user-fill placeholder")
unmarked = {"affected_items_specification": "• " + ("x " * 120)}
ok(R._affected_items_split(unmarked)[0] != "", "B6 unmarked model prose keeps the old narrative split")
f2, p2 = {"affected_items_specification": "typed", }, {"affected_items_specification": {"source": "manual"}}
RF.fill_exact_fields(repo, f2, p2)
ok(f2["affected_items_specification"] == "typed" and RF.AFFECTED_ITEMS_STRUCTURED_KEY not in f2,
   "B7 a user edit is never replaced and never marked structured")

# ═══ C — person names ════════════════════════════════════════════════════════
print("\nC. Person-name completion")
X = RT.extend_person_name
ok(RT.person_name_core("Sri Abc Def Ghi, S/O Sri Jkl Ghi\nVill X") == "Abc Def Ghi", "C1 honorific + S/O + address")
ok(RT.person_name_core("Smt. Abc Def W/O Jkl") == "Abc Def", "C2 W/O")
ok(RT.person_name_core("Kumari Abc Def D/O Jkl") == "Abc Def", "C3 D/O")
ok(RT.person_name_core("Mr. Dr. Abc Def (aged 40)") == "Abc Def", "C4 stacked honorifics, parenthesis")
ok(RT.person_name_core("Shivraj Srinath") == "Shivraj Srinath", "C5 a name starting like an honorific is kept")
docs = ["Sri Abc Def Ghi, S/O Sri Jkl Ghi\nVill X", "ABCDEF GHI", "ABC DEF GHI\nAddr", "Abc Def Ghi"]
ok(X("Abc Def", docs)[0] == "Abc Def Ghi", "C6 short name completed despite relation/address context")
ok(X("Abc Def", ["ABC DEF GHI"])[0] == "Abc Def", "C7 one document is not enough support")
ok(X("Abc Def", ["Abc Def Ghi", "Abc Def Mno", "Abc Def Ghi"])[0] == "Abc Def", "C8 conflicting completions refuse")
ok(X("Abc Def", ["Sri Abc Def Ghi, S/O Pqr", "Smt. Abc Def Ghi W/O Stu"])[1] != [],
   "C9 provenance: the supporting document values are returned")
ok(X("Abc Traders", ["Abc Traders Ghi", "Abc Traders Ghi"])[0] == "Abc Traders", "C10 trade names untouched")
# explicit user edit wins: completion runs in the prefetch; the Builder's edit is applied after
_req = R.ReportRequest(session_id="zz_synthetic", department="Engineering", report_type="FSR")
_fl, _pv = {"insured": "Abc Def Ghi"}, {"insured": {"source": "website_api"}}
R._apply_builder_edits(_req, _fl, _pv, {"insured": "Abc Def"})
ok(_fl["insured"] == "Abc Def" and _pv["insured"]["source"] == "manual", "C11 explicit user edit overrides completion")

# ═══ D — Builder provenance ══════════════════════════════════════════════════
print("\nD. Report Builder provenance")
base = {"date_of_loss": "01-01-2026", "cause_of_loss": "Line one\nLine two",
        "sum_insured": "Rs. 5,00,000", "si_ai_rows": json.dumps([{"description": "A", "amount": "1"}])}
bprov = {k: {"source": "repo:doc.pdf"} for k in base}
sent = {"date_of_loss": "01-01-2026", "cause_of_loss": "• Line one\r\n\r\n  Line two  ",
        "sum_insured": "Rs. 5,00,001", "si_ai_rows": json.dumps([{"amount": "1", "description": "A"}], indent=2),
        "new_user_field": "added", "blank_field": "", "_label_x": "Renamed"}
f3, p3 = dict(base), json.loads(json.dumps(bprov))
edited = R._apply_builder_edits(_req, f3, p3, sent)
ok(p3["date_of_loss"]["source"] == "repo:doc.pdf", "D1 unchanged value keeps its document provenance")
ok(p3["cause_of_loss"]["source"] == "repo:doc.pdf" and f3["cause_of_loss"] == base["cause_of_loss"],
   "D2 formatting-only difference (bullets, CRLF, spaces) is not an edit")
ok(p3["si_ai_rows"]["source"] == "repo:doc.pdf", "D3 JSON spacing / key order is not an edit")
ok(p3["sum_insured"]["source"] == "manual" and f3["sum_insured"] == "Rs. 5,00,001",
   "D4 a meaningful difference is a user edit and wins")
ok(p3.get("new_user_field", {}).get("source") == "manual", "D5 a field the user added is a user edit")
ok("blank_field" not in f3 and "blank_field" not in p3, "D6 an empty value for a missing field is no edit")
ok(f3.get("_label_x") == "Renamed" and "_label_x" not in p3, "D7 Builder metadata carried, never an edit")
ok(sorted(edited) == ["new_user_field", "sum_insured"], "D8 exactly the real edits reported")
ok(R.builder_value_changed("Rs. 1,000", "Rs. 1,00") and not R.builder_value_changed(None, ""),
   "D9 digits are business content; None == empty")

# ═══ E — Sarvam page alignment ═══════════════════════════════════════════════
print("\nE. Sarvam OCR page alignment")
SEP = "\n\n---\n\n"
A = SO._align_to_pages
ok(A(["only page"], 1) == (["only page"], False), "E1 one page")
ok(A(["p1" + SEP + "p2" + SEP + "p3"], 3) == (["p1", "p2", "p3"], False), "E2 three pages split on separators")
ok(A(["p1" + SEP + "p2" + SEP + "p3" + SEP + "p4"], 4) == (["p1", "p2", "p3", "p4"], False),
   "E3 four pages split on separators")
ok(A(["p1" + SEP + SEP + "p3"], 3) == (["p1", "", "p3"], False), "E4 a blank page keeps its own slot")
amb, unsure = A(["p1" + SEP + "p2"], 4)
ok(unsure and len(amb) == 4 and "p1" in amb[0] and "p2" in amb[0], "E5 separator count mismatch -> uncertain, text kept")
ok(A(["p1", "p2"], 2) == (["p1", "p2"], False), "E6 per-page JSON output taken as is")
ok(A(["a | b\n|---|---|\n| 1 | 2 |"], 1)[0] == ["a | b\n|---|---|\n| 1 | 2 |"],
   "E7 a markdown table rule is not a page separator")
ok(SO._repair_cached(["p1" + SEP + "p2", ""]) == (["p1", "p2"], False),
   "E8 an old padded cache entry is re-split for free")
ok(SO._repair_cached(["p1" + SEP + "p2" + SEP + "p3", ""])[1] is True,
   "E9 an old cache entry that cannot be placed is marked uncertain")

from pypdf import PdfWriter  # noqa: E402
src = str(_TMP / "four.pdf")
w = PdfWriter()
for _ in range(4):
    w.add_blank_page(width=200, height=200)
with open(src, "wb") as fh:
    w.write(fh)
os.environ["SARVAM_API_KEY"] = "test-key"
os.environ["OCR_CLOUD_PROVIDER"] = "sarvam"
SO._cache_get = lambda k: None
SO._run_one_job = lambda path, lang, t: ["F1" + SEP + "F2" + SEP + "F3" + SEP + "F4"]
un: set = set()
ok(SO.sarvam_ocr_pdf(src, unaligned=un) == ["F1", "F2", "F3", "F4"] and not un,
   "E10 a 4-page scanned PDF returned as one text lands on pages 1-4")
SO._run_one_job = lambda path, lang, t: ["G1" + SEP + "G2"]
un2: set = set()
pre = SO.sarvam_prepass(src, include_empty=True, unaligned=un2)
ok(un2 == {0, 1, 2, 3} and "G2" in pre.get(0, ""), "E11 ambiguous alignment is marked on the original page indices")
SO._run_one_job = _pboom
os.environ.pop("SARVAM_API_KEY", None)

# ═══ F — cost attribution ════════════════════════════════════════════════════
print("\nF. LLM cost ledger attribution")


class _Resp:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"content": [{"text": "ok"}], "stop_reason": "end_turn",
                "usage": {"input_tokens": 100, "output_tokens": 10}}


import httpx  # noqa: E402
_real_post = httpx.post
httpx.post = lambda *a, **k: _Resp()
# a FAKE credential for the stubbed transport: the offline sandbox carries none, and a
# missing key ends the call before anything reaches the ledger this section examines
_real_akey, LR._ANTHROPIC_KEY = LR._ANTHROPIC_KEY, "offline-test-key"
LR.get_credit_status = lambda: {"exhausted": False, "spent_usd": 0, "budget_usd": 1}
LR.reset_llm_stats()
_ledger = lambda c: [json.loads(x) for x in LR._ledger_path(c).read_text(encoding="utf-8").splitlines()] \
    if LR._ledger_path(c).exists() else []
with LR.case_scope("ZZ-CASE-A", "prefetch"):
    _REAL_CLAUDE("q", task="deep")
_REAL_CLAUDE("q", task="deep")                              # no case anywhere
with LR.case_scope("ZZ-CASE-A", "x"), LR.case_scope("ZZ-CASE-B", "y"):
    t = threading.Thread(target=lambda: _REAL_CLAUDE("q", task="fast"))  # worker, two cases open
    t.start(); t.join()
st = LR.get_llm_stats()
att = st["by_attribution"]
ok(len(_ledger("ZZ-CASE-A")) == 1 and _ledger("ZZ-CASE-A")[0]["attribution"] == "case",
   "F1 a scoped call is in its case ledger")
sysrows = _ledger("")
ok(len(sysrows) == 2 and all(r["case"] == LR.SYSTEM_LEDGER and r["attribution"] == "unattributed"
                             for r in sysrows),
   "F2 unscoped / ambiguous calls are recorded as SYSTEM, not dropped")
ok(not _ledger("ZZ-CASE-B"), "F3 an ambiguous worker call is never attributed to either case")
ok(st["total"]["calls"] == 3 == att["attributed"]["calls"] + att["unattributed"]["calls"],
   "F4 attributed + unattributed reconcile with process total")
ok(abs(st["total"]["cost_usd"] - att["attributed"]["cost_usd"] - att["unattributed"]["cost_usd"]) < 1e-9,
   "F5 costs reconcile, nothing counted twice")
ok(len(_ledger("ZZ-CASE-A")) + len(sysrows) == st["total"]["calls"], "F6 one ledger row per call")
# the on-demand occurrence narrative now runs under the case's scope
_seen = []
_real_resolve = R._resolve_narrative
R._resolve_narrative = lambda req, out, prov, obs: _seen.append(LR.get_case())
R._ensure_report_type_narrative("ZZ-CASE-C", {}, "ILA", "Solar", "Engineering")
R._resolve_narrative = _real_resolve
ok(_seen == ["ZZ-CASE-C"], "F7 on-demand report narrative is attributed to its case")
_src = {n: (ROOT / "backend/api" / n).read_text(encoding="utf-8") for n in ("upload.py", "query.py")}
ok('case_scope(session_id, "ingest")' in _src["upload.py"]
   and 'case_scope(session_id, "ingest_background")' in _src["upload.py"]
   and 'case_scope(req.session_id, "chat")' in _src["query.py"],
   "F8 ingestion, background prefetch and chat open a case scope")
httpx.post = _real_post
LR._ANTHROPIC_KEY = _real_akey

# ═══ G — client text ═════════════════════════════════════════════════════════
print("\nG. Report text normalisation")
S = RT.strip_extraction_language
ok(S("According to the extracted text, the loss occurred on 01-01-2026.") == "The loss occurred on 01-01-2026.",
   "G1 extraction lead-in removed, fact kept")
ok(S("• The OCR text states that cash was missing.") == "• Cash was missing.", "G2 inside a list item")
ok(S("As per FIR, theft was reported. The policy schedule states that X.")
   == "As per FIR, theft was reported. The policy schedule states that X.",
   "G3 legitimate source attribution untouched")
ok(RT.canonical_report_text("A CSP (attached as (Annexure: )). Next.") == "A CSP. Next.", "G4 empty annexure removed")
ok("(Annexure: FIR)" in R._gc("Filed (Annexure: FIR) and x (Annexure: )."), "G5 valid annexure kept, render backstop too")
ok(RP._clean("Code 3A450975, 20MW, 11KV, 1ST floor, MH12AB") == "Code 3A450975, 20 MW, 11 KV, 1ST floor, MH12AB",
   "G6 identifiers never split; number+unit still spaced")
ok("FIRE_LOSS_LOCATION" in RP._clean("FIRE_LOSS_LOCATION: x") and RP._clean("_emph_ word") == "emph word",
   "G7 underscores inside identifiers survive markdown stripping")
ok(R._client_doc_refers("INTIMATION") == "The claim intimation refers"
   and R._client_doc_refers("") == "The documents on record refer",
   "G8 client text names the document type, never the uploaded file name")
ok(RF.dedupe_notes(["MOM (a.pdf): Rs. 1,20,000", "MOM (a.pdf): 1,20,000", "POL (b.pdf): Rs. 1,20,000",
                    "MOM (a.pdf): Rs. 1,20,000"]) == ["MOM (a.pdf): Rs. 1,20,000", "POL (b.pdf): Rs. 1,20,000"],
   "G9 duplicate discrepancy entries stated once")
fl = {"_amount_discrepancies": "X (a.pdf): Rs. 5; FIRELOSSLOCATION: old mangled note"}
ok(not RF._FIRE_OWN_NOTE_RE.match("X (a.pdf): Rs. 5") and RF._FIRE_OWN_NOTE_RE.match("FIRELOSSLOCATION: x")
   and RF._FIRE_OWN_NOTE_RE.match("FIRE_STOCK_ARITHMETIC: y"),
   "G10 the Fire writer recognises its own notes, old mangled form included")

# ═══ Z ═══════════════════════════════════════════════════════════════════════
print("\nZ. Safety")
_prod = "".join((ROOT / q).read_text(encoding="utf-8", errors="ignore").lower() for q in (
    "backend/rag/repo_fill.py", "backend/api/report.py", "backend/rag/report_text.py",
    "backend/rag/report_prefetch.py", "backend/rag/doc_repo.py", "backend/ocr/sarvam_ocr.py",
    "backend/llm/router.py"))
ok(not any(x in _prod for x in ("03989", "naresh", "559626", "deputation mail", "deputaion",
                                "rs. 3,00,000", "₹3,00,000")),
   "Z1 no case literal in production code")
# (two pre-existing repo_fill COMMENTS quote a policy section name; no code
# branches on it. The modules this pass added logic to carry none at all.)
_new = "".join((ROOT / q).read_text(encoding="utf-8", errors="ignore").lower() for q in (
    "backend/rag/doc_repo.py", "backend/ocr/sarvam_ocr.py", "backend/llm/router.py",
    "backend/rag/report_text.py", "backend/api/report.py"))
ok("money insurance" not in _new and "cash in transit" not in _new,
   "Z1b no section name hardcoded in the applicability / text layers")
ok(CALLS == {"net": 0, "provider": 0}, "Z2 zero network and provider calls: %r" % CALLS)

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
