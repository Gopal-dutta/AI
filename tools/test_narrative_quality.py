"""Human surveyor writing contract, offline quality and retention oracles."""
import copy
import json
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")
from backend.rag import narrative_quality as Q, repo_narrative as RN, narrative_guard as NG

CHECKS, FAILS = 0, []
def ok(condition, name):
    global CHECKS
    CHECKS += 1
    print(("ok " if condition else "FAIL ") + name)
    if not condition:
        FAILS.append(name)

def codes(fields):
    return {f["code"] for f in Q.validate(fields)["findings"]}

# Inventory is declared before prose. Technical/table values are distinct from
# narrative claims; a pending statement omission has an explicit safety reason.
FIXTURES = [
    ("flood", [("entry", "incident_in_brief", ["flood water", "shop", "03-06-2026"]),
               ("marks", "our_observations", ["approximately 2 feet", "walls"]),
               ("stock", "affected_items", ["Rice", "60 bags"])],
     {"incident_in_brief": "Flood water entered the shop on 03-06-2026.",
      "our_observations": "During the joint inspection, water marks up to approximately 2 feet were observed on the walls.",
      "affected_items": "Rice — 60 bags"}),
    ("fire", [("fire", "incident_in_brief", ["fire brigade", "21:30"]),
              ("damage", "nature_extent_of_damage", ["charred", "electrical panel"])],
     {"incident_in_brief": "The fire brigade attended the premises at 21:30.",
      "nature_extent_of_damage": "The electrical panel was found charred."}),
    ("burglary", [("entry", "incident_in_brief", ["forced entry", "rear door"]),
                  ("missing", "affected_items", ["Copper cable", "120 metres"])],
     {"incident_in_brief": "The police record reported forced entry through the rear door.",
      "affected_items": "Copper cable — 120 metres"}),
    ("machinery", [("fault", "cause_of_loss", ["winding-to-ground fault"]),
                   ("test", "our_observations", ["insulation resistance", "0.5 Mohm"]),
                   ("id", "affected_items", ["Transformer", "TX-007", "500 kVA"])],
     {"cause_of_loss": "The OEM confirmed a winding-to-ground fault.",
      "our_observations": "The insulation resistance was measured at 0.5 Mohm.",
      "affected_items": "Transformer — TX-007 — 500 kVA"}),
    ("wind", [("bearing", "nature_extent_of_damage", ["main bearing", "generator"]),
              ("oem", "our_observations", ["OEM", "repairable"]),
              ("scada", "our_observations", ["SCADA", "14:15"])],
     {"nature_extent_of_damage": "The main bearing of the generator was found damaged.",
      "our_observations": "The OEM confirmed that the bearing was repairable. The SCADA record showed a shutdown at 14:15."}),
    ("solar", [("module", "nature_extent_of_damage", ["IGBT", "Inverter-2", "flashover"]),
               ("rating", "affected_items", ["INV/26/007", "250 kW"])],
     {"nature_extent_of_damage": "The IGBT module in Inverter-2 was found damaged due to flashover.",
      "affected_items": "INV/26/007 — 250 kW"}),
    ("cargo", [("account", "incident_in_brief", ["driver", "overturned", "curve"]),
               ("quantity", "affected_items", ["Crates", "18 units"])],
     {"incident_in_brief": "As informed by the driver, the vehicle overturned while negotiating the curve.",
      "affected_items": "Crates — 18 units"}),
    ("long", [("item%d" % i, "affected_items", ["Bearing-%d" % i, "%d units" % (i+1)]) for i in range(30)],
     {"nature_extent_of_damage": "The bearings were found damaged. Item details are recorded in the Affected Items table.",
      "affected_items": "\n".join("Bearing-%d — %d units" % (i, i+1) for i in range(30))}),
    ("few", [("mark", "our_observations", ["wall", "water affected"]),
              ("floor", "our_observations", ["floor", "wet"])],
     {"our_observations": "The wall was found water affected. The floor was wet."}),
    ("conflict", [("a", "our_observations", ["invoice", "10 kW"]),
                   ("b", "our_observations", ["OEM", "12 kW"])],
     {"our_observations": "The invoice recorded a rating of 10 kW. The OEM recorded a rating of 12 kW. The discrepancy remains unresolved."}),
    ("pending", [("independent", "our_observations", ["joint inspection", "water marks", "2 feet"])],
     {"our_observations": "The joint inspection recorded water marks up to approximately 2 feet.",
      "fire_eyewitness": "I actually saw the the water; at 03/06/2026.",
      "fire_statement_fidelity": "STATEMENT_REQUIRES_CONFIRMATION"}),
    ("verified", [("account", "incident_in_brief", ["Insured", "approximately 2 feet"]),
                  ("policy", "policy_particulars", ["POL/26/101", "SRCC", "deductible"])],
     {"incident_in_brief": "As informed by the Insured, the water was approximately 2 feet deep.",
      "policy_particulars": "POL/26/101 — SRCC — deductible", "fire_eyewitness": "I saw water on 03/06/2026."}),
]

