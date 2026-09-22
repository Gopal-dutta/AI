"""Offline fixtures for the Fire ILA demo and its test suite.

Two cases, both local, both synthetic apart from the Marine payload the task
supplied verbatim:

  MARINE_API_SUMMARY   the website-API record given in the task. It is MARINE
                       data, so it is used ONLY for what an API record can
                       show: field mapping, page layout, interpolation and
                       missing-field behaviour. No Fire evidence is added to it.
  FIRE_API_SUMMARY     an API-shaped record for a synthetic Fire case, plus
  FIRE_DOCUMENTS       the case documents (plain text), and
  FIRE_ANSWERS         the answers a provider would give for them.

FIRE_ANSWERS stands in for the MODEL'S OUTPUT only. Everything that decides
which call is made, what it is sent, how its answer is parsed, merged,
selected, totalled, composed and rendered is the real pipeline. No name,
number or address here belongs to a real insured, insurer or case.
"""
from __future__ import annotations

# ── Case 1: the Marine API record from the task, verbatim ───────────────────
MARINE_API_SUMMARY = {
    "insurerName": "SBI/SBI - Andheri East",
    "issuingOffice": "SBI - Andheri East",
    "allotingOffice": "SBI - Andheri East",
    "handlingOffice": "SBI - Andheri East",
    "insurerEmail": "cybersecpro9@gmail.com",
    "insurerCity": "Mumbai",
    "insurerState": "Maharashtra",
    "insuredName": "M/s. ACC LTD.",
    "jobNo": "AKG/DL/26-27/04094",
    "intimationDate": "21 Sep 2026",
    "policyNo": "44054545",
    "policyType": "Marine Sales Turnover Policy",
    "policyFrom": "01 Dec 2025",
    "policyTo": "30 Nov 2026",
    "ownerName": "Shreyash Pandey/Mob.9506594963",
    "registrationDate": "21 Sep 2026",
    "insuranceClaimNo": "Awaited",
    "claimType": "MARINE",
    "dateLoss": "15 Sep 2026",
    "causeLoss": "WET CONDITION",
    "estimatedLoss": "140000",
    "surveyDate": "",
    "lorDate": "",
    "intemateContactNo": "9998070642",
    "intemateEmail": "marineclaims@arron.in",
    "intematePerson": "Kalp Modi",
}

# ── Case 2: a synthetic Fire case ────────────────────────────────────────────
FIRE_CASE = "AKG_DL_26-27_09901"

FIRE_API_SUMMARY = {
    "insurerName": "Demo General Insurance Company Limited",
    "insAdd": "4th Floor, Demo Towers, Demo Road, Demo City - 110001",
    "insuredName": "M/s Demo Garments Showroom",
    "insuredAddress": ("Shop No. 4, Demo Market, Station Road, Demonagar, "
                       "Demo District, Uttar Pradesh - 201000"),
    "lossAddress": ("Shop No. 4, Demo Market, Station Road, Demonagar, "
                    "Uttar Pradesh"),
    "jobNo": "AKG/DL/26-27/09901",
    "intimationDate": "10 Sep 2026",
    "policyNo": "DEMO/BSUS/2026/000123",
    "policyType": "Bharat Sookshma Udyam Suraksha Policy",
    "policyFrom": "01 Apr 2026",
    "policyTo": "31 Mar 2027",
    "insuranceClaimNo": "DEMO-CLM-2026-000456",
    "claimType": "FIRE",
    "dateLoss": "08 Sep 2026",
    "causeLoss": "FIRE",
    "estimatedLoss": "1450000",
    "surveyDate": "10 Sep 2026",
    "lorDate": "12 Sep 2026",
    "intematePerson": "Demo Kumar",
    "intemateContactNo": "9000000000",
    "intemateEmail": "demo.claims@example.com",
}

# A phrase that exists ONLY deep inside the raw policy text and that no
# extraction answer ever returns. If it shows up in any provider request other
# than the one policy extraction call, the raw policy was sent again.
POLICY_RAW_MARKER = "DEMO-OMBUDSMAN-CLAUSE-7731"

POLICY_FILE = "Policy Schedule.txt"

