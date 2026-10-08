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