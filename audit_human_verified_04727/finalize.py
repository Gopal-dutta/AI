"""Local-only audit finalization of stopped run. No provider imports."""
import json, shutil, subprocess, hashlib, re
from pathlib import Path
A=Path('D:/FIRE_04727_HUMAN_VERIFIED_20261010_150028');R=Path(__file__).resolve().parents[1]
def read(p): return json.loads(p.read_text(encoding='utf-8'))
def save(n,v): (A/n).write_text(json.dumps(v,indent=2,ensure_ascii=False,default=str),encoding='utf-8')
p=read(A/'prefetch.json');f=p['fields'];repo=read(R/'storage/doc_repo/AKG_DL_26-27_04727.json')
shutil.copy2(R/'storage/doc_repo/AKG_DL_26-27_04727.json',A/'doc_repo.json')
ledger=read(A/'llm_ledger.json');review=read(A/'material_ocr_review.json')
corrections=read(A/'human_verified_ocr_corrections.json')
movement_path=A/'Container Movement Report.jpeg.verified_evidence.json'
movement=read(movement_path)
late_corrections=[]
for field,raw,verified in [('cfs_location','JIP-CFS','JJP-CFS'),('shipping_line_name','HAI WAN LINES','WAN HAI LINES')]:
 if raw in movement['pages'][0]['text']:
  # Preserve the exact evidence version fed to the completed prefetch.
  frozen=A/'Container Movement Report.jpeg.pipeline_input_evidence.json'
  if not frozen.exists(): shutil.copy2(movement_path,frozen)
  row={'source_filename':'Container Movement Report.jpeg','source_page':1,'field':field,
   'ocr_value':raw,'raw_ocr_value':raw,'verified_source_value':verified,'verified_value':verified,
   'verification_basis':'Original supplied visible movement-report table, not expected-value anchors.',
   'visual_confidence':'HIGH','review_status':'HUMAN_VERIFIED_SOURCE_CORRECTION',
   'source_hash':movement['source_hash'],'job_id':movement['pages'][0]['job_id'],
   'recorded_after_pipeline_stopped':True,'used_in_completed_prefetch':False}
  corrections['corrections'].append(row);late_corrections.append(row)
  movement['pages'][0]['text']=movement['pages'][0]['text'].replace(raw,verified)
  movement['pages'][0].setdefault('human_verified_corrections',[]).append(row)
if late_corrections:
 movement['full_text']=movement['pages'][0]['text']
 save(movement_path.name,movement);save('human_verified_ocr_corrections.json',corrections)
review['correction_records']=len(corrections['corrections'])
review['additional_corrections_after_stop']=late_corrections
corrected_fact_keys={
 ('Container Movement Report.jpeg',1,'vessel'),('Container Movement Report.jpeg',1,'seal_cut'),
 ('Container Movement Report.jpeg',1,'CFS'),('Container Movement Report.jpeg',1,'shipping_line'),
 ('JIR.pdf',1,'location'),('MOM.pdf',1,'container'),('MOM.pdf',1,'arrival'),
 ('MOM.pdf',1,'loss_location'),('MOM.pdf',1,'initial_estimate'),('MOM.pdf',1,'requested_documents'),
 ('MOM.pdf',2,'meeting_time'),('MOM.pdf',2,'repair_plan'),('MOM.pdf',2,'liner_plan')}
for fact in review['facts']:
 fact['status']=('HUMAN_VERIFIED_SOURCE_CORRECTION' if
  (fact['source_filename'],fact['source_page'],fact['field']) in corrected_fact_keys else 'OCR_CONFIRMED_VISUALLY')
review['fact_status_scope']='Grouped factual audit labels; 16 raw-span correction records are separately preserved.'
save('material_ocr_review.json',review)
fields=[]
def field(name,status,value=None,reason=''):
 fields.append({'field':name,'classification':status,'report_value':value,'reason':reason})
for name,key in [('insurer','insurer_name'),('insurer_address','insurer_address'),('insured','insured_name'),('insured_address','insured_address'),('policy_number','policy_no'),('policy_title','type_of_policy'),('policy_type','type_of_policy'),('policy_period','policy_period'),('risk_location','fire_risk_location'),('loss_location','location_of_loss'),('loss_date','date_of_loss'),('survey_date','date_of_survey'),('cause','cause_of_loss_short'),('affected_component','affected_item_name')]:
 field(name,'SUPPORTED_AND_POPULATED',f.get(key))
