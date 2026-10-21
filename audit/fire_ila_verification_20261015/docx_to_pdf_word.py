"""DOCX -> PDF through Word COM (what Word itself lays out), then page PNGs with fitz."""
import sys, os, fitz, win32com.client
src, out, pref = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]), sys.argv[3]
os.makedirs(out, exist_ok=True)
pdf = os.path.join(out, pref + ".word.pdf")
w = win32com.client.DispatchEx("Word.Application"); w.Visible = False
try:
    d = w.Documents.Open(src, ReadOnly=True); d.SaveAs(pdf, FileFormat=17); d.Close(False)
finally:
    w.Quit()
doc = fitz.open(pdf)
for i, p in enumerate(doc):
    p.get_pixmap(dpi=110).save(os.path.join(out, "%s_p%d.png" % (pref, i + 1)))
print(pdf, "pages", len(doc))
for i, p in enumerate(doc):
    t = p.get_text().strip().splitlines()
    print(" p%d last lines: %s" % (i + 1, " | ".join(t[-4:])))
