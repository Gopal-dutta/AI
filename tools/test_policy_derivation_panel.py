"""tools/test_policy_derivation_panel.py — Policy Intelligence Engine P10: the Builder derivation panel.

The panel (frontend/views/report/derivation.py) is VIEW ONLY: it reads `_policy_derivation` — the
surveyor-only JSON the v2 projection already wrote — and presents it. It never derives, maps,
classifies, selects, recomputes or writes a field; every stored state is shown exactly; the id
index supplies display labels only; an unknown id is shown as itself.

    venv\\Scripts\\python.exe tools\\test_policy_derivation_panel.py

Offline: the provider entry points are poisoned, the Streamlit runs go through a stubbed HTTP
layer, and any non-loopback socket connection is a failure.
"""
from __future__ import annotations

import ast
import copy
import glob
import inspect
import io
import json
import logging
import os
import re
import socket
import sys

sys.stdout.reconfigure(encoding="utf-8")
logging.disable(logging.CRITICAL)

_TOOLS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TOOLS)
sys.path.insert(0, _ROOT)
sys.path.insert(0, _TOOLS)
sys.path.insert(0, os.path.join(_ROOT, "frontend"))
os.environ.pop("POLICY_ENGINE", None)

_REMOTE = []
_orig_connect = socket.socket.connect


def _guard_connect(self, addr, *a, **k):
    host = addr[0] if isinstance(addr, tuple) else str(addr)
    if host not in ("127.0.0.1", "::1", "localhost"):
        _REMOTE.append(addr)
        raise AssertionError("network access attempted: %r" % (addr,))
    return _orig_connect(self, addr, *a, **k)


socket.socket.connect = _guard_connect


def _boom(*a, **k):
    raise AssertionError("provider access attempted — this suite must be offline")


from backend.llm import router as _RT  # noqa: E402
_RT._cloud_complete = _RT._openai_complete = _RT._claude_complete = _boom
import backend.rag.embedding_factory as _EF  # noqa: E402
_EF._OpenAIEmbedding._call = _boom
import backend.ocr.sarvam_ocr as _SV  # noqa: E402
_SV._client = _SV._create_job = _boom

from backend.policy_engine import adapter as AD  # noqa: E402
from backend.policy_engine import derive as D  # noqa: E402
from backend.policy_engine import model as M  # noqa: E402
from backend.api import report as R  # noqa: E402
import policy_golden as PG  # noqa: E402
import policy_replay as RP  # noqa: E402
import policy_isolation as PI  # noqa: E402
from views.report import derivation as DV  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


def q(label, fn):
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001
        print("         (%s: %s)" % (type(e).__name__, e))
        r = False
    ok(bool(r), label)


def text(view, group=None):
    g = DV.view_lines(view)
    return "\n".join(g.get(group, [])) if group else "\n".join("\n".join(v) for v in g.values())


# ── synthetic fixtures (every derivation is validated by the real model first) ─
def trail(**kw):
    return dict({"method": "claim_policy_derivation", "inputs": ["v1"]}, **kw)


IDS = {
    "v1": {"label": "Completed Erected Value", "value_concept": "insured_value", "section": "S1", "raw": "3,04,51,20,000"},
    "v2": {"label": "Extension Project Value", "value_concept": "insured_value", "section": "S1", "raw": "43,79,69,332"},
    "v3": {"label": "Limit any one location", "value_concept": "sub_limit", "section": "S1", "raw": "8,00,00,000"},
    "v4": {"label": "Debris removal limit", "value_concept": "sub_limit", "section": "S1", "raw": "10% of claim"},
    "v5": {"label": "Inland transit limit", "value_concept": "sub_limit", "section": "S1", "raw": "USD 50,000"},
    "v6": {"label": "AOG excess", "value_concept": "excess", "section": "S1", "raw": "5% of claim min Rs. 5,00,000"},
    "v7": {"label": "Other losses excess", "value_concept": "excess", "section": "S1", "raw": "Rs. 1,00,000"},
    "v8": {"label": "Testing excess", "value_concept": "excess", "section": "S1", "raw": "EUR 20,000"},
    "p1": {"label": "Escalation cover", "provision_type": "addon_cover", "section": "S1"},
    "p2": {"label": "Faulty design exclusion", "provision_type": "exclusion", "section": "S1"},
    "p3": {"label": "Wear and tear exclusion", "provision_type": "exclusion", "section": "S1"},
    "p4": {"label": "Watch and ward warranty", "provision_type": "warranty", "section": "S1"},
    "S1": {"label": "Section I - Material Damage", "interest": "material_damage", "insuring_status": "granted"},
}
STEPS = ["claim_fact", "peril", "insuring", "exclusions", "section", "extensions", "conditions", "insured_interest",
         "operative_value", "valuation_basis", "limits", "deductible"]
