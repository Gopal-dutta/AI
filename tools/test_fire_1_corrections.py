"""FIRE-1 correction pass (2026-11-22): adversarial regressions for the independent review's findings.

  A  official-record identity comes from the SOURCE record's role, never from a sentence's words
  B  a verbatim quotation is bound to the SAME record its attribution names
  C  police intimation / request / pending registration vs a registered FIR / GD / DD / DDR
  D  observed damage vs an item merely seen / listed / not inspected
  E  every distinct incident record is kept (record identity, 'Report No.' never a fragment)
  F  section-state dependency fingerprints follow row content; deterministic origin
  G  the real path: a claim form that called the brigade never prints as the brigade's record
  H  final correction: addressee direction, named record identity, observer + object
  I  boundary correction: issuer direction, police record kind / name case / reference token, passive observer

Expected values are literal strings written here, never read from the implementation's constants.
Offline: scripted fixtures, zero provider / network calls.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from tools import _report_quality_fixture as FX  # noqa: E402

TMP = FX.tmpdir("fire1_corrections_")
FX.offline(TMP)

from backend.rag import fire_sections as FS  # noqa: E402
from backend.rag import narrative_guard as NG  # noqa: E402
from backend.rag import fire_ila_intelligence as FI  # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("  FAIL", msg)


FB_LABEL = "Fire Brigade Attendance / Incident Report"
FB_INTIMATION_LABEL = "Fire Brigade Intimation"
POLICE_LABEL = "Police Report / GD / DDR / FIR"
OFFICIAL = ("fire_service_report", "police_record", "panchanama", "local_authority", "other_official")


def located(docs):
    """{document: (doc_type, text)} -> the located records (one page each)."""
    pack = FS.evidence_pack({d: [(1, t)] for d, (_ty, t) in docs.items()}, {d: ty for d, (ty, _t) in docs.items()},
                            {d: "claim form" if ty == "CLAIM_FORM" else "" for d, (ty, _t) in docs.items()})
    return pack, FS.located_records(pack)


# ── A: official-record identity ───────────────────────────────────────────────
print("A  official-record identity")
NOT_FB = {
    "claim form calls the brigade": ("CLAIM_FORM", "I certify in this claim form that I called the fire brigade after the fire."),
    "witness says brigade attended": ("STATEMENT", "The witness stated that the fire brigade attended and doused the fire."),
    "survey quotes a call": ("JIR", "The insured reported that he called the fire brigade at 05:00 AM."),
    "application for a report": ("GENERAL", "To,\nThe Chief Fire Officer, Fire Station Sector 4\nSub: Request for issuance of "
                                            "fire report\nWe request you to issue the fire brigade report for our claim."),
    "report awaited": ("JIR", "The fire brigade report is awaited from the fire station."),
    "report not issued": ("GENERAL", "The fire brigade report has not been issued."),
    "report unavailable": ("GENERAL", "The fire brigade report is unavailable."),
    "tender mention": ("CLAIM_FORM", "Two fire tenders reached the site and doused the fire by 07:00 AM."),
    "stock register": ("GENERAL", "The insured's stock register records a fire brigade report was discussed."),
    "hearsay of fire officer": ("CLAIM_FORM", "The insured says the fire station officer told him that a short circuit "
                                              "caused the fire."),
}
for tag, doc in NOT_FB.items():
    pack, recs = located({"x.pdf": doc})
    kinds = [r["kind"] for r in recs]
    ok("fire_service_report" not in kinds, "A %s: never the fire brigade's record %s" % (tag, kinds))
    ok(not any("fire brigade's record" in r["narrative"].lower() for r in recs),
       "A %s: never attributed to the fire brigade's record" % tag)
    ok(FS.role_of(pack["source_roles"], "x.pdf", 1) != "fire_service", "A %s: the source is not a fire service record" % tag)
    for r in recs:
        ok(r["kind"] == "fire_service_intimation" and "fire brigade's" not in r["narrative"],
           "A %s: at most an intimation attributed to its own document" % tag)
_, cf = located({"cf.pdf": NOT_FB["claim form calls the brigade"]})
ok([r["narrative"] for r in cf] == ["The claim form states: “I certify in this claim form that I called the fire brigade "
                                   "after the fire.”"], "A the claim form's call is attributed to the claim form %s" % cf)

GENUINE = {
    "certificate": ("GENERAL", "FIRE SERVICE STATION FARIDABAD\nFire Report No. FS/FBD/412/2026\nCertified that fire "
                               "tenders attended the call received at 05:02 AM on 30-09-2026 at Plot 9, Sector 4."),
    "fire officer letterhead": ("GENERAL", "Government of Haryana\nOffice of the Chief Fire Officer\nFire Call No. 77/2026\n"
                                           "Certified that the fire call was attended at the premises at 05:10 AM."),
}
for tag, doc in GENUINE.items():
    pack, recs = located({"fb.pdf": doc})
    ok(FS.role_of(pack["source_roles"], "fb.pdf", 1) == "fire_service", "A genuine %s: source role is the fire service" % tag)
    ok([r["kind"] for r in recs] == ["fire_service_report"], "A genuine %s: accepted as the brigade's record %s"
       % (tag, [r["kind"] for r in recs]))
    ok(recs and recs[0]["narrative"].startswith("The fire brigade's record"), "A genuine %s: attributed to the brigade" % tag)

pack, recs = located({"pn.pdf": ("GENERAL", "Spot panchnama drawn up on 30-09-2026 in the presence of two witnesses "
                                            "recording burnt spare parts in the first floor store.")})
ok(FS.role_of(pack["source_roles"], "pn.pdf", 1) == "panchanama", "A a panchanama drawn up before witnesses keeps its role")

# the same words in two sources: role decides, never the words
q = "Certified that fire tenders attended the call received at 05:02 AM."
ok(FS.classify_record({"quote": q, "source_role": "fire_service"}) == "fire_service_report", "A words + fire service role -> report")
for role in ("party", "unknown", "", "police"):
    ok(FS.classify_record({"quote": q, "source_role": role}) not in OFFICIAL, "A the same words, role %r -> no official record" % role)
ok(FS.classify_record({"quote": q, "kind": "fire_service_report"}) not in OFFICIAL,
   "A a reader's proposal never supplies an official identity")
for role, quote in (("local_authority", "Report of the Tehsildar on the fire at the premises"),
                    ("other_official", "Inspection report of the Electrical Inspector after the fire"),
                    ("panchanama", "Spot panchnama drawn up in the presence of two witnesses")):
    ok(FS.classify_record({"quote": quote, "source_role": role}) in OFFICIAL, "A %s record with its role accepted" % role)
    ok(FS.classify_record({"quote": quote, "source_role": "party"}) == "unresolved",
       "A %s words in a party document -> unresolved (review)" % role)
fnd = FS.findings({FS.FACTS_KEY[FS.NEWS_KEY]: json.dumps({"records": [
    {"grounded": True, "document": "jir.pdf", "page": 1, "quote": "Fire Report No. FS/9 certifies the attendance",
     "narrative": "The joint inspection report records the fire report.", "source_role": "party"}]})})
src = [f for f in fnd if f["code"] == "INCIDENT_SOURCE_ROLE_UNRESOLVED"]
ok(len(src) == 1 and src[0]["severity"] == "major", "A an official-sounding passage of a party document is a MAJOR review item")

# ── B: verbatim quotation bound to its own record ──────────────────────────────
print("B  verbatim quotation binding")


def guard(line, passages, doc_types=None):
    ev = NG.Evidence(passages=passages, fire_ila=True, doc_types=doc_types or {})
    kept, recs = NG.guard_text(line, ev, set(), FS.NEWS_KEY)
    return kept, any("VERBATIM_RECORD_QUOTE" in str(r.get("reason")) for r in recs)


W = "The witness stated that he saw sparks near the panel."
for head in ("The Mumbai police FIR", "The police FIR", "The fire brigade's record", "The electrical inspector's official report",
             "The Tehsildar's record", "The OEM report"):
    line = head + ' states: "' + W + '"'
    kept, verbatim = guard(line, [("witness.pdf", 1, W)], {"witness.pdf": "STATEMENT"})
    ok(not verbatim, "B a witness passage never validates '%s'" % head)
    if head != "The OEM report":          # an OEM report is outside the incident section's record kinds
        ok(head not in kept, "B '%s' attribution of a witness passage is not printed" % head)
CF = "I certify in this claim form that I called the fire brigade after the fire."
kept, verbatim = guard("The fire brigade's record states: “%s”" % CF, [("cf.pdf", 1, CF)], {"cf.pdf": "CLAIM_FORM"})
ok(not verbatim and "fire brigade's record" not in kept, "B a claim form never validates 'the fire brigade's record states'")
JIR = "We observed soot deposits on the ceiling of the store room."
kept, verbatim = guard("The OEM's report states: “%s”" % JIR, [("jir.pdf", 1, JIR)], {"jir.pdf": "JIR"})
ok(not verbatim, "B a JIR passage never validates an OEM report attribution")
FBP = ("fb.pdf", 1, "FIRE SERVICE STATION FARIDABAD\nFire Report No. FS/1\nCertified that fire tenders attended the call.")
kept, verbatim = guard("The fire brigade's record (Fire Report No. FS/1) states: “Certified that fire tenders attended the call.”",
                       [FBP], {"fb.pdf": "GENERAL"})
ok(verbatim and "Certified that fire tenders attended the call." in kept, "B the right record + its exact quote stands")
kept, verbatim = guard("The fire brigade's record (Fire Report No. FS/99) states: “Certified that fire tenders attended the call.”",
                       [FBP], {"fb.pdf": "GENERAL"})
ok(not verbatim and "FS/99" not in kept, "B a reference number the record does not print fails")
kept, verbatim = guard("The fire brigade's record states: “Certified that fire tenders attended the call at 09:00.”",
                       [FBP], {"fb.pdf": "GENERAL"})
ok(not verbatim, "B words the record does not print fail")
FIRP = ("fir.pdf", 1, "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Sector 7.")
kept, verbatim = guard("The FIR states: “FIR No. 245/2026 registered at Police Station Sector 7.”", [FIRP], {"fir.pdf": "POLICE"})
ok(verbatim, "B a police FIR quoted from the FIR stands")
kept, verbatim = guard("The fire brigade's record states: “FIR No. 245/2026 registered at Police Station Sector 7.”",
                       [FIRP], {"fir.pdf": "POLICE"})
ok(not verbatim, "B a police record never validates a fire brigade attribution")
# the same sentence quoted in a JIR AND printed by the certificate: only the certificate's role binds
both = [("jir.pdf", 1, "Certified that fire tenders attended the call."), FBP]
kept, verbatim = guard("The fire brigade's record states: “Certified that fire tenders attended the call.”", both,
                       {"jir.pdf": "JIR", "fb.pdf": "GENERAL"})
ok(verbatim, "B the record that prints the words and carries the role binds the quote")
kept, verbatim = guard("The fire brigade's record states: “Certified that fire tenders attended the call.”", [both[0]],
                       {"jir.pdf": "JIR"})
ok(not verbatim, "B the JIR's copy alone never stands as the brigade's record")

# ── C: police intimation vs registered record ─────────────────────────────────
print("C  police intimation vs record")
for q, role in (("We requested the police to issue an FIR.", "police"),
                ("Application seeking registration of FIR is pending.", "police"),
                ("FIR yet to be registered; a complaint was given to the police.", "police"),
                ("An e-complaint was submitted to the police station.", "party"),
                ("We have applied to the police station for registration of a case.", "police")):
    k = FS.classify_record({"quote": q, "source_role": role})
    ok(k == "police_intimation", "C %r -> police intimation (got %s)" % (q, k))
    ok(FS.classify_record({"quote": q, "kind": "police_record", "source_role": role}) != "police_record",
       "C %r proposed as an FIR is refused" % q)
for q in ("FIR No. 245/2026 dated 30-09-2026 registered at Police Station Sector 7 under section 285 BNS",
          "GD Entry No. 31 dated 30-09-2026 records information of a fire", "DDR No. 12 recorded at the police station"):
    ok(FS.classify_record({"quote": q, "source_role": "police"}) == "police_record", "C actual record -> police record: %r" % q[:40])
    ok(FS.classify_record({"quote": q, "source_role": "party"}) != "police_record",
       "C the record's words in a party document are not the record: %r" % q[:40])
for role in ("police", "party", "unknown", "local_authority"):
    k = FS.classify_record({"quote": "The machinery is registered with the municipal corporation.", "source_role": role})
    ok(k not in ("police_record", "police_intimation"), "C municipal registration is never police (role %s: %s)" % (role, k))
ok(FS.classify_record({"quote": "The vehicle is registered under section 39 of the Motor Vehicles Act.", "source_role": "police"})
   != "police_record", "C 'registered' + a section of law without a police word is no FIR")

# ── D: observed vs reported damage ────────────────────────────────────────────
print("D  observed vs reported damage")
JD = {"jir.pdf": {"doc_type": "JIR", "fields": {}}}


def dmg(src, condition="burnt", docs=JD, doc="jir.pdf"):
    r = FI.damage_status({"item": "Pump", "quantity": "1", "condition": condition, "source_document": doc,
                          "source_text": src}, docs)
    return r, FI.canonical_view({"fire_item_rows_source": json.dumps([r])}, {})["affected_items"][0]["damage_basis"]


for src in ("We observed a pump listed in the inventory; its damage could not be inspected.",
            "The pump was seen in the store but could not be physically verified.",
            "Pump inaccessible due to debris; inspection pending.",
            "The motor is concealed inside the panel; damage could not be confirmed.",
            "Pump identified in the stock list; not physically verified."):
    r, basis = dmg(src)
    ok(r["damage_status"] != "OBSERVED_AFFECTED" and basis != "observed_by_us",
       "D %r -> never observed (%s / %s)" % (src[:45], r["damage_status"], basis))
    ok(not r["condition"].startswith("Observed"), "D %r -> the condition never reads 'Observed'" % src[:45])
    ok(basis == "not_physically_verified", "D %r -> not physically verified (%s)" % (src[:45], basis))
r, basis = dmg("We observed a pump listed in the inventory.")
ok(basis != "observed_by_us", "D item seen / listed is not damage observed (%s)" % basis)
r, basis = dmg("During our inspection we observed the pump burnt and the casing charred.")
ok(r["damage_status"] == "OBSERVED_AFFECTED" and basis == "observed_by_us", "D a JIR's damage observation is observed")
r, basis = dmg("", "completely burnt", {"cf.pdf": {"doc_type": "CLAIM_FORM"}}, "cf.pdf")
ok(basis == "claimed_or_informed_by_insured", "D an insured-only condition is claimed / reported (%s)" % basis)
r, basis = dmg("", "burnt", {"x.pdf": {"doc_type": "GENERAL"}}, "x.pdf")
ok(basis == "reported", "D a recorded condition with no observation is reported (%s)" % basis)
r1, _ = dmg("We observed a pump listed in the inventory; its damage could not be inspected.")
ok(FI.damage_status(r1, JD) == r1, "D idempotent")

# ── E: record identity ────────────────────────────────────────────────────────
print("E  record identity")
pack = FS.evidence_pack({"brigade.pdf": [
    (1, "Fire brigade Fire Report No. FB/01 records attendance at the first shed."),
    (2, "Fire brigade Fire Report No. FB/02 records attendance at the second shed on another day.")]},
    {"brigade.pdf": "GENERAL"})
recs = FS.located_records(pack)
ok(len(recs) == 2 and {r["page"] for r in recs} == {1, 2}, "E two brigade reports on two pages stay two (%d)" % len(recs))
ok(len({r["record_id"] for r in recs}) == 2, "E each with its own record identity")
ok(all("FB/0" in r["quote"] and "records attendance" in r["quote"] for r in recs),
   "E 'Report No.' never cuts the quote into a fragment: %s" % [r["quote"] for r in recs])
out = FS.compose_incident(FS.ground(recs, FS.passages(pack, FS.NEWS_KEY)), [])
ok("FB/01" in out and "FB/02" in out and out.count(FB_LABEL) == 1, "E both printed under ONE label")
pack = FS.evidence_pack({"twofb.pdf": [(1, "FIRE SERVICE STATION SECTOR 4\nFire Report No. FS/1 certifies attendance at shed A.\n"
                                          "Fire Report No. FS/2 certifies attendance at shed B.")]}, {"twofb.pdf": "GENERAL"})
ok(len(FS.located_records(pack)) == 2, "E two reports on ONE page with different reference numbers stay two")
firs = [{"kind": "police_record", "document": "fir.pdf", "page": 1, "found_page": 1, "grounded": True,
         "quote": "FIR No. 101/2026 registered at Police Station A", "narrative": "The FIR No. 101/2026 records the fire.",
         "source_role": "police"},
        {"kind": "police_record", "document": "fir.pdf", "page": 2, "found_page": 2, "grounded": True,
         "quote": "FIR No. 102/2026 registered at Police Station B", "narrative": "The FIR No. 102/2026 records the fire.",
         "source_role": "police"}]
out = FS.compose_incident(firs, [])
ok("101/2026" in out and "102/2026" in out and out.count(POLICE_LABEL) == 1, "E two FIRs stay two")
same = [dict(firs[0], narrative="The FIR is on file; its text is not in English and requires translation."),
        dict(firs[1], narrative="The FIR is on file; its text is not in English and requires translation.")]
ok(FS.compose_incident(same, []).count("requires translation") == 2, "E two records with the same wording stay two")
ok(FS.compose_incident([firs[0], dict(firs[0])], []).count("101/2026") == 1, "E the same record twice prints once")

# ── F: section state ──────────────────────────────────────────────────────────
print("F  section state")
SECS = [{"key": "nature", "paras": ["Items were affected."]}, {"key": "preamble", "paras": ["Preamble."]},
        {"key": "newspaper_police", "paras": ["Record."]}]


def state(rows, **extra):
    raw = dict({"fire_item_rows_source": json.dumps(rows)}, **extra)
    return FI.section_state(SECS, raw, {})["sections"]


base = state([{"item": "pump", "quantity": "1", "unit": "Nos."}])
ok(base["nature"]["deps_fp"] != state([{"item": "pump", "quantity": "99", "unit": "Nos."}])["nature"]["deps_fp"],
   "F quantity 1 -> 99 changes Nature & Extent's dependency fingerprint")
ok(base["nature"]["deps_fp"] != state([{"item": "pump", "quantity": "1", "unit": "Nos.", "specification": "5 HP"}])["nature"]["deps_fp"],
   "F a specification change changes it")
ok(base["nature"]["deps_fp"] != state([{"item": "pump", "quantity": "1", "unit": "Sets"}])["nature"]["deps_fp"],
   "F a unit change changes it")
ok(base["nature"]["deps_fp"] != state([{"item": "pump", "quantity": "1", "unit": "Nos.", "condition": "burnt"}])["nature"]["deps_fp"],
   "F a condition change changes it")
ok(base["nature"]["deps_fp"] == state([{"item": "pump", "quantity": "1", "unit": "Nos.", "specification": "—"}])["nature"]["deps_fp"],
   "F a blank placeholder cell is not content")
ok(base["nature"]["deps_fp"] == state([{"item": "pump", "quantity": "1", "unit": "Nos."}], md_intimated_loss="Rs. 5,000")["nature"]["deps_fp"],
   "F an unrelated fact leaves Nature & Extent's fingerprint unchanged")
ok(base["preamble"]["deps_fp"] == state([{"item": "pump", "quantity": "99", "unit": "Nos."}])["preamble"]["deps_fp"],
   "F an item change leaves the Preamble's fingerprint unchanged")
det = FI.section_state(SECS, {FS.FACTS_KEY[FS.NEWS_KEY]: json.dumps(
    {"records": [{"method": "deterministic_located_record", "grounded": True}]})}, {})["sections"]["newspaper_police"]
ok(det["origin"] == "deterministic", "F deterministic Incident Reporting origin = deterministic (%s)" % det["origin"])
mod = FI.section_state(SECS, {FS.FACTS_KEY[FS.NEWS_KEY]: json.dumps({"records": [{"grounded": True}]})}, {})["sections"]
ok(mod["newspaper_police"]["origin"] == "model", "F a model-written Incident Reporting stays model")
man = FI.section_state(SECS, {}, {FS.NEWS_KEY: {"source": "manual"}})["sections"]
ok(man["newspaper_police"]["origin"] == "surveyor", "F a surveyor's section stays surveyor")

# ── G: the real path ──────────────────────────────────────────────────────────
print("G  real path")


def case_with(docs, sid):
    c = FX.fire_case()
    for fn, (ty, txt) in docs.items():
        c["repo"]["documents"][fn] = {"doc_type": ty}
        c["repo"]["_cache_bundle"] += "\n===== DOCUMENT: %s (TYPE: %s) =====\n[p1]\n%s" % (fn, ty, txt)
    H = FX.Harness(c, sid)
    H.prepare_narrative()
    n = len(c["router"].calls)
    rep = H.generate(dict(H.handed()))
    d, p = H.render(rep)
    return c, n, rep, FX.flat(FX.docx_text(d)), FX.flat(FX.pdf_text(p))


c1, n1, rep1, dt1, pt1 = case_with({"claimant_form.pdf": ("CLAIM_FORM", CF)}, "zqx_fire1corr_claim_form")
sec = next(s for s in rep1["fire_ila"]["sections"] if s.get("key") == "newspaper_police")
body = "\n".join(sec.get("paras") or [])
ok(FB_LABEL not in body and "fire brigade's record" not in body.lower(),
   "G a claim form's call is never the brigade's record in the model: %r" % body[:200])
ok(FB_INTIMATION_LABEL in body and "The claim form states: “%s”" % CF in body,
   "G at most a Fire Brigade Intimation, attributed to the claim form: %r" % body[:200])
for t, name in ((dt1, "DOCX"), (pt1, "PDF")):
    ok("The fire brigade's record states" not in t and FX.flat(FB_LABEL) not in t,
       "G %s: no false Fire Brigade Attendance / Incident Report" % name)
ok(len(c1["router"].calls) == n1, "G generation + render make zero provider calls")
c2, n2, rep2, dt2, pt2 = case_with({"fb.pdf": GENUINE["certificate"]}, "zqx_fire1corr_certificate")
for t, name in ((dt2, "DOCX"), (pt2, "PDF")):
    ok(FX.flat(FB_LABEL) in t and FX.flat("Fire Report No. FS/FBD/412/2026") in t,
       "G %s: a genuine brigade certificate prints under its subsection" % name)
st2 = FI.section_state_of(rep2)["sections"]["newspaper_police"]
ok(st2["origin"] == "deterministic", "G the deterministic section's state origin is deterministic (%s)" % st2["origin"])
ok(FX.NET["calls"] == 0, "G zero network calls")

# ── H: FIRE-1 final correction (independent re-review 2026-11-23) ─────────────
print("H  final correction: direction, record identity, observer + object")
# H1 -- an application / letter addressed TO the fire brigade is never the brigade's record
CODEX_APPLICATION = ("Chief Fire Officer\nFire Station Sector 4\nSubject: Request for Fire Brigade report\n"
                     "Please issue the report for our claim.")
TO_AUTHORITY = {
    "codex application (no 'To' line)": CODEX_APPLICATION,
    "report not yet issued": "FIRE BRIGADE REPORT\nNot yet issued; application submitted.",
    "station letterhead asking for a report": "FIRE SERVICE STATION FARIDABAD\nApplication for issuance of a Fire Brigade "
                                              "report\nPlease provide the certificate.",
    "addressee block, no record": "Chief Fire Officer\nFire Station Sector 4\nThe fire occurred at Plot 9 on 30-09-2026.",
    "salutation to the officer": "Respected Sir,\nThe Station Fire Officer, Sector 4\nWe had a fire at our unit on 30-09-2026.",
    "email to the fire station": "To: Fire Station Sector 4\nSubject: Fire report for our claim\nKindly share the fire report.",
}
for tag, text in TO_AUTHORITY.items():
    pack, recs = located({"app.pdf": ("GENERAL", text)})
    ok(FS.role_of(pack["source_roles"], "app.pdf", 1) != "fire_service", "H1 %s: the source is not the brigade's record" % tag)
    ok(not any(r["kind"] == "fire_service_report" for r in recs), "H1 %s: no fire brigade record %s"
       % (tag, [r["kind"] for r in recs]))
    ok(not any("fire brigade's record" in r["narrative"].lower() for r in recs), "H1 %s: never attributed to it" % tag)
    ok(not any(r["quote"] in ("Chief Fire Officer", "FIRE BRIGADE REPORT") for r in recs),
       "H1 %s: a heading / addressee line is never quoted as a record" % tag)
for tag, doc in GENUINE.items():           # the FROM-authority records still stand
    pack, recs = located({"fb.pdf": doc})
    ok([r["kind"] for r in recs] == ["fire_service_report"], "H1 genuine %s still the brigade's record" % tag)
pack, recs = located({"fb.pdf": ("GENERAL", "FIRE SERVICE OCCURRENCE REPORT\nFire brigade Fire Report No. FB/02 "
                                            "records attendance at the premises.")})
ok([r["kind"] for r in recs] == ["fire_service_report"], "H1 an occurrence report stays the brigade's record")

c3, n3, rep3, dt3, pt3 = case_with({"application.pdf": ("GENERAL", CODEX_APPLICATION)}, "zqx_fire1final_application")
body3 = "\n".join(next(s for s in rep3["fire_ila"]["sections"] if s.get("key") == "newspaper_police").get("paras") or [])
ok(FB_LABEL not in body3 and "fire brigade's record" not in body3.lower(), "H1 real path model: %r" % body3[:200])
for t, name in ((dt3, "DOCX"), (pt3, "PDF")):
    ok("The fire brigade's record states" not in t and FX.flat(FB_LABEL) not in t and "“Chief Fire Officer”" not in t,
       "H1 %s: the application never prints as the Fire Brigade record" % name)
ok(len(c3["router"].calls) == n3, "H1 generation + render make zero provider calls")

# H2 -- a quotation stands only under the record that IS what the attribution names
W2 = "The witness stated that he saw sparks near the panel."
DELHI = ("delhi_fir.pdf", 1, "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Delhi.\n" + W2)
MUMBAI_ELSEWHERE = ("addr.pdf", 1, "The insured has its registered office at Andheri, Mumbai 400053.")
T2 = {"delhi_fir.pdf": "POLICE", "addr.pdf": "GENERAL"}
JIR2 = "We observed soot deposits on the ceiling of the store room."
CERT = ("fb.pdf", 1, "FIRE SERVICE STATION FARIDABAD\nFire Report No. FS/1\nCertified that fire tenders attended the call.")
CF2 = ("cf.pdf", 1, CF)
REJECT = {
    "witness -> police FIR": ('The police FIR states: "%s"' % W2, [("w.pdf", 1, W2)], {"w.pdf": "STATEMENT"}),
    "Delhi FIR -> Mumbai FIR": ('The Mumbai police FIR states: "%s"' % W2, [DELHI], T2),
    "Delhi FIR -> Mumbai FIR (Mumbai elsewhere on file)": ('The Mumbai police FIR states: "%s"' % W2, [DELHI, MUMBAI_ELSEWHERE], T2),
    "Delhi FIR -> Mumbai FIR, unquoted": ("The Mumbai police FIR records that a fire occurred at the premises.",
                                          [DELHI, MUMBAI_ELSEWHERE], T2),
    "claim form -> fire brigade report": ("The fire brigade's record states: “%s”" % CF, [CF2], {"cf.pdf": "CLAIM_FORM"}),
    "JIR -> OEM report": ('The OEM report states: "%s"' % JIR2, [("jir.pdf", 1, JIR2)], {"jir.pdf": "JIR"}),
    "JIR -> OEM's report": ("The OEM's report states: “%s”" % JIR2, [("jir.pdf", 1, JIR2)], {"jir.pdf": "JIR"}),
    "JIR -> OEM report, unquoted": ("The OEM report states that soot deposits were observed on the ceiling.",
                                    [("jir.pdf", 1, JIR2)], {"jir.pdf": "JIR"}),
    "wrong FIR number": ('The police FIR (FIR No. 999/2026) states: "%s"' % W2, [DELHI], T2),
    "wrong fire report number": ("The fire brigade's record (Fire Report No. FS/9) states: “Certified that fire tenders "
                                 "attended the call.”", [CERT], {"fb.pdf": "GENERAL"}),
    "right role, wrong named authority": ("The Gurugram fire brigade's record states: “Certified that fire tenders "
                                          "attended the call.”", [CERT, MUMBAI_ELSEWHERE], {"fb.pdf": "GENERAL", "addr.pdf": "GENERAL"}),
}
for tag, (line, passages, types) in REJECT.items():
    kept, verbatim = guard(line, passages, types)
    ok(not verbatim and not kept.strip(), "H2 %s: rejected (kept %r)" % (tag, kept[:80]))
ACCEPT = {
    "correct FIR identity + quote": ('The Delhi Police FIR states: "%s"' % W2, [DELHI, MUMBAI_ELSEWHERE], T2),
    "correct FIR number + quote": ('The police FIR (FIR No. 245/2026) states: "%s"' % W2, [DELHI], T2),
    "correct brigade identity + quote": ("The fire brigade's record (Fire Report No. FS/1) states: “Certified that fire "
                                         "tenders attended the call.”", [CERT], {"fb.pdf": "GENERAL"}),
    "correct Faridabad brigade + quote": ("The Faridabad fire brigade's record states: “Certified that fire tenders "
                                          "attended the call.”", [CERT], {"fb.pdf": "GENERAL"}),
    "JIR quoted as the JIR": ("The joint inspection report states: “%s”" % JIR2, [("jir.pdf", 1, JIR2)], {"jir.pdf": "JIR"}),
}
for tag, (line, passages, types) in ACCEPT.items():
    kept, verbatim = guard(line, passages, types)
    ok(verbatim and kept.strip() == line, "H2 %s: accepted verbatim (kept %r)" % (tag, kept[:80]))
kept, _ = guard("The OEM report states: “%s”" % JIR2, [("oem.pdf", 1, "OEM SERVICE REPORT\n" + JIR2)], {"oem.pdf": "GENERAL"})
ok(kept.strip(), "H2 an OEM report's own words under the OEM report stand")


class _IncidentRouter(FX.ScriptRouter):
    """The Incident Reporting section's reply is scripted (the reader's false attribution); every
    other job keeps the fixture's scripted answer. Zero network."""

    def __init__(self, answer):
        super().__init__()
        self.answer = answer

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        if "'NEWSPAPER CUTTING / POLICE REPORT' section" in str(prompt):
            self.calls.append({"task": task})
            return json.dumps(self.answer)
        return super().cached_complete(prompt, cache_context, task, max_tokens, system, **kw)


