"""DOCINT-1A/B/C structural invariants, on a systematic matrix of synthetic layouts (offline).

Independently varied: header names, column count, column positions / gaps, description
length, wrapped-line length and indentation, missing first / middle / last cells, right-
aligned numbers, adjacent tables, identical geometry with different semantic headers,
measurement vs invoice tables, narrative interruptions, explicit / qualified tax labels,
printed tax amounts with unused rates and calculated tax amounts that need rates.

Invariants checked on every layout, never on a named fixture value:
  * SOURCE-ROW CONSERVATION: every non-blank source line from a table's header to its last
    row is exactly one row of that table, in source order, with one accounted role
    (header / data / wrap / sparse_review / unresolved); a following valid row is never lost;
  * HEADER IDENTITY: a different header text starts a new table whatever its geometry;
  * SEMANTIC PROVENANCE: a cell's semantic header is the header it physically sits under;
    an invoice field comes only from a column whose header names that field;
  * GEF: every retained row's cells reach GEF; invoice line facts only from invoice columns;
  * ARITHMETIC LINEAGE: math_inputs are exactly the facts the formula read; targets, context
    and upstream dependencies are separate;
  * QUALIFIED TAX fails closed.
"""
import hashlib
import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.docint import analysis, gef  # noqa: E402
from tools._docint_restricted import restricted_relation, context_relation, context_authorized, scope_restricted  # noqa: E402  (rules 1.11)

TITLE = 'TAX INVOICE\nSupplier: Matrix Synthetic Works\nInvoice No: MX-%d\nCurrency: INR\n%s\n'
EXCL = 'Prices exclusive of GST'
CASES = {'layouts': 0, 'checks': 0}


def card(text):
    d = dict(name='matrix.txt', sha256=hashlib.sha256(text.encode()).hexdigest(), modality='text', grids=[],
             abstained=[], pages=[dict(page=1, text=text, method='txt', sheet='', ocr_required=False,
                                       ocr_available=False)])
    return analysis.analyse_document(d)


# ── aligned layout builder ───────────────────────────────────────────────────
class Layout:
    """Columns (header, width); rows rendered at the header's character positions."""

    def __init__(self, headers, widths, gap=3, right=False, indent=0):
        self.headers, self.right, self.indent = headers, right, indent
        self.starts, pos = [], indent
        for h, w in zip(headers, widths):
            self.starts.append(pos)
            pos += max(w, len(h)) + gap
        self.ends = [s + len(h) for s, h in zip(self.starts, headers)]

    def line(self, values, right=None):
        right = self.right if right is None else right
        out = ''
        for j, v in enumerate(values):
            if v is None:
                continue
            numeric = any(ch.isdigit() for ch in v) and not v[0].isalpha()
            at = self.ends[j] - len(v) if (right and numeric and j) else self.starts[j]
            out = out.ljust(at) + v if (not out or len(out) + 2 <= at) else out + '  ' + v
        return out

    def header(self):
        return self.line(self.headers, right=False)


INVOICE_HEADS = [('ITEM', 'QTY', 'RATE', 'AMOUNT'), ('Description', 'Quantity', 'Unit Price', 'Value'),
                 ('Particulars', 'Qty', 'Price', 'Total')]
MEASURE_HEADS = [('SITE', 'LEVEL', 'TEMP', 'VOLTS'), ('Location', 'Depth', 'Reading', 'Pressure'),
                 ('TAG', 'HOURS', 'LOAD', 'KW')]
WIDTHS = [(12, 8, 10, 10), (18, 6, 9, 12), (10, 10, 12, 8)]
WORDS = ['Coupling', 'Gasket', 'Bearing', 'Rotor', 'Flange', 'Spindle', 'Sleeve', 'Bracket']


def rows_of(c):
    return c['full_extraction']['tables']


def table_lines(t):
    return [next(x['ref']['line'] for x in r if x['text']) for r in t['rows']]


def gef_raw(c):
    return {f.raw_text for f in gef.case_evidence([c], 'matrix')['facts']}


