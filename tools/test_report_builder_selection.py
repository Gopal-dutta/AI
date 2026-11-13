"""test_report_builder_selection.py — offline regression suite for the
targeted Report Builder / report-content correction pass (item 43).

NO PROVIDER CALL IS MADE. Nothing here talks to OpenAI, Anthropic, Sarvam, an
OCR service or an embedding service: the prefetch is a synthetic dict written
to a temporary UPLOAD_DIR, the override state is a temporary sqlite file, and
report generation is the real `_generate_report_impl`, which runs zero AI by
design. PDF/DOCX are rendered by the real renderers into a temporary
REPORTS_DIR, so no real report is touched.

What it proves, generically (no case, insured, policy, document or item name
from any real case appears in production logic — the fixtures below use
invented names on purpose):

  A  extracted + relevant            -> appears on its own
  B  extracted + not relevant        -> does NOT appear on its own
  C  extracted + explicitly selected -> appears in the final report
  D  explicitly removed              -> disappears again
  E  select, regenerate, reopen      -> still there
  F  remove, regenerate, reopen      -> stays gone
  G  stale selected-state            -> cannot re-add itself
  H  case isolation                  -> case A's pick never reaches case B
  I  ILA/FSR                         -> a pick is honoured by both report types
  J  PDF   carries the selected item
  K  DOCX  carries the selected item

plus the four report-content corrections: relevant risk location, About the
Insured independence from the project type, security-guard counts never
inferred from an unrelated number, and the Regarding contract.

Run:  venv\\Scripts\\python.exe tools\\test_report_builder_selection.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import io
import json
import os
import re
import sys
import tempfile

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "frontend"))

# ── isolate every filesystem/DB side effect BEFORE the app modules load ──────
_TMP = tempfile.mkdtemp(prefix="rbsel_")
for _sub in ("uploads", "reports", "fieldcache"):
    os.makedirs(os.path.join(_TMP, _sub), exist_ok=True)
os.environ["UPLOAD_DIR"] = os.path.join(_TMP, "uploads")
os.environ["REPORTS_DIR"] = os.path.join(_TMP, "reports")
os.environ["FIELD_CACHE_DIR"] = os.path.join(_TMP, "fieldcache")

import backend.env_loader as _EL                       # noqa: E402
_EL.load_project_env = lambda *a, **k: None            # .env must not reclaim them

import backend.db.user_overrides_db as _OVDB           # noqa: E402
_OVDB._DB_PATH = os.path.join(_TMP, "overrides.db")    # never the real chat.db

import backend.api.report as R                         # noqa: E402
from backend.rag.ingestion import IngestionPipeline    # noqa: E402
from backend.rag import derived_version as _DV       # noqa: E402

R.REPORTS_DIR = os.environ["REPORTS_DIR"] if hasattr(R, "REPORTS_DIR") else None

PASS = []


def check(name, ok):
    PASS.append((name, bool(ok)))
    print(("  ok   " if ok else "  FAIL ") + name)


# ── fixtures: invented names only ────────────────────────────────────────────
CATS = ["clauses", "warranties", "conditions", "exclusions", "addon_covers",
        "excess"]

# One item per category that extraction judged RELEVANT (auto-inserted), and one
# it judged NOT relevant (held back as a candidate).
AUTO = {c: "Alpha %s Item" % c.replace("_", " ").title() for c in CATS}
HELD = {c: "Zeta %s Item" % c.replace("_", " ").title() for c in CATS}

SI_ROWS = [
    {"sl_no": "", "description": "Section A - Material", "amount": "",
     "level": 0, "section": "", "value_kind": "section", "source_file": "p.pdf",
     "applies_to_loss": True, "relevance": "heading"},
    {"sl_no": "1", "description": "Alpha Stock Cover", "amount": "587200000",
     "level": 1, "section": "Section A", "value_kind": "main_si",
     "source_file": "p.pdf", "applies_to_loss": True,
     "relevance": "the damaged property is stock"},
    {"sl_no": "2", "description": "Zeta Extension Cover", "amount": "3000000",
     "level": 1, "section": "Section A", "value_kind": "main_si",
     "source_file": "p.pdf", "applies_to_loss": False,
     "relevance": "not tied to the reported loss"},
]

BASE_FIELDS = {
    "ref_no": "AKG/XX/00-00/00001",
    "akg_ref": "AKG/XX/00-00/00001",
    "insured": "Northwind Example Private Limited",
    "insurer": "Sample Insurance Company Limited",
    "policy_no": "POL/0000/0000",
    "type_of_policy": "STANDARD FIRE AND SPECIAL PERILS POLICY",
    "policy_period": "01-04-2026 to 31-03-2027",
    "date_of_loss": "12-05-2026",
    "date_of_survey": "20-05-2026",
    "location_of_loss": "Unit 7, Green Road, Northtown, Sample State 700001",
    "affected_item_name": "Stock of finished goods",
    "cause_of_loss_short": "forcible entry and theft",
    "insured_claim": "1414343.43",
    "md_intimated_loss": "1000000",
    "si_ai_rows": json.dumps(SI_ROWS, ensure_ascii=False),
    "about_the_insured": "The Insured manufactures and supplies commercial "
                         "refrigeration equipment.",
    "preamble": "We attended the loss location and held discussions with the "
                "Insured's representatives.",
    "incident_in_brief": "An unlawful entry was detected at the premises.",
    "cause_of_loss": "Forcible entry through a damaged latch, followed by theft "
                     "of stock.",
    "nature_extent_of_damage": "Stock was removed from the storage area.",
    "observation_and_findings": "The latch and shutter showed tool marks.",
    "our_observations": "The latch and shutter showed tool marks.",
}
for _c in CATS:
    BASE_FIELDS["policy_" + _c] = "➤ " + AUTO[_c]

CANDIDATES = ([{"list": c, "name": HELD[c], "code": "", "wording": HELD[c],
                "suggested_name": "", "match_status": "unmatched",
                "match_score": "0.2", "source_file": "p.pdf",
                "reason": "not relevant to this loss"} for c in CATS]
              + [{"list": "sum_insured", "name": "Zeta Extension Cover",
                  "sl_no": "2", "amount": "3000000", "level": 1,
                  "section": "Section A", "value_kind": "main_si",
                  "source_file": "p.pdf", "match_status": "unmatched",
                  "reason": "not relevant to this loss"}])


def seed_case(sid: str, fields: dict | None = None) -> None:
    """Write a synthetic prefetch for one case. No AI, no network."""
    f = dict(BASE_FIELDS)
    f.update(fields or {})
    # DERIVED data carries the stamp of the algorithm that produced it, or the
    # prefetch reader drops it as stale (backend/rag/derived_version.py).
    _DV.stamp(f)
    IngestionPipeline(sid).set_report_prefetch({
        "status": "ready", "fields": f,
        "field_provenance": {k: {"source": "repo:test"} for k in f},
        "detailed_observations": {},
    })
    _OVDB.save_overrides(sid, dict(_OVDB._default_state(),
                                   clause_candidates=list(CANDIDATES)))


def editor_payload(sid: str, extra: dict | None = None) -> dict:
    """What the Report Builder posts as manual_fields.

    Deliberately the PRE-selection snapshot: the editor's state comes from the
    prefetch, so it carries the original `si_ai_rows` and `policy_*` values.
    This is exactly the payload that used to overwrite the merged selections.
    """
    pf = IngestionPipeline(sid).get_report_prefetch()
    m = dict(pf.get("fields") or {})
    m.update(extra or {})
    return m


def generate(sid: str, report_type: str = "ILA", extra: dict | None = None):
    req = R.ReportRequest(session_id=sid, report_type=report_type,
                          department="Engineering", sub_type="Solar",
                          manual_fields=editor_payload(sid, extra))
    res = R._generate_report_impl(req)
    return res.get("report", res)


def report_text(rep: dict) -> str:
    """Every value the assembled report carries, as one blob."""
    out = [json.dumps(rep.get("raw_fields") or {}, ensure_ascii=False)]
    secs = rep.get("sections")
    rows = []
    if isinstance(secs, dict):
        for v in secs.values():
            rows += list(v or [])
    else:
        for s in secs or []:
            rows += list(s.get("rows") or [])
    for r in rows:
        if isinstance(r, dict):
            out.append(str(r.get("value", "")))
            out.append(json.dumps(r.get("nested_table") or {}, ensure_ascii=False))
    return "\n".join(out)


def rendered_text(rep: dict) -> str:
    """What the client actually reads. The raw fields deliberately keep every
    extracted row/location, so anything about what is PRINTED has to be asked
    of the rendered document, not of the report dict."""
    import fitz as _f
    d = _f.open(R._render_pdf(rep, "RBSEL"))
    t = "\n".join(p.get_text() for p in d)
    d.close()
    return t


def select(sid: str, name: str, lst: str) -> None:
    st = _OVDB.get_overrides(sid)
    cands = list(st.get("clause_candidates") or [])
    idx = next(i for i, c in enumerate(cands)
               if c.get("name") == name and (c.get("list") or "clauses") == lst)
    sels = list(st.get("clause_selections") or [])
    row = dict(cands[idx], candidate_index=idx, list=lst, name=name,
               order=len(sels) + 1)
    sels.append(row)
    _OVDB.patch_overrides(sid, {"clause_selections": sels})


def unselect_all(sid: str) -> None:
    _OVDB.patch_overrides(sid, {"clause_selections": []})


# ═══ 1. Report Builder selections reach the report ═══════════════════════════
print("\n1. Report Builder selection flow")

seed_case("case_a")
rep = generate("case_a")
txt = report_text(rep)
for c in CATS:
    check("A %s: extracted + relevant appears on its own" % c, AUTO[c] in txt)
    check("B %s: extracted + not relevant stays out" % c, HELD[c] not in txt)
_pt0 = rendered_text(rep)
check("A sum_insured: a relevant row is in the table",
      "Alpha Stock Cover" in _pt0)
check("B sum_insured: an irrelevant row is not printed",
      "Zeta Extension Cover" not in _pt0)

for c in CATS:
    select("case_a", HELD[c], c)
select("case_a", "Zeta Extension Cover", "sum_insured")
rep_sel = generate("case_a")
txt_sel = report_text(rep_sel)
for c in CATS:
    check("C %s: an explicitly selected item reaches the report" % c,
          HELD[c] in txt_sel)
check("C sum_insured: an explicitly selected row reaches the report",
      "Zeta Extension Cover" in txt_sel)
check("C: selecting never removes what extraction already inserted",
      all(AUTO[c] in txt_sel for c in CATS))

# E — regenerate and reopen: the selection survives because it lives in the
# override state, not in the editor's field snapshot.
rep_again = generate("case_a")
check("E: a selection survives regeneration",
      all(HELD[c] in report_text(rep_again) for c in CATS)
      and "Zeta Extension Cover" in report_text(rep_again))

# D/F/G — removal, and stale `selected` state that must not re-add anything.
unselect_all("case_a")
rep_rm = generate("case_a")
txt_rm = report_text(rep_rm)
for c in CATS:
    check("D %s: an unselected item disappears" % c, HELD[c] not in txt_rm)
check("D sum_insured: an unselected row disappears",
      "Zeta Extension Cover" not in rendered_text(rep_rm))
check("F: removal survives regeneration",
      all(HELD[c] not in report_text(generate("case_a")) for c in CATS))

_stale = json.loads(BASE_FIELDS["si_ai_rows"])
_stale[2].update(selected=True, applies_to_loss=True,
                 relevance="selected by the surveyor")
check("G: a stale `selected` mark in the posted rows cannot re-add a row",
      "Zeta Extension Cover" not in rendered_text(
          generate("case_a", extra={"si_ai_rows": json.dumps(_stale)})))

# H — case isolation.
seed_case("case_b")
select("case_a", HELD["exclusions"], "exclusions")
check("H: a selection in case A never appears in case B",
      HELD["exclusions"] not in report_text(generate("case_b")))
check("H: case B still shows its own auto-inserted items",
      AUTO["exclusions"] in report_text(generate("case_b")))

# I — both report types honour the same selection.
check("I: an ILA honours the selection",
      HELD["exclusions"] in report_text(generate("case_a", "ILA")))
check("I: an FSR honours the same selection",
      HELD["exclusions"] in report_text(generate("case_a", "FSR")))

# ═══ 2. J/K — the selected item is actually RENDERED ═════════════════════════
print("\n2. PDF / DOCX rendering")

import fitz as _fitz                                    # noqa: E402
from docx import Document as _Doc                       # noqa: E402
from docx.table import Table as _Tbl                    # noqa: E402
from docx.text.paragraph import Paragraph as _Par       # noqa: E402


def docx_text(path):
    def walk(part):
        out = []
        for ch in part.iter_inner_content():
            if isinstance(ch, _Par):
                out.append(ch.text)
            elif isinstance(ch, _Tbl):
                for row in ch.rows:
                    for cell in row.cells:
                        out.append(walk(cell))
        return "\n".join(out)
    return walk(_Doc(path))


unselect_all("case_a")
for c in CATS:
    select("case_a", HELD[c], c)
select("case_a", "Zeta Extension Cover", "sum_insured")
rep_r = generate("case_a")
pdf = R._render_pdf(rep_r, "RBSEL")
dx = R._render_docx(rep_r, "RBSEL")
_d = _fitz.open(pdf)
pdf_txt = "\n".join(p.get_text() for p in _d)
_d.close()
dx_txt = docx_text(dx)

for c in CATS:
    check("J %s: the selected item is in the PDF" % c, HELD[c] in pdf_txt)
    check("K %s: the selected item is in the DOCX" % c, HELD[c] in dx_txt)
check("J sum_insured: the selected row is in the PDF",
      "Zeta Extension Cover" in pdf_txt)
check("K sum_insured: the selected row is in the DOCX",
      "Zeta Extension Cover" in dx_txt)
check("PDF renders no literal <b> markup", "<b>" not in pdf_txt)
check("DOCX renders no literal <b> markup", "<b>" not in dx_txt)
check("PDF renders no NUL boxes", chr(0) not in pdf_txt)

unselect_all("case_a")
rep_r2 = generate("case_a")
_d2 = _fitz.open(R._render_pdf(rep_r2, "RBSEL"))
pdf_txt2 = "\n".join(p.get_text() for p in _d2)
_d2.close()
check("J: an unselected item is absent from the rendered PDF",
      all(HELD[c] not in pdf_txt2 for c in CATS))
check("K: an unselected item is absent from the rendered DOCX",
      all(HELD[c] not in docx_text(R._render_docx(rep_r2, "RBSEL"))
          for c in CATS))

# ═══ 3. Relevant risk location ══════════════════════════════════════════════
print("\n3. Relevant policy risk location")

_LOSS = "Unit 7, Green Road, Northtown, Sample State 700001"
_L1 = "Unit 7, Green Road, Northtown, Sample State 700001"
_L2 = "Depot 2, Blue Avenue, Southcity, Other State 500002"
_L3 = "Yard 9, Red Lane, Eastville, Third State 600003"
_multi = "\n".join([_L1, _L2, _L3])

check("only the matching policy location is kept",
      R._relevant_risk_locations(_multi, _LOSS) == _L1)
check("every extracted location is still in the source value",
      all(x in _multi for x in (_L1, _L2, _L3)))
check("a partial-but-strong address still matches",
      R._relevant_risk_locations(_multi, "Green Road, Northtown 700001") == _L1)
check("two genuinely matching locations are both kept",
      R._relevant_risk_locations(
          "\n".join([_L1, "Shed 8, Green Road, Northtown, Sample State 700001",
                     _L2]), _LOSS).count("Northtown") == 2)
check("a single location is never filtered",
      R._relevant_risk_locations(_L2, _LOSS) == _L2)
check("no Location of Loss to judge against -> unchanged",
      R._relevant_risk_locations(_multi, "") == _multi)
check("no supported match -> not identified rather than all of them",
      R._relevant_risk_locations("\n".join([_L2, _L3]), _LOSS) == "")
check("a different case selects its own location",
      R._relevant_risk_locations(_multi, "Red Lane, Eastville 600003") == _L3)
check("numbered locations inside one line are split",
      len(R._loc_candidates("1) %s 2) %s" % (_L1, _L2))) == 2)

_rep_loc = generate("case_a", extra={"solar_risk_location": _multi})
_t = rendered_text(_rep_loc)
check("the rendered report prints only the relevant location",
      "Blue Avenue" not in _t and "Red Lane" not in _t and "Green Road" in _t)
check("the raw field still holds every extracted location",
      _rep_loc["raw_fields"]["solar_risk_location"].count("\n") == 2)

# ═══ 4. About the Insured is independent of the project type ════════════════
print("\n4. About the Insured")

from backend.rag import repo_narrative as _RN            # noqa: E402

_facts = "- Insured: Northwind Example Private Limited\n- Insured Business: " \
         "commercial refrigeration and foodservice equipment\n"
for _sub in ("Solar", "WTG", "Erection"):
    _p = _RN._p_about(_facts, _sub)
    check("About prompt never names the %s project type" % _sub,
          _sub.lower() not in _p.lower())
_p = _RN._p_about(_facts, "Solar")
check("About prompt forbids deriving the business from the project type",
      "never derive the business from the report" in _p.lower())
check("About prompt names the document evidence it may use",
      "invoices" in _p.lower() and "occupancy" in _p.lower())
check("About prompt still forbids project/plant description",
      "not about the project" in _p.lower())
check("About prompt forbids fabricating a business",
      "never guess" in _p.lower())
check("About prompt excludes contact details and marketing language",
      "telephone" in _p.lower() and "marketing" in _p.lower())

_legacy = io.open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"),
                  encoding="utf-8").read()
check("the legacy consolidated About prompt carries the same rule",
      "Never infer business from project classification, installation or peril" in _legacy)

# ═══ 5. Security guards are never inferred from an unrelated number ═════════
print("\n5. Security guards / CCTV")

from backend.rag.report_prefetch import _security_personnel_window as _win  # noqa: E402

_cctv_only = "Security Arrangements: CCTV Camera - Total - 8, Outside 3, Inside 5"
check("a CCTV row alone yields no security-personnel window",
      _win(_cctv_only).strip() == "")
check("a CCTV count is not readable as a guard count",
      not re.search(r"Total\s*[-:]?\s*(\d+)", _win(_cctv_only)))
_guards = "Security Guards: Total - 4, Day - 2, Night - 2. CCTV: Total - 12"
_w = _win(_guards)
check("an explicit guard label opens a window", _w.strip() != "")
check("the guard count is read from the guard window",
      re.search(r"Total\s*[-:]?\s*(\d+)", _w).group(1) == "4")
check("the window stops before the CCTV row", "12" not in _w)
for _term in ("Security Personnel - Total - 6", "Watchman - Total - 6",
              "Chowkidar - Total - 6", "Security Staff - Total - 6"):
    check("an equivalent supported term is accepted: %s" % _term.split(" -")[0],
          re.search(r"Total\s*[-:]?\s*(\d+)", _win(_term)).group(1) == "6")
check("a stock/invoice total is not a guard count",
      _win("Stock Register: Total - 250 units").strip() == "")
check("a bare number with no label at all is not a guard count",
      _win("Total - 8").strip() == "")

check("security wording: 'no. of clock' is corrected and pluralised",
      R._sec_wording("2 no. of clock") == "2 locks")
check("security wording: a single item is not pluralised",
      R._sec_wording("1 no. of lock") == "1 lock")
check("security wording never pluralises an acronym qualifier",
      R._sec_wording("8 no. of CCTV camera") == "8 CCTV camera")
check("security wording leaves an ordinary value alone",
      R._sec_wording("Day - Yes, Night - Yes") == "Day - Yes, Night - Yes")
check("the CCTV field is independent of the guard field",
      "cctv_detail" in R._SECURITY_KEYS and "security_guards" in R._SECURITY_KEYS)

_rep_sec = generate("case_a", extra={"cctv_detail": "Total: 8, Outside 3, Inside 5",
                                     "security_guards": ""})
_t = report_text(_rep_sec)
check("CCTV detail is reported as given", "Outside 3" in _t)
check("no guard count is manufactured from the CCTV count",
      not re.search(r"Security Guards[^\n\"]{0,40}8", _t))

# ═══ 6. Regarding ═══════════════════════════════════════════════════════════
print("\n6. Regarding")

_raw = dict(BASE_FIELDS)
_reg = R._compose_regarding_v2(_raw, "")
check("Regarding carries the affected item", "Stock" in _reg)
check("Regarding carries the authoritative claim amount",
      "14,14,343" in _reg or "1414343" in _reg.replace(",", ""))
check("Regarding prefers the lodged claim over the first estimate",
      "10,00,000" not in _reg)
check("Regarding carries a concise incident description",
      "forcible entry" in _reg.lower())
check("Regarding carries the date of loss", "12-05-2026" in _reg)
# The closing sentence: "The risk was covered under {Policy Type} and Policy
# Number {Policy Number}." - policy type and number named in full, and that
# phrase is the only bold in the report.
check("Regarding carries the policy name and number",
      "and Policy Number POL/0000/0000" in _reg)
check("Regarding bolds the policy name and number",
      re.search(r"<b>[^<]*and Policy Number POL/0000/0000</b>", _reg)
      is not None)
check("Regarding excludes the location of loss",
      "Green Road" not in _reg and "Northtown" not in _reg)
check("Regarding excludes the insured address",
      "Unit 7" not in _reg)
check("Regarding stops at the policy sentence",
      _reg.rstrip().endswith("</b>.") and _reg.count("pertains to") == 1)

_no_amt = dict(_raw); _no_amt.pop("insured_claim"); _no_amt.pop("md_intimated_loss")
check("Regarding omits the amount when none is supported",
      "valued at" not in R._compose_regarding_v2(_no_amt, ""))
_no_inc = dict(_raw)
for _k in ("cause_of_loss_short", "cause_of_loss"):
    _no_inc.pop(_k, None)
check("Regarding omits the incident clause when none is supported",
      "sustained damage due to" not in R._compose_regarding_v2(_no_inc, ""))
_narr = dict(_raw)
_narr.pop("cause_of_loss_short")
_narr["cause_of_loss"] = ("During the course of our survey, we assessed that "
                          "the loss appears attributable to theft following "
                          "forcible entry into the store.")
_r2 = R._compose_regarding_v2(_narr, "")
check("Regarding drops a survey opener and keeps only the cause",
      "theft following forcible entry" in _r2
      and "during the course of our survey" not in _r2.lower())
_narr2 = dict(_narr)
_narr2["cause_of_loss"] = ("During our inspection we recorded the site "
                           "condition and took photographs of the area.")
check("Regarding omits the clause when the narrative states no cause",
      "sustained damage due to" not in R._compose_regarding_v2(_narr2, ""))
check("the authoritative amount falls back to the intimated estimate",
      "10,00,000" in R._compose_regarding_v2(
          dict(_raw, insured_claim=""), ""))

_legacy_reg = "No address or policy particulars here"
check("the legacy Regarding prompt no longer asks for the premises address",
      _legacy_reg in _legacy and "at the insured premises situated at" not in _legacy)

# ═══ 7. No case-specific hardcoding ═════════════════════════════════════════
print("\n7. Hardcoding scan")

_BANNED = ["03790", "FFF", "Terrorism Damage Exclusion", "Warehouse 5",
           "Trufrost", "Butler", "Ekshara", "Liluah", "Chamrail"]
_SRC = {}
for _dirpath, _dirs, _files in os.walk(os.path.join(_ROOT, "backend")):
    _dirs[:] = [d for d in _dirs if d != "__pycache__"]
    for _f in _files:
        if _f.endswith(".py"):
            _p = os.path.join(_dirpath, _f)
            _src = io.open(_p, encoding="utf-8", errors="ignore").read()
            # Production logic only: a module's own self-check assertions and
            # its __main__ block are test code, not report logic.
            _src = _src.split("if __name__")[0]
            _src = _src.split(chr(10) + "def demo(")[0]   # module self-check
            _src = chr(10).join(l for l in _src.split(chr(10))
                                if not l.strip().startswith("assert "))
            _SRC[_p] = _src
for _term in _BANNED:
    _pat = re.compile(r"\b%s\b" % re.escape(_term), re.I)
    _hits = [p for p, s in _SRC.items() if _pat.search(s)]
    check("no backend module mentions %r" % _term, not _hits)

bad = [n for n, ok in PASS if not ok]
print("\n%d checks, %d failed" % (len(PASS), len(bad)))
for n in bad:
    print("  FAILED: " + n)
sys.exit(1 if bad else 0)
