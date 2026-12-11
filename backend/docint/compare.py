"""Cross-document comparison and reconciliation (universal analyser, checkpoint F). Deterministic, offline, DIAGNOSTIC.

Over the cards' own readings (labelled values, invoice particulars / totals, item-table rows, technical values, shared
identifiers, dates) -- never a second evidence store. Every compared value carries its exact source reference; nothing
is merged, chosen or authorised:

  EXACT_AGREEMENT           the printed values are identical
  NORMALIZED_AGREEMENT      equal after a stated normalization (number / date / case / spacing)
  DISCREPANCY               both present, comparable, different (a numeric difference is stated with its operands)
  MISSING                   a value one document states and another does not (never zero)
  UNIT_INCOMPATIBLE         quantities in different units with no documented conversion: not compared
  UNMATCHED / AMBIGUOUS     an item with no counterpart / with more than one plausible counterpart

Arithmetic here is diagnostic only: LINE_ARITHMETIC_AUTHORITY_RESTRICTED and DOCUMENT_WIDE_AUTHORITY_RESTRICTED stay
unconditional -- no comparison authorises a financial finding, an admissibility or an assessment.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from backend.docint.invoice import dec, is_item_table, map_columns, _SUMMARY_ROW
from backend.docint.retrieve import _route, passages, tokens, where

COMPARE_VERSION = "docint-compare-1.2"     # 1.2: quantity / per-unit rate compared only on one documented unit; a table total row is a located printed total
AUTHORITY = dict(status="DIAGNOSTIC_ONLY", restrictions=["LINE_ARITHMETIC_AUTHORITY_RESTRICTED",
                                                          "DOCUMENT_WIDE_AUTHORITY_RESTRICTED"],
                 note="a comparison states what the documents print; it authorises no financial or claim decision")
# labels that name a document's own furniture (its date, addressee, signature ...), not one fact two documents share
_GENERIC = frozenset("date to from sub subject name note sd signature cc m in on sent importance designation "
                     "disclaimer place page ref".split())
_DATE = re.compile(r"^\s*(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\s*$|^\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*$")
_TECH = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(kW|kWp|MW|MWp|kVA|MVA|kV|V|A|HP|Hz|RPM|rpm|kWh|MWh|mm|cm|m|kg|MT|Ton|"
                   r"tonnes?|bar|°C|Nm|Ah|ohm|Ω)(?![\w])")
_IDENT = re.compile(r"(?<![\w-])(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9][A-Z0-9/-]{4,}[A-Z0-9](?![\w-])")


def parse_date(text: Any) -> Tuple[Optional[str], str]:
    """(ISO date or None, basis). Day-first is the Indian convention: a reading where both parts are <= 12 is
    flagged DMY_ASSUMED, never silently certain."""
    m = _DATE.match(str(text or ""))
    if not m:
        return None, ""
    try:
        if m.group(4):
            return date(int(m.group(4)), int(m.group(5)), int(m.group(6))).isoformat(), "ISO"
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = y + 2000 if y < 100 else y
        return date(y, mo, d).isoformat(), ("DMY_ASSUMED" if d <= 12 and mo <= 12 and d != mo else "DMY")
    except ValueError:
        return None, "NOT_A_CALENDAR_DATE"


def _norm_text(v: Any) -> str:
    return " ".join(str(v or "").casefold().split()).strip(" .,:;")


# spelling variants of ONE unit only -- never a conversion between units (kg / tonne, m / km stay different units)
_UNIT_ALIAS = {"no": "nos", "nos": "nos", "number": "nos", "numbers": "nos", "pc": "pcs", "pcs": "pcs", "piece": "pcs",
               "pieces": "pcs", "kgs": "kg", "kilogram": "kg", "kilograms": "kg", "mtr": "m", "mtrs": "m", "meter": "m",
               "meters": "m", "metre": "m", "metres": "m", "kms": "km", "kilometre": "km", "kilometer": "km",
               "kilometres": "km", "kilometers": "km", "tonnes": "tonne", "ton": "tonne", "tons": "tonne", "bags": "bag",
               "sets": "set", "jobs": "job", "trips": "trip", "ltr": "l", "ltrs": "l", "litre": "l", "litres": "l",
               "liter": "l", "liters": "l", "units": "unit", "drums": "drum", "rolls": "roll", "coils": "coil"}


def unit_key(u: Any) -> str:
    """One unit's spelling variants as one key ('Nos.' / 'No' -> 'nos'); '' when no unit is printed."""
    t = _norm_text(u).rstrip(".")
    return _UNIT_ALIAS.get(t, t)


