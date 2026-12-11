"""DOCINT-1A/B/C canonical source accountability (rules 1.9), offline, synthetic, bounded.

The invariant: every available potentially material source region has an auditable disposition before a dependent
calculation may be AUTHORIZED, and equivalent material evidence produces equivalent accountability whether it is a
page-text line, an HTML table row or a native workbook grid row. Enforced by ONE shared contract
(`accounting.region_records` -> `accounting.scope_view` / `accounting.residue` -> invoice `_item_scope` /
`_stated_prerequisites` -> `_authorize`), read through the actual entry points (analysis.analyse_document -> card,
service.card_view, gef.case_evidence, chat.render_summary).
  A  text-only pending charge                         H  genuine duplicate rows, no double counting
  B  one-cell HTML pending charge                     I  explicit zero / nil component
  C  grid-only evidence without page-line references  J  supported non-material title / narrative
  D  partially consumed canonical row                 K  complete supported invoice arithmetic
  E  consumed text mirror with unresolved remainder   L  genuine supported arithmetic mismatch
  F  unresolved grid component blocks stated totals   M  line arithmetic survives unresolved document totals
  G  fully consumed canonical row
Source truth is written here from the source text. Run: venv\\Scripts\\python.exe tools\\test_docint_canonical_accountability.py
"""
import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools._docint_restricted import context_coverage, context_relation, context_authorized, context_scope_restricted, context_blockers  # noqa: E402  (rules 1.17 / 1.18)
from backend.docint import accounting, analysis, chat, gef, schemas, service  # noqa: E402

GOOD = ("PASS", "PASS_ROUNDED")
FINALS = ("SUM_OF_LINES", "GRAND_TOTAL", "PAYABLE_VS_COMPUTED")
CHECKS = {"n": 0}
RESTRICT = "DOCUMENT_WIDE_AUTHORITY_RESTRICTED"   # rules 1.11 (invoice.DOCUMENT_WIDE_RESTRICTION)


def inv(amount="60.00", sub="60.00", before="", after=""):
    return ("TAX INVOICE\nCurrency: INR\n" + before + "Description | Quantity | Rate per piece | Amount\n"
            "Bearing | 2 pcs | 30.00 | %s\n\nSubtotal: %s\nGrand Total: %s\nAmount Payable: %s\n" % (amount, sub, sub, sub)
            + after)


def doc(text, name, grid=None):
    """`grid`: rows of a native workbook sheet on its own logical page 2 (structured, with its page-text copy)."""
    d = dict(name=name + ".txt", sha256=hashlib.sha256((name + text + json.dumps(grid)).encode()).hexdigest(),
             modality="text", grids=[], abstained=[],
             pages=[dict(page=1, text=text, method="txt", sheet="", structured=False, ocr_required=False,
                         ocr_available=False)])
    if grid:
        cols = "ABCDEFGH"
        d["grids"] = [dict(kind="xlsx", page=2, sheet="S2", rows=[[("%s%d" % (cols[j], i + 1), v) for j, v in enumerate(r)]
                                                                 for i, r in enumerate(grid)])]
        d["pages"].append(dict(page=2, sheet="S2", method="xlsx", structured=True,
                               text="".join(" | ".join(v for v in r if v) + "\n" for r in grid)))
    return d


def html(*rows):
    return "<table>" + "".join("<tr>" + "".join("<td>%s</td>" % c for c in r) + "</tr>" for r in rows) + "</table>\n"


def card(text, name="c", grid=None):
    return analysis.analyse_document(doc(text, name, grid))


def dchecks(c):
    return [x for x in (c.get("invoice") or {}).get("checks", []) if x["scope"] == "document"]


def lchecks(c):
    return [x for x in (c.get("invoice") or {}).get("checks", []) if x["scope"].startswith("line")]


def entries(c, text):
    return [e for e in c["full_extraction"]["source_accounting"]["entries"] if text.lower() in str(e.get("excerpt", "")).lower()]


