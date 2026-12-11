# router.py — AKG AI ClaimBrain v13.0
# MODE SWITCH: LLM_MODE=cloud  → cloud API, provider per CLOUD_LLM_PROVIDER
#              LLM_MODE=local  → Ollama (original, unchanged)
#
# Cloud task routing (CLOUD_LLM_PROVIDER=openai, the default):
#   task="chunk" / "fast"   → OPENAI_FAST_MODEL   (cheapest tier)
#   task="classify"         → OPENAI_CLASSIFY_MODEL (defaults to the FAST tier)
#   task="deep" / "summary" → OPENAI_DEEP_MODEL    (reasoning tier)
# CLOUD_LLM_PROVIDER=anthropic keeps the old Claude Haiku/Sonnet routing.
from __future__ import annotations
import asyncio, json, logging, os, re, threading, time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from backend.env_loader import load_project_env
from backend import strict_runtime as SR

load_project_env()
log = logging.getLogger(__name__)

# ─── Credit budget tracking ──────────────────────────────────────────────────
# Budget is the amount of API credit "allowed" for this app (CLAUDE_BUDGET_USD).
# Every Claude call's cost is computed from the usage tokens the API returns and
# accumulated in storage/credit_spend.json. When spent >= budget, cloud calls
# are refused so a runaway job cannot drain the whole Anthropic balance.
# CLAUDE_BUDGET_USD=unlimited (or none / off / disabled) removes ONLY this local cap:
# spend is still recorded, priced and ledgered; provider quota / auth / rate-limit errors,
# timeouts, bounded retries and the concurrency governor are untouched. A number keeps the cap.
_UNLIMITED_WORDS = {"unlimited", "none", "off", "disabled", "no_limit", "no-limit"}


def parse_budget(raw) -> "float | None":
    """None = no internal cap; a number = the cap; unset / unparseable = the old default 5."""
    v = str(raw if raw is not None else "5").strip().lower()
    if v in _UNLIMITED_WORDS:
        return None
    try:
        return float(v)
    except ValueError:
        log_ = logging.getLogger(__name__)
        log_.error("CLAUDE_BUDGET_USD=%r is neither a number nor 'unlimited': the default cap 5 applies", raw)
        return 5.0


_BUDGET_USD  = parse_budget(os.getenv("CLAUDE_BUDGET_USD", "5"))
_WARN_LEFT   = float(os.getenv("CLAUDE_BUDGET_WARN_USD", "1"))
_SPEND_FILE  = Path(__file__).resolve().parent.parent.parent / "storage" / "credit_spend.json"
_spend_lock  = threading.Lock()

# USD per MTok: (input, output). Anthropic: cache write = 1.25x input, cache
# read = 0.1x input. OpenAI: cached prompt tokens = 0.1x input unless
# _CACHED_PRICE names the model's own rate; GPT-5.6 and later bill cache WRITES
# (implicit caching, on by default) at 1.25x input and report them as
# cache_write_tokens. Longest key wins, so "gpt-5.5" beats "gpt-5". Override any
# price from .env with OPENAI_PRICE_<MODEL>=in/out (e.g. OPENAI_PRICE_GPT_6_SOL=2/10).
# OpenAI's published Standard short-context rates (developers.openai.com/api/docs/
# pricing, read 2026-10-22).
_PRICING = {
    "haiku": (1.0, 5.0), "sonnet": (3.0, 15.0),
    "gpt-5-nano": (0.05, 0.40), "gpt-5-mini": (0.25, 2.0),
    "gpt-5.4-nano": (0.20, 1.25), "gpt-5.4-mini": (0.75, 4.50),
    "gpt-5.4-pro": (30.0, 180.0), "gpt-5.5-pro": (30.0, 180.0),
    "gpt-5-pro": (15.0, 120.0),
    "gpt-5": (1.25, 10.0), "gpt-5.1": (1.25, 10.0), "gpt-5.2": (1.75, 14.0),
    "gpt-5.4": (2.50, 15.0),
    "gpt-5.5": (5.0, 30.0),
    # GPT-5.6: Sol promotional pricing is $4/$20 through at least Nov 21, 2026.
    # Keep the tiers separate so routing savings are measurable.
    "gpt-5.6": (4.0, 20.0),
    "gpt-5.6-sol": (4.0, 20.0),
    "gpt-5.6-terra": (2.0, 12.0),
    "gpt-5.6-luna": (0.20, 1.20),
    # GPT-6 family
    "gpt-6-astra": (10.0, 50.0),
    "gpt-6.1-sol": (2.0, 10.0),
    "gpt-6-sol": (2.0, 10.0),
    "gpt-6-luna": (0.10, 0.50),
    # Embeddings (text-embedding-3-*): input-only, no output tokens.
    "text-embedding-3-large": (0.13, 0.0),
    "text-embedding-3-small": (0.02, 0.0),
    "text-embedding": (0.13, 0.0),
}
# A cached-input rate that is NOT 10% of the input rate (USD / 1M tokens).
_CACHED_PRICE = {"gpt-6.1-sol": 0.10}
# Long context (> 272K input tokens): input / cache rates x2, output x1.5.
_LONG_CTX_KEYS = {"gpt-5.4", "gpt-5.4-pro", "gpt-5.5", "gpt-5.5-pro", "gpt-5.6", "gpt-5.6-sol",
                  "gpt-5.6-terra", "gpt-5.6-luna", "gpt-6-astra", "gpt-6.1-sol", "gpt-6-sol", "gpt-6-luna"}
# Every key above whose rate is a published list price. Anything else is an
# ESTIMATE and is reported as such by get_llm_stats() — a cost figure the
# system guessed must never be presented as one the provider charged.
_PRICE_PUBLISHED = {
    "haiku", "sonnet", "gpt-5-nano", "gpt-5-mini", "gpt-5.4-nano",
    "gpt-5.4-mini", "gpt-5.4-pro", "gpt-5.5-pro", "gpt-5-pro", "gpt-5", "gpt-5.1", "gpt-5.2",
    "gpt-5.4", "gpt-5.5", "gpt-5.6", "gpt-5.6-sol", "gpt-5.6-terra",
    "gpt-5.6-luna", "gpt-6-astra", "gpt-6.1-sol", "gpt-6-sol", "gpt-6-luna",
    "text-embedding-3-large", "text-embedding-3-small",
}
_PRICE_OVERRIDDEN: set = set()
for _k, _v in list(os.environ.items()):
    if _k.startswith("OPENAI_PRICE_") and "/" in _v:
        try:
            _m = _k[len("OPENAI_PRICE_"):].lower().replace("_", "-").replace("--", ".")
            _i, _o = _v.split("/")
            _PRICING[_m] = (float(_i), float(_o))
            _PRICE_OVERRIDDEN.add(_m)
        except Exception:
            pass


def _price_key(model: str) -> str:
    name = str(model or "").lower()
    hit = [k for k in _PRICING if name == k
           or re.fullmatch(re.escape(k) + r"-\d{4}-\d{2}-\d{2}", name)
           or (k in {"haiku", "sonnet"} and re.search(r"(?:^|-)" + k + r"(?:-|$)", name))]
    return max(hit, key=len) if hit else ""


def _model_pricing(model: str) -> tuple:
    k = _price_key(model)
    if k:
        return _PRICING[k]
    return _PRICING["sonnet"]  # unknown model: assume the expensive one


def estimate_token_cost(model: str, tokens_in: int, cached: int = 0,
                        tokens_out: int = 0, cache_write: int = 0) -> float:
    """Estimate provider cost from OBSERVED usage.

    `tokens_in` is total input usage. `cache_write` (Anthropic; OpenAI GPT-5.6 and
    later) is part of that total and is billed at 1.25x input. A cache read bills
    at the model's own cached rate (_CACHED_PRICE), else 10% of input. Requests
    above 272K input tokens on a _LONG_CTX_KEYS model use 2x input / cache rates
    and 1.5x output rates.
    """
    p_in, p_out = _model_pricing(model)
    total_in = max(0, int(tokens_in or 0))
    cached_n = max(0, min(int(cached or 0), total_in))
    write_n = max(0, min(int(cache_write or 0), total_in - cached_n))
    uncached_n = max(0, total_in - cached_n - write_n)
    key = _price_key(model)
    long_ctx = key in _LONG_CTX_KEYS and total_in > 272_000
    in_mult = 2.0 if long_ctx else 1.0
    out_mult = 1.5 if long_ctx else 1.0
    p_cached = _CACHED_PRICE.get(key, p_in * 0.10)
    return (
        uncached_n * p_in * in_mult
        + cached_n * p_cached * in_mult
        + write_n * p_in * 1.25 * in_mult
        + int(tokens_out or 0) * p_out * out_mult
    ) / 1_000_000.0


