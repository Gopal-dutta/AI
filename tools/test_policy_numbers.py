"""P3 — numbers and grounding (backend/policy_engine/numbers.py, grounding.py).

PARSING AND GROUNDING ONLY: these checks prove what is PRINTED and where — never a
sum insured, sublimit, excess, cover, section response or admissibility decision.
Offline: providers poisoned, sockets blocked; real text comes from the stored OCR
cache and from pdfplumber over the local Cases/ PDFs (the pipeline's own reader).

  N  numbers: integers, zero, negatives, Indian / Western grouping, lakh / crore,
     percentages, multipliers, ambiguity kept as candidates
  S  value states (never collapsed)
  K  currency: explicit markers, ambiguous markers, no default
  F  formulas: structure, min / max, whichever, unresolved bases, evaluation gate
  D  dates: formats, precision, day/month ambiguity, context order
  T  periods / temporal expressions
  R  references (never resolved here)
  X  exchange rates, conversion, per-currency totals
  G  grounding: P2 context survives, quote-mode fallback, round trip
  A  adversarial: same-number fixture, multi-currency, hallucinated proposals
  C  real corpus: stored OCR cache + Cases/ policy PDFs (POLICY_LAYOUT_CASES=0 skips D)
  Z  interpretation-free, no case literal, offline

    venv\\Scripts\\python.exe tools\\test_policy_numbers.py
"""
from __future__ import annotations

import glob
import io
import json
import logging
import os
import re
import socket
import sys

sys.stdout.reconfigure(encoding="utf-8")
logging.disable(logging.CRITICAL)


def _boom(*a, **k):
    raise AssertionError("network / provider access attempted — this suite must be offline")


socket.socket.connect = _boom
socket.socket.connect_ex = _boom
socket.create_connection = _boom

_TOOLS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TOOLS)
sys.path.insert(0, _ROOT)

from backend.llm import router as _RT  # noqa: E402
_RT._cloud_complete = _RT._openai_complete = _RT._claude_complete = _boom

from backend.policy_engine import numbers as N  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


def one(text, whole=True):
    ns = N.scan_numbers(text, whole=whole)
    return ns[0] if len(ns) == 1 else None


def num(text, normalized, kind=None, code=None, whole=True):
    n = one(text, whole)
    good = n is not None and n.normalized == normalized and (kind is None or n.kind == kind) \
        and n.currency_code == code and n.raw.strip() == text.strip()
    ok(good, "N  %r -> %s%s%s" % (text, normalized, " " + kind if kind else "", " " + code if code else "")
       + ("" if good else "   got %r" % (n.to_dict() if n else N.scan_numbers(text, whole=whole))))


# ═══ N — numbers ════════════════════════════════════════════════════════════
print("\nN  numbers")
for text, norm, kind, code in [
    ("0", "0", "number", None), ("0.00", "0", "number", None), ("1", "1", "number", None),
    ("-1", "-1", "number", None), ("2.5", "2.5", "number", None), ("3045120000", "3045120000", "number", None),
    ("1000000", "1000000", "number", None),
    ("10,00,00,000", "100000000", "number", None), ("1,25,00,000", "12500000", "number", None),
    ("2,50,000", "250000", "number", None), ("10,000,000", "10000000", "number", None),
    ("1,250,000", "1250000", "number", None), ("1,250,000.50", "1250000.5", "number", None),
    ("-5,000", "-5000", "number", None),
    ("1 lakh", "100000", "amount", None), ("5 lakhs", "500000", "amount", None), ("1 lac", "100000", "amount", None),
    ("5 lacs", "500000", "amount", None), ("50 Lacs", "5000000", "amount", None), ("1 crore", "10000000", "amount", None),
    ("2.5 crore", "25000000", "amount", None), ("10 Cr", "100000000", "amount", None), ("1.5 lakh", "150000", "amount", None),
    ("0.75 Crores", "7500000", "amount", None), ("2.5 million", "2500000", "amount", None),
    ("Rs 0", "0", "amount", "INR"), ("INR 0.00", "0", "amount", "INR"), ("₹3045120000", "3045120000", "amount", "INR"),
    ("Rs. 1,25,00,000", "12500000", "amount", "INR"), ("Rs.5,000/-", "5000", "amount", "INR"),
    ("Rs 5 Cr", "50000000", "amount", "INR"),
    ("0.5%", "0.5", "percentage", None), ("5%", "5", "percentage", None), ("10.00%", "10", "percentage", None),
    ("5 per cent", "5", "percentage", None),
    ("2 times", "2", "multiplier", None), ("5 times", "5", "multiplier", None), ("10x", "10", "multiplier", None),
]:
    num(text, norm, kind, code)
n = one("10,00,00,000")
ok(n.grouping == "indian" and n.digits == "10,00,00,000" and n.value == 1e8, "N  raw numeral kept beside the value; Indian grouping recorded")
ok(one("1,250,000").grouping == "western" and one("25,000").grouping == "indian_or_western",
   "N  Western grouping recorded; 25,000 is valid in both (same value)")
n = one("10 Cr")
ok(n.scale_word == "Cr" and n.scale == 10 ** 7, "N  scale word kept as printed with its factor")
n = one("1.250")
ok(n.normalized is None and n.value is None and n.candidates == ["1.25", "1250"] and n.ambiguities == ["decimal_separator"]
   and n.confidence == "low", "N  1.250 is ambiguous (decimal or thousands): candidates kept, NO value")
n = one("12,50")
ok(n.value is None and "decimal_separator" in n.ambiguities, "N  12,50 (decimal comma or typo) is ambiguous, no value")
ok(one("1.250 lakh").normalized == "125000", "N  a following scale word proves the decimal point")
ok(one("7500,000,000").normalized == "7500000000" and one("7500,000,000").grouping == "irregular",
   "N  irregular grouping with a 3-digit tail: value is the digits, grouping flagged 'irregular'")
ok(one("1.250.000,50").grouping == "european" and one("1.250.000,50").normalized == "1250000.5", "N  European grouping")
ok(N.scan_numbers("Section 2.4.2 applies") == [], "N  a section number (2.4.2) is not a number")
ok(N.scan_numbers("Policy ABC0001-01, unit SU-20, tel 0123-456789") == [], "N  numerals inside identifiers are not numbers")
ok(N.scan_numbers("Policy No. : 12100044250800000049") == [], "N  a long unmarked digit run in prose is an identifier")
ok(N.scan_numbers("as per the Act, 1923") == [], "N  a bare year in prose is not an amount")
ok(N.scan_numbers("Excess :- 0.5% of consignment")[0].negative is False, "N  ':-' is a separator, not a minus sign")
ok([x.kind for x in N.scan_numbers("EXCESS-5% OF CLAIM")] == ["percentage"], "N  'EXCESS-5%' is a percentage, not an identifier")
ok(N.scan_numbers("the 1st day") == [], "N  ordinals are not numbers")
ok(one("5 months").unit == "months" and one("5 months").kind == "number", "N  a unit is kept and is never money")
ok(N.value_state("2026") == "figure", "N  a whole-cell bare year is still what the cell prints (a figure)")
ok(N.value_state("0107074") == "wording", "N  a leading-zero code is not a figure")
rt = N.ParsedNumber.from_dict(one("Rs. 1,25,00,000").to_dict())
ok(rt.to_dict() == one("Rs. 1,25,00,000").to_dict(), "N  ParsedNumber round-trips through JSON")

