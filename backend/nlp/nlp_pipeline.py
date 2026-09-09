"""
nlp_pipeline.py — AKG AI ClaimBrain v6.0
==========================================
Fixed version — eliminates garbage entity output and bad OCR text detection.

Key fixes:
  1. Entity validation — filters out garbage (Ne, FR ag, single tokens)
  2. Text quality gating — skips NER/KeyBERT on garbage OCR text
  3. Non-ASCII ratio detection — catches Hindi+English garbage
  4. Entity dedup and confidence filtering
  5. No "Additional Entities" section on garbage text
"""
from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

_nlp      = None  # spaCy singleton
_kw_model = None  # KeyBERT singleton


def _get_nlp():
    global _nlp
    if _nlp is not None:
        return _nlp
    try:
        import spacy
        try:
            _nlp = spacy.load("en_core_web_sm")
        except OSError:
            import subprocess, sys
            subprocess.run([sys.executable, "-m", "spacy", "download", "en_core_web_sm"],
                          check=True, capture_output=True)
            _nlp = spacy.load("en_core_web_sm")
        log.info("spaCy model loaded")
    except Exception as e:
        log.warning(f"spaCy unavailable: {e}")
        _nlp = None
    return _nlp


def _get_kw_model():
    global _kw_model
    if _kw_model is not None:
        return _kw_model
    try:
        from keybert import KeyBERT
        _kw_model = KeyBERT()
        log.info("KeyBERT loaded")
    except Exception as e:
        log.warning(f"KeyBERT unavailable: {e}")
        _kw_model = None
    return _kw_model


# ── Text quality scoring ──────────────────────────────────────────────────────

def _text_quality_score(text: str) -> float:
    """
    Returns 0.0 (garbage) to 1.0 (clean).
    Checks: word ratio, non-ASCII ratio, average word length.
    """
    if not text or len(text.strip()) < 30:
        return 0.0

    # Non-ASCII ratio (Hindi/garbled text)
    non_ascii = sum(1 for c in text if ord(c) > 127)
    non_ascii_ratio = non_ascii / max(1, len(text))
    if non_ascii_ratio > 0.15:
        return max(0.0, 0.3 - non_ascii_ratio)

    # Meaningful word ratio
    words = re.findall(r"\b[A-Za-z]{3,}\b", text)
    total_tokens = len(text.split())
    if total_tokens < 5:
        return 0.1
    word_ratio = len(words) / max(1, total_tokens)

    # Average word length (garbage text has lots of 1-2 char tokens)
    all_tokens = [t for t in text.split() if t.strip()]
    avg_len = sum(len(t) for t in all_tokens) / max(1, len(all_tokens))
    len_score = min(1.0, avg_len / 6.0)

    return min(1.0, (word_ratio * 0.6 + len_score * 0.4))


def is_text_good_quality(text: str, threshold: float = 0.35) -> bool:
    """Returns True if text quality is good enough for NLP processing."""
    return _text_quality_score(text) >= threshold


# ── OCR text cleaning ─────────────────────────────────────────────────────────

_GARBLE_CHARS = set("│║┤├┼─═╔╗╚╝╠╣╦╩╬░▒▓█▄▀■●○◆◇★☆")

_OCR_FIXES = [
    (r"(?<=[A-Z])0(?=[A-Z])", "O"),      # C0MPANY → COMPANY
    (r"(?<=[0-9])O(?=[0-9])", "0"),      # 1O23 → 1023
    (r"Rs\s*\.",              "Rs."),
    (r"₹\s+",                "₹"),
    (r"[ \t]{2,}",           " "),
    (r"\n{3,}",              "\n\n"),
    (r"([a-z])([A-Z][a-z])", r"\1 \2"),  # Fix merged CamelCase words
]


def clean_ocr_text(text: str) -> str:
    """Multi-pass OCR cleaning."""
    if not text:
        return ""

    # Skip cleaning on garbage text - don't make it worse
    if _text_quality_score(text) < 0.2:
        return text

    text = unicodedata.normalize("NFKC", text)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cc", "Cf") or ch in "\n\t"
    )
    text = "".join(ch if ch not in _GARBLE_CHARS else " " for ch in text)

    for pattern, replacement in _OCR_FIXES:
        text = re.sub(pattern, replacement, text)

    # Fix hyphenated line breaks
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


# ── Entity validation ─────────────────────────────────────────────────────────

