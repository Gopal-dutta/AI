"""GEF v1 report-boundary shadow: raw / escaped structural markup in plain-text report
fields is DETECTED (field, source, reason) and never stripped or rewritten. The 05462
shape (CONSTRUCTION printing '<td>... </td>') is the regression fixture. v1 integrates
nothing into report generation: the report path imports no GEF module, so its output is
unchanged by construction; the detector is pure and leaves its input byte-identical.
Offline, no storage, no provider.

    venv\\Scripts\\python.exe tools\\test_gef_v1_report_shadow.py
"""
from __future__ import annotations

import copy
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from backend.rag.evidence_foundation import detect_raw_markup, markup_findings  # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("FAIL", name, detail)


# the 05462 shape: a table row of the policy schedule's construction cell leaked as markup
CONSTRUCTION_05462 = ("The building is of <td>RCC framed structure with brick walls </td><td>"
                      "Class I construction</td> as recorded in the policy schedule.")
FIELDS = {
    "fire_construction": CONSTRUCTION_05462,
    "fire_nature_extent": "Stock of cotton bales was damaged by water.\nRacks were wet.",
    "regarding": "Loss of stock. <b>The risk was covered under Standard Fire and Special Perils "
                 "Policy and Policy Number 123.</b>",
    "about_the_insured": "M/s. Qzorb Industries Pvt. Ltd. are engaged in &lt;td&gt;textiles&lt;/td&gt;.",
    "fire_observations": "| Item | Qty |\n|---|---|\n| Panel | 2 |",
    "affected_items_rows": json.dumps([{"item": "<td>Panel</td>"}]),
    "_fire_seed": "<td>internal</td>",
    "fire_status": "We have shared our List of preliminary required documents (LOR) & the insured "
                   "agreed; 5 < 7 and 9 > 3.",
    "cause": "Flood due to Cyclone Arnab.",
}
PROV = {"fire_construction": {"source": "fire_narrative"}, "about_the_insured": {"source": "repo_narrative"}}


def main():
    before = copy.deepcopy(FIELDS)
    raw = json.dumps(FIELDS, sort_keys=True).encode()
    found = markup_findings(FIELDS, prov=PROV)
    by = {f["field"]: f for f in found}
    check("05462 <td> detected", "fire_construction" in by)
    check("05462 matches every tag", [m["match"] for m in by["fire_construction"]["matches"]]
          == ["<td>", "</td>", "<td>", "</td>"], by.get("fire_construction"))
    check("source recorded", by["fire_construction"]["source"] == "fire_narrative")
    check("reason recorded", by["fire_construction"]["reason"] == "RAW_MARKUP_IN_PLAIN_TEXT")
    check("escaped HTML detected", {m["kind"] for m in by["about_the_insured"]["matches"]} >= {"ESCAPED_HTML", "HTML_ENTITY"})
    check("markdown table detected", by.get("fire_observations", {}).get("matches", [{}])[0].get("kind") == "MARKDOWN_TABLE")
    check("clean prose not flagged", "fire_nature_extent" not in by)
    check("renderer-owned <b> not flagged", "regarding" not in by)
    check("a bare & / comparison signs are not markup", "fire_status" not in by)
    check("JSON payloads skipped", "affected_items_rows" not in by)
    check("metadata keys skipped", "_fire_seed" not in by)
    check("protected FSR wording untouched and not flagged", "cause" not in by)
    check("input unchanged (deep)", FIELDS == before)
    check("input unchanged (bytes)", json.dumps(FIELDS, sort_keys=True).encode() == raw)
    check("deterministic", markup_findings(FIELDS, prov=PROV) == found)
    check("explicit key list", [f["field"] for f in markup_findings(FIELDS, keys=["fire_construction"])] == ["fire_construction"])
    check("non-string ignored", detect_raw_markup(None) == [] and detect_raw_markup(12) == [])
    check("<br/> detected", detect_raw_markup("a<br/>b")[0]["kind"] == "HTML_TAG")
    check("<b> flagged where not allowed", detect_raw_markup("<b>x</b>", allowed_tags=()) != [])
    # v1 boundary: nothing in report generation consumes the detector or the shadow store
    for rel in (("backend", "api", "report.py"), ("backend", "rag", "fire_fsr.py"),
                ("backend", "rag", "fire_fsr_render.py"), ("backend", "rag", "repo_fill.py")):
        text = io.open(os.path.join(ROOT, *rel), encoding="utf-8").read()
        check("%s untouched by GEF" % rel[-1], "evidence_foundation" not in text and "evidence_shadow" not in text)
    fsr = io.open(os.path.join(ROOT, "backend", "rag", "fire_fsr.py"), encoding="utf-8").read()
    check("Flood due to Cyclone Arnab. preserved", 'CAUSE_TEXT = "Flood due to Cyclone Arnab."' in fsr)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
    print("%d checks, %d failed" % (PASS + FAIL, FAIL))
    sys.exit(1 if FAIL else 0)
