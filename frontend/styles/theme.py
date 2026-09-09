"""frontend/styles/theme.py — the single stylesheet + design tokens.

Injected once per rerun from app.py. No view emits its own <style> block, so a
visual change is made in exactly one place.

Design direction (2026-09-05 redesign): calm, professional, document-centric.
A light neutral canvas, one accent colour used only for the primary action /
active navigation / selected state, muted semantic colours for status, a system
UI font stack, generous but not wasteful spacing, and almost no chrome.
"""
from __future__ import annotations

import streamlit as st

# ── Design tokens ────────────────────────────────────────────────────────────
# Mirrored in Python so components can compose inline styles from the same
# values instead of inventing new ones.
TOKENS = {
    "bg":            "#FAFAF9",
    "surface":       "#FFFFFF",
    "surface_2":     "#F5F5F4",
    "surface_3":     "#EFEEEC",
    "border":        "#E7E5E4",
    "border_strong": "#D6D3D1",
    "text":          "#1C1917",
    "text_2":        "#57534E",
    "text_3":        "#6F6A65",
    "accent":        "#0E6E7A",
    "accent_hover":  "#0A545E",
    "accent_soft":   "#E2F2F4",
    "ok":            "#2F7A4F",
    "ok_soft":       "#E9F4ED",
    "warn":          "#9A5B06",
    "warn_soft":     "#FDF3E2",
    "err":           "#B42318",
    "err_soft":      "#FDECEA",
}

