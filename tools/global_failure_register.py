"""Rebuild the review register from explicit findings and validation evidence."""
import json
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# subsystem, severity, trigger/failure, first bad transition, repair, regression
ISSUES = [
 ('roles','P0','Cargo/tally/inventory rows became affected items','Largest structured item list won without row evidence','Content roles and row-specific property relationship','test_global_hardening'),
 ('roles','P0','Shortage or intact cargo became physical damage','Item-list promotion ignored negative/shortage status','Keep shortage, safe and damaged relationships separate','test_global_hardening'),
 ('statement','P0','Omitted testimony could pass coverage','Coverage threshold accepted partial transcription','Require complete source-token coverage and zero additions','test_statement_fidelity'),
 ('statement','P0','English translation could reverse a denial','Translation content was not compared exactly','Exact English token equality','test_global_hardening'),
 ('statement','P0','Matching figures certified a translated statement','Numeric preservation was treated as semantic fidelity','Require source/semantic verification for translations','test_statement_fidelity'),
 ('statement','P0','Statement-recorded metadata became testimony','Nonempty source was accepted as statement content','Reject metadata-only statements','test_global_hardening'),
 ('statement','P0','Wrong document could substantiate a quotation','Substring/stem source matching','Exact source filename and page matching','test_global_hardening'),
 ('statement','P0','Bare saved narrative text could enter Quote/Unquote','Composer only gated records that already had a fidelity object','Require verified record or explicit surveyor edit; omit unverified quotation','test_fire_04555_regression'),
 ('statement','P1','Missing image source treated as verified digital text','Unknown image/PDF provenance returned false for image test','Unavailable image/PDF source stays unverified','test_statement_fidelity'),
 ('parsing','P0','DOCX table meaning changed with paragraph order','All paragraphs were emitted before all tables','Traverse body XML in source order','test_global_hardening'),
 ('parsing','P0','XLSX safe quantity shifted into damaged column','Empty cells were removed','Retain blank columns and sheet state','test_xlsx_path'),
 ('parsing','P1','Uncached Excel formula disappeared','data_only loader returned None','Preserve formula plus confirmation status','test_global_hardening'),
 ('parsing','P0','Chunk citations renumbered pages after blank pages','Chunker sequence ordinal treated as physical page','Map chunk ordinal back to original page metadata','test_global_hardening'),
 ('ocr','P0','Legacy PDF intake trusted rejected invisible text','Raw parser fallback bypassed canonical routing','One native routing decision; no rejected-text fallback','test_native_pdf_routing'),
 ('ocr','P0','LLM cleanup replaced raw transcription','Readability score promoted rewritten text','Preserve raw transcription, flag low confidence, remove cleanup dispatch','test_plan_guards'),
 ('ocr','P1','Malformed material block lacked useful failure','Anonymous/non-dict block reached text access','Explicit OCR_OUTPUT_UNSUPPORTED; tolerate harmless nested folders','test_sarvam_doc_ai'),
 ('ocr','P1','Changed bytes could reuse old OCR at equal size/mtime','Content hash itself was memoized on metadata','Read current bytes for cache identity and version raw-text contract','test_global_acceptance'),
 ('parsing','P1','Unreadable source or missing page silently returned no facts','Exception/empty paths resembled successful absence','SOURCE_UNREADABLE / SOURCE_UNSUPPORTED and unread-page metadata','test_production_safety'),
 ('facts','P0','Material audit counted a wrong populated value as retained','Nonempty report field equated with mapping','Compare actual source value, normalize only safe formatting','test_global_hardening'),
 ('facts','P1','Narrative prompt inclusion counted as report retention','Source existed in bundle but not output','Conservative actual-output accounting, flag paraphrases for review','test_global_hardening'),
 ('facts','P1','Meeting time became loss time','Scalar time selection lacked event context','Verify incident/discovery context; preserve typed events','test_global_hardening'),
 ('facts','P1','Initial estimate became intimated loss','estimated_loss mapped directly into md_intimated_loss','Separate initial_estimate, intimated loss and formal claim fields','test_claim_amount_business'),
 ('policy','P0','Largest rupee figure selected as headline SI','Dictionary flattening ranked amounts by magnitude','Preserve labels and applicability uncertainty','test_global_hardening'),
 ('policy','P1','Supported unresolved monetary provision disappeared from report','Applicability filtering also removed extracted values','Labelled policy reference values in Builder and both renderers','test_policy_report_data'),
 ('policy','P1','Supplied policy described as not supplied','Skipped structure extraction meant no contract source','Separate documentary presence from extraction status','test_global_hardening'),
 ('facts','P1','CCTV status ended in a truncated negation','100-character regex and count-only fast path','Preserve complete CCTV source line and functionality status','test_global_hardening'),
 ('state','P0','Field-cache sanitized names collided across identities','Lossy ref sanitizer without identity check','Digest suffix; legacy read requires exact embedded reference','test_global_hardening'),
 ('state','P0','Concurrent JSON cache/report writes lost state','Read-modify-write was unprotected or truncate-in-place','Bounded thread locks plus interprocess locks and atomic replace','test_global_hardening'),
 ('state','P1','Explicit deletion resurrected from common cache','Empty values ignored during merge','Remove explicitly blank common entries','test_global_hardening'),
 ('state','P1','Derived refresh discarded manual narrative','Stale-field removal ignored provenance','Preserve manual edits and original evidence provenance','test_global_hardening'),
 ('state','P0','Manual edits crossed department/report profiles','Overrides keyed only by case','Profile-scoped edits with legacy report-specific fields excluded','test_global_hardening'),
 ('state','P1','Saved narrative reused after source change','Asset marker did not bind source revision','Bind source revision; completed assets own intentional blanks','test_global_hardening'),
 ('cost','P0','Report assembly/force regeneration dispatched narrative','Read path called generation-capable resolver','Explicit preparation only; force flag cannot pay on read/render','test_full_workflow'),
 ('render','P0','Concurrent renders shared mutable formatting/snapshots','Module globals and in-place factual normalization','Context-local state, isolated render copies, canonical snapshot','test_report_quality_contract'),
 ('render','P0','Concurrent downloads overwrote another revision','Official filenames shared one output path','Unique output directory per download','test_full_workflow'),
 ('cost','P0','Independent application workers could generate the same narrative twice','Thread-only lock and shared temporary asset filename','Interprocess asset lock, saved-state recheck and unique atomic replacement','test_global_concurrency'),
 ('unknown','P1','Unimplemented Marine/Fire FSR silently borrowed another layout','Schema fallback accepted unsupported department','Explicit REPORT_PROFILE_UNSUPPORTED','test_global_acceptance'),
 ('cost','P2','Native page prechecks repeatedly parsed the same bytes','No shared canonical inspection result','Bounded content cache, bypass cache for large PDFs','test_native_pdf_routing'),
 ('validation','P2','Legacy tests depended on live sources/storage','Hardcoded/live-case smoke drivers and Qdrant state','Isolated runner, synthetic workflows and synthetic Qdrant collections','test_chat_regression'),
 ('roles','P1','Endorsement content classifier contained backspace','Regex word boundaries were literal control characters','Restore word-boundary expression','test_integrity_gate'),
]


