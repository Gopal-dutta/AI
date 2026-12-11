"""
tools/test_frontend_contract.py -- frontend safety net: the request body, the AI-reachable
surface, and the Report Builder's billed / evidence controls
=============================================================================
The frontend's ONLY influence on report content is the JSON body it POSTs to

    POST /api/report/jobs/start   {"request": {...}, "output_format": "pdf"|"docx"}
    POST /api/report/generate     the same "request" object

Everything downstream of that body is backend code. So: freeze that body, freeze
the section structure whose keys ARE the backend's `deleted_fields` keys, and
assert the set of AI-reachable call sites has not grown.

  A  FIELD_SECTIONS structure of every profile the Builder offers (Engineering ILA /
     FSR x Solar / WTG / Erection, Fire ILA, Marine ILA) against goldens.
  B  payload equivalence: two SYNTHETIC Engineering cases (tools/fixtures/
     frontend_contract/: Solar carries the structured Sum Insured JSON, WTG the legacy
     flat Sum Insured keys) x ILA / FSR x base / mutated x PDF / DOCX, plus a FINAL
     issue, byte-identical to goldens. Each case's state is replayed in the app's own
     load order (prefetch fields, then the saved overrides on top).
  C  AI reachability over the WHOLE frontend package: every paid endpoint call site,
     every caller of a paid service, `force_regenerate`, a forced re-extraction only
     behind the plan + explicit confirmation, no paid call beside a page switch.
  D  the REAL Report Builder (Streamlit AppTest of frontend/app.py; the backend is a
     scripted `requests` stub, no network): opening a ready case, re-deriving a case
     whose documents changed, the evidence notice, the Re-Extract plan (a read) and its
     ESTIMATED cost (an unreadable plan is UNKNOWN, never USD 0), confirm / cancel,
     the surveyor's saved edits re-applied after a Re-Extract (never overwritten), the
     narrative controls, and the download state.

The goldens (tools/fixtures/frontend_contract/golden/) were recorded from the validated
checkpoint 675d313 with `--record`, from these synthetic cases. Record ONLY from a
known-good baseline, and say so in the commit. The 2026-09-15 goldens beside them
(tools/golden/payload_*.json, field_sections_*.json) came from two real cases whose
state is no longer on disk and encode the superseded {description, amount} Sum Insured
rebuild (CLAUDE.md 5.7); this suite no longer reads them.

USAGE
    venv\\Scripts\\python.exe tools\\test_frontend_contract.py             verify
    venv\\Scripts\\python.exe tools\\test_frontend_contract.py --record    (re)write goldens
"""
from __future__ import annotations

import ast
import copy
import io
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")
GOLDEN = os.path.join(ROOT, "tools", "fixtures", "frontend_contract", "golden")
FIXTURES = os.path.join(ROOT, "tools", "fixtures", "frontend_contract")
CASES = {"syn_fc_solar": "Solar", "syn_fc_wtg": "WTG"}
PROFILES = (("Engineering", "ILA", "Solar"), ("Engineering", "FSR", "Solar"), ("Engineering", "ILA", "WTG"),
            ("Engineering", "FSR", "WTG"), ("Engineering", "ILA", "Erection"), ("Engineering", "FSR", "Erection"),
            ("Fire", "ILA", "Fire"), ("Marine", "ILA", "Cargo"))
for _p in (ROOT, FRONTEND):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_checks = 0
_fails = []


def check(label, cond, detail=""):
    global _checks
    _checks += 1
    if cond:
        print("  PASS  " + label)
    else:
        _fails.append(label)
        print("  FAIL  " + label + (("\n        " + detail) if detail else ""))


def _ser(obj):
    # key ORDER is part of the contract, so no sort_keys
    return json.dumps(obj, ensure_ascii=False, indent=2, default=str)


def _golden(name, text, record):
    """(want, recorded) -- a golden file's text, or write it when recording."""
    path = os.path.join(GOLDEN, name)
    if record:
        io.open(path, "w", encoding="utf-8").write(text)
        return text, True
    return (io.open(path, encoding="utf-8").read() if os.path.exists(path) else None), False


