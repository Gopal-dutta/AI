"""Crash-safe offline/production validation primitives for the Policy Engine.

This is orchestration only. P8, P9, derivation and projection semantics remain in their
production modules. No command in this file starts a real case unless --run-real is given.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in os.sys.path:
    os.sys.path.insert(0, str(ROOT))
WINDOW_CONTRACT_VERSION = "p8.6-full-12000-12-structural-decompose-v1"
STAGES = ("PRECHECK", "P8_POLICY_DOCS", "P8_CONVERSION", "P9_MAPPING", "DERIVE_PROJECT",
          "INSTALL_CASE_STATE", "CACHE_PROOF", "REPORT_INPUT_SNAPSHOT", "DOCX_RENDER",
          "PDF_RENDER", "CLIENT_LEAK_SCAN", "DONE")


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_json(value: Any) -> str:
    return sha256_bytes(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                                   default=str).encode("utf-8"))


def atomic_json(path: Path, value: Any) -> None:
    """Durably replace one JSON file; the old checkpoint survives an interrupted write."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(value, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        # Flush the directory entry where supported (Windows may reject directory fsync).
        try:
            dfd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def atomic_install_json(source: Path, destination: Path, backup_dir: Path) -> str:
    """Back up one complete case-state JSON, then atomically install the replacement bytes."""
    source, destination, backup_dir = Path(source), Path(destination), Path(backup_dir)
    raw = source.read_bytes()
    # Validate before touching the active destination.
    json.loads(raw.decode("utf-8"))
    backup_dir.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        previous = destination.read_bytes()
        backup = backup_dir / (destination.name + ".before.json")
        if not backup.exists():
            fd, tmp_backup = tempfile.mkstemp(prefix=backup.name + ".", suffix=".tmp", dir=str(backup_dir))
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(previous); f.flush(); os.fsync(f.fileno())
                os.replace(tmp_backup, backup)
            finally:
                if os.path.exists(tmp_backup): os.unlink(tmp_backup)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=destination.name + ".", suffix=".install", dir=str(destination.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, destination)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    return sha256_bytes(raw)


def _replace_bytes(destination: Path, raw: bytes) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=destination.name + ".", suffix=".install", dir=str(destination.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, destination)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def recover_install_bundle(journal_path: Path) -> dict:
    """Roll a journaled existing-repository case-state replacement forward after interruption."""
    journal_path = Path(journal_path)
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    for item in journal["files"]:
        target, staged = Path(item["target"]), Path(item["staged"])
        if target.is_file() and sha256_bytes(target.read_bytes()) == item["sha256"]:
            continue
        raw = staged.read_bytes()
        if sha256_bytes(raw) != item["sha256"]:
            raise RuntimeError("install transaction staged bytes failed hash validation")
        _replace_bytes(target, raw)
    journal["status"] = "complete"
    journal["completed_at"] = _now()
    atomic_json(journal_path, journal)
    return journal


def atomic_install_bundle(replacements: Dict[Path, bytes], audit_dir: Path,
                          journal_path: Path, *, fault_after: Optional[int] = None) -> dict:
    """Back up exact existing files, journal all new bytes, then atomically replace each repository file.

    On process restart recover_install_bundle() rolls the full existing case state forward; no replacement
    content is synthesized outside the repository's current JSON files.
    """
    audit_dir, journal_path = Path(audit_dir), Path(journal_path)
    backup_root, new_root = audit_dir / "install-backup", audit_dir / "install-new"
    backup_root.mkdir(parents=True, exist_ok=True); new_root.mkdir(parents=True, exist_ok=True)
    files = []
    for index, (target, raw) in enumerate(replacements.items()):
        target = Path(target)
        json.loads(raw.decode("utf-8"))
        backup = backup_root / (str(index) + ".before.json")
        staged = new_root / (str(index) + ".after.json")
        if target.exists() and not backup.exists(): _replace_bytes(backup, target.read_bytes())
        _replace_bytes(staged, raw)
        files.append({"target": str(target.resolve()), "backup": str(backup.resolve()),
                      "staged": str(staged.resolve()), "sha256": sha256_bytes(raw),
                      "old_sha256": sha256_bytes(target.read_bytes()) if target.exists() else None})
    journal = {"status": "prepared", "files": files, "created_at": _now()}
    atomic_json(journal_path, journal)
    for index, item in enumerate(files):
        raw = Path(item["staged"]).read_bytes()
        _replace_bytes(Path(item["target"]), raw)
        journal["status"] = "installing"
        journal["installed_count"] = index + 1
        atomic_json(journal_path, journal)
        if fault_after == index + 1:
            raise RuntimeError("injected interruption during case-state installation")
    return recover_install_bundle(journal_path)


class ProviderGuardStop(BaseException):
    """The outbound guard refused a provider attempt. A BaseException on purpose: semantic code (the P9 mapper,
    the P8 durable callback) treats an Exception from its call as a failed PROVIDER attempt and records / decomposes
    it; a refusal is no attempt at all and must stop the run before any transport."""


class MappingIncomplete(RuntimeError):
    """MAPPING_INCOMPLETE: the P9 MappingResult is not COMPLETE. Its raw reply and the parsed result stay in the audit
    as evidence; nothing is derived from it as accepted and nothing is installed. No automatic retry (a rerun of the
    same request replays the same saved reply)."""


def install_attempt(audit_dir: Path, replacements: Dict[Path, bytes]) -> dict:
    """ONE semantic install in its OWN never-reused directory `installs/attempt-NNN/` (before images, new images,
    journal, result with hashes). An earlier attempt's evidence is never overwritten; a pre-existing root
    install-backup / install-new / install-journal.json from older runs is left as it is."""
    root = Path(audit_dir) / "installs"
    root.mkdir(parents=True, exist_ok=True)
    taken = [int(p.name.split("-", 1)[1]) for p in root.glob("attempt-*") if p.name.split("-", 1)[1].isdigit()]
    attempt = root / ("attempt-%03d" % (max(taken or [0]) + 1))
    attempt.mkdir()                                       # never exist_ok: an attempt directory is never reused
    befores = {str(Path(t).resolve()): (sha256_bytes(Path(t).read_bytes()) if Path(t).exists() else None)
               for t in replacements}
    res = atomic_install_bundle(replacements, attempt, attempt / "journal.json")
    result = {"attempt": attempt.name, "status": res["status"], "completed_at": res.get("completed_at"),
              "files": [{"target": f["target"], "before_sha256": befores.get(f["target"]), "new_sha256": f["sha256"],
                         "backup": f["backup"], "staged": f["staged"]} for f in res["files"]]}
    atomic_json(attempt / "result.json", result)
    return result


class ReportNotReady(RuntimeError):
    """A through-report run whose report cannot render deterministically from saved state. Raised in PRECHECK,
    before any provider transport."""


REPORT_TYPES = ("ILA", "FSR")
REPORT_STAGES = ("REPORT_INPUT_SNAPSHOT", "DOCX_RENDER", "PDF_RENDER", "CLIENT_LEAK_SCAN", "DONE")


def resolve_report_profile(case_id: str, report_type: Optional[str] = None,
                           department: Optional[str] = None) -> dict:
    """The production report profile from the case's SAVED report-prefetch slot (department, sub_type), plus the
    explicitly requested report type. Never inferred from file or insurer names; a missing value is a named
    problem, never ReportRequest's default (sub_type 'Solar')."""
    from backend.rag.ingestion import IngestionPipeline
    pipeline = IngestionPipeline(case_id)
    slots = {k: v for k, v in (pipeline._load_meta().get("report_prefetches") or {}).items() if isinstance(v, dict)}
    problems = []
    slot_key = None
    if department:
        slot_key = pipeline._prefetch_profile(department)
        if slot_key not in slots:
            problems.append("no saved report prefetch for department %s" % department)
    elif len(slots) == 1:
        slot_key = next(iter(slots))
    else:
        problems.append("no saved report prefetch" if not slots else
                        "several saved report prefetches (%s); name --department" % ", ".join(sorted(slots)))
    slot = slots.get(slot_key) or {}
    dept = str(slot.get("department") or "").strip()
    sub_type = str(slot.get("sub_type") or "").strip()
    if slot and not dept:
        problems.append("the saved report prefetch names no department")
    if dept.lower() == "engineering" and not sub_type:
        problems.append("the saved Engineering report prefetch names no sub_type")
    rt = str(report_type or "").strip().upper()
    if rt not in REPORT_TYPES:
        problems.append("no explicit report type (ILA / FSR)")
    return {"department": dept or None, "report_type": rt or None, "sub_type": sub_type or None,
            "prefetch_slot": slot_key, "saved_report_type": slot.get("report_type"), "problems": problems}


def report_readiness(case_id: str, profile: dict) -> dict:
    """ZERO-AI: is every report-type narrative asset already SAVED where `_resolve_narrative` reuses it from (the
    case prefetch fields, then `_saved_narrative`: the workspace report, then the field cache by ref)? Reads only;
    never reaches `_gen_report_narrative`. Stricter than production's `any` (an FSR never generates): every key."""
    if profile["problems"]:
        return {"ready": False, "keys": [], "missing": [], "problems": list(profile["problems"])}
    from backend.api import report as RP
    from backend.rag.ingestion import IngestionPipeline
    dept, rt = profile["department"], profile["report_type"]
    fields = (IngestionPipeline(case_id).get_report_prefetch(dept) or {}).get("fields") or {}
    keys = list(RP._narrative_keys(rt, dept))
    saved = RP._saved_narrative(case_id, rt, keys, ref_no=str(fields.get("ref_no") or fields.get("akg_ref") or ""))
    missing = [k for k in keys if not str(saved.get(k) or fields.get(k) or "").strip()]
    return {"ready": not missing, "keys": keys, "missing": missing, "problems": []}


def readiness_message(profile: dict, readiness: dict) -> str:
    what = " / ".join(str(profile.get(k) or "?") for k in ("department", "sub_type", "report_type"))
    if readiness["problems"]:
        return "REPORT_NOT_DETERMINISTIC_READY: report profile %s unresolved: %s" % (what, "; ".join(readiness["problems"]))
    return "REPORT_NOT_DETERMINISTIC_READY: missing saved %s narrative: %s" % (what, ", ".join(readiness["missing"]))


