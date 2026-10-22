"""P11 offline repairs after the real 03986 policy-only run (no provider, no network, no OCR).

A86  P9 transport: the real p9.2 reply was complete and held every requested id, but the whole object was wrapped
     in Markdown fences; the strict parser rejected it, as it must. The repair is the provider's NATIVE structured
     output (Anthropic `output_config.format`, a JSON schema the mapping module owns), requested through ONE generic
     router argument — never a fence-stripping / substring / repair parser. parse_reply() stays strict.
A85  P8: a table cell printing its label AND exactly one figure ('Limit : By Rail/ Road `: 100000000') kept its
     printed wording but lost the amount the reader proposed and the cell prints. It is grounded like a figure-only
     cell now; a limit stays a limit.
A87  derive: a value with NO section was ranked DIFFERENT_SECTION. No section is not a different section: an
     unproven effect relation is SI_CONFLICT (requires confirmation), otherwise FACT_MISSING.
A89  the p9.4 per-id schema (A88) carried 47 optional parameters on 03986 and the provider refused it (HTTP 400,
     limit 24) before generation. p9.5 has ONE branch per record TYPE (ids as an enum): the optional count is bounded
     by the eight types, never by the number of records.
"""
import inspect
import json
import os
import re
import socket
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [_ROOT, os.path.join(_ROOT, "tools")]
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass


def _no_net(*a, **k):
    raise AssertionError("network poisoned in test_policy_structured_output")


socket.socket.connect = socket.socket.connect_ex = socket.create_connection = _no_net
import httpx  # noqa: E402

httpx.post = _no_net
from backend.llm import router as R  # noqa: E402

R._LEDGER_DIR = __import__("pathlib").Path(tempfile.mkdtemp(prefix="structout_"))
R._record_spend = lambda cost: 0.0
R.get_credit_status = lambda: {"exhausted": False, "spent_usd": 0.0, "budget_usd": 1e9}
R._ANTHROPIC_KEY = "offline-test-placeholder"
from backend.policy_engine import claim as CL, derive as DV, extract as EX, mapping as MP, model as M  # noqa: E402
from backend.policy_engine import ontology as O  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    if not cond:
        CHECKS[1] += 1
    print("  %s  %s" % ("PASS" if cond else "FAIL", label))


def q(label, fn):
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001
        print("         %s: %s" % (type(e).__name__, e))
        r = False
    ok(bool(r), label)


# ═══ S1 — the strict parser is unchanged (permanent invariant) ═══════════════
print("\nS1  parse_reply stays strict")
_BARE = '{"event_id":"E1","records":[]}'
for fenced in ('```json\n' + _BARE + '\n```', '```\n' + _BARE + '\n```', 'Here it is:\n' + _BARE, _BARE + '\nDone.'):
    ok(MP.parse_reply(fenced)[0] is None, "S1 rejected: %r" % fenced[:24])
ok(MP.parse_reply(_BARE)[0] == {"event_id": "E1", "records": []}, "S1 the bare contract object is accepted")
_PR = inspect.getsource(MP.parse_reply)
ok("```" not in _PR and "strip('`')" not in _PR and ".find('{')" not in _PR and "re." not in _PR,
   "S1 parse_reply has no fence stripping and no substring extraction")

# ═══ S2 — the mapping owns a REQUEST-SPECIFIC transport schema, grouped by record TYPE (A88 / A89) ═══
print("\nS2  mapping.output_schema(request): one branch per requested record TYPE (A89)")
import jsonschema  # noqa: E402

TYPES = ("section", "insured_value", "limit", "excess", "addon", "limit_clause", "exclusion", "condition")
# two ids per type, interleaved, so the grouping and the id order are both exercised
REQ = {"event_id": "E1", "records": [{"id": "r_%s%s" % (t, n), "type": t, "label": t}
                                     for n in ("", "_b") for t in TYPES]}
SCH = MP.output_schema(REQ)
BR = SCH["properties"]["records"]["items"]["anyOf"]


def _branch_ids(b):
    return b["properties"]["id"]["enum"]


BY = {i: b for b in BR for i in _branch_ids(b)}
ok(set(SCH["properties"]) == MP._REPLY_KEYS and SCH["required"] == ["event_id", "records"]
   and SCH["properties"]["event_id"]["const"] == "E1", "S2 top object: exactly event_id (const) + records")
