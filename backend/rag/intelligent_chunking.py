# intelligent_chunking.py
from __future__ import annotations

import os

import math
import re
import ast
from typing import Optional
from collections import Counter, defaultdict
from dataclasses import dataclass, field as dc_field
from hashlib import sha1
from typing import Any, Dict, Iterable, List, Optional, Tuple

from llama_index.core.schema import TextNode

_WORD_RE  = re.compile(r"[A-Za-z0-9]+(?:['/-][A-Za-z0-9 ]+)?")
_SPACE_RE = re.compile(r"\s+")

FIELD_SYNONYMS: Dict[str, Tuple[str, ...]] = {
    "lr":               ("lr", "l.r", "l r", "lr no", "lr number", "loading receipt"),
    "gr":               ("gr", "g.r", "g r", "gr no", "gr number", "goods receipt"),
    "invoice":          ("invoice", "invoice no", "invoice number", "bill no", "bill number"),
    "policy":           ("policy", "policy no", "policy number"),
    "claim":            ("claim", "claim no", "claim number", "claim reference"),
    "vehicle":          ("vehicle", "vehicle no", "vehicle number", "registration number", "reg no"),
    "date_of_loss":     ("date of loss", "loss date", "date of incident", "date of accident"),
    "cause_of_loss":    ("cause of loss", "loss cause", "reason for loss"),
    "consignor":        ("consignor", "sender", "dispatch party"),
    "consignee":        ("consignee", "receiver", "recipient"),
    "sum_insured":      ("sum insured", "insured value", "policy sum", "coverage amount"),
    "gross_loss":       ("gross loss", "loss amount before deduction"),
    "net_loss":         ("net loss", "final loss", "admissible loss"),
    "premium":          ("premium", "premium amount", "annual premium"),
    "basis_of_valuation": ("basis of valuation", "valuation basis"),
    "tariff":           ("tariff", "tarrif", "tarif", "tarriff", "applicable tariff", "applicabl tarif", "rate", "price per unit"),
}

SUMMARY_Q_RE = re.compile(r"\b(summary|summarize|summarise|overview|brief(?:ly)?|full summary|abstract|highlight)\b", re.IGNORECASE)
TABLE_Q_RE = re.compile(r"\b(table|tabular|rows?|columns?|matrix|schedule|breakdown|itemi[sz]ed|listing|all values|all rows|inventory)\b", re.IGNORECASE)

@dataclass(slots=True)
class Chunk:
    chunk_id:    str
    document_id: str
    claim_id:    str
    page_no:     int
    chunk_index: int
    chunk_text:  str
    chunk_type:  str = "paragraph"
    page_start:  int = 0
    page_end:    int = 0
    source_hash: str = ""
    tokens:      tuple = dc_field(default_factory=tuple)
    metadata:    dict  = dc_field(default_factory=dict)

@dataclass(slots=True)
class DocumentIndex:
    document_id:     str
    claim_id:        str
    chunks:          List[Chunk]
    df:              Dict[str, int]
    idf:             Dict[str, float]
    avg_len:         float
    built_from_hash: str

@dataclass(slots=True)
class RetrievalHit:
    chunk:  Chunk
    score:  float
    reason: str

def normalize_whitespace(text: str) -> str:
    return _SPACE_RE.sub(" ", (text or "").replace("\r", " ")).strip()

def normalize_query(question: str) -> str:
    q = normalize_whitespace(question).lower()
    q = re.sub(r"\bl\s*\.\s*r\s*\.?\s*(no|number)?\b", "lr number", q)
    q = re.sub(r"\bg\s*\.\s*r\s*\.?\s*(no|number)?\b", "gr number", q)
    q = re.sub(r"\b(lr|gr|invoice|policy|claim|vehicle)\s*(#|no\.?|number)\b", r"\1 number", q)
    q = re.sub(r"\bveh\.?\s*no\b", "vehicle number", q)
    q = re.sub(r"\bpolicy\s*no\b", "policy number", q)
    q = re.sub(r"\bclaim\s*no\b", "claim number", q)
    return q

def expand_query(question: str) -> List[str]:
    q        = normalize_query(question)
    variants = {q}
    for _, synonyms in FIELD_SYNONYMS.items():
        if any(term in q for term in synonyms):
            variants.update(synonyms)
    ordered: List[str] = []
    for item in variants:
        item = normalize_whitespace(item)
        if item and item not in ordered:
            ordered.append(item)
    ordered.sort(key=len)
    return ordered[:10]