def report_identity(case_state_sha256: str, report_data: Any, derivation: Any, mapping: Any,
                    engine: str, profile: Optional[dict] = None) -> dict:
    """The ONE report snapshot identity. A DOCX / PDF is current only for exactly these components."""
    from backend.policy_engine import extract as EX
    from backend.policy_engine import mapping as MP
    from backend.rag.derived_version import ENGINE_V2_SUFFIX
    profile = profile or {}
    components = {"case_state_sha256": case_state_sha256,
                  "report_profile": {k: profile.get(k) for k in ("department", "report_type", "sub_type")},
                  "report_data_sha256": sha256_json(report_data),
                  "policy_derivation_sha256": sha256_json(derivation),
                  "mapping_sha256": sha256_json(mapping),
                  "engine": str(engine) + ENGINE_V2_SUFFIX,
                  "extract_version": EX.EXTRACT_VERSION, "mapping_version": MP.MAPPING_VERSION}
    return {"components": components, "snapshot_identity": sha256_json(components)}


def artifact_current(saved: Any, path_key: str, identity: dict) -> bool:
    """Reuse a rendered artifact only when its bytes still hash as recorded AND it was rendered from the
    current report snapshot identity. A file hash alone never makes a report current."""
    if not isinstance(saved, dict) or not saved.get(path_key):
        return False
    path = Path(saved[path_key])
    return (path.is_file() and sha256_bytes(path.read_bytes()) == saved.get("sha256")
            and saved.get("snapshot_identity") == identity["snapshot_identity"]
            and saved.get("snapshot_components") == identity["components"])


def write_report_snapshot(checkpoints: "Checkpoints", report_input: Any, identity: dict) -> Path:
    path = checkpoints.path("report", "input-snapshot.json")
    checkpoints.write(path, {"report_input": report_input, **identity["components"],
                             "snapshot_components": identity["components"],
                             "snapshot_identity": identity["snapshot_identity"], "timestamp": _now()})
    return path


def record_event(checkpoints: "Checkpoints", run_id: str, event: str, **details: Any) -> None:
    """Append one ordered run event (durable); ordering is asserted by the acceptance suite."""
    path = checkpoints.path("events.json")
    events = checkpoints.read(path, []) or []
    events.append({"run_id": run_id, "event": event, "at": _now(), **details})
    checkpoints.write(path, events)


def run_events(checkpoints: "Checkpoints", run_id: str) -> list:
    return [e["event"] for e in (checkpoints.read(checkpoints.path("events.json"), []) or [])
            if e.get("run_id") == run_id]


def installed_native_current(entry: dict, pages: list) -> bool:
    """An installed repo native read is reusable only when it is THIS reader's complete, valid read of THIS
    stored page text."""
    from backend.policy_engine import extract as EX
    pr = (entry or {}).get("policy_read")
    page_hash = hashlib.md5(" ".join(p["text"] for p in pages).encode("utf-8", "ignore")).hexdigest()
    return bool(EX.has_native_read(entry) and EX.read_current(entry) and not pr.get("incomplete_units")
                and entry.get("src_hash") == page_hash
                and str(entry.get("extraction_profile") or "").endswith(EX.PROFILE_SUFFIX))


def _p8_raw_ok(old: Any, *, request_hash: str, source_hash: str, role: Any,
               require_complete: bool = True) -> bool:
    from backend.policy_engine import extract as EX
    from backend.rag.derived_version import ENGINE_V2_SUFFIX
    return bool(isinstance(old, dict) and old.get("request_hash") == request_hash
                and old.get("source_sha256") == source_hash
                and old.get("reader_version") == EX.EXTRACT_VERSION
                and old.get("document_role") == role
                and old.get("engine_suffix") == ENGINE_V2_SUFFIX
                and old.get("window_contract") == WINDOW_CONTRACT_VERSION
                and (old.get("complete") is True or not require_complete))


def _p8_key(doc_id: str, source_hash: str, role: Any, request_hash: str) -> str:
    from backend.policy_engine import extract as EX
    from backend.rag.derived_version import ENGINE_V2_SUFFIX
    return sha256_json({"doc": doc_id, "source": source_hash, "reader": EX.EXTRACT_VERSION,
                        "contract": WINDOW_CONTRACT_VERSION, "engine_suffix": ENGINE_V2_SUFFIX,
                        "document_role": role, "prompt": request_hash})


def _p9_rid(key: str, request_hash: str) -> str:
    from backend.policy_engine import mapping as MP
    from backend.rag.derived_version import ENGINE_V2_SUFFIX
    return sha256_json({"key": key, "prompt": request_hash, "mapping_version": MP.MAPPING_VERSION,
                        "engine_suffix": ENGINE_V2_SUFFIX})


def _p9_raw_ok(old: Any, *, request_hash: str, key: str, policy_hash: str, claim_hash: str,
               grounding_hash: str, require_complete: bool = True) -> bool:
    from backend.policy_engine import mapping as MP
    from backend.rag.derived_version import ENGINE_V2_SUFFIX
    return bool(isinstance(old, dict) and old.get("request_hash") == request_hash
                and old.get("cache_key") == key and old.get("mapping_version") == MP.MAPPING_VERSION
                and old.get("engine_suffix") == ENGINE_V2_SUFFIX
                and old.get("policy_sha256") == policy_hash and old.get("claim_sha256") == claim_hash
                and old.get("claim_grounding_sha256") == grounding_hash
                and (old.get("complete") is True or not require_complete))


def visible_text_leaks(text: str) -> list:
    """Find internal policy state markers in extracted client-visible text."""
    markers = ("_policy_derivation", "_policy_mapping", "mapping_id", "policy_ids", "claim_ids",
               "reason_code", "P8_UNIT", "REPRESENTATION_CONFLICT")
    return [marker for marker in markers if marker.casefold() in str(text).casefold()]


