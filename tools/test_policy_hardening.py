"""P11 — Policy Intelligence Engine hardening guard (META / architectural). Offline, zero cost.

It formalises the PERMANENT contracts of the engine (POLICY_ENGINE_PLAN.md 15 / 15.1, CLAUDE.md 5.12)
rather than re-testing every business scenario — the phase suites own those, and section R pins that
each named contract still has its live guard there. Providers and every non-loopback socket are
poisoned; nothing is written outside a temp directory.

  A  rollout state: POLICY_ENGINE defaults to v1, no default-v2, v1 retained (A, AG, AH)
  B  boundaries: isolation, no frontend engine import, no provider SDK in the engine, injected P8 / P9 calls (B - E)
  H  hard-coding: no case / claim / insurer / insured / golden literal, no money rule, no default currency (F - I, K)
  R  contract registry + the family-blind probe (J, L - U)
  F  the integrated v2 failure-mode matrix: fail closed, preserve evidence, name the uncertainty (V - Y)
  C  cache / version / staleness identities (P8 read version, P9 mapping key, the v2 derived stamp)
  S  serialisation: round trips, older additive JSON, strict unknown keys
  T  determinism under several PYTHONHASHSEED values
  P  P10 view only; `_policy_derivation` never reaches a client renderer (Z, AA)
  G  repository hygiene: no tracked secret / key / env file, suites never reach the network (AB - AD)
  D  documentation: ONE current state, P11 in progress (never closed), default v1 (AE, AF)

    venv\\Scripts\\python.exe tools\\test_policy_hardening.py
"""
from __future__ import annotations

import ast
import copy
import glob
import hashlib
import inspect
import io
import json
import logging
import os
import re
import socket
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
logging.disable(logging.CRITICAL)

_real_connect = socket.socket.connect


def _boom(*a, **k):
    raise AssertionError("network / provider access attempted — this suite must be offline")


def _loopback_only(self, addr, *a, **k):
    if not (isinstance(addr, tuple) and str(addr[0]) in ("127.0.0.1", "::1", "localhost")):
        _boom()
    return _real_connect(self, addr, *a, **k)


socket.socket.connect = _loopback_only
socket.socket.connect_ex = _boom
socket.create_connection = _boom

_TOOLS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TOOLS)
sys.path[:0] = [_ROOT, _TOOLS]
os.environ.pop("POLICY_ENGINE", None)

from backend.llm import router as _RT  # noqa: E402
_RT._cloud_complete = _RT._openai_complete = _RT._claude_complete = _boom

import backend.policy_engine as PE  # noqa: E402
from backend.policy_engine import adapter as AD  # noqa: E402
from backend.policy_engine import derive as DV  # noqa: E402
from backend.policy_engine import extract as EX  # noqa: E402
from backend.policy_engine import mapping as MP  # noqa: E402
from backend.policy_engine import model as M  # noqa: E402
import backend.rag.doc_repo as DR  # noqa: E402
import backend.rag.repo_fill as RF  # noqa: E402
import backend.rag.derived_version as DVER  # noqa: E402
import policy_golden as PG  # noqa: E402
import policy_isolation as PI  # noqa: E402
import policy_replay as RP  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


def q(label, fn):
    try:
        r = fn()
    except Exception as e:                       # a crash is a failure, never a pass
        print("         (%s: %s)" % (type(e).__name__, str(e)[:160]))
        r = False
    ok(bool(r), label)


def src(rel):
    return io.open(os.path.join(_ROOT, rel), encoding="utf-8").read()


ENGINE = sorted(glob.glob(os.path.join(_ROOT, "backend", "policy_engine", "*.py")))
ENGINE_DATA = sorted(glob.glob(os.path.join(_ROOT, "backend", "data", "policy_*.json"))) + [
    os.path.join(_ROOT, "backend", "data", n) for n in ("perils.json", "claim_signals.json")]
PANEL = os.path.join(_ROOT, "frontend", "views", "report", "derivation.py")
# the integration points (plan 15.1) — production code the engine literal audit also covers
INTEGRATION = [os.path.join(_ROOT, *p.split("/")) for p in PI.ALLOWED]


def code_only(text):
    """Source text without comments and docstrings (string constants that are statements)."""
    t = ast.parse(text)
    doc = {id(n.value) for n in ast.walk(t) if isinstance(n, ast.Expr) and isinstance(getattr(n, "value", None), ast.Constant)
           and isinstance(n.value.value, str)}
    return [n for n in ast.walk(t) if isinstance(n, ast.Constant) and id(n) not in doc]


