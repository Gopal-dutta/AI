"""Provider timeout + accounting contract (P11 H2 / H3), offline.

H2  the HTTP read timeout is REQUEST-AWARE and bounded: a request allowed a large
    output (the P8 native policy read) gets a longer read timeout than a short
    classification or narrative call, never more than the ceiling; retries stay
    bounded by OPENAI_MAX_RETRIES (Anthropic: one attempt per logical request).
H3  EVERY outbound provider attempt leaves a ledger outcome: a success with its
    observed usage; a timeout / transport / HTTP error with usage UNAVAILABLE and
    cost UNKNOWN (tokens and cost null, never 0); a malformed body after an HTTP
    success keeps the usage the provider reported. No secret is ever written.
    tools/llm_cost_report.py totals KNOWN cost and counts UNKNOWN attempts apart.

No provider, no network: httpx.post is replaced by a scripted fake, the socket is
poisoned, time.sleep is a no-op, the ledger is a temp directory and the budget
file is never touched.
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import contextlib
import io
import json
import os
import socket
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass


def _no_net(*a, **k):
    raise RuntimeError("network poisoned in test_provider_accounting")


socket.socket.connect = _no_net                            # noqa: E305
socket.socket.connect_ex = _no_net
socket.create_connection = _no_net

import httpx  # noqa: E402

from backend.llm import router as R  # noqa: E402
import llm_cost_report as CR  # noqa: E402

CHECKS = [0, 0]
SECRET = "sk-test-SECRET-do-not-log-7f3a"


def ok(cond, label):
    CHECKS[0] += 1
    if not cond:
        CHECKS[1] += 1
    print("  %s  %s" % ("PASS" if cond else "FAIL", label))


def q(label, fn):
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001
        print("         %s: %s" % (type(e).__name__, e))
        r = False
    ok(bool(r), label)


# ── isolation: temp ledger, no budget file, no sleep, keys are the test secret ──
_TMP = tempfile.mkdtemp(prefix="provacct_")
R._LEDGER_DIR = __import__("pathlib").Path(_TMP)
R._LEDGER_ON = True
R._record_spend = lambda cost: 0.0
R.get_credit_status = lambda: {"exhausted": False, "spent_usd": 0.0, "budget_usd": 1e9}
R.time.sleep = lambda s: None
R._ANTHROPIC_KEY = SECRET
R._OPENAI_KEY = SECRET
R._OA_RETRIES = 3
R._OA_FORCE_RESP = False
R._OA_DEEP_MODEL = R._OA_FAST_MODEL = R._OA_MID_MODEL = "gpt-test-model"
CASE = "zz_provacct_synthetic_case"


class _Resp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code, self._body, self.text = status, body, text or ("" if isinstance(body, Exception) else json.dumps(body or {}))
        self.request = httpx.Request("POST", "https://example.invalid/")

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("HTTP %d (key %s)" % (self.status_code, SECRET),
                                        request=self.request, response=self)


class Script:
    """The scripted provider: each entry is a response or an exception to raise."""

    def __init__(self, *steps):
        self.steps, self.calls = list(steps), []

    def __call__(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "timeout": timeout, "body": json})
        s = self.steps.pop(0)
        if isinstance(s, BaseException):
            raise s
        return s


def _ant_ok(out=100, text="hello"):
    return _Resp(200, {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn",
                       "usage": {"input_tokens": 50, "output_tokens": out, "cache_read_input_tokens": 0,
                                 "cache_creation_input_tokens": 0}})


def _oa_ok(out=100, text="hello"):
    return _Resp(200, {"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                       "usage": {"prompt_tokens": 50, "completion_tokens": out}})


def _timeout():
    return httpx.ReadTimeout("The read operation timed out")


def rows():
    p = R._ledger_path(CASE)
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def reset():
    p = R._ledger_path(CASE)
    if p.exists():
        p.unlink()


def run(provider, script, max_tokens=1000, task="deep", op="p8_policy_read"):
    reset()
    httpx.post = script
    fn = R._claude_complete if provider == "anthropic" else R._openai_complete
    with R.case_scope(CASE, op):
        text = fn("prompt", task, max_tokens)
    return text, rows()


# ═══ H2 — request-aware, bounded read timeout ═══════════════════════════════════
print("\nH2  the read timeout follows the request's own output allowance, bounded")
from backend.policy_engine import extract as EX  # noqa: E402

_p8 = Script(_ant_ok())
run("anthropic", _p8, max_tokens=EX.MAX_TOKENS["full"])
_cls = Script(_ant_ok())
run("anthropic", _cls, max_tokens=1200, task="classify", op="policy_mapping")
_nar = Script(_ant_ok())
run("anthropic", _nar, max_tokens=3200, task="deep", op="narrative")
q("H2-1 a P8 deep native read (its full reply allowance) gets a longer read timeout than the base 120 s, sized "
  "to its allowance and never above the ceiling",
  lambda: 120.0 < _p8.calls[0]["timeout"] <= R._MAX_READ_TIMEOUT_SEC
  and _p8.calls[0]["timeout"] >= EX.MAX_TOKENS["full"] / R._MIN_OUTPUT_TOK_PER_SEC)
q("H2-2 a P9 classify request keeps the base timeout", lambda: _cls.calls[0]["timeout"] == R._ANTHROPIC_TIMEOUT)
q("H2-3 an ordinary narrative request keeps the base timeout", lambda: _nar.calls[0]["timeout"] == R._ANTHROPIC_TIMEOUT)
q("H2-4 the ceiling bounds any allowance; the OpenAI base (OPENAI_TIMEOUT) is a floor, never lowered",
  lambda: R.read_timeout(10 ** 9, 120) == R._MAX_READ_TIMEOUT_SEC and R.read_timeout(100, R._OA_TIMEOUT) == R._OA_TIMEOUT)
_oap8 = Script(_oa_ok())
run("openai", _oap8, max_tokens=EX.MAX_TOKENS["full"])
q("H2-5 the OpenAI path sizes the timeout from the request's real completion budget (allowance + reasoning headroom)",
  lambda: _oap8.calls[0]["timeout"] == R.read_timeout(_oap8.calls[0]["body"]["max_completion_tokens"], R._OA_TIMEOUT)
  and _oap8.calls[0]["timeout"] > R._OA_TIMEOUT)
q("H2-6 the router holds no flat 120-second provider timeout any more",
  lambda: "timeout=120.0" not in io.open(R.__file__, encoding="utf-8").read())

# ═══ H3 — every attempt ledgered; unknown cost is never 0 ═════════════════════
print("\nH3  every outbound provider attempt leaves a ledger outcome")
_t, _r = run("anthropic", Script(_ant_ok()))
q("H3-1 success -> ONE row, status ok, observed usage and cost",
  lambda: len(_r) == 1 and _r[0]["status"] == "ok" and _r[0]["tokens_out"] == 100 and _r[0]["cost_usd"] is not None
  and _r[0]["usage_status"] == "observed" and _t == "hello")
_t, _r = run("anthropic", Script(_timeout()))
q("H3-2 a timeout before any response -> ONE timeout row: usage unavailable, cost unknown, tokens and cost NULL "
  "(never 0), the error class kept, the operation / case attributed",
  lambda: len(_r) == 1 and _r[0]["status"] == "timeout" and _r[0]["usage_status"] == "unavailable"
  and _r[0]["cost_status"] == "unknown" and _r[0]["cost_usd"] is None
  and all(_r[0][k] is None for k in ("tokens_in", "tokens_cached", "tokens_out", "tokens_reasoning"))
  and _r[0]["error_class"] == "ReadTimeout" and _r[0]["operation"] == "p8_policy_read" and _r[0]["case"] == CASE
  and _r[0]["timeout_sec"] and _t == "")
_s = Script(_timeout(), _oa_ok())
_t, _r = run("openai", _s)
q("H3-3 timeout then success -> TWO rows (timeout unknown, success observed), attempts numbered, no third call",
  lambda: [(x["status"], x["attempt"], x["cost_status"] if "cost_status" in x else "observed") for x in _r]
  == [("timeout", 1, "unknown"), ("ok", 2, "observed")] and len(_s.calls) == 2 and _t == "hello")
_s = Script(_timeout(), _timeout(), _oa_ok())
_t, _r = run("openai", _s)
q("H3-4 two timeouts then success -> THREE attempt rows",
  lambda: [x["status"] for x in _r] == ["timeout", "timeout", "ok"] and [x["attempt"] for x in _r] == [1, 2, 3]
  and len(_s.calls) == 3)
_s = Script(_Resp(400, {"error": {"message": "bad request %s" % SECRET}}))
_t, _r = run("openai", _s)
_s2 = Script(_Resp(500, {"error": "x"}))
_t2, _r2 = run("anthropic", _s2)
q("H3-5 a provider error -> an error row with its HTTP status (OpenAI non-retryable 400: one call, no retry; "
  "Anthropic 500: one attempt)",
  lambda: [(x["status"], x["http_status"], x["cost_status"]) for x in _r] == [("error", 400, "unknown")]
  and len(_s.calls) == 1 and [(x["status"], x["http_status"]) for x in _r2] == [("error", 500)] and _t == "" == _t2)
_s = Script(_Resp(200, {"content": [], "stop_reason": "end_turn",
                        "usage": {"input_tokens": 70, "output_tokens": 9, "cache_read_input_tokens": 0,
                                  "cache_creation_input_tokens": 0}}))
_t, _r = run("anthropic", _s)
q("H3-6 a malformed body after an HTTP success keeps the usage the provider reported (status malformed, observed "
  "tokens, one row, never a second 'unknown' row) and returns nothing",
  lambda: len(_r) == 1 and _r[0]["status"] == "malformed" and _r[0]["tokens_out"] == 9 and _r[0]["tokens_in"] == 70
  and _r[0].get("cost_status") != "unknown" and _t == "")
_s = Script(_Resp(200, ValueError("not json")))
_t, _r = run("anthropic", _s)
q("H3-6b an HTTP success whose body is not JSON at all has no usage -> ONE unknown-cost error row",
  lambda: [(x["status"], x["cost_status"], x["error_class"]) for x in _r] == [("error", "unknown", "ValueError")])
_all = "".join(p.read_text(encoding="utf-8") for p in R._LEDGER_DIR.glob("*.jsonl"))
q("H3-7 no secret reaches any ledger row (keys, error message text, request headers never written)",
  lambda: SECRET not in _all and "Authorization" not in _all and "x-api-key" not in _all)
_s = Script(_timeout(), _timeout(), _timeout(), _oa_ok())
reset()
httpx.post = _s
with R.case_scope(CASE, "p8_policy_read"):
    _oc = R.call_with_completion(type("_R", (), {"complete": lambda self, *a, **k: R._openai_complete(*a, **k)})(),
                                 "complete", "prompt", "deep", 1000)
_r = rows()
q("H3-10 retries stay BOUNDED: repeated timeouts stop at OPENAI_MAX_RETRIES attempts (the fourth scripted reply is "
  "never requested), every attempt ledgered, the unit FAILS CLOSED (empty, incomplete)",
  lambda: len(_s.calls) == R._OA_RETRIES == len(_r) and all(x["status"] == "timeout" for x in _r)
  and _oc.text == "" and not _oc.complete)
_s = Script(_timeout())
_t, _r = run("anthropic", _s)
q("H3-10b the Anthropic path makes ONE attempt per logical request (no retry of its own)", lambda: len(_s.calls) == 1)

# ═══ H3 — ledger readers ═════════════════════════════════════════════════════
print("\nH3  ledger readers: known cost vs unknown attempts; historical rows still load")
reset()
_old = {"ts": 1.0, "case": CASE, "attribution": "case", "operation": "extract", "task": "deep", "model": "gpt-x",
        "price_basis": "estimated", "tokens_in": 1000, "tokens_cached": 0, "tokens_out": 200, "tokens_reasoning": 0,
        "cost_usd": 0.01, "seconds": 3.0}
R._LEDGER_DIR.mkdir(parents=True, exist_ok=True)
with open(R._ledger_path(CASE), "w", encoding="utf-8") as fh:
    fh.write(json.dumps(_old) + "\n")
httpx.post = Script(_timeout())
with R.case_scope(CASE, "p8_policy_read"):
    R._claude_complete("prompt", "deep", 12000)
_led = R.get_case_ledger(CASE)
q("H3-9 a historical row (no status / cost_status field) still loads as an observed call",
  lambda: _led["total"]["calls"] == 1 and abs(_led["total"]["cost_usd"] - 0.01) < 1e-9)
q("H3-8a get_case_ledger counts the unknown attempt APART (never a $0 call in calls / cost)",
  lambda: _led["total"]["unknown_cost_attempts"] == 1 and _led["by_operation"]["p8_policy_read"]["calls"] == 0
  and _led["by_operation"]["p8_policy_read"]["unknown_cost_attempts"] == 1)
_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    CR.report(rows(), "CASE %s" % CASE, per_call=True)
_out = _buf.getvalue()
q("H3-8b llm_cost_report prints KNOWN LEDGERED COST and the UNPRICED / UNKNOWN ATTEMPTS count separately; the "
  "unknown attempt is listed as such and never priced",
  lambda: "KNOWN LEDGERED COST: $0.0100" in _out and "UNPRICED / UNKNOWN ATTEMPTS: 1" in _out
  and "UNKNOWN-COST ATTEMPT: timeout" in _out and "p8_policy_read timeout x1" in _out)
_tel = R.get_llm_stats()["by_attribution"].get("attributed", {})
q("H3-8c process telemetry counts unknown attempts apart from calls (attributed calls never gain a $0 call)",
  lambda: _tel.get("unknown_cost_attempts", 0) >= 1)

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
