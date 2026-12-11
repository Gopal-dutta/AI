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

_CELL_BREAK_RE = re.compile(r'</t[dh]>\s*<t[dh][^>]*>', re.I)
_ROW_BREAK_RE = re.compile(r'</tr>\s*', re.I)

def _flat(source):
    """Table markup -> one 'label | value' line per row; no tag ever reaches a value."""
    s = re.sub(r'<br\s*/?>', ' ', str(source), flags=re.I)
    s = _ROW_BREAK_RE.sub('\n', s)
    s = _CELL_BREAK_RE.sub(' | ', s)
    s = re.sub(r'<[^>]+>', ' ', s)
    s = s.replace('&amp;', '&').replace('&nbsp;', ' ')
    return '\n'.join(re.sub(r'[ \t]{2,}', ' ', ln).strip() for ln in s.split('\n'))

_FRAME_RE = r'\b(?:R\.?C\.?C\.?|reinforced\s+concrete|steel[\s-]+framed?|load[ -]bearing)\b'

def construction_evidence(pages, documents=None):
    """Separate components/time/area roles; never infer a whole tin building.
    Table markup is flattened first: a label cell is never a value."""
    documents=documents or {};out=[]
    for doc,page,source in pages:
        source=_flat(source);dtype=str((documents.get(doc) or {}).get('doc_type') or '').upper()
        historical=dtype not in ('JIR','MOM','SURVEY') and (dtype in ('PURCHASE_DEED','SALE_DEED') or bool(re.search(r'purchase\s+(?:deed|agreement|certificate)|sale\s+deed|\bdeed\b|agreement|property\s+record|तामीर|भूखण्ड|भूखंड|बैनामा',source,re.I)))
        basis='historical_document' if historical else 'survey_record' if dtype in ('JIR','MOM','SURVEY') else 'documentary'
        def add(attribute,value,quote,component=''):
            own_basis='reported_by_insured' if re.search(r'(?:as per|according to)\s+(?:the\s+)?insured|insured\s+(?:reported|stated)',quote,re.I) else basis
            value=value.replace('वर्गमीटर','m²').replace('वर्ग मीटर','m²')
            if not value.strip() or '<' in value or '>' in value:
                return
            label={'JIR':'joint inspection report','MOM':'minutes of meeting','SURVEY':'survey record','POLICY':'policy schedule'}.get(dtype,'historical property record' if historical else 'document')
            row=dict(attribute=attribute,value=value,document=doc,page=page,quote=quote.strip(),basis=own_basis,component=component,source_label=label)
            if row not in out:out.append(row)
        negative=re.search(r'[^\n.।]*(?:no\s+(?:building|construction)|vacant\s+(?:residential\s+)?plot|तामीर[^।\n]*(?:नही|नहीं)|निर्माण[^।\n]*(?:नही|नहीं))[^\n.।]*',source,re.I)
        if negative:add('historical_condition' if historical else 'property_condition','No construction recorded in this property document',negative[0],'plot')
        for match in re.finditer(r'(?im)^.*' + _FRAME_RE + r'.*$',source):
            typed=re.search(r'\bstructure\s+type\s*(?:\([^)]*\))?\s*[:|\-]?\s*(.+)',match[0],re.I)
            if typed:
                selected=typed[1].strip()
                if selected and len(selected)<80:add('construction_type',selected,match[0],'building')
                continue  # printed option labels are not selected structural facts
            value=re.search(_FRAME_RE,match[0],re.I)[0]
            if re.search(r'\b(?:structural\s+frame|framed?|structure|columns?|load[ -]bearing)\b',match[0],re.I):
                add('structural_frame',re.sub(r'\s+',' ',value),match[0],'frame')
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
            # 'roof of GI Sheet' is a GI sheet roof (the component the record names)
            term=re.sub(r'(?i)\bsheets?\b','sheet',term)+(' roof' if re.search(r'sheets?$',term,re.I)
                                                          and re.search(r'\broof',match[0],re.I) else '')
            add('shed_or_roof',term,match[0],'shed' if 'shed' in term.lower() else 'roof')
        for match in re.finditer(r'(?im)^.*(?:ground\s+floor|number\s+of\s+floors|nos?\.?\s+of\s+floors|भूतल|मंजिल).*$',source):
            floor=re.search(r'ground\s+floor(?:\s*\(\d+\))?|भूतल',match[0],re.I)
            value=floor[0] if floor else match[0].split('|')[-1].split(':')[-1].strip()
            # a label with no value (the row's own heading) is never the number of floors
            if not floor and (not re.search(r'\d|floor|storey|G\s*\+',value,re.I)
                              or re.search(r'nos?\.?\s+of\s+floors|number\s+of\s+floors',value,re.I)):
                continue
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
    """Construction only, in plain factual sentences (the section's contract): what the
    records state about the building. Qualifications (an area whose portion is not stated,
    a shed's relation to the main structure, historical / no-construction readings) are
    release-review items (construction_review), never sentences in the report."""
    def values(attribute, historical=False):
        return list(dict.fromkeys(text(f.get('value')).rstrip('.') for f in facts
            if f.get('attribute')==attribute and bool(f.get('basis')=='historical_document')==historical
            and text(f.get('value'))))
    def joined(attribute):return ', '.join(values(attribute))
    parts=[]
    kind=joined('construction_type');year=joined('construction_year')
    floors=list(dict.fromkeys(re.sub(r'\s*\(1\)','',text(f['value'])).lower() for f in facts
        if f['attribute']=='floors' and f.get('basis')!='historical_document'))
    frame=joined('structural_frame')
    desc=[]
    if kind:desc.append(kind+' construction')
    if frame:desc.append(re.sub(r'(?i)^steel[\s-]+framed?$','steel-framed',frame)+' structure' if not kind else '')
    desc=[d for d in desc if d]
    floor_txt=('ground floor only' if floors==['ground floor'] else ', '.join(floors)) if floors else ''
    if desc or floor_txt:
        parts.append('The premises are recorded as '+(('a '+' '.join(desc)) if desc else 'a structure')
                     +((' comprising the '+floor_txt) if floor_txt else '')+'.')
    if year:parts.append('The year of construction is recorded as '+year+'.')
    for attr,label in (('wall_material','walls are'),('roof_material','roof is'),('floor_material','flooring is')):
        if joined(attr):parts.append('The '+label+' recorded as '+joined(attr)+'.')
    shed=joined('shed_or_roof')
    if shed:parts.append('A '+shed+' is also recorded.')
    plot=list(dict.fromkeys(text(f.get('value')) for f in facts if f.get('attribute')=='plot_area'))
    if plot:parts.append('The plot area is recorded as '+', '.join(plot)+'.')
    built=joined('built_up_area')
    if built:parts.append('The built-up area is recorded as '+built+'.')
    other=joined('area_unspecified')
    if other:parts.append('An area of '+other+' is also recorded.')
    policy=joined('policy_classification')
    if policy and not parts:parts.append('The construction is classified as '+policy+'.')
    return ' '.join(parts)

def construction_review(facts):
    """The construction qualifications for the surveyor (never printed)."""
    out=[]
    if any(f.get('attribute')=='area_unspecified' for f in facts):
        out.append(diagnostic('CONSTRUCTION_AREA_BASIS_REVIEW','construction',
            'An area is recorded without the portion of the premises it measures; the report states it as recorded and does not assign it.',
            [f for f in facts if f.get('attribute')=='area_unspecified']))
    if any(f.get('attribute')=='shed_or_roof' for f in facts) and any(f.get('attribute') in ('construction_type','structural_frame','floors') for f in facts):
        out.append(diagnostic('CONSTRUCTION_COMPONENT_REVIEW','construction',
            'A shed / roof-sheet component is recorded beside the main structure; confirm which part of the premises it describes.',
            [f for f in facts if f.get('attribute')=='shed_or_roof']))
    if any(f.get('attribute') in ('historical_condition','property_condition') for f in facts) or any(f.get('basis')=='historical_document' for f in facts):
        out.append(diagnostic('CONSTRUCTION_HISTORICAL_READING_REVIEW','construction',
            'A historical property record (or a no-construction reading) is on file; it does not establish the structure at the date of loss and is not printed.',
            [f for f in facts if f.get('basis')=='historical_document' or f.get('attribute') in ('historical_condition','property_condition')]))
    return out

def evidence_from_repo(repo):
    from backend.rag.narrative_guard import passages_from_bundle
    return list(passages_from_bundle(str((repo or {}).get('_cache_bundle') or ''),set()))

# FIRE-1 correction: seeing / listing / identifying an item is not observing its DAMAGE. A record
# that says the damage could not be inspected / verified is never an observation; an observation
# verb counts only with a damage word in the same clause (never 'we observed a pump listed ...').
_NOT_INSPECTED_RE=re.compile(r"\b(?:could|can|was|were|has|have|had|is|are)?\s*(?:not|never)\s+(?:be\s+|been\s+)?"
    r"(?:physically\s+)?(?:inspect\w*|verif\w*|confirm\w*|seen|examin\w*|assess\w*|accessible|access\w*)\b|"
    r"\b(?:inaccessible|uninspected|unverified|concealed|(?:covered|buried)\s+(?:under|by|with)\s+(?:the\s+)?(?:debris|rubble|tarpaulin|sheets?|water|ash(?:es)?)|"
    r"inspection\s+(?:is\s+|was\s+)?(?:pending|awaited)|pending\s+inspection|yet\s+to\s+be\s+(?:inspected|verified|examined)|"
    r"(?:no|without)\s+(?:physical\s+)?(?:inspection|verification|access))\b|\bcould\s*n[o']t\s+be\s+(?:inspected|verified|confirmed|seen)\b",re.I)