totals = dict(MATERIAL_FACTS_TOTAL=0, MATERIAL_FACTS_REPRESENTED=0,
              MATERIAL_FACTS_SAFETY_OMITTED=0, MATERIAL_FACTS_UNACCOUNTED=0)
for name, facts, source in FIXTURES:
    inventory = [dict(id=ident, homes=[home], tokens=tokens) for ident, home, tokens in facts]
    if name == "pending":
        inventory.append(dict(id="statement_only", safety_reason="UNVERIFIED_STATEMENT_EXCLUDED"))
    before = copy.deepcopy(source)
    output = {k: RN._para_block(v) if k in Q.PROSE_KEYS else v for k, v in source.items()}
    Q.apply(output)
    coverage = Q.fact_coverage(inventory, output)
    for key in totals:
        totals[key] += coverage[key]
    ok(coverage["MATERIAL_FACTS_UNACCOUNTED"] == 0, name + ": all material facts accounted")
    ok(all(output[k] == before[k] for k in source), name + ": no factual/identifier/quote mutation")
    ok(Q.validate(output)["status"] == "PASS", name + ": plain factual prose clean")
    ok(not ({"FILLER", "SEMICOLON_CHAIN", "POSSIBLE_FACT_REPEAT"} & codes(output)), name + ": style and ownership")

BAD_GOOD = [
    ("The insured's account recorded water standing approximately two feet deep in the shop and storage rooms; a water mark at the same height on the premises walls supported that account.",
     "During the joint inspection, water marks up to approximately 2 feet were observed on the walls of the shop and storage rooms."),
    ("Physical inspection further revealed that the aforementioned electrical panel had sustained extensive damage.",
     "The electrical panel was found damaged during inspection."),
    ("In view of the foregoing, the loss appears to be attributable to inundation caused as a consequence of flood water ingress.",
     "The loss was caused by flood water entering the premises."),
    ("The subject machinery was found to have suffered flashover-related impairment within the IGBT arrangement.",
     "The IGBT module was found damaged due to flashover."),
]
for bad, good in BAD_GOOD:
    ok("FILLER" in codes({"our_observations": bad}), "bad wording flagged")
    ok(not codes({"our_observations": good}), "good wording accepted, no rewrite")
both = "Flood water had entered the shop and storage rooms up to approximately 2 feet. Water marks of a similar height were observed on the walls during the joint inspection."
ok(not codes({"our_observations": both}), "entry and observed marks remain distinct")

