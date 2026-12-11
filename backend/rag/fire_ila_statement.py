"""Source-faithful Fire ILA statement presentation. Pure: no OCR, AI or writes.

Original records remain immutable. A presentation is not a new transcription,
translation or approval. Page order is inferred only from unique printed labels
or an unambiguous clause-continuation chain; unresolved order stays reviewable.
"""
from __future__ import annotations
import copy
import hashlib
import re

TYPES = (
    ('Self Declaration', r'self[ -]?declaration|स्व[ -]?घोषणा'),
    ("Security Guard's Statement", r'(?:statement\s+of\s+(?:the\s+)?security\s+guard|security\s+guard.s\s+statement)'),
    ('Witness Interview', r'witness\s+interview|interview\s+(?:of|with)\s+(?:the\s+)?witness'),
    ('Eyewitness Statement', r'eye[ -]?witness\s+(?:statement|account)|statement\s+of\s+(?:an?\s+)?eyewitness'),
    ("Insured's Statement", r'insured.s\s+statement|statement\s+of\s+(?:the\s+)?insured|बीमित.*बयान'),
)

# FIRE-1 real-document correction: a statement page that is an AUTHORITY-related record keeps
# that identity (incident_taxonomy, multilingual structure / authority markers): a declaration
# recorded before the police, an application addressed to the police (or to an authority the
# copy does not name legibly). It stays the declarant's / applicant's account -- never a police
# observation, never an FIR.
_AUTHORITY_TITLES = {'STATEMENT_BEFORE_POLICE': 'Declaration recorded before Police',
                     'APPLICATION_TO_POLICE': 'Application to Police',
                     'APPLICATION_TO_AUTHORITY': 'Application (addressee to be confirmed)'}

_AUTHORITY_INTRO = {'Declaration recorded before Police': 'Declaration of %s recorded before Police.',
                    'Application to Police': 'Application of %s to Police.'}

def classify(text, role='', english=''):
    head = str(text or '')[:1800]
    try:
        from backend.rag.incident_taxonomy import classify_record
        kind = classify_record(text, english)['kind']
        if kind in _AUTHORITY_TITLES:
            return _AUTHORITY_TITLES[kind]
    except Exception:
        pass
    for label, pattern in TYPES:
        if re.search(pattern, head, re.I):
            return label
    if re.search(r'\bsecurity\s+guard\b', str(role), re.I):
        return "Security Guard's Statement"
    return 'Written Statement'

def ordered_pages(pages):
    """Return physical page identities in logical order, plus explicit basis."""
    pages = list(pages)
    physical = [p for p, _ in pages]
    if len(pages) < 2:
        return physical, 'single_page'
    labels = {}
    for p, text in pages:
        match = re.search(r'(?:page|पृष्ठ)\s*(\d+)\s*(?:of|/|में से)?\s*\d*', str(text), re.I)
        if match:
            labels[p] = int(match[1])
    if len(labels) == len(pages) and len(set(labels.values())) == len(pages):
        nums = sorted(labels.values())
        if nums == list(range(nums[0], nums[0] + len(nums))):
            return sorted(physical, key=labels.get), 'printed_page_numbers'
    numbers = {p: [int(n) for n in re.findall(r'(?m)^\s*(\d{1,2})[.)]\s+', str(t))]
               for p, t in pages}
    intros = [p for p, t in pages if not numbers[p] and re.search(
        r'(?:declare|declaration|घोषणा|घटना का विवरण)', str(t), re.I)]
    if len(intros) == 1:
        remaining = set(physical) - {intros[0]}
        chain = [intros[0]]
        needed = 1
        while remaining:
            matches = [p for p in remaining if numbers[p] and numbers[p][0] == needed]
            if len(matches) != 1:
                break
            p = matches[0];chain.append(p);remaining.remove(p)
            needed = numbers[p][-1] + 1
        if not remaining:
            return chain, 'unique_clause_continuation'
    return physical, 'physical_order_requires_review'

def _pipe_cells(line):
    """Remove only outside delimiters; interior empty cells are evidence."""
    line = line.strip()
    if line.startswith('|'):
        line = line[1:]
    if line.endswith('|') and not line.endswith(r'\|'):
        line = line[:-1]
    return [re.sub(r'<br\s*/?>', '\n', c.strip(), flags=re.I).replace(r'\|', '|')
            for c in re.split(r'(?<!\\)\|', line)]