_POLICY_BOILERPLATE = (
    "GENERAL CONDITIONS\n"
    "1. The insured shall take all reasonable precautions for the safety of "
    "the insured property. 2. Every notice and communication to be given to "
    "the Company shall be in writing. 3. On the happening of any loss the "
    "insured shall forthwith give notice to the Company and within 15 days "
    "deliver a claim in writing. 4. The Company may at its option reinstate "
    "or replace the property damaged. 5. If at the time of any loss there be "
    "any other insurance covering the same property the Company shall not be "
    "liable to pay more than its rateable proportion. 6. The policy may be "
    "cancelled at any time at the request of the insured.\n"
) * 4

FIRE_DOCUMENTS = {
    POLICY_FILE: (
        "DEMO GENERAL INSURANCE COMPANY LIMITED\n"
        "Policy Issuing Office: 4th Floor, Demo Towers, Demo Road, Demo City - 110001\n"
        "BHARAT SOOKSHMA UDYAM SURAKSHA POLICY - POLICY SCHEDULE\n"
        "Policy No.: DEMO/BSUS/2026/000123\n"
        "Name of the Insured: M/s Demo Garments Showroom\n"
        "Address of the Insured: Shop No. 4, Demo Market, Station Road, "
        "Demonagar, Demo District, Uttar Pradesh - 201000\n"
        "Period of Insurance: From 00:00 hrs of 01/04/2026 To Midnight of 31/03/2027\n"
        "Risk Location: Shop No. 4, Demo Market, Station Road, Demonagar, "
        "Demo District, Uttar Pradesh - 201000\n"
        "Occupancy: Shops dealing in readymade garments (Retail)\n\n"
        "SCHEDULE OF SUM INSURED\n"
        "Section I - Bharat Sookshma Udyam Suraksha (Fire and Allied Perils)\n"
        "  1. Building (Superstructure): Not Covered\n"
        "  2. Contents (Stock, furniture, fixtures and fittings): Rs. 7,00,000.00\n"
        "Section II - Burglary and Housebreaking\n"
        "  3. Contents (Burglary): Rs. 70,000.00\n"
        "Section III - Money Insurance\n"
        "  4. Money in Safe: Rs. 25,000.00\n"
        "Section IV - Electronic Equipment\n"
        "  5. Electronic Equipment (CCTV, billing machine): Rs. 50,000.00\n\n"
        "EXCESS / DEDUCTIBLE\n"
        "  Section I: Rs. 5,000 for each and every claim\n"
        "  Section II: Rs. 2,500 for each and every claim\n"
        "  Section IV: 5% of claim amount subject to a minimum of Rs. 2,500\n\n"
        "PREMIUM: Net Rs. 3,850.00, GST Rs. 693.00, Total Rs. 4,543.00\n\n"
        + _POLICY_BOILERPLATE +
        "\nDEFINITIONS\n"
        "Contents: Goods such as furniture, stock, machinery, equipment, "
        "fixtures, fittings and interior decorations but excluding money, "
        "jewellery and valuables.\n"
        "Stock: Goods held for sale in the normal course of the insured's "
        "business.\n\n"
        "GRIEVANCE REDRESSAL: complaints may be referred to the Insurance "
        f"Ombudsman ({POLICY_RAW_MARKER}).\n"
    ),
    "Claim Intimation Email.txt": (
        "From: demo.claims@example.com\nTo: Fire Claims, Demo General Insurance\n"
        "Sent: 10 September 2026\n"
        "Subject: Claim intimation - fire at M/s Demo Garments Showroom - "
        "Policy No. DEMO/BSUS/2026/000123\n\n"
        "We wish to intimate that a fire broke out at our shop at Shop No. 4, "
        "Demo Market, Station Road, Demonagar in the early morning of "
        "08/09/2026. Stock of readymade garments, furniture and electrical "
        "items were burnt. The estimated loss is Rs. 14,50,000. Kindly appoint "
        "a surveyor.\n"
    ),
    "Statement of Insured.txt": (
        "STATEMENT OF EYEWITNESS / INSURED\n"
        "Date of statement: 10/09/2026\n"
        "I am the proprietor of M/s Demo Garments Showroom, a readymade garment "
        "showroom at Demo Market, Station Road, Demonagar. On 08/09/2026 at "
        "about 5:00 AM my neighbour telephoned me and told me that smoke and "
        "flames were coming out of my shop. When I reached the shop the fire "
        "brigade had already arrived and was extinguishing the fire. The fire "
        "appears to have started from the main electrical switch board inside "
        "the shop due to a short circuit. The stock of readymade garments kept "
        "on the racks, the furniture, the lights, the AC and the CCTV camera "
        "were burnt. Nobody was inside the shop at the time. The shop was "
        "locked the previous night at about 9:30 PM.\n"
    ),
    "Fire Brigade Report.txt": (
        "FIRE SERVICE STATION DEMONAGAR\nFire Report No. FS/DEMO/112/2026\n"
        "Call received: 05:10 hrs on 08/09/2026\n"
        "Reached site: 05:24 hrs\nFire extinguished: 06:35 hrs (2 tenders)\n"
        "Place: Shop No. 4, Demo Market, Station Road, Demonagar\n"
        "Probable cause: electrical short circuit at the main switch board\n"
        "Casualty: nil\n"
    ),
    "Stock Statement.txt": (
        "STOCK STATEMENT - M/s Demo Garments Showroom\n"
        "Stock position as on 07/09/2026 (prior to the fire)\n"
        "Items: shirts, t-shirts, jeans, kurtis, ladies suits, lowers\n"
        "Total value of stock before the fire: Rs. 16,40,000\n"
        "Value of stock damaged / burnt: Rs. 12,85,500\n"
        "Value of safe / sound stock: Rs. 3,54,500\n"
    ),
    "Claim Letter.txt": (
        "To, The Surveyor\nSub: Claim for loss by fire on 08/09/2026\n"
        "We submit our provisional claim as under:\n"
        "1. Stock of readymade garments - Rs. 12,85,500\n"
        "2. Furniture, fixtures, lights, AC, CCTV and other contents - Rs. 1,64,500\n"
        "Total claimed: Rs. 14,50,000\n"
    ),
    "Survey Notes JIR.txt": (
        "JOINT INSPECTION REPORT / SURVEY NOTES\n"
        "Date of survey: 10/09/2026\nHeld in presence of: proprietor of the insured firm\n"
        "Place held at: insured's shop, Demo Market, Station Road, Demonagar\n"
        "Occurrence of loss: fire in the shop on 08/09/2026\n"
        "Observations & findings: floor covered with black soot; false ceiling "
        "panels collapsed; main switch board and wiring charred; garments on "
        "racks burnt and wet from fire-fighting water; 6 mannequins burnt; "
        "glass display counter cracked; CCTV DVR burnt. A list of sound and "
        "damaged stock was prepared in the presence of the insured.\n"
        "Affected items: stock of readymade garments; furniture and fixtures; "
        "electrical items (lights, 1 split AC, CCTV DVR and cameras); "
        "mannequins - 6 Nos.\n"
        "Documents collected: stock statement, fire brigade report, claim letter\n"
    ),
}

