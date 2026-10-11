"""test_claim_amount_business.py - offline regression suite for the claim-amount
semantics and About-the-Insured evidence corrections (follow-up to item 43).

NO PROVIDER CALL AND NO WEB CALL IS MADE. The web-verification layer is mocked;
the LLM router is never reached; no OCR, embedding or paid API is touched. Every
fixture name and figure below is invented - no value from any real case appears
here or in the production code paths under test.

What it proves:

  1  an INITIAL ESTIMATE and a later CLAIM BILL are different values and
     neither overwrites the other
  2  Regarding quotes the CURRENT claimed amount when one is supported, and
     falls back to the estimate when that is the only figure there is
  3  a later monetary figure that is not identified as claimed changes nothing
  4  a claim bill in a later document is mapped to the claim-bill field
  5  the estimate-specific field still shows the estimate
  6  About the Insured never derives the business from the project type
  7  the web-verification layer is generic, name-driven, and rejects a result
     that is not about this insured
  8  no reference-case value is hardcoded

Run:  venv\\Scripts\\python.exe tools\\test_claim_amount_business.py
"""
from __future__ import annotations

import io
import os
import re
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

PASS = []


def check(name, ok):
    PASS.append((name, bool(ok)))
    print(("  ok   " if ok else "  FAIL ") + name)


import backend.api.report as R                      # noqa: E402
import backend.rag.repo_fill as RF                  # noqa: E402
import backend.rag.repo_narrative as RN             # noqa: E402
import backend.rag.business_lookup as BL            # noqa: E402
import backend.rag.doc_repo as DR                   # noqa: E402

# Invented figures. ESTIMATE < CLAIM BILL on purpose, and a third, unrelated
# amount is larger than both, so a "biggest wins" or "latest wins" rule fails.
EST = "7,50,000"
BILL = "9,86,412.75"
OTHER = "23,40,000"


def _raw(**kw):
    f = {
        "insured": "Northgate Fabrication Works Private Limited",
        "insurer": "Sample General Insurance Co. Ltd.",
        "policy_no": "TEST/0000/0000",
        "type_of_policy": "Standard Fire And Special Perils Policy",
        "date_of_loss": "01-01-2026",
        "affected_item_name": "Storage racking",
        "cause_of_loss_short": "impact damage",
    }
    f.update(kw)
    return f


# 1. Estimate and claim bill are separate values
print("\n1. Claim amount semantics")

_est_only = _raw(md_intimated_loss="MD - INR. %s/-" % EST)
_reg = R._compose_regarding_v2(_est_only, "")
check("estimate only -> Regarding quotes the estimate",
      EST in _reg and BILL not in _reg)

_both = _raw(md_intimated_loss="MD - INR. %s/-" % EST, claim_bill_amount=BILL)
_reg2 = R._compose_regarding_v2(_both, "")
check("estimate + claim bill -> Regarding quotes the claim bill", BILL in _reg2)
check("estimate + claim bill -> Regarding does NOT quote the estimate",
      EST not in _reg2)
check("the estimate field is untouched by the claim bill",
      _both["md_intimated_loss"] == "MD - INR. %s/-" % EST)
check("both values coexist in the same field set",
      _both["claim_bill_amount"] == BILL and EST in _both["md_intimated_loss"])

_other = _raw(md_intimated_loss="MD - INR. %s/-" % EST,
              invoice_amount=OTHER, sum_insured_total=OTHER)
_reg3 = R._compose_regarding_v2(_other, "")
check("an unrelated later amount never becomes the claim amount",
      EST in _reg3 and OTHER not in _reg3)
check("an unrelated later amount never replaces the estimate",
      EST in _other["md_intimated_loss"])

check("the claim-bill key ranks above the estimate for Regarding",
      R._CLAIM_AMOUNT_KEYS.index("claim_bill_amount")
      < R._CLAIM_AMOUNT_KEYS.index("md_intimated_loss"))
check("Regarding no longer reads a key that nothing writes",
      "fsr_claim_amount" not in R._CLAIM_AMOUNT_KEYS)
