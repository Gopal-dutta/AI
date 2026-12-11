"""Offline concurrent document downloads and multi-process narrative reuse."""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import _report_quality_fixture as FX

BASE = Path(tempfile.mkdtemp(prefix='concurrent_reports_'))
FX.offline(str(BASE))
CHECKS = 0


def ck(condition, message):
    global CHECKS
    CHECKS += 1
    assert condition, message


# Prepare separate canonical snapshots before exercising concurrent renderers;
# the fixture's provider injection is global, the production render path is not.
snapshots = []
for index in range(2):
    case = FX.eng_case('ILA')
    case['fields']['insured'] = 'Concurrent Company ' + ('ALPHA' if index == 0 else 'BETA')
    case['fields']['policy_no'] = 'POL-CONCURRENT-' + str(index)
    harness = FX.Harness(case, 'parallel_case_' + str(index))
    harness.prepare_narrative()
    report = harness.generate(harness.handed())
    snapshots.append((harness, report, copy.deepcopy(report)))


def render(job):
    index, kind = job
    harness, report, _ = snapshots[index]
    return index, kind, getattr(harness.R, '_render_' + kind)(report, harness.sid)


jobs = [(i, kind) for i in range(2) for kind in ('docx', 'pdf')] * 2
with ThreadPoolExecutor(max_workers=4) as pool:
    outputs = list(pool.map(render, jobs))
ck(len({path for _, _, path in outputs}) == len(jobs), 'downloads overwrite each other')
for index, kind, path in outputs:
    text = FX.flat(getattr(FX, kind + '_text')(path))
    ck('POL-CONCURRENT-' + str(index) in text, 'own policy missing')
    ck('POL-CONCURRENT-' + str(1-index) not in text, 'another case policy leaked')
for harness, report, before in snapshots:
    ck(report == before, 'render mutated the persisted snapshot')
ck(FX.NET['calls'] == 0, 'render attempted provider transport')

# Independent application workers must re-read the same completed asset under
# an OS lock. A process-only threading.Lock cannot satisfy this regression.
child = r'''
import os, sys, time
from pathlib import Path
import backend.env_loader as EL
EL.load_project_env = lambda *a, **k: None
from backend.api import report as R
base, worker = Path(sys.argv[1]), sys.argv[2]
os.environ['UPLOAD_DIR'] = str(base/'uploads')
def fake(*args, **kwargs):
    with (base/'calls.txt').open('a') as stream:
        stream.write(worker+'\n')
    time.sleep(1)
    return {'fields': {'ila_occurrence': 'One shared prepared narrative.'}}
R._gen_report_narrative = fake
(base/('ready'+worker)).touch()
deadline = time.monotonic()+30
while len(list(base.glob('ready*'))) < 2:
    assert time.monotonic() < deadline, 'worker startup timeout'
    time.sleep(.02)
fields = {'source_revision': 'same-source'}
R._resolve_narrative(R.ReportRequest(session_id='same-case', department='Engineering', report_type='ILA'), fields, {}, {})
assert fields['ila_occurrence'] == 'One shared prepared narrative.'
'''
workers = BASE/'workers'
workers.mkdir()
processes = [subprocess.Popen([sys.executable, '-c', child, str(workers), str(i)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for i in range(2)]
for process in processes:
    output, _ = process.communicate(timeout=60)
    ck(process.returncode == 0, output)
ck(len((workers/'calls.txt').read_text().splitlines()) == 1, 'duplicate narrative across processes')
print(f'{CHECKS} checks, 0 failed')