def main():
    latest, full = {}, []
    for path in sorted((ROOT/'audit/validation').glob('**/result.json'),
                       key=lambda p: int(p.parent.name) if p.parent.name.isdigit() else p.stat().st_mtime_ns):
        result = json.loads(path.read_text(encoding='utf-8'))
        if result.get('tier') == 'full':
            full.append((path, result))
        for row in result.get('suites', []):
            latest[row['suite']] = dict(row, result_path=str(path.relative_to(ROOT)))
    final = full[-1][1] if full else None
    remaining = [r['suite'] for r in (final or {}).get('suites', [])
                 if not latest.get(r['suite'], {}).get('passed')]
    production_changed = [name for name, digest in (final or {}).get('source_manifest', {}).items()
                          if Path(name).parts[0] in ('backend', 'frontend')
                          and hashlib.sha256((ROOT/name).read_bytes()).hexdigest() != digest]
    reconciled = bool(final and 'duration_s' in final and not remaining and not production_changed
                      and not final.get('static') and not final.get('compileall') and not final.get('diff_check'))
    rows = []
    for i, (subsystem, severity, trigger, root, repair, suite) in enumerate(ISSUES, 1):
        evidence = latest.get(suite, {})
        verified = bool(reconciled and evidence.get('passed'))
        rows.append(dict(id=f'GH-{i:03}', subsystem=subsystem, severity=severity,
            failure_class=trigger, trigger=trigger, example='Synthetic fixture in '+suite,
            current_behavior=repair, expected_behavior=repair, silent_or_explicit='previously silent; now guarded/diagnosed',
            root_cause=root, test_required=suite, repair_strategy=repair,
            status='FIXED_IN_TESTED_SCOPE' if verified else 'REPAIRED_PENDING_FINAL_VALIDATION',
            regression=evidence))
    payload = {'issues': rows, 'scope': 'Known code-review and reproduced fixture findings; not a proof of universal semantic correctness.',
               'final_full_result': str(full[-1][0].relative_to(ROOT)) if full else None,
               'full_run_failures': final.get('failures') if final else None,
               'latest_suite_failures': remaining,
               'production_changed_after_full_run': production_changed,
               'validation_note': 'Full result is retained. Follow-up tests reconcile fixture corrections; they do not rewrite the full run as a clean pass.',
               'limitations': ['Model extraction/narrative transports are scripted; no live accuracy claim.',
                 'Marine and Fire FSR report formats are unimplemented and fail explicitly.',
                 'Historical saved audit stopped before report generation; downstream stages unavailable.',
                 'Conservative material retention flags paraphrases for review rather than certifying them.',
                 'Full publication-grade layout review across every input is outside finite synthetic coverage.']}
    out = ROOT/'audit'
    (out/'global_failure_register.json').write_text(json.dumps(payload, indent=2), encoding='utf-8')
    lines = ['# Global failure register', '', payload['scope'], '', '| ID | Severity | Subsystem | Failure | First incorrect transition | Repair | Regression | Status |',
             '|---|---|---|---|---|---|---|---|']
    lines += [f"| {r['id']} | {r['severity']} | {r['subsystem']} | {r['failure_class']} | {r['root_cause']} | {r['repair_strategy']} | {r['test_required']} | {r['status']} |" for r in rows]
    lines += ['', 'Validation limitations:', ''] + ['- '+s for s in payload['limitations']]
    (out/'global_failure_register.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(len(rows), 'registered findings; final full validation:', bool(final))


if __name__ == '__main__':
    main()
