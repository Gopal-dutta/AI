"""P9 — the claim-to-policy mapping (S8): backend/policy_engine/mapping.py + its use by derive.py.

Offline: every provider path, embeddings, OCR and sockets are poisoned; the mapping call is an INJECTED
fake that answers from a script (recorded synthetic replies), never a model.

  A  claim-evidence grounding (exact / fuzzy / absent / wrong page / ambiguous / hallucinated / API / manual)
  B  the grounding gate (ungrounded-only support never stays definite — the P5 deferral, delivered)
  C  ids (policy / claim / event ids exist; invented ids rejected; duplicate mapping ids rejected)
  D  strict response (empty / malformed / truncated / omitted / duplicate / unknown / illegal / extra keys)
  E  completion (every requested record exactly once; a failed batch leaves only ITS records missing)
  F  sections (true / false / uncertain; mapping never engages what the rules exclude)
  G  A62: same printed title, different path -> separate records by sid
  H  insured value: maps_affected_subject, never a selection, never an amount
  I  exclusions (presence != engagement; mapping never an effect)
  J  warranties / conditions (applicability only; never a breach)
  K  sublimit / extension characterisation (never 'triggered'; P6 evaluates)
  L  add-ons (lifecycle dimensions kept apart)
  M  no figures in the request
  N  prompt compactness (ids, facets, grounded evidence, own wording — no booklet / bundle / narrative)
  O  event isolation (E1 never sees E2; the explicit BI-from-MD relation only)
  P  unknown program family still maps (no coercion)
  Q  provider contract (injected call only; no SDK import; classify tier at the integration point)
  R  cache key identity + for_derivation staleness gate
  S  derive(policy, claim) unchanged; derive(..., mapping) deterministic; no Builder mapping view (P10 reads `_policy_derivation` only)
  T  03986 / BI-only / transit regressions with a mapping; the local corpus (offline, fake replies)
  U  A69: one claim-side / policy-side split (P8's S0 route outranks the coarse doc_type)
  V  A70: a definite maps_affected_subject rests on the subjects it names, each supported
  Y  production integration (adapter.apply_v2, injected call, stored case)
  Z  isolation, no literal

    venv/Scripts/python.exe tools/test_policy_mapping.py
"""
from __future__ import annotations

import ast
import copy
import glob
import io
import json
import logging
import os
import re
import socket
import sys

sys.stdout.reconfigure(encoding="utf-8")
logging.disable(logging.CRITICAL)


def _boom(*a, **k):
    raise AssertionError("network / provider access attempted — this suite must be offline")


socket.socket.connect = _boom
socket.socket.connect_ex = _boom
socket.create_connection = _boom

_TOOLS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TOOLS)
sys.path.insert(0, _ROOT)
sys.path.insert(0, _TOOLS)

from backend.llm import router as _RT  # noqa: E402
_RT._cloud_complete = _RT._openai_complete = _RT._claude_complete = _boom
try:
    from backend.ocr import sarvam_ocr as _SV  # noqa: E402
    for _n in [n for n in dir(_SV) if not n.startswith("__") and callable(getattr(_SV, n))]:
        if _n not in ("_align_to_pages",):
            setattr(_SV, _n, _boom)
except Exception:  # noqa: BLE001
    pass
try:
    from backend.rag import ingestion as _IG  # noqa: E402
    for _n in ("_embed_texts", "embed_texts", "_openai_embed"):
        if hasattr(_IG, _n):
            setattr(_IG, _n, _boom)
except Exception:  # noqa: BLE001
    pass

from backend.policy_engine import claim as CL  # noqa: E402
from backend.policy_engine import derive as D  # noqa: E402
from backend.policy_engine import mapping as MP  # noqa: E402
from backend.policy_engine import model as M  # noqa: E402
from backend.policy_engine import ontology as O  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


def _raises(fn):
    try:
        fn()
    except Exception:  # noqa: BLE001
        return True
    return False


# ═════════════════════════════════════════════════════════════════════════════
# fixtures (synthetic; no case literal)
# ═════════════════════════════════════════════════════════════════════════════
DOC = "schedule.pdf"


def cur(code="INR"):
    return {"code": code, "status": "explicit", "evidence": {"quote": "Sum Insured (%s)" % code, "page": 1}}


def val(vid, label, amount, concept="policy_si", sid="S1", state=None, lt="monetary", raw=None, **kw):
    d = {"vid": vid, "label": label, "amount": amount, "currency": cur(), "value_concept": concept,
         "value_state": state or ("figure" if amount is not None else "wording"), "limit_type": lt,
         "origin": {"source_type": "policy_document", "document_id": DOC, "page": 1}, "sid": sid}
    d["raw"] = raw if raw is not None else ("" if amount is None else "%d" % amount)
    d.update(kw)
    return d


def sec(sid, title, family, interest="material_damage", sms=(), path=None):
    d = {"sid": sid, "title": title, "family": family, "interest": interest, "insuring_status": "granted",
         "heading_present": True}
    if sms:
        d["subject_matters"] = list(sms)
    if path:
        d["path"] = list(path)
    return d


def prov(pid, title, ptype, sid=None, wording=None, status="present"):
    d = {"pid": pid, "title": title, "provision_type": ptype, "wording_status": status,
         "origin": {"source_type": "policy_document", "document_id": DOC, "page": 2}}
    if sid:
        d["sid"] = sid
    if wording:
        d["wording"] = wording
    return d


def pol(program, sections, values, provisions=(), period=("2026-01-01", "2026-12-31"), recognition="known_family"):
    d = {"program_family": program, "recognition_level": recognition, "documents": [{"doc": DOC, "role": "schedule"}],
         "sections": sections, "values": values, "provisions": list(provisions),
         "state": {"period": list(period), "status_at_loss": "in_period", "break_periods": []}}
    return M.PolicyModel.from_dict(d)


FIRE_INS = prov("i1", "Insuring clause", "insuring_clause", "S1", wording="loss or damage to the property insured by fire")
EXCL = prov("x1", "Electrical and mechanical breakdown exclusion", "exclusion", "S1",
            wording="loss or damage caused by electrical or mechanical breakdown")
WARR = prov("w1", "Storage warranty", "warranty", "S1", wording="goods to be stored at least 6 inches above the floor")
ADDON = prov("a1", "Removal of debris", "addon_cover", "S1", wording="costs of removal of debris following insured damage")
POLICY = pol("standard_fire_special_perils",
             [sec("S1", "Section I - Fire", "property_damage", sms=("stock", "building"))],
             [val("v1", "Stock", 50000000, subject_matter="stock"),
              val("v2", "Building", 90000000, subject_matter="building"),
              val("v3", "Removal of debris", 5000000, "addon_limit"),
              val("vx", "Excess 5% of claim amount minimum Rs 10,000", None, "deductible", state="wording",
                  lt="percentage", raw="5% of claim amount minimum Rs 10,000"),
              val("vp", "Premium", 125000, "premium_tax")],
             [FIRE_INS, EXCL, WARR, ADDON, prov("d1", "Definitions", "definition", wording="words as defined")])


def src(cat, doc, page, quote):
    return {"category": cat, "document_id": doc, "page": page, "quote": quote}


CF = "claim_form.pdf"
SR = "survey_report.pdf"
PAGES = {CF: [{"page_no": 1, "text": "Claim form\nCause of loss: Fire broke out in the godown due to a short circuit.\n"
                                     "Stock of cotton bales damaged. Claim amount Rs 12,50,000"},
              {"page_no": 2, "text": "Declaration by the insured. Stock of cotton bales"}],
         SR: [{"page_no": 1, "text": "Survey report\nWe observed   FIRE damage to the stock of cotton bales in godown no. 2"}]}


def claim(extra=(), cause_quote="Fire broke out in the godown due to a short circuit", cause_page=1):
    return CL.build_claim_model([
        {"kind": "cause", "text": "fire broke out in the godown due to a short circuit",
         "source": src("claim_form", CF, cause_page, cause_quote)},
        {"kind": "subject", "ref": "s", "description": "stock of cotton bales",
         "source": src("claim_form", CF, 1, "Stock of cotton bales damaged")},
        {"kind": "interest", "interest": "material_damage", "occurred": "true", "claimed": "true",
         "source": src("claim_form", CF, 1, "Stock of cotton bales damaged")},
        {"kind": "value", "value_kind": "claimed_amount", "raw": "Rs 12,50,000", "source": src("claim_form", CF, 1, "Rs 12,50,000")},
        *extra])


class Fake:
    """The injected mapping call: answers each requested record from a script; records every request."""

    def __init__(self, script=None, default=None, raw=None, complete=True, fail=None, mutate=None):
        self.script, self.default, self.raw, self.complete, self.fail, self.mutate = \
            script or {}, default, raw, complete, fail, mutate
        self.calls = []

    def __call__(self, prompt, prefix, max_tokens):
        self.calls.append((prompt, prefix, max_tokens))
        n = len(self.calls)
        if self.fail and self.fail(n):
            raise RuntimeError("provider down")
        if self.raw is not None:
            r = self.raw(n, prompt) if callable(self.raw) else self.raw
            return r, (self.complete(n) if callable(self.complete) else self.complete)
        req = MP.parse_request(prompt)
        blk = json.loads(prefix.split("===== CLAIM EVENT =====\n", 1)[1])
        recs = []
        for r in req["records"]:
            a = self.script.get(r["id"])
            if callable(a):
                a = a(r, blk)
            if a is None:
                a = (self.default(r, blk) if self.default else None) or {"answer": M.open_answer(r["type"])}
            if a == "omit":
                continue
            recs.append(dict({"id": r["id"]}, **a))
        obj = {"event_id": req["event_id"], "records": recs}
        if self.mutate:
            obj = self.mutate(n, obj)
        return json.dumps(obj), (self.complete(n) if callable(self.complete) else self.complete)


def cites(*ids):
    return list(ids)


def ids_of(blk, key):
    return [x["id"] for x in blk.get(key, [])]


def T(**kw):          # a 'true' answer citing the event's grounded cause
    return lambda r, blk: dict({"answer": "true", "claim_ids": ids_of(blk, "causes")[:1], "reason": "fire in the stock"}, **kw)


def rec(res, pid, eid=None):
    return next((r for r in res.records if r.policy_id == pid and (eid is None or r.event_id == eid)), None)


G0 = MP.ground_claim(claim(), PAGES)


def gsrc(g, fid):
    return g[fid].sources[0]


# ═════════════════════════════════════════════════════════════════════════════
print("\nA  claim-evidence grounding")
c0 = claim()
cause = c0.causes[0].cause_id
subj = c0.subjects[0].subject_id
ok(gsrc(G0, cause).status == "verified" and G0[cause].supports, "A  exact quote on its cited page -> verified")
cf = claim(extra=[{"kind": "attribute", "attribute": "repair_disposition", "raw": "repair",
                   "source": src("survey_observation", SR, 1, "We observed fire damage to the STOCK of cotton bales")}])
