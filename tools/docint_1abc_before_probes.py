"""Offline baseline probes only. Does not repair application code or claim data."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
AUDIT = Path('D:/ClaimBrain_review/docint_1abc_correction_20261126')
attempts = []


def poison(*args, **kwargs):
    attempts.append('blocked transport')
    raise AssertionError('offline transport sentinel')


_original_connect = socket.socket.connect
def guarded_connect(self, address, *args, **kwargs):
    if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1', 'localhost'):
        return _original_connect(self, address, *args, **kwargs)
    return poison(address)
socket.socket.connect = guarded_connect
socket.create_connection = poison
from tools._test_workspace import TestWorkspace
from backend.docint import analysis, gef, invoice, service, tables
from backend.docint.loader import load_document
from backend.docint.schemas import DocumentFact, SourceRef

results = []


def record(name, correct, observed):
    results.append(dict(probe=name, expected_contract_pass=bool(correct), observed=observed))


def doc(text, name='synthetic.txt'):
    return dict(name=name, sha256=hashlib.sha256(text.encode()).hexdigest(), modality='text',
                capability={'status': 'ADMITTED'}, ext='.txt', grids=[], abstained=[],
                pages=[dict(page=1, sheet='', text=text, method='txt', ocr_required=False,
                            ocr_available=False, signals={}, flags=[])])


def parse(text):
    d = doc(text)
    return invoice.parse_invoice(d, tables.extract_tables(d))


TITLE = 'TAX INVOICE\nInvoice No: INV-321\nCurrency: INR\n'
ITEM = 'Description | Quantity | Rate | Amount\nCable | 2 | 50.00 | 101.00\n'


def main():
    with TestWorkspace('docint-1abc-before', max_active=3) as ws:
        env = ws.environment()
        with patch.dict(os.environ, env):
            folder = Path(env['TEMP'])
            for name, text in [
                ('complaint', 'We dispute the tax invoice submitted by the vendor...'),
                ('future', 'We shall issue a tax invoice after delivery.'),
                ('independent_correspondence', 'Our solicitor challenges the commercial invoice as unauthorised.'),
                ('independent_future', 'A retail invoice will follow when the equipment is commissioned.'),
                ('electricity', 'BILL OF SUPPLY FOR ELECTRICITY\nConsumer No: 123\nMeter No: 456\nGSTIN: 24ABCDE1234F1Z5\nCGST 9\nGrand Total 118'),
            ]:
                c = analysis.analyse_document(doc(text))
                primary = c['classification']['primary']
                correct = primary == 'ELECTRICITY_BILL' and c['invoice'] is None if name == 'electricity' else primary != 'TAX_INVOICE'
                record(name, correct, dict(classification=c['classification'], invoice_ran=c['invoice'] is not None))

            text = 'Stock Register\nDescription | Quantity | Balance\n' + '\n'.join(f'SKU-{i} | {i} | {i}' for i in range(10000))
            c = analysis.analyse_document(doc(text))
            record('full_table_retention', 'full_extraction' in c or 'full_analysis' in c,
                   dict(extracted_rows=tables.extract_tables(doc(text))[0].n_rows, card_tables=c['tables'], keys=list(c)))

            for attr in ('rowspan', 'colspan'):
                html = ("<table><tr><td rowspan='2'>Cable</td><td>2</td><td>50</td></tr><tr><td>3</td><td>60</td></tr></table>" if attr == 'rowspan' else
                        "<table><tr><td colspan='2'>Cable</td><td>50</td></tr><tr><td>A</td><td>2</td><td>60</td></tr></table>")
                rows = [[c.text for c in r] for r in tables.extract_tables(doc(html))[0].rows]
                record('single_quoted_' + attr, len(rows[0]) == 3 and len(rows[1]) == 3, rows)

            from docx import Document
            file = folder / 'merged.docx'
            word = Document()
            table = word.add_table(rows=2, cols=4)
            for cell, value in zip(table.rows[0].cells, ['Description', 'Quantity', 'Rate', 'Amount']):
                cell.text = value
            table.cell(1, 0).merge(table.cell(1, 1)).text = 'Cable'
            table.cell(1, 2).text, table.cell(1, 3).text = '50', '100'
            word.save(file)
            d = load_document(str(file), ocr_reader=lambda _: None)
            ts = tables.extract_tables(d)
            row = [c.__dict__ for c in ts[0].rows[1]]
            record('docx_merged_mapping', len(row) == 4, row)
            record('docx_unverified_page', all(c.ref.page is None for t in ts for r in t.rows for c in r), row)

            aligned = parse(TITLE + 'Description    Quantity    Rate    Amount\nCable                      50.00   100.00')
            record('aligned_missing_middle', not aligned['lines'] or 'quantity' not in aligned['lines'][0]['fields'] or aligned['lines'][0]['fields']['quantity']['status'] == 'REQUIRES_REVIEW', aligned['lines'])
            ids = parse('TAX INVOICE\nInvoice #: INV-765\nPO No: PO-456\nGRN: GRN-654\nE-way Bill No: 123456789012\nChallan No: CH-789\nLR No: LR-321')
            record('identifier_labels', ids['header'].get('invoice_number', {}).get('value') == 'INV-765', ids['header'])

            text = TITLE + 'Description | Quantity | Rate | Amount\nCable | 2 | 50 | 100\n\nDescription | Quantity | Rate | Amount\nCable | 4 | 25 | 100'
            inv = parse(text)
            record('legitimate_line_dedup', len(inv['lines']) == 2, inv)
            inv = parse(TITLE + 'Total: 100\nCGST 9\nSGST 9')
            record('pretax_total', 'grand_total' not in inv['totals'], inv['totals'])
            inv = parse('CREDIT NOTE\nCredit Note No: CN-123\nDescription | Quantity | Rate | Amount\nCable | 2 | 50.00 | -100.00\n\nSubtotal: -100.00\nCGST -9.00\nSGST -9.00\nGrand Total: -118.00')
            record('negative_line', inv['lines'][0]['fields']['amount']['status'] != 'REQUIRES_REVIEW', inv)
            inv = parse(TITLE + ITEM)
            record('printed_precision', any(c['check'] == 'LINE_AMOUNT' and c['status'] == 'MISMATCH' for c in inv['checks']), inv)
            inv = parse(TITLE + 'Tax inclusive\nDescription | Quantity | Rate | Amount | GST % | GST Amount\nCable | 1 | 118.00 | 118.00 | 18% | 18.00\n\nGrand Total: 118.00')
            record('inclusive_tax', not any(c['status'] == 'MISMATCH' for c in inv['checks']) and 'tax_interpretation' in inv, inv)
            inv = parse(TITLE + ITEM.replace('101.00', '100.00') + '\nGrand Total: 100.00')
            line_ids = {f['fact_id'] for l in inv['lines'] for k, f in l['fields'].items() if k in ('amount', 'quantity', 'rate')}
            gt = [c for c in inv['checks'] if c['check'] == 'GRAND_TOTAL']
            record('grand_total_lineage', bool(gt) and bool(set(gt[0]['inputs']) & line_ids), gt)

            f = DocumentFact('unit.txt', 'hash', 'power', '12.00', SourceRef('unit.txt', 'hash', method='txt', column=3), unit='kW').finalize()
            ef, _ = gef.to_evidence({'facts': [f.to_dict()]}, 'synthetic')
            record('gef_unit_column', ef[0].unit == 'kW' and getattr(ef[0].locator, 'column', None) == 3, ef[0].to_dict())
            c = analysis.analyse_document(doc(TITLE + 'Grand Total: 118.00\nGrand Total: 120.00'))
            hidden = {f['fact_id'] for readings in c['invoice']['conflicts'].values() for f in readings}
            forwarded = {f['fact_id'] for f in c['facts']}
            record('conflicting_readings', hidden <= forwarded, dict(hidden=sorted(hidden), forwarded=sorted(forwarded)))
            cards = [analysis.analyse_document(doc(TITLE.replace('INV-321', n) + 'Grand Total: 118.00', n + '.txt')) for n in ('INV-111', 'INV-222')]
            e = gef.case_evidence(cards, 'synthetic')
            record('entity_scoped_conflicts', not e['conflicts'], [f.to_dict() for f in e['facts'] if f.conflict_group])

            os.environ['DOCINT_DIR'] = str(folder / 'cache')
            image = folder / 'scan.png'
            from PIL import Image
            Image.new('RGB', (20, 20), 'white').save(image)
            docs = [dict(name=image.name, path=str(image), sha256=hashlib.sha256(image.read_bytes()).hexdigest())]
            service.analyse_documents('synthetic', docs, ocr_reader=lambda _: None)
            out = service.analyse_documents('synthetic', docs, ocr_reader=lambda _: {'pages': [{'page': 1, 'text': TITLE + ITEM}]})
            record('ocr_invalidation', image.name in out['stats']['analysed'], out['stats'])
            record('gef_live_handoff', 'evidence_facts' in out or 'evidence' in out, list(out))
            image.write_bytes(image.read_bytes() + b'version-two')
            docs[0]['sha256'] = hashlib.sha256(image.read_bytes()).hexdigest()
            service.analyse_documents('synthetic', docs, ocr_reader=lambda _: None)
            stored = json.loads(Path(service.store_path('synthetic')).read_text(encoding='utf-8'))
            record('document_version_history', 'versions' in stored or 'document_versions' in stored, stored)
            ro_path = folder / 'readonly' / 'case.json'
            from backend.rag import atomic_state
            lock_calls = []
            original_lock = atomic_state.state_lock
            def observed_lock(path, *a, **k):
                lock_calls.append(str(path))
                return original_lock(path, *a, **k)
            with patch.object(service, 'store_path', return_value=str(ro_path)), patch.object(atomic_state, 'state_lock', observed_lock):
                service.analyse_documents('readonly', docs, persist=False, ocr_reader=lambda _: None)
            record('readonly_lock', not lock_calls and not ro_path.parent.exists(), dict(lock_calls=lock_calls, created_parent=ro_path.parent.exists()))
            from backend.ocr import engine, sarvam_doc_ai
            malformed = folder / 'malformed.json'
            malformed.write_text('{broken', encoding='utf-8')
            with patch.object(engine, '_cache_path', return_value=str(malformed)), patch.object(sarvam_doc_ai, 'selected', return_value=False):
                engine._load_cache(str(image))
            record('readonly_ocr_reader', malformed.exists(), dict(malformed_cache_preserved=malformed.exists()))

            import backend.api.query as api
            from backend.rag import ingestion
            class FakePipeline:
                def __init__(self, *a, **k): pass
                def _load_meta(self): return {'nyaai_document_ids': ['fixture']}
            provider_calls = []
            def blocked_provider(*a, **k):
                provider_calls.append('NYAAI intercepted before transport')
                raise AssertionError('provider sentinel')
            with patch.object(api, 'save_message'), patch.object(api, 'use_nyaai', return_value=True), patch.object(api, 'get_nyaai_mode', return_value='decline'), patch.object(api, 'nyaai_query', blocked_provider), patch.object(ingestion, 'IngestionPipeline', FakePipeline):
                try:
                    asyncio.run(api.query(api.QueryRequest(session_id='synthetic', question='Analyse all documents')))
                except Exception as exc:
                    query_error = str(exc)
                else:
                    query_error = ''
            record('provider_bypass', not provider_calls, dict(provider_sentinel_calls=provider_calls, error=query_error))

    paths = list((ROOT / 'backend/docint').glob('*.py')) + [ROOT / 'backend/api/query.py', ROOT / 'backend/ocr/engine.py']
    hashes = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    (AUDIT / 'protected_hashes_before.json').write_text(json.dumps(hashes, indent=2), encoding='utf-8')
    (AUDIT / 'before_blocker_probes.json').write_text(json.dumps(dict(results=results, blocked_network_attempts=attempts, actual_provider_network_transports=0), indent=2, default=str), encoding='utf-8')
    print(json.dumps(dict(probes=len(results), reproduced_failures=sum(not r['expected_contract_pass'] for r in results), network_transport_attempts=len(attempts)), indent=2))


def memory_only():
    """Run available pure probes when retained workspaces occupy both slots."""
    import ast
    import textwrap
    # Reuse the exact checked-in probe statements; select only blocks before any
    # filesystem fixtures and the contiguous pure invoice/GEF block.
    source = Path(__file__).read_text(encoding='utf-8')
    first = source.split('            for name, text in [', 1)[1].split('            from docx import Document', 1)[0]
    second = source.split('            aligned = parse(', 1)[1].split("            os.environ['DOCINT_DIR']", 1)[0]
    pure = textwrap.dedent('            for name, text in [' + first)
    pure += '\n' + textwrap.dedent('            aligned = parse(' + second)
    ast.parse(pure)
    exec(compile(pure, str(__file__) + ':pure-probes', 'exec'), globals())
    paths = list((ROOT / 'backend/docint').glob('*.py')) + [ROOT / 'backend/api/query.py', ROOT / 'backend/ocr/engine.py']
    hashes = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    (AUDIT / 'protected_hashes_before.json').write_text(json.dumps(hashes, indent=2), encoding='utf-8')
    payload = dict(results=results, blocked_network_attempts=attempts, actual_provider_network_transports=0,
                   scope='Partial in-memory baseline probes; filesystem/API/incremental probes pending workspace availability and complete review')
    (AUDIT / 'before_blocker_probes.json').write_text(json.dumps(payload, indent=2, default=str), encoding='utf-8')
    print(json.dumps(dict(probes=len(results), reproduced_failures=sum(not r['expected_contract_pass'] for r in results), network_transport_attempts=len(attempts))))


if __name__ == '__main__':
    memory_only() if '--memory-only' in sys.argv else main()