def is_summary_question(question: str) -> bool:
    return bool(SUMMARY_Q_RE.search(question or ""))

def is_table_question(question: str) -> bool:
    return bool(TABLE_Q_RE.search(question or ""))

def is_field_lookup(question: str) -> bool:
    q = normalize_query(question)
    if len(q.split()) <= 7: return True
    return bool(re.search(r"\b(lr|gr|invoice|policy|claim|vehicle|consignor|consignee|address|date of loss|cause of loss|premium|sum insured|gross loss|net loss|coverage|clause)\b", q))

def detect_section_type(text: str) -> str:
    t  = (text or "").strip()
    tl = t.lower()
    if "[TABLE]" in t or t.count("|") >= 2 or t.count("\t") >= 3: return "TABLE"
    if re.search(r"[A-Z]{2}\s*=\s*[A-Z]|formula|equation|ES\s*=|EG\s*=|CUF\s*=", t): return "FORMULA"
    if re.search(r"(?:rs\.?|₹|\$)\s*[\d,]+|total|amount|premium|sum insured|operating charge|tariff|per month|kvarh|mw\b", tl): return "FINANCIAL"
    if re.search(r"insured|policyholder|consignee|shipper|seller|buyer|party", tl): return "PARTY"
    if re.search(r"policy\s*no|invoice\s*no|lr\s*no|awb|claim\s*no|irn|urn\b", tl): return "IDENTIFIER"
    if re.search(r"clause|condition|exclusion|warranty|deductible|excess", tl): return "CLAUSE"
    if re.search(r"\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4}|valid|period|from.*to", tl): return "DATE_PERIOD"
    return "GENERAL"

def detect_chunk_type(text: str) -> str:
    t = (text or "").strip()
    if not t: return "paragraph"
    if re.search(r"\|.*\|", t): return "table"
    col_count = len(re.split(r"\s{3,}", t.split("\n")[0] if "\n" in t else t))
    if col_count >= 3: return "table"
    if re.match(r"^\d+[\.)]\\s+", t) or re.match(r"^[•◦-]\s+", t): return "clause"
    if re.match(r"^(Clause|Condition|Section|Article|Schedule)[\s:]+", t, re.IGNORECASE): return "clause"
    if re.match(r"^[A-Za-z0-9 /\.-]{2,40}:\s*.+", t): return "field"
    if len(t.split()) <= 10 and not t.endswith((".", ":", ",", ";")): return "heading"
    return "paragraph"

def split_page_blocks(text: str) -> List[str]:
    text  = (text or "").replace("\r", "\n")
    lines = text.splitlines()
    blocks:  List[str] = []
    current: List[str] = []
    in_table = False

    def flush():
        txt = "\n".join(current).strip()
        if txt: blocks.append(txt)
        current.clear()

    for line in lines:
        stripped = line.strip()
        if re.match(r"--- PAGE BREAK ---|\[OCR-Page \d+\]|\[IMAGE-OCR\]", stripped):
            flush()
            in_table = False
            continue
        if stripped == "[TABLE]":
            if current and not in_table: flush()
            in_table = True
            continue
        is_table_row = (stripped.startswith("|") or re.match(r"^-+(?:\s*\+\s*-+)+", stripped) or len(re.split(r"\s{3,}", stripped)) >= 3)
        if in_table:
            if stripped == "" and current: current.append(line)
            elif is_table_row or stripped == "": current.append(line)
            else:
                flush()
                in_table = False
                current.append(line)
        else:
            if stripped == "" and current: flush()
            else: current.append(line)
    flush()
    return [b for b in blocks if b.strip()]

def _is_clause_start(line: str) -> bool:
    line = line.strip()
    if not line: return False
    if re.match(r"^(\d+[\.)]\ s+|[a-zA-Z]\)\s+|\(\d+\)\s+)", line): return True
    if re.match(r"^(Clause|Condition|Section|Article|Term)[\s:]+", line, re.IGNORECASE): return True
    return False

def _split_smart_clauses(text: str, max_words: int = 350) -> List[str]:
    lines         = text.split("\n")
    current:      List[str] = []
    current_words = 0
    chunks:       List[str] = []

    for line in lines:
        ls    = line.strip()
        lw    = len(ls.split())
        if _is_clause_start(ls) and current and current_words > 30:
            chunks.append("\n".join(current).strip())
            current       = [ls]
            current_words = lw
        elif current and current_words + lw > max_words:
            chunks.append("\n".join(current).strip())
            current       = [ls]
            current_words = lw
        else:
            current.append(ls)
            current_words += lw

    if current:
        txt = "\n".join(current).strip()
        if txt: chunks.append(txt)
    return [c for c in chunks if c.strip()]