ok(len(BR) == len(TYPES) and len(REQ["records"]) == 2 * len(TYPES),
   "S2-1 branch count == distinct requested record types (%d), not requested ids (%d)" % (len(BR), len(REQ["records"])))
_all_ids = [i for b in BR for i in _branch_ids(b)]
ok(sorted(_all_ids) == sorted(r["id"] for r in REQ["records"]) and len(_all_ids) == len(set(_all_ids)),
   "S2-2 every requested id is in exactly one branch enum")
ok(all(_branch_ids(BY["r_" + t]) == ["r_" + t, "r_%s_b" % t] for t in TYPES),
   "S2-2 each type's id enum keeps the request order")
ok(all(b["properties"]["id"] == {"type": "string", "enum": _branch_ids(b)} for b in BR),
   "S2 the id is a string enum per type (no per-id const branch)")
ok(all(set(b["properties"]) <= MP._RECORD_KEYS and set(b["required"]) == {"id", "answer", "claim_ids", "reason"}
       for b in BR), "S2 branches use only the existing record keys; id / answer / claim_ids / reason required")
for t in TYPES:
    legal = sorted(O.values(M.answer_key(t)))
    ok(BY["r_" + t]["properties"]["answer"] == {"type": "string", "enum": legal},
       "S2-4 %s: answer enum == its legal vocabulary %s" % (t, legal))
ok(set(BY["r_insured_value"]["properties"]) >= {"maps_affected_subject", "subject_ids"}
   and all(not {"maps_affected_subject", "subject_ids"} & set(BY["r_" + t]["properties"])
           for t in TYPES if t != "insured_value"),
   "S2-6 maps_affected_subject / subject_ids only on the insured_value branch")
ok(all(("trigger" in BY["r_" + t]["properties"]) == (t in ("limit", "addon", "limit_clause")) for t in TYPES),
   "S2-7 a trigger only on the limit / add-on / limit_clause branches")
ok(SCH["$defs"]["trigger"] == {"type": "object", "additionalProperties": False, "properties": {
    k: ({"type": "string"} if k in ("basis", "quote") else {"$ref": "#/$defs/ids"}) for k in sorted(MP._TRIGGER_KEYS)}},
   "S2 trigger: the existing contract, unchanged (no presence flag, not nullable)")
_SUB = MP.output_schema({"event_id": "E9", "records": [{"id": "x1", "type": "excess"},
                                                       {"id": "x2", "type": "condition"},
                                                       {"id": "x3", "type": "excess"}]})
ok([_branch_ids(b) for b in _SUB["properties"]["records"]["items"]["anyOf"]] == [["x1", "x3"], ["x2"]],
   "S2 no branch for a record type the request does not carry")


def _objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for v in node.values():
            yield from _objects(v)
    elif isinstance(node, list):
        for v in node:
            yield from _objects(v)


def optional_count(schema):
    """Every property its object does not list in `required`, counted syntactically over the WHOLE schema
    ($defs included, each definition once)."""
    return sum(len(set(o.get("properties") or {}) - set(o.get("required") or [])) for o in _objects(schema))


def union_count(node):
    """Locations using a union: anyOf / oneOf / a type array."""
    if isinstance(node, dict):
        return (int("anyOf" in node) + int("oneOf" in node) + int(isinstance(node.get("type"), list))
                + sum(union_count(v) for v in node.values()))
    if isinstance(node, list):
        return sum(union_count(v) for v in node)
    return 0


ok(all(o.get("additionalProperties") is False for o in _objects(SCH)), "S2 every object closes additionalProperties")
_J = json.dumps(SCH)
ok(not re.search(r'"(minimum|maximum|minLength|maxLength|multipleOf|minItems|maxItems|oneOf|prefixItems)"', _J),
   "S2 only anyOf / const / enum / $ref (no construct the provider refuses)")
ok('"null"' not in _J and '"present"' not in _J and not re.search(r'"type": \[', _J) and union_count(SCH) == 1,
   "S2-11 no nullable, no type-array union, no presence flag: ONE anyOf location (records.items)")
