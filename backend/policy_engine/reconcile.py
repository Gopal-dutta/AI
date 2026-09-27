"""S5 — structural evidence, relations, references (P4). Deterministic; no provider call.

    reconcile(docs)  ->  PolicyGraph

The graph ENRICHES the grounded P3 facts; it never rewrites them. Every relation
names its source / target (fact, cell, heading, document or scope node), the
evidence signals it rests on, a strength, a status, a derivation method and the
input ids. It answers "what relationships are SUPPORTED by the policy evidence" —
never "what applies to this claim": no operative sum insured, applicable excess,
add-on response, exclusion engagement, warranty breach or admissibility here.

Rules (plan 9 S5, tested):
  * arithmetic CORROBORATES, structure / wording GOVERNS. A component / total
    relation needs >= 2 structural signals (same table / row / column, same
    section, compatible parent heading, total-like label, explicit "total of"
    wording); exact arithmetic then makes it strong. Addends are never searched
    for: a total's components are its whole structural scope, so a coincidental
    sum elsewhere is never found. Equal numbers never relate two values.
  * a printed total that does not reconcile is kept with its printed components:
    TOTAL_MISMATCH (printed, computed, difference) — never repaired.
  * an exact percentage is corroborative_only; only wording that states the base
    ("10% of Section I Sum Insured", resolved to one value) makes it strong.
  * references resolve to one target, stay ambiguous with every candidate, or are
    missing — never filled from catalogue wording. A claim-side base ("claim
    amount") is a claim input and stays unresolved here.
  * co-insurance shares describe participation and never reduce the 100% value;
    a floater is one shared value, never allocated; a limit / excess records the
    scope its own label prints.
  * documents belong to one contract only by grounded identifiers (same policy
    number / explicit extended-from / renewal / base-policy linkage) — never by
    insured, insurer, dates or order. An endorsement effect is strong only with
    same contract + one named target + an effective date + modifying wording;
    otherwise both values stay, the relation is unresolved and an overlapping
    sum insured is an SI_CONFLICT.
  * duplicate representations are LINKED (duplicate_of + a group keeping every
    source), never collapsed away; equal numbers alone are never duplicates.
"""
from __future__ import annotations

import io
import json
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from backend.policy_engine import numbers as N
from backend.policy_engine import ontology as O
from backend.policy_engine.grounding import FactSet, NumericFact, concept_signals, extract_facts
from backend.policy_engine.layout import Cell, LayoutDocument, Table, normalize_text
from backend.policy_engine.model import (C, CL, L, DerivationInfo, EffectiveWindow, Reference, Relation, _Rec)

SIGNALS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "data", "policy_relation_signals.json")
_SIG: Optional[dict] = None


def signals() -> dict:
    global _SIG
    if _SIG is None:
        with io.open(SIGNALS_PATH, encoding="utf-8") as fh:
            _SIG = json.load(fh)
    return _SIG


def _rx(p: str) -> "re.Pattern":
    return re.compile(p, re.I)


def _any(key: str) -> "re.Pattern":
    v = signals()[key]
    return _rx(v if isinstance(v, str) else "|".join("(?:%s)" % x for x in v))


# ═════════════════════════════════════════════════════════════════════════════
# Records
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class Identifier(_Rec):
    """A contract identifier as PRINTED (policy no., base policy no., extended from ...)."""
    ident_id: str
    document_id: str
    kind: str
    raw: str
    normalized: str
    page: int
    source: str
    quote: str


@dataclass
class LineageLink(_Rec):
    doc_a: str
    doc_b: str
    kind: str = C("lineage_kind")
    evidence: List[str] = CL("relation_signal")
    inputs: List[str] = L()
    reason_code: Optional[str] = C("reason_code", None)


@dataclass
class Conflict(_Rec):
    """Two grounded facts with overlapping apparent scope and no proven relationship:
    both kept, never reconciled."""
    cid: str
    reason_code: str = C("reason_code")
    fact_ids: List[str] = L()
    values: List[str] = L()
    status: str = C("relation_status", "conflict_unresolved")
    why: str = ""


@dataclass
class Check(_Rec):
    """A deterministic arithmetic check (total / premium / co-insurance). Printed
    figures are kept; a mismatch is flagged, never repaired."""
    check_id: str
    kind: str = C("check_kind")
    status: str = C("check_status")
    total_id: Optional[str] = None
    component_ids: List[str] = L()
    printed_total: Optional[str] = None
    computed_total: Optional[str] = None
    difference: Optional[str] = None
    currency: Optional[str] = None
    reason_code: Optional[str] = C("reason_code", None)
    evidence: List[str] = CL("relation_signal")


@dataclass
class DuplicateGroup(_Rec):
    """Representations of ONE printed fact. Every member (every evidence source) stays."""
    group_id: str
    canonical: str
    members: List[str] = L()
    evidence: List[str] = CL("relation_signal")


@dataclass
class Note(_Rec):
    reason_code: str = C("reason_code")
    ids: List[str] = L()
    why: str = ""


@dataclass
class LocationNode(_Rec):
    loc_id: str
    document_id: str
    text: str
    source: str
    group_id: Optional[str] = None


@dataclass
class GraphDocument(_Rec):
    doc_id: str
    role: str = C("document_role")
    subrole: Optional[str] = None
    group: Optional[str] = None
    candidate_roles: List[str] = CL("document_role")


@dataclass
class PolicyGraph(_Rec):
    documents: List[GraphDocument] = L()
    identifiers: List[Identifier] = L()
    lineage: List[LineageLink] = L()
    relations: List[Relation] = L()
    references: List[Reference] = L()
    conflicts: List[Conflict] = L()
    checks: List[Check] = L()
    duplicates: List[DuplicateGroup] = L()
    notes: List[Note] = L()
    locations: List[LocationNode] = L()

    def relation(self, rid: str) -> Optional[Relation]:
        return next((r for r in self.relations if r.rid == rid), None)

    def group_of(self, doc_id: str) -> Optional[str]:
        return next((d.group for d in self.documents if d.doc_id == doc_id), None)


# ═════════════════════════════════════════════════════════════════════════════
# Node ids and text helpers
# ═════════════════════════════════════════════════════════════════════════════
def node(doc_id: str, local: str) -> str:
    """A structural node (cell / heading / block / table) of one document."""
    return "%s@%s" % (doc_id, local)


def doc_node(doc_id: str) -> str:
    return "doc:%s" % doc_id


def _abbr(text: str) -> str:
    t = normalize_text(text or "")[0]
    for short, longs in signals()["abbreviations"].items():
        for p in longs:
            t = re.sub(p, " %s " % short, t, flags=re.I)
    return t


_STOP = {"of", "the", "and", "for", "in", "on", "to", "a", "an", "by", "with", "per", "as", "at", "or", "under",
         "any", "one", "is", "be", "rs", "inr", "no"}


def tokens(text: str) -> Set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", _abbr(text).lower().replace("&", " and "))
            if len(w) >= 2 and w not in _STOP}


