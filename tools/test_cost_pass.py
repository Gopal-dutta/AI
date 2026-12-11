"""tools/test_cost_pass.py — the C-pass: LLM COST and TOKEN contract.

Offline. No provider call, no network: the provider entry points, the embedding
call, the Sarvam entry points and the socket layer are poisoned at import.

What this pass fixed, and what each section holds to it:

  A  the relevance re-judge sends NO document bundle — it classifies the row
     labels the prompt already carries, and the bundle it used to prime was
     never an input to that decision
  B  the re-judge runs on the CLASSIFY tier, never the reasoning model
  C  the CLASSIFY tier is a real third tier: its own model and effort, falling
     back to the FAST tier when .env does not set it
  D  the gpt-5.6 tiers are priced APART, so a routing change is measurable
  E  a call made on a POOL WORKER is still attributed to its case — the policy
     structure pass was invisible in the ledger, and so was every OCR call
  F  the attribution fallback never crosses two open cases
  G  fewer output tokens: a reason is asked for only where one is read, and an
     omitted reason never erases the reason a row already carries
  H  the completion contract, fail-closed inclusion and batching are untouched

Run:  venv\\Scripts\\python.exe tools\\test_cost_pass.py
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
import pathlib
import sys
import tempfile
import threading

sys.stdout.reconfigure(encoding="utf-8")
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)

_TMP = tempfile.mkdtemp(prefix="costpass_")
for _sub in ("uploads", "reports", "fieldcache", "repo", "ledger"):
    os.makedirs(os.path.join(_TMP, _sub), exist_ok=True)
os.environ["UPLOAD_DIR"] = os.path.join(_TMP, "uploads")
os.environ["REPORTS_DIR"] = os.path.join(_TMP, "reports")
os.environ["FIELD_CACHE_DIR"] = os.path.join(_TMP, "fieldcache")
os.environ["DOC_REPO_DIR"] = os.path.join(_TMP, "repo")

import backend.env_loader as _EL                        # noqa: E402
_EL.load_project_env = lambda *a, **k: None


def _forbid_provider():
    def _boom(*a, **k):
        raise AssertionError(
            "a REAL provider call was attempted — this suite must be offline")

    from backend.llm import router as RT
    RT._cloud_complete = _boom
    RT._openai_complete = _boom
    RT._claude_complete = _boom
    try:
        import backend.rag.embedding_factory as EF
        EF._OpenAIEmbedding._call = _boom
    except Exception:
        pass
    try:
        import backend.ocr.sarvam_ocr as SO
        SO.sarvam_ocr_pdf = _boom
        SO.sarvam_prepass = _boom
        SO.sarvam_ocr_image_bytes = _boom
    except Exception:
        pass
    import socket
    socket.socket.connect = _boom
    socket.create_connection = _boom
    try:
        import urllib.request as _ur
        _ur.urlopen = _boom
    except Exception:
        pass
    return _boom


TRIPWIRE = _forbid_provider()

import backend.llm.router as RT                         # noqa: E402
import backend.rag.doc_repo as DR                       # noqa: E402

RT._LEDGER_DIR = pathlib.Path(os.path.join(_TMP, "ledger"))

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


class RecordingRouter:
    """Every argument the pipeline hands the provider, kept verbatim."""

    def __init__(self, reply="{}", complete=True):
        self.reply, self.complete = reply, complete
        self.calls = []

    def cached_complete(self, prompt, cache_context="", task="deep",
                        max_tokens=2048, system=""):
        self.calls.append({"prompt": prompt, "cache_context": cache_context,
                           "task": task, "max_tokens": max_tokens,
                           "system": system})
        RT._set_truncated(not self.complete)
        return self.reply


def _ps(n_excl=3, n_si=2):
    return {
        "exclusions": [{"description": "Qzz Exclusion %d" % i, "kind": "item"}
                       for i in range(n_excl)],
        "sum_insured_rows": [{"description": "Qzz Cover %d" % i,
                              "amount": "10,00,000", "level": 1}
                             for i in range(n_si)],
    }


BUNDLE = "QZZ-BUNDLE " * 4000          # ~44k chars; the real one is bigger
LOSS = "REPORTED LOSS: theft of copper cable from the switchyard"

# ═══ A — no document bundle rides along with a classification ════════════════
print("\nA  the re-judge sends no document bundle")
_r = RecordingRouter(json.dumps({"rows": [
    {"id": "exclusions:0", "applies_to_loss": False},
    {"id": "sum_insured_rows:0", "applies_to_loss": True,
     "relevance": "cover responds"}]}))
_p = _ps()
DR.rejudge_policy_relevance(_p, LOSS, _r, cache_context=BUNDLE, fn="p.pdf")
ok(len(_r.calls) == 1, "A  one batch of rows is one call")
ok(_r.calls[0]["cache_context"] == "",
   "A  the cached prefix is EMPTY — the case bundle is not sent")
ok(BUNDLE[:200] not in _r.calls[0]["prompt"],
   "A  ... and it is not smuggled into the prompt instead")
ok(LOSS in _r.calls[0]["prompt"],
   "A  the reported loss — what it actually judges against — IS sent")
ok("Qzz Exclusion 0" in _r.calls[0]["prompt"],
   "A  and so is every row label it must return a verdict for")
_sent = len(_r.calls[0]["prompt"]) + len(_r.calls[0]["cache_context"])
ok(_sent < len(BUNDLE) / 4,
   "A  the whole request is a fraction of the bundle it used to carry "
   "(%d chars vs %d)" % (_sent, len(BUNDLE)))

# ═══ B — tier ════════════════════════════════════════════════════════════════
print("\nB  the re-judge runs on the classify tier")
ok(_r.calls[0]["task"] == "classify", "B  task=classify")
ok(_r.calls[0]["task"] != "deep", "B  ... and specifically not deep")

# ═══ C — the classify tier is real, and defaults to FAST ═════════════════════
print("\nC  the classify tier")
ok(bool(RT._OA_MID_MODEL) and bool(RT._OA_MID_EFFORT),
   "C  a model and an effort are resolved for it")
ok(RT._OA_MID_MODEL == (os.getenv("OPENAI_CLASSIFY_MODEL", "").strip()
                        or RT._OA_FAST_MODEL),
   "C  it falls back to the FAST tier when .env does not set it")
_rsrc = open(os.path.join(_ROOT, "backend", "llm", "router.py"),
             encoding="utf-8").read()
ok('if task == "classify":' in _rsrc,
   "C  classify is dispatched on its own branch, not as an alias of fast")
ok('_OA_MID_MODEL, _OA_MID_EFFORT' in _rsrc,
   "C  ... to its own model and its own effort")

# ═══ D — the tiers are priced apart ══════════════════════════════════════════
print("\nD  per-tier pricing")
_sol = RT._model_pricing("gpt-5.6-sol")
_terra = RT._model_pricing("gpt-5.6-terra")
_luna = RT._model_pricing("gpt-5.6-luna")
ok(_sol != _terra and _terra != _luna,
   "D  sol / terra / luna carry three different rates")
ok(_terra[0] < _sol[0] and _terra[1] < _sol[1],
   "D  terra is cheaper than sol on both input and output")
ok(_luna[0] < _terra[0], "D  luna is cheaper than terra")
ok(all(RT.price_basis(m) == "published"
        for m in ("gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna")),
   "D  current GPT-5.6 tier rates are marked published")
ok(RT._price_key("gpt-5.6-sol") == "gpt-5.6-sol",
   "D  the longest key wins, so a tier is never priced as the family")

# ═══ E — a pool worker's call is still attributed to its case ════════════════
print("\nE  worker-thread attribution")
_got = []


def _child():
    _got.append(RT.get_case())


with RT.case_scope("QZZCASE", "extract"):
    _t = threading.Thread(target=_child)
    _t.start()
    _t.join()
ok(_got == ["QZZCASE"],
   "E  a thread spawned inside a case_scope reports that case")
ok(RT.get_case() == "", "E  and nothing leaks once the scope closes")
_src = open(os.path.join(_ROOT, "backend", "rag", "doc_repo.py"),
            encoding="utf-8").read()
ok('"policy_structure"' in _src,
   "E  the policy-structure pool stamps its own ledger operation")
_ing = open(os.path.join(_ROOT, "backend", "rag", "ingestion.py"),
            encoding="utf-8").read()
ok("case_scope as _ing_scope" in _ing,
   "E  ingestion — OCR cleanup and table formatting — opens a case scope")
_pf = open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"),
           encoding="utf-8").read()
ok('"rejudge"' in _pf,
   "E  the re-judge is billed as its own stage, not inside 'prefetch'")

# ═══ F — attribution never crosses two cases ═════════════════════════════════
print("\nF  two open cases are never confused")
_cross = []
_gate = threading.Event()
_ready = threading.Event()


def _holder():
    with RT.case_scope("QZZ-OTHER", "extract"):
        _ready.set()
        _gate.wait(5)


_h = threading.Thread(target=_holder)
_h.start()
_ready.wait(5)


def _child2():
    _cross.append(RT.get_case())


with RT.case_scope("QZZCASE", "extract"):
    _t2 = threading.Thread(target=_child2)
    _t2.start()
    _t2.join()
_gate.set()
_h.join()
ok(_cross == [""],
   "F  with two cases open, an unscoped thread is attributed to NEITHER")

# ═══ G — output tokens ═══════════════════════════════════════════════════════
print("\nG  the answer asks only for what is read")
ok("OMIT" in DR._REJUDGE_PROMPT,
   "G  the prompt asks for no reason on a rejected non-schedule row")
ok("sum_insured_rows" in DR._REJUDGE_PROMPT,
   "G  ... and still requires one on every Sum Insured row")
_p2 = _ps()
_p2["exclusions"][0]["relevance"] = "kept from an earlier judgement"
_r2 = RecordingRouter(json.dumps({"rows": [
    {"id": "exclusions:0", "applies_to_loss": False}]}))
DR.rejudge_policy_relevance(_p2, LOSS, _r2, fn="p.pdf")
ok(_p2["exclusions"][0].get("applies_to_loss") is False,
   "G  a reason-less verdict is still applied")
ok(_p2["exclusions"][0].get("relevance") == "kept from an earlier judgement",
   "G  and an omitted reason never erases the reason the row already had")
ok(_r.calls[0]["max_tokens"] < 2000 + 30 * 5,
   "G  the completion budget tracks the smaller answer (%d)"
   % _r.calls[0]["max_tokens"])

# ═══ H — none of it weakened the contracts ═══════════════════════════════════
print("\nH  the contracts are untouched")
_p3 = _ps()
_trunc = RecordingRouter('{"rows": [{"id": "exclusions:0", "applies', False)
_stale: list = []
DR.rejudge_policy_relevance(_p3, LOSS, _trunc, fn="p.pdf", stale=_stale)
ok(all("applies_to_loss" not in r for r in _p3["exclusions"]),
   "H  a truncated answer applies NOTHING — the completion contract holds")
ok(bool(_stale),
   "H  and the rows that kept their previous flag are reported")
_p4 = _ps()
_nov = RecordingRouter(json.dumps({"rows": [
    {"id": "exclusions:0", "relevance": "no verdict given"}]}))
DR.rejudge_policy_relevance(_p4, LOSS, _nov, fn="p.pdf")
ok("applies_to_loss" not in _p4["exclusions"][0],
   "H  a row with a reason but no verdict stays UNJUDGED (fail-closed)")
_n5 = DR._REJUDGE_BATCH + 5
_p5 = _ps(n_excl=_n5)
_r5 = RecordingRouter(json.dumps({"rows": []}))
DR.rejudge_policy_relevance(_p5, LOSS, _r5, fn="p.pdf")
ok(len(_r5.calls) == 2,
   "H  rows are BATCHED — %d rows cost %d call(s), never one per row"
   % (_n5 + 2, len(_r5.calls)))
ok(all(c["cache_context"] == "" for c in _r5.calls),
   "H  every batch, not just the first, is free of the bundle")
ok(DR.rejudge_policy_relevance(_ps(), "", RecordingRouter()) is False,
   "H  no loss context = no call at all")
ok(DR.rejudge_policy_relevance(_ps(), LOSS, None) is False,
   "H  no router = no call at all")

# ═══ I — relevance is judged ONCE, and not by the deep extraction pass ═══════
print("\nI  one judgement, not two")
# The words still appear — in the sentence that FORBIDS them. What must be
# gone is the REQUEST: rule 13's heading and the field shape it asked for.
ok("RELEVANCE TO THIS LOSS" not in DR._POLICY_STRUCTURE_QUESTION,
   "I  the deep policy-structure prompt no longer carries rule 13")
ok('"applies_to_loss": true|false' not in DR._POLICY_STRUCTURE_QUESTION
   and '"relevance": "<max 12 words saying why>"'
   not in DR._POLICY_STRUCTURE_QUESTION,
   "I  ... and asks for neither a verdict nor a reason string")
ok("EXCLUSIONS ARE THE EXCEPTION" not in DR._POLICY_STRUCTURE_QUESTION,
   "I  rule 13a went with it — that conservatism lives in the relevance "
   "prompt, which is where the judgement now happens")
ok("EXCLUSIONS are the exception" in DR._REJUDGE_PROMPT,
   "I  ... and it IS there, so no conservatism was lost in the move")
ok("NO RELEVANCE JUDGEMENT HERE" in DR._POLICY_STRUCTURE_QUESTION,
   "I  the prompt says so explicitly, so it cannot drift back")


class PSRecorder:
    def __init__(self):
        self.calls = []

    def cached_complete(self, prompt, cache_context="", task="deep",
                        max_tokens=2048, system=""):
        self.calls.append({"prompt": prompt, "cache_context": cache_context,
                           "task": task})
        return "{}"


_psr = PSRecorder()
DR.extract_policy_structure("p.pdf", "QZZ-BUNDLE-TEXT", _psr,
                            loss_context=LOSS,
                            window=(1, 1, "Qzz schedule text"))
ok(len(_psr.calls) == 1, "I  the structure pass is one call")
ok(LOSS not in _psr.calls[0]["prompt"],
   "I  the claim brief is NOT sent to it — it no longer judges anything")
ok('"applies_to_loss": true|false' not in _psr.calls[0]["prompt"],
   "I  and the request carries no verdict field")
ok(_psr.calls[0]["task"] == "deep",
   "I  structure extraction itself stays on the deep tier (not downgraded)")
_dr_src = open(os.path.join(_ROOT, "backend", "rag", "doc_repo.py"),
               encoding="utf-8").read()
ok("Relevance is NOT judged here" in _dr_src,
   "I  build_repo no longer runs a second relevance pass of its own")
ok('"ps_ctx": ""' in _dr_src,
   "I  a freshly extracted policy is stamped NEVER JUDGED, so the one stage "
   "cannot skip it")
_pf_src = open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"),
               encoding="utf-8").read()
ok("THE ONE AUTHORITATIVE STAGE" in _pf_src,
   "I  the prefetch stage names itself the only judgement")
_i_stage = _pf_src.index("if _use_repo and repo:")
_i_narr = _pf_src.index("narrative_ok=%s; recovering only what failed")
ok(_i_stage > _i_narr,
   "I  it runs OUTSIDE the narrative try — a narrative failure cannot leave "
   "a case unjudged")

# ═══ J — ambiguity still reaches the classifier ══════════════════════════════
print("\nJ  nothing is pre-filtered away from the judgement")
_p_all = {
    "exclusions": [{"description": "Qzz Cyber Exclusion", "kind": "item"}],
    "clauses": [{"name": "Qzz Bank Clause", "kind": "item"}],
    "warranties": [{"name": "Qzz Watchman Warranty", "kind": "item"}],
    "conditions": [{"name": "Qzz Care Condition", "kind": "item"}],
    "addon_covers": [{"name": "Qzz Debris Cover", "limit": "Rs 1,50,000"}],
    "excess": [{"claim_type": "Theft", "text": "Rs 25,000 each claim"}],
    "sum_insured_rows": [{"description": "Qzz Plant", "amount": "4,50,00,000",
                          "level": 1, "section": "SECTION I"}],
}
_rj = RecordingRouter(json.dumps({"rows": []}))
DR.rejudge_policy_relevance(json.loads(json.dumps(_p_all)), LOSS, _rj,
                            fn="p.pdf")
_sent = _rj.calls[0]["prompt"]
for _name in ("Qzz Cyber Exclusion", "Qzz Bank Clause", "Qzz Watchman Warranty",
              "Qzz Care Condition", "Qzz Debris Cover", "Theft", "Qzz Plant"):
    ok(_name in _sent,
       "J  %s reaches the classifier — no list is pre-filtered out" % _name)
ok("4,50,00,000" not in _sent,
   "J  the declared FIGURE is withheld — a verdict judged from the size of a "
   "number is exactly what the prompt forbids, and whether a row is a genuine "
   "Sum Insured is decided deterministically (repo_fill.is_si_amount)")
ok("SECTION I" in _sent,
   "J  ... and its section, which is what §5.7 preserves it on")

# ═══ K — a TOTAL relevance failure still keeps the schedule ══════════════════
print("\nK  zero verdicts: fail-closed provisions, Sum Insured intact")
import backend.rag.repo_fill as RF                        # noqa: E402

_PS_NOJUDGE = {
    "sum_insured_rows": [
        {"sl_no": "", "description": "SECTION I - MATERIAL DAMAGE",
         "amount": "", "level": 0, "value_kind": "section"},
        {"sl_no": "1", "description": "Qzz Plant and Machinery",
         "amount": "4,50,00,000.00", "level": 1, "value_kind": "main_si",
         "section": "SECTION I - MATERIAL DAMAGE"},
    ],
    "exclusions": [{"name": "Qzz Cyber Loss Exclusion", "kind": "item"}],
    "conditions": [{"name": "Qzz Premium Payment Condition", "kind": "item"}],
    "clauses": [{"name": "Qzz Marine Cargo Clause", "kind": "item"}],
}


def _fill_nojudge():
    docs = {"Qzz policy.pdf": {
        "doc_type": "POLICY",
        "fields": {"policy_structure": json.loads(json.dumps(_PS_NOJUDGE))}}}
    by_field = {}
    for fn, d in docs.items():
        for k, v in (d.get("fields") or {}).items():
            by_field.setdefault(k, []).append(
                {"value": v, "source": fn, "doc_type": d["doc_type"]})
    repo = {"documents": docs, "by_field": by_field,
            "doc_types": {"Qzz policy.pdf": "POLICY"}, "_cache_bundle": ""}
    return RF.fill_exact_fields(repo, {"cause_of_loss": "Theft of cable"}, {})


_fnj, _ = _fill_nojudge()
_si_nj = json.loads(_fnj.get("si_ai_rows") or "[]")
ok(any("4,50,00,000" in str(r.get("amount") or "") for r in _si_nj),
   "K  a declared monetary Sum Insured survives a judgement that never ran")
ok(any(str(r.get("description") or "").startswith("SECTION I")
       for r in _si_nj),
   "K  ... and so does its section heading, hierarchy intact")
ok("Qzz Cyber Loss Exclusion" not in str(_fnj.get("policy_exclusions") or ""),
   "K  an UNJUDGED exclusion is still not printed (fail-closed)")
ok("Qzz Premium Payment Condition" not in
   str(_fnj.get("policy_conditions") or ""),
   "K  an UNJUDGED condition is still not printed")
ok("Qzz Marine Cargo Clause" not in str(_fnj.get("policy_clauses") or ""),
   "K  an UNJUDGED clause is still not printed")
_cands_nj = json.dumps(json.loads(_fnj.get("_clause_candidates") or "[]"))
ok("Qzz Cyber Loss Exclusion" in _cands_nj,
   "K  every withheld row is offered as a candidate — evidence fails OPEN")

# ═══ L — the stage is idempotent: same context, no second call ═══════════════
print("\nL  a repeated run judges nothing again")
_docs = {"p.pdf": {"doc_type": "POLICY",
                   "fields": {"policy_structure": _ps()}}}
_r_once = RecordingRouter(json.dumps({"rows": [
    {"id": "exclusions:0", "applies_to_loss": False}]}))
DR._refresh_relevance_over(_docs, LOSS, _r_once)
_n1 = len(_r_once.calls)
DR._refresh_relevance_over(_docs, LOSS, _r_once)
ok(_n1 >= 1, "L  the first run judges (%d call(s))" % _n1)
ok(len(_r_once.calls) == _n1,
   "L  the second run over the same loss context makes ZERO further calls")
_r_moved = RecordingRouter(json.dumps({"rows": []}))
DR._refresh_relevance_over(_docs, LOSS + " and water ingress", _r_moved)
ok(len(_r_moved.calls) >= 1,
   "L  ... but a CHANGED loss context is judged again")
_docs_none = {"p.pdf": {"doc_type": "POLICY", "fields": {}}}
_r_empty = RecordingRouter()
DR._refresh_relevance_over(_docs_none, LOSS, _r_empty)
ok(len(_r_empty.calls) == 0,
   "L  a document with no policy structure costs no call")
_docs_other = {"j.pdf": {"doc_type": "JIR",
                         "fields": {"policy_structure": _ps()}}}
_r_other = RecordingRouter()
DR._refresh_relevance_over(_docs_other, LOSS, _r_other)
ok(len(_r_other.calls) == 0,
   "L  only POLICY / ENDORSEMENT documents are judged")

# ═══ M — the cost report tells the truth about cached input ═════════════════
print("\nM  cost accounting")
sys.path.insert(0, os.path.join(_ROOT, "tools"))
import llm_cost_report as LCR                             # noqa: E402

_row = {"model": "gpt-5.6-sol", "tokens_in": 50000, "tokens_cached": 45000,
        "tokens_out": 4000, "tokens_reasoning": 1000, "operation": "rejudge"}
_p_in, _p_out = RT._model_pricing("gpt-5.6-sol")
_expect = ((5000 * _p_in) + (45000 * _p_in * 0.10)
           + (4000 * _p_out)) / 1_000_000.0
ok(abs(LCR.cost_now(_row) - _expect) < 1e-12,
   "M  cached input is billed at 10%, never as though it were uncached")
_all_uncached = (50000 * _p_in + 4000 * _p_out) / 1_000_000.0
ok(LCR.cost_now(_row) < _all_uncached,
   "M  ... so the figure is lower than the all-uncached one it used to print")
ok(abs(LCR.cost_now(_row)
       - LCR.cost_now(dict(_row, tokens_reasoning=0))) < 1e-12,
   "M  reasoning tokens are a SUBSET of output and are never billed twice")
_terra = dict(_row, model="gpt-5.6-terra")
ok(LCR.cost_now(_terra) < LCR.cost_now(_row),
   "M  the same call on the classify tier re-prices lower — a routing change "
   "is visible")
ok("w3" in LCR.reason_of({"document": "Policy.PDF", "window": 3}),
   "M  every row carries the REASON it was made (document + window)")
ok("TRUNCATED" in LCR.reason_of({"truncated": True}),
   "M  ... and says so when the answer was cut off")




# ═══ N — sparse extraction output: evidence coverage stays broad, nulls stop costing
print("\nN  flat extraction returns sparse JSON")
_q = DR._build_doc_question("POLICY", "Policy.pdf")
ok("OMIT fields that are missing" in _q and "do NOT emit nulls" in _q,
   "N  the extraction prompt requests only supported fields")
ok("Extract EVERY field" in _q,
   "N  the full field vocabulary/evidence coverage is still requested")
ok('"insured": null' not in _q and "null,  //" not in _q,
   "N  the 17K field menu does not leak into the per-call prompt")

# ═══ O — legacy AI SI is a recovery path, not a normal duplicate
print("\nO  legacy AI SI is deferred behind the structured policy repository")
_rp_src = open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"),
               encoding="utf-8").read()
ok("LEGACY AI SUM INSURED FALLBACK" in _rp_src,
   "O  the legacy SI extractor is explicitly marked as fallback")
_si_pos = _rp_src.rfind("_ai_extract_sum_insured(")
_repo_pos = _rp_src.rfind("refresh_policy_relevance")
ok(_si_pos > _repo_pos,
   "O  legacy SI extraction is positioned after the authoritative repo stage")
ok("_repo_si_complete = _repo_si_complete and _has_policy_doc" in _rp_src
   and "if not _repo_si_complete:" in _rp_src,
   "O  complete repo policy structures suppress duplicate SI extraction")

# ═══ P — current GPT-5.6 pricing and long-context accounting
print("\nP  current GPT-5.6 pricing")
ok(RT._model_pricing("gpt-5.6-sol") == (4.0, 20.0),
   "P  Sol uses current $4/$20 standard rate")
ok(RT._model_pricing("gpt-5.6-terra") == (2.0, 12.0),
   "P  Terra uses current $2/$12 standard rate")
ok(RT._model_pricing("gpt-5.6-luna") == (0.20, 1.20),
   "P  Luna uses current $0.20/$1.20 standard rate")
ok(abs(RT.estimate_token_cost("gpt-5.6-sol", 100000, 0, 1000)
       - ((100000 * 4.0) + (1000 * 20.0)) / 1_000_000) < 1e-12,
   "P  normal Sol usage uses standard pricing")
ok(RT.estimate_token_cost("gpt-5.6-sol", 273000, 0, 1000)
   > RT.estimate_token_cost("gpt-5.6-sol", 271000, 0, 1000),
   "P  >272K input usage receives the long-context multiplier")




# ═══ Q — ILA/FSR narrative wording does not re-pay policy relevance
print("\nQ  relevance context is reusable across report types")
_DR = open(os.path.join(_ROOT, "backend", "rag", "doc_repo.py"),
           encoding="utf-8").read()
_RP = open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"),
           encoding="utf-8").read()
ok("build_loss_context_key" in _DR and "_relevance_cache" in _DR,
   "Q  stable case-context relevance cache exists")
ok("context_key=_lc2_key" in _RP,
   "Q  prefetch passes the stable context key")
ok("source_fp" in _DR and "core_hash" in _DR,
   "Q  new/changed policy sources or stable claim facts invalidate it")

# ═══ R — POLICY_ENGINE=v2 (P9): the mapping IS the one relevance judgement ══
print("\nR  v2: the P9 mapping replaces the v1 re-judge (classify tier, no bundle, no figures)")
_mc = _RP[_RP.find("def _mapping_call"):_RP.find("def _save_policy_mapping")]
ok('task="classify"' in _mc and "cache_context=prefix" in _mc and "_cache_bundle" not in _mc,
   "R  the mapping call is the classify tier; its cached prefix is the event's claim facts, never the bundle")
ok('case_scope(session_id, "policy_mapping")' in _mc, "R  the mapping call is attributed to its case, own operation")
_v2b = _RP[_RP.find("elif _use_repo and repo and _pe_v2:"):_RP.find("elif _use_repo and repo:\n")]
ok(_v2b and "refresh_policy_relevance" not in _v2b and "rejudge" not in _v2b
   and _RP.find("elif _use_repo and repo and _pe_v2:") < _RP.find("refresh_policy_relevance(\n"),
   "R  under v2 the v1 relevance re-judge never runs (the v2 branch precedes it and never calls it)")
_MPS = open(os.path.join(_ROOT, "backend", "policy_engine", "mapping.py"), encoding="utf-8").read()
ok("withhold(" in _MPS and "size of a number" in _MPS and "_cache_bundle" not in _MPS,
   "R  the mapping request withholds every figure and carries no document bundle")

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