class Checkpoints:
    def __init__(self, audit_dir: os.PathLike):
        self.root = Path(audit_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_path = self.root / "run-state.json"
        if not self.state_path.exists():
            atomic_json(self.state_path, {"stages": {s: {"status": "not_started",
                "started_at": None, "completed_at": None, "input_identity": None,
                "output_identity": None, "error": None} for s in STAGES}})

    def read(self, path: Path, default: Any = None) -> Any:
        try:
            with Path(path).open("r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    def write(self, path: Path, value: Any) -> None:
        atomic_json(path, value)

    def stage(self, name: str, status: str, **details: Any) -> None:
        if name not in STAGES or status not in ("not_started", "running", "complete", "failed"):
            raise ValueError("invalid stage transition")
        state = self.read(self.state_path, {"stages": {}})
        previous = state.setdefault("stages", {}).get(name) or {}
        now = _now()
        record = {**previous, **details, "status": status, "updated_at": now}
        if status == "running":
            record["started_at"] = now
            record.pop("completed_at", None)
            record.pop("error", None)
        elif status == "complete":
            record.setdefault("started_at", previous.get("started_at", now))
            record["completed_at"] = now
            record.pop("error", None)
        elif status == "failed":
            record.setdefault("started_at", previous.get("started_at", now))
            record["error"] = details.get("error", details.get("error_class", "stage failed"))
        state["stages"][name] = record
        self.write(self.state_path, state)

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)


class StageMachine:
    """Durable serial stage driver. Handlers own production semantics and their output checkpoints."""
    def __init__(self, checkpoints: Checkpoints):
        self.checkpoints = checkpoints

    def run(self, handlers: Dict[str, Callable[[], Any]],
            reusable: Optional[Dict[str, Callable[[], bool]]] = None,
            input_identities: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        missing = [name for name in STAGES if name not in handlers]
        if missing:
            raise ValueError("missing stage handlers: " + ", ".join(missing))
        reusable = reusable or {}
        input_identities = input_identities or {}
        outcomes = {}
        state = self.checkpoints.read(self.checkpoints.state_path, {"stages": {}}).get("stages", {})
        for name in STAGES:
            record = state.get(name) or {}
            supplied_identity = input_identities.get(name, {"stage": name})
            input_identity = sha256_json(supplied_identity() if callable(supplied_identity)
                                         else supplied_identity)
            if (record.get("status") == "complete"
                    and record.get("input_identity") == input_identity
                    and reusable.get(name, lambda: False)()):
                outcomes[name] = record.get("result")
                continue
            self.checkpoints.stage(name, "running", input_identity=input_identity)
            try:
                result = handlers[name]()
                # A final output may be large; keep the stage state to identity hashes/paths only.
                self.checkpoints.stage(name, "complete", result=result,
                                       output_identity=sha256_json(result))
                outcomes[name] = result
            except BaseException as exc:
                self.checkpoints.stage(name, "failed", error=f"{type(exc).__name__}: {exc}")
                raise
        return outcomes


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_meta(call: Callable) -> Dict[str, Any]:
    meta = getattr(call, "last_metadata", {})
    if not isinstance(meta, dict):
        return {}
    # Deliberately allow only accounting fields; never persist headers, keys or arbitrary SDK objects.
    allowed = ("model", "input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens",
               "cost_usd", "cost_status", "latency_ms")
    return {k: meta[k] for k in allowed if k in meta and isinstance(meta[k], (str, int, float, type(None)))}


def _latest_ledger_meta(case_id: str, operation: str) -> dict:
    """Read safe usage from the completed router ledger row, never prompt or headers."""
    if not case_id:
        return {}
    from backend.llm import router as R
    rows = (R.get_case_ledger(case_id) or {}).get("rows") or []
    row = next((r for r in reversed(rows) if r.get("operation") == operation), None)
    if not row:
        return {}
    values = {"model": row.get("model"), "input_tokens": row.get("tokens_in"),
              "cached_input_tokens": row.get("tokens_cached"), "output_tokens": row.get("tokens_out"),
              "reasoning_tokens": row.get("tokens_reasoning"), "cost_usd": row.get("cost_usd"),
              "cost_status": row.get("cost_status"),
              "latency_ms": round(float(row.get("seconds") or 0.0) * 1000)}
    return {k: v for k, v in values.items() if isinstance(v, (str, int, float, type(None)))}


def refresh_cost_ledger(checkpoints: Checkpoints) -> dict:
    attempts = list(checkpoints.path("p8", "attempts").glob("*.json")) \
        + list(checkpoints.path("p9", "attempts").glob("*.json"))
    total, unknown = 0.0, 0
    for path in attempts:
        item = checkpoints.read(path) or {}
        if _cost_unknown(item):
            unknown += 1
        else:
            total += float((item.get("metadata") or {})["cost_usd"])
    ledger = {"attempts": len(attempts), "known_cost_usd": round(total, 6),
              "unknown_cost_attempts": unknown, "updated_at": _now()}
    checkpoints.write(checkpoints.path("new-run-cost-ledger.json"), ledger)
    return ledger


def _cost_unknown(item: dict) -> bool:
    """The ONE unknown-cost predicate (refresh_cost_ledger and the acknowledgement read the same rule)."""
    meta = item.get("metadata") or {}
    return bool(item.get("error_class") or meta.get("cost_status") == "unknown"
                or not isinstance(meta.get("cost_usd"), (int, float)))


def unknown_cost_attempts(checkpoints: "Checkpoints") -> Dict[str, dict]:
    """Every saved P8 / P9 attempt of this audit whose cost is unknown, keyed by its audit-relative path."""
    out = {}
    for path in sorted(list(checkpoints.path("p8", "attempts").glob("*.json"))
                       + list(checkpoints.path("p9", "attempts").glob("*.json"))):
        item = checkpoints.read(path) or {}
        if _cost_unknown(item):
            out[path.relative_to(checkpoints.root).as_posix()] = item
    return out


# ── Historical unknown-cost ACKNOWLEDGEMENT (validation runner only) ─────────────────────────────────────────
# H3 stays true: an attempt without usage is cost unknown, never $0, and refresh_cost_ledger counts it as such.
# An acknowledgement names ONE historical unknown attempt of THIS audit that the provider REFUSED before generation
# (HTTP 400, no usage, empty reply) and lets exactly ONE later policy_mapping transport past the guard's
# unknown-cost stop. It is bound to every immutable fact the audit holds for that attempt and is re-verified
# from those facts on every read: a changed fact, another audit / case / operation / provider request, another
# unknown attempt or any NEW unknown attempt keeps (or restores) the stop. Written once (exclusive create),
# consumed once (exclusive create), never rewritten. Creating one is an operator decision (--acknowledge-unknown).
ACK_OPERATION = "policy_mapping"
ACK_HTTP_STATUS = 400
_ACK_DIR = "acknowledgements"


def _ack_paths(checkpoints: "Checkpoints", request_identity: str) -> Tuple[Path, Path]:
    if not re.fullmatch(r"[0-9a-f]{64}", str(request_identity or "")):
        raise ValueError("request identity must be a sha256 hex digest")
    d = checkpoints.path(_ACK_DIR)
    return d / (request_identity + ".ack.json"), d / (request_identity + ".consumed.json")


def ack_binding(checkpoints: "Checkpoints", case_id: str, request_identity: str, provider_request_id: str,
                evidence: str) -> dict:
    """Every immutable fact of ONE refused historical P9 attempt, read from the audit (the caller only names
    which). Raises ValueError unless the facts are exactly a pre-generation HTTP 400 refusal of THIS case's
    policy_mapping with no usage, recorded once in the attempt checkpoint, the saved failure text and the ledger."""
    from backend.llm import router as R
    root = checkpoints.root.resolve()
    _ack_paths(checkpoints, request_identity)
    rel = "p9/attempts/%s.json" % request_identity
    attempt_path = checkpoints.path("p9", "attempts", request_identity + ".json")
    if not attempt_path.is_file():
        raise ValueError("no saved P9 attempt with that request identity in this audit")
    attempt_raw = attempt_path.read_bytes()
    attempt = json.loads(attempt_raw.decode("utf-8"))
    meta = attempt.get("metadata") or {}
    if (attempt.get("request_identity") != request_identity or not _cost_unknown(attempt)
            or meta.get("cost_usd") is not None or attempt.get("raw_reply") != ""
            or attempt.get("complete") is not False
            or any(meta.get(k) is not None for k in ("input_tokens", "output_tokens", "cached_input_tokens"))):
        raise ValueError("the attempt is not an unknown-cost, usage-free, empty-reply refusal")
    if rel not in unknown_cost_attempts(checkpoints):
        raise ValueError("the attempt is not one of this audit's unknown-cost attempts")
    ev_path = (root / str(evidence or "")).resolve()
    if root not in ev_path.parents or not ev_path.is_file():
        raise ValueError("the failure evidence must be a file inside this audit")
    ev_raw = ev_path.read_bytes()
    ev_text = ev_raw.decode("utf-8", "replace")
    ids = set(re.findall(r'"request_id"\s*:\s*"(req_[A-Za-z0-9]+)"', ev_text))
    if not provider_request_id or ids != {provider_request_id} \
            or not re.search(r"\b%d Bad Request\b" % ACK_HTTP_STATUS, ev_text):
        raise ValueError("the evidence does not record exactly this provider request id with HTTP %d"
                         % ACK_HTTP_STATUS)
    events = checkpoints.read(checkpoints.path("events.json"), []) or []
    at = str(attempt.get("timestamp") or "")
    firsts = [e for e in events if e.get("event") == "FIRST_TRANSPORT" and e.get("operation") == ACK_OPERATION
              and at and str(e.get("at") or "") <= at]
    if not firsts:
        raise ValueError("no policy_mapping transport event precedes the attempt")
    run = firsts[-1]
    lo, hi = datetime.fromisoformat(run["at"]).timestamp(), datetime.fromisoformat(at).timestamp()
    rows = (R.get_case_ledger(case_id) or {}).get("rows") or []
    hits = [r for r in rows if r.get("case") == case_id and r.get("operation") == ACK_OPERATION
            and r.get("http_status") == ACK_HTTP_STATUS and r.get("cost_status") == "unknown"
            and r.get("cost_usd") is None and lo <= float(r.get("ts") or 0) <= hi]
    if len(hits) != 1:
        raise ValueError("expected ONE HTTP %d unknown-cost policy_mapping ledger row for the attempt, found %d"
                         % (ACK_HTTP_STATUS, len(hits)))
    return {"audit_dir": str(root), "case": case_id, "operation": ACK_OPERATION, "run_id": run.get("run_id"),
            "request_identity": request_identity, "attempt": rel, "attempt_sha256": sha256_bytes(attempt_raw),
            "request_hash": attempt.get("request_hash"), "cache_key": attempt.get("cache_key"),
            "mapping_version": attempt.get("mapping_version"), "engine_suffix": attempt.get("engine_suffix"),
            "policy_sha256": attempt.get("policy_sha256"), "claim_sha256": attempt.get("claim_sha256"),
            "claim_grounding_sha256": attempt.get("claim_grounding_sha256"),
            "http_status": ACK_HTTP_STATUS, "provider_request_id": provider_request_id,
            "evidence": ev_path.relative_to(root).as_posix(), "evidence_sha256": sha256_bytes(ev_raw),
            "ledger_row_sha256": sha256_json(hits[0]), "ledger_row_ts": hits[0].get("ts")}


def write_unknown_ack(checkpoints: "Checkpoints", case_id: str, request_identity: str, provider_request_id: str,
                      evidence: str, authorized_by: str) -> Path:
    """Create the acknowledgement ONCE (exclusive create; an existing one is never rewritten). No provider call."""
    if not str(authorized_by or "").strip():
        raise ValueError("an acknowledgement needs the authorizing operator")
    binding = ack_binding(checkpoints, case_id, request_identity, provider_request_id, evidence)
    ack, _consumed = _ack_paths(checkpoints, request_identity)
    ack.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"binding": binding, "binding_sha256": sha256_json(binding), "authorized_by": authorized_by,
                       "allows": {"operation": ACK_OPERATION, "transports": 1}, "created_at": _now()},
                      ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    with open(ack, "xb") as f:
        f.write(body)
        f.flush()
        os.fsync(f.fileno())
    return ack


def acknowledged_unknown(checkpoints: "Checkpoints", case_id: str, operation: str) -> Dict[str, str]:
    """-> {audit-relative attempt path: request identity} of the VALID, UNCONSUMED acknowledgements that may excuse
    their historical unknown attempt for ONE `operation` transport. Only policy_mapping is ever excusable."""
    out: Dict[str, str] = {}
    if operation != ACK_OPERATION:
        return out
    for ack in sorted(checkpoints.path(_ACK_DIR).glob("*.ack.json")):
        rid = ack.name[:-len(".ack.json")]
        try:
            _a, consumed = _ack_paths(checkpoints, rid)
            if consumed.exists():
                continue
            saved = json.loads(ack.read_text(encoding="utf-8"))
            b = saved.get("binding") or {}
            current = ack_binding(checkpoints, case_id, rid, b.get("provider_request_id"), b.get("evidence"))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
        if b == current and saved.get("binding_sha256") == sha256_json(current):
            out[current["attempt"]] = rid
    return out


def consume_unknown_ack(checkpoints: "Checkpoints", request_identity: str, run_id: str, operation: str) -> None:
    """Mark the acknowledgement used, BEFORE the one transport it allows (exclusive create: never twice)."""
    if operation != ACK_OPERATION:
        raise ProviderGuardStop("an acknowledgement never authorizes %s" % operation)
    _ack, consumed = _ack_paths(checkpoints, request_identity)
    try:
        with open(consumed, "xb") as f:
            f.write(json.dumps({"request_identity": request_identity, "run_id": run_id, "operation": operation,
                                "consumed_at": _now()}, sort_keys=True).encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
    except FileExistsError:
        raise ProviderGuardStop("the unknown-cost acknowledgement was already used")


def p8_read(checkpoints: Checkpoints, doc_id: str, pages: list, call: Callable,
            *, replay_only: bool = False, installed: Optional[dict] = None, case_id: str = "",
            fault_hook: Optional[Callable[..., None]] = None, **read_options: Any):
    """Call production read_document with immediate raw-response persistence and native reuse/replay."""
    from backend.policy_engine import extract as EX
    from backend.rag.derived_version import ENGINE_V2_SUFFIX
    source_hash = sha256_json(pages)
    layout = read_options.get("layout") or EX.layout_for(doc_id, pages)
    role = EX.route(layout).get("role")
    native_path = checkpoints.path("p8", sha256_json(doc_id)[:16] + ".native.json")
    native = checkpoints.read(native_path)
    candidates = [installed, native]
    for candidate in candidates:
        if (isinstance(candidate, dict) and candidate.get("source_sha256") == source_hash
            and candidate.get("document_role") == role
            and candidate.get("reader_version") == EX.EXTRACT_VERSION
            and candidate.get("engine_suffix") == ENGINE_V2_SUFFIX
            and candidate.get("window_contract") == WINDOW_CONTRACT_VERSION):
            payload = candidate.get("payload")
            try:
                loaded = EX.DocumentRead.from_dict(payload)
                if loaded.doc_id == doc_id and not loaded.incomplete_units and loaded.policy is not None:
                    return loaded
            except Exception:
                pass

    attempt_dir = checkpoints.path("p8", "attempts")
    attempt_dir.mkdir(parents=True, exist_ok=True)

    def durable_call(prompt: str, prefix: str, max_tokens: int) -> Tuple[str, bool]:
        prompt_hash = sha256_bytes(prompt.encode("utf-8"))
        key = _p8_key(doc_id, source_hash, role, prompt_hash)
        attempt_path = attempt_dir / (key + ".json")
        old = checkpoints.read(attempt_path)
        # Any saved attempt of this exact request is replayed as it was (an incomplete one stays incomplete,
        # so the reader decomposes exactly as before): an identical request is never sent twice.
        if _p8_raw_ok(old, request_hash=prompt_hash, source_hash=source_hash, role=role, require_complete=False):
            return old["raw_reply"], old.get("complete") is True
        if replay_only:
            raise RuntimeError("no exact complete P8 response checkpoint for request")
        call_error = None
        try:
            raw, complete = call(prompt, prefix, max_tokens)
        except Exception as exc:
            raw, complete, call_error = "", False, type(exc).__name__
        # This write is deliberately the first operation after provider return.
        saved_attempt = {"request_identity": key, "doc_id": doc_id,
            "requested_unit_ids": _requested_units(prompt), "request_hash": prompt_hash,
            "source_sha256": source_hash, "reader_version": EX.EXTRACT_VERSION,
            "document_role": role,
            "engine_suffix": ENGINE_V2_SUFFIX,
            "window_contract": WINDOW_CONTRACT_VERSION, "complete": bool(complete),
            "raw_reply": raw, "metadata": _safe_meta(call), "timestamp": _now()}
        if call_error:
            saved_attempt["error_class"] = call_error
        checkpoints.write(attempt_path, saved_attempt)  # raw response is durable first
        if fault_hook:
            fault_hook("p8_raw_saved", document=doc_id, request_identity=key,
                       requested_unit_ids=saved_attempt["requested_unit_ids"])
        ledger_meta = _latest_ledger_meta(case_id, EX.READ_OP)
        if ledger_meta:
            saved_attempt["metadata"] = {**saved_attempt["metadata"], **ledger_meta}
            checkpoints.write(attempt_path, saved_attempt)
        refresh_cost_ledger(checkpoints)
        return raw, bool(complete)

    read_options["layout"] = layout
    read = EX.read_document(doc_id, pages, durable_call, **read_options)
    if fault_hook:
        fault_hook("p8_all_raw_before_native", document=doc_id)
    payload = read.to_dict()  # first operation after production read returns
    checkpoints.write(native_path, {"source_sha256": source_hash, "document_role": role,
        "reader_version": payload["version"],
        "engine_suffix": ENGINE_V2_SUFFIX,
        "window_contract": WINDOW_CONTRACT_VERSION, "payload": payload, "saved_at": _now()})
    if fault_hook:
        fault_hook("p8_native_saved", document=doc_id)
    reloaded = EX.DocumentRead.from_dict(checkpoints.read(native_path)["payload"])
    return reloaded


def _requested_units(prompt: str) -> list:
    import re
    match = re.search(r"read it to the end\): ([^\n]+)", prompt)
    return [x.strip() for x in match.group(1).split(",")] if match else []


def p9_map(checkpoints: Checkpoints, policy: Any, claim: Any, pages: Any, call: Callable,
           *, case_id: str = "", fault_hook: Optional[Callable[..., None]] = None):
    """Strict P9 raw-call checkpoint then strict offline parsing / MappingResult persistence."""
    from backend.policy_engine import mapping as MP
    from backend.rag.derived_version import ENGINE_V2_SUFFIX
    grounding = MP.ground_claim(claim, pages)
    key = MP.cache_key(policy, claim, grounding)
    policy_hash, claim_hash = sha256_json(policy.to_dict()), sha256_json(claim.to_dict())
    grounding_hash = sha256_json({k: v.to_dict() for k, v in sorted(grounding.items())})
    saved_path = checkpoints.path("p9", key + ".mapping.json")
    saved = checkpoints.read(saved_path)
    if (saved and saved.get("cache_key") == key and saved.get("mapping_version") == MP.MAPPING_VERSION
            and saved.get("engine_suffix") == ENGINE_V2_SUFFIX
            and saved.get("policy_sha256") == policy_hash and saved.get("claim_sha256") == claim_hash
            and saved.get("claim_grounding_sha256") == grounding_hash
            and saved.get("complete") is True):
        from backend.policy_engine import model as M
        result = M.MappingResult.from_dict(saved["mapping"])
        if (result.status == "complete" and result.cache_key == key
                and result.version == MP.MAPPING_VERSION):
            return result
    raw_dir = checkpoints.path("p9", "attempts")
    raw_dir.mkdir(parents=True, exist_ok=True)

    def durable_call(prompt: str, prefix: str, max_tokens: int):
        prompt_hash = sha256_bytes(prompt.encode("utf-8"))
        rid = _p9_rid(key, prompt_hash)
        raw_path = raw_dir / (rid + ".json")
        old = checkpoints.read(raw_path)
        if _p9_raw_ok(old, request_hash=prompt_hash, key=key, policy_hash=policy_hash,
                      claim_hash=claim_hash, grounding_hash=grounding_hash, require_complete=False):
            return old["raw_reply"], old.get("complete") is True
        call_error = None
        try:
            raw, complete = call(prompt, prefix, max_tokens)
        except Exception as exc:
            raw, complete, call_error = "", False, type(exc).__name__
        saved_attempt = {"request_identity": rid, "cache_key": key,
            "mapping_version": MP.MAPPING_VERSION, "policy_sha256": policy_hash,
            "engine_suffix": ENGINE_V2_SUFFIX,
            "claim_sha256": claim_hash, "claim_grounding_sha256": grounding_hash,
            "request_hash": prompt_hash,
            "raw_reply": raw, "complete": bool(complete), "metadata": _safe_meta(call), "timestamp": _now()}
        if call_error:
            saved_attempt["error_class"] = call_error
        checkpoints.write(raw_path, saved_attempt)  # raw response is durable before strict P9 parsing
        if fault_hook:
            fault_hook("p9_raw_saved", request_identity=rid)
        ledger_meta = _latest_ledger_meta(case_id, "policy_mapping")
        if ledger_meta:
            saved_attempt["metadata"] = {**saved_attempt["metadata"], **ledger_meta}
            checkpoints.write(raw_path, saved_attempt)
        refresh_cost_ledger(checkpoints)
        return raw, bool(complete)

    result = MP.map_policy(policy, claim, grounding, durable_call)
    payload = result.to_dict()
    # MappingResult persistence follows successful strict parser/model validation.
    checkpoints.write(saved_path, {"cache_key": key, "mapping_version": MP.MAPPING_VERSION,
        "engine_suffix": ENGINE_V2_SUFFIX,
        "policy_sha256": policy_hash, "claim_sha256": claim_hash,
        "claim_grounding_sha256": grounding_hash,
        "complete": result.status == "complete", "mapping": payload, "saved_at": _now()})
    if fault_hook:
        fault_hook("p9_mapping_saved", cache_key=key)
    return result


class OutboundGuard:
    """Intercept both the configured router call path and provider functions before transport."""
    def __init__(self, allowed_case: str = "", allowed_operations: Iterable[str] = (),
                 max_cost_usd: float = 0.0, fake: Optional[Callable] = None, *, allow_real: bool = False,
                 initial_spend_usd: float = 0.0, initial_unknown_cost: bool = False,
                 preflight: Optional[Callable[[], bool]] = None,
                 on_transport: Optional[Callable[[str], None]] = None,
                 acknowledgement: Optional[Callable[[str], None]] = None):
        self.preflight = preflight
        # consumes the historical unknown-cost acknowledgement that excused initial_unknown_cost: ONE transport only
        self.acknowledgement = acknowledgement
        self.on_transport = on_transport
        self.allowed_case = allowed_case
        self.allowed_operations = set(allowed_operations)
        self.max_cost_usd = float(max_cost_usd)
        self.fake = fake
        self.allow_real = bool(allow_real)
        self.calls = 0
        self.denied_calls = 0
        self.estimated_cost_usd = float(initial_spend_usd)
        self.unknown_cost = bool(initial_unknown_cost)
        self._initial_spend_usd = float(initial_spend_usd)
        self._restore = []
        self._dispatching = threading.local()
        self._baseline = None

    def _ledger(self):
        from backend.llm import router as R
        ledger = R.get_case_ledger(self.allowed_case)
        total = ledger.get("total") or {}
        return (int(total.get("calls") or 0) + int(total.get("unknown_cost_attempts") or 0),
                int(total.get("unknown_cost_attempts") or 0), float(total.get("cost_usd") or 0.0))

    def _refresh_ledger(self):
        if not self.allowed_case:
            return
        rows, unknown, cost = self._ledger()
        if self._baseline is None:
            self._baseline = (rows, unknown, cost)
        b_rows, b_unknown, b_cost = self._baseline
        if unknown > b_unknown:
            self.unknown_cost = True
        self.estimated_cost_usd = max(self.estimated_cost_usd,
                                      self._initial_spend_usd + max(0.0, cost - b_cost))

    def _check(self):
        from backend.llm import router as R
        if getattr(self._dispatching, "inside", False):
            return
        # The P8/P9 durable callback has already checked reusable responses before this boundary.
        self._refresh_ledger()
        if self.preflight is not None and not self.preflight():
            raise ProviderGuardStop("provider guard: the pre-network summary is not complete")
        if self.unknown_cost:
            raise ProviderGuardStop("provider guard stopped after an attempt with unknown cost")
        if self.estimated_cost_usd >= self.max_cost_usd:
            raise ProviderGuardStop("provider guard cost cap reached before outbound")
        case = str(getattr(R._call_state, "case_id", "") or "")
        op = str(getattr(R._call_state, "op", "") or "")
        if op not in self.allowed_operations:
            raise ProviderGuardStop("provider guard rejected operation before outbound")
        if self.allowed_case and case != self.allowed_case:
            raise ProviderGuardStop("provider guard rejected wrong case before outbound")
        return op

    def _invoke(self, original: Callable, args: tuple, kwargs: dict, *, strip_self: bool = False):
        if getattr(self._dispatching, "inside", False):
            return original(*args, **kwargs)
        try:
            op = self._check()
        except BaseException:
            self.denied_calls += 1
            raise
        if not self.allow_real and self.fake is None:
            self.denied_calls += 1
            raise ProviderGuardStop("provider guard has no injected transport and real transport is disabled")
        if self.acknowledgement is None:
            return self._transport(op, original, args, kwargs, strip_self)
        consume, self.acknowledgement = self.acknowledgement, None
        try:
            consume(op)
        except BaseException:
            self.denied_calls += 1
            self.unknown_cost = True
            raise
        try:
            return self._transport(op, original, args, kwargs, strip_self)
        finally:
            self.unknown_cost = True    # the excused historical attempt is unknown again for every LATER transport

    def _transport(self, op, original: Callable, args: tuple, kwargs: dict, strip_self: bool):
        from backend.llm import router as R
        if self.on_transport is not None:
            self.on_transport(op)
        if self.fake is not None:
            fargs = args[1:] if strip_self else args
            result = self.fake(*fargs, **kwargs)
            if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], bool):
                result, complete = result
                R._set_truncated(not complete)
            cost = _safe_meta(self.fake).get("cost_usd")
            if isinstance(cost, (int, float)) and cost >= 0:
                self.estimated_cost_usd += float(cost)
            else:
                self.unknown_cost = True
            self.calls += 1
            return result
        self.calls += 1
        self._dispatching.inside = True
        try:
            return original(*args, **kwargs)
        finally:
            self._dispatching.inside = False
            self._refresh_ledger()

    @contextmanager
    def installed(self):
        from backend.llm import router as R
        if self.allowed_case:
            self._baseline = self._ledger()
        names = ("_cloud_complete", "_openai_complete", "_claude_complete")
        originals = {n: getattr(R, n) for n in names if callable(getattr(R, n, None))}
        router_cls = R.LLMRouter
        method_names = ("cached_complete", "complete", "chat")
        methods = {n: getattr(router_cls, n) for n in method_names if callable(getattr(router_cls, n, None))}
        def wrap(fn, strip_self=False):
            def guarded(*args, **kwargs):
                return self._invoke(fn, args, kwargs, strip_self=strip_self)
            return guarded
        try:
            for n in originals:
                setattr(R, n, wrap(originals[n]))
            for n in methods:
                setattr(router_cls, n, wrap(methods[n], strip_self=True))
            yield self
        finally:
            for n, fn in originals.items():
                setattr(R, n, fn)
            for n, fn in methods.items():
                setattr(router_cls, n, fn)


