"""Post-real-test material-fact accounting -- generic, synthetic, offline.

A controlled real run reported 31 of 51 facts 'unaccounted' and 118 of 142 at
POST_RENDER. Most were the comparator, not the report: a date printed in another
format, a company with / without 'M/s.' and 'Ltd.', a person with / without the
honorific, two documents writing one address, a value the case record outranks, a
fact whose narrative is generated later, rows that are not affected property, a
withheld statement's DATE coinciding with the survey date. This suite fixes the
false positives WITHOUT weakening the validator: every contrast proves that a
genuinely different value is still unaccounted.
  F1  _retained by kind: dates, periods, parties, people, places (+ contrasts)
  F2  audit_facts: outranked-and-equal mapped, outranked-and-different named,
      narrative evidence AWAITS its owner stage, a document outside the bundle is
      still unaccounted, rows that are not affected property are withheld, a
      scanned-only amount is a surfaced conflict
  F3  the ledger: a withheld statement's bare date printed elsewhere is not the
      statement printed; its text printed is
  F4  policy content is NOT_APPLICABLE only by a decision on record (section
      terms of a section found not applicable, schedule items the loss never
      names); an APPLICABLE row that did not print is never SAFETY_WITHHELD
Every section is exception-safe: run against older code it reports each failure.
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import json
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                     # noqa: E402

TMP = tempfile.mkdtemp(prefix="fact_semantics_")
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
    except Exception as e:
        ok(False, "%s raised %s: %s" % (title, type(e).__name__, e))
        traceback.print_exc()


import _container_case_fixture as CC                     # noqa: E402


def f1():
    from backend.rag.fact_audit import _retained as R
    ok(R("04-10-26", ["04 Oct 2026"], "date_of_loss") and R("04.10.2026", ["2026-10-04"], "date_of_survey"),
       "F1 one date, any printed format")
    ok(not R("05.10.2026", ["04 Oct 2026"], "date_of_loss"), "F1c a different date is not retained")
    ok(R("Policy Effective from 00:00 hours, on 09/07/2026 to midnight of 08/07/2027",
         ["From 09-07-2026 To 08-07-2027"], "policy_period"), "F1 a period: both its dates")
    ok(not R("from 09/07/2026 to 08/07/2028", ["From 09-07-2026 To 08-07-2027"], "policy_period"),
       "F1c a different expiry is not retained")
    ok(R("Qzz Infra Ltd.\nCFS, QZP", ["M/s. Qzz Infra Limited\n9 Qzz Avenue"], "insured"),
       "F1 one company: 'Ltd.' / 'Limited', with or without 'M/s.'")
    ok(not R("Qzz Infra Ltd.", ["M/s. Qzz Infrastructure Limited"], "insured"),
       "F1c a different company is not retained")
    ok(R("Mr. Qzz Rep Kumar - Dy. Manager, Operations", ["Qzz Rep (9000000000)"], "held_in_presence_of"),
       "F1 one person: honorific, designation and phone are context")
    ok(not R(["Dy. Manager, operation"], ["Qzz Rep (9000000000)"], "held_in_presence_of"),
       "F1c a designation alone is not the person the report names")
    ok(R("Qzz CFS QZP", ["M/s Qzz Freight Station Limited, CFS, QZP, 3, Qzz Road, Qzzpur"], "location_of_loss"),
       "F1 one place written by two documents")
    ok(not R("Qzz Repairs, Plot 5, Durgapur 713201", ["CFS, QZP, 3, Qzz Road, Qzzpur 999099"], "location_of_loss"),
       "F1c another place is not retained")
    ok(not R("1,80,000", ["Rs. 1,50,000"], "estimated_loss"), "F1c a different amount is not retained")
    printed = ["• Sec I — AOG perils: 5% of claim amount subject to min. Rs. 1,00,000"]
    ok(R({"claim_type": "Sec I - AOG perils", "text": "5% of claim amount subject to min. Rs. 1,00,000"}, printed),
       "F1 a recorded excess printed with another dash style is retained")
    ok(not R({"claim_type": "Sec II - AOG perils", "text": "5% of claim amount subject to min. Rs. 1,00,000"}, printed),
       "F1c ... another section's provision is not")
    ok(not R({"claim_type": "Sec I - AOG perils", "text": "10% of claim amount subject to min. Rs. 1,00,000"}, printed),
       "F1c ... nor another percentage")


def f2():
    from backend.rag import fact_audit as FA
    from backend.rag.report_schema import get_schema
    repo, f, p = CC.filled("fire")
    a = FA.audit_facts(repo, f, p, "Fire", [x.key for x in get_schema("Fire", "ILA", "Fire")])
    un = {(u["doc"], u["key"]) for u in a["unaccounted"]}
    for doc, key in ((CC.NOTE, "date_of_loss"), (CC.JIR, "date_of_loss"), (CC.JIR, "date_of_survey"),
                     (CC.MOM, "date_of_survey"), (CC.POLICY, "policy_period"), (CC.POLICY, "insured"),
                     (CC.JIR, "insured"), (CC.NOTE, "location_of_loss"), (CC.JIR, "held_in_presence_of")):
        ok((doc, key) not in un, "F2 %s %s is no longer a false 'unaccounted'" % (doc, key))
    ok((CC.MOM, "held_in_presence_of") in un,
       "F2c a value the report does not carry (a designation alone) is still unaccounted")
    aw = {(u["doc"], u["key"]) for u in a.get("awaiting_owner_stage") or []}
    ok((CC.MOM, "cause_of_loss_short") in aw or (CC.JIR, "cause_of_loss_short") in aw,
       "F2 narrative evidence AWAITS the on-demand report narrative")
    a0 = FA.audit_facts(repo, f, p, "Fire", [])
    ok(not a0.get("awaiting_owner_stage") and any(u["key"] == "cause_of_loss_short" for u in a0["unaccounted"]),
       "F2c a report with no destination for it never lets a narrative fact wait: unaccounted")
    f_w = dict(f, fire_circumstances="The container was inspected at the site.",
               fire_pp_cause="The cause requires confirmation.")
    a1 = FA.audit_facts(repo, f_w, p, "Fire", [x.key for x in get_schema("Fire", "ILA", "Fire")])
    ok(any(u["key"] == "cause_of_loss_short" for u in a1["unaccounted"]),
       "F2c once the owning narrative is written WITHOUT the fact, it is unaccounted")
    na = {(u["doc"], u["key"]): u["why"] for u in a["not_applicable"]}
    ok("not affected property" in na.get((CC.TALLY, "item_quantities"), ""),
       "F2 tally rows (not affected property) are withheld, not lost")
    unres = {(u["doc"], u["key"]) for u in a["unresolved"]}
    ok((CC.MOM, "estimated_loss") in unres, "F2 the scanned-only estimate is a surfaced conflict")
    total = sum(a["counts"].values())
    ok(total == a["material_facts"], "F2 every material fact has exactly one state (%s)" % a["counts"])
    f2_ = dict(f, insured="M/s. Qzz Infrastructure Limited")
    a2 = FA.audit_facts(repo, f2_, p, "Fire", [x.key for x in get_schema("Fire", "ILA", "Fire")])
    why = {(u["doc"], u["key"]): u["why"] for u in a2["unaccounted"]}
    ok("website_api value, which states it differently" in why.get((CC.POLICY, "insured"), ""),
       "F2c a document value the case record outranks AND contradicts is named as such")


def f3():
    from backend.rag import fact_audit as FA
    fields = {"fire_statement": json.dumps({"source_document": "note.jpg", "fidelity": {
        "status": "STATEMENT_REQUIRES_CONFIRMATION"}})}
    base = dict(owner="statement", lifecycle_stage="POST_NARRATIVE", source="note.jpg",
                report_destination=["fire_eyewitness"])
    # 2026-10-14 (statement contract fire-stmt-2): a genuine statement is never
    # withheld -- it PRINTS, a labelled draft until approved -- so its facts are
    # accounted only where the artefact prints them under the statement's own
    # section (it used to be SAFETY_WITHHELD while awaiting verification)
    st, _d = FA._status(dict(base, semantic_type="statement_date", value="08/09/2026", fact_id="a"),
                        fields, {}, {}, "POST_RENDER", "DATE OF SURVEY 08-09-2026")
    ok(st == "UNACCOUNTED", "F3 a statement's date that is also the survey date never credits the "
                            "statement (%s)" % st)
    st2, _d = FA._status(dict(base, semantic_type="statement_summary", fact_id="b",
                              value="the guard saw smoke at the rear of the godown"),
                         fields, {}, {}, "POST_RENDER", "the guard saw smoke at the rear of the godown")
    ok(st2 == "UNACCOUNTED", "F3c statement text found only outside its own section is not the statement "
                             "printed (%s)" % st2)
    st3, d3 = FA._status(dict(base, semantic_type="statement_summary", fact_id="c",
                              value="the guard saw smoke at the rear of the godown"),
                         fields, {"fire_eyewitness": "At 2 AM the guard saw smoke at the rear of the godown."},
                         {}, "POST_RENDER", "")
    ok((st3, d3) == ("RETAINED", "OWNER_NARRATIVE"),
       "F3d a draft statement printed in its own section is retained there (%s)" % st3)


def f4():
    from backend.rag import fact_audit as FA
    sel = [{"list": "sum_insured", "section": "Sec A", "decision": "not_applicable", "name": "Plant",
            "amount": "10,00,000", "reason": "not engaged"},
           {"list": "sum_insured", "section": "Sec B", "decision": "applicable", "name": "Stock",
            "amount": "5,00,000", "reason": "engaged"},
           {"list": "excess", "section": "Sec C", "decision": "uncertain", "name": "5% of claim",
            "reason": "unjudged"}]
    fields = {"_policy_selection": json.dumps(sel), "affected_item_name": "Water pump motor",
              "affected_items_rows": json.dumps([{"item": "Control panel"}])}
    base = dict(owner="policy", lifecycle_stage="POST_POLICY", source="policy.pdf",
                report_destination=["policy_section_terms"])

    def st(kind, value, f=fields):
        return FA._status(dict(base, semantic_type=kind, value=value, fact_id=kind + str(value)),
                          f, {}, {}, "POST_RENDER", "")
    ok(st("section_terms", {"section": "Sec A", "kind": "condition", "text": "Warranty of sprinklers"})
       == ("UNACCOUNTED", None),
       "F4 a monetary row found NOT_APPLICABLE never decides that its section's terms are immaterial")
    ok(st("section_terms", {"section": "Sec B", "kind": "condition", "text": "Stock to be kept on pallets"})[0]
       == "UNACCOUNTED",
       "F4c an APPLICABLE section's condition with no printed destination stays a genuine omission")
    ok(st("section_terms", {"section": "Sec C", "kind": "exclusion", "text": "Wear and tear"})[0] == "UNACCOUNTED",
       "F4c an UNCERTAIN section's terms stay material")
    ok(st("section_terms", {"section": "Sec Z", "kind": "condition", "text": "Never judged"})[0] == "UNACCOUNTED",
       "F4c a section no decision reached is never assumed not applicable")
    ok(st("insured_items", {"description": "Forklift truck 3 ton", "identifier": "FL-2"})
       == ("UNACCOUNTED", None),
       "F4 a schedule item sharing no word with the affected property is NOT thereby inapplicable")
    ok(st("insured_items", {"description": "Submersible water pump 5 HP"})[0] == "UNACCOUNTED",
       "F4c a schedule item sharing a word of the affected property stays material (allocation open)")
    ok(st("insured_items", {"description": "Forklift truck 3 ton"}, {"_policy_selection": json.dumps(sel)})[0]
       == "UNACCOUNTED",
       "F4c no affected property on record: nothing is decided not applicable")
    cands = FA._withheld_candidates(fields)
    ok(not any("Stock" in c for c in cands) and any("Plant" in c for c in cands),
       "F4 an APPLICABLE selection row (stored lower-case) is never a withheld candidate")
    st_app = FA._status(dict(base, semantic_type="sum_insured_rows", value={"description": "Stock",
                                                                            "amount": "5,00,000"},
                             fact_id="si", report_destination=["fire_si_rows"]),
                        fields, {"fire_si_rows": ""}, {}, "POST_RENDER", "")
    ok(st_app[0] == "UNACCOUNTED",
       "F4 an APPLICABLE Sum Insured row missing from the artefact is a failure, never SAFETY_WITHHELD (%s)"
       % st_app[0])


section("F1. Retention by kind", f1)
section("F2. The material-fact audit on the real failure shapes", f2)
section("F3. The ledger's withheld-but-printed check", f3)
section("F4. Policy content: not applicable only by a decision on record", f4)
ok(FX.NET["calls"] == 0, "Z zero network / provider attempts")
print("\nfact lifecycle semantics: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
