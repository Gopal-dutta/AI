"""XLSX intake, end to end and offline.

    .xlsx fixture -> upload validation -> extraction -> chunking
                  -> the report-prefetch page scan -> field mapping
                  -> Builder / report data

Spreadsheets are how stock statements, claim bills and quotations arrive, so
"no information is lost" is the whole point: every item, quantity, unit, amount,
date and policy identifier written into the fixture must still be readable at
each stage. Nothing here calls a provider, embeds, or touches the real storage.

    venv\\Scripts\\python.exe tools\\test_xlsx_path.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import os
import re
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "frontend"))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

_checks = 0
_failed: list[str] = []


def ck(cond, msg):
    global _checks
    _checks += 1
    if not cond:
        _failed.append(msg)
        print("  FAIL:", msg)


# Every cell below must survive to the end of the pipeline.
POLICY_ROWS = [
    ("Policy No.", "EX/XL/0000/00000001"),
    ("Type of Policy", "Burglary Insurance Policy"),
    ("Policy Period", "01/04/2026 to 31/03/2027"),
    ("Date of Loss", "12/07/2026"),
    ("Sum Insured", "5721331.00"),
]
ITEM_ROWS = [
    # item, specification, quantity, unit, rate, amount
    ("Zqxitem Alpha Griller", "Model ZG-220, stainless", "4", "Nos.", "18500", "74000"),
    ("Zqxitem Beta Induction", "Model ZB-15, 2000 W", "2", "Nos.", "9400", "18800"),
    ("Zqxitem Gamma Notebook", "Model ZN-7, 14 inch", "1", "Pc.", "61250", "61250"),
    ("Zqxitem Delta Cable", "4 sq mm, armoured", "120", "Mtr.", "310", "37200"),
]
CELLS = ([v for _, v in POLICY_ROWS] +
         [c for r in ITEM_ROWS for c in r])


def make_xlsx(path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Policy Summary"
    ws.append(["Field", "Value"])
    for k, v in POLICY_ROWS:
        ws.append([k, v])

    ws2 = wb.create_sheet("Stock Statement")
    ws2.append(["Item", "Specification", "Quantity", "Unit", "Rate", "Amount"])
    for r in ITEM_ROWS:
        ws2.append(list(r))
    ws2.append(["Total", "", "", "", "", "191250"])
    wb.save(path)
    return path


# ── 1. upload validation accepts it (and one allowlist decides) ─────────────
def t_upload_validation():
    from backend.rag.ingestion import ALLOWED_EXTENSIONS
    import backend.api.upload as U
    ck(".xlsx" in ALLOWED_EXTENSIONS, "the extractor's allowlist rejects .xlsx")
    ck(".xlsx" in U.ALLOWED_EXT,
       "POST /api/upload rejects .xlsx (a 400 before anything downstream runs)")
    ck(U.ALLOWED_EXT is ALLOWED_EXTENSIONS or
       set(U.ALLOWED_EXT) == set(ALLOWED_EXTENSIONS),
       "the upload router keeps a SECOND allowlist that can drift again")
    from components.documents import UPLOAD_TYPES
    ck("xlsx" in UPLOAD_TYPES, "the picker does not offer spreadsheets")
    # The prefetch page scan must glob it too, or the report pipeline is blind
    # to a document chat can already read.
    import io as _io
    src = _io.open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"),
                   encoding="utf-8").read()
    ck('"*.xlsx"' in src, "_get_all_pages does not glob *.xlsx")


# ── 2. extraction: one sheet = one page, nothing lost ──────────────────────
def t_extraction():
    from backend.rag.ingestion import _extract_text_from_file
    tmp = tempfile.mkdtemp()
    p = make_xlsx(os.path.join(tmp, "Stock and policy summary.xlsx"))
    docs = _extract_text_from_file(p)
    ck(len(docs) == 2, f"expected one page per sheet, got {len(docs)}")
    pages = {d.metadata.get("page"): d.text for d in docs}
    ck(set(pages) == {1, 2}, f"page numbers wrong: {sorted(pages)}")
    for d in docs:
        ck(d.metadata.get("file_name") == "Stock and policy summary.xlsx",
           "file name lost from the metadata (a citation could not name it)")
    all_text = "\n".join(pages.values())
    for cell in CELLS:
        ck(cell in all_text, f"cell {cell!r} lost in extraction")
    ck("[Sheet: Policy Summary]" in all_text and
       "[Sheet: Stock Statement]" in all_text,
       "sheet names lost (a cited value has no location)")
    # The " | " join is what every downstream label regex expects.
    ck("Policy No. | EX/XL/0000/00000001" in all_text,
       "a label and its value did not arrive on one flattened row")
    ck("Zqxitem Alpha Griller | Model ZG-220, stainless | 4 | Nos." in all_text,
       "an item row lost its specification / quantity / unit grouping")
    return p, docs


# ── 3. chunking stays verbatim ─────────────────────────────────────────────
def t_chunking():
    from backend.rag.ingestion import _chunk_documents
    p, docs = t_extraction()
    chunks = _chunk_documents(docs)
    ck(chunks, "the spreadsheet produced no chunks")
    body = "\n".join(c.text for c in chunks)
    for cell in CELLS:
        ck(cell in body, f"cell {cell!r} lost in chunking")
    # Rule-based and verbatim: every chunk is a substring of its own page once
    # whitespace is collapsed. The chunker normalises line breaks to spaces for
    # EVERY format, so that is the comparison; no cell text is rewritten.
    import re as _re

    def _flat(s):
        return _re.sub(r"\s+", " ", str(s)).strip()

    pages = {d.metadata.get("page"): _flat(d.text) for d in docs}
    for c in chunks:
        pg = c.metadata.get("page")
        ck(_flat(c.text) in pages.get(pg, ""),
           f"chunk on page {pg} is not a verbatim substring of the sheet")


# ── 4. the report pipeline's page scan reads it ─────────────────────────────
def t_prefetch_pages():
    from backend.rag.report_prefetch import _get_all_pages
    tmp = tempfile.mkdtemp()
    sid = "EX_XLSX_0000"
    os.makedirs(os.path.join(tmp, sid), exist_ok=True)
    make_xlsx(os.path.join(tmp, sid, "Stock statement.xlsx"))
    os.environ["UPLOAD_DIR"] = tmp
    pages = _get_all_pages(sid)
    ck(pages, "_get_all_pages found nothing in a session holding one .xlsx")
    # (file, page, text) triples — the shape the whole report pipeline reads.
    ck(all(isinstance(t, tuple) and len(t) == 3 for t in pages),
       "the spreadsheet's pages did not arrive as (file, page, text)")
    ck({t[1] for t in pages} == {1, 2},
       f"expected both sheets as pages, got {sorted({t[1] for t in pages})}")
    txt = "\n".join(str(t[2]) for t in pages)
    for cell in CELLS:
        ck(cell in txt, f"cell {cell!r} never reached the report pipeline")


# ── 5. field mapping + Builder/report data ─────────────────────────────────
def t_fields_and_report():
    """The spreadsheet's own values, mapped as the repo filler maps them, reach
    the Builder payload and BOTH renderers. The MAPPING is what is under test:
    the structured extraction that normally produces the repo blob is a model
    call, so the blob is supplied here (offline), never invented downstream."""
    import importlib
    import fitz
    from docx import Document as DocxDocument
    import backend.env_loader as _el

    from backend.rag.repo_fill import fill_exact_fields

    from _case_fixture import make_repo

    # The repo blob an extraction pass would hand over for this spreadsheet.
    repo = make_repo({"Stock statement.xlsx": {
        "doc_type": "POLICY",
        "fields": {
            "policy_no": "EX/XL/0000/00000001",
            "type_of_policy": "Burglary Insurance Policy",
            "date_of_loss": "12/07/2026",
            "item_quantities": [
                {"category": "Cooking appliances", "name": i[0],
                 "specification": i[1], "quantity": i[2], "unit": i[3]}
                for i in ITEM_ROWS],
        },
    }})
    # A stock statement alone establishes inventory, never affected property.
    from backend.rag.repo_fill import pick_loss_item_list
    ck(pick_loss_item_list(repo) is None, 'inventory alone must not become damage')
    # Independent formal claim linkage makes these particular rows affected.
    claimed = {"doc_type": "GENERAL", "fields": {"item_quantities": [
        {"category": "Cooking appliances", "name": i[0], "condition": "Reported stolen",
         "specification": i[1], "quantity": i[2], "unit": i[3]} for i in ITEM_ROWS]}}
    repo = make_repo(dict(repo['documents'], **{'Formal claim.txt': claimed}))
    fields, prov = {}, {}
    fill_exact_fields(repo, fields, prov)
    ck(fields.get("policy_no") == "EX/XL/0000/00000001",
       f"policy number from the spreadsheet not mapped: {fields.get('policy_no')!r}")
    ck(str(fields.get("type_of_policy", "")).strip().lower().startswith("burglary"),
       f"policy type not mapped: {fields.get('type_of_policy')!r}")
    spec = str(fields.get("affected_items_specification", "")
               or fields.get("item_quantity", ""))
    for it in ITEM_ROWS:
        for part in (it[0], it[1], it[2], it[3]):
            ck(part in spec,
               f"item detail {part!r} lost between the spreadsheet and the "
               f"affected-items field")
    for k, v in prov.items():
        ck(isinstance(v, dict) and v.get("source"),
           f"field {k} arrived with no provenance")

    # And into the report: Builder payload + PDF + DOCX.
    tmp = tempfile.mkdtemp()
    os.environ["REPORTS_DIR"] = tmp
    _orig = _el.load_project_env
    _el.load_project_env = lambda *a, **k: None
    try:
        import backend.api.report as R
        importlib.reload(R)
        from backend.rag.report_schema import get_schema
        raw = dict(fields)
        raw.setdefault("insured", "Example Traders Private Limited\n1 Road")
        raw.setdefault("insurer", "Example General Insurance Co Ltd\n2 Street")
        raw.setdefault("policy_period", "01/04/2026 to 31/03/2027")
        raw.setdefault("ref_no", "EX/TEST/0000/00001")
        rep = R._build_report(R._apply_fmt(dict(raw)), {},
                              get_schema("Engineering", "ILA", "Solar"),
                              "Engineering", "ILA", "Solar")
        rep["case_id"] = "EX_XLSX_0000"
        pdf = R._render_pdf(rep, "EX_XLSX_0000")
        dcx = R._render_docx(rep, "EX_XLSX_0000")
        ptxt = "".join(pg.get_text() for pg in fitz.open(pdf))
        d = DocxDocument(dcx)
        dtxt = "\n".join(p.text for p in d.paragraphs)

        def _tbl(tables):
            out = []
            for t in tables:
                for r in t.rows:
                    for c in r.cells:
                        out.append("\n".join(p.text for p in c.paragraphs))
                        out.extend(_tbl(c.tables))
            return out

        dtxt += "\n" + "\n".join(_tbl(d.tables))
        for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
            ck("EX/XL/0000/00000001" in txt,
               f"{name}: the spreadsheet's policy number never printed")
            # whitespace-normalised: a narrow table cell wraps a name across lines
            txt = re.sub(r"\s+", " ", txt)
            for it in ITEM_ROWS:
                ck(it[0] in txt, f"{name}: item {it[0]!r} never printed")
                ck(it[1].split(",")[0] in txt,
                   f"{name}: specification for {it[0]!r} never printed")
                ck(f"{it[2]} {it[3]}" in txt or it[2] in txt,
                   f"{name}: quantity/unit for {it[0]!r} never printed")
    finally:
        _el.load_project_env = _orig


def main():
    for fn in (t_upload_validation, t_extraction, t_chunking,
               t_prefetch_pages, t_fields_and_report):
        try:
            fn()
        except Exception as e:                                  # noqa: BLE001
            import traceback
            traceback.print_exc()
            _failed.append(f"{fn.__name__} raised {e!r}")
    print(f"\n{_checks} checks, {len(_failed)} failed")
    for m in _failed:
        print("  -", m)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
