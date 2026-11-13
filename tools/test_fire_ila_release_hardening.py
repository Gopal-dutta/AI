"""tools/test_fire_ila_release_hardening.py -- the 2026-10-21 Fire ILA hardening pass, offline.

Zero provider / network calls (every provider entry point, Sarvam and the socket layer
poisoned); storage is a temporary tree; no real case, insurer or insured.

  G  THE RELEASE GATE: every narrative consistency finding and every review point of the
     surveyor's own text carries a stable, version-bound id and a SEVERITY; a CRITICAL or
     MAJOR item without an attributed, evidence-linked record leaves the report a draft and
     a FINAL issue is refused (409 NARRATIVE_REVIEW_REQUIRED); a critical one is never
     resolved by 'the text stands'; a changed sentence, changed evidence or a new narrative
     re-opens it; an autosave never resolves anything; the conflict gate is unchanged;
     Engineering is untouched.
  K  CROSS-SECTION CONSISTENCY: replacement equipment, the four event dates, place of loss
     vs survey site, amount roles, claimed / observed / verified, dropped table rows,
     persons met, the case record's display values, the statement quotation -- each fires
     on its defect and stays silent otherwise.
  F  FILE NAMES / UPLOAD ORDER: documents are ordered by content (never names) for every
     first-wins reader; equal-authority disagreements are named, never silently chosen
     (formal claim figure, appointment mails, statement makers, equal damage lists); the
     insurer address comes from content-labelled offices by authority; the REAL path under
     honest, misleading and reversed names prints the same report.
  R  ONE CONTROLLED AI CORRECTION: off by default; explicit, attributed, cost-capped, one
     attempt per text, never a surveyor's text or the statement; kept only when the guard and
     the check pass it; recorded with the asset; the replaced text is a superseded copy.
  C  COST: the OCR ledger summary (native INR, unknown never 0), the ledger read path adds
     nothing, stages grouped; the revision's estimate is computed before any call.
  N  AN UNFINISHED GENERATION: a narrative run whose provider calls did not complete (the HTTP
     400 / blocked-budget shape) writes no completion marker and persists nothing as the asset;
     the failure is recorded and named on every read (GENERATION_FAILED), never retried on its
     own; a failed regeneration leaves the finished asset as it was; a marker with no section
     (the old rule's leftover) is no finished narrative; Engineering ILA the same; the prefetch's
     common narrative names a section it could not write.
  B  THE BUILDER (AppTest of the real frontend): the release review panel with severity,
     the exact sentence, evidence, action and status; a resolution record; FINAL waits;
     the AI correction offer only when enabled.
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                    # noqa: E402

BASE = Path(tempfile.mkdtemp(prefix="fire_release_hardening_"))
FX.offline(str(BASE))
for _d in ("doc_repo", "field_cache", "storage", "uploads", "reports", "report_count", "ledger", "ocr_ledger"):
    (BASE / _d).mkdir(exist_ok=True)
os.environ.update(DOC_REPO_DIR=str(BASE / "doc_repo"), FIELD_CACHE_DIR=str(BASE / "field_cache"),
                  STORAGE_DIR=str(BASE / "storage"), POLICY_ENGINE="v1")
os.environ.pop("FIRE_NARRATIVE_REVISION_ENABLED", None)
import backend.db.user_overrides_db as UO              # noqa: E402
UO._DB_PATH = str(BASE / "storage" / "chat.db")
import backend.rag.report_prefetch as RP               # noqa: E402
RP._report_count_dir = lambda sid: str(BASE / "report_count" / sid)
import backend.rag.business_lookup as BL               # noqa: E402
BL.lookup_insured_business = lambda name: ""
import backend.llm.router as RT                         # noqa: E402
RT._LEDGER_DIR = BASE / "ledger"
RT._SPEND_FILE = BASE / "credit_spend.json"
import backend.rag.doc_repo as DR                       # noqa: E402
import backend.rag.ingestion as _ING                    # noqa: E402
_REAL_PIPELINE = _ING.IngestionPipeline                 # the fixture Harness replaces it globally
from fastapi import HTTPException                        # noqa: E402
from backend.api import report as R                     # noqa: E402
from backend.rag import (evidence_reconcile as ER, fire_evidence as FE, party_resolver as PR,  # noqa: E402
                         repo_fill as RF, repo_narrative as RN, statement_fidelity as SF)

CHECKS, FAILS = 0, []
_ORIG_LOAD_REPO = DR.load_repo
_ORIG_GET_ROUTER = RT.get_router


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def codes(findings, section=None):
    return {f["code"] for f in findings if section is None or f["section"] == section}


# ═════════════════════════════════════════════════════════════════════════════
print("G  the release gate: severity, version-bound ids, attributed resolutions")
ok(FE.severity("OBSERVATION_WITHOUT_SURVEY_RECORD") == "critical" and FE.severity("IDENTIFIER_VARIANT") == "critical"
   and FE.severity("POLICY_TERM_NOT_ADDRESSED") == "critical" and FE.severity("MONEY_ROLE_MISMATCH") == "critical",
   "G1 unsupported observations, identity conflicts, policy terms and amount roles are CRITICAL")
ok(FE.severity("ALLEGATION_AS_FINDING", "cause") == "critical" and FE.severity("ALLEGATION_AS_FINDING", "nature")
   == "major", "G1 an unsupported cause conclusion is CRITICAL, a reported account elsewhere MAJOR")
ok(FE.severity("CHRONOLOGY_REPEATED") == "major" and FE.severity("CAPACITY_DIFFERS") == "major"
   and FE.severity("NO_SUCH_CODE") == "major", "G1 repetition / capacities are MAJOR; an unknown code is reviewed")
_f = {"code": "CAPACITY_DIFFERS", "section": "observations", "detail": "the observations states 160 kVA",
      "text": "The 160 kVA transformer was damaged on 28-09-2026.", "values": ["160 kVA (observations)"]}
_id = ER.finding_id(_f, "rev1|fire-n7:ILA")
ok(_id == ER.finding_id(dict(_f, text="The 160 KVA  transformer was damaged on 28/09/2026."), "rev1|fire-n7:ILA"),
   "G2 a presentation pass (spacing, casing, date format) is the same item -- the Builder's record still counts")
ok(_id != ER.finding_id(dict(_f, text="The 160 kVA transformer was burnt on 28-09-2026."), "rev1|fire-n7:ILA")
   and _id != ER.finding_id(dict(_f, values=["63 kVA (observations)"]), "rev1|fire-n7:ILA"),
   "G2 a changed word or figure is a NEW item")
ok(_id != ER.finding_id(_f, "rev2|fire-n7:ILA") and _id != ER.finding_id(_f, "rev1|fire-n8:ILA"),
   "G2 changed evidence (source revision) or a new narrative (asset) re-opens every item")
_fields = {"source_revision": "rev1", "narrative_asset": "fire-n7:ILA",
           "_narrative_consistency": json.dumps([
               dict(_f, severity="major", category="Equipment capacity", action="Reconcile."),
               {"code": "OBSERVATION_WITHOUT_SURVEY_RECORD", "section": "observations", "severity": "critical",
                "detail": "'We observed the bushings broken' states our observation", "text": "We observed the bushings broken.",
                "values": [], "evidence": [], "action": "Remove or attribute."},
               {"code": "X_MINOR", "section": "nature", "severity": "minor", "detail": "wording", "text": "t"}])}
items = ER.release_items(_fields, None, [{"section": "fire_observations", "text": "We saw it.",
                                          "reason": "OBSERVATION_UNSUPPORTED"}],
                         [{"code": "STATEMENT_REVIEW_REQUIRED", "detail": "not verified"}])
_by = {i["code"]: i for i in items}
ok({"CAPACITY_DIFFERS", "OBSERVATION_WITHOUT_SURVEY_RECORD", "X_MINOR", "NARRATIVE_EDIT_REVIEW",
    "STATEMENT_REVIEW_REQUIRED"} == set(_by), "G3 narrative findings, the surveyor-edit review and the statement "
   "blockers are ONE list: %s" % sorted(_by))
ok(_by["X_MINOR"]["resolution"] == "none" and _by["NARRATIVE_EDIT_REVIEW"]["severity"] == "major"
   and _by["STATEMENT_REVIEW_REQUIRED"]["resolution"] == "statement_review",
   "G3 minor never blocks; the surveyor's own text is reviewed (MAJOR); a statement is approved in its own review")


def rec(item, basis, note="", by="Surveyor A", at="2026-10-21T10:00:00"):
    return {"conflict_id": item["id"], "readings": item.get("note", ""), "confirmed_value": "", "basis": basis,
            "basis_note": note, "confirmed_by": by, "confirmed_at": at}


crit, maj = _by["OBSERVATION_WITHOUT_SURVEY_RECORD"], _by["CAPACITY_DIFFERS"]
for r_, why in ((rec(crit, "ACKNOWLEDGED_AS_WRITTEN"), "only acknowledges a CRITICAL finding"),
                (rec(crit, "EVIDENCE_LOCATED"), "names no evidence"),
                (rec(crit, "EVIDENCE_LOCATED", "JIR page 2", by=""), "is not attributed"),
                (rec(crit, "TYPED", "x"), "states no review basis")):
    st_ = ER.confirmation_status(_fields, [r_], review=items)
    ok(any(x["id"] == crit["id"] and x["status"] == "open" for x in st_["unresolved_review"])
       and any(why in x["reason"] for x in st_["rejected"]), "G4 a record that %s does not resolve a critical item"
       % why)
st_ = ER.confirmation_status(_fields, [rec(crit, "EVIDENCE_LOCATED", "joint inspection report page 2"),
                                       rec(maj, "ACKNOWLEDGED_AS_WRITTEN")], review=items)
ok([x["code"] for x in st_["unresolved_review"]] == ["NARRATIVE_EDIT_REVIEW"],
   "G4 an item without its own record stays open (the surveyor's text review)")
st_ = ER.confirmation_status(_fields, [rec(crit, "EVIDENCE_LOCATED", "joint inspection report page 2"),
                                       rec(maj, "ACKNOWLEDGED_AS_WRITTEN"),
                                       rec(_by["NARRATIVE_EDIT_REVIEW"], "PHYSICAL_VERIFICATION",
                                           "seen at our survey on 02-10-2026")], review=items)
ok(not st_["unresolved_review"] and st_["state"] == "FINAL_READY"
   and {x["code"]: x["status"] for x in st_["review"]}["X_MINOR"] == "info",
   "G4 an evidence-linked record resolves the critical item, a documented review the major one")
ok(ER.confirmation_status(_fields, [rec(_by["STATEMENT_REVIEW_REQUIRED"], "EVIDENCE_LOCATED", "x")],
                          review=items)["rejected"], "G4 a record never resolves a statement (its own review does)")
_stale = dict(rec(crit, "EVIDENCE_LOCATED", "JIR p2"), conflict_id=ER.finding_id(
    {"code": crit["code"], "section": crit["section"], "text": crit["text"]}, "rev0|fire-n7:ILA"))
ok(any(x["id"] == crit["id"] for x in ER.confirmation_status(_fields, [_stale], review=items)["unresolved_review"]),
   "G4 a record made on earlier evidence names no current item and resolves nothing")
_ID = ("IDENTIFIER_CONFLICT: container number stated as ABCU1234567 (a.pdf) / ABCU1234568 (b.jpg) - requires "
       "confirmation and is printed nowhere")
_ok_c = {"conflict_id": ER.conflict_id(_ID), "readings": _ID, "confirmed_value": "ABCU1234567",
         "basis": "PHYSICAL_VERIFICATION", "confirmed_by": "Surveyor A", "confirmed_at": "2026-10-21T10:00:00"}
ok(not ER.confirmation_status({"_fact_conflicts": _ID}, [_ok_c])["unconfirmed_critical"]
   and ER.confirmation_status({"_fact_conflicts": _ID}, [])["unconfirmed_critical"],
   "G4 the conflict gate is unchanged (a confirmed conflict releases, an open one blocks)")


# ═════════════════════════════════════════════════════════════════════════════
print("K  cross-section consistency: the new checks fire on their defect, never on a clean report")


def secs(circ="", nature="", obs=(), cause="", items="", claim_rows=(), intro="", insured_claim=""):
    out = [{"key": "claim_details", "kind": "table",
            "rows": [{"label": "AFFECTED ITEMS", "value": items}] + [{"label": a, "value": b} for a, b in claim_rows]},
           {"key": "circumstances", "kind": "paras", "paras": [circ] if circ else []},
           {"key": "nature", "kind": "paras", "paras": [nature] if nature else []},
           {"key": "observations", "kind": "bullets", "items": list(obs)},
           {"key": "purview", "kind": "subsections", "subsections": [
               {"num": "i.", "title": "CAUSE OF LOSS", "paras": [cause] if cause else []}]},
           {"key": "insured_claim", "kind": "paras", "paras": [insured_claim] if insured_claim else []}]
    if intro:
        out.insert(2, {"key": "eyewitness", "kind": "statement", "blocks": [{"intro": [intro], "quote": ["x"]}]})
    return out


ROWS = [{"item": "HT Bushing", "quantity": "3 Nos", "condition": "Broken", "specification": "63 kVA transformer",
         "source_document": "jir.pdf", "row_id": "jir.pdf#1", "source_page": "1"},
        {"item": "LT Terminal Box", "quantity": "1 No", "condition": "Bend", "source_document": "jir.pdf",
         "row_id": "jir.pdf#2", "source_page": "1"}]
PK = {"survey": {"our_observation_allowed": True, "records": [], "survey_site": "", "place_of_loss_documents": ""},
      "inventory": [], "other_damage": [], "policy": {}, "statements": [], "chronology": [], "mechanism": []}
F0 = {"date_of_loss": "28-09-2026", "date_of_intimation": "29-09-2026", "date_of_survey": "02-10-2026"}
# 2026-10-22: a consistent report states the facts, never organised around document names
clean = secs(circ="On 28-09-2026, a truck reportedly hit the pole.",
             nature="The HT bushings of the 63 kVA transformer were broken.", obs=["The LT terminal box was bent."],
             cause="It is reported that a truck hit the pole; the peril requires confirmation.",
             items="HT Bushing, LT Terminal Box", claim_rows=[("DATE OF LOSS", "28-09-2026")])
ok(FE.check(clean, ROWS, F0, PK) == [], "K0 a consistent report: no finding %s" % FE.check(clean, ROWS, F0, PK))
k1 = FE.check(secs(obs=["The statement further records that the damaged transformers were replaced on the same "
                        "day (28-09-2026) with a 160 kVA transformer to restore supply."],
                   items="HT Bushing", claim_rows=[("DATE OF LOSS", "28-09-2026")],
                   circ="On 28-09-2026 a truck hit the pole."), ROWS, F0, PK)
ok("REPLACEMENT_REFERENCE" in codes(k1) and "CAPACITY_DIFFERS" not in codes(k1)
   and "CHRONOLOGY_REPEATED" not in codes(k1),
   "K1 a replacement unit's rating is a REPLACEMENT_REFERENCE (major), never a capacity conflict or a retold "
   "incident: %s" % sorted(codes(k1)))
_k1 = next((f for f in k1 if f["code"] == "REPLACEMENT_REFERENCE"), {})
ok(_k1.get("severity") == "major" and "160 kVA" in " ".join(_k1.get("values") or []) and _k1.get("evidence")
   and _k1.get("action") and str(_k1.get("text")).startswith("The statement further records"),
   "K1 the finding carries its sentence, the values, the evidence (table source) and the action")
k1b = FE.check(secs(nature="The 160 kVA transformer's bushings were broken.", items="HT Bushing"), ROWS, F0, PK)
ok("CAPACITY_DIFFERS" in codes(k1b), "K1 a capacity the table does not state (no replacement) is still named")
k2 = FE.check(clean, ROWS + [{"item": "New transformer 160 kVA",
                              "condition": "installed in place of the damaged unit"}], F0, PK)
ok("REPLACEMENT_IN_TABLE" in codes(k2) and FE.severity("REPLACEMENT_IN_TABLE") == "critical",
   "K2 replacement equipment listed as an affected item is CRITICAL")
k3 = FE.check(secs(circ="The loss was intimated to the insurers on 02-10-2026.", items="HT Bushing",
                   claim_rows=[("DATE OF LOSS", "28-09-2026"), ("DATE OF INTIMATION TO US", "29-09-2026"),
                               ("DATE OF SURVEY", "02-10-2026")]), ROWS, F0, PK)
ok("DATE_ROLE_MISMATCH" in codes(k3), "K3 the intimation given the survey's date is named (four events, four dates)")
ok("DATE_ROLE_MISMATCH" not in codes(FE.check(secs(circ="The loss was intimated to the insurers on 29-09-2026.",
                                                   claim_rows=[("DATE OF LOSS", "28-09-2026"),
                                                               ("DATE OF INTIMATION TO US", "29-09-2026")]),
                                              ROWS, F0, PK)), "K3 the intimation on its own date: silent")
PK4 = dict(PK, survey=dict(PK["survey"], survey_site="Qzline Repair Works, Industrial Estate, Qzmount",
                           place_of_loss_documents="Sub-station Ward 7, Qzcity"))
k4 = FE.check(secs(circ="The fire broke out at Qzline Repair Works in the Industrial Estate."), ROWS, F0, PK4)
ok("LOCATION_MERGED" in codes(k4), "K4 the occurrence placed at the survey site is named (two places stay two)")
ok("LOCATION_MERGED" not in codes(FE.check(secs(circ="The fire broke out at the sub-station of Ward 7."), ROWS, F0,
                                           PK4)), "K4 the occurrence at the place of loss: silent")
F5 = dict(F0, md_intimated_loss="5,00,000", claim_bill_amount="4,20,000")
k5 = FE.check(secs(insured_claim="The insured has lodged a formal claim of Rs. 5,00,000 towards the items."),
              ROWS, F5, PK)
ok("MONEY_ROLE_MISMATCH" in codes(k5) and FE.severity("MONEY_ROLE_MISMATCH") == "critical",
   "K5 the estimate's figure stated as the formal claim is a CRITICAL amount-role finding")
ok("MONEY_ROLE_MISMATCH" not in codes(FE.check(secs(insured_claim="The insured has intimated an estimated loss of "
                                                                  "Rs. 5,00,000 towards the items."), ROWS, F5, PK)),
   "K5 each figure under its own role: silent")
R6 = ROWS + [{"item": "Battery bank", "verification_status": "NOT_PHYSICALLY_VERIFIED", "source_document": "list.pdf"}]
k6 = FE.check(secs(obs=["We observed that the battery bank was burnt."]), R6, F0, PK)
ok("VERIFICATION_STATUS_CONFLICT" in codes(k6), "K6 an item recorded as NOT physically verified, stated as observed")
ok("VERIFICATION_STATUS_CONFLICT" not in codes(FE.check(secs(obs=["The battery bank was not physically verified."]),
                                                        R6, F0, PK)), "K6 stated as not verified: silent")
F7 = dict(F0, fire_item_rows_source=json.dumps([{"item": "HT Bushing", "row_id": "jir.pdf#1"},
                                                {"item": "Radiator fins", "row_id": "jir.pdf#3",
                                                 "source_document": "jir.pdf", "source_page": "1"}]))
ok("AFFECTED_ROW_DROPPED" in codes(FE.check(clean, ROWS, F7, PK)), "K7 a damaged source row the table lost is named")
ok("AFFECTED_ROW_DROPPED" not in codes(FE.check(clean, ROWS, F7, PK, table_edited=True)),
   "K7 the surveyor's own table is theirs (never compared)")
F8 = dict(F0, _survey_attendees=json.dumps([{"name": "Qzam Rao", "designation": "Senior Executive"}]),
          insured="M/s. Qzeta Power Supply Limited")
k8 = FE.check(secs(intro="During our survey, we met with Qzar Bhatt, Site Engineer, and recorded the statement."),
              ROWS, F8, PK)
ok("PERSON_UNSUPPORTED" in codes(k8) and FE.severity("PERSON_UNSUPPORTED") == "critical",
   "K8 a person named as met that no meeting record names is CRITICAL")
ok("PERSON_UNSUPPORTED" not in codes(FE.check(secs(
    intro="During our survey, we met with Qzam Rao, Senior Executive and representative of the insured, M/s. Qzeta "
          "Power Supply Limited, and recorded the statement."), ROWS, F8, PK)),
   "K8 the recorded attendee, the designation and the insured: silent")
k10 = FE.check(secs(cause="However, the documents and evidence available point to a different peril. The cause "
                          "requires confirmation."), ROWS, F0, PK)
ok("ORPHAN_CONNECTIVE" in codes(k10, "cause") and FE.severity("ORPHAN_CONNECTIVE") == "major",
   "K10 a section opening by answering a sentence that is not there ('However, ...') is named (MAJOR)")
ok("ORPHAN_CONNECTIVE" not in codes(FE.check(secs(cause="The cause is not established. However, the documents "
                                                        "report a fire."), ROWS, F0, PK)),
   "K10 a connective answering the section's own earlier sentence: silent")
_sup11 = {"sentences": [{"section": sec, "status": "kept", "text": t,
                         "claims": [{"support_type": "SUPPORTED", "source_document": "mail.pdf"}]}
                        for sec, t in (("fire_nature_extent", "The Insured attributed the fire to a short circuit."),
                                       ("fire_observations", "GST registration certificate in the name of the "
                                                             "insured was collected."),
                                       ("fire_observations", "The survey was conducted on 06-10-2026 at the "
                                                             "insured's outlet."),
                                       ("fire_observations", "The truck hit the pole at full speed."))]}
k11 = [f for f in FE.check(clean, ROWS, dict(F0, _narrative_support=json.dumps(_sup11)), PK)
       if f["code"] == "ALLEGATION_AS_FINDING"]
ok([f["text"] for f in k11] == ["The truck hit the pole at full speed."],
   "K11 a party's own attributed account, a document collected and our survey's own date are no allegation; the "
   "unattributed reported account still is: %s" % [f["text"] for f in k11])
_prov9 = {"date_of_loss": {"source": "website_api"}, "location_of_loss": {"source": "website_api"}}
_raw9 = {"date_of_loss": "28-09-2026", "location_of_loss": "Sub-station Ward 7, Qzcity"}
k9 = R._fire_api_display_findings(secs(claim_rows=[("DATE OF LOSS", "27-09-2026"),
                                                   ("PLACE OF LOSS", "Sub-station Ward 7, Qzcity")]), {}, _raw9, _prov9)
ok([f["code"] for f in k9] == ["API_DISPLAY_CHANGED"] and "DATE OF LOSS" in k9[0]["detail"],
   "K9 a case-record display value the report does not print is CRITICAL (API display precedence)")
ok(not R._fire_api_display_findings(secs(claim_rows=[("DATE OF LOSS", "28-09-2026"),
                                                     ("PLACE OF LOSS", "Sub-Station Ward 7, Qzcity")]),
                                    {}, _raw9, _prov9), "K9 the case record's values printed (formatting aside): silent")


# ═════════════════════════════════════════════════════════════════════════════
print("F  file names and upload order never decide a fact")
import hashlib  # noqa: E402

MAIL_A = ("From: Qz Claims Desk\nSent: 03 October 2026 11:20\nTo: Surveyors\nSubject: Claim intimation\n"
          "Dear Sir, We hereby appoint you to carry out the survey of the captioned claim.\nRegards,\n"
          "Commercial Claims Team\nQzeta General Insurance Limited\n4th Floor, Qz Towers, Station Road, Qzpur 800001")
MAIL_B = ("From: Qz Claims Desk\nSent: 05 October 2026 09:05\nTo: Surveyors\nSubject: Re: Claim intimation\n"
          "Further to our mail, we hereby appoint you to carry out the survey and inspect the site at the earliest.")
DOCS = {
    "MAIL_A": dict(type="INTIMATION", text=MAIL_A, fields={
        "insurer": "Qzeta General Insurance Limited\n4th Floor, Qz Towers, Station Road, Qzpur 800001"}),
    "MAIL_B": dict(type="INTIMATION", text=MAIL_B, fields={}),
    "CLAIM_1": dict(type="GENERAL", text="CLAIM FORM. Amount claimed Rs. 4,20,000 for the damaged stock.",
                    fields={"claim_bill_amount": "4,20,000"}),
    "CLAIM_2": dict(type="INVOICE", text="CLAIM BILL. Grand total Rs. 4,35,000.",
                    fields={"claim_bill_amount": "4,35,000"}),
    "STMT_1": dict(type="STATEMENT", text="Statement. I am the store manager. I noticed smoke at 6 AM.",
                   fields={"statement_by": "Store Manager"}),
    "STMT_2": dict(type="STATEMENT", text="Statement. I am the security guard. I called the fire brigade.",
                   fields={"statement_by": "Security Guard"}),
    "LIST_1": dict(type="GENERAL", roles=["INVENTORY"], text="List of damaged items: cartons wet, labels wet, "
                   "racks bent.", fields={"item_quantities": [
                       {"item": "Packaged cartons", "quantity": "120", "condition": "Wet and damaged"},
                       {"item": "Carton labels", "quantity": "300", "condition": "Wet"},
                       {"item": "Steel racks", "quantity": "4", "condition": "Bent"}]}),
    "LIST_2": dict(type="GENERAL", roles=["INVENTORY"], text="Damaged stock list: biscuits wet, oil tins dented, "
                   "rice bags wet.", fields={"item_quantities": [
                       {"item": "Biscuit boxes", "quantity": "60", "condition": "Wet and damaged"},
                       {"item": "Oil tins", "quantity": "24", "condition": "Dented"},
                       {"item": "Rice bags", "quantity": "18", "condition": "Wet"}]}),
}


def repo_of(names, order):
    """A Fire repo of DOCS under `names`, its documents (and by_field) in `order` -- an
    arbitrary order, as a stored repo built before content ordering keeps it."""
    documents, by_field, bundle = {}, {}, []
    for key in order:
        d, fn = DOCS[key], names[key]
        documents[fn] = {"doc_type": d["type"], "fields": copy.deepcopy(d["fields"]),
                         "source_roles": d.get("roles") or [], "field_pages": {k: "1" for k in d["fields"]},
                         "src_hash": hashlib.md5(d["text"].encode()).hexdigest()}
        for k, v in d["fields"].items():
            by_field.setdefault(k, []).append({"value": copy.deepcopy(v), "source": fn, "pages": "1",
                                               "doc_type": d["type"], "source_roles": d.get("roles") or []})
        bundle.append("===== DOCUMENT: %s (TYPE: %s) =====\n[p1]\n%s" % (fn, d["type"], d["text"]))
    return {"documents": documents, "by_field": by_field, "doc_types": {names[k]: DOCS[k]["type"] for k in order},
            "_cache_bundle": "\n".join(bundle), "_profile": "fire"}


NAMES_A = {k: "%02d-%s.pdf" % (i, k.lower()) for i, k in enumerate(DOCS)}
NAMES_B = {"MAIL_A": "zz policy copy.pdf", "MAIL_B": "a statement.pdf", "CLAIM_1": "JIR final.pdf",
           "CLAIM_2": "fire.pdf", "STMT_1": "claim bill.pdf", "STMT_2": "mail.pdf", "LIST_1": "Survey Report.pdf",
           "LIST_2": "00 list.pdf"}
ORDER_A, ORDER_B = list(DOCS), list(reversed(list(DOCS)))
_back = {}
for _nm in (NAMES_A, NAMES_B):
    _back.update({v: k for k, v in _nm.items()})


def as_keys(s):
    """`s` with every file name replaced by its content key (names are provenance only)."""
    s = json.dumps(s, ensure_ascii=False, sort_keys=True) if not isinstance(s, str) else s
    for fn in sorted(_back, key=len, reverse=True):
        s = s.replace(fn, "<" + _back[fn] + ">")
    return s


def fill(names, order):
    repo = repo_of(names, order)
    fields = {"insured": "M/s. Qzeta Foods Private Limited", "insurer": "Qzeta General Insurance Limited",
              "policy_no": "QZ/SFSP/2026/0042", "date_of_loss": "01-10-2026", "date_of_intimation": "02-10-2026"}
    prov = {k: {"source": "website_api"} for k in fields}
    fields, prov = RF.fill_exact_fields(repo, fields, prov)
    RF.fill_fire_fields(repo, fields, prov)
    RF.fire_read_evidence(repo, fields, prov)
    return repo, fields, prov


runs = {lbl: fill(n, o) for lbl, n, o in (("A", NAMES_A, ORDER_A), ("B", NAMES_B, ORDER_B),
                                           ("C", NAMES_A, ORDER_B))}
_fa, _fb, _fc = (runs[k][1] for k in "ABC")
ok(_fa["claim_bill_amount"] == ER.AMOUNT_REQUIRES_CONFIRMATION == _fb["claim_bill_amount"] == _fc["claim_bill_amount"],
   "F2 two claim documents stating different formal claim figures: neither prints (Requires confirmation), "
   "whatever the names or order")
_conf = [n for n in str(_fa.get("_fact_conflicts")).split(";") if "formal claim amount" in n]
ok(len(_conf) == 1 and "4,20,000" in _conf[0] and "4,35,000" in _conf[0]
   and as_keys(_conf[0]) == as_keys([n for n in str(_fb.get("_fact_conflicts")).split(";")
                                     if "formal claim amount" in n][0]),
   "F2 the FACT_CONFLICT names both readings (critical for FINAL), the same under any naming: %s" % _conf)
_ap = {k: [(a["date"], _back.get(a["document"])) for a in json.loads(runs[k][1].get(RF.APPOINTMENT_KEY) or "[]")]
       for k in "ABC"}
ok(_ap["A"] == _ap["B"] == _ap["C"] == [("03-10-2026", "MAIL_A"), ("05-10-2026", "MAIL_B")],
   "F3 the appointing mails in date order (earliest first), never the file names' order: %s" % _ap)
ok(all("APPOINTMENT_DATE_DIFFERS: the appointing mails are dated" in str(runs[k][1].get("_fact_conflicts"))
       for k in "ABC"), "F3 several appointment dates are named to the surveyor")
_sb = {k: runs[k][1].get("fire_statement_by") for k in "ABC"}
ok(len(set(_sb.values())) == 1 and set(str(_sb["A"]).split(" / ")) == {"Store Manager", "Security Guard"},
   "F4 every statement maker, in content order, the same under any naming: %s" % _sb)
_pk = {k: _back.get(RF.pick_loss_item_list(runs[k][0])[1]) for k in "ABC"}
ok(len(set(_pk.values())) == 1, "F5 two equally ranked damage lists: the same list is chosen under any naming / "
   "order (by rows, then content): %s" % _pk)
ok(all("AFFECTED_LIST_TIE" in str(runs[k][1].get("_coverage_notes")) for k in "ABC"),
   "F5 the tie is named to the surveyor (never a silent choice)")
_st = RF.pick_loss_item_list(runs["A"][0], prefer_source=NAMES_A["LIST_2"])
ok(_st and _st[1] == NAMES_A["LIST_2"], "F5 a stored report's own list (its marker) stays its list until refreshed")
_so = {k: [_back.get(x) for x in RF.schedule_order(runs[k][0], [names[x] for x in ("MAIL_A", "MAIL_B")])]
       for k, names in (("A", NAMES_A), ("B", NAMES_B), ("C", NAMES_A))}
ok(_so["A"] == _so["B"] == _so["C"], "F5 equally ranked schedule documents keep their CONTENT order: %s" % _so)

# the insurer's address: content-labelled offices by authority, never a file-name-selected one
_pr_repo = runs["A"][0]
_dt = {NAMES_A[k]: DOCS[k]["text"] for k in DOCS}
_dt["99-policy.pdf"] = ("POLICY SCHEDULE\nRegd. Office: Qz House, Nariman Point, Mumbai 400021\n"
                        "Policy issuing office and Correspondence address for Verma Complex, Civil Line, Qzram -\n"
                        "communication by policyholder for claim, 821115\nPolicy No: QZ/SFSP/2026/0042")
_oc = PR.office_candidates(_pr_repo, {"policy_no": "QZ/SFSP/2026/0042"}, _dt)
ok(any(c["address_type"] == "registered" and "400021" in c["address"] for c in _oc)
   and all(re.search(r"\d", c["address"]) and not c["address"].startswith(("d,", "Regd")) for c in _oc),
   "F6 labelled offices are candidates typed by their label; a label wrapped into another column captures no "
   "fragment: %s" % [(c["address_type"], c["address"][:40]) for c in _oc])
for fire, expect in ((True, "4th Floor, Qz Towers, Station Road, Qzpur 800001"), (False, None)):
    _f6 = {"insurer": "Qzeta General Insurance Limited\nQz House, Nariman Point, Mumbai 400021",
           "policy_no": "QZ/SFSP/2026/0042", "insured": "M/s. Qzeta Foods Private Limited"}
    _d6 = PR.apply(_f6, {}, _pr_repo, {"insurer": "Qzeta General Insurance Limited"}, _dt, fire=fire)
    if fire:
        ok(_f6.get("insurer_address") == expect, "F6 Fire: the claims team's labelled office (issuing) prints, "
           "never the held legacy address: %r" % _f6.get("insurer_address"))
_f6b = {"insurer": "Qzeta General Insurance Limited\nSome Legacy Address 110001", "policy_no": "QZ/X"}
PR.apply(_f6b, {}, {"documents": {}}, {"insurer": "Qzeta General Insurance Limited"}, {}, fire=True)
ok(_f6b.get("insurer_address") == "" and _f6b["insurer"] == "Qzeta General Insurance Limited",
   "F6 Fire: no address the documents' content supports prints no address (the legacy fill never decides)")
_f6c = {"insurer": "Qzeta General Insurance Limited\nSome Legacy Address 110001", "policy_no": "QZ/X"}
PR.apply(_f6c, {}, {"documents": {}}, {"insurer": "Qzeta General Insurance Limited"}, {}, fire=False)
ok("Some Legacy Address" in _f6c["insurer"], "F6 other report families: unchanged (the held address stays)")
_dtB = {NAMES_B[k]: DOCS[k]["text"] for k in DOCS}
_fB = {"insurer": "Qzeta General Insurance Limited", "policy_no": "QZ/SFSP/2026/0042"}
PR.apply(_fB, {}, runs["B"][0], {"insurer": "Qzeta General Insurance Limited"}, _dtB, fire=True)
ok(_fB.get("insurer_address") == "4th Floor, Qz Towers, Station Road, Qzpur 800001",
   "F6 the same address under misleading names")

# the legacy insured fill (no case-record insured): a survey record by CONTENT for Fire
_pages = [("Claim Bill.pdf", 1, "JOINT INSPECTION REPORT\nDate of survey: 05-10-2026\nAddress\n12, Qz Road, "
                                "Qzpur - 800001\nInsured Name\nQZETA TRADERS PRIVATE LIMITED"),
          ("JIR.pdf", 1, "Statement of the guard. I am the guard.\nAddress\n99, Wrong Lane, Qzbad - 800009")]
_kinds = RP._doc_kinds(_pages)
_fi = RP._post_process_fields({}, _pages, {}, defer_policy_excess=True, kinds=_kinds)
_fe = RP._post_process_fields({}, _pages, {}, defer_policy_excess=True, kinds=None)
ok("12, Qz Road" in str(_fi.get("insured")) and "99, Wrong Lane" not in str(_fi.get("insured")),
   "F7 Fire: the insured's address from the document whose CONTENT is a JIR (named 'Claim Bill'): %r"
   % _fi.get("insured"))
ok("99, Wrong Lane" in str(_fe.get("insured")), "F7 other families: the legacy file-name keyword, unchanged")


class StubRouter:
    """An extraction answers nothing (empty JSON): the documents' ORDER is what is tested."""
    calls = 0

    def complete(self, prompt, *a, **k):
        StubRouter.calls += 1
        return "{}"

    def cached_complete(self, prompt, *a, **k):
        return self.complete(prompt)


