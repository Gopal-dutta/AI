"""DOCINT-P2.4 performance and resource controls -- every optimisation keeps its exact accepted result.

Offline maintained suite (no provider, no network, no case storage). Work counts and invariants, never wall-clock
thresholds (timing is measured by the separate benchmark harness). Fixtures: the reviewer's EXACT witnesses of the
common-validation suite (native.docx, single.xlsx, lanes.xlsx; sha256-checked there).

  L  locator indexes are operation memory (units 1.5 code, no version change): the <= 8 entry / 32 MiB ceiling met
     by retaining none, one index per card per operation scope, a forged / recycled scope key never served, no
     cross-card serving, every scoped answer equal to an unscoped one (P2.4 final mutable ownership closure)
  N  GEF `normalize`: the strptime pre-check returns exactly the earlier results (reference implementation inlined)
     over the witnesses' every value and cell text plus a seeded fuzz corpus, and tries no date format on text that
     cannot be a date
  S  the service's private copies: a warm read copies nothing it does not own, a reused card is independent of the
     store, history materialises the stored card unchanged, the work done per lifecycle step (unchanged / replaced /
     added / duplicate / removed / dependency version) is exactly what changed, two claims never share a store
  R  `state.reconcile(owned=)`: the default never mutates its input; owned=True gives the identical state
  Q  the DOCINT routes' JSON body: byte-identical to FastAPI's default encoding (headers included, real HTTP), and
     FastAPI's own path for anything that is not plain JSON
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_4_performance.py [L|N|S|R|Q ...]
"""
import _strptime
import copy
import json
import os
import random
import re
import shutil
import sys
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "frontend"))
import test_docint_p2_3_common_validation as cv  # noqa: E402  (exact witnesses)
from backend.docint import analysis, service, state, units  # noqa: E402
import backend.rag.evidence_foundation as EF  # noqa: E402

T = cv.T
MASK = ("time", "ingestion_timestamp")


def mask(o):
    if isinstance(o, dict):
        return {k: ("<m>" if k in MASK else mask(v)) for k, v in o.items()}
    return [mask(x) for x in o] if isinstance(o, list) else o


def canon(o):
    return json.dumps(mask(o), ensure_ascii=False, sort_keys=True, default=str)


def membership_states(card):
    return [[(m["unit_id"], m["status"]) for m in units.membership(card, f)] for f in card["facts"]]


class _Base(cv._Base):
    pass


# ── L: locator indexes are operation memory (the 8-entry / 32 MiB ceiling met by retaining none) ─────────────────
class L_LocatorCache(_Base):
    def tearDown(self):
        self.assertEqual(units.loc_cache_bytes(), 0)
        self.assertIsNone(units._open_scope())

    def test_l01_entry_bound_is_eight_nothing_retained(self):
        cards, sizes = [], []
        for _ in range(12):
            cc = copy.deepcopy(self.single)
            cards.append(cc)
            units.membership(cc, cc["facts"][0])
            sizes.append(units.loc_cache_bytes())
        self.assertEqual(sizes, [0] * 12)                                   # <= 8 entries: none retained
        self.assertFalse(hasattr(units, "_LOC_CACHE"))                       # no cross-operation store exists

    def test_l02_scoped_answer_equals_unscoped(self):
        for c in (self.single, self.lanes, self.docx):
            with units.locator_scope():
                hot = membership_states(c)                                   # one index for the operation
            ref = []
            for f in c["facts"]:
                ref.append([(m["unit_id"], m["status"]) for m in units.membership(c, f)])   # a fresh index each
            self.assertEqual(hot, ref)
        lu = self.docx["full_extraction"]["logical_units"]
        with units.locator_scope():
            loc1, _ = units._locator_of(lu, self.docx)
            loc2, _ = units._locator_of(lu, self.docx)
            self.assertIs(loc1, loc2)
        self.assertIsNot(units._locator_of(lu, self.docx)[0], loc1)          # never served after the operation

    def test_l03_byte_budget_never_exceeded(self):
        for _ in range(6):
            cc = copy.deepcopy(self.lanes)
            units.membership(cc, cc["facts"][0])
            self.assertLessEqual(units.loc_cache_bytes(), 32 * 1024 * 1024)
            self.assertEqual(units.loc_cache_bytes(), 0)

    def test_l04_oversized_entry_not_retained_but_answered(self):
        ref = membership_states(self.single)
        with units.locator_scope():
            got = membership_states(self.single)
        self.assertEqual(got, ref)

    def test_l05_recycled_id_never_serves_a_stale_entry(self):
        lu = self.docx["full_extraction"]["logical_units"]
        other = copy.deepcopy(self.single)
        with units.locator_scope():
            stale, sparts = units._locator_of(other["full_extraction"]["logical_units"], other)
            units._open_scope()[(id(lu), id(self.docx))] = (stale, sparts, other)   # same key, other objects
            loc, _ = units._locator_of(lu, self.docx)
            self.assertIs(loc.lu, lu)
            self.assertIsNot(loc, stale)
            self.assertIs(units._open_scope()[(id(lu), id(self.docx))][2], self.docx)

    def test_l06_clear_leaves_no_stale_counter(self):
        for c in (self.single, self.lanes):
            units._locator_of(c["full_extraction"]["logical_units"], c)
        units.clear_loc_cache()
        self.assertEqual(units.loc_cache_bytes(), 0)

    def test_l07_bounded_across_many_documents(self):
        peak_b = 0
        for i in range(40):
            cc = copy.deepcopy((self.single, self.lanes, self.docx)[i % 3])
            units.membership(cc, cc["facts"][-1])
            peak_b = max(peak_b, units.loc_cache_bytes())
        self.assertEqual(peak_b, 0)

    def test_l08_equal_content_cards_never_share_an_entry(self):
        a, b = copy.deepcopy(self.docx), copy.deepcopy(self.docx)
        ref = membership_states(a)
        # card b's source text is emptied: its own locator must say so, and card a must keep its own answer
        for p in b["full_extraction"]["pages"]:
            p["text"] = ""
        for t in b["full_extraction"]["tables"]:
            for row in t.get("rows") or []:
                for c in row:
                    c["text"], c["raw_text"] = "", ""
        with units.locator_scope():
            got_b = membership_states(b)
            self.assertEqual(membership_states(a), ref)
            self.assertIsNot(units._locator_of(a["full_extraction"]["logical_units"], a)[0],
                             units._locator_of(b["full_extraction"]["logical_units"], b)[0])
        self.assertNotEqual(got_b, ref)


