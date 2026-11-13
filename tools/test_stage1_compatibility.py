"""Stage 1 gates: temporary persistence, controlled providers, no paid calls."""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

from pathlib import Path
import copy
import io
import json
import multiprocessing
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'frontend')]
from tools import _report_quality_fixture as FX
TMP = tempfile.TemporaryDirectory(prefix='stage1_')
FX.offline(TMP.name)
from backend.api import report as R
from backend.ocr import engine as E, page_workers as PW, sarvam_ocr as SO
from backend.rag import affected_items as AI
from views.report import items as UI
import fitz
from PIL import Image, ImageDraw
from tools._stage1_worker_fixture import reusable, child_then_exit, controlled_ocr, child_then_hang


class Workers(unittest.TestCase):
    def test_bounded_reuse_and_case_context(self):
        results = list(PW.run_pages([(i, (i, .01, '')) for i in range(15)], 3, 20,
                       case='case-A', target=reusable, reusable=True))
        self.assertLessEqual(len({r[1].split(':')[0] for r in results}), 3)
        self.assertEqual(len(results), 15)
        self.assertTrue(any(int(r[1].split(':')[1]) > 1 for r in results))
        self.assertTrue(all(r[1].endswith(':case-A') for r in results))

    def test_timeout_crash_protocol_replacement(self):
        for action in ('crash', 'bad', 'hang'):
            with self.subTest(action=action):
                tasks = [(0, (0, 0, '')), (1, (1, 30 if action == 'hang' else 0, action)), (2, (2, 0, ''))]
                results = list(PW.run_pages(tasks, 1, 10, target=reusable, reusable=True))
                self.assertEqual(results[1][2], 'timeout' if action == 'hang' else 'failed')
                self.assertEqual(results[2][2], 'controlled')
                self.assertNotEqual(results[0][1].split(':')[0], results[2][1].split(':')[0])

    def test_early_close_and_task_iterator_error(self):
        before = {p.pid for p in multiprocessing.active_children()}
        pages = PW.run_pages([(i, (i, 0, '')) for i in range(6)], 2, 20, target=reusable, reusable=True)
        next(pages); pages.close()
        def tasks():
            yield 0, (0, 0, '')
            raise RuntimeError('source raster failure')
        with self.assertRaisesRegex(RuntimeError, 'source raster failure'):
            list(PW.run_pages(tasks(), 1, 20, target=reusable, reusable=True))
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows job tree')
    def test_descendant_after_parent_exit(self):
        import psutil
        for _ in range(4):
            result = list(PW.run_pages([(0, ())], 1, 20, target=child_then_exit))
            self.assertEqual(result[0][2], 'child_created')
            # Windows may retain a terminated PID while a handle is closing.
            # Verify exit, not PID disappearance (the original test checks 259).
            try:
                psutil.Process(int(result[0][1])).wait(timeout=2)
            except psutil.NoSuchProcess:
                pass

    def test_production_protocol_retains_initialized_state(self):
        tasks = [(i, ('unused', i, None, 7, 'synthetic')) for i in range(7)]
        results = list(PW.run_pages(tasks, 1, 60, case='one-case', target=controlled_ocr, reusable=True))
        self.assertEqual(len({r[1].split(':')[0] for r in results}), 1)
        self.assertTrue(results[-1][1].endswith(':7:one-case'))

    def test_model_state_across_raster_batches_and_cleanup(self):
        with PW.PagePool() as pool:
            first = list(PW.run_pages([(i, (i, 0, '')) for i in range(3)], 2, 20,
                         target=reusable, reusable=True, pool=pool))
            second = list(PW.run_pages([(i, (i, 0, '')) for i in range(3, 8)], 2, 20,
                          target=reusable, reusable=True, pool=pool))
            self.assertLessEqual(len({r[1].split(':')[0] for r in first + second}), 2)
        self.assertEqual(pool.idle, [])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows timeout descendants')
    def test_timeout_terminates_hung_worker_and_native_descendant(self):
        import psutil
        path = Path(TMP.name)/'hung_native_child.pid'
        result = list(PW.run_pages([(0, (str(path),))], 1, 10, target=child_then_hang))
        self.assertEqual(result, [(0, '', 'timeout')])
        self.assertTrue(path.exists(), 'fixture must launch a descendant before its deadline')
        try:
            psutil.Process(int(path.read_text())).wait(timeout=2)
        except psutil.NoSuchProcess:
            pass


