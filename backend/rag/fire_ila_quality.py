"""Fire ILA-only automatic drafting safeguards and deterministic review signals.

No extraction, provider calls, factual completion or persistence. Original raw
evidence and surveyor edits remain intact. Findings use the existing release gate.
"""
from __future__ import annotations

import copy
import json
import re


def _object(value, default):
    if isinstance(value, type(default)):
        return value
    try:
        parsed = json.loads(value or '')
        return parsed if isinstance(parsed, type(default)) else default
    except (ValueError, TypeError):
        return default


def verified_survey(raw, chronology=None):
    """A semantic conformity answer alone does not verify physical attendance."""
    survey = _object(raw.get('_fire_evidence_package'), {}).get('survey') or {}
    return survey.get('our_observation_allowed') is True and 'date_of_survey' not in (chronology or {})


def prepare(sections, raw, protected=(), chronology=None):
    """Refine only known automatic prose. Never rewrite testimony or policy text."""
    sections = copy.deepcopy(sections)
    protected = set(protected)
    package = _object(raw.get('_fire_evidence_package'), {})
    survey = package.get('survey') or {}
    limited = (not package or not survey or bool(chronology and 'date_of_survey' in chronology)
               or ('our_observation_allowed' in survey and not survey['our_observation_allowed']))
    changes = []
    for section in sections:
        key = section.get('key')
        if key in protected:
            continue
        before = copy.deepcopy(section)
        if key == 'preamble' and limited:
            # Keep the instruction/date paragraph. An API date and uploaded
            # photographs do not establish a physical visit, photography by us,
            # a meeting with the insured or a discussion of requirements.
            paragraphs = list(section.get('paras') or [])
            if paragraphs:
                if not (chronology and 'date_of_survey' in chronology):
                    date = str(raw.get('date_of_survey') or '').strip()
                    instruction = re.match(r'^(Pursuant to the instructions[^,]*,\s*)', paragraphs[0])
                    prefix = instruction.group(1) if instruction else ''
                    attendance = ('The case record lists the survey date as %s. '
                                     'The nature and scope of attendance require surveyor confirmation.' % date
                                     if date else 'Survey attendance and its scope require surveyor confirmation.')
                    paragraphs[0] = prefix + (attendance[:1].lower() + attendance[1:] if prefix else attendance)
                site = str(raw.get('fire_survey_location') or '').strip()
                if site and site.casefold() not in paragraphs[0].casefold():
                    paragraphs[0] += ' The recorded survey location is %s.' % site.rstrip('.')
                paragraphs = [paragraphs[0],
                    'This preliminary advice is based on the available claim records. '
                    'The observations and outstanding matters are set out below.']
                section['paras'] = paragraphs
        if key == 'provision' and limited:
            section['paras'] = [p.replace('Based on our physical inspection and preliminary verification, ',
                                          'On the information presently available, ')
                                for p in section.get('paras') or []]
        if key == 'status':
            # An LOR date establishes correspondence, not that every document
            # remains outstanding. Do not manufacture a fresh document request.
            from backend.rag.fire_ila_fields import missing
            from backend.api.report import _parse_dmy, _fire_date
            lor = raw.get('lor_date')
            if missing(lor) or not _parse_dmy(lor):
                section['paras'] = ['The issue date of the List of Requirements (LOR) and the status of '
                                    'outstanding submissions require confirmation.']
            else:
                section['paras'] = ['The case record gives the List of Requirements (LOR) date as %s. '
                                    'The current status of outstanding submissions requires confirmation.' % _fire_date(lor)]
            if str(raw.get('documents_collected') or '').strip():
                section['paras'].append('Documents are recorded as received. Their completeness and any '
                                        'remaining requirements need to be checked against the claim record.')
        # An uploaded source is not automatically an enclosure to this ILA.
        # Remove only the generator's exact attachment annotation, not formal
        # policy references, quotations, or the source fact preceding it.
        if key in ('about', 'circumstances', 'nature', 'observations'):
            slot = 'items' if section.get('kind') == 'bullets' else 'paras'
            def clean(text):
                text = re.sub(r'\s+attached as\s+\(Annexure:\s*[^()]+\)', '', text, flags=re.I)
                text = re.sub(r',\s*([.;])', r'\1', text)
                text = text.replace('The inspection transcription is unreliable, so this condition cannot be presented as our verified physical observation.',
                    'The recorded condition requires verification against the inspection record before it can be treated as a confirmed physical finding.')
                text = text.replace('The joint inspection report and minutes have unreliable transcriptions, so we cannot state an independent physical finding from them.',
                    'The inspection and meeting records require source verification before independent physical findings can be confirmed.')
                text = text.replace('The meeting minutes give a different date, reporting ',
                                    'The meeting minutes report ')
                text = re.sub(r"According to the written statement on record, (the [^\n.!?]{1,100}[’']s written statement reports that )",
                              lambda m: m[1][:1].upper()+m[1][1:], text, flags=re.I)
                return text
            section[slot] = [clean(p) for p in section.get(slot) or []]
            if key == 'circumstances' and chronology and 'date_of_loss' in chronology:
                from backend.api.report import _fire_date, _fire_date_list
                recorded = _fire_date(raw.get('date_of_loss'))
                dates = set(_fire_date_list(' '.join(section[slot])))
                if recorded and not set(_fire_date_list(recorded)) <= dates:
                    section[slot][0:0] = ['The case record gives the loss date as %s; documentary date readings differ and require reconciliation.' % recorded]
            if key == 'observations' and limited:
                # Qualify only recognisable automatic attendance introductions.
                # Preserve the recorded date/place/person text; do not turn an
                # unreliable or conflicting account into our physical finding.
                def attendance(text):
                    text = re.sub(r'^Our survey is recorded for\b', 'The case record lists the survey for', text)
                    text = re.sub(r'^During our survey on (.+?), we recorded\b',
                                  r'The available records for the survey dated \1 describe', text)
                    text = re.sub(r'^We surveyed the loss location at (.+?) on (\d{2}-\d{2}-\d{4})\.',
                                  r'The recorded survey details give the location as \1 and the date as \2; attendance requires confirmation.', text)
                    text = re.sub(r'^The survey was conducted at (.+?)\.',
                                  r'The recorded survey account describes attendance at \1; these details require source verification.', text)
                    return text
                section[slot] = [attendance(p) for p in section[slot]]
            if key == 'nature' and slot == 'paras':
                # A change from the recorded findings to the insured's account
                # or safe-stock list is a new evidential topic, not a word quota.
                section[slot] = [part.strip() for p in section[slot]
                                 for part in re.split(r'(?<=\.)\s+(?=The insured (?:reported that|listed approximately))', p)
                                 if part.strip()]
        if section != before:
            changes.append(key)
    return sections, changes


