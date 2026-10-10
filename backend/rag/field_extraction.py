# field_extraction.py

from __future__ import annotations

import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from backend.llm.router import call_with_completion, get_router

log = logging.getLogger(__name__)

NO_ANSWER = "I cannot find that information in the uploaded document."


@dataclass
class FieldSpec:
    name: str
    question: str
    validator: Optional[str] = None


MASTER_FIELD_SCHEMA: List[FieldSpec] = [
    FieldSpec("policy_no", "What is the policy number?", "policy_no"),
    FieldSpec("insurer_claim_no", "What is the insurer claim number?", "claim_no"),
    FieldSpec("insured_claim_ref_no", "What is the insured claim reference number?", "claim_no"),
    FieldSpec("insured_name", "What is the insured name?"),
    FieldSpec("insured_address", "What is the insured address?"),
    FieldSpec("insurer", "What is the insurer name?"),
    FieldSpec("type_of_policy", "What is the policy type?"),
    FieldSpec("policy_period", "What is the policy period (from and to dates)?"),
    FieldSpec("risk_location", "What is the risk location or loss location?"),
    FieldSpec("appointed_by", "Who appointed the surveyor?"),
    FieldSpec("date_of_appointment", "What is the date of appointment?", "date"),
    FieldSpec("invoice_no", "What is the main tax/commercial invoice number for the claim (not LR/AWB number)?", "invoice_no"),
    FieldSpec("invoice_date", "What is the invoice date?", "date"),
    FieldSpec("invoice_amount", "What is the invoice amount?", "amount"),
    FieldSpec("g_r_no", "What is the lorry receipt / GR / AWB number?", "claim_no"),
    FieldSpec("consignor", "Who is the consignor?"),
    FieldSpec("consignee", "Who is the consignee?"),
    FieldSpec("mode_of_transport", "What is the mode of transport?"),
    FieldSpec("bill_of_lading", "What is the bill of lading number?", "bl_no"),
    FieldSpec("affected_item_name", "What is the affected item name or description of affected goods?"),
    FieldSpec("description_of_goods", "What is the description of goods?"),
    FieldSpec("no_of_packages", "What is the number of packages?"),
    FieldSpec("sum_insured", "What is the sum insured?", "amount"),
    FieldSpec("policy_excess", "What is the policy excess/deductible?"),
    FieldSpec("gross_loss", "What is the gross loss amount?", "amount"),
    FieldSpec("net_loss", "What is the net loss amount?", "amount"),
    FieldSpec("date_of_loss", "What is the date of loss?", "date"),
    FieldSpec("cause_of_loss", "What is the cause of loss?"),
    FieldSpec("deductible_excess", "What is the deductible or excess?"),
    FieldSpec("loss_address", "What is the location of loss?"),
    FieldSpec("basis_of_valuation", "What is the basis of valuation?"),
]

_VALIDATORS = {
    "policy_no": re.compile(r"[A-Z0-9][A-Z0-9\-/]{6,}"),
    "claim_no": re.compile(r"[A-Z0-9][A-Z0-9\-/]{4,}"),
    "invoice_no": re.compile(r"[A-Z0-9][A-Z0-9\-/]{4,}"),
    "gstin": re.compile(r"\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]{3}\b"),
    "date": re.compile(r"\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b|\b\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4}\b"),
    "amount": re.compile(r"(?:rs\.?|₹)?\s*[\d,]+(?:\.\d{1,2})?"),
    "bl_no": re.compile(r"[A-Z]{2,6}[0-9\-/]{4,}"),
}


def _cleanup(value: str) -> str:
    value = re.sub(r"^[-:*\s]+", "", value).strip()
    value = value.replace("**", "").replace("`", "").strip()
    value = re.sub(r"\s+", " ", value)
    return value[:300]


def _validate(value: str, validator: Optional[str]) -> bool:
    if not value or not validator:
        return bool(value)
    rgx = _VALIDATORS.get(validator)
    if not rgx:
        return True
    return bool(rgx.search(value))