def _table_rows(block):
    """Read explicit pipe rows, including the legacy flattened row delimiters.

    No rowspan/colspan or broken OCR cell boundary is guessed. A caller retains
    the whole source block for review when its structure is not recoverable.
    """
    separator = lambda row: bool(row) and all(re.fullmatch(r':?-{3,}:?', c) for c in row)
    lines = block.splitlines()
    if len(lines) == 1:
        cells = _pipe_cells(block)
        indices = [i for i, c in enumerate(cells) if re.fullmatch(r':?-{3,}:?', c)]
        if not indices:
            return None
        start = indices[0]
        end = start
        while end < len(cells) and re.fullmatch(r':?-{3,}:?', cells[end]):
            end += 1
        width = end - start
        # Flattened markdown retains a closing pipe, whitespace, opening pipe
        # between rows. That boundary is one empty token, not a data cell.
        if start != width + 1 or cells[start - 1] != '':
            return None
        headers, tail, rows = cells[:width], cells[end:], []
        while tail:
            if tail[0] != '' or len(tail) < width + 1:
                return None
            rows.append(tail[1:width + 1])
            tail = tail[width + 1:]
    else:
        if any('|' not in line for line in lines):
            return None
        headers, rule = _pipe_cells(lines[0]), _pipe_cells(lines[1])
        width = len(headers)
        if len(rule) != width or not separator(rule):
            return None
        rows = [_pipe_cells(line) for line in lines[2:]]
    if not headers or not all(headers) or not rows or any(len(row) != len(headers) for row in rows):
        return None
    data, index = [], 0
    while index < len(rows):
        # Repeated page headings are furniture, never a property row. Preserve
        # their occurrence in the original block/segments retained by compose.
        if rows[index] == headers and index + 1 < len(rows) and separator(rows[index + 1]):
            index += 2
            continue
        if separator(rows[index]):
            return None
        data.append(rows[index])
        index += 1
    return (headers, data) if data else None


def _ordered_statement_text(text):
    """Use the registered paragraph layout without losing table cell identity."""
    result, tables, uncertain = [], [], False
    for paragraph in re.split(r'\n\s*\n', str(text or '')):
        if '|' not in paragraph and not re.search(r'<table\b', paragraph, re.I):
            result.append(paragraph.rstrip())
            continue
        parsed = None if re.search(r'<table\b|\b(?:rowspan|colspan)\s*=', paragraph, re.I) else _table_rows(paragraph)
        if parsed is None:
            result.append(paragraph)
            uncertain = True
            continue
        headers, rows = parsed
        tables.append(dict(headers=headers, rows=rows, original=paragraph))
        result.extend('; '.join('%s: %s' % (h, v) for h, v in zip(headers, row)) for row in rows)
    return result, tables, uncertain


def ordered_text(text):
    """Compatibility entry point: ordered paragraphs, with empty cells intact."""
    return _ordered_statement_text(text)[0]


def administrative_text(value):
    """Recover row breaks in a flattened translated table without adding values.

    Only an explicit table header plus multiple known labels activates this;
    testimony mentioning a policy or bank is left untouched.
    """
    if not re.match(r'^Description\s+Information\b',value,re.I):return value
    labels=(r'Name of the insured|Address / risk location|Business|Customer ID|Name of policy|Policy number|'
        r'Insurance period|Sum insured \([^)]*\)|Financial institution \([^)]*\)|Date of accident|Cause of accident|Mobile number')
    matches=list(re.finditer(r'\b(?:'+labels+r')(?=\s|$)',value,re.I))
    if len(matches)<3:return value
    lines=[value[:matches[0].start()].strip()]
    for index,match in enumerate(matches):
        end=matches[index+1].start() if index+1<len(matches) else len(value)
        lines.append(value[match.start():match.end()]+': '+value[match.end():end].strip())
    return '\n\n'.join(lines)