_OBSERVE_RE=re.compile(r'\b(?:observed|inspect\w*|found|noticed|seen|saw|verified|examined)\b',re.I)
_DAMAGE_WORD_RE=re.compile(r'\b(?:damag\w*|burn\w*|charr\w*|melt\w*|collaps\w*|broken|break\w*|destroy\w*|'
    r'scorch\w*|soot\w*|crack\w*|deform\w*|gutted|affected|wet|submerg\w*|bent|tilt\w*|leak\w*|rust\w*|'
    r'shatter\w*|twist\w*|fused|smoke|blacken\w*|ash(?:es)?)\b',re.I)

# FIRE-1 final correction: an observation is OURS only when the clause establishes BOTH the
# observer (we / the undersigned / our surveyor / 'by us' -- our inspection is context only, never
# the observer; never the insured, a witness, a guard, a
# repairer or anyone the clause attributes it to) AND the observed object (the physical damage --
# never an inventory, list, form, photograph, invoice, statement or another report). Ambiguous ->
# not ours. Deterministic, no provider call.
_ATTRIB_RE=re.compile(r'\b(?:informed|told|stated|states|state|reported|reports|claimed|claims|alleged|said|says|'
    r'mentioned|narrated|explained|submitted|intimated|according\s+to|as\s+per|learnt|learned|disclosed|'
    r'conveyed|apprised)\b',re.I)
_INSURED_RE=re.compile(r'\b(?:insured|claimant|owner|proprietor|partner|director)\b',re.I)
_THIRD_RE=re.compile(r'\b(?:insured|claimant|owner|proprietor|partner|director|manager|witness\w*|guard|watchman|'
    r'security|employee|worker|staff|labou?rer|repairer|mechanic|technician|electrician|engineer|OEM|manufacturer|'
    r'dealer|vendor|contractor|police|fire\s*(?:brigade|officer|service)|neighbou?r\w*|he|she|they|him|her|them|'
    r'his|their|someone|people|person)\b',re.I)
# the observer immediately governing the observation verb ('we observed', 'we have also found')
_WE_VERB_RE=re.compile(r'\b(?:we|the\s+undersigned|undersigned|the\s+surveyors?|our\s+(?:surveyor|team|representative|'
    r'engineer))(?:\s+(?:have|had|also|then|further|clearly|personally|physically|duly|could|did))*\s*$',re.I)
_OUR_VISIT_RE=re.compile(r'\b(?:during|in|at|on)\s+(?:the\s+(?:time\s+of\s+)?)?(?:our|the\s+joint)\s+(?:physical\s+)?'
    r'(?:inspection|survey|visit|site\s+visit|verification)\b',re.I)
_DOC_OBJECT=(r'(?:inventory|inventories|lists?|listing|forms?|photo\w*|pictures?|images?|video\w*|footage|'
    r'documents?|invoices?|bills?|statements?|reports?|estimates?|quotations?|registers?|records?|ledgers?|letters?|'
    r'e-?mails?|certificates?|schedules?|papers?|declarations?)')
_DOC_OBJECT_RE=re.compile(r'\b'+_DOC_OBJECT+r'\b',re.I)
_DOC_SOURCE_RE=re.compile(r'\b(?:in|on|from|per|through|by)\s+(?:the\s+)?(?:\w+\s+){0,2}?'+_DOC_OBJECT+r'\b',re.I)

# FIRE-1 boundary correction -- the ACTOR of the observation controls, active or passive. A passive
# observation verb ('was observed', 'were found', 'has been noticed') names its actor in a 'by ...'
# phrase anywhere after it; a survey-context phrase ('during our survey') never overrides an actor
# the clause names. 'by us' / 'by the undersigned' is ours; 'by the fire / flood / heat' is the cause
# of the damage, not an observer; any other actor -- the OEM, the insured, a repairer, a named
# person -- is not us (fail closed).
_PASSIVE_AUX_RE=re.compile(r"\b(?:is|are|was|were|be|been|being|got|get|gets)\s+(?:\w+ly\s+|also\s+|then\s+|further\s+)*$",re.I)
_AGENT_RE=re.compile(r"\bby\s+(?P<agent>(?:the\s+|a\s+|an\s+|its\s+|their\s+|his\s+|her\s+|our\s+|one\s+of\s+(?:the\s+)?)?"
    r"[\w.'’\-]+(?:\s+[\w.'’\-]+){0,3})",re.I)
_OUR_AGENT_RE=re.compile(r"^(?:us|ourselves|me|the\s+undersigned|undersigned|(?:the\s+)?surveyors?|"
    r"our\s+(?:surveyor|team|representative|engineer|survey\s+team)s?)\b",re.I)
_CAUSE_AGENT_RE=re.compile(r"^(?:the\s+|a\s+|an\s+|its\s+)?(?:fire|flames?|heat|smoke|soot|water|flood\w*|rain\w*|"
    r"storm\w*|cyclone|wind\w*|lightning|short[\s-]*circuit\w*|sparks?|spark\w*|explosion|blast|impact|collapse|"
    r"debris|incident|event|loss|accident|inundation|seepage|moisture|leakage|burning|overheating|arcing)\b",re.I)

def _passive_agent(clause,m):
    """The actor a PASSIVE observation verb names: 'ours', 'insured', 'other' -- or '' (no actor
    named, or an active verb)."""
    if not _PASSIVE_AUX_RE.search(clause[:m.start()]):
        return ''
    for a in _AGENT_RE.finditer(clause[m.end():]):
        agent=a.group('agent').strip()
        if _CAUSE_AGENT_RE.search(agent):
            continue                        # what caused the damage, not who observed it
        if _OUR_AGENT_RE.search(agent) and not re.search(r'\bof\s+(?:the\s+|a\s+|an\s+)?(?!us\b|ours\b)[a-z]',agent,re.I):
            return 'ours'                   # 'the surveyor of the carrier' is another party's surveyor
        return 'insured' if _INSURED_RE.search(agent) else 'other'
    return ''

# FIRE-1 real-document correction -- the AUTHOR of the record is the implicit actor of an
# agentless observation in it. In OUR OWN survey record (author_ours: a joint inspection report /
# minutes / survey record whose transcription is not systemically unreliable) 'it was observed
# that ...' / 'X was found burnt' with no actor named is the record author's -- our -- observation.
# Everything that names another actor, attributes the clause ('as per the insured'), or observes a
# document stays exactly as before; in any other record the agentless passive is never ours.
_IMPERSONAL_RE=re.compile(r"\bit\s+(?:was|is|has\s+been)\s+(?:\w+ly\s+)?(?:observed|found|noticed|seen|verified)\b",re.I)

def _observation(src,author_ours=False):
    """'ours' when a clause records OUR observation of physical DAMAGE; 'insured' when a clause
    attributes an observation of damage to the insured; '' otherwise (never guessed)."""
    who=''
    for clause in re.split(r'[;.]|\bbut\b|\bhowever\b',str(src or ''),flags=re.I):
        dmg=_DAMAGE_WORD_RE.search(clause)
        if not dmg:continue
        # 'our inspection / survey' is the CONTEXT, never itself the observation verb
        ctx=[(v.start(),v.end()) for v in _OUR_VISIT_RE.finditer(clause)]
        verbs=[m for m in _OBSERVE_RE.finditer(clause) if not any(a<=m.start()<b for a,b in ctx)]
        agents=[_passive_agent(clause,m) for m in verbs]
        if any(a in ('insured','other') for a in agents):
            if 'insured' in agents:who=who or 'insured'
            continue                        # the clause names another observer: never ours
        for m in verbs:
            before=clause[:m.start()]
            agent=_passive_agent(clause,m)
            if agent in ('insured','other'):
                if agent=='insured':who=who or 'insured'
                break                       # the clause names another actor: never our observation
            if _ATTRIB_RE.search(clause) or (agent!='ours' and _THIRD_RE.search(before) and not _WE_VERB_RE.search(before)):
                if _INSURED_RE.search(clause):who=who or 'insured'
                break                       # another person's observation, or ours only as told to us
            if agent=='ours':
                obj=clause[:m.start()]
                if _DOC_OBJECT_RE.search(obj) or _DOC_SOURCE_RE.search(clause[m.end():]):
                    break
                return 'ours'
            # FIRE-1 acceptance correction: 'during our survey / inspection / visit' says WHEN and
            # WHERE, never WHO -- only an observer the clause names ('we', 'the undersigned', 'our
            # surveyor', 'by us') makes it ours; an unnamed passive ('damage was observed') is not
            if not _WE_VERB_RE.search(before) and not (author_ours and agent=='' and (
                    _PASSIVE_AUX_RE.search(before) or _IMPERSONAL_RE.search(clause))):
                continue                    # no observer established for this verb
            obj=clause[m.end():dmg.start()] if dmg.start()>=m.end() else clause[:m.start()]
            if not _WE_VERB_RE.search(before):
                # the author's agentless passive: what was observed is the clause's subject
                # ('the invoice was found damaged') or what follows 'it was observed that'
                obj=before+' '+(clause[m.end():dmg.start()] if dmg.start()>=m.end() else '')
            if _DOC_OBJECT_RE.search(obj) or _DOC_SOURCE_RE.search(clause[m.end():]):
                break                       # a document / list / photograph was observed, not the damage
            return 'ours'
    return who

def _damage_observed(src,author_ours=False):
    """An observation of physical DAMAGE by us (_observation)."""
    return _observation(src,author_ours)=='ours'

_ITEM_GENERIC={'other','others','various','and','the','of','with','for','all','item','items','etc'}

def _item_in(item,quote):
    """Every distinctive word of an item name stands in the quote -- a plural, or one misread
    letter of a word of 4+ letters ('roof' / 'root'), allowed; never a partial name."""
    words=[w for w in re.findall(r'[a-z]{3,}',text(item).lower()) if w not in _ITEM_GENERIC]
    pool=re.findall(r'[a-z]{3,}',text(quote).lower())
    def seen(w):
        for q in pool:
            if q==w or q.startswith(w) or (w.startswith(q) and len(q)>=4 and len(w)-len(q)<=2):return True
            if len(w)>=4 and len(q)==len(w) and sum(a!=b for a,b in zip(w,q))==1:return True
        return False
    return bool(words) and all(seen(w) for w in words)

