"""Offline simulated-AI report artefacts for visual review (no real model ran).

    venv\\Scripts\\python.exe tools\\report_quality_offline.py [OUT_DIR]

Writes Fire ILA (English statement + a Hindi-statement variant), Engineering ILA
and Engineering FSR as DOCX + PDF into OUT_DIR (default
D:\\REPORT_QUALITY_OFFLINE_<timestamp>), through the REAL production path:
prepared narrative (scripted provider answers, tools/_report_quality_fixture.py)
-> the Builder hand-over -> two rounds of Builder edits -> _generate_report_impl
-> _render_docx / _render_pdf. Sockets and every provider entry point are
poisoned; a manifest records the provider-call count (scripted only) and the
network-call count (must be 0).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from tools import _report_quality_fixture as FX  # noqa: E402


def main(out_dir: str) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    FX.offline(FX.tmpdir("rq_offline_"))
    from views.report import policy as POL
    from views.report import payload as PAY
    manifest = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                "note": "SIMULATED provider answers (ScriptRouter) -- no real AI model ran",
                "outputs": {}}

    def save(name, H, rep):
        d, p = H.render(rep)
        dd, pp = os.path.join(out_dir, name + ".docx"), os.path.join(out_dir, name + ".pdf")
        shutil.copyfile(d, dd)
        shutil.copyfile(p, pp)
        manifest["outputs"][name] = {"docx": dd, "pdf": pp}

    for name, answer in (("Fire_ILA_Offline", FX.STATEMENT_EN_ANSWER),
                         ("Fire_ILA_Offline_HindiStatement", FX.STATEMENT_HI_ANSWER)):
        case = FX.fire_case(answer)
        H = FX.Harness(case, "zqx_offline_" + name.lower())
        H.prepare_narrative()
        h = H.handed()
        pay = dict(h)
        # Builder edits (round 2 of 2 is what prints): SI amount + description,
        # excess, a scalar, the narrative, the statement.
        for n in (1, 2):
            rows = POL.fire_rows_with_edit(POL.json_rows(h["fire_si_rows"]), 1,
                                           "Stock of New Cars", f"5,0{n},00,000", "fire_si_rows")
            pay["fire_si_rows"] = json.dumps(rows, ensure_ascii=False)
            pay["fire_provision_amount"] = f"8,{n}0,00,000"
            pay["fire_eyewitness"] = h["fire_eyewitness"]
        rep = H.generate(pay)
        save(name, H, rep)
        manifest["outputs"][name]["provider_calls_scripted"] = len(case["router"].calls)
        manifest["outputs"][name]["statement_record"] = json.loads(h.get("fire_statement") or "{}")

    for rtype in ("ILA", "FSR"):
        case = FX.eng_case(rtype)
        if rtype == "FSR":
            case["fields"].update({
                "incident_in_brief": "On 12-09-2026 WTG-07 tripped on a converter fault alarm "
                                     "recorded by the SCADA system (Annexure: " + FX.ENG_JIR_FILE + ").",
                "cause_of_loss": "THE OEM REPORT ATTRIBUTES THE TRIP TO THE FAILURE OF TWO IGBT MODULES.",
                "nature_extent_of_damage": "Two IGBT modules of the converter were burnt at\ntheir terminals.",
                "observation_and_findings": FX.ENG_OCCURRENCE})
        H = FX.Harness(case, "zqx_offline_eng_" + rtype.lower())
        if rtype == "ILA":
            H.prepare_narrative()
        h = H.handed()
        pay = dict(h)
        pay["si_ai_row_1"] = "1,21,00,00,000"
        pay["si_ai_rows"] = PAY._si_rows_for_payload(pay, set())
        pay["policy_excess"] = "5% of claim amount subject to minimum Rs. 1,00,000"
        rep = H.generate(pay)
        save(f"Engineering_{rtype}_Offline", H, rep)
        manifest["outputs"][f"Engineering_{rtype}_Offline"]["provider_calls_scripted"] = \
            len(case["router"].calls)

    manifest["network_calls"] = FX.NET["calls"]
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return manifest


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else \
        r"D:\REPORT_QUALITY_OFFLINE_" + datetime.now().strftime("%Y%m%d_%H%M%S")
    m = main(out)
    print(json.dumps({k: v for k, v in m.items() if k != "outputs"}, indent=1))
    for k, v in m["outputs"].items():
        print(k, v["docx"], v["pdf"])
    sys.exit(1 if m["network_calls"] else 0)
