"""frontend/views/report/cost.py — the case's AI processing cost, READ ONLY.

What the backend's per-case ledger records (GET /llm/ledger/{sid}): every provider
call made for THIS case, its stage, model, tokens and cost in USD. Reading it calls
no model. A call whose cost the provider never reported is counted apart and never
shown as $0; charges the ledger does not carry (OCR on this path) are named as such.
"""
from __future__ import annotations

import time

import streamlit as st

from services import workspace as ws

# calls closer together than this belong to one run (a prefetch / narrative / report)
RUN_GAP_SEC = 30 * 60


def latest_run(rows: list) -> list:
    """The rows of the most recent run: the last row and every earlier one reached
    without a gap longer than RUN_GAP_SEC. A time grouping, not a recorded run id."""
    rows = sorted((r for r in rows or [] if isinstance(r, dict) and r.get("ts")), key=lambda r: r["ts"])
    out = []
    for r in reversed(rows):
        if out and out[-1]["ts"] - r["ts"] > RUN_GAP_SEC:
            break
        out.append(r)
    return list(reversed(out))


# the stage each recorded operation belongs to (an unlisted operation is 'Other')
STAGE_GROUPS = (("Document extraction", ("extract", "prefetch", "ingest")),
                ("OCR text clean-up / chunking", ("fast",)),
                ("Policy analysis", ("policy_read", "policy_structure", "policy_mapping", "rejudge")),
                ("Narrative generation / regeneration", ("narrative", "report_narrative")),
                ("AI correction attempt", ("narrative_revision",)),
                ("Chat", ("chat",)))


def stage_of(operation: str) -> str:
    return next((g for g, ops in STAGE_GROUPS if str(operation or "") in ops), "Other")


def provider_of(model: str) -> str:
    m = str(model or "").lower()
    return ("Anthropic" if m.startswith("claude") else "OpenAI" if m.startswith(("gpt", "o1", "o3", "o4", "text-embedding"))
            else "Local" if m else "")


def by_stage(by_operation: dict) -> list:
    """[{stage, calls, tokens_in, tokens_cached, tokens_out, usd, unknown}] over the
    ledger's per-operation totals, in STAGE_GROUPS order."""
    out: dict = {}
    for op, v in (by_operation or {}).items():
        b = out.setdefault(stage_of(op), {"stage": stage_of(op), "calls": 0, "tokens_in": 0, "tokens_cached": 0,
                                         "tokens_out": 0, "usd": 0.0, "unknown": 0})
        for k, src in (("calls", "calls"), ("tokens_in", "tokens_in"), ("tokens_cached", "tokens_cached"),
                       ("tokens_out", "tokens_out"), ("unknown", "unknown_cost_attempts")):
            b[k] += int((v or {}).get(src) or 0)
        b["usd"] += float((v or {}).get("cost_usd") or 0.0)
    order = [g for g, _ in STAGE_GROUPS] + ["Other"]
    return sorted(out.values(), key=lambda b: order.index(b["stage"]))


def summarise(rows: list) -> dict:
    """{calls, usd, unknown, by_stage: {stage: [calls, usd]}, models} -- an attempt with
    an unknown cost is counted apart, never as $0."""
    out = {"calls": 0, "usd": 0.0, "unknown": 0, "by_stage": {}, "models": set()}
    for r in rows or []:
        if r.get("cost_status") == "unknown":
            out["unknown"] += 1
            continue
        out["calls"] += 1
        out["usd"] += float(r.get("cost_usd") or 0.0)
        b = out["by_stage"].setdefault(str(r.get("operation") or "?"), [0, 0.0])
        b[0] += 1
        b[1] += float(r.get("cost_usd") or 0.0)
        if r.get("model"):
            out["models"].add(str(r["model"]))
    return out


