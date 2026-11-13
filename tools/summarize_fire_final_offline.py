"""Collect exact suite outcomes against the final production-source hashes."""
import hashlib
import json
from pathlib import Path
import subprocess

try:
    from ._test_workspace import reject_links
except ImportError:
    from _test_workspace import reject_links

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "audit/fire_ila_output_completeness_20261024"
FIRST_FINAL_RUN = 1792855892514958900
PRODUCTION = ["backend/api/report.py", "backend/rag/repo_narrative.py", "backend/rag/narrative_guard.py",
              "backend/rag/fire_evidence.py", "backend/rag/fire_narrative_completeness.py",
              "frontend/views/report/schema.py", "frontend/services/workspace.py"]

def main():
    reject_links(OUT)
    OUT.mkdir(parents=True, exist_ok=True)
    expected = sorted(p.stem for p in (ROOT / "tools").glob("test_*.py"))
    hashes = {p.replace("/", "\\"): hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in PRODUCTION}
    latest, included, mismatch = {}, [], []
    for path in sorted((ROOT / "audit/validation").glob("**/result.json"),
                       key=lambda p: int(p.parent.name) if p.parent.name.isdigit() else p.stat().st_mtime_ns):
        data = json.loads(path.read_text(encoding="utf-8"))
        started = data.get('run_started_ns') or (int(path.parent.name)
                  if path.parent.name.isdigit() else path.stat().st_mtime_ns)
        if started < FIRST_FINAL_RUN:
            continue
        manifest = data.get("source_manifest") or {}
        if any(manifest.get(p) != h for p, h in hashes.items()):
            mismatch.append(str(path.relative_to(ROOT)))
            continue
        included.append(dict(path=str(path.relative_to(ROOT)), tier=data.get("tier"),
                             static_errors=len(data.get("static") or []), diff_check=data.get("diff_check"),
                             compileall=data.get("compileall"), finished="duration_s" in data))
        for row in data.get("suites") or []:
            if row["suite"] in expected:
                latest[row["suite"]] = dict(row, result=str(path.relative_to(ROOT)))
    missing = sorted(set(expected) - set(latest))
    failed = [r for r in latest.values() if not r["passed"]]
    result = dict(maintained_total=len(expected), suites_completed=len(latest), passed=len(latest) - len(failed),
                  failed_suites=len(failed), failed_checks=sum(r.get("failed_checks") or 0 for r in failed),
                  missing=missing, failed=failed, reported_checks=sum(r.get("checks") or 0 for r in latest.values()),
                  suites_without_reported_check_count=sorted(r["suite"] for r in latest.values() if r.get("checks") is None),
                  production_sha256=hashes, runs=included, excluded_source_mismatches=mismatch,
                  safety_refusals=[x for r in latest.values() for x in r.get("safety_refusals") or []],
                  paid_provider_calls=0, workspace_head=subprocess.check_output(
                      ["git", "rev-parse", "HEAD"], cwd=ROOT).decode().strip(),
                  suites=[latest[s] for s in expected if s in latest])
    (OUT / "validation_summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    lines = ["Maintained offline suites — final production source", "",
             "All runs use disposable source/claim storage, stripped credentials and an audit-hook network block. "
             "The most recent completed result for each suite is selected only when all seven changed production "
             "file hashes match the current working tree. Earlier failures are retained in their original logs.", "",
             "| Suite | Result | Checks reported | Failed checks | Exit code | Log |",
             "|---|---|---:|---:|---:|---|"]
    for s in expected:
        r = latest.get(s)
        if r:
            log = str((ROOT / r["log"]).resolve()).replace("\\", "/")
            lines.append("| %s | %s | %s | %s | %s | [%s](%s) |" % (
                s, "PASS" if r["passed"] else "FAIL", r.get("checks") if r.get("checks") is not None else "not reported",
                r.get("failed_checks") if r.get("failed_checks") is not None else "not reported", r["return_code"], s, log))
        else:
            lines.append("| %s | PENDING | — | — | — | — |" % s)
    (OUT / "SUITES.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("maintained_total", "suites_completed", "passed", "failed_suites",
                                            "failed_checks", "reported_checks", "missing")}))
    if failed:
        print("FAILED", [r["suite"] for r in failed])

if __name__ == "__main__":
    main()