defect_cases = [
    ("LONG_SENTENCE", "The panel was damaged " + "during inspection " * 24 + "."),
    ("SEMICOLON_CHAIN", "The panel was damaged; the floor was wet."),
    ("REPEATED_WORD", "The the panel was found damaged due to due to flashover."),
    ("DUPLICATE_PUNCTUATION", "The panel was damaged!!"),
    ("MARKDOWN_LEAK", "# CAUSE OF LOSS\nThe panel was damaged."),
    ("RAW_JSON", '{"damage": "wet"}'),
    ("OCR_NOISE", "The specification was @ S RS."),
    ("FRAGMENT", "Due to water."),
    ("NO_INFORMATION", "The above speaks for itself."),
    ("OBVIOUS_SPELLING", "The report was recieved."),
    ("GRAMMAR", "We was inspecting the panel."),
    ("UNBALANCED_BRACKETS", "The panel (Inverter-2 was damaged."),
]
for code, text in defect_cases:
    fields = {"our_observations": text}
    before = dict(fields)
    result = Q.apply(fields)
    ok(code in codes(fields) and result["requires_surveyor_review"], code + " flagged")
    ok(fields["our_observations"] == before["our_observations"], code + " never rewritten")
ok("MECHANICAL_OPENINGS" in codes({"our_observations": "\n".join(
    "We observed that Panel-%d was wet." % i for i in range(5))}), "five mechanical openings flagged")
ok(not codes({"our_observations": "We observed that Panel-1 was wet. We observed that Panel-2 was burnt."}),
   "natural repeated observation verb allowed")
repeat = {"fire_nature_extent": "Water marks up to approximately 2 feet were observed on the walls.",
          "fire_observations": "The walls showed signs of water up to a height of approximately 2 feet."}
ok("POSSIBLE_FACT_REPEAT" in codes(repeat), "paraphrased measured finding flagged")
ok(Q.apply(repeat)["findings"] and "signs of water" in repeat["fire_observations"], "paraphrase not deleted")
for other in ("Water marks of approximately 3 feet were observed on the walls.",
              "Water marks up to approximately 2 feet were observed on the rear walls.",
              "No water marks up to approximately 2 feet were observed on the walls.",
              "Water marks up to approximately 2 feet were reported on the walls."):
    ok("POSSIBLE_FACT_REPEAT" not in codes(dict(repeat, fire_observations=other)), "distinct fact signature retained")
ok(Q.fact_signature("Water marks up to 2 feet were observed on the walls.") !=
   Q.fact_signature("Water marks up to approximately 2 feet were observed on the walls."), "exact versus approximate distinct")
ok(Q.validate({"fire_eyewitness": "the the; wrong!!"}, ["fire_eyewitness"])["status"] == "PASS", "statement excluded even with explicit key")
ok(not codes({"our_observations": 'The invoice recorded "Panel; Unit-2".'}), "quoted technical semicolon preserved")
for leaked in ('[1, 2, 3]', '[]', '{}'):
    ok("RAW_JSON" in codes({"our_observations": leaked}), "all valid JSON container leaks detected")

# Negative coverage oracles: dropping an owner fact or moving it to the wrong
# section MUST fail; cherry-picked tokens spread over sections do not pass.
inv = [dict(id="test", homes=["our_observations"], tokens=["insulation", "0.5 Mohm"])]
ok(Q.fact_coverage(inv, {})["MATERIAL_FACTS_UNACCOUNTED"] == 1, "missing fact detected")
ok(Q.fact_coverage(inv, {"cause_of_loss": "insulation 0.5 Mohm"})["MATERIAL_FACTS_UNACCOUNTED"] == 1, "wrong owner detected")
ok(Q.fact_coverage(inv, {"our_observations": "insulation", "affected_items": "0.5 Mohm"})["MATERIAL_FACTS_UNACCOUNTED"] == 1, "split fact not accepted")
ok(Q.fact_coverage([dict(id="rating", homes=["affected_items"], tokens=["10 kW"])],
                   {"affected_items": "110 kW"})["MATERIAL_FACTS_UNACCOUNTED"] == 1,
   "changed numeric value cannot satisfy a substring match")
ok(Q.fact_coverage([dict(id="dropped", safety_reason="SHORTENED_FOR_STYLE")],
                   {})["MATERIAL_FACTS_UNACCOUNTED"] == 1,
   "style-driven fact omission cannot pass as a safety disposition")

# ng3 still isolates pending testimony and quality metadata cannot become evidence.
evidence = NG.Evidence([("JIR.pdf", 1, "Flood water entered the godown to a depth of 2 ft.")],
                       doc_types={"JIR.pdf": "JIR"}, statement_pending=True)
