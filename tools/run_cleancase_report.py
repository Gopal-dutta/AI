import glob
import os
from backend.rag.ingestion import IngestionPipeline
from backend.rag.report_prefetch import precompute_report_assets
from backend.api.report import ReportRequest, _generate_report_impl

session = "cleancase"
session_dir = r"D:\New_2.0\storage\uploads\cleancase"
files = glob.glob(os.path.join(session_dir, "*.pdf"))
print(f"Found {len(files)} PDFs")

pipe = IngestionPipeline(session)
ing = pipe.ingest_files(files)
print(f"Ingested: success={len(ing.get('success', []))} failed={len(ing.get('failed', []))} chunks={ing.get('chunks', 0)}")

pre = precompute_report_assets(
    session,
    include_observation=False,
    department="Engineering",
    report_type="ILA",
    sub_type="auto",
)
print("Prefetch status:", pre.get("status"), "sub_type:", pre.get("sub_type"))

req = ReportRequest(
    session_id=session,
    department="Engineering",
    report_type="ILA",
    sub_type=pre.get("sub_type", "Solar"),
    include_observation=False,
)
out = _generate_report_impl(req)
print("Report saved to:", out.get("saved_to"))
