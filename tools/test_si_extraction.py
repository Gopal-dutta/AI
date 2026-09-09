import json, os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from backend.rag.report_prefetch import precompute_report_assets

workspaces = ['my_workspace', '00095', 'newcase']

for ws in workspaces:
    print(f"\n{'='*70}")
    print(f"TESTING WORKSPACE: {ws}")
    print(f"{'='*70}")
    
    try:
        out = precompute_report_assets(ws, include_observation=False, department='Engineering', report_type='ILA', sub_type='Solar')
        
        if out.get('status') == 'ready':
            fields = out.get('fields', {})
            si_ai_rows_raw = fields.get('si_ai_rows', '[]')
            
            try:
                si_rows = json.loads(si_ai_rows_raw)
            except:
                si_rows = []
            
            print(f"✅ Prefetch completed in {out.get('elapsed_s', 0):.1f}s")
            print(f"📊 Total fields extracted: {len(fields)}")
            print(f"📄 SI rows extracted: {len(si_rows)}")
            
            if si_rows:
                print(f"\n🔍 Sum Insured Rows:")
                for i, row in enumerate(si_rows, 1):
                    desc = row.get('description', '')[:60]
                    amt = row.get('amount', '')
                    print(f"  {i}. {desc}... → {amt}")
            else:
                print("⚠️  No SI rows extracted from AI")
                
            # Check fallback fields
            fallback_fields = ['sum_insured_md_fire', 'sum_insured_md_mb', 'sum_insured_bi_fire', 
                              'sum_insured_bi_mb', 'sum_insured_item', 'sum_insured_total', 'sum_insured_loi']
            fallback_present = [f for f in fallback_fields if fields.get(f)]
            if fallback_present:
                print(f"\n⚙️  Fallback SI fields (hardcoded): {len(fallback_present)}")
                for f in fallback_present:
                    print(f"  - {f}: {fields[f]}")
            
        else:
            print(f"❌ Prefetch failed: {out.get('error', 'unknown error')}")
            
    except Exception as e:
        print(f"❌ Test error: {e}")

print(f"\n{'='*70}")