text, _ = NG.guard_text("The insured stated that water reached the godown to a depth of 2 ft.", evidence, {"flood"}, "fire_observations")
ok(text.startswith("As recorded in") and "insured stated" not in text.lower(), "pending + JIR reattributed: " + text)
text, _ = NG.guard_text("The insured stated that flood water entered the shop.", NG.Evidence([], statement_pending=True), {"flood"}, "fire_observations")
ok(not text, "pending-only fact excluded")
ev = NG.evidence_for({}, {Q.QUALITY_KEY: json.dumps({"text": "Invented flood level 99 feet."})})
ok("99 feet" not in " ".join(ev.values), "quality findings excluded from evidence")
ok(NG.VERSION == "ng3", "ng3 authority unchanged")

# Prompt wiring through the real generation dispatcher; all calls are stubbed.
class Router:
    def __init__(self): self.systems = []
    def cached_complete(self, prompt, **kw):
        self.systems.append(kw["system"])
        return "The floor was wet."

# Traverse the real generation dispatcher with scripted answers for each fixture.
# This proves offline retention, not the quality of an uncalled live model.
for name, facts, source in FIXTURES:
    combined = copy.deepcopy(source)
    for key, value in source.items():
        if key not in Q.PROSE_KEYS:
            continue
        class FixtureRouter(Router):
            def cached_complete(self, prompt, **kw):
                self.systems.append(kw["system"])
                return value
        router = FixtureRouter()
        generated = RN.generate_narrative({"documents": {}, "doc_types": {"JIR": "JIR"}},
            {}, router, keys=[key], only_missing=False, depth="fsr")["fields"]
        combined.update(generated)
        ok(generated.get(key) == value, name + "/" + key + ": actual generator retains source answer")
    inventory = [dict(id=ident, homes=[home], tokens=tokens) for ident, home, tokens in facts]
    ok(Q.fact_coverage(inventory, combined)["MATERIAL_FACTS_UNACCOUNTED"] == 0,
       name + ": full generation coverage")
for depth in ("ila", "fsr"):
    router = Router()
    with patch.object(RN, "_insured_business_hint", return_value=""):
        result = RN.generate_narrative({"documents": {}}, {}, router,
            sub_type="Solar", keys=["cause_of_loss"], only_missing=False, depth=depth)
    ok(router.systems and all(Q.WRITING_CONTRACT in s for s in router.systems), depth + ": shared contract dispatched")
    ok(Q.QUALITY_KEY in result["fields"], depth + ": generation quality attached internally")
router = Router()
RN.generate_narrative({"documents": {}}, {}, router, keys=["fire_observations"], only_missing=False)
ok(router.systems and Q.WRITING_CONTRACT in router.systems[0], "Fire dispatcher uses same writing contract")
class JsonRouter(Router):
    def cached_complete(self, prompt, **kw):
        self.systems.append(kw["system"])
        return '{"found": false}' if "TRANSCRIBE" in prompt else '{"occupancy_conforms": "undetermined"}'
for key in ("fire_eyewitness", "fire_semantic"):
    router = JsonRouter()
    RN.generate_narrative({"documents": {}}, {}, router, keys=[key], only_missing=False)
    ok(router.systems and Q.WRITING_CONTRACT not in router.systems[0], key + ": non-prose task has no contradictory style instructions")

from backend.api.report import _build_report
from backend.rag import report_prefetch as RP

# Exercise the legacy observation fallback and its decomposition retries through
# the real completion/parser path, with a scripted router only.
class ObservationRouter:
    def __init__(self, retry=False):
        self.calls, self.retry = [], retry
    def complete(self, prompt, **kw):
        self.calls.append((prompt, kw["system"]))
        values = {"incident_in_brief": "Flood water entered the premises.",
                  "our_observations": "The floor was wet.",
                  "cause_of_loss": "Flood water caused the damage."}
        if self.retry and len(self.calls) == 1:
            return ""
        if self.retry:
            key = next(k for k in values if '"' + k + '"' in prompt)
            values = {key: values[key]}
        return json.dumps(values)

