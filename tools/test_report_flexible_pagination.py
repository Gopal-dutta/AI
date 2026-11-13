"""Flexible page flow of the report narrative sections, offline.

A section starts in whatever space the page has left and flows on: a page is
never left mostly blank because the NEXT section (or one long paragraph of it)
was moved whole to the next page. Layout only -- the renderers must stay
lossless (every paragraph / bullet / subsection of the model is printed, in
order, word for word).

Synthetic Fire models go through the REAL _render_docx / _render_pdf (only the
composer is replaced by the fixture's model). Checks:
  * DOCX structure (document.xml): one table ROW per paragraph / bullet /
    subsection title -- never one giant body cell; no w:cantSplit (the one
    exception, 2026-10-22: a Sum Insured schedule -- Word ignores keep-lines inside
    a nested cell, so each entry of a few lines and, when the whole schedule is
    short, its SUM INSURED row are kept whole: never a mostly blank page), no exact
    w:trHeight, no pageBreakBefore, no page-break run; keep-with-next only ties
    a row to the one row below it (never a chain through a section);
  * lossless text in DOCX and PDF;
  * page use (the ReportLab PDF always; the DOCX through a LOCAL Word install
    when present, FLEX_PAGINATION_WORD=0 skips it): no page between the first
    and the last leaves > 35% of its body empty, and POLICY PURVIEW starts on
    the page the last observation ends on whenever >= 35 mm is left there;
  * no section heading, subsection title or "Quote" ends a page alone;
  * an Engineering report with the same long content (case I).

Zero provider / network calls: the socket layer and every router entry point
are poisoned.
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import os
import re
import socket
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

CHECKS = 0
FAILS = []
NET = {"calls": 0}
MM = 72 / 25.4


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("  FAIL", msg)


def _offline():
    def boom(*a, **k):
        NET["calls"] += 1
        raise RuntimeError("network / provider call attempted in an offline layout test")
    socket.socket.connect = boom
    socket.create_connection = boom
    import backend.env_loader as EL
    EL.load_project_env = lambda *a, **k: None      # .env would reclaim REPORTS_DIR
    from backend.llm import router as RT
    for name in ("_cloud_complete", "_openai_complete", "_claude_complete"):
        if hasattr(RT, name):
            setattr(RT, name, boom)


OUT = Path(tempfile.mkdtemp(prefix="flexpage_"))
os.environ["REPORTS_DIR"] = str(OUT)
_offline()
from backend.api import report as R          # noqa: E402
os.environ["REPORTS_DIR"] = str(OUT)

WORDS = ("burnt", "scorched", "smoke-stained", "heat-affected", "soot-covered",
         "water-damaged", "partially melted", "discoloured")


def sent(tag, n, length):
    """A deterministic sentence run of about `length` characters, `tag` first."""
    out, i = [f"{tag}:"], 0
    while sum(len(w) + 1 for w in out) < length:
        out.append(f"the stock at rack {n}-{i} was found {WORDS[(n + i) % len(WORDS)]} "
                   f"and was set aside for inspection.")
        i += 1
    return " ".join(out)


BASE = R.compose_fire_ila({"department": "Fire", "report_type": "ILA", "sub_type": "Fire",
                           "raw_fields": {"ref_no": "SYN/FLEX/0001"}})


def fire_model(nature, obs, purview, statement=None):
    """BASE with the narrative replaced: nature = paragraphs, obs = bullets,
    purview = paragraph lists per subsection, statement = quote lines."""
    m = copy.deepcopy(BASE)
    secs = []
    for s in m["sections"]:
        if s.get("key") == "nature":
            if statement is not None:
                secs.append({"kind": "statement", "key": "statement",
                             "title": "STATEMENT OF EYEWITNESS",
                             "intro": "The statement of the security guard was recorded as under:",
                             "quote": statement})
            s = dict(s, paras=nature)
        elif s.get("key") == "observations":
            s = {"kind": "bullets", "key": "observations", "title": s["title"], "items": obs}
        elif s["kind"] == "subsections":
            s = dict(s, subsections=[dict(sub, paras=purview[i])
                                     for i, sub in enumerate(s["subsections"])])
        secs.append(s)
    m["sections"] = secs
    return m


def render(model, name):
    R.compose_fire_ila = lambda report, _m=model: copy.deepcopy(_m)
    rep = {"department": "Fire", "report_type": "ILA", "sub_type": "Fire",
           "case_id": name, "raw_fields": {"ref_no": "SYN/FLEX/0001"}, "sections": {}}
    d = Path(R._render_docx(rep, name))
    p = Path(R._render_pdf(rep, name))
    # the canonical file name is per ref, so give every case its own copy
    dd, pp = OUT / f"{name}.docx", OUT / f"{name}.pdf"
    d.replace(dd)
    p.replace(pp)
    return dd, pp


def norm(s):
    return re.sub(r"[\s•◦]+", "", str(s))


# ── DOCX structure ─────────────────────────────────────────────────────────
def docx_tables(path):
    """{heading title: [row, ...]} with each row's text + pagination flags."""
    from docx import Document
    from docx.oxml.ns import qn
    out = {}
    for t in Document(str(path)).tables:
        rows = []
        for r in t.rows:
            trPr = r._tr.trPr
            hr = [] if trPr is None else trPr.findall(qn("w:trHeight"))
            ps = [p for c in r.cells for p in c.paragraphs]
            rows.append({
                "text": "\n".join(p.text for p in ps),
                "keep_next": any(p.paragraph_format.keep_with_next for p in ps),
                "cant_split": trPr is not None and trPr.find(qn("w:cantSplit")) is not None,
                "exact_h": any(h.get(qn("w:hRule")) == "exact" for h in hr),
                "page_before": any(p.paragraph_format.page_break_before for p in ps),
            })
        if rows:
            out.setdefault(rows[0]["text"].strip(), rows)
    return out


