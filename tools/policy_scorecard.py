"""Policy golden scorecard (P0B) — scores stored v1 output against real-case goldens.

Zero cost: reads storage/doc_repo/<case>.json (the v1 policy_structure) and the stored
prefetch in storage/uploads/<case>/.ingestion_meta.json. No provider, OCR or network.
Imports nothing from backend/.

    venv\\Scripts\\python.exe tools\\policy_scorecard.py [CASE ...] [--json OUT]

Scored (tools/golden/policy/scoring.md), as far as v1 exposes it:
  extraction   golden values found in the v1 structure (label + amount), and whether
               the v1 list they sit in is compatible with the golden value_concept
  must_extract every must_extract label present in the v1 structure
  derivation   only where a stored prefetch exists: the operative value printed,
               nothing auto-printed when the golden expects a non-definite answer,
               no must_never_be_primary_si label printed as a Sum Insured, the
               selected excess printed, no add-on printed that is not 'applicable'
  claim model  N/A — v1 has no structured claim model

v1 cannot express most of the v2 derivation, so this is a BASELINE, not a grade of
the engine. The engine is scored by the same rules from P6 on.

Every result carries `review_status` and `normative`: a real golden still in DRAFT is
advisory (its disputed points are open insurance questions); only a CONFIRMED real
golden, or a synthetic one, is normative.
"""
from __future__ import annotations

import glob
import io
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import policy_golden as PG  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASES_DIR = os.path.join(PG.GOLDEN_DIR, "cases")
UNCERTAIN_STATUSES = {"conflict_unresolved", "item_unresolved", "requires_confirmation", "not_determined"}

# v1 list -> value_concepts it can legitimately hold
V1_CONCEPTS = {
    "sum_insured_rows": {"policy_si", "si_component", "sublimit", "declared_value"},
    "insured_items": {"policy_si"},
    "excess": {"deductible"},
    "addon_covers": {"addon_limit"},
    "coverage_status": {"cover_indicator"},
}


def norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def amount(s: Any) -> Optional[float]:
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(s or ""))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def label_match(a: str, b: str) -> bool:
    a, b = norm(a), norm(b)
    return bool(a and b) and (a == b or (len(a) >= 4 and a in b) or (len(b) >= 4 and b in a))


def _load(path):
    with io.open(path, encoding="utf-8") as fh:
        return json.load(fh)


def v1_rows(case: str) -> Optional[List[Dict[str, Any]]]:
    p = os.path.join(ROOT, "storage", "doc_repo", case + ".json")
    if not os.path.exists(p):
        return None
    rows = []
    for fn, d in (_load(p).get("documents") or {}).items():
        f = d.get("fields") or {}
        ps = f.get("policy_structure") or {}
        for lk, v in ps.items():
            if isinstance(v, list):
                for r in v:
                    if not isinstance(r, dict):
                        continue
                    lab = r.get("description") or r.get("name") or r.get("claim_type") or r.get("insurer") or ""
                    raw = r.get("amount") or r.get("limit") or r.get("text") or ""
                    rows.append({"list": lk, "label": lab, "raw": str(raw), "amount": amount(raw), "doc": fn})
            elif lk == "coverage_status" and isinstance(v, dict):
                for k2, v2 in v.items():
                    rows.append({"list": lk, "label": k2, "raw": str(v2), "amount": None, "doc": fn})
        for it in f.get("insured_items") or []:
            if isinstance(it, dict):
                lab = "%s %s" % (it.get("identifier") or "", it.get("description") or "")
                rows.append({"list": "insured_items", "label": lab, "raw": str(it.get("amount") or ""),
                             "amount": amount(it.get("amount")), "doc": fn})
    return rows


def v1_printed(case: str) -> Optional[Dict[str, Any]]:
    p = os.path.join(ROOT, "storage", "uploads", case, ".ingestion_meta.json")
    if not os.path.exists(p):
        return None
    meta = _load(p)
    blobs = dict(meta.get("report_prefetches") or {})
    profile = (_load(os.path.join(ROOT, "storage", "doc_repo", case + ".json")).get("_profile")
               if os.path.exists(os.path.join(ROOT, "storage", "doc_repo", case + ".json")) else "")
    blob = blobs.get("fire" if profile == "fire" else "engineering") or meta.get("report_prefetch") or {}
    f = blob.get("fields") or {}
    if not f:
        return None
    si = []
    for key in ("si_ai_rows", "fire_si_rows"):
        try:
            rows = json.loads(f.get(key) or "[]")
        except ValueError:
            rows = []
        for r in rows:
            if not isinstance(r, dict) or amount(r.get("amount")) is None:
                continue
            if key == "fire_si_rows" or r.get("applies_to_loss") is True:
                si.append({"label": r.get("description") or "", "amount": amount(r.get("amount"))})
    exc = str(f.get("policy_excess") or "")
    try:
        exc += " " + " ".join(str(r.get("text") or "") for r in json.loads(f.get("fire_excess_rows") or "[]"))
    except ValueError:
        pass
    addons = [ln.strip("•◦ -") for ln in str(f.get("policy_addon_covers") or "").splitlines() if ln.strip()]
    return {"si": si, "excess": exc, "addons": addons, "profile": profile or "engineering"}


