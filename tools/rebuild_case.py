"""tools/rebuild_case.py — controlled rebuild of ONE case's DERIVED state.

Why this exists: a fix that changes what a derived field CONTAINS proves
nothing when the case is re-opened on data an older build produced. Deleting
the whole storage folder would prove it, and would also destroy the uploaded
documents, the OCR cache and every other case. This does the smallest thing
that makes the current implementation actually run.

What it touches, per layer:

  RAW SOURCE      storage/uploads/<case>/*            NEVER touched
  OCR cache       storage/ocr_cache/                  NEVER touched (content-keyed)
  EXTRACTED       storage/doc_repo/<case>.json        kept by default; --extraction
                                                      drops it to force a full
                                                      re-extraction (billed)
  DERIVED         .ingestion_meta.json["report_prefetch"]   dropped
                  storage/field_cache/<ref>.json            derived keys dropped
  REPORT ASSETS   the per-report-type occurrence snapshot   --occurrence only
  USER OVERRIDES  chat.db:user_overrides                    NEVER touched

Dry run by default — it prints the plan and changes nothing.

    venv\\Scripts\\python.exe tools\\rebuild_case.py AKG/DL/26-27/03888
    venv\\Scripts\\python.exe tools\\rebuild_case.py AKG/DL/26-27/03888 --apply
    venv\\Scripts\\python.exe tools\\rebuild_case.py AKG/DL/26-27/03888 --apply --occurrence

Re-extraction itself is NOT done here: it is a billed run and it belongs to the
running backend. After --apply, press Re-Extract in the Report Builder (or
POST /api/report/prefetch/<case>/refresh?force=true). Re-run this script with
--verify afterwards to confirm the new state carries the current algorithm
version.
"""
from __future__ import annotations

import io
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)

from backend.rag.ingestion import sanitize_id, session_upload_dir  # noqa: E402
from backend.rag import derived_version as DV                      # noqa: E402
from backend.rag.field_cache import _path_for as fc_path           # noqa: E402


def _meta_path(case: str) -> str:
    return os.path.join(session_upload_dir(case), ".ingestion_meta.json")


def _repo_path(case: str) -> str:
    d = os.getenv("DOC_REPO_DIR", "./storage/doc_repo")
    if not os.path.isabs(d):
        d = os.path.join(_ROOT, d)
    return os.path.join(d, sanitize_id(case) + ".json")


def report(case: str) -> dict:
    """What this case currently holds, by layer."""
    out = {"case": case, "safe_id": sanitize_id(case)}
    up = session_upload_dir(case)
    out["upload_dir"] = up
    out["documents"] = sorted(
        f for f in (os.listdir(up) if os.path.isdir(up) else [])
        if not f.startswith("."))
    meta = {}
    if os.path.exists(_meta_path(case)):
        meta = json.load(io.open(_meta_path(case), encoding="utf-8")) or {}
    pf = meta.get("report_prefetch") or {}
    fields = pf.get("fields") or {}
    out["prefetch_status"] = pf.get("status", "none")
    out["prefetch_updated"] = pf.get("updated_at", "")
    out["prefetch_fields"] = len(fields)
    out["derived_version"] = fields.get(DV.STAMP_KEY, "(unstamped)")
    out["derived_current"] = DV.is_current(fields)
    out["ref_no"] = str(fields.get("ref_no") or fields.get("akg_ref") or "")
    out["repo"] = _repo_path(case) if os.path.exists(_repo_path(case)) else ""
    out["field_cache"] = (fc_path(out["ref_no"])
                          if out["ref_no"] and os.path.exists(
                              fc_path(out["ref_no"])) else "")
    out["versioned_present"] = [k for k in DV.VERSIONED_FIELDS if k in fields]
    return out


