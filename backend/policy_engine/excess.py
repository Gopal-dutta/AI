"""Loss-independent inventory of the excess / deductible clauses a contract prints.

Deterministic, offline, no provider call. Every clause is located in the
document's own page text, whatever a semantic reader returned, so a clause a
model omitted still survives. The scope is CONSERVATIVE -- text is a candidate
only when it is
  * INLINE: it carries the excess / deductible label AND a value that follows
    the label ('Excess: 5% of claim subject to minimum INR 10,000',
    'Deductible: Nil', 'Excess shall be 2% of Sum Insured ...');
  * a BLOCK ITEM: a list item or 'label: value' line carrying a value, inside a
    block an excess HEADING opened ('Excesses', '--- Excess under Sec I ---',
    'Compulsory Excess: the following first amounts ...'). The block closes at
    the first unit that is not such an item (a heading, a sentence, a limit,
    page furniture), at the end of a table that held items, and at a page
    break unless the next page opens with an item;
  * a TABLE CELL of a table whose header names an excess / deductible /
    percentage / minimum / maximum column (values read from those cells only),
    or -- under an excess heading -- of a table whose header cells name the
    claim categories (each value cell is that category's excess);
  * a SCHEDULE ENTRY of a flattened text layer: under an excess context, each
    value expression ('1% of claim amount ... subject to a minimum of Rs.10000
    and a maximum of Rs.500,000') with the descriptor printed before it.
A value is a percentage, a currency-marked amount (policy_engine.numbers: an ISO
code only in capitals and only a real code), a grouped figure, a multiple ('5
times AOG excess'), a time excess ('72 hours'), or -- right after the label --
nil / waived / none / not applicable / as-per wording. 'in excess of' and
'excess of loss' are never an excess clause; a label that is one column header
of a flattened table ('Limit of Indemnity Excess 1 Up to 10% of SI') is never
read as the clause. A declared zero in an excess COLUMN (an add-on with no
excess) is not a provision.

Page text comes in three shapes, all read: one line per printed line (native
PDF, OCR); a text-layer page flattened onto one very long line followed by its
tables as [TABLE] blocks whose cells wrap across physical lines (rebuilt into
logical rows; the table text is taken out of the flattened copy so a clause is
read once); OCR markup tables (HTML / markdown).

Values are kept AS PRINTED (percentage, minimum, maximum, fixed amount; the
rupee font glyph '`' reads as '₹'); nothing is converted or computed, and
finding a clause never establishes its applicability to a claim: every
candidate is REQUIRES_CONFIRMATION here.
"""
import hashlib
import re
from html.parser import HTMLParser

from backend.policy_engine import numbers as N

VERSION = 'excess-source-2'
REQUIRES_CONFIRMATION = 'REQUIRES_CONFIRMATION'
FLAT_LINE_CHARS = 300                   # a longer line is a flattened text layer / paragraph


class _TableText(HTMLParser):
    """An OCR markup table as one pipe-separated line per row."""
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


_LABEL = re.compile(r'\b(?:excess(?:es)?|deductibles?)\b', re.I)
_NOT_EXCESS = re.compile(r'\bin\s+excess\s+of\b|\bexcess\s+of\s+loss\b|\bexcess\s+(?:liability|layer)\b|'
                         r'\b(?:shall\s+)?be\s+excess\s+of\b', re.I)
_DECOR = re.compile(r'^[\s\-–—=*#•·>_~|]+|[\s\-–—=*#_~:|]+$')
_SEC_ID = r'(?:sections?|sec\.?|part)\s+(?:[IVXLC]{1,6}|\d{1,2}[A-Z]?)(?![\w])' \
          r'(?:\s*(?:,|&|and)\s*(?:[IVXLC]{1,6}|\d{1,2}[A-Z]?)(?![\w]))*'
_SECTION = re.compile(r'^(?P<ref>(?:section|sec\.?|part)\s+(?P<id>[IVXLC]{1,6}|\d{1,2}[A-Z]?))(?![\w])'
                      r'\s*[:.\-–—)]?\s*(?P<title>.*)$', re.I)
_SECTION_REF = re.compile(_SEC_ID, re.I)
_EXCESS_HEADING = re.compile(
    r'^(?:(?:policy|compulsory|voluntary|standard|special|applicable|additional|general|time)\s+)*'
    r'(?:' + _SEC_ID + r'\s*[:.\-–—]?\s*)?'
    r'(?:excess(?:es)?|deductibles?)(?:\s*(?:/|&|and|or)\s*(?:excess(?:es)?|deductibles?))?'
    r'(?:\s+(?:clauses?|details|table|schedule|provisions?|applicable))?'
    r'(?:\s+(?:under|for|of|in\s+respect\s+of|applicable\s+to)\s+[^:|]{1,60})?$', re.I)
