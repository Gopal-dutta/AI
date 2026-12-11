"""DOCINT-P2.3 positive evidence authorization (units 1.5, GEF 1.7).

Offline maintained suite (no provider, no network, no case storage). The three blockers of the strict-equivalence
acceptance are replayed on the reviewer's EXACT bytes (lanes.xlsx WA-313; native.docx t1r2c5 prints 339 under the
header 'Amount') and on a text line written here ('Qty 2 Rate 339 Amount 678'):
  P23-B11 an unsupported `normalized` attribute never authorises a record field / composite record
  P23-B12 a fact with no accountable source location is never published SOURCE_EXACT
  P23-B13 a printed number never establishes a numeric line role its source contradicts (or does not establish)
Every expectation is the fixture's own truth: the DOCX's word/document.xml, openpyxl over the workbook, or the literal
texts written in this file -- never DOCINT output.

  A  normalized-value authority (equivalent kept; changed amount / sign / magnitude / currency / identifier not)
  B  publication authority (located + supported; unlocated; missing validation; unsupported source; outside-unit
     direct validation; manual evidence keeps its own provenance; derived diagnostic)
  S  semantic field authority (genuine quantity / amount / rate; amount as quantity; rate as amount; line label;
     ambiguous role; printed value kept beside an unresolved interpretation)
  D  composite + stored records (verify_card full + compact, enforce_stored on a copy, bytes unchanged)
  H  consumers: HTTP full / bulk / compact over a fault-injected current store, reader, chat
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_3_positive_evidence.py [A|B|S|D|H ...]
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
from backend.docint import analysis, gef, loader, service, units  # noqa: E402
from backend.rag import evidence_foundation as ef  # noqa: E402

E, C, U = units.ESTABLISHED, units.CANDIDATE, units.UNRESOLVED
T = cv.T
ROLE_LINE = "Qty 2 Rate 339 Amount 678"          # the reviewer's independently authored line: qty 2, rate 339


class _Base(cv._Base):
    ctx, lane_line, rv = cv.K_Records.ctx, cv.K_Records.lane_line, cv.K_Records.rv

    @classmethod
    def setUpClass(cls):
        cv._Base.setUpClass.__func__(cls)
        cls.amount = next(f for f in cls.docx["facts"] if f["key"] == "line.amount" and f["raw_text"] == "339")
        p = T / "role_line.txt"
        p.write_text("TAX INVOICE\nInvoice No: ROLE-101\nSupplier: Example Motors Pvt Ltd\n%s\n" % ROLE_LINE,
                     encoding="utf-8")
        cls.text = analysis.analyse_document(loader.load_document(str(p)))

    def line_fact(self, key, value, fid):
        """The reviewer's construction: a copy of the text card's first fact, placed on line 4 (ROLE_LINE)."""
        f = copy.deepcopy(self.text["facts"][0])
        f.update(fact_id=fid, key=key, value=value, raw_text=value, normalized=value, status="SOURCE_EXACT")
        f["ref"].update(page=1, line=4, cell="", source_cell="", column=None, excerpt=ROLE_LINE)
        f.pop("source_provenance", None)
        return f

    def gef(self, c, g):
        return cv.gef_of(c, g)

    def wa313(self, c):
        u, ln = self.lane_line(c, "WA-313")
        fact = next(f for f in c["facts"] if f["fact_id"] == ln["fields"]["amount"]["fact_id"])
        return u, ln, fact


# ── A: normalized-value authority ───────────────────────────────────────────────────────────────────────────────
class A_Normalized(_Base):
    def test_a01_truth(self):
        self.assertEqual(self.ln["E5"], 339)                       # openpyxl: Invoices!E5 holds 339
        u, ln, fact = self.wa313(self.lanes)
        self.assertEqual((fact["ref"]["cell"], fact["value"], fact["raw_text"]), ("E5", "339", "339"))
        self.assertEqual(ln["record_membership"], E)

    def test_a02_reviewer_unsupported_normalized_amount(self):
        """F1: canonical 339 printed at E5, normalized 999, composite amount field 999 -> never ESTABLISHED."""
        c = copy.deepcopy(self.lanes)
        u, ln, fact = self.wa313(c)
        fact["normalized"] = "999"
        ln["fields"]["amount"]["value"] = "999"
        self.assertEqual(units.normalized_status(fact), "UNSUPPORTED")
        rv = self.rv(c, u, ln["refs"], ln["fields"])
        self.assertEqual(rv["status"], U)
        bad = [i for i in rv["issues"] if i["issue"] == "FIELD_VALUE_DISAGREES_WITH_CANONICAL_FACT"]
        self.assertEqual(len(bad), 1)
        self.assertEqual((bad[0]["field"], bad[0]["stored"], bad[0]["canonical"], bad[0]["representation"],
                          bad[0]["normalized_status"]), ("amount", "999", "339", "NORMALIZED", "UNSUPPORTED"))
        self.assertTrue(units.verify_card(c))                       # the stored ESTABLISHED claims are named
        e = next(x for x in gef.to_evidence(c, "a")[0] if x.source_record_id == fact["fact_id"])   # the canonical fact
        self.assertEqual((e.value, e.verification_state), ("339", "SOURCE_EXACT"))
        self.assertIn("normalized:UNSUPPORTED", e.provenance_chain)

    def test_a03_equivalent_normalization_kept(self):
        c = copy.deepcopy(self.lanes)
        u, ln, fact = self.wa313(c)
        fact["normalized"] = "339.00"
        ln["fields"]["amount"]["value"] = "339.00"
        self.assertEqual(units.normalized_status(fact), "EQUIVALENT")
        self.assertEqual(self.rv(c, u, ln["refs"], ln["fields"]), dict(status=E, issues=[]))

    def test_a04_changed_normalizations(self):
        base = dict(key="line.amount", value="339")
        for n in ("999", "-339", "33.9", "3390", "USD 339"):
            self.assertEqual(units.normalized_status(dict(base, normalized=n)), "UNSUPPORTED", n)
        self.assertEqual(units.normalized_status(dict(key="invoice_number", value="INV-001", normalized="INV001")),
                         "UNSUPPORTED")
        self.assertEqual(units.normalized_status(dict(key="invoice_number", value="00123", normalized="123")),
                         "UNSUPPORTED")
        self.assertEqual(units.normalized_status(dict(base, normalized="")), "ABSENT")
        c = copy.deepcopy(self.lanes)
        u, ln, fact = self.wa313(c)
        for n in ("-339", "33.9", "USD 339"):
            fact["normalized"] = n
            ln["fields"]["amount"]["value"] = n
            self.assertEqual(self.rv(c, u, ln["refs"], ln["fields"])["status"], U, n)

    def test_a05_bind_card_withholds_the_composite(self):
        c = copy.deepcopy(self.lanes)
        u, ln, fact = self.wa313(c)
        fact["normalized"] = "999"
        ln["fields"]["amount"]["value"] = "999"
        units.bind_card(c, loader.load_document(str(self.lp)), c["full_extraction"]["logical_units"])
        u2, ln2, _ = self.wa313(c)
        self.assertEqual(ln2["record_membership"], U)
        self.assertEqual(ln2["fields"]["amount"]["membership"], U)
        self.assertEqual(ln2["fields"]["amount"]["value"], "999")              # the stored reading is kept, named
        self.assertEqual(ln2["fields"]["description"]["membership"], E)       # independent fields untouched
        self.assertEqual(fact["value"], "339")


# ── B: publication authority ────────────────────────────────────────────────────────────────────────────────────
class B_Publication(_Base):
    def test_b01_valid_located_fact(self):
        self.assertEqual(self.dt["t1r2c5"], "339")
        e = self.gef(self.docx, copy.deepcopy(self.amount))
        self.assertEqual(e.verification_state, "SOURCE_EXACT")
        self.assertEqual(units.source_support(self.docx, self.amount, units.membership(self.docx, self.amount)),
                         dict(status=E, issues=[]))

    def test_b02_reviewer_location_free_unsupported(self):
        """F2: method docx, stored SOURCE_EXACT, no page / line / cell, never printed -> UNVERIFIED, kept."""
        g = cv.inject(self.amount, value="NeverPrintedComponent", raw="NeverPrintedComponent", fid="b-free")
        g["ref"] = {"method": "docx"}
        self.assertEqual(units.membership(self.docx, g), [])
        e = self.gef(self.docx, g)
        self.assertEqual(e.verification_state, "UNVERIFIED")
        self.assertIn("source_location:UNAVAILABLE", e.provenance_chain)
        self.assertEqual(e.value, "NeverPrintedComponent")                  # the reading stays retrievable

    def test_b03_location_free_printed_value_still_unverified(self):
        g = cv.inject(self.amount, fid="b-free-printed")
        g["ref"] = {"method": "docx"}
        e = self.gef(self.docx, g)
        self.assertEqual((e.value, e.verification_state), ("339", "UNVERIFIED"))

    def test_b04_missing_validation_is_not_validation(self):
        c = copy.deepcopy(self.docx)
        c["full_extraction"]["logical_units"] = {}
        c["logical_units"] = {}
        self.assertEqual(units.source_support(c, self.amount)["issues"], ["SOURCE_VALIDATION_UNAVAILABLE"])
        e = next(x for x in gef.to_evidence(c, "b")[0] if x.source_record_id == self.amount["fact_id"])
        self.assertEqual(e.verification_state, "UNVERIFIED")

    def test_b05_unsupported_source_reference(self):
        self.assertNotIn("t1r9c9", self.dt)
        g = cv.inject(self.amount, dict(cell="t1r9c9", source_cell="t1r9c9", row=9, column=9), fid="b-gone")
        self.assertEqual(self.gef(self.docx, g).verification_state, "UNVERIFIED")

    def test_b06_outside_every_unit_validated_directly(self):
        """A located fact no unit owns is validated through the same gates (never published on its stored status)."""
        g = cv.inject(self.amount, dict(page=99, cell="", source_cell="", line=1), fid="b-outside")
        self.assertEqual(units.membership(self.docx, g), [])
        self.assertEqual(self.gef(self.docx, g).verification_state, "UNVERIFIED")
        c = copy.deepcopy(self.docx)
        fact = copy.deepcopy(self.amount)
        sup = units.source_support(c, fact, [])                              # no membership handed: direct gates
        self.assertEqual(sup, dict(status=E, issues=[]))

    def test_b07_manual_evidence_keeps_its_provenance(self):
        m = ef.EvidenceFact(claim_id="b", fact_key="docint.line.amount", value="340", source_document="native.docx",
                            source_hash="", extraction_method="manual", parser_version="surveyor",
                            verification_state=ef.MANUAL, override_ref=dict(by="surveyor", basis="physical check"),
                            source_role=["MANUAL"]).finalize()
        auto = self.gef(self.docx, copy.deepcopy(self.amount))
        r = ef.resolve([m, auto], "docint.line.amount")
        self.assertEqual((r["status"], r["value"]), ("AUTHORITATIVE", "340"))
        self.assertEqual((m.locator.page, m.locator.cell), (None, ""))      # no source location manufactured
        self.assertEqual(auto.verification_state, "SOURCE_EXACT")             # the printed reading stays its own

    def test_b08_derived_diagnostic_never_source_exact(self):
        g = cv.inject(self.amount, fid="b-derived")
        g["status"] = "DERIVED"
        self.assertEqual(self.gef(self.docx, g).verification_state, "UNVERIFIED")


# ── S: semantic field authority ─────────────────────────────────────────────────────────────────────────────────
class S_Roles(_Base):
    def test_s01_truth(self):
        self.assertEqual([self.dt["t1r1c%d" % i] for i in (3, 4, 5)], ["Qty", "Rate", "Amount"])
        self.assertEqual([self.dt["t1r2c%d" % i] for i in (3, 4, 5)], ["3", "113", "339"])

    def test_s02_genuine_roles_established(self):
        for cell, key in (("t1r2c3", "line.quantity"), ("t1r2c4", "line.rate"), ("t1r2c5", "line.amount")):
            f = cv.fact_at(self.docx, cell)
            self.assertEqual(f["key"], key)
            self.assertTrue(cv.established(self.docx, f), cell)
            self.assertEqual(self.gef(self.docx, copy.deepcopy(f)).verification_state, "SOURCE_EXACT")

    def test_s03_reviewer_amount_cell_as_quantity(self):
        """F3: t1r2c5 (header 'Amount', prints 339) relabelled quantity: provenance stripped, retained, or no basis."""
        variants = []
        g = cv.inject(self.amount, fid="s-role")
        g["key"] = "line.quantity"
        variants.append(g)                                                   # the reviewer's injected copy
        h = copy.deepcopy(self.amount)
        h.update(key="line.quantity", fact_id="s-retained")
        variants.append(h)                                                   # the Amount header provenance kept
        k = cv.inject(self.amount, fid="s-bare")
        k.update(key="line.quantity", basis="")
        variants.append(k)                                                   # nothing but the table itself
        for f in variants:
            mem = units.membership(self.docx, f)
            self.assertTrue(mem and E not in [m["status"] for m in mem], f["fact_id"])
            self.assertEqual(mem[0].get("source_status"), E)                 # the cell is the unit's: kept visible
            self.assertIn("SEMANTIC_ROLE_CONTRADICTS_SOURCE",
                          [i["issue"] for i in mem[0]["constituent_issues"]])
            e = self.gef(self.docx, f)
            self.assertEqual((e.value, e.verification_state), ("339", "UNVERIFIED"))
            self.assertIn("semantic_role:CONTRADICTED", e.provenance_chain)
            fa = units.field_agreement("quantity", dict(fact_id=f["fact_id"], value="339"), f)
            if f["fact_id"] != "s-bare":
                self.assertIn("FIELD_SEMANTIC_IDENTITY_MISMATCH", [i["issue"] for i in fa])

    def test_s04_rate_as_amount(self):
        g = cv.inject(cv.fact_at(self.docx, "t1r2c4"), fid="s-rate")
        g["key"] = "line.amount"
        self.assertFalse(cv.established(self.docx, g))
        self.assertEqual(self.gef(self.docx, g).verification_state, "UNVERIFIED")

    def test_s05_reviewer_printed_line(self):
        """F3 line control: quantity=339 on 'Qty 2 Rate 339 Amount 678' -> the printed label is Rate."""
        c = copy.deepcopy(self.text)
        bad = self.line_fact("line.quantity", "339", "s-line-q339")
        c["facts"].append(bad)
        self.assertEqual(units.value_support(bad, [ROLE_LINE])[0], E)        # the number IS printed
        mem = units.membership(c, bad)
        self.assertTrue(mem and mem[0]["status"] != E)
        self.assertEqual(units.semantic_role(bad, None, ROLE_LINE)["source_role"], "rate")
        e = self.gef(self.text, bad)
        self.assertEqual((e.value, e.verification_state), ("339", "UNVERIFIED"))
        for key, value in (("line.quantity", "2"), ("line.rate", "339"), ("line.amount", "678")):
            good = self.line_fact(key, value, "s-line-" + value)
            self.assertEqual(units.semantic_role(good, None, ROLE_LINE)["status"], units.ROLE_SUPPORTED, key)
            cc = copy.deepcopy(self.text)
            cc["facts"].append(good)
            self.assertTrue(cv.established(cc, good), key)
            self.assertEqual(self.gef(self.text, good).verification_state, "SOURCE_EXACT", key)

    def test_s06_ambiguous_role_abstains_value_kept(self):
        p = T / "role_ambiguous.txt"
        p.write_text("TAX INVOICE\nInvoice No: ROLE-102\nCharges 339\n", encoding="utf-8")
        c = analysis.analyse_document(loader.load_document(str(p)))
        f = copy.deepcopy(c["facts"][0])
        f.update(fact_id="s-amb", key="line.amount", value="339", raw_text="339", normalized="339",
                 status="SOURCE_EXACT", basis="")
        f["ref"].update(page=1, line=3, cell="", source_cell="", column=None, excerpt="Charges 339")
        f.pop("source_provenance", None)
        self.assertEqual(units.value_support(f, ["Charges 339"])[0], E)      # source-level reading supported
        self.assertEqual(units.semantic_role(f, None, "Charges 339")["status"], units.ROLE_NOT_ESTABLISHED)
        e = self.gef(c, f)
        self.assertEqual((e.value, e.raw_text, e.verification_state), ("339", "339", "UNVERIFIED"))
        self.assertIn("semantic_role:NOT_ESTABLISHED", e.provenance_chain)

    def test_s07_unit_word_is_not_a_label(self):
        self.assertIsNone(units._role_of("Nos"))
        self.assertEqual(units._inline_label("1 Motor 3 Nos 113 339", "339"), "")
        self.assertEqual(units._role_of("Unit Price"), "rate")

    def test_s08_record_field_relabelled(self):
        """A docx line record whose 'quantity' field names the Amount cell's fact: the composite is not established."""
        u = self.docx["full_extraction"]["logical_units"]["units"][0]
        line = [f for f in self.docx["facts"] if f["key"].startswith("line.") and f["ref"].get("cell", "").startswith(
            "t1r2")]
        fields = {f["key"][5:]: dict(fact_id=f["fact_id"]) for f in line}
        refs = [dict(page=1, cell=f["ref"]["cell"]) for f in line]
        self.assertEqual(self.rv(self.docx, u, refs, fields)["status"], E)     # the genuine record
        swapped = dict(fields, quantity=fields["amount"], amount=fields["quantity"])
        rv = self.rv(self.docx, u, refs, swapped)
        self.assertEqual(rv["status"], U)
        self.assertEqual({i["field"] for i in rv["issues"] if i["issue"] == "FIELD_SEMANTIC_IDENTITY_MISMATCH"},
                         {"quantity", "amount"})


