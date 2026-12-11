"""Offline check of the OpenAI cloud path in backend/llm/router.py.

No network, no API key needed — httpx.post is stubbed. Covers the four
behaviours that are easy to break: cost accounting with cached tokens, retry on
a 429, the "reasoning ate the whole budget" retry, and no-retry on a 400.

    venv\\Scripts\\python.exe tools\\test_llm_provider.py
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import sys, os, types, json, socket, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx
import backend.llm.router as R


def _no_net(*args, **kwargs):
    raise AssertionError("network poisoned in test_llm_provider")


socket.socket.connect = socket.socket.connect_ex = socket.create_connection = _no_net
R._OPENAI_KEY = "offline-test-placeholder"
R._LEDGER_DIR = __import__("pathlib").Path(tempfile.mkdtemp(prefix="llmprovider_"))


def _resp(status, payload):
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    return httpx.Response(status, json=payload, request=req)


def _ok(text, prompt=1000, cached=0, out=10, finish="stop"):
    return _resp(200, {
        "choices": [{"finish_reason": finish, "message": {"content": text}}],
        "usage": {"prompt_tokens": prompt, "completion_tokens": out,
                  "prompt_tokens_details": {"cached_tokens": cached}},
    })


def run(script, **cfg):
    """Feed `script` (list of responses/exceptions) to _openai_complete."""
    calls = []
    seq = list(script)

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(json)
        r = seq.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    old_post, old_sleep = httpx.post, R.time.sleep
    old_cfg = {k: getattr(R, k) for k in cfg}
    spent = []
    old_record = R._record_spend
    try:
        httpx.post = fake_post
        R.time.sleep = lambda *_: None            # no real backoff in the test
        R._record_spend = lambda c: (spent.append(c), 0.0)[1]
        R.get_credit_status = lambda: {"exhausted": False, "spent_usd": 0,
                                       "budget_usd": 25}
        for k, v in cfg.items():
            setattr(R, k, v)
        text = R._openai_complete("prompt", task="deep", max_tokens=1000,
                                  system="sys", cache_context="DOCS")
    finally:
        httpx.post, R.time.sleep, R._record_spend = old_post, old_sleep, old_record
        for k, v in old_cfg.items():
            setattr(R, k, v)
    return text, calls, (spent[0] if spent else 0.0)


# 1 ── happy path: cached prompt tokens bill at 10% of input price.
R._PRICING["testmodel"] = (10.0, 100.0)
text, calls, cost = run([_ok("hello", prompt=1000, cached=800, out=10)],
                        _OA_DEEP_MODEL="testmodel")
assert text == "hello", text
assert abs(cost - ((200 * 10.0 + 800 * 1.0 + 10 * 100.0) / 1e6)) < 1e-12, cost
# cache_context must be the FIRST message — OpenAI caches prompt prefixes.
assert calls[0]["messages"][0]["content"] == "DOCS", calls[0]["messages"][0]
assert calls[0]["max_completion_tokens"] > 1000, "no reasoning headroom"

# 2 ── 429 is retried, then succeeds.
text, calls, _ = run([_resp(429, {"error": {"message": "rate limit"}}),
                      _ok("second try")])
assert text == "second try", text
assert len(calls) == 2, len(calls)

# 3 ── reasoning ate the budget (empty text + finish_reason=length): retry with
#      a doubled budget.
text, calls, _ = run([_ok("", finish="length"), _ok("recovered")])
assert text == "recovered", text
assert calls[1]["max_completion_tokens"] == 2 * calls[0]["max_completion_tokens"]

# 4 ── 400 is a real error: no retry, empty string, no crash.
text, calls, _ = run([_resp(400, {"error": {"message": "bad model"}})])
assert text == "" and len(calls) == 1, (text, len(calls))

# 5 ── all attempts fail: empty string, not an exception.
text, calls, _ = run([httpx.ConnectError("boom")] * 3, _OA_RETRIES=3)
assert text == "" and len(calls) == 3, (text, len(calls))

# 6 ── *-pro models go to the Responses API, and its shapes parse.
def _ok_resp(text, inp=1000, cached=0, out=10, status="completed"):
    return _resp(200, {
        "status": status,
        "output": [{"type": "reasoning", "summary": []},
                   {"type": "message",
                    "content": [{"type": "output_text", "text": text}]}],
        "usage": {"input_tokens": inp, "output_tokens": out,
                  "input_tokens_details": {"cached_tokens": cached},
                  "output_tokens_details": {"reasoning_tokens": out - 1}},
    })


assert R._use_responses("gpt-5.5-pro") and not R._use_responses("gpt-5.5")
R._PRICING["promodel-pro"] = (10.0, 100.0)
text, calls, cost = run([_ok_resp("pro answer", inp=1000, cached=800, out=10)],
                        _OA_DEEP_MODEL="promodel-pro")
assert text == "pro answer", text
assert abs(cost - ((200 * 10.0 + 800 * 1.0 + 10 * 100.0) / 1e6)) < 1e-12, cost
assert "input" in calls[0] and "messages" not in calls[0], calls[0].keys()
assert calls[0]["reasoning"] == {"effort": R._OA_DEEP_EFFORT}, calls[0]["reasoning"]

# 7 ── Responses API truncation (status=incomplete) also retries with 2x budget.
text, calls, _ = run([_ok_resp("", status="incomplete"), _ok_resp("recovered")],
                     _OA_DEEP_MODEL="promodel-pro")
assert text == "recovered", text
assert calls[1]["max_output_tokens"] == 2 * calls[0]["max_output_tokens"]

# 8 ── longest pricing key wins (gpt-5.5 must not be priced as gpt-5).
assert R._model_pricing("gpt-5.5") == R._PRICING["gpt-5.5"]
assert R._model_pricing("gpt-5.4-mini") == R._PRICING["gpt-5.4-mini"]
assert R._model_pricing("claude-sonnet-4-6") == R._PRICING["sonnet"]

print("ALL OK")
