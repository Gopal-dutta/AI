"""GEF v1 offline accuracy + performance benchmark. NOT a test: it measures.

    venv\\Scripts\\python.exe tools\\benchmark_gef_v1.py [OUT_JSON]

Builds synthetic fixtures (tools/fixtures/gef_v1/gold.json is their gold) in a temp dir and
measures, per document family and fact class, the CURRENT ingestion path
(`ingestion._extract_text_from_file`: does its text / metadata carry the gold value,
date, unit and locator?) against the GEF shadow (`evidence_shadow.native_facts`).
Plus: capability routing, abstention, conflicts, duplicate reuse, dependency
invalidation, precedence, cross-claim isolation and timings (current extraction, shadow
cold build vs cache hit, the localhost vs 127.0.0.1 request penalty).

Tripwires: every non-loopback socket, every OCR / provider entry point raises and is
counted; a run with any attempt is reported, never hidden. Zero network.
"""
from __future__ import annotations

import io
import json
import os
import socket
import statistics
import sys
import tempfile
import time
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
import backend.env_loader as _env      # noqa: E402  a later import re-reads .env with
_env.load_project_env = lambda *a, **k: None   # override=True and re-points storage at the live tree
GOLD = json.load(io.open(os.path.join(ROOT, "tools", "fixtures", "gef_v1", "gold.json"), encoding="utf-8"))
ATTEMPTS = []


# ── tripwires ───────────────────────────────────────────────────────────────────
def install_tripwires():
    _STORAGE = os.path.normcase(os.path.join(ROOT, "storage"))

    def _audit(event, args):
        if event == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
            mode = args[1] if len(args) > 1 and isinstance(args[1], str) else ""
            flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
            if any(c in mode for c in "wax+") or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
                path = os.path.normcase(os.path.abspath(os.fsdecode(args[0])))
                if path.startswith(_STORAGE + os.sep):
                    ATTEMPTS.append("live_write:" + path)
                    raise RuntimeError("LIVE STORAGE WRITE BLOCKED (GEF benchmark): " + path)
    if not getattr(install_tripwires, "_hooked", False):
        sys.addaudithook(_audit)
        install_tripwires._hooked = True
    real_connect = socket.socket.connect

    def guarded(self, addr):
        host = addr[0] if isinstance(addr, tuple) else addr
        if str(host) not in ("127.0.0.1", "::1", "localhost"):
            ATTEMPTS.append("network:%s" % (host,))
            raise RuntimeError("NETWORK BLOCKED (GEF benchmark): %s" % (host,))
        return real_connect(self, addr)
    socket.socket.connect = guarded

    def blocked(name):
        def f(*a, **k):
            ATTEMPTS.append(name)
            raise RuntimeError("PROVIDER BLOCKED (GEF benchmark): " + name)
        return f
    import backend.ocr.engine as E
    for n in ("extract_pdf_text", "extract_image_text"):
        if hasattr(E, n):
            setattr(E, n, blocked("ocr." + n))
    try:
        import backend.ocr.sarvam_doc_ai as S
        S.selected = lambda: False
        S.extract_document = blocked("sarvam.extract_document")
    except Exception:
        pass
    try:
        import backend.llm.router as R
        for n in ("_cloud_complete", "_openai_complete", "_claude_complete"):
            if hasattr(R, n):
                setattr(R, n, blocked("llm." + n))
    except Exception:
        pass


# ── fixtures ────────────────────────────────────────────────────────────────────
def _docx(path, policy_no):
    from docx import Document
    d = Document()
    d.add_paragraph("Policy No: " + policy_no)
    d.add_paragraph("Insured: Qzorb Industries Pvt. Ltd.")
    d.add_paragraph("Date of Issue: 28-03-2026")
    t = d.add_table(rows=4, cols=3)
    for r, row in enumerate([("Section", "Description", "Sum Insured"),
                             ("Building", "Factory building", "Rs. 1,25,00,000"),
                             ("Stock", "Raw material", "Rs. 40,00,000"),
                             ("Total", "", "Rs. 1,65,00,000")]):
        for c, v in enumerate(row):
            t.cell(r, c).text = v
    t.cell(3, 0).merge(t.cell(3, 1)).text = "Total"
    d.save(path)