TRIG = [{"step": s, "value": ("value %d" % i) if i % 3 else ["a%d" % i, "b%d" % i],
         "derivation": trail(policy_ids=["v%d" % (i % 8 + 1)], claim_ids=["c%d" % i], mapping_ids=["m%d" % i],
                             reason_codes=["TRIGGER_MET"], status="requires_confirmation", confidence="medium")}
        for i, s in enumerate(STEPS)]
MISSING = [{"fact": "complete extension wording", "resolves": "operative_value", "reason_code": "REFERENCE_UNRESOLVED",
            "ids": ["v2"]},
           {"fact": "stage of works on the loss date", "resolves": "section", "reason_code": "FACT_MISSING", "ids": []},
           {"fact": "mapping of event E2", "resolves": "coverage", "reason_code": "MAPPING_INCOMPLETE", "ids": ["v99"]},
           {"fact": "which excess applies", "resolves": "excess", "reason_code": "CONFIRMATION_PENDING"}]
USD = {"code": "USD", "status": "explicit", "evidence": {"document_id": "schedule.pdf", "page": 2, "quote": "USD 50,000"}}


def base(**over):
    d = {
        "applicable_sections": [{"sid": "S1", "interest": "material_damage", "role": "primary"}],
        "coverage_status": "mixed", "claim_admissibility": "mixed", "confidence": "medium",
        "operative_value": {"status": "conflict_unresolved", "vids": ["v1", "v2"], "reason_code": "SI_CONFLICT",
                            "why": "base and extension values, relationship unresolved",
                            "derivation": trail(policy_ids=["v1", "v2"], mapping_ids=["m0"], reason_codes=["SI_CONFLICT"])},
        "sublimits": [
            {"vid": "v3", "state": "potentially_applicable", "reason_code": "WORDING_AMBIGUOUS", "why": "wording-dependent",
             "limit_kind": "location", "relationship": "narrower_cap"},
            {"vid": "v4", "state": "triggered", "reason_code": "TRIGGER_MET", "limit_kind": "expense_extension",
             "relationship": "separate_extension", "raw": "10% of claim"},
            {"vid": "v5", "state": "not_triggered", "reason_code": "TRIGGER_NOT_MET", "limit_kind": "conveyance",
             "amount": 50000.0, "raw": "USD 50,000", "currency": USD}],
        "excess": {"status": "requires_confirmation", "candidates": ["v6", "v7", "v8"],
                   "missing_fact": "which excess applies", "reason_code": "CONFIRMATION_PENDING",
                   "why": "several excesses could respond"},
        "excesses": [{"status": "selected", "vid": "v7", "sid": "S1", "reason_code": "TRIGGER_MET"}],
        "addons": [{"pid": "p1", "state": "claimed_pending_support", "reason_code": "NOT_SUPPORTED",
                    "dims": {"granted": "true", "triggered": "true", "incurred": "false", "claimed": "true",
                             "supported": "unknown", "assessed": "unknown"}}],
        "exclusions": [{"pid": "p2", "present": True, "engagement": "potential", "effect": "unknown_pending_facts",
                        "reason_code": "FACT_MISSING", "why": "cause not established"},
                       {"pid": "p3", "present": True, "engagement": "direct", "effect": "excludes",
                        "reason_code": "TRIGGER_MET"}],
        "warranties": [{"pid": "p4", "present": True, "applicable": "true", "compliance": "unknown",
                        "consequence_known": False, "provision_type": "warranty", "reason_code": "FACT_MISSING",
                        "evidence_ids": ["c3"]}],
        "section_decisions": [{"sid": "S1", "engaged": "true", "reason_code": "TRIGGER_MET", "coverage": "covered",
                               "role": "primary"}],
        "missing_information": MISSING,
        "trigger_graph": TRIG,
        "subject_values": [{"subject": "c9", "status": "item_unresolved", "vids": ["v1", "v99"], "reason_code":
                            "ITEM_MATCH_UNRESOLVED"}],
        "findings": [{"reason_code": "SI_CONFLICT", "ids": ["v1", "v2", "zz_unknown"], "why": "both kept"}],
        "participation": {"risk_basis": "100%", "shares": [{"insurer": "Lead Insurer", "share_pct": 60.0},
                                                           {"insurer": "Follower", "share_pct": 40.0}]},
        "claim_value_ids": ["cv1"],
    }
    d.update(over)
    return d