def expected_rows(sec):
    if sec["kind"] == "paras":
        return list(sec["paras"])
    if sec["kind"] == "bullets":
        return list(sec["items"])
    if sec["kind"] == "statement":
        return [sec["intro"], "Quote"] + list(sec["quote"]) + ["Unquote"]
    out = []
    for sub in sec["subsections"]:
        out += [f"{sub['num']} {sub['title']}:"] + list(sub["paras"])
    return out


def barred_rows(path):
    """(nested?, the row's text) of every row barred from breaking across pages."""
    from docx import Document
    from docx.oxml.ns import qn
    out = []
    for tr in Document(str(path)).element.body.iter(qn("w:tr")):
        trPr = tr.find(qn("w:trPr"))
        if trPr is not None and trPr.find(qn("w:cantSplit")) is not None:
            out.append((any(a.tag == qn("w:tc") for a in tr.iterancestors()),
                        "".join(t.text or "" for t in tr.iter(qn("w:t"))).strip()))
    return out


def p1_frames(path):
    """1 when the Fire page-1 photograph FRAME is there -- the textless one-cell table right
    after the POLICY TYPE & NO. box: a picture cell of exact height, not a text row."""
    from docx import Document
    from docx.oxml.ns import qn
    tabs = Document(str(path)).tables
    txt = lambda t: "".join(x.text or "" for x in t._tbl.iter(qn("w:t")))
    i = next((i for i, t in enumerate(tabs) if "POLICY TYPE & NO." in txt(t)), None)
    t = tabs[i + 1] if i is not None and i + 1 < len(tabs) else None
    return int(t is not None and len(t.rows) == 1 and len(t.columns) == 1 and not txt(t).strip())


