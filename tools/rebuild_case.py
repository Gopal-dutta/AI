"""tools/rebuild_case.py — controlled rebuild of ONE case's DERIVED state.

Why this exists: a fix that changes what a derived field CONTAINS proves
nothing when the case is re-opened on data an older build produced. Deleting
the whole storage folder would prove it, and would also destroy the uploaded
documents, the OCR cache and every other case. This does the smallest thing
that makes the current implementation actually run.

What it touches, per layer (nothing is deleted: every derived artifact it takes
out of service is MOVED ASIDE, next to where it lived, and can be moved back):

  RAW SOURCE      storage/uploads/<case>/*            NEVER touched
  PREFETCH        .ingestion_meta.json  report_prefetch AND every
                  report_prefetches[<department>] slot            dropped
  FIELD CACHE     storage/field_cache/<ref>.json      derived keys dropped;
                                                      --clean: the whole record
  EXTRACTION      storage/doc_repo/<case>.json        --extraction / --clean
  REPORT ASSETS   the per-report-type occurrence snapshot   --occurrence
                  uploads/<case>/reports/ (ILA.json, FSR.json)   --clean
  OCR CACHE       storage/ocr_cache/<entry> of THIS case's files   --clean,
                  only entries no other case's file shares
  BUILDER STATE   chat.db user_overrides: field_overrides + header_overrides
                  (the Report Builder's saved VALUES)        --overrides only;
                  the whole record is backed up first, and photos, custom
                  fields / sections, hidden sections and clause selections
                  are kept
  NEVER           other cases, user overrides (chat.db) unless --overrides, field memory (keyed by
                  company, shared), the vector index (refreshed by re-uploading
                  the same files), the embedding / table caches, the LLM
                  ledger, generated report snapshots, photos, the venv

Dry run by default — it prints the plan and changes nothing.

    venv\\Scripts\\python.exe tools\\rebuild_case.py AKG/DL/26-27/03888
    venv\\Scripts\\python.exe tools\\rebuild_case.py AKG/DL/26-27/03888 --apply
    venv\\Scripts\\python.exe tools\\rebuild_case.py AKG/DL/26-27/03888 --clean
    venv\\Scripts\\python.exe tools\\rebuild_case.py AKG/DL/26-27/03888 --clean --apply

Re-extraction itself is NOT done here: it is a billed run and it belongs to the
running backend. After --apply, press Re-Extract in the Report Builder (or
POST /api/report/prefetch/<case>/refresh?force=true); after --clean, re-upload
the same files in Chat first (fresh OCR + vector index), then Re-Extract.
Re-run this script with --verify afterwards to confirm the new state carries
the current algorithm version.
"""
from __future__ import annotations

import glob
import io
import json
import os
import shutil
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)

from backend.rag.ingestion import sanitize_id, session_upload_dir  # noqa: E402
from backend.rag import derived_version as DV                      # noqa: E402
from backend.rag.field_cache import _path_for as fc_path           # noqa: E402

BAK = ".pre_rebuild"


def _meta_path(case: str) -> str:
    return os.path.join(session_upload_dir(case), ".ingestion_meta.json")


def _repo_path(case: str) -> str:
    d = os.getenv("DOC_REPO_DIR", "./storage/doc_repo")
    if not os.path.isabs(d):
        d = os.path.join(_ROOT, d)
    return os.path.join(d, sanitize_id(case) + ".json")


def _sources(folder: str):
    return sorted(p for p in glob.glob(os.path.join(folder, "*"))
                  if os.path.isfile(p) and not os.path.basename(p).startswith((".", "_")))


def _ocr_entries(case: str):
    """(this case's OCR cache entries, the ones another case's file shares).
    The cache is keyed by file CONTENT, so an identical file in another case
    uses the same entry -- that one is kept."""
    from backend.ocr.engine import _cache_path
    up = session_upload_dir(case)
    mine = {_cache_path(p) for p in _sources(up)}
    root = os.path.dirname(up)
    others = {_cache_path(p) for d in glob.glob(os.path.join(root, "*"))
              if os.path.isdir(d) and os.path.abspath(d) != os.path.abspath(up)
              for p in _sources(d)}
    return sorted(e for e in mine if os.path.exists(e)), mine & others


