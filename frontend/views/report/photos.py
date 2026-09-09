"""frontend/views/report/photos.py — photographs for the report.

Everything uploaded to the case is printed; the renderer lays it out in a fixed
2 x 2 grid, identical in PDF and Word. This view uploads, lists and removes —
it does not decide anything about the layout.
"""
from __future__ import annotations

import streamlit as st

from services import workspace as ws
from services.workspace import save_overrides


def gallery() -> None:
    st.markdown('<div class="section-header">Photographs</div>',
                unsafe_allow_html=True)
    st.caption("Laid out by the report renderer in a fixed 2 × 2 grid, the same "
               "in PDF and Word. Everything here is included; on an FSR the "
               "first photo is also the page-1 photo.")

    uploaded = st.file_uploader("Upload photos (JPG/PNG, max 10 MB each)",
                                type=["jpg", "jpeg", "png"],
                                accept_multiple_files=True, key="photo_uploader")
    if uploaded:
        new = []
        for f in uploaded:
            sig = f"{f.name}:{f.size}"
            if sig not in st.session_state.rb_uploaded_sigs:
                st.session_state.rb_uploaded_sigs.add(sig)
                new.append(f)
        if new:
            with st.spinner(f"Uploading {len(new)} photo(s)…"):
                for f in new:
                    ws.upload_photo(f)
            st.rerun()

    photos = ws.list_photos()

    # Drop selections whose photo is no longer in the workspace.
    live = {p.get("id") for p in photos}
    selected = st.session_state.rb_selected_photos
    if selected:
        cleaned = [p for p in selected if p.get("id") in live]
        if len(cleaned) != len(selected):
            st.session_state.rb_selected_photos = cleaned
            save_overrides({"photos": cleaned})

    if not photos:
        st.markdown('<div class="empty"><div class="t">No photographs yet</div>'
                    '<div class="d">Site photographs are optional — the report '
                    'prints without them.</div></div>', unsafe_allow_html=True)
        return

    st.caption(f"{len(photos)} photo(s) in this case.")
    st.session_state.rb_selected_photos = list(photos)
    cols = st.columns(4)
    for i, ph in enumerate(photos):
        with cols[i % 4]:
            try:
                st.image(ws.photo_url(ph), use_container_width=True,
                         caption=ph.get("filename", "")[:30])
            except Exception:
                st.text(ph.get("filename", ""))
            if st.button("Remove", key=f"ph_del_{ph['id']}",
                         use_container_width=True):
                ws.delete_photo(ph["id"])
                fn = ph.get("filename", "")
                st.session_state.rb_uploaded_sigs = {
                    s for s in st.session_state.rb_uploaded_sigs
                    if not s.startswith(f"{fn}:")}
                st.session_state.rb_selected_photos = [
                    x for x in st.session_state.rb_selected_photos
                    if x["id"] != ph["id"]]
                save_overrides({"photos": st.session_state.rb_selected_photos})
                st.rerun()
