"""Generic synthetic acceptance fixtures for the final three DOCINT blockers."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import unittest
from decimal import Decimal
from tools.test_docint_corrections import doc, parse
from backend.docint import analysis, tables, gef
# Rules 1.11 (extraction-first isolation, W3): automatic document-wide verification is withdrawn. Every assertion
# that ORIGINALLY demanded an authoritative document-scope PASS / MISMATCH now reads `context_relation(...)`:
# the check must be withheld by the restriction alone and its retained unverified diagnostic must reach the
# original relation. The original expression stays as the trailing '# ORIGINAL:' comment on each changed line.
from tools._docint_restricted import restricted_relation, context_relation, context_authorized  # noqa: E402

TITLE='TAX INVOICE\nSupplier: Alder Instruments Ltd\nBuyer: Vega Workshop Ltd\nInvoice No: VX-846\nCurrency: INR\n'
def invoice_text(charges='', tax='18.00', payable='118.00', inclusive=False):
    return TITLE+('Rates inclusive of GST\n' if inclusive else 'Tax exclusive\n')+('Description | Quantity | Rate | Amount | GST %\nCoupling | 1 | 118.00 | 118.00 | 18%\n' if inclusive else 'Description | Quantity | Rate | Taxable Value | GST %\nCoupling | 1 | 100.00 | 100.00 | 18%\n')+'\n'+charges+'\nTax Total: '+tax+'\nPayable: '+payable

class ThreeBlockers(unittest.TestCase):
    def check(self, inv, name):
        return next(c for c in inv['checks'] if c['check']==name)

    def test_taxable_charge_wrong_tax_rejected(self):
        inv=parse(invoice_text('Taxable freight: 10.00', '18.00','128.00'))
        self.assertEqual(context_relation(self.check(inv,'TAX_TOTAL_VS_LINES')),'MISMATCH')  # ORIGINAL: self.check(inv,'TAX_TOTAL_VS_LINES')['status']
        self.assertEqual(Decimal(self.check(inv,'TAX_TOTAL_VS_LINES')['expected']),Decimal('19.80'))
        self.assertEqual(context_relation(self.check(inv,'GRAND_TOTAL')),'MISMATCH')  # ORIGINAL: self.check(inv,'GRAND_TOTAL')['status']

    def test_charge_cases_and_lineage(self):
        for label,tax,pay,incl,treatment in [('Taxable freight','19.80','129.80',False,'TAXABLE'),('Non-taxable freight','18.00','128.00',False,'NON_TAXABLE'),('Freight not taxable','18.00','128.00',False,'NON_TAXABLE'),('Not taxable freight','18.00','128.00',False,'NON_TAXABLE'),('Exempt freight','18.00','128.00',False,'NON_TAXABLE'),('Tax-inclusive freight','19.80','129.80',True,'TAX_INCLUSIVE')]:
            with self.subTest(label=label):
                inv=parse(invoice_text(label+(': 11.80' if incl else ': 10.00'),tax,pay,incl))
                self.assertEqual(context_relation(self.check(inv,'TAX_TOTAL_VS_LINES')),'PASS')  # ORIGINAL: self.check(inv,'TAX_TOTAL_VS_LINES')['status']
                self.assertEqual(context_relation(self.check(inv,'GRAND_TOTAL')),'PASS')  # ORIGINAL: self.check(inv,'GRAND_TOTAL')['status']
                self.assertEqual(inv['charges'][0]['tax_treatment'],treatment)
                # Exact contributors (two-blocker contract): every mathematical input is cited,
                # an unrelated reading (payable, description) is not.
                tc=self.check(inv,'TAX_TOTAL_VS_LINES')
                inputs=set(tc['inputs'])
                line=inv['lines'][0]['fields']
                base=line['amount' if incl else 'taxable']['fact_id']
                charge=inv['charges'][0]['amount_fact_id']
                # Exact contributors: line tax = base x printed rate; a non-taxable charge adds
                # zero tax, so its amount is treatment evidence (context), never a tax input.
                expected={base,line['gst_rate']['fact_id']}|({charge} if treatment!='NON_TAXABLE' else set())
                self.assertEqual(set(tc['math_inputs']),expected)
                tax,=[f['fact_id'] for f in inv['source_readings'] if f['semantic_role']=='TAX_TOTAL']
                self.assertEqual(tc['targets'],[tax])
                self.assertEqual(inputs,expected|{tax})
                interp={f['fact_id'] for f in inv['source_readings'] if f['key']=='tax.interpretation'}
                self.assertTrue(interp and interp<=set(tc['context']))
                if treatment=='NON_TAXABLE':
                    self.assertIn(charge,tc['context'])
                unrelated={f['fact_id'] for f in inv['source_readings'] if f['semantic_role']=='PAYABLE_AMOUNT'}|{line['description']['fact_id'],line['quantity']['fact_id'],line['rate']['fact_id']}|interp
                self.assertFalse(unrelated&inputs)

    def test_goods_inclusive_without_charges(self):
        inv=parse(invoice_text('', '18.00','118.00',True))
        self.assertEqual(context_relation(self.check(inv,'GRAND_TOTAL')),'PASS')  # ORIGINAL: self.check(inv,'GRAND_TOTAL')['status']

    def test_document_rate_and_inclusive_scope_evidence(self):
        structured=TITLE+'Tax exclusive\nDescription | Quantity | Rate | Taxable Value\nCoupling | 1 | 100.00 | 100.00\nGST | | 18% | \n\nTaxable freight: 10.00\nPayable: 129.80'
        missing=parse(structured)
        self.assertNotIn('total_tax',missing['totals'])
        self.assertEqual(context_relation(self.check(missing,'GRAND_TOTAL')),'PASS')  # ORIGINAL: self.check(missing,'GRAND_TOTAL')['status']
        printed=parse(structured.replace('18% | ','18% | 19.80'))
        self.assertEqual(context_relation(self.check(printed,'TAX_TOTAL_VS_LINES')),'PASS')  # ORIGINAL: self.check(printed,'TAX_TOTAL_VS_LINES')['status']
        inv=parse(invoice_text('Taxable freight: 10.00','19.80','129.80').replace(' | GST %','').replace(' | 18%','').replace('\nTax Total:','\nGST: 18%\nTax Total:'))
        self.assertEqual(context_relation(self.check(inv,'TAX_TOTAL_VS_LINES')),'PASS')  # ORIGINAL: self.check(inv,'TAX_TOTAL_VS_LINES')['status']
        for inclusive,amount,payable,expected in [(False,'18.00','128.00','MISMATCH'),(True,'19.80','129.80','PASS')]:
            charge='Tax-inclusive freight: 11.80' if inclusive else 'Taxable freight: 10.00'
            text=invoice_text(charge,amount,payable,inclusive).replace(' | GST %','').replace(' | 18%','').replace('Tax Total:','GST @ 18%:')
            printed=parse(text)
            self.assertEqual(context_relation(self.check(printed,'TAX_TOTAL_VS_LINES')),expected)  # ORIGINAL: self.check(printed,'TAX_TOTAL_VS_LINES')['status']
            self.assertTrue(printed['gst']['present'])
            self.assertTrue(any(f['unit']=='%' for f in printed['source_readings'] if f['key']=='tax.gst_rate'))
        inv=parse(invoice_text('Freight taxable: 11.80','19.80','129.80',True))
        self.assertEqual(inv['charges'][0]['tax_treatment'],'TAX_INCLUSIVE')
        self.assertEqual(context_relation(self.check(inv,'TAX_TOTAL_VS_LINES')),'PASS')  # ORIGINAL: self.check(inv,'TAX_TOTAL_VS_LINES')['status']
        self.assertEqual(context_relation(self.check(inv,'GRAND_TOTAL')),'PASS')  # ORIGINAL: self.check(inv,'GRAND_TOTAL')['status']
        self.assertGreater(len(inv['charges'][0]['treatment_evidence_fact_ids']),1)

    def test_inclusive_goods_exclusive_charge(self):
        inv=parse(invoice_text('Freight tax-exclusive GST 18%: 10.00','19.80','129.80',True))
        self.assertEqual(inv['charges'][0]['tax_treatment'],'TAXABLE')
        self.assertEqual(context_relation(self.check(inv,'TAX_TOTAL_VS_LINES')),'PASS')  # ORIGINAL: self.check(inv,'TAX_TOTAL_VS_LINES')['status']
        self.assertEqual(context_relation(self.check(inv,'GRAND_TOTAL')),'PASS')  # ORIGINAL: self.check(inv,'GRAND_TOTAL')['status']

    def test_ambiguous_discount_or_charge_rate(self):
        for text in ('Freight taxable GST 5% or 18%: 10.00','Discount: 5.00','Freight tax-inclusive tax-exclusive: 10.00','Freight taxable / non-taxable: 10.00','Taxable/non-taxable freight: 10.00','Freight not exempt: 10.00','Non-exempt freight: 10.00','Freight non-exempt: 10.00','Freight taxable if applicable: 10.00','Freight taxable pending verification: 10.00',"Freight isn't taxable: 10.00",'Freight might be taxable: 10.00','Freight without GST: 10.00','Freight non-taxable GST 18%: 10.00'):
            inv=parse(invoice_text(text))
            self.assertEqual(self.check(inv,'GRAND_TOTAL')['status'],'NOT_CHECKABLE')

    def test_unknown_charge_always_review(self):
        for tax,pay in [('18.00','128.00'),('19.80','129.80')]:
            card=analysis.analyse_document(doc(invoice_text('Freight: 10.00',tax,pay)))
            inv=card['invoice']
            self.assertEqual(inv['charges'][0]['tax_treatment'],'UNKNOWN')
            self.assertEqual(self.check(inv,'TAX_TOTAL_VS_LINES')['status'],'NOT_CHECKABLE')
            self.assertEqual(self.check(inv,'GRAND_TOTAL')['status'],'NOT_CHECKABLE')
            self.assertTrue(any('charge' in s.lower() for s in card['review_points']))

    def test_multiple_charges_rates_discount(self):
        inv=parse(invoice_text('Packing taxable GST 12%: 20.00\nHandling taxable GST 5%: 10.00\nInsurance non-taxable: 7.00\nTaxable discount GST 18%: 5.00','20.00','152.00'))
        self.assertEqual(len(inv['charges']),3)
        self.assertEqual(context_relation(self.check(inv,'TAX_TOTAL_VS_LINES')),'PASS')  # ORIGINAL: self.check(inv,'TAX_TOTAL_VS_LINES')['status']
        self.assertEqual(context_relation(self.check(inv,'GRAND_TOTAL')),'PASS')  # ORIGINAL: self.check(inv,'GRAND_TOTAL')['status']
        wrong=parse(invoice_text('Packing taxable GST 12%: 20.00','18.00','138.00'))
        self.assertEqual(context_relation(self.check(wrong,'TAX_TOTAL_VS_LINES')),'MISMATCH')  # ORIGINAL: self.check(wrong,'TAX_TOTAL_VS_LINES')['status']
        ordered=parse(invoice_text('Insurance non-taxable: 7.00\nFreight taxable: 10.00','19.80','136.80'))
        self.assertEqual(ordered['freight_tax_treatment'],'taxable')
        self.assertEqual(ordered['totals']['freight']['normalized'],'10.00')
        self.assertEqual(context_relation(self.check(ordered,'GRAND_TOTAL')),'PASS')  # ORIGINAL: self.check(ordered,'GRAND_TOTAL')['status']

    def test_all_charge_types_preserve_treatment(self):
        for name in ('freight','packing','forwarding','handling','installation','erection','testing','transportation','insurance','other invoice charges'):
            inv=parse(invoice_text(name+' non-taxable: 10.00','18.00','128.00'))
            self.assertEqual(inv['charges'][0]['tax_treatment'],'NON_TAXABLE',name)

    def test_equal_separate_structured_charges_survive(self):
        from backend.docint import invoice
        d=doc(TITLE+'Tax exclusive\nTax Total: 21.60\nPayable: 141.60')
        rows=[['Description','Quantity','Rate','Taxable Value','GST %'],
              ['Coupling','1','100.00','100.00','18%'],
              ['Taxable freight','','','10.00',''],
              ['Taxable packing','','','10.00','']]
        d['grids']=[dict(kind='docx',rows=[[(f't1r{r+1}c{c+1}',v) for c,v in enumerate(row)] for r,row in enumerate(rows)])]
        inv=invoice.parse_invoice(d,tables.extract_tables(d))
        self.assertEqual(len(inv['charges']),2)
        self.assertNotEqual(inv['charges'][0]['amount_fact_id'],inv['charges'][1]['amount_fact_id'])
        self.assertEqual(context_relation(self.check(inv,'TAX_TOTAL_VS_LINES')),'PASS')  # ORIGINAL: self.check(inv,'TAX_TOTAL_VS_LINES')['status']
        self.assertEqual(context_relation(self.check(inv,'GRAND_TOTAL')),'PASS')  # ORIGINAL: self.check(inv,'GRAND_TOTAL')['status']

    def test_total_role_matrix(self):
        roles={'Subtotal':'SUBTOTAL','Sub Total':'SUBTOTAL','Total before tax':'TOTAL_BEFORE_TAX','Taxable Total':'TAXABLE_TOTAL','Total Taxable':'TAXABLE_TOTAL','CGST':'CGST_TOTAL','SGST':'SGST_TOTAL','IGST':'IGST_TOTAL','Tax Total':'TAX_TOTAL','Grand Total':'GRAND_TOTAL','Invoice Total':'GRAND_TOTAL','Net Payable':'PAYABLE_AMOUNT','Payable':'PAYABLE_AMOUNT','Amount Payable':'PAYABLE_AMOUNT','Round Off':'ROUND_OFF','Total':'AMBIGUOUS_TOTAL'}
        roles.update({'Invoice Total before tax':'TOTAL_BEFORE_TAX','Amount Payable before GST':'TOTAL_BEFORE_TAX','Taxable Invoice Total':'TAXABLE_TOTAL','Total before tax including freight':'TOTAL_BEFORE_TAX'})
        for label,role in roles.items():
            inv=parse(TITLE+'\n'+label+': 100.00')
            reading=next(f for f in inv['source_readings'] if f.get('raw_label')==label)
            self.assertEqual(reading['semantic_role'],role,label)
            self.assertEqual(reading['raw_text'],'100.00')
            self.assertEqual(reading['printed_scale'],2)

    def test_ambiguous_total_fail_closed(self):
        card=analysis.analyse_document(doc(TITLE+'Description | Qty | Rate | Amount\nSeal | 1 | 100.00 | 100.00\n\nTotal: 100.00'))
        candidate=card['invoice']['totals'].get('grand_total')
        if candidate:
            self.assertEqual(candidate['status'],'REQUIRES_REVIEW')
            self.assertEqual(candidate['semantic_role'],'AMBIGUOUS_TOTAL')
        self.assertFalse(card['invoice']['semantic_totals']['GRAND_TOTAL'])
        self.assertFalse(any(c['check']=='GRAND_TOTAL' and c['status'] in ('PASS','PASS_ROUNDED') for c in card['invoice']['checks']))
        self.assertTrue(any('total' in s.lower() for s in card['review_points']))

    def test_conflicting_taxable_total_and_all_readings(self):
        for label,base,tax,pay,inclusive in [('Taxable freight: 10.00','110.00','19.80','129.80',False),('Non-taxable freight: 10.00','100.00','18.00','128.00',False),('Tax-inclusive freight: 11.80','110.00','19.80','129.80',True)]:
            valid=parse(invoice_text(label,tax,pay,inclusive).replace('Tax Total:',f'Total before tax: 110.00\nTaxable Total: {base}\nTax Total:'))
            self.assertFalse(valid['conflicts'])
            self.assertFalse([c for c in valid['checks'] if c['status']=='MISMATCH'])
            self.assertEqual(context_relation(self.check(valid,'GRAND_TOTAL')),'PASS')  # ORIGINAL: self.check(valid,'GRAND_TOTAL')['status']
        inv=parse(invoice_text().replace('Tax Total:', 'Taxable Total: 900.00\nTotal Taxable: 901.00\nTax Total:'))
        vals={f['normalized'] for f in inv['source_readings'] if f.get('semantic_role')=='TAXABLE_TOTAL'}
        self.assertEqual(vals,{'900.00','901.00'})
        self.assertTrue(any(context_relation(c)=='MISMATCH' for c in inv['checks'] if 'TAXABLE' in c['check']))  # ORIGINAL: c['status']=='MISMATCH'
        self.assertNotEqual(self.check(inv,'GRAND_TOTAL')['status'],'PASS')
        inv=parse(invoice_text().replace('Tax Total:', 'Taxable Total: 900.00\nTax Total:'))
        self.assertEqual(context_relation(self.check(inv,'TAXABLE_TOTAL_VS_BASE')),'MISMATCH')  # ORIGINAL: self.check(inv,'TAXABLE_TOTAL_VS_BASE')['status']

    def test_total_preservation_gef(self):
        card=analysis.analyse_document(doc(invoice_text().replace('Payable:', 'Grand Total: 118.00\nGrand Total: 120.00\nPayable:')))
        evidence=gef.case_evidence([card],'synthetic')
        for f in card['invoice']['source_readings']:
            self.assertIn(f['fact_id'],evidence['links'])
        a=analysis.analyse_document(doc(TITLE+'Grand Total: 118.00','one.txt'))
        b=analysis.analyse_document(doc(TITLE+'Payable: 120.00','two.txt'))
        self.assertTrue(gef.case_evidence([a,b],'synthetic')['conflicts'])

    def test_aligned_sparse_and_valid_following(self):
        header=f"{'ITEM':<24}{'QTY':>8}{'RATE':>12}{'AMOUNT':>14}"
        for qty,rate in [('2',''),('','')]:
            text=header+'\n'+f"{'Cable':<24}{qty:>8}{rate:>12}{'100.00':>14}"+'\n'+f"{'Longer conduit assembly':<24}{'3':>8}{'20.00':>12}{'60.00':>14}"
            t=tables.extract_tables(doc(text))[0]
            self.assertEqual(len(t.rows[1]),4)
            amount=t.rows[1][3]
            self.assertEqual((amount.text,amount.col,amount.ref.column,amount.semantic_header),('100.00',3,4,'AMOUNT'))
            self.assertEqual(t.rows[1][2].text,'')
            self.assertEqual(t.rows[2][2].text,'20.00')

    def test_unresolvable_columns_abstain(self):
        d=doc('Description  Quantity  Rate  Amount\nPump  50.00  100.00')
        t=tables.extract_tables(d)[0]
        self.assertTrue(any(c.col==-1 for c in t.rows[1]))
        for c in t.rows[1]:
            if c.col==-1:
                self.assertIsNone(c.ref.column)
                self.assertEqual(c.semantic_header,'')
                self.assertEqual(c.status,'REQUIRES_REVIEW')
                self.assertEqual(c.ref.cell,'')
        card=analysis.analyse_document(d)
        evidence=gef.case_evidence([card],'synthetic')
        for f in evidence['facts']:
            if f.source_record_id in {x['fact_id'] for x in card['facts'] if x['ref']['column'] is None}:
                self.assertIsNone(f.locator.column)

    def test_pipe_empty_cell(self):
        t=tables.extract_tables(doc('ITEM | QTY | RATE | AMOUNT\nCable | 2 | | 100.00\nRod | 3 | 20.00 | 60.00'))[0]
        self.assertEqual((t.rows[1][2].text,t.rows[1][3].ref.column),('',4))
        wrapped=tables.extract_tables(doc('| CODE | ITEM | QTY | RATE | AMOUNT |\n||Cable|2||100.00|\n|R7|Rod|3|20.00||'))[0]
        self.assertEqual([c.text for c in wrapped.rows[1]],['','Cable','2','','100.00'])
        self.assertEqual(wrapped.rows[1][4].ref.column,5)
        self.assertEqual(len(wrapped.rows[2]),5)
        self.assertEqual(wrapped.rows[2][4].text,'')

    def test_equal_token_count_is_not_column_proof(self):
        header=f"{'ITEM':<24}{'QTY':>8}{'RATE':>12}{'AMOUNT':>14}"
        row=f"{'Cable  spool':<24}{'2':>8}{'':>12}{'100.00':>14}"
        t=tables.extract_tables(doc(header+'\n'+row))[0]
        self.assertTrue(any(c.col==-1 for c in t.rows[1]))
        for c in t.rows[1]:
            if c.col==-1:
                self.assertIsNone(c.ref.column)
                self.assertEqual(c.status,'REQUIRES_REVIEW')

if __name__=='__main__': unittest.main()