def report(case: str) -> dict:
    """What this case currently holds, by layer."""
    out = {"case": case, "safe_id": sanitize_id(case)}
    up = session_upload_dir(case)
    out["upload_dir"] = up
    out["documents"] = [os.path.basename(p) for p in _sources(up)]
    meta = {}
    if os.path.exists(_meta_path(case)):
        meta = json.load(io.open(_meta_path(case), encoding="utf-8")) or {}
    slots = {"report_prefetch": meta.get("report_prefetch") or {}}
    slots.update({"report_prefetches." + k: v
                  for k, v in (meta.get("report_prefetches") or {}).items()})
    out["prefetch_slots"] = sorted(k for k, v in slots.items() if v)
    pf = next((v for v in slots.values() if v.get("fields")), {})
    fields = pf.get("fields") or {}
    out["prefetch_status"] = ", ".join("%s=%s" % (k, v.get("status", "?"))
                                       for k, v in sorted(slots.items()) if v) or "none"
    out["prefetch_fields"] = len(fields)
    out["derived_version"] = fields.get(DV.STAMP_KEY, "(unstamped)")
    out["derived_current"] = DV.is_current(fields)
    out["ref_no"] = str(fields.get("ref_no") or fields.get("akg_ref") or "")
    out["repo"] = _repo_path(case) if os.path.exists(_repo_path(case)) else ""
    out["field_cache"] = (fc_path(out["ref_no"])
                          if out["ref_no"] and os.path.exists(
                              fc_path(out["ref_no"])) else "")
    out["versioned_present"] = [k for k in DV.VERSIONED_FIELDS if k in fields]
    out["workspace_reports"] = sorted(glob.glob(os.path.join(up, "reports", "*.json")))
    return out


def _move_aside(path: str, apply: bool) -> str:
    """Move a derived file/folder next to itself as <name>.pre_rebuild."""
    bak = path + BAK
    if apply:
        if os.path.isdir(bak):
            shutil.rmtree(bak)
        elif os.path.exists(bak):
            os.remove(bak)
        os.replace(path, bak)
    return bak


def _move_overrides(case: str, apply: bool, say) -> None:
    """--overrides: the Report Builder's saved VALUES (field_overrides and
    header_overrides) out of service. The Builder saves every value it shows, so
    this copy is mostly what an earlier build HANDED it -- it outranks every later
    fix. Backed up whole, next to the database; photos, custom fields / sections,
    hidden sections and clause selections stay."""
    from backend.db import user_overrides_db as UO
    cur = UO.get_overrides(sanitize_id(case)) or {}
    if not (cur.get("field_overrides") or cur.get("header_overrides")):
        say("  KEEP  no saved Builder values  (chat.db user_overrides)")
        return
    bak = os.path.join(os.path.dirname(UO._DB_PATH),
                       "user_overrides.%s%s.json" % (sanitize_id(case), BAK))
    say("  MOVE  saved Builder values (%d field, %d header) -> %s"
        % (len(cur.get("field_overrides") or {}), len(cur.get("header_overrides") or {}), bak))
    if apply:
        with io.open(bak, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False, indent=2)
        cur["field_overrides"] = {}
        cur["header_overrides"] = {}
        UO.save_overrides(sanitize_id(case), cur)


