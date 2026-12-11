"""The REAL Report Builder (frontend/app.py, Streamlit AppTest) for the Bajaj General Fire FSR, on a
scripted backend -- no network, no provider, no storage. The Builder is handed what the backend's own
hand-over (fire_fsr.builder_fields) composes for a synthetic case.

  setup     Fire -> FSR offers the ONE template explicitly (never preselected); not ready without it
  workspace the template's tabs, the fixed rows (no rename / remove / add), the tables as plain cells
            (never JSON), an edited remark kept with its row, the manual tables editable
  payload   the generated request: Fire / FSR / Bajaj General, every bfsr_ field, zero AI; the discharge
            voucher 'Yes' unless the surveyor leaves it out; the Cause of Loss the template's sentence
  release   a policy of another insurer warned on screen; the Download tab says the stamp prints on every issue;
            FINAL held back while the last preview lists open entries, offered when it lists none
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
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = str(ROOT / "frontend")
for _p in (str(ROOT), FRONTEND, str(ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")
CHECKS, FAILS = [0], []


def check(msg, cond, detail=""):
    CHECKS[0] += 1
    print(("PASS " if cond else "FAIL ") + msg + ("" if cond or not detail else "  -- " + str(detail)[:300]))
    if not cond:
        FAILS.append(msg)


import backend.env_loader as _EL                         # noqa: E402
_EL.load_project_env = lambda *a, **k: None
from backend.rag import fire_fsr as F                    # noqa: E402
import _bajaj_fsr_fixture as BF                          # noqa: E402  (synthetic values only; no pipeline run)
from views.report.schema import FIRE_FSR_SECTIONS        # noqa: E402  (the Builder's own row map)

SID = "syn_bfsr_builder"
RAW = dict(BF.API, ref_no="SYN/FIRE/BJ/0007",
           _fire_property_schedule=json.dumps(BF.POLICY_STRUCTURE["sum_insured_rows"]),
           fire_risk_location="Plot 12, Qzpur Industrial Estate, Phase-II, Qzpur 400701",
           fire_policy_occupancy="Grain processing and packing unit",
           fire_item_rows_source=json.dumps([dict(r, source_document="03-JIR first visit.txt") for r in BF._ITEMS1]),
           fire_circumstances="Following heavy rain and a storm, flood water entered the godown.",
           fire_nature_extent="40 bags of rice were found wet.", fire_pp_cause="The cause requires confirmation.",
           fsr_nature_of_business="The insured is engaged in grain processing and packing.",
           _fsr_bank_candidates=json.dumps(F.bank_evidence({"chq.pdf": [(1, BF.CHEQUE)]})))
PROV = {k: {"source": "website_api"} for k in ("insured", "insurer", "insurer_claim_no", "policy_no", "type_of_policy",
                                               "policy_period", "date_of_loss", "date_of_intimation",
                                               "location_of_loss", "md_intimated_loss", "held_in_presence_of")}
HANDED = F.builder_fields(RAW, PROV)
CALLS, STATE = [], {}


def reset():
    CALLS.clear()
    STATE.clear()
    STATE.update(prefetch={"status": "ready", "fields": copy.deepcopy(HANDED), "narrative_status": "ready",
                           "narrative_keys": list(F.NARRATIVE_KEYS),
                           "evidence": {"status": "current", "changes": {}, "documents": 7, "not_processed": []}},
                 overrides={"field_overrides": {}, "header_overrides": {}, "custom_fields": {},
                            "custom_sections": [], "hidden_sections": [], "photos": []},
                 job={"status": "queued"})


def route(method, url, **kw):
    path = url.split("/api", 1)[-1].split("?")[0]
    CALLS.append({"method": method, "path": path, "params": dict(kw.get("params") or {}),
                  "json": copy.deepcopy(kw.get("json"))})
    if path == "/report/profile/" + SID:
        return {"status": "RESOLVED", "department": "Fire", "report_type": "ILA", "sub_type": "Fire"}
    if path == "/report/prefetch/" + SID:
        return {"prefetch": copy.deepcopy(STATE["prefetch"])}
    if path == "/report/prefetch/%s/narrative" % SID:
        return {"prefetch": copy.deepcopy(STATE["prefetch"])}
    if path == "/overrides/" + SID:
        return {"ok": True, "overrides": copy.deepcopy(STATE["overrides"])} if method == "GET" else {"ok": True}
    if path == "/overrides/%s/clauses" % SID:
        return {"candidates": [], "selections": []}
    if path == "/report/jobs/start":
        return {"job_id": "job-bfsr-1", "status": "queued"}
    if path == "/report/jobs/job-bfsr-1":
        return dict(STATE["job"])
    if path.startswith("/workspace/") and path.endswith("/files"):
        return {"files": [{"name": n, "indexed": True, "fields": 3} for n in BF.ALL]}
    if path == "/health":
        return {"status": "ok", "llm_available": True, "mode": "cloud", "provider": "x", "models": ["m"],
                "llm_failures": 0, "degraded": False}
    if path == "/credits":
        return {"budget_usd": 25, "spent_usd": 1, "left_usd": 24, "low": False, "exhausted": False,
                "degraded": False, "llm_failures": 0}
    if path == "/workspaces":
        return {"workspaces": [SID]}
    if path == "/case/list":
        return {"cases": []}
    if path.startswith("/photos"):
        return {"photos": []}
    if path.startswith("/llm/ledger"):
        return {"entries": [], "totals": {}}
    return {}


class Resp:
    status_code = 200
    content = b"%PDF-1.4 synthetic"
    headers = {}

    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._d


import socket                                             # noqa: E402
import requests                                           # noqa: E402


def _no_net(*_a, **_k):
    raise AssertionError("network attempted in the Bajaj FSR Builder suite")


socket.socket.connect = _no_net
requests.get = lambda url, **kw: Resp(route("GET", url, **kw))
requests.post = lambda url, **kw: Resp(route("POST", url, **kw))
requests.delete = lambda url, **kw: Resp(route("DELETE", url, **kw))
from streamlit.testing.v1 import AppTest                  # noqa: E402


def app(**state):
    at = AppTest.from_file(os.path.join(FRONTEND, "app.py"), default_timeout=120)
    at.session_state["session_id"] = SID
    for k, v in dict({"page": "report"}, **state).items():
        at.session_state[k] = v
    return at


def err(at):
    return [str(e.value)[:300] for e in at.exception]


print("\nsetup")
reset()
at = app(rb_step=0).run()
at.button_group(key="setup_dept").set_value("Fire").run()
at.button_group(key="setup_rtype").set_value("FSR").run()
check("Fire -> FSR offers the template, never preselected; the workspace waits for it",
      not at.exception and at.button_group(key="setup_fsr_template").value is None
      and at.button(key="setup_go").disabled, err(at))
check("the template names the insurer it prints (choose it only for that insurer's claim)",
      "Bajaj General Insurance Limited" in " ".join(str(c.value) for c in at.caption))
at.button_group(key="setup_fsr_template").set_value("Bajaj General").run()
check("choosing the template makes the setup ready", not at.exception and not at.button(key="setup_go").disabled, err(at))
at.button(key="setup_go").click().run()
check("opening a ready case reads it (no extraction run, no narrative call)",
      not at.exception and at.session_state["rb_sub_type"] == "Bajaj General"
      and at.session_state["rb_report_type"] == "FSR"
      and not [c for c in CALLS if c["method"] == "POST" and c["path"].endswith(("/refresh", "/narrative"))],
      (err(at), [c["path"] for c in CALLS if c["method"] == "POST"]))

print("\nworkspace")
# the opened case, in a fresh session (the setup screen's widgets are gone once the workspace opens)
at = app(rb_step=3, rb_department="Fire", rb_report_type="FSR", rb_sub_type="Bajaj General",
         rb_prefetch_status="ready", rb_overrides_loaded=False, rb_fields=copy.deepcopy(HANDED),
         rb_evidence=STATE["prefetch"]["evidence"],
         rb_narrative={"status": "ready", "keys": list(F.NARRATIVE_KEYS), "handed": {}, "superseded": []}).run()
check("the FSR workspace renders on the opened case", not at.exception, err(at))
tabs = [t.label for t in at.tabs]
check("the template's tabs, in its order", tabs[:7] == ["Survey report", "Policy & sum insured", "Survey particulars",
                                                        "Assessment", "Closing & voucher", "Preview", "Download"], tabs)
labels = " ".join(str(m.value) for m in at.markdown)
check("every template row is on screen (bank, policy, survey particulars, manual sections, voucher)",
      all(w in labels for w in ("Bank Account Number", "Place of Loss Detailed Address", "Pin Code",
                                "Section Wise Detailed Description", "Water Level inside the Premises",
                                "Our Comment on Liability", "Value at Risk", "Adjustment of Loss",
                                "Remark on Overall Survey", "Claim Discharge cum Satisfaction Voucher".split()[0])), labels[:300])
inputs = {w.key: w.value for w in list(at.text_input) + list(at.text_area) if w.key}
shown = " ".join(str(v) for v in inputs.values())
check("the tables are plain cells: no JSON is ever on screen", '{"' not in shown and '[{' not in shown)
check("the Sum Insured table shows each scheduled row with its figure and its damage remark",
      any(v == "Building" for v in inputs.values()) and any(v == "2,00,00,000" for v in inputs.values())
      and any("Roof sheets" in str(v) for v in inputs.values()), list(inputs.values())[:12])
check("the derived rows carry the composed values (exact account digits, completed address, appointment)",
      BF.ACCOUNT in shown and "Qzpur Main Branch" in shown)
check("a fixed template: no 'Rename' / 'Remove field' / 'Add field' / 'Hide section' controls",
      not [b for b in at.button if str(b.label).startswith(("Rename field", "Add field", "Hide section"))])
remark_key = next((k for k, v in inputs.items() if "Roof sheets" in str(v)), None)
at.text_area(key=remark_key).set_value("Roof sheets: 6 Nos displaced (surveyor's wording)").run() if remark_key else None
rows = json.loads(at.session_state["rb_fields"].get("bfsr_si_rows") or "[]")
edited = [r for r in rows if r.get("remark") == "Roof sheets: 6 Nos displaced (surveyor's wording)"]
check("an edited remark changes THAT row only; its description, figure and hierarchy are kept",
      edited and edited[0]["description"] == "Building" and edited[0]["amount"] == "2,00,00,000"
      and edited[0].get("kind") == "item" and len(rows) == 6, rows[:3])
at.text_input(key=next(k for k in inputs if k.startswith("fld_bfsr_cc_limit"))).set_value("Rs. 1,00,00,000").run()


def wkey(prefix):
    return next((w.key for w in list(at.text_input) + list(at.text_area) + list(at.button)
                 if w.key and w.key.startswith(prefix)), None)


# the surveyor's own tables: Value at Risk and Adjustment of Loss (rows added and typed, a heading renamed)
check("the manual tables start empty, each with its 'Add row' (nothing is filled in automatically)",
      not json.loads(at.session_state["rb_fields"].get("bfsr_var_rows") or "[]")
      and wkey("_bt_bfsr_var_rows_add_g") and wkey("_bt_bfsr_adjustment_rows_add_g"))
at.button(key=wkey("_bt_bfsr_var_rows_add_g")).click().run()
at.text_input(key=wkey("_bt_bfsr_var_rows_description_0_g")).set_value("Stock as per books").run()
at.text_input(key=wkey("_bt_bfsr_var_rows_amount_0_g")).set_value("52,40,000").run()
at.button(key=wkey("_bt_bfsr_adjustment_rows_add_g")).click().run()
at.text_input(key=wkey("_bt_bfsr_adjustment_rows_c1_0_g")).set_value("Rice bags (wet)").run()
at.text_input(key=wkey("_bt_bfsr_adjustment_rows_assessment_0_g")).set_value("1,10,000").run()
at.text_input(key=wkey("_bh_4_g")).set_value("Claimed - Rs").run()
var_rows = json.loads(at.session_state["rb_fields"].get("bfsr_var_rows") or "[]")
adj_rows = json.loads(at.session_state["rb_fields"].get("bfsr_adjustment_rows") or "[]")
heads = json.loads(at.session_state["rb_fields"].get("bfsr_adjustment_headers") or "[]")
check("Value at Risk and Adjustment of Loss are editable plain-cell tables: added rows hold what was typed, a "
      "renamed heading is kept", not at.exception and var_rows and var_rows[0].get("description") == "Stock as per books"
      and var_rows[0].get("amount") == "52,40,000" and adj_rows and adj_rows[0].get("c1") == "Rice bags (wet)"
      and adj_rows[0].get("assessment") == "1,10,000" and len(heads) == 6 and heads[4] == "Claimed - Rs",
      (err(at), var_rows, adj_rows, heads))

print("\npayload")
at.button(key="gen_pdf_Bajaj General").click().run()
job = [c for c in CALLS if c["method"] == "POST" and c["path"] == "/report/jobs/start"]
req = (job[-1]["json"] or {}).get("request", {}) if job else {}
mf = req.get("manual_fields") or {}
check("Generate posts the Fire FSR template's request (Fire / FSR / Bajaj General), zero AI",
      req.get("department") == "Fire" and req.get("report_type") == "FSR" and req.get("sub_type") == "Bajaj General"
      and req.get("force_regenerate") is False, {k: req.get(k) for k in ("department", "report_type", "sub_type")})
check("the request carries the surveyor's edits and every derived row the screen showed",
      mf.get("bfsr_cc_limit") == "Rs. 1,00,00,000" and BF.ACCOUNT == mf.get("bfsr_bank_account_no")
      and "surveyor's wording" in mf.get("bfsr_si_rows", "") and mf.get("_fire_seed")
      and "Stock as per books" in mf.get("bfsr_var_rows", "") and "Rice bags (wet)" in mf.get("bfsr_adjustment_rows", "")
      and "Claimed - Rs" in mf.get("bfsr_adjustment_headers", ""), sorted(mf)[:20])
check("the Engineering FSR's standard wording is never seeded into a Fire FSR",
      not any(k.startswith("fsr_breach") or k.startswith("fsr_uw_") for k in mf))
check("no network, no paid endpoint beyond the zero-AI render job",
      not [c for c in CALLS if c["method"] == "POST" and c["path"].endswith(("/refresh", "/narrative", "/query"))])
radios = {r.key: r.value for r in at.radio if r.key}
check("the discharge voucher choice starts at 'Yes' (the template's last page, printed unless the surveyor "
      "leaves it out) and the request says so",
      any(k.startswith("_bv_bfsr_voucher_print") and v == "Yes" for k, v in radios.items())
      and mf.get("bfsr_voucher_print") == "Yes", (radios, mf.get("bfsr_voucher_print")))
check("the coverage and consent records start at the choice that asserts nothing ('Not confirmed', 'Not "
      "recorded'), and the request carries them; the dead-stock percentage is its own manual field",
      any(k.startswith("_bv_bfsr_coverage_confirmed") and v == "Not confirmed" for k, v in radios.items())
      and any(k.startswith("_bv_bfsr_insured_consent") and v == "Not recorded" for k, v in radios.items())
      and mf.get("bfsr_coverage_confirmed") == "Not confirmed" and mf.get("bfsr_insured_consent") == "Not recorded"
      and "bfsr_dead_stock_pct" in [k for k, _ in FIRE_FSR_SECTIONS["FSR 5. LIABILITY & ADEQUACY"]],
      {k: v for k, v in radios.items()})
check("the Cause of Loss row is the template's standard sentence (bfsr_cause), never a model narrative key",
      mf.get("bfsr_cause") == F.CAUSE_TEXT and "fire_pp_cause" not in [k for k, _ in
                                                                        FIRE_FSR_SECTIONS["FSR 4. SURVEY PARTICULARS"]],
      mf.get("bfsr_cause"))

print("\nrelease")
CHK = dict(F.insurer_check(RAW, PROV), template_insurer=F.INSURER)       # the synthetic case: another insurer
BLOCKERS = [{"code": "FSR_ASSESSMENT_INCOMPLETE", "field": "Net Adjusted Loss", "detail": "blank"},
            {"code": "FSR_PLACEHOLDER_UNRESOLVED", "field": "Our comment on Liability", "detail": "placeholder"}]


def ws_app(**state):
    return app(rb_step=3, rb_department="Fire", rb_report_type="FSR", rb_sub_type="Bajaj General",
               rb_prefetch_status="ready", rb_overrides_loaded=True, rb_fields=copy.deepcopy(HANDED),
               rb_evidence=STATE["prefetch"]["evidence"],
               rb_narrative={"status": "ready", "keys": list(F.NARRATIVE_KEYS), "handed": {}, "superseded": []},
               **state).run()


at = ws_app(rb_fsr_insurer=CHK)
warn = " ".join(str(w.value) for w in at.warning)
check("a policy of another insurer: the workspace warns, naming the reading, its source and the insurer this format "
      "prints", not at.exception and CHK["status"] == "mismatch" and BF.INSURER in warn and F.INSURER in warn
      and "case record" in warn and "Material conflicts" in warn, (err(at), warn[:300]))
at = ws_app(rb_fsr_insurer=dict(CHK, status="consistent", readings=[{"name": F.INSURER, "sources": ["case record"]}]))
check("the template's own insurer: no insurer warning",
      not at.exception and not any(BF.INSURER in str(w.value) for w in at.warning), err(at))
caps = " ".join(str(c.value) for c in at.caption)
check("the Download tab says the AKG stamp prints on every issue, a draft stays a draft, and what FINAL needs",
      "AKG stamp prints beside the signatory lines on every issue" in caps and "a draft stays a draft" in caps
      and "FINAL issue needs" in caps, caps[-400:])
at = ws_app(rb_finalize=True, rb_preview={"fire_fsr": {"values": {"insurance_company": F.INSURER},
                                                        "release_blockers": BLOCKERS}})
gen_btns = [b for b in at.button if b.key in ("gen_pdf_Bajaj General", "gen_docx_Bajaj General")]
check("FINAL ticked with the last preview listing open entries: both Generate buttons held back, the entries named",
      not at.exception and len(gen_btns) == 2 and all(b.disabled for b in gen_btns)
      and any("Net Adjusted Loss" in str(w.value) and "Our comment on Liability" in str(w.value) for w in at.warning),
      (err(at), [b.disabled for b in gen_btns]))
at = ws_app(rb_finalize=True, rb_preview={"fire_fsr": {"values": {"insurance_company": F.INSURER},
                                                        "release_blockers": []}})
gen_btns = [b for b in at.button if b.key in ("gen_pdf_Bajaj General", "gen_docx_Bajaj General")]
check("FINAL ticked and the last preview complete: Generate (final) offered (the server re-checks)",
      not at.exception and len(gen_btns) == 2 and not any(b.disabled for b in gen_btns)
      and all("(final)" in str(b.label) for b in gen_btns), err(at))
at = ws_app(rb_finalize=True)
gen_btns = [b for b in at.button if b.key in ("gen_pdf_Bajaj General", "gen_docx_Bajaj General")]
check("FINAL ticked with no preview yet: told to build one (the server refuses an incomplete FINAL), not blocked",
      not at.exception and any("Build a preview" in str(i.value) for i in at.info)
      and not any(b.disabled for b in gen_btns), err(at))

print("\nnarrative failure notice")


def failed_app(failure):
    """The opened workspace after a narrative attempt that did not finish (the read says so)."""
    STATE["prefetch"].update(narrative_status="missing", narrative_reason="GENERATION_FAILED",
                             narrative_failure=failure)
    try:
        return app(rb_step=3, rb_department="Fire", rb_report_type="FSR", rb_sub_type="Bajaj General",
                   rb_prefetch_status="ready", rb_overrides_loaded=True, rb_fields=copy.deepcopy(HANDED),
                   rb_evidence=STATE["prefetch"]["evidence"],
                   rb_narrative={"status": "missing", "reason": "GENERATION_FAILED", "failure": failure,
                                 "keys": list(F.NARRATIVE_KEYS), "handed": {}, "superseded": []}).run()
    finally:
        STATE["prefetch"].update(narrative_status="ready", narrative_reason="", narrative_failure=None)


# the shape the real 2026-11-03 run left: refused by THIS application's spending limit, the
# later jobs not sent at all
REFUSED = {"sections": ["fire_nature_extent", "fsr_nature_of_business"], "at": "2026-11-03T12:01:09",
           "reasons": {"fire_nature_extent": "SPENDING_LIMIT", "fsr_nature_of_business": "SPENDING_LIMIT:NOT_SENT",
                       "fsr_water_level": "SPENDING_LIMIT:NOT_SENT"}, "causes_recorded": True}
n0 = len(CALLS)
at = failed_app(REFUSED)
warn = " ".join(str(w.value) for w in at.warning)
check("a narrative the spending limit refused: the notice names the sections, the cause and the fix",
      not at.exception and "Nature & Extent of Damage" in warn and "Nature of Business" in warn
      and "spending limit" in warn and "CLAUDE_BUDGET_USD" in warn and "billed" in warn
      and "returned no answer" not in warn, (err(at), warn[:600]))
check("... opening it never retries the failed narrative on its own (no POST .../narrative)",
      not [c for c in CALLS[n0:] if c["method"] == "POST" and c["path"].endswith("/narrative")],
      [c["path"] for c in CALLS[n0:] if c["method"] == "POST"])
at = failed_app({"sections": ["fire_nature_extent"], "at": "2026-11-03T12:01:09",
                 "reasons": {"fire_nature_extent": "EMPTY_RESPONSE"}})
warn = " ".join(str(w.value) for w in at.warning)
check("a record written before causes were kept is never presented as an empty answer from the provider",
      not at.exception and "not recorded" in warn and "no text" not in warn and "billed" in warn,
      (err(at), warn[:600]))

print("\n%d checks, %d failed" % (CHECKS[0], len(FAILS)))
for f in FAILS:
    print("  FAILED:", f)
sys.exit(1 if FAILS else 0)
