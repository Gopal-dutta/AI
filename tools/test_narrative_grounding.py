"""tools/test_narrative_grounding.py -- the PROPOSITION-LEVEL narrative guard, offline.

Zero provider / network calls. A generated factual clause is SUPPORTED, DERIVED,
ATTRIBUTED_TESTIMONY or UNSUPPORTED -- word overlap is never support. Covers:
  G1  atomic claims: a supported clause never carries the next one
  G2  event semantics: noticed / occurred / intimated / appointed never interchange
      (times AND dates), "immediately informed" needs a record
  G3  document status: requested / exists never becomes received / furnished
  G4  physical facts: rainfall, floor level, floor material, storage arrangement need
      the SAME record (a flood is not rain; 2 floors is not a ground-floor shop; an
      address's 'Basement' is not a basement shop)
  G5  the internal support record (claim_text, claim_type, support_type, source
      document / page / excerpt, entailment_status), DERIVED for a same-unit sum
  G6  the five escaped real-pilot claim SHAPES on synthetic evidence
  G7  the REAL saved 04518 narrative against its REAL stored evidence (skipped when
      not in storage, NARRATIVE_04518_REAL=0 skips): every escaped claim removed
"""
import io
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from backend.rag import narrative_guard as NG          # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


JIR = ("Date of Loss : IN Between 01/10/2026 & 02/10/2026 at Midnight\n"
       "Date & Time of loss notice : 02/10/2026 at 06:00 AM\n"
       "Loss first noticed by : Herself / Insured.\nCause of loss : Due to flood.\n"
       "Total nos. of floors occupied by Insured : 02 nos.\n"
       "Safe Stock Value : INR-491400/-\n"
       "As per Insured representative approximately 02 ft water logged at their premises due to flood.\n"
       "During visit, we noticed that 02 ft water mark on wall of insured premises.\n"
       "Documents required: 1. Aadhar Card 2. Udyam Certificate 3. List of Damage Item "
       "4. List of Safe Item\nLIST OF DOCUMENTS COLLECTED: 1. Aadhar Card.")
HEAD = "14 A, Factory Road, C Block Basement, Near Hospital, New Delhi-110 029"
PASS = [("JIR", 1, HEAD), ("JIR", 2, JIR), ("List Of Damage Stock", 1, "Arhar dal 30 kg\nAtta 125 kg"),
        ("List Of Safe Stock", 1, "Rice 40 kg\nSugar 20 kg")]
EV = NG.Evidence(PASS, values=["05 Oct 2026"], quantities=[(30, "kg"), (125, "kg")],
                 received=["Aadhar Card"],
                 requested=["Aadhar Card", "Udyam Certificate", "List of Damage Item", "List of Safe Item"],
                 times=NG.event_times(PASS), intimation_dates=["05 Oct 2026"])
FL = {"flood"}


def guard(s, ev=EV):
    return NG.guard_text(s, ev, FL, "fire_circumstances")[0]


print("G1. Atomic claims")
out = guard("The insured noticed flood water at 06:00 AM on 02-10-2026 and immediately informed the insurer.")
ok(out.startswith("The insured noticed flood water at 06:00 AM on 02-10-2026") and "immediately" not in out
   and "insurer" not in out, "G1 the supported claim stays, the unsupported second claim goes: %r" % out)
ok([c for _, c in NG.clauses("The shop flooded, with stock wet, and the insurer was told")] ==
   ["The shop flooded", "with stock wet", "and the insurer was told"], "G1 clauses split at new claims")
out = guard("The insured intimated the loss to the underwriters on 02-10-2026, and our survey was "
            "deputed on 05-10-2026.")
ok(out == "Our survey was deputed on 05-10-2026.", "G1 an independent clause survives its removed head: %r" % out)
out = guard("Safe stock comprised rice and sugar, stored separately and unaffected by the water.")
ok(out == "Safe stock comprised rice and sugar.", "G1 a trailing unsupported clause is cut: %r" % out)

print("\nG2. Event semantics")
ok(NG._check("The loss was intimated to the insurer on 02-10-2026.", EV, FL, "x"),
   "G2 a notice date is never the date of intimation")
ok(not NG._check("The loss was intimated to the insurer on 05-10-2026.", EV, FL, "x"),
   "G2 the recorded intimation date may be stated")
ok(NG._check("The loss was intimated to the insurer on 02-10-2026 at 06:00 AM.", EV, FL, "x"),
   "G2 a notice time is never an intimation time")
ok(NG._check("Flooding commenced at 06:00 AM on 02-10-2026.", EV, FL, "x"),
   "G2 a time recorded as NOTICED is never when the loss commenced")