class Base(unittest.TestCase):
    def ok(self, cond, msg=""):
        CHECKS["n"] += 1
        self.assertTrue(cond, msg)

    def no_authority(self, c, why, checks=FINALS + ("STATED_TOTAL_COMPONENTS",)):
        for x in dchecks(c):
            if x["check"] in checks:
                self.ok(x["status"] not in GOOD + ("MISMATCH",), "%s: %s %s" % (why, x["check"], x["status"]))
                self.ok(x["authorization"]["status"] not in ("AUTHORIZED", "NOT_APPLICABLE"),
                        "%s: %s %s" % (why, x["check"], x["authorization"]["status"]))

    def withheld_as(self, x, relation, why):
        """Rules 1.11 (extraction-first, W3): ONE document-scope check the ORIGINAL contract expected to be `relation`
        (PASS / PASS_ROUNDED / MISMATCH) under AUTHORIZED. Restricted contract: the check is withheld by the
        document-wide restriction ALONE (no other blocker: every original prerequisite still holds) and the same
        computation is retained as its unverified diagnostic, with the original relation and an underlying
        AUTHORIZED scope. This is NOT the original requirement passing: the authority is withdrawn."""
        rel = relation if isinstance(relation, tuple) else (relation,)
        h = ((x or {}).get("diagnostic") or {}).get("header_context") or {}
        if h.get("withheld"):
            # rules 1.17: rows under unresolved header context are candidates (coverage PARTIAL for that reason only).
            # rules 1.18 (counterfactual removal): NO hypothetical gate exists. The CURRENT check is withheld; its
            # current blockers, less the codes header context alone explains (`context_blockers`), are exactly the
            # 1.11 contract's; the numerical relation is its own UNVERIFIED_DIAGNOSTIC. WITHDRAWN: the original
            # `underlying_authorization == AUTHORIZED` (a predicted authority after confirmation is not a P1 output).
            d = x.get("diagnostic") or {}
            self.ok("if_confirmed" not in h and h.get("status") == "UNRESOLVED", "%s: %s" % (why, h))
            self.ok(x["status"] == "NOT_CHECKABLE" and x["authorization"]["status"] == "UNRESOLVED"
                    and RESTRICT in x["authorization"]["blockers"], "%s: %s" % (why, x["authorization"]))
            self.ok(context_blockers(x) == [RESTRICT] and d.get("kind") == "UNVERIFIED_DIAGNOSTIC"
                    and d.get("computed_relation") in rel, "%s: current %s %s" % (why, x["authorization"], d))
            return
        self.ok(x is not None and x["status"] == "NOT_CHECKABLE" and x["authorization"]["status"] == "UNRESOLVED"
                and x["authorization"]["blockers"] == [RESTRICT], "%s: %s" % (why, x and (
                    x["check"], x["status"], x["authorization"])))
        d = (x or {}).get("diagnostic") or {}
        self.ok(d.get("computed_relation") in rel and d.get("underlying_authorization") == "AUTHORIZED",
                "%s: diagnostic %s" % (why, d))

    def supported(self, c, why):
        # ORIGINAL (rules <= 1.10): every FINALS check PASS / PASS_ROUNDED and AUTHORIZED, coverage COMPLETE:
        #   got = {x["check"]: (x["status"], x["authorization"]["status"]) for x in dchecks(c)}
        #   for k in FINALS:
        #       self.ok(got.get(k, ("", ""))[0] in GOOD and got[k][1] == "AUTHORIZED", ...)
        # Rules 1.11 (W3, document-wide authority restricted): the same computation still reaches PASS, only as an
        # unverified diagnostic over an otherwise-AUTHORIZED scope; the checks themselves are withheld.
        got = {x["check"]: x for x in dchecks(c)}
        for k in FINALS:
            self.withheld_as(got.get(k), GOOD, "%s: %s" % (why, k))
        self.ok(context_coverage(c["invoice"]) == "COMPLETE", why)  # ORIGINAL: item_coverage status (rules 1.17)

    def consumers_agree(self, c, why):
        """The corrected authority reaches the compact card, GEF and chat unchanged (never upgraded)."""
        auth = {(x["check"], x.get("check_id")): x["status"] for x in dchecks(c)}
        for x in (service.card_view(c).get("invoice") or {}).get("checks", []):
            if x.get("scope") == "document" and x["status"] in GOOD:
                self.ok(auth.get((x["check"], x.get("check_id")), "") in GOOD, why + ": compact upgraded " + x["check"])
        text = chat.render_summary(dict(cards=[c], classification_counts={}))
        if not any(x["status"] in GOOD for x in dchecks(c) if x["check"] in FINALS):
            self.ok("Grand total" not in text or "PASS" not in text.split("Grand total")[-1][:40], why + ": chat")
        ev = gef.case_evidence([c], "accountability")
        src = {f["ref"]["source_hash"] for f in c["facts"]}
        self.ok(all(f.source_hash in src for f in ev["facts"]), why + ": GEF source identity")

    def unresolved_once(self, c, needle, why):
        """The region is UNRESOLVED in the ledger exactly once (its canonical record), never dropped, never twice."""
        hits = [e for e in entries(c, needle) if e["materiality"] == "POTENTIALLY_MATERIAL_UNRESOLVED"]
        self.ok(len(hits) == 1, "%s: %d unresolved ledger records for %r" % (why, len(hits), needle))
        rows = json.dumps(c["invoice"]["item_coverage"]["unresolved_rows"])
        self.ok(needle.lower() in rows.lower(), why + ": not in unresolved item scope")