class StructuralInvariants(unittest.TestCase):
    def assert_conservation(self, c, text, n_tables=None):
        """Every non-blank line between a table's first and last line is one of its rows, in order."""
        tables = rows_of(c)
        if n_tables is not None:
            self.assertEqual(len(tables), n_tables, text)
        src = text.splitlines()
        for t in tables:
            lines = table_lines(t)
            self.assertEqual(lines, sorted(lines), text)
            span = [k for k in range(lines[0], lines[-1] + 1) if src[k - 1].strip()]
            self.assertEqual(lines, span, 'unaccounted source line inside table:\n' + text)
            roles = t['quality'].get('row_roles')
            if t['kind'] == 'aligned':
                self.assertEqual(len(roles), len(t['rows']))
                self.assertTrue(set(roles) <= {'header', 'data', 'wrap', 'sparse_review', 'unresolved',
                                                'header_repeat', 'possible_header'})
            CASES['checks'] += 1

    def assert_semantics(self, c, layout_by_table):
        """A located cell's semantic header is the header text it physically sits under."""
        for t, lay in zip(rows_of(c), layout_by_table):
            for r in t['rows']:
                for x in r:
                    if x['text'] and x['col'] >= 0 and x['status'] == 'SOURCE_EXACT':
                        s, e = x['ref']['character_start'], x['ref']['character_end']
                        j = x['col']
                        lo = lay.starts[j]
                        hi = lay.starts[j + 1] if j + 1 < len(lay.starts) else 10 ** 6
                        self.assertTrue(lo <= s < hi or lay.ends[j] == e, (x, lay.headers))
                        self.assertEqual(x['semantic_header'], lay.headers[j])
                        CASES['checks'] += 1

    # 1 ── following-row retention after any ambiguous / long / sparse / wrapped row
    def test_following_row_retention_matrix(self):
        n = 0
        kinds = ['complete', 'long', 'wrap', 'wide_wrap', 'long_wrap', 'sparse_mid', 'sparse_first', 'sparse_last',
                 'narrative']
        for hi, (heads, widths) in enumerate(zip(INVOICE_HEADS, WIDTHS)):
            for gap, right, indent in itertools.product((2, 4), (False, True), (0, 2)):
                lay = Layout(heads, widths, gap, right, indent)
                for kind, follow in itertools.product(kinds, (1, 2)):
                    n += 1
                    body, expect_rows = [lay.header()], []
                    w = WORDS[n % len(WORDS)]
                    if kind == 'complete':
                        body.append(lay.line([w, '2', '50.00', '100.00']))
                    elif kind in ('long', 'long_wrap'):
                        # overflows into the next column region: its columns cannot be proved
                        body.append(lay.line([w + ' extra heavy duty armoured grade', None, None, None]).rstrip()
                                    + '   2      100.00')
                    elif kind in ('wrap', 'wide_wrap'):
                        body.append(lay.line([w, '2', '50.00', '100.00']))
                    elif kind == 'sparse_mid':
                        body.append(lay.line([w, '2', None, '100.00']))
                    elif kind == 'sparse_first':
                        body.append(lay.line([None, '2', '50.00', '100.00']))
                    elif kind == 'sparse_last':
                        body.append(lay.line([w, '2', '50.00', None]))
                    elif kind == 'narrative':
                        body.append(lay.line([w, '2', '50.00', '100.00']))
                    wrap_text = {'wrap': 'heavy duty', 'wide_wrap': 'continued description text spanning the table',
                                 'long_wrap': 'continued text'}.get(kind)
                    if wrap_text:
                        body.append(' ' * (lay.starts[0] + (1 if indent else 0)) + wrap_text)
                    if kind == 'narrative':
                        body.append('Note goods were inspected at the site before dispatch')
                    for k in range(follow):
                        wf = WORDS[(n + k + 3) % len(WORDS)]
                        body.append(lay.line([wf, str(k + 1), '10.00', '%d.00' % (10 * (k + 1))]))
                        expect_rows.append(wf)
                    text = TITLE % (n, EXCL) + '\n'.join(body) + '\n\nGrand Total: 999.00'
                    c = card(text)
                    with self.subTest(layout=n, kind=kind, follow=follow, heads=heads, gap=gap, right=right):
                        self.assert_conservation(c, text)
                        located = {x['text'] for t in rows_of(c) for r in t['rows'] for x in r if x['col'] >= 0}
                        lines = {ln['fields']['description']['value'] for ln in c['invoice']['lines']}
                        raw = gef_raw(c)
                        for wf in expect_rows:     # every following valid row: table, invoice line, GEF
                            self.assertIn(wf, located, text)
                            self.assertIn(wf, lines, text)
                            self.assertIn(wf, raw, text)
                            CASES['checks'] += 3
                        if kind in ('long', 'long_wrap', 'sparse_mid', 'sparse_first', 'sparse_last'):
                            gt = [x for x in c['invoice']['checks'] if x['check'] == 'GRAND_TOTAL']
                            self.assertTrue(all(x['status'] == 'NOT_CHECKABLE' for x in gt), text)
                        if kind == 'wrap':
                            first = c['invoice']['lines'][0]['fields']['description']
                            self.assertTrue(first['value'].endswith(' heavy duty'), text)
                            self.assertEqual(first['status'], 'LAYOUT_INFERRED')
                        if kind in ('wide_wrap', 'long_wrap'):   # kept, never attached to a description
                            roles = rows_of(c)[0]['quality']['row_roles']
                            self.assertIn('unresolved', roles, text)
                            self.assertFalse(any(wrap_text in ln['fields']['description']['value'] for ln in c['invoice']['lines']), text)
                            self.assertIn(wrap_text, raw, text)
        CASES['layouts'] += n

    # 2 ── header identity: identical geometry, different semantic header
    def test_adjacent_header_matrix(self):
        n = 0
        for (ih, iw), mh, blank, follow in itertools.product(zip(INVOICE_HEADS, WIDTHS), MEASURE_HEADS,
                                                             (False, True), (1, 2)):
            n += 1
            lay = Layout(ih, iw)
            mlay = Layout(mh, iw)          # SAME column positions
            mlay.starts = list(lay.starts)
            mlay.ends = [s + len(h) for s, h in zip(mlay.starts, mh)]
            body = [lay.header(), lay.line(['Coupling', '2', '50.00', '100.00'])] + ([''] if blank else []) + \
                [mlay.header()] + [mlay.line(['Probe%d' % k, str(k + 3), '45.00', '230.00']) for k in range(follow)]
            text = TITLE % (500 + n, EXCL) + '\n'.join(body) + '\n'
            c = card(text)
            with self.subTest(invoice=ih, measure=mh, blank=blank, follow=follow):
                self.assert_conservation(c, text, 2)
                self.assert_semantics(c, [lay, mlay])
                ts = rows_of(c)
                # Unified-authority contract (R3, 2026-11-28): a label row at the SAME column count as the
                # established header, with no markdown rule and rows that fit BOTH schemas, is a CANDIDATE
                # header -- vocabulary never confirms identity. Both readings are kept, neither authoritative.
                self.assertIsNone(ts[1]['header_row'])
                self.assertEqual([x['text'] for x in ts[1]['rows'][0]], list(mh))
                self.assertTrue(all(x['review_reason'] == 'POSSIBLE_HEADER' and x['semantic_status'] == 'UNRESOLVED'
                                    for x in ts[1]['rows'][0] if x['text']))
                for r in ts[1]['rows'][1:]:
                    self.assertEqual([x['semantic_header'] for x in r], list(mh))     # the nearest label row
                    self.assertEqual([x['candidate_header'] for x in r], list(ih))    # the established reading
                    self.assertTrue(all(x['semantic_status'] == 'UNRESOLVED' for x in r if x['text']))
                # its rows are potentially material to the invoice item set: never silently excluded
                self.assertEqual(c['invoice']['item_coverage']['status'], 'PARTIAL')
                lines = c['invoice']['lines']
                self.assertEqual([ln['fields']['description']['value'] for ln in lines], ['Coupling'])
                facts = gef.case_evidence([c], 'matrix')['facts']
                meas = {x['ref']['line'] for r in ts[1]['rows'] for x in r if x['text']}
                for f in facts:
                    if f.fact_key.startswith('docint.line.'):
                        self.assertNotIn(f.locator.row, meas, (f.fact_key, f.raw_text))
                # the raw measurement cells survive as table evidence
                self.assertTrue({'45.00', '230.00'} <= {f.raw_text for f in facts if f.fact_key.startswith('docint.table.')})
                CASES['checks'] += 6
        # positive control: the SAME header repeated keeps one table
        lay = Layout(INVOICE_HEADS[0], WIDTHS[0])
        text = TITLE % (599, EXCL) + '\n'.join([lay.header(), lay.line(['Coupling', '2', '50.00', '100.00']),
                                                lay.header(), lay.line(['Gasket', '1', '10.00', '10.00'])]) + '\n'
        c = card(text)
        self.assert_conservation(c, text, 1)
        self.assertEqual({ln['fields']['description']['value'] for ln in c['invoice']['lines']}, {'Coupling', 'Gasket'})
        # measurement table alone never yields invoice line facts
        mlay = Layout(MEASURE_HEADS[0], WIDTHS[0])
        c = card(TITLE % (598, EXCL) + mlay.header() + '\n' + mlay.line(['ProbeA', '3', '45.00', '230.00']) + '\n'
                 + mlay.line(['ProbeB', '4', '46.00', '231.00']) + '\n')
        self.assertEqual(c['invoice']['lines'], [])
        CASES['layouts'] += n + 2

    # 3 ── narrative interruption with and without blank lines
    def test_narrative_interruption(self):
        n = 0
        for (heads, widths), blank, after in itertools.product(zip(INVOICE_HEADS, WIDTHS), (False, True), (1, 2)):
            n += 1
            lay = Layout(heads, widths)
            note = 'Remaining items were supplied against the same purchase order'
            body = [lay.header(), lay.line(['Coupling', '2', '50.00', '100.00'])] + \
                ([''] if blank else []) + [note] + ([''] if blank else []) + \
                [lay.line([w, '1', '10.00', '10.00']) for w in WORDS[1:1 + after]]
            text = TITLE % (700 + n, EXCL) + '\n'.join(body) + '\n\nGrand Total: 999.00'
            c = card(text)
            with self.subTest(heads=heads, blank=blank, after=after):
                self.assert_conservation(c, text)
                got = {ln['fields']['description']['value'] for ln in c['invoice']['lines']}
                self.assertEqual(got, {'Coupling', *WORDS[1:1 + after]}, text)
                raw = gef_raw(c)
                self.assertTrue({'Coupling', *WORDS[1:1 + after]} <= raw)
                self.assertNotIn(note, got)
                CASES['checks'] += 3
        CASES['layouts'] += n

    # 4 ── column count variation (3 to 5 columns), sparse positions
    def test_column_count_matrix(self):
        n = 0
        specs = [(('Description', 'Qty', 'Amount'), (16, 6, 10)),
                 (('Description', 'HSN', 'Qty', 'Rate', 'Amount'), (16, 8, 6, 9, 10)),
                 (('Item', 'UOM', 'Qty', 'Rate', 'Value'), (12, 6, 6, 9, 10))]
        for heads, widths in specs:
            for missing in range(-1, len(heads)):
                n += 1
                lay = Layout(heads, widths)
                vals = {'Description': 'Spindle', 'Item': 'Spindle', 'HSN': '8483', 'UOM': 'Nos', 'Qty': '2',
                        'Rate': '50.00', 'Amount': '100.00', 'Value': '100.00'}
                row = [vals[h] if k != missing else None for k, h in enumerate(heads)]
                tail = [vals[h] if h not in ('Description', 'Item') else 'Sleeve' for h in heads]
                text = TITLE % (800 + n, EXCL) + '\n'.join([lay.header(), lay.line(row), lay.line(tail)]) + '\n'
                c = card(text)
                with self.subTest(heads=heads, missing=missing):
                    self.assert_conservation(c, text, 1)
                    self.assert_semantics(c, [lay])
                    got = {ln['fields']['description']['value'] for ln in c['invoice']['lines']}
                    self.assertIn('Sleeve', got)
                    t = rows_of(c)[0]
                    if missing >= 0:            # a sparse row keeps its cells for review, never a line
                        self.assertEqual(t['quality']['row_roles'][1], 'sparse_review')
                        self.assertNotIn('Spindle', got)
                    else:
                        self.assertIn('Spindle', got)
                    CASES['checks'] += 3
        CASES['layouts'] += n


