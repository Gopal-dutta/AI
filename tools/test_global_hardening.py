"""Generic adversarial regressions. Offline; no application orchestration."""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
CHECKS, FAILURES = 0, []


def test(name, fn):
    global CHECKS
    CHECKS += 1
    try:
        fn()
        print('PASS', name)
    except Exception as exc:
        FAILURES.append(name)
        print('FAIL', name, type(exc).__name__, str(exc))


def expect(condition):
    assert condition


def affected():
    from backend.rag.repo_fill import pick_loss_item_list
    from tools._case_fixture import make_repo
    for category in ('Cargo tally', 'Inventory', 'Shortage', 'Safe stock', 'Unaffected property'):
        repo = make_repo({'arbitrary.xlsx': {'doc_type': 'GENERAL', 'fields': {
            'item_quantities': [{'item': 'Cartons', 'quantity': '12', 'category': category}]}}})
        assert pick_loss_item_list(repo) is None, category
    repo = make_repo({'inspection.txt': {'doc_type': 'JIR', 'fields': {'item_quantities': [
        {'item': 'Container door', 'condition': 'Bent and damaged', 'quantity': '1'},
        {'item': 'Cargo cartons', 'condition': 'Intact', 'quantity': '50'},
        {'item': 'Spare cartons', 'category': 'Shortage', 'quantity': '2'}]}}})
    result = pick_loss_item_list(repo)
    assert result and [r['item'] for r in result[0]] == ['Container door']


def statement_deletion():
    from backend.rag.statement_fidelity import check
    prefix = 'I saw the truck near the main gate early in the morning while on duty.'
    src = prefix + ' I saw no collision.'
    rec = dict(transcription_original=prefix, translation_english=prefix, source_language='English')
    assert check(rec, src, False)['status'] != 'VERIFIED'


def statement_translation():
    from backend.rag.statement_fidelity import check
    src = 'I did not see the truck hit the container.'
    rec = dict(transcription_original=src, translation_english='I saw the truck hit the container.',
               source_language='English')
    assert check(rec, src, False)['status'] != 'VERIFIED'


def statement_metadata():
    from backend.rag.statement_fidelity import check
    src = 'Statement recorded = Yes'
    rec = dict(transcription_original=src, translation_english=src, source_language='English')
    assert check(rec, src, False)['status'] != 'VERIFIED'


def statement_source_identity():
    from backend.rag.statement_fidelity import source_text
    repo = {'_cache_bundle': '===== DOCUMENT: witness-other.txt (TYPE: STATEMENT) =====\n'
                            '[Page 1]\nI saw a collision.\n'}
    assert not source_text(repo, {'source_document': 'witness.txt'})


def field_accounting():
    from backend.rag.fact_audit import audit_facts
    from tools._case_fixture import make_repo
    repo = make_repo({'note.txt': {'doc_type': 'INTIMATION', 'fields': {'reported_loss': 'Container door bent'}}})
    repo['_cache_bundle'] = '===== DOCUMENT: note.txt (TYPE: INTIMATION) =====\n[Page 1]\nContainer door bent'
    audit = audit_facts(repo, {}, {}, 'Fire', [])
    assert audit['counts']['unaccounted'] == 1, audit['counts']


def structured_parsing():
    from backend.rag.ingestion import _extract_text_from_file
    from docx import Document
    import openpyxl
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/'ordered.docx'
        doc = Document()
        doc.add_paragraph('DAMAGED ITEMS')
        doc.add_table(rows=1, cols=1).cell(0, 0).text = 'Door bent'
        doc.add_paragraph('UNAFFECTED ITEMS')
        doc.add_table(rows=1, cols=1).cell(0, 0).text = 'Cargo intact'
        doc.save(path)
        text = _extract_text_from_file(str(path))[0].text
        assert text.index('Door bent') < text.index('UNAFFECTED ITEMS'), text
        path = Path(tmp)/'columns.xlsx'
        wb = openpyxl.Workbook()
        wb.active.append(['Item', 'Damaged', 'Safe'])
        wb.active.append(['Cartons', None, 20])
        wb.active.append(['Total', '=SUM(B2:B2)', None])
        wb.save(path)
        parsed = _extract_text_from_file(str(path))[0]
        text = parsed.text
        assert 'Cartons |  | 20' in text, text
        assert '[FORMULA_REQUIRES_CONFIRMATION: =SUM(B2:B2)]' in text
        assert parsed.metadata['unresolved_formula_cells'] == ['B3']