def unit_basis(ua: Any, ub: Any) -> str:
    """SAME_UNIT only when both sides print the same unit; UNITS_DIFFER / UNIT_NOT_STATED otherwise."""
    a, b = unit_key(ua), unit_key(ub)
    return "SAME_UNIT" if a and b and a == b else "UNITS_DIFFER" if a and b else "UNIT_NOT_STATED"


def value_compare(values: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Status of one compared field across >= 2 source values ({document, value, ...})."""
    present = [v for v in values if str(v.get("value") or "").strip()]
    if len(present) < len(values):
        status = "MISSING"
    else:
        status = None
    raw = {str(v["value"]).strip() for v in present}
    out: Dict[str, Any] = {}
    if len(present) >= 2:
        if len(raw) == 1:
            status = status or "EXACT_AGREEMENT"
        else:
            dates = [parse_date(v["value"]) for v in present]
            nums = [dec(v["value"]) for v in present]
            if all(d[0] for d in dates):
                same = len({d[0] for d in dates}) == 1
                out["normalized"] = [d[0] for d in dates]
                out["normalization"] = sorted({d[1] for d in dates})
                status = status or ("NORMALIZED_AGREEMENT" if same else "DISCREPANCY")
                if not same:
                    ds = sorted(date.fromisoformat(d[0]) for d in dates)
                    out["difference"] = "%d day(s)" % (ds[-1] - ds[0]).days
            elif all(n is not None for n in nums):
                same = len(set(nums)) == 1
                out["normalized"] = [str(n) for n in nums]
                status = status or ("NORMALIZED_AGREEMENT" if same else "DISCREPANCY")
                if not same and len(nums) == 2:
                    out["difference"] = str(nums[1] - nums[0])
                    out["calculation"] = "%s - %s" % (nums[1], nums[0])
            else:
                same = len({_norm_text(v["value"]) for v in present}) == 1
                status = status or ("NORMALIZED_AGREEMENT" if same else "DISCREPANCY")
    return dict(out, status=status or "MISSING")


def _src(card, ref, value, raw=None, fact_id=None, **extra):
    ref = ref or {}
    p = dict(document=(card.get("identification") or {}).get("name"), document_version_id=card.get("document_version_id"),
             page=ref.get("page"), sheet=ref.get("sheet") or "", line=ref.get("line"), cell=ref.get("cell") or
             ref.get("source_cell"), table_id=ref.get("table_id"), row=ref.get("row"))
    # compare 1.2: the binding travels with every compared value -- content hash, column, page kind, OCR / native route
    bind = dict(source_hash=(card.get("identification") or {}).get("sha256"), column=ref.get("column"),
                page_kind=ref.get("page_kind"), route=_route(card).get((ref.get("page"), ref.get("sheet") or ""), ""))
    return dict(p, value=value, raw_text=raw if raw is not None else value, fact_id=fact_id, where=where(p),
                **{k: v for k, v in bind.items() if v not in (None, "")}, **extra)


def labelled_values(card: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """{field: [source value]} -- the document's own labelled readings and invoice particulars / totals."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    inv = card.get("invoice") or {}
    for part in ("header", "totals"):
        for k, f in (inv.get(part) or {}).items():
            if k.startswith("_") or not isinstance(f, dict):
                continue
            out.setdefault(k, []).append(_src(card, f.get("ref"), f.get("value"), f.get("raw_text"), f.get("fact_id"),
                                              status=f.get("status")))
    ids = {(x.get("key"), (x.get("ref") or {}).get("page"), (x.get("ref") or {}).get("line"), str(x.get("value"))): x.get("fact_id")
           for x in card.get("facts") or []}
    for f in (card.get("key_facts") or []) + (card.get("dates") or []):
        if not f.get("fact_id"):
            ref = f.get("ref") or {}
            f = dict(f, fact_id=ids.get((f.get("key"), ref.get("page"), ref.get("line"), str(f.get("value")))))
        k = str(f.get("key") or "")
        if not k.startswith("label."):
            continue
        k = k[6:]
        if k in _GENERIC or not k:
            continue
        vals = out.setdefault(k, [])
        if not any(v["value"] == f.get("value") and v["line"] == (f.get("ref") or {}).get("line") for v in vals):
            vals.append(_src(card, f.get("ref"), f.get("value"), fact_id=f.get("fact_id"), status=f.get("status")))
    return out


def item_rows(card: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every item row of every item table (header mapped by the invoice column vocabulary), cells verbatim + located;
    summary / total rows are kept apart (kind TOTAL_ROW), never items."""
    out, last = [], None
    for t in (card.get("full_extraction") or {}).get("tables") or []:
        rows = t.get("rows") or []
        cont = None
        for h in range(min(5, len(rows))):
            texts = [str(c.get("raw_text") or c.get("text") or "") for c in rows[h]]
            mapping = map_columns(texts)
            if is_item_table(mapping):
                break
        else:
            # a header-less table right after an item table on the same page / sheet: a CANDIDATE continuation of it
            if not last or (last[0], last[1]) != (t.get("page"), t.get("sheet") or ""):
                continue
            h, mapping, cont = -1, last[2], last[3]
        last = (t.get("page"), t.get("sheet") or "", mapping, cont or t.get("table_id"))
        for r in rows[h + 1:]:
            filled = [c for c in r if str(c.get("raw_text") or c.get("text") or "").strip()]
            if filled and all((c.get("col") if c.get("col") is not None else -1) < 0 for c in filled):
                # the extractor did not establish this row's columns (header and row widths differ): the cells are
                # kept in order with NO column meaning -- compared only position by position, never by role
                texts = [str(c.get("raw_text") or c.get("text")) for c in filled]
                kind = "TOTAL_ROW" if _SUMMARY_ROW.match(texts[0]) or not re.search(r"[A-Za-z]", " ".join(texts))                     else "ITEM_UNALIGNED"
                desc = max((x for x in texts if re.search(r"[A-Za-z]{3}", x)), key=len, default="")
                fields = {"cell_%d" % (k + 1): _src(card, c.get("ref"), str(c.get("raw_text") or c.get("text")))
                          for k, c in enumerate(filled)}
                code = texts[0] if _IDENT.fullmatch(texts[0].upper()) or re.fullmatch(r"[A-Z]{1,5}-?\d{1,6}", texts[0]) else ""
                out.append(dict(kind=kind, table_id=t.get("table_id"), continuation_of=cont, fields=dict(
                    fields, **({"description": _src(card, filled[texts.index(desc)].get("ref"), desc)} if desc else {}),
                    **({"item_code": _src(card, filled[0].get("ref"), code)} if code else {})),
                    columns="NOT_ESTABLISHED", cell_count=len(filled)))
                continue
            cells = {mapping[c.get("col")]: c for c in r if c.get("col") in mapping
                     and str(c.get("raw_text") or c.get("text") or "").strip()}
            if not cells:
                continue
            first = str(next((c.get("raw_text") or c.get("text") for c in r if str(c.get("raw_text") or c.get("text") or "").strip()), ""))
            kind = "TOTAL_ROW" if _SUMMARY_ROW.match(first) or (
                "description" not in cells and "item_code" not in cells) else "ITEM"
            out.append(dict(kind=kind, table_id=t.get("table_id"), continuation_of=cont, fields={
                k: _src(card, c.get("ref"), str(c.get("raw_text") or c.get("text"))) for k, c in cells.items()}))
    return out


_TOTAL_KEYS = ("grand_total", "total_unlabelled", "total_amount", "invoice_total", "net_total", "total_value", "total")


def printed_total(card: Dict[str, Any], lv=None, rows=None) -> Optional[Dict[str, Any]]:
    """compare 1.2: the document's printed total -- its labelled total, else the amount its item table's own total row
    prints (located; a reading, never an extracted or authorised invoice total). None when neither is printed."""
    lv = labelled_values(card) if lv is None else lv
    for k in _TOTAL_KEYS:
        if lv.get(k):
            return dict(lv[k][0], label=k, basis="LABELLED_TOTAL")
    for r in (item_rows(card) if rows is None else rows):
        if r["kind"] != "TOTAL_ROW":
            continue
        f = r["fields"]
        v = next((f[k] for k in ("line_total", "amount", "taxable_value") if f.get(k) and dec(f[k].get("value")) is not None),
                 None)
        if v:
            return dict(v, label="table total row", basis="TABLE_TOTAL_ROW",
                        note="the amount printed in the item table's total row (not an extracted invoice total)")
    return None


def _desc_tokens(row) -> set:
    return {t for t in tokens((row["fields"].get("description") or {}).get("value")) if len(t) > 1}


def _jacc(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def _num_field(a, b, key):
    va, vb = a["fields"].get(key), b["fields"].get(key)
    vals = [dict(va or {}, value=(va or {}).get("value", "")), dict(vb or {}, value=(vb or {}).get("value", ""))]
    return dict(field=key, values=vals, **value_compare(vals))


def match_items(rows_a: List[Dict[str, Any]], rows_b: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Item correspondence: an identical item code is EXACT; else a unique best description match (token overlap >=
    0.6, the runner-up >= 0.1 behind) is PROBABLE; two near-equal candidates are AMBIGUOUS; nothing forced."""
    A = [r for r in rows_a if r["kind"] in ("ITEM", "ITEM_UNALIGNED")]
    B = [r for r in rows_b if r["kind"] in ("ITEM", "ITEM_UNALIGNED")]
    used, pairs, ambiguous = set(), [], []
    code = lambda r: _norm_text((r["fields"].get("item_code") or {}).get("value"))
    for i, a in enumerate(A):
        j = next((j for j, b in enumerate(B) if j not in used and code(a) and code(a) == code(b)), None)
        if j is not None:
            used.add(j)
            pairs.append((i, j, "EXACT_IDENTIFIER", 1.0))
    matched_a = {p[0] for p in pairs}
    for i, a in enumerate(A):
        if i in matched_a:
            continue
        scores = sorted(((_jacc(_desc_tokens(a), _desc_tokens(b)), j) for j, b in enumerate(B) if j not in used),
                        reverse=True)
        if not scores or scores[0][0] < 0.6:
            continue
        if len(scores) > 1 and scores[0][0] - scores[1][0] < 0.1:
            ambiguous.append(dict(item=a["fields"].get("description"), candidates=[B[j]["fields"].get("description")
                                                                                   for s, j in scores[:3]]))
            matched_a.add(i)
            continue
        used.add(scores[0][1])
        pairs.append((i, scores[0][1], "PROBABLE_DESCRIPTION", round(scores[0][0], 3)))
        matched_a.add(i)
    out = []
    for i, j, mbasis, conf in pairs:
        a, b = A[i], B[j]
        if a.get("columns") == "NOT_ESTABLISHED" or b.get("columns") == "NOT_ESTABLISHED":
            if a.get("cell_count") == b.get("cell_count"):
                fields = [dict(_num_field(a, b, k), column="NOT_ESTABLISHED (position %s)" % k[5:])
                          for k in sorted((k for k in a["fields"] if k.startswith("cell_")), key=lambda k: int(k[5:]))]
            else:
                fields = [dict(field="row", status="NOT_COMPARED", values=[a["fields"].get("description"),
                          b["fields"].get("description")], note="row layouts differ and no column is established")]
        else:
            fields = [_num_field(a, b, k) for k in ("quantity", "uom", "rate", "amount", "line_total", "description")
                      if a["fields"].get(k) or b["fields"].get(k)]
        ua, ub = (a["fields"].get("uom") or {}).get("value") or "", (b["fields"].get("uom") or {}).get("value") or ""
        basis = unit_basis(ua, ub)
        if basis != "SAME_UNIT" and not any(f["field"] == "row" for f in fields):
            # compare 1.2: a quantity or a per-unit rate is compared (equal OR different) only on ONE documented unit;
            # equal numbers in different units are not an agreement, and an unstated unit is never assumed
            for f in fields:
                if f["field"] in ("quantity", "rate") and f["status"] != "MISSING":
                    f.update(status="UNIT_INCOMPATIBLE" if basis == "UNITS_DIFFER" else "UNIT_BASIS_UNKNOWN",
                             difference=None, calculation=None, normalized=None,
                             note=("units differ (%s / %s) and no conversion is documented: %s not compared" % (
                                 ua, ub, "the per-unit rate is" if f["field"] == "rate" else "the quantity is")
                                   if basis == "UNITS_DIFFER" else "no unit is printed for %s: the %s basis is not "
                                   "established, not compared" % (" and ".join(x for x, u in (("the first row", ua),
                                                                                              ("the second row", ub)) if not u),
                                                                 f["field"])))
        out.append(dict(match=mbasis, confidence=conf, item_a=a["fields"].get("description") or a["fields"].get("item_code"),
                        item_b=b["fields"].get("description") or b["fields"].get("item_code"), fields=fields,
                        item_code_a=(a["fields"].get("item_code") or {}).get("value"),
                        item_code_b=(b["fields"].get("item_code") or {}).get("value"),
                        unit_basis=dict(a=ua, b=ub, status=basis),
                        differs=any(f["status"] in ("DISCREPANCY", "UNIT_INCOMPATIBLE", "UNIT_BASIS_UNKNOWN", "MISSING")
                                    for f in fields)))
    return dict(matched=out, ambiguous=ambiguous,
                unmatched_a=[A[i]["fields"].get("description") or A[i]["fields"].get("item_code") for i in range(len(A))
                             if i not in matched_a],
                unmatched_b=[B[j]["fields"].get("description") or B[j]["fields"].get("item_code") for j in range(len(B))
                             if j not in used],
                rule="identical item code, else unique description token overlap >= 0.6 (runner-up 0.1 behind)")


def technical_values(card: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every value-with-unit the document prints (kW, V, A, HP ...), each with its line / cell context."""
    out = []
    for p in passages(card):
        if p["kind"] == "TABLE_ROW":
            continue
        for m in _TECH.finditer(p["text"]):
            out.append(dict(value=m.group(1), unit=m.group(2), context=p["text"][:160], where=where(p),
                            document=p["document"], page=p.get("page"), sheet=p.get("sheet"), line=p.get("line"),
                            cell=p.get("cell"), header=p.get("header")))
    return out


def identifiers(card: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """{identifier: [where]} -- serial / model / reference shaped tokens (letters + digits) the document prints."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for p in passages(card):
        if p["kind"] == "TABLE_ROW":
            continue
        for m in _IDENT.finditer(p["text"]):
            tok = m.group(0).strip("-/")
            if len(tok) >= 6:
                out.setdefault(tok, []).append(dict(where=where(p), context=p["text"][:160], document=p["document"],
                                                    page=p.get("page"), line=p.get("line"), cell=p.get("cell")))
    return out


def column_comparisons(card: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Within one document: a table that sets value columns side by side (e.g. Parameter | Original | Replacement):
    every row whose columns differ, with each cell located."""
    out = []
    for t in (card.get("full_extraction") or {}).get("tables") or []:
        rows = t.get("rows") or []
        if len(rows) < 2 or len(rows[0]) < 3 or is_item_table(map_columns([str(c.get("raw_text") or "") for c in rows[0]])):
            continue
        head = [str(c.get("raw_text") or c.get("text") or "") for c in rows[0]]
        if any(not h.strip() or dec(h) is not None for h in head):
            continue        # a header row with blank or numeric cells names no columns to compare
        for r in rows[1:]:
            cells = [c for c in r]
            if len(cells) < 3:
                continue
            vals = [dict(column=head[k] if k < len(head) else str(k), value=str(c.get("raw_text") or c.get("text") or ""),
                         where=where(dict(document=(card.get("identification") or {}).get("name"),
                                          page=t.get("page"), sheet=t.get("sheet"), cell=(c.get("ref") or {}).get("cell"))))
                    for k, c in enumerate(cells[1:], start=1)]
            cmp = value_compare([dict(value=v["value"]) for v in vals])
            out.append(dict(table_id=t.get("table_id"), parameter=str(cells[0].get("raw_text") or ""), values=vals,
                            status=cmp["status"], difference=cmp.get("difference")))
    return out


def compare(cards: List[Dict[str, Any]], names: Optional[List[str]] = None) -> Dict[str, Any]:
    """Compare the selected documents (all when none named): labelled fields, items (pairwise), technical values,
    shared identifiers, dates and within-document column comparisons -- every value located."""
    chosen = [c for c in cards if not names or (c.get("identification") or {}).get("name") in names]
    docs = [(c.get("identification") or {}).get("name") for c in chosen]
    fields: Dict[str, Dict[str, List]] = {}
    for c in chosen:
        for k, vals in labelled_values(c).items():
            fields.setdefault(k, {})[docs[chosen.index(c)]] = vals
    field_rows = []
    for k, per in sorted(fields.items()):
        if len(per) < 2:
            continue
        values = [v for d in docs if d in per for v in per[d][:3]]
        field_rows.append(dict(field=k, documents=sorted(per), values=values, **value_compare(values)))
    rows = {d: item_rows(c) for d, c in zip(docs, chosen)}
    # compare 1.2: every document's printed total (labelled, else its table's total row) is one comparable field, so a
    # total a table prints is never reported missing because no total LABEL was extracted
    totals = {d: printed_total(c, rows=rows[d]) for d, c in zip(docs, chosen)}
    if len([d for d in docs if totals[d]]) >= 2:
        tv = [totals[d] for d in docs if totals[d]]
        field_rows.append(dict(field="printed_total", documents=[d for d in docs if totals[d]], values=tv,
                               basis=sorted({t["basis"] for t in tv}), **value_compare(tv)))
    missing = [dict(field=k, stated_in=sorted(per), not_stated_in=[d for d in docs if d not in per],
                    values=[v for d in per for v in per[d][:2]])
               for k, per in sorted(fields.items()) if len(per) == 1 and len(docs) >= 2
               and k in {"invoice_number", "quotation_number", "invoice_date", "grand_total", "date_of_loss",
                         "policy_no", "policy_number", "claim_no", "serial_no", "fir_no"}
               and not (k == "grand_total" and all(totals[d] for d in docs))]
    missing += [dict(field="printed_total", stated_in=[d for d in docs if totals[d]],
                     not_stated_in=[d for d in docs if not totals[d]], values=[totals[d] for d in docs if totals[d]])
                for _ in [0] if len(docs) >= 2 and any(totals.values()) and not all(totals.values())]
    item_cmp = []
    texts = {d: [p for p in passages(c) if p["kind"] == "TEXT_LINE"] for d, c in zip(docs, chosen)}

    def in_text(item, doc):
        # an item no table of `doc` holds may still be printed in its text: never reported missing then
        code = _norm_text((item or {}).get("value"))
        hits = [p for p in texts[doc] if code and code in _norm_text(p["text"])]
        return [dict(where=where(p), text=p["text"]) for p in hits[:3]]

    def similar_in(item, doc):
        # the other document prints an item of the same description (already paired with a sibling row): ambiguous
        tk = {t for t in tokens((item or {}).get("value")) if len(t) > 1}
        return [r["fields"].get("description") for r in rows[doc] if r["kind"].startswith("ITEM") and tk
                and _jacc(tk, _desc_tokens(r)) >= 0.6]

    for i in range(len(docs)):
        for j in range(i + 1, len(docs)):
            if any(r["kind"].startswith("ITEM") for r in rows[docs[i]]) and                     any(r["kind"].startswith("ITEM") for r in rows[docs[j]]):
                m = match_items(rows[docs[i]], rows[docs[j]])
                for side, other in (("unmatched_a", docs[j]), ("unmatched_b", docs[i])):
                    src_doc = docs[i] if side == "unmatched_a" else docs[j]
                    kept = []
                    for it in m[side]:
                        # compare 1.2: an item with no counterpart keeps its own row's printed values (quantity, unit,
                        # rate, amount), so an extra billed item is reported with what it bills
                        row = next((r for r in rows[src_doc] if r["kind"].startswith("ITEM") and (
                            r["fields"].get("description") is it or r["fields"].get("item_code") is it)), None)
                        vals = {k: dict(value=v.get("value"), where=v.get("where"))
                                for k, v in ((row or {}).get("fields") or {}).items()
                                if k in ("item_code", "quantity", "uom", "rate", "amount", "line_total") and isinstance(v, dict)}
                        sim = similar_in(it, other)
                        if sim:
                            kept.append(dict(item=it, status="AMBIGUOUS_DUPLICATE_DESCRIPTION", other_document=other,
                                             found_at=[], candidates=sim, row_values=vals, note="the same description is "
                                             "printed on more than one row; which rows correspond is not established"))
                            continue
                        found = in_text(it, other)
                        kept.append(dict(item=it, status="PRESENT_IN_TEXT_NOT_IN_ANY_TABLE" if found else "NOT_FOUND",
                                         other_document=other, found_at=found, row_values=vals))
                    m[side] = kept
                item_cmp.append(dict(document_a=docs[i], document_b=docs[j], **m))
    ids: Dict[str, List] = {}
    for c in chosen:
        for tok, locs in identifiers(c).items():
            ids.setdefault(tok, []).extend(locs)
    shared = {k: v for k, v in sorted(ids.items()) if len({x["document"] for x in v}) >= 2}
    tech = {d: technical_values(c) for d, c in zip(docs, chosen)}
    contradictions = [r for r in field_rows if r["status"] == "DISCREPANCY"]
    return dict(documents=docs, version=COMPARE_VERSION, authority=AUTHORITY, fields=field_rows,
                contradictions=contradictions, missing=missing, items=item_cmp, shared_identifiers=shared,
                printed_totals={d: totals[d] for d in docs},
                technical_values=tech, within_document=[dict(document=d, rows=column_comparisons(c))
                                                        for d, c in zip(docs, chosen) if column_comparisons(c)])


def chronology(cards: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every dated labelled reading of every document, in date order, each with its label and source."""
    out = []
    for c in cards:
        for k, vals in labelled_values(c).items():
            for v in vals:
                iso, basis = parse_date(v["value"])
                if iso:
                    out.append(dict(date=iso, basis=basis, label=k.replace("_", " "), value=v["value"], where=v["where"],
                                    document=v["document"]))
        for f in c.get("dates") or []:
            iso, basis = parse_date(f.get("value"))
            if iso and str(f.get("key")) in ("label.date",):
                out.append(dict(date=iso, basis=basis, label="document date", value=f.get("value"),
                                where=where(dict(f.get("ref") or {}, document=(c.get("identification") or {}).get("name"))),
                                document=(c.get("identification") or {}).get("name")))
    seen, uniq = set(), []
    for e in sorted(out, key=lambda e: (e["date"], e["document"], e["label"])):
        k = (e["date"], e["where"], e["label"])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq
