"""Exact statement value survives presentation, Builder and owned saved reports."""
if __name__ == '__main__':
    from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)
import copy, json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import _report_quality_fixture as FX
TMP = tempfile.TemporaryDirectory(prefix='statement_builder_newlines_')
FX.offline(TMP.name)
from backend.api import report as R
from backend.rag import statement_fidelity as SF


class StatementValues(unittest.TestCase):
    def check_chain(self, language, segmented, manual=False):
        english = ('I did not see ignition.\nI called 101.\n\nI waited at the gate.'
                   if language == 'English' else FX.STATEMENT_HI_EN)
        original = english if language == 'English' else FX.STATEMENT_HI
        rec = dict(contract=SF.CONTRACT, source_document='synthetic_statement.pdf',
                   source_hash='synthetic-source-v1', source_language=language,
                   speaker_role='Security Guard', speaker_name='',
                   transcription_original=original, translation_english=english,
                   completeness=SF.COMPLETE, missing_pages=[], unreadable_spans=[])
        if segmented:
            rec['segments'] = [dict(page=i+1, kind='body', original=o, english=e)
                               for i, (o,e) in enumerate(zip(original.split('\n\n'), english.split('\n\n')))]
        wanted = english + '\n\n\nI also called the manager.' if manual else english
        fields = dict(insured='Synthetic Statement Limited', fire_statement=json.dumps(rec, ensure_ascii=False),
                      fire_eyewitness=wanted, cause_of_loss_brief='Fire')
        approval = SF.make_approval(rec, wanted, 'QA Reviewer', '2026-11-19T10:00:00',
                                    accept_marked_unreadable=True)
        fields[SF.APPROVAL_KEY] = json.dumps([approval])
        prov = {'fire_eyewitness': {'source':'manual'}} if manual else {}
        before = copy.deepcopy(fields)
        report = dict(department='Fire',report_type='ILA',sub_type='Fire',raw_fields=fields,field_provenance=prov)
        model = R.compose_fire_ila(report)
        block = next(s for s in model['sections'] if s.get('kind')=='statement')['blocks'][0]
        self.assertEqual(model['values']['fire_eyewitness'], wanted)
        handed = R.fire_builder_fields(fields, prov)
        self.assertEqual(handed['fire_eyewitness'], wanted)
        self.assertEqual(fields,before)
        sid = 'syn_newlines_%s_%s_%s' % (language,segmented,manual)
        req = R.ReportRequest(session_id=sid,department='Fire',report_type='ILA',sub_type='Fire',manual_fields=handed)
        path = R._save_workspace_report(req,report,handed,prov)
        self.assertTrue(path)
        saved = json.loads(Path(path).read_text(encoding='utf-8'))
        reopened = R.fire_builder_fields(saved['fields'],saved['field_provenance'])
        self.assertEqual(reopened['fire_eyewitness'],wanted)
        self.assertEqual(SF.container(reopened['fire_statement'])['statements'][0],rec)
        view = SF.statement_views(reopened,prov)[0]
        self.assertEqual(view['verification'],SF.HUMAN_APPROVED)
        self.assertEqual(view['approval'],approval)
        if not segmented:
            self.assertTrue(block['quote_markers'])
            self.assertIn('as per which the sequence of loss is quoted as under',' '.join(block['intro']))
        elif language != 'English':
            self.assertFalse(block['quote_markers'])
            self.assertEqual(block['logical_page_order'],list(range(1,len(rec['segments'])+1)))
        if language != 'English':
            self.assertIn('English translation.',block['note'])
        report['raw_fields']=reopened
        d,p=R._render_docx(copy.deepcopy(report),sid),R._render_pdf(copy.deepcopy(report),sid)
        dt,pt=FX.docx_text(d),FX.pdf_body_text(p)
        # PDF visual wraps and Word paragraph boundaries differ from stored text;
        # the complete rendered quotation must still match every word in order.
        for text in (dt,pt):
            if block['quote_markers']:
                body=text.split('Quote',1)[1].split('Unquote',1)[0]
                self.assertEqual(FX.flat(body),FX.flat(wanted))
            else:
                self.assertIn(FX.flat(wanted),FX.flat(text))
        evidence = dict(language=language,segmented=segmented,manual=manual,source=original,
                        approved_english=english,composed=model['values']['fire_eyewitness'],
                        builder=handed['fire_eyewitness'],saved=saved['fields']['fire_eyewitness'],
                        reopened=reopened['fire_eyewitness'],quote=block['quote'],
                        docx=dt,pdf=pt,approval=approval)
        evidence_dir=Path('newline_chain_evidence');evidence_dir.mkdir(exist_ok=True)
        (evidence_dir/(sid+'.json')).write_text(json.dumps(evidence,indent=2,ensure_ascii=False),encoding='utf-8')

    def test_legacy_english(self): self.check_chain('English',False)
    def test_legacy_hindi(self): self.check_chain('Hindi',False)
    def test_manual_legacy_english_blank_lines(self): self.check_chain('English',False,True)
    def test_segmented_english(self): self.check_chain('English',True)
    def test_segmented_hindi(self): self.check_chain('Hindi',True)


if __name__=='__main__': unittest.main()