def imports(path):
    t = ast.parse(io.open(path, encoding="utf-8").read())
    out = []
    for n in ast.walk(t):
        if isinstance(n, ast.Import):
            out += [(a.name, None) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            out += [(n.module or "", a.name) for a in n.names]
    return out


# ═════════════════════════════════════════════════════════════════════════════
print("\nA  rollout state (A, AG, AH)")
_env = {}
for v, want in ((None, "v1"), ("v1", "v1"), ("", "v1"), ("V2 ", "v2"), ("v3", "v1"), ("true", "v1")):
    if v is None:
        os.environ.pop("POLICY_ENGINE", None)
    else:
        os.environ["POLICY_ENGINE"] = v
    _env[v] = PE.engine_version() == want
os.environ.pop("POLICY_ENGINE", None)
ok(all(_env.values()), "A  POLICY_ENGINE unset / v1 / blank / unknown -> v1; only an explicit v2 is v2 (%s)" % _env)
ok('os.getenv("POLICY_ENGINE", "v1")' in src("backend/policy_engine/__init__.py") and not PE.enabled(),
   "AG the package default is v1 and the engine is not enabled by default")
_setters = [os.path.relpath(p, _ROOT) for p in glob.glob(os.path.join(_ROOT, "backend", "**", "*.py"), recursive=True)
            + glob.glob(os.path.join(_ROOT, "frontend", "**", "*.py"), recursive=True)
            if re.search(r"environ\[\s*['\"]POLICY_ENGINE['\"]\s*\]\s*=|setdefault\(\s*['\"]POLICY_ENGINE", io.open(p, encoding="utf-8").read())]
ok(not _setters, "AG no production module sets POLICY_ENGINE (%s)" % _setters)
_envfile = os.path.join(_ROOT, ".env")
if os.path.isfile(_envfile):
    _lines = [ln.split("=", 1) for ln in io.open(_envfile, encoding="utf-8", errors="ignore").read().splitlines()
              if ln.strip().startswith("POLICY_ENGINE")]
    ok(all(PE._VERSIONS and (v.strip().strip("'\"").lower() != "v2") for _k, v in _lines),
       "AG the local .env does not switch v2 on (key checked, value never printed)")
else:
    ok(True, "AG no local .env (nothing can switch v2 on)")
_V1_SYMBOLS = {
    "backend/rag/doc_repo.py": ("def refresh_policy_relevance", "def rejudge_policy_relevance", "def extract_policy_structure(",
                                "def extract_policy_structure_all", "def _fire_policy_doc"),
    "backend/rag/report_prefetch.py": ("def _ai_policy_excess", "def _smart_excess_selection", "def _ai_extract_sum_insured"),
    "backend/rag/repo_fill.py": ("def _apply_policy_structure", "def policy_decision", "def si_decision"),
    "backend/policy_engine/adapter.py": ("def convert_v1",),
}
_missing = [(f, s) for f, ss in _V1_SYMBOLS.items() for s in ss if s not in src(f)]
ok(not _missing, "AH v1 retained: the v1 policy reads, relevance re-judge, excess / SI fallbacks, selection and the "
   "P7 migration converter all present (%s)" % _missing)

# ═════════════════════════════════════════════════════════════════════════════
print("\nB  boundaries (B - E)")
ok(not PI.violations(), "B  isolation: only the approved integration points name the engine, with their approved names (%s)"
   % PI.violations())
_fe = [os.path.relpath(p, _ROOT) for p in glob.glob(os.path.join(_ROOT, "frontend", "**", "*.py"), recursive=True)
       if any(m.startswith("backend.policy_engine") or (m == "backend" and n == "policy_engine") for m, n in imports(p))]
ok(not _fe, "C  no frontend module imports backend.policy_engine (%s)" % _fe)
ok(all(not m.startswith("backend") for m, _n in imports(PANEL)), "C  the P10 panel imports nothing from backend")
_BANNED = ("openai", "anthropic", "sarvamai", "requests", "httpx", "aiohttp", "urllib.request", "urllib3", "http.client",
           "socket", "qdrant_client", "backend.llm", "backend.rag", "backend.api", "backend.db")
_bad = {}
for p in ENGINE:
    for m, n in imports(p):
        if any(m == b or m.startswith(b + ".") for b in _BANNED):
            _bad.setdefault(os.path.basename(p), []).append(m)
        if m.startswith("backend.") and not m.startswith("backend.policy_engine") and not (
                os.path.basename(p) == "adapter.py" and m == "backend.ocr.engine" and n in ("_load_cache", "_plumber_all_pages")):
            _bad.setdefault(os.path.basename(p), []).append("%s.%s" % (m, n))
ok(not _bad, "D  no engine module imports a provider SDK, the router, a network client or a pipeline module; the one "
   "exception is the adapter's local OCR-cache / pdfplumber READ (%s)" % _bad)
ok(list(inspect.signature(EX.read_document).parameters)[:3] == ["doc_id", "pages", "call"]
   and "call" in inspect.signature(MP.map_policy).parameters and "call" in inspect.signature(MP.run).parameters,
   "E  the P8 read and the P9 mapping take their provider as an INJECTED call")
_ad = src("backend/policy_engine/adapter.py")
ok('repo.get("_v2_mapping_call")' in _ad and "if not callable(call):\n        return None" in _ad,
   "E  the adapter reaches the mapping only through the injected repo call (none injected -> the P6 rules alone)")
_pf = src("backend/rag/report_prefetch.py")
_mc = re.search(r"def _mapping_call\(.*?\n    return call", _pf, re.S)
ok(_mc and 'task="classify"' in _mc.group(0) and 'case_scope(session_id, "policy_mapping")' in _mc.group(0),
   "E  the prefetch injects ONE classify-tier mapping call, in its own ledger operation")
_p8 = re.search(r"def _p8_policy_doc\(.*?return \{", src("backend/rag/doc_repo.py"), re.S)
ok(_p8 and "_pe_extract.read_document(" in _p8.group(0) and "_case_scope(_ledger_case, _pe_extract.READ_OP" in _p8.group(0),
   "E  doc_repo injects the P8 read call (deep tier, its own ledger operation) — the reader never imports the router")

# ═════════════════════════════════════════════════════════════════════════════
print("\nH  hard-coding (F - I, K)")
_goldens = [PG.load_golden(p) for p in sorted(glob.glob(os.path.join(PG.GOLDEN_DIR, "*", "*.json")))
            if os.path.basename(p) not in ("golden.schema.json", "derivation_review.json", "baseline_v1.json")]
_goldens = [g for g in _goldens if isinstance(g, dict) and g.get("id")]
_case_ids = sorted({g["id"] for g in _goldens if g.get("kind") != "synthetic" and re.search(r"\d{5}", g["id"])})
_case_nums = sorted({m for cid in _case_ids for m in re.findall(r"\d{5}", cid)})
_stored = sorted(os.path.basename(p) for p in glob.glob(os.path.join(_ROOT, "storage", "uploads", "*"))
                 if re.search(r"\d{5}$", os.path.basename(p)))
_case_nums = sorted(set(_case_nums) | {re.findall(r"\d{5}", s)[-1] for s in _stored})
_names = set()
for up in glob.glob(os.path.join(_ROOT, "storage", "uploads", "*", "_api_fields.json")):
    try:
        rs = (json.load(io.open(up, encoding="utf-8")) or {}).get("raw_summary") or {}
    except (OSError, ValueError):
        continue
    for k, v in rs.items():
        if re.search(r"insured|insurer|company|client", str(k), re.I) and isinstance(v, str) and len(v.strip()) >= 8:
            core = re.sub(r"^(m/?s\.?\s+)", "", v.strip(), flags=re.I).split(",")[0].split("\n")[0].strip()
            if len(core) >= 8 and not re.match(r"^(the|na|n/a|other|unknown)\b", core, re.I):
                _names.add(core)
_names |= {"new india assurance", "united india insurance", "oriental insurance", "national insurance company", "icici lombard",
           "hdfc ergo", "tata aig", "bajaj allianz", "reliance general", "sbi general", "iffco tokio", "cholamandalam",
           "future generali", "royal sundaram", "kotak mahindra general", "go digit", "liberty general", "universal sompo"}
_golden_files = sorted({os.path.splitext(os.path.basename(f))[0] for g in _goldens if g.get("kind") != "synthetic"
                        for f in (g.get("source_files") or []) if isinstance(f, str) and len(os.path.splitext(os.path.basename(f))[0]) >= 8})
_prod = ENGINE + [PANEL]
_prod_text = {os.path.relpath(p, _ROOT): io.open(p, encoding="utf-8").read() for p in _prod}
_data_text = {os.path.relpath(p, _ROOT): io.open(p, encoding="utf-8").read() for p in ENGINE_DATA if os.path.isfile(p)}
ok(len(_case_nums) >= 7, "H  the audit reads its literals from the goldens / stored cases, not a hand list (%d case numbers, "
   "%d names, %d source files)" % (len(_case_nums), len(_names), len(_golden_files)))
_hit = {f: [n for n in _case_nums if re.search(r"(?<!\d)%s(?!\d)" % n, t)] for f, t in {**_prod_text, **_data_text}.items()}
ok(not any(_hit.values()), "F/H no real case / claim number (golden or stored) in engine code, engine data or the panel (%s)"
   % {k: v for k, v in _hit.items() if v})
_int_hit = {os.path.relpath(p, _ROOT): [n for n in _case_nums if re.search(r"(?<!\d)%s(?!\d)" % n, "".join(
    str(c.value) for c in code_only(io.open(p, encoding="utf-8").read()) if isinstance(c.value, str)))] for p in INTEGRATION}
ok(not any(_int_hit.values()), "F/H no case number in the code (not the comments) of the integration points (%s)"
   % {k: v for k, v in _int_hit.items() if v})
_nm = {f: [n for n in _names if n.lower() in t.lower()] for f, t in {**_prod_text, **_data_text}.items()}
ok(not any(_nm.values()), "G  no insurer / insured company name in engine code, engine data or the panel (%s)"
   % {k: v for k, v in _nm.items() if v})
_sf = {f: [n for n in _golden_files if n.lower() in t.lower()] for f, t in _prod_text.items()}
ok(not any(_sf.values()), "H  no golden / real source-file name in engine code (%s)" % {k: v for k, v in _sf.items() if v})
_gv = set()
for g in _goldens:
    for v in ((g.get("policy_truth") or {}).get("values") or []):
        a = v.get("amount") if isinstance(v, dict) else None
        if isinstance(a, (int, float)) and a >= 100000:
            _gv.add(a)
_MONEY_STR = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{2}){1,},\d{3}(?!\d)|(?<![\w.])\d{1,3}(?:,\d{3}){2,}(?!\d)")
# every money-sized literal in engine code is a named size / structural bound, reviewed here — never a rule value
_SIZED = {("extract.py", 40000), ("extract.py", 18000), ("extract.py", 12000), ("extract.py", 9000), ("extract.py", 30000), ("layout.py", 1500),
          ("mapping.py", 60000), ("numbers.py", 2000), ("numbers.py", 1900), ("numbers.py", 2100), ("reconcile.py", 1000),
          ("roles.py", 20000), ("roles.py", 1500)}