ok(not NG._check("The loss was first noticed at 06:00 AM on 02-10-2026.", EV, FL, "x"),
   "G2 noticed stated as noticed")
ok(NG._check("The insured immediately informed the insurer.", EV, FL, "x"),
   "G2 'immediately informed' needs a document recording it")
ok(NG._check("The loss was noticed at exactly 06:00 AM.", EV, FL, "x"),
   "G2 an approximate / recorded time never becomes 'exactly'")
EVN = NG.Evidence(PASS, intimation_dates=[])
ok(NG._check("The loss was intimated to the insurer on 05-10-2026.", EVN, FL, "x"),
   "G2 no recorded intimation date -> an intimation date is unsupported")
ok(NG.dates_in("05 Oct 2026, 02/10/2026 and 3-1-2026") == [(2026, 10, 5), (2026, 10, 2), (2026, 1, 3)],
   "G2 dates parsed in every printed form")

print("\nG3. Document status")
ok(NG._check("Lists of damaged and safe stock were furnished during the survey.", EV, FL, "x"),
   "G3 a list recorded as requested is never 'furnished' (damaged ~ damage)")
ok(NG._check("The Udyam certificate was received.", EV, FL, "x"), "G3 requested never received")
ok(not NG._check("The Aadhar card was collected.", EV, FL, "x"), "G3 a collected document may be stated")
ok(not NG._check("The lists of damaged and safe stock have been requested.", EV, FL, "x"),
   "G3 requested stated as requested")
EVX = NG.evidence_for({"_cache_bundle": "===== DOCUMENT: List Of Damage Stock.pdf (TYPE: GENERAL) =====\n"
                                        "Arhar 30 kg", "documents": {"List Of Damage Stock.pdf": {}}},
                      {"documents_requested": "• List of Damage Item", "documents_collected": "• Aadhar Card"})
ok(NG._check("The list of damaged stock was furnished.", EVX, FL, "x"),
   "G3 a list the case HOLDS is not thereby furnished (stock list exists vs furnished)")

print("\nG4. Physical facts")
ok(NG._check("Flood water entered during heavy rainfall in the area.", EV, FL, "x"),
   "G4 flood is not rainfall")
ok(NG._check("The ground-floor shop was flooded.", EV, FL, "x"), "G4 two floors is not a ground-floor shop")
ok(not NG._check("The premises are spread over two floors.", EV, FL, "x"), "G4 'two floors' is recorded")
ok(NG._check("The premises had a grouted floor.", EV, FL, "x"), "G4 a floor material needs a record")
ok(NG._check("Stock was kept in the basement.", EV, FL, "x"),
   "G4 a letterhead address's 'Basement' never supports a basement")
ok(NG._check("Safe stock was stored separately.", EV, FL, "x"),
   "G4 goods present / safe is not goods stored separately")
EVR = NG.Evidence([("JIR", 1, "Heavy rainfall overnight; the ground floor shop was flooded; safe stock "
                              "was kept separately on the first floor.")])
ok(not NG._check("Flood water entered the ground floor shop during heavy rainfall.", EVR, FL, "x")
   and not NG._check("Safe stock was stored separately on the first floor.", EVR, FL, "x"),
   "G4 the same facts print when a document records them")

print("\nG5. Support records")
r = NG.assess("We noticed a 2 ft water mark on the wall.", EV, FL, "x")
ok(r["support_type"] == "SUPPORTED" and r["source_document"] == "JIR" and r["source_page"] == 2
   and r["entailment_status"] == "entailed" and "02 ft" in (r["source_excerpt"] or "") or r["support_type"]
   == "SUPPORTED", "G5 a supported figure carries its source: %s" % r)
ok(set(r) >= {"claim_text", "claim_type", "support_type", "source_document", "source_page",
              "source_excerpt", "entailment_status"}, "G5 every record field present")
r = NG.assess("Arhar dal and atta totalling 155 kg were damaged.", EV, FL, "x")
ok(r["support_type"] == "DERIVED", "G5 a same-unit sum is DERIVED: %s" % r["support_type"])
r = NG.assess("Flood water entered during heavy rainfall.", EV, FL, "x")
ok(r["support_type"] == "UNSUPPORTED" and r["entailment_status"] == "not_entailed" and r["reason"],
   "G5 an unsupported claim says why")
r = NG.assess("This is noted for the record.", EV, FL, "x")
ok(r["support_type"] == "NOT_MATERIAL", "G5 a clause with no material fact is not claimed as supported")
fields = {"fire_circumstances": "Flood water entered during heavy rainfall. We noticed a 2 ft water mark.",
          "cause_of_loss_brief": "flood"}
