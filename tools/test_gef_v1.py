"""GEF v1: EvidenceFact, capability registry, shadow cache / invalidation, conflicts,
precedence, isolation, the doc_repo hook, the upload gate, the API base. Offline:
synthetic fixtures in temp dirs, every OCR / provider entry and non-loopback socket
tripwired (tools/benchmark_gef_v1.install_tripwires), no storage/ write.

    venv\\Scripts\\python.exe tools\\test_gef_v1.py
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import backend.env_loader as _env            # noqa: E402  .env must never re-point storage
_env.load_project_env = lambda *a, **k: None

import benchmark_gef_v1 as B                 # noqa: E402

B.install_tripwires()
TMP = tempfile.mkdtemp(prefix="gef_test_")
os.environ["GEF_SHADOW_DIR"] = os.path.join(TMP, "shadow")
os.environ["UPLOAD_DIR"] = os.path.join(TMP, "uploads")
os.environ.pop("GEF_SHADOW_ENABLED", None)
FIX = os.path.join(TMP, "fix")
os.makedirs(FIX)
B.build_fixtures(FIX)

from backend.rag import document_capabilities as C          # noqa: E402
from backend.rag import evidence_foundation as F            # noqa: E402
from backend.rag import evidence_shadow as ES               # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("FAIL", name, detail)


def p(n):
    return os.path.join(FIX, n)


# ── 1. EvidenceFact contract ────────────────────────────────────────────────────
def t_contract():
    fs = ES.native_facts("CASE-A", p("invoice.xlsx"), B.sha(p("invoice.xlsx")), "invoice.xlsx")["facts"]
    check("facts read", len(fs) >= 6, len(fs))
    s1, s2 = F.serialize(fs), F.serialize(list(reversed(fs)))
    check("serialization is order-independent", s1 == s2)
    again = ES.native_facts("CASE-A", p("invoice.xlsx"), B.sha(p("invoice.xlsx")), "invoice.xlsx")["facts"]
    check("same source -> same bytes", F.serialize(again) == s1)
    check("round trip", F.serialize([F.EvidenceFact.from_dict(json.loads(json.dumps(f.to_dict()))) for f in fs]) == s1)
    f = fs[0]
    for k in ("fact_id", "claim_id", "fact_key", "value", "normalized_value", "value_type", "unit",
              "source_document", "source_hash", "source_role", "locator", "source_excerpt",
              "extraction_method", "parser_version", "evidence_schema_version", "rules_version",
              "confidence", "verification_state", "conflict_group", "dependency_fingerprint",
              "provenance_chain", "override_ref", "created_at"):
        check("field " + k, k in f.to_dict())
    check("no confidence invented", all(x.confidence is None for x in fs))
    check("dependency fingerprint changes with the source",
          F.dependency_fingerprint("a", "p") != F.dependency_fingerprint("b", "p"))
    check("... with the parser", F.dependency_fingerprint("a", "p1") != F.dependency_fingerprint("a", "p2"))
    for raw, want in (("15-10-2026", ("2026-10-15", "date", "")), ("Rs. 1,25,00,000", ("12500000", "money", "INR")),
                      ("40,00,000/-", ("4000000", "number", "")), ("KS2026A118", ("KS2026A118", "text", "")),
                      (0.18, ("0.18", "number", "")), ("", ("", "empty", "")), ("12-10-26 approx", ("12-10-26 approx", "text", ""))):
        n = F.normalize(raw)
        check("normalize %r" % (raw,), (n["normalized_value"], n["value_type"], n["unit"]) == want, n)
    check("an unmarked number never gets a currency", F.normalize("450000")["unit"] == "")


# ── 2. capability registry vs the real routes ───────────────────────────────────
def t_capabilities():
    from backend.rag import ingestion as I
    check("ALLOWED_EXTENSIONS is registry-derived", I.ALLOWED_EXTENSIONS == C.admitted_extensions())
    # ORIGINAL (GEF v1): the admitted set was {.pdf .docx .xlsx .txt .png .jpg .jpeg .webp .bmp .tif .tiff};
    # DOCINT-P1 admits .csv (docint.loader.read_csv, row / cell locators) -- the only addition.
    check("admitted set = v1 + .csv (DOCINT-P1)", I.ALLOWED_EXTENSIONS == {".pdf", ".docx", ".xlsx", ".txt", ".png",
                                                                        ".jpg", ".jpeg", ".webp", ".bmp", ".tif",
                                                                        ".tiff", ".csv"})
    gold = B.GOLD["capabilities"]
    for name, want in gold.items():
        got = C.assess(name, open(p(name), "rb").read(16))
        check("capability %s" % name, got["status"] == want, got)
        check("reason stated %s" % name, bool(got["reason"]))
    for ext, cap in C.REGISTRY.items():
        if cap["status"] in C.ADMITTED:
            check("admitted %s has a route" % ext, bool(cap["route"]))
            continue
        path = os.path.join(TMP, "x" + ext)
        open(path, "wb").write(b"x")
        try:
            I._extract_text_from_file(path)
            check("extractor refuses %s" % ext, False)
        except ValueError as e:
            check("extractor refuses %s" % ext, "SOURCE_UNSUPPORTED" in str(e), e)
    check("unknown extension", C.capability("a.zzz")["status"] == C.UNSUPPORTED)
    check("no extension", C.capability("README")["status"] == C.UNSUPPORTED)
    check("upper case extension", C.capability("A.PDF")["status"] == C.SUPPORTED)
    check("renamed bytes are REVIEW_REQUIRED", C.assess("renamed.pdf", b"hello")["content_match"] is False)
    check("a real PDF matches", C.assess("x.pdf", b"%PDF-1.7")["content_match"] is True)
    # routing truth on the real extractor: every admitted digital fixture extracts
    for n in ("policy.docx", "invoice.xlsx", "oem.txt", "claim_native.pdf"):
        docs, err = B.current_reading(p(n))
        check("route extracts %s" % n, bool(docs) and not err, err)
    # the frontend picker offers only admitted types
    ui = io.open(os.path.join(ROOT, "frontend", "components", "documents.py"), encoding="utf-8").read()
    import re
    offered = set(json.loads(re.search(r"UPLOAD_TYPES = (\[[^\]]*\])", ui).group(1)))
    check("picker offers nothing the registry refuses", {"." + e for e in offered} <= C.admitted_extensions())


# ── 3. accuracy on the curated digital fixtures (hard target 100%) ─────────────
def t_accuracy():
    per = B.score(FIX)
    # hard targets: shadow normalized value, type + unit, full locator, source binding = 100%
    for fam, classes in per.items():
        for cls, metrics in classes.items():
            for metric, (ok, n) in metrics.items():
                if metric in ("shadow.normalized_value", "shadow.type_unit", "shadow.locator",
                              "shadow.fact_source_binding"):
                    check("GEF %s %s %s %d/%d" % (fam, cls, metric, ok, n), ok == n)
    t = B.totals(per)
    # exact DISPLAY equality is its own metric: an XLSX date / percentage cell stores a typed
    # value, not Excel's formatted text -- the shadow does not claim the printed string there
    check("shadow exact display is measured, not inferred", t["shadow.exact_display"] == [17, 19], t)
    check("XLSX date: exact display not claimed", per["xlsx"]["date"]["shadow.exact_display"] == [0, 1])
    # current-path facts (true existing behaviour, unchanged by GEF v1)
    check("current path keeps the document hash", t["current.document_source_hash"] == [19, 19], t)
    check("current XLSX date is not the printed date", per["xlsx"]["date"]["current.date_readable"] == [0, 1])
    check("current XLSX percentage not printed as such", per["xlsx"]["unit"]["current.display_text_present"] == [0, 1])
    check("current DOCX carries no cell locator", per["docx"]["numeric"]["current.locator"] == [0, 3])
    check("current TXT carries no line locator", per["txt"]["model_serial"]["current.locator"] == [0, 2])
    check("current native PDF binds its page hash", per["pdf"]["date"]["current.fact_source_binding"] == [1, 1])
    for path in ("current", "shadow"):
        check("metrics never merged across paths (%s)" % path,
              all(m.startswith(("current.", "shadow.")) for m in t))
    r = B.abstention_and_capability(FIX)
    for n, v in r["abstention"].items():
        check("abstention %s" % n, v["ok"], v)
    for n, v in r["capability"].items():
        check("capability+route %s" % n, v["ok"], v)
    check("OCR-route files are not counted as verified extraction",
          {n for n, v in r["capability"].items() if not v["extraction_verified"]}
          == {"mixed.pdf", "scanned.pdf", "photo.png", "short_digital.pdf"})


# ── 4. conflicts, precedence, isolation, cache, invalidation ────────────────────
def t_evidence():
    e = B.conflicts_precedence_isolation(FIX, os.path.join(TMP, "shadow"))
    for k, v in e.items():
        if k != "conflict_groups":
            check("evidence " + k, v is True, v)
    check("one conflict group", e["conflict_groups"] == 1)
    c = B.cache_and_invalidation(FIX, os.path.join(TMP, "shadow"))
    for k, v in c.items():
        check("cache " + k, v is True, v)
    # a cache hit re-reads nothing
    calls = []
    real = ES.native_facts
    ES.native_facts = lambda *a, **k: calls.append(a) or real(*a, **k)
    try:
        docs = [dict(name=n, path=p(n), sha256=B.sha(p(n))) for n in ("policy.docx", "oem.txt")]
        ES.build_shadow("CASE-HIT", docs)
        n_cold = len(calls)
        ES.build_shadow("CASE-HIT", docs)
        check("cache hit reads no document", len(calls) == n_cold == 2, calls)
    finally:
        ES.native_facts = real
    # manual beats documents, API beats manual; neither rewrites the document facts
    store = ES.build_shadow("CASE-P", [dict(name="oem.txt", path=p("oem.txt"), sha256=B.sha(p("oem.txt")))],
                            fields={"model": "KOS-2000", "make": "Typed Make"},
                            prov={"model": {"source": "manual"}, "make": {"source": "website_api"}})
    st = ES.input_status(store, ["model", "make", "serial_no"])
    check("manual authoritative", st["model"]["status"] == "AUTHORITATIVE" and st["model"]["value"] == "KOS-2000")
    check("API authoritative", st["make"]["value"] == "Typed Make")
    check("document fact kept beside the override",
          any(f.value == "KOS-1050" and f.verification_state == F.SOURCE_EXACT for f in ES.query(store, key="model")))
    check("verified document value", (st["serial_no"]["status"], st["serial_no"]["value"], st["serial_no"]["sources"])
          == ("VERIFIED", "KS2026A118", ["oem.txt"]), st["serial_no"])
    m = F.resolve([F.EvidenceFact(claim_id="X", fact_key="k", value=v, source_document="d", source_hash="h",
                                  extraction_method="t", parser_version="p", verification_state=s).finalize()
                   for v, s in (("1", F.MANUAL), ("2", F.API))], "k")
    check("API outranks manual", m["value"] == "2")
    # repo adapter: model-read readings are UNVERIFIED and two readings conflict
    repo = {"documents": {"a.pdf": {"src_hash": "h1"}, "b.pdf": {"file_sha256": "h2"}},
            "by_field": {"akg_ref": [{"value": "AKG/1", "source": "a.pdf", "pages": "1-2"},
                                     {"value": "AKG/2", "source": "b.pdf", "pages": "3"}],
                         "insured": [{"value": "Qzorb", "source": "a.pdf", "pages": ""}]}}
    rf = ES.repo_facts("CASE-R", repo)
    check("repo facts unverified", all(f.verification_state == F.UNVERIFIED for f in rf))
    check("repo page locator", sorted(f.locator.page for f in rf if f.fact_key == "akg_ref") == [1, 3])
    check("repo source hash", {f.source_hash for f in rf} == {"h1", "h2"})
    s = ES.build_shadow("CASE-R", [], repo=repo, persist=False)
    st = ES.input_status(s, ["akg_ref", "insured"])
    check("repo conflict surfaced", st["akg_ref"]["status"] == "CONFLICTING" and st["akg_ref"]["value"] is None)
    check("single model reading stays UNVERIFIED", st["insured"]["status"] == "UNVERIFIED")
    check("case stores are separate files", ES.store_path("A/1") != ES.store_path("B/1"))
    check("store path sanitized", os.path.dirname(ES.store_path("../../etc")) == ES.store_dir())


# ── 5. the doc_repo hook: off by default, never raises, never touches the repo ──
def t_hook():
    src = io.open(os.path.join(ROOT, "backend", "rag", "doc_repo.py"), encoding="utf-8").read()
    body = src[src.index("def build_repo("):src.index("def _repo_dir(")]
    check("build_repo emits after persisting", body.index("_save_repo(session_id, repo)") < body.index("emit_after_build(session_id, repo)"))
    check("flag off -> nothing", ES.emit_after_build("CASE-H", {}) is None)
    os.environ["GEF_SHADOW_ENABLED"] = "true"
    real = ES.build_shadow
    try:
        ES.build_shadow = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        check("a failing shadow never raises", ES.emit_after_build("CASE-H", {"documents": {}}) is None)
    finally:
        ES.build_shadow = real
        os.environ.pop("GEF_SHADOW_ENABLED", None)
    for mod in ("report", "repo_fill", "report_prefetch", "fire_fsr", "fire_fsr_render"):
        path = os.path.join(ROOT, "backend", "api" if mod == "report" else "rag", mod + ".py")
        text = io.open(path, encoding="utf-8").read()
        check("v1: %s reads no shadow evidence" % mod, "evidence_shadow" not in text and "evidence_foundation" not in text)
    for mod in ("evidence_foundation", "evidence_shadow", "document_capabilities"):
        text = io.open(os.path.join(ROOT, "backend", "rag", mod + ".py"), encoding="utf-8").read()
        for bad in ("backend.llm", "router", "requests", "httpx", "sarvam", "qdrant", "embed"):
            check("%s imports no %s" % (mod, bad), ("import " + bad) not in text and ("from " + bad) not in text
                  and ("backend.llm" not in text if bad == "backend.llm" else True))


# ── 6. the upload gate: reason, capability record, duplicates unchanged ─────────
def t_upload():
    import backend.api.upload as U
    os.environ["UPLOAD_DIR"] = os.path.join(TMP, "uploads")
    U.save_message = lambda *a, **k: None

    class Up:
        def __init__(self, n, b):
            self.filename, self._b = n, b

        async def read(self):
            return self._b
    from fastapi import BackgroundTasks, HTTPException

    def up(names_bytes, sid="GEF-UP"):
        return asyncio.run(U.upload_files(BackgroundTasks(), session_id=sid,
                                          files=[Up(n, b) for n, b in names_bytes]))
    try:
        up([("mail.eml", b"From: x")])
        check("unsupported refused", False)
    except HTTPException as e:
        check("unsupported is 400 with its reason", e.status_code == 400 and "REVIEW_REQUIRED" in e.detail
              and "print the mail" in e.detail, e.detail)
    pdf = open(p("claim_native.pdf"), "rb").read()
    r1 = up([("a.pdf", pdf), ("b.docx", b"not a docx")])
    check("saved", r1["files"] == ["a.pdf", "b.docx"])
    from backend.rag.ingestion import document_records
    recs = document_records("GEF-UP")
    check("capability recorded", recs["a.pdf"]["capability"] == dict(status="SUPPORTED", route="pdf_native_or_ocr",
                                                                    content_match=True), recs["a.pdf"])
    check("renamed bytes recorded, never refused", recs["b.docx"]["capability"]["status"] == "REVIEW_REQUIRED")
    r2 = up([("a.pdf", pdf), ("copy.pdf", pdf)])
    check("unchanged + duplicate skipped", [s["reason"] for s in r2["skipped"]] == ["unchanged", "duplicate"]
          and r2["status"] == "unchanged", r2)
    r3 = up([("a.pdf", open(p("mixed.pdf"), "rb").read())])
    recs = document_records("GEF-UP")
    check("changed file supersedes, earlier kept", r3["files"] == ["a.pdf"]
          and recs["a.pdf"].get("previous_kept_as", "").startswith(".superseded"), recs["a.pdf"])


# ── 7. the frontend API base ────────────────────────────────────────────────────
def t_api_base():
    import importlib
    sys.path.insert(0, os.path.join(ROOT, "frontend"))
    import logging
    logging.getLogger("streamlit").setLevel(logging.ERROR)
    import services.api as A
    os.environ.pop("AKG_API_BASE", None)
    A = importlib.reload(A)
    check("loopback IPv4 default", A.API == "http://127.0.0.1:8000/api", A.API)
    os.environ["AKG_API_BASE"] = "http://10.0.0.5:9000/api/"
    A = importlib.reload(A)
    check("override honoured", A.API == "http://10.0.0.5:9000/api", A.API)
    os.environ.pop("AKG_API_BASE")
    importlib.reload(A)
    text = io.open(os.path.join(ROOT, "frontend", "services", "api.py"), encoding="utf-8").read()
    check("installation caches kept", text.count("@st.cache_data") >= 4)


# ── 8. Codex review corrections (2026-11-22) ───────────────────────────────────
def _txt(name, text, folder=None):
    folder = folder or os.path.join(TMP, "c")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    io.open(path, "w", encoding="utf-8").write(text)
    return dict(name=name, path=path, sha256=B.sha(path))


def _ef(v, unit="", name="a", sha="", state=F.SOURCE_EXACT, key="amount", loc=None, method="test"):
    return F.EvidenceFact(claim_id="C", fact_key=key, value=v, unit=unit, source_document=name,
                          source_hash=sha or "h-" + name, extraction_method=method, parser_version="p",
                          locator=loc or F.Locator(), verification_state=state).finalize()


def t_claim_isolation():
    ids = ["A/1", "A_1", "A 1", "A-1", "a/1", "A/1 ", "A.1"]
    paths = {i: ES.store_path(i) for i in ids}
    check("distinct ids -> distinct store files", len(set(paths.values())) == len(ids), paths)
    check("same id -> same file", ES.store_path("A/1") == ES.store_path("A/1"))
    check("case differs -> distinct file", ES.store_path("A/1") != ES.store_path("a/1"))
    check("store files stay in the store dir", all(os.path.dirname(v) == ES.store_dir() for v in paths.values()))
    doc = _txt("x.txt", "Amount: 12\n")
    ES.build_shadow("A/1", [doc])
    b = ES.build_shadow("A_1", [doc])
    check("A_1 builds its own facts", b["stats"]["built"] == ["x.txt"] and not b["stats"]["reused"], b["stats"])
    check("no foreign claim facts", {f.claim_id for f in ES.all_facts(b)} == {"A_1"})
    # a sidecar holding ANOTHER claim's facts at this claim's path is never reused
    import shutil
    shutil.copy(ES.store_path("A/1"), ES.store_path("A 1"))
    c = ES.build_shadow("A 1", [doc])
    check("foreign sidecar at my path -> rebuilt, not reused", c["stats"]["built"] == ["x.txt"], c["stats"])
    check("foreign sidecar facts never surface", {f.claim_id for f in ES.all_facts(c)} == {"A 1"})
    check("_load refuses another claim's file", ES._load("A 1")["claim_id"] == "A 1")


def t_authority_survives():
    folder = os.path.join(TMP, "auth")
    d1, d2 = _txt("one.txt", "Amount: 12\n", folder), _txt("two.txt", "Model: X1\n", folder)
    cid = "AUTH-1"
    s0 = ES.build_shadow(cid, [d1, d2], fields={"amount": "99", "model": "M-API"},
                         prov={"amount": {"source": "manual"}, "model": {"source": "website_api"}})
    st = lambda s, k: ES.input_status(s, [k])[k]
    check("manual authoritative at start", st(s0, "amount")["value"] == "99")
    s1 = ES.build_shadow(cid, [d1, d2])
    check("survives an unchanged-document rebuild (no override input)",
          st(s1, "amount")["status"] == "AUTHORITATIVE" and st(s1, "amount")["value"] == "99")
    io.open(d1["path"], "a", encoding="utf-8").write("Rating: 7.5 HP\n")
    d1 = dict(d1, sha256=B.sha(d1["path"]))
    s2 = ES.build_shadow(cid, [d1, d2])
    check("survives a changed-document rebuild", s2["stats"]["built"] == ["one.txt"]
          and st(s2, "amount")["value"] == "99")
    s3 = ES.build_shadow(cid, [d1])
    check("survives removal of an unrelated document", s3["stats"]["dropped"] == ["two.txt"]
          and st(s3, "amount")["value"] == "99" and st(s3, "model")["value"] == "M-API")
    check("documentary fact intact under the override",
          any(f.value == "12" and f.verification_state == F.SOURCE_EXACT and f.source_document == "one.txt"
              for f in ES.query(s3, key="amount")))
    s4 = ES.build_shadow(cid, [d1], fields={"amount": "100"}, prov={"amount": {"source": "manual"}})
    check("a new manual value replaces the old one of that key", st(s4, "amount")["value"] == "100"
          and len([o for o in s4["overrides"] if o["fact_key"] == "amount"]) == 1)
    check("other authority untouched by a key update", st(s4, "model")["value"] == "M-API")
    s5 = ES.build_shadow(cid, [d1], clear_overrides=["amount"])
    check("explicit key clear removes only that key", st(s5, "amount")["status"] == "VERIFIED"
          and st(s5, "amount")["value"] == "12" and st(s5, "model")["value"] == "M-API")
    s6 = ES.build_shadow(cid, [d1], clear_overrides=True)
    check("explicit clear-all", not s6["overrides"] and st(s6, "model")["status"] == "MISSING")
    ES.build_shadow(cid, [d1], fields={"amount": "77"}, prov={"amount": {"source": "manual"}})
    os.environ["GEF_SHADOW_ENABLED"] = "true"
    os.environ["UPLOAD_DIR"] = os.path.join(TMP, "hookup")
    try:
        os.makedirs(os.path.join(TMP, "hookup", cid), exist_ok=True)
        import shutil
        shutil.copy(d1["path"], os.path.join(TMP, "hookup", cid, "one.txt"))
        h = ES.emit_after_build(cid, {"documents": {}, "by_field": {}})
        check("the doc_repo hook keeps authority it cannot see", h is not None
              and st(h, "amount")["value"] == "77")
    finally:
        os.environ.pop("GEF_SHADOW_ENABLED", None)
        os.environ["UPLOAD_DIR"] = os.path.join(TMP, "uploads")


def t_comparison():
    r = F.resolve(F.assign_conflicts([_ef("12", "INR", "a"), _ef("12", "USD", "b")]), "amount")
    check("same number, different currencies -> CONFLICTING", r["status"] == "CONFLICTING", r["status"])
    r = F.resolve(F.assign_conflicts([_ef("Rs. 12", name="a"), _ef("USD 12", name="b")]), "amount")
    check("printed currencies differ -> CONFLICTING", r["status"] == "CONFLICTING")
    r = F.resolve(F.assign_conflicts([_ef("12 kg", name="a"), _ef("12 Nos.", name="b")]), "amount")
    check("same number, different units -> CONFLICTING", r["status"] == "CONFLICTING")
    r = F.resolve(F.assign_conflicts([_ef("12", name="a"), _ef("12 kg", name="b")]), "amount")
    check("bare number vs quantity -> CONFLICTING (no unit inferred)", r["status"] == "CONFLICTING")
    r = F.resolve(F.assign_conflicts([_ef("12", name="a"), _ef("12-10-2026", name="b")]), "amount")
    check("number vs date never conflated", r["status"] == "CONFLICTING")
    for order in ((_ef("", name="empty"), _ef("12", name="value")), (_ef("12", name="value"), _ef("", name="empty"))):
        r = F.resolve(list(order), "amount")
        check("empty never selected (%s first)" % order[0].source_document,
              r["status"] == "VERIFIED" and r["value"] == "12" and r["fact"].source_document == "value", r)
    fs = F.assign_conflicts([_ef("", name="empty"), _ef("12", name="value")])
    check("an empty reading is no conflict", not any(f.conflict_group for f in fs))
    r = F.resolve(F.assign_conflicts([_ef("Rs. 1,25,000", name="a"), _ef("INR 125000", name="b"),
                                      _ef("₹125000", name="c", state=F.UNVERIFIED)]), "amount")
    check("equal compatible facts from several sources -> VERIFIED", r["status"] == "VERIFIED"
          and (r["unit"], r["value_type"]) == ("INR", "money"), r)
    check("deterministic pick: source-exact, then fact_id", r["fact"].verification_state == F.SOURCE_EXACT
          and r["fact"].fact_id == min(f.fact_id for f in r["facts"] if f.verification_state == F.SOURCE_EXACT))
    r = F.resolve(F.assign_conflicts([_ef("12", "INR", "a", state=F.UNVERIFIED)]), "amount")
    check("explicit currency unit on a bare figure is money", r["value_type"] == "money" and r["unit"] == "INR")
    r = F.resolve(F.assign_conflicts([_ef("12", name="a"), _ef("13", name="b")]), "amount")
    check("contradictory values -> CONFLICTING, no value", r["status"] == "CONFLICTING" and r["value"] is None)
    docs = [_ef("12", "INR", "a"), _ef("12", "USD", "b")]
    over = _ef("15", "INR", "", state=F.MANUAL, method="override")
    r = F.resolve(F.assign_conflicts(docs) + [over], "amount")
    check("manual override over conflicting documents", r["status"] == "AUTHORITATIVE" and r["value"] == "15")
    check("conflicting documents kept beneath it", sum(f.verification_state == F.CONFLICTING for f in r["facts"]) == 2)
    check("no conversion helper exists in v1", not any(n for n in dir(F) if "convert" in n.lower()))


def t_identity():
    x, y = _ef("12", name="a", sha="same"), _ef("12", name="b", sha="same")
    check("distinct source documents never collide", x.fact_id != y.fact_id)
    loc1, loc2 = F.Locator(sheet="S", cell="B1", row=1), F.Locator(sheet="S", cell="B2", row=2)
    check("distinct locators never collide", _ef("12", loc=loc1).fact_id != _ef("12", loc=loc2).fact_id)
    check("distinct units never collide", _ef("12", "INR").fact_id != _ef("12", "USD").fact_id)
    check("distinct value types never collide", _ef("12").fact_id != _ef("12 kg").fact_id)
    check("distinct methods never collide", _ef("12", method="a").fact_id != _ef("12", method="b").fact_id)
    check("same fact, same source -> same id", _ef("12", name="a").fact_id == _ef("12", name="a").fact_id)
    t1, t2 = _ef("12", name="a"), _ef("12", name="a")
    t1.created_at, t2.created_at = "2026-01-01T00:00:00", "2026-11-22T00:00:00"
    t1.finalize(), t2.finalize()
    check("a timestamp is never identity", t1.fact_id == t2.fact_id)
    check("timestamps excluded on request", F.serialize([t1], timestamps=False) == F.serialize([t2], timestamps=False))
    facts = [x, y, _ef("13", name="c"), _ef("12", name="a", sha="same")]   # an exact duplicate too
    import itertools
    sers = {F.serialize(list(p)) for p in itertools.permutations(facts)}
    check("serialization identical under every input order", len(sers) == 1)
    store = ES.build_shadow("ID-1", [dict(name=n, path=p(n), sha256=B.sha(p(n))) for n in ("oem.txt", "policy.docx")])
    facts = ES.all_facts(store)
    check("store facts serialize order-independently", F.serialize(facts) == F.serialize(list(reversed(facts))))
    check("built facts carry created_at", all(f.created_at for f in facts if f.extraction_method != "override"))
    ids = [f.fact_id for f in facts]
    check("no duplicate fact ids in a store", len(ids) == len(set(ids)))


def t_cache_robustness():
    import json as _j
    import threading
    folder = os.path.join(TMP, "rob")
    d = _txt("r.txt", "Amount: 12\n", folder)
    cid = "ROB-1"
    ES.build_shadow(cid, [d])
    path = ES.store_path(cid)
    check("unchanged reuse", ES.build_shadow(cid, [d])["stats"]["reused"] == ["r.txt"])
    check("unchanged warm build rewrites nothing", ES.build_shadow(cid, [d])["stats"]["written"] is False)
    raw = open(path, "rb").read()
    open(path, "wb").write(raw[: len(raw) // 2])
    s = ES.build_shadow(cid, [d])
    check("truncated sidecar -> rebuilt", s["stats"]["built"] == ["r.txt"])
    open(path, "w").write("not json")
    check("malformed sidecar -> rebuilt", ES.build_shadow(cid, [d])["stats"]["built"] == ["r.txt"])
    for field, bad in (("evidence_schema_version", "gef-0"), ("rules_version", "old"),
                       ("parser_version", "old"), ("claim_id", "OTHER")):
        data = _j.load(open(path, encoding="utf-8"))
        data[field] = bad
        open(path, "w", encoding="utf-8").write(_j.dumps(data))
        s = ES.build_shadow(cid, [d])
        check("stale %s -> rebuilt" % field, s["stats"]["built"] == ["r.txt"] and s[field] != bad)
    data = _j.load(open(path, encoding="utf-8"))
    data["documents"]["r.txt"]["dependency_fingerprint"] = "stale"
    open(path, "w", encoding="utf-8").write(_j.dumps(data))
    check("stale dependency fingerprint -> rebuilt", ES.build_shadow(cid, [d])["stats"]["built"] == ["r.txt"])
    # interrupted write: the replace fails -> the previous store stays whole
    good = open(path, "rb").read()
    import backend.rag.atomic_state as AS
    real_replace = AS.os.replace
    AS.os.replace = lambda *a, **k: (_ for _ in ()).throw(OSError("power cut"))
    try:
        io.open(d["path"], "a", encoding="utf-8").write("Model: Z\n")
        d2 = dict(d, sha256=B.sha(d["path"]))
        try:
            ES.build_shadow(cid, [d2])
            check("interrupted write raises", False)
        except OSError:
            check("interrupted write raises", True)
    finally:
        AS.os.replace = real_replace
    check("interrupted write leaves the previous store intact", open(path, "rb").read() == good)
    check("no temp file left behind", not [f for f in os.listdir(os.path.dirname(path)) if f.endswith(".tmp")])
    s = ES.build_shadow(cid, [d2])
    check("next build recovers", s["stats"]["built"] == ["r.txt"] and _j.load(open(path, encoding="utf-8"))["claim_id"] == cid)
    # concurrent writers: one whole, valid store at the end, nobody crashes
    errs = []
    docs = [_txt("w%d.txt" % i, "Amount: %d\n" % i, folder) for i in range(4)]

    def writer(i):
        try:
            ES.build_shadow("CONC-1", docs[: 1 + i % 4], fields={"k%d" % i: "v"}, prov={"k%d" % i: {"source": "manual"}})
        except Exception as e:      # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    data = _j.load(open(ES.store_path("CONC-1"), encoding="utf-8"))
    check("concurrent writers: no error", not errs, errs)
    check("concurrent writers: one valid store", data["claim_id"] == "CONC-1" and isinstance(data["documents"], dict))
    check("concurrent writers: no authority lost", sorted(o["fact_key"] for o in data["overrides"])
          == sorted("k%d" % i for i in range(8)), data["overrides"])
    # the file changes between its hash and its read: never cached as the hashed content
    race = _txt("race.txt", "Amount: 1\n", folder)
    real_nf = ES.native_facts

    def changing(*a, **k):
        r = real_nf(*a, **k)
        io.open(race["path"], "a", encoding="utf-8").write("Amount: 2\n")
        return r
    ES.native_facts = changing
    try:
        s = ES.build_shadow("RACE-1", [race])
    finally:
        ES.native_facts = real_nf
    check("content changed during read -> not stored", s["stats"]["changed_during_read"] == ["race.txt"]
          and "race.txt" not in s["documents"])
    s = ES.build_shadow("RACE-1", [dict(race, sha256=B.sha(race["path"]))])
    check("next build reads the new content", s["stats"]["built"] == ["race.txt"])
    # selective rebuild / removal / reuse
    a, b2 = _txt("a.txt", "Amount: 1\n", folder), _txt("b.txt", "Model: Q\n", folder)
    ES.build_shadow("SEL-1", [a, b2])
    io.open(b2["path"], "a", encoding="utf-8").write("Make: K\n")
    b2 = dict(b2, sha256=B.sha(b2["path"]))
    s = ES.build_shadow("SEL-1", [a, b2])
    check("changed document selectively rebuilt", s["stats"]["built"] == ["b.txt"] and s["stats"]["reused"] == ["a.txt"])
    s = ES.build_shadow("SEL-1", [a])
    check("removed document invalidated", s["stats"]["dropped"] == ["b.txt"]
          and not any(f.source_document == "b.txt" for f in ES.all_facts(s)))


# ── 9. final correction: authority across version invalidation (2026-11-22) ─────
def _age(cid, field, value="previous-version"):
    import json as _j
    path = ES.store_path(cid)
    data = _j.load(open(path, encoding="utf-8"))
    data[field] = value
    open(path, "w", encoding="utf-8").write(_j.dumps(data))


def _doc_fact(store, key="amount"):
    return sorted((f.to_dict() for f in ES.query(store, key=key) if f.extraction_method == "txt_line"),
                  key=lambda d: d["fact_id"])


def t_authority_versions():
    folder = os.path.join(TMP, "authv")
    d = _txt("v.txt", "Amount: 12\nModel: X\n", folder)
    st = lambda s, k="amount": ES.input_status(s, [k])[k]
    for source, state in (("manual", F.MANUAL), ("website_api", F.API)):
        for field in ("evidence_schema_version", "parser_version", "rules_version"):
            cid = "AV-%s-%s" % (source, field)
            s0 = ES.build_shadow(cid, [d], fields={"amount": "99"}, prov={"amount": {"source": source}})
            doc0 = [(x["fact_id"], x["value"], x["verification_state"]) for x in _doc_fact(s0)]
            _age(cid, field)
            s1 = ES.build_shadow(cid, [d])
            tag = "%s x %s" % (source, field)
            check("%s: documentary evidence rebuilt" % tag, s1["stats"]["version_reset"]
                  and s1["stats"]["built"] == ["v.txt"], s1["stats"])
            check("%s: authority survives document-only rebuild" % tag,
                  st(s1)["status"] == "AUTHORITATIVE" and st(s1)["value"] == "99", st(s1))
            check("%s: authority source kept" % tag,
                  [o["verification_state"] for o in s1["overrides"]] == [state], s1["overrides"])
            check("%s: carried reference is current-version" % tag,
                  all(o["evidence_schema_version"] == F.EVIDENCE_SCHEMA_VERSION
                      and o["rules_version"] == F.RULES_VERSION for o in s1["overrides"]))
            check("%s: documentary fact unchanged underneath" % tag,
                  [(x["fact_id"], x["value"], x["verification_state"]) for x in _doc_fact(s1)] == doc0, _doc_fact(s1))
            check("%s: store rewritten under current versions" % tag, s1[field] != "previous-version")
            s2 = ES.build_shadow(cid, [d], clear_overrides=["amount"])
            check("%s: explicit clear removes authority" % tag, not s2["overrides"])
            check("%s: then the document resolves normally" % tag,
                  st(s2)["status"] == "VERIFIED" and st(s2)["value"] == "12", st(s2))
    # same value, provenance changes -- the reference follows the source
    cid = "AV-PROV"
    s = ES.build_shadow(cid, [d], fields={"amount": "99"}, prov={"amount": {"source": "manual"}})
    doc0 = _doc_fact(s)
    s = ES.build_shadow(cid, [d], fields={"amount": "99"}, prov={"amount": {"source": "website_api"}})
    o = s["overrides"]
    check("MANUAL -> API same value: source updated", len(o) == 1 and o[0]["verification_state"] == F.API
          and o[0]["override_ref"]["source"] == "website_api", o)
    s = ES.build_shadow(cid, [d], fields={"amount": "99"}, prov={"amount": {"source": "manual"}})
    o = s["overrides"]
    check("API -> MANUAL same value: source updated", len(o) == 1 and o[0]["verification_state"] == F.MANUAL
          and o[0]["override_ref"]["source"] == "manual", o)
    check("provenance change adds no documentary fact", _doc_fact(s) == doc0)
    check("an unchanged authority is not rewritten", ES.build_shadow(
        cid, [d], fields={"amount": "99"}, prov={"amount": {"source": "manual"}})["stats"]["written"] is False)
    # authority that cannot be re-established -> explicit review, never the documentary value
    import json as _j
    cid = "AV-BROKEN"
    ES.build_shadow(cid, [d], fields={"amount": "99", "model": "M"},
                    prov={"amount": {"source": "manual"}, "model": {"source": "manual"}})
    data = _j.load(open(ES.store_path(cid), encoding="utf-8"))
    data["parser_version"] = "previous-version"
    for o in data["overrides"]:
        if o["fact_key"] == "amount":
            o["override_ref"] = None          # the authority source is no longer readable
    open(ES.store_path(cid), "w", encoding="utf-8").write(_j.dumps(data))
    s = ES.build_shadow(cid, [d])
    check("unreadable authority -> AUTHORITY_REVIEW_REQUIRED, not the document's 12",
          st(s)["status"] == "AUTHORITY_REVIEW_REQUIRED" and st(s)["value"] is None, st(s))
    check("readable sibling authority still carried", st(s, "model")["value"] == "M")
    check("review state survives the next rebuild", st(ES.build_shadow(cid, [d]))["status"] == "AUTHORITY_REVIEW_REQUIRED")
    s = ES.build_shadow(cid, [d], fields={"amount": "101"}, prov={"amount": {"source": "manual"}})
    check("a fresh authoritative value settles the review", st(s)["value"] == "101" and not s["authority_review"])
    data = _j.load(open(ES.store_path(cid), encoding="utf-8"))
    data["overrides"] = "garbage"
    open(ES.store_path(cid), "w", encoding="utf-8").write(_j.dumps(data))
    s = ES.build_shadow(cid, [d])
    check("unreadable override list -> every key needs review", s["authority_review"] == ["*"]
          and st(s)["status"] == "AUTHORITY_REVIEW_REQUIRED" and st(s, "model")["status"] == "AUTHORITY_REVIEW_REQUIRED")
    s = ES.build_shadow(cid, [d], clear_overrides=True)
    check("explicit clear-all ends the review", not s["authority_review"] and st(s)["value"] == "12")
    # foreign claim: preserving authority never crosses claims
    ES.build_shadow("AV/1", [d], fields={"amount": "55"}, prov={"amount": {"source": "manual"}})
    import shutil
    shutil.copy(ES.store_path("AV/1"), ES.store_path("AV_1"))
    _age("AV_1", "parser_version")
    s = ES.build_shadow("AV_1", [d])
    check("foreign store at my path: no authority carried", not s["overrides"] and st(s)["value"] == "12", s["overrides"])
    check("foreign store at my path: no foreign facts", {f.claim_id for f in ES.all_facts(s)} == {"AV_1"})
    check("AV/1 keeps its own authority", st(ES.build_shadow("AV/1", [d]))["value"] == "55")
    # a held store dict from older versions is never read as current
    held = ES.build_shadow("AV-HELD", [d])
    held["parser_version"] = "previous-version"
    check("held stale store -> STORE_VERSION_STALE", st(held)["status"] == "STORE_VERSION_STALE" and st(held)["value"] is None)
    check("empty dict -> STORE_VERSION_STALE", ES.input_status({}, ["amount"])["amount"]["status"] == "STORE_VERSION_STALE")


# ── 10. unreadable vs missing sidecar (2026-11-22) ──────────────────────────────
def t_unreadable_store():
    folder = os.path.join(TMP, "unread")
    d = _txt("u.txt", "Amount: 12\nModel: X\n", folder)
    st = lambda s, k="amount": ES.input_status(s, [k])[k]

    def corrupt(cid, kind):
        path = ES.store_path(cid)
        raw = open(path, "rb").read()
        open(path, "wb").write(raw[: len(raw) // 2] if kind == "truncated" else b"{not json")

    for source, state in (("manual", F.MANUAL), ("website_api", F.API)):
        for kind in ("truncated", "invalid"):
            tag = "%s / %s JSON" % (source, kind)
            cid = "UR-%s-%s" % (source, kind)
            s0 = ES.build_shadow(cid, [d], fields={"amount": "99"}, prov={"amount": {"source": source}})
            doc0 = [(x["fact_id"], x["value"]) for x in _doc_fact(s0)]
            check("%s: authoritative before" % tag, st(s0)["value"] == "99")
            corrupt(cid, kind)
            s1 = ES.build_shadow(cid, [d])
            check("%s: never VERIFIED 12 after an unreadable store" % tag,
                  st(s1)["status"] == "AUTHORITY_REVIEW_REQUIRED" and st(s1)["value"] is None, st(s1))
            check("%s: uncertainty is global (every key)" % tag, s1["authority_review"] == ["*"]
                  and st(s1, "model")["status"] == "AUTHORITY_REVIEW_REQUIRED")
            check("%s: no authority invented" % tag, not s1["overrides"])
            check("%s: documents rebuilt underneath" % tag, s1["stats"]["built"] == ["u.txt"]
                  and [(x["fact_id"], x["value"]) for x in _doc_fact(s1)] == doc0)
            check("%s: review persists on the next rebuild" % tag,
                  st(ES.build_shadow(cid, [d]))["status"] == "AUTHORITY_REVIEW_REQUIRED")
            s2 = ES.build_shadow(cid, [d], fields={"amount": "99"}, prov={"amount": {"source": source}})
            check("%s: fresh authority resolves that key" % tag, st(s2)["status"] == "AUTHORITATIVE"
                  and st(s2)["value"] == "99" and [o["verification_state"] for o in s2["overrides"]] == [state])
            check("%s: keys with no fresh authority stay in review" % tag,
                  st(s2, "model")["status"] == "AUTHORITY_REVIEW_REQUIRED")
            s3 = ES.build_shadow(cid, [d], clear_overrides=True)
            check("%s: explicit clear ends the review" % tag, not s3["authority_review"] and not s3["overrides"])
            check("%s: then documentary evidence resolves" % tag,
                  st(s3)["status"] == "VERIFIED" and st(s3)["value"] == "12"
                  and st(s3, "model")["value"] == "X")
            # '*' is not a key: only clear_overrides=True (or fresh authority per key) ends it
            corrupt(cid, kind)
            s4 = ES.build_shadow(cid, [d], clear_overrides=["amount"])
            check("%s: a single-key clear does not end global uncertainty" % tag,
                  st(s4, "model")["status"] == "AUTHORITY_REVIEW_REQUIRED")
    # genuinely missing -> fresh, no review
    s = ES.build_shadow("UR-MISSING", [d])
    check("missing store: fresh, no authority review", s["authority_review"] == [] and st(s)["status"] == "VERIFIED"
          and st(s)["value"] == "12" and not s["stats"]["version_reset"])
    os.remove(ES.store_path("UR-MISSING"))
    s = ES.build_shadow("UR-MISSING", [d])
    check("deleted store: fresh again, no review", s["authority_review"] == [] and st(s)["value"] == "12")
    # foreign data never reused, unreadable or not
    ES.build_shadow("UR/1", [d], fields={"amount": "55"}, prov={"amount": {"source": "manual"}})
    import shutil
    shutil.copy(ES.store_path("UR/1"), ES.store_path("UR_1"))
    s = ES.build_shadow("UR_1", [d])
    check("foreign readable store: nothing reused", not s["overrides"] and {f.claim_id for f in ES.all_facts(s)} == {"UR_1"})
    corrupt("UR_1", "invalid")
    s = ES.build_shadow("UR_1", [d])
    check("unreadable store at my path: review, no foreign authority", s["authority_review"] == ["*"]
          and not s["overrides"] and {f.claim_id for f in ES.all_facts(s)} == {"UR_1"})
    check("owner claim unaffected", st(ES.build_shadow("UR/1", [d]))["value"] == "55")


def t_no_network():
    check("zero network attempts", not [a for a in B.ATTEMPTS if a.startswith("network:")], B.ATTEMPTS)
    check("zero live storage writes", not [a for a in B.ATTEMPTS if a.startswith("live_write:")], B.ATTEMPTS)
    check("only the current path's OCR entries were stopped",
          {a.split(":")[0] for a in B.ATTEMPTS} <= {"ocr.extract_pdf_text", "ocr.extract_image_text"}, B.ATTEMPTS)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for t in (t_contract, t_capabilities, t_accuracy, t_evidence, t_hook, t_upload, t_api_base,
              t_claim_isolation, t_authority_survives, t_comparison, t_identity, t_cache_robustness,
              t_authority_versions, t_unreadable_store, t_no_network):
        t()
    print("%d checks, %d failed" % (PASS + FAIL, FAIL))
    sys.exit(1 if FAIL else 0)
