"""DOCINT-P2.3 strict value equivalence and canonical record integrity (units 1.4, provenance 1.5, GEF 1.6).

Offline maintained suite (no provider, no network, no case storage). The two blockers of the final common-validation
acceptance are replayed from the reviewer's EXACT bytes (native.docx t1r2c5 prints 339; lanes.xlsx WA-313's first line):
  P23-B9  value equivalence -- 339 printed never establishes -339 / 33.9 / 39 / 3390 (membership, GEF, HTTP)
  P23-B10 canonical record integrity -- a record field whose stored value / role is not its canonical fact's never
          keeps ESTABLISHED ownership; `verify_card` names the disagreement (full AND compact views); a reused stored
          card never publishes it (`enforce_stored`)
Every expectation is the fixture's own truth: the DOCX's word/document.xml, openpyxl over the workbook, or the literal
texts written in this file -- never DOCINT output.

  N  numeric equivalence (exact token, sign, decimal magnitude, substring, grouping, accounting negative, zero vs
     missing, percentage, currency, units, leading zeros)
  I  identifiers / dates / text (meaningful punctuation, leading zeros, substrings, whole tokens)
  F  fact membership + native provenance + GEF on the reviewer's DOCX (genuine cells kept, substituted values not)
  C  composite record field-to-fact integrity (record_validation, bind_card)
  K  verify_card + enforce_stored over full and compact stored views
  H  consumers: HTTP full / bulk / compact over a freshly generated store AND a fault-injected current store, reader, chat
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_3_strict_equivalence.py [N|I|F|C|K|H ...]
"""
import copy
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "frontend"))
import test_docint_p2_3_common_validation as cv  # noqa: E402  (fixture helpers: exact witnesses, XML / openpyxl truth)
from backend.docint import gef, loader, provenance, service, units  # noqa: E402

E, C, U = units.ESTABLISHED, units.CANDIDATE, units.UNRESOLVED
T = cv.T


def vs(value, raw, texts, key=""):
    return units.value_support(dict(value=value, raw_text=raw, key=key), texts)


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cv._Base.setUpClass.__func__(cls)
        cls.amount = next(f for f in cls.docx["facts"] if f["key"] == "line.amount")