def damage_status(row,documents,inspection=()):
    """Status follows the quantity/condition's source, never its severity word."""
    row=copy.deepcopy(row);doc=documents.get(row.get('source_document')) or {}
    fields=doc.get('fields') or {};dtype=str(doc.get('doc_type') or '').upper()
    condition=text(row.get('condition'));explicit=str(row.get('verification_status') or '').upper()
    src_txt=text(row.get('source_text'))+' '+text(row.get('source_english'))
    if re.search(r'\b(?:unaffected|sound|undamaged|not\s+damaged)\b',condition,re.I):status='SOUND_OR_UNAFFECTED'
    elif _NOT_INSPECTED_RE.search(src_txt+' '+condition+' '+text(row.get('group'))):
        # the record says the damage itself was NOT seen: never an observation, whatever else it says
        status='DAMAGE_NOT_VERIFIED'
    elif explicit in ('DISPUTED','PHYSICALLY_VERIFIED','OBSERVED_AFFECTED'):status=explicit
    elif fields.get('statement_by') or fields.get('statement_summary') or dtype in ('STATEMENT','DECLARATION','CLAIM_FORM'):
        status='CLAIMED_DAMAGED'
    elif dtype in ('JIR','MOM','SURVEY') and (_damage_observed(src_txt) or any(
            isinstance(x,dict) and x.get('document')==row.get('source_document') and text(row.get('item'))
            and _item_in(row.get('item'),x.get('quote'))
            and _damage_observed(x.get('quote'),x.get('status')=='SURVEY_RECORDED') for x in inspection)):
        # our own observation of THIS item's damage in its source row, or in our survey record's
        # observation sentence naming the item (_fire_ila_inspection_observations)
        status='OBSERVED_AFFECTED'
    elif _observation(src_txt)=='insured':status='CLAIMED_DAMAGED'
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
        'OBSERVED_AFFECTED':'Observed','PHYSICALLY_VERIFIED':'Physically verified','DISPUTED':'Disputed','SOUND_OR_UNAFFECTED':'Unaffected',
        'DAMAGE_NOT_VERIFIED':'Reported; not physically verified'}
    prefix=labels[status]+': '
    displayed=text(row['condition_as_recorded'])
    if re.fullmatch(r'(?:completely|fully|totally)\s+(?:burned|burnt)\s+and\s+destroyed(?:\s+in\s+(?:the\s+)?fire)?[.!]?',displayed,re.I):
        displayed='destroyed by fire'
    row['condition']=prefix+displayed if displayed else labels[status]
    if row.get('equipment_status'):
        # the equipment role the documents record already states the status (repo_fill.equipment_status)
        row['condition']=displayed or text(row['equipment_status'])
    if status=='OBSERVED_AFFECTED':
        own=[x for x in inspection if x.get('document')==row.get('source_document') and _item_in(row.get('item'),x.get('quote'))]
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
        diagnostics.extend(construction_review(facts))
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
        try:
            from backend.rag.evidence_reconcile import document_reliability
            from backend.rag.repo_fill import case_record
            _rel=document_reliability(repo,case_record(f,p))
        except Exception:
            _rel={}
        for document,page,body in pages:
            dtype=str((documents.get(document) or {}).get('doc_type') or '').upper()
            if dtype not in ('JIR','MOM','SURVEY'):continue
            # a systemically unreliable transcription records no observation of ours (one
            # misread field never removes the record's authority: fact-level reliability)
            if not (_rel.get(document) or {}).get('observations_reliable',True):continue
            for sentence in re.split(r'(?<=[.!?])\s+|\n\s*\n',str(body)):
                if re.search(r'\b(?:we\s+(?:also\s+)?observed|inspection\s+(?:revealed|showed))\b',sentence,re.I) \
                        or _observation(sentence,author_ours=True)=='ours':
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
    if documents:
        _rd=_real_document_evidence(f,p,repo,documents,pages)
        f['_fire_ila_rd_diagnostics']=json.dumps(_rd,ensure_ascii=False)
    else:
        _rd=obj(f.get('_fire_ila_rd_diagnostics'),[])   # a hand-over pass without the repo keeps them
    diagnostics.extend(_rd)
    # The evidence snapshot feeds both Builder and renderer, including a read
    # after cache enrichment; no report content is treated as source evidence.
    if f.get('fire_statement'):
        from backend.rag.statement_fidelity import statement_views
        from backend.rag.fire_ila_statement import compose as compose_statement
        for view in statement_views(f,p):
            if view.get('index') is None or protected(p,view.get('key')):continue
            view['source_reviews']=obj(f.get('_fire_ila_source_reviews'),[])
            presentation=compose_statement(view)
            # Legacy display lines must not become stored paragraph separators.
            # Keep their exact value and the existing English/approved table text.
            if not (presentation['legacy_layout'] or presentation['tables'] and (view.get('approval') or
                    str(view['record'].get('source_language') or '').lower().startswith('english'))):
                f[view['key']]='\n\n'.join(presentation['quote'])
    f['_fire_ila_diagnostics']=json.dumps(diagnostics,ensure_ascii=False)
    # FIRE-1: the derived fact view of THIS field set (any incoming copy is replaced, never read)
    f[VIEW_KEY]=json.dumps(canonical_view(f,p),ensure_ascii=False)
    return f,p

INCIDENT_RECORDS_KEY='_fire_ila_incident_records'
_LIST_HEAD_RE=re.compile(r'(?im)^\W*(?:list\s+of\s+)?documents?\s+(?P<kind>collected|obtained|received|required|requested|'
                         r'to\s+be\s+submitted|called\s+for|pending)\b[^\n]*$')
_LABEL_LINE_RE=re.compile(r'^\W*(?:signed|signature|name|designation|date|place|stamp|seal|for\b)[^:]{0,30}:',re.I)

def _listed_after(body):
    """{kind: [items]} -- the entries a record lists under its own 'documents collected / required'
    heading (an empty heading -- a blank form field -- lists nothing)."""
    out={}
    lines=[ln.strip() for ln in _flat(body).split('\n')]
    for i,ln in enumerate(lines):
        m=_LIST_HEAD_RE.match(ln)
        if not m:continue
        items=[]
        tail=ln[m.end():].strip(' :|-')
        if tail:items.append(tail)
        for nxt in lines[i+1:i+12]:
            if not nxt:continue
            if _LABEL_LINE_RE.match(nxt) or _LIST_HEAD_RE.match(nxt) or re.match(r'^#|^\W*[A-Z][A-Z &/]{6,}:?$',nxt):break
            items.append(nxt.strip(' •-*'))
        k='collect' if re.match(r'collected|obtained|received',m.group('kind'),re.I) else 'request'
        out.setdefault(k,[]).extend(x for x in items if re.search(r'[A-Za-z]{3}',x))
    return out

