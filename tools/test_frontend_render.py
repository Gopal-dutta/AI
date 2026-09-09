"""
tools/test_frontend_render.py — headless render smoke for the Streamlit UI.

Runs the real `frontend/app.py` through `streamlit.testing.v1.AppTest` with the
HTTP layer stubbed, so no backend and no provider is contacted. It answers one
question: does every page still render, with no exception, and without issuing
duplicate API calls on an idle rerun?

    venv\\Scripts\\python.exe tools\\test_frontend_render.py

It is a SMOKE test, not a visual check: it asserts the app runs and the request
pattern is sane. The approved visual design is not inspected here.
"""
from __future__ import annotations

import io
import json
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "frontend"))

CHECKS = 0
FAILS = []


def check(name, ok, detail=""):
    global CHECKS
    CHECKS += 1
    if ok:
        print("  PASS  " + name)
    else:
        print("  FAIL  " + name + ("  -- " + detail if detail else ""))
        FAILS.append((name, detail))


# ── The stub backend ─────────────────────────────────────────────────────────
CALLS = []

_PREFETCH_READY = {
    "status": "ready", "elapsed_s": 42.0,
    "department": "Engineering", "report_type": "ILA", "sub_type": "Solar",
    "fields": {
        "insured": "Example Industries Private Limited\nPlot 4, MIDC, Pune 411001",
        "insurer": "Example General Insurance Co Ltd\nBranch Office, Pune",
        "policy_no": "OG-26-1113-4010-00000272",
        "policy_period": "01-04-2026 to 31-03-2027",
        "date_of_loss": "12-05-2026",
        "date_of_survey": "15-05-2026",
        "type_of_policy": "ERECTION ALL RISKS",
        "sum_insured": "5,00,00,000.00",
        "cause_of_loss": "Short circuit in the DC combiner box.",
        "_policy_discrepancies": "CO_INSURANCE_TOTAL: shares total 95%, not 100%",
        "_coverage_notes": ("PAGES_NOT_READ: policy.pdf - only the first 200 of "
                            "340 page(s) were read; "
                            "DOMAIN_CHECK EAR_PERIOD: confirm which section was "
                            "in force on the date of loss"),
        "_engineering_profile": "ERECTION",
        "si_ai_rows": json.dumps([
            {"sl_no": "", "description": "SECTION I - MATERIAL DAMAGE",
             "amount": "", "level": 0, "value_kind": "section",
             "applies_to_loss": True},
            {"sl_no": "1", "description": "Plant and Machinery",
             "amount": "5,00,00,000.00", "level": 1, "value_kind": "main_si",
             "applies_to_loss": True, "relevance": "damaged property"},
        ]),
    },
    "field_provenance": {}, "detailed_observations": {}, "schema_keys": [],
}


def _route(method, url, **kw):
    path = url.split("/api", 1)[-1].split("?")[0]
    CALLS.append((method, path))
    if path == "/health":
        return {"status": "ok", "llm_available": True, "mode": "cloud",
                "provider": "openai", "models": ["m"], "llm_failures": 0,
                "degraded": False}
    if path == "/credits":
        return {"budget_usd": 25, "spent_usd": 6.4, "left_usd": 18.6,
                "low": False, "exhausted": False, "degraded": False,
                "llm_failures": 0}
    if path == "/workspaces":
        return {"workspaces": ["AKG_DL_26-27_03598"]}
    if path == "/case/list":
        return {"cases": [{"jobNo": "26-27/03598", "insured": "Example Industries",
                           "insurer": "Example General", "caseId": "1"}]}
    if path.startswith("/history"):
        return {"messages": [
            {"role": "user", "content": "what is the date of survey?"},
            {"role": "assistant", "content": "15-05-2026",
             "sources": [{"file": "JIR.pdf", "page": "2", "score": 0.81}]}]}
    if path.startswith("/report/prefetch"):
        return {"prefetch": _PREFETCH_READY}
    if path.startswith("/workspace/") and path.endswith("/files"):
        return {"files": [{"name": "JIR.pdf", "indexed": True, "fields": 12},
                          {"name": "Policy.pdf", "indexed": True, "fields": 30}]}
    if path.startswith("/overrides/") and path.endswith("/clauses"):
        return {"candidates": [
            {"list": "clauses", "name": "Escalation Clause", "code": "",
             "reason": "not confirmed by the master catalogue",
             "match_status": "none", "match_score": 0.4,
             "source_file": "Policy.pdf"}],
            "selections": []}
    if path.startswith("/overrides/"):
        return {"overrides": {}, "field_overrides": {}, "header_overrides": {}}
    if path.startswith("/photos"):
        return {"photos": []}
    if path == "/query":
        return {"answer": "15-05-2026", "context_chars": 900,
                "origin": "documents",
                "sources": [{"file": "JIR.pdf", "page": "2", "score": 0.81}]}
    return {}


