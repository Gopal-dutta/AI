"""frontend/views/report/policy.py — Policy Particulars and Sum Insured.

The frontend does NOT classify. Whether a line is a Sum Insured, a cover limit,
an excess or a clause was decided by the backend (repo_fill.is_si_amount plus
the policy-structure relevance pass); what happens here is display, ordering by
the backend's own order, renaming, deleting and asking the backend to insert a
candidate. Selecting a candidate goes through the existing overrides endpoint —
there is no frontend-only selection state, and nothing is ever truncated: a
long description is shown in full.
"""
from __future__ import annotations

import html
import json
import re

import streamlit as st

from services import workspace as ws
from state.session import open_drawer

CATEGORIES = ["clauses", "warranties", "conditions", "exclusions",
              "addon_covers", "excess", "sum_insured"]
POLICY_CATEGORIES = [c for c in CATEGORIES if c != "sum_insured"]

CATEGORY_LABEL = {
    "clauses": "Clauses", "warranties": "Warranties", "conditions": "Conditions",
    "exclusions": "Exclusions", "addon_covers": "Covers / Add-on Covers",
    "excess": "Excess", "sum_insured": "Sum Insured",
}

_SI_FALLBACK = [
    ("sum_insured_md_fire",  "Sum Insured — Section I: Material Damage (Fire)"),
    ("sum_insured_md_mb",    "Sum Insured — Section I: Material Damage (MB/Boiler/EEI)"),
    ("sum_insured_bi_fire",  "Sum Insured — Section II: BI (Fire – Loss of Profit)"),
    ("sum_insured_bi_mb",    "Sum Insured — Section II: BI (Machinery – Loss of Profit)"),
    ("sum_insured_item",     "Sum Insured — Item SI (Burglary/Theft)"),
    ("sum_insured_total",    "Sum Insured — Total SI (Burglary/Theft)"),
    ("sum_insured_loi",      "Sum Insured — Limit of Indemnity (if applicable)"),
]

_SHOW_PER_CAT = 20


def _e(v) -> str:
    return html.escape(str(v or ""))


# ── Sum Insured data (unchanged contract) ───────────────────────────────────
def load_si_rows() -> list:
    raw = st.session_state.rb_fields.get("si_ai_rows", "")
    if not raw:
        return []
    try:
        rows = json.loads(raw)
        return rows if isinstance(rows, list) else []
    except Exception:
        return []


def store_si_rows(rows: list) -> None:
    """Write the row list back. The WHOLE row dict is preserved — sl_no, level,
    section, value_kind, source_file, applies_to_loss, relevance, selected. A
    rebuild that keeps only description+amount destroys the hierarchy, blinds
    the relevance filter and silently discards every dropdown selection."""
    st.session_state.rb_fields["si_ai_rows"] = json.dumps(rows, ensure_ascii=False)


def si_field_list(ctx) -> list:
    """(field_key, label) for each Sum Insured row, in the policy's own order.

    Also seeds rb_fields[si_ai_row_N] with the amount so the input shows a value
    on first render, and rb_fields[_label_si_ai_row_N] with the description —
    never clobbering a rename the user already made.
    """
    rows = load_si_rows()
    if rows:
        out = []
        for i, row in enumerate(rows):
            desc = str(row.get("description", "") or "").strip()
            amt = str(row.get("amount", "") or "").strip()
            if not desc:
                continue
            fk = f"si_ai_row_{i}"
            existing = str(st.session_state.rb_fields.get(f"_label_{fk}", "")).strip()
            out.append((fk, f"Sum Insured — {existing or desc}"))
            if fk not in st.session_state.rb_fields and amt:
                st.session_state.rb_fields[fk] = amt
            if fk not in ctx.fields and amt:
                ctx.fields[fk] = amt
            if not existing:
                st.session_state.rb_fields[f"_label_{fk}"] = desc
        if out:
            return out
    if "si_ai_rows" in st.session_state.rb_fields:
        # The policy WAS read: an empty schedule (or one the user emptied) is a
        # real state and renders empty. Falling back to the template here is
        # what made deleting the last row look like a different screen.
        return []
    with_vals = [(k, l) for k, l in _SI_FALLBACK
                 if str(st.session_state.rb_fields.get(k, "")).strip()
                 and str(st.session_state.rb_fields.get(k, "")).strip().upper()
                 not in ("N/A", "NA", "NONE", "")]
    return with_vals or _SI_FALLBACK