def _first_diff(got, want):
    for i, (a, b) in enumerate(zip(got.splitlines(), want.splitlines())):
        if a != b:
            return "first diff line %d:\n          got:  %s\n          want: %s" % (i + 1, a[:110], b[:110])
    return "length differs: got %d want %d" % (len(got), len(want))


# ── the synthetic cases, replayed in the app's own load order ─────────────────
class _SS(dict):
    """st.session_state for the replay: attribute access, item access, `in`, .get()."""

    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError as e:
            raise AttributeError(k) from e

    def __setattr__(self, k, v):
        self[k] = v


def _case(case):
    return json.load(io.open(os.path.join(FIXTURES, "state_%s.json" % case), encoding="utf-8"))


def _base_state(case):
    """Prefetch fields first, then the saved overrides on top (services/workspace.py ::
    load_overrides): a blank saved value never blanks a field."""
    data = _case(case)
    ov = data["overrides"]
    fields = dict(data["prefetch_fields"])
    for k, v in (ov.get("field_overrides") or {}).items():
        if v:
            fields[k] = v
    h = ov.get("header_overrides") or {}
    return _SS({
        "session_id": case,
        "selected_docs": [],
        "rb_fields": fields,
        "rb_header": {k: h.get(k, "") for k in ("ref_no", "date", "regarding", "policy_no", "insurer_claim_no",
                                                 "insured_claim_no", "insurer")},
        "rb_custom_fields": ov.get("custom_fields") or {},
        "rb_custom_sections": ov.get("custom_sections") or [],
        "rb_hidden_sections": ov.get("hidden_sections") or [],
        "rb_selected_photos": ov.get("photos") or [],
        "rb_include_obs": True,
    })


def _mutate(ss):
    """Every high-risk override the Builder offers, deterministically: field deletion,
    field insertion, SI deletion, SI rename, custom field, custom section, hidden
    section, header override, photo_paths, clause selection, include_observation."""
    si_sec = "4. POLICY PARTICULARS"
    loss = "6. LOSS DETAILS"
    ss["_deleted_fields_" + si_sec] = {"si_ai_row_2", "si_ai_row_5"}       # SI deletion
    ss["_deleted_fields_" + loss] = {"affected_item_name"}                 # field deletion
    ss["_inserted_fields_" + loss] = {                                     # field insertion
        1: [{"key": "zz_inserted_probe", "label": "Inserted Probe", "value": "PROBE VALUE"}]}
    ss.rb_fields["_label_si_ai_row_0"] = "RENAMED SI ROW ZERO"             # SI rename
    ss.rb_custom_fields = {loss: [{"key": "cf_probe", "label": "CF Probe", "value": "CF VAL"}]}
    ss.rb_custom_sections = [{"id": "cs1", "name": "Custom Section A",
                              "rows": [{"key": "cs_k", "label": "CS Label", "value": "CS VAL"}]}]
    ss.rb_hidden_sections = ["8. DETAIL ABOUT THE SECURITY"]
    ss.rb_header["ref_no"] = "AKG/SYN/26-27/PROBE"
    ss.rb_header["regarding"] = "PROBE REGARDING"
    ss.rb_selected_photos = [{"id": "p1", "path": "/probe/one.jpg", "filename": "one.jpg"},
                             {"id": "p2", "path": "/probe/two.jpg", "filename": "two.jpg"},
                             {"id": "p3", "path": "", "filename": "skipme.jpg"}]
    ss.rb_fields["clause_selections"] = json.dumps([{"order": 1, "name": "Probe Clause", "target": "policy_clauses"}])
    ss.rb_include_obs = False
    return ss


def _scenarios():
    for case, sub in CASES.items():
        for rtype in ("ILA", "FSR"):
            for kind in ("base", "mut"):
                for fmt in ("pdf", "docx"):
                    yield "%s_%s_%s_%s_%s" % (case, rtype, sub, kind, fmt), case, rtype, sub, kind, fmt
        yield "%s_ILA_%s_final_pdf" % (case, sub), case, "ILA", sub, "final", "pdf"


