"""Offline render-process ownership regression.

The Windows venv launcher may hand the test to the base interpreter, so this
test never asserts that the machine has no Python processes.  Instead it takes
a process-tree snapshot rooted at this test's interpreter before and after each
real offline render.  DOCX/PDF rendering must leave no newly-owned Python or
office helper behind.
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import _report_quality_fixture as FX  # noqa: E402

TMP = FX.tmpdir("render_cleanup_")
FX.offline(TMP)

CHECKS, FAILS = 0, []


def ok(condition, message):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        FAILS.append(message)


def processes():
    """Relevant process records, acquired read-only as JSON."""
    command = ("Get-CimInstance Win32_Process | Where-Object { $_.Name -match "
               "'python|soffice|libreoffice|winword' } | Select-Object "
               "ProcessId,ParentProcessId,Name,CommandLine | ConvertTo-Json -Compress")
    result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command],
                            capture_output=True, text=True, check=True)
    data = json.loads(result.stdout or "[]")
    return data if isinstance(data, list) else [data]


def owned(records):
    """Only current-process descendants; unrelated user helpers are ignored."""
    by_parent = {}
    for rec in records:
        by_parent.setdefault(int(rec.get("ParentProcessId") or 0), []).append(rec)
    found, todo = {}, [os.getpid()]
    while todo:
        parent = todo.pop()
        for rec in by_parent.get(parent, []):
            pid = int(rec["ProcessId"])
            if pid not in found:
                found[pid] = rec
                todo.append(pid)
    return found


def assert_clean(label, harness, report):
    before = owned(processes())
    docx, pdf = harness.render(report)
    ok(Path(docx).is_file() and Path(pdf).is_file(), label + " real DOCX/PDF render completed")
    # Renderers are synchronous.  A short grace period makes the assertion robust
    # if an implementation later owns a short-lived conversion helper.
    deadline = time.monotonic() + 10
    after = owned(processes())
    while set(after) - set(before) and time.monotonic() < deadline:
        time.sleep(0.2)
        after = owned(processes())
    leftover = {pid: rec for pid, rec in after.items() if pid not in before}
    ok(not leftover, label + " leaves no owned Python/office helper: " + repr(leftover))


fire = FX.fire_case()
fh = FX.Harness(fire, "render_cleanup_fire")
assert_clean("Fire ILA", fh, fh.generate(fh.handed()))

engineering = FX.eng_case()
eh = FX.Harness(engineering, "render_cleanup_engineering")
assert_clean("Engineering ILA", eh, eh.generate(eh.handed()))

print("render subprocess cleanup: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
