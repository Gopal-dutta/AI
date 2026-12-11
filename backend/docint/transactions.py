"""DOCINT-1D: stock and transaction register intelligence (deterministic, offline, DIAGNOSTIC).

Over the card's own tables (native cell provenance kept) -- never a second evidence store. A register table is one
whose header names register columns (opening / receipts / issues / closing, debit / credit / balance, withdrawal /
deposit, purchase / sales ...). Each data row becomes one record: every role's cell verbatim, its exact source cell,
and its value STATE -- a number, an explicit ZERO, a BLANK cell, a NIL / dash mark or TEXT. A blank is never zero.

Rows are typed: TRANSACTION / OPENING_BALANCE / TOTAL_ROW / REPEATED_HEADER. A spreadsheet formula with no stored
result is FORMULA_NOT_EVALUATED (the formula is kept; nothing is calculated in its place).

Diagnostic reconciliation (each with its operands and source cells, never an authorised finding):
  stock row        opening + receipts - issues  vs  closing
  running balance  previous balance - withdrawal/debit + deposit/credit  vs  balance
  column total     sum of the data rows  vs  the printed total row
A check with any operand BLANK / NIL / TEXT / unevaluated is NOT_CHECKABLE (the missing operand named).
LINE_ARITHMETIC_AUTHORITY_RESTRICTED and DOCUMENT_WIDE_AUTHORITY_RESTRICTED stay unconditional: no stock quantity,
valuation, admissibility or loss is decided here.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Dict, List, Optional

from backend.docint.compare import AUTHORITY, parse_date
from backend.docint.invoice import dec
from backend.docint.retrieve import where

TRANSACTIONS_VERSION = "docint-1d-1.0"
_ROLES = [
    ("opening", r"opening|op\.?\s*bal|b/f|brought\s*forward"),
    ("closing", r"closing|cl\.?\s*bal|c/f|carried\s*forward|^balance\s*(?:qty|stock)"),
    ("receipts", r"receipts?|inward|purchases?|received|^in$|grn|additions?"),
    ("issues", r"issues?|outward|consum|sales?\b|sold|dispatch|^out$|deletions?"),
    ("withdrawal", r"withdrawal|^debit|dr\.?\s*amount|^dr$|payments?"),
    ("deposit", r"deposit|^credit|cr\.?\s*amount|^cr$"),
    ("balance", r"balance"),
    ("date", r"^date|txn\s*date|value\s*date|posting\s*date|voucher\s*date"),
    ("reference", r"voucher|ref|cheque|chq|bill\s*no|invoice\s*no|grn\s*no|doc(?:ument)?\s*no|txn\s*id"),
    ("item", r"item|description|particulars|narration|material|goods|asset|product|details"),
    ("unit", r"^unit|^uom|^u\.?o\.?m"),
    ("quantity", r"qty|quantity"),
    ("rate", r"rate|price"),
    ("amount", r"amount|value|^rs\.?$"),
    ("depreciation", r"depreciation|dep\.?\b"),
]
_ROLES_RE = [(k, re.compile(p, re.I)) for k, p in _ROLES]
_NIL = re.compile(r"^\s*(?:-+|–|—|nil|n/?a|na)\s*$", re.I)
_TOTAL = re.compile(r"(?i)^\s*(?:grand\s+)?(?:sub[\s-]*)?total\b")


def map_register(headers: List[str]) -> Dict[int, str]:
    hl = [re.sub(r"\s+", " ", str(h or "").lower()).strip() for h in headers]
    out: Dict[int, str] = {}
    for key, rx in _ROLES_RE:
        for i, h in enumerate(hl):
            if h and i not in out and key not in out.values() and rx.search(h):
                out[i] = key
                break
    return out


def register_type(mapping: Dict[int, str], title: str = "") -> Optional[str]:
    v, t = set(mapping.values()), title.lower()
    if {"opening", "closing"} <= v or ({"receipts", "issues"} <= v and ("closing" in v or "balance" in v)):
        return "STOCK_REGISTER"
    if {"withdrawal", "deposit"} <= v and "balance" in v:
        return "BANK_STATEMENT" if "bank" in t or "withdrawal" in " ".join(mapping.values()) else "TRANSACTION_LEDGER"
    if "depreciation" in v:
        return "FIXED_ASSET_REGISTER"
    if "receipts" in v and ("quantity" in v or "amount" in v) and "date" in v:
        return "PURCHASE_REGISTER"
    if "issues" in v and ("quantity" in v or "amount" in v) and "date" in v:
        return "SALES_OR_ISSUE_REGISTER"
    return None


def cell_state(cell: Optional[Dict[str, Any]], formulas: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """The value state of one source cell: NUMBER / ZERO / BLANK / NIL_MARK / TEXT / FORMULA_NOT_EVALUATED."""
    if cell is None:
        return dict(state="BLANK", value=None, raw_text="")
    raw = str(cell.get("raw_text") if cell.get("raw_text") is not None else cell.get("text") or "")
    ref = cell.get("ref") or {}
    addr = ref.get("cell") or ref.get("source_cell")
    base = dict(raw_text=raw, cell=addr, page=ref.get("page"), sheet=ref.get("sheet") or "", line=ref.get("line"),
                document=ref.get("document"))
    f = formulas.get(addr) if addr else None
    if f is not None:
        base["formula"] = f.get("formula")
        if not f.get("cached_value_available"):
            return dict(base, state="FORMULA_NOT_EVALUATED", value=None,
                        note="formula kept; its result is not stored in the file and is not calculated here")
        base["cached_value"] = f.get("cached_value")
    if not raw.strip():
        return dict(base, state="BLANK", value=None)
    if _NIL.match(raw):
        return dict(base, state="NIL_MARK", value=None)
    n = dec(raw)
    if n is None:
        return dict(base, state="TEXT", value=None)
    return dict(base, state="ZERO" if n == 0 else "NUMBER", value=str(n))


def _num(s: Dict[str, Any]) -> Optional[Decimal]:
    return Decimal(s["value"]) if s.get("state") in ("NUMBER", "ZERO") else None


def _check(kind, operands: Dict[str, Dict[str, Any]], expr, target_key) -> Dict[str, Any]:
    missing = [k for k, s in operands.items() if _num(s) is None]
    srcs = {k: dict(state=s["state"], printed=s.get("raw_text"), cell=s.get("cell"), page=s.get("page"),
                    line=s.get("line"), **({"assumption": s["note"]} if s.get("note") else {}))
            for k, s in operands.items()}
    if missing:
        return dict(check=kind, status="NOT_CHECKABLE", operands=srcs,
                    reason="operand(s) %s not a stated number (blank / nil / text / formula not evaluated): "
                           "never taken as zero" % ", ".join(missing))
    vals = {k: _num(s) for k, s in operands.items()}
    expected = expr(vals)
    stated = vals[target_key]
    return dict(check=kind, status="DIAGNOSTIC_AGREES" if expected == stated else "DIAGNOSTIC_DIFFERS",
                expected=str(expected), stated=str(stated), difference=str(stated - expected), operands=srcs,
                authority="DIAGNOSTIC_ONLY")


def registers(card: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every register table of one card, typed, with row records and diagnostic reconciliation."""
    fe = card.get("full_extraction") or {}
    name = (card.get("identification") or {}).get("name")
    formulas = {f.get("cell"): f for u in (card.get("source_inventory") or {}).get("units") or []
                for f in u.get("formula_cells") or []}
    title = " ".join(str(p.get("text") or "")[:200] for p in (fe.get("pages") or [])[:1])
    out = []
    for t in fe.get("tables") or []:
        rows = t.get("rows") or []
        head_i, mapping = None, {}
        for h in range(min(6, len(rows))):
            m = map_register([c.get("raw_text") or c.get("text") for c in rows[h]])
            if register_type(m, title):
                head_i, mapping = h, m
                break
        if head_i is None:
            continue
        rtype = register_type(mapping, title)
        head_texts = [str(c.get("raw_text") or "") for c in rows[head_i]]
        letters = {c.get("col"): re.match(r"[A-Z]+", (c.get("ref") or {}).get("cell") or "").group(0)
                   for c in rows[head_i] if re.match(r"[A-Z]+\d+$", (c.get("ref") or {}).get("cell") or "")}
        records, prev_bal = [], None
        for r in rows[head_i + 1:]:
            by_col = {c.get("col"): c for c in r}
            rown = next(((c.get("ref") or {}).get("row") for c in r if (c.get("ref") or {}).get("row")), None)
            cells = {}
            for col, role in mapping.items():
                cell = by_col.get(col)
                if cell is None and rown and col in letters:
                    # a cell the table holds no entry for: its native address may still carry a formula
                    cell = dict(raw_text="", ref=dict(cell="%s%s" % (letters[col], rown), sheet=t.get("sheet") or "",
                                                      page=t.get("page"), document=name))
                cells[role] = cell_state(cell, formulas)
            texts = [str(c.get("raw_text") or "") for c in r]
            if not any(x.strip() for x in texts):
                continue
            first = next((x for x in texts if x.strip()), "")
            if [x.strip().lower() for x in texts] == [x.strip().lower() for x in head_texts]:
                kind = "REPEATED_HEADER"
            elif _TOTAL.match(first):
                kind = "TOTAL_ROW"
            elif re.search(r"(?i)opening\s+balance|b/f|brought\s+forward", " ".join(texts)):
                kind = "OPENING_BALANCE"
            else:
                kind = "TRANSACTION"
            rec = dict(kind=kind, row=r[0].get("row", 0) + 1 if r else None, cells=cells,
                       where=where(dict((r[0].get("ref") or {}), document=name)) if r else name)
            if "date" in cells and cells["date"].get("raw_text"):
                rec["date"], rec["date_basis"] = parse_date(cells["date"]["raw_text"])
            checks = []
            if kind == "TRANSACTION" and rtype == "STOCK_REGISTER" and {"opening", "receipts", "issues", "closing"} <= set(cells):
                checks.append(_check("STOCK_ROW_BALANCE", {k: cells[k] for k in ("opening", "receipts", "issues", "closing")},
                                     lambda v: v["opening"] + v["receipts"] - v["issues"], "closing"))
            if rtype in ("BANK_STATEMENT", "TRANSACTION_LEDGER") and "balance" in cells and kind in ("TRANSACTION", "OPENING_BALANCE"):
                if kind == "TRANSACTION" and prev_bal is not None:
                    ops = dict(previous_balance=prev_bal, withdrawal=cells.get("withdrawal") or dict(state="BLANK"),
                               deposit=cells.get("deposit") or dict(state="BLANK"), balance=cells["balance"])
                    # a blank debit / credit column on a transaction row is one side of a two-column ledger: the row
                    # states the OTHER side; only that missing side is read as 'no movement on this side'
                    sides = [k for k in ("withdrawal", "deposit") if _num(ops[k]) is not None]
                    if len(sides) == 1:
                        other = "deposit" if sides[0] == "withdrawal" else "withdrawal"
                        ops[other] = dict(ops[other], state="ZERO", value="0",
                                          note="the other side of a two-column ledger row (no movement stated)")
                    checks.append(_check("RUNNING_BALANCE", ops,
                                         lambda v: v["previous_balance"] - v["withdrawal"] + v["deposit"], "balance"))
                prev_bal = cells["balance"]
            rec["checks"] = checks
            records.append(rec)
        totals = []
        data = [x for x in records if x["kind"] == "TRANSACTION"]
        for x in [x for x in records if x["kind"] == "TOTAL_ROW"]:
            for role, s in x["cells"].items():
                if role in ("date", "item", "reference", "unit", "rate"):
                    continue
                parts = [d["cells"].get(role) or dict(state="BLANK") for d in data]
                missing = [i for i, p in enumerate(parts) if _num(p) is None]
                if s["state"] == "FORMULA_NOT_EVALUATED":
                    totals.append(dict(check="COLUMN_TOTAL", column=role, status="NOT_CHECKABLE", total_cell=s.get("cell"),
                                       formula=s.get("formula"), reason="the printed total is a formula with no stored "
                                       "result: nothing calculated in its place"))
                elif _num(s) is None:
                    continue
                elif missing:
                    totals.append(dict(check="COLUMN_TOTAL", column=role, status="NOT_CHECKABLE", total_cell=s.get("cell"),
                                       stated=s["value"], reason="%d data row(s) have no stated number in this column "
                                       "(blank is never zero): %s" % (len(missing), ", ".join(
                                           str(data[i]["row"]) for i in missing))))
                else:
                    tot = sum((_num(p) for p in parts), Decimal(0))
                    totals.append(dict(check="COLUMN_TOTAL", column=role, total_cell=s.get("cell"),
                                       status="DIAGNOSTIC_AGREES" if tot == _num(s) else "DIAGNOSTIC_DIFFERS",
                                       expected=str(tot), stated=s["value"], difference=str(_num(s) - tot),
                                       operand_cells=[p.get("cell") for p in parts], authority="DIAGNOSTIC_ONLY"))
        dates = sorted(x["date"] for x in records if x.get("date"))
        out.append(dict(document=name, table_id=t.get("table_id"), sheet=t.get("sheet") or "", page=t.get("page"),
                        register_type=rtype, header_row=head_i + 1, columns={head_texts[k] if k < len(head_texts) else str(k): v
                                                                             for k, v in sorted(mapping.items())},
                        column_basis="candidate: header wording only", period=dict(first=dates[0], last=dates[-1]) if dates else None,
                        rows=records, column_totals=totals,
                        counts=dict(transactions=len(data), totals=len([x for x in records if x["kind"] == "TOTAL_ROW"]),
                                    repeated_headers=len([x for x in records if x["kind"] == "REPEATED_HEADER"]),
                                    checks_differ=sum(1 for x in records for c in x["checks"] if c["status"] == "DIAGNOSTIC_DIFFERS")
                                    + sum(1 for c in totals if c["status"] == "DIAGNOSTIC_DIFFERS"),
                                    not_checkable=sum(1 for x in records for c in x["checks"] if c["status"] == "NOT_CHECKABLE")
                                    + sum(1 for c in totals if c["status"] == "NOT_CHECKABLE")),
                        authority=AUTHORITY, version=TRANSACTIONS_VERSION))
    return out