def _xlsx(path):
    import datetime
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoice"
    ws["A1"], ws["B1"] = "Invoice No", "INV/2026/118"
    ws["A2"], ws["B2"] = "Invoice Date", datetime.datetime(2026, 10, 15)
    ws["B2"].number_format = "dd-mm-yyyy"
    ws["A3"], ws["B3"] = "GST Rate", 0.18
    ws["B3"].number_format = "0%"
    for c, v in zip("ABCD", ("Item", "Qty", "Rate", "Amount")):
        ws[c + "5"] = v
    ws["A6"], ws["B6"], ws["C6"], ws["D6"] = "Solar panel 540 Wp", 12, 14500, "=B6*C6"
    ws["A7"], ws["B7"], ws["C7"], ws["D7"] = "Inverter 10 kW", 1, 85000, "=B7*C7"
    wb.save(path)
    # D6 carries the value Excel cached when it last calculated (openpyxl writes none);
    # D7 keeps none: a formula with no cached value.
    with zipfile.ZipFile(path) as z:
        items = {n: z.read(n) for n in z.namelist()}
    sheet = "xl/worksheets/sheet1.xml"
    assert b"<f>B6*C6</f><v></v>" in items[sheet]
    items[sheet] = items[sheet].replace(b"<f>B6*C6</f><v></v>", b"<f>B6*C6</f><v>174000</v>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in items.items():
            z.writestr(n, b)


def _pdf(path, pages):
    import fitz
    doc = fitz.open()
    for p in pages:
        page = doc.new_page()
        if p is None:   # an image-only page (a scan)
            pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 40), 0)
            pix.clear_with(200)
            page.insert_image(page.rect, pixmap=pix)
        else:
            page.insert_text((56, 72), p, fontsize=10)
    doc.save(path)


def build_fixtures(d):
    _docx(os.path.join(d, "policy.docx"), "12345/11/2026/0007")
    _docx(os.path.join(d, "policy_endorsed.docx"), "12345/11/2026/0008")
    _xlsx(os.path.join(d, "invoice.xlsx"))
    io.open(os.path.join(d, "oem.txt"), "w", encoding="utf-8").write(
        "Make: Kirloskar\nModel: KOS-1050\nSerial No: KS2026A118\n")
    prose = ("This claim intimation form was completed by the insured at the branch office\n"
             "and records the particulars of the loss reported under the policy for the survey.\n")
    _pdf(os.path.join(d, "claim_native.pdf"),
         [prose + "Claim No: CL/2026/0042\nDate of Loss: 12-10-2026\nEstimated Loss: Rs. 4,50,000"])
    _pdf(os.path.join(d, "mixed.pdf"), [prose + "Report No: FB/QZ/2026/118", None])
    # a genuine digital page too short for the routing rule: AMBIGUOUS -> OCR on the current path
    _pdf(os.path.join(d, "short_digital.pdf"), ["Claim No: CL/2026/0042\nDate of Loss: 12-10-2026"])
    _pdf(os.path.join(d, "scanned.pdf"), [None])
    import fitz
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 20, 20), 0)
    pix.clear_with(255)
    pix.save(os.path.join(d, "photo.png"))
    for n, b in (("letter.doc", b"\xd0\xcf\x11\xe0legacy"), ("book.xls", b"\xd0\xcf\x11\xe0legacy"),
                 ("deck.ppt", b"\xd0\xcf\x11\xe0"), ("deck.pptx", b"PK\x03\x04"),
                 ("data.csv", b"a,b\n1,2\n"), ("mail.eml", b"From: x\n"), ("mail.msg", b"\xd0\xcf"),
                 ("renamed.pdf", b"this is not a pdf"), ("archive.zip", b"PK\x03\x04")):
        io.open(os.path.join(d, n), "wb").write(b)