class Blanks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=TMP.name)
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def pdf(self, kind):
        path = self.folder/(kind+'.pdf')
        with fitz.open() as doc:
            p = doc.new_page(width=300, height=400)
            if kind in ('white_scan', 'gray', 'faint', 'scan'):
                image = Image.new('RGB', (300, 400), '#808080' if kind == 'gray' else 'white')
                if kind == 'faint': image.putpixel((50, 50), (254, 254, 254))
                if kind == 'scan': ImageDraw.Draw(image).text((20, 40), 'Damaged stock', fill='black')
                stream = io.BytesIO(); image.save(stream, format='PNG')
                p.insert_image(p.rect, stream=stream.getvalue())
            if kind == 'native': p.insert_textbox(fitz.Rect(20, 20, 280, 380), 'The survey records damaged insured stock. '*12)
            if kind == 'annotation': p.add_text_annot((30, 30), 'Source note')
            if kind == 'drawing': p.draw_line((20, 20), (22, 22), color=(.99, .99, .99))
            if kind == 'inline':
                xref = doc.get_new_xref(); doc.update_object(xref, '<<>>')
                doc.update_stream(xref, b'q 0.00001 0 0 0.00001 10 10 cm BI /W 1 /H 1 /CS /RGB /BPC 8 /F /AHx ID FEFEFE> EI Q')
                p.set_contents(xref)
            doc.save(path)
        return path

    def test_source_proof(self):
        for kind in ('blank', 'white_scan', 'gray', 'faint', 'scan', 'native', 'annotation', 'drawing', 'inline'):
            with self.subTest(kind=kind):
                self.assertEqual(E._blank_source_page(str(self.pdf(kind)), 0), kind in ('blank', 'white_scan'))

    def test_cache_retry_and_call_count(self):
        def inline(tasks, workers, timeout, case='', **kw):
            for _, args in tasks: yield E._process_page(*args)
        with patch.dict(os.environ, LLM_MODE='cloud', OCR_CLOUD_PROVIDER='sarvam', OCR_CACHE_DIR=str(self.folder/'cache')), \
             patch.object(E, 'CV2_OK', False), patch.object(E, 'PDF2IMAGE_OK', False), \
             patch.object(SO, 'sarvam_prepass', return_value={}), patch.object(PW, 'run_pages', side_effect=inline):
            for kind in ('blank', 'white_scan', 'native', 'scan', 'gray'):
                path = self.pdf(kind)
                with patch.object(SO, 'cloud_ocr_image', return_value='The page records damaged stock.' if kind == 'scan' else '') as call:
                    first = E.extract_pdf_text(str(path)); second = E.extract_pdf_text(str(path))
                    self.assertEqual(second['cached'], kind != 'gray')
                    self.assertEqual(call.call_count, 2 if kind == 'gray' else 1 if kind == 'scan' else 0)
                    self.assertEqual(bool(first['page_failures']), kind == 'gray')
                if kind == 'gray':
                    with patch.object(SO, 'cloud_ocr_image', return_value='Recovered source transcription.') as call:
                        recovered = E.extract_pdf_text(str(path)); cached = E.extract_pdf_text(str(path))
                        self.assertFalse(recovered['partial']); self.assertTrue(cached['cached'])
                        self.assertEqual(call.call_count, 1)
            path = self.pdf('blank_change')
            self.assertEqual(E.extract_pdf_text(str(path))['pages'][0]['method'], 'blank_verified')
            with fitz.open(path) as doc:
                doc[0].insert_text((30, 30), 'A new source reading. '*6)
                doc.saveIncr()
            with patch.object(SO, 'cloud_ocr_image', return_value='A changed source page reading.'):
                self.assertFalse(E.extract_pdf_text(str(path))['cached'])

    def test_empty_prepass_preserves_verified_blank(self):
        path = self.folder/'mixed.pdf'
        with fitz.open() as doc:
            doc.new_page(); doc.new_page().draw_line((30, 30), (50, 50)); doc.save(path)
        with patch.dict(os.environ, LLM_MODE='cloud', OCR_CLOUD_PROVIDER='sarvam', OCR_CACHE_DIR=str(self.folder/'cache')), \
             patch.object(SO, 'sarvam_prepass', return_value={0: '', 1: ''}):
            result = E.extract_pdf_text(str(path))
        self.assertEqual(result['pages'][0]['method'], 'blank_verified')
        self.assertEqual([f['page'] for f in result['page_failures']], [2])

    def test_real_prepass_excludes_blank_on_failure_and_retry(self):
        # FX deliberately poisons provider entry points. Load the real prepass
        # under a test-only module name and replace only its transport below.
        import importlib.util
        spec = importlib.util.spec_from_file_location('stage1_actual_prepass', SO.__file__)
        actual = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(actual)
        gray = self.pdf('gray')
        path = self.folder/'blank_and_scan.pdf'
        with fitz.open() as doc, fitz.open(gray) as scan:
            doc.new_page(width=300, height=400)
            doc.insert_pdf(scan)
            doc.save(path)
        submissions = []
        def controlled(mini, **kwargs):
            with fitz.open(mini) as doc:
                submissions.append(len(doc))
                self.assertEqual(len(doc), 1, 'verified blank must not reach the provider')
                self.assertTrue(doc[0].get_images(), 'the actual failed scan must be retried')
            return [''] if len(submissions) == 1 else ['Recovered scanned source text.']
        with patch.dict(os.environ, LLM_MODE='cloud', OCR_CLOUD_PROVIDER='sarvam', OCR_CACHE_DIR=str(self.folder/'cache')), \
             patch.object(SO, 'sarvam_prepass', actual.sarvam_prepass), \
             patch.object(actual, '_api_key', return_value='synthetic'), \
             patch.object(actual, 'sarvam_ocr_pdf', side_effect=controlled), \
             patch.object(SO.SR, 'enabled', return_value=False):
            first = E.extract_pdf_text(str(path))
            self.assertTrue(first['partial'])
            self.assertEqual([f['page'] for f in first['page_failures']], [2])
            second = E.extract_pdf_text(str(path))
            third = E.extract_pdf_text(str(path))
        self.assertFalse(second['partial'])
        self.assertTrue(third['cached'])
        self.assertEqual(submissions, [1, 1])

    def test_reused_canonical_route_matches_direct_routing_without_reinspection(self):
        from backend.ocr import native_pdf as N
        for kind in ('native', 'scan'):
            path = self.pdf(kind)
            route = N.inspect_pdf_routing(str(path))['pages'][0]
            with patch.dict(os.environ, LLM_MODE='cloud', OCR_CLOUD_PROVIDER='sarvam'), \
                 patch.object(E, 'CV2_OK', False), \
                 patch.object(SO, 'cloud_ocr_image', return_value='Source-supported scanned transcription.'):
                with fitz.open(path) as doc:
                    pix = doc[0].get_pixmap(dpi=100)
                    image = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
                direct = E._process_page(str(path), 0, image, 1, 'route-case')
                with patch.object(N, 'inspect_pdf_routing', side_effect=AssertionError('duplicate full-PDF inspection')):
                    reused = E._process_page(str(path), 0, image, 1, 'route-case', route)
            self.assertEqual(reused, direct)