PENDING = "Other charges pending"


class A_TextPending(Base):
    def test_text_pending_charge(self):
        c = card(inv(after=PENDING + "\n"), "a")
        self.no_authority(c, "A")
        self.unresolved_once(c, PENDING, "A")
        e = entries(c, PENDING)[0]
        self.ok(e["structural"] == "OPEN_COMPONENT_LINE", e)
        self.consumers_agree(c, "A")

    def test_examples_and_bounded_rule(self):
        for s in ("Freight pending", "Discount to be confirmed", "Other charges applicable", "Round-off awaited",
                  "Additional handling charges as agreed"):
            self.ok(accounting.open_component(s), s)
            self.no_authority(card(inv(after=s + "\n"), "a-" + s), s)
        for s in ("TAX INVOICE", "Terms and conditions apply", "Thank you for your business", "Freight: Not applicable",
                  "Subject to Mumbai jurisdiction", "Additional information",
                  "The rate applicable to the insured property shall be the rate shown in the schedule attached hereto"):
            self.ok(not accounting.open_component(s), s)


class B_HtmlOneCell(Base):
    def test_one_cell_html_pending(self):
        c = card(inv(after=html([PENDING])), "b")
        self.no_authority(c, "B")
        self.unresolved_once(c, PENDING, "B")
        self.consumers_agree(c, "B")


