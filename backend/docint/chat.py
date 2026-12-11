"""'Analyse all documents' -- the Claim Document Intelligence Summary as chat markdown.

Composed only from the cards (no model). Recognised requests are the explicit ones
(`is_analysis_request`); everything else stays with the normal chat path.
"""
from __future__ import annotations

import re
from typing import Any, Dict

from backend.docint import consumer

_REQUEST = re.compile(r"(?i)^\s*(?:please\s+)?(?:analy[sz]e|analysis\s+of|show(?:\s+me)?)\s+(?:all\s+)?(?:the\s+)?"
                      r"(?:uploaded\s+)?documents?(?:\s+analysis)?\s*[.!?]*\s*$|^\s*document\s+analysis\s*[.!?]*\s*$")


def is_analysis_request(question: str) -> bool:
    return bool(_REQUEST.match(str(question or "")))


def _ref(r: Dict[str, Any]) -> str:
    if not r:
        return ""
    if r.get("sheet"):
        return "sheet %s %s" % (r["sheet"], r.get("cell") or "")
    if r.get("logical_document_position"):
        return "logical document position %s%s" % (r["logical_document_position"], ", " + r["cell"] if r.get("cell") else "")
    bits = ["p.%s" % r["page"]] if r.get("page") else []
    if r.get("cell"):
        bits.append(r["cell"])
    elif r.get("line"):
        bits.append("line %s" % r["line"])
    return ", ".join(bits)


def _native(f: Dict[str, Any]) -> str:
    """P2.1: a text-mirror reading's native worksheet cell(s), as established / candidate -- never a value match."""
    p = (f or {}).get("source_provenance") or {}
    c = p.get("correspondence") or {}
    if p.get("locator_kind") not in ("WORKSHEET_TEXT_MIRROR_LINE", "CSV_TEXT_MIRROR_LINE"):
        return ""
    if c.get("status") == "ESTABLISHED" and p.get("native"):
        return "; native cell %s" % ", ".join(n["address"] for n in p["native"])
    if p.get("candidate_native"):
        return "; native cell not established (candidates %s)" % ", ".join(n["address"] for n in p["candidate_native"][:4])
    return "; native cell not established"


def _hierarchy(table: Dict[str, Any]) -> str:
    hh = (table.get("quality") or {}).get("header_hierarchy") or {}
    cols = hh.get("columns") or []
    if hh.get("levels", 0) < 2 and not hh.get("context"):
        return ""
    count = lambda s: sum(1 for c in cols if c.get("relationship_status") == s)
    paths = "; ".join(" / ".join(c["path_labels"]) for c in cols if len(c.get("path_labels") or []) > 1)[:300]
    return ("  Header structure: %d level(s); %d column path(s) established by the file's merges, %d candidate, "
            "%d unresolved%s%s. Column meanings are candidates only." % (
                hh.get("levels", 0), count("ESTABLISHED"), count("CANDIDATE"), count("UNRESOLVED"),
                " (%s)" % paths if paths else "",
                "; %d context row(s) above the table unresolved" % len(hh["context"]) if hh.get("context") else ""))


