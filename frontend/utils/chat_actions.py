"""frontend/utils/chat_actions.py — per-message Copy and Export.

One components.html() call per assistant message, so there is no dependency on
a particular Streamlit layout API.

Copy:   click, the label confirms for two seconds, then reverts.
Export: click, a compact inline row slides out beside the button with Word,
        PDF and Excel; picking one downloads it and the row closes.

Styled to the app palette (light neutral, one accent) — the export logic itself
is unchanged.
"""
from __future__ import annotations

import base64
import io
import json
import re

import streamlit as st


def _parse_markdown_tables(text):
    tables, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        line = lines[i].strip()
        if "|" in line and line.startswith("|"):
            tl = []
            while i < len(lines) and "|" in lines[i]:
                tl.append(lines[i].strip()); i += 1
            rows = []
            for t in tl:
                if re.match(r"^\|[\s\-\|:]+\|$", t): continue
                cells = [c.strip() for c in t.strip("|").split("|")]
                if any(c for c in cells): rows.append(cells)
            if len(rows) >= 2: tables.append(rows)
        else: i += 1
    return tables


def _plain(text):
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"\*(.+?)\*",     r"\1", text)
    text = re.sub(r"^#{1,6}\s+",    "",    text, flags=re.MULTILINE)
    text = re.sub(r"```.*?```", lambda m: m.group().replace("```",""), text, flags=re.DOTALL)
    text = re.sub(r"`(.+?)`",        r"\1", text)
    return text.strip()


# ── DOCX ──────────────────────────────────────────────────────────────────────
def _generate_docx(text, title="AKG ClaimBrain Export"):
    from docx import Document
    from docx.shared import Pt
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    doc = Document()
    h = doc.add_heading(title, level=1); h.alignment = WD_ALIGN_PARAGRAPH.LEFT
    lines, i = text.split("\n"), 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("## "):  doc.add_heading(ln[3:].strip(),2); i+=1; continue
        if ln.startswith("### "): doc.add_heading(ln[4:].strip(),3); i+=1; continue
        if ln.startswith("# "):   doc.add_heading(ln[2:].strip(),1); i+=1; continue
        if "|" in ln and ln.strip().startswith("|"):
            tl=[]
            while i<len(lines) and "|" in lines[i]: tl.append(lines[i].strip()); i+=1
            rows=[]
            for t in tl:
                if re.match(r"^\|[\s\-\|:]+\|$",t): continue
                cells=[c.strip() for c in t.strip("|").split("|")]
                if any(c for c in cells): rows.append(cells)
            if rows:
                mc=max(len(r) for r in rows); rows=[r+[""]*(mc-len(r)) for r in rows]
                tbl=doc.add_table(rows=len(rows),cols=mc); tbl.style="Table Grid"
                for ri,row in enumerate(rows):
                    for ci,cell in enumerate(row):
                        co=tbl.rows[ri].cells[ci]; co.text=cell
                        if ri==0:
                            for run in co.paragraphs[0].runs: run.bold=True
                doc.add_paragraph()
            continue
        if ln.strip().startswith(("- ","• ")):
            doc.add_paragraph(re.sub(r"\*\*(.+?)\*\*",r"\1",ln.strip().lstrip("-• ").strip()),style="List Bullet"); i+=1; continue
        if ln.strip().startswith("```"):
            cl=[]; i+=1
            while i<len(lines) and not lines[i].strip().startswith("```"): cl.append(lines[i]); i+=1
            i+=1
            if cl:
                p=doc.add_paragraph("\n".join(cl))
                for r in p.runs: r.font.name="Courier New"; r.font.size=Pt(9)
            continue
        if ln.strip():
            clean=re.sub(r"\*\*(.+?)\*\*",r"\1",re.sub(r"\*(.+?)\*",r"\1",re.sub(r"`(.+?)`",r"\1",ln)))
            doc.add_paragraph(clean.strip())
        i+=1
    buf=io.BytesIO(); doc.save(buf); return buf.getvalue()