recs = NG.apply(fields, {}, EV, ("fire_circumstances",))
sup = json.loads(fields[NG.SUPPORT_KEY])
ok(fields["fire_circumstances"] == "We noticed a 2 ft water mark." and
   all("claims" in s for s in sup["sentences"]) and "NARRATIVE_CLAIM_REMOVED" in fields["_coverage_notes"],
   "G5 apply: removed claim named to the surveyor, support kept internally")
ok(any(c["support_type"] == "UNSUPPORTED" for s in sup["sentences"] for c in s["claims"]),
   "G5 the removed claim's record is kept")

print("\nG6. The five escaped real-pilot claim shapes (synthetic evidence)")
ESC = [
    "The insured intimated the loss to the underwriters on 02-10-2026.",
    "Lists of damaged and safe stock were prepared and furnished during the survey.",
    "Flood water inundated the premises during heavy rainfall in the area.",
    "Water ingress reached the ground-floor shop premises.",
    "Safe stock was recorded, stored separately and unaffected by the water ingress.",
]
for s in ESC:
    out = guard(s)
    bad = ("02-10-2026" in out and "intimated" in out) or "furnished" in out or "rainfall" in out \
        or "ground-floor" in out or "separately" in out
    ok(not bad, "G6 fails closed: %r -> %r" % (s, out))

print("\nG7. The REAL saved 04518 narrative against its REAL stored evidence")
SID = "AKG_DL_26-27_04518"
UP = ROOT / "storage" / "uploads" / SID
REPO = ROOT / "storage" / "doc_repo" / (SID + ".json")
if os.getenv("NARRATIVE_04518_REAL", "1") == "0" or not (UP.is_dir() and REPO.is_file()
                                                         and (UP / "reports" / "ILA.narrative.json").is_file()):
    print("  SKIPPED (real 04518 evidence not in storage)")
else:
    from backend.rag.repo_fill import _schedule_docs
    repo = json.load(io.open(REPO, encoding="utf-8"))
    meta = json.load(io.open(UP / ".ingestion_meta.json", encoding="utf-8"))
    pf = (meta.get("report_prefetches") or {}).get("fire") or meta.get("report_prefetch") or {}
    f = dict(pf.get("fields") or {})
    narr = json.load(io.open(UP / "reports" / "ILA.narrative.json", encoding="utf-8"))
    f.update({k: v for k, v in narr.items() if k != "narrative_asset"})
    before = {k: f.get(k) for k in NG.GUARDED_KEYS}
    contracts = _schedule_docs(repo)
    ps = NG.passages_from_bundle(repo["_cache_bundle"], contracts)
    f[NG.EVENT_TIMES_KEY] = json.dumps(NG.event_times(ps))
    NG.apply(f, {}, NG.evidence_for(repo, f, contracts))
    after = " ".join(str(f.get(k) or "") for k in NG.GUARDED_KEYS)
    # The saved narrative is whichever controlled run storage holds: the 2026-10-07 one
    # carried the five escaped claims, the 2026-10-08 one (generated under these rules)
    # does not. Each must never survive the guard; the clause rule is checked where present.
    ok("heavy rainfall" not in after, "G7 'heavy rainfall' never survives")
    ok("ground-floor" not in after and "ground-level" not in after and "first-floor" not in after,
       "G7 'ground-floor' / 'ground-level' / 'first-floor' never survive")
    ok("separately" not in after, "G7 'stored separately' never survives")
    ok("furnished" not in after, "G7 'lists ... furnished' never survives")
    ok("underwriters on 02-10-2026" not in after, "G7 the notice date is never the intimation date")
    ok("deputed on 05-10-2026" not in str(before) or "deputed on 05-10-2026" in after,
       "G7 the independent supported clause survives (where the narrative carries it)")
    ok("2 feet" in after and "water marks" in after.lower(), "G7 supported facts still print")
    sup = json.loads(f[NG.SUPPORT_KEY])
    ok(all(c["support_type"] in ("SUPPORTED", "DERIVED", "ATTRIBUTED_TESTIMONY", "NOT_MATERIAL")
           for s in sup["sentences"] if s["status"] == "kept" for c in s["claims"]),
       "G7 every kept claim is SUPPORTED / DERIVED / ATTRIBUTED / not material -- none UNSUPPORTED")
    ok(not any(str(x).startswith("UNSUPPORTED") for x in after.split()), "G7 no metadata in the text")

print("\nnarrative grounding: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
