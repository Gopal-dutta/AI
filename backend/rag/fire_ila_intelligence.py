"""Reusable Fire ILA documentary mapping and deterministic drafting.

No provider, database or filesystem access. It operates on copies; source data,
API values and manual edits remain distinct. Other report profiles never call it.
"""
from __future__ import annotations
import copy
import json
import re

MANUAL = {'manual','user','user_saved','authorized_override'}
AUTHORITATIVE = MANUAL | {'api','website_api','API'}

def obj(value, default):
    if isinstance(value,type(default)):return copy.deepcopy(value)
    try:
        result=json.loads(value or '')
        return result if isinstance(result,type(default)) else copy.deepcopy(default)
    except (ValueError,TypeError):return copy.deepcopy(default)

def text(value):
    if isinstance(value,dict):return str(value.get('value') or '')
    return str(value or '').strip()

def protected(prov,key):return str((prov.get(key) or {}).get('source') or '') in AUTHORITATIVE

def diagnostic(code,section,detail,evidence=(),severity='major'):
    return dict(code=code,section=section,detail=detail,severity=severity,
        category='Fire ILA source and field intelligence',evidence=list(evidence),
        action='Review the linked source and record the surveyor decision; original evidence and authoritative values are preserved.')

def financial_blockers(raw,prov):
    """A review acknowledgement cannot substitute for an authorized reserve."""
    reserve=str(raw.get('fire_provision_amount') if raw.get('fire_provision_amount') is not None else '').strip()
    valid=bool(re.fullmatch(r'(?:(?:Rs\.?|INR|₹)\s*)?\d[\d,]*(?:\.\d{1,2})?(?:/-)?',reserve,re.I))
    if valid and protected(prov,'fire_provision_amount'):return []
    return [diagnostic('RESERVE_DECISION_REQUIRED','provision',
        'Enter an authorized reserve amount before final issue; acknowledging a narrative review does not supply the financial decision.',severity='critical')]

def construction_evidence(pages, documents=None):
    """Separate components/time/area roles; never infer a whole tin building."""
    documents=documents or {};out=[]
    for doc,page,source in pages:
        source=str(source);dtype=str((documents.get(doc) or {}).get('doc_type') or '').upper()
        historical=dtype not in ('JIR','MOM','SURVEY') and (dtype in ('PURCHASE_DEED','SALE_DEED') or bool(re.search(r'purchase\s+(?:deed|agreement|certificate)|sale\s+deed|\bdeed\b|agreement|property\s+record|तामीर|भूखण्ड|भूखंड|बैनामा',source,re.I)))
        basis='historical_document' if historical else 'survey_record' if dtype in ('JIR','MOM','SURVEY') else 'documentary'
        def add(attribute,value,quote,component=''):
            own_basis='reported_by_insured' if re.search(r'(?:as per|according to)\s+(?:the\s+)?insured|insured\s+(?:reported|stated)',quote,re.I) else basis
            value=value.replace('वर्गमीटर','m²').replace('वर्ग मीटर','m²')
            label={'JIR':'joint inspection report','MOM':'minutes of meeting','SURVEY':'survey record','POLICY':'policy schedule'}.get(dtype,'historical property record' if historical else 'document')
            row=dict(attribute=attribute,value=value,document=doc,page=page,quote=quote.strip(),basis=own_basis,component=component,source_label=label)
            if row not in out:out.append(row)
        negative=re.search(r'[^\n.।]*(?:no\s+(?:building|construction)|vacant\s+(?:residential\s+)?plot|तामीर[^।\n]*(?:नही|नहीं)|निर्माण[^।\n]*(?:नही|नहीं))[^\n.।]*',source,re.I)
        if negative:add('historical_condition' if historical else 'property_condition','No construction recorded in this property document',negative[0],'plot')
        for match in re.finditer(r'(?im)^.*\b(?:R\.?C\.?C\.?|reinforced\s+concrete|steel\s+frame|load[ -]bearing)\b.*$',source):
            typed=re.search(r'\bstructure\s+type\s*(?:\([^)]*\))?\s*[:|\-]?\s*(.+)',match[0],re.I)
            if typed:
                selected=typed[1].strip()
                if selected and len(selected)<80:add('construction_type',selected,match[0],'building')
                continue  # printed option labels are not selected structural facts
            value=re.search(r'\b(?:R\.?C\.?C\.?|reinforced\s+concrete|steel\s+frame|load[ -]bearing)\b',match[0],re.I)[0]
            if re.search(r'\b(?:structural\s+frame|frame|columns?|load[ -]bearing)\b',match[0],re.I):
                add('structural_frame',value,match[0],'frame')
        for attribute,component,pattern in (
            ('wall_material','walls',r'(?im)^.*(?:wall\s+material|walls?\s*(?:are|[:|]|made\s+of)|(?:brick|stone|concrete|timber|wooden)\s+(?:masonry\s+)?walls?).*$'),
            ('roof_material','roof',r'(?im)^.*(?:roof\s+(?:material|type)|(?:RCC|concrete|tiled|slate|timber)\s+(?:roof|slab)|roof\s*[:|]).*$'),
            ('floor_material','floor',r'(?im)^.*(?:floor(?:ing)?\s+(?:material|construction)|(?:cement|concrete|tiled|earthen|stone)\s+floor(?:ing)?).*$')):
            for match in re.finditer(pattern,source):
                if re.search(r'brick|stone|concrete|timber|wood|cement|tile|earthen|RCC|slate|metal|steel',match[0],re.I):
                    value=match[0].split('|')[-1].split(':')[-1].strip()
                    if len(value)<150:add(attribute,value,match[0],component)
        for match in re.finditer(r'[^\n.।]*\b(?:tin|steel|metal|asbestos|GI)\s+(?:shed|roof|sheet\w*)[^\n.।]*',source,re.I):
            term=re.search(r'\b(?:tin|steel|metal|asbestos|GI)\s+(?:shed|roof|sheet\w*)',match[0],re.I)[0]
            add('shed_or_roof',term,match[0],'shed' if 'shed' in term.lower() else 'roof')
        for match in re.finditer(r'(?im)^.*(?:ground\s+floor|number\s+of\s+floors|nos?\.?\s+of\s+floors|भूतल|मंजिल).*$',source):
            floor=re.search(r'ground\s+floor(?:\s*\(\d+\))?|भूतल',match[0],re.I)
            value=floor[0] if floor else match[0].split('|')[-1].split(':')[-1].strip()
            if len(value)<100:add('floors',value,match[0],'building')
        for match in re.finditer(r'(?im)^.*(?:year\s+of\s+construction|construction\s+year)\s*[:|\-]?\s*(\d{4}).*$',source):
            add('construction_year',match[1],match[0],'building')
        for match in re.finditer(r'(?im)^.*(?:area|क्षेत्रफल)[^\n]*?(\d[\d,.]*\s*(?:sq\.?\s*(?:yards?|yds?|m(?:etres?)?|ft)|square\s+(?:metres?|yards?|feet)|m[²2]|वर्ग\s*मीटर))[^\n]*',source):
            quote=match[0];near=source[max(0,match.start()-350):min(len(source),match.end()+150)]
            attribute=('built_up_area' if re.search(r'built[ -]?up|covered\s+area|floor\s+area|निर्मित',quote,re.I) else
                       'plot_area' if re.search(r'plot\s+area|land\s+area',quote,re.I) or (historical and re.search(r'plot|land|भूखण्ड|भूखंड|भूमि|प्लाट',near,re.I)) else 'area_unspecified')
            add(attribute,match[1],quote,'plot' if attribute=='plot_area' else 'unspecified')
    return out

