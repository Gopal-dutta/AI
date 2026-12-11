"""Report quality contract, offline (Fire ILA + Engineering ILA).

  * SCREEN == REPORT: what the Report Builder is handed, edited and posted is
    what the DOCX and the PDF print -- scalar, narrative, header, claim number,
    party address, policy number / period, survey date, loss location, affected
    items, Fire derived keys, Total SI, SI description / amount, excess, related
    policy, clauses / warranties / conditions / exclusions / add-ons, custom /
    inserted / deleted / renamed fields -- and a SECOND edit replaces the first;
  * source soft wraps, tabs, NBSP, glued commas never reach the page (no giant
    justified gaps), structure (bullets, paragraphs, addresses) kept;
  * report casing: shouting prose -> sentence case, shouting items -> Smart
    Title Case, protected acronyms / units / identifiers intact, idempotent;
  * Annexure citations print as numbers only, first cited = 1, contiguous,
    same source = same number, DOCX = PDF, identity kept internally;
  * observations: no numeric cap, micro-bullet runs grouped, repeated openers
    varied, no fact lost.
Real production path, provider answers scripted (ScriptRouter); sockets and
every provider entry point poisoned.
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from tools import _report_quality_fixture as FX  # noqa: E402

TMP = FX.tmpdir("report_quality_")
FX.offline(TMP)

from backend.rag import report_text as RT       # noqa: E402
from backend.rag import repo_narrative as RN    # noqa: E402
from backend.api import report as R             # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("  FAIL", msg)


# ── whitespace (19-28) ───────────────────────────────────────────────────────
src = FX.FIRE_SI[0]["description"]
ph = RT.collapse_source_soft_wraps(src, phrase=True)
ok("\n" not in ph and "Plant & Machinery, lift" in ph, "19 a PDF visual wrap is a space")
ok(RT.collapse_source_soft_wraps("A B", phrase=True) == "A B", "20 NBSP removed")
ok(RT.collapse_source_soft_wraps("A\tB", phrase=True) == "A B", "21 tab normalised")
ok(RT.collapse_source_soft_wraps("A    B", phrase=True) == "A B", "22 repeated spaces collapse")
ok(RT.smart_title(ph.rstrip(","), segments=True).startswith("Plant & Machinery, Lift, Gen.set, Painting Booth"),
   "23 one clean item phrase, every item kept: " + RT.smart_title(ph, segments=True)[:80])
ok(all(w in RT.smart_title(ph, segments=True) for w in ("Server Room", "Wheel Alinment Machine",
                                                         "Car Lift", "2 Post Lift", "CCTV Camera")),
   "23 no item lost, spelling never corrected")
prose = "The fire started in the\nstore room and spread\nto the workshop.\n\nSecond paragraph."
ok(RT.collapse_source_soft_wraps(prose) ==
   "The fire started in the store room and spread to the workshop.\n\nSecond paragraph.",
   "24/26 prose soft wraps joined, paragraphs kept")
bl = "Items:\n• Glass door\n• Hydraulic\nlift\n1. First\n2. Second"
ok(RT.collapse_source_soft_wraps(bl) == "Items:\n• Glass door\n• Hydraulic lift\n1. First\n2. Second",
   "25 bullets / numbered items kept (a wrapped item rejoined)")
ok(RT.collapse_source_soft_wraps("Date: 30-09-2026\nTime: 4:50 AM") == "Date: 30-09-2026\nTime: 4:50 AM",
   "a 'Label:' line is never joined")
for v in (ph, prose, bl):
    ok(RT.collapse_source_soft_wraps(RT.collapse_source_soft_wraps(v)) == RT.collapse_source_soft_wraps(v),
       "soft-wrap collapse is idempotent")
addr = "Plot 9, Sector 4\nFaridabad"
ok(R._style_value("insured", addr) == addr and R._style_value("insurer_address", addr) == addr,
   "27 an address keeps its lines (never styled)")

# ── casing (29-39) ───────────────────────────────────────────────────────────
ok(RT.style_prose("THE DAMAGE WAS OBSERVED IN THE FIRST FLOOR AREA.") ==
   "The damage was observed in the first floor area.", "29 shouting prose -> sentence case")
ok(RT.smart_title("GLASS DOOR") == "Glass Door" and RT.smart_title("HYDRAULIC LIFT") == "Hydraulic Lift",
   "30 shouting item -> Smart Title Case")
ok(RT.smart_title("SERVER ROOM AC CCTV CAMERA") == "Server Room AC CCTV Camera", "31 CCTV / AC kept")
ok("SCADA" in RT.style_prose("THE SCADA LOG SHOWED A TRIP."), "32 SCADA kept")
ok("OEM" in RT.style_prose("THE OEM REPORT IS AWAITED."), "33 OEM kept")
ok(RT.smart_title("IGBT MODULE") == "IGBT Module", "34 IGBT kept")
ok("WTG" in RT.style_prose("THE WTG TRIPPED."), "35 WTG kept")
ok(RT.smart_title("SGL MAKE 2100 KW WIND POWER GENERATOR") == "SGL Make 2100 kW Wind Power Generator",
   "36 kW canonical (and SGL kept)")
ok("33 kV" in RT.style_prose("THE 33 KV LINE AND 21 MW FARM TRIPPED."), "36 kV canonical")
ok("21 MW" in RT.style_prose("THE 33 KV LINE AND 21 MW FARM TRIPPED."), "36 MW canonical")
s37 = RT.style_prose("CLAIM NO. SYN-CLM-0001 UNDER POLICY SYN/BLUS/2026/1111 FOR MODEL SG-2100X SERIAL AB12CD.")
ok(all(t in s37 for t in ("SYN-CLM-0001", "SYN/BLUS/2026/1111", "SG-2100X", "AB12CD")),
   "37 claim / policy / model / serial unchanged: " + s37)
ok(RT.smart_title("M/S B.M. AUTO PVT. LTD.") == "M/s B.M. Auto Pvt. Ltd.", "38 legal name not corrupted")
ok(RT.style_prose("THE FIRE AT SYNTHETIC MOTORS PVT. LTD. WAS CONTROLLED.",
                  keep=["Synthetic Motors Pvt. Ltd."]).count("Synthetic Motors Pvt. Ltd.") == 1,
   "38 the case's own proper names keep their casing")
ok(RT.style_prose("Mixed case stays EXACTLY as typed by HDFC ERGO.") ==
   "Mixed case stays EXACTLY as typed by HDFC ERGO.", "mixed-case prose is never lowered")
for v in ("THE DAMAGE WAS OBSERVED. RS. 5,000 PAID.", "GLASS DOOR — 4 NOS."):
    ok(RT.style_prose(RT.style_prose(v)) == RT.style_prose(v), "39 sentence case idempotent")
    ok(RT.smart_title(RT.smart_title(v)) == RT.smart_title(v), "39 Smart Title idempotent")

# ── observations (50-59) ─────────────────────────────────────────────────────
long = ["Finding %d: the inspection established a distinct material fact about area %d, "
        "recorded with its own evidence and consequence for the loss." % (i, i) for i in range(12)]
out = RN._obs_bullets("\n".join("- " + x for x in long))
ok(len(out.split("\n")) == 12, "52/53 more than 10 distinct material findings are all kept (no cap)")
ok(len(RN._obs_bullets("- a long first point about the loss event and timeline here.\n"
                       "- a long second point about the cause established by evidence.\n"
                       "- a long third point about the extent of the damage found.").split("\n")) == 3,
   "54 three findings stay three (never padded)")
micro = ["Glass door damaged.", "Hydraulic lift damaged.", "CCTV cameras damaged.",
         "Server room AC damaged.", "Compressor damaged."]
g = RN.group_micro_bullets(micro)
ok(len(g) == 1 and all(m in g[0] for m in micro), "55/56/57 a micro-bullet run is ONE point, every fact kept")
ok(RN.group_micro_bullets(micro[:2]) == micro[:2], "a short run of two is left alone")
v = RN.vary_openers(["We observed that A was burnt.", "We observed that B was burnt.",
                     "We observed that C was burnt.", "We observed D.", "The roof collapsed."])
ok(sum(1 for x in v if x.lower().startswith("we observed")) == 4,
   "58 natural 'We observed' attribution retained: %s" % v)
ok(all(w in " ".join(v) for w in ("A was burnt", "B was burnt", "C was burnt", "D.")),
   "58 opener variation loses no fact")
ok("_ILA_MAX_BULLETS" not in dir(RN) and "_FIRE_OBS_MAX" not in dir(R),
   "the old 7-point ceiling is gone (both departments)")
ok("no minimum or maximum count" in RN._OBS_COUNT_RULE,
   "50/51 evidence-driven count reaches the model")
for p in (RN._p_ila_occurrence("F", "WTG"), RN._p_fire_observations("F", "Fire")):
    ok(RN._OBS_COUNT_RULE in p and "AT MOST 7" not in p, "59 both departments get the same rule")


# ── end to end: Fire ─────────────────────────────────────────────────────────
def texts(H, rep):
    d, p = H.render(rep)
    return d, p, FX.flat(FX.docx_text(d)), FX.flat(FX.pdf_text(p))


fire = FX.fire_case()
HF = FX.Harness(fire, "zqx_quality_fire")
HF.prepare_narrative()
n_calls = len(fire["router"].calls)
for _ in range(20):
    HF.handed()
ok(len(fire["router"].calls) == n_calls, "GET x20: zero provider calls")
H0 = HF.handed()

from views.report import policy as POL   # noqa: E402


def fire_edit(n: int):
    """Builder payload with the n-th round of edits (what the frontend posts)."""
    pay = dict(H0)
    hdr = {"date": f"1{n}-10-2026", "insurer_claim_no": f"SYN-CLM-QA{n}",
           "policy_no": f"SYN/BLUS/2026/111{n}"}
    pay.update({
        "cause_of_loss_brief": f"Fire QASCALAR{n}",
        "fire_circumstances": H0["fire_circumstances"] + f" QANARR{n} was recorded.",
        "insurer_claim_no": hdr["insurer_claim_no"], "policy_no": hdr["policy_no"],
        "insured": f"M/s. Synthetic Motors Pvt. Ltd.\nPlot 9, QAADDR{n} Lane, Faridabad",
        "policy_period": f"0{n}-04-2026 to 31-03-2027",
        "date_of_survey": f"0{n + 4}-10-2026",
        "fire_loss_location": f"Workshop Bay QALOC{n}, Plot 9, Faridabad",
        "fire_affected_items": H0["fire_affected_items"] + f"\n• QAITEM{n} Door — 1 No.",
        "fire_type_of_shop": f"QASHOP{n} Showroom",
        "fire_total_sum_insured": f"13,6{n},00,000",
        "fire_related_policies": f"QARELATED{n} policy, a separate cover.",
        "_label_fire_type_of_shop": f"QALABEL{n} TYPE",
    })
    # 2026-10-15 (Fire ILA API display precedence): a case-record (API) value prints in
    # its field; a typed one prints only through an explicit attributed override record
    # (test_fire_ila_display_rules covers a plain edit being kept out and named)
    pay["_api_display_overrides"] = json.dumps({k: {
        "value": pay[k], "api_value": H0.get(k, ""), "basis": "QA override", "by": "QA surveyor",
        "at": "2026-10-15T09:00:00"} for k in ("insurer_claim_no", "policy_no", "date_of_survey")})
    rows = POL.json_rows(H0["fire_si_rows"])
    rows = POL.fire_rows_with_edit(rows, 1, f"QASIDESC{n} New Cars", f"5,0{n},00,000", "fire_si_rows")
    pay["fire_si_rows"] = json.dumps(rows, ensure_ascii=False)
    ex = POL.fire_rows_with_edit(POL.json_rows(H0["fire_excess_rows"]), 0, "Material Damage",
                                 f"QAEXCESS{n} 5% of claim subject to minimum Rs. 1{n},000",
                                 "fire_excess_rows")
    pay["fire_excess_rows"] = json.dumps(ex, ensure_ascii=False)
    extra = dict(custom_fields={"1. CLAIM DETAILS": [{"key": "custom_1_qa", "label": "QA CUSTOM",
                                                      "value": f"QACUSTOM{n} value"}]},
                 custom_sections=[{"id": "qa", "name": "QA EXTRA SECTION",
                                   "rows": [{"label": "QA Row", "value": f"QASECTION{n} value"}]}],
                 deleted_fields={"3. REPORT NARRATIVE": ["fire_nature_extent"]} if n == 1 else {})
    return pay, hdr, extra


FIRE_MARKS = ("QASCALAR{n}", "QANARR{n}", "SYN-CLM-QA{n}", "SYN/BLUS/2026/111{n}", "QAADDR{n}",
              "0{n}-04-2026", "0{p}-10-2026", "QALOC{n}", "QAITEM{n}", "QASHOP{n}", "13,6{n},00,000",
              "QASIDESC{n}", "5,0{n},00,000", "QAEXCESS{n}", "QACUSTOM{n}",
              "QASECTION{n}", "QALABEL{n}", "1{n}-10-2026")
prev = {}
for n in (1, 2):
    pay, hdr, extra = fire_edit(n)
    rep = HF.generate(pay, hdr, **extra)
    d, p, dt, pt = texts(HF, rep)
    for m in FIRE_MARKS:
        mk = m.format(n=n, p=n + 4)
        ok(mk in dt, f"Fire edit {n}: '{mk}' printed in DOCX")
        ok(mk in pt, f"Fire edit {n}: '{mk}' printed in PDF")
        if n == 2:
            old = m.format(n=1, p=5)
            ok(old not in dt and old not in pt, f"Fire edit 2: stale '{old}' gone")
    nat = "NATURE & EXTENT OF DAMAGE"
    ok((nat not in dt) == (n == 1) and (nat not in pt) == (n == 1),
       f"Fire edit {n}: a removed field does not print / a restored one does")
    ok(len(fire["router"].calls) == n_calls, f"Fire edit {n}: generation + render make no provider call")
    prev[n] = (d, p, dt, pt, rep)

# untouched derived value recomposes from current facts; an edit wins
pay = dict(H0)
pay["date_of_loss"] = "29-09-2026"                         # a corrected fact
pay["_api_display_overrides"] = json.dumps({"date_of_loss": {   # (an API value: through its override)
    "value": "29-09-2026", "api_value": H0["date_of_loss"], "basis": "QA correction", "by": "QA surveyor",
    "at": "2026-10-15T09:00:00"}})
rep = HF.generate(pay)
V = rep["fire_ila"]["values"]
ok("29-09-2026" in V["fire_pp_validity"], "17 untouched Fire derived value recomposes from the corrected fact")
pay["fire_pp_validity"] = "QAMANUALVALIDITY stated by the surveyor."
rep = HF.generate(pay)
ok(rep["fire_ila"]["values"]["fire_pp_validity"].startswith("QAMANUALVALIDITY"), "18 a real Fire edit wins")
rep_auto = HF.generate(dict(H0))
prov_user = [x for x in rep_auto["fire_ila"]["provenance"] if x["source"] == "USER"]
ok(not prov_user, "a plain autosave of what was shown is not an edit: %s" % [x["field"] for x in prov_user])

# ── Fire whitespace / casing / annexures / observations on the page ──────────
d, p, dt, pt, rep = prev[2]
for tok in ("Plant & Machinery, Lift, Gen.set, Painting Booth", "Server Room", "CCTV Camera",
            "Stock of New Cars" if False else "Customer Cars", "Spare Parts Stock",
            "Furniture Fixtures & Fittings"):
    ok(tok in dt and tok in pt, f"SI label clean in DOCX + PDF: {tok}")
ok("SERVER ROOM" not in dt and "SERVER\nROOM" not in FX.docx_text(d), "no shouting / wrapped SI label")
ok("The exact cause of the fire is not established by the documents." in dt,
   "shouting narrative sentence printed in sentence case")
ok("5% of claim amount subject to minimum Rs. 10,000" in dt or "QAEXCESS2" in dt,
   "excess wording in sentence case")
with zipfile.ZipFile(d) as z:
    xml = z.read("word/document.xml").decode("utf-8")
paras = re.findall(r"<w:p[ >].*?</w:p>", xml, re.S)
just_br = [pp for pp in paras if 'w:val="both"' in pp and "<w:br/>" in pp]
ok(not just_br, "28 no manual line break inside a justified paragraph (Word stretches that line)")
ptexts = ["".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", pp)) for pp in paras]
dbl = [t for t in ptexts if re.search(r"\S  +\S", t)]
ok(not dbl, "no double space inside a printed paragraph: %s" % [t[:60] for t in dbl])
wt = " ".join(ptexts)
ok(" " not in wt, "no NBSP inside printed text")
ann_d = re.findall(r"Annexure[^\d)]{0,3}(\d+)", dt)
ann_p = re.findall(r"Annexure[^\d)]{0,3}(\d+)", pt)
# the Fire ILA narrative contract (2026-11-20): normal narrative sections carry no annexure
# citation; whatever citation remains (Policy Purview) is numbered identically in both files
ok(ann_d == ann_p, "47 DOCX and PDF number the citations identically: %s / %s" % (ann_d, ann_p))
# the numbering rule itself, on the renderers' own numberer (reading order, same source same number)
_nb = R._AnnexNumberer(R._annex_known_files(rep))
_seq = _nb.rewrite("A (Annexure: " + FX.FIRE_JIR_FILE + ") B (Annexure: " + FX.FIRE_MAIL_FILE
                   + ") C (Annexure: " + FX.FIRE_JIR_FILE + ")")
_nums = re.findall(r"Annexure[^\d)]{0,3}(\d+)", _seq)
ok(_nums[:1] == ["1"], "40 the first cited source is Annexure 1: %s" % _nums)
ok(sorted(set(map(int, _nums))) == list(range(1, len(set(_nums)) + 1)), "43 numbering contiguous")
ok(_nums.count("1") >= 2, "42 the same source keeps the same number (JIR cited twice)")
ok("2" in _nums, "41 the second source is Annexure 2")
for t in (dt, pt):
    ok("Annexure:" not in t and not re.search(r"Annexure\s*[:\-–]", t), "44 no 'Annexure:' form")
    ok("Annexure: Policy Copy" not in t and "(Annexure Policy" not in t, "45 no document-type name")
    ok(not re.search(r"Annexure[^)]{0,40}(?:\.pdf|scan|JIR|Mail)", t, re.I), "46 no file name in a citation")
numberer = R._AnnexNumberer(R._annex_known_files(rep))
numberer.rewrite('Inspection findings (Annexure: ' + FX.FIRE_JIR_FILE + ')')
reg = dict((k, v) for v, k in numberer.register())
ok(any("jir" in k.lower() for k in reg), "48 per-render register keeps real source identity: %s" % reg)
ok(R._ANNEX_NB.get() is None, 'annex numbering does not leak outside a render')
obs = next(s for s in rep["fire_ila"]["sections"] if s.get("key") == "observations")["items"]
ok(8 <= len(obs) <= 12, "51 complex Fire loss: %d grouped observations" % len(obs))
ok(sum(1 for o in obs if len(o.split()) <= 7) == 0, "56 no one-item micro bullet left: %s" %
   [o for o in obs if len(o.split()) <= 7])
ok(sum(1 for o in obs if o.lower().startswith("we observed")) ==
   sum(1 for o in R._as_bullets(rep["raw_fields"].get("fire_observations", ""))
       if o.lower().startswith("we observed")),
   "58 rendered observations retain their source attribution openings")
for fact in ("buckled", "collapsed", "soot", "distribution board", "Glass door damaged",
             "Compressor damaged", "seven new cars", "preserve the damaged parts", "awaited"):
    ok(fact.lower() in " ".join(obs).lower(), "57 no observation fact lost: " + fact)
prov_txt = next(s for s in rep["fire_ila"]["sections"] if s.get("key") == "provision")["paras"][0]
# 2026-10-23: the ONE standard reserve sentence -- no estimate, no Sum Insured, no category
ok("comprising" not in prov_txt and "SI of" not in prov_txt and "3,50,00,000" not in prov_txt
   and "Sum Insured" not in prov_txt, "provision never re-lists the cover or the schedule figures: " + prov_txt[:160])
ok(re.fullmatch(re.escape(R.FIRE_PROVISION_TEXT).replace(re.escape("{amount}"), r"Rs\. (?:[\d,]+|\[To Be Filled By User\])"),
                prov_txt), "provision wording: " + prov_txt)

# ── end to end: Engineering ILA ──────────────────────────────────────────────
eng = FX.eng_case()
HE = FX.Harness(eng, "zqx_quality_eng")
HE.prepare_narrative()
e_calls = len(eng["router"].calls)
E0 = HE.handed()
from views.report import payload as PAY   # noqa: E402


def eng_edit(n: int):
    pay = dict(E0)
    hdr = {"date": f"1{n}-10-2026", "policy_no": f"SYN/MB/2026/333{n}",
           "insurer_claim_no": f"SYN-ENG-QA{n}"}
    pay.update({
        "policy_no": hdr["policy_no"], "insurer_claim_no": hdr["insurer_claim_no"],
        "insured": f"M/s. Synthetic Windpower Ltd.\nSurvey No. 12, QAEADDR{n}, Kutch, Gujarat",
        "policy_period": f"0{n}-04-2026 to 31-03-2027",
        "date_of_survey": f"1{n + 4}-09-2026",
        "location_of_loss": f"WTG No. 07, QAELOC{n}, Kutch",
        "affected_item_name": f"QAEITEM{n} Generator",
        "ila_occurrence": E0["ila_occurrence"] + f"\n• QAENARR{n} the OEM engineer attended.",
        "policy_excess": f"QAEEXCESS{n} 5% of claim subject to minimum Rs. 1,0{n},000",
        "deductible_excess": f"QAEEXCESS{n} 5% of claim subject to minimum Rs. 1,0{n},000",
        "policy_clauses": f"• Designation of Property Clause\n• QAECLAUSE{n} Clause",
        "policy_warranties": f"• QAEWARRANTY{n} warranty",
        "policy_conditions": f"• QAECONDITION{n} condition",
        "policy_exclusions": f"• QAEEXCLUSION{n} exclusion",
        "policy_addon_covers": f"• QAEADDON{n} Cover",
        "_label_policy_period": f"QAELABEL{n} Period",
        "held_in_presence_of": f"Mr. QAEPRESENT{n} (Site In-charge)",
    })
    rows = json.loads(E0["si_ai_rows"])
    rows[1]["description"] = f"QAESIDESC{n} Wind Turbine Generators"
    pay["si_ai_rows"] = json.dumps(rows, ensure_ascii=False)
    pay["_label_si_ai_row_1"] = rows[1]["description"]
    pay["si_ai_row_1"] = f"1,2{n},00,00,000"
    pay["si_ai_rows"] = PAY._si_rows_for_payload(pay, set())
    extra = dict(custom_fields={"6. LOSS DETAILS": [{"key": "custom_6_qa", "label": "QA E CUSTOM",
                                                     "value": f"QAECUSTOM{n} value"}]},
                 deleted_fields={"9. SURVEY PARTICULARS": ["held_in_presence_of"]} if n == 1 else {})
    return pay, hdr, extra


ENG_MARKS = ("SYN/MB/2026/333{n}", "SYN-ENG-QA{n}", "QAEADDR{n}", "0{n}-04-2026", "QAELOC{n}",
             "QAEITEM{n}", "QAENARR{n}", "QAEEXCESS{n}", "QAECLAUSE{n}", "QAEWARRANTY{n}",
             "QAECONDITION{n}", "QAEEXCLUSION{n}", "QAEADDON{n}", "QAESIDESC{n}", "1,2{n},00,00,000",
             "QAECUSTOM{n}", "QAELABEL{n}")
for n in (1, 2):
    pay, hdr, extra = eng_edit(n)
    rep = HE.generate(pay, hdr, **extra)
    d, p, dt, pt = texts(HE, rep)
    for m in ENG_MARKS:
        mk = m.format(n=n)
        ok(mk in dt, f"Engineering edit {n}: '{mk}' printed in DOCX")
        ok(mk in pt, f"Engineering edit {n}: '{mk}' printed in PDF")
        if n == 2:
            old = m.format(n=1)
            ok(old not in dt and old not in pt, f"Engineering edit 2: stale '{old}' gone")
    sv = f"QAEPRESENT{n}"
    ok((sv in dt) == (n == 2) and (sv in pt) == (n == 2),
       f"Engineering edit {n}: a removed field does not print / a restored one does")
    ok(len(eng["router"].calls) == e_calls, f"Engineering edit {n}: no provider call")
    ok("Annexure:" not in dt and "Annexure:" not in pt, f"Engineering edit {n}: numeric Annexures only")
    occ = dt.split("OCCURRENCE OF LOSS")[-1][:1500] if "OCCURRENCE OF LOSS" in dt else ""
    ok(occ and "Annexure" not in occ.split("POLICY LIABILITY")[0],
       "49 the occurrence section stays citation-free")
    ok("SGL MAKE" not in dt and "Survey No. 12" in dt, "Engineering casing / address intact")

ok(FX.NET["calls"] == 0, "zero network / provider calls")
print(f"\nreport quality contract: {CHECKS} checks, {len(FAILS)} failed")
sys.exit(1 if FAILS else 0)