# ── N: numeric equivalence ──────────────────────────────────────────────────────────────────────────────────────
class N_Numeric(_Base):
    def test_n01_reviewer_numeric_gateway_witness(self):
        """The reviewer's nine direct controls (raw/contract/contract_witnesses/numeric_gateway.json), truth: the
        printed text is the third element; only the identical number (339 / 339.00) is accounted for."""
        for value, raw, text, ok in (("-339", "339", "339", False), ("339", "-339", "-339", False),
                                     ("33.9", "339", "339", False), ("339", "33.9", "33.9", False),
                                     ("39", "339", "339", False), ("DX-102", "DX-101", "DX-101", False),
                                     ("CopperRotor NeverPrinted", "CopperRotor", "CopperRotor", False),
                                     ("0", "", "", False), ("339.00", "339", "339", True)):
            self.assertEqual(vs(value, raw, [text])[0], E if ok else U, (value, raw, text))
        self.assertEqual(vs("339.00", "339", ["339"])[2], "NUMERIC_REPRESENTATION")

    def test_n02_exact_and_equivalent(self):
        self.assertEqual(vs("339", "339", ["339"]), (E, [], "PRINTED"))
        self.assertEqual(vs("339", "339", ["339.00"])[0], E)                     # printed 339.00 is the number 339
        self.assertEqual(vs("0", "0", ["0"])[0], E)                              # a printed zero is a value
        self.assertEqual(vs("1234.50", "1,234.50", ["1,234.50"])[0], E)          # Western grouping
        self.assertEqual(vs("123456.50", "1,23,456.50", ["1,23,456.50"])[0], E)  # Indian grouping
        self.assertEqual(vs("339", "Rs. 339", ["Rs. 339"])[0], E)                # currency marker separated
        self.assertEqual(vs("500", "500/-", ["Rs.500/-"])[0], E)                 # '/-' is presentation
        self.assertEqual(vs("-339", "(339)", ["(339)"])[0], E)                   # accounting negative
        self.assertEqual(vs("-339", "-339", ["−339"])[0], E)                # a printed minus sign

    def test_n03_sign_magnitude_substring(self):
        for value, raw, text, code in (("-339", "339", "339", "NUMERIC_VALUE_DIFFERS_FROM_READING"),
                                       ("339", "-339", "-339", "NUMERIC_VALUE_DIFFERS_FROM_READING"),
                                       ("339", "(339)", "(339)", "NUMERIC_VALUE_DIFFERS_FROM_READING"),
                                       ("33.9", "339", "339", "NUMERIC_VALUE_DIFFERS_FROM_READING"),
                                       ("3390", "339", "339", "NUMERIC_VALUE_DIFFERS_FROM_READING"),
                                       ("39", "339", "339", "NUMERIC_VALUE_DIFFERS_FROM_READING")):
            s, codes, _ = vs(value, raw, [text])
            self.assertEqual(s, U, value)
            self.assertIn("VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES", codes)
            self.assertIn(code, codes)
        # a number never stands for a longer printed number, a part of an identifier or a date
        for text in ("1339", "3390", "33.9", "WA-339", "1-339", "339-", "339.5", "1/339"):
            self.assertEqual(vs("339", "339", [text])[0], U, text)
            self.assertEqual(vs("339", "", [text])[0], U, text)

    def test_n04_matching_raw_does_not_authorise_another_value(self):
        s, codes, _ = vs("-339", "339", ["339"])
        self.assertNotIn("RAW_READING_NOT_PRINTED_BY_NAMED_SOURCES", codes)        # the raw IS printed ...
        self.assertEqual(s, U)                                                     # ... the value is not it

    def test_n05_ambiguous_separators_and_tokens(self):
        for raw in ("1,23,4", "12,3456", "1.234.567", "1,234,5"):
            self.assertEqual(vs("1234", raw, [raw])[0], U, raw)
        s, codes, _ = vs("339", "2 339", ["Qty 2 339"])                           # which printed number is not decided
        self.assertEqual(s, U)
        self.assertIn("NUMERIC_TOKEN_CORRESPONDENCE_UNRESOLVED", codes)
        self.assertEqual(vs("339", "", ["Qty 2 Rate 339 Amount 678"])[0], E)        # the identical printed token only
        self.assertEqual(vs("339", "Rate 339", ["Qty 2", "Rate 339", "Amount 678"])[0], E)

    def test_n06_zero_versus_missing(self):
        self.assertEqual(vs("0", "", [""])[0], U)
        self.assertEqual(vs("0", None, ["Amount"])[0], U)
        self.assertEqual(vs("", "", [""])[0], E)                                   # an explicitly empty reading
        self.assertEqual(vs("0.00", "0", ["0"])[0], E)

    def test_n07_percentage_currency_units(self):
        self.assertEqual(vs("5%", "5%", ["5%"])[0], E)
        self.assertEqual(vs("18%", "18 %", ["18 %"])[0], E)
        for value in ("5", "0.05"):
            s, codes, _ = vs(value, "5%", ["5%"])
            self.assertEqual(s, U, value)
            self.assertIn("PERCENT_SEMANTICS_DIFFER", codes)
        self.assertIn("CURRENCY_CONFLICT", vs("$339", "Rs. 339", ["Rs. 339"])[1])
        self.assertIn("CURRENCY_CONFLICT", vs("339", "Rs. 339", ["$339"])[1])
        self.assertIn("CURRENCY_NOT_PRINTED", vs("Rs. 339", "339", ["339"])[1])
        self.assertEqual(vs("10 MW", "10 kW", ["10 kW"])[0], U)                    # a unit is printed text
        self.assertEqual(vs("10 kW", "10 kW", ["10 kW"])[0], E)

    def test_n08_leading_zeros_never_dropped(self):
        self.assertEqual(vs("007", "007", ["007"], "line.quantity")[0], E)
        s, codes, _ = vs("7", "007", ["007"], "line.quantity")
        self.assertEqual(s, U)
        self.assertIn("LEADING_ZERO_REPRESENTATION_UNSUPPORTED", codes)

    def test_n10_presentation_is_not_content(self):
        """OCR table markup, an HTML entity and a label's glued colon are presentation; a clock time stays one token.
        A recorded '%' unit is an explicit percentage; without it a printed percentage is never a plain number."""
        self.assertEqual(vs("Road", "Road", ["<td>Mode: Road</td>"])[0], E)
        self.assertEqual(vs("27/02/2026", "27/02/2026", ["<td>Generated Date:27/02/2026 02:15 PM</td>"],
                            "invoice_date")[0], E)
        self.assertEqual(vs("(RJ) & Unit", "(RJ) & Unit", ["<td>327001 (RJ) &amp; Unit</td>"])[0], E)
        self.assertEqual(vs("12:31", "12:31", ["From: 23-MAR-2026 12:31 PM"])[0], E)
        self.assertEqual(vs("339", "339", ["<td>339</td>"])[0], E)
        for value, raw in (("39", "39"), ("-339", "339"), ("33.9", "339")):
            self.assertEqual(vs(value, raw, ["<td>339</td>"])[0], U, value)       # markup never widens a number
        pct = lambda v, r, t, u: units.value_support(dict(value=v, raw_text=r, key="tax.igst_rate", unit=u), t)[0]
        self.assertEqual(pct("18", "18", ["IGST @18%: 1080.00"], "%"), E)
        self.assertEqual(pct("9", "9%", ["9%"], "%"), E)
        self.assertEqual(pct("9", "9%", ["9%"], ""), U)
        self.assertEqual(pct("5", "5", ["5"], "%"), U)                                # '%' recorded, not printed
        self.assertEqual(pct("18", "18", ["IGST @18: 1080.00"], "%"), U)
        # genuine corpus shapes that stay withheld: a year read as a charge, dropped leading zeros, a spaced number
        self.assertEqual(vs("2026", "2026", ["Delivery Date: 08/05/2026"], "total.charge_1")[0], U)
        self.assertEqual(vs("1813100016725", "001813100016725", ["001813100016725"])[0], U)
        self.assertEqual(vs("861650868372", "861650868372", ["eWay Bill No: 8616 5086 8372"], "eway_bill")[0], U)

    def test_n09_value_kind(self):
        self.assertEqual(units.value_kind(dict(key="line.amount", value="339")), units.NUMERIC)
        self.assertEqual(units.value_kind(dict(key="invoice_number", value="00123")), units.IDENTIFIER)
        self.assertEqual(units.value_kind(dict(key="invoice_date", value="01-02-2026")), units.DATE)
        self.assertEqual(units.value_kind(dict(key="line.description", value="CopperRotor")), units.TEXT)
        self.assertEqual(units.value_kind(dict(key="line.description", value="10 kW")), units.TEXT)


