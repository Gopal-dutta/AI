"""Evidence retrieval over the ORIGINAL extracted content (DOCINT-P3 / universal analyser, checkpoints C + E).

A derived, request-scoped view over each card's `full_extraction` -- never a second evidence store and never
retained between calls (no module-level index: the accepted operation-scoped ownership model). Every passage
carries its exact source reference (document, version, content hash, page / sheet, raw line, table / row /
column / cell); a passage's text is the source text as extracted (OCR text stays OCR text: `route` says so).

  passages(card)        every text line (`invoice.text_lines`: raw page line numbering, markup flattened), every
                        table row and every filled table cell
  search(cards, query)  lexical BM25 over those passages (stdlib); a hit that IS a canonical fact's source cell /
                        line carries that fact's id and verification state -- retrieval never confirms anything
  coverage(card)        what was read, what was not, and why: pages / sheets, text regions, tables, filled cells,
                        OCR route, unreadable / unsupported / unassigned / unresolved regions
"""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional

from backend.docint.invoice import text_lines

RETRIEVE_VERSION = "docint-retrieve-1.1"     # 1.1: unresolved examples carry their locator and source text
_WORD = re.compile(r"[^\W_]+(?:[./-][^\W_]+)*", re.UNICODE)
_STOP = frozenset("""a an the of and or to in on at for by with from is are was were be been this that these those
what which who whom where when how why all any each every there their it its as into about please tell me show
find give list document documents does do did has have had mentioned mention mentions contained containing
information""".split())


def norm_token(t: str) -> str:
    t = unicodedata.normalize("NFKC", t).lower()
    if re.fullmatch(r"[\d,]+(?:\.\d+)?", t):
        t = t.replace(",", "")
    return t


def tokens(text: Any) -> List[str]:
    out = []
    for m in _WORD.finditer(unicodedata.normalize("NFKC", str(text or ""))):
        w = norm_token(m.group(0))
        out.append(w)
        if re.search(r"[./-]", w):          # '12/03/2026', 'SN-4471': the whole token and its parts both index
            out += [p for p in re.split(r"[./-]", w) if p]
    return out


def query_terms(text: str) -> List[str]:
    return [t for t in tokens(text) if t not in _STOP and len(t) > 1 or t.isdigit()]


def _ident(card: Dict[str, Any]) -> Dict[str, Any]:
    i = card.get("identification") or {}
    return dict(document=i.get("name", ""), document_version_id=card.get("document_version_id"),
                source_hash=i.get("sha256", ""))


def _route(card: Dict[str, Any]) -> Dict[Any, str]:
    return {(u.get("page"), u.get("sheet") or ""): u.get("route") or u.get("method") or ""
            for u in (card.get("source_inventory") or {}).get("units") or []}


