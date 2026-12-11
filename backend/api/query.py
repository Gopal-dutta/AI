# query.py

from __future__ import annotations

import os
import tempfile
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional

from backend.env_loader import load_project_env
from backend.db.chat_db import get_messages, save_message
from backend.rag.query_engine import query_documents
from backend.rag.ingestion import nyaai_query

load_project_env()
router = APIRouter()

class QueryRequest(BaseModel):
    session_id:         str          = "my_workspace"
    question:           str
    selected_documents: Optional[List[str]] = None

class HistoryRequest(BaseModel):
    session_id: str = "my_workspace"
    limit:      int = 80

def use_nyaai() -> bool:
    return os.getenv("USE_NYAAI", "false").lower() == "true"

def get_nyaai_mode() -> str:
    return os.getenv("NYAAI_MODE", "approve").lower()

@router.post("/query")
async def query(req: QueryRequest):
    if not req.question.strip():
        raise HTTPException(400, "Question cannot be empty")

    save_message(req.session_id, "user", req.question)

    # Resolve deterministic DOCINT requests before any provider/retrieval branch.
    from backend.docint.chat import is_analysis_request, render_summary
    if is_analysis_request(req.question):
        from backend.docint.service import analyse_case
        answer = render_summary(analyse_case(req.session_id))
        save_message(req.session_id, "assistant", answer, model="docint")
        return {"answer": answer, "sources": [], "context_chars": 0, "session_id": req.session_id}

    # NYAAI INTEGRATION LOGIC
    if use_nyaai():
        mode = get_nyaai_mode()
        
        if mode == "decline":
            # Direct query to Nyaai assuming documents were ingested there
            # Need to get document_ids from metadata
            from backend.rag.ingestion import IngestionPipeline
            pipeline = IngestionPipeline(req.session_id)
            meta = pipeline._load_meta()
            doc_ids = meta.get("nyaai_document_ids", [])
            
            try:
                nyaai_resp = nyaai_query(req.question, document_ids=doc_ids)
                answer = nyaai_resp.get("answer", "")
                save_message(req.session_id, "assistant", answer, model="nyaai-decline")
                return {
                    "answer": answer,
                    "sources": nyaai_resp.get("sources", []),
                    "context_chars": 0,
                    "session_id": req.session_id
                }
            except Exception as e:
                raise HTTPException(500, f"NYAAI API failed: {e}")
                
        elif mode == "approve":
            # Hybrid: Get local chunks, send to Nyaai as a text file
            from backend.rag.query_engine import _retrieve_context
            context = _retrieve_context(req.session_id, req.question, req.selected_documents, top_k=10)
            
            if not context:
                ans = "I cannot find that information in the uploaded document."
                save_message(req.session_id, "assistant", ans, model="nyaai-approve")
                return {"answer": ans, "sources": [], "context_chars": 0, "session_id": req.session_id}

            tmp_path = None
            try:
                # Nyaai API requires a file, so we write local context to a temp text file
                fd, tmp_path = tempfile.mkstemp(suffix=".txt")
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(context)
                
                nyaai_resp = nyaai_query(req.question, file=tmp_path)
                answer = nyaai_resp.get("answer", "")
                save_message(req.session_id, "assistant", answer, model="nyaai-approve")
                
                return {
                    "answer": answer,
                    "sources": [{"file": "local_rag_context", "page": 0}],
                    "context_chars": len(context),
                    "session_id": req.session_id
                }
            except Exception as e:
                raise HTTPException(500, f"NYAAI Hybrid query failed: {e}")
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    os.unlink(tmp_path)

    # STRICTLY LOCAL LLM QUERY
    try:
        from backend.llm.router import case_scope
        with case_scope(req.session_id, "chat"):
            result = query_documents(req.session_id, req.question, req.selected_documents)
        save_message(req.session_id, "assistant", result["answer"], model="local-qwen")
        result["session_id"] = req.session_id
        return result
    except Exception as e:
        raise HTTPException(500, f"Local Query failed: {e}")

@router.post("/history")
def get_history(req: HistoryRequest):
    msgs = get_messages(req.session_id, limit=req.limit)
    return {"messages": msgs, "session_id": req.session_id}

