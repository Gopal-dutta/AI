"""DOCINT-P2.3 final canonical consumer propagation (backend/docint/consumer.py, consumer 1.0).

Offline maintained suite (no provider, no network, no case storage). The document reader (GET /docint/{case}/document
-> `components.document_analysis.build_view`) and the deterministic chat summary (POST /query 'analyse all
documents' -> `chat.render_summary`) must show every displayed reading with the canonical GEF decision of its OWN
record: a reading the evidence record does not confirm is never an established value, its uncertainty attached to the
value itself, and the original reading stays retrievable. Replayed on the reviewer's EXACT native.docx (t1r1c3 'Qty',
t1r2c3 '3', t1r1c5 'Amount', t1r2c5 '339'); every expectation is the fixture's own XML truth, never DOCINT output.

  W  the two exact consumer witnesses through the real HTTP routes (P23-B14 amount-as-quantity, P23-B15 location-free
     header), plus the full / bulk / compact canonical evidence and a reused-card read
  V  valid evidence stays confirmed (quantity, amount, header, equivalent normalized value, complete record)
  X  unsupported evidence never confirmed (unsupported numeric value, unsupported normalized alternate, substituted
     record field value, a supported fact displayed under another field role, an invalid required record field)
  P  preservation (original printed evidence, no invented replacement, unavailable verification never confirmed,
     financial restriction unchanged)
  G  the one-line document summary's grand total through the real POST /query route: the SAME disposition as its
     detailed Totals line (supported plain; unsupported / substituted / unlocated qualified on the value; an
     unsupported normalized alternate never shown), B14 / B15 kept in the same answers
  E  effective display status (consumer 1.2): an unsupported displayed value never carries SOURCE_EXACT while its
     canonical record keeps its own state; the compact GET /docint/{case} names its stored fields STORED_ANALYSIS_RECORD
     and carries the validated current `presentation` (the G2 currency demotion respected there); missing canonical
     evidence never confirms
  U  logical-unit readings (a unit's particulars / parties / summary readings name the card's canonical fact): the
     reader's unit table and the chat's per-document line carry that fact's canonical disposition, never 'printed' for
     an unconfirmed fact (two-invoice digital PDF through the real routes)
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_3_consumer_propagation.py [W|V|X|P|G|U|E ...]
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
import test_docint_p2_3_common_validation as cv  # noqa: E402  (exact witnesses + XML truth)
from backend.docint import chat, consumer, gef, service, units  # noqa: E402
from components.document_analysis import build_view  # noqa: E402

T = cv.T
NS = consumer.LABEL_UNSUPPORTED


def row_of(md, n=1):
    line = next(x for x in md.splitlines() if x.startswith("| %d |" % n))
    return [c.strip() for c in line.strip().strip("|").split("|")]


def views(card):
    """Exactly what the two routes compose: canonical evidence -> reader view / chat summary."""
    ev = [e.to_dict() for e in gef.case_evidence([card], "cp")["facts"]]
    full = dict(card, evidence_facts=ev, consumer_display=consumer.card_display(card, ev))
    return ({e["source_record_id"]: e for e in ev}, build_view(full),
            chat.render_summary(dict(cards=[card], evidence_facts=ev, classification_counts={})))


class _Base(cv._Base):
    @classmethod
    def setUpClass(cls):
        cv._Base.setUpClass.__func__(cls)
        assert (cls.dt["t1r1c3"], cls.dt["t1r2c3"], cls.dt["t1r1c5"], cls.dt["t1r2c5"]) == ("Qty", "3", "Amount", "339")
        cls.amount = next(f for f in cls.docx["facts"] if f["key"] == "line.amount" and f["raw_text"] == "339")
        cls.qty = next(f for f in cls.docx["facts"] if f["key"] == "line.quantity" and f["raw_text"] == "3")

    def variant(self, field, fact, append=True):
        c = copy.deepcopy(self.docx)
        if append:
            c["facts"].append(fact)
        c["invoice"]["lines"][0]["fields"][field] = fact
        return c


# ── W: the exact consumer witnesses, real HTTP routes ─────────────────────────────────────────────────────────────
class W_Witnesses(_Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        up, store = T / "uploads_cp", T / "store_cp"
        (up / "cp").mkdir(parents=True, exist_ok=True)
        (up / "cp" / cls.dp.name).write_bytes(cls.dp.read_bytes())
        app = FastAPI()
        app.include_router(api.router)
        with patch.dict(os.environ, DOCINT_DIR=str(store), UPLOAD_DIR=str(up)), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                patch.object(api, "save_message"), TestClient(app) as client:
            assert client.get("/docint/cp").status_code == 200
            path = Path(service.store_path("cp"))
            s = json.loads(path.read_text("utf-8"))
            c = s["documents"]["native.docx"]["card"]
            # P23-B15: the reviewer's location-free header (maintained H01 construction, unprinted value)
            h = copy.deepcopy(next(iter(c["invoice"]["header"].values())))
            h.update(fact_id="consumer-unlocated", key="review_unlocated", value="NeverPrintedComponent",
                     raw_text="NeverPrintedComponent", normalized="NeverPrintedComponent", ref={"method": "docx"},
                     status="SOURCE_EXACT")
            h.pop("source_provenance", None)
            c["facts"].append(h)
            c["invoice"]["header"]["review_unlocated"] = h
            # P23-B14: the genuine amount t1r2c5 = 339 relabelled quantity in the displayed item field
            a = next(f for f in c["facts"] if f["key"] == "line.amount" and f["raw_text"] == "339")
            g = copy.deepcopy(a)
            g.update(fact_id="consumer-amount-as-quantity", key="line.quantity")
            c["facts"].append(g)
            c["invoice"]["lines"][0]["fields"]["quantity"] = g
            path.write_text(json.dumps(s), encoding="utf-8")
            frozen = path.read_bytes()
            cls.full = client.get("/docint/cp/document", params={"name": "native.docx"}).json()
            cls.bulk = client.get("/docint/cp").json()
            cls.compact = client.get("/docint/cp", params={"persist": False}).json()
            r = client.post("/query", json={"session_id": "cp", "question": "analyse all documents"})
            assert r.status_code == 200
            cls.answer = r.json()["answer"]
            cls.answer2 = client.post("/query", json={"session_id": "cp", "question": "analyse all documents"}).json()["answer"]
            cls.direct = chat.render_summary(service.analyse_case("cp", persist=False))
            cls.unchanged = path.read_bytes() == frozen
            cls.calls = provider.call_count
        cls.view = build_view(cls.full)

    def test_w01_canonical_rejects_both_in_full_bulk_compact(self):
        for resp in (self.full, self.bulk, self.compact):
            got = {e["source_record_id"]: e for e in resp["evidence_facts"]}
            self.assertEqual(got["consumer-amount-as-quantity"]["verification_state"], "UNVERIFIED")
            self.assertIn("source_support:SEMANTIC_ROLE_CONTRADICTS_SOURCE",
                          got["consumer-amount-as-quantity"]["provenance_chain"])
            self.assertEqual(got["consumer-unlocated"]["verification_state"], "UNVERIFIED")
            self.assertEqual(got["consumer-unlocated"]["value"], "NeverPrintedComponent")
        self.assertTrue(self.unchanged)
        self.assertEqual(self.calls, 0)
        self.assertEqual(sorted(self.bulk["stats"]["reused"]), ["native.docx"])

    def test_w02_b14_reader_quantity_never_established(self):
        item = self.view["items"][0]
        self.assertNotEqual(item["Quantity"], "339")
        self.assertTrue(item["Quantity"].startswith("339 (" + NS))               # kept, uncertainty attached
        self.assertIn("another role", item["Quantity"])
        self.assertEqual(item["Amount"], self.dt["t1r2c5"])                       # the printed amount, as printed
        self.assertIn("Quantity", item["Verification"])
        self.assertNotEqual(item["Verification"], "as printed")                   # the record is not confirmed
        rev = [x for x in self.view["unverified_readings"] if x["field"] == "Quantity"]
        self.assertEqual([(x["value"], x["where"], x["status"]) for x in rev], [("339", "page 1, cell t1r2c5", NS)])
        self.assertEqual(self.full["consumer_display"]["fields"]["lines/0/quantity"]["reasons"],
                         ["SEMANTIC_ROLE_CONTRADICTS_SOURCE"])

    def test_w03_b14_query_quantity_never_established(self):
        cells = row_of(self.answer)
        self.assertEqual(cells[1], "CopperRotor")
        self.assertNotEqual(cells[2], "339")
        self.assertTrue(cells[2].startswith("339 (UNVERIFIED: " + NS))           # on the value itself
        self.assertEqual((cells[3], cells[4]), ("113", self.dt["t1r2c5"]))
        self.assertEqual(cells[5], NS + ": quantity")
        self.assertIn("| # | Description | Qty | Rate | Amount | Verification |", self.answer)

    def test_w04_b15_query_location_free_header_uncertain(self):
        line = next(x for x in self.answer.splitlines() if "NeverPrintedComponent" in x)
        self.assertEqual(line, "- review unlocated: NeverPrintedComponent (UNVERIFIED: %s - no source location)" % NS)
        self.assertNotIn("NeverPrintedComponent ()", self.answer)
        ok = next(x for x in self.answer.splitlines() if x.startswith("- invoice number:"))
        self.assertNotIn("UNVERIFIED", ok)                                       # a supported header stays plain
        p = next(x for x in self.view["particulars"] if x["field"] == "Review unlocated")
        self.assertEqual((p["value"], p["status"]), ("NeverPrintedComponent", NS))

    def test_w05_consumers_consistent_and_reused(self):
        self.assertEqual(self.answer, self.direct)                               # /query == render_summary(analysis)
        self.assertEqual(self.answer, self.answer2)                              # a reused card renders the same
        compact_card = self.compact["cards"][0]
        self.assertNotIn("invoice", compact_card)                                # compact keeps no line display
        self.assertEqual({x["source_record_id"]: x["verification_state"] for x in self.compact["evidence_facts"]},
                         {x["source_record_id"]: x["verification_state"] for x in self.full["evidence_facts"]})


# ── V: valid source-supported evidence stays confirmed ──────────────────────────────────────────────────────────────
class V_Valid(_Base):
    def test_v01_genuine_record_quantity_amount_header(self):
        ev, view, md = views(self.docx)
        self.assertEqual(ev[self.qty["fact_id"]]["verification_state"], "SOURCE_EXACT")
        item = view["items"][0]
        self.assertEqual((item["Quantity"], item["Amount"], item["Verification"]),
                         (self.dt["t1r2c3"], self.dt["t1r2c5"], "as printed"))
        self.assertEqual(row_of(md)[2:6], [self.dt["t1r2c3"], "113", self.dt["t1r2c5"], "as printed"])
        self.assertEqual(view["unverified_readings"], [])
        p = next(x for x in view["particulars"] if x["field"] == "Invoice number")
        import zipfile
        self.assertIn(p["value"], zipfile.ZipFile(self.dp).read("word/document.xml").decode("utf-8"))   # printed
        self.assertEqual(p["status"], "as printed")
        self.assertTrue(all(t["status"] == "as printed" for t in view["totals"]), view["totals"])
        self.assertNotIn("UNVERIFIED", md.split("**Tables**")[0])

    def test_v02_equivalent_normalized_value(self):
        g = copy.deepcopy(self.amount)
        g.update(fact_id="cp-equiv", normalized="339.00")
        ev, view, md = views(self.variant("amount", g))
        self.assertEqual(ev["cp-equiv"]["verification_state"], "SOURCE_EXACT")
        self.assertEqual((view["items"][0]["Amount"], view["items"][0]["Verification"]), ("339", "as printed"))
        self.assertEqual(row_of(md)[4], "339")


# ── X: unsupported evidence is never confirmed ──────────────────────────────────────────────────────────────────────
class X_Unsupported(_Base):
    def check_rejected(self, field, label, fid, shown, reason):
        c = self.variant(field, self.g) if self.append else self.variant(field, self.g, append=False)
        ev, view, md = views(c)
        if fid in ev:
            self.assertEqual(ev[fid]["verification_state"], self.state)
        cell = view["items"][0][label]
        self.assertTrue(cell.startswith("%s (%s" % (shown, NS)), cell)
        self.assertIn(reason, cell)
        self.assertNotEqual(view["items"][0]["Verification"], "as printed")
        self.assertIn((label, shown), [(x["field"], x["value"]) for x in view["unverified_readings"]])
        col = {"quantity": 2, "rate": 3, "amount": 4}[field]
        self.assertTrue(row_of(md)[col].startswith("%s (" % shown), row_of(md))
        self.assertIn(NS, row_of(md)[col])
        return view, md

    def test_x01_unsupported_extracted_numeric_value(self):
        self.g, self.append, self.state = cv.inject(self.amount, value="999", raw="999", fid="cp-999"), True, "UNVERIFIED"
        self.g["key"] = "line.amount"
        self.check_rejected("amount", "Amount", "cp-999", "999", "")

    def test_x02_unsupported_normalized_alternate_never_displayed(self):
        g = copy.deepcopy(self.amount)
        g.update(fact_id="cp-norm999", normalized="999")
        ev, view, md = views(self.variant("amount", g))
        self.assertIn("normalized:UNSUPPORTED", ev["cp-norm999"]["provenance_chain"])
        self.assertNotIn("999", json.dumps(view["items"]) + md)                  # the alternate never reaches a consumer
        self.assertEqual(view["items"][0]["Amount"], "339")

    def test_x03_substituted_record_field_value(self):
        """The record field names the genuine amount's fact_id but displays another value: a valid fact_id never
        authorizes a different displayed value (the canonical fact itself stays SOURCE_EXACT)."""
        g = copy.deepcopy(self.amount)
        g.update(value="999", raw_text="999")
        self.g, self.append, self.state = g, False, "SOURCE_EXACT"
        view, md = self.check_rejected("amount", "Amount", self.amount["fact_id"], "999",
                                       "displayed value differs from its evidence record")

    def test_x04_supported_fact_displayed_under_another_role(self):
        """The genuine, SOURCE_EXACT amount record shown in the quantity position: its role is not the display's."""
        self.g, self.append, self.state = copy.deepcopy(self.amount), False, "SOURCE_EXACT"
        self.check_rejected("quantity", "Quantity", self.amount["fact_id"], "339",
                            "displayed field differs from its evidence record's role")

    def test_x05_amount_as_quantity_and_rate_as_amount(self):
        g = copy.deepcopy(self.amount)
        g.update(fact_id="cp-role", key="line.quantity")
        self.g, self.append, self.state = g, True, "UNVERIFIED"
        self.check_rejected("quantity", "Quantity", "cp-role", "339", "another role")
        r = next(f for f in self.docx["facts"] if f["key"] == "line.rate")
        g = copy.deepcopy(r)
        g.update(fact_id="cp-rate-amount", key="line.amount")
        self.g, self.state = g, "UNVERIFIED"
        self.check_rejected("amount", "Amount", "cp-rate-amount", r["raw_text"], "")


