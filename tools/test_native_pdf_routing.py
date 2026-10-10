"""Offline canonical routing and process-environment tests; no ingestion."""
import argparse
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
def offline(*a, **k):
    raise AssertionError('No provider/network permitted in native precheck')
socket.socket.connect = socket.socket.connect_ex = socket.create_connection = offline
import fitz
from PIL import Image
from backend.ocr.native_pdf import inspect_pdf_routing, _quality, _same_glyph_content
from backend.ocr import sarvam_doc_ai as D
from backend import env_loader, strict_runtime as S
from backend.llm import router as R
from dotenv import load_dotenv

CHECKS = 0
def check(condition, label):
    global CHECKS
    CHECKS += 1
    assert condition, label
    print('PASS', label)

def pdf(path, kinds):
    image = io.BytesIO()
    Image.new('RGB', (80, 80), 'white').save(image, format='PNG')
    doc = fitz.open()
    for kind in kinds:
        page = doc.new_page()
        if kind != 'digital':
            page.insert_image(page.rect, stream=image.getvalue())
        if kind != 'scan':
            text = ('xYzzQ 01o2 !! a x @ % '*30 if kind in ('garbled', 'visible-garbled') else
                'Native printed document. The insured equipment is located at the premises. '
                'The inspection recorded damage and the policy contains limits and conditions. '*4)
            page.insert_textbox(fitz.Rect(30, 30, 550, 700), text,
                                render_mode=3 if kind in ('hidden', 'garbled') else 0)
    doc.save(path)
    doc.close()

args = argparse.ArgumentParser()
args.add_argument('--source-folder', type=Path)
args.add_argument('--audit', type=Path)
options = args.parse_args()
check(_quality(('Printed policy particulars are available in this bilingual document. '
                'पॉलिसी अनुसूची बीमित अवधि सीमा विवरण ')*4)['coherent'],
      'legitimate Unicode script text is not non-ASCII corruption')
check(not _quality(('\ufffd Broken values (cid:123) xYzzQ '*30))['coherent'],
      'replacement glyphs and broken encoding rejected')
check(not _same_glyph_content('The printed amount is 12.', 'The printed amount is 21.'),
      'glyph spacing corroboration cannot silently permute numeric values')
check(_same_glyph_content('Printed values are 12 and 34.', 'Prin ted values are 12 and 34.'),
      'glyph spacing corroboration preserves every numeric value')
with tempfile.TemporaryDirectory() as temp:
    base = Path(temp)
    for kind in ('digital', 'background', 'scan', 'hidden', 'garbled', 'visible-garbled'):
        path = base / (kind + '.pdf')
        pdf(path, [kind])
        with patch.object(D.httpx, 'HTTPTransport', side_effect=offline):
            routing = inspect_pdf_routing(path)
        expected = kind in ('digital', 'background')
        check(routing['native_pages'] == int(expected), kind + ' native routing')
        check(routing['sarvam_pages_required'] == int(not expected), kind + ' OCR routing')
        if kind == 'background':
            check(routing['pages'][0]['signals']['structural_scan'], 'large background is a signal, not veto')
        if kind in ('hidden', 'garbled'):
            check(routing['pages'][0]['status'] == 'NATIVE_TEXT_AMBIGUOUS', 'hidden scanner text remains ambiguous: ' + kind)
    mixed = base/'mixed.pdf'
    pdf(mixed, ['background', 'scan', 'digital', 'garbled'])
    plan = inspect_pdf_routing(mixed)
    check(plan['total_pages'] == 4 and plan['native_pages'] == 2, 'mixed PDF page decisions')
    check(plan['ocr_page_numbers'] == [2, 4], 'mixed PDF original page mapping')
    with patch.dict(os.environ, {'STRICT_PROVIDER_SINGLE_ATTEMPT':'1', 'LLM_MODE':'cloud',
            'OCR_CLOUD_PROVIDER':'sarvam', 'SARVAM_OCR_LANGUAGE':'en-IN'}), \
            patch.object(D, 'CACHE_DIR', base/'cache'), \
            patch.object(R, '_SPEND_FILE', base/'usd.json'), \
            patch.object(D, '_digitise', side_effect=offline), S.new_run('native-background'):
        result = D.extract_document(base/'background.pdf')
        check(result['pages'][0]['method'] == 'native_pdf', 'real adapter shares local-only classifier')
        check(result['accounting'] == {}, 'native adapter dispatches zero OCR requests')
    fixture = base/'.env'
    fixture.write_text('NARRATIVE_WORKERS=4\nLLM_MAX_CONCURRENT_CALLS=5\n'
                       'SARVAM_OCR_CONTENT_TYPE=printed\nPOLICY_ENGINE=v1\n', encoding='utf-8')
    def fixture_load(_path, **kwargs):
        return load_dotenv(fixture, **kwargs)
    for strict in ('1', '0'):
        with patch.dict(os.environ, {'STRICT_PROVIDER_SINGLE_ATTEMPT':strict,
                'NARRATIVE_WORKERS':'1', 'LLM_MAX_CONCURRENT_CALLS':'1',
                'SARVAM_OCR_CONTENT_TYPE':'mixed', 'POLICY_ENGINE':'v2'}), \
                patch('dotenv.load_dotenv', side_effect=fixture_load):
            for _ in range(3):
                env_loader.load_project_env()
            check(os.environ['NARRATIVE_WORKERS'] == ('1' if strict == '1' else '4'), 'NARRATIVE_WORKERS strict=' + strict)
            check(os.environ['LLM_MAX_CONCURRENT_CALLS'] == ('1' if strict == '1' else '5'), 'LLM concurrency strict=' + strict)
            check(os.environ['SARVAM_OCR_CONTENT_TYPE'] == ('mixed' if strict == '1' else 'printed'), 'OCR option precedence strict=' + strict)
            check(os.environ['POLICY_ENGINE'] == ('v2' if strict == '1' else 'v1'), 'policy engine precedence strict=' + strict)