def invalidate(case: str, apply: bool, drop_extraction: bool,
               drop_occurrence: bool) -> None:
    st = report(case)
    ref = st["ref_no"]

    # 1. the prefetch blob — the derived field set itself
    mp = _meta_path(case)
    if os.path.exists(mp):
        meta = json.load(io.open(mp, encoding="utf-8")) or {}
        old_pf = meta.pop("report_prefetch", None)
        if old_pf is not None:
            print("  DROP  prefetch blob            %s" % mp)
            if apply:
                # The dropped blob is kept beside the case, so an invalidation
                # is inspectable and reversible — nothing derived is destroyed,
                # it is only taken out of service.
                bak = mp + ".pre_rebuild"
                with io.open(bak, "w", encoding="utf-8") as f:
                    json.dump({"report_prefetch": old_pf}, f,
                              ensure_ascii=False, indent=2)
                print("  KEEP  the dropped blob at      %s" % bak)
                tmp = mp + ".tmp"
                with io.open(tmp, "w", encoding="utf-8") as f:
                    json.dump(meta, f, ensure_ascii=False, indent=2)
                os.replace(tmp, mp)

    # 2. the field cache — the derived keys only; identity stays
    if st["field_cache"]:
        rec = json.load(io.open(st["field_cache"], encoding="utf-8")) or {}
        touched = 0
        for bucket in ("common_fields",):
            for k in list((rec.get(bucket) or {})):
                if k in DV.VERSIONED_FIELDS:
                    rec[bucket].pop(k, None)
                    touched += 1
        for rt, snap in list((rec.get("by_report_type") or {}).items()):
            for k in list(snap or {}):
                if k in DV.VERSIONED_FIELDS:
                    snap.pop(k, None)
                    touched += 1
            if drop_occurrence:
                from backend.rag.field_cache import REPORT_SPECIFIC_FIELDS
                for k in list(snap or {}):
                    if k in REPORT_SPECIFIC_FIELDS:
                        snap.pop(k, None)
                        touched += 1
        print("  DROP  %d derived key(s) from     %s" % (touched,
                                                         st["field_cache"]))
        if apply and touched:
            with io.open(st["field_cache"], "w", encoding="utf-8") as f:
                json.dump(rec, f, ensure_ascii=False, indent=2)

    # 3. the extraction — only on request, because it is the billed layer
    if drop_extraction and st["repo"]:
        print("  DROP  document extraction      %s  (BILLED to rebuild)"
              % st["repo"])
        if apply:
            os.replace(st["repo"], st["repo"] + ".pre_rebuild")

    print("\n  KEEP  %d uploaded document(s), the OCR cache, the vector index,"
          "\n        the user overrides%s"
          % (len(st["documents"]),
             "" if drop_extraction else ", and the document extraction"))
    if not apply:
        print("\n  (dry run — nothing was changed. Re-run with --apply.)")
    else:
        print("\n  Done. Now re-extract:  POST /api/report/prefetch/%s/"
              "refresh?force=true" % st["safe_id"])
        print("  Then verify:           tools\\rebuild_case.py %s --verify" % case)


def main() -> int:
    args = [a for a in sys.argv[1:]]
    flags = {a for a in args if a.startswith("--")}
    cases = [a for a in args if not a.startswith("--")]
    if not cases:
        print(__doc__)
        return 2
    case = cases[0]
    st = report(case)
    print("\nCASE %s" % case)
    for k in ("upload_dir", "prefetch_status", "prefetch_updated",
              "prefetch_fields", "derived_version", "derived_current",
              "ref_no", "repo", "field_cache"):
        print("  %-18s %s" % (k, st[k]))
    print("  %-18s %s" % ("documents", ", ".join(st["documents"]) or "(none)"))
    print("  %-18s %s" % ("versioned fields",
                          ", ".join(st["versioned_present"]) or "(none)"))

    if "--verify" in flags:
        good = st["derived_current"] and st["prefetch_status"] == "ready"
        print("\n  %s — the served derived state %s the current algorithm (%s)"
              % ("PASS" if good else "NOT REBUILT",
                 "was produced by" if good else "was NOT produced by",
                 DV.DERIVED_VERSION))
        return 0 if good else 1

    print("\nPLAN (current algorithm version: %s)" % DV.DERIVED_VERSION)
    invalidate(case, "--apply" in flags, "--extraction" in flags,
               "--occurrence" in flags)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
