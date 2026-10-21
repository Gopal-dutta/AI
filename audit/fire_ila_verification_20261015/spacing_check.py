"""Structural word-spacing check of a report DOCX: justified paragraphs holding a manual
line break (Word stretches that line to the full measure), runs of 2+ spaces, NBSP / tab
inside body text, and glued 'a,b' comma runs (one unbreakable token)."""
import sys, re, docx
from docx.enum.text import WD_ALIGN_PARAGRAPH as AL
sys.stdout.reconfigure(encoding="utf-8")
d = docx.Document(sys.argv[1])
paras = list(d.paragraphs) + [p for t in d.tables for r in t.rows for c in r.cells for p in c.paragraphs]
seen=set(); issues = {"justified_with_line_break": [], "double_space": [], "nbsp_or_tab_in_body": [], "glued_comma": []}
for p in paras:
    if id(p._p) in seen: continue
    seen.add(id(p._p)); t = p.text
    if not t.strip(): continue
    just = p.alignment == AL.JUSTIFY or (p.style is not None and p.style.paragraph_format.alignment == AL.JUSTIFY)
    if just and p._p.xpath('.//w:br[not(@w:type) or @w:type="textWrapping"]'):
        issues["justified_with_line_break"].append(t[:90])
    if re.search(r"\S  +\S", t): issues["double_space"].append(t[:90])
    body = t.lstrip("•◦\t")
    if " " in body or ("\t" in body and not re.match(r"^[ivx]+\.\t", t)): issues["nbsp_or_tab_in_body"].append(repr(t[:90]))
    if re.search(r"[a-z]{2},[a-z]{2}", t, re.I): issues["glued_comma"].append(t[:90])
print("paragraphs checked:", len(seen))
for k, v in issues.items():
    print(k, len(v)); [print("   ", x) for x in v[:10]]
