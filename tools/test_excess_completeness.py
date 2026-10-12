"""Every excess / deductible clause a contract prints survives as a source candidate.

The deterministic inventory (backend/policy_engine/excess.py) is read from the page
text whatever a semantic reader returned, in every page shape the corpus holds:
one line per printed line (native PDF / OCR), a flattened text layer + [TABLE]
blocks with wrapped cells, OCR markup tables. It is conservative: limits, sums
insured, identifiers, page furniture, 'in excess of' and a flattened column header
never become a candidate. Applicability is never decided here.

    venv\\Scripts\\python.exe tools\\test_excess_completeness.py

Offline; no provider call (the native read below is answered by a local fake that
completes every unit and returns no record). POLICY_EXCESS_CORPUS=0 skips the
read-only sweep over the stored OCR cache.
"""
import glob
import json
import os
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.policy_engine.excess import extract_candidates, candidates_for, contract_names
from backend.policy_engine import extract as EX

checks = 0


def ck(value, message):
    global checks
    checks += 1
    assert value, message


def conds(rows):
    return [r['condition'] for r in rows]


# ── A. one clause per line: values, sections, applicability ─────────────────
fixtures = [
    ('Excess: 5% of claim subject to minimum INR 10,000', '5', 'INR 10,000', None),
    ('Deductible: CHF 750', None, None, 'CHF 750'),
    ('Excess: 2% or KWD 300 whichever is higher', '2', 'KWD 300', None),
    ('Excess: 3% minimum EUR 200 maximum EUR 900', '3', 'EUR 200', None),
    ('BI time excess: 72 hours', None, None, None),
]
for text, pct, minimum, fixed in fixtures:
    rows = extract_candidates('policy.txt', [{'page': 3, 'text': 'Section I - Machinery\n' + text}])
    ck(len(rows) == 1, text)
    row = rows[0]
    ck(row['percentage'] == pct and row['minimum'] == minimum and row['fixed_amount'] == fixed, row)
    ck(row['page'] == 3 and row['policy_section'] == 'Section I - Machinery', row)
    ck(row['applicability_state'] == 'REQUIRES_CONFIRMATION', row)
rows = extract_candidates('p.txt', [{'page': 1, 'text': 'Excess: 3% minimum EUR 200 maximum EUR 900'}])
ck(rows[0]['maximum'] == 'EUR 900', 'maximum kept')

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
ck(rows[2]['interest'] and 'reefer' in rows[2]['interest'].lower(), 'a named interest is kept')
ck([r['section_ref'] for r in rows] == ['Section I'] * 3 + ['Section II'] * 2, 'section per candidate')

for label in ('Testing', 'Storage', 'Erection', 'Maintenance', 'Machinery breakdown', 'Theft', 'Transit', 'Marine'):
    rows = extract_candidates('policy.txt', [{'page': 2, 'text': 'Excesses\n' + label + ': 5% subject to minimum INR 600'}])
    ck(len(rows) == 1 and label.casefold() in rows[0]['condition'].casefold(), label)
rows = extract_candidates('policy.txt', [{'page': 1, 'text': 'Section I\nExcess: CHF 750\nSection II\nExcess: CHF 750'}])
ck(len(rows) == 2 and rows[0]['candidate_id'] != rows[1]['candidate_id'], 'same wording in two sections')
rows = extract_candidates('policy.txt', [{'page': 1, 'text': 'Excess table\nPeril | Percentage | Minimum | Maximum\nTheft | 5% | CHF 500 | CHF 2000'}])
ck(len(rows) == 1 and rows[0]['minimum'] == 'CHF 500' and rows[0]['maximum'] == 'CHF 2000', rows)
rows = extract_candidates('endorsement.txt', [{'page': 4, 'text': 'Section I\nEndorsement replaces schedule excess: EUR 600'}])
ck(len(rows) == 1 and 'replaces' in rows[0]['condition'], 'endorsement retained without assuming effective scope')
for wording in ('Excess: Nil', 'Deductible: waived', 'Excess: As per annexure 4'):
    ck(len(extract_candidates('p.txt', [{'page': 1, 'text': wording}])) == 1, 'non-numeric clause retained: ' + wording)