# ═══ S — value states ═══════════════════════════════════════════════════════
print("\nS  value states")
STATES = {"0": "declared_zero", "0.00": "declared_zero", "Rs 0": "declared_zero", "INR 0.00": "declared_zero",
          "₹ 0.00": "declared_zero", "1": "figure", "3045120000": "figure", "Rs. 10,00,000": "figure",
          "NIL": "nil", "Nil": "nil", "N.A.": "na", "N/A": "na", "NA": "na", "Not Applicable": "na", "": "blank",
          "   ": "blank", "-": "dash", "—": "dash", "--": "dash", "NOT COVERED": "not_covered", "Excluded": "not_covered",
          "NOT SELECTED": "not_selected", "NOT OPTED": "not_selected", "INCLUDED": "included", "In-Built": "included",
          "Covered": "covered", "YES": "yes", "NO": "no", "As per Annexure": "as_per_annexure",
          "As per Annexure II": "as_per_annexure", "As per Schedule": "as_per_reference",
          "As per wording": "as_per_reference", "As per policy wording": "as_per_reference",
          "Market Value": "wording", "***": "unknown", "?": "unknown", "5%": "figure"}
bad = {k: (N.value_state(k), v) for k, v in STATES.items() if N.value_state(k) != v}
ok(not bad, "S  %d printed values -> their own distinct state %s" % (len(STATES), bad or ""))
distinct = ["declared_zero", "nil", "blank", "dash", "na", "not_covered", "not_selected", "included", "yes", "no"]
ok(len({N.value_state(x) for x in ("0", "NIL", "", "-", "N/A", "NOT COVERED", "NOT SELECTED", "INCLUDED", "YES", "NO")})
   == len(distinct), "S  zero / NIL / blank / dash / N/A / NOT COVERED / NOT SELECTED / INCLUDED / YES / NO never collapse")
st, ns, _ = N.parse_value("YES")
ok(st == "yes" and ns == [], "S  YES / NO are cover indicators, never monetary amounts")
st, ns, ref = N.parse_value("As per Annexure II")
ok(ref is not None and ref.resolution_status == "unresolved" and ref.target_id is None,
   "S  'As per Annexure II' keeps its reference, unresolved, no content filled in")

# ═══ K — currency ═══════════════════════════════════════════════════════════
print("\nK  currency")
for text, code in [("₹ 500", "INR"), ("Rs 500", "INR"), ("Rs. 500", "INR"), ("INR 500", "INR"), ("500 INR", "INR"),
                   ("£ 500", "GBP"), ("GBP 500", "GBP"), ("USD 500", "USD"), ("US$ 500", "USD"), ("EUR 500", "EUR"),
                   ("€ 500", "EUR"), ("JPY 500", "JPY"), ("SGD 500", "SGD"), ("500 Rupees", "INR")]:
    n = one(text)
    ok(n is not None and n.currency_code == code and n.currency_marker and n.kind == "amount",
       "K  %r -> %s (marker kept: %r)" % (text, code, n.currency_marker if n else None))
for text in ("$ 500", "¥ 500", "500 dollars", "500 dollar"):
    n = one(text)
    ok(n is not None and n.currency_code is None and n.currency_candidates and "currency_marker" in n.ambiguities,
       "K  %r -> currency UNKNOWN, candidates %s" % (text, n.currency_candidates if n else None))
ok(one("500").currency_code is None and one("10,00,00,000").currency_code is None,
   "K  an unmarked figure has NO currency (never defaulted)")
ok(N.scan_numbers("ABC 500") == [] or one("ABC 500", whole=False) is None or one("ABC 500").currency_code is None,
   "K  a capital word that is not an ISO code is not a currency")
ok([m[1] for m in N.currency_markers("Sum Insured (In ₹) | Amount (Rs.) | Value (USD) | Cost ($)")]
   == ["INR", "INR", "USD", None], "K  header markers: ₹ / Rs. / USD explicit, $ unresolved")
ok(N.currency_markers("Hours worked, Rsvp, CARS") == [], "K  'Rs' inside a word is never a marker")

# ═══ F — formulas ═══════════════════════════════════════════════════════════
print("\nF  formulas")


def F1(text):
    fs = N.scan_formulas(text)
    return fs[0] if len(fs) == 1 else None


def amt(n):
    return (n.normalized, n.currency_code) if n else None


f = F1("5% of claim amount subject to minimum Rs 75,000")
ok(f and f.operator == "percentage_of" and f.percentage == 5 and f.base_ref == "claim amount"
   and amt(f.minimum_amount) == ("75000", "INR") and f.resolution_status == "unresolved"
   and f.reason_code == "FORMULA_BASE_UNRESOLVED" and f.result is None,
   "F  '5%% of claim amount subject to minimum Rs 75,000' -> structure; base unresolved; NOT computed")
f = F1("10% of claim amount subject to minimum Testing Period Excess")
ok(f and f.minimum_ref == "Testing Period Excess" and f.minimum_amount is None
   and f.references == ["claim amount", "Testing Period Excess"], "F  a minimum that is a REFERENCE stays text, unresolved")
f = F1("10% subject to minimum Rs 1,00,000 and maximum Rs 5 Cr")
ok(f and f.operator == "percentage_of" and not f.base_stated and f.base_ref is None
   and amt(f.minimum_amount) == ("100000", "INR") and amt(f.maximum_amount) == ("50000000", "INR")
   and f.resolution_status == "unresolved", "F  percentage with no printed base: min + max kept, base_stated false, unresolved")
f = F1("10 % of the claim amount subject to a minimum of testing period excess & a maximum of Rs 5 Crores")
ok(f and f.minimum_ref == "testing period excess" and amt(f.maximum_amount) == ("50000000", "INR")
   and f.references == ["claim amount", "testing period excess"],
   "F  '&' ends a minimum operand: the reference is 'testing period excess', the maximum is read (P4 closure)")
f = F1("0.5% of Total Sum Insured")
ok(f and f.percentage == 0.5 and f.base_ref == "Total Sum Insured", "F  '0.5%% of Total Sum Insured'")
f = F1("5 times AOG excess")
ok(f and f.operator == "multiple_of" and f.multiplier == 5 and f.base_ref == "AOG excess", "F  '5 times AOG excess' -> multiple_of")
f = F1("2 times of the deductible")
ok(f and f.operator == "multiple_of" and f.base_ref == "deductible", "F  'multiple of' with 'of'")
f = F1("2% of machinery value subject to minimum of Rs. 25,000")
ok(f and f.base_ref == "machinery value" and amt(f.minimum_amount) == ("25000", "INR"), "F  '2%% of machinery value ... minimum of Rs. 25,000'")
f = F1("minimum of Rs 10,000 and 5% of the claim amount")
ok(f and f.operator == "min_of" and f.operands == ["Rs 10,000", "5% of the claim amount"], "F  'minimum of X and Y' -> min_of operands")
f = F1("maximum of Rs 50 lakhs and 10% of the Sum Insured")
ok(f and f.operator == "max_of" and len(f.operands) == 2, "F  'maximum of X and Y' -> max_of")
f = F1("25% of the Sum Insured or Rs. 1 Cr, whichever is lower")
ok(f and f.operator == "min_of" and f.comparison_rule == "lower" and f.operands == ["25% of the Sum Insured", "Rs. 1 Cr"],
   "F  'whichever is lower' -> min_of, comparison_rule lower")