def _logical_units(c: Dict[str, Any], idx=None) -> list:
    """P2.3: the printed documents the file holds, as the card's logical units state them: each unit's type, identity,
    where it lies and how certain its boundary is, its own particulars and summary readings (with their membership),
    relationships and the source no unit owns. Nothing is selected, merged, verified or calculated. Each reading names
    the card's canonical fact: an unconfirmed one carries that fact's canonical uncertainty (`consumer.unit_disposition`)
    -- the unit's membership never stands in for the evidence decision."""
    note = lambda x: _uncertainty(consumer.unit_disposition(c, x, idx))
    # beside an unconfirmed value the membership is named as such, never a bare 'established' that reads as the value's
    mem = lambda x, n: ("document membership " if n else "") + str(x.get("membership", "")).lower()
    lu = c.get("logical_units") or {}
    us = lu.get("units") or []
    if len(us) <= 1 and not lu.get("unassigned"):
        return []
    out = ["", "**Documents inside this file** (%d logical unit(s); %s)" % (len(us), str(lu.get("status", "")).lower()
                                                                          .replace("_", " "))]
    for u in us:
        where = ("sheet(s) %s" % ", ".join(u.get("sheets") or [])) if u.get("sheets") else (
            "page(s) %s" % ", ".join(map(str, u.get("pages") or [])))
        ident = ", ".join(i["value"] for i in u.get("identifiers") or []) or "no identifier printed"
        out.append("- %d. %s %s -- %s; boundary %s (start %s, end %s)%s." % (
            u["ordinal"], str(u["document_type"]).replace("_", " ").title(), ident, where,
            u["boundary_status"].lower(), u["start_status"].lower(), u["end_status"].lower(),
            "; columns %s-%s" % tuple(u["columns"]) if u.get("columns") else ""))
        inv = u.get("invoice") or {}
        parts = []
        for k in ("invoice_number", "invoice_date", "quotation_number", "po_number"):
            for x in (inv.get("particulars") or {}).get(k, []):
                n = note(x)
                parts.append("%s %s (%s)" % (k.replace("_", " "), x["value"], _paren(mem(x, n), (
                    ["quoted reference"] if x.get("reading_role") else []) + n)))
        for role, recs in sorted((inv.get("parties") or {}).items()):
            for x in recs:
                parts.append("%s %s %s (%s)" % (role.lower(), x.get("observed_attribute", ""), x["value"], _paren(
                    "role " + str(x.get("role_status", "")).lower(), note(x))))
        for x in inv.get("summary_readings") or []:
            n = note(x)        # 'printed' only where the canonical evidence confirms the reading
            parts.append("%s %s (%s)" % (x["summary_role"].lower().replace("_", " "), x["value"], _paren(
                "" if n else "printed", n + [mem(x, n)])))
        for x in inv.get("carry_forward") or []:
            parts.append("carried / brought forward %s (%s)" % (x["value"], _paren("never a total", note(x))))
        if parts:
            out.append("  " + "; ".join(parts[:14]) + ".")
        if inv.get("status") and inv["status"] not in ("PARSED", "DOCUMENT_PARSE_EQUIVALENT"):
            out.append("  Not item-parsed: %s." % str(inv.get("reason") or inv["status"]).lower().replace("_", " "))
        if u.get("evidential_note"):
            out.append("  Note: %s." % u["evidential_note"])
    for r in (lu.get("relationships") or [])[:8]:
        out.append("- Relationship (%s): %s -> %s%s." % (r["status"].lower(), r.get("from_unit") or r.get("from_region"),
                                                         r.get("to_unit") or r.get("to_region"),
                                                         ": " + r["kind"].lower().replace("_", " ")))
    for x in lu.get("unassigned") or []:
        out.append("- Not assigned to any document: %s%s %s (%s)%s." % (
            "sheet %s " % x["sheet"] if x.get("sheet") else "", "page %s" % x.get("page"),
            "lines %s-%s" % (x["line_start"], x["line_end"]) if x.get("line_start") else "",
            str(x.get("reason", "")).lower().replace("_", " "),
            "; candidates: %d unit(s)" % len(x["candidates"]) if x.get("candidates") else ""))
    out.append("  Units group the printed source only: no figure is verified, totalled or authorised.")
    return out


def _workbook(c: Dict[str, Any]) -> list:
    """P2.2: the workbook's sheets (order, visibility, content, role CANDIDATES) and its relationship candidates, as
    the card states them. A candidate is never presented as a decision; nothing here is a financial verification."""
    wb = c.get("workbook") or {}
    if not wb or not wb.get("sheets"):
        return []
    out = ["", "**Workbook structure**"]
    for s in wb["sheets"]:
        roles = ", ".join(r.lower().replace("_", " ") for r in s.get("role_candidates") or []) or "unknown"
        out.append("- Sheet %s '%s' (%s): %s; %s region(s); role candidates: %s%s." % (
            s.get("index"), s.get("name"), s.get("visibility") or "visible",
            str(s.get("content", "")).lower().replace("_", " "), s.get("regions", 0), roles,
            "; limitations: " + ", ".join(s["limitations"]) if s.get("limitations") else ""))
    types = wb.get("relationship_types") or {}
    if types:
        out.append("- Relationships (references and candidates, none selected or verified): " + ", ".join(
            "%d %s" % (k, t.lower().replace("_", " ")) for t, k in sorted(types.items())) + ".")
    full = (c.get("full_extraction") or {}).get("workbook") or {}
    regions = {r["region_id"]: r for r in full.get("regions") or []}
    shown = 0
    for r in full.get("relationships") or []:
        if r["type"] == "ADJACENT_REGIONS" or shown >= 8:
            continue
        a, b = regions.get(r["source_region"]), regions.get(r["target_region"])
        if a and b:
            out.append("  - %s!%s -> %s!%s: %s (%s)." % (a["sheet"], a["range"], b["sheet"], b["range"],
                                                        r["type"].lower().replace("_", " "), r["status"].lower()))
            shown += 1
    if wb.get("limitations"):
        out.append("- Workbook limitations: " + ", ".join(sorted(set(wb["limitations"]))) + ".")
    return out


