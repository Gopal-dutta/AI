"""tools/test_incremental_reextract.py -- incremental ingestion, complete re-extraction,
fresh ILA regeneration and multi-visit narration (2026-10-24), offline, synthetic.

The REAL path (tools/_incremental_fixture.py): POST /upload -> ingestion (fake embeddings,
a local Qdrant in a temp folder) -> the upload's background report work -> the prefetch ->
the explicit narrative -> GET -> generation -> DOCX + PDF. Every provider entry point and
the socket layer are poisoned; the scripted router counts every call by kind.

  F  FIRST-TIME ILA: every document ingested, extracted, reconciled; the common and the
     report narrative written once; full report; prefetch enabled vs disabled equivalent;
     one visit reads as before (no numbering); three visits batch-uploaded are all narrated.
  I  INCREMENTAL INGESTION: only the new document is ingested / embedded / extracted;
     duplicates (same name, other name) are not ingested; a replaced document supersedes
     its old version (vectors included); a failed document is never report evidence.
  R  RE-EXTRACT + REGENERATION: the upload re-derives facts from ALL documents with no paid
     narrative on a case with a report (stale common narrative kept and flagged); the
     explicit Re-Extract rewrites it; the regeneration is fresh; the current damage position
     is the later inspection's; incremental == batch; a manual edit made against earlier
     evidence prints as typed and is flagged; nothing changed -> nothing re-run or billed.
  T  TEN + ONE: a ten-document first ILA (one a PDF), an eleventh document later, Re-Extract and
     regeneration == all eleven uploaded at once (every narrative request, sections, DOCX / PDF,
     the fact ledger); the PDF read once (the OCR content cache after); none of the earlier ILA's
     prose in a regeneration request; POLICY_ENGINE unset runs v1 and reaches no v2-only function.
  H  HISTORY + SAFETY: earlier narrative assets and report revisions kept; a failed Re-Extract
     keeps the previous complete data; the Re-Extract plan is a read; a removed document
     leaves the case; incomplete pages re-read only on Re-Extract.
  V  VISITS: detection rules, single-visit prompts byte-identical, the visit checks, the
     multi-item quantity rule, one attendee per person across records.
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

import _incremental_fixture as IF                     # noqa: E402  (offline + temp storage)
from fastapi import HTTPException                     # noqa: E402
from backend.api import report as R                   # noqa: E402
from backend.api import upload as U                   # noqa: E402
from backend.api import overrides as OV               # noqa: E402
from backend.rag import (ingestion as ING, doc_repo as DR, report_prefetch as RP,  # noqa: E402
                         survey_visits as SV, fire_evidence as FE, repo_fill as RF)

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


ROUTER, EMBED = IF.ROUTER, IF.EMBED


def mark():
    return len(ROUTER.calls), len(EMBED.texts)


def since(m):
    return ROUTER.calls[m[0]:], EMBED.texts[m[1]:]


def visits_of(pf):
    return json.loads((pf.get("fields") or {}).get("_survey_visits") or "[]")


def findings(gen):
    return json.loads((gen["model"].get("values") or {}).get("_narrative_consistency") or "[]")


def codes(gen):
    return {f["code"] for f in findings(gen)}


def points(sid):
    from backend.vectordb.qdrant_manager import get_qdrant_client
    try:
        pts, _ = get_qdrant_client().scroll(collection_name=ING.sanitize_id(sid), limit=10000, with_payload=True)
    except Exception:
        return []
    return [p.payload or {} for p in pts]


def norm(text, sid):
    return re.sub(r"\s+", " ", str(text or "").replace("SYN/FIRE/INC/" + sid, "REF").replace(sid, "SID")).strip()


ARGS = IF.ARGS
os.environ.update(REPORT_PREFETCH_ENABLED="true", REPORT_PREFETCH_LAZY="false")


# ═════════════════════════════════════════════════════════════════════════════
print("F  first-time ILA: full extraction, enrichment, reconciliation, narrative")
F1 = "syn_inc_f1"
IF.write_api(F1)
m = mark()
up = IF.upload(F1, IF.FIRST)
calls, texts = since(m)
recs = ING.document_records(F1)
ok(up["status"] == "processing" and set(up["files"]) == set(IF.FIRST) and not up["skipped"],
   "F1 all four documents accepted for ingestion")
ok(all(recs[n].get("status") == "indexed" and recs[n].get("sha256") and recs[n].get("chunks", 0) > 0
       for n in IF.FIRST), "F1 every document indexed, with its content hash and its chunks")
ok({"extract:01-Claim intimation.txt", "extract:03-JIR first visit.txt",
    "extract:04-Statement of plant manager.txt", "policy_read"} <= set(calls),
   "F1 every document read by the detailed extraction (the policy by its ONE read): %s" % calls)
ok(calls.count("narrative:about") == 1, "F1 the first-time prefetch writes the common narrative once")
ok(len({p.get("file_name") for p in points(F1)}) == 4, "F1 all four documents searchable (vectors per document)")
pf = IF.read(F1)
ok(pf["status"] == "ready" and pf["evidence"]["status"] == "current" and pf["evidence"]["documents"] == 4,
   "F1 report data ready, built from the case's four documents")
repo = DR.load_repo(F1)
ok(all((repo["documents"][n].get("fact_cache") or {}).get("status") == "complete"
       and repo["documents"][n]["fact_cache"].get("schema") for n in IF.FIRST),
   "F1 each document's fact record: schema, source hash, profile, model, when, complete")
ok(all(repo["documents"][n].get("file_sha256") == recs[n]["sha256"] for n in IF.FIRST),
   "F1 each fact record names the uploaded file it was read from")
ok(pf["narrative_status"] == "missing" and not pf.get("common_narrative_stale"),
   "F1 the report narrative waits for the explicit preparation; the common one is current")
m = mark()
pf = IF.prepare(F1)
calls, _ = since(m)
ok(pf["narrative_status"] == "ready" and calls.count("narrative:fire_observations") == 1
   and "narrative:about" not in calls, "F1 the explicit preparation writes the report narrative once: %s" % calls)
G1 = IF.generate(F1)
S1 = IF.snapshot(F1, G1)
need = ("claim_details", "policy_particulars", "preamble", "about", "circumstances", "eyewitness", "nature",
        "observations", "purview", "insured_claim", "provision", "status", "declaration")
ok(all(S1["sections"].get(k) for k in need), "F1 every Fire ILA section present: %s"
   % [k for k in need if not S1["sections"].get(k)])
ok("8 Nos" in S1["sections"]["claim_details"] and "Solar PV module" in S1["sections"]["claim_details"],
   "F1 the affected items as recorded (8 Nos solar PV modules)")
ok(IF.FX.flat(IF.section(G1["model"], "observations")[len("OBSERVATIONS & FINDINGS"):])[:60] in S1["docx"]
   and "soot" in S1["pdf"], "F1 DOCX and PDF print the report the model holds")
ok(not re.search(r"\b(?:first|second)\s+visit|visit\s+no\b", S1["printed"], re.I)
   and len(visits_of(IF.read(F1))) == 1, "F3 one survey visit: no visit numbering anywhere")
_obs_prompt = next(p for k, p in ROUTER.prompts if k == "narrative:fire_observations")
ok("SURVEY VISITS" not in _obs_prompt and "VISIT-WISE" not in _obs_prompt,
   "F3 one survey visit: the Observations prompt carries no visit block")
ok(json.loads(IF.read(F1)["fields"].get("_narrative_support") or "{}").get("sentences"),
   "F1 the narrative passed the evidence guard (support records kept)")
ok(G1["report"]["release"]["stale_edits"] == [] and not R.narrative_history(F1, "ILA"),
   "F1 a first report: no stale edit, no earlier narrative revision")

# F2: the same documents with the background prefetch disabled -> the Builder's open runs it
os.environ["REPORT_PREFETCH_ENABLED"] = "false"
F2 = "syn_inc_f2"
IF.write_api(F2)
m = mark()
IF.upload(F2, IF.FIRST)
calls, _ = since(m)
ok(not calls and IF.read(F2).get("status") == "not_started",
   "F2 prefetch disabled: the upload ingests only (no extraction, no narrative)")
os.environ["REPORT_PREFETCH_ENABLED"] = "true"
out = IF.refresh(F2)
ok(out.get("started"), "F2 opening the Builder starts the first preparation")
IF.prepare(F2)
S2 = IF.snapshot(F2, IF.generate(F2))
_diff = [k for k in need if norm(S1["sections"].get(k), F1) != norm(S2["sections"].get(k), F2)]
ok(not _diff, "F2 background prefetch on vs off: the same report, section for section (%s)" % _diff)

# F4: three visits documented from the start (+ a telephonic note proposing a visit: no visit)
F4 = "syn_inc_f4"
IF.write_api(F4)
IF.upload(F4, list(IF.DOCS))
pf = IF.read(F4)
_v = visits_of(pf)
ok([v["display"] for v in _v] == ["25-07-2026", "06-08-2026", "20-08-2026"],
   "F4 three genuine visits from the case record, two JIRs and the site MOM: %s" % [v["display"] for v in _v])
ok(not any("10-08-2026" in v["display"] or "28-08-2026" in v["display"] for v in _v),
   "F4 a telephonic discussion and a PROPOSED visit are never visits")
ok(_v[0]["sources"] == ["case record", "joint inspection report"], "F4 one attendance, two records: one visit")
m = mark()
IF.prepare(F4)
G4 = IF.generate(F4)
obs4 = IF.section(G4["model"], "observations")
ok(all(s in obs4 for s in ("During our first visit on 25-07-2026", "During our second visit on 06-08-2026",
                           "During our third visit on 20-08-2026")),
   "F4 Observations & Findings: one visit-wise point per visit, in date order")
ok(obs4.index("first visit") < obs4.index("second visit") < obs4.index("third visit")
   and "soot" in obs4.split("third visit", 1)[1], "F4 ... then the consolidated findings (never replaced)")
_p4 = dict((k, p) for k, p in ROUTER.prompts[m[0]:])
ok("SURVEY VISITS" in _p4["narrative:fire_observations"] and "VISIT-WISE POINTS: 3" in _p4["narrative:fire_observations"],
   "F4 the Observations prompt lists the three visits with the visit-wise rule")
ok("CONSOLIDATED damage position" in _p4["narrative:fire_nature_extent"]
   and "visit-by-visit account belongs to Observations" in _p4["narrative:fire_circumstances"],
   "F4 Nature & Extent consolidated; Circumstances never retells the visits")
ok(not re.search(r"\bour\s+(?:first|second|third)\s+visit", IF.section(G4["model"], "nature"), re.I),
   "F4 Nature & Extent states the consolidated position (no visit numbering)")
ok(not {"VISIT_REFERENCE_UNSUPPORTED", "VISIT_NOT_NARRATED", "VISIT_DATE_MISMATCH"} & codes(G4),
   "F4 the visit checks are silent on a correct visit-wise report: %s" % sorted(codes(G4)))
ok("again on 06-08-2026 and 20-08-2026" in IF.section(G4["model"], "preamble"),
   "F4 the preamble states the later attendances after the first")


# ═════════════════════════════════════════════════════════════════════════════
print("I  incremental ingestion")
INC = "syn_inc_inc"
IF.write_api(INC)
IF.upload(INC, IF.FIRST)
IF.prepare(INC)
GI1 = IF.generate(INC)
before = {n: dict(DR.load_repo(INC)["documents"][n].get("fact_cache") or {}) for n in IF.FIRST}
m = mark()
up = IF.upload(INC, ["05-JIR second visit.txt"])
calls, texts = since(m)
ok(up["files"] == ["05-JIR second visit.txt"], "I1 one new document accepted")
ok(texts and all("RE-INSPECTION" in t or "re-inspection" in t.lower() or "IGBT" in t or "06-08-2026" in t
                 for t in texts), "I1 only the new document's chunks were embedded (%d)" % len(texts))
ok([c for c in calls if c.startswith(("extract:", "policy_read"))] == ["extract:05-JIR second visit.txt"],
   "I1 only the new document was extracted -- no old document re-read, the policy not read again: %s" % calls)
after = DR.load_repo(INC)["documents"]
ok(all(after[n].get("fact_cache") == before[n] for n in IF.FIRST),
   "I1 the four old documents' fact records are reused as they were")
ok(len(after) == 5 and after["05-JIR second visit.txt"]["fact_cache"]["status"] == "complete",
   "I1 the new document's facts join the repository (5 documents)")

m = mark()
d1 = IF.upload(INC, ["03-JIR first visit.txt"])
d2 = IF.upload(INC, ["JIR copy.txt"], {"JIR copy.txt": IF.JIR1})
d3 = IF.upload(INC, ["a.txt", "b.txt"], {"a.txt": "Same new text twice.", "b.txt": "Same new text twice."})
calls, texts = since(m)
ok(d1["status"] == "unchanged" and d1["skipped"] == [{"file": "03-JIR first visit.txt", "reason": "unchanged"}],
   "I2 the same file again: unchanged, not ingested")
ok(d2["status"] == "unchanged" and d2["skipped"][0]["same_as"] == "03-JIR first visit.txt"
   and not os.path.exists(os.path.join(ING.session_upload_dir(INC), "JIR copy.txt")),
   "I2 the same content under another name: a duplicate, never saved or indexed")
ok(d3["files"] == ["a.txt"] and d3["skipped"] == [{"file": "b.txt", "reason": "duplicate", "same_as": "a.txt"}],
   "I2 two identical files in one upload: the second is the first's duplicate")
ok(len([t for t in texts if "Same new text" in t]) == len(texts) and not
   [c for c in calls if c.startswith(("extract:03", "extract:JIR copy"))],
   "I2 no duplicate vectors and no duplicate extraction")
ok(len([p for p in points(INC) if p.get("file_name") == "JIR copy.txt"]) == 0, "I2 the copy has no vectors")
U.remove_document(INC, "a.txt")                         # (the probe file leaves the case again)

# I3: a replaced document (same name, other content), the upload's prefetch LAZY (the
# repo is built at upload -- under the case's own Fire profile -- the report data later)
os.environ["REPORT_PREFETCH_LAZY"] = "true"
_jir1b = IF.JIR1.replace("8 Nos solar PV modules", "9 Nos solar PV modules")
m = mark()
IF.upload(INC, ["03-JIR first visit.txt"], {"03-JIR first visit.txt": _jir1b})
_lazy_calls = since(m)[0]
ok(_lazy_calls == ["extract:03-JIR first visit.txt"],
   "I3 the lazy upload re-reads ONLY the replaced document, under the case's Fire profile: %s" % _lazy_calls)
folder = ING.session_upload_dir(INC)
kept = os.listdir(os.path.join(folder, ".superseded"))
ok(len(kept) == 1 and kept[0].endswith("03-JIR first visit.txt")
   and "8 Nos" in open(os.path.join(folder, ".superseded", kept[0]), encoding="utf-8").read(),
   "I3 the replaced version is kept (audit), never deleted")
_p = [p for p in points(INC) if p.get("file_name") == "03-JIR first visit.txt"]
ok(_p and all("8 Nos" not in str(p.get("text")) for p in _p) and any("9 Nos" in str(p.get("text")) for p in _p),
   "I3 the old version's vectors are gone; only the new text answers")
ev = IF.read(INC)["evidence"]
ok(ev["status"] == "changed" and ev["changes"]["replaced"] == ["03-JIR first visit.txt"],
   "I3 the report data says which document was replaced since it was prepared")
_re = [p for k, p in ROUTER.prompts[m[0]:] if k == "extract:03-JIR first visit.txt"]
ok(_re and "9 Nos" in _re[0] and "8 Nos" not in _re[0], "I3 the replaced document is read again: its NEW text")
m = mark()
IF.refresh(INC)                                         # the Builder opening the case (mode open)
calls, _ = since(m)
ok(not [c for c in calls if c.startswith(("extract:", "policy_read", "narrative:"))],
   "I3 opening the Builder re-derives the report from the stored facts: no re-read, no narrative on a case "
   "with a report: %s" % calls)
ok(IF.read(INC)["evidence"]["status"] == "current", "I3 the report data is current again")
os.environ["REPORT_PREFETCH_LAZY"] = "false"

# I4: a document whose ingestion fails is never report evidence
m = mark()
IF.upload(INC, ["08-Scan.docx", "09-Note.txt"], {"08-Scan.docx": "not a real docx", "09-Note.txt":
                                                 "The insured submitted the electricity bill."})
recs = ING.document_records(INC)
ok(recs["08-Scan.docx"]["status"] == "failed" and recs["08-Scan.docx"]["error"]
   and recs["09-Note.txt"]["status"] == "indexed", "I4 the unreadable file fails alone; its batch-mate is indexed")
ok(not [p for p in points(INC) if p.get("file_name") == "08-Scan.docx"], "I4 a failed document has no vectors")
_pages = RP._get_all_pages(INC, None)
ok(not any(fn == "08-Scan.docx" for fn, _, _ in _pages)
   and any("DOCUMENT_NOT_PROCESSED: 08-Scan.docx" in n for n in RP._COVERAGE_NOTES.get(ING.sanitize_id(INC), [])),
   "I4 the report never reads it, and the surveyor is told why")
_lf = {f["name"]: f for f in U.list_files(INC)["files"]}
ok(_lf["08-Scan.docx"]["status"] == "failed" and not _lf["08-Scan.docx"]["indexed"]
   and "_api_fields.json" not in _lf, "I4 the document list states the failure (and lists no case metadata)")
ok(any(d["name"] == "08-Scan.docx" for d in IF.read(INC)["evidence"]["not_processed"]),
   "I4 the Builder read names the document not processed")
U.remove_document(INC, "08-Scan.docx")
U.remove_document(INC, "09-Note.txt")


# ═════════════════════════════════════════════════════════════════════════════
print("R  re-extract and fresh regeneration")
R1 = "syn_inc_r1"
IF.write_api(R1)
IF.upload(R1, IF.FIRST)
IF.prepare(R1)
GR1 = IF.generate(R1)
about1 = GR1["report"]["raw_fields"].get("about_the_insured")
m = mark()
IF.upload(R1, ["05-JIR second visit.txt"])              # automatic: the upload's background run
calls, _ = since(m)
pf = IF.read(R1)
ok(calls == ["extract:05-JIR second visit.txt", "relevance"],
   "R1 the upload extracts the new JIR only and pays NO narrative on a case with a report: %s" % calls)
ok(pf["fields"].get("about_the_insured") == about1 and pf["common_narrative_stale"] == ["about_the_insured"]
   and "COMMON_NARRATIVE_STALE" in pf["fields"].get("_coverage_notes", ""),
   "R1 About the Insured is kept as it was and flagged as written from earlier evidence")
ok(pf["narrative_status"] == "stale" and pf["narrative_reason"] == "SOURCE_REVISION_CHANGED",
   "R1 the report narrative is stale: never served, never rewritten on its own")
ok(len(DR.load_repo(R1)["documents"]) == 5 and len(visits_of(pf)) == 2,
   "R1 all five documents reconciled: the second JIR's visit is established")
m = mark()
IF.refresh(R1, force=True)                              # the explicit Re-Extract
calls, texts = since(m)
pf = IF.read(R1)
ok(not [c for c in calls if c.startswith(("extract:", "policy_read"))] and not texts,
   "R1 Re-Extract reuses every document's facts (no re-read, no embedding): %s" % calls)
ok(calls.count("narrative:about") == 1 and "dismantled" in pf["fields"].get("about_the_insured", "")
   and not pf["common_narrative_stale"], "R1 Re-Extract rewrites the stale common narrative from ALL documents")
ok(pf["narrative_status"] == "stale", "R1 ... while the report narrative stays the surveyor's explicit regeneration")
ok(pf["fields"].get("date_of_survey") == "25-07-2026"
   and "SURVEY_VISITS_BEYOND_CASE_RECORD" in pf["fields"].get("_coverage_notes", ""),
   "R1 the case record's date of survey keeps its field (API); the later visit is named for the surveyor")
m = mark()
IF.prepare(R1)
calls, _ = since(m)
ok(sum(1 for c in calls if c.startswith("narrative:fire_")) == 5 and "narrative:about" not in calls,
   "R1 the regeneration writes every report section afresh (About already current): %s" % calls)
GR2 = IF.generate(R1)
obs2, nat2 = IF.section(GR2["model"], "observations"), IF.section(GR2["model"], "nature")
ok("IGBT power module" in nat2 and "12 Nos" in nat2, "R1 the fresh Nature & Extent carries the new evidence")
ok("During our first visit on 25-07-2026" in obs2 and "During our second visit on 06-08-2026" in obs2,
   "R3 the second visit established by the new JIR: visit-wise points for both visits")
ok("again on 06-08-2026" in IF.section(GR2["model"], "preamble"), "R3 the preamble names the later visit")
ok(not re.search(r"\bour\s+(?:first|second)\s+visit", nat2 + IF.section(GR2["model"], "circumstances"), re.I),
   "R3 Nature & Extent and Circumstances stay consolidated")
ok(not {"VISIT_REFERENCE_UNSUPPORTED", "VISIT_NOT_NARRATED", "VISIT_DATE_MISMATCH"} & codes(GR2),
   "R3 no visit finding on the regenerated report")
_ci = IF.section(GR2["model"], "claim_details")
ok("Solar PV module" in _ci and "12 Nos" in _ci and "IGBT power module" in _ci,
   "R2 the affected items: the later inspection's current position (12 Nos, internal damage)")
ok("8 Nos" in obs2.split("second visit", 1)[0] and "QUANTITY_DIFFERS" not in codes(GR2),
   "R2 the first visit's own figure (8 Nos) stays its visit's history, never a table conflict")
_att = json.loads(GR2["report"]["raw_fields"].get("_survey_attendees") or "[]")
ok(len(_att) == 1 and len(_att[0].get("source_documents") or []) == 2
   and "; and Qzaran" not in IF.section(GR2["model"], "eyewitness"),
   "R3 one attendee named by both visits' records is ONE person (never 'X; and X')")
ok(GR2["report"]["raw_fields"].get("about_the_insured") != about1 and "dismantled" in IF.section(GR2["model"], "about"),
   "R1 no fact of the old report is recycled: About the Insured is the rewritten one")
hist = R.narrative_history(R1, "ILA")
ok(len(hist) == 1 and hist[0]["sections"] and os.path.exists(os.path.join(
    os.path.dirname(R._narrative_asset_path(R1, "ILA")), "history", hist[0]["id"] + ".narrative.json")),
   "H1 the earlier narrative asset is kept as a recoverable revision")
_ws = json.load(open(R._workspace_report_path(R1, "ILA"), encoding="utf-8"))
ok(_ws["revision"] == 2 and _ws["history"] and _ws["history"][0]["snapshot"] == GR1["report"]["snapshot"],
   "H1 the workspace report names its earlier revision's immutable snapshot")

# R4: the same final documents uploaded together
R4 = "syn_inc_r4"
IF.write_api(R4)
IF.upload(R4, list(IF.FIRST) + ["05-JIR second visit.txt"])
IF.prepare(R4)
GR4 = IF.generate(R4)
ok([v["display"] for v in visits_of(IF.read(R4))] == [v["display"] for v in visits_of(IF.read(R1))],
   "R4 batch vs incremental: the same survey visits")
_cmp = [k for k in ("claim_details", "about", "circumstances", "nature", "observations", "purview", "preamble",
                    "eyewitness") if norm(IF.section(GR4["model"], k), R4) != norm(IF.section(GR2["model"], k), R1)]
ok(not _cmp, "R4 batch vs incremental: the same report, section for section (%s)" % _cmp)
ok(json.loads(GR4["report"]["raw_fields"].get("affected_items_rows") or "[]")
   == json.loads(GR2["report"]["raw_fields"].get("affected_items_rows") or "[]"),
   "R4 batch vs incremental: the same affected-item rows")

# R5: a surveyor edit, then new evidence
R5 = "syn_inc_r5"
IF.write_api(R5)
IF.upload(R5, IF.FIRST)
IF.prepare(R5)
IF.generate(R5)
_typed = "Surveyor's assessment: 8 Nos solar PV modules and the inverter were damaged."
IF._drive(OV.save_overrides_endpoint(R5, OV.OverrideSaveRequest(department="Fire", report_type="ILA",
                                                                field_overrides={"fire_nature_extent": _typed})))
from backend.db.user_overrides_db import get_overrides  # noqa: E402
_ep = get_overrides(R5)["field_edit_provenance"]["fire:ILA"]["fire_nature_extent"]
_rev0 = IF.read(R5)["fields"]["source_revision"]
ok(_ep.get("source_revision") == _rev0 and _ep.get("edited_at"), "R5 the edit records the evidence it was made against")
IF._drive(OV.save_overrides_endpoint(R5, OV.OverrideSaveRequest(department="Fire", report_type="ILA",
                                                                field_overrides={"fire_nature_extent": _typed})))
ok(get_overrides(R5)["field_edit_provenance"]["fire:ILA"]["fire_nature_extent"]["edited_at"] == _ep["edited_at"],
   "R5 an autosave of the same text keeps the edit's own basis")
ok(not IF.read(R5).get("stale_edits"), "R5 an edit made against the current evidence is not flagged")
IF.upload(R5, ["05-JIR second visit.txt"])
pf = IF.read(R5)
ok([e["key"] for e in pf.get("stale_edits") or []] == ["fire_nature_extent"]
   and "MANUAL_EDIT_EVIDENCE_CHANGED" in pf["fields"].get("_coverage_notes", ""),
   "R5 new evidence after the edit: the edit is named for review")
ok(any(i.get("code") == "MANUAL_EDIT_EVIDENCE_CHANGED" and i.get("status") != "resolved"
       for i in pf.get("review_items") or []), "R5 ... as an open release-review item (Fire ILA)")
IF.prepare(R5)
GR5 = IF.generate(R5)
ok(IF.FX.flat(_typed) in IF.FX.flat(IF.section(GR5["model"], "nature")),
   "R5 the surveyor's text prints as typed -- never silently replaced by the regenerated narrative")
ok(GR5["report"]["release"]["stale_edits"] and GR5["report"]["release"]["stale_edits"][0]["key"] == "fire_nature_extent",
   "R5 the draft records the edit made against earlier evidence")
try:
    IF.generate(R5, finalize=True)
    ok(False, "R5 a FINAL issue waits for the review of the edit")
except HTTPException as e:
    ok(e.status_code == 409, "R5 a FINAL issue waits for the review of the edit (409)")

# R6: nothing changed -> nothing re-run, re-read, re-embedded or billed
m = mark()
for _ in range(10):
    IF.read(R1)
out = IF.refresh(R1)
calls, texts = since(m)
ok(not calls and not texts and out == {"status": "ready", "started": False},
   "R6 ten reads and an open of an unchanged case: zero calls, zero embeddings, no run")
m = mark()
IF.refresh(R1, force=True)
calls, texts = since(m)
ok(not calls and not texts, "R6 a Re-Extract of an unchanged case re-reads nothing and pays nothing: %s" % calls)
m = mark()
IF.prepare(R1)
ok(not since(m)[0], "R6 the narrative preparation of a current case makes no call")

# R7: a run is marked BEFORE the endpoint answers -- a read between the answer and the run's
# own start (the Builder's waiting room polls at once) never gets the data being replaced as
# the result; the previous fields stay readable meanwhile
from fastapi import BackgroundTasks                    # noqa: E402
_bt = BackgroundTasks()
_rev_r7 = IF.read(R1)["fields"]["source_revision"]
_out = R.refresh_prefetch(R1, _bt, department="Fire", report_type="ILA", sub_type="Fire", force=True)
_mid = IF.read(R1)
ok(_out.get("started") and _bt.tasks and _mid["status"] == "running"
   and _mid.get("fields", {}).get("source_revision") == _rev_r7,
   "R7 a Re-Extract is 'running' from the moment it is accepted; the previous data stays readable")
IF._run_tasks(_bt)
ok(IF.read(R1)["status"] == "ready", "R7 ... and 'ready' again once the run completes")


# ═════════════════════════════════════════════════════════════════════════════
print("T  ten documents + one later (vs all eleven at once), the OCR cache, the policy engine actually run")
from backend.ocr import engine as OE                                       # noqa: E402
from backend.rag import report_text as RTX                                 # noqa: E402
from backend.policy_engine import (extract as PEX, adapter as PAD, claim as PCL, derive as PDV,  # noqa: E402
                                   layout as PLY, mapping as PMP)
ELEVENTH = "05-JIR second visit.txt"
_PDF = "09-Fire brigade report.pdf"
# Production sets no POLICY_ENGINE: the default must be v1, and no v2-only function of the
# engine (the P8 conversion and its page-text hash, the P7 projection, the P5 claim model,
# the P6 derivation, the P2 layout, the P9 mapping) may be reached by any step of the workflow.
_v2_hits, _v2_saved = [], []


def _v2_poison(name):
    def f(*_a, **_k):
        _v2_hits.append(name)
        raise AssertionError("v2-only %s reached with POLICY_ENGINE unset" % name)
    return f


_engine_env = os.environ.pop("POLICY_ENGINE", None)
for _mod, _fn in ((PEX, "build_conversion"), (PEX, "_text_hash"), (PEX, "read_document"), (PAD, "apply_v2"),
                  (PAD, "to_report_fields"), (PAD, "claim_from_repo"), (PAD, "convert_v1"),
                  (PCL, "build_claim_model"), (PDV, "derive"), (PLY, "parse_document"), (PMP, "map_policy")):
    _v2_saved.append((_mod, _fn, getattr(_mod, _fn)))
    setattr(_mod, _fn, _v2_poison(_fn))
_pdf_reads, _real_pdf = [], OE.extract_pdf_text


def _counted_pdf(path, *a, **k):
    res = _real_pdf(path, *a, **k)
    _pdf_reads.append((os.path.basename(path), bool((res or {}).get("cached"))))
    return res


OE.extract_pdf_text = _counted_pdf
# The offline fixture replaces the Sarvam pre-pass with a counting poison. The PDF path calls
# the pre-pass in cloud mode, so the GENUINE function (a fresh copy of its module) runs here:
# with no cloud OCR provider selected it reads nothing; the socket layer stays poisoned.
import importlib.util as _ilu                                              # noqa: E402
import backend.ocr.sarvam_ocr as _SO                                       # noqa: E402
_so_spec = _ilu.spec_from_file_location("_sarvam_ocr_genuine", _SO.__file__)
_so_real = _ilu.module_from_spec(_so_spec)
_so_spec.loader.exec_module(_so_real)
_poisoned_prepass, _SO.sarvam_prepass = _SO.sarvam_prepass, _so_real.sarvam_prepass
try:
    TB, TI = "syn_inc_t11", "syn_inc_t10"
    IF.write_api(TB)
    m = len(ROUTER.requests)
    IF.upload(TB, list(IF.TEN) + [ELEVENTH])
    IF.prepare(TB)
    GTB = IF.generate(TB)
    _batch_req = {k: (norm(p, TB), norm(c, TB)) for k, p, c in ROUTER.requests[m:] if k.startswith("narrative:")}

    IF.write_api(TI)
    m = mark()
    up = IF.upload(TI, list(IF.TEN))
    calls, _ = since(m)
    recs = ING.document_records(TI)
    ok(sorted(up["files"]) == sorted(IF.TEN) and len(recs) == 10
       and all(r.get("status") == "indexed" and r.get("sha256") for r in recs.values()),
       "T1 a TEN-document first upload: every document indexed with its content hash")
    ok({"extract:" + n for n in IF.TEN if n != "02-Policy schedule.txt"} | {"policy_read"} <= set(calls),
       "T1 every one of the ten documents read by the detailed extraction (the policy by its ONE read)")
    _pr = [r for r in _pdf_reads if r[0] == _PDF]
    ok(len(_pr) >= 2 and _pr[0] == (_PDF, False) and all(c for _n, c in _pr[1:]),
       "T1 the PDF's pages are read ONCE (its first ingestion); every later read -- this case's ingestion of the "
       "same bytes included -- is the OCR content cache: %s" % _pr)
    IF.prepare(TI)
    GT1 = IF.generate(TI)
    ST1 = IF.snapshot(TI, GT1)
    ok(all(ST1["sections"].get(k) for k in need) and len(visits_of(IF.read(TI))) == 1
       and not re.search(r"\b(?:first|second)\s+visit", ST1["printed"], re.I),
       "T1 the ten-document ILA is complete and reads as ONE visit (no visit numbering)")
    _tf = IF.read(TI)["fields"]
    ok(_tf.get("claim_bill_amount") == "16,80,000" and _tf.get("repair_estimate") == "14,20,000",
       "T1 the claim form's formal claim and the repairer's quotation each reach their own field")

    _pdf_n = len(_pdf_reads)
    m = mark()
    up = IF.upload(TI, [ELEVENTH])
    calls, texts = since(m)
    repo = DR.load_repo(TI)
    ok(up["files"] == [ELEVENTH] and [c for c in calls if c.startswith(("extract:", "policy_read"))]
       == ["extract:" + ELEVENTH], "T2 the eleventh document (a second JIR): only it is ingested and extracted: %s"
       % calls)
    ok(texts and all(any(w in t for w in ("RE-INSPECTION", "re-inspection", "IGBT", "06-08-2026")) for t in texts),
       "T2 only the new JIR's chunks are embedded (%d) -- no old document re-embedded" % len(texts))
    ok(all(r[1] for r in _pdf_reads[_pdf_n:]),
       "T2 the old PDF is never read again: every later read is served by the OCR content cache %s"
       % _pdf_reads[_pdf_n:])
    ok(len(repo["documents"]) == 11 and all((repo["documents"][n].get("fact_cache") or {}).get("status") == "complete"
                                             for n in list(IF.TEN) + [ELEVENTH]),
       "T2 eleven fact records: the ten reused, the new one complete")

    old = {k: IF.section(GT1["model"], k) for k in ("about", "circumstances", "nature", "observations", "purview")}
    m = mark()
    _m_rx = m[0]                                         # requests from here on build the regenerated ILA
    IF.refresh(TI, force=True)                           # Re-Extract
    calls, texts = since(m)
    pf = IF.read(TI)
    ok(not [c for c in calls if c.startswith(("extract:", "policy_read"))] and not texts
       and pf["evidence"]["status"] == "current" and pf["evidence"]["documents"] == 11,
       "T3 Re-Extract considers all eleven active documents, re-reads none and embeds nothing: %s" % calls)
    ok(calls.count("narrative:about") == 1 and not pf.get("common_narrative_stale"),
       "T3 ... and rewrites the stale common narrative from all of them")
    _rows = json.loads(pf["fields"].get("affected_items_rows") or "[]")
    ok(any("12" in str(r.get("quantity")) for r in _rows) and any("IGBT" in str(r.get("item")) for r in _rows)
       and pf["fields"].get("claim_bill_amount") == "16,80,000" and pf["fields"].get("repair_estimate") == "14,20,000",
       "T3 the current damage position is the second JIR's while the earlier documents' facts are retained")

    m = len(ROUTER.requests)
    IF.prepare(TI)
    _regen = ROUTER.requests[m:]
    GT2 = IF.generate(TI)
    ok(sorted(k for k, _p, _c in _regen if k.startswith("narrative:fire_")) == sorted(
        k for k in _batch_req if k.startswith("narrative:fire_")),
       "T4 the regeneration rewrites every report narrative section by a call: %s" % [k for k, _p, _c in _regen])
    _req = {k: (norm(p, TI), norm(c, TI)) for k, p, c in ROUTER.requests[_m_rx:] if k.startswith("narrative:")}
    _diff = sorted(k for k in _batch_req if _req.get(k) != _batch_req[k])
    ok(not _diff, "T4 every narrative request (prompt AND cached evidence) equals the all-at-once case's: %s" % _diff)
    _src = norm(" ".join(list(IF.DOCS.values()) + list(IF.MORE_DOCS.values())), TI)
    _stale = [s for sec in old.values() for s in RTX.split_sentences(sec) if len(s) > 40 and norm(s, TI) not in _src]
    _carried = [s for s in _stale if any(norm(s, TI) in p + " " + c for p, c in _req.values())]
    ok(_stale and not _carried, "T4 none of the earlier ILA's own prose (%d sentences) is in any regeneration "
       "request: %s" % (len(_stale), _carried[:2]))
    STB, ST2 = IF.snapshot(TB, GTB), IF.snapshot(TI, GT2)
    _sd = sorted(k for k in set(STB["sections"]) | set(ST2["sections"])
                 if norm(STB["sections"].get(k), TB) != norm(ST2["sections"].get(k), TI))
    ok(not _sd, "T5 regenerated (ten + one) == all eleven at once, section for section: %s" % _sd)
    ok(norm(STB["docx"], TB) == norm(ST2["docx"], TI) and norm(STB["pdf"], TB) == norm(ST2["pdf"], TI),
       "T5 ... the same DOCX text and the same PDF text")
    ok(json.loads(GTB["report"]["raw_fields"].get("affected_items_rows") or "[]")
       == json.loads(GT2["report"]["raw_fields"].get("affected_items_rows") or "[]")
       and [v["display"] for v in visits_of(IF.read(TB))] == [v["display"] for v in visits_of(IF.read(TI))]
       == ["25-07-2026", "06-08-2026"], "T5 ... the same affected-item rows and the same two survey visits")
    _ab = ING.IngestionPipeline(TB).get_report_prefetch("Fire").get("audit") or {}
    _ai = ING.IngestionPipeline(TI).get_report_prefetch("Fire").get("audit") or {}
    ok(_ab.get("counts") and all(json.dumps(_ab.get(k), sort_keys=True) == json.dumps(_ai.get(k), sort_keys=True)
                                 for k in ("counts", "mapped", "unaccounted", "awaiting_owner_stage", "documents")),
       "T6 the material-fact ledger is the same in both workflows: %s" % _ai.get("counts"))
    _eng = [ING.IngestionPipeline(s).get_report_prefetch("Fire").get("engine") or {} for s in (TB, TI)]
    _meta = [g["report"].get("generation_meta") or {} for g in (GTB, GT1, GT2)]
    ok(all(e.get("policy_engine_mode") == "v1" and e.get("policy_engine_env") == "(unset)" for e in _eng + _meta),
       "T7 POLICY_ENGINE unset: every prefetch payload and generated report records the v1 engine")
    ok(not _v2_hits and not any("_policy_derivation" in (g["report"].get("raw_fields") or {})
                                for g in (GTB, GT1, GT2)),
       "T7 no v2-only engine function is reached by upload, first ILA, Re-Extract or regeneration: %s" % _v2_hits)
finally:
    OE.extract_pdf_text = _real_pdf
    _SO.sarvam_prepass = _poisoned_prepass
    for _mod, _fn, _f in _v2_saved:
        setattr(_mod, _fn, _f)
    if _engine_env is not None:
        os.environ["POLICY_ENGINE"] = _engine_env


# ═════════════════════════════════════════════════════════════════════════════
print("H  history, failure safety, the plan, removal, incomplete pages")
_good = IF.read(R1)
_rev = _good["fields"]["source_revision"]
_real = RP._get_all_pages


def _boom(*_a, **_k):
    raise RuntimeError("simulated failure while re-deriving")


RP._get_all_pages = _boom
try:
    RP.precompute_report_assets(R1, None, True, "Fire", "ILA", "Fire", mode="reextract")
finally:
    RP._get_all_pages = _real
pf = IF.read(R1)
ok(pf["status"] == "ready" and pf["fields"]["source_revision"] == _rev and pf.get("refresh_error"),
   "H2 a failed Re-Extract keeps the previous complete report data (and says it failed)")
# a run that never finished (the process died) left 'running' over the last complete fields
ING.IngestionPipeline(R1).set_report_prefetch(dict(pf, status="running"), profile="Fire")
RP._get_all_pages = _boom
try:
    RP.precompute_report_assets(R1, None, True, "Fire", "ILA", "Fire", mode="reextract")
finally:
    RP._get_all_pages = _real
pf = IF.read(R1)
ok(pf["status"] == "ready" and pf["fields"]["source_revision"] == _rev,
   "H2 a crashed run's leftover 'running' state: the last complete data is restored, never lost")
IF.refresh(R1, force=True)                               # (a normal run again)

os.environ["REPORT_PREFETCH_ENABLED"] = "false"          # the upload only ingests
IF.upload(R1, ["06-MOM third visit.txt"])
m = mark()
plan = R.reextract_plan_view(R1, department="Fire")
calls, texts = since(m)
ok(not calls and not texts and plan["read"] == ["06-MOM third visit.txt"] and len(plan["reused"]) == 5,
   "H3 the Re-Extract plan is a read: the new document to read, five reused, zero calls")
ok(plan["estimate"]["extraction_calls"] >= 1 and plan["estimate"]["usd"] >= 0 and "ESTIMATE" in plan["estimate"]["note"]
   and plan["evidence_changes"]["added"] == ["06-MOM third visit.txt"], "H3 ... with an estimated cost (never an "
   "invoice) and the documents added since")
os.environ["REPORT_PREFETCH_ENABLED"] = "true"
IF.refresh(R1, force=True)
ok(len(visits_of(IF.read(R1))) == 3, "H3 the Re-Extract then establishes the third visit")
U.remove_document(R1, "06-MOM third visit.txt")
_r = ING.document_records(R1)["06-MOM third visit.txt"]
ok(_r["status"] == "removed" and os.path.exists(os.path.join(ING.session_upload_dir(R1), _r["kept_as"]))
   and not [p for p in points(R1) if p.get("file_name") == "06-MOM third visit.txt"],
   "H4 a removed document leaves the case (copy kept for audit, vectors dropped)")
ev = IF.read(R1)["evidence"]
ok(ev["status"] == "changed" and ev["changes"]["removed"] == ["06-MOM third visit.txt"],
   "H4 the report data says the document was removed")
IF.refresh(R1, force=True)
ok("06-MOM third visit.txt" not in DR.load_repo(R1)["documents"] and len(visits_of(IF.read(R1))) == 2,
   "H4 after Re-Extract its facts (and its visit) are gone")

# incomplete pages: re-read only on the explicit Re-Extract, only those pages
RS = "syn_inc_retry"
_name = "09-Site notes.txt"
_pages = [(_name, 1, "JOINT INSPECTION REPORT page one: the main panel was found burnt."),
          (_name, 2, "Page two: the DC isolator was found burnt.")]
_sh = hashlib.md5((DR._EXTRACTION_SCHEMA + "\n" + " ".join(str(pn) + ":" + tx for _, pn, tx in _pages))
                  .encode("utf-8", "ignore")).hexdigest()
DR._save_repo(RS, {"documents": {_name: {
    "doc_type": "JIR", "fields": {"damage_description": "main panel burnt"}, "field_pages": {"damage_description": "1"},
    "incomplete_windows": ["2"], "src_hash": _sh, "extraction_profile": "fire", "ps_ctx": "",
    "fact_cache": {"status": "incomplete"}}}})
IF.ANSWERS[_name] = {"cause_of_loss_short": "DC isolator burnt"}
m = mark()
DR.build_repo(_pages, ROUTER, session_id=RS, persist=True, profile="fire")
ok(not since(m)[0] and DR.load_repo(RS)["documents"][_name]["incomplete_windows"] == ["2"],
   "H5 an automatic run reuses the record as it is (named incomplete, never re-billed on its own)")
m = mark()
DR.build_repo(_pages, ROUTER, session_id=RS, persist=True, profile="fire", retry_incomplete=True)
_pr = [p for k, p in ROUTER.prompts[m[0]:] if k == "extract:" + _name]
rec = DR.load_repo(RS)["documents"][_name]
ok(len(_pr) == 1 and "DC isolator" in _pr[0] and "main panel" not in _pr[0],
   "H5 Re-Extract re-reads ONLY the incomplete page, from the stored text")
ok(rec["incomplete_windows"] == [] and rec["fields"]["damage_description"] == "main panel burnt"
   and rec["fields"]["cause_of_loss_short"] == "DC isolator burnt" and rec["fact_cache"]["status"] == "complete",
   "H5 ... and merges it: the earlier facts kept, the record complete")


# ═════════════════════════════════════════════════════════════════════════════
print("V  visits: detection, prompts, checks, quantities")
ok(SV.display([(2026, 10, 2), (2026, 10, 3), (2026, 10, 4)]) == "02-10-2026, 03-10-2026 and 04-10-2026",
   "V1 a multi-day attendance prints every day")
ok(SV._remote({"place_held_at": "Telephonic discussion"}) and SV._remote({"place_held_at": "Insurer's office, Delhi"})
   and not SV._remote({"place_held_at": "Plant site, Qzpur"}), "V1 a call / an office meeting is no site visit")
ok(SV._FUTURE_RE.search("We propose to visit the site again on 28-08-2026.")
   and SV._REPAIRER_RE.search("The OEM technician visited the site on 12-08-2026."),
   "V1 a proposed visit and a repairer's visit are not ours")
_pk = json.loads(IF.read(F1)["fields"].get("_fire_evidence_package") or "{}")
_pk1 = dict(_pk, visits=[{"display": "25-07-2026", "label": "first", "dates": [[2026, 7, 25]]}])
_pk0 = {k: v for k, v in _pk.items() if k != "visits"}
ok(all(FE.render(_pk1, k) == FE.render(_pk0, k) for k in FE._VISIT_SECTIONS),
   "V2 ONE visit: every Fire prose prompt is byte-identical to the prompt before visits existed")
_two = [{"display": "25-07-2026", "label": "first", "dates": [[2026, 7, 25]], "sources": ["case record"]},
        {"display": "06-08-2026", "label": "second", "dates": [[2026, 8, 6]], "sources": ["joint inspection report"]}]


def _chk(obs, visits, nature=""):
    """The VISIT_* codes the consistency check names for these Observations."""
    secs = [{"key": "claim_details", "kind": "table", "rows": []},
            {"key": "nature", "kind": "paras", "paras": [nature] if nature else []},
            {"key": "observations", "kind": "bullets", "items": list(obs)}]
    return {f["code"] for f in FE.check(secs, [], {}, {"visits": visits, "survey": {"our_observation_allowed": True}})
            if f["code"].startswith("VISIT_")}


ok("VISIT_REFERENCE_UNSUPPORTED" in _chk(["During our first visit on 25-07-2026, we examined the room."], _two[:1]),
   "V3 one visit: 'our first visit' is named (no numbering of a single visit)")
ok("VISIT_REFERENCE_UNSUPPORTED" in _chk(["During our third visit on 20-08-2026, we saw X."], _two),
   "V3 a visit the evidence does not establish is named")
ok("VISIT_NOT_NARRATED" in _chk(["During our first visit on 25-07-2026, we examined the room."], _two),
   "V3 an established visit with no visit-wise point is named")
ok("VISIT_DATE_MISMATCH" in _chk(["During our second visit on 25-07-2026, we saw X.",
                                  "During our first visit on 25-07-2026, we saw Y."], _two),
   "V3 a visit given another visit's date is named")
ok(not _chk(["During our first visit on 25-07-2026, we examined X.", "During our second visit on 06-08-2026, we saw Y."],
            _two), "V3 a correct visit-wise report: no visit finding")
ok(not _chk([], _two), "V3 an empty (stale / missing) Observations section is the narrative's state, no finding")
_rows = [{"item": "Solar PV module", "quantity": "12"}, {"item": "IGBT power module", "quantity": "1"}]


def _q(sent):
    return {f["code"] for f in FE.check([{"key": "nature", "kind": "paras", "paras": [sent]}], _rows, {}, {"survey": {}})}


ok("QUANTITY_DIFFERS" not in _q("The IGBT power module was burnt and 12 Nos solar PV modules were damaged."),
   "V4 one figure beside one of several items belongs to that item (no false quantity conflict)")
ok("QUANTITY_DIFFERS" in _q("The solar PV modules were damaged, 9 Nos in all."),
   "V4 a quantity the table states differently is still named")
_repo = {"_profile": "fire", "documents": {
    "jirA.txt": {"doc_type": "JIR", "src_hash": "aa", "fields": {"date_of_survey": "25-07-2026", "item_quantities": [
        {"item": "Solar PV module", "quantity": "8", "unit": "Nos", "condition": "Damaged"}]}},
    "jirB.txt": {"doc_type": "JIR", "src_hash": "bb", "fields": {"date_of_survey": "06-08-2026", "item_quantities": [
        {"item": "Solar PV module", "quantity": "12", "unit": "Nos", "condition": "Damaged"}]}}}}
_repo["by_field"] = {"item_quantities": [{"value": d["fields"]["item_quantities"], "source": n, "doc_type": "JIR"}
                                         for n, d in _repo["documents"].items()]}
_picked = RF.pick_loss_item_list(_repo)
ok(_picked and _picked[1] == "jirB.txt" and _repo.get("_item_position_updates") == [
    {"item": "Solar PV module", "earlier": "8", "earlier_source": "jirA.txt", "current": "12",
     "current_source": "jirB.txt"}],
   "V5 equal damage lists of two visits: the later inspection is the current position, the earlier figure named")
_repo["documents"]["jirA.txt"]["fields"]["item_quantities"].append({"item": "DC cable", "quantity": "40",
                                                                   "unit": "m", "condition": "Burnt"})
_repo["documents"]["jirB.txt"]["fields"]["item_quantities"].append({"item": "Inverter", "quantity": "1",
                                                                   "unit": "No", "condition": "Burnt internally"})
_repo["by_field"] = {"item_quantities": [{"value": d["fields"]["item_quantities"], "source": n, "doc_type": "JIR"}
                                         for n, d in _repo["documents"].items()]}
_picked = RF.pick_loss_item_list(_repo)
ok(_picked and _picked[1] == "jirB.txt" and _repo.get("_loss_list_tie_basis") == "latest_visit",
   "V5 two different lists of equal rank: the latest visit's own record, the choice named")
_r1 = copy.deepcopy(_repo)
_r1["documents"]["jirB.txt"]["fields"]["date_of_survey"] = "25-07-2026"
_picked = RF.pick_loss_item_list(_r1)
ok(_picked and _picked[1] == "jirA.txt" and _r1.get("_loss_list_tie_basis") is None,
   "V5 one visit (same day): the content order decides, exactly as before")
_r2 = copy.deepcopy(_repo)
_r2["documents"]["jirA.txt"]["fields"]["date_of_survey"] = "2026-07-25"
_r2["documents"]["jirB.txt"]["fields"]["date_of_survey"] = "2026-08-06"
_picked = RF.pick_loss_item_list(_r2)
ok(_picked and _picked[1] == "jirB.txt" and _r2.get("_loss_list_tie_basis") == "latest_visit",
   "V6 ISO survey dates on the records: the later inspection is still the current position")
# the case record holds its date of survey as the API sends it (ISO: case_api passes surveyDate through)
_vr = {"_profile": "fire", "documents": {
    "jir2.txt": {"doc_type": "JIR", "src_hash": "cc", "fields": {"date_of_survey": "2026-08-06",
                                                                   "place_held_at": "Plant site, Qzpur"}},
    "mom0.txt": {"doc_type": "MOM", "src_hash": "dd", "fields": {"meeting_date": "2026-07-10",
                                                                   "place_held_at": "Plant site, Qzpur"}}}}
_vf = {"date_of_survey": "2026-07-25", "date_of_loss": "2026-07-20"}
_vp = {"date_of_survey": {"source": "website_api"}}
_vh = SV.visit_history(_vr, _vf, _vp)
ok([v["display"] for v in _vh] == ["25-07-2026", "06-08-2026"] and _vh[0]["sources"] == ["case record"],
   "V6 the case record's ISO date of survey is the first visit; a record dated before the ISO date of loss is none")
_vf2 = dict(_vf)
RP._record_survey_visits(_vr, _vf2, _vp)
ok("SURVEY_VISITS_BEYOND_CASE_RECORD" in str(_vf2.get("_coverage_notes") or ""),
   "V6 a visit beyond the case record's ISO date of survey is named to the surveyor")

ok(IF.FX.NET["calls"] == 0 and not ROUTER.unknown, "zero network; only scripted prompt families (%s)"
   % ROUTER.unknown[:2])

print("\nincremental re-extract: %d checks, %d failed" % (CHECKS, len(FAILS)))
for f in FAILS:
    print("  - " + f)
sys.exit(1 if FAILS else 0)
