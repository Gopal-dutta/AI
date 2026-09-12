#!/usr/bin/env python3
"""
End-to-end test of SI extraction, modification, and PDF generation.
Simulates what the Streamlit UI does:
1. Load SI rows from prefetch
2. Modify (insert/delete/edit) SI rows
3. Generate PDF
4. Validate PDF contains the correct SI rows
"""
import json
import sys
import os
from pathlib import Path
from datetime import datetime

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.rag.report_prefetch import precompute_report_assets
from backend.api.report import _generate_report_impl
from backend.llm.router import get_router
from pydantic import BaseModel
from typing import List, Dict, Optional

class ReportRequest(BaseModel):
    workspace: str
    user_id: str = "test"
    report_fields: Dict = {}
    si_ai_rows: Optional[List[Dict[str, str]]] = None

def test_si_workflow():
    """Test SI extraction → modification → PDF generation."""
    print("\n" + "="*80)
    print("TESTING SI WORKFLOW: EXTRACT → MODIFY → GENERATE PDF")
    print("="*80)
    
    WORKSPACE = "my_workspace"
    STORAGE_DIR = Path("storage/uploads") / WORKSPACE
    
    # ============================================================================
    # STEP 1: Extract SI rows via prefetch
    # ============================================================================
    print(f"\n📋 STEP 1: Extract SI rows from {WORKSPACE}")
    print("-" * 80)
    
    try:
        # Run prefetch to get SI rows
        router = get_router()
        assets = precompute_report_assets(
            session_id=WORKSPACE,
            selected_docs=None,
            include_observation=True,
            department="Engineering",
            report_type="ILA",
            sub_type="Solar"
        )
        
        original_si_rows = assets.get("si_ai_rows", [])
        print(f"✅ Extracted {len(original_si_rows)} SI rows:")
        for i, row in enumerate(original_si_rows, 1):
            print(f"   {i}. {row.get('description', 'N/A')[:50]:50s} → {row.get('amount', 'N/A')}")
    except Exception as e:
        print(f"❌ Failed to extract SI rows: {e}")
        import traceback
        traceback.print_exc()
        return False
    
    # ============================================================================
    # STEP 2: Simulate UI modifications
    # ============================================================================
    print(f"\n✏️  STEP 2: Simulate UI modifications (insert/delete/edit)")
    print("-" * 80)
    
    modified_si_rows = original_si_rows.copy()
    
    # Action 1: Delete the 3rd row
    if len(modified_si_rows) > 2:
        deleted = modified_si_rows.pop(2)
        print(f"🗑️  Deleted row 3: {deleted['description'][:50]}")
    
    # Action 2: Edit the 1st row
    if modified_si_rows:
        modified_si_rows[0]["description"] = modified_si_rows[0]["description"] + " [EDITED IN UI]"
        modified_si_rows[0]["amount"] = "9,99,99,999.00"
        print(f"✏️  Edited row 1: {modified_si_rows[0]['description'][:60]}")
    
    # Action 3: Insert a new row
    new_row = {
        "description": "NEW COVERAGE [INSERTED VIA UI] ➕",
        "amount": "5,50,00,000.00"
    }
    modified_si_rows.insert(1, new_row)
    print(f"➕ Inserted new row: {new_row['description']}")
    
    print(f"\n📊 Modified SI rows ({len(modified_si_rows)} total):")
    for i, row in enumerate(modified_si_rows, 1):
        marker = " ✏️ " if "EDITED" in row.get("description", "") else " ➕ " if "INSERTED" in row.get("description", "") else "    "
        print(f"   {i}.{marker}{row.get('description', 'N/A')[:50]:50s} → {row.get('amount', 'N/A')}")
    
    # ============================================================================
    # STEP 3: Generate PDF with modified SI rows
    # ============================================================================
    print(f"\n📄 STEP 3: Generate PDF with modified SI rows")
    print("-" * 80)
    
    try:
        # Create report request with modified SI rows
        report_request = ReportRequest(
            workspace=WORKSPACE,
            user_id="test_ui_workflow",
            report_fields={
                "insured": "Test Insured Company",
                "insurer": "Test Insurer Ltd.",
                "policy_number": "POL-2026-001",
                "claim_number": "CLM-2026-001",
                "date_of_loss": "2026-05-10",
                "location_of_loss": "Mumbai, India",
                "claim_intimation_date": "2026-05-11",
            },
            si_ai_rows=modified_si_rows  # Pass modified SI rows
        )
        
        # Generate report
        report_data = _generate_report_impl(report_request, router)
        
        # Save report JSON for inspection
        report_json_path = Path("storage/generated_reports") / f"report_ui_test_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        report_json_path.parent.mkdir(parents=True, exist_ok=True)
        
        with open(report_json_path, "w") as f:
            json.dump(report_data, f, indent=2)
        print(f"✅ Report JSON saved: {report_json_path}")
        
        # Extract SI rows from generated report
        generated_si_rows = report_data.get("nested_sum_insured", {}).get("si_table", {}).get("si_rows", [])
        print(f"✅ Generated PDF contains {len(generated_si_rows)} SI rows:")
        for i, row in enumerate(generated_si_rows, 1):
            desc = row.get("description", "N/A")
            amount = row.get("amount", "N/A")
            print(f"   {i}. {desc[:50]:50s} → {amount}")
        
    except Exception as e:
        print(f"❌ Failed to generate report: {e}")
        import traceback
        traceback.print_exc()
        return False
    
    # ============================================================================
    # STEP 4: Validate modifications
    # ============================================================================
    print(f"\n🔍 STEP 4: Validate modifications in generated report")
    print("-" * 80)
    
    validation_results = []
    
    # Check 1: Edited row present
    found_edited = any(
        "EDITED" in row.get("description", "") 
        and "9,99,99,999" in row.get("amount", "")
        for row in generated_si_rows
    )
    validation_results.append(("✏️  Edited row found", found_edited))
    
    # Check 2: Inserted row present
    found_inserted = any(
        "INSERTED" in row.get("description", "")
        and "5,50,00,000" in row.get("amount", "")
        for row in generated_si_rows
    )
    validation_results.append(("➕ Inserted row found", found_inserted))
    
    # Check 3: Deleted row NOT present (using original deletion)
    if len(original_si_rows) > 2:
        deleted_desc = original_si_rows[2].get("description", "")
        not_found_deleted = not any(
            deleted_desc in row.get("description", "")
            for row in generated_si_rows
        )
        validation_results.append(("🗑️  Deleted row NOT found", not_found_deleted))
    
    # Check 4: Row count matches
    row_count_match = len(generated_si_rows) == len(modified_si_rows)
    validation_results.append(("📊 Row count matches", row_count_match))
    
    # Print results
    all_passed = True
    for check_name, passed in validation_results:
        status = "✅" if passed else "❌"
        print(f"{status} {check_name}")
        all_passed = all_passed and passed
    
    # ============================================================================
    # FINAL RESULT
    # ============================================================================
    print("\n" + "="*80)
    if all_passed:
        print("✅ END-TO-END SI WORKFLOW TEST PASSED!")
        print("   • SI rows extracted successfully")
        print("   • UI modifications (edit/insert/delete) applied successfully")
        print("   • PDF generated with modified SI rows")
        print("   • All validations passed")
    else:
        print("❌ END-TO-END SI WORKFLOW TEST FAILED")
        print("   Some validations failed - see details above")
    print("="*80)
    
    return all_passed

if __name__ == "__main__":
    # The console here is cp1252: an emoji in the error path crashed the
    # error path itself and hid the real failure.
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        success = test_si_workflow()
        sys.exit(0 if success else 1)
    except Exception as e:
        print(f"\n❌ Fatal error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