# Entities to always reject
_REJECT_ENTITY_PATTERNS = [
    r"^[A-Z][a-z]$",           # Two-char: "Ne", "Fr"
    r"^\d+$",                   # Pure numbers
    r"^[a-z]{1,2}$",            # Very short lowercase
    r"^\W+$",                   # Only punctuation
    r"^\d+[A-Z]\d+$",           # Codes like "1N2"
    r"^(Buyer|Seller|From|To|The|And|Or|In|Of|At|By)$",  # Common stop words
    r"^(Dispatch\s+Doc\s+No|Doc\s+No|No\.)$",
    r"^[\d\s\.\,]+$",           # Numbers with separators only
]

_REJECT_ENTITY_COMPILED = [re.compile(p, re.I) for p in _REJECT_ENTITY_PATTERNS]


def _is_valid_entity(text: str) -> bool:
    """Returns True if an entity is meaningful (not garbage)."""
    text = text.strip()
    if not text or len(text) < 3:
        return False
    if len(text) > 120:
        return False
    # Must have at least 2 alphabetic chars
    alpha = sum(1 for c in text if c.isalpha())
    if alpha < 2:
        return False
    for pat in _REJECT_ENTITY_COMPILED:
        if pat.match(text):
            return False
    return True


# ── NER extraction ────────────────────────────────────────────────────────────

_ENTITY_MAP = {
    "ORG":      "organization",
    "PERSON":   "person",
    "GPE":      "location",
    "LOC":      "location",
    "DATE":     "date",
    "MONEY":    "amount",
}

# Labels that are noisy/irrelevant for insurance docs
_SKIP_LABELS = {
    "ORDINAL", "PERCENT", "TIME", "LANGUAGE",
    "WORK_OF_ART", "PRODUCT", "QUANTITY", "CARDINAL",
    "LAW", "EVENT", "FAC",  # these produce too many wrong results
}


def extract_entities(text: str) -> Dict[str, List[str]]:
    """Run spaCy NER — only on good quality text."""
    if not is_text_good_quality(text, threshold=0.4):
        log.debug("Text quality too low for NER — skipping")
        return {}

    nlp = _get_nlp()
    if nlp is None:
        return {}

    entities: Dict[str, List[str]] = {}
    try:
        doc = nlp(text[:8000])
        for ent in doc.ents:
            if ent.label_ in _SKIP_LABELS:
                continue
            etype = _ENTITY_MAP.get(ent.label_)
            if not etype:
                continue
            val = ent.text.strip()
            if not _is_valid_entity(val):
                continue
            entities.setdefault(etype, [])
            if val not in entities[etype]:
                entities[etype].append(val)
    except Exception as e:
        log.debug(f"NER failed: {e}")

    return entities


# ── Keyword extraction ─────────────────────────────────────────────────────────

def extract_keywords(text: str, top_n: int = 10) -> List[Tuple[str, float]]:
    """KeyBERT keyword extraction — only on good quality text."""
    if not is_text_good_quality(text, threshold=0.4):
        return []

    kw_model = _get_kw_model()
    if kw_model is None:
        return _simple_keywords(text, top_n)

    try:
        clean = re.sub(r"\s+", " ", text[:5000])
        keywords = kw_model.extract_keywords(
            clean,
            keyphrase_ngram_range=(1, 3),
            stop_words="english",
            top_n=top_n,
            diversity=0.6,
        )
        # Filter out keywords that look like OCR garbage
        return [(kw, score) for kw, score in keywords
                if is_text_good_quality(kw, threshold=0.2) and score > 0.05]
    except Exception as e:
        log.debug(f"KeyBERT failed: {e}")
        return _simple_keywords(text, top_n)


def _simple_keywords(text: str, top_n: int) -> List[Tuple[str, float]]:
    if not is_text_good_quality(text, threshold=0.4):
        return []
    import collections
    stop = {
        "the", "a", "an", "and", "or", "of", "in", "to", "is", "are",
        "for", "on", "at", "by", "as", "be", "this", "that", "with",
        "from", "shall", "not", "any", "all", "such", "may", "will",
        "under", "above", "below", "per", "no", "policy", "insurance",
        "shall", "not", "been", "have", "has",
    }
    words = re.findall(r"\b[A-Za-z]{4,}\b", text.lower())
    freq = collections.Counter(w for w in words if w not in stop)
    total = max(sum(freq.values()), 1)
    return [(w, round(c / total, 3)) for w, c in freq.most_common(top_n)]


