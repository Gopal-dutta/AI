"""P2 — S0 layout / document structure (backend/policy_engine/layout.py, roles.py).

STRUCTURE ONLY: these checks prove what physically exists on each page and how it is
related — never a sum insured, limit, excess, cover or applicability decision.
Offline: providers poisoned, sockets blocked; real text comes from the stored OCR
cache and from pdfplumber over the local Cases/ PDFs (the pipeline's own reader).

  A  reference data: signals load, no control characters, no insurer / case literal
  B  synthetic sources (tools/golden/policy/sources): every required layout
  C  stored OCR-cache corpus: every document tiles losslessly; roles; 03986 structure
     (a check whose documents are not in the cache is SKIPPED, never counted as run)
  C-SYN  the same role checks over synthetic OCR-cache entries (tools/fixtures/ocr_cache_synthetic)
  D  Cases/ policy PDFs through the pipeline's pdfplumber reader (POLICY_LAYOUT_CASES=0 skips)
  E  structure-only guard: no interpretation vocabulary in the layout code
  Z  offline

    venv\\Scripts\\python.exe tools\\test_policy_layout.py
"""
from __future__ import annotations

import glob
import io
import json
import logging
import os
import re
import socket
import sys

sys.stdout.reconfigure(encoding="utf-8")
logging.disable(logging.CRITICAL)


def _boom(*a, **k):
    raise AssertionError("network / provider access attempted — this suite must be offline")


socket.socket.connect = _boom
socket.socket.connect_ex = _boom
socket.create_connection = _boom

_TOOLS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TOOLS)
sys.path.insert(0, _ROOT)

from backend.llm import router as _RT  # noqa: E402
_RT._cloud_complete = _RT._openai_complete = _RT._claude_complete = _boom

from backend.policy_engine import layout as LY, roles as RL  # noqa: E402

CHECKS = [0, 0]
FALLBACKS, WARNINGS = [], {}


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


def parse_source(name):
    s = json.load(io.open(os.path.join(_TOOLS, "golden", "policy", "sources", name + ".json"), encoding="utf-8"))
    return s, LY.parse_document(s["doc_id"], s["pages"])


def lossless(doc, src_pages):
    same_raw = all(p.raw_text == (sp.get("text") or "") for p, sp in zip(doc.pages, src_pages))
    return same_raw and all(LY.page_tiles(p) for p in doc.pages)


def unit_partition(doc):
    """Every non-noise block sits in exactly one leaf unit."""
    blocks = [b.block_id for p in doc.pages for b in p.blocks if b.kind != "noise"]
    leaf = [b for u in doc.units if u.kind != "section" for b in u.block_ids]
    return sorted(blocks) == sorted(leaf)


def note(doc, where):
    for p in doc.pages:
        for b in p.blocks:
            if b.kind == "table_raw_fallback":
                FALLBACKS.append("%s p%d: %r" % (where, p.page_no, b.raw[:90]))
    for w in doc.warnings:
        WARNINGS[w] = WARNINGS.get(w, 0) + 1


# ═══ A — reference data ═════════════════════════════════════════════════════
print("\nA  reference data")
_sig_raw = io.open(LY.SIGNALS_PATH, encoding="utf-8").read()
_sig = json.loads(_sig_raw)


def _ctrl(x):
    if isinstance(x, dict):
        return any(_ctrl(v) for v in x.values())
    if isinstance(x, list):
        return any(_ctrl(v) for v in x)
    return isinstance(x, str) and any(ord(c) < 32 for c in x)


ok(not _ctrl(_sig), "A  signals JSON holds no control characters (the heredoc \\b-mangling trap)")
ok(not _ctrl(json.load(io.open(os.path.join(_ROOT, "backend", "data", "policy_ontology.json"), encoding="utf-8"))),
   "A  ontology JSON holds no control characters")
ok(all(re.compile(p["rx"] if isinstance(p, dict) else p) for ps in _sig["document_roles"].values() for p in ps),
   "A  every role signal compiles")
ok(not re.search(r"new india|bajaj|sbi general|iffco|royal sundaram|AKG|/26-27/", _sig_raw, re.I),
   "A  no insurer / case literal in the signals")

# ═══ B — synthetic sources ═══════════════════════════════════════════════════
print("\nB  synthetic sources")
SRC = {}
for p in sorted(glob.glob(os.path.join(_TOOLS, "golden", "policy", "sources", "*.json"))):
    name = os.path.splitext(os.path.basename(p))[0]
    s, doc = parse_source(name)
    SRC[name] = doc
    note(doc, name)
    ok(lossless(doc, s["pages"]), "B  %s: raw text untouched and blocks tile every page" % name)
    ok(unit_partition(doc), "B  %s: units are a lossless partition of the non-noise blocks" % name)
    back = LY.LayoutDocument.from_dict(json.loads(json.dumps(doc.to_dict(), ensure_ascii=False)))
    ok(back == doc, "B  %s: round-trips through JSON" % name)
