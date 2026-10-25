"""Re-read rendered artifacts and audit facts within labelled destinations.

The report supplies labels only. Values come from the DOCX/PDF bytes; raw
canonical values, filenames and prompts cannot satisfy a render gate. Surveyor
surfaces (reconciliation notes, the statement record, candidate lists) are read
from the canonical fields because they are never printed -- and a value the
report deliberately withholds must not appear in the artifact at all.
"""
import hashlib
import json
from pathlib import Path
import re
from backend.rag.fact_audit import evaluate_ledger, gate_summary

# report key -> the printed labels of its destination, every department
ALIASES = {
    'insured': ('Insured', 'Name of the insured'),
    'insurer': ('Insurer',),
    'policy_no': ('Policy No.', 'Policy Type & No.'),
    'type_of_policy': ('Type of Policy', 'Policy Type & No.'),
    'policy_period': ('Policy Period', 'Period of Insurance'),
    'date_of_loss': ('Date of Loss',),
    'location_of_loss': ('Location of Loss', 'Place of Loss'),
    'fire_loss_location': ('Place of Loss',),
    'affected_items_specification': ('AFFECTED ITEMS / SPECIFICATION', 'Affected Items',
                                     'Affected Items Name and Specification', 'Affected Items / Specification'),
    'affected_items_rows': ('AFFECTED ITEMS / SPECIFICATION', 'Affected Items',
                            'Affected Items Name and Specification', 'Affected Items / Specification'),
    'fire_affected_items': ('Affected Items',),
    'fire_circumstances': ('Circumstances of Loss',),
    'fire_nature_extent': ('Nature & Extent of Damage', 'Nature & Extent of Loss'),
    'fire_observations': ('Observations & Findings',),
    'fire_observations_final': ('Observations & Findings',),
    'fire_eyewitness': ('Statement of Eyewitness',),
    'fire_construction': ('Construction',),
    'fire_newspaper_police_report': ('Newspaper Cutting / Police Report',),
    # the Fire purview points (printed 'iii. PLACE (RISK LOCATION):') and STATUS
    'fire_pp_place': ('Place (Risk Location)',),
    'fire_pp_cause': ('Cause of Loss',),
    'fire_status': ('Status',),
    'fire_insured_claim': ("Insured's Claim",),
    'insured_claim': ("Insured's Claim",),
    'ila_occurrence': ('Occurrence of Loss & Observations', 'Occurrence of Loss & Observation'),
    'policy_reference_values': ('Recorded policy values — applicability requires confirmation',),
    'policy_excess_inventory': ('Excess provisions recorded in the policy',),
    'applicable_excess': ('Applicable excess', 'Excess'),
    'policy_excess': ('Policy Excess', 'Excess'),
    'fire_excess_rows': ('Excess',),
    'si_ai_rows': ('Sum Insured',),
    'sum_insured_table': ('Sum Insured',),
    'fire_si_rows': ('Sum Insured',),
    'fire_total_sum_insured': ('Total Sum Insured',),
    'claim_bill_amount': ('Claim Bill Amount', 'Formal Claim Amount', 'Formal claim / bill amount',
                          'Formal claim amount (documentary)'),
    # the Fire ILA's LOSS CLAIMED row prints the case record's estimated loss
    'md_intimated_loss': ('Estimated Loss (as intimated)', 'Intimated Loss Amount', 'Intimated loss (documentary)',
                          'Loss claimed'),
    'initial_estimate': ('Initial estimate (documentary)',),
    'repair_estimate': ("Repairer's estimate (documentary)",),
    # Marine cargo shipment particulars (report_schema.SECTION_SHIPMENT)
    'consignor': ('Consignor',), 'consignee': ('Consignee',), 'transporter': ('Carrier',),
    'lr_no': ('Consignment note (GR / LR)',), 'lr_date': ('Consignment note date',),
    'vehicle_no': ('Vehicle',), 'invoice_no': ('Invoice No.',), 'invoice_date': ('Invoice date',),
    'consignment_value': ('Consignment value',), 'cargo_description': ('Cargo description',),
    'transit_from': ('Transit from',), 'transit_to': ('Transit to',),
    'cargo_condition': ('Cargo condition (as recorded)',), 'shortage_details': ('Shortage (as recorded)',),
    'salvage_details': ('Salvage',),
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
    """{report key: the artifact text printed under that key's label(s)} -- the
    span from a label line to the next label line."""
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
        # a label alone on its line; a label of two or more words may also carry
        # its value on the same line (a PDF table row with a short value)
        tail = r'(?:[^\w\n]*$|[^\w\n]*?[ \t]+(?=\S))' if len(words) >= 2 else r'[^\w\n]*$'
        # numbered '9.' / '12)' or a roman purview point 'iii.'
        pattern = r'^[ \t]*(?:(?:\d+|[ivxlc]+)[.)]\s*)?' + r'[\W_]+'.join(map(re.escape, words)) + tail
        for match in re.finditer(pattern, text, re.I | re.M):
            # A wrapped value such as "warehouse wiring (sum\ninsured)" is
            # not an INSURED heading. Its unmatched closing parenthesis belongs
            # to the preceding line; do not split the destination at that value.
            matched = match.group()
            if matched.count(')') > matched.count('(') and not re.match(r'\s*\d+\)', matched):
                continue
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
        stop = ordered[i + 1][0] if i + 1 < len(ordered) else len(text)
        for key in keys:
            result[key] = result.get(key, '') + '\n' + text[end:stop]
    return result


def audit_artifact(report, path):
    """The POST_RENDER gate of one rendered file, beside it as <file>.facts.json.
    Telemetry: never raises into the renderer."""
    try:
        raw = report.get('raw_fields') or {}
        if not raw.get('_canonical_fact_ledger'):
            return None
        ledger = json.loads(raw['_canonical_fact_ledger'])
        text = artifact_text(path)
        values = rendered_fields(report, text)
        result = evaluate_ledger(ledger, raw, 'POST_RENDER', rendered_fields=values, artifact_text=text,
                                 dispositions=json.loads(raw.get('_fact_dispositions') or '[]'))
        result.update(artifact=str(path), sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                      passed=result['unaccounted'] == 0 and result['supported_fields_missing'] == 0)
        Path(str(path) + '.facts.json').write_text(json.dumps(gate_summary(result) | {
            'facts': [{k: f.get(k) for k in ('fact_id', 'semantic_type', 'source', 'status', 'disposition')}
                      for f in result['facts']]}, indent=2, ensure_ascii=False), encoding='utf-8')
        return result
    except Exception:                       # telemetry never blocks a download
        return None
