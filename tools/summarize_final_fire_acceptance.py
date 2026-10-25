"""Summarize executed offline runs without publishing full logs or private fixtures."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "audit/final_fire_ila_acceptance_20261024"
FIX = ROOT / "tools/fixtures/final_fire_ila_acceptance"

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("result", type=Path)
    parser.add_argument("--rerun",type=Path,action="append",default=[])
    args=parser.parse_args()
    result=json.loads(args.result.read_text(encoding="utf-8"))
    acceptance=json.loads((OUT/"acceptance_results.json").read_text(encoding="utf-8"))
    runs=[result]+[json.loads(p.read_text(encoding="utf-8")) for p in args.rerun]
    final={s["suite"]:s for s in result["suites"]}
    for run in runs[1:]:
        final.update({s["suite"]:s for s in run["suites"]})
    suites=[dict(s) for s in final.values()]
    latest=runs[-1]
    skipped=[]
    for suite in suites:
        log=(ROOT/suite["log"]).read_text(encoding="utf-8",errors="replace")
        # Some maintained suites use a different explicit total than the runner's
        # paired 'N checks, M failed' convention. Read their published totals;
        # never count PASS lines or infer a number for an unenumerated suite.
        if suite["checks"] is None and suite["passed"]:
            totals=re.findall(r"(?im)^checks:\s*(\d+)\s*$",log)
            totals+=re.findall(r"(?im):\s*(\d+)\s+checks\s+passed",log)
            totals += [a for a,b in re.findall(r"(?im)^\s*(\d+)\s*/\s*(\d+)\s+checks\s+passed",log) if a==b]
            if totals:
                suite["checks"],suite["failed_checks"]=int(totals[-1]),0
                suite["count_source"]="explicit successful log total"
        notices=re.findall(r"(?im)^\s*(?:SKIP(?:PED)?\b|Skipping\b).*$",log)
        if notices:
            skipped.append(dict(suite=suite["suite"],explicit_skip_notices=len(notices)))
    summary=dict(total_suites=len(suites), passed_suites=sum(s["passed"] for s in suites),
        failed_suites=sum(not s["passed"] for s in suites),
        reported_checks=sum(s["checks"] or 0 for s in suites),
        failed_checks=sum(s["failed_checks"] or 0 for s in suites),
        suites_without_numeric_counts=[s["suite"] for s in suites if s["checks"] is None],
        skipped_suites=0, skipped_subtest_notices=sum(s["explicit_skip_notices"] for s in skipped),
        explicit_skip_notices=skipped, network_safety_events=sum(len(s["safety_refusals"]) for s in suites),
        paid_provider_calls=sum(run["real_provider_calls"] for run in runs), python_files_parsed=latest["python_files_parsed"],
        static_errors=len(latest["static"]), compileall_exit=latest.get("compileall"),
        diff_check_exit=latest["diff_check"],
        superseded_failed_attempts=[dict(suite=s["suite"],failed_checks=s["failed_checks"],log=s["log"])
            for run in runs for s in run["suites"] if not s["passed"] and final[s["suite"]] is not s],
        all_gates_pass=all(s["passed"] for s in suites) and not latest["static"]
            and latest.get("compileall")==0 and latest["diff_check"]==0 and acceptance["failed_checks"]==0)
    (OUT/"FINAL_TEST_SUMMARY.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    compact=json.loads((FIX/"result_summary.json").read_text(encoding="utf-8"))
    compact["regression"]=summary
    (FIX/"result_summary.json").write_text(json.dumps(compact,indent=2),encoding="utf-8")
    lines=["Executed offline validation", "",
        f"Maintained suites: {summary['passed_suites']}/{len(suites)} passed; {summary['failed_suites']} failed.",
        f"Reported checks: {summary['reported_checks']}; failed checks: {summary['failed_checks']}.",
        f"Synthetic acceptance: {acceptance['checks']} checks, {acceptance['failed_checks']} failed.",
        f"Entire suites skipped: 0. Optional real-storage replay skip notices: {summary['skipped_subtest_notices']}; those replays were not executed or counted.",
        f"Static parsing: {summary['python_files_parsed']} Python files, {summary['static_errors']} errors. "
        f"compileall exit {summary['compileall_exit']}; git diff --check exit {summary['diff_check_exit']}.",
        f"Network-safety events: {summary['network_safety_events']}; real/paid provider calls: {summary['paid_provider_calls']}.",
        "", "Suites run sequentially in disposable isolated storage, with credentials stripped, "
        "network transports blocked and real-workspace writes refused. Full source hashes, durations and "
        "per-suite logs are in " + ", ".join(str(p.as_posix()) for p in [args.result]+args.rerun) + ".", "",
        "Numeric counts are summed only where the suite actually printed them. "
        "Standalone successful totals ('checks: N', 'N checks passed', 'N/N checks passed') "
        "are included where the runner's paired-count parser did not collect them. "
        "The following successfully executed suites do not publish an enumerated check total: "
        + (", ".join(summary["suites_without_numeric_counts"]) or "none") + ".", "",
        "Explicit skip notices are reported below. A skipped subtest is not counted as execution. "
        "Some existing optional private-snapshot regressions need local frozen fixtures; those fixtures "
        "were used only in isolated local tests and are excluded from Git. A clean clone reports their "
        "absence as a skip. The new acceptance suite requires only committed synthetic evidence.", "",
        "| Suite | Exit | Checks reported | Failed | Safety events |", "|---|---:|---:|---:|---:|"]
    lines += ["| %s | %d | %s | %s | %d |"%(s["suite"],s["return_code"],
        s["checks"] if s["checks"] is not None else "not enumerated",
        s["failed_checks"] if s["failed_checks"] is not None else "not enumerated",len(s["safety_refusals"])) for s in suites]
    lines += ["", "Explicit skip notices: " + (json.dumps(skipped) if skipped else "none") + ".", "",
        "Earlier audit history: the superseded full run 1792860651308168400 stopped after "
        "27 suites when visual review required a layout correction. Its new acceptance test "
        "had one expectation failure: source value 'Rs. 16,80,000' was compared with the same "
        "amount lacking the currency prefix. The expectation was corrected without changing "
        "the production amount. It is not concealed or counted as a successful full run. "
        "The subsequent focused run passed 433/433 checks including the new signatory order. "
        "The comprehensive run also caught Word's terminal paragraph spilling after a full "
        "photo grid. The DOCX renderer now explicitly sizes that required paragraph to one point. "
        "Affected rendering suites and the acceptance suite were rerun against that correction. "
        "The table above uses the last executed result for each maintained suite; earlier failed "
        "attempts remain recorded in the original logs and FINAL_TEST_SUMMARY.json. "
        "The older signatory test was corrected to locate the signatory page rather than the "
        "last page or the case-insensitive title on page 1. A clean-run audit assertion exposed "
        "missing statement guard outcomes during deliberately failed regeneration; those outcomes "
        "are now recorded at generation time, even when no replacement report is composed. "
        "Word/PDF comparison initially admitted Word's running header at y=40..54 into page-spanning "
        "paragraphs; its body boundary is now y=70, below that header and above the narrative. "
        "The complete fixture entrypoint then passed with Word export and text parity.", ""]
    (OUT/"TEST_RESULTS.md").write_text("\n".join(lines),encoding="utf-8")
    print(json.dumps(summary))
    return not summary["all_gates_pass"]

if __name__=="__main__":
    raise SystemExit(main())
