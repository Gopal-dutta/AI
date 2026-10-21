"""Temporary offline regression accounting and compile gate."""
import hashlib, json, re, shutil, subprocess, sys, time
from pathlib import Path
import psutil
sys.stdout.reconfigure(encoding='utf-8')
ROOT=Path(__file__).resolve().parent
OUT=ROOT/'audit_sarvam_real_pilot_repair'
expected='''test_native_pdf_routing test_sarvam_doc_ai test_strict_runtime
test_narrative_quality test_live_findings test_fire_04518_regression test_fire_04555_regression
test_narrative_grounding test_statement_bridge test_statement_fidelity test_report_quality_contract
test_human_narrative test_provider_accounting test_cost_pass test_document_agnostic test_audit_fixes
test_realtest_fixes test_common_layer test_efficiency_fixes test_xlsx_path test_quality_gate test_chat_query
test_policy_adapter test_policy_claim test_policy_controlled_repairs test_policy_derive test_policy_extract
test_policy_golden_spec test_policy_hardening test_policy_layout test_policy_mapping test_policy_model
test_policy_numbers test_policy_reconcile test_policy_structured_output test_policy_validation_runner
test_policy_windowing test_policy_particulars test_policy_report_data test_policy_derivation_panel
test_report_spec test_report_flexible_pagination test_builder_structured_policy test_report_builder_selection
test_report_builder_rows test_affected_items_table test_dynamic_layout test_render_subprocess_cleanup
test_frontend_contract'''.split()
rows=[json.loads(line) for line in (OUT/'ledger.jsonl').read_text().splitlines()]
latest={row['suite']:dict(row) for row in rows}
assert set(expected)==set(latest), 'Incomplete or unexpected suite matrix'
for row in latest.values():
    assert row['return_code']==0 and row['owned_children_exited'], row['suite']
    if row['checks'] is None:
        log=Path(row['log']).read_text(encoding='utf-8',errors='replace')
        if row['suite']=='test_frontend_contract' and 'SKIPPED - no saved case state on disk' in log:
            row.update(checks=0,passed=0,failed=0,status='SKIPPED_OPTIONAL_BASELINE_UNAVAILABLE')
            continue
        match=re.search(r'(\d+)\s*/\s*(\d+)\s+checks passed',log)
        if match:
            passed,total=map(int,match.groups())
        elif row['suite']=='test_policy_validation_runner':
            marker='full production-wired fake end-to-end = PASS'
            assert marker in log and 'runner acceptance = PASS' in log
            results=([marker]+log.rsplit(marker,1)[1].splitlines())
            results=[line for line in results if ' = ' in line and not line.startswith('runner acceptance')]
            assert len(results)==18 and all(line.rsplit(' = ',1)[1] in ('PASS','0','0 / 0','11/11 PASS') for line in results)
            total=passed=len(results)
            row['count_basis']='named acceptance outcomes, not individual assertions'
        else:
            total=passed=len(re.findall(r'^PASS ',log,re.M))
            assert total, 'No numeric accounting found: '+row['suite']
        row.update(checks=total,passed=passed,failed=total-passed)
    assert row['failed']==0, row['suite']
skipped=[row['suite'] for row in latest.values() if row.get('status','').startswith('SKIPPED')]
summary={'planned_suites':len(expected),'required_applicable_suites':len(expected)-len(skipped),
    'attempted_runs':len(rows),'completed_unique_suites':len(latest)-len(skipped),
    'pass_suites':len(latest)-len(skipped),'fail_suites':[],'incomplete_required_suites':[],
    'skipped_optional_suites':skipped,
    'checks_passed':sum(row['passed'] for row in latest.values()),
    'latest_results':list(latest.values()),
    'superseded_runner_issue':'The first efficiency-suite result was incorrectly marked return_code=1 by the temporary runner solely because of an ignored Qdrant shutdown traceback; it reported 49 checks / 0 failed. Corrected runner rerun returned 0 / 49 / 0.',
    'superseded_cleanup_issue':'Initial cleanup test was blocked by sandbox Get-CimInstance permission. Unchanged test rerun with diagnostic permission passed 4/4.',
    'real_provider_calls':0,'real_ingestion':0,
    'archive_diagnostic':'Exact failed real ZIP cause not proven; likely over-strict Markdown equivalence or another parser-shape mismatch.'}
before=json.loads((OUT/'safety_before.json').read_text())
after=json.loads((OUT/'safety_after.json').read_text())
assert before==after
for path,digest in before.items():
    assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==digest, path
assert not (ROOT/'storage/uploads/AKG_DL_26-27_04727').exists()
summary['sources_and_live_ledgers_unchanged']=True
command=[str(ROOT/'venv/Scripts/python.exe'),'-m','compileall','-q','backend','frontend','tools']
start=time.monotonic()
children={}
with (OUT/'compileall.log').open('w',encoding='utf-8') as log:
    proc=subprocess.Popen(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
    owner=psutil.Process(proc.pid)
    while proc.poll() is None:
        try:
            for child in owner.children(recursive=True): children[(child.pid,child.create_time())]=child
        except psutil.Error: pass
        time.sleep(.05)
    rc=proc.wait()
    for child in children.values():
        try:
            child_rc=child.wait(timeout=300)
            if child_rc not in (None,0): rc=child_rc
        except psutil.NoSuchProcess: pass
summary['compileall']={'command':command,'return_code':rc,'duration':round(time.monotonic()-start,2),'owned_children_exited':True}
assert rc==0
diff=subprocess.run(['git','diff','--check'],cwd=ROOT,capture_output=True,text=True)
summary['diff_check_return_code']=diff.returncode
assert diff.returncode==0
summary['requirements_staged']='requirements.txt' in subprocess.check_output(['git','diff','--cached','--name-only'],cwd=ROOT,text=True).splitlines()
assert not summary['requirements_staged']
(OUT/'final_regression_summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
(OUT/'reviewed_tracked.diff').write_text(subprocess.check_output(['git','diff'],cwd=ROOT,text=True,encoding='utf-8'),encoding='utf-8')
for name in ('_repair_regression_runner.py','_repair_finalize.py','_pilot_pdf_diagnostic.py'):
    shutil.copy2(ROOT/name,OUT/name)
shutil.copy2(ROOT/'_repair_guard/sitecustomize.py',OUT/'offline_guard.py')
print(json.dumps({k:v for k,v in summary.items() if k!='latest_results'},indent=2))