# ── DOCINT-1D movement linkage across supporting documents (final functional closure) ─────────────────────────────
# A document's OWN reference ('PO No: PO-4410') and the references it PRINTS ('PO Ref: PO-4410', 'Against Invoice
# INV-9001') are read from its text; an edge exists only where one document prints another's own reference. Items are
# compared along an edge by the existing item correspondence (identical code, else a unique description match);
# quantities in different units are never compared. Nothing is assumed linked, netted, valued or assessed.
LINK_VERSION = "docint-1d-link-1.1"      # 1.1: register support only by printed reference, same item, no unit conflict
_KINDS = [("PURCHASE_ORDER", r"purchase\s+order|\bP\.?O\.?\s*(?:no|number)\b"),
          ("DELIVERY_CHALLAN", r"delivery\s+challan|\bchallan\s*(?:no|number)\b"),
          ("GATE_PASS", r"gate\s*pass"),
          ("GRN", r"goods\s+receip?t|\bG\.?R\.?N\b|material\s+receipt"),
          ("MATERIAL_ISSUE", r"material\s+issue|issue\s+(?:voucher|slip|note)|\bM\.?I\.?V\b"),
          ("SALES", r"sales\s+(?:invoice|order|bill)|\bsales\b"),
          ("INVOICE", r"tax\s+invoice|\binvoice\s*(?:no|number)\b|^\s*invoice\b"),
          ("PAYMENT", r"payment\s+(?:advice|voucher)|\bUTR\b|\bNEFT\b|\bRTGS\b")]
