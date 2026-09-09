"""
embedding_factory.py — AKG AI ClaimBrain v7.0
===============================================
Upgraded embedding model for better document retrieval.

v6.x used: BAAI/bge-small-en-v1.5 (33M params, 384-dim)
  - Good general-purpose, but misses insurance/legal domain terms
  - No domain fine-tuning

v7.0 uses: BAAI/bge-base-en-v1.5 (110M params, 768-dim)
  - Better semantic understanding of domain-specific terms
  - Higher dimensional vectors = better similarity discrimination
  - Still runs efficiently on CPU (100ms/chunk vs 40ms for small)
  - Still fits in 16GB RAM with room for LLMs

ALTERNATIVE if bge-base is too slow: sentence-transformers/all-MiniLM-L6-v2
  → Set EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2 in .env

CHUNKING STRATEGY CHANGE (v7.0):
  - Chunk size: 800 → 1200 chars (more context per chunk for insurance docs)
  - Overlap: 120 → 200 chars (better context continuity across clause boundaries)
  - Semantic chunking: splits at paragraph/section boundaries, not mid-sentence
"""
from __future__ import annotations
import logging
import os
import threading

from backend.env_loader import load_project_env
load_project_env()

log = logging.getLogger(__name__)

_MODEL = None
_LOCK  = threading.Lock()


# ─── Cloud mode: OpenAI text-embedding-3-large ────────────────────────────────
_INPUT_TOKEN_LIMIT = 8000          # API hard cap is 8192/input — keep margin
_tiktoken_enc = None

def _truncate_to_input_limit(text: str) -> str:
    """OpenAI embeddings reject any single input over 8192 tokens
    ("Invalid 'input[N]': maximum input length is 8192 tokens").
    Oversized chunks only occur for pathological pages (giant OCR pages,
    whole-document PyMuPDF fallbacks); truncating them is safe — the chunk
    still embeds and remains retrievable.
    Uses exact tiktoken counting when available; otherwise a script-aware
    character heuristic (Devanagari/Indic text costs ~1-2 chars per token,
    English ~4, so a plain char cap would still overflow on Hindi pages)."""
    if not text:
        return text
    global _tiktoken_enc
    try:
        if _tiktoken_enc is None:
            import tiktoken
            _tiktoken_enc = tiktoken.get_encoding("cl100k_base")
        toks = _tiktoken_enc.encode(text)
        if len(toks) <= _INPUT_TOKEN_LIMIT:
            return text
        log.warning("embedding input truncated: %d -> %d tokens", len(toks), _INPUT_TOKEN_LIMIT)
        return _tiktoken_enc.decode(toks[:_INPUT_TOKEN_LIMIT])
    except Exception:
        pass
    # heuristic fallback: chars-per-token depends on script mix
    sample = text[:4000]
    non_ascii = sum(1 for c in sample if ord(c) > 127) / max(1, len(sample))
    # worst-case ratios: Indic scripts can hit ~1 char/token, dense English ~2.8
    chars_per_tok = 1.0 if non_ascii > 0.3 else 2.8
    max_chars = int(_INPUT_TOKEN_LIMIT * chars_per_tok)
    if len(text) <= max_chars:
        return text
    log.warning("embedding input truncated (heuristic): %d -> %d chars", len(text), max_chars)
    return text[:max_chars]



# ─────────────────────────────────────────────────────────────────────────────
# Embedding reuse by content hash (P1-G, 2026-09-06)
#
# Re-uploading a document that has not changed produced the same chunk texts
# and paid to embed every one of them again — and U-15 deletes the file's
# previous points before re-storing, so the old vectors could not be reused
# either. A chunk's vector is a pure function of (text, model, dimensions), so
# it is cached on exactly that.
#
# The key includes the model name and the dimension count: changing either
# changes the vector, and a stale one would be silently wrong rather than
# merely stale. Nothing else about the document is part of the key, so the same
# clause appearing in a second case is a free hit as well.
#
# SQLite, in the existing storage directory. No new dependency, safe across the
# ingestion thread pool, and one row per distinct chunk.
# ─────────────────────────────────────────────────────────────────────────────
_EMB_CACHE_ON = os.getenv("EMBED_CACHE_ENABLED", "true").strip().lower() \
    not in ("0", "false", "no")
_emb_cache_lock = threading.Lock()
_emb_cache_conn = None
_EMB_STATS = {"hits": 0, "misses": 0}


def _emb_db():
    global _emb_cache_conn
    if _emb_cache_conn is not None:
        return _emb_cache_conn
    import sqlite3
    base = os.getenv("STORAGE_DIR", "./storage")
    if not os.path.isabs(base):
        try:
            from backend.rag.ingestion import PROJECT_ROOT
            base = os.path.join(PROJECT_ROOT, base)
        except Exception:
            base = os.path.abspath(base)
    os.makedirs(base, exist_ok=True)
    conn = sqlite3.connect(os.path.join(base, "embed_cache.db"),
                           timeout=15, check_same_thread=False)
    conn.execute("CREATE TABLE IF NOT EXISTS embeddings ("
                 "key TEXT PRIMARY KEY, vec TEXT NOT NULL, ts REAL NOT NULL)")
    conn.commit()
    _emb_cache_conn = conn
    return conn