def norm_label(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", normalize_text(text or "")[0].lower()))


_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


def section_id(text: str) -> Optional[str]:
    """'Section I - Material Damage' -> '1'; 'Part B' -> 'b'. Roman == arabic."""
    m = _rx(signals()["section_heading"]).match(normalize_text(text or "")[0])
    if not m:
        return None
    s = m.group(1).lower()
    if s.isdigit():
        return str(int(s))
    if all(ch in _ROMAN for ch in s) and (len(s) > 1 or s in "ivx"):
        tot = 0
        for i, ch in enumerate(s):
            v = _ROMAN[ch]
            tot += -v if i + 1 < len(s) and _ROMAN[s[i + 1]] > v else v
        return str(tot)
    return s


def section_ids_in(text: str) -> Set[str]:
    out = set()
    for m in re.finditer(r"\b(?:section|part)\s*[-:.]?\s*([ivxlc]+|\d+|[a-z])\b", text or "", re.I):
        sid = section_id("section " + m.group(1))
        if sid:
            out.add(sid)
    return out


def _fmt(d: Optional[Decimal]) -> Optional[str]:
    return None if d is None else N._fmt(d)


# ═════════════════════════════════════════════════════════════════════════════
# The case context: documents, their P3 facts, their cells
# ═════════════════════════════════════════════════════════════════════════════
class _Fig:
    """One cell's figure (or value node) with the structural facts P4 reads."""
    __slots__ = ("f", "doc", "cell", "table", "val", "label", "own", "sec", "path", "order", "fam", "code", "node")

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _Ctx:
    def __init__(self, docs: List[LayoutDocument], facts: Optional[Dict[str, FactSet]]):
        self.docs = {d.doc_id: d for d in docs}
        self.order = [d.doc_id for d in docs]
        self.fs = {d.doc_id: (facts or {}).get(d.doc_id) or extract_facts(d) for d in docs}
        self.fact: Dict[str, NumericFact] = {f.fact_id: f for fs in self.fs.values() for f in fs.facts}
        self.cell: Dict[Tuple[str, str], Cell] = {}
        self.table: Dict[Tuple[str, str], Table] = {}
        self.cell_order: Dict[Tuple[str, str], int] = {}
        self.block_raw: Dict[Tuple[str, str], str] = {}
        self.dup_blocks: Set[Tuple[str, str]] = set()
        for d in docs:
            i = 0
            for t in d.tables:
                self.table[(d.doc_id, t.table_id)] = t
                for c in sorted(t.cells, key=lambda x: (x.row, x.col)):
                    self.cell[(d.doc_id, c.cell_id)] = c
                    self.cell_order[(d.doc_id, c.cell_id)] = i
                    i += 1
            for p in d.pages:
                for b in p.blocks:
                    self.block_raw[(d.doc_id, b.block_id)] = b.raw
                    if b.duplicates:
                        self.dup_blocks.add((d.doc_id, b.block_id))
        self.by_cell: Dict[Tuple[str, str], List[NumericFact]] = {}
        self.ends: Dict[Any, List[int]] = {}             # source -> where each printed figure / date ends
        self._prefix: Dict[str, str] = {}
        for doc_id, fs in self.fs.items():
            for f in fs.facts:
                if f.grounding.cell_id:
                    self.by_cell.setdefault((doc_id, f.grounding.cell_id), []).append(f)
                if f.kind in ("amount", "number", "percentage", "date", "multiplier") and f.grounding.raw_end is not None:
                    self.ends.setdefault(_key(f), []).append(f.grounding.raw_end)
        self.sec_rx = _rx(signals()["section_heading"])
        self.total_rx = _any("total_label")
        self.not_comp_rx = _any("not_component_label")
        self.ded_rx = _rx(signals()["deductible_label"])
        self.prem_rx = _rx(signals()["premium_extra"])
        self._figs: Dict[str, List[_Fig]] = {}

    def family(self, text: str) -> Set[str]:
        """Label families (grounding.concept_signals) with taxes / cess / stamp duty read as premium lines."""
        fam = concept_signals(text)
        return fam | {"premium"} if self.prem_rx.search(text or "") else fam

    def source_raw(self, f: NumericFact) -> str:
        g = f.grounding
        if g.cell_id:
            c = self.cell.get((g.document_id, g.cell_id))
            return c.raw if c else ""
        return self.block_raw.get((g.document_id, g.block_id or ""), "")

    def prefix_label(self, f: NumericFact) -> str:
        """The label printed IN the same cell / line just before the figure, when it
        ends with a label delimiter ('Limit : By Rail/ Road `: 10,00,00,000')."""
        if f.fact_id in self._prefix:
            return self._prefix[f.fact_id]
        g = f.grounding
        if g.raw_start is None:
            return ""
        raw = self.source_raw(f)
        lo = max([e for e in self.ends.get(_key(f), []) if e <= g.raw_start] or [0])
        # the figure's own non-digit lead (a marker printed as "`: 10,00,00,000") belongs to the label side
        seg = raw[lo:g.raw_start] + re.match(r"^\D*", g.raw_quote or "").group(0)
        seg = re.split(r"\n|\|", seg)[-1]
        m = re.search(r"([A-Za-z][^:=]{0,80}?)\s*[:=\-–]+\s*(?:`|₹|rs\.?|inr)?\s*[:.]?\s*$", seg, re.I)
        self._prefix[f.fact_id] = m.group(1).strip(" `") if m else ""
        return self._prefix[f.fact_id]

    def own_label(self, f: NumericFact) -> str:
        g = f.grounding
        parts = list(g.headers) + [g.row_label or "", g.left_label or "", self.prefix_label(f)]
        return " ".join(dict.fromkeys(p for p in parts if p))

    def context(self, f: NumericFact) -> str:
        g = f.grounding
        return " ".join([self.own_label(f), g.caption or "", (g.heading_path[-1] if g.heading_path else "")])

    def section(self, path: List[str]) -> Tuple[Optional[str], int]:
        for i, h in enumerate(path or []):
            if self.sec_rx.match(normalize_text(h)[0]):
                return norm_label(h), i
        return None, -1

    def primary_text(self, f: NumericFact) -> bool:
        """A fact read from flowing text that re-prints tables is a duplicate
        representation; relations are built on the structured (cell) reading."""
        g = f.grounding
        return bool(g.cell_id) or (g.document_id, g.block_id or "") not in self.dup_blocks

    def cell_node(self, doc_id: str, cell_id: str) -> Optional[NumericFact]:
        fs = self.by_cell.get((doc_id, cell_id)) or []
        for kinds in (("formula",), ("amount", "number"), ("percentage", "multiplier"), ("state",)):
            hit = [f for f in fs if f.kind in kinds]
            if hit:
                return hit[0]
        return None

    def figures(self, doc_id: str) -> List[_Fig]:
        """Every cell holding exactly one certain figure (and no formula / percentage)."""
        if doc_id in self._figs:
            return self._figs[doc_id]
        out = []
        for (d, cid), fs in self.by_cell.items():
            if d != doc_id:
                continue
            nums = [f for f in fs if f.kind in ("amount", "number")]
            if len(nums) != 1 or any(f.kind in ("formula", "percentage", "multiplier") for f in fs):
                continue
            f = nums[0]
            n = f.number
            if n is None or n.normalized is None or f.quarantined or n.unit:
                continue
            c = self.cell[(d, cid)]
            own = self.own_label(f)
            path = list(f.grounding.heading_path)
            sec, _ = self.section(path)
            code = f.currency.code if f.currency and f.currency.status == "explicit" else None
            out.append(_Fig(f=f, doc=d, cell=c, table=c.table_id, val=Decimal(n.normalized), label=own, own=own,
                            sec=sec, path=path, order=self.cell_order[(d, cid)],
                            fam=self.family(" ".join([own, f.grounding.caption or ""])), code=code, node=f.fact_id))
        out.sort(key=lambda x: x.order)
        self._figs[doc_id] = out
        return out


# ═════════════════════════════════════════════════════════════════════════════
# The builder
# ═════════════════════════════════════════════════════════════════════════════
class _Graph:
    def __init__(self, ctx: _Ctx):
        self.ctx = ctx
        self.g = PolicyGraph()
        self.n = {"r": 0, "ref": 0, "c": 0, "k": 0, "d": 0}
        self.item_refs: Dict[str, List[Tuple[str, str]]] = {}      # doc -> [(schedule-item mention, target node)]

    def _id(self, k: str) -> str:
        self.n[k] += 1
        return "%s%d" % (k, self.n[k])

    def rel(self, type_: str, source: str, target: str, strength: str, evidence: Iterable[str], status: str,
            method: str, inputs: Iterable[str], reason: Optional[str] = None, **kw) -> Relation:
        ev = sorted(set(evidence))
        r = Relation(type=type_, source=source, target=target, strength=strength, evidence=ev, rid=self._id("r"),
                     status=status, reason_code=reason,
                     derivation=DerivationInfo(method=method, inputs=sorted(set(inputs))), **kw)
        r.validate("Relation")
        self.g.relations.append(r)
        return r

    def conflict(self, code: str, ids: List[str], values: List[str], why: str) -> Conflict:
        c = Conflict(cid=self._id("c"), reason_code=code, fact_ids=ids, values=values, why=why)
        self.g.conflicts.append(c)
        return c

    def note(self, code: str, ids: List[str], why: str) -> None:
        self.g.notes.append(Note(reason_code=code, ids=ids, why=why))

    # ── S5.1 component / total ──────────────────────────────────────────────
    def _comp_ok(self, x: _Fig, T: _Fig) -> bool:
        ctx = self.ctx
        if x is T or ctx.not_comp_rx.search(x.own) or ctx.ded_rx.search(x.own) or (x.fam & {"claim"}):
            return False                       # a serial / identifier / rate / excess / claim line is no addend
        if x.f.number.kind == "number" and not x.code and not x.fam and x.val != 0 and abs(x.val) < 1000                 and x.val == x.val.to_integral_value():
            return False                       # a small bare integer with no money label is a serial / count
        return not (x.code and T.code and x.code != T.code)

    @staticmethod
    def _variants(cands: List[_Fig], is_total) -> List[Tuple[str, List[_Fig]]]:
        """The ways a printed total can sit on the lines above it: the lines after the last
        (sub)total; that subtotal plus the lines after it (a running total); every line."""
        last = max([i for i, x in enumerate(cands) if is_total(x)] or [-1])
        after = [x for x in cands[last + 1:] if not is_total(x)]
        out = [("after_subtotal", after)]
        if last >= 0:
            out.append(("running_total", [cands[last]] + after))
            out.append(("all_lines", list(cands)))
        seen, uniq = set(), []
        for name, m in out:
            key = tuple(x.node for x in m)
            if m and key not in seen:
                seen.add(key)
                uniq.append((name, m))
        return uniq

    def components(self, doc_id: str) -> Dict[str, List[str]]:
        """{value total fact id: [component fact ids]} (premium totals are checked and related
        but never returned: a premium is not a value any sum insured could be compared with).
        A total's candidate components are its WHOLE structural scope (row / column /
        section); addends are never searched for, so a coincidental sum is never found."""
        ctx = self.ctx
        figs = ctx.figures(doc_id)
        is_total = lambda x: bool(ctx.total_rx.search(x.own))      # noqa: E731
        found: Dict[str, List[str]] = {}
        for T in figs:
            if not is_total(T):
                continue
            explicit = bool(_any("explicit_total_wording").search(T.own))
            row = [x for x in figs if x.table == T.table and x.cell.row == T.cell.row and x.cell.col < T.cell.col
                   and self._comp_ok(x, T)]
            col = [x for x in figs if x.table == T.table and x.cell.col == T.cell.col and x.cell.row < T.cell.row
                   and x.f.grounding.headers == T.f.grounding.headers and self._comp_ok(x, T)]
            sec = [x for x in figs if T.sec and x.sec == T.sec and x.order < T.order and self._comp_ok(x, T)]
            scopes = []
            for name, cands, sig in (("row", row, {"same_table", "column_relationship"}),
                                     ("column", col, {"same_table", "column_relationship"}),
                                     ("section", sec, {"same_section"})):
                for variant, members in self._variants(cands, is_total):
                    # premium / tax lines add up to a premium total, value lines to a value total: never mixed.
                    # A total whose own label names a value family (sum insured ...) is never a premium total.
                    prem = [m for m in members if "premium" in m.fam]
                    premium = "premium" in T.fam or (not T.fam and bool(prem) and len(prem) == len(members))
                    members = [m for m in members if not (m.fam & {"si", "deductible", "claim"})] if premium                         else [m for m in members if "premium" not in m.fam]
                    if not members:
                        continue
                    sg = set(sig) | {"total_like_label"} | ({"explicit_total_wording"} if explicit else set())
                    if name == "section":
                        _, si = ctx.section(T.path)
                        if min(len(_common(T.path, m.path)) for m in members) > si + 1:
                            sg.add("compatible_parent_heading")
                    if len(sg) < 2:
                        continue
                    total = sum((m.val for m in members), Decimal(0))
                    lines = any(not is_total(m) for m in members)
                    scopes.append((name + ":" + variant, members, sg, total == T.val, total, premium, lines))
            exact = [x for x in scopes if x[3]]
            # a mismatch is reported only on a scope holding at least one plain line (a total set against
            # nothing but another total proves nothing); among the structural readings, the one whose
            # apparent components come closest to the printed figure is reported — still a candidate
            # a mismatch is claimed only on the TIGHT structures (the total's own row or column), never on a
            # whole section, and never against components that are all zero (nothing is compared)
            near = sorted((x for x in scopes if x[6] and not x[0].startswith("section") and x[4] != 0),
                          key=lambda x: abs(T.val - x[4]))
            if not exact and not near:
                continue
            name, members, sig, ok, total, premium, _ = exact[0] if exact else near[0]
            ids = [m.node for m in members]
            ev = set(sig) | ({"exact_arithmetic"} if ok else set())
            code = None if ok else ("PREMIUM_MISMATCH" if premium else "TOTAL_MISMATCH")
            for m in members:
                per = set(ev) | ({"same_table"} if m.table == T.table else set())
                self.rel("component_of", m.node, T.node, "strong" if ok else "candidate", per,
                         "established" if ok else "candidate", "arithmetic" if ok else "rule", ids + [T.node],
                         code, detail={"scope": name})
            self.g.checks.append(Check(
                check_id=self._id("k"), kind="premium" if premium else "total", status="ok" if ok else "mismatch",
                total_id=T.node, component_ids=ids, printed_total=_fmt(T.val), computed_total=_fmt(total),
                difference=_fmt(T.val - total), currency=T.code, reason_code=code, evidence=sorted(ev)))
            if not premium:
                found[T.node] = ids
        return found

    # ── S5.2 co-insurance, floater, locations ──────────────────────────────
    def co_insurance(self, doc_id: str) -> None:
        ctx = self.ctx
        d = ctx.docs[doc_id]
        share_rx, tbl_rx = _rx(signals()["co_insurance_share"]), _rx(signals()["co_insurance_table"])
        for t in d.tables:
            head = " ".join([t.caption or ""] + [c.raw for c in t.cells if c.is_header or c.is_caption])
            if not tbl_rx.search(head):
                continue
            share_cols = {c.col for c in t.cells if c.is_header and share_rx.search(c.raw or "")}
            if not share_cols:
                continue
            ids, vals, printed = [], [], None
            for c in t.cells:
                if c.is_header or c.is_caption or c.repeated_header or c.col not in share_cols:
                    continue
                if ctx.total_rx.search(" ".join([c.row_label or "", c.left_label or ""])):
                    f = next((x for x in ctx.by_cell.get((doc_id, c.cell_id), []) if x.number and x.number.normalized), None)
                    printed = Decimal(f.number.normalized) if f else printed      # the printed total row, not a share
                    continue
                f = next((x for x in ctx.by_cell.get((doc_id, c.cell_id), [])
                          if x.kind in ("number", "percentage", "amount") and x.number and x.number.normalized), None)
                if f is not None:
                    ids.append(f.fact_id)
                    vals.append(Decimal(f.number.normalized))
            if not ids:
                continue
            tot = sum(vals, Decimal(0))
            ok = tot == 100 and printed in (None, Decimal(100))
            self.g.checks.append(Check(check_id=self._id("k"), kind="co_insurance", status="ok" if ok else "mismatch",
                                       component_ids=ids, printed_total=_fmt(printed) if printed is not None else "100",
                                       computed_total=_fmt(tot), difference=_fmt(Decimal(100) - tot),
                                       reason_code=None if ok else "COINSURANCE_TOTAL_MISMATCH",
                                       evidence=["same_table", "column_relationship"]))

    def locations(self, doc_id: str) -> None:
        ctx = self.ctx
        d = ctx.docs[doc_id]
        loc_rx, flo_rx = _rx(signals()["location_header"]), _rx(signals()["floater"])
        # a floater value says so in its OWN label ('Sum Insured on floater basis'); a heading such as
        # 'Floater risk locations' over a table or a paragraph does not make every figure under it one
        party_rx, coins_rx = _rx(signals()["party_header"]), _rx(signals()["co_insurance_table"])
        tables = []
        for t in d.tables:
            heads = [c.raw or "" for c in t.cells if c.is_header or c.is_caption] + [t.caption or ""]
            # a location COLUMN is headed by a short label ('Risk Location'); a sentence that mentions
            # locations (a floater condition printed as a table) is wording, not a list of places
            loc_cols = {c.col for c in t.cells if c.is_header and len((c.raw or "").strip()) <= 40
                        and loc_rx.search(c.raw or "")}
            if loc_cols and not any(party_rx.search(h) or coins_rx.search(h) for h in heads):
                tables.append((t, loc_cols))                   # (a party's address is not a risk location)
        in_loc = {t.table_id for t, _c in tables}
        # a floater value says so in its OWN label ('Sum Insured on floater basis'), outside the location
        # list; a heading such as 'Floater risk locations' does not make every figure under it one
        floaters = [f for f in ctx.fs[doc_id].facts
                    if f.kind in ("amount", "number") and f.number and f.number.normalized and ctx.primary_text(f)
                    and f.grounding.table_id not in in_loc and abs(Decimal(f.number.normalized)) >= 1000
                    and flo_rx.search(ctx.own_label(f)) and "premium" not in ctx.family(ctx.own_label(f))]
        for t, loc_cols in tables:
            gid = node(doc_id, t.table_id)
            rows = t.body_rows()
            members, alloc = [], []
            for r in rows:
                lc = next((c for c in t.cells if c.row == r and c.col in loc_cols and (c.raw or "").strip()), None)
                if lc is None:
                    continue
                lid = node(doc_id, lc.cell_id)
                self.g.locations.append(LocationNode(loc_id=lid, document_id=doc_id, text=lc.raw.strip(),
                                                     source=node(doc_id, lc.cell_id), group_id=gid))
                members.append(lid)
                for c in t.cells:
                    if c.row != r or c.col in loc_cols:
                        continue
                    fx = [f for f in ctx.by_cell.get((doc_id, c.cell_id), []) if f.kind in ("amount", "number")
                          and f.number and f.number.normalized and not ctx.not_comp_rx.search(" ".join(c.headers))
                          and "premium" not in ctx.family(" ".join(c.headers))
                          and (f.kind == "amount" or abs(Decimal(f.number.normalized)) >= 1000)]
                    for f in fx:
                        alloc.append(f.fact_id)
                        self.rel("applies_to_location", f.fact_id, lid, "strong",
                                 ["same_table", "column_relationship", "location_list"], "established", "rule",
                                 [f.fact_id, lid])
            if len(members) < 2:
                continue
            if floaters and not alloc:
                for f in floaters:
                    self.rel("shares_floater_si", gid, f.fact_id, "strong", ["floater_wording", "location_list"],
                             "established", "rule", [f.fact_id] + members, detail={"members": members})
            elif not alloc:
                self.note("LOCATION_ALLOCATION_NOT_STATED", members,
                          "several locations are listed and no per-location value is printed; no value is "
                          "allocated to any of them")

    # ── S5.3 limit / deductible scopes ─────────────────────────────────────
    def scopes(self, doc_id: str) -> None:
        ctx = self.ctx
        lim = [(_rx(p), n) for p, n in signals()["limit_scope"]]
        ded = [(_rx(p), n) for p, n in signals()["deductible_scope"]]
        seen: Set[str] = set()
        cands: List[NumericFact] = []
        for (d, cid) in ctx.by_cell:
            if d == doc_id:
                f = ctx.cell_node(d, cid)
                if f is not None and f.kind != "state":
                    cands.append(f)
        cands += [f for f in ctx.fs[doc_id].facts if not f.grounding.cell_id and ctx.primary_text(f)
                  and f.kind in ("amount", "number", "formula") and ctx.prefix_label(f)]
        for f in cands:
            if f.fact_id in seen:
                continue
            seen.add(f.fact_id)
            if f.kind in ("amount", "number") and (ctx.not_comp_rx.search(" ".join(f.grounding.headers)) or (
                    f.kind == "number" and f.number and f.number.value and abs(f.number.value) < 1000)):
                continue                                       # a serial number / count carries no scope
            own = _abbr(ctx.own_label(f))
            cap = _abbr(f.grounding.caption or "")
            formula = _abbr(f.formula.raw_formula) if f.formula else ""
            cell = _abbr(ctx.source_raw(f)) if f.grounding.cell_id else ""      # '10,000 each and every loss'
            if ctx.ded_rx.search(own) or ctx.ded_rx.search(cap) or (formula and ctx.ded_rx.search(_abbr(ctx.source_raw(f)))):
                # the scope an excess PRINTS: its own label / formula, or an excess table's title
                text = " ".join([own, formula, cell, cap if ctx.ded_rx.search(cap) else ""])
                hits = [(rx.search(text), target) for rx, target in ded if rx.search(text)]
                for m, target in hits:
                    self.rel("deductible_for", f.fact_id, target, "strong", ["deductible_label", "scope_wording"],
                             "established", "rule", [f.fact_id], detail={"wording": m.group(0)})
                if not hits and f.grounding.table_id and f.grounding.caption and not ctx.ded_rx.search(cap):
                    # an 'Excess' column of a cover's own table: the excess of the cover the caption names
                    tnode = node(doc_id, f.grounding.table_id)
                    self.rel("deductible_for", f.fact_id, tnode, "strong", ["deductible_label", "same_table"],
                             "established", "rule", [f.fact_id, tnode], detail={"cover": f.grounding.caption})
                continue
            text = " ".join([own, cell, cap])
            for rx, target in lim:
                m = rx.search(text)
                if m:
                    self.rel("limits", f.fact_id, target, "strong", ["label", "scope_wording"], "established", "rule",
                             [f.fact_id], detail={"wording": m.group(0)})

    # ── S5.4 duplicates ─────────────────────────────────────────────────────
    def representation_dups(self, doc_id: str) -> None:
        """Flowing text that re-prints a table: a figure is the cell's figure only when
        exactly ONE cell of the re-printed tables carries that value."""
        ctx = self.ctx
        d = ctx.docs[doc_id]
        blocks = {b.block_id: b for p in d.pages for b in p.blocks if b.duplicates}
        index: Dict[Tuple[str, str], Dict[str, List[str]]] = {}
        for f in ctx.fs[doc_id].facts:
            g = f.grounding
            if g.cell_id or g.block_id not in blocks or f.kind not in ("amount", "number") or not f.number \
                    or f.number.normalized is None:
                continue
            key = (g.block_id, "")
            if key not in index:
                idx: Dict[str, List[str]] = {}
                for tid in blocks[g.block_id].duplicates:
                    t = ctx.table.get((doc_id, tid))
                    for c in (t.cells if t else []):
                        for x in ctx.by_cell.get((doc_id, c.cell_id), []):
                            if x.kind in ("amount", "number") and x.number and x.number.normalized is not None:
                                idx.setdefault(x.number.normalized, []).append(x.fact_id)
                index[key] = idx
            hits = index[key].get(f.number.normalized, [])
            if len(hits) == 1:
                self.dup(hits[0], f.fact_id, ["repeated_representation", "same_value", "same_document"])

    def dup(self, canonical: str, other: str, evidence: List[str]) -> None:
        self.rel("duplicate_of", other, canonical, "strong", evidence, "established", "rule", [canonical, other])
        grp = next((x for x in self.g.duplicates if x.canonical == canonical), None)
        if grp is None:
            grp = DuplicateGroup(group_id=self._id("d"), canonical=canonical, members=[canonical])
            self.g.duplicates.append(grp)
        if other not in grp.members:
            grp.members.append(other)
        grp.evidence = sorted(set(grp.evidence) | set(evidence))


def _common(a: List[str], b: List[str]) -> List[str]:
    out = []
    for x, y in zip(a or [], b or []):
        if x != y:
            break
        out.append(x)
    return out


# ═════════════════════════════════════════════════════════════════════════════
# Lineage (S6 identity)
# ═════════════════════════════════════════════════════════════════════════════
def _ident_key(s: str) -> str:
    return re.sub(r"[\W_]+", "", s or "").upper()


def same_policy(a: str, b: str) -> str:
    """'same' only for the same printed number (spacing / punctuation aside);
    'suffix_variant' when one is the other plus a separated suffix (a renewal or an
    endorsement serial — NOT proof of the same contract); otherwise 'different'."""
    ka, kb = _ident_key(a), _ident_key(b)
    if not ka or not kb:
        return "different"
    if ka == kb:
        return "same"
    short, long_ = sorted((a.strip().upper(), b.strip().upper()), key=len)
    if long_.startswith(short) and len(long_) > len(short) and long_[len(short)] in "/-._ ":
        return "suffix_variant"
    return "different"


def identifiers(doc: LayoutDocument, start: int = 0) -> List[Identifier]:
    labels = [(k, _rx(r"^\W*(?:%s)" % p)) for k, p in signals()["identifier_label"]]
    tok = re.compile(signals()["identifier_token"], re.I)
    text_rx = _rx(r"(?P<label>%s)\s*[:.\-]*\s*(?P<id>%s)" % (
        "|".join("(?:%s)" % p for _, p in signals()["identifier_label"]), signals()["identifier_token"]))
    out: List[Identifier] = []
    seen = set()

    def kind_of(label: str) -> Optional[str]:
        for k, rx in labels:
            if rx.search(label or ""):
                return k
        return None

    def add(kind, raw, page, src, quote):
        if not re.search(r"\d", raw):
            return
        key = (kind, _ident_key(raw))
        if key in seen:
            return
        seen.add(key)
        out.append(Identifier(ident_id="id%d" % (start + len(out) + 1), document_id=doc.doc_id, kind=kind, raw=raw,
                              normalized=_ident_key(raw), page=page, source=src, quote=quote))

    for t in doc.tables:
        for c in t.cells:
            if c.is_header or c.is_caption or c.col == 0:
                continue
            k = kind_of(c.left_label) if c.left_label else kind_of(c.row_label or "")   # the nearest label wins
            if not k or not (c.raw or "").strip() or (c.raw or "").strip() == ":":
                continue
            m = tok.search(c.raw)
            if m:
                add(k, m.group(0), c.page, node(doc.doc_id, c.cell_id), c.raw.strip())
    for p in doc.pages:
        for b in p.blocks:
            if b.kind not in ("paragraph", "heading"):
                continue
            for m in text_rx.finditer(b.raw):
                k = kind_of(m.group("label"))
                if k:
                    add(k, m.group("id"), b.page, node(doc.doc_id, b.block_id), m.group(0))
    return out


# ═════════════════════════════════════════════════════════════════════════════
# reconcile
# ═════════════════════════════════════════════════════════════════════════════
def reconcile(docs: List[LayoutDocument], facts: Optional[Dict[str, FactSet]] = None) -> PolicyGraph:
    """The policy graph of a case's POLICY documents (schedule, endorsements,
    annexures ...). `facts` are the P3 FactSets (built here when not given); they
    are read, never modified."""
    ids = [d.doc_id for d in docs]
    if len(set(ids)) != len(ids):
        raise ValueError("reconcile: document ids must be unique, got %s" % ids)
    ctx = _Ctx(docs, facts)
    B = _Graph(ctx)
    g = B.g
    for d in docs:
        g.documents.append(GraphDocument(doc_id=d.doc_id, role=d.role.role if d.role else "unknown",
                                         subrole=d.role.subrole if d.role else None,
                                         candidate_roles=list(d.role.candidate_roles) if d.role else []))
        g.identifiers += identifiers(d, len(g.identifiers))
    _lineage(B)
    totals: Dict[str, List[str]] = {}
    for d in docs:
        totals.update(B.components(d.doc_id))
        B.co_insurance(d.doc_id)
        B.locations(d.doc_id)
        B.scopes(d.doc_id)
        B.representation_dups(d.doc_id)
    _references(B, totals)
    _percentages(B, totals)
    _effects(B, totals)
    return g


def facts_of(docs: List[LayoutDocument]) -> Dict[str, FactSet]:
    return {d.doc_id: extract_facts(d) for d in docs}


# ── lineage ───────────────────────────────────────────────────────────────
def _link(a: str, b: str, A: Dict[str, List[Identifier]], Bk: Dict[str, List[Identifier]]):
    pa, pb = A.get("policy_no", []), Bk.get("policy_no", [])
    for x in pa:
        for y in pb:
            if same_policy(x.raw, y.raw) == "same":
                return "same_policy", a, b, ["same_policy_number", "identifier_match"], [x.ident_id, y.ident_id]
    for kind, lk in (("extended_from", "extended_from"), ("renewal_of", "renewal_of"), ("base_policy_no", "base_policy")):
        for src, dst, S, T in ((a, b, A, Bk), (b, a, Bk, A)):
            for x in S.get(kind, []):
                for y in T.get("policy_no", []):
                    if same_policy(x.raw, y.raw) == "same":
                        return lk, src, dst, ["identifier_match"], [x.ident_id, y.ident_id]
    if pa and pb:
        for x in pa:
            for y in pb:
                if same_policy(x.raw, y.raw) == "suffix_variant":
                    return "suffix_variant", a, b, [], [x.ident_id, y.ident_id]
        return "different_policy", a, b, [], [pa[0].ident_id, pb[0].ident_id]
    return "unknown", a, b, [], []


def _lineage(B: _Graph) -> None:
    g, ctx = B.g, B.ctx
    by_doc: Dict[str, Dict[str, List[Identifier]]] = {}
    for i in g.identifiers:
        by_doc.setdefault(i.document_id, {}).setdefault(i.kind, []).append(i)
    for doc_id, kinds in by_doc.items():
        for kind, ids in kinds.items():
            if len({x.normalized for x in ids}) > 1:
                B.conflict("FACT_CONFLICT", [x.ident_id for x in ids], [x.raw for x in ids],
                           "%s prints two different %s values" % (doc_id, kind))
    parent = {d: d for d in ctx.order}

    def find(x):
        while parent[x] != x:
            x = parent[x]
        return x

    for i, a in enumerate(ctx.order):
        for b in ctx.order[i + 1:]:
            kind, src, dst, ev, inputs = _link(a, b, by_doc.get(a, {}), by_doc.get(b, {}))
            if kind == "same_policy":
                parent[find(a)] = find(b)
            proven = kind in ("same_policy", "extended_from", "renewal_of", "base_policy")
            g.lineage.append(LineageLink(doc_a=src, doc_b=dst, kind=kind, evidence=ev, inputs=inputs,
                                         reason_code=None if proven else "LINEAGE_UNPROVEN"))
    roots: List[str] = []
    for d in ctx.order:
        if find(d) not in roots:
            roots.append(find(d))
    for gd in g.documents:
        gd.group = "contract%d" % (roots.index(find(gd.doc_id)) + 1)


def contract_docs(g: PolicyGraph, doc_id: str) -> List[str]:
    grp = g.group_of(doc_id)
    return [d.doc_id for d in g.documents if d.group == grp]


def lineage_kind(g: PolicyGraph, a: str, b: str) -> str:
    if a == b:
        return "same_policy"
    for x in g.lineage:
        if {x.doc_a, x.doc_b} == {a, b}:
            return x.kind
    return "unknown"


# ── references ────────────────────────────────────────────────────────────
_KW = {"memo": "memo", "memorandum": "memo", "annexure": "annexure", "annex": "annexure", "appendix": "annexure",
       "attachment": "annexure", "list": "annexure", "schedule": "schedule", "endorsement": "clause",
       "clause": "clause", "wording": "wording", "policy": "wording"}


def _idn(s: Optional[str]) -> str:
    s = (s or "").strip()
    if not s:
        return ""
    sid = section_id("section " + s) if re.fullmatch(r"[IVXivx]{1,4}|\d{1,4}", s) else None
    return sid or _ident_key(s)


def _scope_docs(g: PolicyGraph, doc_id: str) -> List[str]:
    """A TITLED target (memo / annexure / schedule) is looked up in every policy document
    handed in: an annexure rarely prints the policy number, and several plausible targets
    make the reference ambiguous rather than resolved."""
    return [d.doc_id for d in g.documents]


def _references(B: _Graph, totals: Dict[str, List[str]]) -> None:
    g, ctx = B.g, B.ctx
    role = {d.doc_id: d.role for d in g.documents}
    cand_roles = {d.doc_id: d.candidate_roles for d in g.documents}
    titled = _rx(signals()["titled_target"])
    titles: Dict[Tuple[str, str], List[Tuple[str, str]]] = {}          # (kind, id) -> [(doc, node)]
    for d in ctx.docs.values():
        entries = [(h.text, node(d.doc_id, h.heading_id)) for h in d.headings]
        entries += [(t.caption.split(";")[0], node(d.doc_id, t.table_id)) for t in d.tables if t.caption]
        first = next((p.raw_text for p in d.pages if (p.raw_text or "").strip()), "")
        if first.strip():
            entries.append((first.strip().splitlines()[0][:160], doc_node(d.doc_id)))
        for text, nid in entries:
            m = titled.match(normalize_text(text)[0])
            if m:
                titles.setdefault((_KW[m.group(1).lower()], _idn(m.group(2))), []).append((d.doc_id, nid))

    def record(text, ttype, frm, cands, doc_id, *, claim_side=False, why_missing="REFERENCE_UNRESOLVED",
               evidence=()):
        cands = list(dict.fromkeys(cands))
        if claim_side:
            st, tid, code, ev = "unresolved", None, "FORMULA_BASE_UNRESOLVED", []
        elif len(cands) == 1:
            st, tid, code, ev = "resolved", cands[0], None, ["target_named", "unique_candidate"] + list(evidence)
        elif cands:
            st, tid, code, ev = "ambiguous", None, "REFERENCE_AMBIGUOUS", ["target_named"] + list(evidence)
        else:
            st, tid, code, ev = "missing", None, why_missing, list(evidence)
        ref = Reference(text=text, target_type=ttype, resolution_status=st, from_=frm, target_id=tid,
                        rid=B._id("ref"), candidates=cands if st == "ambiguous" else [], reason_code=code,
                        evidence=sorted(set(ev)),
                        derivation=DerivationInfo(method="reference_resolution", inputs=[frm] + cands))
        ref.validate("Reference")
        g.references.append(ref)
        if st == "resolved":
            B.rel("references", frm, tid, "strong", ev, "established", "reference_resolution", [frm, tid],
                  detail={"text": text})
        return ref

    # 1. titled targets: memo / annexure / schedule / list / clause / "as attached"
    for doc_id in ctx.order:
        scope = _scope_docs(g, doc_id)
        mentioned: Set[str] = set()
        for f in ctx.fs[doc_id].facts:
            # a table HEADER is not parsed for facts, so a reference printed there survives only in the
            # flowing-text copy of the table: references are read from both, once per wording
            if f.kind != "reference" or f.reference.raw.lower() in mentioned:
                continue
            mentioned.add(f.reference.raw.lower())
            r = f.reference
            words = (r.target_text or "").split()
            kw = _KW.get(words[0].lower(), "annexure") if words and words[0].lower() in _KW else "annexure"
            ident = _idn(" ".join(words[1:])) if len(words) > 1 else ""
            if words and words[0].lower() in ("schedule",) and not ident:
                cands = [doc_node(d) for d in scope if role[d] == "schedule"]
            elif words and words[0].lower() in ("wording", "policy") and not ident:
                cands = [doc_node(d) for d in scope if role[d] == "wording"]
            elif ident:
                cands = [n for d, n in titles.get((kw, ident), []) if d in scope]
            elif kw in ("memo", "clause"):
                record(r.raw, r.target_type, f.fact_id, [], doc_id, why_missing="REFERENCE_UNRESOLVED")
                continue
            else:                                                     # un-numbered annexure / list / as attached
                cands = [doc_node(d) for d in scope if d != doc_id and (role[d] == "annexure" or (
                    role[d] == "policy_candidate" and "annexure" in cand_roles[d]))]
                cands += [n for (k, _i), hits in titles.items() if k == "annexure"
                          for d, n in hits if d in scope and d != doc_id and doc_node(d) not in cands]
            record(r.raw, r.target_type, f.fact_id, cands, doc_id)

    # 2. formula dependencies (minimum / maximum / base) -> a value node of the SAME document
    claim_rx = _any("claim_side_ref")
    for doc_id in ctx.order:
        for f in ctx.fs[doc_id].facts:
            if f.kind != "formula" or not ctx.primary_text(f):
                continue
            fm = f.formula
            for role_, ref in (("base_ref", fm.base_ref), ("minimum_ref", fm.minimum_ref), ("maximum_ref", fm.maximum_ref)):
                if not ref:
                    continue
                if claim_rx.search(ref):
                    record(ref, "value", f.fact_id, [], doc_id, claim_side=True)
                    continue
                cands = _named(ctx, doc_id, ref, f)
                rr = record(ref, "value", f.fact_id, cands, doc_id)
                if role_ == "base_ref" and rr.resolution_status == "resolved" and fm.percentage is not None:
                    tgt = ctx.fact.get(rr.target_id)
                    if tgt is not None and tgt.kind in ("amount", "number") and tgt.number and tgt.number.normalized:
                        ev = ["percentage_wording", "target_named", "unique_candidate"]
                        pct = Decimal(str(fm.percentage))
                        printed = [x for x in ctx.by_cell.get((doc_id, f.grounding.cell_id or ""), [])
                                   if x.kind in ("amount", "number") and x.number and x.number.normalized]
                        if any(Decimal(x.number.normalized) == Decimal(tgt.number.normalized) * pct / 100 for x in printed):
                            ev.append("exact_arithmetic")
                        B.rel("percentage_of", f.fact_id, rr.target_id, "strong", ev, "established",
                              "reference_resolution", [f.fact_id, rr.target_id], pct=fm.percentage,
                              detail={"role": role_})

    # 3. schedule-item references ("as per 1(b) above") and named clauses ("as per Location Clause")
    item_rx, clause_rx = _rx(signals()["schedule_item_ref"]), _rx(signals()["named_clause_ref"])
    lim = [(_rx(p), n) for p, n in signals()["limit_scope"]]
    for doc_id in ctx.order:
        d = ctx.docs[doc_id]
        mentions = [(h.text, node(doc_id, h.heading_id)) for h in d.headings]
        mentions += [(t.caption, node(doc_id, t.table_id)) for t in d.tables if t.caption]
        done = set()
        for text, frm in mentions:
            for m in item_rx.finditer(text or ""):
                key = (m.group(0).lower(), frm)
                if key in done:
                    continue
                done.add(key)
                num, let, sub = m.group(1), m.group(2).lower(), (m.group(3) or "").lower()
                heads = [h for h in d.headings if re.match(r"^\W*%s\s*\)" % let, h.text, re.I)
                         and any(re.match(r"^\W*%s\s*[.)]" % num, p) for p in h.path[:-1])]
                cands = [node(doc_id, h.heading_id) for h in heads]
                if sub and len(heads) == 1:
                    cands = [node(doc_id, c.cell_id) for t in d.tables if t.heading_path and t.heading_path[-1] == heads[0].text
                             for c in t.cells if c.is_header and re.match(r"^\W*%s\s*\)" % sub, c.raw or "", re.I)]
                rr = record(m.group(0), "schedule_item", frm, cands, doc_id)
                if rr.resolution_status == "resolved":
                    B.item_refs.setdefault(doc_id, []).append((m.group(0).lower(), rr.target_id))
        for f in ctx.fs[doc_id].facts:
            if not ctx.primary_text(f) or f.kind not in ("amount", "number", "formula"):
                continue
            m = clause_rx.search(ctx.own_label(f))
            if not m:
                continue
            name = m.group(1).strip()
            pat = re.compile(r"^\W*%s\s+clause\b" % re.escape(name), re.I)
            hits = [(node(doc_id, c.cell_id), c.raw) for t in d.tables for c in t.cells if pat.match(c.raw or "")]
            hits += [(node(doc_id, b.block_id), b.raw) for p in d.pages for b in p.blocks
                     if b.kind in ("paragraph", "heading") and pat.match(b.raw or "")]
            rr = record(m.group(0), "clause", f.fact_id, [h[0] for h in hits], doc_id)
            if rr.resolution_status == "resolved":
                txt = dict(hits)[rr.target_id]
                for rx, target in lim:
                    mm = rx.search(txt)
                    if mm:
                        B.rel("limits", f.fact_id, target, "candidate", ["clause_reference", "scope_wording"],
                              "candidate", "reference_resolution", [f.fact_id, rr.target_id],
                              detail={"wording": mm.group(0), "clause": rr.target_id})


def _named(ctx: _Ctx, doc_id: str, ref: str, frm: NumericFact) -> List[str]:
    """Value nodes of ONE document whose own printed context names `ref`
    ('testing period excess' -> the excess column headed 'For Testing Period
    Claims'). Never another document: a generic 'SI' is not resolved across files."""
    sids = section_ids_in(ref)
    want = {t for t in tokens(re.sub(r"\b(?:section|part)\s*[-:.]?\s*(?:[ivxlc]+|\d+|[a-z])\b", " ", ref, flags=re.I))}
    if not want:
        return []
    out = []
    own_cell = frm.grounding.cell_id
    for (d, cid) in ctx.by_cell:
        if d != doc_id or cid == own_cell:
            continue
        nf = ctx.cell_node(d, cid)
        if nf is None or nf.kind == "state":
            continue
        if nf.kind in ("number", "amount") and ctx.not_comp_rx.search(" ".join(nf.grounding.headers)):
            continue
        text = ctx.context(nf)
        if not want <= tokens(text):
            continue
        if sids:
            sec, _ = ctx.section(nf.grounding.heading_path)
            if not sids & ({section_id(sec or "")} | section_ids_in(text)):
                continue
        out.append(nf.fact_id)
    for f in ctx.fs[doc_id].facts:
        if f.grounding.cell_id or f is frm or not ctx.primary_text(f) or f.kind not in ("amount", "number", "formula"):
            continue
        lab = ctx.prefix_label(f)
        if lab and want <= tokens(lab + " " + (f.grounding.heading_path[-1] if f.grounding.heading_path else "")):
            out.append(f.fact_id)
    return out


# ── percentages (corroborative unless wording states the base) ─────────────
def _pct(src: Decimal, tgt: Decimal) -> Optional[Decimal]:
    if tgt <= 0 or src <= 0 or src >= tgt:
        return None
    p = src * 100 / tgt
    return p if (p * 100) == (p * 100).to_integral_value() else None


def _percentages(B: _Graph, totals: Dict[str, List[str]]) -> None:
    ctx = B.ctx
    have = {(r.source, r.target) for r in B.g.relations if r.type == "percentage_of"}
    for doc_id in ctx.order:
        figs = ctx.figures(doc_id)
        targets = [x for x in figs if x.node in totals or "si" in concept_signals(x.own)]
        for T in targets:
            comps = set(totals.get(T.node, []))
            for x in figs:
                if x is T or x.node in comps or "premium" in x.fam or abs(x.val) < 1000 or (x.node, T.node) in have:
                    continue
                p = _pct(x.val, T.val)
                if p is not None:
                    B.rel("percentage_of", x.node, T.node, "corroborative_only", ["exact_arithmetic"], "candidate",
                          "arithmetic", [x.node, T.node], "ARITHMETIC_ONLY", pct=float(p))
                    have.add((x.node, T.node))
        # a figure under a caption / heading that cites a resolved schedule item
        for ref_text, tgt in B.item_refs.get(doc_id, []):
            tnode = tgt.split("@", 1)[1]
            head = next((h for h in ctx.docs[doc_id].headings if h.heading_id == tnode), None)
            cell = ctx.cell.get((doc_id, tnode))
            under = [x for x in figs if (head is not None and head.text in x.path)
                     or (cell is not None and x.table == cell.table_id and x.cell.col == cell.col)]
            for x in figs:
                cap = (x.f.grounding.caption or "")
                src_text = cap if ref_text in cap.lower() or not x.path else (cap + " " + x.path[-1])
                own_refs = [m.group(0).lower() for m in _rx(signals()["schedule_item_ref"]).finditer(cap)] \
                    or [m.group(0).lower() for m in _rx(signals()["schedule_item_ref"]).finditer(x.path[-1] if x.path else "")]
                if ref_text not in own_refs or ref_text not in src_text.lower():
                    continue
                for T in under:
                    p = _pct(x.val, T.val)
                    if p is not None and (x.node, T.node) not in have:
                        B.rel("percentage_of", x.node, T.node, "corroborative_only",
                              ["exact_arithmetic", "cross_reference_wording"], "candidate", "arithmetic",
                              [x.node, T.node, tgt], "ARITHMETIC_ONLY", pct=float(p), detail={"reference": ref_text})
                        have.add((x.node, T.node))


# ── S6 effects — typed, evidenced, never "latest wins" ────────────────────
_BASE_ROLES = ("schedule",)
_GENERIC = {"hereby", "agreed", "declared", "noted", "understood", "that", "it", "effect", "from", "wef", "under",
            "section", "si", "policy", "insurance", "this", "said", "above", "mentioned", "sum", "insured", "value",
            "limit", "all", "other", "terms", "remain", "unchanged", "part", "we", "our"}


def _si_like(ctx: _Ctx, f: NumericFact) -> bool:
    return "si" in concept_signals(ctx.own_label(f))


def _effects(B: _Graph, totals: Dict[str, List[str]]) -> None:
    g, ctx = B.g, B.ctx
    role = {d.doc_id: d.role for d in g.documents}
    cand_roles = {d.doc_id: d.candidate_roles for d in g.documents}
    bases = [d for d in ctx.order if role[d] in _BASE_ROLES]
    verbs = [(_rx(p), t) for p, t in signals()["effect_verbs"]]
    eff_rx = _rx(signals()["effective_label"])
    for a in ctx.order:
        # only an endorsement (or a policy-looking document whose open role is endorsement) can amend the
        # schedule; an annexure / wording / declaration is read alongside it, never as a change to it
        if a in bases or not (role[a] == "endorsement" or (role[a] == "policy_candidate"
                                                            and "endorsement" in cand_roles[a])):
            continue
        targets_docs = []
        for b in bases:
            k = lineage_kind(g, a, b)
            if k == "different_policy":
                B.note("LINEAGE_UNPROVEN", [doc_node(a), doc_node(b)],
                       "%s and %s print different policy numbers: nothing in one modifies the other" % (a, b))
                continue
            targets_docs.append((b, k))
        if not targets_docs:
            continue
        same_contract = all(k == "same_policy" for _b, k in targets_docs)
        used_new: Set[str] = set()
        # A. modifying wording
        for sent, key, s0, s1 in _sentences(ctx, a):
            for rx, etype in verbs:
                m = rx.search(sent)
                if not m:
                    continue
                subject = sent[:m.start()]
                new = [f for f in ctx.fs[a].facts if _in_span(f, key, (s0 + m.end(), s1))
                       and f.kind in ("amount", "number") and f.number and f.number.normalized]
                start = [f for f in ctx.fs[a].facts if f.kind == "period" and f.period.kind in ("start", "range")
                         and _in_span(f, key, (s0, s1))]
                if not start:
                    start = [f for f in ctx.fs[a].facts if f.kind == "period" and f.period.kind == "start"
                             and eff_rx.search(f.period.raw or "")]
                sids = section_ids_in(subject)
                fam = concept_signals(subject)
                bare = re.sub(r"\b(?:section|part)\s*[-:.]?\s*(?:[ivxlc]+|\d+|[a-z])\b|\d", " ", subject, flags=re.I)
                want = tokens(bare) - _GENERIC
                for f in start:
                    want -= tokens(f.period.raw or "")
                cands: List[str] = []
                for b, _k in targets_docs:
                    for x in ctx.figures(b):
                        if sids and section_id(x.sec or "") not in sids:
                            continue
                        lab = x.own + " " + (x.f.grounding.caption or "")
                        if fam and not (fam & concept_signals(lab) or ("si" in fam and x.node in totals)):
                            continue
                        if want and not want <= tokens(lab):
                            continue
                        cands.append(x.node)
                src = new[0].fact_id if new else node(a, key[1][1])
                dp = start[0].period.start_date if start else None
                effective = EffectiveWindow(from_=(dp.normalized or dp.raw) if dp else start[0].period.raw) \
                    if start else None
                evidence = ["modifying_wording"] + (["same_policy_number"] if same_contract else []) \
                    + (["effective_date_stated"] if effective else []) \
                    + (["target_named", "unique_candidate"] if len(cands) == 1 else [])
                ok = same_contract and len(cands) == 1 and effective is not None
                reason = None if ok else ("LINEAGE_UNPROVEN" if not same_contract else
                                          "EFFECTIVE_DATE_UNKNOWN" if effective is None and len(cands) == 1 else
                                          "EFFECT_UNPROVEN")
                inputs = [src] + cands + [x.fact_id for x in start[:1]]
                detail = {"effective_candidates": _date_candidates(dp), "verb": m.group(0),
                          "effective_fact": start[0].fact_id if start else None, "targets_considered": cands}
                for t in (cands or [doc_node(targets_docs[0][0])]):
                    B.rel(etype, src, t, "strong" if ok else "unresolved", evidence,
                          "established" if ok else "unresolved", "rule", inputs, reason, effective=effective,
                          scope_match="confirmed" if ok else "unproven", wording_support=sent.strip(), detail=detail)
                used_new.update(x.fact_id for x in new[:1])
                break
        # B. an amending document's sum insured with NO modifying wording: both kept, unresolved
        for x in ctx.figures(a):
            if x.node in used_new or not _si_like(ctx, x.f):
                continue
            for b, k in targets_docs:
                for y in ctx.figures(b):
                    if not (_si_like(ctx, y.f) or y.node in totals) or "premium" in y.fam:
                        continue
                    if x.sec and y.sec and section_id(x.sec) != section_id(y.sec):
                        continue
                    if norm_label(x.own) == norm_label(y.own) and x.val == y.val and k == "same_policy":
                        B.dup(y.node, x.node, ["same_label", "same_value", "same_contract"])
                        continue
                    differ = x.val != y.val
                    ev = (["same_policy_number"] if k == "same_policy" else []) + ["label"] + _period_signal(ctx, a, b)
                    B.rel("modifies", x.node, y.node, "unresolved", ev, "unresolved", "rule", [x.node, y.node],
                          "SI_CONFLICT" if differ else ("EFFECT_UNPROVEN" if k == "same_policy" else "LINEAGE_UNPROVEN"),
                          scope_match="unproven",
                          detail={"why": "an amending / later document states a sum insured; its wording does not "
                                         "say it replaces, caps or forms part of the schedule value"})
                    if differ:
                        B.conflict("SI_CONFLICT", [y.node, x.node], [_fmt(y.val), _fmt(x.val)],
                                   "two sums insured of overlapping apparent scope; no wording proves one "
                                   "replaces, caps or forms part of the other")
        # C. restatements with the same label, value and currency (premium, GST ...) are duplicates
        for x in ctx.figures(a):
            if _si_like(ctx, x.f) or x.node in used_new or not norm_label(x.own):
                continue
            for b, k in targets_docs:
                if k != "same_policy":
                    continue
                y = next((y for y in ctx.figures(b) if norm_label(x.own) == norm_label(y.own) and x.val == y.val
                          and (x.code == y.code or not x.code or not y.code)), None)
                if y is not None:
                    B.dup(y.node, x.node, ["same_label", "same_value", "same_contract"])
    # two schedules of one contract printing different sums insured under the same label
    for i, a in enumerate(bases):
        for b in bases[i + 1:]:
            if lineage_kind(g, a, b) != "same_policy":
                continue
            for x in ctx.figures(a):
                if not _si_like(ctx, x.f):
                    continue
                for y in ctx.figures(b):
                    if norm_label(x.own) == norm_label(y.own) and x.val != y.val:
                        B.conflict("SI_CONFLICT", [x.node, y.node], [_fmt(x.val), _fmt(y.val)],
                                   "two schedules of one contract print different values for the same label; "
                                   "neither is preferred for being later")


def _date_candidates(dp) -> List[str]:
    if dp is None:
        return []
    return [dp.normalized] if dp.normalized else list(dp.candidates)


def _period_signal(ctx: _Ctx, a: str, b: str) -> List[str]:
    def ranges(d):
        out = set()
        for f in ctx.fs[d].facts:
            p = f.period
            if f.kind == "period" and p.kind == "range" and p.start_date and p.end_date \
                    and p.start_date.normalized and p.end_date.normalized:
                out.add((p.start_date.normalized, p.end_date.normalized))
        return out
    ra, rb = ranges(a), ranges(b)
    if ra & rb:
        return ["same_period"]
    if any(x[0] <= y[1] and y[0] <= x[1] for x in ra for y in rb):
        return ["overlapping_period"]
    return []


def _key(f: NumericFact) -> Tuple[str, Tuple[str, str]]:
    g = f.grounding
    return g.document_id, (("cell", g.cell_id) if g.cell_id else ("block", g.block_id or ""))


def _in_span(f: NumericFact, key, span: Tuple[int, int]) -> bool:
    g = f.grounding
    return _key(f) == key and g.raw_start is not None and span[0] <= g.raw_start < span[1]


def _sentences(ctx: _Ctx, doc_id: str):
    """(sentence, source key, start, end) over the paragraph / heading blocks and
    cells of one document; offsets index the source's raw text."""
    d = ctx.docs[doc_id]
    srcs = [((doc_id, ("block", b.block_id)), b.raw) for p in d.pages for b in p.blocks
            if b.kind in ("paragraph", "heading") and (doc_id, b.block_id) not in ctx.dup_blocks]
    srcs += [((doc_id, ("cell", c.cell_id)), c.raw) for t in d.tables for c in t.cells
             if not (c.is_header or c.is_caption)]
    for key, raw in srcs:
        raw = raw or ""
        s = 0
        for m in re.finditer(r"[.;](?=\s+[A-Z(])|\n\s*\n", raw):
            yield raw[s:m.end()], key, s, m.end()
            s = m.end()
        if s < len(raw):
            yield raw[s:], key, s, len(raw)


# ── integrity ──────────────────────────────────────────────────────────────
def check_graph(g: PolicyGraph, docs: List[LayoutDocument], facts: Dict[str, FactSet]) -> List[str]:
    """Every id the graph names exists; every relation rests on more than arithmetic
    or an equal number; every derived record names its inputs. [] = consistent."""
    errs: List[str] = []
    fids = {f.fact_id for fs in facts.values() for f in fs.facts}
    nodes = set()
    for d in docs:
        nodes.add(doc_node(d.doc_id))
        nodes |= {node(d.doc_id, h.heading_id) for h in d.headings}
        nodes |= {node(d.doc_id, t.table_id) for t in d.tables}
        nodes |= {node(d.doc_id, c.cell_id) for t in d.tables for c in t.cells}
        nodes |= {node(d.doc_id, b.block_id) for p in d.pages for b in p.blocks}
    idents = {i.ident_id for i in g.identifiers}

    def known(x: str) -> bool:
        return x in fids or x in nodes or x in idents or x.startswith(("scope:", "stage:", "peril:"))

    weak = set(O.values("corroborative_signals"))
    for r in g.relations:
        for end in (r.source, r.target):
            if not known(end):
                errs.append("%s %s: unknown end %r" % (r.rid, r.type, end))
        if not r.derivation or not r.derivation.inputs or not all(known(i) for i in r.derivation.inputs):
            errs.append("%s %s: inputs missing or unknown" % (r.rid, r.type))
        if not [e for e in r.evidence if e not in weak] and not (r.type == "percentage_of"
                                                                 and r.strength == "corroborative_only"):
            errs.append("%s %s: arithmetic / equal number alone" % (r.rid, r.type))
    for ref in g.references:
        for x in [ref.from_ or ""] + ([ref.target_id] if ref.target_id else []) + ref.candidates:
            if not known(x):
                errs.append("%s: unknown id %r" % (ref.rid, x))
    for c in g.conflicts:
        for x in c.fact_ids:
            if not known(x):
                errs.append("%s: unknown id %r" % (c.cid, x))
    for k in g.checks:
        for x in k.component_ids + ([k.total_id] if k.total_id else []):
            if not known(x):
                errs.append("%s: unknown id %r" % (k.check_id, x))
    for grp in g.duplicates:
        if grp.canonical not in grp.members or not all(known(x) for x in grp.members):
            errs.append("%s: canonical / members inconsistent" % grp.group_id)
    return errs