def construction_text(facts):
    """Compose by component and time; the evidence rows retain the citations."""
    def values(attribute, historical=False):
        return list(dict.fromkeys(text(f.get('value')).rstrip('.') for f in facts
            if f.get('attribute')==attribute and bool(f.get('basis')=='historical_document')==historical
            and text(f.get('value'))))
    def joined(attribute):return ', '.join(values(attribute))
    parts=[];physical=[]
    kind=joined('construction_type');year=joined('construction_year')
    floors=', '.join(dict.fromkeys(re.sub(r'\s*\(1\)','',text(f['value'])).lower() for f in facts
        if f['attribute']=='floors' and f.get('basis')!='historical_document'))
    if kind:physical.append(kind+' construction')
    if floors:physical.append('comprising '+('the ' if floors=='ground floor' else '')+floors)
    if physical:
        parts.append('The premises are described as '+', '.join(physical)+('.' if not year else ', with the construction year given as '+year+'.'))
    elif year:parts.append('The construction year is given as '+year+'.')
    materials=[]
    for attr,label in (('structural_frame','frame'),('wall_material','walls'),('roof_material','roof'),('floor_material','floor')):
        if joined(attr):materials.append(label+': '+joined(attr))
    if materials:parts.append('The recorded materials are '+ '; '.join(materials)+'.')
    shed=joined('shed_or_roof')
    if shed:
        parts.append('A '+shed+' is also described.'+(' Its relationship to the main structure requires clarification.' if physical or materials else ''))
    historical=[f for f in facts if f.get('attribute')=='historical_condition']
    if historical:
        parts.append('The earlier property record describes an undeveloped plot; this does not establish its condition at the date of loss.')
    if any(f['attribute']=='property_condition' for f in facts):
        parts.append('The property is also described as having no construction. This description requires clarification against any recorded structures.')
    plot=list(dict.fromkeys(text(f.get('value')) for f in facts if f.get('attribute')=='plot_area'))
    if plot:parts.append('The plot area is '+', '.join(plot)+'; this is not the built-up area.')
    built=joined('built_up_area')
    if built:parts.append('The built-up area is described as '+built+'.')
    other=joined('area_unspecified')
    if other:parts.append('A separate area of '+other+' is reported, but its basis and the measured built-up area remain unconfirmed.')
    policy=joined('policy_classification')
    if policy and not (physical or materials):parts.append('The policy describes the construction as '+policy+'; detailed material specifications are not established.')
    # Keep genuine historical material descriptions without promoting them to current findings.
    old=[]
    for attribute in ('construction_type','structural_frame','wall_material','roof_material','floor_material','floors','construction_year','built_up_area'):
        if values(attribute,True):old.append(attribute.replace('_',' ')+': '+', '.join(values(attribute,True)))
    if old:parts.append('The historical property description gives '+ '; '.join(old)+'; its applicability to the present structure requires confirmation.')
    return '\n\n'.join([' '.join(parts)]) if parts else ''