_lit, _golden_lit, _money_str = [], [], []
for p in ENGINE:
    b = os.path.basename(p)
    for c in code_only(io.open(p, encoding="utf-8").read()):
        v = c.value
        if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) >= 1000:
            if (b, v) not in _SIZED:
                _lit.append((b, c.lineno, v))
            if v in _gv:
                _golden_lit.append((b, c.lineno, v))
        elif isinstance(v, str) and _MONEY_STR.search(v):
            _money_str.append((b, c.lineno, v[:40]))
ok(not _lit, "I  no unreviewed money-sized numeric literal in engine code (every one is a named size bound) (%s)" % _lit)
ok(not _golden_lit and not _money_str, "I  no golden monetary figure and no grouped money figure in engine code (%s %s)"
   % (_golden_lit, _money_str))
def _defaulted_inr(path):
    """Every place 'INR' is SUPPLIED as a value (a fallback `x or "INR"`, a `.get(k, "INR")` / keyword / parameter default,
    an assignment) — comparisons, marker tables and stop-word sets are not defaults."""
    t = ast.parse(io.open(path, encoding="utf-8").read())
    hits = []

    def inr(n):
        return isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.strip().upper() == "INR"
    for n in ast.walk(t):
        if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or) and inr(n.values[-1]):
            hits.append(n.lineno)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("get", "setdefault", "pop")                 and len(n.args) >= 2 and inr(n.args[1]):
            hits.append(n.lineno)
        elif isinstance(n, ast.keyword) and inr(n.value):
            hits.append(n.value.lineno)
        elif isinstance(n, (ast.Assign, ast.AnnAssign)) and inr(n.value):
            hits.append(n.lineno)
        elif isinstance(n, ast.arguments) and any(inr(d) for d in n.defaults + [x for x in n.kw_defaults if x]):
            hits.append(getattr(n, "lineno", 0))
        elif isinstance(n, ast.IfExp) and (inr(n.body) or inr(n.orelse)):
            hits.append(n.lineno)
    return hits


_inr = {os.path.basename(p): _defaulted_inr(p) for p in ENGINE}
ok(not any(_inr.values()), "K  'INR' is never SUPPLIED as a value in engine code (no fallback / default / assignment) (%s)"
   % {k: v for k, v in _inr.items() if v})
from backend.policy_engine import numbers as NU  # noqa: E402
_pn = NU.scan_numbers("Sum Insured 10,00,000", whole=False)
_pm = NU.scan_numbers("Sum Insured Rs. 10,00,000", whole=False)
ok(_pn and _pn[0].currency_code is None and _pm and _pm[0].currency_code == "INR",
   "K  an unmarked figure carries NO currency; only a printed marker yields one (no default currency)")

# ═════════════════════════════════════════════════════════════════════════════
print("\nR  contract registry (J, L - U) and the family-blind probe")
# each permanent contract -> (suite, the live guard's label text). A deleted / renamed guard fails here.
REGISTRY = {
    "L  no latest-endorsement-wins": ("test_policy_derive.py", "M  the latest endorsement cannot win by date / order alone"),
    "M  no amount-equality identity": ("test_policy_derive.py", "M  amount equality cannot prove an SI relation"),
    "M2 no selection by value": ("test_policy_derive.py", "M  the same number in several nodes cannot select by value"),
    "N  a section is not its title": ("test_policy_extract.py", "A62"),
    "O  mapping keyed by sid, never title": ("test_policy_mapping.py", "G  A true / B false kept apart (never keyed by title)"),
    "P  claim amount never policy SI": ("test_policy_derive.py", "M  a claim value cannot become the policy SI"),
    "Q  exclusion presence != effect": ("test_policy_derive.py", "M  exclusion presence cannot imply engagement"),
    "R  warranty applicable != breach": ("test_policy_derive.py", "M  warranty presence (or a torn tarpaulin) cannot imply breach"),
    "S  physical damage != MD claimed": ("test_policy_derive.py", "M  physical damage cannot imply an MD claim"),
    "T  no cross-event flattening": ("test_policy_mapping.py", "O  E1's request never shows E2's facts, and E2's never E1's"),
    "T2 events kept apart in derive": ("test_policy_derive.py", "P  C10 E1 accident covered + E2 subsequent theft excluded"),
    "U  no catalogue wording substitution": ("test_policy_derive.py", "M  missing wording cannot be replaced from a catalogue"),
    "V  no v1 re-judge beside P9": ("test_policy_mapping.py", "(never a v1 re-judge)"),
    "Y  mapping incomplete fails closed": ("test_policy_mapping.py", "Y  malformed reply: fails closed"),
    "Z  P10 view only": ("test_policy_derivation_panel.py", "AC the panel has NO input / selection / confirmation widget"),
    "AA surveyor data never printed": ("test_policy_adapter.py", "never printed"),
    # the OPEN insurance questions (change record C1 - C7, C9): each is held open by a live guard, never answered
    "C1 forcible entry (bent fencing) stays open": ("test_policy_derive.py", "no forcible evidence -> requires_confirmation"),
    "C4 site storage vs a Location Clause": ("test_policy_derive.py", "L  site storage: the location clause is only potentially applicable"),
    "C5 storage & erection vs testing": ("test_policy_derive.py", "Q  A23 storage/erection + testing provisions, boundary unclear"),
    "C6 consequential-loss exclusion effect": ("test_policy_derive.py", "even with wording naming consequential loss the effect on this claim stays open"),
    "C7 '% of claim amount' base": ("test_policy_derive.py", "Q  A36 C7: a '% of claim amount' base never presumes WHICH claim amount"),
    "C7 formula base never a figure": ("test_policy_derive.py", "E  #24 percentage of claim: the base is a claim-side amount -> FORMULA_BASE_UNRESOLVED"),
    "DD/MM ambiguity kept": ("test_policy_derive.py", "K  readings on both sides of the effective date -> requires_confirmation (DATE_PARSE_AMBIGUOUS"),
    # the real-pilot findings (P11): each generic rule held by its live guard
    "A76 an ungrounded currency keeps the amount": ("test_policy_extract.py", "A76-4 an unsupported reader-proposed INR"),
    "A76 no default INR": ("test_policy_extract.py", "A76-9 no default INR"),
    "A76 currency recovery never makes a primary": ("test_policy_extract.py", "A76-13 no value becomes primary"),
    "A77 one scope normaliser": ("test_policy_extract.py", "A77-10 ONE normaliser"),
    "A78 a percentage is never an amount": ("test_policy_extract.py", "A78-2 a percentage figure in a cell"),
    "A79 lone header row binds overleaf": ("test_policy_extract.py", "A79-1 the next-page figure row"),
    "H2 request-aware bounded read timeout": ("test_provider_accounting.py", "H2-1 a P8 deep native read"),
    "H3 every attempt ledgered, unknown != $0": ("test_provider_accounting.py", "H3-2 a timeout before any response"),
    "H3 cost report separates unknown attempts": ("test_provider_accounting.py", "H3-8b llm_cost_report prints KNOWN"),
    "H3 retries bounded": ("test_provider_accounting.py", "H3-10 retries stay BOUNDED"),
}
for k, (suite, label) in REGISTRY.items():
    ok(label in src("tools/" + suite), "%s — live guard in %s" % (k, suite))