class C_GridOnly(Base):
    def test_html_grid_without_item_table(self):
        c = card("TAX INVOICE\nCurrency: INR\n" + html(["Other charges", "pending"], ["Freight", "TBD"])
                 + "Subtotal: 60.00\nGrand Total: 60.00\nAmount Payable: 60.00\n", "c1")
        self.ok(c["invoice"]["item_coverage"]["status"] != "NOT_APPLICABLE", c["invoice"]["item_coverage"]["status"])
        self.no_authority(c, "C html")
        self.ok(c["invoice"]["calculation_authorization"]["DOCUMENT_SUBTOTAL"]["status"] != "AUTHORIZED", "C subtotal scope")
        self.unresolved_once(c, "Freight", "C html")

    def test_native_grid_without_item_table(self):
        c = card("TAX INVOICE\nCurrency: INR\nSubtotal: 60.00\nGrand Total: 60.00\nAmount Payable: 60.00\n", "c2",
                 grid=[["Other charges", "pending"], ["Freight", "TBD"]])
        self.ok(c["invoice"]["item_coverage"]["status"] != "NOT_APPLICABLE", "C native")
        self.no_authority(c, "C native")
        self.unresolved_once(c, "Freight", "C native")

    def test_no_material_grid_stays_not_applicable(self):
        c = card("TAX INVOICE\nCurrency: INR\nSubtotal: 60.00\nGrand Total: 60.00\nAmount Payable: 60.00\n", "c3",
                 grid=[["Thank you for your business"]])
        self.ok(c["invoice"]["item_coverage"]["status"] == "NOT_APPLICABLE", "C control")
        # ORIGINAL: self.ok(any(x["check"] == "GRAND_TOTAL" and x["status"] in GOOD for x in dchecks(c)), "C control")
        # Rules 1.11 (W3): the printed final is withheld; its computation is kept as an unverified diagnostic.
        gt = [x for x in dchecks(c) if x["check"] == "GRAND_TOTAL"]
        self.ok(gt, "C control")
        for x in gt:
            self.withheld_as(x, GOOD, "C control")


class D_PartialConsumption(Base):
    def test_partially_consumed_text_line(self):
        c = card(inv(after="Notes: Subtotal: 60.00 | " + PENDING + "\n").replace("Subtotal: 60.00\n", ""), "d1")
        self.no_authority(c, "D text")

    def test_partially_consumed_grid_row(self):
        c = card(inv(), "d2", grid=[["Subtotal: 60.00", PENDING], ["Terms and conditions apply", ""]])
        self.no_authority(c, "D grid")
        disp = c["invoice"]["item_coverage"]["scope_dispositions"]
        self.ok(disp.get("2:s1#1:0", [""])[0] == "UNRESOLVED_MATERIAL", disp)
        self.ok("open financial component" in disp["2:s1#1:0"][1], disp["2:s1#1:0"])


class E_MirrorRemainder(Base):
    def test_mirror_consumed_partially_is_one_blocker(self):
        c = card(inv(), "e", grid=[["Subtotal: 60.00", PENDING], ["Terms and conditions apply", ""]])
        disp = c["invoice"]["item_coverage"]["scope_dispositions"]
        # ORIGINAL (rules 1.9): the copy "SUMMARY_READING_PARTIAL"; the narrative cell "EXCLUDED_TEXT_CELL". Rules 1.10
        # (disposition codes only; same truth): the copy is a representation decided on its canonical row, its
        # reading transferred cell for cell; 'Terms and conditions apply' is positively recognised furniture.
        self.ok(disp.get("2:1:0", [""])[0] == "MIRROR_OF_GRID_ROW", disp.get("2:1:0"))           # the copy
        self.ok(disp.get("2:s1#2:0", [""])[0] == "EXCLUDED_FURNITURE", disp.get("2:s1#2:0"))     # narrative cell
        units = c["invoice"]["item_coverage"]["unit_dispositions"].get("2:s1#1:0", [])
        self.ok([u[1] for u in units] == ["SUMMARY_READING", "UNRESOLVED_MATERIAL"], units)    # exact cells
        rows = c["invoice"]["item_coverage"]["unresolved_rows"]
        self.ok(len([r for r in rows if PENDING in r["text"]]) == 1, rows)                      # once, canonical row
        led = [e for e in c["full_extraction"]["source_accounting"]["entries"] if e["ref"]["table_id"] == "s1"
               and e["ref"]["row"] == 1]
        self.ok(led and led[0]["disposition"] == "INVOICE_SCOPE_UNRESOLVED", led)
        self.ok(all(c["full_extraction"]["source_accounting"]["invariants"].values()), "ledger invariants")
        self.consumers_agree(c, "E")


