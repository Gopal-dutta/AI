"""
tools/test_frontend_contract.py -- frontend redesign safety net (P0 baseline)
=============================================================================
The frontend's ONLY influence on report content is the JSON body it POSTs to

    POST /api/report/jobs/start   {"request": {...}, "output_format": "pdf"|"docx"}
    POST /api/report/generate     the same "request" object, force_regenerate=True

Everything downstream of that body is backend code this project must not touch.
So: freeze that body.

This file records golden payloads built from REAL saved state for the two
regression cases, and re-checks them after every frontend phase. It also
freezes the FIELD_SECTIONS structure (its keys ARE the backend's
`deleted_fields` keys) and asserts the set of AI-reachable call sites has not
grown.

HOW IT SURVIVES THE REFACTOR
----------------------------
`_resolve_build_payload()` looks for the payload builder in this order:

  1. frontend/report/generate.py :: build_payload     (post-refactor home)
  2. frontend/app.py            :: _build_payload     (today: a closure)

Today's builder is a closure inside `elif rb_step == 3`, so it cannot be
imported. It is AST-extracted from the live source and exec'd against a stub
Streamlit. Nothing is hand-copied, so this file cannot silently drift from
app.py.

USAGE
    venv\\Scripts\\python.exe tools\\test_frontend_contract.py             verify
    venv\\Scripts\\python.exe tools\\test_frontend_contract.py --record    (re)write goldens

Record ONLY from a known-good baseline, and say so in the commit.
"""
from __future__ import annotations

import ast
import io
import json
import os
import re as _re
import sqlite3
import sys
import textwrap

sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "frontend", "app.py")
GOLDEN = os.path.join(ROOT, "tools", "golden")
CASES = ("AKG_DL_26-27_03598", "AKG_DL_26-27_03155")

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


# -- stub Streamlit -----------------------------------------------------------
class _SS(dict):
    """st.session_state: attribute access, item access, `in`, and .get()."""

    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError as e:
            raise AttributeError(k) from e

    def __setattr__(self, k, v):
        self[k] = v


class _Stub:
    def __init__(self, ss):
        self.session_state = ss

    def __getattr__(self, _):
        # any st.<widget>(...) is a no-op in the harness
        return lambda *a, **kw: None


# -- pull the live logic out of app.py (no hand copy) -------------------------
def _app_src():
    return io.open(APP, encoding="utf-8").read()


def _slice(src, lo, hi):
    return textwrap.dedent("\n".join(src.splitlines()[lo - 1:hi]))


def _locate(src):
    """Return (build_payload_src, field_sections_src, get_project_fields_src)."""
    tree = ast.parse(src)
    bp = gpf = None
    fs_lo = fs_hi = None
    long_fields_line = None

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_build_payload":
            bp = (node.lineno, node.end_lineno)
        if isinstance(node, ast.FunctionDef) and node.name == "_get_project_fields":
            gpf = (node.lineno, node.end_lineno)
        if isinstance(node, ast.If):
            # the `if rtype == "FSR": FIELD_SECTIONS = {...} else: ...` block
            for x in node.body:
                if isinstance(x, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "FIELD_SECTIONS"
                    for t in x.targets
                ):
                    fs_lo, fs_hi = node.lineno, node.end_lineno
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "LONG_FIELDS" for t in node.targets
        ):
            long_fields_line = node.lineno

    assert bp, "_build_payload not found in app.py"
    assert fs_lo, "FIELD_SECTIONS block not found in app.py"
    assert gpf, "_get_project_fields not found in app.py"
    # The FIELD_SECTIONS block runs from its if/else through the conditional
    # section mutations and the _FSR_DEFAULTS prefill, i.e. up to just before
    # LONG_FIELDS.
    fs_end = (long_fields_line - 1) if long_fields_line else fs_hi
    return _slice(src, bp[0], bp[1]), _slice(src, fs_lo, fs_end), _slice(src, gpf[0], gpf[1])