def ev(cov, adm):
    return base(coverage_status=cov, claim_admissibility=adm, confidence="high", events=[],
                trigger_graph=[{"step": "peril", "value": "event peril " + cov}], missing_information=[],
                operative_value={"status": "resolved", "vids": ["v1"], "reason_code": "MEASURES_DAMAGED_INTEREST"},
                excess=None, excesses=[])


MAIN = base(events=[{"event_id": "E1", "derivation": ev("covered", "prima_facie_admissible")},
                    {"event_id": "E2", "derivation": ev("excluded", "prima_facie_not_admissible"),
                     "relations": ["bi_results_from_md"]}])
RESOLVED = base(operative_value={"status": "resolved", "vids": ["v1"], "reason_code": "MEASURES_DAMAGED_INTEREST"},
                coverage_status="covered", claim_admissibility="requires_confirmation", confidence="high")
PERSUB = base(operative_value={"status": "resolved_per_subject", "vids": ["v1", "v2"],
                               "reason_code": "MEASURES_DAMAGED_INTEREST"})
SELECTED = base(excess={"status": "selected", "vid": "v6", "reason_code": "TRIGGER_MET"}, excesses=[])


def blob(d, **over):
    b = {"engine": "v2", "stage": "P8: the native policy read", "coverage_status": d["coverage_status"],
         "claim_admissibility": d["claim_admissibility"], "derivation": d, "ids": IDS,
         "conversion": {"stats": {"values": 8, "quarantined": 1}, "limitations": ["memo M-1 not extracted"]},
         "claim_key": "ck-1", "loss_date": "2026-05-10"}
    b.update(over)
    return json.dumps(b, ensure_ascii=False, sort_keys=True)


print("P10 — Builder policy derivation panel (view only)\n")
print("0  fixtures are schema-true")
for n, d in (("MAIN", MAIN), ("RESOLVED", RESOLVED), ("PERSUB", PERSUB), ("SELECTED", SELECTED)):
    q("0 %s validates against the real Derivation model and round-trips" % n,
      lambda d=d: M.Derivation.from_dict(json.loads(json.dumps(d))).to_dict() is not None)

VM = DV.build_derivation_view(blob(MAIN))

print("\nA-C  absent / malformed / fail-closed")
q("A absent _policy_derivation -> panel absent, no error (None, '', whitespace)",
  lambda: all(DV.build_derivation_view(x) == {"state": "absent", "error": ""} for x in (None, "", "   ")))
q("B malformed JSON -> safe 'unreadable' state, no exception",
  lambda: all(DV.build_derivation_view(x)["state"] == "unreadable"
              for x in ("{not json", "[1,2]", "42", "{}", '{"engine":"v2"}', '{"derivation": 5}', 7, object())))
_fc_fields = {}
AD.fail_closed({}, _fc_fields, {}, RuntimeError("P8 read incomplete"))
_fc = DV.build_derivation_view(_fc_fields["_policy_derivation"])
q("C a REAL fail-closed blob (adapter.fail_closed) -> 'failed' with its error summary and nothing else",
  lambda: _fc == {"state": "failed", "error": "RuntimeError: P8 read incomplete"})

