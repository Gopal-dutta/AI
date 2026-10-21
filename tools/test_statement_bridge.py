"""tools/test_statement_bridge.py -- the VERIFIED STATEMENT FACT BRIDGE, offline.

Zero provider / network calls. Inside Quote / Unquote: the complete verified
statement (statement_fidelity / compose_fire_ila, unchanged). Outside it: a
statement fact may support a report clause ONLY when the statement is verified
(fidelity PASS or surveyor-confirmed), the clause keeps it ATTRIBUTED, and the
SEMANTIC LOCK holds (event, time, approximation, negation, kind of knowledge).
  S1 structured statement facts (only what the statement states)
  S2 the 2A example: allowed attributed form kept; commenced / we observed /
     exactly / approximation dropped removed
  S3 knowledge type, negation, uncertainty locked
  S4 unverified statement supports nothing; a surveyor-confirmed one does
  S5 unattributed use of a statement-only fact is removed
  S6 no verbatim copy of a statement sentence outside the quote
  S7 the quotation itself is never touched by the guard; prompts carry the rule
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from backend.rag import narrative_guard as NG          # noqa: E402
from backend.rag import statement_fidelity as SF       # noqa: E402
from backend.rag import repo_narrative as RN           # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


STMT = ("On 14-07-2026 at about 6:00 AM I noticed flood water inside the shop. "
        "I was informed by my neighbour at around 5:30 AM that water had entered the lane. "
        "I did not see anyone near the shutter at 2:00 AM. "
        "The water stood about 3 feet high in the shop. "
        "I believe the water came from the drain behind the shop.")
DOCS = [("Joint Inspection Report", 1, "Cause of loss : Due to flood.\nWe noticed water mark on wall.")]
REC = {"source_document": "Insured Statement", "source_language": "English",
       "transcription_original": STMT, "translation_english": STMT,
       "fidelity": {"status": SF.VERIFIED}}
FL = {"flood"}


def ev_for(record, prov=None, eyewitness=STMT):
    f = {"fire_statement": json.dumps(record), "fire_eyewitness": eyewitness}
    return NG.Evidence(DOCS, testimony=SF.verified_statement(f, prov),
                       statement_text=eyewitness)


EV = ev_for(REC)


def kept(s, ev=EV):
    return NG.guard_text(s, ev, FL, "fire_circumstances")[0] == s


print("S1. Structured statement facts")
F = SF.statement_facts(STMT, "insured")
f0 = F[0]
ok(f0["actor"] == "insured" and f0["knowledge_type"] == "saw" and f0["time"] == ["6:00 AM"]
   and f0["date"] == ["14-07-2026"] and f0["uncertainty"] == "approximate" and "negation" not in f0
   and f0["location"].lower() == "inside the shop", "S1 sentence 1: actor / saw / time / date / approx / place")
ok(F[1]["knowledge_type"] == "was_informed", "S1 sentence 2: was informed (reported knowledge)")
ok(F[2].get("negation") is True, "S1 sentence 3: negation kept")
ok(F[3]["quantity"] == ["3 feet"] and F[3]["uncertainty"] == "approximate", "S1 quantity + approximation")
ok(F[4]["knowledge_type"] == "believed", "S1 belief is belief")
ok(all(STMT[f["source_span"][0]:f["source_span"][1]].strip() == f["text"] for f in F), "S1 source spans exact")
ok("quantity" not in f0 and "negation" not in F[1], "S1 an absent property is never filled")

print("\nS2. The 2A example")
ok(kept("The insured stated that at about 6:00 AM she noticed flood water inside the shop."),
   "S2 attributed, approximation and event kept -> printed")
r = NG.assess("The insured stated that at about 6:00 AM she noticed flood water inside the shop.", EV, FL, "x")
ok(r["support_type"] == "ATTRIBUTED_TESTIMONY", "S2 support type ATTRIBUTED_TESTIMONY (%s)" % r["support_type"])
ok(not kept("Flooding commenced at 6:00 AM."), "S2 'Flooding commenced at 6:00 AM' removed")
ok(not kept("We observed flood water entering at 6:00 AM."), "S2 'We observed ... at 6:00 AM' removed")
ok(not kept("The insured stated that the flood occurred at exactly 6:00 AM."), "S2 'exactly 6:00' removed")
ok(not kept("The insured stated that she noticed flood water at 6:00 AM."), "S2 'about' dropped -> removed")
ok(not kept("The insured stated that the flooding commenced at about 6:00 AM."),
   "S2 noticed never becomes commenced, even attributed")

print("\nS3. Knowledge, negation, uncertainty locked")
ok(kept("According to the insured, she was informed by a neighbour at around 5:30 AM that water had "
        "entered the lane."), "S3 reported knowledge kept as reported")
ok(not kept("According to the insured, she saw water entering the lane at around 5:30 AM."),
   "S3 'I was informed' never becomes 'she saw'")
ok(kept("The insured stated that she did not see anyone near the shutter at 2:00 AM."), "S3 negation kept")
ok(not kept("The insured stated that she saw someone near the shutter at 2:00 AM."), "S3 negation flipped -> removed")
ok(kept("The insured stated that the water stood about 3 feet high in the shop."), "S3 approximate quantity kept")
ok(not kept("The insured stated that the water stood 3 feet high in the shop."), "S3 approximation lost -> removed")

print("\nS4. What the statement may support outside the quote")
# 2026-10-14 (statement contract fire-stmt-2, spec section 6): other sections MAY
# carry ATTRIBUTED summaries of the statement on record while its translation
# awaits review -- attributed testimony is never our observation, never more than
# it says, and translation review never makes the account true. What supports
# NOTHING: a statement known to be incomplete, and one a surveyor removed. (Under
# the earlier contract an unreviewed statement supported nothing at all.)
# 2026-10-15: "complete" means COMPLETENESS ESTABLISHED -- a record whose source
# coverage was never accounted for (UNACCOUNTED) supports nothing either.
unv = dict(REC, fidelity={"status": SF.REQUIRES}, completeness=SF.COMPLETE)
EVU = ev_for(unv)
una = dict(REC, fidelity={"status": SF.REQUIRES})
ok(not kept("The insured stated that at about 6:00 AM she noticed flood water inside the shop.", ev_for(una))
   and SF.verified_statement({"fire_statement": json.dumps(una), "fire_eyewitness": STMT}) == [],
   "S4 an UNACCOUNTED statement awaiting review supports nothing outside the quote")
ok(kept("The insured stated that at about 6:00 AM she noticed flood water inside the shop.", EVU),
   "S4 a statement awaiting review supports an ATTRIBUTED clause")
ok(not kept("At about 6:00 AM flood water was noticed inside the shop by the insured on 14-07-2026.", EVU)
   and not kept("We observed flood water inside the shop at about 6:00 AM.", EVU),
   "S4 ... never an unattributed one, never our own observation")
ok(not kept("The insured stated that the flooding commenced at about 6:00 AM.", EVU),
   "S4 ... and the semantic lock holds for a draft as for a verified statement")
inc = dict(unv, completeness=SF.INCOMPLETE, missing_pages=[2])
ok(not kept("The insured stated that at about 6:00 AM she noticed flood water inside the shop.", ev_for(inc)),
   "S4 an INCOMPLETE statement awaiting review supports nothing outside the quote")
ok(SF.verified_statement({"fire_statement": json.dumps(inc), "fire_eyewitness": STMT}) == [],
   "S4 verified_statement empty for an incomplete statement awaiting review")
ok(SF.verified_statement({"fire_statement": json.dumps(unv), "fire_eyewitness": ""},
                         {"fire_eyewitness": {"source": "manual"}}) == [],
   "S4 verified_statement empty once the surveyor emptied the statement")
ok(len(SF.verified_statement({"fire_statement": json.dumps(unv), "fire_eyewitness": STMT})) == 1,
   "S4 a complete statement awaiting review is attributable testimony (one record)")

print("\nS5. Attribution required")
ok(not kept("At about 6:00 AM flood water was noticed inside the shop by the insured on 14-07-2026."),
   "S5 a statement-only time / date stated without attribution is removed")
ok(not kept("The water stood about 3 feet high in the shop."), "S5 statement-only quantity unattributed removed")

print("\nS6. No verbatim copy outside the quote")
out, recs = NG.guard_text("The insured reported the loss. On 14-07-2026 at about 6:00 AM I noticed flood "
                          "water inside the shop.", EV, FL, "fire_observations")
ok("I noticed flood water" not in out and any("VERBATIM" in str(r.get("reason")) for r in recs),
   "S6 a statement sentence copied outside the quote is removed: %r" % out)

print("\nS7. The quotation and the prompts")
fields = {"fire_eyewitness": STMT, "fire_statement": json.dumps(REC), "cause_of_loss_brief": "flood",
          "fire_circumstances": "Flooding commenced at 6:00 AM. The insured stated that at about 6:00 AM she "
                                "noticed flood water inside the shop."}
NG.apply(fields, {}, NG.evidence_for({"_cache_bundle": ""}, fields), NG.GUARDED_KEYS)
ok(fields["fire_eyewitness"] == STMT, "S7 the complete quotation is never shortened by the guard")
ok(fields["fire_circumstances"] == "The insured stated that at about 6:00 AM she noticed flood water inside the shop.",
   "S7 apply: the attributed fact stays, the relabelled one goes")
sup = json.loads(fields[NG.SUPPORT_KEY])
ok(any(c["support_type"] == "ATTRIBUTED_TESTIMONY" for s in sup["sentences"] for c in s.get("claims", [])),
   "S7 the support record names ATTRIBUTED_TESTIMONY")
rule = RN._FIRE_EVIDENCE_RULE
# fire-stmt-2: the prompts read the STATEMENT(S) ON RECORD (never the model's own
# reading of the OCR text) and keep every use attributed; the verification state
# is the report's to label, not the prompt's to withhold (spec section 6)
ok("STATEMENT FACTS" in rule and "STATEMENT(S) ON RECORD" in rule and "ATTRIBUTED" in rule
   and "never turn it into our own observation" in rule
   and "word for word" in rule and "REPORTED cause" in rule
   and "Never attribute a statement fact to another document" in rule,
   "S7 the Fire prompts carry the attribution / lock / no-copy / section rules")

print("\nstatement bridge: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
