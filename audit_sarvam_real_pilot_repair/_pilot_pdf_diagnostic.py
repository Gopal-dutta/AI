"""Temporary local-only source signal inspection. No provider imports."""
import json, re, socket
from pathlib import Path
import fitz, pdfplumber
def blocked(*a, **k): raise AssertionError('OFFLINE_ONLY')
socket.socket.connect = socket.socket.connect_ex = socket.create_connection = blocked
from backend.ocr.engine import _scanned_page_set, _is_text_usable, _text_confidence
rows=[]
for name in ('Policy.pdf','JIR.pdf','MOM.pdf'):
    path=Path('04727 - Sonu - AI')/name
    with fitz.open(path) as doc, pdfplumber.open(path) as pdf:
        scans=_scanned_page_set(str(path))
        for i, page in enumerate(doc):
            text=(pdf.pages[i].extract_text() or '').strip()
            traces=page.get_texttrace()
            visible=sum(len(t['chars']) for t in traces if t['type'] in (0,1))
            hidden=sum(len(t['chars']) for t in traces if t['type']==3)
            coverage=max([abs(fitz.Rect(info['bbox']))/abs(page.rect) for info in page.get_image_info()] or [0])
            rows.append(dict(file=name,page=i+1,chars=len(text),image_coverage=coverage,
                structural_scan=i in scans,
                legacy_text_usable=_is_text_usable(text), legacy_text_confidence=_text_confidence(text),
                fonts=[{'type':f[2],'name':f[3]} for f in page.get_fonts()],
                visible_chars=visible,hidden_chars=hidden,english_words=len(re.findall(r'\b[A-Za-z]{3,}\b',text)),
                ascii_projection=re.sub(r'[^\x00-\x7f]',' ',text),text=text,fitz_text=page.get_text(sort=True)))
Path('audit_sarvam_real_pilot_repair').mkdir(exist_ok=True)
Path('audit_sarvam_real_pilot_repair/page_signals_before.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps([{k:v for k,v in r.items() if k not in ('text','fitz_text','ascii_projection')} for r in rows],indent=2))