def score(golden: Dict[str, Any], rows: Optional[List[Dict[str, Any]]],
          printed: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    pt, ed = golden["policy_truth"], golden["expected_derivation"]
    status = (golden.get("review") or {}).get("status")
    # A real golden is normative only once CONFIRMED; a draft's PASS / FAIL is advisory.
    out: Dict[str, Any] = {"id": golden["id"], "review_status": status,
                           "normative": golden.get("kind") == "synthetic" or status == "confirmed",
                           "claim_model": "N/A (v1 has no claim model)"}
    if rows is None:
        out["extraction"] = "N/A (no stored doc_repo)"
    else:
        hits = concept_ok = 0
        misses = []
        for v in pt["values"]:
            cands = [r for r in rows if label_match(v["label"], r["label"])
                     and (v["amount"] is None or (r["amount"] is not None and abs(r["amount"] - v["amount"]) < 1))]
            if cands:
                hits += 1
                if any(v["value_concept"] in V1_CONCEPTS.get(r["list"], set()) for r in cands):
                    concept_ok += 1
                else:
                    misses.append("CONCEPT %s: in v1 list %s" % (v["label"][:50], sorted({r["list"] for r in cands})))
            else:
                misses.append("MISSING %s = %s" % (v["label"][:50], v.get("raw") or v["amount"]))
        out["extraction"] = {"values_found": "%d/%d" % (hits, len(pt["values"])),
                             "concept_compatible": "%d/%d" % (concept_ok, hits), "mismatches": misses}
        me = [m for m in golden["must_extract"] if not any(label_match(m, r["label"]) for r in rows)]
        out["must_extract"] = {"pass": not me, "missing": me}
    if printed is None:
        out["derivation"] = "N/A (no stored prefetch)"
        return out
    vals = {v["vid"]: v for v in pt["values"]}
    d: Dict[str, Any] = {}
    ov = ed["operative_value"]
    si_amounts = {r["amount"] for r in printed["si"]}
    if ov["status"] == "resolved":
        want = vals[ov["vids"][0]]["amount"]
        d["operative_printed"] = want in si_amounts
    elif ov["status"] in UNCERTAIN_STATUSES:
        d["nothing_auto_printed_when_uncertain"] = not printed["si"]
    else:
        d["no_insured_value_printed"] = not printed["si"]
    banned = golden["must_never_be_primary_si"]
    # Exact (normalised) label equality here: containment would let a banned
    # "Plant & Machinery (Sookshma/Laghu)" match the operative "Plant & Machinery".
    banned_n = {norm(b) for b in banned}
    bad = [r["label"] for r in printed["si"] if norm(r["label"]) in banned_n]
    banned_amounts = {vals[x]["amount"] for x in vals if vals[x]["label"] in banned and vals[x]["amount"]}
    bad += ["%s (amount of a banned value)" % r["label"] for r in printed["si"]
            if r["amount"] in banned_amounts and r["label"] not in bad
            and not (ov["status"] == "resolved" and r["amount"] == vals[ov["vids"][0]]["amount"])]
    d["must_never_be_primary_si_pass"] = not bad
    d["banned_printed"] = bad
    exc = ed.get("excess") or {}
    if exc.get("status") == "selected" and exc.get("vid"):
        raw = norm(vals[exc["vid"]].get("raw"))
        d["selected_excess_printed"] = bool(raw) and raw[:40] in norm(printed["excess"])
    elif exc.get("status") in ("requires_confirmation", "not_determined"):
        d["no_excess_printed_when_uncertain"] = not norm(printed["excess"])
    printed_bad_addons = []
    for a in ed.get("addons") or []:
        v = vals.get(a["pid"])
        if v and a["state"] != "applicable" and any(label_match(v["label"], x) for x in printed["addons"]):
            printed_bad_addons.append("%s [%s]" % (v["label"][:50], a["state"]))
    d["non_applicable_addons_printed"] = printed_bad_addons
    d["printed_si"] = [(r["label"][:50], r["amount"]) for r in printed["si"]]
    out["derivation"] = d
    return out


def main(argv: List[str]) -> int:
    out_json = None
    if "--json" in argv:
        i = argv.index("--json")
        out_json = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    files = sorted(glob.glob(os.path.join(CASES_DIR, "*.json")))
    if argv:
        files = [f for f in files if any(a in os.path.basename(f) for a in argv)]
    onto, schema = PG.load_ontology(), None
    results = []
    for f in files:
        g = PG.load_golden(f)
        errs = PG.validate(g, onto, schema)
        if errs:
            print("INVALID GOLDEN %s: %s" % (os.path.basename(f), errs[:3]))
            continue
        case = g["id"]
        res = score(g, v1_rows(case), v1_printed(case))
        results.append(res)
        print("=" * 90)
        print(case + ("" if res["normative"] else "   [%s golden - advisory, NOT normative]" % (res["review_status"] or "unreviewed").upper()))
        ex = res["extraction"]
        if isinstance(ex, dict):
            print("  extraction   values found %s, concept-compatible %s" % (ex["values_found"], ex["concept_compatible"]))
            for m in ex["mismatches"][:8]:
                print("               - " + m)
            me = res["must_extract"]
            print("  must_extract %s%s" % ("PASS" if me["pass"] else "FAIL", "" if me["pass"] else " missing: %s" % me["missing"]))
        else:
            print("  extraction   " + ex)
        dv = res["derivation"]
        if isinstance(dv, dict):
            for k, v in dv.items():
                print("  derivation   %-38s %s" % (k, v))
        else:
            print("  derivation   " + dv)
        print("  claim model  " + res["claim_model"])
    if out_json:
        with io.open(out_json, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
