"""Offline re-composition of the saved 04516 Fire ILA (read-only on real storage).

Loads the saved workspace report, re-runs the Fire read path (read-time evidence,
statement checks, narrative guard) IN MEMORY, composes the Fire ILA model and renders
DOCX + PDF into the output directory given. Every provider / network edge is
poisoned; nothing under storage/ is written.
"""
import copy
import json
import os
import socket
import sys

ROOT = r"D:\New_2.0"
OUT = sys.argv[1]
# argv[2] (optional): the code tree to import (e.g. a HEAD worktree); storage is always ROOT's, read-only
CODE = sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else ROOT
sys.path.insert(0, CODE)
os.chdir(ROOT)
sys.stdout.reconfigure(encoding="utf-8")


def boom(*a, **k):
    raise RuntimeError("network / provider call attempted")


socket.socket.connect = boom
socket.create_connection = boom
import backend.env_loader as EL  # noqa: E402
EL.load_project_env = lambda *a, **k: None
os.environ["REPORTS_DIR"] = OUT
from backend.llm import router as RT  # noqa: E402
for n in ("_cloud_complete", "_openai_complete", "_claude_complete"):
    if hasattr(RT, n):
        setattr(RT, n, boom)
from backend.api import report as R  # noqa: E402

SID = "AKG_DL_26-27_04516"
doc = json.load(open(os.path.join(ROOT, "storage", "uploads", SID, "reports", "ILA.json"), encoding="utf-8"))
rep = copy.deepcopy(doc["report"])
raw, prov = rep["raw_fields"], rep["field_provenance"]
# the narrative asset as saved (the statement record before any read-path gate)
asset = json.load(open(os.path.join(ROOT, "storage", "uploads", SID, "reports", "ILA.narrative.json"),
                       encoding="utf-8"))
for k in ("fire_circumstances", "fire_eyewitness", "fire_nature_extent", "fire_observations",
          "fire_pp_cause", "fire_semantic", "fire_statement"):
    if k in asset:
        raw[k] = asset[k]
getattr(R, "_guard_fire_narrative", lambda *a: None)(SID, raw, prov)
raw = R._apply_fmt(raw)
rep["raw_fields"] = raw
model = R.compose_fire_ila(rep)
rep["fire_ila"] = model
json.dump(model, open(os.path.join(OUT, "model.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
for s in model["sections"]:
    print("====", s.get("title"), s.get("kind"))
    if s["kind"] == "table":
        for r in s["rows"]:
            print("   ", r["label"], "|", str(r.get("value"))[:160].replace("\n", " / "))
    elif s["kind"] == "statement":
        for b in (R._statement_blocks(s) if hasattr(R, "_statement_blocks") else []):
            print("   INTRO:", b.get("intro"))
            print("   NOTE:", b.get("note"))
            print("   QUOTE paras:", len(b.get("quote") or []), "|", (" ".join(b.get("quote") or []))[:300])
    elif s["kind"] == "subsections":
        for sub in s["subsections"]:
            print("   ", sub["num"], sub["title"], "|", " ".join(sub["paras"])[:400])
    else:
        print("   ", (" ".join(s.get("paras") or s.get("items") or []))[:600])
if "--render" in sys.argv:
    print("DOCX", R._render_docx(copy.deepcopy(rep), SID))
    print("PDF", R._render_pdf(copy.deepcopy(rep), SID))