def _extract_first_page(context: str) -> Optional[int]:
    m = re.search(r"(?:Page|page)\s*(\d+)", context)
    if m:
        try:
            return int(m.group(1))
        except Exception:
            return None
    return None


def extract_fields_with_confidence(
    session_id: str,
    selected_docs: Optional[List[str]],
    retrieve_context_fn,
    base_fields: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, Any]]:
    router = get_router()
    base_fields = base_fields or {}
    detailed: Dict[str, Dict[str, Any]] = {}

    pending_specs: List[FieldSpec] = []

    for spec in MASTER_FIELD_SCHEMA:
        existing_val = (base_fields.get(spec.name) or "").strip() if isinstance(base_fields.get(spec.name), str) else base_fields.get(spec.name)
        if isinstance(existing_val, str) and existing_val:
            valid = _validate(existing_val, spec.validator)
            detailed[spec.name] = {
                "value": existing_val,
                "confidence": 0.92 if valid else 0.60,
                "source_page": None,
                "is_valid": valid,
                "source": "profile",
            }
        else:
            pending_specs.append(spec)

    def _extract_one(spec: FieldSpec) -> Dict[str, Any]:
        q = f"{spec.question} Return only the value. If unavailable return exactly: {NO_ANSWER}"
        context = retrieve_context_fn(
            session_id,
            q,
            selected_docs,
            top_k=int(os.getenv("FIELD_RAG_TOP_K", "12")),
            fetch_adjacent=True,
            subsection_nums=None,
            related_terms=None,
            enable_rerank=(os.getenv("FIELD_RERANKER_ENABLED", "false").lower() == "true"),
        )

        if not context:
            return {
                "name": spec.name,
                "value": None,
                "confidence": 0.0,
                "source_page": None,
                "is_valid": False,
                "source": "rag",
            }

        prompt = (
            "You are extracting one field from document context. "
            "Answer with only the value text, no explanation, no markdown.\n"
            f"Question: {spec.question}\n"
            f"Context:\n{context[:7000]}\n"
            "Value:"
        )
        outcome = call_with_completion(router, "complete", prompt, task="fast")
        ans = _cleanup(outcome.text) if outcome.complete else ""

        if not ans or NO_ANSWER.lower() in ans.lower():
            return {
                "name": spec.name,
                "value": None,
                "confidence": 0.0,
                "source_page": _extract_first_page(context),
                "is_valid": False,
                "source": "rag",
            }

        valid = _validate(ans, spec.validator)
        if not valid:
            from backend import strict_runtime as SR
            SR.fail("STRICT_FIELD_VALIDATION_FAILED")
            retry_prompt = (
                "The value may be malformed. Extract the exact value again from context "
                "without changing characters. Return only value.\n"
                f"Field: {spec.name}\n"
                f"Context:\n{context[:7000]}\n"
                "Value:"
            )
            retry = call_with_completion(router, "complete", retry_prompt, task="deep")
            retry_ans = _cleanup(retry.text) if retry.complete else ""
            if retry_ans and NO_ANSWER.lower() not in retry_ans.lower():
                ans = retry_ans
                valid = _validate(ans, spec.validator)

        confidence = 0.85 if valid else 0.45
        if spec.validator and valid:
            confidence = min(0.95, confidence + 0.05)

        return {
            "name": spec.name,
            "value": ans,
            "confidence": round(confidence, 2),
            "source_page": _extract_first_page(context),
            "is_valid": valid,
            "source": "rag",
        }

    workers = int(os.getenv("FIELD_EXTRACTION_WORKERS", "2"))
    workers = max(1, min(4, workers))

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = [ex.submit(_extract_one, spec) for spec in pending_specs]
        for fut in as_completed(futures):
            try:
                row = fut.result()
                name = row.pop("name")  
                detailed[name] = row
            except Exception as e:
                log.warning("Field extraction worker failed: %s", e)

    return detailed
