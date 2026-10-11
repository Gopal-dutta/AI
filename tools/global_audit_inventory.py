"""Offline, reproducible architecture inventory; imports no application modules."""
from pathlib import Path
import ast
import json

ROOT = Path(__file__).resolve().parents[1]
STAGES = [
    ('file-type detection', 'backend/api/upload.py', 'uploaded bytes/name', 'allowed file', 'extension allowlist', 'none'),
    ('native/scanned routing', 'backend/ocr/native_pdf.py', 'PDF bytes', 'per-page decision', 'routing dict', 'none'),
    ('OCR', 'backend/ocr/sarvam_doc_ai.py', 'source/pages', 'located transcription', 'version/source_hash/pages/accounting', 'content hash + adapter + language'),
    ('legacy OCR', 'backend/ocr/engine.py', 'PDF/image', 'page text', 'pages/method', 'OCR cache'),
    ('page evidence', 'backend/rag/report_prefetch.py', 'source documents', 'Page tuples', 'filename/page/text', 'stored OCR'),
    ('ingestion', 'backend/rag/ingestion.py', 'allowed files', 'documents and nodes', 'Document metadata', 'ingestion meta'),
    ('chunking', 'backend/rag/intelligent_chunking.py', 'page text', 'chunks', 'TextNode', 'ingestion meta'),
    ('embedding', 'backend/rag/embedding_factory.py', 'chunks', 'vectors', 'embedding vector', 'model/dimensions/text'),
    ('document profiling', 'backend/rag/case_orchestrator.py', 'page groups', 'extraction plan', 'plan dict', 'none'),
    ('document roles', 'backend/rag/doc_repo.py', 'filename and content', 'type / extraction fields', 'doc_type', 'repo src_hash/profile'),
    ('evidence repository', 'backend/rag/doc_repo.py', 'pages + model extraction', 'documents/by_field', 'repo dict', 'per-session JSON'),
    ('exact-field extraction', 'backend/rag/repo_fill.py', 'repo facts', 'fields/prov', 'field map', 'prefetch'),
    ('claim-context model', 'backend/policy_engine/claim.py', 'claim evidence', 'claim model', 'ClaimModel', 'repo'),
    ('policy extraction', 'backend/policy_engine/extract.py', 'policy layout + provider response', 'grounded policy model', 'PolicyModel', 'reader version + source'),
    ('policy interpretation', 'backend/policy_engine/reconcile.py', 'policy facts', 'relations/conflicts', 'PolicyModel', 'repo'),
    ('applicability', 'backend/policy_engine/mapping.py', 'policy + claim', 'mapping results', 'MappingResult', 'versions + claim + policy'),
    ('policy derivation', 'backend/policy_engine/adapter.py', 'model + mapping', 'report projection', 'fields + provenance + candidates', 'derived version'),
    ('chronology/conflicts', 'backend/rag/repo_fill.py', 'source-specific dates/amounts', 'fields/conflict notes', 'fields + _fact_conflicts', 'prefetch'),
    ('affected-item resolver', 'backend/rag/repo_fill.py', 'item_quantities', 'affected specification', 'rows/specification', 'prefetch'),
    ('statement resolver', 'backend/rag/statement_fidelity.py', 'statement + source', 'verification result', 'fire_statement/fidelity', 'narrative asset'),
    ('narrative generation', 'backend/rag/repo_narrative.py', 'evidence + fields', 'prose/statement', 'narrative fields', 'report-type asset version'),
    ('evidence guards', 'backend/rag/narrative_guard.py', 'prose + evidence', 'guarded prose/diagnostics', 'guard results', 'narrative asset'),
    ('material-fact audit', 'backend/rag/fact_audit.py', 'repo + fields', 'accounting', 'mapped/unresolved/not_applicable/unaccounted', 'prefetch audit'),
    ('prefetch orchestration', 'backend/rag/report_prefetch.py', 'case/profile', 'fields/prov/audit', 'prefetch slot', 'case/department/version'),
    ('canonical report state', 'backend/api/report.py', 'prefetch + edits', 'report dict', '_build_report', 'saved report JSON'),
    ('Report Builder', 'frontend/views/report/payload.py', 'handed fields + edits', 'request', 'ReportRequest', 'case session state'),
    ('DOCX', 'backend/api/report.py', 'report dict', 'DOCX', '_render_docx', 'generated report'),
    ('PDF', 'backend/api/report.py', 'report dict', 'PDF', '_render_pdf', 'generated report'),
    ('persisted report', 'backend/db/report_jobs_db.py', 'job/result', 'durable job', 'SQLite', 'job id'),
    ('GET/read/download', 'backend/api/report.py', 'case/job id', 'saved state/artifact', 'HTTP response', 'saved narrative/report'),
    ('manual edits', 'backend/db/user_overrides_db.py', 'edited fields', 'override state', 'JSON in SQLite', 'session id'),
    ('field cache', 'backend/rag/field_cache.py', 'report fields', 'common/type fields', 'JSON', 'sanitized ref/report type'),
    ('provider accounting', 'backend/llm/router.py', 'explicit provider operation', 'completion + usage', 'ledger entry', 'provider prompt cache'),
]