def passages(card: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every retrievable original passage of one card, each with its exact locator."""
    fe = card.get("full_extraction") or {}
    base, routes, out = _ident(card), _route(card), []
    for ln in text_lines(dict(pages=fe.get("pages") or [])):
        out.append(dict(base, kind="TEXT_LINE", text=ln["text"], page=ln.get("page"), sheet=ln.get("sheet") or "",
                        line=ln.get("line"), part=ln.get("part", 0),
                        route=routes.get((ln.get("page"), ln.get("sheet") or ""), "")))
    for t in fe.get("tables") or []:
        for r, row in enumerate(t.get("rows") or []):
            filled = [c for c in row if str(c.get("raw_text") or c.get("text") or "").strip()]
            if not filled:
                continue
            ref0 = filled[0].get("ref") or {}
            out.append(dict(base, kind="TABLE_ROW", text=" | ".join(str(c.get("raw_text") or c.get("text")) for c in filled),
                            page=t.get("page"), sheet=t.get("sheet") or "", table_id=t.get("table_id"), row=r + 1,
                            line=ref0.get("line"), cells=[(c.get("ref") or {}).get("cell") for c in filled],
                            route=routes.get((t.get("page"), t.get("sheet") or ""), "")))
            for c in filled:
                ref = c.get("ref") or {}
                out.append(dict(base, kind="TABLE_CELL", text=str(c.get("raw_text") or c.get("text")),
                                page=t.get("page"), sheet=t.get("sheet") or "", table_id=t.get("table_id"), row=r + 1,
                                column=(c.get("col") or 0) + 1, cell=ref.get("cell") or ref.get("source_cell"),
                                line=ref.get("line"), header=c.get("candidate_header") or "",
                                route=routes.get((t.get("page"), t.get("sheet") or ""), "")))
    return out


def where(p: Dict[str, Any]) -> str:
    """A human source reference: 'Invoice.pdf p.2 line 14' / 'Stock.xlsx sheet Sheet1 cell B7'."""
    s = str(p.get("document") or p.get("source_document") or "")
    if p.get("sheet"):
        s += " sheet %s" % p["sheet"]
    elif p.get("page") is not None:
        s += " p.%s" % p["page"]
    if p.get("cell"):
        s += " cell %s" % p["cell"]
    elif p.get("table_id") and p.get("row"):
        s += " table %s row %s" % (p["table_id"], p["row"])
    if p.get("line") is not None and not p.get("cell"):
        s += " line %s" % p["line"]
    return s


def _fact_index(evidence_facts: Optional[Iterable[Dict[str, Any]]]) -> Dict[tuple, List[Dict[str, Any]]]:
    idx: Dict[tuple, List[Dict[str, Any]]] = {}
    for f in evidence_facts or []:
        loc = f.get("locator") or {}
        doc = f.get("source_document")
        if loc.get("cell"):
            idx.setdefault((doc, "cell", loc.get("sheet") or "", loc["cell"]), []).append(f)
        if loc.get("page") is not None and f.get("source_excerpt"):
            idx.setdefault((doc, "page", loc.get("page")), []).append(f)
    return idx


def _facts_for(p: Dict[str, Any], idx) -> List[Dict[str, Any]]:
    if p.get("cell"):
        hit = idx.get((p["document"], "cell", p.get("sheet") or "", p["cell"]))
        if hit:
            return hit
    if p["kind"] == "TEXT_LINE":
        return [f for f in idx.get((p["document"], "page", p.get("page")), [])
                if str(f.get("source_excerpt") or "").strip() and str(f["source_excerpt"]).strip() in p["text"]]
    return []


class Index:
    """BM25 over passages, built per request (never module-level)."""

    def __init__(self, items: List[Dict[str, Any]]):
        self.items = items
        self.toks = [tokens(p["text"]) for p in items]
        self.df: Dict[str, int] = {}
        for ts in self.toks:
            for t in set(ts):
                self.df[t] = self.df.get(t, 0) + 1
        self.avg = (sum(map(len, self.toks)) / len(self.toks)) if self.toks else 1.0

    def score(self, terms: List[str], i: int) -> float:
        ts, n = self.toks[i], len(self.items)
        if not ts:
            return 0.0
        s = 0.0
        for t in set(terms):
            tf = ts.count(t)
            if tf:
                idf = math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                s += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(ts) / self.avg))
        return s

    def search(self, terms: List[str], k: int = 10, kinds=None, phrase: str = "") -> List[tuple]:
        if not terms and not phrase:
            return []
        ph = norm_phrase(phrase)
        out = []
        for i, p in enumerate(self.items):
            if kinds and p["kind"] not in kinds:
                continue
            s = self.score(terms, i)
            if ph and ph in norm_phrase(p["text"]):
                s += 10.0
            if s > 0:
                out.append((s, i))
        out.sort(key=lambda x: (-x[0], x[1]))
        return [(s, self.items[i]) for s, i in out[:k]]


def norm_phrase(text: Any) -> str:
    return " ".join(tokens(text)) if text else ""


def search(cards: List[Dict[str, Any]], query: str, documents: Optional[List[str]] = None, k: int = 10,
           evidence_facts=None, kinds=None, phrase: str = "") -> Dict[str, Any]:
    """Ranked original passages for a free-text query, each with its locator and any canonical fact it carries."""
    chosen = [c for c in cards if not documents or (c.get("identification") or {}).get("name") in documents]
    items = [p for c in chosen for p in passages(c)]
    terms = query_terms(query)
    hits = Index(items).search(terms, k=k * 3, kinds=kinds, phrase=phrase)
    idx = _fact_index(evidence_facts)
    out, seen = [], set()
    for s, p in hits:
        key = (p["document"], p.get("page"), p.get("sheet"), p.get("line"), p.get("cell"), p["kind"] == "TABLE_CELL")
        if key in seen:
            continue
        seen.add(key)
        facts = _facts_for(p, idx)
        out.append(dict(p, score=round(s, 4), where=where(p),
                        facts=[dict(fact_id=f["fact_id"], fact_key=f["fact_key"],
                                    verification_state=f.get("verification_state")) for f in facts[:5]]))
        if len(out) >= k:
            break
    return dict(query=query, terms=terms, searched_passages=len(items), searched_documents=len(chosen),
                hits=out, version=RETRIEVE_VERSION,
                note="original passages as extracted; retrieval ranks text and confirms nothing")


def coverage(card: Dict[str, Any]) -> Dict[str, Any]:
    """The document's content-coverage inventory: every unit read, every region not read, and why."""
    fe = card.get("full_extraction") or {}
    inv = card.get("source_inventory") or {}
    acct = fe.get("source_accounting") or {}
    lu = fe.get("logical_units") or card.get("logical_units") or {}
    tables = fe.get("tables") or []
    cells = sum(len(r) for t in tables for r in t.get("rows") or [])
    filled = sum(1 for t in tables for r in t.get("rows") or [] for c in r
                 if str(c.get("raw_text") or c.get("text") or "").strip())
    units = inv.get("units") or []
    lines = text_lines(dict(pages=fe.get("pages") or []))
    unresolved = acct.get("unresolved") or []
    status = inv.get("status") or "UNKNOWN"
    out = dict(
        document=(card.get("identification") or {}).get("name"), document_version_id=card.get("document_version_id"),
        source_hash=(card.get("identification") or {}).get("sha256"), status=status,
        capability=inv.get("capability"),
        pages=len([u for u in units if not u.get("sheet")]), worksheets=len([u for u in units if u.get("sheet")]),
        units=[dict(page=u.get("page"), sheet=u.get("sheet") or "", route=u.get("route") or u.get("method"),
                    state=u.get("status"), ocr_available=u.get("ocr_available"), text_chars=u.get("text_chars"),
                    rows=u.get("rows"), filled_cells=u.get("filled_cells"), formulas=u.get("formulas"),
                    formulas_without_cached_value=u.get("formulas_without_cached_value"), flags=u.get("flags") or [])
               for u in units],
        text_regions=len(lines), tables=len(tables), table_cells=cells, meaningful_cells=filled,
        image_or_ocr_units=len([u for u in units if (u.get("route") or "") == "OCR"]),
        not_read_units=[dict(page=u.get("page"), sheet=u.get("sheet") or "", state=u.get("status"))
                        for u in units if u.get("status") not in ("EXTRACTED", "EMPTY")],
        extraction_failures=[str(a.get("reason") if isinstance(a, dict) else a) for a in fe.get("abstained") or []],
        unsupported=([str(x) for x in card.get("missing_unclear") or []] if status in ("NOT_ADMITTED", "UNREADABLE")
                     else []),
        unresolved_regions=len(unresolved),
        unresolved_examples=_unresolved_examples(card, unresolved[:20]),
        unassigned_regions=len(lu.get("unassigned") or []),
        accounted_lines=acct.get("source_lines"),
        invariants=acct.get("invariants") or {},
        version=RETRIEVE_VERSION)
    out["complete"] = bool(status == "COMPLETE" and not out["not_read_units"] and not out["extraction_failures"])
    out["disclosure"] = ("every page / sheet read" if out["complete"] else
                         "NOT every page / sheet was read: see not_read_units, extraction_failures, unsupported")
    return out


def _unresolved_examples(card: Dict[str, Any], entries) -> List[Dict[str, Any]]:
    """final closure: an unresolved source region shown WITH its locator and the line as printed (the accounting stores
    page / sheet / line at the top level; the older reader looked for them under `ref` and printed None)."""
    ps = passages(card)
    text = {(p.get("page"), p.get("sheet") or "", p.get("line")): p["text"] for p in ps if p["kind"] == "TEXT_LINE"}
    rows = {(p.get("sheet") or "", p.get("row")): p["text"] for p in ps if p["kind"] == "TABLE_ROW" and p.get("sheet")}
    out = []
    for e in entries:
        ref = e.get("ref") or {}
        g = lambda k: e.get(k) if e.get(k) not in (None, "") else ref.get(k)
        page, sheet, line, row = g("page"), g("sheet") or "", g("line"), g("row")
        out.append(dict(page=page, sheet=sheet, line=line, row=row, cell=g("cell") or "",
                        excerpt=e.get("excerpt") or text.get((page, sheet, line)) or rows.get((sheet, row)) or "",
                        reason=e.get("reason")))
    return out
