"""Strict runtime contract, entirely fake transports and temporary accounting."""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import json
import os
from pathlib import Path
import sys
import tempfile
import httpx
import socket
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.llm import router as R
from backend import strict_runtime as S
from backend.rag import repo_narrative as N, report_prefetch as P
from backend.ocr import sarvam_ocr as O
from backend.rag import embedding_factory as E
from backend.ocr import engine as OE

def no_network(*a, **k):
    raise AssertionError('This suite permits fake transports only')
socket.socket.connect = socket.socket.connect_ex = no_network
socket.create_connection = no_network

CHECKS = 0
def check(value, why):
    global CHECKS
    CHECKS += 1
    assert value, why
    print('PASS', why)

def stopped(fn, reason):
    try:
        fn()
    except S.StrictProviderAttemptFailed as exc:
        check(reason in exc.reason, reason)
        return
    raise AssertionError('No strict failure: ' + reason)

class Narrative:
    def __init__(self, truncate):
        self.calls = 0
        self.truncate = truncate
    def cached_complete(self, prompt, **kw):
        self.calls += 1
        R._set_truncated(self.truncate and self.calls == 1)
        return 'The floor was wet.'

def narrative(fake):
    return N.generate_narrative({'documents': {}}, {}, fake,
        keys=['cause_of_loss'], only_missing=False)

class Observation:
    def __init__(self, complete): self.calls, self.whole = 0, complete
    def complete(self, prompt, **kw):
        self.calls += 1
        if self.calls == 1:
            return json.dumps(dict(incident_in_brief='The trailer hit the container.',
                **({'our_observations':'The coil was damaged.', 'cause_of_loss':'The trailer hit the coil.'}
                   if self.whole else {})))
        key = 'our_observations' if 'our_observations' in prompt else 'cause_of_loss'
        return json.dumps({key:'The coil was damaged.'})

def observation(fake):
    return P._generate_observation([('JIR.pdf',1,'We inspected the damaged coil in the container.')], {}, fake)