# ── P: preservation ─────────────────────────────────────────────────────────────────────────────────────────────────
class P_Preservation(_Base):
    def test_p01_no_invented_replacement_and_original_evidence_kept(self):
        g = copy.deepcopy(self.amount)
        g.update(fact_id="cp-noinvent", key="line.quantity")
        c = self.variant("quantity", g)
        ev, view, md = views(c)
        self.assertEqual(view["items"][0]["Quantity"].split(" (")[0], "339")        # 3 is never substituted in
        self.assertEqual(row_of(md)[2].split(" (")[0], "339")
        self.assertEqual(ev[self.qty["fact_id"]]["value"], self.dt["t1r2c3"])           # 3 stays canonical evidence
        self.assertEqual(ev[self.amount["fact_id"]]["verification_state"], "SOURCE_EXACT")
        self.assertIn(g, c["facts"])

    def test_p02_unavailable_verification_never_confirmed(self):
        view = build_view(self.docx)                                    # no canonical evidence handed to the reader
        self.assertTrue(all(x["status"] in ("verification unavailable", "requires review") for x in view["particulars"]))
        self.assertTrue(all(r["Verification"].startswith("verification unavailable") for r in view["items"]))
        md = chat.render_summary(dict(cards=[self.docx], classification_counts={}))
        self.assertIn("verification unavailable", row_of(md)[5])
        self.assertIn("verification unavailable", next(x for x in md.splitlines() if x.startswith("- invoice number:")))
        # a disposition for another record / another displayed value is not accepted by the reader
        ev = [e.to_dict() for e in gef.case_evidence([self.docx], "cp")["facts"]]
        disp = consumer.card_display(self.docx, ev)
        disp["fields"]["lines/0/amount"]["displayed"] = "999"
        v = build_view(dict(self.docx, evidence_facts=ev, consumer_display=disp))
        self.assertIn("Amount", v["items"][0]["Verification"])

    def test_p03_financial_restriction_unchanged(self):
        ev, view, md = views(self.docx)
        self.assertIn("DOCUMENT_WIDE_AUTHORITY_RESTRICTED", md)
        self.assertIn("LINE_ARITHMETIC_AUTHORITY_RESTRICTED", md)
        self.assertTrue(all(x["result"] == "unverified diagnostic - not a verification" for x in view["checks"]))
        self.assertEqual(units.verify_card(self.docx), [])