def check_docx(model, path, label):
    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    ok('w:type="page"' not in xml, f"{label}: no explicit page-break run")
    ok("<w:pageBreakBefore" not in xml, f"{label}: no pageBreakBefore")
    frame = p1_frames(path)
    ok(frame == 1, f"{label}: the page-1 photograph frame is there (2026-10-23)")
    barred = barred_rows(path)
    ok(all(nested or text.startswith("SUM INSURED") for nested, text in barred if (nested, text) != (False, ""))
       and sum(1 for b in barred if b == (False, "")) == frame,
       f"{label}: no row is barred from breaking across pages but a Sum Insured schedule's and the "
       f"page-1 photograph frame's {[t[:40] for n, t in barred if not n]}")
    ok(xml.count('w:hRule="exact"') == frame, f"{label}: no exact row height but the page-1 photograph frame's")
    tabs = docx_tables(path)
    for sec in model["sections"]:
        if sec["kind"] == "table":
            continue
        rows = tabs.get(sec["title"])
        ok(rows is not None, f"{label}: section {sec['title']} rendered")
        if rows is None:
            continue
        exp = expected_rows(sec)
        body = rows[1:]
        ok(len(body) == len(exp),
           f"{label}: {sec['title']} has one physical row per unit ({len(body)} vs {len(exp)})")
        ok([norm(r["text"]) for r in body] == [norm(x) for x in exp],
           f"{label}: {sec['title']} text lossless and in order")
        run = best = 0
        for r in rows:
            run = run + 1 if r["keep_next"] else 0
            best = max(best, run)
        ok(best <= 2, f"{label}: {sec['title']} keep-with-next never chains (longest {best})")
        ok(not any(r["cant_split"] or r["exact_h"] or r["page_before"] for r in rows),
           f"{label}: {sec['title']} rows flow (no cantSplit / exact height / break before)")


# ── page use ───────────────────────────────────────────────────────────────
def page_blocks(pdf):
    """Per page: the body text blocks (running header, logo, footer excluded)
    plus the page's body top / bottom."""
    import fitz
    pages = []
    for pg in fitz.open(str(pdf)):
        H = pg.rect.height
        blocks = [b for b in pg.get_text("blocks") if b[6] == 0 and b[4].strip()]
        foot = [b for b in blocks if re.match(r"^\s*Page \d+ of \d+\s*$", b[4])]
        head = [b for b in blocks if b[3] < 30 * MM and "SYN/FLEX/0001" in b[4]]
        body = [b for b in blocks if b not in foot and b not in head]
        top = max((b[3] for b in head), default=15 * MM)
        bot = min((b[1] for b in foot), default=H - 12 * MM) - 2
        pages.append({"pg": pg, "body": sorted(body, key=lambda b: b[1]), "top": top, "bot": bot})
    return pages


def tails(pages):
    out = []
    for p in pages:
        last = max((b[3] for b in p["body"]), default=p["top"])
        out.append(round(100 * (p["bot"] - last) / (p["bot"] - p["top"])))
    return out


def check_pages(pdf, label, n_obs=None, model=None):
    pages = page_blocks(pdf)
    tl = tails(pages)
    print(f"  {label}: {len(pages)} pages, unused tail % per page {tl}")
    if model:                                   # a heading never ends a page alone
        heads = {"Quote"} | {s["title"] for s in model["sections"]}
        heads |= {f"{sub['title']}:" for s in model["sections"] if s["kind"] == "subsections"
                  for sub in s["subsections"]}
        for i, p in enumerate(pages[:-1]):
            last = p["body"][-1][4].strip().splitlines()[-1].strip() if p["body"] else ""
            ok(last not in heads, f"{label}: {last!r} orphaned at the foot of page {i + 1}")
    for i in range(1, len(pages) - 1):              # page 1 is designed; the last ends
        nxt = pages[i + 1]["body"]
        first = nxt[0][4].strip() if nxt else ""
        if first.startswith("Issued Without Prejudice"):
            continue                                  # the sign-off is kept whole
        ok(tl[i] <= 35, f"{label}: page {i + 1} leaves {tl[i]}% blank before {first[:40]!r}")
    if n_obs:
        tok = f"OBS-{n_obs:02d}:"
        hit = [i for i, p in enumerate(pages) if p["pg"].search_for(tok)]
        pur = [i for i, p in enumerate(pages) if p["pg"].search_for("POLICY PURVIEW")]
        ok(bool(hit) and bool(pur), f"{label}: last observation and POLICY PURVIEW printed")
        if hit and pur:
            i = hit[0]
            # the end of the last observation = the lowest body block on that page
            # before POLICY PURVIEW (or the page's lowest when Purview moved on)
            p = pages[i]
            py = [r.y0 for r in p["pg"].search_for("POLICY PURVIEW")]
            ends = [b[3] for b in p["body"] if not py or b[3] <= min(py)]
            left_mm = (p["bot"] - max(ends, default=p["top"])) / MM
            same = pur[0] == i or (pur[0] == i + 1 and left_mm < 35)
            ok(same, f"{label}: POLICY PURVIEW starts on page {i + 1} after the last "
                     f"observation ({left_mm:.0f} mm left), not page {pur[0] + 1}")
            return {"obs_page": i + 1, "purview_page": pur[0] + 1, "left_mm": round(left_mm)}
    return {}