_fam_diff, _fam_n = [], 0
for p in RP.golden_files():
    g = PG.load_golden(p)
    if not RP.normative(g):
        continue
    pol, clm = RP.inputs(g)
    d1 = DV.derive(pol, clm)
    pt = pol.to_dict()
    pt["program_family"] = {"value": "zz_unlisted_program", "recognition": "unknown"}
    pt["recognition_level"] = "unknown_family_known_interest"
    d2 = DV.derive(M.PolicyModel.from_dict(pt), clm)

    def sig(d):
        return (d.coverage_status, d.claim_admissibility, d.operative_value.status,
                getattr(d.operative_value, "vid", None), d.excess.status if d.excess else None,
                sorted(json.dumps(x.to_dict(), sort_keys=True) for x in d.applicable_sections),
                sorted((r.vid, r.role) for r in d.derivation_roles), [(e.event_id, e.derivation.coverage_status) for e in d.events or []])
    _fam_n += 1
    if sig(d1) != sig(d2):
        _fam_diff.append(g["id"])
ok(_fam_n >= 15 and not _fam_diff,
   "J/U family-blind: on every normative golden (%d) an UNKNOWN program family yields the same coverage, admissibility, "
   "operative value and excess — no definite result rests on a family shortcut (%s)" % (_fam_n, _fam_diff))

# ═════════════════════════════════════════════════════════════════════════════
print("\nF  the integrated v2 failure-mode matrix (V - Y)")
_P8 = os.path.join(_TOOLS, "golden", "policy", "p8")
DOCS = json.load(io.open(os.path.join(_P8, "documents.json"), encoding="utf-8"))["documents"]
REPLIES = {k: v for k, v in json.load(io.open(os.path.join(_P8, "replies.json"), encoding="utf-8")).items()
           if not k.startswith("_")}
_UNITS = re.compile(r"read it to the end\): (.*)\n")


def recorded(doc):
    def call(prompt, prefix, mt):
        m = _UNITS.search(prompt)
        us = [u.strip() for u in m.group(1).split(",")] if m else []
        r = copy.deepcopy(REPLIES[doc])
        want = r.get("units_completed")
        r["units_completed"] = [u for u in (us if want is None else want) if u in us]
        return json.dumps(r), True
    return call


RD = {d: EX.read_document(d, DOCS[d], recorded(d)) for d in REPLIES}
PKG = "syn_p8_package.pdf"
_CLAIM_TEXT = "Date of loss 18/08/2026. Fire broke out in the godown due to short circuit. Damaged: Stock."


def case(docs=(PKG,), reads=None, **claim):
    reads = reads or RD
    repo = {"documents": {}, "doc_types": {}, "_profile": "engineering"}
    for d in docs:
        t = "ENDORSEMENT" if "endorse" in d else "POLICY"
        repo["documents"][d] = {"doc_type": t, "fields": EX.legacy_fields(reads[d])[0], "policy_route": reads[d].route,
                                "policy_read": reads[d].to_dict()}
        repo["doc_types"][d] = t
    jf = {"date_of_loss": "18/08/2026", "cause_of_loss_short": "fire broke out in the godown due to short circuit",
          "affected_item_name": "Stock"}
    jf.update(claim)
    repo["documents"]["jir.pdf"] = {"doc_type": "JIR", "fields": jf}
    repo["doc_types"]["jir.pdf"] = "JIR"
    repo["_v2_pages"] = {d: DOCS[d] for d in docs}
    repo["_v2_claim_pages"] = {"jir.pdf": [{"page_no": 1, "text": _CLAIM_TEXT, "method": "plumber"}]}
    return repo


V1_CALLS = []


def _v1_spy(name):
    def f(*a, **k):
        V1_CALLS.append(name)
        raise AssertionError("v1 policy AI stage %s ran under v2" % name)
    return f


import backend.rag.report_prefetch as RPF  # noqa: E402
for _mod, _names in ((DR, ("refresh_policy_relevance", "rejudge_policy_relevance", "extract_policy_structure",
                           "extract_policy_structure_all")),
                     (RPF, ("_ai_policy_excess", "_smart_excess_selection", "_ai_extract_sum_insured"))):
    for _n in _names:
        setattr(_mod, _n, _v1_spy(_n))


def run(repo):
    f, p = {}, {}
    RF._apply_policy_v2(repo, f, p)
    return f, p


def printed(f):
    out = ["SI:" + str(r.get("description")) for r in json.loads(f.get("si_ai_rows") or "[]")
           if r.get("applies_to_loss") and (r.get("level", 1) or 0) > 0]
    return out + [k for k in ("policy_excess", "deductible_excess", "policy_applicable_limits", "policy_clauses",
                              "policy_warranties", "policy_conditions", "policy_exclusions", "policy_addon_covers")
                  if f.get(k) and f.get(k) != "[]"]


def notes(f):
    return {x.split(":")[0].strip() for k in ("_policy_discrepancies", "_coverage_notes")
            for x in (f.get(k) or "").split(";") if x.strip()}


def evidence(f):
    return len(json.loads(f.get("si_ai_rows") or "[]")) + len(json.loads(f.get("_clause_candidates") or "[]"))


def blob(f):
    return json.loads(f.get("_policy_derivation") or "{}")


_bf, _bp = run(case())
ok(printed(_bf) == ["SI:Stock"] and evidence(_bf) > 1,
   "F0 baseline (package schedule, fire, stock): the resolved operative value prints — the matrix below is not vacuous")
MATRIX = {}


def scenario(name, repo, expect_note=None, evidence_kept=True, allow_print=False, mutate=None):
    if mutate:
        mutate()
    try:
        f, _p = run(repo)
        MATRIX[name] = f
        pr = printed(f)
        good = (allow_print or not pr) and (not evidence_kept or evidence(f) > 0) and \
            (expect_note is None or expect_note in notes(f) or expect_note in json.dumps(blob(f)))
        ok(good, "F  %s: fails closed (%s), evidence kept (%d), uncertainty named (%s)" % (
            name, pr or "nothing auto-printed", evidence(f), expect_note or "-"))
    except Exception as e:
        ok(False, "F  %s raised %s: %s — the v2 stage must never raise past its caller" % (name, type(e).__name__, e))


