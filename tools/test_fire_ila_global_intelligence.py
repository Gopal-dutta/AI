"""Offline, reusable Fire ILA source fidelity and field regressions."""
if __name__ == '__main__':
    from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__,__name__)
import copy,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools import _report_quality_fixture as FX
TMP=tempfile.TemporaryDirectory(prefix='fire_ila_global_')
FX.offline(TMP.name)
from backend.rag import fire_ila_statement as S,fire_ila_intelligence as I
from backend.api import report as R

def view(segments,language='Hindi',**extra):
    rec=dict(source_document='declaration.pdf',source_language=language,speaker_name='A. Khan',
        segments=segments,transcription_original='\n'.join(g['original'] for g in segments),
        translation_english='\n'.join(g['english'] for g in segments))
    return dict(record=rec,text=rec['translation_english'],verification='PENDING_REVIEW',**extra)

class Statements(unittest.TestCase):
    def test_mixed_signature_footer_keeps_material_details(self):
        segments=[dict(page=1,kind='signature',original='हस्ताक्षर',english='[unclear: handwritten mark]'),
            dict(page=2,kind='signature',original='हस्ताक्षर और पॉलिसी विवरण',
                english='Signature: [unclear: mark]\nA. Khan Policy number: SYN/71 Mobile: 1234567890')]
        v=view(segments);before=copy.deepcopy(v);out=S.compose(v)
        self.assertIn('A. Khan Policy number: SYN/71 Mobile: 1234567890',' '.join(out['quote']))
        self.assertNotIn('[unclear: handwritten mark]',' '.join(out['quote']))
        self.assertIn('Signature: [unclear: handwritten signature]',' '.join(out['quote']))
        self.assertIn('STATEMENT_SIGNATURE_CONTENT_REVIEW',out['issues'])
        self.assertEqual(v,before)

    def test_bilingual_addressee_artifact_only_in_unapproved_translation(self):
        value='Claims Department (Claims Department), Example Insurance Ltd.'
        v=view([dict(page=1,kind='addressee',original='दावा विभाग (Claims Department)',english=value)])
        self.assertIn('Claims Department, Example Insurance Ltd.',S.compose(v)['rendered_text'])
        v['edited']=True;v['text']=value
        self.assertEqual(S.compose(v)['rendered_text'],value)
        v['record']['source_language']='English';v.pop('edited')
        self.assertEqual(S.compose(v)['rendered_text'],value)

    def test_signature_segment_keeps_explicit_date_place_and_printed_identity(self):
        text='Signature: [unclear: mark]\nName: A. Khan\nDate: 06-11-2026\nPlace: Example Town'
        v=view([dict(page=1,kind='signature',original='नाम दिनांक स्थान',english=text)])
        out=S.compose(v)
        for field in ('Name: A. Khan','Date: 06-11-2026','Place: Example Town'):
            self.assertIn(field,out['rendered_text'])

    def test_source_span_review_is_bound_to_page_kind_and_exact_original(self):
        import hashlib
        footer=dict(page=2,kind='signature',original='मुद्रित संपर्क विवरण',english='Policy number: SYN/1 Mobile: 1234567890')
        v=view([dict(page=1,kind='body',original='अन्य नंबर',english='Contact number: 1234567890'),footer])
        review=dict(document='declaration.pdf',page=2,segment_kind='signature',
            segment_original_sha256=hashlib.sha256(footer['original'].encode()).hexdigest(),
            status='STATEMENT_TEXT_MISMATCH_UNCONFIRMED',translated_span='1234567890')
        for bad in (dict(review,page=1),dict(review,segment_kind='body'),dict(review,segment_original_sha256='wrong')):
            v['source_reviews']=[bad]
            self.assertNotIn('source transcription requires verification',S.compose(v)['rendered_text'])
        v['source_reviews']=[review];out=S.compose(v)
        self.assertIn('Contact number: 1234567890',out['rendered_text'])
        self.assertIn('[unclear: 1234567890; source transcription requires verification]',out['rendered_text'])
        self.assertIn('STATEMENT_SOURCE_SPAN_REVIEW',out['issues'])

    def test_document_types_follow_source_not_default_eyewitness(self):
        for source,title in [
            ('स्व-घोषणा पत्र (Self Declaration)','Self Declaration'),
            ("Insured's Statement", "Insured's Statement"),
            ('Eyewitness statement','Eyewitness Statement'),
            ('Witness interview','Witness Interview'),
            ("Security guard's statement","Security Guard's Statement"),
            ('Other written account','Written Statement')]:
            self.assertEqual(S.classify(source),title)

    def test_unique_logical_order_uses_physical_identities(self):
        pages=[(1,'Self Declaration\nI declare that:'),(2,'2. The bank was informed.\n3. No compensation received.'),
            (3,'1. I saw smoke.\n2. I called the brigade.\nOther declarations\n1. There is no other insurance.')]
        self.assertEqual(S.ordered_pages(pages),([1,3,2],'unique_clause_continuation'))
        self.assertEqual(S.ordered_pages([(4,'Page 2 of 2\nEnd'),(6,'Page 1 of 2\nStart')])[0],[6,4])

    def test_ambiguous_order_not_guessed(self):
        self.assertEqual(S.ordered_pages([(1,'1. A'),(2,'1. B')])[1],'physical_order_requires_review')

    def test_translation_not_exact_quotation_or_survey_attendance(self):
        v=view([dict(page=1,kind='heading',original='स्व-घोषणा पत्र',english='Self Declaration'),
            dict(page=1,kind='body',original='मैं घर गया था।',english='I was at home.')])
        before=copy.deepcopy(v);out=S.compose(v)
        self.assertFalse(out['quote_markers']);self.assertIn('Unverified English translation',out['representation'])
        self.assertNotIn('survey',out['intro'][0]);self.assertEqual(out['intro'][0].count('A. Khan'),1)
        self.assertEqual(v,before)

    def test_english_wording_and_numbering_not_paraphrased(self):
        original='1. I think it was 04:03 AM.\n2. I did not see ignition.'
        v=view([dict(page=1,kind='body',original=original,english=original)],language='English')
        v['verification']='AUTO_VERIFIED';out=S.compose(v)
        self.assertEqual(out['rendered_text'],original);self.assertTrue(out['quote_markers'])

    def test_native_english_needs_accepted_native_pages(self):
        src={'pages':[(1,"Insured's statement\nI did not see the cause.")]}
        rec=S.native_record(src,'s.pdf',{'1':'digital'})
        self.assertEqual(rec['translation_english'],src['pages'][0][1])
        self.assertIsNone(S.native_record(src,'s.pdf',{'1':'ocr'}))

    def test_unclear_handwriting_not_replaced_with_confident_number(self):
        v=view([dict(page=1,kind='body',original='राशि अस्पष्ट',english='The loss is [unclear: amount].')])
        v['markers']=['[unclear: amount]'];out=S.compose(v)
        self.assertIn('[unclear: amount]',' '.join(out['quote']))
        self.assertIn('STATEMENT_UNCERTAINTY_RETAINED',out['issues'])

    def test_independent_amount_review_marks_only_its_source_page(self):
        v=view([dict(page=1,kind='body',original='बीमा राशि',english='Sum insured INR 500000.'),
                dict(page=2,kind='body',original='क्षति राशि',english='The estimated loss is INR 45000/-.' )])
        v['source_reviews']=[dict(document='declaration.pdf',page=2,status='OCR_AMOUNT_MISMATCH_UNCONFIRMED')]
        out=S.compose(v)
        self.assertIn('Sum insured INR 500000.',' '.join(out['quote']))
        self.assertIn('[unclear: INR 45000/-; source amount requires confirmation]',' '.join(out['quote']))
        self.assertEqual(v['record']['segments'][1]['english'],'The estimated loss is INR 45000/-.')

    def test_tables_preserve_all_cells_without_raw_markdown(self):
        text='| Item | Qty | Location | |---|---|---| | Motor | 3 | Room A | | Pump | 2 | Yard |'
        rows=S.ordered_text(text)
        self.assertEqual(rows,['Item: Motor; Qty: 3; Location: Room A','Item: Pump; Qty: 2; Location: Yard'])

    def test_policy_details_come_only_from_statement_segments(self):
        v=view([dict(page=1,kind='heading',original='घोषणा',english='Declaration'),
            dict(page=1,kind='body',original='मेरी पॉलिसी ABC है।',english='My policy is ABC.'),
            dict(page=1,kind='declaration',original='मैंने मुआवजा नहीं लिया।',english='I have received no compensation.')])
        out=S.compose(v);alltext=' '.join(out['quote'])
        self.assertIn('My policy is ABC.',alltext);self.assertIn('no compensation',alltext)
        self.assertNotIn('bank account',alltext)

    def test_causal_allegation_stays_first_person_testimony(self):
        v=view([dict(page=1,kind='body',original='मेरा विचार',english='I believe a short circuit caused the fire.')])
        self.assertIn('I believe a short circuit caused the fire.',S.compose(v)['quote'])

    def test_missing_translation_segment_blocks(self):
        v=view([dict(page=1,kind='body',original='महत्वपूर्ण कथन',english='')])
        self.assertIn('STATEMENT_TRANSLATION_SEGMENT_MISSING',S.compose(v)['issues'])

    def test_manual_approved_text_not_reordered(self):
        v=view([dict(page=2,kind='body',original='2. B',english='2. B'),dict(page=1,kind='body',original='1. A',english='1. A')],edited=True)
        v['text']='Human-reviewed text';self.assertEqual(S.compose(v)['quote'],['Human-reviewed text'])