def _emb_key(text: str, model: str, dim: int) -> str:
    import hashlib
    h = hashlib.sha256()
    h.update(f"{model}\x00{dim}\x00".encode("utf-8"))
    h.update((text or "").encode("utf-8", "replace"))
    return h.hexdigest()


def _emb_cache_get(keys):
    """{key: vector} for the keys already embedded under this model+dim."""
    if not _EMB_CACHE_ON or not keys:
        return {}
    import json as _j
    out = {}
    try:
        with _emb_cache_lock:
            conn = _emb_db()
            uniq = list(dict.fromkeys(keys))
            for i in range(0, len(uniq), 400):
                part = uniq[i:i + 400]
                q = "SELECT key, vec FROM embeddings WHERE key IN (%s)" % \
                    ",".join("?" * len(part))
                for k, v in conn.execute(q, part):
                    try:
                        out[k] = _j.loads(v)
                    except Exception:
                        continue
    except Exception as e:
        log.debug("embedding cache read skipped: %s", e)
    return out


def _emb_cache_put(pairs):
    if not _EMB_CACHE_ON or not pairs:
        return
    import json as _j, time as _t
    try:
        with _emb_cache_lock:
            conn = _emb_db()
            conn.executemany(
                "INSERT OR REPLACE INTO embeddings (key, vec, ts) VALUES (?,?,?)",
                [(k, _j.dumps(v), _t.time()) for k, v in pairs])
            conn.commit()
    except Exception as e:
        log.debug("embedding cache write skipped: %s", e)


def get_embed_cache_stats() -> dict:
    return dict(_EMB_STATS)