def evidence_from_repo(repo):
    from backend.rag.narrative_guard import passages_from_bundle
    return list(passages_from_bundle(str((repo or {}).get('_cache_bundle') or ''),set()))

def damage_status(row,documents,inspection=()):
    """Status follows the quantity/condition's source, never its severity word."""
    row=copy.deepcopy(row);doc=documents.get(row.get('source_document')) or {}
    fields=doc.get('fields') or {};dtype=str(doc.get('doc_type') or '').upper()
    condition=text(row.get('condition'));explicit=str(row.get('verification_status') or '').upper()
    if re.search(r'\b(?:unaffected|sound|undamaged|not\s+damaged)\b',condition,re.I):status='SOUND_OR_UNAFFECTED'
    elif explicit in ('DISPUTED','PHYSICALLY_VERIFIED','OBSERVED_AFFECTED'):status=explicit
    elif fields.get('statement_by') or fields.get('statement_summary') or dtype in ('STATEMENT','DECLARATION','CLAIM_FORM'):
        status='CLAIMED_DAMAGED'
    elif dtype in ('JIR','MOM','SURVEY') and re.search(r'\b(?:observed|inspection|found|noticed)\b',text(row.get('source_text'))+' '+text(row.get('source_english')),re.I):status='OBSERVED_AFFECTED'
    else:status='REPORTED_AFFECTED' if condition else 'UNVERIFIED_EXTENT'
    row['damage_status']=status
    source_rows=fields.get('item_quantities') or []
    matches=[r for r in source_rows if isinstance(r,dict) and text(r.get('item')).casefold()==text(row.get('item')).casefold()
             and text(r.get('quantity'))==text(row.get('quantity'))]
    if len(matches)==1 and matches[0].get('page'):
        row['source_page']=matches[0]['page']
    location=text(row.get('location') or row.get('context'))
    if location and re.search(r'\b(?:roof|inside|floor|room|factory|yard|premises|godown|warehouse)\b',location,re.I):
        row['location']=location
        spec=text(row.get('specification'))
        if location not in spec:row['specification']=(spec+'; ' if spec else '')+location
    row['condition_as_recorded']=row.get('condition_as_recorded',condition)
    labels={'CLAIMED_DAMAGED':'Reported','REPORTED_AFFECTED':'Reported','UNVERIFIED_EXTENT':'Extent unverified',
        'OBSERVED_AFFECTED':'Observed','PHYSICALLY_VERIFIED':'Physically verified','DISPUTED':'Disputed','SOUND_OR_UNAFFECTED':'Unaffected'}
    prefix=labels[status]+': '
    displayed=text(row['condition_as_recorded'])
    if re.fullmatch(r'(?:completely|fully|totally)\s+(?:burned|burnt)\s+and\s+destroyed(?:\s+in\s+(?:the\s+)?fire)?[.!]?',displayed,re.I):
        displayed='destroyed by fire'
    row['condition']=prefix+displayed if displayed else labels[status]
    if status=='OBSERVED_AFFECTED':
        own=[x for x in inspection if x.get('document')==row.get('source_document') and text(row.get('item')).casefold() in text(x.get('quote')).casefold()]
        quoted=' '.join(re.split(r'\band\s+(?:the|a|an)\s+',text(x.get('quote'))[text(x.get('quote')).casefold().find(text(row.get('item')).casefold()):],flags=re.I)[0] for x in own)
        stronger=re.findall(r'\b(?:melted|destroyed|burned|burnt|completely|total(?:ly)?)\b',text(row['condition_as_recorded']),re.I)
        observed=list(dict.fromkeys(re.findall(r'\b(?:collapsed|broken|damaged)\b',quoted,re.I)))
        if own and observed and any(w.casefold() not in quoted.casefold() for w in stronger):
            row['condition']='Observed: '+', '.join(observed)+'; reported: '+text(row['condition_as_recorded'])
            row['extent_status']='MIXED_REPORTED_AND_OBSERVED'
    row['condition_basis']=status.lower()
    return row