print("\nD-F  operative insured value")
_r = DV.build_derivation_view(blob(RESOLVED))
q("D resolved: exactly the stored vid, its index label and raw value",
  lambda: _r["operative"]["status"] == "resolved" and _r["operative"]["values"] == [
      {"id": "v1", "label": "Completed Erected Value", "raw": "3,04,51,20,000",
       "detail": {"value_concept": "insured_value", "section": "S1"}}]
  and "Completed Erected Value" in text(_r, "Operative insured value"))
q("E conflict_unresolved: every candidate shown, no winner",
  lambda: [x["id"] for x in VM["operative"]["values"]] == ["v1", "v2"]
  and "`conflict_unresolved`" in text(VM, "Operative insured value")
  and all(s in text(VM, "Operative insured value") for s in ("3,04,51,20,000", "43,79,69,332"))
  and not re.search(r"selected|winner|chosen", text(VM, "Operative insured value"), re.I)
  and "SI_CONFLICT" in text(VM, "Operative insured value"))
_ps = DV.build_derivation_view(blob(PERSUB))
q("F resolved_per_subject: every subject value kept",
  lambda: _ps["operative"]["status"] == "resolved_per_subject"
  and [x["id"] for x in _ps["operative"]["values"]] == ["v1", "v2"])

print("\nG-I  limits")
_lim = {x["limit"]["id"]: x for x in VM["limits"]}
q("G potentially_applicable stays potentially_applicable (never triggered)",
  lambda: _lim["v3"]["state"] == "potentially_applicable"
  and "Limit any one location** `v3`" in text(VM, "Applicable limits / sub-limits"))
q("H triggered preserved, with kind and relationship as stored",
  lambda: _lim["v4"]["state"] == "triggered" and _lim["v4"]["relationship"] == "separate_extension")
q("I not_triggered preserved",
  lambda: _lim["v5"]["state"] == "not_triggered" and "state `not_triggered`" in text(VM, "Applicable limits / sub-limits"))
q("G2 a limit is never shown as the operative value",
  lambda: not {"v3", "v4", "v5"} & {x["id"] for x in VM["operative"]["values"]})

print("\nJ-K  excess")
_s = DV.build_derivation_view(blob(SELECTED))
q("J excess selected: the backend's vid shown as selected",
  lambda: _s["excess"]["status"] == "selected" and _s["excess"]["selected"]["id"] == "v6"
  and "selected **AOG excess** `v6`" in text(_s, "Excess"))
q("K excess requires_confirmation: every candidate, the missing fact, NO selected value",
  lambda: VM["excess"]["selected"] is None and [c["id"] for c in VM["excess"]["candidates"]] == ["v6", "v7", "v8"]
  and VM["excess"]["missing_fact"] == "which excess applies"
  and text(VM, "Excess").split("Excess decision (part)")[0].count("candidate ") == 3
  and "selected" not in text(VM, "Excess").split("Excess decision (part)")[0])
q("K2 per-part excess decisions (excesses) shown separately, exactly as stored",
  lambda: VM["excesses"][0]["status"] == "selected" and VM["excesses"][0]["selected"]["id"] == "v7")

print("\nL-O  add-ons, exclusions, warranties")
q("L add-on lifecycle dimensions kept distinct and verbatim (granted / triggered / incurred / claimed / supported / "
  "assessed)",
  lambda: VM["addons"][0]["dims"] == MAIN["addons"][0]["dims"] and VM["addons"][0]["state"] == "claimed_pending_support"
  and all("%s `%s`" % kv in text(VM, "Add-on covers") for kv in MAIN["addons"][0]["dims"].items()))
_ex = text(VM, "Exclusions").split("\n- ")
q("M exclusion potential + unknown_pending_facts is never displayed as excludes",
  lambda: VM["exclusions"][0]["effect"] == "unknown_pending_facts" and "excludes" not in _ex[0]
  and "engagement `potential`" in _ex[0])
q("N exclusion direct / excludes displayed exactly as stored",
  lambda: VM["exclusions"][1]["engagement"] == "direct" and "effect `excludes`" in _ex[1])
