"""Policy Intelligence Engine — S10: the v1 -> model converter and the report adapter (P7).

The converter, the claim model and the projection are deterministic, offline and make ZERO provider
calls; apply_v2 additionally runs the P9 mapping through an INJECTED call (policy_mapping), which
makes no call when a valid mapping for the same inputs is already persisted. Three jobs:

  convert_v1(repo, pages, loss_date)
      The LEGACY v1 structured policy extraction (doc_repo `policy_structure` + the flat
      policy fields a v1 reader returned) -> PolicyModel. v1 is an INPUT, never truth:
      every v1 figure is re-located on the deterministic S0 - S6 reading of the SAME page
      text (P2 layout, P3 facts, P4 graph, policy state). A figure the page prints is a
      grounded value; one it does not print is QUARANTINED (kept, never selectable). v1's
      own classification (the list it filed a row in, its value_kind) is the value's
      `llm_classification`; a strong P4 component relation re-classifies an addend as
      si_component (plan S5). A v1 relevance verdict is never read. Unknown stays
      unknown: no insuring wording, stage scope, currency or effect is invented.

  claim_from_repo(repo, api_record)
      Claim-side reader field sets + the website API claim record -> ClaimModel (P5).

  to_report_fields(conv, derivation, claim, department, prov)
      PolicyModel x ClaimModel x Derivation -> the EXISTING report field contract.
      PROJECTION ONLY: which value is operative, which limit is engaged, which excess
      applies, what an add-on / exclusion / warranty state is — all P6's. The adapter
      decides only what is PRINTABLE (the confidence gate, plan 17 Q9: HIGH prints, MEDIUM
      is a confirmable candidate, LOW / UNKNOWN never print) and how it is worded. The
      whole derivation travels as surveyor-only `_policy_derivation`.

apply_v2(...) wires them for repo_fill under POLICY_ENGINE=v2. Nothing here imports a
provider, OCR, embedding or network module.
"""
from __future__ import annotations

import functools
import io
import json
import os
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from backend.policy_engine import grounding as G
from backend.policy_engine import layout as LY
from backend.policy_engine import model as M
from backend.policy_engine import numbers as N
from backend.policy_engine import ontology as O
from backend.policy_engine import reconcile as RC
from backend.policy_engine import state as ST

DATA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data",
                         "policy_v1_conversion.json")
POLICY_DOC_TYPES = ("POLICY", "ENDORSEMENT")
ENGINE_SOURCE = "repo:policy_engine_v2"


class ConversionError(ValueError):
    """The v1 extraction could not be turned into a valid PolicyModel (observable, never swallowed)."""


