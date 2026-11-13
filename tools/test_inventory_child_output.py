"""Child corrections survive real override persistence and report rendering, offline."""
if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'frontend')]
from tools import _report_quality_fixture as FX
TMP = tempfile.TemporaryDirectory(prefix='child-output-')
FX.offline(TMP.name)
from backend.rag import affected_items as AI
from backend.db import user_overrides_db as DB
from backend.api import overrides as OV
from views.report import items as UI
REAL_GET = DB.get_overrides


def resolved(coroutine):
    # These endpoints perform synchronous SQLite work without awaiting I/O.
    # Drive them directly so an event loop's Windows self-pipe is not mistaken
    # for a provider call by the offline fixture's socket poison.
    try:
        coroutine.send(None)
    except StopIteration as done:
        return done.value
    finally:
        coroutine.close()
    raise AssertionError('Endpoint unexpectedly requires asynchronous I/O')


def source_row():
    return dict(item='Book stock', specification='Four source title entries', quantity='12 books (JIR record)',
                condition='Wet', count_evidence={'state':'SOURCE_VERIFIED','count':12},
                source_rows=[dict(row_id=f'synthetic#{i}', item=f'Source title {i}', quantity='3 books',
                                  condition='Wet', source_document='synthetic-inventory.pdf', source_page=2,
                                  verification_status='NOT_PHYSICALLY_VERIFIED') for i in range(4)])


class ChildOutput(unittest.TestCase):
    def test_large_inventory_multiple_long_corrections_layout(self):
        import zipfile
        import docx
        import fitz
        from docx.oxml.ns import qn
        row=source_row()
        row.update(specification='Source title entries retained',quantity='3,000 books (JIR record)',
                   count_evidence={'state':'SOURCE_VERIFIED','count':3000})
        row['source_rows']=[dict(row['source_rows'][0],row_id=f'large#{i}',item=f'Original title {i}')
                            for i in range(1000)]
        original=copy.deepcopy(row)
        notes=[];tokens=[]
        for n,i in enumerate(range(0,1000,50)):
            token=f'CorrectedChild{n:03d}'
            description=(token+' technical reference describing inspected bindings, cover materials and '
                         'source identification; '+'X'*120+f' EndChild{n:03d}')
            values=dict(item=description,quantity=f'{n+17} books',condition=f'ScorchedGroup{n:03d}')
            row=UI.with_source_edit(row,f'large#{i}',values)
            notes.append(f'entry {i+1}: description: {description}; quantity: {values["quantity"]}; condition: {values["condition"]}')
            tokens.append((token,f'EndChild{n:03d}',values['condition']))
        reopened=AI.rows_from_json(AI.dumps([row]))[0]
        self.assertEqual(reopened['source_rows'],original['source_rows'])
        self.assertEqual(reopened['count_evidence'],original['count_evidence'])
        self.assertEqual(reopened['quantity'],original['quantity'])
        h=FX.Harness(FX.fire_case(),'synthetic_large_children')
        h.prepare_narrative()
        report=h.generate({AI.ROWS_KEY:AI.dumps([reopened])})
        dx,pf=h.render(report)
        docx_bytes=Path(dx).read_bytes()
        with fitz.open(pf) as document:
            pages=len(document)
            pdf_text=' '.join(page.get_text() for page in document)
            for page in document:
                for block in page.get_text('dict')['blocks']:
                    for line in block.get('lines',[]):
                        for span in line['spans']:
                            self.assertGreaterEqual(span['bbox'][0],-1)
                            self.assertLessEqual(span['bbox'][2],page.rect.width+1)
        dtext=FX.docx_text(dx)
        for markers in tokens:
            for token in markers:
                self.assertEqual(dtext.count(token),1,'Duplicate/missing DOCX correction: '+token)
                self.assertEqual(pdf_text.count(token),1,'Duplicate/missing PDF correction: '+token)
        d=docx.Document(dx)
        tables=[t for t in d.tables if t.rows and 'Affected Item' in ' '.join(c.text for r in t.rows[:2] for c in r.cells)]
        self.assertEqual(len(tables),1)
        table=tables[0]
        self.assertEqual(len(table.rows),3)  # label, repeating column header, ONE consolidated row
        self.assertFalse(table.autofit)
        self.assertAlmostEqual(sum(c.width.cm for c in table.rows[1].cells),18.6,delta=.1)
        for r in table.rows:
            pr=r._tr.trPr
            self.assertTrue(pr is None or pr.find(qn('w:trHeight')) is None)
            self.assertTrue(pr is None or pr.find(qn('w:cantSplit')) is None)
        self.assertEqual(len([r for r in table.rows if r._tr.trPr is not None and r._tr.trPr.find(qn('w:tblHeader')) is not None]),2)
        # Compare with an explicit, ordinary manual row holding the same printable
        # corrections: page growth must depend on content, not hidden source count.
        control=dict(original)
        control.pop('source_rows')
        control['specification']=original['specification']+'\nSurveyor corrections (overall quantity unchanged): '+' | '.join(notes)
        control['condition']='Summary retained: Wet; see child corrections in particulars.'
        cdx,cpf=h.render(h.generate({AI.ROWS_KEY:AI.dumps([control])}))
        import io
        with zipfile.ZipFile(io.BytesIO(docx_bytes)) as before,zipfile.ZipFile(cdx) as after:
            self.assertEqual({p:before.read(p) for p in before.namelist()},
                             {p:after.read(p) for p in after.namelist()})
        with fitz.open(cpf) as document:
            self.assertEqual(len(document),pages,'Unexpected page expansion versus equivalent ordinary manual row')
        metrics=dict(large_inventory_children=1000,corrected_children=20,pdf_pages=pages,
             equivalent_manual_pages=pages,docx_members_identical=True,consolidated_data_rows=1,
             corrected_markers_each_print_once=True,source_and_verified_total_unchanged=True)
        import os
        if os.environ.get('AKG_VERIFY_WORD_LAYOUT')=='1':
            import win32com.client
            import win32process
            from types import SimpleNamespace
            from backend.ocr.page_workers import _WindowsJob
            word=None; job=None
            word_pages=[]
            try:
                # A separate, invisible Word instance; never reuse the user's application.
                word=win32com.client.DispatchEx('Word.Application')
                word.Visible=False
                word.DisplayAlerts=0
                for tag,data in [('corrections',docx_bytes),('manual',Path(cdx).read_bytes())]:
                    source=Path(TMP.name)/(tag+'.docx')
                    target=Path(TMP.name)/(tag+'-word.pdf')
                    source.write_bytes(data)
                    document=word.Documents.Open(str(source),ReadOnly=True,AddToRecentFiles=False)
                    try:
                        if job is None:
                            _,pid=win32process.GetWindowThreadProcessId(document.ActiveWindow.Hwnd)
                            job=_WindowsJob(SimpleNamespace(pid=pid))
                        document.Repaginate()
                        word_pages.append(document.ComputeStatistics(2))
                        document.ExportAsFixedFormat(str(target),17)
                    finally:
                        document.Close(False)
                    with fitz.open(target) as rendered:
                        self.assertEqual(len(rendered),word_pages[-1])
                        printed=' '.join(page.get_text() for page in rendered)
                        for markers in tokens:
                            for token in markers:self.assertEqual(printed.count(token),1)
                        for page in rendered:
                            for block in page.get_text('dict')['blocks']:
                                for line in block.get('lines',[]):
                                    for span in line['spans']:
                                        self.assertGreaterEqual(span['bbox'][0],-1)
                                        self.assertLessEqual(span['bbox'][2],page.rect.width+1)
                self.assertEqual(word_pages[0],word_pages[1])
                metrics['native_word_pages']=word_pages[0]
                metrics['native_word_manual_control_pages']=word_pages[1]
                metrics['native_word_no_overflow_or_duplicate_corrections']=True
            finally:
                try:
                    if word is not None:word.Quit(False)
                finally:
                    if job is not None:job.close()
        print(json.dumps(metrics),flush=True)
        self.assertEqual(FX.NET['calls'],0)

    def test_corrections_reach_canonical_text_and_single_table_row(self):
        row=source_row(); before=copy.deepcopy(row)
        edited=UI.with_source_edit(row,'synthetic#1',dict(item='Corrected reference',quantity='4 books',condition='Charred'))
        reopened=AI.rows_from_json(AI.dumps([edited]))
        text=AI.rows_to_text(reopened)
        table=AI.table(reopened)
        printed=' '.join(' '.join(r.get('cells',[])) for r in table['body'])
        for value in ('Corrected reference','4 books','Charred'):
            self.assertIn(value,text)
            self.assertIn(value,printed)
        self.assertIn('Summary retained',printed)
        self.assertIn('overall quantity unchanged',printed)
        self.assertEqual(len([r for r in table['body'] if 'cells' in r]),1)
        self.assertEqual(reopened[0]['quantity'],before['quantity'])
        self.assertEqual(reopened[0]['count_evidence'],before['count_evidence'])
        self.assertEqual(reopened[0]['source_rows'],before['source_rows'])
        self.assertEqual(row,before)
        self.assertEqual(AI.rows_from_json(AI.dumps(reopened)),reopened)

    def test_edit_save_reopen_regenerate_docx_pdf(self):
        case=FX.fire_case(); h=FX.Harness(case,'synthetic_child_output')
        h.prepare_narrative()
        row=source_row(); original=copy.deepcopy(row)
        with patch.object(DB,'_DB_PATH',str(Path(TMP.name)/'overrides.db')), \
             patch.object(DB,'get_overrides',REAL_GET), patch.object(OV,'get_overrides',REAL_GET):
            for title,qty,condition in [('Corrected reference','4 books','Charred'),
                                         ('Revised reference','5 books','Destroyed')]:
                row=UI.with_source_edit(row,'synthetic#1',dict(item=title,quantity=qty,condition=condition))
                saved=resolved(OV.save_overrides_endpoint(h.sid,OV.OverrideSaveRequest(
                    department='Fire',report_type='ILA',field_overrides={AI.ROWS_KEY:AI.dumps([row])})))
                self.assertTrue(saved['ok'])
                opened=resolved(OV.get_overrides_endpoint(h.sid,department='Fire',report_type='ILA'))
                fields=opened['overrides']['field_overrides']
                reloaded=AI.rows_from_json(fields[AI.ROWS_KEY])
                self.assertEqual(reloaded[0]['source_rows'],original['source_rows'])
                # No manual payload: regeneration must independently load the saved override.
                report=h.generate({})
                docx,pdf=h.render(report)
                for text in (FX.flat(FX.docx_text(docx)),FX.flat(FX.pdf_text(pdf))):
                    for value in (title,qty,condition,original['quantity'],'overall quantity unchanged'):
                        self.assertIn(value,text,'Rendered artifact omitted expected value: '+value)
                    if title=='Revised reference':self.assertNotIn('Corrected reference',text)
                self.assertEqual(AI.rows_from_json(report['raw_fields'][AI.ROWS_KEY])[0]['source_rows'],original['source_rows'])
        self.assertEqual(FX.NET['calls'],0)

    def test_builder_save_and_reopen_uses_override_endpoints(self):
        from streamlit.testing.v1 import AppTest
        h=FX.Harness(FX.fire_case(),'synthetic_child_builder')
        script='''
import json
from types import SimpleNamespace
import streamlit as st
from services import workspace as ws
from views.report import items as UI
from backend.api import overrides as OV
def resolve(coroutine):
    try: coroutine.send(None)
    except StopIteration as done: return done.value
    finally: coroutine.close()
    raise AssertionError('unexpected I/O')
ws.api_post=lambda path,json: resolve(OV.save_overrides_endpoint('synthetic_child_builder',OV.OverrideSaveRequest(**json)))
ws.api_get=lambda path: resolve(OV.get_overrides_endpoint('synthetic_child_builder',department='Fire',report_type='ILA'))
if 'rb_fields' not in st.session_state:
    st.session_state.update(session_id='synthetic_child_builder',rb_department='Fire',rb_report_type='ILA',
        rb_fields={'affected_items_rows':INITIAL},rb_custom_fields={},rb_custom_sections=[],
        rb_hidden_sections=[],rb_selected_photos=[],rb_header={})
ctx=SimpleNamespace(fields=st.session_state.rb_fields,edited={},gen=lambda s:0,bump_gen=lambda s:None)
UI.editor(ctx,'affected_items_rows','Affected items','items')
if st.button('Save corrections'): ws.save_overrides()
if st.button('Reopen saved'):
    st.session_state.rb_fields={}
    ws.load_overrides()
    st.rerun()
'''.replace('INITIAL',repr(AI.dumps([source_row()])))
        with patch.object(DB,'_DB_PATH',str(Path(TMP.name)/'builder.db')), \
             patch.object(DB,'get_overrides',REAL_GET), patch.object(OV,'get_overrides',REAL_GET):
            at=AppTest.from_string(script).run(timeout=40)
            self.assertFalse(at.exception)
            for field,value in [('item','Builder corrected title'),('quantity','4 books'),('condition','Charred')]:
                next(t for t in at.text_input if t.key==f'_ai_source_0_1_{field}_g0').set_value(value)
            at.run(timeout=40)
            next(b for b in at.button if b.label=='Save corrections').click().run(timeout=40)
            self.assertFalse(at.exception)
            persisted=DB.report_fields(REAL_GET(h.sid),'Fire','ILA')
            self.assertIn('Builder corrected title',persisted[AI.ROWS_KEY])
            next(b for b in at.button if b.label=='Reopen saved').click().run(timeout=40)
            self.assertFalse(at.exception)
            saved=AI.rows_from_json(at.session_state['rb_fields'][AI.ROWS_KEY])
            self.assertEqual(UI.source_view(saved[0])[1]['quantity'],'4 books')
            self.assertEqual(saved[0]['source_rows'],source_row()['source_rows'])
            self.assertTrue(any('Builder corrected title' in c.value and 'overall quantity unchanged' in c.value for c in at.caption))

    def test_clearing_reset_missing_identity_and_ordinary_rows(self):
        row=source_row()
        edited=UI.with_source_edit(row,'synthetic#0',{'condition':''})
        self.assertIn('(cleared)',AI.rows_to_text([edited]))
        reset=UI.with_source_edit(edited,'synthetic#0',{'condition':'Wet'})
        self.assertEqual(AI.table([reset]),AI.table([row]))
        stale=dict(row,source_row_edits={'missing':{'item':'Must not print'}})
        self.assertEqual(AI.table([stale]),AI.table([row]))
        ordinary={'item':'Manually edited turbine','quantity':'1 No.','condition':'Bent'}
        self.assertNotIn('Surveyor corrections',str(AI.table([ordinary])))
        # Positional fallback is the same identity used by the Builder for legacy rows.
        del row['source_rows'][0]['row_id']
        fallback=UI.with_source_edit(row,'source-position-0',{'item':'Legacy correction'})
        self.assertIn('Legacy correction',str(AI.table([fallback])))


if __name__ == '__main__':
    unittest.main(verbosity=2)
