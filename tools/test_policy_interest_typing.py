"""Post-real-test policy hardening -- generic, synthetic, offline, zero network.

The failure SHAPES of a controlled real run (tools/_container_case_fixture.py; nothing
names the real case):
  P1  INSURED INTEREST: a reefer container held in a CFS's custody, a policy with an
      own-equipment section AND a care-and-custody liability section, the relevance
      stage tying the loss to the wrong one -> neither is applied; both stay
      candidates (Fire AND Engineering), the excess requires confirmation.
      Contrasts: own property / single-exposure policy / own-property wording that
      extends to others' property -> the verdicts stand.
  P2  SUM INSURED TYPING: a schedule figure its section's own term states as an
      AOA / AOY limit is a LIMIT (never a sum insured, never in a total); the
      declared value printed beside it is kept as a declared value. Contrasts: a
      row labelled 'Sum Insured', a different figure.
  P3  TOTAL SUM INSURED: never a limit; the existing contract (no printed total ->
      the applicable sum insured rows) is unchanged for genuine sums insured.
  P4  a premium / tax 'Total' is never the Total Sum Insured.
  P5  the relevance prompt and loss brief carry the insured-interest rule; a case
      without the finding sends an unchanged brief (no re-judgement is triggered).
Every section is exception-safe: run against older code it reports each failure.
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
import socket
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _no_network(*_a, **_k):
    raise RuntimeError("network access attempted in an offline suite")


socket.socket.connect = _no_network          # before anything else runs
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                     # noqa: E402

TMP = tempfile.mkdtemp(prefix="policy_interest_")
FX.offline(TMP)
import backend.llm.router as _RT                          # noqa: E402


def _forbid_provider(*_a, **_k):
    raise RuntimeError("provider call attempted in an offline suite")


_RT._cloud_complete = _forbid_provider
CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def section(title, fn):
    print("\n" + title)
    try:
        fn()
    except Exception as e:                    # an older build: every check of it fails
        ok(False, "%s raised %s: %s" % (title, type(e).__name__, e))
        traceback.print_exc()


import _container_case_fixture as CC                     # noqa: E402


def _sel(fields, lst="sum_insured"):
    return [e for e in json.loads(fields.get("_policy_selection") or "[]")
            if isinstance(e, dict) and e.get("list") == lst]


def _variant_repo(profile="fire", drop_sec2=False, own=False, extends=False):
    """The fixture, edited: own property (no other owner named), no Sec II, or an
    own-property cover that extends to others' property."""
    repo = CC.make_repo(profile)
    ps = repo["documents"][CC.POLICY]["fields"]["policy_structure"]
    if drop_sec2:
        for k in ("sum_insured_rows", "excess", "section_terms"):
            ps[k] = [r for r in ps[k] if r.get("section") != CC.SEC2]
    if extends:
        ps["section_terms"][0]["text"] += ", including property of others held in trust"
    if own:
        repo["_cache_bundle"] = (repo["_cache_bundle"]
                                 .replace("contract copy with the owner of the container, ", "")
                                 .replace("Shipping Line : Qzz Lines", ""))
    repo["by_field"]["policy_structure"] = [{"value": copy.deepcopy(ps), "source": CC.POLICY,
                                             "doc_type": "POLICY"}]
    return repo


def _fill(repo):
    from backend.rag import repo_fill as RF
    return RF.fill_exact_fields(repo, dict(CC.API_FIELDS), CC.api_prov())


