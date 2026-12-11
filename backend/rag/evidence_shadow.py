"""GEF v1 shadow evidence store: adapters -> EvidenceFact sidecar, per-document cache.

SHADOW ONLY: nothing in the report path reads this store, and building it never
calls a provider (no OCR, no model, no embedding). Two kinds of source:

* the document's OWN deterministic content (`native_facts`): DOCX paragraphs / table
  cells, XLSX cells with their typed value, TXT lines, a PDF page's NATIVE text layer --
  each with page / sheet / cell / row. A scanned page, an image, or a type the registry
  does not admit is ABSTAINED with its reason, never guessed;
* the current pipeline's stored facts (`repo_facts`, from doc_repo's by_field) and the
  case's authoritative values (`override_facts`, API / manual provenance).

Cache: one entry per document keyed by its content hash and the parser / schema / rules
versions (`dependency_fingerprint`). An unchanged document is reused (never re-read); a
changed one is rebuilt; a removed one dropped. Only the facts depending on what changed
are touched. Sidecar: <GEF_SHADOW_DIR or storage/evidence_shadow>/<case>.json, written
atomically under the interprocess state lock.
"""
from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from backend.rag import document_capabilities as caps
from backend.rag.evidence_foundation import (
    API, APPROVED, EVIDENCE_SCHEMA_VERSION, MANUAL, RULES_VERSION, SOURCE_EXACT, UNVERIFIED,
    EvidenceFact, Locator, assign_conflicts, dependency_fingerprint, resolve)

PARSER_VERSION = "gef-native-1"
TABLE_ROW = "table_row"
REPO_ADAPTER_VERSION = "gef-repo-1"
_LABEL_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 .()/&'_-]{1,60}?)\s*[:\-–]\s+(\S.*)$")


def slug(label: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(label or "").lower()).strip("_")


def enabled() -> bool:
    return str(os.getenv("GEF_SHADOW_ENABLED", "")).strip().lower() in ("1", "true", "yes", "on")


def store_dir() -> str:
    d = os.getenv("GEF_SHADOW_DIR", "./storage/evidence_shadow")
    if not os.path.isabs(d):
        from backend.rag.ingestion import PROJECT_ROOT
        d = os.path.join(PROJECT_ROOT, d)
    return d


def store_path(claim_id: str) -> str:
    """<readable prefix>-<sha256 of the EXACT claim id>.json: the prefix is display only
    (sanitize_id is lossy: 'A/1' and 'A_1' sanitize alike); the hash is the identity, so two
    claims never share a file. `_load` still checks the stored claim_id."""
    import hashlib
    from backend.rag.ingestion import sanitize_id
    digest = hashlib.sha256(str(claim_id).encode("utf-8")).hexdigest()[:24]
    return os.path.join(store_dir(), "%s-%s.json" % (sanitize_id(claim_id)[:40], digest))


# ── native adapters (deterministic, no provider) ────────────────────────────────
def _fact(claim, key, value, name, sha, method, loc, excerpt="", state=SOURCE_EXACT, unit=""):
    return EvidenceFact(claim_id=claim, fact_key=key, value=value, unit=unit, source_document=name,
                        source_hash=sha, extraction_method=method, parser_version=PARSER_VERSION,
                        locator=loc, source_excerpt=str(excerpt)[:240], verification_state=state,
                        provenance_chain=[method])


