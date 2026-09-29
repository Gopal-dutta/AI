"""tools/p8_echo.py — the P8 ECHO READER: an OFFLINE test double of the policy read. Tools only.

It answers one P8 read request (the prompt extract.build_prompt renders) with the reply a perfectly
literal reader would give, taken from the request's OWN rendered text: every unit completed, every
figure / state cell cited by its cell id, every running-text figure cited by its printed line, every
'Label: value' identity line as a core fact, every printed 'Section ...' heading as a section, 'as per
...' phrases as references and — for a wording booklet — every long printed line as an anchored
provision. Its value_concepts come from generic label words only (never a case, insurer or family
literal) and it knows nothing about any claim.

It is how the native path is exercised end to end on REAL stored policy text with zero provider calls:
the counting stub of tools/bench_pipeline.py answers P8 requests with it, and tools/test_policy_extract.py
uses it for the local-corpus grounding sweep and the stored structural regression. Everything it proposes
is copied from the request, so a proposal the grounder refuses is a render / grounding defect (or a
genuinely ambiguous print), never a model error. It is NOT a measure of any model's reading quality.
"""
from __future__ import annotations

import json
import re
from typing import Dict, List

_UNITS = re.compile(r"read it to the end\): (.*)$", re.M)
_ROLE = re.compile(r"^DOCUMENT — S0 role: ([a-z_]+)", re.M)
_CELL = re.compile(r"\[c(\d+) (.*?)=(.*?)\](?=\s\[c\d+ |\s*$)")
_AMOUNT_CELL = re.compile(r"^\s*(?:rs\.?|inr|usd|eur|gbp|₹|\$)?\s*\d[\d,]*(?:\.\d+)?\s*(?:/-)?\s*$", re.I)
_AMOUNT_TEXT = re.compile(r"(?<![\w/.\-])(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|[1-9]\d{4,11}(?:\.\d+)?)(?![\w/%\-])")
_STATE = re.compile(r"^\s*(?:yes|no|nil|n\.?a\.?|not covered|not selected|not applicable|included|covered|"
                    r"as per annexure|-|—)\s*$", re.I)
_REF = re.compile(r"\bas per (?:memo|annexure|clause|endorsement|schedule)\b[^.,;\n]{0,24}", re.I)
_CORE = [("policy_no", r"policy\s*(?:no|number)\b"), ("endorsement_no", r"endorsement\s*(?:no|number)\b"),
         ("policy_period", r"period\s+of\s+insurance|policy\s+period"),
         ("insured", r"^(?:name\s+of\s+(?:the\s+)?insured|insured'?s?\s+name|insured)$"),
         ("insurer", r"^(?:insurer|insurance\s+company|name\s+of\s+(?:the\s+)?insurer)$"),
         ("risk_location", r"risk\s+location|location\s+of\s+risk"), ("occupancy", r"^occupancy$"),
         ("type_of_policy", r"type\s+of\s+policy|policy\s+type")]


def concept(text: str) -> str:
    """A generic label-word guess of what a printed amount is (test double only)."""
    t = (text or "").lower()
    if re.search(r"premium|\bgst\b|\btax\b|stamp\s+duty", t):
        return "premium_tax"
    if re.search(r"\bexcess\b|deductible", t):
        return "deductible"
    if re.search(r"liability|third\s+party", t):
        return "liability_limit"
    if re.search(r"\blimit\b", t):
        return "sublimit"
    if re.search(r"sum\s+insured|insured\s+value|\bvalue\b", t):
        return "policy_si"
    return "unknown"


def _heading_text(s: str) -> str:
    return re.sub(r"^#+\s*", "", s).strip()


