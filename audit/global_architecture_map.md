# Global architecture map

Offline source inventory. This map precedes production repairs.

The JSON companion contains function locations and risk dimensions for every stage.

| Stage | Module | Input → output | Cache | Can pay |
|---|---|---|---|---|
| file-type detection | `backend/api/upload.py` | uploaded bytes/name → allowed file | none | False |
| native/scanned routing | `backend/ocr/native_pdf.py` | PDF bytes → per-page decision | none | False |
| OCR | `backend/ocr/sarvam_doc_ai.py` | source/pages → located transcription | content hash + adapter + language | True |
| legacy OCR | `backend/ocr/engine.py` | PDF/image → page text | OCR cache | True |
| page evidence | `backend/rag/report_prefetch.py` | source documents → Page tuples | stored OCR | False |
| ingestion | `backend/rag/ingestion.py` | allowed files → documents and nodes | ingestion meta | False |
| chunking | `backend/rag/intelligent_chunking.py` | page text → chunks | ingestion meta | False |
| embedding | `backend/rag/embedding_factory.py` | chunks → vectors | model/dimensions/text | True |
| document profiling | `backend/rag/case_orchestrator.py` | page groups → extraction plan | none | False |
| document roles | `backend/rag/doc_repo.py` | filename and content → type / extraction fields | repo src_hash/profile | False |
| evidence repository | `backend/rag/doc_repo.py` | pages + model extraction → documents/by_field | per-session JSON | True |
| exact-field extraction | `backend/rag/repo_fill.py` | repo facts → fields/prov | prefetch | False |
| claim-context model | `backend/policy_engine/claim.py` | claim evidence → claim model | repo | False |
| policy extraction | `backend/policy_engine/extract.py` | policy layout + provider response → grounded policy model | reader version + source | True |
| policy interpretation | `backend/policy_engine/reconcile.py` | policy facts → relations/conflicts | repo | False |
| applicability | `backend/policy_engine/mapping.py` | policy + claim → mapping results | versions + claim + policy | True |
| policy derivation | `backend/policy_engine/adapter.py` | model + mapping → report projection | derived version | False |
| chronology/conflicts | `backend/rag/repo_fill.py` | source-specific dates/amounts → fields/conflict notes | prefetch | False |
| affected-item resolver | `backend/rag/repo_fill.py` | item_quantities → affected specification | prefetch | False |
| statement resolver | `backend/rag/statement_fidelity.py` | statement + source → verification result | narrative asset | False |
| narrative generation | `backend/rag/repo_narrative.py` | evidence + fields → prose/statement | report-type asset version | True |
| evidence guards | `backend/rag/narrative_guard.py` | prose + evidence → guarded prose/diagnostics | narrative asset | False |
| material-fact audit | `backend/rag/fact_audit.py` | repo + fields → accounting | prefetch audit | False |
| prefetch orchestration | `backend/rag/report_prefetch.py` | case/profile → fields/prov/audit | case/department/version | True |
| canonical report state | `backend/api/report.py` | prefetch + edits → report dict | saved report JSON | False |
| Report Builder | `frontend/views/report/payload.py` | handed fields + edits → request | case session state | False |
| DOCX | `backend/api/report.py` | report dict → DOCX | generated report | False |
| PDF | `backend/api/report.py` | report dict → PDF | generated report | False |
| persisted report | `backend/db/report_jobs_db.py` | job/result → durable job | job id | False |
| GET/read/download | `backend/api/report.py` | case/job id → saved state/artifact | saved narrative/report | False |
| manual edits | `backend/db/user_overrides_db.py` | edited fields → override state | session id | False |
| field cache | `backend/rag/field_cache.py` | report fields → common/type fields | sanitized ref/report type | False |
| provider accounting | `backend/llm/router.py` | explicit provider operation → completion + usage | provider prompt cache | True |

Legacy paths and v1/v2 policy paths coexist. Shared API rendering contains factual
normalization backstops, so immutable snapshot parity requires explicit testing.
The protected branch discrepancy is recorded; that branch is not modified.