def _rows_to_facts(claim, name, sha, method, rows, loc_of):
    """rows: [(row_no, [(cell_ref, grid_col, value, unit), ...])] -> facts.
    A row 'label | value' is a scalar fact; a table whose header row is >= 3 text cells keys
    every later cell by the header of its GRID column (a merged cell keeps its first
    column), with its row locator. A blank row ends a table."""
    out, header = [], None
    for rno, cells in rows:
        cells = [c for c in cells if c[2] not in (None, "")]
        if not cells:
            header = None
            continue
        texts = all(isinstance(c[2], str) for c in cells)
        if len(cells) == 2 and isinstance(cells[0][2], str) and header is None:
            (_, _, label, _), (vref, _, val, unit) = cells
            out.append(_fact(claim, slug(label), val, name, sha, method, loc_of(vref, rno),
                             "%s | %s" % (label, val), unit=unit))
            continue
        if texts and len(cells) >= 3 and header is None:   # a 2-cell text row is label | value
            header = {col: slug(v) for _, col, v, _ in cells}
            continue
        row_text = " | ".join(str(c[2]) for c in cells)
        for ref, col, v, unit in cells:
            key = (header or {}).get(col) or "cell"
            f = _fact(claim, key, v, name, sha, method, loc_of(ref, rno), row_text, unit=unit)
            f.provenance_chain.append(TABLE_ROW)   # one row of many: never a scalar conflict
            out.append(f)
    return out


def _xlsx(claim, path, name, sha):
    import openpyxl
    out, abst = [], []
    wb = openpyxl.load_workbook(path, data_only=True)
    fwb = openpyxl.load_workbook(path, data_only=False)
    try:
        for ws in wb.worksheets:
            fws = fwb[ws.title]
            rows = []
            for row in ws.iter_rows():
                cells = []
                for c in row:
                    v = c.value
                    if v is None and fws[c.coordinate].data_type == "f":
                        abst.append(dict(locator="%s!%s" % (ws.title, c.coordinate),
                                         reason="FORMULA_NO_CACHED_VALUE"))
                        continue
                    unit = ""
                    if isinstance(v, (int, float)) and not isinstance(v, bool) and "%" in str(c.number_format):
                        from decimal import Decimal     # 0.18 shown as 18%: the printed figure
                        v, unit = Decimal(str(v)) * 100, "%"
                    cells.append((c.coordinate, c.column, v.strip() if isinstance(v, str) else v, unit))
                rows.append((row[0].row if row else 0, cells))
            out += _rows_to_facts(claim, name, sha, "xlsx_cell", rows,
                                  lambda ref, rno, s=ws.title: Locator(sheet=s, cell=ref, row=rno))
    finally:
        wb.close()
        fwb.close()
    return out, abst


def _docx(claim, path, name, sha):
    from docx import Document as DocxDoc
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    doc = DocxDoc(path)
    out, pno, tno = [], 0, 0
    for el in doc.element.body.iterchildren():
        if el.tag.endswith("}p"):
            text = Paragraph(el, doc).text.strip()
            if not text:
                continue
            pno += 1
            m = _LABEL_RE.match(text)
            if m:
                out.append(_fact(claim, slug(m.group(1)), m.group(2).strip(), name, sha,
                                 "docx_paragraph", Locator(region="p%d" % pno), text))
        elif el.tag.endswith("}tbl"):
            tno += 1
            rows = []
            for rno, row in enumerate(Table(el, doc).rows, start=1):
                seen, cells = [], []
                for cno, c in enumerate(row.cells, start=1):
                    if any(c._tc is t for t in seen):   # a merged cell repeats: one cell
                        continue
                    seen.append(c._tc)
                    cells.append(("t%dr%dc%d" % (tno, rno, cno), cno, c.text.strip(), ""))
                rows.append((rno, cells))
            out += _rows_to_facts(claim, name, sha, "docx_table", rows,
                                  lambda ref, rno: Locator(cell=ref, row=rno, region=ref.split("r")[0]))
    return out, []


def _lines(claim, text, name, sha, method, page):
    out = []
    for lno, line in enumerate(text.splitlines(), start=1):
        m = _LABEL_RE.match(line)
        if m:
            out.append(_fact(claim, slug(m.group(1)), m.group(2).strip(), name, sha, method,
                             Locator(page=page, row=lno), line.strip()))
    return out


