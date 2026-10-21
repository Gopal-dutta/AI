"""Loss-independent inventory of located excess wording.

Source spans are retained even when the semantic reader omits a clause. Parsing
is deliberately conservative: unknown terms/currencies and conditions remain
verbatim; finding a deductible never establishes its applicability to a claim.
"""
import hashlib
import re
from html.parser import HTMLParser

class _TableText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
    def handle_starttag(self, tag, attrs):
        if tag in ('tr', 'p', 'div', 'br'):
            self.parts.append('\n')
    def handle_endtag(self, tag):
        if tag in ('td', 'th'):
            self.parts.append(' | ')
        if tag in ('tr', 'p', 'div', 'table'):
            self.parts.append('\n')
    def handle_data(self, text):
        self.parts.append(text)

VERSION = 'excess-source-1'
_LABEL = re.compile(r'\b(?:excess(?:es)?|deductibles?)\b', re.I)
_NUMBER = r'\d[\d,]*(?:\.\d+)?'
_MONEY = re.compile(r'(?<!\w)(?:[A-Z]{3}|(?i:Rs\.?)|₹|€|£|\$)\s*'+_NUMBER+r'\b')
_PERIL = re.compile(r'\b(?:non[- ]AOG|AOG|laden reefer|third[- ]party|liability|machinery breakdown|theft|transit|marine|testing|storage|erection|maintenance|BI|business interruption|general)\b', re.I)

def extract_candidates(source_file, pages):
    rows = []
    section = ''
    interest = ''
    in_excess = False
    headers = []
    for pg in pages:
        page = pg.get('page', pg.get('page_no', pg.get('page_number')))
        source_text = str(pg.get('text') or '')
        if re.search(r'<(?:table|tr|td|th)\b', source_text, re.I):
            parser = _TableText()
            parser.feed(source_text)
            source_text = ''.join(parser.parts)
        lines = source_text.splitlines()
        i = 0
        while i < len(lines):
            start = i
            line = lines[i].strip()
            i += 1
            if not line:
                continue
            if re.match(r'^(?:policy\s*(?:no\.?|number|period|type)|insured|insurer)\s*[:#]', line, re.I):
                continue
            if re.match(r'^(?:\d+[.)]\s*)?(?:premium|sum insured|conditions|warranties|exclusions|coverage)\b', line, re.I) and not _LABEL.search(line):
                in_excess = False
                headers = []
                continue
            if re.match(r'^(?:section|part)\s+[\wIVX]+\b', line, re.I):
                section = line
                interest = ''
                in_excess = bool(_LABEL.search(line))
                if not re.search(_NUMBER+r'\s*%|'+_MONEY.pattern, line):
                    continue
            if re.match(r'^(?:interest|item)\s*[:\-]', line, re.I):
                interest = line.split(':', 1)[-1].strip()
                if not _LABEL.search(line):
                    continue
            labelled = bool(_LABEL.search(line))
            if '|' in line and re.search(r'percentage|minimum|maximum|fixed|excess|deductible', line, re.I) and not re.search(r'\d', line):
                headers = [x.strip().casefold() for x in line.strip('|').split('|')]
                in_excess = in_excess or any(_LABEL.search(x) for x in headers)
                continue
            if labelled and not re.search(r'\d', line) and not re.search(r':\s*\S|\bnil\b|\bwaived\b|\bnone\b|as per', line, re.I):
                in_excess = True
                continue
            if not labelled and not (in_excess and re.search(r'\d|\bnil\b|\bnone\b', line, re.I)):
                if re.match(r'^(?:premium|sum insured|conditions|warranties|exclusions|coverage)\b', line, re.I):
                    in_excess = False
                    headers = []
                continue
            # Wrapped percentage/minimum clauses are a single source span.
            while i < len(lines) and re.match(r'^\s*(?:subject to|minimum|min\.?\s|maximum|max\.?\s|whichever|of (?:claim|loss)|per (?:claim|loss|event))\b', lines[i], re.I):
                line += '\n'+lines[i].strip()
                i += 1
            pct = re.search(r'('+_NUMBER+r')\s*(?:%|per\s+cent|percent)', line, re.I)
            money = list(_MONEY.finditer(line))
            minimum = maximum = fixed = None
            for m in money:
                prefix = line[:m.start()]
                if re.search(r'(?:minimum|min\.?)\s*(?:of\s*)?$', prefix, re.I):
                    minimum = m.group()
                elif re.search(r'(?:maximum|max\.?)\s*(?:of\s*)?$', prefix, re.I):
                    maximum = m.group()
            if pct and len(money) == 1 and re.search(r'whichever (?:is )?(?:higher|greater)', line, re.I):
                minimum = money[0].group()
            if not pct and len(money) == 1 and not minimum and not maximum:
                fixed = money[0].group()
            if minimum is None:
                match = re.search(r'\b(?:minimum|min\.?)\s*(?:of\s*)?('+_NUMBER+r')', line, re.I)
                minimum = match.group(1) if match else None
            if maximum is None:
                match = re.search(r'\b(?:maximum|max\.?)\s*(?:of\s*)?('+_NUMBER+r')', line, re.I)
                maximum = match.group(1) if match else None
            if not pct and fixed is None and minimum is None and maximum is None:
                match = re.search(r'(?:excess|deductible)\s*:\s*('+_NUMBER+r'|nil|waived|none)\b', line, re.I)
                fixed = match.group(1) if match and not re.search(r'\b(?:hours?|days?|weeks?|months?)\b', line[match.end():], re.I) else None
            if headers and '|' in line:
                cells = [x.strip() for x in line.strip('|').split('|')]
                for h, cell in zip(headers, cells):
                    if 'minimum' in h:
                        minimum = cell or None
                    if 'maximum' in h:
                        maximum = cell or None
                    if 'fixed' in h or h in ('amount', 'excess', 'deductible'):
                        fixed = cell if not re.search(r'%|minimum|maximum', cell, re.I) else None
                columns = dict(zip(headers, cells))
            else:
                columns = {}
            peril = _PERIL.search(line)
            identity = '\0'.join(map(str, (source_file, page, section, start, line)))
            rows.append(dict(candidate_id=hashlib.sha256(identity.encode()).hexdigest()[:24],
                source_file=source_file, page=page, policy_section=columns.get('section') or section,
                interest=columns.get('interest') or columns.get('item') or interest or None,
                peril=columns.get('peril') or (peril.group() if peril else None),
                percentage=pct.group(1) if pct else None, minimum=minimum,
                maximum=maximum, fixed_amount=fixed, condition=line,
                applicability_state='REQUIRES_CONFIRMATION', source_line=start+1))
    return rows