_KINDS_RE = [(k, re.compile(p, re.I | re.M)) for k, p in _KINDS]
_OWN = re.compile(r"(?i)\b(?:purchase\s+order|p\.?o\.?|invoice|bill|grn|goods\s+receipt(?:\s+note)?|challan|d\.?c\.?|gate\s*pass|"
                  r"miv|issue\s+(?:voucher|slip|note)|voucher|order|receipt)\s*(?:no\.?|number|#)\s*[:.-]?\s*([A-Z0-9][A-Z0-9/-]{2,30})")
_REFD = re.compile(r"(?i)\b(?:ref(?:erence)?|against|vide|under|po|p\.o\.|invoice|inv|grn|challan|dc|d\.c\.|gate\s*pass|gp|miv)"
                   r"\.?\s*(?:no\.?|number|ref\.?|#)?\s*[:.-]?\s*([A-Z]{1,6}[-/][A-Z0-9/-]{1,24}\d)")
# one consignment passes through these documents: their quantities should correspond. An issue / sale / payment is a
# DIFFERENT movement -- its quantity is never a discrepancy against a receipt.
_CONSIGNMENT = {"PURCHASE_ORDER", "INVOICE", "DELIVERY_CHALLAN", "GATE_PASS", "GRN"}
_ORDER = ["PURCHASE_ORDER", "INVOICE", "DELIVERY_CHALLAN", "GATE_PASS", "GRN", "MATERIAL_ISSUE", "SALES", "PAYMENT"]


