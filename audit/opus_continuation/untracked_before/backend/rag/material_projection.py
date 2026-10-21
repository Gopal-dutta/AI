"""Documentary property conditions and explicit date conflicts, without LLM calls."""
import json
from backend.rag.source_roles import property_evidence


def project(repo, fields):
    conditions, context = [], []
    dates = []
    for source, doc in (repo.get('documents') or {}).items():
        facts = doc.get('fields') or {}
        for row in facts.get('item_quantities') or []:
            if not isinstance(row, dict):
                context.append(str(row)+' ('+source+') — relationship requires confirmation')
                continue
            result = property_evidence(row, doc)
            page = (doc.get('field_pages') or {}).get('item_quantities', '?')
            cite = ' (%s, p%s)' % (source, page)
            if result['relationship'] == 'DAMAGED_PROPERTY':
                values = [str(row[k]) for k in ('condition', 'damage', 'context', 'category') if row.get(k)]
                if values:
                    conditions.append(str(row.get('item') or row.get('name') or '')+': '+'; '.join(values)+cite)
            else:
                context.append(result['relationship']+': '+' | '.join(str(v) for v in row.values() if v is not None)+cite)
        if facts.get('date_of_loss'):
            dates.append((source, facts['date_of_loss'], (doc.get('field_pages') or {}).get('date_of_loss', '?')))
    fields['property_observations'] = '\n'.join(conditions)
    fields['property_context'] = '\n'.join(context)
    from backend.rag.repo_fill import _date_key
    if len({_date_key(v) or str(v) for _, v, _ in dates}) > 1:
        fields['fact_conflicts'] = 'Conflicting incident dates: '+ '; '.join('%s (%s, p%s)' % (v, s, p) for s, v, p in dates)
        from backend.rag.fact_audit import canonical_ledger
        ledger = canonical_ledger(repo, 'Fire' if repo.get('_profile') == 'fire' else 'Engineering')
        decisions = json.loads(fields.get('_fact_dispositions') or '[]')
        decisions = [d for d in decisions if d.get('report_destination') != 'fact_conflicts']
        decisions += [dict(fact_id=f['fact_id'], status='CONFLICT', reason='Conflicting incident dates',
                           report_destination='fact_conflicts') for f in ledger if f['semantic_type'] == 'date_of_loss']
        fields['_fact_dispositions'] = json.dumps(decisions)
    else:
        fields.pop('fact_conflicts', None)


def statement_confirmation(repo, fields):
    """Expose a fidelity-withheld fragment without presenting it as testimony."""
    from backend.rag import statement_fidelity as SF
    from backend.rag.fact_audit import canonical_ledger
    rec = json.loads(fields.get('fire_statement') or '{}')
    if not rec:
        return
    SF.apply(fields, {}, repo)
    rec = json.loads(fields.get('fire_statement') or '{}')
    if (rec.get('fidelity') or {}).get('status') != SF.REQUIRES:
        return
    decisions = json.loads(fields.get('_fact_dispositions') or '[]')
    notes = []
    for fact in canonical_ledger(repo, 'Fire'):
        if fact['semantic_type'].startswith('statement_') and fact['source'] == rec.get('source_document'):
            reason = 'Statement requires source verification'
            notes.append('%s (%s, p%s): %s — %s' % (
                fact['semantic_type'], fact['source'], fact['page'], fact['value'], reason))
            decisions.append(dict(fact_id=fact['fact_id'], status='SAFETY_WITHHELD',
                reason=reason, report_destination='fact_confirmations'))
    if notes:
        fields['fact_confirmations'] = '\n'.join(notes)
        fields['_fact_dispositions'] = json.dumps(decisions)
