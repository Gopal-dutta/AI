"""FIRE-1: INCIDENT REPORTING / EXTERNAL CORROBORATION (Fire ILA), offline.

  A  record kinds by the record's OWN words (fire_sections.classify_record): police intimation /
     police report-GD-DDR-FIR / fire brigade intimation / fire brigade attendance-incident report /
     newspaper / media / panchanama-local authority / other official; an application is no issued
     report, a phone call no registration, a tender mention no certificate, a panchanama never an
     FIR, a listed document not that record; Hindi signals.
  B  compose_incident: subsection order, several records under one label, unresolved records first
     with no label, ungrounded records never print, the pre-FIRE-1 reply shape byte-identical.
  C  located evidence: fire service / panchanama / authority passages located; the section TRIGGER
     unchanged (no new provider call); a fire-brigade / authority-only case is written WITHOUT a call
     from the located records (fire_sections.located_records).
  D  prompts: the frozen _p_fire_news_police unchanged (ILA + FSR depth, golden); the new ILA prompt
     keeps the legacy marker; any other depth falls back to the frozen prompt.
  E  guard: label lines kept; a label whose records were all removed goes; fire brigade attendance /
     report / absence only as recorded; an authority finding never 'confirms'.
  F  the REAL path (prepare -> GET -> generation -> DOCX + PDF): every subsection, two police records
     apart, Builder == DOCX == PDF, no metadata printed, zero provider calls on GET / render; the
     legacy reply shape; the no-incident case (blank, no invented status); police-only, media-only,
     panchanama-only, fire-brigade-only, authority-only and mixed cases.
Scripted provider answers only; sockets and every provider entry point poisoned.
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

TMP = FX.tmpdir("fire_incident_")
FX.offline(TMP)

from backend.rag import fire_sections as FS       # noqa: E402
from backend.rag import repo_narrative as RN      # noqa: E402
from backend.rag import narrative_guard as NG     # noqa: E402
from backend.rag import report_text as RTX        # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("  FAIL", msg)


L = dict(FS.INCIDENT_SUBSECTIONS)

# ── A: record kinds ───────────────────────────────────────────────────────────
print("A  record kinds")
K = lambda q, kind="", role="": FS.classify_record({"quote": q, "kind": kind, "source_role": role})
# FIRE-1 correction: an official kind needs its SOURCE role (the authority's own record); each case
# below is classified with the role its own document would have (an intimation: a party document)
ROLE_FOR = {"police_record": "police", "fire_service_report": "fire_service", "panchanama": "panchanama",
            "local_authority": "local_authority", "other_official": "other_official"}
cases = [
    ("FIR No. 245/2026 dated 30-09-2026 registered at Police Station Sector 7 under section 285 BNS", "police_record"),
    ("Police Station Sector 7 GD Entry No. 31 dated 30-09-2026 records information of fire", "police_record"),
    ("DDR No. 12 recorded at the police station", "police_record"),
    ("We hereby inform the police that a fire occurred at our showroom", "police_intimation"),
    ("FIR yet to be registered; a complaint was given to the police", "police_intimation"),
    ("The fire brigade was informed by telephone at 05:00 AM", "fire_service_intimation"),
    ("Fire Station Officer certifies that fire tenders attended the call received at 05:02 AM", "fire_service_report"),
    ("FIRE SERVICE STATION FARIDABAD Fire Report No. FS/FBD/412/2026", "fire_service_report"),
    ("Applied to the fire station for a fire report; the report is awaited", "unresolved"),
    ("Two fire tenders doused the fire", "unresolved"),
    ("Spot panchnama drawn up in the presence of two witnesses", "panchanama"),
    ("Dainik Qz Samachar edition dated 01-10-2026 reports a fire", "newspaper"),
    ("An online news portal reported a fire in Sector 4", "media_other"),
    ("Report of the Tehsildar on the fire at the premises", "local_authority"),
    ("Inspection report of the Electrical Inspector after the fire", "other_official"),
    ("Copy of FIR enclosed with the claim form", "unresolved"),
    ("Documents submitted: fire brigade report, stock statement", "unresolved"),
    ("दमकल को सूचना दी गई", "fire_service_intimation"),
    ("मौके पर पंचनामा बनाया गया", "panchanama"),
    ("थाना कोतवाली में प्राथमिकी दर्ज", "police_record"),
]
for q, want in cases:
    got = K(q, "", ROLE_FOR.get(want, "party"))
    ok(got == want, "A kind of %r: %s (want %s)" % (q[:50], got, want))
    if want in ROLE_FOR:
        for role in ("", "unknown", "party"):
            ok(K(q, want, role) not in ROLE_FOR, "A text alone (role %r) never makes an official record: %r" % (role, q[:40]))
ok(K("Two fire tenders doused the fire", "fire_service_report") == "unresolved",
   "A a tender mention proposed as a fire-service report is refused (its words carry no record)")
ok(K("Spot panchnama drawn up", "police_record", "panchanama") == "panchanama", "A a panchanama proposed as an FIR stays a panchanama")
ok(K("Dainik Samachar reports a fire", "fire_service_report") == "newspaper", "A media is never an authority report")
ok(K("The fire brigade was informed by telephone", "police_record") == "fire_service_intimation",
   "A a phone call is never a registration")
ok(K("Applied for a fire report", "fire_service_report") == "unresolved", "A an application is no issued report")
ok(K("We hereby inform the police that a fire occurred", "police_record") == "police_intimation",
   "A an intimation proposed as a registered FIR is refused")
ok(set(L) == set(FS.INCIDENT_KINDS) and len(set(L.values())) == 8, "A eight subsections, every kind mapped")
ok(list(dict.fromkeys(L.values())) == list(RTX.INCIDENT_SUBSECTION_LABELS),
   "A labels are report_text's single source, in the approved order")

# ── B: compose_incident ───────────────────────────────────────────────────────
print("B  compose_incident")
recs = [
    {"quote": "Dainik Qz Samachar edition", "grounded": True, "narrative": "The newspaper cutting reports a fire."},
    {"source_role": "police", "quote": "FIR No. 245/2026 registered", "grounded": True, "narrative": "The FIR records the fire."},
    {"source_role": "police", "quote": "GD Entry No. 31", "grounded": True, "narrative": "The GD entry records the information."},
    {"source_role": "fire_service", "quote": "Fire Report No. FS/1 certifies fire tenders attended", "grounded": True,
     "narrative": "The fire brigade's report states that tenders attended."},
    {"quote": "Two fire tenders doused the fire", "grounded": True, "narrative": "The claim form records two tenders."},
    {"quote": "FIR No. 999 registered", "grounded": False, "narrative": "UNGROUNDED NARRATIVE"},
    {"source_role": "panchanama", "quote": "Spot panchnama drawn up", "grounded": True, "narrative": "The panchanama records burnt parts."},
    {"source_role": "local_authority", "quote": "Tehsildar report", "grounded": True, "narrative": "The Tehsildar's report records the fire."},
]
out = FS.compose_incident(recs, ["FREE PARAGRAPH"])
paras = out.split("\n\n")
ok(paras[0] == "The claim form records two tenders.", "B an unresolved record prints first, under no label")
order = [p for p in paras if p in RTX.INCIDENT_SUBSECTION_LABELS]
ok(order == [L["police_record"], L["fire_service_report"], L["newspaper"], L["panchanama"]],
   "B labels in the approved order, only those present: %s" % order)
i = paras.index(L["police_record"])
ok(paras[i + 1:i + 3] == ["The FIR records the fire.", "The GD entry records the information."],
   "B two police records kept apart under one label")
ok(paras.count(L["panchanama"]) == 1 and "The Tehsildar's report records the fire." in paras,
   "B panchanama + local authority share one label, each record kept")
ok("UNGROUNDED NARRATIVE" not in out and "FREE PARAGRAPH" not in out, "B ungrounded records / free paragraphs never print")
legacy = FS.compose_incident([{"quote": "x", "grounded": True, "type": "police"}], ["Media para.", "Police para."])
ok(legacy == "Media para.\n\nPolice para.", "B the pre-FIRE-1 reply shape is byte-identical")
ok(FS.compose_incident([], []) == "", "B no record -> empty")
ok(FS.compose_incident(recs, []) == out, "B deterministic / idempotent")

# ── C: located evidence and trigger ───────────────────────────────────────────
print("C  located evidence")
pages = {"fb.txt": [(1, "FIRE SERVICE STATION FARIDABAD\nFire Report No. FS/FBD/412/2026 certified")],
         "pn.txt": [(1, "Spot panchnama drawn up in the presence of witnesses")],
         "th.txt": [(1, "Report of the Tehsildar on the incident")]}
pack = FS.evidence_pack(pages, {"fb.txt": "GENERAL", "pn.txt": "GENERAL", "th.txt": "GENERAL"})
ok(pack.get("fire_service") and pack.get("panchanama") and pack.get("authority"), "C fire service / panchanama / authority located")
ok(not pack.get("police"), "C a panchanama is no longer a police passage")
ok(not FS.has_evidence(pack, FS.NEWS_KEY) or bool(pack.get("panchanama")),
   "C trigger reads media / police / panchanama only")
fb_only = FS.evidence_pack({"fb.txt": pages["fb.txt"]}, {"fb.txt": "GENERAL"})
ok(not FS.has_evidence(fb_only, FS.NEWS_KEY), "C a fire-brigade-only case asks no new provider call")
ok(FS.has_evidence(FS.evidence_pack({"p.txt": [(1, "FIR No. 1 at police station")]}, {"p.txt": "GENERAL"}),
                   FS.NEWS_KEY), "C a police record still asks the section")
rec = json.loads(FS.record(FS.NEWS_KEY, FS.NO_EVIDENCE, pack=fb_only))
ok(rec["pack"]["record_kinds"].get("fire_service_report") == 1 and rec["version"] == "fs2",
   "C the record names the located kinds (fs2)")
fnd = [f for f in FS.findings({FS.FACTS_KEY[FS.NEWS_KEY]: json.dumps(rec)}) if f["code"] == "INCIDENT_EVIDENCE_NOT_ASKED"]
ok(len(fnd) == 1 and fnd[0]["severity"] == "minor", "C fallback: a located authority record that produced no record is named (minor)")
lr = FS.located_records(FS.evidence_pack({
    "fb.pdf": [(1, "FIRE SERVICE STATION\nFire Report No. FS/9\nCertified that fire tenders attended the call at 05:02 AM.")],
    "cf.pdf": [(1, "Two fire tenders doused the fire. The fire brigade was informed by telephone at 05:00 AM.")],
    "st.pdf": [(1, "I called the fire brigade on 101 and the fire brigade was informed.")],
    "hi.pdf": [(1, "दमकल को सूचना दी गई थी।")]},
    {"fb.pdf": "GENERAL", "cf.pdf": "CLAIM_FORM", "st.pdf": "STATEMENT", "hi.pdf": "GENERAL"}), {"st.pdf": None})
kinds = sorted((r["document"], r["kind"]) for r in lr)
ok(kinds == [("cf.pdf", "fire_service_intimation"), ("fb.pdf", "fire_service_report"), ("hi.pdf", "fire_service_intimation")],
   "C located records: one per document and kind; a statement's pages and a tender mention excluded: %s" % kinds)
fbr = [r for r in lr if r["document"] == "fb.pdf"][0]
ok(fbr["quote"] == "Certified that fire tenders attended the call at 05:02 AM." and "(Fire Report No. FS/9)" in fbr["narrative"]
   and fbr["quote"] in fbr["narrative"], "C the record's own sentence quoted verbatim, its printed reference added")
hir = [r for r in lr if r["document"] == "hi.pdf"][0]
ok("not in English" in hir["narrative"] and "द" not in hir["narrative"], "C a non-English record is named, never quoted or guessed")
ok(FS.located_records(FS.evidence_pack({"x.pdf": [(1, "Two fire tenders doused the fire.")]}, {"x.pdf": "GENERAL"})) == [],
   "C a mention alone writes nothing")
ok(FS.TITLES[FS.NEWS_KEY] == "INCIDENT REPORTING / EXTERNAL CORROBORATION", "C the section title")
for lab in RTX.INCIDENT_SUBSECTION_LABELS:
    body = lab + "\n\nThe record says so."
    ok(RTX.strip_section_heading(body, RTX.SECTION_HEADINGS[FS.NEWS_KEY] + ("NEWSPAPER CUTTING",)) == body,
       "C a subsection label is never stripped as a heading: " + lab)
    ok(RTX.deshout_segments(body) == body, "C the casing pass keeps the label: " + lab)
ok(RTX.strip_heading_for(FS.NEWS_KEY, "INCIDENT REPORTING / EXTERNAL CORROBORATION\nThe FIR records it.")
   == "The FIR records it.", "C a repeated section title is still stripped")
ok(RTX.strip_heading_for(FS.NEWS_KEY, "NEWSPAPER CUTTING / POLICE REPORT\nThe FIR records it.")
   == "The FIR records it.", "C the legacy title is still stripped")

# ── D: prompts ────────────────────────────────────────────────────────────────
print("D  prompts")
gold = json.loads((ROOT / "tools" / "fixtures" / "bajaj_fire_fsr" / "ila_prompt_golden.json").read_text(encoding="utf-8"))
h = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()
ok(h(RN._p_fire_news_police(gold["facts"], "Fire", "ila")) == gold["prompts"]["_p_fire_news_police"],
   "D the frozen _p_fire_news_police is unchanged (golden)")
for name, digest in gold["prompts"].items():
    if name == "_p_fire_circumstances":
        continue
    ok(h(getattr(RN, name)(gold["facts"], "Fire", "ila")) == digest, "D ILA prompt fingerprint unchanged: " + name)
new = RN._p_fire_incident_reporting("FACTS", "Fire", "ila")
ok("'INCIDENT REPORTING / EXTERNAL CORROBORATION' section" in new and "'NEWSPAPER CUTTING / POLICE REPORT' section" in new,
   "D the ILA prompt names the new section and keeps the legacy marker")
ok(all(w in new for w in ("fire_service_report", "panchanama", "never a registration", "never as our conclusion",
                          "\"narrative\"")), "D the prompt carries kinds, the role rules and per-record narratives")
for depth in ("fsr", RN.FIRE_FSR_DEPTH):
    ok(RN._p_fire_incident_reporting("FACTS", "Fire", depth) == RN._p_fire_news_police("FACTS", "Fire", depth),
       "D depth %s keeps the frozen prompt" % depth)
spec = {k: b for k, b, *_ in RN._NARRATIVE_SPEC}
ok(spec[FS.NEWS_KEY] is RN._p_fire_incident_reporting, "D the narrative spec asks the new prompt")
ok("DD/MM/YYYY" not in new and "printed lines" not in new, "D no quota / date-format conflict")

# ── E: guard ──────────────────────────────────────────────────────────────────
print("E  guard")


def guard(text, passages):
    ev = NG.Evidence(passages=passages, fire_ila=True)
    return NG.guard_text(text, ev, set(), FS.NEWS_KEY)


# the FIR records the incident it is cited for (a paraphrase needs its content in the SAME record)
P = [("fir.txt", 1, "FIR No. 245/2026 registered at Police Station Sector 7 regarding the fire incident at the premises."),
     ("fb.txt", 1, "Fire Report No. FS/1. Certified that fire tenders attended the call.")]
t = L["police_record"] + "\n\nThe FIR records the incident.\n\n" + L["fire_service_report"] + \
    "\n\nThe fire brigade's report states that fire tenders attended the call."
g, _r = guard(t, P)
ok(g.split("\n\n")[0] == L["police_record"] and L["fire_service_report"] in g, "E label lines are kept")
g2, r2 = guard(L["police_record"] + "\n\nThe FIR proves the incident.", P)
ok(L["police_record"] not in g2 and "proves" not in g2, "E an authority finding never 'proves'; its orphan label goes")
g3, r3 = guard("The fire brigade attended the site.", [P[0]])
ok("attended" not in g3 and any("FIRE_SERVICE_ATTENDANCE_UNSUPPORTED" in str(x.get("reason")) for x in r3),
   "E attendance only as recorded")
g4, r4 = guard("The fire brigade was not called.", P)
ok("not called" not in g4, "E an absence of the fire brigade only as recorded")
g5, r5 = guard("The fire brigade's report records the call.", [P[0]])
ok("report records" not in g5, "E a fire brigade report only where one is on file")
g7, r7 = guard("The fire brigade's record (Fire Report No. FS/1) states: “Certified that fire tenders attended the call.”", P)
ok("Certified that fire tenders attended the call." in g7 and any("VERBATIM_RECORD_QUOTE" in str(x.get("reason")) for x in r7),
   "E a located record's own words, attributed, stand")
g8, _ = guard("The fire brigade's record (Fire Report No. FS/77) states: “Certified that fire tenders attended the call.”", [P[0]])
ok("FS/77" not in g8, "E a quote with a reference the record does not print is not a verbatim record quote")
g9, _ = guard("The FIR proving arson states: “FIR No. 245/2026 registered at Police Station Sector 7”", P)
ok("proving arson" not in g9, "E an attribution that itself asserts a finding is not exempt")
g10, _ = guard("The fire brigade's record states: “The cause was confirmed as arson by the brigade.”", P)
ok("arson" not in g10, "E words no record prints are never a record quote")
g6, _ = guard("No FIR was lodged.", P)
ok("No FIR" not in g6, "E 'no FIR' never invented")

# ── F: the REAL path ─────────────────────────────────────────────────────────
print("F  real path")
DOCS = {
    "06-FIR copy.pdf": ("POLICE", "FIRST INFORMATION REPORT\nFIR No. 245/2026 dated 30-09-2026 registered at Police "
                        "Station Sector 7, Faridabad under section 285 BNS. A fire was reported at the showroom at "
                        "Plot 9, Sector 4."),
    "07-Police intimation.pdf": ("GENERAL", "To the SHO, Police Station Sector 7. We hereby inform the police that a "
                                 "fire occurred at our showroom on 30-09-2026."),
    "08-Fire brigade certificate.pdf": ("GENERAL", "FIRE SERVICE STATION FARIDABAD\nFire Report No. FS/FBD/412/2026\n"
                                        "Certified that fire tenders attended the call received at 05:02 AM on "
                                        "30-09-2026 at Plot 9, Sector 4."),
    "09-Newspaper cutting.pdf": ("GENERAL", "Dainik Qz Samachar edition dated 01-10-2026 reports a fire at an "
                                 "automobile showroom in Sector 4, Faridabad."),
    "10-Panchnama.pdf": ("GENERAL", "Spot panchnama drawn up on 30-09-2026 in the presence of two witnesses "
                         "recording burnt spare parts in the first floor store."),
    "11-GD entry.pdf": ("POLICE", "Police Station Sector 7 GD Entry No. 31 dated 30-09-2026 records information of "
                        "a fire at Plot 9, Sector 4."),
}
ANSWER = {"records": [
    {"kind": "police_record", "type": "police", "document": "06-FIR copy.pdf", "page": 1,
     "quote": "FIR No. 245/2026 dated 30-09-2026 registered at Police Station Sector 7",
     "narrative": "The FIR, No. 245/2026 dated 30-09-2026, was registered at Police Station Sector 7."},
    {"kind": "police_record", "type": "police", "document": "11-GD entry.pdf", "page": 1,
     "quote": "GD Entry No. 31 dated 30-09-2026 records information of a fire",
     "narrative": "The GD entry No. 31 dated 30-09-2026 records information of a fire at Plot 9, Sector 4."},
    {"kind": "police_intimation", "type": "police", "document": "07-Police intimation.pdf", "page": 1,
     "quote": "We hereby inform the police that a fire occurred at our showroom",
     "narrative": "The insured's letter informs the police that a fire occurred at the showroom on 30-09-2026."},
    {"kind": "fire_service_report", "type": "fire_service", "document": "08-Fire brigade certificate.pdf", "page": 1,
     "quote": "Certified that fire tenders attended the call received at 05:02 AM",
     "narrative": "The fire brigade's certificate, Fire Report No. FS/FBD/412/2026, states that fire tenders "
                  "attended the call received at 05:02 AM on 30-09-2026."},
    {"kind": "newspaper", "type": "media", "document": "09-Newspaper cutting.pdf", "page": 1,
     "quote": "Dainik Qz Samachar edition dated 01-10-2026 reports a fire",
     "narrative": "The newspaper cutting of 01-10-2026 reports a fire at an automobile showroom in Sector 4."},
    {"kind": "police_record", "type": "police", "document": "10-Panchnama.pdf", "page": 1,
     "quote": "Spot panchnama drawn up on 30-09-2026 in the presence of two witnesses",
     "narrative": "The spot panchnama drawn up on 30-09-2026 records burnt spare parts in the first floor store."},
], "paragraphs": []}


class IncidentRouter(FX.ScriptRouter):
    def __init__(self, answer):
        super().__init__()
        self.answer = answer
        self.incident_prompts = []

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        p = str(prompt or "")
        if "'NEWSPAPER CUTTING / POLICE REPORT' section" in p:
            self.calls.append({"task": task, "max_tokens": max_tokens, "head": p[:120]})
            self.incident_prompts.append(p)
            return json.dumps(self.answer, ensure_ascii=False)
        if "Write the 'CONSTRUCTION' section" in p:
            self.calls.append({"task": task, "max_tokens": max_tokens, "head": p[:120]})
            return json.dumps({"facts": [], "paragraphs": []})
        return super().cached_complete(prompt, cache_context, task, max_tokens, system, **kw)


def incident_case(answer, docs):
    c = FX.fire_case()
    c["router"] = IncidentRouter(answer)
    for fn, (t, txt) in docs.items():
        c["repo"]["documents"][fn] = {"doc_type": t}
        c["repo"]["_cache_bundle"] += "\n===== DOCUMENT: %s (TYPE: %s) =====\n[p1]\n%s" % (fn, t, txt)
    return c


def run(case, sid):
    H = FX.Harness(case, sid)
    H.prepare_narrative()
    n = len(case["router"].calls)
    for _ in range(5):
        H.handed()
    handed = H.handed()
    rep = H.generate(dict(handed))
    d, p = H.render(rep)
    return H, n, handed, rep, FX.flat(FX.docx_text(d)), FX.flat(FX.pdf_text(p))


c1 = incident_case(ANSWER, DOCS)
H1, n1, handed1, rep1, dt1, pt1 = run(c1, "zqx_fire1_incident")
val = handed1.get(FS.NEWS_KEY, "")
ok(len(c1["router"].incident_prompts) == 1, "F one incident call at the explicit preparation")
ok(len(c1["router"].calls) == n1, "F GET x6 + generation + render: zero provider calls")
ok(FX.NET["calls"] == 0, "F zero network calls")
vp = val.split("\n\n")
labels = [x for x in vp if x in RTX.INCIDENT_SUBSECTION_LABELS]
ok(labels == [L["police_intimation"], L["police_record"], L["fire_service_report"], L["newspaper"], L["panchanama"]],
   "F the Builder's value carries the subsections in order: %s" % labels)
ok("GD entry No. 31" in val and "No. 245/2026" in val, "F two police records, each kept")
ok("spot panchnama" in val.lower() and vp.index(L["panchanama"]) < [i for i, x in enumerate(vp) if "panchnama" in x.lower()][0],
   "F a panchanama proposed as an FIR prints under Panchanama / Local Authority Record")
for t in (dt1, pt1):
    ok("INCIDENT REPORTING / EXTERNAL CORROBORATION" in t, "F the section title prints")
    ok("NEWSPAPER CUTTING / POLICE REPORT" not in t, "F the old title does not print")
    for lab in labels:
        ok(FX.flat(lab) in t, "F label prints: " + lab)
    ok(FX.flat("Fire Report No. FS/FBD/412/2026") in t, "F the fire brigade's report prints with its number")
    for leak in ("fire1-view", "display_basis", "_fire_ila_canonical", "record_kinds", "fire_service_report",
                 "INCIDENT_SUBSECTION", "INCIDENT_EVIDENCE"):
        ok(leak not in t, "F no internal metadata printed: " + leak)
V1 = rep1["fire_ila"]["values"]
sec = [s for s in rep1["fire_ila"]["sections"] if s.get("key") == "newspaper_police"]
ok(sec and sec[0]["title"] == "INCIDENT REPORTING / EXTERNAL CORROBORATION", "F model section title")
ok(sec and "\n\n".join(sec[0].get("paras") or []) == val, "F Builder == model (SCREEN == REPORT)")
facts = json.loads(handed1.get(FS.FACTS_KEY[FS.NEWS_KEY]) or "{}")
ok(facts.get("version") == "fs2" and len([r for r in facts.get("records") or [] if r.get("grounded")]) == 6,
   "F every record grounded and kept separately in the record (6)")
recs1 = FS.incident_records(handed1)
ok(sorted(r["kind"] for r in recs1) == sorted(["police_record", "police_record", "police_intimation",
                                               "fire_service_report", "newspaper", "panchanama"]),
   "F the surveyor view types each record")
# manual edit of the section prints as typed
pay = dict(handed1)
pay[FS.NEWS_KEY] = "QAINCIDENT typed by the surveyor."
rep_m = H1.generate(pay)
d, p = H1.render(rep_m)
ok("QAINCIDENT typed by the surveyor." in FX.flat(FX.docx_text(d)) and "QAINCIDENT" in FX.flat(FX.pdf_text(p)),
   "F a surveyor's section prints as typed")

# legacy reply shape (no per-record narrative): paragraphs exactly as before
LEG = {"records": [{"type": "police", "document": "06-FIR copy.pdf", "page": 1,
                    "quote": "FIR No. 245/2026 dated 30-09-2026 registered at Police Station Sector 7"}],
       "paragraphs": ["The FIR No. 245/2026 dated 30-09-2026 was registered at Police Station Sector 7."]}
c2 = incident_case(LEG, {"06-FIR copy.pdf": DOCS["06-FIR copy.pdf"]})
H2, n2, handed2, rep2, dt2, pt2 = run(c2, "zqx_fire1_incident_legacy")
ok(handed2.get(FS.NEWS_KEY) == LEG["paragraphs"][0], "F the pre-FIRE-1 reply prints its paragraphs unchanged")
ok(not any(lab in handed2.get(FS.NEWS_KEY, "") for lab in RTX.INCIDENT_SUBSECTION_LABELS), "F legacy: no labels added")
ok(len(c2["router"].calls) == n2, "F legacy: zero calls after preparation")

# no incident record: no call, the heading with an empty body, nothing invented
c3 = FX.fire_case()
c3["router"] = IncidentRouter({"records": [], "paragraphs": []})
H3, n3, handed3, rep3, dt3, pt3 = run(c3, "zqx_fire1_incident_none")
ok(not c3["router"].incident_prompts, "F no media / police record: no incident call")
ok(not str(handed3.get(FS.NEWS_KEY) or "").strip(), "F the section stays blank")
for t in (dt3, pt3):
    ok("INCIDENT REPORTING / EXTERNAL CORROBORATION" in t, "F blank: heading kept")
    ok(all(w not in t.lower() for w in ("no fir", "not reported to the police", "fire brigade was not")),
       "F blank: no invented absence")
codes3 = [f.get("code") for f in json.loads(rep3["fire_ila"]["values"].get("_narrative_consistency") or "[]")]
ok("INCIDENT_EVIDENCE_NOT_ASKED" not in codes3, "F a mention of calling the fire brigade is no authority record")

# ONE kind only -> exactly its own subsection (police / media / panchanama by the model call; the fire
# brigade / a local authority WITHOUT a provider call, from the located records)
def single(sid, docs, answer):
    c = incident_case(answer, docs)
    H_, n_, handed_, rep_, dt_, pt_ = run(c, sid)
    v_ = handed_.get(FS.NEWS_KEY, "")
    return c, v_, [x for x in v_.split("\n\n") if x in RTX.INCIDENT_SUBSECTION_LABELS], dt_, pt_, rep_, n_


R0 = ANSWER["records"]
for tag, docs, recs, want in (
        ("police", {k: DOCS[k] for k in ("06-FIR copy.pdf",)}, [R0[0]], [L["police_record"]]),
        ("media", {k: DOCS[k] for k in ("09-Newspaper cutting.pdf",)}, [R0[4]], [L["newspaper"]]),
        ("panchanama", {k: DOCS[k] for k in ("10-Panchnama.pdf",)}, [R0[5]], [L["panchanama"]])):
    c, v_, labs, dt_, pt_, rep_, n_ = single("zqx_fire1_only_" + tag, docs, {"records": recs, "paragraphs": []})
    ok(len(c["router"].incident_prompts) == 1, "F %s-only: one incident call (the unchanged trigger)" % tag)
    ok(labs == want, "F %s-only: exactly its own subsection %s" % (tag, labs))
    ok(all(FX.flat(w) in dt_ and FX.flat(w) in pt_ for w in want), "F %s-only: printed in DOCX + PDF" % tag)

FB = {k: DOCS[k] for k in ("08-Fire brigade certificate.pdf",)}
c4, v4, labs4, dt4, pt4, rep4, n4 = single("zqx_fire1_only_fire", FB, {"records": [], "paragraphs": []})
ok(not c4["router"].incident_prompts, "F fire-brigade-only: NO provider call (written from the located record)")
ok(labs4 == [L["fire_service_report"]], "F fire-brigade-only: its own subsection %s" % labs4)
ok("Certified that fire tenders attended the call received at 05:02 AM on 30-09-2026" in v4
   and "Fire Report No. FS/FBD/412/2026" in v4, "F fire-brigade-only: the record's own sentence quoted + its reference")
for t in (dt4, pt4):
    ok(FX.flat(L["fire_service_report"]) in t and FX.flat("Fire Report No. FS/FBD/412/2026") in t,
       "F fire-brigade-only: printed in the report")
    ok("Fire brigade certificate.pdf" not in t, "F fire-brigade-only: no file name printed")
f4 = FS.load(rep4["raw_fields"].get(FS.FACTS_KEY[FS.NEWS_KEY]))
ok(f4.get("status") == FS.OK and all(r.get("grounded") and r.get("method") == "deterministic_located_record"
                                     for r in f4.get("records") or []), "F fire-brigade-only: every record grounded, method named")
items4 = [f for f in json.loads(rep4["fire_ila"]["values"].get("_narrative_consistency") or "[]")
          if f.get("code") == "INCIDENT_EVIDENCE_NOT_ASKED"]
ok(not items4, "F fire-brigade-only: no 'not asked' item -- the section is written")
# fire brigade intimation in a claim form + a local authority record, no police / media
FBX = {"12-Claim form.pdf": ("CLAIM_FORM", "Claim form. Two fire tenders doused the fire. The fire brigade was informed "
                                           "by telephone at 05:00 AM on 30-09-2026."),
       "13-Tehsildar report.pdf": ("GENERAL", "Report of the Tehsildar, Faridabad: a fire occurred at Plot 9, Sector 4 "
                                              "on 30-09-2026.")}
c5, v5, labs5, dt5, pt5, rep5, n5 = single("zqx_fire1_only_authority", FBX, {"records": [], "paragraphs": []})
ok(not c5["router"].incident_prompts, "F intimation + local authority: no provider call")
ok(labs5 == [L["fire_service_intimation"], L["local_authority"]], "F intimation + local authority subsections in order %s %s %s" % (labs5, [str(x.get("reason"))[:120] for x in json.loads(rep5["raw_fields"].get("_narrative_removed") or "[]")], [(r.get("document"), r.get("kind"), r.get("grounding")) for r in FS.load(rep5["raw_fields"].get(FS.FACTS_KEY[FS.NEWS_KEY])).get("records") or []]))
ok("Two fire tenders doused" not in v5, "F a tender mention is never written as a record")
# fire brigade + police: one call (the trigger), every kind under its own label in order
cfp, vfp, labsfp, *_ = single("zqx_fire1_fire_police", {k: DOCS[k] for k in ("06-FIR copy.pdf", "08-Fire brigade certificate.pdf")},
                              {"records": [R0[0], R0[3]], "paragraphs": []})
ok(len(cfp["router"].incident_prompts) == 1 and labsfp == [L["police_record"], L["fire_service_report"]],
   "F police + fire brigade: one call, both subsections in order %s" % labsfp)
ok(FX.NET["calls"] == 0, "F zero network / provider calls overall")

print("fire incident reporting: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(bool(FAILS))