rows = extract_candidates('p.txt', [{'page': 1, 'text': 'Excesses\nAOG: INR 500'},
                                   {'page': 2, 'text': 'Non-AOG: INR 200\nPremium: INR 700\nSum insured: INR 80000'}])
ck(len(rows) == 2 and rows[1]['page'] == 2, 'continued block preserves its page and excludes premium / SI')
html = ('<table><tr><th>Section</th><th>Interest</th><th>Peril</th><th>Excess</th></tr><tr><td>I</td><td>Motor</td>'
        '<td>Theft</td><td>CHF 500</td></tr><tr><td>II</td><td>Transformer</td><td>General</td><td>CHF 500</td></tr></table>')
rows = extract_candidates('p.txt', [{'page': 1, 'text': html}])
ck(len(rows) == 2 and rows[0]['interest'] == 'Motor' and rows[1]['policy_section'] == 'II', rows)
rows = extract_candidates('p.txt', [{'page': 1, 'text': 'Section I\nItem: Generator 22\nExcess: 5 per cent subject to minimum 500'}])
ck(rows[0]['interest'] == 'Generator 22' and rows[0]['percentage'] == '5' and rows[0]['minimum'] == '500', rows)
rows = extract_candidates('p.txt', [{'page': 1, 'text': 'Excess: 10% of claim amount subject to\nminimum of ` 25,000/-'}])
ck(len(rows) == 1 and '₹' in rows[0]['condition'] and '`' not in rows[0]['condition'], 'rupee font glyph')

# ── B. the native-PDF shape: dashed section headings, limits beside the excess ──
# (the shape of a real terminal-operator policy: five clauses under two sections,
# a flattened summary table naming an Excess column, page furniture between pages)
furniture = ('Business Source: 910000\n154300000000000099\nOffice Code: 154300\nContact Number: 9800000000\n'
             'GSTIN: 19AAACX0000X1Z0 Customer Care Toll Free Number:1800\nPrinted on 01/01/2026 by ID: 100 Page no: %d')
native = [
    {'page': 1, 'text': ('Location Covered: SYNTHETIC TERMINAL, 3RD FLOOR\nSL. Sum Insured / Limit of\n'
                         'Perils Covered Property/Event Covered Excess\nNo Indemnity\n'
                         'Total Asset Value under Sec III - INR 29,00,00,000 but\nliability is limited to Rs.5,00,00,000/-\n'
                         '1 for AOA/AOY; Physical damage to 5,00,00,000.00 0.00\n' + furniture % 1)},
    {'page': 2, 'text': ((furniture % 2) + '\nSl No: 01\nChassis: 2066 172700\nEngine: 2024031400\nYOM: 2026\nSI: 39,157,800.00\n'
     '--- Sec I: Physical damage to Handling Equipment within confines of the terminal ---\n'
     'Total Asset Value under Sec III: INR 29,00,00,000 (Liability is limited to Rs. 5,00,00,000/- for AOA/AOY)\n'
     '--- Excess under Sec I ---\n'
     '- AOG perils: 5% of claim amount subject to min. Rs. 1,00,000\n'
     '- Other than AOG: Rs. 50,000\n'
     '--- Sec II: Third Party Liability ---\n'
     'Top Location SI: 149,00,00,000 (Loss limit: Rs. 30,00,00,000)\nLocations:\n1. CFS ONE, Dock Road - 700000\n'
     'CFS ONE - Rs. 149,00,00,000/- per year\n- Fire extension Liability: INR 3,00,00,000\n'
     '--- Excess under Sec II ---\n'
     '- Environment pollution: 5% of claim amount subject to min. Rs. 1,00,000\n'
     '- Laden Reefer Container: 5% of claim amount subject to min. Rs. 1,00,000\n'
     '- Other than above: Rs. 50,000\n'
     'It covers liability of Cargo & Containers due to any perils arising out of contractual liability.\n'
     '- No. of Containers - 14000\n- Maximum value of the Single empty Container - 250000\n')},
]
rows = extract_candidates('schedule.pdf', native)
ck(len(rows) == 5, ('native shape: exactly the five printed clauses', conds(rows)))
ck([r['section_ref'] for r in rows] == ['Sec I', 'Sec I', 'Sec II', 'Sec II', 'Sec II'], [r['section_ref'] for r in rows])
ck([r['peril'] for r in rows[:2]] == ['AOG', 'Non-AOG'], 'AOG / other than AOG')
ck(rows[0]['percentage'] == '5' and rows[0]['minimum'] == 'Rs. 1,00,000' and rows[1]['fixed_amount'] == 'Rs. 50,000', rows[:2])
ck(rows[3]['interest'] == 'Laden Reefer Container' and rows[3]['minimum'] == 'Rs. 1,00,000', rows[3])
ck(not [c for c in conds(rows) if re.search(r'Limit|SI:|Location|Chassis|Contact|GSTIN|Containers -', c)],
   'no limit / sum insured / identifier / furniture candidate')

