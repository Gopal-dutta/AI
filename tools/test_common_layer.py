"""Common-layer correction pass -- offline regression suite (both departments).

Covers the rules that are COMMON to Fire and Engineering:
  * insured / insurer legal name ends at its legal form; the website API's name
    wins; its address wins; the loss address is never the insured's address
  * the Date of Survey prints with the fixed attribution, once, only on a date
  * ISO dates parse as ISO
  * cross-document reconciliation: ratings, dates, policy numbers reported with
    every source; an OCR reading the same document's digital text disproves is
    superseded; OCR never outranks OCR
  * the material-fact completeness audit (mapped / unresolved / not applicable
    / unaccounted), department-aware
  * case-scoped invalidation (tools/rebuild_case.py): CASE-A untouched when
    CASE-B is invalidated; sources untouched; dry run changes nothing
  * an Engineering value chain: source -> canonical fields -> PDF -> DOCX

Synthetic, generic data (no real case, insured, insurer, address or amount).
Zero network and zero provider calls: the socket layer and every provider entry
point are poisoned at import.

    venv\\Scripts\\python.exe tools\\test_common_layer.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import glob
import hashlib
import importlib.util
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
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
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

# Every storage path the suite touches is a temp folder; .env must not reclaim
# them on a later load (it loads with override=True).
_TMP = Path(tempfile.mkdtemp(prefix="common_layer_"))
for _k, _sub in (("REPORTS_DIR", "reports"), ("UPLOAD_DIR", "uploads"),
                 ("DOC_REPO_DIR", "doc_repo"), ("FIELD_CACHE_DIR", "field_cache"),
                 ("OCR_CACHE_DIR", "ocr_cache")):
    os.environ[_k] = str(_TMP / _sub)
import backend.env_loader as _EL  # noqa: E402
_EL.load_project_env = lambda *a, **k: None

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

from backend.rag import repo_fill as RF  # noqa: E402
from backend.rag import fact_audit as FA  # noqa: E402
from backend.rag import report_prefetch as PF  # noqa: E402
from backend.rag.report_text import canonical_party, merge_party, split_party  # noqa: E402
from backend.api import report as R  # noqa: E402
from backend.api import case_api as CA  # noqa: E402

CHECKS = 0
FAILS = []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


SUFFIX = "(As per Instruction received by the Insured Representative)"


def _repo(docs, bundle="", kinds=None):
    by_field = {}
    for fn, d in docs.items():
        for k, v in (d.get("fields") or {}).items():
            by_field.setdefault(k, []).append({"value": v, "source": fn, "pages": "1",
                                               "doc_type": d.get("doc_type", "GENERAL")})
    return {"documents": docs, "by_field": by_field, "_cache_bundle": bundle,
            "_page_kinds": kinds or {}}


# ── E. insured / insurer names ───────────────────────────────────────────────
def t_party():
    for suffix in ("Ltd.", "Ltd", "Limited", "Pvt. Ltd.", "Pvt Ltd", "Private Limited",
                   "LLP", "Limited Liability Partnership", "Inc.", "Corporation"):
        v = f"Kestrel Forgings {suffix} Unit-II, Plot 7, Sector 9, Road 4, Village Alpha"
        name, addr = split_party(v)
        ok(name == f"Kestrel Forgings {suffix}".rstrip(),
           f"legal name ends at '{suffix}': {name!r}")
        for word in ("Unit", "Plot", "Sector", "Road", "Village"):
            ok(word not in name and word in addr, f"'{word}' never joins the name ({suffix})")
        ok(split_party(canonical_party(v)) == (name, addr), f"idempotent ({suffix})")
    ok(split_party("M/s. KESTREL FORGINGS LTD-Unit-II\nPlot 7, Sector 9\nExample City")
       == ("M/s. KESTREL FORGINGS LTD", "Unit-II, Plot 7, Sector 9\nExample City"),
       "a unit glued to the legal form moves to the head of the address")
    ok(split_party("Kestrel Forgings Ltd (Unit-II)\nPlot 7") == ("Kestrel Forgings Ltd",
                                                                "Unit-II, Plot 7"),
       "a bracketed unit moves too, brackets dropped")
    ok(split_party("Kestrel Forgings Ltd. P No.7 Sector 9 Example City, State")
       == ("Kestrel Forgings Ltd.", "P No.7 Sector 9 Example City, State"),
       "combined single-line value: name / address split")
    ok(split_party("Kestrel Forgings Ltd. Plot 7\nPlot 7, Sector 9")[1] == "Plot 7, Sector 9",
       "a tail the address already carries is not duplicated")
    ok(split_party("Example General Insurance Co. Ltd. Tower 2, Sample Road")
       == ("Example General Insurance Co. Ltd.", "Tower 2, Sample Road"), "insurer split")
    ok(split_party("M/s Demo Garments Showroom\nShop 4") == ("M/s Demo Garments Showroom", "Shop 4"),
       "a name with no legal form is never cut")
    ok(split_party("Limited Edition Apparel Pvt. Ltd., Unit 3") ==
       ("Limited Edition Apparel Pvt. Ltd.", "Unit 3"), "the LAST legal form ends the name")
    ok(merge_party("Kestrel Forgings Ltd.\nP No.7 Sector 9", "KESTREL FORGINGS LTD-Unit-II\nPlot 7")
       == "Kestrel Forgings Ltd.\nP No.7 Sector 9", "API name + API address win outright")
    ok(merge_party("Kestrel Forgings Ltd.", "KESTREL FORGINGS LTD-Unit-II\nPlot 7")
       == "Kestrel Forgings Ltd.\nUnit-II, Plot 7", "API name + the document's address")

    # API mapping (case_api)
    m = CA._map_api_to_report_fields({"insuredName": "Kestrel Forgings Ltd. Plot 7, Sector 9"}, {})
    ok(m["insured"] == "Kestrel Forgings Ltd.\nPlot 7, Sector 9", "combined insuredName split: %r" % m["insured"])
    m = CA._map_api_to_report_fields({"insuredName": "Kestrel Forgings Ltd.",
                                      "insuredAddress": "P No.7 Sector 9, Example City"}, {})
    ok(m["insured"] == "Kestrel Forgings Ltd.\nP No.7 Sector 9, Example City", "insuredName + insuredAddress")
    m = CA._map_api_to_report_fields({"insuredName": "Kestrel Forgings Ltd.",
                                      "lossAddress": "Vega Rewinding Works, Canal Road"}, {})
    ok(m["insured"] == "Kestrel Forgings Ltd." and "Vega" not in m["insured"],
       "the loss address is NEVER the insured's address")
    m = CA._map_api_to_report_fields({"insurerName": "EXG/Example General Insurance Company "
                                                     "Limited Sector 5 Branch"}, {})
    ok(m["insurer"] == "Example General Insurance Company Limited", "insurer name ends at its legal form")

    # repo filler: API precedence (the root cause of a document "X LTD-Unit-II")
    repo = _repo({"claim.pdf": {"doc_type": "POLICY",
                                "fields": {"insured": "KESTREL FORGINGS LTD-Unit-II\nPlot 7, Sector 9"}}})
    for api, want in (("Kestrel Forgings Ltd.\nP No.7 Sector 9", "Kestrel Forgings Ltd.\nP No.7 Sector 9"),
                      ("Kestrel Forgings Ltd.", "Kestrel Forgings Ltd.\nUnit-II, Plot 7, Sector 9")):
        f, p = {"insured": api}, {"insured": {"source": "website_api"}}
        RF.fill_exact_fields(repo, f, p, override_keys={"insured"})
        ok(f["insured"] == want, "repo filler keeps the API name: %r" % f["insured"])
    f, p = {}, {}
    RF.fill_exact_fields(repo, f, p, override_keys={"insured"})
    ok(f.get("insured") == "KESTREL FORGINGS LTD\nUnit-II, Plot 7, Sector 9",
       "no API: the document value, name cut at its legal form: %r" % f.get("insured"))

    # end-of-prefetch choke point
    f = {"insured": "M/s. KESTREL FORGINGS LTD-Unit-II\nPlot 7", "insurer": "Example Gen Ins Co. Ltd.\nTower 2"}
    p = {}
    PF._canonical_parties(f, p, {"insured": "Kestrel Forgings Ltd.\nP No.7 Sector 9"})
    ok(f["insured"] == "M/s. Kestrel Forgings Ltd.\nP No.7 Sector 9", "choke point: API name+address")
    ok(f["insured_name"] == "Kestrel Forgings Ltd." and f["insured_address"] == "P No.7 Sector 9",
       "split keys written, name without the M/s. prefix")
    ok(f["insurer_name"] == "Example Gen Ins Co. Ltd." and f["insurer_address"] == "Tower 2",
       "insurer split keys")
    ok(p["insured"]["source"] == "website_api", "provenance stays the API")


# ── F. Date of Survey attribution ────────────────────────────────────────────
def t_survey_suffix():
    d = R.survey_date_display
    ok(d("22-09-2026") == "22-09-2026 " + SUFFIX, "valid date gets the attribution")
    ok(d("2026-09-22") == "22-09-2026 " + SUFFIX, "ISO input: printed dd-mm-yyyy, not 22-09-2026 misread")
    ok(d(d("22-09-2026")) == "22-09-2026 " + SUFFIX, "never doubled")
    ok(d("22-09-2026 (As per Instruction recieved by the Insured Representative)")
       == "22-09-2026 " + SUFFIX, "the misspelling is corrected, never kept")
    for v in ("", "To be filled by user", "To Be Filled By User", "Awaited", "N.A."):
        ok(d(v) == v, f"no attribution on {v!r}")
    ok("recieved" not in SUFFIX.lower() and "received" in SUFFIX, "exact spelling")
    import datetime as _dt
    ok(R._parse_dmy("2026-09-22") == _dt.date(2026, 9, 22), "ISO date parses as ISO")
    ok(R._parse_dmy("22/09/26") == _dt.date(2026, 9, 22), "dd/mm/yy still parses")


# ── D. cross-document reconciliation + OCR verification ─────────────────────
def t_reconcile():
    ship, memo = "shipment.pdf", "memo.pdf"
    docs = {ship: {"doc_type": "GENERAL", "fields": {"item_quantities": [
        {"item": "PUMP MOTOR", "specification": "75 KW 2960 RPM"}]}},
            memo: {"doc_type": "INTIMATION", "fields": {"affected_item_name": "pump motor 75 kW, 2980 RPM"}}}
    bundle = (f"===== DOCUMENT: {ship} (TYPE: GENERAL) =====\n[p1]\nDESPATCH PUMP MOTOR 75 KW 2960 RPM\n"
              f"[p2]\nE-WAY BILL PUMP MOTOR 75 KW 2980 RPM\n")
    # 1. the 2980 reading sits on a DIGITAL page, 2960 on an OCR page -> 2960 superseded
    sc = RF.spec_conflicts(_repo(docs, bundle, {ship: {"1": "ocr", "2": "digital"}}))
    ok(not sc["conflicts"], "a reading the document's own digital text disproves is not a conflict: %r" % sc)
    ok(sc["superseded"] == [{"doc": ship, "unit": "RPM", "value": "2960", "verified": "2980"}],
       "the OCR misread is kept for the surveyor: %r" % sc["superseded"])
    # 2. both OCR -> disputed, every value with its source
    sc = RF.spec_conflicts(_repo(docs, bundle, {ship: {"1": "ocr", "2": "ocr"}}))
    vals = {r["value"] for c in sc["conflicts"] for r in c["readings"]}
    ok(vals == {"2960", "2980"} and not sc["superseded"], "OCR never outranks OCR: %r" % vals)
    # 3. no page kinds at all (older repo) -> disputed
    sc = RF.spec_conflicts(_repo(docs, bundle))
    ok(sc["conflicts"], "unknown read method: the dispute stands")

    # identity facts
    rp = _repo({"a.pdf": {"doc_type": "JIR", "fields": {"date_of_loss": "03/08/2026", "policy_no": "55-1234"}},
                "b.pdf": {"doc_type": "POLICY", "fields": {"date_of_loss": "3 Aug 2026",
                                                           "policy_no": "55-1234_R_1"}}})
    ok(RF.scalar_conflicts(rp, {}, {}) == [], "same date / renewal-suffixed policy: no conflict")
    rp = _repo({"a.pdf": {"doc_type": "JIR", "fields": {"date_of_loss": "03/08/2026"}},
                "b.pdf": {"doc_type": "STATEMENT", "fields": {"date_of_loss": "04-08-2026"}}})
    n = RF.scalar_conflicts(rp, {"policy_no": "55-9999", "date_of_loss": "03-08-2026"},
                            {"date_of_loss": {"source": "website_api"}})
    ok(len(n) == 1 and "03-08-2026 (a.pdf, website API)" in n[0] and "04-08-2026 (b.pdf)" in n[0],
       "date of loss stated differently: both reported with sources: %r" % n)

    # Engineering profile: the common note, never in the narrative's amount line
    rep = _repo(docs, bundle, {ship: {"1": "ocr", "2": "ocr"}})
    f, p = {}, {}
    RF.fill_exact_fields(rep, f, p)
    ok("SPEC_CONFLICT: RPM" in f.get("_fact_conflicts", ""), "Engineering gets the common reconciliation")
    ok("RPM" not in f.get("_amount_discrepancies", ""), "a rating is not an amount discrepancy")
    from backend.rag.repo_narrative import _facts_block
    ok("2960" not in _facts_block(f), "the Engineering narrative is not fed the rating conflict")
    RF.fill_exact_fields(rep, f, p)
    ok(f["_fact_conflicts"].count("SPEC_CONFLICT") == 1, "idempotent")


# ── C/T. material-fact completeness audit ────────────────────────────────────
def t_audit():
    docs = {
        "jir.pdf": {"doc_type": "JIR", "fields": {"date_of_loss": "03/08/2026", "held_in_presence_of": "Works Manager",
                                                  "statement_summary": ["smoke seen"], "akg_ref": "X/1"},
                    "field_pages": {"date_of_loss": "1-2"}},
        "stock.pdf": {"doc_type": "GENERAL", "fields": {"stock_total_value": "500000",
                                                        "project_capacity": "40 MW"}},
        "orphan.pdf": {"doc_type": "GENERAL", "fields": {"key_values": {"Schedule item": "Sl. 4"}}},
        "quote.pdf": {"doc_type": "GENERAL", "fields": {"item_quantities": [
            {"item": "motor", "specification": "90 KW 1440 RPM"}]}},
    }
    bundle = ("===== DOCUMENT: jir.pdf (TYPE: JIR) =====\n[p1]\nx\n"
              "===== DOCUMENT: quote.pdf (TYPE: GENERAL) =====\n[p1]\ny\n")
    repo = _repo(docs, bundle)
    fields = {"date_of_loss": "03-08-2026", "held_in_presence_of": "", "fire_stock_total": "5,00,000",
              "_fact_conflicts": "SPEC_CONFLICT: RPM stated as 1440 (quote.pdf) / 1480 (memo.pdf)",
              "fire_si_rows": json.dumps([{"description": "Plant", "amount": "100"}]),
              "_fire_candidates": json.dumps([{"name": "Excess A", "list": "excess",
                                               "reason": "not applicable to this loss"}])}
    from backend.rag.report_schema import get_schema
    fire = FA.audit_facts(repo, fields, {}, "Fire", [x.key for x in get_schema("Fire", "ILA", "Fire")])
    eng = FA.audit_facts(repo, fields, {}, "Engineering",
                         [x.key for x in get_schema("Engineering", "ILA", "Solar")])
    # five states: narrative evidence whose report narrative is not written yet AWAITS it
    ok(fire["counts"]["mapped"] + fire["counts"]["unresolved"] + fire["counts"]["not_applicable"]
       + fire["counts"]["unaccounted"] + fire["counts"]["awaiting_owner_stage"] == fire["material_facts"],
       "every material fact has ONE state")
    ok(any(u["key"] == "statement_summary" and u["doc"] == "jir.pdf" for u in fire["awaiting_owner_stage"]),
       "narrative evidence in the bundle AWAITS the on-demand report narrative (never a free pass)")
    ok("akg_ref" not in json.dumps(fire), "bookkeeping is not a material fact")
    ok("date_of_loss" in fire["mapped"], "a fact that reached its field is mapped")
    ok(any(u["key"] == "item_quantities" and u["doc"] == "quote.pdf" for u in fire["unresolved"]),
       "a fact in a reported conflict is unresolved")
    ok(any(u["key"] == "held_in_presence_of" for u in fire["unaccounted"]),
       "a fact whose report field is empty is UNACCOUNTED")
    ok(any(u["doc"] == "orphan.pdf" and u["key"] == "key_values" for u in fire["unaccounted"]),
       "narrative evidence of a document outside the narrative bundle is UNACCOUNTED")
    ok("stock_total_value" in fire["mapped"], "Fire: the stock figure is a Fire field")
    ok(any(u["key"] == "stock_total_value" for u in eng["not_applicable"]),
       "Engineering: the same stock figure is not applicable (department-aware)")
    ok(any(u["key"] == "project_capacity" for u in fire["not_applicable"]),
       "Fire: an Engineering project capacity is not applicable")
    ok(fire["policy_rows"] == {"selected": 1, "excluded": 1, "excluded_detail": [
        {"name": "Excess A", "list": "excess", "reason": "not applicable to this loss"}]},
       "policy rows selected / held back with the reason: %r" % fire["policy_rows"])
    ok(fire["documents_processed"] == 4 and fire["pages_processed"] >= 2, "documents / pages counted")
    notes = FA.unaccounted_notes(fire)
    ok(notes and all(n.startswith("MATERIAL_FACT_UNACCOUNTED:") and ";" not in n for n in notes),
       "surveyor notes, one per unaccounted fact, panel-safe")


# ── V. case-scoped invalidation ──────────────────────────────────────────────
def _hashes(root: Path):
    return {str(p.relative_to(root)): hashlib.md5(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


def t_rebuild_isolation():
    from backend.rag.ingestion import sanitize_id
    from backend.ocr.engine import _cache_path
    spec = importlib.util.spec_from_file_location("rebuild_case", ROOT / "tools" / "rebuild_case.py")
    RC = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(RC)
    up = Path(os.environ["UPLOAD_DIR"])
    cases = {"CASE/A-1": b"alpha-only", "CASE/B-2": b"bravo-only"}
    for case, unique in cases.items():
        d = up / sanitize_id(case)
        (d / "reports").mkdir(parents=True, exist_ok=True)
        (d / "doc1.pdf").write_bytes(unique)
        (d / "shared.pdf").write_bytes(b"identical-in-both-cases")
        (d / "_api_fields.json").write_text("{}", encoding="utf-8")
        (d / "reports" / "ILA.json").write_text('{"fields": {}}', encoding="utf-8")
        blob = {"status": "ready", "department": "Fire", "fields": {"ref_no": case, "x": "1"}}
        (d / ".ingestion_meta.json").write_text(json.dumps(
            {"files": {"doc1.pdf": {}}, "report_prefetch": blob,
             "report_prefetches": {"fire": blob, "engineering": dict(blob, department="Engineering")}}),
            encoding="utf-8")
        Path(os.environ["DOC_REPO_DIR"]).mkdir(parents=True, exist_ok=True)
        (Path(os.environ["DOC_REPO_DIR"]) / (sanitize_id(case) + ".json")).write_text("{}", encoding="utf-8")
        Path(os.environ["FIELD_CACHE_DIR"]).mkdir(parents=True, exist_ok=True)
        (Path(os.environ["FIELD_CACHE_DIR"]) / (sanitize_id(case) + ".json")).write_text(
            json.dumps({"common_fields": {"insured": "x"}}), encoding="utf-8")
        for f in ("doc1.pdf", "shared.pdf"):
            cp = Path(_cache_path(str(d / f)))
            cp.parent.mkdir(parents=True, exist_ok=True)
            cp.write_text('{"pages": []}', encoding="utf-8")
    a_dir = up / sanitize_id("CASE/A-1")
    b_dir = up / sanitize_id("CASE/B-2")
    a_ocr = Path(_cache_path(str(a_dir / "doc1.pdf")))
    b_ocr = Path(_cache_path(str(b_dir / "doc1.pdf")))
    shared = Path(_cache_path(str(b_dir / "shared.pdf")))

    before = _hashes(_TMP)
    RC.invalidate("CASE/B-2", apply=False, clean=True)
    ok(_hashes(_TMP) == before, "dry run changes nothing")

    a_before = {k: v for k, v in before.items()
                if sanitize_id("CASE/A-1") in k or k.endswith(a_ocr.name)}
    RC.invalidate("CASE/B-2", apply=True, clean=True)
    after = _hashes(_TMP)
    ok(all(after.get(k) == v for k, v in a_before.items()), "CASE-A byte-identical after CASE-B clean")
    ok(a_ocr.exists() and shared.exists(), "CASE-A's OCR entry and the SHARED entry are kept")
    ok(not b_ocr.exists() and (b_ocr.parent / "_pre_rebuild" / sanitize_id("CASE/B-2") / b_ocr.name).exists(),
       "CASE-B's own OCR entry is moved aside, not deleted")
    ok((b_dir / "doc1.pdf").read_bytes() == b"bravo-only" and (b_dir / "shared.pdf").exists()
       and (b_dir / "_api_fields.json").exists(), "CASE-B source documents untouched")
    meta = json.loads((b_dir / ".ingestion_meta.json").read_text(encoding="utf-8"))
    ok("report_prefetch" not in meta and "report_prefetches" not in meta and "files" in meta,
       "every prefetch slot (legacy AND per-department) dropped; file index kept")
    ok((b_dir / ".ingestion_meta.json.pre_rebuild").exists(), "the dropped slots are kept aside")
    ok(not (Path(os.environ["DOC_REPO_DIR"]) / (sanitize_id("CASE/B-2") + ".json")).exists()
       and (Path(os.environ["DOC_REPO_DIR"]) / (sanitize_id("CASE/B-2") + ".json.pre_rebuild")).exists(),
       "extraction moved aside")
    ok((b_dir / "reports.pre_rebuild" / "ILA.json").exists() and not (b_dir / "reports").exists(),
       "saved report assets moved aside")
    ok(json.loads((a_dir / ".ingestion_meta.json").read_text(encoding="utf-8")).get("report_prefetches"),
       "CASE-A prefetch slots untouched")

    # the default (non-clean) apply drops the per-department slots too
    meta_a = json.loads((a_dir / ".ingestion_meta.json").read_text(encoding="utf-8"))
    RC.invalidate("CASE/A-1", apply=True)
    meta_a2 = json.loads((a_dir / ".ingestion_meta.json").read_text(encoding="utf-8"))
    ok(meta_a.get("report_prefetches") and "report_prefetches" not in meta_a2,
       "plain --apply drops report_prefetches[<department>] (it used to leave them live)")
    ok((a_dir / "doc1.pdf").read_bytes() == b"alpha-only" and a_ocr.exists(),
       "plain --apply never touches sources or the OCR cache")


# ── AC. Engineering value chain: source -> canonical -> PDF -> DOCX ─────────
def t_engineering_chain():
    import fitz
    from docx import Document
    api = CA._map_api_to_report_fields({
        "insuredName": "Kestrel Forgings Ltd.", "insuredAddress": "P No.7 Sector 9, Example City",
        "insurerName": "Example General Insurance Company Limited", "policyNo": "EX-55-1234",
        "policyFrom": "01 Apr 2026", "policyTo": "31 Mar 2027", "dateLoss": "03 Aug 2026",
        "surveyDate": "2026-08-05", "estimatedLoss": "41000",
        "lossAddress": "Unit 4, Industrial Estate, Example City 000000"}, {})
    repo = _repo({"claim.pdf": {"doc_type": "POLICY", "fields": {
        "insured": "KESTREL FORGINGS LTD-Unit-II\nPlot 7, Sector 9",
        "insurer": "Example General Insurance Co. Ltd.\nTower 2, Sample Road, Example City"}},
        "jir.pdf": {"doc_type": "JIR", "fields": {"place_held_at": "Unit 4, Industrial Estate"}}})
    fields = {k: v for k, v in api.items() if not k.startswith("_")}
    prov = {k: {"source": "website_api"} for k in fields}
    RF.fill_exact_fields(repo, fields, prov)
    PF._restore_api_authoritative(fields, prov, api)
    PF._canonical_parties(fields, prov, api)
    ok(fields["insured"] == "M/s. Kestrel Forgings Ltd.\nP No.7 Sector 9, Example City",
       "canonical insured = API name + API address: %r" % fields["insured"])
    ok(fields["insurer"].split("\n")[0] == "M/s. Example General Insurance Company Limited"
       and "Tower 2" in fields["insurer"], "canonical insurer = API name + document address")
    fields["si_ai_rows"] = json.dumps([{"sl_no": "1", "description": "Plant and Machinery",
                                        "amount": "480000", "level": 1, "section": "SECTION I",
                                        "value_kind": "main_si", "applies_to_loss": True,
                                        "relevance": "the affected machinery"}])
    fields["policy_excess"] = "5% of the claim amount subject to a minimum of Rs. 10,000"
    # API / frontend: the prefetch endpoint hands the Builder these fields
    shown = R._with_regarding_full(dict(fields))
    for k in ("insured", "insurer", "policy_no", "date_of_survey", "date_of_loss",
              "location_of_loss", "md_intimated_loss", "si_ai_rows", "policy_excess"):
        ok(shown.get(k) == fields.get(k), f"Builder receives the canonical {k}")
    rep = {"report_type": "ILA", "sub_type": "Solar", "department": "Engineering",
           "raw_fields": R._apply_fmt(dict(shown)), "sections": {}, "generated_at": "06-08-2026"}
    pdf = R._render_pdf(rep, "EX_CHAIN_0001")
    dcx = R._render_docx(rep, "EX_CHAIN_0001")
    ptxt = re.sub(r"\s+", " ", "".join(p.get_text() for p in fitz.open(pdf)))
    d = Document(dcx)

    def _cells(ts):
        out = []
        for t in ts:
            for row in t.rows:
                for c in row.cells:
                    out.append(c.text)
                    out += _cells(c.tables)
        return out
    dtxt = re.sub(r"\s+", " ", "\n".join([p.text for p in d.paragraphs] + _cells(d.tables)))
    for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
        ok("Kestrel Forgings Ltd." in txt and "Unit-II" not in txt, f"{name}: insured legal name, no unit")
        ok("P No.7 Sector 9" in txt, f"{name}: insured address from the API")
        ok(txt.count("05-08-2026 " + SUFFIX) == 1, f"{name}: Date of Survey with the attribution, once")
        ok("recieved" not in txt.lower(), f"{name}: never the misspelling")
        ok("EX-55-1234" in txt and "03-08-2026" in txt, f"{name}: policy no + date of loss")
        ok("Unit 4, Industrial Estate" in txt, f"{name}: location of loss")
        ok("Plant and Machinery" in txt and "4,80,000" in txt, f"{name}: applicable Sum Insured row")
        ok("minimum of Rs. 10,000" in txt, f"{name}: applicable excess")
        ok("Rs. 41,000" in txt, f"{name}: claim amount (estimatedLoss)")
        ok("Fire" not in re.findall(r"TYPE OF SHOP|Type of Shop", txt) and "TYPE OF SHOP" not in txt,
           f"{name}: no Fire field in an Engineering report")


def t_department_separation():
    from views.report.schema import field_sections, fire_field_sections
    fire_keys = {k for rows in fire_field_sections().values() for k, _ in rows}
    eng_keys = {k for rows in field_sections("ILA", "Solar").values() for k, _ in rows}
    ok(not {k for k in fire_keys if k.startswith("pp_")} and "preamble" not in fire_keys
       and "status" not in fire_keys and "insured_claim" not in fire_keys,
       "the Fire editor edits no Engineering key")
    ok(not {k for k in eng_keys if k.startswith("fire_")}, "the Engineering editor shows no Fire key")
    # AFFECTED ITEMS is edited as a table (affected_items_rows); its plain text form
    # fire_affected_items is derived for sentences, never a second widget
    ok((set(R.FIRE_DERIVED_KEYS) - {"fire_affected_items", "fire_related_policies"}) <= fire_keys
       and "fire_affected_items" not in fire_keys, "every Fire derived value is on the Fire editor")


if __name__ == "__main__":
    for t in (t_party, t_survey_suffix, t_reconcile, t_audit, t_rebuild_isolation,
              t_engineering_chain, t_department_separation):
        try:
            t()
        except Exception as e:
            import traceback
            traceback.print_exc()
            ok(False, f"{t.__name__} crashed: {e}")
    ok(CALLS == {"net": 0, "provider": 0}, "zero network / provider calls: %r" % CALLS)
    print(f"Common layer: {CHECKS} checks, {len(FAILS)} failed")
    print(f"network calls: {CALLS['net']}  provider calls: {CALLS['provider']}")
    sys.exit(1 if FAILS else 0)