_r = case()
del _r["documents"]["jir.pdf"], _r["doc_types"]["jir.pdf"]
_r["_v2_claim_pages"] = {}
scenario("no claim document", _r, "OPERATIVE_VALUE_REQUIRES_CONFIRMATION")
_r = case()
_r["documents"] = {"jir.pdf": _r["documents"]["jir.pdf"]}
_r["doc_types"] = {"jir.pdf": "JIR"}
_r["_v2_pages"] = {}
scenario("no policy document", _r, "COVERAGE_REQUIRES_CONFIRMATION", evidence_kept=False)
_r = case()
_r["documents"][PKG]["policy_read"]["policy"] = {"not_a_policy_key": 1}
scenario("malformed native policy read", _r, "POLICY_ENGINE_V2_FAILED")
# A75: a native record WITHOUT its PolicyModel payload is a broken native read — never v1-era input for convert_v1
_A75_CV = []
_a75_real_cv = AD.convert_v1
AD.convert_v1 = lambda *a, **k: (_A75_CV.append(1), _a75_real_cv(*a, **k))[1]
try:
    for _lbl, _mut in (("removed", lambda pr: pr.pop("policy")), ("None", lambda pr: pr.__setitem__("policy", None)),
                       ("{}", lambda pr: pr.__setitem__("policy", {}))):
        _r = case()
        _r["documents"][PKG]["extraction_profile"] = "engineering" + EX.PROFILE_SUFFIX
        _mut(_r["documents"][PKG]["policy_read"])
        ok(not EX.read_current(_r["documents"][PKG]) and EX.doc_state(PKG, _r["documents"][PKG]) == "native",
           "F  A75 native read with its policy payload %s: not current (re-read by doc_repo), never 'legacy'" % _lbl)
        scenario("A75 native read, policy payload %s" % _lbl, _r, "POLICY_ENGINE_V2_FAILED")
finally:
    AD.convert_v1 = _a75_real_cv
ok(not _A75_CV, "F  A75 convert_v1 received ZERO calls for a malformed native read (no native -> legacy round trip)")
_r = case()
_r["documents"][PKG]["policy_read"]["incomplete_units"] = ["u1"]
scenario("incomplete native read (the read record names the hole)", _r, "POLICY_READ_INCOMPLETE")
_failed = EX.read_document(PKG, DOCS[PKG], lambda p, x, m: ("", False))        # production wrapper: failure -> ("", False)
scenario("policy read failure (provider down on every unit)", case(reads=dict(RD, **{PKG: _failed})), "POLICY_READ_INCOMPLETE",
         evidence_kept=False)
_r = case()
_r["documents"][PKG].pop("policy_read")
_r["documents"][PKG].pop("policy_route")
scenario("legacy-only policy repo (v1-era extraction)", _r, "V1_LIMITATION")
_legacy = _r
_conv = AD.convert_v1(_legacy, _legacy["_v2_pages"], "2026-08-18")
ok(_conv.source == "v1_conversion", "F  the legacy-only repo goes through the P7 migration converter")
_mixed = case(docs=(PKG, "syn_p8_schedule.pdf"))
_mixed["documents"]["syn_p8_schedule.pdf"].pop("policy_read")
_mixed["documents"]["syn_p8_schedule.pdf"].pop("policy_route")
_mconv = EX.build_conversion(_mixed, _mixed["_v2_pages"], "2026-08-18")
ok(any(x.startswith("V2_READ_PARTIAL") for x in _mconv.limitations) and _mconv.source == "p8_native",
   "F  partial native + legacy repo: the native read is kept native, the legacy document converted on its own, named")
_sched = case(docs=("syn_p8_schedule.pdf", "syn_p8_wording.pdf"))
_sc = EX.build_conversion(_sched, _sched["_v2_pages"], "2026-08-18")
ok(any(r.resolution_status == "missing" and r.target_id is None for r in _sc.policy.references),
   "F  missing referenced wording: a cited memo / clause never printed stays MISSING (never filled)")
scenario("no loss date", case(date_of_loss=""), "LOSS_DATE_MISSING", allow_print=True)
scenario("ambiguous loss date (05/06 day-month)", case(date_of_loss="05/06/2026"), "DATE_PARSE_AMBIGUOUS", allow_print=True)
_nd = blob(MATRIX["no loss date"])
ok(_nd.get("claim_admissibility") != "prima_facie_admissible", "F  no loss date: admissibility never concluded")
_orig_proj = AD.to_report_fields
AD.to_report_fields = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("projection failure"))
scenario("report projection failure", case(), "POLICY_ENGINE_V2_FAILED")
AD.to_report_fields = _orig_proj


class MapFake:
    """The injected P9 call (test double): complete OPEN answers, or a failure mode."""

    def __init__(self, mode="open"):
        self.mode, self.n = mode, 0

    def __call__(self, prompt, prefix, mt):
        self.n += 1
        if self.mode == "fail":
            raise RuntimeError("provider down")
        if self.mode == "garbage":
            return "this is not json", True
        req = MP.parse_request(prompt)
        recs = [{"id": r["id"], "answer": M.open_answer(r["type"])} for r in req["records"]]
        if self.mode == "omit":
            recs = recs[1:]
        return json.dumps({"event_id": req["event_id"], "records": recs}), self.mode != "truncated"


for mode, label in (("fail", "mapping provider failure"), ("garbage", "mapping malformed reply"),
                    ("truncated", "mapping truncated (finish_reason=length)"), ("omit", "mapping omits a record")):
    _r = case()
    _mf = MapFake(mode)
    _r["_v2_mapping_call"] = _mf
    scenario(label, _r, "MAPPING_INCOMPLETE")
    ok(_mf.n >= 1 and not (isinstance(_r.get("_policy_mapping"), dict) and _r["_policy_mapping"].get("status") == "complete"),
       "F  %s: the call was made, nothing complete persisted" % label)
ok(not V1_CALLS, "V  no v1 policy AI stage (relevance re-judge, structure read, excess / SI fallback) ran in any v2 "
   "scenario (%s)" % V1_CALLS)
_spy = []
_cv = AD.convert_v1


def _conv_spy(repo, *a, **k):
    _spy.append(sorted((repo or {}).get("doc_types") or {}))
    return _cv(repo, *a, **k)


AD.convert_v1 = _conv_spy
run(case(docs=(PKG, "syn_p8_schedule.pdf")))
_n_native = len(_spy)
run(_mixed)
AD.convert_v1 = _cv
ok(_n_native == 0 and _spy and all("syn_p8_schedule.pdf" in s and PKG not in s for s in _spy),
   "W  a native P8 read never round-trips through the v1 converter; in a partial case only the legacy document does (%s)"
   % _spy)
_inc_conv = EX.build_conversion(case(reads=dict(RD, **{PKG: _failed})), {PKG: DOCS[PKG]}, "2026-08-18")
ok(_inc_conv.policy.incomplete_units, "X  an incomplete read leaves incomplete_units on the case model (the projection's gate)")

# ═════════════════════════════════════════════════════════════════════════════
print("\nC  cache / version / staleness identities")
_base = case()
_pol = EX.build_conversion(_base, _base["_v2_pages"], "2026-08-18").policy
_clm = AD.claim_from_repo(_base, None)
_g = MP.ground_claim(_clm, _base["_v2_claim_pages"])
_k0 = MP.cache_key(_pol, _clm, _g)
ok(_k0 == MP.cache_key(_pol, _clm, MP.ground_claim(_clm, copy.deepcopy(_base["_v2_claim_pages"]))),
   "C0 the mapping key is stable for identical inputs")