def render_candidates(rows):
    return '\n'.join('%s | %s | %s | %s | %s (p%s) | %s' % (
        r.get('policy_section') or 'Section unconfirmed', r.get('interest') or 'Interest unconfirmed',
        r.get('peril') or 'Peril unconfirmed', r.get('condition') or '',
        r.get('source_file') or 'Source unconfirmed', r.get('page') or '?',
        r.get('applicability_state') or 'REQUIRES_CONFIRMATION') for r in rows)

def project_repo(repo, fields, prov):
    """Separate the full source inventory from the selected claim deductible."""
    import json
    rows = []
    seen = set()
    for doc in (repo.get('documents') or {}).values():
        model = (doc.get('policy_read') or {}).get('policy') or {}
        structure = (doc.get('fields') or {}).get('policy_structure') or {}
        for row in model.get('policy_excess_candidates', []) or structure.get('policy_excess_candidates', []):
            if row['candidate_id'] not in seen:
                rows.append(row)
                seen.add(row['candidate_id'])
    if rows:
        fields['policy_excess_candidates'] = json.dumps(rows, ensure_ascii=False)
        fields['policy_excess_inventory'] = render_candidates(rows)
        fields['applicable_excess'] = 'REQUIRES_CONFIRMATION'
        for key in ('policy_excess_candidates', 'policy_excess_inventory', 'applicable_excess'):
            prov[key] = {'source': 'policy:source_inventory', 'status': 'REQUIRES_CONFIRMATION'}
    return rows