gf = MP.ground_claim(cf, PAGES)
aid = cf.attributes[0].attribute_id
ok(gf[aid].sources[0].status == "fuzzy" and gf[aid].supports, "A  whitespace / case variant on the cited page -> fuzzy (supports)")
cab = claim(cause_quote="Lightning struck the transformer yard")
gab = MP.ground_claim(cab, PAGES)
ok(not gab[cab.causes[0].cause_id].supports and gab[cab.causes[0].cause_id].sources[0].reason_code == "UNGROUNDED_VALUE",
   "A  quote printed nowhere -> ungrounded (UNGROUNDED_VALUE)")
cwp = claim(cause_page=2)
gwp = MP.ground_claim(cwp, PAGES)
s_wp = gwp[cwp.causes[0].cause_id].sources[0]
ok(s_wp.status == "ungrounded" and s_wp.reason_code == "GROUNDING_PAGE_MISMATCH" and s_wp.found_pages == [1]
   and s_wp.page == 2, "A  quote cited on the WRONG page (printed on another) -> ungrounded, mismatch kept, never repaired")
camb = CL.build_claim_model([{"kind": "subject", "ref": "s", "description": "stock of cotton bales",
                              "source": {"category": "claim_form", "document_id": CF, "quote": "Stock of cotton bales"}}])
gamb = MP.ground_claim(camb, PAGES)
s_amb = gamb[camb.subjects[0].subject_id].sources[0]
ok(s_amb.reason_code == "QUOTE_AMBIGUOUS" and not s_amb.supports and s_amb.found_pages == [1, 2],
   "A  no page cited, quote printed on two pages -> ambiguous, unsupported (never a pick)")
ok(M.SourceGrounding.from_dict(s_amb.to_dict()).to_dict() == s_amb.to_dict(), "A  a grounding round-trips")
cnoq = CL.build_claim_model([{"kind": "cause", "text": "fire", "source": {"category": "claim_form", "document_id": CF, "page": 1}}])
gnoq = MP.ground_claim(cnoq, PAGES)
ok(not gnoq[cnoq.causes[0].cause_id].supports, "A  a claim-document source with no quote -> ungrounded")
cnt = claim()
gnt = MP.ground_claim(cnt, {})
ok(all(s.reason_code == "CLAIM_TEXT_UNAVAILABLE" for g in gnt.values() for s in g.sources if s.source_type == "claim_document"),
   "A  no stored claim page text -> ungrounded (CLAIM_TEXT_UNAVAILABLE), never assumed")
capi = CL.build_claim_model([{"kind": "cause", "text": "fire in the godown", "source": {"category": "api", "quote": "fire"}},
                             {"kind": "subject", "ref": "m", "description": "stock", "source": {"category": "manual_input", "quote": "stock"}}])
gapi = MP.ground_claim(capi, PAGES)
sa, sm = gapi[capi.causes[0].cause_id].sources[0], gapi[capi.subjects[0].subject_id].sources[0]
ok(sa.source_type == "website_api" and sa.status is None and sa.supports, "A  website-API source: supports, NO page status")
ok(sm.source_type == "user_manual" and sm.status is None and sm.supports, "A  manual source: supports, NO page status")
ok(_raises(lambda: M.SourceGrounding(source_type="website_api", category="api", supports=True, status="verified").validate()),
   "A  an API record can never be labelled page-verified (model refuses)")
ok(_raises(lambda: M.SourceGrounding(source_type="claim_document", category="claim_form", supports=True,
                                     status="ungrounded").validate()),
   "A  an ungrounded claim-document source can never support (model refuses)")
cmix = CL.build_claim_model([
    {"kind": "cause", "text": "fire broke out in the godown", "source": src("claim_form", CF, 1, "a hallucinated sentence")},
    {"kind": "cause", "text": "fire broke out in the godown", "source": src("claim_form", CF, 1, "Fire broke out in the godown")}])
gmix = MP.ground_claim(cmix, PAGES)
mixed = [g for g in gmix.values() if g.kind == "cause"]
ok(any(g.supports for g in mixed), "A  several sources, one grounded -> the fact is supported")
before = json.dumps(cab.to_dict(), sort_keys=True)
MP.ground_claim(cab, PAGES)
ok(json.dumps(cab.to_dict(), sort_keys=True) == before and cab.causes, "A  an ungrounded fact stays in the ClaimModel (never deleted, never changed)")
ok(M.FactGrounding.from_dict(G0[cause].to_dict()).supports, "A  FactGrounding round-trips")

# ═════════════════════════════════════════════════════════════════════════════
print("\nB  the grounding gate (hallucinated quote)")
hall = claim(cause_quote="Flood water entered the premises")      # not printed on the cited page
res_h = MP.run(POLICY, hall, PAGES, Fake(default=lambda r, blk: {"answer": {"exclusion": "direct", "condition": "applicable"}
                                                                    .get(r["type"], "true"),
                                                                    "claim_ids": ids_of(blk, "causes")[:1]}))[0]
rs = rec(res_h, "S1")
ok(rs.status == "downgraded" and rs.answer == "uncertain" and "MAPPING_UNGROUNDED_SUPPORT" in rs.reason_codes,
   "B  hallucinated cause quote + section 'true' -> downgraded to uncertain (MAPPING_UNGROUNDED_SUPPORT)")
ok(rec(res_h, "x1").answer == "insufficient_facts" and rec(res_h, "x1").status == "downgraded",
   "B  ungrounded-only exclusion 'direct' -> insufficient_facts (open)")
ok(rec(res_h, "w1").answer == "insufficient_facts" and rec(res_h, "w1").status == "downgraded",
   "B  ungrounded-only warranty 'applicable' -> insufficient_facts (open)")

def claim_q(cause_quote, subject_quotes, cause_page=1):
    """claim() with each subject's own quote (A70: a subject's grounding is its own)."""
    return CL.build_claim_model(
        [{"kind": "cause", "text": "fire broke out in the godown due to a short circuit",
          "source": src("claim_form", CF, cause_page, cause_quote)}] +
        [{"kind": "subject", "ref": "s%d" % i, "description": d, "source": src("claim_form", CF, 1, q)}
         for i, (d, q) in enumerate(subject_quotes)] +
        [{"kind": "interest", "interest": "material_damage", "occurred": "true", "claimed": "true",
          "source": src("claim_form", CF, 1, "Stock of cotton bales damaged")}])


hall_all = claim_q("Flood water entered the premises", [("stock of cotton bales", "Motor winding burnt out")])
res_hv = MP.run(POLICY, hall_all, PAGES, Fake(default=lambda r, blk: {"answer": "true", "maps_affected_subject": "true",
                                                                         "subject_ids": ids_of(blk, "subjects"),
                                                                         "claim_ids": ids_of(blk, "causes")[:1]}
                                                 if r["type"] == "insured_value" else None))[0]
ok(rec(res_hv, "v1").maps_affected_subject == "uncertain" and rec(res_hv, "v1").answer == "uncertain"
   and rec(res_hv, "v1").status == "downgraded",
   "B  insured value mapped on ungrounded support only (cause AND subject hallucinated) -> answer + maps_affected_subject open")
res_g = MP.run(POLICY, claim(), PAGES, Fake(script={"S1": T()}))[0]
ok(rec(res_g, "S1").status == "answered" and rec(res_g, "S1").answer == "true", "B  grounded support + true -> kept (eligible)")
dh = D.derive(POLICY, hall, res_h)
dg = D.derive(POLICY, claim(), res_g)
sdh = next(s for s in dh.section_decisions if s.sid == "S1")
ok("MAPPING_UNGROUNDED_SUPPORT" in sdh.derivation.reason_codes and sdh.derivation.confidence != "high",
   "B  derive: the hallucinated-quote section is never a HIGH (printable) conclusion")
res_none = MP.run(POLICY, claim(), PAGES, Fake(script={"S1": {"answer": "true", "claim_ids": []}}))[0]
ok(rec(res_none, "S1").status == "downgraded", "B  a definite answer citing NO claim fact -> downgraded")

# ═════════════════════════════════════════════════════════════════════════════
print("\nC  ids")
reqs = []
f = Fake()
MP.run(POLICY, claim(), PAGES, f)
req = MP.parse_request(f.calls[0][0])
sent = {r["id"] for r in req["records"]}
ok(sent == {"S1", "v1", "v2", "v3", "vx", "x1", "w1", "a1"},
   "C  every record the derivation reads is requested by its id (no premium, no definition, no insuring clause)")
blk = json.loads(f.calls[0][1].split("===== CLAIM EVENT =====\n", 1)[1])
ok(blk["event_id"] == "E1" and cause in ids_of(blk, "causes") and subj in ids_of(blk, "subjects"),
   "C  the claim block carries the ClaimModel's own fact ids and event id")
r_inv = MP.run(POLICY, claim(), PAGES, Fake(script={"S1": {"answer": "true", "claim_ids": ["C99"]}}))[0]
ok(rec(r_inv, "S1").status == "rejected" and rec(r_inv, "S1").answer == "uncertain", "C  an invented claim id -> rejected, open")
r_ip = MP.run(POLICY, claim(), PAGES, Fake(mutate=lambda n, o: dict(o, records=o["records"] + [{"id": "S99", "answer": "true"}])))[0]
ok(all(r.status == "missing" for r in r_ip.records) and r_ip.status == "failed", "C  an invented policy id -> the whole batch unusable")
r_ev = MP.run(POLICY, claim(), PAGES, Fake(mutate=lambda n, o: dict(o, event_id="E9")))[0]
ok(all(r.status == "missing" for r in r_ev.records), "C  an invented event id -> the whole batch unusable")
dup = copy.deepcopy(res_g.to_dict())
dup["records"][1]["mapping_id"] = dup["records"][0]["mapping_id"]
ok(_raises(lambda: M.MappingResult.from_dict(dup)), "C  a duplicate mapping id is refused by the model")
dup2 = copy.deepcopy(res_g.to_dict())
dup2["records"].append(copy.deepcopy(dup2["records"][0]))
dup2["records"][-1]["mapping_id"] = "MPX"
ok(_raises(lambda: M.MappingResult.from_dict(dup2)), "C  two records for one (event, policy record) are refused")
bad_ev = copy.deepcopy(res_g.to_dict())
bad_ev["records"][0]["event_id"] = "E7"
ok(_raises(lambda: M.MappingResult.from_dict(bad_ev)), "C  a record naming an unknown event is refused")