# ── NER → field enrichment ────────────────────────────────────────────────────

_NER_TO_FIELDS = {
    "organization": ["insured_name", "insurer", "consignor", "consignee", "seller_name", "buyer_name"],
    "person":       ["broker_name", "surveyor"],
    "date":         ["created_date", "invoice_date", "period_from", "date_of_loss", "ack_date"],
    "amount":       ["total_amount", "total_premium", "invoice_value", "gross_loss"],
    "location":     ["consignee_city", "issued_at", "place_of_supply", "inspection_site"],
}


def enrich_fields_with_ner(
    text: str,
    existing_fields: Dict[str, Any],
    doc_type: str,
) -> Dict[str, Any]:
    """Fill missing fields using NER entities — only on clean text."""
    entities = extract_entities(text)
    if not entities:
        return existing_fields

    enriched = dict(existing_fields)
    text_lower = text.lower()

    for ner_type, field_candidates in _NER_TO_FIELDS.items():
        ner_values = [v for v in entities.get(ner_type, []) if _is_valid_entity(v)]
        if not ner_values:
            continue
        for field in field_candidates:
            if field in enriched:
                continue
            # Find entity appearing closest to its field label in text
            field_label = field.replace("_", " ")
            best = None
            best_dist = 9999
            for val in ner_values[:8]:
                pos_field = text_lower.find(field_label)
                pos_val   = text_lower.find(val.lower())
                if pos_field == -1 or pos_val == -1:
                    continue
                dist = abs(pos_field - pos_val)
                if dist < best_dist and dist < 300:
                    best_dist = dist
                    best = val
            if best:
                enriched[field] = best

    return enriched


# ── Main pipeline ─────────────────────────────────────────────────────────────

def run_nlp_pipeline(
    raw_text: str,
    existing_fields: Dict[str, Any],
    doc_type: str,
    filename: str = "",
) -> Dict[str, Any]:
    """
    Full NLP pipeline with quality gating.
    Returns empty entities/keywords if text is garbage.
    """
    cleaned = clean_ocr_text(raw_text)
    quality = _text_quality_score(cleaned)

    log.debug(f"NLP quality score for {filename}: {quality:.2f}")

    if quality < 0.35:
        log.info(f"Low quality text ({quality:.2f}) for {filename} — NLP skipped")
        return {
            "cleaned_text":    cleaned,
            "entities":        {},
            "keywords":        [],
            "key_phrases":     [],
            "enriched_fields": existing_fields,
            "quality_score":   quality,
        }

    entities       = extract_entities(cleaned)
    keywords       = extract_keywords(cleaned, top_n=10)
    enriched       = enrich_fields_with_ner(cleaned, existing_fields, doc_type)

    return {
        "cleaned_text":    cleaned,
        "entities":        entities,
        "keywords":        keywords,
        "key_phrases":     [],
        "enriched_fields": enriched,
        "quality_score":   quality,
    }


def build_nlp_enhanced_summary(
    text: str,
    doc_type: str,
    fields: Dict[str, Any],
    entities: Dict[str, List[str]],
    keywords: List[Tuple[str, float]],
) -> str:
    """Build summary — only add NLP sections if text quality is good."""
    from backend.rag.document_intelligence import build_clean_summary

    base = build_clean_summary(text, doc_type, fields)

    if not is_text_good_quality(text, threshold=0.4):
        return base  # Return clean structural summary only

    additions: List[str] = []
    known_values = {str(v).lower() for v in fields.values()}

    # Add entities that aren't already in fields
    entity_lines = []
    for etype in ["organization", "location", "date", "amount"]:
        vals = [v for v in entities.get(etype, [])
                if _is_valid_entity(v) and v.lower() not in known_values]
        for v in vals[:2]:
            entity_lines.append(f"- **{etype.title()}:** {v}")

    if entity_lines:
        additions += ["", "### 🔍 Additional Entities Found"] + entity_lines

    # Add keywords only if meaningful
    if keywords:
        good_kws = [kw for kw, score in keywords if score > 0.05 and len(kw) > 3][:6]
        if good_kws:
            additions.append(f"\n**Key Topics:** {', '.join(good_kws)}")

    return base + "\n".join(additions)
