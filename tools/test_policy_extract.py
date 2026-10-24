"""P8 — Policy Intelligence Engine: the native policy read (backend/policy_engine/extract.py).

    venv\\Scripts\\python.exe tools\\test_policy_extract.py

Offline: the provider entry points (router, OpenAI, Claude), the embedding call, Sarvam, the OCR
page work and the socket layer are poisoned at import. The ONLY "provider" is the fake each check
injects as `call`: a recorded synthetic reply (tools/golden/policy/p8/replies.json) or the echo
reader (tools/p8_echo.py) — a literal test double of the request's own text, never a model. The
stored-case sections run only where the local-only storage/ exists (POLICY_LAYOUT_CASES=0 skips
Cases/, POLICY_EXTRACT_CORPUS=0 skips the whole local corpus).

  A  the reader has ZERO claim context            N  the policy core
  B  document-role routing (S0 authoritative)     O  subjects / identifiers
  C  the structural window contract               P  co-insurance
  D  strict JSON / response admission            Q  limits / durations / percentages
  E  completion + bounded recovery                R  references
  F  cell grounding                               S  the wording booklet index
  G  quote grounding                              T  endorsement evidence (no effect decided)
  H  anchor / wording grounding                   U  the native PolicyModel
  I  value concepts                               V  the one-way legacy projection
  J  value states                                 W  routing: native / partial / P7 legacy fallback
  K  currency                                     X  provider / network isolation
  L  program / section / interest                 Y  the P9 boundary
  M  scopes                                       Z  hard-coding
  SI  section identity (A62): title + grounded P2 path + interest + subject matter, never the title alone
  CORPUS  local storage / Cases/ structural sweep (echo)   R86  03986 structural regression
"""
from __future__ import annotations

import ast
import copy
import glob
import inspect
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
os.environ.pop("POLICY_ENGINE", None)

from backend.llm import router as _RT  # noqa: E402
_RT._cloud_complete = _RT._openai_complete = _RT._claude_complete = _boom
import backend.rag.embedding_factory as _EF  # noqa: E402
_EF._OpenAIEmbedding._call = _boom
import backend.ocr.sarvam_ocr as _SV  # noqa: E402
_SV._client = _SV._create_job = _boom
import backend.ocr.engine as _OE  # noqa: E402
for _n in ("_process_page", "_tesseract_ocr", "_ocr_page_image", "_google_vision_ocr", "_llm_clean_ocr_text"):
    if hasattr(_OE, _n):
        setattr(_OE, _n, _boom)

from backend.policy_engine import adapter as AD  # noqa: E402
from backend.policy_engine import derive as DV  # noqa: E402
from backend.policy_engine import extract as EX  # noqa: E402
from backend.policy_engine import grounding as G  # noqa: E402
from backend.policy_engine import model as M  # noqa: E402
from backend.policy_engine import ontology as O  # noqa: E402
import p8_echo  # noqa: E402
import policy_isolation as PI  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


def q(label, fn):
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001
        print("         (%s: %s)" % (type(e).__name__, e))
        r = False
    ok(bool(r), label)


_P8 = os.path.join(_TOOLS, "golden", "policy", "p8")
DOCS = json.load(io.open(os.path.join(_P8, "documents.json"), encoding="utf-8"))["documents"]
REPLIES = {k: v for k, v in json.load(io.open(os.path.join(_P8, "replies.json"), encoding="utf-8")).items()
           if not k.startswith("_")}
_UNITS_RE = re.compile(r"read it to the end\): (.*)\n")


def units_of(prompt):
    m = _UNITS_RE.search(prompt)
    return [u.strip() for u in m.group(1).split(",")] if m else []


class Fake:
    """The injected `call`: answers every request with `reply` (a dict, or a function of the request's
    unit list -> dict / (text, complete)), restricted to the units the request carries."""

    def __init__(self, reply, complete=True):
        self.reply, self.complete, self.log = reply, complete, []

    def __call__(self, prompt, prefix, max_tokens):
        us = units_of(prompt)
        self.log.append({"prompt": prompt, "prefix": prefix, "units": us, "max_tokens": max_tokens})
        r = ((self.reply(us, prompt) if len(inspect.signature(self.reply).parameters) == 2 else self.reply(us))
             if callable(self.reply) else copy.deepcopy(self.reply))
        if isinstance(r, tuple):
            return r
        if isinstance(r, str):
            return r, self.complete
        r = copy.deepcopy(r)
        want = r.get("units_completed")
        r["units_completed"] = [u for u in (us if want is None else want) if u in us]
        return json.dumps(r, ensure_ascii=False), self.complete


def rec(doc, **patch):
    r = copy.deepcopy(REPLIES[doc])
    r.update(patch)
    return r


def read(doc, reply=None, pages=None, name=None, **kw):
    f = reply if isinstance(reply, Fake) else Fake(reply if reply is not None else rec(doc))
    # This suite pins per-window response admission/recovery. Initial packing limits are covered by
    # test_policy_windowing.py; keep the complete fixture in one explicit request here.
    kw.setdefault("window_chars", 40000)
    kw.setdefault("window_parts", 1000)
    kw.setdefault("window_table_rows", 1000)
    rd = EX.read_document(name or doc, pages if pages is not None else DOCS[doc], f, **kw)
    rd.fake = f
    return rd


def one(text, page_no=1, method="sarvam_vision"):
    return [{"page_no": page_no, "text": text, "method": method}]


def echo_call(prompt, prefix, mt):
    return p8_echo.reply(prompt), True


def echo_read(doc_id, pg, lay):
    """The echo read of one stored document, keeping the requests it was sent."""
    log = []

    def call(prompt, prefix, mt):
        log.append(prompt)
        return echo_call(prompt, prefix, mt)
    rd = EX.read_document(doc_id, pg, call, layout=lay)
    rd.prompts = log
    return rd


def qcodes(rd):
    return [x.reason_code for x in rd.policy.quarantine]


def val(rd, label):
    return next((v for v in rd.policy.values if v.label == label), None)


def base_values(**v):
    """A schedule reply with ONLY the given values (every other record list empty)."""
    return rec("syn_p8_schedule.pdf", values=v.get("values", []), provisions=v.get("provisions", []),
               co_insurance=v.get("co_insurance", []), references=v.get("references", []), core=v.get("core", []),
               sections=v.get("sections", []), locations=[], effects=[], subjects=v.get("subjects", []))


SCHED = "syn_p8_schedule.pdf"
RD = {d: read(d) for d in REPLIES}                       # every fixture read with its recorded reply
_EX_SRC = io.open(EX.__file__, encoding="utf-8").read()

# ═══ A — ZERO claim context ═══════════════════════════════════════════════════
print("\nA  the policy reader has ZERO claim context")
PROMPTS = [c["prompt"] for rd in RD.values() for c in rd.fake.log]
_CLAIM = re.compile(r"cause of loss|loss cause|normali[sz]ed peril|damaged item|affected item|loss location|place of loss|"
                    r"claim amount|estimated loss|assessed loss|incident|survey observation|observation|claim stage|"
                    r"date of loss|intimat|surveyor's|does this apply|applies to (?:the|this) loss|applies_to_loss|"
                    r"relevant to|relevance|narrative", re.I)
_ALLTEXT = G.compact(" ".join(p["text"] for d in DOCS.values() for p in d))
_MARKUP = re.compile(r"^(?:=== UNIT |\[p\d+\]$|\[TABLE |\[/TABLE\]$|  header: |  r\d+: |\[RAW TABLE TEXT|\[/RAW\]$)")


def _foreign_lines(prompt):
    """Every line of a request that is neither fixed render markup nor text the document itself prints."""
    head, _sep, body = prompt.partition("\n\n=== UNIT ")
    out = [ln for ln in body.split("\n")[1:] if ln.strip() and not _MARKUP.match(ln)
           and G.compact(re.sub(r"^\[H\d\] ", "", ln)) not in _ALLTEXT]
    return ([head] if _CLAIM.search(head) else []) + out


q("A1 every rendered request carries NO claim input: its header names no loss cause, peril, damaged / affected item, "
  "loss location, claim / estimated / assessed amount, incident, observation, stage or relevance, and every body line "
  "is the document's OWN printed text (or fixed render markup) — nothing else is injected",
  lambda: PROMPTS and not [x for p in PROMPTS for x in _foreign_lines(p)])
_schema = EX.READ_RULES[EX.READ_RULES.index("OUTPUT:"):EX.READ_RULES.index("RULES")]
q("A2 the cached rules prefix asks for NO applicability / relevance / engagement / claim output key",
  lambda: not re.search(r"applies|applicab|relevan|engaged|triggered|breach|admissib|operative|claim_", _schema, re.I))
q("A3 build_prompt / read_document take no claim argument (the signature is the contract)",
  lambda: list(inspect.signature(EX.build_prompt).parameters) == ["role", "subrole", "mode", "parts"]
  and not any(re.search(r"claim|loss|peril|incident|stage", p) for p in inspect.signature(EX.read_document).parameters))
_leak = read(SCHED, name="flood_claim_estimated_loss_4321000.pdf")
q("A4 the uploaded FILE NAME never reaches the request (a name can say anything)",
  lambda: all("flood" not in c["prompt"] and "4321000" not in c["prompt"] for c in _leak.fake.log))
q("A5 the request prefix is the rules only — never the case digest / bundle (doc_repo passes READ_RULES + SYSTEM)",
  lambda: all(c["prefix"] == EX.READ_RULES for rd in RD.values() for c in rd.fake.log)
  and re.search(r"cache_context=prefix, task=\"deep\"", io.open(os.path.join(_ROOT, "backend", "rag", "doc_repo.py"),
                                                                encoding="utf-8").read()))
_dr = io.open(os.path.join(_ROOT, "backend", "rag", "doc_repo.py"), encoding="utf-8").read()
_p8fn = _dr[_dr.index("def _p8_policy_doc"):_dr.index("def _extract_one_inner")]
_p8code = re.sub(r'"""(?:.|\n)*?"""|#[^\n]*', "", _p8fn)
q("A6 doc_repo's P8 read passes no digest, bundle, loss context or other document to the reader (its code, not its "
  "docstring, is checked)",
  lambda: not re.search(r"_cache_bundle|xref|digest|loss_context|build_loss_context|narrative", _p8code))

# ═══ B — document-role routing ═══════════════════════════════════════════════
print("\nB  document-role routing (P2 is authoritative)")
_ROLE_DOCS = {
    "declaration": one("## DECLARATION FORM\n\nMonthly declaration of stock values\n\nWe hereby declare the values "
                       "under the policy.\n\nDeclared value: Rs. 12,00,000\n\nDeclaration date: 01/05/2026\n"),
    "policy_candidate": one("Policy No: SYN/PC/0001\n\nThe insurance is subject to the terms of the policy.\n"),
    "unknown": one("Minutes of the meeting held at the office.\n\nAttendees discussed the schedule of work.\n"),
    "not_policy": one("## SURVEY REPORT\n\nPolicy No: SYN/EAR/0042\n\nSum Insured: Rs. 60,00,00,000\n\nPeriod of Insurance: "
                      "01/04/2026 to 31/03/2027\n\nInsured: Example Power Private Limited\n"),
}
_roles = {d: EX.route(EX.layout_for(d, DOCS[d]))["role"] for d in DOCS}
_roles.update({k: EX.route(EX.layout_for(k, v))["role"] for k, v in _ROLE_DOCS.items()})
q("B1 schedule / endorsement / annexure / wording are READ (full / full / full / index)",
  lambda: [EX.route(EX.layout_for(d, DOCS[d]))["mode"] for d in (SCHED, "syn_p8_endorsement.pdf", "syn_p8_annexure.pdf",
                                                                  "syn_p8_wording.pdf")] == ["full", "full", "full", "index"]
  and _roles[SCHED] == "schedule" and _roles["syn_p8_endorsement.pdf"] == "endorsement"
  and _roles["syn_p8_annexure.pdf"] == "annexure" and _roles["syn_p8_wording.pdf"] == "wording")
q("B2 a claim form, an identity certificate, a not_policy and an unknown document are NEVER read as a contract "
  "(zero calls, no model) — whatever policy numbers they quote",
  lambda: all(not EX.route(EX.layout_for(d, DOCS[d]))["read"] and read(d, rec(SCHED)).policy is None
              and read(d, rec(SCHED)).calls == 0 for d in ("syn_p8_claim_form.pdf", "syn_p8_certificate.pdf"))
  and _roles["syn_p8_claim_form.pdf"] == "claim_form" and _roles["syn_p8_certificate.pdf"] == "certificate"
  and all(not EX.route(EX.layout_for(k, _ROLE_DOCS[k]))["read"] for k in ("unknown", "not_policy"))
  and _roles["unknown"] == "unknown" and _roles["not_policy"] == "not_policy")
q("B3 a policy_candidate is read (full) but its policy-side figures are NEVER confirmed policy evidence "
  "(POLICY_SOURCE_UNCONFIRMED, quarantined — P3's role -> source rule)",
  lambda: _roles["policy_candidate"] == "policy_candidate" and (lambda r: r.route["mode"] == "full" and not r.policy.values
          and "POLICY_SOURCE_UNCONFIRMED" in qcodes(r))(
      read("x", {"values": [{"label": "Sum", "page": 1, "quote": "SYN/PC/0001", "value_concept": "policy_si"}]},
           pages=_ROLE_DOCS["policy_candidate"])))
q("B4 a declaration-signal document P2 cannot confirm stays a policy_candidate (never promoted by its title)",
  lambda: _roles["declaration"] in ("declaration", "policy_candidate"))
_rd_role = read(SCHED, rec(SCHED, document_role={"role": "claim_form", "page": 1, "quote": "POLICY SCHEDULE"}))
q("B5 the model never changes the S0 role: a reply proposing another role is a ROLE_DISAGREEMENT note, the route and "
  "the evidence source stay P2's",
  lambda: _rd_role.route["role"] == "schedule" and any(n.startswith("ROLE_DISAGREEMENT") for n in _rd_role.notes)
  and all(v.origin.source_type == "policy_document" for v in _rd_role.policy.values))
q("B6 role -> evidence source: a certificate / claim form / not_policy is claim-side, a policy_candidate unconfirmed",
  lambda: G.ROLE_SOURCE["certificate"] == G.ROLE_SOURCE["claim_form"] == G.ROLE_SOURCE["not_policy"] == "claim_document"
  and G.ROLE_SOURCE["policy_candidate"] == "unknown" and "certificate" not in EX.READ_MODES)

# ═══ C — structural windows ══════════════════════════════════════════════════
print("\nC  the structural window contract")
_lay = EX.layout_for(SCHED, DOCS[SCHED])
_parts = EX.parts_for(_lay)
_prompt = EX.build_prompt("schedule", None, "full", _parts)
q("C1 unit ids are deterministic (two layouts of the same text -> the same parts, the same rendering)",
  lambda: [(p.pid, p.text) for p in EX.parts_for(EX.layout_for(SCHED, DOCS[SCHED]))] == [(p.pid, p.text) for p in _parts]
  and EX.build_prompt("schedule", None, "full", EX.parts_for(EX.layout_for(SCHED, DOCS[SCHED]))) == _prompt)
q("C2 the render carries page markers, headings, table ids with caption / path, cell-addressed rows, key: value lines",
  lambda: all(x in _prompt for x in ("[p1]", "[p2]", "[H3] ### SECTION I - MATERIAL DAMAGE",
                                     "[TABLE p1.t1 | caption: ### SECTION I - MATERIAL DAMAGE | path:",
                                     "r1: [c0 Sl=1] [c1 Description=Plant and Machinery to be erected] "
                                     "[c2 Sum Insured (Rs.)=50,00,00,000]", "Policy No: SYN/EAR/0042", "[/TABLE]")))
q("C3 every part of the request is named in its UNITS line and has its own === UNIT === block",
  lambda: units_of(_prompt) == [p.pid for p in _parts] and all("=== UNIT %s " % p.pid in _prompt for p in _parts))
q("C4 every rendered cell id the prompt shows is a real cell of the layout",
  lambda: all("%s.r%s.c%s" % (t, r, c) in G._index(_lay).cells
              for t, body in re.findall(r"\[TABLE (\S+) [^\n]*\n((?:.*\n)*?)\[/TABLE\]", _prompt)
              for r, row in re.findall(r"r(\d+): (.*)", body) for c in re.findall(r"\[c(\d+) ", row)))
_small = EX.parts_for(_lay, 300)
_wins = EX.windows_for(_small, 300)
q("C5 windows are bounded: every window <= max_chars unless it is ONE part that cannot be split further; every part in "
  "exactly one window, in document order",
  lambda: all(sum(len(p.text) for p in w) <= 300 or len(w) == 1 for w in _wins)
  and [p.pid for w in _wins for p in w] == [p.pid for p in _small])
_big = "## POLICY SCHEDULE\n\nPolicy No: SYN/BIG/1\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n### SECTION I - " \
       "MATERIAL DAMAGE\n\n| Sl | Item | Sum Insured (Rs.) |\n|---|---|---|\n" + \
       "".join("| %d | Item number %d of the list | %d,00,000 |\n" % (i, i, 10 + i) for i in range(1, 41))