class Historical(unittest.TestCase):
    def core(self):
        return dict({k: 'The surveyor recorded wet stock at the premises.' for k in
            ('fire_circumstances', 'fire_nature_extent', 'fire_observations', 'fire_pp_cause')},
            **{R.NARRATIVE_ASSET_KEY: R.narrative_marker('ILA', 'Fire'), 'source_revision': 'same'})

    def test_legacy_reuse_manual_edits_and_source_revision(self):
        core = self.core(); keys = R._FIRE_ILA_NARRATIVE_KEYS
        path = Path(R._narrative_asset_path('stage1_legacy', 'ILA')); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(core)); before = path.read_bytes()
        req = R.ReportRequest(session_id='stage1_legacy', department='Fire', report_type='ILA', sub_type='Fire')
        fields = {'source_revision': 'same', 'fire_observations': 'The surveyor entered a manual observation.'}
        with patch.object(R, '_gen_report_narrative') as call:
            R._resolve_narrative_locked(req, fields, {'fire_observations': {'source': 'manual'}}, {}, 'ILA', False, keys, False)
            call.assert_not_called()
        self.assertIn('manual observation', fields['fire_observations'])
        self.assertIn('LEGACY_NARRATIVE_METADATA_GAP', fields['_coverage_notes'])
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(R._saved_narrative('stage1_legacy', 'ILA', keys, department='Fire', source_revision='changed'))

    def test_incomplete_failure_and_new_contract_stay_strict(self):
        core = self.core(); keys = R._FIRE_ILA_NARRATIVE_KEYS
        for value in ('', 'To be filled by user', 'The damage includes the', 'Damage including'):
            self.assertFalse(R._finished(dict(core, fire_observations=value), keys))
        self.assertTrue(R._finished(core, keys))
        self.assertFalse(R._finished(dict(core, _narrative_completion_contract='fire_core_semantic_v1'), keys))
        self.assertFalse(R._finished(dict(core, fire_semantic='malformed'), keys))
        path = Path(R._narrative_asset_path('stage1_failed', 'ILA')); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(core, **{R.GENERATION_FAILED_KEY: {'sections': ['fire_semantic']}})))
        self.assertFalse(R._saved_narrative('stage1_failed', 'ILA', keys, department='Fire'))

    def test_new_generation_without_semantic_cannot_complete(self):
        core = self.core(); core.pop(R.NARRATIVE_ASSET_KEY)
        req = R.ReportRequest(session_id='stage1_new', department='Fire', report_type='ILA', sub_type='Fire')
        fields = {'source_revision': 'same'}
        with patch.object(R, '_saved_narrative', return_value={}), patch.object(R, 'narrative_state', return_value=(None, None, {})), \
             patch.object(R, '_gen_report_narrative', return_value={'fields': core, 'failed': []}):
            failed = R._resolve_narrative_locked(req, fields, {}, {}, 'ILA', False, R._FIRE_ILA_NARRATIVE_KEYS, False)
        self.assertIn('fire_semantic', failed)
        self.assertFalse(fields.get(R.NARRATIVE_ASSET_KEY))

    def test_failed_regeneration_keeps_completed_legacy_asset(self):
        core = self.core(); keys = R._FIRE_ILA_NARRATIVE_KEYS
        path = Path(R._narrative_asset_path('stage1_legacy_retry', 'ILA'))
        path.parent.mkdir(parents=True, exist_ok=True); path.write_text(json.dumps(core))
        R._record_generation_failure('stage1_legacy_retry', 'ILA', core, ['fire_semantic'],
                                     {'fire_semantic': 'TIMEOUT'})
        record = json.loads(path.read_text())
        self.assertTrue(record[R.GENERATION_FAILED_KEY]['retained_completed_asset'])
        saved = R._saved_narrative('stage1_legacy_retry', 'ILA', keys, department='Fire', source_revision='same')
        self.assertEqual(saved[R.NARRATIVE_ASSET_KEY], core[R.NARRATIVE_ASSET_KEY])
        self.assertEqual(saved['fire_observations'], core['fire_observations'])
        self.assertIsNotNone(R._generation_failure('stage1_legacy_retry', 'ILA'))


    def test_fire_fsr_retains_committed_semantic_gate(self):
        keys = R._narrative_keys('FSR', 'Fire')
        values = {key: 'The surveyor recorded the supported cause and damage.' for key in keys}
        values[R.NARRATIVE_ASSET_KEY] = R.narrative_marker('FSR', 'Fire')
        values['fire_semantic'] = ''
        self.assertFalse(R._finished(values, keys))
        values['fire_semantic'] = '{}'
        self.assertTrue(R._finished(values, keys))

    def test_fire_fsr_asset_has_no_fire_ila_contract(self):
        keys = R._narrative_keys('FSR', 'Fire')
        values = {key: 'The surveyor recorded the supported cause and damage.' for key in keys}
        values['fire_semantic'] = '{}'
        values[R.NARRATIVE_ASSET_KEY] = R.narrative_marker('FSR', 'Fire')
        R._write_narrative_asset('stage1_fsr_scope', 'FSR', values, keys)
        saved = json.loads(Path(R._narrative_asset_path('stage1_fsr_scope', 'FSR')).read_text())
        self.assertNotIn('_narrative_completion_contract', saved)