# ═════════════════════════════════════════════════════════════════════════════
print("\nD  strict response")
for label, raw, complete in (("empty", "", True), ("malformed", "{not json", True),
                             ("prose around JSON", 'Here: {"event_id": "E1", "records": []}', True),
                             ("truncated (provider)", json.dumps({"event_id": "E1", "records": []}), False),
                             ("extra top-level key", json.dumps({"event_id": "E1", "records": [], "note": "x"}), True)):
    r = MP.run(POLICY, claim(), PAGES, Fake(raw=raw, complete=complete))[0]
    ok(r.status == "failed" and all(x.status == "missing" and x.answer == M.open_answer(x.record_type) for x in r.records),
       "D  %s -> nothing applied, every record missing / open" % label)
r_om = MP.run(POLICY, claim(), PAGES, Fake(script={"S1": T(), "v1": "omit"}))[0]
ok(all(x.status == "missing" for x in r_om.records), "D  an omitted requested row -> the batch is unusable (never a valid prefix)")
r_dp = MP.run(POLICY, claim(), PAGES, Fake(mutate=lambda n, o: dict(o, records=o["records"] + o["records"][:1])))[0]
ok(all(x.status == "missing" for x in r_dp.records), "D  a duplicate row -> the batch is unusable")
r_il = MP.run(POLICY, claim(), PAGES, Fake(script={"S1": {"answer": "yes", "claim_ids": [cause]}}))[0]
ok(rec(r_il, "S1").status == "rejected" and "MAPPING_INVALID" in rec(r_il, "S1").reason_codes, "D  an illegal answer -> rejected")
r_wv = MP.run(POLICY, claim(), PAGES, Fake(script={"x1": {"answer": "true", "claim_ids": [cause]},
                                                   "w1": {"answer": "breached", "claim_ids": [cause]},
                                                   "S1": {"answer": "direct", "claim_ids": [cause]}}))[0]
ok(all(rec(r_wv, p).status == "rejected" for p in ("x1", "w1", "S1")),
   "D  the wrong answer vocabulary for a record type (true on an exclusion, 'breached', 'direct' on a section) -> rejected")
r_ex = MP.run(POLICY, claim(), PAGES, Fake(script={"S1": {"answer": "true", "claim_ids": [cause], "covered": "yes"}}))[0]
ok(rec(r_ex, "S1").status == "rejected", "D  an extra invented semantic key on a record -> rejected")
r_fig = MP.run(POLICY, claim(), PAGES, Fake(script={"S1": {"answer": "true", "claim_ids": [cause], "reason": "loss of Rs 12,50,000"}}))[0]
ok(rec(r_fig, "S1").status == "rejected", "D  a reason citing a figure -> rejected")
r_ms = MP.run(POLICY, claim(), PAGES, Fake(script={"S1": {"answer": "true", "claim_ids": [cause], "maps_affected_subject": "true"}}))[0]
ok(rec(r_ms, "S1").status == "rejected", "D  maps_affected_subject on a non-insured-value record -> rejected")
ok(rec(r_wv, "S1").answer == "uncertain" and rec(r_wv, "x1").answer == "insufficient_facts",
   "D  a rejected record carries its type's OPEN answer")

# ═════════════════════════════════════════════════════════════════════════════
print("\nE  completion")
f_b = Fake(fail=lambda n: n == 2)
r_b = MP.map_policy(POLICY, claim(), G0, f_b, batch_max=3)
nb = len(f_b.calls)
ok(nb == 3 and len(r_b.batches) == 3, "E  records batched (3 per batch -> 3 batches)")
failed = [b for b in r_b.batches if b.status == "failed"]
ok(len(failed) == 1 and failed[0].batch_id == "1.2" and all(rec(r_b, p).status == "missing" for p in failed[0].policy_ids)
   and all(rec(r_b, p).status != "missing" for b in r_b.batches if b.status != "failed" for p in b.policy_ids),
   "E  one failed batch: ONLY its records missing, the other batches applied")
ok(r_b.status == "incomplete", "E  run status incomplete")
f_t = Fake(complete=lambda n: n != 1)
r_t = MP.map_policy(POLICY, claim(), G0, f_t, batch_max=3)
ok(all(rec(r_t, p).status == "missing" and "MAPPING_INCOMPLETE" in rec(r_t, p).reason_codes
       for p in r_t.batches[0].policy_ids), "E  a truncated batch (valid JSON, finish=length) -> nothing of it applied")
ok(sorted((r.event_id, r.policy_id) for r in res_g.records) == sorted(("E1", p) for p in sent),
   "E  every requested record of the event receives exactly one mapping record")
ok(res_g.status == "complete" and all(b.status == "complete" for b in res_g.batches), "E  a complete run is 'complete'")

# ═════════════════════════════════════════════════════════════════════════════
print("\nF  sections")
d0 = D.derive(POLICY, claim())
s0 = next(s for s in d0.section_decisions if s.sid == "S1")


def sd(d, sid):
    return next(s for s in d.section_decisions if s.sid == sid)


full_true = Fake(default=lambda r, blk: {"answer": {"exclusion": "not_triggered", "condition": "applicable"}.get(r["type"], "true"),
                                         "claim_ids": ids_of(blk, "causes")[:1],
                                         **({"maps_affected_subject": "true", "subject_ids": ids_of(blk, "subjects")}
                                            if r["type"] == "insured_value" else {})})
r_ft = MP.run(POLICY, claim(), PAGES, full_true)[0]
dt = D.derive(POLICY, claim(), r_ft)
ok(sd(dt, "S1").engaged == s0.engaged and sd(dt, "S1").derivation.confidence == s0.derivation.confidence
   and rec(r_ft, "S1").mapping_id in sd(dt, "S1").derivation.mapping_ids,
   "F  mapping true on a section the rules engage: result unchanged, the mapping id recorded")
r_ff = MP.run(POLICY, claim(), PAGES, Fake(script={"S1": {"answer": "false", "claim_ids": [cause]}}, default=full_true.default))[0]
dff = D.derive(POLICY, claim(), r_ff)
ok(sd(dff, "S1").engaged == s0.engaged and "MAPPING_DISAGREEMENT" in sd(dff, "S1").derivation.reason_codes
   and sd(dff, "S1").derivation.confidence != "high" and any(f.reason_code == "MAPPING_DISAGREEMENT" for f in dff.findings),
   "F  mapping false on an engaged section: NEVER flipped; MAPPING_DISAGREEMENT, confirmable")
r_fu = MP.run(POLICY, claim(), PAGES, Fake(script={"S1": {"answer": "uncertain"}}, default=full_true.default))[0]
dfu = D.derive(POLICY, claim(), r_fu)
ok(sd(dfu, "S1").engaged == s0.engaged and "MAPPING_UNCERTAIN" in sd(dfu, "S1").derivation.reason_codes
   and sd(dfu, "S1").derivation.confidence != "high", "F  mapping uncertain: result kept, confidence capped (confirmable)")
r_fnf = MP.run(POLICY, claim(), PAGES, Fake(script={"S1": {"answer": "false", "claim_ids": []}}, default=full_true.default))[0]
ok(rec(r_fnf, "S1").answer == "uncertain", "F  false with no grounded contradiction cited -> uncertain (absence is not a negative)")
TWO = pol("standard_fire_special_perils",
          [sec("S1", "Section I - Fire", "property_damage", sms=("stock",)),
           sec("S2", "Section II - Burglary", "burglary_housebreaking", sms=("stock",))],
          [val("v1", "Stock", 50000000, subject_matter="stock"), val("v2", "Stock (burglary)", 5000000, sid="S2", subject_matter="stock")],
          [FIRE_INS])
d2 = D.derive(TWO, claim())
out = [s.sid for s in d2.section_decisions if s.engaged == "false"]
r_s2 = MP.run(TWO, claim(), PAGES, Fake(default=lambda r, blk: {"answer": "true", "claim_ids": ids_of(blk, "causes")[:1]}
                                        if r["type"] == "section" else None))[0]
d2m = D.derive(TWO, claim(), r_s2)
ok(all(sd(d2m, s).engaged == "false" for s in out) and (not out or any(f.reason_code == "MAPPING_DISAGREEMENT" for f in d2m.findings)),
   "F  mapping true never engages a section the rules rule out (%s)" % (out or "none ruled out"))

# ═════════════════════════════════════════════════════════════════════════════
print("\nG  A62: same printed title, different path")
A62 = pol("industrial_all_risks",
          [sec("SA", "Material Damage", "property_damage", sms=("stock",), path=["Part A - Unit 1"]),
           sec("SB", "Material Damage", "property_damage", sms=("stock",), path=["Part B - Unit 2"])],
          [val("v1", "Stock Unit 1", 5000000, sid="SA", subject_matter="stock"),
           val("v2", "Stock Unit 2", 5000000, sid="SB", subject_matter="stock")])
fa = Fake(script={"SA": T(), "SB": {"answer": "false", "claim_ids": [cause]}})
ra = MP.run(A62, claim(), PAGES, fa)[0]
reqa = MP.parse_request(fa.calls[0][0])
shown = [r for r in reqa["records"] if r["type"] == "section"]
ok(len(shown) == 2 and {r["id"] for r in shown} == {"SA", "SB"} and shown[0]["title"] == shown[1]["title"]
   and shown[0]["path"] != shown[1]["path"], "G  both same-titled sections are requested separately, by sid, with their paths")
ok(rec(ra, "SA").answer == "true" and rec(ra, "SB").answer == "false", "G  A true / B false kept apart (never keyed by title)")
ok(set(ra.for_event("E1")) >= {"SA", "SB"}, "G  the event view is keyed by policy id")

# ═════════════════════════════════════════════════════════════════════════════
print("\nH  insured value (maps_affected_subject)")
ov0 = d0.operative_value
r_h1 = MP.run(POLICY, claim(), PAGES, full_true)[0]
dh1 = D.derive(POLICY, claim(), r_h1)
ok(dh1.operative_value.vids == ov0.vids and dh1.operative_value.status == ov0.status,
   "H  maps_affected_subject true: the rules' operative value unchanged (%s, %s)" % (ov0.status, ov0.vids))


def mas(ans):
    return Fake(default=lambda r, blk: dict(full_true.default(r, blk), maps_affected_subject=ans)
                if r["type"] == "insured_value" else full_true.default(r, blk))


dh2 = D.derive(POLICY, claim(), MP.run(POLICY, claim(), PAGES, mas("false"))[0])
if ov0.status in ("resolved", "resolved_per_subject"):
    ok(dh2.operative_value.status == "requires_confirmation" and dh2.operative_value.vids == ov0.vids
       and dh2.operative_value.reason_code == "MAPPING_DISAGREEMENT",
       "H  maps_affected_subject false on the rules' selection -> requires_confirmation, the SAME vids (never another value)")
    dh3 = D.derive(POLICY, claim(), MP.run(POLICY, claim(), PAGES, mas("uncertain"))[0])
    ok(dh3.operative_value.vids == ov0.vids and dh3.operative_value.derivation.confidence != "high",
       "H  maps_affected_subject uncertain -> kept, never HIGH")