# ═══ P1 insured interest ════════════════════════════════════════════════════
def p1():
    repo, f, p = CC.filled("fire")
    si = _sel(f)
    ok(len(si) >= 2 and all(e["decision"] == "uncertain" for e in si),
       "P1 Fire: no sum insured row of either section is applied (%s)"
       % [(e["section"], e["decision"]) for e in si])
    ok(all("insured interest" in e["reason"] for e in si if e["section"] in (CC.SEC1, CC.SEC2)),
       "P1 every held row names why: the insured interest is unresolved")
    ok(not f.get("fire_si_rows") and not f.get("fire_excess_rows"),
       "P1 nothing auto-printed: no applicable sum insured, no applicable excess")
    ok("INSURED_INTEREST_UNRESOLVED" in str(f.get("_coverage_notes")),
       "P1 the surveyor is told (INSURED_INTEREST_UNRESOLVED)")
    ok("another party's" in str(f.get("_insured_interest")) and "container" in str(f.get("_insured_interest")),
       "P1 the finding names the property and that its owner is another party")
    st = repo["documents"][CC.POLICY]["fields"]["policy_structure"]["sum_insured_rows"][0]
    ok(st.get("applies_to_loss") is True, "P1 the STORED verdict is untouched (evidence kept, decision gated)")
    from backend.api import report as R
    model = R.compose_fire_ila({"raw_fields": R._apply_fmt(dict(f)), "field_provenance": p})
    pol = {r["label"]: r for s in model["sections"] if s["key"] == "policy_particulars" for r in s["rows"]}
    ok("requires confirmation" in pol["EXCESS"]["value"].lower(), "P1 EXCESS: requires confirmation")
    ok("requires confirmation" in pol["TOTAL SUM INSURED"]["value"].lower(),
       "P1 TOTAL SUM INSURED: requires confirmation, never a section's limit")
    rows = (pol["SUM INSURED"].get("table") or {}).get("rows") or []
    ok(any("limit, any one accident / any one year" in r[0] and "2,00,00,000" in r[1] for r in rows)
       and any("declared value" in r[0] and "12,34,56,789" in r[1] for r in rows),
       "P1 the recorded values print typed: the AOA/AOY limit and the declared value")
    ok("To Be Filled By User" not in json.dumps(pol["SUM INSURED"]) and
       "To Be Filled By User" not in pol["TOTAL SUM INSURED"]["value"],
       "P1 no placeholder beside source-supported policy values")
    # Engineering: the same gate on the same engine
    _r2, f2, _p2 = CC.filled("")
    rows2 = json.loads(f2.get("si_ai_rows") or "[]")
    ok(rows2 and not any(r.get("applies_to_loss") is True for r in rows2),
       "P1 Engineering: no sum insured row is applied either")
    ok("25,000" not in str(f2.get("policy_excess") or ""), "P1 Engineering: the Sec I excess is not printed")


def p1_contrasts():
    f, _p = _fill(_variant_repo(own=True))
    ok(not f.get("_insured_interest"), "P1c own property: no interest finding is made")
    si = {e["section"]: e["decision"] for e in _sel(f)}
    ok(si.get(CC.SEC1) == "applicable", "P1c own property: the Sec I verdict stands (%s)" % si)
    f, _p = _fill(_variant_repo(drop_sec2=True))
    si = {e["section"]: e["decision"] for e in _sel(f)}
    ok(si.get(CC.SEC1) == "applicable", "P1c a single-exposure policy is never gated (%s)" % si)
    f, _p = _fill(_variant_repo(extends=True))
    si = {e["section"]: e["decision"] for e in _sel(f)}
    ok(si.get(CC.SEC1) == "applicable",
       "P1c an own-property cover extending to others' property in trust still responds (%s)" % si)
    ok(si.get(CC.SEC2) != "applicable",
       "P1c ... and the engaged section's gating keeps the liability section out of the report")


# ═══ P2 sum insured typing ══════════════════════════════════════════════════
def p2():
    from backend.rag import repo_fill as RF
    ps = copy.deepcopy(CC.policy_structure())
    RF.type_si_rows(ps)
    r0 = ps["sum_insured_rows"][0]
    ok(r0.get("value_kind") == "limit" and r0.get("value_type") == "limit, any one accident / any one year",
       "P2 the figure its section's term states as an AOA/AOY limit is typed as that limit")
    dv = [r for r in ps["sum_insured_rows"] if r.get("value_kind") == "declared_value"]
    ok(len(dv) == 1 and RF._amount_value(dv[0]["amount"]) == 123456789
       and dv[0]["section"] == CC.SEC1, "P2 the declared value printed beside it is kept, typed")
    ok(ps["sum_insured_rows"][1].get("value_type") == "limit, any one accident / any one year",
       "P2 a liability section's AOA/AOY figure is a limit too")
    ps2 = {"sum_insured_rows": [{"description": "Sum Insured - Stock", "amount": "5,00,000",
                                 "section": "S1", "level": 1}],
           "section_terms": [{"section": "S1", "kind": "limit",
                              "text": "liability limited to Rs. 5,00,000 for AOA"}]}
    RF.type_si_rows(ps2)
    ok(not ps2["sum_insured_rows"][0].get("value_type"), "P2c a row labelled 'Sum Insured' stays a sum insured")
    ps3 = {"sum_insured_rows": [{"description": "Plant", "amount": "7,00,000", "section": "S1", "level": 1}],
           "section_terms": [{"section": "S1", "kind": "limit",
                              "text": "liability limited to Rs. 5,00,000 for AOA"}]}
    RF.type_si_rows(ps3)
    ok(not ps3["sum_insured_rows"][0].get("value_type"), "P2c a different figure is never retyped")
    rows = [{"description": "Stock", "amount": "10,00,000", "section": "A", "level": 1, "value_kind": "main_si"},
            {"description": "Liability", "amount": "5,00,000", "section": "B", "level": 1, "value_kind": "limit"}]
    ok(RF.fire_si_counted(rows) == [True, False] and RF.fire_si_total(rows) == 1000000,
       "P2 a limit is never added to a total")


