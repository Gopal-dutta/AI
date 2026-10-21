import sys, os, fitz
src, out, pref = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(out, exist_ok=True)
for i, p in enumerate(fitz.open(src)):
    p.get_pixmap(dpi=110).save(os.path.join(out, "%s_p%d.png" % (pref, i + 1)))
print(src, "->", out)
