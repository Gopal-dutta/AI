"""Focused evidence/wording regressions; synthetic inputs, real Fire composer."""
if __name__ == '__main__':
    from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'frontend')]
from tools import _report_quality_fixture as FX
TMP=tempfile.TemporaryDirectory(prefix='fire_ila_quality_')
FX.offline(TMP.name)
from backend.api import report as R

def report():
    return dict(department='Fire',report_type='ILA',sub_type='Standard',
        raw_fields=dict(insured='Synthetic Solar Limited',date_of_loss='24-05-2026',
            date_of_survey='15-10-2026',location_of_loss='Synthetic premises',
            cause_of_loss_brief='Storm',documents_requested='Policy copy',
            about_the_insured='The insured supplies solar panels attached as (Annexure: Inspection.pdf).',
            fire_circumstances='Storm winds were reported at the premises.',
            fire_nature_extent='Eight solar panels were reported broken.',
            fire_observations='The inspection transcription is unreliable, so this condition cannot be presented as our verified physical observation.',
            _fire_evidence_package=json.dumps({'survey':{'our_observation_allowed':False,'records':[]},'inventory':[]}),
            _event_facts=json.dumps([{'field':'date_of_survey','event_type':'SURVEY','status':'RECORDED_IN_DOCUMENT',
                'value':'22-10-2026','source':'Meeting.pdf','pages':'1'}])),
        field_provenance={'date_of_loss':{'source':'website_api'},'date_of_survey':{'source':'website_api'}})

class FireILAQuality(unittest.TestCase):
    def test_validation_failure_is_not_a_clean_quality_result(self):
        r=report()
        with patch('backend.rag.fire_evidence.check',side_effect=ValueError('invalid retained evidence')):
            m=R.compose_fire_ila(r)
        self.assertIn('FIRE_ILA_VALIDATION_INCOMPLETE',m['values']['_narrative_consistency'])
        with self.assertRaises(R.HTTPException) as error:
            R._release_review(dict(fire_ila=m,raw_fields=r['raw_fields']),r['raw_fields'],'',[],[],finalize=True)
        self.assertEqual(error.exception.status_code,409)
        self.assertEqual(error.exception.detail['code'],'FIRE_ILA_VALIDATION_INCOMPLETE')

    def test_unverified_inspection_is_not_reintroduced_by_boilerplate(self):
        m=R.compose_fire_ila(report())
        self.assertNotIn('Based on our inspection',m['values']['fire_preamble'])
        self.assertNotIn('physical inspection',m['values']['fire_provision_text'])

    def test_no_jir_is_not_evidence_of_mutual_confirmation_or_attendance(self):
        r=report();r['raw_fields']['_event_facts']='[]'
        pre=R.compose_fire_ila(r)['values']['fire_preamble']
        self.assertNotIn('mutual confirmation',pre)
        self.assertNotIn('in the presence of the insured',pre)

    def test_missing_lor_date_does_not_assert_email_was_sent(self):
        m=R.compose_fire_ila(report());text=m['values']['fire_status']
        self.assertNotIn('We have shared',text)
        self.assertNotIn('yet to be submitted',text)
        self.assertIn('LOR_STATUS_UNVERIFIED',m['values']['_narrative_consistency'])

    def test_legacy_missing_evidence_is_not_a_final_quality_pass(self):
        r=report();r['raw_fields'].pop('_fire_evidence_package')
        self.assertIn('SURVEY_EVIDENCE_NOT_ESTABLISHED',R.compose_fire_ila(r)['values']['_narrative_consistency'])

    def test_automatic_prose_does_not_invent_annexure(self):
        m=R.compose_fire_ila(report())
        about=next(s for s in m['sections'] if s['key']=='about')
        self.assertNotIn('Annexure:',str(about))
        self.assertIn('supplies solar panels',str(about))

    def test_internal_transcription_language_stays_out_of_client_prose(self):
        text=R.compose_fire_ila(report())['values']['fire_observations_final']
        self.assertNotIn('transcription',text)
        self.assertIn('verif',text.lower())

    def test_chronology_discrepancy_is_a_release_finding(self):
        m=R.compose_fire_ila(report())
        findings=json.loads(m['values']['_narrative_consistency'])
        self.assertTrue(any(f['code']=='API_DOCUMENT_DATE_DISCREPANCY' for f in findings))

    def test_manual_prose_survives_and_raw_state_is_immutable(self):
        r=report()
        for k in ('fire_preamble','fire_provision_text','fire_status','about_the_insured','fire_observations_final'):
            r['raw_fields'][k]='Surveyor text with (Annexure: Verified.pdf).'
            r['field_provenance'][k]={'source':'manual'}
        before=copy.deepcopy(r);m=R.compose_fire_ila(r)
        for k in ('fire_preamble','fire_provision_text','fire_status','fire_observations_final'):
            self.assertEqual(m['values'][k].removeprefix('• '),r['raw_fields'][k])
        self.assertEqual(before,r)

    def test_duplicate_inventory_is_flagged_without_discarding_manual_rows(self):
        r=report();row={'item':'Solar panel','quantity':'8','condition':'Reported broken'}
        r['raw_fields']['affected_items_rows']=json.dumps([row,row])
        r['field_provenance']['affected_items_rows']={'source':'manual'}
        m=R.compose_fire_ila(r)
        self.assertTrue(any(f['code']=='DUPLICATE_AFFECTED_ITEM_REVIEW' for f in json.loads(m['values']['_narrative_consistency'])))
        self.assertEqual(len(json.loads(r['raw_fields']['affected_items_rows'])),2)

if __name__=='__main__':
    try:unittest.main()
    finally:TMP.cleanup()