def worst_case_cost(model: str, request_bytes: int, out_tokens: int) -> float:
    """The most ONE provider attempt can cost: every input token billed as a cache
    write (1.25x) -- a byte-level tokenizer never makes a token of less than one byte,
    so the request's UTF-8 bytes bound its tokens -- at the long-context rates when
    that bound passes 272K, plus every output token it is allowed (reasoning included).
    An unpriced model is reserved at the highest rate this table knows."""
    if _price_key(model):
        p_in, p_out = _model_pricing(model)
    else:
        p_in, p_out = (max(v[0] for v in _PRICING.values()), max(v[1] for v in _PRICING.values()))
    toks = max(0, int(request_bytes or 0))
    long_ctx = toks > 272_000
    return (toks * p_in * 1.25 * (2.0 if long_ctx else 1.0)
            + max(0, int(out_tokens or 0)) * p_out * (1.5 if long_ctx else 1.0)) / 1_000_000.0


def provider_of(model: str) -> str:
    """The provider a model name belongs to (for a ledger row that does not say)."""
    m = str(model or "").lower()
    if m.startswith("claude") or any(x in m for x in ("haiku", "sonnet", "opus")):
        return "anthropic"
    if m.startswith(("gpt-", "o1", "o3", "o4", "text-embedding", "chatgpt", "chat-latest")):
        return "openai"
    return "unknown"


def price_basis(model: str) -> str:
    """"published" when the rate is the provider's list price, "estimated"
    when this file is guessing (an unpublished tier, or an unknown model
    priced defensively), "configured" when .env set it explicitly."""
    k = _price_key(model)
    if not k:
        return "estimated"
    if k in _PRICE_OVERRIDDEN:
        return "configured"
    return "published" if k in _PRICE_PUBLISHED else "estimated"


def _read_spend() -> float:
    try:
        return float(json.loads(_SPEND_FILE.read_text())["spent_usd"])
    except Exception:
        return 0.0


def _record_spend(cost: float) -> float:
    """Add cost to the persistent counter; returns new total."""
    with _spend_lock:
        total = _read_spend() + cost
        _SPEND_FILE.parent.mkdir(parents=True, exist_ok=True)
        _SPEND_FILE.write_text(json.dumps(
            {"spent_usd": round(total, 6), "budget_usd": _BUDGET_USD}))
        return total


# P0-4: an LLM call that fails returns "" — indistinguishable from "the
# document did not contain this". Every caller swallows the exception, so a
# blown budget or a bad key produces a complete-looking report with blank
# narrative and HTTP 200. Count the failures so /api/health and /api/credits
# can say so out loud. Process-local on purpose: it answers "is this run
# degraded", not "how many failures ever".
_fail_lock = threading.Lock()
_FAILS = {"count": 0, "last_error": "", "last_task": "", "last_kind": "", "kinds": {}}

# WHAT a "" from a provider call means. A blank answer used to read as "the provider
# returned no answer" whatever happened -- a call this application's own spending limit
# refused BEFORE it was sent looked exactly like an empty reply.
#   SPENDING_LIMIT     CLAUDE_BUDGET_USD (this application's limit) refused it before transport
#   AUTHENTICATION     API key missing, or HTTP 401 / 403
#   QUOTA_EXCEEDED     the provider account's quota / credit is used up (never retried)
#   RATE_LIMITED       HTTP 429 after the bounded retries
#   TIMEOUT / NETWORK  no answer within the read timeout / the connection failed
#   CONTEXT_TOO_LONG   the request exceeds the model's context
#   PROVIDER_ERROR     any other HTTP error
#   EMPTY_RESPONSE     HTTP 200 carrying no text (a refusal, or the budget spent on reasoning)
#   MALFORMED_RESPONSE a body that is not an answer
FAILURE_KINDS = ("SPENDING_LIMIT", "AUTHENTICATION", "QUOTA_EXCEEDED", "RATE_LIMITED", "TIMEOUT",
                 "NETWORK", "CONTEXT_TOO_LONG", "PROVIDER_ERROR", "EMPTY_RESPONSE", "MALFORMED_RESPONSE")
# kinds the next attempt of the same run cannot fix: a run that meets one stops sending work
UNAVAILABLE_KINDS = frozenset({"SPENDING_LIMIT", "AUTHENTICATION", "QUOTA_EXCEEDED"})
# the surveyor's words for each kind (one '; '-free clause, safe inside a tagged note)
FAILURE_TEXT = {
    "SPENDING_LIMIT": "not sent - this application's spending limit (CLAUDE_BUDGET_USD) refused the call",
    "AUTHENTICATION": "the AI provider rejected the API key (or none is configured)",
    "QUOTA_EXCEEDED": "the AI provider account's quota or credit is used up",
    "RATE_LIMITED": "the AI provider rate-limited the call",
    "TIMEOUT": "the AI provider did not answer within the time limit",
    "NETWORK": "the AI provider could not be reached",
    "CONTEXT_TOO_LONG": "the request is longer than the model accepts",
    "PROVIDER_ERROR": "the AI provider returned an error",
    "EMPTY_RESPONSE": "the AI provider returned an empty answer",
    "MALFORMED_RESPONSE": "the AI provider's answer could not be read",
}
_QUOTA_MARKERS = ("insufficient_quota", "exceeded your current quota", "credit balance is too low",
                  "billing_hard_limit", "billing_not_active")
_CONTEXT_MARKERS = ("context_length_exceeded", "maximum context length", "prompt is too long",
                    "too many tokens")


def failure_kind(err: BaseException) -> str:
    """The FAILURE_KINDS entry of a provider exception: its class, HTTP status and the
    provider's error code -- read, never printed."""
    import httpx
    if isinstance(err, (httpx.TimeoutException, TimeoutError)):
        return "TIMEOUT"
    resp = getattr(err, "response", None)
    status = getattr(resp, "status_code", None)
    if isinstance(err, httpx.HTTPStatusError) and status:
        try:
            body = str(resp.text or "").lower()
        except Exception:
            body = ""
        if status == 402 or any(m in body for m in _QUOTA_MARKERS):
            return "QUOTA_EXCEEDED"
        if status in (401, 403):
            return "AUTHENTICATION"
        if status == 429:
            return "RATE_LIMITED"
        if any(m in body for m in _CONTEXT_MARKERS):
            return "CONTEXT_TOO_LONG"
        return "PROVIDER_ERROR"
    if isinstance(err, httpx.TransportError):
        return "NETWORK"
    return "MALFORMED_RESPONSE"


def record_llm_failure(task: str, err: str, kind: str = "PROVIDER_ERROR") -> None:
    kind = kind if kind in FAILURE_KINDS else "PROVIDER_ERROR"
    _call_state.failure = kind              # what THIS thread's last call met (call_with_completion)
    try:
        with _tel_lock:
            _TEL["total"]["failures"] += 1
    except Exception:
        pass
    with _fail_lock:
        _FAILS["count"] += 1
        _FAILS["last_task"] = str(task or "")
        _FAILS["last_error"] = str(err or "")[:300]
        _FAILS["last_kind"] = kind
        _FAILS["kinds"][kind] = _FAILS["kinds"].get(kind, 0) + 1


def get_llm_failures() -> dict:
    with _fail_lock:
        return dict(_FAILS, kinds=dict(_FAILS["kinds"]))


def last_call_failure() -> str:
    """The FAILURE_KINDS entry the most recent provider call on THIS thread met ("" = none)."""
    return str(getattr(_call_state, "failure", "") or "")


# ─────────────────────────────────────────────────────────────────────────────
# LLM telemetry (2026-09-05) — process-local, no I/O, no secrets.
#
# Cost and token figures in the docs were code-based ESTIMATES because nothing
# aggregated what the provider actually returned: the numbers were logged
# per call and then thrown away. This accumulates them so a real run can be
# MEASURED — read it from GET /api/llm/stats, reset it before a run.
# ─────────────────────────────────────────────────────────────────────────────
_tel_lock = threading.Lock()


def _new_tel() -> dict:
    return {"calls": 0, "tokens_in": 0, "tokens_cached": 0,
            "tokens_cache_write": 0, "tokens_out": 0,
            "tokens_reasoning": 0, "cost_usd": 0.0, "retries": 0,
            "truncations": 0, "failures": 0, "seconds": 0.0}


_TEL = {"total": _new_tel(), "by_task": {}, "by_model": {},
        "by_attribution": {}, "started_at": time.time()}