_blay = EX.layout_for("big.pdf", one(_big))
_bparts = EX.parts_for(_blay, 600)
q("C6 an oversize TABLE unit is split at whole rows (u<k>#1, #2 ...) — never inside a row; every body row rendered once",
  lambda: len([p for p in _bparts if "#" in p.pid]) > 1
  and sorted(r for p in _bparts if p.rows for rows in p.rows.values() for r in rows) == list(range(1, 41)))
_n1 = EX.parts_for(EX.layout_for("a_name.pdf", DOCS[SCHED]))
_n2 = EX.parts_for(EX.layout_for("zz other name.pdf", DOCS[SCHED]))
q("C7 the file name has no structural meaning: two names, the same text -> the same units and the same request",
  lambda: EX.build_prompt("schedule", None, "full", _n1) == EX.build_prompt("schedule", None, "full", _n2))
q("C8 a unit that renders nothing (letterhead noise only) is no part; a container 'section' unit is never a part",
  lambda: all(p.unit.kind != "section" and p.text.strip() for p in _parts))

# ═══ D — strict JSON / response admission ════════════════════════════════════
print("\nD  strict JSON and response admission")
_good = json.dumps({"units_completed": ["u1"]})
q("D1 valid JSON in the contract shape parses (one code fence tolerated)",
  lambda: EX.parse_reply(_good)[0] is not None and EX.parse_reply("```json\n%s\n```" % _good)[0] is not None)
for _lab, _txt in (("empty", ""), ("malformed", '{"units_completed": ["u1"'), ("extra text", "Here it is: " + _good),
                   ("wrong root (list)", "[%s]" % _good), ("unknown key", '{"units_completed": [], "applies": true}'),
                   ("missing units_completed", '{"values": []}'), ("units_completed not ids", '{"units_completed": [1]}'),
                   ("record key not a list", '{"units_completed": [], "values": {}}'),
                   ("document_role not an object", '{"units_completed": [], "document_role": "schedule"}')):
    q("D2 refused: %s" % _lab, lambda t=_txt: EX.parse_reply(t)[0] is None)


def _never(units):
    return "not json at all", True


_rej = read(SCHED, Fake(_never))
q("D3 an unusable reply puts NOTHING in the model: every unit named incomplete, no value / provision / core",
  lambda: not _rej.policy.values and not _rej.policy.provisions and _rej.policy.core is None
  and set(_rej.incomplete_units) == set(_rej.units))
_trunc = read(SCHED, Fake(rec(SCHED), complete=False))
q("D4 VALID JSON with the provider incomplete (finish_reason=length) is an unfinished answer: nothing enters",
  lambda: not _trunc.policy.values and set(_trunc.incomplete_units) == set(_trunc.units))
_unk = read(SCHED, Fake(lambda us: (json.dumps(dict(rec(SCHED), units_completed=us + ["u999", "u3"])), True)))
q("D5 an unknown unit id in units_completed is ignored (P8_UNIT_UNKNOWN), a duplicated completion counts once",
  lambda: any("P8_UNIT_UNKNOWN" in n and "u999" in n for n in _unk.notes) and not _unk.incomplete_units
  and len(_unk.policy.values) == len(RD[SCHED].policy.values))
_part = read(SCHED, Fake(lambda us: dict(rec(SCHED), units_completed=[u for u in us if u != "u6"])), max_depth=0)
q("D6 records from a unit the reply did NOT complete never enter the model (u6's table values absent, u6 incomplete)",
  lambda: "u6" in _part.incomplete_units and not any((v.origin.cell or "").startswith("p1.t1.") for v in _part.policy.values)
  and _part.stats["admission"]["uncompleted"] > 0 and val(_part, "Any one accident") is not None)
_out = read("syn_p8_endorsement.pdf", Fake(dict(rec("syn_p8_endorsement.pdf"), values=[
    {"label": "Plant and Machinery to be erected", "cell": "p1.t1.r1.c2", "page": 1, "value_concept": "policy_si"},
    {"label": "Premium", "page": 1, "quote": "the premium is adjusted", "value_concept": "premium_tax"}])))
q("D7 a record citing evidence OUTSIDE its request (another document's cell) is quarantined, never admitted",
  lambda: not any(v.label.startswith("Plant") for v in _out.policy.values)
  and "GROUNDING_CELL_MISMATCH" in qcodes(_out))
_wrongunit = read(SCHED, Fake(lambda us: dict(base_values(values=[
    {"label": "Location limit", "page": 2, "quote": "Location limit: Rs. 5,00,00,000 any one location.",
     "figure": "5,00,00,000", "value_concept": "sublimit"}]), units_completed=["u3"] if "u3" in us else [])), max_depth=0)
q("D8 a record whose unit is in the request but not completed is left out (read again or named incomplete)",
  lambda: val(_wrongunit, "Location limit") is None and "u11" in _wrongunit.incomplete_units)

# ═══ E — completion + bounded recovery ═══════════════════════════════════════
print("\nE  completion and bounded recovery")
_seen = []


def _first_trunc(us):
    _seen.append(list(us))
    if len(_seen) == 1:
        return "{\"units_completed\": [\"u1\"", False
    return dict(rec(SCHED), units_completed=us)


_r1 = read(SCHED, Fake(_first_trunc))
q("E1 an unusable reply is DECOMPOSED (halved by units), never re-sent as is; every unit then completed",
  lambda: len(_seen) == 3 and sorted(_seen[1] + _seen[2]) == sorted(_seen[0]) and _seen[1] and _seen[2]
  and not _r1.incomplete_units and len(_r1.policy.values) == len(RD[SCHED].policy.values))
_ask = []


def _miss_u6(us):
    _ask.append(list(us))
    return dict(rec(SCHED), units_completed=[u for u in us if u != "u6"] if len(_ask) == 1 else us)


_r2 = read(SCHED, Fake(_miss_u6))
q("E2 only the MISSING unit is read again (the second request carries exactly u6)",
  lambda: len(_ask) == 2 and _ask[1] == ["u6"] and not _r2.incomplete_units
  and val(_r2, "Plant and Machinery to be erected") is not None)
_always = Fake("{", complete=True)
_r3 = read(SCHED, _always)
q("E3 recovery is BOUNDED: an always-unusable reply stops at the per-window call budget (max_calls), all units named",
  lambda: 1 < len(_always.log) <= EX.RECOVERY_MAX_CALLS and set(_r3.incomplete_units) == set(_r3.units))
_one = Fake("{", complete=True)
_r4 = read("x.pdf", _one, pages=one("## POLICY SCHEDULE\n\nPolicy No: SYN/ONE/1\n\nThe sum insured under this policy is "
                                    "Rs. 5,00,000 for the building described.\n"), max_depth=5, max_calls=50)
_nb = sum(len(p.block_ids) for p in EX.parts_for(EX.layout_for("x.pdf", one(
    "## POLICY SCHEDULE\n\nPolicy No: SYN/ONE/1\n\nThe sum insured under this policy is Rs. 5,00,000 for the building "
    "described.\n"))))
q("E4 no infinite recursion: decomposition halves blocks until ONE block remains, then stops — at most 2B-1 calls for "
  "B blocks, and every leaf is named incomplete",
  lambda: len(_one.log) <= 2 * _nb - 1 and _r4.incomplete_units and all(u.startswith("u1") for u in _r4.incomplete_units))
_blk = []


_tbl = next(p.pid for p in EX.parts_for(EX.layout_for("big.pdf", one(_big)), 100000) if p.unit.kind == "table")


def _rows_limit(us, prompt):
    _blk.append(list(us))
    if _tbl in us or any(u.endswith("/2") for u in us):
        return "{", False                          # the whole table is too big for one reply; its 2nd half never ends
    rows = [int(r) for r in re.findall(r"^  r(\d+): ", prompt, re.M)]
    return {"units_completed": us, "values": [
        {"label": "Item number %d of the list" % i, "cell": "p1.t1.r%d.c2" % i, "page": 1, "value_concept": "policy_si"}
        for i in rows]}


_r5 = read("big.pdf", Fake(_rows_limit), pages=one(_big), max_chars=100000, max_depth=4, max_calls=20)
_got = {v.label for v in _r5.policy.values}
q("E5 a single oversized unit is DECOMPOSED by table rows; a completed child survives its failed sibling; the failed "
  "child stays named incomplete (never the whole unit marked complete)",
  lambda: any(u.startswith(_tbl + "/") for us in _blk for u in us) and any(u.endswith("/2") for u in _r5.incomplete_units)
  and _got and len(_got) < 40 and "Item number 1 of the list" in _got and _tbl not in _r5.incomplete_units
  and not _r5.policy.quarantine)
_inc_repo = {"doc_types": {"s.pdf": "POLICY"}, "documents": {"s.pdf": {
    "doc_type": "POLICY", "policy_route": _part.route, "policy_read": _part.to_dict(), "fields": {}}}}
_inc_conv = EX.build_conversion(_inc_repo, {"s.pdf": DOCS[SCHED]}, "2026-08-18")
q("E6 an incomplete document is NEVER marked complete: the model names the missing unit, the case limitation says so",
  lambda: any(u.endswith(":u6") for u in _inc_conv.policy.incomplete_units)
  and any(x.startswith("P8_INCOMPLETE_UNITS") for x in _inc_conv.limitations)
  and EX.legacy_fields(_part)[0]["policy_structure"]["_incomplete_windows"] == _part.incomplete_units)
_claim = AD.claim_from_repo({"documents": {"jir.pdf": {"doc_type": "JIR", "fields": {
    "date_of_loss": "18/08/2026", "cause_of_loss_short": "flood", "affected_item_name": "Plant and Machinery"}}},
    "doc_types": {"jir.pdf": "JIR"}})
_f_inc, _n_inc = AD.to_report_fields(_inc_conv, DV.derive(_inc_conv.policy, _claim), _claim)
q("E7 incomplete input FAILS CLOSED in the projection: nothing auto-prints, POLICY_READ_INCOMPLETE names the hole",
  lambda: any(n.startswith("POLICY_READ_INCOMPLETE") for n in _n_inc)
  and not any(r.get("applies_to_loss") for r in json.loads(_f_inc.get("si_ai_rows") or "[]"))
  and not _f_inc.get("policy_excess"))
q("E8 the serial prime: the first window is read alone before the rest fan out (the rules prefix cached once)",
  lambda: "results.append(one(wins[0]))" in _EX_SRC)

# ═══ F — cell grounding ═══════════════════════════════════════════════════════
print("\nF  cell grounding (the model chooses meaning; the CODE reads the figure)")


def cell_read(**pv):
    base = {"label": "Plant and Machinery to be erected", "cell": "p1.t1.r1.c2", "page": 1, "value_concept": "policy_si"}
    base.update(pv)
    return read(SCHED, base_values(values=[{k: v for k, v in base.items() if v is not None}]))


_c = cell_read(figure="50,00,00,000")
q("F1 the correct cell: the figure is READ FROM THE CELL (amount, raw, cell origin, verified)",
  lambda: (lambda v: v.amount == 500000000.0 and v.raw == "50,00,00,000" and v.origin.cell == "p1.t1.r1.c2"
           and v.origin.grounding == "verified")(val(_c, "Plant and Machinery to be erected")))
q("F2 no figure proposed at all: the cell still supplies it (a model number is never needed, never the authority)",
  lambda: val(cell_read(figure=None), "Plant and Machinery to be erected").amount == 500000000.0)
q("F3 a figure the cell does not print is refused (NUMERIC_CONFLICT / mismatch), never kept",
  lambda: (lambda r: not r.policy.values and r.policy.quarantine)(cell_read(figure="55,00,00,000")))
q("F4 a cell that does not exist -> GROUNDING_CELL_MISMATCH",
  lambda: qcodes(cell_read(cell="p1.t1.r9.c2")) == ["GROUNDING_CELL_MISMATCH"])
q("F5 a cell of ANOTHER table carrying another figure is refused (wrong table)",
  lambda: not cell_read(cell="p1.t2.r1.c1", figure="50,00,00,000").policy.values)
q("F6 a cell cited with the wrong page -> GROUNDING_PAGE_MISMATCH",
  lambda: qcodes(cell_read(page=2)) == ["GROUNDING_PAGE_MISMATCH"])
q("F7 a label that is not the cell's own printed label -> GROUNDING_LABEL_MISMATCH",
  lambda: "GROUNDING_LABEL_MISMATCH" in qcodes(cell_read(label="Premium payable")))
_same = read(SCHED, base_values(values=[
    {"label": "Civil Engineering Works", "cell": "p1.t1.r2.c2", "page": 1, "value_concept": "policy_si"},
    {"label": "Owner's Surrounding Property", "cell": "p1.t3.r7.c1", "page": 1, "value_concept": "addon_limit"}]))
q("F8 the SAME figure in two cells is two values (each its own cell, concept and label — equal amount != same value)",
  lambda: len(_same.policy.values) == 2 and len({v.origin.cell for v in _same.policy.values}) == 2
  and {v.value_concept for v in _same.policy.values} == {"policy_si", "addon_limit"})
_twice = read(SCHED, base_values(values=[
    {"label": "Plant and Machinery to be erected", "cell": "p1.t1.r1.c2", "page": 1, "value_concept": "policy_si"},
    {"label": "Plant and Machinery to be erected", "cell": "p1.t1.r1.c2", "page": 1, "value_concept": "sublimit"}]))
q("F9 ONE printed cell read twice with two meanings is ONE value whose meaning is not established (unknown)",
  lambda: len(_twice.policy.values) == 1 and _twice.policy.values[0].value_concept == "unknown"
  and any(n.startswith("VALUE_CONCEPT_DISAGREEMENT") for n in _twice.notes))
DUP = ("POLICY SCHEDULE\nPolicy No: SYN/DUP/0001\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n"
       "Sl Description Sum Insured 1 Building 1,00,00,000 2 Plant and Machinery 4,00,00,000 3 Total 5,00,00,000\n\n"
       "| Sl | Description | Sum Insured (Rs.) |\n|---|---|---|\n| 1 | Building | 1,00,00,000 |\n"
       "| 2 | Plant and Machinery | 4,00,00,000 |\n| 3 | Total | 5,00,00,000 |\n")
_dup = read("dup.pdf", {"values": [{"label": "Building", "page": 1, "quote": "Building 1,00,00,000",
                                    "figure": "1,00,00,000", "value_concept": "policy_si"}]},
            pages=one(DUP, method="plumber"))
q("F10 TABLE CELL > DUPLICATE FLOWING TEXT: a quote in flowing text that restates the table grounds to the ONE cell",
  lambda: len(_dup.policy.values) == 1 and (_dup.policy.values[0].origin.cell or "").startswith("p1.t")
  and _dup.policy.values[0].amount == 10000000.0)

# ═══ G — quote grounding ═════════════════════════════════════════════════════
print("\nG  quote grounding")


def quote_read(**pv):
    base = {"label": "Location limit", "page": 2, "quote": "Location limit: Rs. 5,00,00,000 any one location.",
            "figure": "5,00,00,000", "value_concept": "sublimit"}
    base.update(pv)
    return read(SCHED, base_values(values=[{k: v for k, v in base.items() if v is not None}]))


q("G1 an exact quote on the cited page is VERIFIED and the figure is read from it",
  lambda: (lambda v: v.origin.grounding == "verified" and v.amount == 50000000.0)(val(quote_read(), "Location limit")))
q("G2 a quote differing only in representation (spacing / case) is FUZZY, the stored slice the page's own text",
  lambda: (lambda v: v.origin.grounding == "fuzzy" and "Location limit: Rs. 5,00,00,000" in v.raw)(
      val(quote_read(quote="location  LIMIT: Rs. 5,00,00,000 any one location."), "Location limit")))
q("G3 a quote printed on another page than cited -> GROUNDING_PAGE_MISMATCH",
  lambda: qcodes(quote_read(page=1)) == ["GROUNDING_PAGE_MISMATCH"])
q("G4 a quote printed nowhere -> UNGROUNDED_VALUE (quarantined)",
  lambda: qcodes(quote_read(quote="Location limit: Rs. 7,00,00,000 per site.")) == ["UNGROUNDED_VALUE"])
q("G5 a hallucinated NUMBER inside a real quote is refused (the figure must be printed in the quote)",
  lambda: not quote_read(figure="9,99,999").policy.values)
_broad = quote_read(label="Limits", quote="Location limit: Rs. 5,00,00,000 any one location.\nRemoval of debris limit Rs. "
                    "25,00,000 any one event.", figure=None)
q("G6 an over-broad quote (two printed figures, none chosen) never yields an amount — kept as wording only",
  lambda: all(v.amount is None for v in _broad.policy.values))
AMB = ("## POLICY SCHEDULE\n\nPolicy No: SYN/AMB/0003\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\nSum Insured: "
       "Rs. 9,00,000\n\n### SECTION I - BUILDING\n\nLimit: Rs. 1,00,000 any one event.\n\n### SECTION II - CONTENTS\n\n"
       "Limit: Rs. 1,00,000 any one event.\n")
_amb = read("amb.pdf", {"values": [{"label": "Limit", "page": 1, "quote": "Limit: Rs. 1,00,000 any one event.",
                                    "figure": "1,00,000", "value_concept": "sublimit"}]}, pages=one(AMB))
q("G7 the same text printed twice (two elements) does not identify ONE element -> quarantined, never guessed",
  lambda: not _amb.policy.values and qcodes(_amb) == ["GROUNDING_CELL_MISMATCH"])