# ── What a provider would answer ─────────────────────────────────────────────
# Per-document flat extraction answers (keys from the doc_repo field menu).
FIRE_FLAT_ANSWERS = {
    "Claim Intimation Email.txt": {
        "intimation_date": "10 September 2026",
        "loss_site": "Shop No. 4, Demo Market, Station Road, Demonagar",
        "reported_loss_amount": "14,50,000",
        "time_of_loss": "early morning",
    },
    "Statement of Insured.txt": {
        "statement_by": "Proprietor of the insured firm",
        "statement_date": "10/09/2026",
        "statement_summary": [
            "Neighbour telephoned the proprietor at about 5:00 AM on 08/09/2026",
            "Fire brigade was extinguishing the fire on arrival",
            "Fire appears to have started from the main electrical switch board due to a short circuit",
            "Stock of readymade garments, furniture, lights, AC and CCTV camera burnt",
        ],
        "time_of_loss": "about 5:00 AM",
        "date_of_loss": "08/09/2026",
    },
    "Fire Brigade Report.txt": {
        "key_values": {"Fire Report No.": "FS/DEMO/112/2026",
                       "Call received": "05:10 hrs on 08/09/2026",
                       "Probable cause": "electrical short circuit at the main switch board"},
        "time_of_loss": "05:10 hrs",
    },
    "Stock Statement.txt": {
        "stock_total_value": "16,40,000",
        "stock_damaged_value": "12,85,500",
        "stock_safe_value": "3,54,500",
    },
    "Claim Letter.txt": {
        "claimed_contents": [
            {"description": "Stock of readymade garments", "amount": "12,85,500"},
            {"description": "Furniture, fixtures, lights, AC, CCTV and other contents",
             "amount": "1,64,500"},
        ],
        "claim_bill_amount": "14,50,000",
    },
    "Survey Notes JIR.txt": {
        "date_of_survey": "10/09/2026",
        "held_in_presence_of": "Proprietor of the insured firm",
        "place_held_at": "Insured's shop, Demo Market, Station Road, Demonagar",
        "location_of_loss": "Shop No. 4, Demo Market, Station Road, Demonagar",
        "affected_item_name": "Stock of readymade garments, furniture and fixtures, electrical items",
        "item_quantities": [
            {"item": "Stock of readymade garments",
             "specification": "shirts, t-shirts, jeans, kurtis, ladies suits, lowers",
             "quantity": None, "unit": None, "category": "Damaged property"},
            {"item": "Furniture and fixtures",
             "specification": "wooden racks, glass display counter, false ceiling panels",
             "quantity": None, "unit": None, "category": "Damaged property"},
            {"item": "Electrical items",
             "specification": "lights, 1 split AC, CCTV DVR and cameras",
             "quantity": None, "unit": None, "category": "Damaged property"},
            {"item": "Mannequins", "specification": None, "quantity": "6",
             "unit": "Nos", "category": "Damaged property"},
        ],
        "cause_of_loss_short": "Fire due to electrical short circuit",
        "documents_collected": ["Stock statement", "Fire brigade report",
                                "Claim letter"],
    },
}