def renumber_si(rows: list, deleted: set) -> None:
    """Rewrite the si_ai_row_N / _label_si_ai_row_N keys from `rows`.

    Row keys are POSITIONAL, so after a delete or an insert every key and every
    cached widget value has to be rebuilt or the labels land on the wrong rows.
    """
    for k in [k for k in list(st.session_state.rb_fields)
              if k.startswith("si_ai_row_") or k.startswith("_label_si_ai_row_")]:
        st.session_state.rb_fields.pop(k, None)
    # Widget state is NOT deleted here. Deleting the session_state entry of a
    # widget that is on screen in this very run is unsupported by Streamlit and
    # leaves the browser holding a widget the server no longer knows about. The
    # caller bumps the section's render generation instead, which changes every
    # widget key in the section, so no value can bleed into the row that takes
    # a removed row's place.
    store_si_rows(rows)
    for i, r in enumerate(rows):
        st.session_state.rb_fields[f"si_ai_row_{i}"] = r.get("amount", "")
        desc = str(r.get("description", "")).strip() or f"SI Row {i + 1}"
        st.session_state.rb_fields[f"_label_si_ai_row_{i}"] = desc
    # Positional deletion markers are meaningless once the rows moved.
    deleted.difference_update({k for k in list(deleted) if k.startswith("si_ai_row_")})


def rename_si_row(key: str, new_label: str) -> None:
    """A rename must land in BOTH the JSON description and the _label_ override,
    or the JSON overwrites it on the next rerun."""
    disp = (new_label or "").strip()
    low = disp.lower()
    if low.startswith("sum insured —"):
        disp = disp.split("—", 1)[1].strip()
    elif low.startswith("sum insured -"):
        disp = disp.split("-", 1)[1].strip()
    if not disp:
        st.session_state.rb_fields.pop(f"_label_{key}", None)
        return
    try:
        idx = int(key.rsplit("_", 1)[1])
        rows = load_si_rows()
        if 0 <= idx < len(rows):
            rows[idx]["description"] = disp
            store_si_rows(rows)
    except Exception:
        pass
    st.session_state.rb_fields[f"_label_{key}"] = disp


def insert_si_row_after(si_index: int, ctx) -> list:
    rows = load_si_rows()
    if not rows:
        idxs = sorted(int(m.group(1)) for m in
                      (re.match(r"^si_ai_row_(\d+)$", k)
                       for k in st.session_state.rb_fields) if m)
        for i in idxs:
            fk = f"si_ai_row_{i}"
            rows.append({
                "description": st.session_state.rb_fields.get(f"_label_{fk}",
                                                              f"SI Row {i + 1}"),
                "amount": ctx.edited.get(fk, st.session_state.rb_fields.get(fk, "")),
            })
    for i, row in enumerate(rows):
        fk = f"si_ai_row_{i}"
        if fk in ctx.edited:
            row["amount"] = ctx.edited[fk]
        elif fk in st.session_state.rb_fields:
            row["amount"] = st.session_state.rb_fields[fk]
    at = min(len(rows), max(0, si_index + 1))
    rows.insert(at, {"description": "New SI Row", "amount": "", "level": 1,
                     "value_kind": "main_si"})
    return rows


POLICY_SECTION = "4. POLICY PARTICULARS"


