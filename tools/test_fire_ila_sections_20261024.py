"""Fire ILA: CONSTRUCTION and NEWSPAPER CUTTING / POLICE REPORT, and the final section order
(2026-10-24), offline. Synthetic cases only -- no real case, insurer, insured or claim literal.

  A  SECTION ORDER: Claim Details, Preamble, Policy Particulars, About the Insured, Construction,
     Circumstances, the statement, Newspaper Cutting / Police Report, Nature & Extent, Observations,
     Policy Purview, Insured's Claim, Provision, Status, Declaration, Photographs -- in the composed
     model, the Report Builder's sections, the DOCX and the PDF.
  B  CONSTRUCTION: the located evidence (every active document, the policy on its schedule pages
     only, never by file name); documentary description vs our survey observation; absence only
     where a record affirmatively records it (our survey record when stated as observed); plot vs
     built-up area; invented dimensions / materials / business / damage removed; conflicts named;
     missing data blank (no call, no placeholder, no release item); a later document; a manual edit.
  C  NEWSPAPER / POLICE: standalone and embedded (JIR / MOM / statement, an image's OCR text, a
     misleading file name); media and police apart; reference numbers, registration, confirmation,
     'no FIR' and the insured's name only as recorded; incident vs reporting vs registration dates;
     a different date named; neither -> blank; a later clipping.
  D  REGRESSION: the existing sections' prompts are byte-identical with or without the new
     sections; a failed / unusable new section never fails the narrative; an asset written
     before the sections is still served (blank, the Builder says why); Engineering makes no new
     call and prints no new section.
  F  RENDERING: real DOCX + PDF (headings in order, blank section = heading + one empty line).
Zero network, every provider entry point poisoned (tools/_report_quality_fixture.offline)."""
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from tools import _report_quality_fixture as FX  # noqa: E402

TMP = FX.tmpdir("fire_sections_")
FX.offline(TMP)

from backend.rag import fire_sections as FS      # noqa: E402
from backend.rag import narrative_guard as NG    # noqa: E402
from backend.rag import repo_narrative as RN     # noqa: E402
from backend.api import report as R              # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("  FAIL", msg)


ORDER_TITLES = ["CLAIM DETAILS", "PREAMBLE", "POLICY PARTICULARS", "ABOUT THE INSURED", "CONSTRUCTION",
                "CIRCUMSTANCES OF LOSS", "STATEMENT OF EYEWITNESS", "INCIDENT REPORTING / EXTERNAL CORROBORATION",
                "NATURE & EXTENT OF DAMAGE", "OBSERVATIONS & FINDINGS", "POLICY PURVIEW", "INSURED’S CLAIM",
                "PROVISION AMOUNT", "STATUS", "DECLARATION:"]

# ── synthetic documents ─────────────────────────────────────────────────────
POL = "02-Policy Schedule.pdf"
JIR = "03-JIR.pdf"
MOM = "06-Site meeting notes.pdf"
CLIP = "07-Other Documents.pdf"            # a newspaper clipping under a name that says nothing
FIRDOC = "08-Scan0045.pdf"                 # an FIR under a meaningless name
IMG = "09-WhatsApp Image.jpg"              # a clipping read from an image (cached OCR text)
STMT = FX.FIRE_STMT_FILE

POLICY_PAGES = [
    (1, "POLICY SCHEDULE\nInsured: Synthetic Motors Pvt. Ltd.\nRisk Location: Plot 9, Sector 4\n"
        "Construction: Pucca, RCC framed building\nNo. of floors: G+1\nBuilt-up area: 2,400 sq. m\n"
        "Plot area: 6,000 sq. m\nOccupancy: Automobile Showroom and Workshop"),
    # the STANDARD WORDING: its generic warranty is never a description of THIS premises
    (2, "GENERAL CONDITIONS\nIn consideration of the insured having paid the premium ... warranted that no "
        "kutcha construction shall be within 10 metres of the insured building. Basement stock excluded."),
]
JIR_TEXT = ("Joint inspection report. Date of survey 02-10-2026. Persons present: Mr. Sunil (Workshop Manager).\n"
            "During our visit the premises were found to be a G+1 RCC framed structure with GI sheet roof over the "
            "rear workshop shed on steel trusses. No kutcha or temporary structures were observed in the premises.\n"
            "First floor spare store burnt, roof sheets above the store collapsed at two locations.")
CLIP_TEXT = ("Dainik Synthetic Samachar, Faridabad edition, 01-10-2026. Fire breaks out in showroom in Sector 4: "
             "A fire broke out in the early hours of 30-09-2026 at an automobile showroom in Sector 4, "
             "Faridabad. Fire tenders reached the spot and brought the fire under control.")
FIR_TEXT = ("FIRST INFORMATION REPORT\nPolice Station: Sector 7, Faridabad\nFIR No. 0231/2026\n"
            "Date of registration: 01-10-2026\nDate of occurrence: 30-09-2026 at about 04:50 AM\n"
            "Complainant: Sunil, Workshop Manager\nNature: fire at the showroom, spare parts and vehicles damaged.")
MOM_TEXT = ("Minutes of meeting at site on 03-10-2026. The insured informed that a complaint was submitted to "
            "Police Station Sector 7 vide GD No. 18 dated 30-09-2026.")
IMG_TEXT = ("Online news portal report dated 01-10-2026: heavy rain and storm lashed Faridabad and nearby areas on "
            "29-09-2026 evening; trees uprooted in several sectors.")


