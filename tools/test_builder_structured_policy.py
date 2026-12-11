"""Structured policy data in the Report Builder, offline.

The surveyor sees Sum Insured and Excess as TABLES of plain values -- never the
JSON (or a Python repr) behind them -- in Fire AND Engineering; editing a cell
changes THAT structured record, every other key of the row kept; the record the
Builder posts is the record the renderers print.

Two layers: the pure helpers (frontend/views/report/policy.py, payload.py) and
the REAL Builder (Streamlit AppTest of frontend/app.py, the backend stubbed at
the HTTP edge -- requests.get / post / delete -- with the fields the backend's
own GET /report/prefetch hands over for a synthetic Fire and Engineering case).
Zero network / provider calls.
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from tools import _report_quality_fixture as FX  # noqa: E402

TMP = FX.tmpdir("builder_policy_")
FX.offline(TMP)

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("  FAIL", msg)


_JSONISH = re.compile(r'^\s*[\[{]|"\w+"\s*:|\{\s*\'')


def looks_like_json(v) -> bool:
    return bool(_JSONISH.search(str(v or "")))


# ── the backend's own hand-over for both departments ─────────────────────────
fire = FX.fire_case()
HF = FX.Harness(fire, "zqx_builder_fire")
HF.prepare_narrative()
fire_handed = HF.handed()
eng = FX.eng_case()
HE = FX.Harness(eng, "zqx_builder_eng")
HE.prepare_narrative()
eng_handed = HE.handed()

from views.report import policy as POL           # noqa: E402
from views.report import items as ITEMS          # noqa: E402
from views.report import payload as PAY           # noqa: E402
from views.report.schema import field_sections   # noqa: E402

# ── 1-5  no visible field exposes its backing JSON ───────────────────────────
for dept, handed, rtype, sub in (("Fire", fire_handed, "ILA", "Fire"),
                                 ("Engineering", eng_handed, "ILA", "WTG"),
                                 ("Engineering", eng_handed, "FSR", "WTG")):
    for sec, items in field_sections(rtype, sub, dept).items():
        for key, label in items:
            if key in POL.FIRE_ROW_TABLES:
                cells = POL.fire_row_view(key, handed.get(key))
                ok(cells and not any(looks_like_json(a) or looks_like_json(b) for a, b in cells),
                   f"{dept} {key}: shown as plain table cells, never JSON")
            elif key == "co_insurance_rows":
                continue                                 # its own table editor
            elif key == ITEMS.KEY:
                cells = ITEMS.view(handed.get(key))
                ok(cells and not any(looks_like_json(c) for row in cells for c in row),
                   f"{dept} {rtype} {key}: shown as plain table cells, never JSON")
            else:
                ok(not looks_like_json(handed.get(key)),
                   f"{dept} {rtype} '{label}' ({key}) shows no JSON / repr: {str(handed.get(key))[:60]!r}")
si_cells = POL.fire_row_view("fire_si_rows", fire_handed["fire_si_rows"])
ok(len(si_cells) == 7, "1 Fire SI: every applicable schedule row is a table row")
ex_cells = POL.fire_row_view("fire_excess_rows", fire_handed["fire_excess_rows"])
ok([a for a, _ in ex_cells] == [r["claim_type"] for r in FX.FIRE_EXCESS],
   "2 Fire Excess: one row per applicable excess")
ok(POL.FIRE_ROW_TABLES["fire_si_rows"][2:4] == ("Insured Interest / Section", "Sum Insured")
   and POL.FIRE_ROW_TABLES["fire_excess_rows"][2:4] == ("Excess Type / Applicability",
                                                        "Applicable Excess"),
   "table headings as specified")
ok(not looks_like_json(eng_handed.get("policy_excess")) and
   not looks_like_json(eng_handed.get("deductible_excess")), "4 Engineering excess: plain text")

# ── a cell edit changes that record, every other key kept ────────────────────
rows = POL.json_rows(fire_handed["fire_si_rows"])
edited = POL.fire_rows_with_edit(rows, 1, "Stock of New Cars (QA)", "5,01,00,000", "fire_si_rows")
ok(edited[1]["description"] == "Stock of New Cars (QA)" and edited[1]["amount"] == "5,01,00,000",
   "the edited cells")
ok({k: v for k, v in edited[1].items() if k not in ("description", "amount")} ==
   {k: v for k, v in rows[1].items() if k not in ("description", "amount")},
   "metadata of the edited row kept (section, source, pages, sl_no, level, kind, relevance)")
ok(edited[0] == rows[0] and edited[2:] == rows[2:], "every other row untouched")

# Engineering: payload rebuild keeps the whole row and refreshes the amount
ers = json.loads(eng_handed["si_ai_rows"])
merged = {"si_ai_rows": eng_handed["si_ai_rows"], "si_ai_row_1": "1,25,00,00,000"}
out = json.loads(PAY._si_rows_for_payload(merged, set()))
ok(out[1]["amount"] == "1,25,00,00,000" and
   {k: v for k, v in out[1].items() if k != "amount"} == {k: v for k, v in ers[1].items() if k != "amount"},
   "3 Engineering SI: the payload refreshes the amount and keeps the row")

# ── the REAL Builder (AppTest) ───────────────────────────────────────────────
CALLS = []


def _route(method, url, **kw):
    path = url.split("/api", 1)[-1].split("?")[0]
    CALLS.append((method, path))
    if path == "/health":
        return {"status": "ok", "llm_available": True, "mode": "cloud", "provider": "x",
                "models": ["m"], "llm_failures": 0, "degraded": False}
    if path == "/credits":
        return {"budget_usd": 25, "spent_usd": 1, "left_usd": 24, "low": False, "exhausted": False,
                "degraded": False, "llm_failures": 0}
    if path == "/workspaces":
        return {"workspaces": ["zqx_builder_fire"]}
    if path == "/case/list":
        return {"cases": []}
    if path.startswith("/workspace/") and path.endswith("/files"):
        return {"files": [{"name": "Policy.pdf", "indexed": True, "fields": 3}]}
    if path.startswith("/overrides/") and path.endswith("/clauses"):
        return {"candidates": [], "selections": []}
    if path.startswith("/overrides/"):
        return {"overrides": {}, "field_overrides": {}, "header_overrides": {}}
    if path.startswith("/photos"):
        return {"photos": []}
    return {}


class _Resp:
    status_code = 200
    content = b"%PDF-1.4 stub"
    headers = {}

    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._d


import requests  # noqa: E402
requests.get = lambda url, **kw: _Resp(_route("GET", url, **kw))
requests.post = lambda url, **kw: _Resp(_route("POST", url, **kw))
requests.delete = lambda url, **kw: _Resp(_route("DELETE", url, **kw))


def app(dept, fields, sub):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "frontend" / "app.py"), default_timeout=120)
    at.session_state["session_id"] = "zqx_builder_fire" if dept == "Fire" else "zqx_builder_eng"
    for k, v in {"page": "report", "rb_step": 3, "rb_department": dept, "rb_report_type": "ILA",
                 "rb_sub_type": sub, "rb_prefetch_status": "ready",
                 "rb_fields": copy.deepcopy(fields)}.items():
        at.session_state[k] = v
    at.run()
    return at


def shown_values(at):
    return [str(w.value or "") for w in list(at.text_input) + list(at.text_area)]


try:
    at = app("Fire", fire_handed, "Fire")
    ok(not at.exception, "Fire Builder renders: %s" % [str(e.value)[:160] for e in at.exception])
    vals = shown_values(at)
    ok(not any(looks_like_json(v) for v in vals),
       "5 Fire Builder: no visible widget holds JSON: %s" % [v[:50] for v in vals if looks_like_json(v)])
    ok(any(v == "5,00,00,000" for v in vals), "Fire SI amount is an editable cell")
    ok(any("Stock of New" in v for v in vals), "Fire SI description is an editable cell")
    ok(any("5% of claim amount" in v.lower() for v in vals) or
       any("5% OF CLAIM AMOUNT" in v for v in vals), "Fire excess text is an editable cell")
    # edit one SI amount, one SI description and the excess, through the widgets
    by_key = {w.key: w for w in list(at.text_input) + list(at.text_area)}
    k_amt = next(k for k in by_key if k.startswith("_fr_fire_si_rows_b_1_"))
    k_desc = next(k for k in by_key if k.startswith("_fr_fire_si_rows_a_1_"))
    k_ex = next(k for k in by_key if k.startswith("_fr_fire_excess_rows_b_0_"))
    by_key[k_amt].set_value("5,02,00,000")
    by_key[k_desc].set_value("Stock of New Cars QAEDIT")
    by_key[k_ex].set_value("QA excess 5% of claim subject to minimum Rs. 12,000")
    at.run()
    after = json.loads(at.session_state["rb_fields"]["fire_si_rows"])
    ok(after[1]["amount"] == "5,02,00,000" and after[1]["description"] == "Stock of New Cars QAEDIT",
       "Builder SI cell edits land in the structured record")
    ok(after[1].get("source_file") == FX.FIRE_POLICY_FILE and after[1].get("sl_no") == "2",
       "Builder edit keeps the row's metadata")
    exa = json.loads(at.session_state["rb_fields"]["fire_excess_rows"])
    ok(exa[0]["text"].startswith("QA excess") and exa[0].get("section"), "Builder excess edit lands, metadata kept")
    # ONE widget per fact: a Common information edit of the claim number reaches rb_header
    cf = next((w for w in at.text_input if w.key == "cf_insurer_claim_no"), None)
    ok(cf is not None, "the Common information card shows the claim number")
    if cf is not None:
        cf.set_value("SYN-CLM-EDITED-7")
        at.run()
        ok(at.session_state["rb_header"].get("insurer_claim_no") == "SYN-CLM-EDITED-7",
           "8 the Common-card claim-number edit is not overwritten by a second widget")
        ok(not any(w.key == "fire_hdr_insurer_claim_no" for w in at.text_input),
           "no duplicate claim-number widget in the Fire header")
    at2 = app("Engineering", eng_handed, "WTG")
    ok(not at2.exception, "Engineering Builder renders: %s" % [str(e.value)[:160] for e in at2.exception])
    vals2 = shown_values(at2)
    ok(not any(looks_like_json(v) for v in vals2),
       "Engineering Builder: no visible widget holds JSON: %s" % [v[:50] for v in vals2 if looks_like_json(v)])
    ok(any(v == "1,20,00,00,000" for v in vals2), "Engineering SI amount is an editable cell")
except ImportError as e:                                  # streamlit missing: say so, do not pass
    ok(False, "AppTest unavailable: %s" % e)

ok(FX.NET["calls"] == 0, "zero network / provider calls")
ok(all(m in ("GET", "POST", "DELETE") for m, _ in CALLS), "HTTP stubbed only")
print(f"\nbuilder structured policy: {CHECKS} checks, {len(FAILS)} failed")
sys.exit(1 if FAILS else 0)