def record_llm_call(task: str, model: str, tok_in: int, cached: int,
                    tok_out: int, reasoning: int, cost: float,
                    seconds: float, retries: int = 0,
                    truncated: bool = False, failed: bool = False,
                    cache_write: int = 0) -> None:
    """One finished provider call. Never raises — telemetry must not break a run."""
    try:
        with _tel_lock:
            for bucket in (_TEL["total"],
                           _TEL["by_task"].setdefault(str(task or "?"), _new_tel()),
                           _TEL["by_model"].setdefault(str(model or "?"), _new_tel())):
                bucket["calls"] += 1
                bucket["tokens_in"] += int(tok_in or 0)
                bucket["tokens_cached"] += int(cached or 0)
                bucket["tokens_cache_write"] += int(cache_write or 0)
                bucket["tokens_out"] += int(tok_out or 0)
                bucket["tokens_reasoning"] += int(reasoning or 0)
                bucket["cost_usd"] += float(cost or 0.0)
                bucket["retries"] += int(retries or 0)
                bucket["truncations"] += 1 if truncated else 0
                bucket["failures"] += 1 if failed else 0
                bucket["seconds"] += float(seconds or 0.0)
    except Exception:
        pass


def get_llm_stats() -> dict:
    with _tel_lock:
        def _r(d):
            out = dict(d)
            out["cost_usd"] = round(out["cost_usd"], 6)
            out["seconds"] = round(out["seconds"], 2)
            return out
        by_model = {}
        for k, v in _TEL["by_model"].items():
            row = _r(v)
            # Token counts are what the provider reported (OBSERVED). The money
            # is those tokens x a rate, and for a tier whose list price is not
            # published that rate is an ESTIMATE — say so rather than let a
            # guessed figure read as a billed one.
            row["price_basis"] = price_basis(k)
            by_model[k] = row
        return {"total": _r(_TEL["total"]),
                "by_task": {k: _r(v) for k, v in _TEL["by_task"].items()},
                # Every provider call is exactly one of: attributed to a case
                # (its ledger) or SYSTEM / unattributed (the _system ledger).
                # attributed + unattributed == total, call for call.
                "by_attribution": {k: _r(v) for k, v in _TEL["by_attribution"].items()},
                "by_model": by_model,
                "usage_basis": "observed_provider_usage",
                "cost_basis": ("published_rate"
                               if all(r["price_basis"] != "estimated"
                                      for r in by_model.values())
                               else "estimated_rate"),
                "window_seconds": round(time.time() - _TEL["started_at"], 1)}


def reset_llm_stats() -> None:
    with _tel_lock:
        _TEL["total"] = _new_tel()
        _TEL["by_task"] = {}
        _TEL["by_attribution"] = {}
        _TEL["by_model"] = {}
        _TEL["started_at"] = time.time()


# ─────────────────────────────────────────────────────────────────────────────
# Truncation signal (P0-A, 2026-09-06)
#
# A reasoning model that runs out of completion budget returns finish_reason=
# "length" (chat) / status="incomplete" (responses). The text it DID emit was
# returned to the caller as if it were the whole answer, so a JSON extraction
# cut off mid-object was salvaged by the lenient parser and stored as that
# document's COMPLETE field set — silent evidence loss with no marker anywhere.
#
# The completion contract stays `-> str` (75 call sites), so the flag rides a
# thread-local the caller reads immediately after its own call. Every call in
# this module runs the HTTP request on the calling thread, and the extraction
# workers each own a thread, so the flag can never be read across calls.
# ─────────────────────────────────────────────────────────────────────────────
_call_state = threading.local()


def _set_truncated(flag: bool) -> None:
    _call_state.truncated = bool(flag)


def last_call_truncated() -> bool:
    """True when the most recent completion on THIS thread was cut off by the
    completion budget. Callers that parse structured output must treat a
    truncated answer as INCOMPLETE, never as a finished result."""
    return bool(getattr(_call_state, "truncated", False))


@dataclass(frozen=True)
class CompletionOutcome:
    """Text plus the completion state captured for that exact provider call."""
    text: str
    complete: bool
    reason: str = ""
    failure: str = ""      # FAILURE_KINDS: why no text came back ("" when text came back)