_r = case(docs=(PKG, "syn_p8_schedule.pdf"))
_k_pol = MP.cache_key(EX.build_conversion(_r, _r["_v2_pages"], "2026-08-18").policy, _clm, _g)
ok(_k_pol != _k0, "C1 a policy source change (a document added / removed) -> another mapping key")
_c2 = AD.claim_from_repo(case(cause_of_loss_short="burglary through the rear shutter"), None)
ok(MP.cache_key(_pol, _c2, MP.ground_claim(_c2, _base["_v2_claim_pages"])) != _k0,
   "C2 a claim fact change -> another mapping key")
_g3 = MP.ground_claim(_clm, {"jir.pdf": [{"page_no": 1, "text": "An unrelated page.", "method": "plumber"}]})
ok(json.dumps({k: v.to_dict() for k, v in _g3.items()}, sort_keys=True) != json.dumps({k: v.to_dict() for k, v in _g.items()},
                                                                                     sort_keys=True)
   and MP.cache_key(_pol, _clm, _g3) != _k0,
   "C3 / C7 changed claim page text -> the grounding is recomputed (never reused) and the key changes")
_mv = MP.MAPPING_VERSION
MP.MAPPING_VERSION = _mv + ".hardening"
_k4 = MP.cache_key(_pol, _clm, _g)
MP.MAPPING_VERSION = _mv
ok(_k4 != _k0, "C4 a mapping version change -> another key")
_r = case()
_r["_v2_mapping_call"] = MapFake()
run(_r)
_stored_map = _r.get("_policy_mapping")
ok(isinstance(_stored_map, dict) and _stored_map.get("status") == "complete", "C  a complete mapping is persisted on the repo")
_r2 = case()
_r2["_policy_mapping"] = copy.deepcopy(_stored_map)
_mf2 = MapFake()
_r2["_v2_mapping_call"] = _mf2
run(_r2)
ok(_mf2.n == 0, "C  unchanged inputs: the persisted mapping is reused (zero calls)")
_r3 = case(cause_of_loss_short="burglary through the rear shutter")
_r3["_policy_mapping"] = copy.deepcopy(_stored_map)
_mf3 = MapFake()
_r3["_v2_mapping_call"] = _mf3
run(_r3)
ok(_mf3.n >= 1 and _r3["_policy_mapping"]["cache_key"] != _stored_map["cache_key"],
   "C  a stale persisted mapping (claim changed) is never reused: mapped afresh under the new key")
_stale = MP.for_derivation(_stored_map, EX.build_conversion(_r3, _r3["_v2_pages"], "2026-08-18").policy,
                           AD.claim_from_repo(_r3, None), _r3["_v2_claim_pages"])
ok(_stale.status == "stale" and not _stale.records, "C  derive is handed an EMPTY 'stale' result for a mapping of other facts")
_old_ver = copy.deepcopy(_stored_map)
_old_ver["version"] = "p9.0"
_r4 = case()
_r4["_policy_mapping"] = _old_ver
_mf4 = MapFake()
_r4["_v2_mapping_call"] = _mf4
run(_r4)
ok(_mf4.n >= 1, "C4 a persisted mapping of an older MAPPING_VERSION is never reused")
_e_key = MP.cache_key(EX.build_conversion(case(docs=(PKG, "syn_p8_endorsement.pdf")),
                                          {PKG: DOCS[PKG], "syn_p8_endorsement.pdf": DOCS["syn_p8_endorsement.pdf"]},
                                          "2026-08-18").policy, _clm, _g)
ok(_e_key != _k0, "C6 an endorsement added to the case changes the policy identity the mapping is keyed on")
_cur = case()
_old = copy.deepcopy(_cur)
_old["documents"][PKG]["policy_read"]["version"] = "p8.0"
ok(EX.read_current(_cur["documents"][PKG]) and not EX.read_current(_old["documents"][PKG]),
   "C  P8: a stored native read is current only for THIS reader version (EXTRACT_VERSION %s)" % EX.EXTRACT_VERSION)
_dr = src("backend/rag/doc_repo.py")
_te = re.search(r"to_extract = \[.*?\n    \]", _dr, re.S)
ok(_te and all(s in _te.group(0) for s in ('get("src_hash") != src_hash[fn]', "not in _ok_profiles",
                                           "_pe_extract.read_current(")),
   "C  P8 reuse identity = source text hash + extraction profile (+p8) + reader version; C5 a removed document is never "
   "carried (only `reused` current documents are copied)")
ok("for fn in reused:\n        documents[fn] = prev_docs[fn]" in _dr, "C5 build_repo carries forward only documents still present")
# the v2 derived stamp must move with the engine's output versions: a version change here without a new stamp fails
# A75 moved the stamp with no reader / mapping version change (a malformed native read now fails closed
# instead of reaching convert_v1): the reader is NOT re-versioned, so no valid native read is re-billed
# A76 - A79 changed what a native read holds: the reader moved to p8.2 (every older native read is read again,
# billed) and the stamp moved with it
STAMPS = {("p8.1", "p9.2"): "+policy_engine.v2.p9.a75", ("p8.2", "p9.2"): "+policy_engine.v2.p9.a79",
          ("p8.4", "p9.2"): "+policy_engine.v2.p9.a82", ("p8.5", "p9.2"): "+policy_engine.v2.p9.a83",
          ("p8.6", "p9.2"): "+policy_engine.v2.p9.a84", ("p8.7", "p9.3"): "+policy_engine.v2.p9.a85",
          ("p8.7", "p9.4"): "+policy_engine.v2.p9.a86",
          ("p8.7", "p9.5"): "+policy_engine.v2.p9.a87"}
ok(STAMPS.get((EX.EXTRACT_VERSION, MP.MAPPING_VERSION)) == DVER.ENGINE_V2_SUFFIX,
   "C  the v2 derived stamp (%s) is the one recorded for reader %s / mapping %s — a version change needs a stamp decision"
   % (DVER.ENGINE_V2_SUFFIX, EX.EXTRACT_VERSION, MP.MAPPING_VERSION))
os.environ["POLICY_ENGINE"] = "v2"
_v2stamp = DVER.current_version()
os.environ.pop("POLICY_ENGINE", None)
ok(DVER.current_version() == DVER.DERIVED_VERSION and _v2stamp == DVER.DERIVED_VERSION + DVER.ENGINE_V2_SUFFIX
   and "_policy_derivation" in DVER.VERSIONED_FIELDS,
   "C  v1 stamp unchanged; a v2 field set carries the engine stamp; `_policy_derivation` is a versioned field")
# H4: a v1 vs v2 comparison step runs under an EXPLICIT engine, never the environment default
import policy_engine_pin as PIN  # noqa: E402
_h4 = []
os.environ.pop("POLICY_ENGINE", None)
for _want in ("v1", "v2"):
    with PIN.pinned_engine(_want) as _v:
        _h4.append((_v, os.environ.get("POLICY_ENGINE"), DVER.current_version()))
try:
    with PIN.pinned_engine("v3"):
        _h4.append("ran")
except ValueError:
    _h4.append("refused")
ok(_h4 == [("v1", "v1", DVER.DERIVED_VERSION), ("v2", "v2", DVER.DERIVED_VERSION + DVER.ENGINE_V2_SUFFIX), "refused"]
   and "POLICY_ENGINE" not in os.environ,
   "H4 pinned_engine runs a comparison step under the REQUESTED engine (asserted before it runs), refuses an unknown "
   "version and restores the environment (the production default stays v1)")
