"""Provider-failure diagnosis (the first real Bajaj Fire FSR run, 2026-11-03) -- offline, zero network.

  A  the router: every way a provider call comes back without text has its KIND
     (router.FAILURE_KINDS) on the call's CompletionOutcome and in the process counters
     (/api/credits): this application's spending limit (refused BEFORE transport: no request, no
     ledger row), a missing / rejected key, the provider quota (never retried), a rate limit, a
     timeout, the network, an over-long request, other HTTP errors, an empty and a malformed reply;
     OpenAI and Anthropic. Every transported attempt still leaves its ledger row (H3).
  B  the spending limit's admission: an attempt that ALONE fits waits for the reservations in flight
     to settle instead of being refused (the real run: 4 of 13 extraction calls admitted, 9 documents
     and the policy left unread with $1.16 of headroom against $0.39 actually spent); one that alone
     could pass the limit is refused at once; the wait is bounded; the limit is never passed. A
     refused policy window is not decomposed (a smaller request is refused the same way); any other
     failure still is.
  C  the REAL path (tools/_bajaj_fsr_fixture.py: upload -> ingestion -> prefetch -> GET -> the FSR
     narrative -> Re-Extract): refused extraction / policy read / narrative are stored as incomplete
     and NAMED with their cause; the FSR narrative stops sending once refused and is never marked
     finished; GET reads pay nothing; the extracted facts already in hand are kept; once the limit is
     raised a Re-Extract reads ONLY what was not read (the policy included) and the narrative finishes,
     each call exactly once.
  D  the surveyor's words for every kind (frontend components.status.ai_failure_lines).

Run: venv\\Scripts\\python.exe tools\\test_provider_failure_diagnosis.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")
CHECKS, FAILS = [0], []


def check(msg, cond, detail=""):
    CHECKS[0] += 1
    print(("PASS " if cond else "FAIL ") + msg + ("" if cond or not detail else "  -- " + str(detail)[:400]))
    if not cond:
        FAILS.append(msg)


# A / B need the REAL provider functions: captured before the offline fixture poisons them. No
# request leaves the process (httpx.post is scripted; the fixture's socket guard follows) and no
# writer reaches real storage (ledger and spend file point at a temp folder, rows are captured).
_TMP = Path(tempfile.mkdtemp(prefix="akg_provider_diag_"))
os.environ.update(LLM_MODE="cloud", CLOUD_LLM_PROVIDER="openai", LLM_LEDGER_ENABLED="false",
                  STRICT_PROVIDER_SINGLE_ATTEMPT="0", POLICY_ENGINE="v1", NARRATIVE_WORKERS="1")
import backend.env_loader as _EL                       # noqa: E402
_EL.load_project_env = lambda *a, **k: None
import httpx                                           # noqa: E402
from backend.llm import router as RT                   # noqa: E402
RT._LEDGER_DIR, RT._SPEND_FILE, RT._LEDGER_ON = _TMP / "ledger", _TMP / "credit_spend.json", False
OPENAI, CLAUDE = RT._openai_complete, RT._claude_complete
import _bajaj_fsr_fixture as BF                        # noqa: E402  (poisons every provider / socket edge)
from backend.rag import doc_repo as DR                 # noqa: E402
R = BF.R

REQ = httpx.Request("POST", "https://offline.invalid")


def resp(status=200, body=None, text="hello"):
    return httpx.Response(status, request=REQ, json=body if body is not None else {
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20}})


class Bare:
    """The router boundary as the pipeline meets it (call_with_completion) over one REAL provider fn."""

    def __init__(self, fn):
        self.fn = fn

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        return self.fn(prompt, task, max_tokens, system=system, cache_context=cache_context)


SPENT = {"usd": 0.0}


def _add_spend(cost):
    SPENT["usd"] += float(cost or 0.0)
    return SPENT["usd"]


class Env:
    """One scenario: placeholder keys, an in-memory spend against `budget`, captured ledger rows,
    instant retry back-off, scripted transport."""

    def __init__(self, budget=100.0, spent=0.0, sleep=True, **over):
        SPENT["usd"] = spent
        self.rows, self.over, self.budget, self.sleep = [], over, budget, sleep

    def __enter__(self):
        RT._reserved["usd"] = 0.0
        ps = [patch.object(RT, "_PROVIDER", "openai"), patch.object(RT, "_OPENAI_KEY", "offline-placeholder"),
              patch.object(RT, "_ANTHROPIC_KEY", "offline-placeholder"), patch.object(RT, "_OA_RETRIES", 3),
              patch.object(RT, "_OA_FORCE_RESP", False), patch.object(RT, "_BUDGET_USD", self.budget),
              patch.object(RT, "_read_spend", lambda: SPENT["usd"]), patch.object(RT, "_record_spend", _add_spend),
              patch.object(RT, "record_case_call", lambda m, t, r: self.rows.append(r)),
              patch.object(RT, "_MAX_READ_TIMEOUT_SEC", 5.0)]
        if self.sleep:
            ps.append(patch.object(RT.time, "sleep", lambda *_: None))
        ps += [patch.object(RT, k, v) for k, v in self.over.items()]
        self.post = patch.object(httpx, "post")
        self._ps = ps + [self.post]
        mocks = [p.start() for p in self._ps]
        self.post = mocks[-1]
        return self

    def __exit__(self, *exc):
        for p in reversed(self._ps):
            p.stop()
        return False


def outcome(fn=OPENAI):
    return RT.call_with_completion(Bare(fn), "cached_complete", "p")


# ═════════════════════════════════════════════════════════════════════════════
print("\nA  every failure has its kind")
QUOTA = {"error": {"message": "You exceeded your current quota, please check your plan and billing details.",
                   "type": "insufficient_quota", "code": "insufficient_quota"}}
RATE = {"error": {"message": "Rate limit reached for requests. You can increase your rate limit by adding a "
                             "payment method at https://platform.openai.com/account/billing.",
                  "code": "rate_limit_exceeded"}}
SCEN = [  # kind, transport answer (response or exception), requests the router may send
    ("AUTHENTICATION", resp(401, {"error": {"message": "Incorrect API key provided", "code": "invalid_api_key"}}), 1),
    ("QUOTA_EXCEEDED", resp(429, QUOTA), 1),
    ("RATE_LIMITED", resp(429, RATE), 3),
    ("CONTEXT_TOO_LONG", resp(400, {"error": {"message": "This model's maximum context length is 400000 tokens.",
                                              "code": "context_length_exceeded"}}), 1),
    ("PROVIDER_ERROR", resp(500, {"error": {"message": "server error"}}), 3),
    ("PROVIDER_ERROR", resp(404, {"error": {"message": "The model does not exist", "code": "model_not_found"}}), 1),
    ("TIMEOUT", httpx.ReadTimeout("read timed out", request=REQ), 3),
    ("NETWORK", httpx.ConnectError("connection refused", request=REQ), 3),
    ("EMPTY_RESPONSE", resp(200, {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}],
                                  "usage": {"prompt_tokens": 10, "completion_tokens": 0}}), 1),
    ("MALFORMED_RESPONSE", resp(200, []), 1),
]
for kind, answer, sends in SCEN:
    with Env() as e:
        if isinstance(answer, Exception):
            e.post.side_effect = answer
        else:
            e.post.return_value = answer
        o = outcome()
        check("OpenAI %s: the outcome names it, %d request(s), a ledger row per request, nothing reserved"
              % (kind, sends), o.failure == kind and not o.complete and e.post.call_count == sends
              and len(e.rows) == sends and RT._reserved["usd"] == 0.0
              and RT.get_credit_status()["last_llm_failure_kind"] == kind,
              (o, e.post.call_count, len(e.rows)))
with Env() as e:
    e.post.return_value = resp()
    o = outcome()
    check("a completed answer carries no failure", o.complete and o.failure == "" and o.text == "hello", o)
with Env(budget=0.000001) as e:
    o = outcome()
    check("the spending limit refuses BEFORE transport: SPENDING_LIMIT, no request, no ledger row",
          o.failure == "SPENDING_LIMIT" and e.post.call_count == 0 and e.rows == [], (o, e.rows))
with Env(budget=1.0, spent=1.0) as e:
    o = outcome()
    check("an exhausted budget is the same SPENDING_LIMIT (no request)", o.failure == "SPENDING_LIMIT"
          and e.post.call_count == 0, o)
with Env(_OPENAI_KEY="") as e:
    o = outcome()
    check("a missing key is AUTHENTICATION (no request)", o.failure == "AUTHENTICATION" and e.post.call_count == 0, o)

CREDIT = {"type": "error", "error": {"type": "invalid_request_error", "message":
          "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing."}}
for kind, answer in (("QUOTA_EXCEEDED", resp(400, CREDIT)),
                     ("AUTHENTICATION", resp(401, {"type": "error", "error": {"type": "authentication_error",
                                                                               "message": "invalid x-api-key"}})),
                     ("TIMEOUT", httpx.ReadTimeout("read timed out", request=REQ))):
    with Env(_PROVIDER="anthropic") as e:
        if isinstance(answer, Exception):
            e.post.side_effect = answer
        else:
            e.post.return_value = answer
        o = outcome(CLAUDE)
        check("Anthropic %s: the outcome names it, one request, its ledger row" % kind,
              o.failure == kind and e.post.call_count == 1 and len(e.rows) == 1, (o, len(e.rows)))
with Env(budget=0.000001, _PROVIDER="anthropic") as e:
    o = outcome(CLAUDE)
    check("Anthropic: the spending limit refuses before transport too", o.failure == "SPENDING_LIMIT"
          and e.post.call_count == 0 and e.rows == [], o)


# CLAUDE_BUDGET_USD=unlimited: ONLY the internal cap goes; usage is still recorded and ledgered,
# the provider's own quota / auth refusals still name their kind and are never retried.
check("parse_budget: 'unlimited' / 'none' / 'off' -> no cap, a number -> that cap, junk -> the old default 5",
      RT.parse_budget("unlimited") is None and RT.parse_budget(" Unlimited ") is None
      and RT.parse_budget("off") is None and RT.parse_budget("25") == 25.0
      and RT.parse_budget(None) == 5.0 and RT.parse_budget("lots") == 5.0)
with Env(budget=None, spent=1000.0) as e:
    e.post.return_value = resp()
    o = outcome()
    st_ = RT.get_credit_status()
    check("unlimited: a call far past any old cap is sent, its usage recorded + ledgered, nothing reserved after",
          o.complete and e.post.call_count == 1 and len(e.rows) == 1 and SPENT["usd"] > 1000.0
          and RT._reserved["usd"] == 0.0, (o, SPENT, RT._reserved))
    check("unlimited: /api/credits says the cap is disabled, keeps the estimated spend, never claims a balance",
          st_["budget_cap_enabled"] is False and st_["budget_usd"] is None and st_["left_usd"] is None
          and not st_["exhausted"] and not st_["low"] and st_["spent_usd"] >= 1000.0
          and st_["provider_balance_known"] is False, st_)
with Env(budget=None) as e:
    e.post.return_value = resp(429, QUOTA)
    o = outcome()
    check("unlimited: a provider quota refusal is still QUOTA_EXCEEDED, sent once (never retried), ledgered",
          o.failure == "QUOTA_EXCEEDED" and e.post.call_count == 1 and len(e.rows) == 1, (o, e.post.call_count))
with Env(budget=None, _OPENAI_KEY="") as e:
    o = outcome()
    check("unlimited: a missing key is still AUTHENTICATION (no request)",
          o.failure == "AUTHENTICATION" and e.post.call_count == 0, o)
with Env(budget=25.0, spent=24.0) as e:
    st_ = RT.get_credit_status()
    check("a numeric cap is unchanged: enabled, its budget and what is left",
          st_["budget_cap_enabled"] is True and st_["budget_usd"] == 25.0 and abs(st_["left_usd"] - 1.0) < 1e-9, st_)

kinds = RT.get_credit_status()["llm_failure_kinds"]
from backend.api.health import credits as _credits                       # noqa: E402
check("/api/credits counts every failure by kind (the session banner reads it)",
      all(kinds.get(k) for k in RT.FAILURE_KINDS) and _credits()["llm_failure_kinds"] == kinds, kinds)
check("every kind has the surveyor's words in the backend notes", set(RT.FAILURE_TEXT) == set(RT.FAILURE_KINDS)
      and not any(";" in t for t in RT.FAILURE_TEXT.values()))
check("an unavailable kind is what a run cannot escape: the spending limit, authentication, the quota",
      RT.UNAVAILABLE_KINDS == {"SPENDING_LIMIT", "AUTHENTICATION", "QUOTA_EXCEEDED"})


# ═════════════════════════════════════════════════════════════════════════════
print("\nB  the spending limit's admission")
with Env(budget=25.0, spent=24.0):
    check("held reservations refuse an immediate (wait_s=0) admission, as before",
          RT.admit_spend(0.9) and not RT.admit_spend(0.3), RT._reserved)
    got = {}
    t = threading.Thread(target=lambda: got.setdefault("ok", RT.admit_spend(0.3, wait_s=5)))
    t.start()
    t.join(0.3)
    waiting = t.is_alive()
    t0 = time.monotonic()
    RT.settle_spend(0.9, 0.05)
    t.join(3)
    check("an attempt that ALONE fits waits for the reservations in flight, then is admitted",
          waiting and got.get("ok") is True and time.monotonic() - t0 < 2, (waiting, got))
    RT.release_spend(0.3)
    t0 = time.monotonic()
    check("an attempt that alone could pass the limit is refused at once (no wait)",
          RT.admit_spend(1.5, wait_s=5) is False and time.monotonic() - t0 < 0.5)
    RT.admit_spend(0.9)
    t0 = time.monotonic()
    refused = RT.admit_spend(0.3, wait_s=0.3) is False
    check("the wait is bounded: reservations that never settle -> refused after the wait",
          refused and 0.25 <= time.monotonic() - t0 < 2, time.monotonic() - t0)
    RT.release_spend(0.9)

# The real run's shape: $1.00 of headroom, six concurrent attempts whose worst case is $0.30 each
# (side by side $1.80) and whose observed cost is cents. Before: three admitted, three refused.
with Env(budget=25.0, spent=24.0, sleep=False, worst_case_cost=lambda *a, **k: 0.3) as e:
    peak = [0.0]

    def _post(*a, **k):
        peak[0] = max(peak[0], SPENT["usd"] + RT._reserved["usd"])
        time.sleep(0.05)
        return resp()
    e.post.side_effect = _post
    outs = []
    threads = [threading.Thread(target=lambda: outs.append(outcome())) for _ in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(10)
    check("a concurrent fan-out near the limit completes: every attempt admitted as reservations settle",
          len(outs) == 6 and all(o.complete for o in outs), [o.failure for o in outs])
    check("... and the limit is never passed (spend + reservations <= budget at every admission)",
          peak[0] <= 25.0 + 1e-9 and SPENT["usd"] < 25.0, peak)

# A refused policy window is not decomposed; any other failure still is.
DR_WINDOWS = [(p0, p1, "\n\n".join("[p%d]\n%s" % (p, ("Clause %d of the policy wording. " % p) * 70)
                                   for p in range(p0, p1 + 1))) for p0, p1 in ((1, 4), (5, 8))]


class Refuser:
    def __init__(self, kind):
        self.kind, self.n = kind, 0

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        self.n += 1
        RT.record_llm_failure(task, "scripted", self.kind)
        return ""


for kind, decomposed in (("SPENDING_LIMIT", False), ("QUOTA_EXCEEDED", False), ("EMPTY_RESPONSE", True)):
    rr = Refuser(kind)
    ps = DR.extract_policy_structure_all("p.pdf", "", rr, windows=DR_WINDOWS, profile="fire")
    check("policy read refused with %s: %s, the windows named with their cause" % (
          kind, "decomposed as before" if decomposed else "one request per window, never decomposed"),
          (rr.n > 2 if decomposed else rr.n == 2) and ps.get("_incomplete_reason") == kind
          and DR._incomplete_pages(ps.get("_incomplete_windows")) == set(range(1, 9)), (rr.n, ps))


# ═════════════════════════════════════════════════════════════════════════════
print("\nC  the real path: refused, named, kept, then completed once the limit is raised")


class LimitedRouter(BF.Router):
    """The FSR fixture's scripted provider behind a spending limit: a call whose KIND starts with
    one of `refuse` is refused exactly as router._openai_complete refuses it (SPENDING_LIMIT
    recorded, '' returned, nothing sent). Every call reaching the router is counted by kind."""

    def __init__(self):
        super().__init__()
        self.refuse, self.refused = (), []

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        n = len(self.calls)
        answer = super().cached_complete(prompt, cache_context, task, max_tokens, system, **kw)
        kind = self.calls[n] if len(self.calls) > n else ""
        if self.refuse and kind.startswith(tuple(self.refuse)):
            self.refused.append(kind)
            RT.record_llm_failure(task, "spending limit", "SPENDING_LIMIT")
            return ""
        return answer

    def sent(self, since=0):
        """Calls that reached the provider (refusals never left the process)."""
        out, refused = [], list(self.refused)
        for c in self.calls[since:]:
            out.append(c)
        for c in refused:
            if c in out:
                out.remove(c)
        return out


JIR = "03-JIR first visit.txt"
CLAIM = "07-Claim form.txt"
POL = "02-Policy schedule.txt"
# the JIR long enough that a failed window WOULD be decomposed into halves
LONG_JIR = BF.DOCS[JIR] + "\n\n" + "\n\n".join(
    "Site note %d: the godown floor, the racks and the stacking area were inspected in detail. " % i * 6
    for i in range(14))
r = BF.use_router(LimitedRouter())
SID = BF.fresh_sid("syn_spend_limit")
BF.write_api(SID)
r.refuse = ("policy_read", "extract:" + JIR, "extract:" + CLAIM)
BF.upload_docs(SID, BF.ALL, {JIR: LONG_JIR})
repo = DR.load_repo(SID) or {}
docs = repo.get("documents") or {}
check("the upload ran the real prefetch: every document has a record", set(BF.ALL) <= set(docs), sorted(docs))
for name in (JIR, CLAIM):
    d = docs.get(name) or {}
    check("%s refused: stored INCOMPLETE with no facts, its cause recorded (never 'complete')" % name,
          (d.get("fact_cache") or {}).get("status") == "incomplete" and not d.get("fields")
          and d.get("incomplete_reason") == "SPENDING_LIMIT", {k: d.get(k) for k in ("fact_cache", "incomplete_reason")})
check("a refused extraction window is not decomposed (the long JIR: ONE request, not three)",
      r.calls.count("extract:" + JIR) == 1, r.calls.count("extract:" + JIR))
pol = docs.get(POL) or {}
ps = (pol.get("fields") or {}).get("policy_structure") or {}
check("the refused policy read: the record says INCOMPLETE (it used to say 'complete'), cause recorded",
      (pol.get("fact_cache") or {}).get("status") == "incomplete" and ps.get("_incomplete_windows")
      and ps.get("_incomplete_reason") == "SPENDING_LIMIT" and DR.fire_policy_read_incomplete(pol),
      {"fc": pol.get("fact_cache"), "ps": ps})
ok_docs = [n for n in BF.ALL if n not in (JIR, CLAIM, POL)]
kept = {n: copy.deepcopy((docs.get(n) or {}).get("fields")) for n in ok_docs}
check("every document the limit did not refuse is extracted and complete",
      all((docs.get(n) or {}).get("fact_cache", {}).get("status") == "complete" and kept[n] for n in ok_docs),
      {n: (docs.get(n) or {}).get("fact_cache", {}).get("status") for n in ok_docs})

n0 = len(r.calls)
pf = BF.read(SID)
BF.read(SID)
BF.read(SID)
check("GET reads make no provider call", len(r.calls) == n0, r.calls[n0:])
f = pf.get("fields") or {}
pol_note = [x for x in str(f.get("_policy_discrepancies") or "").split(";") if "FIRE_POLICY_PAGES_NOT_READ" in x]
check("the policy warning stays visible to the surveyor, with its cause and the way to fix it",
      pol_note and "spending limit" in pol_note[0] and "CLAUDE_BUDGET_USD" in pol_note[0]
      and "Re-Extract" in pol_note[0] and "returned no structure" not in pol_note[0], pol_note)
ex_notes = [x for x in str(f.get("_coverage_notes") or "").split(";") if "EXTRACTION_INCOMPLETE" in x]
check("each unread claim document is named with the cause (never 'not fully extracted' alone)",
      len(ex_notes) == 2 and all("spending limit" in x for x in ex_notes)
      and any(JIR in x for x in ex_notes) and any(CLAIM in x for x in ex_notes), ex_notes)

# The FSR narrative behind the limit: every narrative job refused (the statement read fits).
JOBS = ("narrative:fsr_", "narrative:fire_semantic")
r.refuse = JOBS
n0 = len(r.calls)
BF.prepare(SID)
job_calls = [c for c in r.calls[n0:] if c.startswith(JOBS)]
nar = BF.read(SID)
fail = nar.get("narrative_failure") or {}
reasons = fail.get("reasons") or {}
check("the narrative run stops sending once refused (a finished section would be discarded anyway)",
      1 <= len(job_calls) <= 2 and any(str(v).endswith(":NOT_SENT") for v in reasons.values()), (job_calls, reasons))
check("the failure names its cause: the spending limit, not 'the provider returned no answer'",
      fail.get("causes_recorded") is True and reasons
      and all(str(v).split(":")[0] == "SPENDING_LIMIT" for v in reasons.values()), fail)
check("nothing is marked finished: the read says missing / GENERATION_FAILED, no completion marker",
      nar.get("narrative_status") == "missing" and nar.get("narrative_reason") == "GENERATION_FAILED"
      and not str((nar.get("fields") or {}).get(R.NARRATIVE_ASSET_KEY) or "").strip()
      and R.NARRATIVE_ASSET_KEY not in json.loads(Path(R._narrative_asset_path(SID, "FSR")).read_text(encoding="utf-8")),
      (nar.get("narrative_status"), nar.get("narrative_reason")))
n0 = len(r.calls)
BF.read(SID)
BF.read(SID)
check("reading a failed narrative never retries it", len(r.calls) == n0, r.calls[n0:])
repo2 = DR.load_repo(SID) or {}
check("the facts already extracted are kept through the failed narrative",
      all(((repo2.get("documents") or {}).get(n) or {}).get("fields") == kept[n] for n in ok_docs))

# The limit raised: Re-Extract reads ONLY what was not read, then the narrative finishes.
r.refuse = ()
n0 = len(r.calls)
BF.reextract(SID)
re_calls = r.calls[n0:]
check("Re-Extract reads the refused documents and the refused policy read once each",
      re_calls.count("extract:" + JIR) == 1 and re_calls.count("extract:" + CLAIM) == 1
      and re_calls.count("policy_read") == 1, re_calls)
check("... and never a document already extracted (no duplicate extraction call)",
      not [c for c in re_calls if c.startswith("extract:") and c[len("extract:"):] in ok_docs], re_calls)
repo3 = DR.load_repo(SID) or {}
d3 = repo3.get("documents") or {}
check("after the Re-Extract every record is complete, no cause left, the earlier facts unchanged",
      all((d3.get(n) or {}).get("fact_cache", {}).get("status") == "complete" for n in BF.ALL)
      and not any((d3.get(n) or {}).get("incomplete_reason") for n in BF.ALL)
      and not DR.fire_policy_read_incomplete(d3.get(POL) or {})
      and all((d3.get(n) or {}).get("fields") == kept[n] for n in ok_docs),
      {n: (d3.get(n) or {}).get("fact_cache", {}).get("status") for n in BF.ALL})
f3 = BF.read(SID).get("fields") or {}
check("the unread-page warnings clear once the pages are read",
      "FIRE_POLICY_PAGES_NOT_READ" not in str(f3.get("_policy_discrepancies") or "")
      and "EXTRACTION_INCOMPLETE" not in str(f3.get("_coverage_notes") or ""))
n0 = len(r.calls)
BF.prepare(SID)
done = BF.read(SID)
prep_calls = [c for c in r.calls[n0:] if c.startswith(JOBS)]
check("with the limit raised the narrative finishes: marker written, the failure record cleared",
      done.get("narrative_status") == "ready" and not done.get("narrative_failure")
      and str((done.get("fields") or {}).get(R.NARRATIVE_ASSET_KEY) or "").startswith("bfsr-n2"),
      (done.get("narrative_status"), done.get("narrative_failure")))
check("... each narrative job sent exactly once", prep_calls and len(prep_calls) == len(set(prep_calls)), prep_calls)
check("nothing in the run reached an unscripted provider path", not r.unknown, r.unknown[:3])


# ═════════════════════════════════════════════════════════════════════════════
print("\nD  the surveyor's words")
from components.status import AI_FAILURE_TEXT, ai_failure_lines   # noqa: E402
lines = ai_failure_lines(["SPENDING_LIMIT:NOT_SENT", "SPENDING_LIMIT", "EMPTY_RESPONSE"])
check("the notice says what happened and what fixes it, one line per kind, the decisive one first",
      len(lines) == 2 and "spending limit" in lines[0] and "CLAUDE_BUDGET_USD" in lines[0]
      and "restart the backend" in lines[0] and "no text" in lines[1], lines)
check("every backend kind has the surveyor's words on screen", set(AI_FAILURE_TEXT) == set(RT.FAILURE_KINDS))
check("a quota refusal sends the surveyor to the provider's billing console, never to CLAUDE_BUDGET_USD",
      "billing" in ai_failure_lines(["QUOTA_EXCEEDED"])[0]
      and "CLAUDE_BUDGET_USD" not in ai_failure_lines(["QUOTA_EXCEEDED"])[0])

# the sidebar's System panel: an internal cap vs none, never the provider's balance
import components.status as _ST                                   # noqa: E402
for _cr, _want in (({"budget_cap_enabled": False, "budget_usd": None, "left_usd": None, "spent_usd": 24.23,
                     "exhausted": False, "low": False}, ("no internal spending cap", "Disabled", "24.23")),
                   ({"budget_cap_enabled": True, "budget_usd": 25.0, "left_usd": 0.77, "spent_usd": 24.23,
                     "exhausted": False, "low": True}, ("0.77 left", "25.00", "internal spending cap"))):
    _seen = []

    class _Col:
        def metric(self, a, b):
            _seen.extend([a, b])

    class _Exp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    with patch.object(_ST, "get_credits", lambda: _cr), patch.object(_ST, "get_health", lambda: {"mode": "local"}), \
            patch.object(_ST.st, "expander", lambda label, **k: (_seen.append(label), _Exp())[1]), \
            patch.object(_ST.st, "columns", lambda n: [_Col(), _Col()]), \
            patch.object(_ST.st, "caption", lambda t, **k: _seen.append(t)), \
            patch.object(_ST.st, "markdown", lambda *a, **k: None), \
            patch.object(_ST, "banner", lambda t, tone="": _seen.append(t)):
        try:
            _ST.system_panel()
            _err = None
        except Exception as ex:                                    # noqa: BLE001
            _err = ex
    _txt = " | ".join(str(x) for x in _seen)
    check("System panel (%s): renders, states the cap's state, says the provider balance is not read"
          % ("cap disabled" if not _cr["budget_cap_enabled"] else "cap 25"),
          _err is None and all(w in _txt for w in _want) and "not the AI provider's account balance" in _txt,
          (_err, _txt))

print("\n%d checks, %d failed" % (CHECKS[0], len(FAILS)))
for m in FAILS:
    print("  FAILED: " + m)
sys.exit(1 if FAILS else 0)