def sha(path):
    import hashlib
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


# ── accuracy ────────────────────────────────────────────────────────────────────
def _loc_ok(gold_loc, loc):
    return all(str(loc.get(k)) == str(v) for k, v in gold_loc.items())


def current_reading(path):
    """What the CURRENT ingestion path gives: [(text, metadata)] or the refusal."""
    from backend.rag.ingestion import _extract_text_from_file
    try:
        return [(d.text, dict(d.metadata)) for d in _extract_text_from_file(path)], ""
    except Exception as e:
        return [], str(e)[:120]


LABELS = {
    "current_path": "TRUE EXISTING EXTRACTION BEHAVIOUR: ingestion._extract_text_from_file, unchanged "
                    "by GEF v1 (text + metadata as produced today)",
    "shadow.normalization": "SHADOW NORMALIZATION: typed value / unit the GEF shadow records (no report "
                            "reads it in v1)",
    "shadow.provenance": "SHADOW PROVENANCE: fact-level locator and source binding the GEF shadow records",
    "unchanged_production": "UNCHANGED PRODUCTION BEHAVIOUR: extraction text, OCR routing, upload "
                            "duplicate/supersession, report output -- identical before and after GEF v1",
}


def score(fixdir):
    """{family: {class: {metric: [ok, n]}}} with metrics named by the path they measure:
    current.* (existing extraction), shadow.* (GEF). Metrics are never merged across paths.

    current.display_text_present  the gold value as PRINTED occurs in the extracted text
    current.date_readable         the project's own date reader finds the gold date in it
    current.locator               the extracted metadata carries every gold locator field
    current.document_source_hash  the existing document identity (ingestion.file_sha256) is the file's
    current.fact_source_binding   a fact carries its source hash (text facts carry none)
    shadow.exact_display          the fact's value IS the printed display string (exact equality)
    shadow.normalized_value       the normalized value equals the gold's
    shadow.type_unit              value type and unit equal the gold's
    shadow.locator                a fact of that key sits at EVERY gold locator field
    shadow.fact_source_binding    the fact carries the file's hash and name
    """
    from backend.rag import evidence_shadow as ES
    from backend.rag.ingestion import file_sha256
    from backend.rag.narrative_guard import dates_in
    per = {}

    def add(family, cls, metric, ok):
        k = per.setdefault(family, {}).setdefault(cls, {}).setdefault(metric, [0, 0])
        k[0] += int(bool(ok))
        k[1] += 1
    for name, golds in GOLD["facts"].items():
        p = os.path.join(fixdir, name)
        family = os.path.splitext(name)[1].lstrip(".")
        cur, err = current_reading(p)
        gef = ES.native_facts("CASE-A", p, sha(p), name)
        for g in golds:
            hit = [(t, m) for t, m in cur if g["display"] in t]
            add(family, g["class"], "current.display_text_present", bool(hit))
            if g["type"] == "date":
                y, mo, dd = (int(x) for x in g["normalized"].split("-"))
                add(family, g["class"], "current.date_readable", any((y, mo, dd) in dates_in(t) for t, _ in cur))
            add(family, g["class"], "current.locator",
                any(_loc_ok(g["locator"], m) for _t, m in hit))
            add(family, g["class"], "current.document_source_hash", file_sha256(p) == sha(p))
            add(family, g["class"], "current.fact_source_binding",
                any(m.get("source_hash") == sha(p) for _t, m in hit))
            fs = sorted((f for f in gef["facts"] if f.fact_key == g["key"]
                         and _loc_ok(g["locator"], f.locator.__dict__)), key=lambda f: f.fact_id)
            f = fs[0] if fs else None
            add(family, g["class"], "shadow.exact_display", bool(f) and str(f.value) == g["display"])
            add(family, g["class"], "shadow.normalized_value", bool(f) and f.normalized_value == g["normalized"])
            add(family, g["class"], "shadow.type_unit",
                bool(f) and f.value_type == g["type"] and f.unit == g["unit"])
            add(family, g["class"], "shadow.locator", bool(f))
            add(family, g["class"], "shadow.fact_source_binding",
                bool(f) and f.source_hash == sha(p) and f.source_document == name)
    return per