def section_a_b(record):
    import streamlit as st
    from views.report import payload as PL, schema as SC
    from views.report.context import RB

    print("A  FIELD_SECTIONS structure (the backend's deleted_fields keys)")
    for dept, rtype, sub in PROFILES:
        shape = {k: [f[0] for f in v] for k, v in SC.field_sections(rtype, sub, dept).items()}
        name = "field_sections_%s_%s_%s.json" % (dept, rtype, sub)
        want, rec = _golden(name, _ser(shape), record)
        if rec:
            print("  REC   %s  (%d sections)" % (name, len(shape)))
            continue
        check("FIELD_SECTIONS %s %s/%s unchanged (%d sections)" % (dept, rtype, sub, len(shape)),
              want is not None and _ser(shape) == want,
              "golden missing -- run --record from a known-good baseline" if want is None
              else _first_diff(_ser(shape), want))

    print("\nB  payload equivalence (synthetic cases, the real payload builder)")
    for tag, case, rtype, sub, kind, fmt in _scenarios():
        ss = _base_state(case)
        if kind == "mut":
            _mutate(ss)
        for k in list(st.session_state.keys()):             # nothing of the last scenario survives
            del st.session_state[k]
        for k, v in copy.deepcopy(dict(ss)).items():
            st.session_state[k] = v
        fsm = SC.field_sections(rtype, sub, "Engineering")
        ctx = RB(dept="Engineering", rtype=rtype, sub=sub, sections=fsm, fields=dict(ss.rb_fields), edited={})
        txt = _ser(PL.build(ctx, fmt, force_regenerate=False, finalize=(kind == "final")))
        want, rec = _golden("payload_%s.json" % tag, txt, record)
        if rec:
            print("  REC   payload_%s.json  (%s B)" % (tag, format(len(txt), ",")))
            continue
        check("payload %s byte-identical" % tag, want is not None and txt == want,
              "golden missing -- run --record" if want is None else _first_diff(txt, want))
    if record:
        return
    # what the goldens hold is the contract, stated: rows keep their metadata, edits and
    # deletions land, nothing billed is asked for
    sol = json.loads(io.open(os.path.join(GOLDEN, "payload_syn_fc_solar_ILA_Solar_mut_pdf.json"),
                             encoding="utf-8").read())["request"]
    rows = json.loads(sol["manual_fields"]["si_ai_rows"])
    check("B  the structured Sum Insured keeps every row's metadata, refreshes only the amount, drops the two "
          "deleted rows", len(rows) == 6 and all({"sl_no", "level", "section", "value_kind", "source_file",
                                                  "applies_to_loss", "relevance", "selected"} <= set(r) for r in rows)
          and rows[1]["amount"] == "4,60,00,000")
    wtg = json.loads(io.open(os.path.join(GOLDEN, "payload_syn_fc_wtg_ILA_WTG_mut_pdf.json"),
                             encoding="utf-8").read())["request"]
    flat = json.loads(wtg["manual_fields"]["si_ai_rows"])
    check("B  the legacy flat Sum Insured keys rebuild the table (renamed row 0, deleted rows 2 and 5 left out)",
          [r["description"] for r in flat][:2] == ["RENAMED SI ROW ZERO", "Plant and machinery"] and len(flat) == 6)
    fin = json.loads(io.open(os.path.join(GOLDEN, "payload_syn_fc_solar_ILA_Solar_final_pdf.json"),
                             encoding="utf-8").read())["request"]
    check("B  every payload asks for no AI (force_regenerate false); only the FINAL issue carries finalize",
          fin["finalize"] is True and not fin["force_regenerate"] and not sol["finalize"]
          and not sol["force_regenerate"])
    check("B  a saved edit reaches the request; a blank saved value never blanks a field",
          sol["manual_fields"]["cause_of_loss_brief"] == "Surveyor's own synthetic wording"
          and sol["manual_fields"]["date_of_loss"] == "15-06-2026")


# ── C: the AI-reachable surface of the whole frontend package ───────────────
# Backend endpoints whose handler can spend AI / OCR / embedding credit.
PAID = {("POST", "/query"), ("POST", "/upload"), ("POST", "/report/prefetch/{}/refresh"),
        ("POST", "/report/prefetch/{}/narrative"), ("POST", "/report/prefetch/{}/narrative/revise"),
        ("POST", "/report/generate"), ("POST", "/report/jobs/start"), ("POST", "/report/fields")}