else:
    ok(dh2.operative_value.vids == ov0.vids, "H  an open operative value stays open with the mapping")
    ok(True, "H  (no resolved operative value in this fixture)")
r_pick = MP.run(POLICY, claim(), PAGES, mas("true"))[0]
dp = D.derive(POLICY, claim(), r_pick)
ok(set(dp.operative_value.vids) <= set(ov0.vids) | set(), "H  a mapping never adds / swaps an operative value")
fam = Fake()
MP.run(POLICY, claim(), PAGES, fam)
ok(not any(k in json.dumps(r) for r in MP.parse_request(fam.calls[0][0])["records"] for k in ('"amount"', '"raw"')),
   "H  insured-value records carry no amount / raw figure")
ok("MAPPING_ANSWER" not in json.dumps(res_g.to_dict()) and all(r.maps_affected_subject in (None, "true", "false", "uncertain")
                                                              for r in r_pick.records), "H  maps_affected_subject is a mapping_answer only")

# ═════════════════════════════════════════════════════════════════════════════
print("\nI  exclusions")
x0 = next(x for x in d0.exclusions if x.pid == "x1")
r_x = MP.run(POLICY, claim(), PAGES, Fake(script={"x1": {"answer": "direct", "claim_ids": [cause]}}, default=full_true.default))[0]
dx = D.derive(POLICY, claim(), r_x)
x1 = next(x for x in dx.exclusions if x.pid == "x1")
ok(x1.effect != "excludes" or x0.effect == "excludes", "I  a mapping 'direct' never creates an exclusion EFFECT")
if x0.engagement == "not_triggered":
    ok(x1.engagement == "not_triggered", "I  the rules' not_triggered is never overridden by a mapping direct")
elif x0.engagement == "insufficient_facts":
    ok(x1.engagement == "potential" and x1.reason_code == "MAPPING_CANDIDATE" and x1.effect == "unknown_pending_facts"
       and rec(r_x, "x1").mapping_id in x1.derivation.mapping_ids,
       "I  insufficient_facts + grounded mapping direct -> a CANDIDATE (potential, effect for its wording)")
else:
    ok(x1.engagement == x0.engagement, "I  the rules' own engagement stands")
PRES = pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage", sms=("stock",))],
           [val("v1", "Stock", 50000000, subject_matter="stock")],
           [FIRE_INS, prov("x7", "Clause 7", "exclusion", "S1")])
dpr0 = D.derive(PRES, claim())
r_pr = MP.run(PRES, claim(), PAGES, Fake(script={"x7": {"answer": "potential", "claim_ids": [cause]}}, default=full_true.default))[0]
dpr = D.derive(PRES, claim(), r_pr)
x7 = next(x for x in dpr.exclusions if x.pid == "x7")
ok(x7.effect != "excludes" and sd(dpr, "S1").coverage == sd(dpr0, "S1").coverage,
   "I  a mapping 'potential' alone never demotes physical cover (coverage %s kept)" % sd(dpr0, "S1").coverage)
r_pr2 = MP.run(PRES, claim(), PAGES, Fake(script={"x7": {"answer": "not_triggered", "claim_ids": [cause]}},
                                          default=full_true.default))[0]
ok(next(x for x in D.derive(PRES, claim(), r_pr2).exclusions if x.pid == "x7").engagement
   == next(x for x in dpr0.exclusions if x.pid == "x7").engagement, "I  a mapping not_triggered never changes the rules' engagement")
ok(all(e.engagement != "direct" for e in dpr0.exclusions if e.pid == "x7"), "I  presence alone is not engagement (no mapping)")

# ═════════════════════════════════════════════════════════════════════════════
print("\nJ  warranties / conditions")
w0 = next(w for w in d0.warranties if w.pid == "w1")
r_w = MP.run(POLICY, claim(), PAGES, Fake(script={"w1": {"answer": "applicable", "claim_ids": [cause]}}, default=full_true.default))[0]
dw = D.derive(POLICY, claim(), r_w)
w1 = next(w for w in dw.warranties if w.pid == "w1")
ok(w1.compliance == w0.compliance and w1.compliance != "breached", "J  applicable never changes compliance (%s), never a breach" % w1.compliance)
if w0.applicable == "unknown":
    ok(w1.applicable == "true" and w1.reason_code == "MAPPING_CANDIDATE" and w1.derivation.confidence != "high",
       "J  applicability opened by a grounded mapping -> a confirmable candidate")
else:
    ok(w1.applicable == w0.applicable, "J  the rules' applicability stands")
r_wn = MP.run(POLICY, claim(), PAGES, Fake(script={"w1": {"answer": "not_applicable", "claim_ids": [cause]}}, default=full_true.default))[0]
ok(all(w.compliance != "breached" for w in D.derive(POLICY, claim(), r_wn).warranties), "J  not_applicable never a breach")
ok("breached" not in O.values("applicability_answer") and "compliance" not in MP.RULES.split("condition (warranty")[1][:200].lower()
   .replace("never compliance", ""), "J  the answer set has no breach / compliance value")

# ═════════════════════════════════════════════════════════════════════════════
print("\nK  sublimit / extension trigger characterisation")
LOC = pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage", sms=("stock",))],
          [val("v1", "Stock", 50000000, subject_matter="stock"),
           val("v5", "Limit as per Location Clause", 1000000, "sublimit", sid=None)],
          [FIRE_INS, prov("c1", "Location Clause", "limit_clause",
                          wording="the limit applies to goods stored at any one location other than the insured premises")])
dl0 = D.derive(LOC, claim())
s50 = next(s for s in dl0.sublimits if s.vid == "v5")
trig = {"dimensions": ["location"], "basis": "location", "quote": "goods stored at any one location"}
r_l = MP.run(LOC, claim(), PAGES, Fake(script={"c1": {"answer": "uncertain", "trigger": trig}}, default=full_true.default))[0]
ok(rec(r_l, "c1").trigger is not None and rec(r_l, "c1").trigger.dimensions == ["location"], "K  a clause's trigger characterised (structure)")
dl = D.derive(LOC, claim(), r_l)
s5 = next(s for s in dl.sublimits if s.vid == "v5")
ok(s5.state != "triggered" and (s50.state != "potentially_applicable" or s5.state == "potentially_applicable"),
   "K  a location characterisation with the loss place open: the Location Clause stays OPEN (%s -> %s)" % (s50.state, s5.state))
for bad, why in (({"dimensions": ["location"], "triggered": True, "quote": "goods stored"}, "a 'triggered' key"),
                 ({"dimensions": ["location"], "quote": "goods in any warehouse worldwide"}, "a quote not in its wording"),
                 ({"dimensions": ["location"], "perils": ["meteor_swarm"], "quote": "goods stored"}, "a term outside the ontology"),
                 ({"dimensions": [], "quote": "goods stored"}, "no dimension"),
                 ({"dimensions": ["triggered"], "quote": "goods stored"}, "'triggered' as a dimension")):
    rb = MP.run(LOC, claim(), PAGES, Fake(script={"c1": {"answer": "uncertain", "trigger": bad}}, default=full_true.default))[0]
    ok(rec(rb, "c1").status == "rejected", "K  a trigger with %s -> rejected" % why)
rbx = MP.run(LOC, claim(), PAGES, Fake(script={"S1": {"answer": "true", "claim_ids": [cause], "trigger": trig}}, default=full_true.default))[0]
ok(rec(rbx, "S1").status == "rejected", "K  a trigger on a section record -> rejected")
ok("triggered" not in O.values("mapping_answer") and "triggered" not in O.values("trigger_dimension"),
   "K  no mapping vocabulary can say 'triggered'")
tr_claim = CL.build_claim_model([
    {"kind": "cause", "text": "truck overturned on the highway", "source": src("claim_form", CF, 1, "Fire broke out in the godown")},
    {"kind": "phase", "phase": "inland_transit", "raw": "in transit", "source": src("claim_form", CF, 1, "Fire broke out in the godown")},
    {"kind": "subject", "ref": "t", "description": "stock", "source": src("claim_form", CF, 1, "Stock of cotton bales damaged")}])
dlt0 = D.derive(LOC, tr_claim)
dlt = D.derive(LOC, tr_claim, MP.run(LOC, tr_claim, PAGES, Fake(script={"c1": {"answer": "uncertain", "trigger": trig}},
                                                                   default=full_true.default))[0])
st_t = next(s for s in dlt.sublimits if s.vid == "v5")
ok(st_t.state != "triggered", "K  transit loss: a site / location limit never auto-triggers (%s)" % st_t.state)
ok(all(s.state != "triggered" or s.derivation.confidence != "high" or next(z for z in dl0.sublimits if z.vid == s.vid).state == "triggered"
       for s in dl.sublimits), "K  a characterisation never makes a limit HIGH-triggered by itself")

# ═════════════════════════════════════════════════════════════════════════════
print("\nL  add-ons")
a0 = next(a for a in d0.addons if a.pid == "a1")
r_a = MP.run(POLICY, claim(), PAGES, Fake(script={"a1": {"answer": "true", "claim_ids": [cause],
                                                         "trigger": {"dimensions": ["expense"], "expense_heads": ["debris_removal"],
                                                                     "quote": "removal of debris"}}},
                                          default=full_true.default))[0]
da = D.derive(POLICY, claim(), r_a)
a1 = next(a for a in da.addons if a.pid == "a1")
ok(set(a1.dims) == set(a0.dims) and all(a1.dims.get(k) == a0.dims.get(k) for k in ("granted", "claimed", "incurred", "supported")
                                        if k in a0.dims),
   "L  granted / incurred / claimed / supported never changed by the mapping (triggered evaluated only)")
ok(a1.state != "applicable" or a1.derivation.confidence != "high", "L  a mapping-characterised add-on is never HIGH-applicable")
ok(a1.dims.get("triggered") != "true" or a1.dims.get("claimed") in ("true", "unknown", "false"), "L  lifecycle dimensions kept apart")

# ═════════════════════════════════════════════════════════════════════════════
print("\nM  no figures in the request")
fm = Fake()
MP.run(POLICY, claim(), PAGES, fm)
text = fm.calls[0][0] + fm.calls[0][1]
ok(not re.search(r"50000000|90000000|5000000|125000|12,50,000|1250000|10,000", text),
   "M  no policy SI / limit / premium / deductible amount, no claim amount in the request")
ok("[amount]" in text, "M  a figure inside a shown label is withheld as [amount]")
ok(MP.withhold("Excess Rs 10,000 or 5,00,000 and INR 25000") .count("[amount]") == 3, "M  withhold covers Rs / grouped / INR figures")
ok("RULES" and "size of a number" in MP.RULES, "M  the rules forbid judging from the size of a number")

