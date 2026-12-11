"""frontend/components/status.py — status vocabulary for the whole UI.

One place decides what a state is called and what colour it gets, so the case
header, the document list, the sidebar and the report workspace can never
describe the same case differently.

The user-facing words are deliberately plain — Uploading / Processing /
Indexed / Ready / Needs attention. OCR, embeddings, chunks, vectors and Qdrant
are implementation, not information, and stay out of the interface.
"""
from __future__ import annotations

import html
import time

import streamlit as st

from services.api import get_credits, get_health
from services import workspace as ws


def esc(v) -> str:
    return html.escape(str(v if v is not None else ""))


# ── Pills ────────────────────────────────────────────────────────────────────
def pill(text: str, tone: str = "idle", dot: bool = False) -> str:
    """A status pill as HTML. tone: idle | ok | warn | err | info."""
    cls = {"ok": "pill-ok", "warn": "pill-warn", "err": "pill-err",
           "info": "pill-info"}.get(tone, "")
    inner = ('<span class="dot"></span>' if dot else "") + esc(text)
    return f'<span class="pill {cls}">{inner}</span>'


def banner(text: str, tone: str = "warn") -> None:
    cls = {"err": "banner-err", "ok": "banner-ok"}.get(tone, "banner-warn")
    st.markdown(f'<div class="banner {cls}">{esc(text)}</div>', unsafe_allow_html=True)


# ── Case state ───────────────────────────────────────────────────────────────
def case_state() -> tuple:
    """(label, tone) for the case as a whole — the answer to 'what is happening
    right now', in the user's words."""
    if st.session_state.indexing:
        return "Processing documents", "warn"
    if not st.session_state.files:
        return "No documents yet", "idle"
    status = st.session_state.rb_prefetch_status
    if status == "running":
        return "Preparing report data", "warn"
    return "Ready", "ok"


# Ingestion phases the backend actually emits, in order, with the words a
# surveyor would use. Nothing here is invented: the phase, the counts and the
# current filename all come from GET /upload/status/{sid}.
_PHASES = [("reading",   "Reading the documents"),
           ("chunking",  "Organising the documents"),
           ("embedding", "Preparing analysis"),
           ("finishing", "Finishing")]
_PHASE_LABEL = dict(_PHASES)
_STEP_OF = {name: i + 1 for i, (name, _l) in enumerate(_PHASES)}
_TOTAL_STEPS = len(_PHASES)

# The panel ticks once a second so the elapsed time reads like a clock, but the
# backend is asked no more often than this. The tick itself is local arithmetic
# on a timestamp the backend already sent — it starts no work of any kind.
_POLL_EVERY = 2.5
_LEDGER_EVERY = 6.0


def progress_line() -> str:
    """One human sentence for the current ingestion phase."""
    p = st.session_state.get("index_progress") or {}
    phase = p.get("phase", "starting")
    done, total = int(p.get("done", 0) or 0), int(p.get("total", 0) or 0)
    if phase == "reading" and total:
        return f"Reading the documents — {done} of {total}"
    if phase == "failed":
        return "Indexing failed"
    return _PHASE_LABEL.get(phase, "Starting")


def clock(seconds: float) -> str:
    """HH:MM:SS. Computed in the browser session from a timestamp the backend
    already reported — it costs nothing and asks nothing."""
    s = max(0, int(seconds))
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def _metric(k: str, v: str) -> str:
    return f'<div class="m"><div class="k">{esc(k)}</div><div class="v">{esc(v)}</div></div>'


def _elapsed_seconds(p: dict) -> float:
    started = p.get("started_at") or st.session_state.get("_index_started_at")
    if not started:
        started = time.time()
        st.session_state["_index_started_at"] = started
    return time.time() - float(started)