CSS = """
:root {
  --bg:#FAFAF9; --surface:#FFFFFF; --surface-2:#F5F5F4; --surface-3:#EFEEEC;
  --border:#E7E5E4; --border-strong:#D6D3D1;
  --text:#1C1917; --text-2:#57534E; --text-3:#6F6A65;
  --accent:#0E6E7A; --accent-hover:#0A545E; --accent-soft:#E2F2F4;
  --ok:#2F7A4F; --ok-soft:#E9F4ED;
  --warn:#9A5B06; --warn-soft:#FDF3E2;
  --err:#B42318; --err-soft:#FDECEA;
  --r:10px; --r-sm:7px; --r-lg:14px;
  --font:-apple-system,BlinkMacSystemFont,"Segoe UI Variable Text","Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
}

/* Base */
html, body, [class*="css"], .stMarkdown, input, textarea, button, select,
[data-testid="stWidgetLabel"] {
  font-family: var(--font) !important;
  -webkit-font-smoothing: antialiased;
}
.stApp { background: var(--bg); color: var(--text); }
#MainMenu, footer { visibility: hidden; height: 0; }
header[data-testid="stHeader"] { background: transparent; height: 2.2rem; }
.block-container {
  padding-top: 1.1rem !important; padding-bottom: 4.5rem !important;
  max-width: 1180px;
}
@media (min-width: 1700px) { .block-container { max-width: 1320px; } }
p, li, .stMarkdown { color: var(--text); font-size: 14.5px; line-height: 1.62; }
p.eyebrow, p.cat-head { margin: 0 !important; }
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p, small {
  color: var(--text-3) !important; font-size: 12.5px !important;
  /* Streamlit dims every st.caption with opacity:.6, which multiplies whatever
     colour is set here and drops helper text to ~3:1 on every surface in the
     app. Muting is the token's job; opacity is not a colour. */
  opacity: 1 !important;
}
h1 { font-size: 27px !important; font-weight: 640 !important; letter-spacing: -.02em; }
h2 { font-size: 21px !important; font-weight: 620 !important; letter-spacing: -.01em; }
h3 { font-size: 17px !important; font-weight: 620 !important; }
h4 { font-size: 15px !important; font-weight: 620 !important; }
hr { border-color: var(--border) !important; margin: .85rem 0 !important; }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
:focus-visible { outline: 2px solid var(--accent) !important; outline-offset: 2px; }
::selection { background: rgba(14,110,122,.20); color: var(--text); }
* { scrollbar-width: thin; scrollbar-color: var(--border-strong) transparent; }
*::-webkit-scrollbar { width: 9px; height: 9px; }
*::-webkit-scrollbar-thumb { background: var(--border-strong); border-radius: 99px;
  border: 2px solid transparent; background-clip: content-box; }
*::-webkit-scrollbar-track { background: transparent; }

/* Page head */
.page-head { display:flex; align-items:flex-end; justify-content:space-between;
  gap:16px; margin: 2px 0 14px; }
.page-title { font-size:24px; font-weight:640; letter-spacing:-.02em; color:var(--text);
  line-height:1.3; }
.page-sub   { font-size:13px; color:var(--text-3); line-height:1.45; padding-top:2px; }
.eyebrow { font-size:11px; font-weight:700; letter-spacing:.09em; line-height:1.4;
  text-transform:uppercase; color:var(--text-3); margin:0; padding: 12px 0 5px; }

/* Sidebar — dark cyan, keyed to the welcome artwork.
   Its own token set, so the light canvas of Chat/Report is untouched. */
[data-testid="stSidebar"] {
  /* Measured against the LIGHTEST band of the sidebar gradient (#064A50),
     not against its darkest: a token only counts as readable where the
     surface is palest. s-text 8.8:1, s-text-2 5.8:1, s-text-3 5.3:1. */
  --s-text:#EAF7F9; --s-text-2:#A9CBD4; --s-text-3:#9CC2CC;
  --s-line:rgba(150,225,235,.20); --s-line-2:rgba(150,225,235,.36);
  --s-fill:rgba(255,255,255,.07); --s-fill-2:rgba(255,255,255,.14);
  --s-accent:#2DE2CE;
  --brand-h:66px; --brand-mark:52px; --brand-name:19px;
  background: linear-gradient(178deg,#072235 0%,#063240 52%,#064A50 100%) !important;
  border-right: 1px solid rgba(45,226,206,.22);
  width: 296px !important;
}
[data-testid="stSidebar"] > div:first-child { padding-top: .55rem; }
[data-testid="stSidebar"] * { color: var(--s-text); }
[data-testid="stSidebar"] hr {
  margin: .5rem 0 !important; border-color: var(--s-line) !important;
}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"] { gap: .28rem; }
/* The sidebar's vertical block is a flex column. Its children shrink when the
   content is taller than the column, and a button's min-height stops it from
   shrinking — so the labels between the buttons were squeezed to a few pixels
   and the buttons drew over them. Labels must not shrink either. */
[data-testid="stSidebar"] [data-testid="stElementContainer"],
[data-testid="stSidebar"] [data-testid="stVerticalBlock"] > div { flex-shrink: 0; }
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p { color: var(--s-text-3) !important; }
[data-testid="stSidebar"] [data-testid="stExpander"] {
  background: var(--s-fill) !important; border: 1px solid var(--s-line) !important;
}
[data-testid="stSidebar"] [data-testid="stExpander"] summary { color: var(--s-text-2) !important; }
[data-testid="stSidebar"] [data-testid="stMetric"] {
  background: var(--s-fill) !important; border-color: var(--s-line) !important;
}
[data-testid="stSidebar"] [data-testid="stMetricLabel"] p { color: var(--s-text-3) !important; }
[data-testid="stSidebar"] [data-testid="stMetricValue"] { color: var(--s-text) !important; }

/* Sidebar labels.
   MEASURED in the browser, not assumed. Two facts drive this block:
     * Streamlit's own stylesheet targets the sidebar's markdown paragraphs
       more specifically than a bare class, so the label typography needs
       !important or it renders at 16px/25.6px;
     * Streamlit puts an INLINE height on the element container, computed from
       what it measured — 9.6px here — so a taller paragraph spilled out of its
       own container and drew over the widget below it.
   A min-height in px is the one thing that beats an inline height, so the
   labels reserve their space that way and the section spacing is a margin on
   the container, which is a flex item and is honoured. */
.side-label, .side-day, .side-empty {
  display:block !important; box-sizing:border-box !important;
  margin:0 !important; padding:0 2px !important; color: var(--s-text-3) !important;
}
.side-label {
  font-size:10.5px !important; line-height:16px !important;
  font-weight:700 !important; letter-spacing:.09em; text-transform:uppercase;
}
.side-day { font-size:10.5px !important; line-height:15px !important;
  font-weight:600 !important; }
.side-empty { font-size:12.5px !important; line-height:17px !important; }

[data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.side-label) {
  min-height: 18px !important; margin: 13px 0 3px !important;
}
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.side-day) {
  min-height: 17px !important; margin: 9px 0 2px !important;
}
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.side-empty) {
  min-height: 54px !important; margin: 4px 0 6px !important;
}

.brand { display:flex; align-items:center; gap:13px; padding: 4px 2px 6px; }
.brand .mark {
  width:var(--brand-mark); height:var(--brand-mark); border-radius:13px;
  flex:0 0 var(--brand-mark);
  background: var(--s-accent); color:#04262B; font-weight:800; font-size:17px;
  display:flex; align-items:center; justify-content:center; letter-spacing:.02em;
}
.brand .logo {
  width:var(--brand-mark); height:var(--brand-mark); flex:0 0 var(--brand-mark);
  border-radius:13px; object-fit:contain;
  background:#fff; border:1px solid var(--s-line-2); padding:4px;
  box-shadow: 0 4px 14px rgba(0,0,0,.28);
}
.brand .name {
  font-size:var(--brand-name) !important; font-weight:700 !important;
  color:var(--s-text) !important; line-height:1.18; letter-spacing:-.012em;
  white-space:nowrap;
}
.brand .sub  {
  font-size:11px !important; color:var(--s-accent) !important; letter-spacing:.13em;
  text-transform:uppercase; margin-top:4px; font-weight:650 !important;
  white-space:nowrap;
}
/* The brand is the way Home. A transparent button is laid over the block
   above it, so the mark and the name are one click target and the artwork is
   not drawn twice. Streamlit gives the container the .st-key-<key> class. */
.st-key-brand_click {
  margin-top: calc(-1 * var(--brand-h)) !important; height: var(--brand-h);
  position:relative; z-index:6;
}
.st-key-nav_brand_home button {
  width:100%; height:var(--brand-h); min-height:var(--brand-h) !important;
  background: transparent !important; border:1px solid transparent !important;
  color: transparent !important; border-radius:14px !important;
  padding:0 !important; box-shadow:none !important;
}
.st-key-nav_brand_home button:hover {
  background: rgba(255,255,255,.08) !important;
  border-color: var(--s-line) !important;
}
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.brand) {
  min-height: var(--brand-h) !important; margin-bottom: 12px !important;
}

/* Buttons */
.stButton button, .stDownloadButton button, .stFormSubmitButton button {
  border-radius: var(--r-sm) !important;
  font-weight: 550 !important; font-size: 13.5px !important;
  border: 1px solid var(--border-strong) !important;
  background: var(--surface) !important; color: var(--text) !important;
  padding: .38rem .85rem !important; min-height: 34px;
  box-shadow: none !important; transition: background .14s, border-color .14s;
}
.stButton button:hover, .stDownloadButton button:hover,
.stFormSubmitButton button:hover {
  background: var(--surface-2) !important; border-color: var(--text-3) !important;
  color: var(--text) !important;
}
.stButton button[kind="primary"], .stDownloadButton button[kind="primary"],
.stFormSubmitButton button[kind="primary"] {
  background: var(--accent) !important; color: #fff !important;
  border-color: var(--accent) !important;
}
.stButton button[kind="primary"]:hover, .stDownloadButton button[kind="primary"]:hover,
.stFormSubmitButton button[kind="primary"]:hover {
  background: var(--accent-hover) !important; border-color: var(--accent-hover) !important;
  color: #fff !important;
}
.stButton button[kind="tertiary"] {
  border-color: transparent !important; background: transparent !important;
  color: var(--text-2) !important; padding: .3rem .5rem !important;
}
.stButton button[kind="tertiary"]:hover {
  background: var(--surface-2) !important; color: var(--text) !important;
}
.stButton button:disabled, .stDownloadButton button:disabled,
.stFormSubmitButton button:disabled {
  opacity: 1 !important; color: var(--text-3) !important;
  background: var(--surface-2) !important; border-color: var(--border) !important;
}
.stButton button:disabled * { color: inherit !important; }

/* Sidebar buttons read as list rows, not controls.
   LAYOUT ONLY. This block used to set colours too - in the LIGHT canvas tokens
   (--text-2 = #57534E) plus a #EDECE8 hover, left over from when the sidebar
   was light. They were invisible only because the dark block further down
   happened to be declared later. Colour for the sidebar is stated once, there,
   in the --s-* tokens; two colour definitions for one control is how a
   surface silently reverts. */
[data-testid="stSidebar"] .stButton button {
  text-align:left !important; justify-content:flex-start !important;
  padding: .32rem .55rem !important; min-height: 31px; font-weight: 500 !important;
}
/* The sidebar's own accent is the cyan, not the app's blue — otherwise the
   selected case and the active tool read as two different systems. */
[data-testid="stSidebar"] .stButton button[kind="primary"] {
  background: var(--s-accent) !important; color:#04262B !important;
  border-color: var(--s-accent) !important; font-weight: 650 !important;
  justify-content:center !important; text-align:center !important;
}
[data-testid="stSidebar"] .stButton button[kind="primary"]:hover {
  background: #46F0DD !important; color:#04262B !important;
}

/* Inputs */
.stTextInput input, .stTextArea textarea, .stNumberInput input,
[data-baseweb="select"] > div {
  background: var(--surface) !important; color: var(--text) !important;
  border: 1px solid var(--border-strong) !important;
  border-radius: var(--r-sm) !important; font-size: 13.5px !important;
}
.stTextArea textarea { line-height: 1.6 !important; }
.stTextInput input:focus, .stTextArea textarea:focus {
  border-color: var(--accent) !important;
  box-shadow: 0 0 0 3px rgba(14,110,122,.15) !important;
}
.stTextInput input::placeholder, .stTextArea textarea::placeholder {
  color: var(--text-3) !important; -webkit-text-fill-color: var(--text-3) !important;
}
.stTextInput input:disabled, .stTextArea textarea:disabled {
  background: var(--surface-2) !important; color: var(--text-2) !important;
  -webkit-text-fill-color: var(--text-2) !important;
}
[data-testid="stWidgetLabel"] p { font-size: 12.5px !important;
  color: var(--text-2) !important; font-weight: 500 !important; }

/* Multiselect tags. BaseWeb paints these white-on-grey, and they appear both
   in the dark room and in the light popovers Streamlit portals onto <body> -
   so this is stated once, in tokens, and is correct on either surface. */
[data-baseweb="tag"] {
  background: var(--accent-soft) !important; color: var(--text) !important;
  border: 1px solid var(--border-strong) !important;
}
[data-baseweb="tag"] span, [data-baseweb="tag"] div, [data-baseweb="tag"] svg {
  color: var(--text) !important; -webkit-text-fill-color: currentColor !important;
  fill: currentColor !important;
}

/* Tabs */
[data-baseweb="tab-list"] {
  gap: 2px !important; background: transparent !important;
  border-bottom: 1px solid var(--border) !important; padding-bottom: 0 !important;
}
[data-baseweb="tab"] {
  height: 38px !important; padding: 0 13px !important;
  font-size: 13.5px !important; font-weight: 520 !important;
  color: var(--text-3) !important; background: transparent !important;
  border-radius: 0 !important;
}
[data-baseweb="tab"]:hover { color: var(--text) !important; background: transparent !important; }
[data-baseweb="tab"][aria-selected="true"] { color: var(--accent) !important;
  font-weight: 600 !important; }
[data-baseweb="tab-highlight"] { background: var(--accent) !important; height: 2px !important; }
[data-baseweb="tab-border"] { display: none !important; }

/* Expander */
[data-testid="stExpander"] {
  border: 1px solid var(--border) !important; border-radius: var(--r) !important;
  background: var(--surface) !important; box-shadow: none !important;
}
[data-testid="stExpander"] summary { font-size: 13.5px !important;
  font-weight: 550 !important; color: var(--text) !important; }
[data-testid="stExpander"] summary:hover { color: var(--accent) !important; }

/* Alerts */
[data-testid="stAlert"] {
  border-radius: var(--r) !important; border: 1px solid var(--border) !important;
  font-size: 13.5px !important;
}

/* Progress */
[data-testid="stProgress"] > div > div > div > div { background: var(--accent) !important; }
[data-testid="stProgress"] > div > div > div { background: var(--surface-3) !important;
  border-radius: 99px; height: 5px !important; }

/* Chat */
[data-testid="stChatMessage"] {
  background: transparent !important; padding: .3rem 0 .8rem !important;
  border: none !important;
}
[data-testid="stChatMessage"] .stMarkdown { font-size: 14.5px; line-height: 1.68; }
[data-testid="stChatInput"] {
  border: 1px solid var(--border-strong) !important; border-radius: var(--r-lg) !important;
  background: var(--surface) !important; box-shadow: 0 1px 3px rgba(28,25,23,.05) !important;
}
[data-testid="stChatInput"]:focus-within {
  border-color: var(--accent) !important; box-shadow: 0 0 0 3px rgba(14,110,122,.15) !important;
}
[data-testid="stChatInput"] textarea { font-size: 14.5px !important; }
[data-testid="stBottomBlockContainer"] { background: var(--bg) !important;
  padding-bottom: .85rem; }

/* Case header */
.case-head {
  display:flex; align-items:center; gap:13px; flex-wrap:wrap;
  padding: 9px 13px; margin-bottom: 10px;
  background: var(--surface); border: 1px solid var(--border); border-radius: var(--r);
}
.case-head .ref { font-size: 14px; font-weight: 640; color: var(--text);
  letter-spacing:-.01em; }
.case-head .who { font-size: 12.5px; color: var(--text-2); }
.case-head .spacer { flex: 1 1 auto; }

/* Pills */
.pill {
  display:inline-flex; align-items:center; gap:5px;
  font-size: 11.5px; font-weight: 550; padding: 2px 8px; border-radius: 99px;
  border: 1px solid var(--border); background: var(--surface-2); color: var(--text-2);
  white-space: nowrap; margin-right: 5px;
}
.pill-ok   { background: var(--ok-soft);   border-color:#CFE6D9; color: var(--ok); }
.pill-warn { background: var(--warn-soft); border-color:#F0DFBC; color: var(--warn); }
.pill-err  { background: var(--err-soft);  border-color:#F3CFCB; color: var(--err); }
.pill-info { background: var(--accent-soft); border-color:#BFE0E4; color: var(--accent); }
.pill .dot { width:6px; height:6px; border-radius:99px; background: currentColor; flex:0 0 6px; }

/* Cards / rows */
.card { background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--r); padding: 13px 15px; margin-bottom: 9px; }
.row { display:flex; align-items:center; gap:12px;
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--r); padding: 9px 13px; margin-bottom: 6px; }
.row .icon { width:30px; height:30px; border-radius:8px; flex:0 0 30px;
  background: var(--surface-2); border:1px solid var(--border);
  display:flex; align-items:center; justify-content:center; font-size:13px;
  font-weight:650; color: var(--text-2); }
.row .title { font-size: 13.5px; font-weight: 560; color: var(--text);
  overflow-wrap:anywhere; }
.row .meta  { font-size: 12px; color: var(--text-3); margin-top: 1px; }
.row .grow  { flex: 1 1 auto; min-width: 0; }

/* Stat strip */
.stat-row { display:flex; gap:9px; flex-wrap:wrap; margin: 4px 0 12px; }
.stat { flex:1 1 150px; background: var(--surface); border:1px solid var(--border);
  border-radius: var(--r); padding: 10px 13px; }
.stat .k { font-size:11px; font-weight:650; letter-spacing:.06em; text-transform:uppercase;
  color: var(--text-3); }
.stat .v { font-size:22px; font-weight:640; color: var(--text); line-height:1.25;
  margin-top:2px; }
.stat .m { font-size:11.5px; color: var(--text-3); }

/* Report editor */
.section-header {
  font-size: 12.5px; font-weight: 680; letter-spacing:.05em; text-transform: uppercase;
  color: var(--text-2); padding: 10px 0 6px; margin: 0;
  border-bottom: 1px solid var(--border); line-height:1.4;
}
.field-label { font-size: 12.5px; font-weight: 560; color: var(--text-2);
  line-height:1.45; padding: 6px 0 2px; }
/* The read-only value under a .field-label. It used to be an inline colour in
   the component, which pinned it to the LIGHT canvas token and left it at
   1.9:1 on the dark case room. A class takes the token of whatever surface it
   is standing on. */
.field-value { font-size: 13px; color: var(--text); padding: 2px 0 8px;
  line-height: 1.5; white-space: pre-wrap; overflow-wrap: anywhere; }
.locked-badge { font-size:10px; font-weight:650; letter-spacing:.04em; color: var(--text-3);
  border:1px solid var(--border); border-radius:5px; padding:1px 5px; margin-left:5px; }
.header-preview { background: var(--surface-2); border:1px solid var(--border);
  border-radius: var(--r-sm); padding: 10px 12px; font-size: 12.5px;
  color: var(--text-2); line-height:1.7; }

/* Evidence / source */
.evidence { background: var(--surface-2); border: 1px solid var(--border);
  border-radius: var(--r-sm); padding: 9px 11px; margin-bottom: 7px;
  font-size: 12.5px; color: var(--text-2); line-height: 1.55; overflow-wrap:anywhere; }
/* Why a candidate was held back - secondary to the name above it, but it is
   the reason the surveyor is being asked to decide, so it stays readable. */
.evidence-why { color: var(--text-3); }
.src-line { font-size: 12.5px; color: var(--text-2); padding: 3px 0; }

/* Selected vs candidate */
.chip-sel { display:block; font-size:12.5px; line-height:1.5; color: var(--text);
  background: var(--ok-soft); border:1px solid #CFE6D9; border-radius: var(--r-sm);
  padding: 5px 9px; overflow-wrap:anywhere; }
.chip-cand { display:inline-block; font-size:11.5px; font-weight:550; color: var(--text-2);
  background: var(--surface-2); border:1px solid var(--border); border-radius: 99px;
  padding: 2px 9px; margin: 0 5px 5px 0; }
.cat-head { font-size:11px; font-weight:700; letter-spacing:.08em; text-transform:uppercase;
  color: var(--text-3); margin:0; padding: 2px 0 6px; line-height:1.4; }
.cat-count { font-size:12.5px; font-weight:600; color: var(--text-2); }

/* Empty / hero */
.hero { text-align:center; padding: 4vh 0 2vh; }
.hero h1 { font-size: 25px !important; font-weight: 620 !important; color: var(--text);
  margin-bottom: 6px; letter-spacing: -.02em; }
.hero p { font-size: 14px; color: var(--text-3); max-width: 500px; margin: 0 auto; }
.empty { border: 1px dashed var(--border-strong); border-radius: var(--r-lg);
  padding: 24px; text-align:center; background: var(--surface); }
.empty .t { font-size: 14.5px; font-weight: 600; color: var(--text); }
.empty .d { font-size: 13px; color: var(--text-3); margin-top: 4px; }

/* Banners */
.banner { border-radius: var(--r); padding: 9px 12px; font-size: 13px;
  border: 1px solid var(--border); margin-bottom: 9px; }
.banner-err  { background: var(--err-soft);  border-color:#F3CFCB; color: var(--err); }
.banner-warn { background: var(--warn-soft); border-color:#F0DFBC; color: var(--warn); }
.banner-ok   { background: var(--ok-soft);   border-color:#CFE6D9; color: var(--ok); }

/* Report preview */
.pv { background: var(--surface); border:1px solid var(--border); border-radius: var(--r-lg);
  padding: 24px 28px; }
.pv-sec { font-size: 12px; font-weight: 700; letter-spacing:.06em; line-height:1.4;
  text-transform: uppercase; color: var(--accent); margin: 0;
  border-bottom: 1px solid var(--border); padding: 18px 0 5px; }
.pv .kv { display:flex; gap:14px; padding: 5px 0; border-bottom: 1px solid var(--surface-3); }
.pv .kv .k { flex: 0 0 220px; font-size:12.5px; font-weight:600; color: var(--text-2); }
.pv .kv .v { flex:1 1 auto; font-size:13px; color: var(--text); white-space: pre-wrap;
  overflow-wrap:anywhere; }

/* Uploader */
[data-testid="stFileUploaderDropzone"] {
  background: var(--surface) !important; border: 1.5px dashed var(--border-strong) !important;
  border-radius: var(--r) !important;
}
[data-testid="stFileUploaderDropzone"]:hover { border-color: var(--accent) !important;
  background: var(--accent-soft) !important; }

/* Metric */
[data-testid="stMetric"] { background: var(--surface); border:1px solid var(--border);
  border-radius: var(--r); padding: 8px 11px; }
[data-testid="stMetricLabel"] p { font-size: 11px !important; color: var(--text-3) !important;
  text-transform: uppercase; letter-spacing:.05em; font-weight:650 !important; }
[data-testid="stMetricValue"] { font-size: 18px !important; color: var(--text) !important; }

/* Misc */
.stCheckbox p, .stRadio p { font-size: 13.5px !important; }
[data-testid="stImageContainer"] img { border-radius: var(--r-sm);
  border:1px solid var(--border); }
/* --- Sidebar: case-number input ----------------------------------------- */
.st-key-side_caseno .stTextInput input,
.st-key-side_search .stTextInput input {
  background: rgba(255,255,255,.10) !important;
  border: 1px solid var(--s-line-2) !important;
  color: var(--s-text) !important;
}
.st-key-side_caseno .stTextInput input {
  font-size: 13.5px !important; padding: .48rem .65rem !important;
}
.st-key-side_search .stTextInput input {
  font-size: 12.5px !important; padding: .34rem .58rem !important;
}
/* Same BaseWeb white root element as in the room - here it is cleared so the
   .st-key-* rule above supplies the ground. */
[data-testid="stSidebar"] [data-baseweb="input"],
[data-testid="stSidebar"] [data-baseweb="base-input"],
[data-testid="stSidebar"] [data-testid="stTextInputRootElement"],
[data-testid="stSidebar"] [data-testid="stTextAreaRootElement"],
[data-testid="stSidebar"] [data-testid="stTextInputRootElement"] > div,
[data-testid="stSidebar"] [data-testid="stTextAreaRootElement"] > div,
[data-testid="stSidebar"] [data-baseweb="select"] > div {
  background: transparent !important; border-color: var(--s-line-2) !important;
}
[data-testid="stSidebar"] .stTextInput input::placeholder,
[data-testid="stSidebar"] .stTextInput input::-webkit-input-placeholder {
  color: var(--s-text-3) !important; -webkit-text-fill-color: var(--s-text-3) !important;
}
[data-testid="stSidebar"] .stTextInput input:focus {
  border-color: var(--s-accent) !important;
  box-shadow: 0 0 0 3px rgba(45,226,206,.18) !important;
}

/* --- Sidebar: case list -------------------------------------------------- */
/* Translucent rows, not solid blue blocks. A left rail marks the open case. */
.st-key-side_cases .stButton button, [class*="st-key-side_case_"] button {
  background: var(--s-fill) !important;
  border: 1px solid var(--s-line) !important;
  border-left: 3px solid transparent !important;
  color: var(--s-text-2) !important; font-weight: 500 !important;
  font-size: 12.5px !important; letter-spacing: .01em;
  padding: .34rem .6rem !important; min-height: 32px;
  text-align: left !important; justify-content: flex-start !important;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.st-key-side_cases .stButton button:hover,
[class*="st-key-side_case_"] button:hover {
  background: var(--s-fill-2) !important; border-color: var(--s-line-2) !important;
  border-left-color: var(--s-line-2) !important; color: var(--s-text) !important;
}
.st-key-side_cases .stButton button[kind="primary"],
[class*="st-key-side_case_"] button[kind="primary"] {
  background: rgba(45,226,206,.17) !important; color: #C4F8EF !important;
  border-color: rgba(45,226,206,.36) !important;
  border-left-color: var(--s-accent) !important;
  font-weight: 620 !important; justify-content: flex-start !important;
  text-align: left !important;
}
.st-key-side_cases .stButton button[kind="primary"]:hover,
[class*="st-key-side_case_"] button[kind="primary"]:hover {
  background: rgba(45,226,206,.26) !important; color: #E4FFFA !important;
}
.st-key-side_cases .stButton button:disabled,
[class*="st-key-side_case_"] button:disabled {
  opacity: 1 !important; color: var(--s-text-3) !important;
  background: transparent !important;
}

/* --- Sidebar: TOOLS navigation - real buttons, not text ------------------ */
/* Every sidebar button reads on the dark ground; the specific blocks below
   then differentiate the case list and the tools. */
[data-testid="stSidebar"] .stButton button {
  background: var(--s-fill) !important; border-color: var(--s-line-2) !important;
  color: var(--s-text) !important;
}
[data-testid="stSidebar"] .stButton button:hover {
  background: var(--s-fill-2) !important; border-color: var(--s-accent) !important;
}
.st-key-side_tools .stButton button {
  font-weight: 560 !important; font-size: 13px !important;
  min-height: 38px; padding: .42rem .7rem !important;
  text-align: left !important; justify-content: flex-start !important;
}
.st-key-side_tools .stButton button[kind="primary"] {
  background: var(--s-accent) !important; color: #04262B !important;
  border-color: var(--s-accent) !important; font-weight: 700 !important;
  text-align: left !important; justify-content: flex-start !important;
}
.st-key-side_tools .stButton button[kind="primary"]:hover {
  background: #46F0DD !important; border-color: #46F0DD !important;
  color: #04262B !important;
}
/* Re-asserted AFTER the blanket rule above, which would otherwise repaint the
   brand's click target as an ordinary white button on top of the wordmark. */
[data-testid="stSidebar"] .st-key-nav_brand_home button {
  background: transparent !important; border-color: transparent !important;
  color: transparent !important; -webkit-text-fill-color: transparent !important;
  box-shadow: none !important;
}
[data-testid="stSidebar"] .st-key-nav_brand_home button:hover {
  background: rgba(255,255,255,.08) !important;
  border-color: var(--s-line) !important;
}
/* The label of a filled sidebar control. `[data-testid="stSidebar"] *` above
   colours every descendant, and Streamlit draws a button's label in a <p>
   inside it - so the active tool read as near-white on cyan (1.5:1) while the
   button element itself was correctly set to #04262B. The label must inherit
   from the control it sits in. */
[data-testid="stSidebar"] .stButton button *,
[data-testid="stSidebar"] .stDownloadButton button * {
  color: inherit !important; -webkit-text-fill-color: currentColor !important;
}
[data-testid="stSidebar"] .st-key-nav_brand_home button * {
  color: transparent !important; -webkit-text-fill-color: transparent !important;
}
/* The sidebar never redefines --text-3, so the shared placeholder rule was
   picking the LIGHT canvas value (#8B8681) on the dark gradient. */
[data-testid="stSidebar"] .stTextInput input::placeholder,
[data-testid="stSidebar"] .stTextArea textarea::placeholder {
  color: var(--s-text-3) !important; -webkit-text-fill-color: var(--s-text-3) !important;
}
[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p { color: var(--s-text-2) !important; }
[data-testid="stSidebar"] [data-testid="stTooltipIcon"] svg { fill: var(--s-text-3) !important; }

/* Streamlit's own header sits on the dark ground of every page but takes its
   colour from the light theme in config.toml, so "Deploy", the run indicator
   and the ⋮ menu button rendered at ~1:1. The menu itself is a portal on
   <body> and stays light on purpose - this is the bar only. */
[data-testid="stHeader"] [data-testid="stToolbar"],
[data-testid="stHeader"] [data-testid="stToolbarActions"],
[data-testid="stHeader"] [data-testid="stStatusWidget"],
[data-testid="stHeader"] [data-testid="stAppDeployButton"],
[data-testid="stHeader"] [data-testid="stMainMenu"] { color: #EAF7F9 !important; }
[data-testid="stHeader"] [data-testid="stToolbar"] *,
[data-testid="stHeader"] [data-testid="stStatusWidget"] * {
  color: inherit !important; -webkit-text-fill-color: currentColor !important;
}
[data-testid="stHeader"] [data-testid="stToolbar"] svg,
[data-testid="stHeader"] [data-testid="stSidebarCollapseButton"] svg {
  fill: #EAF7F9 !important; color: #EAF7F9 !important;
}
[data-testid="stHeader"] [data-testid="stToolbar"] button:hover {
  background: rgba(255,255,255,.12) !important;
}

/* --- Welcome screen -----------------------------------------------------
   No card and no panel: styles.theme.main_backdrop() paints BG.jpeg across
   the whole main area and this block only places the type on it. The wash is
   a single soft scrim behind the words, because the artwork's lower band is
   bright cyan and white type alone would not hold there.
   MEASURED: the old scrim faded to nothing at 82% of the block, which is
   where the paragraph and the hint actually sit - they came out at 2.1:1 and
   1.5:1 over the bright band. The scrim now covers the words it exists for
   and only releases at the very edge. Same one soft wash, reaching further. */
.welcome {
  position: relative; min-height: calc(100vh - 9.5rem);
  display: flex; align-items: center; justify-content: center;
  text-align: center; padding: 4vh 26px;
}
.welcome > .inner {
  position: relative; z-index: 1; max-width: 660px;
  padding: 52px 60px;
  background: radial-gradient(ellipse 88% 82% at center,
              rgba(3,26,40,.74) 0%, rgba(3,26,40,.68) 52%,
              rgba(3,26,40,.46) 82%, rgba(3,26,40,0) 100%);
}
.welcome h1 {
  font-size: 38px !important; font-weight: 680 !important; letter-spacing: -.025em;
  color: #FFFFFF !important; margin: 0 0 12px !important;
  text-shadow: 0 2px 18px rgba(2,20,32,.55);
}
.welcome p {
  font-size: 15.5px; line-height: 1.66; color: #DDF3F7 !important;
  margin: 0 auto; max-width: 500px; text-shadow: 0 1px 10px rgba(2,20,32,.5);
}
.welcome .wlogo {
  display: block; margin: 0 auto 18px; width: clamp(84px, 11vw, 132px);
  height: auto; border-radius: 14px;
  filter: drop-shadow(0 6px 22px rgba(2,20,32,.45));
}
.welcome .kicker {
  font-size: 11.5px; font-weight: 700; letter-spacing: .18em; text-transform: uppercase;
  color: #5BF0DC; margin-bottom: 14px; text-shadow: 0 1px 10px rgba(2,20,32,.6);
}
.welcome .hint {
  margin-top: 26px; font-size: 12.5px; color: #E8F8FB;
  display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap;
  justify-content: center;
  /* A WHITE glass pill lightens whatever the photograph does underneath, so
     on the artwork's bright cyan band its light text fell to 1.5:1. The same
     glass, darkened, guarantees the ground its own text is chosen against. */
  background: rgba(3,26,40,.62); border: 1px solid rgba(180,240,245,.40);
  border-radius: 99px; padding: 8px 16px; backdrop-filter: blur(3px);
}
.welcome .hint code {
  font-family: var(--font); font-size: 12px; font-weight: 650; color: #04262B;
  background: #5BF0DC; border: 1px solid rgba(255,255,255,.5);
  border-radius: 6px; padding: 1px 7px;
}

/* --- Chat: staged documents above the composer --------------------------- */
.stage-head {
  font-size: 11px; font-weight: 700; letter-spacing: .09em; text-transform: uppercase;
  color: var(--text-3); margin: 0; padding: 2px 0 6px; line-height: 1.4;
}
.doc-chip {
  display: flex; align-items: center; gap: 9px; min-width: 0;
  background: var(--surface); border: 1px solid var(--border-strong);
  border-radius: 99px; padding: 4px 12px 4px 5px; height: 30px;
}
.doc-chip .n {
  width: 20px; height: 20px; border-radius: 50%; flex: 0 0 20px;
  background: var(--accent-soft); color: var(--accent);
  font-size: 11px; font-weight: 700;
  display: flex; align-items: center; justify-content: center;
}
.doc-chip .f {
  font-size: 12.5px; color: var(--text); font-weight: 520;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0;
}
.doc-chip .s { font-size: 11.5px; color: var(--text-3); flex: 0 0 auto; }
/* The whole panel sits in Streamlit's fixed bottom container, above the
   composer. A long selection must scroll INSIDE the list, so the Index button
   below it stays on screen whether one document is chosen or twenty. */
.st-key-stage_panel {
  background: var(--surface); border: 1px solid var(--border-strong);
  border-radius: var(--r); padding: 9px 12px 10px; margin-bottom: 8px;
  box-shadow: 0 6px 20px rgba(28,25,23,.08);
}
.st-key-stage_list { max-height: 168px; overflow-y: auto; overflow-x: hidden;
  padding-right: 3px; }
.st-key-stage_go .stButton button {
  min-height: 40px !important; font-size: 13.5px !important;
  font-weight: 700 !important; letter-spacing: .04em;
}

/* --- Chat: processing panel ---------------------------------------------- */
.proc {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--r); padding: 11px 14px; margin: 4px 0 10px;
}
.proc .t {
  font-size: 11px; font-weight: 700; letter-spacing: .09em; text-transform: uppercase;
  color: var(--accent);
}
.proc .l { font-size: 13.5px; font-weight: 560; color: var(--text); margin-top: 3px; }
.proc-grid { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.proc-grid .m {
  flex: 1 1 108px; min-width: 96px;
  background: var(--surface-2); border: 1px solid var(--border);
  border-radius: var(--r-sm); padding: 6px 10px;
}
.proc-grid .m .k {
  font-size: 10px; font-weight: 700; letter-spacing: .07em; text-transform: uppercase;
  color: var(--text-3);
}
.proc-grid .m .v {
  font-size: 15px; font-weight: 640; color: var(--text); line-height: 1.3;
  font-variant-numeric: tabular-nums; overflow-wrap: anywhere;
}

/* --- Narrow desktop ------------------------------------------------------ */
@media (max-width: 1240px) {
  [data-testid="stSidebar"] {
    width: 262px !important; --brand-name: 17.5px; --brand-mark: 46px;
  }
}
@media (max-width: 1040px) {
  [data-testid="stSidebar"] {
    width: 238px !important; --brand-name: 16px; --brand-mark: 42px;
    --brand-h: 60px;
  }
  .brand .sub { font-size:10px !important; letter-spacing:.08em; }
  .case-head { gap: 9px; padding: 8px 11px; }
  .welcome { min-height: calc(100vh - 8rem); padding: 4vh 14px; }
  .welcome > .inner { padding: 24px 20px; }
  .welcome h1 { font-size: 29px !important; }
  .welcome .wlogo { width: 76px; margin-bottom: 14px; }
}

"""