def _real_document_evidence(f,p,repo,documents,pages):
    """FIRE-1 real-document correction, zero AI: (1) what acts of OURS the records evidence
    (OUR_ACTS_KEY: documents requested / explained, documents collected) -- from our own survey
    record's lists, an LOR date or a documents-requested list whose source is ours, never an
    instruction the insurer gave us; (2) every incident / authority record by its structure and
    markers (incident_taxonomy) with its status facts, and a deterministic INCIDENT REPORTING text
    when the section is blank and records are located; (3) dates whose year contradicts the date of
    loss; (4) a statement maker's ownership role contradicted by another record. Returns the
    surveyor diagnostics; source records are never rewritten."""
    from backend.rag import incident_taxonomy as IT
    from backend.rag.evidence_normalize import year_conflicts, person_role_conflicts
    diags=[]
    ours={n for n,d in documents.items() if str((d or {}).get('doc_type') or '').upper() in ('JIR','MOM','SURVEY')}
    try:
        from backend.rag.evidence_reconcile import document_reliability
        from backend.rag.repo_fill import case_record
        _rel=document_reliability(repo,case_record(f,p))
        ours={n for n in ours if (_rel.get(n) or {}).get('observations_reliable',True)}
    except Exception:
        pass
    acts={'request':[],'explain':[],'collect':[]}
    for doc,page,body in pages:
        if doc in ours:
            for k,items in _listed_after(body).items():
                if items:acts[k].append({'document':doc,'page':page,'items':items[:12]})
    src=str((p.get('documents_requested') or {}).get('source') or '')
    if src.startswith('repo:') and src[5:] in ours and text(f.get('documents_requested')):
        acts['request'].append({'document':src[5:],'items':[text(f.get('documents_requested'))[:200]]})
    if re.search(r'\d{1,2}\s*[./-]\s*\d{1,2}\s*[./-]\s*\d{2,4}',text(f.get('lor_date'))):
        acts['request'].append({'document':'LOR','items':['LOR dated '+text(f.get('lor_date'))]})
    acts['explain']=list(acts['request'])
    f[OUR_ACTS_KEY]=json.dumps({k:v for k,v in acts.items() if v},ensure_ascii=False)
    # (2) incident / authority records -- one per document page, the statement's English text read
    # beside its own source page
    stmt_en={}
    try:
        from backend.rag.statement_fidelity import container
        for s in container(f.get('fire_statement')).get('statements') or []:
            if isinstance(s,dict):
                for pg in str(s.get('source_pages') or '').split(','):
                    stmt_en[(s.get('source_document'),pg.strip())]=str(s.get('translation_english') or '')
    except Exception:
        pass
    dol=text(f.get('date_of_loss'))
    records=[]
    for doc,page,body in pages:
        if doc in ours or str((documents.get(doc) or {}).get('doc_type') or '').upper() in ('POLICY','ENDORSEMENT'):
            continue
        r=IT.classify_record(body,stmt_en.get((doc,str(page)),''))
        if r['kind']=='NONE':continue
        yc=year_conflicts([(doc,page,body)],dol)
        records.append(dict(document=doc,page=page,kind=r['kind'],label=r['label'],authority=r['authority'],
                            dates=r['dates'],review=bool(r['review'] or yc),year_conflicts=yc,
                            observation_by_authority=r['observation_by_authority']))
    status=IT.status_facts([(d,pg,b) for d,pg,b in pages if d not in ('',)])
    f[INCIDENT_RECORDS_KEY]=json.dumps({'records':records,'status':status},ensure_ascii=False)
    # fire-brigade intimation / attendance mentions stay fire_sections' own review (INCIDENT_EVIDENCE_NOT_ASKED)
    for r in [x for x in records if not x['kind'].startswith('FIRE_BRIGADE')]:
        diags.append(diagnostic('INCIDENT_RECORD_REVIEW','newspaper_police',
            '%s identified on page %s of %s by its structure / authority markers%s.' % (
                r['label'],r['page'],r['document'],'; its type or date requires confirmation' if r['review'] else ''),
            [{'document':r['document'],'page':r['page'],'label':r['label']}]))
    news='fire_newspaper_police_report'
    _ours_news=(str((p.get(news) or {}).get('source') or '')=='deterministic_source_composition'
                or bool(text(f.get(news)) and text(f.get(news))==text(f.get('_fire_ila_incident_text'))))
    # The deterministic text is written ONLY where no section record exists (a narrative saved before
    # the section existed) and only from POLICE / AUTHORITY records: a section the narrative step
    # wrote or judged blank ('no_evidence') keeps its own answer, and a fire-brigade-only case stays a
    # review item (fire_sections INCIDENT_EVIDENCE_NOT_ASKED) -- never written here.
    authority=[r for r in records if not r['kind'].startswith('FIRE_BRIGADE')]
    _no_section_record=not obj(f.get('fire_newspaper_police_facts'),{})
    if _ours_news and not (authority and _no_section_record):
        f[news]='';p.pop(news,None);f.pop('_fire_ila_incident_text',None)   # records gone / a section record now exists
    records=authority
    if records and _no_section_record and (not text(f.get(news)) or _ours_news) and not protected(p,news):
        lines=[]
        canon=_parse_dmy_text(dol)
        for r in records:
            ds=[d for d in r['dates'] if not r['year_conflicts'] or not canon or d[-4:]==canon[-4:]]
            dated=(', dated '+ds[0]+',') if ds else ''
            if r['kind']=='APPLICATION_TO_AUTHORITY':
                lines.append('An application concerning the incident%s is on record; its addressee is to be confirmed from the original.' % dated)
            elif r['kind']=='STATEMENT_BEFORE_POLICE':
                lines.append('A declaration recorded before the Police%s is on record.' % dated)
            elif r['kind']=='APPLICATION_TO_POLICE':
                lines.append('An application addressed to the Police%s is on record.' % dated)
            elif r['label']:
                lines.append('A %s%s is on record.' % (r['label'][0].lower()+r['label'][1:] if not r['label'].isupper() else r['label'],dated))
        said={'SAMPLE_COLLECTED':'Samples are recorded as collected from the site for examination.',
              'FORENSIC_REPORT_AWAITED':'The Forensic Science Laboratory report is recorded as awaited.',
              'POLICE_REPORT_AWAITED':'The police report is recorded as awaited.',
              'FIRE_BRIGADE_REPORT_AWAITED':'The fire brigade report is recorded as awaited.'}
        for s in status:
            line=said.get(s['kind'])
            if line and line not in lines:lines.append(line)
        if lines:
            f[news]='\n'.join(dict.fromkeys(lines))
            f['_fire_ila_incident_text']=f[news]
            p[news]={'source':'deterministic_source_composition','evidence':records+status}
    # (3) a date written with another year than the date of loss (kept as written, reviewed)
    for y in year_conflicts(pages,dol):
        diags.append(diagnostic('DATE_YEAR_REVIEW','chronology',
            '%s writes %s; the date of loss on record is in %s. The source is quoted as written.' % (
                y['document'],y['written'],y['canonical_year']),[{'document':y['document'],'page':y['page'],'label':'date as written'}]))
    # (4) the statement maker's ownership role against the other records
    try:
        from backend.rag.statement_fidelity import container, maker_name_latin, STATEMENT_KEY  # noqa: F401
        box=container(f.get(STATEMENT_KEY))
        changed=False
        texts=[(d,b) for d,_pg,b in pages]
        for s in box.get('statements') or []:
            if not isinstance(s,dict):continue
            role=str(s.get('speaker_role') or '');name=maker_name_latin(s)
            conf=person_role_conflicts(name,role,texts+[(s.get('source_document'),str(s.get('translation_english') or ''))])
            if conf and s.get('role_conflict')!=conf:
                s['role_conflict']=conf;changed=True
                diags.append(diagnostic('STATEMENT_ROLE_CONFLICT','statement',
                    'The statement gives %s the role "%s"; other records contradict it (%s). The role is not printed.' % (
                        name or 'its maker',role,'; '.join('%s: %s' % (c['document'],c['evidence']) for c in conf[:3])),conf))
        if changed:
            from backend.rag.statement_fidelity import store
            store(f,box)
    except Exception:
        pass
    return diags

def _parse_dmy_text(v):
    from backend.rag.evidence_normalize import parse_date
    d=parse_date(v)
    return '%02d-%02d-%d' % d if d else ''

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
    # FIRE-1 real-document correction: only a discrepancy about a CLAIM AMOUNT disputes the claim
    # (an item-list note is not one), and readings of one amount stated two ways ('Rs. 12,00,000' /
    # 'about 12 lakh') are a COMPATIBLE APPROXIMATION, recorded as such -- never a difference and
    # never an exact equality (evidence_normalize.money_relation).
    from backend.rag.evidence_normalize import money_relation, EQUAL as _EQ, COMPATIBLE as _CMP, UNKNOWN as _UNK
    # one entry per TAGGED note (a note may carry ';' inside its own text)
    _amount_lines=[x for x in re.split(r';\s*(?=[A-Z][A-Z_]{3,}:)|\n',text(raw.get('_amount_discrepancies'))) if x.strip()]
    # (ITEM_LIST_NOT_RECONCILED is an item-quantity note that shares the key, never an amount dispute)
    disputed=any(not x.strip().startswith('ITEM_LIST_NOT_RECONCILED') for x in _amount_lines) or bool([r for r in reviews if set(r.get('fields') or []) & {'md_intimated_loss','initial_estimate','fire_insured_claim'}])
    def _money(v):
        v=text(v)
        return ('Rs. '+v) if re.fullmatch(r'[\d,]+(?:\.\d+)?',v) else v
    api_txt=_money(raw.get('md_intimated_loss'))
    approx=[]
    for x in claim_sources:
        rel=money_relation(_money(x.get('value')),api_txt) if api_txt else _UNK
        if rel==_CMP:approx.append(dict(x,relation='compatible approximation',case_record=api_txt))
        elif rel not in (_EQ,_UNK) or (rel==_UNK and api_txt and re.search(r'\d',text(x.get('value')))):
            disputed=True
    if approx and not disputed:
        diagnostics.append(diagnostic('CLAIM_AMOUNT_APPROXIMATION_COMPATIBLE','insured_claim',
            'A documentary estimate states the case record amount approximately; recorded as a compatible approximation, not an exact equality.',approx,'minor'))
    # APPROVED WORDING IS NEVER REPLACED HERE (fire_ila_contract): Insured's Claim, Provision
    # Amount, Status, the Preamble and the Claim Details cells keep the composer's standard
    # sentences; About the Insured and the Newspaper / Police section keep their narrative.
    # Every disagreement below is a surveyor-only release item instead.
    if disputed:
        diagnostics.append(diagnostic('CLAIM_AMOUNT_CONFIRMATION_REQUIRED','insured_claim',
            'API intimation, documentary estimate and/or independent source readings differ. None establishes a verified final claim.',claim_sources+reviews,'critical'))
    from backend.rag.fire_ila_fields import missing
    reserve=raw.get('fire_provision_amount')
    if missing(reserve) or text(reserve).casefold() in ('awaited','n/a','not available'):
        diagnostics.append(diagnostic('RESERVE_DECISION_REQUIRED','provision','No authorized reserve amount has been supplied. Final issue requires the surveyor’s reserve decision.',severity='critical'))
    inventory=obj(raw.get('_fire_ila_document_inventory'),[])
    if inventory:
        from backend.api.report import _parse_dmy
        if not _parse_dmy(text(raw.get('lor_date'))):
            diagnostics.append(diagnostic('DOCUMENT_STATUS_REVIEW','status','An enclosure list does not prove receipt; LOR issue and outstanding submissions remain unverified.',inventory))
    businesses=obj(raw.get('_fire_ila_business_sources'),[])
    specific=[b for b in businesses if text(b['value']).lower() not in ('manufacturing unit','business','factory','manufacturing','business / manufacturing')]
    if len({b['value'].lower() for b in specific})>1:
        diagnostics.append(diagnostic('BUSINESS_DESCRIPTION_REVIEW','about',
            'The documents describe the business differently; About the Insured states the established business, the readings are kept here.',specific))
    from backend.rag.fire_ila_quality import verified_survey
    if (raw.get('date_of_appointment') or raw.get('appointed_by')) and not context.get('verified_survey',verified_survey(raw)):
        diagnostics.append(diagnostic('PREAMBLE_ATTENDANCE_REVIEW','preamble',
            'The preamble states the approved survey wording; the physical attendance it records is not verified by a reliable survey record of ours. Confirm the attendance or edit the preamble.'))
    if 'observations' not in protected_sections and 'observations' in by:
        # The composer numbers the points (at most ten, visit-wise: fire_ila_contract). Only
        # an EMPTY section falls back to OUR survey record's own observation sentences, as
        # recorded (OCR line breaks and a leading form label removed, near-duplicates once).
        current=[x for x in (by['observations'].get('items') or by['observations'].get('paras') or [])
                 if str(x).strip() and not re.fullmatch(r'\[?To Be Filled By User\]?',str(x).strip(),re.I)]
        inspection=obj(raw.get('_fire_ila_inspection_observations'),[])
        if not current and inspection:
            observed=[]
            for x in inspection:
                finding=re.sub(r'\s+',' ',str(x.get('quote') or '')).strip()
                finding=re.sub(r'^Observations?\s*(?:&|and)\s*Findings?\s*:\s*','',finding,flags=re.I)
                finding=re.sub(r'the said','the',finding,flags=re.I)
                finding=finding[:1].upper()+finding[1:]
                key=re.sub(r'\W+',' ',finding.lower())
                if finding and not any(key in re.sub(r'\W+',' ',o.lower()) or re.sub(r'\W+',' ',o.lower()) in key for o in observed):
                    observed.append(finding.rstrip('.')+'.')
            if observed:
                by['observations'].update(kind='bullets',items=observed[:10],numbered=True,groups=[])
                by['observations'].pop('paras',None)
        for review in reviews:
            if review.get('status') not in ('MATCH_SOURCE','OCR_CHECKBOX_MISMATCH') or not set(review.get('fields') or []) & {'fire_observations','fire_observations_final'}:continue
            diagnostics.append(diagnostic('OBSERVATION_SOURCE_REVIEW','observations',
                'An independent source reading concerns an observation: '+text(review.get('verified_reading'))[:300],[review]))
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
    # Preserve an existing circumstances narrative for unnumbered statements.
    # A whole first-person paragraph is not a concise incident summary. Explicit
    # numbered clauses still supply the registered ordered chronology; an empty
    # section can still receive an attributed account.
    numbered=any(re.search(r'(?m)^\s*\d+[.)]',text(g.get('english'))) for rec in container.get('statements') or [] for g in rec.get('segments') or [])
    if chronology and (numbered or not existing_circ.strip()):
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
    if extinguish:
        # a recorded extinguishment time is a chronology fact for the surveyor's review, never
        # a document-named sentence appended to Circumstances
        diagnostics.append(diagnostic('EXTINGUISHMENT_TIME_REVIEW','circumstances',
            'Recorded extinguishment time(s): '+', '.join(dict.fromkeys(text(x['value']) for x in extinguish))
            +'. Confirm against the discovery / fire-brigade times before stating it.',extinguish))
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
        diagnostics.append(diagnostic('PROPERTY_CLASSIFICATION_REVIEW','purview','Reconcile component-level affected property against the actual Policy Engine schedule, including any zero building SI; do not infer cover for property the schedule does not list.',special))
    if 'purview' in by and not {'purview','fire_pp_interest'} & protected_sections and rows and not any(re.search(r'\bstock\b',text(r.get('item')),re.I) for r in rows):
        for sub in by['purview'].get('subsections') or []:
            if sub.get('title')=='INSURABLE INTEREST':
                sub['paras']=[p.replace('the relevant ownership and stock records to be submitted by the insured',
                    'the relevant ownership records') for p in sub.get('paras') or []]
    # FIRE-1: reliability findings from the derived fact view -- named for the release review,
    # never a change to what prints (the sections above are left exactly as they are)
    diagnostics.extend(reliability_findings(sections, raw, protected_sections))
    # FIRE-1 real-document correction: an action of OURS the records do not evidence is not
    # printed (procedural_claims), then the final deterministic prose sanitation (after every
    # factual rule; it never changes a fact)
    sections,proc=procedural_claims(sections,raw,protected_sections)
    diagnostics.extend(proc)
    sections=sanitize_sections(sections,protected_sections)
    return sections,diagnostics