def processing_panel() -> None:
    """The live indexing panel: status, step, progress, elapsed and — when the
    backend's own per-case ledger has them — the LLM calls made for this case.

    Every figure is read from an existing endpoint. There is no estimated
    finish time, because nothing in the contract supports one: the document
    count is known only during the reading phase, so extrapolating it across
    the later phases would be a made-up countdown.
    """
    p = st.session_state.get("index_progress") or {}
    phase = str(p.get("phase") or "starting")
    done, total = int(p.get("done", 0) or 0), int(p.get("total", 0) or 0)
    failed = phase == "failed"

    st.markdown(
        f'<div class="proc"><div class="t">'
        f'{"Indexing failed" if failed else "Indexing documents"}</div>'
        f'<div class="l">{esc(progress_line())}</div></div>',
        unsafe_allow_html=True)

    if failed:
        banner("Indexing did not finish. The message in the conversation says "
               "what went wrong; re-add the documents to try again.", "err")
        return

    # A real fraction only where a real count exists.
    if phase == "reading" and total:
        st.progress(min(1.0, done / total),
                    text=f"{done} of {total} document(s) read")
    else:
        step = _STEP_OF.get(phase, 0)
        st.progress(min(0.97, max(0.04, step / (_TOTAL_STEPS + 0.4))),
                    text=f"Step {step or 1} of {_TOTAL_STEPS}")

    cells = [_metric("Elapsed", clock(_elapsed_seconds(p)))]
    if phase == "reading" and total:
        cells.append(_metric("Documents", f"{done} / {total}"))
    cells.append(_metric("Step", f"{_STEP_OF.get(phase, 1)} of {_TOTAL_STEPS}"))
    calls = _llm_calls_throttled()
    if calls is not None:
        cells.append(_metric("LLM API calls", str(calls)))
    st.markdown(f'<div class="proc-grid">{"".join(cells)}</div>',
                unsafe_allow_html=True)

    cur = str(p.get("current") or "")[:60]
    st.caption((f"Current document: {cur} · " if cur else "")
               + "you can keep working while this runs")


def _llm_calls_throttled():
    """Per-case LLM call count from GET /llm/ledger/{sid}, at most every few
    seconds. A file read on the backend — it starts no model call."""
    now = time.monotonic()
    hit = st.session_state.get("_llm_calls_cache")
    if hit and now - hit[0] < _LEDGER_EVERY:
        return hit[1]
    calls = ws.llm_calls()
    st.session_state["_llm_calls_cache"] = (now, calls)
    return calls


@st.fragment(run_every="1s")
def indexing_progress() -> None:
    """Live ingestion status, shown on every case page while it runs.

    A fragment, not `time.sleep(); st.rerun()`: only this block ticks, the rest
    of the page stays interactive, and the whole app reruns exactly once — when
    indexing finishes. The one-second tick is a local clock; the backend is
    polled on its own slower schedule, and nothing here can start OCR,
    extraction, a report or a model call.
    """
    if not st.session_state.indexing:
        return
    now = time.monotonic()
    if now - float(st.session_state.get("_index_poll_at", 0.0)) >= _POLL_EVERY:
        st.session_state["_index_poll_at"] = now
        if not ws.poll_indexing():
            p = st.session_state.get("index_progress") or {}
            st.session_state["index_summary"] = {
                "elapsed": clock(_elapsed_seconds(p)),
                "calls": _llm_calls_throttled(),
                "failed": str(p.get("phase") or "") == "failed",
            }
            st.session_state.pop("_index_started_at", None)
            st.rerun(scope="app")
            return
    processing_panel()


def completion_summary() -> None:
    """Shown once after indexing ends, then cleared: what happened and how long
    it took. Only values that actually exist are printed."""
    summary = st.session_state.get("index_summary")
    if not summary:
        return
    n = len(st.session_state.files or [])
    if summary.get("failed"):
        banner("Indexing failed — the documents were not added.", "err")
    else:
        bits = [f"{n} document(s) indexed", f"elapsed {summary.get('elapsed', '')}"]
        if summary.get("calls") is not None:
            bits.append(f"{summary['calls']} LLM API call(s) for this case")
        banner(" · ".join(b for b in bits if b), "ok")
    if st.button("Dismiss", key="idx_done_dismiss", type="tertiary"):
        st.session_state.pop("index_summary", None)
        st.rerun()


# ── Installation health ──────────────────────────────────────────────────────
# What a failed AI call MEANS (the backend's router.FAILURE_KINDS) and what fixes it. A call
# this application's own spending limit refused never reached the AI provider.
AI_FAILURE_TEXT = {
    "SPENDING_LIMIT": ("refused before sending by this application's spending limit",
                       "raise CLAUDE_BUDGET_USD in .env and restart the backend (or reset "
                       "storage/credit_spend.json once the provider balance is confirmed)"),
    "AUTHENTICATION": ("rejected by the AI provider: the API key is missing or invalid",
                       "correct the API key in .env and restart the backend"),
    "QUOTA_EXCEEDED": ("refused by the AI provider: the account's quota or credit is used up",
                       "add credit / raise the usage limit in the provider's billing console"),
    "RATE_LIMITED": ("rate-limited by the AI provider", "wait a few minutes"),
    "TIMEOUT": ("not answered by the AI provider in time", "try again later"),
    "NETWORK": ("not delivered: the AI provider could not be reached", "check the network connection"),
    "CONTEXT_TOO_LONG": ("refused by the AI provider: the request is too long", "report this case to support"),
    "PROVIDER_ERROR": ("refused by the AI provider with an error", "see the backend log"),
    "EMPTY_RESPONSE": ("answered by the AI provider with no text", "try again"),
    "MALFORMED_RESPONSE": ("answered by the AI provider with an unreadable reply", "try again"),
}


