"""Synthetic Fire ILA artefacts for the visual gate: three statements (Hindi multi-page
draft, English verified, bilingual) incl. a LONG statement, structured affected items
with group headings, the claim rows. Writes DOCX + PDF into argv[1]."""
import io
import json
import os
import shutil
import sys

OUT = os.path.abspath(sys.argv[1])
os.makedirs(OUT, exist_ok=True)
src = io.open(r"D:/New_2.0/tools/test_fire_ila_statement_contract.py", encoding="utf-8").read()
src = src[:src.index('section("S1 / S2 / S3')]
g = {"__name__": "visual", "__file__": r"D:/New_2.0/tools/test_fire_ila_statement_contract.py"}
exec(compile(src, "contract", "exec"), g)
psrc = io.open(r"D:/New_2.0/tools/test_fire_ila_presentation.py", encoding="utf-8").read()
psrc = psrc[:psrc.index('section("P1. Claim Details"')]
pg = {"__name__": "visual_p", "__file__": r"D:/New_2.0/tools/test_fire_ila_presentation.py"}
exec(compile(psrc, "pres", "exec"), pg)
SF, RF, FX = g["SF"], pg["RF"], g["FX"]

# a LONG Hindi statement: the 3-page fixture with page 2 repeated as further pages
HI = g["HI_DOC"]
pages, segs, meta = g["STATEMENT_DOCS"][HI]
for extra in (4, 5, 6, 7):
    pages[extra] = pages[2]
    segs[extra] = [dict(segs[2][0], english=segs[2][0]["english"] + " (page %d of the statement)" % extra)]
order = {1: pages[1], 2: pages[2], 3: pages[4], 4: pages[5], 5: pages[6], 6: pages[7], 7: pages[3]}
seg_order = {1: segs[1], 2: segs[2], 3: segs[4], 4: segs[5], 5: segs[6], 6: segs[7], 7: segs[3]}
g["STATEMENT_DOCS"][HI] = (order, seg_order, meta)

case = g["make_case"]((HI, g["EN_DOC"], g["BI_DOC"]))
case["repo"]["documents"].update(pg["_item_repo"]()["documents"])
pg["index"](case["repo"])
case["fields"][RF.AFFECTED_ITEMS_STRUCTURED_KEY] = pg["LIST_DOC"]
H = g["run_case"](case)
handed = H.handed()
rep = H.generate(dict(handed))
d, p = H.render(rep)
shutil.copy2(d, os.path.join(OUT, "Synthetic_Fire_ILA_draft.docx"))
shutil.copy2(p, os.path.join(OUT, "Synthetic_Fire_ILA_draft.pdf"))
# the approved version
cont = SF.container(handed[SF.STATEMENT_KEY])
apprs = [g["approval_for"](handed, i) for i, r in enumerate(cont["statements"])
         if (r.get("fidelity") or {}).get("status") != SF.VERIFIED]
rep2 = H.generate(dict(handed, **{SF.APPROVAL_KEY: json.dumps(apprs)}))
d2, p2 = H.render(rep2)
shutil.copy2(d2, os.path.join(OUT, "Synthetic_Fire_ILA_approved.docx"))
shutil.copy2(p2, os.path.join(OUT, "Synthetic_Fire_ILA_approved.pdf"))
print("release draft:", rep["release"]["state"], "approved:", rep2["release"]["state"],
      rep2["release"]["statement_blockers"])
print("calls", len(case["router"].calls), "net", FX.NET["calls"])