def findings(sections, rows, raw, chronology=None, protected=()):
    """Add evidence-linked review items; never silently resolve or remove facts."""
    out = []
    def add(code, section, detail, text='', values=(), evidence=(), severity='major'):
        out.append(dict(code=code,section=section,severity=severity,
            category='Fire ILA factual and drafting review',detail=detail,text=text,
            values=list(values),evidence=list(evidence),
            action='Verify the source evidence and correct the report or record an attributed review before final issue.'))
    facts = _object(raw.get('_event_facts'), [])
    from backend.api.report import _parse_dmy
    if 'status' not in protected and not _parse_dmy(raw.get('lor_date')):
        add('LOR_STATUS_UNVERIFIED','status',
            'The LOR issue date and submission status are not established. Qualifying the wording does not resolve this outstanding requirement.')
    package = _object(raw.get('_fire_evidence_package'), {})
    if not package:
        add('SURVEY_EVIDENCE_NOT_ESTABLISHED','preamble',
            'No retained survey evidence package is available to verify the automatic attendance narrative. Review the original survey records before final issue.')
    survey = package.get('survey') or {}
    if package and (not survey.get('our_observation_allowed') or 'date_of_survey' in (chronology or {})):
        add('SURVEY_ATTENDANCE_SOURCE_REVIEW', 'observations',
            'Recorded attendance details require verification: survey evidence is unreliable or the recorded and documentary survey dates conflict. Qualified wording is not verification.',
            evidence=survey.get('records') or [])
    for key, line in (chronology or {}).items():
        evidence=[dict(document=f.get('source'),page=f.get('pages'),label='recorded event')
                  for f in facts if isinstance(f,dict) and f.get('field')==key and f.get('source')]
        add('API_DOCUMENT_DATE_DISCREPANCY','observations',
            'The API date and documentary event dates require reconciliation; the API value remains displayed.',
            line,[str(raw.get(key) or '')],evidence)
    seen = set()
    for row in rows or []:
        from backend.rag.source_roles import property_evidence
        if property_evidence(row, {'fields': {}})['relationship'] == 'UNAFFECTED_PROPERTY':
            add('UNAFFECTED_ITEM_IN_MANUAL_TABLE', 'affected items',
                'The table includes property explicitly recorded as sound or unaffected. The manual row is preserved for correction by the surveyor.',
                str(row.get('item') or ''), severity='critical')
        signature=tuple(re.sub(r'\s+',' ',str(row.get(k) or '')).strip().casefold()
                        for k in ('item','specification','quantity','unit','condition','location'))
        if signature[0] and signature in seen:
            add('DUPLICATE_AFFECTED_ITEM_REVIEW','affected items',
                'An identical affected-item row is repeated. Confirm whether it is a duplicate or a distinct asset; quantities were not added or removed.',
                ' | '.join(signature), evidence=[dict(document=row.get('source_document'),page=row.get('source_page'))])
        seen.add(signature)
    by_key={s.get('key'):s for s in sections if isinstance(s,dict)}
    for key in ('about','circumstances','nature','observations','purview','insured_claim','status'):
        section=by_key.get(key)
        if section is None:
            add('REQUIRED_ILA_SECTION_MISSING',key,'A major Fire ILA section is hidden or absent; an intentional omission requires review.')
    # Exact repeated paragraphs are a review signal only: identical assets or
    # deliberate surveyor wording must not be silently collapsed.
    for key,section in by_key.items():
        if key in ('statement','purview','declaration'):
            continue
        texts=section.get('items') or section.get('paras') or []
        unique=set()
        for text in texts:
            norm=re.sub(r'\s+',' ',str(text)).strip().casefold()
            if len(norm)>45 and norm in unique:
                add('REPEATED_ILA_PARAGRAPH',key,'An identical narrative paragraph is repeated.',str(text))
            unique.add(norm)
    return out
