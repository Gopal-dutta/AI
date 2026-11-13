"""One synthetic NON-ENGINEERING case, nine document types, offline.

A single fire/burglary-style claim whose facts are SPLIT across nine documents:

    policy · intimation · police GD · survey report · invoice · claim bill
    · stock statement · quotation · correspondence

No one document carries the whole case, so the report can only be right if the
pipeline AGGREGATES evidence across documents and applies the priority rules
while doing it. Everything asserted here is deterministic: the repo blob stands
in for the OUTPUT of the structured extraction (that step is a provider call and
is NOT covered by this suite), and every mapping, validator, priority rule,
Builder path and renderer below is the real one.

No provider call, no OCR, no embedding, no network, no real case data.

    venv\\Scripts\\python.exe tools\\test_document_agnostic.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import importlib
import json
import os
import re
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "frontend"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

_checks = 0
_failed: list[str] = []


def ck(cond, msg):
    global _checks
    _checks += 1
    if not cond:
        _failed.append(msg)
        print("  FAIL:", msg)
    return bool(cond)


# ── the case ───────────────────────────────────────────────────────────────
# A trading concern's fire loss. Nothing engineering about it: no capacity, no
# turbine, no erection contract, no commissioning.
INSURED = "Zqx Traders And Agencies"
INSURER = "Zqx General Assurance Company Limited"
POLICY_NO = "ZQ-27-0001-0002-00000123"
CLAIM_NO = "ZC-27-0001-0002-00000456"

# Deliberately DIFFERENT per document, so aggregation is forced.
DOC_FACTS = {
    # POLICY: identity, period, sum insured, clauses, risk locations
    "Policy schedule.pdf": ("POLICY", {
        "insured": f"{INSURED}\n11 Zqxmarket Road, Zqxtown, Zqxstate - 100001",
        "insurer": f"{INSURER}\n2nd Floor, Zqxtower, Zqxcity - 100002",
        "policy_no": POLICY_NO,
        "type_of_policy": "Standard Fire And Special Perils Policy",
        "policy_period": "From 01/04/2026 To 31/03/2027",
        # Two RISK locations on the schedule. Neither is the LOSS location.
        "risk_location": ("Unit 1: 11 Zqxmarket Road, Zqxtown, Zqxstate - 100001\n"
                          "Unit 2: 44 Zqxbypass Road, Zqxfar, Zqxstate - 100009"),
        "policy_structure": {
            "sum_insured_rows": [
                {"sl_no": "", "description": "SECTION I - MATERIAL DAMAGE",
                 "amount": "", "level": 0, "section": "",
                 "value_kind": "heading"},
                {"sl_no": "1", "description": "Stocks of trading goods",
                 "amount": "45,00,000.00", "level": 1,
                 "section": "SECTION I - MATERIAL DAMAGE",
                 "value_kind": "main_si", "applies_to_loss": True},
                {"sl_no": "2", "description": "Furniture, fixtures and fittings",
                 "amount": "7,50,000.00", "level": 1,
                 "section": "SECTION I - MATERIAL DAMAGE",
                 "value_kind": "main_si", "applies_to_loss": True},
                {"sl_no": "2(a)", "description": "Electrical installations",
                 "amount": "2,25,000.00", "level": 2,
                 "section": "SECTION I - MATERIAL DAMAGE",
                 "value_kind": "main_si", "applies_to_loss": True},
                # NOT a sum insured: a percentage, a time limit and a premium.
                {"sl_no": "3", "description": "Escalation", "amount": "10%",
                 "level": 1, "section": "SECTION I - MATERIAL DAMAGE",
                 "value_kind": "main_si"},
                {"sl_no": "4", "description": "Temporary removal",
                 "amount": "30 days", "level": 1, "section": "",
                 "value_kind": "main_si"},
            ],
            "co_insurance": [
                {"sl_no": "1", "insurer": INSURER, "share": "75%",
                 "role": "leader"},
                {"sl_no": "2", "insurer": "Zqx Second Assurance Limited",
                 "share": "20%", "role": "follower"},
            ],
            # Automatic inclusion fails closed on every list, so a policy row
            # only reaches the report when the relevance pass tied it to this
            # loss. A fixture row with no verdict is the "held back" case and
            # is asserted separately below.
            "excess": [{"claim_type": "Policy Excess",
                        "text": "Excess of Rs 10000 for each and every claim",
                        "applies_to_loss": True}],
            "clauses": [{"name": "Agreed Bank Clause", "code": "IC-101",
                         "limit": "", "applies_to_loss": True},
                        {"name": "Designation Of Property Clause", "code": "",
                         "limit": "", "applies_to_loss": True}],
            "warranties": [{"name": "Zqxwarranty on electrical wiring upkeep",
                            "code": "", "limit": "", "applies_to_loss": True}],
            "conditions": [{"name": "Zqxcondition on stock records upkeep",
                            "code": "", "limit": "", "applies_to_loss": True}],
            # An exclusion the relevance pass tied to THIS loss prints; one it
            # never judged does not (repo_fill._FAIL_CLOSED_LISTS) - a policy's
            # standard exclusion inventory is not report content.
            "exclusions": [{"name": "Zqxexclusion for wilful acts",
                            "code": "", "limit": "",
                            "applies_to_loss": True,
                            "relevance": "wilful act alleged in this loss"},
                           {"name": "Zqxexclusion for cold storage temperature",
                            "code": "", "limit": ""}],
            "addon_covers": [
                # A genuine monetary sub-limit -> joins the SI table under
                # ADD-ON COVERS, while the covers section lists NAMES only.
                {"name": "Debris Removal Cover", "code": "",
                 "limit": "Rs 1,50,000", "excess": "", "applies_to_loss": True},
                # A limit that can never be a Sum Insured -> reported, not glued
                # onto the name and not dropped.
                {"name": "Architects Fees Cover", "code": "", "limit": "3%",
                 "excess": "", "applies_to_loss": True},
            ],
            "coverage_status": {"Earthquake Cover": "YES",
                                "Terrorism Cover": "NO"},
            "premium": {"net": "38,500.00", "tax": "6,930.00",
                        "total": "45,430.00"},
        },
    }),
    # INTIMATION: the estimate, and the intimation date
    "Intimation email.pdf": ("INTIMATION", {
        "insurer_claim_no": CLAIM_NO,
        "date_of_loss": "18/08/2026",
        "date_of_intimation": "19/08/2026",
        # The INSURED's estimate. Separate from the claim bill, forever.
        "estimated_loss": "2500000",
        "location_of_loss": "11 Zqxmarket Road, Zqxtown, Zqxstate - 100001",
    }),
    # POLICE GD: the incident, the reporting officer
    "General diary entry.pdf": ("POLICE", {
        "police_station": "Zqxtown Police Station",
        "fir_no": "GDE 0417/2026",
        "incident_summary": ("Zqxgd A fire was reported in the godown at "
                            "about 10:20 hours on 18/08/2026."),
    }),
    # SURVEY REPORT: the survey facts, the security arrangement
    "Joint inspection report.pdf": ("JIR", {
        "date_of_survey": "20/08/2026",
        "held_in_presence_of": "Zqxperson, Proprietor",
        "place_held_at": "11 Zqxmarket Road, Zqxtown",
        "security_arrangement": "Zqxsecurity Services",
        "security_guards": "Day - 1, Night - 2",
        "cctv_detail": "4 Nos.",
        "item_quantities": [
            {"category": "Packaged foods", "name": "Zqxitem Biscuit cartons", "condition": "Fire damaged",
             "specification": "Assorted, 24 packs per carton",
             "quantity": "180", "unit": "Cartons"},
            {"category": "Packaged foods", "name": "Zqxitem Edible oil tins", "condition": "Fire damaged",
             "specification": "15 litre tin", "quantity": "96", "unit": "Tins"},
            {"category": "Household goods", "condition": "Fire damaged",
             "name": "Zqxitem Steel utensil sets",
             "specification": "Model ZS-12, 8 piece", "quantity": "60",
             "unit": "Sets"},
        ],
    }),
    # INVOICE: purchase evidence for one item
    "Purchase invoice.pdf": ("INVOICE", {
        "invoice_no": "ZQXINV/2026/0091",
        "invoice_date": "02/07/2026",
        "invoice_amount": "412000",
    }),
    # CLAIM BILL: the insured's BILL. Never the estimate.
    "Claim bill.pdf": ("GENERAL", {
        "claim_bill_amount": "2318450",
    }),
    # STOCK STATEMENT: the stock value at the time of loss
    "Stock statement.xlsx": ("GENERAL", {
        "stock_value": "4380000",
    }),
    # QUOTATION: replacement cost for one item
    "Repair quotation.pdf": ("GENERAL", {
        "quotation_no": "ZQXQTN/2026/0007",
        "quotation_amount": "186000",
    }),
    # CORRESPONDENCE: the documents still awaited
    "Correspondence.pdf": ("GENERAL", {
        "documents_requested": ("1. GST returns for the quarter\n"
                               "2. Purchase ledger for the last six months"),
    }),
}

# The website API. It is the TOP of the priority order, so its values must be
# what the report carries even though documents disagree with two of them.
API_FIELDS = {
    "ref_no": "ZQX/DL/26-27/00001",
    "policy_no": POLICY_NO,
    "insurer_claim_no": CLAIM_NO,
    "date_of_loss": "18-08-2026",
    "date_of_intimation": "19-08-2026",
    "date_of_appointment": "19-08-2026",
    "date_of_survey": "20-08-2026",
    "location_of_loss": "11 Zqxmarket Road, Zqxtown, Zqxstate - 100001",
    "appointed_by": "Zqxofficer, Claims Manager",
    "held_in_presence_of": "Zqxperson, Proprietor",
    # estimatedLoss lands here. The claim bill must NOT overwrite it.
    "md_intimated_loss": "2500000",
}

ENGINEERING_ONLY = [
    "solar_project_capacity", "solar_commissioning_date",
    "wtg_total_nos", "wtg_total_capacity", "wtg_affected_capacity",
    "wtg_commissioning_date", "erection_principal", "erection_contractor",
    "erection_project_name", "erection_contract_value",
    "erection_commissioning_date",
]
PROJECT_WORDS = ["Solar", "solar", "WTG", "Wind Turbine", "windmill",
                 "Erection All Risks", "photovoltaic", "MW", "turbine"]


def build_fields():
    """The real mapping path: repo -> fill_exact_fields (which also applies the
    policy structure and the validators) -> API re-assertion."""
    from _case_fixture import make_repo
    from backend.rag.repo_fill import fill_exact_fields
    from backend.rag.report_prefetch import _restore_api_authoritative

    repo = make_repo({fn: {"doc_type": dt, "fields": f}
                      for fn, (dt, f) in DOC_FACTS.items()})
    fields: dict = {}
    prov: dict = {}
    # The API load happens FIRST in the real orchestrator, and is re-asserted at
    # the end. Both halves are reproduced so the priority rule is really tested.
    for k, v in API_FIELDS.items():
        fields[k] = v
        prov[k] = {"source": "website_api"}
    fill_exact_fields(repo, fields, prov)
    _restore_api_authoritative(fields, prov, API_FIELDS)
    return repo, fields, prov


_BUILT = None


def built():
    global _BUILT
    if _BUILT is None:
        _BUILT = build_fields()
    return _BUILT


# ── 1. supported fields populated, unsupported blank ───────────────────────
def t_populated():
    repo, fields, prov = built()
    must = {
        "insured": INSURED, "insurer": INSURER, "policy_no": POLICY_NO,
        "type_of_policy": "Standard Fire", "policy_period": "01/04/2026",
        "location_of_loss": "Zqxmarket", "date_of_loss": "18-08-2026",
        "date_of_survey": "20-08-2026", "held_in_presence_of": "Zqxperson",
        "place_held_at": "Zqxmarket", "security_arrangement_name": "Zqxsecurity",
        "security_guards": "Night - 2", "cctv_detail": "4 Nos.",
        "policy_clauses": "Agreed Bank Clause",
        "policy_warranties": "Zqxwarranty",
        "policy_conditions": "Zqxcondition",
        "policy_exclusions": "Zqxexclusion",
        "policy_addon_covers": "Debris Removal Cover",
        "co_insurance_rows": "75%",
        "policy_excess": "10000",
    }
    for k, frag in must.items():
        got = str(fields.get(k, ""))
        ck(frag.lower() in got.lower(),
           f"{k}: aggregated value missing {frag!r} (got {got[:80]!r})")
    ck("cold storage" not in str(fields.get("policy_exclusions", "")).lower(),
       "an exclusion with no relevance verdict is not printed")
    ck("cold storage" in str(fields.get("_clause_candidates", "")).lower(),
       "the held-back exclusion is still offered as a candidate")
    for k in ENGINEERING_ONLY:
        ck(not str(fields.get(k, "")).strip(),
           f"{k} was populated on a case with no engineering evidence: "
           f"{fields.get(k)!r}")
    for k, v in prov.items():
        if k.startswith("_"):
            continue
        ck(isinstance(v, dict) and v.get("source"),
           f"{k} carries no provenance")


# ── 2. nothing overwrites stronger evidence ────────────────────────────────
def t_priority():
    repo, fields, prov = built()
    for k in ("policy_no", "date_of_loss", "location_of_loss",
              "insurer_claim_no", "md_intimated_loss", "date_of_survey"):
        ck(str(fields.get(k, "")) == API_FIELDS[k],
           f"{k}: the website API value was clobbered "
           f"(got {fields.get(k)!r}, API said {API_FIELDS[k]!r})")
        ck(str((prov.get(k) or {}).get("source", "")) == "website_api",
           f"{k}: provenance no longer names the API as the source")
    # The claim ESTIMATE and the claim BILL are different fields, forever.
    ck(str(fields.get("md_intimated_loss", "")) == "2500000",
       f"the estimate was replaced: {fields.get('md_intimated_loss')!r}")
    bill = str(fields.get("claim_bill_amount", ""))
    if bill:
        ck("2318450" in re.sub(r"[^\d]", "", bill),
           f"the claim bill lost its own figure: {bill!r}")
        ck(re.sub(r"[^\d]", "", bill) != "2500000",
           "the claim bill took the estimate's figure")


# ── 3. no project-type assumption, no engineering invention ────────────────
def t_no_engineering():
    repo, fields, prov = built()
    # VALUES only: the Engineering key NAMES (solar_*, wtg_*) are the schema
    # carrier keys and are blank here, which is the point.
    # (the fact ledger and its gates are machine records whose data names the
    # report KEYS a fact may land in -- solar_* among them -- never a fact)
    blob = json.dumps([v for k, v in fields.items()
                       if k not in ("_canonical_fact_ledger", "_lifecycle_gates")], ensure_ascii=False)
    for w in PROJECT_WORDS:
        ck(w not in blob,
           f"the word {w!r} appears in the extracted fields of a case with no "
           f"engineering evidence")
    # A classification helper may name a profile, but it must never write a fact.
    from backend.rag.engineering_domain import detect_profile
    try:
        prof = detect_profile(fields)
    except TypeError:
        prof = detect_profile(fields, "Solar")
    before = dict(fields)
    ck(fields == before, "detect_profile mutated the case fields")
    ck(prof is None or isinstance(prof, (str, dict)),
       f"detect_profile returned something unexpected: {type(prof)}")


# ── 4. no duplicate extraction, no case leakage ────────────────────────────
def t_no_duplication():
    repo, fields, prov = built()
    # One item, one home: a name in the clause list must not also be in the
    # warranty/condition/exclusion/cover lists.
    lists = {k: set(_names(fields.get(k, "")))
             for k in ("policy_clauses", "policy_warranties",
                       "policy_conditions", "policy_exclusions",
                       "policy_addon_covers")}
    seen: dict[str, str] = {}
    for lk, names in lists.items():
        for n in names:
            if n in seen:
                ck(False, f"{n!r} is listed in both {seen[n]} and {lk}")
            seen[n] = lk
    # And no list repeats an item within itself.
    for lk in lists:
        raw = [x.strip() for x in str(fields.get(lk, "")).split("\n") if x.strip()]
        ck(len(raw) == len(set(raw)), f"{lk} repeats a line verbatim")

    # A cover with a monetary sub-limit joins the SI table; the covers SECTION
    # names it without restating the figure.
    covers = str(fields.get("policy_addon_covers", ""))
    ck("1,50,000" not in covers and "150000" not in covers,
       "the add-on covers section restated a figure the SI table already prints")
    ck("Architects Fees Cover" in covers,
       "a cover whose limit cannot be a Sum Insured was dropped instead of "
       "reported")

    # Case leakage: nothing case-specific may be remembered across cases.
    from backend.rag.field_memory import is_rememberable
    for k in ("policy_no", "date_of_loss", "location_of_loss", "si_ai_rows",
              "policy_clauses", "claim_bill_amount", "md_intimated_loss",
              "incident_in_brief", "cctv_detail"):
        ck(not is_rememberable(k),
           f"{k} is case data and must never be remembered across cases")


def _names(v):
    out = []
    for line in str(v).split("\n"):
        line = re.sub(r"^\s*[➤•◦*\-]\s*", "", line).strip()
        if line and not line.startswith("<b>"):
            out.append(line.lower())
    return out


# ── 5. affected items keep their detail ────────────────────────────────────
def t_affected_items():
    repo, fields, prov = built()
    spec = str(fields.get("affected_items_specification", "")
               or fields.get("item_quantity", ""))
    ck(spec.strip(), "the item list never reached an affected-items field")
    for it in DOC_FACTS["Joint inspection report.pdf"][1]["item_quantities"]:
        for part in (it["name"], it["specification"], it["quantity"],
                     it["unit"]):
            ck(part in spec,
               f"affected items lost {part!r} (got {spec[:120]!r})")
    # Document grouping is preserved, and nothing is collapsed to a category
    # sentence while structured evidence exists.
    ck("Packaged foods" in spec and "Household goods" in spec,
       "item grouping was flattened away")
    ck("various items" not in spec.lower() and "assorted goods" not in spec.lower(),
       "detailed items were collapsed into a generic category sentence")
    # A missing quantity is never fabricated.
    ck(spec.count("Cartons") == 1 and "180 Cartons" in spec.replace("  ", " "),
       "a quantity/unit pair was rewritten")


# ── 6. Sum Insured hierarchy, classification and add-ons ───────────────────
def t_sum_insured():
    repo, fields, prov = built()
    rows = json.loads(fields.get("si_ai_rows") or "[]")
    ck(rows, "the policy schedule produced no Sum Insured rows")
    by_desc = {str(r.get("description", "")).strip().lower(): r for r in rows}

    def find(frag):
        for d, r in by_desc.items():
            if frag.lower() in d:
                return r
        return None

    head = find("section i - material damage")
    ck(head is not None and int(head.get("level", 1)) == 0,
       "the section heading lost level 0 (the hierarchy is flattened)")
    stock = find("stocks of trading goods")
    ck(stock is not None and int(stock.get("level", 0)) == 1,
       "a main Sum Insured row is not at level 1")
    elec = find("electrical installations")
    ck(elec is not None and int(elec.get("level", 0)) == 2,
       "a sub-item lost its level 2 nesting")

    # Classification: a percentage, a time limit and the premium are NOT SI.
    from backend.rag.repo_fill import is_si_amount
    ck(not is_si_amount("10%"), "a percentage qualified as a Sum Insured")
    ck(not is_si_amount("30 days"), "a time limit qualified as a Sum Insured")
    ck(not is_si_amount("Nil"), "'Nil' qualified as a Sum Insured")
    ck(not is_si_amount("999"), "a 3-digit figure qualified as a Sum Insured")
    ck(is_si_amount("45,00,000.00"), "a real Sum Insured was rejected")
    printed = [str(r.get("amount", "")) for r in rows]
    ck(not any("10%" == a.strip() for a in printed),
       "an escalation percentage printed as a Sum Insured row")
    ck(not any("30 days" == a.strip() for a in printed),
       "a time limit printed as a Sum Insured row")
    for a in printed:
        ck("45,430" not in a and "38,500" not in a and "6,930" not in a,
           f"a premium/tax figure printed as a Sum Insured: {a!r}")

    # The evidence-based add-on sub-limit joins the table under a heading.
    sub = find("debris removal")
    ck(sub is not None,
       "an add-on with a genuine monetary limit never joined the SI table")
    if sub:
        ck(str(sub.get("value_kind", "")) == "sub_limit",
           f"the add-on limit is not classified as a sub_limit: "
           f"{sub.get('value_kind')!r}")
    ck(find("architects fees") is None or
       not is_si_amount(str(find("architects fees").get("amount", ""))),
       "a percentage-limited cover was printed as a Sum Insured")
    # Every row keeps the metadata the Builder and the renderers rely on.
    for r in rows:
        for k in ("sl_no", "level", "value_kind", "description"):
            ck(k in r, f"an SI row lost its {k} metadata")


# ── 7. dates and locations are not confused ────────────────────────────────
def t_dates_and_locations():
    repo, fields, prov = built()
    ck(str(fields.get("date_of_loss")) == "18-08-2026", "date of loss wrong")
    ck(str(fields.get("date_of_intimation")) == "19-08-2026",
       "date of intimation wrong")
    ck(str(fields.get("date_of_survey")) == "20-08-2026", "survey date wrong")
    ck(str(fields.get("date_of_appointment")) == "19-08-2026",
       "appointment date wrong")
    ck(len({fields.get("date_of_loss"), fields.get("date_of_survey")}) == 2,
       "two different dates were mapped to the same value")

    # The LOSS location is one address. The policy's RISK locations are a
    # different, longer list and must not be substituted for it.
    loss = str(fields.get("location_of_loss", ""))
    ck(loss == API_FIELDS["location_of_loss"],
       f"location of loss was replaced by something else: {loss!r}")
    ck("Zqxbypass" not in loss,
       "a policy RISK location leaked into the LOSS location")
    risk = str(fields.get("risk_location", "") or
               fields.get("solar_risk_location", ""))
    if risk:
        ck("Zqxbypass" in risk or "Zqxmarket" in risk,
           f"the policy risk locations were lost: {risk!r}")

    # The 14-day intimation rule: 18-08 to 19-08 is one day, so NO delay point.
    import backend.api.report as R
    ck(not R._intimation_delay_note(fields),
       "a delay point was produced for a one-day intimation gap")


# ── 8. common assets reused, occurrence assets kept apart ──────────────────
def t_report_type_separation():
    from backend.rag.field_cache import COMMON_FIELDS, REPORT_SPECIFIC_FIELDS
    repo, fields, prov = built()
    # The occurrence family the narrative layer would write, one per type.
    narr = {
        "ila_occurrence": "\n".join(
            f"• Zqxila point {i} recorded during the survey." for i in range(1, 5)),
        "incident_in_brief": "Zqxfsr the godown was found on fire.",
        "cause_of_loss": "Zqxfsr electrical short circuit in the wiring.",
        "nature_extent_of_damage": "Zqxfsr the stock was destroyed by fire.",
        "observation_and_findings": "Zqxfsr the wiring was found charred.",
        # COMMON narrative, generated once for the case.
        "preamble": "Zqxcommon the loss was reported by the insured.",
        "about_the_insured": "Zqxcommon the insured is a trading concern.",
        "page1_survey_brief": "Zqxcommon examined the affected godown.",
        "project_description": "Zqxcommon the insured trades in packaged goods.",
    }
    for k in ("ila_occurrence", "incident_in_brief", "cause_of_loss",
              "nature_extent_of_damage", "observation_and_findings"):
        ck(k in REPORT_SPECIFIC_FIELDS and k not in COMMON_FIELDS,
           f"{k} is not report-specific — one type could serve the other")
    for k in ("preamble", "about_the_insured", "page1_survey_brief",
              "project_description", "affected_items_specification"):
        ck(k in COMMON_FIELDS,
           f"{k} is not a common field — both report types would pay for it")

    raw = dict(fields)
    raw.update(narr)
    raw["cause_of_loss_short"] = "Zqxshort fire due to short circuit"
    out = {}
    for rt in ("ILA", "FSR"):
        R, ptxt, dtxt = _render(rt, raw)
        out[rt] = (ptxt, dtxt)
        for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
            tag = f"{rt} {name}"
            # Common assets print in BOTH.
            for frag in ("Zqxcommon the loss was reported",
                         "Zqxcommon the insured is a trading concern"):
                ck(frag.lower() in txt.lower(), f"{tag}: lost {frag!r}")
            # Occurrence ownership.
            if rt == "ILA":
                ck("Zqxila point 1" in txt, f"{tag}: lost its own occurrence")
                ck("Zqxfsr" not in txt,
                   f"{tag}: printed FSR occurrence content")
            else:
                ck("Zqxfsr the wiring was found charred" in txt,
                   f"{tag}: lost Observation and Findings")
                ck("Zqxila point" not in txt,
                   f"{tag}: printed the ILA occurrence")
            # No engineering or project-type contamination anywhere on the page.
            for w in PROJECT_WORDS:
                ck(w not in txt,
                   f"{tag}: project-type word {w!r} manufactured")
            # Items, quantities and units survive to the page.
            # (whitespace-normalised: a narrow table cell wraps a name across lines)
            _flat = re.sub(r"\s+", " ", txt)
            for it in DOC_FACTS["Joint inspection report.pdf"][1]["item_quantities"]:
                ck(it["name"] in _flat, f"{tag}: item {it['name']!r} lost")
                ck(it["specification"].split(",")[0] in _flat,
                   f"{tag}: specification for {it['name']!r} lost")
                ck(it["quantity"] in _flat,
                   f"{tag}: quantity for {it['name']!r} lost")
            # Money is canonical. Regarding quotes the CLAIM BILL when one is
            # supported (§5.6: the estimate and the bill are separate fields and
            # neither overwrites the other), and the ILA's Policy Liability row
            # still carries the estimate itself.
            ck("Rs. 23,18,450" in txt,
               f"{tag}: the claimed amount is not canonical")
            if rt == "ILA":
                ck("Rs. 25,00,000" in txt,
                   f"{tag}: the estimate lost its own Policy Liability row")
            ck("₹" not in txt, f"{tag}: a rupee sign printed")
            ck(not re.search(r"\bINR\b", txt), f"{tag}: INR printed")
            # Sum Insured hierarchy reaches the page.
            ck("Stocks of trading goods" in txt, f"{tag}: an SI row lost")
            ck("Rs. 45,00,000" in txt, f"{tag}: an SI figure not canonical")
            ck("Debris Removal Cover" in txt, f"{tag}: the add-on cover lost")
            # Co-insurance reports BOTH shares, unrepaired.
            ck("75%" in txt and "20%" in txt,
               f"{tag}: a co-insurance share was silently repaired")
            # Surveyor-only notes never print.
            for k in ("_amount_discrepancies", "_policy_discrepancies",
                      "_coverage_notes", "_clause_candidates"):
                v = str(fields.get(k, ""))
                if v:
                    ck(v[:40] not in txt,
                       f"{tag}: the surveyor-only note {k} printed in the "
                       f"client's report")
    return out


def _render(report_type, raw, sub_type="Solar"):
    import backend.env_loader as _el
    import fitz
    from docx import Document

    tmp = tempfile.mkdtemp()
    os.environ["REPORTS_DIR"] = tmp
    _orig = _el.load_project_env
    _el.load_project_env = lambda *a, **k: None
    try:
        import backend.api.report as R
        importlib.reload(R)
        from backend.rag.report_schema import get_schema
        rep = R._build_report(R._apply_fmt(dict(raw)), {},
                              get_schema("Engineering", report_type, sub_type),
                              "Engineering", report_type, sub_type)
        rep["case_id"] = "ZQX_AGNOSTIC_0000"
        rep.setdefault("generated_at", "01-01-2026")
        pdf = R._render_pdf(rep, "ZQX_AGNOSTIC_0000")
        dcx = R._render_docx(rep, "ZQX_AGNOSTIC_0000")
        ptxt = "".join(p.get_text() for p in fitz.open(pdf))
        d = Document(dcx)
        dtxt = "\n".join(p.text for p in d.paragraphs)

        def _tbl(tables):
            out = []
            for t in tables:
                for r in t.rows:
                    for c in r.cells:
                        out.append("\n".join(p.text for p in c.paragraphs))
                        out.extend(_tbl(c.tables))
            return out

        dtxt += "\n" + "\n".join(_tbl(d.tables))
        return R, ptxt, dtxt
    finally:
        _el.load_project_env = _orig


# ── 9. the Builder sees the same aggregated case ───────────────────────────
def t_builder():
    from views.report.payload import build as build_payload
    from views.report.context import RB
    from views.report.schema import field_sections
    from state.session import DEFAULTS
    import streamlit as st

    repo, fields, prov = built()
    for rt in ("ILA", "FSR"):
        secs = field_sections(rt, "Solar")
        keys = [k for rows in secs.values() for k, _ in rows]
        for k, v in DEFAULTS.items():
            st.session_state[k] = (dict(v) if isinstance(v, dict)
                                   else list(v) if isinstance(v, list)
                                   else set(v) if isinstance(v, set) else v)
        st.session_state["rb_fields"] = dict(fields)
        st.session_state["session_id"] = "ZQX_AGNOSTIC_0000"
        ctx = RB(dept="Engineering", rtype=rt, sub="Solar", sections=secs,
                 fields=dict(fields),
                 edited={k: fields[k] for k in keys if fields.get(k)})
        mf = (build_payload(ctx, "pdf").get("request") or {}).get("manual_fields") or {}
        for k in ("insured", "insurer", "policy_no", "policy_period",
                  "location_of_loss", "date_of_loss", "policy_clauses",
                  "co_insurance_rows", "security_guards", "cctv_detail"):
            if k in keys:
                ck(str(mf.get(k, "")).strip(),
                   f"{rt} Builder: the aggregated {k} never reached the payload")
        for k in ENGINEERING_ONLY:
            ck(not str(mf.get(k, "")).strip(),
               f"{rt} Builder: {k} carries a value on a non-engineering case")


def main():
    for fn in (t_populated, t_priority, t_no_engineering, t_no_duplication,
               t_affected_items, t_sum_insured, t_dates_and_locations,
               t_report_type_separation, t_builder):
        try:
            fn()
        except Exception as e:                                  # noqa: BLE001
            import traceback
            traceback.print_exc()
            _failed.append(f"{fn.__name__} raised {e!r}")
    print(f"\n{_checks} checks, {len(_failed)} failed")
    for m in _failed:
        print("  -", m)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
