"""Offline three-blocker audit; isolated copies, no Git mutations or live data."""
import sys
sys.dont_write_bytecode = True
from pathlib import Path
import hashlib, json, os, re, shutil, subprocess, time, sysconfig
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_validation as rv
from tools._test_workspace import TestWorkspace
AUDIT = Path('D:/ClaimBrain_review/docint_1abc_final_three_blockers_20261127')

def main():
    mode = sys.argv[1]
    suites = [r['suite'] for r in json.loads(Path('D:/ClaimBrain_review/docint_1abc_correction_20261126/regression_comparison.json').read_text())]
    if mode == 'focused':
        suites = ['test_docint_three_blockers']
    elif (ROOT/'tools/test_docint_three_blockers.py').exists():
        suites = ['test_docint_three_blockers'] + suites
    runs = []
    with TestWorkspace('docint-three-'+mode, max_active=3) as w:
        sandbox = w.path/'source'; sandbox.mkdir()
        files = rv.source_files()
        for p in files:
            t = sandbox/p; t.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(ROOT/p,t)
        (AUDIT/(mode+'_manifest.json')).write_text(json.dumps({str(p):hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in files},indent=2))
        (sandbox/'.env').write_text('# offline\n'+''.join(s+'\n' for s in (ROOT/'.env').read_text(encoding='utf-8-sig').splitlines() if s.startswith('CLOUD_LLM_PROVIDER=')))
        env = w.environment()
        for k in list(env):
            if any(x in k.upper() for x in ('API_KEY','SECRET','TOKEN','PASSWORD')): env.pop(k,None)
        env.update(PYTHONPATH=str(sandbox/'tools/offline_bootstrap')+os.pathsep+str(sandbox), AKG_VALIDATION_PROTECTED_ROOT=str(ROOT),PYTHONIOENCODING='utf-8',PYTHONUNBUFFERED='1',P9_SCHEMA_03986='0',PYTHONDONTWRITEBYTECODE='1')
        for k in ('REPORTS_DIR','UPLOAD_DIR','FIELD_CACHE_DIR','DOC_REPO_DIR','OCR_CACHE_DIR','LLM_LEDGER_DIR','VECTOR_DB_DIR','DOCINT_DIR'):
            env[k]=str(sandbox/'storage'/k.lower())
        tk=Path(sysconfig.get_paths()['purelib'])/'llama_index/core/_static/tiktoken_cache'
        if tk.is_dir(): env['TIKTOKEN_CACHE_DIR']=str(tk)
        for suite in suites:
            safety=AUDIT/(mode+'_'+suite+'.safety.log'); env['AKG_VALIDATION_SAFETY_LOG']=str(safety)
            log=AUDIT/(mode+'_'+suite+'.log'); start=time.monotonic()
            print('START',mode,suite,flush=True)
            with log.open('w',encoding='utf-8') as f:
                try: rc=w.run([sys.executable,'-B',str(sandbox/'tools'/(suite+'.py'))],cwd=sandbox,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=600).returncode
                except subprocess.TimeoutExpired: rc=124
            txt=log.read_text(encoding='utf-8',errors='replace'); checks,failed,evidence=rv.count_checks(txt)
            sig=[re.sub(r'\s+',' ',s).strip() for s in txt.splitlines() if re.match(r'^\s*(?:FAIL\b|\[FAIL\]|AssertionError\b|ERROR:)',s)]
            row=dict(suite=suite,rc=rc,checks=checks,failed=failed,evidence=evidence,seconds=round(time.monotonic()-start,2),signatures=sig,safety=safety.read_text().splitlines() if safety.exists() else [])
            runs.append(row); (AUDIT/(mode+'_runs.json')).write_text(json.dumps(runs,indent=2)); print(json.dumps(row),flush=True)
            if mode in ('final','frozen','verified') and suite in ('test_docint_three_blockers','test_docint_corrections','test_docint') and rc:
                break  # Fix focused/DOCINT defects before launching broader suites.
        (AUDIT/(mode+'_storage.json')).write_text(json.dumps(dict(path=str(w.path),bytes=w.check_budget(),budget=w.budget_bytes)))
        paths=[str(p.relative_to(w.path)) for p in w.path.rglob('*')]
    (AUDIT/(mode+'_cleanup.json')).write_text(json.dumps(dict(deleted_paths=paths,deleted_bytes=w.deleted_bytes,ownership_containment='TestWorkspace.cleanup',free_bytes={d:shutil.disk_usage(d).free for d in ('C:/','D:/')})))

if __name__ == '__main__': main()
