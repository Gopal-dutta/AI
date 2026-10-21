"""Offline re-composition of the saved 04516 Fire ILA (read-only on real storage).

Same path as ../fire_ila_fixes_20261015/recompose_04516.py: the saved workspace report and
narrative asset, the Fire read path IN MEMORY (read-time evidence, statement checks,
narrative guard), _apply_fmt, compose_fire_ila, then DOCX + PDF into OUT. It also writes
the Builder hand-over view (fire_builder_fields) and the guard's records. Every provider /
network edge is poisoned; nothing under storage/ is written.  Usage: render_04516.py OUT
"""
import copy
import json
import os
import socket
import sys

ROOT = r"D:\New_2.0"
OUT = os.path.abspath(sys.argv[1])
os.makedirs(OUT, exist_ok=True)
sys.path.insert(0, ROOT)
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
REP_DIR = os.path.join(ROOT, "storage", "uploads", SID, "reports")
before = {f: os.path.getmtime(os.path.join(REP_DIR, f)) for f in os.listdir(REP_DIR)}
doc = json.load(open(os.path.join(REP_DIR, "ILA.json"), encoding="utf-8"))
rep = copy.deepcopy(doc["report"])
raw, prov = rep["raw_fields"], rep["field_provenance"]
asset = json.load(open(os.path.join(REP_DIR, "ILA.narrative.json"), encoding="utf-8"))
for k in ("fire_circumstances", "fire_eyewitness", "fire_nature_extent", "fire_observations",
          "fire_pp_cause", "fire_semantic", "fire_statement"):
    if k in asset:
        raw[k] = asset[k]
R._guard_fire_narrative(SID, raw, prov)
raw = R._apply_fmt(raw)
rep["raw_fields"] = raw
model = R.compose_fire_ila(rep)
rep["fire_ila"] = model
json.dump(model, open(os.path.join(OUT, "model.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
keep = ("_narrative_support", "_narrative_removed", "_coverage_notes", "_fact_conflicts", "fire_statement",
        "fire_eyewitness", "about_the_insured", "fire_circumstances", "location_of_loss",
        "fire_loss_location", "cause_of_loss_brief", "insurer_claim_no", "policy_period", "type_of_policy",
        "date_of_loss", "_incident_locations")
json.dump({k: raw.get(k) for k in keep}, open(os.path.join(OUT, "fields_extract.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
json.dump({"raw_fields": raw, "field_provenance": prov}, open(os.path.join(OUT, "report_data.json"), "w",
          encoding="utf-8"), ensure_ascii=False, default=str)
shown = R.fire_builder_fields(dict(raw), prov, [])
json.dump({k: shown.get(k) for k in ("about_the_insured", "fire_circumstances", "fire_observations_final",
                                     "fire_nature_extent", "_coverage_notes")},
          open(os.path.join(OUT, "builder_handover.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("DOCX", R._render_docx(copy.deepcopy(rep), SID))
print("PDF", R._render_pdf(copy.deepcopy(rep), SID))
after = {f: os.path.getmtime(os.path.join(REP_DIR, f)) for f in os.listdir(REP_DIR)}
print("saved case files unchanged:", before == after)