def ai_failure_lines(kinds) -> list:
    """'<what happened>: <what fixes it>' for each failure kind (a reason such as
    'SPENDING_LIMIT:NOT_SENT' counts as its kind), most decisive first."""
    seen = []
    for k in kinds or ():
        k = str(k or "").split(":")[0]
        if k and k not in seen:
            seen.append(k)
    order = list(AI_FAILURE_TEXT)
    seen.sort(key=lambda k: order.index(k) if k in order else len(order))
    return ["%s — %s" % AI_FAILURE_TEXT[k] if k in AI_FAILURE_TEXT else k for k in seen]


def degraded_banner() -> None:
    """Only shown when the backend reports failed AI calls — otherwise silent."""
    health = get_health()
    if not health.get("degraded"):
        return
    kinds = health.get("llm_failure_kinds") or {}
    by_kind = ", ".join("%s %s" % (n, k.replace("_", " ").lower()) for k, n in kinds.items())
    st.markdown(
        f'<div class="banner banner-err">AI calls have failed this session '
        f'({esc(health.get("llm_failures", 0))}{": " + esc(by_kind) if by_kind else ""}). '
        f'Extraction or narrative sections may be incomplete.</div>',
        unsafe_allow_html=True)
    lines = ai_failure_lines(kinds)
    if lines:
        st.caption(" · ".join(lines))
    elif health.get("last_llm_error"):
        st.caption(str(health["last_llm_error"])[:180])


def system_panel() -> None:
    """Credits + service health, one collapsed panel at the bottom of the
    sidebar. Both reads are cached (30s / 300s) — they describe the
    installation, not the case."""
    cr = get_credits()
    health = get_health()
    label = "System"
    capped = bool(cr) and "error" not in cr and cr.get("budget_cap_enabled", True)         and cr.get("budget_usd") is not None
    if cr and "error" not in cr:
        label = (f"System · ${cr.get('left_usd') or 0:.2f} left" if capped
                 else "System · no internal spending cap")
    with st.expander(label, expanded=False):
        if "error" in cr:
            st.caption("Credit status unavailable.")
        else:
            c1, c2 = st.columns(2)
            if capped:
                c1.metric("Internal cap", f"${cr.get('budget_usd') or 0:.2f}")
                c2.metric("Under cap", f"${cr.get('left_usd') or 0:.2f}")
            else:
                c1.metric("Internal cap", "Disabled")
                c2.metric("Estimated usage", f"${cr.get('spent_usd') or 0:.2f}")
            st.caption("Estimated from provider-reported tokens at configured rates -- "
                       "not the AI provider's account balance, which is not read here.")
            if cr.get("exhausted"):
                banner("Internal spending cap reached — AI calls are blocked before sending.", "err")
            elif cr.get("low"):
                banner("Under $1 left before the internal spending cap.", "warn")

        mode = health.get("mode", "local")
        if mode == "cloud":
            missing = [k for k in ("claude_key", "openai_key", "gcp_key")
                       if health.get(k, "MISSING") == "MISSING"]
            tone, txt = ("ok", "Cloud services ready") if not missing else \
                        ("warn", "Missing keys: " + ", ".join(missing))
            st.markdown(pill(txt, tone, dot=True), unsafe_allow_html=True)
            st.caption(" · ".join(str(x) for x in (
                health.get("provider", ""), health.get("llm_qna", ""),
                health.get("embedding", ""), health.get("ocr_scanned", "")) if x))
        else:
            ok = health.get("ollama", False)
            st.markdown(pill("Local model ready" if ok else "Local model offline",
                             "ok" if ok else "warn", dot=True),
                        unsafe_allow_html=True)
        if health.get("degraded"):
            st.caption(f"{health.get('llm_failures', 0)} failed AI call(s) this session.")