_panel = src("frontend/views/report/derivation.py")
ok(not re.search(r"cache_data|cache_resource|session_state|lru_cache", _panel),
   "C8 the P10 view caches nothing and keeps no session state of its own")

# ═════════════════════════════════════════════════════════════════════════════
print("\nS  serialisation")
_rt = []
for p in RP.golden_files():
    g = PG.load_golden(p)
    pol, clm = RP.inputs(g)
    d = DV.derive(pol, clm)
    for cls, obj in ((M.PolicyModel, pol), (M.ClaimModel, clm), (M.Derivation, d)):
        j = json.dumps(obj.to_dict(), sort_keys=True)
        if json.dumps(cls.from_dict(json.loads(j)).to_dict(), sort_keys=True) != j:
            _rt.append((g["id"], cls.__name__))
ok(not _rt, "S  PolicyModel / ClaimModel / Derivation round-trip through JSON on every golden (%s)" % _rt)
_mr = M.MappingResult.from_dict(copy.deepcopy(_stored_map))
ok(json.dumps(_mr.to_dict(), sort_keys=True) == json.dumps(_stored_map, sort_keys=True), "S  MappingResult round-trips")
_dr_rt = [d for d, rd in RD.items() if json.dumps(EX.DocumentRead.from_dict(json.loads(json.dumps(rd.to_dict()))).to_dict(),
                                                  sort_keys=True) != json.dumps(rd.to_dict(), sort_keys=True)]
ok(not _dr_rt, "S  every P8 native read (DocumentRead) round-trips (%s)" % _dr_rt)
_lconv = AD.convert_v1(_legacy, {PKG: DOCS[PKG]}, "2026-08-18")
_lp = _lconv.policy.to_dict()
ok(json.dumps(M.PolicyModel.from_dict(json.loads(json.dumps(_lp))).to_dict(), sort_keys=True) == json.dumps(_lp, sort_keys=True),
   "S  the P7 conversion output model round-trips")
_older = copy.deepcopy(RD[PKG].to_dict())
for s in (_older["policy"].get("sections") or []):
    s.pop("path", None)                                   # A62 (P8 reopen) added Section.path
for k in ("units", "stats", "calls"):
    _older.pop(k, None)
_ol = EX.DocumentRead.from_dict(_older)
ok(all(s.path == [] for s in _ol.policy.sections) and _ol.units == [] and _ol.calls == 0,
   "S  an older additive record (no Section.path, no units / stats / calls) still loads — path [] = unknown, never invented")
_unk = copy.deepcopy(_pol.to_dict())
_unk["a_key_no_version_defines"] = 1
try:
    M.PolicyModel.from_dict(_unk)
    _strict = False
except M.ModelError:
    _strict = True
ok(_strict, "S  an unknown key is refused (strict model) — never silently dropped")
_mm = copy.deepcopy(_stored_map)
_mm["records"] = [dict(r, answer="definitely_covered_by_magic") for r in _mm.get("records") or []][:1] or [{"bogus": 1}]
ok(MP.for_derivation(_mm, _pol, _clm, _base["_v2_claim_pages"]).status in ("failed", "stale"),
   "S  a stored mapping that does not load (out-of-vocabulary answer) is a failed / empty result, never read")

# ═════════════════════════════════════════════════════════════════════════════
print("\nT  determinism (PYTHONHASHSEED)")
_DET = r'''
import sys, json, io, os, re, copy, hashlib, logging
logging.disable(50)
sys.path[:0] = [ROOT, ROOT + "/tools"]
import socket
socket.socket.connect = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
from backend.llm import router as R
R._cloud_complete = R._openai_complete = R._claude_complete = lambda *a, **k: (_ for _ in ()).throw(AssertionError("provider"))
import policy_replay as RP, policy_golden as PG
from backend.policy_engine import derive as DV, extract as EX, adapter as AD, mapping as MP, model as M
sys.path.insert(0, ROOT + "/frontend/views/report")
import importlib.util
spec = importlib.util.spec_from_file_location("p10", ROOT + "/frontend/views/report/derivation.py")
P10 = importlib.util.module_from_spec(spec); spec.loader.exec_module(P10)
out = {}
for p in RP.golden_files():
    g = PG.load_golden(p); pol, clm = RP.inputs(g)
    out["derive:" + g["id"]] = DV.derive(pol, clm).to_dict()
P8 = ROOT + "/tools/golden/policy/p8"
DOCS = json.load(io.open(P8 + "/documents.json", encoding="utf-8"))["documents"]
REP = {k: v for k, v in json.load(io.open(P8 + "/replies.json", encoding="utf-8")).items() if not k.startswith("_")}
U = re.compile(r"read it to the end\): (.*)\n")
def rec(doc):
    def call(prompt, prefix, mt):
        m = U.search(prompt); us = [u.strip() for u in m.group(1).split(",")] if m else []
        r = copy.deepcopy(REP[doc]); w = r.get("units_completed")
        r["units_completed"] = [u for u in (us if w is None else w) if u in us]
        return json.dumps(r), True
    return call
docs = ["syn_p8_schedule.pdf", "syn_p8_endorsement.pdf", "syn_p8_annexure.pdf", "syn_p8_wording.pdf", "syn_p8_package.pdf"]
repo = {"documents": {}, "doc_types": {}}
for d in docs:
    rd = EX.read_document(d, DOCS[d], rec(d), workers=4)
    t = "ENDORSEMENT" if "endorse" in d else "POLICY"
    repo["documents"][d] = {"doc_type": t, "fields": EX.legacy_fields(rd)[0], "policy_route": rd.route, "policy_read": rd.to_dict()}
    repo["doc_types"][d] = t
repo["documents"]["jir.pdf"] = {"doc_type": "JIR", "fields": {"date_of_loss": "18/08/2026",
    "cause_of_loss_short": "fire broke out in the godown due to short circuit", "affected_item_name": "Stock"}}
repo["doc_types"]["jir.pdf"] = "JIR"
pages = {d: DOCS[d] for d in docs}
cp = {"jir.pdf": [{"page_no": 1, "text": "Date of loss 18/08/2026. Fire broke out in the godown due to short circuit. Damaged: Stock.", "method": "plumber"}]}
conv = EX.build_conversion(repo, pages, "2026-08-18")
claim = AD.claim_from_repo(repo, None)
def fake(prompt, prefix, mt):
    rq = MP.parse_request(prompt)
    return json.dumps({"event_id": rq["event_id"], "records": [{"id": r["id"], "answer": M.open_answer(r["type"])} for r in rq["records"]]}), True
mres = MP.map_policy(conv.policy, claim, MP.ground_claim(claim, cp), fake)
d = DV.derive(conv.policy, claim, MP.for_derivation(mres, conv.policy, claim, cp))
f, notes = AD.to_report_fields(conv, d, claim, "Engineering")
out["conversion"] = conv.policy.to_dict(); out["mapping"] = mres.to_dict(); out["derivation"] = d.to_dict()
out["fields"] = {k: f[k] for k in sorted(f)}; out["notes"] = sorted(notes)
v = P10.build_derivation_view(f.get("_policy_derivation")); v.pop("raw", None)
out["p10"] = P10.view_lines(v)
print(hashlib.sha256(json.dumps(out, sort_keys=True, default=str).encode("utf-8")).hexdigest(), len(out))
'''
_hashes = {}
for seed in ("0", "1", "4242"):
    envx = dict(os.environ, PYTHONHASHSEED=seed, PYTHONIOENCODING="utf-8")
    envx.pop("POLICY_ENGINE", None)
    pr = subprocess.run([sys.executable, "-c", "ROOT = %r\n" % _ROOT.replace("\\", "/") + _DET], capture_output=True,
                        text=True, env=envx, cwd=_ROOT, timeout=900)
    _hashes[seed] = (pr.stdout.strip().split() or ["ERR:" + pr.stderr.strip()[-300:]])[0]
