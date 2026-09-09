# table_extractor.py

from __future__ import annotations

import glob
import logging
import os
import re
from typing import Optional

log = logging.getLogger(__name__)

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

# ─────────────────────────────────────────────────────────────────────────────
# Generic query detection
# ─────────────────────────────────────────────────────────────────────────────

_TABLE_KEYWORDS = {
    "table", "tables", "tabular", "formula", "formulas", "equation",
    "calculate", "calculation", "schedule of",
    "operating charge", "operating charges", "charges table",
    "tariff table", "rate table", "rates table",
    "premium table", "rate chart",
    "cuf", "capacity utilization", "capacity utilisation",
    "load requisition", "quantum energy", "quantum of energy",
    "levellised", "levelised", "zone wise", "zone-wise",
    "show table", "show the table", "give table", "give me the table",
    "what is the table", "table for", "table of", "list of rates",
    "list of charges", "show charges", "what are the charges",
    "what are the rates", "what is the formula", "give formula",
    "show formula", "formula for", "how is it calculated",
    "calculation formula", "how to calculate",
    "per month", "per year", "per unit", "rate per",
}

_SECTION_TABLE_RE = re.compile(
    r'\b(?:section|article|clause|sec\.?|art\.)\s*[\d.]+\b',
    re.IGNORECASE
)

def _is_table_formula_query(question: str) -> bool:
    q = question.lower().strip()
    if any(kw in q for kw in _TABLE_KEYWORDS):
        return True
    if _SECTION_TABLE_RE.search(q) and any(
        kw in q for kw in ["table", "formula", "charge", "tariff", "tarrif", "tarif", "rate", "calculate"]
    ):
        return True
    return False

# ─────────────────────────────────────────────────────────────────────────────
# Find table-likely pages from OCR cache
# ─────────────────────────────────────────────────────────────────────────────

def _find_table_pages(pdf_path: str) -> list:
    """Return (score, page_num, text) for pages likely containing tables/formulas."""
    try:
        from backend.ocr.engine import _load_cache as _load_ocr
        cache = _load_ocr(pdf_path)
        if not cache:
            return []
    except Exception:
        return []

    scored = []
    for page_data in cache.get("pages", []):
        text     = (page_data.get("text") or "").strip()
        page_num = page_data.get("page", 0)
        if not text or not page_num:
            continue

        score = 0
        lines = text.split("\n")

        pipe_lines = sum(1 for l in lines if l.count("|") >= 2)
        score += pipe_lines * 5 

        score += sum(1 for l in lines
                     if len(re.findall(r"\b\d+\.?\d*\b", l)) >= 3) * 3

        if re.search(r"\b[A-Z]{1,4}\s*=\s*[A-Z]", text):
            score += 10

        if re.search(r"Section\s+\d+\.\d+", text, re.IGNORECASE):
            score += 3

        for w in ["Load", "Tariff", "Zone", "Rate", "Charge", "Premium",
                  "Sum Insured", "Deductible", "Coverage", "Per Month",
                  "Factor", "Total", "Amount"]:
            if w in text:
                score += 2

        if score > 8:
            scored.append((score, page_num, text))

    scored.sort(reverse=True)
    return scored[:6] 

# ─────────────────────────────────────────────────────────────────────────────
# LLM table formatting — takes doctr text, produces clean markdown table
# ─────────────────────────────────────────────────────────────────────────────

_TABLE_FORMAT_PROMPT = """You are an expert document analyst. Below is OCR text from a page of a legal/financial/insurance document.

USER QUESTION: "{question}"

OCR TEXT FROM PAGE {page_num}:
{page_text}

YOUR TASK:
1. Find ALL data, tables, formulas, and structured content that answer the user's question. Account for typos.
2. If the data is in a TABLE format:
   - Format as a proper markdown table with | separators, all rows, all columns.
3. If the data is a FORMULA:
   - Write the formula clearly and define variables.
4. If the data is written in plain text (e.g. 'The tariff is 3.50'):
   - Just extract and provide the plain text value exactly as written.
5. If the OCR text has jumbled/reversed words, reconstruct the correct reading order.

RULES:
- Use ONLY information from the OCR text above.
- Reproduce exact numbers, values, and headings.
- If no relevant information exists on this page to answer the question, say: NOT_FOUND

Output now:"""


def _llm_format_table(page_text: str, page_num: int, question: str) -> Optional[str]:
    """Ask the text LLM to clean up and format tables from OCR text."""
    try:
        from backend.llm.router import call_with_completion, get_router
        router = get_router()

        text_sample = page_text[:3000]

        prompt = _TABLE_FORMAT_PROMPT.format(
            question=question,
            page_num=page_num,
            page_text=text_sample,
        )
        outcome = call_with_completion(router, "complete", prompt, task="deep")
        result = outcome.text if outcome.complete else ""

        if not result or "NOT_FOUND" in result or len(result.strip()) < 5:
            return None
        return result.strip()
    except Exception as e:
        log.warning(f"LLM table format failed for p{page_num}: {e}")
        return None

# ─────────────────────────────────────────────────────────────────────────────
# Main entry point
# ─────────────────────────────────────────────────────────────────────────────

def get_table_or_formula(
    session_id:    str,
    question:      str,
    selected_docs: Optional[list] = None,
) -> Optional[str]:
    
    if not _is_table_formula_query(question):
        return None

    log.info(f"Table extractor (doctr+LLM): {question[:60]}")

    upload_dir  = os.getenv("UPLOAD_DIR", "./storage/uploads")
    if not os.path.isabs(upload_dir):
        upload_dir = os.path.join(PROJECT_ROOT, upload_dir)
    session_dir = os.path.join(upload_dir, session_id)
    pdf_files   = glob.glob(os.path.join(session_dir, "*.pdf"))
    
    if selected_docs:
        norm      = {os.path.basename(d).strip().lower() for d in selected_docs}
        pdf_files = [p for p in pdf_files if os.path.basename(p).lower() in norm]
        
    if not pdf_files:
        return None

    candidate_pages = _find_table_pages(pdf_files[0])
    if not candidate_pages:
        log.info("No table-likely pages in OCR cache")
        return None

    log.info(f"Table candidates: pages {[p for _, p, _ in candidate_pages]}")

    results = []
    for score, page_num, page_text in candidate_pages[:3]:
        formatted = _llm_format_table(page_text, page_num, question)
        if formatted:
            results.append(f"*(Page {page_num})*\n\n{formatted}")
            if len(results) >= 2:
                break

    return "\n\n---\n\n".join(results) if results else None

def clear_table_cache() -> int:
    return 0