# ── arithmetic lineage ───────────────────────────────────────────────────────
def inv_of(text):
    return card(text)['invoice']


def one(inv, name):
    return next(c for c in inv['checks'] if c['check'] == name)


class ArithmeticLineage(unittest.TestCase):
    def assert_shape(self, card_, inv):
        links = gef.case_evidence([card_], 'matrix')['links']
        for c in inv['checks']:
            self.assertEqual(set(c['inputs']) - set(c['targets']), set(c['math_inputs']) - set(c['targets']), c)
            self.assertFalse(set(c['context']) & set(c['math_inputs']), c)
            if c['status'] != 'NOT_CHECKABLE':
                self.assertEqual(set(c['inputs']), set(c['math_inputs']) | set(c['targets']), c)
            for i in c['inputs'] + c['context']:
                self.assertIn(i, links, c['check'])
            CASES['checks'] += 3

    def test_exact_contributors_matrix(self):
        n = 0
        rows = {
            # name: (header, row, line keys of the TAX math, line keys of the GRAND_TOTAL math)
            'printed_amount_unused_rate': ('Description | Qty | Rate | Taxable Value | GST Rate | GST Amount',
                                           'Rotor | 2 | 50.00 | 100.00 | 18% | 18.00', {'tax_amount'}, {'taxable', 'tax_amount'}),
            'derived_from_rate': ('Description | Qty | Rate | Taxable Value | GST Rate',
                                  'Rotor | 2 | 50.00 | 100.00 | 18%', {'taxable', 'gst_rate'}, {'taxable', 'gst_rate'}),
            'components_printed': ('Description | Qty | Rate | Taxable Value | CGST Rate | CGST | SGST Rate | SGST',
                                   'Rotor | 2 | 50.00 | 100.00 | 9% | 9.00 | 9% | 9.00', {'cgst', 'sgst'}, {'taxable', 'cgst', 'sgst'}),
            'amount_no_taxable': ('Description | Qty | Rate | Amount | GST Rate',
                                  'Rotor | 2 | 50.00 | 100.00 | 18%', {'amount', 'gst_rate'}, {'amount', 'gst_rate'}),
            # amount column + printed components and no line total: the base IS quantity x rate
            'base_from_qty_rate': ('Description | Qty | Rate | Amount | CGST Rate | CGST | SGST Rate | SGST',
                                   'Rotor | 2 | 50.00 | 100.00 | 9% | 9.00 | 9% | 9.00', {'cgst', 'sgst'},
                                   {'quantity', 'rate', 'cgst', 'sgst'}),
        }
        charges = {'none': ('', 0, False), 'non_taxable': ('Insurance (non-taxable): 5.00\n', 5, False),
                   'taxable_rate': ('Taxable freight @ 18%: 10.00\n', 11.8, True),
                   'taxable_common': ('Taxable freight: 10.00\n', 11.8, True)}
        for (name, (head, row, tax_keys, gt_keys)), (cname, (cline, cgross, ctax)) in itertools.product(rows.items(), charges.items()):
            n += 1
            gt = 118 + cgross
            tax = 18 + (1.8 if ctax else 0)
            text = (TITLE % (900 + n, 'Tax exclusive') + head + '\n' + row + '\n\n' + cline +
                    'GST: %.2f\nGrand Total: %.2f\nAmount Payable: %.2f' % (tax, gt, gt))
            c = card(text)
            inv = c['invoice']
            with self.subTest(row=name, charge=cname):
                self.assert_shape(c, inv)
                lf = inv['lines'][0]['fields']
                ids = lambda keys: {lf[k]['fact_id'] for k in keys}
                if name == 'base_from_qty_rate':
                    # ORIGINAL (rules 1.7): the base of an amount column printed beside tax components with no line
                    # total was quantity x rate, and TAX_TOTAL_VS_LINES / GRAND_TOTAL PASSED citing quantity, rate
                    # and the components. CAPABILITY CONTAINMENT A (rules 1.8): the printed amount's role is
                    # ambiguous and q x r is never substituted for it -- the line's contribution is UNRESOLVED, the
                    # item-dependent totals are withheld (ITEM_AMOUNT_UNRESOLVED); every operand stays a located fact.
                    ln = inv['lines'][0]
                    self.assertEqual(ln['amount_basis'], 'UNRESOLVED', text)
                    self.assertTrue(any(m.startswith('ITEM_AMOUNT_DERIVATION_RESTRICTED') for m in ln['unresolved_inputs']))
                    self.assertTrue({'quantity', 'rate', 'amount', 'cgst', 'sgst'} <= set(lf), text)
                    for chk in ('TAX_TOTAL_VS_LINES', 'GRAND_TOTAL'):
                        x = one(inv, chk)
                        self.assertEqual(x['status'], 'NOT_CHECKABLE', (chk, text))
                        self.assertIn('ITEM_AMOUNT_UNRESOLVED', x['authorization']['blockers'], (chk, text))
                    CASES['checks'] += 6
                    continue
                ch = inv['charges'][0] if inv['charges'] else None
                ch_tax = set()
                if ch and cname != 'non_taxable':
                    ch_tax = {ch['amount_fact_id']} | ({ch['rate_fact_id']} if ch['rate_fact_id'] else ids(
                        [k for k in ('gst_rate', 'cgst_rate', 'sgst_rate') if k in lf]))
                tc = one(inv, 'TAX_TOTAL_VS_LINES')
                self.assertEqual(set(tc['math_inputs']), ids(tax_keys) | ch_tax, text)
                self.assertEqual(context_relation(tc), 'PASS', text)  # ORIGINAL: tc['status'] (rules 1.11 W3: read through the retained diagnostic)
                g = one(inv, 'GRAND_TOTAL')
                ch_gross = set()
                if ch:
                    ch_gross = {ch['amount_fact_id']} | (ch_tax - {ch['amount_fact_id']} if cname.startswith('taxable') else set())
                self.assertEqual(set(g['math_inputs']), ids(gt_keys) | ch_gross, text)
                self.assertEqual(context_relation(g), 'PASS', text)  # ORIGINAL: g['status'] (rules 1.11 W3: read through the retained diagnostic)
                # quantity / unit price only validate the line: an upstream dependency, never an input
                self.assertFalse(ids({'quantity', 'rate', 'description'} - gt_keys) & set(g['inputs']), text)
                self.assertTrue(any(d.startswith('line 1:LINE_') for d in g['depends_on']), text)
                if ch and cname == 'non_taxable':
                    self.assertIn(ch['amount_fact_id'], tc['context'])
                    self.assertNotIn(ch['amount_fact_id'], tc['math_inputs'])
                lt = [c_ for c_ in inv['checks'] if c_['check'] == 'LINE_TAXABLE']
                if lt:
                    self.assertEqual(set(lt[0]['math_inputs']), ids(['quantity', 'rate']))
                base_keys = gt_keys - tax_keys - {'gst_rate', 'cgst_rate', 'sgst_rate'} or {'taxable'}
                for c_ in inv['checks']:          # line tax: base x its own rate (exclusive)
                    if c_['check'].startswith('LINE_TAX_'):
                        comp = c_['check'].split('_')[-1].lower()
                        self.assertEqual(set(c_['math_inputs']), ids(base_keys | {comp + '_rate'}), (c_, text))
                    elif c_['check'] == 'LINE_TAX':
                        self.assertEqual(set(c_['math_inputs']), ids(base_keys | {'gst_rate'}), (c_, text))
                CASES['checks'] += 6
        CASES['layouts'] += n

    def test_inclusive_component_rates(self):
        # inclusive components are carved out of the combined denominator: both rates contribute
        text = TITLE % (991, 'Rates inclusive of GST') + ('Description | Qty | Rate | Amount | CGST Rate | SGST Rate | CGST | SGST\n'
                                                       'Rotor | 1 | 118.00 | 118.00 | 9% | 9% | 9.00 | 9.00\n\nGST: 18.00\nGrand Total: 118.00')
        c = card(text)
        inv = c['invoice']
        lf = inv['lines'][0]['fields']
        for name in ('LINE_TAX_CGST', 'LINE_TAX_SGST'):
            self.assertTrue({lf['cgst_rate']['fact_id'], lf['sgst_rate']['fact_id']} <= set(one(inv, name)['math_inputs']), name)
        CASES['checks'] += 2

    def test_dependency_propagation_preserved(self):
        # a contradicted base input still blocks an unconditional downstream PASS
        text = TITLE % (990, EXCL) + ('Description | Qty | Rate | Taxable Value | GST Rate\nRotor | 2 | 50.00 | 100.00 | 18%\n\n'
                                      'Taxable Total: 900.00\nGST: 18.00\nGrand Total: 118.00\nAmount Payable: 118.00')
        inv = inv_of(text)
        self.assertEqual(context_relation(one(inv, 'TAXABLE_TOTAL_VS_BASE')), 'MISMATCH')  # ORIGINAL: one(inv, 'TAXABLE_TOTAL_VS_BASE')['status'] (rules 1.11 W3: read through the retained diagnostic)
        for name in ('TAX_TOTAL_VS_LINES', 'GRAND_TOTAL', 'PAYABLE_VS_COMPUTED'):
            self.assertEqual(one(inv, name)['status'], 'NOT_CHECKABLE', name)
            self.assertIn('document:TAXABLE_TOTAL_VS_BASE', one(inv, name)['depends_on'])
        CASES['checks'] += 7