_TABLE_FIELDS = ("description", "quantity", "rate", "taxable", "amount", "line_total")


def _uncertainty(d: Dict[str, Any]) -> list:
    """The canonical uncertainty of one displayed reading, in words ([] when its evidence confirms it)."""
    if d["confirmed"]:
        return []
    why = consumer.reason_text(d) if consumer.shows_why(d) else ""
    return ["%s: %s%s" % (d["effective_verification_state"], d["label"], " - " + why if why else "")]


def _paren(where: str, notes: list) -> str:
    return ", ".join(x for x in [where] + list(notes) if x)


def render_summary(result: Dict[str, Any]) -> str:
    cards = result.get("cards") or []
    # the canonical evidence published with the analysis (None = not supplied: nothing is shown as confirmed)
    evidence = result.get("evidence_facts")
    out = ["# Claim Document Intelligence Summary", ""]
    if not cards:
        return "\n".join(out + ["Case not found." if result.get("case_status") == "MISSING" else "No processed documents in this case yet."])
    counts = ", ".join("%s x%d" % (k, v) for k, v in (result.get("classification_counts") or {}).items())
    out += ["%d document(s): %s." % (len(cards), counts), ""]
    for i, c in enumerate(cards, 1):
        idn, cls, q = c["identification"], c["classification"], c["quality"]
        out += ["## Document %d — %s" % (i, idn["classification"].replace("_", " ").title()),
                "- File: %s" % idn["name"],
                "- Classification: %s (%s, confidence %.2f)" % (cls["primary"], cls["status"], cls["confidence"]),
                "- Quality: %s; pages %s; method %s" % (q["overall"], q["page_count"], ", ".join(q["methods"]) or "none"),
                ""]
        inv = c.get("invoice")
        # P2.3 consumer closure: every displayed reading carries the canonical evidence decision of its own record
        # (`consumer.disposition`); the card's stored status never stands in for it
        idx = consumer.evidence_index(evidence, idn["name"])
        out += [consumer.summary_display(c, idx), ""]   # the one current summary projection
        if inv:
            out.append("**Header**")
            for k, f in inv["header"].items():
                d = consumer.disposition(f, idx)
                notes = ([f["status"]] if f["status"] != "SOURCE_EXACT" else []) + _uncertainty(d)
                out.append("- %s: %s (%s)" % (k.replace("_", " "), f["value"], _paren(_ref(f["ref"]) + _native(f), notes)))
            if inv["lines"]:
                out += ["", "**Line items**", "", "| # | Description | Qty | Rate | Amount | Verification |",
                        "|---|---|---|---|---|---|"]
                for ln in inv["lines"][:50]:
                    f = ln["fields"]
                    shown, open_ = {}, {}
                    for k, x in f.items():
                        d = consumer.disposition(x, idx, role="line." + k)
                        v = str(x.get("value") or "")[:60 if k == "description" else None]
                        # a rejected interpretation stays visible, its uncertainty ATTACHED to the value itself
                        shown[k] = consumer.qualified(v, d) if d["label"] == consumer.LABEL_UNSUPPORTED else v
                        if not d["confirmed"] and k in _TABLE_FIELDS:
                            open_.setdefault(d["label"], []).append(k.replace("_", " "))
                    g = lambda k: shown.get(k, "")
                    amount = "taxable" if g("taxable") else "amount" if g("amount") else "line_total"
                    out.append("| %d | %s | %s | %s | %s | %s |" % (
                        ln["line_no"], g("description"), g("quantity"), g("rate"), g(amount),
                        "; ".join("%s: %s" % (lab, ", ".join(ks)) for lab, ks in open_.items()) or "as printed"))
                if len(inv["lines"]) > 50:
                    out.append("(%d further lines in the document card)" % (len(inv["lines"]) - 50))
            if inv["totals"]:
                out += ["", "**Totals**"] + ["- %s: %s (%s)" % (
                    k.replace("_", " "), f["value"],
                    _paren(_ref(f["ref"]) + _native(f), _uncertainty(consumer.disposition(f, idx))))
                    for k, f in inv["totals"].items()]
            competing = [g for g in c.get("summary_correspondence") or [] if g.get("status") == "COMPETING_UNRESOLVED"]
            if competing:
                out += ["", "Competing printed summary readings (none selected): " + "; ".join(
                    "%s: %s" % (g["key"].split(".", 1)[-1].replace("_", " "), ", ".join(
                        "%s at %s" % (r["printed"] or r["value"], ", ".join(r["value_cells"]) or "an unlocated cell")
                        for r in g["readings"])) for g in competing)]
            fin = c.get("financial") or {}
            ch = fin.get("checks") or {}
            out += ["", "Arithmetic checks: %s pass, %s pass (rounding), %s mismatch, %s not checkable." % (
                ch.get("PASS", 0), ch.get("PASS_ROUNDED", 0), ch.get("MISMATCH", 0), ch.get("NOT_CHECKABLE", 0))]
        elif c["key_facts"]:
            out.append("**Key information**")
            out += ["- %s: %s (%s)" % (k["key"].split(".", 1)[-1].replace("_", " "), k["value"], _paren(
                _ref(k["ref"]), _uncertainty(consumer.key_fact_disposition(k, evidence, idn["name"]))))
                    for k in c["key_facts"][:15]]
        if c.get("tables"):
            out += ["", "**Tables**"]
            for table in c["tables"]:
                sem = table.get("semantic") or {}
                out.append("- %s: %s rows × %s columns; %s. Complete extraction: %s." % (
                    table["table_id"], table["rows"], table["cols"], table["quality"]["status"],
                    c.get("full_extraction_id") or c.get("full_extraction", {}).get("extraction_id", "unavailable")))
                if _hierarchy(table):
                    out.append(_hierarchy(table))
                if sem.get("unresolved_cells") or sem.get("review_cells"):
                    out.append("  Semantic reliability %s: %d unresolved / %d review cell(s) in row(s) %s -- "
                               "physical quality is not semantic verification." % (
                                   sem.get("status"), sem.get("unresolved_cells", 0), sem.get("review_cells", 0),
                                   ", ".join(map(str, sem.get("unresolved_rows", []))) or "-"))
        out += _workbook(c)
        out += _logical_units(c, idx)
        auth = c.get("evidence_authority") or {}
        inv_auth = auth.get("invoice") or {}
        if inv_auth:
            out += ["", "Evidence authority: item coverage %s, item amounts %s%s%s, tax state %s; %s." % (
                inv_auth.get("item_coverage"), inv_auth.get("calculation_inputs"),
                " (unsupported on line(s) %s)" % ", ".join(map(str, inv_auth["unresolved_amount_lines"]))
                if inv_auth.get("unresolved_amount_lines") else "",
                " (quantity x rate not validated on line(s) %s: unit compatibility unresolved%s)" % (", ".join(
                    map(str, inv_auth["unit_unresolved_lines"])), "".join(
                    " -- line %s: %s" % (d.get("line_no"), d.get("reason")) for d in inv_auth.get("unit_unresolved_detail") or []))
                if inv_auth.get("unit_unresolved_lines") else "",
                inv_auth.get("tax_state"),
                ", ".join("%s %s" % (k, v) for k, v in sorted((inv_auth.get("authorization") or {}).items())))]
        if inv_auth.get("restriction"):
            out += ["", "Document-wide financial verification: RESTRICTED (%s, a temporary capability restriction). "
                        "Printed totals above are extracted evidence, not verified amounts; arithmetic counts cover "
                        "line-level checks only%s." % (", ".join(inv_auth["restriction"]),
                                                       "; line arithmetic withheld on %s" % ", ".join(
                                                           inv_auth["withheld_lines"]) if inv_auth.get("withheld_lines")
                                                       else "")]
        for title, key in (("Contradictions", "contradictions"), ("Reconciliation required", "anomalies")):
            if c.get(key):
                out += ["", "**%s**" % title] + ["- %s" % a["finding"] for a in c[key]]
        if c.get("relations"):
            out += ["", "**Relation to other documents**"] + ["- %s" % r["finding"] for r in c["relations"]]
        if c.get("missing_unclear"):
            out += ["", "**Missing / unclear**"] + ["- %s" % m for m in c["missing_unclear"][:10]]
        if c.get("review_points"):
            out += ["", "**Surveyor review points**"] + ["- %s" % m for m in c["review_points"]]
        out.append("")
    if result.get("not_processed"):
        out += ["Not processed: " + ", ".join(d["name"] for d in result["not_processed"])]
    return "\n".join(out).rstrip() + "\n"
