"""Temporary task-owned sequential runner with transport guard and integrity ledger."""
import hashlib, json, os, re, subprocess, sys, time
from pathlib import Path
import psutil
sys.stdout.reconfigure(encoding='utf-8',errors='backslashreplace')
ROOT=Path(__file__).resolve().parent
AUDIT=ROOT/'audit_sarvam_real_pilot_repair'
AUDIT.mkdir(exist_ok=True)
def snapshot():
    paths=[ROOT/'storage/credit_spend.json']
    for folder in ('04727 - Sonu - AI','storage/ocr_ledger/sarvam','storage/llm_ledger'):
        paths.extend(p for p in (ROOT/folder).rglob('*') if p.is_file())
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.exists()}
baseline=snapshot()
if not (AUDIT/'safety_before.json').exists():
    (AUDIT/'safety_before.json').write_text(json.dumps(baseline,indent=2))
else:
    assert baseline==json.loads((AUDIT/'safety_before.json').read_text()), 'Real source/ledger changed before run'
os.environ.update(TEMP='D:/_codex_test_temp',TMP='D:/_codex_test_temp',
    HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',NARRATIVE_WORKERS='1',PYTHONUNBUFFERED='1',PYTHONIOENCODING='utf-8',
    PYTHONPATH=str(ROOT/'_repair_guard')+os.pathsep+str(ROOT))
for key in ('STRICT_PROVIDER_SINGLE_ATTEMPT','STRICT_RUN_MAX_COST_USD','SARVAM_DIGITISE_COST_INR_PER_PAGE','STRICT_SARVAM_RUN_MAX_INR'):
    os.environ.pop(key,None)
for suite in sys.argv[1:]:
    command=[str(ROOT/'venv/Scripts/python.exe'),str(ROOT/'tools'/f'{suite}.py')]
    if suite=='test_native_pdf_routing':
        command.extend(['--source-folder',str(ROOT/'04727 - Sonu - AI'),'--audit',str(AUDIT)])
    log=AUDIT/f'{suite}_{time.time_ns()}.log'
    print('START',suite,flush=True)
    start=time.monotonic()
    children={}
    with log.open('w',encoding='utf-8') as stream:
        proc=subprocess.Popen(command,cwd=ROOT,stdout=stream,stderr=subprocess.STDOUT)
        owner=psutil.Process(proc.pid)
        while proc.poll() is None:
            try:
                for child in owner.children(recursive=True): children[(child.pid,child.create_time())]=child
            except psutil.Error: pass
            time.sleep(.05)
        rc=proc.wait()
        remaining=[]
        for child in children.values():
            try:
                child_rc=child.wait(timeout=300)
                if child_rc not in (None,0): rc=child_rc
            except psutil.TimeoutExpired:
                remaining.append(child.pid)
            except psutil.Error: pass
    output=log.read_text(encoding='utf-8',errors='replace')
    counts=re.findall(r'(\d+)\s+checks[,\s]+(\d+)\s+failed',output,re.I)
    total,failed=map(int,counts[-1]) if counts else (None,None)
    lines=output.splitlines()
    for i,line in enumerate(lines):
        if line.startswith('Traceback (most recent call last)') and not (i and lines[i-1].startswith('Exception ignored in:')):
            rc=rc or 1
    row=dict(suite=suite,command=command,return_code=rc,passed=total-failed if total is not None else None,
             failed=failed,checks=total,duration=round(time.monotonic()-start,2),
             owned_children_exited=not remaining,remaining=remaining,log=str(log),
             available_memory_mb=round(psutil.virtual_memory().available/1024**2))
    with (AUDIT/'ledger.jsonl').open('a',encoding='utf-8') as stream: stream.write(json.dumps(row)+'\n')
    after=snapshot()
    (AUDIT/'safety_after.json').write_text(json.dumps(after,indent=2))
    print('RESULT',json.dumps(row),flush=True)
    if remaining or rc or failed or after!=baseline:
        print(output[-3500:],flush=True)
        raise SystemExit('STOP: failed suite, owned helper, or source/ledger change')