for name,reason in [('sum_insured','No sum-insured scalar in report fields; applicability uncertainty must not discard source limits.'),('section_si','Source section values exist; candidates do not complete visible structured fields.'),('limits','Source limits retained partially as internal candidates, not populated report fields.'),('sub_limits','All source extensions and sublimits not accounted for in report fields.'),('policy_excess_candidates','Only two fixed Rs.50,000 candidates; three percentage/minimum clauses absent from excess candidate list.'),('initial_estimate','MOM Rs.2,00,000 exists in repository; report instead has API intimation Rs.2,70,000 without source distinction.'),('cctv','Report CCTV field is truncated before operational status.'),('component_specification','JIR unclear ID wins despite readable MOM/Incident/Movement ID.'),('incident','Owner narrative not generated.'),('nature_extent','Owner narrative not generated.'),('observations','Owner narrative not generated.'),('arrival_chronology','Not represented in populated report fields.'),('destuff_conflict','03-10 vs 05-10 source positions not surfaced in report fields.'),('cargo_tally_conflict','Intact-cargo statement vs visible Short Qty 10.00 not surfaced in report fields.'),('annexures','No report rendered; final numbered Annexures not produced.')]:
 field(name,'SUPPORTED_BUT_MISSING',None,reason)
field('applicable_excess','CONFLICT_REQUIRES_CONFIRMATION','REQUIRES_CONFIRMATION','Section applicability not established; no deductible should be selected by keyword.')
field('statement','CONFLICT_REQUIRES_CONFIRMATION','STATEMENT_REQUIRES_CONFIRMATION','JIR Yes checkbox is metadata, not testimony; no actual statement text document supplied.')
field('quantity','NOT_PRESENT_IN_SOURCE',None,'No sourced count of damaged condenser equipment; cargo short quantity is not equipment quantity.')
field('claim_status','SAFETY_WITHHELD',f.get('insured_claim'),'Report says claimed Rs.270,000; API intimation and MOM approximate estimate require separate attribution, not a final claim amount.')
field('loss_time','NOT_PRESENT_IN_SOURCE',f.get('fire_time_of_loss'),'3:30 is MOM Time Held, not loss time; field is populated incorrectly.')
save('structured_field_audit.json',{'fields':fields,'counts':{s:sum(x['classification']==s for x in fields) for s in sorted({x['classification'] for x in fields})},'supported_total':sum(x['classification'].startswith('SUPPORTED_') for x in fields),'report_stage':'prefetch only; narrative/render blocked'})
policy_source={'insurer':'National Insurance Company Limited','policy_no':'154300592610000087',
 'title':'Policy Schedule-Special Contingency Excluding Liability','insured':'Century Infra Limited',
 'period':'09-07-2026 to 08-07-2027','page_7_limits':[
 'Total Asset Value (CPM) under Sec III: INR 29,81,60,562; liability limited to Rs.5,00,00,000 for AOA/AOY',
 'Section II Top Location SI: 149,00,00,000; loss limit Rs.30,00,00,000',
 'CFS JJP Rs.149,00,00,000 per year; CFS Sonai Rs.91,26,00,000 per year',
 'Total liability Rs.240,26,00,000 per year; Section II AOA/AOY Rs.30,00,00,000',
 'Fire extension, Advice and Information, Fine and Duty, Personal Rights, Wrongful Delivery, Legal Costs: Rs.3,00,00,000 each',
 'Detention/demurrage AOA:AOY 50 Lacs:2 Cr and 30 Days:120 Days',
 'Maximum value single empty container 250000'],
 'excess_clauses':[
 {'section':'I','condition':'AOG','wording':'5% of claim amount subject to min. Rs.1,00,000'},
 {'section':'I','condition':'Other than AOG','wording':'Rs.50,000'},
 {'section':'II','condition':'Environment pollution','wording':'5% of claim amount subject to min. Rs.1,00,000'},
 {'section':'II','condition':'Laden Reefer Container','wording':'5% of claim amount subject to min. Rs.1,00,000'},
 {'section':'II','condition':'Other than above','wording':'Rs.50,000'}]}
save('policy_source_vs_report.json',{'source':policy_source,'si_report':f.get('sum_insured'),'SI_MATCH':False,
 'policy_selection':json.loads(f.get('_policy_selection','[]')),'policy_particulars':json.loads(f.get('policy_particulars','{}')),
 'applicability':'REQUIRES_CONFIRMATION','applicable_excess':'REQUIRES_CONFIRMATION','mapping_status':repo.get('_policy_mapping',{}).get('status')})
inventory=[]
for v in review['facts']:
 owner='UNACCOUNTED'
 k=v['field']
 if k in ('insured','survey_date','loss_date','loss_location','location','cause','affected_item','damage','container','size'):
  # Readable IDs/size are in structured repo; report row provenance still needs reconciliation.
  owner='STRUCTURED_FIELD'
 if k in ('crop',): owner='SOURCE_CONFIRMATION_REQUIRED'
 if k in ('tally_sheet','agent','shipping_line','vessel','meeting_time','other_short_qty'): owner='NON_MATERIAL'
 inventory.append(dict(v,accounting=owner,accounting_basis='Current extracted repository/report prefetch; no owner narrative generated.'))
