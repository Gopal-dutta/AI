"""Final offline SIMULATED-AI stress artefacts for visual review (no real model ran).

    venv\\Scripts\\python.exe tools\\report_final_quality_offline.py [OUT_DIR]

Writes Fire_ILA, Engineering_ILA and Engineering_FSR (DOCX + PDF) into OUT_DIR
(default D:\\REPORT_FINAL_QUALITY_OFFLINE_<timestamp>) through the REAL production
path (tools/_report_quality_fixture.py: scripted narrative -> Builder hand-over ->
two rounds of Builder edits -> _generate_report_impl -> _render_docx / _render_pdf),
with STRESS content: 30 affected items with mixed particulars, many Sum Insured /
Excess rows, a related policy with its own claim, several insurer-office
candidates resolved by party_resolver, long addresses / statement / observations /
purview, four annexures, a custom field and section. Sockets and every provider
entry point are poisoned; the manifest records the network-call count (must be 0).
Not a test.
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
sys.path.insert(0, str(ROOT / "tools"))
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX  # noqa: E402

FIRE_ITEMS = [
    ("Glass Door", "Main entrance, 20 × 80 mm toughened", "1 No.", "Cracked"),
    ("Hydraulic Car Lift", "2-post, 4 tonne", "2 Nos.", "Motor burnt"),
    ("CCTV Camera", "Dome, 2 MP", "6 Nos.", "Smoke affected"),
    ("UPS IGBT Module", "10 kVA online UPS", "1 No.", "Charred"),
    ("Server Rack", "42U", "1 No.", ""),
    ("Split AC", "1.5 TR, server room", "2 Nos.", "Outer casing damaged"),
    ("Wheel Alignment Machine", "3D imaging type", "1 No.", "Reported non-functional"),
    ("Paint Booth Exhaust Fan", "", "2 Nos.", "Charred"),
    ("Air Compressor", "7.5 HP, 500 L receiver", "1 No.", ""),
    ("Spare Parts Stock", "Filters, belts and bearings", "", "Smoke affected"),
] + [(f"Showroom Display Panel {i}", "ACP cladding, 8 ft × 4 ft" if i % 2 else "", f"{i} Nos." if i % 3 else "",
      "Heat affected" if i % 4 == 0 else "") for i in range(1, 21)]

ENG_ITEMS = [(f"IGBT Power Module {i:02d}", "1700 V, 1400 A, OEM part no. FF1400R17IP4, converter stack "
              + ("A" if i % 2 else "B") + ", nacelle-mounted SCADA-monitored", "1 No." if i % 3 else "",
              "Burn marks at terminals" if i % 4 == 0 else "") for i in range(1, 21)] + [
    ("DC Link Capacitor Bank", "1100 µF, 1100 V DC", "6 Nos.", "Bulged"),
    ("Converter Control Board", "OEM CCU v4.2", "1 No.", ""),
    ("Grid-side Reactor", "3-phase, 690 V AC", "1 No.", "Overheating marks"),
    ("Generator Slip Ring", "", "1 Set", ""),
    ("Pitch Battery Pack", "VRLA, 24 V", "3 Nos.", ""),
    ("Cooling Fan Assembly", "AC, 400 V", "4 Nos.", "Reported non-functional"),
    ("Fibre Optic Patch Cord", "Multimode, SC-SC", "12 Nos.", ""),
    ("Nacelle Junction Box", "IP65", "1 No.", ""),
    ("Yaw Drive Encoder", "", "", ""),
    ("Main Circuit Breaker Trip Unit", "ACB 2500 A", "1 No.", "Tripped, contacts pitted"),
]

LONG_ADDR = ("Unit No. 14, Third Floor, Synthetic Industrial Estate Phase II, Opposite Synthetic Bus Depot, "
             "Near Synthetic Railway Crossing, Mathura Road, Faridabad District, Haryana 121004")


def rows(items):
    return [{"item": a, "specification": b, "quantity": c, "condition": d, "location": "", "category": ""}
            for a, b, c, d in items]


def main(out_dir: str) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    FX.offline(FX.tmpdir("final_offline_"))
    from backend.rag import affected_items as AI
    from backend.rag import party_resolver as PR
    from views.report import policy as POL
    manifest = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                "note": "SIMULATED provider answers (ScriptRouter) -- no real AI model ran; synthetic case data",
                "outputs": {}}

    def save(name, H, rep):
        d, p = H.render(rep)
        for src, ext in ((d, ".docx"), (p, ".pdf")):
            shutil.copy2(src, os.path.join(out_dir, name + ext))
        manifest["outputs"][name] = [name + ".docx", name + ".pdf"]

    # ── Fire ILA ────────────────────────────────────────────────────────────
    case = FX.fire_case()
    f = case["fields"]
    f["insured"] = "M/s. Synthetic Motors Pvt. Ltd.\n" + LONG_ADDR
    # several insurer-office candidates, resolved by contractual relationship
    repo = {"documents": {
        FX.FIRE_POLICY_FILE: {"doc_type": "POLICY", "fields": {
            "insurer": "Synthetic General Insurance Co. Ltd.\nRegistered Office: Synthetic House, "
                       "Nariman Point, Mumbai 400021", "policy_no": f["policy_no"]}},
        FX.FIRE_MAIL_FILE: {"doc_type": "INTIMATION", "fields": {
            "insurer": "Synthetic General Insurance Co. Ltd.\nCommercial Claims Team, 2nd Floor, "
                       "Barakhamba Road, New Delhi 110001", "policy_no": f["policy_no"]}},
        FX.FIRE_PG_FILE: {"doc_type": "POLICY", "fields": {
            "insurer": "Other Assurance Ltd.\nPolicy Issuing Office: Connaught Place, New Delhi 110002",
            "policy_no": "SYN/PG/2026/2222"}}}}
    PR.apply(f, case["prov"], repo, {"insurer": "Synthetic General Insurance Co. Ltd."},
             {FX.FIRE_MAIL_FILE: "Regards, Commercial Claims Team, 2nd Floor, Barakhamba Road"})
    H = FX.Harness(case, "zqx_final_fire")
    H.prepare_narrative()
    H0 = H.handed()
    si0, ex0 = POL.json_rows(H0["fire_si_rows"]), POL.json_rows(H0["fire_excess_rows"])
    obs = [
        "The showroom and the rear workshop were inspected bay by bay; the fire-affected area was "
        "confined to the workshop's spare-parts store and the adjoining server room (Annexure: "
        + FX.FIRE_JIR_FILE + ").",
        "The insured stated that the security guard on night duty noticed smoke from the store at about "
        "4:50 AM and raised the alarm (Annexure: " + FX.FIRE_STMT_FILE + ").",
        "Soot deposits were visible on the walls and the false ceiling of the server room, with heavier "
        "deposits near the ceiling of the spare-parts store.",
        "The electrical distribution board adjoining the store showed burn marks at two outgoing feeders; "
        "the exact cause has not been conclusively established.",
        "The hydraulic car lifts in bays 3 and 4 were reported non-functional after the incident; their "
        "motors are to be inspected by the OEM's service engineer.",
        "The showroom display panels nearest the workshop door showed heat-affected cladding; the "
        "remaining panels were found intact.",
        "The policy schedule records the plant and machinery, stock and building as separate items of "
        "Section I (Annexure: " + FX.FIRE_POLICY_FILE + ").",
        "A separate plate glass policy covering the same premises was produced; its claim is registered "
        "separately (Annexure: " + FX.FIRE_PG_FILE + ").",
        "The insured has been requested to submit the repair estimates, the purchase invoices of the "
        "damaged equipment and the fire brigade report.",
        "Salvage, if any, will be assessed once the damaged equipment has been tested by the respective "
        "service engineers.",
    ]
    stmt = ("I am working as a security guard at the showroom since 2023. On the night of 30-09-2026 I was on "
            "duty from 8:00 PM. At about 4:50 AM on 01-10-2026 I noticed smoke coming out from the spare parts "
            "store at the rear of the workshop. I immediately raised an alarm and called the manager on his "
            "mobile phone. The manager reached the showroom at about 5:20 AM and called the fire brigade. "
            "I did not see anybody enter the store during the night. ") * 2
    edits = []
    for rnd in (1, 2):
        pay = dict(H0, **{AI.ROWS_KEY: AI.dumps(rows(FIRE_ITEMS))})
        pay.update({
            "fire_si_rows": json.dumps([dict(si0[0], description=d, amount=a) for d, a in (
                ("Building", "4,50,00,000"), ("Plant & Machinery", "3,50,00,000"),
                ("Stock of New Cars", "2,40,00,000"), ("Spare Parts Stock", "1,20,00,000"),
                ("Furniture, Fixtures & Fittings", "60,00,000"), ("Electrical Installations", "40,00,000"))],
                ensure_ascii=False),
            "fire_excess_rows": json.dumps([dict(ex0[0], claim_type=c, text=t) for c, t in (
                ("Material Damage", "5% of claim amount subject to minimum Rs. 10,000"),
                ("Earthquake", "5% of Sum Insured"), ("Terrorism", "As per the terrorism clause"),
                ("Machinery Breakdown", "Rs. 25,000 each and every loss"))], ensure_ascii=False),
            "fire_observations_final": "\n".join("• " + o for o in obs),
            "fire_eyewitness": stmt.strip(),
            "fire_provision_amount": "8,20,000" if rnd == 1 else "8,40,000",
            "fire_pp_cause": ("The fire was first noticed as smoke from the spare-parts store. The physical "
                              "evidence (soot pattern, the burn marks at the distribution board) is consistent "
                              "with a fire originating in or near the store; the exact cause has not been "
                              "conclusively established and is under investigation. ") * 3,
        })
        extra = dict(custom_fields={"1. CLAIM DETAILS": [{"key": "custom_1_fx", "label": "FIRE BRIGADE CALL",
                                                          "value": "Received 5:24 AM, two tenders attended"}]},
                     custom_sections=[{"id": "fx", "name": "DOCUMENTS AWAITED",
                                       "rows": [{"label": "Awaited", "value": "Repair estimates, purchase "
                                                 "invoices, fire brigade report"}]}])
        rep = H.generate(pay, None, **extra)
        edits.append(rep)
    save("Fire_ILA", H, edits[-1])

    # ── Engineering ILA + FSR ──────────────────────────────────────────────
    for rtype in ("ILA", "FSR"):
        case = FX.eng_case(rtype)
        case["fields"]["insured"] = "M/s. Synthetic Windpower Ltd.\n" + LONG_ADDR
        H = FX.Harness(case, "zqx_final_eng_" + rtype.lower())
        H.prepare_narrative()
        E0 = H.handed()
        sir = json.loads(E0["si_ai_rows"])
        tmpl = next((r for r in sir if str(r.get("amount") or "").strip()), sir[-1])
        si = [dict(tmpl, sl_no=str(i + 1), description=d, amount=a, selected=True) for i, (d, a) in enumerate((
            ("Wind Turbine Generators (10 Nos.)", "1,20,00,00,000"), ("Foundations", "12,00,00,000"),
            ("Internal Electrical Lines", "8,50,00,000"), ("Pooling Sub-station", "15,00,00,000"),
            ("SCADA System", "2,00,00,000"), ("Transformers 33 kV", "6,00,00,000"),
            ("Converter Spares", "1,50,00,000"), ("Control Room Building", "1,20,00,000"),
            ("Approach Roads", "90,00,000"), ("Met Mast", "45,00,000"), ("Crane Pads", "40,00,000"),
            ("Boundary Wall", "25,00,000"), ("Fire Fighting System", "20,00,000"),
            ("Office Equipment", "10,00,000"), ("Debris Removal", "5,00,000")))]
        pay = dict(E0, **{AI.ROWS_KEY: AI.dumps(rows(ENG_ITEMS))})
        pay.update({"si_ai_rows": json.dumps(si, ensure_ascii=False),
                    "policy_excess": "• Machinery Breakdown: 5% of claim subject to minimum Rs. 1,00,000\n"
                                     "• Electrical / Electronic Equipment: Rs. 50,000 each and every loss\n"
                                     "• Business Interruption: 7 days time excess",
                    "deductible_excess": "5% of claim subject to minimum Rs. 1,00,000"})
        obs = ("• The 2100 kW generator of WTG-07 tripped on 12-09-2026 on a converter fault alarm recorded by "
               "the SCADA system (Annexure: Intimation Mail).\n"
               "• Two IGBT modules of the converter stack showed burn marks at their terminals; the OEM service "
               "report attributes the trip to their failure (Annexure: OEM Report).\n"
               "• The DC link capacitor bank showed bulging on six capacitors; insulation resistance values "
               "recorded by the OEM engineer were within limits for the remaining components "
               "(Annexure: OEM Test Report).\n"
               "• The remaining nine machines were generating normally at the time of survey, and the SCADA "
               "event log for the preceding 30 days shows no grid disturbance (Annexure: SCADA Log).\n"
               "• The OEM has quoted for the replacement of the failed converter components; the quotation is "
               "under review.")
        if rtype == "ILA":
            pay["ila_occurrence"] = obs
        else:
            pay["observation_and_findings"] = obs
        save("Engineering_" + rtype, H, H.generate(pay, None, custom_fields={"6. LOSS DETAILS": [
            {"key": "custom_6_fx", "label": "OEM Service Ticket", "value": "SR-2026-09-4471"}]}))

    manifest["network_calls"] = FX.NET["calls"]
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1)
    return manifest


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else r"D:\REPORT_FINAL_QUALITY_OFFLINE_" + \
        datetime.now().strftime("%Y%m%d_%H%M%S")
    print(json.dumps(main(out), indent=1))
    print("written:", out)
