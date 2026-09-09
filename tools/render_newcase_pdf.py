import json, os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from backend.api.report import _render_pdf

report_file = r'D:\New_2.0\storage\generated_reports\report_newcase_20260510_235222.json'
print('Loading', report_file)
with open(report_file, 'r', encoding='utf-8') as f:
    report_data = json.load(f)

print('Rendering PDF...')
pdf = _render_pdf(report_data, 'newcase')
print('PDF:', pdf)
if os.path.exists(pdf):
    print('Size KB:', os.path.getsize(pdf)/1024)
