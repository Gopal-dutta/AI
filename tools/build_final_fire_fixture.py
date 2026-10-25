"""Author synthetic sources and an independent pre-generation fact manifest.

No application imports or provider calls. JSON holds compact text equivalents
so a clean clone needs no binary source evidence or private claim storage.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "tools/fixtures/final_fire_ila_acceptance"
MARK = "SYNTHETIC TEST EVIDENCE — NOT A REAL CLAIM"
INSURED = "Zyphora Foods Private Limited"
INSURER = "Fable Horizon Assurance Limited"
PLACE = "Plot 17, Veyra Test Industrial Estate, Fictional District 000777"
POLICY = "SYN/SFSP/TEST/2026/0041"


def build():
    docs = {}
    def doc(name, kind, text, fields):
        docs[name] = dict(type=kind, text=MARK + "\n" + text, fields=fields)
    items1 = [dict(item="Solar PV module", quantity="8", unit="Nos", specification="540 Wp each",
                   condition="Cracked glass and burn marks", verification_status="OBSERVED"),
              dict(item="Solar inverter 50 kW", quantity="1", unit="No", specification="50 kW grid-tied",
                   condition="Burnt externally", verification_status="OBSERVED")]
    items2 = [dict(items1[0], quantity="12", condition="Cracked glass and burn marks; four additional micro-cracked modules confirmed by EL testing"),
              dict(items1[1], condition="Burnt internally after dismantling"),
              dict(item="IGBT power module", quantity="1", unit="No", condition="Burnt internally", verification_status="OBSERVED"),
              dict(item="DC capacitor bank", quantity="1", unit="Set", condition="Burnt internally", verification_status="OBSERVED")]
    doc("01-Intimation.txt", "INTIMATION",
        "From: Synthetic Claims Desk\nSent: 21 July 2026 10:05\nTo: Surveyors\nSubject: Claim intimation and appointment\n"
        f"We appoint you to survey the reported fire loss under policy {POLICY}. The insured reported a fire on "
        f"20-07-2026 at {PLACE}. At about 2:30 PM the security guard first noticed smoke from the rooftop inverter room. "
        "He informed the plant manager at 2:35 PM. The manager isolated the main breaker and called the fire brigade "
        "at 2:42 PM. The fire tender arrived at 3:01 PM and the fire was extinguished by 3:35 PM. "
        "The exact cause remains to be established. The early report mentions 10 affected modules; physical verification is pending.",
        dict(date_of_loss="20-07-2026", intimation_date="21-07-2026", location_of_loss=PLACE,
             cause_of_loss_short="Fire in the rooftop solar inverter room; exact cause not established", time_of_loss="about 2:30 PM"))
    polfacts = dict(policy_no=POLICY, policy_period="01-04-2026 to 31-03-2027", insured=INSURED, insurer=INSURER,
                    insurer_address="8 Fictional Review Avenue, Veyra Test District 000777",
                    type_of_policy="Standard Fire and Special Perils Policy", risk_location=PLACE, occupancy="Agro processing unit")
    doc("02-Policy.txt", "POLICY",
        "POLICY SCHEDULE\nStandard Fire and Special Perils Policy\n" +
        "\n".join(k.replace("_", " ") + ": " + v for k,v in polfacts.items()) +
        "\nConstruction: Pucca RCC framed building, G+1, GI sheet roof over the rear shed on steel trusses.\n"
        "Built-up area: 2,400 sq. m\nSUM INSURED TABLE\nBuilding | Rs. 2,00,00,000\n"
        "Plant and Machinery including rooftop solar plant | Rs. 1,50,00,000\nStock | Rs. 50,00,000\n"
        "Total Sum Insured: Rs. 4,00,00,000\nExcess: 5% of claim amount subject to minimum Rs. 10,000.\n"
        "The schedule includes the rooftop solar plant within Plant and Machinery. No final admissibility is stated here.", polfacts)
    doc("03-Endorsement.txt", "ENDORSEMENT",
        f"POLICY ENDORSEMENT\nPolicy: {POLICY}\nEffective: 01-04-2026\nRooftop solar plant is included within "
        "the existing Plant and Machinery Sum Insured of Rs. 1,50,00,000. This endorsement adds no separate Sum Insured.",
        dict(policy_no=POLICY, key_values={"effect": "rooftop solar plant included within existing P&M SI; no additional SI"}))
    doc("04-Claim form.txt", "CLAIM_FORM",
        f"FIRE CLAIM FORM\nInsured: {INSURED}\nPolicy No: {POLICY}\nDate: 22-07-2026\nDate of loss: 20-07-2026\n"
        "Claim amount: Rs. 16,80,000\nThe insured initially reported 10 affected solar modules and one inverter. "
        "The quantity is subject to inspection. The unit processes and packs grain products. The cause is not confirmed.",
        dict(claim_bill_amount="16,80,000", reported_loss="Fire affecting solar inverter and modules",
             business_description="agro processing and grain packing", date_of_loss="20-07-2026"))
    construction = ("During our survey, the premises were observed as a G+1 RCC framed building with a GI sheet roof "
                    "over the rear shed on steel trusses. No kutcha or temporary structures were observed in the premises.")
    doc("05-JIR first.txt", "JIR",
        f"JOINT INSPECTION REPORT\nDate of survey: 25-07-2026\nPlace held at: {PLACE}\n"
        "Held in presence of: Mr. Rivan Testperson, Plant Manager\n" + construction +
        "\nThe 50 kW solar inverter was burnt externally. Eight (8 Nos) 540 Wp solar PV modules had cracked glass "
        "and burn marks. The inverter room walls carried soot. The inverter had not been dismantled and its internal "
        "condition could not be verified. Testing was pending. The AC distribution board and earthing were intact. "
        "The claimed count of 10 modules was not treated as physically verified. The List of preliminary required "
        "documents was issued by email on 23-07-2026; purchase records and the final OEM cause report were requested. Police complaint reference "
        "SYN/GD/TEST/022 was mentioned by the insured; its copy was requested.",
        dict(date_of_survey="25-07-2026", place_held_at=PLACE, held_in_presence_of="Mr. Rivan Testperson, Plant Manager",
             item_quantities=items1, lor_date="23-07-2026"))
    doc("06-JIR second.txt", "JIR",
        f"JOINT INSPECTION REPORT (RE-INSPECTION)\nDate of survey: 06-08-2026\nPlace held at: {PLACE}\n"
        "Held in presence of: Mr. Rivan Testperson, Plant Manager\nThe inverter was dismantled in our presence. "
        "Its IGBT power module and DC capacitor bank were burnt internally. EL testing identified four additional "
        "micro-cracked 540 Wp modules. The latest verified total is 12 Nos solar PV modules, including the 8 recorded "
        "at the first inspection; the quantities must not be added. The insured ordered a replacement inverter. "
        "Installation and commissioning remain pending. The damaged inverter and modules were preserved as salvage. "
        "The GI sheet roof over the rear shed on steel trusses was confirmed. The exact ignition cause remains unestablished.",
        dict(date_of_survey="06-08-2026", place_held_at=PLACE, held_in_presence_of="Mr. Rivan Testperson, Plant Manager",
             item_quantities=items2))
    bodies = {
        "07-Insured statement.txt": ("Director", "I am the director of the insured unit. We process and pack grain products. "
            "I was informed by our plant manager that smoke was noticed on 20-07-2026. I did not witness the start of the fire. "
            "We initially reported 10 affected modules, subject to inspection. We requested technical verification of the inverter."),
        "08-Eyewitness statement.txt": ("Security Guard", "I am the security guard on duty at this unit. On 20-07-2026 at about "
            "2:30 PM I noticed smoke coming out of the rooftop inverter room. I informed the plant manager at 2:35 PM. "
            "The manager switched off the main breaker and called the fire brigade. I gave the [illegible] keys to the manager. "
            "The fire tender arrived at about 3:01 PM. I did not see how the fire started.")}
    for name, (role, body) in bodies.items():
        doc(name, "STATEMENT", "Statement of " + role + "\n" + body,
            dict(statement_by=role, statement_summary=body))
    doc("09-Construction.txt", "GENERAL",
        "SITE CONSTRUCTION RECORD\nG+1 RCC framed building. Roof over the rear shed: GI sheets on steel trusses.\n"
        "Measured built-up area: 2,500 sq. m. The policy schedule records 2,400 sq. m. The area difference requires verification.\n"
        "The plot area is 6,000 sq. m and must not be described as built-up area.",
        dict(key_values={"built-up area": "2,500 sq. m", "plot area": "6,000 sq. m", "area conflict": "policy 2,400 vs site 2,500 sq. m"}))
    doc("10-Quotation.txt", "INVOICE",
        f"TECHNICAL REPAIR / REPLACEMENT QUOTATION\nTo: {INSURED}\nQuotation: SYN/Q/TEST/052\nDate: 28-07-2026\n"
        "50 kW grid-tied inverter, solar PV modules and associated technical work: total Rs. 14,20,000. "
        "The quotation is an estimate, not an agreed loss or a formal claim settlement. Final technical scope is subject to dismantling.",
        dict(repair_estimate="14,20,000", invoice_no="SYN/Q/TEST/052", supplier="Fictional Solar Service Workshop"))
    doc("11-Damage inventory.txt", "GENERAL",
        "INSURED'S DAMAGE INVENTORY\nItem | Quantity | Condition | Status\nSolar PV modules, 540 Wp | 10 Nos | "
        "Reported affected | Not physically verified in this list\nSolar inverter, 50 kW | 1 No | Reported burnt | "
        "Internal damage subject to dismantling\nThis is the insured's initial list; subsequent JIR findings determine the verified quantity.",
        dict(item_quantities=[dict(item="Solar PV module", quantity="10", unit="Nos", condition="Reported affected",
                                  verification_status="NOT_PHYSICALLY_VERIFIED")]))
    doc("12-Newspaper.txt", "GENERAL",
        "NEWSPAPER CUTTING\nFictional Veyra Chronicle, test edition, dated 22-07-2026\nHeadline: Smoke at industrial unit\n"
        "The fictional newspaper reports a fire on 20-07-2026 at an agro processing unit in Veyra Test Industrial Estate. "
        "Fire tenders attended. The article does not name the insured and does not establish a technical cause.",
        dict(key_values={"publication": "Fictional Veyra Chronicle", "publication_date": "22-07-2026", "incident_date": "20-07-2026"}))
    doc("13-Police record.txt", "FIR",
        "SYNTHETIC POLICE COMPLAINT RECORD — NOT GOVERNMENT-ISSUED\nFictional Veyra Test Police Station\n"
        "Complaint/GD No: SYN/GD/TEST/022\nRegistered: 22-07-2026\nOccurrence: 20-07-2026\n"
        "Complainant: Rivan Testperson, Plant Manager\nReported fire at the rooftop inverter room of the unit at " + PLACE +
        ". The complaint records the account supplied by the complainant; it does not confirm a short circuit. Inquiry remains pending.",
        dict(date_of_loss="20-07-2026", key_values={"GD No": "SYN/GD/TEST/022", "registration_date": "22-07-2026", "inquiry": "pending"}))
    doc("14-Technical report.txt", "GENERAL",
        "TECHNICAL INSPECTION REPORT\nFictional Solar Service Workshop\nDate: 27-07-2026\n"
        "The AC distribution board and earthing were found intact after the fire. An electrical fault is one possible "
        "explanation, but the cause cannot be established before dismantling and further testing. A short circuit is not confirmed. "
        "No restoration or successful commissioning test is certified by this report.",
        dict(key_values={"AC distribution board": "intact", "cause": "uncertain; further testing required"}))
    doc("15-Supplementary correspondence.txt", "INTIMATION",
        "From: Synthetic Claims Desk\nSent: 07 August 2026 11:20\nSubject: Supplementary records and pending requirements\n"
        "The second survey was completed on 06-08-2026. The police complaint copy SYN/GD/TEST/022 and the Fictional Veyra "
        "Chronicle clipping are now submitted. A separate glass-only policy SYN/GLASS/TEST/0002 was mentioned by the insured; "
        "its terms remain to be verified and its Sum Insured must not be added to this policy. No glass damage is claimed. "
        "Our letter of requirements was issued on 23-07-2026. Purchase records and the final OEM cause report remain awaited. "
        "The replacement inverter has been ordered; installation and commissioning are pending.",
        dict(lor_date="23-07-2026", documents_collected="police complaint copy and newspaper clipping",
             documents_requested="purchase records and final OEM cause report"))
    policy_structure = dict(facts=polfacts, sum_insured_rows=[
        dict(description="Building", amount="2,00,00,000", level=1, section="Section I", value_kind="main_si"),
        dict(description="Plant and Machinery including rooftop solar plant", amount="1,50,00,000", level=1, section="Section I", value_kind="main_si"),
        dict(description="Stock", amount="50,00,000", level=1, section="Section I", value_kind="main_si")],
        excess=[dict(claim_type="Fire claims", text="5% of claim amount subject to minimum Rs. 10,000", section="Section I")])
    manifest = []
    def fact(fid, category, filename, quote, homes, tokens, status="confirmed", review=False, final=True, withheld=False):
        assert quote in docs[filename]["text"], (fid, quote)
        manifest.append(dict(id=fid, category=category, source_document=filename, source_page=1, source_text=quote,
            expected_sections=homes, expected_tokens=tokens, status=status, should_appear=final, requires_review=review,
            deliberately_withheld=withheld))
    fact("incident_date", "incident", "01-Intimation.txt", "fire on 20-07-2026", ["circumstances"], ["20-07-2026"])
    for fid, quote, tokens in [("discovery", "2:30 PM the security guard first noticed smoke", ["2:30", "smoke"]),
        ("manager_informed", "plant manager at 2:35 PM", ["2:35"]), ("brigade_call", "at 2:42 PM", ["2:42"]),
        ("brigade_arrival", "at 3:01 PM", ["3:01"]), ("fire_control", "by 3:35 PM", ["3:35"])]:
        fact(fid, "chronology", "01-Intimation.txt", quote, ["circumstances"], tokens, "reported")
    fact("appointment", "appointment", "01-Intimation.txt", "Sent: 21 July 2026", ["preamble"], ["21-07-2026"])
    fact("business", "business", "04-Claim form.txt", "processes and packs grain products", ["about"], ["grain", "processing"])
    for fid, quote,tokens in [("frame", "G+1 RCC framed building", ["G+1", "RCC"]),
        ("roof", "GI sheet roof over the rear shed on steel trusses", ["GI", "steel trusses"]),
        ("temporary", "No kutcha or temporary structures were observed", ["No kutcha", "temporary structures"])]:
        fact(fid, "construction", "05-JIR first.txt", quote, ["construction"], tokens)
    fact("policy_area", "construction", "02-Policy.txt", "Built-up area: 2,400 sq. m", ["construction"], ["2,400"], "disputed", True)
    fact("site_area", "construction", "09-Construction.txt", "Measured built-up area: 2,500 sq. m", ["construction"], ["2,500", "verification"], "disputed", True)
    fact("plot_not_building", "construction", "09-Construction.txt", "plot area is 6,000 sq. m", [], [], "confirmed", False, False, True)
    for name in bodies:
        fact("statement_" + name[:2], "statement", name, bodies[name][1], ["eyewitness"], [bodies[name][1]])
    fact("source_marker", "uncertainty", "08-Eyewitness statement.txt", "[illegible]", ["eyewitness"], ["[illegible]"], "uncertain", True)
    fact("media", "media", "12-Newspaper.txt", "Fictional Veyra Chronicle", ["newspaper_police"], ["Fictional Veyra Chronicle", "22-07-2026", "20-07-2026"], "reported")
    fact("police", "police", "13-Police record.txt", "Complaint/GD No: SYN/GD/TEST/022", ["newspaper_police"], ["SYN/GD/TEST/022", "22-07-2026"], "reported")
    fact("embedded_police", "police", "05-JIR first.txt", "Police complaint reference SYN/GD/TEST/022", ["newspaper_police"],
         ["SYN/GD/TEST/022", "requested"], "reported", True)
    manifest[-1]["stages"] = ["initial"]
    fact("visit_one", "survey", "05-JIR first.txt", "Date of survey: 25-07-2026", ["observations"], ["25-07-2026"])
    fact("visit_two", "survey", "06-JIR second.txt", "Date of survey: 06-08-2026", ["observations"], ["06-08-2026"])
    fact("initial_count", "quantity", "05-JIR first.txt", "Eight (8 Nos)", ["observations"], ["8"], "confirmed")
    fact("reported_count", "quantity", "11-Damage inventory.txt", "10 Nos", ["nature", "observations"], ["10", "reported"], "reported")
    fact("latest_count", "quantity", "06-JIR second.txt", "latest verified total is 12 Nos", ["nature"], ["12", "540 Wp"])
    fact("module_condition", "damage", "06-JIR second.txt", "micro-cracked 540 Wp modules", ["nature"], ["micro-cracks", "EL testing"])
    fact("inverter", "damage", "05-JIR first.txt", "50 kW solar inverter was burnt externally", ["nature"], ["50 kW", "burnt"])
    for fid, quote, tokens in [("igbt", "IGBT power module", ["IGBT power module", "burnt internally"]),
        ("capacitor", "DC capacitor bank", ["DC capacitor bank"]),
        ("restoration", "Installation and commissioning remain pending", ["installation", "commissioning", "pending"]),
        ("salvage", "preserved as salvage", ["salvage"])]:
        fact(fid, "technical", "06-JIR second.txt", quote, ["nature", "observations"], tokens)
    fact("soot", "observation", "05-JIR first.txt", "walls carried soot", ["observations"], ["soot"])
    fact("unaffected", "observation", "14-Technical report.txt", "distribution board and earthing were found intact", ["observations"], ["distribution board", "earthing", "intact"])
    fact("cause_uncertain", "cause", "14-Technical report.txt", "cause cannot be established", ["purview"], ["cause", "not", "established"], "uncertain", True)
    fact("cause_not_confirmed", "cause", "14-Technical report.txt", "A short circuit is not confirmed", [], [], "uncertain", True, False, True)
    fact("claim", "claim_amount", "04-Claim form.txt", "Rs. 16,80,000", [], [], "reported", True, False, True)
    manifest[-1]["withholding_reason"] = "Established template prints the API intimated estimate; formal claim remains internal evidence for assessment."
    fact("quotation", "estimate", "10-Quotation.txt", "Rs. 14,20,000", ["observations"], ["14,20,000", "quotation"], "reported")
    fact("sum_insured", "policy", "02-Policy.txt", "Rs. 4,00,00,000", ["policy_particulars"], ["4,00,00,000"])
    fact("excess", "policy", "02-Policy.txt", "5% of claim amount subject to minimum Rs. 10,000", ["policy_particulars"], ["5%", "10,000"])
    fact("policy_period", "policy", "02-Policy.txt", "01-04-2026 to 31-03-2027", ["purview"], ["01-04-2026", "31-03-2027"])
    fact("policy_location", "policy", "02-Policy.txt", PLACE, ["purview"], ["Plot 17", "Veyra"])
    fact("pending_records", "status", "15-Supplementary correspondence.txt", "Purchase records and the final OEM cause report remain awaited", ["observations", "status"], ["purchase records", "OEM", "awaited"])
    fact("separate_policy", "secondary_policy", "15-Supplementary correspondence.txt", "SYN/GLASS/TEST/0002", [], [], "reported", True, False, True)
    api = dict(ref_no="SYN/FIRE/ACCEPTANCE", insured="M/s. " + INSURED,
        insurer=INSURER + "\n8 Fictional Review Avenue, Veyra Test District 000777",
        insurer_address="8 Fictional Review Avenue, Veyra Test District 000777", policy_no=POLICY,
        insurer_claim_no="SYN/CLAIM/TEST/0041", type_of_policy="Standard Fire and Special Perils Policy",
        policy_period="01-04-2026 to 31-03-2027", date_of_loss="20-07-2026", date_of_intimation="21-07-2026",
        date_of_survey="25-07-2026", cause_of_loss_brief="Fire", location_of_loss=PLACE, md_intimated_loss="18,50,000",
        fire_provision_amount="10,00,000", _api_claim_type="FIRE")
    for fid, field, value, homes in [("intimated_estimate", "md_intimated_loss", "18,50,000", ["claim_details", "insured_claim"]),
                                     ("reserve", "fire_provision_amount", "10,00,000", ["claim_details", "provision"])]:
        manifest.append(dict(id=fid, category="api_authority", source_document="synthetic_case_record.json", source_page=1,
            source_text=field + "=" + value, expected_sections=homes, expected_tokens=[value], status="confirmed",
            should_appear=True, requires_review=False, deliberately_withheld=False))
    return dict(marker=MARK, insured=INSURED, insurer=INSURER, place=PLACE, policy=POLICY, documents=docs,
                policy_structure=policy_structure, api=api, manifest=manifest,
                later_documents=["06-JIR second.txt", "13-Police record.txt", "15-Supplementary correspondence.txt"])


if __name__ == "__main__":
    DEST.mkdir(parents=True, exist_ok=True)
    data = build()
    (DEST / "evidence.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    (DEST / "expected_facts.json").write_text(json.dumps(data["manifest"], ensure_ascii=False, indent=2), encoding="utf-8")
    print(len(data["documents"]), "synthetic documents;", len(data["manifest"]), "independent material facts")