class _Resp:
    def __init__(self, data):
        self._d = data
        self.status_code = 200
        self.content = b"%PDF-1.4 stub"
        self.headers = {}

    def raise_for_status(self):
        return None

    def json(self):
        return self._d


def _install_stub():
    import requests
    requests.get = lambda url, **kw: _Resp(_route("GET", url, **kw))
    requests.post = lambda url, **kw: _Resp(_route("POST", url, **kw))
    requests.delete = lambda url, **kw: _Resp(_route("DELETE", url, **kw))


def _app(state=None):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(os.path.join(ROOT, "frontend", "app.py"),
                           default_timeout=90)
    at.session_state["session_id"] = "AKG_DL_26-27_03598"
    for k, v in (state or {}).items():
        at.session_state[k] = v
    return at.run()


def main():
    _install_stub()
    print("frontend render smoke (stubbed HTTP, no backend, no provider)\n")

    pages = {
        "home":      {"page": "home"},
        "chat":      {"page": "chat"},
        "documents": {"page": "documents"},
        "report setup": {"page": "report", "rb_step": 0},
        "report workspace (ILA-Solar)": {
            "page": "report", "rb_step": 3, "rb_department": "Engineering",
            "rb_report_type": "ILA", "rb_sub_type": "Solar",
            "rb_prefetch_status": "ready",
            "rb_fields": dict(_PREFETCH_READY["fields"])},
        "report workspace (FSR-Erection)": {
            "page": "report", "rb_step": 3, "rb_department": "Engineering",
            "rb_report_type": "FSR", "rb_sub_type": "Erection",
            "rb_prefetch_status": "ready",
            "rb_fields": dict(_PREFETCH_READY["fields"])},
        "report extracting": {
            "page": "report", "rb_step": 3, "rb_department": "Engineering",
            "rb_report_type": "ILA", "rb_sub_type": "Solar",
            "rb_prefetch_status": "running"},
    }

    for label, st_state in pages.items():
        CALLS.clear()
        try:
            at = _app(st_state)
            exc = list(at.exception)
        except Exception as e:                       # noqa: BLE001
            check("renders: " + label, False, repr(e)[:200])
            continue
        check("renders: " + label, not exc,
              "; ".join(str(e.value)[:160] for e in exc))

    # An identical rerun must not re-issue case-scoped reads.
    for label, st_state in (("chat", {"page": "chat"}),
                            ("documents", {"page": "documents"})):
        at = _app(st_state)
        CALLS.clear()
        at.run()
        case_calls = [c for c in CALLS
                      if not c[1].startswith(("/health", "/credits", "/workspaces",
                                              "/case/list"))]
        check("idle rerun issues no repeat case call: " + label,
              len(case_calls) == 0, str(case_calls))

    # The reconciliation panel must surface coverage/domain notes.
    at = _app(pages["report workspace (ILA-Solar)"])
    body = " ".join(str(m.value) for m in at.markdown) + \
           " ".join(str(getattr(x, "label", "")) for x in at.expander)
    check("coverage / domain notes reach the surveyor",
          "PAGES_NOT_READ" in body or "Coverage" in body, body[:200])

    print("\n%d checks, %d failed" % (CHECKS, len(FAILS)))
    if FAILS:
        for n, d in FAILS:
            print("  - %s: %s" % (n, d))
        sys.exit(1)


if __name__ == "__main__":
    main()