def enrich(raw,prov,repo=None,pages=None):
    """Idempotent Fire ILA-only field enrichment before Builder/composition."""
    f,p=copy.deepcopy(raw),copy.deepcopy(prov);repo=repo or {};documents=repo.get('documents') or {}
    diagnostics=[]
    if pages is None:pages=evidence_from_repo(repo) if repo else []
    facts=construction_evidence(pages,documents) if pages else obj(f.get('_fire_ila_construction_evidence'),[])
    for candidate in obj(f.get('fire_construction_facts'),{}).get('facts') or []:
        if candidate.get('attribute')=='kutcha_pucca' and candidate.get('grounded') is True:
            value=text(candidate.get('value'))
            if not any(x['attribute']=='policy_classification' and x['value']==value for x in facts):
                facts.append(dict(attribute='policy_classification',value=value,document=candidate.get('document'),
                    page=candidate.get('page'),quote=candidate.get('quote'),basis='documentary',component='policy_classification',source_label='policy schedule'))
    if facts:
        f['_fire_ila_construction_evidence']=json.dumps(facts,ensure_ascii=False)
        if not protected(p,'fire_construction'):
            f['fire_construction']=construction_text(facts)
            p['fire_construction']={'source':'deterministic_source_composition','evidence':facts}
        # Compatibility with the registered evidence-section contract.
        old=obj(f.get('fire_construction_facts'),{})
        old.update(status='ok',version=old.get('version','fs1'),documentary_components=facts)
        f['fire_construction_facts']=json.dumps(old,ensure_ascii=False)
        if any(x['attribute']=='historical_condition' for x in facts):
            diagnostics.append(diagnostic('CONSTRUCTION_TEMPORAL_RELATIONSHIP_REVIEW','construction',
                'Historical plot condition and later frame/roof descriptions must not be treated as mutually exclusive without checking dates and property identity.',facts))
    selected=[x for x in obj(f.get('fire_excess_rows'),[]) if isinstance(x,dict) and text(x.get('text'))]
    if len(selected)==1 and not protected(p,'policy_excess'):
        f['policy_excess']=text(selected[0]['text']);p['policy_excess']={'source':'selected_policy_engine','evidence':selected}
    elif len(selected)==1 and text(f.get('policy_excess')) and text(f.get('policy_excess'))!=text(selected[0]['text']):
        diagnostics.append(diagnostic('AUTHORITATIVE_EXCESS_DISCREPANCY','policy_particulars','The authoritative excess and selected Policy Engine excess differ; preserve both for review.',selected,'critical'))
    if documents:
        inventory=[dict(document=name,doc_type=('PROPERTY_RECORD' if any(x['document']==name and x['attribute']=='historical_condition' for x in facts) else d.get('doc_type'))) for name,d in documents.items()]
        f['_fire_ila_document_inventory']=json.dumps(inventory,ensure_ascii=False)
        claims=[];business=[];times=[];extinguish=[]
        for name,d in documents.items():
            df=d.get('fields') or {};dtype=str(d.get('doc_type') or '').upper()
            if df.get('insured_business'):business.append(dict(document=name,doc_type=dtype,value=text(df['insured_business']),
                basis='statement' if df.get('statement_by') or any(s.get('source_document')==name for s in obj(f.get('fire_statement'),{}).get('statements') or []) else 'document'))
            if df.get('estimated_loss'):claims.append(dict(document=name,value=text(df['estimated_loss']),role='documentary_estimate'))
            if df.get('time_of_loss'):times.append(dict(document=name,value=text(df['time_of_loss']),event='incident'))
            for label,value in (df.get('key_values') or {}).items():
                if re.search(r'(?:time.*extinguish|extinguish.*time)',label,re.I):extinguish.append(dict(document=name,value=text(value),event='extinguishment'))
        if business:f['_fire_ila_business_sources']=json.dumps(business,ensure_ascii=False)
        if claims:f['_fire_ila_claim_sources']=json.dumps(claims,ensure_ascii=False)
        if extinguish:f['_fire_ila_extinguishment_sources']=json.dumps(extinguish,ensure_ascii=False)
        inspection=[]
        for document,page,body in pages:
            dtype=str((documents.get(document) or {}).get('doc_type') or '').upper()
            if dtype not in ('JIR','MOM','SURVEY'):continue
            for sentence in re.split(r'(?<=[.!?])\s+|\n\s*\n',str(body)):
                if re.search(r'\b(?:we\s+(?:also\s+)?observed|inspection\s+(?:revealed|showed))\b',sentence,re.I):
                    observation=re.split(r'\bas per\s+(?:the\s+)?insured\b',sentence,flags=re.I)[0].strip().rstrip(' ,')
                    inspection.append(dict(document=document,page=page,quote=observation,status='SURVEY_RECORDED'))
        if inspection:f['_fire_ila_inspection_observations']=json.dumps(inspection,ensure_ascii=False)
        selected_documents={text(r.get('source_file')) for r in obj(f.get('fire_si_rows'),[]) if isinstance(r,dict)}
        zero_items=[]
        for name,d in documents.items():
            if name not in selected_documents:continue
            for row in ((d.get('fields') or {}).get('policy_structure') or {}).get('sum_insured_rows') or []:
                amount=text(row.get('amount'))
                if re.fullmatch(r'0+(?:\.0+)?',amount.replace(',','')):
                    zero_items.append(dict(document=name,page=row.get('source_pages'),description=row.get('description'),amount=amount))
        if zero_items:f['_fire_ila_zero_scheduled_items']=json.dumps(zero_items,ensure_ascii=False)
        normalized=[]
        for t in times:
            match=re.search(r'\b(\d{1,2}[:.]\d{2})\s*(AM|PM)?\b',t['value'],re.I)
            if match:normalized.append((match[1].replace('.',':')+(' '+match[2].upper() if match[2] else ''),t))
        qualified=[t for t in normalized if re.search(r'\b(?:AM|PM)\b',t[0])]
        if qualified and len({t[0] for t in qualified})==1 and not text(f.get('fire_time_of_loss')) and not protected(p,'fire_time_of_loss'):
            f['fire_time_of_loss']='Approximately '+qualified[0][0]
            p['fire_time_of_loss']={'source':'documentary_incident_time','evidence':[t[1] for t in qualified]}
        for key in ('fire_item_rows_source',):
            rows=obj(f.get(key),[])
            if rows:f[key]=json.dumps([damage_status(row,documents,obj(f.get('_fire_ila_inspection_observations'),[])) for row in rows],ensure_ascii=False)
    # The evidence snapshot feeds both Builder and renderer, including a read
    # after cache enrichment; no report content is treated as source evidence.
    if f.get('fire_statement'):
        from backend.rag.statement_fidelity import statement_views
        from backend.rag.fire_ila_statement import compose as compose_statement
        for view in statement_views(f,p):
            if view.get('index') is None or protected(p,view.get('key')):continue
            view['source_reviews']=obj(f.get('_fire_ila_source_reviews'),[])
            presentation=compose_statement(view)
            # Layout conversion is not a source-text edit or a new approval.
            # Keep exact English/approved table text bound to its fidelity hash.
            if not (presentation['tables'] and (view.get('approval') or
                    str(view['record'].get('source_language') or '').lower().startswith('english'))):
                f[view['key']]='\n\n'.join(presentation['quote'])
    f['_fire_ila_diagnostics']=json.dumps(diagnostics,ensure_ascii=False)
    return f,p