def cache_identity():
    from backend.rag import field_cache as fc
    with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {'FIELD_CACHE_DIR': tmp}):
        assert fc.save_fields('A/B', 'ILA', {'insured': 'First'})
        assert fc.load_common_fields('A_B') == {}, 'sanitizer collision crossed cases'


def roles_and_variations():
    from backend.rag.source_roles import classify_source_roles, property_evidence
    for text in ('Joint inspection report\nCargo tally sheet\nInventory',
                 'JOINT INSPECTION REPORT\nCargo  tally sheet\nInventory'):
        assert set(classify_source_roles(text)) >= {'SURVEY_OBSERVATION', 'CARGO_TALLY', 'INVENTORY'}
    for row in ({'item': 'Pump', 'condition': 'damaged'}, {'condition': 'damaged', 'item': 'Pump', 'extra': []}):
        assert property_evidence(row, {})['relationship'] == 'DAMAGED_PROPERTY'
    assert property_evidence({'item': 'Pump', 'condition': 'not damaged'}, {})['relationship'] == 'UNAFFECTED_PROPERTY'
    assert property_evidence({'item': 'Spare repair parts', 'category': 'Inventory'}, {})['relationship'] == 'INVENTORY'
    assert property_evidence({'item': 'Pump', 'condition': 'requires repair'}, {})['relationship'] == 'DAMAGED_PROPERTY'


def amount_and_event_roles():
    from backend.rag.fact_semantics import inventory, loss_time_supported
    from tools._case_fixture import make_repo
    repo = make_repo({'notes.txt': {'doc_type': 'MOM', 'fields': {
        'estimated_loss': 'Rs. 2,00,000', 'intimated_loss': 'Rs. 2,70,000',
        'meeting_time': '15:30', 'date_of_loss': '04-10-2026'}}})
    facts = inventory(repo)
    assert [r['amount_type'] for r in facts['amounts']] == ['INITIAL_ESTIMATE', 'INTIMATED_LOSS']
    assert [r['event_type'] for r in facts['events']] == ['MEETING', 'INCIDENT']
    repo['_cache_bundle'] = '===== DOCUMENT: notes.txt (TYPE: MOM) =====\n[p1]\nMeeting at 15:30. Incident occurred at 08:00.'
    assert not loss_time_supported(repo, {'source': 'notes.txt', 'value': '15:30'})
    assert loss_time_supported(repo, {'source': 'notes.txt', 'value': '08:00'})


def cache_concurrency_and_manual():
    from backend.rag import field_cache as fc
    from concurrent.futures import ThreadPoolExecutor
    with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {'FIELD_CACHE_DIR': tmp}):
        with ThreadPoolExecutor(max_workers=6) as pool:
            assert all(pool.map(lambda i: fc.save_fields('Case', 'R'+str(i), {'insured': str(i)}), range(12)))
        assert len(fc.get_cached_report_types('Case')) == 12
        fc.save_fields('Case', 'ILA', {'ila_occurrence': 'Surveyor edit'}, {'ila_occurrence': {'source': 'manual'}})
        fc.refresh_stale_values('Case', {}, ['ila_occurrence'])
        assert fc.load_report_type_fields('Case', 'ILA')['ila_occurrence'] == 'Surveyor edit'


def translation_requires_review():
    from backend.rag.statement_fidelity import check, verified_statement
    src = 'मैंने 12 बजे टक्कर नहीं देखी।'
    rec = dict(transcription_original=src, translation_english='I saw a collision at 12.', source_language='Hindi')
    assert check(rec, src, False)['status'] != 'VERIFIED'
    # 2026-10-15: a statement supports attributed testimony only while its completeness is
    # ESTABLISHED; a surveyor's edit of the English is never that (nor an approval)
    assert not verified_statement({'fire_statement': rec, 'fire_eyewitness': 'I did not see a collision at 12.'},
                                  {'fire_eyewitness': {'source': 'manual'}})
    assert verified_statement({'fire_statement': dict(rec, completeness='COMPLETE'),
                               'fire_eyewitness': 'I did not see a collision at 12.'},
                              {'fire_eyewitness': {'source': 'manual'}})