def check_pdf_text(model, pdf, label):
    # body blocks only: a paragraph split across pages has the running footer /
    # header between its halves
    # a footer fitz merged into a body block is removed per block, BEFORE the
    # blocks are joined: stripped after joining, 'Page 6 of 8' + a next page that
    # opens on '41-2' read as 'Page6of841' and ate the paragraph's own digits
    txt = norm("".join(re.sub(r"Page \d+ of \d+|SYN/FLEX/0001", "", b[4])
                       for p in page_blocks(pdf) for b in p["body"]))
    for sec in model["sections"]:
        if sec["kind"] == "table":
            continue
        miss = [x for x in expected_rows(sec) if norm(x) not in txt]
        ok(not miss, f"{label}: PDF prints every unit of {sec['title']} ({len(miss)} missing)")


def word_pdf(docx):
    """The DOCX laid out by a LOCAL Word install (offline), or None."""
    if os.getenv("FLEX_PAGINATION_WORD", "1") == "0":
        return None
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return None
    out = Path(docx).with_suffix(".word.pdf")
    pythoncom.CoInitialize()
    try:
        w = win32com.client.DispatchEx("Word.Application")
    except Exception:
        return None
    try:
        w.Visible = False
        w.DisplayAlerts = 0
        d = w.Documents.Open(str(Path(docx).resolve()), ReadOnly=True, AddToRecentFiles=False)
        d.SaveAs2(str(out.resolve()), FileFormat=17)
        d.Close(False)
    finally:
        w.Quit()
    return out


# ── fixtures ───────────────────────────────────────────────────────────────
def obs(n, length=260):
    return [sent(f"OBS-{i:02d}", i, length) for i in range(1, n + 1)]


def purview(k, length=420):
    return [[sent(f"PV{s}-{j}", s * 10 + j, length) for j in range(1, k + 1)] for s in range(1, 7)]


def nature(k, length=700):
    return [sent(f"NAT-{j}", j, length) for j in range(1, k + 1)]


CASES = {
    "A_short": fire_model(nature(1, 200), obs(2, 120), purview(1, 150)),
    "B_medium": fire_model(nature(3), obs(14), purview(2)),
    "D_long_purview": fire_model(nature(2), obs(6), purview(4, 700)),
    "E_removed": fire_model(nature(1), obs(7), purview(1)),
    "F_added": fire_model(nature(3), obs(28), purview(2)),
    "G_giant_paragraph": fire_model([sent("NAT-1", 1, 9000)], obs(5), purview(1)),
    "H_long_statement": fire_model(nature(1), obs(4), purview(1),
                                   statement=[sent(f"Q-{j}", j, 600) for j in range(1, 16)]),
}
# C: the observations end at every height of a page -- some sweep point leaves
# only one or a few observations on the next page.
for k in range(0, 16):
    CASES[f"C_spill_{k:02d}"] = fire_model(nature(2, 350 + 60 * k), obs(12), purview(2))