# ── I: identifiers / dates / text ───────────────────────────────────────────────────────────────────────────────
class I_Identifiers(_Base):
    def test_i01_identifiers(self):
        self.assertEqual(vs("DX-101", "DX-101", ["DX-101"], "invoice_number")[0], E)
        self.assertEqual(vs("ABC-1", "ABC-1", ["Invoice No: ABC-1"], "invoice_number")[0], E)
        for value, raw, text in (("INV001", "INV-001", "INV-001"), ("AB12", "AB-12", "AB-12"),
                                 ("123", "00123", "00123"), ("ABC-1", "ABC-1", "ABC-11"),
                                 ("DX-102", "DX-101", "DX-101"), ("SN-01", "SN-01", "SN-010"),
                                 ("27ABCDE1234F1Z6", "27ABCDE1234F1Z5", "27ABCDE1234F1Z5")):
            self.assertEqual(vs(value, raw, [text], "invoice_number")[0], U, (value, raw, text))
        self.assertEqual(vs("X100", "X100", ["Model X1000"], "line.model")[0], U)

    def test_i02_dates_exact(self):
        self.assertEqual(vs("01-02-2026", "01-02-2026", ["Date: 01-02-2026"], "invoice_date")[0], E)
        self.assertEqual(vs("01-02-2027", "01-02-2026", ["01-02-2026"], "invoice_date")[0], U)
        self.assertEqual(vs("2026-02-01", "01-02-2026", ["01-02-2026"], "invoice_date")[0], U)

    def test_i03_text_whole_tokens(self):
        self.assertEqual(vs("copperrotor", "CopperRotor", [" CopperRotor "])[0], E)      # case / spacing
        self.assertEqual(vs("AmberRotor", "AmberRotor", ["AmberRotor,"])[0], E)          # outer punctuation
        self.assertEqual(vs("Copper Rotor Assembly", "Copper Rotor", ["Copper Rotor", "Assembly"])[0], E)  # wrap
        for value in ("Amber", "Rotor", "AmberRotor NeverPrinted", "Amber Rotor X"):
            self.assertEqual(vs(value, "", ["AmberRotor"])[0], U, value)                  # part of a word / added


