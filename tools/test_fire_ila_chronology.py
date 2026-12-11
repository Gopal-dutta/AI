"""Fire ILA attendance identity, drafting, Builder and offline rendering regressions."""
if __name__ == '__main__':
    from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)
import copy,json,sys,tempfile,unittest
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[1]/'frontend')]
from tools import _report_quality_fixture as FX
TMP=tempfile.TemporaryDirectory(prefix='fire_chronology_');FX.offline(TMP.name)
from backend.api import report as R

def fixture(days=('02-09-2026','11-09-2026'),locations=None):
    locations=locations or ['Original plant']*len(days)
    visits=[];facts=[]
    from datetime import datetime
    for i,day in enumerate(days):
        name='inspection_%s.pdf'%i;d=datetime.strptime(day,'%d-%m-%Y')
        visits.append(dict(display=day,dates=[[d.year,d.month,d.day]],dates_text=[day],records=[name],location=locations[i],sources=['joint inspection report']))
        facts.append(dict(field='date_of_survey',event_type='SURVEY',status='RECORDED_IN_DOCUMENT',value=day,source=name))
    raw=dict(insured='Synthetic Test Limited',date_of_loss='01-09-2026',date_of_survey=days[0] if days else '',location_of_loss='Original plant',
        cause_of_loss_brief='Fire',fire_observations='The inspection records describe the damaged machine.',
        _survey_visits=json.dumps(visits),_event_facts=json.dumps(facts),
        _fire_evidence_package=json.dumps({'survey':{'our_observation_allowed':True,'records':[{'document':v['records'][0],'reliable':True} for v in visits]}}))
    return dict(department='Fire',report_type='ILA',sub_type='Fire',raw_fields=raw,field_provenance={'date_of_survey':{'source':'website_api'},'date_of_loss':{'source':'website_api'}})

