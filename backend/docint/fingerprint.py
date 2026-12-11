"""Duplicate / fingerprint model (DOCINT-1C). Deterministic; a duplicate is a FINDING
with its evidence, never a deletion and never an accusation.

Three fingerprints per document:
  * file:    sha256 of the bytes -- the same file under another name is a RENAMED copy;
  * text:    sha256 of the normalized text -- the same content re-saved / re-exported;
  * invoice: (supplier identity, invoice number, invoice date) -- the same invoice in two
             documents; with a different grand total it is a CONFLICT (number reused).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from backend.docint.schemas import sha


def text_fingerprint(doc: Dict[str, Any]) -> Optional[str]:
    t = " ".join(str(p.get("text") or "") for p in doc.get("pages") or [])
    t = re.sub(r"<[^>]+>|[|]", " ", t)
    t = re.sub(r"\s+", " ", t).strip().lower()
    return sha(t) if len(t) >= 40 else None


def _v(inv, part, key) -> str:
    return str(((inv or {}).get(part) or {}).get(key, {}).get("value") or "")


def invoice_key(inv: Dict[str, Any]) -> Optional[Dict[str, str]]:
    from backend.docint.invoice import _name_core
    no = re.sub(r"[^A-Z0-9]", "", _v(inv, "header", "invoice_number").upper())
    date = str(((inv or {}).get("header") or {}).get("invoice_date", {}).get("normalized") or "")
    supplier = _v(inv, "header", "supplier_gstin").upper() or " ".join(
        sorted(_name_core(_v(inv, "header", "supplier_name"))))
    if not (no and supplier):
        return None
    return dict(key=sha(supplier, no, date)[:20], supplier=supplier, number=no, date=date,
                grand_total=str(((inv.get("totals") or {}).get("grand_total") or {}).get("normalized") or ""))


def find_duplicates(cards: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    by_file: Dict[str, List[str]] = {}
    by_text: Dict[str, List[str]] = {}
    by_inv: Dict[str, List[Dict[str, Any]]] = {}
    by_amount: Dict[tuple, List[Dict[str, Any]]] = {}
    for c in cards:
        fp = c.get("fingerprints") or {}
        name = c["identification"]["name"]
        by_file.setdefault(fp.get("file", ""), []).append(name)
        if fp.get("text"):
            by_text.setdefault(fp["text"], []).append(name)
        k = fp.get("invoice")
        if k:
            by_inv.setdefault(k["key"], []).append(dict(k, document=name))
            if k["grand_total"] and k["date"]:
                by_amount.setdefault((k["supplier"], k["date"], k["grand_total"]), []).append(dict(k, document=name))
    files_dup = set()
    for h, names in by_file.items():
        if h and len(names) > 1:
            files_dup.add(h)
            findings.append(dict(code="EXACT_DUPLICATE_FILE" if len(set(names)) == 1 else "RENAMED_COPY",
                                 severity="MINOR", documents=sorted(names), evidence=dict(sha256=h),
                                 finding="identical file content under %d name(s): %s" % (
                                     len(set(names)), ", ".join(sorted(names)))))
    for h, names in by_text.items():
        file_hashes = {(c.get("fingerprints") or {}).get("file") for c in cards
                       if c["identification"]["name"] in names}
        if len(names) > 1 and not (len(file_hashes) == 1 and file_hashes <= files_dup):
            findings.append(dict(code="SAME_TEXT_DIFFERENT_FILE", severity="MINOR", documents=sorted(names),
                                 evidence=dict(text_sha256=h),
                                 finding="different files carrying the same text: %s" % ", ".join(sorted(names))))
    for key, rows in by_inv.items():
        docs = sorted({r["document"] for r in rows})
        if len(rows) < 2:
            continue
        totals = sorted({r["grand_total"] for r in rows if r["grand_total"]})
        file_hashes = {(c.get("fingerprints") or {}).get("file") for c in cards if c["identification"]["name"] in docs}
        if len(file_hashes) == 1:
            continue    # one file uploaded twice: reported above
        ev = dict(supplier=rows[0]["supplier"], invoice_number=rows[0]["number"], invoice_date=rows[0]["date"],
                  grand_totals={r["document"]: r["grand_total"] for r in rows})
        if len(totals) > 1:
            findings.append(dict(code="INVOICE_NUMBER_REUSED_DIFFERENT_AMOUNT", severity="MAJOR", documents=docs,
                                 evidence=ev, status="CONFLICT",
                                 finding="invoice %s of the same supplier and date appears with different grand "
                                         "totals (%s)" % (rows[0]["number"], ", ".join(totals))))
        else:
            findings.append(dict(code="DUPLICATE_INVOICE", severity="MAJOR", documents=docs, evidence=ev,
                                 finding="invoice %s of the same supplier and date appears in %d documents"
                                         % (rows[0]["number"], len(docs))))
    for (sup, date, total), rows in by_amount.items():
        numbers = sorted({r["number"] for r in rows})
        if len(numbers) > 1:
            findings.append(dict(code="POSSIBLE_DUPLICATE_INVOICE", severity="MINOR", status="REQUIRES_REVIEW",
                                 documents=sorted({r["document"] for r in rows}),
                                 evidence=dict(supplier=sup, date=date, grand_total=total, numbers=numbers),
                                 finding="same supplier, date and grand total under different invoice numbers (%s)"
                                         % ", ".join(numbers)))
    return findings