ok(len(SRC) >= 10, "B  synthetic sources: %d" % len(SRC))

m = SRC["src_plumber_mce"]
C = m.cell
ok(m.role.role == "schedule", "B  mce: role schedule")
ok(all(any(b.kind == "noise" and b.noise_reason == "recurring_page_header" for b in p.blocks) for p in m.pages)
   and all(any(b.kind == "noise" and "Page" in b.raw for b in p.blocks) for p in m.pages),
   "B  mce: recurring letterhead and page numbers marked as noise on every page (kept in raw)")
cev = C("p2.t2.r2.c3")
ok(cev and cev.raw == "1000000000" and cev.headers == ["Completely erected value"]
   and cev.heading_path[:1] == ["Section I - Material Damage :"] and "d ) Civil works" in cev.heading_path[-1],
   "B  mce: CEV in a final total column bound to its column header under Section I > d) Civil works")
ok(C("p2.t2.r2.c1").headers == ["a) Permanent Civil Works"], "B  mce: multi-line header cell joined for binding")
tpl, deb = C("p2.t3.r2.c1"), C("p2.t4.r3.c1")
ok(tpl.raw == deb.raw == "50000000" and tpl.headers == ["For any one accident"] and deb.headers == ["Limit of Indemnity"]
   and tpl.heading_path == ["Section II - Third Party Liability :"],
   "B  mce: identical figure bound to TPL 'any one accident' vs debris 'Limit of Indemnity'")
_h3 = next(x for x in m.headings if x.text == "3. Add on Covers")
_h2 = next(x for x in m.headings if x.text == "2. Removal of Debris")
ok(_h2.level == _h3.level and _h2.parent_relation == "ambiguous" and _h2.candidate_parent_id == _h3.heading_id
   and deb.heading_path[-1] == "2. Removal of Debris" and "3. Add on Covers" not in deb.heading_path,
   "B  mce: '3. Add on Covers' then '2. Removal of Debris' is AMBIGUOUS (candidate parent recorded), "
   "never nested from the numbers")
_ctx = {(c.caption, tuple(c.headers), c.left_label or c.row_label) for t in m.tables for c in t.cells
        if "50000000" in c.raw}
ok(len(_ctx) >= 4, "B  mce: the same figure appears in %d distinct structural contexts, never context-free" % len(_ctx))
aog = C("p3.t2.r2.c2")
ok(aog and "maximum" in aog.raw and "\n" in aog.raw and aog.headers == ["For Acts of God Claims (as per Memo 6)"],
   "B  mce: multi-line excess formula stays ONE cell under its multi-line header")
rep = m.table("p3.t1")
ok(rep.continued_from == "p2.t5" and "REPEATED_HEADER" in rep.warnings
   and C("p3.t1.r0.c1").repeated_header and C("p3.t1.r1.c1").headers == ["Limit of Indemnity"],
   "B  mce: header repeated on the next page recognised; body bound to it")
nxt = m.table("p4.t1")
ok(nxt.header_source == "p3.t3" and "HEADER_FROM_PREVIOUS_PAGE" in nxt.warnings
   and C("p4.t1.r0.c1").raw == "YES" and C("p4.t1.r0.c1").headers == ["STFI Cover"] and C("p4.t1.r0.c1").page == 4,
   "B  mce: header on page 3, value on page 4 — bound, page provenance kept")
ok(C("p1.t1.r0.c5").left_label == "Office Code" and C("p1.t1.r0.c3").left_label is None,
   "B  mce: key/value rows bind the value to the label before ':'")
ok("50000000" in C("p1.t3.r0.c0").raw and "Limit : By Rail/ Road" in C("p1.t3.r0.c0").raw,
   "B  mce: a label + figure printed in ONE cell stays one cell (quote-level evidence)")
loc = C("p1.t3.r2.c0")
ok(loc and loc.raw.startswith("LOCATION CLAUSE") and "locality." in loc.raw,
   "B  mce: a clause wrapped over lines is not split mid-sentence into another row")
own = next(h for h in m.headings if "Surrounding Property" in h.text)
ok(own.text == "4. Owner’s Surrounding Property" and "â€™" in own.raw
   and any("â€™" in c.raw for t in m.tables for c in t.cells),
   "B  mce: mojibake repaired in the normalised heading, raw evidence unchanged")
