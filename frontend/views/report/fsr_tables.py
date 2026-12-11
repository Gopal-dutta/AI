"""views/report/fsr_tables.py — the Bajaj General Fire FSR's tables in the Report Builder.

VIEW + INTERACTION + STATE only. Each table is a STRUCTURED field (JSON rows) the backend
composes (the Section-wise Sum Insured with its damage remarks) or the surveyor fills (Value
at Risk, Adjustment of Loss). The surveyor sees plain cells -- never the JSON -- and may edit
any cell, add a row or remove one; every other key of a row is kept, so the report prints the
same record (SCREEN == REPORT). Nothing here computes, classifies or maps a value.
"""
from __future__ import annotations

import json

import streamlit as st

from services import workspace as ws

# (field key) -> [(row key, heading, width)]
TABLES = {
    "bfsr_si_rows": [("description", "Description", 3.4), ("amount", "Sum Insured (Rs.)", 2.0),
                     ("remark", "If any Remark (observed condition / damage)", 4.2)],
    "bfsr_var_rows": [("description", "Description", 3.6), ("amount", "Amount in Rs.", 2.0),
                      ("remark", "Remark", 4.0)],
    "bfsr_adjustment_rows": [("c1", "Description", 1.6), ("c2", "Description", 1.6), ("c3", "Description", 1.6),
                             ("assessment", "Assessment - Rs", 1.6), ("c5", "(column 5)", 1.6),
                             ("remark", "Remark", 1.6)],
}
ENCLOSURES_KEY = "bfsr_enclosures"
SUGGESTIONS_KEY = "_fsr_enclosure_suggestions"
ADJ_HEADERS_KEY = "bfsr_adjustment_headers"
ADJ_DEFAULT_HEADERS = ["Description", "Description", "Description", "Assessment - Rs", "", "Remark"]
VOUCHER_KEY = "bfsr_voucher_print"
# (key) -> (options, default): the surveyor's explicit choices -- the default never asserts a conclusion
CHOICES = {VOUCHER_KEY: (["Yes", "No"], "Yes"),
           "bfsr_coverage_confirmed": (["Not confirmed", "Confirmed"], "Not confirmed"),
           "bfsr_insured_consent": (["Not recorded", "Received", "Not received"], "Not recorded")}
KEYS = set(TABLES) | set(CHOICES)
_CAPTION = {
    "bfsr_si_rows": "Every category the policy schedules, in its own order (a sub-limit or component is not added to "
                    "the total). A remark joins an affected item's recorded condition to the ONE category it belongs "
                    "to -- a preliminary presentation, never a coverage decision; an item fitting no single category "
                    "is named in Points for reconciliation and left to you.",
    "bfsr_var_rows": "Your calculation (manual). Nothing is filled in automatically.",
    "bfsr_adjustment_rows": "Your assessment (manual). Nothing is filled in automatically; rename the column "
                            "headings as your assessment needs.",
}