def reply(prompt: str) -> str:
    """The echo reply (a JSON string) to one P8 read request."""
    m = _UNITS.search(prompt or "")
    units = [u.strip() for u in m.group(1).split(",")] if m else []
    rm = _ROLE.search(prompt or "")
    index = "WORDING BOOKLET" in (prompt or "")
    out: Dict[str, list] = {"core": [], "sections": [], "values": [], "provisions": [], "references": []}
    obj: Dict = {"units_completed": units, "document_role": {"role": rm.group(1) if rm else ""}}
    unit, page, section, table, header = None, None, "", None, []
    with_prov: set = set()
    seen_core: set = set()
    for ln in (prompt or "").split("\n"):
        s = ln.strip()
        mu = re.match(r"^=== UNIT (\S+) ", s)
        if mu:
            unit, table = mu.group(1), None
            continue
        mp = re.match(r"^\[p(\d+)\]$", s)
        if mp:
            page = int(mp.group(1))
            continue
        if unit is None or not s or s.startswith("[RAW TABLE TEXT") or s == "[/RAW]":
            continue
        mh = re.match(r"^\[H\d\] (.*)$", s)
        if mh:
            title = _heading_text(mh.group(1))
            if re.search(r"\bsection\b", title, re.I):
                section = "E%d" % (len(out["sections"]) + 1)
                out["sections"].append({"key": section, "title": title, "page": page, "family": "",
                                        "interest": "other", "insuring_status": "unknown"})
            elif "program" not in obj and re.search(r"\bpolicy\b", title, re.I) and not re.search(r"schedule", title, re.I):
                obj["program"] = {"family": "", "title": title, "page": page}
            continue
        mt = re.match(r"^\[TABLE ([^\s|\]]+)", s)
        if mt:
            table, header = mt.group(1), []
            continue
        if s == "[/TABLE]":
            table = None
            continue
        if table and s.startswith("header:"):
            header = [h.strip() for h in s[len("header:"):].split("|")]
            continue
        mr = re.match(r"^r(\d+): (.*)$", s)
        if table and mr:
            cells = [(int(c), h, t) for c, h, t in _CELL.findall(mr.group(2))]
            label = " ".join(t for _c, _h, t in cells if t.strip() and not _AMOUNT_CELL.match(t) and not _STATE.match(t))
            for c, h, t in cells:
                if _AMOUNT_CELL.match(t) and re.search(r"\d", t):
                    kind = concept(h + " " + label)
                elif _STATE.match(t) and t.strip():
                    kind = "unknown"
                else:
                    continue
                out["values"].append({"cell": "%s.r%s.c%d" % (table, mr.group(1), c), "page": page,
                                      "value_concept": kind, "section": section})
            continue
        # running text
        mc = re.match(r"^([A-Za-z][A-Za-z '’./&()-]{1,40}?)\s*:\s*(\S.*)$", s)
        if mc:
            lab = mc.group(1).strip().lower()
            for field, rx in _CORE:
                if field not in seen_core and re.search(rx, lab):
                    seen_core.add(field)
                    out["core"].append({"field": field, "value": mc.group(2).strip(), "page": page})
                    break
        for ma in _AMOUNT_TEXT.finditer(s):
            # the SHORTEST quote a careful reader gives: the words just before the figure, and the figure
            a = max(0, ma.start() - 50)
            a = s.find(" ", a) + 1 if a and s.find(" ", a) != -1 and s.find(" ", a) < ma.start() else a
            q = s[a:ma.end()].strip()
            # never across the end of the previous sentence (a word of 4+ letters then '. '; 'Rs. ' / 'No. ' are
            # abbreviations, not sentence ends)
            ends = [m.end() for m in re.finditer(r"[A-Za-z]{4,}\.\s+", q[:max(0, len(q) - len(ma.group(1)))])]
            q = q[ends[-1]:] if ends else q
            out["values"].append({"quote": q, "page": page, "figure": ma.group(1), "value_concept": concept(q),
                                  "section": section})
        for mf in _REF.finditer(s):
            out["references"].append({"text": mf.group(0).strip(), "page": page, "quote": mf.group(0).strip()})
        words = s.split()
        if index and len(words) >= 12:
            with_prov.add(unit)
            out["provisions"].append({"type": "other", "title": " ".join(words[:6]), "page": page,
                                      # a one-line provision repeats its whole line as anchor_start (rule 10)
                                      "wording_status": "present",
                                      "anchor_start": " ".join(words[:10]) if len(words) > 18 else s,
                                      "anchor_end": " ".join(words[-8:]) if len(words) > 18 else ""})
    obj.update({k: v for k, v in out.items() if v})
    if index:
        obj["units_without_provisions"] = [u for u in units if u not in with_prov]
    return json.dumps(obj, ensure_ascii=False)


if __name__ == "__main__":                          # a self-check on a tiny rendered request
    demo = ("DOCUMENT — S0 role: schedule — page 1. Read everything.\n"
            "UNITS in this request (list each in \"units_completed\" only when you have read it to the end): u1, u2\n\n"
            "=== UNIT u1 (text, pages 1) ===\n[p1]\n[H1] ### SECTION I - MATERIAL DAMAGE\nPolicy No: X/1/2\n"
            "Premium: Rs. 4,50,000\n\n=== UNIT u2 (table, pages 1) ===\n[p1]\n[TABLE p1.t1 | caption: x]\n"
            "  header: Item | Sum Insured\n  r1: [c0 Item=Building] [c1 Sum Insured=2,00,00,000]\n[/TABLE]")
    r = json.loads(reply(demo))
    assert r["units_completed"] == ["u1", "u2"] and r["document_role"]["role"] == "schedule"
    assert r["sections"][0]["title"] == "SECTION I - MATERIAL DAMAGE"
    assert {"field": "policy_no", "value": "X/1/2", "page": 1} in r["core"]
    assert any(v.get("cell") == "p1.t1.r1.c1" and v["value_concept"] == "policy_si" for v in r["values"])
    assert any(v.get("figure") == "4,50,000" and v["value_concept"] == "premium_tax" for v in r["values"])
    print("p8_echo self-check ok")
