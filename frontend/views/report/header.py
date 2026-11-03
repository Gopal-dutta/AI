"""frontend/views/report/header.py — Common Information card + report header.

The Common Information card is the case's identity: the values the website API
supplies plus whatever extraction found. Ref No. is locked (it names the case).
Everything else is editable and syncs into rb_fields, which is what the payload
sends. Fields rendered here are marked so the section editor below does not
show them twice.
"""
from __future__ import annotations

import json

import streamlit as st

from services.workspace import save_overrides, upload_photo

COMMON_GRID = [
    [("ref_no", "Reference No.", True), ("insurer_claim_no", "Insurer Claim No.", False),
     ("policy_no", "Policy No.", False)],
    [("insurer", "Insurer (Name + Address)", False),
     ("insured", "Insured (Name + Address)", False)],
    [("type_of_policy", "Type of Policy", False), ("policy_period", "Policy Period", False)],
    [("appointed_by", "Appointed By", False),
     ("date_of_appointment", "Date of Appointment", False)],
    [("date_of_loss", "Date of Loss", False), ("location_of_loss", "Location of Loss", False)],
    [("date_of_survey", "Date of Survey", False),
     ("held_in_presence_of", "Held In Presence of", False)],
    [("md_intimated_loss", "Intimated Loss Amount", False),
     ("insured_claim_no", "Insured Claim No.", False),
     ("cause_of_loss_brief", "Cause of Loss", False)],
]

_MULTILINE = {"insured", "insurer", "appointed_by", "location_of_loss"}

_HEADER_LINKED = {"policy_no", "insurer_claim_no", "insured_claim_no", "insurer"}


def claim_choices(raw) -> tuple:
    """(status, [(claim no., associated policy no., source, reason)]) from the
    backend's `_claim_resolution` -- the candidates the surveyor selects from
    when claim numbers compete for this policy. Pure."""
    try:
        res = json.loads(raw) if str(raw or "").strip() else {}
    except (TypeError, ValueError):
        res = {}
    res = res if isinstance(res, dict) else {}
    rows = [(str(c.get("claim_no") or ""), str(c.get("policy_no") or "—"), str(c.get("source") or ""),
             str(c.get("reason") or "")) for c in res.get("candidates") or [] if isinstance(c, dict)]
    return str(res.get("status") or ""), rows


def _claim_conflict() -> bool:
    return claim_choices(st.session_state.rb_fields.get("_claim_resolution"))[0] == "conflict"


def common_information(ctx) -> None:
    api_f = st.session_state.api_fields or {}
    source = {}
    for row in COMMON_GRID:
        for k, _, _ in row:
            v = st.session_state.rb_fields.get(k, "")
            if not v and not (k == "insurer_claim_no" and _claim_conflict()):
                v = api_f.get(k, "")          # never pre-choose a competing claim number
            if v:
                source[k] = str(v)
    if not (source or api_f):
        return

    n = len([1 for row in COMMON_GRID for k, _, _ in row if source.get(k)])
    with st.expander(f"Common information — {n} case field(s)",
                     expanded=not bool(api_f)):
        _common_grid(ctx, source)


def _common_grid(ctx, source) -> None:
    for row in COMMON_GRID:
        cols = st.columns(len(row))
        for col, (key, label, locked) in zip(cols, row):
            ctx.common_rendered.add(key)
            with col:
                val = source.get(key, "")
                if key == "cause_of_loss_brief" and not val:
                    val = source.get("cause_of_loss_short", "")
                    if val:
                        ctx.common_rendered.add("cause_of_loss_short")
                if locked:
                    ref = val or st.session_state.api_job_no or ""
                    st.markdown(f'<span class="field-label">{label}'
                                f'<span class="locked-badge">locked</span></span>',
                                unsafe_allow_html=True)
                    st.text_input(label, value=ref, disabled=True,
                                  label_visibility="collapsed", key=f"cf_{key}")
                    st.session_state.rb_fields["ref_no"] = ref
                    st.session_state.rb_fields["akg_ref"] = ref
                    ctx.fields["ref_no"] = ctx.fields["akg_ref"] = ref
                    st.session_state.rb_header["ref_no"] = ref
                    continue
                st.markdown(f'<span class="field-label">{label}</span>',
                            unsafe_allow_html=True)
                if key == "insurer_claim_no":
                    pick = st.session_state.pop("_claim_pick", None)
                    if pick is not None:          # before the widget exists this run
                        st.session_state[f"cf_{key}"] = val = pick
                if key in _MULTILINE:
                    new = st.text_area(label, value=val, key=f"cf_{key}",
                                       height=max(68, val.count("\n") * 28 + 40),
                                       label_visibility="collapsed")
                else:
                    new = st.text_input(label, value=val, key=f"cf_{key}",
                                        label_visibility="collapsed")
                st.session_state.rb_fields[key] = new
                # ctx.fields is the map the section editor reads, and a field
                # rendered here is skipped down there — without this write the
                # editor would carry the PRE-edit value into the payload and
                # silently undo what was just typed.
                ctx.fields[key] = new
                if key in _HEADER_LINKED:
                    st.session_state.rb_header[key] = new
    ctx.common_rendered.update({"cause_of_loss_short", "akg_ref"})
    _claim_candidates()


