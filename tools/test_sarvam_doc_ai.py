"""Offline Document AI wire contract; every HTTP transport is fake."""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import zipfile
import copy
import logging
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
import fitz
from PIL import Image
from backend.llm import router as R
from backend import strict_runtime as S
from backend.ocr import sarvam_doc_ai as D, sarvam_ocr as O, engine as E
from backend.rag.ingestion import _extract_text_from_file

def offline(*a, **k):
    raise AssertionError('No real network allowed')
socket.socket.connect = socket.socket.connect_ex = offline
socket.create_connection = offline
CHECKS = 0
HTTP_LOG = io.StringIO()
HTTP_LOGGER = logging.getLogger('httpx')
HTTP_LOGGER.setLevel(logging.INFO)
HTTP_LOGGER.addHandler(logging.StreamHandler(HTTP_LOG))
def check(condition, message):
    global CHECKS
    CHECKS += 1
    assert condition, message
    print('PASS', message)
def stopped(fn, reason):
    try:
        fn()
    except S.StrictProviderAttemptFailed as exc:
        check(reason in exc.reason, reason)
        return
    raise AssertionError('Expected strict failure: ' + reason)

def image(path):
    Image.new('RGB', (50,50), 'white').save(path)
def pdf(path, count=2, digital=False, mixed=False):
    doc = fitz.open()
    sample = io.BytesIO(); Image.new('RGB',(50,50),'white').save(sample,format='PNG')
    for i in range(count):
        page = doc.new_page()
        if digital or (mixed and i == 0):
            page.insert_textbox(fitz.Rect(30,30,550,500), '\n'.join(
                ['Synthetic policy document. Insurance period and limits are printed clearly here.']*8))
        else:
            page.insert_image(page.rect, stream=sample.getvalue())
    doc.save(path); doc.close()

class Wire:
    def __init__(self, n=1, status='completed', polls=1, fail=None, usage=True, bad_pages=False, structured=None):
        self.n, self.status, self.polls, self.fail, self.have_usage = n,status,polls,fail,usage
        self.bad_pages = bad_pages
        self.posts = self.gets = self.poll_count = self.results = 0
        self.requests = []
        self.filename = None
        self.structured = structured
    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if request.method == 'POST':
            self.posts += 1
            if self.fail == 'post_timeout': raise httpx.ReadTimeout('secret-should-not-escape',request=request)
            if isinstance(self.fail,int): return httpx.Response(self.fail,json={'key':'secret-should-not-escape'})
            body = request.content.decode('latin1')
            import re
            self.filename = re.search(r'filename="([^"]+)"',body).group(1)
            check('name="language"\r\n\r\nen-IN' in body, 'explicit en-IN sent')
            check('name="output_format"\r\n\r\nmd' in body, 'md sent')
            return httpx.Response(201,json={'job_id':'job-synthetic','status':'pending','run_id':'vendor-run'})
        self.gets += 1
        usage = {'pages_total':self.n,'pages_processed':self.n,
                 'pages_succeeded':self.n-1 if self.status=='partially_completed' else self.n,
                 'pages_failed':1 if self.status=='partially_completed' else 0}
        if self.fail == 'usage_inconsistent': usage['pages_processed'] = self.n+1
        if path.endswith('/status'):
            self.poll_count += 1
            if self.fail == 'poll': raise httpx.ReadTimeout('secret-should-not-escape',request=request)
            terminal = self.status if self.poll_count >= self.polls else 'running'
            payload={'job_id':'job-synthetic','status':terminal,'pipeline':'digitise'}
            if self.have_usage: payload['usage']=usage
            return httpx.Response(200,json=payload)
        if path.endswith('/download-url'):
            self.results += 1
            if self.fail == 'result': return httpx.Response(503,json={'key':'secret-should-not-escape'})
            contract={'$schema':'https://api.sarvam.ai/schema', 'method':'GET',
                'url':'https://appsprodaksharpublicsa.blob.core.windows.net/output/test.zip?sig=synthetic',
                'expires_at':'2099-01-01T00:00:00Z'}
            if self.fail=='bad_url': contract['url']='https://evil.example/output.zip'
            if self.fail=='credential_header': contract['headers']={'api-subscription-key':'fake-key-never-log'}
            if self.fail=='expired': contract['expires_at']='2000-01-01T00:00:00Z'
            if self.fail=='method': contract['method']='POST'
            return httpx.Response(200,json=contract)
        assert request.url.host=='appsprodaksharpublicsa.blob.core.windows.net', 'unexpected API path/host'
        assert 'api-subscription-key' not in request.headers and 'authorization' not in request.headers
        if self.fail=='artifact': return httpx.Response(503)
        if self.fail=='invalid_zip': return httpx.Response(200,content=b'not a ZIP archive')
        fixture=json.loads((Path(__file__).parent/'fixtures/sarvam_digitise_probe.json').read_text())
        metadata=fixture['synthetic.pdf/metadata/page_001.json']
        manifest=copy.deepcopy(fixture['manifest.json'])
        for record in (manifest,manifest['documents'][0]):
            record.update(status=self.status,page_count=self.n,pages_succeeded=usage['pages_succeeded'],pages_failed=usage['pages_failed'])
        manifest['documents'][0]['folder']=self.filename
        primary=self.filename+'/'+Path(self.filename).stem+'.md'
        pages=[]
        for i in range(usage['pages_succeeded']):
            page=copy.deepcopy(metadata); page['page_num']=i+1
            page['blocks']=[dict(page['blocks'][0],block_id=f'p{i+1}-b1',reading_order=1,
                                 text=f'Independent source content on page {i+1}.')]
            if self.structured:
                page['blocks']=[dict(metadata['blocks'][0],**b) for b in self.structured['pages'][i]]
            pages.append(page)
        if self.bad_pages: pages=pages[:-1]
        if self.fail=='empty_page': pages[0]['blocks'][0]['text']=''
        if self.fail=='unlocated': pages[0]['page_num']=9
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,'w') as archive:
            if self.fail!='missing_manifest': archive.writestr('manifest.json',json.dumps(manifest))
            archive.writestr(primary,self.structured['markdown'] if self.structured else
                             '\n\n'.join(p['blocks'][0]['text'] for p in pages))
            for i,page in enumerate(pages):
                if self.fail!='missing_metadata': archive.writestr(f'{self.filename}/metadata/page_{i+1:03d}.json',json.dumps(page))
            if self.fail=='duplicate_page': archive.writestr(f'{self.filename}/metadata/page_001.json',json.dumps(pages[0]))
            if self.fail=='traversal': archive.writestr('../outside.txt','forbidden')
            if self.fail=='unexpected': archive.writestr('script.exe','forbidden')
        return httpx.Response(200,content=stream.getvalue())

