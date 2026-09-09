import os

from backend.api.report import ReportRequest, _generate_report_impl, _render_pdf
from backend.llm.router import get_router
from backend.rag.report_prefetch import (
    _get_all_pages,
    _smart_excess_selection,
    precompute_report_assets,
)


session = "cleancase"

# Run prefetch with observations (Section 7/8) enabled.
prefetch = precompute_report_assets(
    session,
    include_observation=True,
    department="Engineering",
    report_type="ILA",
    sub_type="auto",
)
print("Prefetch status:", prefetch.get("status"), "sub_type:", prefetch.get("sub_type"))

# Force policy excess via AI selection if possible.
manual_fields = {}
try:
    pages = _get_all_pages(session, None)
    full_text = "\n\n".join(t for _, _, t in pages)
    router = get_router()
    smart_excess = _smart_excess_selection(full_text, prefetch.get("fields", {}), router)
    if smart_excess:
        manual_fields["policy_excess"] = smart_excess
        manual_fields["deductible_excess"] = smart_excess
        print("Policy excess (AI):", smart_excess)
except Exception as e:
    print("Policy excess AI failed:", e)

req = ReportRequest(
    session_id=session,
    department="Engineering",
    report_type="ILA",
    sub_type=prefetch.get("sub_type", "Solar"),
    include_observation=True,
    manual_fields=manual_fields or None,
)

result = _generate_report_impl(req)
print("Report JSON:", result.get("saved_to"))

pdf_path = _render_pdf(result.get("report", {}), session)
print("PDF:", pdf_path)
