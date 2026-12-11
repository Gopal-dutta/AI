"""Register a reviewer for DOCINT-P3 surveyor review writes (local operator authentication).

  venv\Scripts\python.exe tools\docint_review_operator.py add <actor_id> [--case CASE ...]
  venv\Scripts\python.exe tools\docint_review_operator.py deactivate <actor_id>
  venv\Scripts\python.exe tools\docint_review_operator.py list

`add` prints a NEW random token ONCE; only its SHA-256 is stored (DOCINT_REVIEW_OPERATORS, default
storage/docint/review_operators.json). The surveyor enters the token in the Document Analyser review panel. No case
-> no access ('--case *' grants every case). This is local operator authentication only: production authentication
and claim / document authorization remain a deployment blocker.
"""
import argparse, json, os, secrets, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main(argv=None):
    from backend.docint.review import operators_path, token_hash
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["add", "deactivate", "list"])
    ap.add_argument("actor_id", nargs="?")
    ap.add_argument("--case", action="append", default=[])
    a = ap.parse_args(argv)
    path = operators_path()
    try:
        reg = json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        reg = {"operators": []}
    if a.command == "list":
        for o in reg["operators"]:
            print(o["actor_id"], "active" if o.get("active", True) else "inactive", ",".join(o.get("cases") or []) or "(no case)")
        return 0
    if not a.actor_id:
        ap.error("actor_id required")
    if a.command == "deactivate":
        for o in reg["operators"]:
            if o["actor_id"] == a.actor_id:
                o["active"] = False
    else:
        token = secrets.token_urlsafe(24)
        reg["operators"].append(dict(actor_id=a.actor_id, token_sha256=token_hash(token), cases=a.case, active=True))
        print("Reviewer token for %s (shown once): %s" % (a.actor_id, token))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    json.dump(reg, open(tmp, "w", encoding="utf-8"), indent=1)
    os.replace(tmp, path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