_OPT, _UN = optional_count(SCH), union_count(SCH)
ok(_OPT <= 24, "S2-12 the maximal eight-type schema has %d optional properties (provider limit 24)" % _OPT)
ok(_UN <= 16 and len(BR) <= 16, "S2-13 union locations %d, anyOf branches %d (provider limit 16)" % (_UN, len(BR)))
ok(json.dumps(MP.output_schema(REQ), sort_keys=True) == json.dumps(SCH, sort_keys=True)
   and json.dumps(MP.output_schema(json.loads(json.dumps(REQ)))) == _J, "S2-10 deterministic (same request, same bytes)")
_V = jsonschema.Draft202012Validator(SCH)


def _valid(records, event="E1", v=_V):
    return v.is_valid({"event_id": event, "records": records})


def _rec(rid, answer, **kw):
    return dict({"id": rid, "answer": answer, "claim_ids": [], "reason": "r"}, **kw)


ok(_valid([_rec(r["id"], M.open_answer(r["type"])) for r in REQ["records"]]), "S2 every type's open answer is representable")
ok(_valid([_rec("r_excess", "true"), _rec("r_condition", "applicable"), _rec("r_exclusion", "potential"),
           _rec("r_insured_value", "false", maps_affected_subject="true", subject_ids=["S1"]),
           _rec("r_limit_b", "true", trigger={"dimensions": ["conveyance"], "quote": "q"})]),
   "S2 legal answers and type-specific fields stay representable")
_cross = [(r["id"], bad) for r in REQ["records"] for other in TYPES
          for bad in sorted(set(O.values(M.answer_key(other))) - set(O.values(M.answer_key(r["type"]))))]
_leak = [x for x in _cross if _valid([_rec(*x)])]
ok(_cross and not _leak, "S2-5 all %d cross-type (id, answer) pairs are schema-impossible %s" % (len(_cross), _leak[:3]))
for rid, bad in (("r_excess", "applicable"), ("r_excess", "not_triggered"), ("r_excess", "potential"),
                 ("r_limit", "not_applicable"), ("r_condition", "uncertain"), ("r_exclusion", "true"),
                 ("r_section", "direct")):
    ok(not _valid([_rec(rid, bad)]), "S2-5 schema-impossible: %s -> %s" % (rid[2:], bad))
ok(not _valid([_rec("r_unrequested", "true")]) and not _valid([_rec("r_excess_c", "true")]),
   "S2-3 schema-impossible: an unrequested id")
ok(not _valid([_rec("r_excess", "true", trigger={"quote": "q"})]), "S2-7 schema-impossible: a trigger on an excess")
ok(not _valid([_rec("r_excess", "true", maps_affected_subject="true")])
   and not _valid([_rec("r_limit", "true", subject_ids=["S1"])]),
   "S2-6 schema-impossible: subject fields off an insured value")
ok(not _valid([_rec("r_excess", "true")], event="E2"), "S2 schema-impossible: another event id")
ok(_valid([_rec("r_excess", "true"), _rec("r_excess", "false")]) and _valid([]),
   "S2-8 duplicates / omissions are NOT schema-level (representable) ...")
try:
    MP.output_schema(None)
    _bad = False
except ValueError:
    _bad = True
ok(_bad, "S2 no request -> no schema (ValueError, never a generic one)")
ok(MP.MAPPING_VERSION == "p9.5", "S2 MAPPING_VERSION p9.5 (a p9.4 request / raw reply is never reused)")
_vr = inspect.getsource(MP.validate_record)
ok("answer_key(rtype)" in _vr and "maps_affected_subject" in _vr and "_trigger(" in _vr,
   "S2-9 per-type answers, maps_affected_subject and trigger stay with validate_record (authoritative)")
_mp = inspect.getsource(MP.map_policy)
ok('"duplicate record id(s)"' in _mp and '"omitted requested id(s): %s"' in _mp and '"unknown policy id(s): %s"' in _mp,
   "S2-9 map_policy still rejects duplicate / omitted / unknown ids (batch completion unchanged)")

# ═══ S3 — the router: one optional generic schema argument ═══════════════════
print("\nS3  router output_schema (mocked httpx: the real Anthropic request builder)")
SENT = []


class _Resp:
    status_code = 200

    def __init__(self, body):
        self._b = body

    def raise_for_status(self):
        return None

    def json(self):
        return self._b


def _fake_post(url, headers=None, json=None, timeout=None):
    SENT.append({"url": url, "headers": dict(headers or {}), "body": json, "timeout": timeout})
    return _Resp({"content": [{"type": "text", "text": _BARE}], "stop_reason": "end_turn",
                  "usage": {"input_tokens": 100, "output_tokens": 20, "cache_read_input_tokens": 0}})