def bundle(docs):
    return "\n".join("===== DOCUMENT: %s (TYPE: %s) =====\n[p1]\n%s" % (d, t, x) for d, t, x in docs)


def case(docs, pages, construction_reply=None, news_reply=None, fail=()):
    """A Fire case through the real path: `docs` [(name, type, text)] make the narrative bundle,
    `pages` {name: [(page, text)]} the located evidence build_repo stores (the policy included)."""
    c = FX.fire_case()
    types = {d: t for d, t, _ in docs}
    types.update({POL: "POLICY"})
    c["repo"] = {"documents": {d: {"doc_type": t} for d, t in types.items()},
                 "_cache_bundle": bundle(docs)}
    if pages is not None:
        c["repo"][FS.PACK_KEY] = FS.evidence_pack(pages, types)
    router = c["router"]
    seen = router.prompts = []
    base = router.cached_complete

    def answer(prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        p = str(prompt or "")
        seen.append(p)
        if "Write the 'NATURE & EXTENT OF DAMAGE'" in p:
            # This case replaces the shared fixture's damage evidence. Its
            # response must follow THIS JIR, not the richer shared showroom JIR.
            # The previous shared answer was entirely rejected by ng3, leaving
            # a placeholder despite a technically completed model response.
            router.calls.append({"head": p[:120]})
            return ("The first-floor spare store was burnt. The roof sheets above the store "
                    "collapsed at two locations.") if JIR in types else (
                        "The nature and extent of damage remain to be verified.")
        if "'CONSTRUCTION' section" in p:
            router.calls.append({"head": p[:120]})
            if "construction" in fail:
                raise RuntimeError("scripted provider failure")
            return json.dumps(construction_reply) if isinstance(construction_reply, dict) else str(construction_reply)
        if "'NEWSPAPER CUTTING / POLICE REPORT' section" in p:
            router.calls.append({"head": p[:120]})
            if "news" in fail:
                raise RuntimeError("scripted provider failure")
            return json.dumps(news_reply) if isinstance(news_reply, dict) else str(news_reply)
        return base(prompt, cache_context, task, max_tokens, system, **kw)
    router.cached_complete = answer
    return c


def all_pages(extra=()):
    p = {POL: POLICY_PAGES, JIR: [(1, JIR_TEXT)], STMT: [(1, FX.STATEMENT_EN)]}
    for d, t in extra:
        p[d] = [(1, t)]
    return p


BASE_DOCS = [(FX.FIRE_MAIL_FILE, "INTIMATION", "Fire at showroom on 30-09-2026. LOR will be shared."),
             (JIR, "JIR", JIR_TEXT), (STMT, "STATEMENT", FX.STATEMENT_EN)]

GOOD_CONSTRUCTION = {
    "facts": [
        {"attribute": "kutcha_pucca", "value": "Pucca, RCC framed building", "basis": "documentary",
         "status": "present", "document": POL, "page": 1, "quote": "Construction: Pucca, RCC framed building"},
        {"attribute": "area_built_up", "value": "2,400 sq. m", "basis": "documentary", "status": "present",
         "document": POL, "page": 1, "quote": "Built-up area: 2,400 sq. m"},
        {"attribute": "floors", "value": "G+1", "basis": "survey_observation", "status": "present",
         "document": JIR, "page": 1, "quote": "a G+1 RCC framed structure with GI sheet roof"},
        {"attribute": "temporary_structure", "value": "No kutcha or temporary structures",
         "basis": "survey_observation", "status": "absent", "document": JIR, "page": 1,
         "quote": "No kutcha or temporary structures were observed in the premises"},
        # an invented quote: kept for the surveyor, flagged, never used
        {"attribute": "walls", "value": "brick walls", "basis": "documentary", "status": "present",
         "document": POL, "page": 1, "quote": "External walls of brick masonry"},
    ],
    "paragraphs": [
        "The insured premises are described as a pucca RCC framed building with a built-up area of 2,400 sq. m. "
        "During our inspection, the premises were observed to comprise a G+1 RCC framed structure with a GI "
        "sheet roof over the rear workshop shed on steel trusses, and no kutcha or temporary structures were "
        "observed.",
        # each of these is a defect the guard must remove
        "The total built-up area of the premises is 6,000 sq. m.",
        "The building also has a mezzanine floor.",
        "The insured is engaged in the sale and service of passenger cars.",
        "The roof sheets above the first-floor store collapsed in the fire.",
        "The workshop measures 3,500 sq. ft.",
    ]}
GOOD_NEWS = {
    "records": [
        {"type": "media", "document": CLIP, "page": 1, "quote": "A fire broke out in the early hours of 30-09-2026",
         "embedded": "standalone", "publication": "Dainik Synthetic Samachar", "medium": "print",
         "published_date": "01-10-2026", "reported_incident_date": "30-09-2026",
         "reported_location": "Sector 4, Faridabad", "insured_premises_named": "no"},
        {"type": "police", "document": FIRDOC, "page": 1, "quote": "FIR No. 0231/2026", "embedded": "standalone",
         "record_type": "FIR", "reference_no": "0231/2026", "police_station": "Sector 7, Faridabad",
         "registration_date": "01-10-2026", "reported_incident_date": "30-09-2026"},
        {"type": "police", "document": FIRDOC, "page": 3, "quote": "FIR No. 0231/2026", "record_type": "FIR"},
    ],
    "paragraphs": [
        "The Dainik Synthetic Samachar, Faridabad edition, dated 01-10-2026 reports that a fire broke out in the "
        "early hours of 30-09-2026 at an automobile showroom in Sector 4, Faridabad; the clipping does not name "
        "the insured's premises.",
        "The matter was reported to the police, and FIR No. 0231/2026 was registered at Police Station Sector 7, "
        "Faridabad on 01-10-2026; the FIR records the occurrence on 30-09-2026 at about 04:50 AM.",
        # defects
        "The newspaper report confirms that the fire was caused by the electrical panel.",
        "A second FIR No. 9999/2026 was also registered.",
        "The newspaper reported that the showroom of Synthetic Motors was gutted.",
        "No police complaint was lodged by the neighbouring units.",
    ]}


def run(c, sid, regenerate=False):
    H = FX.Harness(c, sid)
    if regenerate:
        R.prepare_report_narrative(sid, report_type="ILA", sub_type="Fire", department="Fire", regenerate=True)
    else:
        H.prepare_narrative()
    return H, H.handed()


def facts_of(f, key):
    return FS.load(f.get(FS.FACTS_KEY[key]))


# ── G: the REAL upload -> build_repo -> Re-Extract -> regeneration path (runs first: the
#    report-quality Harness below stubs the repo / prefetch reads for the rest of the process)
print("G  a clipping uploaded AFTER the first ILA (upload -> build_repo -> Re-Extract -> regeneration)")
sys.path.insert(0, str(ROOT / "tools"))
import _incremental_fixture as INC  # noqa: E402

CLIP_INC = ("Qzpur Times e-paper, 21-07-2026. Fire in agro unit: a fire broke out in the rooftop inverter room of an "
            "agro processing unit at Qzpur Industrial Estate on 20-07-2026 afternoon; fire tenders controlled it.")
CLIP_INC_NAME = "13-Other Documents.txt"
_inc_base = INC.ROUTER.cached_complete
INC_NEW = []


def _inc_answer(prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
    p = str(prompt)
    if "'NEWSPAPER CUTTING / POLICE REPORT' section" in p:
        INC_NEW.append("news")
        return json.dumps({"records": [{"type": "media", "document": CLIP_INC_NAME, "page": None,
                                        "quote": "a fire broke out in the rooftop inverter room",
                                        "publication": "Qzpur Times", "medium": "online",
                                        "published_date": "21-07-2026", "reported_incident_date": "20-07-2026",
                                        "insured_premises_named": "no"}],
                           "paragraphs": ["The Qzpur Times e-paper dated 21-07-2026 reports that a fire broke out in "
                                          "the rooftop inverter room of an agro processing unit at Qzpur Industrial "
                                          "Estate on 20-07-2026; the report does not name the insured."]})
    if "'CONSTRUCTION' section" in p:
        INC_NEW.append("construction")
        return json.dumps({"facts": [], "paragraphs": []})
    return _inc_base(prompt, cache_context, task, max_tokens, system, **kw)


INC.ROUTER.cached_complete = _inc_answer
gsid = INC.fresh_sid("sections_late")
INC.write_api(gsid)
INC.upload(gsid, INC.FIRST)
g1 = INC.prepare(gsid)["fields"]
ok(not INC_NEW and not g1.get(FS.NEWS_KEY) and facts_of(g1, FS.NEWS_KEY).get("status") == FS.NO_EVIDENCE,
   "G1 the first ILA: no media / police evidence located -> no call, the section blank (record: no_evidence)")
G1 = INC.generate(gsid)
ok("INCIDENT REPORTING / EXTERNAL CORROBORATION" in G1["docx"], "G1 the heading stays in the first ILA")
INC.upload(gsid, [CLIP_INC_NAME], {CLIP_INC_NAME: CLIP_INC})
from backend.rag.doc_repo import load_repo  # noqa: E402
INC.refresh(gsid, force=True)                                # the explicit Re-Extract
_pk = (load_repo(gsid) or {}).get(FS.PACK_KEY) or {}
ok(any(r["document"] == CLIP_INC_NAME for r in _pk.get("media") or []),
   "G2 the Re-Extract locates the new clipping (build_repo, by content, under a meaningless name)")
ok(not INC_NEW, "G2 the Re-Extract itself pays for no report narrative")
g2 = INC.prepare(gsid, regenerate=True)["fields"]
ok(INC_NEW == ["news"] and "Qzpur Times" in (g2.get(FS.NEWS_KEY) or ""),
   "G3 the explicit regeneration writes the section from the new clipping: %s" % INC_NEW)
ok(g2.get("fire_circumstances") and g2.get("fire_nature_extent"), "G3 the other sections are written again whole")
ok(R.narrative_history(gsid, "ILA"), "G3 the previous ILA narrative is kept as a revision")
G2 = INC.generate(gsid)
ok("Qzpur Times" in G2["docx"] and "Qzpur Times" in G2["pdf"], "G3 the new section prints in DOCX and PDF")

# ── B/C units: the located evidence ──────────────────────────────────────────
print("B/C  located evidence (fire_sections.evidence_pack)")
types = {POL: "POLICY", JIR: "JIR", CLIP: "GENERAL", FIRDOC: "GENERAL", MOM: "MOM", IMG: "GENERAL"}
pk = FS.evidence_pack(all_pages([(CLIP, CLIP_TEXT), (FIRDOC, FIR_TEXT), (MOM, MOM_TEXT), (IMG, IMG_TEXT)]),
                      dict(types, **{STMT: "STATEMENT"}))
con = " ".join(r["text"] for r in pk["construction"])
ok("Built-up area: 2,400 sq. m" in con and any(r["document"] == POL for r in pk["construction"]),
   "B1 the policy SCHEDULE's construction facts are located")
ok("10 metres" not in con and not any(r["document"] == POL and r["page"] == 2 for r in pk["construction"]),
   "B1 the policy's standard WORDING (a generic kutcha warranty) is never construction evidence")
ok(any(r["document"] == JIR and r["kind"] == FS.OUR_SURVEY for r in pk["construction"]),
   "B2 the JIR's construction passage is located as OUR survey record")
med = {r["document"] for r in pk["media"]}
pol = {r["document"] for r in pk["police"]}
ok(CLIP in med and IMG in med, "C1/C2 a clipping (any file name, an image's cached OCR text) is media evidence")
ok(FIRDOC in pol, "C4 an FIR under a meaningless file name is police evidence (content, never the name)")
ok(MOM in pol, "C5 police information embedded in minutes of meeting is located")
pk_none = FS.evidence_pack({JIR: [(1, "Joint inspection of the stock. Spare parts burnt.")]}, {JIR: "JIR"})
ok(not FS.has_evidence(pk_none, FS.CONSTRUCTION_KEY) and not FS.has_evidence(pk_none, FS.NEWS_KEY),
   "B5/C8 no construction / media / police signal -> no evidence")
ok(FS.pack_from_bundle(bundle([(JIR, "JIR", JIR_TEXT)]), {JIR: "JIR"})["source"] == "bundle",
   "an older repo falls back to the claim documents of the bundle")

# ── grounding ────────────────────────────────────────────────────────────────
print("grounding (fire_sections.ground)")
pool = [(POL, 1, POLICY_PAGES[0][1]), (JIR, 1, JIR_TEXT)]
g = FS.ground(copy.deepcopy(GOOD_CONSTRUCTION["facts"]), pool)
ok([x["grounded"] for x in g] == [True, True, True, True, False] and g[4]["grounding"] == "QUOTE_NOT_FOUND",
   "an invented quote is QUOTE_NOT_FOUND; the located ones are grounded")
g2 = FS.ground([{"attribute": "x", "value": "G+1", "document": JIR, "page": 4, "quote": "a G+1 RCC framed structure"},
                {"attribute": "x", "value": "x", "document": "nope.pdf", "page": 1, "quote": "a G+1 RCC framed"},
                {"attribute": "area", "value": "9,999 sq. m", "document": POL, "page": 1, "quote": "Built-up area"}],
               pool)
ok([x["grounding"] for x in g2] == ["GROUNDING_PAGE_MISMATCH", "DOCUMENT_UNKNOWN", "VALUE_NOT_ON_PAGE"],
   "a quote on another page / an unknown document / a figure not on the page never ground")
ok(FS.parse_reply("not json", FS.CONSTRUCTION_KEY) is None and
   FS.parse_reply('{"facts": "x", "paragraphs": []}', FS.CONSTRUCTION_KEY) is None,
   "a reply that is not the asked object is refused (parser completion)")

# ── findings ─────────────────────────────────────────────────────────────────
print("findings (fire_sections.findings)")


def cf(*facts, news=(), dol="30-09-2026"):
    return FS.findings({"date_of_loss": dol,
                        FS.FACTS_KEY[FS.CONSTRUCTION_KEY]: json.dumps({"facts": [dict(f, grounded=True) for f in facts]}),
                        FS.FACTS_KEY[FS.NEWS_KEY]: json.dumps({"records": [dict(r, grounded=True) for r in news]})})


fl = cf({"attribute": "floors", "value": "B+G+1", "document": POL, "basis": "documentary"},
        {"attribute": "floors", "value": "G+2", "document": JIR, "basis": "survey_observation"})
ok(not fl, "B6 B+G+1 and G+2 both state three floors: no conflict")
fl = cf({"attribute": "floors", "value": "G+1", "document": POL, "basis": "documentary"},
        {"attribute": "floors", "value": "three storied", "document": JIR, "basis": "survey_observation"})
ok([f["code"] for f in fl] == ["CONSTRUCTION_EVIDENCE_DIFFERS"] and fl[0]["severity"] == "major",
   "B6 G+1 vs three storied (conflicting floor counts) is named for review, MAJOR")
ok(not cf({"attribute": "floors", "value": "B+G+1 (Basement + Ground + First Floor)", "document": POL,
           "basis": "documentary"},
          {"attribute": "floors", "value": "B + G + 1 structure", "document": JIR, "basis": "survey_observation"}),
   "the same floors in other words is no conflict")
ok([f["code"] for f in cf({"attribute": "area_built_up", "value": "2,400 sq. m", "document": POL},
                          {"attribute": "area_built_up", "value": "2,600 sq. m", "document": MOM})]
   == ["CONSTRUCTION_EVIDENCE_DIFFERS"], "B7 different built-up areas (same unit) are named")
ok(not cf({"attribute": "area_built_up", "value": "2,400 sq. m", "document": POL},
          {"attribute": "area_plot", "value": "6,000 sq. m", "document": POL}),
   "B8 a plot area is never compared with a built-up area")
ok([f["code"] for f in cf({"attribute": "structure_frame", "value": "RCC frame", "document": POL, "basis": "documentary"},
                          {"attribute": "structure_frame", "value": "steel shed", "document": JIR,
                           "basis": "survey_observation"})] == ["CONSTRUCTION_EVIDENCE_DIFFERS"],
   "B4 an RCC description vs a steel structure observed is named, never chosen")
ok([f["code"] for f in cf(news=[{"type": "media", "document": IMG, "reported_incident_date": "29-09-2026"}])]
   == ["MEDIA_POLICE_DATE_DIFFERS"], "C9 a news report dating the incident differently is named")
ok(not cf(news=[{"type": "police", "document": FIRDOC, "reported_incident_date": "30-09-2026",
                 "registration_date": "01-10-2026"}]),
   "C10 a registration after the incident is no date conflict (the incident date is compared)")
from backend.rag import fire_evidence as FE  # noqa: E402
ok(all(c in FE._RULES for c in ("CONSTRUCTION_EVIDENCE_DIFFERS", "MEDIA_POLICE_DATE_DIFFERS")),
   "the two new release-review codes carry severity, category and action")

# ── guard units ──────────────────────────────────────────────────────────────
print("guard section rules (narrative_guard)")
base_pass = [(JIR, 1, JIR_TEXT), (FX.FIRE_MAIL_FILE, 1, "Fire at showroom on 30-09-2026.")]
ev = NG.Evidence(base_pass, doc_types={JIR: "JIR", FX.FIRE_MAIL_FILE: "INTIMATION"}, fire_ila=True,
                 insured_name="Synthetic Motors Pvt. Ltd.",
                 section_passages={FS.CONSTRUCTION_KEY: [(POL, 1, POLICY_PAGES[0][1])],
                                   FS.NEWS_KEY: [(CLIP, 1, CLIP_TEXT), (FIRDOC, 1, FIR_TEXT)]})


def guarded(key, text):
    f = {key: text}
    NG.apply(f, {}, ev, keys=[key])
    return f[key]


t = guarded(FS.CONSTRUCTION_KEY, " ".join(GOOD_CONSTRUCTION["paragraphs"]))
ok("pucca RCC framed building with a built-up area of 2,400 sq. m" in t,
   "B1 a documentary description from the policy schedule stands")
ok("no kutcha or temporary structures were observed" in t, "B10 an absence our survey record records stands")
ok("6,000" not in t, "B8 a plot area is never printed as a built-up area")
ok("mezzanine" not in t, "B11 a structure no document records is removed")
ok("passenger cars" not in t, "B12 the insured's business never enters Construction")
ok("collapsed" not in t, "B13 damage never enters Construction (Nature & Extent owns it)")
ok("3,500" not in t, "B11 an invented dimension is removed")
t = guarded(FS.CONSTRUCTION_KEY, "During our inspection, the built-up area was observed to be 2,400 sq. m.")
ok(not t.strip(), "B4 a documentary figure is never presented as our observation")
ev2 = NG.Evidence([(JIR, 1, "Joint inspection report. During our visit the shed was found burnt.")],
                  doc_types={JIR: "JIR"}, fire_ila=True,
                  section_passages={FS.CONSTRUCTION_KEY: [(POL, 1, POLICY_PAGES[0][1])]})
f = {FS.CONSTRUCTION_KEY: "The premises are described as a pucca RCC framed building. During our inspection, "
                          "no kutcha construction was observed within the premises."}
NG.apply(f, {}, ev2, keys=[FS.CONSTRUCTION_KEY])
ok("pucca RCC" in f[FS.CONSTRUCTION_KEY] and "kutcha" not in f[FS.CONSTRUCTION_KEY],
   "B10 'no kutcha construction' is removed when no survey record of ours records that absence")
ok("CONSTRUCTION_ABSENCE_UNSUPPORTED" in f.get(NG.REMOVED_KEY, ""), "B10 ... and its removal is recorded")
f = {FS.CONSTRUCTION_KEY: "The policy schedule records the premises as having no basement."}
NG.apply(f, {}, ev2, keys=[FS.CONSTRUCTION_KEY])
ok(not f[FS.CONSTRUCTION_KEY].strip(), "absence of evidence is not evidence of absence (no record of 'no basement')")
f = {FS.CONSTRUCTION_KEY: "The premises comprise a pucca RCC framed building of 2,400 sq. m (derived: approximately "
                          "25,833 sq. ft) built-up area."}
NG.apply(f, {}, ev2, keys=[FS.CONSTRUCTION_KEY])
ok("25,833" in f[FS.CONSTRUCTION_KEY], "a unit conversion marked 'derived' beside its source figure stands")
f = {FS.CONSTRUCTION_KEY: "The premises comprise a pucca RCC framed building of 2,400 sq. m (derived: approximately "
                          "40,000 sq. ft) built-up area."}
NG.apply(f, {}, ev2, keys=[FS.CONSTRUCTION_KEY])
ok("40,000" not in f[FS.CONSTRUCTION_KEY], "a wrong 'derived' conversion is removed")

t = guarded(FS.NEWS_KEY, "\n\n".join(GOOD_NEWS["paragraphs"]))
ok("Dainik Synthetic Samachar" in t and "does not name the insured's premises" in t,
   "C1/C11 the clipping is reported as published, a regional report as not naming the premises")
ok("FIR No. 0231/2026 was registered at Police Station Sector 7" in t, "C4 the FIR's own particulars stand")
ok("04:50 AM" in t and "01-10-2026" in t and "30-09-2026" in t,
   "C10 registration date and incident date / time are kept apart, both printed")
ok("confirms" not in t, "C13 a news report never 'confirms' the cause")
ok("9999" not in t, "C12 an invented FIR number is removed")
ok("Synthetic Motors was gutted" not in t, "C11 a news report never names the insured where its text does not")
ok("neighbouring units" not in t, "'no police complaint' is never stated without a record of it")
t = guarded(FS.NEWS_KEY, "The police investigation has concluded that the fire was accidental.")
ok(not t.strip(), "C14 a police complaint is never a confirmed investigation conclusion")
ev3 = NG.Evidence(base_pass + [(MOM, 1, MOM_TEXT)], doc_types={JIR: "JIR", MOM: "MOM"}, fire_ila=True,
                  section_passages={FS.NEWS_KEY: [(MOM, 1, MOM_TEXT)]})
f = {FS.NEWS_KEY: "The insured informed that a complaint was submitted to Police Station Sector 7 vide GD No. 18 "
                  "dated 30-09-2026. An FIR was registered for the incident."}
NG.apply(f, {}, ev3, keys=[FS.NEWS_KEY])
ok("GD No. 18" in f[FS.NEWS_KEY] and "registered" not in f[FS.NEWS_KEY],
   "C5 a complaint referred to in minutes stands; 'registered' without a registration on record goes")
t = guarded(FS.NEWS_KEY, "The clipping does not establish that the insured's premises were affected.")
ok("does not establish" in t, "a negated 'establish' is a careful statement, never a confirmation")
ok(NG.GUARDED_KEYS[-2:] == (FS.CONSTRUCTION_KEY, FS.NEWS_KEY),
   "the new sections are guarded LAST: a repeat is theirs to lose, never an existing section's")

# ── D/A: the real path ───────────────────────────────────────────────────────
print("A/B/C/D  real production path (prepare -> GET -> generation -> DOCX + PDF)")
full_docs = BASE_DOCS + [(CLIP, "GENERAL", CLIP_TEXT), (FIRDOC, "GENERAL", FIR_TEXT)]
c1 = case(full_docs, all_pages([(CLIP, CLIP_TEXT), (FIRDOC, FIR_TEXT)]), GOOD_CONSTRUCTION, GOOD_NEWS)
H1, F1 = run(c1, "zqx_sections_full")
p_cons = [p for p in c1["router"].prompts if "'CONSTRUCTION' section" in p]
p_news = [p for p in c1["router"].prompts if "'NEWSPAPER CUTTING / POLICE REPORT' section" in p]
ok(len(p_cons) == 1 and len(p_news) == 1, "one call per new section")
ok("Built-up area: 2,400 sq. m" in p_cons[0] and "policy schedule" in p_cons[0],
   "B1 the construction prompt carries the policy schedule's located passage")
ok("10 metres" not in p_cons[0], "the policy's standard wording never reaches the construction prompt")
ok("FIR No. 0231/2026" in p_news[0] and "Dainik" in p_news[0], "C the news / police prompt carries both records")
ok(FX.STATEMENT_EN.split(".")[0] not in p_cons[0].split("VERIFIED FACTS")[1].split("STATEMENT")[0],
   "a statement's own pages are never located construction evidence (its facts arrive attributed)")
cons = F1.get(FS.CONSTRUCTION_KEY, "")
news = F1.get(FS.NEWS_KEY, "")
ok("2,400 sq. m" in cons and "no kutcha or temporary structures" in cons and "6,000" not in cons
   and "mezzanine" not in cons, "B the handed Construction keeps the supported facts, the guard removed the rest")
ok("0231/2026" in news and "9999" not in news and "confirms" not in news, "C the handed section is guarded")
cr = facts_of(F1, FS.CONSTRUCTION_KEY)
ok(cr.get("status") == "ok" and [x["grounded"] for x in cr["facts"]] == [True, True, True, True, False],
   "B the located-facts record keeps every fact with its grounding (an invented quote flagged)")
nr = facts_of(F1, FS.NEWS_KEY)
ok([x["grounding"] for x in nr["records"]] == ["GROUNDED", "GROUNDED", "GROUNDED"] or
   nr["records"][2]["grounding"] in ("GROUNDED", "GROUNDING_PAGE_MISMATCH"),
   "C the media and police records are kept apart, each grounded")
ok({r["type"] for r in nr["records"]} == {"media", "police"}, "C media and police records stay separate")
rep = H1.generate(dict(F1))
model = rep["fire_ila"]
titles = [s["title"] for s in model["sections"]]
ok(titles == ORDER_TITLES, "A the composed model is in the required order: %s" % titles)
ok([s["key"] for s in model["sections"] if s["key"] != "declaration"] == list(R.FIRE_SECTION_ORDER),
   "A ... the ONE order (report.FIRE_SECTION_ORDER)")
from views.report import schema as SC  # noqa: E402
fs = SC.fire_field_sections()
bkeys = [k for sec in fs.values() for k, _ in sec]
ok(list(fs)[:3] == ["1. CLAIM DETAILS", "PREAMBLE", "2. POLICY PARTICULARS"],
   "A the Builder shows the Preamble after the claim details and before the policy particulars")
narr = [k for k, _ in fs["3. REPORT NARRATIVE"]]
ok(narr == ["about_the_insured", "fire_construction", "fire_circumstances", "fire_eyewitness",
            "fire_newspaper_police_report", "fire_nature_extent", "fire_observations_final"],
   "A the Builder's narrative fields follow the report order")
key_sec = dict(R._FIRE_KEY_SECTION)
seq = [key_sec[k] for k in bkeys if k in key_sec]
ok([s for s in R.FIRE_SECTION_ORDER if s in seq] == seq, "A Builder order == report order (one map)")
ok(set(R._FIRE_BUILDER_SECTIONS) == set(fs), "A every Builder section maps to its report sections")
sec = {s["key"]: s for s in model["sections"]}
ok(sec["construction"]["paras"] and "2,400 sq. m" in " ".join(sec["construction"]["paras"]),
   "B Construction prints its supported text")
ok(any("Dainik" in p for p in sec["newspaper_police"]["paras"]) and
   any("FIR No. 0231/2026" in p for p in sec["newspaper_police"]["paras"]) and
   len(sec["newspaper_police"]["paras"]) >= 2, "C media and police print as separate paragraphs")
docx, pdf = H1.render(rep)
dt, pt = FX.docx_text(docx), FX.pdf_text(pdf)


def order_in(text):
    pos, at = [], 0
    for tt in ORDER_TITLES:
        i = text.find(tt, at)
        pos.append(i)
        at = i + 1 if i >= 0 else at
    return pos


ok(all(i >= 0 for i in order_in(dt)), "F the DOCX prints every heading in order: %s" % order_in(dt))
pt1 = pt.replace("\n", " ")
ok(all(i >= 0 for i in order_in(pt1)), "F the PDF prints every heading in order: %s" % order_in(pt1))
ok("FIR No. 0231/2026" in dt and "FIR No. 0231/2026" in pt1 and "2,400 sq. m" in pt1,
   "F the new sections' text is in both renderers")
ok(dt.index("Issued Without Prejudice") > dt.index("DECLARATION:"), "F the sign-off follows the declaration")

# B5 / C8: no evidence -> no call, blank, heading + one empty line, no release item
c0 = case(BASE_DOCS[:1] + [(STMT, "STATEMENT", FX.STATEMENT_EN)],
          {STMT: [(1, FX.STATEMENT_EN)], FX.FIRE_MAIL_FILE: [(1, "Fire at showroom on 30-09-2026.")]},
          GOOD_CONSTRUCTION, GOOD_NEWS)
H0, F0 = run(c0, "zqx_sections_none")
ok(not [p for p in c0["router"].prompts if "'CONSTRUCTION' section" in p or "NEWSPAPER CUTTING / POLICE" in p],
   "B5/C8 nothing located -> neither section is asked for (no call)")
ok(not F0.get(FS.CONSTRUCTION_KEY) and facts_of(F0, FS.CONSTRUCTION_KEY).get("status") == FS.NO_EVIDENCE
   and facts_of(F0, FS.NEWS_KEY).get("status") == FS.NO_EVIDENCE, "B5/C8 blank, the record says why")
rep0 = H0.generate(dict(F0))
s0 = {s["key"]: s for s in rep0["fire_ila"]["sections"]}
ok(s0["construction"]["paras"] == [""] and s0["newspaper_police"]["paras"] == [""],
   "B5/C8 the headings stay with one empty (editable) line -- never a placeholder")
fnd0 = json.loads(rep0["fire_ila"]["values"].get(FE.FINDINGS_KEY) or "[]")
ok(not [f for f in fnd0 if f.get("section") in ("construction", "newspaper_police", "newspaper / police")],
   "B5/C8 a missing newspaper / construction is never a release-review item")
ok(not any("FIRE_USER_FILL" in str(p) or "To Be Filled" in str(p) for k in ("construction", "newspaper_police")
           for p in s0[k]["paras"]), "no red placeholder in a blank evidence-led section")
d0, p0 = H0.render(rep0)
import docx as _docx  # noqa: E402
doc0 = _docx.Document(d0)
rows = None
for tbl in doc0.tables:
    if tbl.rows and tbl.rows[0].cells[0].text.strip() == "CONSTRUCTION":
        rows = tbl.rows
ok(rows is not None and len(rows) == 2 and not rows[1].cells[0].text.strip(),
   "F a blank section in the DOCX is its heading plus ONE empty, editable row")
ok("CONSTRUCTION" in FX.pdf_text(p0) and "INCIDENT REPORTING / EXTERNAL CORROBORATION" in FX.pdf_text(p0),
   "F a blank section keeps its heading in the PDF")

# D: the existing sections' prompts are byte-identical with or without the new sections
existing = lambda c: [p for p in c["router"].prompts if "'CONSTRUCTION' section" not in p
                      and "NEWSPAPER CUTTING / POLICE REPORT' section" not in p]
c_old = case(full_docs, all_pages([(CLIP, CLIP_TEXT), (FIRDOC, FIR_TEXT)]), {"facts": [], "paragraphs": []},
             {"records": [], "paragraphs": []})
run(c_old, "zqx_sections_cmp")
ok(sorted(existing(c_old)) == sorted(existing(c1)),
   "D the existing sections' requests are identical whatever the new sections answer")
ok(all("CONSTRUCTION EVIDENCE" not in p and "MEDIA EVIDENCE" not in p for p in existing(c1)),
   "D no existing prompt carries the new evidence (its context is not reduced or changed)")

# D: a failed / unusable new section never fails the narrative
cf_ = case(full_docs, all_pages([(CLIP, CLIP_TEXT), (FIRDOC, FIR_TEXT)]), "this is not json", GOOD_NEWS,
           fail=("news",))
Hf, Ff = run(cf_, "zqx_sections_fail")
ok(Ff.get(R.NARRATIVE_ASSET_KEY) and Ff.get("fire_circumstances") and Ff.get("fire_pp_cause"),
   "D a failed new section never discards the finished narrative")
ok(facts_of(Ff, FS.CONSTRUCTION_KEY).get("status") == FS.UNPARSED
   and facts_of(Ff, FS.NEWS_KEY).get("status") == FS.FAILED and not Ff.get(FS.NEWS_KEY),
   "D ... the section is blank and its record names why (unparsed / generation failed)")
cu = case(full_docs, all_pages([(CLIP, CLIP_TEXT), (FIRDOC, FIR_TEXT)]),
          {"facts": [{"attribute": "roof", "value": "tin", "document": POL, "page": 1, "quote": "invented words"}],
           "paragraphs": ["The roof is of tin sheets."]}, {"records": [], "paragraphs": ["A newspaper covered it."]})
Hu, Fu = run(cu, "zqx_sections_ungrounded")
ok(not Fu.get(FS.CONSTRUCTION_KEY) and facts_of(Fu, FS.CONSTRUCTION_KEY)["status"] == FS.UNGROUNDED
   and not Fu.get(FS.NEWS_KEY), "prose resting on no located fact never prints")

# D: an asset written before the sections (no record) is still served; the Builder says why
from views.report import fields as FV  # noqa: E402
cap, _rows = FV.evidence_led_view(None, "")
ok("added after the report narrative was prepared" in cap, "D an older narrative: the Builder says how to fill it")
cap, rws = FV.evidence_led_view(F1.get(FS.FACTS_KEY[FS.CONSTRUCTION_KEY]), cons)
ok(not cap and len(rws) == 5 and rws[4]["located"].startswith("no"), "the Builder lists the located facts")
cap, _ = FV.evidence_led_view(F0.get(FS.FACTS_KEY[FS.NEWS_KEY]), "")
ok("No such evidence was located" in cap, "B5/C8 the Builder says nothing was located")
old = copy.deepcopy(c1)
old["router"] = FX.ScriptRouter()
Hold = FX.Harness(old, "zqx_sections_full")
Fold = Hold.handed()
ok(Fold.get(FS.CONSTRUCTION_KEY) == cons, "a saved asset is reused on a read (no call)")
# every saved copy written before the sections existed: the asset file and the workspace report
for path in (Path(R._narrative_asset_path("zqx_sections_full", "ILA")),
             Path(R._workspace_report_path("zqx_sections_full", "ILA"))):
    if not path.exists():
        continue
    d = json.loads(path.read_text(encoding="utf-8"))
    for blk in (d, d.get("fields") or {}, d.get("detailed_observations") or {}):
        for k in [k for k in blk if k.startswith(("fire_construction", "fire_newspaper"))]:
            blk.pop(k)
    path.write_text(json.dumps(d), encoding="utf-8")
F_old = FX.Harness(old, "zqx_sections_full").handed()
ok(F_old.get(R.NARRATIVE_ASSET_KEY) and F_old.get("fire_circumstances") and not F_old.get(FS.CONSTRUCTION_KEY),
   "D an asset written before the sections is still served whole; the new sections are blank")
ok(not old["router"].calls, "D ... and reading it made no provider call")

# B15 / SCREEN == REPORT: a manual edit of Construction prints as typed
typed = "The premises are a two-bay steel shed (surveyor's own description)."
pay = dict(F1, **{FS.CONSTRUCTION_KEY: typed})
rep_e = H1.generate(pay)
ok(" ".join({s["key"]: s for s in rep_e["fire_ila"]["sections"]}["construction"]["paras"]) == typed,
   "B15 a surveyor's Construction text prints as typed")
rep_d = H1.generate(dict(F1), deleted_fields={"3. REPORT NARRATIVE": ["fire_newspaper_police_report"]})
ok("newspaper_police" not in {s["key"] for s in rep_d["fire_ila"]["sections"]},
   "a removed Builder field removes its section")

# B14 / C15: evidence that arrives later fills the section on the explicit regeneration
c_late = case(BASE_DOCS, {STMT: [(1, FX.STATEMENT_EN)]}, GOOD_CONSTRUCTION, GOOD_NEWS)
Hl, Fl = run(c_late, "zqx_sections_late")
ok(not Fl.get(FS.NEWS_KEY), "C15 before the clipping: no newspaper / police section text")
c_late2 = case(full_docs, all_pages([(CLIP, CLIP_TEXT), (FIRDOC, FIR_TEXT)]), GOOD_CONSTRUCTION, GOOD_NEWS)
Hl2, Fl2 = run(c_late2, "zqx_sections_late", regenerate=True)
ok("0231/2026" in (Fl2.get(FS.NEWS_KEY) or ""), "C15 the later clipping / FIR fill the section on regeneration")
ok("2,400 sq. m" in (Fl2.get(FS.CONSTRUCTION_KEY) or ""),
   "B14 construction located in a later build (the policy schedule) fills Construction on regeneration")

# E: Engineering makes no new call and prints no new section
he = FX.Harness(FX.eng_case(), "zqx_sections_eng")
he.prepare_narrative()
calls_e = list(FX.eng_case()["router"].calls)
re_ = he.generate(dict(he.handed()))
ok(not any("CONSTRUCTION" in str(c.get("head")) or "NEWSPAPER" in str(c.get("head"))
           for c in he.c["router"].calls), "E Engineering asks for no new section")
ok("fire_ila" not in re_ and FS.CONSTRUCTION_KEY not in (re_.get("raw_fields") or {}),
   "E Engineering prints no Fire section")

print("\n%d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