# ── G: the one-line summary's grand total carries its Totals disposition (real POST /query) ────────────────────────
class G_GrandTotalSummary(_Base):
    """Each variant is its own case: the stored card's grand total is replaced (reviewer construction, disclosed fault
    injection) and the answer of POST /query 'analyse all documents' is read as the surveyor reads it."""
    VARIANTS = ("supported", "unsupported", "normalized", "substituted", "unlocated")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        cls.gt0 = copy.deepcopy(cls.docx["invoice"]["totals"]["grand_total"])
        assert cls.gt0["raw_text"] == cls.dt["t1r2c5"] == "339"            # the fixture's printed total cell
        app = FastAPI()
        app.include_router(api.router)
        cls.ans, cls.ev, cls.cards, cls.same_bytes, cls.calls = {}, {}, {}, {}, 0
        for how in cls.VARIANTS:
            case = "gt" + how
            up, store = T / ("uploads_" + case), T / ("store_" + case)
            (up / case).mkdir(parents=True, exist_ok=True)
            (up / case / cls.dp.name).write_bytes(cls.dp.read_bytes())
            with patch.dict(os.environ, DOCINT_DIR=str(store), UPLOAD_DIR=str(up)), \
                    patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                    patch.object(api, "save_message"), TestClient(app) as client:
                assert client.get("/docint/" + case).status_code == 200
                path = Path(service.store_path(case))
                st = json.loads(path.read_text("utf-8"))
                c = st["documents"]["native.docx"]["card"]
                g = copy.deepcopy(c["invoice"]["totals"]["grand_total"])
                if how == "unsupported":
                    g.update(fact_id="gt-999", value="999", raw_text="999", normalized="999")
                    g.pop("source_provenance", None)
                elif how == "normalized":
                    g.update(fact_id="gt-norm999", normalized="999")
                elif how == "substituted":
                    g.update(value="999", raw_text="999")                    # the genuine fact_id, another value
                elif how == "unlocated":
                    g.update(fact_id="gt-unlocated", ref={"method": "docx"})
                    g.pop("source_provenance", None)
                if how != "supported":
                    if g["fact_id"] != cls.gt0["fact_id"]:
                        c["facts"].append(g)
                    c["invoice"]["totals"]["grand_total"] = g
                path.write_text(json.dumps(st), encoding="utf-8")
                frozen = path.read_bytes()
                r = client.post("/query", json={"session_id": case, "question": "analyse all documents"})
                assert r.status_code == 200
                cls.ans[how] = r.json()["answer"]
                full = client.get("/docint/%s/document" % case, params={"name": "native.docx"}).json()
                cls.ev[how] = {e["source_record_id"]: e for e in full["evidence_facts"]}
                cls.cards[how] = c
                cls.same_bytes[how] = path.read_bytes() == frozen
                cls.calls += provider.call_count

    def summary(self, how):
        return next(x for x in self.ans[how].splitlines() if x.startswith("This is a "))

    def totals(self, how):
        return next(x for x in self.ans[how].splitlines() if x.startswith("- grand total:"))

    def qualification(self, line, value):
        """What is attached to the displayed grand total: '' (plain) or the '(<STATE>: <label> - <why>)' text."""
        i = line.index(value) + len(value)
        rest = line[i:]
        return rest[1:rest.index(")") + 1] if rest.startswith(" (") and ":" in rest.split(")")[0] else ""

    def test_g01_supported_grand_total_plain_in_both(self):
        self.assertEqual(self.ev["supported"][self.gt0["fact_id"]]["verification_state"], "SOURCE_EXACT")
        self.assertTrue(self.summary("supported").endswith("a stated grand total of 339."), self.summary("supported"))
        self.assertNotIn("UNVERIFIED", self.summary("supported"))
        self.assertNotIn("UNVERIFIED", self.totals("supported"))
        self.assertTrue(self.totals("supported").startswith("- grand total: 339 ("))

    def test_g02_unsupported_grand_total_uncertain_in_both(self):
        q = "(CONFLICTING: %s - the value is not the printed reading)" % NS
        self.assertEqual(self.ev["unsupported"]["gt-999"]["verification_state"], "CONFLICTING")
        self.assertTrue(self.summary("unsupported").endswith("a stated grand total of 999 %s." % q),
                        self.summary("unsupported"))
        self.assertIn("999 (logical document position 1, CONFLICTING: %s" % NS, self.totals("unsupported"))
        self.assertNotIn("grand total of 339", self.summary("unsupported"))     # no stale / replacement value

    def test_g03_valid_fact_never_authorizes_another_displayed_total(self):
        e = self.ev["substituted"][self.gt0["fact_id"]]
        self.assertEqual((e["verification_state"], e["value"]), ("SOURCE_EXACT", "339"))   # canonical fact valid
        # effective-status closure (consumer 1.2): the displayed 999 is never SOURCE_EXACT; the canonical state is named
        # for the evidence record's OWN value (339), never for the displayed one
        self.assertIn("grand total of 999 (UNVERIFIED: %s - the displayed value differs from its evidence record "
                      "[evidence record value 339: SOURCE_EXACT])." % NS, self.summary("substituted"))
        self.assertNotIn("999 (SOURCE_EXACT", self.ans["substituted"])
        self.assertIn("displayed value differs from its evidence record", self.totals("substituted"))
        self.assertNotIn("grand total of 339", self.summary("substituted"))

    def test_g04_unsupported_normalized_alternate_never_shown(self):
        self.assertIn("normalized:UNSUPPORTED", self.ev["normalized"]["gt-norm999"]["provenance_chain"])
        self.assertTrue(self.summary("normalized").endswith("a stated grand total of 339."))
        self.assertNotIn("999", self.summary("normalized") + self.totals("normalized"))

    def test_g05_location_free_total_unverified_in_both(self):
        e = self.ev["unlocated"]["gt-unlocated"]
        self.assertEqual(e["verification_state"], "UNVERIFIED")
        self.assertIn("source_support:SOURCE_LOCATION_UNAVAILABLE", e["provenance_chain"])
        self.assertTrue(self.summary("unlocated").endswith(
            "a stated grand total of 339 (UNVERIFIED: %s - no source location)." % NS), self.summary("unlocated"))
        self.assertEqual(self.totals("unlocated"), "- grand total: 339 (UNVERIFIED: %s - no source location)" % NS)

    def test_g06_summary_and_totals_never_contradict(self):
        for how in self.VARIANTS:
            shown = self.cards[how]["invoice"]["totals"]["grand_total"]["value"]
            s, t = self.summary(how), self.totals(how)
            self.assertIn("grand total of %s" % shown, s)
            self.assertTrue(t.startswith("- grand total: %s " % shown), t)
            qs = self.qualification(s, "grand total of " + shown)
            words = t[t.index("(") + 1:-1]
            if qs:
                self.assertIn(qs[1:-1], words, how)                            # the same state, label and reason
            else:
                self.assertNotIn(NS, words, how)
                self.assertNotIn("UNVERIFIED", words, how)

    def test_g07_original_evidence_retrievable_nothing_invented(self):
        for how in self.VARIANTS:
            self.assertTrue(self.same_bytes[how], how)                         # the store is never rewritten
            c = self.cards[how]
            orig = next(f for f in c["facts"] if f["fact_id"] == self.gt0["fact_id"])
            if how != "substituted":
                self.assertEqual(orig["raw_text"], "339", how)                 # the original extracted total stays
            self.assertEqual(self.ev[how][self.gt0["fact_id"]]["raw_text"], "339")   # printed evidence kept
        self.assertEqual(self.calls, 0)

    def test_g08_b14_b15_in_the_same_answers_and_unavailable_never_confirmed(self):
        for how in self.VARIANTS:                                              # the genuine line stays as printed
            self.assertEqual(row_of(self.ans[how])[2:6], ["3", "113", "339", "as printed"], how)
        md = chat.render_summary(dict(cards=[self.docx], classification_counts={}))   # no canonical evidence
        s = next(x for x in md.splitlines() if x.startswith("This is a "))
        self.assertIn("grand total of 339 (UNVERIFIED: verification unavailable)", s)
        self.assertIn("number DX-101 (UNVERIFIED: verification unavailable)", s)