q("O warranty applicable=true + compliance unknown is never displayed as breached",
  lambda: VM["warranties"][0]["compliance"] == "unknown" and "breach" not in text(VM, "Warranties / conditions").lower()
  and "compliance `unknown`" in text(VM, "Warranties / conditions"))

print("\nP-T  missing information, trigger graph, provenance ids")
q("P every missing_information record survives (fact, resolves, reason, ids)",
  lambda: len(VM["missing"]) == len(MISSING)
  and all(m["fact"] in text(VM, "Missing information") and m["reason_code"] in text(VM, "Missing information")
          for m in MISSING))
q("Q trigger graph: stored order, every step, value verbatim",
  lambda: [t["step"] for t in VM["trigger"]] == STEPS
  and [t["value"] for t in VM["trigger"]] == [t["value"] for t in TRIG]
  and [ln.split("`")[1] for ln in DV.view_lines(VM)["Trigger graph"] if ln.startswith("- ")] == STEPS)
q("R policy_ids preserved", lambda: all(VM["trigger"][i]["trail"]["policy_ids"] == TRIG[i]["derivation"]["policy_ids"]
                                        for i in range(len(TRIG))) and "policy_ids" in text(VM, "Trigger graph"))
q("S claim_ids preserved", lambda: all(VM["trigger"][i]["trail"]["claim_ids"] == ["c%d" % i] for i in range(len(TRIG)))
  and "claim_ids" in text(VM, "Trigger graph"))
q("T mapping_ids + reason codes preserved (trigger graph and operative trail)",
  lambda: all(VM["trigger"][i]["trail"]["mapping_ids"] == ["m%d" % i] for i in range(len(TRIG)))
  and VM["operative"]["trail"]["mapping_ids"] == ["m0"] and "TRIGGER_MET" in text(VM, "Trigger graph")
  and "m11" in text(VM, "Trigger graph"))

print("\nU-W  events, mixed, unknown ids")
q("U several events stay separate, each with its own result and its own trigger graph",
  lambda: [(e["event_id"], e["view"]["coverage_status"]) for e in VM["events"]] == [("E1", "covered"), ("E2", "excluded")]
  and VM["events"][1]["relations"] == ["bi_results_from_md"]
  and VM["events"][0]["view"]["trigger"][0]["value"] == "event peril covered"
  and "event peril" not in text(VM, "Trigger graph"))
q("V mixed stays mixed in the summary (never covered / not covered / admissible)",
  lambda: VM["coverage_status"] == "mixed" and VM["claim_admissibility"] == "mixed"
  and "Coverage: mixed" in DV._summary_html(VM) and "Admissibility: mixed" in DV._summary_html(VM)
  and not re.search(r"covered|admissible", DV._summary_html(VM)))
q("W unknown ids shown verbatim, never given a guessed label",
  lambda: DV.label_for(IDS, "v99") is None and DV.label_for(IDS, "zz_unknown") is None
  and "`v99`" in text(VM) and "`zz_unknown`" in text(VM)
  and {"id": "zz_unknown", "label": None} in VM["findings"][0]["ids"])
q("W2 labels come only from the index; the id stays visible beside the label",
  lambda: "**Section I - Material Damage** `S1`" in text(VM, "Sections and subjects"))

q("W3 valuation / participation / claim value ids shown as stored (co-insurance keeps the 100% basis)",
  lambda: "100%" in text(VM, "Valuation / participation") and "Lead Insurer" in text(VM, "Valuation / participation")
  and "`cv1`" in text(VM, "Valuation / participation"))
q("W4 conversion summary, engine, stage, claim key and loss date reach the technical details",
  lambda: all(x in "\n".join(DV.technical_lines(VM)) for x in ("quarantined", "memo M-1 not extracted", "P8: the native",
                                                               "ck-1", "2026-05-10", "`v2`")))

print("\nX-Z  currency, confidence, no mutation")
q("X explicit non-INR raw values and codes preserved (USD / EUR)",
  lambda: "USD 50,000" in text(VM, "Applicable limits / sub-limits") and "50000.0 USD" in text(VM)
  and "EUR 20,000" in text(VM, "Excess"))