def inject() -> None:
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)


def main_backdrop(uri: str) -> None:
    """Paint an image across the whole main content area.

    Called by the welcome screen only. The sidebar keeps its own ground, and
    a missing image is a no-op rather than a broken screen.
    """
    if not uri:
        return
    st.markdown(
        "<style>"
        '[data-testid="stMain"]{'
        f"background-image:url({uri});"
        "background-size:cover;background-position:center 58%;"
        "background-repeat:no-repeat;background-attachment:fixed;}"
        '[data-testid="stMain"] .block-container{max-width:none;'
        "padding-top:0 !important;padding-bottom:0 !important;}"
        'header[data-testid="stHeader"]{background:transparent !important;}'
        "</style>", unsafe_allow_html=True)


# -- The case room -----------------------------------------------------------
# Chat and Report Builder are the same place as the welcome screen, not two
# white pages next to it. The artwork is the ground of the whole main area and
# a deep scrim sits over it, so the room is legibly dark; the tokens flip once
# and every component already composes from them, so nothing below has to know
# it is standing on a photograph.
#
# Scope matters: this block targets [data-testid="stMain"], and Streamlit
# renders popovers and dropdowns in a portal on <body>, OUTSIDE it. Those keep
# the light card language on purpose - a floating panel reads as a surface
# above the room, not a hole in it.
# Streamlit renames the main scroll container when a chat input is on the page:
# it is [data-testid="stMain"] everywhere except Chat, where it becomes
# [data-testid="stAppScrollToBottomContainer"]. MEASURED, not assumed - the
# room was invisible on Chat until this was found. Every rule below is written
# once against _MAIN and matched against both.
_MAIN = '[data-testid="stMain"]'
_MAIN_ANY = ('[data-testid="stMain"],'
             '[data-testid="stAppScrollToBottomContainer"]')