def _claim_candidates() -> None:
    """Competing claim numbers for this policy: the surveyor picks one; the pick
    goes into the ONE claim-number widget above (never a second input)."""
    status, rows = claim_choices(st.session_state.rb_fields.get("_claim_resolution"))
    if status == "api_displayed" and rows:
        # Fire ILA: the case record's number prints; the documents' reading is listed, and
        # printing another number needs an authorised override (Case record values)
        st.warning("The documents state a different claim number for this policy. The case "
                   "record's number is printed; record an authorised override to print another.")
        for cn, pn, src, why in rows:
            st.caption(f"{cn} — policy {pn} — {src} — {why}")
        return
    if status != "conflict" or not rows:
        return
    st.warning("Claim numbers compete for this policy — select the one this report is for.")
    h = st.columns([2.2, 2.2, 2.4, 3.2, 1.2])
    for c, t in zip(h, ("Claim No.", "Associated Policy No.", "Source", "Reason / Relationship")):
        c.markdown(f"**{t}**")
    for i, (cn, pn, src, why) in enumerate(rows):
        c = st.columns([2.2, 2.2, 2.4, 3.2, 1.2])
        c[0].write(cn)
        c[1].write(pn)
        c[2].write(src)
        c[3].write(why)
        if c[4].button("Use", key=f"_claim_use_{i}"):
            st.session_state["_claim_pick"] = cn
            st.session_state.rb_fields["insurer_claim_no"] = cn
            st.session_state.rb_header["insurer_claim_no"] = cn
            save_overrides()
            st.rerun()


def _fallback_regarding(fields: dict) -> str:
    cause = fields.get("cause_of_loss_short", "") or ""
    dol = fields.get("date_of_loss", "") or ""
    insured = (fields.get("insured", "") or "").split("\n")[0]
    if not (cause or dol or insured):
        return ""
    parts = [p for p in (cause, f"on {dol}" if dol else "",
                         f"at {insured}" if insured else "") if p]
    return "Reported loss due to " + " ".join(parts)


