import json, os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from backend.rag.report_prefetch import precompute_report_assets

if __name__ == '__main__':
    out = precompute_report_assets('my_workspace', include_observation=False, department='Engineering', report_type='ILA', sub_type='Solar')
    print(json.dumps(out, indent=2, ensure_ascii=False))
