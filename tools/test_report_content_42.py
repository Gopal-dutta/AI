"""Item 42 - targeted guards for the report-content correction pass.

Covers: the ILA-only 14-day intimation-delay rule, the 3-line Regarding
contract, the global no-bold rule (PDF + DOCX), and cover-names-only in the
Covers / Add-on Covers list.

No provider is contacted: every check is either a direct call into the
deterministic helpers (STATIC) or a real render of a synthetic report
(MOCKED WORKFLOW).

Run:  venv/Scripts/python.exe tools/test_report_content_42.py
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import io, os, re, sys, tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import backend.env_loader as _EL
_EL.load_project_env = lambda *a, **k: None      # .env must not reclaim REPORTS_DIR
_OUT = tempfile.mkdtemp(prefix="c42_")
os.environ["REPORTS_DIR"] = _OUT

import backend.api.report as R
from backend.rag import repo_fill as RF

NL = chr(10)
PASS = []


def check(name, ok, kind="STATIC"):
    PASS.append((name, bool(ok)))
    print("  %s  [%s] %s" % ("PASS" if ok else "FAIL", kind, name))


_RSRC = io.open(R.__file__, encoding="utf-8").read()
_FSRC = io.open(RF.__file__, encoding="utf-8").read()


def body(src, marker):
    return src.split(marker)[1].split(NL + "def ")[0]


# -- A-F: the deterministic delay rule ---------------------------------------
def note(dol, dint):
    return R._intimation_delay_note({"date_of_loss": dol,
                                     "date_of_appointment": dint})


check("A  gap under 14 days adds no delay point",
      note("01-08-2026", "15-08-2026") == "")
check("B  exactly 14 days is not a delay",
      note("10-08-2026", "24-08-2026") == "")
_c = note("01-08-2026", "16-08-2026")
check("C  15 days gives exactly one one-line point with the right number",
      _c.startswith("Delay in Intimation") and "15 days" in _c and NL not in _c)
check("C  the point names both actual dates",
      "16-08-2026" in _c and "01-08-2026" in _c)
check("D  30 days is reported as 30",
      "30 days" in note("01-08-2026", "31-08-2026"))
check("E  a missing date of loss produces no point", note("", "16-08-2026") == "")
check("F  a missing intimation date produces no point", note("01-08-2026", "") == "")
check("F  an ambiguous (multi-date) value produces no point",
      note("01-08-2026 to 05-08-2026", "16-09-2026") == "")
check("F  an unparseable date produces no point",
      note("sometime in August", "16-08-2026") == "")
check("11 the delay rule reaches no model",
      "complete(" not in body(_RSRC, "def _intimation_delay_note"))


# -- A2: the API fields dateLoss / intimationDate are the delay source -------
# The rule must consume what the authoritative Case Summary API supplies, not a
# document-derived appointment date. Runs the REAL API mapper on a stub summary
# (no HTTP), then feeds the mapped fields straight to the real rule.
from backend.api import case_api as CA

_SUMMARY = {"dateLoss": "08 May 2026", "intimationDate": "23 May 2026",
            "jobNo": "AKG/DL/26-27/00001"}
_MAPPED = CA._map_api_to_report_fields(_SUMMARY, {})

check("A2 API dateLoss maps to date_of_loss",
      _MAPPED.get("date_of_loss") == "08 May 2026")
check("A2 API intimationDate maps to date_of_intimation",
      _MAPPED.get("date_of_intimation") == "23 May 2026")
check("A2 the legacy date_of_appointment mapping is unchanged",
      _MAPPED.get("date_of_appointment") == "23 May 2026")
check("A2 date_of_intimation is the key the rule prefers",
      R._INTIMATION_KEYS[0] == "date_of_intimation")
check("A2 15 days from the API pair fires exactly one delay point",
      R._intimation_delay_note(_MAPPED).startswith("Delay in Intimation")
      and "15 days" in R._intimation_delay_note(_MAPPED))

# the four dictated examples, driven end to end through the API mapper
for _dl, _di, _diff, _want in (("08 May 2026", "08 May 2026", 0, False),
                               ("08 May 2026", "22 May 2026", 14, False),
                               ("08 May 2026", "23 May 2026", 15, True),
                               ("08 May 2026", "07 June 2026", 30, True)):
    _f = CA._map_api_to_report_fields({"dateLoss": _dl, "intimationDate": _di}, {})
    _n = R._intimation_delay_note(_f)
    check("A2 %s -> %s (%d days) %s a delay point"
          % (_dl, _di, _diff, "adds" if _want else "adds no"),
          bool(_n) == _want and (("%d days" % _diff) in _n if _want else True))

# an intimation date the appointment validator would have dropped still works
_f = CA._map_api_to_report_fields({"dateLoss": "08 May 2026",
                                "intimationDate": "23 May 2026"}, {})
_f.pop("date_of_appointment")
check("A2 the rule survives without date_of_appointment",
      "15 days" in R._intimation_delay_note(_f))
check("A2 date_of_intimation is API-authoritative",
      "date_of_intimation" in __import__("backend.rag.report_prefetch",
                                         fromlist=["x"])._API_AUTHORITATIVE)


# -- G-I: ILA vs FSR occurrence, ceiling, no padding -------------------------
def occ(report_type, bullets, dol="01-08-2026", dint="20-08-2026"):
    raw = {"date_of_loss": dol, "date_of_appointment": dint,
           "ila_occurrence": NL.join("- %s" % b for b in bullets),
           "incident_in_brief": bullets[0] if bullets else "",
           "observation_and_findings": "Survey attended."}
    rep = {"report_type": report_type, "sub_type": "Solar", "raw_fields": raw}
    return NL.join(v for _, v in R._obs_blocks(rep, raw, report_type == "FSR"))


def pts(text):
    return [l for l in text.split(NL) if l.strip()]


_seven = ["Finding number %d about the reported loss." % i for i in range(1, 8)]
_ila = occ("ILA", _seven)
# Report-quality pass (2026-10-07): there is NO deterministic ceiling -- a cap
# dropped supported material points. Every generated point prints, and the
# deterministic delay point is added exactly once, at the end.
check("H  every generated point prints (no numeric cap drops evidence)",
      len([l for l in pts(_ila) if "Delay in Intimation" not in l]) == 7)
check("H  a >14-day delay is ONE deterministic point, last",
      len(pts(_ila)) == 8 and "Delay in Intimation" in pts(_ila)[-1]
      and _ila.count("Delay in Intimation") == 1)
check("G  the FSR of the same case carries no delay point",
      "Delay in Intimation" not in occ("FSR", _seven), "MOCKED WORKFLOW")
check("I  two supported findings stay two",
      len(pts(occ("ILA", ["One.", "Two."], dint="05-08-2026"))) == 2)
check("I  three supported findings stay three",
      len(pts(occ("ILA", ["One.", "Two.", "Three."], dint="05-08-2026"))) == 3)
check("I  no delay point when the rule does not fire",
      "Delay in Intimation" not in occ("ILA", ["One."], dint="05-08-2026"))


# -- J: the Regarding contract -----------------------------------------------
RAW = {
    "insured": "M/s Example Industries Pvt Ltd" + NL + "12 Some Road, Some City, 400001",
    "insurer": ("Example General Insurance Co Ltd" + NL +
                "Head Office, Mumbai - 400064, Tel: 022-6196 1323, E-mail: x@y.com"),
    "location_of_loss": "PLOT 42, INDUSTRIAL AREA, SOMEWHERE, GUJARAT",
    "affected_item_name": "Electrical Panels and Cables",
    "date_of_loss": "24-07-2026",
    "date_of_appointment": "20-08-2026",
    "date_of_survey": "31-07-2026",
    "type_of_policy": "Industrial All Risk Policy",
    "policy_no": "OG-26-1113-4010-00000272",
    "sum_insured": "3,16,81,15,444.00",
    "md_intimated_loss": "Rs. 25,00,000/-",
    "ila_occurrence": ("- Panels were found damaged on 24-07-2026." + NL +
                       "- Cables valued at Rs. 5,00,000 were charred."),
    "incident_in_brief": "A short circuit occurred on 24-07-2026.",
    "cause_of_loss": "Short circuit in the panel (Annexure: JIR).",
    "nature_extent_of_damage": "Panels and cables damaged, 15% of the run.",
    "observation_and_findings": "We attended the site on 31-07-2026.",
    "policy_addon_covers": ("➤ Debris Removal Cover. This clause provides that "
                            "the insurers shall indemnify the removal of debris up "
                            "to the stated limit." + NL +
                            "➤ Escalation Clause Cover"),
    "policy_clauses": "➤ Reinstatement Value Clause",
}
reg = R._compose_regarding_v2(RAW, "")
check("J  Regarding stops at the policy sentence",
      reg.rstrip().endswith("</b>.") and reg.count("pertains to") == 1)
check("J  Regarding carries the damaged-item summary", "Electrical Panels" in reg)
check("J  Regarding carries the date of loss", "24-07-2026" in reg)
check("J  Regarding carries the policy name and number",
      "Industrial All Risk" in reg and "OG-26-1113-4010-00000272" in reg)
check("J  Regarding carries no address or location block",
      "INDUSTRIAL AREA" not in reg.upper() and "400001" not in reg
      and "Some Road" not in reg)
check("J  Regarding carries no survey line and no insured name",
      "survey" not in reg.lower() and "Example Industries" not in reg)
check("J  no damaged-item summary is invented without evidence",
      "loss/damage to" not in R._compose_regarding_v2(
          dict(RAW, affected_item_name=""), ""))
# The closing sentence names the policy type and the number in full - "The
# risk was covered under {Policy Type} and Policy Number {Policy Number}." -
# and that phrase is the ONLY bold in the whole report.
check("J  only the policy name + number are marked bold in Regarding",
      re.findall(r"<b>(.*?)</b>", reg) ==
      ["Industrial All Risk Policy and Policy Number "
       "OG-26-1113-4010-00000272"])
check("J  the Regarding composer makes no model call",
      "complete(" not in body(_RSRC, "def _compose_regarding_v2"))


# -- L/M: covers are names only, clause detail keeps its home ----------------
check("L  a cover name loses its clause description",
      RF._cover_name_only("Debris Removal Cover. This clause provides that ...")
      == "Debris Removal Cover")
check("L  a bare cover name is unchanged",
      RF._cover_name_only("Machinery Breakdown Cover") == "Machinery Breakdown Cover")
# The relevance verdict is asked PER LIST now: a policy row prints only when it
# governs this loss, and an EXCLUSION with no verdict at all is held back
# instead of printed (repo_fill._FAIL_CLOSED_LISTS).
check("L  no cover is invented", 'policy_decision(r, _app, _act)' in _FSRC
      and "if _dec == APPLICABLE:" in _FSRC)
check("L  automatic inclusion fails closed on every policy list",
      all(RF._relevant({}, _l) is False for _l in
          ("clauses", "warranties", "conditions", "exclusions", "excess",
           "addon_covers", "sum_insured_rows")))
check("L  'not judged' is distinguishable from 'judged false'",
      RF._judged({"applies_to_loss": False}) and not RF._judged({}))
check("L  an explicit verdict always decides",
      RF._relevant({"applies_to_loss": True}, "exclusions") is True
      and RF._relevant({"applies_to_loss": False}, "clauses") is False)
_lim_ps = {"warranties": [{"name": "Qx Debris Warranty", "kind": "item",
                           "limit": "Rs 1,50,000", "applies_to_loss": True}],
           "addon_covers": [{"name": "Qx Debris Removal Cover",
                             "limit": "Rs 1,50,000", "applies_to_loss": True}]}
_lim_f: dict = {}
RF._apply_policy_structure(
    {"documents": {"P.pdf": {"doc_type": "POLICY",
                             "fields": {"policy_structure": _lim_ps}}},
     "by_field": {"policy_structure": [{"value": _lim_ps, "source": "P.pdf"}]},
     "doc_types": {"P.pdf": "POLICY"}}, _lim_f, {})
check("M  non-cover lists keep their limit beside the item",
      "Limit: Rs 1,50,000" in str(_lim_f.get("policy_warranties", "")))
check("M  the add-on section stays cover NAMES only",
      "Limit" not in str(_lim_f.get("policy_addon_covers", "")))
check("M  the full wording still reaches the review dropdown",
      "_clause_candidates" in _FSRC)


# -- K + render: no bold anywhere but the Regarding policy span --------------
import fitz
from docx import Document
from docx.table import Table as _Tbl
from docx.text.paragraph import Paragraph as _Par


def pdf_bold(path):
    out = []
    d = fitz.open(path)
    for pg in d:
        for blk in pg.get_text("dict")["blocks"]:
            for ln in blk.get("lines", []):
                for sp in ln["spans"]:
                    if (sp["flags"] & 16) or "Bold" in sp["font"]:
                        if sp["text"].strip():
                            out.append(sp["text"].strip())
    d.close()
    return out


def docx_bold(path):
    out = []

    def walk(part):
        for ch in part.iter_inner_content():
            if isinstance(ch, _Par):
                for r in ch.runs:
                    if r.bold and r.text.strip():
                        out.append(r.text.strip())
            elif isinstance(ch, _Tbl):
                for row in ch.rows:
                    for cell in row.cells:
                        walk(cell)
    walk(Document(path))
    return out


# Value text that must never be bold: amounts, dates, big figures,
# percentages, annexure citations.
BAN = re.compile(r"Rs\.?\s?[\d,]|\d{1,2}-\d{1,2}-\d{4}|"
                 r"\d{1,3}(?:,\d{2,3})+|\d+\s?%|Annexure:")
POL = "OG-26-1113-4010-00000272"
CHROME = re.compile(r"^(?:Ref:|Date:|OUR REF|Page\b)|^\d{2}-\d{2}-\d{4}$", re.I)

for rt in ("ILA", "FSR"):
    rep = {"report_type": rt, "sub_type": "Solar", "case_id": "C42",
           "raw_fields": dict(RAW), "sections": {}, "photo_paths": [],
           "generated_at": "2026-09-08"}
    pdf = R._render_pdf(rep, "C42")
    dx = R._render_docx(rep, "C42")
    pb, db = pdf_bold(pdf), docx_bold(dx)
    check("K  %s PDF bolds the policy number in Regarding" % rt,
          any(POL in t for t in pb), "MOCKED WORKFLOW")
    check("K  %s DOCX bolds the policy number in Regarding" % rt,
          any(POL in t for t in db), "MOCKED WORKFLOW")
    # Letterhead chrome (the "Ref:" / "Date:" line and the running header)
    # is layout, not value text, and keeps its weight.
    def _value_bold(items):
        return [t for t in items
                if BAN.search(t) and POL not in t
                and not CHROME.search(t)]
    _pv, _dv = _value_bold(pb), _value_bold(db)
    check("K  %s PDF bolds no date/amount/figure/annexure %s" % (rt, _pv[:3]),
          not _pv, "MOCKED WORKFLOW")
    check("K  %s DOCX bolds no date/amount/figure/annexure %s" % (rt, _dv[:3]),
          not _dv, "MOCKED WORKFLOW")
    txt = NL.join(p.get_text() for p in fitz.open(pdf))
    check("K  %s PDF prints no literal <b> markup" % rt, "<b>" not in txt,
          "MOCKED WORKFLOW")
    check("L  %s prints the cover name without its clause text" % rt,
          "shall indemnify the removal" not in txt, "MOCKED WORKFLOW")
    _reg_block = txt.split("Regarding:", 1)[-1][:500].upper()
    check("J  %s Regarding line prints no address block" % rt,
          "SOME ROAD" not in _reg_block and "INDUSTRIAL AREA" not in _reg_block,
          "MOCKED WORKFLOW")

# -- N/O: reuse + report truth untouched by this pass ------------------------
check("N  common/report-specific field split is unchanged",
      "REPORT_SPECIFIC_FIELDS" in
      io.open(os.path.join(_ROOT, "backend", "rag", "field_cache.py"),
              encoding="utf-8").read())
check("O  generation still regenerates only on force_regenerate",
      "force_regenerate" in _RSRC)

bad = [n for n, ok in PASS if not ok]
print(NL + "%d checks, %d failed" % (len(PASS), len(bad)))
sys.exit(1 if bad else 0)