def report_profile_edits():
    from backend.db.user_overrides_db import report_fields
    state = {'report_field_overrides': {'fire:ILA': {'fire_eyewitness': 'Own statement', 'insured': 'Edit'}}}
    assert report_fields(state, 'Fire', 'ILA')['insured'] == 'Edit'
    assert report_fields(state, 'Fire', 'FSR') == {}
    assert report_fields(state, 'Engineering', 'ILA') == {}


def forced_read_never_generates():
    from backend.api import report as R
    req = R.ReportRequest(session_id='synthetic', department='Fire', report_type='ILA', force_regenerate=True)
    with patch.object(R, '_gen_report_narrative', side_effect=AssertionError('provider capable path')):
        R._resolve_narrative_locked(req, {}, {}, {}, 'ILA', True, [], False, generate=False)


def lifecycle_and_trace():
    from backend.rag.report_contract import field_statuses, lint_text
    from tools.field_trace import trace
    result = field_statuses({}, {'policy_no', 'preamble'}, 'PRE_NARRATIVE')
    assert result['policy_no']['status'] == 'SUPPORTED_BUT_MISSING'
    assert result['preamble']['status'] == 'AWAITING_OWNER_STAGE'
    assert lint_text('To Be Filled By User') == ['PLACEHOLDER_PRESENT']
    result = trace({'facts': [{'field': 'policy_no', 'value': 'ABC', 'source': 'policy.txt', 'page': 1}],
                    'stages': {'extracted': {'policy_no': 'ABC'}, 'canonical': {'policy_no': 'WRONG'}, 'builder': {}}})
    assert result['facts'][0]['stages'] == {'extracted': 'MATCH', 'canonical': 'MISMATCH',
        'builder': 'SUPPORTED_BUT_MISSING', 'docx': 'STAGE_UNAVAILABLE', 'pdf': 'STAGE_UNAVAILABLE'}


def deletions_and_si_labels():
    from backend.rag import field_cache as fc
    from backend.rag.repo_fill import fill_exact_fields
    from tools._case_fixture import make_repo
    with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {'FIELD_CACHE_DIR': tmp}):
        fc.save_fields('case', 'ILA', {'insured': 'Old'})
        fc.save_fields('case', 'ILA', {'insured': ''})
        assert 'insured' not in fc.load_common_fields('case')
    repo = make_repo({'policy.txt': {'doc_type': 'POLICY', 'fields': {
        'sum_insured': {'MD Fire': '100000', 'Liability limit': '9000000'}}}})
    fields, prov = fill_exact_fields(repo, {}, {})
    text = fields.get('sum_insured_table', '')
    assert 'MD Fire' in text and 'Liability limit' in text, fields
    assert prov['sum_insured_table']['applicability'] == 'REQUIRES_CONFIRMATION'


def mismatched_accounting():
    from backend.rag.fact_audit import audit_facts
    from tools._case_fixture import make_repo
    repo = make_repo({'policy.txt': {'doc_type': 'POLICY', 'fields': {'policy_no': 'POL-123'}}})
    result = audit_facts(repo, {'policy_no': 'POL-999'}, {'policy_no': {'source': 'repo:policy.txt'}},
                         'Fire', ['policy_no'])
    assert result['counts']['unaccounted'] == 1, result['counts']


def page_gap_provenance():
    from backend.rag.ingestion import _chunk_documents
    from llama_index.core.schema import Document
    docs = [Document(text=('Source page %s contains this detailed inspection observation. ' % p)*40,
                     metadata={'page': p, 'file_name': 'gaps.pdf'}) for p in (1, 3)]
    nodes = _chunk_documents(docs)
    assert {n.metadata['page'] for n in nodes} == {1, 3}