def router_completion_call(router: Any, case_id: str, operation: str) -> Callable:
    """Build the production `call_with_completion` seam used by P8/P9."""
    from backend.llm import router as R
    if operation not in ("policy_read", "policy_mapping"):
        raise ValueError("unsupported semantic provider operation")
    if operation == "policy_mapping":
        # the ONE production P9 call (the prefetch's): classify tier + the mapping's structured output (A86)
        from backend.rag.report_prefetch import _mapping_call
        return _mapping_call(router, case_id)
    def invoke(prompt: str, prefix: str, max_tokens: int):
        task = "deep" if operation == "policy_read" else "classify"
        with R.case_scope(case_id, operation):
            outcome = R.call_with_completion(router, "cached_complete", prompt,
                cache_context=prefix, task=task, max_tokens=max_tokens)
        return outcome.text, outcome.complete
    return invoke


def build_dry_run_summary(case_id: str, checkpoints: Checkpoints, *, max_new_cost_usd: float,
                          engine: str = "v2", allowed_operations: Iterable[str] = ("policy_read", "policy_mapping"),
                          save_as: str = "precheck-summary.json", report_type: Optional[str] = None,
                          department: Optional[str] = None, through_report: bool = False) -> dict:
    """Read cached repository/page text only; compute reusable P8/P9 work before considering transport."""
    from backend.policy_engine import adapter as AD
    from backend.policy_engine import extract as EX
    from backend.policy_engine import mapping as MP
    from backend.rag import doc_repo as DR
    from backend.rag.derived_version import ENGINE_V2_SUFFIX
    from backend.rag.ingestion import session_upload_dir
    repo = DR.load_repo(case_id)
    if not isinstance(repo, dict):
        raise RuntimeError("case doc_repo is absent or unreadable")
    folder = session_upload_dir(case_id)
    names = sorted(repo.get("doc_types") or repo.get("documents") or {})
    stored = AD.stored_pages(folder, names)
    claim_names = set(AD.claim_documents(repo))
    # the same claim-side pages P9_MAPPING grounds against, or the mapping key never matches
    claim_pages = {n: EX.read_pages(stored.get(n) or []) for n in sorted(claim_names)}
    docs = []
    policy_pages, routes = {}, {}
    p8_needed = 0
    p8_raw_total = 0
    sources = {}
    atomic_all = []
    for name in names:
        dtype = str((repo.get("doc_types") or {}).get(name)
                    or ((repo.get("documents") or {}).get(name) or {}).get("doc_type") or "").upper()
        if dtype not in ("POLICY", "ENDORSEMENT") or name in claim_names:
            continue
        pages = EX.read_pages(stored.get(name) or [])
        if not pages:
            raise RuntimeError("policy-side document has no stored page text: " + name)
        policy_pages[name] = pages
        layout = EX.layout_for(name, pages)
        rt = EX.route(layout)
        routes[name] = rt
        if not rt.get("read"):
            docs.append({"document": name, "role": rt.get("role"), "read": False, "windows": []})
            continue
        parts = EX.parts_for(layout)
        parts, atomic = EX.requestable_parts(layout, parts, EX.WINDOW_CHARS[rt["mode"]])
        wins = EX.windows_for(parts, EX.WINDOW_CHARS[rt["mode"]],
            EX.WINDOW_PARTS[rt["mode"]], EX.WINDOW_TABLE_ROWS[rt["mode"]])
        source_hash = sha256_json(pages)
        file_path = Path(folder) / name
        file_hash = sha256_bytes(file_path.read_bytes()) if file_path.is_file() else None
        sources[name] = {"file_sha256": file_hash, "page_text_sha256": source_hash}
        entry = (repo.get("documents") or {}).get(name) or {}
        current_installed = installed_native_current(entry, pages)
        native_checkpoint = checkpoints.read(checkpoints.path("p8", sha256_json(name)[:16] + ".native.json"))
        current_checkpoint = bool(native_checkpoint and native_checkpoint.get("source_sha256") == source_hash
            and native_checkpoint.get("reader_version") == EX.EXTRACT_VERSION
            and native_checkpoint.get("document_role") == rt.get("role")
            and native_checkpoint.get("engine_suffix") == ENGINE_V2_SUFFIX
            and native_checkpoint.get("window_contract") == WINDOW_CONTRACT_VERSION
            and EX.native_valid(native_checkpoint.get("payload"))
            and not (native_checkpoint.get("payload") or {}).get("incomplete_units"))
        windows = []
        raw_usable = 0
        for win in wins:
            prompt = EX.build_prompt(rt["role"], rt.get("subrole"), rt["mode"], win)
            request_hash = sha256_bytes(prompt.encode("utf-8"))
            key = _p8_key(name, source_hash, rt.get("role"), request_hash)
            attempt = checkpoints.read(checkpoints.path("p8", "attempts", key + ".json"))
            raw_ok = bool(_p8_raw_ok(attempt, request_hash=request_hash, source_hash=source_hash,
                                     role=rt.get("role"))
                          and attempt.get("requested_unit_ids") == [p.pid for p in win])
            raw_usable += int(raw_ok)
            windows.append({"chars": sum(len(p.text) for p in win), "part_ids": [p.pid for p in win],
                "part_count": len(win), "pages": sorted({pg for p in win for pg in p.unit.pages}),
                "table_rows": sum(p.table_rows for p in win), "raw_reply_reusable": raw_ok})
        if atomic: atomic_all.extend({"document": name, **x} for x in atomic)
        usable = current_installed or current_checkpoint
        p8_raw_total += raw_usable
        p8_needed += 0 if usable else len(wins) - raw_usable
        docs.append({"document": name, "role": rt.get("role"), "read": True,
            "source_sha256": source_hash, "installed_native_reusable": bool(current_installed),
            "audit_native_reusable": current_checkpoint, "usable_raw_responses": raw_usable,
            "windows": windows, "oversized_atomic_units": atomic})
    read_docs = [d for d in docs if d.get("read")]
    p9 = {"mapping_reusable": False, "raw_replayable": 0, "requests_total": None,
          "estimated_new_policy_mapping_calls": None,
          "state": "not computable before every policy-side native read is reusable (requires P8 output)"}
    if all(d["installed_native_reusable"] or d["audit_native_reusable"] for d in read_docs):
        try:
            from backend.policy_engine import model as M
            api = {}
            api_path = Path(folder) / "_api_fields.json"
            if api_path.is_file(): api = (json.loads(api_path.read_text(encoding="utf-8")) or {}).get("raw_summary") or {}
            claim = AD.claim_from_repo(repo, api)
            conversion_repo = json.loads(json.dumps(repo))
            for item in read_docs:
                name = item["document"]
                entry = conversion_repo.setdefault("documents", {}).setdefault(name, {})
                if not item["installed_native_reusable"]:
                    cp_native = checkpoints.read(checkpoints.path("p8", sha256_json(name)[:16] + ".native.json"))
                    entry["policy_read"] = cp_native["payload"]
                entry["policy_route"] = routes[name]
            conv = EX.build_conversion(conversion_repo, policy_pages, claim.loss_date)
            grounding = MP.ground_claim(claim, claim_pages)
            mapping_key = MP.cache_key(conv.policy, claim, grounding)
            policy_hash, claim_hash = sha256_json(conv.policy.to_dict()), sha256_json(claim.to_dict())
            grounding_hash = sha256_json({k: v.to_dict() for k, v in sorted(grounding.items())})
            for candidate in (repo.get("_policy_mapping"),
                    checkpoints.read(checkpoints.path("p9", mapping_key + ".mapping.json"))):
                if not candidate: continue
                blob = candidate.get("mapping") if "mapping" in candidate else candidate
                try: result = M.MappingResult.from_dict(blob)
                except Exception: continue
                if (result.status == "complete" and result.version == MP.MAPPING_VERSION
                        and result.cache_key == mapping_key
                        and candidate.get("mapping_version", result.version) == MP.MAPPING_VERSION
                        and candidate.get("engine_suffix", ENGINE_V2_SUFFIX) == ENGINE_V2_SUFFIX
                        and candidate.get("policy_sha256", policy_hash) == policy_hash
                        and candidate.get("claim_sha256", claim_hash) == claim_hash
                        and candidate.get("claim_grounding_sha256", grounding_hash) == grounding_hash):
                    p9["mapping_reusable"] = True
                    break
            batches = list(MP.batches(MP.policy_records(conv.policy), MP.BATCH_MAX, MP.BATCH_CHARS))
            total = raw = 0
            for eid, _cm, _up in MP.event_views(claim):
                for batch in batches:
                    total += 1
                    request_hash = sha256_bytes(MP.prompt_for(eid, batch).encode("utf-8"))
                    old = checkpoints.read(checkpoints.path("p9", "attempts",
                                                            _p9_rid(mapping_key, request_hash) + ".json"))
                    raw += int(_p9_raw_ok(old, request_hash=request_hash, key=mapping_key,
                                          policy_hash=policy_hash, claim_hash=claim_hash,
                                          grounding_hash=grounding_hash))
            p9.update({"raw_replayable": raw, "requests_total": total, "mapping_key": mapping_key,
                       "estimated_new_policy_mapping_calls": 0 if p9["mapping_reusable"] else total - raw,
                       "state": "computed from reusable native reads"})
        except Exception as exc:
            p9["state"] = "not computable: " + type(exc).__name__
    ledger = refresh_cost_ledger(checkpoints)
    summary = {"repository_head": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
            capture_output=True, text=True, check=True).stdout.strip(),
        "git_clean": not bool(subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
            capture_output=True, text=True, check=True).stdout.strip()),
        "case": case_id, "source_hashes": sources, "engine": engine,
        "extract_version": EX.EXTRACT_VERSION, "mapping_version": MP.MAPPING_VERSION,
        "engine_suffix": ENGINE_V2_SUFFIX, "policy_side_documents": docs,
        "deterministic_p8_windows": {d["document"]: len(d["windows"]) for d in read_docs},
        "oversized_atomic_units": atomic_all,
        "installed_reusable_native_reads": [d["document"] for d in read_docs if d["installed_native_reusable"]],
        "audit_reusable_native_reads": [d["document"] for d in read_docs if d["audit_native_reusable"]],
        "replayable_raw_response_checkpoints": {"policy_read": p8_raw_total,
                                                "policy_mapping": p9["raw_replayable"]},
        "p9_checkpoint_state": p9, "p9_reusable": p9["mapping_reusable"],
        "estimated_new_policy_read_attempts": p8_needed,
        "estimated_new_policy_mapping_calls": p9["estimated_new_policy_mapping_calls"],
        "new_run_spend_usd": ledger["known_cost_usd"],
        "unknown_cost_attempts": ledger["unknown_cost_attempts"],
        "acknowledged_unknown_cost_attempts": sorted(acknowledged_unknown(checkpoints, case_id, ACK_OPERATION)),
        "hard_cost_cap_usd": max_new_cost_usd,
        "allowed_operations": sorted(set(allowed_operations)),
        "report_provider_block": {"enforced": True, "allowed_operations_during_report": []}}
    profile = resolve_report_profile(case_id, report_type, department)
    readiness = report_readiness(case_id, profile)
    summary.update({"through_report": bool(through_report), "report_profile": profile,
                    "report_readiness": {**readiness, "message": "" if readiness["ready"]
                                         else readiness_message(profile, readiness)}})
    checkpoints.write(checkpoints.path(save_as), summary)
    return summary