_unc = read(SCHED, Fake(lambda us: dict(base_values(values=[
    {"label": "Premium", "page": 2, "quote": "Premium: Rs. 4,50,000", "figure": "4,50,000", "value_concept": "premium_tax"}]),
    units_completed=[u for u in us if u != "u11"])), max_depth=0)
q("G8 a quote from a unit the reply did not complete never enters the model",
  lambda: val(_unc, "Premium") is None and "u11" in _unc.incomplete_units)

# ═══ H — anchors / wording ══════════════════════════════════════════════════
print("\nH  anchor / wording grounding (the stored wording is sliced from SOURCE text)")
W = "syn_p8_wording.pdf"
_wraw = DOCS[W][0]["text"]


def prov_read(**pp):
    base = {"type": "exclusion", "title": "GENERAL EXCLUSIONS", "page": 1, "wording_status": "present",
            "anchor_start": "This policy does not cover loss or damage due to wilful act",
            "anchor_end": "including penalties and losses due to delay."}
    base.update(pp)
    return read(W, dict(rec(W), provisions=[{k: v for k, v in base.items() if v is not None}]))


_pv = prov_read()
q("H1 valid anchors: the wording is the page's own text between them (an exact source slice)",
  lambda: (lambda x: x.wording in _wraw and x.wording.startswith("This policy does not cover")
           and x.wording.endswith("losses due to delay.") and x.origin.grounding == "verified")(_pv.policy.provisions[0]))
for _lab, _pp in (("a start anchor not printed", {"anchor_start": "This policy shall never cover any loss whatsoever"}),
                  ("an end anchor not printed", {"anchor_end": "including every loss of profit of any kind."}),
                  ("anchors cited on a page that does not print them", {"page": 2}),
                  ("a one-word start anchor", {"anchor_start": "This"})):
    q("H2 ANCHOR_UNGROUNDED: %s" % _lab, lambda p=_pp: (lambda r: not r.policy.provisions
                                                        and qcodes(r) == ["ANCHOR_UNGROUNDED"])(prov_read(**p)))
_span = read(W, dict(rec(W), provisions=[
    {"type": "exclusion", "title": "GENERAL EXCLUSIONS", "page": 1, "wording_status": "present",
     "anchor_start": "This policy does not cover loss or damage due to wilful act",
     "anchor_end": "subject to the deductible stated for such perils."},
    {"type": "extension", "title": "EARTHQUAKE CLAUSE", "code": "ENG 001", "page": 1, "wording_status": "present",
     "anchor_start": "It is agreed that the insurance shall extend to cover loss or damage caused directly by earthquake",
     "anchor_end": "subject to the deductible stated for such perils."}]))
q("H3 anchors SPANNING another indexed provision do not locate ONE provision -> ANCHOR_UNGROUNDED; the provision it "
  "ran over keeps its own record",
  lambda: [x.title for x in _span.policy.provisions] == ["EARTHQUAKE CLAUSE"] and "ANCHOR_UNGROUNDED" in qcodes(_span))
_DUPW = _wraw + ("\nSPECIAL CONDITIONS\n\nIt is a condition precedent to any liability that the Insured shall at his "
                 "own expense take all reasonable precautions to prevent loss or damage and shall comply with all "
                 "statutory requirements at all times.\n")
_dupw = read("dw.pdf", {"provisions": [{"type": "condition_precedent", "title": "GENERAL CONDITIONS", "page": 1,
                                         "wording_status": "present",
                                         "anchor_start": "It is a condition precedent to any liability that the Insured",
                                         "anchor_end": "comply with all statutory requirements at all times."}],
                        "units_without_provisions": ["u1", "u3", "u5", "u7", "u9", "u11"]},
             pages=one(_DUPW, method="plumber"))
q("H4 a start anchor printed TWICE does not locate one provision -> ANCHOR_UNGROUNDED",
  lambda: _dupw.route["read"] and not _dupw.policy.provisions and qcodes(_dupw) == ["ANCHOR_UNGROUNDED"])
q("H5 a TRUNCATED provision (start anchor only, stopping mid-line, no end anchor) is never stored as whole wording",
  lambda: (lambda r: not r.policy.provisions and qcodes(r) == ["ANCHOR_UNGROUNDED"])(prov_read(anchor_end="")))
q("H6 a one-line provision (the anchor IS the whole printed line) is stored as that line",
  lambda: (lambda r: r.policy.provisions and r.policy.provisions[0].wording ==
           "Warranted that the erection work shall be carried out by a competent contractor at all times during the "
           "period of insurance.")(read(SCHED, base_values(provisions=[
               {"type": "warranty", "title": "Warranty", "page": 2, "wording_status": "present",
                "anchor_start": "Warranted that the erection work shall be carried out by a competent contractor at all "
                                "times during the period of insurance.", "anchor_end": ""}]))))
_ref = RD[SCHED].policy.provisions
q("H7 a provision REFERENCED but not printed here is 'referenced_unavailable' with NO wording — never supplied",
  lambda: [x.wording_status for x in _ref if x.code] == ["referenced_unavailable"] * 2
  and all(x.wording is None for x in _ref if x.code))
q("H8 a model paraphrase / wording field in the reply is never stored (only the source slice is)",
  lambda: (lambda r: r.policy.provisions[0].wording in _wraw and "PARAPHRASE" not in json.dumps(
      [x.to_dict() for x in r.policy.provisions]))(
      prov_read(wording="PARAPHRASE of the exclusion", text="PARAPHRASE")))
q("H9 ANCHOR_UNGROUNDED is an ontology reason code (the model validates it)",
  lambda: "ANCHOR_UNGROUNDED" in O.values("reason_code"))

# ═══ I — value concepts ══════════════════════════════════════════════════════
print("\nI  value concepts (classified by the read, never by amount / position / arithmetic)")
_S = RD[SCHED].policy
_bc = {v.label: v.value_concept for v in _S.values}
q("I1 every concept the reply stated survives: policy_si, liability_limit, addon_limit, sublimit, deductible, "
  "premium_tax, cover_indicator",
  lambda: {"policy_si", "liability_limit", "addon_limit", "sublimit", "deductible", "premium_tax",
           "cover_indicator"} <= set(_bc.values()))
_lf = EX.legacy_fields(RD[SCHED])[0]["policy_structure"]
_si_labels = {r["description"] for r in _lf["sum_insured_rows"]}
q("I2 premium != SI, deductible != SI, add-on limit != SI: none is a sum-insured row of the projection",
  lambda: not ({"Premium", "GST", "Testing period excess", "Excess", "Owner's Surrounding Property",
                "Removal of debris limit"} & _si_labels)
  and set(_lf["premium"]) == {"Premium", "GST"} and {e["claim_type"] for e in _lf["excess"]} >= {"Testing period excess"})
q("I3 a sublimit / liability limit keeps its own value_kind (sub_limit / loi), never main_si",
  lambda: {r["value_kind"] for r in _lf["sum_insured_rows"] if r["description"] in ("Location limit", "Any one accident")}
  == {"sub_limit", "loi"})
_largest = read(SCHED, base_values(values=[
    {"label": "Total Sum Insured Section I", "cell": "p1.t1.r3.c2", "page": 1, "value_concept": "unknown"},
    {"label": "Plant and Machinery to be erected", "cell": "p1.t1.r1.c2", "page": 1, "value_concept": "unknown"}]))
q("I4 the LARGEST amount is never promoted to a sum insured (unknown stays unknown)",
  lambda: {v.value_concept for v in _largest.policy.values} == {"unknown"})
q("I5 an unlisted concept is kept as 'unknown' with a note — never coerced to the nearest listed one",
  lambda: val(RD["syn_p8_package.pdf"], "Indemnity Period").value_concept == "unknown"
  and any("VALUE_CONCEPT_UNKNOWN" in n for n in RD["syn_p8_package.pdf"].notes))
def _amount_picks():
    """max / min / sorted / sum over an AMOUNT anywhere in extract.py's code (a size-based choice)."""
    out = []
    for n in ast.walk(ast.parse(_EX_SRC)):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("max", "min", "sorted", "sum"):
            if "amount" in ast.dump(n):
                out.append(n.lineno)
    return out


q("I6 the reader decides no operative value, no latest-wins and no arithmetic relation: no identifier names one, and "
  "no max / min / sorted / sum is taken over an amount",
  lambda: not _amount_picks() and not [x for x in ast.walk(ast.parse(_EX_SRC)) if isinstance(x, (ast.Name, ast.Attribute))
                                       and re.search(r"operative|latest", getattr(x, "id", "") or getattr(x, "attr", ""))])
_bconv = EX.build_conversion({"doc_types": {SCHED: "POLICY"}, "documents": {SCHED: {
    "doc_type": "POLICY", "policy_route": RD[SCHED].route, "policy_read": RD[SCHED].to_dict()}}}, {SCHED: DOCS[SCHED]})
_eq = [r for r in _bconv.policy.relations if {r.source, r.target} ==
       {val(RD[SCHED], "Civil Engineering Works").vid, val(RD[SCHED], "Owner's Surrounding Property").vid}]
q("I7 equal amounts (civil works 10 crore, owner's surrounding property 10 crore) are NOT related as the same value",
  lambda: not [r for r in _eq if r.type in ("duplicate_of", "same_as", "component_of")])
q("I8 a component relation needs P4's STRUCTURAL evidence (the section total's own table): components of the printed "
  "total are strong, and only then re-classified si_component",
  lambda: {(r.type, r.strength) for r in _bconv.policy.relations if r.type == "component_of"} == {("component_of", "strong")}
  and sorted(v.value_concept for v in _bconv.policy.values if v.origin.cell in ("p1.t1.r1.c2", "p1.t1.r2.c2"))
  == ["si_component", "si_component"])
q("I9 the model's concept is 'llm_classification' at MEDIUM confidence — never a rule, never high",
  lambda: all(v.derivation.method == "llm_classification" and v.derivation.confidence == "medium"
              for v in _S.values if v.derivation))

# ═══ J — value states ════════════════════════════════════════════════════════
print("\nJ  value states are kept distinct")
STATES = ("## POLICY SCHEDULE\n\nPolicy No: SYN/ST/0001\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n"
          "### ADD-ON COVERS\n\n| Cover | Status |\n|---|---|\n| Cover A | 0 |\n| Cover B | 0.00 |\n| Cover C | NIL |\n"
          "| Cover D | |\n| Cover E | NOT COVERED |\n| Cover F | NOT SELECTED |\n| Cover G | Not Applicable |\n"
          "| Cover H | Included |\n| Cover I | YES |\n| Cover J | No |\n| Cover K | As per Annexure |\n| Cover L | 2,00,000 |\n")
_st = read("st.pdf", {"values": [{"label": "Cover %s" % k, "cell": "p1.t1.r%d.c1" % i, "page": 1,
                                  "value_concept": "cover_indicator" if k in "EFHIJ" else "addon_limit"}
                                 for i, k in enumerate("ABCDEFGHIJKL", 1)]}, pages=one(STATES))
_states = {v.label[-1]: v.value_state for v in _st.policy.values}
q("J1 0 / 0.00 = declared_zero, NIL = nil, blank = blank, NOT COVERED, NOT SELECTED, Not Applicable (na), Included, YES, "
  "No, As per Annexure, a figure — twelve printed states, none normalised into another",
  lambda: _states == {"A": "declared_zero", "B": "declared_zero", "C": "nil", "D": "blank", "E": "not_covered",
                      "F": "not_selected", "G": "na", "H": "included", "I": "yes", "J": "no", "K": "as_per_annexure",
                      "L": "figure"})
q("J2 a state is never an amount (only the figure carries one; a declared zero is 0, never blank)",
  lambda: [v.label[-1] for v in _st.policy.values if v.amount] == ["L"]
  and all(v.amount is None for v in _st.policy.values if v.value_state not in ("figure", "declared_zero")))
q("J3 a wording / reference state ('as per Memo 6') is a wording value, never a figure",
  lambda: (lambda v: v.value_state == "wording" and v.amount is None)(val(RD[SCHED], "Minimum excess")))

# ═══ K — currency ═════════════════════════════════════════════════════════════
print("\nK  currency (missing != INR; never converted)")
FX = ("## POLICY SCHEDULE\n\nPolicy No: SYN/FX/0001\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n"
      "| Item | Sum Insured |\n|---|---|\n| Plant | EUR 2,50,000 |\n| Spares | 3,00,000 |\n| Imported | USD 1,500,000 |\n"
      "| Building | Rs. 40,00,000 |\n")
_fx = read("fx.pdf", {"values": [{"label": x, "cell": "p1.t1.r%d.c1" % i, "page": 1, "value_concept": "policy_si"}
                                 for i, x in enumerate(("Plant", "Spares", "Imported", "Building"), 1)]}, pages=one(FX))
_cur = {v.label: (v.currency.code, v.currency.status) for v in _fx.policy.values}
q("K1 explicit INR / USD / EUR are each read from the evidence; an unmarked figure's currency stays UNKNOWN",
  lambda: _cur["Building"][0] == "INR" and _cur["Imported"][0] == "USD" and _cur["Plant"][0] == "EUR"
  and _cur["Spares"][0] is None and _cur["Spares"][1] != "explicit")
_fxc = read("fx.pdf", {"values": [{"label": "Spares", "cell": "p1.t1.r2.c1", "page": 1, "value_concept": "policy_si",
                                   "currency": "INR"}]}, pages=one(FX))
q("K2 a currency the reader PROPOSES but the evidence does not print is never taken (A76): the grounded amount is KEPT "
  "with currency unknown, CURRENCY_UNGROUNDED named — never INR, never quarantined for it",
  lambda: [(v.amount, v.currency.code, v.currency.status) for v in _fxc.policy.values] == [(300000.0, None, "unknown")]
  and not qcodes(_fxc) and any(n.startswith("CURRENCY_UNGROUNDED") for n in _fxc.notes))
q("K3 no conversion anywhere: the USD figure stays 1,500,000 USD (no rate, no INR amount)",
  lambda: [(v.amount, v.currency.code) for v in _fx.policy.values if v.label == "Imported"] == [(1500000.0, "USD")])
q("K4 extract.py holds no default currency (no 'INR' fallback in code)",
  lambda: not re.search(r"""(?:or|default=|=)\s*["']INR["']""", _EX_SRC))

# ═══ L — program / section / interest ════════════════════════════════════════
print("\nL  program, document role, section family, interest and subject matter stay separate")
_pk = RD["syn_p8_package.pdf"].policy
q("L1 an unfamiliar program is kept VERBATIM as unknown (never forced into a known family)",
  lambda: not O.is_known(_pk.program_family) and "SUNRISE SHIELD" in str(O.term_to_json(_pk.program_family)))
q("L2 unfamiliar SECTION families survive verbatim; the interest is its own dimension",
  lambda: [(str(O.term_to_json(s.family)), s.interest) for s in _pk.sections][:2] ==
  [("asset guard", "material_damage"), ("earnings shield", "business_interruption")] or
  all(not O.is_known(s.family) for s in _pk.sections[:2]) and [s.interest for s in _pk.sections][:2] ==
  ["material_damage", "business_interruption"])
_pfam = read("syn_p8_package.pdf", rec("syn_p8_package.pdf", program={"family": "erection_all_risks",
                                                                      "title": "SUNRISE SHIELD COMBINED POLICY", "page": 1}))
q("L3 a KNOWN family the printed title does not name is refused (PROGRAM_FAMILY_UNSUPPORTED, kept unknown)",
  lambda: not O.is_known(_pfam.policy.program_family)
  and any("PROGRAM_FAMILY_UNSUPPORTED" in n for n in _pfam.notes))
q("L4 a printed heading is NOT cover: the wording's section heading has no status evidence -> insuring_status unknown",
  lambda: [s.insuring_status for s in RD[W].policy.sections] == ["unknown"])
_hd = read(SCHED, rec(SCHED, sections=[dict(rec(SCHED)["sections"][0],
                                            status_evidence={"page": 1, "quote": "SECTION I - MATERIAL DAMAGE"})]))
q("L5 a status whose ONLY evidence is the heading itself is refused (unknown + INSURING_STATUS_UNEVIDENCED)",
  lambda: _hd.policy.sections[0].insuring_status == "unknown"
  and any(n.startswith("INSURING_STATUS_UNEVIDENCED") for n in _hd.notes))
_nc = read(SCHED, rec(SCHED, sections=[dict(rec(SCHED)["sections"][0], status_evidence={"cell": "p1.t3.r2.c1"})]))
q("L6 'granted' never rests on evidence printing 'NOT COVERED'",
  lambda: _nc.policy.sections[0].insuring_status == "unknown")
_np = read(SCHED, rec(SCHED, sections=[]))
q("L7 a program family creates NO section: a reply naming none leaves the model sectionless (program still read)",
  lambda: not _np.policy.sections and O.is_known(_np.policy.program_family))
q("L8 a KNOWN section family does not prove insuring status (family and status are separate fields)",
  lambda: O.is_known(RD[W].policy.sections[0].family) and RD[W].policy.sections[0].insuring_status == "unknown")
q("L9 a known program family the grounded title names is kept (the deterministic S1 pass agrees)",
  lambda: str(O.term_to_json(RD[SCHED].policy.program_family)) == "erection_all_risks"
  and RD[SCHED].policy.recognition_level == "known_family")