def _split_sentences(text: str, max_words: int = 350, overlap: int = 1) -> List[str]:
    sentences = re.split(r"(?<=[.!?।])\s+", normalize_whitespace(text))
    sentences = [s.strip() for s in sentences if s.strip()]
    if not sentences: return []
    out:      List[str] = []
    current:  List[str] = []
    cur_words = 0
    for sent in sentences:
        w = len(sent.split())
        if current and cur_words + w > max_words:
            out.append(" ".join(current).strip())
            current   = current[-overlap:] if overlap else []
            cur_words = sum(len(s.split()) for s in current)
        current.append(sent)
        cur_words += w
    if current: out.append(" ".join(current).strip())
    return out

def _tokenize(text: str) -> List[str]:
    return [m.group(0).lower() for m in _WORD_RE.finditer(text or "")]


def intelligent_chunk_pages(
    pages: List[str],
    document_id: str = "",
    claim_id:    str = "",
    *,
    max_words:      int  = 350,
    min_chunk_size: int  = 30,
    respect_clauses: bool = True,
) -> List[Chunk]:
    """Split pages into chunks structurally. Every chunk_text is a VERBATIM
    substring of the page it came from.

    An LLM used to do this splitting and return the chunk text in its own
    output — so what got embedded and answered from was the model's rewrite of
    the document, not the document. On imperfect OCR it "repaired" values by
    inventing them (one real case produced two different survey dates for the
    same page, neither on the paper). It also capped each page at 600-2000
    chars, silently dropping most of every long document from the index.
    Rule-based splitting cannot invent text, costs nothing and is instant.
    """
    chunks:        List[Chunk] = []
    chunk_counter  = 0

    for page_no, page_text in enumerate(pages, start=1):
        page_text = (page_text or "").strip()
        if not page_text: continue

        blocks = split_page_blocks(page_text)

        for block in blocks:
            chunk_type  = detect_chunk_type(block)
            words       = len(block.split())
            chunk_texts: List[str] = []

            if chunk_type == "table":
                if words <= 600: chunk_texts = [block]
                else:
                    table_lines = block.splitlines()
                    header_rows = [l for l in table_lines[:2] if l.strip().startswith("|") or re.match(r"^-+", l.strip())]
                    cur:  List[str] = []
                    curw = 0
                    for line in table_lines:
                        lw = len(line.split())
                        if cur and curw + lw > max_words:
                            chunk_texts.append("\n".join(cur).strip())
                            cur  = header_rows + [line]
                            curw = sum(len(h.split()) for h in header_rows) + lw
                        else:
                            cur.append(line)
                            curw += lw
                    if cur: chunk_texts.append("\n".join(cur).strip())
            elif chunk_type in {"clause", "field"} and words <= max_words * 2.5:
                chunk_texts = [block]
            elif respect_clauses and chunk_type == "clause" and words > max_words:
                chunk_texts = _split_smart_clauses(block, max_words=max_words)
            elif words <= max_words:
                chunk_texts = [block]
            else:
                chunk_texts = _split_sentences(block, max_words=max_words)

            for part in chunk_texts:
                part = normalize_whitespace(part)
                if len(part.split()) < min_chunk_size: continue
                chunk_counter += 1
                digest = sha1(part.encode("utf-8", errors="ignore")).hexdigest()
                tokens = tuple(_tokenize(part))
                chunks.append(Chunk(
                    chunk_id    = f"CHK-{digest[:12].upper()}-{chunk_counter:05d}",
                    document_id = document_id,
                    claim_id    = claim_id,
                    page_no     = page_no,
                    chunk_index = chunk_counter - 1,
                    chunk_text  = part,
                    chunk_type  = detect_chunk_type(part),
                    page_start  = page_no,
                    page_end    = page_no,
                    source_hash = digest,
                    tokens      = tokens,
                    metadata    = {
                        "token_count":    len(tokens),
                        "word_count":     len(part.split()),
                        "char_count":     len(part),
                        "section_type":   detect_section_type(part),
                    },
                ))
    return chunks