def _resolve_build_payload():
    """(builder, field_sections_factory, source_label)."""
    # 1 -- post-refactor home (item 35 split app.py into a package; this test
    #      used to AST-extract the closure out of the 2,553-line monolith and
    #      has been red ever since). It now drives the real modules through a
    #      thin adapter, so the golden files keep guarding payload drift.
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    _fe = os.path.join(ROOT, "frontend")
    if _fe not in sys.path:
        sys.path.insert(0, _fe)
    try:
        import streamlit as _st
        from views.report import payload as _pl          # type: ignore
        from views.report import schema as _sc           # type: ignore
        from views.report.context import RB as _RB       # type: ignore

        def field_sections(ss, rtype, sub):
            return _sc.field_sections(rtype, sub)

        def build_payload(ss, dept, rtype, sub, fmt, edited=None,
                          field_sections_map=None, force_regenerate=False):
            fsm = (field_sections_map if field_sections_map is not None
                   else field_sections(ss, rtype, sub))
            # The real builder reads st.session_state; drive it with the test's
            # own state dict so nothing about the builder is re-implemented here.
            for k, v in ss.items():
                _st.session_state[k] = v
            ctx = _RB(dept=dept, rtype=rtype, sub=sub, sections=fsm,
                      fields=dict(ss.get("rb_fields") or {}),
                      edited=dict(edited or {}))
            return _pl.build(ctx, fmt, force_regenerate=force_regenerate)

        return build_payload, field_sections, "frontend/views/report/payload.py"
    except Exception as _e:
        print("  (post-refactor adapter unavailable: %s)" % _e)

    # 2 -- today: AST-extract the closure out of app.py
    src = _app_src()
    bp_src, fs_src, gpf_src = _locate(src)

    def field_sections(ss, rtype, sub):
        ns = {"st": _Stub(ss), "rtype": rtype, "sub": sub, "re": _re}
        exec(compile(gpf_src, "<app._get_project_fields>", "exec"), ns)
        exec(compile(fs_src, "<app.FIELD_SECTIONS>", "exec"), ns)
        return ns["FIELD_SECTIONS"]

    def build_payload(ss, dept, rtype, sub, fmt, edited=None,
                      field_sections_map=None, force_regenerate=False):
        fsm = (field_sections_map if field_sections_map is not None
               else field_sections(ss, rtype, sub))
        ns = {
            "st": _Stub(ss),
            "re": _re,
            "_json_si": json,
            "FIELD_SECTIONS": fsm,
            "edited": dict(edited or {}),
            "dept": dept,
            "rtype": rtype,
            "sub": sub,
        }
        exec(compile(bp_src, "<app._build_payload>", "exec"), ns)
        return ns["_build_payload"](fmt, force_regenerate=force_regenerate)

    return build_payload, field_sections, "frontend/app.py (AST-extracted closure)"


# -- real saved state for the regression cases --------------------------------
def _have_case(case):
    return os.path.exists(os.path.join(
        ROOT, "storage", "uploads", case, ".ingestion_meta.json"))


def _prefetch_fields(case):
    p = os.path.join(ROOT, "storage", "uploads", case, ".ingestion_meta.json")
    meta = json.load(io.open(p, encoding="utf-8"))
    return dict(meta.get("report_prefetch", {}).get("fields", {}) or {})


def _overrides(case):
    db = os.path.join(ROOT, "storage", "chat.db")
    if not os.path.exists(db):
        return {}
    con = sqlite3.connect(db)
    try:
        row = con.execute(
            "select data from user_overrides where session_id=?", (case,)
        ).fetchone()
    finally:
        con.close()
    if not row or not row[0]:
        return {}
    try:
        return json.loads(row[0])
    except Exception:
        return {}