def _key(x: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(x).upper())


def movement_document(card: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The document's transaction kind, own reference, date and the references it prints (each located)."""
    from backend.docint import compare as cmp, retrieve
    name = (card.get("identification") or {}).get("name")
    lines = [p for p in retrieve.passages(card) if p["kind"] == "TEXT_LINE"]
    head = "\n".join(p["text"] for p in lines[:8])
    title = "\n".join(p["text"] for p in lines[:2])          # the document's own title decides first
    kind = next((k for k, rx in _KINDS_RE if rx.search(title)), None) or next((k for k, rx in _KINDS_RE if rx.search(head)), None)
    if not kind:
        return None
    own, refs, date = None, [], None
    for p in lines:
        if own is None:
            m = _OWN.search(p["text"])
            if m and re.search(r"\d", m.group(1)):
                own = dict(value=m.group(1).rstrip(".,"), where=where(p))
        for m in _REFD.finditer(p["text"]):
            v = m.group(1).rstrip(".,")
            if not own or _key(v) != _key(own["value"]):
                refs.append(dict(value=v, where=where(p), text=p["text"][:200]))
        if date is None:
            dm = re.search(r"(?i)\bdate[d]?\s*[:.-]?\s*(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})", p["text"])
            if dm:
                date = dict(value=dm.group(1), iso=parse_date(dm.group(1))[0], where=where(p))
    if own is None:
        return None
    return dict(document=name, kind=kind, own_reference=own, references=refs, date=date,
                items=[r for r in cmp.item_rows(card) if r["kind"] in ("ITEM", "ITEM_UNALIGNED")])


def _item_tokens(text: str) -> set:
    from backend.docint import retrieve
    return {t for t in retrieve.tokens(text) if len(t) > 1 and not t.isdigit()}


def link(cards: List[Dict[str, Any]]) -> Dict[str, Any]:
    from backend.docint import compare as cmp
    docs = [d for d in (movement_document(c) for c in cards) if d]
    by_ref: Dict[str, List[Dict[str, Any]]] = {}
    for d in docs:
        by_ref.setdefault(_key(d["own_reference"]["value"]), []).append(d)
    edges, missing, duplicates = [], [], []
    for k, ds in by_ref.items():
        if len(ds) > 1:
            duplicates.append(dict(status="DUPLICATE_REFERENCE", reference=ds[0]["own_reference"]["value"],
                                   documents=[dict(document=d["document"], kind=d["kind"], where=d["own_reference"]["where"])
                                              for d in ds],
                                   note="more than one document carries this own reference: a copy or a duplicate "
                                        "movement -- both kept, neither counted for the other"))
    linked = set()
    for d in docs:
        seen = set()
        for r in d["references"]:
            k = _key(r["value"])
            if k in seen:
                continue
            seen.add(k)
            targets = [t for t in by_ref.get(k, []) if t["document"] != d["document"]]
            if not targets:
                missing.append(dict(status="REFERENCED_DOCUMENT_NOT_IN_CASE", reference=r["value"], cited_by=d["document"],
                                    where=r["where"], note="printed as a reference; no document of the case carries it "
                                                           "as its own reference"))
                continue
            for t in targets:
                comp = cmp.match_items(d["items"], t["items"]) if d["items"] and t["items"] else None
                diffs = []
                same = d["kind"] in _CONSIGNMENT and t["kind"] in _CONSIGNMENT
                for m in ((comp or {}).get("matched", []) if same else []):
                    for f in m["fields"]:
                        if f["field"] == "quantity" and f["status"] in ("DISCREPANCY", "UNIT_INCOMPATIBLE", "MISSING",
                                                                           "UNIT_BASIS_UNKNOWN"):
                            diffs.append(dict(item=(m["item_a"] or {}).get("value"), status=f["status"],
                                              values=[dict(document=d["document"] if i == 0 else t["document"],
                                                           value=v.get("value"), where=v.get("where"),
                                                           unit=(m.get("unit_basis") or {}).get("a" if i == 0 else "b") or None)
                                                      for i, v in enumerate(f["values"])],
                                              difference=f.get("difference"), note=f.get("note")))
                edges.append(dict(from_document=d["document"], from_kind=d["kind"], to_document=t["document"],
                                  to_kind=t["kind"], reference=r["value"], basis="the first document prints the second's "
                                  "own reference", where=r["where"], target_where=t["own_reference"]["where"],
                                  items=dict(matched=len((comp or {}).get("matched", [])),
                                             ambiguous=(comp or {}).get("ambiguous", []),
                                             only_in_from=[(x or {}).get("value") for x in (comp or {}).get("unmatched_a", [])],
                                             only_in_to=[(x or {}).get("value") for x in (comp or {}).get("unmatched_b", [])])
                                  if comp else None, quantity_differences=diffs,
                                  quantities_compared=bool(same and comp),
                                  **({} if same else dict(note="different movements (%s / %s): quantities are not "
                                                               "compared" % (d["kind"], t["kind"]),
                                                          # link 1.1: each side's quantities AS PRINTED, never compared
                                                          quantities_as_printed=[dict(
                                                              document=x["document"],
                                                              item=(it["fields"].get("description") or {}).get("value"),
                                                              quantity=(it["fields"].get("quantity") or {}).get("value"),
                                                              unit=(it["fields"].get("uom") or {}).get("value"),
                                                              where=(it["fields"].get("quantity") or {}).get("where"))
                                                              for x in (d, t) for it in (x["items"] or [])[:6]
                                                              if (it["fields"].get("quantity") or {}).get("value")]))))
                linked |= {d["document"], t["document"]}
    # register rows against the documents their reference column names
    reg_links = []
    for c in cards:
        for reg in registers(c):
            for x in reg["rows"]:
                ref = ((x["cells"].get("reference") or {}).get("raw_text") or "").strip()
                if x["kind"] != "TRANSACTION" or not ref or not re.search(r"\d", ref):     # 'OB' / '-' name no document
                    continue
                item = ((x["cells"].get("item") or {}).get("raw_text") or "").strip()
                qty_role = next((k for k in ("receipts", "issues", "quantity") if _num(x["cells"].get(k) or {}) not in (None, Decimal(0))), None)
                qty = (x["cells"].get(qty_role) or {}).get("raw_text") if qty_role else None
                ts = by_ref.get(_key(ref), [])
                if not ts:
                    reg_links.append(dict(status="MISSING_SUPPORTING_DOCUMENT", register=reg["document"], row=x["row"],
                                          where=x["where"], reference=ref, item=item, movement=qty_role, quantity=qty))
                    continue
                for t in ts:
                    linked.add(t["document"])
                    it = _item_tokens(item)
                    cands = sorted(((len(it & _item_tokens((r["fields"].get("description") or {}).get("value", ""))) /
                                     max(1, len(it | _item_tokens((r["fields"].get("description") or {}).get("value", "")))), i)
                                    for i, r in enumerate(t["items"])), reverse=True)
                    if not cands or cands[0][0] < 0.5:
                        reg_links.append(dict(status="ITEM_NOT_IDENTIFIED", register=reg["document"], row=x["row"],
                                              where=x["where"], reference=ref, document=t["document"], item=item))
                        continue
                    if len(cands) > 1 and cands[0][0] - cands[1][0] < 0.1:
                        reg_links.append(dict(status="AMBIGUOUS_ITEM", register=reg["document"], row=x["row"], where=x["where"],
                                              reference=ref, document=t["document"], item=item, candidates=[
                                                  (t["items"][i]["fields"].get("description") or {}).get("value") for _, i in cands[:3]]))
                        continue
                    r = t["items"][cands[0][1]]
                    dq = (r["fields"].get("quantity") or {}).get("value")
                    vc = value_compare_q(qty, dq, (x["cells"].get("unit") or {}).get("raw_text"),
                                         (r["fields"].get("uom") or {}).get("value"))
                    reg_links.append(dict(status=vc["status"], register=reg["document"], row=x["row"], where=x["where"],
                                          reference=ref, document=t["document"], item=item,
                                          register_quantity=qty, document_quantity=dq,
                                          document_where=(r["fields"].get("quantity") or {}).get("where"),
                                          difference=vc.get("difference"), note=vc.get("note")))
            # the same reference on two register rows: a duplicate movement candidate
            seen_rows: Dict[str, list] = {}
            for x in reg["rows"]:
                ref = ((x["cells"].get("reference") or {}).get("raw_text") or "").strip()
                if x["kind"] == "TRANSACTION" and ref:
                    seen_rows.setdefault(_key(ref), []).append(x)
            for k, xs in seen_rows.items():
                if len(xs) > 1:
                    duplicates.append(dict(status="DUPLICATE_MOVEMENT_CANDIDATE", register=reg["document"],
                                           reference=(xs[0]["cells"].get("reference") or {}).get("raw_text"),
                                           rows=[dict(row=x["row"], where=x["where"]) for x in xs],
                                           note="one reference posted on more than one row: possibly a duplicate posting"))
    unmatched = [dict(status="UNMATCHED_TRANSACTION", document=d["document"], kind=d["kind"],
                      reference=d["own_reference"]["value"], where=d["own_reference"]["where"])
                 for d in docs if d["document"] not in linked]
    return dict(version=LINK_VERSION, documents=[dict(document=d["document"], kind=d["kind"],
                                                      own_reference=d["own_reference"], date=d["date"],
                                                      references=d["references"], items=len(d["items"])) for d in docs],
                edges=edges, register_links=reg_links, referenced_but_absent=missing, duplicates=duplicates,
                unmatched=unmatched, reconciliation=_documented_movements(cards, docs), authority=AUTHORITY,
                note="diagnostic linkage only: an edge needs a printed reference; quantities in different units are "
                     "never compared; no valuation, loss or authority")


def value_compare_q(a, b, ua=None, ub=None) -> Dict[str, Any]:
    from backend.docint.compare import unit_basis
    da, db = dec(a or ""), dec(b or "")
    if da is None or db is None:
        return dict(status="NOT_COMPARABLE", note="a quantity is not a stated number (blank is never zero)")
    basis = unit_basis(ua, ub)
    if basis == "UNITS_DIFFER":
        return dict(status="UNIT_INCOMPATIBLE", unit_basis=basis,
                    note="units differ (%s / %s); no conversion is documented" % (ua, ub))
    out = dict(status="QUANTITY_AGREES" if da == db else "QUANTITY_DIFFERS", difference=str(da - db), unit_basis=basis)
    if basis == "UNIT_NOT_STATED":
        out["note"] = ("compared on the printed reference alone: %s prints no unit" % " and ".join(
            w for w, u in (("the register row", ua), ("the document row", ub)) if not str(u or "").strip()))
    return out


def _best_item(item: str, rows) -> Dict[str, Any]:
    """The one item row of a supporting document that is the register's item (description tokens, as the register
    links read them): FOUND / NOT_IDENTIFIED / AMBIGUOUS."""
    it = _item_tokens(item)
    cands = sorted(((len(it & _item_tokens((r["fields"].get("description") or {}).get("value", ""))) /
                     max(1, len(it | _item_tokens((r["fields"].get("description") or {}).get("value", "")))), i)
                    for i, r in enumerate(rows)), reverse=True)
    if not it or not cands or cands[0][0] < 0.5:
        return dict(status="ITEM_NOT_IDENTIFIED")
    if len(cands) > 1 and cands[0][0] - cands[1][0] < 0.1:
        return dict(status="AMBIGUOUS_ITEM", candidates=[(rows[i]["fields"].get("description") or {}).get("value")
                                                         for _, i in cands[:3]])
    return dict(status="FOUND", row=rows[cands[0][1]])


_MOVES = {"GRN": "receipts", "MATERIAL_ISSUE": "issues"}


def _documented_movements(cards, docs) -> List[Dict[str, Any]]:
    """Per register item: register opening + receipts - issues vs closing, beside the receipts the GRNs and the issues
    the issue vouchers document (diagnostic).

    link 1.1 (IA-03): a supporting document counts for a register item ONLY where a register row of that item prints the
    document's own reference, the document's row is the same item, and the two do not state different units (a unit
    printed on one side only is disclosed, never assumed). A GRN / issue voucher the register never names is listed as
    UNREFERENCED, never added. A receipts / issues column the register leaves blank is MISSING -- never zero -- and no
    agreement or difference is derived from it; a closing balance resting on a missing movement is NOT_CHECKABLE."""
    from backend.docint.compare import unit_basis
    by_ref: Dict[str, List[Dict[str, Any]]] = {}
    for d in docs:
        by_ref.setdefault(_key(d["own_reference"]["value"]), []).append(d)
    out = []
    for c in cards:
        for reg in registers(c):
            if reg["register_type"] != "STOCK_REGISTER":
                continue
            per: Dict[str, Dict[str, Any]] = {}
            for x in reg["rows"]:
                item = ((x["cells"].get("item") or {}).get("raw_text") or "").strip()
                if not item or x["kind"] not in ("TRANSACTION", "OPENING_BALANCE"):
                    continue
                s = per.setdefault(item, dict(item=item, rows=[], refs=[], units=[], dates=[],
                                              moves={"receipts": None, "issues": None},
                                              blank={"receipts": [], "issues": []}))
                s["rows"].append(x["row"])
                for k in ("receipts", "issues"):
                    if k not in x["cells"]:
                        continue
                    v = _num(x["cells"][k])
                    if v is None:
                        s["blank"][k].append(x["row"])
                    else:
                        s["moves"][k] = (s["moves"][k] or Decimal(0)) + v
                if s.get("opening") is None and _num(x["cells"].get("opening") or {}) is not None:
                    s["opening"] = _num(x["cells"]["opening"])
                if _num(x["cells"].get("closing") or {}) is not None:
                    s["closing"] = _num(x["cells"]["closing"])
                unit = ((x["cells"].get("unit") or {}).get("raw_text") or "").strip()
                if unit and unit not in s["units"]:
                    s["units"].append(unit)
                if x.get("date"):
                    s["dates"].append(x["date"])
                ref = ((x["cells"].get("reference") or {}).get("raw_text") or "").strip()
                if x["kind"] == "TRANSACTION" and ref and re.search(r"\d", ref):      # 'OB' / '-' name no document
                    s["refs"].append(dict(reference=ref, row=x["row"], where=x["where"], unit=unit, date=x.get("date")))
            for s in per.values():
                documented = {"receipts": None, "issues": None}
                supporting, excluded, absent, used = [], [], [], set()
                for rf in s["refs"]:
                    ts = [t for t in by_ref.get(_key(rf["reference"]), []) if t["kind"] in _MOVES]
                    if not by_ref.get(_key(rf["reference"])):
                        absent.append(dict(reference=rf["reference"], row=rf["row"], where=rf["where"],
                                           note="the register row names this reference; no document of the case "
                                                "carries it as its own reference"))
                    for t in ts:
                        used.add(t["document"])
                        hit = _best_item(s["item"], t["items"])
                        base = dict(document=t["document"], kind=t["kind"], reference=rf["reference"],
                                    register_row=rf["row"], register_where=rf["where"],
                                    document_date=(t.get("date") or {}).get("value"))
                        if hit["status"] != "FOUND":
                            excluded.append(dict(base, reason=hit["status"], candidates=hit.get("candidates")))
                            continue
                        r = hit["row"]
                        q = dec((r["fields"].get("quantity") or {}).get("value") or "")
                        du = (r["fields"].get("uom") or {}).get("value") or ""
                        ru = rf["unit"] or (s["units"][0] if len(s["units"]) == 1 else "")
                        ub = unit_basis(ru, du)
                        base.update(quantity=str(q) if q is not None else None, unit=du, register_unit=ru,
                                    unit_basis=ub, where=(r["fields"].get("quantity") or {}).get("where"))
                        if q is None:
                            excluded.append(dict(base, reason="QUANTITY_NOT_STATED"))
                        elif ub == "UNITS_DIFFER":
                            excluded.append(dict(base, reason="UNIT_INCOMPATIBLE",
                                                 note="units differ (%s / %s); no conversion is documented" % (ru, du)))
                        else:
                            k = _MOVES[t["kind"]]
                            documented[k] = (documented[k] or Decimal(0)) + q
                            supporting.append(base)
                # supporting-kind documents that name the same item but that no register row of it references
                for d in docs:
                    if d["kind"] not in _MOVES or d["document"] in used:
                        continue
                    hit = _best_item(s["item"], d["items"])
                    if hit["status"] != "FOUND":
                        continue
                    r = hit["row"]
                    du = (r["fields"].get("uom") or {}).get("value") or ""
                    ru = s["units"][0] if len(s["units"]) == 1 else ""
                    first, last = (min(s["dates"]), max(s["dates"])) if s["dates"] else (None, None)
                    iso = (d.get("date") or {}).get("iso")
                    excluded.append(dict(document=d["document"], kind=d["kind"], reference=d["own_reference"]["value"],
                                         quantity=(r["fields"].get("quantity") or {}).get("value"), unit=du,
                                         document_date=(d.get("date") or {}).get("value"),
                                         where=(r["fields"].get("quantity") or {}).get("where"), reason="UNREFERENCED",
                                         note="no register row of this item prints the document's reference%s%s" % (
                                             "; units differ (%s / %s)" % (ru, du) if unit_basis(ru, du) == "UNITS_DIFFER" else "",
                                             "; dated outside the register's period (%s to %s)" % (first, last)
                                             if iso and first and not (first <= iso <= last) else "")))
                row = dict(register=reg["document"], item=s["item"], rows=s["rows"], unit=", ".join(s["units"]) or None,
                           opening=str(s["opening"]) if s.get("opening") is not None else None,
                           receipts=str(s["moves"]["receipts"]) if s["moves"]["receipts"] is not None else None,
                           issues=str(s["moves"]["issues"]) if s["moves"]["issues"] is not None else None,
                           closing=str(s["closing"]) if s.get("closing") is not None else None,
                           blank_rows={k: v for k, v in s["blank"].items() if v},
                           documented_receipts=str(documented["receipts"]) if documented["receipts"] is not None else None,
                           documented_issues=str(documented["issues"]) if documented["issues"] is not None else None,
                           supporting=supporting, excluded=excluded, references_not_in_case=absent,
                           authority="DIAGNOSTIC_ONLY")
                incomplete = [k for k in ("receipts", "issues") if s["blank"][k]]
                if s.get("opening") is not None and s.get("closing") is not None and not incomplete \
                        and s["moves"]["receipts"] is not None and s["moves"]["issues"] is not None:
                    exp = s["opening"] + s["moves"]["receipts"] - s["moves"]["issues"]
                    row.update(expected_closing=str(exp), closing_status="AGREES" if exp == s["closing"] else "DIFFERS")
                else:
                    row.update(expected_closing=None, closing_status="NOT_CHECKABLE",
                               closing_reason="%s not stated in the register (blank is never zero)" % (
                                   " and ".join(incomplete or [k for k in ("opening", "closing") if s.get(k) is None]
                                                or [k for k in ("receipts", "issues") if s["moves"][k] is None])))
                for k in ("receipts", "issues"):
                    reg_v, doc_v = s["moves"][k], documented[k]
                    if s["blank"][k] or reg_v is None:
                        st = "NOT_CHECKABLE"       # the register's own figure is missing: nothing is compared to it
                    elif doc_v is None:
                        st = "NO_MOVEMENT_STATED" if reg_v == 0 else "NOT_DOCUMENTED"
                    else:
                        st = "AGREES" if doc_v == reg_v else "DIFFERS"
                    row[k + "_status"] = st
                    if st == "AGREES" and any(x["unit_basis"] == "UNIT_NOT_STATED" for x in supporting
                                              if _MOVES[x["kind"]] == k):
                        row[k + "_unit_note"] = ("the register prints no unit for this item; the supporting document "
                                                 "states %s" % ", ".join(sorted({x["unit"] for x in supporting
                                                                                 if _MOVES[x["kind"]] == k and x["unit"]})))
                out.append(row)
    return out