# ── PDF ───────────────────────────────────────────────────────────────────────
def _generate_pdf(text, title="AKG ClaimBrain Export"):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle,Preformatted
    buf=io.BytesIO()
    doc=SimpleDocTemplate(buf,pagesize=A4,leftMargin=2*cm,rightMargin=2*cm,topMargin=2*cm,bottomMargin=2*cm)
    S=getSampleStyleSheet()
    def sty(n,p,**kw): return ParagraphStyle(n,parent=S[p],**kw)
    ts=sty("ts","Title",fontSize=16,spaceAfter=12,textColor=colors.HexColor("#1565C0"))
    h2=sty("h2","Heading2",fontSize=13,spaceAfter=6,textColor=colors.HexColor("#1976D2"))
    h3=sty("h3","Heading3",fontSize=11,spaceAfter=4,textColor=colors.HexColor("#424242"))
    bs=sty("bs","Normal",fontSize=9,leading=14,spaceAfter=4)
    bls=sty("bls","Normal",fontSize=9,leading=14,leftIndent=16,spaceAfter=3,bulletIndent=6)
    cs=sty("cs","Code",fontSize=8,fontName="Courier",leading=12,backColor=colors.HexColor("#F5F5F5"),spaceAfter=6)
    story=[Paragraph(title,ts),Spacer(1,0.3*cm)]
    lines,i=text.split("\n"),0
    while i<len(lines):
        ln=lines[i]
        if ln.startswith("## "):  story.append(Paragraph(ln[3:].strip(),h2)); i+=1; continue
        if ln.startswith("### "): story.append(Paragraph(ln[4:].strip(),h3)); i+=1; continue
        if ln.startswith("# "):   story.append(Paragraph(ln[2:].strip(),h2)); i+=1; continue
        if "|" in ln and ln.strip().startswith("|"):
            tl=[]
            while i<len(lines) and "|" in lines[i]: tl.append(lines[i].strip()); i+=1
            rows=[]
            for t in tl:
                if re.match(r"^\|[\s\-\|:]+\|$",t): continue
                cells=[c.strip() for c in t.strip("|").split("|")]
                if any(c for c in cells): rows.append(cells)
            if rows:
                mc=max(len(r) for r in rows); rows=[r+[""]*(mc-len(r)) for r in rows]
                cw=(A4[0]-4*cm)/mc
                tbl=Table(rows,colWidths=[cw]*mc)
                tbl.setStyle(TableStyle([
                    ("BACKGROUND",(0,0),(-1,0),colors.HexColor("#1565C0")),
                    ("TEXTCOLOR",(0,0),(-1,0),colors.white),
                    ("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"),
                    ("FONTSIZE",(0,0),(-1,-1),8),
                    ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#EEF2FF")]),
                    ("GRID",(0,0),(-1,-1),0.5,colors.HexColor("#CCCCCC")),
                    ("PADDING",(0,0),(-1,-1),5),
                    ("VALIGN",(0,0),(-1,-1),"MIDDLE"),
                ]))
                story.append(tbl); story.append(Spacer(1,0.3*cm))
            continue
        if ln.strip().startswith(("- ","• ")):
            clean=re.sub(r"\*\*(.+?)\*\*",r"<b>\1</b>",ln.strip().lstrip("-• ").strip())
            story.append(Paragraph(f"• {clean}",bls)); i+=1; continue
        if ln.strip().startswith("```"):
            cl=[]; i+=1
            while i<len(lines) and not lines[i].strip().startswith("```"): cl.append(lines[i]); i+=1
            i+=1
            if cl: story.append(Preformatted("\n".join(cl),cs))
            continue
        if ln.strip():
            clean=re.sub(r"\*\*(.+?)\*\*",r"<b>\1</b>",re.sub(r"\*(.+?)\*",r"<i>\1</i>",re.sub(r"`(.+?)`",r"<font name='Courier'>\1</font>",ln)))
            try: story.append(Paragraph(clean.strip(),bs))
            except: story.append(Paragraph(ln.strip(),bs))
        else: story.append(Spacer(1,0.2*cm))
        i+=1
    doc.build(story); return buf.getvalue()


