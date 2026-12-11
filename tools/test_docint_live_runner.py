"""IA-12: the live model-assisted QA runner's fail-closed contract, offline (an injected HTTP double; every socket
blocked; no backend, no provider). Never authorises or performs a live run."""
import json
import os
import socket
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import docint_live_qa_runner as L  # noqa: E402


def _no_socket(*a, **k):
    raise AssertionError("network transport attempted in an offline suite")


socket.socket.connect = _no_socket
socket.create_connection = _no_socket

SHA_A, SHA_B = "a" * 64, "b" * 64
MANIFEST = {"invoice.pdf": SHA_A, "po.xlsx": SHA_B}


class Double:
    """GET /api/docint/{sid}, GET /api/llm/ledger/{sid}, POST /api/docint/{sid}/ask -- scripted."""

    def __init__(self, cards=None, ledger_case="S1", spend_per_call=0.01, unknown=0, invoked=True, complete=True,
                 rows_per_call=1, ledger_fail_after=None, ask_error=None, replies=None):
        self.cards = MANIFEST if cards is None else cards
        self.ledger_case, self.spend, self.unknown = ledger_case, spend_per_call, unknown
        self.invoked, self.complete, self.rows_per_call = invoked, complete, rows_per_call
        self.ledger_fail_after, self.ask_error, self.replies = ledger_fail_after, ask_error, replies or []
        self.asks, self.gets, self.spent, self.rows = [], [], 0.0, 0

    def get(self, url, timeout=60):
        self.gets.append(url)
        if "/api/llm/ledger/" in url:
            if self.ledger_fail_after is not None and len(self.asks) >= self.ledger_fail_after:
                raise OSError("ledger down")
            return 200, dict(case=self.ledger_case, total=dict(cost_usd=self.spent, calls=self.rows,
                                                               unknown_cost_attempts=self.unknown))
        return 200, dict(cards=[dict(identification=dict(name=n, sha256=s)) for n, s in self.cards.items()],
                         not_processed=[])

    def post(self, url, body, timeout=600):
        self.asks.append(dict(url=url, body=body))
        if self.ask_error:
            raise self.ask_error
        reply = self.replies[len(self.asks) - 1] if len(self.asks) <= len(self.replies) else None
        asst = (reply or {}).get("assisted") or dict(invoked=self.invoked, provider_complete=self.complete)
        if asst.get("invoked"):
            self.spent += (reply or {}).get("spend", self.spend)
            self.rows += self.rows_per_call
        return 200, dict(status="ANSWERED", answer="a", citations=[], mode="MODEL_ASSISTED_EVIDENCE_QA",
                         assisted=asst, provider_calls=1 if asst.get("invoked") else 0, documents=body.get("documents"))