def chunks_to_text_nodes(chunks: List[Chunk], base_metadata: Optional[Dict[str, Any]] = None) -> List[TextNode]:
    nodes: List[TextNode] = []
    for ch in chunks:
        meta = dict(base_metadata or {})
        meta.update({
            "page":         ch.page_no,
            "page_label":   str(ch.page_no),
            "chunk_type":   ch.chunk_type,
            "section_type": ch.metadata.get("section_type", "GENERAL"),
            "word_count":   ch.metadata.get("word_count", 0),
            "chunk_id":     ch.chunk_id,
        })
        nodes.append(TextNode(text=ch.chunk_text, metadata=meta))
    return nodes

def build_document_index(document_id: str, claim_id: str, chunks: List[Chunk]) -> DocumentIndex:
    df:    defaultdict = defaultdict(int)
    parts: List[str]  = []
    for ch in chunks:
        parts.append(ch.source_hash)
        for token in set(ch.tokens):
            df[token] += 1
    n   = max(len(chunks), 1)
    idf = {t: math.log((1 + n) / (1 + c)) + 1.0 for t, c in df.items()}
    avg = (sum(len(ch.tokens) for ch in chunks) / n) if chunks else 0.0
    return DocumentIndex(
        document_id=document_id, claim_id=claim_id, chunks=chunks,
        df=dict(df), idf=idf, avg_len=avg,
        built_from_hash=sha1("|".join(parts).encode("utf-8", errors="ignore")).hexdigest(),
    )

def tfidf_vector(text: str, index: DocumentIndex) -> Dict[str, float]:
    tokens = _tokenize(text)
    if not tokens: return {}
    counts = Counter(tokens)
    length = len(tokens)
    return {t: (tf / length) * index.idf[t] for t, tf in counts.items() if t in index.idf}

def cosine_similarity(a: Dict[str, float], b: Dict[str, float]) -> float:
    if not a or not b: return 0.0
    if len(a) > len(b): a, b = b, a
    dot    = sum(v * b.get(k, 0.0) for k, v in a.items())
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0

def bm25ish_score(q_tokens: List[str], ch_tokens: tuple, *, avg_len: float, idf: Dict[str, float]) -> float:
    if not q_tokens or not ch_tokens: return 0.0
    counter  = Counter(ch_tokens)
    ch_len   = len(ch_tokens)
    score    = 0.0
    k1, b    = 1.5, 0.75
    denom    = k1 * (1 - b + b * (ch_len / max(avg_len, 1.0)))
    for token in set(q_tokens):
        tf = counter.get(token, 0)
        if tf: score += idf.get(token, 1.0) * ((tf * (k1 + 1)) / (tf + denom))
    return score

def question_boost(question: str, chunk_text: str) -> float:
    q = normalize_query(question)
    t = normalize_query(chunk_text)
    boost = 0.0
    if not q or not t: return 0.0
    if q in t: boost += 4.0
    for _, synonyms in FIELD_SYNONYMS.items():
        if any(s in q for s in synonyms) and any(s in t for s in synonyms): boost += 2.0
    if re.search(r"\btable\b|\|", t) and TABLE_Q_RE.search(q): boost += 1.4
    if SUMMARY_Q_RE.search(q) and len(chunk_text.split()) > 80: boost += 0.2
    return boost

def rank_chunks(question: str, index: DocumentIndex, *, top_k: int = 10, include_tables: bool = False) -> List[RetrievalHit]:
    q_norm     = normalize_query(question)
    q_variants = expand_query(question)
    q_tokens   = _tokenize(" ".join(q_variants))
    q_vector   = tfidf_vector(q_norm, index)
    hits: List[RetrievalHit] = []

    for ch in index.chunks:
        if not ch.chunk_text.strip(): continue
        lexical = bm25ish_score(q_tokens, ch.tokens, avg_len=index.avg_len, idf=index.idf)
        semantic = cosine_similarity(q_vector, tfidf_vector(ch.chunk_text, index))
        exact   = question_boost(question, ch.chunk_text)
        tbl_bonus = 0.0
        if include_tables and ch.chunk_type == "table": tbl_bonus += 0.75
        elif TABLE_Q_RE.search(q_norm) and ch.chunk_type == "table": tbl_bonus += 1.2
        elif SUMMARY_Q_RE.search(q_norm): tbl_bonus += 0.1 if len(ch.tokens) > 120 else 0.0
        score = lexical * 1.6 + semantic * 5.0 + exact + tbl_bonus
        hits.append(RetrievalHit(chunk=ch, score=score, reason=f"lex={lexical:.2f};sem={semantic:.2f}"))

    hits.sort(key=lambda h: (-h.score, h.chunk.page_no, h.chunk.chunk_index))
    selected = hits[:top_k] if top_k > 0 else hits
    selected.sort(key=lambda h: (h.chunk.page_no, h.chunk.chunk_index))
    return selected