SEMANTIC_OPERATIONS = ("policy_read", "policy_mapping")


def run_production(case_id, audit_dir, *, engine='v2', max_cost_usd=0.0, through_report=False, authorized=False,
                   run_real=False, fake_transport=None, provider_transport=None, fault_hook=None,
                   allowed_operations=SEMANTIC_OPERATIONS, report_type=None, department=None, out=print):
    """The resumable production route. `provider_transport` replaces ONLY the provider transport behind the
    outbound guard (the production router seam runs unchanged); `fake_transport` replaces the P8/P9 call
    itself (the offline crash matrix). Neither is ever set by a real run."""
    if not run_real or authorized not in (True, case_id):
        raise ValueError("run_production requires run_real and an authorization for this case")
    if engine != 'v2':
        raise ValueError("run_production requires engine='v2'")
    if through_report and str(report_type or "").upper() not in REPORT_TYPES:
        raise ValueError("a through-report run requires an explicit report_type (ILA / FSR)")
    allowed_operations = set(allowed_operations)
    if not allowed_operations or allowed_operations - set(SEMANTIC_OPERATIONS):
        raise ValueError("allowed operations must be a non-empty subset of " + ", ".join(SEMANTIC_OPERATIONS))
    os.environ['POLICY_ENGINE'] = 'v2'

    import uuid
    from backend.policy_engine import extract as EX
    from backend.policy_engine import mapping as MP
    from backend.policy_engine import model as M
    from backend.policy_engine import derive as DV
    from backend.policy_engine import adapter as AD
    from backend.rag import doc_repo as DR
    from backend.rag.derived_version import ENGINE_V2_SUFFIX
    from backend.rag.ingestion import session_upload_dir, IngestionPipeline
    from backend.llm import router as R
    from backend.api import report as Report

    cp = Checkpoints(audit_dir)
    machine = StageMachine(cp)
    run_id = uuid.uuid4().hex
    # the saved production report profile (department / sub_type) + the explicit report type
    profile = resolve_report_profile(case_id, report_type, department)

    def case_department(repo):
        """The saved report profile's department; the repo marker only where no profile is saved."""
        if profile.get("department"):
            return profile["department"]
        return "Fire" if repo.get("_profile") == "fire" else "Engineering"
    record_event(cp, run_id, "RUN_START", case=case_id)
    first_transport = [False]

    def fault(tag, **details):
        if fault_hook:
            fault_hook(tag, **details)

    def summary_complete() -> bool:
        return "SUMMARY_COMPLETE" in run_events(cp, run_id)

    def transport_event(op):
        """Runs at the transport boundary, before the transport itself."""
        if not summary_complete():
            raise ProviderGuardStop("provider transport before the pre-network summary")
        if not first_transport[0]:
            first_transport[0] = True
            record_event(cp, run_id, "FIRST_TRANSPORT", operation=op)

    def stage_call(op):
        if fake_transport is not None:
            def call(prompt, prefix, max_tokens):
                transport_event(op)
                return fake_transport(prompt, prefix, max_tokens)
            call.last_metadata = getattr(fake_transport, "last_metadata", {})
            return call
        call = router_completion_call(R.get_router(), case_id, op)
        if provider_transport is not None:
            call.last_metadata = getattr(provider_transport, "last_metadata", {})
        return call

    def stage_guard(op):
        ledger = refresh_cost_ledger(cp)
        # the ledger stays truthful (unknown stays unknown); only exact, valid, unconsumed acknowledgements of
        # EVERY historical unknown attempt excuse them, for ONE transport of the one excusable operation
        unknown = set(unknown_cost_attempts(cp))
        acked = acknowledged_unknown(cp, case_id, op) if op in allowed_operations else {}
        excused = bool(unknown) and unknown <= set(acked)
        rids = sorted({acked[p] for p in unknown}) if excused else []

        def consume(operation):
            for rid in rids:
                consume_unknown_ack(cp, rid, run_id, operation)
            record_event(cp, run_id, "UNKNOWN_COST_ACK_CONSUMED", operation=operation, request_identities=rids)
        return OutboundGuard(allowed_case=case_id, allowed_operations={op} & allowed_operations,
                             max_cost_usd=max_cost_usd, fake=provider_transport,
                             allow_real=fake_transport is None and provider_transport is None,
                             initial_spend_usd=ledger["known_cost_usd"],
                             initial_unknown_cost=ledger["unknown_cost_attempts"] > 0 and not excused,
                             preflight=summary_complete, on_transport=transport_event,
                             acknowledgement=consume if excused else None)

    def report_guard():
        return OutboundGuard(allowed_case=case_id, allowed_operations=(), max_cost_usd=0.0, allow_real=False)

    def stages():
        return cp.read(cp.state_path)["stages"]

    def api_fields():
        api_path = Path(session_upload_dir(case_id)) / "_api_fields.json"
        if api_path.is_file():
            return (json.loads(api_path.read_text(encoding="utf-8")) or {}).get("raw_summary") or {}
        return {}

    def policy_side(repo):
        names = sorted(repo.get("doc_types") or repo.get("documents") or {})
        stored = AD.stored_pages(session_upload_dir(case_id), names)
        claim_names = set(AD.claim_documents(repo))
        policy_pages = {}
        for name in names:
            dtype = str((repo.get("doc_types") or {}).get(name)
                        or ((repo.get("documents") or {}).get(name) or {}).get("doc_type") or "").upper()
            if dtype in ("POLICY", "ENDORSEMENT") and name not in claim_names:
                policy_pages[name] = EX.read_pages(stored.get(name) or [])
        claim_pages = {n: EX.read_pages(stored.get(n) or []) for n in sorted(claim_names)}
        return policy_pages, claim_pages

    def with_reads(repo, policy_pages):
        for name, payload in stages()["P8_POLICY_DOCS"]["result"].items():
            repo.setdefault("documents", {}).setdefault(name, {})["policy_read"] = payload
            repo["documents"][name]["policy_route"] = EX.route(EX.layout_for(name, policy_pages[name]))
        return repo

    def meta_path():
        return Path(IngestionPipeline(case_id).meta_path)

    def current_report_identity():
        st = stages()
        derive = st["DERIVE_PROJECT"]["result"]
        meta = meta_path()
        case_state = sha256_json({"doc_repo": sha256_bytes(Path(DR._repo_path(case_id)).read_bytes()),
                                  "ingestion_meta": sha256_bytes(meta.read_bytes()) if meta.is_file() else None})
        return report_identity(case_state, derive["report_fields"], derive["derivation"],
                               st["P9_MAPPING"]["result"], engine, profile)

    def do_precheck():
        summary = build_dry_run_summary(case_id, cp, max_new_cost_usd=max_cost_usd, engine=engine,
                                        allowed_operations=allowed_operations, report_type=report_type,
                                        department=department, through_report=through_report)
        out(json.dumps({"pre_network_summary": summary}, indent=2, ensure_ascii=False))
        record_event(cp, run_id, "SUMMARY_COMPLETE")
        if summary.get("oversized_atomic_units"):
            raise ValueError("oversized atomic units detected")
        # A report that cannot render from saved state would stop AFTER paid P8 / P9: stop here instead.
        if through_report and not summary["report_readiness"]["ready"]:
            raise ReportNotReady(summary["report_readiness"]["message"])
        return summary

    def do_p8_docs():
        repo = DR.load_repo(case_id)
        policy_pages, _claim_pages = policy_side(repo)
        call_fn = stage_call(EX.READ_OP)
        guard = stage_guard(EX.READ_OP)
        # Schedule first, then endorsements/annexures in stable name order.  A
        # later endorsement failure must never make a completed schedule paid
        # call eligible for repetition.
        routed = sorted((0 if EX.route(EX.layout_for(name, pages)).get("role") == "schedule" else 1, name, pages)
                        for name, pages in policy_pages.items())
        results = {}
        with guard.installed():
            for _order, name, pages in routed:
                layout = EX.layout_for(name, pages)
                rt = EX.route(layout)
                if not rt.get("read"):
                    continue
                entry = (repo.get("documents") or {}).get(name) or {}
                installed = None
                if installed_native_current(entry, pages):
                    installed = {"source_sha256": sha256_json(pages), "document_role": rt.get("role"),
                                 "reader_version": entry["policy_read"].get("version"),
                                 "engine_suffix": ENGINE_V2_SUFFIX, "window_contract": WINDOW_CONTRACT_VERSION,
                                 "payload": entry["policy_read"]}
                read_res = p8_read(cp, name, pages, call_fn, replay_only=False, installed=installed,
                                   case_id=case_id, fault_hook=fault_hook, layout=layout)
                results[name] = read_res.to_dict()
                fault("p8_document_complete", document=name)
            fault("p8_all_documents_complete")
        return results

    def do_p8_conversion():
        repo = DR.load_repo(case_id)
        policy_pages, _claim_pages = policy_side(repo)
        repo = with_reads(repo, policy_pages)
        claim = AD.claim_from_repo(repo, api_fields())
        conv = EX.build_conversion(repo, policy_pages, claim.loss_date)
        return {"policy": conv.policy.to_dict(), "source": conv.source,
                "limitations": list(conv.limitations), "policy_sha256": sha256_json(conv.policy.to_dict())}

    def do_p9_mapping():
        repo = DR.load_repo(case_id)
        _policy_pages, claim_pages = policy_side(repo)
        claim = AD.claim_from_repo(repo, api_fields())
        policy = M.PolicyModel.from_dict(stages()["P8_CONVERSION"]["result"]["policy"])
        call_fn = stage_call("policy_mapping")
        guard = stage_guard("policy_mapping")
        with guard.installed():
            res = p9_map(cp, policy, claim, claim_pages, call_fn, case_id=case_id, fault_hook=fault_hook)
        if res.status != "complete":
            # A88: never derive / install an incomplete mapping as the accepted one; keep it as evidence
            counts = {}
            for r in res.records:
                counts[r.status] = counts.get(r.status, 0) + 1
            cp.write(cp.path("p9", "incomplete-%s.json" % res.cache_key[:16]),
                     {"code": "MAPPING_INCOMPLETE", "mapping_version": res.version, "status": res.status,
                      "cache_key": res.cache_key, "record_status": counts, "installed": False,
                      "batches": [{"batch_id": b.batch_id, "status": b.status, "reason_code": b.reason_code}
                                  for b in res.batches], "at": _now()})
            record_event(cp, run_id, "MAPPING_INCOMPLETE", mapping_version=res.version)
            raise MappingIncomplete("MAPPING_INCOMPLETE: %s mapping %s (%s) — not installed"
                                    % (res.version, res.status, ", ".join("%s %d" % kv for kv in sorted(counts.items()))))
        return res.to_dict()

    def do_derive_project():
        repo = DR.load_repo(case_id)
        policy_pages, _claim_pages = policy_side(repo)
        claim = AD.claim_from_repo(repo, api_fields())
        repo = with_reads(repo, policy_pages)
        conv = EX.build_conversion(repo, policy_pages, claim.loss_date)
        mapping = M.MappingResult.from_dict(stages()["P9_MAPPING"]["result"])
        derivation = DV.derive(conv.policy, claim, mapping)
        fault("derive_project")
        department = case_department(repo)
        fields, notes = AD.to_report_fields(conv, derivation, claim, department)
        return {"derivation": derivation.to_dict(), "report_fields": fields,
                "notes": notes, "conversion_summary": conv.summary()}

    def do_install():
        repo = DR.load_repo(case_id)
        policy_pages, _claim_pages = policy_side(repo)
        st = stages()
        for name, read_dict in st["P8_POLICY_DOCS"]["result"].items():
            entry = repo.setdefault("documents", {}).setdefault(name, {})
            pages = policy_pages[name]
            entry["policy_read"] = read_dict
            entry["policy_route"] = EX.route(EX.layout_for(name, pages))
            entry["src_hash"] = hashlib.md5(" ".join(p["text"] for p in pages).encode("utf-8", "ignore")).hexdigest()
            entry["extraction_profile"] = "runner" + EX.PROFILE_SUFFIX
        repo["_policy_mapping"] = st["P9_MAPPING"]["result"]
        repo["_policy_derivation"] = st["DERIVE_PROJECT"]["result"]["derivation"]
        repo_path = Path(DR._repo_path(case_id))
        # Report generation reads its durable state from ingestion metadata,
        # so install the projection beside the native/mapping repository state.
        # Preserve unrelated profiles and user fields; this transaction owns
        # only the v2 projection keys.
        pipeline = IngestionPipeline(case_id)
        meta = pipeline._load_meta()
        slot = pipeline._prefetch_profile(case_department(repo))
        prefetches = meta.setdefault("report_prefetches", {})
        prefetch = dict(prefetches.get(slot) or {})
        fields = dict(prefetch.get("fields") or {})
        provenance = dict(prefetch.get("field_provenance") or {})
        for key, value in st["DERIVE_PROJECT"]["result"]["report_fields"].items():
            if value is None:
                fields.pop(key, None); provenance.pop(key, None)
            else:
                fields[key] = value; provenance[key] = {"source": "policy_engine_v2"}
        from backend.rag.derived_version import stamp as stamp_derived
        stamp_derived(fields)
        prefetch.update({"department": case_department(repo),
                         "fields": fields, "field_provenance": provenance})
        prefetches[slot] = prefetch
        meta["report_prefetch"] = prefetch
        replacements = {repo_path: json.dumps(repo, indent=2, ensure_ascii=False).encode("utf-8"),
                        Path(pipeline.meta_path): json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8")}
        return install_attempt(audit_dir, replacements)

    def do_cache_proof():
        guard = report_guard()
        with guard.installed():
            summary = build_dry_run_summary(case_id, cp, max_new_cost_usd=max_cost_usd, engine=engine,
                                            allowed_operations=allowed_operations,
                                            save_as="cache-proof-summary.json")
            if summary["estimated_new_policy_read_attempts"] > 0:
                raise RuntimeError("cache proof failed: installed P8 reads are not reusable")
            if summary["estimated_new_policy_mapping_calls"] != 0:
                raise RuntimeError("cache proof failed: the installed P9 mapping is not reusable")
            # Re-enter the strict production P9 checkpoint wrapper with a
            # callback that raises.  A valid mapping must return before that
            # boundary; this proves the route has zero mapping transport calls.
            repo = DR.load_repo(case_id)
            _policy_pages, claim_pages = policy_side(repo)
            claim = AD.claim_from_repo(repo, api_fields())
            policy = M.PolicyModel.from_dict(stages()["P8_CONVERSION"]["result"]["policy"])
            def no_transport(*_a, **_k):
                raise RuntimeError("cache proof attempted P9 transport")
            p9_map(cp, policy, claim, claim_pages, no_transport, case_id=case_id)
        if guard.calls or guard.denied_calls:
            raise RuntimeError("cache proof attempted provider access")
        return {"cache_proof": "passed"}

    def snapshot_current() -> bool:
        snap = cp.read(cp.path("report", "input-snapshot.json"))
        return bool(snap) and snap.get("snapshot_identity") == current_report_identity()["snapshot_identity"]

    def do_report_snap():
        identity = current_report_identity()
        snap_path = write_report_snapshot(cp, stages()["DERIVE_PROJECT"]["result"]["report_fields"], identity)
        fault("report_snapshot_saved")
        return {"snapshot_path": str(snap_path), "snapshot_identity": identity["snapshot_identity"]}

    def render(kind, renderer):
        """One report artifact from the current snapshot; reused only for the same snapshot identity."""
        if not through_report:
            return {"skipped": True}
        identity = current_report_identity()
        if not snapshot_current():
            raise RuntimeError("report snapshot is not the current snapshot identity; refusing to render")
        path_key = kind + "_path"
        saved = cp.read(cp.path("report", kind + ".json"))
        if artifact_current(saved, path_key, identity):
            return saved
        fields = stages()["DERIVE_PROJECT"]["result"]["report_fields"]
        guard = report_guard()
        with guard.installed():
            # the RESOLVED saved profile, never ReportRequest's defaults (sub_type 'Solar')
            req = Report.ReportRequest(session_id=case_id, department=profile["department"],
                                       report_type=profile["report_type"], sub_type=profile["sub_type"],
                                       manual_fields=fields, include_observation=False, force_regenerate=False)
            report_input = Report._generate_report_impl(req)
            artifact = renderer(report_input, case_id)
        if guard.calls or guard.denied_calls:
            raise RuntimeError("report generation attempted provider access")
        if current_report_identity() != identity:
            raise RuntimeError("report generation changed the report snapshot identity")
        result = {path_key: artifact, "sha256": sha256_bytes(Path(artifact).read_bytes()),
                  "snapshot_identity": identity["snapshot_identity"],
                  "snapshot_components": identity["components"]}
        cp.write(cp.path("report", kind + ".json"), result)
        fault(kind + "_saved")
        return result

    def do_docx():
        return render("docx", lambda report_input, sid: Report._render_docx(report_input, sid))

    def do_pdf():
        return render("pdf", lambda report_input, sid: Report._render_pdf(report_input, sid))

    def do_leak_scan():
        if not through_report:
            return {"skipped": True}
        st = stages()
        docx_path = (st["DOCX_RENDER"].get("result") or {}).get("docx_path")
        pdf_path = (st["PDF_RENDER"].get("result") or {}).get("pdf_path")
        import docx
        document = docx.Document(docx_path)
        docx_text = "\n".join([p.text for p in document.paragraphs]
                              + [c.text for t in document.tables for r in t.rows for c in r.cells])
        try:
            import pdfplumber
            with pdfplumber.open(str(pdf_path)) as rendered:
                pdf_text = "\n".join(page.extract_text() or "" for page in rendered.pages)
        except ImportError:
            from pypdf import PdfReader
            pdf_text = "\n".join(page.extract_text() or "" for page in PdfReader(str(pdf_path)).pages)
        if not docx_text.strip() or not pdf_text.strip():
            raise RuntimeError("leak scan read no client-visible text; refusing to pass an unread report")
        leaks = sorted(set(visible_text_leaks(docx_text)) | set(visible_text_leaks(pdf_text)))
        if leaks:
            raise RuntimeError(f"Text leaks found: {leaks}")
        return {"leaks": 0, "docx_chars": len(docx_text), "pdf_chars": len(pdf_text)}

    def do_done():
        fault("before_done")
        return {"status": "complete"}

    handlers = {
        "PRECHECK": do_precheck,
        "P8_POLICY_DOCS": do_p8_docs,
        "P8_CONVERSION": do_p8_conversion,
        "P9_MAPPING": do_p9_mapping,
        "DERIVE_PROJECT": do_derive_project,
        "INSTALL_CASE_STATE": do_install,
        "CACHE_PROOF": do_cache_proof,
        "REPORT_INPUT_SNAPSHOT": do_report_snap,
        "DOCX_RENDER": do_docx,
        "PDF_RENDER": do_pdf,
        "CLIENT_LEAK_SCAN": do_leak_scan,
        "DONE": do_done,
    }

    reusable = {k: (lambda: True) for k in STAGES}
    reusable["PRECHECK"] = lambda: False        # every run prints and saves its own pre-network summary
    reusable["REPORT_INPUT_SNAPSHOT"] = snapshot_current
    reusable["DOCX_RENDER"] = lambda: (not through_report) or artifact_current(
        cp.read(cp.path("report", "docx.json")), "docx_path", current_report_identity())
    reusable["PDF_RENDER"] = lambda: (not through_report) or artifact_current(
        cp.read(cp.path("report", "pdf.json")), "pdf_path", current_report_identity())

    # Every stage identity carries the engine / reader / mapping / window identity, so a version move never
    # reuses a completed stage built under another version.
    base = {"case": case_id, "engine": engine, "engine_suffix": ENGINE_V2_SUFFIX,
            "extract_version": EX.EXTRACT_VERSION, "mapping_version": MP.MAPPING_VERSION,
            "window_contract": WINDOW_CONTRACT_VERSION}
    # Only the report stages depend on whether / how a report is rendered: a semantic run's P8 / P9 / derive /
    # install stages are reused unchanged when the same audit later continues with --through-report.
    report_base = {**base, "through_report": bool(through_report),
                   "report_profile": {k: profile.get(k) for k in ("department", "report_type", "sub_type")}}
    predecessor = {"P8_CONVERSION": "P8_POLICY_DOCS", "P9_MAPPING": "P8_CONVERSION",
                   "DERIVE_PROJECT": "P9_MAPPING", "INSTALL_CASE_STATE": "DERIVE_PROJECT",
                   "CACHE_PROOF": "INSTALL_CASE_STATE", "REPORT_INPUT_SNAPSHOT": "CACHE_PROOF",
                   "DOCX_RENDER": "REPORT_INPUT_SNAPSHOT", "PDF_RENDER": "REPORT_INPUT_SNAPSHOT",
                   "DONE": "CLIENT_LEAK_SCAN"}

    def get_stage_input(name):
        st = stages()
        if name == "PRECHECK":
            return base
        if name == "P8_POLICY_DOCS":
            return {**base, "sources": (st["PRECHECK"].get("result") or {}).get("source_hashes")}
        if name == "CLIENT_LEAK_SCAN":
            return {**report_base, "docx": st["DOCX_RENDER"].get("output_identity"),
                    "pdf": st["PDF_RENDER"].get("output_identity")}
        stage_base = report_base if name in REPORT_STAGES else base
        return {**stage_base, "after": st[predecessor[name]].get("output_identity")}

    # Evaluate each identity only after its predecessor has completed.  A
    # precomputed map captures `None` before stage outputs exist and makes a
    # perfectly valid resume look stale.
    input_identities = {k: (lambda stage=k: get_stage_input(stage)) for k in STAGES}

    outcomes = machine.run(handlers, reusable=reusable, input_identities=input_identities)
    record_event(cp, run_id, "RUN_COMPLETE")
    return outcomes


def main(argv=None, *, transport=None) -> int:
    """CLI. `transport` is an injected provider transport (the offline acceptance suite); a real run never
    passes one."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--engine", choices=("v1", "v2"), default="v2")
    parser.add_argument("--run-real", action="store_true")
    parser.add_argument("--authorized", metavar="CASE", default=None,
                        help="the case id this real run is authorized for (must equal --case)")
    parser.add_argument("--allowed-operations", default=",".join(SEMANTIC_OPERATIONS))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-new-cost-usd", type=float, default=0.0)
    parser.add_argument("--audit-dir", required=True)
    parser.add_argument("--through-report", action="store_true")
    parser.add_argument("--report-type", choices=REPORT_TYPES, default=None,
                        help="the report rendered by --through-report (required with it)")
    parser.add_argument("--department", default=None,
                        help="the saved report profile to use when the case has more than one")
    parser.add_argument("--acknowledge-unknown", metavar="REQUEST_IDENTITY", default=None,
                        help="write the ONE-transport acknowledgement of a historical HTTP 400 policy_mapping "
                             "attempt of this audit (no provider call); needs --authorized CASE, "
                             "--provider-request-id, --evidence and --acknowledged-by")
    parser.add_argument("--provider-request-id", default=None)
    parser.add_argument("--evidence", default=None, help="audit-relative path of the saved provider failure text")
    parser.add_argument("--acknowledged-by", default=None)
    args = parser.parse_args(argv)
    operations = [x.strip() for x in args.allowed_operations.split(",") if x.strip()]
    if not operations or set(operations) - set(SEMANTIC_OPERATIONS):
        parser.error("disallowed provider operation; allowed: %s; no provider call was made"
                     % ", ".join(SEMANTIC_OPERATIONS))
    if args.run_real and not args.authorized:
        parser.error("--run-real requires explicit --authorized CASE; no provider call was made")
    if args.run_real and args.authorized != args.case:
        parser.error("--authorized names a different case than --case; no provider call was made")
    if args.dry_run and args.run_real:
        parser.error("choose --dry-run or --run-real, not both")
    if args.acknowledge_unknown:
        if args.run_real or args.dry_run or args.through_report:
            parser.error("--acknowledge-unknown is its own step (no --run-real / --dry-run / --through-report)")
        if args.authorized != args.case:
            parser.error("--acknowledge-unknown requires --authorized CASE equal to --case; nothing was written")
        if not (args.provider_request_id and args.evidence and args.acknowledged_by):
            parser.error("--acknowledge-unknown needs --provider-request-id, --evidence and --acknowledged-by")
        try:
            path = write_unknown_ack(Checkpoints(args.audit_dir), args.case, args.acknowledge_unknown,
                                     args.provider_request_id, args.evidence, args.acknowledged_by)
        except (ValueError, FileExistsError) as exc:
            print(json.dumps({"case": args.case, "status": "acknowledgement_refused", "reason": str(exc)}))
            return 6
        print(json.dumps({"case": args.case, "status": "acknowledged", "acknowledgement": str(path)}))
        return 0
    if args.through_report and not args.report_type:
        parser.error("--through-report requires an explicit --report-type ILA or FSR; no provider call was made")
    if args.dry_run:
        if args.engine != "v2":
            parser.error("policy validation dry-run currently supports --engine v2 only")
        cp = Checkpoints(args.audit_dir)
        summary = build_dry_run_summary(args.case, cp,
                                        max_new_cost_usd=args.max_new_cost_usd,
                                        engine=args.engine, allowed_operations=operations,
                                        report_type=args.report_type, department=args.department,
                                        through_report=args.through_report)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        if summary.get("oversized_atomic_units"):
            return 2
        if args.through_report and not summary["report_readiness"]["ready"]:
            print(summary["report_readiness"]["message"], file=sys.stderr)
            return 4
        return 0
    if args.run_real:
        try:
            run_production(args.case, args.audit_dir, engine=args.engine, max_cost_usd=args.max_new_cost_usd,
                           through_report=args.through_report, authorized=args.authorized, run_real=True,
                           provider_transport=transport, allowed_operations=operations,
                           report_type=args.report_type, department=args.department)
        except ReportNotReady as exc:
            print(json.dumps({"case": args.case, "status": "stopped_in_precheck", "reason": str(exc)}))
            return 4
        except MappingIncomplete as exc:
            print(json.dumps({"case": args.case, "status": "mapping_incomplete_not_installed", "reason": str(exc)}))
            return 5
        except ProviderGuardStop as exc:
            print(json.dumps({"case": args.case, "status": "stopped_by_provider_guard", "reason": str(exc)}))
            return 3
        return 0
    print(json.dumps({"case": args.case, "engine": args.engine, "audit_dir": args.audit_dir,
                      "run_real": False, "through_report": args.through_report,
                      "stages": list(STAGES)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
