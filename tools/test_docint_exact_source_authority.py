"""DOCINT-1A/B/C exact source-unit authority (rules 1.10), offline, synthetic, bounded.

The invariant: an extracted fact consumes ONLY the exact source units (a table cell, a delimited segment of a line)
supporting it; every other unit in a calculation scope is excluded only on a positive reason, else UNRESOLVED, and a
dependent document-wide calculation is never AUTHORIZED over an unresolved unit. Read through the actual entry points
(analysis.analyse_document -> card -> service.card_view / gef.case_evidence / chat.render_summary).

  A long unresolved freight statement            J partially accounted workbook row
  B unrecognised potentially material adjustment K exact mirror correspondence
  C supported unrelated narrative                L unproved mirror correspondence
  D two identical printed amounts, two fields    M identical legitimate independent source rows
  E numeric substring inside another value       N grid-only document
  F unmapped populated column in an item row     O explicit zero and explicit nil
  G pending charge beside supported items        P supported complete invoice
  H pending freight beside a tax reading         Q genuine supported arithmetic mismatch
  I fully accounted native workbook row          R line check survives unresolved document totals
Source truth is written here from the source text. Run: venv\\Scripts\\python.exe tools\\test_docint_exact_source_authority.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from backend.docint import accounting, analysis  # noqa: E402
from tools._docint_restricted import context_authorized, context_coverage, context_relation, context_scope_restricted  # noqa: E402  (rules 1.17)
from test_docint_canonical_accountability import (Base, CHECKS, FINALS, GOOD, card, dchecks, doc, html,  # noqa: E402
                                                  inv, lchecks)

LONG = "Other charges for delivery of the goods to the destination are pending confirmation"
HEAD4 = "Description | Quantity | Rate per piece | Amount"


def units(c):
    """{region key: [(unit id, disposition)]} from the item-set scope."""
    return {k: [(u[0], u[1]) for u in v] for k, v in c["invoice"]["item_coverage"]["unit_dispositions"].items()}


def unit_of(c, text):
    """(region key, unit id, disposition, reason) of every unit whose ledger excerpt holds `text`."""
    out = []
    for e in c["full_extraction"]["source_accounting"]["entries"]:
        for u in e.get("units") or []:
            out.append((e["ref"], u[0], u[1], u[2]))
    return [x for x in out if text.lower() in x[3].lower() or text.lower() in x[1].lower()]


def html_inv(extra_head="", extra_cell="", after=""):
    head = ["Description", "Quantity", "Rate per piece", "Amount"] + ([extra_head] if extra_head else [])
    row = ["Bearing", "2 pcs", "30.00", "60.00"] + ([extra_cell] if extra_head else [])
    return ("TAX INVOICE\nCurrency: INR\n" + html(head, row)
            + "\nSubtotal: 60.00\nGrand Total: 60.00\nAmount Payable: 60.00\n" + after)


class X(Base):
    def unresolved_unit(self, c, needle, why):
        hits = [e for e in c["full_extraction"]["source_accounting"]["entries"]
                for u in e.get("units") or [] if u[1] == "UNRESOLVED_MATERIAL" and needle.lower() in u[2].lower()]
        self.ok(hits, "%s: no UNRESOLVED unit carries %r" % (why, needle))

    def line_pass(self, c, why):
        lc = [x for x in lchecks(c) if x["check"] == "LINE_AMOUNT"]
        self.ok(lc and all(context_relation(x) in GOOD and context_authorized(x) for x in lc),  # ORIGINAL: status / authorization (rules 1.17 header-context reading)
                "%s: independent line arithmetic lost %s" % (why, [(x["check"], x["status"]) for x in lc]))


class A_LongFreight(X):
    def test_text_html_native(self):
        for tag, c in (("text", card(inv(after=LONG + "\n"), "xa-t")),
                       ("html", card(inv(after=html([LONG])), "xa-h")),
                       ("native", card(inv(), "xa-n", grid=[[LONG], ["Terms and conditions apply"]]))):
            self.no_authority(c, "A/" + tag)
            self.unresolved_unit(c, "Other charges for delivery", "A/" + tag)
            self.line_pass(c, "A/" + tag)
            self.consumers_agree(c, "A/" + tag)
        # no word limit decides materiality inside a calculation scope
        self.ok(accounting.names_open_component(LONG) and not accounting.open_component(LONG), "A: unbounded rule")


class B_UnrecognisedAdjustment(X):
    def test_unfamiliar_financial_text_abstains(self):
        for s in ("Rebate awaits agreement", "Freight remains undecided", "Demurrage to follow"):
            c = card(inv(after=s + "\n"), "xb-" + s)
            self.no_authority(c, "B/" + s)
            self.ok(any(s in r["text"] for r in c["invoice"]["item_coverage"]["unresolved_rows"]), "B/" + s)
        # a LEVY is tax wording: its statement blocks the tax / final scopes, the item set is independent of it
        c = card(inv(after="Supplementary levy to follow\n"), "xb-levy")
        self.no_authority(c, "B/levy", checks=("GRAND_TOTAL", "PAYABLE_VS_COMPUTED"))


class C_SupportedNarrative(X):
    def test_positive_exclusions_keep_authority(self):
        tail = ("Thank you for your business\nTerms and conditions apply\nSubject to Mumbai jurisdiction\n"
                "Bank: State Bank, A/c No: 33114455, IFSC: SBIN0001122\nAuthorised Signatory\n"
                "We declare that this invoice shows the actual price of the goods described and that all particulars "
                "are true and correct\nRupees Sixty Only\n")
        c = card(inv(before="Larkspur Fittings\nPlot 7, Industrial Estate\n", after=tail), "xc")
        # ORIGINAL (rules 1.10): self.supported(c, "C") and
        #   self.ok({"EXCLUDED_FURNITURE", "EXCLUDED_IDENTITY_REGION"} <= disp, disp)
        # Rules 1.11 (W4 / W5): position above the item table never proves non-materiality, and a metadata label never
        # proves a free-text value ('Bank: State Bank, A/c No: ..., IFSC: ...' is several values in one unit): the two
        # party lines and the combined bank line are UNRESOLVED; every POSITIVE exclusion below is kept.
        disp = {u[1] for v in c["invoice"]["item_coverage"]["unit_dispositions"].values() for u in v}
        self.ok("EXCLUDED_FURNITURE" in disp and "EXCLUDED_IDENTITY_REGION" not in disp, disp)
        for needle in ("Larkspur Fittings", "Plot 7, Industrial Estate", "Bank: State Bank"):
            self.unresolved_unit(c, needle, "C/" + needle)
        for needle in ("Thank you", "Terms and conditions", "Mumbai jurisdiction", "Authorised Signatory",
                       "We declare", "Rupees Sixty Only"):
            e = [x for x in c["full_extraction"]["source_accounting"]["entries"] if needle in str(x.get("excerpt"))]
            self.ok(e and all(u[1].startswith("EXCLUDED_") for x in e for u in x.get("units") or []), (needle, e))
        self.no_authority(c, "C")
        self.line_pass(c, "C")
        self.consumers_agree(c, "C")

    def test_narrative_after_financial_evidence_is_not_proved_irrelevant(self):
        # W1: unfamiliar text after the first financial evidence is UNRESOLVED (no vocabulary decides irrelevance)
        c = card(inv(after="Goods dispatched by road; inspection on arrival.\n"), "xc-w1")
        self.no_authority(c, "C/W1")
        self.line_pass(c, "C/W1")
        # ORIGINAL (rules 1.10): the same text above the item set (identity region) is excluded:
        #   self.supported(c, "C/identity")
        # Rules 1.11 (W4): position never excludes -- the same text above the item set is UNRESOLVED too.
        c = card(inv(before="Goods dispatched by road; inspection on arrival.\n"), "xc-id")
        self.no_authority(c, "C/identity")
        self.line_pass(c, "C/identity")
        self.unresolved_unit(c, "Goods dispatched by road", "C/identity")

    def test_component_word_is_never_furniture(self):
        for s in ("Terms: freight to pay", "Bank charges"):
            self.no_authority(card(inv(after=s + "\n"), "xc-" + s), "C/" + s)


class D_EqualAmounts(X):
    def test_two_equal_amounts_two_fields(self):
        c = card(inv(after="Subtotal: 60.00 | Unmapped adjustment: 60.00\n"), "xd")
        self.no_authority(c, "D")
        rec = dict(units=[dict(id="seg:0", character_start=0, text="Subtotal: 60.00"),
                          dict(id="seg:1", character_start=18, text="Unmapped adjustment: 60.00")],
                   full="Subtotal: 60.00 | Unmapped adjustment: 60.00")
        from backend.docint import invoice
        claim = dict(kind="figure", raw_text="60.00", label_ok=invoice._label_ok)
        # the reader's own figure is the LAST 60.00 (behind 'Unmapped adjustment'): its label is not the reading's ->
        # nothing consumed; never the first segment by string match
        self.ok(accounting.claim_units(rec, claim) == [], accounting.claim_units(rec, claim))
        self.ok(accounting.claim_units(dict(rec, units=rec["units"][:1], full="Subtotal: 60.00"), claim) == [0])


class E_NumericSubstring(X):
    def test_substring_never_matches(self):
        c = card(inv(after="Subtotal: 60.00 | Unmapped adjustment: 160.00\n"), "xe")
        self.no_authority(c, "E")
        from backend.docint import invoice
        rec = dict(units=[dict(id="seg:0", character_start=0, text="Ref 160.00")],
                   full="Ref 160.00")
        self.ok(accounting.claim_units(rec, dict(kind="figure", raw_text="60.00", label_ok=invoice._label_ok)) == [])


class F_UnmappedColumn(X):
    def test_text_and_html(self):
        txt = inv().replace("Rate per piece | Amount", "Rate per piece | Amount | Supplement").replace(
            "30.00 | 60.00", "30.00 | 60.00 | Other charges pending")
        for tag, c in (("text", card(txt, "xf-t")),
                       ("html", card(html_inv("Supplement", "Other charges pending"), "xf-h")),
                       ("money", card(inv().replace("Rate per piece | Amount", "Rate per piece | Amount | Supplement")
                                      .replace("30.00 | 60.00", "30.00 | 60.00 | 7.00"), "xf-m"))):
            self.no_authority(c, "F/" + tag)
            # ORIGINAL (rules 1.10): self.line_pass(c, "F/" + tag)
            # Rules 1.11 (W6): an unresolved unit of the line's OWN row could change the line's relationship -- the
            # local check is withheld (LINE_SOURCE_UNRESOLVED), its computation kept as a diagnostic.
            la = [x for x in lchecks(c) if x["check"] == "LINE_AMOUNT"]
            self.ok(la and all(x["status"] == "NOT_CHECKABLE" and x["authorization"]["blockers"] ==
                               ["LINE_SOURCE_UNRESOLVED", "LINE_ARITHMETIC_AUTHORITY_RESTRICTED"] and x["diagnostic"]["computed_relation"] == "PASS"
                               for x in la), (tag, la))
            row = [v for v in units(c).values() if any(d == "ITEM_TABLE_ROW" for _, d in v)]
            if c["invoice"]["lines"] and c["invoice"]["lines"][0].get("candidate"):
                # rules 1.17: 'Currency: INR' above the labels is unresolved header context -> the row is a retained
                # CANDIDATE: every populated unit (the unmapped one included) stays unresolved, none consumed.
                # ORIGINAL: 1 UNRESOLVED_MATERIAL + 4 ITEM_TABLE_ROW units
                cand = [v for v in units(c).values() if any(d == "INVOICE_ITEM_UNRESOLVED" for _, d in v)]
                self.ok(not row and cand and [d for _, d in cand[0]] == ["INVOICE_ITEM_UNRESOLVED"] * 5, (tag, cand))
                continue
            self.ok(row and [d for _, d in row[0]].count("UNRESOLVED_MATERIAL") == 1
                    and [d for _, d in row[0]].count("ITEM_TABLE_ROW") == 4, (tag, row))


class G_PendingBesideItems(X):
    def test_pending_charge_line(self):
        c = card(inv(after="Other charges pending\n"), "xg")
        self.no_authority(c, "G")
        self.line_pass(c, "G")


class H_TaxScope(X):
    def test_tax_reading_consumes_only_its_own_segment(self):
        for tag, text in (("text", inv(after="GST extra | Freight pending\n")),
                          ("long", inv(after="GST extra | " + LONG + "\n")),
                          ("html", inv(after=html(["GST extra", "Freight pending"])))):
            c = card(text, "xh-" + tag)
            self.no_authority(c, "H/" + tag)     # SUM_OF_LINES included: the charge's place is not established
            self.line_pass(c, "H/" + tag)
        c = card(inv(after="GST extra | Freight pending\n"), "xh-u")
        segs = [v for k, v in units(c).items() if len(v) == 2]
        self.ok(segs and [d for _, d in segs[0]] == ["SUMMARY_READING", "UNRESOLVED_MATERIAL"], segs)

    def test_tax_alone_keeps_subtotal(self):
        c = card(inv(after="GST extra\n"), "xh-ctl")
        got = {x["check"]: (x["status"], x["authorization"]["status"]) for x in dchecks(c)}
        # ORIGINAL (rules 1.10): self.ok(got["SUM_OF_LINES"] == ("PASS", "AUTHORIZED"), got)
        # Rules 1.11 (W3): the subtotal stays independent of the open tax underneath, but is not authoritative.
        self.withheld_as(next(x for x in dchecks(c) if x["check"] == "SUM_OF_LINES"), "PASS", "H/ctl")
        self.ok(got["GRAND_TOTAL"][0] == "NOT_CHECKABLE", got)


class I_K_NativeRows(X):
    def test_fully_accounted_row_and_exact_transfer(self):
        c = card(inv(), "xi", grid=[["Subtotal: 60.00", "Thank you"], ["Terms and conditions apply", ""]])
        self.supported(c, "I")
        cov = c["invoice"]["item_coverage"]
        self.ok([d for _, d in units(c)["2:s1#1:0"]] == ["SUMMARY_READING", "EXCLUDED_FURNITURE"], units(c))
        self.ok("transferred cell for cell" in cov["scope_dispositions"]["2:s1#1:0"][1], cov["scope_dispositions"])

    def test_J_partially_accounted_row(self):
        c = card(inv(), "xj", grid=[["Subtotal: 60.00", "Freight TBD"], ["Terms and conditions apply", ""]])
        self.no_authority(c, "J")
        self.ok([d for _, d in units(c)["2:s1#1:0"]] == ["SUMMARY_READING", "UNRESOLVED_MATERIAL"], units(c))


class L_UnprovedMirror(X):
    def test_copy_that_does_not_correspond_transfers_nothing(self):
        d = doc(inv(), "xl", grid=[["Subtotal: 60.00", "Freight TBD"], ["Terms and conditions apply", ""]])
        d["pages"][1]["text"] = "Subtotal: 60.00 Freight TBD\nTerms and conditions apply\n"   # glued: no cell boundary
        c = analysis.analyse_document(d)
        self.no_authority(c, "L")
        row = units(c).get("2:s1#1:0", [])
        self.ok(row and all(dd == "UNRESOLVED_MATERIAL" for _, dd in row), row)


class M_IdenticalRows(X):
    def test_identical_rows_stay_two(self):
        c = card(inv(), "xm", grid=[["Freight", "TBD"], ["Freight", "TBD"]])
        self.no_authority(c, "M")
        rows = [k for k in units(c) if k.startswith("2:s1#")]
        self.ok(len(rows) == 2 and all(units(c)[k][0][1] == "UNRESOLVED_MATERIAL" for k in rows), units(c))

    def test_identical_item_rows_both_consumed(self):
        text = ("TAX INVOICE\nCurrency: INR\n" + HEAD4 + "\nBearing | 2 pcs | 30.00 | 60.00\n"
                "Bearing | 2 pcs | 30.00 | 60.00\n\nSubtotal: 120.00\nGrand Total: 120.00\nAmount Payable: 120.00\n")
        c = card(text, "xm2")
        self.supported(c, "M2")
        self.ok(len(c["invoice"]["lines"]) == 2)


class N_GridOnly(X):
    def test_grid_only_pending_and_no_material(self):
        c = card(inv(), "xn", grid=[["Freight", "TBD"], ["Thank you", ""]])
        self.no_authority(c, "N")
        d = doc("TAX INVOICE\n", "xn2", grid=[["Thank you"], ["Terms and conditions apply"]])
        c = analysis.analyse_document(d)
        cov = (c.get("invoice") or {}).get("item_coverage") or {}
        self.ok(cov.get("status", "NOT_APPLICABLE") in ("NOT_APPLICABLE",), cov.get("status"))


class O_ZeroNil(X):
    def test_nil_and_zero(self):
        c = card(inv(after="Other charges: Nil\n"), "xo-nil")
        self.supported(c, "O/nil")
        self.ok(any(u[1] == "EXCLUDED_EXPLICIT_NIL" for v in c["invoice"]["item_coverage"]["unit_dispositions"].values()
                    for u in v))
        c = card(inv(after="Other charges | Nil\n"), "xo-nil2")
        self.supported(c, "O/nil-cells")
        c = card(inv(after="Other charges: 0.00\n"), "xo-zero")
        # ORIGINAL (rules 1.10): got["SUM_OF_LINES"] == ("PASS", "AUTHORIZED")   # finals: conservative abstention
        # Rules 1.11 (W3): withheld; the subtotal computation is kept as a diagnostic.
        self.withheld_as(next(x for x in dchecks(c) if x["check"] == "SUM_OF_LINES"), "PASS", "O/zero")


class PQR_Controls(X):
    def test_P_supported_complete(self):
        c = card(inv(), "xp")
        self.supported(c, "P")
        self.consumers_agree(c, "P")

    def test_Q_supported_mismatch(self):
        c = card(inv(sub="70.00"), "xq")
        # ORIGINAL (rules 1.10): got["SUM_OF_LINES"] == ("MISMATCH", "AUTHORIZED")
        # Rules 1.11 (W3): the document-wide discrepancy is a diagnostic, never an authoritative MISMATCH.
        self.withheld_as(next(x for x in dchecks(c) if x["check"] == "SUM_OF_LINES"), "MISMATCH", "Q")

    def test_R_line_survives(self):
        c = card(inv(after=LONG + "\n"), "xr")
        self.no_authority(c, "R")
        self.line_pass(c, "R")
        self.ok(c["invoice"]["item_coverage"]["interpreted_lines_sum"]["scope"] == "PARTIAL_ITEM_SET")


class Retention(X):
    def test_every_source_unit_has_one_disposition_and_raw_text_survives(self):
        for text, grid in ((inv(after="GST extra | Freight pending\n"), None),
                           (inv(), [["Subtotal: 60.00", LONG], ["Terms and conditions apply", ""]])):
            c = card(text, "xret", grid=grid)
            led = c["full_extraction"]["source_accounting"]
            self.ok(all(led["invariants"].values()), led["invariants"])
            raw = "\n".join(p["text"] for p in doc(text, "xret", grid)["pages"])
            for e in led["entries"]:
                for u in e.get("units") or []:
                    self.ok(u[1] and u[2], u)
            self.ok(all(x["text"] in raw for v in [c["full_extraction"]["pages"]] for x in v), "page text retained")


if __name__ == "__main__":
    r = unittest.main(exit=False, verbosity=1).result
    print("EXACT_SOURCE_AUTHORITY_CHECKS %d" % CHECKS["n"])
    sys.exit(0 if r.wasSuccessful() else 1)