ROWS = []
R.record_case_call = lambda model, task, row: ROWS.append((model, task, row))
httpx.post = _fake_post
SENT.clear()
txt = R._claude_complete("records prompt", task="classify", max_tokens=900, cache_context="RULES + claim event",
                         output_schema=SCH)
s = SENT[-1]
ok(txt == _BARE, "S3 the caller still receives the provider text (-> str)")
ok(s["body"].get("output_config") == {"format": {"type": "json_schema", "schema": SCH}},
   "S3 output_config.format = {type: json_schema, schema: <the mapping schema>}")
ok(s["body"]["model"] == R._HAIKU_MODEL, "S3 classify stays on the configured Haiku tier (%s)" % R._HAIKU_MODEL)
ok("anthropic-beta" not in {k.lower() for k in s["headers"]}, "S3 no beta header (GA)")
ok(s["timeout"] == R.read_timeout(900, R._ANTHROPIC_TIMEOUT), "S3 the request-aware timeout is unchanged")
ok(s["body"]["system"] == [{"type": "text", "text": "RULES + claim event", "cache_control": {"type": "ephemeral"}}],
   "S3 the cached prefix block is unchanged")
ok(ROWS and ROWS[-1][1] == "classify" and ROWS[-1][2]["status"] == "ok", "S3 the ledger row is written as before")
SENT.clear()
R._claude_complete("records prompt", task="classify", max_tokens=900, cache_context="RULES + claim event")
ok(set(SENT[-1]["body"]) == {"model", "max_tokens", "messages", "system"},
   "S3 without a schema the request body is exactly the previous shape (no output_config)")
SENT.clear()
R._claude_complete("plain", task="deep", max_tokens=50)
ok(SENT[-1]["body"] == {"model": R._SONNET_MODEL, "max_tokens": 50, "messages": [{"role": "user", "content": "plain"}]},
   "S3 an ordinary deep call is byte-for-byte the old body")
httpx.post = _no_net

# forwarding: a provider function with the OLD signature still works when no schema is given
_seen = []
_old_claude, _old_mode = R._claude_complete, R._MODE


def _old_signature(prompt, task, max_tokens, system="", cache_context=""):
    _seen.append((prompt, task, max_tokens, system, cache_context))
    return "old"


R._claude_complete, R._PROVIDER, R._MODE = _old_signature, "anthropic", "cloud"
q("S3 no schema -> the provider function is called exactly as before (no new keyword)",
  lambda: R.get_router().cached_complete("p", cache_context="c", task="classify", max_tokens=9) == "old"
  and R.get_router().complete("p2", task="fast") == "old" and len(_seen) == 2)
_got = []
R._claude_complete = lambda *a, **k: (_got.append(k.get("output_schema")), "new")[1]
q("S3 LLMRouter.cached_complete forwards the schema to the provider function",
  lambda: R.get_router().cached_complete("p", cache_context="c", task="classify", output_schema=SCH) == "new"
  and _got[-1] is SCH)
R._claude_complete = _old_claude


def _raises(fn):
    try:
        fn()
    except R.StructuredOutputUnsupported:
        return True
    return False


def _fake_openai(url, headers=None, json=None, timeout=None):
    SENT.append({"url": url, "body": json})
    return _Resp({"choices": [{"message": {"content": _BARE}, "finish_reason": "stop"}],
                  "usage": {"prompt_tokens": 100, "completion_tokens": 20}})


R._OPENAI_KEY = "offline-test-placeholder"
httpx.post = _fake_openai
q("S3 OpenAI path sends a native strict schema and returns bare JSON",
  lambda: R._openai_complete("p", task="classify", output_schema=SCH) == _BARE
  and SENT[-1]["body"]["response_format"]["json_schema"]["strict"] is True
  and SENT[-1]["body"]["response_format"]["json_schema"]["schema"] == R._openai_schema(SCH))
httpx.post = _no_net
R._MODE = "local"
q("S3 local mode with a schema fails closed (no native schema mechanism)",
  lambda: _raises(lambda: R.get_router().complete("p", output_schema=SCH)))
R._MODE = _old_mode

# ═══ S4 — the ONE production P9 seam passes the schema; P8 never does ═══════
print("\nS4  P9 call seams")