# ══ FIRE-1 real-document correction: procedural action claims attributed to us ══════════════════
# 'we requested / explained / advised / informed / asked / instructed / collected / obtained ...'
# is a factual claim about OUR conduct. In model-written or composed (dynamic) prose it prints only
# when a record of ours evidences that kind of act (OUR_ACTS_KEY, built by enrich from provenance:
# a documents list in our own survey record, an LOR date, a documents-collected list of ours). An
# instruction the insurer gave us is not evidence that we carried it out. Approved static sections
# (status, provision, declaration) and surveyor-typed sections are never touched.
OUR_ACTS_KEY='_fire_ila_our_acts'
_PROC_VERBS={'request':r'request(?:ed)?|asked|sought|called\s+for',
             'explain':r'explained|advised|informed|apprised|instructed|briefed|guided|discussed',
             'collect':r'collected|obtained|received|took\s+(?:copies|possession)'}
_PROC_OBJECT=re.compile(r'\b(?:documents?|list|LOR|requirements?|papers|records?|bills?|invoices?|estimates?|'
                        r'quotations?|details|particulars|information|copies|statements?|photographs?)\b',re.I)
_PROC_WE=re.compile(r'\b(?:we|the\s+undersigned|our\s+(?:surveyor|team|representative))\b',re.I)
_STATIC_SECTIONS={'status','provision','declaration','insured_claim','claim_details','policy_particulars'}

def _act_kind(clause):
    for kind,rx in _PROC_VERBS.items():
        if re.search(r'\b(?:'+rx+r')\b',clause,re.I) and _PROC_OBJECT.search(clause):
            return kind
    return ''

def procedural_claims(sections,raw,protected_sections=()):
    """Remove from dynamic prose each clause claiming an act of ours that no record of ours
    evidences; one PROCEDURAL_CLAIM_UNSUPPORTED diagnostic per removal. Pure, idempotent."""
    acts=obj(raw.get(OUR_ACTS_KEY),{})
    out=[];sections=copy.deepcopy(sections)
    for sec in sections:
        key=sec.get('key')
        if key in _STATIC_SECTIONS or key in set(protected_sections):continue
        for field in ('paras','items'):
            vals=sec.get(field)
            if not isinstance(vals,list):continue
            new=[]
            for para in vals:
                if not isinstance(para,str) or not para.strip():new.append(para);continue   # a deliberate blank line stays
                kept=[]
                from backend.rag.report_text import split_sentences
                for sent in split_sentences(para):
                    m=_PROC_WE.search(sent)
                    if not m or not _act_kind(sent):kept.append(sent);continue
                    lead,body=sent[:m.end()],sent[m.end():]
                    clauses=re.split(r',\s*(?:and\s+)?|\s+and\s+(?=[a-z]+ed\b|took\b|asked\b)',body.strip().rstrip('.'))
                    good=[c for c in clauses if not _act_kind(c) or acts.get(_act_kind(c))]
                    bad=[c for c in clauses if c not in good]
                    for c in bad:
                        out.append(diagnostic('PROCEDURAL_CLAIM_UNSUPPORTED',key or '',
                            'Not printed: "%s %s" -- no record of ours evidences this act.' % (lead.strip(),c.strip()),
                            [{'document':'','label':'no record of ours (survey record / LOR) evidences it'}]))
                    if not bad:kept.append(sent);continue
                    if good:
                        body=good[0] if len(good)==1 else ', '.join(good[:-1])+' and '+good[-1]
                        kept.append(lead+' '+body.strip()+'.')
                para2=' '.join(kept).strip()
                if para2:new.append(para2)
            sec[field]=new
    return sections,out


# ══ FIRE-1 real-document correction: final prose sanitation ═══════════════════════════════════════
# Text-assembly defects only, AFTER every factual rule: a dangling citation lead-in ('attached as.'),
# an empty reference / parentheses, doubled punctuation, an orphan conjunction at a sentence end, the
# same sentence twice in a paragraph. Never a word of fact changes; quotations and typed sections are
# never touched.
_DANGLING_RE=re.compile(r'\s*,?\s*\b(?:attached|enclosed|annexed|marked|placed)\s+(?:as|at|herewith)\s*(?=[.;:]|$)',re.I)
_EMPTY_REF_RE=re.compile(r'\s*\(\s*(?:annexure|ref(?:erence)?|see|page|attached\s+as)?\s*[:.\-]?\s*\)',re.I)
_ORPHAN_RE=re.compile(r'\s*,?\s*\b(?:and|or|but|while|whereas|with|of|as)\s*([.;:])',re.I)

def sanitize_prose(t):
    """Deterministic clean-up of assembled prose; idempotent; facts unchanged."""
    if not isinstance(t,str) or not t.strip():return t
    s=_DANGLING_RE.sub('',t)
    s=_EMPTY_REF_RE.sub('',s)
    s=_ORPHAN_RE.sub(r'\1',s)
    s=re.sub(r'([“"‘\'])\s*\1+',r'\1',s)                       # a doubled quote mark
    # a source's own quoted name inside our quotation marks: its straight pair becomes single
    # curly quotes (“‘X’ Road”), never a doubled or unbalanced mark
    s=re.sub(r'“([^“”]*)”',lambda m:'“'+re.sub(r'"([^"]+)"',r'‘\1’',m.group(1))+'”',s)
    s=re.sub(r'(?<!\.)\.{2}(?!\.)',  '.',s)                    # 'shed..' -> 'shed.' (an ellipsis stays)
    s=re.sub(r'\s+([,;:])',r'\1',s)
    s=re.sub(r'\s+\.(?!\.)','.',s)
    s=re.sub(r'([,;:])\1+',r'\1',s)
    s=re.sub(r'[ \t]{2,}',' ',s).strip()
    from backend.rag.report_text import split_sentences
    seen=set();kept=[]
    for sent in split_sentences(s):
        k=re.sub(r'\W+','',sent.lower())
        if k and k in seen:continue
        seen.add(k);kept.append(sent)
    return ' '.join(kept) if len(kept)>1 or kept!=[s] else s

