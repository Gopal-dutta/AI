"""Policy Intelligence Engine P11 / A83 — PROACTIVE STRUCTURE-AWARE P8 WINDOWING (offline).

A dense full read could exhaust the full-read output allowance before bounded recovery ran (the real p8.4
attempt: one 27,495-char / 45-part schedule window, 12,000 output tokens, truncated). P8 now packs COMPLETE
structural parts into smaller initial FULL windows (extract.WINDOW_CHARS["full"]) — decoupled from the
structural part limit (extract.PART_MAX_CHARS) — and keeps bounded decomposition as the fallback.

  W1  basic windowing: every part exactly once, in order, deterministic, never a row / block sliced
  W2  the dense synthetic schedule is split BEFORE any provider call (old vs new shape recorded)
  W3  bounded recovery still works per initial window (a good window is never repeated)
  W4  merge across windows: one section, core facts kept, a later provision kept, P4 relations over the
      full layout
  W5  contract: limits decoupled, MAX_TOKENS unchanged, provider-agnostic, no case literal, versions

Zero provider / network calls (sockets and every provider entry poisoned); no storage read or written.
"""
from __future__ import annotations

import copy
import io
import json
import logging
import os
import random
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
os.environ.pop("POLICY_ENGINE", None)

from backend.llm import router as _RT  # noqa: E402
_RT._cloud_complete = _RT._openai_complete = _RT._claude_complete = _boom

from backend.policy_engine import extract as EX  # noqa: E402
from backend.rag import derived_version as DVER  # noqa: E402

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


_UNITS_RE = re.compile(r"read it to the end\): (.*)\n")


def units_of(prompt):
    m = _UNITS_RE.search(prompt)
    return [u.strip() for u in m.group(1).split(",")] if m else []


class Fake:
    """The injected call: reply(units, prompt) -> dict (units_completed defaulted to the request's units) or
    (text, complete)."""

    def __init__(self, reply):
        self.reply, self.log = reply, []

    def __call__(self, prompt, prefix, max_tokens):
        us = units_of(prompt)
        self.log.append({"prompt": prompt, "prefix": prefix, "units": us, "max_tokens": max_tokens})
        r = self.reply(us, prompt)
        if isinstance(r, tuple):
            return r
        r = copy.deepcopy(r)
        want = r.get("units_completed")
        r["units_completed"] = [u for u in (us if want is None else want) if u in us]
        return json.dumps(r, ensure_ascii=False), True


def empty(**kw):
    base = {"core": [], "sections": [], "values": [], "provisions": [], "co_insurance": [], "references": [],
            "locations": [], "effects": [], "subjects": []}
    base.update(kw)
    return base


def pids(wins):
    return [p.pid for w in wins for p in w]


def wchars(w):
    return sum(len(p.text) for p in w)


# ═══ a synthetic DENSE five-page schedule (synthetic names / figures, the real failure's SHAPE only) ═══════
_VOCAB = ("insured property machinery building erection testing commissioning transit storage flood storm fire "
          "burglary theft collapse breakdown debris removal escalation professional fees surrounding owner "
          "contractor liability accident premises plant civil works cable transformer turbine module inverter "
          "foundation structure clearance expediting airfreight overtime temporary repairs maintenance visits "
          "extended period").split()


def para(seed, words):
    """Deterministic synthetic prose (distinct per seed, so P2 never reads it as recurring page noise)."""
    r = random.Random(seed)
    return " ".join(r.choice(_VOCAB) for _ in range(words)).capitalize() + "."


_HEAD = ("## POLICY SCHEDULE\n\nCONTRACTORS ALL RISKS POLICY\n\nPolicy No: SYN/DENSE/0001\n\n"
         "Period of Insurance: 01/04/2026 to 31/03/2027\n\nInsured: Example Dense Projects Limited\n\n"
         "Insurer: Example General Insurance Company Limited\n")