class DocumentaryIntelligence(unittest.TestCase):
    def test_repeated_statement_attribution_is_role_independent(self):
        from backend.rag import fire_ila_quality as Q
        for role in ('mother','father','proprietor','security guard'):
            for apostrophe in ('’',"'"):
                for prefix in ('','The notification is recorded. '):
                    lead='the '+role+apostrophe+'s written statement reports that '
                    value=prefix+'According to the written statement on record, '+lead+'smoke was noticed.'
                    sections=[dict(key='circumstances',kind='paras',paras=[value])]
                    result,_=Q.prepare(sections,{})
                    self.assertEqual(result[0]['paras'],[prefix+lead[:1].upper()+lead[1:]+'smoke was noticed.'])
                    self.assertEqual(Q.prepare(sections,{},protected={'circumstances'})[0],sections)

    def test_status_counts_classified_statement_source_once(self):
        raw={'_fire_ila_document_inventory':[
            dict(document='declaration.pdf',doc_type='STATEMENT')],
            'fire_statement':{'statements':[dict(source_document='declaration.pdf',
                segments=[dict(original='Self Declaration',english='Self Declaration',page=1)])]}}
        sections=[dict(key='status',kind='paras',paras=[])]
        # 2026-11-21 (CLAUDE.md §6.7 STATUS): no status sentence is added for documents on
        # record -- they stay in their own fields; an unverified LOR position is a review item
        out,notes=I.report_sections(sections,raw)
        self.assertEqual(out,sections)
        self.assertIn('DOCUMENT_STATUS_REVIEW',[x['code'] for x in notes])
        raw['_fire_ila_document_inventory'].append(dict(document='untranscribed.pdf',doc_type='STATEMENT'))
        out,notes=I.report_sections(sections,raw)
        self.assertEqual(out,sections)
        self.assertEqual(len([x for x in notes if x['code']=='DOCUMENT_STATUS_REVIEW']),1)
        approved=[dict(key='status',kind='paras',paras=['Surveyor-approved status.'])]
        self.assertEqual(I.report_sections(approved,raw,protected_sections={'status'})[0],approved)

    def test_policy_date_inclusion_does_not_assert_cover_in_force(self):
        raw=dict(date_of_loss='03-06-2026',policy_period='01-01-2026 to 31-12-2026')
        model=R.compose_fire_ila({'raw_fields':raw,'field_provenance':{}})
        self.assertIn('falls within the policy period',model['values']['fire_pp_validity'])
        self.assertNotIn('in force',model['values']['fire_pp_validity'])
        raw['fire_pp_validity']='Surveyor-approved policy assessment.'
        model=R.compose_fire_ila({'raw_fields':raw,'field_provenance':{'fire_pp_validity':{'source':'manual'}}})
        self.assertEqual(model['values']['fire_pp_validity'],'Surveyor-approved policy assessment.')

    def test_verified_checkbox_is_a_damage_record_not_a_processing_observation(self):
        raw={'_fire_ila_source_reviews':[dict(document='inspection.pdf',page=3,
            status='OCR_CHECKBOX_MISMATCH',fields=['fire_observations'],
            verified_reading='Original Fire / Heat Damage checkbox is checked.') ]}
        sections=[dict(key='observations',kind='bullets',items=[])]
        # 2026-11-21 (narrative contract: no document-led sentence, no observation from a
        # processing check): the verified checkbox is an evidence-linked review item
        out,notes=I.report_sections(sections,raw)
        self.assertEqual(out,sections)
        rv=[x for x in notes if x['code']=='OBSERVATION_SOURCE_REVIEW']
        self.assertTrue(rv and 'Fire / Heat Damage' in rv[0]['detail'])
        self.assertEqual(I.report_sections(out,raw)[0],out)

    def test_concise_damage_condition_keeps_attribution_and_original(self):
        source='Completely burned and destroyed in the fire'
        row=I.damage_status(dict(item='Motor',quantity='2',condition=source,source_document='s.pdf'),
            {'s.pdf':{'doc_type':'STATEMENT'}})
        self.assertEqual(row['condition'],'Reported: destroyed by fire')
        self.assertEqual(row['condition_as_recorded'],source)
        self.assertEqual(row['damage_status'],'CLAIMED_DAMAGED')
        self.assertEqual(row['quantity'],'2')
        other=I.damage_status(dict(item='Pump',condition='Partially scorched; remained operable'),{})
        self.assertIn('Partially scorched; remained operable',other['condition'])

    def test_short_item_rows_stay_whole_only_when_fire_ila_opts_in(self):
        from docx import Document
        from docx.oxml.ns import qn
        from backend.rag import affected_items as AI
        tbl=AI.table([dict(item='Motor',quantity='2',condition='Reported: damaged'),
            dict(item='Long entry',specification='Long source description. '*900,condition='Reported: extent unverified')])
        def cell_text(cell,value,**kwargs):cell.text=str(value)
        for enabled in (False,True):
            doc=Document()
            table=R._items_table_docx(doc,tbl,18.6,cell_text,lambda c:None,lambda c,b:None,
                label='Affected items',keep_short_rows=enabled)
            self.assertEqual(len([r for r in table.rows if r._tr.trPr.find(qn('w:tblHeader')) is not None]),2)
            self.assertEqual(table.rows[2]._tr.trPr.find(qn('w:cantSplit')) is not None,enabled)
            self.assertIsNone(table.rows[3]._tr.trPr.find(qn('w:cantSplit')))
            self.assertTrue(all(r._tr.trPr.find(qn('w:trHeight')) is None for r in table.rows))
            self.assertTrue(all(not p.paragraph_format.keep_with_next for r in table.rows[2:] for c in r.cells for p in c.paragraphs))

    def test_historical_plot_frame_and_roof_not_mutually_exclusive(self):
        pages=[('sale.pdf',2,'Plot area 129.4 square metres. There is no construction on this plot.'),
            ('survey.pdf',1,'Structure Type: RCC\nTotal floors: Ground Floor (1)\nYear of construction 2021'),
            ('minutes.pdf',2,'We observed the tin shed collapsed. Area approximately 250 sq yards.')]
        docs={'sale.pdf':{'doc_type':'PURCHASE_DEED'},'survey.pdf':{'doc_type':'JIR'},'minutes.pdf':{'doc_type':'MOM'}}
        facts=I.construction_evidence(pages,docs);out=I.construction_text(facts)
        # 2026-11-21 (approved): a historical record is never printed as the structure at the
        # date of loss; its qualifier is kept INTERNALLY (surveyor review), the report plain
        self.assertNotIn('no construction',out.lower());self.assertNotIn('undeveloped',out.lower())
        review=[d for d in I.construction_review(facts) if d['code']=='CONSTRUCTION_HISTORICAL_READING_REVIEW']
        self.assertTrue(review and 'does not establish the structure at the date of loss' in review[0]['detail'])
        self.assertIn('plot area is recorded as',out);self.assertNotIn('built-up area',out)
        self.assertIn('RCC',out);self.assertIn('tin shed',out)
        self.assertFalse(any(x['attribute']=='built_up_area' for x in facts))

    def test_hindi_no_construction_supported(self):
        facts=I.construction_evidence([('record.pdf',1,'भूखण्ड जिसमें कोई तामीर किसी प्रकार की नही है।')])
        self.assertEqual(facts[0]['attribute'],'historical_condition')

    def test_materials_and_floor_count_do_not_infer_a_frame(self):
        pages=[('certificate.pdf',1,'Wall material: brick masonry\nRoof: RCC slab\nFloor material: cement concrete\nNumber of floors: G+2')]
        facts=I.construction_evidence(pages)
        self.assertTrue({'wall_material','roof_material','floor_material','floors'}<={x['attribute'] for x in facts})
        self.assertNotIn('structural_frame',{x['attribute'] for x in facts})
        typed=I.construction_evidence([('survey.pdf',1,'Structure Type: RCC')])
        self.assertEqual(typed[0]['attribute'],'construction_type')
        options=I.construction_evidence([('survey.pdf',1,'Structure Type (RCC/ Load Bearing/ Steel Structure/ Kutcha/ other) Steel Structure')])
        self.assertEqual(options[0]['value'],'Steel Structure')
        self.assertNotIn('structural_frame',{x['attribute'] for x in options})

    def test_statement_display_and_source_record_remain_distinct(self):
        segments=[dict(page=1,kind='heading',original='Self Declaration',english='Self Declaration'),
                  dict(page=1,kind='body',original='मैंने आग देखी।',english='I saw the fire.')]
        v=view(segments);record=v['record'];raw={'fire_statement':json.dumps({'statements':[record]}),'fire_eyewitness':record['translation_english']}
        before=raw['fire_statement'];out,_=I.enrich(raw,{})
        self.assertEqual(out['fire_statement'],before)
        self.assertIn('Self Declaration',out['fire_eyewitness'])

    def test_damage_destruction_is_not_physical_verification(self):
        docs={'s.pdf':{'doc_type':'GENERAL','fields':{'statement_by':'Owner'}}}
        row={'item':'Pump','quantity':'2','condition':'completely destroyed','source_document':'s.pdf','source_page':3}
        out=I.damage_status(row,docs)
        self.assertEqual(out['damage_status'],'CLAIMED_DAMAGED');self.assertTrue(out['condition'].startswith('Reported:'))
        self.assertEqual(out['quantity'],'2');self.assertEqual(out['source_page'],3)
        self.assertEqual(I.damage_status(out,docs),out)

    def test_observed_collapse_does_not_confirm_reported_melting(self):
        docs={'notes.pdf':{'doc_type':'MOM'}}
        row={'item':'metal shed','condition':'Melted and collapsed','source_document':'notes.pdf','source_text':'collapse observed'}
        out=I.damage_status(row,docs,[{'document':'notes.pdf','quote':'We observed the metal shed collapsed and the solar panels were broken and damaged.'}])
        self.assertEqual(out['condition'],'Observed: collapsed; reported: Melted and collapsed')
        self.assertEqual(out['extent_status'],'MIXED_REPORTED_AND_OBSERVED')

    def test_missing_or_ai_reserve_cannot_be_acknowledged_into_final_issue(self):
        from fastapi import HTTPException
        for raw,prov in [({},{}),({'fire_provision_amount':'[unclear: 5000]'},{'fire_provision_amount':{'source':'manual'}}),
            ({'fire_provision_amount':'5000'},{'fire_provision_amount':{'source':'fire_narrative'}})]:
            report={'fire_ila':{'values':{}},'raw_fields':raw,'field_provenance':prov}
            with self.assertRaises(HTTPException) as failure:R._release_review(report,raw,'',[],[],finalize=True)
            self.assertEqual(failure.exception.detail['code'],'FINANCIAL_DECISION_REQUIRED')
        for value in ('0','Rs. 5,000','INR 5000.00'):
            self.assertFalse(I.financial_blockers({'fire_provision_amount':value},{'fire_provision_amount':{'source':'manual'}}))

    def test_administrative_table_is_readable_without_new_facts(self):
        source='Description Information Name of the insured B. Singh Business Milling Policy number TEST-8 Sum insured (machinery) INR 800000 Financial institution (bank) XYZ Bank'
        result=S.administrative_text(source)
        self.assertIn('Name of the insured: B. Singh\n\nBusiness: Milling',result)
        self.assertIn('Sum insured (machinery): INR 800000',result)
        self.assertIn('Financial institution (bank): XYZ Bank',result)
        self.assertEqual(S.administrative_text('I informed the bank. My policy number is TEST-8.'),'I informed the bank. My policy number is TEST-8.')
        self.assertEqual(source.replace(' ',''),result.replace(' ','').replace('\n','').replace(':',''))

    def test_construction_uses_no_internal_filenames_or_field_dump(self):
        facts=I.construction_evidence([('private.pdf',3,'Structure Type (RCC/ Load Bearing/ Other) RCC\nNumber of floors: Ground Floor\nYear of construction 2020')])
        output=I.construction_text(facts)
        self.assertNotIn('private.pdf',output);self.assertNotIn('(p3)',output)
        self.assertIn('RCC construction',output);self.assertIn('ground floor',output);self.assertIn('2020',output)
        self.assertEqual(len(output.split('\n\n')),1)

    def test_current_vacant_site_is_not_a_historical_deed(self):
        facts=I.construction_evidence([('inspection.pdf',1,'There is no construction on the plot.')],{'inspection.pdf':{'doc_type':'JIR'}})
        self.assertEqual(facts[0]['attribute'],'property_condition')
        self.assertNotIn('earlier property record',I.construction_text(facts))

    def test_legacy_api_appointment_date_is_not_promoted_to_instruction_date(self):
        raw={'insured':'Test Owner','date_of_appointment':'03-06-2026','date_of_loss':'01-06-2026'}
        out,notes=I.report_sections([{'key':'preamble','paras':['Original.']}],raw,context={'appointment':''})
        self.assertNotIn('03-06-2026',str(out))
        # 2026-11-21: the approved preamble is never rewritten here; the unverified attendance
        # is a release item instead
        self.assertEqual(out,[{'key':'preamble','paras':['Original.']}])
        self.assertIn('PREAMBLE_ATTENDANCE_REVIEW',[x['code'] for x in notes])

    def test_status_keeps_document_names_internal(self):
        raw={'_fire_ila_document_inventory':json.dumps([{'document':'sensitive_UPLOAD.pdf','doc_type':'MOM'}])}
        out,notes=I.report_sections([{'key':'status','paras':['Old.']}],raw)
        self.assertNotIn('sensitive_UPLOAD.pdf',str(out))
        self.assertTrue(any(x['code']=='DOCUMENT_STATUS_REVIEW' for x in notes))

    def test_status_does_not_turn_a_witness_account_into_an_insured_declaration(self):
        raw={'_fire_ila_document_inventory':'[{"document":"s.pdf","doc_type":"STATEMENT"}]',
            'fire_statement':json.dumps({'statements':[{'speaker_role':'Eyewitness','transcription_original':'Eyewitness Statement\nI called the fire brigade.'}]})}
        # 2026-11-21: STATUS is never rewritten from the statement record (no status sentence
        # names it); a witness account is never turned into the insured's declaration
        out,_=I.report_sections([{'key':'status','paras':['Old.']}],raw)
        self.assertEqual(out,[{'key':'status','paras':['Old.']}])
        self.assertNotIn('insured’s declaration',str(out))

    def test_other_component_damage_not_attributed_to_shed(self):
        row={'item':'tin shed','condition':'Melted and collapsed','source_document':'notes.pdf','source_text':'collapse observed'}
        observed=[{'document':'notes.pdf','quote':'We observed that the tin shed collapsed and the solar panels were broken and damaged.'}]
        result=I.damage_status(row,{'notes.pdf':{'doc_type':'MOM'}},observed)
        self.assertTrue(result['condition'].startswith('Observed: collapsed; reported:'))
        self.assertNotIn('Observed: collapsed, broken',result['condition'])

    def test_policy_selected_excess_unifies_field_and_preserves_authority(self):
        raw={'policy_excess':'Other peril 2%','fire_excess_rows':json.dumps([{'text':'Rs8000 standard excess'}])}
        f,p=I.enrich(raw,{})
        self.assertEqual(f['policy_excess'],'Rs8000 standard excess')
        for source in ('manual','api'):
            self.assertEqual(I.enrich(raw,{'policy_excess':{'source':source}})[0]['policy_excess'],raw['policy_excess'])

    def test_reserve_placeholder_never_becomes_recommendation(self):
        sections=[{'key':'provision','kind':'paras','paras':['Maintain Rs [To Be Filled By User].']}]
        out,issues=I.report_sections(sections,{})
        # 2026-11-21: the red reserve slot stays visible (never a recommendation, never removed);
        # the missing reserve is a CRITICAL release item
        self.assertEqual(out,sections)
        self.assertIn(('RESERVE_DECISION_REQUIRED','critical'),[(r['code'],r['severity']) for r in issues])
        self.assertEqual(I.report_sections(sections,{},['provision'])[0],sections)

    def test_summary_cells_preserve_raw_estimate_and_flag_dispute(self):
        raw={'md_intimated_loss':'Rs 90000','_amount_discrepancies':'source disagreement'}
        sections=[{'key':'claim_details','rows':[{'label':'LOSS CLAIMED','value':'Rs 90000'},
            {'label':'PROVISION AMOUNT','value':'To Be Filled By User'}]}]
        # 2026-11-21 (API display precedence, CLAUDE.md §5.1 / §6.7): LOSS CLAIMED prints the case
        # record's estimate as it stands and the reserve slot stays visible; the dispute is a
        # CRITICAL release item, never a qualifier glued onto the cell
        out,notes=I.report_sections(sections,raw)
        self.assertEqual(out[0]['rows'][0]['value'],'Rs 90000')
        self.assertEqual(out[0]['rows'][1]['value'],'To Be Filled By User')
        self.assertIn(('CLAIM_AMOUNT_CONFIRMATION_REQUIRED','critical'),[(x['code'],x['severity']) for x in notes])
        self.assertEqual(raw['md_intimated_loss'],'Rs 90000')

    def test_registered_time_recovery_distinguishes_extinguishment(self):
        repo={'documents':{'m.pdf':{'fields':{'time_of_loss':'about 3:45 PM','key_values':{'Time fire extinguished':'8 PM'}}}}}
        out,_=I.enrich({}, {},repo)
        self.assertEqual(out['fire_time_of_loss'],'Approximately 3:45 PM')
        self.assertIn('8 PM',out['_fire_ila_extinguishment_sources'])

    def test_witness_chronology_does_not_become_the_insureds_account(self):
        raw={'fire_statement':json.dumps({'statements':[{'speaker_role':'Eyewitness','source_document':'w.pdf',
            'segments':[{'page':1,'kind':'body','original':'1. I called the brigade.','english':'1. I called the brigade.'}]}]})}
        result,_=I.report_sections([{'key':'circumstances','kind':'bullets','items':[]}],raw)
        self.assertIn('According to the witness’s statement',str(result))
        self.assertNotIn('the insured',str(result))

    def test_composer_manual_and_api_values_preserved(self):
        report=dict(department='Fire',report_type='ILA',raw_fields={'insured':'Example Owner','policy_no':'TEST/9',
            'fire_construction':'Surveyor construction text','fire_provision_text':'Surveyor reserve text'},
            field_provenance={'fire_construction':{'source':'manual'},'fire_provision_text':{'source':'manual'}})
        model=R.compose_fire_ila(report);sections={s['key']:s for s in model['sections']}
        self.assertIn('Surveyor construction text',str(sections['construction']))
        self.assertIn('Surveyor reserve text',str(sections['provision']))

    def test_policy_subsection_builder_saved_roundtrip_matches_printed_composition(self):
        # The evidence composer can qualify any policy subsection. Its corrected
        # prose must reach the Builder and survive an untouched save/reopen.
        from unittest.mock import patch
        original = I.report_sections
        def qualify(sections, raw, protected_sections=(), context=None):
            sections, findings = original(sections, raw, protected_sections, context)
            for section in sections:
                if section.get('key') == 'purview':
                    for index, subsection in enumerate(section['subsections']):
                        subsection['paras'] = ['Source-qualified policy paragraph %d.' % index]
            return sections, findings
        with patch.object(I, 'report_sections', side_effect=qualify):
            model = R.compose_fire_ila({'raw_fields': {}, 'field_provenance': {}})
            builder = R.fire_builder_fields({}, {})
            saved = json.loads(json.dumps({'raw_fields': builder, 'field_provenance': {}}))
            reopened = R.compose_fire_ila(saved)
        for key, index in R._FIRE_KEY_PURVIEW.items():
            expected = 'Source-qualified policy paragraph %d.' % index
            self.assertEqual(model['values'][key], expected)
            self.assertEqual(builder[key], expected)
            section = next(s for s in reopened['sections'] if s['key'] == 'purview')
            self.assertEqual(section['subsections'][index]['paras'], [expected])

    def test_manual_claim_prose_is_preserved_with_separate_review_finding(self):
        report=dict(department='Fire',report_type='ILA',raw_fields={
            'fire_insured_claim':'Surveyor approved claim narrative.',
            '_amount_discrepancies':'A source amount requires review.'},
            field_provenance={'fire_insured_claim':{'source':'manual'}})
        model=R.compose_fire_ila(report)
        section=next(s for s in model['sections'] if s['key']=='insured_claim')
        self.assertEqual(section['paras'],['Surveyor approved claim narrative.'])
        self.assertIn('CLAIM_AMOUNT_CONFIRMATION_REQUIRED',model['values']['_narrative_consistency'])