# ── Excel ─────────────────────────────────────────────────────────────────────
def _generate_excel(text, title="AKG ClaimBrain Export"):
    import openpyxl
    from openpyxl.styles import Font,PatternFill,Alignment,Border,Side
    from openpyxl.utils import get_column_letter
    wb=openpyxl.Workbook(); wb.remove(wb.active)
    HF=PatternFill("solid",fgColor="1565C0"); HN=Font(bold=True,color="FFFFFF",size=10)
    AF=PatternFill("solid",fgColor="EEF2FF"); BN=Font(size=9)
    BS=Side(style="thin",color="CCCCCC"); BD=Border(left=BS,right=BS,top=BS,bottom=BS)
    CA=Alignment(horizontal="center",vertical="center",wrap_text=True)
    LA=Alignment(horizontal="left",vertical="center",wrap_text=True)
    def hdr(ws,row,nc):
        for c in range(1,nc+1):
            cell=ws.cell(row=row,column=c); cell.fill=HF; cell.font=HN; cell.border=BD; cell.alignment=CA
    def drow(ws,row,nc,alt=False):
        for c in range(1,nc+1):
            cell=ws.cell(row=row,column=c)
            if alt: cell.fill=AF
            cell.font=BN; cell.border=BD; cell.alignment=LA
    def wid(ws):
        for col in ws.columns:
            ml=max((len(str(cell.value or "")) for cell in col),default=8)
            ws.column_dimensions[get_column_letter(col[0].column)].width=min(max(ml+4,12),50)
    tables=_parse_markdown_tables(text)
    if tables:
        for ti,trows in enumerate(tables):
            ws=wb.create_sheet(title=f"Table {ti+1}" if len(tables)>1 else "Data")
            ws.row_dimensions[1].height=22
            mc=max(len(r) for r in trows); trows=[r+[""]*(mc-len(r)) for r in trows]
            for ri,row in enumerate(trows,1):
                for ci,val in enumerate(row,1):
                    cell=ws.cell(row=ri,column=ci,value=val)
                    try: cell.value=float(val.replace(",","")); cell.number_format="#,##0.00"
                    except: pass
                if ri==1: hdr(ws,ri,mc)
                else:     drow(ws,ri,mc,alt=(ri%2==0))
            ws.freeze_panes="A2"; wid(ws)
    kv=[]
    for line in text.split("\n"):
        m=re.match(r"\*?\*?([A-Za-z][A-Za-z0-9 /\(\)]+?)\*?\*?\s*[:\-]\s*(.+)",line.strip())
        if m:
            k=re.sub(r"\*","",m.group(1)).strip(); v=re.sub(r"\*","",m.group(2)).strip()
            if 2<len(k)<80 and v and "|" not in v: kv.append((k,v))
    if kv:
        ws2=wb.create_sheet(title="Summary")
        ws2.cell(row=1,column=1,value="Field"); ws2.cell(row=1,column=2,value="Value")
        hdr(ws2,1,2); ws2.row_dimensions[1].height=22
        for ri,(k,v) in enumerate(kv,2):
            ws2.cell(row=ri,column=1,value=k); ws2.cell(row=ri,column=2,value=v)
            drow(ws2,ri,2,alt=(ri%2==0))
        ws2.freeze_panes="A2"; wid(ws2)
    if not tables and not kv:
        ws3=wb.create_sheet(title="Content")
        ws3.cell(row=1,column=1,value=title).font=Font(bold=True,size=12)
        for li,ln in enumerate(_plain(text).split("\n"),3): ws3.cell(row=li,column=1,value=ln)
        ws3.column_dimensions["A"].width=100
    buf=io.BytesIO(); wb.save(buf); return buf.getvalue()