f = F1("5% of the claim amount or Rs 50,000 whichever is higher")
ok(f and f.operator == "max_of" and f.comparison_rule == "higher", "F  'whichever is higher' -> max_of")
f = F1("EXCESS-5% OF CLAIM AMOUNT SUB. TO MIN. OF RS 10000/-")
ok(f and f.base_ref == "CLAIM AMOUNT" and amt(f.minimum_amount) == ("10000", "INR"), "F  abbreviations (SUB. TO MIN. OF RS) do not split the clause")
f = F1("claim subject to Minimum of INR 25,000 and Maximum of INR 1,000,000")
ok(f and amt(f.minimum_amount) == ("25000", "INR") and amt(f.maximum_amount) == ("1000000", "INR"), "F  minimum and maximum amounts")
f = F1("Upto Rs.15,000 per person for a maximum of 20 persons.")
ok(f and f.maximum_amount.unit == "persons" and f.maximum_amount.currency_code is None,
   "F  'maximum of 20 persons' keeps its unit — a count, never money")
ok(N.scan_formulas("Excess of ₹ 5,000 for each claim") == [], "F  a plain amount is not a formula")
ok(N.Formula.from_dict(F1("5% of claim amount subject to minimum Rs 75,000").to_dict()).to_dict()
   == F1("5% of claim amount subject to minimum Rs 75,000").to_dict(), "F  Formula round-trips through JSON")
# evaluation gate
B = N.Binding
f = F1("0.5% of Total Sum Insured")
ok(N.evaluate_formula(f, {}).result is None and N.evaluate_formula(f, {}).reason_code == "FORMULA_BASE_UNRESOLVED",
   "F  no binding -> not computed, FORMULA_BASE_UNRESOLVED")
g = N.evaluate_formula(f, {"total sum insured": B("100000000", "INR", "verified")})
ok(g.result == "500000" and g.result_currency == "INR" and g.resolution_status == "resolved" and f.result is None,
   "F  bound to ONE grounded INR amount -> 500000 INR (original formula untouched)")
ok(N.evaluate_formula(f, {"Total Sum Insured": B("100000000", "INR", "ungrounded")}).result is None,
   "F  an UNGROUNDED base is never used")
ok(N.evaluate_formula(f, {"Total Sum Insured": B("100000000", None, "verified")}).result is None,
   "F  a base with no stated currency is never used")
g = N.evaluate_formula(f, {"Total Sum Insured": [B("100000000", "INR", "verified"), B("200000000", "INR", "verified")]})
ok(g.result is None and g.resolution_status == "ambiguous", "F  two different candidate bases -> ambiguous, not computed")
f = F1("5% of claim amount subject to minimum Rs 75,000")
ok(N.evaluate_formula(f, {"claim amount": B("100000", "INR", "verified")}).result == "75000",
   "F  minimum applied as a floor only when everything is bound (5000 -> 75000)")
g = N.evaluate_formula(f, {"claim amount": B("100000", "USD", "verified")})
ok(g.result is None and g.reason_code == "CURRENCY_NOT_CONVERTED", "F  base in USD, minimum in INR -> CURRENCY_NOT_CONVERTED, no arithmetic")
f = F1("10% of claim amount subject to minimum Testing Period Excess")
ok(N.evaluate_formula(f, {"claim amount": B("100000", "INR", "verified")}).result is None,
   "F  an unbound minimum reference blocks the computation")
f = F1("25% of the Sum Insured or Rs. 1 Cr, whichever is lower")
ok(N.evaluate_formula(f, {"Sum Insured": B("100000000", "INR", "verified")}).result == "10000000", "F  whichever is lower (2.5 Cr vs 1 Cr)")
f = F1("10% subject to minimum Rs 1,00,000 and maximum Rs 5 Cr")
ok(N.evaluate_formula(f, {"claim amount": B("100000", "INR", "verified")}).result is None, "F  unstated base: never computed")

# ═══ D — dates ══════════════════════════════════════════════════════════════
print("\nD  dates")


def D1(text, order=None):
    ds = N.scan_dates(text, order)
    return ds[0] if len(ds) == 1 else None


for text, iso, fmt in [("13/02/2026", "2026-02-13", "dmy"), ("13-02-2026", "2026-02-13", "dmy"),
                       ("13.02.2026", "2026-02-13", "dmy"), ("2026-02-13", "2026-02-13", "ymd"),
                       ("02/13/2026", "2026-02-13", "mdy"), ("1 February 2026", "2026-02-01", "d_month_y"),
                       ("1st February 2026", "2026-02-01", "d_month_y"),
                       ("18th of August 2026", "2026-08-18", "d_month_y"), ("19-Feb-2026", "2026-02-19", "d_month_y"),
                       ("Feb 1, 2026", "2026-02-01", "month_d_y"), ("05/05/2026", "2026-05-05", "dmy")]:
    d = D1(text)
    ok(d and d.normalized == iso and d.fmt == fmt and d.precision == "day" and d.raw == text and not d.ambiguities,
       "D  %r -> %s (%s)" % (text, iso, fmt))
d = D1("01/02/2026")
ok(d and d.normalized is None and d.ambiguities == ["day_month_order"] and d.candidates == ["2026-01-02", "2026-02-01"],
   "D  01/02/2026 stays AMBIGUOUS: both readings kept, no value (never DD/MM by assumption)")
d = D1("01/02/2026", order=N.date_order_hint("Date of loss (DD/MM/YYYY)"))
ok(d and d.normalized == "2026-02-01" and d.order_source == "context", "D  a printed DD/MM/YYYY format establishes the order")
ok(N.date_order_hint("DD/MM/YYYY or MM/DD/YYYY") is None, "D  two conflicting format hints establish nothing")
d = D1("February 2026")
ok(d and d.normalized == "2026-02" and d.precision == "month", "D  month / year keeps MONTH precision (never padded to a day)")
d = N.parse_date("2026")
ok(d and d.normalized == "2026" and d.precision == "year", "D  a year printed alone in a date slot -> year precision")
ok(N.scan_dates("as per the Act, 1923") == [], "D  a bare year in prose is not a date")
d = D1("28-OCT-88")
ok(d and d.normalized is None and "two_digit_year" in d.ambiguities, "D  two-digit year is ambiguous (century not assumed)")
ok(N.scan_dates("31/02/2026") == [] and N.scan_dates("clause 2.4.2") == [] and N.scan_dates("1.1.26") == [],
   "D  invalid dates and section numbers are not dates")
ok(N.DateParse.from_dict(D1("01/02/2026").to_dict()).to_dict() == D1("01/02/2026").to_dict(), "D  DateParse round-trips")
ok(all(x.kind != "number" or x.normalized not in ("13", "2", "2026") for x in
       N.scan_numbers("13/02/2026", exclude=[(d.start, d.end) for d in N.scan_dates("13/02/2026")])),
   "D  a date's digits are not also read as numbers")

# ═══ T — periods ════════════════════════════════════════════════════════════
print("\nT  periods")


def T1(text, kind):
    ps = [p for p in N.scan_periods(text) if p.kind == kind]
    return ps[0] if len(ps) == 1 else None


