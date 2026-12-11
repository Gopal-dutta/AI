"""Global blocker closure: requested documents, item conditions, the fact ledger's
bookkeeping, profile selection at every API entry point, the evidence contract on
every generation / persistence / Builder path, custody claims on the Fire ILA
template, material-conflict confirmation and the release gate, and explicit
narrative regeneration. Synthetic only, zero network. Run through
tools/run_validation.py.
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import asyncio
import copy
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tools'), str(ROOT / 'frontend')]
import _report_quality_fixture as FX  # noqa: E402

TMP = tempfile.mkdtemp(prefix='blocker_closure_')
FX.offline(TMP)

from fastapi import BackgroundTasks, HTTPException  # noqa: E402

from backend.api import report as R  # noqa: E402
from backend.rag import evidence_reconcile as ER  # noqa: E402
from backend.rag import fact_audit as FA  # noqa: E402
from backend.rag import narrative_guard as NG  # noqa: E402
from backend.rag import render_fact_audit as RFA  # noqa: E402
from backend.rag import repo_fill as RF  # noqa: E402

checks, failures = 0, []


def check(condition, message):
    global checks
    checks += 1
    print(('PASS ' if condition else 'FAIL ') + message)
    if not condition:
        failures.append(message)


def flat(s):
    return FX.flat(s)


# ═════════════════════════════════════════════════════════════════════════════
# 1. Documents: requested is never received; the list prints
# ═════════════════════════════════════════════════════════════════════════════
_req = '• purchase invoice of the plant\n• CCTV footage confirming the impact\n• estimate of loss'
_col = '• Copy of movement register\n• Tally sheet'
_docs = {'documents_requested': _req, 'documents_collected': _col,
         'cctv_detail': 'the CCTV system was not operational at the time, therefore the footage was '
                        'not available'}
_dprov = {k: {'source': 'repo:minutes.pdf'} for k in _docs}
st = RF.document_status(_docs, _dprov)
check(st['received'] == ['Copy of movement register', 'Tally sheet'], 'collected documents are the received list')
check(st['awaited'] == ['purchase invoice of the plant', 'estimate of loss'],
      'requested documents with no receipt are awaited, never received: %r' % st['awaited'])
check([d for d, _ in st['not_provided']] == ['CCTV footage confirming the impact'],
      'a requested document a claim document records as not available is not provided')
check(not RF.document_status(_docs, {})['not_provided'],
      'a non-availability sentence counts only when a claim document recorded it (provenance)')
check(not RF.document_status(dict(_docs, cctv_detail='the footage was not available'),
                             _dprov)['not_provided'],
      'a statement that does not name the document (CCTV) never marks it not provided')
_both = RF.document_status({'documents_requested': '• stock register\n• purchase invoice',
                            'documents_collected': '• Stock register (copy)'}, {})
check(_both['awaited'] == ['purchase invoice'] and _both['received'] == ['Stock register (copy)'],
      'a requested document the collected list names too is received, the rest awaited')
_one = RF.document_status({'documents_requested': '• purchase invoice of the plant',
                           'documents_collected': '• Plant'}, {})
check(_one['awaited'] == ['purchase invoice of the plant'],
      'one shared generic word never turns a request into a receipt')
_acts_with = R.fire_survey_acts({'documents_requested': _req}, {}, True, False)
_acts_none = R.fire_survey_acts({}, {}, True, False)
check('explained the list of required documents' in _acts_with and _acts_none == '',
      'the preamble states the required documents only when documents were requested '
      '(before: always; after: %r)' % _acts_none)

# Fire ILA through the REAL path: Builder hand-over, generation, DOCX + PDF
fire = FX.fire_case()
fire['fields'].update(_docs)
fire['prov'].update(_dprov)
h = FX.Harness(fire, 'blocker_fire_docs')
h.prepare_narrative()
handed = h.handed()
# 2026-10-22: the Fire STATUS is the ONE standard LOR sentence (no document lists are
# added); documents the case records as collected / not available are named to the
# surveyor in the release review (STATUS_TEMPLATE_REVIEW), never printed as status lines
_std = R.FIRE_LOR_STATUS.format(date=R._FIRE_SLOT)
check(handed.get('fire_status', '') == _std,
      'SCREEN: the Fire Builder is handed the standard STATUS sentence it will print: %r' % handed.get('fire_status'))
_rv = [f for f in json.loads(handed.get('_narrative_consistency') or '[]') if f.get('code') == 'STATUS_TEMPLATE_REVIEW']
check(_rv and 'Copy of movement register' in _rv[0]['detail'] and 'CCTV footage confirming the impact' in _rv[0]['detail']
      and _rv[0]['severity'] == 'major',
      'documents recorded as collected / not available contradict the standard wording: a MAJOR review item')
rep = h.generate(dict(handed))
status = next(s for s in rep['fire_ila']['sections'] if s['key'] == 'status')
check(status['paras'] == [_std], 'the report model prints the standard sentence only')
docx, pdf = h.render(rep)
dt, pt = flat(FX.docx_text(docx)), flat(FX.pdf_text(pdf))
check(flat(_std) in dt and flat(_std) in pt, 'DOCX and PDF print the standard STATUS sentence')
for name in ('Documents collected:', 'Documents requested from the insured and awaited', 'estimate of loss'):
    check(name not in dt and name not in pt, 'DOCX and PDF add no document-status line %r' % name)
_edit = 'The documents are awaited from the insured as per our letter.'
rep2 = h.generate(dict(handed, fire_status=_edit))
d2, p2 = flat(FX.docx_text(h.render(rep2)[0])), flat(FX.pdf_text(h.render(rep2)[1]))
check(_edit in d2 and _edit in p2 and 'estimate of loss' not in d2,
      'a surveyor edit of STATUS prints as typed (SCREEN == REPORT)')

# Engineering ILA: REMARKS prints both lists in both renderers
eng = FX.eng_case()
eng['fields'].update(_docs)
eng['prov'].update(_dprov)
he = FX.Harness(eng, 'blocker_eng_docs')
he.prepare_narrative()
erep = he.generate(dict(he.handed()))
edocx, epdf = he.render(erep)
edt, ept = flat(FX.docx_text(edocx)), flat(FX.pdf_text(epdf))
check('purchase invoice of the plant' in edt and 'purchase invoice of the plant' in ept
      and 'Copy of movement register' in edt and 'Copy of movement register' in ept,
      'Engineering ILA REMARKS prints the requested and collected documents (DOCX + PDF)')

# Affected item: every DISTINCT recorded condition of the SAME item
_repo = {'documents': {
    'jir.pdf': {'doc_type': 'JIR', 'fields': {'item_quantities': [
        {'item': 'Condenser coil unit', 'specification': 'of unit 7', 'quantity': '1', 'unit': 'No.',
         'condition': 'damaged both internally and externally'}]}},
    'mom.pdf': {'doc_type': 'MOM', 'fields': {'item_quantities': [
        {'item': 'Condenser Coil Unit', 'quantity': '3', 'unit': 'Nos.', 'condition': 'bent, dented and damaged'},
        {'item': 'Fan blade', 'condition': 'cracked'}]}},
    'note.jpg': {'doc_type': 'GENERAL', 'fields': {'item_quantities': [
        {'item': 'condenser coil unit', 'condition': 'damaged'}]}}}}
# the source-tagged index doc_repo.build_repo writes beside the documents
_repo['by_field'] = {'item_quantities': [
    {'value': d['fields']['item_quantities'], 'source': fn, 'pages': '1', 'doc_type': d['doc_type']}
    for fn, d in _repo['documents'].items()]}
_repo['doc_types'] = {fn: d['doc_type'] for fn, d in _repo['documents'].items()}
_before = copy.deepcopy(_repo['documents']['jir.pdf']['fields']['item_quantities'])
rows, src = RF.pick_loss_item_list(copy.deepcopy(_repo))
check(src == 'jir.pdf' and len(rows) == 1, 'one list prints; another document\'s rows are never merged in')
cond = rows[0]['condition']
check('bent, dented and damaged' in cond and 'damaged both internally and externally' in cond
      and 'bent, dented and damaged' not in _before[0]['condition'],
      'before: the other document\'s condition was dropped; after: it is carried (%r)' % cond)
check(cond.count('damaged both') == 1 and '; damaged;' not in '; %s;' % cond,
      'a condition another one already contains is not repeated')
check(rows[0]['quantity'] == '1' and rows[0]['specification'] == 'of unit 7',
      'quantity and specification stay the chosen document\'s own')
check('Fan blade' not in json.dumps(rows), 'an item the chosen list does not name is not added')
from backend.rag import affected_items as AI  # noqa: E402
_spec = RF.build_affected_items_spec(rows)
_trows = AI.rows_from_text(_spec, lambda ln: False)
check(any('bent, dented' in json.dumps(r) for r in _trows), 'the affected-items table row carries the condition')

# ═════════════════════════════════════════════════════════════════════════════
# 2. The fact ledger's bookkeeping (no credit is manufactured)
# ═════════════════════════════════════════════════════════════════════════════
check(FA._blank('Not stated in this document') and FA._blank('not mentioned')
      and not FA._blank('the footage was not available'),
      'an extractor placeholder is not a fact; a recorded non-availability is')
check(FA._retained('Rs. 2,98,000/-', ['Initial estimate Rs. 2,98,000']), "'/-' is presentation")
check(FA._retained('5,00,00,000.00', ['Rs. 5,00,00,000']), 'a zero fraction is presentation')
check(not FA._retained('2,98,000', ['Rs. 2,89,000']) and not FA._retained('2.50', ['2']),
      'a different figure is never retained')
check(FA._retained('the system was not operational and, therefore, the footage was not available',
                   ['The system was not operational and therefore the footage was not available.']),
      'punctuation is presentation')
check(not FA._retained('the footage was not available', ['the footage was available']),
      'a dropped word (a negation) is never retained')
_kvrepo = {'documents': {'movement.jpg': {'doc_type': 'GENERAL', 'source_roles': ['MOVEMENT_RECORD'],
                                          'fields': {'key_values': {
                                              'Container_No': 'ABCU1234567', 'Date_of_Arrival': '03/11/2026 07:15',
                                              'Size': '40', 'Print Date': '06/10/2026', 'User Name': 'operator1'},
                                              'line_items': [{'description': 'LED SCREEN', 'quantity': '13'}]}},
                         'bill.pdf': {'doc_type': 'INVOICE', 'source_roles': ['FORMAL_CLAIM'],
                                      'fields': {'line_items': [{'description': 'Coil', 'amount': '1000'}]}}}}
led = FA.canonical_ledger(_kvrepo, 'Fire')
kv = [f for f in led if f['semantic_type'] in ('event_record', 'identifier', 'shipment_detail')]
check(sorted(f['semantic_type'] for f in kv) == ['event_record', 'identifier', 'shipment_detail'],
      'a key/value record is one typed fact per entry: %r' % sorted(f['semantic_type'] for f in kv))
check(not any(f['value'] in ('06/10/2026', 'operator1') for f in kv), "the record's own furniture is not a fact")
_res = FA.evaluate_ledger(led, {}, 'POST_RENDER',
                          rendered_fields={'fire_observations': 'The container arrived on 03-11-2026 at 07:15 hrs.'})
_by = {f['semantic_type']: f for f in _res['facts']}
check(_by['event_record']['status'] == 'RETAINED' and _by['identifier']['status'] == 'UNACCOUNTED',
      'one printed entry never credits its siblings')
_tally = [f for f in led if f['source'] == 'movement.jpg' and f['semantic_type'] == 'property_not_affected']
_claim = [f for f in led if f['source'] == 'bill.pdf' and f['semantic_type'] == 'line_items']
check(len(_tally) == 1 and _claim and 'fire_insured_claim' in _claim[0]['report_destination'],
      "a tally / movement record's lines are property rows; a claim bill's lines are the claim")
_mled = FA.canonical_ledger(_kvrepo, 'Marine')
check(any(f['semantic_type'] == 'cargo_condition' and f['source'] == 'movement.jpg' for f in _mled),
      'on a Marine report the tally lines are the cargo condition')
_drepo = {'documents': {'jir.pdf': {'doc_type': 'JIR', 'fields': {
    'affected_item_name': 'Coil unit', 'risk_location': 'Site A, Kolkata', 'documents_requested': ['invoice'],
    'cctv_detail': 'not working', 'held_in_presence_of': 'Mr. Ravi Kumar'}}}}
_dest = {f['semantic_type']: f['report_destination'] for f in FA.canonical_ledger(_drepo, 'Fire')}
check('fire_affected_items' in _dest['affected_item_name'] and 'fire_pp_place' in _dest['risk_location']
      and _dest['documents_requested'] == ['documents_requested'] and 'fire_circumstances' in _dest['cctv_detail']
      and _dest['held_in_presence_of'] == [],
      'Fire destinations are the places the Fire ILA prints: %r' % _dest)
_edest = {f['semantic_type']: f['report_destination'] for f in FA.canonical_ledger(_drepo, 'Engineering')}
check('held_in_presence_of' in _edest['held_in_presence_of']
      and 'affected_items_rows' in _edest['affected_item_name'],
      'Engineering keeps its own rows (survey particulars, the items table)')
_rf = RFA.rendered_fields({'fire_ila': {'sections': []}},
                          'POLICY PURVIEW\niii.\tPLACE (RISK LOCATION):\nSite A, Kolkata\nSTATUS\nawaited')
check('Site A' in _rf.get('fire_pp_place', '') and 'awaited' in _rf.get('fire_status', ''),
      'the artifact re-reader finds a roman purview point and STATUS')
_classes = {}
for fact, actual in (
        (dict(fact_id='a', semantic_type='insured_items', value={'description': 'Crane'}, source='p.pdf',
              owner='policy', lifecycle_stage='POST_POLICY', report_destination=[]), {}),
        (dict(fact_id='b', semantic_type='igm_no', value='9900001/26', source='t.jpg', owner='extraction',
              lifecycle_stage='POST_EXTRACTION', report_destination=[]), {}),
        (dict(fact_id='c', semantic_type='attendees', value='Dy. Manager, operation', source='m.pdf',
              owner='narrative', lifecycle_stage='POST_NARRATIVE', report_destination=['fire_observations']), {}),
        (dict(fact_id='d', semantic_type='cause_of_loss_short', value='an unknown truck hit the container',
              source='n.jpg', owner='narrative', lifecycle_stage='POST_NARRATIVE',
              report_destination=['fire_circumstances']),
         {'fire_circumstances': 'An unknown trailer truck accidentally hit the refrigerated container.'}),
        (dict(fact_id='e', semantic_type='date_of_loss', value='04-10-2026', source='n.jpg', owner='chronology',
              lifecycle_stage='POST_EXTRACTION', report_destination=['date_of_loss']), {'date_of_loss': ''})):
    out = FA.evaluate_ledger([fact], {}, 'POST_RENDER', rendered_fields=actual)['facts'][0]
    _classes[fact['fact_id']] = (out['status'], out.get('review_class'))
check(_classes == {'a': ('UNACCOUNTED', 'POLICY_RELEVANCE_UNRESOLVED'), 'b': ('UNACCOUNTED', 'PROFILE_UNSUPPORTED'),
                   'c': ('UNACCOUNTED', 'SOURCE_INCOMPLETE'), 'd': ('UNACCOUNTED', 'PARAPHRASE_REVIEW'),
                   'e': ('UNACCOUNTED', 'REPORT_OMISSION')},
      'every unaccounted fact is classified and NONE is credited: %r' % _classes)

# ═════════════════════════════════════════════════════════════════════════════
# 5. Custody / miscellaneous claim on the Fire ILA template
# ═════════════════════════════════════════════════════════════════════════════
_crepo = {'documents': {'tally.jpg': {'doc_type': 'GENERAL', 'fields': {
    'consignees': ['A ONE TRADERS', 'B TWO LTD'], 'igm_no': '9900001/26',
    'location_of_loss': 'Yard 3, Kolkata'}}}}
_audit = FA.audit_facts(_crepo, {'location_of_loss': ''}, {}, 'Fire', ['location_of_loss', 'date_of_loss'])
_notes = FA.format_limitation_notes(_audit)
check(len(_notes) == 1 and _notes[0].startswith('REPORT_FORMAT_LIMITATION: tally.jpg records consignees, igm no')
      and 'not missing evidence' in _notes[0] and ';' not in _notes[0],
      'facts the Fire format has no field for are ONE format-limitation note, not missing evidence: %r' % _notes)
check(not any('consignees' in n for n in FA.unaccounted_notes(_audit))
      and any('location_of_loss' in n for n in FA.unaccounted_notes(_audit)),
      'missing evidence (an empty place of loss) stays a MATERIAL_FACT_UNACCOUNTED note, apart')
_maud = FA.audit_facts(_crepo, {}, {}, 'Marine', ['consignee'])
check(_maud['department'] == 'Marine', 'the audit names the Marine department as Marine')
# 2026-10-15 (root-cause pass): IMPACT is one of the SFSP named perils the guard knows
check(NG.perils_of({'cause_of_loss_brief': 'Impact damage - container hit by a trailer'}) == {'impact'}
      and NG.damage_word({'cause_of_loss_brief': 'Impact damage'}) == 'damaged',
      'the Fire ILA template is not a Fire peril: an impact loss is the impact peril and reads "damaged"')
_custody = copy.deepcopy(rep)
_custody['raw_fields'].update(cause_of_loss_brief='Impact damage', fire_semantic='{}')
_m = R.compose_fire_ila(_custody)
_claim_txt = ' '.join(p for s in _m['sections'] if s['key'] == 'insured_claim' for p in s['paras'])
# 2026-10-14 (Fire ILA pass): the Insured's Claim is ONE amount sentence naming no
# peril at all ('towards the affected items mentioned above'), so the template's
# department can never word the loss as fire damage
check('fire damage' not in _claim_txt.lower()
      and _claim_txt.endswith('towards the affected items mentioned above.'),
      'an impact loss on the Fire template is never "fire damage": %r' % _claim_txt[:120])

# ═════════════════════════════════════════════════════════════════════════════
# 3. Profile selection at every API entry point: never a silent Engineering
# ═════════════════════════════════════════════════════════════════════════════
from backend.rag.ingestion import session_upload_dir  # noqa: E402
import backend.rag.ingestion as ING  # noqa: E402


def _case_record(sid, claim_type):
    d = session_upload_dir(sid)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, '_api_fields.json'), 'w', encoding='utf-8') as f:
        json.dump({'mapped_fields': {'_api_claim_type': claim_type}}, f)


_case_record('blocker_misc', 'MISC.')
_case_record('blocker_fire_rec', 'FIRE')
reads = []


class _RecPipe:
    def __init__(self, sid):
        self.sid = sid

    def get_report_prefetch(self, profile='Engineering'):
        reads.append((self.sid, profile))
        return {'status': 'ready', 'fields': {}, 'field_provenance': {}}

    def set_report_prefetch(self, *a, **k):
        reads.append(('WRITE', a, k))


_saved_pipe = ING.IngestionPipeline
ING.IngestionPipeline = _RecPipe
prof, state = R.resolve_report_profile('blocker_misc')
check(prof is None and state['status'] == 'CONFIRMATION_REQUIRED', 'an unidentified claim resolves to no format')
check(R.resolve_report_profile('blocker_fire_rec')[0] == ('Fire', 'ILA', 'Fire'),
      'a blank request takes the format the case record names')
check(R.resolve_report_profile('blocker_misc', 'Engineering')[0] == ('Engineering', 'ILA', 'Solar')
      and R.resolve_report_profile('blocker_misc', 'Engineering', 'FSR', 'WTG')[0] == ('Engineering', 'FSR', 'WTG'),
      'an explicit Engineering client is unchanged')

def _call(fn, *a, **k):
    """A route handler as the API runs it; an async one is driven to completion
    without an event loop (its body awaits nothing -- and an event loop on Windows
    opens a local socket pair, which the offline guard forbids)."""
    out = fn(*a, **k)
    if asyncio.iscoroutine(out):
        try:
            out.send(None)
        except StopIteration as stop:
            return stop.value
        raise AssertionError('handler awaited something')
    return out


_routes = {(m, r.path) for r in R.router.routes for m in getattr(r, 'methods', ())}
for m, path in (('GET', '/report/prefetch/{session_id}'), ('POST', '/report/prefetch/{session_id}/narrative'),
                ('POST', '/report/prefetch/{session_id}/refresh'), ('POST', '/report/generate'),
                ('POST', '/report/pdf'), ('POST', '/report/docx'), ('POST', '/report/fields'),
                ('POST', '/report/jobs/start')):
    check((m, path) in _routes, 'endpoint %s %s is served by these handlers' % (m, path))
_body = lambda sid: R.ReportRequest(**{'session_id': sid})          # the JSON body, parsed  # noqa: E731
for sid in ('blocker_misc', 'blocker_no_record'):
    reads.clear()
    g = _call(R.get_prefetch_status, sid, report_type='ILA')
    check(g['prefetch']['status'] == 'confirmation_required' and not reads,
          'GET /report/prefetch (%s): confirmation required, no department slot read' % sid)
    for name, fn, args in (
            ('POST /prefetch/narrative', R.prepare_report_narrative, (sid,)),
            ('POST /prefetch/refresh', R.refresh_prefetch, (sid, BackgroundTasks())),
            ('POST /report/generate', R.generate_report, (_body(sid),)),
            ('POST /report/pdf', R.generate_pdf, (_body(sid),)),
            ('POST /report/docx', R.generate_docx_api, (_body(sid),)),
            ('POST /report/fields', R.get_report_fields, (R.ReportFieldsRequest(session_id=sid),)),
            ('POST /report/jobs/start', R.start_report_job,
             (R.ReportJobStartRequest(request=_body(sid), output_format='pdf'), BackgroundTasks()))):
        reads.clear()
        try:
            _call(fn, *args)
            check(False, '%s (%s) refuses an unidentified claim' % (name, sid))
        except HTTPException as e:
            check(e.status_code == 409 and e.detail.get('code') == 'REPORT_PROFILE_CONFIRMATION_REQUIRED'
                  and not reads,
                  '%s (%s): 409 confirmation required before any read, run or job' % (name, sid))
reads.clear()
_call(R.get_prefetch_status, 'blocker_misc', report_type='ILA', department='Engineering', sub_type='Solar')
check(reads == [('blocker_misc', 'Engineering')],
      'an explicit Engineering request on the same case reads the Engineering slot')
reads.clear()
_call(R.get_prefetch_status, 'blocker_fire_rec', report_type='ILA')
check(reads == [('blocker_fire_rec', 'Fire')], 'a case record naming FIRE reads the Fire slot')
from backend.rag import report_prefetch as RP  # noqa: E402
reads.clear()
_pre = RP.precompute_report_assets('blocker_misc')
check(_pre.get('status') == 'confirmation_required' and not reads,
      'precompute_report_assets with no department starts no (billed) run on a guessed format')
ING.IngestionPipeline = _saved_pipe

# ═════════════════════════════════════════════════════════════════════════════
# 4. The evidence contract on every path, for every report family
# ═════════════════════════════════════════════════════════════════════════════
check(NG.prose_keys('ILA', 'Fire') == NG.GUARDED_KEYS
      and 'ila_occurrence' in NG.prose_keys('ILA', 'Engineering')
      and 'observation_and_findings' in NG.prose_keys('FSR', 'Engineering')
      and 'preamble' in NG.prose_keys('ILA', 'Marine') and 'fire_circumstances' not in NG.prose_keys('ILA', 'Marine'),
      'one key family per report: Fire ILA its own; every other family the common narrative + its sections')
_BAD = 'No sign of forced entry was found at the site.'
_BAD_FIG = 'The repair will cost Rs. 99,99,999.'


class _Router(FX.ScriptRouter):
    def cached_complete(self, prompt, cache_context='', task='deep', max_tokens=2048, system='', **kw):
        out = super().cached_complete(prompt, cache_context, task, max_tokens, system, **kw)
        return out + '\n- ' + _BAD + '\n- ' + _BAD_FIG if 'Occurrence of Loss & Observation' in str(prompt) else out


ec = FX.eng_case()
ec['router'] = _Router()
hg = FX.Harness(ec, 'blocker_eng_gen')
hg.prepare_narrative()
_asset = json.load(open(R._narrative_asset_path('blocker_eng_gen', 'ILA'), encoding='utf-8'))
check('forced entry' not in _asset.get('ila_occurrence', '') and '99,99,999' not in _asset.get('ila_occurrence', '')
      and 'forced entry' in _asset.get('_narrative_removed', ''),
      'GENERATION: an unsupported Engineering claim is never persisted in the narrative asset '
      '(its removal travels with it)')
_hg = hg.handed()
check('forced entry' not in _hg.get('ila_occurrence', ''), 'BUILDER: the Engineering occurrence is handed guarded')

fsr = FX.eng_case('FSR')
fsr['fields'].update(
    incident_in_brief='On 12-09-2026 the generator of WTG-07 tripped on a converter fault.',
    cause_of_loss='The OEM attributes the trip to the failure of two IGBT modules.',
    nature_extent_of_damage='Two IGBT modules of the converter were damaged.',
    our_observations='We observed burn marks on two IGBT modules. ' + _BAD,
    observation_and_findings='We observed burn marks on two IGBT modules. ' + _BAD,
    about_the_insured='Synthetic Windpower Ltd. operates a wind farm in Kutch. ' + _BAD)
hf = FX.Harness(fsr, 'blocker_fsr')
_calls0 = len(fsr['router'].calls)
fh = hf.handed()
check(all('forced entry' not in fh.get(k, '') for k in ('our_observations', 'observation_and_findings',
                                                         'about_the_insured')),
      'GET (FSR sections from the prefetch, the common narrative): handed guarded -- the old bypass')
check(len(fsr['router'].calls) == _calls0, 'the read pays nothing')
_autosave = dict(fh, observation_and_findings=fsr['fields']['observation_and_findings'],
                 about_the_insured=fsr['fields']['about_the_insured'])
frep = hf.generate(_autosave)
_fprov = frep.get('field_provenance') or {}
check('forced entry' not in frep['raw_fields'].get('observation_and_findings', '')
      and (_fprov.get('observation_and_findings') or {}).get('source') != 'manual',
      'an autosave of the rejected model text is not an edit and never prints')
fdocx, fpdf = hf.render(frep)
check('forced entry' not in FX.docx_text(fdocx) and 'forced entry' not in FX.pdf_text(fpdf),
      'DOCX and PDF never print the unsupported claim')
_typed = 'Our own finding: the converter cabinet was found open on arrival. ' + _BAD
frep2 = hf.generate(dict(fh, observation_and_findings=_typed))
check(_typed in frep2['raw_fields'].get('observation_and_findings', ''),
      "a surveyor's own text prints as typed (the contract never edits it)")
check(not any(k.startswith('fire_statement') for k in frep['raw_fields']),
      'no Fire-specific record (statement gate) is applied to a non-Fire report')

# ═════════════════════════════════════════════════════════════════════════════
# 6. Material conflicts: confirmation records and the release gate
# ═════════════════════════════════════════════════════════════════════════════
_ID = ('IDENTIFIER_CONFLICT: container number stated as ABCU1234567 (a.pdf) / ABCU1234568 (b.jpg) - '
       'requires confirmation and is printed nowhere')
_REF = ('FACT_CONFLICT: case reference stated as SYN/1 (case record) / SYN/7 (b.jpg) - the case record\'s '
        'reference is used')
_SUP = 'IDENTIFIER_VARIANT_SUPERSEDED: container number read as ABCUX 234567 (b.jpg) - ABCU1234567 is used'
mc = ER.material_conflicts({'_fact_conflicts': '; '.join([_ID, _REF, _SUP])})
check([c['critical'] for c in mc] == [True, False, False],
      'an identifier conflict is critical; a rule-settled difference is reported, never blocking')
check(ER.conflict_id(_ID) != ER.conflict_id(_ID.replace('ABCU1234568', 'ABCU1234569')),
      'changed readings are a NEW conflict (an old confirmation never carries over)')
_ok = {'conflict_id': ER.conflict_id(_ID), 'readings': _ID, 'confirmed_value': 'ABCU1234567',
       'basis': 'PHYSICAL_VERIFICATION', 'confirmed_by': 'Surveyor A', 'confirmed_at': '2026-10-13T10:00:00'}
for bad, why in ((dict(_ok, basis='TYPED'), 'no basis'), (dict(_ok, confirmed_value=''), 'no value'),
                 (dict(_ok, confirmed_by=''), 'not attributed'),
                 (dict(_ok, conflict_id=ER.conflict_id('X')), 'not a current conflict'),
                 (dict(_ok, readings=_ID + ' x'), 'different readings')):
    s6 = ER.confirmation_status({'_fact_conflicts': _ID}, [bad])
    check(s6['unconfirmed_critical'] and s6['rejected'], 'a confirmation with %s does not count' % why)
check(not ER.confirmation_status({'_fact_conflicts': _ID}, [_ok])['unconfirmed_critical'],
      'an attributed confirmation (value, basis, who, when) settles the gate')
_ack = dict(_ok, basis='ACKNOWLEDGED_UNRESOLVED', confirmed_value='')
check(not ER.confirmation_status({'_fact_conflicts': _ID}, [_ack])['unconfirmed_critical'],
      'an explicit acknowledgement (no value) also releases it -- the report states the readings')

gc = FX.eng_case()
gc['fields']['_fact_conflicts'] = '; '.join([_ID, _REF])
hgc = FX.Harness(gc, 'blocker_gate')
hgc.prepare_narrative()
gh = hgc.handed()
check(any(c['critical'] for c in hgc.R.get_prefetch_status('blocker_gate', **hgc.args())['prefetch']
          .get('material_conflicts', [])), 'the Builder is handed the conflicts with their readings')
draft = hgc.generate(dict(gh))
check(draft['release']['state'] == 'DRAFT_UNRESOLVED_CONFLICTS', 'a draft is issued with the conflict open')
try:
    hgc.generate(dict(gh), finalize=True)
    check(False, 'a FINAL report with an open critical conflict is refused')
except HTTPException as e:
    check(e.status_code == 409 and e.detail['code'] == 'CONFLICT_CONFIRMATION_REQUIRED'
          and e.detail['conflicts'][0]['id'] == ER.conflict_id(_ID),
          'a FINAL report with an open critical conflict is refused (409, the conflict named)')
try:
    hgc.generate(dict(gh, _fact_conflicts='', ila_occurrence=gh.get('ila_occurrence', '') + ' ABCU1234567'),
                 finalize=True)
    check(False, 'emptying the posted notes or typing the value never releases the gate')
except HTTPException as e:
    check(e.status_code == 409, 'emptying the posted notes or typing the value never releases the gate')
final = hgc.generate(dict(gh, _conflict_confirmations=json.dumps([_ok])), finalize=True)
check(final['release']['state'] == 'FINAL' and final['release']['confirmations'][0]['confirmed_by'] == 'Surveyor A'
      and final['release']['confirmations'][0]['basis'] == 'PHYSICAL_VERIFICATION',
      'a confirmed conflict issues FINAL, with the auditable confirmation record')
only_settled = FX.eng_case()
only_settled['fields']['_fact_conflicts'] = _REF
hos = FX.Harness(only_settled, 'blocker_settled')
hos.prepare_narrative()
check(hos.generate(dict(hos.handed()), finalize=True)['release']['state'] == 'FINAL',
      'an immaterial (rule-settled) difference never blocks a FINAL report')

# ═════════════════════════════════════════════════════════════════════════════
# 7. Saved narratives: stale is shown, regenerated only on an explicit action
# ═════════════════════════════════════════════════════════════════════════════
nc = FX.fire_case()
nc['fields']['source_revision'] = 'rev1'
hn = FX.Harness(nc, 'blocker_regen')
c0 = len(nc['router'].calls)
hn.prepare_narrative()
c1 = len(nc['router'].calls)
check(c1 > c0, 'the explicit preparation generates once')
for _ in range(5):
    pf = R.get_prefetch_status('blocker_regen', **hn.args())['prefetch']
check(len(nc['router'].calls) == c1 and pf['narrative_status'] == 'ready', 'GET x5: ready, zero calls')
_apath = R._narrative_asset_path('blocker_regen', 'ILA')
_saved = json.load(open(_apath, encoding='utf-8'))
_stale_text = _saved['fire_circumstances']
# the source revision IS the evidence revision (repo_fill.source_revision hashes every narrative
# input); content-fingerprint staleness per section is deferred work, never asserted here
nc['fields']['source_revision'] = 'rev2'                 # the evidence changed
pf = R.get_prefetch_status('blocker_regen', **hn.args())['prefetch']
check(pf['narrative_status'] == 'stale' and pf['narrative_reason'] == 'SOURCE_REVISION_CHANGED'
      and len(nc['router'].calls) == c1 and not pf['fields'].get('fire_circumstances'),
      'changed evidence: STALE, the old text not served, zero calls')
from services import workspace as WS  # noqa: E402
_asked = []
_orig_prep = WS.prepare_narrative
WS.prepare_narrative = lambda *a, **k: _asked.append(a) or {}
WS.ready_prefetch('ILA', 'Fire', 'Fire', pf)
WS.prepare_narrative = _orig_prep
check(not _asked, 'opening the Builder on a STALE narrative never triggers a billed generation')
_saved['narrative_asset'] = 'fire-n6:ILA'
_saved['source_revision'] = 'rev2'
json.dump(_saved, open(_apath, 'w', encoding='utf-8'))
nc['fields']['source_revision'] = 'rev2'
pf = R.get_prefetch_status('blocker_regen', **hn.args())['prefetch']
check(pf['narrative_status'] == 'stale' and pf['narrative_reason'] == 'NARRATIVE_RULES_CHANGED',
      'older narrative rules: STALE with its reason')
import backend.db.user_overrides_db as UO  # noqa: E402
UO.get_overrides = lambda *a, **k: {'report_field_overrides': {'fire:ILA': {
    'fire_circumstances': _stale_text, 'fire_nature_extent': 'My own reading of the damage.'}}}
pf = R.get_prefetch_status('blocker_regen', **hn.args())['prefetch']
check(pf['narrative_superseded_keys'] == ['fire_circumstances'],
      'a saved autosave of the stale text is named superseded; the surveyor\'s own text is not')
_gen = hn.generate(dict(pf['fields'], fire_circumstances=_stale_text,
                        fire_nature_extent='My own reading of the damage.'))
_gp = _gen.get('field_provenance') or {}
check((_gp.get('fire_circumstances') or {}).get('source') != 'manual'
      and _gen['raw_fields'].get('fire_nature_extent') == 'My own reading of the damage.',
      'generation: the stale autosave is not an edit; the surveyor\'s own edit is kept')
check(len(nc['router'].calls) == c1, 'report generation never calls a provider')
UO.get_overrides = lambda *a, **k: {}
hn.prepare_narrative()                                    # the explicit, informed action
c2 = len(nc['router'].calls)
pf = R.get_prefetch_status('blocker_regen', **hn.args())['prefetch']
check(c2 > c1 and pf['narrative_status'] == 'ready', 'the explicit action regenerates once; then ready')
R.prepare_report_narrative('blocker_regen', **hn.args())
check(len(nc['router'].calls) == c2, 'a second explicit request reuses the current asset (no charge)')
R.prepare_report_narrative('blocker_regen', regenerate=True, **hn.args())
check(len(nc['router'].calls) > c2, 'regenerate=True rewrites a CURRENT narrative only when asked')

# The Builder's own refresh: untouched values follow the new narrative (derived keys
# and their seed included), the surveyor's edits and an emptied section are kept.
import streamlit as st  # noqa: E402
WS.adopt_prefetch({'fields': {'fire_circumstances': 'old A', 'fire_observations': 'old B',
                              'fire_nature_extent': 'old C', 'fire_observations_final': 'old D',
                              '_fire_seed': 'seed1'},
                   'narrative_status': 'stale', 'narrative_reason': 'SOURCE_REVISION_CHANGED',
                   'narrative_keys': ['fire_circumstances', 'fire_observations', 'fire_nature_extent']})
st.session_state.rb_fields.update(fire_observations='my own B', fire_nature_extent='')
WS.prepare_narrative = lambda *a, **k: {'fields': {
    'fire_circumstances': 'new A', 'fire_observations': 'new B', 'fire_nature_extent': 'new C',
    'fire_observations_final': 'new D', '_fire_seed': 'seed2'},
    'narrative_status': 'ready', 'narrative_keys': ['fire_circumstances', 'fire_observations',
                                                    'fire_nature_extent']}
_kept = WS.refresh_narrative('ILA', 'Fire', 'Fire')
WS.prepare_narrative = _orig_prep
_rb = st.session_state.rb_fields
check(_rb['fire_circumstances'] == 'new A' and _rb['fire_observations_final'] == 'new D'
      and _rb['_fire_seed'] == 'seed2',
      'BUILDER refresh: untouched sections and what is composed from them follow the new narrative')
check(_rb['fire_observations'] == 'my own B' and _rb['fire_nature_extent'] == ''
      and _kept == ['fire_nature_extent', 'fire_observations'],
      'BUILDER refresh: an edited section and an emptied section are kept, and named: %r' % _kept)

# The REAL Builder (AppTest of frontend/app.py, the backend stubbed at `requests`):
# a stale narrative is shown and never regenerated on open; a critical conflict is
# confirmed through the form; a FINAL issue waits on it, a draft never does.
CALLS = []


def _route(method, url, **kw):
    path = url.split('/api', 1)[-1].split('?')[0]
    CALLS.append((method, path, dict(kw.get('params') or {})))
    if path.endswith('/narrative') and method == 'POST':
        return {'prefetch': {'status': 'ready', 'fields': {'ila_occurrence': '- regenerated'},
                             'narrative_status': 'ready', 'narrative_keys': ['ila_occurrence']}}
    if path == '/health':
        return {'status': 'ok', 'llm_available': True, 'mode': 'cloud', 'provider': 'x',
                'models': ['m'], 'llm_failures': 0, 'degraded': False}
    if path == '/credits':
        return {'budget_usd': 25, 'spent_usd': 1, 'left_usd': 24, 'low': False, 'exhausted': False,
                'degraded': False, 'llm_failures': 0}
    if path == '/workspaces':
        return {'workspaces': ['zqx_blocker_ui']}
    if path == '/case/list':
        return {'cases': []}
    if path.startswith('/workspace/') and path.endswith('/files'):
        return {'files': [{'name': 'JIR.pdf', 'indexed': True, 'fields': 3}]}
    if path.startswith('/overrides/') and path.endswith('/clauses'):
        return {'candidates': [], 'selections': []}
    if path.startswith('/overrides/'):
        return {'overrides': {}, 'field_overrides': {}, 'header_overrides': {}}
    if path.startswith('/photos'):
        return {'photos': []}
    return {}


class _Resp:
    status_code = 200
    content = b'%PDF-1.4 stub'
    headers = {}

    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._d


import requests  # noqa: E402
requests.get = lambda url, **kw: _Resp(_route('GET', url, **kw))
requests.post = lambda url, **kw: _Resp(_route('POST', url, **kw))
requests.delete = lambda url, **kw: _Resp(_route('DELETE', url, **kw))
_cf = {'id': ER.conflict_id(_ID), 'tag': 'IDENTIFIER_CONFLICT', 'note': _ID, 'critical': True}
try:
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / 'frontend' / 'app.py'), default_timeout=120)
    at.session_state['session_id'] = 'zqx_blocker_ui'
    for k, v in {'page': 'report', 'rb_step': 3, 'rb_department': 'Engineering', 'rb_report_type': 'ILA',
                 'rb_sub_type': 'WTG', 'rb_prefetch_status': 'ready', 'rb_overrides_loaded': True,
                 'rb_fields': dict(FX.ENG_FIELDS, _fact_conflicts=_ID),
                 'rb_narrative': {'status': 'stale', 'reason': 'SOURCE_REVISION_CHANGED',
                                  'keys': ['ila_occurrence'], 'handed': {'ila_occurrence': ''},
                                  'superseded': []},
                 'rb_conflicts': [_cf]}.items():
        at.session_state[k] = v
    at.run()
    check(not at.exception, 'the Builder renders: %s' % [str(e.value)[:160] for e in at.exception])
    check(any('not used' in str(w.value) and 'evidence changed' in str(w.value) for w in at.warning)
          and any(b.label == 'Regenerate narrative (AI)' for b in at.button),
          'BUILDER: a stale narrative is shown with its reason and an explicit regenerate action')
    check(not any(p.endswith('/narrative') for _, p, _ in CALLS),
          'BUILDER: opening the workspace on a stale narrative makes no narrative request (nothing billed)')
    at.checkbox(key='rb_finalize').check().run()
    check(any('not yet confirmed or acknowledged' in str(w.value) for w in at.warning)
          and at.button(key='gen_pdf_WTG').disabled,
          'BUILDER: a FINAL issue waits on the open critical conflict')
    at.checkbox(key='rb_finalize').uncheck().run()
    check(not at.button(key='gen_pdf_WTG').disabled, 'BUILDER: a draft is never blocked by an open conflict')
    at.text_input(key='cc_v_' + _cf['id']).set_value('ABCU1234567')
    at.text_input(key='cc_w_' + _cf['id']).set_value('Surveyor A')
    next(b for b in at.button if b.label == 'Record confirmation').click()
    at.run()
    _recs = json.loads(at.session_state['rb_fields'].get('_conflict_confirmations') or '[]')
    check(len(_recs) == 1 and _recs[0]['confirmed_by'] == 'Surveyor A'
          and _recs[0]['basis'] == 'PHYSICAL_VERIFICATION' and _recs[0]['readings'] == _ID
          and any(m == 'POST' and p.startswith('/overrides/') for m, p, _ in CALLS),
          'BUILDER: the confirmation form records value, basis, who, when and the readings, and saves it')
    at.checkbox(key='rb_finalize').check().run()
    check(not any('not yet confirmed' in str(w.value) for w in at.warning)
          and not at.button(key='gen_pdf_WTG').disabled,
          'BUILDER: once confirmed, the FINAL issue is available')
    next(b for b in at.button if b.label == 'Regenerate narrative (AI)').click()
    at.run()
    _np = [prm for m, p, prm in CALLS if m == 'POST' and p.endswith('/narrative')]
    check(len(_np) == 1 and at.session_state['rb_fields'].get('ila_occurrence') == '- regenerated',
          'BUILDER: the explicit click makes ONE narrative request and shows the new narrative')
except ImportError as e:                               # streamlit missing: say so, never pass
    check(False, 'AppTest unavailable: %s' % e)

check(FX.NET['calls'] == 0, 'zero network attempts')
print('%d checks, %d failed' % (checks, len(failures)))
sys.exit(bool(failures))