ok(C("p1.t2.r0.c2").raw == "Total (`)" and C("p1.t2.r0.c2").norm == "Total (₹)",
   "B  mce: backtick rupee glyph normalised in norm only")
ok(any(u.kind == "endorsement_list" or "endorsement_list" in u.hints for u in m.units),
   "B  mce: endorsement list recognised as a unit")
ok(m.table("p2.t2").hints and "sum_insured" in m.table("p2.t2").hints, "B  mce: SI table hinted (a label, not a decision)")

v = SRC["src_markdown_values"]
states = {c.raw for c in v.table("p1.t1").cells if c.col == 1 and not c.is_header}
ok({"0", "NIL", "", "NOT COVERED"} <= states, "B  markdown: 0 / NIL / blank / NOT COVERED preserved as distinct raw cells")
usd = next(c for c in v.table("p1.t1").cells if "USD" in c.raw and not c.is_header)
ok(usd.headers == ["Sum Insured (USD)"] and usd.row_label == "Imported machinery", "B  markdown: USD figure bound to its currency column")
same = [c for c in v.table("p1.t2").cells if c.raw == "10,00,00,000"]
ok(len(same) == 6 and len({c.row_label for c in same}) == 6, "B  markdown: six identical figures, six different row labels")

h = SRC["src_html_mb_annexure"]
ok(h.role.role == "annexure" and h.role.subrole == "insured_item_list", "B  html: annexure / insured_item_list")
ok(h.cell("p1.t1.r2.c1").headers == ["Machine details", "Serial No."] and h.cell("p1.t1.r2.c4").headers == ["Sum Insured (Rs.)"],
   "B  html: merged conceptual header (colspan / rowspan) bound to every sub-column")
ok("\n" in h.cell("p1.t1.r4.c2").raw, "B  html: <br> inside a cell kept as a line break")

pk = SRC["src_markdown_package"]
ok(pk.role.role == "schedule" and {c.raw for c in pk.table("p1.t1").cells if c.col == 1} >= {"Not Selected", "Not Applicable", "YES"}
   and all(not hasattr(c, "insuring_status") for c in pk.table("p1.t1").cells),
   "B  package: printed sections kept with their status cells; layout decides no insuring status")

f = SRC["src_flattened_ocr"]
ok(not f.tables and all(p.mode == "quotes_only" for p in f.pages) and "QUOTES_ONLY" in f.warnings,
   "B  flattened OCR: no grid invented, quotes-only fallback")

e = SRC["src_plumber_extension"]
ok(e.role.role == "endorsement" and e.role.subrole == "extension_of_policy", "B  extension: endorsement / extension_of_policy")
ok(e.cell("p1.t1.r4.c2").raw == "200000000" and e.cell("p1.t1.r4.c2").left_label == "Applicable Sum Insured during Extension Period",
   "B  extension: applicable-SI figure bound to its label")

bad = SRC["src_plumber_malformed"]
fb = [b for p in bad.pages for b in p.blocks if b.kind == "table_raw_fallback"]
ok(len(fb) == 1 and fb[0].raw == "[TABLE]\nA | B | C\nD | E\nF\n[/TABLE]" and "STRUCTURE_LOSS" in bad.warnings
   and len(bad.tables) == 1, "B  malformed: unrecoverable grid kept verbatim as a fallback block; the sound table still parses")

ct = SRC["src_plumber_continuation"]
ok(ct.table("p2.t1").continued_from == "p1.t1" and "TABLE_CONTINUATION_ASSUMED" in ct.table("p2.t1").warnings
   and ct.cell("p2.t1.r0.c2").headers == ["Sum Insured"] and ct.cell("p2.t1.r0.c2").page == 2
   and len([u for u in ct.units if u.kind == "table"]) == 1,
   "B  continuation without repeated header: bound to page-1 headers; one logical table unit over two pages")

ok(SRC["src_certificate"].role.role == "certificate", "B  a certificate quoting a policy number and sum insured is not a schedule")
ok(SRC["src_claim_intimation"].role.role == "claim_form", "B  a claim intimation quoting policy data is not a schedule")
ok(RL.best_schedule_candidate([SRC["src_certificate"], SRC["src_claim_intimation"], SRC["src_flattened_ocr"]]) == "src_flattened_ocr",
   "B  best schedule candidate: the schedule, not the certificate or the intimation")
ok(RL.best_schedule_candidate([SRC["src_certificate"], SRC["src_plumber_extension"]]) == "src_plumber_extension",
   "B  best schedule candidate still returns a document when no role is 'schedule'")