def totals(per):
    """{metric: [ok, n]} summed over every family / class."""
    out = {}
    for classes in per.values():
        for metrics in classes.values():
            for m, (ok, n) in metrics.items():
                t = out.setdefault(m, [0, 0])
                t[0] += ok
                t[1] += n
    return out


def abstention_and_capability(fixdir):
    """Capability = the registry's status AND what the real extractor did with the file:
    EXTRACTED (an admitted digital file read), REFUSED (a non-admitted type: SOURCE_UNSUPPORTED),
    FAILED (a file whose bytes contradict its extension), OCR_ROUTE_NOT_RUN (an admitted file the
    current path sends to OCR: blocked offline -- its status is checked, its extraction is NOT
    verified here)."""
    from backend.rag import document_capabilities as C
    from backend.rag import evidence_shadow as ES
    out = {"capability": {}, "abstention": {}}
    for name, want in GOLD["capabilities"].items():
        p = os.path.join(fixdir, name)
        got = C.assess(name, open(p, "rb").read(16))["status"]
        n_before = len(ATTEMPTS)
        docs, err = current_reading(p)
        if docs and not err:
            route = "EXTRACTED"
        elif len(ATTEMPTS) > n_before:
            route = "OCR_ROUTE_NOT_RUN"
        elif "SOURCE_UNSUPPORTED" in err:
            route = "REFUSED"
        else:
            route = "FAILED"
        expected_route = {C.UNSUPPORTED: ("REFUSED",), C.REVIEW_REQUIRED: ("REFUSED", "FAILED")}.get(
            want, ("EXTRACTED", "OCR_ROUTE_NOT_RUN"))
        out["capability"][name] = dict(
            want=want, got=got, route=route, error=err,
            status_ok=got == want, route_consistent=route in expected_route,
            extraction_verified=route in ("EXTRACTED", "REFUSED", "FAILED"),
            ok=got == want and route in expected_route)
    for name, want in GOLD["abstentions"].items():
        p = os.path.join(fixdir, name)
        r = ES.native_facts("CASE-A", p, sha(p), name)
        got = sorted("%s:%s" % (a["locator"], a["reason"]) for a in r["abstained"])
        out["abstention"][name] = dict(want=sorted(want), got=got, ok=got == sorted(want))
    return out


def conflicts_precedence_isolation(fixdir, store_root):
    from backend.rag import evidence_shadow as ES
    os.environ["GEF_SHADOW_DIR"] = store_root
    docs = lambda names: [dict(name=n, path=os.path.join(fixdir, n), sha256=sha(os.path.join(fixdir, n)))
                          for n in names]
    a = ES.build_shadow("CASE-A", docs(["policy.docx", "policy_endorsed.docx", "invoice.xlsx"]),
                        fields={"policy_no": "12345/11/2026/0009"},
                        prov={"policy_no": {"source": "website_api"}})
    b = ES.build_shadow("CASE-B", docs(["oem.txt"]))
    st = ES.input_status(a, ["policy_no", "invoice_no", "insured", "nothing_here"])
    groups = {f.conflict_group for f in ES.query(a, key="policy_no") if f.conflict_group}
    want_c = GOLD["conflicts"]["policy_no"]
    found = sorted({f.source_document for f in ES.query(a, key="policy_no") if f.conflict_group})
    a2 = dict(a, overrides=[])
    return dict(
        conflict_recall=found == sorted(want_c), conflict_groups=len(groups),
        conflict_precision=all(not f.conflict_group for f in ES.query(a) if f.fact_key != "policy_no"),
        unresolved_without_override=ES.input_status(a2, ["policy_no"])["policy_no"]["status"] == "CONFLICTING",
        api_precedence=(st["policy_no"]["status"], st["policy_no"]["value"], st["policy_no"]["sources"])
        == ("AUTHORITATIVE", "12345/11/2026/0009", sorted(want_c)),
        verified=st["invoice_no"]["status"] == "VERIFIED", missing=st["nothing_here"]["status"] == "MISSING",
        isolation=not any(f.source_document == "oem.txt" for f in ES.all_facts(a))
        and all(f.claim_id == "CASE-B" for f in ES.all_facts(b))
        and ES.store_path("CASE-A") != ES.store_path("CASE-B"))


