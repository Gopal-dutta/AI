"""Thirty offline adversarial shapes through shared evidence and report code.

Extraction/narrative answers are scripted, never claims about real-model quality.
Marine shapes verify shared evidence plus explicit unsupported-profile refusal;
they are not certified as implemented Marine report layouts.
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import _report_quality_fixture as FX
from tools._case_fixture import make_repo

BASE = Path(tempfile.mkdtemp(prefix='acceptance_'))
FX.offline(str(BASE))
from backend.rag.ingestion import _extract_text_from_file
from backend.rag.repo_fill import fill_exact_fields, pick_loss_item_list, policy_reference_values
from backend.rag.source_roles import classify_source_roles
from backend.rag.fact_semantics import inventory, loss_time_supported
from backend.rag.statement_fidelity import check as statement_check
from backend.rag.report_schema import get_schema
from tools.field_trace import trace

NAMES = ['Fire accidental impact', 'Fire actual fire', 'Flood', 'Theft',
         'Marine road accident', 'Wet cargo', 'WTG breakdown', 'Solar electrical failure',
         'Erection accident', 'Data-centre equipment', 'Native digital policy',
         'Bilingual policy', 'Mixed scanned/native policy', 'Handwritten JIR',
         'Actual statement', 'No statement', 'Tally shortage without damage',
         'Inventory with one damaged item', 'Multiple SI', 'Ambiguous excess',
         'Conflicting dates', 'Preliminary estimate and formal claim', 'Third-party property',
         'Unknown insurable interest', 'Cropped source', 'Long affected table',
         'Multi-sheet XLSX', 'Same filename changed source', 'Optional OCR metadata',
         'Regeneration after manual edit']
CHECKS = 0
ROWS = []
TRACES = []
ACCOUNTS = {
    1: 'An unidentified vehicle reportedly struck the container door; the cargo was intact.',
    2: 'The insured reported that fire burnt the equipment; the ignition source remains unknown.',
    3: 'The insured reported flood water entering the premises and wetting the stock.',
    4: 'The insured reported currency stolen from a locked box; physical equipment damage was not reported.',
    5: 'The driver reported a road accident damaging the carrier; the cargo condition awaits inspection.',
    6: 'The consignee reported wet cargo on delivery; the source of moisture is unconfirmed.',
    7: 'The operator reported a WTG converter trip; inspection recorded burnt terminals.',
    8: 'The operator reported a solar inverter electrical failure; the root cause is unconfirmed.',
    9: 'The contractor reported buckling during erection; the cause awaits investigation.',
    10: 'The operator reported damage to server equipment in the data centre.',
    23: 'The damaged property is reported to belong to a third party; the insured interest requires confirmation.',
    24: 'Ownership of the damaged property is not established; insurable interest requires confirmation.',
}


def ck(value, detail):
    global CHECKS
    CHECKS += 1
    assert value, detail


def input_document(number, text):
    path = BASE / ('source_%02d.txt' % number)
    path.write_text(text, encoding='utf-8')
    if number == 27:
        import openpyxl
        path = path.with_suffix('.xlsx')
        book = openpyxl.Workbook()
        book.active.append(['Document', text])
        hidden = book.create_sheet('Safe inventory')
        hidden.sheet_state = 'hidden'
        hidden.append(['Item', 'Damaged', 'Safe'])
        hidden.append(['Cartons', None, 20])
        book.save(path)
        docs = _extract_text_from_file(str(path))
        ck(len(docs) == 2 and docs[1].metadata['sheet_state'] == 'hidden', 'hidden sheet retained')
        ck('Cartons |  | 20' in docs[1].text, 'blank spreadsheet column retained')
        return path, docs
    if number in (11, 13, 25):
        import fitz
        from backend.ocr.native_pdf import inspect_pdf_routing
        path = path.with_suffix('.pdf')
        doc = fitz.open()
        page = doc.new_page()
        page.insert_textbox(fitz.Rect(30, 30, 550, 750), text)
        if number == 13:
            doc.new_page()
        doc.save(path)
        doc.close()
        route = inspect_pdf_routing(path)
        ck(route['pages'][0]['route'] == 'NATIVE_ACCEPTED', 'native evidence accepted')
        if number == 13:
            ck(route['ocr_page_numbers'] == [2], 'original mixed page numbers')
            with patch('backend.ocr.engine.extract_pdf_text', return_value={'pages': [
                {'page': 1, 'text': text, 'method': 'native_pdf'},
                {'page': 2, 'text': 'Recorded scan appendix', 'method': 'fake_ocr'}]}):
                return path, _extract_text_from_file(str(path))
        return path, _extract_text_from_file(str(path))
    if number == 14:
        from PIL import Image
        path = path.with_suffix('.png')
        Image.new('RGB', (100, 100), 'white').save(path)
        with patch('backend.ocr.engine.extract_image_text', return_value=text):
            return path, _extract_text_from_file(str(path))
    return path, _extract_text_from_file(str(path))


class Answers:
    def __init__(self, sentence):
        self.sentence, self.calls = sentence, []

    def cached_complete(self, prompt, *args, **kwargs):
        self.calls.append(str(prompt)[:80])
        return self.sentence

    complete = cached_complete


for number, name in enumerate(NAMES, 1):
    start_checks = CHECKS
    policy = 'SYN-POL-%03d' % number
    item = 'Equipment %03d' % number
    note = f'The insured reported damage to {item}. The cause remains subject to confirmation.'
    if number in ACCOUNTS:
        note = ACCOUNTS[number] + f' The item reference is {item}.'
    text = ('POLICY SCHEDULE\nPolicy No: '+policy+'\nSum insured: Rs. 1,00,000\n'
            'Excess: Rs. 10,000\nJoint inspection report\nDate of loss: 04-10-2026\n'+note+'\n'
            'The survey recorded the condition of the equipment at the insured premises.\n')
    if number == 12:
        text += '\nबीमा पॉलिसी — recorded bilingual heading\n'
    path, parsed = input_document(number, text)
    ck(bool(parsed), name+' parsing')
    source = '\n'.join(d.text for d in parsed)
    if number == 12:
        ck('बीमा पॉलिसी' in source, 'Unicode evidence retained')
    roles = classify_source_roles(source)
    ck('POLICY_CONTRACT' in roles and 'SURVEY_OBSERVATION' in roles, name+' multi-role')
    rows = [{'item': item, 'condition': 'Reported damaged', 'quantity': '1', 'unit': 'No.'},
            {'item': 'Unrelated cartons', 'condition': 'Intact', 'quantity': '20'}]
    if number == 17:
        rows = [{'item': 'Cargo cartons', 'category': 'Tally shortage', 'quantity': '2'}]
    if number == 26:
        rows = [{'item': 'Damaged unit %03d' % i, 'condition': 'Bent', 'quantity': '1'} for i in range(1, 81)]
    facts = {'policy_no': policy, 'date_of_loss': '04-10-2026', 'item_quantities': rows,
             'estimated_loss': 'Rs. 20,000', 'claim_bill_amount': 'Rs. 27,000'}
    repo = make_repo({path.name: {'doc_type': 'JIR', 'fields': facts, 'source_roles': roles,
                                 'field_pages': {k: '1' for k in facts}}})
    repo['_cache_bundle'] = f'===== DOCUMENT: {path.name} (TYPE: JIR) =====\n[p1]\n'+source
    selected = pick_loss_item_list(repo)
    ck((selected is None) if number == 17 else len(selected[0]) == len(rows)-int(number != 26), name+' affected property')
    typed = inventory(repo)
    ck({x['amount_type'] for x in typed['amounts']} == {'INITIAL_ESTIMATE', 'FORMAL_CLAIM'}, name+' distinct amount meanings')
    ck(typed['events'][0]['event_type'] == 'INCIDENT', name+' chronology')
    if number == 21:
        repo['documents']['later.txt'] = {'doc_type': 'MOM', 'fields': {'date_of_loss': '05-10-2026'}}
        ck(len([x for x in inventory(repo)['events'] if x['event_type'] == 'INCIDENT']) == 2,
           'conflicting incident dates remain source-specific')
        repo['_cache_bundle'] += '\nMeeting at 15:30. Incident occurred at 08:00.'
        ck(not loss_time_supported(repo, {'source': path.name, 'value': '15:30'}), 'meeting not incident time')
    statement = 'I did not see a collision.' if number == 15 else 'Statement recorded = Yes'
    record = {'source_language': 'English', 'transcription_original': statement, 'translation_english': statement}
    status = statement_check(record, statement, number == 14)['status']
    ck((status == 'VERIFIED') == (number == 15), name+' statement gate')
    if number == 28:
        from backend.ocr.engine import _content_key
        old_stat = path.stat()
        old_hash = _content_key(str(path), old_stat.st_size, old_stat.st_mtime)
        path.write_text(text.replace('1,00,000', '2,00,000'), encoding='utf-8')
        os.utime(path, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns))
        ck(_content_key(str(path), old_stat.st_size, old_stat.st_mtime) != old_hash, 'same size/mtime changed bytes')
    if number == 29:
        from backend.ocr.sarvam_doc_ai import _page_content
        observed = json.loads((Path(__file__).parent/'fixtures/sarvam_digitise_probe.json').read_text())
        observed['synthetic.pdf/metadata/page_001.json']['optional_future_metadata'] = {'harmless': []}
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as zipped:
            for key, value in observed.items():
                zipped.writestr(key, json.dumps(value) if key.endswith('.json') else value)
        content = _page_content(archive.getvalue(), 'synthetic.pdf', [0], 'completed',
                               dict(pages_total=1, pages_processed=1, pages_succeeded=1, pages_failed=0), 'en-IN')
        ck('five red pencils' in content[1], 'optional OCR metadata tolerated with provenance')
    if number == 25:
        # An incomplete statement transcribed from a cropped page cannot pass
        # merely because its remaining words match the stored OCR.
        clipped = {'transcription_original': 'I saw the', 'translation_english': 'I saw the', 'source_language': 'English'}
        ck(statement_check(clipped, 'I saw the', True)['status'] != 'VERIFIED', 'cropped image transcription withheld')
    if number in (5, 6):
        # Marine cargo ILA is its OWN profile (report_schema.ILA_MARINE): shipment
        # particulars, never an Engineering project / security section. Any other
        # Marine layout is still refused explicitly, never borrowed.
        _ms = get_schema('Marine', 'ILA', 'Cargo')
        _secs = {f.section for f in _ms}
        ck('7. SHIPMENT PARTICULARS' in _secs and {'consignor', 'consignee', 'lr_no'} <= {f.key for f in _ms},
           'Marine cargo ILA carries its own shipment particulars')
        ck(not [x for x in _secs if 'PROJECT' in x or 'SECURITY' in x],
           'Marine cargo ILA never borrows an Engineering project / security section')
        try:
            get_schema('Marine', 'FSR', 'Cargo')
        except ValueError as exc:
            ck('REPORT_PROFILE_UNSUPPORTED' in str(exc), 'an unimplemented Marine layout is refused explicitly')
        else:
            raise AssertionError('Marine FSR silently borrowed an Engineering layout')
        ROWS.append({'case': name, 'status': 'MARINE_CARGO_PROFILE', 'checks': CHECKS-start_checks,
                     'limitation': 'Marine cargo ILA output is certified end to end by test_final_blocker_e2e; '
                                   'Marine FSR is not implemented.'})
        continue
    fields, prov = fill_exact_fields(repo, {}, {})
    fields.update(ref_no='SYN/CORPUS/%03d' % number, insured='Synthetic Corpus Ltd.',
                  insurer='Synthetic Assurance Ltd.', policy_no=policy,
                  type_of_policy='Synthetic equipment policy', policy_period='01-01-2026 to 31-12-2026',
                  date_of_loss='04-10-2026', location_of_loss='Synthetic premises',
                  affected_item_name=item if selected else '',
                  policy_excess='Rs. 10,000',
                  preamble='The survey concerns the recorded loss at the synthetic premises.',
                  si_ai_rows=json.dumps([{'description': item, 'amount': '1,00,000', 'level': 1,
                                          'selected': True, 'applies_to_loss': True}]))
    if number in (19, 20):
        entries = [{'list': 'sum_insured' if number == 19 else 'excess', 'decision': 'uncertain',
                    'section': 'Section II', 'name': 'Recorded limit' if number == 19 else '5% minimum Rs. 10,000',
                    'amount': '9,00,000' if number == 19 else '', 'source_file': path.name, 'source_pages': '1'}]
        if number == 20:
            entries = [dict(entries[0], section=section, name=wording) for section, wording in (
                ('Section I AOG', '5% minimum Rs. 10,000'), ('Section I other', 'Rs. 5,000'),
                ('Section II pollution', '5% minimum Rs. 10,000'),
                ('Section II laden reefer', '5% minimum Rs. 10,000'), ('Section II other', 'Rs. 5,000'))]
        if number == 19:
            # an unresolved Sum Insured value prints labelled, its row says why
            fields['policy_reference_values'] = policy_reference_values(entries)
            ck('Recorded limit' in fields['policy_reference_values'] and '9,00,000' in fields['policy_reference_values'],
               name+' extracted value survives uncertainty')
        else:
            # every recorded excess provision prints; applicability stays unresolved
            from backend.rag.repo_fill import project_excess
            fields['_policy_selection'] = json.dumps(entries)
            project_excess(repo, fields, prov)
            _inv = fields.get('policy_excess_inventory', '')
            ck(fields.get('applicable_excess') == 'Requires confirmation'
               and all(sec in _inv for sec, _w in (('Section I AOG', 0), ('Section I other', 0),
                                                   ('Section II pollution', 0), ('Section II laden reefer', 0),
                                                   ('Section II other', 0))),
               name+' extracted value survives uncertainty')
    case = dict(fields=fields, prov=prov, repo=repo, department='Engineering', report_type='ILA',
                sub_type='WTG' if number == 7 else 'Erection' if number == 9 else 'Solar', router=Answers(note))
    h = FX.Harness(case, 'synthetic_corpus_%03d' % number)
    timings = {}
    started = time.perf_counter()
    h.prepare_narrative()
    timings['scripted_narrative_s'] = round(time.perf_counter()-started, 4)
    started = time.perf_counter()
    handed = h.handed()
    timings['builder_read_s'] = round(time.perf_counter()-started, 4)
    call_count = len(case['router'].calls)
    if number == 30:
        handed['policy_no'] = 'SURVEYOR-VERIFIED-030'
        policy = handed['policy_no']
    started = time.perf_counter()
    report = h.generate(copy.deepcopy(handed))
    timings['canonical_generation_s'] = round(time.perf_counter()-started, 4)
    snapshot = copy.deepcopy(report)
    started = time.perf_counter()
    docx = h.R._render_docx(report, h.sid)
    timings['docx_s'] = round(time.perf_counter()-started, 4)
    started = time.perf_counter()
    pdf = h.R._render_pdf(report, h.sid)
    timings['pdf_s'] = round(time.perf_counter()-started, 4)
    ck(report == snapshot, name+' immutable canonical snapshot')
    ck(len(case['router'].calls) == call_count, name+' zero read/render generation')
    dt, pt = FX.flat(FX.docx_text(docx)), FX.flat(FX.pdf_text(pdf))
    ck(policy in dt and policy in pt, name+' policy number parity')
    ck('10,000' in dt and '10,000' in pt, name+' excess parity')
    ck('1,00,000' in dt and '1,00,000' in pt, name+' SI parity')
    ck('Unrelated cartons' not in dt+pt, name+' zero unrelated inventory')
    if number == 26:
        ck('Damaged unit 080' in dt and 'Damaged unit 080' in pt, 'long table final row survives')
    if number in (19, 20):
        ck('requires confirmation' in dt.lower() and 'requires confirmation' in pt.lower(),
           name+' unselected policy reference renders')
    if number == 20:
        ck('laden reefer' in dt.lower() and 'laden reefer' in pt.lower(), 'all ambiguous excess contexts retained')
    t = trace({'facts': [{'field': 'policy_no', 'value': policy, 'source': path.name, 'page': 1}],
               'stages': {'extracted': {'policy_no': policy}, 'canonical': report['raw_fields'], 'builder': handed},
               'rendered': {'docx': docx, 'pdf': pdf}})
    ck(all(v == 'MATCH' for v in t['facts'][0]['stages'].values()), name+' field trace')
    TRACES.append({'case': name, **t})
    ROWS.append({'case': name, 'status': 'PASS_SHARED_PATH', 'checks': CHECKS-start_checks,
                 'timings': timings,
                 'fake_narrative_calls': call_count, 'read_render_calls': 0,
                 'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                 'roles': roles, 'docx': str(docx), 'pdf': str(pdf)})
    print('PASS', number, name, flush=True)

ck(FX.NET['calls'] == 0, 'zero real network attempts')
Path('audit').mkdir(exist_ok=True)
Path('audit/global_acceptance.json').write_text(json.dumps({'cases': ROWS,
    'scope': 'Scripted extraction outputs; real shared mapping, guards, Builder payload and renderers. '
             'Scenario names do not certify specialized peril inference, handwriting recognition or real translation.',
    'real_provider_calls': 0, 'checks': CHECKS}, indent=2), encoding='utf-8')
Path('audit/global_field_trace.json').write_text(json.dumps(TRACES, indent=2), encoding='utf-8')
print(f'{CHECKS} checks, 0 failed')