def report_header(ctx) -> None:
    fields = ctx.fields
    api_f = st.session_state.api_fields or {}
    with st.expander("Report header — reference, regarding and page-1 brief",
                     expanded=not bool(api_f)):
        ai_ref = fields.get("akg_ref", "") or fields.get("ref_no", "")
        # `_regarding_full` is the Regarding block exactly as the report prints
        # it, composed by the backend. Seeding from `_regarding_line` (the AI
        # lead sentence alone) silently dropped the closing policy sentence
        # from every report: whatever is in this box is posted back as a header
        # override, and an override is printed verbatim.
        ai_regarding = (fields.get("_regarding_full", "")
                        or fields.get("_regarding_line", "")
                        or fields.get("regarding", "") or _fallback_regarding(fields))
        preview = []
        for lbl, val in (("Ref No", ai_ref),
                         ("Policy No", fields.get("policy_no", "")),
                         ("Insurer Claim No", fields.get("insurer_claim_no", "")),
                         ("Insured Claim No", fields.get("insured_claim_no", "Awaited")),
                         ("Insurer", (fields.get("insurer", "") or "").split("\n")[0][:60]),
                         ("Regarding", ai_regarding)):
            if val:
                preview.append(f"<b>{lbl}:</b> {val}")
        if preview:
            st.markdown(f'<div class="header-preview">{"<br>".join(preview)}</div>',
                        unsafe_allow_html=True)
            st.caption("Values from the Website API + AI extraction."
                       if api_f else "AI-extracted preview. Edit below to override.")

        if not api_f:
            c1, c2 = st.columns(2)
            st.session_state.rb_header["ref_no"] = c1.text_input(
                "Ref No. (leave blank to auto-extract)",
                value=st.session_state.rb_header.get("ref_no", ""),
                placeholder="e.g. AKG/DL/25-26/00523", key="hdr_ref_no")
            st.session_state.rb_header["date"] = c2.text_input(
                "Date (leave blank for today)",
                value=st.session_state.rb_header.get("date", ""),
                placeholder="e.g. 29/03/2026", key="hdr_date")

            if "policy_no" not in ctx.common_rendered:   # one widget per fact
                hdr_policy = st.text_input(
                    "Policy No.",
                    value=st.session_state.rb_header.get("policy_no", "")
                    or fields.get("policy_no", ""),
                    placeholder="AI-extracted policy number", key="hdr_policy_no")
                st.session_state.rb_header["policy_no"] = hdr_policy
                if hdr_policy:
                    fields["policy_no"] = hdr_policy

            h1, h2 = st.columns(2)
            if "insurer_claim_no" not in ctx.common_rendered:   # one widget per fact
                ins_claim = h1.text_input(
                    "Insurer Claim No.",
                    value=st.session_state.rb_header.get("insurer_claim_no", "")
                    or fields.get("insurer_claim_no", ""),
                    placeholder="e.g. OC-27-1101-4010-00000005 or Awaited",
                    key="hdr_insurer_claim_no")
                st.session_state.rb_header["insurer_claim_no"] = ins_claim
                if ins_claim:
                    fields["insurer_claim_no"] = ins_claim
            if "insured_claim_no" not in ctx.common_rendered:   # one widget per fact
                insd_claim = h2.text_input(
                    "Insured Claim No.",
                    value=st.session_state.rb_header.get("insured_claim_no", "")
                    or fields.get("insured_claim_no", "Awaited"),
                    placeholder="Awaited", key="hdr_insured_claim_no")
                st.session_state.rb_header["insured_claim_no"] = insd_claim
                if insd_claim:
                    fields["insured_claim_no"] = insd_claim

            if "insurer" not in ctx.common_rendered:   # one widget per fact
                hdr_insurer = st.text_area(
                    "Insurer (Name + Address) — shown in the report header above the title",
                    value=st.session_state.rb_header.get("insurer", "")
                    or fields.get("insurer", ""),
                    height=80, key="hdr_insurer")
                st.session_state.rb_header["insurer"] = hdr_insurer
                if hdr_insurer:
                    fields["insurer"] = hdr_insurer
        else:
            st.session_state.rb_header["date"] = st.text_input(
                "Date (leave blank for today)",
                value=st.session_state.rb_header.get("date", ""),
                placeholder="e.g. 29/03/2026", key="hdr_date")

        existing = st.session_state.rb_header.get("regarding", "")
        st.session_state.rb_header["regarding"] = st.text_area(
            "Regarding (edit the AI-generated text below or leave it as-is)",
            value=existing or ai_regarding,
            placeholder="Will auto-generate from cause/date/location if blank",
            height=120, key="hdr_regarding")

        fields["page1_survey_brief"] = st.text_area(
            "Page-1 Survey Brief (short summary shown after Regarding on page 1)",
            value=fields.get("page1_survey_brief", ""),
            placeholder="AI-generated on prefetch; edit freely.",
            height=150, key="hdr_page1_brief")
        st.session_state.rb_fields["page1_survey_brief"] = fields["page1_survey_brief"]

        st.markdown("**Page-1 photo** — printed on the first page of an FSR, "
                    "below the survey brief.")
        photo = st.file_uploader("Upload the first-page photo (JPG/PNG)",
                                 type=["jpg", "jpeg", "png"],
                                 accept_multiple_files=False, key="hdr_page1_photo")
        if photo is not None and st.session_state.get("_last_hdr_photo") != photo.name:
            st.session_state["_last_hdr_photo"] = photo.name
            up = upload_photo(photo)
            if up:
                rest = [p for p in st.session_state.rb_selected_photos
                        if p.get("id") != up.get("id")]
                st.session_state.rb_selected_photos = [up] + rest
                save_overrides({"photos": st.session_state.rb_selected_photos})
                st.success("Page-1 photo set.")
        if st.session_state.rb_selected_photos:
            first = st.session_state.rb_selected_photos[0]
            st.caption(f"Current page-1 photo: {first.get('filename', '(uploaded)')}")

    # Header values win over the section fields they mirror.
    for key in _HEADER_LINKED:
        v = st.session_state.rb_header.get(key, "")
        if v:
            fields[key] = v


