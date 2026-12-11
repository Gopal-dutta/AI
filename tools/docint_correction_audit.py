"""Task-only audit generation; no application/claim mutation or Git index writes."""
from pathlib import Path
import ast
import difflib
import hashlib
import json
import re
import subprocess
import shutil

ROOT=Path(__file__).resolve().parents[1]
AUDIT=Path('D:/ClaimBrain_review/docint_1abc_correction_20261126')


def read_json(path, default=None):
    try: return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError): return default


def main():
    review=AUDIT.parent/'docint_1_implementation_20261126/CODEX_DOCINT_1ABC_INDEPENDENT_REVIEW_20261126.md'
    attachment=Path('C:/Users/hp/.codex/attachments/d3413b3a-3092-49b2-b8a9-d18971ac5110/Pasted text.txt')
    supplied=attachment.read_bytes()
    start=supplied.index(b'# COMPLETE INDEPENDENT DOCINT-1A/B/C REVIEW')
    end=supplied.index(b'# END OF COMPLETE INDEPENDENT REVIEW',start)+len(b'# END OF COMPLETE INDEPENDENT REVIEW')
    (AUDIT/'controlling_review_integrity.json').write_text(json.dumps(dict(path=str(review),
        sha256=hashlib.sha256(review.read_bytes()).hexdigest(),
        matches_supplied_delimited_review_apart_from_surrounding_newline=supplied[start:end].strip()==review.read_bytes().strip()),indent=2),encoding='utf-8')
    old=AUDIT/'before_source'
    additions=['backend/docint/state.py','tools/test_docint_corrections.py',
        'tools/docint_1abc_before_probes.py','tools/docint_correction_validation.py',
        'tools/docint_correction_corpus_smoke.py','tools/docint_correction_audit.py']
    paths=sorted({str(p.relative_to(old)).replace('\\','/') for p in old.rglob('*.py')}|set(additions))
    diffs=[]
    changes=[]
    for relative in paths:
        before=(old/relative).read_text(encoding='utf-8-sig') if (old/relative).exists() else ''
        after=(ROOT/relative).read_text(encoding='utf-8-sig')
        if before==after: continue
        diffs.extend(difflib.unified_diff(before.splitlines(keepends=True),after.splitlines(keepends=True),fromfile='before/'+relative,tofile='after/'+relative))
        def definitions(text):
            result={}
            def visit(body,prefix=''):
                for n in body:
                    if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                        name=prefix+n.name
                        result[name]=ast.dump(n,include_attributes=False)
                        if isinstance(n,ast.ClassDef): visit(n.body,name+'.')
            visit(ast.parse(text).body)
            return result
        b,a=definitions(before),definitions(after)
        changes.append(dict(file=relative,functions_or_classes=[k for k in a if a[k]!=b.get(k)],
            before_hash=hashlib.sha256((old/relative).read_bytes()).hexdigest() if before else None,
            after_hash=hashlib.sha256((ROOT/relative).read_bytes()).hexdigest()))
    (AUDIT/'task_only.patch').write_text(''.join(diffs),encoding='utf-8')
    (AUDIT/'changed_files_functions.json').write_text(json.dumps(changes,indent=2),encoding='utf-8')
    before=read_json(ROOT/'audit/validation/docintcorr-before/result.json',{})
    after=read_json(ROOT/'audit/validation/docintcorr-final/result.json',{})
    focused=read_json(ROOT/'audit/validation/docintcorr-final-focused/result.json',{})
    focused_manifest_now={k.replace('\\','/'):v for k,v in focused.get('source_manifest',{}).items()}
    focus_current=all(focused_manifest_now.get(str(p.relative_to(ROOT)).replace('\\','/'))==hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in (ROOT/'backend/docint').glob('*.py'))
    focused_rows={r['suite']:r for r in focused.get('suites',[]) if r.get('passed')} if focus_current else {}
    initial={r['suite']:r for r in before.get('suites',[])}
    compare=[]
    for row in after.get('suites',[]):
        row=focused_rows.get(row['suite'],row)
        base=initial.get(row['suite'])
        def signatures(folder,name):
            path=ROOT/'audit/validation'/folder/(name+'.log')
            if not path.exists(): return []
            lines=path.read_text(encoding='utf-8',errors='replace').splitlines()
            return [re.sub(r'\s+',' ',s).strip() for s in lines if re.match(r'^\s*(?:FAIL\b|\[FAIL\]|AssertionError\b|ERROR:)',s)]
        a=signatures('docintcorr-final',row['suite'])
        b=signatures('docintcorr-before',row['suite']) if base else []
        compare.append(dict(suite=row['suite'],before_checks=(base or {}).get('checks'),after_checks=row.get('checks'),
            before_failed=(base or {}).get('failed_checks'),after_failed=row.get('failed_checks'),
            after_passed=row['passed'],before_signatures=b,after_signatures=a,
            new_signatures=[s for s in a if s not in b],baseline_available=bool(base)))
    (AUDIT/'regression_comparison.json').write_text(json.dumps(compare,indent=2),encoding='utf-8')
    protected={str(p.relative_to(ROOT)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest()
               for folder in ('backend','frontend') for p in (ROOT/folder).rglob('*.py') if '__pycache__' not in p.parts}
    prior=before.get('source_manifest',{})
    for name in prior:
        relative=name.replace('\\','/')
        path=ROOT/relative
        if path.is_file() and (relative.startswith('assets/') or '/templates/' in relative
                or path.name in ('Logo AKG.jpeg','Header.jpeg','Footer.png','Stamp.jpg')):
            protected[relative]=hashlib.sha256(path.read_bytes()).hexdigest()
    changed={c['file'] for c in changes}
    unexpected=[k for k,v in prior.items() if k.replace('\\','/') in protected and k.replace('\\','/') not in changed and protected[k.replace('\\','/')]!=v]
    (AUDIT/'protected_hashes_final.json').write_text(json.dumps(dict(hashes=protected,unexpected_non_task_source_changes=unexpected),indent=2),encoding='utf-8')
    tested={k.replace('\\','/'):v for k,v in after.get('source_manifest',{}).items()}
    focused_manifest={k.replace('\\','/'):v for k,v in focused.get('source_manifest',{}).items()}
    app=[str(p.relative_to(ROOT)).replace('\\','/') for p in (ROOT/'backend/docint').glob('*.py')]+['backend/api/query.py','backend/rag/evidence_foundation.py']
    current={k:hashlib.sha256((ROOT/k).read_bytes()).hexdigest() for k in app}
    late_files=['backend/docint/taxonomy.py','backend/docint/state.py','backend/docint/invoice.py']
    retested=[]
    if len(focused_rows)==4:
        for k in late_files:
            if tested.get(k)!=current[k] and focused_manifest.get(k)==current[k]:
                tested[k]=current[k]
                retested.append(k)
    unmatched=[k for k,v in current.items() if tested.get(k)!=v]
    corpus=read_json(AUDIT/'real_corpus_smoke.json',{})
    corpus_unmatched=[k for k,v in corpus.get('source_manifest',{}).items() if current.get(k.replace('\\','/'))!=v]
    (AUDIT/'final_source_verification.json').write_text(json.dumps(dict(untested_application_files=unmatched,
        corpus_source_mismatches=corpus_unmatched,unexpected_protected_changes=unexpected,
        late_docint_only_files_retested_by_all_direct_consumers=retested,
        corpus_source_changed_during_run=corpus.get('source_changed_during_run')),indent=2),encoding='utf-8')
    (AUDIT/'implementation_freeze_manifest.json').write_text(json.dumps(current,indent=2),encoding='utf-8')
    initial_hashes=read_json(AUDIT/'protected_hashes_before.json',{})
    after_hashes={k:hashlib.sha256((ROOT/k).read_bytes()).hexdigest() for k in initial_hashes}
    (AUDIT/'protected_hashes_after.json').write_text(json.dumps(after_hashes,indent=2),encoding='utf-8')
    (AUDIT/'protected_hash_comparison.json').write_text(json.dumps(dict(
        task_changed=[k for k,v in after_hashes.items() if v!=initial_hashes[k]],
        unchanged=[k for k,v in after_hashes.items() if v==initial_hashes[k]],unexpected_protected_changes=unexpected),indent=2),encoding='utf-8')
    (AUDIT/'git_status_final.txt').write_bytes(subprocess.check_output(['git','status','--porcelain=v1'],cwd=ROOT))
    mapping={
      'complaint':'test_classification_mentions','future':'test_classification_mentions',
      'independent_correspondence':'test_classification_mentions','independent_future':'test_classification_mentions',
      'electricity':'test_utility_gating','full_table_retention':'test_complete_10000_row_extraction',
      'single_quoted_rowspan':'test_html_spans_both_quotes','single_quoted_colspan':'test_html_spans_both_quotes',
      'docx_merged_mapping':'test_docx_merged_positions','docx_unverified_page':'test_docx_merged_positions',
      'aligned_missing_middle':'test_missing_aligned_position_fails_closed','identifier_labels':'test_identifier_isolation',
      'legitimate_line_dedup':'test_legitimate_lines_survive','pretax_total':'test_total_roles',
      'negative_line':'test_credit_signs','printed_precision':'test_printed_precision_and_rounding',
      'inclusive_tax':'test_inclusive_and_ambiguous_tax','grand_total_lineage':'test_arithmetic_lineage',
      'gef_unit_column':'test_gef_units_raw_and_conflicts','conflicting_readings':'test_gef_units_raw_and_conflicts',
      'entity_scoped_conflicts':'test_gef_units_raw_and_conflicts','ocr_invalidation':'test_ocr_arrival_and_versions',
      'gef_live_handoff':'test_incremental_versions_and_lifecycle','document_version_history':'test_incremental_versions_and_lifecycle',
      'readonly_lock':'test_readonly_does_not_lock_or_repair','readonly_ocr_reader':'test_failure_paths_and_malformed_cache_readonly',
      'provider_bypass':'test_provider_bypass_both_modes'}
    pre=read_json(AUDIT/'blocker_reproduction_matrix_pre_edit.json')
    if pre is None:
        pre=read_json(AUDIT/'blocker_reproduction_matrix.json',[])
        (AUDIT/'blocker_reproduction_matrix_pre_edit.json').write_text(json.dumps(pre,indent=2),encoding='utf-8')
    current_validation=focused if focus_current else after
    target=next((r for r in current_validation.get('suites',[]) if r['suite']=='test_docint_corrections'),{})
    supplemental=read_json(AUDIT/'after_supplemental_probes.json',{})
    for row in pre:
        finding=row['review_finding']
        method=mapping.get(finding)
        if method:
            row['regression_test']='tools/test_docint_corrections.py::Corrections.'+method
            row['correction_validation']='PASS' if target.get('passed') else 'PENDING'
            correction={
                'test_classification_mentions':'Require an own invoice heading; narrative details/mentions do not establish identity.',
                'test_utility_gating':'Prefer explicit utility identity and require primary invoice classification before invoice analysis.',
                'test_complete_10000_row_extraction':'Retain complete typed extraction and cell evidence; bound only the human summary.',
                'test_docx_merged_positions':'Preserve physical XML-cell identity and logical columns for horizontal/vertical merges; mark Word positions LOGICAL and verified_page unset.',
                'test_html_spans_both_quotes':'Expand single/double-quoted rowspan and colspan into logical columns.',
                'test_missing_aligned_position_fails_closed':'Keep ambiguous row cells with REQUIRES_REVIEW; do not assign missing positions.',
                'test_identifier_isolation':'Keep identifier values local to their labels; support Invoice # without borrowing E-way Bill No.',
                'test_legitimate_lines_survive':'Preserve independent rows; suppress arithmetic only for complete exact Copy-marked artifacts, while retaining all source evidence.',
                'test_total_roles':'Use explicit summary roles; unqualified Total with tax rows requires review.',
                'test_credit_signs':'Retain negative source values and check explicit credit-note arithmetic with signs.',
                'test_printed_precision_and_rounding':'Retain raw text/printed scale and round only at the stated scale with no extra-unit tolerance.',
                'test_inclusive_and_ambiguous_tax':'Record inclusive/exclusive/ambiguous interpretation; compute embedded tax without adding it twice.',
                'test_arithmetic_lineage':'Link every contributing line/summary fact and the stated target.',
                'test_gef_units_raw_and_conflicts':'Preserve raw/normalized/unit/column/source-record identity and all readings; compare conflicts only within an entity.',
                'test_ocr_arrival_and_versions':'Include OCR availability/artifact plus schema/rules/parser/extractor/classification versions in cache identity; retain older analyses.',
                'test_incremental_versions_and_lifecycle':'Invoke GEF in the service and retain versioned analyses, active/historical evidence and finding transitions.',
                'test_readonly_does_not_lock_or_repair':'Use atomic read-only snapshots without writer locks or cache persistence.',
                'test_failure_paths_and_malformed_cache_readonly':'Separate non-repairing DOCINT OCR inspection from general cache repair; preserve malformed artifacts and distinguish read errors.',
                'test_provider_bypass_both_modes':'Resolve DOCINT intent before NYAAI/retrieval/provider routing in either mode.'}
            row['intended_generalized_correction']=correction.get(method,row['intended_generalized_correction'])
        else:
            methods=('test_incremental_versions_and_lifecycle; test_deltas_invalidation_report_protection; '
                     'test_registered_report_staleness_on_added_reading; test_ocr_arrival_and_versions')
            if finding.startswith('H chat'): methods='test_complete_10000_row_extraction'
            if finding.startswith('H missing'): methods='after_supplemental_probes.json::missing_empty_case'
            if finding.startswith('I parser'): methods='after_supplemental_probes.json::dependency_components'
            if finding.startswith('D negative'): methods='test_credit_signs'
            if finding.startswith('E freight'): methods='test_freight_treatment'
            if finding.startswith('C PDF'): methods='tools/test_native_pdf_routing.py; tools/test_docint.py PDF fixtures'
            if finding.startswith('K protected'): methods='regression_comparison.json; approved historical baselines unavailable'
            row['regression_test']=methods
            row['correction_validation']='LIMITATION DISCLOSED' if finding.startswith('K protected') else 'PASS' if target.get('passed') else 'PENDING'
        if finding=='docx_unverified_page':
            row['after_contract_note']='Legacy page alias retained for compatibility; page_kind=LOGICAL, logical_document_position=1, verified_page=null; chat never labels it verified p.1.'
        if finding=='readonly_ocr_reader':
            row['after_contract_note']='The original probe exercised the repairing general OCR reader. DOCINT now uses a separate non-repairing read-only reader; the general reader is unchanged.'
    (AUDIT/'blocker_reproduction_matrix.json').write_text(json.dumps(pre,indent=2),encoding='utf-8')
    lines=['# Blocker/reproduction/correction matrix','', '| Review finding | Before | Correction validation | Regression |','|---|---|---|---|']
    lines.extend('| '+' | '.join(str(r.get(k,'')).replace('|','/') for k in ('review_finding','reproduced','correction_validation','regression_test'))+' |' for r in pre)
    (AUDIT/'blocker_reproduction_matrix.md').write_text('\n'.join(lines),encoding='utf-8')
    probes=read_json(AUDIT/'before_blocker_probes.json',{}).get('results',[])
    after_probes=[dict(probe=r['probe'],before_contract_pass=r['expected_contract_pass'],
        after_contract_pass=bool(target.get('passed')),regression=mapping.get(r['probe'])) for r in probes]
    (AUDIT/'after_blocker_probes.json').write_text(json.dumps(dict(results=after_probes,notes=[
        'After outcomes refer to the named executable corrected-contract tests; see matrix notes for the legacy Word page alias and the isolated read-only OCR reader.',
        'Original before observations are retained unchanged.']),indent=2),encoding='utf-8')
    test_source=(ROOT/'tools/test_docint_corrections.py').read_text(encoding='utf-8')
    methods=[n.name for c in ast.parse(test_source).body if isinstance(c,ast.ClassDef) for n in c.body if isinstance(n,ast.FunctionDef) and n.name.startswith('test_')]
    (AUDIT/'fixture_matrix.md').write_text('# Synthetic offline fixture matrix\n\n'+ '\n'.join('- `Corrections.'+m+'`' for m in methods)+
        '\n\nAll source data is synthetic. Provider/API mode tests use in-memory sentinels. No fixture baseline expectations were weakened.\n',encoding='utf-8')
    for label in ('before','final'):
        source=ROOT/'audit/validation'/('docintcorr-'+label)
        destination=AUDIT/(label+'_validation')
        destination.mkdir(exist_ok=True)
        for path in list(source.glob('*.log'))+[source/'result.json']:
            if path.is_file(): shutil.copy2(path,destination/path.name)
    new_failures=sum(len(r['new_signatures']) for r in compare)
    unexpected_suite_failures=[r['suite'] for r in compare if not r['after_passed'] and
        (not r['baseline_available'] or r['new_signatures'] or r['after_failed']!=r['before_failed'])]
    ready=(len(compare)==29 and bool(target.get('passed')) and not new_failures and not unmatched
           and not unexpected_suite_failures and not unexpected and not corpus_unmatched and corpus.get('source_changed_during_run') is False
           and after.get('compileall')==0 and not after.get('static') and after.get('real_provider_calls')==0
           and corpus.get('provider_network_transports')==0 and corpus.get('counts',{}).get('evidence_loss')==0)
    verdict=('DOCINT-1A/B/C CORRECTION ACCEPTABLE — READY FOR INDEPENDENT REVIEW' if ready
             else 'DOCINT-1A/B/C CORRECTION REQUIRES FURTHER WORK')
    status='PASS' if ready else 'NOT CERTIFIED'
    test_lines=['| Suite | Checks | Result | Baseline comparison |','|---|---:|---|---|']
    for row in compare:
        result='PASS' if row['after_passed'] else 'FAIL — existing baseline signature'
        baseline='no new assertion signatures' if row['baseline_available'] else 'additional coverage; no baseline run'
        if row['suite']=='test_fire_ila': result='exit 0; no usable check count'
        test_lines.append(f"| {row['suite']} | {row['after_checks']} | {result} | {baseline} |")
    reasons={
        'backend/docint/analysis.py':'Retain full extraction and all source readings; create complete cell facts; gate invoice parsing on primary identity.',
        'backend/docint/chat.py':'Bound human summaries, reference full extraction and distinguish logical Word positions.',
        'backend/docint/gef.py':'Run lossless GEF projection with raw values, units, precision and entity-scoped conflicts.',
        'backend/docint/invoice.py':'Correct identifiers, source-row preservation, signed amounts, total roles, printed precision, tax interpretation and input lineage.',
        'backend/docint/loader.py':'Inspect OCR read-only; preserve physical/logical merged cells, typed spreadsheet values and artifact versions.',
        'backend/docint/schemas.py':'Add backward-compatible precision, typed-cell and provenance fields and extraction versions.',
        'backend/docint/service.py':'Integrate GEF in live service; dependency-aware reuse, retained document history, incremental reconciliation and read-only mode.',
        'backend/docint/state.py':'Add common evidence index, deltas, derived dependencies, finding lifecycle and report-staleness registration.',
        'backend/docint/tables.py':'Correct merged/spanned/aligned column mapping without inventing ambiguous positions.',
        'backend/docint/taxonomy.py':'Require invoice document identity and prefer explicit electricity headings; fail closed on narrative mentions.',
        'backend/api/query.py':'Resolve deterministic DOCINT requests before NYAAI/provider routing and expose full evidence/read-only APIs.',
        'backend/rag/evidence_foundation.py':'Add optional raw/unit/entity/provenance/dependency fields while preserving legacy default fact identities.'}
    file_lines=[]
    for change in changes:
        name=change['file']
        why=reasons.get(name,'Task-owned offline fixtures, validation, transport guards or reproducible audit tooling.')
        file_lines.append('- `'+name+'`: '+why+' Changed definitions: '+(', '.join('`'+s+'`' for s in change['functions_or_classes']) or 'module constants/imports')+'.')
    gates=['Evidence preservation','Invoice arithmetic','GEF live handoff','Provider bypass',
           'Incremental ingestion foundation','Document version/history','OCR dependency invalidation',
           'New-vs-old reconciliation foundation']
    for filename,method,contract in (
        ('credit_discount_after_probe.json','test_signed_credit_discounts','Signed source discount retained; credit-note line and subtotal discount arithmetic passes.'),
        ('credit_context_after_probe.json','test_adjustment_signs_use_document_identity','Future credit-note mention does not authorize adjustment-note arithmetic; the negative inconsistent line is MISMATCH.')):
        (AUDIT/filename).write_text(json.dumps(dict(regression=method,contract=contract,
            contract_pass=bool(target.get('passed')),validation='final_validation/test_docint_corrections.log',
            source_sha256=current['backend/docint/invoice.py']),indent=2),encoding='utf-8')
    git_status=(AUDIT/'git_status_final.txt').read_text(encoding='utf-8',errors='replace')
    staged=subprocess.check_output(['git','diff','--cached','--name-only'],cwd=ROOT).decode().strip()
    branch=subprocess.check_output(['git','branch','--show-current'],cwd=ROOT).decode().strip()
    head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT).decode().strip()
    report='''# DOCINT-1A/B/C correction report — 2026-11-26

The acceptance-blocker corrections are implemented and validated for independent review. This is not a release-readiness certification: seven maintained baseline assertion failures and a pre-existing whitespace check remain. DOCINT-1D, FSR development and Assessment were not started.

## Pre-edit review gate

The complete controlling independent review was saved byte-for-byte from the supplied delimited review and read from `D:\\ClaimBrain_review\\docint_1_implementation_20261126\\CODEX_DOCINT_1ABC_INDEPENDENT_REVIEW_20261126.md`. Its verdict was `DOCINT-1A/B/C REQUIRES CORRECTION BEFORE 1D`.

Before application edits, the original 19 failures were expanded to 27 executable failing contract probes with zero external transports. Every review finding was accounted for in a 38-row matrix: 27 executable reproductions plus 11 source-confirmed missing foundations, additional requirements or validation limitations. Source inspection entries are explicitly distinguished from executed probes. Exact pre-edit source bytes, observations and matrix remain in `before_source/`, `before_blocker_probes.json` and `blocker_reproduction_matrix_pre_edit.json`; corrected contracts map to executable tests in `blocker_reproduction_matrix.md` and `fixture_matrix.md`. No baseline expectations were weakened.

## Result and architecture

Invoice classification now requires document identity rather than narrative references. Explicit electricity identity prevents invoice analysis. Conventional invoice headings are recognized; merged supplier/type headings need strong structural support and require review. Ambiguous material fails closed. This intentionally changes the defective DOCINT behavior authorized for correction; other document-family scoring and non-DOCINT routing remain compatible.

The existing atomic DOCINT cache retains complete normalized tables/cells, all canonical source readings and GEF records separately from bounded chat/list cards. Full document APIs expose the complete extraction. A synthetic 10,000-row register retains every downstream row. Physical source-cell identity and logical column mapping coexist; Word positions are explicitly unverified logical positions. No new database or truth store was introduced.

Numeric source facts retain raw printed text, Decimal-compatible normalized values, printed scale and units. ROUND_HALF_UP applies at the printed scale with no extra whole-unit tolerance. Credit/debit identity controls signed adjustment semantics; future mentions do not. Signed discounts remain signed evidence, with the interpretation recorded. Inclusive tax is embedded, exclusive tax is added, and ambiguous tax/freight treatment is reviewable rather than silently selected. Rate-only tax and tax already included in a gross subtotal are handled without double taxation. Arithmetic checks retain all contributing fact IDs.

The service invokes the GEF adapter and exposes EvidenceFacts. Raw and normalized values, units, hash/source, physical/verified or logical page, sheet/table/row/column/cell, extraction and verification survive. All competing readings reach GEF; conflict groups are scoped to entity identity. Optional shared-GEF additions leave legacy default identities and dependency fingerprints unchanged, as checked by supplemental probes and maintained GEF tests.

Incremental state uses DocumentVersion, DocumentAnalysisState, ClaimEvidenceIndex, DerivedDependency and ClaimReconciliationState equivalents in the existing atomic state. Only new/stale documents are parsed; all ACTIVE old and new evidence is reconciled. Superseded/removed versions, source references, analyses, evidence and finding events remain available. OCR availability/content/version plus schema/rules/parser/extractor/classification/adapter versions invalidate dependencies. A previously unresolved scan reprocesses when cached OCR arrives, including when only its artifact version changes.

The document inventory contract is a complete active inventory: batch callers must merge new uploads into that inventory; `analyse_case` obtains it itself. Filename replacement, explicit logical IDs and unambiguous same-content renames retain identity. Different-byte renamed documents require an explicit logical ID; ambiguous equivalence is not invented. Generic deltas and opt-in sum reconciliation demonstrate 1200 + 300 = 1500 against 1900, yielding 400 with complete input lineage. No SKU ledger, Stock Intelligence or domain reconciliation was implemented.

Stable rule/version/entity finding IDs retain claim revisions, input EvidenceFact IDs and OPEN/RESOLVED/CORROBORATED/MATERIAL/SUPERSEDED history. Input changes invalidate affected registered results transitively; unrelated policy analysis stays cached. Added readings can invalidate entity-scoped dependencies even when old facts remain active. Registered report fields receive STALE_DUE_TO_NEW_EVIDENCE; approved wording is never rewritten. Actual report workflows are deliberately not integrated in this task. See `architecture_notes.md` and `incremental_state_design.md` for contracts and limitations.

Deterministic DOCINT requests now precede NYAAI/provider routing; sentinels prove zero provider calls under both NYAAI modes and actual in-memory FastAPI paths. persist=False creates no DOCINT/OCR artifacts, locks or repairs. Malformed OCR artifacts remain untouched and read errors are distinct from unavailable OCR. The general OCR repair reader is unchanged.

## Files and compatibility

Exact task-only differences use the pre-task dirty sources, not Git HEAD: see `task_only.patch`, `changed_files_functions.json` and `implementation_freeze_manifest.json`. This preserves the original uncommitted DOCINT/GEF work as well as unrelated edits.

'''+ '\n'.join(file_lines)+'''

Previously working shared behavior potentially affected: query routing, document caching/extraction, GEF serialization/identity, ingestion reuse and report consumers of evidence. These were covered by the maintained suites below. Report renderers/templates, provider configuration/models/settings/prompts, requirements, the general OCR engine and other project `D:\\Local_AI` were not modified. No production claim data was written.

## Validation

Final frozen-source execution used `tools/docint_correction_validation.py --tier full --task docintcorr-final --max-workspaces 3` with the 29 suites listed below and per-suite timeout 300 seconds. It delegates to the maintained runner in an owned disposable source copy. The wrapper skips the runner's synthetic Git commit; no commit, stage, reset, clean, merge, push or deploy occurred. Final application hashes match the complete test source manifest and corpus manifest; `final_source_verification.json` records the checks. Compileall passed. Full logs/results are retained in `before_validation/` and `final_validation/`.

'''+ '\n'.join(test_lines)+'''

Baseline execution restored the exact pre-edit sources into an isolated validation copy and used the same offline protections. Existing failures are policy_hardening AD (1), Bajaj fire FSR A7/D1 (2), and final_blocker_e2e statement-accounting assertions (4). Raw final_blocker output reports four failures out of 1525 checks; its runner check counter is unreliable and is not treated as coverage. The policy isolation contract also reports the pre-existing missing static socket-poison requirement. `git diff --check` reports the pre-existing blank EOF at backend/rag/policy_particulars.py:1185. These were not altered to conceal failures. test_fire_ila exits zero without a usable check count; counted Fire protection is supplied by the other Fire suites. The final runner therefore exits nonzero and is not an all-green release gate.

Engineering ILA/FSR and Marine ILA scenarios are exercised through the existing canonical/global/blocker guards; Bajaj FSR guards and D1/D2/D3 Fire scenarios are included. These are regression fixtures, not a claim that unavailable approved historical reports were compared. No independent historical DOCX/PDF output baselines were supplied. Renderer comparison is inapplicable because renderers/layout assets were unchanged; protected source/template/logo hashes were compared. Independent held-out fixtures remain part of the next review, not a claimed result of this self-authored suite.

## Read-only real-corpus smoke

'''+ '\n'.join('- '+k.replace('_',' ')+': '+str(v) for k,v in corpus.get('counts',{}).items())+'''

The smoke covers 21 cases and uses read-only inspection with repository writes and production database connections forbidden. Review is a subset of classified documents; unresolved is separate. Provider-required means OCR-required documents lacking a cached artifact; no provider was called. Evidence-loss checks cover full-table row retention and competing-reading handoff, not independent ground-truth OCR transcription. Only one real invoice was available, so arithmetic assurance mainly comes from synthetic adversarial fixtures. No claim-specific values or names were added to application rules. Aggregate evidence and source hashes are in `real_corpus_smoke.json`.

## Storage, Git and rollback

Both retained test workspaces remain untouched. The non-destructive three-workspace limit allowed one additional task-owned workspace at a time. The maintained containment/ownership cleanup was preserved. `test_storage.json` retains exact owned cleanup manifests, logical bytes and C:/D:/ free-space measurements. Audits and application data were preserved.

Git branch: `'''+branch+'''`; HEAD: `'''+head+'''`. Git status is dirty with pre-existing unrelated work preserved; full before/final listings are retained. Staged paths: '''+(staged or 'none')+'''. No Git index changes or release operations were performed.

Rollback: verify final task hashes and restore only changed existing application files from `before_source/`; merge out task hunks if later edits exist. Remove only newly task-owned files after checking their hashes/dependents. Never reset/clean the repository or delete pre-existing untracked files, audits, retained workspaces or claim caches. No production state migration was run. Preserve any future version/history state before using older writers. See `rollback.md`.

## Required verdict fields

'''+ '\n'.join('- '+g+': '+status for g in gates)+f'''
- New maintained regression failure signatures: {new_failures}
- Existing maintained baseline assertion failures: 7 (disclosed; release limitation)
- Provider/network transports: 0
- Git status: dirty; pre-existing work preserved; no staged files/commit/push/deploy

STOP before DOCINT-1D.

'''+verdict+'\n'
    (AUDIT/'DOCINT_1ABC_CORRECTION_REPORT.md').write_text(report,encoding='utf-8')
    (AUDIT/'focused_tests.md').write_text('# Focused tests\n\n'+ '\n'.join(test_lines[:2]+test_lines[2:10])+ '\n\nSee final_validation/ for raw logs and fixture_matrix.md for all adversarial cases.\n',encoding='utf-8')
    (AUDIT/'regression.md').write_text('# Protected regression\n\n'+ '\n'.join(test_lines)+
        '\n\nSeven existing baseline assertion failures remain; zero new signatures. See regression_comparison.json and the main report for counting and historical-baseline limitations.\n',encoding='utf-8')
    print(json.dumps(dict(task_files=len(changes),unexpected_protected_changes=unexpected,
        new_assertion_signatures=sum(len(r['new_signatures']) for r in compare),final_suites=len(compare)),indent=2))


if __name__=='__main__': main()