def _pdf(claim, path, name, sha):
    """Only a page the project's ONE routing decision accepts as native text
    (`native_pdf.inspect_pdf_routing`: NATIVE_ACCEPTED) is read; an ambiguous text layer
    (a scanner's invisible OCR) or an image page is abstained with its route."""
    from backend.ocr.native_pdf import inspect_pdf_routing
    out, abst = [], []
    for p in inspect_pdf_routing(path)["pages"]:
        if p.get("route") == "NATIVE_ACCEPTED" and str(p.get("native_text") or "").strip():
            out += _lines(claim, p["native_text"], name, sha, "pdf_native_text", p["page"])
        else:
            abst.append(dict(locator="page %d" % p["page"], reason="NO_NATIVE_TEXT_OCR_REQUIRED:"
                             + str(p.get("status") or p.get("route"))))
    return out, abst


def native_facts(claim_id: str, path: str, sha256: str, name: str = "") -> Dict[str, Any]:
    """{facts, abstained, capability} for ONE document, from its own content only."""
    name = name or os.path.basename(path)
    with open(path, "rb") as f:
        head = f.read(16)
    cap = caps.assess(name, head)
    if cap["status"] not in caps.ADMITTED:
        return dict(facts=[], abstained=[dict(locator="", reason=cap["status"] + ": " + cap["reason"])],
                    capability=cap)
    ext = cap["extension"]
    if ext == ".xlsx":
        facts, abst = _xlsx(claim_id, path, name, sha256)
    elif ext == ".docx":
        facts, abst = _docx(claim_id, path, name, sha256)
    elif ext == ".txt":
        with open(path, encoding="utf-8", errors="replace") as f:
            facts, abst = _lines(claim_id, f.read(), name, sha256, "txt_line", 1), []
    elif ext == ".pdf":
        facts, abst = _pdf(claim_id, path, name, sha256)
    else:   # images: only an OCR route reads them -- never called from the shadow
        facts, abst = [], [dict(locator="", reason="OCR_ROUTE_NOT_RUN_IN_SHADOW")]
    return dict(facts=[f.finalize() for f in facts], abstained=abst, capability=cap)


# ── adapters over the current pipeline's state ─────────────────────────────────
def repo_facts(claim_id: str, repo: Dict[str, Any]) -> List[EvidenceFact]:
    """doc_repo's by_field readings as UNVERIFIED facts (a model read them)."""
    docs = (repo or {}).get("documents") or {}
    out = []
    for key, readings in sorted(((repo or {}).get("by_field") or {}).items()):
        for r in readings or []:
            if not isinstance(r, dict) or r.get("value") in (None, "", [], {}):
                continue
            src = str(r.get("source") or "")
            d = docs.get(src) or {}
            sha = str(d.get("file_sha256") or d.get("src_hash") or "")
            m = re.match(r"\s*(\d+)", str(r.get("pages") or ""))
            v = r["value"] if isinstance(r["value"], (str, int, float, bool)) else str(r["value"])
            out.append(EvidenceFact(
                claim_id=claim_id, fact_key=key, value=v, source_document=src, source_hash=sha,
                extraction_method="repo_" + str(d.get("extraction_profile") or "extraction"),
                parser_version=REPO_ADAPTER_VERSION, source_role=list(r.get("source_roles") or []),
                locator=Locator(page=int(m.group(1)) if m else None),
                provenance_chain=["doc_repo.by_field", str(r.get("fact_status") or "")]).finalize())
    return out


_AUTH = {"website_api": API, "api": API, "manual": MANUAL, "approved": APPROVED}


def override_facts(claim_id: str, fields: Dict[str, Any], prov: Dict[str, Any]) -> List[EvidenceFact]:
    """The case's authoritative values as REFERENCES (never copied into a document fact)."""
    out = []
    for key, p in sorted((prov or {}).items()):
        state = _AUTH.get(str((p or {}).get("source") or "").lower())
        v = (fields or {}).get(key)
        if state and isinstance(v, (str, int, float)) and str(v).strip():
            out.append(EvidenceFact(
                claim_id=claim_id, fact_key=key, value=v, source_document="", source_hash="",
                extraction_method="override", parser_version=REPO_ADAPTER_VERSION,
                verification_state=state, override_ref=dict(source=p.get("source"), key=key),
                provenance_chain=["override:" + str(p.get("source"))]).finalize())
    return out