class _Router:
    def __init__(self):
        self.calls = []

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        self.calls.append({"task": task, "op": getattr(R._call_state, "op", None), **kw})
        return _BARE


from backend.rag import report_prefetch as RPF  # noqa: E402
import policy_validation_runner as PVR  # noqa: E402

_PROMPT = MP.prompt_for("E1", REQ["records"])
fr = _Router()
text, complete = RPF._mapping_call(fr, "zz_struct_case")(_PROMPT, "prefix", 800)
ok(complete and fr.calls[-1]["task"] == "classify" and fr.calls[-1]["op"] == "policy_mapping"
   and fr.calls[-1].get("output_schema") == SCH,
   "S4 report_prefetch._mapping_call: classify, policy_mapping, THIS request's schema")
fr = _Router()
PVR.router_completion_call(fr, "zz_struct_case", "policy_mapping")(_PROMPT, "prefix", 800)
ok(fr.calls[-1].get("output_schema") == SCH, "S4 the validation runner's P9 call IS the prefetch's (same schema)")
fr = _Router()
try:
    RPF._mapping_call(fr, "zz_struct_case")("not a mapping request", "prefix", 800)
    _refused = False
except ValueError:
    _refused = True
ok(_refused and not fr.calls, "S4 a prompt carrying no request is refused BEFORE the router (no schema-less call)")
fr = _Router()
PVR.router_completion_call(fr, "zz_struct_case", "policy_read")("prompt", "prefix", 800)
ok("output_schema" not in fr.calls[-1] and fr.calls[-1]["op"] == "policy_read", "S4 the runner's P8 call carries no schema")
_dr = open(os.path.join(_ROOT, "backend", "rag", "doc_repo.py"), encoding="utf-8").read()
ok("output_schema" not in _dr, "S4 doc_repo's P8 read never passes a schema")
_users = [p for p in __import__("glob").glob(os.path.join(_ROOT, "backend", "**", "*.py"), recursive=True)
          if "output_schema=" in open(p, encoding="utf-8").read()]
ok(sorted(os.path.relpath(p, _ROOT).replace(os.sep, "/") for p in _users) ==
   ["backend/llm/router.py", "backend/rag/report_prefetch.py"],
   "S4 no other backend call site passes a schema (P9 only)")
_rt = open(os.path.join(_ROOT, "backend", "llm", "router.py"), encoding="utf-8").read()
ok(not re.search(r"policy|mapping|event_id|claim_ids", _rt[_rt.find("class StructuredOutputUnsupported"):
                                                         _rt.find("def _claude_complete")], re.I),
   "S4 the router's schema plumbing names no insurance / P9 concept")

# ═══ S5 — A85: a labelled single-figure cell keeps its amount ════════════════
print("\nS5  A85 labelled single-figure cells (synthetic)")
_TEXT = """POLICY SCHEDULE
Policy No: SYN/MAR/0007
Insured: Example Works Private Limited

### TRANSIT LIMITS

| Limit | Excess |
|---|---|
| Limit : By Rail/ Road `: 100000000 | 5 % of the claim amount subject to a minimum of ` 75000 |
| Limit : By Air / Sea `: 100000000 any one vessel | Nil |
| Limit as per Location Clause `: 100000000 | Nil |

### SUM INSURED

| Item | Sum Insured |
|---|---|
| Plant and Machinery | 500000000 |
"""
PAGES = [{"page_no": 1, "text": _TEXT, "method": "test"}]
_UNIT = re.compile(r"read it to the end\): ([^\n]+)")


def _val(cell, label, figure, concept, **extra):
    return dict({"label": label, "section": "", "path": [], "sl_no": "", "cell": cell, "page": 1, "quote": "",
                 "figure": figure, "value_concept": concept, "currency": "", "coverage_basis": "",
                 "valuation_basis": "", "aggregation_basis": "", "limit_type": "monetary", "total_scope": "",
                 "subject_matter": "", "property_category": "", "item": "", "level": 1, "scopes": {},
                 "reference": ""}, **extra)


VALUES = [_val("p1.t1.r1.c0", "Limit : By Rail/ Road", "100000000", "sublimit", scopes={"transit_scope": "By Rail/ Road"}),
          _val("p1.t1.r2.c0", "Limit : By Air / Sea", "100000000", "sublimit", aggregation_basis="any_one_vessel"),
          _val("p1.t1.r3.c0", "Limit as per Location Clause", "", "sublimit"),
          _val("p1.t1.r1.c1", "Excess", "75000", "deductible"),
          _val("p1.t2.r1.c1", "Plant and Machinery", "500000000", "policy_si")]