p = T1("Period of Insurance: 16/06/2026 (00:00 hrs) to 16/06/2027 Midnight", "range")
ok(p and p.start_date.normalized == "2026-06-16" and p.end_date.normalized == "2027-06-16" and p.trigger == "policy_period",
   "T  policy period range (inception / expiry) with its label")
ok(all(q.kind != "duration" for q in N.scan_periods("16/06/2026 (00:00 hrs) to 16/06/2027")), "T  '00:00 hrs' is a time, not a duration")
p = T1("Period of Insurance : 19/02/2026 12:00:01 AM to 31/01/2027 11:59:59 PM", "range")
ok(p and p.start_date.normalized == "2026-02-19" and p.end_date.normalized == "2027-01-31" and p.trigger == "policy_period",
   "T  a range whose inception carries a time with SECONDS ('12:00:01 AM to') is still one range (P4 closure)")
p = T1("Extension period from 13/02/2026 to 30/04/2026", "range")
ok(p and p.trigger == "extension_period", "T  extension period range")
p = T1("Break period from 14/05/2026 to 20/05/2026", "range")
ok(p and p.trigger == "break_period", "T  break period range")
p = T1("Testing period: 4 weeks", "duration")
ok(p and p.duration_value == 4 and p.duration_unit == "weeks" and p.trigger.value == "Testing period"
   and p.trigger.recognition == "unknown", "T  testing period: duration, label kept VERBATIM as an unknown domain term")
p = T1("including 30 days testing", "duration")
ok(p and p.duration_value == 30 and p.label_raw == "testing", "T  'including 30 days testing' (label after the duration)")
p = T1("Maintenance period of 12 months from the date of commissioning", "duration")
ok(p and p.trigger == "maintenance_period" and p.anchor_text == "date of commissioning",
   "T  '12 months from the date of commissioning': anchor kept as text, not resolved to a date")
p = T1("for 12 months from the date of dispatch", "duration")
ok(p and p.anchor_text == "date of dispatch" and p.start_date is None, "T  an anchored duration never invents its start date")
for text, kind in (("with effect from 13/02/2026", "start"), ("w.e.f. 13/02/2026", "start"), ("valid until 30/04/2027", "end"),
                   ("up to 31/03/2027", "end"), ("Effective date: 13/02/2026", "start")):
    ok(T1(text, kind) is not None, "T  %r -> %s" % (text, kind))
p = T1("Retroactive Date: 13/04/2020", "point")
ok(p and p.trigger == "retroactive_date" and p.start_date.normalized == "2020-04-13", "T  retroactive date (a labelled point)")
for text, trig in (("Discovery period 90 days", "discovery_period"), ("reporting period of 30 days after expiry", "reporting_period")):
    ok(T1(text, "duration") and T1(text, "duration").trigger == trig, "T  %r -> %s" % (text, trig))
for text in ("storage period not exceeding 3 months", "transit period of 60 days", "commissioning period of 6 weeks"):
    p = T1(text, "duration")
    ok(p and p.trigger.recognition == "unknown" and p.trigger.value.lower() in text.lower(),
       "T  %r: label kept verbatim (open domain), never coerced" % text)
p = T1("From 01/04/2026 to 31/03/2027", "range")
ok(p and p.start_date.normalized is None and p.start_date.candidates, "T  a range does not resolve an ambiguous date inside it")
ok(N.TemporalExpr.from_dict(T1("Testing period: 4 weeks", "duration").to_dict()).to_dict()
   == T1("Testing period: 4 weeks", "duration").to_dict(), "T  TemporalExpr round-trips (unknown term preserved)")

# ═══ R — references ═════════════════════════════════════════════════════════
print("\nR  references")
for text, ttype, target in (("As per Annexure", "document", "Annexure"), ("As per Schedule", "document", "Schedule"),
                            ("as per policy wording", "document", "policy wording"), ("Refer Memo 6", "memo", "Memo 6"),
                            ("See Annexure II", "document", "Annexure II"), ("as per Clause 12", "clause", "Clause 12"),
                            ("As attached", "document", "As attached")):
    rs = N.scan_references(text)
    ok(len(rs) == 1 and rs[0].target_type == ttype and rs[0].target_text == target and rs[0].resolution_status == "unresolved"
       and rs[0].target_id is None, "R  %r -> %s %r, unresolved" % (text, ttype, target))
f = F1("10% of claim amount subject to minimum Testing Period Excess")
ok("Testing Period Excess" in f.references and f.resolution_status == "unresolved",
   "R  'Testing Period Excess' is a VALUE reference inside the formula, unresolved, never filled in")

# ═══ G — grounding of the document's own facts ══════════════════════════════
print("\nG  grounding")
from backend.policy_engine import grounding as G  # noqa: E402
from backend.policy_engine import layout as LY  # noqa: E402
from backend.policy_engine import model as M  # noqa: E402


def src(name):
    s = json.load(io.open(os.path.join(_TOOLS, "golden", "policy", "sources", name + ".json"), encoding="utf-8"))
    return LY.parse_document(s["doc_id"], s["pages"])


SN, CS, MC = src("src_p3_same_number"), src("src_p3_claim_side"), src("src_p3_multi_currency")
FSN, FCS, FMC = G.extract_facts(SN), G.extract_facts(CS), G.extract_facts(MC)
DOCS = [SN, CS, MC]
ok(SN.role.role == "schedule" and MC.role.role == "schedule" and CS.role.role == "not_policy",
   "G  fixtures: two schedules and a surveyor's report (P2 roles)")
ok(FSN.source_type == "policy_document" and FCS.source_type == "claim_document",
   "G  provenance from the document role: schedule -> policy_document, survey report -> claim_document")


def src_raw(doc, g):
    if g.cell_id:
        return doc.cell(g.cell_id).raw
    return doc.block(g.block_id).raw


allf = [(SN, f) for f in FSN.facts] + [(CS, f) for f in FCS.facts] + [(MC, f) for f in FMC.facts]
ok(all(f.grounding.status in ("verified", "fuzzy") for _, f in allf), "G  every fact is found in the source it was read from")
ok(all(src_raw(d, f.grounding)[f.grounding.raw_start:f.grounding.raw_end] == f.grounding.raw_quote for d, f in allf),
   "G  raw_quote is ALWAYS the verbatim slice source_raw[raw_start:raw_end]")
tsi = next(f for f in FSN.facts if f.grounding.row_label == "Total Sum Insured")
g = tsi.grounding
ok(g.document_id == "src_p3_same_number" and g.page == 2 and g.pdf_page == 2 and g.printed_page == 1
   and g.table_id == "p2.t1" and g.cell_id == "p2.t1.r3.c1" and g.headers == ["Sum Insured (₹)"]
   and g.heading_path and "SECTION I - MATERIAL DAMAGE" in g.heading_path[-1] and g.block_id and g.document_role == "schedule"
   and g.mode == "cell" and g.raw_quote == "10,00,00,000" and g.norm_quote == "10,00,00,000",
   "G  a cell figure keeps document / page / printed page / table / cell / header / row label / heading path / quotes")
ok(tsi.currency.status == "explicit" and tsi.currency.code == "INR" and tsi.currency.evidence.quote == "Sum Insured (₹)",
   "G  currency from the column header, WITH the header as evidence")
