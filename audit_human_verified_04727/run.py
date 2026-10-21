"""Audit-only, single-attempt acceptance orchestration; never production code."""
import os
CONTROLS={'STRICT_PROVIDER_SINGLE_ATTEMPT':'1','STRICT_RUN_MAX_COST_USD':'2.00',
 'LLM_MODE':'cloud','POLICY_ENGINE':'v2','NARRATIVE_WORKERS':'1','LLM_MAX_CONCURRENT_CALLS':'1',
 'OCR_CLOUD_PROVIDER':'sarvam','SARVAM_OCR_LANGUAGE':'en-IN','SARVAM_OCR_CONTENT_TYPE':'mixed',
 'SARVAM_DIGITISE_COST_INR_PER_PAGE':'0.50','STRICT_SARVAM_RUN_MAX_INR':'20'}
os.environ.update(CONTROLS)
import sys, json, hashlib, shutil, subprocess, copy
from pathlib import Path
from datetime import datetime
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
OLD=Path('D:/FIRE_04727_FINAL_ACCEPTANCE_20261010_144952')
AUDIT=Path('D:/FIRE_04727_HUMAN_VERIFIED_'+datetime.now().strftime('%Y%m%d_%H%M%S'));AUDIT.mkdir()
SOURCE=ROOT/'04727 - Sonu - AI';SESSION='AKG_DL_26-27_04727';CASE='AKG/DL/26-27/04727'
FILES=[r['filename'] for r in json.loads((OLD/'source_manifest_before.json').read_text())]
def save(n,d): (AUDIT/n).write_text(json.dumps(d,indent=2,ensure_ascii=False,default=str),encoding='utf-8')
def read(p): return json.loads(p.read_text(encoding='utf-8'))
def git(*args): return subprocess.check_output(['git',*args],cwd=ROOT,text=True).strip()
def manifest(): return [{'filename':n,'bytes':(SOURCE/n).stat().st_size,'sha256':hashlib.sha256((SOURCE/n).read_bytes()).hexdigest()} for n in FILES]
def wait(c):
 print('READY '+c,flush=True)
 if input().strip()!=c: raise RuntimeError('STOPPED_BEFORE_NEXT_STAGE')
