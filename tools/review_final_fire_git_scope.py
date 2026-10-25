"""Read-only pre-staging review; never stages, commits or prints secrets."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "audit/final_fire_ila_acceptance_20261024"
NEW = ["backend/rag/fire_sections.py", "backend/rag/fire_narrative_completeness.py",
       "tools/test_fire_ila_sections_20261024.py", "tools/test_fire_ila_output_completeness.py",
       "tools/build_final_fire_fixture.py", "tools/final_fire_ila_acceptance.py",
       "tools/test_final_fire_ila_acceptance.py", "tools/package_final_fire_acceptance.py",
       "tools/review_final_fire_git_scope.py",
       "tools/summarize_final_fire_acceptance.py",
       "tools/fixtures/frontend_contract/golden/field_sections_Fire_ILA_Fire.json"]
FIXTURE = "tools/fixtures/final_fire_ila_acceptance/"

def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT,stderr=subprocess.PIPE).decode("utf-8")

def private_identifiers():
    values = set()
    keys = {"policy_no", "policy_number", "claim_no", "insurer_claim_no", "insured", "insured_name", "ref_no", "akg_ref"}
    def walk(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in keys and isinstance(child, str) and len(child.strip()) >= 10:
                    values.add(child.strip())
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    for folder in ("fire_ila_20261022", "fire_targeted_20261023"):
        for path in (ROOT/"tools/fixtures"/folder).glob("*.json"):
            walk(json.loads(path.read_text(encoding="utf-8")))
    return values

def main():
    changed = git("diff", "--name-only", "HEAD").splitlines()
    reviewed = [p for p in changed if p.startswith(("backend/", "frontend/")) or p == "CLAUDE.md"
                or p.startswith("tools/test_") or p in ("tools/_report_quality_fixture.py", "tools/run_validation.py")]
    reviewed += [p for p in NEW if (ROOT/p).exists()]
    reviewed += [p.relative_to(ROOT).as_posix() for p in (ROOT/FIXTURE).glob("*") if p.suffix in (".json", ".md", ".py")]
    reviewed = sorted(set(reviewed))
    secrets = {}
    env = ROOT/".env"
    env_hash = hashlib.sha256(env.read_bytes()).hexdigest() if env.exists() else None
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            key, sep, value = line.partition("=")
            if sep and any(s in key.upper() for s in ("API_KEY", "SECRET", "TOKEN", "PASSWORD")):
                value=value.strip().strip("\"'")
                if len(value)>=12:
                    secrets[key.strip()] = value
    secret_rx = re.compile(r"\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{25,}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AIza[A-Za-z0-9_-]{30,})\b|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")
    private = private_identifiers()
    findings, files = [], []
    for name in reviewed:
        path=ROOT/name
        raw=path.read_bytes()
        # Existing baseline contents have already been published. Inspect every
        # changed line and every byte of new/curated files for newly disclosed data.
        tracked = subprocess.run(["git", "ls-files", "--error-unmatch", name], cwd=ROOT, capture_output=True).returncode == 0
        patch = git("diff", "HEAD", "--", name) if tracked else raw.decode("utf-8")
        inspected="\n".join(line[1:] for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++")) if tracked else patch
        if secret_rx.search(inspected):
            findings.append(dict(file=name, issue="credential-shaped literal"))
        for key,value in secrets.items():
            if value in inspected:
                findings.append(dict(file=name, issue="environment secret disclosed", key=key))
        for value in private:
            if value in inspected:
                findings.append(dict(file=name, issue="private frozen claim identifier", identifier_sha256=hashlib.sha256(value.encode()).hexdigest()))
        if path.suffix in (".db", ".sqlite", ".pdf", ".docx", ".png", ".jpg", ".zip") or name.startswith(("storage/", "Cases/", "audit/")):
            findings.append(dict(file=name, issue="forbidden claim/binary/audit staging path"))
        files.append(dict(path=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(), tracked=tracked))
    # The complete working-tree patch includes pre-existing private audit changes.
    # Keep it OUTSIDE the synthetic package the user may upload for review.
    full_patch=git("diff", "HEAD", "--")
    private_review=ROOT/"audit/final_fire_ila_private_git_review_20261024"
    private_review.mkdir(exist_ok=True)
    (private_review/"working_tree.diff").write_text(full_patch, encoding="utf-8")
    (OUT/"working_tree.diff").write_text(
        "Full working-tree patch withheld: pre-existing private audit changes are excluded.\n"
        "Review reviewed_source.diff for the explicit safe source scope.\n",encoding="utf-8")
    (OUT/"reviewed_source.diff").write_text(git("diff", "HEAD", "--", *reviewed),encoding="utf-8")
    result=dict(branch=git("branch","--show-current").strip(), head=git("rev-parse","HEAD").strip(),
        reviewed_paths=reviewed, files=files, excluded_modified_paths=[p for p in changed if p not in reviewed],
        findings=findings, environment_sha256=env_hash, secret_values_printed=False,
        private_identifier_candidates_checked=len(private), real_claim_fixtures_staged=False)
    (OUT/"SECURITY_REVIEW.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    lines=["Git diff and staging scope", "", "Only the explicit reviewed paths below are eligible for staging. "
           "No git add . is used. Complete patches remain local; large audit files, real frozen snapshots and generated binaries are excluded.", "",
           "| Reviewed path | Bytes | SHA-256 |", "|---|---:|---|"]
    lines += ["| %s | %d | %s |"%(f["path"], f["bytes"], f["sha256"]) for f in files]
    lines += ["", "Excluded modified paths: " + ", ".join(result["excluded_modified_paths"]), "",
              "Credential/private-identifier findings: %d. No secret values are written into this report."%len(findings)]
    (OUT/"GIT_DIFF_SUMMARY.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(json.dumps(dict(reviewed_files=len(reviewed),findings=len(findings),private_candidates=len(private),branch=result["branch"])))
    return bool(findings)

if __name__=="__main__":
    raise SystemExit(main())
