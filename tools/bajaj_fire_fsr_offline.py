"""Write the OFFLINE synthetic Bajaj General Fire FSR (DOCX + PDF) for the visual review -- not a test.

Runs the REAL path on the synthetic case of tools/_bajaj_fsr_fixture.py (every provider / socket /
OCR edge blocked, all storage in a temp folder, a scripted model): upload -> ingestion -> prefetch ->
the FSR narrative -> generation -> DOCX + PDF. Writes, into OUT_DIR (default
D:\\BAJAJ_FIRE_FSR_ACCEPTANCE_<timestamp>), every file name carrying the run's timestamp:

  1_bajaj_fsr_draft_stamp_voucher_*            as generated: a DRAFT (manual part open), the AKG stamp,
                                               the voucher printed by default
  2_bajaj_fsr_final_stamp_voucher_*            illustrative (fictional) manual entries through the REAL
                                               Builder-edit path -- coverage verified with its basis, the
                                               surveyor's own dead-stock percentage carried in the
                                               adjustment, the assessment mailed and consent received --
                                               issued FINAL: the stamp and the voucher
  3_bajaj_fsr_long_layout_*                    pagination specimen (expanded narrative, enclosures,
                                               adjustment rows; no added evidence or assessment fact)
  4a_bajaj_fsr_draft_no_voucher_* / 4b_..._final_no_voucher_*   the voucher deliberately left out
  5_bajaj_fsr_draft_coverage_unconfirmed_*     every entry made but coverage NOT confirmed: no
                                               admissibility conclusion, its FINAL refused
  *.model.json, summary_*.json                 the models both files print and the release outcomes

Usage: venv\\Scripts\\python.exe tools\\bajaj_fire_fsr_offline.py [OUT_DIR]
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def main() -> int:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "D:\\BAJAJ_FIRE_FSR_ACCEPTANCE_%s" % stamp)
    out.mkdir(parents=True, exist_ok=True)
    import _bajaj_fsr_fixture as BF
    from backend.rag import fire_fsr as F
    from fastapi import HTTPException

    def save(gen, name):
        name = "%s_%s" % (name, stamp)            # unique: never mistaken for an earlier sample
        shutil.copy2(gen["docx_path"], out / (name + ".docx"))
        shutil.copy2(gen["pdf_path"], out / (name + ".pdf"))
        (out / (name + ".model.json")).write_text(json.dumps(gen["model"], indent=2, ensure_ascii=False),
                                                  encoding="utf-8")
        return name

    def refusal(sid, **kw):
        try:
            BF.generate(sid, **kw)
        except HTTPException as e:
            return {"status": e.status_code, "code": (e.detail or {}).get("code"), "detail": (e.detail or {}).get("detail")}
        return {"status": 200}

    def info(gen):
        m, rel = gen["model"], gen["report"].get("release", {})
        return {"release": rel.get("state"), "seal_applied": rel.get("seal_applied"),
                "voucher": m["voucher"], "overall_remark": m["values"]["overall_remark"],
                "dead_stock": m["values"]["dead_stock"], "liability": m["values"]["liability_comment"],
                "fsr_blockers": [b["field"] for b in rel.get("fsr_blockers") or []],
                "notes": [n for n in m["notes"] if n.startswith(("FSR_COVERAGE", "FSR_CONSENT", "FSR_DEAD"))]}

    summary = {}
    sid = BF.fresh_sid("bfsr_sample")
    gen = BF.build_case(sid, insurer=F.INSURER)
    # 1. DRAFT as generated
    summary["1_draft"] = dict(info(gen), file=save(gen, "1_bajaj_fsr_draft_stamp_voucher"),
                              final_attempt=refusal(sid, finalize=True))
    # the surveyor completes the manual part in the Builder (illustrative, fictional values)
    handed = dict(gen["handed"])
    handed.update({
        "bfsr_report_received_date": "28-10-2026",
        "bfsr_cc_limit": "Rs. 1,00,00,000 (Cash Credit)",
        "bfsr_dead_stock_pct": "2",
        "bfsr_salvage": "Rs. 13,750 (55 wet rice bags, as agreed with the insured)",
        "bfsr_var_rows": json.dumps([
            {"description": "Building", "amount": "2,10,00,000", "remark": "as per valuation"},
            {"description": "Plant and Machinery", "amount": "1,62,00,000", "remark": "as per fixed asset register"},
            {"description": "Stocks", "amount": "52,40,000", "remark": "as per stock register on 19-07-2026"}]),
        "bfsr_var_total": "4,24,40,000", "bfsr_adequacy_var": "4,24,40,000", "bfsr_adequacy_si": "4,10,00,000",
        "bfsr_adequacy_under_rs": "14,40,000", "bfsr_adequacy_under_pct": "3.39",
        "bfsr_hypothecation_clause": "Qzpur Co-Operative Bank Ltd, Qzpur Main Branch; loan A/c 000120004567891",
        "bfsr_endorsements": "Nil", "bfsr_adjustment_headers": json.dumps(
            ["Description", "Qty", "Rate", "Assessment - Rs", "Claimed - Rs", "Remark"]),
        "bfsr_adjustment_rows": json.dumps([
            {"c1": "Rice bags (wet)", "c2": "55 Nos", "c3": "2,000", "assessment": "1,10,000",
             "c5": "1,25,000", "remark": "rate as per purchase invoice"},
            {"c1": "Motor rewinding (15 HP)", "c2": "1 No", "c3": "18,500", "assessment": "18,500",
             "c5": "22,000", "remark": "as per repairer's bill"},
            {"c1": "Roof sheets (6 Nos)", "c2": "6 Nos", "c3": "4,200", "assessment": "25,200",
             "c5": "30,000", "remark": "replaced"},
            {"c1": "Less: dead / slow-moving stock 2% on stock", "c2": "", "c3": "", "assessment": "(2,200)",
             "c5": "", "remark": "surveyor's assessment of stock ageing"},
            {"c1": "Less: salvage", "c2": "", "c3": "", "assessment": "(13,750)", "c5": "", "remark": ""},
            {"c1": "Less: excess 5%, min Rs. 10,000", "c2": "", "c3": "", "assessment": "(10,000)", "c5": "",
             "remark": "as per policy"}]),
        "bfsr_net_adjusted_loss": "1,27,750", "bfsr_net_adjusted_other": "Rs. 1,77,000 claimed",
        F.COVERAGE_KEY: "Confirmed",
        F.COVERAGE_BASIS_KEY: "Peril cover verified in the policy wording (synthetic sample)",
        F.SHARED_DATE_KEY: "02-11-2026", F.CONSENT_KEY: "Received",
        "bfsr_voucher_print": "Yes",
        # no excess provision is DECIDED applicable in this fixture: the surveyor states the one that
        # applies, its percentage clause kept whole (minimum included) -- never a rupee figure invented
        "bfsr_liability_comment": gen["model"]["values"]["liability_comment"].replace(
            "Rs. " + F.USER_FILL, "5% of claim amount subject to minimum Rs. 10,000"),
    })
    done = BF.generate(sid, manual=handed, finalize=True)
    # 2. completed synthetic FINAL
    summary["2_final"] = dict(info(done), file=save(done, "2_bajaj_fsr_final_stamp_voucher"),
                              enclosures=done["model"]["enclosures"])
    # 3. long layout over the same canonical model (the API download renderers)
    stress = copy.deepcopy(done["report"])
    model = stress[F.MODEL_KEY]
    for key in ("circumstances", "nature_extent"):
        model["values"][key] = "\n\n".join([model["values"][key]] * 5)
    model["enclosures"] += ["Synthetic layout supporting document %d" % i for i in range(1, 26)]
    model["adjustment"]["rows"] += [
        {"c1": "Synthetic pagination item %d" % i, "c2": "1 No", "c3": "1,000",
         "assessment": "1,000", "c5": "1,000", "remark": "Layout specimen only"} for i in range(1, 31)]
    long_name = save({"model": model, "docx_path": BF.R._render_docx(copy.deepcopy(stress), sid),
                      "pdf_path": BF.R._render_pdf(copy.deepcopy(stress), sid)}, "3_bajaj_fsr_long_layout")
    summary["3_long"] = {"file": long_name, "layout_specimen_only": True, "enclosures": len(model["enclosures"]),
                         "adjustment_rows": len(model["adjustment"]["rows"])}
    # 4. the voucher deliberately excluded: a DRAFT and a FINAL
    nv_d = BF.generate(sid, manual=dict(gen["handed"], bfsr_voucher_print="No"))
    nv_f = BF.generate(sid, manual=dict(handed, bfsr_voucher_print="No"), finalize=True)
    summary["4_no_voucher"] = {"draft": dict(info(nv_d), file=save(nv_d, "4a_bajaj_fsr_draft_no_voucher")),
                               "final": dict(info(nv_f), file=save(nv_f, "4b_bajaj_fsr_final_no_voucher"))}
    # 5. every entry made but coverage NOT confirmed
    nocov = {k: v for k, v in handed.items() if k not in (F.COVERAGE_KEY, F.COVERAGE_BASIS_KEY)}
    nc = BF.generate(sid, manual=nocov)
    summary["5_no_coverage"] = dict(info(nc), file=save(nc, "5_bajaj_fsr_draft_coverage_unconfirmed"),
                                    final_attempt=refusal(sid, manual=nocov, finalize=True))
    summary.update(out_dir=str(out), scripted_model_calls=len(BF.ROUTER.calls), real_provider_calls=0,
                   network_attempts=BF.FX.NET["calls"], unscripted=BF.ROUTER.unknown)
    (out / ("summary_%s.json" % stamp)).write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                                                    encoding="utf-8")
    summary["files"] = sorted(p.name for p in out.iterdir())
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