def si_empty_state(ctx) -> None:
    """Shown when the schedule holds no rows — extracted empty, or emptied by
    hand. An empty list is a valid state, and it must still offer the way back:
    without this the last delete is a dead end."""
    if si_field_list(ctx):
        return
    st.caption("No Sum Insured rows in this report. Add one by hand, or bring "
               "one back from the held-back list below.")
    if st.button("Add Sum Insured row", key="si_add_first"):
        rows = load_si_rows()
        rows.append({"description": "New SI Row", "amount": "", "level": 1,
                     "value_kind": "main_si"})
        renumber_si(rows, ctx.deleted(POLICY_SECTION))
        ctx.bump_gen(POLICY_SECTION)
        st.rerun()


# ── Sum Insured summary ─────────────────────────────────────────────────────
def _printed(rows: list) -> list:
    # The SAME rule the renderers apply (report._si_keep_relevant): an
    # explicit true verdict, a row the surveyor selected, a heading, or a
    # legacy row from before the relevance pass existed (no key at all).
    # Counting a null verdict as printed made the Builder's summary
    # disagree with the PDF it describes.
    return [r for r in rows
            if r.get("selected")
            or str(r.get("value_kind", "")) == "section"
            or "applies_to_loss" not in r
            or str(r.get("applies_to_loss")).strip().lower()
            in ("true", "yes", "1")]


def si_summary() -> None:
    """What the Sum Insured table will contain, and why rows are missing."""
    rows = load_si_rows()
    if not rows:
        # si_empty_state() states it and offers the way back; two messages for
        # one empty list is one too many.
        if "si_ai_rows" not in st.session_state.rb_fields:
            st.caption("No Sum Insured schedule was extracted from the policy yet.")
        return
    printed = _printed(rows)
    held = len(rows) - len(printed)
    st.markdown(
        f'<div class="stat-row">'
        f'<div class="stat"><div class="k">Rows extracted</div>'
        f'<div class="v">{len(rows)}</div><div class="m">from the policy schedule</div></div>'
        f'<div class="stat"><div class="k">In the report</div>'
        f'<div class="v">{len(printed)}</div><div class="m">relevant to this loss</div></div>'
        f'<div class="stat"><div class="k">Held back</div>'
        f'<div class="v">{held}</div><div class="m">available below</div></div>'
        f'</div>', unsafe_allow_html=True)
    reasons = [r for r in rows if r.get("relevance") and not r.get("applies_to_loss")]
    if not reasons:
        return
    with st.expander(f"Why {len(reasons)} row(s) are not printed", expanded=False):
        for i, r in enumerate(reasons):
            c1, c2 = st.columns([8, 1.3])
            c1.markdown(
                f'<div class="evidence"><b>{_e(r.get("description"))}</b>'
                f'{" — " + _e(r.get("amount")) if r.get("amount") else ""}<br>'
                f'{_e(r.get("relevance"))}</div>', unsafe_allow_html=True)
            if c2.button("Source", key=f"si_src_{i}", use_container_width=True):
                open_drawer(str(r.get("description", "Sum Insured row")),
                            rows=[("Amount", r.get("amount") or "Nil"),
                                  ("Section", r.get("section") or "—"),
                                  ("Kind", r.get("value_kind") or "—"),
                                  ("Why it is held back", r.get("relevance") or "—"),
                                  ("Source document", r.get("source_file") or "—"),
                                  ("Policy serial", r.get("sl_no") or "—")],
                            body="Held back by the backend's relevance pass. "
                                 "Add it from the candidates list to print it.",
                            kind="Sum Insured row")
                st.rerun()


# ── Selected vs candidates ──────────────────────────────────────────────────
def _cand_text(c: dict) -> str:
    bits = []
    if c.get("sl_no"):
        bits.append(f"{c['sl_no']}.")
    bits.append(str(c.get("name", "")))
    if c.get("amount"):
        bits.append(f"= {c['amount']}")
    elif c.get("list") == "sum_insured":
        bits.append("= Nil")
    return " ".join(bits)


def _cand_reason(c: dict) -> str:
    r = c.get("reason") or c.get("match_status") or "not inserted automatically"
    if c.get("suggested_name"):
        r += f" · closest catalogue entry: {c['suggested_name']}"
    return r


