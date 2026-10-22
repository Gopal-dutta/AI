"""Content-based, multi-role evidence classification. Roles are never facts.

A document may describe both safe inventory and damaged property. Promotion to
affected property therefore requires row-specific support, even in a JIR.
"""
from __future__ import annotations
import re
from typing import Any

from backend.rag.report_text import has_non_english

ROLE_VERSION = 'source-roles-2'   # -2: a document a text only LISTS is not its role
_SIGNALS = {
    'POLICY_CONTRACT': r'\bpolicy\s+(?:schedule|period|number|no)|sum\s+insured',
    'POLICY_ENDORSEMENT': r'\bendorsement\b|terms\s+and\s+conditions\s+remain\s+unaltered',
    'CLAIM_INTIMATION': r'\b(?:claim|loss)\s+intimation|intimat(?:e|ed|ion)\b',
    'INCIDENT_ACCOUNT': r'\bincident\s+(?:note|report)|circumstances\s+of\s+(?:loss|incident)',
    'SURVEY_OBSERVATION': r'joint\s+inspection|survey\s+(?:report|particulars)|observations?\s+and\s+findings',
    'STATEMENT_CONTENT': r'\bstatement\s+(?:of|by)\s+\w+|(?:^|\n)\s*(?:signed|witness|eyewitness)\s+statement\b',
    'MOVEMENT_RECORD': r'destuffing|container\s+movement|lorry\s+receipt|consignment\s+note|delivery\s+challan|goods\s+receipt',
    'CARGO_TALLY': r'tally\s+sheet|cargo\s+manifest|packing\s+list|cargo\s+tally',
    'INVENTORY': r'\binventory\b|stock\s+(?:list|statement|register)|asset\s+schedule',
    'REPAIR_ESTIMATE': r'repair\s+(?:estimate|quotation)|estimate\s+for\s+repair',
    'FORMAL_CLAIM': r'claim\s+form|formal\s+claim|claim\s+bill',
    'FINANCIAL_DOCUMENT': r'\binvoice\b|\bquotation\b|assessment\s+sheet',
    'POLICE_RECORD': r'first\s+information\s+report|police\s+(?:station|complaint|report)',
    'TECHNICAL_REPORT': r'(?:service\s+engineer|OEM|technical)\s+report|damage\s+certificate',
    'MEETING_RECORD': r'minutes\s+of\s+meeting',
    'DOCUMENT_REQUEST': r'letter\s+of\s+requirement|documents\s+(?:requested|required)',
}
# Explicit 'nothing happened to this row' wording. 'kept in the safe' (where a
# stolen item WAS) is a location, never negative evidence: the row's context
# is not read for it, and 'safe' counts only as a state ('found safe').
_NEGATIVE = re.compile(r'\b(?:undamaged|unaffected|intact|no\s+damage|not\s+damaged|sound\s+condition|'
                       r'(?:found|remained|kept|is|was|were)\s+safe|safe\s+(?:and\s+sound|stock|condition)|'
                       r'good\s+(?:condition|order|state)|nil\s+damage|'
                       r'no\s+(?:visible\s+|apparent\s+)?(?:leak\w*|crack\w*|dent\w*|loss))\b|'
                       r'^\s*safe\s*$', re.I)
_DAMAGE = re.compile(r'\b(?:damaged?|affected|bent|dented|cracked|broken|burnt|burned|charred|'
                     r'destroyed|stolen|loss\s+items?)\b', re.I)
