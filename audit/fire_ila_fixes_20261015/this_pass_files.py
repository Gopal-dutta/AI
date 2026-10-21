"""Files changed by THIS pass: the current tree vs the verification snapshot's per-file
hashes (audit/fire_ila_verification_20261015/snapshot_after_run.json), and a unified diff
of each against the reconstructed verification baseline (HEAD 3e17c0a + that pass's saved
diffs, in a temporary worktree given as argv[1]). Writes this_pass.diff and
files_changed_this_pass.json beside this script."""
import difflib
import hashlib
import json
import os
import subprocess
import sys

ROOT = r"D:\New_2.0"
W = sys.argv[1]
HERE = os.path.dirname(os.path.abspath(__file__))
snap = json.load(open(os.path.join(ROOT, "audit", "fire_ila_verification_20261015", "snapshot_after_run.json")))


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest() if os.path.exists(p) else None


changed = [p for p, h in snap["files"].items() if sha(os.path.join(ROOT, p)) != h]
others = subprocess.check_output(["git", "ls-files", "--others", "--exclude-standard",
                                  "backend", "frontend", "tools"], cwd=ROOT, text=True).split()
new = [p.replace(os.sep, "/") for p in others
       if p.endswith(".py") and p.replace(os.sep, "/") not in snap["files"]]
check = []
for p in snap["files"]:
    if p not in changed and os.path.exists(os.path.join(W, p)):
        a = open(os.path.join(W, p), "rb").read().replace(b"\r\n", b"\n")
        b = open(os.path.join(ROOT, p), "rb").read().replace(b"\r\n", b"\n")
        if a != b:
            check.append(p)
out = []
for p in changed + new:
    a = os.path.join(W, p)
    old = open(a, encoding="utf-8").read().replace("\r\n", "\n").splitlines(True) if os.path.exists(a) else []
    cur = open(os.path.join(ROOT, p), encoding="utf-8").read().replace("\r\n", "\n").splitlines(True)
    out += difflib.unified_diff(old, cur, "a/" + p, "b/" + p)
open(os.path.join(HERE, "this_pass.diff"), "w", encoding="utf-8").write("".join(out))
json.dump({"changed_since_verification": changed, "new_since_verification": new,
           "baseline_reconstruction_mismatches_on_unchanged_files": check},
          open(os.path.join(HERE, "files_changed_this_pass.json"), "w"), indent=1)
print("changed:", changed)
print("new:", new)
print("reconstruction mismatches on unchanged files:", check)
print("diff lines:", len(out))