for tag, narrative in (("mumbai", 'The Mumbai police FIR states: "%s"' % W2), ("delhi", 'The Delhi Police FIR states: "%s"' % W2)):
    c = FX.fire_case()
    c["repo"]["documents"]["delhi_fir.pdf"] = {"doc_type": "POLICE"}
    c["repo"]["_cache_bundle"] += ("\n===== DOCUMENT: delhi_fir.pdf (TYPE: POLICE) =====\n[p1]\nFIRST INFORMATION REPORT\n"
                                   "FIR No. 245/2026 registered at Police Station Delhi.\n" + W2)
    c["router"] = _IncidentRouter({"records": [{"kind": "police_record", "type": "police", "document": "delhi_fir.pdf",
                                                "page": 1, "quote": W2, "narrative": narrative}], "paragraphs": []})
    H = FX.Harness(c, "zqx_fire1final_fir_" + tag)
    H.prepare_narrative()
    n = len(c["router"].calls)
    rep = H.generate(dict(H.handed()))
    d, p = H.render(rep)
    dt, pt = FX.flat(FX.docx_text(d)), FX.flat(FX.pdf_text(p))
    for t, name in ((dt, "DOCX"), (pt, "PDF")):
        if tag == "mumbai":
            ok("The Mumbai police FIR states" not in t, "H2 %s: the Delhi FIR never prints as a Mumbai FIR" % name)
        else:
            ok(FX.flat("The Delhi Police FIR states") in t, "H2 %s: the correctly attributed Delhi FIR prints" % name)
    ok(len(c["router"].calls) == n, "H2 %s generation + render make zero provider calls" % tag)

