"""Read-only corpus smoke; no source content copied into the audit."""
from pathlib import Path
import collections
import json
import os
import socket
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.dont_write_bytecode=True
AUDIT=Path('D:/ClaimBrain_review/docint_1abc_correction_20261126')
attempts=[]


def inside(path):
    try:
        Path(os.fsdecode(path)).resolve().relative_to(ROOT)
        return True
    except (TypeError,ValueError,OSError):
        return False


def guard(event,args):
    if event in ('socket.connect','socket.getaddrinfo','socket.sendto'):
        attempts.append(event)
        raise AssertionError('offline corpus network forbidden')
    if event=='open':
        path,mode,flags=args
        if inside(path) and (any(c in (mode or '') for c in 'wax+') or flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC)):
            raise AssertionError('read-only corpus mutation forbidden')
    if event in ('os.remove','os.rmdir','os.mkdir','os.rename','os.link','os.symlink') and any(inside(p) for p in args[:2]):
        raise AssertionError('read-only corpus mutation forbidden')
    if event=='sqlite3.connect' and inside(args[0]):
        raise AssertionError('production database access forbidden')


sys.addaudithook(guard)
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',INSURED_BUSINESS_WEB_LOOKUP='false',CHAT_EXTERNAL_LOOKUP='false')
from backend.docint import analysis, gef, loader, tables
from backend.rag.ingestion import active_documents


def main():
    import hashlib
    initial_manifest={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'backend/docint').glob('*.py')}
    previous=json.loads((AUDIT.parent/'docint_1_implementation_20261126'/'real_corpus_smoke.json').read_text(encoding='utf-8'))
    cases=sorted({d['case'] for d in previous['documents']})
    counts=collections.Counter()
    classifications=collections.Counter()
    errors=[]
    started=time.monotonic()
    for case in cases:
        print('Read-only case %d/%d' % (cases.index(case)+1,len(cases)),flush=True)
        for d in active_documents(case):
            counts['total_documents']+=1
            try:
                loaded=loader.load_document(d['path'],d['name'])
                c=analysis.analyse_document(loaded)
                classifications[c['classification']['primary']]+=1
                counts['unresolved' if c['classification']['primary']=='UNRESOLVED' else 'classified']+=1
                counts['review']+=c['classification']['status']=='REQUIRES_REVIEW'
                counts['review_required_including_unresolved']+=c['classification']['review_required']
                counts['invoices']+=c['invoice'] is not None
                counts['parsing_errors']+=any('UNREADABLE' in a.get('reason','') for a in loaded['abstained'])
                counts['arithmetic_findings']+=sum(x['status']=='MISMATCH' for x in (c.get('invoice') or {}).get('checks',[]))
                counts['provider_required_documents']+=bool(c['quality']['ocr_missing_pages'])
                fresh=tables.extract_tables(loaded)
                full=c.get('full_extraction',{}).get('tables',[])
                loss=len(fresh)!=len(full) or any(len(t.rows)!=len(f['rows']) for t,f in zip(fresh,full))
                ev=gef.case_evidence([c],case)
                conflict_ids={f['fact_id'] for fs in (c.get('invoice') or {}).get('conflicts',{}).values() for f in fs}
                loss=loss or not conflict_ids <= set(ev['links'])
                counts['evidence_loss']+=bool(loss)
            except Exception as exc:
                counts['parsing_errors']+=1
                errors.append(dict(case=case,error=type(exc).__name__,message=str(exc)[:180]))
    manifest={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'backend/docint').glob('*.py')}
    payload=dict(counts=counts,classifications=classifications,cases=len(cases),seconds=round(time.monotonic()-started,2),source_manifest=initial_manifest,
        source_changed_during_run=initial_manifest!=manifest,
        errors=errors,external_transport_attempts=len(attempts),provider_network_transports=0,
        read_only_guard='all repository writes and database connects forbidden',
        limitations=['Provider-required counts mean OCR-required pages without cached artifacts; no provider was used.',
                     'Evidence-loss check covers full-table row retention and conflict-fact handoff, not independent ground-truth transcription accuracy.',
                     'No claim-specific tuning, source text, images or filenames retained.'])
    (AUDIT/'real_corpus_smoke.json').write_text(json.dumps(payload,indent=2),encoding='utf-8')
    print(json.dumps(payload,indent=2))


if __name__=='__main__':
    main()