def _base_state(case):
    """Reproduce app.py's own load order: prefetch fields first, then saved
    overrides applied on top (frontend/app.py::_load_overrides, ~line 518)."""
    ov = _overrides(case)
    fields = _prefetch_fields(case)
    for k, v in (ov.get("field_overrides", {}) or {}).items():
        if v:
            fields[k] = v
    h = ov.get("header_overrides", {}) or {}
    return _SS({
        "session_id": case,
        "selected_docs": [],
        "rb_fields": fields,
        "rb_header": {
            "ref_no": h.get("ref_no", ""),
            "date": h.get("date", ""),
            "regarding": h.get("regarding", ""),
            "policy_no": h.get("policy_no", ""),
            "insurer_claim_no": h.get("insurer_claim_no", ""),
            "insured_claim_no": h.get("insured_claim_no", ""),
            "insurer": h.get("insurer", ""),
        },
        "rb_custom_fields": ov.get("custom_fields", {}) or {},
        "rb_custom_sections": ov.get("custom_sections", []) or [],
        "rb_hidden_sections": ov.get("hidden_sections", []) or [],
        "rb_selected_photos": ov.get("photos", []) or [],
        "rb_include_obs": True,
    })


def _mutate(ss):
    """Exercise every high-risk override the brief names, deterministically:
    field deletion, field insertion, SI deletion, SI rename, custom field,
    custom section, hidden section, header override, photo_paths, clause
    selection, include_observation."""
    si_sec = "4. POLICY PARTICULARS"
    loss = "6. LOSS DETAILS"

    ss["_deleted_fields_" + si_sec] = {"si_ai_row_2", "si_ai_row_5"}   # SI deletion
    ss["_deleted_fields_" + loss] = {"affected_item_name"}             # field deletion
    ss["_inserted_fields_" + loss] = {                                 # field insertion
        1: [{"key": "zz_inserted_probe",
             "label": "Inserted Probe",
             "value": "PROBE VALUE"}]
    }
    ss.rb_fields["_label_si_ai_row_0"] = "RENAMED SI ROW ZERO"         # SI rename
    ss.rb_custom_fields = {
        loss: [{"key": "cf_probe", "label": "CF Probe", "value": "CF VAL"}]
    }
    ss.rb_custom_sections = [{
        "id": "cs1",
        "name": "Custom Section A",
        "rows": [{"key": "cs_k", "label": "CS Label", "value": "CS VAL"}],
    }]
    ss.rb_hidden_sections = ["8. DETAIL ABOUT THE SECURITY"]
    ss.rb_header["ref_no"] = "AKG/DL/26-27/PROBE"
    ss.rb_header["regarding"] = "PROBE REGARDING"
    ss.rb_selected_photos = [
        {"id": "p1", "path": "/probe/one.jpg", "filename": "one.jpg"},
        {"id": "p2", "path": "/probe/two.jpg", "filename": "two.jpg"},
        {"id": "p3", "path": "", "filename": "skipme.jpg"},
    ]
    ss.rb_fields["clause_selections"] = json.dumps(
        [{"order": 1, "name": "Probe Clause", "target": "policy_clauses"}])
    ss.rb_include_obs = False
    return ss


def _scenarios():
    for case in CASES:
        sub = "Solar" if case.endswith("03598") else "WTG"
        for rtype in ("ILA", "FSR"):
            for mut in (False, True):
                for fmt in ("pdf", "docx"):
                    tag = "{}_{}_{}_{}_{}".format(
                        case[-5:], rtype, sub, "mut" if mut else "base", fmt)
                    yield tag, case, "Engineering", rtype, sub, fmt, mut


def _ser(obj):
    # key ORDER is part of the contract, so no sort_keys
    return json.dumps(obj, ensure_ascii=False, indent=2, default=str)


