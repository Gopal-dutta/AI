"""Owner/stage-specific accounting: source and prompt presence are never output."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.rag.fact_audit import canonical_ledger, evaluate_ledger
from backend.rag.report_contract import field_statuses, STAGES

checks = 0
def ck(value, message):
    global checks
    checks += 1
    assert value, message

repo = {'documents': {'source.txt': {'doc_type': 'JIR', 'fields': {
    'date_of_loss': '04-10-2026', 'statement_summary': 'I did not see an impact.',
    'estimated_loss': 'INR 12000', 'claim_bill_amount': 'INR 17000'},
    'field_pages': {'date_of_loss': '2', 'statement_summary': '3'}}}}
ledger = canonical_ledger(repo, 'Fire')
ck(len(ledger) == 4, ledger)
ck(len({r['fact_id'] for r in ledger}) == 4, 'distinct identities')
ck(all(set(('fact_id', 'semantic_type', 'value', 'source', 'page', 'epistemic_status',
            'owner', 'lifecycle_stage', 'report_destination', 'status')) <= set(r) for r in ledger), 'ledger contract')
for stage in STAGES[1:]:
    report = evaluate_ledger(ledger, {}, stage)
    ck(report['accounted'] == 0, 'empty output never retained')
    if stage == 'PRE_NARRATIVE':
        ck(next(r for r in report['facts'] if r['semantic_type'] == 'statement_summary')['status'] == 'AWAITING_OWNER_STAGE', 'narrative premature gate')
wrong = {'insured': 'I did not see an impact.', 'policy_excess': 'INR 12000', 'date_of_loss': '05-10-2026'}
ck(evaluate_ledger(ledger, wrong, 'POST_NARRATIVE')['accounted'] == 0, 'wrong owner/value')
right = {'date_of_loss': '04/10/2026', 'fire_eyewitness': 'I did not see an impact.',
         'initial_estimate': 'INR 12,000', 'claim_bill_amount': 'INR 17,000'}
result = evaluate_ledger(ledger, right, 'POST_NARRATIVE')
ck(result['accounted'] == 4 and result['unaccounted'] == 0, result)
post = evaluate_ledger(ledger, right, 'POST_RENDER')
ck(not any(f['disposition'] in ('STRUCTURED_FIELD', 'OWNER_NARRATIVE') for f in post['facts']),
   'raw fields do not prove rendered output')
# 2026-10-14 (Fire ILA presentation): the estimate is deliberately not a Claim Details
# row -- held internally in its own field (PRESENTATION_EXCLUDED), never credited as
# printed; once the Insured's Claim sentence holds it, printing it is the obligation
# 2026-10-22: LOSS CLAIMED prints the case record's estimate; the documentary estimate
# and the formal claim are held internally in their own fields, never credited as printed
ck([f['semantic_type'] for f in post['facts'] if f['disposition'] == 'PRESENTATION_EXCLUDED']
   == ['estimated_loss', 'claim_bill_amount'],
   'the Fire ILA documentary estimate and formal claim are presentation exclusions, held internally')
_held = evaluate_ledger(ledger, dict(right, fire_insured_claim='The insured has intimated an estimated loss of '
                                         'Rs. 12,000 towards the affected items mentioned above.'), 'POST_RENDER')
ck(next(f for f in _held['facts'] if f['semantic_type'] == 'estimated_loss')['status'] == 'UNACCOUNTED'
   and _held['accounted'] == 1,
   'an estimate the printed Insured\'s Claim sentence holds must be found in the artefact')
rendered = dict(right)
rendered.pop('fire_eyewitness')
ck(evaluate_ledger(ledger, right, 'POST_RENDER', rendered_fields=rendered)['unaccounted'] == 1, 'renderer omission')
ck(evaluate_ledger(ledger, right, 'POST_RENDER', rendered_fields=right)['unaccounted'] == 0, 'rendered destinations')
fact = ledger[0]
disposition = {'fact_id': fact['fact_id'], 'status': 'REQUIRES_CONFIRMATION', 'reason': 'Source is cropped', 'value': fact['value']}
ck(evaluate_ledger(ledger, {}, 'PRE_RENDER', dispositions=[disposition])['accounted'] == 0, 'hidden dispositions do not count')
ck(evaluate_ledger(ledger, {'fact_confirmations': str(fact['value'])+' Source is cropped'}, 'PRE_RENDER', dispositions=[dict(disposition, report_destination='fact_confirmations')])['accounted'] == 1, 'explicit surfaced confirmation')
statuses = field_statuses({}, {'policy_no', 'fire_circumstances', 'render_page_count'}, 'PRE_NARRATIVE')
ck(statuses['policy_no']['status'] == 'SUPPORTED_BUT_MISSING', 'policy cannot await narrative')
ck(statuses['fire_circumstances']['status'] == 'AWAITING_OWNER_STAGE', 'narrative ownership')
ck(statuses['render_page_count']['status'] == 'AWAITING_OWNER_STAGE', 'renderer ownership')
print(f'{checks} checks, 0 failed')