@functools.lru_cache(maxsize=1)
def conversion_data() -> dict:
    with io.open(DATA_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def _cd(key: str) -> dict:
    return {k: v for k, v in conversion_data()[key].items() if k != "_doc"}


def _ws(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip()


def _nt(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _ws(s).lower().replace("&", " and ")).strip()


def _phrase(text: str, phrase: str) -> bool:
    p = _nt(phrase)
    return bool(p) and re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(p), _nt(text)) is not None


def _amount(normalized: Optional[str]) -> Optional[float]:
    return float(Decimal(normalized)) if normalized is not None else None


# ═════════════════════════════════════════════════════════════════════════════
# Stored page text (offline: the OCR engine's content-keyed cache, then pdfplumber)
# ═════════════════════════════════════════════════════════════════════════════
def recorded_excess_candidates(source_file: str, pages: List[dict]) -> List[dict]:
    """Documentary excess inventory; no applicability or deductible selection."""
    from backend.policy_engine.excess import extract_candidates
    return extract_candidates(source_file, pages)


def stored_pages(upload_dir: str, doc_names: List[str],
                 fallback: Optional[Dict[str, List[dict]]] = None) -> Dict[str, List[dict]]:
    """{document: [{page_no, text, method}]} read from what is ALREADY on disk: the OCR
    engine's content-keyed cache (the very text the pipeline read), else pdfplumber on a
    PDF with no cache entry, else `fallback` (the prefetch's own page list). Never runs
    OCR and never calls a provider — a document with none of these has no pages."""
    from backend.ocr.engine import _load_cache, _plumber_all_pages      # local reads only
    out: Dict[str, List[dict]] = {}
    for name in doc_names:
        fp = os.path.join(upload_dir, name)
        pages: List[dict] = []
        if os.path.isfile(fp):
            cached = _load_cache(fp) or {}
            pages = [{"page_no": int(pg.get("page") or i + 1), "text": pg.get("text") or "",
                      "method": str(pg.get("method") or "")}
                     for i, pg in enumerate(cached.get("pages") or []) if isinstance(pg, dict)]
            if not pages and fp.lower().endswith(".pdf") and not (fallback or {}).get(name):
                st = os.stat(fp)
                pages = [{"page_no": i + 1, "text": t or "", "method": "plumber"}
                         for i, t in enumerate(_plumber_all_pages(os.path.abspath(fp), st.st_size, st.st_mtime))]
        if not any(p["text"].strip() for p in pages):
            pages = list((fallback or {}).get(name) or [])
        if any((p.get("text") or "").strip() for p in pages):
            out[name] = pages
    return out


# ═════════════════════════════════════════════════════════════════════════════
# The v1 -> model converter
# ═════════════════════════════════════════════════════════════════════════════
class Conversion:
    """The converter's result: the model plus everything it could not establish."""

    def __init__(self):
        self.policy: Optional[M.PolicyModel] = None
        self.graph: Optional[RC.PolicyGraph] = None
        self.rows: Dict[str, Dict[str, Any]] = {}          # model id -> the v1 row it came from
        self.limitations: List[str] = []                   # what v1 never extracted (named, never filled)
        self.stats: Dict[str, Any] = {"rows": 0, "values": 0, "provisions": 0, "quarantined": 0,
                                      "grounding": {}, "documents": {}}
        self.type_of_policy: Optional[M.Fact] = None       # the schedule's own policy-type wording, grounded
        self.source = "v1_conversion"                      # or "p8_native" (extract.build_conversion)

    def summary(self) -> Dict[str, Any]:
        return {"stats": self.stats, "limitations": self.limitations}


class _Doc:
    def __init__(self, name: str, v1: dict, layout: Optional[LY.LayoutDocument]):
        self.name, self.v1, self.layout = name, v1, layout
        self.role = (layout.role.role if layout is not None and layout.role else "unknown")
        self.subrole = layout.role.subrole if layout is not None and layout.role else None
        self.source = G.ROLE_SOURCE.get(self.role, "unknown") if layout is not None else "unknown"
        self.ix = G._index(layout) if layout is not None else None


class _Converter:
    def __init__(self, repo: dict, pages: Dict[str, List[dict]], loss_date: Optional[str]):
        self.repo, self.pages, self.loss_date = repo or {}, pages or {}, loss_date
        self.out = Conversion()
        self.docs: List[_Doc] = []
        self.sections: Dict[str, M.Section] = {}
        self.sec_key: Dict[str, str] = {}
        self.values: List[M.Value] = []
        self.provisions: List[M.Provision] = []
        self.subjects: List[M.SubjectItem] = []
        self.quarantine: List[M.QuarantineEntry] = []
        self.fact_vid: Dict[str, str] = {}
        self.n = {"v": 0, "x": 0, "i": 0}
        self.sec_rows: Dict[str, List[Tuple[str, Optional[M.Value]]]] = {}    # sid -> (v1 state, value | quarantined)

    # ── ids / bookkeeping ────────────────────────────────────────────────────
    def _id(self, k: str) -> str:
        self.n[k] += 1
        return "%s%d" % (k, self.n[k])

    def _row(self, mid: str, doc: _Doc, lst: str, idx: int, row: Any) -> None:
        self.out.rows[mid] = {"list": lst, "index": idx, "source_file": doc.name,
                              "row": dict(row) if isinstance(row, dict) else {"value": row}}

    def _grounding(self, doc: _Doc, status: str) -> None:
        g = self.out.stats["grounding"]
        g[status] = g.get(status, 0) + 1

    def _quarantine(self, doc: _Doc, lst: str, idx: int, row: Any, code: str, why: str,
                    proposed: Any = None, page: Optional[int] = None) -> None:
        rec = {"list": lst, "index": idx, "source_file": doc.name,
               "row": dict(row) if isinstance(row, dict) else {"value": row}}
        self.quarantine.append(M.QuarantineEntry(
            record=rec, why=why, reason_code=code, proposed=proposed,
            evidence=M.Evidence(document_id=doc.name, page=page) if page else None))
        self.out.stats["quarantined"] += 1
        self._grounding(doc, "ungrounded")

    def _origin(self, doc: _Doc, page: Optional[int], status: Optional[str], cell: Optional[str] = None,
                quote: Optional[str] = None) -> M.Origin:
        return M.Origin(source_type=doc.source, document_id=doc.name, document_role=doc.role, page=page,
                        cell=cell, quote=quote, grounding=status)

    @staticmethod
    def _v1(lst: str, doc: _Doc, idx: int, *more: str) -> M.DerivationInfo:
        """v1 classified this record (the list it filed it in / its value_kind)."""
        return M.DerivationInfo(method="llm_classification", inputs=["v1:%s:%s[%d]" % (doc.name, lst, idx)] + list(more),
                                confidence="medium", reason_codes=[], notes=["classified by the v1 policy read"])

    # ── grounding against the page text ──────────────────────────────────────
    def locate_figure(self, doc: _Doc, want: str, label: str) -> Tuple[Optional[G.NumericFact], str, str]:
        """The ONE printed element carrying figure `want` for the v1 row labelled `label`."""
        occ = [f for f in doc.ix.by_num.get(want, []) if not f.quarantined]
        if not occ:
            return None, "UNGROUNDED_VALUE", "the figure %s is printed nowhere in %s" % (want, doc.name)
        lt = G._tokens(label)

        def ctx(f: G.NumericFact) -> set:
            g = f.grounding
            return G._tokens(" ".join(list(g.headers) + [g.row_label or "", g.left_label or "", g.caption or "",
                                                         g.raw_context or ""]))

        if len(occ) > 1 and lt:
            full = [f for f in occ if lt <= ctx(f)]
            if full:
                occ = full
            else:
                best = max(len(lt & ctx(f)) for f in occ)
                occ = [f for f in occ if best and len(lt & ctx(f)) == best] or occ
        # a pdfplumber page carries each table twice (the flowing text AND the grid, P2 DUPLICATE_REPRESENTATION):
        # the table is authoritative for values (plan S0), so a figure a cell prints is read from the cell
        cells = [f for f in occ if f.grounding.cell_id]
        occ = cells or occ
        elems = sorted({f.grounding.cell_id or f.grounding.block_id or "" for f in occ})
        if len(elems) > 1:
            return None, "GROUNDING_CELL_MISMATCH", ("the figure %s is printed at %d places in %s %s; the v1 label "
                                                     "does not identify one" % (want, len(elems), doc.name, elems[:4]))
        return occ[0], "", ""

    def locate_text(self, doc: _Doc, text: str) -> Tuple[Optional[str], Optional[int]]:
        """(grounding status, page) of a verbatim v1 text, or (None, None) when the page text does not print it."""
        q = G.compact(text)
        if not q or doc.ix is None:
            return None, None
        for n in sorted(doc.ix.page_compact):
            if q in doc.ix.page_compact[n]:
                return ("verified" if text in doc.ix.page_raw[n] else "fuzzy"), n
        return None, None

    def facts_in(self, doc: _Doc, page: int, text: str) -> List[G.NumericFact]:
        q = G.compact(text)
        return [f for f in doc.ix.fs.facts if f.grounding.page == page and not f.quarantined
                and G.compact(f.grounding.raw_quote or "") and G.compact(f.grounding.raw_quote or "") in q]

    # ── sections ─────────────────────────────────────────────────────────────
    def section(self, doc: _Doc, title: Any) -> Optional[str]:
        t = _ws(title)
        key = _nt(t)
        if not key:
            return None
        if key in self.sec_key:
            return self.sec_key[key]
        sid = "S%d" % (len(self.sections) + 1)
        interest = "other"
        for it, phrases in _cd("section_interest_signals").items():
            if any(_phrase(t, p) for p in phrases):
                interest = it
                break
        status, page = self.locate_text(doc, t) if doc.ix is not None else (None, None)
        self.sections[sid] = M.Section(sid=sid, title=t, family=O.term("section_family", t), interest=interest,
                                       insuring_status="unknown", heading_present=status is not None)
        self.sec_key[key] = sid
        return sid

    # ── values ───────────────────────────────────────────────────────────────
    def figure_value(self, doc: _Doc, lst: str, idx: int, row: dict, label: str, raw: str, concept: str,
                     sid: Optional[str], **extra) -> Optional[M.Value]:
        """A v1 figure -> a grounded Value, or a quarantine entry (never both, never neither)."""
        state, nums, _ref = N.parse_value(raw)
        figs = [n for n in nums if n.kind in ("amount", "number") and n.normalized is not None]
        pct = [n for n in nums if n.kind == "percentage"]
        if doc.ix is None:
            self._quarantine(doc, lst, idx, row, "UNGROUNDED_VALUE", "no page text of %s to verify against" % doc.name, raw)
            return None
        if concept in O.values("policy_side_concepts") and doc.source not in O.values("policy_sources"):
            code = "POLICY_SOURCE_UNCONFIRMED" if doc.source == "unknown" else "CLAIM_VALUE_NOT_POLICY"
            self._quarantine(doc, lst, idx, row, code, "%s proposed from %s, whose role is %s — never a policy value"
                             % (concept, doc.name, doc.role), raw)
            return None
        vid = self._id("v")
        base = dict(vid=vid, label=label, raw=raw or None, value_concept=concept, sid=sid,
                    derivation=self._v1(lst, doc, idx), **extra)
        if state == "figure" and len(figs) == 1 and not pct:
            f, code, why = self.locate_figure(doc, figs[0].normalized, label)
            if f is None:
                self.n["v"] -= 1
                self._quarantine(doc, lst, idx, row, code, why, raw)
                return None
            g = f.grounding
            bad, sig = G.concept_disagrees(concept, " ".join(list(g.headers) + [g.row_label or "", g.left_label or "",
                                                                                 g.caption or ""]))
            if bad:
                self.n["v"] -= 1
                self._quarantine(doc, lst, idx, row, "VALUE_CONCEPT_DISAGREEMENT",
                                 "v1 filed it as %s; the printed context reads as %s" % (concept, sorted(sig)), raw, g.page)
                return None
            v = M.Value(amount=_amount(f.number.normalized), value_state="figure", limit_type="monetary",
                        currency=f.currency or M.Currency.unknown(),
                        origin=self._origin(doc, g.page, g.status, g.cell_id, g.raw_quote), **base)
            self.fact_vid.setdefault(f.fact_id, vid)
            self._grounding(doc, g.status)
        else:
            # not ONE plain figure (blank / zero / NIL / wording / percentage / formula): the row's own
            # printed text is what is verified; its amount is never computed here
            status, page = self.locate_text(doc, "%s %s" % (label, raw) if raw else label)
            if status is None:
                status, page = self.locate_text(doc, raw) if raw else (None, None)
            if status is None and state != "blank":
                self.n["v"] -= 1
                self._quarantine(doc, lst, idx, row, "UNGROUNDED_VALUE",
                                 "%r is not printed in %s" % (raw or label, doc.name), raw)
                return None
            if status is None:
                status, page = self.locate_text(doc, label)
            limit_type = "percentage" if pct else "monetary" if figs else "wording"
            amt = _amount(figs[0].normalized) if state == "declared_zero" and figs else None
            v = M.Value(amount=amt, value_state=state, limit_type=limit_type, currency=M.Currency.unknown(),
                        percentage=float(pct[0].normalized) if len(pct) == 1 and pct[0].normalized else None,
                        origin=self._origin(doc, page, status or "ungrounded"), **base)
            self._grounding(doc, status or "ungrounded")
        self.values.append(v)
        self._row(vid, doc, lst, idx, row)
        return v

    def text_value(self, doc: _Doc, lst: str, idx: int, row: dict, label: str, text: str, concept: str,
                   sid: Optional[str]) -> Optional[M.Value]:
        """A v1 clause-shaped value (an excess / deductible wording): the verbatim text is grounded; its
        figures and currency are those the page prints inside it (P3 facts), never v1's reading."""
        if doc.ix is None:
            self._quarantine(doc, lst, idx, row, "UNGROUNDED_VALUE", "no page text of %s to verify against" % doc.name, text)
            return None
        if concept in O.values("policy_side_concepts") and doc.source not in O.values("policy_sources"):
            self._quarantine(doc, lst, idx, row, "POLICY_SOURCE_UNCONFIRMED" if doc.source == "unknown"
                             else "CLAIM_VALUE_NOT_POLICY", "%s from %s (%s)" % (concept, doc.name, doc.role), text)
            return None
        status, page = self.locate_text(doc, text)
        if status is None:
            self._quarantine(doc, lst, idx, row, "UNGROUNDED_VALUE", "%r is not printed in %s" % (text[:80], doc.name), text)
            return None
        inside = self.facts_in(doc, page, text)
        codes = {f.currency.code for f in inside if f.currency is not None and f.currency.status == "explicit"}
        cur = M.Currency.unknown()
        if len(codes) == 1:
            src = next(f for f in inside if f.currency is not None and f.currency.status == "explicit")
            cur = M.Currency.from_dict(src.currency.to_dict())
        state, nums, _ref = N.parse_value(text)
        pct = [x for x in nums if x.kind == "percentage"]
        figs = [x for x in nums if x.kind in ("amount", "number") and x.normalized is not None]
        vid = self._id("v")
        v = M.Value(vid=vid, label=label, raw=text, amount=None, currency=cur, value_concept=concept,
                    value_state=state if state != "figure" or len(figs) != 1 else "figure",
                    limit_type="percentage" if pct else "monetary" if figs else "wording", sid=sid,
                    origin=self._origin(doc, page, status, quote=text), derivation=self._v1(lst, doc, idx))
        for f in inside:
            self.fact_vid.setdefault(f.fact_id, vid)
        self.values.append(v)
        self._row(vid, doc, lst, idx, row)
        self._grounding(doc, status)
        return v

    def provision(self, doc: _Doc, lst: str, idx: int, row: dict, title: str, ptype: str,
                  sid: Optional[str] = None, wording: Optional[str] = None, code: Optional[str] = None) -> M.Provision:
        """A v1 provision. v1 returned ONE string per item (a name, sometimes the whole wording); it becomes
        wording only where the page prints it verbatim — otherwise the wording is not in the model."""
        status, page = self.locate_text(doc, wording or title) if doc.ix is not None else (None, None)
        text = wording or title
        pid = self._id("x")
        p = M.Provision(pid=pid, title=_ws(title)[:300], provision_type=ptype, wording_status="present",
                        origin=self._origin(doc, page, status or "ungrounded", quote=text if status else None),
                        code=_ws(code) or None, sid=sid,
                        wording=text if status and (wording or len(_ws(title).split()) >= 8) else None)
        self.provisions.append(p)
        self._row(pid, doc, lst, idx, row)
        self._grounding(doc, status or "ungrounded")
        self.out.stats["provisions"] += 1
        return p

    def fact(self, doc: _Doc, value: Any) -> Optional[M.Fact]:
        v = _ws(value)
        if not v or doc.ix is None:
            return None
        first = str(value).strip().split("\n")[0]
        status, page = self.locate_text(doc, first)
        return M.Fact(value=str(value).strip(), origin=self._origin(doc, page, status or "ungrounded",
                                                                     quote=first if status else None))

    # ── one document ─────────────────────────────────────────────────────────
    def read_doc(self, doc: _Doc) -> None:
        f = doc.v1.get("fields") or {}
        ps = f.get("policy_structure")
        st = self.out.stats["documents"].setdefault(doc.name, {"role": doc.role, "pages": len(self.pages.get(doc.name) or [])})
        if doc.layout is None:
            self.out.limitations.append("NO_PAGE_TEXT: %s — no stored page text; none of its v1 rows can be verified"
                                        % doc.name)
        if not isinstance(ps, dict) or not ps:
            why = _ws(doc.v1.get("ps_skipped")) or "no structured policy read stored"
            self.out.limitations.append("NO_V1_STRUCTURE: %s — %s; its sums insured, excess and provisions are not in "
                                        "the model" % (doc.name, why))
            st["structure"] = False
            return
        st["structure"] = True
        if ps.get("_incomplete_windows"):
            self.out.limitations.append("V1_INCOMPLETE_WINDOWS: %s pages %s were never structured by v1"
                                        % (doc.name, ps.get("_incomplete_windows")))
            # the model carries the hole (the projection fails closed on it — a missing window can hold the
            # figure / endorsement / provision that changes a result)
            self.incomplete.append("%s:v1_window_%s" % (doc.name, ",".join(str(x) for x in ps["_incomplete_windows"])
                                                       if isinstance(ps["_incomplete_windows"], list)
                                                       else ps["_incomplete_windows"]))
        fire = "facts" in ps or "property_definitions" in ps or "section_terms" in ps or "insured_items" in ps
        vk_concept = _cd("si_value_kind_concept")
        vk_basis = _cd("si_value_kind_coverage_basis")
        for i, r in enumerate(ps.get("sum_insured_rows") or []):
            if not isinstance(r, dict):
                continue
            self.out.stats["rows"] += 1
            desc, raw = _ws(r.get("description")), _ws(r.get("amount"))
            sid = self.section(doc, r.get("section")) if _ws(r.get("section")) else None
            try:
                level = int(r.get("level")) if str(r.get("level", "")).strip() != "" else 1
            except (TypeError, ValueError):
                level = 1
            if not desc:
                continue
            if N.value_state(raw) == "blank":
                # a row printed with no figure is STRUCTURE (a section / sub-item heading), never a value;
                # a level-0 row with no section of its own IS its section. Kept in the row map.
                if level <= 0 and not sid:
                    sid = self.section(doc, desc)
                self._row("h:%s:%d" % (doc.name, i), doc, "sum_insured_rows", i, dict(r, _structure=True, _sid=sid))
                continue
            vk = _ws(r.get("value_kind")) or "main_si"
            concept = vk_concept.get(vk, "unknown")
            basis = vk_basis.get(vk)
            v = self.figure_value(doc, "sum_insured_rows", i, r, desc, raw, concept, sid,
                                  coverage_basis=O.term("coverage_basis", basis) if basis else None)
            if sid and concept == "policy_si":
                self.sec_rows.setdefault(sid, []).append((N.value_state(raw), v))
        for i, r in enumerate(ps.get("excess") or []):
            if not isinstance(r, dict) or not _ws(r.get("text")):
                continue
            self.out.stats["rows"] += 1
            sid = self.section(doc, r.get("section")) if _ws(r.get("section")) else None
            self.text_value(doc, "excess", i, r, _ws(r.get("claim_type")) or "Excess", _ws(r.get("text")), "deductible", sid)
        ptypes = _cd("list_provision_type")
        for lst in ("clauses", "warranties", "conditions", "exclusions", "addon_covers"):
            for i, r in enumerate(ps.get(lst) or []):
                if not isinstance(r, dict) or not _ws(r.get("name")) or _ws(r.get("kind")).lower() == "heading":
                    continue
                self.out.stats["rows"] += 1
                pr = self.provision(doc, lst, i, r, _ws(r.get("name")), ptypes[lst], code=r.get("code"))
                lim = _ws(r.get("limit"))
                if lim:
                    concept = "addon_limit" if lst == "addon_covers" else "sublimit"
                    v = self.figure_value(doc, lst, i, r, _ws(r.get("name")), lim, concept, None)
                    if v is not None:
                        pr.limit_vid = v.vid
        for i, (label, raw) in enumerate(sorted((ps.get("coverage_status") or {}).items())):
            self.out.stats["rows"] += 1
            status, page = self.locate_text(doc, label) if doc.ix is not None else (None, None)
            if status is None:
                self._quarantine(doc, "coverage_status", i, {label: raw}, "UNGROUNDED_VALUE",
                                 "cover indicator %r is not printed in %s" % (label, doc.name), raw)
                continue
            vid = self._id("v")
            self.values.append(M.Value(vid=vid, label=_ws(label), raw=_ws(raw), amount=None, currency=M.Currency.unknown(),
                                       value_concept="cover_indicator", value_state=N.value_state(_ws(raw)),
                                       limit_type="wording", origin=self._origin(doc, page, status),
                                       derivation=self._v1("coverage_status", doc, i)))
            self._row(vid, doc, "coverage_status", i, {label: raw})
            self._grounding(doc, status)
        for i, (k, raw) in enumerate(sorted((ps.get("premium") or {}).items())):
            if _ws(raw):
                self.out.stats["rows"] += 1
                self.figure_value(doc, "premium", i, {k: raw}, "Premium (%s)" % k, _ws(raw), "premium_tax", None)
        shares = []
        for i, r in enumerate(ps.get("co_insurance") or []):
            if isinstance(r, dict) and _ws(r.get("insurer")):
                pc = [n for n in N.parse_value(_ws(r.get("share")))[1] if n.normalized is not None]
                status, page = self.locate_text(doc, _ws(r.get("insurer")))
                shares.append(M.CoInsuranceShare(insurer=_ws(r.get("insurer")), role=_ws(r.get("role")) or None,
                                                 share_pct=float(pc[0].normalized) if len(pc) == 1 else None,
                                                 origin=self._origin(doc, page, status or "ungrounded")))
        if shares:
            self.co_insurance = (self.co_insurance or []) + shares
        if fire:
            self.read_fire(doc, ps)

    def read_fire(self, doc: _Doc, ps: dict) -> None:
        for i, r in enumerate(ps.get("property_definitions") or []):
            if isinstance(r, dict) and _ws(r.get("name")) and _ws(r.get("definition")):
                self.out.stats["rows"] += 1
                self.provision(doc, "property_definitions", i, r, _ws(r.get("name")), "definition",
                               wording=_ws(r.get("definition")))
        tp = _cd("fire_term_provision_type")
        for i, r in enumerate(ps.get("section_terms") or []):
            if not isinstance(r, dict) or not _ws(r.get("text")):
                continue
            self.out.stats["rows"] += 1
            sid = self.section(doc, r.get("section")) if _ws(r.get("section")) else None
            pr = self.provision(doc, "section_terms", i, r, _ws(r.get("text"))[:120],
                                tp.get(_ws(r.get("kind")), "other"), sid=sid, wording=_ws(r.get("text")))
            if _ws(r.get("limit")):
                v = self.figure_value(doc, "section_terms", i, r, _ws(r.get("text"))[:120], _ws(r.get("limit")),
                                      "sublimit", sid)
                if v is not None:
                    pr.limit_vid = v.vid
        for i, r in enumerate(ps.get("insured_items") or []):
            if not isinstance(r, dict) or not (_ws(r.get("description")) or _ws(r.get("identifier"))):
                continue
            self.out.stats["rows"] += 1
            ident, desc = _ws(r.get("identifier")), _ws(r.get("description")) or _ws(r.get("identifier"))
            v = None
            if _ws(r.get("amount")):
                v = self.figure_value(doc, "insured_items", i, r, desc, _ws(r.get("amount")), "policy_si", None,
                                      item_id=ident or None)
            status, page = self.locate_text(doc, ident or desc)
            sj = M.SubjectItem(subj_id=self._id("i"), subject_matter=O.term("subject_matter", desc),
                               origin=self._origin(doc, page, status or "ungrounded"),
                               identifiers=M.Identifiers(make=_ws(r.get("make")) or None,
                                                         aliases=[ident] if ident else []),
                               value_vid=v.vid if v is not None else None)
            self.subjects.append(sj)
            self._row(sj.subj_id, doc, "insured_items", i, r)

    # ── the case ─────────────────────────────────────────────────────────────
    def run(self) -> Conversion:
        self.co_insurance: Optional[List[M.CoInsuranceShare]] = None
        self.incomplete: List[str] = []
        dt = self.repo.get("doc_types") or {}
        names = sorted(n for n, t in dt.items() if str(t).upper() in POLICY_DOC_TYPES)
        for name in names:
            pg = self.pages.get(name)
            lay = LY.parse_document(name, pg) if pg else None
            self.docs.append(_Doc(name, (self.repo.get("documents") or {}).get(name) or {}, lay))
        # the schedule first: the policy core speaks for the document read AS the schedule
        self.docs.sort(key=lambda d: (d.role != "schedule", d.role not in ("endorsement", "annexure"), d.name))
        for d in self.docs:
            self.read_doc(d)
        self._statuses()
        self._reclassify_and_link()
        core = self._core()
        fams = [pf for pf in O.values("program_family") if self.out.type_of_policy is not None
                and _phrase(self.out.type_of_policy.value, pf.replace("_", " "))]
        program = O.term("program_family", fams[0]) if len(fams) == 1 else O.term(
            "program_family", _ws(self.out.type_of_policy.value) if self.out.type_of_policy else "unknown")
        known_int = any(s.interest != "other" for s in self.sections.values())
        level = "known_family" if O.is_known(program) else "unknown_family_known_interest" if known_int else "fully_unknown"
        docs = [M.PolicyDocument(doc=d.name, role=d.role, page_count=len(self.pages.get(d.name) or []) or None,
                                 subrole=O.term("document_subrole", d.subrole) if d.subrole else None) for d in self.docs]
        state = self._state()
        pm = M.PolicyModel(program_family=program, recognition_level=level, documents=docs,
                           sections=list(self.sections.values()), values=self.values, provisions=self.provisions,
                           subjects=self.subjects, relations=self.relations, references=self.references,
                           state=state, core=core, quarantine=self.quarantine, incomplete_units=list(self.incomplete))
        try:
            self.out.policy = M.PolicyModel.from_dict(json.loads(json.dumps(pm.to_dict())))
        except (M.ModelError, O.OntologyError) as e:
            raise ConversionError("the converted policy model is invalid: %s" % e)
        self.out.stats["values"] = len(self.values)
        self.out.limitations += [
            "V1_NO_INSURING_WORDING: v1 extracted no insuring clause / cover wording; coverage for a peril is "
            "established only where a cover indicator or a verbatim provision states it",
            "V1_NO_SCOPES: v1 extracted no stated peril / stage / location scope for any section, value or provision",
        ] if not any(p.provision_type in ("insuring_clause", "cover_wording") for p in self.provisions) else []
        return self.out

    def _statuses(self) -> None:
        """A section's insuring status from what its OWN v1 sum-insured rows print (plan 8.4), every row
        counted — a row the page does not verify included: a verified declared positive sum insured is
        granted; zero / 'Not Covered' / 'Not Applicable' only when EVERY row of the section says so and the
        page verifies it. A heading alone, or rows that cannot be verified, leave it unknown."""
        for sid, sec in self.sections.items():
            rows = self.sec_rows.get(sid) or []
            ok = [v for _st, v in rows if v is not None and v.origin.grounding in ("verified", "fuzzy")]
            pos = [v for v in ok if v.value_state == "figure" and (v.amount or 0) > 0]
            states = {st for st, _v in rows if st != "blank"}
            if pos:
                sec.insuring_status, sec.status_origin = "granted", pos[0].origin
                continue
            if not ok or any(v is None for st, v in rows if st != "blank") or len(states) != 1:
                continue
            st = next(iter(states))
            status = {"declared_zero": "zero_si", "not_covered": "not_granted", "not_selected": "optional_not_selected",
                      "na": "not_applicable_to_policy"}.get(st)
            if status:
                sec.insuring_status, sec.status_origin = status, next(v for v in ok if v.value_state == st).origin

    def _reclassify_and_link(self) -> None:
        """P4 over the policy documents: its relations / references are carried onto the values they
        connect; a STRONG component_of can make the addend an si_component only when its grounded target
        is an established policy-SI total (plan S5). A relation whose ends v1 never read is left out (named,
        never guessed)."""
        self.relations: List[M.Relation] = []
        self.references: List[M.Reference] = []
        lay = [d.layout for d in self.docs if d.layout is not None and d.role in
               ("schedule", "endorsement", "annexure", "wording", "declaration", "policy_candidate")]
        self.layouts = lay
        if not lay:
            return
        facts = {d.doc_id: G._index(d).fs for d in lay}
        g = RC.reconcile(lay, facts)
        self.out.graph, self.facts = g, facts
        vals = {v.vid: v for v in self.values}
        unread = 0
        for r in g.relations:
            s, t = self.fact_vid.get(r.source), self.fact_vid.get(r.target)
            if not s or not t or s == t:
                unread += s != t
                continue
            rel = M.Relation.from_dict(r.to_dict())
            rel.source, rel.target = s, t
            self.relations.append(rel)
            if G.may_refine_to_si_component(r, vals[s], vals[t]):
                vals[s].value_concept = "si_component"
                vals[s].derivation = M.DerivationInfo(method="rule", inputs=[r.rid or r.source, r.target],
                                                      relation_ids=[r.rid] if r.rid else [], confidence="high",
                                                      reason_codes=["SI_COMPONENT"],
                                                      notes=["a strong component relation (P4) re-classified the "
                                                             "grounded value row as a component of its total"])
        named = set()
        for ref in g.references:
            frm = self.fact_vid.get(ref.from_ or "")
            if not frm:
                # cited from text v1 never extracted: not part of the model, but a document / clause / memo the
                # policy points to and the case does not resolve is NAMED — its wording is never filled
                key = (_ws(ref.text).lower(), ref.target_type, ref.resolution_status)
                if ref.target_type != "value" and ref.resolution_status != "resolved" and key not in named:
                    named.add(key)
                    self.out.limitations.append(
                        "UNLINKED_REFERENCE: '%s' (%s, %s) cited in %s by text v1 never extracted — its wording is not "
                        "in the converted policy and is never filled" % (_ws(ref.text), ref.target_type,
                                                                       ref.resolution_status,
                                                                       str(ref.from_ or "").split("#")[0] or "?"))
                continue
            x = M.Reference.from_dict(ref.to_dict())
            x.from_ = frm
            if x.target_id:
                tgt = self.fact_vid.get(x.target_id)
                if tgt:
                    x.target_id = tgt
                else:
                    x.candidates, x.target_id = [x.target_id], None
                    x.resolution_status, x.reason_code = "unresolved", "REFERENCE_UNRESOLVED"
            x.candidates = [self.fact_vid.get(c, c) for c in x.candidates]
            self.references.append(x)
        if unread:
            self.out.limitations.append("V1_UNREAD_RELATIONS: %d P4 relation(s) connect a figure v1 never extracted — "
                                        "left out of the model, never guessed" % unread)

    def _state(self) -> Optional[M.PolicyState]:
        if not getattr(self, "layouts", None) or self.out.graph is None:
            return None
        s = ST.policy_state(self.out.graph, self.layouts, self.facts, self.loss_date)
        rids = {r.rid for r in self.relations if r.rid}
        s.effects = [e for e in s.effects if e.relation_id in rids]
        return s

    def _core(self) -> Optional[M.PolicyCore]:
        sched = [d for d in self.docs if d.role == "schedule" and d.layout is not None] or \
                [d for d in self.docs if d.layout is not None and d.source in O.values("policy_sources")]
        if not sched:
            return M.PolicyCore(co_insurance=M.CoInsurance(shares=self.co_insurance)) if self.co_insurance else None
        d = sched[0]
        f = dict(d.v1.get("fields") or {})
        ff = ((f.get("policy_structure") or {}).get("facts") or {}) if isinstance(f.get("policy_structure"), dict) else {}
        pick = lambda k: ff.get(k) or f.get(k)                                  # noqa: E731
        typ = self.fact(d, pick("type_of_policy"))
        self.out.type_of_policy = typ if typ is not None and typ.origin.grounding in ("verified", "fuzzy") else None
        kv = f.get("key_values") if isinstance(f.get("key_values"), dict) else {}
        base = next((v for k, v in kv.items() if _nt(k).startswith("base policy")), None)
        ext = next((v for k, v in kv.items() if _nt(k).startswith("policy extended from")), None)
        loc = pick("risk_location")
        return M.PolicyCore(insured=self.fact(d, pick("insured")), insurer=self.fact(d, pick("insurer")),
                            policy_no=self.fact(d, pick("policy_no")), policy_period=self.fact(d, pick("policy_period")),
                            base_policy_no=self.fact(d, base), extended_from=self.fact(d, ext),
                            occupancy=self.fact(d, ff.get("occupancy")),
                            risk_locations=[x for x in [self.fact(d, loc)] if x is not None],
                            co_insurance=M.CoInsurance(shares=self.co_insurance) if self.co_insurance else None)


def convert_v1(repo: dict, pages: Dict[str, List[dict]], loss_date: Optional[str] = None) -> Conversion:
    """The stored / current v1 policy extraction of ONE case -> Conversion (PolicyModel + what v1 lacks).
    Deterministic; reads only its inputs; raises ConversionError when the model would be invalid."""
    result = _Converter(repo, pages, loss_date).run()
    # The documentary excess inventory (policy_engine.excess): every excess clause located in a contract
    # document's own text, whatever the v1 reader returned. Applicability stays REQUIRES_CONFIRMATION.
    from backend.policy_engine.excess import candidates_for, contract_names
    result.policy.policy_excess_candidates = candidates_for(repo, contract_names(repo), pages)
    return result


# ═════════════════════════════════════════════════════════════════════════════
# The claim side (P5 builders over the reader field sets + the API record)
# ═════════════════════════════════════════════════════════════════════════════
def claim_documents(repo: dict) -> Dict[str, str]:
    """{document: the doc type it feeds P5 with} — THE one claim-side / policy-side split of a case's
    documents (claim_from_repo and the prefetch's claim page text both read it; a document is on exactly
    one side). P8's S0 route outranks the coarse classifier: a policy-class document S0 did NOT read as a
    contract (`policy_route.read` false: claim form, certificate, not_policy, unknown) is claim evidence,
    typed by its grounded role where that names a claim document family (claim_form), else GENERAL
    (unknown category — never a guessed FIR / JIR / survey). A policy-class document S0 reads, or one with
    no route (an old repo), stays policy-side exactly as before. P5 still refuses every policy type."""
    docs = (repo or {}).get("documents") or {}
    dtypes = (repo or {}).get("doc_types") or {}
    out: Dict[str, str] = {}
    for name in sorted(set(docs) | set(dtypes)):
        d = docs.get(name) or {}
        dt = str(d.get("doc_type") or dtypes.get(name) or "").upper()
        if dt not in POLICY_DOC_TYPES:
            out[name] = dt
            continue
        rt = d.get("policy_route")
        native = "policy_read" in d      # a native read record, valid or not (A75: never claim evidence)
        if isinstance(rt, dict) and "read" in rt and not rt.get("read") and not native:
            out[name] = {"claim_form": "CLAIM_FORM"}.get(rt.get("role"), "GENERAL")
    return out


def claim_from_repo(repo: dict, api_record: Optional[dict] = None) -> M.ClaimModel:
    """Every claim-side document's reader fields (claim_documents) + the website API claim record ->
    ClaimModel. Policy-class documents never reach P5, which refuses them itself as well."""
    from backend.policy_engine import claim as CL
    sts: List[dict] = []
    docs = (repo or {}).get("documents") or {}
    for name, dt in claim_documents(repo).items():
        d = docs.get(name) or {}
        try:
            sts += CL.statements_from_fields(name, dt, d.get("fields") or {}, d.get("field_pages") or {})
        except CL.ClaimInputError:
            continue
    if api_record:
        sts += CL.statements_from_api(api_record)
    return CL.build_claim_model(sts)


# ═════════════════════════════════════════════════════════════════════════════
# The report adapter (projection only — every decision below is P6's)
# ═════════════════════════════════════════════════════════════════════════════
APPLICABLE, UNCERTAIN, NOT_APPLICABLE = "applicable", "uncertain", "not_applicable"   # = repo_fill's
BULLET = "•"
PRINTABLE_CONFIDENCE = ("high",)          # plan 17 Q9: HIGH prints; MEDIUM confirmable; LOW / UNKNOWN never
LIST_FIELDS = (("policy_addon_covers", "addon_covers"), ("policy_warranties", "warranties"),
               ("policy_conditions", "conditions"), ("policy_exclusions", "exclusions"), ("policy_clauses", "clauses"))
# the note codes this writer owns in _policy_discrepancies (it replaces its own, keeps everyone else's)
NOTE_CODES = ("SI_CONFLICT", "ITEM_MATCH_UNRESOLVED", "OPERATIVE_VALUE_REQUIRES_CONFIRMATION", "UNGROUNDED_VALUE",
              "TOTAL_MISMATCH", "PREMIUM_MISMATCH", "COINSURANCE_TOTAL_MISMATCH", "VALUE_CONCEPT_DISAGREEMENT",
              "EXCESS_REQUIRES_CONFIRMATION", "REFERENCE_UNRESOLVED", "CURRENCY_NOT_CONVERTED",
              "LIMIT_REQUIRES_CONFIRMATION", "COVERAGE_MIXED", "COVERAGE_REQUIRES_CONFIRMATION",
              "CONFIDENCE_GATE", "POLICY_ITEMS_CAPPED", "V1_LIMITATION", "API_PLACEHOLDER_OUTRANKED",
              "POLICY_SOURCE_UNCONFIRMED", "CLAIM_VALUE_NOT_POLICY", "GROUNDING_CELL_MISMATCH",
              "POLICY_ENGINE_V2_FAILED", "FINDING", "POLICY_READ_LIMITATION",
              "POLICY_READ_INCOMPLETE")
# The legacy flat Sum Insured keys (regex / the v1 flat reader). The SI table prints them whenever
# si_ai_rows carries no row, so under v2 they are cleared: a v1 figure never stands in for a v2
# "no operative value".
LEGACY_SI_KEYS = ("sum_insured_table", "sum_insured_md_fire", "sum_insured_md_mb", "sum_insured_bi_fire",
                  "sum_insured_bi_mb", "sum_insured_item", "sum_insured_item_first_loss", "sum_insured_total",
                  "sum_insured_loi")
# EVERY report-facing policy key the v2 projection owns, in BOTH departments. Under POLICY_ENGINE=v2
# nothing else may write them after the adapter (a v2 blank is a decision, never a hole to refill);
# a protected source (API / manual) is still never touched.
ENGINEERING_KEYS = ("si_ai_rows", "policy_excess", "deductible_excess", "co_insurance_rows", "_policy_lists_extracted",
                    "_policy_coverage_status", "_clause_candidates") + tuple(k for k, _l in LIST_FIELDS)
FIRE_KEYS = ("fire_si_rows", "fire_excess_rows", "fire_property_definitions", "_fire_candidates")
OWNED_KEYS = ENGINEERING_KEYS + FIRE_KEYS + LEGACY_SI_KEYS + (
    "policy_applicable_limits", "_policy_selection", "_policy_derivation")


def is_api_placeholder(v: Any) -> bool:
    """A website-API value that carries no information (plan 17 Q7): 'Other', 'NA', 'Unknown', blank ..."""
    t = re.sub(r"[^a-z/ ]+", " ", str(v if v is not None else "").lower()).strip()
    t = re.sub(r"\s+policy$", "", re.sub(r"\s+", " ", t)).strip()
    return t in set(conversion_data()["api_placeholders"]["values"])


def _money(v: Any, raw: Any) -> str:
    """A printed amount as the policy states it. An explicit NON-INR currency travels with the figure: the
    renderers read an unmarked figure as rupees, so a USD value is printed 'USD <figure>' — never converted and
    never shown as Rs. An unknown currency keeps the report's convention (unchanged from v1)."""
    raw = _ws(raw)
    cur = getattr(v, "currency", None)
    code = cur.code if cur is not None and cur.status == "explicit" else None
    if code and code != "INR" and raw and not re.search(r"[A-Za-z$€£¥₹]", raw):
        return "%s %s" % (code, raw)
    return raw


_GLYPH_ARTEFACT_RE = re.compile(r"■\s*")
_DOUBLE_ARROW_RE = re.compile(r"➤\s*➤")


def display(v: Any) -> Any:
    """Presentation cleanup at the v2 WRITE BOUNDARY — the fixed point of the prefetch's global display passes
    (the ₹ glyph, the '■' artefact, doubled arrows), so a later formatter has nothing left to change and the
    snapshot `reassert` restores is already the cleaned value. Never a currency decision: '₹' is the explicit
    rupee marker (P3 reads it as INR) and becomes its code; '■' is an OCR artefact P3 reads as NO currency, so
    it is REMOVED — never turned into INR (the unmarked figure keeps the report's convention); an explicit
    non-INR code is untouched; no conversion."""
    if not isinstance(v, str):
        return v
    v = v.replace("₹", "INR ")
    v = _GLYPH_ARTEFACT_RE.sub("", v)
    return _DOUBLE_ARROW_RE.sub("➤", v)


def _conf(rec: Any) -> str:
    d = getattr(rec, "derivation", None)
    return d.confidence if d is not None and d.confidence else "unknown"


def _printable(rec: Any) -> bool:
    return _conf(rec) in PRINTABLE_CONFIDENCE


class _Projector:
    def __init__(self, conv: Conversion, d: M.Derivation, claim: M.ClaimModel, department: str, cap: int):
        self.conv, self.d, self.claim, self.cap = conv, d, claim, max(0, int(cap))
        self.p = conv.policy
        self.fire = str(department or "").strip().lower() == "fire"
        self.vals = {v.vid: v for v in self.p.values}
        self.provs = {x.pid: x for x in self.p.provisions}
        self.secs = {s.sid: s for s in self.p.sections}
        self.selection: List[dict] = []
        self.cands: List[dict] = []
        self.notes: List[str] = []
        self.roles = {r.vid: r for r in d.derivation_roles}
        # INCOMPLETE INPUT FAILS CLOSED: a unit / window the policy read never completed can hold the figure,
        # endorsement or provision that would change any result (a component, a superseding value, a more
        # specific excess), so while one is missing NOTHING is auto-printed — every result stays a candidate
        self.incomplete = list(self.p.incomplete_units or [])

    def printable(self, rec: Any) -> bool:
        return not self.incomplete and _printable(rec)

    # ── shared shapes ────────────────────────────────────────────────────────
    def src(self, mid: str) -> dict:
        return self.conv.rows.get(mid) or {}

    def label(self, mid: str) -> str:
        for table, attr in ((self.vals, "label"), (self.provs, "title"), (self.secs, "title")):
            if mid in table:
                return getattr(table[mid], attr)
        return mid

    def section_title(self, sid: Optional[str]) -> str:
        return self.secs[sid].title if sid and sid in self.secs else ""

    def meta(self, mid: str) -> dict:
        """The additive v2 provenance of one record (value_concept, bases, origin, derivation)."""
        rec = self.vals.get(mid) or self.provs.get(mid)
        out: Dict[str, Any] = {"id": mid, "engine": "v2"}
        if isinstance(rec, M.Value):
            out.update(value_concept=rec.value_concept, value_state=rec.value_state,
                       coverage_basis=O.term_to_json(rec.coverage_basis) if rec.coverage_basis else "",
                       valuation_basis=O.term_to_json(rec.valuation_basis) if rec.valuation_basis else "",
                       aggregation_basis=O.term_to_json(rec.aggregation_basis) if rec.aggregation_basis else "")
        elif isinstance(rec, M.Provision):
            out.update(provision_type=rec.provision_type)
        o = getattr(rec, "origin", None)
        if o is not None:
            out["origin"] = {k: v for k, v in (("source_type", o.source_type), ("document", o.document_id),
                                               ("role", o.document_role), ("page", o.page), ("cell", o.cell),
                                               ("grounding", o.grounding)) if v is not None}
        dv = getattr(rec, "derivation", None)       # a Provision carries no derivation of its own
        if dv is not None:
            out["derivation"] = {"method": dv.method, "reason_codes": list(dv.reason_codes), "confidence": dv.confidence}
        if mid in self.roles:
            out["derivation_role"] = self.roles[mid].role
        return out

    def _selected(self, mid: str, lst: str) -> bool:
        return any(x.get("id") == mid and x["list"] == lst for x in self.selection)

    def select(self, lst: str, ctype: str, mid: str, decision: str, reason: str, printed: bool,
               state: str = "", confidence: str = "", amount: str = "", codes: Optional[List[str]] = None) -> None:
        s = self.src(mid)
        row = s.get("row") or {}
        rec = self.vals.get(mid) or self.provs.get(mid)
        sid = getattr(rec, "sid", None)
        self.selection.append(dict(
            {"list": lst, "candidate_type": ctype, "name": self.label(mid),
             "amount": amount or _ws(row.get("amount") or row.get("limit") or ""),
             "section": self.section_title(sid) or _ws(row.get("section")),
             "value_kind": _ws(row.get("value_kind")), "source_file": s.get("source_file") or "",
             "source_pages": _ws(row.get("source_pages")), "decision": decision, "reason": _ws(reason)[:200],
             "printed": bool(printed), "state": state, "confidence": confidence,
             "reason_codes": [c for c in (codes or []) if c]}, **self.meta(mid)))

    def cand(self, lst: str, mid: str, reason: str, state: str = "") -> None:
        s = self.src(mid)
        row = s.get("row") or {}
        rec = self.vals.get(mid) or self.provs.get(mid)
        name = self.label(mid)
        c = {"list": lst, "name": name, "code": _ws(getattr(rec, "code", "") or row.get("code") or ""),
             "wording": _ws(getattr(rec, "raw", None) or getattr(rec, "wording", None) or name),
             "suggested_name": "", "match_status": "v2_candidate", "match_score": 0.0,
             "reason": _ws(reason), "source_file": s.get("source_file") or "", "id": mid, "state": state}
        if lst == "sum_insured":
            c.update(sl_no=_ws(row.get("sl_no")), amount=_ws(row.get("amount")), level=row.get("level", 1),
                     section=self.section_title(getattr(rec, "sid", None)) or _ws(row.get("section")),
                     value_kind=_ws(row.get("value_kind")) or "main_si", match_status="si_candidate")
        elif isinstance(rec, M.Value):
            c["amount"] = _ws(rec.raw)
        self.cands.append(c)

    def note(self, code: str, text: str) -> None:
        # '; ' separates notes in _policy_discrepancies: one inside a note would split it into an
        # untagged fragment this writer no longer recognises as its own, and it would accumulate
        line = "%s: %s" % (code, _ws(text).replace(";", ","))
        if line not in self.notes:
            self.notes.append(line)

    # ── sum insured ──────────────────────────────────────────────────────────
    def operative(self) -> Tuple[List[str], str]:
        """(printable operative vids, why). Only a RESOLVED operative value of HIGH confidence prints;
        a conflict prints neither side, an unresolved item prints none."""
        ov = self.d.operative_value
        if ov.status in ("resolved", "resolved_per_subject") and self.printable(ov):
            return list(ov.vids), _ws(ov.why)
        if ov.status == "conflict_unresolved":
            self.note("SI_CONFLICT", "%s — neither value prints; both are candidates (%s)" % (
                " / ".join("%s %s" % (self.label(v), _ws(self.vals[v].raw)) for v in ov.vids if v in self.vals),
                _ws(ov.missing_fact) or "the relationship is not established"))
        elif ov.status == "item_unresolved":
            self.note("ITEM_MATCH_UNRESOLVED", "%d insured values could measure the damaged subject; none prints (%s)"
                      % (len(ov.vids), _ws(ov.missing_fact) or _ws(ov.why)))
        elif ov.status in ("resolved", "resolved_per_subject"):
            self.note("CONFIDENCE_GATE", "operative value %s derived at %s confidence%s — shown for confirmation, "
                      "not printed" % (", ".join(self.label(v) for v in ov.vids), _conf(ov),
                                       " from an INCOMPLETE policy read" if self.incomplete else ""))
        elif ov.status in ("requires_confirmation", "not_determined"):
            self.note("OPERATIVE_VALUE_REQUIRES_CONFIRMATION", "%s%s" % (
                _ws(ov.missing_fact) or _ws(ov.why) or "no insured value is established for the damaged subject",
                (" — candidates: %s" % ", ".join(self.label(v) for v in ov.vids)) if ov.vids else ""))
        return [], ""

    def si_reason(self, v: M.Value) -> str:
        role = self.roles.get(v.vid)
        if role is not None:
            return "%s%s" % (role.role.replace("_", " "), (": " + _ws(role.why)) if role.why else "")
        if v.value_concept == "si_component":
            return "a component of its section total (structural relation), not the insured value of the loss"
        if v.vid in self.d.operative_value.vids:
            return _ws(self.d.operative_value.missing_fact) or _ws(self.d.operative_value.why) \
                or self.d.operative_value.status.replace("_", " ")
        return "not the operative insured value derived for this loss"

    def si_rows(self) -> List[dict]:
        """Section heading(s) + every sum-insured-concept value of the model; ONLY the printable operative
        value(s) carry applies_to_loss. Sublimits / add-on / liability limits, deductibles, premium and
        claim-side amounts are never rows here (plan 17 Q4, D4)."""
        printed, why = self.operative()
        si_concepts = ("policy_si", "declared_value", "si_component")
        rows: List[dict] = []
        order: List[Optional[str]] = []
        for v in self.p.values:
            if v.value_concept in si_concepts and v.sid not in order:
                order.append(v.sid)
        for sid in order:
            body = []
            for v in (x for x in self.p.values if x.sid == sid and x.value_concept in si_concepts):
                row = self.src(v.vid).get("row") or {}
                role = self.roles.get(v.vid)
                on = v.vid in printed
                reason = why if on else self.si_reason(v)
                try:
                    lvl = int(row.get("level")) if str(row.get("level", "")).strip() != "" else 1
                except (TypeError, ValueError):
                    lvl = 1
                dec = APPLICABLE if on else NOT_APPLICABLE if v.value_concept == "si_component" else UNCERTAIN
                amount = _money(v, _ws(row.get("amount")) or v.raw)
                body.append(dict({"sl_no": _ws(row.get("sl_no")), "description": v.label, "amount": amount,
                                  "level": max(1, lvl), "section": self.section_title(sid),
                                  "value_kind": _ws(row.get("value_kind")) or "main_si",
                                  "source_label": _ws(row.get("source_label")),
                                  "source_file": self.src(v.vid).get("source_file", ""),
                                  "applies_to_loss": on, "relevance": reason, "selected": False,
                                  "applicability": dec, "source_pages": _ws(row.get("source_pages"))},
                                 **self.meta(v.vid)))
                self.select("sum_insured", "SI_COMPONENT" if v.value_concept == "si_component" else "SI", v.vid, dec,
                            reason, on, state=role.role if role else "", amount=amount,
                            confidence=_conf(self.d.operative_value) if v.vid in self.d.operative_value.vids else "")
                if not on:
                    self.cand("sum_insured", v.vid, reason, state=role.role if role else "")
            if sid:
                rows.append({"sl_no": "", "description": self.section_title(sid), "amount": "", "level": 0,
                             "section": self.section_title(sid), "value_kind": "section", "source_label": "",
                             "source_file": "", "applies_to_loss": any(r["applies_to_loss"] for r in body),
                             "relevance": "", "selected": False, "id": sid, "engine": "v2"})
            rows += body
        return rows

    # ── limits / sub-limits (plan 17 Q4: a separate block, never Sum Insured rows) ─
    def limits(self) -> List[dict]:
        # an add-on's own limit follows the ADD-ON's lifecycle (plan 8.9): it prints only when the add-on is
        # 'applicable' (granted, triggered, claimed, supported) — a triggered but unclaimed debris limit never does
        addon = {a.pid: a.state for a in self.d.addons}
        for pr in self.p.provisions:
            if pr.limit_vid and pr.pid in addon:
                addon.setdefault(pr.limit_vid, addon[pr.pid])
        out = []
        for s in self.d.sublimits:
            v = self.vals.get(s.vid)
            if v is None:
                continue
            on = s.state == "triggered" and self.printable(s) and bool(_ws(v.raw))
            reason = _ws(s.why) or s.state.replace("_", " ")
            addon_held = on and (s.vid in addon or v.value_concept == "addon_limit") and addon.get(s.vid) != "applicable"
            if addon_held:
                on = False
                reason = "add-on %s — its limit prints only when the add-on is applicable (%s)" % (
                    str(addon.get(s.vid) or "lifecycle not established").replace("_", " "), reason)
            ctype = {"liability_limit": "LIABILITY_LIMIT", "addon_limit": "ADDON_LIMIT"}.get(v.value_concept, "SUBLIMIT")
            dec = APPLICABLE if on else NOT_APPLICABLE if s.state == "not_triggered" else UNCERTAIN
            self.select("limits", ctype, v.vid, dec, reason, on, state=s.state, confidence=_conf(s), amount=_ws(v.raw),
                        codes=[s.reason_code])
            if on:
                out.append(dict({"description": v.label, "limit": _money(v, v.raw),
                                 "basis": O.term_to_json(v.aggregation_basis) if v.aggregation_basis else (s.limit_kind or ""),
                                 "section": self.section_title(v.sid), "source_file": self.src(v.vid).get("source_file", ""),
                                 "state": s.state, "relationship": s.relationship or ""}, **self.meta(v.vid)))
                continue
            self.cand("limits", v.vid, "%s — %s" % (s.state.replace("_", " "), reason), state=s.state)
            if s.state in ("potentially_applicable", "not_determined", "triggered") and not addon_held:
                self.note("LIMIT_REQUIRES_CONFIRMATION", "%s (%s): %s%s — not printed" % (
                    v.label[:80], _ws(v.raw), s.state.replace("_", " "),
                    "" if s.state != "triggered" else " at %s confidence" % _conf(s)))
        return out

    # ── excess ───────────────────────────────────────────────────────────────
    def excess(self) -> List[M.ExcessDecision]:
        """Printed: a SELECTED excess of HIGH confidence only (its own wording, the formula structure as
        printed — no figure is computed for convenience). Anything else is blank + a surveyor note."""
        top = self.d.excess
        decs: List[M.ExcessDecision] = []
        if top is not None:
            decs = [top] if top.status == "selected" else [e for e in self.d.excesses if e.status == "selected"] \
                if top.reason_code == "SEVERAL_SECTIONS" else []
        printed = [e for e in decs if self.printable(e) and e.vid in self.vals]
        pv = {e.vid for e in printed}
        for e in ([top] if top is not None else []) + [x for x in self.d.excesses if x is not top]:
            for vid in ([e.vid] if e.vid else []) + list(e.candidates):
                if vid not in self.vals or self._selected(vid, "excess"):
                    continue
                on = vid in pv
                reason = _ws(e.why) or e.status.replace("_", " ")
                self.select("excess", "EXCESS", vid, APPLICABLE if on else UNCERTAIN, reason, on, state=e.status,
                            confidence=_conf(e), amount=_ws(self.vals[vid].raw), codes=[e.reason_code] if e.reason_code else [])
                if not on:
                    self.cand("excess", vid, "%s — %s" % (e.status.replace("_", " "), reason), state=e.status)
            for rj in e.rejected:
                if rj.ref in self.vals and not self._selected(rj.ref, "excess"):
                    self.select("excess", "EXCESS", rj.ref, NOT_APPLICABLE, _ws(rj.why) or rj.reason_code, False,
                                state="rejected", codes=[rj.reason_code])
                    self.cand("excess", rj.ref, _ws(rj.why) or rj.reason_code, state="rejected")
        for vid, v in self.vals.items():
            if v.value_concept == "deductible" and not self._selected(vid, "excess"):
                reason = "no excess decision reached it (its section's response is not established)"
                self.select("excess", "EXCESS", vid, UNCERTAIN, reason, False)
                self.cand("excess", vid, reason)
        if top is not None and (top.status == "requires_confirmation" or (decs and not printed)):
            self.note("EXCESS_REQUIRES_CONFIRMATION", "Applicable excess requires confirmation — %s%s" % (
                _ws(top.missing_fact) or _ws(top.why) or "the selected excess is below the print confidence",
                (" (candidates: %s)" % "; ".join(self.label(c) for c in top.candidates)) if top.candidates else ""))
        return printed

    def deductible_text(self, decs: List[M.ExcessDecision]) -> str:
        """Section 9 'Deductible Excess': the SAME printed decision(s) as policy_excess, verbatim — blank
        whenever policy_excess is blank (no second selection, no guessed tier)."""
        texts = [_ws(self.vals[e.vid].raw) for e in decs if _ws(self.vals[e.vid].raw)]
        return texts[0] if len(texts) == 1 else "\n".join("%s %s" % (BULLET, t) for t in texts)

    def excess_text(self, decs: List[M.ExcessDecision]) -> str:
        lines = []
        for e in decs:
            v = self.vals[e.vid]
            text, ctype = _ws(v.raw), _ws(v.label)
            if ctype and _nt(ctype) not in _nt(text):
                lines += ["<b>%s</b>" % ctype, "%s %s" % (BULLET, text)]
            else:
                lines.append("%s %s" % (BULLET, text))
        return "\n".join(lines)

    # ── add-ons / exclusions / warranties / conditions / clauses ─────────────
    def lists(self) -> Dict[str, List[str]]:
        """Printable states only (plan 8.9 / 8.10 / 17 Q10): an add-on 'applicable'; an exclusion present AND
        engaged 'direct' AND its effect known; a warranty / condition precedent applicable to this loss —
        never a breach. Every other state is a candidate with its state. The cap is a presentation ceiling."""
        picked: Dict[str, List[Tuple[str, str]]] = {k: [] for _f, k in LIST_FIELDS}
        seen = set()
        for a in self.d.addons:
            seen.add(a.pid)
            on = a.state == "applicable" and self.printable(a)
            reason = "%s — %s" % (a.state.replace("_", " "), _ws(a.why) or a.reason_code)
            dec = APPLICABLE if on else NOT_APPLICABLE if a.state in ("not_granted", "not_triggered") else UNCERTAIN
            self.select("addon_covers", "ADDON", a.pid, dec, reason, on, state=a.state, confidence=_conf(a),
                        codes=[a.reason_code])
            if on:
                picked["addon_covers"].append((a.pid, self.label(a.pid)))
            else:
                self.cand("addon_covers", a.pid, reason, state=a.state)
        for x in self.d.exclusions:
            seen.add(x.pid)
            on = x.present and x.engagement == "direct" and x.effect in ("excludes", "restricts") and self.printable(x)
            state = "%s / %s" % (x.engagement, x.effect)
            reason = "%s — %s" % (state.replace("_", " "), _ws(x.why) or (x.reason_code or ""))
            dec = APPLICABLE if on else NOT_APPLICABLE if x.engagement == "not_triggered" else UNCERTAIN
            self.select("exclusions", "EXCLUSION", x.pid, dec, reason, on, state=state, confidence=_conf(x),
                        codes=[x.reason_code] if x.reason_code else [])
            if on:
                picked["exclusions"].append((x.pid, self.label(x.pid)))
            else:
                self.cand("exclusions", x.pid, reason, state=state)
        material = ("warranty", "condition_precedent")
        for w in self.d.warranties:
            seen.add(w.pid)
            pr = self.provs.get(w.pid)
            ptype = w.provision_type or (pr.provision_type if pr else "")
            lst = "warranties" if ptype == "warranty" else "conditions"
            on = w.present and w.applicable == "true" and ptype in material and self.printable(w)
            state = "applicable %s / compliance %s" % (w.applicable, w.compliance)
            reason = "%s — %s" % (state, _ws(w.why) or (w.reason_code or ""))
            dec = APPLICABLE if on else NOT_APPLICABLE if w.applicable == "false" else UNCERTAIN
            self.select(lst, lst[:-1].upper(), w.pid, dec, reason, on, state=state, confidence=_conf(w),
                        codes=[w.reason_code] if w.reason_code else [])
            if on:
                picked[lst].append((w.pid, self.label(w.pid)))
            else:
                self.cand(lst, w.pid, reason, state=state)
        for pr in self.p.provisions:
            lst = self.src(pr.pid).get("list")
            if pr.pid in seen or lst not in picked:
                continue
            reason = "no derivation decision prints a %s of this kind (its wording is characterised in P9)" % \
                pr.provision_type.replace("_", " ")
            self.select(lst, "CLAUSE" if lst == "clauses" else lst[:-1].upper(), pr.pid, UNCERTAIN, reason, False)
            self.cand(lst, pr.pid, reason)
        out: Dict[str, List[str]] = {}
        for lst, items in picked.items():
            if len(items) > self.cap:
                for pid, _n in items[self.cap:]:
                    self.cand(lst, pid, "beyond the %d-item report limit — one click away" % self.cap)
                    for e in self.selection:
                        if e.get("id") == pid and e["list"] == lst:
                            e["printed"] = False
                self.note("POLICY_ITEMS_CAPPED", "%d %s beyond the %d-item report limit are candidates"
                          % (len(items) - self.cap, lst.replace("_", " "), self.cap))
            out[lst] = ["%s %s" % (BULLET, n) for _pid, n in items[:self.cap]]
        return out

    # ── quarantine, graph checks, findings, coverage wording (surveyor-only) ──
    def surveyor(self) -> None:
        if self.incomplete:
            self.note("POLICY_READ_INCOMPLETE", "the policy read did not complete %s — nothing is printed automatically, "
                      "every row is a candidate (re-extract the case)" % ", ".join(self.incomplete[:8])
                      + (" and %d more" % (len(self.incomplete) - 8) if len(self.incomplete) > 8 else ""))
        by: Dict[str, int] = {}
        for q in self.p.quarantine:
            rec = q.record or {}
            row = rec.get("row") or {}
            code = q.reason_code or "UNGROUNDED_VALUE"
            by[code] = by.get(code, 0) + 1
            lst = {"sum_insured_rows": "sum_insured", "insured_items": "sum_insured", "section_terms": "clauses",
                   "coverage_status": "clauses"}.get(rec.get("list"), rec.get("list"))
            if lst == "premium" or not lst:
                continue            # premium / a core fact, section, location, effect or reference: noted, no row
            name = _ws(row.get("description") or row.get("name") or row.get("claim_type") or row.get("text")
                       or next(iter(row.keys()), ""))
            c = {"list": lst, "name": name, "code": _ws(row.get("code")), "wording": _ws(row.get("text")) or name,
                 "suggested_name": "", "match_status": "quarantined", "match_score": 0.0,
                 "reason": "%s: %s" % (code, _ws(q.why)), "source_file": rec.get("source_file") or "",
                 "state": "quarantined", "amount": _ws(row.get("amount") or row.get("limit"))}
            if lst == "sum_insured":
                c.update(sl_no=_ws(row.get("sl_no")), level=row.get("level", 1), section=_ws(row.get("section")),
                         value_kind=_ws(row.get("value_kind")) or "main_si")
            self.cands.append(c)
        for code, n in sorted(by.items()):
            self.note(code if code in NOTE_CODES else "UNGROUNDED_VALUE",
                      "%d %s policy row(s) not verified against the page text (%s) — kept as candidates, never "
                      "selectable" % (n, "read" if self.conv.source == "p8_native" else "v1", code))
        g = self.conv.graph
        for c in (g.checks if g is not None else []):
            if c.status == "mismatch":
                self.note({"premium": "PREMIUM_MISMATCH", "co_insurance": "COINSURANCE_TOTAL_MISMATCH"}.get(
                    c.kind, "TOTAL_MISMATCH"), "printed %s, computed %s (%s) — never repaired"
                    % (c.printed_total, c.computed_total, c.kind))
        for r in self.p.references:
            if r.resolution_status in ("missing", "unresolved", "ambiguous"):
                self.note("REFERENCE_UNRESOLVED", "'%s' (%s) — wording unavailable, never filled from a catalogue"
                          % (_ws(r.text), r.resolution_status))
        for f in self.d.findings:
            code = f.reason_code if f.reason_code in NOTE_CODES else "FINDING"
            self.note(code, ("" if code != "FINDING" else f.reason_code + " — ") + _ws(f.why))
        for lim in self.conv.limitations:
            self.note("V1_LIMITATION" if self.conv.source != "p8_native" else "POLICY_READ_LIMITATION", lim)
        cs, ad = self.d.coverage_status, self.d.claim_admissibility
        parts = "; ".join("%s: %s" % (self.label(s.sid), s.coverage or "engaged %s" % s.engaged)
                          for s in self.d.section_decisions)
        if "mixed" in (cs, ad):
            self.note("COVERAGE_MIXED", "the claim's parts have different definite results (coverage %s, admissibility %s)"
                      " — %s. No overall answer is stated; every part keeps its own result" % (cs, ad, parts or "see "
                                                                                                "_policy_derivation"))
        elif cs in ("requires_confirmation", "not_determined") or ad in ("requires_confirmation", "not_determined"):
            self.note("COVERAGE_REQUIRES_CONFIRMATION", "coverage %s, admissibility %s%s" % (
                cs.replace("_", " "), ad.replace("_", " "),
                " — missing: %s" % "; ".join(m.fact for m in self.d.missing_information[:4])
                if self.d.missing_information else ""))

    def derivation_blob(self) -> str:
        """The COMPLETE derivation (surveyor-only; never printed) + an id index so it can be read."""
        idx: Dict[str, dict] = {}
        for v in self.p.values:
            idx[v.vid] = {"label": v.label, "value_concept": v.value_concept, "section": v.sid, "raw": v.raw}
        for x in self.p.provisions:
            idx[x.pid] = {"label": x.title, "provision_type": x.provision_type, "section": x.sid}
        for s in self.p.sections:
            idx[s.sid] = {"label": s.title, "interest": s.interest, "insuring_status": s.insuring_status}
        blob = {"engine": "v2", "stage": "P8: the native policy read" if self.conv.source == "p8_native" else
                "P7: the stored v1 policy extraction converted",
                "coverage_status": self.d.coverage_status, "claim_admissibility": self.d.claim_admissibility,
                "derivation": self.d.to_dict(), "ids": idx, "conversion": self.conv.summary(),
                "claim_key": self.claim.key, "loss_date": self.claim.loss_date}
        return json.dumps(blob, ensure_ascii=False, sort_keys=True)

    def co_insurance(self) -> Optional[str]:
        """Shares as the policy prints them — the insured value stays the 100% value (plan 7.7)."""
        core = self.p.core
        if core is None or core.co_insurance is None or not core.co_insurance.shares:
            return None
        out = []
        for i, sh in enumerate(core.co_insurance.shares, 1):
            role = (sh.role or "").lower()
            label = sh.insurer + ((" — %s" % ("Leader" if role.startswith("lead") else "Follower"))
                                  if role in ("leader", "lead", "follower", "co-insurer") else "")
            out.append({"sno": str(i), "insurer": label, "role": role,
                        "percent": ("%g" % sh.share_pct) if sh.share_pct is not None else ""})
        return json.dumps(out, ensure_ascii=False)

    # ── the field set ────────────────────────────────────────────────────────
    def run(self) -> Dict[str, Optional[str]]:
        f: Dict[str, Optional[str]] = {}
        si = self.si_rows()
        limits = self.limits()
        exc = self.excess()
        lists = self.lists()
        self.surveyor()
        dump = lambda x: json.dumps(x, ensure_ascii=False) if x else None      # noqa: E731
        # every owned key is decided here: the other department's keys and the legacy flat SI keys are
        # cleared (None), so no stale v1 value survives beside the projection
        f.update({k: None for k in OWNED_KEYS})
        f["policy_applicable_limits"] = dump(limits)
        f["co_insurance_rows"] = self.co_insurance()
        f["deductible_excess"] = self.deductible_text(exc) or None
        if self.fire:
            f["fire_si_rows"] = dump([{k: r[k] for k in r if k not in ("applies_to_loss", "selected")}
                                      for r in si if r["applies_to_loss"] and r["level"] > 0])
            f["fire_excess_rows"] = dump([{"claim_type": self.vals[e.vid].label, "text": _ws(self.vals[e.vid].raw),
                                           "section": self.section_title(self.vals[e.vid].sid),
                                           "source_file": self.src(e.vid).get("source_file", ""), "source_pages": "",
                                           "relevance": _ws(e.why), "id": e.vid, "engine": "v2"} for e in exc])
            f["fire_property_definitions"] = dump([{"name": x.title, "definition": x.wording,
                                                    "source_file": self.src(x.pid).get("source_file", "")}
                                                   for x in self.p.provisions if x.provision_type == "definition"
                                                   and x.wording])
            f["_fire_candidates"] = dump(self.cands)
        else:
            f["si_ai_rows"] = dump(si)
            f["policy_excess"] = self.excess_text(exc) or None
            for fkey, lst in LIST_FIELDS:
                f[fkey] = "\n".join(lists.get(lst) or []) or None
            had = sorted(fkey for fkey, lst in LIST_FIELDS
                         if any(self.src(x.pid).get("list") == lst for x in self.p.provisions))
            f["_policy_lists_extracted"] = ",".join(had) or None
            f["_policy_coverage_status"] = "; ".join("%s: %s" % (v.label, v.raw) for v in self.p.values
                                                     if v.value_concept == "cover_indicator" and _ws(v.raw)) or None
            f["_clause_candidates"] = dump(self.cands)
        f["_policy_selection"] = dump(self.selection)
        f["_policy_derivation"] = self.derivation_blob()
        return f


def to_report_fields(conv: Conversion, derivation: M.Derivation, claim: M.ClaimModel, department: str = "Engineering",
                     cap: int = 6) -> Tuple[Dict[str, Optional[str]], List[str]]:
    """-> ({report key: value, or None = remove the key}, surveyor notes). Pure: reads its inputs only."""
    pj = _Projector(conv, derivation, claim, department, cap)
    return pj.run(), pj.notes


# ═════════════════════════════════════════════════════════════════════════════
# Wiring (repo_fill under POLICY_ENGINE=v2)
# ═════════════════════════════════════════════════════════════════════════════
def merge_notes(prev: Any, notes: List[str]) -> str:
    """This writer's notes replace its own earlier ones; every other writer's note stays."""
    keep = [p.strip() for p in str(prev or "").split("; ")
            if p.strip() and p.strip().split(":", 1)[0].strip() not in NOTE_CODES]
    notes = [n.replace(";", ",") for n in notes]        # one note never splits into untagged fragments
    return "; ".join(keep + [n for n in notes if n not in keep])


def apply_v2(repo: dict, fields: Dict[str, Any], prov: Dict[str, Any], *, department: str = "Engineering",
             cap: int = 6, protected: Tuple[str, ...] = ("website_api", "api", "manual")) -> Dict[str, Any]:
    """The v2 policy projection for ONE case, in place: the case's policy model (the native P8 reads —
    or, for a case whose policy documents carry only a v1-era extraction, the P7 converter), its claim
    model, the P9 mapping, derive, project. Conversion, derivation and projection make no provider call; the
    mapping stage calls the INJECTED `_v2_mapping_call` (the classify tier) at most once per run, and not at
    all when a valid persisted mapping matches these inputs (or when no call is injected: offline replay).
    The prefetch places this run's inputs on the repo: `_v2_pages` (policy page text), `_v2_claim_pages`
    (claim page text), `_v2_api_record` (the website API claim record). A failure RAISES —
    the caller records it; nothing confident is ever printed in its place."""
    from backend.policy_engine import derive as DV
    from backend.policy_engine import extract as EX
    claim = claim_from_repo(repo, repo.get("_v2_api_record"))
    pages = repo.get("_v2_pages") or {}
    if EX.native_status(repo, pages) == "legacy":
        # migration / replay: no policy document carries a v2 read — its v1 extraction is converted (P7)
        conv = convert_v1(repo, pages, claim.loss_date)
        conv.limitations.append("V1_CONVERSION: no native P8 policy read is stored for this case — its legacy v1 "
                                "extraction was converted")
    else:
        # P8: the native reads ARE the policy model — never round-tripped through the v1 shape (a v1-era
        # document of a partly re-read case is converted on its own and merged, extract.build_conversion)
        conv = EX.build_conversion(repo, pages, claim.loss_date)
    d = DV.derive(conv.policy, claim, policy_mapping(repo, conv.policy, claim))
    out, notes = to_report_fields(conv, d, claim, department, cap)
    src = {"source": ENGINE_SOURCE}

    def is_protected(k: str) -> bool:
        return str((prov.get(k) or {}).get("source") or "") in protected

    for k, v in out.items():
        if is_protected(k):
            continue
        if v is None:
            fields.pop(k, None)
            prov.pop(k, None)
        else:
            fields[k] = display(v)
            prov[k] = dict(src)
    # plan 17 Q7: a website-API PLACEHOLDER ('Other', 'NA', 'Unknown' ...) ranks below the schedule's own
    # grounded policy-type wording; a genuine API value and every manual edit are never touched
    tp = conv.type_of_policy
    if tp is not None and str((prov.get("type_of_policy") or {}).get("source") or "") in ("website_api", "api") \
            and is_api_placeholder(fields.get("type_of_policy")):
        notes.append("API_PLACEHOLDER_OUTRANKED: type_of_policy '%s' (website API placeholder) -> '%s' (%s p.%s)" % (
            _ws(fields.get("type_of_policy")), _ws(tp.value), tp.origin.document_id, tp.origin.page))
        prov["type_of_policy"] = dict(src, api_placeholder=_ws(fields.get("type_of_policy")))
        fields["type_of_policy"] = _ws(tp.value)
    record_notes(fields, prov, notes, protected)
    _snapshot(repo, fields)
    return {"conversion": conv, "claim": claim, "derivation": d, "notes": notes}


MAPPING_KEY = "_policy_mapping"          # the persisted P9 mapping (its cache key names its inputs)


def p9_reply_schema(prompt: str) -> dict:
    """A86 / A88: the transport schema of THIS P9 request, for the injected call's provider-native structured output
    (built from the request the prompt carries; the prefetch never names the mapping module)."""
    from backend.policy_engine import mapping as MP
    return MP.output_schema(MP.parse_request(prompt))


def policy_mapping(repo: dict, policy: M.PolicyModel, claim: M.ClaimModel) -> Optional[M.MappingResult]:
    """P9: the validated claim-to-policy mapping derive() reads. The prefetch injects the ONE classify call
    (`_v2_mapping_call`) and the claim documents' stored page text (`_v2_claim_pages`); the mapping runs
    ONCE per run for identical inputs (a complete persisted result for the same key is reused, never a
    stale one) and a failure leaves every mapping-dependent conclusion OPEN — never a v1 relevance call.
    No call injected (offline replay, tests) -> None: the deterministic P6 rules alone."""
    from backend.policy_engine import mapping as MP
    call = repo.get("_v2_mapping_call")
    if not callable(call):
        return None
    pages = repo.get("_v2_claim_pages") or {}
    live = repo.get("_v2_mapping_live")
    key = MP.cache_key(policy, claim, MP.ground_claim(claim, pages))
    if isinstance(live, M.MappingResult) and live.cache_key == key:
        return live                                   # this run already mapped these inputs (no second call)
    try:
        res, reused = MP.run(policy, claim, pages, call, repo.get(MAPPING_KEY))
    except Exception as e:                            # fail closed: every mapping-dependent conclusion held back
        res, reused = MP.empty("failed", "mapping stage failed (%s)" % type(e).__name__, key), True
    repo["_v2_mapping_live"] = res
    if not reused:
        repo[MAPPING_KEY] = res.to_dict()
        repo["_v2_mapping_dirty"] = True
    return MP.for_derivation(res, policy, claim, pages)


SNAPSHOT_KEY = "_v2_projection"


def _snapshot(repo: Any, fields: Dict[str, Any]) -> None:
    """Remember the projection just written (run-local, on the repo dict — never persisted under v2)."""
    if isinstance(repo, dict):
        repo[SNAPSHOT_KEY] = {k: fields.get(k) for k in OWNED_KEYS}


def reassert(repo: Any, fields: Dict[str, Any], prov: Dict[str, Any],
             protected: Tuple[str, ...] = ("website_api", "api", "manual")) -> List[str]:
    """The v2 projection is the LAST word on every key it owns (the policy twin of the API re-assertion):
    whatever a later writer did to an owned key is undone — a key the projection left out is removed again.
    Returns the keys it had to restore (each one a later writer the gates missed: logged, and a test failure)."""
    snap = (repo or {}).get(SNAPSHOT_KEY) if isinstance(repo, dict) else None
    if not isinstance(snap, dict):
        return []
    fixed = []
    for k, v in snap.items():
        if str((prov.get(k) or {}).get("source") or "") in protected:
            continue
        if fields.get(k) != v:
            fixed.append(k)
            if v is None:
                fields.pop(k, None)
                prov.pop(k, None)
            else:
                fields[k] = v
                prov[k] = {"source": ENGINE_SOURCE}
    return fixed


def record_notes(fields: Dict[str, Any], prov: Dict[str, Any], notes: List[str],
                 protected: Tuple[str, ...] = ("website_api", "api", "manual")) -> None:
    if str((prov.get("_policy_discrepancies") or {}).get("source") or "") in protected:
        return
    merged = merge_notes(fields.get("_policy_discrepancies"), notes)
    if merged:
        fields["_policy_discrepancies"] = merged
        prov["_policy_discrepancies"] = {"source": ENGINE_SOURCE}
    else:
        fields.pop("_policy_discrepancies", None)
        prov.pop("_policy_discrepancies", None)


def fail_closed(repo: dict, fields: Dict[str, Any], prov: Dict[str, Any], error: BaseException, *,
                department: str = "Engineering", protected: Tuple[str, ...] = ("website_api", "api", "manual")) -> None:
    """The v2 projection could not run: NOTHING is auto-printed (no guessed value, and no v1 relevance
    call in its place), every v1 row stays a candidate, and the failure is named to the surveyor."""
    fire = str(department or "").strip().lower() == "fire"
    rows, cands = [], []
    for name in sorted((repo or {}).get("documents") or {}):
        d = repo["documents"][name] or {}
        ps = (d.get("fields") or {}).get("policy_structure")
        if str(d.get("doc_type") or "").upper() not in POLICY_DOC_TYPES or not isinstance(ps, dict):
            continue
        for r in ps.get("sum_insured_rows") or []:
            if isinstance(r, dict) and _ws(r.get("description")):
                rows.append({"sl_no": _ws(r.get("sl_no")), "description": _ws(r.get("description")),
                             "amount": _ws(r.get("amount")), "level": r.get("level", 1), "section": _ws(r.get("section")),
                             "value_kind": _ws(r.get("value_kind")) or "main_si", "source_file": name,
                             "applies_to_loss": False, "relevance": "policy engine v2 failed — not decided",
                             "selected": False, "engine": "v2"})
        for lst in ("excess", "clauses", "warranties", "conditions", "exclusions", "addon_covers"):
            for r in ps.get(lst) or []:
                if isinstance(r, dict) and _ws(r.get("name") or r.get("text")):
                    cands.append({"list": lst, "name": _ws(r.get("name") or r.get("text")), "code": _ws(r.get("code")),
                                  "wording": _ws(r.get("name") or r.get("text")), "suggested_name": "",
                                  "match_status": "v2_failed", "match_score": 0.0, "source_file": name,
                                  "reason": "policy engine v2 failed — not decided"})
    out: Dict[str, Optional[str]] = {k: None for k in OWNED_KEYS}
    if fire:
        out["_fire_candidates"] = json.dumps(cands + [dict(r, list="sum_insured", name=r["description"],
                                                           reason=r["relevance"]) for r in rows],
                                             ensure_ascii=False) if (cands or rows) else None
    else:
        out["si_ai_rows"] = json.dumps(rows, ensure_ascii=False) if rows else None
        out["_clause_candidates"] = json.dumps(cands, ensure_ascii=False) if cands else None
    out["_policy_derivation"] = json.dumps({"engine": "v2", "error": "%s: %s" % (type(error).__name__, error)},
                                           ensure_ascii=False)
    for k, v in out.items():
        if str((prov.get(k) or {}).get("source") or "") in protected:
            continue
        if v is None:
            fields.pop(k, None)
            prov.pop(k, None)
        else:
            fields[k] = display(v)
            prov[k] = {"source": ENGINE_SOURCE}
    record_notes(fields, prov, ["POLICY_ENGINE_V2_FAILED: %s: %s — policy particulars fail closed (nothing "
                                "auto-printed; every extracted row is a candidate)" % (type(error).__name__,
                                                                                      _ws(error)[:200])], protected)
    _snapshot(repo, fields)