def use_wire(wire):
    return patch.object(D.httpx,'HTTPTransport',side_effect=lambda **kw: httpx.MockTransport(wire))

with tempfile.TemporaryDirectory() as directory:
    base = Path(directory)
    jpg=base/'scan.jpg'; image(jpg)
    multi=base/'scan.pdf'; pdf(multi)
    native=base/'native.pdf'; pdf(native,digital=True)
    mixed=base/'mixed.pdf'; pdf(mixed,mixed=True)
    with patch.dict(os.environ,{'STRICT_PROVIDER_SINGLE_ATTEMPT':'1','LLM_MODE':'cloud',
           'OCR_CLOUD_PROVIDER':'sarvam','SARVAM_OCR_LANGUAGE':'en-IN',
           'SARVAM_DIGITISE_COST_INR_PER_PAGE':'2','STRICT_SARVAM_RUN_MAX_INR':'20',
           'SARVAM_API_KEY':'fake-key-never-log'},clear=False), \
         patch.object(D,'CACHE_DIR',base/'cache'),patch.object(D,'LEDGER_DIR',base/'inr'), \
         patch.object(R,'_LEDGER_DIR',base/'usd'),patch.object(R,'_SPEND_FILE',base/'spend.json'), \
         patch.object(D.time,'sleep',return_value=None):
        def reset_cache():
            # Only this test's explicit temporary cache files, never real data.
            for p in (base/'cache').glob('*.json'): p.unlink()
        observed=json.loads((Path(__file__).parent/'fixtures/sarvam_digitise_probe.json').read_text())
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,'w') as zipped:
            for name,value in observed.items():
                zipped.writestr(name,json.dumps(value) if name.endswith('.json') else value)
        content=D._page_content(archive.getvalue(),'synthetic.pdf',[0],'completed',
            {'pages_total':1,'pages_processed':1,'pages_succeeded':1,'pages_failed':0},'en-IN')
        check(content[1]==observed['synthetic.pdf/synthetic.md'],'unmodified live sanitized archive schema parses exactly')
        reversed_fixture=copy.deepcopy(observed)
        reversed_fixture['synthetic.pdf/metadata/page_001.json']['blocks'].reverse()
        reversed_archive=io.BytesIO()
        with zipfile.ZipFile(reversed_archive,'w') as zipped:
            for name,value in reversed_fixture.items():
                zipped.writestr(name,json.dumps(value) if name.endswith('.json') else value)
        sorted_content=D._page_content(reversed_archive.getvalue(),'synthetic.pdf',[0],'completed',
            {'pages_total':1,'pages_processed':1,'pages_succeeded':1,'pages_failed':0},'en-IN')
        check(sorted_content==content,'reading_order, not JSON array order, determines page text')
        structured=json.loads((Path(__file__).parent/'fixtures/sarvam_digitise_structured.json').read_text())
        def structured_zip(case, fault=None):
            item=copy.deepcopy(observed['manifest.json'])
            n=len(case['pages'])
            for record in (item,item['documents'][0]):
                record.update(page_count=n,pages_succeeded=n,pages_failed=0,pages_discarded=0)
            if fault=='count': item['page_count']+=1
            if fault=='folder': item['documents'][0]['folder']='wrong.pdf'
            out=io.BytesIO()
            with zipfile.ZipFile(out,'w') as zipped:
                zipped.writestr('manifest.json',json.dumps(item))
                zipped.writestr('synthetic.pdf/synthetic.md','' if fault=='markdown' else case['markdown'])
                for i,blocks in enumerate(case['pages'],1):
                    if fault=='missing' and i==n: continue
                    page=copy.deepcopy(observed['synthetic.pdf/metadata/page_001.json'])
                    page['page_num']=99 if fault=='number' and i==1 else i
                    page['blocks']=[dict(page['blocks'][0],**b) for b in blocks]
                    if fault=='empty' and i==1: page['blocks'][0]['text']=''
                    if fault=='order' and i==1: page['blocks'][1]['reading_order']=page['blocks'][0]['reading_order']
                    name=f'synthetic.pdf/metadata/page_{i:03d}.json'
                    zipped.writestr(name,json.dumps(page))
                    if fault=='duplicate' and i==1:
                        import warnings
                        with warnings.catch_warnings():
                            warnings.simplefilter('ignore',UserWarning)
                            zipped.writestr(name,json.dumps(page))
                if fault=='path': zipped.writestr('../outside.txt','not source evidence')
            return out.getvalue()
        def parse_structured(case,fault=None):
            n=len(case['pages'])
            return D._page_content(structured_zip(case,fault),'synthetic.pdf',list(range(n)),
                'completed',dict(pages_total=n,pages_processed=n,pages_succeeded=n,pages_failed=0),'en-IN')
        for case in structured:
            parsed=parse_structured(case)
            expected={i:'\n\n'.join(b['text'] for b in sorted(blocks,key=lambda b:b['reading_order']))
                      for i,blocks in enumerate(case['pages'],1)}
            check(parsed==expected,'formatted Markdown accepts metadata provenance: '+case['name'])
            reset_cache()
            n=len(case['pages'])
            wire=Wire(n=n,structured=case)
            with S.new_run('formatted-'+case['name']),use_wire(wire):
                result=D.extract_document(jpg if n==1 else multi)
                check([p['text'] for p in result['pages']]==list(expected.values()),
                      'formatted wire preserves original-page text: '+case['name'])
                check(wire.posts==1 and wire.results==1 and result['accounting']['artifact_download_count']==1,
                      'formatted wire is single attempt: '+case['name'])
        for fault in ('missing','duplicate','number','count','empty','path','folder','markdown','order'):
            try:
                parse_structured(structured[-1],fault)
            except (ValueError,KeyError):
                check(True,'structured archive fails closed: '+fault)
            else:
                raise AssertionError('Invalid structured archive accepted: '+fault)
        original_filters=list(HTTP_LOGGER.filters)
        try:
            with D._private_artifact_logs():
                HTTP_LOGGER.info('owned-download-private-marker')
                import threading
                other=threading.Thread(target=lambda:HTTP_LOGGER.info('other-thread-public-marker'))
                other.start(); other.join()
                raise ValueError('synthetic cleanup check')
        except ValueError:
            pass
        check('owned-download-private-marker' not in HTTP_LOG.getvalue() and 'other-thread-public-marker' in HTTP_LOG.getvalue(),'private logs suppressed only for download owner thread')
        check(HTTP_LOGGER.filters==original_filters,'private log filters removed even on failure')
        with S.new_run('success') as run, use_wire(Wire(polls=3)) as transport:
            result=D.extract_document(jpg,source_quality_flags=['SOURCE_IMAGE_CROPPED'])
            wire=transport.call_args # transport constructed explicitly retries=0
            check(wire.kwargs=={'retries':0},'HTTP transport retries explicitly zero')
            check(result['status']=='complete' and len(result['pages'])==1,'successful JPEG extracted')
            check(run.native_spend['INR']==2 and run.spent==0,'INR isolated from USD run spend')
            check(result['pages'][0]['source_hash']==hashlib.sha256(jpg.read_bytes()).hexdigest(),'original SHA256 provenance')
            check(result['pages'][0]['source_filename']==jpg.name and result['pages'][0]['job_id']=='job-synthetic','filename job/page provenance')
            check(result['source_quality_flags']==['SOURCE_IMAGE_CROPPED'],'cropped-source issue not repaired')
            check(run.ledger[-1]['submission_attempts']==1 and run.ledger[-1]['status_poll_count']==3,'three polls still one submission')
            check(run.ledger[-1]['result_fetch_count']==1 and run.ledger[-1]['artifact_download_count']==1,'one download-url and one artifact retrieval')
            check(run.ledger[-1]['pages_processed']==1 and run.ledger[-1]['cost_inr']=='2','observed processed-page cost')
            again=D.extract_document(jpg)
            check(again['cached'] and transport.call_count==2,'complete cache adds zero provider requests')
            check(again['source_quality_flags']==['SOURCE_IMAGE_CROPPED'],'cropping flag survives cached reuse')
            check(not (base/'spend.json').exists() and not (base/'usd').exists(),'no USD ledger or credit_spend write')
            native_result=D.extract_document(native)
            check(all(p['method']=='native_pdf' for p in native_result['pages']),'digital PDF remains native')
            check(transport.call_count==2,'native policy has no HTTP construction')
        for failure, reason in [('post_timeout','SUBMISSION_FAILED'),(429,'SUBMISSION_FAILED'),(500,'SUBMISSION_FAILED'),
                ('poll','POLL_FAILED'),('result','DOWNLOAD_URL_FAILED'),('usage_inconsistent','USAGE_UNKNOWN'),
                ('duplicate_page','ARCHIVE_FAILED'),('empty_page','ARCHIVE_FAILED'),
                ('artifact','ARTIFACT_FAILED'),('bad_url','DOWNLOAD_URL_FAILED'),
                ('credential_header','DOWNLOAD_URL_FAILED'),('expired','DOWNLOAD_URL_FAILED'),
                ('method','DOWNLOAD_URL_FAILED'),('traversal','ARCHIVE_FAILED'),
                ('unlocated','ARCHIVE_FAILED'),('missing_manifest','ARCHIVE_FAILED'),
                ('missing_metadata','ARCHIVE_FAILED'),('unexpected','ARCHIVE_FAILED'),
                ('invalid_zip','ARCHIVE_FAILED')]:
            reset_cache(); wire=Wire(fail=failure)
            with S.new_run('failure-'+str(failure)) as run,use_wire(wire):
                stopped(lambda:D.extract_document(jpg),reason)
                stopped(lambda:D.extract_document(multi),reason)
                check(wire.posts==1,'one submission/no later OCR: '+str(failure))
                check(run.reason and run.ledger[-1]['document_status']=='INCOMPLETE','fatal incomplete status')
                check(run.ledger[-1]['cost_status']==('unknown' if failure in ('post_timeout',429,500,'poll','usage_inconsistent') else 'known'),'failure cost classification')
                check(not any((base/'cache').glob('*.json')),'failed output never complete-cached')
                @S.provider
                def later(): raise AssertionError('must not reach subsequent LLM transport')
                stopped(later,reason)
        for terminal in ('partially_completed','failed','rejected'):
            reset_cache(); wire=Wire(n=2,status=terminal)
            with S.new_run(terminal) as run,use_wire(wire):
                stopped(lambda:D.extract_document(multi), 'PARTIAL_COMPLETION' if terminal=='partially_completed' else 'JOB_'+terminal.upper())
                check(wire.posts==1,'terminal failure no new job')
                check(wire.results==(1 if terminal=='partially_completed' else 0),'partial output fetched; failed/rejected stopped')
                if terminal=='partially_completed':
                    check(run.ledger[-1]['partial_pages'][0]['page']==1,'partial output retained with page provenance')
        reset_cache()
        with S.new_run('missing-usage'),use_wire(Wire(usage=False)):
            stopped(lambda:D.extract_document(jpg),'USAGE_UNKNOWN')
        reset_cache()
        with S.new_run('missing-page'),use_wire(Wire(n=2,bad_pages=True)):
            stopped(lambda:D.extract_document(multi),'ARCHIVE_FAILED')
        reset_cache()
        with patch.dict(os.environ,{'SARVAM_DIGITISE_COST_INR_PER_PAGE':''}), S.new_run('missing-rate'), use_wire(Wire()) as transport:
            stopped(lambda:D.extract_document(jpg),'CONFIG_SARVAM_DIGITISE_COST_INR_PER_PAGE')
            check(transport.call_count==0,'missing rate refuses before transport')
        with patch.dict(os.environ,{'STRICT_SARVAM_RUN_MAX_INR':'3'}), S.new_run('preflight'), use_wire(Wire(n=2)) as transport:
            stopped(lambda:D.extract_document(multi),'RUN_CAP_PREFLIGHT')
            check(transport.call_count==0,'conservative next-document cap before HTTP')
        with patch.dict(os.environ,{'STRICT_SARVAM_RUN_MAX_INR':'2'}), S.new_run('cap') as run,use_wire(Wire()):
            D.extract_document(jpg)
            stopped(lambda:D.extract_document(multi),'RUN_CAP_PREFLIGHT')
            check(run.native_spend['INR']==2,'observed INR cap reached')
        reset_cache()
        with S.new_run('multi-pdf'),use_wire(Wire(n=2)):
            result=D.extract_document(multi)
            check([p['page'] for p in result['pages']]==[1,2],'two source PDF pages correctly located')
        reset_cache()
        with S.new_run('mixed-pdf'),use_wire(Wire(n=1)):
            result=D.extract_document(mixed)
            check(result['pages'][0]['method']=='native_pdf' and result['pages'][1]['method']=='sarvam_doc_ai','mixed native page stays free')
            check(result['pages'][1]['page']==2,'mini-PDF page remapped to original page 2')
        reset_cache()
        with S.new_run('engine-pdf'),use_wire(Wire(n=2)),patch.object(E,'_load_doctr',side_effect=AssertionError('no local OCR')),patch.object(E,'_auto_rotate',side_effect=AssertionError('no Tesseract')):
            result=E.extract_pdf_text(str(multi))
            check(len(result['pages'])==2 and result['pages'][1]['job_id']=='job-synthetic','engine real PDF path preserves strict provenance without local OCR')
            check(E._load_cache(str(multi))['pages'][1]['source_hash']==result['source_hash'],'existing evidence cache reader retains source hash')
            from backend.policy_engine.adapter import stored_pages
            check(stored_pages(str(base),[multi.name])[multi.name][1]['text']==result['pages'][1]['text'],'Policy Engine reads same saved OCR pages without transport')
        from backend.rag import report_prefetch as PF, ingestion as I
        with S.new_run('prefetch-native'),use_wire(Wire()) as transport,patch.object(I,'session_upload_dir',return_value=str(base)):
            pages=PF._get_all_pages('prefetch-native',[native.name])
            check(pages and PF._PAGE_KINDS['prefetch-native'][native.name]['1']=='digital','prefetch keeps native evidence classified digital')
            check(transport.call_count==0,'prefetch native read has no OCR transport')
        reset_cache()
        with S.new_run('prefetch-fatal'),use_wire(Wire(n=2,fail='poll')),patch.object(I,'session_upload_dir',return_value=str(base)):
            stopped(lambda:PF._get_all_pages('prefetch-fatal',[multi.name]),'POLL_FAILED')
        oversized=base/'oversized.pdf'; pdf(oversized,count=11)
        with S.new_run('source-limit'),use_wire(Wire(n=11)) as transport:
            stopped(lambda:D.extract_document(oversized),'SOURCE_LIMIT')
            check(transport.call_count==0,'oversized source refuses rather than splitting jobs')
        reset_cache()
        with S.new_run('concurrent-source') as run:
            from concurrent.futures import ThreadPoolExecutor
            wire=Wire()
            def worker():
                with R.case_scope(run.case,'OCR'):
                    return D.extract_document(jpg)
            with use_wire(wire),ThreadPoolExecutor(max_workers=2) as executor:
                a,b=list(executor.map(lambda _:worker(),range(2)))
            check(wire.posts==1 and sum(p['cached'] for p in [a,b])==1,'concurrent same-source requests share one submission')
        reset_cache()
        with S.new_run('ingestion'),use_wire(Wire()) as transport,patch.object(E,'_load_cache',side_effect=AssertionError('legacy cache must not serve strict')):
            docs=_extract_text_from_file(str(jpg))
            check(docs[0].metadata['ocr_job_id']=='job-synthetic' and docs[0].metadata['source_hash'],'ingestion preserves job/hash provenance')
            check(E.extract_image_text(str(jpg))==docs[0].text,'engine and ingestion share zero-attempt complete cache')
        reset_cache()
        future_config={'STRICT_PROVIDER_SINGLE_ATTEMPT':'1','LLM_MODE':'cloud',
            'OCR_CLOUD_PROVIDER':'sarvam','SARVAM_OCR_LANGUAGE':'en-IN',
            'SARVAM_OCR_CONTENT_TYPE':'mixed','SARVAM_DIGITISE_COST_INR_PER_PAGE':'0.50',
            'STRICT_SARVAM_RUN_MAX_INR':'20','STRICT_RUN_MAX_COST_USD':'2.00','POLICY_ENGINE':'v2'}
        with patch.dict(os.environ,future_config), S.new_run('plan-seven-pages') as run:
            check(D.selected() and run.cap==2 and all(os.getenv(k)==v for k,v in future_config.items()),'future process configuration selects strict metered Sarvam with separate USD cap')
            files=[]
            for i,n in enumerate([1,1,1,2,2]):
                path=base/f'synthetic-{i}.pdf'
                pdf(path,count=n); files.append((path,n))
            # Different synthetic source bytes; same blank source must not be confused.
            submitted=0
            for path,n in files:
                wire=Wire(n=n)
                with use_wire(wire): D.extract_document(path)
                submitted+=wire.posts
            check(submitted==5 and run.native_spend['INR']==3.50,'synthetic five-document seven-page INR3.50 within INR20 plan')
        # Partial/unknown legacy-style cache must not count as a complete hit.
        for p in (base/'cache').glob('*.json'):
            data=json.loads(p.read_text()); data['status']='partial'; p.write_text(json.dumps(data))
        with S.new_run('partial-cache'),use_wire(Wire()):
            check(not D.extract_document(jpg)['cached'],'partial cache never accepted as complete')
        with S.new_run('ledger-secrets'):
            ledger_text=''.join(p.read_text() for p in (base/'inr').glob('*'))
            check('fake-key-never-log' not in ledger_text,'API keys never in native ledger')
            check('sig=synthetic' not in ledger_text and 'test.zip' not in ledger_text,'presigned URLs never persisted in native ledger')
            check('sig=synthetic' not in HTTP_LOG.getvalue(),'presigned query never emitted by HTTPX INFO logger')
            check('HTTP Request:' in HTTP_LOG.getvalue(),'HTTPX logging remains active for ordinary API requests')
        with S.new_run('new-isolated-run') as run:
            check(run.native_spend=={} and not run.reason,'new run has isolated zero native spend')
        for corruption in ('hash', 'unknown', 'page', 'cost'):
            for path in (base/'cache').glob('*.json'):
                cached=json.loads(path.read_text())
                if cached['source_hash'] != hashlib.sha256(jpg.read_bytes()).hexdigest(): continue
                if corruption=='hash': cached['source_hash']='not-the-source-hash'
                if corruption=='unknown': cached['accounting']['cost_status']='unknown'
                if corruption=='page': cached['pages'][0]['page']=2
                if corruption=='cost': cached['accounting']['cost_inr']=None
                path.write_text(json.dumps(cached))
            with S.new_run('corrupt-cache-'+corruption),use_wire(Wire()) as transport:
                check(not D.extract_document(jpg)['cached'] and transport.call_count==2,'unsafe cache rejected: '+corruption)
        with patch.dict(os.environ,{'STRICT_PROVIDER_SINGLE_ATTEMPT':'0'}):
            api=Mock(); api.create_job.side_effect=[TypeError(),'legacy-job']
            check(O._create_job(api,'auto')=='legacy-job' and api.create_job.call_count==2,'normal Sarvam auto compatibility unchanged')
            import zipfile
            client=Mock(); job=Mock(); client.document_intelligence.create_job.return_value=job
            def download(target):
                with zipfile.ZipFile(target,'w') as archive:
                    archive.writestr('result.json',json.dumps({'pages':[{'text':'Legacy full OCR path content.'}]}))
            job.download_output.side_effect=download
            with patch.object(O,'_client',return_value=client):
                check(O._run_one_job(str(jpg),'en-IN',1)==['Legacy full OCR path content.'],'normal full legacy SDK job path retained')
print(f'{CHECKS} checks, 0 failed')