def call_with_completion(router, method: str, *args, **kwargs) -> CompletionOutcome:
    """Invoke one router method and atomically capture its completion state.

    Non-empty or syntactically valid-looking text is not proof of completion:
    providers may return it together with ``finish_reason=length``.
    """
    SR.checkpoint()
    _set_truncated(False)
    _call_state.failure = ""
    text = str(getattr(router, method)(*args, **kwargs) or "")
    truncated = last_call_truncated()
    if SR.enabled() and (truncated or not text.strip()):
        SR.fail("STRICT_SINGLE_ATTEMPT_TRUNCATED" if truncated else "STRICT_PROVIDER_EMPTY_RESPONSE")
    return CompletionOutcome(
        text=text,
        complete=bool(text.strip()) and not truncated,
        reason="provider_truncated" if truncated else ("" if text.strip() else "empty"),
        failure="" if text.strip() else (last_call_failure() or "EMPTY_RESPONSE"),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Provider-level execution governor (P1-H, 2026-09-06)
#
# doc_repo had its own semaphore, which bounded extraction only: narrative
# generation, the legacy prefetch calls, field_extraction and chat each opened
# their own thread pools, so the real ceiling was the sum of every pool. One
# governor here is the only place that can bound them all, because every path
# funnels through complete() / cached_complete().
#
# Nested acquisition would deadlock (a BoundedSemaphore is not reentrant), so
# it is re-entrant per thread: a caller that already holds it passes straight
# through instead of blocking on itself.
# ─────────────────────────────────────────────────────────────────────────────
def _max_llm_concurrency() -> int:
    try:
        return max(1, int(os.getenv("LLM_MAX_CONCURRENT_CALLS",
                                    os.getenv("REPO_MAX_CONCURRENT_CALLS", "6"))))
    except Exception:
        return 6


_LLM_GATE = threading.BoundedSemaphore(_max_llm_concurrency())


class _Governor:
    """Re-entrant per thread; bounds concurrent provider calls process-wide."""

    def __enter__(self):
        if getattr(_call_state, "in_gate", False):
            self._held = False
            return self
        _LLM_GATE.acquire()
        _call_state.in_gate = True
        self._held = True
        return self

    def __exit__(self, *exc):
        if getattr(self, "_held", False):
            _call_state.in_gate = False
            try:
                _LLM_GATE.release()
            except ValueError:
                pass
        return False


def llm_gate() -> "_Governor":
    return _Governor()


# ─────────────────────────────────────────────────────────────────────────────
# Per-case spend ledger (P1-K, 2026-09-06)
#
# The telemetry above is per PROCESS. This attributes each call to the case it
# was made for, which is what answers "what did this claim cost". Written as
# one JSON object per line (append-only, no read-modify-write), so concurrent
# extraction threads cannot lose each other's rows.
#
# The case id rides the same thread-local as the truncation flag. A worker
# thread does not inherit it, so the pools that fan out re-enter case_scope()
# with the id captured at submit time.
# ─────────────────────────────────────────────────────────────────────────────
_LEDGER_DIR = Path(__file__).resolve().parent.parent.parent / "storage" / "llm_ledger"
_ledger_lock = threading.Lock()
_LEDGER_ON = os.getenv("LLM_LEDGER_ENABLED", "true").strip().lower() not in ("0", "false", "no")


def set_case(case_id: str = "", op: str = "") -> None:
    _call_state.case_id = str(case_id or "")
    if op:
        _call_state.op = str(op)


# Which cases have an open case_scope anywhere in the process. A worker thread
# spawned inside a scope starts with an EMPTY thread-local, so every call it
# made was dropped from the ledger: on a real case the four policy-structure
# window calls (and every OCR-cleanup call) were invisible, and the per-case
# cost the product reported was roughly half of what was actually spent. The
# fallback is used ONLY when exactly one case is open, so two cases running at
# once still cannot be attributed to each other.
_open_cases: dict = {}
_open_lock = threading.Lock()


def get_case() -> str:
    own = str(getattr(_call_state, "case_id", "") or "")
    if own:
        return own
    with _open_lock:
        if len(_open_cases) == 1:
            return next(iter(_open_cases))
    return ""


class case_scope:
    """with case_scope(session_id, "extract"): ... — attributes every provider
    call made on this thread inside the block to that case and operation."""

    def __init__(self, case_id: str, op: str = "", **detail):
        self.case_id, self.op, self.detail = str(case_id or ""), str(op or ""), detail

    def __enter__(self):
        self._prev = (getattr(_call_state, "case_id", ""),
                      getattr(_call_state, "op", ""),
                      getattr(_call_state, "detail", {}))
        _call_state.case_id, _call_state.op = self.case_id, self.op
        _call_state.detail = dict(self.detail)
        if self.case_id:
            with _open_lock:
                _open_cases[self.case_id] = _open_cases.get(self.case_id, 0) + 1
        return self

    def __exit__(self, *exc):
        (_call_state.case_id, _call_state.op, _call_state.detail) = self._prev
        if self.case_id:
            with _open_lock:
                n = _open_cases.get(self.case_id, 0) - 1
                if n > 0:
                    _open_cases[self.case_id] = n
                else:
                    _open_cases.pop(self.case_id, None)
        return False


# A call made outside every case_scope (or while two cases are open, so it
# cannot be pinned to either) is SYSTEM / unattributed. It used to be dropped
# from every ledger, so a case's ledger silently under-reported what the
# process spent. It is now written to this ledger and counted apart.
SYSTEM_LEDGER = "_system"


def _ledger_path(case_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", case_id)[:80] or SYSTEM_LEDGER
    return _LEDGER_DIR / f"{safe}.jsonl"


def _tally_attribution(bucket: str, row: dict) -> None:
    try:
        with _tel_lock:
            b = _TEL["by_attribution"].setdefault(bucket, _new_tel())
            if row.get("cost_status") == "unknown":
                # H3: an attempt whose usage the provider never reported is not a
                # $0 call -- it is counted apart and never summed as a cost
                b["unknown_cost_attempts"] = b.get("unknown_cost_attempts", 0) + 1
                return
            b["calls"] += 1
            for k in ("tokens_in", "tokens_cached", "tokens_out", "tokens_reasoning"):
                b[k] += int(row.get(k) or 0)
            b["cost_usd"] += float(row.get("cost_usd") or 0.0)
    except Exception:
        pass


def record_case_call(model: str, task: str, row: dict) -> None:
    """Append one ledger row: to the case's ledger, or -- when no case can be
    established -- to the SYSTEM ledger, labelled unattributed. Every call the
    process makes is in exactly one ledger. Never raises."""
    case_id = get_case()
    if SR.enabled() and (price_basis(model) == "estimated" or row.get("usage_status") != "observed"):
        row = dict(row, cost_status="unknown", cost_usd=None)
    SR.observe(row)
    _tally_attribution("attributed" if case_id else "unattributed", row)
    if not _LEDGER_ON:
        return
    try:
        entry = {
            "ts": round(time.time(), 3),
            "case": case_id or SYSTEM_LEDGER,
            "attribution": "case" if case_id else "unattributed",
            "operation": str(getattr(_call_state, "op", "") or task),
            "task": task,
            "model": model,
            # the provider THIS call went to (the provider functions say so; any other
            # writer is read from its model name)
            "provider": provider_of(model),
            "price_basis": price_basis(model),
        }
        entry.update(getattr(_call_state, "detail", {}) or {})
        entry.update(row)
        _LEDGER_DIR.mkdir(parents=True, exist_ok=True)
        line = json.dumps(entry, ensure_ascii=False)
        with _ledger_lock:
            with open(_ledger_path(case_id), "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception:
        pass


def get_case_ledger(case_id: str) -> dict:
    """Totals + rows for one case, read back from the ledger file."""
    rows: list = []
    try:
        p = _ledger_path(case_id)
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except Exception:
                        continue
    except Exception:
        pass
    def _zero():
        return {"calls": 0, "tokens_in": 0, "tokens_cached": 0, "tokens_out": 0,
                "tokens_reasoning": 0, "cost_usd": 0.0, "retries": 0,
                "truncations": 0, "seconds": 0.0, "unknown_cost_attempts": 0}
    tot = _zero()
    by_op: dict = {}
    estimated_cost = False
    for r in rows:
        for b in (tot, by_op.setdefault(str(r.get("operation") or "?"), _zero())):
            if r.get("cost_status") == "unknown":      # H3: never a $0 call
                b["unknown_cost_attempts"] += 1
                b["seconds"] += float(r.get("seconds") or 0.0)
                continue
            b["calls"] += 1
            for k in ("tokens_in", "tokens_cached", "tokens_out",
                      "tokens_reasoning", "retries"):
                b[k] += int(r.get(k) or 0)
            b["cost_usd"] += float(r.get("cost_usd") or 0.0)
            b["truncations"] += 1 if r.get("truncated") else 0
            b["seconds"] += float(r.get("seconds") or 0.0)
        if r.get("price_basis") != "published":
            estimated_cost = True
    for b in [tot] + list(by_op.values()):
        b["cost_usd"] = round(b["cost_usd"], 6)
        b["seconds"] = round(b["seconds"], 2)
    return {"case": case_id, "total": tot, "by_operation": by_op,
            "rows": rows[-200:],
            # Token counts come from the provider's usage block (OBSERVED);
            # the money is OBSERVED usage x a rate that may be ESTIMATED.
            "usage_basis": "observed_provider_usage",
            "cost_basis": "estimated_rate" if estimated_cost else "published_rate"}


def reset_case_ledger(case_id: str) -> bool:
    try:
        p = _ledger_path(case_id)
        if p.exists():
            p.unlink()
        return True
    except Exception:
        return False


def _left(spent: float):
    """USD left under the internal cap; None when no cap is configured."""
    return None if _BUDGET_USD is None else _BUDGET_USD - spent


def get_credit_status() -> dict:
    spent = _read_spend()
    cap = _BUDGET_USD is not None
    left  = max(_BUDGET_USD - spent, 0.0) if cap else None
    exhausted = cap and spent >= _BUDGET_USD
    fails = get_llm_failures()
    return {
        # The INTERNAL cap only (CLAUDE_BUDGET_USD) -- never the provider's account balance,
        # which this application does not read.
        "budget_cap_enabled": cap,
        "budget_usd": round(_BUDGET_USD, 2) if cap else None,
        "spent_usd":  round(spent, 4),
        "spent_basis": "estimated from provider-reported tokens at configured rates",
        "left_usd":   round(left, 4) if cap else None,
        "low":        cap and left <= _WARN_LEFT,
        "exhausted":  exhausted,
        "provider_balance_known": False,
        "llm_failures":   fails["count"],
        "llm_failure_kinds": fails["kinds"],
        "last_llm_error": fails["last_error"],
        "last_llm_task":  fails["last_task"],
        "last_llm_failure_kind": fails["last_kind"],
        "degraded":       fails["count"] > 0 or exhausted,
    }


# ─── Hard spending limit: every attempt reserves its worst case first ────────
# The budget check refused a call only once the spend had ALREADY reached the
# limit, so the calls in flight (up to LLM_MAX_CONCURRENT_CALLS, each with its
# retries) could carry the spend past it. Every outbound attempt now RESERVES its
# worst_case_cost() before it is sent and is refused -- before transport -- when the
# recorded spend + every reservation in flight + its own would pass CLAUDE_BUDGET_USD
# (the one spending limit, whatever the provider). The reservation is released when
# the attempt's observed cost is recorded (settle_spend) or it ends without one.
_reserve_lock = threading.Lock()
_reserve_cv = threading.Condition(_reserve_lock)
_reserved = {"usd": 0.0}


def admit_spend(worst: float, wait_s: float = 0.0) -> bool:
    """Reserve `worst` USD for ONE attempt; False (nothing reserved) when it could pass the limit.

    `wait_s`: while only the reservations IN FLIGHT stand in the way -- this attempt ALONE fits
    the limit -- wait up to that long for them to settle instead of refusing a call the limit
    allows. Near the limit an immediate refusal failed most of a concurrent fan-out (worst cases
    reserved side by side) although the calls, run as the reservations settled, fit; the limit
    itself is unchanged: nothing is admitted past it. An attempt that alone could pass it is
    refused at once."""
    deadline = time.monotonic() + max(0.0, float(wait_s or 0.0))
    with _reserve_cv:
        while True:
            status = get_credit_status()
            spent, budget = status.get("spent_usd"), status.get("budget_usd")
            if status.get("exhausted"):
                return False
            if budget is None:      # no internal cap: nothing to reserve against
                _reserved["usd"] += worst
                return True
            known = isinstance(spent, (int, float)) and isinstance(budget, (int, float))
            if known and spent + worst > budget:
                return False
            if not known or spent + _reserved["usd"] + worst <= budget:
                _reserved["usd"] += worst
                return True
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            _reserve_cv.wait(left)


def settle_spend(worst: float, cost: float) -> float:
    """Record the attempt's observed cost and release its reservation, under one lock."""
    with _reserve_cv:
        total = _record_spend(cost)
        _reserved["usd"] = max(0.0, _reserved["usd"] - worst)
        _reserve_cv.notify_all()
        return total


def release_spend(worst: float) -> None:
    with _reserve_cv:
        _reserved["usd"] = max(0.0, _reserved["usd"] - worst)
        _reserve_cv.notify_all()


def _refused(task: str, worst: float, provider: str) -> str:
    """A pre-transport refusal by CLAUDE_BUDGET_USD: logged, counted as SPENDING_LIMIT, ''."""
    st = get_credit_status()
    log.error("%s [%s] BLOCKED before transport by the spending limit (CLAUDE_BUDGET_USD): its worst "
              "case $%.4f cannot fit beside $%.2f spent of $%.2f -- raise CLAUDE_BUDGET_USD in .env "
              "(and restart) or reset storage/credit_spend.json", provider, task, worst,
              st.get("spent_usd") or 0.0, st.get("budget_usd") or 0.0)
    record_llm_failure(task, "spending limit", "SPENDING_LIMIT")
    return ""


def _request_bytes(*parts: str) -> int:
    """The UTF-8 size of a request's text, plus a margin for the message framing."""
    return sum(len(str(p or "").encode("utf-8")) for p in parts) + 1024

_MODE         = os.getenv("LLM_MODE", "local").lower()
_HAIKU_MODEL  = os.getenv("CLAUDE_HAIKU_MODEL",  "claude-haiku-4-5")
_SONNET_MODEL = os.getenv("CLAUDE_SONNET_MODEL",  "claude-sonnet-4-6")
_ANTHROPIC_KEY= os.getenv("ANTHROPIC_API_KEY", "")

# ─── Cloud provider switch ───────────────────────────────────────────────────
# CLOUD_LLM_PROVIDER=openai    → GPT-5.x (default; every task, every module)
# CLOUD_LLM_PROVIDER=anthropic → the original Claude Haiku/Sonnet path
# Only this file knows the difference — LLM_MODE=cloud still means "cloud" to
# every caller (ocr/engine.py, doc_repo, repo_narrative, query_engine ...).
_PROVIDER      = os.getenv("CLOUD_LLM_PROVIDER", "openai").strip().lower()
_OPENAI_KEY    = os.getenv("OPENAI_API_KEY", "").strip()
_OA_FAST_MODEL = os.getenv("OPENAI_FAST_MODEL", "gpt-5.4-mini")
_OA_DEEP_MODEL = os.getenv("OPENAI_DEEP_MODEL", "gpt-5.5")
# Reasoning effort per tier: "none" | "low" | "medium" | "high". Extraction and
# OCR cleanup are mechanical (speed matters), narrative writing is not.
_OA_FAST_EFFORT = os.getenv("OPENAI_FAST_EFFORT", "low").strip().lower()
_OA_DEEP_EFFORT = os.getenv("OPENAI_DEEP_EFFORT", "medium").strip().lower()
# MIDDLE tier. "classify" used to share the FAST model, which left exactly two
# tiers for three kinds of work: per-page OCR cleanup (cheapest tier is right),
# grouped policy relevance (needs reasoning, but nothing like extraction), and
# extraction/narrative (deep). Defaults to the FAST tier, so an .env that does
# not set it behaves exactly as before.
_OA_MID_MODEL = os.getenv("OPENAI_CLASSIFY_MODEL", "").strip() or _OA_FAST_MODEL
_OA_MID_EFFORT = (os.getenv("OPENAI_CLASSIFY_EFFORT", "").strip().lower()
                  or _OA_FAST_EFFORT)


def task_model(task: str = "deep") -> str:
    """The model a cloud call of `task` is sent to -- the same choice the provider
    functions make. A read (a caller estimating a call's cost before making it)."""
    _validate_provider()
    if _PROVIDER == "openai":
        return (_OA_MID_MODEL if task == "classify" else
                _OA_FAST_MODEL if task in ("chunk", "fast") else _OA_DEEP_MODEL)
    return _HAIKU_MODEL if task in ("chunk", "fast", "classify") else _SONNET_MODEL
_OA_RETRIES     = max(1, int(os.getenv("OPENAI_MAX_RETRIES", "3")))


def _validate_provider() -> None:
    if _PROVIDER not in {"openai", "anthropic"}:
        raise ValueError("CLOUD_LLM_PROVIDER must be openai or anthropic")

# Completion-budget headroom for hidden reasoning tokens, per effort tier.
_REASONING_HEADROOM = {"none": 512, "low": 1536, "medium": 6144, "high": 12288}
_OA_TIMEOUT     = float(os.getenv("OPENAI_TIMEOUT", "180"))
_OA_BASE        = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
# The *-pro models are Responses-API only ("not a chat model" on
# /chat/completions), so the endpoint is picked from the model name. Force it
# for any other model with OPENAI_USE_RESPONSES=1.
_OA_FORCE_RESP  = os.getenv("OPENAI_USE_RESPONSES", "").strip().lower() in ("1", "true", "yes")


# H2: the HTTP READ timeout is REQUEST-AWARE. A deep read that may legitimately
# write a large answer (the P8 native policy read asks for up to 12,000 tokens)
# needs longer than a short classification; one flat 120 s made such a read time
# out near its allowed size and be re-issued. The timeout is the provider's base
# timeout or, when larger, a fixed overhead plus the request's own output
# allowance at a CONSERVATIVE generation rate -- bounded by a hard ceiling.
# A small request (classify, narrative) keeps its base timeout unchanged.
_TIMEOUT_OVERHEAD_SEC = float(os.getenv("LLM_TIMEOUT_OVERHEAD_SEC", "30"))
_MIN_OUTPUT_TOK_PER_SEC = float(os.getenv("LLM_MIN_OUTPUT_TOKENS_PER_SEC", "50"))
_MAX_READ_TIMEOUT_SEC = float(os.getenv("LLM_MAX_READ_TIMEOUT_SEC", "600"))
_ANTHROPIC_TIMEOUT = float(os.getenv("ANTHROPIC_TIMEOUT", "120"))


def read_timeout(output_tokens: int, base: float) -> float:
    """The read timeout for ONE request allowed `output_tokens` of output."""
    need = _TIMEOUT_OVERHEAD_SEC + max(0, int(output_tokens or 0)) / max(_MIN_OUTPUT_TOK_PER_SEC, 1.0)
    return max(float(base), min(need, _MAX_READ_TIMEOUT_SEC))


def record_failed_attempt(model: str, task: str, t0: float, attempt: int, err: BaseException,
                          effort: str = "", timeout: float = 0.0, provider: str = "") -> None:
    """H3: EVERY outbound provider attempt leaves a ledger outcome. An attempt that
    ended without a usage block (a timeout, a transport error, an HTTP error
    response) is written with usage UNAVAILABLE and cost UNKNOWN -- tokens and cost
    are null, never 0. Only the error CLASS and HTTP status are kept: no message
    text, no header, no key."""
    try:
        import httpx
        timed_out = isinstance(err, (httpx.TimeoutException, TimeoutError))
        status = getattr(getattr(err, "response", None), "status_code", None)
    except Exception:
        timed_out, status = isinstance(err, TimeoutError), None
    record_case_call(model, task, {
        **({"provider": provider} if provider else {}),
        "status": "timeout" if timed_out else "error",
        "attempt": int(attempt), "error_class": type(err).__name__,
        "http_status": status, "effort": effort or None,
        "timeout_sec": round(float(timeout), 1) if timeout else None,
        "seconds": round(time.time() - t0, 3),
        "usage_status": "unavailable", "cost_status": "unknown",
        "tokens_in": None, "tokens_cached": None, "tokens_out": None,
        "tokens_reasoning": None, "cost_usd": None,
    })


def _use_responses(model: str) -> bool:
    return _OA_FORCE_RESP or "-pro" in model or model.endswith("pro")

# ─── Local Ollama settings (unchanged) ───────────────────────────────────────
_PRIMARY_MODEL = os.getenv("LOCAL_LLM_MODEL", "qwen2.5:7b")
_VISION_MODEL  = os.getenv("VISION_MODEL",    "minicpm-v")
_BASE_URL      = os.getenv("OLLAMA_BASE_URL",  "http://127.0.0.1:11434")
_TIMEOUT       = int(os.getenv("OLLAMA_TIMEOUT", "300"))

_llama_index_models: dict = {}


def _get_ollama_llm(model_name: str, timeout: int = _TIMEOUT):
    key = f"{model_name}:{timeout}"
    if key in _llama_index_models:
        return _llama_index_models[key]
    try:
        from llama_index.llms.ollama import Ollama
    except ImportError:
        from llama_index.llms import Ollama
    llm = Ollama(model=model_name, base_url=_BASE_URL,
                 request_timeout=float(timeout), context_window=8192)
    _llama_index_models[key] = llm
    return llm


class StructuredOutputUnsupported(RuntimeError):
    """An output schema was requested from a provider / runtime this code has no NATIVE schema mechanism for.
    Raised BEFORE transport: a schema is never silently dropped."""


def _schema_kw(output_schema: Optional[dict]) -> dict:
    """Forward `output_schema` only when one is given, so every call without one is the call it was before."""
    return {"output_schema": output_schema} if output_schema is not None else {}


def _openai_schema(schema: dict) -> dict:
    """Copy a closed schema into OpenAI's strict dialect.

    OpenAI requires every property in `required`; optional properties become
    nullable. The caller's semantic validator still decides whether they apply.
    """
    if isinstance(schema, list):
        return [_openai_schema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: _openai_schema(v) for k, v in schema.items()}
    if "const" in out:
        out["enum"] = [out.pop("const")]
    if out.get("type") == "object" or "properties" in out:
        props = out.setdefault("properties", {})
        required = set(schema.get("required", []))
        for key in props:
            if key not in required:
                props[key] = {"anyOf": [props[key], {"type": "null"}]}
        out["required"] = list(props)
        out["additionalProperties"] = False
    return out


@SR.provider
def _claude_complete(prompt: str, task: str = "deep", max_tokens: int = 2048,
                     system: str = "", cache_context: str = "",
                     output_schema: Optional[dict] = None) -> str:
    """Call Anthropic Messages API.

    system=         short instruction block (not cached).
    cache_context=  large reusable block (the uploaded documents). When given,
                    it is sent as a separate system block tagged with
                    cache_control so Anthropic caches it. The first call pays
                    full input price + 25% write surcharge; every subsequent
                    call that reuses the SAME cache_context within ~5 min pays
                    only 10% of input price for that block. This is the single
                    biggest cost lever for multi-call report generation, where
                    the same documents feed Haiku extraction + several Sonnet
                    narrative calls.
    output_schema=  optional JSON schema: the reply is constrained by Anthropic's native structured output
                    (`output_config.format`, GA); the caller still receives — and validates — the text.
    """
    import httpx
    model = _HAIKU_MODEL if task in ("chunk", "fast", "classify") else _SONNET_MODEL
    if not _ANTHROPIC_KEY:
        SR.fail("STRICT_PROVIDER_KEY_MISSING")
        record_llm_failure(task, "Anthropic API key missing", "AUTHENTICATION")
        return ""
    t0 = time.time()

    status = get_credit_status()
    if status["exhausted"]:
        log.error("Claude [%s] BLOCKED — budget exhausted: spent $%.2f of $%.2f "
                  "(raise CLAUDE_BUDGET_USD in .env or reset storage/credit_spend.json)",
                  task, status["spent_usd"], status["budget_usd"])
        record_llm_failure(task, "budget exhausted", "SPENDING_LIMIT")
        return ""
    _set_truncated(False)
    _worst = 0.0
    ledgered, _timeout, _settled = False, 0.0, False
    try:
        body = {"model": model, "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": prompt}]}
        if output_schema is not None:
            body["output_config"] = {"format": {"type": "json_schema", "schema": output_schema}}

        # Build the system field. Two shapes:
        #  - plain string  → no caching (back-compat path)
        #  - list of blocks → cached document context + optional instruction
        sys_blocks = []
        if cache_context and cache_context.strip():
            sys_blocks.append({
                "type": "text",
                "text": cache_context.strip(),
                "cache_control": {"type": "ephemeral"},
            })
        if system and system.strip():
            sys_blocks.append({"type": "text", "text": system.strip()})

        if cache_context and cache_context.strip():
            body["system"] = sys_blocks            # list form → enables caching
        elif system and system.strip():
            body["system"] = system.strip()        # plain string → unchanged

        headers = {"x-api-key": _ANTHROPIC_KEY,
                   "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}

        # Hold the provider governor ONLY while the network request is in
        # flight. Retry backoff, response parsing and ledger I/O must not occupy
        # a scarce provider slot while no provider work is happening.
        _timeout = read_timeout(max_tokens, _ANTHROPIC_TIMEOUT)
        _worst = worst_case_cost(model, _request_bytes(json.dumps(body, ensure_ascii=False)), max_tokens)
        if not admit_spend(_worst, _MAX_READ_TIMEOUT_SEC):
            _w, _worst = _worst, 0.0
            return _refused(task, _w, "Claude")
        with llm_gate():
            resp = httpx.post(
                "https://api.anthropic.com/v1/messages",
                headers=headers,
                json=body,
                timeout=_timeout,
            )
        resp.raise_for_status()
        data = resp.json()
        # H3: the usage block is read BEFORE the text, so a malformed body after a
        # billed HTTP success still records what the provider reported
        _blocks = data.get("content") if isinstance(data, dict) else None
        _first = _blocks[0] if isinstance(_blocks, list) and _blocks and isinstance(_blocks[0], dict) else {}
        _malformed = not isinstance(_first.get("text"), str)
        if SR.enabled() and isinstance(_first.get("text"), str) and not _first["text"].strip():
            _malformed = True
        text = "" if _malformed else _first["text"].strip()
        # P0-A: "max_tokens" means the model was still writing. Flag it so a
        # structured caller never stores a half answer as a complete one.
        _truncated = (data.get("stop_reason") == "max_tokens")
        _set_truncated(_truncated)
        if _truncated:
            log.warning("Claude [%s] answer TRUNCATED at max_tokens — caller "
                        "must treat it as incomplete", task)
        u = data.get("usage", {}) or {}
        tok_in = (u.get("input_tokens", 0)
                  + u.get("cache_creation_input_tokens", 0)
                  + u.get("cache_read_input_tokens", 0))
        cache_read = u.get("cache_read_input_tokens", 0)
        cache_write = u.get("cache_creation_input_tokens", 0)
        cost = (estimate_token_cost(model, tok_in, cache_read,
                                    u.get("output_tokens", 0), cache_write) if u else None)
        spent = settle_spend(_worst, cost) if cost is not None else _read_spend()
        if cost is None:
            release_spend(_worst)
        _settled = True
        left  = _left(spent)
        # V-13 completion: telemetry was OpenAI-only, so a run on the Anthropic
        # provider reported zero calls at GET /api/llm/stats.
        if u:
            record_llm_call(task, model,
                            u.get("input_tokens", 0)
                            + u.get("cache_creation_input_tokens", 0)
                            + u.get("cache_read_input_tokens", 0),
                            u.get("cache_read_input_tokens", 0),
                            u.get("output_tokens", 0), 0, cost, time.time() - t0,
                            truncated=_truncated, cache_write=cache_write)
        record_case_call(model, task, {
            "provider": "anthropic",
            "tokens_in": u.get("input_tokens", 0)
            + u.get("cache_creation_input_tokens", 0)
            + u.get("cache_read_input_tokens", 0),
            "tokens_cached": u.get("cache_read_input_tokens", 0),
            "tokens_cache_write": cache_write,
            "tokens_out": u.get("output_tokens", 0),
            "cost_usd": round(cost, 6) if cost is not None else None,
            "cost_status": "observed" if u else "unknown", "seconds": round(time.time() - t0, 3),
            "truncated": _truncated,
            "cache_hit": bool(u.get("cache_read_input_tokens", 0)),
            "status": "malformed" if _malformed else "ok", "attempt": 1,
            "usage_status": "observed" if u else "unavailable",
            "timeout_sec": round(_timeout, 1),
        })
        ledgered = True
        if _malformed:
            log.error("Claude API [%s] returned no text block (usage recorded)", task)
            record_llm_failure(task, "malformed response: no text block", "MALFORMED_RESPONSE")
            return ""
        log.info(
            "Claude [%s] %s %.1fs in=%s out=%s cache_write=%s cache_read=%s "
            "cost=$%.4f spent=$%.2f left=%s",
            model, task, time.time() - t0,
            u.get("input_tokens", 0), u.get("output_tokens", 0),
            u.get("cache_creation_input_tokens", 0),
            u.get("cache_read_input_tokens", 0),
            cost or 0.0, spent, "unlimited" if left is None else "$%.2f" % left,
        )
        if left is not None and left <= _WARN_LEFT:
            log.warning("⚠️ Claude budget LOW — only $%.2f left of $%.2f. "
                        "Please increase CLAUDE_BUDGET_USD / add credits.",
                        max(left, 0.0), _BUDGET_USD)
        return text
    except httpx.HTTPStatusError as e:
        if SR.enabled():
            record_llm_failure(task, "STRICT_PROVIDER_HTTP_ERROR", failure_kind(e))
            record_failed_attempt(model, task, t0, 1, e, timeout=_timeout, provider="anthropic")
            return ""
        # U-13: every return-"" path must register, or a degraded run reports
        # clean and the report ships with silently blank narrative.
        log.error(f"Claude API [{task}] failed: {e} — {e.response.text[:300]}")
        record_llm_failure(task, f"{e} — {e.response.text[:200]}", failure_kind(e))
        record_failed_attempt(model, task, t0, 1, e, timeout=_timeout, provider="anthropic")
        return ""
    except Exception as e:
        _safe_error = type(e).__name__ if SR.enabled() else str(e)
        log.error("Claude API [%s] failed: %s", task, _safe_error)
        record_llm_failure(task, _safe_error, failure_kind(e))
        if not ledgered:                            # no usage was ever recorded for this attempt
            record_failed_attempt(model, task, t0, 1, e, timeout=_timeout, provider="anthropic")
        return ""
    finally:
        if not _settled:                            # no observed cost: release the reservation
            release_spend(_worst)


@SR.provider
def _openai_complete(prompt: str, task: str = "deep", max_tokens: int = 2048,
                     system: str = "", cache_context: str = "",
                     output_schema: Optional[dict] = None) -> str:
    """Call the OpenAI Chat Completions API (GPT-5.x).

    Same signature as _claude_complete so the two are interchangeable.

    cache_context= the large reusable document bundle. OpenAI caches prompt
    PREFIXES automatically (no cache_control field), so the bundle is sent as
    the FIRST system message and the short instruction second — that keeps the
    prefix byte-identical across the many calls of one report run, and the
    repeated tokens bill at 10% of input price.

    Reasoning models spend part of the completion budget on hidden reasoning
    tokens, so the request asks for max_tokens + headroom and retries once with
    a doubled budget if the answer got truncated before any text came out.

    output_schema= native strict JSON schema on Chat Completions or Responses.
    """
    import httpx
    if not _OPENAI_KEY:
        SR.fail("STRICT_PROVIDER_KEY_MISSING")
        record_llm_failure(task, "OpenAI API key missing", "AUTHENTICATION")
        return ""
    if task == "classify":
        model, effort = _OA_MID_MODEL, _OA_MID_EFFORT
    elif task in ("chunk", "fast"):
        model, effort = _OA_FAST_MODEL, _OA_FAST_EFFORT
    else:
        model, effort = _OA_DEEP_MODEL, _OA_DEEP_EFFORT
    t0 = time.time()

    _set_truncated(False)
    status = get_credit_status()
    if status["exhausted"]:
        log.error("OpenAI [%s] BLOCKED — budget exhausted: spent $%.2f of $%.2f "
                  "(raise CLAUDE_BUDGET_USD in .env or reset storage/credit_spend.json)",
                  task, status["spent_usd"], status["budget_usd"])
        record_llm_failure(task, "budget exhausted", "SPENDING_LIMIT")
        return ""

    msgs = []
    if cache_context and cache_context.strip():
        msgs.append({"role": "system", "content": cache_context.strip()})
    if system and system.strip():
        msgs.append({"role": "system", "content": system.strip()})
    msgs.append({"role": "user", "content": prompt})

    # Reasoning models spend part of the completion budget on hidden reasoning
    # BEFORE emitting a single visible token, so a flat +2048 headroom made
    # every deep call come back empty with finish_reason=length and pay for a
    # doubled retry (the "retrying with a token budget of 12096/22096" line).
    # Size the headroom from the effort actually requested instead of retrying
    # into it — one call, no duplicate spend.
    budget = max_tokens + _REASONING_HEADROOM.get(effort or "none", 2048)
    headers = {"Authorization": f"Bearer {_OPENAI_KEY}",
               "content-type": "application/json"}
    resp_api = _use_responses(model)
    url      = f"{_OA_BASE}/{'responses' if resp_api else 'chat/completions'}"
    last_err, last_kind = "", "PROVIDER_ERROR"
    ledgered, _timeout = 0, 0.0
    schema_format = ({"type": "json_schema", "name": "structured_output", "strict": True,
                      "schema": _openai_schema(output_schema)} if output_schema is not None else None)

    _attempts = 1 if SR.enabled() else _OA_RETRIES
    for attempt in range(1, _attempts + 1):
        t_att = time.time()
        if resp_api:
            body = {"model": model, "input": msgs,
                    "max_output_tokens": budget, "store": False}
            if effort:
                body["reasoning"] = {"effort": effort}
            if schema_format is not None:
                body["text"] = {"format": schema_format}
        else:
            body = {"model": model, "messages": msgs,
                    "max_completion_tokens": budget}
            if effort:
                body["reasoning_effort"] = effort
            if schema_format is not None:
                body["response_format"] = {"type": "json_schema",
                                           "json_schema": {k: v for k, v in schema_format.items() if k != "type"}}
        # every attempt (a retry included) reserves its own worst case before transport
        _worst = worst_case_cost(model, _request_bytes(json.dumps(body, ensure_ascii=False)), budget)
        if not admit_spend(_worst, _MAX_READ_TIMEOUT_SEC):
            return _refused(task, _worst, "OpenAI")
        _settled = False
        try:
            # The semaphore covers only the actual provider request. In
            # particular, exponential retry sleep below must not block other
            # independent case calls from using the provider slot.
            _timeout = read_timeout(budget, _OA_TIMEOUT)
            with llm_gate():
                resp = httpx.post(url, headers=headers,
                                  json=body, timeout=_timeout)
            if resp.status_code in (408, 409, 429, 500, 502, 503, 504):
                raise httpx.HTTPStatusError("retryable", request=resp.request,
                                            response=resp)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("provider response is not an object")
            u = data.get("usage", {}) or {}
            if resp_api:
                # Responses API: output is a list of items; the assistant text
                # lives in the "message" item(s), reasoning items carry none.
                text = "".join(
                    c["text"]
                    for o in (data.get("output") or [])
                    if isinstance(o, dict) and o.get("type") == "message"
                    for c in (o.get("content") or [])
                    if isinstance(c, dict) and c.get("type") == "output_text" and isinstance(c.get("text"), str)
                ).strip()
                truncated = (data.get("status") == "incomplete")
                tok_in  = u.get("input_tokens", 0)
                tok_out = u.get("output_tokens", 0)
                cached  = (u.get("input_tokens_details") or {}).get("cached_tokens", 0)
                written = (u.get("input_tokens_details") or {}).get("cache_write_tokens", 0)
                reasoning = (u.get("output_tokens_details") or {}).get("reasoning_tokens", 0)
            else:
                ch   = (data.get("choices") or [{}])[0]
                ch = ch if isinstance(ch, dict) else {}
                msg = ch.get("message") or {}
                content = msg.get("content") if isinstance(msg, dict) else None
                text = content.strip() if isinstance(content, str) else ""
                truncated = (ch.get("finish_reason") == "length")
                tok_in  = u.get("prompt_tokens", 0)
                tok_out = u.get("completion_tokens", 0)
                cached  = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
                written = (u.get("prompt_tokens_details") or {}).get("cache_write_tokens", 0)
                reasoning = (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
            # GPT-5.6 and later bill the prompt-cache WRITE at 1.25x input (implicit
            # caching is on by default); an older model reports none
            written = int(written or 0)

            cost = estimate_token_cost(model, tok_in, cached, tok_out, written) if u else None
            spent = settle_spend(_worst, cost) if cost is not None else _read_spend()
            if cost is None:
                release_spend(_worst)
            _settled = True
            left  = _left(spent)
            if u:
                record_llm_call(task, model, tok_in, cached, tok_out, reasoning,
                                cost, time.time() - t0, retries=attempt - 1,
                                truncated=bool(truncated), cache_write=written)
            record_case_call(model, task, {
                "provider": "openai",
                "tokens_in": tok_in, "tokens_cached": cached, "tokens_cache_write": written,
                "tokens_out": tok_out, "tokens_reasoning": reasoning,
                "cost_usd": round(cost, 6) if cost is not None else None,
                "cost_status": "observed" if u else "unknown", "seconds": round(time.time() - t0, 3),
                "retries": attempt - 1, "truncated": bool(truncated),
                "effort": effort, "budget_tokens": budget,
                "cache_hit": bool(cached),
                "status": "malformed" if not text and not truncated else "ok", "attempt": attempt,
                "usage_status": "observed" if u else "unavailable",
                "timeout_sec": round(_timeout, 1),
            })
            ledgered = attempt
            log.info(
                "OpenAI [%s] %s %.1fs in=%s cached=%s out=%s reasoning=%s "
                "cost=$%.4f spent=$%.2f left=%s",
                model, task, time.time() - t0,
                tok_in, cached, tok_out, reasoning,
                cost or 0.0, spent, "unlimited" if left is None else "$%.2f" % left,
            )
            if left is not None and left <= _WARN_LEFT:
                log.warning("⚠️ AI budget LOW — only $%.2f left of $%.2f. "
                            "Please increase CLAUDE_BUDGET_USD / add credits.",
                            max(left, 0.0), _BUDGET_USD)

            if text:
                # P0-A: the answer arrived, but finish_reason=length means the
                # model was still writing. Hand it back with the flag set so a
                # structured caller decomposes instead of storing a half object
                # as that document's complete extraction.
                _set_truncated(bool(truncated))
                if truncated:
                    log.warning("OpenAI [%s] answer TRUNCATED at %s completion "
                                "tokens — caller must treat it as incomplete",
                                task, budget)
                return text
            # Truncated by the token budget before emitting text: give it more.
            # (Reasoning models can spend the whole budget thinking — the *-pro
            # models especially.)
            if truncated and attempt < _attempts:
                budget *= 2
                log.warning("OpenAI [%s] empty (output truncated) — retrying "
                            "with a token budget of %s", task, budget)
                continue
            _set_truncated(bool(truncated))
            record_llm_failure(task, "empty or refused provider response", "EMPTY_RESPONSE")
            return ""
        except Exception as e:
            last_err = type(e).__name__ if SR.enabled() else str(e)
            last_kind = failure_kind(e)
            # H3: an attempt that produced no usage block is still an outbound
            # attempt -- ledgered with unknown cost (a parse failure after the
            # usage was recorded above is not written twice)
            if ledgered != attempt:
                record_failed_attempt(model, task, t_att, attempt, e, effort=effort,
                                      timeout=_timeout, provider="openai")
            if isinstance(e, httpx.HTTPStatusError) and e.response is not None:
                if not SR.enabled():
                    last_err += f" — {e.response.text[:300]}"
                # a used-up quota is not transient: a retry only repeats the refusal
                if e.response.status_code not in (408, 409, 429, 500, 502, 503, 504) \
                        or last_kind == "QUOTA_EXCEEDED":
                    log.error("OpenAI API [%s] failed: %s", task, last_err)
                    record_llm_failure(task, last_err, last_kind)
                    return ""
            if not _settled:
                release_spend(_worst)
                _settled = True
            if attempt < _attempts and isinstance(e, (httpx.TransportError, httpx.HTTPStatusError)):
                wait = 2 ** attempt
                log.warning("OpenAI [%s] attempt %s/%s failed (%s) — retry in %ss",
                            task, attempt, _OA_RETRIES, last_err[:160], wait)
                time.sleep(wait)
            else:
                break
        finally:
            if not _settled:                        # no observed cost: release the reservation
                release_spend(_worst)
    log.error("OpenAI API [%s] failed after %s attempts: %s",
              task, attempt, last_err[:300])
    record_llm_failure(task, last_err, last_kind)
    return ""


def _cloud_complete(prompt: str, task: str = "deep", max_tokens: int = 2048,
                    system: str = "", cache_context: str = "",
                    output_schema: Optional[dict] = None) -> str:
    """Single cloud entry point — routes to OpenAI or Anthropic.

    P1-H: this is also the ONE provider-level execution governor. Extraction,
    policy structure, narrative, OCR cleanup, the legacy prefetch calls and
    chat all reach the provider through here, so bounding it bounds the whole
    application — which per-module semaphores never could, because their
    ceilings added up.
    """
    _validate_provider()
    fn = _openai_complete if _PROVIDER == "openai" else _claude_complete
    # Provider functions acquire the governor only around the actual HTTP
    # request. Keeping the gate outside would make a 2/4/8-second retry sleep
    # consume a concurrency slot and unnecessarily increase case latency.
    return fn(prompt, task, max_tokens, system=system, cache_context=cache_context, **_schema_kw(output_schema))


def _local_response_truncated(resp) -> bool:
    """Read common Ollama/llama-index completion metadata shapes."""
    candidates = [getattr(resp, "raw", None),
                  getattr(resp, "additional_kwargs", None),
                  getattr(resp, "response_metadata", None)]
    message = getattr(resp, "message", None)
    if message is not None:
        candidates.extend([getattr(message, "additional_kwargs", None),
                           getattr(message, "response_metadata", None)])
    for meta in candidates:
        if not isinstance(meta, dict):
            continue
        reason = str(meta.get("done_reason") or meta.get("finish_reason")
                     or meta.get("stop_reason") or "").lower()
        if reason in {"length", "max_tokens", "max_token", "token_limit"}:
            return True
        if str(meta.get("status") or "").lower() == "incomplete":
            return True
    return False


class LLMRouter:
    def get_llm(self, task: str = "deep"):
        # CRITICAL 4GB VRAM FIX (local mode): always same model, never load 2 at once
        return _get_ollama_llm(_PRIMARY_MODEL, _TIMEOUT)

    def complete(self, prompt: str, task: str = "deep", max_tokens: int = 2048,
                 system: str = "", output_schema: Optional[dict] = None) -> str:
        if _MODE == "cloud":
            return _cloud_complete(prompt, task, max_tokens, system=system, **_schema_kw(output_schema))
        if output_schema is not None:
            raise StructuredOutputUnsupported("local mode has no native structured output")
        # Local mode — original Ollama logic unchanged
        _set_truncated(False)
        llm = _get_ollama_llm(_PRIMARY_MODEL, _TIMEOUT)
        t0 = time.time()
        try:
            with llm_gate():
                resp = llm.complete(prompt)
            _set_truncated(_local_response_truncated(resp))
            text = str(resp).strip()
            log.debug(f"LLM [{task}] done in {time.time()-t0:.1f}s ({len(text)} chars)")
            return text
        except Exception as e:
            log.error(f"LLM complete failed [{task}]: {e}")
            return ""

    def cached_complete(self, prompt: str, cache_context: str, task: str = "deep",
                        max_tokens: int = 2048, system: str = "", output_schema: Optional[dict] = None) -> str:
        """Like complete(), but sends `cache_context` (the uploaded documents)
        as an Anthropic-cached system block. Call this for every AI step that
        reuses the same document bundle — the repo-builder, the narrative
        generators — so the documents are billed at full price ONCE and at 10%
        thereafter. In local (Ollama) mode there is no caching, so it simply
        prepends the context to the prompt and calls the normal path.
        """
        if _MODE == "cloud":
            return _cloud_complete(prompt, task, max_tokens,
                                   system=system, cache_context=cache_context, **_schema_kw(output_schema))
        # Local mode: no caching available — inline the context.
        merged = f"{cache_context}\n\n{prompt}" if cache_context else prompt
        return self.complete(merged, task=task, max_tokens=max_tokens, system=system, **_schema_kw(output_schema))

    async def acomplete(self, prompt: str, task: str = "deep") -> str:
        return await asyncio.get_event_loop().run_in_executor(
            None, self.complete, prompt, task)

    def chat(self, messages: list, task: str = "deep") -> str:
        if _MODE == "cloud":
            parts = [f"{m['role'].upper()}: {m['content']}" for m in messages]
            return _cloud_complete("\n\n".join(parts), task)
        from llama_index.core.llms import ChatMessage
        llm = _get_ollama_llm(_PRIMARY_MODEL, _TIMEOUT)
        try:
            _set_truncated(False)
            chat_msgs = [ChatMessage(role=m["role"], content=m["content"]) for m in messages]
            resp = llm.chat(chat_msgs)
            _set_truncated(_local_response_truncated(resp))
            return str(resp.message.content).strip()
        except Exception as e:
            log.error(f"LLM chat failed: {e}")
            return ""

    def is_available(self) -> bool:
        if _MODE == "cloud":
            _validate_provider()
            return bool(_OPENAI_KEY if _PROVIDER == "openai" else _ANTHROPIC_KEY)
        try:
            import httpx
            r = httpx.get(f"{_BASE_URL}/api/tags", timeout=3)
            return r.status_code == 200
        except Exception:
            return False

    def list_models(self) -> list:
        if _MODE == "cloud":
            return ([*dict.fromkeys([_OA_FAST_MODEL, _OA_MID_MODEL, _OA_DEEP_MODEL])]
                    if _PROVIDER == "openai"
                    else [_HAIKU_MODEL, _SONNET_MODEL])
        try:
            import httpx
            r = httpx.get(f"{_BASE_URL}/api/tags", timeout=5)
            return [m["name"] for m in r.json().get("models", [])]
        except Exception:
            return []

    def get_mode(self) -> str:
        return _MODE

    def get_provider(self) -> str:
        return _PROVIDER if _MODE == "cloud" else "ollama"


_router: Optional[LLMRouter] = None

def get_router() -> LLMRouter:
    global _router
    if _router is None:
        _router = LLMRouter()
    return _router


SR.bind_accounting(
    get_case=lambda: get_case(), read_spend=lambda: _read_spend(),
    credit_status=lambda: get_credit_status(),
    record_case_call=lambda *a, **k: record_case_call(*a, **k),
    case_scope=lambda *a, **k: case_scope(*a, **k),
)
