"""frontend/views/report/payload.py — build the report request.

This is the one place the editor's state becomes a backend request. It performs
NO extraction, NO classification and NO relevance judgement: it collects what
the user typed, preserves the backend's own row metadata untouched, and posts
it. Anything it drops here is dropped from the report.
"""
from __future__ import annotations

import json
import re

import streamlit as st

from views.report.schema import BULLET_FIELDS

_BULLET_MARKS = ("➤", "•", "-", "*", "►", "‐")


def _autobullet(value: str) -> str:
    """One bullet per line for the known bullet fields. A single line, or text
    that is already fully bulleted, is left exactly as typed."""
    lines = value.split("\n")
    if len(lines) < 2:
        return value
    if not any(ln.strip() and not ln.strip().startswith(_BULLET_MARKS) for ln in lines):
        return value
    out = []
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if s.startswith("➤"):
            out.append("• " + s.lstrip("➤ ").strip())
        elif s.startswith(_BULLET_MARKS):
            out.append(s)
        else:
            out.append(f"• {s}")
    return "\n".join(out)


def _si_rows_for_payload(merged: dict, deleted_si: set) -> str | None:
    """Rebuild si_ai_rows from the editor state.

    CRITICAL: the whole row dict is preserved and only `amount` is refreshed
    from the input. Rebuilding a row as {description, amount} destroys sl_no,
    level, section, value_kind, source_file, applies_to_loss, relevance and
    selected — which flattens the hierarchy, blinds the relevance filter and
    throws away every Sum Insured dropdown pick, on every download.
    """
    raw = merged.get("si_ai_rows", "")
    if raw:
        try:
            base = json.loads(raw)
        except Exception:
            return None
        out = []
        for i, row in enumerate(base):
            key = f"si_ai_row_{i}"
            if key in deleted_si:
                continue
            if not isinstance(row, dict):
                continue
            row = dict(row)
            row["amount"] = merged.get(key, row.get("amount", ""))
            out.append(row)
        return json.dumps(out, ensure_ascii=False)

    # No JSON at all (legacy case): reconstruct from the flat keys.
    idxs = sorted(int(m.group(1)) for m in
                  (re.match(r"^si_ai_row_(\d+)$", k) for k in merged) if m)
    rebuilt = []
    for i in idxs:
        key = f"si_ai_row_{i}"
        if key in deleted_si:
            continue
        amt = merged.get(key, "")
        lbl = merged.get(f"_label_si_ai_row_{i}", f"SI Row {i + 1}")
        if amt or lbl:
            rebuilt.append({"description": lbl, "amount": amt})
    return json.dumps(rebuilt, ensure_ascii=False) if rebuilt else None


def build(ctx, output_fmt: str, force_regenerate: bool = False, finalize: bool = False) -> dict:
    merged = dict(st.session_state.rb_fields)
    merged.update(ctx.edited)

    for key in BULLET_FIELDS:
        v = merged.get(key, "")
        if isinstance(v, str) and v:
            merged[key] = _autobullet(v)

    deleted_fields = {}
    for sec in ctx.sections:
        for pos, plist in (st.session_state.get(f"_inserted_fields_{sec}") or {}).items():
            for pf in plist:
                k, v = pf.get("key", ""), pf.get("value", "")
                if k and v:
                    merged[k] = v
                    merged[f"_label_{k}"] = pf.get("label", "")
        dset = st.session_state.get(f"_deleted_fields_{sec}")
        if dset:
            deleted_fields[sec] = sorted(dset)
            for dk in dset:
                merged.pop(dk, None)

    deleted_si = set()
    for sec in ("4. POLICY PARTICULARS", "1. INSURED DETAIL", "2. POLICY PARTICULARS"):
        deleted_si |= set(deleted_fields.get(sec, []))
    si = _si_rows_for_payload(merged, deleted_si)
    if si is not None:
        merged["si_ai_rows"] = si

    merged["_header_overrides"] = st.session_state.rb_header
    return {
        "request": {
            "session_id": st.session_state.session_id,
            "selected_documents": st.session_state.selected_docs or None,
            "manual_fields": merged,
            "department": ctx.dept, "report_type": ctx.rtype, "sub_type": ctx.sub,
            "include_observation": st.session_state.rb_include_obs,
            "deleted_fields": deleted_fields,
            "custom_fields": st.session_state.rb_custom_fields,
            "custom_sections": st.session_state.rb_custom_sections,
            "hidden_sections": st.session_state.rb_hidden_sections,
            "photo_paths": [p["path"] for p in st.session_state.rb_selected_photos
                            if p.get("path")],
            "header_overrides": st.session_state.rb_header,
            "force_regenerate": force_regenerate,
            # FINAL issue: refused by the backend while a critical conflict is open
            "finalize": bool(finalize),
        },
        "output_format": output_fmt,
    }
