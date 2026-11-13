"""Independent continuation regressions: uncertainty must not become a fact.

Synthetic only. Run through tools/run_validation.py.
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tools'), str(ROOT / 'frontend')]
import _report_quality_fixture as FX
FX.offline(tempfile.mkdtemp(prefix='global_review_'))
from backend.rag import evidence_reconcile as ER, fact_audit as FA

checks, failures = 0, []


def check(condition, message):
    global checks
    checks += 1
    print(('PASS ' if condition else 'FAIL ') + message)
    if not condition:
        failures.append(message)


# A native claim summary does not invalidate a scanned contemporaneous record.
for rows in (
    [{'date': '02-09-2026', 'digital': True},
     {'date': '08-09-2026', 'weak_ocr': True, 'weak': True}],
    [{'date': '02-09-2026', 'independent': 3, 'weak_ocr': True},
     {'date': '08-09-2026', 'independent': 1, 'weak_ocr': True, 'weak': True}],
):
    result = ER.event_conflicts({'ARRIVAL': rows})['ARRIVAL']
    check(result['status'] == 'DISPUTED' and not result['value'],
          'transport medium and corroboration counts cannot adjudicate an event conflict')
check(not ER.event_conflicts({'ARRIVAL': [{'date': '02-09-2026', 'docs': ['a', 'b']}]}),
      'agreement is not manufactured into a conflict')

ids = ER.identifier_readings([('summary', 1, 'Container No: CSQU3054383'),
                              ('record', 1, 'Container No: CSQU3054384')],
                             {'summary': {'1': 'digital'}, 'record': {'1': 'ocr'}})
check(ids[0]['status'] == 'CONFLICT' and not ids[0]['value'],
      'a passing checksum cannot establish which object was damaged')
text, changes = ER.apply_identifiers('Container No. CSQU3054384 was dented.', ids)
check('CSQU3054383' not in text and 'CSQU3054384' not in text and 'was dented' in text,
      'conflicting identifiers are withheld without substituting a different object')
single = ER.identifier_readings([('record', 1, 'Container No: CSQU3054383')])
check(single[0]['value'] == 'CSQU3054383', 'an undisputed valid identifier is retained')

base = dict(owner='policy', lifecycle_stage='POST_POLICY', source='contract.pdf',
            report_destination=['policy_insured_items'], fact_id='schedule-item',
            semantic_type='insured_items')
for description in ('Plant and machinery', 'Property held in trust', 'All contents', 'Forklift truck'):
    fact = dict(base, value={'description': description})
    state, disposition = FA._status(fact, {'affected_item_name': 'Compressor motor'}, {}, {}, 'POST_RENDER', '')
    check(state == 'UNACCOUNTED' and disposition is None,
          'lexical mismatch cannot exclude schedule item: ' + description)
fact = dict(base, value={'description': 'Compressor motor'})
check(FA._status(fact, {}, {'policy_insured_items': 'Compressor motor'}, {}, 'POST_RENDER', '')[0] == 'RETAINED',
      'an actually printed schedule item is accounted')
selection = json.dumps([{'list': 'sum_insured', 'section': 'A', 'decision': 'not_applicable'}])
fact = dict(base, semantic_type='section_terms', value={'section': 'A', 'text': 'Duties after loss'})
check(FA._status(fact, {'_policy_selection': selection}, {}, {}, 'POST_RENDER', '')[0] == 'UNACCOUNTED',
      'one inapplicable monetary row does not adjudicate every contractual duty in a section')
decision = {'schedule-item': {'status': 'REQUIRES_CONFIRMATION', 'reason': 'Review required',
                             'report_destination': '_review'}}
check(FA._status(fact, {'_review': 'A Duties after loss Review required'}, {}, decision, 'POST_RENDER', '')[0]
      == 'REQUIRES_CONFIRMATION', 'an explicit visible fact-specific disposition remains available')

from backend.rag.narrative_guard import _dangling
check(not _dangling('The said container was inspected.', 'The container was received.'),
      'a retained exact referent survives')
check(_dangling('The said container was inspected.', 'The containment was inspected.'),
      'a noun prefix is not the same referent')
check(not FA._retained('Ravi Kumar', ['Kumar'], 'held_in_presence_of'),
      'a shared surname alone cannot account for a named survey participant')
check(FA._retained('Mr. Ravi Kumar', ['Ravi Kumar'], 'held_in_presence_of'),
      'removing an honorific preserves the complete person name')

# These exercise the shared guard, not proof of integration in each family.
from backend.rag.narrative_guard import Evidence, guard_text
for section in ('fire_observations', 'ila_occurrence', 'observation_and_findings'):
    ev = Evidence([('inspection.pdf', 1, 'The pump was inspected. The container was inspected.')])
    kept, records = guard_text('The pump was inspected.', ev, set(), section)
    check(kept == 'The pump was inspected.', 'supported sentence survives shared guard: ' + section)
    kept, records = guard_text('The pump cost Rs. 987654.', ev, set(), section)
    check(not kept and any(r.get('status') == 'removed' for r in records),
          'unsupported amount is removed by shared guard: ' + section)

# Integration: the read path guards every report family's occurrence, not only Fire.
FX.ENG_OCCURRENCE += "\n- The replacement gearbox cost Rs. 98,76,543 as per the insured."
for department, sub in (('Engineering', 'WTG'), ('Marine', 'Cargo')):
    harness = FX.Harness(dict(FX.eng_case('ILA'), department=department, sub_type=sub),
                         'QZ_GUARD_' + department.upper())
    harness.prepare_narrative()
    shown = harness.handed()
    removed = json.loads(shown.get('_narrative_removed') or '[]')
    check('98,76,543' not in str(shown.get('ila_occurrence'))
          and any('98,76,543' in str(r.get('reason')) for r in removed),
          department + ' ILA occurrence: an unsupported amount is removed on the real read path')
    check('IGBT modules' in str(shown.get('ila_occurrence')),
          department + ' ILA occurrence: supported points are kept')

# The narrative's revision follows every input it is written from, never pure judgement state.
import copy
from backend.rag.repo_fill import source_revision
_row = {'name': 'Fire', 'amount': '10,00,000'}
_r1 = {'documents': {'x.pdf': {'src_hash': 'h1', 'doc_type': 'JIR', 'ps_ctx': '', 'source_role_version': 1,
                               'fields': {'date_of_loss': '02-09-2026',
                                          'policy_structure': {'sum_insured': [dict(_row)]}}}},
       '_cache_bundle': 'B'}
_f, _p = {'date_of_loss': '02-09-2026', 'insured': 'M/s. Q Ltd.'}, {'insured': {'source': 'website_api'}}
_base = source_revision(_r1, _f, _p)


def _variant(mutate, fields=_f, prov=_p):
    repo = copy.deepcopy(_r1)
    mutate(repo['documents']['x.pdf'])
    return source_revision(repo, fields, prov)


def _judged(d):
    d['ps_ctx'] = 'judged'
    d['source_role_version'] = 2
    d['fields']['policy_structure']['sum_insured'][0].update(applies_to_loss=False, relevance='not engaged',
                                                             section_evidence=[{'term': 't1'}])


check(_variant(_judged) == _base, 'a relevance re-judge of the same facts does not stale the narrative')
check(_variant(lambda d: d['fields'].update(date_of_loss='03-09-2026')) != _base,
      'a re-extraction that changes a fact (same bytes) stales the narrative')
check(_variant(lambda d: d.update(doc_type='POLICE')) != _base
      and _variant(lambda d: d.update(source_roles=['statement'])) != _base
      and _variant(lambda d: d.update(incomplete_windows=['p3'])) != _base,
      'a changed document type, source role or incomplete window stales the narrative')
check(_variant(lambda d: None, dict(_f, insured='M/s. R Ltd.')) != _base,
      'a changed case-record (API) value stales the narrative')
check(_variant(lambda d: None, dict(_f, date_of_loss='09-09-2026')) == _base,
      'a value outside the source and the case record (e.g. a later edit) is not a source revision')
check(_variant(lambda d: d.update(src_hash='h2')) != _base
      and source_revision(dict(_r1, _cache_bundle='B2'), _f, _p) != _base,
      'changed document bytes or bundle text stale the narrative')
check(source_revision(copy.deepcopy(_r1), dict(_f), dict(_p)) == _base, 'the revision is deterministic')

# Conflict release: only the surveyor's own value settles a disputed identifier / event date.
from backend.rag import narrative_guard as NG
_ev = NG.Evidence([('record', 1, 'Container No: CSQU3054383. The container arrived on 02-09-2026.'),
                   ('summary', 1, 'Container No: CSQU3054384. Date of arrival 08-09-2026.')])
_ev.identifiers = ER.identifier_readings([('record', 1, 'Container No: CSQU3054383'),
                                          ('summary', 1, 'Container No: CSQU3054384')])
_ev.event_conflicts = ER.event_conflicts({'ARRIVAL': [{'date': '02-09-2026', 'docs': ['record']},
                                                      {'date': '08-09-2026', 'docs': ['summary']}]})
_typed = 'Container No. CSQU3054383 arrived on 02-09-2026 and was found dented.'
for _src, _expect_kept in (('manual', True), ('repo:narrative', False)):
    _fields = {'ila_occurrence': _typed}
    NG.apply(_fields, {'ila_occurrence': {'source': _src}}, _ev, keys=('ila_occurrence',))
    _out = _fields['ila_occurrence']
    check((_out == _typed) if _expect_kept else ('CSQU3054383' not in _out and '02-09-2026' not in _out),
          'conflict release: a %s section %s the disputed identifier / date: %r'
          % (_src, 'keeps' if _expect_kept else 'never states', _out))

check(FX.NET['calls'] == 0, 'zero network attempts')
print('%d checks, %d failed' % (checks, len(failures)))
sys.exit(bool(failures))
