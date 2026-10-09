"""tools/test_party_resolution.py -- insured / insurer / address by CONTRACTUAL
relationship (backend/rag/party_resolver.py), offline, zero provider / network calls.
  P1 single insured, abbreviated personal name, same company in two spellings
  P2 API vs policy schedule naming a materially different insured -> INSURED_IDENTITY_CONFLICT
  P3 a risk location is never the insured's correspondence address
  P4 insurer: one address; issuing beside registered (issuing wins); two issuing
     offices that differ -> INSURER_ADDRESS_CONFLICT (address left for the surveyor)
  P5 a related policy's insurer never reaches the primary header
  P6 idempotent; the writer owns its notes; candidates are surveyor-only
  P7 the REAL stored 04518 evidence (skipped when absent): the policy's registered
     office is not the policy-handling office; the claims team's office is chosen
"""
import io
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from backend.rag import party_resolver as PR            # noqa: E402
from backend.rag.report_text import split_party              # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def repo(*docs):
    """docs: (name, doc_type, fields, text, is_schedule)"""
    r = {"documents": {}}
    for name, dt, f, _t, sched in docs:
        r["documents"][name] = {"doc_type": dt, "fields": f,
                                **({"policy_route": {"read": True, "role": "schedule"}} if sched else {})}
    return r


def texts(*docs):
    return {name: t for name, _dt, _f, t, _s in docs}


def run(docs, fields, api):
    r = repo(*docs)
    # the schedule gate: the document typed POLICY is read as the schedule
    for name, dt, *_ in docs:
        if dt == "POLICY":
            r["documents"][name]["fields"].setdefault("policy_no", fields.get("policy_no", ""))
    f, p = dict(fields), {}
    dec = PR.apply(f, p, r, api, texts(*docs))
    return f, dec


POL = "QZ/PL/0001/2026"
SCHED = ("Policy Schedule.pdf", "POLICY",
         {"insured": "QZ Textiles Private Limited\nPlot 4, Qz Estate, Qzpur 400001",
          "insurer": "Qz General Insurance Co. Ltd.\nQz House, Qz Road, Qzpur 400002",
          "policy_no": POL},
         "Registered Office: Qz House, Qz Road, Qzpur 400002\nInsured: QZ Textiles Private Limited\n"
         "Mailing address: Plot 4, Qz Estate, Qzpur 400001", True)
MAIL = ("Claim mail.pdf", "INTIMATION",
        {"insurer": "Qz General Insurance Co. Ltd.\n5th Floor, Qz Tower, Qzabad 110011", "policy_no": POL},
        "Regards, Commercial Claims Team\nQz General Insurance Co. Ltd.\n5th Floor, Qz Tower, Qzabad 110011",
        False)
BASE = {"policy_no": POL, "insured": "M/s. QZ Textiles Pvt. Ltd.\nPlot 4, Qz Estate, Qzpur 400001",
        "insurer": "Qz General Insurance Co. Ltd.\nQz House, Qz Road, Qzpur 400002"}
API = {"insured": "QZ Textiles Pvt. Ltd.", "insurer": "Qz General Insurance Co. Ltd."}

print("P1. Insured identity")
f, dec = run([SCHED], BASE, API)
ok(not dec["notes"], "P1 one insured, one policy: nothing to report")
ok(PR.same_name("QZ Textiles Pvt. Ltd.", "M/s QZ Textiles Private Limited"), "P1 same company, two spellings")
ok(PR.same_name("Sudha Devi", "SUDHA DEVI") and PR.same_name("Qavi Zumar", "Smt. Qavi Zumar Qingh"),
   "P1 an abbreviated personal name is the same person (completion stays extend_person_name's)")

print("\nP2. Material mismatch")
f, dec = run([SCHED], BASE, dict(API, insured="Qz Steel Rolling Mills Ltd."))
ok(any(n.startswith(PR.INSURED_CONFLICT) and "Qz Steel" in n and "QZ Textiles" in n for n in dec["notes"])
   and PR.INSURED_CONFLICT in f["_fact_conflicts"], "P2 INSURED_IDENTITY_CONFLICT names both values")

print("\nP3. Risk location is not the insured's address")
RISK = ("Policy Schedule.pdf", "POLICY",
        {"insured": "QZ Textiles Private Limited\nGodown 9, Qz Market, Qzganj 221001", "policy_no": POL},
        "Insured: QZ Textiles Private Limited\nRisk Location: Godown 9, Qz Market, Qzganj 221001", True)
f, dec = run([RISK], dict(BASE, insured="M/s. QZ Textiles Pvt. Ltd.\nGodown 9, Qz Market, Qzganj 221001"),
             {"insured": "QZ Textiles Pvt. Ltd."})
ok(dec["insured_address"] == "" and f["insured"].strip() == "M/s. QZ Textiles Pvt. Ltd.",
   "P3 an address printed only as the RISK LOCATION is not the insured's address")