def report_sections(sections,raw,protected_sections=(),context=None):
    """Deterministic corrections to automatic prose only; keep manual blanks."""
    sections=copy.deepcopy(sections);protected_sections=set(protected_sections);context=context or {}
    by={s.get('key'):s for s in sections};diagnostics=obj(raw.get('_fire_ila_diagnostics'),[])
    def change(key,paragraphs,kind='paras'):
        if key in by and key not in protected_sections:
            by[key]['kind']=kind;by[key]['items' if kind=='bullets' else 'paras']=list(paragraphs)
            by[key].pop('paras' if kind=='bullets' else 'items',None)
    claim_sources=obj(raw.get('_fire_ila_claim_sources'),[])
    reviews=obj(raw.get('_fire_ila_source_reviews'),[])
    disputed=bool(raw.get('_amount_discrepancies')) or bool([r for r in reviews if set(r.get('fields') or []) & {'md_intimated_loss','initial_estimate','fire_insured_claim'}])
    def amounts(value):
        return set(re.sub(r'[,\s]','',m) for m in re.findall(r'\d[\d,]*(?:\.\d{2})?',text(value)))
    api_amount=amounts(raw.get('md_intimated_loss'))
    disputed=disputed or any(api_amount and amounts(x.get('value'))!=api_amount for x in claim_sources)
    if disputed:
        diagnostics.append(diagnostic('CLAIM_AMOUNT_CONFIRMATION_REQUIRED','insured_claim',
            'API intimation, documentary estimate and/or independent source readings differ. None establishes a verified final claim.',claim_sources+reviews,'critical'))
        if 'insured_claim' in by:
            existing=list(by['insured_claim'].get('paras') or [])
            existing=[p for p in existing if not re.search(r'documentary amount readings|amount stated in the declaration is unclear',p,re.I)]
            change('insured_claim',existing+['The amount stated in the declaration requires confirmation. The intimated figure remains an estimate, not a verified final claim.'])
    from backend.rag.fire_ila_fields import missing
    reserve=raw.get('fire_provision_amount')
    if missing(reserve) or text(reserve).casefold() in ('awaited','n/a','not available'):
        change('provision',['The reserve amount awaits the surveyor’s decision.'])
        diagnostics.append(diagnostic('RESERVE_DECISION_REQUIRED','provision','No authorized reserve amount has been supplied. Final issue requires the surveyor’s reserve decision.',severity='critical'))
    # Qualify the summary cells too; keep editable/API amounts in raw storage.
    for row in by.get('claim_details',{}).get('rows') or []:
        if row.get('label')=='PROVISION AMOUNT' and (missing(reserve) or text(reserve).casefold() in ('awaited','n/a','not available')):
            row['value']='Awaiting surveyor’s reserve decision'
        if row.get('label')=='LOSS CLAIMED' and disputed and re.search(r'\d',text(row.get('value'))):
            row['value']=text(row['value'])+' (intimated estimate; declaration amount requires confirmation)'
    inventory=obj(raw.get('_fire_ila_document_inventory'),[])
    if inventory and not any(str(d.get('doc_type') or '').upper() in ('POLICE','FIR','NEWSPAPER','MEDIA') for d in inventory):
        change('newspaper_police',['No newspaper cutting or police report is on record.'])
    if inventory:
        # Report actual documentary progress, not storage names or speculative requests.
        names={'POLICY':'policy','JIR':'joint inspection report','MOM':'minutes of meeting',
            'STATEMENT':'statement','DECLARATION':'declaration','PURCHASE_DEED':'property deed','PROPERTY_RECORD':'property record'}
        statements=obj(raw.get('fire_statement'),{}).get('statements') or []
        represented={s.get('source_document') for s in statements if s.get('source_document')}
        # A classified statement below already accounts for its own document.
        # Keep other untranscribed statement documents in the generic inventory.
        kinds=list(dict.fromkeys(names[d['doc_type']] for d in inventory if d.get('doc_type') in names
            and not (d.get('document') in represented and d.get('doc_type') in ('STATEMENT','DECLARATION'))))
        joined=(' and '.join(kinds) if len(kinds)<3 else ', '.join(kinds[:-1])+' and '+kinds[-1])
        paragraphs=['The '+joined+' '+('is' if len(kinds)==1 else 'are')+' on record.'] if kinds else []
        if statements:
            from backend.rag.fire_ila_statement import classify
            kinds=list(dict.fromkeys(classify('\n'.join(text(g.get('original')) for g in s.get('segments') or []) or s.get('transcription_original'),s.get('speaker_role')).lower() for s in statements))
            label=', '.join(kinds[:-1])+' and '+kinds[-1] if len(kinds)>1 else kinds[0]
            paragraphs.append('The '+label+' '+('is' if len(kinds)==1 else 'are')+(' also' if paragraphs else '')+' on record.')
        if any(x.get('code') in ('CONSTRUCTION_TEMPORAL_RELATIONSHIP_REVIEW','PROPERTY_CLASSIFICATION_REVIEW') for x in diagnostics) or raw.get('_fact_conflicts'):
            paragraphs.append('Assessment remains subject to clarification of the outstanding property and policy particulars discussed above.')
        lor=text(raw.get('lor_date'))
        from backend.api.report import _parse_dmy,_fire_date
        if _parse_dmy(lor):paragraphs.append('The List of Requirements is dated '+_fire_date(lor)+'. The status of submissions requires confirmation.')
        else:diagnostics.append(diagnostic('DOCUMENT_STATUS_REVIEW','status','An enclosure list does not prove receipt; LOR issue and outstanding submissions remain unverified.',inventory))
        if paragraphs:change('status',paragraphs)
    businesses=obj(raw.get('_fire_ila_business_sources'),[])
    specific=[b for b in businesses if text(b['value']).lower() not in ('manufacturing unit','business','factory','manufacturing')]
    if len({b['value'].lower() for b in specific})>1:
        sources={'MOM':'The meeting record','JIR':'The inspection record','POLICY':'The policy'}
        lines=[('%s describes the business as %s.' % ('The insured' if b.get('basis')=='statement' else sources.get(b['doc_type'],'The property information'),b['value'].rstrip('.'))) for b in specific]
        change('about',lines+['The actual use at the loss location requires confirmation against the policy occupancy.'])
    # Keep the approved introductory lead; state available appointment facts,
    # without converting an API survey date into our attendance assertion.
    from backend.rag.fire_ila_quality import verified_survey
    if (raw.get('date_of_appointment') or raw.get('appointed_by')) and not context.get('verified_survey',verified_survey(raw)):
        insured=text(raw.get('insured')).split('\n')[0]
        lead='Pursuant to the instructions received from your office'
        # The legacy API appointment field can actually be the intimation date.
        # Only the existing appointment resolver may authorize dated instructions.
        para=lead+(' dated '+text(context['appointment']) if context.get('appointment') else '')+', this interim advice concerns '+(insured or 'the insured')+'.'
        if raw.get('date_of_loss'):para+=' The reported loss occurred on '+text(raw['date_of_loss'])+'.'
        if raw.get('date_of_survey'):para+=' The survey date is recorded as '+text(raw['date_of_survey'])+'.'
        change('preamble',[para,'This preliminary advice is based on the claim and inspection records. The nature and scope of attendance require surveyor confirmation.'])
    if 'observations' not in protected_sections and 'observations' in by:
        current=by['observations'].get('items') or by['observations'].get('paras') or []
        cleaned=[]
        for line in current:
            if re.match(r'^Its\s+(?:physical\s+)?condition\b',line,re.I):
                diagnostics.append(diagnostic('ORPHAN_OBSERVATION_REMOVED','observations','An automatic sentence had no identifiable property subject; no missing subject was invented.'))
                continue
            line=re.sub(r'^We met the insured.*?during the survey on ([^.]+)\.',r'The inspection record gives the survey date as \1; attendance requires confirmation.',line,flags=re.I)
            if line not in cleaned:cleaned.append(line)
        change('observations',cleaned,'bullets')
        inspection=obj(raw.get('_fire_ila_inspection_observations'),[])
        if inspection:
            # These are statements of the inspection RECORD, never an invented
            # personal visit by the report generator.
            observed=[]
            for x in inspection:
                finding=re.sub(r'^(?:During (?:the|our) inspection[ ,]*)?we (?:also )?observed that\s*','',x['quote'],flags=re.I)
                finding=re.sub(r'\bthe said\b','the',finding,flags=re.I)
                finding=re.sub(r'\bSolar panels\b','solar panels',finding)
                finding=finding[:1].upper()+finding[1:]
                observed.append(finding.rstrip('.')+'.')
            technical=[x for x in cleaned if not re.search(r'^The insured reported|^The inspection record gives the survey date|land agreement',x,re.I)]
            change('observations',list(dict.fromkeys(observed+technical)),'bullets')
        for review in reviews:
            if review.get('status') not in ('MATCH_SOURCE','OCR_CHECKBOX_MISMATCH') or not set(review.get('fields') or []) & {'fire_observations','fire_observations_final'}:continue
            reading=text(review.get('verified_reading'))
            checkbox=re.search(r'(?:original\s+)?(.+?)\s+checkbox\s+is\s+(checked|unchecked)',reading,re.I)
            if checkbox:
                label=re.sub(r'^(?:The\s+)?(?:original\s+)?','',checkbox[1],flags=re.I).strip()
                prior_line='%s is marked as %s in the joint inspection report.' % (label,checkbox[2].lower())
                line=('The joint inspection report records %s.' % label.lower()
                      if checkbox[2].lower()=='checked' else prior_line)
                items=[item for item in by['observations'].get('items') or [] if item!=prior_line]
                if line not in items:change('observations',items+[line],'bullets')
    # Use only the statement's own cached English segments for chronology.
    # This does not alter/approve the quotation or import policy/JIR assertions.
    container=obj(raw.get('fire_statement'),{})
    chronology=[]
    for rec in container.get('statements') or []:
        segments=rec.get('segments') or []
        from backend.rag.fire_ila_statement import ordered_pages
        perpage={}
        for g in segments:perpage.setdefault(g.get('page'),[]).append(text(g.get('original')))
        order,basis=ordered_pages([(p,'\n'.join(t)) for p,t in perpage.items()]);rank={p:i for i,p in enumerate(order)}
        role=text(rec.get('speaker_role'))
        speaker=('the insured' if re.search(r'owner|insured|proprietor',role,re.I) else
            'the witness' if re.search(r'witness',role,re.I) else
            'the security guard' if re.search(r'security\s+guard',role,re.I) else 'the statement maker')
        start=len(chronology)
        for g in sorted(enumerate(segments),key=lambda x:(rank.get(x[1].get('page'),len(rank)),x[0])):
            segment=g[1]
            if segment.get('kind')!='body':continue
            for clause in re.split(r'(?m)^\s*\d+[.)]\s+',text(segment.get('english'))):
                if not re.search(r'\b(?:broke out|informed|phone|called|arrived|reached|spread|extinguish)\b',clause,re.I):continue
                if re.search(r'\[unclear|\[illegible',clause,re.I):continue
                if re.search(r'bank|customer|policy|sum insured|compensation',clause,re.I):continue
                if re.search(r"\b(?:we|us|our|ours|ourselves|myself|mine)\b|\bI[’'](?:m|ve|d|ll)\b",clause,re.I):
                    # The other members of 'we' are not established. Attribute
                    # the original clause instead of inventing people or
                    # turning it into the report author's observation.
                    line='According to '+speaker+'’s statement: “'+clause.strip()+'”'
                else:
                    line=re.sub(r'\bI\b',speaker,clause.strip())
                    line=re.sub(r'\bmy\b',speaker+"’s",line,flags=re.I)
                    line=re.sub(r'\bme\b',speaker,line,flags=re.I)
                    line=line.replace('a worker working in the factory','a worker at the factory')
                    line=line.replace('As soon as '+speaker+' received the information, '+speaker+' immediately called',
                        'On receiving the information, '+speaker+' immediately called')
                line=line[:1].upper()+line[1:]
                if line not in chronology:chronology.append(line)
        if len(chronology)>start and not chronology[start].startswith('According to '):
            chronology[start]='According to '+speaker+'’s statement, '+chronology[start][:1].lower()+chronology[start][1:]
        if len(chronology)>start and not str((rec.get('fidelity') or {}).get('status') or '')=='VERIFIED':
            diagnostics.append(diagnostic('CHRONOLOGY_TRANSLATION_REVIEW','circumstances','Chronology uses attributed clauses of a cached statement translation; verify the source and English text before final issue.',[{'document':rec.get('source_document'),'page':rec.get('source_pages')}]))
    existing_circ=' '.join(by.get('circumstances',{}).get('paras') or by.get('circumstances',{}).get('items') or [])
    # Keep a supported, already-attributed summary for other statement formats;
    # numbered incident clauses can be composed without losing their sequence.
    numbered=any(re.search(r'(?m)^\s*\d+[.)]',text(g.get('english'))) for rec in container.get('statements') or [] for g in rec.get('segments') or [])
    if chronology and (numbered or not re.search(r'According to|reported|stated|advised',existing_circ,re.I)):
        change('circumstances',chronology,'bullets')
        if 'circumstances' in by and 'circumstances' not in protected_sections:
            by['circumstances']['intro']='The statement on record gives the following reported sequence:'
        locations=obj(raw.get('_incident_locations'),[])
        if raw.get('_fact_conflicts') and ('location' in text(raw.get('_fact_conflicts')).lower() or 'place of loss' in text(raw.get('_fact_conflicts')).lower()):
            diagnostics.append(diagnostic('INCIDENT_LOCATION_REVIEW','circumstances','The case-record and documentary incident locations differ. Discuss the material coverage issue in Policy Purview; preserve all readings internally.'))
        if raw.get('date_of_intimation') and 'circumstances' not in protected_sections:
            line='The loss was intimated on '+text(raw['date_of_intimation'])+'.'
            items=by.get('circumstances',{}).get('items') or []
            if line not in items:change('circumstances',items+[line],'bullets')
    extinguish=obj(raw.get('_fire_ila_extinguishment_sources'),[])
    if extinguish and 'circumstances' in by and 'circumstances' not in protected_sections:
        slot='items' if by['circumstances'].get('kind')=='bullets' else 'paras'
        readings=list(dict.fromkeys(text(x['value']) for x in extinguish))
        line='The joint inspection report gives the extinguishment time as '+readings[0]+'.'
        if len(readings)>1:line+=' Other recorded times differ and require confirmation.'
        if line not in by['circumstances'][slot]:by['circumstances'][slot].append(line)
    # Source-qualified property scope, without deciding solar/shed coverage.
    rows=obj(raw.get('fire_item_rows_source'),[])
    special=[r for r in rows if re.search(r'\b(?:solar|photovoltaic|shed|building)\b',text(r.get('item')),re.I)]
    if special and 'purview' in by:
        for sub in by['purview'].get('subsections') or []:
            if (str(sub.get('title')).upper()=='PROPERTY (ITEM COVERED)'
                    and not {'purview','fire_pp_property'} & protected_sections):
                sub['paras']=[re.sub(r'^The claim has been lodged for the \d+ affected items listed under Affected Items / Specification\.',
                    'The affected property is listed under Affected Items / Specification.',paragraph).replace(
                    'As the incident is reported at a location other than the place of loss intimated, whether this cover responds to the loss, and whether the claimed property comes within its definition and terms, requires confirmation.',
                    'Whether the affected property falls within this cover requires confirmation.') for paragraph in sub['paras']]
                names=list(dict.fromkeys(text(r.get('item')) for r in special))
                note='Cover for '+', '.join(names)+' requires confirmation under the policy definitions and any applicable extensions; Plant and Machinery cover alone does not establish their inclusion.'
                if note not in sub['paras']:sub['paras'].append(note)
                for zero in obj(raw.get('_fire_ila_zero_scheduled_items'),[]):
                    if re.search(r'\bbuilding\b',text(zero.get('description')),re.I):
                        line='The schedule records a zero sum insured for %s. Cover for any shed or building damage is therefore not assumed.' % text(zero['description'])
                        if line not in sub['paras']:sub['paras'].append(line)
        diagnostics.append(diagnostic('PROPERTY_CLASSIFICATION_REVIEW','purview','Reconcile component-level affected property against the actual Policy Engine schedule, including any zero building SI; do not infer solar cover.',special))
    if 'purview' in by and not {'purview','fire_pp_interest'} & protected_sections and rows and not any(re.search(r'\bstock\b',text(r.get('item')),re.I) for r in rows):
        for sub in by['purview'].get('subsections') or []:
            if sub.get('title')=='INSURABLE INTEREST':
                sub['paras']=[p.replace('the relevant ownership and stock records to be submitted by the insured',
                    'the relevant ownership records') for p in sub.get('paras') or []]
    return sections,diagnostics
