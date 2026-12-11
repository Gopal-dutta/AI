"""Legacy layout compatibility and strict DOCX reader negative regressions."""
if __name__ == '__main__':
    from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)
import copy, json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import _report_quality_fixture as FX
TMP = tempfile.TemporaryDirectory(prefix='statement_reconciliation_')
FX.offline(TMP.name)
from backend.rag import fire_ila_statement as S, fire_ila_intelligence as I
from backend.rag import statement_fidelity as SF
from backend.api import report as R

class Reader(unittest.TestCase):
    def document(self, value, nested=False):
        import docx
        d=docx.Document()
        p=d.add_table(rows=1, cols=1).cell(0,0).paragraphs[0] if nested else d.add_paragraph()
        p.add_run(value)
        path=Path(TMP.name)/'reader.docx';d.save(path)
        return FX.docx_text(path)

    def test_run_break_tab_and_nested_cell_preserved(self):
        for nested in (False,True):
            self.assertEqual(self.document('Quote\nI saw smoke.\tI called 101.\nUnquote',nested),
                             'Quote\nI saw smoke.\tI called 101.\nUnquote')

    def test_missing_altered_reordered_and_duplicated_text_still_fail_equality(self):
        want='I saw smoke. I called 101.'
        self.assertEqual(FX.flat(self.document('I saw smoke.\nI called 101.')),want)
        for bad in ('I saw smoke.', 'I saw fire. I called 101.',
                    'I called 101. I saw smoke.', 'I saw smoke. I saw smoke. I called 101.'):
            self.assertNotEqual(FX.flat(self.document(bad)),want)

class Compatibility(unittest.TestCase):
    def view(self, language='English', page=None):
        value='I did not see ignition.\nI called 101.\n\nI was told smoke spread.'
        return dict(record=dict(source_language=language,source_document='statement.pdf',
            speaker_role='Security Guard',transcription_original=value,translation_english=value,
            segments=[dict(page=page,kind='body',original=value,english=value)]),
            text=value,verification='HUMAN_APPROVED')

    def test_legacy_line_contract_and_segmented_paragraph_contract(self):
        v=self.view();before=copy.deepcopy(v);out=S.compose(v)
        self.assertEqual(out['quote'],[x for x in v['text'].splitlines() if x])
        self.assertEqual(v,before)
        v=self.view(page=1)
        self.assertEqual(S.compose(v)['quote'],v['text'].split('\n\n'))

    def test_legacy_hindi_delimiters_never_confer_approval_or_change_record(self):
        for verification,label in (('PENDING_REVIEW','Unverified English translation'),
                                   ('HUMAN_APPROVED','English translation')):
            v=self.view('Hindi');v['verification']=verification;before=copy.deepcopy(v)
            out=S.compose(v)
            self.assertTrue(out['quote_markers']);self.assertEqual(out['representation'],label)
            self.assertEqual(v,before)
        self.assertFalse(S.compose(self.view('Hindi',page=1))['quote_markers'])

    def test_legacy_classified_introductions_and_manual_override(self):
        for heading in ("Insured's Statement",'Eyewitness Statement','Self Declaration',
                        "Security Guard's Statement",'Witness Interview','Written Statement'):
            text=heading+'\nI did not see ignition. I called 101.'
            rec=dict(source_document='statement.pdf',source_language='English',speaker_name='QA Maker',
                     speaker_role='Supervisor',transcription_original=text,translation_english=text)
            raw={'insured':'QA Limited','fire_statement':json.dumps(rec),'fire_eyewitness':text}
            report=dict(department='Fire',report_type='ILA',raw_fields=raw)
            before=copy.deepcopy(report)
            model=R.compose_fire_ila(report)
            block=next(s for s in model['sections'] if s['kind']=='statement')['blocks'][0]
            intro=' '.join(block['intro'])
            self.assertIn(heading,intro);self.assertIn('as per which the sequence of loss is quoted as under',intro)
            self.assertIn('QA Maker',intro);self.assertNotIn('we met',intro.lower())
            self.assertNotIn('recorded the statement',intro.lower());self.assertEqual(report,before)
            raw['fire_eyewitness_intro']='Manual source-supported introduction.'
            report['field_provenance']={'fire_eyewitness_intro':{'source':'manual'}}
            model=R.compose_fire_ila(report)
            block=next(s for s in model['sections'] if s['kind']=='statement')['blocks'][0]
            self.assertEqual(block['intro'],['Manual source-supported introduction.'])

    def test_existing_chronology_survives_unnumbered_extended_testimony(self):
        v=self.view();rec=v['record'];rec['segments'][0]['english']='I called 101. I was told smoke spread, but I did not see it myself.'
        existing=[dict(key='circumstances',kind='paras',paras=['The guard reported a call to the fire brigade.']),
                  dict(key='observations',kind='bullets',items=['The inspection records heat damage.'])]
        before=copy.deepcopy(existing)
        out,_=I.report_sections(existing,{'fire_statement':{'statements':[rec]}})
        self.assertEqual(out,before)

if __name__=='__main__':unittest.main()