# The ONE Fire policy extraction answer (doc_repo._FIRE_POLICY_QUESTION shape).
FIRE_POLICY_ANSWER = {
    "facts": {
        "insured": ("M/s Demo Garments Showroom\nShop No. 4, Demo Market, Station "
                    "Road, Demonagar, Demo District, Uttar Pradesh - 201000"),
        "insurer": ("Demo General Insurance Company Limited\n4th Floor, Demo "
                    "Towers, Demo Road, Demo City - 110001"),
        "policy_no": "DEMO/BSUS/2026/000123",
        "type_of_policy": "Bharat Sookshma Udyam Suraksha Policy",
        "policy_period": "From 01/04/2026 To 31/03/2027",
        "risk_location": ("Shop No. 4, Demo Market, Station Road, Demonagar, "
                          "Demo District, Uttar Pradesh - 201000"),
        "occupancy": "Shops dealing in readymade garments (Retail)",
    },
    "sum_insured_rows": [
        {"sl_no": "", "description": "Section I - Bharat Sookshma Udyam Suraksha (Fire and Allied Perils)",
         "amount": "", "level": 0, "section": "Section I - Fire", "value_kind": "section"},
        {"sl_no": "1", "description": "Building (Superstructure)", "amount": "Not Covered",
         "level": 1, "section": "Section I - Fire", "value_kind": "main_si"},
        {"sl_no": "2", "description": "Contents (Stock, furniture, fixtures and fittings)",
         "amount": "7,00,000.00", "level": 1, "section": "Section I - Fire",
         "value_kind": "main_si"},
        {"sl_no": "3", "description": "Contents (Burglary and Housebreaking)",
         "amount": "70,000.00", "level": 1, "section": "Section II - Burglary",
         "value_kind": "main_si"},
        {"sl_no": "4", "description": "Money in Safe", "amount": "25,000.00",
         "level": 1, "section": "Section III - Money", "value_kind": "main_si"},
        {"sl_no": "5", "description": "Electronic Equipment (CCTV, billing machine)",
         "amount": "50,000.00", "level": 1, "section": "Section IV - Electronic Equipment",
         "value_kind": "main_si"},
    ],
    "excess": [
        {"claim_type": "Section I - Fire", "text": "Rs. 5,000 for each and every claim",
         "section": "Section I - Fire"},
        {"claim_type": "Section II - Burglary", "text": "Rs. 2,500 for each and every claim",
         "section": "Section II - Burglary"},
        {"claim_type": "Section IV - Electronic Equipment",
         "text": "5% of claim amount subject to a minimum of Rs. 2,500",
         "section": "Section IV - Electronic Equipment"},
    ],
    "property_definitions": [
        {"name": "Contents",
         "definition": ("Goods such as furniture, stock, machinery, equipment, "
                        "fixtures, fittings and interior decorations but "
                        "excluding money, jewellery and valuables.")},
        {"name": "Stock",
         "definition": "Goods held for sale in the normal course of the insured's business."},
    ],
}