class ApprovedBajajCause(unittest.TestCase):
    def test_approved_event_source_precedence_and_other_cases(self):
        from backend.rag import fire_fsr as F
        self.assertEqual(F.cause_of_loss_text({'_fire_documented_cause': 'Flood due to Cyclone Arnab.'}),
                         'Flood caused due to Cyclone Arnab')
        self.assertEqual(F.cause_of_loss_text({'_fire_documented_cause': 'Electrical fire',
                         'cause_of_loss_brief': 'Flood due to Cyclone Arnab.'}), 'Electrical fire')
        for cause in ('Storm and flood', 'Fire', 'Flood due to Cyclone Fani.',
                      'Flood due to Cyclone Arnab / Cyclone Fani', 'Flood not due to Cyclone Arnab'):
            self.assertEqual(F.cause_of_loss_text({'cause_of_loss_brief': cause}), cause)
        self.assertEqual(F.cause_of_loss_text({}), '')
        model = F.compose({'raw_fields': {'cause_of_loss_brief': 'Flood due to Cyclone Arnab.',
                                         'bfsr_cause': 'Surveyor-entered cause'}, 'field_provenance': {}})
        self.assertEqual(model['values']['cause'], 'Surveyor-entered cause')

    def test_exact_approved_cause_in_both_artifacts(self):
        from backend.rag import fire_fsr as F
        rep = {'department': 'Fire', 'report_type': 'FSR', 'sub_type': 'Bajaj General',
               'raw_fields': {'ref_no': 'SYN/STAGE1/ARNAB', 'cause_of_loss_brief': 'Flood due to Cyclone Arnab.'},
               'field_provenance': {}, 'issue_date': '12-11-2026', 'generated_at': '12-11-2026'}
        for path in (R._render_docx(copy.deepcopy(rep), 'stage1_arnab'),
                     R._render_pdf(copy.deepcopy(rep), 'stage1_arnab')):
            text = FX.docx_text(path) if str(path).endswith('.docx') else FX.pdf_text(path)
            self.assertIn('Flood caused due to Cyclone Arnab', FX.flat(text))
        self.assertEqual(FX.NET['calls'], 0)


    def test_unrelated_cause_prose_remains_unchanged(self):
        from backend.rag import fire_fsr as F
        raw = {"cause_of_loss_brief": "Electrical fire", "fire_pp_cause": "Source-verified electrical fire cause."}
        self.assertEqual(F.compose({"raw_fields": raw, "field_provenance": {}})["values"]["cause"],
                         raw["fire_pp_cause"])

    def test_existing_manual_cause_wins_over_named_event(self):
        from backend.rag import fire_fsr as F
        raw = {"cause_of_loss_brief": "Flood due to Cyclone Arnab.", "fire_pp_cause": "Surveyor verified cause."}
        self.assertEqual(F.compose({"raw_fields": raw,
            "field_provenance": {"fire_pp_cause": {"source": "manual"}}})["values"]["cause"],
                         raw["fire_pp_cause"])