ok(tsi.value_state == "figure" and tsi.kind == "amount" and tsi.number.normalized == "100000000", "G  figure state + value")
blank = next(f for f in FSN.facts if f.grounding.row_label == "Floater")
ok(blank.kind == "state" and blank.value_state == "blank" and blank.number is None, "G  a blank value slot is a BLANK fact, not zero")
states = {f.grounding.row_label: f.value_state for f in FSN.facts if f.kind == "state"}
ok(states == {"Terrorism cover": "not_selected", "Earthquake cover": "nil", "Money": "not_covered", "Floater": "blank"},
   "G  NOT SELECTED / NIL / NOT COVERED / blank cells stay four different states %s" % states)
fb = [f for f in FMC.facts if f.grounding.mode == "raw_fallback_quote"]
ok(fb and all(f.grounding.cell_id is None and f.grounding.table_id is None and not f.grounding.headers
              and f.grounding.row_label is None and f.confidence == "low" for f in fb)
   and any(f.number and f.number.normalized == "750000" for f in fb),
   "G  STRUCTURE_LOSS block: figures read in QUOTE mode, no fabricated table / cell / header / row, low confidence")
ok(all(f.currency is None or f.currency.status == "unknown" or f.currency.evidence is not None for _, f in allf),
   "G  no explicit currency without evidence (never a default)")
ok(all((f.reason_codes != []) == f.quarantined for _, f in allf)
   and sum(f.quarantined for _, f in allf) == len(FSN.quarantine) + len(FCS.quarantine) + len(FMC.quarantine),
   "G  every flagged fact is in the quarantine list and vice versa (nothing silently dropped)")
ok(all(q.reason_code and q.why and q.evidence is not None and q.proposed for q in FSN.quarantine + FCS.quarantine + FMC.quarantine),
   "G  every quarantine entry keeps reason_code, explanation, proposed value and evidence")
amb = next(f for f in FCS.facts if f.date and f.date.raw == "01/02/2026")
ok(amb.quarantined and "DATE_PARSE_AMBIGUOUS" in amb.reason_codes and amb not in FCS.selectable(),
   "G  an ambiguous date is quarantined (DATE_PARSE_AMBIGUOUS) and never selectable")
back = G.FactSet.from_dict(json.loads(json.dumps(FMC.to_dict(), ensure_ascii=False)))
ok(back.to_dict() == FMC.to_dict() and G.FactSet.from_dict(FSN.to_dict()).to_dict() == FSN.to_dict(),
   "G  FactSet (facts, grounding, currency, quarantine) round-trips through JSON")
ok(not hasattr(G.NumericFact, "value_concept") and "value_concept" not in {f.name for f in G.NumericFact.__dataclass_fields__.values()},
   "G  a fact carries NO value_concept: P3 does not say what a figure is for")
nb = G.extract_facts(SN, source_type="website_api")
ok(nb.source_type == "website_api" and all(f.grounding.source_type == "website_api" for f in nb.facts),
   "G  a caller-known source (API / manual / survey) is kept on every fact")

# ═══ A — adversarial: same number, hallucinated / mis-cited proposals ════════
print("\nA  adversarial")
TEN = "10,00,00,000"
same = [f for d, f in allf if f.number and f.number.normalized == "100000000" and d is not MC]
ok(len(same) == 11 and len({(f.grounding.document_id, f.grounding.cell_id) for f in same}) == 11,
   "A  the identical figure is parsed 11 times (8 policy, 3 survey report), each at its own cell")
labels = {f.grounding.row_label for f in same}
ok(labels == {"Plant & Machinery", "Building", "Total Sum Insured", "Limit any one location",
              "Third party liability any one accident", "Removal of debris", "Excess", "Premium",
              "Claim estimate", "Invoice value", "Sum insured as per policy"},
   "A  each occurrence keeps its own row label (SI / component / location / TPL / debris / excess minimum / premium / estimate / invoice / quoted SI) %s" % sorted(labels))
ok({f.grounding.source_type for f in same if f.grounding.document_id == "src_p3_claim_side"} == {"claim_document"},
   "A  the survey report's identical figures stay claim-side, whatever they equal")


def GP(**p):
    return G.ground_proposal(p, DOCS)


def good(name, **p):
    r = GP(**p)
    ok(r.selectable and r.status in ("verified", "fuzzy") and not r.reason_codes, "A  valid: %s -> %s" % (name, r.status)
       + ("" if r.selectable else "  %s %s" % (r.reason_codes, r.quarantine.why if r.quarantine else "")))
    return r


def bad(name, code, **p):
    r = GP(**p)
    ok(not r.selectable and code in r.reason_codes and r.quarantine is not None and r.quarantine.reason_code
       and r.quarantine.record == p, "A  %s -> %s%s" % (name, code, "" if code in r.reason_codes else "   got %s" % r.reason_codes))
    return r


S = "src_p3_same_number"
r = good("Total Sum Insured as policy_si", document_id=S, page=2, cell_id="p2.t1.r3.c1", amount=TEN, currency="INR",
         label="Total Sum Insured", heading="Section I Material Damage", value_concept="policy_si")
ok(r.currency.code == "INR" and r.matched.normalized == "100000000" and r.grounding.cell_id == "p2.t1.r3.c1",
   "A  a verified result carries the EVIDENCE's number and currency")
good("Building as si_component", document_id=S, page=2, cell_id="p2.t1.r2.c1", amount=TEN, label="Building", value_concept="si_component")
good("location limit as sublimit", document_id=S, page=2, cell_id="p2.t2.r1.c1", amount=TEN, label="Limit any one location", value_concept="sublimit")
good("TPL as liability_limit", document_id=S, page=2, cell_id="p2.t2.r2.c1", amount=TEN, label="Third party liability", value_concept="liability_limit")
good("debris as addon_limit", document_id=S, page=2, cell_id="p2.t2.r3.c1", amount=TEN, label="Removal of debris", value_concept="addon_limit")
good("excess minimum as deductible", document_id=S, page=3, cell_id="p3.t1.r1.c1", amount=TEN, label="Excess", value_concept="deductible")
good("premium as premium_tax", document_id=S, page=3, cell_id="p3.t1.r2.c1", amount=TEN, label="Premium", value_concept="premium_tax")
good("claim estimate as claim_value", document_id="src_p3_claim_side", page=1, cell_id="p1.t1.r1.c1", amount=TEN,
     label="Claim estimate", value_concept="claim_value")
good("invoice as invoice_value", document_id="src_p3_claim_side", page=1, cell_id="p1.t1.r2.c1", amount=TEN,
     label="Invoice value", value_concept="invoice_value")
good("quote, exact", document_id=S, page=2, quote="| Total Sum Insured | 10,00,00,000 |", amount=TEN, label="Total Sum Insured")
r = good("quote, fuzzy (` rupee glyph, spacing)", document_id=S, page=3, quote="Premium |  ` 10,00,00,000", amount=TEN, label="Premium")
ok(r.status == "fuzzy", "A  a representation-only difference is FUZZY, not verified")
r = good("quote, OCR confusable 1O,00,00,000", document_id=S, page=2, quote="Total Sum Insured | 1O,00,00,000", amount=TEN)
r = good("printed page 1 cited for the evidence on structural page 2", document_id=S, page=1,
         quote="| Total Sum Insured | 10,00,00,000 |", amount=TEN)
ok(r.status == "verified" and r.grounding.page_reconciled and r.grounding.source_page == 1 and r.grounding.page == 2
   and r.grounding.printed_page == 1, "A  page reconciliation is METADATA: status verified + page_reconciled, source_page 1, pdf page 2")