@router.delete("/history/{session_id}")
def clear_history(session_id: str):
    from backend.db.chat_db import clear_session
    clear_session(session_id)
    return {"status": "cleared"}

@router.get("/fields/{session_id}")
def get_report_fields(session_id: str, docs: Optional[str] = None):
    from backend.rag.query_engine import extract_report_fields
    selected = docs.split(",") if docs else None
    fields   = extract_report_fields(session_id, selected)
    return {"fields": fields, "session_id": session_id}


@router.get("/fields/{session_id}/detailed")
def get_report_fields_detailed(session_id: str, docs: Optional[str] = None):
    from backend.rag.query_engine import extract_report_fields_detailed
    selected = docs.split(",") if docs else None
    fields = extract_report_fields_detailed(session_id, selected)
    return {"fields": fields, "session_id": session_id}

# ── DOCINT document analysis (deterministic, offline: no provider call) ─────────
def _docint_json(payload):
    """P2.4: the DOCINT routes' JSON body written directly -- the exact bytes FastAPI's default path produces
    (`jsonable_encoder` then `JSONResponse.render`) for a payload of plain JSON types, without the per-object encoder
    walk. Anything else (a value json cannot write natively, NaN / Infinity, or a '"_sa' string the encoder's
    sqlalchemy filter could drop) is returned unchanged to FastAPI's own path, exactly as before."""
    import json
    from fastapi.responses import Response
    try:
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":"))
    except (TypeError, ValueError):
        return payload
    if '"_sa' in body:
        return payload
    return Response(content=body.encode("utf-8"), media_type="application/json")


def _docint_route(path):
    """Registers `fn` as GET `path` with its HTTP body written by `_docint_json`; the module function itself is returned
    unchanged (a direct in-process caller still receives its dict). FastAPI reads the wrapped signature."""
    import functools

    def register(fn):
        @functools.wraps(fn)
        async def http(*args, **kwargs):
            return _docint_json(await fn(*args, **kwargs))
        router.get(path)(http)
        return fn
    return register


@_docint_route("/docint/{session_id}")
async def docint_case(session_id: str, persist: bool = True):
    """Every active document's Document Analysis Card (bulk facts omitted) + case relations."""
    from backend.docint.service import analyse_case, card_view
    from backend.docint.consumer import compact_presentation
    r = analyse_case(session_id) if persist else analyse_case(session_id, persist=False)
    ev = r.get("evidence_facts")
    # P2.3 effective display: the stored card fields stay for compatibility (named STORED_ANALYSIS_RECORD); the
    # validated CURRENT presentation is computed per response from the canonical evidence, never persisted
    cards = [dict(card_view(c), presentation=compact_presentation(
        c, None if ev is None else [f for f in ev if f["source_document"] == c["identification"]["name"]]))
        for c in r["cards"]]
    return dict(session_id=session_id, cards=cards, duplicates=r["duplicates"],
                classification_counts=r["classification_counts"], not_processed=r.get("not_processed", []),
                stats=r["stats"], case_status=r.get("case_status", "PRESENT"),
                evidence_facts=r.get("evidence_facts", []), reconciliation=r.get("reconciliation", {}))


@_docint_route("/docint/{session_id}/document")
async def docint_document(session_id: str, name: str, persist: bool = True):
    """One document's full card: facts, invoice header / lines / totals / checks, provenance."""
    from backend.docint.service import analyse_case
    result = analyse_case(session_id) if persist else analyse_case(session_id, persist=False)
    from backend.docint.consumer import card_display
    for c in result["cards"]:
        if c["identification"]["name"] == name:
            ev = [f for f in result.get("evidence_facts", []) if f["source_document"] == name]
            # P2.3 consumer closure: each displayed reading's canonical disposition, for the reader (view only)
            return dict(c, evidence_facts=ev, consumer_display=card_display(c, ev))
    raise HTTPException(404, "DOCUMENT_NOT_FOUND")


# ── Universal Document Analyser (P3 review, 1D registers, coverage, retrieval, comparison, QA) ──────────────────────
# Deterministic and offline: no provider, OCR or embedding call. Every route reads the case's CURRENT analysis
# (`analyse_case`, cards reused while their dependency is unchanged) and returns located evidence.
from fastapi import Header, Request
from fastapi.responses import Response as _Response