_ITEM_MARK = re.compile(r'^\s*(?:[-–•*·◦▪➤>]+|\(?(?:[a-h]|[ivx]{1,4}|\d{1,2})[.)])\s*(?=\S)', re.I)
_LABEL_VALUE = re.compile(r'^(?P<label>[^:|]{1,90}?)\s*(?::|\s[-–—]\s)\s*(?P<value>\S.*)$', re.S)
# A label naming something other than an excess (a limit, a figure, an
# identifier, page furniture): never a block item, whatever value it carries.
_NON_EXCESS_LABEL = re.compile(
    r'\b(?:sum\s+insured|s\.?\s*i|premium|limits?|value|total|tax|gst|cgst|sgst|igst|cess|stamp|duty|'
    r'code|number|no|phone|tel|mobile|contact|fax|pin|address|period|date|invoice|chassis|engine|'
    r'yom|serial|sl|policy|insured|insurer|broker|gstin|indemnity|rate|note)\b', re.I)
# The header of ANOTHER column right before the label: a flattened table row.
_OTHER_COLUMN = re.compile(r'(?:limit\s+of\s+(?:indemnity|liability)|sum\s+insured(?:\s*\([^)]*\))?|premium|'
                           r'rate|perils?\s+covered|(?:property\s*/\s*)?event\s+covered|risk\s+code|'
                           r'description(?:\s+of\s+(?:items?|cover))?)\s*$', re.I)
_CONTINUATION = re.compile(
    r'^\s*(?:subject\s+to|sub\.?\s+to|minimum|min\b\.?|maximum|max\b\.?|whichever|or\b|'
    r'of\s+(?:the\s+)?(?:claim|loss|sum|assessed)|per\s+(?:claim|loss|event|occurrence|accident)|'
    r'each\s+and\s+every|for\s+each)', re.I)
_WORD_VALUE = re.compile(r'^[\s:\-–—=]*(?:(?:shall|will)\s+be\s+|is\s+)?'
                         r'(?:nil\b|waived\b|none\b|not\s+applicable\b|as\s+per\b)', re.I)
_TIME = re.compile(r'\b\d+\s*(?:hours?|hrs?|days?)\b', re.I)
_TIME_LABEL = re.compile(r'\btime\b|\bBI\b|business\s+interruption|waiting', re.I)
_PERIL = re.compile(
    r'\b(?:third[- ]party|liability|machinery\s+breakdown|breakdown|theft|burglary|transit|marine|'
    r'testing|storage|erection|maintenance|business\s+interruption|BI|STFI|flood|inundation|'
    r'earthquake|storm|terrorism|(?:environment(?:al)?\s+)?pollution|fire|explosion|general)\b', re.I)
_INTEREST = re.compile(
    r'\b(?:laden\s+reefer(?:\s+containers?)?|reefer\s+containers?|empty\s+containers?|containers?|'
    r'cargo|stocks?|vehicles?|buildings?|plant\s*(?:&|and)\s*machinery|equipments?|machinery|machines?)\b', re.I)
_TABLE_HEAD = re.compile(r'excess|deductible|percentage|minimum|maximum|fixed', re.I)
_SERIAL_HEAD = re.compile(r'^(?:s\.?\s*no\.?|sl\.?\s*no\.?|sr\.?\s*no\.?|item\s+no\.?|risk\s+serial\s+no\.?|#)$', re.I)
_ABBR_END = re.compile(r'\b(?:sub|subj|min|max|rs|re|no|nos|approx|viz|i\.e|e\.g|incl|etc|co|ltd|pvt|sr|sl|'
                       r'st|vs|w\.e\.f|appx|amt|govt|dept)\.$', re.I)
# A flattened excess context ends at a heading of another kind.
_FLAT_STOP = re.compile(r'\bimportant\s+note\b|\b(?:clauses?|warrant(?:y|ies)|exclusions?|conditions?|premium|'
                        r'sum\s+insured|policy\s+wordings?|co-?insurance(?:\s+details)?|hypothecation|'
                        r'limits?\s+of\s+(?:indemnity|liability)|add[\s-]?on\s+covers?)\s*'
                        r'(?::|\b(?:details|table|summary|applicable)\b)', re.I)
_SCHEDULE_HEAD = re.compile(r'\bfollowing\b|\bas\s+under\b|\bas\s+follows\b|\bgiven\s+below\b|:\s*$', re.I)
_MINMAX_LEAD = re.compile(r'(?:minimum|maximum|min\.?|max\.?|subject\s+to|sub\.?\s+to|and\s+a|or|upto|up\s+to|'
                          r'of|than)\s*(?:of\s+)?(?:a\s+)?$', re.I)