# ═════════════════════════════════════════════════════════════════════════════
print("\nN  prompt compactness")
ok("Declaration by the insured" not in text and "Survey report" not in text, "N  no claim page text / bundle in the request")
ok("words as defined" not in text, "N  a record nothing reads (definition) is not sent")
ok("goods to be stored" in text and "electrical or mechanical breakdown" in text,
   "N  a provision shows its OWN grounded wording (structurally relevant)")
ok(len(text) < 12000, "N  the request is compact (%d chars)" % len(text))
ok(not any(k in text for k in ("preamble", "about_the_insured", "ila_occurrence", "narrative")),
   "N  no generated report narrative")

# ═════════════════════════════════════════════════════════════════════════════
print("\nO  event isolation")
two = CL.build_claim_model([
    {"kind": "event", "event": "E1", "description": "fire in the godown", "source": src("claim_form", CF, 1, "Fire broke out in the godown")},
    {"kind": "cause", "event": "E1", "text": "fire broke out in the godown", "source": src("claim_form", CF, 1, "Fire broke out in the godown")},
    {"kind": "subject", "event": "E1", "ref": "s", "description": "stock of cotton bales", "source": src("claim_form", CF, 1, "Stock of cotton bales damaged")},
    {"kind": "event", "event": "E2", "description": "flood at the second unit", "source": src("survey_observation", SR, 1, "Survey report")},
    {"kind": "cause", "event": "E2", "text": "flood water entered unit two", "source": src("survey_observation", SR, 1, "Survey report")},
    {"kind": "subject", "event": "E2", "ref": "b", "description": "building of unit two", "source": src("survey_observation", SR, 1, "Survey report")}])
fo = Fake()
ro = MP.run(POLICY, two, PAGES, fo)[0]
pref = {json.loads(p.split("===== CLAIM EVENT =====\n", 1)[1])["event_id"]: p for _pr, p, _m in fo.calls}
ok(set(pref) == {"E1", "E2"} and set(ro.event_ids) == {"E1", "E2"}, "O  one mapping scope per loss event")
ok("flood" not in pref["E1"] and "unit two" not in pref["E1"] and "godown" not in pref["E2"],
   "O  E1's request never shows E2's facts, and E2's never E1's")
ok(len(ro.for_event("E1")) == len(ro.for_event("E2")) == len(sent), "O  every record answered once per event")
e2c = [c.cause_id for c in two.causes if c.event_id == "E2"]
r_cross = MP.run(POLICY, two, PAGES, Fake(default=lambda r, blk: {"answer": "true", "claim_ids": e2c}
                                          if r["type"] == "section" and blk["event_id"] == "E1" else None))[0]
ok(rec(r_cross, "S1", "E1").status == "rejected", "O  E1's answer citing an E2 fact id -> rejected (ids never cross)")
bi = CL.build_claim_model([
    {"kind": "event", "event": "E1", "description": "fire damaged the machine", "source": src("claim_form", CF, 1, "Fire broke out in the godown")},
    {"kind": "subject", "event": "E1", "ref": "m", "description": "stock of cotton bales", "source": src("claim_form", CF, 1, "Stock of cotton bales damaged")},
    {"kind": "event", "event": "E2", "description": "production stopped", "source": src("claim_form", CF, 2, "Declaration by the insured")},
    {"kind": "interest", "event": "E2", "interest": "business_interruption", "occurred": "true", "claimed": "true",
     "source": src("claim_form", CF, 2, "Declaration by the insured")},
    {"kind": "relation", "relation": "bi_results_from_md", "from": "E1", "to": "E2"}])
fbi = Fake()
MP.run(POLICY, bi, PAGES, fbi)
pbi = {json.loads(p.split("===== CLAIM EVENT =====\n", 1)[1])["event_id"]: json.loads(p.split("===== CLAIM EVENT =====\n", 1)[1])
       for _pr, p, _m in fbi.calls}
if "E2" in pbi:
    ok(pbi["E2"].get("via_relation") and pbi["E2"]["via_relation"][0]["from_event"] == "E1"
       and not pbi.get("E1", {}).get("via_relation"), "O  the explicit bi_results_from_md relation carries E1 facts into E2 only")
else:
    ok(True, "O  (one loss event in the BI fixture)")
dmo = D.derive(POLICY, two, ro)
ok(all(ev.derivation is not None for ev in dmo.events) and len(dmo.events) == 2, "O  derive: one derivation per event with its own mapping")

# ═════════════════════════════════════════════════════════════════════════════
print("\nP  unknown family")
UNKF = {"value": "bespoke_trade_cover", "recognition": "unknown"}
UNK = pol(UNKF, [sec("S1", "Cover A", UNKF, sms=("stock",))], [val("v1", "Stock", 50000000, subject_matter="stock")],
          recognition="fully_unknown")
fu = Fake(script={"S1": T()})
ru = MP.run(UNK, claim(), PAGES, fu)[0]
ok(ru.status == "complete" and rec(ru, "S1").answer == "true" and "bespoke_trade_cover" in fu.calls[0][0],
   "P  an unknown program family still maps, its family shown as unknown (never coerced)")
ok(json.dumps(UNK.to_dict(), sort_keys=True) == json.dumps(pol(UNKF, [sec("S1", "Cover A", UNKF, sms=("stock",))],
                                                                [val("v1", "Stock", 50000000, subject_matter="stock")],
                                                                recognition="fully_unknown").to_dict(), sort_keys=True),
   "P  the policy model unchanged by mapping")

