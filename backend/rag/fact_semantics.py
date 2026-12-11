"""Typed source-specific facts, without choosing a winner or inferring coverage."""
import re

EVENT_KEYS = {
    'policy_inception': 'POLICY_INCEPTION', 'policy_expiry': 'POLICY_EXPIRY',
    'arrival_date': 'ARRIVAL', 'movement_date': 'MOVEMENT', 'destuffing_date': 'DESTUFFING',
    'date_of_loss': 'INCIDENT', 'discovery_date': 'DISCOVERY',
    'date_of_intimation': 'INTIMATION', 'intimation_date': 'INTIMATION',
    'date_of_survey': 'SURVEY', 'meeting_date': 'MEETING', 'meeting_time': 'MEETING',
    'statement_date': 'STATEMENT', 'repair_date': 'REPAIR', 'estimate_date': 'ESTIMATE',
    'claim_submission_date': 'CLAIM_SUBMISSION', 'police_date': 'POLICE_REPORT',
    'invoice_date': 'DOCUMENT_ISSUE',
}
AMOUNT_KEYS = {
    'intimated_loss': 'INTIMATED_LOSS', 'reported_loss_amount': 'INTIMATED_LOSS',
    'estimated_loss': 'INITIAL_ESTIMATE', 'initial_estimate': 'INITIAL_ESTIMATE',
    'repair_estimate': 'REPAIR_ESTIMATE', 'claim_bill_amount': 'FORMAL_CLAIM',
    'survey_assessment': 'SURVEY_ASSESSMENT', 'reserve': 'RESERVE', 'salvage': 'SALVAGE',
    'final_adjusted_loss': 'FINAL_ADJUSTED_LOSS', 'policy_limit': 'POLICY_LIMIT',
    'sum_insured': 'SUM_INSURED', 'deductible_excess': 'DEDUCTIBLE',
}


def inventory(repo):
    result = {'events': [], 'amounts': []}
    for source, doc in (repo.get('documents') or {}).items():
        for key, value in (doc.get('fields') or {}).items():
            if value is None or value == '':
                continue
            record = dict(value=value, source=source, pages=(doc.get('field_pages') or {}).get(key, ''),
                          field=key, status='RECORDED_IN_DOCUMENT', source_roles=doc.get('source_roles', []))
            if key in EVENT_KEYS:
                result['events'].append(dict(record, event_type=EVENT_KEYS[key]))
            if key in AMOUNT_KEYS:
                text = str(value)
                currency = 'INR' if re.search(r'₹|\b(?:INR|Rs\.?)\b', text, re.I) else None
                result['amounts'].append(dict(record, amount_type=AMOUNT_KEYS[key], currency=currency))
    return result


def loss_time_context(repo, candidate):
    """'incident' (the time stands in an incident / discovery clause), 'other' (it stands only in a
    meeting / survey / arrival / repair / intimation clause -- never the time of loss) or 'unplaced'
    (no clause places it either way: a form cell, a paraphrased value)."""
    from backend.rag.narrative_guard import passages_from_bundle
    source = str(candidate.get('source') or '')
    value = str(candidate.get('value') or '').strip()
    passages = [text for doc, _, text in passages_from_bundle(str(repo.get('_cache_bundle') or ''))
                if doc == source]
    if not passages:
        return 'other' if candidate.get('doc_type') == 'MOM' else 'incident'
    value_key = re.sub(r'\s+', '', value).casefold()
    incident = re.compile(r'incident|accident|(?:time|date)\s+of\s+loss|noticed|discovered|occurred|struck|hit', re.I)
    other = re.compile(r'meeting|survey|arriv|destuff|repair|intimat', re.I)
    seen_other = False
    for text in passages:
        for line in re.split(r'[\n;]|(?<=[.!?])\s+', text):
            if value_key and value_key in re.sub(r'\s+', '', line).casefold():
                if incident.search(line) and not other.search(line):
                    return 'incident'
                if other.search(line):
                    seen_other = True
    return 'other' if seen_other else 'unplaced'


def loss_time_supported(repo, candidate):
    """Reject a time that occurs only in a meeting/survey/arrival context.

    Legacy extractions without stored page text remain explicitly documentary;
    when text exists, the value must occur in an incident/discovery clause.
    """
    from backend.rag.narrative_guard import passages_from_bundle
    source = str(candidate.get('source') or '')
    value = str(candidate.get('value') or '').strip()
    passages = [text for doc, _, text in passages_from_bundle(str(repo.get('_cache_bundle') or ''))
                if doc == source]
    if not passages:
        return candidate.get('doc_type') != 'MOM'
    value_key = re.sub(r'\s+', '', value).casefold()
    incident = re.compile(r'incident|accident|(?:time|date)\s+of\s+loss|noticed|discovered|occurred|struck|hit', re.I)
    other = re.compile(r'meeting|survey|arriv|destuff|repair|intimat', re.I)
    for text in passages:
        for line in re.split(r'[\n;]|(?<=[.!?])\s+', text):
            if value_key and value_key in re.sub(r'\s+', '', line).casefold():
                if incident.search(line) and not other.search(line):
                    return True
    return False
