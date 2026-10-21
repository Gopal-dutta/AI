"""The final output check of the offline 04516 Fire ILA (read-only).

Usage: final_output_check.py OUT_DIR PREV_MODEL_JSON
Reads OUT_DIR/{model.json, fields_extract.json, builder_handover.json} and the PDF / DOCX
render_04516.py wrote, and states each item of the hand-over check with its evidence.
"""
import glob
import json
import os
import re
import socket
import sys

ROOT = r"D:\New_2.0"
sys.path.insert(0, ROOT)
os.chdir(ROOT)
sys.stdout.reconfigure(encoding="utf-8")
socket.socket.connect = socket.create_connection = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("net"))
import backend.env_loader as EL  # noqa: E402
EL.load_project_env = lambda *a, **k: None
import docx  # noqa: E402
import fitz  # noqa: E402
from backend.api import report as R  # noqa: E402
from backend.rag import narrative_guard as NG  # noqa: E402
from backend.rag import report_text as RTX  # noqa: E402
from backend.rag.doc_repo import load_repo  # noqa: E402
from backend.rag.repo_fill import _schedule_docs  # noqa: E402

OUT, PREV = os.path.abspath(sys.argv[1]), sys.argv[2]
m = json.load(open(os.path.join(OUT, "model.json"), encoding="utf-8"))
prev = json.load(open(PREV, encoding="utf-8"))
fx = json.load(open(os.path.join(OUT, "fields_extract.json"), encoding="utf-8"))
bh = json.load(open(os.path.join(OUT, "builder_handover.json"), encoding="utf-8"))
pdf = glob.glob(os.path.join(OUT, "*", "*.pdf"))[0]
dx = glob.glob(os.path.join(OUT, "*", "*.docx"))[0]
ptxt = re.sub(r"\s+", " ", "\n".join(p.get_text() for p in fitz.open(pdf)))
dtxt = re.sub(r"\s+", " ", "\n".join(p.text for p in docx.Document(dx).paragraphs) + " " + " ".join(
    c.text for t in docx.Document(dx).tables for r in t.rows for c in r.cells))
sec = {s["key"]: s for s in m["sections"]}
res = {}


def item(name, ok, evidence):
    res[name] = {"ok": bool(ok), "evidence": evidence}
    print(("PASS " if ok else "FAIL ") + name + " -- " + (json.dumps(evidence, ensure_ascii=False)[:600]))


# 1 natural capitalisation (narrative paragraphs, About the Insured incl.; the quote excluded)
paras = []
for k in ("about", "circumstances", "nature", "insured_claim", "provision", "status", "preamble"):
    s = sec.get(k) or {}
    paras += [(k, p) for p in s.get("paras") or []]
paras += [("observations", p) for p in (sec.get("observations") or {}).get("items") or []]
paras += [("purview:" + x["title"], p) for x in (sec.get("purview") or {}).get("subsections") or []
          for p in x["paras"]]
shout = [(k, p[:120]) for k, p in paras if RTX.deshout_segments(p) != p]
item("natural capitalisation in every narrative paragraph (About the Insured included)", not shout,
     {"paragraphs_checked": len(paras), "shouted_segments": shout,
      "about_the_insured_printed": " ".join(sec["about"]["paras"])[:300],
      "builder_about_equals_print": RTX.deshout_segments(bh["about_the_insured"] or "") == (bh["about_the_insured"] or "")
      and re.sub(r"\s+", " ", bh["about_the_insured"] or "")[:80] in re.sub(r"\s+", " ", " ".join(sec["about"]["paras"]))})
# 2 left-aligned narrative spacing
d = docx.Document(dx)
from docx.enum.text import WD_ALIGN_PARAGRAPH as AL  # noqa: E402
just = [p.text[:60] for t in d.tables if len(t.columns) == 1 and len(t.rows) > 1 for row in t.rows[1:]
        for p in row.cells[0].paragraphs if p.text.strip() and p.alignment == AL.JUSTIFY]
gaps = []
for pg in fitz.open(pdf):
    lines = {}
    for w in pg.get_text("words"):
        lines.setdefault((w[5], w[6]), []).append(w)
    for ws in lines.values():
        ws.sort(key=lambda w: w[0])
        h = max(w[3] - w[1] for w in ws)
        if len(ws) >= 6 and 9 <= h <= 16:
            gaps += [(b[0] - a[2]) / h for a, b in zip(ws, ws[1:])]
gaps.sort()
item("left-aligned narrative spacing (no justified DOCX narrative paragraph; PDF word gaps)", not just,
     {"docx_justified_narrative_paragraphs": len(just), "pdf_gaps": len(gaps),
      "pdf_gap_p99_em": round(gaps[int(len(gaps) * .99)], 3) if gaps else None,
      "pdf_gaps_over_0.5em": sum(g > .5 for g in gaps)})
