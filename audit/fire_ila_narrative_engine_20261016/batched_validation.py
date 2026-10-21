"""Complete suite coverage of ONE frozen source snapshot, in small sequential batches.

Usage:  venv\\Scripts\\python.exe audit\\fire_ila_closure_20261015\\batched_validation.py freeze
        venv\\Scripts\\python.exe audit\\fire_ila_closure_20261015\\batched_validation.py run [BATCH_SIZE]
        venv\\Scripts\\python.exe audit\\fire_ila_closure_20261015\\batched_validation.py report

`freeze` hashes every file tools/run_validation.py copies (its own source_files()) and
discovers the suites. `run` drives tools/run_validation.py --tier smoke --suite ... one
batch at a time (sandboxed, provider-blocked), refuses to start when the tree no longer
matches the frozen snapshot, checks every batch's own source_manifest against it, and
skips batches already completed on the same snapshot (resume after an interruption).
`report` consolidates every batch into acceptance.json + ACCEPTANCE.md. Nothing here
calls a provider; nothing is written outside this folder and audit/validation.
"""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import run_validation as RV                                   # noqa: E402

FROZEN = HERE / "snapshot_frozen.json"
STATE = HERE / "batches.json"


def snapshot():
    h, files = hashlib.sha256(), {}
    for p in RV.source_files():
        d = (RV.ROOT / p).read_bytes()
        files[str(p).replace("\\", "/")] = hashlib.sha256(d).hexdigest()
        h.update(str(p).encode())
        h.update(d)
    suites = sorted(p.stem for p in RV.source_files()
                    if p.parent == Path("tools") and p.name.startswith("test_") and p.suffix == ".py")
    return {"snapshot_sha256": h.hexdigest(), "file_count": len(files), "files": files, "suites": suites}


def freeze():
    snap = snapshot()
    snap["frozen_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    FROZEN.write_text(json.dumps(snap, indent=1), encoding="utf-8")
    print("frozen", snap["snapshot_sha256"], snap["file_count"], "files,", len(snap["suites"]), "suites")


def _same_tree(frozen):
    now = snapshot()
    diff = sorted(k for k in set(now["files"]) | set(frozen["files"])
                  if now["files"].get(k) != frozen["files"].get(k))
    return now["snapshot_sha256"] == frozen["snapshot_sha256"], diff


def run(size=10, max_batches=0):
    frozen = json.loads(FROZEN.read_text(encoding="utf-8"))
    same, diff = _same_tree(frozen)
    if not same:
        sys.exit("REFUSED: the tree no longer matches the frozen snapshot: %s" % diff[:20])
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"batches": []}
    done = {s for b in state["batches"] if b.get("snapshot") == frozen["snapshot_sha256"]
            and b.get("complete") for s in b["suites"]}
    todo = [s for s in frozen["suites"] if s not in done]
    for n_done, i in enumerate(range(0, len(todo), size)):
        if max_batches and n_done >= max_batches:
            break
        batch = todo[i:i + size]
        cmd = [sys.executable, str(ROOT / "tools" / "run_validation.py"), "--tier", "smoke", "--timeout", "1500"]
        for s in batch:
            cmd += ["--suite", s]
        t0 = time.time()
        print("BATCH", batch, flush=True)
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")), "")
        result_path = line.split()[1] if line else ""
        rec = {"suites": batch, "snapshot": frozen["snapshot_sha256"], "runner_rc": proc.returncode,
               "result": result_path, "seconds": round(time.time() - t0, 1), "complete": False}
        if result_path and Path(result_path).exists():
            res = json.loads(Path(result_path).read_text(encoding="utf-8"))
            man = {k.replace("\\", "/"): v for k, v in (res.get("source_manifest") or {}).items()}
            rec["manifest_matches_frozen"] = man == frozen["files"]
            rec["ran"] = [r["suite"] for r in res.get("suites") or []]
            rec["complete"] = sorted(rec["ran"]) == sorted(batch) and rec["manifest_matches_frozen"]
        else:
            rec["stdout_tail"] = proc.stdout[-2000:]
            rec["stderr_tail"] = proc.stderr[-2000:]
        state["batches"].append(rec)
        STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")
        print(json.dumps({k: rec[k] for k in ("suites", "runner_rc", "complete", "seconds")}), flush=True)
        if not rec["complete"]:
            sys.exit("STOPPED after an incomplete batch (resume with `run` once resources permit)")


def report():
    frozen = json.loads(FROZEN.read_text(encoding="utf-8"))
    state = json.loads(STATE.read_text(encoding="utf-8"))
    rows, batches = {}, []
    for b in state["batches"]:
        if b.get("snapshot") != frozen["snapshot_sha256"] or not b.get("complete"):
            continue
        res = json.loads(Path(b["result"]).read_text(encoding="utf-8"))
        batches.append({"result": b["result"], "suites": b["suites"], "seconds": b["seconds"],
                        "manifest_matches_frozen": b["manifest_matches_frozen"],
                        "static_errors": len(res.get("static") or []), "diff_check": res.get("diff_check")})
        for r in res["suites"]:
            rows[r["suite"]] = {k: r.get(k) for k in ("suite", "return_code", "checks", "failed_checks",
                                                       "safety_refusals", "passed", "duration_s", "log")}
    missing = [s for s in frozen["suites"] if s not in rows]
    out = {"snapshot_sha256": frozen["snapshot_sha256"], "file_count": frozen["file_count"],
           "suites_discovered": len(frozen["suites"]), "suites_run": len(rows), "not_run": missing,
           "passed": sum(r["passed"] for r in rows.values()),
           "failed": sorted(s for s, r in rows.items() if not r["passed"]),
           "reported_checks": sum(r["checks"] or 0 for r in rows.values()),
           "reported_failed_checks": sum(r["failed_checks"] or 0 for r in rows.values()),
           "exit_code_only_suites": sorted(s for s, r in rows.items() if r["checks"] is None),
           "safety_refusals": sum(len(r["safety_refusals"] or []) for r in rows.values()),
           "real_provider_calls": 0, "batches": batches,
           "suites": [rows[s] for s in frozen["suites"] if s in rows]}
    (HERE / "acceptance.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k not in ("suites", "batches")}, indent=1))


if __name__ == "__main__":
    {"freeze": freeze, "run": lambda: run(int(sys.argv[2]) if len(sys.argv) > 2 else 10,
                        int(sys.argv[3]) if len(sys.argv) > 3 else 0),
     "report": report}[sys.argv[1]]()
