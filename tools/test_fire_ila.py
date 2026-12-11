"""Fire ILA offline verification suite.

Synthetic only. No real API, provider, OCR, embedding, web, or socket call is
allowed. The provider replies come from tools/_fire_fixture.py, while the repo
builder, exact filler, relevance selection, narrative prompts, report composer
and both renderers are the real application code.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import traceback
import urllib.request
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "frontend") not in sys.path:
    sys.path.insert(0, str(ROOT / "frontend"))

from tools._fire_fixture import (  # noqa: E402
    FIRE_API_SUMMARY, FIRE_CASE, FIRE_DOCUMENTS,
    FIRE_FLAT_ANSWERS, FIRE_NARRATIVE_ANSWERS, FIRE_POLICY_ANSWER,
    FIRE_RELEVANCE, POLICY_FILE, POLICY_RAW_MARKER,
)


OUT_DIR = ROOT / "storage" / "fire_ila_demo"
REPORTS_DIR = OUT_DIR / "reports"
DOC_REPO_DIR = OUT_DIR / "doc_repo"

COUNTS = {"real_api": 0, "real_provider": 0, "web": 0, "stub_provider": 0,
          "policy_marker_calls": 0, "web_events": []}
CHECKS = 0


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    assert cond, msg


def _forbid_network():
    def boom(*a, **k):
        COUNTS["web"] += 1
        if len(COUNTS["web_events"]) < 3:
            COUNTS["web_events"].append("".join(traceback.format_stack(limit=24)))
        raise RuntimeError("network/web call attempted during Fire offline test")

    def provider_boom(*a, **k):
        COUNTS["real_provider"] += 1
        raise RuntimeError("real provider call attempted during Fire offline test")

    # The socket layer is the floor: every HTTP client (requests, httpx, the
    # OpenAI / Anthropic SDKs, qdrant, urllib) ends in one of these.
    import socket
    socket.socket.connect = boom
    socket.socket.connect_ex = boom
    socket.create_connection = boom
    urllib.request.urlopen = boom
    os.environ["INSURED_BUSINESS_WEB_LOOKUP"] = "false"

    try:
        import backend.ocr.sarvam_ocr as SO
        SO.sarvam_ocr_pdf = provider_boom
        SO.sarvam_prepass = provider_boom
        SO.sarvam_ocr_image_bytes = provider_boom
    except Exception:
        pass

    try:
        import requests
        requests.sessions.Session.request = boom
        requests.request = boom
        requests.get = boom
        requests.post = boom
        requests.delete = boom
    except Exception:
        pass

    try:
        import httpx
        httpx.request = boom
        httpx.get = boom
        httpx.post = boom
        httpx.Client.send = boom
        httpx.AsyncClient.send = boom
        httpx.HTTPTransport.handle_request = boom
        httpx.AsyncHTTPTransport.handle_async_request = boom
    except Exception:
        pass

    def api_boom(*a, **k):
        COUNTS["real_api"] += 1
        raise RuntimeError("real AKG website API call attempted during Fire offline test")

    try:
        import backend.api.case_api as CA
        CA._fetch_all_cases = api_boom
        CA._fetch_case_summary = api_boom
    except Exception:
        pass

    try:
        import backend.rag.business_lookup as BL
        BL._web_lookup = boom
        BL.lookup_insured_business.cache_clear()
    except Exception:
        pass

    try:
        import backend.llm.router as LR
        LR._cloud_complete = provider_boom
        LR._openai_complete = provider_boom
        LR._claude_complete = provider_boom
    except Exception:
        pass

    try:
        import backend.rag.embedding_factory as EF
        EF._OpenAIEmbedding._call = provider_boom
    except Exception:
        pass


class FireStubRouter:
    """Provider-output stub. It records prompts and fails policy rereads."""

    def __init__(self):
        self.calls = []

    def complete(self, prompt, task="deep", max_tokens=2048, system=""):
        return self.cached_complete(prompt, "", task, max_tokens, system)

    def cached_complete(self, prompt, cache_context="", task="deep",
                        max_tokens=2048, system=""):
        COUNTS["stub_provider"] += 1
        prompt = str(prompt or "")
        cache_context = str(cache_context or "")
        combined = cache_context + "\n" + prompt
        marker_seen = POLICY_RAW_MARKER in combined
        if marker_seen:
            COUNTS["policy_marker_calls"] += 1
            if "FIRE / property Immediate Loss Advice needs" not in prompt:
                raise AssertionError("raw Fire policy marker was sent after policy extraction")
        self.calls.append({"task": task, "prompt": prompt,
                           "cache_context": cache_context,
                           "marker": marker_seen})

        if "FIRE / property Immediate Loss Advice needs" in prompt:
            return json.dumps(FIRE_POLICY_ANSWER, ensure_ascii=False)

        if "===== POLICY ROWS (id :: label) =====" in prompt:
            rows = []
            listing = prompt.split("===== POLICY ROWS (id :: label) =====", 1)[1]
            for line in listing.splitlines():
                if "::" not in line:
                    continue
                rid, label = [p.strip() for p in line.split("::", 1)]
                verdict = None
                for needle, applies, reason in FIRE_RELEVANCE:
                    if needle.lower() in label.lower():
                        verdict = {"id": rid, "applies_to_loss": applies,
                                   "relevance": reason}
                        break
                if verdict is None:
                    verdict = {"id": rid, "applies_to_loss": False,
                               "relevance": "not applicable to this fire loss"}
                rows.append(verdict)
            return json.dumps({"rows": rows}, ensure_ascii=False)

        if "Split the text into SEGMENTS" in prompt:
            # 2026-10-14 (statement contract fire-stmt-2): the statement is read from the
            # statement document's OWN pages, segmented -- never a narrative prompt
            doc = re.search(r"(?m)^DOCUMENT: (.+)$", prompt).group(1).strip()
            pages = re.findall(r"(?ms)^\[PAGE (\d+)\]\n(.*?)(?=^\[PAGE \d+\]|\n\nReturn ONLY|\Z)", prompt)
            if doc != "Statement of Insured.txt" or not pages:
                return json.dumps({"found": False})
            segs = []
            for pg, txt in pages:
                lines = [ln.strip() for ln in txt.strip().split("\n") if ln.strip()]
                segs += [{"page": int(pg), "kind": "heading", "original": lines[0], "english": lines[0]},
                         {"page": int(pg), "kind": "date", "original": lines[1], "english": lines[1]},
                         {"page": int(pg), "kind": "body", "original": " ".join(lines[2:]),
                          "english": " ".join(lines[2:])}]
            return json.dumps({"found": True, "statements": [{
                "maker_name": "", "maker_role": "Proprietor", "statement_date": "10/09/2026",
                "source_language": "English", "segments": segs}], "pages_without_statement_text": []})

        is_narrative = "VERIFIED FACTS:" in prompt
        if is_narrative and "Write 'About the Insured'" in prompt:
            return FIRE_NARRATIVE_ANSWERS["about_the_insured"]
        if is_narrative and "CIRCUMSTANCES OF LOSS" in prompt:
            return FIRE_NARRATIVE_ANSWERS["fire_circumstances"]
        if is_narrative and "STATEMENT OF EYEWITNESS" in prompt:
            # The statement call is a TRANSCRIPTION: it answers with the record
            # (repo_narrative.statement_record), never a summary.
            return json.dumps({
                "found": True, "source_document": "typed-statement.txt", "source_pages": "1",
                "speaker_role": "Insured", "speaker_name": re.sub(r"\s*\([^)]*\)\s*$", "", str(_api_fields()[0].get('held_in_presence_of') or '')).strip(), "source_language": "English",
                "transcription_original": FIRE_NARRATIVE_ANSWERS["fire_eyewitness"],
                "translation_english": FIRE_NARRATIVE_ANSWERS["fire_eyewitness"],
                "unreadable_spans": [], "confidence": "high"}, ensure_ascii=False)
        if is_narrative and "NATURE & EXTENT OF DAMAGE" in prompt:
            return FIRE_NARRATIVE_ANSWERS["fire_nature_extent"]
        if is_narrative and "OBSERVATIONS & FINDINGS" in prompt:
            return FIRE_NARRATIVE_ANSWERS["fire_observations"]
        if is_narrative and "POLICY PURVIEW" in prompt and "CAUSE OF LOSS" in prompt:
            return FIRE_NARRATIVE_ANSWERS["fire_pp_cause"]
        if is_narrative and "FIRE REPORT FACTS" in prompt:
            return json.dumps(FIRE_NARRATIVE_ANSWERS["fire_semantic"],
                              ensure_ascii=False)

        for filename, answer in FIRE_FLAT_ANSWERS.items():
            if filename in prompt:
                return json.dumps(answer, ensure_ascii=False)

        raise AssertionError("unhandled Fire stub prompt: " + prompt[:300])


def _api_fields():
    from backend.api.case_api import _map_api_to_report_fields

    fields = _map_api_to_report_fields(FIRE_API_SUMMARY)
    prov = {k: {"source": "website_api"} for k in fields}
    return fields, prov


def _pages():
    return [(fn, 1, text) for fn, text in FIRE_DOCUMENTS.items()]


def _write_demo_photos():
    from PIL import Image, ImageDraw

    photos_dir = OUT_DIR / "photos"
    photos_dir.mkdir(parents=True, exist_ok=True)
    out = []
    specs = [
        ("fire_damage_stock.jpg", "Synthetic stock damage"),
        ("fire_damage_switchboard.jpg", "Synthetic switchboard damage"),
    ]
    for name, label in specs:
        path = photos_dir / name
        img = Image.new("RGB", (900, 650), (238, 238, 232))
        draw = ImageDraw.Draw(img)
        draw.rectangle((60, 80, 840, 570), outline=(20, 28, 68), width=8)
        draw.rectangle((120, 160, 780, 485), fill=(185, 185, 174))
        draw.line((150, 455, 740, 190), fill=(70, 70, 64), width=18)
        draw.line((180, 215, 735, 440), fill=(96, 82, 65), width=12)
        draw.text((135, 515), label, fill=(20, 28, 68))
        img.save(path, quality=88)
        out.append(str(path))
    return out


def _build_fire_report():
    os.environ["REPORTS_DIR"] = str(REPORTS_DIR)
    os.environ["DOC_REPO_DIR"] = str(DOC_REPO_DIR)
    import backend.env_loader as _EL
    _EL.load_project_env = lambda *a, **k: None
    shutil.rmtree(OUT_DIR, ignore_errors=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    DOC_REPO_DIR.mkdir(parents=True, exist_ok=True)

    from backend.rag import doc_repo as DR
    from backend.rag import repo_fill as RF
    from backend.rag import repo_narrative as RN
    from backend.rag.report_schema import get_schema
    from backend.api import report as R

    router = FireStubRouter()
    fields, prov = _api_fields()
    _api = dict(fields)                 # the website API's own values
    repo = DR.build_repo(_pages(), router, session_id=FIRE_CASE, persist=False,
                         incremental=False, profile="fire")
    RF.fill_exact_fields(repo, fields, prov)
    loss_context = fields.get("_fire_loss_brief", "")
    ok("short circuit" in loss_context.lower(),
       "Fire loss brief carries claim evidence for relevance")
    changed = DR.refresh_policy_relevance(repo, loss_context, router,
                                          session_id="", context_key="fire-demo")
    ok(changed, "Fire policy relevance was judged once after loss context")
    RF.fill_exact_fields(repo, fields, prov)
    # the prefetch's last word on API-owned values and the party names
    from backend.rag import report_prefetch as PF
    PF._restore_api_authoritative(fields, prov, _api)
    PF._canonical_parties(fields, prov, _api)

    # The statement is the claim document's own (Statement of Insured.txt), read by
    # the full-statement path and checked against its own stored text -- the same
    # source-fidelity gate as production (no testimony is injected for the test).

    narr = RN.generate_narrative(
        repo, fields, router, sub_type="Fire", cache_bundle=repo.get("_cache_bundle", ""),
        only_missing=True, depth="ila",
        keys=set(["about_the_insured"]) | set(RN.FIRE_NARRATIVE_KEYS))
    fields.update(narr.get("fields", {}))
    for k in narr.get("fields", {}):
        prov[k] = {"source": "fire_narrative"}
    # the Fire read path's evidence (report._guard_fire_narrative): structured item
    # rows, statement detection, appointment evidence, the documents' incident sites,
    # the claim bill's arithmetic -- zero AI, as production computes it on every read
    RF.fire_read_evidence(repo, fields, prov)
    from backend.rag.statement_fidelity import apply as verify_statement
    verify_statement(fields, prov, repo)

    schema = get_schema("Fire", "ILA", "Fire")
    report = R._build_report(R._apply_fmt(dict(fields)), {}, schema,
                             "Fire", "ILA", "Fire", prov, {})
    report["photo_paths"] = _write_demo_photos()
    report["header_overrides"] = {
        "ref_no": fields["ref_no"],
        "date": "22-09-2026",
        "policy_no": fields["policy_no"],
        "insurer_claim_no": fields["insurer_claim_no"],
        "insurer": fields["insurer"],
    }
    report["fire_ila"] = R.compose_fire_ila(report)

    pdf = R._render_pdf(report, FIRE_CASE)
    docx = R._render_docx(report, FIRE_CASE)
    prov_json = str(Path(pdf).with_name(Path(pdf).stem + "_provenance.json"))
    model = R.compose_fire_ila(report)
    return router, repo, fields, prov, report, model, pdf, docx, prov_json


def _row_text(rows):
    return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)


def _value_chain(fields, prov, report, pdf, docx):
    """SOURCE -> CANONICAL -> API / FRONTEND -> PDF -> DOCX for the values a
    Fire ILA must never lose or change on the way."""
    from backend.api import report as R
    import fitz
    import docx as _dx
    n = lambda s: re.sub(r"\s+", " ", str(s or "")).strip()
    with fitz.open(pdf) as d:
        ptxt = n(" ".join(p.get_text() for p in d))
    D, paras = _dx.Document(docx), []

    def walk(ts):
        for t in ts:
            for row in t.rows:
                for c in row.cells:
                    paras.extend(c.paragraphs)
                    walk(c.tables)
    walk(D.tables)
    dtxt = n(" ".join(p.text for p in paras + list(D.paragraphs)))
    # what the Builder loads -- handed the case's photographs, as the API does
    # (the preamble names photographs only when the report carries them)
    shown = R.fire_builder_fields(fields, prov, report.get("photo_paths"))
    chain = [  # (value, source, canonical key, printed form)
        ("policy no", FIRE_API_SUMMARY["policyNo"], "policy_no", FIRE_API_SUMMARY["policyNo"]),
        ("insured", FIRE_API_SUMMARY["insuredName"], "insured", FIRE_API_SUMMARY["insuredName"]),
        ("loss claimed", FIRE_API_SUMMARY["estimatedLoss"], "md_intimated_loss", "Rs. 14,50,000"),
        # 2026-10-14 (Fire ILA pass): the case record's date as it stands -- no
        # unsupported explanation is appended to an API date in the Fire ILA
        ("survey date", FIRE_API_SUMMARY["surveyDate"], "date_of_survey", "10-09-2026"),
        ("total sum insured", "policy rows", "fire_total_sum_insured", shown.get("fire_total_sum_insured")),
        ("type of shop", "policy / business evidence", "fire_type_of_shop", shown.get("fire_type_of_shop")),
        ("place of loss", FIRE_API_SUMMARY["lossAddress"], "fire_loss_location",
         shown.get("fire_loss_location")),
    ]
    for label, src, key, printed in chain:
        ok(_digits_or_text(src) and _digits_or_text(fields.get(key) or shown.get(key)),
           f"chain {label}: source and canonical value present")
        ok(n(shown.get(key)) == n(fields.get(key)) or key in R.FIRE_DERIVED_KEYS
           or key in ("fire_loss_location",),
           f"chain {label}: the Builder shows the canonical value")
        ok(n(printed) in ptxt, f"chain {label}: PDF prints {printed!r}")
        ok(n(printed) in dtxt, f"chain {label}: DOCX prints {printed!r}")
    ok("As per Instruction" not in ptxt and "As per Instruction" not in dtxt,
       "chain survey date: no explanation appended to the API date in either artefact")
    ok(shown.get("fire_total_sum_insured"), "chain: Total Sum Insured is on screen (was blank)")
    model = R.compose_fire_ila(dict(report, raw_fields=R._apply_fmt(dict(shown))))
    _diff = [k for k in R.FIRE_DERIVED_KEYS if n(model["values"][k]) != n(shown[k])]
    ok(not _diff, "chain: every derived value on screen is the value the report prints %s" % (
        [(k, n(shown[k])[:160], n(model["values"][k])[:160]) for k in _diff]))


def _digits_or_text(v):
    return bool(str(v or "").strip())


def _frontend_schema_module():
    path = ROOT / "frontend" / "views" / "report" / "schema.py"
    spec = importlib.util.spec_from_file_location("_fire_frontend_schema", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _pdf_text_pages(path):
    import fitz
    with fitz.open(path) as d:
        # distinct image objects: the per-page logo is one xref, each photo its own
        return [p.get_text() for p in d], [len({x[0] for p in d for x in p.get_images()})]


def _pdf_structure_checks(pdf):
    pages, _ = _pdf_text_pages(pdf)
    n = len(pages)
    ok("IMMEDIATE LOSS ADVICE REPORT" in pages[0], "page 1 title block")
    ok("CLAIM DETAILS" not in pages[0], "Claim Details not pulled onto page 1")
    ok("Regarding" not in "\n".join(pages) and "REGARDING" not in "\n".join(pages),
       "no Engineering Regarding anywhere in the Fire PDF")
    body2 = [l.strip() for l in pages[1].splitlines() if l.strip()]
    ok(body2[0] == FIRE_API_SUMMARY["jobNo"] and body2[1] == "CLAIM DETAILS",
       "page 2 = continuation header then CLAIM DETAILS: " + repr(body2[:3]))
    for i, p in enumerate(pages[1:], start=2):
        ok(FIRE_API_SUMMARY["jobNo"] in p, f"continuation header on page {i}")
        ok("IMMEDIATE LOSS ADVICE REPORT" not in p, f"no first-page title on page {i}")
        ok(f"Page {i} of {n}" in p, f"page number on page {i}")
    for i, p in enumerate(pages):
        lines = [l.strip() for l in p.splitlines() if l.strip()
                 and not l.strip().startswith("Page ")]
        ok(not lines or lines[-1] != "Quote", f"'Quote' is not orphaned on page {i+1}")
    joined = "\n".join(pages)
    ok("Authorized Signatory" in joined and ("PHOTOGRAPHS" not in joined or
       joined.index("Authorized Signatory") < joined.index("PHOTOGRAPHS")), "signatory precedes the photograph appendix")
    import fitz
    with fitz.open(pdf) as d:
        ok(all(abs(pg.rect.width - 595.28) < 1 and abs(pg.rect.height - 841.89) < 1
               for pg in d), "Fire PDF is A4 on every page")
        last = next(pg for pg in d if "Issued Without Prejudice" in pg.get_text())
        y = lambda t: last.search_for(t)[0].y0
        ys = [y("Issued Without Prejudice"), y("Authorized Signatory"),
              y("For: AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT. LTD.")]
        imgs = [b["bbox"] for b in last.get_image_info()]
        stamp = [b for b in imgs if ys[0] < b[1] < ys[1]]
        ok(ys == sorted(ys) and len(set(ys)) == 3 and stamp,
           "PDF sign-off order: Issued Without Prejudice / stamp / Authorized Signatory / For: AKG")


def _docx_checks(docx, si, ex, sections):
    import docx as _dx
    d = _dx.Document(docx)
    paras = []

    def walk(tables):                      # nested SI table sits inside a cell
        for t in tables:
            for row in t.rows:
                for c in row.cells:
                    paras.extend(c.paragraphs)
                    walk(c.tables)
    walk(d.tables)
    paras += d.paragraphs
    text = "\n".join(p.text for p in paras)
    for title in ("CLAIM DETAILS", "POLICY PARTICULARS", "PREAMBLE",
                  "CIRCUMSTANCES OF LOSS", "EYEWITNESS STATEMENT",
                  "NATURE & EXTENT OF DAMAGE", "OBSERVATIONS & FINDINGS",
                  "POLICY PURVIEW", "PHOTOGRAPHS"):
        ok(title in text, f"DOCX has {title}")
    ok("Regarding" not in text, "DOCX has no Regarding")
    for r in si:
        if str(r.get("amount") or "").strip():
            ok(r["description"] in text, "DOCX SI row " + r["description"])
    # the applicable EXCESS row prints only the applicable provisions. 2026-10-14
    # (Fire ILA presentation): the recorded-provisions inventory is no longer a row of
    # the Fire ILA -- every provision stays in policy_excess_inventory (Builder, audit)
    _rows = []

    def _cells(tables):
        for t in tables:
            for row in t.rows:
                _rows.append([c.text for c in row.cells])
                for c in row.cells:
                    _cells(c.tables)
    _cells(d.tables)
    from backend.api import report as _R
    _ex = next((c[-1] for c in _rows if c and c[0].strip() == "EXCESS"), "")
    _inv = next((c[-1] for c in _rows if c and c[0].strip() == "EXCESS PROVISIONS RECORDED IN THE POLICY"), None)
    ok("Burglary" not in text and "Money in Safe" not in text,
       "DOCX prints no irrelevant SI row")
    ok("Section I - Fire" in _ex and "2,500 for each and every claim" not in _ex,
       "DOCX excess = applicable rows only")
    ok(_inv is None and "2,500 for each and every claim" not in text,
       "DOCX: no recorded-provisions inventory row; a provision not applied is not printed")
    q = [p for p in paras if p.text.strip() == "Quote"]
    uq = [p for p in paras if p.text.strip() == "Unquote"]
    ok(len(q) == 1 and len(uq) == 1, "DOCX Quote / Unquote once each")
    ok(q[0].paragraph_format.keep_with_next, "DOCX Quote kept with the statement")
    statement = next(s for s in sections.values() if s.get("key") == "eyewitness")
    stmt = statement["blocks"][0]["quote"]
    sp = [p for p in paras if stmt[0][:40] in p.text]
    ok(sp and all(r.italic for r in sp[0].runs if r.text.strip()),
       "DOCX eyewitness statement is italic")
    ok("Authorized Signatory" in text and "For: AKG" in text, "DOCX sign-off intact")
    body = d.paragraphs
    iw = max(i for i, p in enumerate(body) if p.text.strip() == "Issued Without Prejudice")
    tail = [("stamp" if p._p.xpath(".//pic:pic") else p.text.strip())
            for p in body[iw:] if p.text.strip() or p._p.xpath(".//pic:pic")]
    ok(tail == ["Issued Without Prejudice", "stamp", "Authorized Signatory",
                "For: AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT. LTD."],
       "DOCX sign-off order: " + repr(tail))
    ok(len(d.inline_shapes) >= 2, "DOCX carries the photographs")
    bad = [i for i, p in enumerate(d.paragraphs[:-1])
           if p.text.strip() and p.text.strip().isupper() and len(p.text) < 40
           and not d.paragraphs[i + 1].text.strip() and p.style.name.startswith("Heading")]
    ok(not bad, "DOCX has no orphaned heading paragraphs")


def _photo_matrix(report):
    """0 / 1 / 4 / 5 / 9 photographs through the real renderers."""
    from backend.api import report as R
    base = _write_demo_photos()
    photos_dir = OUT_DIR / "photos"
    from PIL import Image
    extra = []
    for i in range(9):
        p = photos_dir / f"fire_extra_{i}.jpg"
        # alternate portrait / landscape so contain-fit is exercised
        Image.new("RGB", (400, 700) if i % 2 else (800, 450),
                  (40 * i % 255, 120, 90)).save(p)
        extra.append(str(p))
    pool = base + extra
    img0 = None
    for n in (0, 1, 4, 5, 9):
        rep = dict(report)
        rep["photo_paths"] = pool[:n]
        pdf = R._render_pdf(rep, FIRE_CASE)
        pages, imgs = _pdf_text_pages(pdf)
        total = sum(imgs)
        if n == 0:
            img0 = total
            ok("PHOTOGRAPHS" not in "\n".join(pages), "0 photos: no photo section")
        else:
            ok("PHOTOGRAPHS" in "\n".join(pages), f"{n} photos: photo section")
            ok(total - img0 == n, f"{n} photos: every photo placed once ({total - img0})")
        joined = "\n".join(pages)
        ok("Authorized Signatory" in joined and (not n or joined.index("Authorized Signatory") < joined.index("PHOTOGRAPHS")),
           f"{n} photos: signatory after declaration and before appendix")
        ok(all(FIRE_API_SUMMARY["jobNo"] in p for p in pages[1:]),
           f"{n} photos: continuation header on every page")
        ok(all(f"Page {i} of {len(pages)}" in p for i, p in enumerate(pages, 1) if i > 1),
           f"{n} photos: page numbering")
        docx = R._render_docx(rep, FIRE_CASE)
        import docx as _dx
        ok(len(_dx.Document(docx).inline_shapes) >= n, f"{n} photos: DOCX photos")
    # restore the canonical 2-photo output
    R._render_pdf(report, FIRE_CASE)
    R._render_docx(report, FIRE_CASE)


def _run():
    _forbid_network()
    # The tripwire must itself be live: a deliberate connection has to be
    # refused AND counted, or "web calls: 0" below would prove nothing.
    import socket
    try:
        socket.create_connection(("127.0.0.1", 9), timeout=0.1)
        ok(False, "socket tripwire did not fire")
    except RuntimeError:
        pass
    ok(COUNTS["web"] == 1, "socket tripwire counts attempts")
    COUNTS["web"] = 0
    COUNTS["web_events"].clear()
    router, repo, fields, prov, report, model, pdf, docx, prov_json = _build_fire_report()
    _value_chain(fields, prov, report, pdf, docx)

    from backend.rag.repo_fill import fire_si_total
    field_sections = _frontend_schema_module().field_sections

    raw = report["raw_fields"]
    si = json.loads(raw["fire_si_rows"])
    ex = json.loads(raw["fire_excess_rows"])
    candidates = json.loads(raw.get("_fire_candidates") or "[]")
    si_text = _row_text(si)
    ex_text = _row_text(ex)
    cand_text = _row_text(candidates)
    page1 = model["page1"]
    sections = {s["title"]: s for s in model["sections"]}
    sections_by_key = {s["key"]: s for s in model["sections"]}

    ok(field_sections("ILA", "Fire", "Fire").get("1. CLAIM DETAILS"),
       "Fire frontend schema is Fire-specific")
    ok("7. PROJECT DETAILS" not in field_sections("ILA", "Fire", "Fire"),
       "Fire frontend schema has no Engineering Project Details")
    setup_src = (ROOT / "frontend" / "views" / "report" / "__init__.py").read_text(encoding="utf-8")
    # The Fire FSR exists ONLY as a named template (an insurer's own format, fire_fsr): the setup
    # offers it as an explicit choice, never preselected, and is not ready without it, so no Fire
    # FSR silently borrows a layout (the AppTest of tools/test_bajaj_fsr_builder.py drives it).
    # Marine FSR stays off.
    ok('report_options = ["ILA"] if dept == "Marine" else list(REPORT_TYPES)' in setup_src,
       "Marine FSR is not enabled by frontend setup")
    ok('key="setup_fsr_template"' in setup_src
       and 'and not (dept == "Fire" and rtype == "FSR" and sub != FIRE_FSR_TEMPLATE)' in setup_src,
       "a Fire FSR is enabled only through its explicit template choice")

    ok(fields["date_of_loss"] == "08 Sep 2026", "API Date of Loss is preserved")
    ok(fields["date_of_intimation"] == "10 Sep 2026", "API intimation date is preserved")
    ok(fields["date_of_survey"] == "10 Sep 2026", "API survey date is preserved")
    ok("Demo Market" in fields["location_of_loss"], "API loss address is used")
    ok(fields["cause_of_loss_brief"] == "FIRE", "Claim-details cause uses short API value")
    ok(re.sub(r"[^0-9]", "", fields["md_intimated_loss"]).startswith("1450000"),
       "Loss claimed uses API estimatedLoss")
    ok("Stock of readymade garments" in fields["affected_item_name"],
       "Affected item name comes from claim/survey documents")
    ok("CCTV DVR" in fields["affected_items_specification"],
       "Affected item specification is preserved")

    ok(page1["title"] == "IMMEDIATE LOSS ADVICE REPORT", "Page 1 title set")
    ok(page1["subtitle"] == "(ISSUED WITHOUT PREJUDICE)", "Page 1 subtitle set")
    ok(page1["ref_no"] == FIRE_API_SUMMARY["jobNo"], "Page 1 Ref No from API")
    ok(page1["claim_no"] == FIRE_API_SUMMARY["insuranceClaimNo"],
       "Page 1 Insurers' Claim No from API")
    ok(page1["box"][0][1] == "M/s Demo Garments Showroom",
       "Page 1 insured name box populated")
    ok("Bharat Sookshma" in page1["box"][1][1] and FIRE_API_SUMMARY["policyNo"] in page1["box"][1][1],
       "Page 1 policy type and number populated")

    claim_rows = {r["label"]: r["value"] for r in sections["CLAIM DETAILS"]["rows"]}
    ok(claim_rows["DATE OF LOSS"] == "08-09-2026", "Claim Details date of loss formatted")
    ok(claim_rows["DATE OF INTIMATION TO US"] == "10-09-2026",
       "Claim Details intimation date formatted")
    # The Fire ILA prints the case record's survey date as it stands (no explanation
    # appended to an API date); the attribution suffix stays an Engineering / Marine rule.
    ok(claim_rows["DATE OF SURVEY"] == "10-09-2026",
       "Claim Details survey date formatted, nothing appended to the API date")
    ok(claim_rows["CAUSE OF LOSS"] == "Fire", "Claim Details cause is one-line API value")
    # LOSS CLAIMED is the case record's estimated loss (API estimatedLoss); it is also
    # the Insured's Claim sentence's figure
    ok(claim_rows["LOSS CLAIMED"] == "Rs. 14,50,000" and list(claim_rows)[-2:] == ["LOSS CLAIMED",
                                                                                 "PROVISION AMOUNT"]
       and "ESTIMATED LOSS (AS INTIMATED)" not in claim_rows,
       "Claim Details: LOSS CLAIMED (the case record's estimate) then PROVISION AMOUNT, no estimate row")
    # 2026-11-21 (approved static wording, CLAUDE.md §6.7): a missing reserve prints the red
    # manual slot -- never a computed or substitute figure / sentence -- and FINAL waits for it
    from backend.api.report import FIRE_USER_FILL as _FUF
    ok(claim_rows["PROVISION AMOUNT"] == _FUF,
       "Claim Details: a missing reserve prints the red manual slot, never a figure")
    _codes = [f.get("code") for f in json.loads(model["values"].get("_narrative_consistency") or "[]")]
    ok("RESERVE_DECISION_REQUIRED" in _codes and "UNRESOLVED_REPORT_PLACEHOLDER" in _codes,
       "the missing reserve is a release item (FINAL waits): %r" % sorted(set(_codes))[:12])

    pol = {r["label"]: r for r in sections["POLICY PARTICULARS"]["rows"]}
    ok(FIRE_API_SUMMARY["policyNo"] in pol["POLICY TYPE & NO."]["value"],
       "Policy type and number use API policy fields")
    ok("Demo General Insurance" in pol["INSURER"]["value"], "Insurer name present")
    ok("Demo Towers" in pol["INSURER"]["value"], "Insurer address present")
    ok("M/s Demo Garments" in pol["INSURED"]["value"], "Insured name present")
    ok("Demo District" in pol["INSURED"]["value"], "Insured address present")
    ok("01-04-2026" in pol["PERIOD OF INSURANCE"]["value"]
       and "31-03-2027" in pol["PERIOD OF INSURANCE"]["value"],
       "Period of insurance uses API dates")
    ok("readymade garments" in pol["TYPE OF SHOP"]["value"].lower(),
       "Type of shop from policy occupancy")
    ok("Rs. 7,50,000" == pol["TOTAL SUM INSURED"]["value"],
       "Total SI is deterministic applicable total")
    ok("Contents (Stock" in si_text and "Electronic Equipment" in si_text,
       "Applicable SI rows selected")
    ok("Burglary" not in si_text and "Money in Safe" not in si_text,
       "Irrelevant SI rows hidden")
    ok(fire_si_total(si) == 750000, "Nested SI not double-counted")
    ok("Burglary" in cand_text and "Money in Safe" in cand_text,
       "Irrelevant SI rows remain candidates")
    ok("Section I - Fire" in ex_text and "Section IV" in ex_text,
       "Applicable excess rows selected")
    ok("Burglary" not in ex_text and "2,500 for each and every claim" not in ex_text,
       "Irrelevant excess row hidden")

    # 2026-10-14 (Fire ILA pass): the fixture's mail INTIMATES the claim ('Kindly
    # appoint a surveyor'); no mail appoints us and the case record's date of
    # appointment is its intimation date -- so the preamble names no mail date (it used
    # to print the intimation date as 'vide email dated 10-09-2026')
    _intro = sections["PREAMBLE"]["paras"][0]
    _preamble_all = "\n".join(sections["PREAMBLE"]["paras"])
    # 2026-11-21 (approved static preamble wording): the sentence is never rewritten; the mail
    # date is never borrowed; an inspection it states without a survey record of ours is a
    # CRITICAL release item (FINAL waits) -- never silent
    _survey = (json.loads(raw.get("_fire_evidence_package") or "{}").get("survey") or {})
    _ours = _survey.get("our_observation_allowed") is True and bool(_survey.get("records"))
    _pre_items = [f for f in json.loads(model["values"].get("_narrative_consistency") or "[]")
                  if f.get("code") == "PHYSICAL_INSPECTION_NOT_ESTABLISHED" and f.get("section") == "preamble"]
    ok(_intro.startswith("Pursuant to the instructions received from your office,")
       and "vide email dated" not in _preamble_all
       and (not re.search(r"\b(?:physical inspection|our (?:physical )?inspection)\b", _preamble_all, re.I)
            or _ours or (_pre_items and _pre_items[0]["severity"] == "critical")),
       "Preamble: approved wording, no borrowed appointment date; an unestablished inspection is a "
       "CRITICAL release item (ours=%s, items=%d)" % (_ours, len(_pre_items)))
    ok("readymade garments" in "\n".join(sections["ABOUT THE INSURED"]["paras"]).lower(),
       "About the Insured generated")
    ok(len(sections["CIRCUMSTANCES OF LOSS"]["paras"]) == 2,
       "Circumstances are exactly two paragraphs")
    ok("main electrical switch board" in " ".join(sections["CIRCUMSTANCES OF LOSS"]["paras"]),
       "Circumstances include actual cause")
    # WHO gave the statement is held_in_presence_of (the insured or the
    # insured's representative present at the survey) -- never intematePerson,
    # the official who intimated the claim.
    # 2026-10-14 (statement contract fire-stmt-2): the statement is introduced by its
    # own RECORD -- its maker and date as the statement records them -- never "During
    # our Survey, we met ... and took his statement" (the removed fire_eyewitness_intro
    # named the survey contact and guessed a pronoun from a title)
    _ew_intro = sections_by_key["eyewitness"]["blocks"][0]["intro"][0]
    # 2026-10-15 (root-cause pass): the AKG introduction -- 'we met' only for the persons a
    # meeting / inspection record documents (none here), else the written statement 'was
    # obtained'; the maker as the statement records them; no date / translation / draft line
    ok(_ew_intro.startswith("Eyewitness Statement of ") and "proprietor" in _ew_intro
       and "Demo Garments" in _ew_intro and "was obtained" not in _ew_intro,
       "Classified statement intro retains its source maker without inventing a recording event: %r" % _ew_intro[:160])
    ok(FIRE_API_SUMMARY["intematePerson"] not in _ew_intro and "we met" not in _ew_intro
       and "During our survey" not in _ew_intro,
       "Eyewitness intro never names the intimating person, never 'we met' without a meeting record")
    ok("Full English translation" not in _ew_intro and "Draft English" not in _ew_intro,
       "Eyewitness intro: no translation / draft line printed")
    from backend.rag.statement_fidelity import introduction as _intro
    _Q = ", as per which the sequence of loss is quoted as under:"
    ok(_intro({"speaker_role": "Security Guard"}) == "The written statement of the security guard was obtained" + _Q,
       "introduction: a role as the statement records it")
    ok(_intro({"speaker_role": "Proprietor", "speaker_name": "Qzz Kumar",
               "translation_english": "I am the proprietor of Qzz Traders."}, [], "M/s. Qzz Traders")
       == "The written statement of Qzz Kumar, Proprietor of the insured, M/s. Qzz Traders, was obtained" + _Q,
       "introduction: a name only as the statement gives it, the insured only as it names it")
    ok(_intro({"speaker_role": "Proprietor", "translation_english": "I own a shop."}, [], "M/s. Qzz Traders")
       == "The written statement of the proprietor was obtained" + _Q,
       "introduction: never the insured the statement does not name")
    for _r in ({"speaker_name": "Mr. Kalp Modi"}, {"speaker_name": "Ms. Priya Sharma"}, {}):
        _t = _intro(_r)
        ok(not re.search(r"(?<![a-z])(his|her)(?![a-z])", _t) and "we met" not in _t,
           "introduction: no pronoun guessed from a title, nobody 'met': %r" % _t)
    ok(_intro({}) == "A written statement was obtained" + _Q,
       "introduction: no maker recorded -> nobody named, and no client-facing note about it")
    _hi = _intro({"speaker_role": "Insured", "source_language": "Hindi", "statement_date": "06/10/2026"})
    ok(_hi == "The written statement of the insured was obtained" + _Q and "06-10-2026" not in _hi,
       "introduction: the date and the language stay in the record, never a printed line")
    ok("his/her" not in json.dumps(sections, ensure_ascii=False), "no literal his/her in the report")
    ok("instructions received" in sections["PREAMBLE"]["paras"][0]
       and "intimation received" not in sections["PREAMBLE"]["paras"][0],
       "Fire Preamble: instructions received")
    from backend.api.report import _compose_preamble_paras as _eng_pre
    import inspect as _insp
    _eng_src = _insp.getsource(_eng_pre)
    ok("as per instruction received from" in _eng_src and "intimation received" not in _eng_src,
       "Engineering Preamble: instruction received, never intimation")
    ok(sections_by_key["eyewitness"]["kind"] == "statement",
       "Eyewitness statement is renderer-marked as statement text")
    ok(len(sections["NATURE & EXTENT OF DAMAGE"]["paras"]) == 1,
       "Nature & Extent is one paragraph")
    ok(len(sections["OBSERVATIONS & FINDINGS"]["items"]) <= 8,
       "Observation bullets respect Fire limit including stock bullet")
    ok(any("stock statement indicated total stock" in b.lower()
           for b in sections["OBSERVATIONS & FINDINGS"]["items"]),
       "Conditional stock comparison bullet added")

    purview = {p["title"]: p for p in sections["POLICY PURVIEW"]["subsections"]}
    # 2026-10-14 (Fire ILA pass): a cause CONCLUSION no claim document records ('the
    # loss appears to be accidental in nature') is never stated; the recorded cause
    # stays (it used to require the model's 'accidental' conclusion)
    _cause = " ".join(purview["CAUSE OF LOSS"]["paras"]).lower()
    ok("short circuit" in _cause and "fire service" in _cause and "accidental" not in _cause,
       "Policy Purview cause is evidence grounded, no unrecorded 'accidental' conclusion: %r" % _cause[:200])
    ok("within the policy period" in " ".join(purview["POLICY VALIDITY"]["paras"]).lower(),
       "Policy validity deterministic comparison")
    ok("match" in " ".join(purview["PLACE (RISK LOCATION)"]["paras"]).lower(),
       "Risk location deterministic comparison")
    ok("Contents" in " ".join(purview["PROPERTY (ITEM COVERED)"]["paras"]),
       "Property semantic result uses policy definition")
    ok("readymade garments" in " ".join(purview["RISK OCCUPANCY"]["paras"]).lower(),
       "Risk occupancy comparison rendered")
    ok(purview["INSURABLE INTEREST"]["paras"] == ["To Be Filled By User"],
       "Insurable Interest placeholder")

    ok("estimated loss of Rs. 14,50,000" in sections_by_key["insured_claim"]["paras"][0],
       "Insured's Claim uses API estimate")
    ok("Rs. 14,50,000" in sections_by_key["insured_claim"]["paras"][0]
       and "Rs. 7,50,000" not in sections_by_key["insured_claim"]["paras"][0],
       "Insured's Claim does not use policy SI as claimed-content total")
    # 2026-11-21 (approved static wording, CLAUDE.md §6.7): the ONE standard Provision sentence,
    # its reserve the red slot -- never a fictitious / computed amount
    from backend.api.report import FIRE_PROVISION_TEXT as _FPT
    ok(sections_by_key["provision"]["paras"] == [_FPT.format(amount="Rs. [" + _FUF + "]")]
       and "14,50,000" not in sections_by_key["provision"]["paras"][0],
       "Provision: the standard sentence with the red reserve slot, never a fictitious amount")
    ok("12-09-2026" in sections_by_key["status"]["paras"][0], "Status uses API LOR date")

    ok(Path(pdf).exists() and Path(pdf).stat().st_size > 5000, "PDF generated")
    ok(Path(docx).exists() and Path(docx).stat().st_size > 5000, "DOCX generated")
    ok(len(report.get("photo_paths") or []) == 2
       and all(Path(p).exists() for p in report.get("photo_paths") or []),
       "Photographs supplied to renderers")
    ok(Path(prov_json).exists(), "Provenance JSON generated")
    prov_data = json.loads(Path(prov_json).read_text(encoding="utf-8"))
    ok(prov_data["profile"] == "fire_ila", "Provenance profile is Fire ILA")
    ok(report["department"] == "Fire" and report["report_type"] == "ILA",
       "Fire report routing stored on report")
    ok(not any("Regarding" in json.dumps(sec, ensure_ascii=False)
               for sec in model["sections"]),
       "No Regarding section in Fire report model")
    ok(COUNTS["policy_marker_calls"] == 1,
       "Raw policy marker appears only in the intended policy extraction call")
    ok(all(POLICY_RAW_MARKER not in c["cache_context"] for c in router.calls),
       "Raw policy marker never appears in cached provider context")
    ok(COUNTS["real_api"] == 0, "Real API calls = 0")
    ok(COUNTS["real_provider"] == 0, "Real provider calls = 0")
    ok(COUNTS["web"] == 0, "Web calls = 0\n" + "\n----\n".join(COUNTS["web_events"]))

    # ── Policy read ONCE, by the Fire policy question, and nothing else ──
    pol_calls = [c for c in router.calls
                 if "FIRE / property Immediate Loss Advice needs" in c["prompt"]]
    ok(len(pol_calls) == 1, "Fire policy extraction ran exactly once")
    ok(pol_calls[0]["marker"], "the one policy extraction call carried the raw policy text")
    ok(not any(c["marker"] for c in router.calls if c not in pol_calls),
       "no later call (flat extraction, relevance, narrative) carried the raw policy")
    # The marker is one phrase; these are three more from different parts of
    # the raw schedule. A later prompt may NAME the file (the annexure list
    # does), but may not carry its text.
    raw_policy = ("SCHEDULE OF SUM INSURED", "GRIEVANCE REDRESSAL",
                  "Every notice and communication", "PREMIUM: Net")
    later = [c for c in router.calls if c not in pol_calls]
    ok(not any(ph in c["prompt"] or ph in c["cache_context"]
               for c in later for ph in raw_policy),
       "no later provider request carries any raw policy text")
    # Every provider call accounted for: 1 policy read, 6 claim documents,
    # 1 relevance batch, 6 narrative asks and 1 full-statement read of the statement
    # document (fire-stmt-2: the statement is no narrative ask). Preamble, validity,
    # risk location, SI total, stock line and status are deterministic -- no call.
    narr = [c for c in later if "VERIFIED FACTS:" in c["prompt"]]
    ok(len(narr) == 6, f"exactly 6 Fire narrative calls ({len(narr)})")
    stmt_calls = [c for c in later if "Split the text into SEGMENTS" in c["prompt"]]
    _stmt_docs = [re.search(r"(?m)^DOCUMENT: (.+)$", c["prompt"]).group(1).strip() for c in stmt_calls]
    ok(len(stmt_calls) == 1 and _stmt_docs == ["Statement of Insured.txt"],
       f"exactly 1 statement read, of the statement document ({_stmt_docs})")
    ok(not any(w in c["prompt"][-600:] for c in narr
               for w in ("Write the PREAMBLE", "POLICY VALIDITY", "RISK LOCATION")),
       "no narrative call is spent on a deterministic section")
    ok(COUNTS["stub_provider"] == 15, f"15 provider calls in total ({COUNTS['stub_provider']})")
    ps_blob = json.dumps(repo, ensure_ascii=False, default=str)
    for k in ('"clauses": [{', '"warranties": [{', '"conditions": [{',
              '"exclusions": [{', '"add_on_covers": [{'):
        ok(k not in ps_blob, f"Fire repo carries no Engineering policy list {k}")
    for k in ("clauses", "warranties", "conditions", "exclusions"):
        ok(not str(raw.get(k) or "").strip() or raw.get(k) in ("[]", "Not Reported"),
           f"Fire report prints no {k}")

    # ── Unjudged rows never print: strip every verdict and refill ──
    import copy
    from backend.rag import repo_fill as RF

    def unjudge(o):
        if isinstance(o, dict):
            o.pop("applies_to_loss", None)
            o.pop("relevance", None)
            for v in o.values():
                unjudge(v)
        elif isinstance(o, list):
            for v in o:
                unjudge(v)
    repo_u = copy.deepcopy(repo)
    unjudge(repo_u)
    f_u, p_u = _api_fields()
    RF.fill_exact_fields(repo_u, f_u, p_u)
    si_u = json.loads(f_u.get("fire_si_rows") or "[]")
    ex_u = json.loads(f_u.get("fire_excess_rows") or "[]")
    ok(not [r for r in si_u if str(r.get("amount") or "").strip()],
       "no verdict: no SI row auto-printed " + _row_text(si_u))
    ok(not ex_u, "no verdict: no excess auto-printed")
    ok("Contents (Stock" in (f_u.get("_fire_candidates") or ""),
       "no verdict: SI rows stay one click away as candidates")

    # ── Missing evidence: no stock bullet, "not found" occupancy, no status date ──
    from backend.api import report as R
    bare = dict(report)
    bare["raw_fields"] = {k: v for k, v in raw.items()
                          if not k.startswith("fire_stock_")
                          and k not in ("fire_policy_occupancy", "lor_date")}
    m2 = R.compose_fire_ila(bare)
    s2 = {s["title"]: s for s in m2["sections"]}
    ok(not any("stock statement indicated" in b.lower()
               for b in s2["OBSERVATIONS & FINDINGS"]["items"]),
       "no stock evidence: no stock comparison bullet")
    ok(len(s2["OBSERVATIONS & FINDINGS"]["items"]) <= 7,
       "no stock evidence: at most 7 observation bullets")
    p2 = {p["title"]: p for p in s2["POLICY PURVIEW"]["subsections"]}
    # No policy occupancy: the insured's business as the documents establish
    # it; "Not found" only when no document establishes one either.
    ok("readymade garments" in p2["RISK OCCUPANCY"]["paras"][0].lower()
       and "Not found" not in p2["RISK OCCUPANCY"]["paras"][0],
       "no policy occupancy: Risk Occupancy from the insured's business evidence")
    _sem = json.loads(raw["fire_semantic"])
    _sem["insured_business_short"] = ""
    # The structured phrase empty but About the Insured states the business:
    # that evidence is used (report._fire_business).
    bare_ab = dict(bare, raw_fields=dict(
        bare["raw_fields"], fire_semantic=json.dumps(_sem),
        about_the_insured="M/s. Qzz Traders Ltd. is a company engaged in "
                          "readymade garments trading at Qzzpur."))
    m_ab = R.compose_fire_ila(bare_ab)
    p_ab = {p["title"]: p for s in m_ab["sections"] if s["key"] == "purview"
            for p in s["subsections"]}
    ok("readymade garments" in p_ab["RISK OCCUPANCY"]["paras"][0].lower(),
       "blank business phrase: Risk Occupancy from About the Insured's stated business")
    bare3 = dict(bare, raw_fields=dict(bare["raw_fields"], fire_semantic=json.dumps(_sem),
                                       about_the_insured=""))
    m3 = R.compose_fire_ila(bare3)
    p3 = {p["title"]: p for s in m3["sections"] if s["key"] == "purview"
          for p in s["subsections"]}
    ok(p3["RISK OCCUPANCY"]["paras"] == ["Not found in the document."],
       "no occupancy and no business evidence: Risk Occupancy = Not found in the document.")
    ok("12-09-2026" not in json.dumps(m2, ensure_ascii=False),
       "no lorDate: no status date fabricated")

    _pdf_structure_checks(pdf)
    _docx_checks(docx, si, ex, sections)
    _photo_matrix(report)

    from backend.rag.report_schema import get_schema
    eng = get_schema("Engineering", "ILA", "Solar")
    ok(any(f.key == "solar_project_capacity" for f in eng),
       "Engineering schema still has Solar project fields")
    ok(any(f.key == "ila_occurrence" for f in eng),
       "Engineering ILA occurrence remains present")

    print("Fire ILA offline verification")
    print(f"checks: {CHECKS}")
    print(f"stub provider calls: {COUNTS['stub_provider']}")
    print(f"real API calls: {COUNTS['real_api']}")
    print(f"real provider calls: {COUNTS['real_provider']}")
    print(f"web calls: {COUNTS['web']}")
    print("policy rereads after initial extraction: 0")
    print(f"PDF: {pdf}")
    print(f"DOCX: {docx}")
    print(f"Provenance: {prov_json}")


if __name__ == "__main__":
    _run()