# ── F: fact membership, native provenance and GEF on the reviewer's DOCX ─────────────────────────────────────────
class F_FactsAndGef(_Base):
    def test_f01_reviewer_docx_cell_truth(self):
        self.assertEqual(self.dt["t1r2c5"], "339")
        self.assertEqual(self.amount["ref"]["cell"], "t1r2c5")
        self.assertEqual((self.amount["value"], self.amount["raw_text"]), ("339", "339"))

    def test_f02_substituted_numbers_never_established(self):
        for value in ("-339", "33.9", "39", "3390"):
            g = cv.inject(self.amount, value=value, fid="f-" + value)
            got = cv.st(self.docx, g)
            self.assertTrue(got and E not in got.values(), (value, got))            # its source locator stays visible
            e = cv.gef_of(self.docx, g)
            self.assertFalse(cv.gef_established(e), e.provenance_chain)
            self.assertEqual(e.verification_state, "UNVERIFIED")
            self.assertIn("value_support:UNRESOLVED", e.provenance_chain)
            self.assertEqual((e.value, e.raw_text, e.locator.cell), (value, "339", "t1r2c5"))   # evidence kept

    def test_f03_supported_number_kept(self):
        for value, ok in (("339", True), ("339.00", True)):
            g = cv.inject(self.amount, value=value, fid="f-ok-" + value)
            self.assertEqual(cv.established(self.docx, g), ok, value)
            e = cv.gef_of(self.docx, g)
            self.assertTrue(cv.gef_established(e))
            self.assertEqual(e.verification_state, "SOURCE_EXACT")

    def test_f04_every_genuine_docx_cell_stays_established(self):
        """All fifteen physical cells of the reviewer's DOCX: membership, native correspondence and GEF unchanged."""
        n = 0
        for f in self.docx["facts"]:
            if (f.get("source_provenance") or {}).get("locator_kind") != "DOCX_TABLE_CELL":
                continue
            n += 1
            self.assertEqual(self.dt[f["ref"]["cell"]], f["raw_text"])                # XML truth
            self.assertTrue(cv.established(self.docx, f), f["ref"]["cell"])
            self.assertEqual(f["source_provenance"]["correspondence"]["status"], "ESTABLISHED")
        self.assertEqual(n, 15)

    def test_f05_native_provenance_reading_printed(self):
        """Provenance 1.5: a DOCX cell corresponds only when its own text prints the reading as whole tokens / the
        exact number -- '39' is not printed by the cell holding '339'."""
        from backend.docint import tables as tbl
        doc = loader.load_document(str(self.dp))
        c = copy.deepcopy(self.docx)
        c["facts"] += [cv.inject(self.amount, raw="39", value="39", fid="p-39"),
                       cv.inject(self.amount, raw="-339", value="-339", fid="p-neg"),
                       cv.inject(self.amount, fid="p-own")]
        provenance.annotate_card(doc, c, tbl.extract_tables(doc))
        corr = {f["fact_id"]: f["source_provenance"]["correspondence"] for f in c["facts"]}
        self.assertEqual(corr["p-own"]["status"], "ESTABLISHED")
        for fid in ("p-39", "p-neg"):
            self.assertEqual((corr[fid]["status"], corr[fid]["basis"]), ("UNRESOLVED",
                                                                       "DOCX_CELL_DOES_NOT_PRINT_READING"), fid)


