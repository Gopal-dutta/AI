"""Run every maintained suite in bounded independent disposable source trees.

The existing runner supplies credential stripping, a network audit hook and
protection against real workspace writes. No provider or claim access here.
"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
TASK = sys.argv[1] if len(sys.argv) > 1 else 'fire-final'
if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,59}', TASK):
    raise ValueError('Use a simple task name')
OUT = ROOT / 'audit' / 'validation' / TASK
OUT.mkdir(parents=True, exist_ok=True)
suites = sorted(p.stem for p in (ROOT / "tools").glob("test_*.py"))

def run(index):
    selected = suites[index::3]
    cmd = [sys.executable, str(ROOT / "tools/run_validation.py"), "--tier", "full", "--timeout", "600",
           "--task", TASK, "--batch", str(index + 1)]
    for suite in selected:
        cmd.extend(["--suite", suite])
    path = OUT / ("batch_%d.log" % (index + 1))
    start = time.monotonic()
    # Drain continuously, retaining at most 64 KiB instead of an unbudgeted log.
    tail = b''
    with subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        try:
            while block := proc.stdout.read(8192):
                tail = (tail + block)[-65536:]
            return_code = proc.wait()
        except BaseException:
            proc.kill()
            proc.wait(timeout=30)
            raise
        finally:
            path.write_bytes(tail)
    return dict(batch=index + 1, suites=selected, return_code=return_code,
                duration_s=round(time.monotonic() - start, 2), log=str(path))

if __name__ == "__main__":
    print("Running", len(suites), "maintained suites in three batches, at most two active workspaces.", flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, range(3)))
    (OUT / "batches.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results), flush=True)
    raise SystemExit(any(r["return_code"] for r in results))