def built_order(names, order):
    pages = [(names[k], 1, DOCS[k]["text"]) for k in order]
    with patch.object(DR, "_save_repo", lambda *a, **k: None):
        repo = DR.build_repo(pages, StubRouter(), session_id="", persist=False, profile="fire")
    return [_back.get(fn) for fn in repo["documents"]], repo


_o1, _r1 = built_order(NAMES_A, ORDER_A)
_o2, _r2 = built_order(NAMES_B, ORDER_B)
ok(_o1 == _o2 and len(_o1) == len(DOCS), "F1 build_repo (Fire) orders documents by CONTENT: the same sequence "
   "under other names and the reverse upload order: %s" % _o1)
ok([_back.get(c["source"]) for c in _r1["by_field"].get("statement_by", [])]
   == [_back.get(c["source"]) for c in _r2["by_field"].get("statement_by", [])],
   "F1 every first-wins reader (by_field) follows the same content order")
_bundle_names = re.findall(r"===== DOCUMENT: (.+?) \(TYPE", _r1["_cache_bundle"])
ok(_bundle_names == [NAMES_A[k] for k in sorted(ORDER_A, key=lambda k: NAMES_A[k])],
   "F1 the narrative bundle keeps its own (upload) order -- a saved narrative's revision is unchanged")