def rows_of(raw) -> list:
    """The row dicts of a table field; [] for anything else. Pure."""
    try:
        rows = json.loads(raw) if str(raw or "").strip() else []
    except (TypeError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def view(key: str, raw) -> list:
    """[(cells...)] as the surveyor sees them -- plain values, no JSON. Pure."""
    return [tuple(str(r.get(f) or "") for f, _, _ in TABLES[key]) for r in rows_of(raw)]


def with_edit(rows: list, i: int, key: str, values: dict) -> list:
    """`rows` with row i's visible cells replaced; every other key kept. Pure."""
    out = [dict(r) for r in rows]
    if 0 <= i < len(out):
        out[i].update({f: str(values.get(f, out[i].get(f, "")) or "") for f, _, _ in TABLES[key]})
    return out


def headers_of(raw) -> list:
    try:
        h = json.loads(raw) if str(raw or "").strip() else []
    except (TypeError, ValueError):
        h = []
    h = [str(x) for x in h] if isinstance(h, list) else []
    return [h[i] if i < len(h) else d for i, d in enumerate(ADJ_DEFAULT_HEADERS)]


def enclosure_note(ctx) -> None:
    """Under the Enclosures Documents list: the documents the backend found this report relies on,
    behind each suggested entry (a read; surveyor-only). The list prints as typed; nothing here
    changes it."""
    st.caption("Suggested from the documents this report relies on, one per line. Edit, reorder, add or remove "
               "freely: your list prints as typed. A document relied upon after your edit is added and named "
               "under Points for reconciliation; one you removed is never added back.")
    try:
        sugg = json.loads(ctx.fields.get(SUGGESTIONS_KEY) or "[]")
    except (TypeError, ValueError):
        sugg = []
    sugg = [e for e in sugg if isinstance(e, dict) and e.get("label")] if isinstance(sugg, list) else []
    if sugg:
        with st.expander("Documents behind the suggested enclosures (surveyor only)", expanded=False):
            for e in sugg:
                docs = ", ".join("`%s`" % str(d).replace("`", "'") for d in e.get("documents") or []) or "-"
                st.markdown("- **%s** - %s (relied on for: %s)" % (
                    e["label"], docs, ", ".join(str(c) for c in e.get("components") or []) or "-"))


def editor(ctx, key: str, label: str, section: str) -> None:
    gen = ctx.gen(section)
    if key in CHOICES:
        # the voucher (the template's last page, an unsigned form: printed unless left out) and the
        # surveyor's coverage / consent records the standard remark's conclusions rest on
        opts, default = CHOICES[key]
        cur = str(ctx.fields.get(key) or default).strip().lower()
        if key == VOUCHER_KEY:
            idx = 1 if cur in ("no", "false", "0", "exclude") else 0
        else:
            idx = next((i for i, o in enumerate(opts) if o.lower() == cur), 0)
        val = st.radio(label, opts, index=idx, horizontal=True, key=f"_bv_{key}_g{gen}")
        ctx.edited[key] = val
        st.session_state.rb_fields[key] = val
        return
    cols = TABLES[key]
    rows = rows_of(ctx.fields.get(key))
    st.markdown(f"**{label}**")
    if _CAPTION.get(key):
        st.caption(_CAPTION[key])

    def save(new):
        st.session_state.rb_fields[key] = json.dumps(new, ensure_ascii=False)
        ctx.fields[key] = st.session_state.rb_fields[key]
        ctx.bump_gen(section)
        ws.save_overrides()
        st.rerun()

    heads = [h for _, h, _ in cols]
    if key == "bfsr_adjustment_rows":
        hv = headers_of(ctx.fields.get(ADJ_HEADERS_KEY))
        hc = st.columns([w for _, _, w in cols] + [0.9])
        heads = [hc[j].text_input("Heading %d" % (j + 1), value=hv[j], key=f"_bh_{j}_g{gen}",
                                  label_visibility="collapsed", placeholder="(heading)") for j in range(len(cols))]
        hval = json.dumps(heads, ensure_ascii=False)
        ctx.edited[ADJ_HEADERS_KEY] = hval
        st.session_state.rb_fields[ADJ_HEADERS_KEY] = hval
    elif rows:
        hs = st.columns([w for _, _, w in cols] + [0.9])
        for c, h in zip(hs, heads):
            c.markdown("**%s**" % h)
    new_rows = []
    for i, row in enumerate(rows):
        cs = st.columns([w for _, _, w in cols] + [0.9])
        vals = {}
        for j, (f, h, _w) in enumerate(cols):
            v = str(row.get(f) or "")
            if f == "remark" or len(v) > 60:
                vals[f] = cs[j].text_area(h, value=v, key=f"_bt_{key}_{f}_{i}_g{gen}",
                                          label_visibility="collapsed", height=max(68, min(220, 24 * (len(v) // 40 + 2))))
            else:
                vals[f] = cs[j].text_input(h, value=v, key=f"_bt_{key}_{f}_{i}_g{gen}",
                                           label_visibility="collapsed")
        if cs[-1].button("Remove", key=f"_bt_{key}_del_{i}_g{gen}", type="tertiary", help=f"Remove row {i + 1}"):
            save([dict(r) for j, r in enumerate(rows) if j != i])
        new_rows.append(with_edit([row], 0, key, vals)[0])
    if not rows:
        st.caption("No row yet. Add one.")
    if st.button("Add row", key=f"_bt_{key}_add_g{gen}"):
        save(new_rows + [dict({f: "" for f, _, _ in cols}, source="Report Builder")])
    val = json.dumps(new_rows, ensure_ascii=False) if rows else str(ctx.fields.get(key) or "")
    ctx.edited[key] = val
    st.session_state.rb_fields[key] = val