# ═════════════════════════════════════════════════════════════════════════════
print("\nQ  provider contract")
src_map = io.open(os.path.join(_ROOT, "backend", "policy_engine", "mapping.py"), encoding="utf-8").read()
tree = ast.parse(src_map)
imps = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
    {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
ok(not any(m and re.search(r"openai|anthropic|router|backend\.llm|requests|httpx|sarvam|ocr|qdrant", m) for m in imps),
   "Q  mapping.py imports no provider SDK / router / OCR (%s)" % sorted(m for m in imps if m))
ok("call(" in src_map and "Call = Callable" in src_map, "Q  the call is injected")
for mod in ("derive", "model", "adapter"):
    s = io.open(os.path.join(_ROOT, "backend", "policy_engine", mod + ".py"), encoding="utf-8").read()
    ok("call_with_completion" not in s and "backend.llm" not in s, "Q  no provider call inside %s.py" % mod)
pf = io.open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"), encoding="utf-8").read()
ok('task="classify"' in pf[pf.find("def _mapping_call"):pf.find("def _mapping_call") + 3000],
   "Q  the production mapping call is the classify tier")

# ═════════════════════════════════════════════════════════════════════════════
print("\nR  cache")
g = MP.ground_claim(claim(), PAGES)
k0 = MP.cache_key(POLICY, claim(), g)
ok(k0 == MP.cache_key(POLICY, claim(), MP.ground_claim(claim(), PAGES)), "R  same inputs -> same key")
c2 = claim(extra=[{"kind": "attribute", "attribute": "repair_disposition", "raw": "repair", "source": src("claim_form", CF, 1, "Claim form")}])
ok(MP.cache_key(POLICY, c2, MP.ground_claim(c2, PAGES)) != k0, "R  claim changes -> key changes")
ok(MP.cache_key(TWO, claim(), g) != k0, "R  policy changes -> key changes")
pages2 = copy.deepcopy(PAGES)
pages2[CF][0]["text"] = "illegible"
ok(MP.cache_key(POLICY, claim(), MP.ground_claim(claim(), pages2)) != k0, "R  grounding changes -> key changes")
_v = MP.MAPPING_VERSION
MP.MAPPING_VERSION = "p9.test"
ok(MP.cache_key(POLICY, claim(), g) != k0, "R  mapping version changes -> key changes")
MP.MAPPING_VERSION = _v
fc = Fake(default=full_true.default)
r1, reused1 = MP.run(POLICY, claim(), PAGES, fc)
r2, reused2 = MP.run(POLICY, claim(), PAGES, fc, cached=r1.to_dict())
ok(not reused1 and reused2 and len(fc.calls) == 1, "R  a complete cached result for the same key is reused (no second call)")
r3, reused3 = MP.run(POLICY, c2, PAGES, fc, cached=r1.to_dict())
ok(not reused3 and len(fc.calls) == 2, "R  a cached result for other inputs is never reused")
ok(MP.for_derivation(r1.to_dict(), POLICY, c2, PAGES).status == "stale", "R  for_derivation: a stale mapping is never read")
ok(MP.for_derivation(None, POLICY, claim(), PAGES).status == "not_run", "R  for_derivation: no mapping -> not_run (empty)")
dst = D.derive(POLICY, claim(), MP.for_derivation(r1.to_dict(), POLICY, c2, PAGES))
ok(any(f.reason_code == "MAPPING_INCOMPLETE" for f in dst.findings), "R  derive over a stale / empty mapping holds back (fails closed)")
r_inc = MP.map_policy(POLICY, claim(), G0, Fake(fail=lambda n: True))
r4, reused4 = MP.run(POLICY, claim(), PAGES, fc, cached=r_inc.to_dict())
ok(not reused4, "R  a failed / incomplete cached result is never reused as complete")

# ═════════════════════════════════════════════════════════════════════════════
print("\nS  derive compatibility + determinism")
ok(json.dumps(D.derive(POLICY, claim()).to_dict(), sort_keys=True) == json.dumps(d0.to_dict(), sort_keys=True)
   and "mapping_ids" not in json.dumps(d0.to_dict()), "S  derive(policy, claim) is the P6 result, no mapping ids")
ok(json.dumps(D.derive(POLICY, claim(), r_ft).to_dict(), sort_keys=True) == json.dumps(dt.to_dict(), sort_keys=True),
   "S  derive(policy, claim, mapping) deterministic")
old = json.loads(json.dumps(d0.to_dict()))
ok(M.Derivation.from_dict(old).to_dict() == d0.to_dict(), "S  an old derivation without mapping ids loads and re-serialises")
ok(not M.check_links(POLICY, dt) and not M.check_links(POLICY, dff) and not M.check_links(POLICY, dh2), "S  check_links clean with a mapping")
bm = (json.dumps(POLICY.to_dict(), sort_keys=True), json.dumps(claim().to_dict(), sort_keys=True))
D.derive(POLICY, claim(), r_ft)
ok(bm == (json.dumps(POLICY.to_dict(), sort_keys=True), json.dumps(claim().to_dict(), sort_keys=True)), "S  inputs unmodified")
ok(_raises(lambda: D.derive(POLICY, claim(), {"records": []})), "S  derive refuses a mapping that is not a MappingResult")
ok(dt.to_dict() == M.Derivation.from_dict(json.loads(json.dumps(dt.to_dict()))).to_dict(), "S  derivation with mapping ids round-trips")
dem = D.derive(POLICY, claim(), MP.empty("not_run"))
ok(any(f.reason_code == "MAPPING_INCOMPLETE" for f in dem.findings)
   and all(s.derivation.confidence != "high" for s in dem.section_decisions if s.engaged == "true"),
   "S  a mapping that never ran: every mapping-dependent conclusion held back (fail closed)")
ok(not glob.glob(os.path.join(_ROOT, "frontend", "**", "*mapping*"), recursive=True), "S  no Builder mapping view (the P10 panel reads _policy_derivation only)")

# ═════════════════════════════════════════════════════════════════════════════
print("\nT  regressions")
import policy_golden as PG  # noqa: E402

g86 = [p for p in glob.glob(os.path.join(_TOOLS, "golden", "policy", "cases", "*.json")) if "03986" in os.path.basename(p)]
if g86:
    gj = json.load(io.open(g86[0], encoding="utf-8"))
    p86 = M.PolicyModel.from_dict(gj["policy_truth"]) if "policy_truth" in gj else None
    c86 = M.ClaimModel.from_dict(gj["claim_truth"]) if "claim_truth" in gj else None
    if p86 and c86:
        d86 = D.derive(p86, c86)
        r86 = MP.run(p86, c86, {}, Fake(default=lambda r, blk: {"answer": {"exclusion": "direct", "condition": "applicable"}
                                                                   .get(r["type"], "true"), "claim_ids": list(blk.get("event", {}) and [blk["event"]["id"]]),
                                                                   **({"maps_affected_subject": "true", "subject_ids": []}
                                                                      if r["type"] == "insured_value" else {})}))[0]
        dm86 = D.derive(p86, c86, r86)
        ok(dm86.operative_value.status == d86.operative_value.status and dm86.operative_value.vids == d86.operative_value.vids
           and dm86.operative_value.status not in ("resolved", "resolved_per_subject") or d86.operative_value.status in ("resolved",),
           "T  03986: the mapping never selects between the two project values (%s kept)" % d86.operative_value.status)
        ok(not any(r.status == "answered" and r.answer not in ("uncertain", "insufficient_facts") for r in r86.records),
           "T  03986 with no stored claim page text: every definite answer downgraded (nothing ungrounded is definite)")
        ok(any(m.reason_code == "REFERENCE_UNRESOLVED" for m in dm86.missing_information) ==
           any(m.reason_code == "REFERENCE_UNRESOLVED" for m in d86.missing_information), "T  03986: the memo stays missing")
    else:
        ok(True, "T  (03986 golden shape not a policy/claim pair)")
else:
    ok(True, "T  (03986 golden absent)")
BI = pol("standard_fire_special_perils",
         [sec("S1", "Section I - Fire", "property_damage", sms=("stock",)),
          sec("S2", "Section II - Business Interruption", "business_interruption", interest="business_interruption")],
         [val("v1", "Stock", 50000000, subject_matter="stock"), val("v2", "Gross profit", 20000000, sid="S2")], [FIRE_INS])
bionly = CL.build_claim_model([
    {"kind": "cause", "text": "fire broke out in the godown", "source": src("claim_form", CF, 1, "Fire broke out in the godown")},
    {"kind": "subject", "ref": "s", "description": "stock of cotton bales", "source": src("claim_form", CF, 1, "Stock of cotton bales damaged")},
    {"kind": "interest", "interest": "material_damage", "occurred": "true", "claimed": "false", "source": src("claim_form", CF, 1, "Claim form")},
    {"kind": "interest", "interest": "business_interruption", "occurred": "true", "claimed": "true", "source": src("claim_form", CF, 1, "Claim form")}])
dbi0 = D.derive(BI, bionly)
dbi = D.derive(BI, bionly, MP.run(BI, bionly, PAGES, full_true)[0])
ok(sd(dbi, "S1").engaged == sd(dbi0, "S1").engaged and [s.sid for s in dbi.applicable_sections] == [s.sid for s in dbi0.applicable_sections],
   "T  BI-only: a physical MD fact is not an MD claim — a mapping 'true' on MD changes nothing (%s)" % sd(dbi0, "S1").engaged)
ok(all(w.compliance != "breached" for w in dbi.warranties) and all(e.engagement == next(z for z in dbi0.exclusions if z.pid == e.pid).engagement
                                                                    or e.reason_code == "MAPPING_CANDIDATE" for e in dbi.exclusions),
   "T  exclusions: presence != engagement; warranty: applicable != breached")
ok(st_t.state != "triggered" and next(s for s in dlt0.sublimits if s.vid == "v5").state != "triggered",
   "T  transit: a site / location limit does not map to a transit loss automatically")
ok(rec(ra, "SA").policy_id != rec(ra, "SB").policy_id and rec(ra, "SA").answer != rec(ra, "SB").answer,
   "T  A62: same-title sections stay independent")
from backend.policy_engine import extract as EX  # noqa: E402

# local corpus: stored cases, offline, fake replies ────────────────────────────
from backend.policy_engine import adapter as AD  # noqa: E402

repo_dir = os.path.join(_ROOT, "storage", "doc_repo")
stored = sorted(glob.glob(os.path.join(repo_dir, "*.json")))
n_ok = 0
if stored and os.getenv("POLICY_MAPPING_CORPUS", "1") != "0":
    for fp in stored:
        try:
            repo = json.load(io.open(fp, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(repo, dict) or not repo.get("documents"):
            continue
        cm = AD.claim_from_repo(repo)
        names = sorted(AD.claim_documents(repo))
        sid = os.path.splitext(os.path.basename(fp))[0]
        from backend.rag.ingestion import session_upload_dir  # noqa: E402
        cpages = AD.stored_pages(session_upload_dir(sid), names) if os.path.isdir(session_upload_dir(sid)) else {}
        gr = MP.ground_claim(cm, cpages)
        srcs = [s for g in gr.values() for s in g.sources]
        ok(all(s.document_id in names
               for s in srcs if s.source_type == "claim_document"),
           "T  corpus %s: claim facts grounded against claim documents only (%d sources, %d supported)"
           % (sid[:24], len(srcs), sum(1 for s in srcs if s.supports)))
        ok(set(gr) <= set(i for i, _k, _e, _s in MP.claim_facts(cm)), "T  corpus %s: fact ids are the ClaimModel's own" % sid[:24])
        n_ok += 1
        if n_ok >= 7:
            break
ok(True, "T  local corpus: %d stored case(s) grounded offline" % n_ok)

# ═════════════════════════════════════════════════════════════════════════════
print("\nU  A69: ONE claim-side / policy-side document split (P8's S0 route over the coarse classifier)")
_RC = {"read": False, "role": "claim_form", "subrole": None, "mode": "", "reason": "S0 role claim_form"}
_RP = {"read": True, "role": "schedule", "subrole": None, "mode": "full", "reason": "S0 role schedule"}
_CFQ = "Flood water entered the premises"
_SCHQ = "Perils insured: storm, tempest, flood and inundation"
u_pages = {"cf_policy.pdf": [{"page_no": 1, "text": "Claim form\nCause of loss: %s through the rear shutter." % _CFQ}],
           "sched.pdf": [{"page_no": 1, "text": "Policy schedule\n%s" % _SCHQ}],
           "jir.pdf": [{"page_no": 1, "text": "Joint inspection\nWater marks two feet high on the stock"}],
           "old_pol.pdf": [{"page_no": 1, "text": "Policy schedule (v1-era)\nCause: none"}]}


def u_repo(routes=True):
    docs = {"cf_policy.pdf": {"doc_type": "POLICY", "fields": {"cause_of_loss_short": _CFQ},
                              "field_pages": {"cause_of_loss_short": "1"}},
            "sched.pdf": {"doc_type": "POLICY", "fields": {"cause_of_loss_short": _SCHQ},
                          "field_pages": {"cause_of_loss_short": "1"}},
            "jir.pdf": {"doc_type": "JIR", "fields": {"cause_of_loss_short": "Water marks two feet high on the stock"},
                        "field_pages": {"cause_of_loss_short": "1"}}}
    if routes:
        docs["cf_policy.pdf"]["policy_route"] = dict(_RC)
        docs["sched.pdf"]["policy_route"] = dict(_RP)
    return {"documents": docs, "doc_types": {n: d["doc_type"] for n, d in docs.items()}}


_ur = u_repo()
_split = AD.claim_documents(_ur)
_ucm = AD.claim_from_repo(_ur)
_utexts = [c.text for c in _ucm.causes]
ok(_split.get("cf_policy.pdf") == "CLAIM_FORM" and any(_CFQ.lower() in t.lower() for t in _utexts),
   "U  doc_type POLICY + policy_route.read=false (claim_form): its claim fact enters the ClaimModel, typed CLAIM_FORM")
ok(any(s.category == "claim_form" and s.document_id == "cf_policy.pdf" for c in _ucm.causes for s in c.sources),
   "U  the routed claim form's source category is its grounded role (claim_form)")
_uc_pages = {n: p for n, p in u_pages.items() if n in _split}
ok("cf_policy.pdf" in _uc_pages and "sched.pdf" not in _uc_pages,
   "U  the routed claim form's stored page is claim-side text (the split the prefetch's _v2_claim_pages uses)")
_ug = MP.ground_claim(_ucm, _uc_pages)
_ucf = next(c for c in _ucm.causes if any(s.document_id == "cf_policy.pdf" for s in c.sources))
ok(_ug[_ucf.cause_id].supports and any(s.status == "verified" for s in _ug[_ucf.cause_id].sources),
   "U  that claim fact is VERIFIED against its own stored page")
ok("sched.pdf" not in _split and not any(s.document_id == "sched.pdf" for c in _ucm.causes for s in c.sources)
   and not any(_SCHQ.lower() in (c.text or "").lower() for c in _ucm.causes),
   "U  doc_type POLICY + policy_route.read=true: NEVER in the ClaimModel, no policy wording becomes a claim fact")
ok(_split.get("jir.pdf") == "JIR" and any(s.document_id == "jir.pdf" for c in _ucm.causes for s in c.sources),
   "U  an ordinary claim document is unchanged (its own type, its facts in)")
_uo = u_repo(routes=False)
ok(set(AD.claim_documents(_uo)) == {"jir.pdf"} and not any(s.document_id in ("cf_policy.pdf", "sched.pdf")
                                                         for c in AD.claim_from_repo(_uo).causes for s in c.sources),
   "U  an OLD repo (no policy_route): policy-classified documents stay policy-side, exactly as before")
_un = u_repo()
_un["documents"]["cf_policy.pdf"]["policy_read"] = {"policy": {"sections": []}}
ok("cf_policy.pdf" not in AD.claim_documents(_un), "U  a document carrying a native policy read is never claim-side")
for _role, _want in (("not_policy", "GENERAL"), ("unknown", "GENERAL"), ("certificate", "GENERAL")):
    _rr = u_repo()
    _rr["documents"]["cf_policy.pdf"]["policy_route"] = dict(_RC, role=_role)
    ok(AD.claim_documents(_rr).get("cf_policy.pdf") == _want,
       "U  route read=false, role %s -> %s (unknown category; never a guessed FIR / JIR / survey)" % (_role, _want))
_pol_side = [n for n in _ur["doc_types"] if n not in _split]
ok(not set(_pol_side) & set(_split) and set(_pol_side) | set(_split) == set(_ur["doc_types"]),
   "U  every document is on exactly ONE side (never both policy and claim evidence)")
ok(_raises(lambda: CL.statements_from_fields("sched.pdf", "POLICY", {"cause_of_loss_short": "x"}, {})),
   "U  P5 itself still refuses a POLICY document (the fix is in the bridge, not in P5)")
_pf_src = io.open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"), encoding="utf-8").read()
_prime = _pf_src.split("def _prime_policy_v2", 1)[1].split("\ndef ", 1)[0]
ok("claim_documents(repo)" in _prime and "POLICY_DOC_TYPES" not in _prime,
   "U  _prime_policy_v2 takes its claim / policy split from adapter.claim_documents (one rule, never a second)")
_ad_src = io.open(os.path.join(_ROOT, "backend", "policy_engine", "adapter.py"), encoding="utf-8").read()
ok("for name, dt in claim_documents(repo).items()" in _ad_src.split("def claim_from_repo", 1)[1].split("\ndef ", 1)[0],
   "U  claim_from_repo reads the same split")
# the prefetch's own function, run on the routed repo (stored_pages with no files on disk -> the fallback pages)
import backend.rag.report_prefetch as _RPF  # noqa: E402
_upr = u_repo()
_RPF._prime_policy_v2(_upr, "zqx_no_such_case_0000", [(n, p["page_no"], p["text"]) for n, ps in u_pages.items()
                                                       if n in _upr["doc_types"] for p in ps], None)
ok("cf_policy.pdf" in _upr["_v2_claim_pages"] and "cf_policy.pdf" not in _upr["_v2_pages"]
   and "sched.pdf" in _upr["_v2_pages"] and "sched.pdf" not in _upr["_v2_claim_pages"],
   "U  _prime_policy_v2: the routed claim form's page is in _v2_claim_pages, the schedule's stays policy-side only")
_upo = u_repo(routes=False)
_RPF._prime_policy_v2(_upo, "zqx_no_such_case_0000", [(n, p["page_no"], p["text"]) for n, ps in u_pages.items()
                                                       if n in _upo["doc_types"] for p in ps], None)
ok(set(_upo["_v2_claim_pages"]) == {"jir.pdf"} and set(_upo["_v2_pages"]) == {"cf_policy.pdf", "sched.pdf"},
   "U  _prime_policy_v2 on an old repo: the legacy doc_type split, unchanged")
_uconv = EX.build_conversion(_ur, {n: p for n, p in u_pages.items() if n not in _split})
ok(EX.doc_state("cf_policy.pdf", _ur["documents"]["cf_policy.pdf"]) == "claim"
   and EX.doc_state("sched.pdf", _ur["documents"]["sched.pdf"]) == "legacy",
   "U  P8 semantics unchanged: the routed claim form is 'claim', the read schedule policy-side (%s)" % _uconv.source)

# ═════════════════════════════════════════════════════════════════════════════
print("\nV  A70: a definite maps_affected_subject rests on the subjects it NAMES")
_vpg = {CF: [{"page_no": 1, "text": "Cause: Fire broke out in the godown due to a short circuit.\n"
                                    "Stock of cotton bales damaged. Office furniture charred."}]}
_FQ = "Fire broke out in the godown due to a short circuit"


def v_case(subjects, cause_quote=_FQ):
    cm = claim_q(cause_quote, subjects)
    g = MP.ground_claim(cm, _vpg)
    eid = MP.event_views(cm)[0][0]
    blk, allowed = MP._claim_block(eid, MP.event_views(cm)[0][1], {}, g, [])
    return cm, g, eid, allowed


def v_rec(cm, g, eid, allowed, **raw):
    return MP.validate_record(dict({"id": "v1", "answer": "true", "reason": "the stock"}, **raw),
                              {"id": "v1", "type": "insured_value"}, eid, "9.1", 1, allowed, g)


_S_OK = ("stock of cotton bales", "Stock of cotton bales damaged")
_S_BAD = ("stock of cotton bales", "Motor winding burnt out")
_cm, _g, _e, _al = v_case([_S_OK])
_s, _c = _cm.subjects[0].subject_id, _cm.causes[0].cause_id
_r = v_rec(_cm, _g, _e, _al, maps_affected_subject="true", subject_ids=[_s], claim_ids=[_c])
ok(_g[_s].supports and _g[_c].supports and _r.status == "answered" and _r.maps_affected_subject == "true",
   "V1 subject grounded + cause grounded -> definite subject mapping kept")
_cm2, _g2, _e2, _al2 = v_case([_S_OK], cause_quote="Flood water entered the premises")
_s2, _c2 = _cm2.subjects[0].subject_id, _cm2.causes[0].cause_id
_r = v_rec(_cm2, _g2, _e2, _al2, maps_affected_subject="true", subject_ids=[_s2], claim_ids=[_c2, _s2])
ok(not _g2[_c2].supports and _r.status == "answered" and _r.answer == "true" and _r.maps_affected_subject == "true",
   "V2 subject grounded + cause ungrounded, the answer citing the subject -> both kept definite")
_r = v_rec(_cm2, _g2, _e2, _al2, maps_affected_subject="true", subject_ids=[_s2], claim_ids=[_c2])
ok(_r.status == "downgraded" and _r.answer == "uncertain" and _r.maps_affected_subject == "true",
   "V2 subject grounded + cause ungrounded, citing only the cause -> relevance open, the SUBJECT answer (its own evidence) kept")
_cm3, _g3, _e3, _al3 = v_case([_S_BAD])
_s3, _c3 = _cm3.subjects[0].subject_id, _cm3.causes[0].cause_id
_r3 = v_rec(_cm3, _g3, _e3, _al3, maps_affected_subject="true", subject_ids=[_s3], claim_ids=[_c3])
ok(not _g3[_s3].supports and _g3[_c3].supports and _r3.status == "downgraded" and _r3.answer == "true"
   and _r3.maps_affected_subject == "uncertain" and "MAPPING_UNGROUNDED_SUPPORT" in _r3.reason_codes,
   "V3 subject UNgrounded + cause grounded -> answer true kept, maps_affected_subject uncertain, downgraded "
   "(MAPPING_UNGROUNDED_SUPPORT) — the exact adversarial reply")
_r = v_rec(_cm3, _g3, _e3, _al3, maps_affected_subject="false", subject_ids=[_s3], claim_ids=[_c3])
ok(_r.maps_affected_subject == "uncertain" and _r.status == "downgraded", "V3 ... a definite FALSE on an ungrounded subject is opened too")
_cm4 = CL.build_claim_model([
    {"kind": "event", "event": "E1", "description": "fire in the godown", "source": src("claim_form", CF, 1, _FQ)},
    {"kind": "subject", "event": "E1", "ref": "s", "description": "stock of cotton bales",
     "source": src("claim_form", CF, 1, "Motor winding burnt out")}])
_g4 = MP.ground_claim(_cm4, _vpg)
_e4 = MP.event_views(_cm4)[0][0]
_al4 = MP._claim_block(_e4, MP.event_views(_cm4)[0][1], {}, _g4, [])[1]
_s4 = _cm4.subjects[0].subject_id
_r = v_rec(_cm4, _g4, _e4, _al4, maps_affected_subject="true", subject_ids=[_s4], claim_ids=[_e4])
ok(_g4[_e4].supports and not _g4[_s4].supports and _r.answer == "true" and _r.maps_affected_subject == "uncertain",
   "V4 subject ungrounded + a GROUNDED event id cited -> relevance kept, subject mapping still open")
_cm5, _g5, _e5, _al5 = v_case([_S_OK, ("office furniture", "Computer server rack melted")])
_ss5 = [s.subject_id for s in _cm5.subjects]
_r = v_rec(_cm5, _g5, _e5, _al5, maps_affected_subject="true", subject_ids=_ss5, claim_ids=[_cm5.causes[0].cause_id])
ok(sum(_g5[x].supports for x in _ss5) == 1 and _r.maps_affected_subject == "uncertain" and _ss5[1] in (_r.reason or ""),
   "V5 two named subjects, one grounded one not -> never 'definitely maps both' (open, the ungrounded one named)")
_r = v_rec(_cm, _g, _e, _al, maps_affected_subject="true", subject_ids=["subject:invented"], claim_ids=[_c])
ok(_r.status == "rejected", "V6 an invented subject id -> rejected")
_r = v_rec(_cm, _g, _e, _al, maps_affected_subject="true", subject_ids=[_c], claim_ids=[_c])
ok(_r.status == "rejected", "V6 a cause id passed as a subject -> rejected")
_two_al = MP._claim_block("E1", [cm for ev, cm, _u in MP.event_views(two) if ev == "E1"][0], {},
                          MP.ground_claim(two, PAGES), [])[1]
_e2s = [s.subject_id for s in two.subjects if "E2" in (s.event_ids or [])]
_r = MP.validate_record({"id": "v1", "answer": "true", "maps_affected_subject": "true", "subject_ids": _e2s,
                         "claim_ids": [c.cause_id for c in two.causes if "E1" in (getattr(c, "event_ids", None) or [getattr(c, "event_id", None)])]},
                        {"id": "v1", "type": "insured_value"}, "E1", "9.1", 1, _two_al, MP.ground_claim(two, PAGES))
ok(_e2s and _r.status == "rejected", "V7 a subject of ANOTHER event -> rejected")
_r = v_rec(_cm, _g, _e, _al, maps_affected_subject="true", subject_ids=[], claim_ids=[_c])
ok(_r.maps_affected_subject == "uncertain" and _r.answer == "true" and _r.status == "downgraded",
   "V8 a definite subject answer naming NO subject (e.g. resting on an amount match) -> open; relevance kept")
_cm8 = claim()                               # carries a claimed amount (Rs 12,50,000)
_g8 = MP.ground_claim(_cm8, PAGES)
_e8 = MP.event_views(_cm8)[0][0]
_al8 = MP._claim_block(_e8, MP.event_views(_cm8)[0][1], {}, _g8, [])[1]
_amt = [v.value_id for v in _cm8.values if v.value_id]
_r = v_rec(_cm8, _g8, _e8, _al8, maps_affected_subject="true", subject_ids=_amt, claim_ids=[_cm8.causes[0].cause_id])
ok(_amt and _r.status == "rejected", "V8 a claim AMOUNT id passed as the subject -> rejected (an amount is never subject evidence)")
# derive: the operative value is never confirmed by an ungrounded subject, and never swapped
_d3 = D.derive(POLICY, _cm3)
_fk = Fake(default=lambda r, blk: {"answer": "true", "claim_ids": ids_of(blk, "causes")[:1],
                                   **({"maps_affected_subject": "true", "subject_ids": ids_of(blk, "subjects")}
                                      if r["type"] == "insured_value" else {})})
_res3 = MP.run(POLICY, _cm3, _vpg, _fk)[0]
_dm3 = D.derive(POLICY, _cm3, _res3)
ok(all(r.maps_affected_subject in (None, "uncertain") for r in _res3.records),
   "V9 end to end (the exact adversarial reply over a hallucinated subject): no definite subject mapping survives")
ok(_dm3.operative_value.vids == _d3.operative_value.vids and _dm3.operative_value.status == _d3.operative_value.status,
   "V9 derive never selects / swaps another Sum Insured because of it (%s %s)" % (_d3.operative_value.status, _d3.operative_value.vids))
if _d3.operative_value.status in ("resolved", "resolved_per_subject"):
    ok(_dm3.operative_value.derivation.confidence != "high"
       and "MAPPING_UNGROUNDED_SUPPORT" in _dm3.operative_value.derivation.reason_codes,
       "V10 the operative value rests on an unsupported subject mapping -> never HIGH (non-printable), "
       "MAPPING_UNGROUNDED_SUPPORT")
else:
    ok(_dm3.operative_value.status != "resolved", "V10 the operative value stays open (%s)" % _d3.operative_value.status)
_res1 = MP.run(POLICY, _cm, _vpg, _fk)[0]
ok(D.derive(POLICY, _cm, _res1).operative_value.derivation.confidence == D.derive(POLICY, _cm).operative_value.derivation.confidence,
   "V10 control: the same reply over a GROUNDED subject leaves the rules' confidence as it was")

# ═════════════════════════════════════════════════════════════════════════════
print("\nY  production integration (adapter.apply_v2 with an injected call; stored case, offline)")
import backend.rag.doc_repo as _DR  # noqa: E402

_DR.refresh_policy_relevance = _DR.rejudge_policy_relevance = _boom          # the v1 re-judge never runs under v2
def _y_current(p):
    """A stored repo every document of which this reader accepts as current (a native read of an older reader
    version is refused by build_conversion — covered in test_policy_extract A72 — never an input for Y)."""
    try:
        docs = (json.load(io.open(p, encoding="utf-8")).get("documents") or {}).values()
    except Exception:  # noqa: BLE001
        return False
    return all(EX.read_current(d or {}) for d in docs)


def _y_gated(p):
    """Y's precondition: the case's derivation HAS mapping-dependent conclusions (a failed mapping call must
    hold something back), else "held back on failure" has nothing to test."""
    from backend.rag.ingestion import session_upload_dir  # noqa: E402
    sid = os.path.splitext(os.path.basename(p))[0]
    r = json.load(io.open(p, encoding="utf-8"))
    t, up = r.get("doc_types") or {}, session_upload_dir(sid)

    def _down(*a):
        raise RuntimeError("provider down")
    r = dict(r, _v2_pages=AD.stored_pages(up, [n for n in t if n not in AD.claim_documents(r)]),
             _v2_claim_pages=AD.stored_pages(up, sorted(AD.claim_documents(r))), _v2_mapping_call=_down)
    try:
        o = AD.apply_v2(r, {}, {}, department="Engineering")
    except Exception:  # noqa: BLE001
        return False
    return any(f.reason_code == "MAPPING_INCOMPLETE" for f in o["derivation"].findings)


# a stored repo holding a native read of an OLDER reader (e.g. a real pilot's rebuilt state) is never Y's input
_yc = [p for p in stored if _y_current(p) and _y_gated(p)][:1]
if not _yc and stored:
    print("  SKIP  Y  no current stored case has a mapping-dependent conclusion — never counted as run")
if _yc and os.getenv("POLICY_MAPPING_CORPUS", "1") != "0":
    from backend.rag.ingestion import session_upload_dir  # noqa: E402
    _ysid = os.path.splitext(os.path.basename(_yc[0]))[0]
    _yrepo0 = json.load(io.open(_yc[0], encoding="utf-8"))
    _yt = _yrepo0.get("doc_types") or {}
    _yup = session_upload_dir(_ysid)
    _ypol = AD.stored_pages(_yup, [n for n in _yt if n not in AD.claim_documents(_yrepo0)])
    _ycl = AD.stored_pages(_yup, sorted(AD.claim_documents(_yrepo0)))

    def _yrun(call=None, repo=None):
        repo = repo if repo is not None else dict(copy.deepcopy(_yrepo0), _v2_pages=_ypol, _v2_claim_pages=_ycl)
        if call is not None:
            repo["_v2_mapping_call"] = call
        fields, prov = {}, {}
        return repo, AD.apply_v2(repo, fields, prov, department="Engineering"), fields

    _r0, _o0, _f0 = _yrun()
    ok("mapping_ids" not in json.dumps(_o0["derivation"].to_dict()) and "_policy_mapping" not in _r0,
       "Y  %s: no injected call (offline replay) -> the P6 rules alone, no mapping stored" % _ysid[:24])
    _fy = Fake()
    _r1, _o1, _f1 = _yrun(_fy)
    _n1 = len(_fy.calls)
    ok(_n1 >= 1 and isinstance(_r1.get("_policy_mapping"), dict) and _r1.get("_v2_mapping_dirty"),
       "Y  injected call: the mapping runs (%d call(s)), its result is kept on the repo for persistence" % _n1)
    ok("mapping_ids" in json.dumps(_o1["derivation"].to_dict()), "Y  derive read the validated mapping (mapping ids recorded)")
    ok(not any(re.search(r"\b\d{1,3}(,\d{2,3}){2,}\b", c[0] + c[1]) for c in _fy.calls),
       "Y  the real-case requests carry no grouped figure")
    ok(all(len(c[0]) + len(c[1]) < MP.BATCH_CHARS + 40000 for c in _fy.calls), "Y  each real-case request is bounded")
    _fields_again = {}
    AD.apply_v2(_r1, _fields_again, {}, department="Engineering")
    ok(len(_fy.calls) == _n1 and _fields_again == _f1, "Y  a second projection in the same run: NO second mapping call, same fields")
    _fz = Fake()
    _r2 = dict(copy.deepcopy(_yrepo0), _v2_pages=_ypol, _v2_claim_pages=_ycl, _policy_mapping=_r1["_policy_mapping"])
    _yrun(_fz, _r2)
    ok(len(_fz.calls) == 0 and not _r2.get("_v2_mapping_dirty"), "Y  next run, unchanged inputs: the persisted mapping is reused (zero calls)")
    _r3, _o3, _f3 = _yrun(Fake(fail=lambda n: True))
    ok(any(f.reason_code == "MAPPING_INCOMPLETE" for f in _o3["derivation"].findings),
       "Y  provider failure: v2 does not raise, mapping-dependent conclusions held back (never a v1 re-judge)")
    _r4, _o4, _f4 = _yrun(Fake(raw="garbage"))
    ok(any(f.reason_code == "MAPPING_INCOMPLETE" for f in _o4["derivation"].findings), "Y  malformed reply: fails closed")
    _prompt_docs = " ".join(c[1] for c in _fy.calls)
    ok(not any(n in _prompt_docs for n in _ypol), "Y  the claim block names no policy document")
    _gy = MP.ground_claim(_o1["claim"], _ycl)
    ok(all(s.document_id not in _ypol for g in _gy.values() for s in g.sources if s.source_type == "claim_document"),
       "Y  claim facts are grounded against the CLAIM documents' stored text only")
else:
    ok(True, "Y  (no stored case / POLICY_MAPPING_CORPUS=0) — SKIP, never counted as run")

# ═════════════════════════════════════════════════════════════════════════════
print("\nZ  isolation, no literal")
ok(not re.search(r"03986|03887|04118|03989|new india|icici|hdfc|tata aig|bajaj", src_map, re.I), "Z  no case / insurer literal in mapping.py")
ok("backend.rag" not in src_map, "Z  mapping.py imports no pipeline module")
import policy_isolation as PI  # noqa: E402

ok(not PI.violations() and not any("mapping" in names for names in PI.ALLOWED.values()),
   "Z  isolation clean: no module outside the engine names the mapping (%s)" % PI.violations())
_ad = io.open(os.path.join(_ROOT, "backend", "policy_engine", "adapter.py"), encoding="utf-8").read()
ok("from backend.policy_engine import mapping as MP" in _ad and "DV.derive(conv.policy, claim, policy_mapping(" in _ad,
   "Z  the adapter is the one engine caller of the mapping; derive receives the validated result")
_users = sorted(os.path.basename(p) for p in glob.glob(os.path.join(_ROOT, "backend", "**", "*.py"), recursive=True)
                if not p.endswith(os.path.join("policy_engine", "mapping.py"))
                and re.search(r"policy_engine\.mapping|import mapping as", io.open(p, encoding="utf-8").read()))
ok(_users == ["adapter.py"], "Z  mapping.py does not spread beyond the adapter (%s)" % _users)
ok(not re.search(r"^\s*(from|import)\s+backend\.policy_engine", pf, re.M) or "mapping" not in
   " ".join(re.findall(r"from backend\.policy_engine[^\n]*", pf)), "Z  the prefetch never names the mapping module")

_stale = {rel: re.findall(r"(?i)zero provider calls?|deterministic engine \(convert", io.open(os.path.join(_ROOT, rel), encoding="utf-8").read())
          for rel in ("backend/policy_engine/adapter.py", "backend/rag/repo_fill.py", "backend/rag/report_prefetch.py")}
_cl = io.open(os.path.join(_ROOT, "CLAUDE.md"), encoding="utf-8").read().split("### 5.12", 1)[1].split("\n## ", 1)[0]
_adoc = io.open(os.path.join(_ROOT, "backend/policy_engine/adapter.py"), encoding="utf-8").read()
ok(not any(_stale.values()) and "Zero provider calls there" not in _cl and "P9 mapping" in _cl
   and "ZERO provider\ncalls; apply_v2 additionally runs the P9 mapping" in _adoc,
   "Z  A71: no current v2 architecture text claims zero provider calls (P9 is the one injected classify call) %s"
   % {k: v for k, v in _stale.items() if v})

print("\n%d checks, %d failed" % tuple(CHECKS))
sys.exit(1 if CHECKS[1] else 0)