q("Y no currency conversion: no INR / Rs. figure appears that the blob does not carry",
  lambda: "INR" not in text(VM) and all(m in json.dumps(IDS, ensure_ascii=False) for m in re.findall(r"Rs\. [\d,]+", text(VM))))
q("Y2 confidence: stored value only; medium reads as confirmation required",
  lambda: DV.confidence_text("medium") == "medium — confirmation required" and DV.confidence_text("high") == "high"
  and DV.confidence_text("low") == "low" and DV.confidence_text("unknown") == "unknown"
  and DV.confidence_text(None) == "not stated")
_src_s = blob(MAIN)
_src_d = json.loads(_src_s)
_before = copy.deepcopy(_src_d)
_vs = DV.build_derivation_view(_src_s)
_vd = DV.build_derivation_view(_src_d)
_vd["raw"]["derivation"]["operative_value"]["status"] = "tampered"
DV.view_lines(_vd)
q("Z input blob unchanged after parsing / view build / line build (str and dict input)",
  lambda: _src_s == blob(MAIN) and _src_d == _before and _vs["operative"] == VM["operative"])

print("\nreal engine blobs (every synthetic / example golden through derive + the report projection)")
_n = 0
for path in sorted(glob.glob(os.path.join(PG.GOLDEN_DIR, "synthetic", "*.json"))
                   + glob.glob(os.path.join(PG.GOLDEN_DIR, "examples", "*.json"))):
    name = os.path.splitext(os.path.basename(path))[0]
    g = PG.load_golden(path)
    if "policy_truth" not in g or "claim_truth" not in g:
        continue                                        # a structure-only golden carries no derivation
    p, c = RP.inputs(g)
    d = D.derive(p, c)
    conv = AD.Conversion()
    conv.policy = p
    f, _notes = AD.to_report_fields(conv, d, c, "Engineering", 6)
    raw = f["_policy_derivation"]
    v = DV.build_derivation_view(raw)
    dd = d.to_dict()
    q("RB %s: view built; operative ids, trigger order, missing facts, add-ons / exclusions / warranties, events "
      "and stored statuses all preserved; input string unchanged" % name,
      lambda: v["state"] == "ok" and raw == f["_policy_derivation"]
      and [x["id"] for x in v["operative"]["values"]] == d.operative_value.vids
      and v["operative"].get("status") == d.operative_value.status
      and [t["step"] for t in v["trigger"]] == [t.step for t in d.trigger_graph]
      and [m.get("fact") for m in v["missing"]] == [m.fact for m in d.missing_information]
      and len(v["addons"]) == len(d.addons) and len(v["exclusions"]) == len(d.exclusions)
      and len(v["warranties"]) == len(d.warranties) and len(v["events"]) == len(d.events)
      and v["coverage_status"] == d.coverage_status and v["claim_admissibility"] == d.claim_admissibility
      and all(v["trigger"][i]["trail"] == {k: x for k, x in (dd["trigger_graph"][i].get("derivation") or {}).items()
                                           if x not in (None, "", [], {})} for i in range(len(d.trigger_graph)))
      and bool(DV.view_lines(v)))
    _n += 1
ok(_n >= 15, "RB replayed %d golden projections" % _n)

print("\nAA-AD  isolation, zero calls, no mutation controls, client report")
_front = glob.glob(os.path.join(_ROOT, "frontend", "**", "*.py"), recursive=True)
q("AA no frontend file names the policy engine; the shared isolation guard is clean",
  lambda: not [f for f in _front if "policy_engine" in io.open(f, encoding="utf-8").read()] and PI.violations() == [])
_src = io.open(os.path.join(_ROOT, "frontend", "views", "report", "derivation.py"), encoding="utf-8").read()
_tree = ast.parse(_src)
_imports = set()
for n in ast.walk(_tree):
    if isinstance(n, ast.Import):
        _imports |= {a.name.split(".")[0] for a in n.names}
    elif isinstance(n, ast.ImportFrom):
        _imports.add((n.module or "").split(".")[0])
_names = {n.id for n in ast.walk(_tree) if isinstance(n, ast.Name)} | \
    {n.attr for n in ast.walk(_tree) if isinstance(n, ast.Attribute)}