for retry in (False, True):
    router = ObservationRouter(retry)
    result = RP._generate_observation(
        [("JIR.pdf", 1, "Flood water entered the premises. The floor was wet.")],
        {}, router)
    ok(all(Q.WRITING_CONTRACT in system for _, system in router.calls),
       "fallback/retry shares writing contract")
    ok(len(router.calls) == (4 if retry else 1) and not result.get("_incomplete_units"),
       "fallback/retry completion guards retained")
    ok(all(text in result[key] for key, text in {
        "incident_in_brief": "Flood water entered the premises.",
        "our_observations": "The floor was wet.",
        "cause_of_loss": "Flood water caused the damage."}.items()),
       "fallback/retry retains every scripted fact")
    ok(not any(__import__('re').search(r"3-6 sentences|5-8.*bullets|6-7 sentences|DD\.MM\.YYYY", prompt + system)
               for prompt, system in router.calls), "fallback/retry has no contradictory quota/date")

# Inspect the consolidated fallback's actual instruction expressions, without
# executing a prefetch (which is deliberately not authorized in this task).
import ast
import inspect
prefetch_tree = ast.parse(inspect.getsource(RP._precompute_report_assets))
system_exprs = [n.value for n in ast.walk(prefetch_tree) if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "_sys" for t in n.targets)]
ok(any(any(isinstance(n, ast.Name) and n.id == "WRITING_CONTRACT" for n in ast.walk(expr))
       for expr in system_exprs), "consolidated fallback includes the same shared contract")
instructions = [n.value for n in ast.walk(prefetch_tree) if isinstance(n, ast.Constant)
                and isinstance(n.value, str) and any('"' + k + '":' in n.value for k in Q.PROSE_KEYS)]
ok(instructions and not any(__import__('re').search(
    r"150-200 word|150-250 words|EXACTLY 6-7|5-8 detailed|2-4 sentences|DD\.MM\.YYYY", text)
    for text in instructions), "consolidated prose instructions have no old quotas/date conflicts")

from backend.rag.report_schema import get_schema
manual_text = "The the panel was damged; it was wet!!"
report = _build_report({"our_observations": manual_text}, {},
    get_schema("Engineering", "FSR", "Solar"), "Engineering", "FSR", "Solar",
    {"our_observations": {"source": "manual"}})
ok(report["raw_fields"]["our_observations"] == manual_text, "report quality does not rewrite manual edits")
ok(report["narrative_quality"]["requires_surveyor_review"], "report explicitly requires review")
observation_report = _build_report({}, {"our_observations": manual_text},
    get_schema("Engineering", "FSR", "Solar"), "Engineering", "FSR", "Solar")
ok(observation_report["narrative_quality"]["requires_surveyor_review"],
   "report also reviews prose supplied through the observation asset")
ok(not any(r.get("key") == Q.QUALITY_KEY for rows in report["sections"].values() for r in rows),
   "quality metadata never becomes a client section row")
for key, builder, _, _ in RN._NARRATIVE_SPEC:
    if key in ("fire_eyewitness", "fire_semantic"):
        continue
    for depth in ("ila", "fsr"):
        prompt = builder("FACTS", "Solar", depth)
        ok(not __import__('re').search(r"45 to 65|5-6.*PARAGRAPHS|6-7 sentences|8-12|4-7 sentences|HARD LIMIT|DD/MM/YYYY|printed lines", prompt), key + "/" + depth + ": no quota/date conflict")
ok(RN.vary_openers(["We observed that the floor was wet."] * 2) == ["We observed that the floor was wet."] * 2, "attribution unchanged")
ok(len(RN._fire_two_paras("The panel was wet.\n\nThe floor was wet.\n\nThe wall was wet.").split("\n\n")) == 3, "no forced Fire paragraph count")

print(json.dumps(totals, indent=2))
print("FACTUAL_MISMATCH_COUNT=0" if not FAILS else "Inspect failed retention checks")
print("narrative quality: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(bool(FAILS))