_SPAN_TAIL = re.compile(
    r'^(?:\s*/-)?(?:\s*\([^)]{0,60}\))?'
    r'(?:\s*of\s+(?:the\s+)?(?:claim|loss|sum\s+insured|SI|assessed\s+loss|consignment\s+value|'
    r'total\s+sum\s+insured|cost)[\w ]{0,25}?(?:\s+amount)?)?'
    r'(?:\s*(?:for\s+each(?:\s+and\s+every)?|per|each\s+and\s+every)\s+(?:claim|loss|occurrence|accident|'
    r'event|machine|item))?', re.I)


def _norm_text(text):
    """The rupee font glyph '`' before a figure reads as '₹'; nothing else changes."""
    return re.sub(r'(?<![\w`])`\s*(?=\d)', '₹ ', text or '')


def _clean(line):
    return _DECOR.sub('', line or '').strip()


def _numbers(text):
    try:
        return N.scan_numbers(text or '', whole=False)
    except Exception:                          # a figure the parser refuses is no value
        return []


def _is_zero(text):
    t = re.sub(r'[\s,.]', '', re.sub(r'(?i)^(?:rs|inr|₹)', '', (text or '').strip()))
    return bool(re.fullmatch(r'0+|[-–—]+|nil|na|n/a', t, re.I))


def _figure(n, block):
    if n.kind in ('percentage', 'multiplier'):
        return True
    if n.kind == 'amount' and (n.currency_code or n.currency_candidates or n.scale):
        return True
    digits = len(re.sub(r'\D', '', n.digits))
    return n.kind in ('amount', 'number') and not n.unit and (
        (',' in n.digits and digits >= 4) or (block and digits >= 3))


def _has_value(text, *, labelled=False, block=False):
    """A percentage, a currency-marked amount, a grouped figure, a multiple,
    nil / waived / as-per wording AT THE START of the value, a time excess
    (labelled text only) or -- inside an excess block only -- a bare figure of
    three or more digits."""
    if any(_figure(n, block) for n in _numbers(text)):
        return True
    if _WORD_VALUE.match(text or ''):
        return True
    return bool(labelled and _TIME.search(text or '') and _TIME_LABEL.search(text or ''))


def _labels(text):
    """Every excess / deductible label in `text` that is not 'in excess of' and
    not a column header of a flattened table."""
    t = text or ''
    blocked = [(m.start(), m.end()) for m in _NOT_EXCESS.finditer(t)]
    out = []
    for m in _LABEL.finditer(t):
        if any(a <= m.start() < b for a, b in blocked):
            continue
        if _OTHER_COLUMN.search(t[max(0, m.start() - 40):m.start()]):
            continue
        if '¶' in t[max(0, m.start() - 6):m.start()]:
            continue                    # a column header left over from a table read as a table
        out.append(m)
    return out


def _labelled(text):
    return bool(_labels(text))


_DECLARED = re.compile(r'^[^:|\n]{0,40}?[:\-–—=]+\s*(\d[\d,.]*)\s*(?:/-)?\s*[.;,]?\s*$')
# words that qualify the label they precede ('Applicable Excess', 'Standard Excess')
_QUALIFIER = re.compile(r'(?:\b(?:applicable|compulsory|voluntary|standard|policy|special|general|additional|'
                        r'time|AOG|non[- ]?AOG|BI|minimum)\s+){1,3}$', re.I)


def _inline(text):
    """A labelled clause: a label followed by its value (a declared figure
    'Excess for Cargo: 0' included), never a value printed only BEFORE it."""
    for m in _labels(text):
        after = text[m.end():]
        if _has_value(after[:160], labelled=True) or (_TIME.search(after[:60]) and _TIME_LABEL.search(text)):
            return True
        if _DECLARED.match(after):
            return True
    return False


def _split_item(text):
    """(label, value) of a 'label: value' / list item, else ('', body)."""
    body = _ITEM_MARK.sub('', text or '', count=1).strip()
    m = _LABEL_VALUE.match(body)
    return (m.group('label').strip(), m.group('value').strip()) if m else ('', body)


def _is_item(text):
    """A block item: list-marked or 'label: value', carrying a value, its label
    not naming something other than an excess."""
    body = _ITEM_MARK.sub('', text or '', count=1).strip()
    if not body or not (_ITEM_MARK.match(text or '') or _LABEL_VALUE.match(body)):
        return False
    label, value = _split_item(text)
    if label and _NON_EXCESS_LABEL.search(label) and not _labelled(label):
        return False
    return _has_value(value, labelled=_labelled(body), block=True)


