"""Task-owned sequential runner; waits for owned Windows launcher children."""
import json, os, re, subprocess, sys, time
from pathlib import Path
import psutil
root=Path(__file__).parent
out=root/'audit_sarvam_synthetic_wire_probe/final_regression'
out.mkdir(parents=True,exist_ok=True)
os.environ.update(TEMP='D:/_codex_test_temp',TMP='D:/_codex_test_temp',
    HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',NARRATIVE_WORKERS='1',PYTHONUNBUFFERED='1',
    PYTHONPATH=str(root/'_sarvam_final_guard')+os.pathsep+str(root))
for control in ('STRICT_PROVIDER_SINGLE_ATTEMPT','STRICT_RUN_MAX_COST_USD','SARVAM_DIGITISE_COST_INR_PER_PAGE','STRICT_SARVAM_RUN_MAX_INR'):
    os.environ.pop(control,None)
for suite in sys.argv[1:]:
    print('START',suite,flush=True)
    command=[str(root/'venv/Scripts/python.exe'),str(root/'tools'/f'{suite}.py')]
    path=out/f'{suite}_{time.time_ns()}.log'
    start,children=time.monotonic(),{}
    with path.open('w',encoding='utf-8') as stream:
        proc=subprocess.Popen(command,cwd=root,stdout=stream,stderr=subprocess.STDOUT)
        owner=psutil.Process(proc.pid)
        while proc.poll() is None:
            try:
                for child in owner.children(recursive=True): children[(child.pid,child.create_time())]=child
            except psutil.Error: pass
            time.sleep(.1)
        rc=proc.wait()
    def alive():
        remaining=[]
        for child in children.values():
            try:
                if child.is_running() and child.status()!=psutil.STATUS_ZOMBIE: remaining.append(child.pid)
            except psutil.Error: pass
        return remaining
    deadline=time.monotonic()+30
    while alive() and time.monotonic()<deadline: time.sleep(.1)
    output=path.read_text(encoding='utf-8',errors='replace')
    matches=re.findall(r'(\d+)\s+checks[,\s]+(\d+)\s+failed',output,re.I)
    total,failed=map(int,matches[-1]) if matches else (None,None)
    row=dict(suite=suite,command=command,return_code=rc,checks=total,failed=failed,
        passed=total-failed if total is not None else None,duration=round(time.monotonic()-start,2),
        owned_children_exited=not alive(),remaining=alive(),log=str(path),
        available_memory_mb=round(psutil.virtual_memory().available/1024**2))
    with (out/'ledger.jsonl').open('a',encoding='utf-8') as stream: stream.write(json.dumps(row)+'\n')
    print('RESULT',json.dumps(row),flush=True)
    if alive() or rc: raise SystemExit('Stopped before next suite: failure or owned child remains.')