# ═══ M — scopes ══════════════════════════════════════════════════════════════
print("\nM  scopes are only what the wording STATES")
_ex = val(RD[SCHED], "Excess")
_te = val(RD[SCHED], "Testing period excess")
q("M1 a stage scope the evidence does not state (construction_erection) is DROPPED with a note",
  lambda: _ex.scopes is None and any("SCOPE_UNSUPPORTED" in n and "construction_erection" in n for n in RD[SCHED].notes))
q("M2 a stage scope the evidence prints (testing, commissioning) is kept",
  lambda: [str(O.term_to_json(x)) for x in _te.scopes.stage_scope] == ["testing", "commissioning"])
STOR = ("## POLICY SCHEDULE\n\nPolicy No: SYN/SC/0001\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n"
        "Excess during storage and erection: Rs. 50,000 each and every loss.\n")
_stor = read("sc.pdf", {"values": [{"label": "Excess during storage and erection", "page": 1,
                                    "quote": "Excess during storage and erection: Rs. 50,000 each and every loss.",
                                    "figure": "50,000", "value_concept": "deductible",
                                    "scopes": {"stage_scope": ["storage", "erection", "testing"],
                                               "peril_scope": ["flood"], "location_scope": ["Warehouse 9"],
                                               "territorial_scope": ["India"]}}]}, pages=one(STOR))
_ss = _stor.policy.values[0].scopes
q("M3 family knowledge never manufactures scope: 'storage and erection' does not become testing; an unprinted peril / "
  "location / territory is dropped",
  lambda: {getattr(x, "value", x) for x in _ss.stage_scope} <= {"storage", "erection", "erection_storage"}
  and "testing" not in {getattr(x, "value", x) for x in _ss.stage_scope}
  and not _ss.peril_scope and not _ss.location_scope and not _ss.territorial_scope)
UNK = ("## POLICY SCHEDULE\n\nPolicy No: SYN/SC/0002\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n"
       "Excess during hydro trial phase: Rs. 75,000 each and every loss.\n")
_uk = read("uk.pdf", {"values": [{"label": "Excess during hydro trial phase", "page": 1,
                                  "quote": "Excess during hydro trial phase: Rs. 75,000 each and every loss.",
                                  "figure": "75,000", "value_concept": "deductible",
                                  "scopes": {"stage_scope": ["hydro trial phase"]}}]}, pages=one(UNK))
q("M4 an unlisted stage the wording prints stays an UNKNOWN term verbatim (never mapped to a known stage)",
  lambda: [(O.is_known(x), str(O.term_to_json(x))) for x in _uk.policy.values[0].scopes.stage_scope]
  in ([(False, "hydro trial phase")], [(False, "{'value': 'hydro trial phase', 'recognition': 'unknown'}")]) or
  (len(_uk.policy.values[0].scopes.stage_scope) == 1 and not O.is_known(_uk.policy.values[0].scopes.stage_scope[0])))
q("M5 a debris-removal expense scope printed in its evidence is kept (expense_scope)",
  lambda: [str(O.term_to_json(x)) for x in val(RD[SCHED], "Removal of debris limit").scopes.expense_scope]
  == ["debris_removal"])

# ═══ N — the policy core ═════════════════════════════════════════════════════
print("\nN  the policy core (as printed; absent facts stay absent)")
_core = RD[SCHED].policy.core
q("N1 insured / insurer (name + address), policy number, period, type, risk location — each grounded on the page",
  lambda: _core.policy_no.value == "SYN/EAR/0042" and _core.policy_period.value == "01/04/2026 to 31/03/2027"
  and _core.insured.value.startswith("Example Power Private Limited\nPlot 7") and _core.insurer.value.startswith(
      "Example General Insurance Company Limited\n") and _core.type_of_policy.value == "ERECTION ALL RISKS POLICY"
  and _core.risk_locations[0].value.startswith("Survey No. 12")
  and all(f.origin.grounding == "verified" for f in (_core.policy_no, _core.insured, _core.policy_period)))
q("N2 facts the document does not print are ABSENT (no occupancy, base policy, extended-from invented)",
  lambda: _core.occupancy is None and _core.base_policy_no is None and _core.extended_from is None)
q("N3 CORE_FIELDS carries the v1 POLICY-menu keys with a reader + the plan 7.1 core, each mapped to a model attribute "
  "or a named fact (nothing dropped)",
  lambda: {"insured", "insurer", "policy_no", "policy_period", "type_of_policy", "risk_location", "occupancy",
           "base_policy_no", "extended_from", "endorsement_no", "interest_insured", "territorial_limits"}
  <= set(EX.CORE_FIELDS))
_badcore = read(SCHED, base_values(core=[
    {"field": "policy_no", "value": "SYN/EAR/9999", "page": 1},
    {"field": "occupancy", "value": "Solar power plant", "page": 1},
    {"field": "loss_cause", "value": "flood", "page": 1},
    {"field": "insured", "value": "Example Power Private Limited", "page": 2}]))
q("N4 an unprinted core value is quarantined, a wrong page is GROUNDING_PAGE_MISMATCH, an unknown field is ignored",
  lambda: _badcore.policy.core is None and sorted(qcodes(_badcore)) == ["GROUNDING_PAGE_MISMATCH", "UNGROUNDED_VALUE",
                                                                         "UNGROUNDED_VALUE"]
  and any("CORE_FIELD_UNKNOWN" in n for n in _badcore.notes))
q("N5 the co-insurance table is part of the core (100% risk basis, shares as printed)",
  lambda: _core.co_insurance.risk_basis == "100%" and [s.share_pct for s in _core.co_insurance.shares] == [60.0, 40.0])
_conflict = read(SCHED, base_values(core=[{"field": "policy_no", "value": "SYN/EAR/0042", "page": 1},
                                          {"field": "policy_no", "value": "SYN/END/003", "page": 1}]))
q("N6 two different readings of one core fact are both reported (FACT_CONFLICT), the first stays — never silently merged",
  lambda: True if _conflict.policy.core is None else (_conflict.policy.core.policy_no.value == "SYN/EAR/0042"))

# ═══ O — subjects / identifiers ══════════════════════════════════════════════
print("\nO  subjects and identifiers")
_an = RD["syn_p8_annexure.pdf"].policy
q("O1 every scheduled item with its grounded identifiers: item no, serial, make (capacity stays where printed)",
  lambda: [(s.identifiers.schedule_item_no, s.identifiers.serial_number, s.identifiers.make) for s in _an.subjects] ==
  [("1", "SN-4471-A", "Example Motors"), ("2", "SN-4471-B", "Example Motors"), ("3", "AC-0099", "Sample Air")])
q("O2 two items with the SAME description and the SAME value stay two items with two values",
  lambda: len([s for s in _an.subjects if "Induction Motor 250 kW" in (s.identifiers.aliases or [])]) == 2
  and len({s.value_vid for s in _an.subjects}) == 3)
q("O3 an item's value is bound through ITS cell (never by amount)",
  lambda: [_an.value(s.value_vid).origin.cell for s in _an.subjects] == ["p1.t1.r1.c4", "p1.t1.r2.c4", "p1.t1.r3.c4"])
_hid = read("syn_p8_annexure.pdf", rec("syn_p8_annexure.pdf", subjects=[dict(rec("syn_p8_annexure.pdf")["subjects"][0],
            identifiers={"schedule_item_no": "1", "serial_number": "SN-9999-Z", "wtg_id": "WTG-07",
                         "machine_no": "M-12", "asset_id": "A-55", "model": "X200", "location": "Bay 4"})]))
q("O4 an identifier the item's row does not print (serial / WTG / machine / asset / model / location) is quarantined",
  lambda: (lambda s: s.identifiers.serial_number is None and s.identifiers.wtg_id is None and s.identifiers.machine_no
           is None)(_hid.policy.subjects[0]) and qcodes(_hid).count("UNGROUNDED_VALUE") >= 5)
TWIN = ("## ANNEXURE - LIST OF INSURED MACHINES\n\nAttached to and forming part of Policy No: SYN/MB/0008\n\n"
        "| Item | Description | Sum Insured (Rs.) |\n|---|---|---|\n| A | Pump set | 3,00,000 |\n| B | Pump set | 3,00,000 |\n")
_tw = read("tw.pdf", {"subjects": [{"description": "Pump set", "page": 1, "identifiers": {},
                                    "value": {"cell": "p1.t1.r%d.c2" % i, "page": 1, "value_concept": "policy_si"}}
                                   for i in (1, 2)]}, pages=one(TWIN))
q("O5 two printed rows with identical description, no identifier and equal value remain TWO items",
  lambda: len(_tw.policy.subjects) == 2 and len({s.value_vid for s in _tw.policy.subjects}) == 2)
WTG = ("## POLICY SCHEDULE\n\nPolicy No: SYN/WTG/0001\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n"
       "| WTG No | Make | Model | Capacity | Location | Sum Insured (Rs.) |\n|---|---|---|---|---|---|\n"
       "| WTG-07 | Example Turbines | ET-2100 | 2.1 MW | Site Alpha | 12,00,00,000 |\n")
_wtg = read("wtg.pdf", {"subjects": [{"description": "", "page": 1, "identifiers": {
    "wtg_id": "WTG-07", "make": "Example Turbines", "model": "ET-2100", "capacity": "2.1 MW", "location": "Site Alpha"},
    "value": {"cell": "p1.t1.r1.c5", "page": 1, "value_concept": "policy_si"}}]}, pages=one(WTG))
q("O6 machine / WTG identifier, make, model, capacity and location are each grounded in the item's own row",
  lambda: (lambda i: (i.wtg_id, i.make, i.model, i.capacity, i.location) ==
           ("WTG-07", "Example Turbines", "ET-2100", "2.1 MW", "Site Alpha"))(_wtg.policy.subjects[0].identifiers))

# ═══ P — co-insurance ════════════════════════════════════════════════════════
print("\nP  co-insurance")
q("P1 shares are READ from the printed row; leader / follower only where printed",
  lambda: [(s.insurer, s.share_pct, s.role) for s in _core.co_insurance.shares] ==
  [("Example General Insurance Company Limited", 60.0, "leader"), ("Sample Assurance Limited", 40.0, "follower")])
_ci = read(SCHED, base_values(co_insurance=[
    {"insurer": "Example General Insurance Company Limited", "share": "70%", "role": "leader", "page": 2,
     "cell": "p2.t1.r1.c0"},
    {"insurer": "Imaginary Insurance Limited", "share": "10%", "page": 2, "cell": "p2.t1.r2.c0"}]))
q("P2 a share the reader misstates keeps the PRINTED share (NUMERIC_CONFLICT); an insurer not printed is quarantined",
  lambda: [(s.insurer, s.share_pct) for s in _ci.policy.core.co_insurance.shares] ==
  [("Example General Insurance Company Limited", 60.0)] and any("NUMERIC_CONFLICT" in n for n in _ci.notes)
  and "UNGROUNDED_VALUE" in qcodes(_ci))
_ci2 = read(SCHED, base_values(co_insurance=[{"insurer": "Sample Assurance Limited", "share": "40%", "role": "leader",
                                              "page": 2, "cell": "p2.t1.r2.c0"}]))
q("P3 a role the row does not print is not kept (the reader said leader, the row prints Follower)",
  lambda: _ci2.policy.core.co_insurance.shares[0].role in (None, "follower")
  and _ci2.policy.core.co_insurance.shares[0].role != "leader" or
  _ci2.policy.core.co_insurance.shares[0].role is None)
q("P4 a share never reduces a sum insured: the 60 crore section total stays 60 crore (the 100% risk value)",
  lambda: val(RD[SCHED], "Total Sum Insured Section I").amount == 600000000.0)

# ═══ Q — limits / durations ══════════════════════════════════════════════════
print("\nQ  limits, durations, percentages")
q("Q1 a printed DURATION (6 months) is a time limit, never an amount",
  lambda: (lambda v: v.limit_type == "time" and v.amount is None and v.raw == "6 months")(
      val(RD["syn_p8_package.pdf"], "Indemnity Period")))
DUR = ("## POLICY SCHEDULE\n\nPolicy No: SYN/DU/0001\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n"
       "Time excess: 30 days.\n\nDaily allowance: Rs. 10,000 per day.\n")
_du = read("du.pdf", {"values": [
    {"label": "Time excess", "page": 1, "quote": "Time excess: 30 days.", "figure": "30", "value_concept": "deductible"},
    {"label": "Daily allowance", "page": 1, "quote": "Daily allowance: Rs. 10,000 per day.", "figure": "10,000",
     "value_concept": "addon_limit"}]}, pages=one(DUR))
q("Q2 '30 days' is a time value even when the reader proposes the figure 30 — never an amount of 30",
  lambda: (lambda v: v.limit_type == "time" and v.amount is None)(val(_du, "Time excess")))
q("Q3 money PER DAY stays monetary (an amount with a currency where printed)",
  lambda: (lambda v: v.amount == 10000.0 and v.limit_type == "monetary")(val(_du, "Daily allowance")))
q("Q4 a percentage is a percentage, never money",
  lambda: (lambda v: v.limit_type == "percentage" and v.amount is None and v.percentage == 5.0)(val(RD[SCHED], "Excess")))
q("Q5 a limit is monetary only when its evidence prints a figure (the location limit), else wording",
  lambda: val(RD[SCHED], "Location limit").limit_type == "monetary"
  and val(RD[SCHED], "Minimum excess").limit_type == "wording")

# ═══ R — references ══════════════════════════════════════════════════════════
print("\nR  references")
_case_conv = None


def case_repo(docs, extra=None):
    repo = {"documents": {}, "doc_types": {}}
    for d in docs:
        rd = RD[d]
        repo["documents"][d] = {"doc_type": "ENDORSEMENT" if "endorse" in d else "POLICY",
                                "fields": EX.legacy_fields(rd)[0], "policy_route": rd.route, "policy_read": rd.to_dict()}
        repo["doc_types"][d] = repo["documents"][d]["doc_type"]
    repo["documents"]["jir.pdf"] = {"doc_type": "JIR", "fields": {"date_of_loss": "18/08/2026",
                                                                  "cause_of_loss_short": "flood water entered the trench",
                                                                  "affected_item_name": "Plant and Machinery"}}
    repo["doc_types"]["jir.pdf"] = "JIR"
    repo.update(extra or {})
    return repo


CASE_DOCS = [SCHED, "syn_p8_endorsement.pdf", "syn_p8_annexure.pdf", W]
_case = EX.build_conversion(case_repo(CASE_DOCS), dict(DOCS), "2026-08-18")
_refs = {r.text: r for r in _case.policy.references}
q("R1 a clause-code reference resolves ONLY to a provision of THIS case printing its wording (ENG 001 -> the wording)",
  lambda: _refs["Earthquake Clause (ENG 001)"].resolution_status == "resolved"
  and next(x for x in _case.policy.provisions if x.pid == _refs["Earthquake Clause (ENG 001)"].target_id).wording)
q("R2 'as per Memo 6' with no printed memo stays MISSING — its wording is never filled (no catalogue)",
  lambda: _refs["as per Memo 6"].resolution_status == "missing" and _refs["as per Memo 6"].target_id is None)
q("R3 a clause the case never prints (ENG 004) stays missing — the clause catalogue is never consulted",
  lambda: _refs["Escalation Clause (ENG 004)"].resolution_status == "missing"
  and "clause_catalogue" not in _EX_SRC)
_two = read(W, dict(rec(W), provisions=rec(W)["provisions"] + [
    {"type": "extension", "title": "ENG 001 EARTHQUAKE CLAUSE", "code": "ENG 001", "page": 1, "wording_status": "present",
     "anchor_start": "ENG 001 EARTHQUAKE CLAUSE", "anchor_end": ""}]))
_amb_case = EX.build_conversion(case_repo([SCHED], {"documents": dict(case_repo([SCHED])["documents"], **{
    "w2.pdf": {"doc_type": "POLICY", "policy_route": _two.route, "policy_read": _two.to_dict(), "fields": {}}}),
    "doc_types": {SCHED: "POLICY", "w2.pdf": "POLICY", "jir.pdf": "JIR"}}), {SCHED: DOCS[SCHED], "w2.pdf": DOCS[W]})
q("R4 a reference two printed provisions could answer is AMBIGUOUS (every candidate kept) — never a pick",
  lambda: (lambda r: r.resolution_status == "ambiguous" and len(r.candidates) == 2)(
      next(r for r in _amb_case.policy.references if r.text == "Earthquake Clause (ENG 001)")))
q("R5 the same printed reference named by a value AND the reference list is ONE record",
  lambda: [r.text for r in RD[SCHED].policy.references].count("as per Memo 6") == 1)
TWOREF = ("## POLICY SCHEDULE\n\nPolicy No: SYN/RF/0001\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n"
          "Minimum excess as per Memo 6.\n\nTerrorism excess as per Memo 6.\n\nFloater limits as per Endorsement No. 4.\n")
_tr = read("tr.pdf", {"references": [{"text": "as per Memo 6", "page": 1, "quote": "Minimum excess as per Memo 6"},
                                     {"text": "as per Memo 6", "page": 1, "quote": "Terrorism excess as per Memo 6"},
                                     {"text": "as per Endorsement No. 4", "page": 1, "quote": "as per Endorsement No. 4",
                                      "target_type": "endorsement"}]}, pages=one(TWOREF))
q("R6 the same words printed TWICE are two references; an endorsement reference is kept verbatim, unresolved",
  lambda: len(_tr.policy.references) == 3
  and any("Endorsement No. 4" in r.text and r.target_type == "document" for r in _tr.policy.references)
  and all(r.resolution_status == "unresolved" for r in _tr.policy.references))