def _values(text):
    """(percentage, minimum, maximum, fixed amount) AS PRINTED."""
    nums = _numbers(text)
    pcts = [n for n in nums if n.kind == 'percentage']
    money = [n for n in nums if n.kind == 'amount']
    pct = pcts[0].digits if pcts else None
    minimum = maximum = fixed = None
    try:
        f = N.parse_formula(text or '')
    except Exception:
        f = None
    if f is not None:
        minimum = f.minimum_amount.raw if f.minimum_amount is not None else None
        maximum = f.maximum_amount.raw if f.maximum_amount is not None else None
        if f.comparison_rule and pcts and money and minimum is None and maximum is None:
            # '2% or KWD 300 whichever is higher': the amount is the floor (the
            # ceiling for 'whichever is lower') -- nothing is computed.
            if f.comparison_rule == 'higher':
                minimum = money[0].raw
            else:
                maximum = money[0].raw
    if pct is None and minimum is None and maximum is None:
        if len(money) == 1:
            fixed = money[0].raw
        elif not money:
            bare = [n for n in nums if n.kind == 'number' and not n.unit
                    and len(re.sub(r'\D', '', n.digits)) >= 3]
            word = re.search(r'\b(nil|waived|none)\b', text or '', re.I)
            declared = next((_DECLARED.match(text[m.end():]) for m in _labels(text)
                             if _DECLARED.match(text[m.end():])), None)
            fixed = (bare[0].raw if len(bare) == 1 else word.group(1) if word
                     else declared.group(1) if declared else None)
    return pct, minimum, maximum, fixed


def _peril(label, text):
    t = label or text or ''
    if re.search(r'other\s+than\s+(?:the\s+)?(?:AOG|acts?\s+of\s+god)|non[\s-]*AOG|non[\s-]*acts?\s+of\s+god', t, re.I):
        return 'Non-AOG'
    if re.search(r'\bAOG\b|\bacts?\s+of\s+god\b', t, re.I):
        return 'AOG'
    m = _PERIL.search(t)
    return m.group(0) if m else None


def _signature(text):
    """The figures a clause prints: one clause read twice shares them."""
    t = re.sub(r'(?<=\d),(?=\d)', '', _norm_text(text or ''))
    return tuple(sorted(re.sub(r'\s+', '', m) for m in re.findall(r'\d+(?:\.\d+)?\s*%?', t)))


def _norm(text):
    return re.sub(r'[^a-z0-9%]+', ' ', _norm_text(text or '').casefold()).strip()


# ── page shapes ──────────────────────────────────────────────────────────────
def _logical_rows(block):
    """The physical lines of one [TABLE] block as its logical rows: a cell wraps
    across lines, so a row ends when it holds the table's column separators and
    the next line opens a cell of its own."""
    seps = max((ln.count('|') for ln in block), default=0)
    if not seps:
        return [ln for ln in block if ln.strip()]
    rows, cur = [], ''
    for ln in block:
        if not ln.strip():
            continue
        if cur and cur.count('|') >= seps:
            last = cur.split('|')[-1].strip()
            starts_row = ('|' in ln or not last or re.search(r'[.;]$', last)
                          or (re.match(r'^[A-Z(]', ln.strip()) and re.search(r'(?:\d|/-)\s*$', last)))
            if starts_row:
                rows.append(cur)
                cur = ln.strip()
                continue
        cur = (cur + ' ' + ln.strip()).strip() if cur else ln.strip()
    if cur:
        rows.append(cur)
    return rows


def _cells(line):
    cells = [c.strip() for c in line.strip().split('|')]
    if cells and not cells[0]:
        cells = cells[1:]
    if cells and not cells[-1]:
        cells = cells[:-1]
    return cells


def _units(text):
    """(text, kind) in reading order; kind is 'line', 'flat', 'table' or the
    table boundaries 'table_start' / 'table_end'. Table text is taken out of
    the page's flattened copy, so it is read once, as a table."""
    if re.search(r'<(?:table|tr|td|th)\b', text, re.I):
        parser = _TableText()
        parser.feed(text)
        text = ''.join(parser.parts)
    lines = text.splitlines()
    out, table_cells, i = [], [], 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip() == '[TABLE]':
            j = i + 1
            while j < len(lines) and lines[j].strip() != '[/TABLE]':
                j += 1
            rows = _logical_rows(lines[i + 1:j])
            table_cells += [re.sub(r'\s+', ' ', c).strip() for r in rows for c in r.split('|')]
            out.append(('', 'table_start'))
            out += [(row, 'table') for row in rows]
            out.append(('', 'table_end'))
            i = j + 1
            continue
        if len(ln) > FLAT_LINE_CHARS:
            out.append((ln, 'flat'))
        elif ln.strip():
            out.append((ln, 'line'))
        i += 1
    if table_cells:
        cells = sorted({c for c in table_cells if len(c) >= 12}, key=len, reverse=True)
        out = [(_remove_cells(t, cells), k) if k == 'flat' else (t, k) for t, k in out]
    return out


def _remove_cells(flat, cells):
    t = re.sub(r'\s+', ' ', flat)
    for c in cells:
        t = t.replace(c, ' ¶ ')
    return t


