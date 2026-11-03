"""Write the OFFLINE synthetic Bajaj General Fire FSR (DOCX + PDF) for the visual review -- not a test.

Runs the REAL path on the synthetic case of tools/_bajaj_fsr_fixture.py (every provider / socket /
OCR edge blocked, all storage in a temp folder, a scripted model): upload -> ingestion -> prefetch ->
the FSR narrative -> generation -> DOCX + PDF. Writes, into OUT_DIR (default
D:\\BAJAJ_FIRE_FSR_OFFLINE_<timestamp>):

  sample_bajaj_fire_fsr_draft.docx / .pdf      a policy of the template's own insurer, as generated: an
                                               unsigned DRAFT (manual part open, no seal, no voucher)
  sample_bajaj_fire_fsr_final.docx / .pdf      the same report after illustrative (fictional) manual
                                               entries through the REAL Builder-edit path, issued FINAL:
                                               sealed, no voucher
  sample_bajaj_fire_fsr_voucher.docx / .pdf    separate optional, unexecuted voucher example
  sample_bajaj_fire_fsr_long.docx / .pdf       synthetic pagination stress variant (not an issued claim)
  sample_bajaj_fire_fsr_insurer_mismatch.docx / .pdf  the fixture's other-insurer case: a draft (its
                                               FINAL issue refused -- recorded in the summary)
  *.model.json, summary.json                   the models both files print (+ surveyor-only notes) and
                                               the release outcomes

Usage: venv\\Scripts\\python.exe tools\\bajaj_fire_fsr_offline.py [OUT_DIR]
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "D:\\BAJAJ_FIRE_FSR_OFFLINE_%s" % time.strftime("%Y%m%d_%H%M%S"))
    out.mkdir(parents=True, exist_ok=True)
    import _bajaj_fsr_fixture as BF
    from backend.rag import fire_fsr as F
    from fastapi import HTTPException

    def save(gen, name):
        shutil.copy2(gen["docx_path"], out / (name + ".docx"))
        shutil.copy2(gen["pdf_path"], out / (name + ".pdf"))
        (out / (name + ".model.json")).write_text(json.dumps(gen["model"], indent=2, ensure_ascii=False),
                                                  encoding="utf-8")

    def refusal(sid, **kw):
        try:
            BF.generate(sid, **kw)
        except HTTPException as e:
            return {"status": e.status_code, "code": (e.detail or {}).get("code"), "detail": (e.detail or {}).get("detail")}
        return {"status": 200}

    summary = {}
    sid = BF.fresh_sid("bfsr_sample")
    gen = BF.build_case(sid, insurer=F.INSURER)
    save(gen, "sample_bajaj_fire_fsr_draft")
    summary["draft"] = {"release": gen["report"].get("release", {}).get("state"),
                        "seal_applied": gen["report"]["release"].get("seal_applied"),
                        "fsr_blockers": [b["field"] for b in gen["report"]["release"].get("fsr_blockers") or []],
                        "final_attempt": refusal(sid, finalize=True)}
    # the surveyor completes the manual part in the Builder (illustrative, fictional values)
    handed = dict(gen["handed"])
    handed.update({
        "bfsr_report_received_date": "28-10-2026",
        "bfsr_cc_limit": "Cash credit limit Rs. 1,00,00,000 (as stated by the insured; sanction letter awaited)",
        "bfsr_liability_comment": "Subject to the policy terms and conditions, the loss is assessed below for the "
                                  "underwriters' consideration.",
        "bfsr_dead_stock": "No dead or slow-moving stock was reported by the insured.",
        "bfsr_salvage": "Rs. 13,750 (55 wet rice bags, as agreed with the insured)",
        "bfsr_var_rows": json.dumps([
            {"description": "Building", "amount": "2,10,00,000", "remark": "as per valuation"},
            {"description": "Plant and Machinery", "amount": "1,62,00,000", "remark": "as per fixed asset register"},
            {"description": "Stocks", "amount": "52,40,000", "remark": "as per stock register on 19-07-2026"}]),
        "bfsr_var_total": "4,24,40,000", "bfsr_adequacy_var": "4,24,40,000", "bfsr_adequacy_si": "4,10,00,000",
        "bfsr_adequacy_under_rs": "14,40,000", "bfsr_adequacy_under_pct": "3.39",
        "bfsr_hypothecation_clause": "Qzpur Co-operative Bank Ltd (Agreed Bank Clause)",
        "bfsr_endorsements": "Nil", "bfsr_adjustment_headers": json.dumps(
            ["Description", "Qty", "Rate", "Assessment - Rs", "Claimed - Rs", "Remark"]),
        "bfsr_adjustment_rows": json.dumps([
            {"c1": "Rice bags (wet)", "c2": "55 Nos", "c3": "2,000", "assessment": "1,10,000",
             "c5": "1,25,000", "remark": "rate as per purchase invoice"},
            {"c1": "Motor rewinding (15 HP)", "c2": "1 No", "c3": "18,500", "assessment": "18,500",
             "c5": "22,000", "remark": "as per repairer's bill"},
            {"c1": "Roof sheets (6 Nos)", "c2": "6 Nos", "c3": "4,200", "assessment": "25,200",
             "c5": "30,000", "remark": "replaced"},
            {"c1": "Less: salvage", "c2": "", "c3": "", "assessment": "(13,750)", "c5": "", "remark": ""},
            {"c1": "Less: excess 5%, min Rs. 10,000", "c2": "", "c3": "", "assessment": "(10,000)", "c5": "",
             "remark": "as per policy"}]),
        "bfsr_net_adjusted_loss": "1,29,950", "bfsr_net_adjusted_other": "Rs. 1,77,000 claimed",
        "bfsr_overall_remark": "The survey was carried out with the cooperation of the insured's representatives.",
        "bfsr_surveyor_name": "Q. Surveyor (fictional)",
        "bfsr_voucher_include": "No",
    })
    done = BF.generate(sid, manual=handed, finalize=True)
    save(done, "sample_bajaj_fire_fsr_final")
    summary["final"] = {"release": done["report"]["release"].get("state"),
                        "seal_applied": done["report"]["release"].get("seal_applied"),
                        "enclosures": done["model"]["enclosures"],
                        "voucher": done["model"]["voucher"]}
    voucher = BF.generate(sid, manual=dict(handed, bfsr_voucher_include="Yes"), finalize=True)
    save(voucher, "sample_bajaj_fire_fsr_voucher")
    # Expand a synthetic layout model while retaining its original detailed narrative.
    # These are the API download renderers over the same canonical model. This specimen
    # exercises pagination; it does not assert additional evidence or assessment facts.
    stress = copy.deepcopy(done["report"])
    model = stress[F.MODEL_KEY]
    for key in ("circumstances", "nature_extent"):
        model["values"][key] = "\n\n".join([model["values"][key]] * 5)
    model["values"]["overall_remark"] = "\n".join("Synthetic layout review line %d." % i for i in range(1, 31))
    model["enclosures"] += ["Synthetic layout supporting document %d" % i for i in range(1, 26)]
    model["adjustment"]["rows"] += [
        {"c1": "Synthetic pagination item %d" % i, "c2": "1 No", "c3": "1,000",
         "assessment": "1,000", "c5": "1,000", "remark": "Layout specimen only"} for i in range(1, 31)]
    save({"model": model, "docx_path": BF.R._render_docx(copy.deepcopy(stress), sid),
          "pdf_path": BF.R._render_pdf(copy.deepcopy(stress), sid)}, "sample_bajaj_fire_fsr_long")
    summary["long"] = {"layout_specimen_only": True, "enclosures": len(model["enclosures"]),
                       "adjustment_rows": len(model["adjustment"]["rows"])}
    # the fixture's own case: a policy of ANOTHER insurer than the one this format prints
    sid_m = BF.fresh_sid("bfsr_sample_mismatch")
    mis = BF.build_case(sid_m)
    save(mis, "sample_bajaj_fire_fsr_insurer_mismatch")
    summary["insurer_mismatch"] = {"release": mis["report"]["release"].get("state"),
                                   "insurer_check": mis["report"]["release"].get("insurer_check"),
                                   # even with the manual part complete, FINAL waits for the insurer conflict
                                   "final_attempt": refusal(sid_m, manual=dict(mis["handed"], **{
                                       k: handed[k] for k in F.MANUAL_KEYS if k in handed}), finalize=True)}
    summary.update(out_dir=str(out), scripted_model_calls=len(BF.ROUTER.calls), real_provider_calls=0,
                   network_attempts=BF.FX.NET["calls"],
                   unscripted=BF.ROUTER.unknown)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    summary["files"] = sorted(p.name for p in out.iterdir())
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
