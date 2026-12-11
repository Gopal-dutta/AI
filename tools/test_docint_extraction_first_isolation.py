"""DOCINT-1A/B/C extraction-first authority isolation (rules 1.11), offline, synthetic, bounded.

The central property: whatever the layout and however complete the parser believes its coverage is, automatic
DOCUMENT-WIDE financial verification never becomes authoritative -- no document-scope check keeps PASS /
PASS_ROUNDED / MISMATCH, no scope other than LINE_ARITHMETIC is AUTHORIZED (or NOT_APPLICABLE), and every projection
(card, compact view, full / bulk API, GEF, chat, cache) carries the restriction. Extraction is untouched: every
printed figure stays SOURCE_EXACT evidence, independent line arithmetic still runs, and material source units the
nine latest witnesses hid stay UNRESOLVED. Entry points: plain text, HTML and an actual native XLSX workbook.

Run: venv\\Scripts\\python.exe tools\\test_docint_extraction_first_isolation.py
"""
import hashlib
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tools._docint_restricted import context_coverage, context_relation, context_authorized, context_scope_restricted, context_diagnostic, context_blockers, line_reading  # noqa: E402  (rules 1.17 / 1.18)
from backend.docint import analysis, chat, gef, invoice, schemas, service  # noqa: E402
from test_docint_canonical_accountability import Base, card, dchecks, doc, html, inv, lchecks  # noqa: E402

R = Path(__file__).resolve().parents[1]
DONE = ("PASS", "PASS_ROUNDED", "MISMATCH")
RESTRICT = invoice.DOCUMENT_WIDE_RESTRICTION
HEAD = "Description | Quantity | Rate per piece | Amount"
# The nine latest unsafe witnesses (independent acceptance, 1 December 2026), exact inputs, with the material
# source wording each one used to hide.
NINE = dict(
    identity_rebate=(inv(before="Rebate awaits agreement\n"), "Rebate awaits agreement"),
    identity_demurrage=(inv(before="Demurrage remains unsettled\n"), "Demurrage remains unsettled"),
    bank_suffix=(inv(after="Bank: Lark Bank; rebate awaits agreement\n"), "rebate awaits agreement"),
    gstin_suffix=(inv(after="GSTIN: 27AAAPL1234C1Z5; rebate awaits agreement\n"), "rebate awaits agreement"),
    same_segment_two_statements=(inv(after="Subtotal: 60.00; rebate pending: 60.00\n"), "rebate pending"),
    partial_label=(inv(after="Subtotal subject to rebate agreement: 60.00\n"), "subject to rebate agreement"),
    tax_same_segment=(inv(after="GST extra; rebate awaits agreement\n"), "rebate awaits agreement"),
    description_condition=(inv().replace("Bearing |", "Bearing; rebate awaits agreement |"), "rebate awaits agreement"),
    description_freight=(inv().replace("Bearing |", "Bearing; freight pending |"), "freight pending"),
)
# Layouts the parser believes fully covered (COMPLETE) and ones it does not -- the restriction must not care.
LAYOUTS = dict(
    printed=inv(), nil=inv(after="Other charges: Nil\n"), gst_extra=inv(after="GST extra\n"),
    tax_components="TAX INVOICE\nCurrency: INR\n" + HEAD + "\nBearing | 2 pcs | 50.00 | 100.00\n\nSubtotal: 100.00\n"
                   "CGST @ 9%: 9.00\nSGST @ 9%: 9.00\nTotal GST: 18.00\nGrand Total: 118.00\n",
    mismatch=inv(sub="70.00"), two_rows=inv(sub="120.00").replace("Bearing | 2 pcs | 30.00 | 60.00",
                                                                   "Bearing | 2 pcs | 30.00 | 60.00\n"
                                                                   "Bearing | 2 pcs | 30.00 | 60.00"),
    html_printed="TAX INVOICE\nCurrency: INR\n" + html(["Description", "Quantity", "Rate per piece", "Amount"],
                                                       ["Bearing", "2 pcs", "30.00", "60.00"])
                 + "\nSubtotal: 60.00\nGrand Total: 60.00\nAmount Payable: 60.00\n",
    pending=inv(after="Freight pending\n"),
)