# Relevance verdicts, keyed by a word in the row label the stage sends.
FIRE_RELEVANCE = [
    # (substring of the row label, verdict, reason)
    ("Section I - Bharat", True, "fire section responds to this loss"),
    ("Building", False, "building not covered and not claimed"),
    ("Contents (Stock", True, "stock and furniture burnt in the fire"),
    ("Burglary", False, "no burglary - the loss is by fire"),
    ("Money", False, "no money claimed"),
    ("Electronic Equipment", True, "CCTV DVR and cameras burnt"),
    ("Section I - Fire", True, "fire excess applies"),
    ("Section IV", True, "electronic equipment damaged"),
]

# Narrative answers, keyed by the marker each Fire prompt carries.
FIRE_NARRATIVE_ANSWERS = {
    "about_the_insured": (
        "M/s Demo Garments Showroom is a proprietorship firm engaged in the "
        "retail trade of readymade garments from its shop at Demo Market, "
        "Station Road, Demonagar."),
    "fire_circumstances": (
        "In the early hours of 08-09-2026, at about 5:00 AM, a neighbour noticed "
        "smoke and flames coming out of the insured's locked shop and informed "
        "the proprietor by telephone. The fire service received the call at "
        "05:10 hrs, reached the site at 05:24 hrs and brought the fire under "
        "control by 06:35 hrs with two tenders.\n\n"
        "The fire originated at the main electrical switch board inside the "
        "shop, where the switch board and the connected wiring were found "
        "charred; the fire service recorded an electrical short circuit as the "
        "probable cause. The fire and the water used to fight it affected the "
        "stock of readymade garments, the furniture and the electrical items."),
    "fire_eyewitness": (
        "On 08-09-2026 at about 5:00 AM my neighbour telephoned me and told me "
        "that smoke and flames were coming out of my shop. When I reached, the "
        "fire brigade had already arrived and was extinguishing the fire. The "
        "fire appears to have started from the main electrical switch board "
        "due to a short circuit. The stock of readymade garments on the racks, "
        "the furniture, the lights, the AC and the CCTV camera were burnt. "
        "Nobody was inside the shop at the time."),
    "fire_nature_extent": (
        "The stock of readymade garments was burnt, charred and soaked by "
        "fire-fighting water, while the furniture, false ceiling and electrical "
        "items suffered heat and smoke damage; the damage to the stock on the "
        "racks is extensive, with the balance stock found sound."),
    "fire_observations": (
        "- We noted that the showroom floor was covered with black soot deposited by the smoke.\n"
        "- The main electrical switch board and the wiring connected to it were found charred.\n"
        "- The false ceiling panels had collapsed and the glass display counter was cracked by the heat.\n"
        "- Readymade garments kept on the racks were found burnt and wet from the water used to fight the fire.\n"
        "- Six mannequins, the lights, one split AC and the CCTV DVR with its cameras were found burnt.\n"
        "- We prepared a list of sound and damaged stock in the presence of the insured.\n"
        "- We collected the stock statement, the fire brigade report and the claim letter during the survey."),
    "fire_pp_cause": (
        "Based on our physical inspection of the loss site, the statement of "
        "the insured and the fire service report, the cause of loss is observed "
        "to be fire resulting from an electrical short circuit at the main "
        "switch board. The switch board and the connected wiring were found in "
        "a charred condition, which corroborates the probable cause recorded by "
        "the fire service. The shop was locked and unoccupied at the time, and "
        "no sign of forced entry or third-party involvement was observed. The "
        "loss accordingly appears to be accidental in nature."),
    "fire_semantic": {
        "affected_premises": "affected shop premises",
        "actual_premises_use": "being used for the retail sale of readymade garments",
        "insured_business_short": "readymade garments shop",
        "loss_nature": "fire damage",
        "occupancy_conforms": "yes",
        "property_match": {
            "insured_category": "Contents",
            "damaged_items": "stock of readymade garments, furniture and fixtures, lights, AC, CCTV and mannequins",
            "comes_under_definition": "yes",
            "excluded_items": "",
        },
    },
}