def _open_cand(c: dict) -> None:
    open_drawer(str(c.get("name", "Policy item")),
                rows=[("Category", CATEGORY_LABEL.get(c.get("list", ""), c.get("list", ""))),
                      ("Amount / limit", c.get("amount") or "—"),
                      ("Policy serial", c.get("sl_no") or "—"),
                      ("Code", c.get("code") or "—"),
                      ("Catalogue match", c.get("match_status") or "—"),
                      ("Match score", c.get("match_score") or "—"),
                      ("Why it is not in the report", _cand_reason(c)),
                      ("Source document", c.get("source_file") or "—")],
                body="Extracted from the policy and kept aside by the backend. "
                     "Nothing was discarded — adding it inserts it into the "
                     "report and leaves it available here for reuse.",
                kind="Policy item")


def category_panel(cats=None, title: str = "Policy items", key: str = "pol") -> None:
    """Selected vs available, for the given categories.

    Everything the policy contained that was NOT auto-inserted, plus what the
    surveyor has inserted. Nothing is discarded and nothing unconfirmed is
    inserted on its own.
    """
    cats = list(cats or CATEGORIES)
    data = ws.clause_review()
    cands = [(i, c) for i, c in enumerate(data.get("candidates") or [])
             if (c.get("list") or "clauses") in cats]
    sels = [s for s in (data.get("selections") or [])
            if (s.get("list") or "clauses") in cats]
    if not (cands or sels):
        return

    st.markdown(f'<p class="eyebrow">{_e(title)}</p>', unsafe_allow_html=True)
    chips = []
    for cat in cats:
        n_s = len([s for s in sels if (s.get("list") or "clauses") == cat])
        n_c = len([c for _, c in cands if (c.get("list") or "clauses") == cat])
        if n_s or n_c:
            chips.append(f'<span class="chip-cand">{CATEGORY_LABEL[cat]}: '
                         f'{n_s} selected · {n_c} available</span>')
    if chips:
        st.markdown("".join(chips), unsafe_allow_html=True)

    left, right = st.columns(2, gap="medium")
    with left:
        st.markdown(f'<p class="cat-head">Selected — {len(sels)} in the report</p>',
                    unsafe_allow_html=True)
        if not sels:
            st.caption("Nothing added by hand yet. What the backend confirmed is "
                       "already in the report fields.")
        for cat in cats:
            rows = sorted([s for s in sels if (s.get("list") or "clauses") == cat],
                          key=lambda x: int(x.get("order") or 0))
            if not rows:
                continue
            st.markdown(f'<span class="cat-count">{CATEGORY_LABEL[cat]} '
                        f'({len(rows)})</span>', unsafe_allow_html=True)
            for s in rows:
                c1, c2 = st.columns([8, 1])
                c1.markdown(f'<span class="chip-sel">{s.get("order")}. '
                            f'{_e(s.get("name"))}</span>', unsafe_allow_html=True)
                if c2.button("Remove", key=f"clause_del_{key}_{s.get('order')}",
                             type="tertiary", help="Remove from the report"):
                    ws.unselect_candidate(s.get("order"))
                    st.rerun()

    with right:
        st.markdown(f'<p class="cat-head">Available — {len(cands)} held back</p>',
                    unsafe_allow_html=True)
        if not cands:
            st.caption("Every extracted item was inserted automatically.")
        else:
            flt = st.text_input("Filter", key=f"clause_flt_{key}",
                                label_visibility="collapsed",
                                placeholder="Filter available items…")
            q = (flt or "").strip().lower()
            for cat in cats:
                items = [(i, c) for i, c in cands
                         if (c.get("list") or "clauses") == cat
                         and (not q or q in str(c.get("name", "")).lower())]
                if not items:
                    continue
                with st.expander(f"{CATEGORY_LABEL[cat]} ({len(items)})",
                                 expanded=len(cats) == 1):
                    for i, c in items[:_SHOW_PER_CAT]:
                        st.markdown(
                            f'<div class="evidence">{_e(_cand_text(c))}<br>'
                            f'<span class="evidence-why">{_e(_cand_reason(c))}</span>'
                            f'</div>', unsafe_allow_html=True)
                        b1, b2 = st.columns(2)
                        if b1.button("Add to report", key=f"cadd_{key}_{i}",
                                     use_container_width=True):
                            r = ws.select_candidate(int(i), cat, c.get("name", ""))
                            if r.get("error"):
                                st.error(r["error"])
                            else:
                                st.rerun()
                        if b2.button("Details", key=f"cdet_{key}_{i}",
                                     use_container_width=True):
                            _open_cand(c)
                            st.rerun()
                    if len(items) > _SHOW_PER_CAT:
                        st.caption(f"{len(items) - _SHOW_PER_CAT} more — use the filter.")

            with st.expander("Add into a different category", expanded=False):
                st.caption("Use this when an item was classified into the wrong "
                           "list and should be printed elsewhere.")
                labels = {i: _cand_text(c) for i, c in cands}
                pick = st.selectbox("Item", options=[i for i, _ in cands],
                                    format_func=lambda i: labels[i][:160],
                                    key=f"clause_pick_{key}")
                tgt = st.selectbox("Insert into", options=CATEGORIES,
                                   format_func=lambda c: CATEGORY_LABEL[c],
                                   key=f"clause_tgt_{key}")
                if st.button("Add", key=f"clause_add_{key}"):
                    src = dict(cands)[pick]
                    r = ws.select_candidate(int(pick), tgt, src.get("name", ""))
                    if r.get("error"):
                        st.error(r["error"])
                    else:
                        st.rerun()