# ── the cached store ────────────────────────────────────────────────────────────
def _current_versions(data: Dict[str, Any]) -> bool:
    return (data.get("evidence_schema_version") == EVIDENCE_SCHEMA_VERSION
            and data.get("rules_version") == RULES_VERSION
            and data.get("parser_version") == PARSER_VERSION)


def _carry_authority(claim_id: str, data: Dict[str, Any]) -> tuple:
    """(overrides, review_keys) re-established from a stored store of THIS claim, whatever
    version wrote it. An override record is carried only when its key, value and authority
    source are all readable; it is re-finalized under the current versions (never invented,
    never inferred). A record that cannot be read leaves its key -- or '*' when even the key
    is unreadable -- needing an authority refresh: never silently the documentary value."""
    overrides, review = {}, set(str(k) for k in data.get("authority_review") or [] if isinstance(k, str))
    raw = data.get("overrides")
    if raw is not None and not isinstance(raw, list):
        return {}, review | {"*"}
    for o in raw or []:
        key = o.get("fact_key") if isinstance(o, dict) else None
        ref = (o.get("override_ref") or {}) if isinstance(o, dict) else {}
        state = _AUTH.get(str(ref.get("source") or "").lower()) if isinstance(ref, dict) else None
        v = o.get("value") if isinstance(o, dict) else None
        if not (isinstance(key, str) and key and state and o.get("claim_id") == claim_id
                and o.get("verification_state") == state
                and isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip()):
            review.add(key if isinstance(key, str) and key else "*")
            continue
        f = override_facts(claim_id, {key: v}, {key: dict(ref)})[0]
        f.created_at = str(o.get("created_at") or "")
        overrides[key] = f.to_dict()
    return overrides, review


def _load(claim_id: str) -> Dict[str, Any]:
    """The claim's stored store, or {} -- never another claim's, never a malformed / truncated
    file. Two validities kept apart: documentary evidence (documents, pipeline readings) is
    reused only under the current schema / rules / parser versions; the claim's manual / API
    AUTHORITY is carried across a version change (`_carry_authority`) -- only an explicit
    clear removes it. A store written under other versions comes back with no documentary
    evidence (`version_reset`), its authority intact."""
    import json
    try:
        with open(store_path(claim_id), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}                     # genuinely missing: a fresh, authority-free store
    except (OSError, ValueError):
        # the store EXISTS but cannot be read (truncated / invalid JSON / unreadable): it may
        # have held manual / API authority -- never treated as authority-free. Every key needs
        # an authority refresh ('*') until fresh authoritative input or an explicit clear.
        return dict(claim_id=claim_id, overrides=[], authority_review=["*"], documents={},
                    derived=[], version_reset=True, unreadable=True)
    if not isinstance(data, dict):
        return dict(claim_id=claim_id, overrides=[], authority_review=["*"], documents={},
                    derived=[], version_reset=True, unreadable=True)
    if data.get("claim_id") != claim_id:
        return {}                     # another claim's file: nothing at all is reused
    overrides, review = _carry_authority(claim_id, data)
    keep = dict(claim_id=claim_id, overrides=[overrides[k] for k in sorted(overrides)],
                authority_review=sorted(review))
    if _current_versions(data) and isinstance(data.get("documents"), dict):
        return dict(data, **keep)
    return dict(keep, documents={}, derived=[], version_reset=True)