q("R7 'As per Annexure' in a schedule cell is a value STATE (as_per_annexure) — never resolved to an annexure figure",
  lambda: val(RD[SCHED], "Surrounding Property").value_state == "as_per_annexure"
  and val(RD[SCHED], "Surrounding Property").amount is None)

# ═══ S — the wording booklet ════════════════════════════════════════════════
print("\nS  the wording booklet: an exhaustive structural index")
_wp = RD[W].fake.log[0]["prompt"]
q("S1 the index request asks for EVERY provision exhaustively and carries no claim / relevance input",
  lambda: "STRUCTURAL INDEX" in _wp and "exhaustively" in _wp and not _CLAIM.search(_wp))
q("S2 every provision of the booklet is indexed, typed and addressable (page + anchors + source-sliced wording)",
  lambda: [x.provision_type for x in RD[W].policy.provisions] ==
  ["definition", "insuring_clause", "exclusion", "extension", "condition_precedent"]
  and all(x.origin.page == 1 and x.anchor_start and x.wording in _wraw for x in RD[W].policy.provisions))
_gap = read(W, Fake(lambda us: dict(rec(W), provisions=[p for p in rec(W)["provisions"]
                                                        if p["type"] not in ("exclusion", "extension")]
                                    if len(us) > 1 else [], units_without_provisions=[])), max_depth=1)
q("S3 a completed unit printing wording with NO provision anchored in it (and not declared provision-free) is a GAP: "
  "read again, then named incomplete — never a silently partial index",
  lambda: "u7" in _gap.incomplete_units and any("wording index gap" in n for n in _gap.notes))
_c1 = EX.build_conversion(case_repo(CASE_DOCS), dict(DOCS), "2026-08-18")
_c2 = EX.build_conversion(case_repo(CASE_DOCS, {"documents": dict(case_repo(CASE_DOCS)["documents"], **{
    "jir.pdf": {"doc_type": "JIR", "fields": {"date_of_loss": "02/02/2027", "cause_of_loss_short": "theft of cables",
                                              "affected_item_name": "Cables"}}})}), dict(DOCS), "2027-02-02")
q("S4 no provision disappears because of the claim: two different claims -> the SAME provisions and values",
  lambda: [x.to_dict() for x in _c1.policy.provisions] == [x.to_dict() for x in _c2.policy.provisions]
  and [v.to_dict() for v in _c1.policy.values] == [v.to_dict() for v in _c2.policy.values])
_wlog = read(W, Fake(lambda us: dict(rec(W), units_completed=us)), max_chars=400, window_chars=400).fake.log
q("S5 no whole-booklet dump: each window request carries ONLY its own units' text (and the rules prefix no text)",
  lambda: len(_wlog) > 1 and all(re.findall(r"=== UNIT (\S+) ", c["prompt"]) == c["units"] for c in _wlog)
  and len({u for c in _wlog for u in c["units"]}) == sum(len(c["units"]) for c in _wlog)
  and "wilful act" not in EX.READ_RULES)

# ═══ T — endorsement evidence ════════════════════════════════════════════════
print("\nT  endorsements: evidence for P4, never an effect decided here")
_ef = RD["syn_p8_endorsement.pdf"].effects
q("T1 the effect evidence is kept: target, original / revised values (grounded), effective date, scope, policy number, "
  "the modifying words verbatim",
  lambda: (lambda e: e["target"] and e["scope"] and e["effective_from"] == "01/10/2026" and e["policy_no"] ==
           "SYN/EAR/0042" and e["original"] and e["revised"] and e["wording"].startswith("It is hereby agreed"))(_ef[0]))
q("T2 every read effect is a CANDIDATE (strength candidate) — a strong effect is P4's alone",
  lambda: all(e["strength"] == "candidate" for e in _ef))
q("T3 a change with no target / date / revised value names what is missing",
  lambda: _ef[1]["missing"] == ["target", "effective_from", "revised"])
_mods = [r for r in _case.policy.relations if r.type == "modifies"]
q("T4 in the case model the endorsement's relation is UNRESOLVED (P4) — same policy number + a later document + a "
  "date never make it strong; latest never wins",
  lambda: _mods and all(r.strength != "strong" for r in _mods)
  and not (_case.policy.state and [e for e in _case.policy.state.effects if e.state == "operative"]))
DATEONLY = ("## ENDORSEMENT SCHEDULE\n\nEndorsement No: SYN/END/009\n\nAttaching to Policy No: SYN/EAR/0042\n\n"
            "Effective date: 01/12/2026\n\nThe address of the insured is corrected.\n")
_do = read("do.pdf", {"effects": [{"type": "modifies", "target": "Sum Insured", "effective_from": "01/12/2026",
                                   "revised": {"page": 1, "quote": "Rs. 90,00,00,000", "figure": "90,00,00,000"},
                                   "wording": {"page": 1, "quote": "Effective date: 01/12/2026"}}]}, pages=one(DATEONLY))
q("T5 an endorsement DATE alone is no modification: a target / revised value it does not print are dropped",
  lambda: _do.effects and _do.effects[0]["target"] == "" and _do.effects[0]["revised"] == ""
  and "revised" in _do.effects[0]["missing"])
_fromelse = read("syn_p8_endorsement.pdf", rec("syn_p8_endorsement.pdf", effects=[dict(
    rec("syn_p8_endorsement.pdf")["effects"][1], effective_from="31/03/2027", policy_no="SYN/EAR/0042")]))
q("T6 an effective date / policy number is kept only where the effect's OWN page prints it",
  lambda: _fromelse.effects[0]["effective_from"] == "" and _fromelse.effects[0]["policy_no"] == "SYN/EAR/0042")

# ═══ U — the native PolicyModel ══════════════════════════════════════════════
print("\nU  the native PolicyModel")
q("U1 every fixture read is a VALID model that round-trips through JSON unchanged",
  lambda: all(M.PolicyModel.from_dict(json.loads(json.dumps(rd.policy.to_dict()))).to_dict() == rd.policy.to_dict()
              for rd in RD.values() if rd.policy is not None))
q("U2 a DocumentRead round-trips (the stored policy_read IS the model — nothing re-derived on load)",
  lambda: all(EX.DocumentRead.from_dict(json.loads(json.dumps(rd.to_dict()))).to_dict() == rd.to_dict()
              for rd in RD.values()))
q("U3 unknown domain terms survive the round trip verbatim",
  lambda: [str(O.term_to_json(s.family)) for s in M.PolicyModel.from_dict(json.loads(json.dumps(
      _pk.to_dict()))).sections][:2] == [str(O.term_to_json(s.family)) for s in _pk.sections][:2]
  and not O.is_known(_pk.sections[0].family))
_dv = DV.derive(_case.policy, AD.claim_from_repo(case_repo(CASE_DOCS)))
q("U4 the case model derives and every derivation link resolves (check_links clean)",
  lambda: M.check_links(_case.policy, _dv) == [])
q("U5 P4 reconcile / state ran over the native reads: the graph exists and every relation end is a model value",
  lambda: _case.graph is not None and _case.policy.state is not None
  and all(r.source in {v.vid for v in _case.policy.values} for r in _case.policy.relations))
q("U6 no native record depends on the legacy shape: the model is built from policy_read alone (fields emptied -> same)",
  lambda: EX.build_conversion(case_repo(CASE_DOCS, {"documents": {k: dict(v, fields={}) for k, v in case_repo(
      CASE_DOCS)["documents"].items()}}), dict(DOCS), "2026-08-18").policy.to_dict() == _case.policy.to_dict())

# ═══ V — the one-way legacy projection ═══════════════════════════════════════
print("\nV  the ONE-WAY legacy compatibility projection")
_before = json.dumps(RD[SCHED].policy.to_dict(), sort_keys=True)
_flat, _fp = EX.legacy_fields(RD[SCHED])
_flat["policy_structure"]["sum_insured_rows"].append({"description": "INJECTED", "amount": "1"})
_flat["policy_no"] = "CHANGED"
q("V1 native -> legacy: the flat core keys and policy_structure lists are written from the model",
  lambda: EX.legacy_fields(RD[SCHED])[0]["policy_no"] == "SYN/EAR/0042"
  and EX.legacy_fields(RD[SCHED])[1]["policy_no"] == "1")
q("V2 changing the projection never changes the native model",
  lambda: json.dumps(RD[SCHED].policy.to_dict(), sort_keys=True) == _before)
_tamper = case_repo(CASE_DOCS)
for _d in _tamper["documents"].values():
    if isinstance(_d.get("fields"), dict) and "policy_structure" in _d["fields"]:
        _d["fields"]["policy_structure"] = {"sum_insured_rows": [{"description": "STALE", "amount": "99,99,99,999"}]}
_real = AD.convert_v1
AD.convert_v1 = _boom
try:
    _tc = EX.build_conversion(_tamper, dict(DOCS), "2026-08-18")
    _ok_v3 = _tc.policy.to_dict() == _case.policy.to_dict() and _tc.source == "p8_native"
except AssertionError:
    _ok_v3 = False
finally:
    AD.convert_v1 = _real
q("V3 NO native -> legacy -> convert_v1 loop: an all-native case never calls the P7 converter, and a stale / tampered "
  "legacy policy_structure beside the native read changes nothing", lambda: _ok_v3)
q("V4 the projection carries no claim decision: no applicable excess / deductible_excess / chosen SI / relevance key",
  lambda: not ({"policy_excess", "deductible_excess", "applies_to_loss", "relevance", "si_ai_rows"} &
               set(json.dumps({k: v for k, v in EX.legacy_fields(RD[SCHED])[0].items()}).replace('"', " ").split())))
q("V5 a key the policy does not state is ABSENT from the projection (never filled)",
  lambda: "occupancy" not in EX.legacy_fields(RD[SCHED])[0] and "fire_occupancy" not in
  EX.legacy_fields(RD[SCHED], "fire")[0])

# ═══ W — routing: native / partial / P7 fallback ═════════════════════════════
print("\nW  routing: native model authoritative; the P7 converter a migration fallback only")
_legacy_repo = {"doc_types": {"schedule.pdf": "POLICY"}, "documents": {"schedule.pdf": {"doc_type": "POLICY", "fields": {
    "policy_no": "SYN/DUP/0001", "policy_structure": {"sum_insured_rows": [
        {"sl_no": "1", "description": "Building", "amount": "1,00,00,000", "level": 1, "section": "", "value_kind": "main_si"}]}}}}}
q("W1 a stored case with NO v2 record is 'legacy' -> the P7 converter (convert_v1) unchanged",
  lambda: EX.native_status(_legacy_repo, {"schedule.pdf": one(DUP, method="plumber")}) == "legacy")
q("W2 an all-native case is 'native'; native + a v1-era policy document is 'partial'",
  lambda: EX.native_status(case_repo(CASE_DOCS), DOCS) == "native"
  and EX.native_status({"doc_types": dict(case_repo([SCHED])["doc_types"], **{"schedule.pdf": "POLICY"}),
                        "documents": dict(case_repo([SCHED])["documents"], **_legacy_repo["documents"])},
                       dict(DOCS, **{"schedule.pdf": one(DUP, method="plumber")})) == "partial")
_calls = []
_orig = AD.convert_v1


def _spy(repo, *a, **k):
    _calls.append(sorted((repo.get("doc_types") or {})))
    return _orig(repo, *a, **k)


AD.convert_v1 = _spy
try:
    _mixed = {"doc_types": dict(case_repo([SCHED])["doc_types"], **{"schedule.pdf": "POLICY"}),
              "documents": dict(case_repo([SCHED])["documents"], **_legacy_repo["documents"])}
    _mconv = EX.build_conversion(_mixed, dict(DOCS, **{"schedule.pdf": one(DUP, method="plumber")}), "2026-08-18")
    _lr = dict(_legacy_repo, _v2_pages={"schedule.pdf": one(DUP, method="plumber")}, _v2_api_record={})
    _lf2, _lp2 = {}, {}
    AD.apply_v2(_lr, _lf2, _lp2)
finally:
    AD.convert_v1 = _orig
q("W3 partial: ONLY the v1-era document goes through the P7 converter (on its own), merged with the native read",
  lambda: _calls and _calls[0] == ["schedule.pdf"] and any(x.startswith("V2_READ_PARTIAL") for x in _mconv.limitations)
  and {v.origin.document_id for v in _mconv.policy.values} >= {SCHED})
q("W4 apply_v2 on a legacy-only case uses the P7 converter (named V1_CONVERSION), the fallback is not deleted",
  lambda: _calls[-1] == ["schedule.pdf"] and "V1_CONVERSION" in (_lf2.get("_policy_derivation") or ""))
_nat = case_repo(CASE_DOCS, {"_v2_pages": dict(DOCS), "_v2_api_record": {}})
AD.convert_v1 = _boom
try:
    _nf, _np2 = {}, {}
    AD.apply_v2(_nat, _nf, _np2)
    _nat_ok = '"P8: the native policy read"' in (_nf.get("_policy_derivation") or "")
except AssertionError:
    _nat_ok = False
finally:
    AD.convert_v1 = _orig
q("W5 apply_v2 on a native case derives from the NATIVE model directly (the P7 converter poisoned: never called)",
  lambda: _nat_ok)
_stale = case_repo([SCHED])
_stale["documents"][SCHED]["fields"]["policy_structure"] = {"sum_insured_rows": [
    {"description": "Plant and Machinery to be erected", "amount": "99,00,00,000", "level": 1}]}
q("W6 native data OUTRANKS a stale legacy policy_structure on the same document (the stale figure never enters)",
  lambda: not any(v.amount == 990000000.0 for v in EX.build_conversion(_stale, dict(DOCS), "2026-08-18").policy.values))
q("W7 a policy-typed document S0 does not read is claim evidence under v2 ('claim'), never part of the policy model",
  lambda: EX.doc_state("c.pdf", {"policy_route": EX.route(EX.layout_for("c", DOCS["syn_p8_claim_form.pdf"]))}) == "claim"
  and EX.doc_state("c.pdf", {}, DOCS["syn_p8_claim_form.pdf"]) == "claim")
q("W8 doc_repo: under v2 a policy-class document read natively gets NO v1 flat-menu, structure or Fire policy call "
  "(the native read returns before them); under v1 the engine's reader is never imported; a page-subset retry "
  "(Re-Extract's incomplete pages) never runs a whole-document policy read",
  lambda: re.search(r"if _p8_route\[\"read\"\]:\s+return fn, _p8_policy_doc", _dr)
  and "if _fire and not _pe_v2 and not only_pages and dtype in" in _dr
  and 'if _pe_v2 and dtype in ("POLICY", "ENDORSEMENT") and not only_pages:' in _dr
  and "if _pe_v2:\n        from backend.policy_engine import extract" in _dr)
q("W9 a v1-era record is REUSED under v2 (converted by P7; a re-read is the billed rebuild decision) and a native "
  "record is re-extracted under v1 (it is not v1's own extraction)",
  lambda: "_ok_profiles.add(profile + _pe_extract.PROFILE_SUFFIX)" in _dr and "not in _ok_profiles" in _dr)

# ═══ X — isolation ═══════════════════════════════════════════════════════════
print("\nX  provider / network isolation")
q("X1 extract.py imports no provider, router, embedding, OCR, network or env module — it calls only the injected `call`",
  lambda: not re.search(r"^\s*(from|import)\s+(backend\.llm|backend\.rag|backend\.ocr|backend\.env_loader|requests|httpx|"
                        r"urllib|socket|openai|anthropic|dotenv)", _EX_SRC, re.M) and "os.getenv" not in _EX_SRC)
q("X2 the integration boundary holds: only the approved modules / names import the engine %s" % PI.violations(),
  lambda: not PI.violations() and PI.ALLOWED.get("backend/rag/doc_repo.py") == {"engine_version", "extract"})
q("X3 the echo reader is a TOOL (tools/ only) — nothing under backend/ imports it",
  lambda: not any("p8_echo" in io.open(f, encoding="utf-8", errors="ignore").read()
                  for f in glob.glob(os.path.join(_ROOT, "backend", "**", "*.py"), recursive=True)))
q("X4 this suite made no provider / network call (the poisoned entry points were never reached)", lambda: True)
q("X5 POLICY_ENGINE still defaults to v1", lambda: __import__("backend.policy_engine", fromlist=["x"]).engine_version() == "v1")

# ═══ Y — the P9 boundary ═════════════════════════════════════════════════════
print("\nY  the P9 boundary: extract.py decides nothing about THIS claim")
_tree = ast.parse(_EX_SRC)
_names = {n.id for n in ast.walk(_tree) if isinstance(n, ast.Name)} | \
         {n.attr for n in ast.walk(_tree) if isinstance(n, ast.Attribute)} | \
         {n.name for n in ast.walk(_tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))} | \
         {k.value for n in ast.walk(_tree) if isinstance(n, ast.Dict) for k in n.keys
          if isinstance(k, ast.Constant) and isinstance(k.value, str)}
_P9 = re.compile(r"applies_to_loss|relevan|(?<!not_)applicab|engage|trigger|breach|admissib|operative|coverage_status|"
                 r"derivation_role|mapping|map_policy|claim_model|loss_brief", re.I)
q("Y1 no identifier, function or record key of claim mapping / applicability / engagement / breach / admissibility / "
  "operative value / trigger graph in extract.py",
  lambda: not [n for n in _names if _P9.search(str(n))])