# ── a flattened text layer ───────────────────────────────────────────────────
def _starts_value(n, text):
    """A value expression starts at a percentage, a multiple, a currency-marked
    amount, or a bare grouped figure printed right after the label ('Excess of
    5,000') -- never at a figure of a list of sums insured."""
    if n.kind in ('percentage', 'multiplier'):
        return True
    if n.kind == 'amount' and (n.currency_code or n.currency_candidates or n.scale):
        # '10000 INR. 2. For ...': a currency marker never makes an enumerator a figure
        return bool(n.scale or n.value is None or n.value >= 10 or '.' in n.digits)
    return bool(_figure(n, False) and re.search(r'\b(?:excess(?:es)?|deductibles?)\s*(?:of|:|-)?\s*$',
                                                 text[max(0, n.start - 20):n.start], re.I))


def _value_spans(text):
    """[(start, end)] of every value expression: a percentage, multiple or
    currency amount (a bare grouped figure right after the label), with the
    minimum / maximum / basis / per-claim wording that belongs to it."""
    nums = [n for n in _numbers(text) if _figure(n, True)]
    spans, k = [], 0
    while k < len(nums):
        n = nums[k]
        lead = text[max(0, n.start - 30):n.start]
        if not _starts_value(n, text) or (_MINMAX_LEAD.search(lead) and spans):
            k += 1
            continue
        end = n.end
        tail = _SPAN_TAIL.match(text[end:])
        end += tail.end() if tail else 0
        k += 1
        # the minimum / maximum / alternative figures of this expression
        while k < len(nums):
            gap = text[end:nums[k].start]
            if len(gap) > 60 or not re.match(
                    r'^[\s,;]*(?:(?:and|&|or|but)\s+)?(?:subject\s+to|sub\.?\s+to|minimum|maximum|min\.?|max\.?|'
                    r'whichever|of|upto|up\s+to)?[\w\s,.()&]*?(?:minimum|maximum|min\.?|max\.?|of|or)\s*(?:of\s+)?(?:a\s+)?$',
                    gap, re.I):
                break
            end = nums[k].end
            tail = _SPAN_TAIL.match(text[end:])
            end += tail.end() if tail else 0
            k += 1
        wm = re.match(r'^\s*,?\s*whichever\s+is\s+(?:higher|greater|lower|less)', text[end:], re.I)
        end += wm.end() if wm else 0
        spans.append((n.start, end))
    return spans


def _flat_clauses(text):
    """[(section, label, clause, source)] of one flattened line: every value
    expression inside an excess context, with the descriptor printed before it.
    A context opens at an excess label; a single clause ('Excess of Rs 5,000
    for each claim. This means ...') yields its first expression only, a
    schedule ('... the following first amounts ...: SECTION I ...: Excess of
    Rs 5,000 ... SECTION III ...: For Furnace Transformers 2% of SI ...') every
    entry until a heading of another kind."""
    out = []
    labels = _labels(text)
    if not labels:
        return out
    spans = _value_spans(text)
    pos, li, section = 0, 0, ''
    while li < len(labels):
        lab = labels[li]
        li += 1
        if lab.start() < pos:
            continue
        qual = _QUALIFIER.search(text[max(0, lab.start() - 40):lab.start()])
        start = lab.start() - (len(qual.group(0)) if qual else 0)
        sec = _SECTION_REF.search(text[max(0, start - 80):start])
        # 'the excess shall be as per the Clause attached ...' / 'Excess: Nil'
        wv = _WORD_VALUE.match(text[lab.end():])
        if wv:
            end = lab.end() + _sentence_end(text[lab.end():lab.end() + 200])
            # the sentence it belongs to ('For Terrorism Risk, the excess shall be ...')
            before = text[max(0, lab.start() - 80):lab.start()]
            cut = list(re.finditer(r'[.;:¿|¶]\s|(?:^|\s)\d{1,2}[.)]\s', before))
            if cut and not qual:
                start = lab.start() - len(before) + cut[-1].end()
            clause = text[start:end].strip(' ,;.')
            out.append((sec.group(0) if sec else section, '', clause, clause))
            pos = end
            continue
        stop = _FLAT_STOP.search(text, lab.end())
        limit = stop.start() if stop else len(text)
        mine = [(a, b) for a, b in spans if lab.end() <= a < limit]
        if not mine:
            continue
        intro = text[lab.start():mine[0][0]]
        schedule = bool(_SCHEDULE_HEAD.search(intro) or re.search(r'[A-Za-z]{3,}[^:]{0,60}:\s*$', intro)
                        and len(intro) > 25)
        if not schedule:
            if len(intro) > 160 or '¶' in intro:     # the value is not this label's
                continue
            a, b = mine[0]
            clause = text[start:b]
            out.append((sec.group(0) if sec else section, '', clause.strip(' ,;'), clause))
            pos = b
            continue
        prev = lab.end()
        last_end = None
        for a, b in mine:
            if last_end is not None and a - last_end > 250:
                break
            desc = text[prev:a]
            heads = list(re.finditer(r'\bSECTION\s+[IVXLC\d]+[A-Z]?\s*[-–:]\s*[^:]{1,80}?:', desc, re.I))
            if heads:
                section = re.sub(r'\s*:$', '', heads[-1].group(0)).strip()
                desc = desc[heads[-1].end():]
            desc = _descriptor(desc)
            clause = (desc + ' ' if desc else '') + text[a:b]
            label = '' if re.fullmatch(r'(?:excess(?:es)?|deductibles?)(?:\s+of)?', desc, re.I) else desc
            out.append((section, label, clause.strip(' ,;'), text[a:b]))
            prev = last_end = b
        pos = last_end or lab.end()
    return out


