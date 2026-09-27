"""S6 — policy state at the loss date (P4). Deterministic; no provider call.

    policy_state(graph, docs, facts, loss_date=None)  ->  PolicyState

Reads the P3 facts and the P4 graph of ONE contract (the documents the graph
linked to the schedule by grounded identifiers) and answers only document /
provision state questions: is the loss date inside the printed period, a break
period or an extension window; is each document / endorsement effect already
effective on that date. It never says whether a claim is covered or admissible.

  * uncertainty is preserved: an ambiguous date (day / month order, a two-digit
    year) keeps every reading; a state is decided only when EVERY reading agrees,
    otherwise it is 'unresolved' with DATE_PARSE_AMBIGUOUS
  * no loss date -> 'unresolved' with LOSS_DATE_MISSING (nothing is guessed)
  * an ALLOWED duration ('including 1 months Testing', 'Testing period: 4 weeks')
    is recorded as a phase's allowed duration; its actual dates are never derived
    from it (they come from claim / project evidence later)
  * an effect is operative only when its relation is strong (same contract, one
    named target, modifying wording, an effective date) AND that date is on or
    before the loss; a weak effect stays unresolved whatever the dates
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Set, Tuple

from backend.policy_engine import ontology as O
from backend.policy_engine.grounding import FactSet, NumericFact
from backend.policy_engine.layout import LayoutDocument
from backend.policy_engine.model import DocumentState, EffectState, Lineage, Phase, PolicyState, StateWindow
from backend.policy_engine.reconcile import PolicyGraph, _rx, contract_docs, signals
from backend.policy_engine.roles import best_schedule_candidate

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _dates(dp) -> List[str]:
    """Every day-precision reading of a parsed date (one when it is certain)."""
    if dp is None:
        return []
    if dp.normalized:
        return [dp.normalized] if _ISO.match(dp.normalized) else []
    return sorted({c for c in dp.candidates if _ISO.match(c)})


def _positions(w: StateWindow, loss: str) -> Set[str]:
    """Where the loss date falls against every consistent reading of the window."""
    out: Set[str] = set()
    starts, ends = w.starts or [None], w.ends or [None]
    for s in starts:
        for e in ends:
            if s and e and s > e:
                continue
            if s and loss < s:
                out.add("before")
            elif e and loss > e:
                out.add("after")
            else:
                out.add("inside")
    return out


def _add(ws: List[StateWindow], w: StateWindow) -> None:
    for x in ws:
        if (x.kind, x.document_id, x.starts, x.ends) == (w.kind, w.document_id, w.starts, w.ends):
            x.evidence = sorted(set(x.evidence) | set(w.evidence))
            return
    if w.starts or w.ends:
        ws.append(w)


def _windows(doc: LayoutDocument, fs: FactSet, extension_doc: bool) -> List[StateWindow]:
    out: List[StateWindow] = []
    kinds = {"policy_period": "policy_period", "break_period": "break_period", "extension_period": "extension_period"}
    eff_rx = _rx(signals()["effective_label"])
    for f in fs.facts:
        p = f.period
        if f.kind != "period" or p is None:
            continue
        trig = p.trigger if isinstance(p.trigger, str) else None
        if p.kind == "range" and trig in kinds:
            _add(out, StateWindow(kind=kinds[trig], document_id=doc.doc_id, raw=p.raw, starts=_dates(p.start_date),
                                  ends=_dates(p.end_date), evidence=[f.fact_id]))
        elif p.kind == "start" and eff_rx.search(p.raw or ""):
            _add(out, StateWindow(kind="effective_from", document_id=doc.doc_id, raw=p.raw,
                                  starts=_dates(p.start_date), evidence=[f.fact_id]))
    # labelled date cells ('Cover Valid From : 19-FEB-26' / 'Cover Valid Upto : 31-JAN-27') of an extension
    s_rx, e_rx, x_rx = _rx(signals()["window_start_label"]), _rx(signals()["window_end_label"]), \
        _rx(signals()["extension_label"])
    by_table: Dict[str, List[NumericFact]] = {}
    for f in fs.facts:
        if f.kind == "date" and f.grounding.table_id:
            by_table.setdefault(f.grounding.table_id, []).append(f)
    for tid, fx in by_table.items():
        cap = " ".join([fx[0].grounding.caption or ""] + list(fx[0].grounding.heading_path[-1:]))
        if not (extension_doc or x_rx.search(cap)):
            continue
        lab = lambda f: (f.grounding.left_label or f.grounding.row_label or "")      # noqa: E731
        starts = [f for f in fx if s_rx.search(lab(f)) and not e_rx.search(lab(f))]
        ends = [f for f in fx if e_rx.search(lab(f)) and not s_rx.search(lab(f))]
        if starts and ends:
            a, b = starts[0], ends[0]
            _add(out, StateWindow(kind="extension_period", document_id=doc.doc_id,
                                  raw="%s .. %s" % (a.date.raw, b.date.raw), starts=_dates(a.date),
                                  ends=_dates(b.date), evidence=[a.fact_id, b.fact_id]))
    return out


def _decide(positions: List[Set[str]]) -> Optional[str]:
    """One position when every reading of every window agrees; else None."""
    union = set().union(*positions) if positions else set()
    return union.pop() if len(union) == 1 else None


def policy_state(graph: PolicyGraph, docs: List[LayoutDocument], facts: Dict[str, FactSet],
                 loss_date: Optional[str] = None, base_doc: Optional[str] = None) -> PolicyState:
    if loss_date is not None and not _ISO.match(loss_date):
        raise ValueError("loss_date is an ISO date (YYYY-MM-DD) or None, got %r" % loss_date)
    by_id = {d.doc_id: d for d in docs}
    base = base_doc or best_schedule_candidate(docs) or (docs[0].doc_id if docs else None)
    st = PolicyState(loss_date=loss_date)
    if base is None:
        st.status_at_loss, st.reason_code = "unresolved", "EFFECTIVE_DATE_UNKNOWN"
        return st
    group = contract_docs(graph, base)
    role = {d.doc_id: d for d in graph.documents}
    windows: List[StateWindow] = []
    for d in group:
        ext = (role[d].subrole or "") == "extension_of_policy"
        windows += _windows(by_id[d], facts[d], ext)
    st.windows = windows
    base_periods = [w for w in windows if w.kind == "policy_period" and w.document_id == base] \
        or [w for w in windows if w.kind == "policy_period" and role[w.document_id].role == "schedule"]
    breaks = [w for w in windows if w.kind == "break_period"]
    exts = [w for w in windows if w.kind == "extension_period"]

    # printed state, independent of any loss date
    pairs = {(w.starts[0], w.ends[0]) for w in base_periods if len(w.starts) == 1 and len(w.ends) == 1}
    if len(pairs) == 1:
        st.period = list(next(iter(pairs)))
    elif len(pairs) > 1:
        st.conflicts.append("FACT_CONFLICT: the schedule prints %d different policy periods %s"
                            % (len(pairs), sorted(pairs)))
    st.break_periods = [[w.starts[0], w.ends[0]] for w in breaks if len(w.starts) == 1 and len(w.ends) == 1]
    st.conflicts += ["%s:%s" % (c.reason_code, c.cid) for c in graph.conflicts
                     if any(_doc_of(x, graph) in group for x in c.fact_ids)]
    st.lineage = _lineage(graph, base)
    trig: List = []
    phases: List[Phase] = []
    seen: Set[Tuple[str, str]] = set()
    for d in group:
        for f in facts[d].facts:
            p = f.period
            if f.kind != "period" or p is None or p.trigger is None:
                continue
            if p.trigger not in trig:
                trig.append(p.trigger)
            if p.kind == "duration" and p.duration_value is not None:
                allowed = "%g %s" % (p.duration_value, p.duration_unit)
                key = (str(getattr(p.trigger, "value", p.trigger)).lower(), allowed.lower())
                if key not in seen:
                    seen.add(key)
                    # ALLOWED duration only: actual_from / actual_to stay empty (plan 8.12)
                    phases.append(Phase(name=p.trigger, allowed_duration=allowed))
    st.temporal_triggers, st.phases = trig, phases

    # state at the loss date
    if loss_date is None:
        st.status_at_loss, st.reason_code, st.missing_facts = "unresolved", "LOSS_DATE_MISSING", ["loss_date"]
    else:
        st.status_at_loss, st.reason_code = _status(loss_date, base_periods, breaks, exts)
    st.documents = [_doc_state(d, windows, loss_date) for d in group]
    st.effects = _effect_states(graph, group, loss_date)
    st.validate("PolicyState")
    return st


def _status(loss: str, periods: List[StateWindow], breaks: List[StateWindow],
            exts: List[StateWindow]) -> Tuple[str, Optional[str]]:
    bp = [_positions(w, loss) for w in breaks]
    if any(p == {"inside"} for p in bp):
        return "in_break", None
    if any("inside" in p for p in bp):
        return "unresolved", "DATE_PARSE_AMBIGUOUS"
    if not periods:
        return "unresolved", "EFFECTIVE_DATE_UNKNOWN"
    where = _decide([_positions(w, loss) for w in periods])
    if where is None:
        many = len({(tuple(w.starts), tuple(w.ends)) for w in periods}) > 1
        return "unresolved", "FACT_CONFLICT" if many else "DATE_PARSE_AMBIGUOUS"
    if where == "inside":
        return "in_period", None
    if where == "before":
        return "before_inception", None
    ep = [_positions(w, loss) for w in exts]
    if any(p == {"inside"} for p in ep):
        return "in_extension", None
    if any("inside" in p for p in ep):
        return "unresolved", "DATE_PARSE_AMBIGUOUS"
    return "after_expiry", None


def _doc_state(doc_id: str, windows: List[StateWindow], loss: Optional[str]) -> DocumentState:
    own = [w for w in windows if w.document_id == doc_id and w.kind in ("policy_period", "effective_from",
                                                                        "extension_period")]
    if not own:
        return DocumentState(document_id=doc_id, state="effective_date_unknown", reason_code="EFFECTIVE_DATE_UNKNOWN")
    if loss is None:
        return DocumentState(document_id=doc_id, state="unresolved", reason_code="LOSS_DATE_MISSING")
    where = _decide([_positions(w, loss) for w in own])
    if where is None:
        return DocumentState(document_id=doc_id, state="unresolved", reason_code="DATE_PARSE_AMBIGUOUS")
    bounded = all(w.ends for w in own)
    if where == "before":
        return DocumentState(document_id=doc_id, state="effective_after_loss")
    if where == "after":
        return DocumentState(document_id=doc_id, state="ended_before_loss")
    return DocumentState(document_id=doc_id, state="covers_loss_date" if bounded else "effective_before_loss")


def _effect_states(graph: PolicyGraph, group: List[str], loss: Optional[str]) -> List[EffectState]:
    types = set(O.values("effect_relation_types")) | {"clarifies"}
    out: List[EffectState] = []
    for r in graph.relations:
        if r.type not in types or not ({_doc_of(r.source, graph), _doc_of(r.target, graph)} & set(group)):
            continue
        if r.strength != "strong":
            out.append(EffectState(relation_id=r.rid, state="unresolved", reason_code=r.reason_code or "EFFECT_UNPROVEN"))
            continue
        if loss is None:
            out.append(EffectState(relation_id=r.rid, state="unresolved", reason_code="LOSS_DATE_MISSING"))
            continue
        cands = [c for c in (r.detail or {}).get("effective_candidates") or [] if _ISO.match(c)]
        if not cands:
            out.append(EffectState(relation_id=r.rid, state="unresolved", reason_code="EFFECTIVE_DATE_UNKNOWN"))
        elif all(c <= loss for c in cands):
            out.append(EffectState(relation_id=r.rid, state="operative"))
        elif all(c > loss for c in cands):
            out.append(EffectState(relation_id=r.rid, state="not_yet_effective", reason_code="EFFECT_NOT_YET_EFFECTIVE"))
        else:
            out.append(EffectState(relation_id=r.rid, state="unresolved", reason_code="DATE_PARSE_AMBIGUOUS"))
    return out


def _doc_of(x: str, graph: PolicyGraph) -> Optional[str]:
    """The document an id belongs to: 'doc#n' (fact), 'doc@..' (node), 'doc:..' or an identifier id."""
    if x.startswith("doc:"):
        return x[4:]
    for sep in ("#", "@"):
        if sep in x:
            return x.rsplit(sep, 1)[0] if sep == "#" else x.split(sep, 1)[0]
    return next((i.document_id for i in graph.identifiers if i.ident_id == x), None)


def _lineage(graph: PolicyGraph, base: str) -> Lineage:
    vals: Dict[str, Set[str]] = {}
    raw: Dict[str, str] = {}
    for i in graph.identifiers:
        if i.document_id == base:
            vals.setdefault(i.kind, set()).add(i.normalized)
            raw.setdefault(i.kind, i.raw)
    one = lambda k: raw[k] if len(vals.get(k, ())) == 1 else None      # noqa: E731
    return Lineage(policy_no=one("policy_no"), base=one("base_policy_no"), extended_from=one("extended_from"),
                   renewal_of=one("renewal_of"))