# H3 -- our observation needs BOTH our observer and the physical damage as the observed object
H3 = (
    ("insured observed damage", "The insured informed us that he observed damage to the pump.", False,
     "claimed_or_informed_by_insured"),
    ("witness observed damage", "The witness observed damage to the pump.", False, "reported"),
    ("guard saw it burning", "The security guard told us he saw the pump burning.", False, "reported"),
    ("inventory list observed", "We observed the inventory list of damaged pumps.", False, "reported"),
    ("photographs observed", "We observed photographs showing damage to the pump.", False, "reported"),
    ("damage as shown in photographs", "We observed damage to the pump as shown in the photographs.", False, "reported"),
    ("our physical observation", "During our inspection, we observed the pump casing in burnt and melted condition.", True,
     "observed_by_us"),
    ("found during inspection", "During inspection we found the motor winding charred.", True, "observed_by_us"),
    ("not inspected", "Damage to the pump could not be physically inspected.", False, "not_physically_verified"),
)
for tag, src, observed, want in H3:
    r, basis = dmg(src)
    ok((r["damage_status"] == "OBSERVED_AFFECTED") is observed and basis == want,
       "H3 %s -> %s (got %s / %s)" % (tag, want, r["damage_status"], basis))
    ok(r["condition"].startswith("Observed") is observed, "H3 %s: condition %r" % (tag, r["condition"]))
r = FI.damage_status({"item": "Pump", "quantity": "1", "condition": "burnt", "source_document": "jir.pdf",
                      "verification_status": "PHYSICALLY_VERIFIED", "source_text": "We observed the inventory list."}, JD)
ok(r["damage_status"] == "PHYSICALLY_VERIFIED", "H3 an explicit surveyor verification status stays valid")
for tag, src, want_cond, want_basis in (("reported_observation", "The insured informed us that he observed damage to the pump.",
                                         "Observed: burnt", "observed_by_us"),
                                        ("inventory", "We observed the inventory list of damaged pumps.", "Observed: burnt",
                                         "observed_by_us"),
                                        ("physical", "During our inspection, we observed the pump casing in burnt and melted "
                                                     "condition.", None, None)):
    # the independent review's own path: enrich -> compose_fire_ila -> both renderers
    import copy
    from backend.api import report as R
    c = FX.fire_case()
    fn = "review_jir.pdf"
    row = {"row_id": "review_pump", "item": "Review Pump", "quantity": "1", "unit": "No.", "condition": "burnt",
           "source_document": fn, "source_text": src}
    c["repo"]["documents"][fn] = {"doc_type": "JIR"}
    f, p = copy.deepcopy(c["fields"]), copy.deepcopy(c["prov"])
    f["fire_item_rows_source"] = json.dumps([row])
    p["fire_item_rows_source"] = {"source": "repo:" + fn}
    for key in ("affected_items_rows", "fire_affected_items"):
        f.pop(key, None)
        p.pop(key, None)
    f, p = FI.enrich(f, p, c["repo"], pages=[(fn, 1, src)])
    rep = {"raw_fields": f, "field_provenance": p, "department": "Fire", "report_type": "ILA", "sub_type": "Fire",
           "generated_at": "23-11-2026"}
    rep["fire_ila"] = R.compose_fire_ila(rep)
    d = R._render_docx(copy.deepcopy(rep), "zqx_fire1final_damage_" + tag)
    pdf = R._render_pdf(copy.deepcopy(rep), "zqx_fire1final_damage_" + tag)
    dt, pt = FX.flat(FX.docx_text(d)), FX.flat(FX.pdf_text(pdf))
    ok("Review Pump" in dt and "Review Pump" in pt, "H3 %s: the item prints in DOCX + PDF" % tag)
    canon = [x for x in FI.canonical_view(f, p)["affected_items"] if x.get("item") == "Review Pump"]
    if want_cond:
        ok(want_cond not in dt and want_cond not in pt, "H3 %s: DOCX / PDF never print %r" % (tag, want_cond))
        ok(canon and all(x["damage_basis"] != want_basis for x in canon), "H3 %s: canonical basis is not %s (%s)"
           % (tag, want_basis, [x["damage_basis"] for x in canon]))
    else:
        ok(canon and all(x["damage_basis"] == "observed_by_us" for x in canon),
           "H3 a genuine physical observation stays observed_by_us (%s)" % [x["damage_basis"] for x in canon])
        ok("Observed: burnt" in dt and "Observed: burnt" in pt, "H3 the genuine observation prints 'Observed' in DOCX + PDF")