# ── C. the text-layer shape: one flattened line + [TABLE] blocks with wrapped cells ──
flat = ('Policy No. : SYN/0001 Document generated at 01/01/2026 Sl. No. Limit of Indemnity Excess 1 Up to 10% of SI 0 '
        '11. Loss minimisation expenses Sl. No. Limit of Indemnity Excess 1 0 0 14. Design Defect Cover Sl. No. Limit '
        'of Indemnity Excess 1 DE-4 wording 5 times AOG excess Section II - Third Party Liability : Limit of Indemnity '
        'Sl. No. For any one accident 1 250000000 EXCESS for Section I and II : Sl. No. For Storage & Erection Claims '
        'For Testing Period Claims For Acts of God Claims For Fire / Explosion Claims Terrorism 1 5 % of the claim '
        'amount subject to a minimum of ` 75000 5 % of the claim amount subject to a minimum of ` 200000 10 % of the '
        'claim amount subject to a minimum of testing period excess & a maximum of ` 5 Crores 10% of the claim amount '
        'subject to a minimum of testing period excess & a maximum of ` 2 Crores 0.5 % of Total Sum Insured subject '
        'to minimum of ` 1,00,000/-for each and every claim ' + 'filler text without figures ' * 3)
tables = '''
[TABLE]
10. Automatic Reinstatement clause |  |
Sl. No. | Limit of Indemnity | Excess
1 | Up to 10% of SI | 0
[/TABLE]

[TABLE]
14. Design Defect Cover |  |
Sl. No. | Limit of Indemnity | Excess
1 | DE-4 wording | 5 times AOG excess
[/TABLE]

[TABLE]
Section II - Third Party Liability : |  |  |
Sl. No. | For any one accident | For all accidents during the period | Any One Person
1 | 250000000 | 250000000 | 250000000
[/TABLE]

[TABLE]
EXCESS for Section I and II : |  |  |  |  |
Sl. No. | For Storage &
Erection Claims | For Testing Period
Claims | For Acts of God
Claims | For Fire / Explosion
Claims | Terrorism
1 | 5 % of the claim
amount subject to a
minimum of ` 75000 | 5 % of the claim
amount subject to a
minimum of ` 200000 | 10 % of the claim
amount subject to a
minimum of testing
period excess & a
maximum of ` 5
Crores | 10% of the claim
amount subject to a
minimum of testing
period excess & a
maximum of ` 2
Crores | 0.5 % of Total Sum
Insured subject to
minimum of `
1,00,000/-for each
and every claim
[/TABLE]
'''
rows = extract_candidates('ear.pdf', [{'page': 4, 'text': flat + '\n' + tables}])
labels = [r['label'] for r in rows]
ck(len(rows) == 6, ('table shape: five categories + the design defect multiple, no flattened duplicate', conds(rows)))
ck(labels[0] == 'Design Defect Cover' and rows[0]['condition'] == 'Design Defect Cover: 5 times AOG excess', rows[0])
ck(labels[1:] == ['For Storage & Erection Claims', 'For Testing Period Claims', 'For Acts of God Claims',
                  'For Fire / Explosion Claims', 'Terrorism'], labels)
