"""The Document Analysis Card (DOCINT-1A) -- one per document, evidence-grounded.

`analyse_document(doc)` (a `loader.load_document` result) runs, deterministically and
offline: table extraction -> quality -> classification -> the class's analyser
(invoices in DOCINT-1C; other classes keep their generic labelled facts until their
phase) -> the card. `analyse_case(docs)` adds the cross-document relations this phase
owns (duplicates / renamed copies / the same invoice twice).

Every sentence of the card is composed from located facts; nothing is generated. A
specialised analyser that does not exist yet is named (`analysers`), never simulated.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from backend.docint import (accounting, fingerprint, invoice, provenance, quality, tables as tbl, taxonomy, units,
                            workbook)
from backend.docint.schemas import (DOCINT_RULES_VERSION, DOCINT_SCHEMA_VERSION, LAYOUT_INFERRED,
                                    MISMATCH, SOURCE_EXACT, DocumentFact, SourceRef)

CARD_VERSION = "docint-card-1.0"

# which specialised analyser owns a category, and in which phase
_ANALYSER = {
    "commercial": "DOCINT-1C invoice intelligence (invoice classes); other commercial documents: DOCINT-1D",
    "stock": "DOCINT-1D stock & transaction intelligence (pending)",
    "accounting": "DOCINT-1G financial / trend intelligence (pending)",
    "insurance": "DOCINT-1E policy / item / location mapping (pending)",
    "engineering": "DOCINT-1I reconciliation (pending)",
    "operational": "DOCINT-1H time-series intelligence (pending)",
    "authority": "DOCINT-1I reconciliation (pending)",
    "visual": "IMGINT (later programme)",
}
_LABEL_LINE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 .()/&'_-]{1,48}?)\s*[:\-–]\s+(\S.{0,160})$")
_LABEL_CELL = re.compile(r"^[A-Za-z][A-Za-z0-9 .()/&'_-]{1,48}$")
_DATE_KEYS = re.compile(r"(?i)date|dated|period|from|to|valid|as\s+on")
_NUMBER_KEYS = re.compile(r"(?i)\b(?:no|number|ref|reference|policy|claim|fir|report)\b")


def _generic_facts(doc: Dict[str, Any], limit: int = 0, heading=frozenset()) -> List[DocumentFact]:
    """'Label: value' lines and 2-cell label | value rows -- what the document itself labels.
    Rules 1.17: on a header-CONTEXT line (`heading`) the candidate pairing never depends on punctuation -- 'Gross: |
    Zorvex' and 'Gross\uff1a | Zorvex' give the same candidate reading as 'Gross | Zorvex' -- any trailing punctuation (Unicode Po / Pd) is ignored (the caller demotes it).
    Every other line reads as before."""
    out, seen = [], set()
    for ln in invoice.text_lines(doc):
        pair = None
        cells = ln["cells"]
        lab = cells[0] if len(cells) == 2 else ""
        if lab and (ln["page"], ln["line"]) in heading:
            while lab and (lab[-1].isspace() or unicodedata.category(lab[-1]) in ("Po", "Pd")):
                lab = lab[:-1]
        if len(cells) == 2 and _LABEL_CELL.match(lab) and not tbl.is_numeric(lab):
            pair = (lab, cells[1], 2)
        else:
            m = _LABEL_LINE.match(ln["text"])
            if m and "|" not in m.group(2):
                pair = (m.group(1), m.group(2), None)
        if not pair:
            continue
        key = re.sub(r"[^a-z0-9]+", "_", pair[0].lower()).strip("_")
        if not key or (key, pair[1]) in seen:
            continue
        seen.add((key, pair[1]))
        ref = SourceRef(document=doc["name"], source_hash=doc["sha256"], method=ln.get("method") or "",
                        page=ln["page"], sheet=ln.get("sheet", ""), line=ln["line"], column=pair[2],
                        logical_document_position=ln.get("logical_document_position"), verified_page=ln.get("verified_page"),
                        page_kind="LOGICAL" if ln.get("logical_document_position") else "PHYSICAL" if ln.get("verified_page") else "UNVERIFIED",
                        excerpt=ln["text"][:160])
        out.append(DocumentFact(document=doc["name"], source_hash=doc["sha256"], key="label." + key,
                                value=pair[1].strip(), ref=ref, basis="label: " + pair[0]).finalize())
        if limit and len(out) >= limit:
            break
    return out


def _v(part: Dict[str, Any], key: str) -> str:
    return str((part.get(key) or {}).get("value") or "")


def _about_invoice(cls: str, inv: Dict[str, Any]) -> str:
    h, t = inv["header"], inv["totals"]
    kind = cls.replace("_", " ").lower()
    s = "This is a %s" % kind
    if _v(h, "supplier_name"):
        s += " issued by %s" % _v(h, "supplier_name")
    if _v(h, "buyer_name"):
        s += " to %s" % _v(h, "buyer_name")
    if _v(h, "invoice_number"):
        s += ", number %s" % _v(h, "invoice_number")
    if _v(h, "invoice_date"):
        s += ", dated %s" % _v(h, "invoice_date")
    s += ", with %d line item(s)" % len(inv["lines"])
    if _v(t, "grand_total") and t['grand_total'].get('status') != 'REQUIRES_REVIEW':
        cur = _v(h, "currency")
        s += " and a stated grand total of %s%s" % (cur + " " if cur else "", _v(t, "grand_total"))
    s += "."
    mism = [c for c in inv["checks"] if c["status"] == MISMATCH]
    if mism:
        s += " %d arithmetic check(s) do not reconcile." % len(mism)
    return s


def analyse_document(doc: Dict[str, Any]) -> Dict[str, Any]:
    tables = tbl.extract_tables(doc)
    provenance.annotate_tables(doc, tables)      # P2.1: candidate column semantics (never a role)
    # P2.2: the multi-sheet / multi-table workbook representation (structure and candidates; spreadsheets only)
    wb = workbook.analyse(doc, tables)
    q = quality.document_quality(doc, tables)
    text = "\n".join(str(p.get("text") or "") for p in doc.get("pages") or [])
    cls = taxonomy.classify(text, [t.header() for t in tables if t.header_row is not None],
                            filename=doc["name"], modality=doc.get("modality", "text"))
    # P1 structural closure: a 'label | value' reading of a table's header row or header-CONTEXT row ('Gross | Zorvex'
    # over the column labels) is not a proved label / value statement -- the row's role is column heading context.
    # The text stays exact; the pairing is a candidate (REQUIRES_REVIEW, semantic UNRESOLVED).
    heading = invoice._header_context_lines(doc, tables)
    facts: List[DocumentFact] = _generic_facts(doc, heading=heading)
    for f in facts:
        if (f.ref.page, f.ref.line) in heading:
            f.status, f.semantic_status = "REQUIRES_REVIEW", "UNRESOLVED"
            f.basis = "HEADER_CONTEXT_ROW: a table heading row, not a proved label / value pair; " + f.basis
    labelled_lines = {(f.ref.page, f.ref.line) for f in facts}
    unstructured = tbl.unstructured_regions(doc, tables)
    # Stages 1-4 of source accountability, ONCE: every calculation scope and the ledger read these records.
    records = accounting.region_records(doc, tables, unstructured, labelled_lines)
    inv: Optional[Dict[str, Any]] = None
    # an UNRESOLVED document is never parsed as an invoice (a claim bill / stock list is not one)
    if cls.primary in taxonomy.ITEMISED_CLASSES:
        inv = invoice.parse_invoice(doc, tables, document_type=cls.primary, records=records)
        # DOCINT-P1: a quotation / estimate is item-parsed only when it states something itemised: a line, a
        # printed total or a LABELLED header particular (a layout-inferred guess alone is not one); a letter
        # classified as a quotation, or prose mentioning an invoice, is never an invoice parse
        if cls.primary not in taxonomy.INVOICE_CLASSES and not (
                inv["lines"] or inv["totals"] or any(f["status"] != LAYOUT_INFERRED for f in inv["header"].values())):
            inv = None
    review, missing, anomalies, contradictions = [], [], [], []
    if cls.status != "CLASSIFIED":
        review.append("Confirm the document type (%s; alternatives: %s)." % (
            cls.status, ", ".join(a["classification"] for a in cls.alternatives[:3]) or "none"))
    for a in q["abstained"]:
        missing.append("%s: %s" % (a.get("locator") or "document", a.get("reason")))
    for t in tables:
        roles = (t.quality or {}).get("row_roles") or []
        open_rows = [r for r in roles if r in ("possible_header", "unresolved", "sparse_review")]
        sem = tbl.semantic_summary(t)
        if open_rows:
            # Interpretation completeness is per table: the rows stay as exact source evidence.
            review.append("Table %s: %d row(s) retained with unproved column placement or role (%s); "
                          "their semantic interpretation requires review." % (
                              t.table_id, len(open_rows), ", ".join(sorted(set(open_rows)))))
        elif sem["unresolved_cells"]:
            # Any table kind: physical quality GOOD never means every field's meaning is verified.
            review.append("Table %s: %d cell(s) in row(s) %s have unproved semantic placement (%s); physical "
                          "quality %s is not semantic verification." % (
                              t.table_id, sem["unresolved_cells"], ", ".join(map(str, sem["unresolved_rows"])),
                              ", ".join(sem["review_reasons"]) or "UNRESOLVED", (t.quality or {}).get("status")))
    for u in unstructured:
        review.append("Page %s lines %d-%d look like an aligned text table that was not structured (%s)." % (
            u["page"], u["first_line"], u["last_line"], u["reason"].split(":")[0]))
    if q["ocr_pages"]:
        review.append("Pages %s are OCR transcriptions (unverified)." % ", ".join(map(str, q["ocr_pages"])))
    key_facts = [dict(key=f.key, value=f.value, status=f.status, ref=f.ref.__dict__) for f in facts]
    financial, items, about = {}, [], ""
    if inv is not None:
        review.extend(inv.get('review_points', []))
        for f in inv.get("source_readings", []):
            facts.append(DocumentFact(**{**f, "ref": SourceRef(**f["ref"])}))
        for readings in inv.get("conflicts", {}).values():
            for f in readings:
                facts.append(DocumentFact(**{**f, "ref": SourceRef(**f["ref"])}))
        for part in ("header", "totals"):
            for k, f in inv[part].items():
                facts.append(DocumentFact(**{**f, "ref": SourceRef(**f["ref"])}))
                key_facts.insert(0, dict(key=f["key"], value=f["value"], status=f["status"], ref=f["ref"]))
        for ln in inv["lines"]:
            for k, f in ln["fields"].items():
                facts.append(DocumentFact(**{**f, "ref": SourceRef(**f["ref"])}))
            items.append(dict(line_no=ln["line_no"], **{k: f["value"] for k, f in ln["fields"].items()}))
        financial = dict(totals={k: f["value"] for k, f in inv["totals"].items()},
                         currency=_v(inv["header"], "currency") or "UNRESOLVED (%s)" % inv["currency_note"],
                         checks=dict(total=len(inv["checks"]),
                                     **{s: sum(1 for c in inv["checks"] if c["status"] == s)
                                        for s in ("PASS", "PASS_ROUNDED", "MISMATCH", "NOT_CHECKABLE")}),
                         gst=inv["gst"])
        for fnd in inv["findings"]:
            (contradictions if fnd["code"] == "VALUE_CONFLICT" else anomalies).append(
                dict(fnd, level="RECONCILIATION REQUIRED", indicator_type="ANOMALY"))
        missing += ["%s not found in the document" % k.replace("_", " ") for k in inv["unresolved"]]
        for k, f in inv["header"].items():
            if f["status"] == LAYOUT_INFERRED:
                review.append("Confirm %s '%s' (%s)." % (k.replace("_", " "), f["value"], f["basis"]))
        about = _about_invoice(cls.primary if cls.primary in taxonomy.ITEMISED_CLASSES else "TAX_INVOICE", inv)
    else:
        label = cls.primary.replace("_", " ").lower() if cls.primary != "UNRESOLVED" else "an unresolved type"
        about = ("Classified as %s (%s). %d labelled fact(s) and %d table(s) were extracted; its specialised "
                 "analysis is %s." % (label, cls.status.lower().replace("_", " "), len(facts), len(tables),
                                      _ANALYSER.get(cls.category, "not defined yet")))
    dates = [k for k in key_facts if _DATE_KEYS.search(k["key"]) and re.search(r"\d", str(k["value"]))]
    numbers = [k for k in key_facts if _NUMBER_KEYS.search(k["key"]) and re.search(r"\d", str(k["value"]))]
    ident = dict(name=doc["name"], sha256=doc["sha256"], classification=cls.primary, category=cls.category,
                 issuer=_v(inv["header"], "supplier_name") if inv else "UNRESOLVED",
                 date=_v(inv["header"], "invoice_date") if inv else (str(dates[0]["value"]) if dates else "UNRESOLVED"),
                 document_number=_v(inv["header"], "invoice_number") if inv else (
                     str(numbers[0]["value"]) if numbers else "UNRESOLVED"),
                 pages=q["page_count"], sheets=sorted({p.get("sheet") for p in doc.get("pages") or [] if p.get("sheet")}),
                 extraction_methods=q["methods"], quality=q["overall"])
    fp = dict(file=doc["sha256"], text=fingerprint.text_fingerprint(doc),
              invoice=fingerprint.invoice_key(inv) if inv else None)
    # Preserve uninterpreted cells as canonical source evidence as well as the
    # normalized full extraction. These are rows, never scalar contradictions.
    for table in tables:
        for row in table.rows:
            for cell in row:
                if not cell.text:
                    continue
                key = "table.%s.column.%s" % (table.table_id, cell.ref.column)
                number = invoice.dec(cell.text)
                if isinstance(cell.value, (date, datetime)):
                    from backend.rag.evidence_foundation import normalize
                    normalized = normalize(cell.value)
                    fact = DocumentFact(doc["name"], doc["sha256"], key, normalized["normalized_value"], cell.ref,
                        status=cell.status, raw_text=cell.text, normalized=normalized["normalized_value"],
                        value_type=normalized["value_type"]).finalize()
                elif number is not None:
                    from backend.rag.evidence_foundation import normalize
                    fact = invoice._num_fact(doc, key, number, cell.ref, "source table cell",
                                             unit=normalize(cell.text)["unit"], status=cell.status)
                    fact.raw_text = cell.text
                else:
                    fact = DocumentFact(doc["name"], doc["sha256"], key, cell.text, cell.ref,
                                        status=cell.status, raw_text=cell.text).finalize()
                fact.semantic_status = tbl.cell_authority(cell)      # the ONE cell authority
                facts.append(fact)
    ledger = accounting.source_ledger(doc, tables, unstructured, labelled_lines, inv, records)
    card = dict(card_version=CARD_VERSION, schema_version=DOCINT_SCHEMA_VERSION, rules_version=DOCINT_RULES_VERSION,
                identification=ident, classification=cls.__dict__, about=about, key_facts=key_facts,
                tables=[tbl.table_summary(t, 4) for t in tables], financial=financial, items=items, dates=dates,
                evidence_authority=evidence_authority(tables, ledger, inv),
                policy_relevance=dict(status="NOT_ANALYSED", owner="DOCINT-1E"),
                contradictions=contradictions, anomalies=anomalies, missing_unclear=missing, relations=[],
                review_points=review, quality=q, source_inventory=source_inventory(doc), fingerprints=fp, invoice=inv,
                analysers=dict(classification="DOCINT-1A", tables="DOCINT-1B",
                               invoice="DOCINT-1C" if inv else "not applicable",
                               specialised=_ANALYSER.get(cls.category, "not defined yet")),
                full_extraction=dict(extraction_id=fingerprint.sha(doc["sha256"], DOCINT_SCHEMA_VERSION,
                                                                 DOCINT_RULES_VERSION, doc.get("pages"),
                                                                 [t.to_dict() for t in tables])[:24],
                                     tables=[t.to_dict() for t in tables], pages=doc.get("pages", []),
                                     unstructured_regions=unstructured,
                                     source_accounting=ledger,
                                     abstained=doc.get("abstained", [])),
                facts=list({f.fact_id: f.to_dict() for f in facts}.values()))
    # P1 closure: what the source inventory warns (an unproved character encoding, an assumed delimiter, formulas
    # whose results the file does not store) travels with the card as review points, never only in a flag
    card["review_points"] = list(card["review_points"]) + [w for w in card["source_inventory"].get("warnings", [])
                                                          if w not in card["review_points"]]
    _mark_encoding_uncertain(doc, card)
    _mark_formula_results(doc, card)
    # P2.3: logical document units -- which printed document each source region belongs to (structure, candidates
    # and each invoice unit's own readings; the document-level parse above is kept unchanged as the legacy projection)
    lu = units.segment(doc, tables, cls.primary)
    units.workbook_links(lu, wb)
    units.analyse_units(card, doc, lu)
    # P2.1: exact native source provenance on every fact (additive; values, statuses, identities unchanged)
    provenance.annotate_card(doc, card, tables)
    units.bind_card(card, doc, lu)
    units.legacy_projection(card, lu)
    card["logical_units"] = units.compact(lu)
    card["full_extraction"]["logical_units"] = lu
    if wb:
        card["workbook"] = workbook.compact(wb)
        card["full_extraction"]["workbook"] = wb
        regions = workbook.regions_by_sheet(wb)
        for group in provenance._fact_groups(card):
            for f in group:
                p = f.get("source_provenance") or {}
                if p.get("native") and "region_id" not in p:
                    cell = str(p["native"][0].get("address", "")).rpartition("!")[2]
                    p["region_id"] = workbook.region_of_cell(regions, (f.get("ref") or {}).get("sheet") or "", cell)
    return card


def source_inventory(doc: Dict[str, Any]) -> Dict[str, Any]:
    """DOCINT-P1: every page / sheet of the document as loaded, none dropped (hidden and empty sheets included):
    its method, native vs OCR route, size and EXTRACTED / EMPTY / UNREADABLE state, plus the document's own
    extraction status. An unreadable document is never an empty one, and a failed read never a document with
    zero values."""
    grids = {(g.get("page"), g.get("sheet", "")): g for g in doc.get("grids") or [] if g.get("kind") in ("xlsx", "csv")}
    abstained = doc.get("abstained") or []
    units, warnings = [], []
    for p in doc.get("pages") or []:
        g = grids.get((p.get("page"), p.get("sheet", "")))
        text = str(p.get("text") or "")
        filled = sum(1 for r in g["rows"] for _, v in r if v not in (None, "")) if g else None
        unreadable = bool(p.get("ocr_required")) and not p.get("ocr_available")
        sheet = p.get("sheet", "")
        signals = p.get("signals") or {}
        # P1 closure: every formula the file holds is source evidence (cell, formula text, the result the FILE
        # stored or its absence), whether or not a table was recognised -- never evaluated, never 0 for absent
        fcells = [dict(cell=ref, address="%s!%s" % (sheet, ref) if sheet else ref, interpretation="NOT_EVALUATED", **v)
                  for ref, v in sorted(((g or {}).get("formula_cells") or {}).items(),
                                       key=lambda kv: (kv[1].get("row") or 0, kv[1].get("column") or 0))]
        if g and not fcells and g.get("formulas"):        # an older grid shape: the formula text alone
            fcells = [dict(cell=ref, address="%s!%s" % (sheet, ref) if sheet else ref, formula=f,
                           cached_value_available=None, interpretation="NOT_EVALUATED")
                      for ref, f in sorted(g["formulas"].items())]
        missing = sum(1 for f in fcells if f.get("cached_value_available") is not True)
        content = ("FORMULAS_ONLY" if fcells and not filled else "VALUES_AND_FORMULAS" if fcells
                   else "VALUES" if (filled if g else text.strip()) else "EMPTY")
        unit = dict(
            page=p.get("page"), sheet=sheet, method=p.get("method"),
            route="OCR" if p.get("ocr_required") else "NATIVE", ocr_available=bool(p.get("ocr_available")),
            sheet_state=signals.get("state", "") if sheet else "",
            # P2.1 native worksheet identity: position in the workbook, whether the file's stored cells (explicit
            # blank vs missing) were read, how many stored cells hold no value
            sheet_index=g.get("sheet_index") if g else None,
            cell_presence_known=g.get("cell_presence_known") if g else None,
            explicit_blank_cells=len(g.get("explicit_blank_cells") or []) if g else 0,
            text_chars=len(text.strip()), rows=sum(1 for r in g["rows"] if r) if g else None, filled_cells=filled,
            formulas=len(fcells) if g else 0,
            formulas_without_cached_value=missing,
            formula_results=("" if not fcells else "NONE_STORED" if missing == len(fcells)
                             else "SOME_NOT_STORED" if missing else "ALL_STORED"),
            formula_cells=fcells,
            merged_ranges=len(g.get("merged_ranges") or []) if g else 0,
            merged_range_refs=list(g.get("merged_ranges") or []) if g else [],
            content=content if not unreadable else "UNREADABLE",
            flags=list(p.get("flags") or []),
            # a sheet / CSV unit is judged by its cells AND formulas (its page text always carries the sheet
            # marker line); a formula-only sheet is read source, its stored results disclosed separately
            status="UNREADABLE" if unreadable else "EMPTY" if content == "EMPTY" else "EXTRACTED")
        if g and g.get("kind") == "csv":
            unit.update(encoding=signals.get("encoding", ""), delimiter=signals.get("delimiter", ""),
                        record_widths=list(g.get("row_widths") or []),
                        # every explicitly present empty field after a record's last filled one (never a missing one)
                        trailing_empty_fields=[ref for r in g["rows"] for ref in _trailing_empty(r)])
        if "SOURCE_ENCODING_UNCERTAIN" in unit["flags"]:
            unit["encoding_status"] = "UNCERTAIN"
            warnings.append("SOURCE_ENCODING_UNCERTAIN: %s was decoded as %s; the file does not prove its character "
                            "encoding, so text outside plain ASCII may be misread and requires review" % (
                                ("sheet " + sheet) if sheet else "page %s" % p.get("page"),
                                signals.get("encoding") or "a fallback encoding"))
        if "CSV_DIALECT_ASSUMED" in unit["flags"]:
            warnings.append("CSV_DIALECT_ASSUMED: the field delimiter could not be detected; ',' was assumed")
        if missing:
            warnings.append("FORMULA_RESULT_NOT_STORED: %s holds %d formula cell(s) whose result the file does not "
                            "store; the formula text is kept, nothing is calculated" % (
                                ("sheet " + sheet) if sheet else "page %s" % p.get("page"), missing))
        units.append(unit)
    states = {u["status"] for u in units}
    cap = doc.get("capability") or {}
    limited = doc.get("resource_limited")
    if limited:
        # P2.2 targeted closure: a resource-limited read is never EMPTY, UNREADABLE-by-content or COMPLETE
        warnings.append("RESOURCE_LIMITED: the workbook's cells were not read (%s); its sheets are listed, nothing is "
                        "empty or complete, and the document requires review" % (
                            (limited.get("preflight") or {}).get("reason") or limited.get("stage")))
    if cap.get("status") not in ("SUPPORTED", "PARTIAL"):
        status = "NOT_ADMITTED"
    elif limited:
        status = "PARTIAL" if "EXTRACTED" in states else "RESOURCE_LIMITED"
    elif not units or any(str(a.get("reason", "")).startswith("SOURCE_UNREADABLE") for a in abstained):
        status = "UNREADABLE" if "EXTRACTED" not in states else "PARTIAL"
    elif states == {"UNREADABLE"}:
        status = "UNREADABLE"
    elif states == {"EMPTY"}:
        status = "EMPTY"
    elif "UNREADABLE" in states or abstained:
        status = "PARTIAL"
    else:
        status = "COMPLETE"
    return dict(status=status, capability=cap.get("status", ""), units=units,
                unit_states={k: sum(1 for u in units if u["status"] == k) for k in sorted(states)},
                abstained=len(abstained), warnings=warnings, **({"resource_limited": limited} if limited else {}),
                # COMPLETE / PARTIAL say what was READ, never that it was interpreted or verified
                note="the read state of every page / sheet; never an interpretation or financial verification")


def _trailing_empty(row) -> List[str]:
    refs = []
    for ref, v in reversed(row or []):
        if v not in (None, ""):
            break
        refs.append(ref)
    return refs[::-1] if any(v not in (None, "") for _, v in row or []) else []


def _formula_correspondence(doc: Dict[str, Any]) -> Dict[Any, Dict[str, Any]]:
    """{(sheet, text line): {row, cells: [(ref, printed text)], formulas: {ref: formula}}} for every page-text line of a
    formula-bearing sheet, from the loader's record of the cells it WROTE that line from (`text_line_cells`). Only
    lines whose native row holds a formula are kept."""
    out = {}
    for g in doc.get("grids") or []:
        formulas = g.get("formulas") or {}
        if not formulas or not g.get("text_line_cells"):
            continue
        values = {ref: v for r in g.get("rows") or [] for ref, v in r}
        printed = g.get("printed_cells") or {}
        for line, rec in g["text_line_cells"].items():
            fs = {ref: formulas[ref] for ref in rec["cells"] if ref in formulas}
            if fs:
                out[(g.get("sheet", ""), int(line))] = dict(
                    row=rec["row"], formulas=fs,
                    cells=[(ref, " ".join(str(printed.get(ref, "" if values.get(ref) is None else values.get(ref))).split()))
                           for ref in rec["cells"]])
    return out


def _resolve_mirror(f: Dict[str, Any], rec: Dict[str, Any]) -> Optional[str]:
    """The native cell a text-line reading came from, when the correspondence is PROVED: the reading names its text
    column, and the line's non-empty segments are exactly the row's non-empty native cells in order (same count, same
    text) -- position by construction, content only confirming it. Never by a value alone."""
    ref = f.get("ref") or {}
    col = ref.get("column")
    filled = [(r, t) for r, t in rec["cells"] if t]
    segs = [c.strip() for c in invoice._CELL_SPLIT.split(str(ref.get("excerpt") or "").strip().strip("|")) if c.strip()]
    if not isinstance(col, int) or not (1 <= col <= len(filled)) or [t for _, t in filled] != segs:
        return None
    return filled[col - 1][0]


def _may_originate(f: Dict[str, Any], text: str) -> bool:
    """Could this reading state that cell's value? Different content DISPROVES a common origin; equal content never
    proves one (it only leaves the origin open)."""
    reading = " ".join(str(f.get("raw_text") or f.get("value") or "").split())
    if not text or not reading:
        return False
    a, b = invoice.dec(text), invoice.dec(reading)
    return text in reading or (a is not None and b is not None and a == b)


def _mark_formula_results(doc: Dict[str, Any], card: Dict[str, Any]) -> None:
    """A value read from a FORMULA cell is the result the file stored for that formula -- exact as stored, but never
    recalculated or independently verified here. Its status becomes REQUIRES_REVIEW with the formula in its basis
    (GEF then carries it UNVERIFIED); the value, its locator and its identity are unchanged.

    P1 structural closure: the same applies to every OTHER representation of that cell. A reading taken from the
    sheet's page text (a summary 'Grand Total | 18' line, a label / value pair) has only a sheet + text-line locator;
    the loader records which native cells it wrote each line from, so such a reading is linked to its cell where
    the correspondence is proved (`_resolve_mirror`): `formula_origin` ESTABLISHED, the formula and the stored result
    inherited. Where the line's native row holds a formula the reading may state but the exact cell is not proved,
    `formula_origin` is UNRESOLVED (the candidate cells listed) and the reading is withheld the same way. No Excel
    address is ever written into the locator; the native row stays apart from the text line."""
    formulas = {(g.get("sheet", ""), ref): f for g in doc.get("grids") or [] for ref, f in (g.get("formulas") or {}).items()}
    if not formulas:
        return
    cached = {(g.get("sheet", ""), ref): v for g in doc.get("grids") or []
              for ref, v in (g.get("formula_cells") or {}).items()}
    mirrors = _formula_correspondence(doc)
    inv = card.get("invoice") or {}

    def withhold(f, formula, note):
        f["status"] = "REQUIRES_REVIEW"
        f["formula"] = formula
        if note not in str(f.get("basis") or ""):
            f["basis"] = (note + "; " + str(f["basis"])) if f.get("basis") else note

    for group in (card.get("facts") or [], card.get("key_facts") or [], list((inv.get("header") or {}).values()),
                  list((inv.get("totals") or {}).values()),
                  [f for ln in inv.get("lines") or [] for f in (ln.get("fields") or {}).values()],
                  inv.get("source_readings") or [], [f for fs in (inv.get("conflicts") or {}).values() for f in fs]):
        for f in group:
            ref = f.get("ref") or {}
            sheet = ref.get("sheet") or ""
            formula = formulas.get((sheet, ref.get("cell") or ""))
            if formula:
                withhold(f, formula, "FORMULA_CACHED_RESULT: the stored result of %s, not recalculated or verified" % formula)
                continue
            rec = mirrors.get((sheet, ref.get("line"))) if not ref.get("cell") and ref.get("line") is not None else None
            if rec is None:
                continue
            text = dict(rec["cells"])
            cell = _resolve_mirror(f, rec)
            if cell is not None and not _may_originate(f, text.get(cell, "")):
                cell = None                     # the position and the content disagree: the origin is not proved
            if cell is not None:
                if cell not in rec["formulas"]:
                    continue                    # proved to be another (non-formula) cell of the row
                cands = [cell]
            else:
                cands = [r for r in rec["formulas"] if _may_originate(f, text.get(r, ""))]
                if not cands:
                    continue                    # its content is no formula cell's: not formula-backed
            origin = dict(correspondence="ESTABLISHED" if cell else "UNRESOLVED", basis="LOADER_TEXT_LINE_RECORD",
                          sheet=sheet, text_line=ref.get("line"), native_row=rec["row"],
                          cells=[dict(cell=r, address="%s!%s" % (sheet, r) if sheet else r, formula=rec["formulas"][r],
                                      cached_value=(cached.get((sheet, r)) or {}).get("cached_value"),
                                      cached_value_available=(cached.get((sheet, r)) or {}).get("cached_value_available"),
                                      interpretation="NOT_EVALUATED") for r in cands])
            f["formula_origin"] = origin
            if cell:
                withhold(f, rec["formulas"][cell], "FORMULA_CACHED_RESULT: read from the page-text copy of %s, the stored "
                                                   "result of %s, not recalculated or verified" % (
                                                       origin["cells"][0]["address"], rec["formulas"][cell]))
            else:
                withhold(f, rec["formulas"][cands[0]] if len(cands) == 1 else "; ".join(rec["formulas"][r] for r in cands),
                         "FORMULA_ORIGIN_UNRESOLVED: read from page-text line %s of %s whose native row %s holds formula "
                         "cell(s) %s this reading may state; its exact cell is not proved, so it is not independent "
                         "source evidence" % (ref.get("line"), sheet or "the sheet", rec["row"], ", ".join(cands)))


def _mark_encoding_uncertain(doc: Dict[str, Any], card: Dict[str, Any]) -> None:
    """A unit whose character encoding is unproved (SOURCE_ENCODING_UNCERTAIN). Two questions, kept apart:

      TRANSCRIPTION -- a raw source cell (`table.*`) carrying a character outside plain ASCII is not presented as
        exact source text (an 8-bit fallback decoding can misread exactly that part); an ASCII cell keeps its exact
        transcription (its semantic role is already withheld by the table layer: SOURCE_ENCODING_UNCERTAIN);
      INTERPRETATION (P1 structural closure) -- every INTERPRETED reading of the unit (a header particular, a total,
        a labelled value, a line field) owes its meaning to labels, column mapping, party context or delimiter /
        record boundaries decoded under the unproved encoding. No reliable attribution separates an ASCII value from
        the uncertain text it depends on ('500' under 'Rate (é)'), so every interpreted reading of the unit is
        REQUIRES_REVIEW with semantic_status UNRESOLVED, whatever its own characters. The value, its locator and its
        identity (fact_id) are unchanged."""
    units = {(p.get("page"), p.get("sheet", "")): p for p in doc.get("pages") or []
             if "SOURCE_ENCODING_UNCERTAIN" in (p.get("flags") or [])}
    if not units:
        return
    inv = card.get("invoice") or {}
    seen = [card.get("facts") or [], card.get("key_facts") or [], list((inv.get("header") or {}).values()),
            list((inv.get("totals") or {}).values()), [f for ln in inv.get("lines") or [] for f in (ln.get("fields") or {}).values()],
            inv.get("source_readings") or [], [f for fs in (inv.get("conflicts") or {}).values() for f in fs]]
    for group in seen:
        for f in group:
            ref = f.get("ref") or {}
            page = units.get((ref.get("page"), ref.get("sheet", "")))
            if page is None:
                continue
            enc = (page.get("signals") or {}).get("encoding") or "a fallback encoding"
            if str(f.get("key") or "").startswith("table."):
                text = str(f.get("raw_text") or f.get("value") or "")
                if all(ord(ch) < 128 for ch in text):
                    continue
                note = "SOURCE_ENCODING_UNCERTAIN: decoded as %s; non-ASCII text requires review" % enc
            else:
                f["semantic_status"] = "UNRESOLVED"
                note = ("SOURCE_ENCODING_UNCERTAIN: decoded as %s; the labels, column mapping and record boundaries "
                        "this reading's meaning depends on are not proved, so its interpretation requires review" % enc)
            f["status"] = "REQUIRES_REVIEW"
            if "basis" in f and note not in str(f.get("basis") or ""):
                f["basis"] = (note + "; " + str(f["basis"])) if f.get("basis") else note


def evidence_authority(tables, ledger: Dict[str, Any], inv: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The COMPACT authority record every projection keeps (card_view, bulk API, chat): semantic table
    reliability, unresolved source regions, item coverage, tax state and each calculation's authorization.
    A compact view may drop payload -- never the uncertainty that qualifies it."""
    out = dict(tables=[dict(table_id=t.table_id, physical_quality=(t.quality or {}).get("status"),
                            **{k: v for k, v in tbl.semantic_summary(t).items() if k != "note"}) for t in tables],
               source_regions=dict(potentially_material_unresolved=len(ledger.get("unresolved", [])),
                                   by_materiality=ledger.get("by_materiality", {}),
                                   invariants=ledger.get("invariants", {})),
               note="structural quality is not semantic verification; unresolved regions and withheld "
                    "calculations are listed, never dropped")
    if inv:
        cov = inv.get("item_coverage") or {}
        out["invoice"] = dict(
            item_coverage=cov.get("status"), unresolved_item_rows=cov.get("unresolved_item_rows", 0),
            calculation_inputs=(cov.get("calculation_inputs") or {}).get("status"),
            unresolved_amount_lines=[x.get("line_no") for x in (cov.get("calculation_inputs") or {}).get("unresolved_lines", [])],
            unit_unresolved_lines=[x.get("line_no") for x in (cov.get("calculation_inputs") or {}).get("unit_unresolved_lines", [])],
            # the reason carries the complete printed pricing wording that was not interpreted (never dropped)
            unit_unresolved_detail=[dict(line_no=x.get("line_no"), status=x.get("status"), reason=x.get("reason"))
                                    for x in (cov.get("calculation_inputs") or {}).get("unit_unresolved_lines", [])],
            tax_state=(inv.get("tax_state") or {}).get("state"),
            authorization={k: v.get("status") for k, v in (inv.get("calculation_authorization") or {}).items()},
            # rules 1.11: the restriction travels with every projection (never dropped by a compact view)
            restriction=sorted({v.get("restriction") for v in (inv.get("calculation_authorization") or {}).values()
                                if v.get("restriction")}),
            withheld_lines=((inv.get("calculation_authorization") or {}).get("LINE_ARITHMETIC") or {}).get(
                "withheld_lines", []),
            checks=[dict(check_id=c.get("check_id"), status=c.get("status"),
                         authorization=(c.get("authorization") or {}).get("status"),
                         blockers=(c.get("authorization") or {}).get("blockers", []))
                    for c in inv.get("checks", []) if c.get("scope") == "document"])
    return out