def cache_and_invalidation(fixdir, store_root):
    import shutil
    from backend.rag import evidence_shadow as ES
    os.environ["GEF_SHADOW_DIR"] = store_root
    work = tempfile.mkdtemp(dir=store_root)
    names = ["policy.docx", "invoice.xlsx", "oem.txt", "claim_native.pdf"]
    for n in names:
        shutil.copy(os.path.join(fixdir, n), work)
    docs = lambda: [dict(name=n, path=os.path.join(work, n), sha256=sha(os.path.join(work, n)))
                    for n in sorted(os.listdir(work))]
    s1 = ES.build_shadow("CASE-C", docs())
    before = {d: v["dependency_fingerprint"] for d, v in s1["documents"].items()}
    s2 = ES.build_shadow("CASE-C", docs())
    # duplicate: the same bytes under another name is new evidence by name, same hash
    io.open(os.path.join(work, "oem.txt"), "a", encoding="utf-8").write("Rating: 7.5 HP\n")
    active = {d["name"]: d["sha256"] for d in docs()}
    stale = ES.input_status(s2, ["model", "invoice_no"], active)
    s3 = ES.build_shadow("CASE-C", docs())
    os.remove(os.path.join(work, "claim_native.pdf"))
    s4 = ES.build_shadow("CASE-C", docs())
    return dict(
        cold_built=sorted(s1["stats"]["built"]) == sorted(names),
        warm_reused_all=sorted(s2["stats"]["reused"]) == sorted(names) and not s2["stats"]["built"],
        stale_detected=stale["model"]["status"] == "STALE" and stale["invoice_no"]["status"] == "VERIFIED",
        selective_rebuild=s3["stats"]["built"] == ["oem.txt"] and len(s3["stats"]["reused"]) == 3,
        others_unchanged=all(s3["documents"][d]["dependency_fingerprint"] == before[d]
                             for d in names if d != "oem.txt"),
        removed_dropped=s4["stats"]["dropped"] == ["claim_native.pdf"],
        new_fact_present=any(f.fact_key == "rating" for f in ES.query(s3)))


# ── performance ─────────────────────────────────────────────────────────────────
def _times(fn, n=10):
    t = []
    for _ in range(n):
        a = time.perf_counter()
        fn()
        t.append((time.perf_counter() - a) * 1000)
    t.sort()
    return dict(median_ms=round(statistics.median(t), 2), p95_ms=round(t[min(len(t) - 1, int(0.95 * len(t)))], 2),
                min_ms=round(t[0], 2), max_ms=round(t[-1], 2), n=n)