# ── D: composite + stored records ───────────────────────────────────────────────────────────────────────────────
class D_Stored(_Base):
    def test_d01_genuine_cards_verify_clean(self):
        for c in (self.docx, self.lanes, self.text):
            self.assertEqual(units.verify_card(copy.deepcopy(c)), [])

    def test_d02_stored_normalized_claim_full_and_compact(self):
        c = copy.deepcopy(self.lanes)
        u, ln, fact = self.wa313(c)
        fact["normalized"] = "999"
        for lu in (c["full_extraction"]["logical_units"], c["logical_units"]):
            x = next(v for v in lu["units"] if v["unit_id"] == u["unit_id"])["invoice"]["lines"][0]
            x["fields"]["amount"]["value"] = "999"
        frozen = json.dumps(c, sort_keys=True)
        found = units.verify_card(c)
        self.assertEqual(json.dumps(c, sort_keys=True), frozen)              # verification never writes
        self.assertTrue(any(v.get("field") == "amount" for v in found))
        self.assertTrue(any(str(v.get("record", "")).startswith("line:") for v in found))
        served = copy.deepcopy(c)
        units.enforce_stored(served)
        self.assertEqual(units.verify_card(served), [])
        for lu in (served["full_extraction"]["logical_units"], served["logical_units"]):
            x = next(v for v in lu["units"] if v["unit_id"] == u["unit_id"])["invoice"]["lines"][0]
            self.assertEqual((x["record_membership"], x["fields"]["amount"]["membership"]), (U, U))
            self.assertEqual(x["fields"]["amount"]["value"], "999")
        self.assertEqual(json.dumps(c, sort_keys=True), frozen)               # the stored record untouched

    def test_d03_stored_role_claim(self):
        self.assertEqual((self.ln["C4"], self.ln["E4"]), ("Qty", "Amount"))
        c = copy.deepcopy(self.lanes)
        u, _, _ = self.wa313(c)
        views = {id(x): x for lu in (c["full_extraction"]["logical_units"], c["logical_units"])
                 for x in [next(v for v in lu["units"] if v["unit_id"] == u["unit_id"])["invoice"]["lines"][0]]}
        for x in views.values():                                            # full and compact (often one object)
            f = x["fields"]
            f["quantity"], f["amount"] = f["amount"], f["quantity"]          # stored: quantity = the E5 Amount cell
        found = units.verify_card(c)
        self.assertTrue(any(v.get("field") == "quantity" for v in found))
        units.enforce_stored(c)
        for lu in (c["full_extraction"]["logical_units"], c["logical_units"]):
            x = next(v for v in lu["units"] if v["unit_id"] == u["unit_id"])["invoice"]["lines"][0]
            self.assertEqual((x["record_membership"], x["fields"]["quantity"]["membership"]), (U, U))