def invalidate(case: str, apply: bool, drop_extraction: bool = False,
               drop_occurrence: bool = False, clean: bool = False,
               drop_overrides: bool = False) -> list:
    """Take this case's derived state out of service. Returns the plan lines
    (the same lines it prints). With apply=False nothing changes."""
    st = report(case)
    lines = []

    def say(s):
        lines.append(s)
        print(s)

    # 1. the prefetch -- EVERY slot. Readers use report_prefetches[<dept>];
    #    dropping only the legacy slot left the Fire / Engineering prefetch live.
    mp = _meta_path(case)
    if os.path.exists(mp):
        meta = json.load(io.open(mp, encoding="utf-8")) or {}
        dropped = {"report_prefetch": meta.pop("report_prefetch", None),
                   "report_prefetches": meta.pop("report_prefetches", None)}
        if any(dropped.values()):
            say("  DROP  prefetch slots %s   %s" % (", ".join(st["prefetch_slots"]), mp))
            if apply:
                with io.open(mp + BAK, "w", encoding="utf-8") as f:
                    json.dump(dropped, f, ensure_ascii=False, indent=2)
                tmp = mp + ".tmp"
                with io.open(tmp, "w", encoding="utf-8") as f:
                    json.dump(meta, f, ensure_ascii=False, indent=2)
                os.replace(tmp, mp)
                say("  KEEP  the dropped slots at    %s" % (mp + BAK))

    # 2. the field cache
    if st["field_cache"] and clean:
        say("  MOVE  field cache record       %s -> %s"
            % (st["field_cache"], _move_aside(st["field_cache"], apply)))
    elif st["field_cache"]:
        rec = json.load(io.open(st["field_cache"], encoding="utf-8")) or {}
        touched = 0
        for k in list((rec.get("common_fields") or {})):
            if k in DV.VERSIONED_FIELDS:
                rec["common_fields"].pop(k, None)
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
        say("  DROP  %d derived key(s) from     %s" % (touched, st["field_cache"]))
        if apply and touched:
            with io.open(st["field_cache"], "w", encoding="utf-8") as f:
                json.dump(rec, f, ensure_ascii=False, indent=2)

    # 3. the extraction -- only on request, because it is the billed layer
    if (drop_extraction or clean) and st["repo"]:
        say("  MOVE  document extraction      %s  (BILLED to rebuild)"
            % _move_aside(st["repo"], apply))

    # 4. --clean: the saved report assets and this case's own OCR entries
    if clean:
        rep_dir = os.path.join(st["upload_dir"], "reports")
        if os.path.isdir(rep_dir):
            say("  MOVE  workspace report assets  %s" % _move_aside(rep_dir, apply))
        entries, shared = _ocr_entries(case)
        from backend.ocr.engine import _cache_dir
        aside = os.path.join(_cache_dir(), "_pre_rebuild", st["safe_id"])
        for e in entries:
            if e in shared:
                say("  KEEP  OCR entry shared with another case  %s" % e)
                continue
            say("  MOVE  OCR cache entry          %s  (BILLED to re-OCR)" % e)
            if apply:
                os.makedirs(aside, exist_ok=True)
                os.replace(e, os.path.join(aside, os.path.basename(e)))

    # 5. --overrides: the Builder's saved values (opt-in only)
    if drop_overrides:
        _move_overrides(case, apply, say)
    say("  KEEP  %d uploaded document(s), other cases, %s the "
        "vector index,\n        the field memory, the embedding/table caches, the "
        "LLM ledger%s" % (len(st["documents"]),
                          "the Builder's photos / custom sections," if drop_overrides
                          else "the user overrides,",
                          "" if (drop_extraction or clean) else ", the document extraction"))
    if not apply:
        say("  (dry run -- nothing was changed. Re-run with --apply.)")
    else:
        if clean:
            say("  Done. Re-upload the same files in Chat (fresh OCR + index), then:")
        else:
            say("  Done. Now re-extract:")
        say("        POST /api/report/prefetch/%s/refresh?force=true" % st["safe_id"])
        say("  Then verify:  tools\\rebuild_case.py %s --verify" % case)
    return lines


def main() -> int:
    os.chdir(_ROOT)      # storage paths in .env are relative to the project root
    args = [a for a in sys.argv[1:]]
    flags = {a for a in args if a.startswith("--")}
    cases = [a for a in args if not a.startswith("--")]
    if not cases:
        print(__doc__)
        return 2
    case = cases[0]
    if not os.path.isdir(session_upload_dir(case)) or not report(case)["documents"]:
        print("no such case (no uploaded documents): %s" % case)
        return 2
    st = report(case)
    print("\nCASE %s" % case)
    for k in ("upload_dir", "prefetch_status", "prefetch_fields", "derived_version",
              "derived_current", "ref_no", "repo", "field_cache"):
        print("  %-18s %s" % (k, st[k]))
    print("  %-18s %s" % ("documents", ", ".join(st["documents"]) or "(none)"))
    print("  %-18s %s" % ("versioned fields",
                          ", ".join(st["versioned_present"]) or "(none)"))

    if "--verify" in flags:
        good = st["derived_current"] and "ready" in st["prefetch_status"]
        print("\n  %s — the served derived state %s the current algorithm (%s)"
              % ("PASS" if good else "NOT REBUILT",
                 "was produced by" if good else "was NOT produced by",
                 DV.DERIVED_VERSION))
        return 0 if good else 1

    print("\nPLAN (current algorithm version: %s)" % DV.DERIVED_VERSION)
    invalidate(case, "--apply" in flags, "--extraction" in flags,
               "--occurrence" in flags, "--clean" in flags, "--overrides" in flags)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
