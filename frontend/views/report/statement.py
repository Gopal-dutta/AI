"""frontend/views/report/statement.py — the STATEMENT REVIEW (Fire ILA).

VIEW + INTERACTION + STATE only. The backend states each statement's condition
(`_statement_review`, from statement_fidelity) and re-validates every approval at
generation; this panel shows the source pages, the original transcription, the
English text (editable), the unreadable passages and the automated checks, and
records the surveyor's EXPLICIT approval of exactly the text on screen. Typing,
saving, autosaving, reopening or downloading never approves anything, and an edit
after an approval withdraws it (the approval is bound to that text).
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime

import streamlit as st

from services import workspace as ws

# '[illegible]', '[unclear]', '[illegible in source]' -- the backend's MARKER_RE
MARKER_RE = re.compile(r"\[\s*(?:illegible|unclear|unreadable|not\s+legible)\b[^\]]{0,80}\]", re.I)
_STATUS = {"HUMAN_APPROVED": ("Verified — approved against the source", "ok"),
           "AUTO_VERIFIED": ("Verified — English text read word for word from the source", "ok"),
           "PENDING_REVIEW": ("Draft — requires source verification", "warn")}


def text_sha(text) -> str:
    """The identity of a statement text -- identical to the backend's
    statement_fidelity.text_sha (layout-only differences never change it)."""
    t = unicodedata.normalize("NFC", str(text or ""))
    return hashlib.sha256(re.sub(r"\s+", "", t).encode("utf-8")).hexdigest()[:16]


def review_views(fields: dict) -> list:
    """The backend's per-statement review state (never recomputed here). Pure."""
    try:
        v = json.loads((fields or {}).get("_statement_review") or "[]")
    except (TypeError, ValueError):
        return []
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def approval_record(view: dict, text: str, reviewed_by: str, accept_unreadable: bool) -> dict:
    """The review record the Approve action writes -- the same fields as the
    backend's statement_fidelity.make_approval, bound to THIS text."""
    return {"statement_id": view.get("statement_id"), "source_document": view.get("source_document"),
            "source_hash": view.get("source_hash") or "", "transcription_sha": view.get("transcription_sha"),
            "translation_sha": text_sha(text), "basis": ws.STATEMENT_BASIS,
            "accept_marked_unreadable": bool(accept_unreadable),
            "reviewed_by": str(reviewed_by or "").strip(),
            "reviewed_at": datetime.now().isoformat(timespec="seconds"), "contract": "fire-stmt-2"}


def approval_state(view: dict, text: str, approvals: dict) -> tuple:
    """(approved, accepts unreadable, why not) for the text on screen. Pure."""
    a = approvals.get(view.get("statement_id"))
    if not a:
        return False, False, ""
    if a.get("translation_sha") != text_sha(text):
        return False, False, "the English text changed after it was approved - approve it again"
    if a.get("transcription_sha") != view.get("transcription_sha") or (
            view.get("source_hash") and a.get("source_hash") != view.get("source_hash")):
        return False, False, "the source or its transcription changed after it was approved"
    return True, bool(a.get("accept_marked_unreadable")), ""


def open_blockers(fields: dict, edited: dict | None = None) -> list:
    """What a FINAL issue still waits for, for the text as it stands on screen
    (the backend checks the same again and refuses a FINAL issue otherwise)."""
    out = []
    approvals = ws.statement_approvals()
    for v in review_views(fields):
        doc = v.get("source_document") or "the statement"
        if v.get("index") is None:
            out.append("%s: statement on record but not transcribed" % doc)
            continue
        if v.get("removed"):
            out.append("%s: the statement section was removed - restore it" % doc)
            continue
        text = str((edited or {}).get(v.get("key")) if (edited or {}).get(v.get("key")) is not None
                   else fields.get(v.get("key")) or "")
        approved, accepts, _ = approval_state(v, text, approvals)
        auto = v.get("verification") == "AUTO_VERIFIED" and text_sha(text) == v.get("translation_sha")
        if not text.strip():
            out.append("%s: the statement text is empty" % doc)
            continue
        if not (approved or auto):
            out.append("%s: English text not yet approved against the source" % doc)
        if v.get("content") == "INCOMPLETE" and not approved:
            out.append("%s: transcription incomplete" % doc)
        if MARKER_RE.search(text) and not (approved and accepts):
            out.append("%s: unreadable passages not resolved or accepted" % doc)
    return out


def _pages(view: dict) -> list:
    pages = []
    for x in re.split(r"[,\s]+", str(view.get("source_pages") or "")):
        a, _, b = x.partition("-")
        if a.strip().isdigit():
            pages += list(range(int(a), int(b if b.strip().isdigit() else a) + 1))
    if not pages and str(view.get("page_count") or "").isdigit():
        pages = list(range(1, int(view["page_count"]) + 1))
    return pages or [1]