def performance(fixdir, store_root):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import requests
    from backend.rag import evidence_shadow as ES
    from backend.rag.ingestion import file_sha256
    out = {}
    for n in ("claim_native.pdf", "policy.docx", "invoice.xlsx"):
        p = os.path.join(fixdir, n)
        out["current_extract_" + n] = _times(lambda p=p: current_reading(p))
    p = os.path.join(fixdir, "policy.docx")
    out["duplicate_hash_path"] = _times(lambda: file_sha256(p), 10)
    os.environ["GEF_SHADOW_DIR"] = store_root
    names = ["policy.docx", "invoice.xlsx", "oem.txt", "claim_native.pdf"]
    docs = [dict(name=n, path=os.path.join(fixdir, n), sha256=sha(os.path.join(fixdir, n))) for n in names]
    k = [0]

    def cold():
        k[0] += 1
        ES.build_shadow("PERF-%d" % k[0], docs)
    out["shadow_cold_build"] = _times(cold)
    ES.build_shadow("PERF-WARM", docs)
    out["shadow_cache_hit"] = _times(lambda: ES.build_shadow("PERF-WARM", docs))
    out["shadow_hit_vs_cold"] = round(out["shadow_cache_hit"]["median_ms"] / out["shadow_cold_build"]["median_ms"], 3)

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("0.0.0.0", 0), H)   # the backend binds IPv4 (run_backend.bat)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for host in ("localhost", "127.0.0.1"):
            out["local_endpoint_" + host] = _times(
                lambda h=host: requests.get("http://%s:%d/api/health" % (h, port), timeout=10))
    finally:
        srv.shutdown()
    sys.path.insert(0, os.path.join(ROOT, "frontend"))
    import services.api as FA
    out["frontend_api_base"] = FA.API
    return out


class _StubRouter:
    """A healthy scripted provider (never a model): counts every call. A warm, unchanged case
    must make ZERO calls -- every document's extraction is reused."""

    def __init__(self):
        self.calls = 0

    def _answer(self, prompt):
        from backend.llm import router as RT
        self.calls += 1
        RT._set_truncated(False)
        if "sum_insured_rows" in (prompt or ""):
            return json.dumps({"sum_insured_rows": [], "excess": [], "clauses": [], "warranties": [],
                               "conditions": [], "exclusions": [], "addon_covers": [], "co_insurance": [],
                               "coverage_status": {}, "premium": {}})
        return json.dumps({"policy_no": "12345/11/2026/0007"})

    def complete(self, prompt, task="deep", max_tokens=2048, system=""):
        return self._answer(prompt)

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system=""):
        return self._answer(prompt)


def warm_case_overhead(fixdir, n=20):
    """The REAL doc_repo.build_repo on an unchanged warm synthetic case (stub router, temp
    UPLOAD_DIR / DOC_REPO_DIR / GEF_SHADOW_DIR), GEF_SHADOW_ENABLED off vs on. Target: <= 10%
    wall-time overhead, zero added provider calls."""
    import shutil
    from backend.rag import doc_repo as DR
    tmp = tempfile.mkdtemp(prefix="gef_warm_")
    env = {k: os.environ.get(k) for k in ("UPLOAD_DIR", "DOC_REPO_DIR", "GEF_SHADOW_DIR", "GEF_SHADOW_ENABLED")}
    os.environ.update(UPLOAD_DIR=os.path.join(tmp, "uploads"), DOC_REPO_DIR=os.path.join(tmp, "repo"),
                      GEF_SHADOW_DIR=os.path.join(tmp, "shadow"))
    os.environ.pop("GEF_SHADOW_ENABLED", None)
    sid = "PERF-WARM-CASE"
    names = ["policy.docx", "invoice.xlsx", "oem.txt", "claim_native.pdf"]
    os.makedirs(os.path.join(tmp, "uploads", sid))
    os.makedirs(os.path.join(tmp, "repo"))
    pages = []
    for nm in names:
        shutil.copy(os.path.join(fixdir, nm), os.path.join(tmp, "uploads", sid, nm))
        docs, _err = current_reading(os.path.join(fixdir, nm))
        pages += [(nm, int(m.get("page") or i), t) for i, (t, m) in enumerate(docs, start=1)]
    try:
        r = _StubRouter()
        DR.build_repo(pages, r, session_id=sid, persist=True)
        cold_calls = r.calls
        r.calls = 0
        off = _times(lambda: DR.build_repo(pages, r, session_id=sid, persist=True), n)
        off_calls = r.calls
        os.environ["GEF_SHADOW_ENABLED"] = "true"
        DR.build_repo(pages, r, session_id=sid, persist=True)          # shadow primed once
        r.calls = 0
        on = _times(lambda: DR.build_repo(pages, r, session_id=sid, persist=True), n)
        on_calls = r.calls
        from backend.rag import evidence_shadow as ES
        primed = os.path.isfile(ES.store_path(sid))
    finally:
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return dict(build_repo_warm_shadow_off=off, build_repo_warm_shadow_on=on,
                overhead_median=round(on["median_ms"] / off["median_ms"] - 1, 3),
                provider_calls=dict(cold_first_build=cold_calls, warm_off=off_calls, warm_on=on_calls),
                shadow_sidecar_written=primed, documents=len(names), pages=len(pages))


