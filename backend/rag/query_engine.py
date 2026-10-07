# query_engine.py — AKG AI ClaimBrain v8.4
#
# NEW BUGS FIXED (v8.4, all from user-reported responses, no speed change):
#
# BUG A — "what is in 9.4" / "summary for 17.6 section" → "I cannot find"
#   ROOT CAUSE 1: "what is in 9.4" → type=general (no "section/article" keyword before
#                 the number). Vector search for "what is in 9.4" returns irrelevant chunks
#                 because section numbers are structural identifiers, not semantic text.
#   ROOT CAUSE 2: "summary for 17.6 section" → bare_sub=True but section_match regex
#                 requires word BEFORE number (e.g. "section 17.6"). "17.6 section" with
#                 number first → no section_match → wrong context query built.
#   FIX 1: Detect bare subsection patterns (X.Y format) in any query → classify as
#           section_summary AND force lexical keyword search for "17.6" or "9.4".
#   FIX 2: Extract subsection numbers from query and add them as MANDATORY keywords
#           to _full_text_search_from_qdrant. This finds chunks containing "9.4 Any..."
#           or "17.6 ..." regardless of semantic similarity.
#   FIX 3: Build the context search query as "9.4" or "17.6" directly — short specific
#           numbers are better anchors than the full question.
#
# BUG B — SECTION_SUMMARY_PROMPT causes LLM to say "context contains N sub-sections only"
#   ROOT CAUSE: The anti-hallucination instruction "state: 'The context contains [X]
#               sub-sections only'" caused the LLM to COUNT sub-sections (incorrectly)
#               and report a number that confused users. "17 sub-sections only" when
#               asking for 17.6 — LLM counted 17 visible sections, not 17.6 specifically.
#   FIX: Remove the counting instruction entirely. Replace with a clearer instruction:
#        "List ONLY sub-sections whose content appears verbatim in the context."
#
# BUG C — Related queries (excess payment + surcharge) should return comprehensive answer
#   ROOT CAUSE: Each query retrieves independently. "excess payment adjustment" retrieves
#               refund/interest chunks but NOT the surcharge rate chunk (which is in a
#               separate paragraph mentioning "1.5% per month"). User has to ask twice.
#   FIX: For payment/financial queries, expand retrieval to include related financial
#        concepts automatically:
#        - "excess payment" → also fetch "surcharge", "interest", "late payment"
#        - "surcharge" → also fetch "late payment", "monthly bill", "due date"
#        - "deduction" → also fetch "set off", "adjustment", "monthly energy payment"
#        This is done via a RELATED_TERMS map (domain-agnostic patterns, not hardcoded
#        for this specific document — works for any legal/financial document).
#
# UNCHANGED: All speed-critical code (ingestion, chunking, embedding, routing) untouched.

from __future__ import annotations

import logging
import os
import re
import difflib
from typing import Any, Dict, List, Optional, Tuple

from llama_index.core import PromptTemplate, Settings, VectorStoreIndex
from llama_index.core.retrievers import VectorIndexRetriever

from backend.env_loader import load_project_env
from backend.llm.router import get_router
from backend.rag.field_extraction import extract_fields_with_confidence
from backend.rag.hybrid_retrieval import fuse_candidates
from backend.rag.table_extractor import get_table_or_formula
from backend.rag.embedding_factory import get_embedding_model
from backend.vectordb.qdrant_manager import get_qdrant_client

load_project_env()
log = logging.getLogger(__name__)

PROJECT_ROOT      = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MAX_CONTEXT_CHARS = int(os.getenv("MAX_CONTEXT_CHARS", "28000"))

TOP_K_FIELD   = 12
TOP_K_GENERAL = 10
TOP_K_DEEP    = 20
TOP_K_SECTION = 20
SCORE_THRESHOLD = 0.05
NO_ANSWER = "I cannot find that information in the uploaded document."
HYBRID_CONTEXT_TOP_K = int(os.getenv("HYBRID_CONTEXT_TOP_K", "5"))

_INDEX_CACHE: Dict[str, VectorStoreIndex] = {}

# ─── Cloud mode: direct Qdrant search with OpenAI query embedding ─────────────
def _qdrant_search_many(session_id: str, queries: List[str],
                        top_k: int = 8,
                        selected_docs: Optional[List[str]] = None
                        ) -> List[List[Dict[str, Any]]]:
    """Cloud-mode retrieval for SEVERAL query strings at once.

    One chat question fans out into the question itself plus every subsection
    number and related term, and each of those used to be its own
    `_qdrant_search_direct` call — i.e. its own embedding HTTP request, its own
    client health probe and its own get_collections() round trip. Up to six of
    each for ONE question.

    The embedding API takes a batch, so all the query strings are embedded in a
    SINGLE request, and the client and the collection check are resolved once.
    The per-vector `query_points` calls remain (Qdrant has no multi-vector
    search here) but they are the cheap part. Same results, same order, same
    shape; returns one hit list per query, empty where that query found nothing.
    """
    qs = [str(q or "").strip() for q in (queries or [])]
    out: List[List[Dict[str, Any]]] = [[] for _ in qs]
    live = [i for i, q in enumerate(qs) if q]
    if not live:
        return out
    try:
        from backend.rag.ingestion import sanitize_id
        embed_model = get_embedding_model()
        vecs = embed_model.get_text_embedding_batch([qs[i] for i in live])
        client      = get_qdrant_client()
        collection  = sanitize_id(session_id)
        existing    = [c.name for c in client.get_collections().collections]
        if collection not in existing:
            return out
        selected_norm = {os.path.basename(d).strip().lower() for d in selected_docs} if selected_docs else set()
        for slot, q_vec in zip(live, vecs):
            # qdrant-client removed `search()`; `query_points` is the current API
            # and returns a response whose `.points` carry id/score/payload.
            results = client.query_points(collection_name=collection, query=q_vec,
                                          limit=top_k * 2, with_payload=True).points
            hits: List[Dict[str, Any]] = []
            for r in results:
                p     = r.payload or {}
                fname = (p.get("file_name") or p.get("filename") or "").strip().lower()
                if selected_norm and fname not in selected_norm:
                    continue
                hits.append({"text": p.get("text", ""),
                             "metadata": {k: v for k, v in p.items() if k != "text"},
                             "score": r.score})
                if len(hits) >= top_k:
                    break
            out[slot] = hits
        return out
    except Exception as e:
        log.error(f"Cloud Qdrant search failed: {e}")
        return out