def render(ctx) -> None:
    """The review panel for every statement on record (one block per maker)."""
    views = review_views(ctx.fields)
    st.markdown('<div class="field-label">Statement of Eyewitness — statement review</div>',
                unsafe_allow_html=True)
    if not views:
        st.caption("No statement is on record for this case. Nothing is printed between Quote and "
                   "Unquote unless a genuine statement exists.")
        return
    approvals = ws.statement_approvals()
    for v in views:
        doc = v.get("source_document") or "statement"
        with st.container(border=True):
            st.markdown(f"**{doc}** — pages {v.get('source_pages') or '?'} · "
                        f"{v.get('source_language') or 'language not stated'}")
            if v.get('classification'):
                st.caption(v['classification'] + ' · ' + str(v.get('representation') or ''))
                order = v.get('logical_page_order') or []
                if order:
                    st.caption('Logical source-page order: ' + ' → '.join(str(p) for p in order)
                               + ' (' + str(v.get('page_order_basis') or 'review required') + ')')
                if v.get('source_original_full'):
                    with st.expander('Complete original-language source segments'):
                        st.text(v['source_original_full'])
            if v.get("index") is None:
                st.warning("A statement is recorded in this document but its text has not been transcribed "
                           "and translated. The report shows the section with that status. Prepare the "
                           "narrative again, or type the complete statement from the source.")
                continue
            if v.get("removed"):
                st.warning("This statement's section was removed or emptied in the Builder. A genuine "
                           "statement is on record: a FINAL report waits until it is restored.")
            key, ikey = v.get("key"), v.get("intro_key")
            text = str(ctx.fields.get(key) or "")
            # attribution (a derived line: printed as composed until edited)
            intro = st.text_area("Attribution (who made the statement and when, as the statement records it)",
                                 value=str(ctx.fields.get(ikey) or ""), key=f"stmt_intro_{ikey}",
                                 height=80)
            ctx.edited[ikey] = intro
            left, right = st.columns(2)
            with left:
                # fetched only when asked for (a local render on the backend, never OCR)
                if st.toggle("Show the source pages", key=f"stmt_pages_{key}"):
                    for p in _pages(v):
                        png = ws.statement_page_image(doc, p, v.get("source_hash") or "")
                        if png and png[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1",
                                               b"\xff\xd8\xff\xdb", b"RIFF"):
                            st.image(png, caption=f"{doc} — page {p}", width="stretch")
                        else:
                            st.caption(f"Page {p} could not be shown.")
                st.text_area("Original transcription (as read from the source)",
                             value=v.get("transcription_original") or "", height=260,
                             key=f"stmt_orig_{key}", disabled=True)
            with right:
                new = st.text_area("English text printed between Quote and Unquote (edit to correct it "
                                   "against the source)", value=text, height=320, key=f"stmt_text_{key}")
            ctx.edited[key] = new
            approved, accepts, why = approval_state(v, new, approvals)
            auto = v.get("verification") == "AUTO_VERIFIED" and text_sha(new) == v.get("translation_sha")
            label, tone = _STATUS["HUMAN_APPROVED" if approved else "AUTO_VERIFIED" if auto
                                  else "PENDING_REVIEW"]
            (st.success if tone == "ok" else st.warning)(label)
            if why:
                st.caption("Earlier approval withdrawn: " + why + ".")
            markers = MARKER_RE.findall(new)
            spans = [s for s in (v.get("unreadable_spans") or []) if str(s).strip()]
            if markers or spans:
                st.caption("Unreadable / unclear passages: " + "; ".join(dict.fromkeys(markers + spans)))
            if v.get("missing_pages"):
                st.caption("Pages not transcribed: " + ", ".join(str(p) for p in v["missing_pages"]))
            fid = v.get("fidelity") or {}
            if fid:
                st.caption("Automated checks (evidence for your review, not a verification): coverage %s, "
                           "transcription %s, translation %s." % (
                               fid.get("complete_source_coverage"), fid.get("transcription_fidelity"),
                               fid.get("translation_fidelity")))
                for u in (fid.get("unverified") or [])[:8]:
                    st.caption(f"• not in the source text: {u.get('transcription')} "
                               f"(source reads: {u.get('source') or '—'})")
                for r in (fid.get("source_not_in_transcription") or [])[:6]:
                    st.caption(f"• source text not in the transcription: {r}")
                for f in (fid.get("structure") or [])[:8]:
                    st.caption(f"• full-statement check {f.get('code')}: {f.get('detail')}")
                for h in (fid.get("review_hints") or [])[:8]:
                    st.caption(f"• compare with the source image — {h.get('detail')}")
            if v.get("stale_summaries"):
                st.info("This statement's text differs from the one the narrative sections were written "
                        "from: review Circumstances / Nature & Extent / Observations / Cause of Loss, or "
                        "regenerate the narrative.")
            with st.form(f"stmt_approve_{key}"):
                who = st.text_input("Reviewed by", key=f"stmt_who_{key}")
                ok = st.checkbox("I compared this English text with every source page: it is the complete "
                                 "statement, faithfully translated, with nothing added or left out.",
                                 key=f"stmt_ok_{key}")
                acc = st.checkbox("The marked [illegible] / [unclear] passages are unreadable in the source "
                                  "and are accepted as marked.", key=f"stmt_acc_{key}") if markers else False
                if st.form_submit_button("Approve this translation"):
                    if not ok:
                        st.error("Confirm that you compared the text with the source pages.")
                    elif not str(who or "").strip():
                        st.error("State who reviewed it.")
                    elif not new.strip():
                        st.error("There is no statement text to approve.")
                    else:
                        ws.record_statement_approval(approval_record(v, new, who, acc))
                        st.rerun()
            if approved and st.button("Withdraw approval", key=f"stmt_withdraw_{key}", type="tertiary"):
                ws.withdraw_statement_approval(v.get("statement_id"))
                st.rerun()