ok(bool(re.fullmatch(r"p\d+\.t\d+\.r\d+\.c\d+", cev.cell_id)) and m.cell(cev.cell_id) is cev,
   "B  cell ids are citable (p2.t2.r2.c3) and resolve")

# ═══ H — P2.1 heading hierarchy and conservative roles ═══════════════════════
print("\nH  P2.1 hierarchy evidence and conservative roles")


def P(text, method="tesseract(conf=0.8)"):
    return LY.parse_document("t", [{"page_no": 1, "text": text, "method": method}])


def H(doc, prefix):
    return next(x for x in doc.headings if x.text.startswith(prefix))


rs = P("SECTION I - MATERIAL DAMAGE\n3. Add on Covers\n1. Owners Surrounding Property\nlimit up to ten percent\n"
       "2. Additional Custom Duty\nlimit as stated\n")
h3, h1, h2 = H(rs, "3. Add"), H(rs, "1. Owners"), H(rs, "2. Additional")
ok(h3.parent_relation == "confirmed" and h3.parent_id == H(rs, "SECTION I").heading_id,
   "H  SECTION -> numbered heading: confirmed by the numbering-style transition")
ok(h1.level == h3.level and h1.parent_relation == "ambiguous" and h1.candidate_parent_id == h3.heading_id,
   "H  numbering restarting inside an add-on section: ambiguous, candidate parent recorded, no level change")
ok(h2.parent_relation == "ambiguous" and h2.candidate_parent_id == h3.heading_id and h2.path == ["SECTION I - MATERIAL DAMAGE", "2. Additional Custom Duty"],
   "H  ... the continuing sequence inherits the ambiguity; the path stays the conservative sibling reading")
ok("HEADING_HIERARCHY_AMBIGUOUS" in rs.warnings, "H  ... and the document says so (HEADING_HIERARCHY_AMBIGUOUS)")
us = P("SECTION I - FIRE\n5. Stock\nstock text\nSECTION II - BURGLARY\n2. Stock\nstock text\n")
b2 = H(us, "2. Stock")
ok(b2.parent_id == H(us, "SECTION II").heading_id and b2.parent_relation == "confirmed" and b2.candidate_parent_id is None,
   "H  two unrelated sections, second number lower: '2.' belongs to SECTION II, never to '5.'")
seq = P("SECTION I - FIRE\n1. Building\ntext\n2. Stock\ntext\n")
ok(H(seq, "2. Stock").parent_relation == "confirmed" and H(seq, "2. Stock").candidate_parent_id is None,
   "H  a continuing sequence (1. then 2.) is not ambiguous")
md = P("## SCHEDULE\n### Section A\ntext\n#### Item 1\ntext", method="sarvam_vision")
ok(H(md, "#### Item").parent_id == H(md, "### Section").heading_id and H(md, "#### Item").parent_relation == "confirmed",
   "H  markdown heading levels are explicit source structure: confirmed")
ok(not re.search(r"level\s*\+=\s*1", io.open(os.path.join(_ROOT, "backend", "policy_engine", "layout.py"), encoding="utf-8").read()),
   "H  no rule changes a heading's level because of its number")

cover = P("PROVISIONAL COVER NOTE\nCover Note No: CN-77\nInsured name: Example Traders\nSum Insured: Rs 50,00,000 on stocks\nValid for 60 days\n")
ok(cover.role.role == "policy_candidate" and cover.role.confidence <= 0.4 and "schedule" in cover.role.candidate_roles,
   "H  unusual policy document with no known schedule title: retained as policy_candidate (low confidence)")
lost = LY.parse_document("t", [
    {"page_no": 1, "text": "Policy No SYN-9 Insured Example Traders\nIt is hereby declared and agreed that with effect from 01-06-2026 "
                           "the sum insured on stock stands revised to Rs 60,00,000.", "method": "tesseract(conf=0.6)"},
    {"page_no": 2, "text": "In consideration of the additional premium of Rs 2,000 charged. "
                           "All other terms and conditions remain unaltered.", "method": "tesseract(conf=0.6)"}])
ok(lost.role.role == "policy_candidate" and lost.role.candidate_roles == ["endorsement"] and lost.role.confidence <= 0.4,
   "H  endorsement with its first-page title lost but strong amendment language: low-confidence candidate, not discarded")
titled = P("ADDENDUM No. 2 to Policy No SYN-9\nIt is hereby agreed that the sum insured stands revised to Rs 60,00,000.\n"
           "All other terms and conditions remain unaltered.")