# ── C: composite record field-to-fact integrity ─────────────────────────────────────────────────────────────────
class C_Records(_Base):
    rv = cv.K_Records.rv
    ctx = cv.K_Records.ctx
    lane_line = cv.K_Records.lane_line

    def test_c01_truth_and_valid_record(self):
        u, ln = self.lane_line(self.lanes, "WA-313")
        for name, cell in (("sl", "A5"), ("description", "B5"), ("quantity", "C5"), ("rate", "D5"), ("amount", "E5")):
            self.assertEqual(str(self.ln[cell]), ln["fields"][name]["value"], name)        # openpyxl truth
        self.assertEqual(ln["record_membership"], E)
        self.assertEqual(self.rv(self.lanes, u, ln["refs"], ln["fields"]), dict(status=E, issues=[]))

    def test_c02_substituted_field_values(self):
        u, ln = self.lane_line(self.lanes, "WA-313")
        for name, value in (("description", "AmberRotor NeverPrintedComponent"), ("description", "CobaltCoil"),
                            ("quantity", "7"), ("quantity", "-3"), ("rate", "11.3"), ("rate", "13"),
                            ("amount", "3390"), ("amount", "1589"), ("sl", "2")):
            fields = copy.deepcopy(ln["fields"])
            fields[name]["value"] = value
            r = self.rv(self.lanes, u, ln["refs"], fields)
            self.assertEqual(r["status"], U, (name, value))
            self.assertIn(dict(issue="FIELD_VALUE_DISAGREES_WITH_CANONICAL_FACT", stored=value,
                               canonical=ln["fields"][name]["value"], field=name), r["issues"])

    def test_c03_supported_field_representation(self):
        u, ln = self.lane_line(self.lanes, "WA-313")
        for name, value in (("amount", "339.00"), ("description", "amberrotor"), ("description", " AmberRotor ")):
            fields = copy.deepcopy(ln["fields"])
            fields[name]["value"] = value
            self.assertEqual(self.rv(self.lanes, u, ln["refs"], fields)["status"], E, (name, value))
        fields = copy.deepcopy(ln["fields"])
        fields["description"]["value"] = "Amber Rotor"                    # other word boundaries: not the same text
        self.assertEqual(self.rv(self.lanes, u, ln["refs"], fields)["status"], U)

    def test_c04_valid_fact_id_wrong_semantic_field(self):
        u, ln = self.lane_line(self.lanes, "WA-313")
        fields = copy.deepcopy(ln["fields"])
        fields["quantity"] = copy.deepcopy(ln["fields"]["rate"])           # the rate's fact and value as 'quantity'
        r = self.rv(self.lanes, u, ln["refs"], fields)
        self.assertEqual(r["status"], U)
        self.assertIn("FIELD_SEMANTIC_IDENTITY_MISMATCH", {i["issue"] for i in r["issues"]})

    def test_c05_missing_fact_and_foreign_fact(self):
        u, ln = self.lane_line(self.lanes, "WA-313")
        fields = copy.deepcopy(ln["fields"])
        fields["amount"]["fact_id"] = "no-such-fact"
        self.assertIn("FIELD_FACT_NOT_FOUND", {i["issue"] for i in self.rv(self.lanes, u, ln["refs"], fields)["issues"]})
        _, other = self.lane_line(self.lanes, "WB-719")
        fields = dict(copy.deepcopy(ln["fields"]), amount=copy.deepcopy(other["fields"]["amount"]))
        issues = {i["issue"] for i in self.rv(self.lanes, u, ln["refs"], fields)["issues"]}
        self.assertTrue({"FIELD_SOURCE_NOT_A_RECORD_CONSTITUENT", "FIELD_NOT_IN_UNIT"} <= issues, issues)

    def test_c06_bind_card_never_owns_a_substituted_field(self):
        """The reviewer's B10 witness through the actual binding caller: canonical fact AmberRotor kept, the stored
        field AmberRotor NeverPrintedComponent kept and named, neither the field nor the record ESTABLISHED."""
        c = copy.deepcopy(self.lanes)
        u, ln = self.lane_line(c, "WA-313")
        canonical = next(f for f in c["facts"] if f["fact_id"] == ln["fields"]["description"]["fact_id"])
        ln["fields"]["description"]["value"] = "AmberRotor NeverPrintedComponent"
        units.bind_card(c, loader.load_document(str(self.lp)), c["full_extraction"]["logical_units"])
        self.assertEqual(canonical["value"], "AmberRotor")
        self.assertEqual(ln["fields"]["description"]["value"], "AmberRotor NeverPrintedComponent")
        self.assertEqual(ln["fields"]["description"]["membership"], U)
        self.assertEqual(ln["fields"]["description"]["field_issues"][0]["issue"],
                         "FIELD_VALUE_DISAGREES_WITH_CANONICAL_FACT")
        self.assertEqual(ln["record_membership"], U)
        self.assertEqual(units.membership(c, canonical)[0]["status"], E)       # the canonical fact itself stays owned
        _, other = self.lane_line(c, "WB-719")
        self.assertEqual(other["record_membership"], E)                        # the other unit's record untouched