def analyse_case(docs: List[Dict[str, Any]], cards: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    cards = cards if cards is not None else [analyse_document(d) for d in docs]
    dups = fingerprint.find_duplicates(cards)
    for fnd in dups:
        for c in cards:
            if c["identification"]["name"] in fnd["documents"]:
                others = [n for n in fnd["documents"] if n != c["identification"]["name"]]
                c["relations"] = [r for r in c["relations"] if r.get("code") != fnd["code"]] + [
                    dict(code=fnd["code"], with_documents=others, finding=fnd["finding"])]
    return dict(cards=cards, duplicates=dups,
                classification_counts=_counts(c["identification"]["classification"] for c in cards))


def _counts(it) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for x in it:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items()))


def error_card(name: str, sha256: str, err: Exception) -> Dict[str, Any]:
    """The card of a document the analysis could not complete: named, never guessed."""
    reason = "ANALYSIS_FAILED: %s: %s" % (type(err).__name__, str(err)[:160])
    return dict(card_version=CARD_VERSION, schema_version=DOCINT_SCHEMA_VERSION, rules_version=DOCINT_RULES_VERSION,
                identification=dict(name=name, sha256=sha256, classification="UNRESOLVED", category="unknown",
                                    issuer="UNRESOLVED", date="UNRESOLVED", document_number="UNRESOLVED", pages=0,
                                    sheets=[], extraction_methods=[], quality="UNREADABLE"),
                classification=dict(primary="UNRESOLVED", category="unknown", confidence=0.0, status="UNRESOLVED",
                                    alternatives=[], basis=[reason], review_required=True, filename_hint=name),
                about="The analysis of this document did not complete (%s)." % type(err).__name__,
                key_facts=[], tables=[], financial={}, items=[], dates=[],
                policy_relevance=dict(status="NOT_ANALYSED", owner="DOCINT-1E"), contradictions=[], anomalies=[],
                missing_unclear=[reason], relations=[], review_points=["Re-check this document: " + reason],
                source_inventory=dict(status="UNREADABLE", capability="", units=[], unit_states={}, abstained=0),
                quality=dict(overall="UNREADABLE", page_count=0, methods=[], pages=[], abstained=[]),
                fingerprints=dict(file=sha256, text=None, invoice=None), invoice=None,
                analysers=dict(classification="DOCINT-1A", tables="DOCINT-1B", invoice="not applicable",
                               specialised="not run"), facts=[])
