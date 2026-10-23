"""Retain Fire source contradictions and equipment identity outside damage counts."""
import json
import re

EQUIPMENT_KEY = "_fire_equipment_evidence"


def date_key(value):
    """Normalize Fire source dates and reject impossible calendar dates."""
    from datetime import date
    from backend.rag.repo_fill import _date_key
    key = _date_key(value)
    try:
        return key if key and date(*key) else None
    except ValueError:
        return None


def reconcile(repo, fields):
    from backend.rag.evidence_reconcile import claim_passages
    records, notes, garbled = [], [], []
    structure_damage, structure_safe = [], []
    for document, doc in (repo.get("documents") or {}).items():
        if doc.get("doc_type") == "POLICY":
            continue
        extracted = doc.get("fields") or {}
        for row in extracted.get("item_quantities") or []:
            if not isinstance(row, dict):
                continue
            role = str(row.get("equipment_role") or "")
            # Every source row retains its role. These records are evidence,
            # never an additive inventory or additional damaged quantities.
            records.append(dict(row, source_document=document,
                                source_page=row.get("page") or (doc.get("field_pages") or {}).get("item_quantities")))
            if re.search(r"\bstructur\w*\b", str(row.get("item") or ""), re.I) and re.search(
                    r"\bdamaged\b", str(row.get("condition") or ""), re.I):
                structure_damage.append(document)
        if str(extracted.get("transcription_quality") or "").lower() == "garbled":
            garbled.append(document)
            notes.append("FACT_CONFLICT: source transcription in %s is garbled - confirm damaged counts, "
                         "original and replacement serial numbers and source dates against the scan" % document)
    passages = claim_passages(repo)
    for document, page, body in passages:
        for line in str(body or "").splitlines():
            if re.search(r"\bstructur\w*\b[^.\n]{0,65}\b(?:no|not|un)\s*damaged\b", line, re.I):
                structure_safe.append({"document": document, "page": page, "reading": line})
            m = re.search(r"\bincident\s+occur\w*\s+(?:at|on)\s+(\S+)", line, re.I)
            if m and re.search(r"\d", m.group(1)):
                if not date_key(m.group(1)):
                    notes.append("FACT_CONFLICT: incident date OCR reading '%s' in %s (page %s) is malformed "
                                 "- verify the source date, do not infer a correction" % (m.group(1), document, page))
    if structure_damage and structure_safe:
        notes.append("FACT_CONFLICT: supporting structure reported damaged (%s) but also reported not damaged "
                     "(%s) - confirm condition and scope of claim" % (
                         ", ".join(dict.fromkeys(structure_damage)),
                         ", ".join(dict.fromkeys(r["document"] for r in structure_safe))))
    fields[EQUIPMENT_KEY] = json.dumps({"source_rows": records, "structure_condition_readings": structure_safe,
                                      "requires_review_documents": garbled,
                                      "unverified_source_passages": [{"document": d, "page": p, "text": t}
                                                                      for d, p, t in passages if d in garbled]},
                                     ensure_ascii=False)
    return list(dict.fromkeys(notes))