def build_shadow(claim_id: str, documents: Iterable[Dict[str, Any]], repo: Optional[Dict[str, Any]] = None,
                 fields: Optional[Dict[str, Any]] = None, prov: Optional[Dict[str, Any]] = None,
                 persist: bool = True, clear_overrides: Any = ()) -> Dict[str, Any]:
    """Build / refresh the case's shadow store. `documents`: [{name, path, sha256}] (the
    active documents). Returns the store; `stats` says what was built, reused, dropped.

    Authority is never lost by omission: the stored manual / API references are KEPT; a
    `fields` + `prov` given UPDATES them key by key (a new authoritative value replaces the
    old one of that key). Only `clear_overrides` removes one: True (all) or an iterable of
    keys. `repo` omitted keeps the stored pipeline readings the same way. Document facts are
    never rewritten by an override -- precedence is applied when the store is read."""
    from backend.rag.atomic_state import state_lock, write_json
    path = store_path(claim_id)
    with state_lock(path):
        stored = _load(claim_id)
        old = stored.get("documents") or {}
        new_docs, stats = {}, dict(built=[], reused=[], dropped=[], changed_during_read=[])
        for d in sorted(documents, key=lambda x: x["name"]):
            dep = dependency_fingerprint(d["sha256"], PARSER_VERSION)
            prev = old.get(d["name"])
            if prev and prev.get("dependency_fingerprint") == dep:
                new_docs[d["name"]] = prev
                stats["reused"].append(d["name"])
                continue
            r = native_facts(claim_id, d["path"], d["sha256"], d["name"])
            if _sha(d["path"]) != d["sha256"]:
                # the file changed between its hash and its read: nothing of it is evidence
                # (or cached) until the next build hashes it again
                stats["changed_during_read"].append(d["name"])
                continue
            now = datetime.utcnow().isoformat(timespec="seconds")
            for f in r["facts"]:
                f.created_at = now
            new_docs[d["name"]] = dict(source_hash=d["sha256"], dependency_fingerprint=dep, derived_at=now,
                                       capability=r["capability"], abstained=r["abstained"],
                                       facts=[f.to_dict() for f in r["facts"]])
            stats["built"].append(d["name"])
        stats["dropped"] = sorted(set(old) - set(new_docs))
        if repo is None:
            derived = list(stored.get("derived") or [])     # [] after a version reset
        else:
            derived = [f.to_dict() for f in repo_facts(claim_id, repo)]
        overrides = {o["fact_key"]: o for o in stored.get("overrides") or [] if isinstance(o, dict)}
        review = set(stored.get("authority_review") or [])
        if clear_overrides is True:
            overrides, review = {}, set()
        else:
            for k in clear_overrides or ():
                overrides.pop(k, None)
                review.discard(k)
        now = datetime.utcnow().isoformat(timespec="seconds")
        for f in override_facts(claim_id, fields or {}, prov or {}):
            review.discard(f.fact_key)       # a fresh authoritative value settles a refresh
            prev = overrides.get(f.fact_key)
            # the same authority = same value AND same provenance (manual vs API): a source
            # change with an equal value is a new reference, never the old one kept
            if prev and (prev.get("fact_id"), prev.get("verification_state"), prev.get("override_ref")) == (
                    f.fact_id, f.verification_state, f.override_ref):
                continue
            f.created_at = now
            overrides[f.fact_key] = f.to_dict()
        store = dict(evidence_schema_version=EVIDENCE_SCHEMA_VERSION, rules_version=RULES_VERSION,
                     parser_version=PARSER_VERSION, claim_id=claim_id,
                     inventory={n: v["source_hash"] for n, v in new_docs.items()},
                     documents=new_docs, derived=derived,
                     overrides=[overrides[k] for k in sorted(overrides)],
                     authority_review=sorted(review),
                     built_at=datetime.utcnow().isoformat(timespec="seconds"))
        unchanged = bool(stored) and not stored.get("version_reset") and all(
            stored.get(k) == store[k] for k in store if k != "built_at")
        if unchanged:
            store["built_at"] = stored.get("built_at", store["built_at"])
        elif persist:
            write_json(path, store)       # an unchanged warm case rewrites nothing
        stats["written"] = bool(persist and not unchanged)
        stats["version_reset"] = bool(stored.get("version_reset"))
    store["stats"] = stats
    return store


