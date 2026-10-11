"""Shared synthetic replacement for the legacy live-workspace smoke drivers."""
import copy
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import _report_quality_fixture as FX


def run(mode):
    FX.offline(FX.tmpdir('global_workflow_'))
    checks = 0
    cases = [('fire', FX.fire_case())] if mode == 'delete' else [('ila', FX.eng_case('ILA'))]
    if mode == 'full':
        cases += [('fsr', FX.eng_case('FSR')), ('fire', FX.fire_case())]
    for name, case in cases:
        h = FX.Harness(case, 'synthetic_workflow_'+mode+'_'+name)
        h.prepare_narrative()
        handed = h.handed()
        if mode in ('si', 'si_edit'):
            rows = json.loads(handed.get('si_ai_rows') or '[]')
            assert rows, 'policy fixture must supply SI rows'; checks += 1
            if mode == 'si_edit':
                rows = [dict(rows[-1], description='Synthetic verified equipment', amount='7,65,432', selected=True)]
                handed['si_ai_rows'] = json.dumps(rows)
        if mode == 'delete':
            handed['affected_items_rows'] = '[]'
        calls = len(case['router'].calls)
        report = h.generate(dict(handed))
        before = copy.deepcopy(report)
        docx, pdf = h.render(report)
        assert report == before, 'render mutated generation snapshot'; checks += 1
        assert len(case['router'].calls) == calls, 'generation/render paid for narrative'; checks += 1
        dt, pt = FX.flat(FX.docx_text(docx)), FX.flat(FX.pdf_text(pdf))
        assert dt and pt; checks += 1
        if mode == 'si_edit':
            assert '7,65,432' in dt and '7,65,432' in pt; checks += 1
        if mode == 'delete':
            assert report['raw_fields'].get('affected_items_rows') == '[]'; checks += 1
            assert not any(s.get('kind') == 'affected_items' and s.get('rows')
                           for s in report.get('fire_ila', {}).get('sections', [])); checks += 1
        assert report.get('canonical_snapshot') == 'global1'; checks += 1
    assert FX.NET['calls'] == 0; checks += 1
    print(f'{checks} checks, 0 failed')