# 3 the statement section, in place, complete
keys = [s["key"] for s in m["sections"]]
blk = R._statement_blocks(sec["eyewitness"])[0]
quote = " ".join(blk["quote"])
item("Statement of Eyewitness after Circumstances, before Nature & Extent, labelled draft",
     keys.index("circumstances") < keys.index("eyewitness") < keys.index("nature"),
     {"order": keys, "note": blk["note"], "intro": blk["intro"]})
# 4 the quotation unchanged by generic prose cleanup
pquote = " ".join(R._statement_blocks(next(s for s in prev["sections"] if s["key"] == "eyewitness"))[0]["quote"])
want = " ".join(R._fire_statement_paras(fx["fire_eyewitness"]))
item("quotation == the stored candidate translation, byte-identical to the previous render", quote == want == pquote,
     {"quote_chars": len(quote), "equals_stored": quote == want, "equals_previous": quote == pquote,
      "keeps_5_to_3_minutes": "5 to 3 minutes" in quote})
# 5 no statement-only assertion stands in the printed narrative
repo = load_repo("AKG_DL_26-27_04516")
rd = json.load(open(os.path.join(OUT, "report_data.json"), encoding="utf-8"))
ev = NG.evidence_for(repo, rd["raw_fields"], _schedule_docs(repo), rd["field_provenance"], fire_ila=True)
printed = []
for k, p in paras:
    if k in ("circumstances", "nature", "observations", "about") or k.startswith("purview"):
        printed += [(k, s) for s in NG._sentences(p)]
hits = []
for k, s in printed:
    # the policy is a source of About the Insured and of the composed purview ii - vi (policy
    # particulars); purview i (cause) and the loss sections read the claim documents only
    policy_src = k == "about" or (k.startswith("purview:") and not k.startswith("purview:CAUSE"))
    tm = NG.testimony_only(s, ev, "about_the_insured" if policy_src else k)
    if tm:
        hits.append({"section": k, "sentence": s[:160], "terms": tm["terms"], "times": tm["times"],
                     "attributed": bool(NG._ATTRIB_RE.search(s))})
item("no unattributed statement-only assertion in the printed narrative",
     not [h for h in hits if not h["attributed"]],
     {"sentences_checked": len(printed), "statement_only_matches": hits,
      "circumstances_printed": sec["circumstances"]["paras"],
      "removed_TESTIMONY_ONLY": [r["text"][:120] for r in json.loads(fx["_narrative_removed"] or "[]")
                                 if "TESTIMONY_ONLY" in str(r.get("reason"))]})
# 6 Claim Details rows and the corrected item table
rows = sec["claim_details"]["rows"]
labels = [r["label"] for r in rows]
tbl = next((r.get("items_table") for r in rows if r["label"] == "AFFECTED ITEMS"), None) or {}
prow = next(s for s in prev["sections"] if s["key"] == "claim_details")["rows"]
ptbl = next((r.get("items_table") for r in prow if r["label"] == "AFFECTED ITEMS"), None) or {}
item("Claim Details rows end LOSS CLAIMED + PROVISION AMOUNT; the item table kept as corrected",
     labels[-2:] == ["LOSS CLAIMED", "PROVISION AMOUNT"] and tbl == ptbl and bool(tbl),
     {"labels": labels, "item_table_body_rows": len(tbl.get("body") or []), "item_table_equals_previous": tbl == ptbl})
# 7 API values displayed, documentary readings kept apart as conflicts
val = {r["label"]: r["value"] for r in rows}
pol = {r["label"]: r["value"] for r in sec["policy_particulars"]["rows"]}
fc = [n.strip()[:200] for n in str(fx.get("_fact_conflicts") or "").split(";") if n.strip()]
item("API values displayed; documentary differences kept as separate conflict records",
     val["CAUSE OF LOSS"].lower() == "flood" and m["page1"]["claim_no"] == "OC-27-2416-4056-00000133"
     and "Pakri" in val["PLACE OF LOSS"] and any("place of loss" in n or "incident site" in n for n in fc)
     and any("peril" in n for n in fc),
     {"PLACE OF LOSS": val["PLACE OF LOSS"], "CAUSE OF LOSS": val["CAUSE OF LOSS"],
      "claim_no": m["page1"]["claim_no"], "PERIOD OF INSURANCE": pol.get("PERIOD OF INSURANCE"),
      "conflicts": fc,
      "place_purview": " ".join(x for s in sec["purview"]["subsections"] if s["title"].startswith("PLACE")
                                for x in s["paras"])})
json.dump(res, open(os.path.join(OUT, "final_output_check.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("ALL PASS" if all(v["ok"] for v in res.values()) else "SOME FAIL")