def _sha(path: str) -> str:
    import hashlib
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


def all_facts(store: Dict[str, Any]) -> List[EvidenceFact]:
    facts = [EvidenceFact.from_dict(f) for d in (store.get("documents") or {}).values()
             for f in d.get("facts") or []]
    facts += [EvidenceFact.from_dict(f) for f in store.get("derived") or []]
    facts = assign_conflicts(facts)
    return facts + [EvidenceFact.from_dict(f) for f in store.get("overrides") or []]


# ── the read-only interface the next milestone consumes ─────────────────────────
def query(store: Dict[str, Any], key: Optional[str] = None, source: Optional[str] = None,
          state: Optional[str] = None) -> List[EvidenceFact]:
    return [f for f in all_facts(store)
            if (key is None or f.fact_key == key) and (source is None or f.source_document == source)
            and (state is None or f.verification_state == state)]


def input_status(store: Dict[str, Any], keys: Iterable[str],
                 active: Optional[Dict[str, str]] = None) -> Dict[str, Dict[str, Any]]:
    """{key: {status, value, unit, value_type, sources}}: AUTHORITATIVE / VERIFIED / UNVERIFIED / CONFLICTING /
    MISSING / STALE / AUTHORITY_REVIEW_REQUIRED (a stored manual / API reference that could not
    be re-established: refresh or clear it explicitly) / STORE_VERSION_STALE (a held store from
    other versions). `active` ({name: sha256}, the current inventory): a key whose evidence
    rests on a document no longer active in that form is STALE until the store is rebuilt."""
    keys = list(keys)
    if not (store.get("claim_id") and _current_versions(store)):
        # a held store written under other versions (or no store at all): nothing in it is
        # read as current -- rebuild through build_shadow, which carries the authority
        return {k: dict(status="STORE_VERSION_STALE", value=None, unit="", value_type="", sources=[])
                for k in keys}
    review = set(store.get("authority_review") or [])
    facts = all_facts(store)
    out = {}
    for k in keys:
        has_authority = any(f.fact_key == k and f.verification_state in (API, MANUAL, APPROVED) for f in facts)
        if (k in review or "*" in review) and not has_authority:
            # stored authority that could not be re-established: never the documentary value
            # (a fresh authoritative value for the key settles it even under '*')
            out[k] = dict(status="AUTHORITY_REVIEW_REQUIRED", value=None, unit="", value_type="",
                          sources=sorted({f.source_document for f in facts if f.fact_key == k and f.source_document}))
            continue
        r = resolve(facts, k)
        stale = active is not None and r["status"] != "AUTHORITATIVE" and any(
            f.source_document and active.get(f.source_document) != f.source_hash
            for f in r["facts"] if f.extraction_method != "override")
        out[k] = dict(status="STALE" if stale else r["status"], value=None if stale else r["value"],
                      unit="" if stale else r["unit"], value_type="" if stale else r["value_type"],
                      sources=sorted({f.source_document for f in r["facts"] if f.source_document}))
    return out


def emit_after_build(session_id: str, repo: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The doc_repo hook: refresh the sidecar when GEF_SHADOW_ENABLED. Never raises. The
    repo carries no manual / API values, so it passes none: the stored authority references
    are kept (build_shadow never clears them by omission)."""
    if not (enabled() and session_id):
        return None
    try:
        from backend.rag.ingestion import active_documents
        return build_shadow(session_id, active_documents(session_id), repo=repo)
    except Exception as e:     # a shadow failure must never touch the real repo
        import logging
        logging.getLogger(__name__).warning("GEF shadow emission skipped: %s", e)
        return None