f, dec = run([SCHED], BASE, API)
ok(dec["insured_address"] is None and "Plot 4" in f["insured"], "P3 a correspondence address stays")
f, dec = run([RISK], dict(BASE, insured="M/s. QZ Textiles Pvt. Ltd.\nGodown 9, Qz Market, Qzganj 221001"),
             {"insured": "QZ Textiles Pvt. Ltd.\nGodown 9, Qz Market, Qzganj 221001"})
ok(dec["insured_address"] is None, "P3 the case record's own address is never cleared")

print("\nP4. Insurer office")
ONE = ("Policy Schedule.pdf", "POLICY", dict(SCHED[2]), "Qz House, Qz Road, Qzpur 400002", True)
f, dec = run([ONE], BASE, API)
ok("Qz House" in f["insurer"], "P4 one address: it prints")
f, dec = run([SCHED, MAIL], BASE, API)
ok(dec["insurer_address"].startswith("5th Floor, Qz Tower") and "Qz Tower" in f["insurer"]
   and "Qz House" not in f["insurer"], "P4 the issuing / servicing office wins over the registered office")
MAIL2 = ("Survey appointment.pdf", "INTIMATION",
         {"insurer": "Qz General Insurance Co. Ltd.\nDivisional Office 3, Qz Chowk, Qznagar 560001",
          "policy_no": POL}, "Divisional Office 3, Qz Chowk, Qznagar 560001", False)
MAIL2 = (MAIL2[0], MAIL2[1], MAIL2[2], "Policy issuing office: Divisional Office 3, Qz Chowk, Qznagar 560001",
         False)
f, dec = run([SCHED, MAIL, MAIL2], BASE, API)
ok(dec["insurer_address"] == "" and f["insurer"].strip() == "Qz General Insurance Co. Ltd."
   and any(n.startswith(PR.INSURER_ADDR_CONFLICT) and "Qz Tower" in n and "Qz Chowk" in n
           for n in dec["notes"]), "P4 two policy-handling offices -> INSURER_ADDRESS_CONFLICT, none guessed")
f, dec = run([SCHED, MAIL], BASE, dict(API, insurer="Qz General Insurance Co. Ltd.\nQz Point, Qzpur 400005"))
ok(dec["insurer_address"] is None, "P4 the case record's own insurer address stands (5.10)")

print("\nP5. Related policy")
REL = ("Other policy.pdf", "POLICY",
       {"insurer": "Zq Assurance Ltd.\nZq Bhawan, Zqpur 700001", "insured": "QZ Textiles Pvt Ltd",
        "policy_no": "ZQ/OTHER/77"}, "Policy Issuing Office: Zq Bhawan, Zqpur 700001", False)
f, dec = run([SCHED, MAIL, REL], BASE, API)
cands = json.loads(f[PR.CANDIDATES_KEY])
ok(any(c["relationship"] == "related_policy" and c["source_document"] == "Other policy.pdf" for c in cands)
   and "Zq" not in f["insurer"] and dec["insurer_address"].startswith("5th Floor"),
   "P5 the related policy's insurer / office never reaches the primary header")

print("\nP6. Idempotent, notes owned, surveyor-only")
f1, _ = run([SCHED, MAIL, MAIL2], BASE, API)
r2 = repo(SCHED, MAIL, MAIL2)
for name, dt, *_ in (SCHED, MAIL, MAIL2):
    if dt == "POLICY":
        r2["documents"][name]["fields"].setdefault("policy_no", POL)
f2 = dict(f1)
PR.apply(f2, {}, r2, API, texts(SCHED, MAIL, MAIL2))
ok(f2["_fact_conflicts"].count(PR.INSURER_ADDR_CONFLICT) == 1, "P6 a rerun replaces its own note")
ok(all(set(c) >= {"party_role", "legal_name", "address", "address_type", "source_document",
                  "source_page", "policy_no", "claim_no", "document_role", "confidence", "relationship"}
           for c in json.loads(f2[PR.CANDIDATES_KEY])), "P6 every candidate carries the full model")

print("\nP7. The real stored 04518 evidence")
SID = "AKG_DL_26-27_04518"
UP, RP_ = ROOT / "storage" / "uploads" / SID, ROOT / "storage" / "doc_repo" / (SID + ".json")
if os.getenv("PARTY_04518_REAL", "1") == "0" or not (UP.is_dir() and RP_.is_file()):
    print("  SKIPPED (real 04518 evidence not in storage)")