# ── K: verify_card + enforce_stored, full and compact views ─────────────────────────────────────────────────────
class K_Verify(_Base):
    def stored_copy(self):
        c = json.loads(json.dumps(self.lanes))                              # a persisted card: two separate views
        full = cv.K_Records.lane_line(self, c, "WA-313")[1]
        uid = next(u["unit_id"] for u in c["full_extraction"]["logical_units"]["units"]
                   if "WA-313" in [i["value"] for i in u["identifiers"]])
        compact = next(u for u in c["logical_units"]["units"] if u["unit_id"] == uid)["invoice"]["lines"][0]
        self.assertIsNot(full, compact)
        return c, full, compact

    def test_k01_genuine_card_verifies_clean(self):
        for c in (self.lanes, self.single, self.docx):
            self.assertEqual(units.verify_card(json.loads(json.dumps(c))), [])

    def test_k02_each_stored_substitution_is_detected(self):
        for view in ("full", "compact"):
            for name, value in (("description", "AmberRotor NeverPrintedComponent"), ("quantity", "7"),
                                ("rate", "13"), ("amount", "39")):
                c, full, compact = self.stored_copy()
                ln = full if view == "full" else compact
                ln["fields"][name]["value"] = value                        # stored claims left ESTABLISHED
                found = units.verify_card(c)
                fields = [v for v in found if v.get("field") == name]
                records = [v for v in found if v.get("record")]
                self.assertTrue(fields and records, (view, name, found))
                self.assertEqual(fields[0]["issues"][0]["issue"], "FIELD_VALUE_DISAGREES_WITH_CANONICAL_FACT")

    def test_k03_wrong_fact_wrong_role_missing_fact_and_record_membership(self):
        c, full, _ = self.stored_copy()
        full["fields"]["quantity"]["fact_id"] = full["fields"]["rate"]["fact_id"]
        full["fields"]["quantity"]["value"] = full["fields"]["rate"]["value"]
        self.assertIn("FIELD_SEMANTIC_IDENTITY_MISMATCH", json.dumps(units.verify_card(c)))
        c, full, _ = self.stored_copy()
        full["fields"]["amount"]["fact_id"] = "no-such-fact"
        self.assertIn("FIELD_FACT_NOT_FOUND", json.dumps(units.verify_card(c)))
        c, full, _ = self.stored_copy()
        full["refs"][1]["cell"] = "ZZ5"                                      # a record constituent the file lacks
        self.assertTrue([v for v in units.verify_card(c) if v.get("record")])

    def test_k04_enforce_stored_demotes_only_the_violation(self):
        c, full, compact = self.stored_copy()
        compact["fields"]["description"]["value"] = "AmberRotor NeverPrintedComponent"
        found = units.enforce_stored(c)
        self.assertTrue(found)
        self.assertEqual((compact["fields"]["description"]["membership"], compact["record_membership"]), (U, U))
        self.assertEqual(compact["fields"]["description"]["value"], "AmberRotor NeverPrintedComponent")   # kept
        self.assertEqual((full["fields"]["description"]["membership"], full["record_membership"]), (E, E))
        self.assertEqual(c["logical_units"]["stored_claim_violations"], found)
        self.assertEqual(units.verify_card(c), [])                            # nothing ESTABLISHED left unsupported