# Every caller of a paid service, reviewed: file -> enclosing function -> calls. A new
# button that spends credit fails here until it is reviewed and added.
PAID_CALLERS = {
    "start_prefetch": {("views/report/__init__.py", "_setup"): 1,
                       ("views/report/__init__.py", "_await_prefetch"): 1,
                       ("views/report/__init__.py", "reextract_confirm"): 1},
    "ready_prefetch": {("views/report/__init__.py", "_setup"): 1,
                       ("views/report/__init__.py", "_await_prefetch"): 1},
    "refresh_narrative": {("views/report/__init__.py", "_narrative_notice"): 1,
                          ("views/report/downloads.py", "render"): 1},
    "revise_section": {("views/report/__init__.py", "_revision_offer"): 1},
    "start_job": {("views/report/downloads.py", "_format_column"): 1},
    # _evidence_notice: changed documents AND (2026-11-21, D1) data prepared under earlier
    # report rules -- exclusive branches, both through the two-step plan + confirmation.
    "reextract_confirm": {("views/report/__init__.py", "_evidence_notice"): 2,
                          ("views/report/downloads.py", "render"): 1},
    "upload_files": {("components/documents.py", "start_indexing"): 1,
                     ("components/documents.py", "uploader"): 1},
    "ask": {("views/chat.py", "_ask_and_store"): 1},
    "api_post_generate": {("views/report/preview.py", "render"): 1},
}


def _sources():
    for dp, _dn, fns in os.walk(FRONTEND):
        if "__pycache__" in dp:
            continue
        for fn in sorted(fns):
            if fn.endswith(".py"):
                p = os.path.join(dp, fn)
                yield os.path.relpath(p, FRONTEND).replace("\\", "/"), io.open(p, encoding="utf-8").read()