inventory.append({'source_filename':'JIR.pdf','source_page':2,'field':'container_identifier','accounting':'SOURCE_CONFIRMATION_REQUIRED'})
for key,value in [('policy_no',policy_source['policy_no']),('insured',policy_source['insured']),('insurer',policy_source['insurer']),('title',policy_source['title']),('period',policy_source['period'])]:
 inventory.append({'source_filename':'Policy.pdf','field':key,'value':value,'accounting':'STRUCTURED_FIELD'})
for value in policy_source['page_7_limits']:
 inventory.append({'source_filename':'Policy.pdf','source_page':7,'field':'limit','value':value,'accounting':'UNACCOUNTED'})
for clause in policy_source['excess_clauses']:
 inventory.append({'source_filename':'Policy.pdf','source_page':7,'field':'excess','value':clause,'accounting':'UNACCOUNTED'})
save('material_fact_audit.json',{'inventory':inventory,'facts_total':len(inventory),'unaccounted':sum(v['accounting']=='UNACCOUNTED' for v in inventory),
 'status':'INCOMPLETE_REPORT_ACCOUNTING','scope':'59 visually reviewed OCR entries, unclear JIR identifier and principal policy particulars/limits/excess; no completed-report retention claim'})
defects=[
 {'code':'SUPPORTED_SI_NOT_POPULATED','source':'Policy.pdf pages 1 and 7','report_value':None},
 {'code':'MEETING_TIME_AS_LOSS_TIME','source':'MOM.pdf Time Held','source_value':'3:30 meeting time','report_key':'fire_time_of_loss','report_value':f.get('fire_time_of_loss')},
 {'code':'CCTV_STATUS_TRUNCATED','report_value':f.get('cctv_detail')},
 {'code':'POLICY_SCHEDULE_REPORTED_NOT_SUPPLIED','report_value':json.loads(f['policy_particulars'])['primary']['policy_document']},
 {'code':'INITIAL_ESTIMATE_NOT_DISTINGUISHED_FROM_API_INTIMATION','MOM_estimate':'Rs.2,00,000','api_intimation':f.get('md_intimated_loss'),'claim_prose':f.get('insured_claim')},
 {'code':'PERCENTAGE_EXCESS_CANDIDATES_MISSING','source_clause_count':5,'candidate_count':2}]
save('remaining_defects.json',defects)
save('acceptance_gate.json',{'SUPPORTED_BUT_MISSING':sum(x['classification']=='SUPPORTED_BUT_MISSING' for x in fields),
 'MATERIAL_FACTS_UNACCOUNTED':sum(x['accounting']=='UNACCOUNTED' for x in inventory),
 'FACTUAL_MISMATCH_COUNT':2,'factual_mismatches':['Meeting time represented as loss time','Supplied policy schedule represented as not supplied'],
 'CROSS_PERIL_CONTAMINATION_COUNT':0,'cross_peril_scope':'Existing case prose only; contractual Fire extension is not incident contamination',
 'known_material_ocr_mismatch_left_uncorrected':0,'status':'FAIL_BEFORE_NARRATIVE'})
save('final_validation.json',{'branch':'sarvam-real-pilot-repair-review','sha':'be663511063bd29471ad5eed19509b42555d948c',
 'case_reference':'AKG/DL/26-27/04727','case_id':7279,'status':'STOPPED_BEFORE_PAID_NARRATIVE',
 'blocked_by':'Execution safety gate rejected narrative call because supported fields and factual gate had failed. No bypass attempted.',
 'previous_sarvam_evidence_reused':True,'new_sarvam_jobs':0,'historical_sarvam_inr':'3.50','new_sarvam_inr':'0.00',
 'ocr_reviewed':review['reviewed'],'correction_records':len(corrections['corrections']),'ambiguities':len(corrections['ambiguities']),
 'new_usd':ledger['total']['cost_usd'],'provider_attempts':ledger['total']['calls'],'operations':ledger['by_operation'],
 'retries':ledger['total']['retries'],'unknown_cost_attempts':ledger['total']['unknown_cost_attempts'],
 'narrative_generated':False,'docx':None,'pdf':None,'parity':'NOT_TESTED','visual_defects':'NOT_EVALUATED_NO_RENDER',
 'statement_fabricated':False,'statement_status':'STATEMENT_REQUIRES_CONFIRMATION','quote_unquote_populated':False,
 'source_hashes_unchanged':read(A/'source_integrity.json')['unchanged'],'production_code_changes':0,
 'requirements_staged':False,'merge':False,'READY_FOR_SURVEYOR_REVIEW':False,'READY_FOR_MERGE':False})
shutil.copy2(Path(__file__),A/'finalize.py')
print(json.dumps({'cost':ledger['total'],'gate':read(A/'acceptance_gate.json'),'field_counts':read(A/'structured_field_audit.json')['counts']}))