def api_client_sequence(n=10):
    """The CHANGED frontend path: frontend/services/api.py against a local stub server bound
    like the backend (0.0.0.0, IPv4). One 'case open' sequence = the calls services.api makes
    for health, credits, workspaces, files and the report read. Timed with the base pointed
    at localhost (the old default) and 127.0.0.1 (the new default); the server counts the
    requests it receives, so the API-call count is measured, not assumed. This is the API
    client path, not a Streamlit render (no browser / Streamlit server is started)."""
    import importlib
    import logging
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    logging.getLogger("streamlit").setLevel(logging.ERROR)
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            body = b'{"workspaces": [], "files": [], "status": "ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("0.0.0.0", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    sys.path.insert(0, os.path.join(ROOT, "frontend"))
    import services.api as FA
    out = {}
    try:
        for host in ("localhost", "127.0.0.1"):
            os.environ["AKG_API_BASE"] = "http://%s:%d/api" % (host, port)
            FA = importlib.reload(FA)

            def sequence():
                for path in ("/health", "/credits", "/workspaces", "/workspace/CASE/files",
                             "/report/prefetch/CASE"):
                    FA.api_get(path)
            del hits[:]
            sequence()
            calls = len(hits)
            out[host] = dict(case_open_sequence=_times(sequence, n), api_calls_per_sequence=calls)
    finally:
        os.environ.pop("AKG_API_BASE", None)
        importlib.reload(FA)
        srv.shutdown()
    out["default_base"] = FA.API
    out["note"] = ("api_get bypasses the installation-level st.cache_data wrappers, so every call is "
                   "a real HTTP request; the call COUNT per action is unchanged by GEF v1 (only the "
                   "base URL constant changed)")
    return out


def run(out_path=None):
    install_tripwires()
    fixdir = tempfile.mkdtemp(prefix="gef_fix_")
    store_root = tempfile.mkdtemp(prefix="gef_store_")
    build_fixtures(fixdir)
    acc = score(fixdir)
    res = dict(labels=LABELS, accuracy=acc, accuracy_totals=totals(acc),
               routing=abstention_and_capability(fixdir),
               evidence=conflicts_precedence_isolation(fixdir, store_root),
               cache=cache_and_invalidation(fixdir, store_root),
               performance=performance(fixdir, store_root),
               warm_case=warm_case_overhead(fixdir), api_client=api_client_sequence())
    # every entry here was STOPPED before any transport (a local stub raised): the current
    # path asks OCR for scanned / ambiguous pages and images; nothing was sent anywhere
    res["blocked_provider_entry_calls"] = {a: ATTEMPTS.count(a) for a in sorted(set(ATTEMPTS))}
    res["network_attempts"] = [a for a in ATTEMPTS if a.startswith("network:")]
    text = json.dumps(res, indent=1, default=str)
    if out_path:
        io.open(out_path, "w", encoding="utf-8").write(text)
    return res


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    r = run(sys.argv[1] if len(sys.argv) > 1 else None)
    for fam, classes in r["accuracy"].items():
        for cls, metrics in classes.items():
            print(fam, cls, {m: "%d/%d" % tuple(v) for m, v in metrics.items()})
    print("TOTALS", {m: "%d/%d" % tuple(v) for m, v in r["accuracy_totals"].items()})
    print(json.dumps({k: r[k] for k in ("routing", "evidence", "cache", "performance", "warm_case",
                                        "api_client", "blocked_provider_entry_calls", "network_attempts")},
                     indent=1, default=str))
