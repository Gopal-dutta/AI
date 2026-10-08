"""ONE-TIME, case- and audit-bound migration of already-paid P8 replies to the current reader (no provider).

This is NOT a cache rule and never a production fallback. Normal reuse stays version-bound (a native read is
current only for THIS `EXTRACT_VERSION`). This tool exists for one reviewed situation: a reader change that alters
only DETERMINISTIC grounding of a returned proposal, while every request the provider saw is byte-identical.

For the named case and audit it:
  1. rebuilds each paid request as the HISTORICAL reader (the `extract.py` of `--historical-ref`, read from git)
     sent it AND as the CURRENT reader would send it, and compares every provider-visible part (prompt, cached
     rules prefix, max tokens, tier) plus document / source / role / window identity — any difference: STOP;
  2. requires each saved reply to be the recorded, complete, non-error response of exactly that request;
  3. replays the saved replies through the CURRENT production `extract.read_document` (the replay call refuses
     any request it has no saved identical reply for — no provider exists in this process);
  4. with --apply only: installs the resulting native reads into the case doc_repo through the validation runner's
     atomic, journaled installer, before-images in `<audit>/<out-subdir>/`.

  venv\\Scripts\\python.exe tools\\policy_p8_audit_migration.py --case <CASE> --audit-dir <DIR> [--apply]
"""
import argparse
import hashlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]


def _no_provider(*_a, **_k):
    raise RuntimeError("policy_p8_audit_migration never reaches a network or provider")


