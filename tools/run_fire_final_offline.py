"""Run every maintained suite in three independent disposable source trees.

The existing runner supplies credential stripping, a network audit hook and
protection against real workspace writes. No provider or claim access here.
"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "audit" / "fire_ila_output_completeness_20261024"
if len(sys.argv) > 1:
    OUT = OUT / sys.argv[1]
OUT.mkdir(parents=True, exist_ok=True)
suites = sorted(p.stem for p in (ROOT / "tools").glob("test_*.py"))

def run(index):
    selected = suites[index::3]
    cmd = [sys.executable, str(ROOT / "tools/run_validation.py"), "--tier", "full", "--timeout", "600"]
    for suite in selected:
        cmd.extend(["--suite", suite])
    path = OUT / ("batch_%d.log" % (index + 1))
    start = time.monotonic()
    with path.open("w", encoding="utf-8") as stream:
        result = subprocess.run(cmd, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
    return dict(batch=index + 1, suites=selected, return_code=result.returncode,
                duration_s=round(time.monotonic() - start, 2), log=str(path))

if __name__ == "__main__":
    print("Running", len(suites), "maintained suites in three isolated batches.", flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(run, range(3)))
    (OUT / "batches.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results), flush=True)
    raise SystemExit(any(r["return_code"] for r in results))