_ROOM_RAW = """
[data-testid="stMain"] {
  --surface: rgba(255,255,255,.055);
  --surface-2: rgba(255,255,255,.095);
  --surface-3: rgba(255,255,255,.15);
  --border: rgba(150,225,235,.19);
  --border-strong: rgba(150,225,235,.34);
  /* Measured against the LIGHTEST ground the room ever reaches - the bottom
     of the artwork under the scrim, about #155A5F - because a token that only
     passes on the dark top of the page is not readable further down.
     Tertiary is measured against the lightest CARD (.evidence, ~#236266), not
     the plain ground - a token that only passes on the ground fails on a panel.
     text 7.4:1, text-2 5.1:1, text-3 4.9:1 on that card, higher elsewhere.
     The old text-3 (#8DB6C1) measured 3.6:1, which is what made every caption
     and meta line hard to read. */
  --text: #EAF7F9; --text-2: #C8E1E8; --text-3: #C2DDE3;
  --accent: #2DE2CE; --accent-hover: #55F0DF; --accent-soft: rgba(45,226,206,.15);
  --ok: #6FE3A8; --ok-soft: rgba(60,190,130,.17);
  --warn: #F6C979; --warn-soft: rgba(226,160,52,.17);
  --err: #FF9E92; --err-soft: rgba(226,86,70,.18);
  background-image:
    linear-gradient(176deg, rgba(3,24,36,.86) 0%, rgba(4,38,49,.78) 44%, rgba(4,46,55,.84) 100%),
    var(--room-art, none);
  background-size: cover, cover;
  background-position: center, center 42%;
  background-repeat: no-repeat, no-repeat;
  background-attachment: fixed, fixed;
  color: var(--text);
  min-height: 100vh;
}
[data-testid="stMain"] p, [data-testid="stMain"] li,
[data-testid="stMain"] .stMarkdown, [data-testid="stMain"] h1,
[data-testid="stMain"] h2, [data-testid="stMain"] h3, [data-testid="stMain"] h4,
[data-testid="stMain"] strong, [data-testid="stMain"] label { color: var(--text); }
[data-testid="stMain"] [data-testid="stCaptionContainer"] p,
[data-testid="stMain"] small { color: var(--text-3) !important; }
[data-testid="stMain"] [data-testid="stWidgetLabel"] p { color: var(--text-2) !important; }
[data-testid="stMain"] hr { border-color: var(--border) !important; }
[data-testid="stMain"] a { color: var(--accent); }
[data-testid="stMain"] code {
  background: rgba(255,255,255,.10) !important; color: #BDF3EC !important;
  border-radius: 5px; padding: 1px 5px;
}
[data-testid="stMain"] ::selection { background: rgba(45,226,206,.28); color: #FFFFFF; }

/* Panels are translucent, so the artwork stays part of the room instead of
   being covered by opaque slabs. */
[data-testid="stMain"] .card, [data-testid="stMain"] .row,
[data-testid="stMain"] .stat, [data-testid="stMain"] .case-head,
[data-testid="stMain"] .proc, [data-testid="stMain"] .empty,
[data-testid="stMain"] [data-testid="stExpander"],
[data-testid="stMain"] [data-testid="stAlert"] {
  background: rgba(255,255,255,.06) !important;
  border-color: var(--border) !important;
  backdrop-filter: blur(7px); -webkit-backdrop-filter: blur(7px);
}
[data-testid="stMain"] [data-testid="stExpander"] summary,
[data-testid="stMain"] [data-testid="stExpander"] summary p { color: var(--text) !important; }
[data-testid="stMain"] [data-testid="stAlert"] * { color: var(--text) !important; }
[data-testid="stMain"] .row .icon { background: rgba(255,255,255,.09); }
[data-testid="stMain"] .header-preview,
[data-testid="stMain"] .evidence { background: rgba(255,255,255,.07) !important; }

/* Controls need a visible ground on a photograph, never a transparent one. */
[data-testid="stMain"] .stButton button,
[data-testid="stMain"] .stDownloadButton button,
[data-testid="stMain"] .stFormSubmitButton button {
  background: rgba(255,255,255,.11) !important; color: var(--text) !important;
  border-color: var(--border-strong) !important;
  backdrop-filter: blur(6px); -webkit-backdrop-filter: blur(6px);
}
[data-testid="stMain"] .stButton button:hover,
[data-testid="stMain"] .stDownloadButton button:hover,
[data-testid="stMain"] .stFormSubmitButton button:hover {
  background: rgba(255,255,255,.19) !important; border-color: var(--accent) !important;
  color: #FFFFFF !important;
}
[data-testid="stMain"] .stButton button[kind="primary"],
[data-testid="stMain"] .stDownloadButton button[kind="primary"],
[data-testid="stMain"] .stFormSubmitButton button[kind="primary"] {
  background: var(--accent) !important; color: #04262B !important;
  border-color: var(--accent) !important; font-weight: 650 !important;
}
[data-testid="stMain"] .stButton button[kind="primary"]:hover,
[data-testid="stMain"] .stDownloadButton button[kind="primary"]:hover {
  background: var(--accent-hover) !important; color: #04262B !important;
  border-color: var(--accent-hover) !important;
}
[data-testid="stMain"] .stButton button[kind="tertiary"] {
  background: transparent !important; border-color: transparent !important;
  color: var(--text-2) !important;
}
[data-testid="stMain"] .stButton button[kind="tertiary"]:hover {
  background: rgba(255,255,255,.10) !important; color: var(--text) !important;
}
[data-testid="stMain"] .stButton button[kind="primary"]:disabled {
  /* .35 of the accent over the room left the dark label at 2.8:1 - unavailable
     is not the same as unreadable, so the fill carries enough of the accent to
     hold its own text. */
  background: rgba(45,226,206,.62) !important; color: #04262B !important;
  border-color: rgba(45,226,206,.62) !important; opacity: 1 !important;
}
[data-testid="stMain"] [data-testid="stPopover"] > button,
[data-testid="stMain"] [data-testid="stPopoverButton"] {
  background: rgba(255,255,255,.11) !important; color: var(--text) !important;
  border: 1px solid var(--border-strong) !important;
  backdrop-filter: blur(6px); -webkit-backdrop-filter: blur(6px);
}
[data-testid="stMain"] [data-testid="stPopover"] > button:hover,
[data-testid="stMain"] [data-testid="stPopoverButton"]:hover {
  background: rgba(255,255,255,.19) !important; border-color: var(--accent) !important;
}
[data-testid="stMain"] [data-testid="stPopover"] svg { fill: currentColor !important; }

/* BaseWeb paints its own OPAQUE WHITE root element behind the control and
   leaves the <input>/<textarea> itself transparent - the same trap the chat
   composer hit. Styling only the input therefore does nothing: the field still
   renders as a white slab, and the room's light text on it measured 1.1:1.
   Every extracted report value lives in one of these, so the root element is
   what has to carry the ground. */
[data-testid="stMain"] [data-testid="stTextInputRootElement"],
[data-testid="stMain"] [data-testid="stTextAreaRootElement"],
[data-testid="stMain"] [data-testid="stNumberInputContainer"],
[data-testid="stMain"] .stTextInput input,
[data-testid="stMain"] .stTextArea textarea,
[data-testid="stMain"] .stNumberInput input,
[data-testid="stMain"] [data-baseweb="select"] > div {
  background: rgba(255,255,255,.09) !important; color: var(--text) !important;
  border-color: var(--border-strong) !important;
}
/* MEASURED: between the root element and the transparent <textarea> sits one
   more BaseWeb div with NO test id and NO stable class, painted opaque
   rgb(255,255,255). That div - not the root, not the input - is what rendered
   every report field as a white slab. It can only be addressed structurally. */
[data-testid="stMain"] [data-testid="stTextInputRootElement"] > div,
[data-testid="stMain"] [data-testid="stTextAreaRootElement"] > div,
[data-testid="stMain"] [data-testid="stNumberInputContainer"] > div,
[data-testid="stMain"] [data-baseweb="base-input"],
[data-testid="stMain"] [data-testid="stTextInputRootElement"] input,
[data-testid="stMain"] [data-testid="stTextAreaRootElement"] textarea,
[data-testid="stMain"] [data-testid="stNumberInputContainer"] input {
  background: transparent !important;
}
[data-testid="stMain"] [data-testid="stTextInputRootElement"]:focus-within,
[data-testid="stMain"] [data-testid="stTextAreaRootElement"]:focus-within {
  border-color: var(--accent) !important;
  box-shadow: 0 0 0 3px rgba(45,226,206,.20) !important;
}
[data-testid="stMain"] .stTextInput input::placeholder,
[data-testid="stMain"] .stTextArea textarea::placeholder {
  color: var(--text-3) !important; -webkit-text-fill-color: var(--text-3) !important;
}
[data-testid="stMain"] .stTextInput input:focus,
[data-testid="stMain"] .stTextArea textarea:focus {
  border-color: var(--accent) !important;
  box-shadow: 0 0 0 3px rgba(45,226,206,.20) !important;
}
[data-testid="stMain"] .stTextInput input:disabled,
[data-testid="stMain"] .stTextArea textarea:disabled {
  background: rgba(255,255,255,.05) !important; color: var(--text-2) !important;
  -webkit-text-fill-color: var(--text-2) !important;
}
/* Segmented controls are BaseWeb button groups, not .stButton - unthemed they
   kept a white ground and took the room's light text, which reads as missing
   options rather than unselected ones. */
[data-testid="stMain"] [data-testid="stSegmentedControl"] button,
[data-testid="stMain"] [data-baseweb="button-group"] button {
  background: rgba(255,255,255,.08) !important; color: var(--text-2) !important;
  border: 1px solid var(--border) !important; font-weight: 550 !important;
}
[data-testid="stMain"] [data-testid="stSegmentedControl"] button:hover,
[data-testid="stMain"] [data-baseweb="button-group"] button:hover {
  background: rgba(255,255,255,.16) !important; color: var(--text) !important;
}
[data-testid="stMain"] button[kind="segmented_controlActive"],
[data-testid="stMain"] button[kind="pillsActive"],
[data-testid="stMain"] [data-baseweb="button-group"] button[aria-checked="true"] {
  background: var(--accent) !important; color: #04262B !important;
  border-color: var(--accent) !important; font-weight: 680 !important;
}
[data-testid="stMain"] [data-baseweb="tab"] { color: var(--text-3) !important; }
[data-testid="stMain"] [data-baseweb="tab"]:hover { color: var(--text) !important; }
[data-testid="stMain"] [data-baseweb="tab"][aria-selected="true"] { color: var(--accent) !important; }
[data-testid="stMain"] [data-baseweb="tab-list"] { border-bottom-color: var(--border) !important; }
[data-testid="stMain"] [data-testid="stProgress"] > div > div > div {
  background: rgba(255,255,255,.14) !important;
}

/* Pills and chips carry hard-coded tints in the light stylesheet; the room
   restates them in its own values rather than letting them go muddy. */
[data-testid="stMain"] .pill { background: rgba(255,255,255,.09); border-color: var(--border);
  color: var(--text-2); }
[data-testid="stMain"] .pill-ok   { background: var(--ok-soft);   border-color: rgba(111,227,168,.34); color: var(--ok); }
[data-testid="stMain"] .pill-warn { background: var(--warn-soft); border-color: rgba(246,201,121,.34); color: var(--warn); }
[data-testid="stMain"] .pill-err  { background: var(--err-soft);  border-color: rgba(255,158,146,.34); color: var(--err); }
[data-testid="stMain"] .pill-info { background: var(--accent-soft); border-color: rgba(45,226,206,.34); color: var(--accent); }
[data-testid="stMain"] .chip-sel { background: var(--ok-soft); border-color: rgba(111,227,168,.34);
  color: var(--text); }
[data-testid="stMain"] .chip-cand { background: rgba(255,255,255,.09); border-color: var(--border);
  color: var(--text-2); }
[data-testid="stMain"] .doc-chip { background: rgba(255,255,255,.09);
  border-color: var(--border-strong); }
[data-testid="stMain"] .doc-chip .f { color: var(--text); }
[data-testid="stMain"] .doc-chip .s { color: var(--text-3); }
[data-testid="stMain"] .doc-chip .n { background: var(--accent-soft); color: var(--accent); }
[data-testid="stMain"] .banner { backdrop-filter: blur(6px); }

/* The composer sits in Streamlit's own bottom container, outside stMain, so it
   is themed here by id rather than inheriting. */
[data-testid="stBottomBlockContainer"]:has([data-testid="stChatInput"]) {
  background: rgba(3,24,36,.88) !important;
  backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px);
  border-top: 1px solid rgba(150,225,235,.16);
}
[data-testid="stBottom"] [data-testid="stChatInput"] {
  background: rgba(255,255,255,.10) !important;
  border-color: rgba(150,225,235,.34) !important;
}
[data-testid="stBottom"] [data-testid="stChatInput"]:focus-within {
  border-color: #2DE2CE !important; box-shadow: 0 0 0 3px rgba(45,226,206,.20) !important;
}
/* BaseWeb paints its own opaque white wrapper behind the textarea, so the
   composer stayed white however the outer container was styled. */
[data-testid="stBottom"] [data-testid="stChatInput"] div,
[data-testid="stBottom"] [data-testid="stChatInput"] textarea {
  background: transparent !important;
}
[data-testid="stBottom"] [data-testid="stChatInput"] textarea { color: #EAF7F9 !important; }
[data-testid="stBottom"] [data-testid="stChatInput"] textarea::placeholder {
  color: #8DB6C1 !important; -webkit-text-fill-color: #8DB6C1 !important;
}
[data-testid="stBottom"] [data-testid="stChatInput"] button {
  background: rgba(255,255,255,.13) !important; color: #EAF7F9 !important;
  border-radius: 9px !important;
}
[data-testid="stBottom"] [data-testid="stChatInput"] button:hover {
  background: rgba(45,226,206,.28) !important;
}
[data-testid="stBottom"] [data-testid="stChatInput"] button:disabled {
  background: rgba(255,255,255,.07) !important;
}
[data-testid="stBottom"] [data-testid="stChatInput"] svg { fill: #EAF7F9 !important; }
/* Files picked in the composer are drawn by Streamlit itself, inside the dark
   input bar, so they inherit nothing from the light stylesheet and go washed.
   Restated here in the room's own values: a legible chip on the dark ground.
   The name is the important part, so it gets the brightest colour and truncates
   with an ellipsis instead of pushing the size and the remove button out. */
[data-testid="stBottom"] [data-testid="stFileChips"] {
  gap: 6px !important; max-width: 100%; flex-wrap: wrap;
}
[data-testid="stBottom"] [data-testid="stFileChip"] {
  background: rgba(255,255,255,.16) !important;
  border: 1px solid rgba(150,225,235,.42) !important;
  border-radius: 10px !important;
  max-width: min(300px, 100%); min-width: 0;
}
[data-testid="stBottom"] [data-testid="stFileChip"] * { min-width: 0; }
[data-testid="stBottom"] [data-testid="stFileChipName"] {
  color: #FFFFFF !important; font-weight: 600 !important;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
/* The size sits beside the name with no test id of its own. */
[data-testid="stBottom"] [data-testid="stFileChipName"] + * {
  color: #BFE6EC !important; white-space: nowrap;
}
[data-testid="stBottom"] [data-testid="stFileChipImagePreview"] {
  border-radius: 6px; box-shadow: 0 0 0 1px rgba(150,225,235,.34);
}
[data-testid="stBottom"] [data-testid="stFileChip"] svg { fill: #EAF7F9 !important; }
[data-testid="stBottom"] [data-testid="stFileChipDeleteBtn"] button,
[data-testid="stBottom"] [data-testid="stFileChipDeleteBtn"] {
  color: #EAF7F9 !important; opacity: 1 !important; background: transparent !important;
}
[data-testid="stBottom"] [data-testid="stFileChipDeleteBtn"] button:hover {
  background: rgba(255,255,255,.20) !important;
}
[data-testid="stBottom"] [data-testid="stFileChipIconError"] svg { fill: #FF9E92 !important; }

[data-testid="stBottom"] .st-key-stage_panel {
  background: rgba(6,40,52,.93) !important; border-color: rgba(150,225,235,.28) !important;
  backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px);
  box-shadow: 0 10px 30px rgba(0,0,0,.34) !important;
}
[data-testid="stBottom"] .st-key-stage_panel .stage-head { color: #8DB6C1; }
[data-testid="stBottom"] .st-key-stage_panel .doc-chip {
  background: rgba(255,255,255,.09); border-color: rgba(150,225,235,.30);
}
[data-testid="stBottom"] .st-key-stage_panel .doc-chip .f { color: #EAF7F9; }
[data-testid="stBottom"] .st-key-stage_panel .doc-chip .s { color: #8DB6C1; }
[data-testid="stBottom"] .st-key-stage_panel .doc-chip .n {
  background: rgba(45,226,206,.16); color: #2DE2CE;
}
[data-testid="stBottom"] .st-key-stage_panel .stButton button {
  background: rgba(255,255,255,.11) !important; color: #EAF7F9 !important;
  border-color: rgba(150,225,235,.34) !important;
}
[data-testid="stBottom"] .st-key-stage_panel .stButton button:hover {
  background: rgba(255,255,255,.19) !important; border-color: #2DE2CE !important;
}
[data-testid="stBottom"] .st-key-stage_panel [data-testid="stCaptionContainer"] p,
[data-testid="stBottom"] .st-key-stage_panel .stMarkdown p { color: var(--text-3) !important; }

/* --- Readability: the holes the room did not claim ------------------------
   .streamlit/config.toml declares a LIGHT Streamlit theme (base=light,
   textColor #1C1917, secondaryBackgroundColor #FFFFFF) because the floating
   panels Streamlit renders in a portal on <body> are deliberately light. The
   consequence is that anything in the room this stylesheet has NOT explicitly
   claimed silently falls back to that light theme - and lands dark-on-dark.
   Everything below closes one of those holes. It changes no layout, no size
   and no design decision: only which surface a colour is chosen against. */

/* 1. A filled control paints its own label. Streamlit renders that label in a
      <p>/<span> INSIDE the button, and those matched the room's own text rules
      above, so the light token won on top of the accent fill - the active tool,
      the active segmented option and every primary button read at 1.5:1. The
      label must take the button's colour, not the room's. */
[data-testid="stMain"] .stButton button[kind="primary"] *,
[data-testid="stMain"] .stDownloadButton button[kind="primary"] *,
[data-testid="stMain"] .stFormSubmitButton button[kind="primary"] *,
[data-testid="stMain"] [data-testid="stBaseButton-primary"] *,
[data-testid="stMain"] button[kind="segmented_controlActive"] *,
[data-testid="stMain"] button[kind="pillsActive"] *,
[data-testid="stMain"] [data-testid="stBaseButton-segmented_controlActive"] *,
[data-testid="stMain"] [data-testid="stBaseButton-pillsActive"] *,
[data-testid="stMain"] [data-baseweb="button-group"] button[aria-checked="true"] * {
  color: inherit !important; -webkit-text-fill-color: currentColor !important;
}

/* 2. An OPEN expander header takes Streamlit's own opaque light background
      (a different emotion class from the closed one), so the room's light
      summary text printed on a white strip. The expander shell is already
      painted above; everything inside it is transparent. */
[data-testid="stMain"] [data-testid="stExpander"] details,
[data-testid="stMain"] [data-testid="stExpander"] summary,
[data-testid="stMain"] [data-testid="stExpander"] [data-testid="stExpanderDetails"] {
  background: transparent !important;
}
[data-testid="stMain"] [data-testid="stExpander"] summary [data-testid="stIconMaterial"],
[data-testid="stMain"] [data-testid="stExpander"] summary svg {
  color: var(--text) !important; fill: currentColor !important;
}

/* 3. Widgets whose text Streamlit draws itself. Each was inheriting #1C1917. */
[data-testid="stMain"] [data-baseweb="select"] div,
[data-testid="stMain"] [data-baseweb="select"] input { color: var(--text) !important; }
[data-testid="stMain"] [data-baseweb="select"] [data-baseweb="placeholder"],
[data-testid="stMain"] [data-baseweb="select"] input::placeholder {
  color: var(--text-3) !important; -webkit-text-fill-color: var(--text-3) !important;
}
[data-testid="stMain"] [data-testid="stFileUploaderDropzone"] {
  background: rgba(255,255,255,.07) !important;
  border-color: var(--border-strong) !important;
}
[data-testid="stMain"] [data-testid="stFileUploaderDropzone"] span,
[data-testid="stMain"] [data-testid="stFileUploaderDropzone"] small,
[data-testid="stMain"] [data-testid="stFileUploaderDropzoneInstructions"] * {
  color: var(--text-2) !important;
}
[data-testid="stMain"] [data-testid="stFileUploaderDropzone"] svg { fill: var(--text-2) !important; }
/* The dropzone's own "Upload" button is a Streamlit secondary button that the
   room's button rules do not reach (it is inside the uploader, not a .stButton),
   so it kept the light theme's white fill and then took the room's light label:
   white on white, 1.1:1 - the control read as empty. */
[data-testid="stMain"] [data-testid="stFileUploaderDropzone"] button,
[data-testid="stMain"] [data-testid="stBaseButton-secondary"] {
  background: rgba(255,255,255,.14) !important; color: var(--text) !important;
  border: 1px solid var(--border-strong) !important;
}
[data-testid="stMain"] [data-testid="stFileUploaderDropzone"] button:hover {
  background: rgba(255,255,255,.22) !important; border-color: var(--accent) !important;
}
[data-testid="stMain"] [data-testid="stFileUploaderDropzone"] button *,
[data-testid="stMain"] [data-testid="stBaseButton-secondary"] * {
  color: inherit !important; -webkit-text-fill-color: currentColor !important;
}
[data-testid="stMain"] [data-testid="stFileUploaderFile"] * { color: var(--text) !important; }
[data-testid="stMain"] [data-testid="stFileUploaderFileName"] { color: var(--text) !important; }
[data-testid="stMain"] [data-testid="stCheckbox"] p,
[data-testid="stMain"] [data-testid="stToggle"] p,
[data-testid="stMain"] .stCheckbox p, [data-testid="stMain"] .stRadio p,
[data-testid="stMain"] [data-testid="stSliderTickBarMin"],
[data-testid="stMain"] [data-testid="stSliderTickBarMax"],
[data-testid="stMain"] [data-testid="stTickBarMin"],
[data-testid="stMain"] [data-testid="stTickBarMax"] { color: var(--text-2) !important; }
[data-testid="stMain"] [data-testid="stSpinner"] *,
[data-testid="stMain"] .stSpinner * { color: var(--text-2) !important; }
[data-testid="stMain"] [data-testid="stTooltipIcon"] svg,
[data-testid="stMain"] [data-testid="stTooltipHoverTarget"] svg { fill: var(--text-3) !important; }
[data-testid="stMain"] table, [data-testid="stMain"] th, [data-testid="stMain"] td,
[data-testid="stMain"] pre, [data-testid="stMain"] [data-testid="stText"],
[data-testid="stMain"] blockquote { color: var(--text) !important; }
[data-testid="stMain"] th { color: var(--text) !important; }
[data-testid="stMain"] table, [data-testid="stMain"] th, [data-testid="stMain"] td {
  border-color: var(--border) !important;
}
[data-testid="stMain"] pre, [data-testid="stMain"] pre code {
  background: rgba(255,255,255,.08) !important;
}
[data-testid="stMain"] [data-testid="stDataFrame"] * { color: var(--text) !important; }

/* 4. Disabled is muted, never illegible: 4.6:1 rather than a dimmed opacity. */
[data-testid="stMain"] .stButton button:disabled:not([kind="primary"]),
[data-testid="stMain"] .stDownloadButton button:disabled:not([kind="primary"]) {
  opacity: 1 !important; color: var(--text-3) !important;
  background: rgba(255,255,255,.05) !important;
  border-color: var(--border) !important;
}
[data-testid="stMain"] .stButton button:disabled * { color: inherit !important; }

/* 5. An exception is the one message a user MUST be able to read. Streamlit
      draws it in its light-theme red (#BD4043) on a light card; over the room
      that measured 2.1:1, so a real backend failure printed as a stain. */
[data-testid="stMain"] [data-testid="stException"],
[data-testid="stMain"] [data-testid="stExceptionMessage"],
[data-testid="stMain"] [data-testid="stAlertContainer"] {
  background: var(--err-soft) !important;
  border: 1px solid rgba(255,158,146,.40) !important;
}
[data-testid="stMain"] [data-testid="stException"] *,
[data-testid="stMain"] [data-testid="stException"] code,
[data-testid="stMain"] [data-testid="stException"] pre {
  color: var(--err) !important; -webkit-text-fill-color: var(--err) !important;
  background: transparent !important;
}
[data-testid="stMain"] [data-testid="stException"] button {
  color: var(--err) !important; border-color: rgba(255,158,146,.40) !important;
  background: rgba(255,255,255,.08) !important;
}

/* 6. Chat avatars: Streamlit's stock orange/red carry white glyphs at ~2:1. */
[data-testid="stMain"] [data-testid="stChatMessageAvatarAssistant"] {
  background: var(--accent) !important; color: #04262B !important;
}
[data-testid="stMain"] [data-testid="stChatMessageAvatarUser"] {
  background: rgba(255,255,255,.20) !important; color: var(--text) !important;
  border: 1px solid var(--border-strong) !important;
}
[data-testid="stMain"] [data-testid="stChatMessageAvatarAssistant"] svg,
[data-testid="stMain"] [data-testid="stChatMessageAvatarUser"] svg,
[data-testid="stMain"] [data-testid="stChatMessageAvatarAssistant"] [data-testid="stIconMaterial"],
[data-testid="stMain"] [data-testid="stChatMessageAvatarUser"] [data-testid="stIconMaterial"] {
  color: inherit !important; fill: currentColor !important;
}
"""

# One selector, both container names. :is() keeps the specificity of a single
# attribute selector, so nothing below the room outranks what it replaces.
ROOM_CSS = _ROOM_RAW.replace(_MAIN, ":is(%s)" % _MAIN_ANY)


ROOM_SHELL = """
.stApp { background: #062A34 !important; }
[data-testid="stHeader"] { background: transparent !important; }
"""


def room_backdrop(uri: str) -> None:
    """Paint the case room: the shared artwork plus the dark token set.

    Chat and Report Builder both call this, so the two tools and the welcome
    screen are one place rather than three. The scrim is applied whether or not
    the artwork resolves, so a missing image costs the texture and nothing
    else - the room stays dark, legible and consistent instead of falling back
    to a white page.
    """
    art = "url(%s)" % uri if uri else "none"
    st.markdown("<style>:is(%s){--room-art:%s;}%s%s</style>"
                % (_MAIN_ANY, art, ROOM_SHELL, ROOM_CSS), unsafe_allow_html=True)