class F_StatedComponents(Base):
    def test_grid_component_blocks_stated_identity(self):
        rows = html(["Other charges", "pending"], ["Freight", "TBD"])
        for where, text in (("before", inv(amount="", before=rows)), ("after", inv(amount="", after=rows))):
            c = card(text, "f-" + where)
            st = [x for x in dchecks(c) if x["check"] == "STATED_TOTAL_COMPONENTS"]
            self.ok(st, where)
            for x in st:
                self.ok(x["status"] == "NOT_CHECKABLE" and x["authorization"]["status"] == "UNRESOLVED", (where, x["status"]))
                refs = [r for ev in x["authorization"]["evidence"] for r in ev["refs"]]
                self.ok(any(r.get("table_id") and r.get("row") for r in refs), (where, refs))

    def test_complete_stated_identity_survives(self):
        c = card(inv(amount=""), "f-ok")
        st = [x for x in dchecks(c) if x["check"] == "STATED_TOTAL_COMPONENTS"]
        # ORIGINAL: self.ok(st and all(x["status"] in GOOD and x["authorization"]["status"] == "AUTHORIZED" for x in st), st)
        # Rules 1.11 (W3): STATED_TOTAL is a restricted document-wide scope; its positive completeness still holds
        # underneath (diagnostic relation PASS, underlying AUTHORIZED).
        self.ok(st, st)
        for x in st:
            self.withheld_as(x, GOOD, "F stated")


class G_FullyConsumed(Base):
    def test_fully_consumed_grid_row(self):
        c = card(inv(), "g", grid=[["Subtotal: 60.00"], ["Terms and conditions apply", ""]])
        self.supported(c, "G")
        disp = c["invoice"]["item_coverage"]["scope_dispositions"]
        self.ok(disp.get("2:s1#1:0", [""])[0] == "SUMMARY_READING", disp.get("2:s1#1:0"))


class H_Duplicates(Base):
    def test_identical_rows_counted_once_each(self):
        c = card(inv(), "h", grid=[["Freight", "TBD"], ["Freight", "TBD"]])
        self.no_authority(c, "H")
        rows = [r for r in c["invoice"]["item_coverage"]["unresolved_rows"] if "Freight" in r["text"]]
        self.ok(len(rows) == 2 and {r["row"] for r in rows} == {1, 2}, rows)     # two source rows, two records
        copies = [e for e in entries(c, "Freight") if e["ref"]["line"] is not None]
        self.ok(len(copies) == 2 and all(e["structural"] == "GRID_ROW_MIRROR" and e["materiality"] == "NOT_MATERIAL"
                                         for e in copies), copies)               # copies are never a 2nd blocker
        self.ok({json.dumps(e["mirror_of"], sort_keys=True) for e in copies} ==
                {json.dumps(dict(table_id="s1", row=r), sort_keys=True) for r in (1, 2)}, copies)


class I_ExplicitZero(Base):
    def test_explicit_zero_and_nil(self):
        c = card(inv().replace("Grand Total", "Round off: 0.00\nGrand Total"), "i0")
        self.supported(c, "I zero")
        for name, extra, grid in (("i1", "Other charges: Nil\n", None), ("i2", html(["Other charges", "Nil"]), None),
                                  ("i3", "", [["Other charges", "Not applicable"]])):
            c = card(inv(after=extra), name, grid)
            self.supported(c, name)
            self.ok(any(v[0] == "EXCLUDED_EXPLICIT_NIL" for v in c["invoice"]["item_coverage"]["scope_dispositions"].values()),
                    name)


class J_NonMaterial(Base):
    def test_title_and_narrative_excluded_in_every_representation(self):
        for name, extra, grid in (("j1", "Thank you for your business\nSubject to Mumbai jurisdiction\n", None),
                                  ("j2", html(["Thank you for your business"]), None),
                                  ("j3", "", [["Thank you for your business"]])):
            c = card(inv(after=extra), name, grid)
            self.supported(c, name)
            for v in c["invoice"]["item_coverage"]["scope_dispositions"].values():
                if v[0].startswith("EXCLUDED_"):
                    self.ok(v[1], (name, v))