ok(FX.NET["calls"] == 0, "H zero network calls")

# ── I: FIRE-1 boundary correction (independent acceptance review 2026-11-23) ──
print("I  boundary correction: source direction, police record kind / name case / reference token, passive observer")
# I1 -- an official role needs affirmative evidence the page was ISSUED BY the authority; a title alone never
CODEX_INSURED_EMAIL = ("Fire Brigade attendance report\nFrom: Insured\nOur email refers to the fire brigade report and "
                       "attendance at the insured premises.")
NOT_ISSUED_BY_AUTHORITY = {
    "codex: CORRESPONDENCE, From: Insured, brigade title": ("CORRESPONDENCE", CODEX_INSURED_EMAIL),
    "codex: CORRESPONDENCE, From: Insured, discussed attendance": (
        "CORRESPONDENCE", "Fire Brigade attendance report\nFrom: Insured\nWe discussed the fire brigade attendance at our premises."),
    "From: Insured + Subject: brigade report": (
        "CORRESPONDENCE", "From: Insured\nSubject: Fire Brigade attendance report\nThe fire tenders attended at 05:10 AM."),
    "insured email forwarding the report": (
        "CORRESPONDENCE", "---------- Forwarded message ----------\nFire Brigade attendance report\nFire Report No. FB/77/2026\n"
                          "Certified that fire tenders attended the premises."),
    "broker email: please find attached": (
        "GENERAL", "From: ABC Insurance Brokers Pvt. Ltd.\nPlease find attached Fire Brigade report for the claim."),
    "broker covering line, no sender line": ("GENERAL", "Fire Brigade Report\nPlease find attached the fire brigade report."),
    "covering letter headed Fire Brigade Report": (
        "CORRESPONDENCE", "Fire Brigade Report\nDear Sir,\nWe enclose the fire brigade report for your reference."),
    "correspondence quoting the authority record": (
        "CORRESPONDENCE", "Fire Service Certificate\nFrom: AKG Surveyors\nThe Fire Report No. FS/12/2026 states that the "
                          "fire tenders attended the premises."),
    "CORRESPONDENCE, title only, no sender": (
        "CORRESPONDENCE", "Fire Brigade attendance report\nThe fire brigade attended the premises."),
    "title only, no issuing structure": ("GENERAL", "FIRE BRIGADE ATTENDANCE REPORT\nThe fire brigade attended the premises."),
    "insured forwards the FIR (POLICE type)": ("POLICE", "From: Insured\nPlease find attached the FIR copy for the claim."),
}
for tag, (ty, text) in NOT_ISSUED_BY_AUTHORITY.items():
    pack, recs = located({"x.pdf": (ty, text)})
    role = FS.role_of(pack["source_roles"], "x.pdf", 1)
    ok(role not in ("fire_service", "police"), "I1 %s: never an authority's own record (role %s)" % (tag, role))
    ok(not any(r["kind"] in ("fire_service_report", "police_record") for r in recs),
       "I1 %s: no official record kind %s" % (tag, [r["kind"] for r in recs]))
    ok(not any("fire brigade's record" in r["narrative"].lower() or "police record" in r["narrative"].lower() for r in recs),
       "I1 %s: never attributed to the authority" % tag)
ISSUED_BY_AUTHORITY = {
    "official fire brigade certificate": ("GENERAL", "FIRE SERVICE STATION FARIDABAD\nFire Report No. FS/FBD/412/2026\n"
                                                     "Certified that fire tenders attended the call at Plot 9."),
    "fire station occurrence report": ("GENERAL", "FIRE SERVICE OCCURRENCE REPORT\nFire Report No. FB/02 records fire brigade "
                                                  "attendance at the premises."),
    "fire service attendance report": ("GENERAL", "DELHI FIRE SERVICE\nATTENDANCE REPORT\nFire Call No. 45/2026\nCertified that "
                                                  "the fire tenders attended the premises at 05:10 AM."),
    "fire officer-issued communication": ("GENERAL", "From: Station Fire Officer, Fire Station Sector 4\nRef No. FS/S4/77/2026\n"
                                                     "This is to certify that the fire tenders attended the premises."),
}
for tag, (ty, text) in ISSUED_BY_AUTHORITY.items():
    pack, recs = located({"fb.pdf": (ty, text)})
    ok(FS.role_of(pack["source_roles"], "fb.pdf", 1) == "fire_service", "I1 genuine %s: the fire service's own record" % tag)
    ok([r["kind"] for r in recs] == ["fire_service_report"], "I1 genuine %s: the brigade's record %s"
       % (tag, [r["kind"] for r in recs]))
for tag, (ty, text) in {"FIR": ("POLICE", "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Delhi."),
                        "GD": ("GENERAL", "GENERAL DIARY\nGD Entry No. 12/2026 recorded at Police Station Delhi."),
                        "DD": ("GENERAL", "DAILY DIARY\nDD Entry No. 31/2026 recorded at Police Station Delhi."),
                        "DDR": ("GENERAL", "DDR No. 8/2026 recorded at Police Station Delhi.")}.items():
    pack, _r = located({"p.pdf": (ty, text)})
    ok(FS.role_of(pack["source_roles"], "p.pdf", 1) == "police", "I1 genuine police %s: the police's own record" % tag)
cI1, nI1, repI1, dtI1, ptI1 = case_with({"insured_email.pdf": ("CORRESPONDENCE", CODEX_INSURED_EMAIL)},
                                         "zqx_fire1bnd_insured_email")
bodyI1 = "\n".join(next(s for s in repI1["fire_ila"]["sections"] if s.get("key") == "newspaper_police").get("paras") or [])
ok(FB_LABEL not in bodyI1 and "fire brigade's record" not in bodyI1.lower(), "I1 real path model: %r" % bodyI1[:200])
for t, name in ((dtI1, "DOCX"), (ptI1, "PDF")):
    ok("The fire brigade's record states" not in t and FX.flat(FB_LABEL) not in t,
       "I1 %s: the insured's correspondence never prints as the Fire Brigade's record" % name)
ok(len(cI1["router"].calls) == nI1, "I1 generation + render make zero provider calls")

# I2 -- record KIND, named identity in ANY case and WHOLE reference tokens, all on ONE record
WQ = "The witness stated that he saw sparks near the panel."
FIR_D = ("fir.pdf", 1, "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Delhi.\n" + WQ)
FIR_SLASH = ("fir.pdf", 1, "FIRST INFORMATION REPORT\nFIR/245/2026 registered at Police Station Delhi.\n" + WQ)
FIR_300 = ("fir.pdf", 1, "FIRST INFORMATION REPORT\nFIR No. 300/2026 registered at Police Station Delhi.\n" + WQ)
GD_D = ("gd.pdf", 1, "GENERAL DIARY\nGD Entry No. 245/2026 recorded at Police Station Delhi.\n" + WQ)
DD_D = ("dd.pdf", 1, "DAILY DIARY\nDD Entry No. 245/2026 recorded at Police Station Delhi.\n" + WQ)
DDR_D = ("ddr.pdf", 1, "DDR No. 245/2026 recorded at Police Station Delhi.\n" + WQ)
UNRELATED = ("letter.pdf", 1, "Our letter reference 245/2026 regarding the claim.")
PT = {"fir.pdf": "POLICE", "gd.pdf": "POLICE", "dd.pdf": "POLICE", "ddr.pdf": "POLICE", "letter.pdf": "GENERAL"}
REJECT_I2 = {
    "GD -> FIR": ('The Delhi Police FIR states: "%s"' % WQ, [GD_D]),
    "DD -> FIR": ('The Delhi Police FIR states: "%s"' % WQ, [DD_D]),
    "DDR -> FIR": ('The Delhi Police FIR states: "%s"' % WQ, [DDR_D]),
    "FIR -> GD": ('The Delhi Police GD entry states: "%s"' % WQ, [FIR_D]),
    "Delhi FIR -> Mumbai FIR": ('The Mumbai police FIR states: "%s"' % WQ, [FIR_D]),
    "Delhi FIR -> mumbai FIR": ('The mumbai police FIR states: "%s"' % WQ, [FIR_D]),
    "Delhi FIR -> MUMBAI FIR": ('The MUMBAI police FIR states: "%s"' % WQ, [FIR_D]),
    "FIR 245/2026 -> FIR No. 45/2026": ('The Delhi Police FIR (FIR No. 45/2026) states: "%s"' % WQ, [FIR_D]),
    "FIR/245/2026 -> FIR/45/2026": ('The Delhi Police FIR (FIR/45/2026) states: "%s"' % WQ, [FIR_SLASH]),
    "correct quote, wrong record kind (GD + FIR + quote)": ('The police FIR states: "%s"' % WQ, [GD_D]),
    "correct identifier in an unrelated document": ('The Delhi Police FIR (FIR No. 245/2026) states: "%s"' % WQ,
                                                    [FIR_300, UNRELATED]),
    "ordinary path: GD -> FIR": ("The Delhi Police FIR records that the witness saw sparks near the panel.", [GD_D]),
    "ordinary path: DD -> FIR": ("The Delhi Police FIR records that the witness saw sparks near the panel.", [DD_D]),
    "ordinary path: mumbai FIR": ("The mumbai police FIR records that the witness saw sparks near the panel.", [FIR_D]),
    "ordinary path: 45/2026": ("The Delhi Police FIR (FIR No. 45/2026) records that the witness saw sparks near the panel.",
                               [FIR_D]),
}
for tag, (line, passages) in REJECT_I2.items():
    kept, verbatim = guard(line, passages, PT)
    ok(not verbatim and not kept.strip(), "I2 %s: rejected (kept %r)" % (tag, kept[:80]))
ACCEPT_I2 = {
    "actual FIR -> FIR": ('The Delhi Police FIR states: "%s"' % WQ, [FIR_D]),
    "actual GD -> GD": ('The Delhi Police GD entry states: "%s"' % WQ, [GD_D]),
    "actual DD -> DD": ('The Delhi Police DD entry states: "%s"' % WQ, [DD_D]),
    "actual DDR -> DDR": ('The Delhi Police DDR states: "%s"' % WQ, [DDR_D]),
    "authority in lower case": ('The delhi police FIR states: "%s"' % WQ, [FIR_D]),
    "authority in upper case": ('The DELHI police FIR states: "%s"' % WQ, [FIR_D]),
    "exact full reference token": ('The Delhi Police FIR (FIR No. 245/2026) states: "%s"' % WQ, [FIR_D]),
    "same reference, other print form": ('The Delhi Police FIR (FIR/245/2026) states: "%s"' % WQ, [FIR_D]),
}
for tag, (line, passages) in ACCEPT_I2.items():
    kept, verbatim = guard(line, passages, PT)
    ok(verbatim and kept.strip() == line, "I2 %s: accepted verbatim (kept %r)" % (tag, kept[:80]))
