"""
tools/test_report_builder_rows.py - Report Builder dynamic-row removal.

Generic regression for the state/rerun lifecycle behind "Remove": removing ANY
row of ANY Report Builder list - including the last one left - must leave the
user on the Report Builder workspace with the case, the report type, the other
sections and every other selection intact, and must never resurrect a row that
was removed.

The rule under test is not "Sum Insured" and not "the third row": it is that a
list which becomes empty renders empty, and that removing a row never rewrites
the page's identity or the widget state of a row that is still on screen.

Runs the real frontend through streamlit.testing.v1.AppTest with the HTTP layer
stubbed - no backend, no provider, no paid call.

    venv\\Scripts\\python.exe tools\\test_report_builder_rows.py
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "frontend"), os.path.join(ROOT, "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import test_frontend_render as R          # noqa: E402  (stub + AppTest helpers)

CHECKS = 0
FAILS = []

CATEGORIES = ["clauses", "warranties", "conditions", "exclusions",
              "addon_covers", "excess", "sum_insured"]
POLICY_SECTION = "4. POLICY PARTICULARS"


def check(name, ok, detail=""):
    global CHECKS
    CHECKS += 1
    if ok:
        print("  PASS  " + name)
    else:
        print("  FAIL  " + name + ("  -- " + detail if detail else ""))
        FAILS.append((name, detail))


# -- stub state the tests mutate --------------------------------------------
SELECTIONS = []
CANDIDATES = []


def _reset_stub():
    SELECTIONS[:] = [{"order": i, "list": c, "name": c + " item"}
                     for i, c in enumerate(CATEGORIES, start=1)]
    CANDIDATES[:] = [{"list": c, "name": c + " candidate", "reason": "held back",
                      "match_status": "none", "source_file": "Policy.pdf"}
                     for c in CATEGORIES]


_base_route = R._route


def _route(method, url, **kw):
    path = url.split("/api", 1)[-1].split("?")[0]
    if path.startswith("/overrides/") and path.endswith("/clauses"):
        R.CALLS.append((method, path))
        return {"candidates": list(CANDIDATES), "selections": list(SELECTIONS)}
    if "/clauses/select/" in path:
        order = int(path.rsplit("/", 1)[1])
        SELECTIONS[:] = [s for s in SELECTIONS if s["order"] != order]
        return {"ok": True}
    return _base_route(method, url, **kw)


def si_rows(n):
    return [{"sl_no": str(i + 1), "description": "Row %d" % i,
             "amount": "%d,00,00,000.00" % (i + 1), "level": 1,
             "value_kind": "main_si", "applies_to_loss": True,
             "source_file": "Policy.pdf"} for i in range(n)]


def start(si_n=4, rtype="ILA", sub="Solar"):
    fields = dict(R._PREFETCH_READY["fields"])
    fields["si_ai_rows"] = json.dumps(si_rows(si_n))
    fields["co_insurance_rows"] = json.dumps(
        [{"sno": str(i + 1), "insurer": "Insurer %d" % i, "percent": "25"}
         for i in range(4)])
    return R._app({"page": "report", "rb_step": 3, "rb_department": "Engineering",
                   "rb_report_type": rtype, "rb_sub_type": sub,
                   "rb_prefetch_status": "ready", "rb_fields": fields})


def carry(at):
    """Re-render from the resulting session state.

    A browser rerun starts from a clean element tree; AppTest keeps the previous
    one, so re-creating the app is what models what the user actually sees.
    """
    state = {k: at.session_state[k] for k in at.session_state.filtered_state}
    return R._app(state)


def fields_of(at):
    return dict(at.session_state["rb_fields"])


def rows_of(at):
    return json.loads(fields_of(at).get("si_ai_rows", "[]") or "[]")


def del_keys(at, needle):
    return [b.key for b in at.button
            if b.key and b.key.startswith("delf_") and needle in b.key]


def click(at, key):
    at.button(key=key).click().run()
    return carry(at)


def intact(at, label, rtype="ILA", sub="Solar"):
    """The page identity and everything outside the edited list."""
    f = fields_of(at)
    ok = (at.session_state["page"] == "report"
          and at.session_state["rb_step"] == 3
          and at.session_state["rb_report_type"] == rtype
          and at.session_state["rb_sub_type"] == sub
          and at.session_state["session_id"] == "AKG_DL_26-27_03598"
          and f.get("policy_no") == "OG-26-1113-4010-00000272"
          and str(f.get("cause_of_loss", "")).startswith("Short circuit")
          and not at.exception)
    check(label, ok, "page=%s step=%s exc=%s" % (
        at.session_state["page"], at.session_state["rb_step"],
        [str(e.value)[:120] for e in at.exception]))


# -- Sum Insured: every removal position -------------------------------------
def test_si_positions():
    print("\nSum Insured - remove first / middle / last")
    for pos, idx in (("first", 0), ("middle", 1), ("last", -1)):
        at = start(si_n=4)
        keys = del_keys(at, "si_ai_row_")
        before = [r["description"] for r in rows_of(at)]
        gone = before[idx]
        at = click(at, keys[idx])
        after = [r["description"] for r in rows_of(at)]
        check("remove %s: the row is gone" % pos, gone not in after, str(after))
        check("remove %s: the others survive in order" % pos,
              after == [d for d in before if d != gone], str(after))
        intact(at, "remove %s: workspace, case and report type intact" % pos)


def test_si_two_then_one():
    print("\nSum Insured - two rows, remove one, then the last one")
    at = start(si_n=2)
    at = click(at, del_keys(at, "si_ai_row_")[0])
    check("one row is left", [r["description"] for r in rows_of(at)] == ["Row 1"],
          str(rows_of(at)))
    intact(at, "two-to-one: workspace intact")
    at = click(at, del_keys(at, "si_ai_row_")[0])
    check("the final row is removable", rows_of(at) == [], str(rows_of(at)))
    intact(at, "one-to-zero: workspace intact")


def test_si_to_empty():
    print("\nSum Insured - remove every row, last one included")
    at = start(si_n=3)
    for step in range(3):
        keys = del_keys(at, "si_ai_row_")
        check("round %d: a row is removable" % step, len(keys) == 3 - step,
              str(len(keys)))
        at = click(at, keys[-1])
        intact(at, "round %d: still on the Report Builder workspace" % step)
    check("the list is empty", rows_of(at) == [], str(rows_of(at)))
    phantom = del_keys(at, "si_ai_row_") + del_keys(at, "sum_insured_")
    check("no phantom rows take its place", not phantom, str(phantom))
    check("the empty list still offers a way back",
          any(b.key == "si_add_first" for b in at.button),
          str([b.key for b in at.button][:12]))
    at = click(at, "si_add_first")
    check("a row can be added to an empty list", len(rows_of(at)) == 1,
          str(rows_of(at)))
    at = click(at, del_keys(at, "si_ai_row_")[0])
    check("and removed again", rows_of(at) == [], str(rows_of(at)))
    intact(at, "after add + remove the workspace is still the workspace")


def test_si_metadata_survives():
    print("\nSum Insured - the backend's row metadata is never flattened")
    at = start(si_n=3)
    at = click(at, del_keys(at, "si_ai_row_")[1])
    keep = rows_of(at)
    need = {"sl_no", "level", "value_kind", "applies_to_loss", "source_file"}
    check("every row keeps its backend metadata",
          all(need <= set(r) for r in keep), str(keep[:1]))


def test_si_repeated():
    print("\nSum Insured - repeated removals in one session")
    at = start(si_n=6)
    for _ in range(6):
        keys = del_keys(at, "si_ai_row_")
        if not keys:
            break
        at = click(at, keys[0])
    check("six removals in a row leave an empty list", rows_of(at) == [],
          str(rows_of(at)))
    intact(at, "six removals: workspace intact")


# -- Co-insurance rows -------------------------------------------------------
def _coi(at):
    return json.loads(fields_of(at).get("co_insurance_rows", "[]") or "[]")


def test_co_insurance():
    print("\nCo-insurance - remove first / last / final (the FSR carries the table)")
    at = start(rtype="FSR", sub="Erection")
    keys = [b.key for b in at.button if b.key and b.key.startswith("_coi_del_")]
    check("co-insurance rows are removable", len(keys) == 4, str(keys))
    at = click(at, keys[0])
    check("removing the first leaves the rest", len(_coi(at)) == 3, str(_coi(at)))
    check("the removed insurer does not come back",
          "Insurer 0" not in [r["insurer"] for r in _coi(at)], str(_coi(at)))
    for _ in range(4):
        keys = [b.key for b in at.button if b.key and b.key.startswith("_coi_del_")]
        if not keys:
            break
        at = click(at, keys[-1])
        intact(at, "co-insurance down to %d row(s): workspace intact" % len(_coi(at)),
               "FSR", "Erection")
    check("co-insurance can be emptied", _coi(at) == [], str(_coi(at)))
    check("an empty co-insurance table still offers Add",
          any(b.key and b.key.startswith("_coi_add") for b in at.button),
          str([b.key for b in at.button if b.key and "_coi" in b.key]))


# -- Policy item lists: clauses / warranties / ... / excess / sum insured ----
def test_policy_lists():
    print("\nPolicy item lists - remove a selection in every category")
    for cat in CATEGORIES:
        _reset_stub()
        at = start()
        target = [s for s in SELECTIONS if s["list"] == cat][0]
        keys = [b.key for b in at.button
                if b.key and b.key.startswith("clause_del_")
                and b.key.endswith("_%d" % target["order"])]
        if not keys:
            check("%s: a selection is removable" % cat, False, "no Remove button")
            continue
        at = click(at, keys[0])
        left = [s["list"] for s in SELECTIONS]
        check("%s: the selection is removed" % cat, cat not in left, str(left))
        check("%s: every other category is untouched" % cat,
              sorted(left) == sorted(c for c in CATEGORIES if c != cat), str(left))
        intact(at, "%s: workspace, case and report type intact" % cat)


def test_policy_list_to_empty():
    print("\nPolicy item lists - remove every selection there is")
    _reset_stub()
    at = start()
    for _ in range(len(CATEGORIES) + 1):
        keys = [b.key for b in at.button
                if b.key and b.key.startswith("clause_del_")]
        if not keys:
            break
        at = click(at, keys[-1])
        intact(at, "%d selection(s) left: workspace intact" % len(SELECTIONS))
    check("every selection can be removed", SELECTIONS == [], str(SELECTIONS))
    check("an empty selection list still renders", not at.exception,
          str([str(e.value)[:120] for e in at.exception]))


def test_cross_section():
    print("\nCross-section - one list emptied, everything else preserved")
    _reset_stub()
    at = start(si_n=2)
    for _ in range(2):
        keys = del_keys(at, "si_ai_row_")
        if not keys:
            break
        at = click(at, keys[-1])
    check("Sum Insured is empty", rows_of(at) == [], str(rows_of(at)))
    check("co-insurance is untouched", len(_coi(at)) == 4, str(_coi(at)))
    check("every policy-item selection is untouched",
          len(SELECTIONS) == len(CATEGORIES), str(len(SELECTIONS)))
    check("hidden sections untouched",
          list(at.session_state["rb_hidden_sections"]) == [],
          str(at.session_state["rb_hidden_sections"]))
    intact(at, "cross-section: workspace intact")


def test_report_type_switch():
    print("\nILA / FSR - a removal in one report type does not leak")
    at = start(si_n=3, rtype="FSR", sub="Erection")
    at = click(at, del_keys(at, "si_ai_row_")[-1])
    intact(at, "FSR-Erection: workspace intact after a removal", "FSR", "Erection")
    check("FSR: the row is gone", len(rows_of(at)) == 2, str(rows_of(at)))
    state = {k: at.session_state[k] for k in at.session_state.filtered_state}
    state["rb_report_type"] = "ILA"
    at2 = R._app(state)
    rows = json.loads(dict(at2.session_state["rb_fields"])["si_ai_rows"])
    check("switching report type keeps the edited list and does not restore it",
          len(rows) == 2 and not at2.exception,
          str([str(e.value)[:120] for e in at2.exception]))


def test_reload():
    print("\nReload - a removal survives a fresh page load")
    at = start(si_n=3)
    at = click(at, del_keys(at, "si_ai_row_")[0])
    saved = dict(fields_of(at))
    fresh = R._app({"page": "report", "rb_step": 3, "rb_department": "Engineering",
                    "rb_report_type": "ILA", "rb_sub_type": "Solar",
                    "rb_prefetch_status": "ready", "rb_fields": saved})
    rows = json.loads(dict(fresh.session_state["rb_fields"])["si_ai_rows"])
    check("the removed row does not return on reload", len(rows) == 2, str(rows))
    check("the reloaded page renders", not fresh.exception,
          str([str(e.value)[:120] for e in fresh.exception]))


def test_no_template_when_never_extracted():
    print("\nA case whose policy carries no schedule keeps its own fallback")
    fields = dict(R._PREFETCH_READY["fields"])
    fields.pop("si_ai_rows", None)
    at = R._app({"page": "report", "rb_step": 3, "rb_department": "Engineering",
                 "rb_report_type": "ILA", "rb_sub_type": "Solar",
                 "rb_prefetch_status": "ready", "rb_fields": fields})
    check("no extraction at all still shows the manual Sum Insured rows",
          bool(del_keys(at, "sum_insured_")) and not at.exception,
          str(del_keys(at, "sum_insured_"))[:200])


def main():
    R._install_stub()
    import requests
    requests.get = lambda url, **kw: R._Resp(_route("GET", url, **kw))
    requests.post = lambda url, **kw: R._Resp(_route("POST", url, **kw))
    requests.delete = lambda url, **kw: R._Resp(_route("DELETE", url, **kw))
    _reset_stub()

    print("Report Builder row removal (stubbed HTTP, no backend, no provider)")
    test_si_positions()
    test_si_two_then_one()
    test_si_to_empty()
    test_si_metadata_survives()
    test_si_repeated()
    test_co_insurance()
    test_policy_lists()
    test_policy_list_to_empty()
    test_cross_section()
    test_report_type_switch()
    test_reload()
    test_no_template_when_never_extracted()

    print("\n%d checks, %d failed" % (CHECKS, len(FAILS)))
    if FAILS:
        for n, d in FAILS:
            print("  - %s: %s" % (n, d))
        sys.exit(1)


if __name__ == "__main__":
    main()