def sanitize_sections(sections,protected_sections=()):
    sections=copy.deepcopy(sections);prot=set(protected_sections)
    for sec in sections:
        if sec.get('key') in prot or sec.get('kind') in ('statement','verbatim','static','table'):continue
        for field in ('paras','items'):
            if isinstance(sec.get(field),list):
                sec[field]=[sanitize_prose(x) if isinstance(x,str) else x for x in sec[field]]
        # a typed purview subsection keeps its own text exact; its untouched peers are cleaned alike
        _order=('fire_pp_cause','fire_pp_validity','fire_pp_place','fire_pp_property','fire_pp_occupancy','fire_pp_interest')
        for i,sub in enumerate(sec.get('subsections') or []):
            if i<len(_order) and _order[i] in prot:
                continue
            if isinstance(sub,dict) and isinstance(sub.get('paras'),list):
                sub['paras']=[sanitize_prose(x) if isinstance(x,str) else x for x in sub['paras']]
    return sections


# ══ FIRE-1: the Fire ILA canonical FACT VIEW ═════════════════════════════════════════════════
# A DERIVED, compose-time, surveyor / report-quality view -- never evidence, never a store, never a
# source of truth. It summarises what the EXISTING sources already say: the case record (API) and
# its display precedence, documentary provenance, the reconciliation's conflict notes and the
# surveyor's own entries. It is recomputed on every composition from the field set and its
# provenance (an incoming copy is never read), and it promotes nothing:
#   display_basis  API_DISPLAYED -- the value SELECTED FOR DISPLAY under the existing API-display
#                  precedence; it is NOT a verification. SURVEYOR_ENTERED / DOCUMENTARY / DERIVED / NONE.
#   verification   CONFLICT, MISSING, NOT_ADMISSIBLE, SURVEYOR_AUTHORITY, CORROBORATED_BY_DOCUMENT
#                  (the document reading the display replaced states the same value) or
#                  NOT_INDEPENDENTLY_VERIFIED (a case-record / documentary value nothing here checked).
# Nothing in it ever upgrades a value: a missing, conflicting, stale, ambiguous or unsupported fact
# stays exactly that.
VIEW_KEY = '_fire_ila_canonical'
VIEW_VERSION = 'fire1-view-1'
_API_SOURCES = {'api', 'website_api', 'API'}
_BLANKISH = re.compile(r'^\s*(?:awaited|n/?a|not\s+available|not\s+found(?:\s+in\s+the\s+document)?\.?|'
                       r'to\s+be\s+filled\s+by\s+user|\[to\s+be\s+filled\s+by\s+user\]|null|none|-+)\s*$', re.I)
# the reconciliation note words that name each fact (a note naming it = the fact is in CONFLICT)
_CONFLICT_WORDS = {
    'date_of_loss': r'date\s+of\s+loss', 'policy_no': r'policy\s+(?:number|no)', 'policy_period': r'policy\s+period|period\s+of\s+insurance',
    'type_of_policy': r'POLICY_TYPE_CONFLICT|policy\s+type|type\s+of\s+policy', 'insurer_claim_no': r'CLAIM_NO_CONFLICT|claim\s+number',
    'location_of_loss': r'place\s+of\s+loss', 'fire_loss_location': r'place\s+of\s+loss|incident\s+site',
    'cause_of_loss_brief': r'cause\s+of\s+loss', 'insured': r'INSURED_IDENTITY', 'insurer': r'INSURER_ADDRESS|insurer\s*\(',
    'ref_no': r'case\s+reference', 'fire_total_sum_insured': r'total\s+sum\s+insured', 'date_of_survey': r'\bsurvey\b',
    'md_intimated_loss': r'formal\s+claim|estimate', 'fire_risk_location': r'risk\s+location',
}
_JSON_KEYS = ('fire_item_rows_source', 'affected_items_rows', 'fire_si_rows', 'fire_excess_rows', 'policy_particulars')
_UNIT_CLASS = (('count', r'^(?:nos?\.?|numbers?|pcs\.?|pieces?|units?|no\.)$'), ('set', r'^sets?$'),
               ('mass', r'^(?:kgs?\.?|kilograms?|tons?|tonnes?|quintals?|mt)$'),
               ('length', r'^(?:m|mtrs?|metres?|meters?|rmt|ft|feet|rft)$'), ('area', r'^(?:sq\.?\s*(?:ft|m|mtr)|sqft|sqm|sft)$'),
               ('volume', r'^(?:ltrs?|litres?|liters?|kl)$'), ('lot', r'^lots?$'), ('bag', r'^bags?$'), ('box', r'^(?:boxes|box|cartons?)$'))


def gef_admissible(state):
    """Whether a GEF fact state may be read as verified input (decision 12). Only AUTHORITATIVE and
    VERIFIED (SOURCE_EXACT) are; AUTHORITY_REVIEW_REQUIRED, STORE_VERSION_STALE, STALE, CONFLICTING,
    UNVERIFIED, MISSING and anything unknown are not."""
    return str(state or '').upper() in ('AUTHORITATIVE', 'VERIFIED', 'SOURCE_EXACT')


def _vnorm(key, v):
    """A comparison form: dates as day tuples, amounts as digits, otherwise letters + digits."""
    s = text(v)
    if key.startswith('date_') or key == 'policy_period':
        from backend.rag.survey_visits import dates_of
        d = sorted(set(dates_of(s)))
        if d:
            return tuple(d)
    if key in ('md_intimated_loss', 'fire_total_sum_insured'):
        return re.sub(r'\D', '', re.sub(r'\.0+\b', '', s))
    return re.sub(r'[^a-z0-9]+', '', s.casefold())


def _missing(v):
    from backend.rag.fire_ila_fields import missing
    return missing(v) or bool(_BLANKISH.match(text(v)))


def _unit_class(u):
    u = re.sub(r'\s+', ' ', str(u or '')).strip().casefold().rstrip('.')
    for name, rx in _UNIT_CLASS:
        if re.match(rx, u, re.I):
            return name
    return u or ''


def _row_unit(r):
    u = text(r.get('unit') or r.get('uom'))
    if not u:
        m = re.search(r'\d[\d,.]*\s*([A-Za-z][A-Za-z. ]{0,10})$', text(r.get('quantity')))
        u = m.group(1) if m else ''
    return _unit_class(u)


def _item_key(name):
    return re.sub(r'[^a-z0-9]+', ' ', text(name).casefold()).strip()


def unit_ambiguities(raw):
    """Items the claim-side documents record in different UNIT classes (e.g. '10 Nos' and '1 set'):
    [{item, readings: [{document, quantity, unit}]}]. Read from the server's own source rows
    (`_fire_equipment_evidence`); a quantity in such a unit is not admissible as one count."""
    ev = obj(raw.get('_fire_equipment_evidence'), {})
    rows = [r for r in (ev.get('source_rows') if isinstance(ev, dict) else []) or [] if isinstance(r, dict)]
    rows += [dict(r, source_document=r.get('source_document') or r.get('document'))
             for r in obj(raw.get('fire_item_rows_source'), []) if isinstance(r, dict)]
    by = {}
    for r in rows:
        k, u = _item_key(r.get('item')), _row_unit(r)
        if k and u:
            by.setdefault(k, []).append({'document': text(r.get('source_document')), 'quantity': text(r.get('quantity')),
                                         'unit': u, 'item': text(r.get('item'))})
    out = []
    for k, rs in by.items():
        if len({x['unit'] for x in rs}) > 1 and len({x['document'] for x in rs}) > 1:
            seen, readings = set(), []
            for x in rs:
                if (x['document'], x['unit']) not in seen:
                    seen.add((x['document'], x['unit']))
                    readings.append({kk: x[kk] for kk in ('document', 'quantity', 'unit')})
            out.append({'item': rs[0]['item'], 'readings': readings})
    return out


def _damage_basis(r):
    st = str(r.get('condition_basis') or r.get('damage_status') or r.get('verification_status') or '').upper()
    grp = text(r.get('group')).casefold()
    if st == 'DAMAGE_NOT_VERIFIED' or 'not physically verified' in grp or 'not verified' in grp:
        return 'not_physically_verified'
    if st in ('OBSERVED_AFFECTED', 'PHYSICALLY_VERIFIED'):
        return 'observed_by_us'
    if st in ('CLAIMED_DAMAGED',):
        return 'claimed_or_informed_by_insured'
    if st in ('REPORTED_AFFECTED',):
        return 'reported'
    if st == 'DISPUTED':
        return 'disputed'
    if st == 'UNVERIFIED_EXTENT':
        return 'extent_unverified'
    return 'basis_not_recorded'


def _items_view(raw):
    from backend.rag.fire_coverage import item_class
    rows = [r for r in obj(raw.get('affected_items_rows'), []) if isinstance(r, dict)] or \
           [r for r in obj(raw.get('fire_item_rows_source'), []) if isinstance(r, dict)]
    ambiguous = {_item_key(a['item']) for a in unit_ambiguities(raw)}
    spec = text(raw.get('fire_spec_conflicts'))
    ident = [n for n in str(raw.get('_fact_conflicts') or '').split(';') if 'IDENTIFIER_CONFLICT' in n]
    out = []
    for r in rows:
        name = text(r.get('item'))
        k = _item_key(name)
        out.append({
            'item': name[:200], 'source_document': text(r.get('source_document')),
            'class': item_class(r),
            'quantity': text(r.get('quantity')), 'unit': text(r.get('unit')),
            'quantity_status': ('NOT_ADMISSIBLE' if k and k in ambiguous else
                                'MISSING' if not text(r.get('quantity')) else 'AS_RECORDED'),
            'specification': text(r.get('specification'))[:300],
            'specification_status': ('CONFLICT' if (name and spec and name.casefold() in spec.casefold())
                                     or any(name and name.casefold() in n.casefold() for n in ident)
                                     else 'MISSING' if not text(r.get('specification')) else 'AS_RECORDED'),
            'damage_basis': _damage_basis(r),
            'condition_as_recorded': text(r.get('condition_as_recorded') or r.get('condition'))[:200],
        })
    return out