# ── N: GEF normalize ──────────────────────────────────────────────────────────────────────────────────────────────
def _reference_normalize(value):
    """The accepted (P2.3) GEF normalize, verbatim except its name: every date format tried on every text."""
    if isinstance(value, bool):
        return dict(normalized_value=str(value).lower(), value_type="boolean", unit="")
    if isinstance(value, datetime):
        if value.time() == datetime.min.time():
            return dict(normalized_value=value.date().isoformat(), value_type="date", unit="")
        return dict(normalized_value=value.isoformat(), value_type="datetime", unit="")
    if isinstance(value, date):
        return dict(normalized_value=value.isoformat(), value_type="date", unit="")
    if isinstance(value, (int, Decimal)) or (isinstance(value, float) and value == value):
        return dict(normalized_value=EF._plain(Decimal(str(value))), value_type="number", unit="")
    text = str(value if value is not None else "").strip()
    if not text:
        return dict(normalized_value="", value_type="empty", unit="")
    for fmt in EF._DATE_FORMATS:
        try:
            return dict(normalized_value=datetime.strptime(text, fmt).date().isoformat(),
                        value_type="date", unit="")
        except ValueError:
            pass
    body = re.sub(r"/-$", "", text).strip()
    for pat, code in EF._CURRENCIES:
        m = re.fullmatch(r"(?:%s)\s*(.+?)|(.+?)\s*(?:%s)" % (pat, pat), body, re.I)
        n = EF._number((m.group(1) or m.group(2)).strip()) if m else None
        if n is not None:
            return dict(normalized_value=n, value_type="money", unit=code)
    n = EF._number(body)
    if n is not None:
        return dict(normalized_value=n, value_type="number", unit="")
    m = EF._UNIT_RE.match(body)
    if m and EF._number(m.group(1)) is not None:
        unit = m.group(2).lower().rstrip(".").replace(".", "")
        return dict(normalized_value=EF._number(m.group(1)),
                    value_type="number" if unit == "%" else "quantity", unit=unit)
    return dict(normalized_value=re.sub(r"\s+", " ", text), value_type="text", unit="")


