import json, os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from backend.api.report import _render_pdf

reports_dir = "D:\\New_2.0\\./storage/generated_reports"

# Find the two most recent reports
import glob
reports = sorted(glob.glob(os.path.join(reports_dir, "report_*.json")), key=os.path.getmtime, reverse=True)[:2]

for report_file in reports:
    print(f"\n{'='*80}")
    print(f"Processing: {os.path.basename(report_file)}")
    print(f"{'='*80}")
    
    try:
        with open(report_file, 'r', encoding='utf-8') as f:
            report_data = json.load(f)
        
        # Extract workspace and SI info
        ws = "00095" if "00095" in report_file else "my_workspace"
        
        # Check SI data
        si_ai_rows_raw = report_data.get('raw_fields', {}).get('si_ai_rows', '[]')
        try:
            si_list = json.loads(si_ai_rows_raw)
        except:
            si_list = []
        
        print(f"📊 SI rows in report JSON: {len(si_list)}")
        if si_list:
            for i, row in enumerate(si_list, 1):
                print(f"  {i}. {row.get('description', '')[:50]}... → {row.get('amount', '')}")
        
        # Render PDF
        print(f"📄 Rendering PDF...")
        try:
            pdf_path = _render_pdf(report_data, ws)
            print(f"✅ PDF rendered: {pdf_path}")
            
            # Check file exists and size
            if os.path.exists(pdf_path):
                size_kb = os.path.getsize(pdf_path) / 1024
                print(f"📏 File size: {size_kb:.1f} KB")
        except Exception as e:
            print(f"❌ PDF rendering failed: {e}")
            import traceback
            traceback.print_exc()
            
    except Exception as e:
        print(f"❌ Error processing report: {e}")
        import traceback
        traceback.print_exc()

print(f"\n{'='*80}")
print("✅ PDF RENDERING COMPLETE")
print(f"{'='*80}")