# ── qualified tax ────────────────────────────────────────────────────────────
class QualifiedTax(unittest.TestCase):
    LINE = 'Description | Qty | Rate | Taxable Value\nRotor | 2 | 50.00 | 100.00\n\n'

    def test_qualified_labels_fail_closed(self):
        n = 0
        labels = ['GST if applicable', 'GST (if applicable)', 'IGST if any', 'GST @ 18% if applicable',
                  'Tax as applicable', 'CGST + SGST if applicable', 'VAT where applicable', 'Add: GST if applicable']
        for label, total, payable in itertools.product(labels, ('100.00', '118.00'), (False, True)):
            n += 1
            text = TITLE % (1000 + n, EXCL) + self.LINE + '%s: 18.00\nGrand Total: %s' % (label, total) + (
                '\nAmount Payable: %s' % total if payable else '')
            inv = inv_of(text)
            with self.subTest(label=label, total=total, payable=payable):
                q = [f for f in inv['source_readings'] if f['semantic_role'] == 'TAX_QUALIFIED']
                self.assertEqual(len(q), 1, text)
                self.assertEqual(q[0]['raw_text'], '18.00')
                self.assertEqual(q[0]['tax_treatment'], 'UNKNOWN')
                for name in ('GRAND_TOTAL',) + (('PAYABLE_VS_COMPUTED',) if payable else ()):
                    c = one(inv, name)
                    self.assertEqual(c['status'], 'NOT_CHECKABLE', (name, text))
                    self.assertIn(q[0]['fact_id'], c['context'])
                    self.assertIn('applicab', c['note'])
                self.assertTrue(any('qualified' in p for p in inv['review_points']))
                self.assertFalse(any(ln['fields']['description']['value'].lower().startswith(label.lower()[:3])
                                     for ln in inv['lines'][1:]))
                CASES['checks'] += 6
        CASES['layouts'] += n

    def test_controls(self):
        # explicit (unqualified) tax keeps its verdicts both ways
        for label in ('GST', 'GST @ 18%', 'Tax Total'):
            for total, status in (('118.00', 'PASS'), ('100.00', 'MISMATCH')):
                inv = inv_of(TITLE % (1100, EXCL) + self.LINE + '%s: 18.00\nGrand Total: %s' % (label, total))
                self.assertEqual(context_relation(one(inv, 'GRAND_TOTAL')), status, (label, total))  # ORIGINAL: one(inv, 'GRAND_TOTAL')['status'] (rules 1.11 W3: read through the retained diagnostic)
                self.assertFalse([f for f in inv['source_readings'] if f['semantic_role'] == 'TAX_QUALIFIED'])
                CASES['checks'] += 2
        # qualified wording inside a charge / discount label is that line's own treatment
        inv = inv_of(TITLE % (1101, EXCL) + self.LINE + 'Freight (GST if applicable): 10.00\nGrand Total: 110.00')
        self.assertEqual(inv['charges'][0]['tax_treatment'], 'UNKNOWN')
        self.assertFalse([f for f in inv['source_readings'] if f['semantic_role'] == 'TAX_QUALIFIED'])
        inv = inv_of(TITLE % (1102, EXCL) + self.LINE + 'Discount (GST if applicable): 10.00\nGrand Total: 90.00')
        self.assertFalse([f for f in inv['source_readings'] if f['semantic_role'] == 'TAX_QUALIFIED'])
        # a qualified tax row inside the item table is a summary row, never an item line
        inv = inv_of(TITLE % (1103, EXCL) + 'Description | Qty | Rate | Taxable Value\nRotor | 2 | 50.00 | 100.00\n'
                     'GST if applicable | | | 18.00\n\nGrand Total: 118.00')
        self.assertEqual([ln['fields']['description']['value'] for ln in inv['lines']], ['Rotor'])
        self.assertEqual(one(inv, 'GRAND_TOTAL')['status'], 'NOT_CHECKABLE')
        CASES['checks'] += 6


if __name__ == '__main__':
    r = unittest.main(exit=False, verbosity=2).result
    print('matrix layouts %d, invariant checks %d' % (CASES['layouts'], CASES['checks']))
    sys.exit(0 if r.wasSuccessful() else 1)