with tempfile.TemporaryDirectory() as tmp, patch.object(R, '_LEDGER_DIR', Path(tmp)), \
     patch.object(R, '_SPEND_FILE', Path(tmp)/'spend.json'), \
     patch.dict(os.environ, {'STRICT_PROVIDER_SINGLE_ATTEMPT':'0'}, clear=False):
    f = Narrative(True); narrative(f)
    check(f.calls == 2, 'normal narrative retains larger-budget retry')
    f = Observation(False); observation(f)
    check(f.calls == 3, 'normal observation retains decomposition')
    api = Mock(); api.create_job.side_effect = [TypeError(), 'job']
    check(O._create_job(api, 'auto') == 'job' and api.create_job.call_count == 2,
          'normal Sarvam auto compatibility retry')
    with patch.dict(os.environ, {'GOOGLE_CLOUD_VISION_API_KEY':'fake'}), \
         patch('urllib.request.urlopen',side_effect=TimeoutError('fake')) as post:
        check(OE._google_vision_ocr(b'fake')=='' and post.call_count==1,
              'normal cloud OCR failure still returns blank for existing recovery')
    with patch.dict(os.environ, {'LLM_MODE':'local'}):
        check(OE._ocr_page_image(b'fake')==(None,'use_local_ocr'),
              'normal local/offline OCR routing preserved without performing OCR')
    os.environ['STRICT_PROVIDER_SINGLE_ATTEMPT'] = '1'
    os.environ.pop('STRICT_RUN_MAX_COST_USD', None)
    with S.new_run('narrative-bad'):
        f = Narrative(True); stopped(lambda:narrative(f), 'TRUNCATED')
        check(f.calls == 1, 'strict narrative one attempt and no partial result')
        stopped(lambda:narrative(f), 'TRUNCATED')
        check(f.calls == 1, 'later narrative refused')
    with S.new_run('narrative-good'):
        f = Narrative(False)
        check(narrative(f)['fields'].get('cause_of_loss') == 'The floor was wet.' and f.calls == 1,
              'strict complete narrative accepted once')
    with S.new_run('narrative-queued'):
        f = Narrative(True)
        stopped(lambda:N.generate_narrative({'documents':{}}, {}, f,
            keys=['cause_of_loss','preamble'],only_missing=False), 'TRUNCATED')
        check(f.calls==1, 'later queued narrative field refused after first fatal result')
    with S.new_run('observation-bad'):
        f = Observation(False); stopped(lambda:observation(f), 'OBSERVATION_INCOMPLETE')
        check(f.calls == 1, 'strict missing observation no decomposition')
    with S.new_run('observation-good'):
        f = Observation(True); observation(f)
        check(f.calls == 1, 'strict complete observation once')
        check(not P._generate_observation([], {}, f)['our_observations'], 'genuine absent evidence valid empty')
    with S.new_run('ocr-language'):
        api = Mock(); api.create_job.return_value = 'job'
        stopped(lambda:O._create_job(api, 'en-IN'), 'LEGACY_SDK_DISABLED')
        check(api.create_job.call_count == 0,
              'strict legacy SDK refused; metered direct HTTP owns English submissions')
    with S.new_run('ocr-auto'):
        api = Mock(); stopped(lambda:O._create_job(api, 'auto'), 'EXPLICIT_LANGUAGE_REQUIRED')
        check(api.create_job.call_count == 0, 'strict auto rejected before transport')
    with S.new_run('ocr-failed'):
        api = Mock(); api.create_job.side_effect=TimeoutError('fake transport')
        stopped(lambda:O._create_job(api,'en-IN'), 'LEGACY_SDK_DISABLED')
        stopped(lambda:O._create_job(api,'en-IN'), 'LEGACY_SDK_DISABLED')
        check(api.create_job.call_count==0, 'legacy SDK refusal latches and cannot retry')
    with S.new_run('ocr-legacy-source-missing'):
        with patch.object(O, '_client') as client:
            stopped(lambda:O._run_one_job('unused', 'en-IN', 1), 'SOURCE_UNREADABLE')
            check(client.call_count == 0, 'strict file path never uses legacy SDK transport')
    with S.new_run('ocr-orchestration'), patch.object(O,'_api_key',return_value='fake'), \
         patch.object(O,'_cache_get',return_value=None), patch.object(O,'_run_one_job',side_effect=lambda *a:S.fail('STRICT_OCR_TEST_FAILED')):
        stopped(lambda:O.sarvam_ocr_image_bytes(b'fake image','en-IN'),'SOURCE_PATH_REQUIRED')
        stopped(lambda:observation(Observation(True)),'SOURCE_PATH_REQUIRED')

    attempts = []
    @S.provider
    def paid(name, truncate=False, cost=.25):
        attempts.append(name)
        R.record_case_call('gpt-5-mini', name, dict(operation=name,attempt=1,
            usage_status='observed',cost_usd=cost,truncated=truncate,status='ok'))
        return '{}'
    with S.new_run('synthetic') as run:
        check(paid('A') == '{}', 'valid empty JSON distinct from failed empty')
        stopped(lambda:paid('B', True), 'TRUNCATED')
        stopped(lambda:paid('C'), 'TRUNCATED')
        check(attempts == ['A','B'], 'A successful B fatal C refused: exactly two attempts')
        check(run.spent == .5 and len(run.ledger) == 3, 'synthetic run ledger retains refused operation')
        print('SYNTHETIC_LEDGER=' + json.dumps(run.ledger))
    with S.new_run('other'):
        check(paid('unrelated') == '{}', 'unrelated case unaffected by fatal latch')
    before=len(attempts)
    stopped(lambda:paid('unscoped'),'CASE_SCOPE_REQUIRED')
    check(len(attempts)==before, 'unscoped strict provider refused before transport')
    with S.new_run('ocr-then-narrative'):
        before = len(attempts)
        paid('metered-fake-OCR'); paid('metered-fake-narrative')
        check(len(attempts)-before==2, 'metered OCR then narrative each exactly one attempt')
    with S.new_run('active-run'):
        stopped(lambda:S.new_run('active-run').__enter__(), 'STILL_ACTIVE')
    with R.case_scope('synthetic'):
        stopped(lambda:paid('same-case-later-request'), 'TRUNCATED')
    with S.new_run('synthetic'):
        check(paid('explicit-new-run') == '{}', 'explicit new run isolated from old stop')
    os.environ['STRICT_RUN_MAX_COST_USD']='.50'
    with S.new_run('cap') as run:
        paid('capA'); paid('capB')
        before = len(attempts); stopped(lambda:paid('capC'), 'CAP_REACHED')
        check(len(attempts)==before and run.spent==.5, 'observed cap refuses next transport')
    with S.new_run('over-cap'):
        stopped(lambda:paid('expensive',cost=.75), 'CAP_EXCEEDED')
    with S.new_run('app-budget'), patch.object(R,'get_credit_status',return_value={'exhausted':True}):
        before=len(attempts); stopped(lambda:paid('blocked'),'APPLICATION_BUDGET_EXHAUSTED')
        check(len(attempts)==before,'existing application budget authoritative before transport')
    os.environ.pop('STRICT_RUN_MAX_COST_USD')
    @S.provider
    def unknown():
        R.record_case_call('gpt-5-mini', 'unknown', {'cost_status':'unknown','cost_usd':None})
    with S.new_run('unknown') as run:
        stopped(unknown, 'COST_UNKNOWN')
        check(run.spent==0 and run.reason, 'unknown never treated as successful zero cost')
        stopped(lambda:paid('blocked'), 'COST_UNKNOWN')
    @S.provider
    def transport(): raise TimeoutError('secret must not escape')
    with S.new_run('timeout'):
        stopped(transport, 'TRANSPORT_OR_MALFORMED')
        stopped(lambda:paid('blocked'), 'TRANSPORT_OR_MALFORMED')
    # Actual HTTP adapters with fake responses; no network dispatch is possible.
    for name, response in [('complete', {'content':[{'text':'{}'}], 'usage':{'input_tokens':1,'output_tokens':1},'stop_reason':'end_turn'}),
                           ('truncated', {'content':[{'text':'partial'}], 'usage':{'input_tokens':1,'output_tokens':1},'stop_reason':'max_tokens'}),
                           ('unknown', {'content':[{'text':'{}'}],'stop_reason':'end_turn'}),
                           ('malformed', {'content':[], 'usage':{'input_tokens':1,'output_tokens':1}})]:
        with S.new_run('claude-'+name), patch.object(R, '_ANTHROPIC_KEY', 'fake'), \
             patch.object(httpx, 'post') as post:
            post.return_value.json.return_value=response
            if name=='complete': check(R._claude_complete('fake')=='{}','strict actual adapter successful result')
            else: stopped(lambda:R._claude_complete('fake'), 'STRICT_')
            check(post.call_count==1,'actual Claude adapter one attempt: '+name)
    with S.new_run('openai-timeout'), patch.object(R,'_OPENAI_KEY','fake'), \
         patch.object(httpx,'post',side_effect=TimeoutError('fake')) as post:
        stopped(lambda:R._openai_complete('fake'),'COST_UNKNOWN')
        check(post.call_count==1,'OpenAI transport failure disables retries')
    with S.new_run('embedding-timeout'), patch('urllib.request.urlopen',side_effect=TimeoutError('fake')) as post:
        stopped(lambda:E._OpenAIEmbedding()._call(['fake']), 'TRANSPORT_OR_MALFORMED')
        check(post.call_count==1, 'embedding retry disabled')
    from backend.policy_engine import extract as EX
    golden = Path(__file__).parent/'golden/policy/p8/documents.json'
    document = json.loads(golden.read_text(encoding='utf-8'))['documents']['syn_p8_schedule.pdf']
    with S.new_run('policy-incomplete'):
        call=Mock(return_value=('invalid JSON',True))
        stopped(lambda:EX.read_document('synthetic schedule',document,call), 'POLICY_READ_INCOMPLETE')
        check(call.call_count==1, 'P8 parse failure never decomposed into additional attempts')
    with S.new_run('refresh'):
        from backend.rag.ingestion import IngestionPipeline
        with patch.object(IngestionPipeline, '__init__',return_value=None), \
             patch.object(IngestionPipeline,'set_report_prefetch') as save, \
             patch.object(P,'_precompute_report_assets',side_effect=lambda *a:S.fail('STRICT_TEST_FATAL')):
            result=P.precompute_report_assets('refresh',department='Fire')
            check(result['status']=='STOPPED_STRICT_PROVIDER_FAILURE' and result['reason']=='STRICT_TEST_FATAL',
                  'refresh surfaces deterministic stopped status')
            check(save.call_args[0][0]['status']!='ready', 'refresh does not persist silent empty ready')
    with patch.dict(os.environ, {'POLICY_ENGINE':'v2','STRICT_PROVIDER_SINGLE_ATTEMPT':'1',
                               'STRICT_RUN_MAX_COST_USD':'2.00','SARVAM_OCR_LANGUAGE':'en-IN'}):
        with S.new_run('future-config') as run:
            check(run.cap==2 and S.enabled(), 'future process configuration accepted without provider')
            from backend.rag.derived_version import engine_status
            check(engine_status()['policy_engine_mode']=='v2','future config retains process-only v2 engine')
        from backend.env_loader import load_project_env
        def fake_dotenv(*a, **k):
            os.environ.update(POLICY_ENGINE='v1',STRICT_PROVIDER_SINGLE_ATTEMPT='0',
                              STRICT_RUN_MAX_COST_USD='999',SARVAM_OCR_LANGUAGE='auto')
        with patch('dotenv.load_dotenv',side_effect=fake_dotenv):
            load_project_env()
        check(os.environ['POLICY_ENGINE']=='v2' and S.enabled()
              and os.environ['STRICT_RUN_MAX_COST_USD']=='2.00' and os.environ['SARVAM_OCR_LANGUAGE']=='en-IN',
              'late dotenv imports preserve explicit process controls')
    with S.new_run('test/case'):
        check(S.state('test_case') is S.state('test/case'), 'reference and workspace alias share stop latch')
    os.environ['STRICT_PROVIDER_SINGLE_ATTEMPT']='0'
    check(S.checkpoint('synthetic') is None, 'OFF ignores strict latch and preserves normal runtime')
print(f'{CHECKS} checks, 0 failed')