def _analysed(session_id: str):
    from backend.docint.service import analyse_case
    return analyse_case(session_id)


def _card_of(result, name):
    for c in result["cards"]:
        if c["identification"]["name"] == name:
            return c
    raise HTTPException(404, "DOCUMENT_NOT_FOUND")


@_docint_route("/docint/{session_id}/coverage")
async def docint_coverage(session_id: str, name: str = ""):
    """Content-coverage inventory of one document (or every document): what was read, what was not, and why."""
    from backend.docint.retrieve import coverage
    r = _analysed(session_id)
    np_ = r.get("not_processed", [])
    if name and not any(c["identification"]["name"] == name for c in r["cards"]):
        hit = [n for n in np_ if isinstance(n, dict) and n.get("name") == name]
        if not hit:
            raise HTTPException(404, "DOCUMENT_NOT_FOUND")
        # a document on disk that ingestion did not process: its state, never a silent absence
        return dict(session_id=session_id, documents=[dict(
            document=name, status="NOT_PROCESSED", complete=False, pages=0, worksheets=0, text_regions=0, tables=0,
            meaningful_cells=0, not_read_units=[], unresolved_regions=0, unresolved_examples=[],
            extraction_failures=["NOT_PROCESSED: %s %s" % (hit[0].get("status", ""), hit[0].get("error", ""))],
            disclosure="NOT read: ingestion did not process this document")], not_processed=np_)
    cards = [_card_of(r, name)] if name else r["cards"]
    return dict(session_id=session_id, documents=[coverage(c) for c in cards], not_processed=np_)


@_docint_route("/docint/{session_id}/information")
async def docint_information(session_id: str, name: str, offset: int = 0, limit: int = 200):
    """The complete information view of one document: every original passage (text line, table row, filled cell) with
    its locator, paginated; `revision` binds the page to the analysis it came from (no passage is ever capped away)."""
    from backend.docint.retrieve import passages
    r = _analysed(session_id)
    c = _card_of(r, name)
    items = passages(c)
    limit = max(1, min(int(limit), 1000))
    return dict(document=name, document_version_id=c.get("document_version_id"),
                revision=c.get("extraction_dependency"), total=len(items), offset=offset, limit=limit,
                passages=items[offset:offset + limit], next_offset=offset + limit if offset + limit < len(items) else None)


@_docint_route("/docint/{session_id}/search")
async def docint_search(session_id: str, q: str, docs: str = "", k: int = 10):
    from backend.docint.retrieve import search
    r = _analysed(session_id)
    return search(r["cards"], q, documents=[d for d in docs.split(",") if d] or None, k=max(1, min(int(k), 100)),
                  evidence_facts=r.get("evidence_facts"))


@_docint_route("/docint/{session_id}/compare")
async def docint_compare(session_id: str, docs: str = ""):
    """Structured comparison of the selected documents (two, several, or the whole case when none is named). Every
    surveyor decision in force travels BESIDE the source values it concerns (review annotation; originals unchanged)."""
    from backend.docint.compare import compare
    from backend.docint import review
    from backend.rag.ingestion import sanitize_id
    r = _analysed(session_id)
    names = [d for d in docs.split(",") if d]
    for n in names:
        _card_of(r, n)
    return review.annotate(compare(r["cards"], names or None),
                           review.projection(sanitize_id(session_id), r.get("evidence_facts"), r["cards"]))


@_docint_route("/docint/{session_id}/chronology")
async def docint_chronology(session_id: str):
    from backend.docint.compare import chronology
    return dict(session_id=session_id, events=chronology(_analysed(session_id)["cards"]))


@_docint_route("/docint/{session_id}/transactions")
async def docint_transactions(session_id: str, name: str = ""):
    """DOCINT-1D: stock / transaction registers with diagnostic reconciliation (never an authorised finding)."""
    from backend.docint.transactions import registers
    r = _analysed(session_id)
    cards = [_card_of(r, name)] if name else r["cards"]
    return dict(session_id=session_id, registers=[x for c in cards for x in registers(c)])