run=None
before=manifest();save('source_manifest_before.json',before)
save('source_state.json',{'branch':git('branch','--show-current'),'sha':git('rev-parse','HEAD'),'status':git('status','--short'),'diff':git('diff'),'refs':git('show-ref','--heads')})
save('usd_before.json',read(ROOT/'storage/credit_spend.json'))
try:
 assert git('branch','--show-current')=='sarvam-real-pilot-repair-review'
 assert git('rev-parse','HEAD')=='be663511063bd29471ad5eed19509b42555d948c'
 assert before==read(OLD/'source_manifest_before.json')
 assert sorted(p.name for p in SOURCE.iterdir())==sorted(FILES)
 evidence={n:read(OLD/(n+'.extraction.json')) for n in FILES}
 for n,r in evidence.items():
  assert r['status']=='complete' and r['cost_status']=='known'
  assert r['source_hash']==next(v['sha256'] for v in before if v['filename']==n)
  shutil.copy2(OLD/(n+'.extraction.json'),AUDIT/(n+'.raw_ocr.json'))
  for p in r['pages']:
   assert p['source_filename']==n and p['source_hash']==r['source_hash']
   if n!='Policy.pdf': assert p['job_id'] and p['method']=='sarvam_doc_ai'
 corrections=[]
 def correct(n,page,field,old,new,confidence='HIGH'):
  p=next(p for p in evidence[n]['pages'] if p['page']==page)
  assert old in p['text'],(n,field,'missing raw span')
  row={'source_filename':n,'source_page':page,'field':field,'ocr_value':old,
   'raw_ocr_value':old,'verified_source_value':new,'verified_value':new,
   'verification_basis':'Direct visual reading of original supplied source page; source hash and OCR job retained.',
   'visual_confidence':confidence,'review_status':'HUMAN_VERIFIED_SOURCE_CORRECTION',
   'source_hash':p['source_hash'],'job_id':p['job_id']}
  corrections.append(row);p['text']=p['text'].replace(old,new)
  p.setdefault('human_verified_corrections',[]).append(row)
 correct('MOM.pdf',1,'initial_estimate','Rs. 2,98,000/-','Rs. 2,00,000/-')
 correct('MOM.pdf',1,'arrival_date_time','on 08.10.26 08:32 hrs','on 02.10.26 08:39 hrs')
 correct('MOM.pdf',1,'container_identifier','OTPU 6345398','OTPU6845393')
 correct('MOM.pdf',1,'case_reference','AKG/DL/26-27/04227','AKG/DL/26-27/04727')
 correct('MOM.pdf',1,'cfs_location','JSP','JJP')
 correct('MOM.pdf',1,'vessel_name','MTT Samalaya','MTT Samalaju')
 correct('MOM.pdf',1,'damaged_accessories','bitment accessories','fitment accessories')
 correct('MOM.pdf',1,'requested_owner_contract','contact copy with the owner','contract copy with the owner')
 correct('MOM.pdf',1,'documents_collected','Biowalking tally Sheet, IOH','Destuffing tally Sheet, IOM')
 correct('MOM.pdf',2,'meeting_time','Time Held: 2:30','Time Held: 3:30')
 correct('MOM.pdf',2,'cfs_location','JSP','JJP')
 correct('MOM.pdf',2,'repair_plan_subject','sending Hail Container','sending this Container')
 correct('MOM.pdf',2,'liner_repair_plan','allocated container','affected container')
 correct('JIR.pdf',1,'cfs_location','JSP','JJP')
 correct('Container Movement Report.jpeg',1,'vessel_name','MITT SAMALAU','MTT SAMALAJU')
 correct('Container Movement Report.jpeg',1,'seal_cut_time','06/10/2026 15:45','06/10/2026 15:43')
 # Do not resolve unclear handwriting by borrowing another document's ID.
 jir=evidence['JIR.pdf']['pages'][1]
 ambiguous={'source_filename':'JIR.pdf','source_page':2,'field':'handwritten_container_prefix',
  'ocr_value':'GTPUG 845393','verified_source_value':None,'verification_basis':'Original handwritten prefix is not sufficiently clear to certify.',
  'visual_confidence':'AMBIGUOUS','review_status':'OCR_AMBIGUOUS_REQUIRES_CONFIRMATION',
  'source_hash':jir['source_hash'],'job_id':jir['job_id']}
 assert ambiguous['ocr_value'] in jir['text']
 jir['text']=jir['text'].replace(ambiguous['ocr_value'],'[SOURCE_CONFIRMATION_REQUIRED: handwritten container identifier unclear]')
 jir['source_confirmation_required']=[ambiguous]
 evidence['DeStuffing Report.jpg']['source_quality_flags']=['SOURCE_IMAGE_CROPPED']
 # Material facts visually checked against all seven original scan/image pages.
 facts=[]
 def fact(n,page,field,value):
  facts.append({'source_filename':n,'source_page':page,'field':field,'verified_value':value,
   'status':'OCR_CONFIRMED_VISUALLY','verification_basis':'Original supplied visible source, not prior prompt anchors.'})
 for field,value in [('container','OTPU6845393'),('size','40 ft'),('arrival','02-10-2026 08:39'),('destuff','05-10-2026 17:20'),('seal_cut','06-10-2026 15:43'),('CFS','JJP-CFS'),('vessel','MTT Samalaju'),('shipping_line','Wan Hai Lines (India) Private Limited')]: fact(FILES[0],1,field,value)
 for field,value in [('container','OTPU6845393'),('destuff','03-10-2026 10:23'),('tally_sheet','2221818'),('item_10.8','IGM packages 13.00; destuff column 3.00; Short Qty 10.00; LED screen and cables; Roots Adventure Pvt Ltd'),('other_short_qty','Rows 10.1 through 10.7 each 0.00'),('crop','Right-side fields cropped; not reconstructed')]: fact('DeStuffing Report.jpg',1,field,value)
 for field,value in [('container','OTPU6845393'),('size','40 ft'),('arrival','02-10-2026 08:39'),('planned_destuff','05-10-2026'),('discovery_date','05-10-2026'),('reported_accident','04-10-2026 unknown outside trailer hit front side'),('damage','Condenser coil unit including fitment accessories'),('destuff','05-10-2026'),('cargo_condition','All cargo found intact'),('claim_status','Insurance claim lodged for unit'),('agent','CTL Logistics (India) Pvt Ltd'),('shipping_line','Wan Hai Lines India Pvt Ltd')]: fact('Incident Note.jpg',1,field,value)
 for field,value in [('loss_date','04-10-2026'),('survey_date','08-10-2026'),('insured','Century Infra Ltd'),('representative','Mr Joydeep Dutta, Dy Manager Operations'),('location','Century Infra Ltd, CFS JJP, 3 Hide Road, Kolkata 700088, near FCI Godown'),('cause','Accident'),('statement_checkbox','Yes; no statement content supplied'),('affected_item','Condenser coil unit including fitment accessories of reefer container'),('estimate','Blank')]: fact('JIR.pdf',1,field,value)
 for field,value in [('size','40 ft'),('reported_event','Unknown trailer truck accidentally hit front side'),('damage_extent','Internally and externally')]: fact('JIR.pdf',2,field,value)
 for field,value in [('survey_date','08-10-2026'),('meeting_time','3:30'),('insured','Century Infra Ltd'),('representative','Mr Joydeep Dutta, Dy Manager Operations'),('loss_location','CFS JJP, 3 Hide Road, near FCI Godown, Kolkata 700088'),('container','OTPU6845393'),('size','40 ft'),('arrival','From Hong Kong via Kolkata Port on MTT Samalaju, by truck to CFS on 02-10-2026 08:39'),('incident','Reported unknown trailer impact 04-10-2026'),('claim_status','Matter reported to authorities and claim lodged'),('service_engineer','Visited and verbally assessed condenser coil damage'),('initial_estimate','Approximately Rs. 2,00,000'),('observed_position','Damaged reefer standing separately near CFS office'),('front_body','Already repaired for safety purposes'),('internal_coil','Certain portions bent, dented and damaged'),('CCTV','Representative reported system not operational at relevant time; footage unavailable'),('requested_documents','Container purchase invoice, owner contract, estimate, CCTV footage')]: fact('MOM.pdf',1,field,value)
 for field,value in [('requested_documents_status','Not provided during physical inspection; promised by mail'),('repair_plan','Sending container to repair premises; detailed extent and estimate to follow'),('liner_plan','Agreed to send affected container to liner-nominated plot or premises for further final estimate'),('meeting_time','3:30')]: fact('MOM.pdf',2,field,value)
 for f in facts:
  matching=[c for c in corrections if c['source_filename']==f['source_filename'] and c['source_page']==f['source_page'] and (c['field']==f['field'] or (f['field']=='arrival' and c['field']=='arrival_date_time'))]
  if matching: f['status']='HUMAN_VERIFIED_SOURCE_CORRECTION'
 save('human_verified_ocr_corrections.json',{'review_status_label_requested_by_user':'HUMAN_VERIFIED_SOURCE_CORRECTION',
  'review_performed_by':'Codex visual transcription under user authorization; not human surveyor certification',
  'corrections':corrections,'ambiguities':[ambiguous],'originals_unchanged':True})
 save('material_ocr_review.json',{'facts':facts,'reviewed':len(facts),'correction_records':len(corrections),'ambiguities':[ambiguous],
  'KNOWN_MATERIAL_OCR_MISMATCH_LEFT_UNCORRECTED':0,'cropped_source_fields_not_reconstructed':True})
 for n,r in evidence.items():
  r['raw_ocr_audit_path']=str(OLD/(n+'.extraction.json'))
  r['human_verified_correction_manifest']=str(AUDIT/'human_verified_ocr_corrections.json')
  r['full_text']='\n\n'.join(p['text'] for p in r['pages'])
  save(n+'.verified_evidence.json',r)
 from backend.ocr.native_pdf import inspect_pdf_routing
 routing=inspect_pdf_routing(str(SOURCE/'Policy.pdf'));save('native_policy_precheck.json',routing)
 assert routing['native_pages']==9 and routing['sarvam_pages_required']==0
 from backend.api import case_api
 cid=case_api._resolve_case_id(CASE);summary=case_api._fetch_case_summary(cid) if cid else {}
 assert cid and case_api._norm_job(summary.get('jobNo',''))==case_api._norm_job(CASE)
 save('case_resolution.json',{'case':CASE,'resolved_id':cid,'summary':summary})
 from backend.ocr import sarvam_doc_ai as OCR
 from backend import strict_runtime as SR
 from backend.llm.router import get_case_ledger,get_llm_stats
 from backend.api.health import health
 h=health();save('health.json',h)
 assert h['policy_engine_mode']=='v2' and h['policy_extract_version']=='p8.7' and h['policy_mapping_version']=='p9.5'
 assert h['policy_engine_suffix']=='+policy_engine.v2.p9.a87' and h['derived_version']=='2026-10-08.r1'
 assert all(os.environ.get(k)==v for k,v in CONTROLS.items())
 budget=read(ROOT/'storage/credit_spend.json');assert budget['budget_usd']-budget['spent_usd']>=2
 # Audit-scoped evidence input seam: never change production code or shared OCR cache.
 # Every normal downstream reader sees the same located verified transcription.
 def verified_extract(path,*args,**kwargs):
  SR.checkpoint()
  p=Path(path);r=evidence.get(p.name)
  assert r and hashlib.sha256(p.read_bytes()).hexdigest()==r['source_hash'],'VERIFIED_SOURCE_HASH_REQUIRED'
  return copy.deepcopy(r)
 def no_digitise(*args,**kwargs): raise RuntimeError('NEW_SARVAM_SUBMISSION_FORBIDDEN')
 OCR.extract_document=verified_extract;OCR.read_cached_document=verified_extract;OCR._digitise=no_digitise
 save('evidence_input_method.json',{'method':'Audit-only in-process OCR reader binding to hash-verified, located transcription',
  'production_files_modified':False,'shared_cache_modified':False,'new_digitise_forbidden':True})
 print('VERIFIED_EVIDENCE_READY AUDIT='+str(AUDIT),flush=True)
 with SR.new_run(SESSION) as run:
  def snapshot():
   save('run_ledger.json',run.ledger);save('llm_ledger.json',get_case_ledger(SESSION));save('llm_stats.json',get_llm_stats())
   save('strict_run.json',{'id':run.id,'reason':run.reason,'baseline_usd':run.baseline,'new_usd':run.spent,'native_spend':run.native_spend})
  wait('INGEST')
  from backend.rag.ingestion import IngestionPipeline
  workspace=ROOT/'storage/uploads'/SESSION
  assert not workspace.exists(),'PREVIOUS_CASE_STATE_REVIEW_REQUIRED'
  lookup=case_api.case_lookup(case_api.CaseLookupRequest(input=CASE,session_id=SESSION));save('case_lookup.json',lookup)
  assert lookup['ok'] and lookup['workspace_name']==SESSION
  pipeline=IngestionPipeline(SESSION);paths=[]
  for n in FILES:
   dest=Path(pipeline.session_dir)/n;shutil.copy2(SOURCE/n,dest);paths.append(str(dest))
  result=pipeline.ingest_files(paths);save('ingestion.json',result);snapshot();SR.checkpoint()
  assert not result.get('failed') and len(result.get('success',[]))==6,'INGESTION_INCOMPLETE'
  print('INGEST_COMPLETE',flush=True)
  wait('PREFETCH')
  from backend.rag.report_prefetch import precompute_report_assets
  result=precompute_report_assets(SESSION,FILES,True,'Fire','ILA','');save('prefetch.json',result);snapshot();SR.checkpoint()
  assert result.get('status')=='ready','PREFETCH_NOT_READY'
  print('PREFETCH_COMPLETE',flush=True)
  wait('NARRATIVE')
  from backend.api import report as R
  result=R.prepare_report_narrative(SESSION,'ILA','','Fire');save('builder.json',result);snapshot();SR.checkpoint()
  print('NARRATIVE_COMPLETE_REVIEW_REQUIRED',flush=True)
  wait('RENDER_ACCEPTANCE_PASSED')
  gate=read(AUDIT/'acceptance_gate.json')
  assert all(gate[k]==0 for k in ('SUPPORTED_BUT_MISSING','MATERIAL_FACTS_UNACCOUNTED','FACTUAL_MISMATCH_COUNT','CROSS_PERIL_CONTAMINATION_COUNT'))
  calls=len(run.ledger)
  generated=R._generate_report_impl(R.ReportRequest(session_id=SESSION,department='Fire',report_type='ILA',sub_type=''))
  save('report.json',generated);assert len(run.ledger)==calls,'RENDER_ATTEMPTED_SECOND_GENERATION'
  report=generated['report'];docx=R._render_docx(report,SESSION);pdf=R._render_pdf(report,SESSION)
  shutil.copy2(docx,AUDIT/'Final_ILA.docx');shutil.copy2(pdf,AUDIT/'Final_ILA.pdf')
  save('outputs.json',{'docx':docx,'pdf':pdf,'same_report_object':True});snapshot();SR.checkpoint()
  print('OUTPUT_COMPLETE',flush=True)
except Exception as exc:
 reason=getattr(exc,'reason',str(exc) if isinstance(exc,(AssertionError,RuntimeError)) else type(exc).__name__)
 save('stop.json',{'reason':reason,'exception_type':type(exc).__name__});print('STOPPED '+reason,flush=True)
finally:
 if run: snapshot()
 after=manifest();save('source_manifest_after.json',after);save('source_integrity.json',{'unchanged':before==after})
 save('usd_after.json',read(ROOT/'storage/credit_spend.json'))
 save('repo_after.json',{'branch':git('branch','--show-current'),'sha':git('rev-parse','HEAD'),'status':git('status','--short'),'diff':git('diff'),'staged':git('diff','--cached','--name-only'),'refs':git('show-ref','--heads')})
 shutil.copy2(Path(__file__),AUDIT/'run.py');print('AUDIT='+str(AUDIT),flush=True)