class StatementTableRegression(unittest.TestCase):
    TABLE = ('| Item | Quantity | Location |\n| --- | --- | --- |\n'
             '| Motor | | Roof |\n| Pump | 2 | |\n| Fan | | Shed |')

    def test_blank_cells_keep_every_semantic_column_and_row(self):
        expected = ['Item: Motor; Quantity: ; Location: Roof',
                    'Item: Pump; Quantity: 2; Location: ',
                    'Item: Fan; Quantity: ; Location: Shed']
        self.assertEqual(S.ordered_text(self.TABLE), expected)
        table = ('| Item | Qty | Unit | Location | Damage |\n|---|---|---|---|---|\n'
                 '| | 2 | nos. | | cracked |\n| Pump | | | | |\n| | | | | |')
        self.assertEqual(S.ordered_text(table), [
            'Item: ; Qty: 2; Unit: nos.; Location: ; Damage: cracked',
            'Item: Pump; Qty: ; Unit: ; Location: ; Damage: ',
            'Item: ; Qty: ; Unit: ; Location: ; Damage: '])

    def test_flattened_rows_retain_blank_cells_and_explicit_boundaries(self):
        flat = self.TABLE.replace('\n', ' ')
        self.assertEqual(S.ordered_text(flat), S.ordered_text(self.TABLE))
        broken = '| Item | Qty | |---|---| Motor | 2 | Pump |'
        self.assertEqual(S.ordered_text(broken), [broken])

    def test_multiline_cells_and_literal_pipes_keep_cell_identity(self):
        table = '| Item | Qty | Location |\n|---|---|---|\n| Motor\\|Drive<br>Type A | 2 nos. | Floor<br/>Room B |'
        self.assertEqual(S.ordered_text(table),
            ['Item: Motor|Drive\nType A; Qty: 2 nos.; Location: Floor\nRoom B'])

    def test_merged_and_broken_ocr_tables_retain_source_with_review(self):
        for table in ('<table><tr><td rowspan="2">Motor</td><td>2</td></tr><tr><td>Roof</td></tr></table>',
                      '| Item | Qty | Location |\n|---|---|---|\n| Motor | Roof |',
                      '| Item | Qty |\n|---|---|\n| Motor\nType A | 2 |'):
            for language in ('Hindi', 'English'):
                with self.subTest(table=table, language=language):
                    v = view([dict(page=1, kind='body', original=table, english=table)], language=language)
                    out = S.compose(v)
                    self.assertEqual(out['quote'], [table])
                    self.assertIn('STATEMENT_TABLE_PRESENTATION_REVIEW', out['issues'])
                    self.assertEqual(out['original_segments'], v['record']['segments'])

    def test_hindi_tables_and_ocr_metadata_keep_cells_and_source_reference(self):
        table = '| वस्तु | संख्या | स्थान |\n|---|---|---|\n| मोटर | | छत |\n| पंप | २ | |'
        v = view([dict(page=3, kind='body', original=table, english=self.TABLE)])
        v['record'].update(source_pages='3', page_text_origin='ocr')
        before = copy.deepcopy(v)
        out = S.compose(v)
        self.assertEqual(S.ordered_text(table), ['वस्तु: मोटर; संख्या: ; स्थान: छत', 'वस्तु: पंप; संख्या: २; स्थान: '])
        self.assertEqual(out['tables'][0]['rows'], [['Motor', '', 'Roof'], ['Pump', '2', ''], ['Fan', '', 'Shed']])
        self.assertEqual(out['tables'][0]['source_document'], 'declaration.pdf')
        self.assertEqual(out['tables'][0]['source_pages'], '3')
        self.assertEqual(v, before)

    def test_repeated_headers_and_multiple_pages_do_not_become_property(self):
        header = '| Item | Quantity | Location |\n| --- | --- | --- |\n'
        table = self.TABLE + '\n' + header + '| Valve | 4 | Yard |'
        self.assertEqual(S.ordered_text(table)[-1], 'Item: Valve; Quantity: 4; Location: Yard')
        self.assertEqual(len(S.ordered_text(table)), 4)
        v = view([dict(page=1, kind='body', original=self.TABLE, english=self.TABLE),
                  dict(page=2, kind='body', original=header+'| Valve | 4 | Yard |', english=header+'| Valve | 4 | Yard |')])
        self.assertEqual(len(S.compose(v)['tables']), 2)
        self.assertEqual(len(S.compose(v)['quote']), 4)

    def test_statement_table_builder_save_reopen_and_docx(self):
        from backend.rag import statement_fidelity as SF
        source = "Insured's statement\nI called the brigade.\n\n" + self.TABLE
        rec = S.native_record({'pages': [(1, source)]}, 'native.pdf', {'1': 'digital'})
        f = {'fire_eyewitness': source, 'fire_statement': json.dumps({'contract': SF.CONTRACT, 'statements': [rec]})}
        original = copy.deepcopy(f)
        builder = R.fire_builder_fields(f, {})
        saved = json.loads(json.dumps({'raw_fields': builder, 'field_provenance': {}}))
        model = R.compose_fire_ila(saved)
        statement = next(s for s in model['sections'] if s['key'] == 'eyewitness')
        text = ' '.join(statement['blocks'][0]['quote'])
        for expected in S.ordered_text(self.TABLE):
            self.assertIn(expected, text)
        report = dict(saved, department='Fire', report_type='ILA', canonical_snapshot=True, fire_ila=model)
        text = FX.docx_text(R._render_docx(report, 'synthetic-statement-empty-cells'))
        for expected in S.ordered_text(self.TABLE):
            self.assertIn(expected.strip(), text)
        self.assertEqual(f, original)

    def test_table_layout_conversion_does_not_invalidate_english_or_human_approval(self):
        from backend.rag import statement_fidelity as SF
        for language in ('English', 'Hindi'):
            source = "Insured's statement\nI called the brigade.\n\n" + self.TABLE
            rec = S.native_record({'pages': [(1, source)]}, 'native.pdf', {'1': 'digital'})
            rec.update(source_language=language, fidelity={'status': SF.VERIFIED})
            for human in (False, True) if language == 'English' else (True,):
                with self.subTest(language=language, human=human):
                    f = {'fire_eyewitness': source, 'fire_statement': json.dumps({'contract': SF.CONTRACT, 'statements': [rec]})}
                    if human:
                        f[SF.APPROVAL_KEY] = json.dumps([SF.make_approval(rec, source, 'Surveyor', '18-11-2026')])
                    for _ in range(2):
                        f = R.fire_builder_fields(json.loads(json.dumps(f)), {})
                        # The existing display formatter may normalize soft
                        # wraps; source words, table delimiters and the approval
                        # hash must survive, and the original record stays exact.
                        self.assertEqual(SF.text_sha(f['fire_eyewitness']), SF.text_sha(source))
                        self.assertEqual(SF.container(f['fire_statement'])['statements'][0]['translation_english'], source)
                        status = SF.statement_views(f)[0]
                        self.assertEqual(status['verification'], SF.HUMAN_APPROVED if human else SF.AUTO_VERIFIED)
                        self.assertEqual(status['approval_rejected'], [])


