"""Source clauses must survive even an empty scripted policy extraction."""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.policy_engine.excess import extract_candidates
from backend.policy_engine import extract as EX

checks = 0
def ck(value, message):
    global checks
    checks += 1
    assert value, message

fixtures = [
    ('Excess: 5% of claim subject to minimum INR 10,000', '5', 'INR 10,000', None),
    ('Deductible: CHF 750', None, None, 'CHF 750'),
    ('Excess: 2% or KWD 300 whichever is higher', '2', 'KWD 300', None),
    ('Excess: 3% minimum EUR 200 maximum EUR 900', '3', 'EUR 200', None),
    ('BI time excess: 72 hours', None, None, None),
]
for text, pct, minimum, fixed in fixtures:
    rows = extract_candidates('policy.txt', [{'page': 3, 'text': 'Section I - Machinery\n'+text}])
    ck(len(rows) == 1, text)
    row = rows[0]
    ck(row['percentage'] == pct and row['minimum'] == minimum and row['fixed_amount'] == fixed, row)
    ck(row['page'] == 3 and row['policy_section'] == 'Section I - Machinery', row)
    ck(row['applicability_state'] == 'REQUIRES_CONFIRMATION', row)

text = '''POLICY SCHEDULE
Policy No: SYN-EXCESS
Section I - Material Damage
Excesses
AOG: 5% subject to minimum INR 10000
Non-AOG: INR 5000
Laden reefer: 2% subject to minimum USD 900
Section II - Liability
Third-party excess: INR 5000
General excess: INR 5000
'''
rows = extract_candidates('policy.txt', [{'page': 1, 'text': text}])
ck(len(rows) == 5, rows)
ck(len({r['candidate_id'] for r in rows}) == 5, 'identity includes section and source span')
ck(rows[0]['peril'] == 'AOG' and rows[1]['peril'] == 'Non-AOG', rows)
def empty(prompt, *args, **kw):
    import re
    return json.dumps({'units_completed': re.findall(r'\[UNIT ([^\]]+)\]', prompt)}), True
# Native extraction admission is allowed to fail; independently located candidates must remain.
read = EX.read_document('policy.txt', [{'page_no': 1, 'text': text}], empty)
ck(len(read.policy.policy_excess_candidates) == 5, 'provider omission erased source candidates')
roundtrip = EX.DocumentRead.from_dict(read.to_dict())
ck(roundtrip.policy.policy_excess_candidates == read.policy.policy_excess_candidates, 'model roundtrip')
flat, pages = EX.legacy_fields(read)
ck(len(flat['policy_structure']['policy_excess_candidates']) == 5, 'legacy projection loses inventory')

for label in ('Testing', 'Storage', 'Erection', 'Maintenance', 'Machinery breakdown', 'Theft', 'Transit', 'Marine'):
    rows = extract_candidates('policy.txt', [{'page': 2, 'text': 'Excesses\n'+label+': 5% subject to minimum INR 600'}])
    ck(len(rows) == 1 and label.casefold() in rows[0]['condition'].casefold(), label)
rows = extract_candidates('policy.txt', [{'page': 1, 'text': 'Section I\nExcess: CHF 750\nSection II\nExcess: CHF 750'}])
ck(len(rows) == 2 and rows[0]['candidate_id'] != rows[1]['candidate_id'], 'same wording in two sections')
rows = extract_candidates('policy.txt', [{'page': 1, 'text': 'Excess table\nPeril | Percentage | Minimum | Maximum\nTheft | 5% | CHF 500 | CHF 2000'}])
ck(len(rows) == 1 and rows[0]['minimum'] == 'CHF 500' and rows[0]['maximum'] == 'CHF 2000', rows)
rows = extract_candidates('endorsement.txt', [{'page': 4, 'text': 'Section I\nEndorsement replaces schedule excess: EUR 600'}])
ck(len(rows) == 1 and 'replaces' in rows[0]['condition'], 'endorsement retained without assuming effective scope')
for wording in ('Excess: Nil', 'Deductible: waived', 'Excess: As per annexure 4'):
    ck(len(extract_candidates('p.txt', [{'page': 1, 'text': wording}])) == 1, 'non-numeric clause retained')
rows = extract_candidates('p.txt', [{'page': 1, 'text': 'Excesses\nAOG: INR 500'},
                                   {'page': 2, 'text': 'Non-AOG: INR 200\nPremium: INR 700\nSum insured: INR 80000'}])
ck(len(rows) == 2 and rows[1]['page'] == 2, 'continued table preserves original page and excludes premium/SI')
html = '<table><tr><th>Section</th><th>Interest</th><th>Peril</th><th>Excess</th></tr><tr><td>I</td><td>Motor</td><td>Theft</td><td>CHF 500</td></tr><tr><td>II</td><td>Transformer</td><td>General</td><td>CHF 500</td></tr></table>'
rows = extract_candidates('p.txt', [{'page': 1, 'text': html}])
ck(len(rows) == 2 and rows[0]['interest'] == 'Motor' and rows[1]['policy_section'] == 'II', rows)
rows = extract_candidates('p.txt', [{'page': 1, 'text': 'Section I\nItem: Generator 22\nExcess: 5 per cent subject to minimum 500'}])
ck(rows[0]['interest'] == 'Generator 22' and rows[0]['percentage'] == '5' and rows[0]['minimum'] == '500', rows)
from backend.rag.doc_repo import _merge_policy_structure
merged = _merge_policy_structure({}, {'excess': [dict(section='I', claim_type='General', text='CHF 500'),
                                                dict(section='II', claim_type='General', text='CHF 500')]})
ck(len(merged['excess']) == 2, 'legacy merge retains identical amounts across sections')
from backend.policy_engine.adapter import convert_v1
repo = {'documents': {'p.txt': {'doc_type': 'POLICY'}, 'e.txt': {'doc_type': 'ENDORSEMENT'}},
        'doc_types': {'p.txt': 'POLICY', 'e.txt': 'ENDORSEMENT'}}
converted = convert_v1(repo, {'p.txt': [{'page_no': 1, 'text': 'POLICY SCHEDULE\nExcess: CHF 500'}],
                             'e.txt': [{'page_no': 2, 'text': 'ENDORSEMENT\nReplaces the schedule excess: CHF 700'}]})
ck(len(converted.policy.policy_excess_candidates) == 2, 'superseded source remains in canonical model')
ck(all(r['applicability_state'] == 'REQUIRES_CONFIRMATION' for r in converted.policy.policy_excess_candidates), 'endorsement effect not assumed')
print(f'{checks} checks, 0 failed')
