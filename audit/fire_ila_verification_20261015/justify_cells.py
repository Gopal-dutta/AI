"""Count justified paragraphs inside table cells (a narrow justified cell stretches word gaps)."""
import sys, docx
from docx.enum.text import WD_ALIGN_PARAGRAPH as AL
sys.stdout.reconfigure(encoding="utf-8")
d = docx.Document(sys.argv[1]); seen=set(); hits=[]
for t in d.tables:
    for r in t.rows:
        for c in r.cells:
            for p in c.paragraphs:
                if id(p._p) in seen or not p.text.strip(): continue
                seen.add(id(p._p))
                if p.alignment == AL.JUSTIFY: hits.append(p.text[:80])
print("table-cell paragraphs:", len(seen), "justified:", len(hits))
for h in hits: print("   ", h)