def _policy_view(raw):
    pp = obj(raw.get('policy_particulars'), {})
    prim = pp.get('primary') if isinstance(pp, dict) else {}
    prim = prim if isinstance(prim, dict) else {}
    sched = [r for r in prim.get('coverage_schedule') or [] if isinstance(r, dict)]
    endorse = [{k: r.get(k) for k in ('description', 'amount', 'effective_date', 'document') if r.get(k)}
               for r in sched if r.get('effective_date')]
    notes = [n.strip() for n in str(raw.get('_policy_discrepancies') or '').split(';') if 'ENDORSEMENT' in n.upper()]
    si = [r for r in obj(raw.get('fire_si_rows'), []) if isinstance(r, dict)]
    ex = [r for r in obj(raw.get('fire_excess_rows'), []) if isinstance(r, dict)]
    return {
        'occupancy': text(raw.get('fire_type_of_shop') or raw.get('fire_policy_occupancy'))[:200],
        'total_sum_insured': text(raw.get('fire_total_sum_insured'))[:200],
        'section_wise_si_rows': len(si),
        'excess_rows': len(ex), 'excess_decided': bool(ex),
        'endorsements': endorse, 'endorsement_notes': notes,
        'financiers': list(prim.get('financiers') or [])[:20], 'bank_clause': bool(prim.get('bank_clause')),
        'coinsurance': prim.get('coinsurance') or None,
        'printed_only': True,          # held for the surveyor; FIRE-1 prints no new row
    }


_CAUSE_WORD_RE = re.compile(r'\b(?:cause[ds]?|origin(?:ated)?|started|short[\s-]*circuit|spark\w*|overheat\w*|'
                            r'electrical\s+fault|ignit\w*)\b', re.I)


def _cause_view(raw):
    """The cause as each source role states it, kept apart -- never merged into one conclusion:
    reported (the case record's display value), documented (the claim documents' readings), observed
    (OUR survey record's own sentences naming a cause / origin) and authority_recorded (a grounded fire
    brigade / police record naming one, attributed). `concluded` is never filled here: no conclusion is
    drawn by the view."""
    documented = [x.strip() for x in text(raw.get('_fire_documented_cause')).split(' / ') if x.strip()]
    observed = [text(x.get('quote'))[:300] for x in obj(raw.get('_fire_ila_inspection_observations'), [])
                if isinstance(x, dict) and _CAUSE_WORD_RE.search(text(x.get('quote')))]
    try:
        from backend.rag.fire_sections import incident_records
        authority = [{'kind': r['kind'], 'document': r.get('document'), 'quote': text(r.get('quote'))[:300]}
                     for r in incident_records(raw) if r['kind'] in ('fire_service_report', 'police_record',
                                                                      'local_authority', 'other_official')
                     and _CAUSE_WORD_RE.search(text(r.get('quote')))]
    except Exception:
        authority = []
    return {'reported': text(raw.get('cause_of_loss_brief'))[:200], 'reported_basis': 'case record display value',
            'documented': documented, 'observed_by_us': observed, 'authority_recorded': authority,
            'concluded': None, 'status': ('CONFLICTING_READINGS' if len({d.casefold() for d in documented}) > 1
                                          else 'AS_RECORDED' if documented or observed or authority else 'REPORTED_ONLY')}


def canonical_view(raw, prov):
    """{version, facts: {key: entry}, affected_items: [...], policy: {...}, unit_ambiguities: [...]}.
    Pure; reads only the field set and its provenance."""
    from backend.rag.fire_ila_fields import FIRE1_FACTS
    raw, prov = raw or {}, prov or {}
    notes = [n.strip() for n in (str(raw.get('_fact_conflicts') or '') + ';' + str(raw.get('_amount_discrepancies') or '')).split(';')
             if n.strip()]
    facts = {}
    for key, group, role, severity, deps in FIRE1_FACTS:
        v = raw.get(key)
        p = prov.get(key) if isinstance(prov.get(key), dict) else {}
        src = str(p.get('source') or '')
        is_missing = _missing(v) if key not in _JSON_KEYS else not obj(v, None)
        if src in _API_SOURCES and not is_missing:
            basis = 'API_DISPLAYED'
        elif src in MANUAL and not is_missing:
            basis = 'SURVEYOR_ENTERED'
        elif is_missing:
            basis = 'NONE'
        elif re.match(r'(?:deterministic|derived|selected_policy_|documentary_)', src):
            basis = 'DERIVED'
        else:
            basis = 'DOCUMENTARY'
        alts = []
        disp = text(p.get('displaced_value'))
        disp_src = str((p.get('displaced_provenance') or {}).get('source') or '')
        if disp and not _missing(disp) and _vnorm(key, disp) != _vnorm(key, v):
            alts.append({'value': disp[:300], 'source': disp_src or 'unknown', 'kind': 'displaced_by_display_precedence'})
        rx = _CONFLICT_WORDS.get(key)
        named = [n for n in notes if rx and re.search(rx, n, re.I)
                 and not re.search(r'\b(?:is used|superseded)\b', n, re.I)]
        if is_missing:
            ver = 'MISSING'
        elif named or (alts and disp_src not in MANUAL):
            ver = 'CONFLICT'
        elif basis == 'SURVEYOR_ENTERED':
            ver = 'SURVEYOR_AUTHORITY'
        elif basis == 'API_DISPLAYED' and disp and not alts:
            ver = 'CORROBORATED_BY_DOCUMENT'
        else:
            ver = 'NOT_INDEPENDENTLY_VERIFIED'
        facts[key] = {
            'group': group, 'expected_role': role, 'source': src or ('none' if is_missing else 'unknown'),
            'display_basis': basis, 'verification': ver, 'conflict': ver == 'CONFLICT',
            'conflict_notes': [n[:240] for n in named], 'alternatives': alts,
            'value': ('' if key in _JSON_KEYS else text(v)[:300]), 'primary_severity': severity,
            'narrative_dependants': list(deps),
        }
    return {'version': VIEW_VERSION, 'derived': True,
            'note': 'compose-time view of existing sources; never evidence, never read back',
            'facts': facts, 'cause': _cause_view(raw), 'affected_items': _items_view(raw), 'policy': _policy_view(raw),
            'unit_ambiguities': unit_ambiguities(raw)}


# ── FIRE-1: reliability findings (release-review items, never a change to what prints) ──────
_SECTION_TEXT_KEYS = ('about', 'construction', 'circumstances', 'newspaper_police', 'nature', 'observations')
_CONFIRM_RE = re.compile(r'\b(?:confirm(?:s|ed)|establish(?:es|ed)|verified|prov(?:es|ed)|conclusively|undoubtedly|'
                         r'it\s+is\s+evident|concluded|ascertained)\b', re.I)
_NEGATED_RE = re.compile(r'\b(?:not|never|yet\s+to\s+be|requires?|required|subject\s+to|pending|awaiting|awaited|'
                         r'cannot|could\s+not|unable|unless|until|whether|to\s+be)\b[^.;]{0,30}$', re.I)
_PERSON_ATTR_RE = re.compile(r'\b(?:the\s+)?(?:insured|witness|security\s+guard|guard|owner|proprietor|representative|'
                             r'partner|director|manager|employee|staff|worker|neighbou?r)s?\b[^.;]{0,30}$', re.I)
_RECORD_ATTR_RE = re.compile(r'\b(?:as\s+per|according\s+to|records?|recorded|states?|stated|certif\w+|reports?|reported)\b|'
                             r'\b(?:fire\s+(?:brigade|service|officer)|police|FIR|panch\w*nama|tehsildar|electrical\s+inspector|'
                             r'OEM|manufacturer|laboratory|forensic)\b', re.I)


def _section_sentences(sec):
    from backend.rag.report_text import split_sentences
    parts = list(sec.get('paras') or []) + list(sec.get('items') or [])
    for sub in sec.get('subsections') or []:
        parts += list(sub.get('paras') or [])
    for p in parts:
        for s in split_sentences(text(p)):
            if s.strip():
                yield s.strip()


def role_word_findings(sections, protected_sections=()):
    """A sentence stating a fact as CONFIRMED / ESTABLISHED / CONCLUDED with no record behind the word:
    unattributed -> ROLE_WORD_MISMATCH (major); attributed to a person's account ('the insured
    confirmed') -> ROLE_WORD_MISMATCH (minor: informed, not confirmed). Attributed to an authority /
    record -> none. The sentence is named, never rewritten; a surveyor's own section is not checked."""
    out = []
    for sec in sections or []:
        key = sec.get('key')
        if key not in _SECTION_TEXT_KEYS + ('purview',) or key in set(protected_sections or ()):
            continue
        subs = [sec] if key != 'purview' else [s for s in sec.get('subsections') or []
                                               if str(s.get('title') or '').upper().startswith('CAUSE')]
        for part in subs:
            if key == 'purview' and 'fire_pp_cause' in set(protected_sections or ()):
                continue
            for s in _section_sentences(part):
                m = _CONFIRM_RE.search(s)
                if not m or _NEGATED_RE.search(s[:m.start()]):
                    continue
                head = s[:m.start()]
                if _PERSON_ATTR_RE.search(head):
                    sev, why = 'minor', 'a person\'s account is stated with a verification word (informed / reported, not confirmed)'
                elif _RECORD_ATTR_RE.search(s):
                    continue
                else:
                    sev, why = 'major', 'a fact is stated as confirmed / established with no record or survey finding named'
                f = diagnostic('ROLE_WORD_MISMATCH', 'purview' if key == 'purview' else key, why, (), sev)
                f.update(text=s[:600], values=[m.group(0)],
                         action='Reword to the evidence role (observed by us / informed by the insured / reported / '
                                'recorded by an authority / subject to verification), or record the basis.')
                out.append(f)
    return out