class PolicySubsectionIsolation(unittest.TestCase):
    def fixture(self):
        c = FX.fire_case()
        f, p = copy.deepcopy(c['fields']), copy.deepcopy(c['prov'])
        f['fire_item_rows_source'] = json.dumps([dict(row_id='solar', item='Solar panels', quantity='3',
            condition='Reported damaged', source_document='statement.pdf', specification='rooftop')])
        return R.fire_builder_fields(f, p), p

    def values(self, fields, prov):
        model = R.compose_fire_ila(json.loads(json.dumps({'raw_fields': fields, 'field_provenance': prov})))
        return {k: model['values'][k] for k in R._FIRE_KEY_PURVIEW}, model

    def test_each_subsection_edit_preserves_every_peer_and_docx(self):
        for key in R._FIRE_KEY_PURVIEW:
            with self.subTest(key=key):
                fields, prov = self.fixture()
                baseline, _ = self.values(fields, prov)
                fields[key] = 'Surveyor reviewed %s: retain exclusion and source qualification.' % key
                prov[key] = {'source': 'manual'}
                for _ in range(2):
                    fields = R.fire_builder_fields(json.loads(json.dumps(fields)), prov)
                    values, model = self.values(fields, prov)
                    for other in baseline:
                        self.assertEqual(values[other], fields[key] if other == key else baseline[other], other)
                text = FX.docx_text(R._render_docx(dict(department='Fire', report_type='ILA', raw_fields=fields,
                    field_provenance=prov, canonical_snapshot=True, fire_ila=model), 'synthetic-policy-'+key))
                self.assertIn(fields[key], text)
                if key != 'fire_pp_property':
                    self.assertIn('Plant and Machinery cover alone does not establish their inclusion', text)
                self.assertIn('PROPERTY_CLASSIFICATION_REVIEW', model['values']['_narrative_consistency'])

    def test_sequential_edits_and_repeated_saves_keep_manual_values(self):
        fields, prov = self.fixture()
        expected, _ = self.values(fields, prov)
        for index, key in enumerate(R._FIRE_KEY_PURVIEW):
            fields[key] = expected[key] = 'Manual correction %d: applicability remains qualified.' % index
            prov[key] = {'source': 'user_saved'}
            fields = R.fire_builder_fields(fields, prov)
            values, _ = self.values(fields, prov)
            self.assertEqual(values, expected)

    def test_each_manual_clear_preserves_peers_and_review_findings(self):
        for key in R._FIRE_KEY_PURVIEW:
            with self.subTest(key=key):
                fields, prov = self.fixture()
                expected, _ = self.values(fields, prov)
                fields[key] = expected[key] = ''
                prov[key] = {'source': 'manual'}
                fields = R.fire_builder_fields(fields, prov)
                values, model = self.values(fields, prov)
                self.assertEqual(values, expected)
                self.assertIn('PROPERTY_CLASSIFICATION_REVIEW', model['values']['_narrative_consistency'])

    def test_policy_refresh_updates_untouched_field_and_retains_manual_peer(self):
        fields, prov = self.fixture()
        fields['fire_pp_interest'] = 'Manual ownership correction.'
        prov['fire_pp_interest'] = {'source': 'manual'}
        fields['policy_period'] = '01-01-2025 to 31-12-2025'
        prov['policy_period'] = {'source': 'manual'}
        fields = R.fire_builder_fields(fields, prov)
        values, _ = self.values(fields, prov)
        self.assertEqual(values['fire_pp_interest'], 'Manual ownership correction.')
        self.assertIn('2025', values['fire_pp_validity'])
        self.assertIn('Plant and Machinery cover alone does not establish their inclusion', values['fire_pp_property'])


