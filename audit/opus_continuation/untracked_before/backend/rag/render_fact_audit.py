"""Re-read rendered artifacts and audit facts within labelled destinations.

The report supplies labels only. Values come from the DOCX/PDF bytes; raw
canonical values, filenames and prompts cannot satisfy a render gate.
"""
import hashlib
import json
from pathlib import Path
import re
from backend.rag.fact_audit import evaluate_ledger

ALIASES = {
    'insured': ('Insured', 'Name of the insured'),
    'insurer': ('Insurer',),
    'policy_no': ('Policy No.', 'Policy Type & No.'),
    'type_of_policy': ('Type of Policy', 'Policy Type & No.'),
    'policy_period': ('Policy Period', 'Period of Insurance'),
    'date_of_loss': ('Date of Loss',),
    'location_of_loss': ('Location of Loss', 'Place of Loss'),
    'fire_loss_location': ('Place of Loss',),
    'affected_items_specification': ('AFFECTED ITEMS / SPECIFICATION',),
    'property_observations': ('Recorded property conditions',),
    'property_context': ('Other recorded property and cargo',),
    'fact_conflicts': ('Material fact conflicts',),
    'fact_confirmations': ('Material facts requiring confirmation',),
    'fire_circumstances': ('Circumstances of Loss',),
    'fire_nature_extent': ('Nature & Extent of Damage',),
    'fire_observations': ('Observations & Findings',),
    'fire_eyewitness': ('Statement of Eyewitness',),
    'ila_occurrence': ('Occurrence of Loss & Observations',),
    'policy_reference_values': ('Recorded policy values — applicability requires confirmation',),
    'policy_excess_inventory': ('All recorded policy excess candidates',),
    'applicable_excess': ('Excess applicability',),
    'claim_bill_amount': ('Claim Bill Amount', 'Formal Claim Amount', 'Formal claim / bill amount', 'Formal claim amount (documentary)', 'Loss claimed'),
    'initial_estimate': ('Initial estimate (documentary)',),
}

def artifact_text(path):
    path = Path(path)
    if path.suffix.lower() == '.docx':
        from docx import Document
        from docx.oxml.ns import qn
        doc = Document(path)
        return '\n'.join(''.join(t.text or '' for t in p.iter(qn('w:t')))
                         for p in doc.element.body.iter(qn('w:p')))
    if path.suffix.lower() == '.pdf':
        import fitz
        with fitz.open(path) as doc:
            return '\n'.join(page.get_text() for page in doc)
    raise ValueError('Unsupported report artifact')

def rendered_fields(report, text):
    labels = {}
    def register(label, key=None):
        if label:
            labels.setdefault(label, set())
            if key:
                labels[label].add(key)
    for key, alternatives in ALIASES.items():
        for label in alternatives:
            register(label, key)
    for title, rows in report.get('sections', {}).items():
        register(title)
        for row in rows:
            register(row.get('label'), row.get('key'))
    for section in (report.get('fire_ila') or {}).get('sections', []):
        register(section.get('title'))
        for row in section.get('rows') or []:
            register(row.get('label'))
    spans = []
    for label, keys in labels.items():
        words = re.findall(r'\w+', label)
        if not words:
            continue
        pattern = r'^[ \t]*(?:\d+[.)]\s*)?'+r'[\W_]+'.join(map(re.escape, words))+r'[^\w\n]*$'
        for match in re.finditer(pattern, text, re.I | re.M):
            spans.append((match.start(), match.end(), keys))
    merged = {}
    for start, end, keys in spans:
        merged.setdefault((start, end), set()).update(keys)
    ordered = []
    for a, b, keys in sorted(((a, b, keys) for (a, b), keys in merged.items()), key=lambda r: (r[0], -r[1])):
        if not any(start <= a and b <= end for start, end, _ in ordered):
            ordered.append((a, b, keys))
    result = {}
    for i, (start, end, keys) in enumerate(ordered):
        stop = ordered[i+1][0] if i+1 < len(ordered) else len(text)
        for key in keys:
            result[key] = result.get(key, '')+'\n'+text[end:stop]
    return result

def audit_artifact(report, path):
    raw = report.get('raw_fields') or {}
    if not raw.get('_canonical_fact_ledger'):
        return None
    ledger = json.loads(raw['_canonical_fact_ledger'])
    text = artifact_text(path)
    values = rendered_fields(report, text)
    result = evaluate_ledger(ledger, raw, 'POST_RENDER', rendered_fields=values,
                            dispositions=json.loads(raw.get('_fact_dispositions') or '[]'))
    result.update(artifact=str(path), sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                  passed=result['unaccounted'] == 0 and result['supported_fields_missing'] == 0)
    Path(str(path)+'.facts.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    return result