def saved_failure_shapes():
    from backend.rag.report_prefetch import _extract_jir_regex_fields
    from backend.rag.policy_particulars import build_policy_particulars
    from tools._case_fixture import make_repo
    line = 'CCTV: 18 Nos. Cameras. ' + 'The surveyor asked for footage of the incident. ' * 3 + 'The insured reported that recording was not functioning.'
    assert _extract_jir_regex_fields(line, {})['cctv_detail'].endswith('recording was not functioning.')
    repo = make_repo({'policy.txt': {'doc_type': 'POLICY', 'ps_skipped': 'structure incomplete',
                     'fields': {'policy_no': 'SYN-12', 'insured': 'Synthetic Ltd.', 'policy_period': '2026'}}})
    out = build_policy_particulars(repo, [('policy.txt', 1, 'Policy Schedule SYN-12')], 'SYN-12')
    assert out['primary']['source_document'] == 'policy.txt'
    from backend.rag.repo_fill import fill_exact_fields
    repo = make_repo({'note.txt': {'doc_type': 'JIR', 'fields': {'estimated_loss': '200000'}}})
    fields, _ = fill_exact_fields(repo, {}, {})
    assert fields.get('initial_estimate') and not fields.get('md_intimated_loss')


def workspace_revisions():
    from backend.api import report as R
    from concurrent.futures import ThreadPoolExecutor
    with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {'UPLOAD_DIR': tmp}):
        req = R.ReportRequest(session_id='revision_case', report_type='ILA', department='Fire')
        with ThreadPoolExecutor(max_workers=4) as pool:
            paths = list(pool.map(lambda i: R._save_workspace_report(req, {'marker': i}, {'insured': str(i)}, {}), range(12)))
        assert all(paths)
        result = json.loads(Path(paths[-1]).read_text(encoding='utf-8'))
        assert result['revision'] == 12, result['revision']


def narrative_revision_and_empty_sections():
    from backend.api import report as R
    with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {'UPLOAD_DIR': tmp}):
        marker = R.narrative_marker('ILA', 'Fire')
        current = {'source_revision': 'new', R.NARRATIVE_ASSET_KEY: marker, 'fire_eyewitness': ''}
        path = Path(R._workspace_report_path('case', 'ILA'))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'department': 'Fire', 'fields': current}), encoding='utf-8')
        asset = Path(R._narrative_asset_path('case', 'ILA'))
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.write_text(json.dumps(dict(current, fire_eyewitness='Obsolete testimony')), encoding='utf-8')
        assert R._saved_narrative('case', 'ILA', ['fire_eyewitness'], department='Fire',
                                 source_revision='new') == {R.NARRATIVE_ASSET_KEY: marker}
        assert R._saved_narrative('case', 'ILA', ['fire_eyewitness'], department='Fire',
                                 source_revision='changed') == {}


def unsupported_profile_diagnostic():
    from backend.api import report as R
    from fastapi import HTTPException
    for department, report_type in [('Marine', 'ILA'), ('Fire', 'FSR')]:
        try:
            R._generate_report_impl(R.ReportRequest(session_id='unsupported', department=department,
                                                    report_type=report_type))
        except HTTPException as exc:
            assert exc.status_code == 422
            assert exc.detail['code'] == 'REPORT_PROFILE_UNSUPPORTED'
            assert not exc.detail['provider_called']
        else:
            raise AssertionError('unsupported profile reached generation')


for name, fn in [('unrelated affected rows', affected), ('statement omission', statement_deletion),
                 ('statement changed translation', statement_translation), ('statement metadata only', statement_metadata),
                 ('statement exact source', statement_source_identity), ('material fact actually retained', field_accounting),
                 ('structured document order and columns', structured_parsing), ('cache case identity', cache_identity),
                 ('roles and harmless variation', roles_and_variations), ('amount/event roles', amount_and_event_roles),
                 ('atomic cache and manual retention', cache_concurrency_and_manual),
                 ('translation requires source review', translation_requires_review),
                 ('report-type manual edit isolation', report_profile_edits),
                 ('forced render is provider-free', forced_read_never_generates),
                 ('lifecycle and differential trace', lifecycle_and_trace),
                 ('deletion and SI labels', deletions_and_si_labels),
                 ('wrong value not accounted', mismatched_accounting),
                 ('blank page gaps preserve citation', page_gap_provenance),
                 ('atomic workspace revisions', workspace_revisions),
                 ('narrative revision and intentional blanks', narrative_revision_and_empty_sections),
                 ('unsupported profile API diagnostic', unsupported_profile_diagnostic),
                 ('saved failure shapes', saved_failure_shapes)]:
    test(name, fn)
print(f'{CHECKS} checks, {len(FAILURES)} failed')
raise SystemExit(bool(FAILURES))