def dense_pages():
    """Five pages, seven headed items each: one-row and multi-row tables, long clause paragraphs."""
    pages, n = [], 0
    for pg in range(1, 6):
        out = [_HEAD] if pg == 1 else []
        for k in range(7):
            n += 1
            out.append("### %s CLAUSE\n" % para(1000 + n, 3).rstrip(".").upper())
            if k % 3 == 0:
                out.append("| Sl | Description | Amount (Rs.) |\n|---|---|---|")
                for r in range(1 if k % 2 == 0 else 4):
                    out.append("| %d | %s | %d,%02d,000 |" % (r + 1, para(n * 10 + r, 8), 10 + n, r))
                out.append("")
            else:
                out.append(para(n, 95) + "\n")
        pages.append({"page_no": pg, "text": "\n".join(out), "method": "sarvam_vision"})
    return pages


DENSE = dense_pages()
_dlay = EX.layout_for("dense.pdf", DENSE)
_dparts = EX.parts_for(_dlay)
_old = EX.windows_for(_dparts, 40000, 0, 0)
_new = EX.windows_for(_dparts, EX.WINDOW_CHARS["full"])


def _shape(wins):
    return len(wins), max(wchars(w) for w in wins), max(len(w) for w in wins)


# ═══ W1 — basic windowing ════════════════════════════════════════════════════
print("\nW1  basic windowing")
_small = EX.layout_for("small.pdf", [DENSE[0]])
q("W1-1 a small document stays ONE initial window",
  lambda: len(EX.windows_for(EX.parts_for(_small), EX.WINDOW_CHARS["full"])) == 1)
q("W1-2 many complete parts are split proactively; no window exceeds the limit unless it is one lone part",
  lambda: len(_new) > 1 and all(wchars(w) <= EX.WINDOW_CHARS["full"] or len(w) == 1 for w in _new))
q("W1-3..6 every part exactly once, in document order — none lost, none duplicated",
  lambda: pids(_new) == [p.pid for p in _dparts] and len(set(pids(_new))) == len(_dparts))
q("W1-7 deterministic: the same layout gives the same parts and the same windows",
  lambda: [[p.pid for p in w] for w in EX.windows_for(EX.parts_for(EX.layout_for("dense.pdf", DENSE)),
                                                      EX.WINDOW_CHARS["full"])] == [[p.pid for p in w] for w in _new])
_ROWTXT = ("very long single row description " * 60).strip()
_big1 = [{"page_no": 1, "text": "### ONE ROW\n\n| Sl | Description | Amount |\n|---|---|---|\n| 1 | " + _ROWTXT
          + " | 1,00,000 |\n", "method": "sarvam_vision"}]
_b1 = EX.parts_for(EX.layout_for("row.pdf", _big1), 300)
q("W1-8 one large table row is never character-sliced (its whole text is in exactly one part)",
  lambda: sum(_ROWTXT in re.sub(r"\s+", " ", p.text) for p in _b1) == 1)
_rows = "\n".join("| %d | Synthetic row %d of a long table with text | %d,000 |" % (i, i, i) for i in range(1, 61))
_bigt = [{"page_no": 1, "text": "### LONG TABLE\n\n| Sl | Description | Amount |\n|---|---|---|\n" + _rows + "\n",
          "method": "sarvam_vision"}]
_btlay = EX.layout_for("tbl.pdf", _bigt)
_bt = [p for p in EX.parts_for(_btlay, 1500) if p.rows]
q("W1-9 a large table is split only by whole ROWS (P2 row structure): the row sets partition the body",
  lambda: len(_bt) > 1 and sorted(r for p in _bt for rs in p.rows.values() for r in rs)
  == sorted(_btlay.table(next(iter(_bt[0].rows))).body_rows()))
q("W1-10 every split-table child keeps the table id, the column header and its heading path",
  lambda: all(re.search(r"\[TABLE p1\.t\d+[^\]]*path: [^\]]*LONG TABLE", p.text) and "  header: " in p.text for p in _bt))

# A84: proactive decomposition uses the same P2 whole-block / whole-row boundaries as recovery.
_full_table_parts = EX.parts_for(_btlay, EX.PART_MAX_CHARS)
_safe_table_parts, _safe_table_oversize = EX.requestable_parts(_btlay, _full_table_parts, 1200)
_table_root = next(p for p in _full_table_parts if p.table_rows)
_table_original_rows = sorted(r for t in _btlay.tables for r in t.body_rows())
_table_safe_rows = sorted(r for p in _safe_table_parts for rs in (p.rows or {}).values() for r in rs)
q("W1-11 A84 proactively decomposes an over-bound table by whole body rows, preserving all rows once",
  lambda: len(_safe_table_parts) > 1 and not _safe_table_oversize
  and _table_safe_rows == _table_original_rows and len(_table_safe_rows) == len(set(_table_safe_rows)))