else:
    import socket
    socket.socket.connect = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("network"))
    from backend.rag import report_prefetch as RPF
    rr = json.load(io.open(RP_, encoding="utf-8"))
    meta = json.load(io.open(UP / ".ingestion_meta.json", encoding="utf-8"))
    pf = (meta.get("report_prefetches") or {}).get("fire") or meta.get("report_prefetch") or {}
    ff = dict(pf["fields"])
    api = json.load(io.open(UP / "_api_fields.json", encoding="utf-8")).get("mapped_fields") or {}
    dt = {}
    for fn, _pn, tx in RPF._get_all_pages(SID):              # the OCR cache only
        dt[fn] = dt.get(fn, "") + "\n" + str(tx or "")
    dec = PR.apply(ff, {}, rr, api, dt)
    cands = json.loads(ff[PR.CANDIDATES_KEY])
    reg = [c for c in cands if c["party_role"] == "insurer" and c["address_type"] == "registered"]
    ok(reg and all(c["relationship"] == "primary_schedule" for c in reg),
       "P7 the policy's own insurer address is labelled a registered office")
    # decided now, or already held from the 10-08 controlled run ("the same place stays")
    ok("Patna" in str(dec["insurer_address"] or split_party(ff["insurer"])[1]) and "Pune" not in ff["insurer"]
       and ff["insurer"].startswith("M/s. Bajaj General Insurance Limited") is not None,
       "P7 the claims team's policy-handling office is the insurer's address: %r"
       % ff["insurer"].replace("\n", ", "))
    ok(not any(n.startswith(PR.INSURED_CONFLICT) for n in dec["notes"]), "P7 one insured, no identity conflict")

print("\nP8. Real-corpus shapes (synthetic)")
LBL = ("Mail.pdf", "INTIMATION", {"insurer": "Qz Assurance Co. Ltd.\nRegistered Office: Qz Bhavan, Qz Road, "
                                              "Qzbay 400001", "policy_no": POL}, "", False)
SCH1 = ("Policy Schedule.pdf", "POLICY", {"insurer": "Qz Assurance Co. Ltd.\nCDU 311, Qz Centre, Qzla 110020",
                                          "policy_no": POL}, "Qz Assurance Co. Ltd. CDU 311, Qz Centre", True)
f, dec = run([SCH1, LBL], dict(BASE, insurer="Qz Assurance Co. Ltd.\nCDU 311, Qz Centre, Qzla 110020"),
             {"insurer": "Qz Assurance Co. Ltd."})
ok(not dec["notes"] and "CDU 311" in f["insurer"],
   "P8 a label printed INSIDE the address ('Registered Office: ...') is read: no false conflict")
FULL = "9th Floor, A&B Wing, Qz Building, Qz Road, Qzbay - 400099"
SHORT = ("Policy Schedule.pdf", "POLICY", {"insurer": "Qz Gen Ins Ltd\nA&B Wing, Qz Building,Qz Road,Qzbay,400099",
                                           "policy_no": POL}, "", True)
f, dec = run([SHORT], dict(BASE, insurer="Qz Gen Ins Ltd\n" + FULL), {"insurer": "Qz Gen Ins Ltd"})
ok(dec["insurer_address"] is None and FULL in f["insurer"], "P8 the same place already held is never degraded")
GLUED = ("Policy Schedule.pdf", "POLICY", {"insurer": "Qzriental Insurance Co Ltd\nQzriental Insurance Company "
                                           "CBO 1 Qzdun Jeevan Building 248001", "policy_no": POL}, "", True)
f, dec = run([GLUED], dict(BASE, insurer="Qzriental Insurance Co Ltd"), {"insurer": "Qzriental Insurance Co Ltd"})
ok(str(dec["insurer_address"]).startswith("CBO 1 Qzdun"), "P8 the insurer's own name is not part of its address: %r"
   % dec["insurer_address"])

print("\nP9. Every stored case (offline sweep, both departments)")
import glob                                               # noqa: E402
n = 0
for rp in sorted(glob.glob(str(ROOT / "storage" / "doc_repo" / "*.json"))):
    sid = Path(rp).stem
    up = ROOT / "storage" / "uploads" / sid
    try:
        meta = json.load(io.open(up / ".ingestion_meta.json", encoding="utf-8"))
        rr = json.load(io.open(rp, encoding="utf-8"))
    except Exception:
        continue
    try:
        api = json.load(io.open(up / "_api_fields.json", encoding="utf-8")).get("mapped_fields") or {}
    except Exception:
        api = {}
    slots = dict(meta.get("report_prefetches") or {})
    if meta.get("report_prefetch"):
        slots["default"] = meta["report_prefetch"]
    for dep, pf in slots.items():
        if not (pf or {}).get("fields"):
            continue
        n += 1
        ff = dict(pf["fields"])
        before = split_addr = ff.get("insurer") or ""
        dec = PR.apply(ff, {}, rr, api)
        cands = json.loads(ff[PR.CANDIDATES_KEY])
        rel = [c["address"] for c in cands if c["relationship"] == "related_policy" and c["address"]]
        after = ff.get("insurer") or ""
        ok(not any(a and a.split("\n")[0] in after for a in rel),
           "P9 %s/%s no related-policy office in the header" % (sid, dep))
        from backend.rag.report_text import split_party
        ba, aa = split_party(before)[1], split_party(after)[1]
        ok(not (ba and aa and PR.same_address(ba, aa) and len(aa) < len(ba)),
           "P9 %s/%s a held address is never shortened to the same place" % (sid, dep))
print("  %d stored prefetch slots swept" % n)

print("\nparty resolution: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