# ── U: logical-unit readings carry their canonical fact's disposition (real routes) ───────────────────────────────
class U_UnitReadings(unittest.TestCase):
    """Two invoices in one digital PDF (the units suite's INV_A / INV_B text). Unit 2's printed 'Grand Total 900' is
    the card's canonical fact; the reviewer's location-free construction is applied to THAT fact in the store
    (disclosed fault injection), and in a second case the unit record displays a value its fact does not state."""

    @classmethod
    def setUpClass(cls):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        from docint_p2_3_fixtures import ALPHA, BETA, KAPPA, SIGMA, invoice_text, write_pdf
        a = invoice_text(number="AT/101", date="01-04-2026", items=[(1, "Motor 5 HP", 2, 1000, 2000),
                                                                    (2, "Cable", 10, 50, 500)],
                         totals=[("CGST @9%", "225"), ("SGST @9%", "225"), ("Grand Total", "2950")], **ALPHA, **KAPPA)
        b = invoice_text(number="BE-77", date="03-04-2026", items=[(1, "Starter", 1, 900, 900)],
                         totals=[("Grand Total", "900")], **BETA, **SIGMA)
        pdf = write_pdf(T / "units_cp.pdf", [a, b])
        app = FastAPI()
        app.include_router(api.router)
        cls.ans, cls.view, cls.ev, cls.calls, cls.same = {}, {}, {}, 0, {}
        for how in ("genuine", "unlocated", "substituted"):
            case = "un" + how
            up = T / ("uploads_" + case)
            (up / case).mkdir(parents=True, exist_ok=True)
            (up / case / pdf.name).write_bytes(pdf.read_bytes())
            with patch.dict(os.environ, DOCINT_DIR=str(T / ("store_" + case)), UPLOAD_DIR=str(up)), \
                    patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                    patch.object(api, "save_message"), TestClient(app) as client:
                assert client.get("/docint/" + case).status_code == 200
                path = Path(service.store_path(case))
                st = json.loads(path.read_text("utf-8"))
                c = st["documents"][pdf.name]["card"]
                u2 = c["logical_units"]["units"][1]["invoice"]
                rec = next(x for x in u2["summary_readings"] if x["summary_role"] == "GRAND_TOTAL")
                assert rec["value"] == "900"
                cls.fid = rec["fact_id"]
                f = next(x for x in c["facts"] if x["fact_id"] == cls.fid)
                if how == "unlocated":
                    f["ref"] = {"method": f["ref"].get("method")}
                    f.pop("source_provenance", None)
                elif how == "substituted":
                    rec["value"] = "9999"                                      # the unit shows what its fact never states
                path.write_text(json.dumps(st), encoding="utf-8")
                frozen = path.read_bytes()
                r = client.post("/query", json={"session_id": case, "question": "analyse all documents"})
                assert r.status_code == 200
                cls.ans[how] = r.json()["answer"]
                full = client.get("/docint/%s/document" % case, params={"name": pdf.name}).json()
                cls.ev[how] = {e["source_record_id"]: e for e in full["evidence_facts"]}
                cls.view[how] = build_view(full)
                cls.same[how] = path.read_bytes() == frozen
                cls.calls += provider.call_count

    def unit_line(self, how, n):
        seg = self.ans[how].split("**Documents inside this file**")[1].splitlines()
        return [x for x in seg if x.startswith("  invoice number ")][n - 1]

    def reader(self, how, unit, reading):
        return next(x for x in self.view[how]["unit_readings"] if x["unit"] == unit and x["reading"] == reading)

    def test_u01_confirmed_unit_readings_stay_printed(self):
        self.assertEqual(self.ev["genuine"][self.fid]["verification_state"], "SOURCE_EXACT")
        self.assertIn("grand total 900 (printed, established)", self.unit_line("genuine", 2))
        self.assertIn("grand total 2950 (printed, established)", self.unit_line("genuine", 1))
        self.assertEqual(self.reader("genuine", "2", "grand total")["verification"], "as printed")
        self.assertEqual(self.reader("genuine", "2", "invoice number")["verification"], "as printed")
        self.assertEqual([x for x in self.view["genuine"]["unverified_readings"]       # (item-line GST rate: P3 note)
                          if x["section"].startswith("Document ")], [])

    def test_u02_unlocated_unit_fact_never_printed(self):
        e = self.ev["unlocated"][self.fid]
        self.assertEqual(e["verification_state"], "UNVERIFIED")
        self.assertIn("source_support:SOURCE_LOCATION_UNAVAILABLE", e["provenance_chain"])
        line = self.unit_line("unlocated", 2)
        self.assertIn("grand total 900 (UNVERIFIED: %s - no source location" % NS, line)    # + units membership
        self.assertNotIn("900 (UNVERIFIED: %s - no source location, established" % NS, line)
        self.assertNotIn("900 (printed", line)
        self.assertIn("grand total 2950 (printed, established)", self.unit_line("unlocated", 1))   # sibling intact
        r = self.reader("unlocated", "2", "grand total")
        self.assertEqual(r["value"], "900")
        self.assertTrue(r["verification"].startswith(NS + " - no source location"), r["verification"])
        self.assertIn(("Document 2", "grand total", "900"), [(x["section"], x["field"], x["value"])
                                                             for x in self.view["unlocated"]["unverified_readings"]])

    def test_u03_unit_value_not_authorized_by_its_fact(self):
        self.assertEqual(self.ev["substituted"][self.fid]["value"], "900")      # the canonical fact is untouched
        self.assertIn("grand total 9999 (UNVERIFIED: %s - the displayed value differs from its evidence record "
                      "[evidence record value 900: SOURCE_EXACT]" % NS, self.unit_line("substituted", 2))
        self.assertNotIn("9999 (SOURCE_EXACT", self.ans["substituted"])
        self.assertIn("displayed value differs", self.reader("substituted", "2", "grand total")["verification"])

    def test_u04_store_untouched_no_provider(self):
        self.assertTrue(all(self.same.values()), self.same)
        self.assertEqual(self.calls, 0)
        self.assertIn("no figure is verified, totalled or authorised", self.ans["unlocated"])


