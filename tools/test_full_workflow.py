import json, os, sys, time
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from backend.api.report import _generate_report_impl, _render_pdf, ReportRequest

workspaces = ['my_workspace', '00095']

for ws in workspaces:
    print(f"\n{'='*80}")
    print(f"TESTING WORKSPACE: {ws}")
    print(f"{'='*80}")
    
    try:
        # Generate report
        req = ReportRequest(
            session_id=ws,
            department='Engineering',
            report_type='ILA',
            sub_type='Solar' if ws == '00095' else 'WTG',
            header_overrides={'ref_no': f'AKG_TEST_{ws}'},
            include_observation=False
        )
        
        print(f"📋 Generating report...")
        result = _generate_report_impl(req)
        
        if result.get('status') == 'success':
            report_data = result['report']
            saved_path = result.get('saved_to', '')
            
            print(f"✅ Report generated in {result.get('elapsed_s', 0):.1f}s")
            print(f"📁 Saved to: {saved_path}")
            
            # Check SI data in report
            si_data = report_data.get('Sum Insured', {})
            si_rows = si_data.get('si_ai_rows', '[]')
            
            try:
                si_list = json.loads(si_rows)
            except:
                si_list = []
            
            print(f"📊 SI rows in report: {len(si_list)}")
            if si_list:
                for i, row in enumerate(si_list, 1):
                    print(f"  {i}. {row.get('description', '')[:50]}... → {row.get('amount', '')}")
            
            # Try to render PDF
            print(f"📄 Rendering PDF...")
            try:
                pdf_path = _render_pdf(report_data, ws)
                print(f"✅ PDF rendered: {pdf_path}")
                
                # Check file size
                if os.path.exists(pdf_path):
                    size_kb = os.path.getsize(pdf_path) / 1024
                    print(f"📏 File size: {size_kb:.1f} KB")
            except Exception as e:
                print(f"❌ PDF rendering error: {e}")
                import traceback
                traceback.print_exc()
        else:
            print(f"❌ Report generation failed: {result.get('error', 'unknown')}")
            print(f"Full result: {result}")
            
    except Exception as e:
        print(f"❌ Test error: {e}")
        import traceback
        traceback.print_exc()

print(f"\n{'='*80}")
print("✅ TESTING COMPLETE")
print(f"{'='*80}")