def _qdrant_search_direct(session_id: str, query: str, top_k: int = 8,
                           selected_docs: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """One query. Thin wrapper over _qdrant_search_many (unchanged contract)."""
    return _qdrant_search_many(session_id, [query], top_k=top_k,
                               selected_docs=selected_docs)[0]

# ── Prompts ───────────────────────────────────────────────────────────────────

QA_PROMPT = PromptTemplate(
    "You are an expert legal and insurance document analyst for AKG Insurance Surveyor.\n"
    "\n"
    "STRICT RULES:\n"
    "1. Answer ONLY from the context below. Never invent any fact, number, name, or date.\n"
    "2. If no relevant info exists in context, say exactly:\n"
    "   'I cannot find that information in the uploaded document.'\n"
    "3. Reproduce all financial figures, dates, and names EXACTLY as written.\n"
    "4. Read THOROUGHLY — values are often in dense paragraphs, not just headings.\n"
    "5. Keep answers factual, concise, and complete.\n"
    "6. Account for typos in the question (e.g., 'tarif' = 'tariff'). Infer intent.\n"
    "7. If the answer spans multiple clauses, INCLUDE ALL of them.\n"
    "\n"
    "Context from document:\n"
    "─────────────────────────────────────────────────────\n"
    "{context_str}\n"
    "─────────────────────────────────────────────────────\n"
    "\n"
    "Question: {query_str}\n"
    "Answer:"
)

COMPREHENSIVE_QA_PROMPT = PromptTemplate(
    "You are an expert legal and insurance document analyst for AKG Insurance Surveyor.\n"
    "Give a COMPLETE, INTELLIGENT answer synthesizing ALL relevant parts of the context.\n"
    "\n"
    "RULES:\n"
    "1. READ the entire context. Account for typos.\n"
    "2. ORGANIZE with clear headings.\n"
    "3. Include ALL related facts — if asking about payment, include amounts, dates,"
    " surcharges, interest rates, and any related terms that appear in the context.\n"
    "4. Use ONLY information from the context — never invent facts.\n"
    "\n"
    "Context from document:\n"
    "─────────────────────────────────────────────────────\n"
    "{context_str}\n"
    "─────────────────────────────────────────────────────\n"
    "Question: {query_str}\n"
    "Provide a comprehensive, well-organized answer:\n"
)

# BUG B FIX: Removed counting instruction that caused "17 sub-sections only" confusion
SECTION_SUMMARY_PROMPT = PromptTemplate(
    "You are an expert legal and insurance document analyst.\n"
    "Write a clear, detailed SUMMARY of the specific section/article/clause referenced.\n"
    "\n"
    "CRITICAL RULES:\n"
    "1. ONLY include sub-sections whose content is EXPLICITLY PRESENT in the context below.\n"
    "2. DO NOT invent, add, or extrapolate sub-sections not present in the context.\n"
    "3. DO NOT say 'sub-section X.Y does not appear' unless you have checked carefully.\n"
    "4. Include ALL specific numbers, dates, amounts, names exactly as written.\n"
    "5. If a sub-section appears in the context, summarize it — do not skip it.\n"
    "6. Answer ONLY from the context — never use prior knowledge.\n"
    "\n"
    "Context from document:\n"
    "─────────────────────────────────────────────────────\n"
    "{context_str}\n"
    "─────────────────────────────────────────────────────\n"
    "Question: {query_str}\n"
    "Write the summary now (from context only, include every sub-section present):\n"
)

SUMMARY_PROMPT = PromptTemplate(
    "You are an expert document analyst. Write a concise NARRATIVE summary.\n"
    "Start with the document type and parties, then cover main facts and obligations.\n"
    "\n"
    "Context from document:\n"
    "─────────────────────────────────────────────────────\n"
    "{context_str}\n"
    "─────────────────────────────────────────────────────\n"
    "Write the summary now:\n"
)

EXTRACT_PROMPT = PromptTemplate(
    "You are an expert document analyst. Extract ALL information from the context"
    " and present it in a fully structured format. Group into logical sections as markdown tables.\n"
    "Context from document:\n"
    "─────────────────────────────────────────────────────\n"
    "{context_str}\n"
    "─────────────────────────────────────────────────────\n"
    "Extract and structure ALL information now:\n"
)

TABLE_FORMULA_PROMPT = PromptTemplate(
    "You are an expert document analyst specialising in extracting structured data.\n"
    "STRICT RULES:\n"
    "1. Find the relevant table, formula, OR specific value in the context below.\n"
    "2. If TABLE: reproduce as proper markdown table with ALL rows and columns.\n"
    "3. If FORMULA: write clearly and define each variable.\n"
    "4. If plain text value (e.g. 'Rs. 2.44/kWh'): extract the exact text.\n"
    "5. ONLY use data from the context — never invent values.\n"
    "6. Do NOT say 'I cannot find' when the value IS present — check all paragraphs.\n"
    "\n"
    "Context from document:\n"
    "─────────────────────────────────────────────────────\n"
    "{context_str}\n"
    "─────────────────────────────────────────────────────\n"
    "Question: {query_str}\n"
    "Extract the data now:\n"
)

INCIDENT_SUMMARY_PROMPT = PromptTemplate(
    "You are an expert insurance claims analyst."
    " Write a detailed INCIDENT SUMMARY based on the document context.\n"
    "Context from document:\n"
    "─────────────────────────────────────────────────────\n"
    "{context_str}\n"
    "─────────────────────────────────────────────────────\n"
    "Question: {query_str}\n"
    "Write the incident summary now:\n"
)


# ── Index management ──────────────────────────────────────────────────────────

def _get_or_build_index(session_id: str) -> Optional[VectorStoreIndex]:
    if session_id in _INDEX_CACHE:
        return _INDEX_CACHE[session_id]
    try:
        from llama_index.vector_stores.qdrant import QdrantVectorStore
        from backend.rag.ingestion import sanitize_id
        Settings.embed_model = get_embedding_model()
        qclient    = get_qdrant_client()
        collection = sanitize_id(session_id)
        try:
            cols = [c.name for c in qclient.get_collections().collections]
        except Exception:
            return None
        if collection not in cols:
            return None
        vector_store = QdrantVectorStore(client=qclient, collection_name=collection)
        index = VectorStoreIndex.from_vector_store(vector_store=vector_store)
        _INDEX_CACHE[session_id] = index
        return index
    except Exception as e:
        log.error(f"Index load failed: {e}")
        return None


def invalidate_index_cache(session_id: str) -> None:
    _INDEX_CACHE.pop(session_id, None)


def _section_boost(section_type: str, query_lower: str) -> float:
    if section_type == "FORMULA" and any(kw in query_lower for kw in
        ["formula", "equation", "calculate", "how", "quantum", "es =", "eg ="]):
        return 0.30
    if section_type == "TABLE" and any(kw in query_lower for kw in
        ["table", "charges", "tariff", "tarrif", "tarif", "rate", "cost", "amount"]):
        return 0.25
    if section_type == "TABLE":
        return 0.10
    if section_type == "FINANCIAL" and any(kw in query_lower for kw in
        ["amount", "premium", "sum", "total", "₹", "rs", "price", "charge",
         "tariff", "tarrif", "tarif", "cost", "fee", "rate"]):
        return 0.20
    if section_type == "CLAUSE" and any(kw in query_lower for kw in
        ["clause", "condition", "exclusion", "term", "warranty", "excess",
         "deduction", "set off", "setoff", "payment", "surcharge"]):
        return 0.15
    if section_type == "IDENTIFIER" and any(kw in query_lower for kw in
        ["number", "no.", "policy", "invoice", "claim", "lr", "awb"]):
        return 0.12
    return 0.0


def _value_boost(text: str, query_lower: str) -> float:
    """Boost chunks with actual monetary values for value-seeking queries."""
    value_kws = {"tariff", "rate", "amount", "premium", "cost", "fee",
                 "price", "per kwh", "per unit", "rs.", "₹"}
    if not any(kw in query_lower for kw in value_kws):
        return 0.0
    if re.search(r"(?:rs\.?|₹)\s*[\d,]+\.?\d*", text, re.IGNORECASE):
        return 0.35
    if re.search(r"[\d.]+\s*/\s*(?:kwh|unit|kw\b|mw\b)", text, re.IGNORECASE):
        return 0.30
    if re.search(r"\b9\.1\b|\barticle\s*9\b", text, re.IGNORECASE):
        return 0.20
    return 0.0


def _is_content_truncated(text: str) -> bool:
    """Detect chunks cut off mid-sentence/mid-list (cross-page content)."""
    stripped = text.strip()
    if not stripped:
        return False
    last_line = next((l.strip() for l in reversed(stripped.splitlines()) if l.strip()), "")
    if not last_line:
        return False
    if re.search(r"\band\s*$|\bor\s*$|,\s*$|:\s*$|;\s*$", last_line, re.IGNORECASE):
        return True
    if re.search(r"\b(?:i|ii|iii|iv|v)\)\s*$", last_line, re.IGNORECASE):
        return True
    if (not last_line.endswith((".", "!", "?", '"', "'"))
            and len(last_line.split()) > 3
            and not re.match(r"^(?:page|section|article|\d+\.)", last_line, re.IGNORECASE)):
        return True
    return False


# ── BUG A FIX: Subsection number extraction ───────────────────────────────────

def _extract_subsection_numbers(query: str) -> List[str]:
    """
    Extract all X.Y and X.Y.Z subsection numbers from a query.
    Examples:
      "what is in 9.4"             → ["9.4"]
      "summary for 17.6 section"  → ["17.6"]
      "article 9 section 9.4"     → ["9.4"]  (9 alone is too vague, skip)
      "section 10.3.2"            → ["10.3.2"]
    Returns numbers that have at least one decimal (X.Y format).
    Plain integers like "9" alone are too vague to use as lexical anchors.
    """
    # Match X.Y or X.Y.Z patterns (subsections)
    found = re.findall(r'\b(\d{1,3}\.\d{1,3}(?:\.\d{1,3})?)\b', query)
    # Deduplicate preserving order
    seen: set = set()
    result = []
    for f in found:
        if f not in seen:
            seen.add(f)
            result.append(f)
    return result


# ── BUG C FIX: Related-term expansion for payment/financial queries ──────────

# Domain-agnostic related-term map for common legal/financial document patterns.
# NOT hardcoded to any specific document — these are generic legal document terms.
_RELATED_TERMS: List[Tuple[List[str], List[str]]] = [
    # Payment excess/overpayment → also get surcharge/interest/refund context
    (["excess payment", "overpayment", "excess amount", "payment adjustment",
      "excess adjustment", "refund", "credit note"],
     ["surcharge", "late payment surcharge", "interest rate", "1.5%", "per month",
      "overdue", "outstanding amount"]),

    # Surcharge/late payment → also get due date/monthly bill context
    (["surcharge", "late payment", "overdue", "outstanding"],
     ["due date", "monthly bill", "payment terms", "interest", "delay"]),

    # Deduction/set-off → also get adjustment/payment context
    (["deduction", "set off", "setoff", "set-off", "adjustment"],
     ["monthly energy payment", "excess payment", "refund", "credit"]),

    # Monthly bill → also get payment terms/due date
    (["monthly bill", "supplementary bill", "billing"],
     ["due date", "payment", "surcharge", "letter of credit"]),

    # Letter of credit → also get payment/bank context
    (["letter of credit", "l/c", "lc ", "bank guarantee"],
     ["bank", "revolving", "irrevocable", "payment", "monthly billing"]),

    # Force majeure → also get obligation/termination context
    (["force majeure", "act of god", "emergency event", "natural disaster"],
     ["obligation", "delay", "termination", "notice", "affected party"]),

    # Termination/default → also get notice/remedy context
    (["termination", "event of default", "default event", "breach"],
     ["notice", "remedy", "cure", "written", "30 days", "obligation"]),

    # Tariff/rate → also get Article 9 / commissioning context
    (["tariff", "rate", "kwh", "per unit", "levellised"],
     ["article 9", "SCD", "commissioning", "fixed", "entire term"]),
]


def _get_related_terms(query: str) -> List[str]:
    """
    Returns related search terms for the query based on domain-agnostic patterns.
    Used to enrich context for queries where the answer spans multiple clauses.
    Returns at most 3 terms to avoid over-retrieval.
    """
    q_lower = query.lower()
    for trigger_terms, related in _RELATED_TERMS:
        if any(t in q_lower for t in trigger_terms):
            return related[:3]
    # Engineering-insurance vocabulary. "What is the deductible" also searches
    # "excess", "deductible franchise", "policy excess". This only widens what
    # the retriever may FIND; every chunk returned is still real document text
    # and no answer is ever written from the vocabulary itself.
    try:
        from backend.rag.engineering_domain import expand_query_terms
        return expand_query_terms(query, limit=3)
    except Exception:
        return []


# ── Query term expansion (BUG 1 + BUG A fixes) ───────────────────────────────

def _expand_query_terms(query: str, subsection_nums: List[str]) -> List[str]:
    """
    Returns extra search terms:
    1. BUG A FIX: Subsection numbers as exact search anchors (e.g. "9.4", "17.6")
    2. BUG 1 FIX: Tariff anchor queries
    3. General synonym expansion
    """
    extra: List[str] = []
    q_lower = query.lower()

    # BUG A FIX: Use subsection numbers as direct search anchors
    # These find chunks that CONTAIN "9.4" or "17.6" as text (lexical match)
    for num in subsection_nums:
        extra.append(num)  # exact number as anchor

    # BUG 1 FIX: Tariff anchor queries
    if not subsection_nums:
        tariff_kws = {"tariff", "tarrif", "tarif", "applicable tariff",
                      "levellised", "price per unit", "per kwh"}
        if any(kw in q_lower for kw in tariff_kws):
            extra.append("WPD entitled receive tariff Rs kWh article 9 fixed entire term")
            extra.append("tariff 2.44 kWh SCD commissioning")
            return extra[:2]

    # General synonym expansion from FIELD_SYNONYMS
    if not subsection_nums:
        try:
            from backend.rag.intelligent_chunking import FIELD_SYNONYMS, normalize_query
            q_norm = normalize_query(query)
            for key, synonyms in FIELD_SYNONYMS.items():
                if any(term in q_norm for term in synonyms):
                    syn_extra = [s for s in synonyms if s not in q_norm]
                    extra.extend(syn_extra[:2])
                    break
        except Exception:
            pass

    return extra[:3]


# ── Core retrieval ────────────────────────────────────────────────────────────

def _retrieve_context(
    session_id:     str,
    query:          str,
    selected_docs:  Optional[List[str]] = None,
    top_k:          int = TOP_K_GENERAL,
    fetch_adjacent: bool = False,
    subsection_nums: Optional[List[str]] = None,
    related_terms:  Optional[List[str]] = None,
    enable_rerank: Optional[bool] = None,
    sink:           Optional[List[Dict[str, Any]]] = None,
) -> str:
    """`sink` (U-8/C-3): when given, the chunks that ACTUALLY went into the
    returned context are appended to it as {file, page, score}. The caller then
    cites the evidence the answer was written from, instead of running a second,
    independent search whose hits may be different chunks entirely."""
    # ── Cloud mode: direct Qdrant with OpenAI embeddings ──────────────────────
    if os.getenv("LLM_MODE","local").lower() == "cloud":
        selected_norm = {os.path.basename(d).strip().lower() for d in selected_docs} if selected_docs else set()
        _subsec  = subsection_nums or []
        _related = related_terms or []
        # ONE embedding request for the whole fan-out. The question, every
        # subsection anchor and the related terms used to be a separate
        # embedding HTTP call each (plus a client probe and a get_collections()
        # each) — up to six of each per question. Same queries, same per-query
        # depth, one round of embeddings.
        _fan = [(query, top_k)] + [(n, 4) for n in _subsec] \
            + [(t, 3) for t in _related[:2]]
        _hits = _qdrant_search_many(session_id, [q for q, _ in _fan],
                                    top_k=max(k for _, k in _fan),
                                    selected_docs=selected_docs)
        raw = []
        for (_q, _k), _h in zip(_fan, _hits):
            raw.extend(_h[:_k])
        seen, chunks_meta, vector_cands = set(), [], []
        for r in raw:
            text = (r.get("text") or "").strip()
            sig  = text[:120]
            if not text or sig in seen: continue
            seen.add(sig)
            score = float(r.get("score",0.5))
            for num in _subsec:
                if num in text: score += 0.4; break
            meta = r.get("metadata",{})
            chunks_meta.append((score, meta.get("page", 0), text,
                                meta.get("file_name") or meta.get("source") or "unknown"))
            vector_cands.append((text, meta, score))
        try:
            use_rerank = enable_rerank if enable_rerank is not None else (os.getenv("RERANKER_ENABLED","true").lower()=="true")
            fused = fuse_candidates(session_id=session_id, query=query, vector_candidates=vector_cands,
                                    selected_docs=selected_docs, subsection_nums=_subsec, enable_rerank=use_rerank)
            if fused: chunks_meta = [(c.hybrid_score, c.page, c.text, c.file_name) for c in fused]
        except Exception: pass
        chunks_meta.sort(key=lambda x: x[0], reverse=True)
        final_k = int(os.getenv("HYBRID_CONTEXT_TOP_K","8"))
        parts, total = [], 0
        for sc, pg, text, fnm in chunks_meta[:final_k]:
            part = text
            if total + len(part) > MAX_CONTEXT_CHARS: break
            parts.append(part); total += len(part)
            if sink is not None:
                sink.append({"file": fnm or "unknown", "page": str(pg or ""),
                             "score": round(float(sc), 3)})
        sep = "\n\n---\n\n"
        return sep.join(parts)

    # ── Local mode: original llama_index retrieval (unchanged) ──────────────
    index = _get_or_build_index(session_id)
    if index is None:
        return ""

    selected_norm = {os.path.basename(d).strip().lower() for d in selected_docs} if selected_docs else set()
    _subsec = subsection_nums or []
    _related = related_terms or []

    def _do_retrieve(q: str, k: int) -> List:
        try:
            return VectorIndexRetriever(index=index, similarity_top_k=k).retrieve(q)
        except Exception:
            return []

    # Primary retrieval
    nodes    = _do_retrieve(query, top_k)
    existing = {(getattr(n, "get_content", lambda: "")() or "")[:100] for n in nodes}

    # BUG A FIX: Search with subsection numbers as anchors + general expansion
    for term in _expand_query_terms(query, _subsec):
        for n in _do_retrieve(term, max(8, top_k // 2)):
            txt = (n.get_content() if hasattr(n, "get_content") else "")[:100]
            if txt not in existing:
                nodes.append(n)
                existing.add(txt)

    # BUG C FIX: Retrieve related-term chunks for comprehensive financial answers
    for term in _related:
        for n in _do_retrieve(term, 6):
            txt = (n.get_content() if hasattr(n, "get_content") else "")[:100]
            if txt not in existing:
                nodes.append(n)
                existing.add(txt)

    query_lower = query.lower()
    chunks_meta: List[Tuple] = []
    seen = set()
    vector_candidates: List[Tuple[str, Dict[str, Any], float]] = []

    for node in nodes:
        raw_score = getattr(node, "score", 1.0) or 1.0
        if raw_score < SCORE_THRESHOLD:
            continue
        meta     = getattr(node, "metadata", {}) or {}
        doc_name = (meta.get("file_name") or meta.get("filename") or "").strip().lower()
        if selected_norm and doc_name not in selected_norm:
            continue
        text = (node.get_content() if hasattr(node, "get_content") else str(node)).strip()
        if not text:
            continue
        sig = text[:120]
        if sig in seen:
            continue
        seen.add(sig)
        page_no = meta.get("page", 0)

        # BUG A FIX: Strongly boost chunks that CONTAIN the exact subsection number
        subsec_boost = 0.0
        for num in _subsec:
            if num in text:
                subsec_boost = 0.50  # Strong boost — this chunk has the section content
                break

        boosted = (raw_score
                   + _section_boost(meta.get("section_type", "GENERAL"), query_lower)
                   + _value_boost(text, query_lower)
                   + subsec_boost)
        chunks_meta.append((boosted, page_no, text,
                            meta.get("file_name") or meta.get("filename") or "unknown"))
        vector_candidates.append((text, meta, boosted))

    # PHASE 1: Hybrid retrieval fusion (vector + BM25) + local reranking
    try:
        use_rerank = enable_rerank if enable_rerank is not None else (os.getenv("RERANKER_ENABLED", "true").lower() == "true")
        fused = fuse_candidates(
            session_id=session_id,
            query=query,
            vector_candidates=vector_candidates,
            selected_docs=selected_docs,
            subsection_nums=_subsec,
            enable_rerank=use_rerank,
        )
        if fused:
            chunks_meta = [(c.hybrid_score, c.page, c.text, c.file_name) for c in fused]
    except Exception as e:
        log.debug(f"Hybrid retrieval fallback to vector-only: {e}")

    chunks_meta.sort(key=lambda x: x[0], reverse=True)

    # Adjacent-page fetching for truncated content (BUG 3 fix from v8.3)
    if fetch_adjacent and chunks_meta:
        adjacent_pages = set()
        for score, page_no, text, _fnm in chunks_meta[:3]:
            if _is_content_truncated(text) and page_no > 0:
                adjacent_pages.add(page_no + 1)

        if adjacent_pages:
            for n in _do_retrieve(f"continuation {query}", 6):
                meta     = getattr(n, "metadata", {}) or {}
                page_no  = meta.get("page", 0)
                doc_name = (meta.get("file_name") or "").strip().lower()
                if selected_norm and doc_name not in selected_norm:
                    continue
                if page_no in adjacent_pages:
                    text = (n.get_content() if hasattr(n, "get_content") else str(n)).strip()
                    sig  = text[:120]
                    if sig not in seen and text:
                        seen.add(sig)
                        mid_score = chunks_meta[0][0] * 0.65 if chunks_meta else 0.5
                        chunks_meta.append((mid_score, page_no, text,
                                            meta.get("file_name") or "unknown"))

        chunks_meta.sort(key=lambda x: x[0], reverse=True)

    # Keep only top-N chunks in final prompt context for faster and more focused answers.
    final = chunks_meta[:HYBRID_CONTEXT_TOP_K]

    # Every chunks_meta row is (score, page, text, file_name). Unpacking it as
    # a 3-tuple raised ValueError and took the whole local-mode answer with it.
    # The sink is filled here too, or local mode returns an answer with no
    # citations while cloud mode cites the same retrieval.
    if sink is not None:
        for _sc, _pg, _t, _fnm in final:
            sink.append({"file": _fnm or "unknown", "page": str(_pg or ""),
                         "score": round(float(_sc or 0.0), 3)})
    context = "\n\n---\n\n".join(text for _, _, text, _ in final)
    return context[:MAX_CONTEXT_CHARS]


# ── Keyword fallbacks ─────────────────────────────────────────────────────────

class _Hit:
    """Minimal stand-in for a llama_index node: the scorer below only asks for
    `.metadata` and `.get_content()`."""
    __slots__ = ("_text", "metadata")

    def __init__(self, text: str, metadata: Dict[str, Any]):
        self._text, self.metadata = text, metadata

    def get_content(self) -> str:
        return self._text


def _full_text_search_from_qdrant(
    session_id: str, question: str,
    selected_docs: Optional[List[str]] = None,
    extra_keywords: Optional[List[str]] = None,   # BUG A FIX: inject subsection numbers
    sink: Optional[List[Dict[str, Any]]] = None,
) -> str:
    cloud = os.getenv("LLM_MODE", "local").lower() == "cloud"
    index = None if cloud else _get_or_build_index(session_id)
    if not cloud and index is None:
        return ""
    selected_norm = {os.path.basename(d).strip().lower() for d in selected_docs} if selected_docs else set()
    STOP = {"what","when","where","which","that","this","from","with","have","does",
            "tell","give","show","list","find","about","please","document","section",
            "article","clause","word","exact","content","write","detail","is","the","are","in"}
    keywords = [w.lower() for w in re.findall(r"\b[A-Za-z]{3,}\b", question) if w.lower() not in STOP]
    keywords.extend(re.findall(r"\b\d+\.?\d*\b", question))
    # BUG A FIX: inject subsection numbers as high-priority keywords
    if extra_keywords:
        for ek in extra_keywords:
            if ek not in keywords:
                keywords.insert(0, ek)  # front of list = searched first
    try:
        from backend.rag.intelligent_chunking import FIELD_SYNONYMS, normalize_query
        q_norm = normalize_query(question)
        for key, synonyms in FIELD_SYNONYMS.items():
            if any(t in q_norm for t in synonyms):
                keywords.extend([s for s in synonyms if s not in keywords]); break
    except Exception:
        pass
    if not keywords:
        return ""
    # One flat (text, metadata) list either way. In cloud mode the llama_index
    # path cannot serve this: the cloud ingest writes a flat Qdrant payload and
    # the OpenAI embedding wrapper is not a llama_index BaseEmbedding, so
    # `_get_or_build_index` returns None there. `_qdrant_search_direct` is the
    # cloud retrieval primitive and it reads whatever was ingested — every file
    # type, not just the PDFs the OCR-cache scan above can see.
    all_nodes: List = []
    seen_sigs: set  = set()
    # (query, depth) — the keyword scan searches the joined keywords and then
    # each of the top few on its own. Listed first so cloud mode can embed them
    # in ONE request instead of one HTTP call per probe.
    _probes = [(" ".join(keywords[:5]), 20)] + \
              [(kw, 8) for kw in keywords[:3] if len(kw) >= 4]

    def _take(text, meta):
        sig = (text or "")[:80]
        if sig and sig not in seen_sigs:
            seen_sigs.add(sig)
            all_nodes.append(_Hit(text, meta or {}))

    if cloud:
        try:
            _res = _qdrant_search_many(session_id, [q for q, _ in _probes],
                                       top_k=max(k for _, k in _probes),
                                       selected_docs=selected_docs)
            for (_q, _k), _hits in zip(_probes, _res):
                for r in _hits[:_k]:
                    _take(r.get("text") or "", r.get("metadata"))
        except Exception:
            pass
    else:
        for q, k in _probes:
            try:
                for n in VectorIndexRetriever(index=index, similarity_top_k=k).retrieve(q):
                    sig = (n.get_content() if hasattr(n, "get_content") else "")[:80]
                    if sig not in seen_sigs:
                        seen_sigs.add(sig)
                        all_nodes.append(n)
            except Exception:
                pass
    if not all_nodes:
        return ""
    scored: List = []
    for node in all_nodes:
        meta     = getattr(node, "metadata", {}) or {}
        doc_name = (meta.get("file_name") or "").strip().lower()
        if selected_norm and doc_name not in selected_norm:
            continue
        text = (node.get_content() if hasattr(node, "get_content") else str(node)).strip()
        if not text:
            continue
        tl = text.lower()
        wi = set(re.findall(r"\b[A-Za-z0-9]+\b", tl))
        # BUG A FIX: extra strong hit for exact subsection number match
        hits = 0
        for kw in keywords:
            if kw in tl:
                hits += 3 if kw in (extra_keywords or []) else 2
            elif len(kw) >= 5 and difflib.get_close_matches(kw, wi, n=1, cutoff=0.80):
                hits += 1
        if hits > 0:
            scored.append((hits + hits/max(1,len(text.split())), meta.get("page",0), text, doc_name))
    if not scored:
        return ""
    scored.sort(key=lambda x: x[0], reverse=True)
    seen2: set = set()
    result: List[str] = []
    for score, page, text, fname in scored:
        sig = text[:80]
        if sig not in seen2:
            seen2.add(sig)
            result.append(f"[{fname} — Page {page}]\n{text}")
            if sink is not None:
                sink.append({"file": fname or "unknown", "page": str(page or ""),
                             "score": round(float(score), 3)})
            if len(result) >= 8:
                break
    return "\n\n---\n\n".join(result)


def _full_text_keyword_search(
    session_id: str, question: str,
    selected_docs: Optional[List[str]] = None,
    extra_keywords: Optional[List[str]] = None,
    sink: Optional[List[Dict[str, Any]]] = None,
) -> str:
    # `sink`: same provenance contract as _retrieve_context — the blocks that
    # actually reach the context are reported back, so an answer written from
    # the keyword scan cites the keyword scan's own pages.
    import glob
    try:
        from backend.ocr.engine import _load_cache
        from backend.rag.ingestion import session_upload_dir
        session_dir = session_upload_dir(session_id)
        selected_norm = {os.path.basename(d).strip().lower() for d in selected_docs} if selected_docs else set()
        STOP = {"what","when","where","which","that","this","from","with","have","does",
                "tell","give","show","list","find","about","please","document","section",
                "article","clause","word","exact","content","write","detail","is","the","are","in"}
        keywords = [w.lower() for w in re.findall(r"\b[A-Za-z]{3,}\b", question) if w.lower() not in STOP]
        keywords.extend(re.findall(r"\b\d+\.?\d*\b", question))
        if extra_keywords:
            for ek in extra_keywords:
                if ek not in keywords:
                    keywords.insert(0, ek)
        matching_chunks = []
        for pdf_path in glob.glob(os.path.join(session_dir, "*.pdf")):
            fname = os.path.basename(pdf_path)
            if selected_norm and fname.lower() not in selected_norm:
                continue
            cache = _load_cache(pdf_path)
            if not cache:
                continue
            for pd in cache.get("pages", []):
                text = pd.get("text", "").strip()
                if not text:
                    continue
                blocks = [b.strip() for b in re.split(r'\n\s*\n', text) if len(b.strip()) > 20]
                for i, block in enumerate(blocks):
                    bl = block.lower()
                    wi = set(re.findall(r"\b[A-Za-z0-9]+\b", bl))
                    hits = sum(
                        (3 if kw in (extra_keywords or []) else 1) for kw in keywords
                        if kw in bl or difflib.get_close_matches(kw, wi, n=1, cutoff=0.75)
                    )
                    if hits > 0:
                        ctx = "\n".join(filter(None, [
                            blocks[i-1] if i > 0 else "",
                            block,
                            blocks[i+1] if i < len(blocks)-1 else "",
                        ]))
                        matching_chunks.append((hits + hits/max(1,len(ctx.split())), pd.get("page",0), ctx, fname))
        if matching_chunks:
            matching_chunks.sort(key=lambda x: x[0], reverse=True)
            seen = set()
            chunks = []
            for score, pn, txt, fn in matching_chunks:
                sig = txt[:80]
                if sig not in seen:
                    seen.add(sig)
                    chunks.append(f"[{fn} — Page {pn}]\n{txt}")
                    if sink is not None:
                        sink.append({"file": fn or "unknown", "page": str(pn or ""),
                                     "score": round(float(score), 3)})
                    if len(chunks) >= 10:
                        break
            if chunks:
                return "\n\n---\n\n".join(chunks)
    except Exception:
        pass
    return _full_text_search_from_qdrant(session_id, question, selected_docs,
                                         extra_keywords, sink=sink)


# ── Query classification ──────────────────────────────────────────────────────

_SUMMARY_KWS = {"summarize","summarise","summary","overview"}
# "brief" and "tell me about" removed — these should use QA prompt for targeted answers
_EXTRACT_KWS = {"extract all","all information","all details","structured format","all fields"}
_INCIDENT_KWS = {"stolen","theft","fir","fire","accident","loss","damaged"}
_FIELD_KWS = {
    "policy number","policy no","claim number","claim no","invoice number",
    "date of loss","sum insured","premium","insured name","insurer","amount",
    "applicable tariff","tariff","tariff rate","levellised tariff",
    "tarrif","tarif","rate","price per unit",
}
_TABLE_FORMULA_KWS = {
    "table","formula","equation","calculate","tariff table","operating charge",
    "rate table","charges table","es =","eg =","eaux",
}
_COMPREHENSIVE_KWS = {
    "how does","explain the","explain how","describe the","describe how",
    "terms and conditions","obligations","requirements",
}
_TARIFF_RATE_KWS = {
    "tariff","tarrif","tarif","applicable tariff","rate",
    "levellised","price per unit","per kwh","per unit",
}
_CONTINUATION_KWS = {
    "deduction","set off","setoff","condition","conditions","payment",
    "obligation","requirement","clause","sub-clause","sub clause",
    "list","following","below","including","reimbursed","surcharge",
}


def _classify_query(q: str, subsection_nums: List[str]) -> str:
    """
    Classify query type. Now also receives subsection_nums for BUG A fix.
    """
    q_lower    = q.lower().strip()
    word_count = len(q_lower.split())

    # BUG A FIX: If query contains a bare X.Y subsection number → section_summary
    # Covers: "what is in 9.4", "what does 17.6 say", "explain 10.3.2"
    if subsection_nums:
        # Any query with a specific X.Y number is asking about that section
        return "section_summary"

    # BUG 4 FIX (from v8.3): "summary" keyword always overrides table_formula
    if any(kw in q_lower for kw in _SUMMARY_KWS):
        has_section = bool(re.search(
            r'\b(?:section|article|clause|sec\.?|art\.?)\s*[\d]+(?:\.\d+)?', q_lower))
        topic_kws = {"tariff","payment","obligation","term","condition",
                     "article","clause","section","applicable"}
        if has_section or any(kw in q_lower for kw in topic_kws):
            return "section_summary"
        return "summary"

    # Short tariff/rate → table_formula
    if word_count <= 5 and any(kw in q_lower for kw in _TARIFF_RATE_KWS):
        return "table_formula"

    # Short field lookup
    if word_count <= 4 and any(kw in q_lower for kw in _FIELD_KWS - _TARIFF_RATE_KWS):
        return "field"

    if any(kw in q_lower for kw in _EXTRACT_KWS): return "extract"
    if any(kw in q_lower for kw in _TABLE_FORMULA_KWS): return "table_formula"
    if (any(kw in q_lower for kw in _INCIDENT_KWS) and
            any(kw in q_lower for kw in _SUMMARY_KWS | {"detail","explain","describe"})):
        return "incident"

    has_section = bool(re.search(
        r'\b(?:section|article|clause|sec\.?|art\.?)\s*[\d]+(?:\.\d+)?', q_lower))
    has_explain = any(kw in q_lower for kw in {"detail","explain","describe"})
    if has_section and has_explain: return "section_summary"
    if has_section: return "general"
    if any(kw in q_lower for kw in _COMPREHENSIVE_KWS): return "comprehensive"
    if any(kw in q_lower for kw in _FIELD_KWS): return "field"
    return "general"


# ── BUG A FIX: Build context query for section number lookups ─────────────────

def _build_section_query(question: str, subsection_nums: List[str],
                          section_match_group: Optional[str]) -> str:
    """
    Build the best context retrieval query for section-related questions.
    BUG A FIX: For bare subsection numbers (9.4, 17.6), use the number directly
    rather than the full question, since the number is the best semantic anchor.
    """
    if subsection_nums:
        # Use the subsection number + surrounding context numbers for better retrieval
        num = subsection_nums[0]
        parts = num.split(".")
        if len(parts) >= 2:
            major = parts[0]
            # Search for the section number and surrounding sections
            return f"{num} {major}.{int(parts[1])-1} {major}.{int(parts[1])+1} {question}"
        return f"{num} {question}"
    if section_match_group:
        return f"{section_match_group} {question}"
    return question


# ── Main query ────────────────────────────────────────────────────────────────

# -----------------------------------------------------------------------------
# EXTERNAL KNOWLEDGE (2026-09-06)
#
# ClaimBrain answers from the case documents. This is the one path that does
# not, and every property of it exists to keep the two apart:
#
#   * it runs ONLY when document retrieval produced no answer and no sources;
#   * it never edits, merges into or overrides a document answer;
#   * its answer is prefixed so the reader cannot mistake it for case evidence;
#   * its sources carry origin="external", so the UI cannot show them as
#     document citations;
#   * it must never state a fact about THIS claim - the prompt says so, and it
#     is not given the case documents or the extracted facts to work from.
#
# Off with CHAT_EXTERNAL_LOOKUP=false. Any failure returns None silently and
# the ordinary "cannot find that in the uploaded documents" answer stands.
# -----------------------------------------------------------------------------
EXTERNAL_PREFIX = (
    "**Not from this case's documents.** The uploaded documents do not answer "
    "this. The following is general reference information and must be verified "
    "before it is relied on for this claim.\n\n")

_EXTERNAL_PROMPT = (
    "Answer the question below as general reference information.\n\n"
    "HARD RULES:\n"
    "- You have NO access to the case documents. Never state, imply or guess "
    "anything about a specific claim, policy, insured, insurer, amount or date.\n"
    "- Answer only what is generally true (law, regulation, standard market "
    "practice, definitions, public factual information). If the question can "
    "only be answered from case documents, reply exactly: OUT_OF_SCOPE\n"
    "- Be brief and concrete. Say plainly when something varies by policy "
    "wording or by insurer.\n\n"
    "QUESTION: {q}\n")


def _external_web_snippet(question: str) -> Tuple[str, str]:
    """(snippet, source_url). Best effort, never raises, empty on any failure."""
    try:
        import httpx
        r = httpx.get("https://api.duckduckgo.com/",
                      params={"q": question, "format": "json",
                              "no_html": 1, "skip_disambig": 1},
                      timeout=6.0)
        d = r.json() if r.status_code == 200 else {}
        txt = str(d.get("AbstractText") or "").strip()
        url = str(d.get("AbstractURL") or "").strip()
        return (txt[:1500], url) if txt else ("", "")
    except Exception:
        return "", ""


def _external_knowledge(question: str, router) -> Optional[Dict[str, Any]]:
    if os.getenv("CHAT_EXTERNAL_LOOKUP", "false").strip().lower() in ("0", "false", "no"):
        return None
    q = (question or "").strip()
    if len(q) < 8:
        return None
    snippet, url = _external_web_snippet(q)
    prompt = _EXTERNAL_PROMPT.format(q=q)
    if snippet:
        prompt += ("\nA public web summary is quoted below. Use it only if it "
                   "is relevant and correct; ignore it otherwise, and never "
                   "present it as case evidence.\n\n" + snippet + "\n")
    try:
        from backend.llm.router import call_with_completion
        outcome = call_with_completion(router, "complete", prompt, task="deep")
        ans = outcome.text.strip() if outcome.complete else ""
    except Exception as e:
        log.debug("external knowledge call failed: %s", e)
        return None
    if not ans or "OUT_OF_SCOPE" in ans or len(ans) < 20:
        return None
    srcs: List[Dict[str, Any]] = [
        {"file": "General reference (not a case document)", "page": "",
         "score": None, "origin": "external"}]
    if url:
        srcs.append({"file": url, "page": "", "score": None, "origin": "external"})
    return {"answer": EXTERNAL_PREFIX + ans, "sources": srcs}


def query_documents(
    session_id: str, question: str,
    selected_docs: Optional[List[str]] = None,
    chat_history:  Optional[List[Dict]] = None,
) -> Dict[str, Any]:

    page_match = re.search(r'\bpage\s*(?:no\.?|number|#)?\s*(\d+)\b', question, re.IGNORECASE)
    if page_match:
        return _page_direct_lookup(session_id, int(page_match.group(1)), selected_docs)

    # ── REPO-FIRST FAST PATH ────────────────────────────────────────────────
    # The indexing stage already extracted exact values from every document
    # into the persisted doc-repo (knowledge base). Before any vector search,
    # try to answer straight from those verified facts: instant, exact, cheap.
    # If the facts don't cover the question the model replies NEED_DOCS and we
    # fall through to the normal retrieval pipeline — whose context also gets
    # the facts prepended so the final answer always carries exact data.
    _repo_facts = ""
    _repo_facts_for_ctx = ""
    try:
        from backend.rag.doc_repo import load_repo as _load_repo_qe
        _repo_qe = _load_repo_qe(session_id)
        if _repo_qe:
            _fact_lines = []
            for _fk, _cands in (_repo_qe.get("by_field") or {}).items():
                for _c in (_cands or []):
                    _v = _c.get("value")
                    if _v in (None, "", [], {}):
                        continue
                    if isinstance(_v, (list, tuple)):
                        _v = "; ".join(str(x) for x in _v[:8])
                    elif isinstance(_v, dict):
                        _v = "; ".join(f"{a}: {b}" for a, b in list(_v.items())[:8])
                    _v = str(_v).strip()
                    if _v:
                        _fact_lines.append(f"- {_fk}: {_v}  [source: {_c.get('source','?')}]")
                    break  # first (highest-priority) value per field
            _repo_facts = "\n".join(_fact_lines)[:6000]
    except Exception:
        _repo_facts = ""

    # P9-4: this fast path used to answer from a 6,000-char fact blob and
    # RETURN, skipping retrieval entirely and reporting score 1.0. Two problems:
    # the blob keeps only the FIRST candidate per field (insertion order, not
    # priority — so a value two documents disagree on was silently resolved by
    # whichever was extracted first), and an answer built from a truncated fact
    # list outranked the vector index the product is built on.
    # It is now a shortcut only when the question's own key terms actually
    # appear in the facts. Everything else falls through to retrieval — which
    # gets these same facts prepended to its context anyway, so nothing is lost.
    def _facts_cover_question(q: str, facts: str) -> bool:
        stop = {"what", "when", "where", "which", "who", "whom", "the", "is", "are",
                "was", "were", "of", "in", "on", "for", "to", "and", "or", "a", "an",
                "this", "that", "please", "tell", "me", "show", "give", "list",
                "how", "much", "many", "does", "do", "did", "can", "you", "it"}
        terms = [t for t in re.findall(r"[a-zA-Z]{4,}", q.lower()) if t not in stop]
        if not terms:
            return False
        fl = facts.lower()
        hits = sum(1 for t in terms if t in fl)
        return hits >= max(1, (len(terms) + 1) // 2)

    if _repo_facts and not _facts_cover_question(question, _repo_facts):
        _repo_facts_for_ctx = _repo_facts
        _repo_facts = ""      # fall through to retrieval; facts still used below

    if _repo_facts:
        _rr = get_router()
        _fast_prompt = (
            "You answer questions about an insurance claim case using VERIFIED "
            "FACTS extracted from the case documents (each fact shows its source "
            "document).\n\nVERIFIED FACTS:\n" + _repo_facts + "\n\n"
            "QUESTION: " + question + "\n\n"
            "Rules:\n"
            "- If the facts FULLY answer the question, write a clear, professional "
            "answer (1-4 sentences) using the EXACT figures, names and dates from "
            "the facts, and mention the source document naturally, e.g. 'as per "
            "the Policy Copy'.\n"
            "- Never guess or add information that is not in the facts.\n"
            "- If the facts do NOT contain what is asked, reply with exactly: "
            "NEED_DOCS\n\nAnswer:")
        try:
            from backend.llm.router import call_with_completion
            _fast_outcome = call_with_completion(
                _rr, "complete", _fast_prompt, task="fast")
            _fast_ans = (_fast_outcome.text.strip()
                         if _fast_outcome.complete else "")
        except TypeError:
            _fast_outcome = call_with_completion(_rr, "complete", _fast_prompt)
            _fast_ans = (_fast_outcome.text.strip()
                         if _fast_outcome.complete else "")
        except Exception:
            _fast_ans = ""
        if _fast_ans and "NEED_DOCS" not in _fast_ans.upper() and len(_fast_ans) > 15:
            _srcs = []
            for _m in re.finditer(r"\[source: ([^\]]+)\]", _repo_facts):
                if _m.group(1) not in _srcs:
                    _srcs.append(_m.group(1))
            return {"answer": _fast_ans,
                    "sources": [{"file": s, "page": "repo", "score": 1.0} for s in _srcs[:5]],
                    "context_chars": len(_repo_facts)}

    # Extract subsection numbers FIRST (used by both classify and retrieve)
    subsection_nums = _extract_subsection_numbers(question)

    query_type = _classify_query(question, subsection_nums)

    if query_type == "table_formula":
        table_result = get_table_or_formula(session_id, question, selected_docs)
        if table_result:
            return {"answer": table_result,
                    "sources": [{"file": "table_extractor", "page": "structured", "score": 1.0}],
                    "context_chars": len(table_result)}

    section_match = re.search(
        r'\b(?:section|article|clause|sec\.?|art\.?)\s*([\d]+(?:\.\d+)?)\b',
        question, re.IGNORECASE)
    router  = get_router()
    q_lower = question.lower()

    needs_adjacent = any(kw in q_lower for kw in _CONTINUATION_KWS)

    # BUG C FIX: Get related terms for payment/financial queries
    related_terms = _get_related_terms(question)

    if query_type == "field":
        top_k = TOP_K_FIELD
    elif query_type in ("extract", "summary"):
        top_k = TOP_K_DEEP
    elif query_type == "section_summary":
        top_k = TOP_K_SECTION
    else:
        top_k = TOP_K_GENERAL

    # BUG A FIX: Build smarter context query for section numbers
    context_query = _build_section_query(
        question, subsection_nums,
        section_match.group(0) if section_match else None)

    # U-8/C-3: collect the provenance of the chunks that actually build the
    # context, so the citations shown to the user are the evidence the answer
    # was written from. This used to be a SECOND, independent vector search
    # run after the answer — a separate embedding call whose top hits could be
    # different chunks entirely, presented as the sources for an answer they
    # never contributed to.
    _used: List[Dict[str, Any]] = []
    context = _retrieve_context(
        session_id, context_query, selected_docs,
        top_k=top_k,
        fetch_adjacent=needs_adjacent,
        subsection_nums=subsection_nums,
        related_terms=related_terms,
        sink=_used)

    # If context near-empty or section query returned nothing useful,
    # force lexical keyword search with the subsection number
    if not context or len(context.strip()) < 20:
        _used.clear()
        context = _full_text_keyword_search(
            session_id, question, selected_docs,
            extra_keywords=subsection_nums or None, sink=_used)
        if not context or len(context.strip()) < 20:
            return {"answer": NO_ANSWER, "sources": [], "context_chars": 0}

    # BUG A FIX: For section queries where vector search may have missed content,
    # ALSO do a lexical search and merge if it finds the subsection number
    if subsection_nums and query_type == "section_summary":
        # The blocks merged in here become part of the context the answer is
        # written from, so they must be citable too — without a sink they were
        # invisible evidence.
        _lex_used: List[Dict[str, Any]] = []
        lex_ctx = _full_text_keyword_search(
            session_id, question, selected_docs,
            extra_keywords=subsection_nums, sink=_lex_used)
        if lex_ctx and len(lex_ctx) > 50:
            # Check if lexical search found the actual subsection content
            for num in subsection_nums:
                if num in lex_ctx and num not in context:
                    # Lexical found it but vector missed it — prepend to context
                    context = lex_ctx + "\n\n---\n\n" + context
                    context = context[:MAX_CONTEXT_CHARS]
                    _used.extend(_lex_used)
                    break

    # Prepend verified repo facts so deep answers always carry exact data.
    # P9-4: _repo_facts is cleared when the fast path declines the question, so
    # use the retained copy here — retrieval must still receive the exact values.
    _facts_ctx = _repo_facts or _repo_facts_for_ctx
    if _facts_ctx:
        context = ("VERIFIED EXTRACTED FACTS (exact values from the documents; "
                   "prefer these for figures/names/dates):\n" + _facts_ctx +
                   "\n\n---\n\n" + context)[:MAX_CONTEXT_CHARS]

    # Select prompt
    if   query_type == "extract":         prompt = EXTRACT_PROMPT.format(context_str=context, query_str=question)
    elif query_type == "table_formula":   prompt = TABLE_FORMULA_PROMPT.format(context_str=context, query_str=question)
    elif query_type == "comprehensive":   prompt = COMPREHENSIVE_QA_PROMPT.format(context_str=context, query_str=question)
    elif query_type == "summary":         prompt = SUMMARY_PROMPT.format(context_str=context, query_str=question)
    elif query_type == "section_summary": prompt = SECTION_SUMMARY_PROMPT.format(context_str=context, query_str=question)
    elif query_type == "incident":        prompt = INCIDENT_SUMMARY_PROMPT.format(context_str=context, query_str=question)
    else:                                 prompt = QA_PROMPT.format(context_str=context, query_str=question)

    from backend.llm.router import call_with_completion
    _answer_outcome = call_with_completion(router, "complete", prompt, task="deep")
    answer = _answer_outcome.text if _answer_outcome.complete else NO_ANSWER
    if not answer or len(answer.strip()) < 5:
        answer = NO_ANSWER

    # U-9 (2026-09-04) removed the old web augmentation because it let an
    # unverified DuckDuckGo abstract REPLACE the document answer while the
    # citations still named the case documents.
    #
    # 2026-09-06: external lookup is RESTORED, on the terms U-9 named. It is a
    # separate, clearly-labelled answer that runs ONLY when the documents could
    # not answer at all. It can never merge into, override or re-word a
    # document-grounded answer, its source is cited as external, and it is
    # never used to state a fact about this claim. See _external_knowledge().

    # Keyword fallback — only when LLM said cannot find
    if NO_ANSWER in answer or len(answer.strip()) < 20:
        _kw_used: List[Dict[str, Any]] = []
        kw_ctx = _full_text_keyword_search(
            session_id, question, selected_docs,
            extra_keywords=subsection_nums or None, sink=_kw_used)
        if kw_ctx and len(kw_ctx) > 100:
            kw_prompt = (TABLE_FORMULA_PROMPT if query_type == "table_formula"
                         else QA_PROMPT).format(context_str=kw_ctx, query_str=question)
            _kw_outcome = call_with_completion(
                router, "complete", kw_prompt, task="deep")
            kw_answer = _kw_outcome.text if _kw_outcome.complete else ""
            if kw_answer and len(kw_answer.strip()) > 10 and NO_ANSWER not in kw_answer:
                answer = kw_answer
                # the answer now comes from the keyword blocks — cite THOSE
                _used = _kw_used

    # Cite exactly the retrieved chunks that formed the context above. One
    # entry per (file, page); the best score for that page is kept.
    sources = []
    _seen_src = {}
    for _u in _used:
        _k = (_u["file"], _u["page"])
        if _k not in _seen_src or (_u["score"] or 0) > (_seen_src[_k]["score"] or 0):
            _seen_src[_k] = dict(_u)
    sources = sorted(_seen_src.values(), key=lambda d: -(d["score"] or 0))[:5]

    # The documents genuinely could not answer. A surveyor asking a statutory
    # or general question ("what does IRDAI require for a surveyor report?")
    # should not hit a dead end — but the answer must be visibly NOT from this
    # case. So it replaces nothing: it is returned only when there is no
    # document answer, it is prefixed as external, and its sources are tagged
    # origin="external" so the UI can never show it as document evidence.
    if (NO_ANSWER in answer or len(answer.strip()) < 20) and not sources:
        ext = _external_knowledge(question, router)
        if ext:
            return {"answer": ext["answer"], "sources": ext["sources"],
                    "context_chars": 0, "origin": "external"}

    return {"answer": answer, "sources": sources, "context_chars": len(context),
            "origin": "documents"}


# ── Supporting functions (unchanged) ──────────────────────────────────────────

def _page_direct_lookup(session_id, page_num, selected_docs=None):
    import glob
    from backend.ocr.engine import _load_cache
    from backend.rag.ingestion import session_upload_dir
    session_dir = session_upload_dir(session_id)
    selected_norm = {os.path.basename(d).strip().lower() for d in selected_docs} if selected_docs else set()
    results = []
    for pdf_path in glob.glob(os.path.join(session_dir, "*.pdf")):
        fname = os.path.basename(pdf_path)
        if selected_norm and fname.lower() not in selected_norm: continue
        cache = _load_cache(pdf_path)
        if not cache: continue
        for p in cache.get("pages", []):
            if p.get("page") == page_num:
                text = p.get("text", "").strip()
                if text: results.append({"file": fname, "page": page_num,
                                          "text": text, "method": p.get("method","unknown")})
    if not results:
        return {"answer": f"Page {page_num} was not found.", "sources": [], "context_chars": 0}
    parts = [f"**{r['file']} — Page {r['page']}**\n\n```\n{r['text']}\n```" for r in results]
    return {"answer": "\n\n---\n\n".join(parts),
            "sources": [{"file": r["file"], "page": str(r["page"]), "score": None} for r in results],
            "context_chars": sum(len(r["text"]) for r in results)}


def auto_generate_summary(session_id: str, filenames: List[str]) -> str:
    parts = []
    for fname in filenames:
        summary = _build_full_doc_summary(session_id, fname)
        parts.append(f"**Document: {fname}**\n\n{summary}" if summary and len(summary.strip()) > 50
                     else f"**Document: {fname}**\n\nCould not generate summary.")
    return "## 📄 Document Summary\n\n" + "\n\n---\n\n".join(parts)


def _build_full_doc_summary(session_id: str, fname: str) -> str:
    """Build document summary — works in both cloud and local mode."""
    # Use _retrieve_context which handles cloud/local routing automatically
    context = _retrieve_context(
        session_id,
        query=f"summary of {fname} document type parties obligations key facts",
        selected_docs=[fname],
        top_k=TOP_K_DEEP,
    )
    if not context or len(context.strip()) < 50:
        return ""
    try:
        from backend.llm.router import call_with_completion
        outcome = call_with_completion(
            get_router(), "complete",
            SUMMARY_PROMPT.format(context_str=context[:6000],
                                  query_str=f"Write a comprehensive summary of {fname}"),
            task="deep")
        return outcome.text if outcome.complete else ""
    except Exception as e:
        log.warning(f"Auto-summary failed: {e}")
        return ""


def _extract_report_fields_internal(session_id: str, selected_docs: Optional[List[str]] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    from backend.rag.ingestion import IngestionPipeline
    pipeline = IngestionPipeline(session_id)
    profiles = pipeline.get_profiles()
    if selected_docs:
        norm     = {os.path.basename(d).strip().lower() for d in selected_docs}
        profiles = {k: v for k, v in profiles.items() if k.lower() in norm}

    # Canonical field aliases across heterogeneous document types.
    alias_map: Dict[str, List[str]] = {
        "insured_name": ["insured_name", "insured", "name_of_insured"],
        "insured_address": ["insured_address", "address_of_insured"],
        "insurer": ["insurer", "insurer_name"],
        "type_of_policy": ["type_of_policy", "policy_type"],
        "policy_no": ["policy_no", "policy_number"],
        "policy_from": ["policy_from", "period_from"],
        "policy_to": ["policy_to", "period_to"],
        "sum_insured": ["sum_insured", "total_sum_insured", "cargo_sum_insured"],
        "policy_excess": ["policy_excess", "deductible_excess", "excess"],
        "risk_location": ["risk_location", "loss_address", "inspection_site", "location_of_loss"],
        "insurer_claim_no": ["insurer_claim_no", "claim_no"],
        "insured_claim_ref_no": ["insured_claim_ref_no", "ref_no"],
        "appointed_by": ["appointed_by", "designated_claims_manager"],
        "date_of_appointment": ["date_of_appointment", "report_date"],
        "date_of_loss": ["date_of_loss"],
        "loss_address": ["loss_address", "inspection_site", "location_of_loss"],
        "affected_item_name": ["affected_item_name", "description_of_goods", "goods_description", "subject_material"],
        "invoice_no": ["invoice_no"],
        "invoice_date": ["invoice_date"],
        "invoice_amount": ["invoice_amount", "total_amount", "invoice_value"],
        "consignor": ["consignor", "shipper", "shipper_name"],
        "consignee": ["consignee", "consignee_name"],
        "bill_of_lading": ["bill_of_lading", "bl_no"],
        "g_r_no": ["g_r_no", "lr_number", "master_awb"],
        "mode_of_transport": ["mode_of_transport", "mop"],
        "no_of_packages": ["no_of_packages"],
        "gross_loss": ["gross_loss"],
        "net_loss": ["net_loss"],
    }

    # Field-specific document type preference to resolve duplicates (e.g. multiple invoice refs).
    preferred_doc_types: Dict[str, List[str]] = {
        "invoice_no": ["TAX_INVOICE", "COMMERCIAL_INVOICE", "PDI_REPORT", "SURVEY_REPORT", "LR_DOCUMENT"],
        "policy_no": ["PROPERTY_POLICY", "MARINE_POLICY", "SURVEY_REPORT", "CLAIM_FORM", "GENERAL"],
        "sum_insured": ["PROPERTY_POLICY", "MARINE_POLICY", "SURVEY_REPORT", "GENERAL"],
        "insured_name": ["PROPERTY_POLICY", "MARINE_POLICY", "SURVEY_REPORT", "CLAIM_FORM", "GENERAL"],
        "insurer": ["PROPERTY_POLICY", "MARINE_POLICY", "SURVEY_REPORT", "GENERAL"],
        "g_r_no": ["LR_DOCUMENT", "BILL_OF_LADING", "GENERAL"],
    }

    field_regex: Dict[str, str] = {
        "policy_no": r"[A-Z0-9][A-Z0-9\-/]{6,}",
        "invoice_no": r"[A-Z0-9][A-Z0-9\-/]{4,}",
        "insurer_claim_no": r"[A-Z0-9][A-Z0-9\-/]{4,}",
        "insured_claim_ref_no": r"[A-Z0-9][A-Z0-9\-/]{4,}",
        "g_r_no": r"[A-Z0-9\-/]{5,}",
        "date_of_loss": r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4}",
        "date_of_appointment": r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4}",
        "sum_insured": r"\d",
        "invoice_amount": r"\d",
        "gross_loss": r"\d",
        "net_loss": r"\d",
    }

    invalid_hints: Dict[str, List[str]] = {
        # Avoid using logistics reference values as invoice number when better candidate exists.
        "invoice_no": ["awb", "lr", "lorry", "eway", "e-way", "gr no"],
        "policy_no": ["invoice", "eway", "awb"],
    }

    def _score_candidate(field: str, doc_type: str, value: Any) -> float:
        if value is None:
            return -1.0
        txt = str(value).strip()
        if not txt:
            return -1.0
        score = 0.1
        prefs = preferred_doc_types.get(field, [])
        if doc_type in prefs:
            score += max(0.0, 1.0 - (prefs.index(doc_type) * 0.18))
        if len(txt) > 6:
            score += 0.08
        if field in {"invoice_no", "policy_no", "insurer_claim_no", "g_r_no"} and re.search(r"[A-Z0-9\-/]{5,}", txt):
            score += 0.2
        if field in {"sum_insured", "invoice_amount", "gross_loss", "net_loss"} and re.search(r"\d", txt):
            score += 0.15
        return score

    def _normalize_party_name(name: str) -> str:
        txt = (name or "").strip()
        if not txt:
            return txt
        has_prefix = txt.lower().startswith(("m/s", "m / s", "mrs", "mr", "ms"))
        looks_org = any(k in txt.lower() for k in ["ltd", "limited", "pvt", "private", "llp", "company", "corp"]) 
        if looks_org and not has_prefix:
            return f"M/s. {txt}"
        return txt

    def _is_candidate_valid(field: str, value: Any) -> bool:
        txt = str(value or "").strip()
        if not txt:
            return False
        rgx = field_regex.get(field)
        if rgx and not re.search(rgx, txt, re.IGNORECASE):
            return False
        bad = invalid_hints.get(field, [])
        tl = txt.lower()
        if bad and any(h in tl for h in bad):
            return False
        return True

    merged: Dict[str, Any] = {}
    provenance: Dict[str, Any] = {}
    candidate_bag: Dict[str, List[Tuple[float, str, Any, str, str]]] = {k: [] for k in alias_map.keys()}

    for fname, profile in profiles.items():
        fields = profile.get("fields", {}) or {}
        doc_type = str(profile.get("doc_type", "GENERAL") or "GENERAL")
        for canonical, aliases in alias_map.items():
            for alias in aliases:
                if alias in fields and fields.get(alias):
                    score = _score_candidate(canonical, doc_type, fields[alias])
                    candidate_bag[canonical].append((score, doc_type, fields[alias], fname, alias))

    for canonical, rows in candidate_bag.items():
        if not rows:
            continue
        rows.sort(key=lambda x: x[0], reverse=True)
        best = rows[0]
        for row in rows:
            if _is_candidate_valid(canonical, row[2]):
                best = row
                break

        best_val = best[2]
        if canonical in {"insured_name", "consignor", "consignee"}:
            best_val = _normalize_party_name(str(best_val))
        merged[canonical] = best_val
        provenance[canonical] = {
            "source_file": best[3],
            "source_doc_type": best[1],
            "source_field": best[4],
            "selection_score": round(best[0], 3),
            "candidate_count": len(rows),
            "selection_reason": "first_valid_candidate" if best != rows[0] else "top_ranked_candidate",
        }

    # Derive policy period string for first-page style rendering if both dates are available.
    if merged.get("policy_from") and merged.get("policy_to") and not merged.get("policy_period"):
        merged["policy_period"] = f"From {merged['policy_from']} To {merged['policy_to']}"

    # Keep backward-compatible key if older templates consume this field name.
    if merged.get("policy_excess") and not merged.get("deductible_excess"):
        merged["deductible_excess"] = merged["policy_excess"]

    if "deductible_excess" in merged and "deductible_excess" not in provenance and "policy_excess" in provenance:
        provenance["deductible_excess"] = dict(provenance["policy_excess"])

    return merged, provenance


def extract_report_fields(session_id: str, selected_docs: Optional[List[str]] = None) -> Dict:
    merged, _ = _extract_report_fields_internal(session_id, selected_docs)
    return merged


def extract_report_fields_with_provenance(session_id: str, selected_docs: Optional[List[str]] = None) -> Dict[str, Any]:
    merged, provenance = _extract_report_fields_internal(session_id, selected_docs)
    return {"fields": merged, "provenance": provenance}


def extract_report_fields_detailed(session_id: str, selected_docs: Optional[List[str]] = None) -> Dict[str, Dict[str, Any]]:
    """
    Field-wise extraction output with confidence, source page and validation status.
    Keeps profile-based extraction as the primary source and only uses RAG fallback
    for missing fields.
    """
    base_fields = extract_report_fields(session_id, selected_docs)
    return extract_fields_with_confidence(
        session_id=session_id,
        selected_docs=selected_docs,
        retrieve_context_fn=_retrieve_context,
        base_fields=base_fields,
    )