class Runner(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.qs = [dict(id="Q%d" % i, question="Question %d?" % i) for i in range(1, 4)]
        self.qs[1]["documents"] = ["po.xlsx"]

    def args(self, **kw):
        qp, mp = os.path.join(self.dir, "q.json"), os.path.join(self.dir, "m.json")
        for path, value in ((qp, kw.pop("questions", self.qs)), (mp, kw.pop("manifest", MANIFEST))):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(value, f)
        a = dict(base="http://127.0.0.1:8000", session="S1", questions=qp, manifest=mp, authorized_by="OFFLINE TEST",
                 max_questions=10, max_usd=0.5, max_usd_per_request=0.05, out=os.path.join(self.dir, "out.json"))
        a.update(kw)
        return types.SimpleNamespace(**a)

    def go(self, d, **kw):
        rec = L.run(self.args(**kw), http=d)
        with open(os.path.join(self.dir, "out.json"), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["ask_calls"], len(d.asks))           # the record is the truth of what was sent
        return rec

    def test_question_cap_counts_every_attempt(self):
        d = Double()
        rec = self.go(d, max_questions=1)
        self.assertEqual(len(d.asks), 1)                             # no uncounted probe: 1 means one ask
        self.assertEqual(rec["stopped"], "MAX_QUESTIONS_REACHED")

    def test_invalid_limits_refused_before_any_call(self):
        for kw in (dict(max_questions=0), dict(max_questions=-1), dict(max_usd=0.0), dict(max_usd=float("nan")),
                   dict(max_usd=float("inf")), dict(max_usd_per_request=0.0), dict(max_usd_per_request=0.6),
                   dict(max_questions=True), dict(authorized_by=" ")):
            d = Double()
            rec = self.go(d, **kw)
            self.assertTrue(rec["refused"], kw)
            self.assertEqual((len(d.asks), len(d.gets)), (0, 0), kw)

    def test_non_loopback_base_refused(self):
        for base in ("http://10.0.0.5:8000", "https://127.0.0.1:8000", "http://example.com"):
            d = Double()
            self.assertIn("BASE_NOT_LOOPBACK", self.go(d, base=base)["refused"])
            self.assertEqual(len(d.gets), 0)

    def test_wrong_session_documents_refused(self):
        for cards in ({"other.pdf": SHA_A}, {"invoice.pdf": SHA_A}, {"invoice.pdf": SHA_B, "po.xlsx": SHA_B},
                      dict(MANIFEST, **{"extra.txt": "c" * 64})):
            d = Double(cards=cards)
            self.assertIn("SESSION_DOCUMENTS_MISMATCH", self.go(d)["refused"])
            self.assertEqual(len(d.asks), 0)

    def test_question_documents_outside_manifest_refused(self):
        qs = [dict(id="Q1", question="x?", documents=["unknown.pdf"])]
        d = Double()
        self.assertIn("QUESTION_DOCUMENTS_NOT_IN_MANIFEST", self.go(d, questions=qs)["refused"])
        self.assertEqual((len(d.asks), len(d.gets)), (0, 0))

    def test_malformed_questions_and_manifest_refused(self):
        for kw in (dict(questions=[]), dict(questions=[dict(id="Q1")]), dict(questions=[dict(id="Q", question="a"),
                                                                                         dict(id="Q", question="b")]),
                   dict(manifest={}), dict(manifest={"a.pdf": "short"})):
            d = Double()
            self.assertTrue(self.go(d, **kw)["refused"], kw)
            self.assertEqual(len(d.asks), 0)

    def test_ledger_unavailable_or_unknown_refused(self):
        d = Double(ledger_fail_after=0)
        self.assertIn("LEDGER_UNAVAILABLE", self.go(d)["refused"])
        d = Double(unknown=1)
        self.assertIn("UNKNOWN_COST", self.go(d)["refused"])
        d = Double(ledger_case="unrelated_case")
        self.assertIn("LEDGER_CASE_MISMATCH", self.go(d)["refused"])
        self.assertEqual(len(d.asks), 0)

    def test_readiness_needs_invoked_and_complete(self):
        for invoked, complete in ((True, False), (False, False)):
            d = Double(invoked=invoked, complete=complete)
            rec = self.go(d)
            self.assertEqual(len(d.asks), 1)
            self.assertTrue(rec["stopped"].startswith("NOT_READY"), rec["stopped"])
            self.assertTrue(rec["attempts"][0]["readiness"])

    def test_later_provider_failure_stops_and_scope_refusal_continues(self):
        d = Double(replies=[None, dict(assisted=dict(invoked=False, reason="SCOPE_REFUSED")),
                            dict(assisted=dict(invoked=True, provider_complete=False, failure="TIMEOUT"))])
        rec = self.go(d)
        self.assertEqual(len(d.asks), 3)
        self.assertTrue(rec["stopped"].startswith("PROVIDER_INCOMPLETE"), rec["stopped"])
        d = Double(replies=[None, dict(assisted=dict(invoked=False, reason="ASSISTED_QA_DISABLED"))])
        self.assertTrue(self.go(d)["stopped"].startswith("NOT_INVOKED"))

    def test_unknown_spend_fails_closed_after_a_call(self):
        d = Double(ledger_fail_after=1)                              # ledger unreadable after the first ask
        rec = self.go(d)
        self.assertEqual(len(d.asks), 1)
        self.assertTrue(rec["stopped"].startswith("UNKNOWN_COST"))
        d = Double(rows_per_call=0)                                  # invoked, but no row for this session
        rec = self.go(d)
        self.assertEqual(len(d.asks), 1)
        self.assertIn("no ledger row", rec["stopped"])

    def test_worst_case_reservation_before_each_request(self):
        d = Double(spend_per_call=0.05)
        rec = self.go(d, max_usd=0.10, max_usd_per_request=0.06)
        self.assertEqual(len(d.asks), 1)                             # 0.05 spent + 0.06 reserved > 0.10 cap
        self.assertTrue(rec["stopped"].startswith("BUDGET_RESERVATION_EXCEEDS_CAP"))

    def test_request_above_reservation_stops(self):
        d = Double(spend_per_call=0.08)
        rec = self.go(d, max_usd=0.5, max_usd_per_request=0.05)
        self.assertEqual(len(d.asks), 1)
        self.assertTrue(rec["stopped"].startswith("REQUEST_EXCEEDED_RESERVATION"))

    def test_transport_failure_recorded_and_stops(self):
        d = Double(ask_error=ConnectionError("refused"))
        rec = self.go(d)
        self.assertEqual(len(d.asks), 1)
        self.assertEqual(rec["attempts"][0]["error"], "TRANSPORT_FAILED: ConnectionError")

    def test_complete_run_records_scope_and_context(self):
        d = Double()
        rec = self.go(d)
        self.assertEqual((len(d.asks), rec["stopped"], rec["refused"]), (3, "", ""))
        self.assertEqual(d.asks[1]["body"], dict(question="Question 2?", assisted=True, documents=["po.xlsx"]))
        self.assertNotIn("documents", d.asks[0]["body"])
        self.assertEqual(rec["documents"], MANIFEST)
        self.assertEqual([a["spend_usd"] for a in rec["attempts"]], [0.01, 0.01, 0.01])
        self.assertAlmostEqual(rec["run_spend_usd"], 0.03)


if __name__ == "__main__":
    unittest.main(verbosity=2)