q("W1-12 recursively split table children retain table identity, caption, headers, path and lineage",
  lambda: all("caption: ### LONG TABLE" in p.text and "header:" in p.text and "path: ### LONG TABLE" in p.text
              and p.pid.startswith(_table_root.pid + "/")
              and _btlay.tables[0].table_id in p.text for p in _safe_table_parts if p.table_rows))
_atomic_pages = [{"page_no": 7, "text": _HEAD + "\n### ATOMIC CLAUSE\n\n" + ("A single indivisible contractual paragraph. " * 400),
                 "method": "test"}]
_atomic_fake = Fake(lambda us, pr: empty())
_atomic_read = EX.read_document("atomic.pdf", _atomic_pages, _atomic_fake)
q("W1-13 an oversized atomic clause is diagnosed and fails before any provider call",
  lambda: _atomic_read.calls == 0 and not _atomic_fake.log
  and _atomic_read.stats.get("oversized_atomic_units", [{}])[0].get("code") == "OVERSIZED_ATOMIC_UNIT")

# ═══ W2 — the dense schedule is windowed before any call ═════════════════════
print("\nW2  dense synthetic schedule: proactive split (offline shape only, no cost claim)")
print("         old (40k): windows %d, max chars %d, max parts %d" % _shape(_old))
print("         new (%dk): windows %d, max chars %d, max parts %d" % ((EX.WINDOW_CHARS["full"] // 1000,) + _shape(_new)))
q("W2-1 the synthetic dense schedule has the failure's shape: 40-50 parts, one-row and multi-row tables, clauses, "
  "one window under the OLD 40k packing, larger than the new limit",
  lambda: 40 <= len(_dparts) <= 50 and len(_old) == 1 and _shape(_old)[1] > EX.WINDOW_CHARS["full"]
  and any(p.unit.kind == "table" for p in _dparts))
q("W2-2 under the NEW full packing it is several initial requests, the first strictly smaller than the old one",
  lambda: len(_new) > 1 and wchars(_new[0]) < _shape(_old)[1] and _shape(_new)[2] < _shape(_old)[2])
q("W2-2b FULL requests respect character and structural-part bounds (complete table rows remain intact)",
  lambda: all((wchars(w) <= EX.WINDOW_CHARS["full"] and len(w) <= EX.WINDOW_PARTS["full"]
               and all(not p.rows or all(rows for rows in p.rows.values()) for p in w))
              or len(w) == 1 for w in _new))
_dfake = Fake(lambda us, pr: empty())
_dread = EX.read_document("dense.pdf", DENSE, _dfake)
q("W2-3 read_document uses the FULL window limit by default: one call per initial window, every unit completed",
  lambda: _dread.stats["windows"] == len(_new) and _dread.calls == len(_new) and not _dread.incomplete_units
  and _dread.stats["window_chars"] == EX.WINDOW_CHARS["full"])
q("W2-4 every request carries the same stable rules prefix (the provider cache prefix), never the document",
  lambda: len({c["prefix"] for c in _dfake.log}) == 1 and _dparts[1].text not in _dfake.log[0]["prefix"])

# ═══ W3 — bounded recovery per initial window ════════════════════════════════
print("\nW3  bounded recovery stays the fallback")
_w2 = set(p.pid for p in _new[1])
_seen = []


def _second_truncates(us, pr):
    _seen.append(tuple(us))
    if set(us) == _w2:
        return "", False                               # the whole second initial window truncates
    return empty()


_rr = EX.read_document("dense.pdf", DENSE, Fake(_second_truncates))
q("W3-1 only window 2 decomposes: window 1 is sent once, never repeated; the identical window 2 is never re-sent",
  lambda: _seen.count(tuple(p.pid for p in _new[0])) == 1 and _seen.count(tuple(p.pid for p in _new[1])) == 1)
q("W3-2 the children of window 2 are smaller and complete it — nothing incomplete",
  lambda: any(0 < len(s) < len(_w2) and set(s) <= _w2 for s in _seen) and not _rr.incomplete_units
  and _rr.calls == len(_new) + 2)
_always = Fake(lambda us, pr: ("", False) if set(us) & _w2 else empty())
_ra = EX.read_document("dense.pdf", DENSE, _always)
_w2calls = [c for c in _always.log if set(c["units"]) & _w2]
q("W3-3 an always-truncating window stays BOUNDED by RECOVERY_MAX_CALLS and its units are named incomplete; other "
  "windows complete; max_tokens is the unchanged full allowance",
  lambda: 1 < len(_w2calls) <= EX.RECOVERY_MAX_CALLS and set(_ra.incomplete_units) == _w2
  and all(c["max_tokens"] == EX.MAX_TOKENS["full"] for c in _always.log))

# ═══ W4 — merge across windows ═══════════════════════════════════════════════
print("\nW4  merge across initial windows")
_SEC = "SECTION I - MATERIAL DAMAGE"
CONT = [{"page_no": 1, "text": "## POLICY SCHEDULE\n\nPolicy No: SYN/WIN/0007\n\nInsured: Example Works Limited\n\n"
                               "### " + _SEC + "\n\nBuilding: Rs. 10,00,000\n", "method": "sarvam_vision"},
        {"page_no": 2, "text": "### " + _SEC + "\n\nMachinery: Rs. 20,00,000\n", "method": "sarvam_vision"},
        {"page_no": 3, "text": "### GENERAL CONDITIONS\n\nReasonable Precautions: The Insured shall take all "
                               "reasonable precautions to prevent loss.\n", "method": "sarvam_vision"},
        {"page_no": 4, "text": "### SCHEDULE NOTES\n\nThis schedule forms part of the policy.\n",
         "method": "sarvam_vision"}]


def _sec(key, page):
    return {"key": key, "title": _SEC, "interest": "material_damage", "subject_matters": ["building"],
            "page": page, "path": []}


def _merge_reply(us, pr):
    r = empty()
    if "Insured: Example Works Limited" in pr:
        r["core"] = [{"field": "insured", "value": "Example Works Limited", "page": 1,
                      "quote": "Insured: Example Works Limited"},
                     {"field": "policy_no", "value": "SYN/WIN/0007", "page": 1, "quote": "Policy No: SYN/WIN/0007"}]
    if "Building: Rs. 10,00,000" in pr:
        r["sections"].append(_sec("K1", 1))
        r["values"].append({"label": "Building", "section": "K1", "page": 1, "quote": "Building: Rs. 10,00,000",
                            "figure": "10,00,000", "value_concept": "unknown"})
    if "Machinery: Rs. 20,00,000" in pr:
        r["sections"].append(_sec("K2", 2))
        r["values"].append({"label": "Machinery", "section": "K2", "page": 2, "quote": "Machinery: Rs. 20,00,000",
                            "figure": "20,00,000", "value_concept": "unknown"})
    if "Reasonable Precautions" in pr:
        r["provisions"].append({"type": "condition", "title": "Reasonable Precautions", "page": 3,
                                "anchor_start": "Reasonable Precautions: The Insured shall take all",
                                "anchor_end": "reasonable precautions to prevent loss.", "wording_status": "present"})
    return r


_mw = EX.read_document("merge.pdf", CONT, Fake(_merge_reply), window_chars=120)
_mjs = json.dumps(_mw.policy.to_dict(), ensure_ascii=False)
q("W4-1 the section spans several initial windows and merges into ONE deterministic section carrying both values",
  lambda: _mw.stats["windows"] > 1 and len(_mw.policy.sections) == 1
  and {v.label for v in _mw.policy.values} == {"Building", "Machinery"}
  and {v.sid for v in _mw.policy.values} == {_mw.policy.sections[0].sid})
q("W4-2 a core fact printed only in the FIRST window survives (later windows never reproduce it and never erase it)",
  lambda: _mw.policy.core and _mw.policy.core.insured and _mw.policy.core.policy_no and "Example Works Limited" in _mjs and "SYN/WIN/0007" in _mjs)
q("W4-3 a provision printed only in a LATER window survives",
  lambda: any(p.title == "Reasonable Precautions" for p in _mw.policy.provisions))

# P4 over the FULL layout: component rows in one initial window, their printed total in another
_TOT = [{"page_no": 1, "text": "## POLICY SCHEDULE\n\n### SECTION I - MATERIAL DAMAGE\n\n"
                               "| Sl | Description | Sum Insured (Rs.) |\n|---|---|---|\n"
                               "| 1 | Plant and Machinery | 50,00,000 |\n| 2 | Civil Works | 10,00,000 |\n"
                               "| 3 | Total Sum Insured Section I | 60,00,000 |\n", "method": "sarvam_vision"}]
_tlay = EX.layout_for("tot.pdf", _TOT)
_tid = _tlay.tables[0].table_id


def _tot_reply(us, pr):
    r = empty()
    for row, lab in ((1, "Plant and Machinery"), (2, "Civil Works"), (3, "Total Sum Insured Section I")):
        if "  r%d: " % row in pr:
            r["values"].append({"label": lab, "cell": "%s.r%d.c2" % (_tid, row), "page": 1, "value_concept": "unknown"})
    return r


_tr = EX.read_document("tot.pdf", _TOT, Fake(_tot_reply), max_chars=260, window_chars=500,
                       window_parts=0, window_table_rows=0)
_conv = EX.build_conversion({"doc_types": {"tot.pdf": "POLICY"}, "documents": {"tot.pdf": {
    "doc_type": "POLICY", "policy_route": _tr.route, "policy_read": _tr.to_dict()}}}, {"tot.pdf": _TOT})
_vid = {v.label: v.vid for v in _conv.policy.values}
_comp = [r for r in _conv.policy.relations if r.type == "component_of"]
q("W4-4 the component rows and their total were read in DIFFERENT initial windows (the table split by rows)",
  lambda: _tr.stats["windows"] > 1 and len({v.label for v in _tr.policy.values}) == 3)
q("W4-5 P4 still relates them after the merge (computed over the FULL layout, never asked of the model)",
  lambda: {(r.source, r.target) for r in _comp} >= {(_vid["Plant and Machinery"], _vid["Total Sum Insured Section I"]),
                                                    (_vid["Civil Works"], _vid["Total Sum Insured Section I"])})
q("W4-6 arithmetic is still corroborative only: every component relation carries structural evidence",
  lambda: _comp and all(r.evidence for r in _comp))

# ═══ W5 — contract ═══════════════════════════════════════════════════════════
print("\nW5  contract")
_SRC = io.open(EX.__file__, encoding="utf-8").read()
q("W5-1 the part limit is structural; FULL initial requests use deterministic character and part ceilings; INDEX is unchanged",
  lambda: EX.PART_MAX_CHARS == 40000 and EX.WINDOW_CHARS == {"full": 12000, "index": 40000}
  and EX.WINDOW_PARTS == {"full": 12, "index": 0} and EX.WINDOW_TABLE_ROWS == {"full": 0, "index": 0}
  and "parts = parts_for(lay, max_chars)" in _SRC and "WINDOW_PARTS[mode] if window_parts is None" in _SRC
  and "WINDOW_TABLE_ROWS[mode] if window_table_rows is None" in _SRC)
q("W5-2 MAX_TOKENS unchanged (never raised to hide truncation); the recovery bounds kept",
  lambda: EX.MAX_TOKENS == {"full": 12000, "index": 9000} and EX.RECOVERY_MAX_DEPTH == 2 and EX.RECOVERY_MAX_CALLS == 7
  and "def split_part(" in _SRC and "def decompose(" in _SRC)
q("W5-3 window construction is provider-agnostic and case-blind (no provider / model / case literal in extract.py)",
  lambda: not re.search(r"anthropic|claude|openai|gpt-|03986|3045120000|1692378771|552980179|799761050|43,79,69,332",
                        _SRC, re.I))
q("W5-4 versions: reader p8.7 (A85 grounding; the A84 windows unchanged), v2 stamp .p9.a87",
  lambda: EX.EXTRACT_VERSION == "p8.7" and DVER.ENGINE_V2_SUFFIX == "+policy_engine.v2.p9.a87")

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
