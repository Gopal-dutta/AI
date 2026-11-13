"""Equal excess amounts do not transfer a decision across policy sections."""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import _report_quality_fixture as FX
FX.offline(tempfile.mkdtemp(prefix='excess_scope_'))
os.environ['POLICY_ENGINE'] = 'v1'
from backend.policy_engine.excess import extract_candidates
from backend.rag.repo_fill import project_excess

rows = extract_candidates('policy.txt', [{'page': 1, 'text':
    'Section I - Fire\nExcess: INR 5000\nSection II - Burglary\nExcess: INR 5000'}])
repo = {'_profile': 'fire', 'doc_types': {'policy.txt': 'POLICY'},
        'documents': {'policy.txt': {'doc_type': 'POLICY', 'excess_candidates': rows}}}
fields = {'fire_excess_rows': json.dumps([{'section': 'Section I', 'text': 'INR 5000'}]),
          '_policy_selection': json.dumps([
              {'list': 'excess', 'section': 'Section I', 'wording': 'INR 5000',
               'decision': 'applicable', 'printed': True},
              {'list': 'excess', 'section': 'Section II', 'wording': 'INR 5000',
               'decision': 'not_applicable', 'printed': False}])}
project_excess(repo, fields, {})
states = {r['section_ref']: r['applicability_state']
          for r in json.loads(fields['policy_excess_candidates']) if r.get('section_ref')}
assert states == {'Section I': 'APPLICABLE', 'Section II': 'NOT_APPLICABLE'}, states
assert 'Section I' in fields['policy_excess_inventory'] and 'Section II' in fields['policy_excess_inventory']
selection = json.loads(fields['_policy_selection'])
selection.append(dict(selection[0], decision='not_applicable'))
fields['_policy_selection'] = json.dumps(selection)
project_excess(repo, fields, {})
states = {r['section_ref']: r['applicability_state']
          for r in json.loads(fields['policy_excess_candidates']) if r.get('section_ref')}
assert states['Section I'] == 'REQUIRES_CONFIRMATION', states
fields['_policy_selection'] = json.dumps([dict(selection[0], source_file='another-policy.txt')])
project_excess(repo, fields, {})
assert all(r['applicability_state'] == 'REQUIRES_CONFIRMATION'
           for r in json.loads(fields['policy_excess_candidates']) if r.get('section_ref'))
assert FX.NET['calls'] == 0
print('5 checks, 0 failed')