def render() -> None:
    with st.expander("AI processing cost (this case)", expanded=False):
        # on demand: every tab body runs on every Builder rerun, and this read is not
        # one the report needs -- the ledger is fetched only while shown
        if not st.toggle("Show the recorded AI cost", value=False, key="rb_cost_show"):
            st.caption("Reads this case's cost ledger when shown. Neither reading nor hiding it makes an AI call.")
            return
        data = ws.cost_ledger()
        if not data:
            st.caption("No AI cost has been recorded for this case (or the installation keeps no ledger).")
            return
        rows = data.get("rows") or []
        total = data.get("total") or {}
        last = summarise(latest_run(rows))
        c1, c2, c3 = st.columns(3)
        c1.metric("Total recorded (USD)", "$%.4f" % float(total.get("cost_usd") or 0.0),
                  help="Every provider call the ledger holds for this case")
        c2.metric("Provider calls", int(total.get("calls") or 0))
        c3.metric("Latest run (USD)", "$%.4f" % last["usd"],
                  help="Calls of the most recent activity (no gap over 30 minutes)")
        if rows:
            st.caption("Latest run: %d call(s), %s – %s" % (
                last["calls"] + last["unknown"],
                time.strftime("%d-%m-%Y %H:%M", time.localtime(min(r["ts"] for r in latest_run(rows)))),
                time.strftime("%H:%M", time.localtime(max(r["ts"] for r in latest_run(rows))))))
        st.caption("Tokens recorded: %s input (%s cached), %s output." % tuple(
            "{:,}".format(int(total.get(k) or 0)) for k in ("tokens_in", "tokens_cached", "tokens_out")))
        unknown = int(total.get("unknown_cost_attempts") or 0)
        if unknown:
            st.warning("%d provider attempt(s) have an UNKNOWN cost (the provider reported no usage) — "
                       "they are not included in the totals above and are not $0." % unknown)
        stages = by_stage(data.get("by_operation") or {})
        if stages:
            st.markdown("**By stage (all recorded calls)**")
            st.table([{"Stage": b["stage"], "Calls": b["calls"], "Input tokens": b["tokens_in"],
                       "Cached input": b["tokens_cached"], "Output tokens": b["tokens_out"],
                       "USD": "%.4f" % b["usd"], "Unknown cost": b["unknown"]} for b in stages])
        models = sorted({str(r.get("model")) for r in rows if r.get("model")})
        if models:
            st.caption("Provider / model: " + ", ".join("%s %s" % (provider_of(m), m) for m in models)
                       + ((" — latest run: " + ", ".join(sorted(last["models"]))) if last["models"] else ""))
        ocr = data.get("ocr")
        if isinstance(ocr, dict) and ocr.get("jobs"):
            st.caption("OCR document processing (%s, recorded): %d job(s), %d page(s), INR %s%s." % (
                ocr.get("provider"), int(ocr["jobs"]), int(ocr.get("pages") or 0), ocr.get("cost_inr_known"),
                (" — %d job(s) with an UNKNOWN cost, not included" % ocr["unknown_cost_jobs"])
                if ocr.get("unknown_cost_jobs") else ""))
        else:
            st.caption("OCR document processing: no charge is recorded for this case — unknown, not zero.")
        st.caption("USD is the ESTIMATED usage cost the ledger computed from the provider's reported tokens at %s "
                   "— not an invoice; confirm billing with the provider. Reading this panel makes no AI call."
                   % ("estimated rates" if data.get("cost_basis") == "estimated_rate" else "published rates"))


if __name__ == "__main__":                                   # self-check, offline
    rs = [{"ts": 0, "cost_usd": 0.1, "operation": "extract", "model": "m"},
          {"ts": 4000, "cost_usd": 0.2, "operation": "narrative", "model": "m"},
          {"ts": 4100, "cost_usd": 0.05, "operation": "narrative", "model": "m"},
          {"ts": 4200, "cost_status": "unknown", "operation": "narrative"}]
    lr = latest_run(rs)
    assert [r["ts"] for r in lr] == [4000, 4100, 4200]
    s = summarise(lr)
    assert s["calls"] == 2 and abs(s["usd"] - 0.25) < 1e-9 and s["unknown"] == 1
    bs = by_stage({"extract": {"calls": 2, "cost_usd": 0.1}, "report_narrative": {"calls": 1, "cost_usd": 0.2},
                   "narrative_revision": {"calls": 1, "cost_usd": 0.01, "unknown_cost_attempts": 1},
                   "weird": {"calls": 1}})
    assert [b["stage"] for b in bs] == ["Document extraction", "Narrative generation / regeneration",
                                        "AI correction attempt", "Other"] and bs[2]["unknown"] == 1
    assert provider_of("claude-sonnet-4-5") == "Anthropic" and provider_of("gpt-6-sol") == "OpenAI"
    print("cost view self-check OK")
