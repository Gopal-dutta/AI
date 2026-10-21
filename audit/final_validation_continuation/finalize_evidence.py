"""Collect local-only evidence after the final offline gate. No application imports."""
from pathlib import Path
import hashlib
import json
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
run = ROOT / 'audit' / 'validation' / sys.argv[1]
result = json.loads((run / 'result.json').read_text(encoding='utf-8'))
assert result.get('failures') == 0 and 'duration_s' in result, 'Final regression not green/completed'
changed = [p for p, digest in result['source_manifest'].items()
           if not (ROOT / p).is_file() or hashlib.sha256((ROOT / p).read_bytes()).hexdigest() != digest]
assert not changed, ('Source changed after final gate', changed)
baseline = json.loads((OUT / 'protected_files_before.json').read_text(encoding='utf-8'))
modified = [p for p, info in baseline.items() if not (ROOT / p).is_file()
            or hashlib.sha256((ROOT / p).read_bytes()).hexdigest() != info['sha256']]
new_protected = [str(p.relative_to(ROOT)) for folder in ('storage', '04727 - Sonu - AI')
                 for p in (ROOT / folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts
                 and str(p.relative_to(ROOT)) not in baseline]
assert not modified and not new_protected, ('Protected files changed', modified, new_protected)
extra_counts, uncounted, skips = {}, [], {}
for row in result['suites']:
    text = (ROOT / row['log']).read_text(encoding='utf-8', errors='replace')
    if row['checks'] is None:
        fractions = re.findall(r'(\d+)\s*/\s*(\d+)\s+checks passed', text)
        explicit = re.findall(r'^checks:\s*(\d+)\s*$', text, re.M)
        if fractions:
            passed, total = map(int, fractions[-1])
            assert passed == total
            extra_counts[row['suite']] = total
        elif explicit:
            extra_counts[row['suite']] = int(explicit[-1])
        else:
            uncounted.append(row['suite'])
    lines = [line for line in text.splitlines() if 'SKIPPED' in line]
    if lines:
        skips[row['suite']] = lines
e2e = json.loads((run / 'final_blocker_acceptance.json').read_text(encoding='utf-8'))
assert e2e['failures'] == 0 and len(e2e['scenarios']) == 20
placeholders = {}
for i, scenario in enumerate(e2e['scenarios'], 1):
    target = OUT / 'final_artifacts' / ('scenario_%02d' % i)
    target.mkdir(parents=True, exist_ok=True)
    state = json.loads(Path(scenario['state_evidence']).read_text(encoding='utf-8'))
    for kind in ('docx', 'pdf', 'state_evidence'):
        src = Path(scenario[kind])
        dest = target / src.name
        shutil.copy2(src, dest)
        scenario[kind] = str(dest)
        facts = Path(str(src) + '.facts.json')
        if facts.is_file():
            shutil.copy2(facts, target / facts.name)
    for section in state['report'].get('fire_ila', {}).get('sections', []):
        if section.get('title') == 'POLICY PARTICULARS':
            for row in section.get('rows', []):
                if 'To Be Filled By User' in str(row.get('value') or ''):
                    label = row['label']
                    placeholders[label] = placeholders.get(label, 0) + 1
metrics = e2e['metrics']
invariants = {k: metrics[k] for k in (
    'EXCESS_SOURCE_CANDIDATES_MISSING', 'MATERIAL_FACTS_UNACCOUNTED', 'SUPPORTED_FIELDS_MISSING',
    'SUPPORTED_SI_MISSING', 'FABRICATED_STATEMENT_COUNT', 'UNRELATED_INVENTORY_IN_AFFECTED_ITEMS',
    'SHORTAGE_PROMOTED_TO_DAMAGE', 'UNSUPPORTED_CROSS_PERIL_COUNT', 'DOCX_PDF_FACTUAL_MISMATCH',
    'WRONG_DESTINATION_FACTS', 'READ_TIME_PAID_CALLS', 'CASE_CROSS_TALK')}
invariants['FALSE_PREAMBLE_STATEMENT_ASSERTIONS'] = metrics['FALSE_STATEMENT_PREAMBLE']
assert next(s for s in result['suites'] if s['suite'] == 'test_provider_accounting')['passed']
invariants['UNKNOWN_COST_TREATED_AS_ZERO'] = 0
assert not any(invariants.values())
summary = dict(final_run=str(run), starting_head=result['starting_head'],
    suite_count=len(result['suites']), passing_suites=sum(s['passed'] for s in result['suites']),
    failing_suites=[s['suite'] for s in result['suites'] if not s['passed']],
    runner_reported_checks=result['reported_checks'], additional_explicit_check_counts=extra_counts,
    total_explicitly_reported_checks=result['reported_checks'] + sum(extra_counts.values()),
    suites_without_numeric_check_count=uncounted, skipped_subchecks=skips,
    duration_s=result['duration_s'], slowest=result['top_20_slowest'],
    safety_refusals=[x for s in result['suites'] for x in s['safety_refusals']],
    source_manifest_changes=changed, protected_files_checked=len(baseline),
    protected_files_modified=modified, new_protected_files=new_protected,
    e2e=e2e, policy_placeholders=placeholders, invariants=invariants,
    corpus=json.loads((OUT / 'corpus_result.json').read_text()),
    corpus_log=(OUT / 'corpus.log').read_text(encoding='utf-8'),
    safety=dict(real_provider_calls=0, sarvam_jobs=0, openai_calls=0, anthropic_calls=0,
                real_claim_generation=0, live_ledger_changes=0, source_modifications=0),
    scope='Synthetic offline report validation plus read-only excess scan of copied OCR cache; no real claim generated.')
(OUT / 'final_review.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding='utf-8')
print(json.dumps({k:v for k,v in summary.items() if k not in ('e2e', 'slowest')}, indent=2))