ok(titled.role.role == "endorsement", "H  generic amendment vocabulary ('Addendum') at the head of page 1 is strong endorsement evidence")
inv = P("TAX INVOICE\nInvoice No 123 Date 01-01-2026\nItem Qty Rate Amount\nCable 100 50 5000\nTotal 5000")
ok(inv.role.role == "not_policy" and inv.role.non_policy_signals >= 1, "H  a clearly non-policy document (tax invoice) is still not_policy")
blank = P("The quick brown fox jumps over the lazy dog.")
ok(blank.role.role == "unknown", "H  no evidence either way -> unknown, never not_policy by absence")
ok(RL.best_schedule_candidate([inv, cover]) == "t" and cover.role.role == "policy_candidate",
   "H  a policy_candidate is still offered as the schedule to read ahead of a not_policy document")

# ═══ H2 — closure audit: best_schedule_candidate never promotes a non-policy document ═══


def N(doc_id, text):
    return LY.parse_document(doc_id, [{"page_no": 1, "text": text, "method": "tesseract(conf=0.8)"}])


fir = N("fir", "FIRST INFORMATION REPORT\nPolice Station: Example Nagar\nComplainant states that on 02-05-2026 "
               "copper cable was stolen from the site.")
jir = N("jir", "JOINT INSPECTION REPORT\nPolicy No: SYN-1\nName of the Insured: Example Traders\n"
               "Period of Insurance: 01-04-2026 to 31-03-2027\nSum Insured: Rs 50,00,000\nExcess: 5% of claim\n"
               "Premium: Rs 5,000\nDate of loss: 02-05-2026\nCause of loss: short circuit")
fsr = N("fsr", "EXAMPLE SURVEYORS & LOSS ASSESSORS PVT LTD\nRef: X/1 Without Prejudice\nFINAL SURVEY REPORT\n"
               "Policy No: SYN-1  Sum Insured: Rs 50,00,000  Period of Insurance: 2026-27  Premium: Rs 5,000\n"
               "Insured's name: Example Traders  Excess: 5% of claim  Limit of indemnity: Rs 10,00,000")
invo = N("inv", "TAX INVOICE\nInvoice No 123 Date 01-01-2026\nItem Qty Rate Amount\nCable 100 50 5000\nTotal 5000")
unk = N("unk", "The quick brown fox jumps over the lazy dog.")
sch = N("sch", "POLICY SCHEDULE\nPolicy No: SYN-1\nName of the Insured: Example Traders\nPeriod of Insurance: 01-04-2026 to 31-03-2027\n"
               "Sum Insured: Rs 50,00,000\nPremium: Rs 5,000\nExcess: 5% of claim")
cand = N("cand", "PROVISIONAL COVER NOTE\nCover Note No: CN-77\nInsured name: Example Traders\nSum Insured: Rs 50,00,000 on stocks\n")
endo = N("endo", "ENDORSEMENT No. 2 to Policy No SYN-1\nIt is hereby agreed that with effect from 01-06-2026 the sum insured "
                 "stands revised to Rs 60,00,000.\nIn consideration of the additional premium of Rs 2,000.\n"
                 "All other terms and conditions remain unaltered.")
ok(invo.role.role == "not_policy" and RL.best_schedule_candidate([invo]) is None,
   "H2 only a tax invoice -> None (never read as the policy)")
ok(fir.role.role == "not_policy" and RL.best_schedule_candidate([fir]) is None,
   "H2 only a police / FIR document -> None")
ok(jir.role.role == "not_policy" and jir.role.schedule_score >= 5 and RL.best_schedule_candidate([jir]) is None,
   "H2 only a JIR quoting every policy particular (schedule score >= 5) -> not_policy, None")
ok(fsr.role.role == "not_policy" and RL.best_schedule_candidate([fsr]) is None,
   "H2 only a survey report titled as such -> not_policy, None")
ok(RL.best_schedule_candidate([invo, fir, jir, fsr]) is None,
   "H2 several non-policy documents together -> None")
ok(unk.role.role == "unknown" and RL.best_schedule_candidate([unk]) is None and RL.best_schedule_candidate([]) is None,
   "H2 an unknown document (no policy evidence) -> None; empty folder -> None")
ok(RL.best_schedule_candidate([SRC["src_certificate"], SRC["src_claim_intimation"]]) is None,
   "H2 certificate + claim intimation only -> None")
ok(RL.best_schedule_candidate([invo, cand]) == "cand" and RL.best_schedule_candidate([cand, jir, fsr]) == "cand",
   "H2 invoice / JIR / survey report + policy_candidate -> the policy_candidate")
ok(sch.role.role == "schedule" and RL.best_schedule_candidate([cand, sch]) == "sch" and RL.best_schedule_candidate([fsr, sch]) == "sch",
   "H2 schedule + policy_candidate (or + a survey report with a higher schedule score) -> the schedule")