# ── H: consumers over a fresh and a fault-injected current store ────────────────────────────────────────────────
class H_Consumers(_Base):
    def test_h01_http_fresh_and_fault_injected_store(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        from backend.docint import chat
        from components.document_analysis import build_view
        up, store = T / "se_uploads", T / "se_store"
        (up / "p23se").mkdir(parents=True, exist_ok=True)
        for p in (self.dp, self.lp):
            (up / "p23se" / p.name).write_bytes(p.read_bytes())
        app = FastAPI()
        app.include_router(api.router)
        with patch.dict(os.environ, DOCINT_DIR=str(store), UPLOAD_DIR=str(up)), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                TestClient(app) as client:
            fresh = client.get("/docint/p23se").json()                       # freshly generated, persisted
            path = Path(service.store_path("p23se"))
            stored = json.loads(path.read_text(encoding="utf-8"))
            # fault injection INTO the current stored cards, with NO rebinding: the stored claims stay ESTABLISHED
            lc = stored["documents"]["lanes.xlsx"]["card"]
            uid = next(u["unit_id"] for u in lc["full_extraction"]["logical_units"]["units"]
                       if "WA-313" in [i["value"] for i in u["identifiers"]])
            for lu in (lc["full_extraction"]["logical_units"], lc["logical_units"]):
                ln = next(u for u in lu["units"] if u["unit_id"] == uid)["invoice"]["lines"][0]
                ln["fields"]["description"]["value"] = "AmberRotor NeverPrintedComponent"
                self.assertEqual((ln["fields"]["description"]["membership"], ln["record_membership"]), (E, E))
            dc = stored["documents"]["native.docx"]["card"]
            amount = next(f for f in dc["facts"] if f["key"] == "line.amount")
            dc["facts"] += [cv.inject(amount, value=v, fid="h-" + v) for v in ("-339", "33.9", "39")]
            injected = json.dumps(stored)
            path.write_text(injected, encoding="utf-8")
            full_l = client.get("/docint/p23se/document", params={"name": "lanes.xlsx"}).json()
            full_d = client.get("/docint/p23se/document", params={"name": "native.docx"}).json()
            bulk = client.get("/docint/p23se").json()
            compact = client.get("/docint/p23se", params={"persist": False}).json()
            after = path.read_text(encoding="utf-8")
            self.assertEqual(provider.call_count, 0)
        self.assertEqual(after, injected)                                     # reads never rewrite the stored bytes
        self.assertEqual(sorted(bulk["stats"]["reused"]), ["lanes.xlsx", "native.docx"])
        # fresh: the genuine record and amount are established
        fl = next(c for c in fresh["cards"] if c["identification"]["name"] == "lanes.xlsx")
        ln0 = next(u for u in fl["logical_units"]["units"] if u["unit_id"] == uid)["invoice"]["lines"][0]
        self.assertEqual((ln0["fields"]["description"]["value"], ln0["record_membership"]), ("AmberRotor", E))
        ok = [e for e in fresh["evidence_facts"] if e["source_record_id"] == amount["fact_id"]]
        self.assertTrue(ok and ok[0]["verification_state"] == "SOURCE_EXACT")
        # fault-injected current store: never published as established, the stored reading still visible
        for view in (full_l, next(c for c in bulk["cards"] if c["identification"]["name"] == "lanes.xlsx"),
                     next(c for c in compact["cards"] if c["identification"]["name"] == "lanes.xlsx")):
            ln = next(u for u in view["logical_units"]["units"] if u["unit_id"] == uid)["invoice"]["lines"][0]
            self.assertEqual(ln["fields"]["description"]["value"], "AmberRotor NeverPrintedComponent")
            self.assertEqual((ln["fields"]["description"]["membership"], ln["record_membership"]), (U, U))
            self.assertTrue(view["logical_units"]["stored_claim_violations"])
        self.assertEqual(units.verify_card(full_l), [])
        for resp in (full_d, bulk, compact):
            for e in resp["evidence_facts"]:
                if e["source_record_id"] in ("h--339", "h-33.9", "h-39"):
                    self.assertEqual(e["verification_state"], "UNVERIFIED", e)
                    self.assertIn("value_support:UNRESOLVED", e["provenance_chain"])
                    self.assertFalse(any(m.startswith("logical_unit:") and m.endswith(":" + E)
                                         for m in e["provenance_chain"]))
                    self.assertEqual(e["raw_text"], "339")
        view = build_view(full_l)                                              # the reader never lists it as an item
        self.assertNotIn("AmberRotor NeverPrintedComponent", json.dumps(view.get("items")))
        self.assertIn("AmberRotor NeverPrintedComponent", json.dumps(full_l["full_extraction"]["logical_units"]))
        chat.render_summary(dict(cards=[full_d, full_l], classification_counts={}))


if __name__ == "__main__":
    groups = {"N": N_Numeric, "I": I_Identifiers, "F": F_FactsAndGef, "C": C_Records, "K": K_Verify,
              "H": H_Consumers}
    picked = [a for a in sys.argv[1:] if a in groups] or list(groups)
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(groups[g]) for g in picked)
    r = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if r.wasSuccessful() else 1)
