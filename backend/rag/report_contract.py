"""Deterministic lifecycle diagnostics. Never fabricates a value to pass a gate."""
import json
import re

STAGES = ('PRE_INGEST', 'POST_INGEST', 'POST_EXTRACTION', 'POST_POLICY',
          'PRE_NARRATIVE', 'POST_NARRATIVE', 'PRE_RENDER', 'POST_RENDER')
OWNERS = {
    'policy_excess_inventory': 'policy', 'policy_excess_candidates': 'policy',
    'applicable_excess': 'policy', 'fire_si_rows': 'policy', 'si_ai_rows': 'policy',
    'fire_excess_rows': 'policy', 'render_page_count': 'renderer',
    'fire_nature_extent': 'narrative', 'fire_observations': 'narrative',
    'fire_pp_cause': 'narrative', 'incident_in_brief': 'narrative',
    'occurrence_of_loss': 'narrative',
    'policy_no': 'policy', 'policy_period': 'policy', 'sum_insured_table': 'policy',
    'policy_excess': 'policy', 'date_of_loss': 'chronology', 'initial_estimate': 'amounts',
    'md_intimated_loss': 'amounts', 'claim_bill_amount': 'amounts', 'repair_estimate': 'amounts',
    'affected_items_specification': 'affected_items', 'fire_eyewitness': 'statement',
    'preamble': 'narrative', 'fire_circumstances': 'narrative',
    'fire_construction': 'narrative', 'fire_newspaper_police_report': 'narrative',
    'cause_of_loss': 'narrative', 'nature_extent_of_damage': 'narrative',
    'our_observations': 'narrative', 'insureds_claim': 'narrative',
    # the Bajaj General Fire FSR's own narrative entries (fire_fsr)
    'fsr_nature_of_business': 'narrative', 'fsr_water_level': 'narrative',
}
OWNER_STAGE = {'policy': 'POST_POLICY', 'narrative': 'POST_NARRATIVE',
               'statement': 'POST_NARRATIVE', 'renderer': 'POST_RENDER',
               'chronology': 'POST_EXTRACTION', 'amounts': 'POST_EXTRACTION',
               'affected_items': 'POST_EXTRACTION', 'extraction': 'POST_EXTRACTION'}


def diagnostic(code, stage, source='', *, provider_called=False, cost_known=True,
               retry_safe=False, confirmation_required=True, detail=''):
    return dict(code=code, stage=stage, source=source, provider_called=provider_called,
                cost_known=cost_known, retry_safe=retry_safe,
                surveyor_confirmation_required=confirmation_required, detail=detail)


def field_statuses(fields, supported, stage='PRE_RENDER', conflicts=(), withheld=()):
    if stage not in STAGES:
        raise ValueError('unknown lifecycle stage')
    result = {}
    for key in sorted(set(OWNERS) | set(supported)):
        owner = OWNERS.get(key, 'extraction')
        if key in conflicts:
            status = 'CONFLICT'
        elif key in withheld:
            status = 'SAFETY_WITHHELD'
        elif STAGES.index(stage) < STAGES.index(OWNER_STAGE[owner]):
            status = 'AWAITING_OWNER_STAGE'
        elif fields.get(key) not in (None, '', [], {}):
            status = 'SUPPORTED_AND_POPULATED' if key in supported else 'REQUIRES_CONFIRMATION'
        else:
            status = 'SUPPORTED_BUT_MISSING' if key in supported else 'SOURCE_ABSENT'
        result[key] = {'owner': owner, 'status': status}
    return result


def lint_text(text):
    """Quality findings only; automatic factual rewriting is deliberately absent."""
    findings = []
    if re.search(r'\[?To Be Filled By User\]?', text, re.I):
        findings.append('PLACEHOLDER_PRESENT')
    if re.search(r'```|^#{1,6}\s|\*\*[^*]+\*\*', text, re.M):
        findings.append('MARKDOWN_PRESENT')
    if re.search(r'\{\s*"[^"]+"\s*:', text):
        findings.append('RAW_JSON_PRESENT')
    sentences = [re.sub(r'\s+', ' ', s).strip().casefold() for s in re.split(r'(?<=[.!?])\s+', text)]
    seen = set()
    for sentence in sentences:
        if len(sentence.split()) >= 8 and sentence in seen:
            findings.append('DUPLICATED_SENTENCE')
            break
        seen.add(sentence)
    if '\ufffd' in text or re.search(r'\(cid:\d+\)', text):
        findings.append('OCR_GARBAGE')
    return findings