class _OpenAIEmbedding:
    """Wraps OpenAI /v1/embeddings using stdlib urllib — no httpx dependency."""
    def __init__(self):
        self.model_name = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-large")
        self._dim       = int(os.getenv("OPENAI_EMBEDDING_DIMENSIONS", "3072"))
        self._api_key   = os.getenv("OPENAI_API_KEY", "")
        # "dimensions" param only supported by v3 models (text-embedding-3-*)
        self._supports_dimensions = "3" in self.model_name
        log.info(f"OpenAI embedding model: {self.model_name} ({self._dim}d)")

    def _call(self, texts):
        import json as _json, urllib.request, urllib.error
        # OpenAI limit: 8192 tokens per input.
        # Dense/non-ASCII text can be ~3 chars/token → 20000 chars = ~6700 tokens (safe).
        # Oversized texts are split into sub-chunks, each embedded separately,
        # then averaged → single vector that represents the FULL text, nothing lost.
        _MAX_CHARS = 20_000
        _OVERLAP   = 1_500

        # Build a parallel index: for each position in `clean`,
        # record how many sub-chunks it contributes and their indices in raw_inputs.
        clean = []          # flat list of strings sent to OpenAI
        chunk_map = []      # [(original_index, sub_count)] for reassembly

        for orig_idx, t in enumerate(texts):
            s = str(t).strip() or "."
            if len(s) <= _MAX_CHARS:
                clean.append(s)
                chunk_map.append((orig_idx, 1))
            else:
                # Split with overlap so boundary context is not lost
                subs = []
                start = 0
                while start < len(s):
                    end = start + _MAX_CHARS
                    subs.append(s[start:end])
                    if end >= len(s):
                        break
                    start = end - _OVERLAP
                for sub in subs:
                    clean.append(sub)
                chunk_map.append((orig_idx, len(subs)))
                log.debug(f"Split oversized chunk ({len(s)} chars) into {len(subs)} sub-chunks")

        payload = {"model": self.model_name, "input": clean}
        # Only include dimensions for models that support it (v3 models)
        if self._supports_dimensions:
            payload["dimensions"] = self._dim

        data = _json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            "https://api.openai.com/v1/embeddings",
            data=data, method="POST",
            headers={"Authorization": f"Bearer {self._api_key}",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = _json.loads(resp.read().decode("utf-8"))
            items = sorted(result["data"], key=lambda x: x["index"])
            flat_vecs = [it["embedding"] for it in items]

            # Reassemble: average sub-chunk embeddings → one vector per original text
            final_vecs = []
            flat_idx = 0
            for orig_idx, sub_count in chunk_map:
                if sub_count == 1:
                    final_vecs.append(flat_vecs[flat_idx])
                    flat_idx += 1
                else:
                    # Average all sub-chunk vectors element-wise
                    sub_vecs = flat_vecs[flat_idx: flat_idx + sub_count]
                    dim = len(sub_vecs[0])
                    avg = [sum(sv[d] for sv in sub_vecs) / sub_count for d in range(dim)]
                    final_vecs.append(avg)
                    flat_idx += sub_count
            return final_vecs
        except urllib.error.HTTPError as e:
            body = ""
            try: body = e.read().decode()[:300]
            except Exception: pass
            raise RuntimeError(f"OpenAI Embeddings HTTP {e.code}: {body}") from e

    # Both single-text entry points go through the batch path so they share the
    # content-hash cache. A query embedding is usually unique, but the repeated
    # ones — subsection numbers, related terms, domain vocabulary, the same
    # question asked twice — stop being re-billed.
    def get_text_embedding(self, text):          return self.get_text_embedding_batch([text])[0]
    def get_query_embedding(self, query):        return self.get_text_embedding_batch([query])[0]
    def get_text_embedding_batch(self, texts, **kw):
        """Token-aware batching. Fixes two bugs in the old loop
        (step 20 / slice 256): (1) overlapping windows re-embedded every chunk
        ~13x and could exceed OpenAI's 300,000-tokens-per-request cap on big
        cases ("Requested 1,814,717 tokens" -> HTTP 400, indexing dies);
        (2) the returned vector list was longer than `texts`, so downstream
        zip(nodes, embeddings) silently paired chunks with WRONG vectors.
        Now: consecutive non-overlapping batches, capped by BOTH item count
        and an estimated token budget, so one request never breaches the API
        limit regardless of chunk size (OCR pages can be huge)."""
        MAX_ITEMS  = 64
        MAX_TOKENS = 200_000          # est. budget per request (limit 300k)
        prepared = [_truncate_to_input_limit(t) for t in texts]
        # P1-G: a vector is a pure function of (text, model, dimensions), so
        # anything embedded before under the SAME model and dimensions is
        # reused instead of re-billed. Re-uploading an unchanged document now
        # costs nothing to embed.
        keys = [_emb_key(t, self.model_name, self._dim) for t in prepared]
        cached = _emb_cache_get(keys)
        todo = [i for i, k in enumerate(keys) if k not in cached]
        _EMB_STATS["hits"] += len(prepared) - len(todo)
        _EMB_STATS["misses"] += len(todo)
        if cached and len(todo) < len(prepared):
            log.info("embedding cache: %d/%d chunks reused",
                     len(prepared) - len(todo), len(prepared))
        fresh: list = []
        batch, batch_tok, batch_idx = [], 0, []
        for i in todo:
            t = prepared[i]
            est = max(1, len(t) // 3)  # conservative chars->tokens estimate
            if batch and (len(batch) >= MAX_ITEMS or batch_tok + est > MAX_TOKENS):
                fresh.extend(zip(batch_idx, self._call(batch)))
                batch, batch_tok, batch_idx = [], 0, []
            batch.append(t); batch_tok += est; batch_idx.append(i)
        if batch:
            fresh.extend(zip(batch_idx, self._call(batch)))
        by_index = dict(fresh)
        _emb_cache_put([(keys[i], v) for i, v in fresh])
        out = [by_index[i] if i in by_index else cached[keys[i]]
               for i in range(len(prepared))]
        assert len(out) == len(texts), f"embedding count mismatch {len(out)} != {len(texts)}"
        return out
    @property
    def embed_dim(self): return self._dim


def get_embed_dim() -> int:
    """Return embedding dimension without loading model (used by Qdrant setup)."""
    if os.getenv("LLM_MODE","local").lower() == "cloud":
        return int(os.getenv("OPENAI_EMBEDDING_DIMENSIONS","3072"))
    name = os.getenv("EMBEDDING_MODEL","BAAI/bge-base-en-v1.5")
    if "large" in name.lower(): return 1024
    if "small" in name.lower(): return 384
    return 768


def get_embedding_model():
    global _MODEL
    if _MODEL is not None:
        return _MODEL
    with _LOCK:
        if _MODEL is not None:
            return _MODEL

        if os.getenv("LLM_MODE","local").lower() == "cloud":
            _MODEL = _OpenAIEmbedding()
            return _MODEL

        # ─── Local mode: HuggingFace (only used when LLM_MODE=local) ────────────
        # These imports are inside the branch so they never execute in cloud mode.
        # If the packages are not installed and local mode is somehow triggered,
        # a clear RuntimeError is raised instead of a cryptic ImportError.
        try:
            import torch  # noqa: F401 — only needed locally
            from llama_index.embeddings.huggingface import HuggingFaceEmbedding
        except ImportError as exc:
            raise RuntimeError(
                "Local embedding mode requires 'torch' and "
                "'llama-index-embeddings-huggingface'. "
                "Either set LLM_MODE=cloud in .env or install: "
                "pip install torch llama-index-embeddings-huggingface"
            ) from exc

        name   = os.getenv("EMBEDDING_MODEL", "BAAI/bge-base-en-v1.5")
        req    = os.getenv("EMBEDDING_DEVICE", "cpu").lower()
        device = (("cuda" if torch.cuda.is_available() else "cpu") if req == "auto" else req)
        batch  = int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))

        log.info(f"Loading embedding model: {name} on {device} (batch={batch})")
        _MODEL = HuggingFaceEmbedding(
            model_name=name,
            embed_batch_size=batch,
            device=device,
        )
        log.info(f"Embedding model ready: {name}")
    return _MODEL