def main(record=False):
    os.makedirs(GOLDEN, exist_ok=True)
    build_payload, field_sections, label = _resolve_build_payload()
    print("payload builder resolved from: " + label + "\n")

    # This suite replays REAL saved case state. The workspace reset of item 32
    # emptied storage/, so with no case on disk there is nothing to compare and
    # the honest result is SKIPPED, not a failure and not a false pass.
    missing = [c for c in CASES if not _have_case(c)]
    if missing:
        print("SKIPPED - no saved case state on disk for: " + ", ".join(missing))
        print("Process a case, then re-run (add --record once to set a new")
        print("baseline). The payload invariants themselves are guarded")
        print("independently by tools/test_plan_guards.py (U-1, W-9).")
        return

    print("FIELD_SECTIONS structure (the backend's deleted_fields keys)")
    for case in CASES:
        sub = "Solar" if case.endswith("03598") else "WTG"
        for rtype in ("ILA", "FSR"):
            ss = _base_state(case)
            fsm = field_sections(ss, rtype, sub)
            shape = {k: [f[0] for f in v] for k, v in fsm.items()}
            gp = os.path.join(GOLDEN, "field_sections_{}_{}.json".format(rtype, sub))
            if record:
                io.open(gp, "w", encoding="utf-8").write(_ser(shape))
                print("  REC   {}  ({} sections)".format(os.path.basename(gp), len(shape)))
            else:
                want = io.open(gp, encoding="utf-8").read() if os.path.exists(gp) else None
                check("FIELD_SECTIONS {}/{} unchanged ({} sections)".format(
                          rtype, sub, len(shape)),
                      want is not None and _ser(shape) == want,
                      "golden missing -- run --record from a known-good baseline"
                      if want is None else "structure drifted")

    print("\npayload equivalence")
    for tag, case, dept, rtype, sub, fmt, mut in _scenarios():
        ss = _base_state(case)
        if mut:
            _mutate(ss)
        fsm = field_sections(ss, rtype, sub)
        payload = build_payload(ss, dept, rtype, sub, fmt,
                                edited={}, field_sections_map=fsm)
        txt = _ser(payload)
        gp = os.path.join(GOLDEN, "payload_{}.json".format(tag))
        if record:
            io.open(gp, "w", encoding="utf-8").write(txt)
            print("  REC   payload_{}.json  ({:,} B)".format(tag, len(txt)))
        else:
            want = io.open(gp, encoding="utf-8").read() if os.path.exists(gp) else None
            ok = want is not None and txt == want
            detail = ""
            if want is not None and not ok:
                for i, (a, b) in enumerate(zip(txt.splitlines(), want.splitlines())):
                    if a != b:
                        detail = ("first diff line {}:\n          got:  {}\n"
                                  "          want: {}").format(i + 1, a[:110], b[:110])
                        break
                else:
                    detail = "length differs: got {} want {}".format(len(txt), len(want))
            check("payload {} byte-identical".format(tag), ok,
                  "golden missing -- run --record" if want is None else detail)

    print("\nAI reachability (must not expand)")
    src = _app_src()
    n_force = len(_re.findall(r"force_regenerate\s*=\s*True", src))
    check("exactly 1 force_regenerate=True call site", n_force == 1,
          "found {}".format(n_force))
    n_query = len(_re.findall(r'api_post\(\s*"/query"', src))
    check("exactly 3 /query call sites", n_query == 3, "found {}".format(n_query))
    n_refresh = len(_re.findall(r"/report/prefetch/\{[^}]+\}/refresh", src))
    check("exactly 3 prefetch refresh call sites", n_refresh == 3,
          "found {}".format(n_refresh))
    n_gen = len(_re.findall(r'api_post\(\s*"/report/generate"', src))
    check("exactly 1 /report/generate call site", n_gen == 1, "found {}".format(n_gen))
    n_up = len(_re.findall(r'\{API\}/upload"', src))
    check("exactly 1 /upload call site", n_up == 1, "found {}".format(n_up))
    check("no AI endpoint invoked in the same statement as a page switch",
          not _re.search(
              r'session_state\.page\s*=\s*"[a-z_]+"\s*;.*?(?:"/query"|"/report/generate"|/refresh)',
              src))

    print("\n{} checks, {} failed".format(_checks, len(_fails)))
    if _fails:
        for f in _fails:
            print("  - " + f)
        sys.exit(1)


if __name__ == "__main__":
    main(record="--record" in sys.argv)
