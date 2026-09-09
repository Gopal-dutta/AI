import json, os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from backend.api.report import _generate_report_impl, _render_pdf, ReportRequest

ws = 'newcase'
req = ReportRequest(session_id=ws, department='Engineering', report_type='ILA', sub_type='Solar', header_overrides={'ref_no': f'AKG_TEST_{ws}'}, include_observation=False)
print('Generating report for newcase...')
res = _generate_report_impl(req)
print('Result:', res.get('status'))
if res.get('status')=='success':
    report = res['report']
    print('Report ready, rendering PDF...')
    pdf = _render_pdf(report, ws)
    print('PDF:', pdf)
else:
    print('Failed:', res.get('error'))
    print('Full result keys:', list(res.keys()))