ck(rows[1]['percentage'] == '5' and rows[1]['minimum'] == '₹ 75000', rows[1])
ck(rows[5]['minimum'] == '₹ 1,00,000/-', rows[5])
ck(not [c for c in conds(rows) if re.search(r'Up to 10% of SI|250000000|Reinstatement', c)],
   'a limit cell / zero-excess add-on row / limit table is never a candidate')

# ── D. a flattened package schedule: section-wise deductibles without the label ──
schedule = ('Location wise Clauses/Warranties etc.: Deductibles Section I : Standard Fire and Special Perils '
            '( As per Synthetic Package Policy) The following first amounts as applicable of each and every loss '
            'shall be borne by the Insured: SECTION I - Fire & Allied Perils Insurance: Excess of ₹ 5,000 for each '
            'claim SECTION II - Business Interruption: Not Applicable SECTION III - Machinery Breakdown: For Glass '
            'Lined Vessels 10% of sum insured for each and every occurrence. For Furnace Transformers 2% of Sum insured '
            'subject to minimum Rs. 2,500/- for each and every occurrence. For all other items 1% of Sum Insured subject '
            'to a minimum of Rs. 2,500/- for each and every occurrence. SECTION V - Burglary Insurance: 5% of the claim '
            'amount subject to minimum of Rs.5,000/-for each and every occurrence. SECTION VI - Money Insurance: 5% of '
            'the claim amount subject to minimum of Rs.5,000/-for each and every occurrence. SECTION VII - Plate Glass '
            'Insurance: Not Applicable Important Note: the schedule is subject to the policy wordings.')
rows = extract_candidates('package.pdf', [{'page': 6, 'text': schedule}])
ck(len(rows) == 6, ('package schedule: every section-wise entry', conds(rows)))
ck([r['section_ref'] for r in rows] == ['SECTION I - Fire & Allied Perils Insurance'] + ['SECTION III - Machinery Breakdown'] * 3
   + ['SECTION V - Burglary Insurance', 'SECTION VI - Money Insurance'], [r['section_ref'] for r in rows])
ck(rows[2]['label'] == 'For Furnace Transformers' and rows[2]['minimum'] == 'Rs. 2,500/-', rows[2])
ck(rows[4]['condition'] == rows[5]['condition'] and rows[4]['candidate_id'] != rows[5]['candidate_id'],
   'identical wording under two sections stays two provisions')

# ── E. false positives ───────────────────────────────────────────────────────
negatives = [
    'The limit of indemnity applies in excess of Rs. 5,00,00,000 for each occurrence.',
    'Reinsurance is placed on an excess of loss basis of USD 2,000,000.',
    'Sl. No. Limit of Indemnity Excess 1 Up to 10% of SI With Flexa 0 2.Additional Custom Duty',
    'Less: Franchise / Excess (if applicable) - Sub Total - Amount Payable - The claims settlement will be as per Terms',
    'This Policy shall be excess of any recovery due from such plan or scheme.',
    'exclusions, limits and excess described hereinafter.',
    'Excesses\nSum Insured: INR 80,00,000\nPremium: INR 7,000\nContact Number: 9800000000',
]
for neg in negatives:
    ck(extract_candidates('p.txt', [{'page': 1, 'text': neg}]) == [], 'false positive: ' + neg[:60])
rows = extract_candidates('p.txt', [{'page': 1, 'text': (
    'Excess / Deductible: The following minimum deductibles are applicable ¿ 1. 5% of each claim subject to minimum '
    'of 10000 INR. 2. For Terrorism Risk, the excess shall be as per the Clause attached to this policy. Plant & '
    'Machinery 70,00,000 Stock 4,20,00,000 Building 1,50,00,000 ' + 'x' * 120)}])
ck(conds(rows) == ['5% of each claim subject to minimum of 10000 INR',
                   'For Terrorism Risk, the excess shall be as per the Clause attached to this policy'],
   ('an enumerated inline schedule; sums insured after it are not entries', conds(rows)))