evI2 = NG.Evidence(passages=[GD_D], fire_ila=True, doc_types=PT)
ok(NG._record_binding("Delhi Police GD entry", None, evI2) is None, "I2 binding: a GD binds a GD subject")
ok(NG._record_binding("Delhi Police FIR", None, evI2) is not None, "I2 binding: a GD never binds an FIR subject")
for tag, narrative in (("gd_as_fir", 'The Delhi Police FIR states: "%s"' % WQ),
                       ("lowercase_mumbai", 'The mumbai police FIR states: "%s"' % WQ),
                       ("uppercase_mumbai", 'The MUMBAI police FIR states: "%s"' % WQ),
                       ("short_reference", 'The Delhi Police FIR (FIR No. 45/2026) states: "%s"' % WQ),
                       ("gd_as_gd", 'The Delhi Police GD entry states: "%s"' % WQ)):
    src_doc = GD_D if tag.startswith("gd_") else FIR_D
    c = FX.fire_case()
    c["repo"]["documents"][src_doc[0]] = {"doc_type": "POLICE"}
    c["repo"]["_cache_bundle"] += "\n===== DOCUMENT: %s (TYPE: POLICE) =====\n[p1]\n%s" % (src_doc[0], src_doc[2])
    c["router"] = _IncidentRouter({"records": [{"kind": "police_record", "type": "police", "document": src_doc[0],
                                                "page": 1, "quote": WQ, "narrative": narrative}], "paragraphs": []})
    H = FX.Harness(c, "zqx_fire1bnd_" + tag)
    H.prepare_narrative()
    n = len(c["router"].calls)
    rep = H.generate(dict(H.handed()))
    d, p = H.render(rep)
    attribution = FX.flat(narrative.split(" states:")[0])
    for t, name in ((FX.flat(FX.docx_text(d)), "DOCX"), (FX.flat(FX.pdf_text(p)), "PDF")):
        if tag == "gd_as_gd":
            ok(attribution in t, "I2 %s %s: the correctly named GD entry prints" % (tag, name))
        else:
            ok(attribution not in t, "I2 %s %s: the false attribution %r never prints" % (tag, name, attribution))
    ok(len(c["router"].calls) == n, "I2 %s generation + render make zero provider calls" % tag)

# I3 -- the ACTOR of the observation controls; a survey-context phrase never overrides a named actor
I3 = (
    ("passive OEM", "During our survey, damage to the pump was observed by the OEM.", False, "reported"),
    ("passive repairer", "During our inspection, the pump was found burnt by the repairer.", False, "reported"),
    ("passive insured", "Damage was noticed by the insured during our visit.", False, "claimed_or_informed_by_insured"),
    ("active repairer during our inspection", "During our inspection, the repairer observed burnt winding.", False, "reported"),
    ("guard showed us", "The security guard showed us the damaged panel.", False, "reported"),
    ("OEM confirmed", "The OEM confirmed the motor was burnt.", False, "reported"),
    ("photographs showed", "Photographs showed the equipment burnt.", False, "reported"),
    ("passive technician", "The motor was seen burnt by the technician during our visit.", False, "reported"),
    ("AKG active, survey", "During our survey, we observed the motor winding charred.", True, "observed_by_us"),
    ("AKG active, inspection", "During our inspection, we found the pump casing burnt and melted.", True, "observed_by_us"),
    ("AKG physical verification", "We physically verified the panel in damaged condition.", True, "observed_by_us"),
    ("AKG passive by us", "Damage to the pump was observed by us during the survey.", True, "observed_by_us"),
)
for tag, src, observed, want in I3:
    r, basis = dmg(src)
    ok((r["damage_status"] == "OBSERVED_AFFECTED") is observed and basis == want,
       "I3 %s -> %s (got %s / %s)" % (tag, want, r["damage_status"], basis))
    ok(r["condition"].startswith("Observed") is observed, "I3 %s: condition %r" % (tag, r["condition"]))


def damage_render(tag, src):
    import copy
    from backend.api import report as R
    c = FX.fire_case()
    fn = "review_jir.pdf"
    row = {"row_id": "review_pump", "item": "Review Pump", "quantity": "1", "unit": "No.", "condition": "burnt",
           "source_document": fn, "source_text": src}
    c["repo"]["documents"][fn] = {"doc_type": "JIR"}
    f, pv = copy.deepcopy(c["fields"]), copy.deepcopy(c["prov"])
    f["fire_item_rows_source"] = json.dumps([row])
    pv["fire_item_rows_source"] = {"source": "repo:" + fn}
    for key in ("affected_items_rows", "fire_affected_items"):
        f.pop(key, None)
        pv.pop(key, None)
    f, pv = FI.enrich(f, pv, c["repo"], pages=[(fn, 1, src)])
    rep = {"raw_fields": f, "field_provenance": pv, "department": "Fire", "report_type": "ILA", "sub_type": "Fire",
           "generated_at": "23-11-2026"}
    rep["fire_ila"] = R.compose_fire_ila(rep)
    rows = json.loads(rep["fire_ila"]["values"]["affected_items_rows"])
    d = R._render_docx(copy.deepcopy(rep), "zqx_fire1bnd_damage_" + tag)
    pdf = R._render_pdf(copy.deepcopy(rep), "zqx_fire1bnd_damage_" + tag)
    canon = [x["damage_basis"] for x in FI.canonical_view(f, pv)["affected_items"] if x.get("item") == "Review Pump"]
    return rows, canon, FX.flat(FX.docx_text(d)), FX.flat(FX.pdf_text(pdf))


for tag, src, observed, want in (
        ("passive_oem", "During our survey, damage to the pump was observed by the OEM.", False, "reported"),
        ("passive_repairer", "During our inspection, the pump was found burnt by the repairer.", False, "reported"),
        ("passive_insured", "Damage was noticed by the insured during our visit.", False, "claimed_or_informed_by_insured"),
        ("akg_active", "During our survey, we observed the motor winding charred.", True, "observed_by_us"),
        ("akg_verified", "We physically verified the panel in damaged condition.", True, "observed_by_us")):
    rows, canon, dt, pt = damage_render(tag, src)
    conds = [str(x.get("condition") or "") for x in rows if "Review Pump" in json.dumps(x)]
    ok(canon == [want], "I3 %s: canonical basis %s (got %s)" % (tag, want, canon))
    ok(conds and all(x.startswith("Observed") is observed for x in conds), "I3 %s: affected-item condition %r" % (tag, conds))
    ok("Review Pump" in dt and "Review Pump" in pt, "I3 %s: the item prints in DOCX + PDF" % tag)
    for t, name in ((dt, "DOCX"), (pt, "PDF")):
        ok(("Observed: burnt" in t) is observed, "I3 %s %s: 'Observed: burnt' printed = %s" % (tag, name, observed))
ok(FX.NET["calls"] == 0, "I zero network calls")

# ── J: acceptance-blocker correction (2026-11-24) ─────────────────────────────
print("J  acceptance blockers: quoted official records, record-local identity, unnamed passive observer")
# J1 -- a page that quotes / forwards / reports on an official record is never that record
QUOTES_RECORD = {
    "codex: correspondence quotes Fire Report No.": (
        "CORRESPONDENCE", "Fire Brigade Report\nThis correspondence quotes the Fire Brigade record: Fire Report No. "
                          "FS/12/2026 states that fire tenders attended the premises."),
    "codex: broker forwarding prose, no From: line": (
        "CORRESPONDENCE", "Fire Brigade Report\nThe broker forwarded Fire Report No. FS/12/2026 recording fire brigade "
                          "attendance at the premises."),
    "insured quoting Fire Report No.": (
        "CORRESPONDENCE", "Fire Brigade Report\nAs per Fire Report No. FS/12/2026, fire tenders attended the premises."),
    "surveyor reproducing Fire Brigade text": (
        "GENERAL", "Fire Brigade Report\nWe reproduce below the text of the Fire Brigade report, Fire Report No. "
                   "FS/12/2026: fire tenders attended the premises."),
    "correspondence titled Fire Brigade Report + genuine-looking reference": (
        "CORRESPONDENCE", "Fire Brigade Report\nFire Report No. FS/12/2026\nFire tenders attended the premises."),
    "'The Fire Brigade report states ...'": (
        "GENERAL", "Fire Brigade Report\nThe Fire Brigade report (Report No. FS/12/2026) states that fire tenders "
                   "attended the premises."),
    "insured quoting an FIR number": (
        "CORRESPONDENCE", "FIR No. 245/2026 registered at Police Station Delhi\nAs per FIR No. 245/2026 the incident was "
                          "reported to the police."),
}
for tag, (ty, text) in QUOTES_RECORD.items():
    pack, recs = located({"x.pdf": (ty, text)})
    role = FS.role_of(pack["source_roles"], "x.pdf", 1)
    ok(role not in ("fire_service", "police"), "J1 %s: never the authority's record (role %s)" % (tag, role))
    ok(not any(r["kind"] in ("fire_service_report", "police_record") for r in recs),
       "J1 %s: no official record kind %s" % (tag, [r["kind"] for r in recs]))
GENUINE_J1 = {
    "standalone Fire Brigade report": ("GENERAL", "Fire Brigade Report\nFire Report No. FS/12/2026\nCertified that fire "
                                                  "tenders attended the premises on 01-10-2026.\nSd/- Station Fire Officer"),
    "Fire Service certificate": ("GENERAL", "Fire Service Certificate\nThis is to certify that fire tenders attended the "
                                            "premises on 01-10-2026.\nSd/- Chief Fire Officer"),
    "Fire Officer-issued communication": ("GENERAL", "Office of the Chief Fire Officer\nRef No. CFO/77/2026\nFire tenders "
                                                     "attended the premises on 01-10-2026.\nSd/- Chief Fire Officer"),
}
for tag, (ty, text) in GENUINE_J1.items():
    pack, _r = located({"fb.pdf": (ty, text)})
    ok(FS.role_of(pack["source_roles"], "fb.pdf", 1) == "fire_service", "J1 genuine %s: the fire service's own record" % tag)
COVER_J1 = "From: Broker\nPlease find attached the Fire Brigade report.\nFire Report No. FS/12/2026"
CERT_J1 = ("Fire Brigade Report\nFire Report No. FS/12/2026\nCertified that fire tenders attended the premises.\n"
           "Sd/- Station Fire Officer")
packJ = FS.evidence_pack({"x.pdf": [(1, COVER_J1), (2, CERT_J1)]}, {"x.pdf": "CORRESPONDENCE"}, {})
ok(FS.role_of(packJ["source_roles"], "x.pdf", 1) == "party", "J1 compound: the covering page stays correspondence")
ok(FS.role_of(packJ["source_roles"], "x.pdf", 2) == "fire_service", "J1 compound: the certificate page after it qualifies")
packJ2 = FS.evidence_pack({"x.pdf": [(1, CERT_J1), (2, COVER_J1)]}, {"x.pdf": "CORRESPONDENCE"}, {})
ok(FS.role_of(packJ2["source_roles"], "x.pdf", 2) == "party", "J1 compound: a certificate never converts a covering page")
for tag, (ty, text) in (("codex_third_party_quote", QUOTES_RECORD["codex: correspondence quotes Fire Report No."]),
                        ("codex_broker_forward", QUOTES_RECORD["codex: broker forwarding prose, no From: line"])):
    cJ, nJ, repJ, dtJ, ptJ = case_with({"letter.pdf": (ty, text)}, "zqx_fire1blk_" + tag)
    for t, name in ((dtJ, "DOCX"), (ptJ, "PDF")):
        ok("The fire brigade's record states" not in t and FX.flat(FB_LABEL) not in t,
           "J1 %s %s: the correspondence never prints as the Fire Brigade's record" % (tag, name))
    ok(len(cJ["router"].calls) == nJ, "J1 %s generation + render make zero provider calls" % tag)

# J2 -- bare GD / DD subjects bind only their own kind; identity is RECORD-local, never document-wide
FIR_J = "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Delhi.\n" + WQ
KINDS_J = {"FIR": FIR_J, "GD": "GENERAL DIARY\nGD No. 245/2026 registered at Police Station Delhi.\n" + WQ,
           "DD": "DAILY DIARY\nDD No. 245/2026 registered at Police Station Delhi.\n" + WQ,
           "DDR": "DAILY DIARY REPORT\nDDR No. 245/2026 registered at Police Station Delhi.\n" + WQ,
           "NCR": "NON-COGNIZABLE REPORT\nNCR No. 245/2026 registered at Police Station Delhi.\n" + WQ}
for actual, text in KINDS_J.items():
    for named in ("FIR", "GD", "DD", "DDR", "NCR"):
        for line in ('The %s states: "%s"' % (named, WQ), "The %s records that the witness saw sparks near the panel." % named,
                     'The Delhi Police %s states: "%s"' % (named, WQ),
                     "The Delhi Police %s records that the witness saw sparks near the panel." % named):
            kept, _v = guard(line, [("p.pdf", 1, text)], {"p.pdf": "POLICE"})
            ok(bool(kept.strip()) is (actual == named), "J2 %s record, subject %r: kept=%s" % (actual, line[:40], bool(kept.strip())))
DELHI_300 = ("p.pdf", 1, "FIRST INFORMATION REPORT\nFIR No. 300/2026 registered at Police Station Delhi.\n"
                         "A different incident was reported here.")