def main():
    rows = []
    paid = {'OCR', 'legacy OCR', 'embedding', 'evidence repository', 'policy extraction',
            'applicability', 'narrative generation', 'prefetch orchestration', 'provider accounting'}
    for name, module, incoming, outgoing, schema, cache in STAGES:
        path = ROOT / module
        tree = ast.parse(path.read_text(encoding='utf-8-sig')) if path.exists() else None
        symbols = [{ 'name': n.name, 'line': n.lineno} for n in (tree.body if tree else [])
                   if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        rows.append(dict(stage=name, module=module, input=incoming, output=outgoing, schema=schema,
                         cache=cache, symbols=symbols, paid=name in paid,
                         provenance='file/page at intake; per-field source thereafter; coverage must be verified',
                         retry_behavior='bounded provider recovery; inspect entry symbols' if name in paid else 'no provider retry intended',
                         fallback_behavior='legacy and fail-open paths require audit',
                         failure_signal='exception, empty result or diagnostic depending on path',
                         silent_failure_risk='empty/except paths must not be equated with success',
                         data_loss_risk='field filtering, text caps and partial responses',
                         hallucination_risk='semantic promotion without source support',
                         cost_risk='retry/cache miss' if name in paid else 'must remain provider-free',
                         time_risk='parsing/import/IO or provider latency',
                         case_isolation_risk='identity and mutable persistence require concurrency tests'))
    out = ROOT / 'audit'
    out.mkdir(exist_ok=True)
    payload = dict(starting_sha='be663511063bd29471ad5eed19509b42555d948c',
                   protected_expected_sha='86c5041ac293130c3acd758581f1a0b4f86ed040',
                   protected_observed_sha='c0a64cea2c2e81bcbccafcbc98d2a0523d1a84f4',
                   status='code inventory, not a certification of every path', stages=rows)
    (out/'global_architecture_map.json').write_text(json.dumps(payload, indent=2), encoding='utf-8')
    lines = ['# Global architecture map', '', 'Offline source inventory. This map precedes production repairs.', '',
             'The JSON companion contains function locations and risk dimensions for every stage.', '',
             '| Stage | Module | Input → output | Cache | Can pay |', '|---|---|---|---|---|']
    for r in rows:
        lines.append(f"| {r['stage']} | `{r['module']}` | {r['input']} → {r['output']} | {r['cache']} | {r['paid']} |")
    lines += ['', 'Legacy paths and v1/v2 policy paths coexist. Shared API rendering contains factual',
              'normalization backstops, so immutable snapshot parity requires explicit testing.',
              'The protected branch discrepancy is recorded; that branch is not modified.']
    (out/'global_architecture_map.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(f'{len(rows)} architecture stages inventoried')


if __name__ == '__main__':
    main()