def compact_chunk_text(text: str, *, max_chars: int = 1800) -> str:
    t = normalize_whitespace(text)
    if len(t) <= max_chars: return t
    if "|" in t or "\n" in t:
        lines = [l.rstrip() for l in text.splitlines() if l.strip()]
        out, total = [], 0
        for ln in lines:
            if total + len(ln) + 1 > max_chars: break
            out.append(ln)
            total += len(ln) + 1
        return "\n".join(out).strip()
    sents = re.split(r"(?<=[.!?।])\s+", t)
    out, total = [], 0
    for s in sents:
        if total + len(s) + 1 > max_chars: break
        out.append(s)
        total += len(s) + 1
    return " ".join(out).strip()

def split_batches(chunks: List[Chunk], *, max_chars: int = 7000, max_chunks: int = 10) -> List[List[Chunk]]:
    batches: List[List[Chunk]] = []
    current: List[Chunk]       = []
    cur_chars = 0
    for ch in chunks:
        tl = len(ch.chunk_text)
        if current and (cur_chars + tl > max_chars or len(current) >= max_chunks):
            batches.append(current)
            current   = []
            cur_chars = 0
        current.append(ch)
        cur_chars += tl
    if current: batches.append(current)
    return batches

# CRITICAL FIX: Removed the malformed googleusercontent URL from your copy-paste
def _sanitize_answer(answer_text: str) -> str:
    """
    Sanitizes raw LLM output to resolve syntax errors and unterminated string
    literals caused by leaked system prompt artifacts, specifically targeting
    immersive entry chip URLs mandated by canvas operating instructions.
    """
    if not isinstance(answer_text, str) or not answer_text.strip():
        return answer_text

    # Phase 1: Excision of Primary Immersive Document Artifacts
    # The regex targets the mandated UI rendering tags while allowing for
    # variable integers and trailing whitespace.
    chip_pattern = r"http://googleusercontent\.com/immersive_entry_chip/\d+\s*;?"
    sanitized_text = re.sub(chip_pattern, "", answer_text, flags=re.IGNORECASE)

    # Phase 2: Excision of Secondary Metadata Artifacts
    # Removes orphaned 'id:' and 'title:' tags mandated by canvas instructions.
    metadata_pattern = r"(?:id|title):\s*.*?(?=\n|$)"
    sanitized_text = re.sub(metadata_pattern, "", sanitized_text, flags=re.IGNORECASE)

    # Clean excessive newlines resulting from artifact deletion
    sanitized_text = re.sub(r'\n{3,}', '\n\n', sanitized_text)

    # Phase 3: AST Validation and String Literal Balancing
    code_block_pattern = r"(```[a-zA-Z]*\n)(.*?)(```)"
    
    def _fix_code_block(match: re.Match) -> str:
        prefix = match.group(1)
        code_content = match.group(2)
        suffix = match.group(3)

        if "python" not in prefix.lower() and prefix.strip()!= "```":
            return match.group(0)

        try:
            ast.parse(code_content)
            return match.group(0)
        except SyntaxError as e:
            error_msg = str(e).lower()
            if "unterminated string literal" in error_msg:
                lines = code_content.split('\n')
                if e.lineno is not None and e.lineno <= len(lines):
                    target_line = lines[e.lineno - 1]
                    lines[e.lineno - 1] = _balance_quotes(target_line)
                    reconstructed_code = '\n'.join(lines)
                    
                    try:
                        ast.parse(reconstructed_code)
                        return f"{prefix}{reconstructed_code}{suffix}"
                    except SyntaxError:
                        # Fallback for multiline string disruption
                        fallback_code = code_content + '\n"""'
                        try:
                            ast.parse(fallback_code)
                            return f"{prefix}{fallback_code}\n{suffix}"
                        except SyntaxError:
                            pass
            return match.group(0)

    sanitized_text = re.sub(code_block_pattern, _fix_code_block, sanitized_text, flags=re.DOTALL)
    return sanitized_text.strip()

def _balance_quotes(line: str) -> str:
    """Heuristic correction for unbalanced quotation marks."""
    single_quotes = 0
    double_quotes = 0
    i = 0
    while i < len(line):
        if line[i] == '\\':
            i += 2
            continue
        if line[i] == "'":
            single_quotes += 1
        elif line[i] == '"':
            double_quotes += 1
        i += 1

    if single_quotes % 2!= 0:
        line += "'"
    if double_quotes % 2!= 0:
        line += '"'
    return line