# hallucinations / mis-citations — every one quarantined, none selectable
bad("nonexistent number in the cited cell", "NUMERIC_CONFLICT", document_id=S, page=2, cell_id="p2.t1.r3.c1", amount="12,34,56,789")
bad("nonexistent number by quote", "UNGROUNDED_VALUE", document_id=S, page=2, quote="Total Sum Insured | 12,34,56,789", amount="12,34,56,789")
bad("one digit changed (cell)", "NUMERIC_CONFLICT", document_id=S, page=2, cell_id="p2.t1.r3.c1", amount="10,00,00,001")
bad("one digit changed (quote)", "UNGROUNDED_VALUE", document_id=S, page=2, quote="Total Sum Insured | 10,00,00,001", amount="10,00,00,001")
bad("correct number, wrong page (cell)", "GROUNDING_PAGE_MISMATCH", document_id=S, page=3, cell_id="p2.t1.r3.c1", amount=TEN)
bad("correct number, wrong page (quote)", "GROUNDING_PAGE_MISMATCH", document_id=S, page=3, quote="| Total Sum Insured | 10,00,00,000 |", amount=TEN)
bad("correct number, wrong table", "GROUNDING_CELL_MISMATCH", document_id=S, page=2, table_id="p2.t2", cell_id="p2.t1.r3.c1", amount=TEN)
r = bad("neighbouring table's amount (7,50,00,000 cited in table 1)", "GROUNDING_CELL_MISMATCH", document_id=S, page=2,
        cell_id="p2.t1.r1.c1", amount="7,50,00,000")
ok(r.found_at == ["p2.t2.r4.c1"], "A  ... and the result says where that figure really is (%s)" % r.found_at)
bad("correct number, wrong cell (nonexistent cell id)", "GROUNDING_CELL_MISMATCH", document_id=S, page=2, cell_id="p2.t1.r9.c1", amount=TEN)
bad("correct number, wrong row label (same figure!)", "GROUNDING_LABEL_MISMATCH", document_id=S, page=2, cell_id="p2.t1.r1.c1",
    amount=TEN, label="Building")
bad("correct number, wrong heading", "GROUNDING_LABEL_MISMATCH", document_id=S, page=2, cell_id="p2.t2.r1.c1",
    amount=TEN, heading="Section I Material Damage")
bad("invented currency (USD for a ₹ column)", "CURRENCY_UNGROUNDED", document_id=S, page=2, cell_id="p2.t1.r3.c1", amount=TEN, currency="USD")
bad("currency where the evidence states none ('$ 500' -> USD)", "CURRENCY_UNGROUNDED", document_id="src_p3_multi_currency",
    page=1, cell_id="p1.t2.r1.c1", amount="500", currency="USD")
bad("premium presented as policy SI", "VALUE_CONCEPT_DISAGREEMENT", document_id=S, page=3, cell_id="p3.t1.r2.c1", amount=TEN,
    label="Premium", value_concept="policy_si")
bad("deductible presented as SI", "VALUE_CONCEPT_DISAGREEMENT", document_id=S, page=3, cell_id="p3.t1.r1.c1", amount=TEN,
    value_concept="policy_si")
bad("claim estimate presented as policy SI", "CLAIM_VALUE_NOT_POLICY", document_id="src_p3_claim_side", page=1,
    cell_id="p1.t1.r1.c1", amount=TEN, value_concept="policy_si")
bad("a survey report QUOTING the sum insured is still not a policy source", "CLAIM_VALUE_NOT_POLICY",
    document_id="src_p3_claim_side", page=1, cell_id="p1.t1.r3.c1", amount=TEN, label="Sum insured", value_concept="policy_si")
bad("an API figure offered as policy SI", "CLAIM_VALUE_NOT_POLICY", document_id=S, page=2, cell_id="p2.t1.r3.c1", amount=TEN,
    value_concept="policy_si", source_type="website_api")
bad("a document whose policy role is unconfirmed", "POLICY_SOURCE_UNCONFIRMED", document_id=S, page=2, cell_id="p2.t1.r3.c1",
    amount=TEN, value_concept="policy_si", source_type="unknown")
bad("a figure whose evidence is itself quarantined (currency conflict)", "CURRENCY_CONFLICT",
    document_id="src_p3_multi_currency", page=1, cell_id="p1.t1.r4.c1", amount="40,000")
bad("a document not in the case", "UNGROUNDED_VALUE", document_id="no_such.pdf", page=1, cell_id="p1.t1.r1.c1", amount=TEN)
bad("no citation at all", "UNGROUNDED_VALUE", document_id=S, page=2, amount=TEN)
bad("a different currency in the quote", "UNGROUNDED_VALUE", document_id=S, page=3, quote="Premium | USD 10,00,00,000", amount=TEN)
bad("value state: NOT SELECTED proposed from a NIL cell", "GROUNDING_CELL_MISMATCH", document_id=S, page=3,
    cell_id="p3.t1.r4.c1", raw="NOT SELECTED")
good("value state NOT SELECTED from its own cell", document_id=S, page=3, cell_id="p3.t1.r3.c1", raw="NOT SELECTED")
r = bad("a bare-figure quote matching several cells on the page", "GROUNDING_CELL_MISMATCH", document_id=S, page=2,
        quote="10,00,00,000", amount=TEN)
ok(len(r.found_at) == 6, "A  ... it names every element the quote matches (%d)" % len(r.found_at))
r = good("the same bare quote WITH its row label identifies one cell", document_id=S, page=2, quote="10,00,00,000",
         amount=TEN, label="Removal of debris")
ok(r.grounding and r.grounding.cell_id == "p2.t2.r3.c1", "A  ... the debris cell, not the first match")
ok(G.printed_page("see page 12 of the policy wording") is None and G.printed_page("x\nPage 3\ny") == 3
   and G.printed_page("Page 2 of 5") == 2, "A  a printed page number is 'Page N of M' or a line that is only 'Page N' — never prose")
DH = LY.parse_document("p3_dollar_header", [{"page_no": 1, "method": "sarvam_vision",
                                            "text": "## POLICY SCHEDULE\n\n| Item | Amount (USD) | Amount (INR) |\n|---|---|---|\n| Freight | $ 500 | $ 700 |"}])
fd = {f.grounding.headers[0]: f for f in G.extract_facts(DH).facts if f.number}
ok(fd["Amount (USD)"].currency.code == "USD" and fd["Amount (USD)"].currency.evidence.quote == "Amount (USD)",
   "X  '$ 500' under a USD header -> USD, grounded by the header")
ok(fd["Amount (INR)"].currency.status == "unknown" and "CURRENCY_CONFLICT" in fd["Amount (INR)"].reason_codes,
   "X  '$ 700' under an INR header -> conflict, quarantined")
ok([(x.from_code, x.to_code, x.rate) for x in N.scan_exchange_rates("converted @ Rs 83.25 per USD")] == [("USD", "INR", "83.25")]
   and N.scan_exchange_rates("1 $ = 83 INR") == [], "X  '@ Rs 83.25 per USD' is a rate; an ambiguous '$' never states one")
ok(N.value_state("-1") == "figure" and N.value_state("-") == "dash", "S  '-1' is a negative figure, '-' a dash")