# H: the statement's "Quote" at every height of a page
for k in range(0, 12):
    CASES[f"H_quote_{k:02d}"] = fire_model(nature(1, 200), obs(3), purview(1), statement=[
        sent(f"Q-{j}", j, 500) for j in range(1, 4)])
    CASES[f"H_quote_{k:02d}"]["sections"][2]["paras"] = [sent("PRE", 0, 300 + 90 * k)]


def n_obs(m):
    return next(len(s["items"]) for s in m["sections"] if s.get("key") == "observations")


def main():
    metrics = {}
    for name, model in CASES.items():
        print(name)
        d, p = render(model, name)
        check_docx(model, d, f"{name}/docx")
        check_pdf_text(model, p, f"{name}/pdf")
        metrics[name] = {"pdf": check_pages(p, f"{name}/pdf", n_obs(model), model)}
        metrics[name]["pdf_pages"] = len(page_blocks(p))
        sweep = name.startswith(("C_spill_", "H_quote_"))
        word = None if sweep and int(name[-2:]) % 4 else word_pdf(d)
        if word:
            metrics[name]["word"] = check_pages(word, f"{name}/word", n_obs(model), model)
            metrics[name]["word_pages"] = len(page_blocks(word))
    # E / F: removed content moves later content up, added content adds pages
    ok(metrics["E_removed"]["pdf_pages"] <= metrics["B_medium"]["pdf_pages"],
       "E: removing content never adds pages")
    ok(metrics["F_added"]["pdf_pages"] >= metrics["B_medium"]["pdf_pages"],
       "F: doubling the observations flows onto more pages")
    print("engineering")
    check_engineering()
    ok(NET["calls"] == 0, "zero provider / network calls")
    print(f"\n{CHECKS - len(FAILS)} / {CHECKS} checks passed")
    if FAILS:
        sys.exit(1)


def check_engineering():
    """Case I: an Engineering ILA / FSR with long narrative fields, only to
    see whether it has the same defect (pages left mostly blank)."""
    raw = {
        "ref_no": "SYN/FLEX/0001", "insured_name": "Example Works Ltd",
        "insurer": "Example General Insurance Co Ltd\n2 Example Street, Example City - 000000",
        "policy_no": "EX/0000/0000/00000000", "date_of_loss": "24-07-2026",
        "ila_occurrence": "\n".join("• " + x for x in obs(20, 300)),
        "incident_in_brief": "\n\n".join(nature(3)),
        "cause_of_loss": "\n\n".join(nature(2, 900)),
        "nature_extent_of_damage": "\n\n".join(nature(4)),
        "observation_and_findings": "\n".join("• " + x for x in obs(18, 300)),
    }
    for rtype in ("ILA", "FSR"):
        rep = {"report_type": rtype, "sub_type": "Solar", "department": "Engineering",
               "case_id": "SYN_FLEX_ENG", "raw_fields": R._apply_fmt(dict(raw)),
               "sections": {}, "generated_at": "01-01-2026"}
        p = Path(R._render_pdf(rep, "SYN_FLEX_ENG"))
        d = Path(R._render_docx(rep, "SYN_FLEX_ENG"))
        pp, dd = OUT / f"I_eng_{rtype}.pdf", OUT / f"I_eng_{rtype}.docx"
        p.replace(pp)
        d.replace(dd)
        xml = zipfile.ZipFile(dd).read("word/document.xml").decode("utf-8")
        ok("<w:cantSplit" not in xml and 'w:hRule="exact"' not in xml,
           f"I_eng_{rtype}/docx: no cantSplit / exact row height")
        check_pages(pp, f"I_eng_{rtype}/pdf")
        word = word_pdf(dd)
        if word:
            check_pages(word, f"I_eng_{rtype}/word")


if __name__ == "__main__":
    main()