# ── Co-insurance table ──────────────────────────────────────────────────────
def co_insurance_editor(ctx, key: str, label: str) -> None:
    gen = ctx.gen(POLICY_SECTION)
    st.markdown(f"**{label}**")
    raw = str(ctx.fields.get(key, "") or "")
    try:
        rows = json.loads(raw) if raw.strip() else []
        if not isinstance(rows, list):
            rows = []
    except Exception:
        rows = []
    h1, h2, h3, h4 = st.columns([0.8, 5.0, 1.5, 0.7])
    h1.markdown("**S. No.**")
    h2.markdown("**Insurer**")
    h3.markdown("**%**")
    h4.markdown("")
    new_rows = []
    for i, row in enumerate(rows):
        c1, c2, c3, c4 = st.columns([0.8, 5.0, 1.5, 0.7])
        sno = c1.text_input("sno", value=str(row.get("sno", str(i + 1))),
                            key=f"_coi_sno_{i}_g{gen}", label_visibility="collapsed")
        ins = c2.text_input("insurer", value=str(row.get("insurer", "")),
                            key=f"_coi_ins_{i}_g{gen}", label_visibility="collapsed")
        pct = c3.text_input("percent", value=str(row.get("percent", "")),
                            key=f"_coi_pct_{i}_g{gen}", label_visibility="collapsed")
        if c4.button("Delete", key=f"_coi_del_{i}_g{gen}", type="tertiary",
                     help="Delete row"):
            kept = [r for j, r in enumerate(rows) if j != i]
            for n, kr in enumerate(kept, start=1):
                if "total" not in str(kr.get("insurer", "")).lower():
                    kr["sno"] = str(n)
            st.session_state.rb_fields[key] = json.dumps(kept)
            ctx.bump_gen(POLICY_SECTION)
            st.rerun()
        new_rows.append({"sno": sno.strip(), "insurer": ins.strip(),
                         "percent": pct.strip()})
    add_c, _ = st.columns([1.8, 7.0])
    if add_c.button("Add co-insurance row", key=f"_coi_add_g{gen}"):
        new_rows.append({"sno": str(len(new_rows) + 1), "insurer": "", "percent": ""})
        st.session_state.rb_fields[key] = json.dumps(new_rows)
        ctx.bump_gen(POLICY_SECTION)
        st.rerun()
    ctx.edited[key] = json.dumps(new_rows)
    st.session_state.rb_fields[key] = ctx.edited[key]