# ═══ X — multi-currency, exchange rates, totals ═════════════════════════════
print("\nX  currencies")
cur = {f.grounding.row_label: (f.currency.code, f.currency.status) for f in FMC.facts
       if f.kind == "amount" and f.grounding.cell_id and f.grounding.table_id == "p1.t1"}
ok(cur == {"Imported turbine": ("USD", "explicit"), "Local civil works": ("INR", "explicit"),
           "Control spares": ("EUR", "explicit"), "Transformer": (None, "unknown")},
   "X  INR / USD / EUR each keep their own grounded currency; a contradicting marker is not resolved %s" % cur)
tr = next(f for f in FMC.facts if f.grounding.row_label == "Transformer" and f.kind == "amount")
ok(tr.quarantined and tr.reason_codes == ["CURRENCY_CONFLICT"], "X  'USD 40,000' in the INR column -> CURRENCY_CONFLICT, quarantined")
fr = next(f for f in FMC.facts if f.grounding.row_label == "Freight")
ok(fr.currency.status == "unknown" and fr.number.currency_candidates and not fr.quarantined,
   "X  '$ 500' under a currency-less header: currency unknown (candidates kept), NOT defaulted")
tot, why = G.totals_by_currency([f for f in FMC.facts if f.grounding.table_id in ("p1.t1", "p1.t2")])
ok(tot == {"USD": "2500000", "INR": "100000000", "EUR": "150000", None: "500"} and why == ["CURRENCY_NOT_CONVERTED"], "X  totals are PER currency, never combined; quarantined amounts excluded: %s" % tot)
ok(set(tot) >= {"INR", "USD", "EUR", None}, "X  unknown-currency amounts sit under None, never added to a code")
rate = next(f for f in FMC.facts if f.kind == "exchange_rate")
ok(rate.exchange_rate.from_code == "USD" and rate.exchange_rate.to_code == "INR" and rate.exchange_rate.rate == "83.25"
   and rate.grounding.status == "verified", "X  stated rate '1 USD = 83.25 INR' parsed and grounded")
usd = next(f for f in FMC.facts if f.grounding.row_label == "Imported turbine" and f.kind == "amount")
cv = G.convert(usd, rate, "INR")
ok(isinstance(cv, G.Conversion) and cv.source_amount == "2500000" and cv.source_currency == "USD" and cv.rate == "83.25"
   and cv.rate_evidence.raw_quote == "1 USD = 83.25 INR" and cv.converted_amount == "208125000" and cv.target_currency == "INR"
   and cv.derivation.method == "arithmetic" and cv.derivation.inputs == [usd.fact_id, rate.fact_id],
   "X  conversion keeps source amount / currency, rate + evidence, target, converted amount, derivation method + inputs")
ok(G.Conversion.from_dict(cv.to_dict()).to_dict() == cv.to_dict(), "X  Conversion round-trips")
eur = next(f for f in FMC.facts if f.grounding.row_label == "Control spares" and f.kind == "amount")
q = G.convert(eur, rate, "INR")
ok(isinstance(q, M.QuarantineEntry) and q.reason_code == "CURRENCY_NOT_CONVERTED", "X  EUR -> INR with no stated EUR rate: NOT converted")
ok(isinstance(G.convert(fr, rate, "INR"), M.QuarantineEntry), "X  an unknown-currency amount is never converted")
ok(isinstance(G.convert(tr, rate, "INR"), M.QuarantineEntry), "X  a quarantined amount is never converted")
side = LY.parse_document("p3_rate_claim", [{"page_no": 1, "method": "plumber",
                                            "text": "PRELIMINARY SURVEY REPORT\nExchange rate adopted: 1 USD = 80 INR"}])
srate = next(f for f in G.extract_facts(side).facts if f.kind == "exchange_rate")
ok(isinstance(G.convert(usd, srate, "INR"), M.QuarantineEntry), "X  a rate stated by a SURVEY REPORT never converts a policy figure")
rate2 = G.NumericFact.from_dict(rate.to_dict())
rate2.exchange_rate.rate = "84"
ok(isinstance(G.convert(usd, [rate, rate2], "INR"), M.QuarantineEntry), "X  two different stated rates -> not converted")
v = M.Value(vid="v1", label="Imported turbine", amount=2500000.0, currency=M.Currency("USD", "explicit", M.Evidence(page=1, quote="Sum Insured (USD)")),
            value_concept="unknown", value_state="figure", limit_type="monetary",
            origin=M.Origin(source_type="policy_document", document_id="x", page=1),
            exchange_rate=M.ExchangeRate(rate=83.25, evidence=M.Evidence(page=1, quote=cv.rate_evidence.raw_quote),
                                         from_code="USD", to_code="INR"), converted_amount=208125000.0)
ok(M.Value.from_dict(v.to_dict()).to_dict() == v.to_dict(), "X  the model carries a stated-rate conversion (from / to codes)")
try:
    M.ExchangeRate.from_dict({"rate": 1.0, "evidence": {"page": 1}, "from_code": "INR", "to_code": "INR"})
    ok(False, "X  a same-currency 'rate' is rejected by the model")
except M.ModelError:
    ok(True, "X  a same-currency 'rate' is rejected by the model")

# ═══ C — real corpus (discovery of GENERIC failures; no case answer encoded) ══
print("\nC  real corpus")
from collections import Counter  # noqa: E402

STATS = {"docs": 0, "facts": Counter(), "quarantine": Counter(), "proposals": 0}