check("no amount at all -> Regarding carries no figure",
      "valued at" not in R._compose_regarding_v2(_raw(), ""))


# 2. Extraction keeps the two concepts apart
print("\n2. Extraction mapping")

_menu = DR._ALL_FIELDS
check("the extraction menu asks for a claim bill",
      "claim_bill_amount" in _menu)
check("the estimate key is described as an estimate, not a claim",
      "estimat" in _menu["estimated_loss"].lower()
      and "claim bill" in _menu["estimated_loss"].lower())
check("the claim-bill key requires the document to label it as claimed",
      "claim" in _menu["claim_bill_amount"].lower()
      and "null" in _menu["claim_bill_amount"].lower())
check("the claim-bill key forbids inferring from an invoice total",
      "invoice" in _menu["claim_bill_amount"].lower())

_map = {r[0]: r for r in RF._FIELD_MAP}
check("the claim bill has its own report field", "claim_bill_amount" in _map)
check("the claim bill does not write the estimate field",
      _map["initial_estimate"][1] == "estimated_loss"
      and _map["claim_bill_amount"][1] == "claim_bill_amount")

# A repo where the JIR states an estimate and a LATER document states a bill.
_repo = {
    "documents": {"a_survey.pdf": {"doc_type": "JIR"},
                  "b_later_bill.pdf": {"doc_type": "INVOICE"}},
    "doc_types": {"a_survey.pdf": "JIR", "b_later_bill.pdf": "INVOICE"},
    "by_field": {
        "estimated_loss": [{"value": EST, "source": "a_survey.pdf",
                            "doc_type": "JIR"}],
        "claim_bill_amount": [{"value": BILL, "source": "b_later_bill.pdf",
                               "doc_type": "INVOICE"}],
        "invoice_amount": [{"value": OTHER, "source": "b_later_bill.pdf",
                            "doc_type": "INVOICE"}],
    },
}
_f, _p = RF.fill_exact_fields(_repo, {}, {})
_digits = lambda s: re.sub(r"[^\d]", "", str(s or ""))
check("a later claim bill lands in the claim-bill field",
      _digits(BILL) == _digits(_f.get("claim_bill_amount")))
check("the estimate field still holds the estimate after the bill arrives",
      _digits(EST) == _digits(_f.get("initial_estimate")))
check("both fields are populated at once",
      bool(_f.get("claim_bill_amount")) and bool(_f.get("initial_estimate")))
check("Regarding built from the filled fields quotes the claim bill",
      _digits(BILL) == _digits(R._authoritative_claim_amount(dict(_raw(), **_f))))


# 3. About the Insured - business evidence, never the project type
print("\n3. About the Insured")

for _sub in ("Solar", "WTG", "Erection"):
    _prompt = RN._p_about("- Insured: Someone", _sub)
    check("the About prompt never names the %s project type" % _sub,
          _sub.lower() not in _prompt.lower())
check("the About prompt forbids deriving the business from the project type",
      "project type" in RN._p_about("f", "Solar").lower())

# Documented business evidence wins: no lookup is attempted at all.
_calls = []
_orig = BL._web_lookup
os.environ['INSURED_BUSINESS_WEB_LOOKUP'] = 'true'  # explicit opt-in, transport below is fake
BL._web_lookup = lambda n: (_calls.append(n) or "Anything at all.")
BL.lookup_insured_business.cache_clear()
check("documented business evidence -> no external lookup is made",
      RN._insured_business_hint(
          {"insured": "Northgate Fabrication Works Private Limited",
           "solar_insured_business": "Commercial foodservice equipment"}) == ""
      and not _calls)

# No documented evidence -> the insured's OWN NAME drives the lookup.
BL.lookup_insured_business.cache_clear()
_calls[:] = []
BL._web_lookup = lambda n: (
    _calls.append(n) or
    "Northgate Fabrication Works Private Limited manufactures commercial "
    "foodservice refrigeration equipment for hotels and caterers. Visit "
    "www.example.invalid or call +91 22 0000 0000. We are a leading brand.")