# A row's OWN recorded state -- its condition / damage cell -- in the words damage
# lists actually use, stem-matched ('Bend', 'Leaked', 'Tilted', 'Burn'): a handwritten
# list rarely writes the participle _DAMAGE knows. Only the state cells are read this
# widely; the item's NAME counts only with a damage participle ('Oil Leaked'), so a
# 'Pipe Bend' fitting, a 'Burner' or a 'Smoke Detector' in an inventory stays inventory.
_STATE_DAMAGE = re.compile(
    r'\b(?:bend\w*|bent|leak\w*|tilt\w*|fell|fallen|fall\s+down|collaps\w*|crack\w*|dent(?:ed|s)?|'
    r'deform\w*|twist\w*|snap\w*|torn|tear(?:s|ing)?|ruptur\w*|burst\w*|melt\w*|scorch\w*|soot\w*|'
    r'smoke\w*|burn(?:t|ed|ing|s)?|char(?:red|ring)|wet|soak\w*|submerg\w*|inundat\w*|water[\s-]*logg\w*|'
    r'flood\w*|shatter\w*|smash\w*|crush\w*|chipped|scratch\w*|faulty|defective|not\s+working|'
    r'non[\s-]*functional|inoperative|failed|failure|short[\s-]*circuit\w*|destroy\w*|damag\w*|affected|'
    r'stolen|theft|break(?:age|s)?|broken?|total\s+loss|lost|spoil\w*|contaminat\w*|rust\w*|corro\w*|'
    r'punctur\w*|dislodg\w*|uproot\w*)\b', re.I)
_NAME_DAMAGE = re.compile(
    r'\b(?:damaged?|broken|bent|cracked|dented|leaked|leaking|leakage|burnt|burned|charred|melted|'
    r'collapsed|tilted|fallen|shattered|smashed|crushed|destroyed|ruptured|twisted|deformed|soaked|'
    r'submerged|scorched)\b', re.I)
_SHORTAGE = re.compile(r'\b(?:shortage|short\s+received|missing)\b', re.I)


# A signal that only NAMES another document -- in a list of documents collected,
# requested, enclosed or awaited ('Document Collected: Copy of Container movement
# Report, tally Sheet', 'requested to provide the purchase invoice') -- is a
# reference, not this document's role: minutes of a meeting are not a tally sheet.
_REFERENCE_CTX = re.compile(r'(?:cop(?:y|ies)\s+of|collected|requested|request(?:ed)?\s+(?:to|for)|'
                            r'provide|submit\w*|enclos\w*|attached|sought|awaited|pending|furnish\w*|'
                            r'documents?\s+(?:required|requested|collected))[^.\n]{0,80}$', re.I)


def classify_source_roles(text: str) -> list[str]:
    """Content only; the filename is not proof of a role or statement body. A
    signal counts wherever it is not a mention of a document the text lists as
    collected / requested / enclosed -- a title is never such a mention."""
    t = text or ''
    roles = []
    for role, pattern in _SIGNALS.items():
        for m in re.finditer(pattern, t, re.I):
            if not _REFERENCE_CTX.search(t[max(0, m.start() - 120):m.start()]):
                roles.append(role)
                break
    return roles


def _row_damaged(row: dict[str, Any]) -> bool:
    """The row's OWN damage linkage: its context, its state cells, its name."""
    context = ' '.join(str(row.get(k) or '') for k in ('category', 'item', 'name', 'condition', 'damage', 'specification', 'context'))
    repair = re.search(r'\b(?:requires?|required|needs?)\s+(?:repair|replacement)|\b(?:repair|replacement)\s+(?:of|for|required)\b',
                       str(row.get('condition') or row.get('damage') or ''), re.I)
    return bool(_DAMAGE.search(context) or repair
                or _STATE_DAMAGE.search(' '.join(str(row.get(k) or '') for k in ('condition', 'damage')))
                or _NAME_DAMAGE.search(' '.join(str(row.get(k) or '') for k in ('item', 'name'))))


def _damage_column(document: dict[str, Any]) -> bool:
    """The list's condition column records DAMAGE: at least two rows' own condition is a
    damage state, those are at least two thirds of the filled cells, and no cell records
    safe / intact property (a mixed safe + damaged list promotes nothing)."""
    conds = [str(r.get('condition') or r.get('damage') or '').strip()
             for r in (document.get('fields') or {}).get('item_quantities') or [] if isinstance(r, dict)]
    conds = [c for c in conds if c]
    dmg = [c for c in conds if _STATE_DAMAGE.search(c)]
    return len(dmg) >= 2 and len(dmg) * 3 >= len(conds) * 2 and not any(_NEGATIVE.search(c) for c in conds)


