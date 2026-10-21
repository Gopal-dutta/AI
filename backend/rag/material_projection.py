"""Documentary property relationships, without a model call (COMMON, every profile).

Only DAMAGED_PROPERTY rows become affected items (repo_fill.pick_loss_item_list).
Every other recorded row keeps its own relationship (source_roles.property_evidence):
  * a Marine cargo report states the cargo's recorded condition and any shortage
    in its own shipment fields (cargo_condition, shortage_details) -- a shortage
    is a shortage, never physical damage;
  * any other report never prints such a row as affected property: each one is
    named to the surveyor (PROPERTY_NOT_AFFECTED in _coverage_notes -- the
    Builder's reconciliation panel, never the client's report).
Nothing is inferred: the row's own name, quantity and condition, as recorded.
"""
from backend.rag.source_roles import property_evidence

NOTE_TAG = 'PROPERTY_NOT_AFFECTED'
MARINE_KEYS = ('cargo_condition', 'shortage_details')
# client-printed keys an earlier build of this module wrote; never written now
_RETIRED_KEYS = ('property_observations', 'property_context', 'fact_conflicts', 'fact_confirmations')
_CARGO = ('CARGO_CONTENT', 'TALLY', 'UNAFFECTED_PROPERTY')


def row_text(row):
    """'Cargo cartons — 20 Nos. (Intact)' from the row's own recorded values."""
    name = str(row.get('item') or row.get('name') or row.get('description') or '').strip()
    qty = ' '.join(str(row.get(k) or '').strip() for k in ('quantity', 'unit')).strip()
    state = '; '.join(dict.fromkeys(str(row.get(k)).strip() for k in ('condition', 'damage', 'category')
                                    if str(row.get(k) or '').strip()))
    text = f'{name} — {qty}' if name and qty else (name or qty)
    return f'{text} ({state})' if state and text else (text or state)


def relationships(repo):
    """[(source, row, relationship, reason)] of every recorded item row."""
    out = []
    for source, doc in sorted((repo.get('documents') or {}).items()):
        for row in (doc.get('fields') or {}).get('item_quantities') or []:
            if isinstance(row, dict):
                ev = property_evidence(row, doc)
                out.append((source, row, ev['relationship'], ev['reason']))
            elif str(row).strip():
                out.append((source, {'item': str(row).strip()}, 'REFERENCE_ONLY',
                            'unsupported item row structure'))
    return out


def _protected(prov, key):
    return str((prov.get(key) or {}).get('source') or '') in ('manual', 'api', 'website_api')


def project(repo, fields, prov=None, *, marine=False):
    """Write the shipment fields (Marine) and the surveyor notes for every
    recorded row that is not affected property. Mutates `fields` / `prov`."""
    from backend.rag.repo_fill import dedupe_notes
    prov = prov if prov is not None else {}
    shortage, cargo, notes = [], [], []
    for source, row, rel, reason in relationships(repo):
        if rel in ('DAMAGED_PROPERTY', 'GROUP_PARENT'):     # a parent prints as its parts' group heading
            continue
        text = row_text(row).replace(';', ',')
        if marine and rel == 'SHORTAGE':
            shortage.append(text)
        elif marine and rel in _CARGO:
            cargo.append(text)
        else:
            notes.append(f'{NOTE_TAG}: {source} records {text} - {rel.replace("_", " ").lower()}, '
                         f'{reason.replace(";", ",")} - not listed as an affected item')
    for key, lines in (('shortage_details', shortage), ('cargo_condition', cargo)):
        if _protected(prov, key):
            continue
        if lines:
            fields[key] = '\n'.join(dict.fromkeys(lines))
            prov[key] = {'source': 'repo:property_evidence', 'status': 'RECORDED_IN_DOCUMENT'}
        else:
            fields.pop(key, None)
            prov.pop(key, None)
    kept = [n.strip() for n in str(fields.get('_coverage_notes') or '').split(';')
            if n.strip() and not n.strip().startswith(NOTE_TAG)]
    merged = dedupe_notes(kept + notes)
    if merged:
        fields['_coverage_notes'] = '; '.join(merged)
    else:
        fields.pop('_coverage_notes', None)
    for key in _RETIRED_KEYS:
        if not _protected(prov, key):
            fields.pop(key, None)
            prov.pop(key, None)
