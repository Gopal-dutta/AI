"""Fire ILA correction pass -- offline regression suite.

Covers the corrections made after the first REAL Fire ILA:
  type of shop / risk occupancy from business evidence, property from the
  policy's insured-item list matched to the claim, the eyewitness section
  omitted when there is no statement, RED manual placeholders (PDF + DOCX),
  "estimated" wording, the LOR status sentence with the API lorDate only,
  policy risk location from the schedule only, place of loss kept apart from
  the survey / repair location, disputed ratings reported and never printed as
  fact, evidence from arbitrarily named documents, and no case-specific
  literal in the new code.

Synthetic data with deliberately arbitrary document names. Zero network and
zero provider calls: the socket layer and every provider entry point are
poisoned at import. When the real case 04118 is present in storage, it is
re-derived offline too (stored extraction + stored narrative, no AI).
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import inspect
import io
import json
import os
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "frontend"))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

CALLS = {"net": 0, "provider": 0}


def _boom(*a, **k):
    CALLS["net"] += 1
    raise RuntimeError("network call attempted in an offline suite")


def _pboom(*a, **k):
    CALLS["provider"] += 1
    raise RuntimeError("provider call attempted in an offline suite")


import socket  # noqa: E402
socket.socket.connect = _boom
socket.socket.connect_ex = _boom
socket.create_connection = _boom
urllib.request.urlopen = _boom
import backend.llm.router as LR  # noqa: E402
LR._cloud_complete = LR._openai_complete = LR._claude_complete = _pboom
try:
    import backend.rag.embedding_factory as EF
    EF._OpenAIEmbedding._call = _pboom
except Exception:
    pass
try:
    import backend.ocr.sarvam_ocr as SO
    SO.sarvam_ocr_pdf = SO.sarvam_prepass = SO.sarvam_ocr_image_bytes = _pboom
except Exception:
    pass

_TMP = tempfile.mkdtemp(prefix="fire_corr_")
os.environ["REPORTS_DIR"] = _TMP
import backend.env_loader as _EL  # noqa: E402
_EL.load_project_env = lambda *a, **k: None

from backend.rag import repo_fill as RF  # noqa: E402
from backend.rag import doc_repo as DR  # noqa: E402
from backend.rag import repo_narrative as RN  # noqa: E402
from backend.api import report as R  # noqa: E402

CHECKS = 0
FAILS = []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


# ── Synthetic case: a pump motor that burnt out at the insured's unit and was
#    sent to a rewinding workshop, where it was surveyed. Names are arbitrary.
SCHED, LIST, FORM = "scan_0007.pdf", "attachment-B.pdf", "form_x.pdf"
NOTE, MEMO, QUOTE, SHIP = "note1.pdf", "memo.pdf", "quote.pdf", "dispatch.pdf"
WORKSHOP = "Vega Rewinding Works, Shed 7, Canal Road, Rohtak 124001"
LOSS_AT = "Unit 4, Industrial Estate, Hisar 125005"
ITEMS = [
    {"identifier": "CP-7", "description": "75 kW Centrifugal Pump Motor",
     "make": "Kirlo", "year": "2012", "amount": "480000"},
    {"identifier": "CP-70", "description": "90 kW Centrifugal Pump Motor",
     "make": "Kirlo", "year": "2014", "amount": "520000"},
    {"identifier": "", "description": "75 kW Centrifugal Pump Motor",
     "make": "Kirlo", "year": "2012", "amount": "480000"},
]


def _doc(dtype, fields, ps_skipped=""):
    return {"doc_type": dtype, "fields": fields, "ps_skipped": ps_skipped}


def _repo(api_loss=None, extra_docs=None):
    docs = {
        SCHED: _doc("POLICY", {"risk_location": "UNIT 4 , INDUSTRIAL ESTATE,\n. HISAR-125005",
                               "policy_structure": {"sum_insured_rows": []}}),
        LIST: _doc("POLICY", {"insured_items": ITEMS}, "only 1 of 3 policy-schedule signal(s)"),
        FORM: _doc("POLICY", {"risk_location": "Boiler House Bay 3",
                              "location_of_loss": "Boiler House Bay 3",
                              "date_of_loss": "03/08/2026",
                              "key_values": {"Schedule item": "Sl. 1 (CP 7)"}},
                   "only 2 of 3 policy-schedule signal(s)"),
        NOTE: _doc("GENERAL", {"location_of_loss": LOSS_AT, "place_held_at": WORKSHOP,
                               "statement_summary": ["motor tripped and smoke was seen"]}),
        MEMO: _doc("INTIMATION", {"affected_item_name": "CP-7 pump motor 75 kW, 2950 RPM"}),
        QUOTE: _doc("GENERAL", {"line_items": [{"description": "REWIND 100 HP 2900 RPM MOTOR (CP 7)",
                                                "amount": "41000"}]}),
        SHIP: _doc("GENERAL", {"item_quantities": [{"item": "PUMP MOTOR",
                                                    "specification": "75 K.W 2960 RPM"}]}),
    }
    docs.update(extra_docs or {})
    by_field = {}
    for fn, d in docs.items():
        for k, v in d["fields"].items():
            by_field.setdefault(k, []).append({"value": v, "source": fn, "pages": "1",
                                               "doc_type": d["doc_type"]})
    bundle = (f"===== DOCUMENT: {SHIP} (TYPE: GENERAL) =====\n[p1]\nDESPATCH PUMP MOTOR "
              f"75 K.W<br/>2960 RPM FOR REWINDING\n[p2]\nE-WAY BILL: PUMP MOTOR 75 KW 2980 RPM\n"
              f"===== DOCUMENT: {MEMO} (TYPE: INTIMATION) =====\n[p1]\nCP-7 pump motor 75 kW, "
              f"2950 RPM tripped.\n")
    repo = {"documents": docs, "by_field": by_field, "_cache_bundle": bundle, "_profile": "fire"}
    fields = {"location_of_loss": WORKSHOP.rsplit(" ", 1)[0] if api_loss is None else api_loss}
    prov = {"location_of_loss": {"source": "website_api"}}
    return repo, fields, prov


def test_fill():
    repo, f, p = _repo()
    RF.fill_fire_fields(repo, f, p)
    # policy risk location: the schedule, never the claim form's machine box
    ok("HISAR" in f.get("fire_risk_location", "") and "Boiler" not in f.get("fire_risk_location", ""),
       "risk location from the schedule, not a POLICY-classified claim form: %r" % f.get("fire_risk_location"))
    ok(p["fire_risk_location"]["source"] == "repo:" + SCHED, "risk location provenance = schedule")
    # place of loss vs survey location
    ok(f.get("fire_loss_location") == LOSS_AT,
       "recorded loss address = survey site -> place of loss from the documents: %r" % f.get("fire_loss_location"))
    ok("Vega Rewinding" in f.get("fire_survey_location", ""), "survey location kept apart")
    ok("FIRE_LOSS_LOCATION" in f.get("_coverage_notes", ""), "surveyor told why the place changed")
    ok("FIRE_LOSS_LOCATION" not in f.get("_amount_discrepancies", ""),
       "a location note is not a loss-amount discrepancy")
    ok(f["location_of_loss"] == WORKSHOP.rsplit(" ", 1)[0], "the API value itself is never overwritten")
    # covered items: identifier match, boundary-safe, never on description alone
    cov = json.loads(f.get("fire_covered_items") or "[]")
    ok([c["identifier"] for c in cov] == ["CP-7"], "only CP-7 matched (not CP-70, not the "
       "identifier-less twin): %r" % [c["identifier"] for c in cov])
    ok(LIST not in cov[0]["matched_in"] and SCHED not in cov[0]["matched_in"],
       "the policy list is never its own evidence")
    ok({MEMO, QUOTE, FORM} <= set(cov[0]["matched_in"]), "matched in the claim documents (incl. 'CP 7')")
    # disputed ratings
    conf = json.loads(f.get("fire_spec_conflicts") or "[]")
    rpm = next((c for c in conf if c["unit"] == "RPM"), None)
    vals = {r["value"] for r in (rpm or {}).get("readings", [])}
    ok(vals == {"2950", "2900", "2960", "2980"}, "every RPM reading kept with its source: %r" % vals)
    ok(not any(c["unit"] in ("kW", "HP") for c in conf), "agreeing / single-source units are not conflicts")
    ok(any(SHIP in r["docs"] and r["value"] == "2980" for r in rpm["readings"]),
       "a second reading in the SAME document (other page) is reported")
    # The surveyor note belongs to the COMMON reconciliation (every profile),
    # in its own surveyor-only bucket; the Fire writer no longer duplicates it.
    RF.reconcile_facts(repo, f, p)
    ok("SPEC_CONFLICT: RPM" in f.get("_fact_conflicts", "")
       and "SPEC_CONFLICT" not in f.get("_amount_discrepancies", ""),
       "conflict noted for the surveyor (common _fact_conflicts)")
    s = RF.fire_strip_contested("PUMP MOTOR (75 K.W 2960 RPM) — 1 NOS", conf)
    ok("2960" not in s and "RPM" not in s and "75 K.W" in s, "contested value stripped, rest kept: %r" % s)
    # idempotent: a second pass writes the same notes once
    RF.fill_fire_fields(repo, f, p)
    RF.reconcile_facts(repo, f, p)
    ok(f["_fact_conflicts"].count("SPEC_CONFLICT") == 1, "notes are replaced, not appended")

    # survey held AT the place of loss -> nothing moved, no survey location
    repo2, f2, p2 = _repo(api_loss=LOSS_AT)
    repo2["documents"][NOTE]["fields"]["place_held_at"] = LOSS_AT
    repo2["by_field"]["place_held_at"] = [{"value": LOSS_AT, "source": NOTE, "doc_type": "GENERAL"}]
    RF.fill_fire_fields(repo2, f2, p2)
    ok(not f2.get("fire_loss_location") and not f2.get("fire_survey_location"),
       "survey at the loss site: place of loss untouched, no separate survey location")

    # a document listing two items with different ratings is not a conflict
    repo3, f3, p3 = _repo(extra_docs={"list9.pdf": _doc("GENERAL", {"item_quantities": [
        {"item": "fan", "specification": "5 HP"}, {"item": "fan", "specification": "10 HP"}]})})
    repo3["by_field"].setdefault("item_quantities", [])
    RF.fill_fire_fields(repo3, f3, p3)
    ok(not any(c["unit"] == "HP" for c in json.loads(f3.get("fire_spec_conflicts") or "[]")),
       "two items in one list: that unit is not compared")

    # no schedule-read document at all -> the old behaviour (any policy doc)
    repo4, f4, p4 = _repo()
    repo4["documents"][SCHED]["ps_skipped"] = "x"
    RF.fill_fire_fields(repo4, f4, p4)
    ok(f4.get("fire_risk_location"), "without a schedule read, policy documents still speak")
    return f, p


def _report(f, p, **over):
    return _report_from(*_fields(f, p, **over))


def _report_from(fields, prov):
    """The report _generate_report_impl builds from these fields (zero AI)."""
    from backend.rag.report_schema import get_schema
    rep = R._build_report(R._apply_fmt(dict(fields)), {}, get_schema("Fire", "ILA", "Fire"),
                          "Fire", "ILA", "Fire", prov, {})
    rep["header_overrides"] = {"ref_no": fields["ref_no"], "date": "06-08-2026"}
    rep["photo_paths"] = []
    return rep


def _fields(f, p, **over):
    fields = {
        "insured": "M/s. Delta Cold Chain Pvt Ltd\nUnit 4, Industrial Estate, Hisar",
        "insurer": "Example General Insurance Co. Ltd.\nTower 2, Sample Road, Delhi",
        "ref_no": "AKG/DL/26-27/09977", "policy_no": "55-1234", "type_of_policy": "Machinery Breakdown",
        "policy_period": "01-01-2026 To 31-12-2026", "date_of_loss": "03 Aug 2026",
        "date_of_intimation": "04 Aug 2026", "date_of_survey": "05 Aug 2026",
        "md_intimated_loss": "41,000", "cause_of_loss_brief": "BREAKDOWN",
        "intimate_person": "Mr. A Kumar",
        "affected_item_name": "CP-7 pump motor",
        "affected_items_specification": "• PUMP MOTOR (75 K.W 2960 RPM) — 1 NOS",
        "fire_provision_amount": "To Be Filled By User",
        "fire_semantic": json.dumps({"insured_business_short": "cold storage business",
                                     "loss_nature": "damage", "property_match": {}}),
        "fire_circumstances": "On 03-08-2026 the motor tripped.\n\nThe cause is under verification.",
        "fire_nature_extent": "The windings were burnt.",
        "fire_observations": "- We inspected the motor at the workshop.",
        "fire_pp_cause": "An electrical failure is reported; not yet established.",
    }
    prov = {k: {"source": "website_api"} for k in ("insured", "insurer", "ref_no", "policy_no",
            "type_of_policy", "policy_period", "date_of_loss", "date_of_intimation",
            "date_of_survey", "md_intimated_loss", "cause_of_loss_brief", "intimate_person")}
    fields.update({k: v for k, v in f.items() if k.startswith(("fire_", "location_of_loss"))})
    prov.update({k: v for k, v in p.items() if k.startswith(("fire_", "location_of_loss"))})
    fields.update(over)
    return fields, prov


def test_compose_and_render(f, p):
    rep = _report(f, p)
    m = R.compose_fire_ila(rep)
    S = {s["key"]: s for s in m["sections"]}
    claim = {r["label"]: r["value"] for r in S["claim_details"]["rows"]}
    pol = {r["label"]: r["value"] for r in S["policy_particulars"]["rows"]}
    pur = {x["title"]: " ".join(x["paras"]) for x in S["purview"]["subsections"]}
    ok(pol["TYPE OF SHOP"] == "Cold Storage", "type of shop from business evidence: %r" % pol["TYPE OF SHOP"])
    ok("‘Cold Storage’" in pur["RISK OCCUPANCY"] and "Not found" not in pur["RISK OCCUPANCY"],
       "risk occupancy from business evidence")
    ok("CP-7 – Kirlo 75 kW Centrifugal Pump Motor" in pur["PROPERTY (ITEM COVERED)"]
       and "Rs. 4,80,000" in pur["PROPERTY (ITEM COVERED)"], "property = common covered + affected item")
    # 2026-10-15 (Fire ILA API display precedence, the changed requirement): PLACE OF
    # LOSS prints the CASE RECORD's place of loss; the documents' place of loss (the
    # survey-site correction of repo_fill) is the place every analysis compares and is
    # stated beside it -- the match is not concluded while the two disagree
    ok(claim["PLACE OF LOSS"] == R._fire_addr(f["location_of_loss"]) and "Unit 4" not in claim["PLACE OF LOSS"],
       "PLACE OF LOSS prints the case record's place of loss: %r" % claim["PLACE OF LOSS"])
    pre = S["preamble"]["paras"][0]
    # 2026-11-21: the approved preamble wording names the recorded survey site; an inspection
    # it states without a survey record of ours is a CRITICAL release item (never silent)
    _fc = [(x["code"], x["section"], x["severity"]) for x in json.loads(m["values"]["_narrative_consistency"])]
    ok("Vega Rewinding Works" in pre
       and ("inspection" not in pre.lower()
            or ("PHYSICAL_INSPECTION_NOT_ESTABLISHED", "preamble", "critical") in _fc
            or "SURVEY_EVIDENCE_NOT_ESTABLISHED" in [c[0] for c in _fc]),
       "preamble names the recorded survey site; an unestablished inspection is a release item: %r" % _fc[:8])
    _pl = pur["PLACE (RISK LOCATION)"]
    ok("Unit 4" in _pl and "Vega Rewinding Works" in _pl and "requires confirmation" in _pl
       and "matches" not in _pl,
       "risk location vs the documents' place of loss; the case record's place named, nothing concluded")
    ok("2960" not in claim["AFFECTED ITEMS"] and "75 K.W" in claim["AFFECTED ITEMS"],
       "disputed rating not printed as the item's specification")
    obs = S["observations"]["items"]
    ok(any("technical rating remains subject to verification" in o for o in obs),
       "disputed rating receives a concise material qualification")
    rating_review = next(x["value"] for x in m["provenance"] if x["field"] == "Observations: differing ratings")
    ok("2950 RPM" in rating_review and "2900 RPM" in rating_review,
       "every disputed reading remains available in review provenance")
    ok("eyewitness" not in S, "no statement -> no eyewitness section")
    # 2026-11-21 (approved static wording): the missing reserve is the red manual slot, never a
    # figure; it is a CRITICAL release item until the surveyor enters it
    ok(claim["PROVISION AMOUNT"] == R.FIRE_USER_FILL
       and "RESERVE_DECISION_REQUIRED" in m["values"]["_narrative_consistency"],
       "missing provision prints the red slot and is a release item")
    ok(pur["INSURABLE INTEREST"] == "To Be Filled By User",
       "unresolved insurable interest stays a visible manual slot")
    ok("an estimated loss of Rs. 41,000" in S["insured_claim"]["paras"][0]
       and "provisional" not in json.dumps(m, ensure_ascii=False), "'estimated', never 'provisional'")
    st = S["status"]["paras"][0]
    # No LOR issue date exists in this fixture. 2026-11-21 (approved static wording, CLAUDE.md
    # §6.7 STATUS): the ONE standard sentence with the red date slot (never a borrowed date);
    # the unverified LOR position is a release item, FINAL waits for it
    ok(st == R.FIRE_LOR_STATUS.format(date="[" + R.FIRE_USER_FILL + "]")
       and "LOR_STATUS_UNVERIFIED" in m["values"]["_narrative_consistency"],
       "missing LOR date: standard sentence with the red slot + release item: %r" % st)
    for d in ("05-08-2026", "06-08-2026", "03-08-2026"):
        ok(d not in st, f"status never borrows {d}")
    m2 = R.compose_fire_ila(_report(f, p, lor_date="07 Aug 2026"))
    st2 = [s for s in m2["sections"] if s["key"] == "status"][0]["paras"][0]
    ok(st2 == R.FIRE_LOR_STATUS.format(date="07-08-2026"),
       "status: the standard sentence with the formatted API LOR date: %r" % st2)
    m3 = R.compose_fire_ila(_report(f, p, fire_policy_occupancy="Others"))
    pol3 = {r["label"]: r["value"] for s in m3["sections"] if s["key"] == "policy_particulars"
            for r in s["rows"]}
    ok(pol3["TYPE OF SHOP"] == "Cold Storage", "a placeholder occupancy ('Others') is not a type of shop")
    m4 = R.compose_fire_ila(_report(f, p, fire_policy_occupancy="Cold store for fruits"))
    pol4 = {r["label"]: r["value"] for s in m4["sections"] if s["key"] == "policy_particulars"
            for r in s["rows"]}
    ok(pol4["TYPE OF SHOP"] == "Cold store for fruits", "the policy's own occupancy wins")
    ok(R._fire_shop("the forging business") == "Forging" and R._fire_shop("") == "",
       "type-of-shop shortening")
    unverified = _report(f, p, fire_eyewitness="I saw smoke from the motor.")
    ok(not any(s['key'] == 'eyewitness' for s in R.compose_fire_ila(unverified)['sections']),
       'unverified narrative text is not a quotation')
    unverified['field_provenance']['fire_eyewitness'] = {'source': 'manual'}
    m5 = R.compose_fire_ila(unverified)
    # 2026-10-14 (statement contract fire-stmt-2): a statement the SURVEYOR entered
    # prints as their statement -- but typing / saving it is never the approval: it
    # is a labelled draft until approved (it used to count as confirmed)
    _s5 = next((s for s in m5["sections"] if s["key"] == "eyewitness" and s["kind"] == "statement"), None)
    ok(_s5 is not None and _s5["blocks"][0]["quote"] == ["I saw smoke from the motor."],
       "a surveyor-entered statement prints, with the title logic")
    # (the AKG layout, 2026-10-15: no printed draft label -- the draft state is the block's)
    ok(_s5 is not None and _s5["blocks"][0].get("draft") is True
       and not any("requires source verification" in n for n in _s5["blocks"][0]["note"]),
       "... a draft until it is explicitly approved (saving is not approval), no printed label")

    # ── rendered output ──
    pdf = R._render_pdf(rep, "AKG_DL_26-27_09977")
    docx = R._render_docx(rep, "AKG_DL_26-27_09977")
    import fitz
    with fitz.open(pdf) as d:
        pages = [pg.get_text() for pg in d]
        ok(all(abs(pg.rect.width - 595.28) < 1 and abs(pg.rect.height - 841.89) < 1 for pg in d),
           "PDF is A4")
        red = [s for pg in d for b in pg.get_text("dict")["blocks"] for ln in b.get("lines", [])
               for s in ln["spans"] if "Filled By User" in s["text"]]
    txt = "\n".join(pages)
    ok(red and all(s["color"] == 0xC00000 for s in red), "PDF: every placeholder is red")
    ok(len(red) >= 4, "PDF: provision row, insurable interest, reserve and LOR slots all red (%d)" % len(red))
    ok("EYEWITNESS" not in txt, "PDF: no eyewitness section")
    ok(all(len(pg.strip()) > 80 for pg in pages), "PDF: no blank page")
    ok("Cold Storage" in txt and "CP-7" in txt and "estimated loss" in txt, "PDF: corrected values printed")
    import docx as _dx
    D = _dx.Document(docx)
    paras = []

    def walk(ts):
        for t in ts:
            for row in t.rows:
                for c in row.cells:
                    paras.extend(c.paragraphs)
                    walk(c.tables)
    walk(D.tables)
    paras += D.paragraphs
    runs = [r for p_ in paras for r in p_.runs if "Filled By User" in r.text]
    ok(runs and all(str(r.font.color.rgb) == "C00000" for r in runs), "DOCX: every placeholder is red")
    ok(not any(str(r.font.color.rgb or "") == "C00000" for p_ in paras for r in p_.runs
               if "Filled By User" not in r.text and r.text.strip()), "DOCX: nothing else is red")
    dtext = "\n".join(p_.text for p_ in paras)
    ok("EYEWITNESS" not in dtext, "DOCX: no eyewitness section")
    ok(all(abs(s.page_width.cm - 21.0) < 0.1 for s in D.sections), "DOCX is A4")


SI_ROWS = json.dumps([{"description": "PLANT AND MACHINERY", "amount": "480000",
                       "section": "Schedule", "sl_no": "1", "level": 1, "value_kind": "main_si"}])


def _n(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _texts(rep, tag):
    """(PDF text, DOCX text) of the rendered report, whitespace-normalised."""
    import fitz
    import docx as _dx
    pdf, dcx = R._render_pdf(rep, tag), R._render_docx(rep, tag)
    with fitz.open(pdf) as d:
        ptxt = " ".join(pg.get_text() for pg in d)
    D, paras = _dx.Document(dcx), []

    def walk(ts):
        for t in ts:
            for row in t.rows:
                for c in row.cells:
                    paras.extend(c.paragraphs)
                    walk(c.tables)
    walk(D.tables)
    paras += D.paragraphs
    return _n(ptxt), _n(" ".join(p_.text for p_ in paras))


def test_builder_canonical(f, p):
    """R/S: the Fire editor shows what the report prints; an untouched value
    follows the facts; an edited one prints verbatim."""
    from views.report.schema import fire_field_sections
    fields, prov = _fields(f, p, fire_si_rows=SI_ROWS)
    shown = R.fire_builder_fields(fields, prov)          # what the Builder loads
    # The reported defect: Total Sum Insured blank on screen, printed in the PDF.
    ok(shown.get("fire_total_sum_insured") == "Rs. 4,80,000",
       "Builder shows the Total Sum Insured the report prints: %r" % shown.get("fire_total_sum_insured"))
    for k in ("fire_type_of_shop", "fire_pp_occupancy", "fire_pp_property", "fire_pp_interest",
              "fire_pp_validity", "fire_pp_place", "fire_insured_claim", "fire_provision_text",
              "fire_status", "fire_preamble", "fire_observations_final", "fire_affected_items",
              "fire_loss_location", "fire_survey_location", "fire_risk_location",
              "fire_provision_amount", "policy_no", "policy_period", "md_intimated_loss",
              "date_of_survey", "fire_excess_rows" if fields.get("fire_excess_rows") else "fire_si_rows"):
        ok(_n(shown.get(k)), f"Builder shows {k}")
    editor = {k for rows in fire_field_sections().values() for k, _ in rows}
    # AFFECTED ITEMS is edited as a TABLE (affected_items_rows); fire_affected_items is
    # that table's plain text form, kept for sentences -- never a second widget
    ok((set(R.FIRE_DERIVED_KEYS) - {"fire_affected_items", "fire_related_policies"}) <= editor and "fire_affected_items" not in editor
       and "_fire_seed" in shown, "every derived value is on the editor (affected items as a table)")
    ok(shown["fire_type_of_shop"] == "Cold Storage" and "‘Cold Storage’" in shown["fire_pp_occupancy"],
       "type of shop / risk occupancy on screen")
    ok(shown["fire_pp_interest"] == "To Be Filled By User", "insurable interest placeholder on screen")

    # The Builder posts the fields back untouched: SCREEN == PDF == DOCX.
    rep = _report_from(shown, prov)
    m = R.compose_fire_ila(rep)
    ptxt, dtxt = _texts(rep, "AKG_DL_26-27_09978")
    for k in R.FIRE_DERIVED_KEYS + ("fire_loss_location", "fire_survey_location", "fire_risk_location"):
        ok(_n(m["values"].get(k)) == _n(shown.get(k)), f"report value == screen value ({k})")
        if k == "fire_affected_items":
            continue                  # the table's plain form: printed as the table below
        if k == "affected_items_rows":
            # Every source cell remains intact in the model (checked above).
            # The rendered singular count uses the corrected Fire presentation.
            parts = [("1 No." if key == "quantity" and _n(r.get(key)) in ("1 Nos", "1 Nos.")
                      else r.get(key)) for r in json.loads(shown.get(k) or "[]")
                     for key in ("item", "specification", "quantity", "condition")
                     if str(r.get(key) or "").strip()]
        else:
            parts = [x for x in re.split(r"\n\s*\n|\n?• ", shown.get(k) or "") if x.strip()]
        for part in parts:
            piece = _n(part)[:60]
            ok(piece in ptxt, f"PDF prints the screen value of {k}: {piece!r}")
            ok(piece in dtxt, f"DOCX prints the screen value of {k}: {piece!r}")
    ok("TOTAL SUM INSURED Rs. 4,80,000" in ptxt, "PDF: total sum insured row")

    # Untouched derived values follow the facts the surveyor corrected.
    v2 = R.compose_fire_ila(_report_from(dict(shown, date_of_loss="20 Aug 2026",
                                              fire_si_rows="[]", lor_date="07 Aug 2026"), prov))["values"]
    ok("20-08-2026" in v2["fire_pp_validity"] and "03-08-2026" not in v2["fire_pp_validity"],
       "untouched validity follows a corrected date of loss")
    ok(v2["fire_total_sum_insured"] == "To Be Filled By User",
       "untouched total follows the rows (none left -> the placeholder the report prints)")
    ok(v2["fire_status"] == R.FIRE_LOR_STATUS.format(date="07-08-2026"),
       "untouched status follows the corrected LOR date (standard sentence)")
    # Edited values print verbatim, with USER provenance.
    mine = "The affected motor is individually listed in the policy annexure."
    m3 = R.compose_fire_ila(_report_from(dict(shown, fire_pp_property=mine,
                                              fire_total_sum_insured="5,00,000",
                                              fire_type_of_shop="Cold Chain Storage"), prov))
    pur3 = {x["title"]: " ".join(x["paras"]) for s in m3["sections"] if s["key"] == "purview"
            for x in s["subsections"]}
    pol3 = {r["label"]: r["value"] for s in m3["sections"] if s["key"] == "policy_particulars"
            for r in s["rows"]}
    ok(pur3["PROPERTY (ITEM COVERED)"] == mine, "an edited purview paragraph prints verbatim")
    ok(pol3["TOTAL SUM INSURED"] == "Rs. 5,00,000" and pol3["TYPE OF SHOP"] == "Cold Chain Storage",
       "edited total / type of shop print")
    # 2026-10-23: the provision is the ONE standard reserve sentence; the edited total
    # prints in TOTAL SUM INSURED (above), never repeated there
    _prov3 = [s for s in m3["sections"] if s["key"] == "provision"][0]["paras"][0]
    # 2026-11-21: the ONE standard Provision sentence, its reserve the red slot (never the
    # edited total or any other figure)
    ok(_prov3 == R.FIRE_PROVISION_TEXT.format(amount="Rs. [" + R.FIRE_USER_FILL + "]")
       and "5,00,000" not in _prov3,
       "missing reserve: the standard sentence with the red slot, no borrowed figure: %r" % _prov3)
    ok("‘Cold Chain Storage’" in pur3["RISK OCCUPANCY"], "risk occupancy follows the edited type of shop")
    srcs = {x["field"]: x["source"] for x in m3["provenance"]}
    ok(srcs.get("Purview: Property (Item Covered)") == "USER" and srcs.get("Total Sum Insured") == "USER",
       "edited values carry USER provenance")
    ok(srcs.get("Purview: Policy Validity") == "DETERMINISTIC", "untouched values keep their provenance")
    # A bullet the surveyor deleted never comes back (here: the ratings line).
    obs = [x for x in shown["fire_observations_final"].split("\n") if x.strip()]
    ok("technical rating remains subject to verification" in obs[-1], "the deterministic ratings line is on screen")
    # 2026-11-21 (D3): an edited Observations section prints AS TYPED (verbatim paragraphs)
    sec4 = [s for s in R.compose_fire_ila(_report_from(dict(
        shown, fire_observations_final="\n".join(obs[:-1])), prov))["sections"]
        if s["key"] == "observations"][0]
    ok(sec4.get("verbatim") and sec4["paras"] == ["\n".join(obs[:-1])]
       and "technical rating remains subject to verification" not in sec4["paras"][0],
       "a deleted observation bullet never comes back (the typed text prints as typed)")


def test_verification(f, p):
    """P: OCR is never authoritative against verified evidence."""
    # 1. HUMAN: the surveyor reads the document image and types the item.
    fields, prov = _fields(f, p)
    shown = R.fire_builder_fields(fields, prov)
    typed = "PUMP MOTOR (75 K.W 2980 RPM) — 1 NOS"
    m = R.compose_fire_ila(_report_from(dict(shown, fire_affected_items=typed), prov))
    S = {s["key"]: s for s in m["sections"]}
    claim = {r["label"]: r["value"] for r in S["claim_details"]["rows"]}
    ok(claim["AFFECTED ITEMS"] == typed, "the surveyor's reading prints as typed")
    ok(any("technical rating remains subject to verification" in o for o in S["observations"]["items"]),
       "client findings use a concise verification qualification")
    line = next(x["value"] for x in m["provenance"] if x["field"] == "Observations: differing ratings")
    ok("2960" not in line and "2980 RPM (" in line, "the misread of that document is dropped: %r" % line)
    # (2026-10-16, filename safety: each document by what its content is, never its file name)
    ok("2950 RPM (claim intimation)" in line and "2900 RPM (" in line
       and not any(w in line for w in ("memo", "quote", "dispatch", ".pdf")),
       "documents that genuinely disagree are still reported, each by its kind, never its file name: %r" % line)
    ok({x["field"]: x["source"] for x in m["provenance"]}.get("Affected Items") == "USER",
       "provenance: a human reading")
    # 2. DOCUMENT: the same document's DIGITAL page disproves its OCR page.
    repo, f2, p2 = _repo()
    repo["_page_kinds"] = {SHIP: {"1": "ocr", "2": "digital"}}
    f2["affected_items_specification"] = "• PUMP MOTOR (75 K.W 2960 RPM) — 1 NOS"
    p2["affected_items_specification"] = {"source": "repo:" + SHIP}
    RF.apply_verified_readings(f2, p2, RF.reconcile_facts(repo, f2, p2)["superseded"])
    RF.fill_fire_fields(repo, f2, p2)
    ok("2980 RPM" in f2["affected_items_specification"] and "2960" not in f2["affected_items_specification"],
       "the verified value replaces the OCR misread in that document's item: %r" % f2["affected_items_specification"])
    ok("OCR_VARIANT_SUPERSEDED: %s reads 2960 RPM" % SHIP in f2.get("_fact_conflicts", ""),
       "the superseded reading is kept for the surveyor")
    vals = {r["value"] for c in json.loads(f2["fire_spec_conflicts"]) for r in c["readings"]}
    ok(vals == {"2980", "2950", "2900"}, "the misread is no longer a reading: %r" % vals)
    m2 = R.compose_fire_ila(_report(f2, p2, affected_items_specification=f2["affected_items_specification"]))
    txt = json.dumps(m2["sections"], ensure_ascii=False)
    ok("2960" not in txt, "the OCR misread is printed nowhere")
    # 3. a spec from another source (the API / the surveyor) is never rewritten
    f3, p3 = {"affected_items_specification": "PUMP MOTOR 2960 RPM"}, {
        "affected_items_specification": {"source": "manual"}}
    RF.apply_verified_readings(f3, p3, [{"doc": SHIP, "unit": "RPM", "value": "2960", "verified": "2980"}])
    ok(f3["affected_items_specification"] == "PUMP MOTOR 2960 RPM", "a surveyor's own value is untouched")


def test_three_locations():
    """N: place of loss != survey location != repair location."""
    survey_at = "Central Warehouse, Yard 3, Bypass Road, Sirsa 125055"
    repo, f, p = _repo(api_loss=WORKSHOP, extra_docs={
        NOTE: _doc("GENERAL", {"location_of_loss": LOSS_AT, "place_held_at": survey_at}),
        QUOTE: _doc("GENERAL", {"repair_location": WORKSHOP}),
        # a document that gives the repairer as the "location of loss"
        "gatepass.pdf": _doc("GENERAL", {"location_of_loss": WORKSHOP})})
    RF.fill_fire_fields(repo, f, p)
    ok(f.get("fire_loss_location") == LOSS_AT, "place of loss = where the loss occurred: %r" % f.get("fire_loss_location"))
    ok(f.get("fire_survey_location") == survey_at, "survey location kept: %r" % f.get("fire_survey_location"))
    ok(f.get("fire_repair_location") == WORKSHOP, "repair location kept: %r" % f.get("fire_repair_location"))
    ok("sent for repair" in f.get("_coverage_notes", ""), "surveyor told the recorded address is the repairer")
    ok(f["location_of_loss"] == WORKSHOP, "the API value itself is never overwritten")
    S = {s["key"]: s for s in R.compose_fire_ila(_report(f, p))["sections"]}
    claim = {r["label"]: r["value"] for r in S["claim_details"]["rows"]}
    place = [x for x in S["purview"]["subsections"] if x["title"] == "PLACE (RISK LOCATION)"][0]["paras"][0]
    ok(claim["PLACE OF LOSS"] == R._fire_addr(WORKSHOP) and "Warehouse" not in claim["PLACE OF LOSS"],
       "PLACE OF LOSS prints the case record's place (API display precedence), never the survey site")
    ok("Central Warehouse" in S["preamble"]["paras"][0] and "Vega" not in S["preamble"]["paras"][0],
       "preamble retains the recorded survey site separately from the repairer")
    ok("Unit 4" in place and "requires confirmation" in place and "matches" not in place
       and "Central Warehouse" in place,
       "the documents' place of loss stated beside the case record's; the survey site named apart")
    facts = RN._fire_facts_block(f)
    ok("sent for repair (NOT the place of loss): Vega" in facts, "the narrative is told where the repair was")
    # survey at the loss site, repair elsewhere: nothing moves
    repo2, f2, p2 = _repo(api_loss=LOSS_AT, extra_docs={
        NOTE: _doc("GENERAL", {"location_of_loss": LOSS_AT, "place_held_at": LOSS_AT}),
        QUOTE: _doc("GENERAL", {"repair_location": WORKSHOP})})
    RF.fill_fire_fields(repo2, f2, p2)
    ok(not f2.get("fire_loss_location") and not f2.get("fire_survey_location")
       and f2.get("fire_repair_location") == WORKSHOP, "survey at the loss site; the repairer kept apart")


def test_extraction_and_prompts():
    q = DR._FIRE_POLICY_QUESTION.format(fn="x.pdf")
    ok('"insured_items"' in q and "INDIVIDUALLY" in q, "the one policy read asks for insured items")
    ok("nature of business" in q and '"Others"' in q, "occupancy under any label; 'Others' is not one")
    ok("insured_items" in DR._FIRE_DOC_FIELDS, "an annexure read by the menu can return insured items")
    ok(DR._ps_row_key({"identifier": "A-1", "description": "Motor", "amount": "1"})
       != DR._ps_row_key({"identifier": "A-2", "description": "Motor", "amount": "1"}),
       "two identical machines with different tags survive the window merge")
    docs = {SCHED: {"ps_skipped": "", "fields": {"risk_location": "x"}},
            LIST: {"ps_skipped": "only 1", "fields": {"insured_items": ITEMS}},
            FORM: {"ps_skipped": "only 2", "fields": {"date_of_loss": "03/08/2026"}},
            NOTE: {"ps_skipped": "", "fields": {}}}
    groups = {k: [] for k in docs}
    got = set(DR.fire_narrative_groups(groups, {NOTE: []}, docs))
    ok(got == {NOTE, FORM}, "narrative reads a POLICY-classified claim document, never the "
       "schedule or the item list: %r" % got)
    for fn in (RN._p_fire_circumstances, RN._p_fire_nature, RN._p_fire_observations,
               RN._p_fire_pp_cause):
        t = fn("FACTS", "Fire")
        ok("EVIDENCE: consider EVERY admissible supplied document" in t
           and "Pending/unverified statement pages are NOT narrative evidence" in t
           and "CONFLICTS:" in t and "PLACES:" in t,
           f"{fn.__name__}: evidence / conflict / place rules")
    ok("EVIDENCE:" not in RN._p_fire_eyewitness("F", "Fire"),
       "the eyewitness summary stays statement-only")
    ok("never a repairer's workshop" in RN._p_fire_semantic("F", "Fire"),
       "semantic premises = the insured's, not the repair site")
    f, p = test_fill.__globals__["_LAST"]
    facts = RN._fire_facts_block(dict(f, affected_items_specification="PUMP MOTOR (75 K.W 2960 RPM)"))
    ok("Place of our survey / inspection, where it differs from the place of loss: Vega" in facts,
       "facts carry the survey location apart")
    ok("Location of loss: Unit 4" in facts and facts.count("Location of loss:") == 1,
       "facts carry ONE place of loss, the resolved one")
    ok("DOCUMENTS DISAGREE on the RPM rating" in facts and "(75 K.W)" in facts,
       "facts carry the disagreement, and the spec without the disputed value")


def test_no_hardcoding():
    from backend.rag import fact_audit as FA, report_text as RT
    src = "\n".join(inspect.getsource(o) for o in (
        RF._schedule_docs, RF._fire_locations, RF._fire_covered_items, RF._fire_ident_re,
        RF.spec_conflicts, RF.scalar_conflicts, RF.reconcile_facts, RF.verified_conflicts,
        RF.fire_strip_contested, RF.fill_fire_fields,
        DR.fire_narrative_groups, R.compose_fire_ila, R.fire_builder_fields, R._fire_shop,
        R._fire_addr, R._fire_conflict_line, R.survey_date_display,
        RT.split_party, RT.merge_party, FA))
    src += RN._p_fire_semantic("F", "Fire") + "".join(DR._FIRE_DOC_FIELDS.values())
    src += RN._FIRE_EVIDENCE_RULE + DR._FIRE_POLICY_QUESTION + R.FIRE_LOR_STATUS
    for lit in ("SU-12", "SU 12", "Forging", "Raman", "Faridabad", "Sadhu", "1455", "1485",
                "Delivery Challan", "Repair Estimate", "Claim Form.pdf", "MOM.pdf", "JIR.pdf",
                "Deputation", "Siemens", "Seimens", "04118"):
        ok(lit.lower() not in src.lower(), f"no case-specific literal {lit!r} in the new code")


def test_real_case():
    """Real case 04118, offline: the stored extraction + the stored narrative,
    re-derived under the corrected rules. Skipped when the case is absent."""
    base = ROOT / "storage"
    repo_p = base / "doc_repo" / "AKG_DL_26-27_04118.json"
    meta_p = base / "uploads" / "AKG_DL_26-27_04118" / ".ingestion_meta.json"
    saved = sorted((base / "generated_reports").glob("report_AKG_DL_26-27_04118_*.json"))
    if not (repo_p.exists() and meta_p.exists() and saved):
        print("real case 04118 not present - skipped")
        return
    repo = json.load(io.open(repo_p, encoding="utf-8"))
    pf = json.load(io.open(meta_p, encoding="utf-8")).get("report_prefetch") or {}
    rep = json.load(io.open(saved[-1], encoding="utf-8"))
    raw, prov = dict(pf.get("fields") or {}), dict(pf.get("field_provenance") or {})
    RF.fill_fire_fields(repo, raw, prov)
    for k in ("fire_circumstances", "fire_eyewitness", "fire_nature_extent", "fire_observations",
              "fire_pp_cause", "fire_semantic", "about_the_insured", "fire_provision_amount"):
        if k in rep["raw_fields"]:
            raw[k] = rep["raw_fields"][k]
    rep["raw_fields"], rep["field_provenance"] = R._apply_fmt(raw), prov
    m = R.compose_fire_ila(rep)
    S = {s["key"]: s for s in m["sections"]}
    claim = {r["label"]: r["value"] for r in S["claim_details"]["rows"]}
    pol = {r["label"]: r["value"] for r in S["policy_particulars"]["rows"]}
    pur = {x["title"]: " ".join(x["paras"]) for x in S["purview"]["subsections"]}
    ok(pol["TYPE OF SHOP"] == "Forging", "04118: type of shop %r" % pol["TYPE OF SHOP"])
    ok("‘Forging’" in pur["RISK OCCUPANCY"], "04118: risk occupancy")
    ok("121005" in pur["PLACE (RISK LOCATION)"] and "Dh Room" not in pur["PLACE (RISK LOCATION)"],
       "04118: policy risk location from the schedule")
    # 2026-10-15 (Fire ILA API display precedence): the case record's loss address (here
    # the repairer's) prints in PLACE OF LOSS; the documents' place of loss (the insured
    # premises) is stated beside it in the place purview and named as a conflict
    ok("Raman" in claim["PLACE OF LOSS"],
       "04118: PLACE OF LOSS prints the case record's place of loss: %r" % claim["PLACE OF LOSS"])
    ok("84" in pur["PLACE (RISK LOCATION)"] and "requires confirmation" in pur["PLACE (RISK LOCATION)"],
       "04118: the documents' place of loss (the insured premises) stated beside it, open")
    ok("Raman" in S["preamble"]["paras"][0], "04118: survey at the repairer, named as such")
    ok("1455" not in claim["AFFECTED ITEMS"], "04118: the disputed 1455 RPM is not printed as fact")
    _rr = next((x["value"] for x in m["provenance"] if x["field"] == "Observations: differing ratings"), "")
    ok("1440 RPM" in _rr and "1400 RPM" in _rr and "1485 RPM" in _rr,
       "04118: RPM discrepancy kept with every source in the review provenance")
    ok("eyewitness" not in S, "04118: no eyewitness section")
    ok("estimated loss of Rs. 70,000" in S["insured_claim"]["paras"][0], "04118: estimated wording")
    ok(S["status"]["paras"][0] == R.FIRE_LOR_STATUS.format(date=R._FIRE_SLOT),
       "04118: no lorDate -> the standard sentence with the red date slot")
    # the Fire ILA prints the case record's survey date as it stands (CLAUDE.md 6.5): a
    # stale expectation of the earlier attribution rule, updated (it only ran on storage)
    ok(claim["DATE OF SURVEY"] == "22-09-2026", "04118: survey date as recorded: %r" % claim["DATE OF SURVEY"])

    # Common rules on the real data: the website API's insured (name + address)
    # wins over the claim form's "LTD-Unit-II" block; the Builder shows what
    # the report prints (the Total Sum Insured the frontend used to leave blank).
    api_p = base / "uploads" / "AKG_DL_26-27_04118" / "_api_fields.json"
    api = json.load(io.open(api_p, encoding="utf-8")).get("mapped_fields") or {}
    from backend.rag import report_prefetch as PF
    raw2, prov2 = dict(raw), dict(prov)
    PF._canonical_parties(raw2, prov2, api)
    ok(raw2["insured_name"] == "Sadhu Forging Ltd." and "Unit" not in raw2["insured"].split("\n")[0],
       "04118: insured legal name: %r" % raw2["insured"])
    ok(raw2["insured_address"] == "P No.84 Sector 25 Faridabad, Haryana", "04118: insured address from the API")
    shown = R.fire_builder_fields(raw2, prov2)
    ok(shown["fire_total_sum_insured"] == "Rs. 67,36,601", "04118: Builder shows the Total Sum Insured: %r"
       % shown["fire_total_sum_insured"])
    ok(shown["fire_type_of_shop"] == "Forging" and "‘Forging’" in shown["fire_pp_occupancy"],
       "04118: Builder shows type of shop / risk occupancy")
    rep2 = dict(rep, raw_fields=R._apply_fmt(dict(shown)), field_provenance=prov2)
    m2 = R.compose_fire_ila(rep2)
    ok(m2["page1"]["box"][0][1] == "M/s. Sadhu Forging Ltd.",   # the Insured keeps M/s. (house style)
       "04118: page-1 insured name: %r" % m2["page1"]["box"][0][1])
    ok(all(_n(m2["values"][k]) == _n(shown[k]) for k in R.FIRE_DERIVED_KEYS),
       "04118: every Builder value is the value the report prints")


if __name__ == "__main__":
    f, p = test_fill()
    test_fill.__globals__["_LAST"] = (f, p)
    test_compose_and_render(f, p)
    test_builder_canonical(f, p)
    test_verification(f, p)
    test_three_locations()
    test_extraction_and_prompts()
    test_no_hardcoding()
    test_real_case()
    ok(CALLS == {"net": 0, "provider": 0}, "zero network / provider calls: %r" % CALLS)
    print(f"Fire ILA corrections: {CHECKS} checks, {len(FAILS)} failed")
    print(f"network calls: {CALLS['net']}  provider calls: {CALLS['provider']}")
    sys.exit(1 if FAILS else 0)