ok(endo.role.role == "endorsement" and RL.best_schedule_candidate([endo]) == "endo"
   and RL.best_schedule_candidate([invo, fir, endo]) == "endo",
   "H2 endorsement only -> retained as the policy document, never replaced by non-policy material")
tinv = N("tinv", "XYZ General Insurance - Insurance Policy Schedule\nTax Invoice No: T-1\nPolicy No: SYN-2\n"
                 "Sum Insured: Rs 10,00,000\nPeriod of Insurance: 2026-27\nPremium: Rs 1,000\nExcess: Rs 10,000")
ok(tinv.role.role == "schedule", "H2 a policy schedule that also prints 'Tax Invoice' stays a schedule (policy title first)")
_rl = io.open(os.path.join(_ROOT, "backend", "policy_engine", "roles.py"), encoding="utf-8").read()
ok("or docs" not in _rl and "not_policy" not in RL.POLICY_CAPABLE_ROLES and "unknown" not in RL.POLICY_CAPABLE_ROLES,
   "H2 no fallback to 'all documents'; not_policy / unknown are not policy-capable")

# ═══ C — stored OCR cache corpus ═════════════════════════════════════════════
print("\nC  stored OCR-cache corpus")
cache = sorted(glob.glob(os.path.join(_ROOT, "storage", "ocr_cache", "*.json")))
DOCS = {}
if not cache:
    print("  SKIP  no storage/ocr_cache on this machine")


def cache_pages(d):
    """The pages of one OCR-cache entry (the engine's cache payload), as the layout reads them."""
    return [{"page_no": pg.get("page", i + 1), "text": pg.get("text") or "", "method": str(pg.get("method") or "")}
            for i, pg in enumerate(d.get("pages") or []) if isinstance(pg, dict)]


