"""Dump PDF (fitz) and DOCX (python-docx, paragraphs + table cells in body order) text."""
import sys, fitz, docx
sys.stdout.reconfigure(encoding="utf-8")
src, out = sys.argv[1], sys.argv[2]
if src.lower().endswith(".pdf"):
    t = "\n".join("=== PAGE %d ===\n%s" % (i + 1, p.get_text()) for i, p in enumerate(fitz.open(src)))
else:
    d = docx.Document(src); lines = []
    from docx.table import Table; from docx.text.paragraph import Paragraph
    for el in d.element.body.iterchildren():
        if el.tag.endswith('}p'): lines.append(Paragraph(el, d).text)
        elif el.tag.endswith('}tbl'):
            for row in Table(el, d).rows:
                cells = []
                for c in row.cells:
                    if not cells or c.text != cells[-1]: cells.append(c.text)
                lines.append(" | ".join(cells))
    t = "\n".join(lines)
open(out, "w", encoding="utf-8").write(t)