MUMBAI_245 = ("p.pdf", 2, "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Mumbai.\n" + WQ)
MIXED_J = {
    "codex: Delhi p1 + Mumbai ref + quote p2": [DELHI_300, MUMBAI_245],
    "Delhi + quote p1, ref 245 on another FIR p2": [
        ("p.pdf", 1, "FIRST INFORMATION REPORT\nFIR No. 300/2026 registered at Police Station Delhi.\n" + WQ),
        ("p.pdf", 2, "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Mumbai.\nA different incident.")],
    "reference from an unrelated cover letter": [("p.pdf", 1, "Covering letter\nOur ref No. 245/2026"),
                                                 ("p.pdf", 2, "FIRST INFORMATION REPORT\nFIR No. 300/2026 registered at "
                                                              "Police Station Delhi.\n" + WQ)],
    "page with no record identity after an FIR (no continuation proven)": [
        ("p.pdf", 1, "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Delhi.\nStatement follows."),
        ("p.pdf", 2, WQ)],
}
SUBJ_J = 'The Delhi Police FIR (FIR No. 245/2026) states: "%s"' % WQ
for tag, passages in MIXED_J.items():
    kept, verbatim = guard(SUBJ_J, passages, {"p.pdf": "POLICE"})
    ok(not verbatim and not kept.strip(), "J2 %s: quotation rejected (kept %r)" % (tag, kept[:60]))
kept, _v = guard("The Delhi Police FIR (FIR No. 245/2026) records that the witness saw sparks near the panel.",
                 MIXED_J["codex: Delhi p1 + Mumbai ref + quote p2"], {"p.pdf": "POLICE"})
ok(not kept.strip(), "J2 codex mixed record, ordinary path: rejected (kept %r)" % kept[:60])
kept, _v = guard('The Delhi Police GD states: "%s"' % WQ, [("p.pdf", 1, KINDS_J["GD"].replace("Delhi", "Mumbai")),
                                                         ("p.pdf", 2, FIR_J)], {"p.pdf": "POLICE"})
ok(not kept.strip(), "J2 GD identity from one page + quote from an FIR page: rejected")
for tag, passages in (("one FIR record on one page", [("p.pdf", 1, FIR_J)]),
                      ("explicit continuation with the same reference", [
                          ("p.pdf", 1, "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Delhi.\n"
                                       "Statement follows."), ("p.pdf", 2, "Contd. FIR No. 245/2026\n" + WQ)]),
                      ("explicit continuation mark, no reference", [
                          ("p.pdf", 1, "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Delhi.\n"
                                       "Statement follows."), ("p.pdf", 2, "Continued\n" + WQ)])):
    kept, verbatim = guard(SUBJ_J, passages, {"p.pdf": "POLICE"})
    ok(verbatim and kept.strip() == SUBJ_J, "J2 genuine %s: accepted verbatim (kept %r)" % (tag, kept[:60]))
for tag, src_pages, page, narrative, attribution in (
        ("bare_gd", [(1, FIR_J)], 1, 'The Delhi Police GD states: "%s"' % WQ, "The Delhi Police GD"),
        ("bare_dd", [(1, FIR_J)], 1, "The Delhi Police DD records that the witness saw sparks near the panel.",
         "The Delhi Police DD"),
        ("mixed_identity", [DELHI_300[1:], MUMBAI_245[1:]], 2, SUBJ_J, "The Delhi Police FIR (FIR No. 245/2026)"),
        ("genuine_fir", [(1, FIR_J)], 1, SUBJ_J, "The Delhi Police FIR (FIR No. 245/2026)")):
    c = FX.fire_case()
    c["repo"]["documents"]["police.pdf"] = {"doc_type": "POLICE"}
    c["repo"]["_cache_bundle"] += "\n===== DOCUMENT: police.pdf (TYPE: POLICE) =====\n" + "\n".join(
        "[p%d]\n%s" % (pn, tx) for pn, tx in src_pages)
    c["router"] = _IncidentRouter({"records": [{"kind": "police_record", "type": "police", "document": "police.pdf",
                                                "page": page, "quote": WQ, "narrative": narrative}], "paragraphs": []})
    H = FX.Harness(c, "zqx_fire1blk_" + tag)
    H.prepare_narrative()
    n = len(c["router"].calls)
    rep = H.generate(dict(H.handed()))
    d, p = H.render(rep)
    for t, name in ((FX.flat(FX.docx_text(d)), "DOCX"), (FX.flat(FX.pdf_text(p)), "PDF")):
        ok((FX.flat(attribution) in t) is (tag == "genuine_fir"),
           "J2 %s %s: attribution printed = %s" % (tag, name, tag == "genuine_fir"))
    ok(len(c["router"].calls) == n, "J2 %s generation + render make zero provider calls" % tag)

# J3 -- survey / inspection context never names the observer; an unnamed passive is never ours
J3 = (
    ("unnamed passive, our survey", "During our survey, damage to the pump was observed.", False, "reported"),
    ("unnamed passive, our inspection", "During our inspection, damage to the pump was observed.", False, "reported"),
    ("unnamed passive, inspection", "During inspection, the motor was found burnt.", False, "reported"),
    ("unnamed passive, at site", "At site, the panel was noticed damaged.", False, "reported"),
    ("explicit third-party passive", "During our survey, damage to the pump was observed by the OEM.", False, "reported"),
    ("AKG active", "During our survey, we observed the motor winding charred.", True, "observed_by_us"),
    ("AKG passive", "Damage was observed by us during inspection.", True, "observed_by_us"),
    ("the undersigned", "The undersigned observed the pump burnt.", True, "observed_by_us"),
    ("our surveyor", "Our surveyor observed the pump burnt.", True, "observed_by_us"),
)
for tag, src, observed, want in J3:
    r, basis = dmg(src)
    ok((r["damage_status"] == "OBSERVED_AFFECTED") is observed and basis == want,
       "J3 %s -> %s (got %s / %s)" % (tag, want, r["damage_status"], basis))
for tag, src, observed, want in (("unnamed_survey", J3[0][1], False, "reported"),
                                 ("unnamed_inspection", J3[1][1], False, "reported"),
                                 ("akg_passive", J3[6][1], True, "observed_by_us")):
    rows, canon, dt, pt = damage_render("blk_" + tag, src)
    conds = [str(x.get("condition") or "") for x in rows if "Review Pump" in json.dumps(x)]
    ok(canon == [want], "J3 %s: canonical basis %s (got %s)" % (tag, want, canon))
    ok(conds and all(x.startswith("Observed") is observed for x in conds), "J3 %s: condition %r" % (tag, conds))
    for t, name in ((dt, "DOCX"), (pt, "PDF")):
        ok(("Observed: burnt" in t) is observed, "J3 %s %s: 'Observed: burnt' printed = %s" % (tag, name, observed))
ok(FX.NET["calls"] == 0, "J zero network calls")

# ── K: residual -- record-local content for UNQUOTED paraphrases (2026-11-24) ──
print("K  record-local paraphrase: 'X records that ...' needs X's content in the SAME record unit")
# the head line is no testimony title (a "Statement of ..." line makes the page a witness statement)
FIR_HEAD = "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Delhi.\nGist of the complaint is recorded below."
GD_K = "GENERAL DIARY\nGD No. 245/2026 registered at Police Station Delhi.\n" + WQ
PARA_FIR = "The Delhi Police FIR (FIR No. 245/2026) records that the witness saw sparks near the panel."
PARA_GD = "The Delhi Police GD (GD No. 245/2026) records that the witness saw sparks near the panel."
QUOTE_FIR = 'The Delhi Police FIR (FIR No. 245/2026) states: "%s"' % WQ
K_REJECT = (
    ("FIR identity p1, paraphrased words only on an unrelated p2", PARA_FIR, [FIR_HEAD, WQ]),
    ("Delhi FIR p1, the content on a Mumbai FIR p2", PARA_FIR, [
        FIR_HEAD, "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Mumbai.\n" + WQ]),
    ("FIR p1, the content on a witness statement p2", PARA_FIR, [
        FIR_HEAD, "STATEMENT OF WITNESS\nI, Ramesh, state that I saw sparks near the panel and informed the guard."]),
    ("GD record carrying the content, named as an FIR", PARA_FIR, [GD_K]),
    ("cover letter carries the fact, the FIR does not", PARA_FIR, [
        "Covering letter, Delhi\nPlease find enclosed FIR No. 245/2026. The witness saw sparks near the panel.", FIR_HEAD]),
    ("cover letter carries the fact (FIR page second)", PARA_FIR, [
        FIR_HEAD, "Covering letter, Delhi\nPlease find enclosed FIR No. 245/2026. The witness saw sparks near the panel."]),
)
K_ACCEPT = (
    ("paraphrase supported on the same FIR page", PARA_FIR, [FIR_HEAD.replace("Gist of the complaint is recorded below.", WQ)]),
    ("same FIR continued on p2 (explicit continuation + same reference)", PARA_FIR, [FIR_HEAD, "Contd. FIR No. 245/2026\n" + WQ]),
    ("GD paraphrase supported by the same GD record", PARA_GD, [GD_K]),
)
for tag, line, pages in K_REJECT + K_ACCEPT:
    want = any(tag == a[0] for a in K_ACCEPT)
    passages = [("p.pdf", i + 1, t) for i, t in enumerate(pages)]
    kept, _v = guard(line, passages, {"p.pdf": "POLICE"})
    ok(bool(kept.strip()) is want, "K unquoted %s: kept=%s (want %s)" % (tag, bool(kept.strip()), want))
    if "GD" not in line:                  # the quoted path keeps its behaviour on the same evidence
        kept, verbatim = guard(QUOTE_FIR, passages, {"p.pdf": "POLICE"})
        ok(bool(kept.strip()) is want, "K quoted %s: kept=%s (want %s)" % (tag, bool(kept.strip()), want))
ok(NG._record_subject_rule(PARA_FIR, NG.Evidence(passages=[("p.pdf", 1, FIR_HEAD), ("p.pdf", 2, WQ)], fire_ila=True,
                                                   doc_types={"p.pdf": "POLICE"})) is not None,
   "K the record-subject rule names the unsupported content")
for tag, src_pages, page, narrative, attribution, want in (
        # the reader quotes the FIR's own identity line (grounded on p1) and paraphrases p2's words
        ("k_unrelated_page", [(1, FIR_HEAD), (2, WQ)], 1, PARA_FIR, "The Delhi Police FIR (FIR No. 245/2026)", False),
        ("k_witness_page", [(1, FIR_HEAD), (2, "STATEMENT OF WITNESS\nI, Ramesh, state that " + WQ)], 2, PARA_FIR,
         "The Delhi Police FIR (FIR No. 245/2026)", False),
        ("k_same_page", [(1, FIR_HEAD.replace("Gist of the complaint is recorded below.", WQ))], 1, PARA_FIR,
         "The Delhi Police FIR (FIR No. 245/2026)", True),
        ("k_continuation", [(1, FIR_HEAD), (2, "Contd. FIR No. 245/2026\n" + WQ)], 2, PARA_FIR,
         "The Delhi Police FIR (FIR No. 245/2026)", True),
        ("k_gd", [(1, GD_K)], 1, PARA_GD, "The Delhi Police GD (GD No. 245/2026)", True)):
    c = FX.fire_case()
    c["repo"]["documents"]["police.pdf"] = {"doc_type": "POLICE"}
    c["repo"]["_cache_bundle"] += "\n===== DOCUMENT: police.pdf (TYPE: POLICE) =====\n" + "\n".join(
        "[p%d]\n%s" % (pn, tx) for pn, tx in src_pages)
    c["router"] = _IncidentRouter({"records": [{"kind": "police_record", "type": "police", "document": "police.pdf",
                                                "page": page, "narrative": narrative,
                                                "quote": "FIR No. 245/2026 registered at Police Station Delhi."
                                                if tag == "k_unrelated_page" else WQ}], "paragraphs": []})
    H = FX.Harness(c, "zqx_fire1res_" + tag)
    H.prepare_narrative()
    n = len(c["router"].calls)
    rep = H.generate(dict(H.handed()))
    d, p = H.render(rep)
    for t, name in ((FX.flat(FX.docx_text(d)), "DOCX"), (FX.flat(FX.pdf_text(p)), "PDF")):
        ok((FX.flat(attribution + " records that") in t) is want,
           "K %s %s: paraphrase printed = %s" % (tag, name, want))
    if tag == "k_unrelated_page":     # grounded record: the guard's record-local content rule removed it
        facts = str((rep.get("raw_fields") or {}).get("fire_newspaper_police_facts") or "")
        ok('"grounded": true' in facts, "K %s: the record is grounded, the paraphrase removed by the guard" % tag)
    ok(len(c["router"].calls) == n, "K %s generation + render make zero provider calls" % tag)