def _reply(values):
    def call(prompt, prefix, mt):
        units = [x.strip() for x in _UNIT.search(prompt).group(1).split(",")]
        return json.dumps({"units_completed": units, "core": [], "sections": [], "values": values, "provisions": [],
                           "co_insurance": [], "references": [], "locations": [], "effects": [], "subjects": []}), True
    return call


RD = EX.read_document("syn_transit.pdf", PAGES, _reply(VALUES))
V = {v.origin.cell: v for v in RD.policy.values}
ok(not RD.incomplete_units and EX.EXTRACT_VERSION == "p8.7", "S5 complete read, reader p8.7")
for cell, what in (("p1.t1.r1.c0", "Rail/Road"), ("p1.t1.r2.c0", "Air/Sea")):
    v = V.get(cell)
    ok(v is not None and v.amount == 100000000.0 and v.value_state == "figure" and v.limit_type == "monetary"
       and v.value_concept == "sublimit", "S5 %s: amount 100000000 kept, still a sublimit" % what)
ok(V["p1.t1.r1.c0"].raw == "Limit : By Rail/ Road `: 100000000", "S5 the cell's printed text stays the raw value")
ok(V["p1.t1.r1.c0"].scopes.transit_scope == ["By Rail/ Road"], "S5 a scalar scope stays one whole string (A77)")
ok(V.get("p1.t1.r3.c0") is not None and V["p1.t1.r3.c0"].amount is None,
   "S5 no figure proposed -> the printed wording, never an amount the reader did not read")
ok(V.get("p1.t1.r1.c1") is not None and V["p1.t1.r1.c1"].amount is None and V["p1.t1.r1.c1"].percentage == 5.0,
   "S5 a percentage-with-minimum cell is never read as the amount 75000")
ok(V["p1.t2.r1.c1"].amount == 500000000.0, "S5 a figure-only cell is unchanged")
RD2 = EX.read_document("syn_transit.pdf", PAGES, _reply([_val("p1.t1.r1.c0", "Limit : By Rail/ Road", "200000000",
                                                              "sublimit")]))
ok(not any(v.origin.cell == "p1.t1.r1.c0" for v in RD2.policy.values)
   and any(qq.reason_code == "NUMERIC_CONFLICT" for qq in RD2.policy.quarantine),
   "S5 a proposed figure the cell does not print is still quarantined (NUMERIC_CONFLICT)")
_CLAIM = CL.build_claim_model([
    {"kind": "cause", "text": "goods damaged in transit by road accident",
     "source": {"category": "claim_form", "document_id": "claim.pdf", "page": 1,
                "quote": "Goods damaged in transit by road accident"}},
    {"kind": "interest", "interest": "material_damage", "occurred": "true", "claimed": "true",
     "source": {"category": "claim_form", "document_id": "claim.pdf", "page": 1, "quote": "Goods damaged"}}])
_D = DV.derive(RD.policy, _CLAIM)
_roles = {r.vid: r for r in _D.derivation_roles}
ok(all(_roles[V[c].vid].role == "limit" for c in ("p1.t1.r1.c0", "p1.t1.r2.c0"))
   and not set(_D.operative_value.vids) & {V["p1.t1.r1.c0"].vid, V["p1.t1.r2.c0"].vid},
   "S5 a repaired limit with an amount is never the primary insured value")

# ═══ S6 — A87: no section is not a different section ═════════════════════════
print("\nS6  A87 sectionless values")
_src = inspect.getsource(DV)
ok('code, why = "DIFFERENT_SECTION", "a value outside the engaged sections"' not in _src,
   "S6 the 'outside the engaged sections' shortcut is gone")


def _v(vid, label, amount, concept, sid, doc, role, cell):
    return {"vid": vid, "label": label, "amount": amount, "raw": str(amount), "value_concept": concept,
            "value_state": "figure", "limit_type": "monetary", "sid": sid,
            "currency": {"code": None, "status": "unknown"},
            "origin": {"source_type": "policy_document" if role == "schedule" else "endorsement",
                       "document_id": doc, "document_role": role, "page": 1, "cell": cell, "grounding": "verified"}}