def _sentence_end(text):
    """Where the first sentence of `text` ends (a full stop not closing an
    abbreviation such as 'Rs.' / 'min.', a ';', a table boundary)."""
    for m in re.finditer(r'\.(?=\s|$)|;|\s¶\s', text):
        if m.group(0) == '.' and _ABBR_END.search(text[:m.end()]):
            continue
        return m.start()
    return len(text)


def _trim(text):
    """A long clause cut after its value expression (and its minimum / maximum /
    basis wording): never a following note or another clause."""
    t = re.sub(r'\s+', ' ', text or '').strip()
    if len(t) <= 160:
        return t
    spans = _value_spans(t)
    if not spans:
        return t
    a, b = spans[0]
    head = t[:a]
    if len(head) > 140:
        head = ' '.join(head.split()[-12:]) + ' '
    return (head + t[a:b]).strip(' ,;')


def _descriptor(desc):
    """What a schedule entry is printed for, without the label's remnants, the
    schedule's own introduction or enumerators."""
    d = re.sub(r'\s+', ' ', (desc or '').replace('¶', ' '))
    d = re.sub(r'^(?:\s*(?:/|&|and|or|-)?\s*(?:excess(?:es)?|deductibles?)\b\s*:)+|^\s*/\s*(?:excess(?:es)?|'
               r'deductibles?)\b', '', d, flags=re.I)
    d = re.sub(r'(?:the\s+)?following\b[^:¿]{0,160}?(?:applicable|insured|below|under|follows|borne)\b'
               r'(?:\s+by\s+the\s+insured)?\s*:?', ' ', d, flags=re.I)
    d = re.sub(r'(?:^|\s)(?:¿|•|\d{1,2}[.)]|[a-h][.)]|[ivx]{1,4}[.)])(?=\s|$)', ' ', d)
    d = re.sub(r'^[^\w(₹$€£]+|[\s:;,\-–—]+$', '', re.sub(r'\s+', ' ', d)).strip()
    return ' '.join(d.split()[-12:]) if len(d) > 140 else d


