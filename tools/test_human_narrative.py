"""tools/test_human_narrative.py -- the evidence-bound HUMAN surveyor narrative, offline.

Zero provider / network calls. Style never overrides evidence:
  H1 the observation guide reaches BOTH departments' prompts (3-7 / 8-10, never pad,
     never drop, findings not inventory, 2-3 line density, factual-subject openers,
     each section its own job)
  H2 repeated openers become subject-led (no fact lost, no evidential status moved)
  H3 micro-bullet inventory runs fold into one point, every fact kept
  H4 a sentence repeating an earlier section near word for word is dropped there
     (never a section's last sentence; never a surveyor note)
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from backend.rag import narrative_guard as NG          # noqa: E402
from backend.rag import repo_narrative as RN           # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


print("H1. The guide reaches the model")
for name, p in (("Engineering ILA", RN._p_ila_occurrence("F", "Solar")),
                ("Fire observations", RN._p_fire_observations("F", "Fire"))):
    ok("ordinarily 3 to 7" in p and "8 to 10" in p and "NEVER pad" in p and "NEVER drop" in p,
       "H1 %s: count guide, never pad, never drop" % name)
    ok("AFFECTED ITEMS" in p and "never a list of items" in p, "H1 %s: findings, not inventory" % name)
    ok("2-3 printed lines" in p, "H1 %s: density" % name)
    ok("FACTUAL SUBJECT" in p and "never from swapping" in p, "H1 %s: subject-led openers" % name)
    ok("EACH SECTION ITS OWN JOB" in p, "H1 %s: no retold loss story" % name)
ok("damaged items with their specifications and quantities" not in RN._p_fire_observations("F", "Fire"),
   "H1 the Fire observations prompt no longer asks for an item inventory")

print("\nH2. Openers")
items = ["We observed that the affected stock comprised pulses and flour in water-damaged condition.",
         "We observed that watermarks on the walls extended to about two feet.",
         "During our survey, we observed that the rear storerooms held packaged goods.",
         "We observed that no stock register was available at the premises.",
         "We observed D."]
v = RN.vary_openers(items)
starts = [x.split()[0].lower() for x in v]
ok(sum(1 for x in v if x.lower().startswith("we observed")) == 1, "H2 one 'We observed' left: %s" % v)
ok(v[1].startswith("Watermarks on the walls") and v[3].startswith("No stock register"),
   "H2 repeats open with their own subject")
ok(starts.count("further,") + starts.count("in") <= 1, "H2 connectives only where no clause separates")
ok(all(any(k.lower() in x.lower() for x in v) for k in ("pulses and flour", "two feet", "packaged goods",
                                          "no stock register", "D.")), "H2 no fact lost")
ok(RN.vary_openers(v) == RN.vary_openers(RN.vary_openers(v)), "H2 idempotent after one pass")

print("\nH3. Micro bullets")
micro = ["Glass door damaged.", "Wooden rack damaged.", "CCTV camera damaged.", "Long finding " * 6]
g = RN.group_micro_bullets(micro)
ok(len(g) == 2 and all(m.rstrip(".") in g[0] for m in micro[:3]), "H3 an inventory run is one point, facts kept")
b = RN._obs_bullets("- Glass door damaged.\n- Wooden rack damaged.\n- CCTV camera damaged.")
ok(b.count("•") == 1, "H3 the bullets the model writes go through the same backstop")

print("\nH4. Cross-section repetition")
f = {"cause_of_loss_brief": "flood",
     "fire_circumstances": "Flood water entered the shop and the three storerooms during the night of "
                           "the loss, affecting the stock of groceries kept there.",
     "fire_nature_extent": "Flood water entered the shop and the three storerooms during the night of "
                           "the loss, affecting the stock of groceries kept there. The stock was found "
                           "in water-damaged condition.",
     "fire_observations": "• Flood water entered the shop and the three storerooms during the night of "
                          "the loss, affecting the stock of groceries kept there."}
ev = NG.Evidence([("JIR", 1, "flood water entered the shop and three storerooms; stock of groceries "
                             "water-damaged condition")])
recs = NG.apply(f, {}, ev, ("fire_circumstances", "fire_nature_extent", "fire_observations"))
ok(f["fire_nature_extent"] == "The stock was found in water-damaged condition.",
   "H4 the repeated sentence goes from the later section: %r" % f["fire_nature_extent"])
ok(f["fire_observations"].startswith("• Flood water entered"), "H4 a section never loses its last sentence")
ok(f["fire_circumstances"].startswith("Flood water entered"), "H4 the first statement stays")
ok(NG.REPEAT_TAG not in str(f.get("_coverage_notes") or ""), "H4 a repeat is not a surveyor note")
ok(any(str(r.get("reason", "")).startswith(NG.REPEAT_TAG) for r in recs), "H4 the removal is recorded internally")

print("\nhuman narrative: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