ok(FX.NET["calls"] == 0, "K zero network calls")

# ── L: semantic paraphrase grounding -- the SAME record must state THAT proposition (2026-11-24) ──
print("L  semantic support: actor, action, object, qualifier, figures and polarity, never word overlap")
FIR_L = "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Delhi.\n"
FB_L = "Fire Brigade Report\nFire Report No. FS/1/2026\nCertified that %s\nSd/- Station Fire Officer"
SAW = "The Delhi Police FIR (FIR No. 245/2026) records that the witness saw sparks near the panel."
L_CASES = (
    # (tag, report sentence, [pages of ONE police / fire-brigade document], document type, should stand)
    ("codex: object substituted (guard on the FIR, sparks on an unrelated page)", SAW,
     [FIR_L + "The witness stated that he saw the guard near the panel.", "The witness stated that he saw sparks near the panel."],
     "POLICE", False),
    ("object substituted, same page", SAW, [FIR_L + "The witness saw the guard near the panel."], "POLICE", False),
    ("codex: negation (the FIR says he did not see sparks)", "The Delhi Police FIR records that the witness saw sparks near the panel.",
     [FIR_L + "The witness stated that he did not see sparks near the panel."], "POLICE", False),
    ("negation: 'did not see' vs 'saw'", SAW, [FIR_L + "The witness did not see sparks near the panel."], "POLICE", False),
    ("reverse negation: record says he saw, report says he did not",
     "The Delhi Police FIR (FIR No. 245/2026) records that the witness did not see sparks near the panel.",
     [FIR_L + "The witness saw sparks near the panel."], "POLICE", False),
    ("negation stated on both sides", "The Delhi Police FIR (FIR No. 245/2026) records that the witness did not see sparks near the panel.",
     [FIR_L + "The witness did not see sparks near the panel."], "POLICE", True),
    ("'no fire was observed' vs 'fire was observed'", "The Delhi Police FIR (FIR No. 245/2026) records that fire was observed in the panel.",
     [FIR_L + "No fire was observed in the panel."], "POLICE", False),
    ("different event: heard a sound vs saw sparks", SAW, [FIR_L + "The witness heard a sound near the panel."], "POLICE", False),
    ("different object: smoke vs flames", "The Delhi Police FIR (FIR No. 245/2026) records that smoke was seen near the panel.",
     [FIR_L + "Flames were seen near the panel."], "POLICE", False),
    ("different object: pump vs motor", "The Delhi Police FIR (FIR No. 245/2026) records that the pump was damaged.",
     [FIR_L + "The motor was damaged."], "POLICE", False),
    ("different event: damaged vs inspected", "The Delhi Police FIR (FIR No. 245/2026) records that the panel was damaged.",
     [FIR_L + "The panel was inspected."], "POLICE", False),
    ("different number of tenders", "The Fire Brigade report (Fire Report No. FS/1/2026) records that five fire tenders attended.",
     [FB_L % "two fire tenders attended the premises."], "GENERAL", False),
    ("different arrival time", "The Fire Brigade report (Fire Report No. FS/1/2026) records that fire tenders arrived at the premises at 18:50 hrs.",
     [FB_L % "fire tenders reached the premises at 18:40 hrs."], "GENERAL", False),
    ("different actor: the insured observed, report says the police observed",
     "The Delhi Police FIR (FIR No. 245/2026) records that the police observed smoke.",
     [FIR_L + "The insured observed smoke."], "POLICE", False),
    ("different actor, plain sentence", "The police observed smoke.", [FIR_L + "The insured observed smoke."], "POLICE", False),
    ("the police's own observation recorded", "The police observed smoke.",
     [FIR_L + "On reaching the spot, the police observed smoke from the panel."], "POLICE", True),
    # M (2026-11-24) replaced this contract: 'sparks were seen' names no observer, so it never makes the
    # witness the observer; the witness's own first-person account does
    ("passive with no observer is not the witness's observation", SAW,
     [FIR_L + "The witness stated that sparks were seen near the electrical panel."], "POLICE", False),
    ("legitimate paraphrase", SAW, [FIR_L + "The witness stated that he saw sparks near the electrical panel."], "POLICE", True),
    ("inflection: burnt / burned", "The Delhi Police FIR (FIR No. 245/2026) records that the motor winding was burned.",
     [FIR_L + "The motor winding was burnt."], "POLICE", True),
    ("harmless wording: reached / arrived, same time",
     "The Fire Brigade report (Fire Report No. FS/1/2026) records that fire tenders arrived at the premises at 18:40 hrs.",
     [FB_L % "fire tenders reached the premises at 18:40 hrs."], "GENERAL", True),
    ("same number of tenders", "The Fire Brigade report (Fire Report No. FS/1/2026) records that two fire tenders attended.",
     [FB_L % "two fire tenders attended the premises."], "GENERAL", True),
    ("an unrelated negation elsewhere in the sentence", SAW,
     [FIR_L + "The witness stated that he saw sparks near the panel and no one was injured."], "POLICE", True),
)
for tag, line, pages, dtype, want in L_CASES:
    kept, _v = guard(line, [("p.pdf", i + 1, t) for i, t in enumerate(pages)], {"p.pdf": dtype})
    ok(bool(kept.strip()) is want, "L %s: stands=%s (want %s)" % (tag, bool(kept.strip()), want))
# the quoted path still needs the quotation word for word on the same record
for tag, quote, page_text, want in (("exact quotation", WQ, FIR_L + WQ, True),
                                    ("quotation of words the record does not print",
                                     "The witness stated that he saw sparks near the panel.",
                                     FIR_L + "The witness stated that he saw the guard near the panel.", False)):
    line = 'The Delhi Police FIR (FIR No. 245/2026) states: "%s"' % quote
    kept, _v = guard(line, [("p.pdf", 1, page_text)], {"p.pdf": "POLICE"})
    ok(bool(kept.strip()) is want, "L quoted path, %s: stands=%s" % (tag, bool(kept.strip())))
for tag, pages, quote, narrative, phrase, want in (
        ("l_codex_object", [FIR_L + "The witness stated that he saw the guard near the panel.",
                            "The witness stated that he saw sparks near the panel."],
         "The witness stated that he saw the guard near the panel.", SAW, "records that the witness saw sparks", False),
        ("l_codex_negation", [FIR_L + "The witness stated that he did not see sparks near the panel."],
         "The witness stated that he did not see sparks near the panel.",
         "The Delhi Police FIR records that the witness saw sparks near the panel.", "records that the witness saw sparks", False),
        ("l_actor", [FIR_L + "The insured observed smoke from the panel."], "The insured observed smoke from the panel.",
         "The police observed smoke from the panel.", "The police observed smoke", False),
        ("l_positive", [FIR_L + "The witness stated that he saw sparks near the electrical panel."],
         "The witness stated that he saw sparks near the electrical panel.", SAW, "records that the witness saw sparks", True)):
    c = FX.fire_case()
    c["repo"]["documents"]["police.pdf"] = {"doc_type": "POLICE"}
    c["repo"]["_cache_bundle"] += "\n===== DOCUMENT: police.pdf (TYPE: POLICE) =====\n" + "\n".join(
        "[p%d]\n%s" % (i + 1, tx) for i, tx in enumerate(pages))
    c["router"] = _IncidentRouter({"records": [{"kind": "police_record", "type": "police", "document": "police.pdf",
                                                "page": 1, "quote": quote, "narrative": narrative}], "paragraphs": []})
    H = FX.Harness(c, "zqx_fire1sem_" + tag)
    H.prepare_narrative()
    n = len(c["router"].calls)
    rep = H.generate(dict(H.handed()))
    d, p = H.render(rep)
    facts = str((rep.get("raw_fields") or {}).get("fire_newspaper_police_facts") or "")
    ok('"grounded": true' in facts, "L %s: the record itself is grounded (the guard decides)" % tag)
    for t, name in ((FX.flat(FX.docx_text(d)), "DOCX"), (FX.flat(FX.pdf_text(p)), "PDF")):
        ok((FX.flat(phrase) in t) is want, "L %s %s: printed = %s" % (tag, name, want))
    ok(len(c["router"].calls) == n, "L %s generation + render make zero provider calls" % tag)
ok(FX.NET["calls"] == 0, "L zero network calls")

# ── M: actor -> action -> object relation binding -- ONE clause, the same roles (2026-11-24) ──
print("M  relation binding: actor, action and object of ONE clause, never words recombined across clauses")
M_UNIT = (
    # (group, source sentence, claim, should stand)
    ("codex 1", "The insured told the police that he observed smoke from the panel.",
     "The police observed smoke from the panel.", False),
    ("codex 2", "The witness saw the guard near the panel while the insured saw sparks near the panel.",
     "the witness saw sparks near the panel.", False),
    ("actor", "The witness told the police that sparks were seen.", "The police saw sparks.", False),
    ("actor", "The OEM informed the insured that the motor was burnt.", "The insured observed the motor burnt.", False),
    ("actor", "The OEM informed the insured that smoke was observed.", "The insured observed smoke.", False),
    ("action", "The witness heard a sound while the insured saw sparks.", "The witness saw sparks.", False),
    ("action", "The witness heard a sound and the insured saw flames.", "The witness saw flames.", False),
    ("action", "The guard noticed smoke while the technician inspected the panel.", "The technician noticed smoke.", False),
    ("object", "The witness saw smoke while the insured saw flames.", "The witness saw flames.", False),
    ("object", "The witness observed smoke near the transformer and the insured found the motor burnt.",
     "The witness found the motor burnt.", False),
    ("authority", "The insured informed police that he observed smoke.", "Police observed smoke.", False),
    ("authority", "Police recorded that the insured observed smoke.", "Police observed smoke.", False),
    ("authority", "The witness told police that smoke was observed.", "Police observed smoke.", False),
    ("pronoun", "The insured spoke with the guard after he observed smoke.", "The insured observed smoke.", False),
    ("pronoun", "The insured spoke with the guard after he observed smoke.", "The guard observed smoke.", False),
    ("number", "Two fire tenders reached at 18:40 while five ambulances reached at 18:50.",
     "Five fire tenders reached at 18:50.", False),
    ("number", "Two tenders arrived at 18:40 and three ambulances arrived at 18:50.", "Three tenders arrived at 18:50.", False),
    ("negation", "The witness did not see sparks.", "The witness saw sparks.", False),
    ("negation", "Police recorded that the insured did not see flames.", "Police saw flames.", False),
    ("positive", "On reaching the site, the police observed smoke emerging from the electrical panel.",
     "The police observed smoke from the panel.", True),
    ("positive", "The witness stated that he saw sparks near the electrical panel.", "the witness saw sparks near the panel.", True),
    ("positive", "The insured stated that he observed smoke from the panel.", "The insured observed smoke from the panel.", True),
    ("positive", "Two fire tenders reached the premises at 18:40 hrs.",
     "two fire tenders arrived at the premises at 18:40 hrs.", True),
    ("positive", "The FIR records that the witness stated that he saw sparks.", "the witness saw sparks.", True),
    ("positive", "Sparks were seen by the witness near the panel.", "The witness saw sparks near the panel.", True),
    ("positive", "The witness saw smoke near the panel and called the police.", "The witness called the police.", True),
    ("positive", "The witness did not see sparks near the panel.", "the witness did not see sparks near the panel.", True),
)
for grp, src, claim, want in M_UNIT:
    ok(NG.supports_proposition(claim, src) is want, "M %s: %r -> %r stands=%s" % (grp, src, claim, want))