# ── F. the canonical model and the v1 converter keep the inventory ───────────
def empty(prompt, *args, **kw):
    return json.dumps({'units_completed': re.findall(r'\[UNIT ([^\]]+)\]', prompt)}), True


pol_pages = [{'page_no': 1, 'text': text}]
read = EX.read_document('policy.txt', pol_pages, empty)
repo = {'doc_types': {'policy.txt': 'POLICY'},
        'documents': {'policy.txt': {'doc_type': 'POLICY', 'policy_route': read.route, 'policy_read': read.to_dict()}}}
conv = EX.build_conversion(repo, {'policy.txt': pol_pages})
ck(len(conv.policy.policy_excess_candidates) == 5, 'a native read that admitted nothing keeps the source candidates')
ck(conv.policy.from_dict(conv.policy.to_dict()).policy_excess_candidates == conv.policy.policy_excess_candidates,
   'model round trip')
from backend.policy_engine.mapping import cache_key
from backend.policy_engine.claim import build_claim_model
claim = build_claim_model([])
k1 = cache_key(conv.policy, claim, {})
conv.policy.policy_excess_candidates = []
ck(cache_key(conv.policy, claim, {}) == k1, 'the documentary inventory never stales a P9 mapping')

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
ck(all(r['applicability_state'] == 'REQUIRES_CONFIRMATION' for r in converted.policy.policy_excess_candidates),
   'endorsement effect not assumed')
ck(contract_names({'documents': {'a': {'doc_type': 'POLICY'}, 'b': {'doc_type': 'POLICY', 'ps_skipped': True},
                                 'c': {'doc_type': 'POLICY', 'policy_route': {'read': False}},
                                 'd': {'doc_type': 'JIR'}}}) == ['a'], 'only documents read AS the contract')
stored = {'documents': {'a': {'excess_candidates': [{'candidate_id': 'x', 'condition': 'Excess: Rs 1,000'}]}}}
ck(len(candidates_for(stored, ['a'], {'a': [{'page': 1, 'text': 'Excess: Rs 9,999'}]})) == 1
   and candidates_for(stored, ['a'])[0]['candidate_id'] == 'x', 'the stored inventory is reused, never re-read')

# ── G. read-only sweep of the stored OCR corpus: structural invariants ───────
for own in ('Section I', 'Section II', 'Section IV'):
    rows = extract_candidates('own-section.txt', [{'page': 1, 'text':
        'Section III - Machinery\nExcesses\n' + own + ': INR 2500 each claim'}])
    ck(len(rows) == 1 and rows[0]['section_ref'] == own,
       ('a clause keeps its own section instead of the preceding heading', own, rows))

if os.getenv('POLICY_EXCESS_CORPUS', '1') != '0':
    root = Path(__file__).resolve().parents[1] / 'storage' / 'ocr_cache'
    swept = 0
    for path in sorted(glob.glob(str(root / '*.json'))):
        try:
            doc = json.load(open(path, encoding='utf-8'))
        except (OSError, ValueError):
            continue
        pages = [p for p in (doc.get('pages') or []) if isinstance(p, dict)] if isinstance(doc, dict) else []
        if not pages:
            continue
        swept += 1
        rows = extract_candidates(os.path.basename(path), pages)
        for r in rows:
            ck(r['applicability_state'] == 'REQUIRES_CONFIRMATION', r)
            ck(len(r['condition']) <= 400, ('a candidate is a clause, never a page', r['condition'][:120]))
            ck(not re.search(r'(?i)\b(?:gstin|toll\s+free|contact\s+number|chassis|engine\s+no)\b', r['condition']),
               ('page furniture is never a candidate', r['condition'][:120]))
        keys = [(r['page'], r['policy_section'], r['condition']) for r in rows]
        ck(len(keys) == len(set(keys)), ('one clause read twice on a page is one candidate', path))
    print('corpus documents swept:', swept)
print(f'{checks} checks, 0 failed')