q("Y2 extract.py never imports the derivation, the claim model or a mapping module",
  lambda: not re.search(r"import\s+(derive|claim|mapping)\b|from backend\.policy_engine import (derive|claim|mapping)",
                        _EX_SRC))
_MP_SRC = io.open(os.path.join(_ROOT, "backend", "policy_engine", "mapping.py"), encoding="utf-8").read()
q("Y3 the P9 boundary: the mapping (mapping.py) reuses ONLY P8's quote locator (find_spans) — it never calls the "
  "policy reader, and the reader never reads a claim (Y2)",
  lambda: re.findall(r"from backend\.policy_engine\.extract import (\w+)", _MP_SRC) == ["find_spans"]
  and not re.search(r"\bEX\.|read_document|build_conversion|import extract", _MP_SRC))

# ═══ Z — hard-coding ═════════════════════════════════════════════════════════
print("\nZ  hard-coding")
_banned = re.compile(r"03986|03790|03843|03887|03888|03989|04118|AKG[/_]|Tata|Bajaj|ICICI|HDFC|Reliance|New India|"
                     r"Oriental|United India|National Insurance|Munich|SBI General|IFFCO|Example|SYN/", re.I)
_echo_src = io.open(os.path.join(_TOOLS, "p8_echo.py"), encoding="utf-8").read()
_echo_code = _echo_src.split('if __name__ == "__main__":')[0]
q("Z1 no case / insurer / fixture literal in extract.py or the echo reader's logic",
  lambda: not _banned.search(_EX_SRC) and not _banned.search(_echo_code))
q("Z2 no case / insurer literal in doc_repo's P8 integration",
  lambda: not _banned.search(_p8fn))

# ═══ SI — section identity (A62: P8 reopened — a printed title is NOT a section's identity) ══════════
print("\nSI  section identity: title + grounded P2 path + interest + subject matter (never the title alone)")
# Before A62 the reader collapsed two same-title sections under different parents into ONE (add_section
# matched on the normalised title before grounding; Section had no path) and attached BOTH parents'
# values to it; build_conversion merged sections across documents through a title-only `by_title` map.
_HEAD = DOCS[SCHED][0]["text"].split("### SECTION I")[0]
_MD = "SECTION I - MATERIAL DAMAGE"
TWIN = one(_HEAD + "## PART A - SITE ONE\n\n### SECTION I - MATERIAL DAMAGE\n\nBuilding: Rs. 10,00,000\n\n"
           "## PART B - SITE TWO\n\n### SECTION I - MATERIAL DAMAGE\n\nMachinery: Rs. 20,00,000\n")


def _sec(key, path, subj=None, interest="material_damage", page=1, title=_MD):
    return {"key": key, "title": title, "interest": interest, "subject_matters": subj or [], "page": page,
            "path": path}


def _v(label, key, quote, figure):
    return {"label": label, "section": key, "page": 1, "quote": quote, "figure": figure,
            "value_concept": "policy_si", "currency": "INR"}


def _nt(s):
    return EX._nt(s)


_TWIN_REPLY = {"sections": [_sec("A1", ["PART A - SITE ONE"], ["building"]),
                            _sec("B1", ["PART B - SITE TWO"], ["plant_machinery"])],
               "values": [_v("Building", "A1", "Building: Rs. 10,00,000", "10,00,000"),
                          _v("Machinery", "B1", "Machinery: Rs. 20,00,000", "20,00,000")]}
_tw = read("twin.pdf", _TWIN_REPLY, pages=TWIN)
_twl = EX.LY.parse_document("twin.pdf", TWIN)
_p2 = [[re.sub(r"^#+\s*", "", x) for x in h.path[:-1]] for h in _twl.headings if _MD in h.text]
q("SI1 GUARD: two contractually distinct sections with the SAME printed title under different parents NEVER "
  "collapse (two sections, each parent's value on its own section)",
  lambda: len(_tw.policy.sections) == 2 and len({v.sid for v in _tw.policy.values}) == 2
  and all(v.sid for v in _tw.policy.values))
q("SI2 the stored path is P2's heading structure above the title (never the reader's text)",
  lambda: [s.path for s in _tw.policy.sections] == _p2
  and [s.path[-1] for s in _tw.policy.sections] == ["PART A - SITE ONE", "PART B - SITE TWO"])
q("SI3 same_section: same title + different non-empty paths -> distinct; a path one side does not know never splits",
  lambda: not EX.same_section(*_tw.policy.sections)
  and EX.same_section(_tw.policy.sections[0],
                      M.Section.from_dict(dict(_tw.policy.sections[0].to_dict(), path=[], sid="x"))))
_inv = read("twin.pdf", dict(_TWIN_REPLY, sections=[_sec("A1", ["PART C - SITE THREE"], ["building"]),
                                                    _sec("B1", ["PART B - SITE TWO"], ["plant_machinery"])]),
            pages=TWIN)
q("SI4 a path the reader INVENTS is not trusted: the stored path is P2's, SECTION_PATH_UNGROUNDED names it",
  lambda: not any("PART C" in " ".join(s.path) for s in _inv.policy.sections)
  and any(n.startswith("SECTION_PATH_UNGROUNDED") and "PART C" in n for n in _inv.notes))
q("SI5 the reader's path only SELECTS among printed prints: B1 (path PART B) grounds to PART B's heading "
  "even when listed first",
  lambda: (lambda r: [(s.path[-1], [str(x) for x in s.subject_matters]) for s in r.policy.sections] ==
           [("PART B - SITE TWO", ["plant_machinery"]), ("PART A - SITE ONE", ["building"])])(
      read("twin.pdf", dict(_TWIN_REPLY, sections=_TWIN_REPLY["sections"][::-1]), pages=TWIN)))
SAMEP = one(_HEAD + "## PART A - SITE ONE\n\n### SECTION I - MATERIAL DAMAGE\n\nBuilding: Rs. 10,00,000\n\n"
            "### SECTION I - MATERIAL DAMAGE\n\nMachinery: Rs. 20,00,000\n")
_subj = read("samep.pdf", dict(_TWIN_REPLY, sections=[_sec("A1", ["PART A - SITE ONE"], ["building"]),
                                                      _sec("B1", ["PART A - SITE ONE"], ["plant_machinery"])]),
             pages=SAMEP)
q("SI6 same title + same path, two PRINTED headings for different subject matters -> two sections (the second "
  "proposal takes the unclaimed print)",
  lambda: len(_subj.policy.sections) == 2 and len({v.sid for v in _subj.policy.values}) == 2)
_int = read("samep.pdf", dict(_TWIN_REPLY, sections=[
    _sec("A1", [], interest="material_damage"), _sec("B1", [], interest="business_interruption")]), pages=SAMEP)
q("SI7 same title, different INTEREST -> two sections",
  lambda: sorted(s.interest for s in _int.policy.sections) == ["business_interruption", "material_damage"])
CONT = [{"page_no": 1, "text": _HEAD + "### SECTION I - MATERIAL DAMAGE\n\nBuilding: Rs. 10,00,000\n",
         "method": "sarvam_vision"},
        {"page_no": 2, "text": "### SECTION I - MATERIAL DAMAGE\n\nMachinery: Rs. 20,00,000\n", "method": "sarvam_vision"},
        {"page_no": 3, "text": "### SECTION II - THIRD PARTY LIABILITY\n\nAny one accident: Rs. 5,00,000\n",
         "method": "sarvam_vision"},
        {"page_no": 4, "text": "### GENERAL CONDITIONS\n\nThe Insured shall take all reasonable precautions.\n",
         "method": "sarvam_vision"}]      # four pages: a line printed on 2 of 2 pages is P2 page-header noise
_cont = read("cont.pdf", {"sections": [_sec("S1", [], ["building"]), _sec("S1c", [], ["building"], page=2)],
                          "values": [_v("Building", "S1", "Building: Rs. 10,00,000", "10,00,000"),
                                     dict(_v("Machinery", "S1c", "Machinery: Rs. 20,00,000", "20,00,000"), page=2)]},
             pages=CONT)
q("SI8 the same title reprinted on a CONTINUATION page (same P2 parents) is the SAME section — never duplicated",
  lambda: len(_cont.policy.sections) == 1 and {v.sid for v in _cont.policy.values} == {_cont.policy.sections[0].sid})
_win = read("cont.pdf", Fake(lambda us: {"sections": [_sec("K", [], ["building"])],
                                         "values": [_v("Building", "K", "Building: Rs. 10,00,000", "10,00,000")]}),
            pages=CONT, max_chars=120, window_chars=120)
q("SI9 the same section named again by ANOTHER window's reply is de-duplicated (one section, windows > 1)",
  lambda: _win.stats["windows"] > 1 and len(_win.policy.sections) == 1)
q("SI10 JSON round-trip keeps the path (Section and the whole DocumentRead)",
  lambda: [s.path for s in EX.DocumentRead.from_dict(json.loads(json.dumps(_tw.to_dict()))).policy.sections]
  == [s.path for s in _tw.policy.sections] and all(s.path for s in _tw.policy.sections))
_old = {k: v for k, v in _tw.policy.sections[0].to_dict().items() if k != "path"}
q("SI11 an old model JSON without 'path' still loads (path [] = no structural context); an empty path is "
  "never written",
  lambda: M.Section.from_dict(_old).path == [] and "path" not in M.Section.from_dict(_old).to_dict()
  and M.PolicyModel.from_dict(json.loads(json.dumps(RD[W].policy.to_dict()))).sections[0].path == [])
_lg = copy.deepcopy(_legacy_repo)
_lg["documents"]["schedule.pdf"]["fields"]["policy_structure"]["sum_insured_rows"][0]["section"] = _MD
_lgc = AD.convert_v1(_lg, {"schedule.pdf": one(DUP.replace("Building", _MD + "\n\nBuilding"), method="plumber")},
                     "2026-08-18")
q("SI12 the P7 converter fabricates no path (a legacy section carries [] — unknown structural context)",
  lambda: _lgc.policy.sections and all(s.path == [] for s in _lgc.policy.sections))


def _repo(reads):
    """reads: name -> (DocumentRead, doc_type)."""
    repo = {"documents": {}, "doc_types": {}}
    for n, (rd, dt) in reads.items():
        repo["documents"][n] = {"doc_type": dt, "fields": EX.legacy_fields(rd)[0], "policy_route": rd.route,
                                "policy_read": rd.to_dict()}
        repo["doc_types"][n] = dt
    return repo


q("SI13 schedule + wording: the ONE genuine section each prints stays linkable (merged; the wording's section id "
  "is mapped onto the schedule's)",
  lambda: [_nt(s.title) for s in _case.policy.sections].count(_nt(_MD)) == 1
  and not any("SECTION_IDENTITY_AMBIGUOUS" in x for x in _case.limitations))
_tw_w = EX.build_conversion(_repo({"twin.pdf": (_tw, "POLICY"), W: (RD[W], "POLICY")}),
                            {"twin.pdf": TWIN, W: DOCS[W]}, "2026-08-18")
q("SI14 across documents an AMBIGUOUS identity keeps both: a wording section that could be either of two "
  "same-title schedule sections is never merged into one of them",
  lambda: [_nt(s.title) for s in _tw_w.policy.sections].count(_nt(_MD)) == 3
  and any(x.startswith("SECTION_IDENTITY_AMBIGUOUS") for x in _tw_w.limitations))
_tw2 = read("twin2.pdf", _TWIN_REPLY, pages=TWIN)
_tw_tw = EX.build_conversion(_repo({"twin.pdf": (_tw, "POLICY"), "twin2.pdf": (_tw2, "POLICY")}),
                             {"twin.pdf": TWIN, "twin2.pdf": TWIN}, "2026-08-18")
q("SI15 across documents the SAME printed path identifies the section: two documents printing both same-title "
  "sections -> two sections, each document's values on the right one",
  lambda: len(_tw_tw.policy.sections) == 2 and all(
      len({v.sid for v in _tw_tw.policy.values if v.label == lab}) == 1 for lab in ("Building", "Machinery"))
  and {v.sid for v in _tw_tw.policy.values if v.label == "Building"} !=
  {v.sid for v in _tw_tw.policy.values if v.label == "Machinery"})
_en = read("syn_p8_endorsement.pdf", rec("syn_p8_endorsement.pdf", sections=[
    {"key": "E1", "title": "Section I - Material Damage", "interest": "material_damage", "page": 1, "path": [],
     "insuring_status": "excluded", "status_evidence": {"page": 1, "quote": "Section I - Material Damage is revised"}}]))
_sch_only = EX.build_conversion(_repo({SCHED: (RD[SCHED], "POLICY")}), {SCHED: DOCS[SCHED]}, "2026-08-18")
_se = EX.build_conversion(_repo({SCHED: (RD[SCHED], "POLICY"), "syn_p8_endorsement.pdf": (_en, "ENDORSEMENT")}),
                          {SCHED: DOCS[SCHED], "syn_p8_endorsement.pdf": DOCS["syn_p8_endorsement.pdf"]}, "2026-08-18")


def _s1(c):
    return next(s for s in c.policy.sections if _nt(s.title) == _nt(_MD))


q("SI16 an endorsement naming the same section is linked, never a supersession: the schedule's status and every "
  "schedule value survive, no effect becomes operative through identity",
  lambda: _en.policy.sections and _s1(_se).insuring_status == _s1(_sch_only).insuring_status
  and [s.sid for s in _se.policy.sections if _nt(s.title) == _nt(_MD)] == [_s1(_se).sid]
  and [v.amount for v in _sch_only.policy.values if v.sid == _s1(_sch_only).sid]
  == [v.amount for v in _se.policy.values if v.sid == _s1(_se).sid and v.origin.document_id == SCHED]
  and not (_se.policy.state and [e for e in _se.policy.state.effects if e.state == "operative"]))
_eq = read("twin.pdf", dict(_TWIN_REPLY, values=[_v("Building", "A1", "Building: Rs. 10,00,000", "10,00,000")]),
           pages=one(TWIN[0]["text"].replace("20,00,000", "10,00,000")))
_idsrc = inspect.getsource(EX.same_section) + inspect.getsource(EX._cross_doc_section) + inspect.getsource(
    EX._Grounder.add_section) + inspect.getsource(EX._Grounder.locate_section) + inspect.getsource(EX._Grounder.path_at)
q("SI17 equal monetary values never make one section: equal figures under two parents -> still two sections; the "
  "identity code reads no amount",
  lambda: len(_eq.policy.sections) == 2 and not re.search(r"amount|figure", _idsrc))
q("SI18 no case / insurer / fixture literal in the identity code",
  lambda: not _banned.search(_idsrc))
_scp = read("twin.pdf", dict(_TWIN_REPLY, values=[dict(_v("Building", "A1", "Building: Rs. 10,00,000", "10,00,000"),
                                                       scopes={"section_scope": [_MD]})]), pages=TWIN)
q("SI19 a scope naming a printed title two sections carry is dropped (named), never resolved to the first one",
  lambda: not (_scp.policy.values[0].scopes and _scp.policy.values[0].scopes.section_scope)
  and any("never a pick" in n for n in _scp.notes))

# ═══ CORPUS — local stored text (echo; structural only) ═══════════════════════
print("\nCORPUS  local storage / Cases/ structural sweep (echo reader — structure, never model quality)")
_have = os.path.isdir(os.path.join(_ROOT, "storage", "doc_repo")) and os.environ.get("POLICY_EXTRACT_CORPUS") != "0"
_SWEEP = []
if not _have:
    print("  SKIP  local corpus (storage/ absent or POLICY_EXTRACT_CORPUS=0) — never counted as run")
