"""Fire ILA manual statement layout, persisted strings and actual run/PDF geometry."""
if __name__ == '__main__':
    from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)
import copy,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools import _report_quality_fixture as FX
TMP=tempfile.TemporaryDirectory(prefix='manual_statement_layout_');FX.offline(TMP.name)
from backend.api import report as R
from backend.rag import statement_fidelity as SF

class ManualLayout(unittest.TestCase):
    def test_saved_strings_docx_breaks_and_pdf_vertical_spacing(self):
        import docx,fitz
        from docx.oxml.ns import qn
        evidence=[]
        for language in ('English','Hindi'):
            for segmented in (False,True):
                gaps=[]
                for blank_lines in (0,1,2,3,5):
                    with self.subTest(language=language,segmented=segmented,blank_lines=blank_lines):
                        source=FX.STATEMENT_HI if language=='Hindi' else 'I originally reported smoke.'
                        wanted='MANUALALPHA I did not see ignition.'+'\n'*(blank_lines+1)+'MANUALOMEGA I called 101.'
                        rec=dict(contract=SF.CONTRACT,source_document='manual.pdf',source_hash='manual-source-v1',
                            source_language=language,speaker_role='Security Guard',transcription_original=source,
                            translation_english=FX.STATEMENT_HI_EN if language=='Hindi' else source,
                            completeness=SF.COMPLETE,missing_pages=[],unreadable_spans=[])
                        if segmented:rec['segments']=[dict(page=1,kind='body',original=source,english=rec['translation_english'])]
                        approval=SF.make_approval(rec,wanted,'QA Reviewer','2026-11-19T10:00:00',accept_marked_unreadable=True)
                        fields=dict(insured='Synthetic Manual Limited',fire_statement=json.dumps(rec,ensure_ascii=False),
                            fire_eyewitness=wanted,cause_of_loss_brief='Fire',**{SF.APPROVAL_KEY:json.dumps([approval])})
                        # All established manual provenance labels use the same preservation.
                        provenance={'fire_eyewitness':{'source':('manual','user','user_saved')[blank_lines%3]}}
                        original=copy.deepcopy(fields);sid='syn_manual_%s_%s_%s'%(language,segmented,blank_lines)
                        report=dict(department='Fire',report_type='ILA',sub_type='Fire',raw_fields=fields,field_provenance=provenance)
                        model=R.compose_fire_ila(report)
                        self.assertEqual(model['values']['fire_eyewitness'],wanted)
                        block=next(s for s in model['sections'] if s.get('kind')=='statement')['blocks'][0]
                        self.assertEqual(block['quote'],[wanted])
                        handed=R.fire_builder_fields(fields,provenance)
                        self.assertEqual(handed['fire_eyewitness'],wanted);self.assertEqual(fields,original)
                        req=R.ReportRequest(session_id=sid,department='Fire',report_type='ILA',sub_type='Fire',manual_fields=handed)
                        for revision in range(3):
                            report['raw_fields']=handed
                            path=R._save_workspace_report(req,report,handed,provenance)
                            saved=json.loads(Path(path).read_text(encoding='utf-8'))
                            self.assertEqual(saved['fields']['fire_eyewitness'],wanted)
                            handed=R.fire_builder_fields(saved['fields'],saved['field_provenance'])
                            self.assertEqual(handed['fire_eyewitness'],wanted)
                            view=SF.statement_views(handed,provenance)[0]
                            self.assertEqual(view['approval'],approval);self.assertEqual(view['verification'],SF.HUMAN_APPROVED)
                            self.assertEqual(view['record'],rec)
                        d,p=R._render_docx(copy.deepcopy(report),sid),R._render_pdf(copy.deepcopy(report),sid)
                        paragraphs=list(docx.Document(d).element.body.iter(qn('w:p')))
                        matches=[para for para in paragraphs if 'MANUALALPHA' in ''.join(x.text or '' for x in para.iter(qn('w:t')))]
                        self.assertEqual(len(matches),1)
                        para=matches[0];parts=[]
                        for x in para.iter():
                            if x.tag==qn('w:t'):parts.append(x.text or '')
                            elif x.tag==qn('w:br'):parts.append('\n')
                        self.assertEqual(''.join(parts),wanted)
                        self.assertEqual(len(list(para.iter(qn('w:br')))),blank_lines+1)
                        with fitz.open(p) as pdf:
                            hits=[(i,page.search_for('MANUALALPHA'),page.search_for('MANUALOMEGA')) for i,page in enumerate(pdf)]
                            hits=[x for x in hits if x[1] and x[2]]
                            self.assertEqual(len(hits),1)
                            _,alpha,omega=hits[0];gap=omega[0].y0-alpha[0].y0
                        self.assertIn(FX.flat(wanted),FX.flat(FX.pdf_body_text(p)))
                        gaps.append((blank_lines,gap))
                        evidence.append(dict(language=language,segmented=segmented,blank_lines=blank_lines,
                            input=wanted,builder=handed['fire_eyewitness'],saved=saved['fields']['fire_eyewitness'],
                            docx_run_text=''.join(parts),docx_breaks=blank_lines+1,pdf_vertical_gap=gap,
                            verification=view['verification'],approval=approval))
                # Actual PDF geometry must grow by one line per intentional blank.
                unit=gaps[0][1]
                for blanks,gap in gaps:self.assertAlmostEqual(gap,unit*(blanks+1),delta=1.0)
        out=Path('manual_blank_evidence');out.mkdir(exist_ok=True)
        (out/'layout_matrix.json').write_text(json.dumps(evidence,indent=2,ensure_ascii=False),encoding='utf-8')

    def test_clear_and_nonstatement_formatting_remain_scoped(self):
        from backend.rag.report_text import collapse_source_soft_wraps
        value='I saw smoke.\n\n\nI called 101.'
        # The shared helpers and ordinary fields keep their established normalization.
        self.assertEqual(R._fire_fmt({'fire_construction':value})['fire_construction'],collapse_source_soft_wraps(value))
        self.assertEqual(R._apply_fmt({'fire_eyewitness':value})['fire_eyewitness'],collapse_source_soft_wraps(value))
        rec=dict(source_document='clear.pdf',source_language='English',transcription_original=value,translation_english=value)
        fields={'fire_statement':json.dumps(rec),'fire_eyewitness':''}
        prov={'fire_eyewitness':{'source':'manual'}}
        handed=R.fire_builder_fields(fields,prov)
        self.assertEqual(handed['fire_eyewitness'],'')
        self.assertTrue(SF.statement_views(handed,prov)[0]['removed'])

    def test_cleared_statement_survives_repeated_save_reopen_and_render(self):
        import shutil
        source='CLEAREDMANUAL I called 101.'
        rec=dict(source_document='clear.pdf',source_language='English',
                 transcription_original=source,translation_english=source,completeness=SF.COMPLETE)
        fields={'fire_statement':json.dumps(rec),'fire_eyewitness':''}
        prov={'fire_eyewitness':{'source':'manual'}}
        sid='syn_manual_deliberately_cleared'
        report=dict(department='Fire',report_type='ILA',sub_type='Fire',raw_fields=fields,field_provenance=prov)
        req=R.ReportRequest(session_id=sid,department='Fire',report_type='ILA',sub_type='Fire',manual_fields=fields)
        for _ in range(3):
            handed=R.fire_builder_fields(fields,prov)
            self.assertEqual(handed['fire_eyewitness'],'')
            path=R._save_workspace_report(req,report,handed,prov)
            saved=json.loads(Path(path).read_text(encoding='utf-8'))
            fields=saved['fields'];prov=saved['field_provenance']
            self.assertEqual(fields['fire_eyewitness'],'')
            view=SF.statement_views(fields,prov)[0]
            self.assertTrue(view['removed']);self.assertTrue(view['blockers'])
            self.assertEqual(view['record'],rec)
        report['raw_fields']=fields
        d,p=R._render_docx(copy.deepcopy(report),sid),R._render_pdf(copy.deepcopy(report),sid)
        self.assertNotIn(source,FX.docx_text(d));self.assertNotIn(source,FX.pdf_body_text(p))
        out=Path('manual_blank_evidence');out.mkdir(exist_ok=True)
        shutil.copy2(d,out/'cleared.docx');shutil.copy2(p,out/'cleared.pdf')
        (out/'cleared.json').write_text(json.dumps(dict(saved='',reopened=R.fire_builder_fields(fields,prov)['fire_eyewitness'],
            source_record=rec,removed=view['removed'],blockers=view['blockers']),indent=2),encoding='utf-8')

if __name__=='__main__':unittest.main()
