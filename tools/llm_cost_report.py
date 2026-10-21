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
import time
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
    """Re-price one ledger row using the router's canonical usage formula."""
    try:
        from backend.llm.router import estimate_token_cost
        return estimate_token_cost(
            r.get("model") or "",
            int(r.get("tokens_in") or 0),
            int(r.get("tokens_cached") or 0),
            int(r.get("tokens_out") or 0),
            int(r.get("tokens_cache_write") or 0),
        )
    except Exception:
        # Keep the report usable if router import is unavailable.
        p_in, p_out = _pricing(r.get("model"))
        tin = int(r.get("tokens_in") or 0)
        cached = int(r.get("tokens_cached") or 0)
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


def unknown_cost(r):
    """H3: a provider ATTEMPT whose usage was never reported (a timeout, a
    transport / HTTP error). Its cost is UNKNOWN -- never summed as $0. A row
    written before this field existed is an observed call, as it always was."""
    return r.get("cost_status") == "unknown"


def report(rows, title, per_call=False):
    if not rows:
        print("  (no ledger rows)")
        return
    print("=" * 150)
    print(title)
    print("=" * 150)
    unknown = [r for r in rows if unknown_cost(r)]
    if per_call:
        print(
            "%-16s %4s %9s %9s %9s %9s %9s %10s %10s %4s %5s %-16s %s"
            % ("OP", "#", "UNCACHED", "CACHED", "CACHEWRITE", "OUTPUT",
               "REASON", "COST_LED", "COST_NOW", "HIT", "EFF",
               "MODEL", "REASON FOR CALL")
        )
        print("-" * 150)
        for n, r in enumerate(rows, 1):
            if unknown_cost(r):
                print("%-16s %4d %-60s %-5s %-16s %s"
                      % (str(r.get("operation") or "?")[:16], n,
                         "UNKNOWN-COST ATTEMPT: %s %s after %.1fs" % (r.get("status") or "?",
                                                                    r.get("error_class") or "",
                                                                    float(r.get("seconds") or 0.0)),
                         str(r.get("effort") or "-")[:5], str(r.get("model") or "?")[:16], reason_of(r)))
                continue
            tin = int(r.get("tokens_in") or 0)
            cached = int(r.get("tokens_cached") or 0)
            write = int(r.get("tokens_cache_write") or 0)
            print(
                "%-16s %4d %9d %9d %9d %9d %9d %10.4f %10.4f %4s %5s %-16s %s"
                % (str(r.get("operation") or "?")[:16], n,
                   max(0, tin - cached - write), cached, write,
                   int(r.get("tokens_out") or 0),
                   int(r.get("tokens_reasoning") or 0),
                   float(r.get("cost_usd") or 0.0), cost_now(r),
                   "yes" if r.get("cache_hit") else "no",
                   str(r.get("effort") or "-")[:5],
                   str(r.get("model") or "?")[:16], reason_of(r))
            )
        print("-" * 150)

    agg = collections.defaultdict(
        lambda: {"n": 0, "unc": 0, "cached": 0, "cache_write": 0,
                 "out": 0, "rsn": 0, "led": 0.0, "now": 0.0,
                 "sec": 0.0, "hit": 0, "retry": 0, "trunc": 0,
                 "model": set(), "effort": set(), "basis": set()})
    for r in rows:
        if unknown_cost(r):
            continue
        a = agg[str(r.get("operation") or "?")]
        tin = int(r.get("tokens_in") or 0)
        cached = int(r.get("tokens_cached") or 0)
        write = int(r.get("tokens_cache_write") or 0)
        a["n"] += 1
        a["unc"] += max(0, tin - cached - write)
        a["cached"] += cached
        a["cache_write"] += write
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

    print("%-18s %5s %10s %10s %10s %9s %9s %10s %10s %5s %5s  %-16s %s"
          % ("STAGE", "CALLS", "UNCACHED", "CACHED", "CACHEWRITE",
             "OUTPUT", "REASON", "COST_LED", "COST_NOW", "HIT", "MISS",
             "MODEL", "EFFORT"))
    print("-" * 150)
    tot = {k: 0 for k in ("n", "unc", "cached", "cache_write", "out", "rsn")}
    tot.update({"led": 0.0, "now": 0.0, "sec": 0.0})
    for op, a in sorted(agg.items(), key=lambda kv: -kv[1]["led"]):
        for k in tot:
            tot[k] += a[k]
        print("%-18s %5d %10d %10d %10d %9d %9d %10.4f %10.4f %5d %5d  %-16s %s"
              % (op, a["n"], a["unc"], a["cached"], a["cache_write"],
                 a["out"], a["rsn"], a["led"], a["now"], a["hit"],
                 a["n"] - a["hit"], "/".join(sorted(a["model"]))[:16],
                 "/".join(sorted(a["effort"]))))
    print("-" * 150)
    print("%-18s %5d %10d %10d %10d %9d %9d %10.4f %10.4f"
          % ("TOTAL", tot["n"], tot["unc"], tot["cached"], tot["cache_write"],
             tot["out"], tot["rsn"], tot["led"], tot["now"]))

    print("KNOWN LEDGERED COST: $%.4f   (observed provider usage only)" % tot["led"])
    print("UNPRICED / UNKNOWN ATTEMPTS: %d" % len(unknown))
    if unknown:
        per = collections.Counter((str(r.get("operation") or "?"), str(r.get("status") or "?")) for r in unknown)
        print("  cost UNKNOWN (the provider reported no usage; never counted as $0): %s"
              % ", ".join("%s %s x%d" % (op, st, n) for (op, st), n in sorted(per.items())))
    bad = [op for op, a in agg.items() if a["retry"] or a["trunc"]]
    if bad:
        print("retries / truncations recorded in: %s" % ", ".join(sorted(bad)))
    if any("estimated" in a["basis"] for a in agg.values()):
        print("NOTE: at least one row uses an ESTIMATED price basis; "
              "provider token counts are observed, dollars are rate estimates.")

def _since(argv):
    """--since=EPOCH or --since=YYYY-MM-DDTHH:MM (local time): the baseline a test run is
    measured from. Rows before it are the historical spend, rows from it the new spend."""
    v = next((a.split("=", 1)[1] for a in argv if a.startswith("--since=")), "")
    if not v:
        return None
    try:
        return float(v)
    except ValueError:
        import datetime
        return datetime.datetime.fromisoformat(v).timestamp()


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    per_call = "--calls" in sys.argv[1:]
    rows = load(set(args))
    since = _since(sys.argv[1:])
    if since is not None:
        old = [r for r in rows if float(r.get("ts") or 0) < since]
        print("BASELINE %s: %d historical row(s) before it are excluded; NEW spend follows" % (
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(since)), len(old)))
        rows = [r for r in rows if float(r.get("ts") or 0) >= since]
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
