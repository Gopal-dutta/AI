"""Opt-in, process-local single-attempt validation. Never changes normal mode.

States are keyed by the accounting case, shared by its worker threads. A fatal
state survives separate ingestion/refresh requests; only an explicit new_run
may replace it. Provider boundaries serialize the whole request AND outcome
admission, not just transport, so queued workers cannot race a fatal response.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import wraps
import math
import os
import re
import threading
import uuid


class StrictProviderAttemptFailed(RuntimeError):
    status = "STOPPED_STRICT_PROVIDER_FAILURE"

    def __init__(self, reason):
        self.reason = reason
        super().__init__(self.status + ": " + reason)


def enabled():
    return os.getenv("STRICT_PROVIDER_SINGLE_ATTEMPT", "0").lower() in ("1", "true", "yes")


@dataclass
class Run:
    case: str
    baseline: float
    cap: float | None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    spent: float = 0.0
    reason: str = ""
    outcomes: int = 0
    active: bool = False
    lock: object = field(default_factory=threading.RLock)
    ledger: list = field(default_factory=list)
    # Independent native-currency providers never enter the USD LLM budget.
    native_spend: dict = field(default_factory=dict)
    native_attempts: set = field(default_factory=set)


_runs = {}
_lock = threading.RLock()
_accounting = {}


def bind_accounting(**callbacks):
    """Application injects context/accounting; the policy core imports no router."""
    _accounting.update(callbacks)


def _account(name):
    callback = _accounting.get(name)
    if callback is None:
        raise StrictProviderAttemptFailed("STRICT_ACCOUNTING_REQUIRED")
    return callback


def _key(case):
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(case))[:80]


def state(case=None):
    case = case or _account("get_case")()
    if not case:
        raise StrictProviderAttemptFailed("STRICT_CASE_SCOPE_REQUIRED")
    case = _key(case)
    with _lock:
        if case not in _runs:
            raw = os.getenv("STRICT_RUN_MAX_COST_USD", "").strip()
            try:
                cap = float(raw) if raw else None
                if cap is not None and (not math.isfinite(cap) or cap <= 0):
                    raise ValueError()
            except ValueError:
                raise StrictProviderAttemptFailed("STRICT_INVALID_RUN_CAP") from None
            _runs[case] = Run(case, _account("read_spend")(), cap)
        return _runs[case]


def checkpoint(case=None):
    if enabled():
        run = state(case)
        with run.lock:
            if run.reason:
                raise StrictProviderAttemptFailed(run.reason)


def fail(reason):
    if enabled():
        run = state()
        with run.lock:
            run.reason = run.reason or reason
        raise StrictProviderAttemptFailed(run.reason)


def observe(row):
    """Latch without raising: existing accounting must finish before unwinding."""
    if not enabled():
        return
    run = state()
    with run.lock:
        run.outcomes += 1
        cost = row.get("cost_usd")
        known = (row.get("usage_status") == "observed"
                 and row.get("cost_status") != "unknown"
                 and isinstance(cost, (int, float)) and math.isfinite(cost) and cost >= 0)
        reason = ""
        if not known:
            reason = "STRICT_PROVIDER_COST_UNKNOWN"
        else:
            run.spent += cost
        if row.get("truncated"):
            reason = reason or "STRICT_SINGLE_ATTEMPT_TRUNCATED"
        if row.get("status", "ok") != "ok":
            reason = reason or "STRICT_PROVIDER_OUTCOME_FAILED"
        if run.cap is not None and run.spent > run.cap:
            reason = reason or "STRICT_RUN_COST_CAP_EXCEEDED"
        run.reason = run.reason or reason
        run.ledger.append(dict(row, run_id=run.id, strict_reason=reason))


@contextmanager
def operation(name):
    if not enabled():
        yield
        return
    run = state()
    with run.lock:
        if run.reason:
            run.ledger.append({"operation": name, "status": "refused_before_transport",
                               "reason": run.reason, "run_id": run.id})
        checkpoint()
        if _account("credit_status")()["exhausted"]:
            run.reason = "STRICT_APPLICATION_BUDGET_EXHAUSTED"
            checkpoint()
        if run.cap is not None and run.spent >= run.cap:
            run.reason = "STRICT_RUN_COST_CAP_REACHED"
            checkpoint()
        previous = run.outcomes
        try:
            yield
        except StrictProviderAttemptFailed:
            raise
        except Exception:
            # Only stable, non-secret codes escape the controlled boundary.
            run.reason = run.reason or "STRICT_PROVIDER_TRANSPORT_OR_MALFORMED"
            _account("record_case_call")("unknown-provider", name, {
                "operation": name, "status": "fatal", "attempt": 1,
                "usage_status": "unavailable", "cost_status": "unknown", "cost_usd": None})
            checkpoint()
        if run.outcomes == previous:
            run.reason = run.reason or "STRICT_PROVIDER_COST_UNKNOWN"
            _account("record_case_call")("unknown-provider", name, {
                "operation": name, "status": "unknown", "attempt": 1,
                "usage_status": "unavailable", "cost_status": "unknown", "cost_usd": None})
        checkpoint()


def provider(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with operation(fn.__name__):
            return fn(*args, **kwargs)
    return wrapped


def boundary(fn):
    """Prevent recovery layers from returning a silent empty success."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        checkpoint()
        result = fn(*args, **kwargs)
        checkpoint()
        return result
    return wrapped


@contextmanager
def new_run(case):
    """Explicit lifecycle; refuse replacement while another operation owns it."""
    case_scope = _account("case_scope")
    case = _key(case)
    if not enabled():
        with case_scope(case, "controlled_run"):
            yield None
        return
    with _lock:
        old = _runs.get(case)
        if old is not None and old.active:
            raise StrictProviderAttemptFailed("STRICT_RUN_STILL_ACTIVE")
        if old is not None and not old.lock.acquire(blocking=False):
            raise StrictProviderAttemptFailed("STRICT_RUN_STILL_ACTIVE")
        try:
            _runs.pop(case, None)
        finally:
            if old is not None:
                old.lock.release()
        run = state(case)
        run.active = True
    try:
        with case_scope(case, "controlled_run"):
            yield run
    finally:
        with _lock:
            run.active = False