def reliability_findings(sections, raw, protected_sections=()):
    """FIRE-1 release-review items from the derived fact view: a primary fact MISSING, a case-record
    value displayed over a documentary reading that differs (and no reconciliation note names it),
    a purview subject whose input is missing, an item recorded in different units, and wording whose
    evidence role is wrong. Existing gates are not duplicated (a conflict already in _fact_conflicts
    is gated there; a red manual slot is its own placeholder item)."""
    from backend.rag.fire_ila_fields import FIRE1_PURVIEW_INPUTS, FIRE1_ALTERNATES
    view = obj(raw.get(VIEW_KEY), {})
    if not (isinstance(view, dict) and view.get('version') == VIEW_VERSION):
        view = canonical_view(raw, {})
    facts = view.get('facts') or {}
    protected = set(protected_sections or ())
    out = []
    for key, e in facts.items():
        if e.get('verification') == 'MISSING' and e.get('primary_severity') and                 all(_missing(raw.get(a)) for a in FIRE1_ALTERNATES.get(key, ())):
            out.append(diagnostic('FACT_MISSING_PRIMARY', e.get('group') or 'claim_details',
                                  'No admissible value for %s; nothing is supplied in its place.' % key,
                                  (), e['primary_severity']))
            out[-1].update(values=[key], text='')
        if e.get('display_basis') == 'API_DISPLAYED' and e.get('alternatives') and not e.get('conflict_notes'):
            alt = e['alternatives'][0]
            out.append(diagnostic('API_DOCUMENT_CONFLICT', e.get('group') or 'claim_details',
                                  'The case record value of %s is displayed (API display precedence); a documentary '
                                  'reading differs. The displayed value is not thereby verified.' % key,
                                  [{'label': alt.get('source'), 'value': alt.get('value')}], 'major'))
            out[-1].update(values=['%s (case record, displayed)' % e.get('value'),
                                   '%s (%s)' % (alt.get('value'), alt.get('source'))], text='')
    for subject, inputs in FIRE1_PURVIEW_INPUTS.items():
        if subject in protected or 'purview' in protected:
            continue
        def gone(k):
            v = raw.get(k)
            return not obj(v, None) if k in _JSON_KEYS else _missing(v)
        absent = [k for group in inputs if all(gone(k) for k in group) for k in group]
        if absent:
            out.append(diagnostic('PURVIEW_INPUT_NOT_ADMISSIBLE', 'purview',
                                  'Policy Purview %s rests on missing input (%s); its wording is not a finding on it.'
                                  % (subject.replace('fire_pp_', ''), ', '.join(absent)), (), 'major'))
            out[-1].update(values=absent, text='')
    for a in view.get('unit_ambiguities') or []:
        out.append(diagnostic('UNIT_AMBIGUOUS', 'claim_details',
                              'The documents record %s in different units; no single quantity is admissible.' % a['item'],
                              [{'document': r['document'], 'label': '%s %s' % (r['quantity'], r['unit'])} for r in a['readings']],
                              'major'))
        out[-1].update(values=['%s: %s (%s)' % (a['item'], r['quantity'] or '-', r['document']) for r in a['readings']], text='')
    out.extend(role_word_findings(sections, protected))
    for f in out:
        f.setdefault('scope', re.sub(r'[^a-z0-9]+', '', ' '.join(map(str, f.get('values') or [])).lower())[:64])
    return out


# ── FIRE-1: per-section narrative STATE (metadata for FIRE-3; nothing in FIRE-1 reuses it) ──
SECTION_STATE_VERSION = 'fire1-state-1'
_SECTION_KEY = {'preamble': 'fire_preamble', 'about': 'about_the_insured', 'construction': 'fire_construction',
                'circumstances': 'fire_circumstances', 'eyewitness': 'fire_eyewitness',
                'newspaper_police': 'fire_newspaper_police_report', 'nature': 'fire_nature_extent',
                'observations': 'fire_observations', 'insured_claim': 'fire_insured_claim',
                'provision': 'fire_provision_text', 'status': 'fire_status'}
_MODEL_KEYS = {'about_the_insured', 'fire_construction', 'fire_circumstances', 'fire_eyewitness',
               'fire_newspaper_police_report', 'fire_nature_extent', 'fire_observations', 'fire_pp_cause'}
_FINDING_SECTION = {'newspaper / police': 'newspaper_police', 'newspaper_police': 'newspaper_police',
                    'construction': 'construction', 'circumstances': 'circumstances', 'nature': 'nature',
                    'observations': 'observations', 'about': 'about', 'about the insured': 'about',
                    'preamble': 'preamble', 'purview': 'purview', 'cause': 'purview', 'insured_claim': 'insured_claim',
                    'provision': 'provision', 'status': 'status', 'statement': 'eyewitness'}


def _sha(v):
    import hashlib
    return hashlib.sha256(json.dumps(v, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8')).hexdigest()


# a row / table fact is fingerprinted by its normalised CONTENT (never the '' a JSON key shows in the
# canonical view): the fields a section reads from each row, blank cells / placeholders left out
_ROW_FIELDS = ('item', 'quantity', 'unit', 'specification', 'condition', 'condition_as_recorded', 'condition_basis',
               'damage_status', 'verification_status', 'source_document', 'status', 'group', 'location')
_PLACEHOLDER_RE = re.compile(r'^\s*(?:[-—–]+|n/?a|nil|none|null|to be filled by user|not stated.*)\s*$', re.I)


def _dep_norm(v):
    if isinstance(v, dict):
        return {k: _dep_norm(x) for k, x in sorted(v.items()) if not str(k).startswith('_') and _dep_norm(x) not in ('', [], {})}
    if isinstance(v, list):
        return [x for x in (_dep_norm(y) for y in v) if x not in ('', [], {})]
    s = re.sub(r'\s+', ' ', text(v)).strip()
    return '' if _PLACEHOLDER_RE.match(s) else s.casefold()


def _dep_content(key, raw):
    """The normalised content of a fact a section depends on (a list / table: every row's relevant
    cells; a scalar: its text) -- what a change of the evidence changes."""
    v = raw.get(key)
    if isinstance(v, (list, dict)) or key in _JSON_KEYS or (isinstance(v, str) and v.strip()[:1] in ('[', '{')):
        o = v if isinstance(v, (list, dict)) else (obj(v, []) or obj(v, {}) or None)
        if isinstance(o, list):
            return [_dep_norm({f: r.get(f) for f in _ROW_FIELDS}) if isinstance(r, dict) else _dep_norm(r) for r in o]
        if o is not None:
            return _dep_norm(o)
    return _dep_norm(v)


def _deterministic_section(key, raw):
    """A section whose stored text the code wrote with no provider call (Incident Reporting from
    the located records: fire_sections.located_records)."""
    if key != 'fire_newspaper_police_report':
        return False
    rec = obj(raw.get('fire_newspaper_police_facts'), {})
    rows = [r for r in (rec.get('records') if isinstance(rec, dict) else []) or [] if isinstance(r, dict)]
    return bool(rows) and all(r.get('method') == 'deterministic_located_record' for r in rows)


def section_state(sections, raw, prov, findings=None):
    """{version, source_revision, narrative_asset, sections: {name: {text_sha, origin, deps_fp,
    open_review_ids}}} -- metadata only. `deps_fp` hashes the canonical value, verification and conflict
    state of every fact the section reads (FIRE1_FACTS), so a later reader can see that a section's
    evidence moved. Pure: recomputed from a composition / a saved report, never stored as truth."""
    from backend.rag.fire_ila_fields import FIRE1_FACTS
    from backend.rag.evidence_reconcile import finding_id, review_revision
    raw, prov = raw or {}, prov or {}
    view = canonical_view(raw, prov)['facts']
    deps = {}
    for key, _g, _r, _s, readers in FIRE1_FACTS:
        for r in readers:
            deps.setdefault(r, []).append(key)
    rev = review_revision(raw)
    by_sec = {}
    for f in findings if findings is not None else obj(raw.get('_narrative_consistency'), []):
        if isinstance(f, dict) and f.get('code'):
            sec = _FINDING_SECTION.get(str(f.get('section') or '').lower(), str(f.get('section') or '').lower())
            by_sec.setdefault(sec, []).append(finding_id(f, rev))
    out = {}

    def one(name, key, txt):
        src = str(((prov.get(key) or {}) if key else {}).get('source') or '')
        origin = ('surveyor' if src in MANUAL else
                  'deterministic' if (src.startswith('deterministic') or _deterministic_section(key, raw)) else
                  'model' if key in _MODEL_KEYS else 'deterministic')
        dk = list(dict.fromkeys(deps.get(name, []) + deps.get(key or '', [])))
        out[name] = {'field': key, 'text_sha': _sha(txt), 'origin': origin,
                     'deps': dk, 'deps_fp': _sha({k: (_dep_content(k, raw), view.get(k, {}).get('verification'),
                                                      view.get(k, {}).get('conflict')) for k in dk}),
                     'open_review_ids': sorted(set(by_sec.get(name, [])))}
    purview_keys = ('fire_pp_cause', 'fire_pp_validity', 'fire_pp_place', 'fire_pp_property', 'fire_pp_occupancy',
                    'fire_pp_interest')
    for sec in sections or []:
        name = sec.get('key')
        if name == 'purview':
            for key, sub in zip(purview_keys, sec.get('subsections') or []):
                one(key, key, list(sub.get('paras') or []))
            continue
        if name in _SECTION_KEY:
            one(name, _SECTION_KEY[name], list(sec.get('paras') or []) + list(sec.get('items') or [])
                + [b.get('quote') for b in sec.get('blocks') or [] if isinstance(b, dict)])
    return {'version': SECTION_STATE_VERSION, 'derived': True,
            'source_revision': text(raw.get('source_revision')), 'narrative_asset': text(raw.get('narrative_asset')),
            'sections': out}


def section_state_of(report):
    """section_state over a SAVED generated report (its own raw fields, provenance and composed model)."""
    report = report or {}
    model = report.get('fire_ila') or {}
    raw = dict(report.get('raw_fields') or {})
    vals = model.get('values') or {}
    if vals.get('_narrative_consistency'):
        raw['_narrative_consistency'] = vals['_narrative_consistency']
    return section_state(model.get('sections') or [], raw, report.get('field_provenance') or {})