# ── Main render ───────────────────────────────────────────────────────────────
def render_message_actions(message_text: str, message_index: int, role: str = "assistant") -> None:
    if role != "assistant": return
    if not message_text or len(message_text.strip()) < 5: return

    # NOTE (2026-09-06): `st.components.v1.html` logs a deprecation notice and
    # its announced removal date has passed, but it is still the ONLY API that
    # renders arbitrary HTML *inside a sandboxed iframe with JavaScript*, which
    # this control needs: it copies to the clipboard and triggers downloads.
    # The suggested replacement `st.iframe` takes a URL, not markup, and
    # `st.html(..., unsafe_allow_javascript=True)` renders INLINE - so the
    # generic selectors below (`*`, `body`, `.btn`) would escape into the page
    # and overwrite the approved stylesheet. Migrating therefore means scoping
    # this block's CSS first; swapping the call alone is a visual regression.
    # Left on the working API deliberately. See item 38 / remaining risks.
    import streamlit.components.v1 as components
    _embed = components.html

    uid = f"m{message_index}"

    # The three exports are a pure function of the message text, but this runs
    # for EVERY assistant message on EVERY rerun -- so a 20-message chat was
    # building and base64-encoding 60 documents on each keystroke. Memoise them
    # per (message, text) for the life of the session; the text of a stored
    # message never changes.
    _cache = st.session_state.setdefault("_chat_export_cache", {})
    _ck = (message_index, hash(message_text))
    _hit = _cache.get(_ck)
    if _hit is None:
        def _b64(fn, *a, **kw):
            try:
                d = fn(*a, **kw)
                return base64.b64encode(d).decode("ascii") if d else ""
            except Exception:
                return ""
        _hit = (
            _b64(_generate_docx, message_text, title=f"AKG Answer {message_index}"),
            _b64(_generate_pdf,  message_text, title=f"AKG Answer {message_index}"),
            _b64(_generate_excel, message_text, title=f"AKG Answer {message_index}"),
        )
        # One conversation's worth is plenty; never grow without bound.
        if len(_cache) > 60:
            _cache.clear()
        _cache[_ck] = _hit
    docx_b64, pdf_b64, xlsx_b64 = _hit

    P = json.dumps({
        "docx": {"b64": docx_b64, "mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "name": f"AKG_answer_{message_index}.docx"},
        "pdf":  {"b64": pdf_b64,  "mime": "application/pdf",                                                          "name": f"AKG_answer_{message_index}.pdf"},
        "xlsx": {"b64": xlsx_b64, "mime": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",        "name": f"AKG_answer_{message_index}.xlsx"},
    })
    T = json.dumps(message_text)

    _embed(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{background:transparent;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;overflow:visible}}
.bar{{display:inline-flex;align-items:center;gap:6px;padding:2px 0}}
.btn{{height:26px;padding:0 9px;border-radius:7px;border:1px solid rgba(150,225,235,.32);
  background:rgba(255,255,255,.11);color:#CDE7EC;font-size:12px;font-weight:550;
  cursor:pointer;display:inline-flex;align-items:center;justify-content:center;
  transition:all .14s;flex-shrink:0;user-select:none;outline:none}}
.btn:hover{{border-color:#2DE2CE;color:#FFFFFF;background:rgba(255,255,255,.19)}}
.btn:focus-visible{{outline:2px solid #2DE2CE;outline-offset:2px}}
.btn:active{{transform:scale(.97)}}
.btn.copied{{background:rgba(60,190,130,.20);border-color:rgba(111,227,168,.40);color:#6FE3A8}}
.btn.dl-open{{border-color:#2DE2CE;color:#2DE2CE;background:rgba(45,226,206,.16)}}
.drop{{display:inline-flex;align-items:center;gap:4px;
  background:rgba(255,255,255,.08);border:1px solid rgba(150,225,235,.22);border-radius:9px;padding:3px 4px;
  max-width:0;opacity:0;overflow:hidden;pointer-events:none;
  transform:translateX(-8px);white-space:nowrap;box-shadow:0 2px 8px rgba(28,25,23,.10);
  transition:max-width .2s cubic-bezier(.4,0,.2,1),opacity .16s,transform .2s cubic-bezier(.4,0,.2,1)}}
.drop.open{{max-width:230px;opacity:1;pointer-events:auto;transform:translateX(0)}}
.fmt{{height:24px;padding:0 8px;border-radius:6px;border:1px solid rgba(150,225,235,.22);
  background:rgba(255,255,255,.10);color:#CDE7EC;font-size:11.5px;font-weight:550;
  cursor:pointer;display:inline-flex;align-items:center;justify-content:center;
  transition:all .13s;flex-shrink:0;outline:none}}
.fmt:hover{{background:rgba(255,255,255,.18);border-color:#2DE2CE;color:#FFFFFF}}
.fmt:focus-visible{{outline:2px solid #2DE2CE;outline-offset:2px}}
</style></head><body>
<div class="bar">
  <button class="btn" id="cp_{uid}" title="Copy this answer" aria-label="Copy this answer">Copy</button>
  <button class="btn" id="dl_{uid}" title="Export this answer" aria-label="Export this answer">Export</button>
  <div class="drop" id="dr_{uid}">
    <button class="fmt" data-f="docx" title="Word (.docx)">Word</button>
    <button class="fmt" data-f="pdf"  title="PDF (.pdf)">PDF</button>
    <button class="fmt" data-f="xlsx" title="Excel (.xlsx)">Excel</button>
  </div>
</div>
<script>
(function(){{
  var P={P}, T={T};
  var cp=document.getElementById("cp_{uid}");
  var dl=document.getElementById("dl_{uid}");
  var dr=document.getElementById("dr_{uid}");
  var open=false;
  cp.onclick=function(){{
    function ok(){{cp.textContent="Copied";cp.classList.add("copied");setTimeout(function(){{cp.textContent="Copy";cp.classList.remove("copied");}},2000)}}
    if(navigator.clipboard){{navigator.clipboard.writeText(T).then(ok).catch(fb)}}else{{fb()}}
    function fb(){{var ta=document.createElement("textarea");ta.value=T;ta.style.cssText="position:fixed;top:-9999px;opacity:0";document.body.appendChild(ta);ta.focus();ta.select();try{{document.execCommand("copy")}}catch(e){{}}document.body.removeChild(ta);ok()}}
  }};
  dl.onclick=function(e){{e.stopPropagation();open=!open;dr.classList.toggle("open",open);dl.classList.toggle("dl-open",open)}};
  document.addEventListener("click",function(){{if(open){{open=false;dr.classList.remove("open");dl.classList.remove("dl-open")}}}});
  dr.querySelectorAll(".fmt").forEach(function(b){{
    b.onclick=function(e){{
      e.stopPropagation();
      var fmt=b.getAttribute("data-f"),item=P[fmt];
      if(!item||!item.b64){{alert("Export unavailable: "+fmt);return}}
      var a=document.createElement("a");a.href="data:"+item.mime+";base64,"+item.b64;a.download=item.name;document.body.appendChild(a);a.click();document.body.removeChild(a);
      setTimeout(function(){{open=false;dr.classList.remove("open");dl.classList.remove("dl-open")}},300);
    }};
  }});
}})();
</script></body></html>""", height=38, scrolling=False)