def sweep(where, docs_pages):
    bad_locate, bad_slice, bad_fb, bad_cur, bad_q, bad_rt = [], [], [], [], [], []
    bad_self, bad_mut, bad_claim = [], [], []
    for name, doc, pages in docs_pages:
        fs = G.extract_facts(doc)
        STATS["docs"] += 1
        for f in fs.facts:
            STATS["facts"][f.kind] += 1
            g = f.grounding
            if g.status == "ungrounded":
                bad_locate.append((name, f.kind, g.norm_quote))
                continue
            raw = doc.cell(g.cell_id).raw if g.cell_id else doc.block(g.block_id).raw
            if raw[g.raw_start:g.raw_end] != g.raw_quote:
                bad_slice.append((name, g.cell_id or g.block_id))
            if g.mode == "raw_fallback_quote" and (g.cell_id or g.table_id or g.headers or g.row_label):
                bad_fb.append((name, g.block_id))
            if f.currency and f.currency.status == "explicit" and f.currency.evidence is None:
                bad_cur.append((name, g.raw_quote))
        for q in fs.quarantine:
            STATS["quarantine"][q.reason_code] += 1
        if sum(f.quarantined for f in fs.facts) != len(fs.quarantine):
            bad_q.append(name)
        if G.FactSet.from_dict(json.loads(json.dumps(fs.to_dict(), ensure_ascii=False))).to_dict() != fs.to_dict():
            bad_rt.append(name)
        # self-grounding: every certain cell figure verifies at its own cell; a mutation never does
        policy = fs.source_type in ("policy_document", "endorsement")
        for f in fs.facts:
            if f.quarantined or not f.number or f.number.normalized is None or not f.grounding.cell_id \
                    or f.kind not in ("amount", "number"):
                continue
            g = f.grounding
            STATS["proposals"] += 1
            r = G.ground_proposal({"document_id": doc.doc_id, "page": g.page, "cell_id": g.cell_id,
                                   "amount": f.number.normalized}, [doc])
            if not r.selectable:
                bad_self.append((name, g.cell_id, f.number.raw, r.reason_codes))
            printed = {x.number.normalized for x in fs.facts if x.number and x.grounding.cell_id == g.cell_id}
            wrong, k = f.number.normalized, 7
            while wrong in printed:                      # a changed digit that the cell does NOT print elsewhere
                wrong = str(int(Decimal(f.number.normalized)) + k) if "." not in f.number.normalized                     else f.number.normalized + str(k)[-1]
                k += 7
            r = G.ground_proposal({"document_id": doc.doc_id, "page": g.page, "cell_id": g.cell_id, "amount": wrong}, [doc])
            if r.selectable:
                bad_mut.append((name, g.cell_id, "digit"))
            r = G.ground_proposal({"document_id": doc.doc_id, "page": g.page + 1, "cell_id": g.cell_id,
                                   "amount": f.number.normalized}, [doc])
            if r.selectable and not (r.grounding.page_reconciled and r.grounding.printed_page == g.page + 1):
                bad_mut.append((name, g.cell_id, "page"))
            if not policy:
                r = G.ground_proposal({"document_id": doc.doc_id, "page": g.page, "cell_id": g.cell_id,
                                       "amount": f.number.normalized, "value_concept": "policy_si"}, [doc])
                if r.selectable:
                    bad_claim.append((name, g.cell_id))
    ok(not bad_locate, "C  %s: every parsed fact is located in its own source %s" % (where, bad_locate[:5]))
    ok(not bad_slice, "C  %s: raw_quote == source_raw[start:end] for every fact %s" % (where, bad_slice[:5]))
    ok(not bad_fb, "C  %s: STRUCTURE_LOSS facts never carry a fabricated cell / header / row %s" % (where, bad_fb[:5]))
    ok(not bad_cur, "C  %s: no explicit currency without evidence %s" % (where, bad_cur[:5]))
    ok(not bad_q, "C  %s: quarantine list == quarantined facts %s" % (where, bad_q[:5]))
    ok(not bad_rt, "C  %s: every FactSet round-trips through JSON %s" % (where, bad_rt[:5]))
    ok(not bad_self, "C  %s: every certain cell figure grounds at its own cell %s" % (where, bad_self[:5]))
    ok(not bad_mut, "C  %s: a changed digit / a wrong page never grounds %s" % (where, bad_mut[:5]))
    ok(not bad_claim, "C  %s: no claim-side / unconfirmed figure ever grounds as policy_si %s" % (where, bad_claim[:5]))


from decimal import Decimal  # noqa: E402

cache = sorted(glob.glob(os.path.join(_ROOT, "storage", "ocr_cache", "*.json")))
corpus = []
for pth in cache:
    try:
        d = json.load(io.open(pth, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        continue
    pages = [{"page_no": pg.get("page", i + 1), "text": pg.get("text") or "", "method": str(pg.get("method") or "")}
             for i, pg in enumerate(d.get("pages") or []) if isinstance(pg, dict)]
    if pages:
        corpus.append((os.path.basename(pth)[:8], LY.parse_document(os.path.basename(pth)[:8], pages), pages))
if corpus:
    sweep("OCR cache (%d docs)" % len(corpus), corpus)
else:
    print("  SKIP  no storage/ocr_cache on this machine")
if os.getenv("POLICY_LAYOUT_CASES", "1") == "0":
    print("  SKIP  POLICY_LAYOUT_CASES=0")
else:
    files = sorted(f for f in glob.glob(os.path.join(_ROOT, "Cases", "**", "*"), recursive=True)
                   if f.lower().endswith(".pdf") and "police" not in f.lower()
                   and any(k in os.path.basename(f).lower() for k in ("polic", "schedule", "endors")))
    if files:
        from backend.ocr.engine import _plumber_all_pages
        pdfs = []
        for fpath in files:
            st = os.stat(fpath)
            texts = _plumber_all_pages(os.path.abspath(fpath), st.st_size, st.st_mtime)
            pages = [{"page_no": i + 1, "text": t, "method": "plumber"} for i, t in enumerate(texts)]
            pdfs.append((os.path.basename(fpath), LY.parse_document(os.path.basename(fpath), pages), pages))
        sweep("Cases/ policy PDFs (%d)" % len(pdfs), pdfs)
    else:
        print("  SKIP  no Cases/ policy PDFs on this machine")
print("  corpus: %d documents, facts %s, quarantine %s, %d self-grounding proposals"
      % (STATS["docs"], dict(STATS["facts"]), dict(STATS["quarantine"]), STATS["proposals"]))

# ═══ Z — interpretation-free, offline, no case literal ══════════════════════
print("\nZ  interpretation-free / offline")
import ast  # noqa: E402

FORBID = re.compile(r"operative|applicab|admissib|derivation_role|insuring_status|coverage_status|engage|trigger_met|"
                    r"primary_si|select_si|choose|responds", re.I)
for mod in ("numbers", "grounding"):
    path = os.path.join(_ROOT, "backend", "policy_engine", mod + ".py")
    tree = ast.parse(io.open(path, encoding="utf-8").read())
    idents = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            idents.add(node.id)
        elif isinstance(node, ast.Attribute):
            idents.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            idents.add(node.name)
        elif isinstance(node, ast.arg):
            idents.add(node.arg)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            idents.add(node.target.id)
    hits = sorted(i for i in idents if FORBID.search(i))
    ok(not hits, "Z  %s.py: no decision identifier (operative / applicable / admissible / engaged ...) %s" % (mod, hits))
    imports = {(n.module or "") for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
              {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    ok(all(m.startswith("backend.policy_engine") or m in ("__future__", "re", "calendar", "dataclasses", "decimal", "typing")
           for m in imports), "Z  %s.py imports no provider / pipeline / network module %s" % (mod, sorted(imports)))
ok(not any("value_concept" in f.name or "role" == f.name for f in __import__("dataclasses").fields(G.NumericFact)),
   "Z  facts carry no concept / derivation role field")
_src = "".join(io.open(os.path.join(_ROOT, "backend", "policy_engine", m + ".py"), encoding="utf-8").read()
               for m in ("numbers", "grounding"))
lits = [p for p in (r"AKG", r"/26-27/", r"\b0\d{4}\b", r"\d{7,}", r"New India", r"Bajaj", r"SBI", r"IFFCO", r"Tokio",
                    r"ICICI", r"HDFC", r"Reliance", r"Tata AIG", r"03986", r"POBP") if re.search(p, _src)]
ok(not lits, "Z  no case / insurer / insured literal in numbers.py / grounding.py %s" % lits)
from backend.policy_engine import engine_version  # noqa: E402
_old = os.environ.pop("POLICY_ENGINE", None)
ok(engine_version() == "v1", "Z  POLICY_ENGINE still defaults to v1")
if _old is not None:
    os.environ["POLICY_ENGINE"] = _old
_imp = [p for p in glob.glob(os.path.join(_ROOT, "backend", "**", "*.py"), recursive=True)
        if os.sep + "policy_engine" + os.sep not in p and "policy_engine" in io.open(p, encoding="utf-8", errors="ignore").read()]
_imp += [p for p in glob.glob(os.path.join(_ROOT, "frontend", "**", "*.py"), recursive=True)
         if "policy_engine" in io.open(p, encoding="utf-8", errors="ignore").read()]
ok(not _imp, "Z  nothing in the pipeline / frontend imports the engine (v2 unwired) %s" % _imp)

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
