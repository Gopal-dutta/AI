"""FIRE-1: Fire ILA data and narrative reliability, offline.

  A  the derived canonical fact view (fire_ila_intelligence.canonical_view): display basis vs
     verification -- API_DISPLAYED is the value selected for display, NEVER a verification; a
     documentary reading the display replaced is a CONFLICT kept as an alternative; a matching one
     corroborates; a surveyor value is SURVEYOR_AUTHORITY; a missing / placeholder value is MISSING;
     a reconciliation note puts the fact in CONFLICT; the GEF admission rule.
  B  affected property: item class (internal), quantity / unit ambiguity, specification / serial
     conflict, observed vs reported damage, the affected-item source.
  C  reliability findings: FACT_MISSING_PRIMARY by severity, API_DOCUMENT_CONFLICT (never duplicating
     an existing conflict note), PURVIEW_INPUT_NOT_ADMISSIBLE, UNIT_AMBIGUOUS, ROLE_WORD_MISMATCH
     (named, never rewritten; a surveyor section never checked).
  D  section state (metadata for FIRE-3): text hash, origin, source revision, narrative asset,
     dependency fingerprint, open review ids; pure and deterministic.
  E  the REAL path (prepare -> GET -> generation -> DOCX + PDF): the API value printed while its
     documentary rival is a release item; a missing primary named, nothing invented; the six purview
     subjects in order; manual edits as typed; an echoed (stale) view never read; no metadata
     printed; protected static wording and report.py untouched; no cross-claim contamination; zero
     provider calls.
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from tools import _report_quality_fixture as FX  # noqa: E402

TMP = FX.tmpdir("fire1_reliability_")
FX.offline(TMP)

from backend.rag import fire_ila_intelligence as FII   # noqa: E402
from backend.rag import fire_ila_fields as FIF         # noqa: E402
from backend.rag import fire_coverage as FC            # noqa: E402
from backend.rag import evidence_reconcile as ER       # noqa: E402
from backend.api import report as R                    # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("  FAIL", msg)


API = {"source": "website_api"}

# ── A: canonical view ─────────────────────────────────────────────────────────
print("A  canonical view")
raw = {"insured": "M/s. Qz Traders", "insurer_claim_no": "QZ-CLM-1", "policy_no": "QZ/1", "policy_period": "01-04-2026 to 31-03-2027",
       "date_of_loss": "10-07-2026", "date_of_intimation": "11-07-2026", "date_of_survey": "12-07-2026",
       "location_of_loss": "Plot 1, Qzpur", "cause_of_loss_brief": "Fire", "type_of_policy": "SFSP",
       "fire_risk_location": "Plot 1, Qzpur", "fire_type_of_shop": "Kirana shop", "ref_no": "AKG/QZ/1"}
prov = {k: dict(API) for k in raw}
prov["fire_risk_location"] = {"source": "repo:schedule.pdf"}
prov["fire_type_of_shop"] = {"source": "repo:schedule.pdf"}
prov["ref_no"] = {"source": "manual"}
# the API value displaced a documentary reading that DIFFERS
prov["date_of_intimation"] = {"source": "website_api", "displaced_value": "13-07-2026",
                              "displaced_provenance": {"source": "repo:intimation.pdf"}}
# ... and one that states the SAME date in another format
prov["date_of_survey"] = {"source": "website_api", "displaced_value": "2026-07-12",
                          "displaced_provenance": {"source": "repo:jir.pdf"}}
v = FII.canonical_view(raw, prov)
F = v["facts"]
ok(v["derived"] is True and v["version"] == FII.VIEW_VERSION, "A the view is derived and versioned")
e = F["date_of_intimation"]
ok(e["display_basis"] == "API_DISPLAYED" and e["verification"] == "CONFLICT" and e["value"] == "11-07-2026",
   "A API displayed + documentary rival -> CONFLICT, the API value still the display value")
ok(e["alternatives"] and e["alternatives"][0]["value"] == "13-07-2026" and e["alternatives"][0]["source"] == "repo:intimation.pdf",
   "A the documentary alternative is retained internally with its source")
ok(F["date_of_survey"]["verification"] == "CORROBORATED_BY_DOCUMENT", "A a matching documentary reading corroborates")
ok(F["date_of_loss"]["display_basis"] == "API_DISPLAYED" and F["date_of_loss"]["verification"] == "NOT_INDEPENDENTLY_VERIFIED",
   "A API_DISPLAYED alone is never a verification")
ok(not any(x["verification"] in ("VERIFIED", "SOURCE_EXACT") for x in F.values()), "A nothing is promoted to verified")
ok(F["ref_no"]["display_basis"] == "SURVEYOR_ENTERED" and F["ref_no"]["verification"] == "SURVEYOR_AUTHORITY",
   "A a surveyor value is the surveyor's authority")
ok(F["fire_risk_location"]["display_basis"] == "DOCUMENTARY", "A a documentary value stays documentary")
ok(F["insurer"]["verification"] == "MISSING" and F["insurer"]["display_basis"] == "NONE", "A an absent value is MISSING")
v2 = FII.canonical_view(dict(raw, insurer_claim_no="Awaited", fire_type_of_shop="To Be Filled By User"), prov)
ok(v2["facts"]["insurer_claim_no"]["verification"] == "MISSING" and v2["facts"]["fire_type_of_shop"]["verification"] == "MISSING",
   "A a placeholder ('Awaited', the red slot) is MISSING, never a value")
v3 = FII.canonical_view(dict(raw, _fact_conflicts="FACT_CONFLICT: date of loss 10-07-2026 (case record) / 09-07-2026 (claim form)"), prov)
ok(v3["facts"]["date_of_loss"]["verification"] == "CONFLICT" and v3["facts"]["date_of_loss"]["conflict_notes"],
   "A a reconciliation note puts the fact in CONFLICT")
v4 = FII.canonical_view(dict(raw, _fact_conflicts="FACT_CONFLICT: date of loss 10-07-2026 is used (superseded)"), prov)
ok(v4["facts"]["date_of_loss"]["verification"] != "CONFLICT", "A a settled note ('is used') is no open conflict")
ok(FII.canonical_view(raw, prov) == v, "A pure and deterministic")
for st, want in (("AUTHORITATIVE", True), ("VERIFIED", True), ("SOURCE_EXACT", True), ("AUTHORITY_REVIEW_REQUIRED", False),
                 ("STORE_VERSION_STALE", False), ("STALE", False), ("CONFLICTING", False), ("UNVERIFIED", False),
                 ("MISSING", False), ("", False), ("whatever", False)):
    ok(FII.gef_admissible(st) is want, "A GEF admission: %s -> %s" % (st or "<blank>", want))
cv = FII.canonical_view(dict(raw, _fire_documented_cause="short circuit / overheating of the motor",
                              _fire_ila_inspection_observations=json.dumps([
                                  {"document": "jir.pdf", "quote": "We observed that the fire originated near the panel."},
                                  {"document": "jir.pdf", "quote": "We observed soot on the walls."}]),
                              fire_newspaper_police_facts=json.dumps({"records": [
                                  {"grounded": True, "document": "fb.pdf", "kind": "fire_service_report", "source_role": "fire_service",
                                   "quote": "Fire Report No. 1 certifies the cause of fire under investigation"}]})), prov)["cause"]
ok(cv["reported"] == "Fire" and cv["documented"] == ["short circuit", "overheating of the motor"]
   and cv["observed_by_us"] == ["We observed that the fire originated near the panel."]
   and cv["authority_recorded"] and cv["authority_recorded"][0]["kind"] == "fire_service_report",
   "A cause kept apart by role: reported / documented / observed by us / authority recorded")
ok(cv["concluded"] is None and cv["status"] == "CONFLICTING_READINGS", "A no conclusion drawn; differing readings named")
ok(FII.canonical_view(raw, prov)["cause"]["status"] == "REPORTED_ONLY", "A only the case record's cause -> reported only")
ok({k for k, *_ in FIF.FIRE1_FACTS} >= {"insured", "insurer_claim_no", "policy_no", "policy_period", "type_of_policy",
                                        "date_of_loss", "fire_time_of_loss", "date_of_intimation", "date_of_survey",
                                        "location_of_loss", "cause_of_loss_brief", "_fire_documented_cause",
                                        "fire_risk_location", "fire_type_of_shop", "fire_si_rows", "fire_excess_rows",
                                        "policy_particulars", "affected_items_rows"},
   "A the field table covers identity / policy / loss / property / policy particulars")

# ── B: affected property ──────────────────────────────────────────────────────
print("B  affected property")
cls = lambda item, **k: FC.item_class(dict(item=item, **k))
for item, want, sub in (("RCC shed wall", "building", None), ("Motor 7.5 HP", "plant_machinery", None),
                        ("Cotton bales raw material", "stock", "raw_material"), ("WIP yarn (work in process)", "stock", "wip"),
                        ("Finished garments - finished goods", "stock", "finished_goods"), ("LT panel and cables", "electrical", None),
                        ("Office chairs and tables", "contents", None), ("Solar panels", "plant_machinery", None),
                        ("Misc. item", "UNRESOLVED", None)):
    c = cls(item)
    ok(c["class"] == want and c["subclass"] == sub, "B class of %r: %s/%s" % (item, c["class"], c["subclass"]))
ok(cls("Stock and motor")["class"] == "UNRESOLVED", "B two class words -> UNRESOLVED, never forced")
ok(FC.categories("LT panel") == ["plant/machinery"], "B categories() (approved purview text) unchanged")
rawi = dict(raw)
rawi["_fire_equipment_evidence"] = json.dumps({"source_rows": [
    {"item": "Ceiling fan", "quantity": "10", "unit": "Nos", "source_document": "claim.pdf"},
    {"item": "Ceiling fan", "quantity": "1", "unit": "set", "source_document": "jir.pdf"},
    {"item": "Motor", "quantity": "2 Nos", "source_document": "claim.pdf"},
    {"item": "Motor", "quantity": "2", "unit": "no.", "source_document": "jir.pdf"}]})
rawi["affected_items_rows"] = json.dumps([
    {"item": "Ceiling fan", "quantity": "10", "unit": "Nos", "specification": "1200 mm", "source_document": "claim.pdf",
     "condition_basis": "claimed_damaged"},
    {"item": "Motor", "quantity": "2", "unit": "Nos", "specification": "7.5 HP", "source_document": "jir.pdf",
     "damage_status": "OBSERVED_AFFECTED"},
    {"item": "Inverter", "quantity": "", "specification": "", "source_document": "claim.pdf", "group": "Godown — not physically verified"},
    {"item": "Compressor", "quantity": "1", "specification": "SN 1234", "source_document": "claim.pdf"}])
rawi["fire_spec_conflicts"] = "Motor: 7.5 HP (claim.pdf) / 10 HP (jir.pdf)"
rawi["_fact_conflicts"] = "IDENTIFIER_CONFLICT: Compressor serial SN 1234 (claim.pdf) / SN 1284 (jir.pdf)"
ua = FII.unit_ambiguities(rawi)
ok([a["item"] for a in ua] == ["Ceiling fan"], "B a different unit class across documents is ambiguous (fan), the same class is not (motor)")
iv = {r["item"]: r for r in FII.canonical_view(rawi, prov)["affected_items"]}
ok(iv["Ceiling fan"]["quantity_status"] == "NOT_ADMISSIBLE", "B an ambiguous quantity is NOT_ADMISSIBLE, never one count")
ok(iv["Motor"]["quantity_status"] == "AS_RECORDED" and iv["Inverter"]["quantity_status"] == "MISSING",
   "B quantity as recorded / missing (never a default 1)")
ok(iv["Motor"]["specification_status"] == "CONFLICT" and iv["Compressor"]["specification_status"] == "CONFLICT",
   "B a disputed rating / serial is a CONFLICT")
ok(iv["Motor"]["damage_basis"] == "observed_by_us" and iv["Ceiling fan"]["damage_basis"] == "claimed_or_informed_by_insured"
   and iv["Inverter"]["damage_basis"] == "not_physically_verified" and iv["Compressor"]["damage_basis"] == "basis_not_recorded",
   "B observed vs reported vs not physically verified kept apart")
ok(iv["Motor"]["source_document"] == "jir.pdf" and iv["Ceiling fan"]["class"]["class"] == "electrical",
   "B each row keeps its own source document and internal class")

# ── C: reliability findings ───────────────────────────────────────────────────
print("C  findings")


def codes(fs):
    return [f["code"] for f in fs]


rf = dict(raw)
rf[FII.VIEW_KEY] = json.dumps(FII.canonical_view(raw, prov))
fs = FII.reliability_findings([], rf)
api = [f for f in fs if f["code"] == "API_DOCUMENT_CONFLICT"]
ok(len(api) == 1 and api[0]["severity"] == "major" and "not thereby verified" in api[0]["detail"],
   "C an API value displayed over a differing document reading is a MAJOR release item")
rmiss = {k: v for k, v in raw.items() if k not in ("insured", "insurer_claim_no", "ref_no")}
pmiss = {k: v for k, v in prov.items() if k in rmiss}
fm = FII.reliability_findings([], dict(rmiss, **{FII.VIEW_KEY: json.dumps(FII.canonical_view(rmiss, pmiss))}))
sev = {f["values"][0]: f["severity"] for f in fm if f["code"] == "FACT_MISSING_PRIMARY"}
ok(sev.get("insured") == "critical" and sev.get("insurer_claim_no") == "major" and sev.get("ref_no") == "minor",
   "C a missing primary is named by its severity: %s" % sev)
ok("insurer" not in sev and "md_intimated_loss" not in sev, "C a red-slot field is not named twice")
ok(any(f["code"] == "PURVIEW_INPUT_NOT_ADMISSIBLE" and "insured" in f["values"] for f in fm),
   "C a purview subject resting on a missing input is named (insurable interest)")
fp = FII.reliability_findings([], dict(rmiss, **{FII.VIEW_KEY: json.dumps(FII.canonical_view(rmiss, pmiss))}),
                              protected_sections={"fire_pp_interest"})
ok(not any(f["code"] == "PURVIEW_INPUT_NOT_ADMISSIBLE" and "insured" in f["values"] for f in fp),
   "C a surveyor-typed purview subject is not named")
fdup = FII.reliability_findings([], dict(rf, _fact_conflicts="FACT_CONFLICT: date of intimation x",
                                         **{FII.VIEW_KEY: json.dumps(FII.canonical_view(raw, prov))}))
ok(len([f for f in fdup if f["code"] == "API_DOCUMENT_CONFLICT"]) == 1,
   "C API_DOCUMENT_CONFLICT only where no reconciliation note names the fact")
fu = FII.reliability_findings([], dict(rawi, **{FII.VIEW_KEY: json.dumps(FII.canonical_view(rawi, prov))}))
ok(any(f["code"] == "UNIT_AMBIGUOUS" and f["severity"] == "major" for f in fu), "C an ambiguous unit is a MAJOR release item")
SEC = [{"key": "circumstances", "kind": "paras", "paras": [
    "It was confirmed that the fire started in the store.",
    "The insured confirmed that the fire started at 5 AM.",
    "The fire brigade report states that the cause was confirmed as electrical.",
    "The cause is yet to be confirmed.", "The fire started in the store."]},
    {"key": "nature", "kind": "paras", "paras": ["It is established that the stock was destroyed."]},
    {"key": "observations", "kind": "paras", "paras": ["It was confirmed that the racks were burnt."]}]
rw = FII.role_word_findings(SEC)
got = sorted((f["section"], f["severity"], f["text"][:20]) for f in rw)
ok(("circumstances", "major", "It was confirmed tha") in got, "C unattributed 'confirmed' -> MAJOR")
ok(("circumstances", "minor", "The insured confirme") in got, "C 'the insured confirmed' -> MINOR (informed, not confirmed)")
ok(not any("fire brigade report" in f["text"] for f in rw), "C a fact attributed to an authority record is not named")
ok(not any("yet to be confirmed" in f["text"] for f in rw), "C a negated / pending word is not named")
ok(("nature", "major", "It is established th") in got, "C 'established' in Nature & Extent -> MAJOR")
ok(not FII.role_word_findings(SEC, protected_sections={"circumstances", "nature", "observations"}),
   "C a surveyor's own section is never checked")
ok(SEC[0]["paras"][0] == "It was confirmed that the fire started in the store.", "C the wording is never rewritten")

# ── D: section state ──────────────────────────────────────────────────────────
print("D  section state")
sections = [{"key": "circumstances", "paras": ["The fire started in the store."]},
            {"key": "newspaper_police", "paras": ["Police Report / GD / DDR / FIR", "The FIR records it."]},
            {"key": "purview", "subsections": [{"title": "CAUSE OF LOSS", "paras": ["c"]}, {"title": "POLICY VALIDITY", "paras": ["v"]}]}]
rs = dict(raw, source_revision="rev-1", narrative_asset="fire-n8:ILA")
ps = dict(prov, fire_circumstances={"source": "repo_narrative"})
st = FII.section_state(sections, rs, ps, findings=[{"code": "ROLE_WORD_MISMATCH", "section": "circumstances", "text": "x"}])
S = st["sections"]
ok(st["source_revision"] == "rev-1" and st["narrative_asset"] == "fire-n8:ILA" and st["derived"] is True,
   "D source revision + narrative asset recorded")
ok(set(S) >= {"circumstances", "newspaper_police", "fire_pp_cause", "fire_pp_validity"}, "D every narrative section + purview subject")
ok(S["circumstances"]["origin"] == "model" and S["fire_pp_validity"]["origin"] == "deterministic", "D origin model / deterministic")
ok(len(S["circumstances"]["open_review_ids"]) == 1 and not S["newspaper_police"]["open_review_ids"], "D open review ids per section")
ok(S["circumstances"]["text_sha"] == hashlib.sha256(json.dumps(["The fire started in the store."], ensure_ascii=False).encode()).hexdigest(),
   "D text hash of the section text")
st2 = FII.section_state(sections, dict(rs, date_of_loss="09-07-2026"), ps)
ok(st2["sections"]["fire_pp_validity"]["deps_fp"] != S["fire_pp_validity"]["deps_fp"]
   and st2["sections"]["newspaper_police"]["deps_fp"] == S["newspaper_police"]["deps_fp"],
   "D a changed fact moves only the dependants' fingerprint")
st3 = FII.section_state(sections, rs, dict(ps, fire_circumstances={"source": "manual"}))
ok(st3["sections"]["circumstances"]["origin"] == "surveyor", "D a surveyor edit is origin 'surveyor'")
ok(FII.section_state(sections, rs, ps, findings=[]) == FII.section_state(sections, rs, ps, findings=[]), "D deterministic")

# ── E: the REAL path ─────────────────────────────────────────────────────────
print("E  real path")


def render_text(H, rep):
    d, p = H.render(rep)
    return FX.flat(FX.docx_text(d)), FX.flat(FX.pdf_text(p))


def fnd(rep):
    return json.loads(rep["fire_ila"]["values"].get("_narrative_consistency") or "[]")


c = FX.fire_case()
c["fields"]["date_of_intimation"] = "05-11-2026"               # a document wrote another date ...
c["prov"]["date_of_intimation"] = {"source": "repo:" + FX.FIRE_MAIL_FILE, "replaced_value": "01-10-2026",
                                   "replaced_source": "website_api"}   # ... over the case record's
H = FX.Harness(c, "zqx_fire1_rel_a")
H.prepare_narrative()
n0 = len(c["router"].calls)
for _ in range(5):
    H.handed()
h0 = H.handed()
rep = H.generate(dict(h0))
dt, pt = render_text(H, rep)
ok(len(c["router"].calls) == n0 and FX.NET["calls"] == 0, "E GET / generation / render: zero provider calls")
ok("01-10-2026" in dt and "01-10-2026" in pt and "05-11-2026" not in dt and "05-11-2026" not in pt,
   "E the case record's value prints (API display precedence unchanged); the document's is not printed")
view = FII.canonical_view(rep["raw_fields"], rep["field_provenance"])
e = view["facts"]["date_of_intimation"]
ok(e["display_basis"] == "API_DISPLAYED" and e["verification"] == "CONFLICT"
   and any(a["value"] == "05-11-2026" for a in e["alternatives"]),
   "E the API value is displayed, NOT verified: CONFLICT with the documentary reading kept")
items = ER.release_items(rep["fire_ila"]["values"], fnd(rep))
ac = [i for i in items if i["code"] == "API_DOCUMENT_CONFLICT"]
ok(ac and ac[0]["severity"] == "major" and ac[0]["resolution"] == "confirmation",
   "E it is a MAJOR release item (FINAL waits for the surveyor's record)")
rel = rep.get("release") or {}
ri = [i for i in rel.get("review_items") or [] if i.get("code") == "API_DOCUMENT_CONFLICT"]
ok(ri and ri[0].get("status") not in ("resolved", "confirmed"), "E the generation's release record lists it open")
st = ER.confirmation_status({}, None, review=items)
ok(any(i.get("code") == "API_DOCUMENT_CONFLICT" for i in st["unresolved_review"]),
   "E the narrative release gate holds it unresolved (a FINAL issue is refused 409 NARRATIVE_REVIEW_REQUIRED)")
try:
    H.generate(dict(h0), finalize=True)
    final_ok = True
except Exception as ex:
    final_ok = getattr(ex, "status_code", None) != 409
ok(not final_ok, "E a FINAL issue is refused (409)")
purv = [s for s in rep["fire_ila"]["sections"] if s.get("key") == "purview"][0]
ok([x["title"] for x in purv["subsections"]] == ["CAUSE OF LOSS", "POLICY VALIDITY", "PLACE (RISK LOCATION)",
                                                 "PROPERTY (ITEM COVERED)", "RISK OCCUPANCY", "INSURABLE INTEREST"],
   "E the six purview subjects in their order: %s" % [x["title"] for x in purv["subsections"]])
for t in (dt, pt):
    for leak in ("fire1-view", "fire1-state", "display_basis", "NOT_INDEPENDENTLY_VERIFIED", "API_DOCUMENT_CONFLICT",
                 "FACT_MISSING_PRIMARY", "ROLE_WORD_MISMATCH", "deps_fp", "open_review_ids"):
        ok(leak not in t, "E no view / state / finding metadata printed: " + leak)
    ok(FX.flat(R.FIRE_DECLARATION[0]) in t and FX.flat(R.FIRE_DECLARATION[1]) in t, "E the DECLARATION prints verbatim")
    ok(FX.flat(R.FIRE_LOR_STATUS.split("{")[0]) in t, "E the STATUS sentence unchanged")
    ok(FX.flat(R.FIRE_PROVISION_TEXT.split("{")[0]) in t, "E the PROVISION sentence unchanged")
import docx as _docx                                   # noqa: E402
_d = _docx.Document(H.render(rep)[0])
_hdr = " ".join(p.text for s in _d.sections for part in (s.header, s.first_page_header) for p in part.paragraphs) + " ".join(
    c.text for s in _d.sections for part in (s.header, s.first_page_header) for t in part.tables for r in t.rows for c in r.cells)
ok("SYN/FIRE/QA/0001" in _hdr and "AKG/DL/" not in _hdr, "E the running header carries this claim's own reference only")
# report.py is pinned to its last REVIEWED state. FIRE-1 real-document generalization (2026-11-25)
# made two documented touches: the PDF Indic-script font run (_DEV_RUN_RE) and the Place purview's
# structured location comparison (evidence_normalize.compare_locations). Any other change fails here.
ok(hashlib.sha256((ROOT / "backend" / "api" / "report.py").read_bytes()).hexdigest()
   == "ce007e88bdb9b8b664fad472d30ff77ac8719278c8a5cbd81d0bd696d1000786", "E report.py untouched")
for f, sha in (("backend/rag/fire_fsr.py", "7fdd7d86243ae51b87f117182f746674e9779eb21bbe8efc46c0a785ccef6dac"),
               ("backend/rag/fire_fsr_render.py", "c092c7648fb4ebed2dd08b726ddaba5134eeb398e7c58fd346b08a09c1a7f789"),
               ("backend/data/templates/bajaj_fire_fsr.docx", "2786303740783cbf0a0ef3ecb87b0293e521984833542fc8872ba2b980cc40ef")):
    ok(hashlib.sha256((ROOT / f).read_bytes()).hexdigest() == sha, "E Bajaj FSR untouched: " + f)
ok("Flood due to Cyclone Arnab." in (ROOT / "backend" / "rag" / "fire_fsr.py").read_text(encoding="utf-8"),
   "E the Bajaj standard wording kept verbatim")
# section state over the SAVED report
ss = FII.section_state_of(rep)
ok(ss["sections"].get("circumstances", {}).get("origin") == "model" and ss["source_revision"] == str(rep["raw_fields"].get("source_revision") or ""),
   "E section state from the saved report (origin, source revision)")
ok(any(ss["sections"][k]["open_review_ids"] for k in ss["sections"]) or not items,
   "E open review ids bound to the release review ids")
# a stale echoed view never decides anything
pay = dict(h0)
fake = FII.canonical_view({}, {})
pay[FII.VIEW_KEY] = json.dumps(fake)               # says every fact is MISSING
rep_e = H.generate(pay)
ok(not any(f.get("code") == "FACT_MISSING_PRIMARY" and f.get("values") == ["insured"] for f in fnd(rep_e)),
   "E an echoed (stale) view is never read: recomputed from the field set")
# a manual edit prints as typed and is never re-checked for role words
pay = dict(h0)
pay["fire_circumstances"] = "It was confirmed by QATYPED that the fire started."
rep_m = H.generate(pay)
dtm, ptm = render_text(H, rep_m)
ok("It was confirmed by QATYPED that the fire started." in dtm and "QATYPED" in ptm, "E a surveyor's text prints as typed")
ok(not any(f.get("code") == "ROLE_WORD_MISMATCH" and "QATYPED" in str(f.get("text")) for f in fnd(rep_m)),
   "E the surveyor's own section is not re-worded or flagged by the role-word check")
# missing primary: named, nothing invented
c2 = FX.fire_case()
c2["fields"].pop("insurer_claim_no")
c2["prov"].pop("insurer_claim_no", None)
H2 = FX.Harness(c2, "zqx_fire1_rel_b")
H2.prepare_narrative()
rep2 = H2.generate(dict(H2.handed()))
dt2, pt2 = render_text(H2, rep2)
ok(any(f.get("code") == "FACT_MISSING_PRIMARY" and f.get("values") == ["insurer_claim_no"] and f.get("severity") == "major"
       for f in fnd(rep2)), "E a missing insurer claim number is a MAJOR release item")
ok("SYN-CLM-0001" not in dt2 and "SYN-CLM-0001" not in pt2, "E nothing invented in its place")
# no cross-claim contamination: two claims composed in turn
v_a = FII.canonical_view(rep["raw_fields"], rep["field_provenance"])
v_b = FII.canonical_view(rep2["raw_fields"], rep2["field_provenance"])
ok(v_a["facts"]["insurer_claim_no"]["value"] == "SYN-CLM-0001" and v_b["facts"]["insurer_claim_no"]["verification"] == "MISSING",
   "E each claim's view is its own (no state carried between claims)")
ok(FII.canonical_view(rep["raw_fields"], rep["field_provenance"]) == v_a, "E recomputing claim A after claim B is unchanged")
ok(FX.NET["calls"] == 0, "E zero network / provider calls overall")

print("fire-1 reliability: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(bool(FAILS))
