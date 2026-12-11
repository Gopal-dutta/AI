"""Independent adversarial DOCINT correction regressions. Offline synthetic data."""
from __future__ import annotations
import asyncio
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.docint import analysis, chat, gef, invoice, loader, service, state, tables, taxonomy
from backend.docint.schemas import DocumentFact, SourceRef
from tools._docint_restricted import restricted_relation, context_relation, context_authorized, context_scope_restricted, item_text_restricted  # noqa: E402  (rules 1.11; item_text_restricted rules 1.19)

NETWORK = []
_connect = socket.socket.connect
def no_network(self, address, *a, **k):
    if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1', 'localhost'):
        return _connect(self, address, *a, **k)
    NETWORK.append(str(address))
    raise AssertionError('external transport refused')
socket.socket.connect = no_network


def doc(text, name='synthetic.txt'):
    return dict(name=name, sha256=hashlib.sha256(text.encode()).hexdigest(), modality='text', grids=[], abstained=[],
                pages=[dict(page=1, text=text, method='txt', sheet='', ocr_required=False, ocr_available=False)])


def parse(text):
    d = doc(text)
    return invoice.parse_invoice(d, tables.extract_tables(d))


TITLE = 'TAX INVOICE\nSupplier: Bracken Engineering Ltd\nBuyer: Solstice Works Ltd\nInvoice No: BC-781\nCurrency: INR\n'
ITEM = 'Description | Quantity | Rate | Amount\nBearing | 2 | 50.00 | 100.00\n'


