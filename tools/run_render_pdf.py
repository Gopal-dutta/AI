import os, sys, json
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from backend.api.report import _render_pdf

if __name__ == '__main__':
    path = os.path.abspath(os.path.join('storage','generated_reports','report_my_workspace_20260510_231305.json'))
    if not os.path.exists(path):
        print('report json not found:', path); sys.exit(1)
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    rpt = data
    print('loaded keys:', list(data.keys()))
    out = _render_pdf(rpt, 'my_workspace')
    print('pdf_saved:', out)
