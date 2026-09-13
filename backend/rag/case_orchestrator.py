"""
case_orchestrator.py — AKG ClaimBrain — CASE AI ORCHESTRATOR (planning layer)
============================================================================
Deterministic. No LLM call, no network, no I/O. Nothing here writes a report
value; it decides HOW the expensive stages should run and reports what that is
expected to cost, before a token is spent.

It answers, for one case:
    what documents exist, how big they are, how they split into lossless
    windows, which engineering risk profile applies, how many model calls the
    plan implies, roughly how many tokens and dollars that is, and — the one
    decision it actually makes — whether extraction should run in
    SINGLE-PASS ("bundle") or WINDOWED ("digest") mode.

Why the mode decision lives here
    The V-pass (item 36) moved per-document extraction onto a compact
    cross-reference digest plus the window's own text. That is a large win on a
    typical or heavy case and a measured ~8% LOSS on a very small one, because
    with only a handful of calls the new shared prefix never amortises while
    the document text now travels in the request instead of being read out of
    an already-cached bundle. Rather than guess a threshold, both costs are
    computed from the real character counts of THIS case and the cheaper one is
    chosen — with one hard safety rule that overrides cost every time:

        BUNDLE MODE IS ONLY LEGAL WHEN EVERY DOCUMENT FITS IN ONE WINDOW.

    A document that needs windowing must be windowed, because the bundle
    head-caps per document and that is exactly the silent truncation U-3 fixed.
    Cost never overrules coverage.

Both modes produce the SAME normalized output schema; they differ only in what
the cached prefix is and whether the request repeats the text.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

Page = Tuple[str, int, str]

# ─────────────────────────────────────────────────────────────────────────────
# Token estimation — ESTIMATED, never observed.
#
# No tokenizer is installed and inventing one would be a fabricated
# measurement. ~4 characters per token is the usual ratio for English business
# prose with tables; it is used ONLY for planning and for the static cost
# model. Anything reported from it is labelled "estimated". Actual usage comes
# from the provider and is accumulated by llm.router.record_llm_call.
# ─────────────────────────────────────────────────────────────────────────────
CHARS_PER_TOKEN = float(os.getenv("TOKEN_CHARS_PER_TOKEN", "4"))

# The discount a repeated prompt prefix bills at (OpenAI cached input, and
# Anthropic cache reads, are both ~10% of input price).
CACHED_PREFIX_RATE = 0.10


def estimate_tokens(text: str) -> int:
    """ESTIMATED prompt tokens for a string. Planning only."""
    return int(len(text or "") / CHARS_PER_TOKEN)


# ─────────────────────────────────────────────────────────────────────────────
# Workload classes
# ─────────────────────────────────────────────────────────────────────────────
SMALL, MEDIUM, LARGE, VERY_LARGE = "SMALL", "MEDIUM", "LARGE", "VERY_LARGE"

_CLASS_CHARS = [
    (SMALL,      120_000),
    (MEDIUM,     500_000),
    (LARGE,    2_000_000),
]


def classify_workload(total_chars: int, windows: int) -> str:
    if windows > 24 or total_chars > _CLASS_CHARS[-1][1]:
        return VERY_LARGE
    for name, ceiling in _CLASS_CHARS:
        if total_chars <= ceiling:
            return name
    return LARGE


# ─────────────────────────────────────────────────────────────────────────────
# Context budget — how big one request may be.
#
# A model's usable context is finite. The window size is derived from it rather
# than being a flat constant, so a case never builds a request that cannot be
# answered. REPO_BUNDLE_DOC_MAX_CHARS remains the ceiling and the default; the
# budget can only make a window SMALLER, never larger, so no existing behaviour
# is loosened.
# ─────────────────────────────────────────────────────────────────────────────
def context_budget_chars() -> int:
    """Characters a single request may safely carry, prefix included."""
    try:
        toks = int(os.getenv("LLM_CONTEXT_TOKENS", "200000"))
    except ValueError:
        toks = 200_000
    # Leave room for the answer plus hidden reasoning.
    reserve = int(os.getenv("LLM_CONTEXT_RESERVE_TOKENS", "24000"))
    return max(20_000, int((toks - reserve) * CHARS_PER_TOKEN))


def window_chars(prefix_chars: int = 0) -> int:
    """Window size for per-document extraction.

    `REPO_BUNDLE_DOC_MAX_CHARS` is the configured ceiling. If the shared prefix
    is so large that ceiling + prefix would not fit the context budget, the
    window shrinks — more windows, nothing lost.
    """
    ceiling = int(os.getenv("REPO_BUNDLE_DOC_MAX_CHARS", "60000"))
    room = context_budget_chars() - int(prefix_chars or 0) - 8_000  # prompt scaffold
    if room <= 0:
        return max(8_000, ceiling // 4)
    return max(8_000, min(ceiling, room))


# ─────────────────────────────────────────────────────────────────────────────
# The plan
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class DocPlan:
    filename: str
    doc_type: str
    pages: int
    chars: int
    windows: int
    is_policy: bool

    @property
    def calls(self) -> int:
        """Model calls this document implies: one per window for the flat
        extraction, plus one per window again for the structured policy pass."""
        return self.windows * (2 if self.is_policy else 1)


@dataclass
class CasePlan:
    session_id: str = ""
    documents: List[DocPlan] = field(default_factory=list)
    total_chars: int = 0
    total_windows: int = 0
    workload: str = SMALL
    win_chars: int = 60_000
    # "bundle" = single-pass, full document bundle as the cached prefix.
    # "digest" = windowed, compact cross-reference digest as the cached prefix.
    extraction_context: str = "digest"
    context_reason: str = ""
    profile: str = "GENERAL_ENGINEERING"
    related_profiles: List[str] = field(default_factory=list)
    # ESTIMATES — never presented as observed usage.
    est_extraction_calls: int = 0
    est_narrative_calls: int = 0
    est_prefix_chars: int = 0
    est_billed_chars: int = 0
    est_input_tokens: int = 0
    est_output_tokens: int = 0
    est_cost_usd: float = 0.0
    notes: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["documents"] = [asdict(x) for x in self.documents]
        d["_measurement"] = ("ESTIMATED from character counts — not observed "
                             "API usage. Read GET /api/llm/stats for measured "
                             "figures after a real run.")
        return d


def _billed_chars(prefix: int, per_call_body: List[int], calls: int) -> int:
    """Prefix billed once at full price and at CACHED_PREFIX_RATE thereafter,
    plus every request body at full price."""
    if calls <= 0:
        return 0
    return int(prefix + prefix * CACHED_PREFIX_RATE * (calls - 1)
               + sum(per_call_body))


def build_plan(pages: List[Page],
               doc_types: Optional[Dict[str, str]] = None,
               session_id: str = "",
               sub_type: str = "",
               policy_type: str = "",
               narrative_calls: int = 11,
               xref: Optional[str] = None,
               bundle: Optional[str] = None) -> CasePlan:
    """Plan the expensive stages for one case. Pure function of the inputs.

    `xref` / `bundle`: the two candidate prefixes, when the caller has already
    built them. build_repo builds both immediately before calling this and the
    bundle is up to 600,000 characters, so rebuilding them here was a second
    full pass over every document — pure CPU and memory, no token cost, on
    every prefetch. Omit them and they are built as before.
    """
    from backend.rag import doc_repo as _dr

    plan = CasePlan(session_id=session_id)
    groups = _dr._group_pages_by_file(pages or [])
    if not groups:
        return plan

    doc_types = dict(doc_types or {})
    for fn, fpages in groups.items():
        if fn not in doc_types:
            doc_types[fn] = _dr.classify_document(
                " ".join(t for _, _, t in fpages), fn)

    # Window size first — every later number depends on it. The digest is the
    # smaller of the two possible prefixes, so size windows against it.
    if xref is None:
        xref = _dr._build_xref_digest(groups, doc_types=doc_types)
    menu = _dr._field_menu_block()
    digest_prefix = len(xref) + len(menu) + 2
    win = window_chars(digest_prefix)
    plan.win_chars = win

    if bundle is None:
        bundle = _dr._build_cache_bundle(groups, doc_types=doc_types)
    bundle_prefix = len(bundle) + len(menu) + 2

    bodies_digest: List[int] = []
    for fn, fpages in groups.items():
        chars = sum(len(t or "") for _, _, t in fpages)
        wins = _dr._doc_windows(fpages, win)
        dt = doc_types.get(fn, "GENERAL")
        is_pol = dt in ("POLICY", "ENDORSEMENT")
        dp = DocPlan(filename=fn, doc_type=dt, pages=len(fpages), chars=chars,
                     windows=len(wins), is_policy=is_pol)
        plan.documents.append(dp)
        plan.total_chars += chars
        plan.total_windows += dp.windows
        for w in wins:
            bodies_digest.append(len(w[2]) + 900)          # + prompt scaffold
            if is_pol:
                bodies_digest.append(len(w[2]) + 4200)     # + structure rules

    plan.est_extraction_calls = sum(d.calls for d in plan.documents)
    plan.est_narrative_calls = max(0, int(narrative_calls))
    plan.workload = classify_workload(plan.total_chars, plan.total_windows)

    # ── The one decision: single-pass or windowed ───────────────────────────
    single_pass_legal = all(d.windows == 1 for d in plan.documents)
    cost_digest = _billed_chars(digest_prefix, bodies_digest,
                                plan.est_extraction_calls)
    # Bundle mode: the document text lives in the cached prefix, so the request
    # body is just the question.
    bodies_bundle = [900] * plan.est_extraction_calls
    cost_bundle = _billed_chars(bundle_prefix, bodies_bundle,
                                plan.est_extraction_calls)

    if not single_pass_legal:
        plan.extraction_context = "digest"
        plan.context_reason = (
            "windowed: %d of %d document(s) are longer than one window, and a "
            "document that needs windowing must be windowed — the shared bundle "
            "head-caps per document, which is exactly the silent truncation "
            "windowing exists to prevent."
            % (sum(1 for d in plan.documents if d.windows > 1), len(plan.documents)))
    elif cost_bundle < cost_digest:
        plan.extraction_context = "bundle"
        plan.context_reason = (
            "single-pass: every document fits one window and the full bundle as "
            "a cached prefix estimates cheaper (%s vs %s billed chars)."
            % (f"{cost_bundle:,}", f"{cost_digest:,}"))
    else:
        plan.extraction_context = "digest"
        plan.context_reason = (
            "windowed: the compact digest estimates cheaper (%s vs %s billed "
            "chars)." % (f"{cost_digest:,}", f"{cost_bundle:,}"))

    if plan.extraction_context == "bundle":
        plan.est_prefix_chars = bundle_prefix
        plan.est_billed_chars = cost_bundle
    else:
        plan.est_prefix_chars = digest_prefix
        plan.est_billed_chars = cost_digest

    # The narrative stage always keeps the full bundle: it genuinely writes
    # from every document at once.
    plan.est_billed_chars += _billed_chars(
        len(bundle), [1800] * plan.est_narrative_calls, plan.est_narrative_calls)

    plan.est_input_tokens = estimate_tokens("x" * plan.est_billed_chars)
    plan.est_output_tokens = (plan.est_extraction_calls * 1200
                              + plan.est_narrative_calls * 900)

    try:
        from backend.llm.router import _model_pricing, _OA_DEEP_MODEL
        p_in, p_out = _model_pricing(_OA_DEEP_MODEL)
        plan.est_cost_usd = round(
            (plan.est_input_tokens * p_in + plan.est_output_tokens * p_out)
            / 1_000_000, 4)
    except Exception:
        plan.est_cost_usd = 0.0

    # Engineering risk profile — vocabulary and flags only, never a schema.
    try:
        from backend.rag import engineering_domain as ed
        head = "\n".join(
            (t or "")[:4000] for _, _, t in list(pages)[:12])
        plan.profile = ed.detect_profile(head, policy_type=policy_type,
                                         sub_type=sub_type)
        plan.related_profiles = ed.related_profiles(
            head, policy_type=policy_type, sub_type=sub_type)
    except Exception as e:                                  # pragma: no cover
        log.debug("profile detection skipped: %s", e)

    over = [d for d in plan.documents
            if d.chars and d.windows == 1 and d.chars > win]
    if over:
        plan.notes.append("%d document(s) reported one window but exceed the "
                          "window size — check _doc_windows" % len(over))
    if plan.workload == VERY_LARGE:
        plan.notes.append("very large case: %d windows across %d documents"
                          % (plan.total_windows, len(plan.documents)))
    return plan


# ─────────────────────────────────────────────────────────────────────────────
# Self-check — `venv\Scripts\python.exe backend\rag\case_orchestrator.py`
# ─────────────────────────────────────────────────────────────────────────────
def _selfcheck() -> None:
    assert estimate_tokens("a" * 400) == 100
    assert classify_workload(50_000, 3) == SMALL
    assert classify_workload(900_000, 12) == LARGE
    assert classify_workload(300_000, 40) == VERY_LARGE
    assert window_chars(0) == int(os.getenv("REPO_BUNDLE_DOC_MAX_CHARS", "60000"))
    # A huge prefix shrinks the window instead of overflowing the context.
    assert window_chars(context_budget_chars()) < 60_000

    small = [("intimation.pdf", 1, "Claim intimation. Policy No ABC/1. " * 200),
             ("jir.pdf", 1, "Joint Inspection Report. Date of survey 01-01-2026. " * 300),
             ("policy.pdf", 1, "Policy Schedule. Sum Insured 5,00,00,000. " * 400)]
    p = build_plan(small, sub_type="Solar")
    assert p.total_windows == 3, p.total_windows
    assert p.workload == SMALL
    assert p.extraction_context in ("bundle", "digest")
    assert p.est_extraction_calls == 4, p.est_extraction_calls   # policy pays twice

    big = [("policy.pdf", i, "Section I Material Damage clause text. " * 900)
           for i in range(1, 60)]
    pb = build_plan(big, doc_types={"policy.pdf": "POLICY"}, sub_type="Erection")
    assert pb.total_windows > 1
    # Coverage beats cost: a windowed document may never take the bundle path.
    assert pb.extraction_context == "digest", pb.context_reason
    assert "must be windowed" in pb.context_reason

    d = p.as_dict()
    assert "ESTIMATED" in d["_measurement"]
    print("case_orchestrator self-check OK — small=%s/%s  large=%s/%s"
          % (p.workload, p.extraction_context, pb.workload, pb.extraction_context))


if __name__ == "__main__":       # pragma: no cover
    _selfcheck()