_hint = RN._insured_business_hint(
    {"insured": "M/s Northgate Fabrication Works Private Limited",
     "solar_project_capacity": "50 MW"})
check("the lookup is driven by the insured's own name",
      bool(_calls) and "Northgate Fabrication Works" in _calls[0])
check("the M/s prefix is not searched for",
      bool(_calls) and not _calls[0].lower().startswith("m/s"))
check("a mocked official description yields the business",
      "foodservice refrigeration equipment" in _hint)
check("contact details are not carried into the report facts",
      "www." not in _hint and "+91" not in _hint)
check("marketing language is not carried into the report facts",
      "leading brand" not in _hint)
check("the external note is labelled UNCONFIRMED", "UNCONFIRMED" in _hint)
check("the external note is scoped to the line of business only",
      "line of business" in _hint)
check("the business description stays about two lines",
      len(_hint.split("- ")[-1]) <= 340)
# A project type is never business evidence: a Solar case whose insured makes
# something else must describe what the insured actually makes.
check("a Solar case does not turn a foodservice business into power generation",
      "solar" not in _hint.lower() and "generation" not in _hint.lower())

BL.lookup_insured_business.cache_clear()
BL._web_lookup = lambda n: "Northgate United won the 1974 district cup final."
check("an irrelevant search result is not used as business evidence",
      RN._insured_business_hint(
          {"insured": "Northgate Fabrication Works Private Limited"}) == "")

BL.lookup_insured_business.cache_clear()
BL._web_lookup = lambda n: ""
check("no result -> no business is fabricated",
      RN._insured_business_hint({"insured": "Anonymous Trading Co"}) == "")

BL.lookup_insured_business.cache_clear()
os.environ["INSURED_BUSINESS_WEB_LOOKUP"] = "false"
BL._web_lookup = lambda n: "Something plausible about Anonymous Trading Co Ltd."
check("the lookup can be switched off entirely",
      RN._insured_business_hint({"insured": "Anonymous Trading Co Ltd"}) == "")
del os.environ["INSURED_BUSINESS_WEB_LOOKUP"]


def _boom(n):
    raise RuntimeError("provider unavailable")


BL._web_lookup = _boom
BL.lookup_insured_business.cache_clear()
try:
    _safe = RN._insured_business_hint({"insured": "Anonymous Trading Co Ltd"})
except Exception:
    _safe = "RAISED"
check("a failing lookup never breaks narrative generation", _safe == "")
BL._web_lookup = _orig
BL.lookup_insured_business.cache_clear()


# 4. No case-specific hardcoding
print("\n4. Hardcoding scan")

_BANNED = ["03790", "Trufrost", "Butler", "Ekshara", "Warehouse 5",
           "10,00,000", "14,14,343", "1414343"]
_SRC = {}
for _dirpath, _dirs, _files in os.walk(os.path.join(_ROOT, "backend")):
    _dirs[:] = [d for d in _dirs if d != "__pycache__"]
    for _fn in _files:
        if _fn.endswith(".py"):
            _pth = os.path.join(_dirpath, _fn)
            _src = io.open(_pth, encoding="utf-8", errors="ignore").read()
            _SRC[_pth] = _src.split("if __name__")[0]
for _term in _BANNED:
    _pat = re.compile(re.escape(_term), re.I)
    check("no backend module mentions %r" % _term,
          not [p for p, s in _SRC.items() if _pat.search(s)])
_bl_src = io.open(os.path.join(_ROOT, "backend", "rag", "business_lookup.py"),
                  encoding="utf-8").read().split("if __name__")[0]
check("the lookup compares no insured name to a literal",
      not re.search(r"insured[_a-z]*\s*==\s*[\"']", _bl_src, re.I))

bad = [n for n, ok in PASS if not ok]
print("\n%d checks, %d failed" % (len(PASS), len(bad)))
for n in bad:
    print("  FAILED: " + n)
sys.exit(1 if bad else 0)