def fire_report_header(ctx) -> None:
    """Fire ILA page-1 controls.

    The Fire renderer does not print the Engineering Regarding workflow or the
    Engineering page-1 survey brief, so the Builder must not ask for them.
    """
    fields = ctx.fields
    api_f = st.session_state.api_fields or {}
    with st.expander("Fire ILA first page - reference, date and claim details",
                     expanded=not bool(api_f)):
        ai_ref = fields.get("akg_ref", "") or fields.get("ref_no", "")
        preview = []
        for lbl, val in (("Ref No", ai_ref),
                         ("Policy No", fields.get("policy_no", "")),
                         ("Insurers' Claim No", fields.get("insurer_claim_no", "")),
                         ("Insurer", (fields.get("insurer", "") or "").split("\n")[0][:60]),
                         ("Insured", (fields.get("insured", "") or "").split("\n")[0][:60])):
            if val:
                preview.append(f"<b>{lbl}:</b> {val}")
        if preview:
            st.markdown(f'<div class="header-preview">{"<br>".join(preview)}</div>',
                        unsafe_allow_html=True)

        c1, c2 = st.columns(2)
        st.session_state.rb_header["ref_no"] = c1.text_input(
            "Ref No.",
            value=st.session_state.rb_header.get("ref_no", "") or ai_ref,
            placeholder="e.g. AKG/DL/26-27/09901", key="fire_hdr_ref_no")
        st.session_state.rb_header["date"] = c2.text_input(
            "Date (leave blank for today)",
            value=st.session_state.rb_header.get("date", ""),
            placeholder="dd-mm-yyyy", key="fire_hdr_date")

        # ONE widget per fact. A fact the Common information card already shows
        # is edited THERE (it writes rb_header itself): a second input here kept
        # its own stale widget state and wrote it back over the card's edit on
        # the same run -- the edit never reached the report.
        c3, c4 = st.columns(2)
        if "policy_no" not in ctx.common_rendered:
            st.session_state.rb_header["policy_no"] = c3.text_input(
                "Policy No.",
                value=st.session_state.rb_header.get("policy_no", "")
                or fields.get("policy_no", ""),
                key="fire_hdr_policy_no")
        if "insurer_claim_no" not in ctx.common_rendered:
            st.session_state.rb_header["insurer_claim_no"] = c4.text_input(
                "Insurers' Claim No.",
                value=st.session_state.rb_header.get("insurer_claim_no", "")
                or fields.get("insurer_claim_no", ""),
                placeholder="Awaited", key="fire_hdr_insurer_claim_no")
        if "insurer" not in ctx.common_rendered:
            st.session_state.rb_header["insurer"] = st.text_area(
                "Insurer (Name + Address)",
                value=st.session_state.rb_header.get("insurer", "")
                or fields.get("insurer", ""),
                height=80, key="fire_hdr_insurer")
        if {"policy_no", "insurer_claim_no", "insurer"} & ctx.common_rendered:
            st.caption("Policy No., Insurers' Claim No. and Insurer are edited in "
                       "Common information above.")

    for key in ("ref_no", "policy_no", "insurer_claim_no", "insurer"):
        v = st.session_state.rb_header.get(key, "")
        if v:
            fields[key] = v
    if st.session_state.rb_header.get("ref_no"):
        fields["akg_ref"] = st.session_state.rb_header["ref_no"]


def fire_fsr_report_header(ctx) -> None:
    """Bajaj General Fire FSR: the surveyor reference and the Survey Report Date (printed in both
    places the template asks for it). A blank date is the date of issue in India, fixed when the
    report is generated -- a saved revision keeps its own. The insurance company is the template's
    (Bajaj General Insurance Limited); every case-record value is edited in Common information."""
    fields = ctx.fields
    with st.expander("Survey report - reference and Survey Report Date", expanded=False):
        ai_ref = fields.get("akg_ref", "") or fields.get("ref_no", "")
        c1, c2 = st.columns(2)
        st.session_state.rb_header["ref_no"] = c1.text_input(
            "Surveyor Reference Number",
            value=st.session_state.rb_header.get("ref_no", "") or ai_ref,
            placeholder="e.g. AKG/DL/26-27/09901", key="fsr_hdr_ref_no")
        st.session_state.rb_header["date"] = c2.text_input(
            "Survey Report Date (leave blank for the date of issue)",
            value=st.session_state.rb_header.get("date", ""),
            placeholder="dd-mm-yyyy", key="fsr_hdr_date")
        st.caption("Insurance Company prints as Bajaj General Insurance Limited (this template).")
    if st.session_state.rb_header.get("ref_no"):
        fields["ref_no"] = fields["akg_ref"] = st.session_state.rb_header["ref_no"]
