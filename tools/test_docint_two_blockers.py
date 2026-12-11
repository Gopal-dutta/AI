"""Generic synthetic acceptance fixtures for the DOCINT-1A/B/C final two blockers.

1. Arithmetic dependency propagation: line facts -> taxable base -> tax -> final amount. A
   downstream check whose expected value rests on a contradicted or unresolved upstream input
   is never PASS, and every check cites its exact contributors.
2. Wrapped / sparse aligned-text tables: a wrapped description continues its logical row, the
   header anchors stay in force, no precise column is invented, no following row is lost.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import unittest
from tools.test_docint_corrections import doc, parse
from backend.docint import analysis, gef, invoice, tables
# Rules 1.11 (extraction-first isolation, W3): automatic document-wide verification is withdrawn. Every assertion
# that ORIGINALLY demanded an authoritative document-scope PASS / MISMATCH now reads `context_relation(...)`:
# the check must be withheld by the restriction alone and its retained unverified diagnostic must reach the
# original relation. The original expression stays as the trailing '# ORIGINAL:' comment on each changed line.
from tools._docint_restricted import restricted_relation, context_relation, context_authorized  # noqa: E402

TITLE = 'TAX INVOICE\nSupplier: Quillon Motors Ltd\nBuyer: Fenwick Dairy LLP\nInvoice No: QM-4410\nCurrency: INR\n'
EXCL = 'Prices exclusive of GST\n'
LINE = 'Particulars | Qty | Unit Price | Taxable Amount | GST Rate\nGear Shaft | 2 | 50.00 | 100.00 | 18%\n\n'
PASSING = ('PASS', 'PASS_ROUNDED')


def checks(inv, name):
    return [c for c in inv['checks'] if c['check'] == name]


def one(inv, name):
    found = checks(inv, name)
    assert len(found) == 1, (name, found)
    return found[0]


def readings(inv, role):
    return [f for f in inv['source_readings'] if f['semantic_role'] == role]


# ── aligned text helpers ─────────────────────────────────────────────────────
def right(desc, qty, rate, amount):
    return f"{desc:<26}{qty:>6}{rate:>12}{amount:>14}"


HEAD_R = right('ITEM', 'QTY', 'RATE', 'AMOUNT')


def aligned_doc(body, title='TAX INVOICE\nSupplier: Ostrava Cables Ltd\nInvoice No: OC-77\nCurrency: INR\n\n', name='aligned.txt'):
    return doc(title + body, name)


def aligned_tables(d):
    return [t for t in tables.extract_tables(d) if t.kind == 'aligned']


def regions(raw_header):
    import re
    return [(m.start(), m.end()) for m in re.finditer(r'\S+(?: \S+)*', raw_header)]


class ArithmeticDependency(unittest.TestCase):
    def test_contradicted_taxable_total_counterexample(self):
        inv = parse(TITLE + EXCL + LINE + 'Taxable Total: 900.00\nGST: 18.00\nGrand Total: 118.00\nAmount Payable: 118.00')
        self.assertEqual(context_relation(one(inv, 'TAXABLE_TOTAL_VS_BASE')), 'MISMATCH')  # ORIGINAL: one(inv, 'TAXABLE_TOTAL_VS_BASE')['status']
        for name in ('TAX_TOTAL_VS_LINES', 'GRAND_TOTAL', 'PAYABLE_VS_COMPUTED'):
            c = one(inv, name)
            self.assertNotIn(c['status'], PASSING, name)
            self.assertEqual(c['status'], 'NOT_CHECKABLE', name)
            self.assertIn('Dependent taxable base is contradicted by printed taxable total', c['note'], name)
        # The contradicting reading stays source evidence.
        taxable = readings(inv, 'TAXABLE_TOTAL')
        self.assertEqual([(f['raw_text'], f['normalized']) for f in taxable], [('900.00', '900.00')])
        # ORIGINAL: self.assertTrue(any(f['code'] == 'ARITHMETIC_TAXABLE_TOTAL_VS_BASE' for f in inv['findings']))
        # Rules 1.11 (W3): a document-wide discrepancy is never an authoritative finding; it stays on the check as
        # its unverified diagnostic (printed 900.00 vs computed 100.00).
        self.assertFalse(any(f['code'] == 'ARITHMETIC_TAXABLE_TOTAL_VS_BASE' for f in inv['findings']))
        self.assertEqual(one(inv, 'TAXABLE_TOTAL_VS_BASE')['diagnostic']['computed_relation'], 'MISMATCH')

    def test_payable_only_variant(self):
        inv = parse(TITLE + EXCL + LINE + 'Taxable Total: 900.00\nGST: 18.00\nPayable: 118.00')
        for name in ('TAX_TOTAL_VS_LINES', 'GRAND_TOTAL'):
            self.assertEqual(one(inv, name)['status'], 'NOT_CHECKABLE')
        self.assertFalse([c for c in inv['checks'] if c['scope'] == 'document' and c['check'] != 'TAXABLE_TOTAL_VS_BASE'
                          and c['status'] in PASSING])

    def test_valid_control_passes(self):
        inv = parse(TITLE + EXCL + LINE + 'Taxable Total: 100.00\nGST: 18.00\nGrand Total: 118.00\nAmount Payable: 118.00')
        for name in ('TAXABLE_TOTAL_VS_BASE', 'TAX_TOTAL_VS_LINES', 'GRAND_TOTAL', 'PAYABLE_VS_COMPUTED'):
            self.assertEqual(context_relation(one(inv, name)), 'PASS', name)  # ORIGINAL: one(inv, name)['status']
            self.assertNotIn('Dependent', one(inv, name)['note'])
        valid = parse(TITLE + EXCL + LINE + 'Taxable Total: 100.00\nGST: 18.00\nPayable: 118.00')
        for name in ('TAXABLE_TOTAL_VS_BASE', 'TAX_TOTAL_VS_LINES', 'GRAND_TOTAL'):
            self.assertEqual(context_relation(one(valid, name)), 'PASS', name)  # ORIGINAL: one(valid, name)['status']

    def test_invalid_gst_with_valid_base(self):
        inv = parse(TITLE + EXCL + LINE + 'Taxable Total: 100.00\nGST: 20.00\nGrand Total: 120.00\nAmount Payable: 120.00')
        self.assertEqual(context_relation(one(inv, 'TAXABLE_TOTAL_VS_BASE')), 'PASS')  # ORIGINAL: one(inv, 'TAXABLE_TOTAL_VS_BASE')['status']
        self.assertEqual(context_relation(one(inv, 'TAX_TOTAL_VS_LINES')), 'MISMATCH')  # ORIGINAL: one(inv, 'TAX_TOTAL_VS_LINES')['status']
        for name in ('GRAND_TOTAL', 'PAYABLE_VS_COMPUTED'):
            self.assertNotIn(one(inv, name)['status'], PASSING)
        # A final amount that happens to agree with the computed tax still rests on a contradicted tax total.
        agree = parse(TITLE + EXCL + LINE + 'Taxable Total: 100.00\nGST: 20.00\nGrand Total: 118.00\nAmount Payable: 118.00')
        self.assertEqual(context_relation(one(agree, 'TAXABLE_TOTAL_VS_BASE')), 'PASS')  # ORIGINAL: one(agree, 'TAXABLE_TOTAL_VS_BASE')['status']
        self.assertEqual(context_relation(one(agree, 'TAX_TOTAL_VS_LINES')), 'MISMATCH')  # ORIGINAL: one(agree, 'TAX_TOTAL_VS_LINES')['status']
        for name in ('GRAND_TOTAL', 'PAYABLE_VS_COMPUTED'):
            self.assertEqual(one(agree, name)['status'], 'NOT_CHECKABLE', name)
            self.assertIn('Dependent tax total is contradicted', one(agree, name)['note'])

    def test_invalid_charge_otherwise_valid(self):
        good = parse(TITLE + EXCL + LINE + 'Taxable freight: 10.00\nGST: 19.80\nGrand Total: 129.80\nAmount Payable: 129.80')
        for name in ('TAX_TOTAL_VS_LINES', 'GRAND_TOTAL', 'PAYABLE_VS_COMPUTED'):
            self.assertEqual(context_relation(one(good, name)), 'PASS', name)  # ORIGINAL: one(good, name)['status']
        bad = parse(TITLE + EXCL + LINE + 'Taxable freight: 10.00\nGST: 18.00\nGrand Total: 129.80\nAmount Payable: 129.80')
        self.assertEqual(context_relation(one(bad, 'TAX_TOTAL_VS_LINES')), 'MISMATCH')  # ORIGINAL: one(bad, 'TAX_TOTAL_VS_LINES')['status']
        for name in ('GRAND_TOTAL', 'PAYABLE_VS_COMPUTED'):
            self.assertEqual(one(bad, name)['status'], 'NOT_CHECKABLE', name)
        charge = bad['charges'][0]['amount_fact_id']
        for name in ('TAX_TOTAL_VS_LINES', 'GRAND_TOTAL', 'PAYABLE_VS_COMPUTED'):
            self.assertIn(charge, one(bad, name)['inputs'], name)

    def test_line_contradiction_reaches_document_checks(self):
        text = TITLE + 'Description | Qty | Rate | Amount\nValve | 3 | 40.00 | 150.00\n\nSubtotal: 150.00\nGrand Total: 150.00'
        inv = parse(text)
        self.assertEqual(context_relation(one(inv, 'LINE_AMOUNT')), 'MISMATCH')  # ORIGINAL: one(inv, 'LINE_AMOUNT')['status'] (rules 1.17: header context)
        for name in ('SUM_OF_LINES', 'GRAND_TOTAL'):
            self.assertEqual(one(inv, name)['status'], 'NOT_CHECKABLE', name)
            self.assertIn('line 1 value is contradicted', one(inv, name)['note'])

    def test_no_over_propagation(self):
        # CGST != SGST is an intra-state anomaly, not an input of the base, tax sum or final amount.
        inv = parse(TITLE + EXCL + LINE + 'Taxable Total: 100.00\nCGST: 9.50\nSGST: 8.50\nGrand Total: 118.00')
        self.assertEqual(context_relation(one(inv, 'CGST_EQUALS_SGST')), 'MISMATCH')  # ORIGINAL: one(inv, 'CGST_EQUALS_SGST')['status']
        for name in ('TAXABLE_TOTAL_VS_BASE', 'TAX_TOTAL_VS_LINES', 'GRAND_TOTAL'):
            self.assertEqual(context_relation(one(inv, name)), 'PASS', name)  # ORIGINAL: one(inv, name)['status']
        # A line-total column is never a document-sum input: its mismatch stays on its line.
        lt = parse(TITLE + 'Tax exclusive\nParticulars | Qty | Rate | Amount | GST % | Total Amount\n'
                   'Gear Shaft | 2 | 50.00 | 100.00 | 18% | 125.00\n\nGST: 18.00\nGrand Total: 118.00')
        self.assertEqual(context_relation(one(lt, 'LINE_TOTAL')), 'MISMATCH')  # ORIGINAL: one(lt, 'LINE_TOTAL')['status'] (rules 1.17: header context)
        for name in ('TAX_TOTAL_VS_LINES', 'GRAND_TOTAL'):
            self.assertEqual(context_relation(one(lt, name)), 'PASS', name)  # ORIGINAL: one(lt, name)['status']

    def test_payable_ordering_under_ambiguous_treatment(self):
        inv = parse(TITLE + 'Particulars | Qty | Unit Price | Amount | GST Rate\nGear Shaft | 2 | 50.00 | 100.00 | 18%\n\n'
                    'GST: 18.00\nGrand Total: 118.00\nAmount Payable: 118.00')
        self.assertEqual(inv['tax_interpretation'], 'ambiguous')
        self.assertEqual(one(inv, 'GRAND_TOTAL')['status'], 'NOT_CHECKABLE')
        self.assertEqual(one(inv, 'PAYABLE_VS_COMPUTED')['status'], 'NOT_CHECKABLE')

    def test_exact_lineage(self):
        d = doc(TITLE + EXCL + LINE + 'Taxable Total: 900.00\nGST: 18.00\nGrand Total: 118.00\nAmount Payable: 118.00')
        card = analysis.analyse_document(d)
        inv = card['invoice']
        line = inv['lines'][0]['fields']
        num = {line[k]['fact_id'] for k in ('quantity', 'rate', 'taxable', 'gst_rate')}
        desc = line['description']['fact_id']
        taxable, = readings(inv, 'TAXABLE_TOTAL')
        tax, = readings(inv, 'TAX_TOTAL')
        gt, = readings(inv, 'GRAND_TOTAL')
        pay, = readings(inv, 'PAYABLE_AMOUNT')
        # Exact contributors (structural-invariant contract). The printed line taxable value is
        # the base; quantity x unit price only validates it (LINE_TAXABLE, an upstream
        # dependency). The tax is derived as taxable x GST rate.
        tv, rt = line['taxable']['fact_id'], line['gst_rate']['fact_id']
        qty_rate = {line['quantity']['fact_id'], line['rate']['fact_id']}
        self.assertTrue(num >= qty_rate)
        for name, math, target in (('TAXABLE_TOTAL_VS_BASE', {tv}, taxable), ('TAX_TOTAL_VS_LINES', {tv, rt}, tax),
                                   ('GRAND_TOTAL', {tv, rt}, gt), ('PAYABLE_VS_COMPUTED', {tv, rt}, pay)):
            c = one(inv, name)
            self.assertEqual(set(c['math_inputs']), math, name)
            self.assertEqual(c['targets'], [target['fact_id']], name)
            self.assertEqual(set(c['inputs']), math | {target['fact_id']}, name)
            self.assertFalse((qty_rate | {desc}) & set(c['inputs']), name)
            self.assertIn('line 1:LINE_TAXABLE', c['depends_on'], name)
        self.assertIn('document:TAXABLE_TOTAL_VS_BASE', one(inv, 'GRAND_TOTAL')['depends_on'])
        self.assertIn('document:TAX_TOTAL_VS_LINES', one(inv, 'PAYABLE_VS_COMPUTED')['depends_on'])
        links = gef.case_evidence([card], 'synthetic')['links']
        for c in inv['checks']:
            for i in c['inputs']:
                self.assertIn(i, links, c['check'])


class AlignedContinuity(unittest.TestCase):
    def assert_no_invented_columns(self, t, raw_header=None):
        """Every SOURCE_EXACT data cell sits inside its header column's character region."""
        if raw_header is None:
            return
        reg = regions(raw_header)
        for r in t.rows[1:]:
            for c in r:
                if not c.text:
                    continue
                if c.col < 0:
                    self.assertIsNone(c.ref.column)
                    self.assertEqual(c.status, 'REQUIRES_REVIEW')
                    self.assertEqual(c.ref.cell, '')
                    continue
                self.assertEqual(c.ref.column, c.col + 1)
                if c.status == 'SOURCE_EXACT':
                    lo = reg[c.col][0] if c.col == 0 else reg[c.col - 1][1]
                    hi = reg[c.col + 1][0] if c.col + 1 < len(reg) else 10 ** 6
                    self.assertTrue(lo <= c.ref.character_start and c.ref.character_end <= hi,
                                    (c.text, c.col, c.ref.character_start, c.ref.character_end, reg))

    def test_reviewer_layout_wrap_then_sparse_then_complete(self):
        h = 'Description     Qty      Rate      Amount'
        body = '\n'.join([h, 'Cable           2        50.00     100.00', '   (armoured, 4 core)',
                          'Wire            2                  100.00', 'Pipe            1        10.00      10.00',
                          '', 'Grand Total: 210.00'])
        for method in ('txt', 'native_pdf'):
            d = aligned_doc(body)
            d['pages'][0]['method'] = method
            ts = aligned_tables(d)
            self.assertEqual(len(ts), 1, method)
            t = ts[0]
            self.assertEqual(t.header(), ['Description', 'Qty', 'Rate', 'Amount'])
            self.assertEqual([r[0].text for r in t.rows], ['Description', 'Cable', '(armoured, 4 core)', 'Wire', 'Pipe'])
            wrap = t.rows[2][0]
            self.assertEqual((wrap.col, wrap.status, wrap.logical_row, wrap.ref.line), (0, 'LAYOUT_INFERRED', 1, 8))
            wire = t.rows[3]
            self.assertEqual([c.text for c in wire], ['Wire', '2', '', '100.00'])
            self.assertEqual((wire[3].col, wire[3].ref.column, wire[3].semantic_header), (3, 4, 'Amount'))
            self.assertEqual((wire[3].ref.character_start, wire[3].ref.character_end), (35, 41))
            self.assertTrue(all(c.status == 'REQUIRES_REVIEW' for c in wire))
            self.assertEqual([c.status for c in t.rows[4]], ['SOURCE_EXACT'] * 4)
            self.assert_no_invented_columns(t, h)
            inv = invoice.parse_invoice(d, tables.extract_tables(d), document_type='TAX_INVOICE')
            self.assertEqual([ln['fields']['description']['value'] for ln in inv['lines']], ['Cable (armoured, 4 core)', 'Pipe'])
            self.assertEqual(inv['lines'][0]['fields']['description']['status'], 'LAYOUT_INFERRED')
            self.assertNotIn('rate', [k for ln in inv['lines'] for k, f in ln['fields'].items() if f['raw_text'] == '100.00'])
            gt = one(inv, 'GRAND_TOTAL')
            self.assertEqual(gt['status'], 'NOT_CHECKABLE')
            self.assertIn('unresolved', gt['note'])
            self.assertFalse([f for f in inv['findings'] if f['code'] == 'ARITHMETIC_GRAND_TOTAL'])
            self.assertTrue(any('unproved column positions' in r for r in inv['review_points']))
            ev, _ = gef.to_evidence(analysis.analyse_document(d), 'synthetic')
            hundred = [e for e in ev if e.source_excerpt == '100.00']
            self.assertFalse([e for e in hundred if e.fact_key == 'docint.line.rate'])
            wire_ev = [e for e in hundred if e.locator.cell == 'p1t1r4c4']
            self.assertTrue(wire_ev)
            for e in wire_ev:
                self.assertEqual((e.locator.column, e.verification_state), (4, 'UNVERIFIED'))

    def test_wrapped_description_directly_after_row(self):
        body = '\n'.join([HEAD_R, right('Copper busbar', '4', '25.00', '100.00'), '  tinned, 40 x 5 mm',
                          right('Insulator', '10', '3.00', '30.00'), '', 'Grand Total: 130.00'])
        d = aligned_doc(body)
        t, = aligned_tables(d)
        self.assertEqual(t.n_rows, 4)
        self.assertEqual((t.rows[2][0].text, t.rows[2][0].status, t.rows[2][0].logical_row), ('tinned, 40 x 5 mm', 'LAYOUT_INFERRED', 1))
        self.assert_no_invented_columns(t, HEAD_R)
        inv = invoice.parse_invoice(d, tables.extract_tables(d), document_type='TAX_INVOICE')
        self.assertEqual([ln['fields']['description']['value'] for ln in inv['lines']], ['Copper busbar tinned, 40 x 5 mm', 'Insulator'])
        self.assertEqual(context_relation(one(inv, 'GRAND_TOTAL')), 'PASS')  # ORIGINAL: one(inv, 'GRAND_TOTAL')['status']

    def test_multiple_wrapped_lines(self):
        body = '\n'.join([HEAD_R, right('Control panel', '1', '500.00', '500.00'), ' IP54 enclosure,', ' with MCB and relay',
                          right('Gland', '6', '5.00', '30.00'), '', 'Grand Total: 530.00'])
        d = aligned_doc(body)
        t, = aligned_tables(d)
        self.assertEqual([c.logical_row for c in (t.rows[2][0], t.rows[3][0])], [1, 1])
        inv = invoice.parse_invoice(d, tables.extract_tables(d), document_type='TAX_INVOICE')
        self.assertEqual(inv['lines'][0]['fields']['description']['value'], 'Control panel IP54 enclosure, with MCB and relay')
        self.assertEqual(len(inv['lines']), 2)
        self.assertEqual(context_relation(one(inv, 'GRAND_TOTAL')), 'PASS')  # ORIGINAL: one(inv, 'GRAND_TOTAL')['status']

    def test_sparse_rows_keep_header_columns(self):
        cases = [('missing rate', right('Lug', '8', '', '40.00'), {1: '8', 3: '40.00'}),
                 ('missing qty', right('Lug', '', '5.00', '40.00'), {2: '5.00', 3: '40.00'}),
                 ('two missing middle', right('Lug', '', '', '40.00'), {3: '40.00'})]
        for label, sparse, expected in cases:
            with self.subTest(label=label):
                body = '\n'.join([HEAD_R, sparse, right('Terminal block', '12', '7.50', '90.00')])
                t, = aligned_tables(aligned_doc(body))
                row = t.rows[1]
                self.assertEqual(len(row), 4)
                for col, text in expected.items():
                    self.assertEqual((row[col].text, row[col].col, row[col].ref.column, row[col].semantic_header),
                                     (text, col, col + 1, ['ITEM', 'QTY', 'RATE', 'AMOUNT'][col]))
                self.assertTrue(all(c.status == 'REQUIRES_REVIEW' for c in row))
                self.assertEqual([c.text for c in t.rows[2]], ['Terminal block', '12', '7.50', '90.00'])
                self.assertEqual([c.status for c in t.rows[2]], ['SOURCE_EXACT'] * 4)
                self.assert_no_invented_columns(t, HEAD_R)

    def test_complete_row_after_sparse_and_wrap_not_lost(self):
        body = '\n'.join([HEAD_R, right('Cable', '2', '', '100.00'), '  armoured, 4 core', right('Wire', '2', '', '100.00'),
                          right('Pipe', '1', '10.00', '10.00'), '', 'Grand Total: 210.00'])
        d = aligned_doc(body)
        t, = aligned_tables(d)
        self.assertEqual([r[0].text for r in t.rows], ['ITEM', 'Cable', 'armoured, 4 core', 'Wire', 'Pipe'])
        # A wrap after an abstained row is still that logical row's text, never another item.
        self.assertEqual((t.rows[2][0].logical_row, t.rows[2][0].status), (1, 'LAYOUT_INFERRED'))
        inv = invoice.parse_invoice(d, tables.extract_tables(d), document_type='TAX_INVOICE')
        self.assertEqual([ln['fields']['description']['value'] for ln in inv['lines']], ['Pipe'])
        self.assertNotEqual(one(inv, 'GRAND_TOTAL')['status'], 'MISMATCH')
        self.assertNotIn(one(inv, 'GRAND_TOTAL')['status'], PASSING)
        for r in t.rows[1:4:2]:
            self.assertEqual((r[3].text, r[3].col, r[3].semantic_header), ('100.00', 3, 'AMOUNT'))

    def test_short_footer_and_prose_end_the_table(self):
        for tail in ('Thank you for your business', 'Goods once sold will not be taken back. Subject to local jurisdiction.\n'
                     'Interest at the stated rate applies to late payment.'):
            with self.subTest(tail=tail[:20]):
                body = '\n'.join([HEAD_R, right('Fuse', '5', '2.00', '10.00'), right('Holder', '5', '4.00', '20.00'), tail])
                t, = aligned_tables(aligned_doc(body))
                self.assertEqual(t.n_rows, 3)
                self.assertFalse([c for r in t.rows for c in r if c.status == 'LAYOUT_INFERRED'])

    def test_adjacent_tables_with_different_headers(self):
        h2 = f"{'HSN':<12}{'TAXABLE':>12}{'CGST':>10}{'SGST':>10}"
        body = '\n'.join([HEAD_R, right('Fuse', '5', '2.00', '10.00'), right('Holder', '5', '4.00', '20.00'), h2,
                          f"{'8536':<12}{'30.00':>12}{'2.70':>10}{'2.70':>10}"])
        ts = aligned_tables(aligned_doc(body))
        self.assertEqual(len(ts), 2)
        self.assertEqual(ts[0].header(), ['ITEM', 'QTY', 'RATE', 'AMOUNT'])
        # Rules 1.7 (I5 / I6): a same-width label row after data, set at other column positions with a type change
        # below it, is a CANDIDATE header only -- geometry and data-type transitions are supporting evidence, never
        # header identity. (The 1.6 assertions here were header() == ['HSN', 'TAXABLE', 'CGST', 'SGST'] and the row
        # below SUPPORTED under those labels.) Every value is retained and its candidate reading kept, UNRESOLVED.
        self.assertEqual(ts[1].header(), [])
        self.assertTrue(all(c.review_reason == 'POSSIBLE_HEADER' for c in ts[1].rows[0] if c.text))
        self.assertEqual([c.text for c in ts[1].rows[0] if c.text], ['HSN', 'TAXABLE', 'CGST', 'SGST'])
        self.assertEqual([c.text for c in ts[1].rows[1] if c.text], ['8536', '30.00', '2.70', '2.70'])
        self.assertEqual([c.semantic_header for c in ts[1].rows[1]], ['HSN', 'TAXABLE', 'CGST', 'SGST'])
        self.assertTrue(all(c.semantic_status == 'UNRESOLVED' for c in ts[1].rows[1] if c.text))

    def test_headerless_run_never_invents_columns(self):
        # A footer splits off rows that no longer align to the header: no precise column, no inherited roles.
        body = '\n'.join([HEAD_R, right('Fuse', '5', '2.00', '10.00'), 'Continued overleaf', '',
                          'Spare     2    40.00', 'Tool kit  1    15.00   15.00'])
        d = aligned_doc(body)
        ts = aligned_tables(d)
        tail = [t for t in ts if t.rows[0][0].text == 'Spare'][0]
        for r in tail.rows:
            for c in r:
                if c.text:
                    self.assertEqual((c.col, c.ref.column, c.ref.cell, c.status), (-1, None, '', 'REQUIRES_REVIEW'))
        inv = invoice.parse_invoice(d, tables.extract_tables(d), document_type='TAX_INVOICE')
        self.assertEqual([ln['fields']['description']['value'] for ln in inv['lines']], ['Fuse'])
        # Consistent headerless columns keep ordinal positions; a header elsewhere is not needed for that.
        grid = doc('Readings\n\n10.0     20.0     30.0\n11.0     21.0     31.0\n')
        g, = aligned_tables(grid)
        self.assertEqual([[c.col for c in r] for r in g.rows], [[0, 1, 2], [0, 1, 2]])

    def test_variants_right_aligned_commas_variable_width_credit(self):
        body = '\n'.join([HEAD_R, right('A', '1', '1,250.00', '1,250.00'), right('Long description of motor', '2', '75.50', '151.00'),
                          '  spares kit included', right('Bolt', '100', '0.25', '25.00'), '', 'Grand Total: 1,426.00'])
        d = aligned_doc(body)
        t, = aligned_tables(d)
        self.assert_no_invented_columns(t, HEAD_R)
        inv = invoice.parse_invoice(d, tables.extract_tables(d), document_type='TAX_INVOICE')
        self.assertEqual(len(inv['lines']), 3)
        self.assertEqual(inv['lines'][1]['fields']['description']['value'], 'Long description of motor spares kit included')
        self.assertEqual(context_relation(one(inv, 'GRAND_TOTAL')), 'PASS')  # ORIGINAL: one(inv, 'GRAND_TOTAL')['status']
        credit = '\n'.join([HEAD_R, right('Returned relay', '2', '50.00', '-100.00'), '  damaged in transit',
                            right('Returned fuse', '1', '10.00', '-10.00'), '', 'Grand Total: -110.00'])
        cd = aligned_doc(credit, title='CREDIT NOTE\nSupplier: Ostrava Cables Ltd\nCredit Note No: CN-12\nCurrency: INR\n\n')
        inv = invoice.parse_invoice(cd, tables.extract_tables(cd), document_type='CREDIT_NOTE')
        self.assertEqual([ln['fields']['amount']['raw_text'] for ln in inv['lines']], ['-100.00', '-10.00'])
        self.assertEqual(inv['lines'][0]['fields']['description']['value'], 'Returned relay damaged in transit')
        self.assertFalse([c for c in inv['checks'] if c['status'] == 'MISMATCH'])


if __name__ == '__main__':
    unittest.main()