_POL = {"program_family": "contractors_all_risks", "recognition_level": "known_family",
        "documents": [{"doc": "sched.pdf", "role": "schedule"}, {"doc": "endt.pdf", "role": "endorsement"}],
        "sections": [{"sid": "S1", "title": "Section I - Material Damage", "family": "property_damage",
                      "interest": "material_damage", "insuring_status": "granted", "heading_present": True,
                      "subject_matters": ["plant_machinery"]}],
        "values": [_v("v1", "Completely erected value", 3000000000, "policy_si", "S1", "sched.pdf", "schedule", "p1.t1.r1.c1"),
                   _v("v2", "Applicable Sum Insured during Extension Period", 400000000, "policy_si", None,
                      "endt.pdf", "endorsement", "p1.t1.r1.c1"),
                   _v("v3", "Unplaced figure", 7000000, "policy_si", None, "endt.pdf", "endorsement", "p1.t2.r1.c1")],
        "relations": [{"rid": "r1", "type": "modifies", "source": "v2", "target": "v1", "status": "unresolved",
                       "strength": "unresolved", "reason_code": "SI_CONFLICT", "scope_match": "unproven",
                       "evidence": ["label", "same_policy_number"],
                       "derivation": {"method": "rule", "inputs": ["sched.pdf#1", "endt.pdf#1"]}}],
        "state": {"period": ["2026-01-01", "2026-12-31"], "status_at_loss": "in_period", "break_periods": []}}
_D6 = DV.derive(M.PolicyModel.from_dict(_POL), _CLAIM)
_r6 = {r.vid: r for r in _D6.derivation_roles}
ok(all(r.reason_code != "DIFFERENT_SECTION" for r in _D6.derivation_roles if r.vid in ("v2", "v3")),
   "S6 no sectionless value is DIFFERENT_SECTION")
ok(_r6["v2"].role != "operative_primary" and (_r6["v2"].reason_code in ("SI_CONFLICT",) or _r6["v2"].role ==
                                                "operative_primary_candidate"),
   "S6 the value in an unproven 'modifies' relation is a conflict / candidate, never ranked away (%s %s)"
   % (_r6["v2"].role, _r6["v2"].reason_code))
ok(_r6["v2"].derivation.status == "requires_confirmation", "S6 ... and requires confirmation")
ok("v2" not in _D6.operative_value.vids or _D6.operative_value.status != "resolved",
   "S6 no latest-wins: the amending value is never silently operative")
_v3 = _r6.get("v3")
ok(_v3 is None or _v3.reason_code in ("FACT_MISSING", "SI_CONFLICT") or _v3.role == "operative_primary_candidate",
   "S6 a sectionless value with no relation: section not established (FACT_MISSING), never DIFFERENT_SECTION")

# ═══ S7 — A89: duplicates / omissions stay parser-level (map_policy, unchanged) ═══
print("\nS7  A89 duplicates and omissions are rejected by map_policy, never by the schema")
_P7 = M.PolicyModel.from_dict(_POL)
_G7 = MP.ground_claim(_CLAIM, {})
_E7 = MP.event_views(_CLAIM)[0][0]
_R7 = MP.policy_records(_P7)
_S7 = MP.output_schema({"event_id": _E7, "records": _R7})
_V7 = jsonschema.Draft202012Validator(_S7)
_full = [_rec(r["id"], M.open_answer(r["type"])) for r in _R7]


def _reply(records):
    def call(prompt, prefix, max_tokens):
        return json.dumps({"event_id": _E7, "records": records}), True
    return call


for label, recs7 in (("duplicate", _full + _full[:1]), ("omission", _full[1:])):
    res7 = MP.map_policy(_P7, _CLAIM, _G7, _reply(recs7))
    ok(_V7.is_valid({"event_id": _E7, "records": recs7}) and res7.status == "failed"
       and all(b.status == "failed" and b.reason_code == "MAPPING_INVALID" for b in res7.batches),
       "S2-8 a schema-valid %s is rejected by map_policy (batch failed, MAPPING_INVALID)" % label)
_ok7 = MP.map_policy(_P7, _CLAIM, _G7, _reply(_full))
ok(_V7.is_valid({"event_id": _E7, "records": _full}) and _ok7.batches[0].status == "complete",
   "S2-8 the exact cover of every requested id completes the batch")