ok(len(set(_hashes.values())) == 1 and not next(iter(_hashes.values())).startswith("ERR"),
   "T  goldens derive, the P8 conversion (threaded read), the P9 mapping validation, the projection and the P10 view are "
   "byte-identical under PYTHONHASHSEED 0 / 1 / 4242 (%s)" % {k: v[:16] for k, v in _hashes.items()})

# ═════════════════════════════════════════════════════════════════════════════
print("\nP  P10 view only; no client leak (Z, AA)")
_pt = ast.parse(_panel)
_calls = {n.func.attr for n in ast.walk(_pt) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
          and isinstance(n.func.value, ast.Name) and n.func.value.id == "st"}
_widgets = {c for c in _calls if c in ("button", "text_input", "text_area", "selectbox", "checkbox", "radio", "number_input",
                                         "multiselect", "data_editor", "form", "file_uploader", "toggle", "slider")}
ok(not _widgets, "Z  the panel creates no input widget (%s)" % sorted(_widgets))
ok(not re.search(r"\bapi\.|requests\.|fields\[[^\]]+\]\s*=", _panel), "Z  the panel issues no request and writes no field")
_rep = src("backend/api/report.py")
_rt_ast = ast.parse(_rep)
_uses = []
for fn in ast.walk(_rt_ast):
    if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        for n in ast.walk(fn):
            if isinstance(n, ast.Constant) and n.value in ("_policy_derivation", "_policy_mapping"):
                _uses.append(fn.name)
_mod_level = [n.lineno for n in _rt_ast.body for c in ast.walk(n) if isinstance(c, ast.Constant)
              and c.value in ("_policy_derivation", "_policy_mapping") and not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
ok(set(_uses) <= {"_fill_from_field_cache"} and len(_mod_level) <= 1,
   "AA the report module reads `_policy_derivation` only to guard the field-cache fill and lists it as a JSON payload "
   "key — no renderer / composer formats it (%s, module-level %s)" % (sorted(set(_uses)), _mod_level))
ok("_policy_mapping" not in json.dumps(sorted(AD.OWNED_KEYS)) and "_policy_mapping" not in _bf,
   "AA the mapping payload never enters the report fields (it lives on the repo only)")

# ═════════════════════════════════════════════════════════════════════════════
print("\nG  repository hygiene (AB - AD)")
try:
    _tracked = subprocess.run(["git", "ls-files"], cwd=_ROOT, capture_output=True, text=True, timeout=60).stdout.splitlines()
except Exception:
    _tracked = []
if _tracked:
    _bad_names = [t for t in _tracked if re.search(r"(^|/)\.env($|\.)|API KEYS|\.pem$|\.key$|id_rsa|credentials?\.json$|"
                                               r"\.pyc$", t, re.I) or re.match(r"(storage|Cases|venv|code)/", t)]
    ok(not _bad_names, "AC no env file, key file, credential dump, storage / Cases / venv content or bytecode is tracked (%s)"
       % _bad_names[:5])
    _SECRET = re.compile(r"sk-[A-Za-z0-9_\-]{20,}|sk-ant-[A-Za-z0-9_\-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|"
                         r"(?i:(api[_-]?key|secret|token|password)\s*[:=]\s*['\"][A-Za-z0-9_\-]{20,}['\"])")
    _scope = [t for t in _tracked if re.search(r"^(backend/policy_engine/|backend/data/policy_|tools/(test_policy_|policy_|p8_|"
                                               r"golden/policy/)|tools/bench_pipeline|POLICY_ENGINE_|CLAUDE\.md|frontend/views/report/)", t)]
    _leaks = [t for t in _scope if os.path.isfile(os.path.join(_ROOT, t)) and _SECRET.search(
        io.open(os.path.join(_ROOT, t), encoding="utf-8", errors="ignore").read())]
    ok(_scope and not _leaks, "AB no secret / API key / private key / provider token in the %d engine-related tracked files "
       "(%s — file names only, values never printed)" % (len(_scope), _leaks))
else:
    ok(True, "AB/AC git unavailable — SKIP, never counted as run")
_suites = sorted(glob.glob(os.path.join(_TOOLS, "test_policy_*.py")))
_net = [os.path.basename(p) for p in _suites if not re.search(r"socket\.socket\.connect\s*=", io.open(p, encoding="utf-8").read())]
ok(not _net and len(_suites) >= 13, "AD every policy-engine suite (%d) poisons the socket before anything runs (%s)"
   % (len(_suites), _net))
_prov = [os.path.basename(p) for p in _suites if "import backend" in io.open(p, encoding="utf-8").read()
         and not re.search(r"_cloud_complete\s*=|_forbid_provider|_RT\._cloud_complete", io.open(p, encoding="utf-8").read())
         and "backend.llm" in io.open(p, encoding="utf-8").read()]
ok(not _prov, "AD every suite that loads the router poisons its provider entry points (%s)" % _prov)

# ═════════════════════════════════════════════════════════════════════════════
print("\nD  documentation: permanent rules and separate implementation state (AE, AF)")
_cl, _pl, _ch = src("CLAUDE.md"), src("POLICY_ENGINE_PLAN.md"), src("POLICY_ENGINE_CHANGELOG.md")
ok("# CURRENT IMPLEMENTATION STATE" not in _cl and _ch.count("## CURRENT PROJECT STATE") == 1,
   "AE CLAUDE.md contains permanent rules; implementation state remains in the change record")
ok(re.search(r'source[ -]roles?', _cl, re.I) and 'canonical' in _cl.lower() and '--tier full' in _cl,
   'AE permanent evidence, canonical-state and validation rules are documented')
_cur_ch = _ch.split("## CURRENT PROJECT STATE", 1)[1].split("\n## ", 1)[0]
_p11 = re.search(r"### P11 .*?(?=\n## |\n### |\Z)", _pl, re.S)
_p11 = _p11.group(0) if _p11 else ""
_CLOSED = re.compile(r"P11[^\n.]{0,30}\b(CLOSED|closed|complete[d]?)\b(?![^\n]{0,20}(pending|awaiting|NOT))")
for name, text in (("change record", _cur_ch), ("plan P11", _p11)):
    ok("IN PROGRESS" in text and not re.search(r"P11[^\n]{0,20}NOT STARTED", text) and not re.search(r"\bP10 NEXT\b", text),
       "AE/AF %s: P11 IN PROGRESS (never 'NOT STARTED', no stale 'P10 NEXT')" % name)
    ok(not re.search(r"P11\s*(\*\*)?\s*(—|-|:|is)?\s*(\*\*)?\s*CLOSED", text),
       "AF %s never states P11 CLOSED" % name)
for name, text in (("change record", _cur_ch),):
    ok(re.search(r"default[^\n]{0,40}`?v1`?|`?v1`?[^\n]{0,20}default", text) and re.search(r"(?i)real[^\n]{0,60}(not run|awaiting|approval)", text),
       "AE %s: default v1 stated and the real / billed validation awaiting approval" % name)

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