class Corrections(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='docint-corrections-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'DOCINT_DIR': str(self.root/'state'), 'OCR_CACHE_DIR': str(self.root/'ocr')})
        self.env.start()
        self.addCleanup(self.env.stop)

    def source(self, name, text):
        path = self.root/name
        path.write_text(text, encoding='utf-8')
        return dict(name=name, path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())

    def run_docs(self, docs, **kw):
        return service.analyse_documents('offline-synthetic', docs, ocr_reader=kw.pop('ocr_reader', lambda _: None), **kw)

    def test_classification_mentions(self):
        for text in ('We dispute the tax invoice submitted by the vendor.',
                     'We shall issue a tax invoice after delivery.',
                     'Our counsel challenges the commercial invoice as unsupported.',
                     'Tax invoice liability remains disputed.',
                     'Commercial invoice is disputed.',
                     '> TAX INVOICE\n> Invoice No: QUOTED-55',
                     'COMPLAINT\nTax Invoice No: REF-907\nSupplier: Vendor Ltd\nBuyer: Client Ltd\nGSTIN: 123\nGrand Total: 118',
                     'QUOTATION\nA retail invoice will follow installation.\nOffer valid for 30 days.',
                     'Dear Accounts,\nPlease explain why this invoice overstates the supplied units.'):
            with self.subTest(text=text):
                c = analysis.analyse_document(doc(text))
                self.assertNotEqual(c['classification']['primary'], 'TAX_INVOICE')
                self.assertIsNone(c['invoice'])
        quoted=analysis.analyse_document(doc('COMPLAINT\nWe contest the submitted document.\nInvoice No: Q-445\nSupplier: Argent Ltd\nBuyer: Cove Ltd\nGSTIN: 123\nCGST 9\nGrand Total: 118\n'+ITEM))
        self.assertNotEqual(quoted['classification']['primary'],'TAX_INVOICE')
        self.assertEqual(analysis.analyse_document(doc(TITLE+ITEM))['classification']['primary'], 'TAX_INVOICE')
        for heading in ('TAX INVOICE (Original for Recipient)','TAX INVOICE - Duplicate for Transporter','Original TAX INVOICE'):
            self.assertEqual(taxonomy.classify(heading+'\nInvoice No: A-23').primary,'TAX_INVOICE')
        marked='<h1>TAX INVOICE</h1><p>Invoice No: HTML-55</p><div>Buyer: Example Ltd</div>'
        self.assertEqual(taxonomy.classify(marked).primary,'TAX_INVOICE')
        merged="<table><tr><td colspan='4'>Juniper Medical House TAX INVOICE<br/>Supplier address</td></tr></table>"
        merged+='\nInvoice No: JMH-77\nGSTIN: 123\nInvoice Date: 01-02-2026\nBuyer: Example Ltd\n'+ITEM+'\nGrand Total: 100.00'
        c=analysis.analyse_document(doc(merged))
        self.assertEqual(c['classification']['primary'],'TAX_INVOICE')
        self.assertTrue(c['classification']['review_required'])
        for prefix in ('COMPLAINT\n','QUOTATION\n'):
            self.assertNotEqual(analysis.analyse_document(doc(prefix+merged))['classification']['primary'],'TAX_INVOICE')

    def test_utility_gating(self):
        for title in ('BILL OF SUPPLY FOR ELECTRICITY', 'ELECTRICITY BILL\nTAX INVOICE'):
            c = analysis.analyse_document(doc(title+'\nConsumer No: 123\nMeter No: 24\nGSTIN: 123\nCGST 9\nGrand Total: 118'))
            self.assertEqual(c['classification']['primary'], 'ELECTRICITY_BILL')
            self.assertIsNone(c['invoice'])

    def test_complete_10000_row_extraction(self):
        text = 'STOCK REGISTER\nSKU | Quantity | Balance\n'+'\n'.join(f'P-{i} | {i} | {i+1}' for i in range(10000))
        c = analysis.analyse_document(doc(text))
        rows = c['full_extraction']['tables'][0]['rows']
        self.assertEqual(len(rows), 10001)
        self.assertEqual(rows[-1][0]['text'], 'P-9999')
        self.assertEqual(len(c['tables'][0]['sample']), 4)
        self.assertNotIn('full_extraction', service.card_view(c))
        summary=service.card_view(dict(c,key_facts=[{'value':i} for i in range(10000)]))
        self.assertEqual((len(summary['key_facts']),summary['key_fact_count']),(60,10000))
        self.assertIn('10001 rows', chat.render_summary({'cards':[c]}))

    def test_docx_merged_positions(self):
        from docx import Document
        word = Document()
        table = word.add_table(rows=2, cols=4)
        for c, v in zip(table.rows[0].cells, ['Description','Quantity','Rate','Amount']): c.text=v
        table.cell(1,0).merge(table.cell(1,1)).text='Motor'
        table.cell(1,2).text, table.cell(1,3).text='55','110'
        path=self.root/'merged.docx'
        word.save(path)
        d=loader.load_document(str(path), ocr_reader=lambda _:None)
        row=tables.extract_tables(d)[0].rows[1]
        self.assertEqual([(c.col,c.text) for c in row], [(0,'Motor'),(1,''),(2,'55'),(3,'110')])
        self.assertEqual(row[0].ref.source_cell,row[1].ref.source_cell)
        self.assertEqual(row[2].ref.column,3)
        self.assertIsNone(row[2].ref.verified_page)
        self.assertEqual(row[2].ref.page_kind,'LOGICAL')
        self.assertEqual(row[2].ref.logical_document_position,1)
        vertical=Document()
        table=vertical.add_table(rows=3,cols=2)
        table.cell(1,0).merge(table.cell(2,0)).text='Merged description'
        table.cell(1,1).text,table.cell(2,1).text='10','20'
        vertical.save(path)
        d=loader.load_document(str(path),ocr_reader=lambda _:None)
        rows=tables.extract_tables(d)[0].rows
        self.assertEqual(rows[0][0].ref.source_cell,rows[1][0].ref.source_cell)
        self.assertEqual([r[0].text for r in rows],['Merged description','Merged description'])

    def test_html_spans_both_quotes(self):
        for quote in ("'", '"'):
            html=f'<table><tr><td rowspan={quote}2{quote}>A</td><td colspan={quote}2{quote}>B</td><td>C</td></tr><tr><td>1</td><td>2</td><td>3</td></tr></table>'
            rows=tables.extract_tables(doc(html))[0].rows
            self.assertEqual([[c.text for c in r] for r in rows],[['A','B','','C'],['','1','2','3']])

    def test_missing_aligned_position_fails_closed(self):
        d=doc(TITLE+'Description    Quantity    Rate    Amount\nBearing                    50.00   100.00')
        rows=tables.extract_tables(d)[0].rows
        self.assertTrue(all(c.status=='REQUIRES_REVIEW' for c in rows[-1]))
        self.assertFalse(parse(d['pages'][0]['text'])['lines'])
        explicit=parse(TITLE+'Description | Quantity | Rate | Amount\nBearing | | 50 | 100')
        self.assertEqual(explicit['lines'][0]['fields']['rate']['value'],'50')
        self.assertNotIn('quantity',explicit['lines'][0]['fields'])

    def test_identifier_isolation(self):
        for label in ('Invoice #', 'Invoice No.', 'Invoice Number', 'Inv No'):
            inv=parse('TAX INVOICE\n'+label+': BX/781\nE-way Bill No: 1234 5678 9012\nPO No: PO-52\nGRN No: GR-63\nChallan No: CH-74\nLR No: LR-85')
            expected={'invoice_number':'BX/781','eway_bill':'123456789012','po_number':'PO-52','grn_number':'GR-63','challan_number':'CH-74','lr_number':'LR-85'}
            self.assertEqual({k:inv['header'][k]['value'] for k in expected},expected)
            self.assertNotIn('invoice_number',inv['conflicts'])
        inv=parse('TAX INVOICE\nE-way Bill No: 1234 5678 9012')
        self.assertNotIn('invoice_number',inv['header'])
        short=parse('TAX INVOICE\nInvoice #: 1\nPO No: 2\nGRN No: 3\nChallan No: 4\nLR No: 5')
        self.assertEqual({k:short['header'][k]['value'] for k in ('invoice_number','po_number','grn_number','challan_number','lr_number')},
                         dict(invoice_number='1',po_number='2',grn_number='3',challan_number='4',lr_number='5'))

    def test_legitimate_lines_survive(self):
        inv=parse(TITLE+ITEM+'\nDescription | Quantity | Rate | Amount\nBearing | 4 | 25.00 | 100.00')
        self.assertEqual(len(inv['lines']),2)
        self.assertEqual([l['fields']['quantity']['value'] for l in inv['lines']],['2','4'])

    def test_total_roles(self):
        inv=parse(TITLE+'Total: 100\nCGST 9\nSGST 9')
        self.assertNotIn('grand_total',inv['totals'])
        self.assertEqual(inv['totals']['total_unlabelled']['status'],'REQUIRES_REVIEW')
        inv=parse(TITLE+'Subtotal: 100\nCGST 9\nSGST 9\nAmount Payable: 118')
        self.assertEqual(inv['totals']['grand_total']['value'],'118')

    def test_credit_signs(self):
        text='CREDIT NOTE\nCredit Note No: CN-89\nTax exclusive\nDescription | Quantity | Rate | Amount | GST % | GST Amount\nBearing | 2 | 50.00 | -100.00 | 18% | -18.00\n\nSubtotal: -100.00\nCGST -9.00\nSGST -9.00\nGrand Total: -118.00'
        inv=parse(text)
        self.assertEqual(inv['lines'][0]['fields']['amount']['raw_text'],'-100.00')
        self.assertEqual(inv['totals']['subtotal']['raw_text'],'-100.00')
        self.assertEqual(inv['totals']['cgst_total']['raw_text'],'-9.00')
        self.assertEqual(inv['totals']['grand_total']['raw_text'],'-118.00')
        self.assertFalse([c for c in inv['checks'] if c['status']=='MISMATCH'])
        self.assertEqual(parse('CREDIT NOTE\nTotal: -100.00')['totals']['grand_total']['normalized'],'-100.00')

    def test_signed_credit_discounts(self):
        head='CREDIT NOTE\nCredit Note No: CN-60\nTax exclusive\n'
        line=parse(head+'Description | Quantity | Rate | Discount | Amount\nBearing | 2 | 50.00 | -5.00 | -95.00\n\nGrand Total: -95.00')
        document=parse(head+'Description | Quantity | Rate | Amount\nBearing | 2 | 50.00 | -100.00\n\nSubtotal: -100.00\nDiscount: -5.00\nGrand Total: -95.00')
        for inv in (line,document):
            self.assertFalse([c for c in inv['checks'] if c['status']=='MISMATCH'])
        self.assertEqual(document['totals']['discount_total']['normalized'],'-5.00')
        debit=parse(head.replace('CREDIT NOTE','DEBIT NOTE').replace('Credit Note','Debit Note')+'Description | Quantity | Rate | Amount\nBearing | 2 | 50.00 | -100.00\n\nGrand Total: -100.00')
        self.assertFalse([c for c in debit['checks'] if c['status']=='MISMATCH'])

    def test_adjustment_signs_use_document_identity(self):
        inv=parse(TITLE+ITEM.replace('100.00','-100.00')+'\nCredit note will be issued later.')
        self.assertEqual(inv['document_type'],'TAX_INVOICE')
        # ORIGINAL: c['status'] == 'MISMATCH' (rules 1.17: TITLE's plain lines above the labels are unresolved header
        # context -> the line is a candidate; its mismatch is read through the counterfactual)
        self.assertEqual(next(context_relation(c) for c in inv['checks'] if c['check']=='LINE_AMOUNT'),'MISMATCH')
        opened=parse(ITEM.replace('100.00','-100.00')+'\n'+TITLE+'Credit note will be issued later.')
        # ORIGINAL: (status, authorization) == ('MISMATCH','AUTHORIZED') (rules 1.19: line authority withdrawn by the
        # registered item-text restriction alone; the numerical MISMATCH is kept as the diagnostic)
        lc=next(c for c in opened['checks'] if c['check']=='LINE_AMOUNT')
        self.assertTrue(item_text_restricted(lc))
        self.assertEqual(context_relation(lc),'MISMATCH')

    def test_printed_precision_and_rounding(self):
        inv=parse(TITLE+ITEM.replace('100.00','101.00'))
        check=next(c for c in inv['checks'] if c['check']=='LINE_AMOUNT')
        self.assertEqual(context_relation(check),'MISMATCH')  # ORIGINAL: status / authorization (rules 1.17 header-context reading)
        fact=inv['lines'][0]['fields']['amount']
        self.assertEqual((fact['raw_text'],fact['printed_scale']),('101.00',2))
        self.assertEqual(invoice.compare(Decimal('2.505'),Decimal('2.51'))[0],'PASS_ROUNDED')
        self.assertEqual(invoice.compare(Decimal('100'),Decimal('101'))[0],'MISMATCH')
        self.assertEqual(invoice.compare(Decimal('100.00'),Decimal('100.01'))[0],'MISMATCH')

    def test_spreadsheet_printed_precision(self):
        import openpyxl
        book=openpyxl.Workbook()
        sheet=book.active
        sheet.append(['TAX INVOICE'])
        sheet.append(['Invoice No: XL-92'])
        sheet.append(['Description','Quantity','Rate','Amount'])
        sheet.append(['Bearing',2,50,101])
        sheet['C4'].number_format=sheet['D4'].number_format='0.00'
        path=self.root/'precision.xlsx'
        book.save(path)
        book.close()
        d=loader.load_document(str(path),ocr_reader=lambda _:None)
        tabs=tables.extract_tables(d)
        inv=invoice.parse_invoice(d,tabs)
        # P1 structural closure (MAINTAINED_TEST_CHANGE_REGISTER): the single unmerged cell 'Invoice No: XL-92' sits
        # directly above the label row; an unmerged cell can head the columns to its right (closure test E), so the
        # columns' roles are withheld and no line is read. ORIGINAL assertions (passed on rules 1.14):
        #   lines[0].amount raw_text/printed_scale == ('101.00', 2); LINE_AMOUNT == 'MISMATCH'
        # rules 1.17 (MAINTAINED_TEST_CHANGE_REGISTER): ORIGINAL (rules 1.16) self.assertEqual(inv['lines'],[]). The row
        # is now read as a CANDIDATE line: its values kept (printed precision intact), no SOURCE_EXACT, semantics
        # UNRESOLVED, its comparison an unverified diagnostic only
        def contained(inv):
            self.assertTrue(inv['lines'] and all(ln.get('candidate') for ln in inv['lines']))
            amount=inv['lines'][0]['fields']['amount']
            self.assertEqual((amount['raw_text'],amount['printed_scale'],amount['status']),('101.00',2,'REQUIRES_REVIEW'))
            la=next(c for c in inv['checks'] if c['check']=='LINE_AMOUNT')
            self.assertEqual((la['status'],la['authorization']['status'],la['diagnostic']['kind'],la['diagnostic']['computed_relation']),
                             ('NOT_CHECKABLE','UNRESOLVED','UNVERIFIED_DIAGNOSTIC','MISMATCH'))
        contained(inv)
        cell=next(c for t in tabs for r in t.rows for c in r if c.ref.cell=='D4')
        self.assertEqual((cell.text,cell.status,cell.review_reason),('101.00','SOURCE_EXACT','HEADER_CONTEXT_UNRESOLVED'))
        # ORIGINAL positive control (rules 1.16): 'Invoice No:' | 'XL-92' in two cells kept the original capability
        # (raw '101.00' / scale 2, LINE_AMOUNT == 'MISMATCH'). rules 1.17: a colon grants nothing -> NEGATIVE control
        sheet['A2']='Invoice No:'; sheet['B2']='XL-92'
        book.save(path)
        book.close()
        d=loader.load_document(str(path),ocr_reader=lambda _:None)
        contained(invoice.parse_invoice(d,tables.extract_tables(d)))
        # genuine positive control: the table opens the sheet, its particulars follow it
        book=openpyxl.Workbook()
        sheet=book.active
        sheet.append(['Description','Quantity','Rate','Amount'])
        sheet.append(['Bearing',2,50,101])
        sheet['C2'].number_format=sheet['D2'].number_format='0.00'
        sheet.append([])
        sheet.append(['TAX INVOICE'])
        sheet.append(['Invoice No: XL-92'])
        book.save(path)
        book.close()
        d=loader.load_document(str(path),ocr_reader=lambda _:None)
        inv=invoice.parse_invoice(d,tables.extract_tables(d))
        amount=inv['lines'][0]['fields']['amount']
        self.assertEqual((amount['raw_text'],amount['printed_scale'],amount['status']),('101.00',2,'SOURCE_EXACT'))
        # ORIGINAL: (status, authorization) == ('MISMATCH','AUTHORIZED') (rules 1.19: see test_adjustment_signs_use_document_identity)
        lc=next(c for c in inv['checks'] if c['check']=='LINE_AMOUNT')
        self.assertTrue(item_text_restricted(lc))
        self.assertEqual(context_relation(lc),'MISMATCH')

    def test_typed_spreadsheet_cache_roundtrip(self):
        import openpyxl
        from datetime import datetime
        book=openpyxl.Workbook()
        sheet=book.active
        sheet.title='SCADA'
        sheet.append(['SCADA'])
        sheet.append(['Timestamp','Active power kW'])
        sheet.append([datetime(2026,11,26),12])
        path=self.root/'scada.xlsx'
        book.save(path)
        book.close()
        d=dict(name=path.name,path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        first=self.run_docs([d])
        self.assertNotIn('failed',first['stats'])
        full=first['cards'][0]['full_extraction']['tables'][0]
        cell=full['rows'][-1][0]
        self.assertEqual(cell['source_value_type'],'datetime')
        self.assertIn('2026-11-26',cell['value'])
        self.assertTrue(any(f['value_type']=='date' for f in first['evidence_facts']))
        second=self.run_docs([d])
        self.assertEqual(second['stats']['reused'],['scada.xlsx'])

    def test_inclusive_and_ambiguous_tax(self):
        text=TITLE+'Tax inclusive\nDescription | Quantity | Rate | Amount | GST % | GST Amount\nBearing | 1 | 118.00 | 118.00 | 18% | 18.00\n\nGrand Total: 118.00'
        inv=parse(text)
        self.assertEqual(inv['tax_interpretation'],'inclusive')
        self.assertFalse([c for c in inv['checks'] if c['status']=='MISMATCH'])
        self.assertTrue(any(c['check']=='LINE_TAX' and context_relation(c)=='PASS' for c in inv['checks']))  # ORIGINAL: c['status']=='PASS' (rules 1.17 header-context reading)
        amb=parse(text.replace('Tax inclusive\n',''))
        self.assertEqual(amb['tax_interpretation'],'ambiguous')
        self.assertTrue(any(c['check']=='LINE_TAX' and c['status']=='NOT_CHECKABLE' for c in amb['checks']))

    def test_grand_total_with_rate_only_tax_and_gross_subtotal(self):
        base=TITLE+'Description | Quantity | Rate | Taxable Value | GST %\nBearing | 1 | 100.00 | 100.00 | 18%\n\n'
        for totals in ('Grand Total: 118.00','Subtotal: 118.00\nGrand Total: 118.00'):
            inv=parse(base+totals)
            self.assertFalse([c for c in inv['checks'] if c['status']=='MISMATCH'])
            gt=next(c for c in inv['checks'] if c['check']=='GRAND_TOTAL')
            self.assertEqual(context_relation(gt),'PASS')  # ORIGINAL: gt['status'] (rules 1.11 W3)
            self.assertIn('derived',gt['note'])

    def test_freight_treatment(self):
        for label, expected in [('Freight taxable','taxable'),('Freight non-taxable','non-taxable'),('Freight','unclear')]:
            inv=parse(TITLE+ITEM+f'\n{label}: 10.00\nGrand Total: 110.00')
            self.assertEqual(inv['freight_tax_treatment'],expected)

    def test_arithmetic_lineage(self):
        inv=parse(TITLE+ITEM+'\nGrand Total: 100.00')
        check=next(c for c in inv['checks'] if c['check']=='GRAND_TOTAL')
        fields=inv['lines'][0]['fields']
        # Exact contributors (structural-invariant contract): the sum reads the printed line
        # amount; quantity x rate is the LINE_AMOUNT check, an upstream dependency, not an input.
        self.assertEqual(set(check['math_inputs']),{fields['amount']['fact_id']})
        self.assertEqual(check['targets'],[inv['totals']['grand_total']['fact_id']])
        self.assertEqual(set(check['inputs']),set(check['math_inputs'])|set(check['targets']))
        self.assertIn('line 1:LINE_AMOUNT',check['depends_on'])
        for k in ('description','quantity','rate'):
            self.assertNotIn(fields[k]['fact_id'],check['inputs'],k)

    def test_gef_units_raw_and_conflicts(self):
        for unit in ('kg','%','kW','MW','Nos'):
            numeric=invoice._num_fact(doc('fixture'),'quantity',Decimal('12.00'),SourceRef('unit.txt','hash'),unit=unit)
            self.assertEqual(numeric.value_type,'number')
            f=DocumentFact('unit.txt','hash','quantity','12.00',SourceRef('unit.txt','hash',method='txt',column=4),unit=unit,raw_text='12.00',printed_scale=2).finalize()
            facts,_=gef.to_evidence({'facts':[f.to_dict()]},'synthetic')
            self.assertEqual((facts[0].unit,facts[0].locator.column,facts[0].raw_text,facts[0].printed_scale),(unit,4,'12.00',2))
        c=analysis.analyse_document(doc(TITLE+'Grand Total: 118.00\nGrand Total: 120.00'))
        conflicts={f['fact_id'] for readings in c['invoice']['conflicts'].values() for f in readings}
        handoff=gef.case_evidence([c],'synthetic')
        self.assertTrue(conflicts <= set(handoff['links']))
        self.assertTrue(handoff['conflicts'])
        cards=[analysis.analyse_document(doc(TITLE.replace('BC-781',n)+'Grand Total: 118.00',n+'.txt')) for n in ('BC-781','BC-782')]
        self.assertFalse(gef.case_evidence(cards,'synthetic')['conflicts'])
        cards[1]=analysis.analyse_document(doc(TITLE+'Grand Total: 120.00','second.txt'))
        self.assertTrue(gef.case_evidence(cards,'synthetic')['conflicts'])
        repeated=analysis.analyse_document(doc(TITLE+'Grand Total 118.00\nGrand Total 118'))
        readings=repeated['invoice']['source_readings']
        raw={f['raw_text'] for f in readings if f['key']=='total.grand_total'}
        self.assertEqual(raw,{'118.00','118'})
        self.assertTrue({f['fact_id'] for f in readings} <= set(gef.case_evidence([repeated],'synthetic')['links']))

    def test_incremental_versions_and_lifecycle(self):
        # ORIGINAL fixture: TITLE+ITEM (rules 1.17: its line mismatch is an unverified diagnostic, never a finding);
        # the lifecycle under test needs an authoritative finding, so the table opens the page, its particulars after.
        # rules 1.19: line authority is withdrawn for every line, so no line mismatch is a finding any more; the
        # finding under test is a source-reading conflict (two printed grand totals), resolved by the corrected copy.
        # Previous fixture: ITEM.replace('100.00','101.00')+'\n'+TITLE
        a=self.source('invoice.txt',ITEM+'\n'+TITLE+'Grand Total: 100.00\nGrand Total: 120.00')
        first=self.run_docs([a])
        self.assertTrue(first['evidence_facts'])
        self.assertTrue(first['reconciliation']['findings'])
        b=self.source('policy.txt','POLICY SCHEDULE\nPolicy Number: P-981\nSum Insured: 40000')
        second=self.run_docs([a,b])
        self.assertEqual(second['stats']['reused'],['invoice.txt'])
        self.assertEqual(second['stats']['analysed'],['policy.txt'])
        old_id=first['cards'][0]['document_version_id']
        a=self.source('invoice.txt',TITLE+ITEM)
        third=self.run_docs([a,b])
        self.assertEqual(third['stats']['reused'],['policy.txt'])
        self.assertEqual(third['document_versions'][old_id]['status'],'SUPERSEDED')
        self.assertTrue(third['document_versions'][old_id]['analysis_history'])
        self.assertTrue(any(f['status']=='RESOLVED' and [e['status'] for e in f['history']]==['OPEN','RESOLVED'] for f in third['reconciliation']['findings'].values()))
        self.assertTrue(set(first['reconciliation']['active_evidence_ids']) <= set(third['reconciliation']['evidence_facts']))
        last=self.run_docs([b])
        vid=third['cards'][0]['document_version_id']
        self.assertEqual(last['document_versions'][vid]['status'],'REMOVED')

    def test_ocr_arrival_and_versions(self):
        from PIL import Image
        path=self.root/'scan.png'
        Image.new('RGB',(30,40),'white').save(path)
        d=dict(name=path.name,path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        first=self.run_docs([d])
        self.assertEqual(first['cards'][0]['classification']['primary'],'UNRESOLVED')
        second=self.run_docs([d],ocr_reader=lambda _:{'version':'fixture-1','pages':[{'page':1,'text':TITLE+ITEM}]})
        self.assertEqual(second['stats']['analysed'],['scan.png'])
        self.assertIsNotNone(second['cards'][0]['invoice'])
        vid=second['cards'][0]['document_version_id']
        self.assertEqual(len(second['document_versions'][vid]['analysis_history']),2)
        third=self.run_docs([d],ocr_reader=lambda _:{'version':'fixture-2','pages':[{'page':1,'text':TITLE+ITEM}]})
        self.assertEqual(third['stats']['analysed'],['scan.png'])
        self.assertTrue(third['reconciliation']['delta']['updated_evidence_ids'])
        with patch.object(invoice,'PARSER_VERSION','different'):
            fourth=self.run_docs([d],ocr_reader=lambda _:{'version':'fixture-2','pages':[{'page':1,'text':TITLE+ITEM}]})
        self.assertEqual(fourth['stats']['analysed'],['scan.png'])

    def test_readonly_does_not_lock_or_repair(self):
        from backend.rag import atomic_state
        a=self.source('invoice.txt',TITLE+ITEM)
        with patch.object(atomic_state,'state_lock',side_effect=AssertionError('lock')), patch.object(atomic_state,'write_json',side_effect=AssertionError('write')):
            self.run_docs([a],persist=False)
        self.assertFalse((self.root/'state').exists())
        from backend.ocr import engine, sarvam_doc_ai
        with patch.object(engine,'_load_cache',side_effect=AssertionError('repairing reader forbidden')), patch.object(engine,'_cache_dir',side_effect=AssertionError('mkdir forbidden')), patch.object(sarvam_doc_ai,'selected',return_value=False):
            self.assertIsNone(loader.default_ocr_reader(a['path']))
            self.assertFalse((self.root/'ocr').exists())

    def test_deltas_invalidation_report_protection(self):
        facts={key:dict(normalized_value=str(v),unit='Nos') for key,v in [('old',1200),('purchase',300),('revised',1900)]}
        delta=state.comparison_delta(['old'],['old','purchase','revised'],facts)
        self.assertEqual(delta['added_evidence_ids'],['purchase','revised'])
        result=state.reconcile_sum(facts,['old','purchase'],'revised',entity_id='generic-item',revision=2)
        self.assertEqual(Decimal(result['difference']),400)
        self.assertEqual(len(result['finding_id']),24)
        self.assertEqual(result['finding_id'],state.reconcile_sum(facts,['old','purchase'],'revised',entity_id='generic-item',revision=3)['finding_id'])
        store={}
        state.register_dependency(store,'ledger','SUM',['old','purchase'])
        state.register_dependency(store,'report-field','REPORT',['ledger'],report=True,metadata={'approved':True})
        state.register_dependency(store,'policy','POLICY',['policy-id'])
        self.assertEqual(state.invalidate(store,['purchase'],2),['ledger','report-field'])
        self.assertEqual(store['derived_dependencies']['report-field']['status'],'STALE_DUE_TO_NEW_EVIDENCE')
        self.assertEqual(store['derived_dependencies']['policy']['status'],'CURRENT')
        finding=state.transition({},'OPEN',1,['old'],'first')
        state.transition(finding,'RESOLVED',2,['old','purchase'],'reviewed','surveyor')
        self.assertEqual([e['status'] for e in finding['history']],['OPEN','RESOLVED'])

    def test_provider_bypass_both_modes(self):
        import backend.api.query as api
        from backend.rag import ingestion, query_engine
        for mode in ('approve','decline'):
            with patch.object(api,'save_message'), patch.object(api,'use_nyaai',return_value=True), patch.object(api,'get_nyaai_mode',return_value=mode), patch.object(api,'nyaai_query',side_effect=AssertionError('provider')) as sentinel, patch.object(query_engine,'_retrieve_context',side_effect=AssertionError('retrieval')), patch.object(service,'analyse_case',return_value={'cards':[]}):
                result=asyncio.run(api.query(api.QueryRequest(question='Analyse all documents',session_id='synthetic')))
                self.assertIn('No processed documents',result['answer'])
                sentinel.assert_not_called()
        self.assertFalse(NETWORK)

    def test_failure_paths_and_malformed_cache_readonly(self):
        a=self.source('invoice.txt',TITLE+ITEM)
        def timeout(_): raise TimeoutError('local cached artifact timeout')
        result=self.run_docs([a],ocr_reader=timeout)
        self.assertIsNotNone(result['cards'][0]['invoice'])
        version=next(iter(result['document_versions'].values()))
        self.assertEqual(version['analysis_state']['ocr_read_error'],'TimeoutError')
        invalid=self.run_docs([a],ocr_reader=lambda _:'not a document response')
        version=next(iter(invalid['document_versions'].values()))
        self.assertEqual(version['analysis_state']['ocr_read_error'],'INVALID_CACHE_RESPONSE')
        from backend.ocr import engine, sarvam_doc_ai
        cache=self.root/'ocr'
        cache.mkdir()
        info=Path(a['path']).stat()
        key=engine._content_key(a['path'],info.st_size,info.st_mtime)
        malformed=cache/(hashlib.md5((key+engine._CACHE_VERSION).encode()).hexdigest()+'.json')
        malformed.write_text('{broken',encoding='utf-8')
        with patch.object(sarvam_doc_ai,'selected',return_value=False), patch.object(engine,'_cache_dir',side_effect=AssertionError('cache mkdir')):
            self.assertIn('JSONDecodeError',loader.default_ocr_reader(a['path'])['read_error'])
        self.assertEqual(malformed.read_text(),'{broken')

    def test_default_ocr_artifact_version_is_a_dependency(self):
        from backend.ocr import engine,sarvam_doc_ai
        from PIL import Image
        path=self.root/'scan.png'
        Image.new('RGB',(30,40),'white').save(path)
        d=dict(name=path.name,path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        cache=self.root/'ocr'
        cache.mkdir()
        payload={'pages':[{'page':1,'text':TITLE+ITEM}]}
        def put_artifact():
            info=path.stat()
            key=engine._content_key(str(path),info.st_size,info.st_mtime)
            target=cache/(hashlib.md5((key+engine._CACHE_VERSION).encode()).hexdigest()+'.json')
            target.write_text(json.dumps(payload),encoding='utf-8')
        with patch.object(sarvam_doc_ai,'selected',return_value=False):
            put_artifact()
            first=service.analyse_documents('offline-synthetic',[d])
            with patch.object(engine,'_CACHE_VERSION','new-ocr-artifact-version'):
                put_artifact()
                second=service.analyse_documents('offline-synthetic',[d])
        self.assertEqual(second['stats']['analysed'],['scan.png'])
        version=next(iter(second['document_versions'].values()))
        self.assertEqual(version['analysis_state']['ocr_artifact_version'],'new-ocr-artifact-version')

    def test_api_http_and_read_endpoints(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        a=self.source('invoice.txt',TITLE+ITEM)
        result=self.run_docs([a])
        app=FastAPI()
        app.include_router(api.router)
        with patch.object(service,'analyse_case',return_value=result), patch.object(api,'save_message'), patch.object(api,'use_nyaai',return_value=True), patch.object(api,'nyaai_query',side_effect=AssertionError('provider')) as sentinel:
            with TestClient(app) as client:
                response=client.get('/docint/synthetic?persist=false')
                self.assertEqual(response.status_code,200)
                self.assertTrue(response.json()['evidence_facts'])
                full=client.get('/docint/synthetic/document?name=invoice.txt&persist=false')
                self.assertEqual(full.status_code,200)
                self.assertTrue(full.json()['full_extraction']['tables'])
                self.assertTrue(full.json()['evidence_facts'])
                self.assertEqual(client.get('/docint/synthetic/document?name=absent.txt&persist=false').status_code,404)
                self.assertEqual(client.post('/query',json={'session_id':'synthetic','question':'Analyse all documents'}).status_code,200)
            sentinel.assert_not_called()

    def test_registered_report_staleness_on_added_reading(self):
        a=self.source('first.txt',TITLE+ITEM)
        first=self.run_docs([a])
        service.register_derived_dependency('offline-synthetic','approved-field','REPORT',first['reconciliation']['active_evidence_ids'],report=True,metadata={'approved':True})
        b=self.source('second.txt',TITLE+ITEM.replace('100.00','101.00'))
        second=self.run_docs([a,b])
        dep=second['reconciliation']['derived_dependencies']['approved-field']
        self.assertEqual(dep['status'],'STALE_DUE_TO_NEW_EVIDENCE')
        self.assertTrue(dep['metadata']['approved'])
        self.assertEqual(second['stats']['reused'],['first.txt'])

    def test_review_decisions_survive_unchanged_analysis(self):
        # ORIGINAL fixture: TITLE+ITEM -- see test_incremental_versions_and_lifecycle (rules 1.17; rules 1.19 conflict
        # fixture). Previous fixture: ITEM.replace('100.00','101.00')+'\n'+TITLE
        a=self.source('invoice.txt',ITEM+'\n'+TITLE+'Grand Total: 100.00\nGrand Total: 120.00')
        first=self.run_docs([a])
        finding_id=next(iter(first['reconciliation']['findings']))
        for decision in ('RESOLVED','CORROBORATED','MATERIAL'):
            reviewed=service.update_finding_state('offline-synthetic',finding_id,decision,'surveyor reviewed','surveyor')
            count=len(reviewed['history'])
            repeated=self.run_docs([a])
            finding=repeated['reconciliation']['findings'][finding_id]
            self.assertEqual(finding['status'],decision)
            self.assertEqual(len(finding['history']),count)

    def test_legacy_cache_history_preserved(self):
        a=self.source('invoice.txt',TITLE+ITEM)
        oldcard=analysis.analyse_document(doc(TITLE+ITEM.replace('100.00','99.00'),'invoice.txt'))
        target=Path(service.store_path('offline-synthetic'))
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps(dict(case_id='offline-synthetic',documents={'invoice.txt':dict(dep='old',card=oldcard)})),encoding='utf-8')
        result=self.run_docs([a])
        old=[v for v in result['document_versions'].values() if v['status']=='SUPERSEDED']
        self.assertEqual(len(old),1)
        self.assertEqual(old[0]['analysis_history'][0]['card'],oldcard)

    def test_rename_and_archived_predecessor(self):
        a=self.source('first.txt',TITLE+ITEM)
        first=self.run_docs([a])
        vid=first['cards'][0]['document_version_id']
        renamed=self.source('renamed.txt',TITLE+ITEM)
        second=self.run_docs([renamed])
        self.assertEqual(second['cards'][0]['document_version_id'],vid)
        self.assertEqual(second['cards'][0]['identification']['name'],'renamed.txt')
        self.assertEqual(second['document_versions'][vid]['status'],'ACTIVE')
        archive=self.root/'.superseded'
        archive.mkdir()
        (archive/'archived__renamed.txt').write_text(TITLE+ITEM,encoding='utf-8')
        revised=self.source('renamed.txt',TITLE+ITEM.replace('100.00','101.00'))
        third=self.run_docs([revised])
        self.assertEqual(third['document_versions'][vid]['status'],'SUPERSEDED')
        self.assertEqual(Path(third['document_versions'][vid]['archived_source_reference']).parent,archive)

    def test_unreadable_duplicate_findings_have_dependencies(self):
        first=self.source('blank-a.txt','')
        second=self.source('blank-b.txt','')
        result=self.run_docs([first,second])
        findings=list(result['reconciliation']['findings'].values())
        self.assertTrue(findings)
        self.assertTrue(all(f['input_evidence_ids'] for f in findings))
        self.assertTrue(all(f['fact_key']=='docint.document.content_hash' for f in result['evidence_facts']))
        missing=dict(name='missing.txt',path=str(self.root/'missing.txt'),sha256='not independently verified')
        failed=self.run_docs([missing],persist=False)
        self.assertTrue(all(f['verification_state']=='UNVERIFIED' for f in failed['evidence_facts']))


if __name__=='__main__':
    unittest.main()