socket.socket.connect = socket.socket.connect_ex = socket.create_connection = _no_provider


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _historical_extract(ref: str):
    """The extract module exactly as committed at `ref` (its deterministic dependencies are imported from the tree;
    the caller verifies they are unchanged since `ref`)."""
    src = subprocess.run(["git", "show", "%s:backend/policy_engine/extract.py" % ref], cwd=ROOT,
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    path = Path(tempfile.mkdtemp(prefix="p8hist_")) / "extract_historical.py"
    path.write_text(src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("extract_historical", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _requests(EX, name: str, pages: list) -> dict:
    """{prompt sha: provider-visible request} for the INITIAL windows of one document under reader EX."""
    layout = EX.layout_for(name, pages)
    rt = EX.route(layout)
    if not rt.get("read"):
        return {}
    mode = rt["mode"]
    parts, atomic = EX.requestable_parts(layout, EX.parts_for(layout), EX.WINDOW_CHARS[mode])
    if atomic:
        raise SystemExit("STOP: %s has oversized atomic units under %s" % (name, EX.EXTRACT_VERSION))
    out = {}
    for win in EX.windows_for(parts, EX.WINDOW_CHARS[mode], EX.WINDOW_PARTS[mode], EX.WINDOW_TABLE_ROWS[mode]):
        prompt = EX.build_prompt(rt["role"], rt.get("subrole"), mode, win)
        out[_sha(prompt)] = {"document": name, "role": rt["role"], "mode": mode, "units": [p.pid for p in win],
                             "prompt_sha256": _sha(prompt), "rules_prefix_sha256": _sha(EX.READ_RULES),
                             "max_tokens": EX.MAX_TOKENS[mode], "task": "deep"}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--case", required=True)
    ap.add_argument("--audit-dir", required=True)
    ap.add_argument("--historical-ref", required=True, help="the commit the paid run executed")
    ap.add_argument("--out-subdir", default="p87-migration")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    audit = Path(args.audit_dir)
    out = audit / args.out_subdir
    from backend.llm import router as R
    R._cloud_complete = R._openai_complete = R._claude_complete = _no_provider
    from backend.policy_engine import adapter as AD
    from backend.policy_engine import extract as EX
    from backend.rag import doc_repo as DR
    from backend.rag.ingestion import session_upload_dir
    from policy_validation_runner import atomic_install_bundle, sha256_json

    # the run's own identity: this audit belongs to this case, and the deterministic dependencies are unchanged
    pre = json.loads((audit / "precheck-summary.json").read_text(encoding="utf-8"))
    if pre.get("case") != args.case:
        raise SystemExit("STOP: the audit belongs to case %r, not %r" % (pre.get("case"), args.case))
    changed = subprocess.run(["git", "diff", "--name-only", args.historical_ref, "HEAD", "--",
                              "backend/policy_engine/grounding.py", "backend/policy_engine/layout.py",
                              "backend/policy_engine/model.py", "backend/policy_engine/numbers.py",
                              "backend/policy_engine/ontology.py", "backend/policy_engine/roles.py",
                              "backend/data"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    if changed:
        raise SystemExit("STOP: deterministic P8 dependencies changed since %s: %s" % (args.historical_ref, changed))
    HX = _historical_extract(args.historical_ref)

    repo = DR.load_repo(args.case)
    names = [d["document"] for d in pre["policy_side_documents"] if d.get("read")]
    stored = AD.stored_pages(session_upload_dir(args.case), names)
    attempts = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((audit / "p8" / "attempts").glob("*.json"))]
    report = {"case": args.case, "audit": str(audit), "historical_ref": args.historical_ref,
              "historical_reader": HX.EXTRACT_VERSION, "current_reader": EX.EXTRACT_VERSION, "windows": []}
    saved = {}
    for name in names:
        pages = EX.read_pages(stored[name])
        src = sha256_json(pages)
        hist, cur = _requests(HX, name, pages), _requests(EX, name, pages)
        mine = [a for a in attempts if a.get("doc_id") == name]
        if not mine or len(mine) != len(hist):
            raise SystemExit("STOP: %s: %d saved replies for %d historical requests" % (name, len(mine), len(hist)))
        for a in mine:
            h = hist.get(a.get("request_hash"))
            problems = []
            if h is None:
                problems.append("the saved reply answers no reconstructed historical request")
            else:
                c = cur.get(h["prompt_sha256"])
                if c is None or c != h:
                    problems.append("the current reader would send a DIFFERENT request")
                if a.get("requested_unit_ids") != h["units"]:
                    problems.append("window units differ")
            if a.get("reader_version") != HX.EXTRACT_VERSION:
                problems.append("recorded under reader %r, not %r" % (a.get("reader_version"), HX.EXTRACT_VERSION))
            if a.get("source_sha256") != src or a.get("document_role") != (h or {}).get("role"):
                problems.append("source / role identity differs")
            if (a.get("metadata") or {}).get("model") != R._SONNET_MODEL or R._PROVIDER != "anthropic":
                problems.append("the deep tier would now select %s / %s, the reply came from %r"
                                % (R._PROVIDER, R._SONNET_MODEL, (a.get("metadata") or {}).get("model")))
            if a.get("complete") is not True or a.get("error_class") or not a.get("raw_reply"):
                problems.append("not a complete, error-free reply")
            if problems:
                raise SystemExit("STOP: %s %s: %s" % (name, a.get("request_hash", "")[:12], "; ".join(problems)))
            saved[a["request_hash"]] = a["raw_reply"]
            report["windows"].append({**h, "source_sha256": src, "saved_model": (a.get("metadata") or {}).get("model"),
                                      "saved_output_tokens": (a.get("metadata") or {}).get("output_tokens"),
                                      "historical_eq_current": True})
    replayed = {"hit": 0}

    def replay(prompt, prefix, max_tokens):
        key = _sha(prompt)
        if key not in saved or _sha(prefix) != _sha(EX.READ_RULES):
            raise RuntimeError("no saved identical reply for this request — refusing (no provider in this process)")
        replayed["hit"] += 1
        return saved[key], True

    reads = {}
    for name in names:
        pages = EX.read_pages(stored[name])
        rd = EX.read_document(name, pages, replay)
        if rd.incomplete_units:
            raise SystemExit("STOP: %s replayed incomplete: %s" % (name, rd.incomplete_units))
        reads[name] = (rd, pages)
    report["replayed_requests"] = replayed["hit"]
    report["reads"] = {n: {"version": rd.to_dict()["version"], "incomplete_units": rd.incomplete_units,
                           "calls": rd.calls} for n, (rd, _p) in reads.items()}
    if replayed["hit"] != len(saved):
        raise SystemExit("STOP: %d replies replayed of %d saved" % (replayed["hit"], len(saved)))
    out.mkdir(parents=True, exist_ok=True)
    (out / "request_identity.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for name, (rd, _p) in reads.items():
        (out / ("%s.native.p87.json" % sha256_json(name)[:16])).write_text(json.dumps(rd.to_dict()), encoding="utf-8")
    if args.apply:
        new_repo = json.loads(json.dumps(repo))
        for name, (rd, pages) in reads.items():
            entry = new_repo["documents"][name]
            entry["policy_read"] = rd.to_dict()
            entry["policy_route"] = EX.route(EX.layout_for(name, pages))
            entry["src_hash"] = hashlib.md5(" ".join(p["text"] for p in pages).encode("utf-8", "ignore")).hexdigest()
        res = atomic_install_bundle({Path(DR._repo_path(args.case)): json.dumps(new_repo, indent=2,
                                                                                 ensure_ascii=False).encode("utf-8")},
                                    out, out / "install-journal.json")
        report["installed"] = res["status"]
        (out / "request_identity.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "windows"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