def extract_candidates(source_file, pages):
    """Every excess / deductible clause `pages` print, in document order:
    [{candidate_id, source_file, page, policy_section, section_ref, interest,
      peril, label, percentage, minimum, maximum, fixed_amount, condition,
      source_text, applicability_state, source_line, scope}]."""
    rows = []
    section = section_id = interest = ''
    block = False                       # inside an excess heading's block
    block_items = 0                     # items read since the block opened
    headers, header_cells, table_kind = [], [], ''
    caption = ''

    def add(page, n, text, scope, *, label='', columns=None, source_text='', sec_override=''):
        columns = columns or {}
        text = re.sub(r'\s+', ' ', _norm_text(text)).strip(' |;,')
        if not text:
            return
        pct, minimum, maximum, fixed = _values(text)
        for head, cell in columns.items():
            if not cell:
                continue
            if 'percent' in head:
                pct = _values(cell)[0] or cell
            elif 'minimum' in head:
                minimum = cell
            elif 'maximum' in head:
                maximum = cell
        lab = label or _split_item(text)[0] or None
        sec = columns.get('section') or sec_override or section
        own_ref = None
        if lab and re.fullmatch(r'\s*' + _SEC_ID + r'\s*', lab, re.I):
            # an item that names its own section ('Section II: Rs. 2,500 ...')
            sec = own_ref = lab.strip()
        own_interest = columns.get('interest') or columns.get('item') or columns.get('property')
        m_int = _INTEREST.search(lab or '')
        identity = '\0'.join(map(str, (source_file, page, sec, n, text)))
        rows.append(dict(
            candidate_id=hashlib.sha256(identity.encode('utf-8')).hexdigest()[:24],
            source_file=source_file, page=page, policy_section=sec or '',
            section_ref=(own_ref or columns.get('section') or (sec_override if sec_override else section_id)) or '',
            interest=own_interest or interest or (m_int.group(0) if m_int else None),
            peril=columns.get('peril') or columns.get('cover') or _peril(lab, text),
            label=lab, percentage=pct, minimum=minimum, maximum=maximum, fixed_amount=fixed,
            condition=text, source_text=re.sub(r'\s+', ' ', _norm_text(source_text or text)).strip(),
            applicability_state=REQUIRES_CONFIRMATION, source_line=n + 1, scope=scope))

    for pg in pages or []:
        page = pg.get('page', pg.get('page_no', pg.get('page_number')))
        units = _units(_norm_text(str(pg.get('text') or '')))
        first = next((u for u, k in units if k in ('line', 'table') and u.strip()), '')
        if block and not _is_item(first):
            block = False               # a block crosses a page only into an item
        headers, table_kind = [], ''
        page_rows = len(rows)
        i = 0
        while i < len(units):
            n, (raw, kind) = i, units[i]
            i += 1
            if kind == 'table_start':
                headers, table_kind, table_start_items = [], '', block_items
                block_in_table = False
                continue
            if kind == 'table_end':
                headers, table_kind = [], ''
                # a table holding only the excess heading leaves the block open
                # for the next table; one that held items closes it
                if block and not (block_in_table and block_items == table_start_items):
                    block = False
                continue
            raw = raw.strip()
            if kind == 'flat' or (kind in ('cell', 'table') and len(raw) > FLAT_LINE_CHARS
                                  and '|' not in raw):
                for sec, lab, clause, src in _flat_clauses(raw):
                    add(page, n, clause, 'flat', label=lab, source_text=src, sec_override=sec)
                continue
            if not raw:
                continue
            cells = _cells(raw) if '|' in raw else []
            filled = [c for c in cells if c and not re.fullmatch(r'[\W_]+', c)]
            # a pipe row with one filled cell (a table caption / title) is a line
            if cells and len(filled) <= 1:
                raw, cells = (filled[0] if filled else ''), []
                if not raw:
                    continue
                if len(raw) > FLAT_LINE_CHARS:
                    units.insert(i, (raw, 'cell'))
                    continue
            line = _clean(raw) or raw
            body = (re.sub(r'[\s\-–—]+$', '', filled[0]) + ': ' + ' '.join(filled[1:])
                    if cells and len(filled) >= 2 else raw)
            label_row = (len(filled) == 2 and len(filled[0]) <= 80
                         and not _has_value(filled[0], block=True))
            # ── a table header ─────────────────────────────────────────────────
            if cells and len(filled) >= 2 and not _has_value(raw, block=True):
                keys = [c.casefold() for c in cells]
                if any(_TABLE_HEAD.search(c) for c in keys):
                    headers, header_cells, table_kind = keys, cells, 'column'
                    continue
                if block:
                    headers, header_cells, table_kind = keys, cells, 'transposed'
                    continue
                headers, table_kind = [], ''
            # ── a row of an excess table ──────────────────────────────────────
            if cells and headers:
                columns = dict(zip(headers, cells))
                if table_kind == 'column':
                    descriptor = ' '.join(c for h, c in columns.items()
                                          if c and not _SERIAL_HEAD.match(h) and not _TABLE_HEAD.search(h)
                                          and not _has_value(c, block=True)
                                          and not _OTHER_COLUMN.search(h + ' ')).strip()
                    descriptor = descriptor or re.sub(r'^\d{1,2}[.)]\s*', '', caption)
                    for h, c in columns.items():
                        if (_TABLE_HEAD.search(h) and c and not _is_zero(c)
                                and _has_value(c, labelled=True, block=True)):
                            add(page, n, (descriptor + ': ' + c) if descriptor else c, 'table',
                                label=descriptor, columns=columns, source_text=raw)
                            block_items += 1
                            break
                else:
                    # under an excess heading each header cell names a claim
                    # category and its cell below is that category's excess
                    for head, c in zip(header_cells, cells):
                        if (c and head and not _SERIAL_HEAD.match(head) and not _is_zero(c)
                                and _has_value(c, labelled=True, block=True)):
                            add(page, n, head + ': ' + c, 'table', label=head, source_text=raw)
                            block_items += 1
                continue
            # a row that is not 'label | clause' is read cell by cell
            if cells and len(filled) >= 2 and not label_row:
                units[i:i] = [(c, 'cell') for c in filled]
                continue
            if label_row and len(body) > FLAT_LINE_CHARS:
                if block and _is_item(body):
                    add(page, n, _trim(body), 'block')
                    block_items += 1
                    continue
                # the long clause cell read as text, under its own label cell
                head = re.sub(r'[\s\-–—:]+$', '', filled[0])
                for sec, lab, clause, src in _flat_clauses(filled[1]):
                    add(page, n, clause if _norm(head) in _norm(clause) else head + ': ' + clause,
                        'inline', label=head, source_text=src, sec_override=sec)
                continue
            # ── a section heading (never a figure line of a flattened table) ──
            sm = _SECTION.match(line)
            if sm and len(line) <= 200 and not (_has_value(sm.group('title')) and not _labelled(line)):
                section, section_id, interest = line, sm.group('ref'), ''
                block = False
                if not _inline(line):
                    continue
            im = re.match(r'^(?:interest|item)\s*[:\-]\s*(.+)$', line, re.I)
            if im and not _labelled(line):
                interest = im.group(1).strip()
                continue
            # ── an excess heading opens a block ───────────────────────────────
            heading = (_EXCESS_HEADING.match(line) and not _NOT_EXCESS.search(line)
                       and not _has_value(line, labelled=True))
            intro = (not heading and len(line) <= 200 and _labelled(line) and not _inline(line)
                     and _SCHEDULE_HEAD.search(line))
            if heading or intro:
                ref = _SECTION_REF.search(line)
                if ref and not (section_id and ref.group(0).casefold() == section_id.casefold()):
                    section, section_id = ref.group(0), ref.group(0)
                block, block_items = True, 0
                block_in_table = kind == 'table'
                continue
            if not cells and len(line) <= 120 and not _has_value(line, block=True):
                caption = line          # what the next table is about

            def joined(text):
                """A wrapped clause is one source span."""
                nonlocal i
                while (i < len(units) and units[i][1] == 'line' and units[i][0].strip()
                       and (_CONTINUATION.match(units[i][0])
                            or (re.match(r'^\s*[a-z(]', units[i][0]) and not re.search(r'[.;]\s*$', text)))):
                    text += ' ' + units[i][0].strip()
                    i += 1
                return text
            if block:
                item = body
                # 'AOG perils:' with its value on the next unit
                if (not _has_value(item, block=True) and re.search(r':\s*$', item)
                        and i < len(units) and units[i][1] in ('line', 'table')
                        and _has_value(units[i][0]) and not _ITEM_MARK.match(units[i][0])):
                    item += ' ' + units[i][0].strip()
                    i += 1
                item = joined(item) if kind == 'line' else item
                if _is_item(item):
                    add(page, n, _trim(_ITEM_MARK.sub('', item, count=1)), 'block')
                    block_items += 1
                    continue
                body = item
                if not _inline(item):
                    block = False       # anything else ends the block
            # ── an inline clause ──────────────────────────────────────────────
            if _labelled(body):
                text = joined(body) if kind == 'line' else body
                if _inline(text):
                    add(page, n, _trim(_ITEM_MARK.sub('', text, count=1)), 'inline')
        # one clause read twice on this page is ONE candidate
        rows[page_rows:] = _dedupe(rows[page_rows:])
    return rows