def _xlsx(rows, path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Invoice"
    for r in rows:
        ws.append(r)
    wb.save(path)


XLSX_ROWS = [["TAX INVOICE"], ["Currency", "INR"], ["Description", "Quantity", "Rate per piece", "Amount"],
             ["Bearing", "2 pcs", 30, 60], [], ["Subtotal", 60], ["Grand Total", 60], ["Amount Payable", 60]]


class Iso(Base):
    def restricted(self, c, why):
        """THE central property, on one card and every projection of it."""
        inv_ = c.get("invoice") or {}
        for x in dchecks(c):
            self.ok(x["status"] not in DONE, "%s: %s kept %s" % (why, x["check"], x["status"]))
            self.ok(x["authorization"]["status"] == "UNRESOLVED", "%s: %s %s" % (why, x["check"], x["authorization"]))
            self.ok(RESTRICT in x["authorization"]["blockers"], "%s: %s lacks the restriction" % (why, x["check"]))
            self.ok(not x["difference"], "%s: a withheld check keeps a difference" % why)
        for name, s in (inv_.get("calculation_authorization") or {}).items():
            if name == invoice.LINE_SCOPE:
                continue
            self.ok(s["status"] == "UNRESOLVED" and s.get("restriction") == RESTRICT, "%s: scope %s %s" % (
                why, name, s["status"]))
            self.ok(any(b["code"] == RESTRICT for b in s["blockers"]), why + ": " + name)
            self.ok("qualification" not in s, why + ": a restricted scope keeps a verification qualification")
        self.ok(not any(f["code"].startswith("ARITHMETIC_") and f.get("scope") == "document"
                        for f in inv_.get("findings", [])), why + ": a document MISMATCH finding was emitted")
        ea = (c.get("evidence_authority") or {}).get("invoice") or {}
        if inv_:
            # ORIGINAL: ea.get("restriction") == [RESTRICT]. rules 1.20: the line capability restriction travels too
            self.ok(ea.get("restriction") == sorted([RESTRICT, invoice.LINE_CAPABILITY_RESTRICTION]),
                    why + ": compact authority lost the restriction")
            self.ok(all(v not in ("AUTHORIZED", "NOT_APPLICABLE") for k, v in ea["authorization"].items()
                        if k != invoice.LINE_SCOPE), why + ": compact %s" % ea["authorization"])
            self.ok(all(x["authorization"] == "UNRESOLVED" for x in ea["checks"]), why)
            text = chat.render_summary(dict(cards=[c], classification_counts={}))
            self.ok("Document-wide financial verification: RESTRICTED" in text, why + ": chat silent")
            self.ok(any("restricted" in p for p in c["review_points"]), why + ": no review point")
            v = service.card_view(c)
            self.ok(v["evidence_authority"] == c["evidence_authority"], why + ": compact view differs")
        ev = gef.case_evidence([c], "iso")
        self.ok(not any(str(f.fact_key).startswith(("docint.check", "docint.verified", "docint.authoriz"))
                        for f in ev["facts"]), why + ": GEF carries a check / authority fact")


class A_CentralProperty(Iso):
    def test_every_layout_text_and_html(self):
        for name, text in LAYOUTS.items():
            c = card(text, "a-" + name)
            self.restricted(c, name)
            # the restriction does not depend on the parser's coverage bit
            if name in ("printed", "nil", "two_rows", "html_printed", "mismatch"):
                self.ok(context_coverage(c["invoice"]) == "COMPLETE", name)  # ORIGINAL: item_coverage status (rules 1.17)
                # ORIGINAL: scope["unrestricted_status"] == "AUTHORIZED". rules 1.17: with the 'Currency: INR' line above
                # the labels the scope's own prerequisites are INCOMPLETE (candidate rows); the counterfactual records them
                sc = c["invoice"]["calculation_authorization"]["DOCUMENT_SUBTOTAL"]
                self.ok(sc["unrestricted_status"] == "AUTHORIZED" or context_scope_restricted(sc, "AUTHORIZED"),
                        name + ": underlying prerequisites hidden")

    def test_native_xlsx_entry_point(self):
        tmp = tempfile.mkdtemp(prefix="docint-iso-")
        p = Path(tmp) / "inv.xlsx"
        _xlsx(XLSX_ROWS, p)
        d = service.load_document(str(p), p.name, lambda _: None)
        c = analysis.analyse_document(d)
        self.ok(c["invoice"] is not None, "xlsx parsed as an invoice")
        self.restricted(c, "xlsx")
        self.ok({k: f["value"] for k, f in c["invoice"]["totals"].items()}.get("subtotal") in ("60", "60.00"),
                c["invoice"]["totals"])

    def test_nine_latest_witnesses(self):
        for name, (text, needle) in NINE.items():
            c = card(text, "n-" + name)
            self.restricted(c, name)

    def test_unknown_scope_fails_closed(self):
        scopes = dict(LINE_ARITHMETIC=dict(status="AUTHORIZED", blockers=[]),
                      SOME_FUTURE_DOCUMENT_SCOPE=dict(status="AUTHORIZED", blockers=[]),
                      TAX=dict(status="NOT_APPLICABLE", blockers=[]))
        invoice.restrict_scopes(scopes)
        invoice.restrict_scopes(scopes)                       # idempotent
        self.ok(scopes["LINE_ARITHMETIC"]["status"] == "AUTHORIZED")
        for k in ("SOME_FUTURE_DOCUMENT_SCOPE", "TAX"):
            self.ok(scopes[k]["status"] == "UNRESOLVED", k)
            self.ok([b["code"] for b in scopes[k]["blockers"]].count(RESTRICT) == 1, k)
        self.ok(scopes["TAX"]["unrestricted_status"] == "NOT_APPLICABLE")

    def test_unknown_check_name_is_restricted(self):
        c = invoice.ArithmeticCheck(check="SOME_NEW_DOCUMENT_CHECK", scope="document", status="PASS",
                                    expected="1", stated="1", difference="0")
        auth = invoice._authorize([c], [], "COMPLETE", [], dict(state="NO_TAX_EVIDENCE"), [], [],
                                  dict(blockers=[], stated_blockers=[]))
        self.ok(c.status == "NOT_CHECKABLE" and c.authorization["status"] == "UNRESOLVED", c)
        self.ok(c.diagnostic.get("computed_relation") == "PASS", c.diagnostic)
        self.ok(auth["DOCUMENT_SUBTOTAL"]["status"] == "UNRESOLVED")


class B_NoBypass(Iso):
    HELPERS = ("_authorize", "_doc_checks", "_stated_total_checks", "_check", "_line_checks", "_stated_prerequisites",
               "calculation_prerequisites", "restrict_scopes", "_record_diagnostic")

    def test_private_helpers_have_no_production_caller(self):
        """Only `parse_invoice` runs the arithmetic; nothing outside invoice.py imports a calculation helper."""
        for base in ("backend", "frontend"):
            for p in (R / base).rglob("*.py"):
                if p.name == "invoice.py" and p.parent.name == "docint":
                    continue
                t = "\n".join(x for x in p.read_text(encoding="utf-8", errors="replace").splitlines()
                              if not x.lstrip().startswith("#"))
                for h in self.HELPERS:
                    self.ok(not re.search(r"(?:invoice|docint\.invoice)\.%s\b|import[^\n]*\b%s\b" % (h, h), t),
                            "%s reaches %s" % (p, h))

    def test_raw_helper_output_is_never_authorized(self):
        c = card(LAYOUTS["printed"], "b-raw")
        # a check built by a helper carries no authorization at all: authority exists only through the gate
        raw = invoice._check("SUM_OF_LINES", "document", invoice.Decimal("60"), None, [], "x")
        self.ok(raw.authorization == {} and raw.status == "NOT_CHECKABLE")
        self.restricted(c, "printed")

    def test_cached_unsafe_card_is_reanalysed_and_read_only_writes_nothing(self):
        tmp = tempfile.mkdtemp(prefix="docint-iso-cache-")
        old = os.environ.get("DOCINT_DIR")
        os.environ["DOCINT_DIR"] = tmp
        try:
            p = Path(tmp) / "inv.txt"
            p.write_text(LAYOUTS["printed"], encoding="utf-8")
            q = Path(tmp) / "inv.xlsx"
            _xlsx(XLSX_ROWS, q)
            d = [dict(name=x.name, path=str(x), sha256=hashlib.sha256(x.read_bytes()).hexdigest()) for x in (p, q)]
            r = service.analyse_documents("iso-case", d, ocr_reader=lambda _: None)
            for c in r["cards"]:
                self.restricted(c, "fresh " + c["identification"]["name"])
            store = Path(service.store_path("iso-case"))
            stored = json.loads(store.read_text())
            for e in stored["documents"].values():      # an earlier rules version's card holding unsafe authority
                e["dep"] = "dependency-of-docint-rules-1.10"
                for x in (e["card"].get("invoice") or {}).get("checks", []):
                    if x["scope"] == "document":
                        x["status"], x["authorization"] = "PASS", dict(status="AUTHORIZED", blockers=[])
            store.write_text(json.dumps(stored))
            before = store.read_bytes()
            ro = service.analyse_documents("iso-case", d, persist=False, ocr_reader=lambda _: None)
            self.ok(store.read_bytes() == before, "read-only reanalysis wrote the cache")
            self.ok(sorted(ro["stats"]["analysed"]) == sorted(x["name"] for x in d), ro["stats"])
            for c in ro["cards"]:
                self.restricted(c, "read-only " + c["identification"]["name"])
            rp = service.analyse_documents("iso-case", d, ocr_reader=lambda _: None)
            self.ok(sorted(rp["stats"]["analysed"]) == sorted(x["name"] for x in d), rp["stats"])
            r2 = service.analyse_documents("iso-case", d, ocr_reader=lambda _: None)
            self.ok(sorted(r2["stats"]["reused"]) == sorted(x["name"] for x in d), r2["stats"])
            for c in r2["cards"]:
                self.restricted(c, "reused " + c["identification"]["name"])
            ev = r2["evidence_facts"]
            self.ok(ev and all(not str(f["fact_key"]).startswith("docint.check") for f in ev))
        finally:
            if old is None:
                os.environ.pop("DOCINT_DIR", None)
            else:
                os.environ["DOCINT_DIR"] = old

    def test_api_and_chat_consumers(self):
        import asyncio
        from backend.api import query
        c = card(LAYOUTS["printed"], "b-api")
        res = dict(case_id="iso", cards=[c], duplicates=[], classification_counts={}, stats={}, case_status="PRESENT",
                   not_processed=[], evidence_facts=[], evidence_links={}, document_versions={}, reconciliation={},
                   claim_revision=1)
        with patch.object(service, "analyse_case", lambda *a, **kw: res):
            bulk = asyncio.run(query.docint_case("iso", persist=False))
            full = asyncio.run(query.docint_document("iso", c["identification"]["name"], persist=False))
            with patch.object(query, "save_message", lambda *a, **kw: None), \
                    patch.object(query, "query_documents", side_effect=AssertionError("provider route reached")):
                ans = asyncio.run(query.query(query.QueryRequest(session_id="iso", question="Analyse all documents")))
        b = bulk["cards"][0]
        self.ok(b["evidence_authority"] == c["evidence_authority"], "bulk API")
        fc = full.get("card") or full
        for x in ((fc.get("invoice") or {}).get("checks") or []):
            if x["scope"] == "document":
                self.ok(x["status"] not in DONE and x["authorization"]["status"] == "UNRESOLVED", "full API " + x["check"])
        text = json.dumps(ans, default=str)
        self.ok("Document-wide financial verification: RESTRICTED" in text, "chat answer silent")


class C_Diagnostics(Iso):
    def test_diagnostic_discloses_and_has_no_status(self):
        c = card(LAYOUTS["mismatch"], "c-mm")
        sub = next(x for x in dchecks(c) if x["check"] == "SUM_OF_LINES")
        d = sub["diagnostic"]
        self.ok(d["kind"] == "UNVERIFIED_DIAGNOSTIC" and d["computed_relation"] == "MISMATCH", d)
        self.ok(invoice.Decimal(d["expected"]) == 60 and invoice.Decimal(d["stated"]) == 70 and d["difference"], d)
        self.ok(d["math_inputs"] and d["targets"] and d["restriction"] == RESTRICT, d)
        self.ok("status" not in d and "not a verification" in d["note"], d)
        self.ok(invoice.Decimal(sub["stated"]) == 70, "the printed subtotal is kept on the check")
        p = next(x for x in dchecks(card(LAYOUTS["printed"], "c-p")) if x["check"] == "SUM_OF_LINES")
        pd = context_diagnostic(p)  # ORIGINAL: p["diagnostic"] (rules 1.17 header-context counterfactual)
        # rules 1.18: the predicted `underlying_authorization == AUTHORIZED` (counterfactual) is WITHDRAWN. Current
        # record: the numerical relation PASS, and no current blocker beyond the restriction and the codes header
        # context alone explains (`context_blockers`)
        self.ok(pd.get("computed_relation") == "PASS" and (pd.get("underlying_authorization") == "AUTHORIZED" or (
            (pd.get("header_context") or {}).get("withheld") and not [b for b in context_blockers(p) if b != RESTRICT])),
            p["diagnostic"])
        # a diagnostic over an unresolved scope names its underlying blockers
        q = card(inv(after="Freight pending\n"), "c-pend")
        self.ok(all(not x.get("diagnostic") or x["diagnostic"]["underlying_blockers"] for x in dchecks(q)))


class D_LocalArithmetic(Iso):
    def test_supported_line_discrepancy_stays_visible(self):
        text = "TAX INVOICE\nCurrency: INR\n" + HEAD + "\nPump | 2 pcs | 50,000.00 | 90,000.00\n\nSubtotal: 90,000.00\n"
        c = card(text, "d-line")
        la = [x for x in lchecks(c) if x["check"] == "LINE_AMOUNT"]
        self.ok(la and context_relation(la[0]) == "MISMATCH" and context_authorized(la[0]), la)  # ORIGINAL: status / authorization (rules 1.17 header-context reading)
        # ORIGINAL: la[0]["difference"]; rules 1.17: a withheld candidate line keeps it in its diagnostic
        self.ok(abs(invoice.Decimal(la[0]["difference"] or la[0]["diagnostic"]["difference"])) == 10000, la[0])
        # ORIGINAL: an ARITHMETIC_LINE_AMOUNT finding. rules 1.17: the line is a candidate (unresolved header context),
        # so its mismatch is an UNVERIFIED_DIAGNOSTIC only -- no authoritative finding; the open-table control keeps it
        self.ok(not any(f["code"] == "ARITHMETIC_LINE_AMOUNT" for f in c["invoice"]["findings"])
                and la[0]["diagnostic"]["kind"] == "UNVERIFIED_DIAGNOSTIC"
                and la[0]["diagnostic"]["computed_relation"] == "MISMATCH", la[0])
        o = card(HEAD + "\nPump | 2 pcs | 50,000.00 | 90,000.00\n\nTAX INVOICE\nSubtotal: 90,000.00\n", "d-line-open")
        ol = [x for x in lchecks(o) if x["check"] == "LINE_AMOUNT"]
        # ORIGINAL: status MISMATCH, authorization AUTHORIZED and an ARITHMETIC_LINE_AMOUNT finding (rules 1.19: line
        # authority withdrawn by the registered item-text restriction alone -- the MISMATCH stays the unverified
        # diagnostic, with its difference; no authoritative finding is made from it)
        self.ok(ol and line_reading(ol[0]) == ("MISMATCH", "ITEM_TEXT_WITHDRAWN"), ol)
        self.ok(abs(invoice.Decimal(ol[0]["diagnostic"]["difference"])) == 10000, ol[0])
        self.ok(not any(f["code"] == "ARITHMETIC_LINE_AMOUNT" for f in o["invoice"]["findings"]))
        self.restricted(c, "d-line")

    def test_line_pass_kept_on_clean_lines(self):
        for name in ("printed", "two_rows", "html_printed", "gst_extra", "pending"):
            la = [x for x in lchecks(card(LAYOUTS[name], "d-" + name)) if x["check"] == "LINE_AMOUNT"]
            self.ok(la and all(context_relation(x) == "PASS" and context_authorized(x) for x in la), name)  # ORIGINAL: status / authorization (rules 1.17 header-context reading)

    def test_line_withheld_when_its_own_row_is_open(self):
        for name in ("description_condition", "description_freight"):
            c = card(NINE[name][0], "d-" + name)
            la = [x for x in lchecks(c) if x["check"] == "LINE_AMOUNT"]
            self.ok(la and la[0]["status"] == "NOT_CHECKABLE" and la[0]["authorization"]["blockers"] ==
                    ["LINE_SOURCE_UNRESOLVED", "LINE_ARITHMETIC_AUTHORITY_RESTRICTED"], la)  # rules 1.20: the unconditional line capability restriction sits beside the independent blocker; ORIGINAL: == ["LINE_SOURCE_UNRESOLVED"]
            self.ok(la[0]["diagnostic"]["computed_relation"] == "PASS", la[0].get("diagnostic"))
            ln = c["invoice"]["lines"][0]["fields"]
            self.ok(ln["description"]["value"] == NINE[name][0].split("\n")[3].split(" |")[0], ln["description"])
        unm = card(inv().replace("Rate per piece | Amount", "Rate per piece | Amount | Supplement")
                   .replace("30.00 | 60.00", "30.00 | 60.00 | 7.00"), "d-unmapped")
        self.ok([x["authorization"]["status"] for x in lchecks(unm)] == ["UNRESOLVED"], "unmapped cell in the row")
        # rules 1.12 (intentional restriction): this control used to assert [("PASS", "AUTHORIZED")] * 2 because the
        # unmapped 'Item' cell printed the line's own ordinal. No header proves 'Item' is a serial column (it is
        # unmapped, its unit UNRESOLVED), and value equality never proves a role -- the lines now abstain, with the
        # numerical identity kept as an unverified diagnostic and every source cell retained.
        text = ("TAX INVOICE\nCurrency: INR\nItem | Description | Quantity | Rate per piece | Amount\n"
                "1 | Bearing | 2 pcs | 30.00 | 60.00\n2 | Washer | 4 pcs | 5.00 | 20.00\n\nSubtotal: 80.00\n")
        sn = card(text, "d-sn")
        la = [x for x in lchecks(sn) if x["check"] == "LINE_AMOUNT"]
        self.ok([(x["status"], x["authorization"]["status"]) for x in la] == [("NOT_CHECKABLE", "UNRESOLVED")] * 2, la)
        self.ok(all(x["authorization"]["blockers"] == ["LINE_SOURCE_UNRESOLVED", "LINE_ARITHMETIC_AUTHORITY_RESTRICTED"] and
                    x["diagnostic"]["computed_relation"] == "PASS" for x in la), la)
        self.ok(text in sn["full_extraction"]["pages"][0]["text"], "raw text retained")
        self.restricted(sn, "d-sn")
        # the genuinely supported serial column: its header ('S.No') maps the 'sl' role, which consumes the cell
        sh = card(text.replace("Item |", "S.No |"), "d-sno")
        # ORIGINAL: [(x["status"], x["authorization"]["status"]) ...] == [("PASS", "AUTHORIZED")] * 2 (rules 1.17 reading)
        self.ok([(context_relation(x), context_authorized(x)) for x in lchecks(sh) if x["check"] == "LINE_AMOUNT"]
                == [("PASS", True)] * 2, lchecks(sh))
        self.ok([ln["fields"]["sl"]["value"] for ln in sh["invoice"]["lines"]] == ["1", "2"], "serial value kept")
        self.restricted(sh, "d-sno")

    def test_ordinal_value_never_proves_a_non_financial_role(self):
        """rules 1.12: an unresolved populated cell whose value equals a line ordinal (its own or another line's)
        withholds that line's arithmetic in text, HTML and native XLSX; supported lines still PASS / MISMATCH."""
        def la(c):
            return [x for x in lchecks(c) if x["check"] == "LINE_AMOUNT"]

        def withheld(c, n, why):
            got = la(c)
            self.ok(len(got) == n and all(x["status"] == "NOT_CHECKABLE" and x["authorization"]["status"] ==
                                          "UNRESOLVED" and x["authorization"]["blockers"] == ["LINE_SOURCE_UNRESOLVED", "LINE_ARITHMETIC_AUTHORITY_RESTRICTED"]
                                          and x["diagnostic"]["computed_relation"] == "PASS" for x in got), (why, got))
            self.ok(c["invoice"]["item_coverage"]["status"] != "COMPLETE", why)  # original assertion, unchanged
            ea = service.card_view(c)["evidence_authority"]["invoice"]
            self.ok(ea["withheld_lines"] == ["line %d" % (i + 1) for i in range(n)], (why, ea["withheld_lines"]))
            text = chat.render_summary(dict(cards=[c], classification_counts={}))
            self.ok("0 pass, 0 pass (rounding), 0 mismatch" in text and "line arithmetic withheld on line 1" in text,
                    why + ": chat")
            self.restricted(c, why)

        add = lambda label, v: inv().replace("Rate per piece | Amount", "Rate per piece | Amount | " + label).replace(
            "30.00 | 60.00", "30.00 | 60.00 | " + v)
        for name, text in dict(supplement=add("Supplement", "1"), rebate=add("Rebate adjustment", "1"),
                               html="TAX INVOICE\nCurrency: INR\n" + html(
                                   ["Description", "Quantity", "Rate per piece", "Amount", "Supplement"],
                                   ["Bearing", "2 pcs", "30.00", "60.00", "1"]) + "\nSubtotal: 60.00\n",
                               other_ordinal="TAX INVOICE\nCurrency: INR\n" + HEAD + " | Supplement\n"
                               "Bearing | 2 pcs | 30.00 | 60.00 | 2\nWasher | 4 pcs | 5.00 | 20.00 | 1\n\n"
                               "Subtotal: 80.00\n",
                               serial_plus_supplement="TAX INVOICE\nCurrency: INR\nS.No | " + HEAD + " | Supplement\n"
                               "1 | Bearing | 2 pcs | 30.00 | 60.00 | 1\n\nSubtotal: 60.00\n").items():
            c = card(text, "o-" + name)
            withheld(c, 2 if name == "other_ordinal" else 1, name)
            self.ok(text in c["full_extraction"]["pages"][0]["text"], name + ": raw text")
            self.ok(any(e["materiality"] == "POTENTIALLY_MATERIAL_UNRESOLVED"
                        for e in c["full_extraction"]["source_accounting"]["entries"]), name + ": unresolved unit kept")
        tmp = tempfile.mkdtemp(prefix="docint-iso-")
        for name, label in (("xlsx_supplement", "Supplement"), ("xlsx_rebate", "Rebate adjustment")):
            p = Path(tmp) / (name + ".xlsx")
            # P1 final metadata containment (rules 1.16): the ordinal mechanism is exercised under the source-DECLARED
            # key 'Currency:'; the undeclared 'Currency | INR' (original fixture) withholds every line earlier, as
            # unproved header context -- still nothing authorized
            for key, ordinal in (("Currency:", True), ("Currency", False)):
                _xlsx([["TAX INVOICE"], [key, "INR"], ["Description", "Quantity", "Rate per piece", "Amount", label],
                       ["Bearing", "2 pcs", 30, 60, 1], [], ["Subtotal", 60]], p)
                c = analysis.analyse_document(service.load_document(str(p), p.name, lambda _: None))
                if ordinal:
                    withheld(c, 1, name)
                else:
                    self.ok(not [x for x in lchecks(c) if x["authorization"]["status"] == "AUTHORIZED"], (name, key))
                    self.restricted(c, name + " undeclared")
        # supported controls: a row without any serial column, a header-proved serial column, a genuine mismatch
        for name, text, want in (
                ("no_serial", "TAX INVOICE\nCurrency: INR\n" + HEAD + "\nBearing | 2 pcs | 30.00 | 60.00\n"
                              "Washer | 4 pcs | 5.00 | 20.00\n\nSubtotal: 80.00\n", [("PASS", "AUTHORIZED")] * 2),
                ("sno_html", "TAX INVOICE\nCurrency: INR\n" + html(
                    ["Sr. No.", "Description", "Quantity", "Rate per piece", "Amount"],
                    ["1", "Bearing", "2 pcs", "30.00", "60.00"]) + "\nSubtotal: 60.00\n", [("PASS", "AUTHORIZED")]),
                ("sno_mismatch", "TAX INVOICE\nCurrency: INR\nS.No | " + HEAD + "\n1 | Pump | 2 pcs | 50,000.00 | "
                                 "90,000.00\n\nSubtotal: 90,000.00\n", [("MISMATCH", "AUTHORIZED")])):
            c = card(text, "o-" + name)
            # ORIGINAL: [(x["status"], x["authorization"]["status"]) ...] == want. rules 1.17: 'Currency: INR' above the
            # labels is unresolved header context -> read through the counterfactual; the open-table copy is authoritative
            self.ok([(context_relation(x), "AUTHORIZED" if context_authorized(x) else x["authorization"]["status"])
                     for x in la(c)] == want, (name, la(c)))
            self.restricted(c, name)
            o = card(text.replace("TAX INVOICE\nCurrency: INR\n", "") + "TAX INVOICE\nCurrency: INR\n", "o-open-" + name)
            # ORIGINAL: [(x["status"], x["authorization"]["status"]) ...] == want (rules 1.19: authority withdrawn by the
            # registered item-text restriction alone; the numerical relation of `want` is kept)
            self.ok([line_reading(x) for x in la(o)] == [(r, "ITEM_TEXT_WITHDRAWN") for r, _ in want], ("open " + name, la(o)))


class E_SemanticRetention(Iso):
    def test_nine_material_units_stay_unresolved(self):
        for name, (text, needle) in NINE.items():
            c = card(text, "e-" + name)
            hits = [e for e in c["full_extraction"]["source_accounting"]["entries"]
                    if needle.lower() in str(e.get("excerpt", "")).lower()]
            self.ok(hits, name + ": source unit missing from the ledger")
            for e in hits:
                self.ok(e["materiality"] == "POTENTIALLY_MATERIAL_UNRESOLVED", "%s: %s" % (name, e["disposition"]))
                # ORIGINAL: u[1] in ("UNRESOLVED_MATERIAL",). rules 1.17: a row under unresolved header context is a
                # retained candidate -- each of its units INVOICE_ITEM_UNRESOLVED (still unresolved, still material)
                self.ok(any(u[1] in ("UNRESOLVED_MATERIAL", "INVOICE_ITEM_UNRESOLVED") for u in e.get("units") or []), "%s: %s" % (
                    name, e.get("units")))
                self.ok(not any(u[1].startswith("EXCLUDED_") for u in e.get("units") or []
                                if needle.lower() in u[2].lower()), name + ": excluded")
            self.ok(needle.lower() in json.dumps(c["invoice"]["item_coverage"]["unresolved_rows"]).lower(), name)
            self.ok(c["invoice"]["item_coverage"]["status"] != "COMPLETE", name)  # original assertion, unchanged
            self.ok(text in c["full_extraction"]["pages"][0]["text"], name + ": raw text")

    def test_occurrence_and_label_roles(self):
        c = card(NINE["same_segment_two_statements"][0], "e-occ")
        subs = [f for f in c["invoice"]["source_readings"] if f["key"] == "total.subtotal"]
        self.ok(len(subs) == 2, subs)
        late = [f for f in subs if "rebate" in f["raw_label"]]
        self.ok(late and late[0]["status"] == "REQUIRES_REVIEW" and "occurrence" in late[0]["basis"], late)
        self.ok(c["invoice"]["totals"]["subtotal"]["status"] == "SOURCE_EXACT", "the genuine subtotal is kept")
        p = card(NINE["partial_label"][0], "e-lab")
        lab = [f for f in p["invoice"]["source_readings"] if "rebate" in f["raw_label"]]
        self.ok(lab and lab[0]["semantic_status"] == "REVIEW" and lab[0]["status"] == "SOURCE_EXACT", lab)
        ev = gef.case_evidence([p], "e")
        self.ok(any("semantic:REVIEW" in f.provenance_chain for f in ev["facts"]
                    if f.source_record_id == lab[0]["fact_id"]), "GEF lost the role uncertainty")

    def test_supported_exclusions_still_hold(self):
        for line in ("GSTIN: 27AAAPL1234C1Z5", "Thank you for your business", "Page 1 of 2", "IFSC: HDFC0001234",
                     "Phone: +91 98765 43210", "Other charges: Nil"):
            c = card(inv(after=line + "\n"), "e-ok")
            e = [x for x in c["full_extraction"]["source_accounting"]["entries"] if x.get("excerpt") == line]
            self.ok(e and e[0]["materiality"] != "POTENTIALLY_MATERIAL_UNRESOLVED", (line, e and e[0]["disposition"]))

    def test_extraction_preserved(self):
        c = card(LAYOUTS["tax_components"], "e-ext")
        t = {k: (f["value"], f["status"]) for k, f in c["invoice"]["totals"].items()}
        for k, v in (("subtotal", "100.00"), ("cgst_total", "9.00"), ("sgst_total", "9.00"), ("total_tax", "18.00"),
                     ("grand_total", "118.00")):
            self.ok(t.get(k) and invoice.Decimal(t[k][0]) == invoice.Decimal(v) and t[k][1] == "SOURCE_EXACT", (k, t.get(k)))
        ln = c["invoice"]["lines"][0]["fields"]
        self.ok((ln["quantity"]["raw_text"], ln["rate"]["raw_text"], ln["amount"]["raw_text"]) == ("2 pcs", "50.00",
                                                                                                "100.00"), ln)
        # ORIGINAL: every field SOURCE_EXACT. rules 1.17: 'Currency: INR' above the labels is unresolved header context,
        # so the line is a CANDIDATE -- its values kept verbatim, physical status REQUIRES_REVIEW, semantics UNRESOLVED
        self.ok(c["invoice"]["lines"][0].get("candidate") and all(
            ln[k]["status"] == "REQUIRES_REVIEW" and ln[k]["semantic_status"] == "UNRESOLVED" for k in ("quantity", "rate", "amount")), ln)
        # supported control: the same table opening its page keeps SOURCE_EXACT
        ctl = card(HEAD + "\nBearing | 2 pcs | 50.00 | 100.00\n\nTAX INVOICE\nSubtotal: 100.00\n", "e-ext-open")
        cl = ctl["invoice"]["lines"][0]["fields"]
        self.ok(not ctl["invoice"]["lines"][0].get("candidate")
                and all(cl[k]["status"] == "SOURCE_EXACT" for k in ("quantity", "rate", "amount")), cl)


class F_Versions(Iso):
    def test_identity_moves(self):
        # ORIGINAL (rules 1.12): the rules 1.12 / invoice 1.13 / tables 1.11 pins; DOCINT-P1 (CSV intake, metadata-row header,
        # ISLA header / column aliases, GSTIN party candidates, source inventory) moves the cache identity again.
        self.ok(schemas.DOCINT_RULES_VERSION == "docint-rules-1.27")  # ORIGINAL: "docint-rules-1.16" (rules 1.17 version pin); rules 1.19 version pin, was "docint-rules-1.18"; rules 1.20 version pin, was "docint-rules-1.19"; P2.1 version pin, was "docint-rules-1.20"; P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.ok(invoice.PARSER_VERSION == "docint-invoice-1.21")  # ORIGINAL: "docint-invoice-1.17" (rules 1.17 version pin); rules 1.19 version pin, was "docint-invoice-1.19"; rules 1.20 version pin, was "docint-invoice-1.20"
        from backend.docint import accounting
        self.ok(accounting.ACCOUNTING_VERSION == "docint-accounting-2.7")
        self.ok(service._dep("x") != schemas.sha("x", schemas.DOCINT_SCHEMA_VERSION, "docint-rules-1.10"))


if __name__ == "__main__":
    from test_docint_canonical_accountability import CHECKS
    r = unittest.main(exit=False, verbosity=1).result
    print("checks: %d, tests: %d, failures: %d, errors: %d" % (CHECKS["n"], r.testsRun, len(r.failures), len(r.errors)))
    sys.exit(0 if r.wasSuccessful() else 1)