q("AB the panel imports only stdlib + streamlit: no services / api / requests / backend / provider / OCR / socket",
  lambda: _imports <= {"__future__", "copy", "html", "json", "typing", "streamlit"}
  and not _names & {"requests", "ws", "workspace", "api", "urlopen", "socket", "get_prefetch", "start_prefetch"})
_WIDGETS = {"button", "checkbox", "radio", "selectbox", "multiselect", "toggle", "text_input", "text_area",
            "number_input", "form", "form_submit_button", "data_editor", "segmented_control", "select_slider",
            "download_button", "pills", "feedback", "slider", "date_input", "file_uploader", "rerun"}
_stores = [n for n in ast.walk(_tree) if isinstance(n, (ast.Assign, ast.AugAssign))
           and any(isinstance(t, (ast.Subscript, ast.Attribute)) for t in
                   (n.targets if isinstance(n, ast.Assign) else [n.target]))]
q("AC the panel has NO input / selection / confirmation widget, never touches session_state, never assigns into "
  "a field map (read only)",
  lambda: not _names & _WIDGETS and "session_state" not in _names and "edited" not in _names
  and all(not isinstance(t, ast.Subscript) or getattr(t.value, "id", "") in ("g", "out", "trail")
          for n in _stores for t in (n.targets if isinstance(n, ast.Assign) else [n.target]))
  and not re.search(r"\b(Select|Confirm|Accept|Apply|Choose|Override|Use this|Mark )", _src.replace(
      "confirmation required", "")))
_renderers = "".join(inspect.getsource(fn) for fn in (R._render_pdf, R._render_docx, R._build_report, R._v2_regroup))
_rep_lines = [ln for ln in io.open(inspect.getsourcefile(R), encoding="utf-8").read().splitlines()
              if "_policy_derivation" in ln]
q("AD _policy_derivation stays out of the client report: no renderer / report builder reads it; report.py names it only "
  "as a JSON payload key and the v2 field-set marker",
  lambda: "_policy_derivation" not in _renderers and DV.PANEL_TITLE not in _renderers and len(_rep_lines) == 3
  and "_policy_derivation" in R._JSON_PAYLOAD_KEYS)

print("\nAE-AG  the real Builder (Streamlit AppTest, stubbed HTTP): v1 normal, Engineering + Fire share the panel")
CALLS = []
_BASE_FIELDS = {"insured": "Example Industries Private Limited", "insurer": "Example General Insurance Co Ltd",
                "policy_no": "OG-26-0000-0001", "date_of_loss": "12-05-2026", "type_of_policy": "ERECTION ALL RISKS"}


def _route(method, url, **kw):
    path = url.split("/api", 1)[-1].split("?")[0]
    CALLS.append((method, path))
    if path == "/health":
        return {"status": "ok", "llm_available": True, "mode": "cloud", "provider": "openai", "models": ["m"],
                "llm_failures": 0, "degraded": False}
    if path == "/credits":
        return {"budget_usd": 25, "spent_usd": 1, "left_usd": 24, "low": False, "exhausted": False,
                "degraded": False, "llm_failures": 0}
    if path == "/workspaces":
        return {"workspaces": ["AKG_DL_26-27_00001"]}
    if path == "/case/list":
        return {"cases": []}
    if path.startswith("/workspace/") and path.endswith("/files"):
        return {"files": [{"name": "Policy.pdf", "indexed": True, "fields": 3}]}
    if path.startswith("/overrides/") and path.endswith("/clauses"):
        return {"candidates": [], "selections": []}
    if path.startswith("/overrides/"):
        return {"overrides": {}, "field_overrides": {}, "header_overrides": {}}
    if path.startswith("/photos"):
        return {"photos": []}
    return {}


class _Resp:
    status_code = 200
    content = b"%PDF-1.4 stub"
    headers = {}

    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._d


import requests  # noqa: E402
requests.get = lambda url, **kw: _Resp(_route("GET", url, **kw))
requests.post = lambda url, **kw: _Resp(_route("POST", url, **kw))
requests.delete = lambda url, **kw: _Resp(_route("DELETE", url, **kw))