if options.source_folder:
    reports = {}
    for filename, expected_native, expected_ocr in [('Policy.pdf',9,0), ('JIR.pdf',0,2), ('MOM.pdf',0,2)]:
        with patch.object(D.httpx, 'HTTPTransport', side_effect=offline):
            report = inspect_pdf_routing(options.source_folder/filename)
        reports[filename] = report
        check(report['native_pages'] == expected_native, filename + ' actual native page count')
        check(report['sarvam_pages_required'] == expected_ocr, filename + ' actual OCR page count')
        check(report['total_pages'] == expected_native + expected_ocr, filename + ' actual total page count')
    from decimal import Decimal
    image_pages=0
    for filename in ('Container Movement Report.jpeg', 'DeStuffing Report.jpg', 'Incident Note.jpg'):
        with Image.open(options.source_folder/filename) as image:
            count=getattr(image,'n_frames',1)
            check(count==1 and image.format in ('JPEG','PNG'), filename + ' original single image')
            image_pages+=count
    potential = sum(r['sarvam_pages_required'] for r in reports.values()) + image_pages
    check(potential == 7 and Decimal(potential)*Decimal('.50') == Decimal('3.50'), 'local seven-page plan INR3.50 within INR20')
    with tempfile.TemporaryDirectory() as temp, \
            patch.dict(os.environ, {'STRICT_PROVIDER_SINGLE_ATTEMPT':'1', 'LLM_MODE':'cloud',
                'OCR_CLOUD_PROVIDER':'sarvam', 'SARVAM_OCR_LANGUAGE':'en-IN'}), \
            patch.object(D,'CACHE_DIR',Path(temp)/'cache'), \
            patch.object(R,'_SPEND_FILE',Path(temp)/'usd.json'), \
            patch.object(D.httpx,'HTTPTransport',side_effect=offline), \
            S.new_run('supplied-native-policy'):
        result=D.extract_document(options.source_folder/'Policy.pdf')
        check(len(result['pages'])==9 and all(p['method']=='native_pdf' for p in result['pages']),
              'actual policy through real strict adapter retains nine native pages')
        check(result['accounting']=={}, 'actual policy adapter makes zero Sarvam/provider attempts')
    if options.audit:
        options.audit.mkdir(parents=True, exist_ok=True)
        (options.audit/'local_routing_after.json').write_text(json.dumps(reports, indent=2, ensure_ascii=False), encoding='utf-8')
print(f'{CHECKS} checks, 0 failed')