def compose(view):
    """One classified presentation; existing human edits are never rearranged."""
    rec = copy.deepcopy(view.get('record') or {})
    segments = rec.get('segments') or []
    # Earlier single-record transcriptions have no page-aligned segments. Their
    # registered AKG quotation layout remains valid for translations as well;
    # delimiters identify reproduced text, never source verification.
    legacy_layout = not segments or all(g.get('page') is None for g in segments)
    source = '\n\n'.join(str(g.get('original') or '') for g in segments) or str(rec.get('transcription_original') or '')
    title = classify(source, rec.get('speaker_role'), str(rec.get('translation_english') or ''))
    english = str(rec.get('source_language') or '').lower().startswith('english')
    pages = {}
    for g in segments:
        pages.setdefault(g.get('page'), []).append(str(g.get('original') or ''))
    order, basis = ordered_pages([(p, '\n'.join(parts)) for p, parts in pages.items()])
    issues = []
    source_reviews=[r for r in view.get('source_reviews') or []
        if r.get('document')==rec.get('source_document')]
    if basis == 'physical_order_requires_review':
        issues.append('STATEMENT_LOGICAL_ORDER_REVIEW')
    if view.get('approval') and order != list(pages):
        issues.append('STATEMENT_APPROVED_ORDER_REVIEW')
    approved = view.get('verification') in ('HUMAN_APPROVED', 'AUTO_VERIFIED')
    # Verified original-language English has exact wording. Existing translations
    # remain translations even when approved, never a verbatim English original.
    representation = ('Verbatim original' if english and approved else
                      'Unverified transcription' if english else
                      'English translation' if approved else 'Unverified English translation')
    if view.get('edited') or view.get('approval') or english:
        content = str(view.get('text') or '')
        logical = segments
    elif segments:
        rank = {p: i for i, p in enumerate(order)}
        logical = sorted(enumerate(segments), key=lambda pair: (rank.get(pair[1].get('page'),len(rank)), pair[0]))
        logical = [g for _, g in logical]
        pieces = []
        first_heading = None
        for g in logical:
            kind = g.get('kind')
            value = str(g.get('original' if english else 'english') or '')
            if not value.strip():
                if str(g.get('original') or '').strip() and kind not in ('signature','letterhead'):
                    issues.append('STATEMENT_TRANSLATION_SEGMENT_MISSING')
                continue
            # Signature glyphs are retained in the original/metadata record;
            # not guessed as a person's spoken declaration.
            if kind in ('signature', 'letterhead') and not english:
                # A segment can mix a signature with printed policy/contact/date
                # particulars. Do not drop those material fields with the glyphs.
                if kind != 'signature' or not re.search(
                        r'\b(?:policy\s+(?:number|no\.?|period)|mobile|customer\s+id|bank\s+account)\b|\b(?:name|designation|date|place)\s*:',value,re.I):
                    continue
                issues.append('STATEMENT_SIGNATURE_CONTENT_REVIEW')
                value=re.sub(r'(?im)^(Signature\s*:\s*)\[unclear:[^\]]+\][ \t]*$',
                    r'\1[unclear: handwritten signature]',value)
            for review in source_reviews:
                # Independent visual readings mark a precisely bound cached span
                # for review. They never silently replace source/translation text.
                if (review.get('status')=='STATEMENT_TEXT_MISMATCH_UNCONFIRMED'
                        and str(review.get('page'))==str(g.get('page'))
                        and review.get('segment_kind')==kind
                        and review.get('segment_original_sha256')==hashlib.sha256(str(g.get('original') or '').encode()).hexdigest()):
                    span=str(review.get('translated_span') or '')
                    if span and value.count(span)==1:
                        value=value.replace(span,'[unclear: '+span+'; source transcription requires verification]')
                        issues.append('STATEMENT_SOURCE_SPAN_REVIEW')
            amount_reviews=[r for r in source_reviews if str(r.get('page'))==str(g.get('page'))
                and re.search(r'AMOUNT.*(?:MISMATCH|UNCONFIRMED)|(?:MISMATCH|UNCONFIRMED).*AMOUNT',str(r.get('status') or ''),re.I)]
            if amount_reviews:
                value=re.sub(r'(?:INR|Rs\.?|₹|USD|GBP|EUR)\s*\d[\d,]*(?:\.\d+)?(?:/-)?',
                    lambda m:'[unclear: '+m[0]+'; source amount requires confirmation]',value)
                issues.append('STATEMENT_AMOUNT_SOURCE_REVIEW')
            if not english:
                value=re.sub(r'\b([A-Z][A-Z.]+(?:\s+[A-Z][A-Z.]+){0,4})\s+\(\1\)',r'\1',value)
                value=re.sub(r'\b([A-Za-z][A-Za-z .-]{1,60})\s+\(\1\)',r'\1',value,flags=re.I)
                value=administrative_text(value)
            if kind == 'heading' and not english:
                if first_heading is None:
                    first_heading = value
                elif value == first_heading:
                    continue  # repeated page furniture, not repeated testimony
                value=re.sub(r'^(.+?)\s*\(\1\)\s*$',r'\1',value,flags=re.I)
            pieces.append(value)
        content = '\n\n'.join(pieces)
    else:
        logical = []
        content = str(view.get('text') or '')
        issues.append('STATEMENT_SOURCE_SEGMENTS_UNAVAILABLE')
    if not approved:
        issues.append('STATEMENT_SOURCE_VERIFICATION_REQUIRED')
    if view.get('markers') or rec.get('unreadable_spans'):
        issues.append('STATEMENT_UNCERTAINTY_RETAINED')
    from backend.rag.statement_fidelity import maker_name_latin
    # ONE maker identity for heading and body (statement_fidelity.maker_name_latin /
    # maker_description): a source-script or unestablished reading never heads the block
    name = str(maker_name_latin(rec) or view.get('maker_description') or '').strip()
    if name and re.search('[^' + chr(0x20) + '-' + chr(0x7e) + chr(0x2018) + chr(0x2019) + chr(0x201c) + chr(0x201d) + ']', name):
        name = ''
    # A name appears once; no survey attendance or recording event is inferred.
    if title in _AUTHORITY_INTRO and name:
        intro = _AUTHORITY_INTRO[title] % name
    elif title in _AUTHORITY_TITLES.values():
        intro = title + '.'
    else:
        intro = '%s%s%s.' % (title, ' of ' if name else '', name)
    paragraphs, tables, uncertain_table = _ordered_statement_text(
        content if english else re.sub(r'\n(?=\s*\d+[.)]\s)', '\n\n', content))
    if legacy_layout and english and not tables and not uncertain_table:
        paragraphs = [line.strip() for line in content.splitlines() if line.strip()]
    if view.get('edited') and not tables and not uncertain_table:
        # A manual prose value carries intentional line/blank-line layout.
        # Existing renderers preserve its newlines as explicit Word/PDF breaks.
        paragraphs = [content] if content else []
    table_adapted=bool(english and tables)
    if table_adapted:
        representation='Original-language transcription with table layout converted to ordered text'
    if uncertain_table:
        issues.append('STATEMENT_TABLE_PRESENTATION_REVIEW')
    note=[] if english and approved else [('English translation.' if approved else
        'English translation — pending verification.' if not english else 'Transcription — pending verification.')]
    return dict(title=title, intro=[intro], note=note,
        quote=paragraphs, quote_markers=bool(paragraphs and (legacy_layout or english and approved) and not table_adapted), representation=representation,
        legacy_layout=legacy_layout,
        logical_page_order=order, physical_pages=list(pages), page_order_basis=basis,
        issues=list(dict.fromkeys(issues)), source_text=source, rendered_text=content,
        original_text=str(rec.get('transcription_original') or ''), original_segments=segments,
        tables=[dict(t, source_document=rec.get('source_document'), source_pages=rec.get('source_pages')) for t in tables])