class Chronology(unittest.TestCase):
    def model(self,r):return R.compose_fire_ila(r)
    def pre(self,r):return self.model(r)['values']['fire_preamble']
    def test_one_visit_preserves_initial(self):
        r=fixture(('02-09-2026',));self.assertFalse(R._fire_chronology_discrepancies(r['raw_fields'],r['field_provenance']))
        self.assertIn('02-09-2026',self.pre(r));self.assertNotIn('again on',self.pre(r))
    def test_two_supported_visits(self):
        r=fixture();self.assertIn('again on 11-09-2026',self.pre(r));self.assertNotIn('documentary chronology differs',self.pre(r))
    def test_three_and_duplicate_references_stay_ordered(self):
        r=fixture(('02-09-2026','11-09-2026','23-09-2026'));raw=r['raw_fields']
        raw['_event_facts']=json.dumps(json.loads(raw['_event_facts'])*2)
        p=self.pre(r);self.assertIn('again on 11-09-2026 and 23-09-2026',p);self.assertEqual(p.count('23-09-2026'),1)
    def test_different_locations_do_not_change_initial_location(self):
        r=fixture(locations=['Original plant','Unloading yard']);before=copy.deepcopy(r)
        self.assertIn('11-09-2026',self.pre(r));self.assertEqual(r,before)
        self.assertEqual(json.loads(r['raw_fields']['_survey_visits'])[1]['location'],'Unloading yard')
    def test_subsequent_jir_matches_source_and_date(self):
        r=fixture();self.assertFalse(R._fire_chronology_discrepancies(r['raw_fields'],r['field_provenance']))
        facts=json.loads(r['raw_fields']['_event_facts']);facts[1]['source']='unverified_copy.pdf';r['raw_fields']['_event_facts']=json.dumps(facts)
        self.assertIn('date_of_survey',R._fire_chronology_discrepancies(r['raw_fields'],r['field_provenance']))
    def test_conflicting_reading_of_initial_record_remains_reviewable(self):
        r=fixture();facts=json.loads(r['raw_fields']['_event_facts']);facts.append(dict(facts[0],value='04-09-2026'));r['raw_fields']['_event_facts']=json.dumps(facts)
        self.assertIn('date_of_survey',R._fire_chronology_discrepancies(r['raw_fields'],r['field_provenance']))
        self.assertIn('11-09-2026',self.pre(r));self.assertIn('requires surveyor confirmation',self.pre(r))
    def test_accident_intimation_and_appointment_are_not_attendance(self):
        r=fixture();facts=json.loads(r['raw_fields']['_event_facts'])
        facts += [dict(field=k,event_type=e,status='RECORDED_IN_DOCUMENT',value='17-09-2026',source='mail.pdf') for k,e in [('intimation_date','INTIMATION'),('date_of_appointment','APPOINTMENT'),('date_of_loss','INCIDENT')]]
        r['raw_fields']['_event_facts']=json.dumps(facts)
        self.assertNotIn('17-09-2026',self.pre(r));self.assertNotIn('date_of_survey',R._fire_chronology_discrepancies(r['raw_fields'],r['field_provenance']))
    def test_missing_dates_do_not_invent_attendance(self):
        r=fixture(());self.assertNotIn('again on',self.pre(r));self.assertNotIn('separately record attendance',self.pre(r))
    def test_api_only_visit_is_not_documentary_support(self):
        r=fixture();visits=json.loads(r['raw_fields']['_survey_visits']);visits[1]['records']=[];r['raw_fields']['_survey_visits']=json.dumps(visits)
        self.assertIn('date_of_survey',R._fire_chronology_discrepancies(r['raw_fields'],r['field_provenance']))
    def test_unconfirmed_initial_date_does_not_turn_one_jir_into_two_visits(self):
        r=fixture();visits=json.loads(r['raw_fields']['_survey_visits']);visits[0]['records']=[]
        r['raw_fields']['_survey_visits']=json.dumps(visits)
        self.assertIn('date_of_survey',R._fire_chronology_discrepancies(r['raw_fields'],r['field_provenance']))
        p=self.pre(r);self.assertIn('requires surveyor confirmation',p);self.assertIn('11-09-2026',p)
    def test_followup_unloading_joint_inspection_is_a_separate_recorded_event(self):
        r=fixture(locations=['Original plant','Unloading yard']);raw=r['raw_fields']
        visits=json.loads(raw['_survey_visits']);facts=json.loads(raw['_event_facts'])
        visits[1]['records']=['followup_unloading_joint_inspection.pdf'];facts[1]['source']=visits[1]['records'][0]
        raw['_survey_visits']=json.dumps(visits);raw['_event_facts']=json.dumps(facts)
        self.assertNotIn('date_of_survey',R._fire_chronology_discrepancies(raw,r['field_provenance']))
        self.assertIn('again on 11-09-2026',self.pre(r))
    def test_manual_preamble_is_exact_even_with_date_conflict(self):
        r=fixture();r['raw_fields']['fire_preamble']='Authorized manual preamble.';r['field_provenance']['fire_preamble']={'source':'manual'}
        self.assertEqual(self.pre(r),'Authorized manual preamble.')
    def test_api_first_builder_serialization_and_repeated_composition(self):
        r=fixture();before=copy.deepcopy(r);m=self.model(r);self.assertEqual(r,before)
        self.assertEqual(m,self.model(json.loads(json.dumps(r))))
        handed=R.fire_builder_fields(r['raw_fields'],r['field_provenance']);self.assertEqual(handed['date_of_survey'],'02-09-2026')
        self.assertIn('11-09-2026',handed['fire_preamble'])
        r['raw_fields']=json.loads(json.dumps(handed));self.assertIn('11-09-2026',self.pre(r))
    def test_docx_pdf_include_supported_visits(self):
        r=fixture();docx=R._render_docx(copy.deepcopy(r),'syn_chronology_render');pdf=R._render_pdf(copy.deepcopy(r),'syn_chronology_render')
        for text in (FX.docx_text(docx),FX.pdf_text(pdf)):
            self.assertIn('11-09-2026',text);self.assertIn('02-09-2026',text)

if __name__=='__main__':unittest.main()