# ═══ S8 — the REAL 03986 request, rebuilt offline (audit P8_CONVERSION + stored claim state) ═══
print("\nS8  the real 03986 P9 request under the p9.5 schema (offline; P9_SCHEMA_03986=0 skips)")
_AUD = os.environ.get("P11B_03986_AUDIT", r"D:\P11B_03986_FINAL_POLICY_20261005_180157")
_CASE = "AKG_MB_26-27_03986"


def _s8():
    import glob
    import hashlib
    from collections import Counter
    from backend.policy_engine import adapter as AD
    from backend.rag import doc_repo as DR
    from backend.rag.ingestion import session_upload_dir
    st = json.load(open(os.path.join(_AUD, "run-state.json"), encoding="utf-8"))["stages"]
    policy = M.PolicyModel.from_dict(st["P8_CONVERSION"]["result"]["policy"])
    repo = DR.load_repo(_CASE)
    api_path = os.path.join(session_upload_dir(_CASE), "_api_fields.json")
    api = (json.load(open(api_path, encoding="utf-8")) or {}).get("raw_summary") or {} if os.path.isfile(api_path) else {}
    claim = AD.claim_from_repo(repo, api)
    reqs = [(hashlib.sha256(MP.prompt_for(eid, b).encode("utf-8")).hexdigest(), MP.parse_request(MP.prompt_for(eid, b)))
            for eid, _c, _u in MP.event_views(claim) for b in MP.batches(MP.policy_records(policy), MP.BATCH_MAX, MP.BATCH_CHARS)]
    atts = [json.load(open(p, encoding="utf-8")) for p in glob.glob(os.path.join(_AUD, "p9", "attempts", "*.json"))]
    p94 = [a for a in atts if a.get("mapping_version") == "p9.4"]
    p93 = [a for a in atts if a.get("mapping_version") == "p9.3"]
    ok(len(reqs) == 1 and len(p94) == 1 and reqs[0][0] == p94[0]["request_hash"] == p93[0]["request_hash"],
       "S8 the rebuilt request IS the one p9.3 answered and p9.4 sent (request hash %s)" % reqs[0][0][:16])
    req = reqs[0][1]
    sch = MP.output_schema(req)
    br = sch["properties"]["records"]["items"]["anyOf"]
    by_type = Counter(r["type"] for r in req["records"])
    opt, un = optional_count(sch), union_count(sch)
    print("         records %d, by type %s, branches %d, optional %d, unions %d, anyOf branches %d"
          % (len(req["records"]), dict(sorted(by_type.items())), len(br), opt, un, len(br)))
    ok(len(br) == len(by_type) and opt <= 24 and un <= 16 and len(br) <= 16,
       "S8 03986: %d records -> %d branches, %d optional, %d union location(s)" % (len(req["records"]), len(br), opt, un))
    ok(sorted(i for b in br for i in b["properties"]["id"]["enum"]) == sorted(r["id"] for r in req["records"]),
       "S8 03986: every requested id in exactly one branch enum")
    v = jsonschema.Draft202012Validator(sch)
    reply = json.loads(p93[0]["raw_reply"])
    mres = [json.load(open(p, encoding="utf-8")) for p in glob.glob(os.path.join(_AUD, "p9", "*.mapping.json"))]
    m93 = [m for m in mres if m.get("mapping_version") == "p9.3"][0]["mapping"]["records"]
    status = {r["policy_id"]: r for r in m93}
    acc = [x for x in reply["records"] if status[x["id"]]["status"] in ("answered", "downgraded")]
    rej = [x for x in reply["records"] if status[x["id"]]["status"] == "rejected"
           and "illegal answer" in status[x["id"]]["reason"]]
    rep = lambda x: v.is_valid({"event_id": req["event_id"], "records": [x]})  # noqa: E731
    ok(len(acc) == 43 and all(rep(x) for x in acc), "S8 every p9.3 answer validate_record accepted (%d) stays representable" % len(acc))
    ok(len(rej) == 21 and not any(rep(x) for x in rej), "S8 all %d p9.3 cross-type vocabulary errors are schema-impossible" % len(rej))
    return True


if os.environ.get("P9_SCHEMA_03986") == "0" or not os.path.isfile(os.path.join(_AUD, "run-state.json")):
    print("  SKIP  S8 (audit or case storage absent)")
else:
    q("S8 the real 03986 request (offline)", _s8)

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