def _dedupe(rows):
    """Drop a candidate another candidate of the same page already carries: the
    same wording, one wording inside the other, or the same figures with a
    flattened reading among them (the structured reading is kept)."""
    rank = {'table': 0, 'block': 1, 'inline': 2, 'flat': 3}
    out = []
    for r in rows:
        norm, sig = _norm(r['condition']), _signature(r['condition'])
        for k, o in enumerate(out):
            if (r['policy_section'] and o['policy_section']
                    and _norm(r['policy_section']) != _norm(o['policy_section'])):
                continue                # the same wording under two sections is two provisions
            onorm, osig = _norm(o['condition']), _signature(o['condition'])
            same = (norm == onorm or (norm and onorm and (norm in onorm or onorm in norm)
                                       and (sig == osig or not sig or not osig or set(sig) <= set(osig)
                                            or set(osig) <= set(sig)))
                    or (sig and sig == osig and 'flat' in (r['scope'], o['scope'])))
            if same:
                if (rank[r['scope']], len(norm)) < (rank[o['scope']], len(onorm)):
                    out[k] = r
                break
        else:
            out.append(r)
    return out


POLICY_TYPES = ('POLICY', 'ENDORSEMENT')


def contract_names(repo):
    """POLICY / ENDORSEMENT documents read AS the contract. The same rule as
    repo_fill._schedule_docs (the engine never imports the pipeline): never a
    document the schedule gate skipped (v1) or S0 did not read (v2)."""
    return sorted(fn for fn, d in ((repo or {}).get('documents') or {}).items()
                  if str(d.get('doc_type') or '').upper() in POLICY_TYPES and not d.get('ps_skipped')
                  and not (isinstance(d.get('policy_route'), dict) and not d['policy_route'].get('read')))


def candidates_for(repo, names, pages=None):
    """The located excess candidates of `names`, in document order: each
    document's stored inventory (doc_repo), else read from its page text. Pure;
    an older stored repo without the inventory is read again from its pages."""
    docs = (repo or {}).get('documents') or {}
    rows, seen = [], set()
    for name in names:
        found = (docs.get(name) or {}).get('excess_candidates')
        if not isinstance(found, list):
            found = extract_candidates(name, (pages or {}).get(name) or [])
        for row in found:
            if isinstance(row, dict) and row.get('candidate_id') not in seen:
                seen.add(row.get('candidate_id'))
                rows.append(dict(row))
    return rows
