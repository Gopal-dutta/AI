"""tools/llm_cost_report.py — per-stage LLM cost report from the REAL ledger.

    venv\\Scripts\\python.exe tools\\llm_cost_report.py [CASE ...] [--calls]

Reads storage/llm_ledger/*.jsonl (append-only, written by the real runs) and
reports, per pipeline stage and (with --calls) per call: MODEL, EFFORT,
UNCACHED input, CACHED input, OUTPUT, REASONING, ESTIMATED COST, CACHE
HIT/MISS, OPERATION, CASE and the REASON the call was made (the document and
window `case_scope` stamped on it).

Makes no provider call of any kind: it only reads a file a previous run wrote.

Two cost columns, and they are different questions:

  COST_LEDGER   what the router charged the budget at the time of the call.
  COST_NOW      the same token counts re-priced at the rate THIS checkout
                configures for that model. They differ after a pricing or a
                routing change, which is the point — a stage that moved to a
                cheaper tier shows the move.

Both are computed the way the provider bills a cached prefix — uncached input
at the full rate, cached input at 10% of it, output at the output rate — never
by treating every input token as uncached. `price_basis` says which rates are
published and which this repo estimates; an estimated dollar figure is not a
figure the provider charged.
"""
from __future__ import annotations

import collections
import glob
import io
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
_DIR = os.path.join(_ROOT, "storage", "llm_ledger")

CACHED_RATE = 0.10   # a repeated prompt prefix bills at 10% of the input rate


def _pricing(model):
    """(input, output) USD per MTok for `model`, from the CURRENT router."""
    try:
        from backend.llm.router import _model_pricing
        return _model_pricing(model or "")
    except Exception:
        return (0.0, 0.0)


def _basis(model):
    try:
        from backend.llm.router import price_basis
        return price_basis(model or "")
    except Exception:
        return "?"


def cost_now(r):
    """Re-price one ledger row at today's configured rate for its model."""
    p_in, p_out = _pricing(r.get("model"))
    tin = int(r.get("tokens_in") or 0)
    cached = int(r.get("tokens_cached") or 0)
    # `tokens_reasoning` is a SUBSET of `tokens_out` (the provider reports it
    # under output_tokens_details), so it is shown but never added again —
    # adding it bills the hidden reasoning twice.
    out = int(r.get("tokens_out") or 0)
    return ((tin - cached) * p_in + cached * p_in * CACHED_RATE
            + out * p_out) / 1_000_000.0


def reason_of(r):
    """Why this call was made, from what case_scope stamped on it."""
    bits = []
    doc = str(r.get("document") or "").strip()
    if doc:
        bits.append(doc[:34])
    if r.get("window") not in (None, ""):
        bits.append("w%s" % r["window"])
    if r.get("report_type"):
        bits.append(str(r["report_type"]))
    if r.get("retries"):
        bits.append("retries=%s" % r["retries"])
    if r.get("truncated"):
        bits.append("TRUNCATED")
    return " ".join(bits)


def load(cases):
    rows = []
    for f in sorted(glob.glob(os.path.join(_DIR, "*.jsonl"))):
        case = os.path.splitext(os.path.basename(f))[0]
        if cases and case not in cases:
            continue
        for line in io.open(f, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


_H = ("%-17s %5s %10s %9s %9s %9s %10s %10s %5s %5s  %-15s %s")


def report(rows, title, per_call=False):
    if not rows:
        print("  (no ledger rows)")
        return
    print("=" * 126)
    print(title)
    print("=" * 126)
    if per_call:
        print(_H % ("OPERATION", "#", "UNCACHED", "CACHED", "OUTPUT",
                    "REASONG", "COST_LEDGR", "COST_NOW", "HIT", "EFF",
                    "MODEL", "REASON"))
        print("-" * 126)
        for n, r in enumerate(rows, 1):
            tin = int(r.get("tokens_in") or 0)
            cached = int(r.get("tokens_cached") or 0)
            print(_H % (str(r.get("operation") or "?"), n, tin - cached,
                        cached, int(r.get("tokens_out") or 0),
                        int(r.get("tokens_reasoning") or 0),
                        "%.4f" % float(r.get("cost_usd") or 0.0),
                        "%.4f" % cost_now(r),
                        "yes" if r.get("cache_hit") else "no",
                        str(r.get("effort") or "-")[:5],
                        str(r.get("model") or "?")[:15], reason_of(r)))
        print("-" * 126)

    agg = collections.defaultdict(
        lambda: {"n": 0, "unc": 0, "cached": 0, "out": 0, "rsn": 0,
                 "led": 0.0, "now": 0.0, "sec": 0.0, "hit": 0, "retry": 0,
                 "trunc": 0, "model": set(), "effort": set(), "basis": set()})
    for r in rows:
        a = agg[str(r.get("operation") or "?")]
        tin = int(r.get("tokens_in") or 0)
        cached = int(r.get("tokens_cached") or 0)
        a["n"] += 1
        a["unc"] += tin - cached
        a["cached"] += cached
        a["out"] += int(r.get("tokens_out") or 0)
        a["rsn"] += int(r.get("tokens_reasoning") or 0)
        a["led"] += float(r.get("cost_usd") or 0.0)
        a["now"] += cost_now(r)
        a["sec"] += float(r.get("seconds") or 0.0)
        a["hit"] += 1 if r.get("cache_hit") else 0
        a["retry"] += int(r.get("retries") or 0)
        a["trunc"] += 1 if r.get("truncated") else 0
        a["model"].add(str(r.get("model") or "?"))
        a["effort"].add(str(r.get("effort") or "-"))
        a["basis"].add(_basis(r.get("model")))

    print(_H % ("STAGE", "CALLS", "UNCACHED", "CACHED", "OUTPUT", "REASONG",
                "COST_LEDGR", "COST_NOW", "HIT", "MISS", "MODEL", "EFFORT"))
    print("-" * 126)
    tot = {k: 0 for k in ("n", "unc", "cached", "out", "rsn")}
    tot.update({"led": 0.0, "now": 0.0, "sec": 0.0})
    for op, a in sorted(agg.items(), key=lambda kv: -kv[1]["now"]):
        for k in tot:
            tot[k] += a[k]
        print(_H % (op, a["n"], a["unc"], a["cached"], a["out"], a["rsn"],
                    "%.4f" % a["led"], "%.4f" % a["now"], a["hit"],
                    a["n"] - a["hit"], "/".join(sorted(a["model"]))[:15],
                    "/".join(sorted(a["effort"]))))
    print("-" * 126)
    print(_H % ("TOTAL", tot["n"], tot["unc"], tot["cached"], tot["out"],
                tot["rsn"], "%.4f" % tot["led"], "%.4f" % tot["now"], "", "",
                "", "%.0f sec" % tot["sec"]))
    bad = [op for op, a in agg.items() if a["retry"] or a["trunc"]]
    if bad:
        print("retries / truncations recorded in: %s" % ", ".join(sorted(bad)))
    if any("estimated" in a["basis"] for a in agg.values()):
        print("NOTE: some rows use a RATE this repo ESTIMATES, not one the "
              "provider published. The token counts are the provider's; the "
              "dollar figures beside them are not.")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    per_call = "--calls" in sys.argv[1:]
    rows = load(set(args))
    by_case = collections.defaultdict(list)
    for r in rows:
        by_case[str(r.get("case") or "?")].append(r)
    for case in sorted(by_case):
        report(by_case[case], "CASE %s" % case, per_call)
        print()
    if len(by_case) > 1:
        report(rows, "ALL CASES")


if __name__ == "__main__":
    main()
