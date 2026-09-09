# hybrid_retrieval.py


from __future__ import annotations

import json
import logging
import math
import os
import re

import time
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

from backend.rag.ingestion import sanitize_id
from backend.vectordb.qdrant_manager import get_qdrant_client

log = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_.%-]+")
_STOP_WORDS = {
    "the", "is", "are", "a", "an", "to", "of", "and", "in", "on", "for", "what", "which",
    "where", "when", "show", "tell", "give", "from", "with", "all", "this", "that", "please",
}


@dataclass
class CandidateChunk:
    text: str
    page: int
    file_name: str
    vector_score: float = 0.0
    lexical_score: float = 0.0
    rerank_score: float = 0.0
    hybrid_score: float = 0.0


_LEXICAL_CACHE: Dict[str, Dict[str, Any]] = {}
_RERANKER_MODEL = None
_RERANKER_MODEL_NAME = ""


def _tokenize(text: str) -> List[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text) if len(t) >= 2 and t.lower() not in _STOP_WORDS]


def _safe_get_payload_text(payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    if "_node_content" in payload:
        try:
            node = json.loads(payload.get("_node_content") or "{}")
            text = (node.get("text") or "").strip()
            meta = node.get("metadata") or {}
            return text, meta
        except Exception:
            pass

    text = (payload.get("text") or payload.get("content") or "").strip()
    return text, payload


def invalidate_lexical_cache(collection: Optional[str] = None) -> None:
    """Drop the cached BM25 corpus for a case (or all cases).

    2026-09-05: this 300-second cache was never invalidated by anything. After
    a corrected document was re-uploaded — or a workspace cleared — the keyword
    fallback kept answering from the SUPERSEDED chunks for up to five minutes,
    which is precisely what U-15's stale-vector delete exists to prevent. It is
    collection-scoped, so it never leaked across cases; it leaked across
    VERSIONS of the same case.
    """
    if collection:
        _LEXICAL_CACHE.pop(collection, None)
    else:
        _LEXICAL_CACHE.clear()


def _scroll_all_points(collection: str) -> List[Tuple[str, Dict[str, Any]]]:
    ttl = int(os.getenv("HYBRID_CACHE_TTL_SEC", "300"))
    max_points = int(os.getenv("HYBRID_MAX_POINTS", "5000"))
    now = time.time()

    cached = _LEXICAL_CACHE.get(collection)
    if cached and now - cached.get("ts", 0) < ttl:
        return cached.get("items", [])

    client = get_qdrant_client()
    offset = None
    items: List[Tuple[str, Dict[str, Any]]] = []

    while True:
        points, next_offset = client.scroll(
            collection_name=collection,
            limit=256,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        if not points:
            break

        for p in points:
            payload = getattr(p, "payload", {}) or {}
            text, meta = _safe_get_payload_text(payload)
            if text:
                items.append((text, meta))
                if len(items) >= max_points:
                    break

        if len(items) >= max_points or next_offset is None:
            break
        offset = next_offset

    if len(items) >= max_points:
        log.warning("hybrid lexical corpus capped at %d chunks for '%s' — the "
                    "keyword fallback cannot see past it (raise HYBRID_MAX_POINTS)",
                    max_points, collection)
    _LEXICAL_CACHE[collection] = {"ts": now, "items": items}
    return items


def _bm25_scores(corpus_tokens: List[List[str]], query_tokens: List[str]) -> List[float]:
    if not corpus_tokens or not query_tokens:
        return []

    n_docs = len(corpus_tokens)
    avg_dl = sum(len(d) for d in corpus_tokens) / max(1, n_docs)
    doc_freq: Counter = Counter()

    for doc in corpus_tokens:
        for token in set(doc):
            doc_freq[token] += 1

    idf: Dict[str, float] = {}
    for token in query_tokens:
        df = doc_freq.get(token, 0)
        idf[token] = math.log(1 + (n_docs - df + 0.5) / (df + 0.5))

    k1 = float(os.getenv("HYBRID_BM25_K1", "1.2"))
    b = float(os.getenv("HYBRID_BM25_B", "0.75"))

    scores: List[float] = []
    for doc in corpus_tokens:
        tf = Counter(doc)
        dl = max(1, len(doc))
        score = 0.0
        for token in query_tokens:
            term_tf = tf.get(token, 0)
            if not term_tf:
                continue
            denom = term_tf + k1 * (1 - b + b * dl / max(1.0, avg_dl))
            score += idf[token] * ((term_tf * (k1 + 1)) / max(1e-9, denom))
        scores.append(score)

    return scores


def _normalize(scores: Iterable[float]) -> List[float]:
    values = list(scores)
    if not values:
        return []
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return [0.5 if hi > 0 else 0.0 for _ in values]
    return [(v - lo) / (hi - lo) for v in values]


def _text_signature(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())[:180]


def _score_boosts(text: str, query: str, subsection_nums: Optional[List[str]]) -> float:
    t = text.lower()
    q = query.lower()
    boost = 0.0

    if subsection_nums:
        for num in subsection_nums:
            if num in text:
                boost += 0.20

    if any(k in q for k in ["policy", "invoice", "claim", "gstin", "number", "no."]):
        if re.search(r"\b[A-Z0-9\-/]{6,}\b", text):
            boost += 0.08

    if any(k in q for k in ["amount", "gross loss", "premium", "tariff", "rate"]):
        if re.search(r"(?:rs\.?|₹)\s*[\d,]+\.?\d*", t):
            boost += 0.08

    return boost


def _as_int_page(meta: Dict[str, Any]) -> int:
    page = meta.get("page") or meta.get("page_label") or 0
    try:
        return int(page)
    except Exception:
        return 0


def _build_lexical_candidates(
    session_id: str,
    query: str,
    selected_docs: Optional[List[str]],
    subsection_nums: Optional[List[str]] = None,
) -> List[CandidateChunk]:
    collection = sanitize_id(session_id)
    items = _scroll_all_points(collection)
    if not items:
        return []

    selected_norm = {os.path.basename(d).strip().lower() for d in selected_docs} if selected_docs else set()

    texts: List[str] = []
    metas: List[Dict[str, Any]] = []
    for text, meta in items:
        file_name = (meta.get("file_name") or meta.get("source") or "").strip().lower()
        if selected_norm and file_name not in selected_norm:
            continue
        texts.append(text)
        metas.append(meta)

    if not texts:
        return []

    corpus_tokens = [_tokenize(t) for t in texts]
    query_tokens = _tokenize(query)
    for n in subsection_nums or []:
        query_tokens.extend(_tokenize(n))

    scores = _bm25_scores(corpus_tokens, query_tokens)
    if not scores:
        return []

    norm_scores = _normalize(scores)
    rows = list(enumerate(norm_scores))
    rows.sort(key=lambda x: x[1], reverse=True)

    limit = int(os.getenv("HYBRID_BM25_TOP_K", "35"))
    out: List[CandidateChunk] = []
    for idx, score in rows[:limit]:
        meta = metas[idx]
        out.append(
            CandidateChunk(
                text=texts[idx],
                page=_as_int_page(meta),
                file_name=(meta.get("file_name") or meta.get("source") or "unknown"),
                lexical_score=score,
            )
        )
    return out


def _build_regex_patterns(query: str, subsection_nums: Optional[List[str]]) -> List[re.Pattern]:
    patterns: List[re.Pattern] = []
    nums = subsection_nums or []
    for n in nums:
        try:
            patterns.append(re.compile(rf"\b{re.escape(n)}\b", re.IGNORECASE))
        except Exception:
            pass

    tokens = [t for t in _tokenize(query) if len(t) >= 4]
    for token in tokens[:8]:
        try:
            if token.isdigit():
                patterns.append(re.compile(rf"\b{re.escape(token)}\b", re.IGNORECASE))
            else:
                patterns.append(re.compile(rf"\b{re.escape(token)}\b", re.IGNORECASE))
        except Exception:
            pass

    # Common insurance identifier pattern support
    if any(k in query.lower() for k in ["policy", "invoice", "claim", "ref", "gstin"]):
        patterns.append(re.compile(r"\b[A-Z0-9][A-Z0-9\-/]{5,}\b", re.IGNORECASE))
    return patterns


def _build_regex_candidates(
    session_id: str,
    query: str,
    selected_docs: Optional[List[str]],
    subsection_nums: Optional[List[str]] = None,
) -> List[CandidateChunk]:
    collection = sanitize_id(session_id)
    items = _scroll_all_points(collection)
    if not items:
        return []

    selected_norm = {os.path.basename(d).strip().lower() for d in selected_docs} if selected_docs else set()
    patterns = _build_regex_patterns(query, subsection_nums)
    if not patterns:
        return []

    out: List[CandidateChunk] = []
    for text, meta in items:
        file_name = (meta.get("file_name") or meta.get("source") or "").strip().lower()
        if selected_norm and file_name not in selected_norm:
            continue

        match_count = 0
        for rgx in patterns:
            if rgx.search(text):
                match_count += 1

        if match_count <= 0:
            continue

        lexical = min(1.0, 0.45 + (0.1 * match_count))
        out.append(
            CandidateChunk(
                text=text,
                page=_as_int_page(meta),
                file_name=(meta.get("file_name") or meta.get("source") or "unknown"),
                lexical_score=lexical,
            )
        )

    out.sort(key=lambda c: c.lexical_score, reverse=True)
    return out[: int(os.getenv("HYBRID_REGEX_TOP_K", "25"))]


def _rerank_candidates(query: str, candidates: List[CandidateChunk]) -> List[CandidateChunk]:
    if not candidates:
        return candidates

    enabled = os.getenv("RERANKER_ENABLED", "true").lower() == "true"
    if not enabled:
        return candidates

    top_k = int(os.getenv("RERANKER_TOP_K", "30"))
    keep_n = int(os.getenv("RERANKER_KEEP_N", "5"))
    model_name = os.getenv("RERANKER_MODEL", "BAAI/bge-reranker-base")

    pool = candidates[:top_k]
    try:
        from sentence_transformers import CrossEncoder

        global _RERANKER_MODEL, _RERANKER_MODEL_NAME
        if _RERANKER_MODEL is None or _RERANKER_MODEL_NAME != model_name:
            _RERANKER_MODEL = CrossEncoder(model_name, max_length=512)
            _RERANKER_MODEL_NAME = model_name
        model = _RERANKER_MODEL
        pairs = [[query, c.text[:2500]] for c in pool]
        scores = model.predict(pairs)

        for c, s in zip(pool, scores):
            c.rerank_score = float(s)

        rs = _normalize([c.rerank_score for c in pool])
        for c, n in zip(pool, rs):
            c.rerank_score = n

    except Exception as e:
        log.warning("Reranker unavailable, falling back to lexical/vector fusion only: %s", e)

    pool.sort(key=lambda c: (c.rerank_score, c.hybrid_score), reverse=True)
    return pool[:keep_n]


def fuse_candidates(
    session_id: str,
    query: str,
    vector_candidates: List[Tuple[str, Dict[str, Any], float]],
    selected_docs: Optional[List[str]] = None,
    subsection_nums: Optional[List[str]] = None,
    enable_rerank: bool = True,
) -> List[CandidateChunk]:
    vector_weight = float(os.getenv("HYBRID_VECTOR_WEIGHT", "0.65"))
    lexical_weight = 1.0 - vector_weight

    merged: Dict[str, CandidateChunk] = {}

    vec_scores = [max(0.0, score) for _, _, score in vector_candidates]
    vec_norm = _normalize(vec_scores)

    for (text, meta, _), n_score in zip(vector_candidates, vec_norm):
        sig = _text_signature(text)
        if not sig:
            continue
        merged[sig] = CandidateChunk(
            text=text,
            page=_as_int_page(meta),
            file_name=(meta.get("file_name") or meta.get("source") or "unknown"),
            vector_score=n_score,
        )

    lexical_candidates = _build_lexical_candidates(session_id, query, selected_docs, subsection_nums)
    for c in lexical_candidates:
        sig = _text_signature(c.text)
        if sig in merged:
            merged[sig].lexical_score = max(merged[sig].lexical_score, c.lexical_score)
        else:
            merged[sig] = c

    # Regex-first exact candidate injection (policy numbers, invoice numbers, section refs)
    regex_candidates = _build_regex_candidates(session_id, query, selected_docs, subsection_nums)
    for c in regex_candidates:
        sig = _text_signature(c.text)
        if sig in merged:
            merged[sig].lexical_score = max(merged[sig].lexical_score, c.lexical_score)
        else:
            merged[sig] = c

    for c in merged.values():
        c.hybrid_score = (
            (vector_weight * c.vector_score)
            + (lexical_weight * c.lexical_score)
            + _score_boosts(c.text, query, subsection_nums)
        )

    combined = sorted(merged.values(), key=lambda x: x.hybrid_score, reverse=True)
    if enable_rerank:
        reranked = _rerank_candidates(query, combined)
        return reranked if reranked else combined[: int(os.getenv("HYBRID_FINAL_TOP_K", "5"))]
    return combined[: int(os.getenv("HYBRID_FINAL_TOP_K", "5"))]