# ── H: consumers ────────────────────────────────────────────────────────────────────────────────────────────────
class H_Consumers(_Base):
    def test_h01_http_fault_injected_current_store(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        from backend.docint import chat
        from components.document_analysis import build_view
        up, store = T / "uploads_pe", T / "store_pe"
        (up / "pe").mkdir(parents=True, exist_ok=True)
        for p in (self.dp, self.lp):
            (up / "pe" / p.name).write_bytes(p.read_bytes())
        app = FastAPI()
        app.include_router(api.router)
        with patch.dict(os.environ, DOCINT_DIR=str(store), UPLOAD_DIR=str(up)), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                TestClient(app) as client:
            client.get("/docint/pe")
            path = Path(service.store_path("pe"))
            stored = json.loads(path.read_text(encoding="utf-8"))
            lc = stored["documents"]["lanes.xlsx"]["card"]
            u, ln, fact = self.wa313(lc)
            fact["normalized"] = "999"
            for lu in (lc["full_extraction"]["logical_units"], lc["logical_units"]):
                x = next(v for v in lu["units"] if v["unit_id"] == u["unit_id"])["invoice"]["lines"][0]
                x["fields"]["amount"]["value"] = "999"
            dc = stored["documents"]["native.docx"]["card"]
            a = next(f for f in dc["facts"] if f["key"] == "line.amount" and f["raw_text"] == "339")
            role = cv.inject(a, fid="h-role")
            role["key"] = "line.quantity"
            free = cv.inject(a, value="NeverPrintedComponent", raw="NeverPrintedComponent", fid="h-free")
            free["ref"] = {"method": "docx"}
            hdr = copy.deepcopy(next(iter(dc["invoice"]["header"].values())))
            hdr.update(fact_id="h-hdr", ref={"method": "docx"})
            dc["invoice"]["header"]["forged_header"] = hdr
            dc["facts"] += [role, free, hdr]
            path.write_text(json.dumps(stored), encoding="utf-8")
            frozen = path.read_bytes()
            full_d = client.get("/docint/pe/document", params={"name": "native.docx"}).json()
            full_l = client.get("/docint/pe/document", params={"name": "lanes.xlsx"}).json()
            bulk = client.get("/docint/pe").json()
            compact = client.get("/docint/pe", params={"persist": False}).json()
            self.assertEqual(provider.call_count, 0)
            self.assertEqual(path.read_bytes(), frozen)                     # reads never rewrite the store
        self.assertEqual(sorted(bulk["stats"]["reused"]), ["lanes.xlsx", "native.docx"])
        for resp in (full_d, bulk, compact):
            got = {e["source_record_id"]: e for e in resp["evidence_facts"]}
            self.assertEqual(got["h-role"]["verification_state"], "UNVERIFIED")
            self.assertEqual(got["h-free"]["verification_state"], "UNVERIFIED")
            self.assertEqual(got["h-free"]["value"], "NeverPrintedComponent")
            self.assertEqual(got[a["fact_id"]]["verification_state"], "SOURCE_EXACT")
        for view in (full_l, next(c for c in bulk["cards"] if c["identification"]["name"] == "lanes.xlsx"),
                     next(c for c in compact["cards"] if c["identification"]["name"] == "lanes.xlsx")):
            x = next(v for v in view["logical_units"]["units"] if v["unit_id"] == u["unit_id"])["invoice"]["lines"][0]
            self.assertEqual((x["record_membership"], x["fields"]["amount"]["membership"]), (U, U))
        lane_ev = {e["source_record_id"]: e for e in full_l["evidence_facts"]}
        self.assertEqual((lane_ev[fact["fact_id"]]["value"], lane_ev[fact["fact_id"]]["verification_state"]),
                         ("339", "SOURCE_EXACT"))
        view = build_view(full_d)
        forged = next(p for p in view["particulars"] if p["field"] == "Forged header")
        self.assertEqual(forged["status"], "source support not established")
        self.assertNotIn("source support not established",
                         [p["status"] for p in view["particulars"] if p["field"] != "Forged header"])
        chat.render_summary(dict(cards=[full_d, full_l], classification_counts={}))
        # P2.3 consumer closure: the renderer's OUTPUT carries the canonical decision (this call used to be unasserted)
        md = chat.render_summary(dict(cards=[full_d, full_l], classification_counts={},
                                      evidence_facts=full_d["evidence_facts"] + full_l["evidence_facts"]))
        forged_line = next(x for x in md.splitlines() if x.startswith("- forged header:"))
        self.assertIn("UNVERIFIED: source support not established", forged_line)
        self.assertEqual([x for x in md.splitlines() if x.startswith("- invoice number:") and "UNVERIFIED" in x], [])
        self.assertEqual(forged["value"], hdr["value"])                          # the reading itself stays visible


if __name__ == "__main__":
    groups = {"A": A_Normalized, "B": B_Publication, "S": S_Roles, "D": D_Stored, "H": H_Consumers}
    picked = [a for a in sys.argv[1:] if a in groups] or list(groups)
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(groups[g]) for g in picked)
    r = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if r.wasSuccessful() else 1)