# ═══ P3 total sum insured ═══════════════════════════════════════════════════
def p3():
    from backend.api import report as R
    f, p = _fill(_variant_repo(own=True))
    model = R.compose_fire_ila({"raw_fields": R._apply_fmt(dict(f)), "field_provenance": p})
    pol = {r["label"]: r for s in model["sections"] if s["key"] == "policy_particulars" for r in s["rows"]}
    ok(pol["TOTAL SUM INSURED"]["value"] == R.FIRE_TOTAL_SI_LIMITS,
       "P3 an applicable LIMIT is never printed as the Total Sum Insured: %r" % pol["TOTAL SUM INSURED"]["value"])
    rows = (pol["SUM INSURED"].get("table") or {}).get("rows") or []
    ok(any("(limit, any one accident / any one year)" in r[0] for r in rows),
       "P3 the applicable row says what its figure is")
    prov = [s for s in model["sections"] if s["key"] == "provision"][0]["paras"][0]
    # 2026-10-23: PROVISION AMOUNT is the ONE standard reserve sentence; the limit is
    # stated beside its row in the SUM INSURED table (above), never in the provision
    ok(prov == R.FIRE_PROVISION_TEXT.format(amount="Rs. " + R._FIRE_SLOT)
       and "limit" not in prov.lower() and "sum insured" not in prov.lower(),
       "P3 the provision paragraph states neither a limit nor an 'applicable Sum Insured': %r" % prov)
    si = [{"description": "Stock", "amount": "3,00,000", "section": "S1", "level": 1,
           "value_kind": "main_si", "relevance": "the stock damaged"},
          {"description": "Furniture", "amount": "1,00,000", "section": "S1", "level": 1,
           "value_kind": "main_si", "relevance": "the furniture damaged"}]
    raw = dict(f, fire_si_rows=json.dumps(si), _policy_selection="[]")
    m2 = R.compose_fire_ila({"raw_fields": R._apply_fmt(raw), "field_provenance": p})
    pol2 = {r["label"]: r for s in m2["sections"] if s["key"] == "policy_particulars" for r in s["rows"]}
    ok(pol2["TOTAL SUM INSURED"]["value"] == "Rs. 4,00,000",
       "P3 contract unchanged: genuine sums insured, no printed total -> their total")


# ═══ P4 premium total ═══════════════════════════════════════════════════════
def p4():
    from backend.rag.report_prefetch import total_si_from_text as T
    ok(T("Premium 5,00,000.00\nCGST 45,000.00\nTotal\n5,90,000.00") == "",
       "P4 a premium 'Total' is never the Total Sum Insured")
    ok(T("Gross premium  Total  Rs. 13,42,000.00 (Rupees Thirteen Lakh Forty Two Thousand)") == "",
       "P4 ... nor a 'Total' with a currency figure on its line")
    ok(T("Total Sum Insured: 1,50,00,000") == "1,50,00,000", "P4c 'Total Sum Insured' is read")
    ok(T("Total SI\n: INR 2,50,00,000.00") == "2,50,00,000.00", "P4c 'Total SI' on the next line is read")
    ok(T("Total S.I. Rs. 75,00,000") == "75,00,000", "P4c 'Total S.I.' is read")
    ok(T("Total Signed copies 123456") == "", "P4c 'Total Signed' is not 'Total SI'")


# ═══ P5 prompt / brief ══════════════════════════════════════════════════════
def p5():
    from backend.rag import doc_repo as DR
    ok("INSURED INTEREST" in DR._REJUDGE_PROMPT and "care, custody or control" in DR._REJUDGE_PROMPT,
       "P5 the relevance prompt carries the insured-interest rule")
    ok("never judge from the size of a figure" in DR._REJUDGE_PROMPT.lower(),
       "P5 the rule adds no figure and changes no earlier rule")
    base = {"affected_item_name": "condenser coil unit", "cause_of_loss": "impact"}
    line = "the claim documents record the affected container as another party's property"
    ok("Insured interest in the affected property: " + line in DR.build_loss_context(dict(base, _insured_interest=line)),
       "P5 the loss brief carries the finding")
    ok("Insured interest" not in DR.build_loss_context(base)
       and DR.build_loss_context_key(base) == DR.build_loss_context_key(dict(base, _insured_interest="")),
       "P5 a case without the finding keeps its brief and its relevance key (no re-judgement)")


section("P1. Insured interest (Fire + Engineering)", p1)
section("P1c. Contrasts: own property / single exposure / extension to others", p1_contrasts)
section("P2. Sum insured typing", p2)
section("P3. Total sum insured", p3)
section("P4. A premium total is never the Total Sum Insured", p4)
section("P5. Relevance prompt and loss brief", p5)
ok(FX.NET["calls"] == 0, "Z zero network / provider attempts")
print("\npolicy interest typing: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