@_docint_route("/docint/{session_id}/families")
async def docint_families(session_id: str, name: str = ""):
    """Document-family readings (policy / incident / technical record / engineering, form answers, OCR checks) and the
    case-level identifier candidates and policy / technical comparisons. Deterministic; diagnostic only."""
    from backend.docint import families
    r = _analysed(session_id)
    cards = [_card_of(r, name)] if name else r["cards"]
    return dict(session_id=session_id, **families.case_profile(cards))


@_docint_route("/docint/{session_id}/links")
async def docint_links(session_id: str):
    """DOCINT-1D movement linkage across PO / invoice / challan / gate pass / GRN / issue voucher / registers."""
    from backend.docint.transactions import link
    return dict(session_id=session_id, **link(_analysed(session_id)["cards"]))


class AskRequest(BaseModel):
    question: str
    documents: Optional[List[str]] = None
    context: Optional[dict] = None
    assisted: bool = False      # model-assisted answer: only when enabled (DOCINT_ASSISTED_QA_ENABLED); never pretended


@router.post("/docint/{session_id}/ask")
async def docint_ask(session_id: str, req: AskRequest):
    """Evidence-grounded answer from the case documents (deterministic; every statement cited)."""
    import time
    from backend.docint.qa import answer
    t0 = time.perf_counter()
    if req.assisted:
        from backend.docint import assisted
        out = assisted.answer(_analysed(session_id), req.question, documents=req.documents, context=req.context)
    else:
        out = answer(_analysed(session_id), req.question, documents=req.documents, context=req.context)
    out["runtime_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return _docint_json(out)


@router.get("/docint/{session_id}/preview")
async def docint_preview(session_id: str, name: str, version: str = "", sha256: str = "", page: int = 1,
                         highlight: str = ""):
    """The immutable original (PDF page / image as PNG; structured text preview for DOCX / XLSX / CSV / TXT), bound to
    the document version and content hash; distinct missing / mismatch / unsupported states."""
    from backend.docint.preview import PreviewError, locate, render
    r = _analysed(session_id)
    card = next((c for c in r["cards"] if c["identification"]["name"] == name), None)
    try:
        loc = locate(session_id, name, version or None, sha256 or None, r)
        out = render(loc, card, page=page, highlight=highlight)
    except PreviewError as e:
        raise HTTPException(e.status, dict(code=e.code, detail=e.detail))
    headers = {"X-Docint-Version": str(loc["version_id"]), "X-Docint-Sha256": loc["content_hash"],
               "X-Docint-Current": str(loc["current"]).lower(), "Cache-Control": "no-store"}
    if out.get("structured") is not None:
        return _docint_json(dict(out["structured"], document=name, document_version_id=loc["version_id"],
                                 content_hash=loc["content_hash"], current=loc["current"]))
    import json as _json
    headers.update({"X-Docint-Pages": str(out["pages"]), "X-Docint-Geometry": out["geometry"],
                    "X-Docint-Highlights": _json.dumps(out["highlight_rects"])})
    return _Response(content=out["content"], media_type=out["media_type"], headers=headers)


@_docint_route("/docint/{session_id}/review")
async def docint_review(session_id: str):
    """The review projection (effective decision per target, CURRENT / STALE) and the full append-only history."""
    from backend.docint import review
    from backend.rag.ingestion import sanitize_id
    r = _analysed(session_id)
    cid = sanitize_id(session_id)
    return dict(review.projection(cid, r.get("evidence_facts"), r["cards"]), history=review.history(cid))


@router.post("/docint/{session_id}/review")
async def docint_review_submit(session_id: str, request: Request, authorization: str = Header(default="")):
    """Append one attributed review decision (actor from the reviewer token, never from the body)."""
    from backend.docint import review
    from backend.rag.ingestion import sanitize_id
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, dict(code="INVALID_JSON"))
    if not isinstance(body, dict):
        raise HTTPException(400, dict(code="INVALID_JSON"))
    token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
    r = _analysed(session_id)
    try:
        out = review.submit(sanitize_id(session_id), token or None, body, evidence_facts=r.get("evidence_facts") or [],
                            cards=r["cards"], claim_revision=r.get("claim_revision"))
    except review.ReviewError as e:
        raise HTTPException(e.status, e.body())
    return _docint_json(out)