def native_record(source, document, page_kinds):
    """Exact English path only for accepted native pages, never scanned OCR."""
    pages = source.get('pages') or []
    if not pages or any(page_kinds.get(str(p)) not in ('digital','native_pdf') for p, _ in pages):
        return None
    if source.get('page_count') and source['page_count']!=len(pages):
        return None
    original='\n\n'.join(t for _,t in pages)
    if re.search(r'[\u0900-\u097f]',original) or not re.search(r'\b(?:I|we|my|our)\b',original,re.I):
        return None
    if classify(original)=='Written Statement' and not re.search(r'\b(?:statement|declaration)\b',original,re.I):
        return None
    import hashlib
    from backend.rag.statement_fidelity import CONTRACT, COMPLETE
    return dict(contract=CONTRACT,source_document=document,source_pages=','.join(str(p) for p,_ in pages),
        pages=[p for p,_ in pages],page_count=len(pages),page_text_origin='accepted_native_text',
        source_language='English',speaker_name='',speaker_role='',
        statement_id=hashlib.sha256((document+original).encode()).hexdigest()[:12],
        transcription_original=original,translation_english=original,
        segments=[dict(page=p,kind='body',original=t,english=t,unclear=[]) for p,t in pages],
        completeness=COMPLETE,missing_pages=[],unreadable_spans=[],
        provenance={'method':'exact accepted native English source; no translation or paraphrase'})