def _run(dept, deriv):
    from streamlit.testing.v1 import AppTest
    fields = dict(_BASE_FIELDS)
    if deriv is not None:
        fields["_policy_derivation"] = deriv
    at = AppTest.from_file(os.path.join(_ROOT, "frontend", "app.py"), default_timeout=90)
    at.session_state["session_id"] = "AKG_DL_26-27_00001"
    for k, v in {"page": "report", "rb_step": 3, "rb_department": dept, "rb_report_type": "ILA",
                 "rb_sub_type": "Fire" if dept == "Fire" else "Solar", "rb_prefetch_status": "ready",
                 "rb_fields": fields}.items():
        at.session_state[k] = v
    CALLS.clear()
    at.run()
    at.run()                                           # a rerun (expanders re-evaluated)
    body = " ".join(str(m.value) for m in at.markdown) + " ".join(str(w.value) for w in at.warning) + \
        " ".join(str(getattr(x, "label", "")) for x in at.expander)
    return {"exc": [str(e.value)[:200] for e in at.exception], "calls": sorted(CALLS), "body": body,
            "buttons": sorted(str(b.label) for b in at.button),
            "stored": at.session_state["rb_fields"].get("_policy_derivation")}


_RUNS = {}
_run("Engineering", None)                    # warm-up: installation-level cached reads are paid once per process
for dept in ("Engineering", "Fire"):
    for tag, dv in (("none", None), ("ok", blob(MAIN)), ("failed", _fc_fields["_policy_derivation"]),
                    ("bad", "{not json")):
        try:
            _RUNS[(dept, tag)] = _run(dept, dv)
        except Exception as e:  # noqa: BLE001
            print("         (%s %s: %s: %s)" % (dept, tag, type(e).__name__, e))
            _RUNS[(dept, tag)] = None
for dept in ("Engineering", "Fire"):
    n, o, fl, b = (_RUNS[(dept, t)] for t in ("none", "ok", "failed", "bad"))
    q("AE %s v1 (no _policy_derivation): renders, and the panel is completely absent" % dept,
      lambda: n and not n["exc"] and DV.PANEL_TITLE not in n["body"] and DV.UNREADABLE not in n["body"])
    q("A%s %s: the panel renders with the stored statuses (mixed), per-event expanders and the trigger graph" %
      ("F" if dept == "Engineering" else "G", dept),
      lambda: o and not o["exc"] and DV.PANEL_TITLE in o["body"] and "Coverage: mixed" in o["body"]
      and "Event E1" in o["body"] and "Event E2" in o["body"] and "Trigger graph" in o["body"])
    q("AF2 %s: fail-closed and malformed blobs render their surveyor-only warning, no crash" % dept,
      lambda: fl and b and not fl["exc"] and not b["exc"] and DV.UNAVAILABLE in fl["body"]
      and "RuntimeError: P8 read incomplete" in fl["body"] and DV.UNREADABLE in b["body"])
    q("AF3 %s: the panel adds ZERO backend requests (identical request set with and without it, over two runs)" % dept,
      lambda: n and o["calls"] == n["calls"] == fl["calls"] == b["calls"])
    q("AF4 %s: the panel adds NO button, and the stored _policy_derivation is byte-identical after rendering" % dept,
      lambda: o["buttons"] == n["buttons"] and o["stored"] == blob(MAIN) and b["stored"] == "{not json")
_init = io.open(os.path.join(_ROOT, "frontend", "views", "report", "__init__.py"), encoding="utf-8").read()
q("AG Engineering and Fire call the ONE shared panel (derivation.render) — no second interpretation path",
  lambda: _init.count("derivation.render(ctx.fields)") == 2
  and [f for f in _front if "build_derivation_view" in io.open(f, encoding="utf-8").read()
       or "_policy_derivation" in io.open(f, encoding="utf-8").read()]
  == [os.path.join(_ROOT, "frontend", "views", "report", "derivation.py")])
ok(not _REMOTE, "no non-loopback socket connection was attempted")

print("\n%d checks, %d failed" % tuple(CHECKS))
sys.exit(1 if CHECKS[1] else 0)