class K_Supported(Base):
    def test_complete_supported_arithmetic(self):
        c = card(inv(), "k")
        self.supported(c, "K")
        self.ok(all(context_relation(x) in GOOD for x in lchecks(c)), "K lines")  # ORIGINAL: status / authorization (rules 1.17 header-context reading)
        self.consumers_agree(c, "K")


class L_Mismatch(Base):
    def test_supported_mismatch_kept(self):
        c = card(inv(sub="70.00"), "l")
        s = [x for x in dchecks(c) if x["check"] == "SUM_OF_LINES"]
        # ORIGINAL: self.ok(s and s[0]["status"] == "MISMATCH" and s[0]["authorization"]["status"] == "AUTHORIZED", s)
        # Rules 1.11 (W3): the document-wide discrepancy is not authoritative; it stays visible as a diagnostic.
        self.ok(s, s)
        self.withheld_as(s[0], "MISMATCH", "L")


class M_LineSurvives(Base):
    def test_line_arithmetic_with_unresolved_totals(self):
        for name, extra, grid in (("m1", PENDING + "\n", None), ("m2", html([PENDING]), None), ("m3", "", [[PENDING]])):
            c = card(inv(after=extra), name, grid)
            self.no_authority(c, name)
            la = [x for x in lchecks(c) if x["check"] == "LINE_AMOUNT"]
            self.ok(la and context_relation(la[0]) in GOOD and context_authorized(la[0]), (name, la))  # ORIGINAL: status / authorization (rules 1.17 header-context reading)
            self.ok(c["invoice"]["item_coverage"]["interpreted_lines_sum"]["scope"] == "PARTIAL_ITEM_SET", name)


class N_RepresentationIndependence(Base):
    def test_equivalent_evidence_equivalent_authority(self):
        sig = []
        for name, extra, grid in (("n1", PENDING + "\n", None), ("n2", html([PENDING]), None), ("n3", "", [[PENDING]])):
            c = card(inv(after=extra), name, grid)
            sig.append(sorted((x["check"], x["status"], x["authorization"]["status"]) for x in dchecks(c)))
            self.unresolved_once(c, PENDING, name)
        self.ok(sig[0] == sig[1] == sig[2], sig)

    def test_cache_identity_moved(self):
        # ORIGINAL (rules 1.9): "docint-rules-1.9" / "docint-accounting-2.4". Rules 1.10 (exact source-unit authority)
        # moves the cache identity: a 1.9 card may hold authority the per-unit accounting withdraws.
        # ORIGINAL (rules 1.10): "docint-rules-1.10" / "docint-accounting-2.5". Rules 1.11 (extraction-first
        # isolation) moves it again: a 1.10 card may hold document-wide authority the restriction withdraws.
        # ORIGINAL (rules 1.12): the rules 1.12 / invoice 1.13 / tables 1.11 pins; DOCINT-P1 (CSV intake, metadata-row header,
        # ISLA header / column aliases, GSTIN party candidates, source inventory) moves the cache identity again.
        self.ok(schemas.DOCINT_RULES_VERSION == "docint-rules-1.27", schemas.DOCINT_RULES_VERSION)  # ORIGINAL: "docint-rules-1.16" (rules 1.17 version pin); rules 1.19 version pin, was "docint-rules-1.18"; rules 1.20 version pin, was "docint-rules-1.19"; P2.1 version pin, was "docint-rules-1.20"; P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.ok(accounting.ACCOUNTING_VERSION == "docint-accounting-2.7", accounting.ACCOUNTING_VERSION)


if __name__ == "__main__":
    r = unittest.main(exit=False, verbosity=1).result
    print("checks: %d" % CHECKS["n"])
    sys.exit(0 if r.wasSuccessful() else 1)