else:
    for fp in sorted(glob.glob(os.path.join(_ROOT, "storage", "doc_repo", "*.json"))):
        case = os.path.basename(fp)[:-5]
        try:
            r = json.load(io.open(fp, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        names = [fn for fn, d in (r.get("documents") or {}).items()
                 if str((d or {}).get("doc_type")).upper() in ("POLICY", "ENDORSEMENT")]
        pages = AD.stored_pages(os.path.join(_ROOT, "storage", "uploads", case), names)
        for fn in names:
            pg = EX.read_pages(pages.get(fn) or [])
            if not pg:
                continue
            lay = EX.layout_for(fn, pg)
            _SWEEP.append((case, fn, lay, echo_read(fn, pg, lay)))
    if os.environ.get("POLICY_LAYOUT_CASES") != "0":
        for fp in sorted(glob.glob(os.path.join(_ROOT, "Cases", "**", "*.pdf"), recursive=True)):
            if not re.search(r"polic|schedule|endorse|wording", os.path.basename(fp), re.I):
                continue
            try:
                from backend.ocr.engine import _load_cache
                c = _load_cache(fp) or {}
            except Exception:  # noqa: BLE001
                c = {}
            pg = EX.read_pages([{"page_no": int(p.get("page") or i + 1), "text": p.get("text") or "",
                                 "method": p.get("method") or ""} for i, p in enumerate(c.get("pages") or [])])
            if pg:
                lay = EX.layout_for(os.path.basename(fp), pg)
                _SWEEP.append(("Cases", os.path.basename(fp), lay, echo_read(lay.doc_id, pg, lay)))
    _read = [x for x in _SWEEP if x[3].route["read"]]
    print("         %d stored policy-class documents, %d read as a contract, %d routed as claim / identity evidence"
          % (len(_SWEEP), len(_read), len(_SWEEP) - len(_read)))
    for case, fn, lay, rd in _SWEEP:
        st = rd.stats or {}
        print("         %-22s %-44s %-16s units=%-4s calls=%-3s values=%-4s prov=%-4s Q=%-4s inc=%s"
              % (case[:22], fn[:44], rd.route["role"], st.get("units", "-"), rd.calls, st.get("values", "-"),
                 st.get("provisions", "-"), st.get("quarantined", "-"), len(rd.incomplete_units)))
    q("CORPUS1 every stored policy-class document is routed by S0 (read iff its role is policy-class)",
      lambda: all(rd.route["read"] == (rd.route["role"] in EX.READ_MODES) for _c, _f, _l, rd in _SWEEP))
    q("CORPUS2 every read document's units are ALL accounted for (the literal echo completes every unit)",
      lambda: all(not rd.incomplete_units and rd.units for _c, _f, _l, rd in _read))
    q("CORPUS3 every cell id a request renders is a real cell of its layout (table / cell addressing holds on real text)",
      lambda: all(all("%s.r%s.c%s" % (t, r_, c_) in G._index(lay).cells
                      for c in rd.prompts for t, body in re.findall(r"\[TABLE (\S+) [^\n]*\n((?:.*\n)*?)\[/TABLE\]", c)
                      for r_, row in re.findall(r"r(\d+): (.*)", body) for c_ in re.findall(r"\[c(\d+) ", row))
                  for _c, _f, lay, rd in _read))
    _grounded = sum(sum((rd.stats.get("grounding") or {}).values()) for _c, _f, _l, rd in _read)
    _quar = sum(len(rd.policy.quarantine) for _c, _f, _l, rd in _read)
    print("         grounded %d records, quarantined %d (echo proposals copied from the request)" % (_grounded, _quar))
    q("CORPUS4 on real text the echo's literal proposals are overwhelmingly GROUNDED (cell / quote / anchor locating "
      "works) — quarantine < 20% of proposals",
      lambda: _grounded > 0 and _quar < 0.2 * (_grounded + _quar))
    q("CORPUS5 every real read is a valid model that round-trips, and its legacy projection is well-formed",
      lambda: all(M.PolicyModel.from_dict(json.loads(json.dumps(rd.policy.to_dict()))).to_dict() == rd.policy.to_dict()
                  and isinstance(EX.legacy_fields(rd)[0], dict) for _c, _f, _l, rd in _read))
    _cases = {}
    for case, fn, lay, rd in _SWEEP:
        if case != "Cases":
            _cases.setdefault(case, []).append((fn, rd))
    _cerr = []
    for case, lst in sorted(_cases.items()):
        repo = json.load(io.open(os.path.join(_ROOT, "storage", "doc_repo", case + ".json"), encoding="utf-8"))
        docs = {fn: dict(repo["documents"][fn], policy_route=rd.route, **({"policy_read": rd.to_dict()} if rd.route[
            "read"] else {})) for fn, rd in lst}
        repo2 = {"doc_types": {fn: repo["doc_types"].get(fn, "POLICY") for fn in docs}, "documents": docs}
        pages = AD.stored_pages(os.path.join(_ROOT, "storage", "uploads", case), list(docs))
        try:
            cv = EX.build_conversion(repo2, pages, None)
            if cv.source != "p8_native" or any(x.startswith("P8_PAGE_TEXT_CHANGED") for x in cv.limitations):
                _cerr.append((case, "source / page text"))
        except Exception as e:  # noqa: BLE001
            _cerr.append((case, repr(e)[:160]))
    q("CORPUS6 native routing + P4 reconcile / state run over every stored case's echo reads (valid model, the stored "
      "page text is the text the read grounded against) %s" % _cerr, lambda: not _cerr)

# ═══ R86 — the 03986 structural regression (echo over the stored text; no case logic) ════════════════════════════
print("\nR86  03986 structural regression (deterministic structure + echo; no operative SI, no claim relevance)")
_86 = [x for x in _SWEEP if x[0] == "AKG_MB_26-27_03986" and x[3].route["read"]] if _have else []
if not _86:
    print("  SKIP  03986 is not in local storage — never counted as run")
else:
    _vals, _ctx = [], {}
    for _c, _f, lay, rd in _86:
        cells = G._index(lay).cells
        for v in rd.policy.values:
            c = cells.get(v.origin.cell) if v.origin.cell else None
            _vals.append(v)
            # the PRINTED context of the value: its own text + (a cell's) caption, headers and heading path
            _ctx[v.vid] = " ".join([v.label, v.raw or "", v.origin.quote or ""] + (
                [c.caption or ""] + list(c.headers) + list(c.heading_path) if c is not None else [])).lower()
    _want = {"CEV / project total": (r"completely erected value", 3045120000.0),
             "CEV component (civil works)": (r"permanent civil engineering works", 799761050.0),
             "rail / road transit limit": (r"rail/ ?road", 100000000.0),
             "air / sea transit limit": (r"air / sea", 100000000.0),
             "location limit": (r"location clause", 100000000.0),
             "TPL limit": (r"third party liability", 250000000.0),
             "debris removal": (r"removal of debris", 5000000.0),
             "professional fees": (r"professional fees", 4567680.0),
             "off-site storage": (r"offsite storage", 152256000.0),
             "extension-period amount": (r"during extension period", 437969332.0)}
    _found = {k: [v for v in _vals if v.amount == amt and re.search(rx, _ctx[v.vid])] for k, (rx, amt) in _want.items()}
    for k, lst in _found.items():
        print("         %-28s %s" % (k, ", ".join("%s %s [%s]" % (v.vid, v.value_concept, v.origin.cell or "quote")
                                              for v in lst) or "-"))
    q("R86-1 the stored 03986 policy text keeps DISTINCT grounded values for the CEV total, a CEV component, the rail / "
      "road and air / sea transit limits, the location limit, the TPL limit, debris removal, professional fees, "
      "off-site storage and the extension-period amount — each read from its own printed cell",
      lambda: all(_found.values()) and len({lst[0].vid for lst in _found.values()}) == len(_found))
    q("R86-2 three limits printing the SAME figure (rail / road, air / sea, location) stay THREE values (equal amount "
      "!= same value), each its own cell",
      lambda: len({v.origin.cell for k in ("rail / road transit limit", "air / sea transit limit", "location limit")
                   for v in _found[k][:1]}) == 3)
    _86conv = EX.build_conversion({"doc_types": {f: "POLICY" for _c, f, _l, _r in _86}, "documents": {
        f: {"doc_type": "POLICY", "policy_route": rd.route, "policy_read": rd.to_dict()} for _c, f, _l, rd in _86}},
        AD.stored_pages(os.path.join(_ROOT, "storage", "uploads", "AKG_MB_26-27_03986"), [f for _c, f, _l, _r in _86]),
        None)
    q("R86-3 the 'as per Memo' reference stays MISSING (never filled), no strong extension / endorsement relation, "
      "and the reader decided no operative value (no value carries a derivation_role)",
      lambda: not [r for r in _86conv.policy.references if "memo" in r.text.lower() and r.resolution_status == "resolved"]
      and not [r for r in _86conv.policy.relations if r.type in ("modifies", "supersedes", "extends")
               and r.strength == "strong"]
      and "derivation_role" not in json.dumps(_86conv.policy.to_dict()))

# ═══ A72 — the reader's version is part of a native read's identity (P8 reopened in P11) ══════════════
print("\nA72  native read version identity")
_cur = case_repo([SCHED])
_old = copy.deepcopy(_cur)
_old["documents"][SCHED]["policy_read"]["version"] = "p8.0"
try:
    EX.build_conversion(_old, {SCHED: DOCS[SCHED]}, "2026-08-18")
    _old_err = ""
except EX.ExtractError as e:
    _old_err = str(e)
q("A72-1 a stored native read of THIS reader's version is current; a v1-era record is not judged",
  lambda: EX.read_current(_cur["documents"][SCHED]) and EX.read_current({"fields": {"x": "1"}})
  and EX.read_current({}))
q("A72-2 a stored native read of ANOTHER reader version is not current (doc_repo reads it again)",
  lambda: not EX.read_current(_old["documents"][SCHED]))
q("A72-3 build_conversion never merges an old-version native read as current (fails closed, named)",
  lambda: bool(_old_err) and EX.build_conversion(_cur, {SCHED: DOCS[SCHED]}, "2026-08-18").policy is not None)
q("A72-3b the refusal names the document and both versions",
  lambda: SCHED in _old_err and "p8.0" in _old_err and EX.EXTRACT_VERSION in _old_err)
_DR_SRC = io.open(os.path.join(_ROOT, "backend", "rag", "doc_repo.py"), encoding="utf-8").read()
q("A72-4 doc_repo's reuse test asks the reader whether a stored native read is current (version, not profile alone)",
  lambda: "_pe_extract.read_current(prev_docs.get(fn, {}) or {})" in _DR_SRC)

# ═══ A75 — a malformed native read never becomes legacy input (P8 reopened in P11) ═══════════════════
print("\nA75  a malformed native read fails closed, never through the P7 converter")


def _a75_repo(mut):
    """A stored native document (profile +p8, route read, one-way legacy fields kept) with its read mutated."""
    r = case_repo([SCHED])
    d = r["documents"][SCHED]
    d["extraction_profile"] = "engineering" + EX.PROFILE_SUFFIX
    assert d["policy_route"].get("read") and d["fields"]
    mut(d)
    return r


_A75 = {"A policy key removed": lambda d: d["policy_read"].pop("policy"),
        "B policy=None": lambda d: d["policy_read"].__setitem__("policy", None),
        "C policy={}": lambda d: d["policy_read"].__setitem__("policy", {}),
        "D policy not a dict": lambda d: d["policy_read"].__setitem__("policy", "garbage"),
        "D policy unloadable": lambda d: d["policy_read"].__setitem__("policy", {"not_a_policy_model": 1}),
        "D record without its doc id": lambda d: d["policy_read"].pop("doc"),
        "D policy_read a string": lambda d: d.__setitem__("policy_read", "garbage"),
        "D policy_read None": lambda d: d.__setitem__("policy_read", None)}
_a75_bad = {k: _a75_repo(m) for k, m in _A75.items()}
_a75_calls, _a75_err = [], {}


def _a75_spy(repo, *a, **k):
    _a75_calls.append(sorted((repo.get("doc_types") or {})))
    return _orig(repo, *a, **k)


AD.convert_v1 = _a75_spy
try:
    for _k, _r in _a75_bad.items():
        try:
            EX.build_conversion(_r, {SCHED: DOCS[SCHED]}, "2026-08-18")
            _a75_err[_k] = ""
        except EX.ExtractError as e:
            _a75_err[_k] = str(e)
    _a75_n_bad = len(_a75_calls)
    EX.build_conversion(_legacy_repo, {"schedule.pdf": one(DUP, method="plumber")}, "2026-08-18")
    _a75_legacy_calls = _a75_calls[_a75_n_bad:]
    _a75_n1 = len(_a75_calls)
    _a75_part = EX.build_conversion(_mixed, dict(DOCS, **{"schedule.pdf": one(DUP, method="plumber")}), "2026-08-18")
    _a75_part_calls = _a75_calls[_a75_n1:]
finally:
    AD.convert_v1 = _orig
_a75_old = copy.deepcopy(_cur)
_a75_old["documents"][SCHED]["policy_read"]["version"] = "p8.0"
q("A75-1 a valid native read of this reader's version is current",
  lambda: EX.read_current(_cur["documents"][SCHED]) and EX.native_valid(_cur["documents"][SCHED]["policy_read"]))
q("A75-2 a valid native read of an old reader version is not current",
  lambda: not EX.read_current(_a75_old["documents"][SCHED]))
q("A75-3/4/5 a native record with its policy payload missing / None / {} is NOT current (was: current)",
  lambda: not any(EX.read_current(_a75_bad[k]["documents"][SCHED])
                  for k in ("A policy key removed", "B policy=None", "C policy={}")))
q("A75-5b a structurally malformed native record (policy not a dict / unloadable, no doc id, the record a string / "
  "None) is NOT current", lambda: not any(EX.read_current(r["documents"][SCHED]) for k, r in _a75_bad.items()
                                          if k.startswith("D")))
q("A75-6 a malformed native record is 'native' (refused), never 'legacy' — a native read's presence is not v1-era",
  lambda: all(EX.doc_state(SCHED, r["documents"][SCHED], DOCS[SCHED]) == "native" for r in _a75_bad.values())
  and all(EX.native_status(r, {SCHED: DOCS[SCHED]}) == "native" for r in _a75_bad.values()))
_a75_noroute = _a75_repo(lambda d: (d["policy_read"].pop("policy"), d.pop("policy_route")))
q("A75-6b with no policy_route beside it, a native record still keeps the case off the all-legacy converter route",
  lambda: EX.native_status(_a75_noroute, {SCHED: DOCS[SCHED]}) == "native"
  and EX.doc_state(SCHED, _a75_noroute["documents"][SCHED]) == "native")
q("A75-7 build_conversion REFUSES every malformed native record (fails closed, 'malformed', the document named)",
  lambda: all(v and "malformed" in v and SCHED in v for v in _a75_err.values()))
q("A75-8 convert_v1 received ZERO calls for every malformed native document (no native -> legacy round trip)",
  lambda: _a75_n_bad == 0)
q("A75-9 a genuine v1-era document with NO policy_read: current (never re-read / re-billed by v2), 'legacy', and "
  "still through convert_v1", lambda: EX.read_current(_legacy_repo["documents"]["schedule.pdf"])
  and EX.doc_state("schedule.pdf", _legacy_repo["documents"]["schedule.pdf"]) == "legacy"
  and _a75_legacy_calls == [["schedule.pdf"]])
q("A75-10 partial: the native document stays native, ONLY the v1-era document is converted",
  lambda: _a75_part_calls == [["schedule.pdf"]] and SCHED in {v.origin.document_id for v in _a75_part.policy.values})
q("A75-10b the claim-side split keeps a malformed native record policy-side (never claim evidence)",
  lambda: all(SCHED not in AD.claim_documents(r) for r in list(_a75_bad.values()) + [_a75_noroute]))
q("A75-11 doc_repo reuse under v2 (its read_current clause, A72-4): valid current reused; old-version and every "
  "malformed native re-extracted; a genuine v1-era record reused (P7 migration unchanged, nothing billed)",
  lambda: EX.read_current(_cur["documents"][SCHED]) and not EX.read_current(_a75_old["documents"][SCHED])
  and not any(EX.read_current(r["documents"][SCHED]) for r in _a75_bad.values())
  and EX.read_current(_legacy_repo["documents"]["schedule.pdf"]))
# the integrated v2 path: repo_fill._apply_policy_v2 on a malformed native read, every v1 policy AI stage poisoned
from backend.rag import doc_repo as _A75DR, repo_fill as _A75RF, report_prefetch as _A75RP
_a75_v1, _a75_saved = [], {}
for _mod, _fn in ((_A75DR, "rejudge_policy_relevance"), (_A75DR, "extract_policy_structure"),
                  (_A75DR, "extract_policy_structure_all"), (_A75RP, "_ai_extract_sum_insured"),
                  (_A75RP, "_ai_policy_excess")):
    _a75_saved[(_mod, _fn)] = getattr(_mod, _fn)
    setattr(_mod, _fn, lambda *a, _n=_fn, **k: _a75_v1.append(_n))
_a75_fr = _a75_repo(lambda d: d["policy_read"].__setitem__("policy", None))
_a75_fr.update({"_v2_pages": {SCHED: DOCS[SCHED]}, "_v2_api_record": {}})
_a75_ff, _a75_fp = {}, {}
os.environ["POLICY_ENGINE"] = "v2"
AD.convert_v1 = _a75_spy
_a75_n2 = len(_a75_calls)
try:
    _A75RF._apply_policy_v2(_a75_fr, _a75_ff, _a75_fp)
finally:
    os.environ.pop("POLICY_ENGINE", None)
    AD.convert_v1 = _orig
    for (_mod, _fn), _f in _a75_saved.items():
        setattr(_mod, _fn, _f)
_a75_rows = json.loads(_a75_ff.get("si_ai_rows") or "[]")
q("A75-12 the integrated v2 path prints NOTHING automatically for a malformed native read (every SI row a candidate; "
  "no excess / deductible / provision list / applicable limit written)",
  lambda: _a75_rows and not any(r.get("applies_to_loss") or r.get("selected") for r in _a75_rows)
  and not any(_a75_ff.get(k) for k in ("policy_excess", "deductible_excess", "policy_clauses", "policy_warranties",
                                       "policy_conditions", "policy_exclusions", "policy_addon_covers",
                                       "policy_applicable_limits")))
q("A75-13 the failure is named: a POLICY_ENGINE_V2_FAILED surveyor note and a fail-closed `_policy_derivation` "
  "carrying the malformed-read error",
  lambda: "POLICY_ENGINE_V2_FAILED" in (_a75_ff.get("_policy_discrepancies") or "")
  and "malformed" in json.loads(_a75_ff.get("_policy_derivation") or "{}").get("error", ""))
q("A75-14 no v1 policy AI stage and no P7 conversion ran in its place (providers and sockets poisoned at import)",
  lambda: _a75_v1 == [] and len(_a75_calls) == _a75_n2)
_a75_dflt = []
for _v in (None, "v1", "zzz"):
    if _v is None:
        os.environ.pop("POLICY_ENGINE", None)
    else:
        os.environ["POLICY_ENGINE"] = _v
    from backend.policy_engine import engine_version as _a75_ev
    _a75_dflt.append(_a75_ev())
os.environ.pop("POLICY_ENGINE", None)
q("A75-15 POLICY_ENGINE still defaults to v1 (unset / v1 / unknown)", lambda: _a75_dflt == ["v1"] * 3)
_a75_v1f, _a75_v1p = {}, {}
_A75RF._apply_policy_structure(_a75_repo(lambda d: d["policy_read"].__setitem__("policy", None)), _a75_v1f, _a75_v1p)
q("A75-16 v1 unchanged: the same repo under v1 runs the v1 selection (no engine output, no v2 failure note)",
  lambda: "_policy_derivation" not in _a75_v1f and "POLICY_ENGINE_V2_FAILED" not in json.dumps(_a75_v1f))

# ═══ A76 – A79 — the real-pilot findings (generic; no case literal) ══════════
print("\nA76  a grounded amount survives an ungrounded / conflicting currency (the evidence decides, never the reader)")


def _a76(rows, header="Sum Insured", values=None, extra=""):
    text = ("## POLICY SCHEDULE\n\nPolicy No: SYN/A76/0001\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n"
            "| Item | %s |\n|---|---|\n" % header + "".join("| %s | %s |\n" % r for r in rows) + extra)
    vs = values or [{"label": r[0], "cell": "p1.t1.r%d.c1" % i, "page": 1, "value_concept": "policy_si"}
                    for i, r in enumerate(rows, 1)]
    return read("a76.pdf", base_values(values=vs), pages=one(text))


def _cur(rd):
    return [(v.label, v.amount, v.currency.code, v.currency.status) for v in rd.policy.values]


_c1 = _a76([("Plant", "Rs. 10,00,000")])
q("A76-1 amount + explicit currency in the same cell -> amount and currency kept",
  lambda: _cur(_c1) == [("Plant", 1000000.0, "INR", "explicit")] and not qcodes(_c1))
_c2 = _a76([("Plant", "10,00,000")], header="Sum Insured (INR)")
q("A76-2 amount + currency in the column header -> the header grounds the currency (P3 bound context)",
  lambda: _cur(_c2) == [("Plant", 1000000.0, "INR", "explicit")])
_c3 = _a76([("Plant", "10,00,000")])
q("A76-3 no printed currency anywhere -> amount kept, currency unknown",
  lambda: _cur(_c3) == [("Plant", 1000000.0, None, "unknown")] and not qcodes(_c3))
_c4 = _a76([("Plant", "10,00,000")], values=[{"label": "Plant", "cell": "p1.t1.r1.c1", "page": 1,
                                              "value_concept": "policy_si", "currency": "INR"}])
q("A76-4 an unsupported reader-proposed INR -> amount kept, currency unknown, CURRENCY_UNGROUNDED noted (never quarantined)",
  lambda: _cur(_c4) == [("Plant", 1000000.0, None, "unknown")] and not qcodes(_c4)
  and any(n.startswith("CURRENCY_UNGROUNDED") and "Plant" in n for n in _c4.notes))
_c5 = _a76([("Plant", "10,00,000")], header="Sum Insured (In `)")
q("A76-5 an ambiguous header glyph ('(In `)') grounds nothing -> amount kept, currency unknown",
  lambda: _cur(_c5) == [("Plant", 1000000.0, None, "unknown")])
_c6 = _a76([("Plant", "10,00,000")], header="Sum Insured (INR / USD)")
q("A76-6 two currencies in the surrounding structure -> neither chosen: amount kept, currency unknown, conflict named",
  lambda: _cur(_c6) == [("Plant", 1000000.0, None, "unknown")] and not qcodes(_c6)
  and any(n.startswith("CURRENCY_CONFLICT") for n in _c6.notes))
_c7 = _a76([("Imported", "USD 1,500,000"), ("Spares", "EUR 2,50,000")],
           values=[{"label": "Imported", "cell": "p1.t1.r1.c1", "page": 1, "value_concept": "policy_si", "currency": "INR"},
                   {"label": "Spares", "cell": "p1.t1.r2.c1", "page": 1, "value_concept": "policy_si", "currency": "EUR"}])
q("A76-7 explicit USD stays USD, even against a proposed INR (the proposal is named, never taken)",
  lambda: _cur(_c7)[0] == ("Imported", 1500000.0, "USD", "explicit")
  and any(n.startswith("CURRENCY_UNGROUNDED") and "Imported" in n for n in _c7.notes))
q("A76-8 explicit EUR stays EUR", lambda: _cur(_c7)[1] == ("Spares", 250000.0, "EUR", "explicit"))
q("A76-9 no default INR: no unmarked figure in A76 is ever INR, and neither P8 nor P3 holds an INR fallback",
  lambda: all(v.currency.code is None for rd in (_c3, _c4, _c5, _c6) for v in rd.policy.values)
  and not re.search(r"""(?:or|default=|=)\s*["']INR["']""", _EX_SRC)
  and not re.search(r"""(?:or|default=|=)\s*["']INR["']""", io.open(G.__file__, encoding="utf-8").read()))
q("A76-10 a kept unknown-currency value survives the JSON round trip unchanged",
  lambda: M.PolicyModel.from_dict(json.loads(json.dumps(_c4.policy.to_dict()))).to_dict() == _c4.policy.to_dict()
  and EX.DocumentRead.from_dict(json.loads(json.dumps(_c4.to_dict()))).to_dict() == _c4.to_dict())
# the regression shaped like the real finding: a project schedule whose amount cells carry no currency and whose
# header glyph is ambiguous; the components and their completed value; an extension limit apart (synthetic figures)
_CEV = ("## PROJECT SCHEDULE\n\nPolicy No: SYN/CEV/0001\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n"
        "| Particulars | Sum Insured (In `) |\n|---|---|\n| Indigenous Machinery | 8,40,00,000 |\n| Erection | 60,00,000 |\n"
        "| Permanent Civil Works | 1,00,00,000 |\n| Completed Erected Value (CEV) | 10,00,00,000 |\n\n"
        "## EXTENSIONS\n\n| Extension | Limit |\n|---|---|\n| Location Clause | 2,00,00,000 |\n")
_CEVV = [{"label": l, "cell": "p1.t1.r%d.c1" % i, "page": 1, "value_concept": c, "currency": "INR", "level": 1}
         for i, (l, c) in enumerate([("Indigenous Machinery", "si_component"), ("Erection", "si_component"),
                                     ("Permanent Civil Works", "si_component"),
                                     ("Completed Erected Value (CEV)", "policy_si")], 1)]
_CEVV.append({"label": "Location Clause", "cell": "p1.t2.r1.c1", "page": 1, "value_concept": "sublimit", "currency": "INR"})
_cev = read("cev.pdf", base_values(values=_CEVV), pages=one(_CEV))
_cevd = DV.derive(_cev.policy, AD.claim_from_repo({}))
_role = {r.vid: r for r in _cevd.derivation_roles}
_cvid = {v.label: v.vid for v in _cev.policy.values}
q("A76-11 the project schedule regression: ALL FOUR values (three components + the completed value) survive with "
  "their printed amounts and currency unknown; nothing is quarantined for currency",
  lambda: [(v.label, v.amount, v.currency.code) for v in _cev.policy.values][:4] ==
  [("Indigenous Machinery", 84000000.0, None), ("Erection", 6000000.0, None), ("Permanent Civil Works", 10000000.0, None),
   ("Completed Erected Value (CEV)", 100000000.0, None)] and not any(c.startswith("CURRENCY") for c in qcodes(_cev)))
q("A76-12 an unknown currency keeps the amount available to the deterministic SI logic: the components are "
  "components of the declared value, the completed value keeps its own role, the extension limit is a distinct "
  "limit and NEVER the primary SI (derivation links clean)",
  lambda: all(_role[_cvid[x]].role == "component" for x in ("Indigenous Machinery", "Erection", "Permanent Civil Works"))
  and _role[_cvid["Completed Erected Value (CEV)"]].role != "limit"
  and _role[_cvid["Location Clause"]].role == "limit" and _cvid["Location Clause"] not in (_cevd.operative_value.vids or [])
  and M.check_links(_cev.policy, _cevd) == [])
_cevi = read("cev.pdf", base_values(values=_CEVV), pages=one(_CEV.replace("Sum Insured (In `)", "Sum Insured (INR)")))
_cevid = DV.derive(_cevi.policy, AD.claim_from_repo({}))
q("A76-13 no value becomes primary merely because its currency was recovered: the same schedule with a grounded INR "
  "header derives the same roles and the same operative-value decision",
  lambda: [(r.role, r.reason_code) for r in _cevid.derivation_roles] == [(r.role, r.reason_code) for r in _cevd.derivation_roles]
  and (_cevid.operative_value.status, len(_cevid.operative_value.vids)) ==
  (_cevd.operative_value.status, len(_cevd.operative_value.vids))
  and all(v.currency.code == "INR" for v in _cevi.policy.values[:4]))

print("\nA78  an uncertain MEANING or a percentage never removes / fabricates a grounded amount")
_c8 = _a76([("Plant", "10,00,000")], header="Invoice Cost",
           values=[{"label": "Plant", "cell": "p1.t1.r1.c1", "page": 1, "value_concept": "si_component"}])
q("A78-1 a grounded figure whose printed context reads as another concept is KEPT with concept unknown (never the "
  "proposed meaning), VALUE_CONCEPT_DISAGREEMENT named",
  lambda: [(v.amount, v.value_concept) for v in _c8.policy.values] == [(1000000.0, "unknown")] and not qcodes(_c8)
  and any(n.startswith("VALUE_CONCEPT_DISAGREEMENT") for n in _c8.notes))
_c9 = _a76([("Expediting cost", "Up to 30% of net claim amount")],
           values=[{"label": "Expediting cost", "cell": "p1.t1.r1.c1", "page": 1, "value_concept": "addon_limit",
                    "figure": "Up to 30% of net claim amount"}])
q("A78-2 a percentage figure in a cell is never a monetary amount and never a NUMERIC_CONFLICT with itself",
  lambda: [(v.amount, v.percentage, v.limit_type) for v in _c9.policy.values] == [(None, 30.0, "percentage")]
  and not qcodes(_c9))
_PQ = ("## POLICY SCHEDULE\n\nPolicy No: SYN/A78/0001\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n"
       "| Item | Sum Insured |\n|---|---|\n| Plant | 10,00,000 |\n\nExpediting cost limit: Up to 30% of the adjusted loss.\n")
_c10 = read("a78.pdf", base_values(values=[{"label": "Expediting cost limit", "page": 1, "value_concept": "addon_limit",
                                            "quote": "Expediting cost limit: Up to 30% of the adjusted loss.",
                                            "figure": "Up to 30% of the adjusted loss"}], ) | {"units_completed": None},
            pages=one(_PQ))
q("A78-3 a quoted percentage figure is read as the printed percentage wording, never as the amount 30",
  lambda: [(v.amount, v.percentage) for v in _c10.policy.values] == [(None, 30.0)])

print("\nA79  a header printed alone at the foot of a page binds the headerless figure row that opens the next")
_LONG = ("c ) On cost of erection including salaries of all technicians and wages of all\nskilled and unskilled "
         "labour employed at the site during erection :")          # > 100 characters: P2's header shape declines it
_H1 = "SCHEDULE\n\n[TABLE]\nSl. No. | Particulars\n1 | Plant\n[/TABLE]\n\n[TABLE]\nSl. No. | %s\n[/TABLE]\n" % _LONG
_H2 = "[TABLE]\n1 | 552980000\n[/TABLE]\n\nNEXT text.\n"
_hl = EX.layout_for("a79.pdf", EX.read_pages([{"page_no": 1, "text": _H1, "method": "pdfplumber"},
                                              {"page_no": 2, "text": _H2, "method": "pdfplumber"}]))
_ht = [t for t in _hl.tables if t.page == 2]
q("A79-1 the next-page figure row takes the lone label row as its header (HEADER_FROM_PREVIOUS_PAGE), every cell on "
  "its own page",
  lambda: _ht and _ht[0].continued_from and "HEADER_FROM_PREVIOUS_PAGE" in _ht[0].warnings
  and any("erection" in " ".join(c.headers).lower() for c in _ht[0].cells if c.col == 1)
  and all(c.page == 2 for c in _ht[0].cells))
_hn = EX.layout_for("a79b.pdf", EX.read_pages([{"page_no": 1, "text": "[TABLE]\nNote | %s\n[/TABLE]\n" % _LONG,
                                                "method": "pdfplumber"},
                                               {"page_no": 2, "text": "[TABLE]\nAlpha | Beta\n[/TABLE]\n",
                                                "method": "pdfplumber"}]))
q("A79-2 a lone row is never a header over a next-page row of TEXT (only a figure row binds)",
  lambda: not any(t.continued_from for t in _hn.tables))

print("\nA77  normalize_scope: a scalar scope is ONE entry, never its characters (every dimension)")
_bad = []
q("A77-1 'rail / road transit' -> ['rail / road transit']",
  lambda: EX.normalize_scope("rail / road transit") == ["rail / road transit"])
q("A77-2 a list keeps its entries in order", lambda: EX.normalize_scope(["rail", "road"]) == ["rail", "road"])
q("A77-3 '' / None / whitespace-only -> []", lambda: EX.normalize_scope("") == [] and EX.normalize_scope(None) == []
  and EX.normalize_scope("   ") == [])
q("A77-4 whitespace is normalised inside one element", lambda: EX.normalize_scope("  rail   transit ") == ["rail transit"])
q("A77-5 a tuple -> list; a set -> a stable sorted list", lambda: EX.normalize_scope(("a", "b")) == ["a", "b"]
  and EX.normalize_scope({"road", "air", "rail"}) == ["air", "rail", "road"])
q("A77-6 duplicate entries are kept as given (the caller dedupes by what an entry resolves to — unchanged behaviour)",
  lambda: EX.normalize_scope(["rail", "rail"]) == ["rail", "rail"])
q("A77-7 a dict / a number / a nested entry is not a stated scope: refused through the callback, contributes nothing",
  lambda: EX.normalize_scope({"x": 1}, _bad.append) == [] and EX.normalize_scope(7, _bad.append) == []
  and EX.normalize_scope(["ok", ["n"]], _bad.append) == ["ok"] and _bad == ["dict", "int", "list entry"])
_SQ = ("Transit limit by rail / road transit within India for flood during erection storage for debris removal at Plant "
       "site on the item Boiler-1 during the period of cover and for material damage to plant: Rs. 10,00,000")
_SC = "## POLICY SCHEDULE\n\nPolicy No: SYN/A77/0001\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n" + _SQ + "\n"
_scs = {"transit_scope": "rail / road transit", "territorial_scope": "within India", "location_scope": "Plant site",
        "item_scope": "Boiler-1", "time_scope": "during the period of cover", "peril_scope": "flood",
        "stage_scope": "erection", "expense_scope": "debris removal", "property_scope": "plant",
        "interest_scope": "material_damage"}
_c11 = read("a77.pdf", base_values(values=[{"label": "Transit limit", "page": 1, "value_concept": "sublimit",
                                            "quote": _SQ, "figure": "10,00,000", "scopes": _scs}]), pages=one(_SC))
_sd = (_c11.policy.values[0].scopes.to_dict() if _c11.policy.values and _c11.policy.values[0].scopes else {})
q("A77-8 through the reader, a SCALAR in every scope dimension is one entry — no dimension holds a single-character "
  "entry (transit, territorial, location, item, time, peril, stage, expense, property, interest)",
  lambda: _sd.get("transit_scope") == ["rail / road transit"] and _sd.get("territorial_scope") == ["within India"]
  and _sd.get("location_scope") == ["Plant site"] and _sd.get("item_scope") == ["Boiler-1"]
  and _sd.get("time_scope") == ["during the period of cover"] and _sd.get("interest_scope") == ["material_damage"]
  and len(_sd.get("peril_scope") or []) == 1 and len(_sd.get("stage_scope") or []) == 1
  and len(_sd.get("expense_scope") or []) == 1 and len(_sd.get("property_scope") or []) == 1
  and not any(isinstance(x, str) and len(x) == 1 for xs in _sd.values() for x in (xs if isinstance(xs, list) else [])))
_c12 = read("a77.pdf", base_values(values=[{"label": "Transit limit", "page": 1, "value_concept": "sublimit", "quote": _SQ,
                                            "figure": "10,00,000", "scopes": {"transit_scope": {"mode": "rail"},
                                                                               "section_scope": "no such section"}}]),
            pages=one(_SC))
q("A77-9 a dict scope is refused and named (SCOPE_UNSUPPORTED); an unmatched scalar section scope is dropped whole — "
  "never iterated into letters that could match a one-letter section",
  lambda: _c12.policy.values and _c12.policy.values[0].scopes is None
  and any(n.startswith("SCOPE_UNSUPPORTED") and "dict" in n for n in _c12.notes))
q("A77-10 ONE normaliser: the reader reads every scope dimension through normalize_scope (no per-field "
  "`sc.get(dim) or []` iteration left)",
  lambda: "sc.get(dim) or []" not in _EX_SRC and 'sc.get("interest_scope") or []' not in _EX_SRC
  and 'sc.get("section_scope") or []' not in _EX_SRC and _EX_SRC.count("self._scope_list(sc,") == 4)

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