class Inventory(unittest.TestCase):
    def row(self):
        return {'item': 'Book stock', 'quantity': '12 books', 'source_rows': [
            {'row_id': f'inventory#{i}', 'item': f'Title {i}', 'quantity': '3 books', 'condition': 'Wet',
             'source_document': 'inventory.pdf', 'source_page': 2, 'verification_status': 'NOT_PHYSICALLY_VERIFIED'} for i in range(4)]}

    def test_roundtrip_original_evidence_and_no_double_count(self):
        row = self.row(); original = copy.deepcopy(row)
        edited = UI.with_source_edit(row, 'inventory#1', {'item': 'Corrected title', 'quantity': '4 books',
                      'verification_status': 'SURVEYOR_REVIEWED'})
        edited = UI.with_edit([edited], 0, {'condition': 'Summary manually edited'})[0]
        reloaded = AI.rows_from_json(AI.dumps([edited]))
        self.assertEqual(row, original)
        self.assertEqual(reloaded[0]['source_rows'], row['source_rows'])
        self.assertEqual(UI.source_view(reloaded[0])[1]['item'], 'Corrected title')
        self.assertEqual(UI.source_view(reloaded[0])[1]['source_document'], 'inventory.pdf')
        self.assertEqual(len(reloaded), 1)
        self.assertEqual(len([r for r in AI.table(reloaded)['body'] if 'cells' in r]), 1)
        self.assertEqual(reloaded[0]['quantity'], '12 books')
        self.assertEqual(UI.with_source_edit(row, 'missing', {'item': 'x'}), row)

    def test_reset_and_other_rows(self):
        row = self.row()
        edited = UI.with_source_edit(row, 'inventory#0', {'item': 'Edited'})
        self.assertEqual(UI.with_source_edit(edited, 'inventory#0', {'item': 'Title 0'}), row)
        self.assertEqual(UI.source_view({'item': 'Turbine'}), [])
        self.assertEqual(UI.without([row], 0), [])

    def test_actual_editor_exposes_and_persists_children(self):
        from streamlit.testing.v1 import AppTest
        script = '''
from types import SimpleNamespace
import streamlit as st
from views.report import items as UI
if 'rb_fields' not in st.session_state:
    st.session_state.rb_fields={'affected_items_rows':INITIAL}
ctx=SimpleNamespace(fields=st.session_state.rb_fields,edited={},gen=lambda s:0,bump_gen=lambda s:None)
UI.editor(ctx,'affected_items_rows','Affected items','items')
'''.replace('INITIAL', repr(json.dumps([self.row()])))
        at = AppTest.from_string(script).run(timeout=40)
        self.assertFalse(at.exception)
        self.assertEqual(len(at.expander), 1)
        next(t for t in at.text_input if t.key == '_ai_source_0_1_item_g0').set_value('Surveyor corrected title').run()
        self.assertFalse(at.exception)
        saved = json.loads(at.session_state['rb_fields']['affected_items_rows'])
        self.assertEqual(UI.source_view(saved[0])[1]['item'], 'Surveyor corrected title')
        self.assertEqual(saved[0]['source_rows'], self.row()['source_rows'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
