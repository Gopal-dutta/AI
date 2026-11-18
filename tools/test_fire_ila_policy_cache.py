"""Source-bound legacy Fire ILA schedule recovery, with no network/provider use."""
if __name__ == '__main__':
    from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'frontend')]
from tools import _report_quality_fixture as FX
TMP = tempfile.TemporaryDirectory(prefix='policy_cache_')
FX.offline(TMP.name)
from backend.rag.fire_ila_policy import recover_cached_schedule
from backend.api import report as R

TEXT = '''Policy No.
SYN-2026-1234
Period of Insurance
From 01-APR-26 To 31-MAR-27
Description
Sum Insured (Rs)
Fire and Allied Perils
1,00,000.00
Burglary
1,00,000.00
Fire - Effective date 08 May 2026 (Risk location as per attached annexure)
20,000.00
Burglary - Effective date 08 May 2026
20,000.00
Public Liability
5,000.00
'''


class CacheRecovery(unittest.TestCase):
    def setUp(self):
        import fitz
        self.path = Path(TMP.name) / 'policy.pdf'
        with fitz.open() as pdf:
            pdf.new_page().insert_text((30, 30), TEXT, fontsize=10)
            pdf.save(self.path)
        self.digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.source = dict(name='policy.pdf', path=str(self.path), sha256=self.digest)
        self.pp = dict(version='pp1', primary=dict(source_document='policy.pdf',
            policy_no='SYN-2026-1234', policy_period='01-04-2026 to 31-03-2027',
            total_si={'figure': '1,00,000'}), related=[])
        self.fields = dict(policy_particulars=json.dumps(self.pp), policy_no='API-IDENTITY',
                           date_of_loss='01-06-2026', fire_provision_amount='900',
                           fire_si_rows='[]')
        self.prov = {'policy_no': {'source': 'website_api'}, 'fire_si_rows': {'source': 'manual'}}
        self.repo = {'documents': {'policy.pdf': {'doc_type': 'POLICY', 'fields': {
            'policy_no': 'SYN-2026-1234', 'policy_period': '01-04-2026 to 31-03-2027'}}}}
        active = patch('backend.rag.ingestion.active_documents', return_value=[self.source])
        self.active = active.start(); self.addCleanup(active.stop)

    def run_recovery(self):
        recover_cached_schedule('synthetic', self.repo, self.fields, self.prov)
        return json.loads(self.fields.get('_fire_ila_policy_recovery', '{}'))

    def test_legacy_missing_schedule_recovers_only_same_source_missing_field(self):
        before = copy.deepcopy(self.fields); repo = copy.deepcopy(self.repo)
        audit = self.run_recovery()
        self.assertEqual(audit['status'], 'RECOVERED_DOCUMENTARY_ONLY')
        self.assertFalse(audit['cache_verified'])
        pp = json.loads(self.fields['policy_particulars'])
        self.assertEqual(len(pp['primary']['coverage_schedule']), 5)
        self.assertEqual(audit['sha256'], self.digest)
        for key in before.keys() - {'policy_particulars'}:
            self.assertEqual(before[key], self.fields[key])
        self.assertEqual(self.repo, repo)
        self.assertEqual(self.pp['primary']['total_si'], pp['primary']['total_si'])
        first = copy.deepcopy(self.fields); self.run_recovery()
        self.assertEqual(self.fields, first)

    def test_existing_schedule_even_empty_is_retained(self):
        self.pp['primary']['coverage_schedule'] = []
        self.fields['policy_particulars'] = json.dumps(self.pp)
        before = copy.deepcopy(self.fields)
        self.run_recovery(); self.assertEqual(self.fields, before)

    def test_manual_particulars_are_retained(self):
        self.prov['policy_particulars'] = {'source': 'manual'}
        before = copy.deepcopy(self.fields)
        self.run_recovery(); self.assertEqual(self.fields, before)

    def test_filename_does_not_override_different_policy_number(self):
        self.pp['primary']['policy_no'] = 'OTHER-123'
        self.fields['policy_particulars'] = json.dumps(self.pp)
        self.assertEqual(self.run_recovery()['status'], 'REQUIRES_REVIEW')
        self.assertNotIn('coverage_schedule', json.loads(self.fields['policy_particulars'])['primary'])

    def test_different_period_fails_closed(self):
        self.pp['primary']['policy_period'] = '01-04-2025 to 31-03-2026'
        self.fields['policy_particulars'] = json.dumps(self.pp)
        self.assertIn('period', self.run_recovery()['reason'])

    def test_matching_dates_elsewhere_do_not_verify_a_different_schedule_period(self):
        import fitz
        path = Path(TMP.name) / 'renewal.pdf'
        text = TEXT.replace('From 01-APR-26 To 31-MAR-27', 'From 01-APR-27 To 31-MAR-28')
        with fitz.open() as pdf:
            pdf.new_page().insert_text((30, 30), text + '\nPrevious dates: 01-APR-26 and 31-MAR-27', fontsize=10)
            pdf.save(path)
        self.source['path'] = str(path)
        self.assertIn('period', self.run_recovery()['reason'])

    def test_same_number_changed_content_digest_fails_closed(self):
        self.repo['documents']['policy.pdf']['file_sha256'] = 'old-version'
        self.assertIn('version differs', self.run_recovery()['reason'])

    def test_multiple_policy_versions_or_endorsements_need_review(self):
        self.repo['documents']['endorsement.pdf'] = copy.deepcopy(self.repo['documents']['policy.pdf'])
        self.active.return_value = [self.source, dict(self.source, name='endorsement.pdf')]
        self.assertIn('endorsements', self.run_recovery()['reason'])

    def test_inactive_or_missing_source_is_not_borrowed(self):
        self.active.return_value = []
        self.assertIn('not an active PDF', self.run_recovery()['reason'])

    def test_policy_number_in_appointment_email_does_not_make_a_second_contract(self):
        import fitz
        mail = Path(TMP.name) / 'appointment.pdf'
        with fitz.open() as pdf:
            pdf.new_page().insert_text((30, 30),
                'From: claims@example.test\nSent: 1 June 2026\nTo: surveyor@example.test\n'
                'Subject: Survey appointment\nPlease conduct a survey. Policy No. SYN-2026-1234', fontsize=10)
            pdf.save(mail)
        self.repo['documents']['appointment.pdf'] = copy.deepcopy(self.repo['documents']['policy.pdf'])
        self.active.return_value = [self.source, dict(name='appointment.pdf', path=str(mail), sha256='mail')]
        self.assertEqual(self.run_recovery()['status'], 'RECOVERED_DOCUMENTARY_ONLY')

    def test_blank_native_text_keeps_review_instead_of_triggering_ocr(self):
        import fitz
        blank = Path(TMP.name) / 'blank.pdf'
        with fitz.open() as pdf:
            pdf.new_page(); pdf.save(blank)
        self.source['path'] = str(blank)
        self.assertEqual(self.run_recovery()['status'], 'REQUIRES_REVIEW')
        self.assertEqual(FX.NET['calls'], 0)

    def test_native_parse_failure_has_no_paid_fallback(self):
        with patch('fitz.open', side_effect=RuntimeError('invalid PDF')):
            self.assertIn('failed (RuntimeError)', self.run_recovery()['reason'])
        self.assertEqual(FX.NET['calls'], 0)

    def test_section_and_effective_date_selection_and_location_review(self):
        self.run_recovery()
        from backend.rag.policy_particulars import fire_schedule_summary
        primary = json.loads(self.fields['policy_particulars'])['primary']
        for date, expected in [('01-06-2026', 120000), ('01-05-2026', 100000)]:
            summary = fire_schedule_summary(primary, date)
            self.assertEqual(summary['total'], expected)
            self.assertTrue(summary['requires_review'])
            self.assertTrue(summary['location_reference'])
            self.assertTrue(all(r['coverage'] == 'Fire' for r in summary['rows']))

    def test_existing_manual_rows_and_total_remain_authoritative_in_composer(self):
        self.run_recovery()
        self.fields.update(fire_total_sum_insured='Rs. 42,000')
        self.prov['fire_total_sum_insured'] = {'source': 'manual'}
        model = R.compose_fire_ila({'raw_fields': self.fields, 'field_provenance': self.prov})
        self.assertEqual(model['values']['fire_total_sum_insured'], 'Rs. 42,000')

    def test_read_guard_recovers_only_fire_ila(self):
        with patch('backend.rag.doc_repo.load_repo', return_value=self.repo):
            R._guard_report_narrative('synthetic', self.fields, self.prov, 'ILA', 'Fire')
        self.assertIn('coverage_schedule', json.loads(self.fields['policy_particulars'])['primary'])
        for department, report_type in [('Fire', 'FSR'), ('Marine', 'ILA'), ('Engineering', 'ILA')]:
            fields = {'policy_particulars': json.dumps(self.pp)}
            with patch('backend.rag.doc_repo.load_repo', return_value=self.repo):
                R._guard_report_narrative('synthetic', fields, {}, report_type, department)
            self.assertNotIn('coverage_schedule', json.loads(fields['policy_particulars'])['primary'])

    def test_standard_stale_prefetch_eviction_recovers_without_revalidating_old_cache(self):
        from backend.rag.derived_version import drop_stale
        fields = dict(self.fields, policy_no='SYN-2026-1234', _derived_version='old-version')
        fields, _ = drop_stale(fields)
        self.assertNotIn('policy_particulars', fields)
        with patch('backend.rag.doc_repo.load_repo', return_value=self.repo):
            R._guard_report_narrative('synthetic', fields, {}, 'ILA', 'Fire')
        self.assertEqual(len(json.loads(fields['policy_particulars'])['primary']['coverage_schedule']), 5)
        self.assertEqual(fields['_derived_version'], 'old-version')
        self.assertFalse(json.loads(fields['_fire_ila_policy_recovery'])['cache_verified'])


if __name__ == '__main__':
    unittest.main()
