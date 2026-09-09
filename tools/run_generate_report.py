import os, sys, json
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from backend.api.report import ReportRequest, _generate_report_impl

if __name__ == '__main__':
    req = ReportRequest(session_id='my_workspace', manual_fields={}, department='Engineering', report_type='ILA', sub_type='Solar')
    out = _generate_report_impl(req)
    print(json.dumps(out, indent=2, ensure_ascii=False))