def _path_of(node):
    """The endpoint a call's first argument names: '{API}' dropped, every other value '{}',
    the query string dropped. None when it is not a literal / f-string."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        s = node.value
    elif isinstance(node, ast.JoinedStr):
        s = "".join(v.value if isinstance(v, ast.Constant) else
                    "" if isinstance(v.value, ast.Name) and v.value.id == "API" else "{}" for v in node.values)
    else:
        return None
    return s.split("?", 1)[0]


def _walk(tree):
    """(node, enclosing function name, parents) for every node."""
    out = []

    def visit(node, fn, parents):
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
            out.append((child, name, parents))
            visit(child, name, parents + [child])
    visit(tree, "<module>", [])
    return out


def _callee(call):
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def section_c():
    print("\nC  AI reachability over the whole frontend package (must not expand)")
    endpoints, callers, force_regen, forced = [], {}, [], []
    method_of = {"api_get": "GET", "api_post": "POST", "api_delete": "DELETE", "get": "GET", "post": "POST",
                 "delete": "DELETE"}
    sources = dict(_sources())
    for rel, src in sources.items():
        for node, fn, parents in _walk(ast.parse(src)):
            if not isinstance(node, ast.Call):
                continue
            name = _callee(node)
            is_requests = isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                and node.func.value.id == "requests"
            if (name in ("api_get", "api_post", "api_delete") or is_requests) and node.args:
                path = _path_of(node.args[0])
                if path is not None:
                    endpoints.append((method_of.get(name, name.upper()), path, rel, fn))
            if name in PAID_CALLERS and not rel.startswith("services/") and fn != name:
                key = (rel, fn)
                callers.setdefault(name, {})[key] = callers.setdefault(name, {}).get(key, 0) + 1
                if name == "start_prefetch" and any(k.arg == "force" and isinstance(k.value, ast.Constant)
                                                    and k.value.value is True for k in node.keywords):
                    forced.append((rel, fn, parents))
            for kw in node.keywords:
                if kw.arg == "force_regenerate" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    force_regen.append((rel, fn))
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if isinstance(k, ast.Constant) and k.value == "force_regenerate" \
                            and isinstance(v, ast.Constant) and v.value is True:
                        force_regen.append((rel, "<dict>"))
    paid = sorted((m, p, rel, fn) for m, p, rel, fn in endpoints if (m, p) in PAID)
    check("every paid endpoint is called from services/workspace.py only, once each: %s"
          % ["%s %s" % (m, p) for m, p, _r, _f in paid],
          all(rel == "services/workspace.py" for _m, _p, rel, _f in paid)
          and sorted((m, p) for m, p, _r, _f in paid) == sorted(PAID - {("POST", "/report/fields")}),
          "found: %s" % paid)
    check("no frontend call site asks for force_regenerate=True (report generation never runs AI; the "
          "narrative is regenerated only through the explicit narrative action)", not force_regen,
          "found: %s" % force_regen)
    got = {k: dict(callers.get(k) or {}) for k in set(PAID_CALLERS) | set(callers)}
    check("every caller of a paid service is a reviewed one (file, function, count)", got == PAID_CALLERS,
          "got: %s" % json.dumps({k: {"%s::%s" % kk: n for kk, n in v.items()} for k, v in got.items()},
                                 sort_keys=True))
    ok = True
    for rel, fn, parents in forced:
        if fn == "_await_prefetch":
            continue                                   # 'Start over' of a run in progress
        guard = [p for p in parents if isinstance(p, ast.If) and any(
            isinstance(c, ast.Call) and _callee(c) == "button" and c.args and isinstance(c.args[0], ast.Constant)
            and c.args[0].value == "Confirm Re-Extract" for c in ast.walk(p.test))]
        ok &= fn == "reextract_confirm" and bool(guard)
    check("a forced re-extraction starts only behind the plan + 'Confirm Re-Extract' (or 'Start over' of a run "
          "already in progress)", forced and ok, "found: %s" % [(r, f) for r, f, _p in forced])
    plan = [(m, rel, fn) for m, p, rel, fn in endpoints if p == "/report/prefetch/{}/plan"]
    check("the Re-Extract plan is a READ (one GET)", plan == [("GET", "services/workspace.py", "reextract_plan")],
          "found: %s" % plan)
    paid_rx = r"api_post\(\s*f?[\"'](?:/query|/report/generate|/report/jobs/start|/report/prefetch/\{[^}]+\}/(?:refresh|narrative))"
    bad = [rel for rel, src in sources.items()
           if re.search(r'session_state\.page\s*=\s*"[a-z_]+"\s*;[^\n]*' + paid_rx, src)]
    check("no paid endpoint invoked in the same statement as a page switch", not bad, "found: %s" % bad)


# ── D: the real Report Builder on a scripted backend ─────────────────────────
SID = "syn_fc_wtg"
CALLS = []
STATE = {}


def _reset_backend():
    data = _case(SID)
    fields = dict(data["prefetch_fields"])
    STATE.clear()
    STATE.update(
        prefetch={"status": "ready", "fields": fields, "narrative_status": "ready", "narrative_keys": ["ila_occurrence"],
                  "evidence": {"status": "current", "changes": {}, "documents": 4, "not_processed": []}},
        plan={"documents": 5, "read": ["05-JIR second visit.pdf"], "reused": ["a", "b", "c", "d"],
              "retry_incomplete": [], "common_narrative": ["about_the_insured"],
              "estimate": {"extraction_calls": 1, "narrative_calls": 1, "usd": 0.123, "price_basis": "published",
                           "text_length_unknown": [], "note": "an ESTIMATE"}},
        overrides={"field_overrides": dict(data["overrides"]["field_overrides"]),
                   "header_overrides": dict(data["overrides"]["header_overrides"]),
                   "custom_fields": {}, "custom_sections": [], "hidden_sections": [], "photos": []},
        job={"status": "queued"})
    CALLS.clear()


def _route(method, url, **kw):
    path = url.split("/api", 1)[-1]
    query = path.split("?", 1)[1] if "?" in path else ""
    path = path.split("?")[0]
    CALLS.append({"method": method, "path": path, "params": dict(kw.get("params") or {}),
                  "query": query, "json": copy.deepcopy(kw.get("json"))})
    if path == "/report/profile/" + SID:
        return {"status": "RESOLVED", "department": "Engineering"}
    if path == "/report/prefetch/%s/plan" % SID:
        return copy.deepcopy(STATE["plan"])
    if path == "/report/prefetch/%s/refresh" % SID:
        STATE["prefetch"]["status"] = "running"          # the run works; the last data stays readable
        return {"status": "running", "started": True}
    if path == "/report/prefetch/%s/narrative" % SID:
        pf = copy.deepcopy(STATE["prefetch"])
        pf["fields"]["ila_occurrence"] = "- regenerated from all the documents"
        pf.update(narrative_status="ready", common_narrative_stale=[])
        return {"prefetch": pf}
    if path == "/report/prefetch/" + SID:
        return {"prefetch": copy.deepcopy(STATE["prefetch"])}
    if path == "/overrides/%s/clauses" % SID:
        return {"candidates": [], "selections": []}
    if path == "/overrides/" + SID:
        if method == "POST":
            return {"ok": True, "overrides": {}}
        return {"ok": True, "overrides": copy.deepcopy(STATE["overrides"])}
    if path == "/report/jobs/start":
        return {"job_id": "job-syn-1", "status": "queued"}
    if path == "/report/jobs/job-syn-1":
        return dict(STATE["job"])
    if path.startswith("/workspace/") and path.endswith("/files"):
        return {"files": [{"name": n, "indexed": True, "fields": 3} for n in ("a.pdf", "b.pdf", "c.pdf", "d.pdf")]}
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
    return {}


class _Resp:
    status_code = 200
    content = b"%PDF-1.4 synthetic"
    headers = {}

    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._d


def _calls(method, suffix):
    return [c for c in CALLS if c["method"] == method and c["path"].endswith(suffix)]


def _texts(at, kind):
    return " ".join(str(getattr(e, "value", "")) for e in getattr(at, kind))


def section_d():
    print("\nD  the Report Builder on a scripted backend (AppTest, no network)")
    import socket
    import requests
    from streamlit.testing.v1 import AppTest

    def _no_net(*_a, **_k):
        raise AssertionError("network attempted in the frontend contract suite")
    socket.socket.connect = _no_net
    requests.get = lambda url, **kw: _Resp(_route("GET", url, **kw))
    requests.post = lambda url, **kw: _Resp(_route("POST", url, **kw))
    requests.delete = lambda url, **kw: _Resp(_route("DELETE", url, **kw))

    def app(**state):
        at = AppTest.from_file(os.path.join(FRONTEND, "app.py"), default_timeout=120)
        at.session_state["session_id"] = SID
        base = {"page": "report", "rb_department": "Engineering", "rb_report_type": "ILA", "rb_sub_type": "WTG"}
        for k, v in dict(base, **state).items():
            at.session_state[k] = v
        return at

    def err(at):
        return [str(e.value)[:200] for e in at.exception]

    # D1 open a READY case whose documents are unchanged: reused, nothing billed, the saved edit on screen
    _reset_backend()
    at = app(rb_step=0).run()
    at.button(key="setup_go").click().run()
    f = at.session_state["rb_fields"]
    check("D1 opening a ready, current case shows the workspace with its data (no run, no narrative call)",
          not at.exception and at.session_state["rb_prefetch_status"] == "ready"
          and not _calls("POST", "/refresh") and not _calls("POST", "/narrative"), "%s %s" % (err(at), CALLS[-3:]))
    check("D1 the surveyor's saved edit is applied over the prepared data on opening",
          f.get("cause_of_loss_brief") == "Surveyor's own synthetic wording" and f.get("date_of_loss") == "15-06-2026")

    # D2 open a case whose documents CHANGED since its data was prepared: facts re-derived first (not forced)
    _reset_backend()
    STATE["prefetch"]["evidence"] = {"status": "changed", "documents": 5, "not_processed": [],
                                     "changes": {"added": ["05-JIR second visit.pdf"], "replaced": [], "removed": []}}
    at = app(rb_step=0).run()
    at.button(key="setup_go").click().run()
    ref = _calls("POST", "/refresh")
    check("D2 opening a case whose documents changed re-derives its facts first: ONE un-forced run, no narrative "
          "call, the Builder waits for it", not at.exception and len(ref) == 1 and ref[0]["params"].get("force") is False
          and not _calls("POST", "/narrative") and at.session_state["rb_prefetch_status"] == "running",
          "%s %s" % (err(at), ref))

    # D3 the evidence notice, the plan (a read) with its estimate, cancel, confirm
    _reset_backend()
    STATE["prefetch"]["evidence"] = {"status": "changed", "documents": 5, "not_processed": [],
                                     "changes": {"added": ["05-JIR second visit.pdf"], "replaced": [], "removed": []}}
    at = app(rb_step=3, rb_prefetch_status="ready", rb_overrides_loaded=False,
             rb_fields=dict(STATE["prefetch"]["fields"]), rb_evidence=STATE["prefetch"]["evidence"],
             rb_narrative={"status": "ready", "keys": ["ila_occurrence"], "handed": {}, "superseded": []}).run()
    check("D3 the Builder names the document added since the data was prepared and offers Re-Extract",
          not at.exception and "added: 05-JIR second visit.pdf" in _texts(at, "warning")
          and any(b.key == "rb_ev_reextract_plan" for b in at.button), err(at))
    check("D3 rendering the notice starts nothing", not _calls("POST", "/refresh") and not _calls("GET", "/plan"))
    at.button(key="rb_ev_reextract_plan").click().run()
    md = _texts(at, "markdown") + " " + _texts(at, "caption")
    check("D3 the first click only READS the plan: what is re-read, reused and its ESTIMATED cost",
          len(_calls("GET", "/plan")) == 1 and not _calls("POST", "/refresh") and "about USD 0.123" in md
          and "05-JIR second visit.pdf" in md and "an estimate, not an invoice" in md, md[:300])
    at.button(key="rb_ev_reextract_cancel").click().run()
    check("D3 Cancel discards the plan and starts nothing", not _calls("POST", "/refresh")
          and any(b.key == "rb_ev_reextract_plan" for b in at.button))
    at.button(key="rb_ev_reextract_plan").click().run()
    at.button(key="rb_ev_reextract_go").click().run()
    ref = _calls("POST", "/refresh")
    check("D3 only 'Confirm Re-Extract' starts it: ONE forced run", len(ref) == 1 and ref[0]["params"].get("force")
          is True, str(ref))

    # D4 the Re-Extract finished with fresh values: the saved edit is applied again and kept by the next save
    STATE["prefetch"] = {"status": "ready", "fields": dict(STATE["prefetch"]["fields"],
                                                          cause_of_loss_brief="Freshly extracted cause wording"),
                         "narrative_status": "ready", "narrative_keys": ["ila_occurrence"],
                         "evidence": {"status": "current", "changes": {}, "documents": 5, "not_processed": []}}
    at.run()
    f = at.session_state["rb_fields"]
    check("D4 after the Re-Extract the Builder shows the new data with the surveyor's saved edit applied again "
          "(never the fresh value over it)", not at.exception and at.session_state["rb_prefetch_status"] == "ready"
          and f.get("cause_of_loss_brief") == "Surveyor's own synthetic wording", "%s %r" % (
              err(at), f.get("cause_of_loss_brief")))
    at.button(key="gen_pdf_WTG").click().run()
    saved = [c["json"] for c in _calls("POST", "/overrides/" + SID)]
    job = _calls("POST", "/report/jobs/start")
    check("D4 the next save and the generated report carry the saved edit",
          saved and saved[-1]["field_overrides"].get("cause_of_loss_brief") == "Surveyor's own synthetic wording"
          and job and job[-1]["json"]["request"]["manual_fields"].get("cause_of_loss_brief")
          == "Surveyor's own synthetic wording", "%s" % (saved[-1]["field_overrides"].get("cause_of_loss_brief")
                                                         if saved else None))
    check("D5 Generate is a zero-AI render: force_regenerate false, a draft (not FINAL)",
          job and job[-1]["json"]["request"]["force_regenerate"] is False
          and job[-1]["json"]["request"]["finalize"] is False and job[-1]["json"]["output_format"] == "pdf")
    STATE["job"] = {"status": "completed"}
    at.session_state["_job_status_cache"] = {}           # (a status is memoised for 1.5 s)
    at.run()
    check("D5 a completed job offers its download", not at.exception and any(
        "Download PDF" in str(getattr(getattr(b, "proto", None), "label", "")) for b in at.get("download_button")),
        "%s %s" % (err(at), [getattr(getattr(b, "proto", None), "label", "") for b in at.get("download_button")]))

    # D6 an unreadable plan: the cost is UNKNOWN, never USD 0
    _reset_backend()
    STATE["plan"] = {"error": "503 Service Unavailable"}
    at = app(rb_step=3, rb_prefetch_status="ready", rb_overrides_loaded=True,
             rb_fields=dict(STATE["prefetch"]["fields"]),
             rb_evidence={"status": "changed", "documents": 5, "not_processed": [],
                          "changes": {"added": ["05-JIR second visit.pdf"]}},
             rb_narrative={"status": "ready", "keys": [], "handed": {}, "superseded": []}).run()
    at.button(key="rb_ev_reextract_plan").click().run()
    allt = _texts(at, "warning") + _texts(at, "markdown") + _texts(at, "caption")
    check("D6 a plan that cannot be read is shown as UNKNOWN cost, never as USD 0",
          "UNKNOWN (not zero)" in allt and "USD 0.000" not in allt and not _calls("POST", "/refresh"), allt[:300])

    # D7 the narrative controls: stale -> one explicit regeneration; common-only stale keeps the report's
    _reset_backend()
    at = app(rb_step=3, rb_prefetch_status="ready", rb_overrides_loaded=True,
             rb_fields=dict(STATE["prefetch"]["fields"], ila_occurrence=""),     # a stale narrative is not served
             rb_narrative={"status": "stale", "reason": "SOURCE_REVISION_CHANGED", "keys": ["ila_occurrence"],
                           "handed": {"ila_occurrence": ""}, "superseded": []}).run()
    check("D7 a stale narrative is named with its reason; opening asks for nothing",
          not at.exception and "the case evidence changed" in _texts(at, "warning")
          and not _calls("POST", "/narrative"), err(at))
    at.button(key="rb_narrative_regen").click().run()
    nar = _calls("POST", "/narrative")
    check("D7 the explicit click makes ONE narrative request and shows the new narrative",
          len(nar) == 1 and at.session_state["rb_fields"].get("ila_occurrence")
          == "- regenerated from all the documents", str(nar))
    _reset_backend()
    at = app(rb_step=3, rb_prefetch_status="ready", rb_overrides_loaded=True,
             rb_fields=dict(STATE["prefetch"]["fields"]), rb_common_stale=["about_the_insured"],
             rb_narrative={"status": "ready", "keys": ["ila_occurrence"], "handed": {}, "superseded": []}).run()
    check("D7 a common section written from earlier evidence is named, the report narrative kept",
          "About the Insured was written from earlier evidence" in _texts(at, "warning")
          and any(b.key == "rb_narrative_regen" for b in at.button), _texts(at, "warning")[:200])
    at.button(key="rb_narrative_regen").click().run()
    nar = _calls("POST", "/narrative")
    check("D7 ... its regeneration rewrites only what is stale (regenerate=false keeps the current report "
          "narrative)", len(nar) == 1 and nar[0]["params"].get("regenerate") is False, str(nar))
    _reset_backend()
    at = app(rb_step=3, rb_prefetch_status="ready", rb_overrides_loaded=True,
             rb_fields=dict(STATE["prefetch"]["fields"]),
             rb_narrative={"status": "ready", "keys": ["ila_occurrence"], "handed": {}, "superseded": []}).run()
    check("D7 a current narrative offers no regeneration at the top of the Builder",
          not at.exception and not any(b.key == "rb_narrative_regen" for b in at.button), err(at))
    check("D  every request went to the scripted backend; no network",
          all(c["path"].startswith("/") for c in CALLS))


def main(record=False):
    os.makedirs(GOLDEN, exist_ok=True)
    section_a_b(record)
    if record:
        print("\nrecorded goldens in " + GOLDEN)
        return
    section_c()
    section_d()
    print("\n{} checks, {} failed".format(_checks, len(_fails)))
    if _fails:
        for f in _fails:
            print("  - " + f)
        sys.exit(1)


if __name__ == "__main__":
    main(record="--record" in sys.argv)