# the guard path (NEWSPAPER CUTTING / POLICE REPORT), the same FIR / fire-brigade record
FIR_M = "FIRST INFORMATION REPORT\nFIR No. 245/2026 registered at Police Station Delhi.\n"
FB_M = "Fire Brigade Report\nFire Report No. FS/1/2026\n%s\nSd/- Station Fire Officer"
M_GUARD = (
    ("codex 1", "The police observed smoke from the panel.",
     FIR_M + "The insured told the police that he observed smoke from the panel.", "POLICE", False),
    ("codex 2", "The Delhi Police FIR records that the witness saw sparks near the panel.",
     FIR_M + "The witness saw the guard near the panel while the insured saw sparks near the panel.", "POLICE", False),
    ("authority records a third party", "The police observed smoke.",
     FIR_M + "Police recorded that the insured observed smoke.", "POLICE", False),
    ("cross-number", "The Fire Brigade report records that five fire tenders reached at 18:50 hrs.",
     FB_M % "Two fire tenders reached at 18:40 hrs while five ambulances reached at 18:50 hrs.", "GENERAL", False),
    ("negation", "The police saw flames.", FIR_M + "Police recorded that the insured did not see flames.", "POLICE", False),
    ("direct authority observation", "The police observed smoke from the panel.",
     FIR_M + "On reaching the site, the police observed smoke from the electrical panel.", "POLICE", True),
    ("witness paraphrase", "The Delhi Police FIR records that the witness saw sparks near the panel.",
     FIR_M + "The witness stated that he saw sparks near the electrical panel.", "POLICE", True),
    ("fire brigade", "The Fire Brigade report records that two fire tenders arrived at the premises at 18:40 hrs.",
     FB_M % "Two fire tenders reached the premises at 18:40 hrs.", "GENERAL", True),
)
for tag, line, page, dtype, want in M_GUARD:
    kept, _v = guard(line, [("p.pdf", 1, page)], {"p.pdf": dtype})
    ok(bool(kept.strip()) is want, "M guard %s: stands=%s (want %s)" % (tag, bool(kept.strip()), want))
# the same record only: the missing proposition on another page / a covering letter never completes it
kept, _v = guard("The Delhi Police FIR records that the witness saw sparks near the panel.",
                 [("p.pdf", 1, FIR_M + "The witness saw the guard near the panel."),
                  ("c.pdf", 1, "Covering letter\nThe witness saw sparks near the panel.")], {"p.pdf": "POLICE", "c.pdf": "GENERAL"})
ok(not kept.strip(), "M a covering letter never supplies the FIR's missing proposition")
# the quoted path is unchanged: the quotation word for word on the same record
kept, verbatim = guard('The Delhi Police FIR (FIR No. 245/2026) states: "The insured told the police that he observed smoke '
                       'from the panel."', [("p.pdf", 1, FIR_M + "The insured told the police that he observed smoke from the panel.")],
                       {"p.pdf": "POLICE"})
ok(verbatim and "he observed smoke" in kept, "M the exact quotation of the FIR still stands")
# the REAL path: prepare -> generation -> DOCX + PDF
for tag, page, narrative, phrase, want in (
        ("m_codex1", FIR_M + "The insured told the police that he observed smoke from the panel.",
         "The police observed smoke from the panel.", "The police observed smoke", False),
        ("m_codex2", FIR_M + "The witness saw the guard near the panel while the insured saw sparks near the panel.",
         "The Delhi Police FIR records that the witness saw sparks near the panel.", "records that the witness saw sparks", False),
        ("m_direct_police", FIR_M + "On reaching the site, the police observed smoke from the electrical panel.",
         "The police observed smoke from the panel.", "The police observed smoke", True),
        ("m_witness", FIR_M + "The witness stated that he saw sparks near the electrical panel.",
         "The Delhi Police FIR records that the witness saw sparks near the panel.", "records that the witness saw sparks", True)):
    quote = page.splitlines()[-1]
    c = FX.fire_case()
    c["repo"]["documents"]["police.pdf"] = {"doc_type": "POLICE"}
    c["repo"]["_cache_bundle"] += "\n===== DOCUMENT: police.pdf (TYPE: POLICE) =====\n[p1]\n" + page
    c["router"] = _IncidentRouter({"records": [{"kind": "police_record", "type": "police", "document": "police.pdf",
                                                "page": 1, "quote": quote, "narrative": narrative}], "paragraphs": []})
    H = FX.Harness(c, "zqx_fire1rel_" + tag)
    H.prepare_narrative()
    n = len(c["router"].calls)
    rep = H.generate(dict(H.handed()))
    d, p = H.render(rep)
    facts = str((rep.get("raw_fields") or {}).get("fire_newspaper_police_facts") or "")
    ok('"grounded": true' in facts, "M %s: the record itself is grounded (the guard decides)" % tag)
    ok(isinstance((rep.get("fire_ila") or {}).get("sections"), (list, dict)), "M %s: the composed model exists" % tag)
    model = json.dumps((rep.get("fire_ila") or {}).get("sections"), ensure_ascii=False)   # what the report PRINTS
    ok((phrase in model) is want, "M %s model sections: printed = %s" % (tag, want))
    for t, name in ((FX.flat(FX.docx_text(d)), "DOCX"), (FX.flat(FX.pdf_text(p)), "PDF")):
        ok((FX.flat(phrase) in t) is want, "M %s %s: printed = %s" % (tag, name, want))
    ok(len(c["router"].calls) == n, "M %s generation + render make zero provider calls" % tag)
ok(FX.NET["calls"] == 0, "M zero network calls")

# ── N: object vs location / complement roles, and the reported content's OWN actor (2026-11-24) ──
print("N  role binding: direct object vs prepositional complement, reported-speech continuation keeps its local actor")
N_UNIT = (
    ("codex object/location", "The witness saw the guard near the panel.", "the witness saw the panel near the guard.", False),
    ("object/location positive", "The witness saw the guard near the panel.", "the witness saw the guard near the panel.", True),
    ("codex reported continuation", "The police recorded that the insured observed smoke and saw flames.",
     "The police saw flames.", False),
    ("reported continuation positive", "The police recorded that the insured observed smoke and saw flames.",
     "the insured saw flames.", True),
    ("reported content positive", "The police recorded that the insured observed smoke and saw flames.",
     "the insured observed smoke.", True),
    ("coordination", "The insured observed smoke and saw flames.", "The insured saw flames.", True),
    ("coordination", "The insured observed smoke and saw flames near the panel.", "The insured observed smoke.", True),
    ("coordination", "The insured observed smoke and saw flames near the panel.", "The insured saw flames.", True),
    ("outer leak", "The police noted that the witness heard a sound and saw sparks.", "The police saw sparks.", False),
    ("outer leak positive", "The police noted that the witness heard a sound and saw sparks.", "the witness saw sparks.", True),
    ("outer leak", "Police recorded that the insured saw smoke and noticed flames.", "Police noticed flames.", False),
    ("outer leak", "Police recorded that the insured saw smoke and noticed flames.", "Police saw smoke.", False),
    ("outer leak positive", "Police recorded that the insured saw smoke and noticed flames.", "the insured noticed flames.", True),
    ("recipient", "The witness told police that he saw sparks.", "Police saw sparks.", False),
    ("recipient", "The insured informed the Fire Brigade that smoke was visible.", "The Fire Brigade observed smoke.", False),
    ("inversion", "The insured observed smoke from the transformer.", "The insured observed the transformer from the smoke.", False),
    ("inversion", "The guard found water inside the room.", "The guard found the room inside the water.", False),
    ("inversion", "The technician inspected damage on the motor.", "The technician inspected the motor on the damage.", False),
    ("inversion", "Smoke came from the transformer.", "The transformer came from the smoke.", False),
    ("inversion", "Water entered the room.", "The room entered the water.", False),
    ("preposition", "Smoke was observed inside the panel room.", "Smoke was observed outside the panel room.", False),
    ("preposition positive (in / inside)", "Smoke was observed inside the panel room.", "Smoke was observed in the panel room.", True),
)
for grp, src, claim, want in N_UNIT:
    ok(NG.supports_proposition(claim, src) is want, "N %s: %r -> %r stands=%s" % (grp, src, claim, want))
for grp, src, claim, want in M_UNIT:                     # every M relation case still holds
    ok(NG.supports_proposition(claim, src) is want, "N (M re-run) %s: %r -> %r stands=%s" % (grp, src, claim, want))
N_GUARD = (
    ("codex object/location", "The Delhi Police FIR records that the witness saw the panel near the guard.",
     FIR_M + "The witness saw the guard near the panel.", "POLICE", False),
    ("object/location positive", "The FIR records that the witness saw the guard near the panel.",
     FIR_M + "The witness saw the guard near the panel.", "POLICE", True),
    ("codex reported continuation", "The police saw flames.",
     FIR_M + "The police recorded that the insured observed smoke and saw flames.", "POLICE", False),
    ("subordinate actor positive", "The FIR records that the insured saw flames.",
     FIR_M + "The police recorded that the insured observed smoke and saw flames.", "POLICE", True),
    ("outer leak", "The police saw sparks.", FIR_M + "The police noted that the witness heard a sound and saw sparks.",
     "POLICE", False),
    ("outer leak positive", "The FIR records that the witness saw sparks.",
     FIR_M + "The police noted that the witness heard a sound and saw sparks.", "POLICE", True),
    ("direct police observation", "The police observed smoke.",
     FIR_M + "On reaching the site, the police observed smoke from the electrical panel.", "POLICE", True),
    ("fire brigade", "The Fire Brigade report records that two fire tenders arrived at the premises at 18:40 hrs.",
     FB_M % "Two fire tenders reached the premises at 18:40 hrs.", "GENERAL", True),
)
for tag, line, page, dtype, want in N_GUARD:
    kept, _v = guard(line, [("p.pdf", 1, page)], {"p.pdf": dtype})
    ok(bool(kept.strip()) is want, "N guard %s: stands=%s (want %s)" % (tag, bool(kept.strip()), want))
for tag, page, narrative, phrase, want in (
        ("n_object_location", FIR_M + "The witness saw the guard near the panel.",
         "The Delhi Police FIR records that the witness saw the panel near the guard.", "saw the panel near the guard", False),
        ("n_reported_leak", FIR_M + "The police recorded that the insured observed smoke and saw flames.",
         "The police saw flames.", "The police saw flames", False),
        ("n_witness_positive", FIR_M + "The witness stated that he saw sparks near the electrical panel.",
         "The Delhi Police FIR records that the witness saw sparks near the panel.", "records that the witness saw sparks", True),
        ("n_subordinate_positive", FIR_M + "The police recorded that the insured observed smoke and saw flames.",
         "The FIR records that the insured saw flames.", "records that the insured saw flames", True)):
    quote = page.splitlines()[-1]
    c = FX.fire_case()
    c["repo"]["documents"]["police.pdf"] = {"doc_type": "POLICE"}
    c["repo"]["_cache_bundle"] += "\n===== DOCUMENT: police.pdf (TYPE: POLICE) =====\n[p1]\n" + page
    c["router"] = _IncidentRouter({"records": [{"kind": "police_record", "type": "police", "document": "police.pdf",
                                                "page": 1, "quote": quote, "narrative": narrative}], "paragraphs": []})
    H = FX.Harness(c, "zqx_fire1role_" + tag)
    H.prepare_narrative()
    n = len(c["router"].calls)
    rep = H.generate(dict(H.handed()))
    d, p = H.render(rep)
    facts = str((rep.get("raw_fields") or {}).get("fire_newspaper_police_facts") or "")
    ok('"grounded": true' in facts, "N %s: the record itself is grounded (the guard decides)" % tag)
    ok(isinstance((rep.get("fire_ila") or {}).get("sections"), (list, dict)), "N %s: the composed model exists" % tag)
    model = json.dumps((rep.get("fire_ila") or {}).get("sections"), ensure_ascii=False)
    ok((phrase in model) is want, "N %s model sections: printed = %s" % (tag, want))
    for t, name in ((FX.flat(FX.docx_text(d)), "DOCX"), (FX.flat(FX.pdf_text(p)), "PDF")):
        ok((FX.flat(phrase) in t) is want, "N %s %s: printed = %s" % (tag, name, want))
    ok(len(c["router"].calls) == n, "N %s generation + render make zero provider calls" % tag)
ok(FX.NET["calls"] == 0, "N zero network calls")

print("fire-1 corrections: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(bool(FAILS))