class N_Normalize(_Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        vals = ["", " ", "05-03-2024", "5-3-2024", "05/03/2024", "05.03.2024", "2024-03-05", "2024-3-5",
                "05 Mar 2024", "5 march 2024", "05\tMar\t2024", "05\nMar 2024", "05  MAR  2024", "31-02-2024",
                "३१-०१-२०२४", "２０２４-０１-０５", "०५ Mar 2024", "2024-03-05 ", "05-03-24", "Mar 05 2024",
                "Rs. 1,234.50", "1,234.50", "INR 12", "12 kg", "7.5 HP", "18%", "12 Nos.", "339", "3", "-4",
                "₹ 5,00,000/-", "$ 10", "€3", "abc", "No. 12-34", "12.03", "1.2.3", "12/2024", "5 Mar", "Q-2024-05",
                "05-Mar-2024", "5/3/2024 10:00", "0-0-0000", "29-02-2023", "29-02-2024", "1 1 2024", "٠٥-٠٣-٢٠٢٤",
                " 05-03-2024", "05 Mar 2024", "12²", "²05-03-2024", True, 12, 3.5, float("nan"),
                Decimal("1.50"), date(2024, 3, 5), datetime(2024, 3, 5), datetime(2024, 3, 5, 9, 30), None]
        for c in (cls.single, cls.lanes, cls.docx):
            for f in c["facts"]:
                vals += [f.get("value"), f.get("raw_text"), f.get("normalized")]
            for t in c["full_extraction"]["tables"]:
                vals += [x.get("text") for row in t.get("rows") or [] for x in row]
        rnd = random.Random(20261209)
        alphabet = "0123456789-/. \tMarJanDecRs,%kg٠५"
        for _ in range(4000):
            vals.append("".join(rnd.choice(alphabet) for _ in range(rnd.randint(1, 14))))
        cls.values = vals

    def test_n01_identical_results(self):
        diffs = []
        for v in self.values:
            a, b = EF.normalize(v), _reference_normalize(v)
            if a != b:
                diffs.append((v, a, b))
        self.assertEqual(diffs, [])
        self.assertGreater(len(self.values), 4000)

    def test_n02_no_date_format_tried_on_non_date_text(self):
        calls = []
        real = _strptime._strptime_datetime

        def counting(cls, s, fmt="%a %b %d %H:%M:%S %Y"):
            calls.append(s)
            return real(cls, s, fmt)
        with patch.object(_strptime, "_strptime_datetime", counting):
            for v in ("CopperRotor", "Rs. 1,234.50", "339", "18%", "12kg", "abc-def", "Q/12"):
                EF.normalize(v)
            self.assertEqual(calls, [])
            self.assertEqual(EF.normalize("05-03-2024")["value_type"], "date")
            self.assertTrue(calls)


# ── S: the service's private copies and incremental work ──────────────────────────────────────────────────────────
class S_Service(_Base):
    def setUp(self):
        self.d = T / ("svc_" + self._testMethodName)
        shutil.rmtree(self.d, ignore_errors=True)
        (self.d / "up").mkdir(parents=True)
        self.env = patch.dict(os.environ, DOCINT_DIR=str(self.d / "store"))
        self.env.start()
        for p in (self.dp, self.sp, self.lp):
            shutil.copyfile(p, self.d / "up" / p.name)

    def tearDown(self):
        self.env.stop()

    def docs(self, *names):
        names = names or (self.dp.name, self.sp.name, self.lp.name)
        return [dict(name=n, path=str(self.d / "up" / n), sha256="") for n in names]

    def test_s01_warm_read_copies_nothing_it_does_not_own(self):
        service.analyse_documents("p24s", self.docs())
        with patch.object(service, "deepcopy", wraps=copy.deepcopy) as sdc, \
                patch.object(state, "deepcopy", wraps=copy.deepcopy) as tdc, \
                patch.object(service, "_private_copy", wraps=service._private_copy) as pc:
            r = service.analyse_documents("p24s", self.docs())
        self.assertEqual(sorted(r["stats"]["reused"]), sorted(d["name"] for d in self.docs()))
        self.assertEqual((sdc.call_count, tdc.call_count), (0, 0))
        self.assertEqual(pc.call_count, 3)                                # one private copy per reused card

    def test_s02_reused_card_is_independent_of_the_store(self):
        service.analyse_documents("p24s", self.docs())
        path = Path(service.store_path("p24s"))
        frozen = path.read_bytes()
        r = service.analyse_documents("p24s", self.docs(), persist=False)
        expect = canon(r["cards"])
        for c in r["cards"]:
            c["facts"].clear()
            c["full_extraction"]["pages"].clear()
        self.assertEqual(path.read_bytes(), frozen)
        again = service.analyse_documents("p24s", self.docs(), persist=False)
        self.assertEqual(canon(again["cards"]), expect)
        stored = json.loads(frozen)
        for rec in stored["documents"].values():
            cp = service._private_copy(rec["card"])
            self.assertEqual(cp, copy.deepcopy(rec["card"]))
            self.assertIsNot(cp, rec["card"])

    def test_s03_history_keeps_the_stored_card_unchanged(self):
        service.analyse_documents("p24s", self.docs())
        before = json.loads(Path(service.store_path("p24s")).read_text("utf-8"))
        old = {n: canon(rec["card"]) for n, rec in before["documents"].items()}
        service.analyse_documents("p24s", self.docs())                   # a warm read in between
        with patch.object(units, "UNITS_VERSION", units.UNITS_VERSION + "+p24-test"):
            r = service.analyse_documents("p24s", self.docs())
        self.assertEqual(len(r["stats"]["analysed"]), 3)
        after = json.loads(Path(service.store_path("p24s")).read_text("utf-8"))
        for vid, v in after["document_versions"].items():
            self.assertEqual(len(v["analysis_history"]), 2)
            self.assertEqual(canon(service.history_card(after, vid, 0)), old[v["filename"]])

    def test_s04_work_done_is_exactly_what_changed(self):
        def step(docs):
            with patch.object(service.analysis, "analyse_document", wraps=analysis.analyse_document) as ad:
                r = service.analyse_documents("p24s", docs)
            return ad.call_count, r["stats"]
        self.assertEqual(step(self.docs())[0], 3)
        self.assertEqual(step(self.docs())[0], 0)
        shutil.copyfile(self.sp, self.d / "up" / "copy_of_single.xlsx")
        n, st = step(self.docs() + self.docs("copy_of_single.xlsx"))
        self.assertEqual((n, st["analysed"]), (1, ["copy_of_single.xlsx"]))
        p = self.d / "up" / self.dp.name
        # replaced bytes (a DOCX with one more zip member: same printed content, different bytes)
        import zipfile
        with zipfile.ZipFile(p, "a") as z:
            z.writestr("customXml/p24.xml", "<p24/>")
        n, st = step(self.docs() + self.docs("copy_of_single.xlsx"))
        self.assertEqual((n, st["analysed"]), (1, [self.dp.name]))
        n, st = step(self.docs())
        self.assertEqual((n, st["dropped"]), (0, ["copy_of_single.xlsx"]))
        with patch.object(service.invoice, "PARSER_VERSION", service.invoice.PARSER_VERSION + "+p24-test"):
            self.assertEqual(step(self.docs())[0], 3)
        store = json.loads(Path(service.store_path("p24s")).read_text("utf-8"))
        statuses = sorted(v["status"] for v in store["document_versions"].values())
        self.assertEqual(statuses, ["ACTIVE", "ACTIVE", "ACTIVE", "REMOVED", "SUPERSEDED"])

    def test_s05_two_claims_never_share_a_store(self):
        a = service.analyse_documents("p24a", self.docs(self.dp.name))
        b = service.analyse_documents("p24b", self.docs(self.dp.name))
        self.assertNotEqual(service.store_path("p24a"), service.store_path("p24b"))
        self.assertNotEqual(a["cards"][0]["document_version_id"], b["cards"][0]["document_version_id"])
        self.assertTrue(all(f["claim_id"] == "p24b" for f in b["evidence_facts"]))
        r = service.analyse_documents("p24a", self.docs(self.dp.name))
        self.assertEqual(r["stats"]["reused"], [self.dp.name])


# ── R: reconcile ownership ────────────────────────────────────────────────────────────────────────────────────────
class R_Reconcile(_Base):
    def test_r01_default_never_mutates_owned_equal(self):
        from backend.docint import gef
        cards = [copy.deepcopy(self.docx), copy.deepcopy(self.lanes)]
        ev = gef.case_evidence(cards, "p24r")
        prev = state.reconcile(None, ev, copy.deepcopy(cards), [], 1)
        ev2 = gef.case_evidence(cards[:1], "p24r")
        snap = canon(prev)
        a = state.reconcile(prev, ev2, copy.deepcopy(cards[:1]), [], 2)
        self.assertEqual(canon(prev), snap)                              # default: input untouched
        mine = json.loads(json.dumps(prev))
        b = state.reconcile(mine, ev2, copy.deepcopy(cards[:1]), [], 2, owned=True)
        self.assertIs(b, mine)
        self.assertEqual(canon(a), canon(b))


# ── Q: the DOCINT routes' JSON body ───────────────────────────────────────────────────────────────────────────────
class Q_Json(_Base):
    def test_q01_bytes_equal_fastapi_default(self):
        import backend.api.query as api
        from fastapi.encoders import jsonable_encoder
        from fastapi.responses import JSONResponse
        payloads = [dict(a=1, b=[1, 2.5, None, True], c={"x": "ñ ₹ 金"}, d=(1, 2), e={1: "int key", True: "b"}),
                    dict(card=self.docx), dict(cards=[self.single, self.lanes], s="quote \" and \\ and \n"),
                    [1, "two", {"three": [3.0, -0.0, 1e300]}], {}, [], "text", 12]
        for p in payloads:
            r = api._docint_json(p)
            self.assertEqual(r.body, JSONResponse(jsonable_encoder(p)).body)
            self.assertEqual(r.media_type, "application/json")

    def test_q02_anything_else_takes_fastapi_path(self):
        import backend.api.query as api
        for p in (dict(v=Decimal("1.5")), dict(v=date(2024, 1, 1)), dict(v={1, 2}), dict(v=float("nan")),
                  dict(v=float("inf")), dict(_sa_key=1), dict(v="_sa looks like a key"), dict(v=b"x"),
                  dict(v=Path("x"))):
            self.assertIs(api._docint_json(p), p)

    def test_q03_real_routes_identical_bytes_and_headers(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        up, store = T / "uploads_q", T / "store_q"
        (up / "pq").mkdir(parents=True, exist_ok=True)
        for p in (self.dp, self.lp):
            shutil.copyfile(p, up / "pq" / p.name)
        app = FastAPI()
        app.include_router(api.router)
        out = {}
        with patch.dict(os.environ, DOCINT_DIR=str(store), UPLOAD_DIR=str(up)), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                patch.object(api, "save_message"), TestClient(app) as client:
            client.get("/docint/pq")
            for fast in (True, False):
                ctx = patch.object(api, "_docint_json", lambda p: p) if not fast else patch.dict({})
                with ctx:
                    out[fast] = [client.get("/docint/pq"), client.get("/docint/pq", params={"persist": False}),
                                 client.get("/docint/pq/document", params={"name": self.dp.name}),
                                 client.get("/docint/pq/document", params={"name": "missing.pdf"})]
            self.assertEqual(provider.call_count, 0)
        for a, b in zip(out[True], out[False]):
            self.assertEqual(a.status_code, b.status_code)
            self.assertEqual(a.content, b.content)
            self.assertEqual(a.headers.get("content-type"), b.headers.get("content-type"))
            self.assertEqual(a.headers.get("content-length"), b.headers.get("content-length"))
        self.assertEqual([r.status_code for r in out[True]], [200, 200, 200, 404])

    def test_q04_direct_callers_keep_the_dict_and_routes_keep_their_parameters(self):
        import asyncio
        import backend.api.query as api
        from fastapi import FastAPI, HTTPException
        up, store = T / "uploads_q4", T / "store_q4"
        (up / "pq4").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.dp, up / "pq4" / self.dp.name)
        with patch.dict(os.environ, DOCINT_DIR=str(store), UPLOAD_DIR=str(up)):
            bulk = asyncio.run(api.docint_case("pq4", persist=False))
            one = asyncio.run(api.docint_document("pq4", name=self.dp.name, persist=False))
            with self.assertRaises(HTTPException):
                asyncio.run(api.docint_document("pq4", name="missing.pdf", persist=False))
        self.assertIsInstance(bulk, dict)
        self.assertEqual(len(bulk["cards"]), 1)
        self.assertEqual(one["identification"]["name"], self.dp.name)
        app = FastAPI()
        app.include_router(api.router)
        paths = app.openapi()["paths"]
        params = {p: sorted((x["name"], x["in"], x.get("required", False)) for x in paths[p]["get"]["parameters"])
                  for p in ("/docint/{session_id}", "/docint/{session_id}/document")}
        self.assertEqual(params, {
            "/docint/{session_id}": [("persist", "query", False), ("session_id", "path", True)],
            "/docint/{session_id}/document": [("name", "query", True), ("persist", "query", False),
                                              ("session_id", "path", True)]})
        self.assertEqual({p: paths[p]["get"]["operationId"] for p in params},
                         {"/docint/{session_id}": "docint_case_docint__session_id__get",
                          "/docint/{session_id}/document": "docint_document_docint__session_id__document_get"})


if __name__ == "__main__":
    groups = {"L": L_LocatorCache, "N": N_Normalize, "S": S_Service, "R": R_Reconcile, "Q": Q_Json}
    picked = [a for a in sys.argv[1:] if a in groups] or list(groups)
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(groups[g]) for g in picked)
    r = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if r.wasSuccessful() else 1)