def _group_parent(row: dict[str, Any], document: dict[str, Any]) -> bool:
    """The equipment a list's damaged parts are listed UNDER ('Transformer 100 kVA,
    Serial No 77001' followed by its damaged fins, tank ...): a damaged sibling's own
    group label carries this row's name and every figure of its specification. The
    list's structure links the two -- it is the group heading, never unrelated stock."""
    name = str(row.get('item') or row.get('name') or '').strip().lower()
    if len(name) < 3:
        return False
    figs = set(re.findall(r'\d+', str(row.get('specification') or '')))
    for sib in (document.get('fields') or {}).get('item_quantities') or []:
        if not isinstance(sib, dict) or sib is row:
            continue
        grp = str(sib.get('category') or sib.get('group') or '').lower()
        if (re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', grp) and figs <= set(re.findall(r'\d+', grp))
                and not any(_NEGATIVE.search(str(sib.get(k) or '')) for k in ('condition', 'damage'))
                and _row_damaged(sib)):
            return True
    return False


def property_evidence(row: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    """Classify one row; never let a damaged sibling promote unrelated stock."""
    label = str(row.get('item') or row.get('name') or '').strip()
    context = ' '.join(str(row.get(k) or '') for k in ('category', 'item', 'name', 'condition', 'damage', 'specification', 'context'))
    state = [str(row.get(k) or '') for k in ('condition', 'damage', 'category', 'item', 'name')]
    category = str(row.get('category') or '').upper()
    if any(_NEGATIVE.search(s) for s in state):
        relationship, reason = 'UNAFFECTED_PROPERTY', 'row explicitly records safe/intact property'
    elif _SHORTAGE.search(context) and not _DAMAGE.search(context):
        relationship, reason = 'SHORTAGE', 'shortage alone is not physical damage'
    elif _row_damaged(row):
        relationship, reason = 'DAMAGED_PROPERTY', 'row explicitly links this property to damage/loss/repair'
    elif str(row.get('condition') or row.get('damage') or '').strip() and _damage_column(document):
        # its own condition cell is filled but unreadable ('Range'): in a list whose condition
        # column records damage and nothing safe, it is a row of that damage list -- kept,
        # printed marked [unclear] for review, never silently dropped
        relationship, reason = 'DAMAGED_PROPERTY', 'CONDITION_UNREADABLE: listed in the damage column of this list - requires review'
    elif _group_parent(row, document):
        relationship, reason = 'GROUP_PARENT', 'the equipment its listed damaged parts belong to (their group heading)'
    else:
        # An exact affected-item field from this same document is a linkage;
        # doc_type alone (including JIR, INVOICE and POLICY) is never one.
        named = str((document.get('fields') or {}).get('affected_item_name') or '')
        match = label and re.search(r'(?<!\w)'+re.escape(label)+r'(?!\w)', named, re.I)
        if match and not _NEGATIVE.search(named):
            relationship, reason = 'DAMAGED_PROPERTY', 'same-source affected_item_name identifies this row'
        elif 'TALLY' in category:
            relationship, reason = 'TALLY', 'tally without damage linkage'
        elif 'CARGO' in category:
            relationship, reason = 'CARGO_CONTENT', 'cargo without damage linkage'
        elif 'INVENTORY' in category or 'STOCK' in category:
            relationship, reason = 'INVENTORY', 'inventory without damage linkage'
        elif any(has_non_english(s) for s in state):
            # recorded in another language and never translated: its linkage cannot be read
            relationship, reason = 'REFERENCE_ONLY', ('CONDITION_UNTRANSLATED: the row is recorded in another '
                                                      'language and was not translated - its loss linkage '
                                                      'requires review')
        else:
            relationship, reason = 'REFERENCE_ONLY', 'AFFECTED_ITEM_AMBIGUOUS: no row-specific loss linkage'
    return {'relationship': relationship, 'reason': reason, 'row': dict(row),
            'fact_status': 'RECORDED_IN_DOCUMENT', 'source_roles': document.get('source_roles') or []}