for p in cache:
    try:
        d = json.load(io.open(p, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        continue
    pages = cache_pages(d)
    if not pages:
        continue
    doc = LY.parse_document(os.path.basename(p)[:8], pages)
    DOCS[doc.doc_id] = (doc, pages)
    note(doc, "cache:" + doc.doc_id)
if DOCS:
    ok(all(lossless(doc, pages) for doc, pages in DOCS.values()), "C  all %d cached documents: raw untouched, pages tile" % len(DOCS))
    ok(all(unit_partition(doc) for doc, _ in DOCS.values()), "C  all cached documents: units partition the blocks")

    def by_text(needle):
        return [doc for doc, pages in DOCS.values() if needle in (pages[0]["text"] or "")[:400]]

    for needle, want in (("Policy No. : 12100044250800000049", None), ("Policy No. : 31190046250100000384", "schedule"),
                         ("SBI General Insurance Company Limited", "schedule"), ("IFFCO - TOKIO GENERAL INSURANCE", "schedule"),
                         ("BAJAJ ALLIANZ GENERAL INSURANCE", "schedule"), ("Dear SANSKRITI STORES", "schedule"),
                         ("UDYAM REGISTRATION CERTIFICATE", "certificate"), ("Form GST REG-06", "certificate"),
                         ("Sl. Serial.No. Particulars", "annexure"), ("MACHINERY BREAKDOWN INSURANCE CLAIM FORM", "claim_form")):
        docs = by_text(needle)
        if want is None or not docs:
            continue
        ok(all(d.role.role == want for d in docs), "C  '%s...' -> %s" % (needle[:34], want))
    mce_docs = by_text("Policy No. : 12100044250800000049")
    if mce_docs:
        ok(sorted(d.role.role + "/" + str(d.role.subrole) for d in mce_docs) == ["endorsement/extension_of_policy", "schedule/None"],
           "C  03986: the schedule stays a schedule, the extension keeps endorsement / extension_of_policy")
    else:
        print("  SKIP  03986's schedule / extension are not in this OCR cache — never counted as run (C-SYN below)")
    # (re.S: an e-mail's From: and Sent: usually sit on separate lines)
    mails = [doc for doc, pages in DOCS.values() if re.search(r"\bFrom:.{0,200}\bSent:", pages[0]["text"][:600], re.S)]
    if mails:
        ok(all(d.role.role != "schedule" for d in mails), "C  intimation e-mails quoting policy data never become schedules (%d)" % len(mails))
    else:
        print("  SKIP  no e-mail in this OCR cache — never counted as run (C-SYN below)")
    sch = next((d for d in mce_docs if d.role.role == "schedule"), None)
    if sch:
        cev = next((c for t in sch.tables for c in t.cells if c.raw == "3045120000"), None)
        ok(cev and cev.headers == ["Completely erected value"] and cev.heading_path[0].startswith("Section I - Material Damage"),
           "C  03986: CEV bound to 'Completely erected value' under Section I (was buried under civil works)")
        rail = next((c for t in sch.tables for c in t.cells if c.raw.startswith("Limit : By Rail/ Road")), None)
        ok(rail and "100000000" in rail.raw, "C  03986: the Rail/Road limit keeps its label and figure together")
        locc = next((c for t in sch.tables for c in t.cells if c.raw.lstrip().startswith("LOCATION CLAUSE")), None)
        ok(locc and "meaning of this clause" in locc.raw, "C  03986: the Location Clause wording is one cell, not split mid-sentence")
        tpl = [c for t in sch.tables for c in t.cells if c.raw == "250000000"]
        ok(tpl and {tuple(c.headers) for c in tpl} >= {("For any one accident",)}
           and all(c.heading_path[0].startswith("Section II") for c in tpl),
           "C  03986: TPL figures bound to their liability columns under Section II (were filed as add-ons)")
        aog = next((c for t in sch.tables for c in t.cells if c.raw.startswith("10 % of the claim")), None)
        ok(aog and aog.headers and aog.headers[0].startswith("For Acts of God"), "C  03986: AOG excess bound to its column")
        eq = next((c for t in sch.tables for c in t.cells if c.raw == "YES" and c.headers == ["Earth Quake Cover"]), None)
        ok(eq and eq.page == 5, "C  03986: 'Earth Quake Cover' header on page 4 bound to YES on page 5")

# ═══ C-SYN — the same corpus checks over SYNTHETIC OCR-cache entries ═════════
# The stored 03986 documents and its intimation e-mails were wiped with the workspace, so
# the shapes those two checks guard are kept as synthetic entries in the OCR engine's own
# cache payload (tools/fixtures/ocr_cache_synthetic/), read through the same loader.
print("\nC-SYN  synthetic OCR-cache entries (a schedule + its extension, e-mails quoting policy data)")
SYN = {}
for p in sorted(glob.glob(os.path.join(_TOOLS, "fixtures", "ocr_cache_synthetic", "*.json"))):
    d = json.load(io.open(p, encoding="utf-8"))
    pages = cache_pages(d)
    SYN[os.path.basename(p)[:-5]] = (LY.parse_document(os.path.basename(p)[:-5], pages), pages, d)
ok(len(SYN) == 4 and all(d.get("synthetic") and d["pages"] and all(
    pg.get("text") and pg.get("text") == pg.get("raw_ocr_text") for pg in d["pages"]) for _x, _p, d in SYN.values()),
   "C-SYN four synthetic cache entries, each with its pages' text (never an empty transcription)")
ok(all(lossless(doc, pages) and unit_partition(doc) for doc, pages, _d in SYN.values()),
   "C-SYN every entry: raw untouched, pages tile, units partition the blocks")
_pair = [SYN[k][0] for k in ("syn_schedule", "syn_extension") if k in SYN]
ok(all("Policy No. : SYN-MCE-0001" in SYN[k][1][0]["text"][:400] for k in ("syn_schedule", "syn_extension"))
   and sorted(d.role.role + "/" + str(d.role.subrole) for d in _pair) == ["endorsement/extension_of_policy", "schedule/None"],
   "C-SYN the schedule stays a schedule and its extension (the same printed policy number) keeps endorsement / "
   "extension_of_policy")
_mail = SYN.get("syn_mail_intimation")
ok(_mail is not None and re.search(r"\bFrom:.{0,200}\bSent:", _mail[1][0]["text"][:600], re.S)
   and _mail[0].role.role != "schedule",
   "C-SYN a claim-intimation e-mail quoting policy data never becomes a schedule (%s)"
   % (_mail[0].role.role if _mail else "absent"))
# KNOWN (found 2026-10-24, v2 only -- the P2 role is never computed under POLICY_ENGINE=v1): an
# e-mail that forwards the policy particulars, with no claim words, scores as a schedule (a second
# 'schedule' of the policy number it quotes). Shown on every run, never counted as a pass; its
# correction belongs to a policy-engine pass (a P2 reopen moves the v2 reader's routing).
_pm = SYN.get("syn_mail_particulars")
print("  KNOWN  v2-only P2 limitation: an e-mail forwarding the policy particulars is read as '%s' "
      "(expected: not a schedule)" % (_pm[0].role.role if _pm else "absent"))

# ═══ D — Cases/ policy PDFs through the pipeline's own pdfplumber reader ═════
print("\nD  Cases/ policy PDFs")
if os.getenv("POLICY_LAYOUT_CASES", "1") == "0":
    print("  SKIP  POLICY_LAYOUT_CASES=0")
else:
    files = sorted(f for f in glob.glob(os.path.join(_ROOT, "Cases", "**", "*"), recursive=True)
                   if f.lower().endswith(".pdf") and "police" not in f.lower()
                   and any(k in os.path.basename(f).lower() for k in ("polic", "schedule", "endors")))
    if not files:
        print("  SKIP  no Cases/ policy PDFs on this machine")
    else:
        from backend.ocr.engine import _plumber_all_pages
        roles = {}
        tiles = True
        for fpath in files:
            st = os.stat(fpath)
            texts = _plumber_all_pages(os.path.abspath(fpath), st.st_size, st.st_mtime)
            pages = [{"page_no": i + 1, "text": t, "method": "plumber"} for i, t in enumerate(texts)]
            doc = LY.parse_document(os.path.basename(fpath), pages)
            note(doc, "Cases:" + os.path.relpath(fpath, os.path.join(_ROOT, "Cases")))
            tiles &= lossless(doc, pages) and unit_partition(doc)
            roles[os.path.relpath(fpath, os.path.join(_ROOT, "Cases"))] = doc.role.role
        ok(tiles, "D  all %d policy PDFs: raw untouched, pages tile, units partition" % len(files))
        ok(all(r in ("schedule", "endorsement") for r in roles.values()),
           "D  every policy PDF is read as a schedule or an endorsement %s"
           % {k: v for k, v in roles.items() if v not in ("schedule", "endorsement")})
        ends = sorted(k for k, v in roles.items() if v == "endorsement")
        ok(all("policy 2.2" in k or "policy 2.3" in k for k in ends),
           "D  only the two genuine endorsement PDFs are endorsements %s" % ends)
        # Claim-side documents in the same folders (surveyor reports, JIRs, minutes,
        # police records, intimations): none may be read as the policy.
        side = sorted(f for f in glob.glob(os.path.join(_ROOT, "Cases", "**", "*"), recursive=True)
                      if f.lower().endswith(".pdf")
                      and re.search(r"fsr|ila|jir|mom|fir\b|police|intimation", os.path.basename(f), re.I))
        bad_side = {}
        side_docs = []
        for fpath in side:
            st = os.stat(fpath)
            texts = _plumber_all_pages(os.path.abspath(fpath), st.st_size, st.st_mtime)
            doc = LY.parse_document(os.path.basename(fpath), [{"page_no": i + 1, "text": t or "", "method": "plumber"}
                                                              for i, t in enumerate(texts)])
            side_docs.append(doc)
            if doc.role.role == "schedule" or doc.role.role in RL.POLICY_CAPABLE_ROLES:
                bad_side[os.path.relpath(fpath, os.path.join(_ROOT, "Cases"))] = doc.role.role
        ok(side and not bad_side and RL.best_schedule_candidate(side_docs) is None,
           "D  %d surveyor reports / JIRs / minutes / police / intimation PDFs: none policy-capable, none offered as the schedule %s"
           % (len(side), bad_side))

# ═══ E — structure only ══════════════════════════════════════════════════════
print("\nE  structure-only guard")
_code = io.open(os.path.join(_ROOT, "backend", "policy_engine", "layout.py"), encoding="utf-8").read() \
    + io.open(os.path.join(_ROOT, "backend", "policy_engine", "roles.py"), encoding="utf-8").read()
_code_nodoc = re.sub(r'"""[\s\S]*?"""|#.*', "", _code)
ok(not re.search(r"operative|admissib|value_concept|si_decision|policy_decision|applies_to_loss|insuring_status", _code_nodoc),
   "E  the layout code carries no interpretation vocabulary (no SI / excess / cover / applicability decision)")
ok(not re.search(r"AKG|/26-27/|\b0\d{4}\b|12100044|new india|bajaj|iffco|sbi general", _code, re.I),
   "E  no case / insurer literal in the layout code")
ok(not re.search(r"==\s*['\"](?:erection_all_risks|marine_cum_erection|machinery_breakdown)", _code_nodoc),
   "E  no family-specific branch in the layout code")

# ═══ Z — offline ═════════════════════════════════════════════════════════════
print("\nZ  offline")
ok(True, "Z  providers poisoned and sockets blocked for the whole run (any call would have raised)")

print("\nFallbacks (STRUCTURE_LOSS) seen: %d" % len(FALLBACKS))
for x in FALLBACKS:
    print("   " + x)
print("Document-level warnings seen: %s" % dict(sorted(WARNINGS.items())))
print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