class NarrativeAttributionRegression(unittest.TestCase):
    def test_plural_and_reflexive_accounts_are_attributed_without_pronoun_guessing(self):
        for role in ('Insured', 'Eyewitness', 'Security guard', 'Shift supervisor'):
            for clause in ('We arrived at the factory.', 'Our staff called us on our phone.',
                           'We ourselves called the brigade.', 'I myself called for help.', "I've called the brigade.",
                           'We believe the fire spread after a possible short circuit.'):
                with self.subTest(role=role, clause=clause):
                    rec = dict(speaker_role=role, source_document='account.pdf',
                        segments=[dict(page=1, kind='body', original=clause, english='1. '+clause)])
                    raw = {'fire_statement': {'statements': [rec]}}
                    before = copy.deepcopy(raw)
                    output, findings = I.report_sections([dict(key='circumstances', kind='bullets', items=[]),
                        dict(key='observations', kind='bullets', items=['The inspection record notes heat damage.'])], raw)
                    line = output[0]['items'][0]
                    self.assertIn('statement: “'+clause+'”', line)
                    self.assertTrue(line.startswith('According to '))
                    self.assertEqual(output[1]['items'], ['The inspection record notes heat damage.'])
                    self.assertTrue(any(f['code'] == 'CHRONOLOGY_TRANSLATION_REVIEW' for f in findings))
                    self.assertEqual(raw, before)

    def test_plural_quote_and_approved_translation_are_unchanged(self):
        value = 'We arrived at the factory. Our staff called us.'
        for language in ('Hindi', 'English'):
            v = view([dict(page=1, kind='body', original=value, english=value)], language=language, approval={'reviewer': 'surveyor'})
            v.update(text=value, verification='HUMAN_APPROVED')
            self.assertEqual(S.compose(v)['rendered_text'], value)

    def test_unnumbered_numbered_and_bulleted_accounts_keep_negation_and_hearsay(self):
        clause = 'We were told the fire spread; we did not see ignition.'
        for prefix in ('', '1. ', '1) ', '- '):
            rec = dict(speaker_role='Witness', source_document='account.pdf',
                segments=[dict(page=1, kind='body', original=prefix+clause, english=prefix+clause)])
            out, _ = I.report_sections([dict(key='circumstances', kind='paras', paras=[])],
                                       {'fire_statement': {'statements': [rec]}})
            self.assertIn(clause, str(out))
            self.assertIn('According to the witness’s statement:', str(out))

    def test_multiple_makers_and_manual_mom_narrative_keep_separate_authors(self):
        records = [dict(speaker_role=role, source_document=role+'.pdf', segments=[dict(page=1, kind='body',
            original='We arrived.', english='1. We arrived at '+location+'.')])
            for role, location in (('Insured', 'factory'), ('Eyewitness', 'yard'))]
        raw = {'fire_statement': {'statements': records}}
        output, _ = I.report_sections([dict(key='circumstances', kind='paras', paras=[])], raw)
        self.assertIn('insured’s statement', output[0]['items'][0])
        self.assertIn('witness’s statement', output[0]['items'][1])
        manual = [dict(key='circumstances', kind='paras', paras=['The MOM records a separate surveyor visit.'])]
        self.assertEqual(I.report_sections(manual, raw, {'circumstances'})[0], manual)


if __name__=='__main__':unittest.main()
