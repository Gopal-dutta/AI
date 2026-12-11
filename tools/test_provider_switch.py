"""Focused provider switch, strict schemas and spending reservations; no network."""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def no_network(*args, **kwargs):
    raise AssertionError("network forbidden in provider switch tests")


socket.socket.connect = socket.socket.connect_ex = socket.create_connection = no_network

import httpx
import jsonschema
from backend.llm import router as R
from backend.policy_engine import mapping as MP


class ProviderSwitch(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        cfg = dict(_PROVIDER="openai", _MODE="cloud", _OPENAI_KEY="offline-placeholder",
                   _ANTHROPIC_KEY="offline-placeholder", _OA_RETRIES=3, _OA_FORCE_RESP=False,
                   _LEDGER_DIR=Path(self.temp.name), _LEDGER_ON=True)
        for name, value in cfg.items():
            self.enterContext(patch.object(R, name, value))
        self.enterContext(patch.object(R, "get_credit_status", return_value={
            "exhausted": False, "spent_usd": 0.0, "budget_usd": 100.0}))
        self.spend = self.enterContext(patch.object(R, "_record_spend", return_value=0.0))
        self.enterContext(patch.object(R, "_read_spend", return_value=0.0))
        self.enterContext(patch.object(R.time, "sleep"))
        self.rows = []
        self.enterContext(patch.object(R, "record_case_call", side_effect=lambda m, t, r: self.rows.append(r)))
        R._reserved["usd"] = 0.0
        self.post = self.enterContext(patch.object(httpx, "post"))

    def tearDown(self):
        self.assertAlmostEqual(R._reserved["usd"], 0.0)

    def response(self, text="hello", status=200, body=None):
        return httpx.Response(status, request=httpx.Request("POST", "https://offline.invalid"),
                              json=body if body is not None else {
                                  "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                                  "usage": {"prompt_tokens": 100, "completion_tokens": 20}})

    def test_env_selection(self):
        env = (Path(__file__).resolve().parents[1] / ".env").read_text(encoding="utf-8")
        provider = next(line for line in env.splitlines() if line.startswith("CLOUD_LLM_PROVIDER="))
        self.assertEqual(provider, "CLOUD_LLM_PROVIDER=openai")
        self.assertEqual(R.get_router().get_provider(), "openai")

    def test_every_tier_and_entry_point_uses_openai(self):
        self.post.return_value = self.response()
        with patch.object(R, "_claude_complete", side_effect=AssertionError("Anthropic fallback")):
            for task in ("chunk", "fast", "classify", "deep", "summary"):
                self.assertEqual(R.get_router().cached_complete("p", "c", task=task), "hello")
                self.assertEqual(self.post.call_args.kwargs["json"]["model"], R.task_model(task))
            self.assertEqual(R.get_router().complete("p"), "hello")
            self.assertEqual(R.get_router().chat([{"role": "user", "content": "p"}]), "hello")
        self.assertTrue(all(r["provider"] == "openai" for r in self.rows))

    def test_invalid_provider_and_missing_key_fail_before_transport(self):
        with patch.object(R, "_PROVIDER", "typo"):
            with self.assertRaises(ValueError):
                R._cloud_complete("p")
            with self.assertRaises(ValueError):
                R.task_model()
        with patch.object(R, "_OPENAI_KEY", ""):
            self.assertEqual(R._cloud_complete("p"), "")
        self.post.assert_not_called()

    def test_budget_blocks_and_counts_inflight_reservations(self):
        R.get_credit_status.return_value["budget_usd"] = 0.1
        self.assertTrue(R.admit_spend(0.06))
        self.assertFalse(R.admit_spend(0.06))
        R.release_spend(0.06)
        R.get_credit_status.return_value["budget_usd"] = 0.000001
        for provider in ("openai", "anthropic"):
            with patch.object(R, "_PROVIDER", provider):
                self.assertEqual(R._cloud_complete("p"), "")
        self.post.assert_not_called()

    def test_retry_releases_before_backoff_and_settles_once(self):
        self.post.side_effect = [self.response(status=429), self.response()]
        R.time.sleep.side_effect = lambda *_: self.assertAlmostEqual(R._reserved["usd"], 0.0)
        self.assertEqual(R._openai_complete("p"), "hello")
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.spend.call_count, 1)
        self.assertEqual([r["attempt"] for r in self.rows], [1, 2])

    def test_errors_malformed_refusal_and_missing_usage(self):
        for response in (self.response(status=400), self.response(body=[]),
                         self.response(body={"choices": [{"message": {"refusal": "no"}}],
                                             "usage": {"prompt_tokens": 10, "completion_tokens": 2}})):
            self.post.reset_mock()
            self.post.side_effect = None
            self.post.return_value = response
            self.assertEqual(R._openai_complete("p"), "")
            self.assertEqual(self.post.call_count, 1)
            self.assertEqual(R._reserved["usd"], 0.0)
        self.post.return_value = self.response(body={"choices": [{"message": {"content": "hello"}}]})
        self.spend.reset_mock()
        self.assertEqual(R._openai_complete("p"), "hello")
        self.assertIsNone(self.rows[-1]["cost_usd"])
        self.assertEqual(self.rows[-1]["cost_status"], "unknown")
        self.spend.assert_not_called()

    def test_structured_output_both_endpoints_and_policy_schema(self):
        request = {"event_id": "E1", "records": [{"id": "iv1", "type": "insured_value"}]}
        schema = MP.output_schema(request)
        original = copy.deepcopy(schema)
        wire = R._openai_schema(schema)
        answer = {"event_id": "E1", "records": [{"id": "iv1", "answer": "uncertain",
                  "claim_ids": [], "reason": "unknown", "maps_affected_subject": None, "subject_ids": None}]}
        jsonschema.validate(answer, wire)
        # P9 treats nullable optional fields as absent, retaining its strict parser.
        parsed, err = MP.parse_reply(json.dumps(answer))
        self.assertFalse(err)
        self.assertIsNone(parsed["records"][0]["maps_affected_subject"])
        for responses in (False, True):
            with patch.object(R, "_OA_FORCE_RESP", responses):
                text = json.dumps(answer)
                self.post.return_value = (self.response(body={"status": "completed", "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": text}]}],
                    "usage": {"input_tokens": 100, "output_tokens": 20}}) if responses else self.response(text))
                self.assertEqual(R._cloud_complete("p", task="classify", output_schema=schema), text)
                body = self.post.call_args.kwargs["json"]
                fmt = body["text"]["format"] if responses else body["response_format"]["json_schema"]
                self.assertTrue(fmt["strict"])
                self.assertEqual(fmt["schema"], wire)
        self.assertEqual(schema, original)
        self.assertEqual(wire["$defs"]["trigger"]["required"], list(wire["$defs"]["trigger"]["properties"]))

    def test_prices_and_historical_attribution(self):
        self.assertEqual(R._price_key("gpt-6-sol"), "gpt-6-sol")
        self.assertEqual(R._price_key("gpt-6-sol-2026-10-01"), "gpt-6-sol")
        self.assertEqual(R._price_key("gpt-5.999-unknown"), "")
        self.assertEqual(R._price_key("gpt-6-solution"), "")
        self.assertEqual(R.provider_of("claude-sonnet-4-6"), "anthropic")
        self.assertEqual(R.provider_of(""), "unknown")
        cost = R.estimate_token_cost("gpt-6-sol", 1000, 500, 20, 200)
        self.assertAlmostEqual(cost, (300 * 2 + 500 * .2 + 200 * 2 * 1.25 + 20 * 10) / 1e6)
        self.assertGreaterEqual(R.worst_case_cost("gpt-6-sol", 1000, 20), cost)


if __name__ == "__main__":
    unittest.main()