# ── E: effective display status vs canonical status; compact presentation (real routes) ───────────────────────────
class E_EffectiveStatus(_Base):
    """Real routes per case: native.docx supported / substituted (the genuine grand-total fact_id displaying 999) and
    test_docint's untouched inv_clean_gst.pdf (printed 'Rs.', parser-inferred currency INR stored SOURCE_EXACT)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        from tools.docint_fixtures import build
        fx = T / "e_fixtures"
        build(str(fx))
        app = FastAPI()
        app.include_router(api.router)
        cls.gt0 = copy.deepcopy(cls.docx["invoice"]["totals"]["grand_total"])
        cls.ans, cls.compact, cls.full, cls.stored, cls.calls = {}, {}, {}, {}, 0
        for case, src in (("esupported", cls.dp), ("esubstituted", cls.dp), ("eg2", fx / "inv_clean_gst.pdf")):
            up = T / ("uploads_" + case)
            (up / case).mkdir(parents=True, exist_ok=True)
            (up / case / src.name).write_bytes(Path(src).read_bytes())
            with patch.dict(os.environ, DOCINT_DIR=str(T / ("store_" + case)), UPLOAD_DIR=str(up)), \
                    patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                    patch.object(api, "save_message"), TestClient(app) as client:
                assert client.get("/docint/" + case).status_code == 200
                path = Path(service.store_path(case))
                st = json.loads(path.read_text("utf-8"))
                c = st["documents"][src.name]["card"]
                if case == "esubstituted":
                    c["invoice"]["totals"]["grand_total"].update(value="999", raw_text="999")
                path.write_text(json.dumps(st), encoding="utf-8")
                cls.stored[case] = c
                cls.ans[case] = client.post("/query", json={"session_id": case,
                                                            "question": "analyse all documents"}).json()["answer"]
                cls.compact[case] = client.get("/docint/" + case, params={"persist": False}).json()
                cls.full[case] = client.get("/docint/%s/document" % case, params={"name": src.name}).json()
                cls.calls += provider.call_count

    def line(self, case, prefix):
        return next(x for x in self.ans[case].splitlines() if x.startswith(prefix))

    def test_e01_unsupported_display_never_source_exact_canonical_kept(self):
        ev = {e["source_record_id"]: e for e in self.full["esubstituted"]["evidence_facts"]}
        e = ev[self.gt0["fact_id"]]
        self.assertEqual((e["verification_state"], e["value"]), ("SOURCE_EXACT", "339"))     # canonical untouched
        d = self.full["esubstituted"]["consumer_display"]["fields"]["totals/grand_total"]
        self.assertEqual((d["displayed"], d["effective_verification_state"], d["verification_state"], d["confirmed"]),
                         ("999", "UNVERIFIED", "UNVERIFIED", False))
        self.assertEqual((d["canonical_verification_state"], d["canonical_value"]), ("SOURCE_EXACT", "339"))
        for text in (self.line("esubstituted", "This is a "), self.line("esubstituted", "- grand total:")):
            self.assertIn("999 (", text)
            self.assertIn("UNVERIFIED: %s" % NS, text)
            self.assertNotIn("999 (SOURCE_EXACT", text)
        view = build_view(self.full["esubstituted"])
        t = next(x for x in view["totals"] if x["field"] == "Grand total")
        self.assertNotEqual(t["status"], "as printed")

    def test_e02_summary_totals_compact_same_effective_state(self):
        p = self.compact["esubstituted"]["cards"][0]["presentation"]
        self.assertEqual(p["about"], self.line("esubstituted", "This is a "))            # one projection, all consumers
        g = p["totals"]["grand_total"]
        self.assertEqual((g["value"], g["effective_verification_state"], g["canonical_verification_state"],
                          g["canonical_value"], g["confirmed"]), ("999", "UNVERIFIED", "SOURCE_EXACT", "339", False))
        self.assertTrue(g["display"].startswith("999 (UNVERIFIED: " + NS))

    def test_e03_compact_raw_stored_text_named_and_kept(self):
        card = self.compact["esubstituted"]["cards"][0]
        p = card["presentation"]
        for k in ("about", "identification", "key_facts", "dates", "items", "financial"):
            self.assertTrue(p["stored_fields"][k].startswith("STORED_ANALYSIS_RECORD"), k)
        self.assertEqual(card["about"], self.stored["esubstituted"]["about"])             # compatibility: kept verbatim
        self.assertEqual(card["identification"], self.stored["esubstituted"]["identification"])
        self.assertNotEqual(card["about"], p["about"])                                    # stale stored text named
        self.assertIn("grand total of 339", card["about"])
        self.assertIn("grand total of 999 (UNVERIFIED", p["about"])

    def test_e04_g2_currency_demotion_respected_by_compact_and_query(self):
        card = self.compact["eg2"]["cards"][0]
        raw = next(k for k in card["key_facts"] if k["key"] == "currency")
        self.assertEqual((raw["value"], raw["status"]), ("INR", "SOURCE_EXACT"))          # the parser's stored claim
        ev = {e["fact_key"]: e for e in self.compact["eg2"]["evidence_facts"]}
        self.assertEqual(ev["docint.currency"]["verification_state"], "UNVERIFIED")
        pk = [k for k in card["presentation"]["key_facts"] if k["value"] == "INR"]
        self.assertTrue(pk)
        for k in pk:
            self.assertEqual((k["effective_verification_state"], k["confirmed"]), ("UNVERIFIED", False))
            self.assertTrue(k["display"].startswith("INR (UNVERIFIED"))
        self.assertIn("INR (UNVERIFIED", card["presentation"]["about"])
        self.assertIn("UNVERIFIED", self.line("eg2", "- currency:"))

    def test_e05_supported_presentation_stays_functional(self):
        p = self.compact["esupported"]["cards"][0]["presentation"]
        self.assertEqual(p["about"], self.compact["esupported"]["cards"][0]["about"])      # supported: identical
        self.assertTrue(p["about"].endswith("a stated grand total of 339."))
        self.assertEqual(p["about"], self.line("esupported", "This is a "))
        g = p["totals"]["grand_total"]
        self.assertEqual((g["display"], g["effective_verification_state"], g["confirmed"]), ("339", "SOURCE_EXACT", True))
        n = p["identification"]["document_number"]
        self.assertEqual((n["value"], n["effective_verification_state"]), ("DX-101", "SOURCE_EXACT"))
        cells = p["items"][0]["fields"]
        self.assertEqual({k: (v["value"], v["confirmed"]) for k, v in cells.items() if k in ("quantity", "amount")},
                         {"quantity": ("3", True), "amount": ("339", True)})
        self.assertEqual(self.calls, 0)

    def test_e06_missing_evidence_never_confirms(self):
        p = consumer.compact_presentation(self.docx, None)
        flat = [p["totals"][k] for k in p["totals"]] + list(p["identification"].values()) + p["key_facts"] + [
            v for it in p["items"] for v in it["fields"].values()]
        self.assertTrue(flat)
        self.assertTrue(all(x["effective_verification_state"] == "UNVERIFIED" and not x["confirmed"] for x in flat))
        self.assertIn("(UNVERIFIED: verification unavailable)", p["about"])
        d = consumer.disposition(self.gt0, {})
        self.assertEqual((d["effective_verification_state"], d["confirmed"], d["label"]),
                         ("UNVERIFIED", False, "verification unavailable"))

    def test_e07_membership_and_displayed_value_must_agree(self):
        """The one decision over a SOURCE_EXACT canonical record: confirmed only when the displayed value, role and
        document membership all agree (absent / failed comparison never SOURCE_EXACT)."""
        f = dict(fact_id="m1", key="total.grand_total", value="900", raw_text="900")
        idx = {"m1": [dict(value="900", raw_text="900", fact_key="docint.total.grand_total",
                           verification_state="SOURCE_EXACT", provenance_chain=[])]}
        card = dict(facts=[f])
        ok = consumer.unit_disposition(card, dict(fact_id="m1", value="900", membership="ESTABLISHED"), idx)
        self.assertEqual((ok["effective_verification_state"], ok["confirmed"]), ("SOURCE_EXACT", True))
        for x, label in ((dict(fact_id="m1", value="900", membership="CANDIDATE"), consumer.LABEL_MEMBERSHIP),
                         (dict(fact_id="m1", value="999", membership="ESTABLISHED"), NS)):
            d = consumer.unit_disposition(card, x, idx)
            self.assertEqual((d["effective_verification_state"], d["canonical_verification_state"], d["confirmed"],
                              d["label"]), ("UNVERIFIED", "SOURCE_EXACT", False, label))
        d = consumer.disposition(f, idx, displayed="999")                # displayed string vs the record's value
        self.assertIn(consumer.VALUE_DIFFERS, d["reasons"])
        self.assertFalse(d["confirmed"])


# ── C: the compact current item value bound to its own disposition (C1, real routes) ─────────────────────────────
class C_CompactValueBinding(_Base):
    """GET /docint/{case}: a compact current item cell is decided for the value it SERIALIZES. Disclosed store edits of
    the compact `items` only (facts, invoice lines, units, locators and provenance untouched): the reviewer's exact
    witness (quantity 3 -> 999), every sibling item cell substituted, and an item key no invoice field carries."""

    SUB = dict(description="AlteredRotor", quantity="999", rate="114", amount="340")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        app = FastAPI()
        app.include_router(api.router)
        cls.compact, cls.full, cls.ans, cls.unchanged, cls.calls = {}, {}, {}, {}, 0
        for case, edit in (("csupported", {}), ("cqty", dict(quantity="999")), ("cmulti", dict(cls.SUB, batch="B-1"))):
            up = T / ("uploads_" + case)
            (up / case).mkdir(parents=True, exist_ok=True)
            (up / case / cls.dp.name).write_bytes(cls.dp.read_bytes())
            with patch.dict(os.environ, DOCINT_DIR=str(T / ("store_" + case)), UPLOAD_DIR=str(up)), \
                    patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                    patch.object(api, "save_message"), TestClient(app) as client:
                assert client.get("/docint/" + case).status_code == 200
                path = Path(service.store_path(case))
                st = json.loads(path.read_text("utf-8"))
                c = st["documents"]["native.docx"]["card"]
                before = copy.deepcopy(c)
                c["items"][0].update(edit)
                assert c["facts"] == before["facts"] and c["invoice"] == before["invoice"]
                path.write_text(json.dumps(st), encoding="utf-8")
                frozen = path.read_bytes()
                cls.compact[case] = client.get("/docint/" + case, params={"persist": False}).json()
                cls.compact[case + "_bulk"] = client.get("/docint/" + case).json()
                cls.full[case] = client.get("/docint/%s/document" % case, params={"name": "native.docx"}).json()
                cls.ans[case] = client.post("/query", json={"session_id": case,
                                                            "question": "analyse all documents"}).json()["answer"]
                cls.unchanged[case] = path.read_bytes() == frozen
                cls.calls += provider.call_count

    def cells(self, case):
        return self.compact[case]["cards"][0]["presentation"]["items"][0]["fields"]

    def test_c01_exact_witness_substituted_quantity_never_source_exact(self):
        for case in ("cqty", "cqty_bulk"):
            q = self.cells(case)["quantity"]
            self.assertEqual((q["value"], q["effective_verification_state"], q["confirmed"], q["label"]),
                             ("999", "UNVERIFIED", False, NS))
            self.assertEqual((q["canonical_verification_state"], q["canonical_value"]), ("SOURCE_EXACT", "3"))
            self.assertIn(consumer.VALUE_DIFFERS, q["reasons"])
            self.assertTrue(q["display"].startswith("999 (UNVERIFIED: " + NS))
            self.assertIn("[evidence record value 3: SOURCE_EXACT]", q["why"])           # canonical named apart
            self.assertNotIn("999 (SOURCE_EXACT", q["display"])
        ev = {e["source_record_id"]: e for e in self.compact["cqty"]["evidence_facts"]}
        self.assertEqual((ev[self.qty["fact_id"]]["value"], ev[self.qty["fact_id"]]["verification_state"]),
                         ("3", "SOURCE_EXACT"))                                          # canonical untouched
        self.assertEqual(self.compact["cqty"]["cards"][0]["items"][0]["quantity"], "999")  # stored reading kept

    def test_c02_every_sibling_item_cell_bound_to_its_value(self):
        f = self.cells("cmulti")
        for k, v in self.SUB.items():
            self.assertEqual((f[k]["value"], f[k]["effective_verification_state"], f[k]["confirmed"]),
                             (v, "UNVERIFIED", False), k)
            self.assertEqual(f[k]["canonical_verification_state"], "SOURCE_EXACT", k)
            self.assertIn(consumer.VALUE_DIFFERS, f[k]["reasons"], k)
        self.assertEqual((f["amount"]["canonical_value"], f["rate"]["canonical_value"]), ("339", "113"))
        b = f["batch"]                                                                   # no canonical record at all
        self.assertEqual((b["effective_verification_state"], b["confirmed"], b["reasons"]),
                         ("UNVERIFIED", False, [consumer.UNAVAILABLE]))

    def test_c03_genuine_values_stay_confirmed_plain(self):
        f = self.cells("csupported")
        for k, v in dict(description="CopperRotor", quantity="3", rate="113", amount="339").items():
            self.assertEqual((f[k]["value"], f[k]["display"], f[k]["effective_verification_state"], f[k]["confirmed"],
                              f[k]["label"], f[k]["reasons"]), (v, v, "SOURCE_EXACT", True, "", []), k)

    def test_c04_reader_chat_store_and_provider_unchanged(self):
        for case in ("csupported", "cqty", "cmulti"):
            view = build_view(self.full[case])
            self.assertEqual((view["items"][0]["Quantity"], view["items"][0]["Verification"]), ("3", "as printed"))
            self.assertEqual(row_of(self.ans[case])[2], "3")
            self.assertEqual(row_of(self.ans[case])[-1], "as printed")
            self.assertTrue(self.unchanged[case], case)
        self.assertEqual(self.calls, 0)

    def test_c05_brief_binds_a_disposition_to_its_own_value(self):
        f = dict(fact_id="b1", key="line.quantity", value="1000", raw_text="1,000")
        idx = {"b1": [dict(value="1000", raw_text="1,000", fact_key="docint.line.quantity",
                           verification_state="SOURCE_EXACT", provenance_chain=[])]}
        d = consumer.disposition(f, idx, role="line.quantity")                          # decided for '1000'
        x = consumer._brief("999", d)                                                    # serialized: another value
        self.assertEqual((x["effective_verification_state"], x["confirmed"], x["canonical_value"],
                          x["canonical_verification_state"]), ("UNVERIFIED", False, "1000", "SOURCE_EXACT"))
        self.assertIn(consumer.VALUE_DIFFERS, x["reasons"])
        for shown in ("1000", "1,000"):                                                  # accepted representations
            y = consumer._brief(shown, consumer.disposition(f, idx, role="line.quantity", displayed=shown))
            self.assertEqual((y["effective_verification_state"], y["confirmed"]), ("SOURCE_EXACT", True), shown)
        z = consumer._brief("1000.00", consumer.disposition(f, idx, role="line.quantity", displayed="1000.00"))
        self.assertFalse(z["confirmed"])                                                 # no new normalization
        u = consumer._brief("7", consumer.disposition({}, idx))                          # no canonical evidence
        self.assertEqual((u["confirmed"], u["reasons"]), (False, [consumer.UNAVAILABLE]))

    def test_c06_non_exact_canonical_and_role_never_become_exact(self):
        ev0 = [e.to_dict() for e in gef.case_evidence([self.docx], "cp")["facts"]]
        aid = self.docx["invoice"]["lines"][0]["fields"]["amount"]["fact_id"]
        for state in ("UNVERIFIED", "CONFLICTING"):                                      # canonical non-exact record
            ev = [dict(e, verification_state=state) if e["source_record_id"] == aid else e for e in ev0]
            a = consumer.compact_presentation(self.docx, ev)["items"][0]["fields"]["amount"]
            self.assertEqual((a["value"], a["effective_verification_state"], a["canonical_verification_state"],
                              a["confirmed"]), ("339", state, state, False), state)
        # B14 in the compact item: the genuine amount record relabelled quantity is never confirmed
        c = self.variant("quantity", dict(self.amount, fact_id="amt-as-qty", key="line.quantity"))
        ev = [e.to_dict() for e in gef.case_evidence([c], "cp")["facts"]]
        wq = consumer.compact_presentation(c, ev)["items"][0]["fields"]["quantity"]
        self.assertEqual((wq["confirmed"], wq["effective_verification_state"]), (False, "UNVERIFIED"))


if __name__ == "__main__":
    groups = {"W": W_Witnesses, "V": V_Valid, "X": X_Unsupported, "P": P_Preservation, "G": G_GrandTotalSummary, "U": U_UnitReadings, "E": E_EffectiveStatus, "C": C_CompactValueBinding}
    picked = [a for a in sys.argv[1:] if a in groups] or list(groups)
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(groups[g]) for g in picked)
    r = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if r.wasSuccessful() else 1)
