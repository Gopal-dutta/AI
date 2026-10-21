"""Word-spacing evidence for a rendered PDF / DOCX pair (offline, read-only).

PDF: for every body line of report-font size, the gap between consecutive words in em
(a justified line stretches them; a left-aligned one keeps single spaces). DOCX: the
alignment of every paragraph inside the one-column narrative bands, plus runs of 2+
spaces / NBSP / tabs in body text. Usage: spacing_metrics.py <pdf> <docx>
"""
import json
import sys

import docx
import fitz
from docx.enum.text import WD_ALIGN_PARAGRAPH as AL

pdf, dx = sys.argv[1], sys.argv[2]
gaps = []
with fitz.open(pdf) as d:
    for pg in d:
        words = pg.get_text("words")
        lines = {}
        for w in words:
            lines.setdefault((w[5], w[6]), []).append(w)
        for ws in lines.values():
            ws.sort(key=lambda w: w[0])
            h = max(w[3] - w[1] for w in ws)
            if len(ws) < 6 or not (9 <= h <= 16):
                continue
            for a, b in zip(ws, ws[1:]):
                gaps.append((b[0] - a[2]) / h)
gaps.sort()
n = len(gaps)
doc = docx.Document(dx)
al = {"LEFT/None": 0, "JUSTIFY": 0, "CENTER": 0, "RIGHT": 0}
spaces = 0
for t in doc.tables:
    if len(t.columns) == 1 and len(t.rows) > 1:
        for row in t.rows[1:]:
            for p in row.cells[0].paragraphs:
                if not p.text.strip():
                    continue
                a = p.alignment
                al["JUSTIFY" if a == AL.JUSTIFY else "CENTER" if a == AL.CENTER else
                   "RIGHT" if a == AL.RIGHT else "LEFT/None"] += 1
                spaces += ("  " in p.text) + (" " in p.text) + ("\t" in p.text)
print(json.dumps({
    "pdf_word_gaps": {"count": n, "median_em": round(gaps[n // 2], 3) if n else None,
                      "p99_em": round(gaps[int(n * 0.99)], 3) if n else None,
                      "max_em": round(gaps[-1], 3) if n else None,
                      "gaps_over_0.5em": sum(g > 0.5 for g in gaps)},
    "docx_narrative_band_paragraph_alignment": al,
    "docx_narrative_paragraphs_with_double_space_nbsp_or_tab": spaces}, indent=1))