# ═════════════════════════════════════════════════════════════════════════════
print("G  the release gate on the REAL path (prepare -> GET -> Builder -> generation)")
_INV_OBS = "\n".join("- " + x for x in [
    "We observed that the glass door, the hydraulic lift, the CCTV cameras, the server room AC and the compressor "
    "were damaged, as recorded in the joint inspection report.",
    "We observed that the spare parts stock in the first-floor store was burnt."])


def gate_case(sid, observations=_INV_OBS):
    case = FX.fire_case()
    case["router"].statement_answer = dict(FX.STATEMENT_EN_ANSWER)
    _narr = dict(FX.FIRE_NARRATIVE, fire_observations=observations)
    orig = case["router"].cached_complete

    def answer(prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        if "OBSERVATIONS & FINDINGS" in str(prompt) and "Write the" in str(prompt):
            return _narr["fire_observations"]
        return orig(prompt, cache_context, task, max_tokens, system, **kw)
    case["router"].cached_complete = answer
    H = FX.Harness(case, sid)
    H.prepare_narrative()
    return case, H


def approvals(handed):
    out = []
    for i, r in enumerate(SF.container(handed.get(SF.STATEMENT_KEY))["statements"]):
        out.append(SF.make_approval(r, handed.get(SF.text_key(i)), "QA Reviewer", "2026-10-21T10:00:00",
                                    accept_marked_unreadable=True))
    return json.dumps(out)


def records(items, by="QA Reviewer"):
    return json.dumps([{"conflict_id": i["id"], "readings": i.get("note", ""), "confirmed_value": "",
                        "basis": "EVIDENCE_LOCATED" if i.get("severity") == "critical" else "ACKNOWLEDGED_AS_WRITTEN",
                        "basis_note": "joint inspection report page 1", "confirmed_by": by,
                        "confirmed_at": "2026-10-21T10:30:00"}
                       for i in items if i.get("status") == "open"])


def finalize_error(H, payload):
    try:
        H.generate(payload, finalize=True)
        return {}
    except HTTPException as e:
        return e.detail if isinstance(e.detail, dict) else {"code": str(e.detail)}


gcase, GH = gate_case("rh_gate")
_pf = R.get_prefetch_status("rh_gate", **GH.args())["prefetch"]
_handed = _pf["fields"]
_hand_items = [i for i in _pf.get("review_items") or [] if i.get("kind") == "narrative"]
ok(_hand_items and all({"id", "severity", "category", "section", "note", "action", "status"} <= set(i)
                       for i in _hand_items), "G5 the Builder is handed the release review (id, severity, section, "
   "problem, action, status): %s" % sorted({(i["code"], i["section"]) for i in _hand_items}))
_n0 = len(gcase["router"].calls)
_draft = GH.generate(dict(_handed, **{SF.APPROVAL_KEY: approvals(_handed)}))
_rel = _draft["release"]
_gen_open = [i for i in _rel.get("review_items") or [] if i.get("status") == "open"]
ok(_rel["state"] == "DRAFT_NARRATIVE_REVIEW_PENDING" and _gen_open,
   "G5 a draft is issued with open narrative findings, its state naming them: %s" % _rel["state"])
ok({i["id"] for i in _gen_open} <= {i["id"] for i in _hand_items},
   "G5 the generation names the SAME ids the Builder was handed (an untouched report): a record made on screen "
   "counts at generation")
_e = finalize_error(GH, dict(_handed, **{SF.APPROVAL_KEY: approvals(_handed)}))
ok(_e.get("code") == "NARRATIVE_REVIEW_REQUIRED" and _e.get("review_items")
   and all(i.get("severity") in ("critical", "major") for i in _e["review_items"]),
   "G5 a FINAL issue is refused (409 NARRATIVE_REVIEW_REQUIRED) with every open item named")
ok(finalize_error(GH, dict(_handed, **{SF.APPROVAL_KEY: approvals(_handed), "_fact_conflicts": ""})).get("code")
   == "NARRATIVE_REVIEW_REQUIRED", "G5 emptying the posted notes never releases it (the server composes the report)")
_final = GH.generate(dict(_handed, **{SF.APPROVAL_KEY: approvals(_handed),
                                      ER.CONFIRMATIONS_KEY: records(_rel["review_items"])}), finalize=True)
ok(_final["release"]["state"] == "FINAL" and all(i["status"] in ("resolved", "info", "statement_review")
                                                   for i in _final["release"]["review_items"]),
   "G5 every open item reviewed by an attributed record -> FINAL, the records in the release record")
_edited = dict(_handed, **{SF.APPROVAL_KEY: approvals(_handed), ER.CONFIRMATIONS_KEY: records(_rel["review_items"]),
                           "fire_observations": _handed.get("fire_observations", "") + "\n- We observed that the "
                           "glass door, the hydraulic lift, the CCTV cameras and the compressor were damaged."})
_e2 = finalize_error(GH, _edited)
ok(_e2.get("code") == "NARRATIVE_REVIEW_REQUIRED", "G6 the surveyor's edit of a reviewed section is a NEW finding "
   "(its sentence changed): the old record no longer counts")
_rv = dict(_handed, **{SF.APPROVAL_KEY: approvals(_handed), ER.CONFIRMATIONS_KEY: records(_rel["review_items"])})
ok(finalize_error(GH, dict(_rv, source_revision="another-evidence-revision", _evidence_revision="x")) == {},
   "G7 a POSTED evidence revision is an echo, never the case's: the review stays bound to the server's")
# the case's evidence revision IS its source_revision: a change stales the narrative written from the
# earlier one (the statement with it, so the statement gate refuses first) and no earlier record counts
gcase["fields"]["source_revision"] = "another-evidence-revision"      # the case's evidence changed
_pf7 = R.get_prefetch_status("rh_gate", **GH.args())["prefetch"]
ok(_pf7["narrative_status"] == "stale" and _pf7["narrative_reason"] == "SOURCE_REVISION_CHANGED",
   "G7 changed evidence: the narrative written from the earlier revision is STALE, never served (an asset "
   "recording no revision included): %s / %s" % (_pf7["narrative_status"], _pf7["narrative_reason"]))
_rel7 = GH.generate(dict(_rv))["release"]
_old7 = {r["conflict_id"] for r in json.loads(_rv[ER.CONFIRMATIONS_KEY])}
ok(finalize_error(GH, _rv).get("code") == "STATEMENT_REVIEW_REQUIRED" and _rel7.get("review_items")
   and not any(i.get("status") == "resolved" or i.get("id") in _old7 for i in _rel7["review_items"]),
   "G7 changed evidence (the case's source revision) re-opens every item: FINAL refused, earlier records "
   "no longer count")
gcase["fields"].pop("source_revision", None)
_auto = GH.generate(dict(_handed))
ok(not json.loads(_auto["raw_fields"].get(ER.CONFIRMATIONS_KEY) or "[]"),
   "G8 an autosave / reopen of the Builder writes no record (nothing is resolved by opening or saving)")
ok(len(gcase["router"].calls) == _n0, "G8 GET, drafts and FINAL attempts made zero provider calls")
_dx, _pd = GH.render(_final)
_txt = FX.docx_text(_dx) + FX.pdf_text(_pd)
ok(not any(c in _txt for c in ("NARRATIVE_REVIEW", "INVENTORY_REPEATED", "release", "EVIDENCE_LOCATED")),
   "G9 the release review is never printed in the client's report")
# the surveyor's SAVED Builder state: the read reviews it as generation will (same edit rule)
_saved_obs = str(_handed.get("fire_observations_final") or "") + \
    "\n• We observed that 47 steel racks and 19 switchboards were destroyed in the store."
_state = {"report_field_overrides": {"fire:ILA": {"fire_observations_final": _saved_obs}}}
with patch.object(UO, "get_overrides", lambda *a, **k: copy.deepcopy(_state)):
    _pf11 = R.get_prefetch_status("rh_gate", **GH.args())["prefetch"]
    _it11 = _pf11.get("review_items") or []
    _ed11 = [i for i in _it11 if i.get("code") == "NARRATIVE_EDIT_REVIEW"]
    ok(len(_ed11) == 1 and len(_ed11[0]["values"]) >= 1 and "switchboards" in _ed11[0]["text"],
       "G11 the surveyor's saved text is reviewed as ONE item per section, every flagged sentence named: %s"
       % [(i["section"], len(i["values"])) for i in _ed11])
    _rec11 = records([i for i in _it11 if i.get("status") == "open"])
    _st11 = {"report_field_overrides": {"fire:ILA": {"fire_observations_final": _saved_obs,
                                                     ER.CONFIRMATIONS_KEY: _rec11}}}
    with patch.object(UO, "get_overrides", lambda *a, **k: copy.deepcopy(_st11)):
        _pf11b = R.get_prefetch_status("rh_gate", **GH.args())["prefetch"]
        _ib = _pf11b.get("review_items") or []
        ok(_ib and any(i["code"] == "NARRATIVE_EDIT_REVIEW" and i["status"] == "resolved" for i in _ib)
           and all(i["status"] != "open" for i in _ib),
           "G11 reopened, the saved records resolve the items the read named: %s"
           % [(i["code"], i["status"]) for i in _ib])
        _g11 = GH.generate(dict(_pf11b["fields"], fire_observations_final=_saved_obs,
                                **{SF.APPROVAL_KEY: approvals(_pf11b["fields"]), ER.CONFIRMATIONS_KEY: _rec11}),
                           finalize=True)
        ok(_g11["release"]["state"] == "FINAL" and _saved_obs.split("\n")[-1][2:40] in json.dumps(
            _g11["fire_ila"], ensure_ascii=False), "G11 generation names the SAME ids as the read: the records "
           "made on screen release the FINAL issue, the surveyor's text printed as typed")
ecase = FX.eng_case()
EH = FX.Harness(ecase, "rh_eng")
EH.prepare_narrative()
_epf = R.get_prefetch_status("rh_eng", **EH.args())["prefetch"]
ok("review_items" not in _epf and EH.generate(dict(_epf["fields"]), finalize=True)["release"]["state"] == "FINAL"
   and "review_items" not in EH.generate(dict(_epf["fields"]))["release"],
   "G10 Engineering: no narrative review items, FINAL as before")


# ═════════════════════════════════════════════════════════════════════════════
print("R  ONE controlled AI correction: off by default, explicit, capped, validated, recorded")
# Pin the mocked revision's rate; this fixture deliberately never loads .env.
RT._OA_DEEP_MODEL = "gpt-6-sol"
CALLED = []


def fake(reply):
    def call(prompt, max_tokens):
        CALLED.append(prompt)
        return reply
    return call


def revise(sid, section, call=None, **kw):
    req = R.NarrativeRevisionRequest(section=section, authorized=kw.pop("authorized", True),
                                     authorized_by=kw.pop("by", "QA Reviewer"),
                                     max_cost_usd=kw.pop("cap", 1.0), department="Fire", report_type="ILA",
                                     sub_type="Fire")
    try:
        return R.revise_fire_narrative(sid, req, call=call)
    except HTTPException as e:
        return {"error": e.detail.get("code") if isinstance(e.detail, dict) else str(e.detail),
                "status": e.status_code}


rcase, RH = gate_case("rh_rev")
_rpf = R.get_prefetch_status("rh_rev", **RH.args())["prefetch"]
ok(_rpf.get("revision_enabled") is False, "R1 the read says AI revision is OFF by default")
_sec = next((i["section"] for i in _rpf.get("review_items") or []
             if i.get("kind") == "narrative" and i["section"] in R._REVISION_SECTION.values()
             and i["severity"] in ("critical", "major")), None)
_key = {v: k for k, v in R._REVISION_SECTION.items()}.get(_sec)
ok(_key is not None, "R0 the fixture has a failed model-written section to correct: %s" % _key)
_key = _key or "fire_observations"
ok(revise("rh_rev", _key, fake("x")).get("error") == "NARRATIVE_REVISION_DISABLED" and not CALLED,
   "R1 disabled -> refused before anything is called")
os.environ["FIRE_NARRATIVE_REVISION_ENABLED"] = "true"
ok(revise("rh_rev", _key, fake("x"), authorized=False).get("status") == 400
   and revise("rh_rev", _key, fake("x"), by="").get("status") == 400 and not CALLED,
   "R2 an attempt nobody named authorised is refused")
ok(revise("rh_rev", "fire_eyewitness", fake("x")).get("error") == "NARRATIVE_REVISION_SECTION" and not CALLED,
   "R2 the statement quotation is never revised")
ok(revise("rh_rev", _key, fake("x"), cap=0.0).get("error") == "NARRATIVE_REVISION_OVER_CAP" and not CALLED,
   "R3 an estimate over the cap is refused before the call")
_clean_key = next((k for k in R._REVISION_SECTION if k != _key and not R._section_problems(_rpf["fields"], k)), None)
if _clean_key:
    ok(revise("rh_rev", _clean_key, fake("x")).get("error") == "NARRATIVE_REVISION_NOTHING_TO_CORRECT",
       "R5 a section with no critical / major finding is never sent")
with patch.object(UO, "get_overrides", lambda *a, **k: {"field_overrides": {"Fire": {"ILA": {
        _key: "My own observations, written by me."}}}}), \
        patch("backend.db.user_overrides_db.report_fields",
              lambda o, d, t: {_key: "My own observations, written by me."}):
    ok(revise("rh_rev", _key, fake("x")).get("error") == "NARRATIVE_REVISION_SURVEYOR_TEXT" and not CALLED,
       "R4 the surveyor's own text is never rewritten")
_old = str(_rpf["fields"][_key])
_bad = _old + ("\n- We observed that the main switchboard exploded due to a short circuit."
               if _key == "fire_observations" else " The fire was caused by a short circuit in the switchboard.")
_r_bad = revise("rh_rev", _key, fake(_bad))
ok(_r_bad.get("outcome") == "rejected" and _r_bad.get("reasons") and len(CALLED) == 1,
   "R7 a revision adding an unsupported claim is REJECTED (one call): %s" % _r_bad.get("reasons"))
_asset = json.load(open(R._narrative_asset_path("rh_rev", "ILA"), encoding="utf-8"))
ok(_asset.get(_key) == _old or not _asset.get(_key), "R7 the original text stays in the asset")
_att = _asset.get(R.REVISIONS_KEY) or []
ok(len(_att) == 1 and _att[0]["outcome"] == "rejected" and _att[0]["authorized_by"] == "QA Reviewer"
   and _att[0]["estimated_cost_usd"] > 0 and _att[0]["cap_usd"] <= R._revision_cap(),
   "R7 the attempt is recorded (who, estimate, cap, outcome, reasons)")
ok(revise("rh_rev", _key, fake("anything")).get("error") == "NARRATIVE_REVISION_ALREADY_ATTEMPTED"
   and len(CALLED) == 1, "R8 ONE attempt per text: a second is refused, nothing called")
ok("CURRENT TEXT:" in CALLED[0] and "PROBLEMS:" in CALLED[0] and FX.STATEMENT_EN[:60] not in CALLED[0],
   "R10 the request carries the section, its problems and its evidence -- never the statement")
# a fresh case: a correction that resolves the finding is kept
r2case, R2H = gate_case("rh_rev2")
_r2pf = R.get_prefetch_status("rh_rev2", **R2H.args())["prefetch"]
_old2 = str(_r2pf["fields"][_key])
_good = ("- We observed that the roof sheets above the spare store collapsed at two locations and the purlins showed heat distortion over about 40 sq.m.\n"
         "- The electrical distribution board adjoining the store was charred.\n"
         "- We observed that the spare parts stock in the first-floor store was burnt."
         if _key == "fire_observations" else (
             "The spare parts stock in the first-floor store was burnt and the roof sheets above it collapsed. "
             "The workshop walls carried heavy soot. The vehicles in the workshop bay carried heat and soot damage. "
             "The showroom was affected by smoke only. The glass door, hydraulic lift, CCTV cameras, "
             "server room AC and compressor were damaged. The electrical distribution board adjoining the store was charred."))
_r_ok = revise("rh_rev2", _key, fake(_good))
ok(_r_ok.get("outcome") == "applied" and _r_ok.get("revised_text"), "R6 a correction the guard and the check pass "
   "is KEPT: %s %s" % (_r_ok.get("outcome"), _r_ok.get("reasons")))
_after = R.get_prefetch_status("rh_rev2", **R2H.args())["prefetch"]
ok(re.sub(r"\s+", " ", str(_after["fields"].get(_key))).strip() == re.sub(r"\s+", " ", _r_ok.get("revised_text") or "")
   .strip(), "R6 the next read hands the corrected text (asset + workspace copy)")
_sup = R.narrative_state("rh_rev2", "ILA", "Fire", _after["fields"])[2]
ok(_key in _sup, "R6 the replaced text is a superseded copy: a Builder autosave of it is never an edit")
_seen_op = []
r3case, R3H = gate_case("rh_rev3")
with patch.object(RT, "get_router", lambda *a, **k: type("Rr", (), {
        "cached_complete": lambda self, p, **kw: (_seen_op.append(getattr(RT._call_state, "op", "")), "")[1]})()):
    _ = revise("rh_rev3", _key, None)
ok(_seen_op == ["narrative_revision"], "R9 the production call is ledgered to the case as 'narrative_revision': %s"
   % _seen_op)
os.environ.pop("FIRE_NARRATIVE_REVISION_ENABLED", None)


# ═════════════════════════════════════════════════════════════════════════════
print("C  cost: the OCR ledger read, stages, unknown never zero")
from backend.ocr import sarvam_doc_ai as SDA  # noqa: E402
_ol = BASE / "ocr_ledger"
(_ol / "run1.jsonl").write_text("\n".join(json.dumps(r) for r in [
    {"case": "CASE_X", "cost_inr": "0.50", "cost_status": "known", "pages_processed": 1, "document": "a.pdf"},
    {"case": "CASE_X", "cost_inr": "1.50", "cost_status": "known", "pages_processed": 3, "document": "b.pdf"},
    {"case": "CASE_X", "cost_status": "unknown", "pages_processed": 0, "document": "c.pdf"},
    {"case": "CASE_Y", "cost_inr": "9.00", "cost_status": "known", "pages_processed": 18}]), encoding="utf-8")
_ocr = SDA.case_ocr_ledger("CASE_X", _ol)
ok(_ocr["jobs"] == 3 and _ocr["pages"] == 4 and _ocr["cost_inr_known"] == "2.00" and _ocr["unknown_cost_jobs"] == 1
   and _ocr["currency"] == "INR", "C1 the case's recorded OCR charges: known INR summed exactly, an unknown "
   "job counted apart (never 0), another case ignored: %s" % _ocr)
from backend.api import health as HL  # noqa: E402
_lp = RT._ledger_path("rh_gate")
_before = _lp.stat().st_mtime if _lp.exists() else None
_led = HL.llm_ledger("rh_gate")
ok("ocr" in _led and "total" in _led and (_lp.stat().st_mtime if _lp.exists() else None) == _before,
   "C2 the ledger read adds the OCR summary and writes nothing")
import views.report.cost as CV  # noqa: E402
_bs = CV.by_stage({"extract": {"calls": 3, "cost_usd": 0.3}, "policy_read": {"calls": 1, "cost_usd": 0.2},
                   "report_narrative": {"calls": 1, "cost_usd": 0.1},
                   "narrative_revision": {"calls": 0, "unknown_cost_attempts": 1}})
ok([b["stage"] for b in _bs] == ["Document extraction", "Policy analysis", "Narrative generation / regeneration",
                                 "AI correction attempt"] and _bs[-1]["unknown"] == 1 and _bs[-1]["usd"] == 0.0,
   "C3 stages grouped (extraction, policy analysis, narrative, AI correction); an unknown attempt apart")
ok(RT.task_model("deep") and RT.estimate_token_cost(RT.task_model("deep"), 4000, 0, 2048) > 0,
   "C4 a revision's cost is estimated from the configured deep model before any call")


# ═════════════════════════════════════════════════════════════════════════════
print("F8 the REAL path (prefetch -> narrative -> GET -> generation -> DOCX + PDF) under honest, misleading "
      "and reversed names, with equal-authority documents that disagree")
TXT = {
    "MAIL": MAIL_A.replace("Dear Sir, We hereby appoint you to carry out the survey of the captioned claim.",
                           "Dear Sir, We hereby appoint you to carry out the survey of the captioned claim. The "
                           "insured reported that on 01-10-2026 a fire broke out in the godown at Plot 4, Qzpur "
                           "Industrial Area, damaging stored cartons."),
    "MAIL2": MAIL_B,
    "POLICY": ("POLICY SCHEDULE\nStandard Fire and Special Perils Policy\nPolicy No: QZ/SFSP/2026/0042\nInsured "
               "Name: Qzeta Foods Private Limited\nPeriod of Insurance: 01-04-2026 to 31-03-2027\nRisk Location: "
               "Plot 4, Qzpur Industrial Area\nSum Insured: Stock Rs. 50,00,000\nRegd. Office: Qz House, Nariman "
               "Point, Mumbai 400021"),
    "JIR": ("JOINT INSPECTION REPORT\nDate of survey: 05-10-2026\nPlace held at: Plot 4, Qzpur Industrial Area\n"
            "Held in presence of: Mr. Qzam Rao, Store Manager\nObservations: fire damage to the stored cartons in "
            "the godown."),
    "STMT1": ("Statement of the store manager\nI am the store manager of the godown. On 01-10-2026 at about 6:00 "
              "AM I noticed smoke from the godown. I informed the owner on phone."),
    "STMT2": ("Statement of the security guard\nI am the security guard. On 01-10-2026 I called the fire brigade "
              "at about 6:10 AM."),
    "CLAIM1": "CLAIM FORM\nName of the insured: Qzeta Foods Private Limited\nAmount claimed: Rs. 4,20,000",
    "CLAIM2": "CLAIM BILL\nBill No. 7\nGrand Total Rs. 4,35,000",
    "LIST1": ("List of damaged items furnished by the insured\n1. Packaged food cartons - 120 Nos - burnt\n"
              "2. Carton labels - 300 Nos - burnt\n3. Steel racks - 4 Nos - bent"),
    "LIST2": ("Damaged stock list\n1. Biscuit boxes - 60 Nos - burnt\n2. Oil tins - 24 Nos - dented\n"
              "3. Rice bags - 18 Nos - burnt"),
}
_POL = {"policy_no": "QZ/SFSP/2026/0042", "policy_period": "01-04-2026 to 31-03-2027",
        "insured": "Qzeta Foods Private Limited", "type_of_policy": "Standard Fire and Special Perils Policy",
        "risk_location": "Plot 4, Qzpur Industrial Area"}
EXTRACT = {
    "MAIL": {"date_of_loss": "01-10-2026", "cause_of_loss_short": "Fire in the godown",
             "location_of_loss": "Plot 4, Qzpur Industrial Area",
             "insurer": "Qzeta General Insurance Limited\n4th Floor, Qz Towers, Station Road, Qzpur 800001"},
    "MAIL2": {}, "POLICY": _POL,
    "JIR": {"date_of_survey": "05-10-2026", "place_held_at": "Plot 4, Qzpur Industrial Area",
            "held_in_presence_of": "Mr. Qzam Rao, Store Manager"},
    "STMT1": {"statement_by": "Store Manager", "statement_summary": "smoke noticed at about 6 AM"},
    "STMT2": {"statement_by": "Security Guard", "statement_summary": "fire brigade called"},
    "CLAIM1": {"claim_bill_amount": "4,20,000"}, "CLAIM2": {"claim_bill_amount": "4,35,000"},
    "LIST1": {"item_quantities": [{"item": "Packaged food cartons", "quantity": "120", "unit": "Nos",
                                   "condition": "Burnt"},
                                  {"item": "Carton labels", "quantity": "300", "unit": "Nos", "condition": "Burnt"},
                                  {"item": "Steel racks", "quantity": "4", "unit": "Nos", "condition": "Bent"}]},
    "LIST2": {"item_quantities": [{"item": "Biscuit boxes", "quantity": "60", "unit": "Nos", "condition": "Burnt"},
                                  {"item": "Oil tins", "quantity": "24", "unit": "Nos", "condition": "Dented"},
                                  {"item": "Rice bags", "quantity": "18", "unit": "Nos", "condition": "Burnt"}]},
}
NARR = {"fire_circumstances": "As reported in the claim intimation, on 01-10-2026 a fire broke out in the godown at "
                              "Plot 4, Qzpur Industrial Area, damaging stored cartons.",
        "fire_nature_extent": "The stored cartons in the godown were burnt, as recorded in the damage lists "
                              "furnished by the insured.",
        "fire_observations": "- As recorded in the joint inspection report, the stored cartons in the godown were "
                             "fire damaged.",
        "fire_pp_cause": "The claim documents report a fire in the godown. The cause has not been established and "
                         "requires confirmation."}


class ContentRouter:
    """Recorded answers by CONTENT: an extraction for the document the prompt names (its
    name mapped to its content), a statement transcription by 'DOCUMENT: <name>', a
    narrative section by its own heading. Counts every call; nothing is invented."""

    def __init__(self, names):
        self.by_name = {n: k for k, n in names.items()}
        self.calls, self.unknown = [], []

    def complete(self, prompt, task="deep", max_tokens=2048, system="", **kw):
        return self.cached_complete(prompt, "", task, max_tokens, system)

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        p = str(prompt)
        self.calls.append(p[:80])
        if "TRANSCRIBE the written STATEMENT" in p:
            m = re.search(r"DOCUMENT: (.+)", p)
            key = self.by_name.get(m.group(1).strip() if m else "", "")
            if key in ("STMT1", "STMT2"):
                body = TXT[key].split("\n", 1)[1]
                return json.dumps({"found": True, "source_pages": "1", "source_language": "English",
                                   "speaker_role": EXTRACT[key]["statement_by"], "speaker_name": "",
                                   "transcription_original": body, "translation_english": body,
                                   "unreadable_spans": [], "confidence": "high"})
            return json.dumps({"found": False})
        if "FIRE REPORT FACTS" in p:
            return "{}"
        if p.startswith("Read the WHOLE policy schedule") or p.startswith("Read the policy schedule"):
            return json.dumps({"facts": _POL, "sum_insured_rows": [
                {"description": "Stock", "amount": "50,00,000", "level": 1, "section": "Section I",
                 "value_kind": "main_si"}], "excess": []})
        for key, head in (("fire_circumstances", "CIRCUMSTANCES OF LOSS"), ("fire_nature_extent", "NATURE & EXTENT "
                          "OF DAMAGE"), ("fire_observations", "OBSERVATIONS & FINDINGS")):
            if head in p and "Write the" in p:
                return NARR[key]
        if "'CAUSE OF LOSS' for the POLICY PURVIEW" in p:
            return NARR["fire_pp_cause"]
        for name, key in sorted(self.by_name.items(), key=lambda kv: -len(kv[0])):
            if ("'%s'" % name) in p:
                return json.dumps(EXTRACT[key])
        if "You are re-checking which rows" in p or p.startswith(("Extract specifics from documents",
                                                                    "Extract one report field")) \
                or "'About the Insured'" in p:
            return ""
        self.unknown.append(p[:160])
        return ""


def real_run(names, sid, order):
    folder = BASE / "uploads" / sid
    folder.mkdir(parents=True)
    for key in order:
        (folder / names[key]).write_text(TXT[key], encoding="utf-8")
    router = ContentRouter(names)
    DR.load_repo = _ORIG_LOAD_REPO
    RT.get_router = lambda *a, **k: router
    import backend.rag.ingestion as ING
    _pipe = ING.IngestionPipeline
    try:
        ING.IngestionPipeline = _REAL_PIPELINE
        out = RP.precompute_report_assets(sid, None, include_observation=True, department="Fire",
                                          report_type="ILA", sub_type="Fire")
        args = dict(report_type="ILA", sub_type="Fire", department="Fire")
        R.prepare_report_narrative(sid, **args)
        pf = R.get_prefetch_status(sid, **args)["prefetch"]
        before = len(router.calls)
        req = R.ReportRequest(session_id=sid, manual_fields=copy.deepcopy(pf["fields"]), header_overrides={}, **args)
        report = R._generate_report_impl(req)["report"]
        docx, pdf = R._render_docx(copy.deepcopy(report), sid), R._render_pdf(copy.deepcopy(report), sid)
    finally:
        ING.IngestionPipeline = _pipe
    return dict(status=out.get("status"), router=router, pf=pf, handed=pf["fields"], report=report,
                reads=len(router.calls) - before, docx=FX.docx_text(docx), pdf=FX.pdf_text(pdf),
                repo=DR.load_repo(sid) or {})


HONEST = {"MAIL": "01-Intimation Mail.txt", "MAIL2": "02-Reminder Mail.txt", "POLICY": "03-Policy Schedule.txt",
          "JIR": "04-JIR.txt", "STMT1": "05-Statement manager.txt", "STMT2": "06-Statement guard.txt",
          "CLAIM1": "07-Claim form.txt", "CLAIM2": "08-Claim bill.txt", "LIST1": "09-Damage list.txt",
          "LIST2": "10-Stock list.txt"}
SWAPPED = {"MAIL": "Policy copy.txt", "MAIL2": "JIR.txt", "POLICY": "Statement of guard.txt",
           "JIR": "Claim Bill.txt", "STMT1": "Fire Survey Report.txt", "STMT2": "Intimation.txt",
           "CLAIM1": "Damage list.txt", "CLAIM2": "Statement.txt", "LIST1": "Claim form.txt",
           "LIST2": "Policy schedule.txt"}
REVERSED = {k: "%s-%s" % (chr(ord("z") - i), v[3:]) for i, (k, v) in enumerate(HONEST.items())}
for _nm in (HONEST, SWAPPED, REVERSED):
    _back.update({v: k for k, v in _nm.items()})
RUNS = {}
for _lbl, _names, _order in (("honest", HONEST, list(HONEST)), ("swapped", SWAPPED, list(HONEST)),
                             ("reversed", REVERSED, list(reversed(list(HONEST))))):
    RUNS[_lbl] = real_run(_names, "rh_real_" + _lbl, _order)
    ok(RUNS[_lbl]["status"] == "ready" and not RUNS[_lbl]["router"].unknown and RUNS[_lbl]["reads"] == 0,
       "F8 %s: prefetch ready, only scripted prompts %s, GET / generation / rendering call nothing"
       % (_lbl, RUNS[_lbl]["router"].unknown[:1]))


def material(run):
    h = run["handed"]
    tags = ("FACT_CONFLICT: formal claim amount", "APPOINTMENT_DATE_DIFFERS", "AFFECTED_LIST_TIE",
            "INSURER_ADDRESS_CONFLICT")
    notes = sorted(as_keys(n.strip()) for k in ("_fact_conflicts", "_coverage_notes", "_amount_discrepancies")
                   for n in str(h.get(k) or "").split(";") if n.strip().startswith(tags))
    rows = [(r.get("item"), r.get("quantity")) for r in json.loads(h.get(RF.FIRE_ITEM_SOURCE_KEY) or "[]")]
    return {"insurer": h.get("insurer"), "insurer_address": h.get("insurer_address"),
            "claim_bill_amount": h.get("claim_bill_amount"), "statement_by": h.get("fire_statement_by"),
            "appointment": [a["date"] for a in json.loads(h.get(RF.APPOINTMENT_KEY) or "[]")],
            "rows": rows, "notes": notes,
            "doc_types": sorted((_back.get(fn), (d or {}).get("doc_type")) for fn, d in
                                (run["repo"].get("documents") or {}).items()),
            "review": sorted((i["code"], i["section"], i.get("text")) for i in run["pf"].get("review_items") or [])}


_m = {k: material(v) for k, v in RUNS.items()}
for k in ("insurer_address", "claim_bill_amount", "statement_by", "appointment", "rows", "notes", "doc_types",
          "review"):
    ok(_m["honest"][k] == _m["swapped"][k] == _m["reversed"][k],
       "F8 %s: identical under honest, misleading and reversed names / upload order: %s"
       % (k, str(_m["honest"][k])[:200]))
ok(_m["honest"]["insurer_address"] == "4th Floor, Qz Towers, Station Road, Qzpur 800001"
   and _m["honest"]["claim_bill_amount"] == ER.AMOUNT_REQUIRES_CONFIRMATION
   and _m["honest"]["appointment"] == ["03-10-2026", "05-10-2026"],
   "F8 the content decides: the claims team's office, the formal claim requiring confirmation, the earliest "
   "appointment first")


def norm_print(t, sid):
    t = str(t or "").replace(sid, "SID")
    # A file named Statement.txt must not erase genuine editorial speaker labels.
    # File-name leakage is checked independently below; compare all report words.
    return re.sub(r"\s+", " ", t).strip()


for fmt in ("docx", "pdf"):
    _texts = {k: norm_print(RUNS[k][fmt], "rh_real_" + k) for k in RUNS}
    _i = next((i for i, (x, y) in enumerate(zip(_texts["honest"], _texts["reversed"])) if x != y), None)
    ok(_texts["honest"] == _texts["swapped"] == _texts["reversed"],
       "F8 the %s prints the same report under every naming / order (first difference near %r)"
       % (fmt.upper(), _texts["honest"][max(0, (_i or 0) - 60):(_i or 0) + 60] if _i is not None else ""))
    ok(not any(fn in RUNS[k][fmt] for k, n in (("honest", HONEST), ("swapped", SWAPPED), ("reversed", REVERSED))
               for fn in n.values()), "F8 the %s prints no file name" % fmt.upper())


# ═════════════════════════════════════════════════════════════════════════════
print("N  a narrative generation the provider did not complete is never a finished narrative")


def failing(case, fails):
    """The case's router answers '' -- what an HTTP 400 or a blocked budget returns -- for every
    prompt `fails(prompt)` names; any other prompt as scripted. `case['restore']()` undoes it."""
    good = case["router"].cached_complete

    def answer(prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        if fails(str(prompt)):
            case["router"].calls.append({"task": task, "head": str(prompt)[:120], "failed": True})
            return ""
        return good(prompt, cache_context, task, max_tokens, system, **kw)
    case["router"].cached_complete = answer
    case["restore"] = lambda: setattr(case["router"], "cached_complete", good)
    return case


def _obs_prompt(p):
    w = "Write the" in p
    return (w and "OBSERVATIONS & FINDINGS" in p and "CIRCUMSTANCES OF LOSS" not in p
            and "NATURE & EXTENT OF DAMAGE" not in p)


def asset(sid):
    try:
        return json.loads(Path(R._narrative_asset_path(sid, "ILA")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_PROSE = ("fire_circumstances", "fire_nature_extent", "fire_observations", "fire_pp_cause")
nc = failing(FX.fire_case(), lambda p: True)
NH = FX.Harness(nc, "rh_nfail")
import backend.rag.field_cache as FC                      # noqa: E402
_fc_saved = []
with patch.object(FC, "save_fields", lambda *a, **k: _fc_saved.append(a)):
    NH.prepare_narrative()
_a1 = asset("rh_nfail")
_rec1 = _a1.get(R.GENERATION_FAILED_KEY) or {}
ok(R.NARRATIVE_ASSET_KEY not in _a1 and set(_rec1.get("sections") or []) >= set(_PROSE),
   "N1 every provider call failed (the HTTP 400 shape): NO completion marker, the failure recorded beside the "
   "asset with every unfinished section: %s" % _rec1.get("sections"))
ok(not _fc_saved, "N1 nothing is persisted to the field cache as the report-type asset")
_c1 = len(nc["router"].calls)
_npf = R.get_prefetch_status("rh_nfail", **NH.args())["prefetch"]
ok(_npf.get("narrative_status") == "missing" and _npf.get("narrative_reason") == "GENERATION_FAILED"
   and (_npf.get("narrative_failure") or {}).get("sections") and len(nc["router"].calls) == _c1,
   "N2 the read says MISSING / GENERATION_FAILED with the record, and calls nothing: %s / %s"
   % (_npf.get("narrative_status"), _npf.get("narrative_reason")))
ok(not any(str(_npf["fields"].get(k) or "").strip() for k in _PROSE),
   "N2 no blank section is handed to the Builder as a finished narrative")
nc["restore"]()
NH.prepare_narrative()
_a3 = asset("rh_nfail")
_npf3 = R.get_prefetch_status("rh_nfail", **NH.args())["prefetch"]
ok(_a3.get(R.NARRATIVE_ASSET_KEY) and _a3.get("fire_circumstances") and R.GENERATION_FAILED_KEY not in _a3
   and _npf3.get("narrative_status") == "ready" and not _npf3.get("narrative_failure"),
   "N3 the next EXPLICIT prepare, the provider answering, writes the finished asset and the failure record goes")
_kept = {k: _a3.get(k) for k in _PROSE + (R.NARRATIVE_ASSET_KEY,)}
failing(nc, lambda p: True)
R.prepare_report_narrative("rh_nfail", regenerate=True, **NH.args())
_a4 = asset("rh_nfail")
_npf4 = R.get_prefetch_status("rh_nfail", **NH.args())["prefetch"]
ok({k: _a4.get(k) for k in _kept} == _kept and (_a4.get(R.GENERATION_FAILED_KEY) or {}).get("sections")
   and _npf4.get("narrative_status") == "ready" and _npf4.get("narrative_failure")
   and _npf4["fields"].get("fire_circumstances") == _npf3["fields"].get("fire_circumstances"),
   "N4 a failed explicit REGENERATION leaves the finished asset exactly as it was (still served), the failure "
   "named in the read")
nc["restore"]()
pc = failing(FX.fire_case(), _obs_prompt)
PH = FX.Harness(pc, "rh_npart")
PH.prepare_narrative()
_a5 = asset("rh_npart")
ok(R.NARRATIVE_ASSET_KEY not in _a5 and (_a5.get(R.GENERATION_FAILED_KEY) or {}).get("sections")
   == ["fire_observations"] and "fire_circumstances" not in _a5,
   "N5 ONE section failed: no marker, only that section named, the completed ones never saved as a finished "
   "asset: %s" % (_a5.get(R.GENERATION_FAILED_KEY) or {}).get("sections"))
lc = FX.fire_case()
LH = FX.Harness(lc, "rh_nlegacy")
_lp = Path(R._narrative_asset_path("rh_nlegacy", "ILA"))
_lp.parent.mkdir(parents=True, exist_ok=True)
_lp.write_text(json.dumps({R.NARRATIVE_ASSET_KEY: R.narrative_marker("ILA", "Fire"),
                           "source_revision": str(lc["fields"].get("source_revision") or "")}), encoding="utf-8")
_c6 = len(lc["router"].calls)
_lpf = R.get_prefetch_status("rh_nlegacy", **LH.args())["prefetch"]
ok(_lpf.get("narrative_status") == "missing" and _lpf.get("narrative_reason") == "GENERATION_FAILED"
   and len(lc["router"].calls) == _c6,
   "N6 a marker with no section (what the old rule saved for a failed run) is no finished narrative: the read "
   "names it and calls nothing")
LH.prepare_narrative()
ok(asset("rh_nlegacy").get("fire_circumstances")
   and R.get_prefetch_status("rh_nlegacy", **LH.args())["prefetch"].get("narrative_status") == "ready",
   "N6 the explicit prepare then writes the finished asset")
ec = failing(FX.eng_case(), lambda p: True)
EH2 = FX.Harness(ec, "rh_neng")
EH2.prepare_narrative()
_a7 = asset("rh_neng")
ok(R.NARRATIVE_ASSET_KEY not in _a7 and (_a7.get(R.GENERATION_FAILED_KEY) or {}).get("sections")
   == ["ila_occurrence"] and R.get_prefetch_status("rh_neng", **EH2.args())["prefetch"].get("narrative_failure"),
   "N7 Engineering ILA, the same contract: no marker for an occurrence the provider never wrote, the read names it")
ec["restore"]()
EH2.prepare_narrative()
ok(asset("rh_neng").get(R.NARRATIVE_ASSET_KEY) and asset("rh_neng").get("ila_occurrence")
   and not R.get_prefetch_status("rh_neng", **EH2.args())["prefetch"].get("narrative_failure"),
   "N7 ... and with the provider answering, the finished asset as before")
ok(any(n.strip().startswith("NARRATIVE_GENERATION_FAILED") and "about_the_insured" in n
       for n in str(RUNS["honest"]["handed"].get("_coverage_notes") or "").split(";")),
   "N8 the prefetch's common narrative: a section the provider never completed is named to the surveyor")
import services.workspace as WS                          # noqa: E402


class _SS(dict):
    __getattr__ = dict.get


_prep = []
with patch.object(WS.st, "session_state", _SS(session_id="zqx_n9")), \
        patch.object(WS, "prepare_narrative", lambda *a, **k: _prep.append(a) or {"narrative_status": "ready"}):
    _r9 = WS.ready_prefetch("ILA", "Fire", "Fire", {"status": "ready", "narrative_status": "missing",
                                                    "narrative_reason": "GENERATION_FAILED"})
    WS.ready_prefetch("ILA", "Fire", "Fire", {"status": "ready", "narrative_status": "missing",
                                              "narrative_reason": ""})
ok(len(_prep) == 1 and _r9.get("narrative_reason") == "GENERATION_FAILED",
   "N9 opening the Builder after a failed preparation retries nothing on its own (a never-prepared narrative is "
   "still prepared once): %d automatic preparation(s)" % len(_prep))


# ═════════════════════════════════════════════════════════════════════════════
print("B  the Report Builder (AppTest of the real frontend): the release review panel")
CALLS_B = []


def _route(method, url, **kw):
    path = url.split("/api", 1)[-1].split("?")[0]
    CALLS_B.append((method, path))
    if path == "/health":
        return {"status": "ok", "llm_available": True, "mode": "cloud", "provider": "x", "models": ["m"],
                "llm_failures": 0, "degraded": False}
    if path == "/credits":
        return {"budget_usd": 25, "spent_usd": 1, "left_usd": 24, "low": False, "exhausted": False,
                "degraded": False, "llm_failures": 0}
    if path == "/workspaces":
        return {"workspaces": ["zqx_release_ui"]}
    if path == "/case/list":
        return {"cases": []}
    if path.startswith("/workspace/") and path.endswith("/files"):
        return {"files": [{"name": "JIR.pdf", "indexed": True, "fields": 3}]}
    if path.startswith("/overrides/") and path.endswith("/clauses"):
        return {"candidates": [], "selections": []}
    if path.startswith("/overrides/"):
        return {"overrides": {}, "field_overrides": {}, "header_overrides": {}}
    if path.startswith("/photos"):
        return {"photos": []}
    return {}


class _Resp:
    status_code = 200
    content = b"%PDF-1.4 stub"
    headers = {}

    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._d


import requests  # noqa: E402
requests.get = lambda url, **kw: _Resp(_route("GET", url, **kw))
requests.post = lambda url, **kw: _Resp(_route("POST", url, **kw))
requests.delete = lambda url, **kw: _Resp(_route("DELETE", url, **kw))
_items_b = [
    {"id": "c" * 16, "kind": "narrative", "code": "OBSERVATION_WITHOUT_SURVEY_RECORD", "severity": "critical",
     "category": "Unsupported survey observation", "section": "observations",
     "note": "'We observed the roof collapsed' states our observation, but no reliable survey record of ours is on "
             "record", "text": "We observed the roof collapsed.", "values": [],
     "evidence": [{"document": "", "label": "no reliable survey record of ours", "page": None}],
     "action": "Remove or attribute the sentence.", "resolution": "confirmation", "status": "open", "record": None},
    {"id": "m" * 16, "kind": "narrative", "code": "CAPACITY_DIFFERS", "severity": "major",
     "category": "Equipment capacity", "section": "observations", "note": "the observations states 160 kVA",
     "text": "The 160 kVA unit was installed.", "values": ["160 kVA (observations)", "63 kVA (table)"],
     "evidence": [{"document": "JIR.pdf", "label": "", "page": "2"}], "action": "Reconcile the rating.",
     "resolution": "confirmation", "status": "open", "record": None}]
try:
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "frontend" / "app.py"), default_timeout=180)
    at.session_state["session_id"] = "zqx_release_ui"
    for k, v in {"page": "report", "rb_step": 3, "rb_department": "Fire", "rb_report_type": "ILA",
                 "rb_sub_type": "Fire", "rb_prefetch_status": "ready", "rb_overrides_loaded": True,
                 "rb_fields": dict(FX.FIRE_FIELDS), "rb_narrative": {"status": "ready", "keys": [], "handed": {},
                                                                     "superseded": []},
                 "rb_conflicts": [], "rb_review_items": _items_b, "rb_revision": {}}.items():
        at.session_state[k] = v
    at.run()
    ok(not at.exception, "B the Fire Builder renders: %s" % [str(e.value)[:160] for e in at.exception])
    _md = " ".join(str(m.value) for m in at.markdown) + " ".join(str(c.value) for c in at.caption)
    ok("Release review" in " ".join(str(e.label) for e in at.expander) and "CRITICAL" in _md and "MAJOR" in _md
       and "We observed the roof collapsed." in _md and "Required action" in _md and "Status: OPEN" in _md
       and "JIR.pdf" in _md and "160 kVA (observations)" in _md,
       "B1 each finding: severity, section, the exact sentence, evidence (document / page), values, action, status")
    _bases_c = at.selectbox(key="rv_b_" + "c" * 16).options
    ok(not any("stands as written" in str(o) for o in _bases_c),
       "B3 a CRITICAL finding cannot be resolved by 'the text stands as written'")
    ok(not any(str(b.label).startswith("Correct this section with AI") for b in at.button),
       "B6 no AI correction is offered while it is switched off")
    at.checkbox(key="rb_finalize").check().run()
    ok(at.button(key="gen_pdf_Fire").disabled and any("narrative finding" in str(w.value) for w in at.warning),
       "B4 a FINAL issue waits on the open findings (draft never blocked)")
    at.checkbox(key="rb_finalize").uncheck().run()
    ok(not at.button(key="gen_pdf_Fire").disabled, "B4 a draft is never blocked")
    at.text_input(key="rv_n_" + "c" * 16).set_value("joint inspection report page 2")
    at.text_input(key="rv_by_" + "c" * 16).set_value("Surveyor A")
    _btns = [b for b in at.button if b.label == "Record review"]
    _btns[0].click()
    at.run()
    _recs = json.loads(at.session_state["rb_fields"].get(ER.CONFIRMATIONS_KEY) or "[]")
    ok(len(_recs) == 1 and _recs[0]["conflict_id"] == "c" * 16 and _recs[0]["confirmed_by"] == "Surveyor A"
       and _recs[0]["basis_note"] == "joint inspection report page 2" and _recs[0]["confirmed_at"]
       and any(m == "POST" and p.startswith("/overrides/") for m, p in CALLS_B),
       "B2 the form records an attributed, evidence-linked resolution and saves it")
    at.text_input(key="rv_by_" + "m" * 16).set_value("Surveyor A")
    at.selectbox(key="rv_b_" + "m" * 16).set_value("ACKNOWLEDGED_AS_WRITTEN")
    [b for b in at.button if b.label == "Record review"][0].click()
    at.run()
    at.checkbox(key="rb_finalize").check().run()
    ok(not at.button(key="gen_pdf_Fire").disabled, "B4 every finding reviewed: the FINAL issue is available")
    at.session_state["rb_revision"] = {"enabled": True, "cap": 0.05}
    at.session_state["rb_review_items"] = [dict(_items_b[0], id="x" * 16)]
    at.run()
    ok(any(str(b.label).startswith("Correct this section with AI") for b in at.button),
       "B6 with AI correction switched on, ONE explicit, attributed, capped attempt is offered")
    ok(not any(p.endswith("/narrative/revise") for _, p in CALLS_B),
       "B6 offering it calls nothing (never automatic)")
    at.session_state["rb_narrative"] = {"status": "missing", "reason": "GENERATION_FAILED", "keys": [],
                                        "handed": {}, "superseded": [],
                                        "failure": {"sections": list(_PROSE), "at": "2026-10-21T16:03:08"}}
    at.run()
    ok(not at.exception and any("did not complete" in str(w.value) and "4 section" in str(w.value)
                                for w in at.warning)
       and any(b.label == "Prepare narrative (AI)" for b in at.button)
       and not any(p.endswith("/narrative") for _, p in CALLS_B),
       "B7 a failed preparation is shown as such (sections, time, nothing saved), with the explicit prepare "
       "button -- and nothing is called on its own")
    at.session_state["rb_narrative"] = {"status": "missing", "reason": "GENERATION_FAILED", "keys": [],
                                        "handed": {}, "superseded": []}
    at.checkbox(key="rb_finalize").check().run()
    ok(not at.exception and any("did not complete" in str(w.value) for w in at.warning)
       and any("narrative is not prepared" in str(w.value) for w in at.warning)
       and not any(p.endswith("/narrative") for _, p in CALLS_B),
       "B7 the old rule's leftover (no record) is named as a failed preparation too, and a FINAL issue is warned "
       "that the narrative would print empty")
except ImportError as e:
    ok(False, "AppTest unavailable: %s" % e)


# ═════════════════════════════════════════════════════════════════════════════
ok(FX.NET["calls"] == 0, "zero network / provider calls")
print("\nfire ila release hardening: %d checks, %d failed" % (CHECKS, len(FAILS)))
for f_ in FAILS:
    print("  FAILED:", f_)
sys.exit(1 if FAILS else 0)
