"""backend/rag/narrative_guard.py — the EVIDENCE CONTRACT of generated narrative.

Zero AI, zero network, deterministic, idempotent. A model writes prose; this layer
decides, sentence by sentence, whether each MATERIAL claim in that prose has
support in the case evidence (the claim documents' own text, the case record's
authoritative values, a deterministic calculation). Prompt instructions guide the
model; they are not the guarantee. This is.

Every sentence of a guarded section ends up in exactly one of two states:

  kept     -- printed, with its best SUPPORT recorded internally
              ({document, page, support}: the evidence passage that shares the most
              of its content words) in fields['_narrative_support'] -- surveyor-only,
              never printed;
  removed  -- not printed, with the rule and the claim recorded in the same place
              and named to the surveyor (NARRATIVE_CLAIM_REMOVED in _coverage_notes).

The material classes, each checked against the evidence (never against the model):

  PERIL      the department is not the peril. A Fire-department claim whose sourced
             peril is FLOOD never says burnt / charred / smoke / soot / heat / short
             circuit unless a claim document records that very damage; a flood term
             never enters a fire loss, physical damage never enters a theft, unless
             recorded. A form's option list ('Wet / Burnt / Smoke') is not a record.
  NEGATIVE   absence of evidence is not evidence of absence: "no evidence of forced
             entry", "no malicious act", "no third-party involvement" print only
             when a document records that finding.
  NUMBER     every figure must occur in the evidence, and a stated TOTAL must be a
             total the evidence prints or a same-unit sum of the evidence's own
             quantities (unit-aware: packets and pieces are never added).
  PHYSICAL   loss-adjusting conditions (elevated / stored at height, moisture
             penetration, seepage, segregated, salvaged, dried, deterioration ...)
             need a document recording them.
  STATUS     a document only REQUESTED / pending is never "received / furnished /
             provided"; a section about the insured carries no document-receipt
             statement at all.
  TIME       an event time is never re-labelled: a time recorded as when the loss
             was NOTICED is never the time it was INTIMATED.

  PHYSICAL   also by CONCEPT: weather (a flood is not "heavy rainfall"), floor level,
             floor material and storage arrangement need the SAME term recorded
             ("02 floors" is not a "ground-floor shop"; a postal address line --
             a letterhead's 'C Block Basement' -- records no loss fact).
  EVENT      a DATE too: an intimation date must be the recorded date of intimation;
             "immediately informed" / "exactly" need a record.
  TESTIMONY  (Fire ILA) what ONLY the written statement records -- found by its fact
             words and clock times, never by its figures alone -- stands only attributed
             to a statement that supports testimony, else it is withheld (testimony_only).

PROPOSITIONS, not words. A sentence is split into ATOMIC claims (`clauses`); each
material claim is SUPPORTED (a passage records that very term / figure / event),
DERIVED (a same-unit sum), ATTRIBUTED_TESTIMONY (a VERIFIED statement records it
and the clause keeps it attributed: "the insured stated ...") or UNSUPPORTED --
word overlap is never support. An unsupported claim is removed with the clauses
that depend on it; an independent clause after it stands as its own sentence.
Each claim's record (`assess`: claim_text, claim_type, support_type, source
document / page / excerpt, entailment_status) is internal, never printed.
Testimony (the quoted statement) and manual edits are never touched by this layer.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SUPPORT_KEY = "_narrative_support"
EVENT_TIMES_KEY = "_event_times"
# Removals a generation already made: persisted WITH the narrative asset, so the read
# path (which only ever sees the already-guarded text) still names them.
REMOVED_KEY = "_narrative_removed"
NOTE_TAG = "NARRATIVE_CLAIM_REMOVED"
VERSION = "ng6"   # ng4: abbreviation-safe sentences; disputed identifiers / dates / OCR
#                   amounts; attribution checked; a sentence left dangling goes too
#                   ng5: statement-only content checked with or without a figure (Fire ILA)
#                   ng6: Fire ILA proper names only from a reliable source, OUR observation only
#                        from our survey record, one attribution, the documented peril first

# ── Perils ──────────────────────────────────────────────────────────────────
_PERIL_CAUSE = {
    "fire": re.compile(r"\bfire\b|\bburn|\bblaze|\bflame|short[\s-]*circuit|\bsmoke", re.I),
    "flood": re.compile(r"flood|inundat|water[\s-]*logg|submerg|\bbaadh|बाढ़|बाढ", re.I),
    "storm": re.compile(r"storm|cyclone|tempest|hurricane|typhoon|\bgale\b|tornado", re.I),
    "burglary": re.compile(r"burglar|theft|\bstolen|robbery|house[\s-]*break|dacoit|"
                           r"\bloot", re.I),
    "lightning": re.compile(r"lightning", re.I),
    "earthquake": re.compile(r"earthquake|seismic", re.I),
    # water escaping -- never 'oil leakage' (a damage condition, not a peril)
    "water_damage": re.compile(r"pipe\s+burst|bursting|overflow|(?:water|pipe|tank|sprinkler)\s+leak\w*|"
                               r"leakage\s+(?:of|from)\s+(?:water|pipe|tank|sprinkler)|water\s+tank", re.I),
    # the other named perils of a property policy: an IMPACT by a vehicle / animal, an
    # explosion, riot / malicious damage, aircraft, landslide / subsidence, missile testing
    "impact": re.compile(r"\bimpact\w*|\bcollid\w*|\bcollision|टक्कर|"
                         r"\b(?:vehicle|lorry|truck|tractor|trolley|bus|car|tanker|dumper|crane|trailer)\b"
                         r"[^.\n]{0,80}?\b(?:hit|hits|struck|rammed|dashed|crash\w*|knock\w*|stuck|ran\s+into|"
                         r"topple\w*)\b|\b(?:hit|struck|rammed|dashed)\s+by\s+(?:a|an|the)?\s*(?:\w+\s+){0,3}"
                         r"(?:vehicle|lorry|truck|tractor|trolley|bus|car|tanker|dumper|crane|trailer)\b", re.I),
    "explosion": re.compile(r"\bexplo(?:sion|ded|de)\b|\bimplosion|\bblast\b", re.I),
    "riot_malicious": re.compile(r"\briot\w*|\bmalicious|\bvandal\w*|civil\s+commotion", re.I),
    "aircraft": re.compile(r"\baircraft|\baeroplane", re.I),
    "landslide": re.compile(r"\blandslide|\bland\s*slide|\bsubsidence|\brock\s*slide", re.I),
    "missile": re.compile(r"\bmissile", re.I),
}
# Damage words that belong to ONE peril. A sentence using one for a loss of
# another peril needs a claim document recording that damage.
_PERIL_LANGUAGE = {
    "fire": re.compile(r"\b(?:burnt|burned|burning|charred|charring|scorch\w*|soot\w*|"
                       r"smoke[\s-]*(?:damage\w*|stain\w*|affected)|smoke|"
                       r"heat[\s-]*(?:affected|damage\w*)|flames?|gutted|ash(?:es)?|"
                       r"fire[\s-]*fighting|short[\s-]*circuit\w*|melted)\b", re.I),
    "flood": re.compile(r"\b(?:flood\w*|inundat\w*|submerg\w*|water[\s-]*logg\w*|"
                        r"silt\w*)\b", re.I),
    "burglary": re.compile(r"\b(?:stolen|theft|burglar\w*|missing\s+(?:stock|goods|items))\b",
                           re.I),
}
# Physical damage words that a pure theft / burglary never carries unless recorded.
_PHYSICAL_DAMAGE_RE = re.compile(r"\b(?:burnt|charred|water[\s-]*damaged?|soaked|"
                                 r"submerg\w*|melted|gutted)\b", re.I)


def perils_of(raw: Dict[str, Any]) -> set:
    """The sourced peril(s) of the loss, from the cause as recorded (case record /
    claim documents) -- never from the department or report family. Empty when
    nothing names one (the peril guard then stays silent). When the claim documents
    record a peril, THEIRS is the loss's: a case-record (display) value naming another
    peril never licenses that peril's language ('burnt' for a lorry impact)."""
    raw = raw or {}
    brief = str(raw.get("_fire_loss_brief") or "")
    _api_line = r"(?:Reported cause|Case record cause[^:\n]*):[^\n]*"
    m = re.search(r"(?:Reported cause|Case record cause[^:\n]*):\s*([^\n]+)", brief)
    api_txt = str(raw.get("cause_of_loss_brief") or "") + " " + (m.group(1) if m else "")
    doc_txt = " ".join(str(raw.get(k) or "") for k in ("cause_of_loss_short", "_fire_documented_cause")) \
        + " " + re.sub(_api_line, " ", brief)
    sem = raw.get("fire_semantic")
    if isinstance(sem, str):
        try:
            sem = json.loads(sem or "{}")
        except ValueError:
            sem = {}
    if isinstance(sem, dict):
        doc_txt += " " + str(sem.get("loss_nature") or "")
    doc = {p for p, rx in _PERIL_CAUSE.items() if rx.search(doc_txt)}
    return doc or {p for p, rx in _PERIL_CAUSE.items() if rx.search(api_txt)}


def damage_word(raw: Dict[str, Any]) -> str:
    """'damaged/burnt' only for a fire loss; 'damaged' otherwise."""
    return "damaged/burnt" if "fire" in perils_of(raw) else "damaged"


# A run of capitalised words (two or more) naming a place / person / organisation. A
# sentence-initial function word and the report's own vocabulary are not names.
_NAME_RUN = re.compile(r"\b(?:[A-Z][a-z]+|[A-Z]{2,})(?:\s+(?:[A-Z][a-z]+|[A-Z]{2,}))+")
_NOT_NAME = frozenset(
    "the a an during according as on in at of for this that these those our we it its after before upon "
    "while when where although however further also both each per mr mrs ms shri smt dr insured insurer "
    "statement minutes meeting joint inspection report claim intimation policy schedule survey surveyor "
    "affected items specification nature extent damage observations findings cause loss circumstances "
    "transformer transformers senior junior executive manager engineer officer representative company "
    "limited private ltd pvt india kva kv kw mw hp rpm lt ht dp no nos sr serial january february march "
    "april may june july august september october november december fire flood theft police station "
    "brigade fir quote unquote annexure".split())


def _proper_names(s: str) -> List[str]:
    """Title-case runs naming a place / person / organisation. Shouted prose (three or more
    upper-case words) and an annexure citation are not names."""
    out = []
    s = re.sub(r"\(\s*Annexure[^)]*\)", " ", s or "", flags=re.I)
    for m in _NAME_RUN.finditer(s):
        raw = m.group(0).split()
        if sum(1 for w in raw if w.isupper() and len(w) > 1) >= 3:
            continue
        words = [w for w in raw if w.lower() not in _NOT_NAME]
        if len(words) >= 1 and any(len(w) >= 4 for w in words):
            out.append(" ".join(words))
    return out


# ── Evidence ────────────────────────────────────────────────────────────────
# A document of the claim recording what was PHYSICALLY VERIFIED during our visit /
# survey / inspection ('Physically verified damage list during our visit'). A mail asking
# for a 'joint inspection' records none.
_OUR_VERIFY_RE = re.compile(r"\b(?:physically\s+verified|verified|inspected|checked)\b[^.\n]{0,60}?"
                            r"\b(?:during|at|in)\s+our\s+(?:visit|survey|inspection|site\s+visit)\b", re.I)
_NOT_BEFORE_RE = re.compile(r"\b(?:not|never|un|yet\s+to\s+be)\b\W*(?:\w+\W+){0,2}$", re.I)


def _records_our_verification(text: str) -> bool:
    """The text RECORDS a verification during our visit -- 'Physically verified damage list
    during our visit' -- never one it negates ('not physically verified during our
    inspection') and never a request to verify ('the' survey, a mail)."""
    t = str(text or "")
    return any(not _NOT_BEFORE_RE.search(t[max(0, m.start() - 30):m.start()])
               for m in _OUR_VERIFY_RE.finditer(t))


def our_survey_records(doc_types: Dict[str, str], passages: Sequence[Tuple[str, Optional[int], str]],
                       unreliable: Iterable[str] = ()) -> set:
    """The documents that are OUR survey record, by CONTENT: a joint inspection report or
    minutes of meeting (their classified type), or a claim document recording what was
    physically verified during our visit -- never a mail, and never one whose transcription
    is unreliable. A file name decides nothing."""
    bad = set(unreliable or ())
    out = {d for d, t in (doc_types or {}).items() if str(t).upper() in ("JIR", "MOM") and d not in bad}
    for d, _p, t in passages or ():
        if (d not in bad and str((doc_types or {}).get(d) or "").upper() not in ("INTIMATION", "POLICY",
                                                                                  "ENDORSEMENT")
                and _records_our_verification(t)):
            out.add(d)
    return out


class Evidence:
    """The case evidence the guard checks against: claim-document passages (doc,
    page, text), the case record's values, the affected-item quantities, and the
    documents' recorded status."""

    def __init__(self, passages: Sequence[Tuple[str, Optional[int], str]],
                 values: Iterable[str] = (), quantities: Iterable[Tuple[float, str]] = (),
                 received: Iterable[str] = (), requested: Iterable[str] = (),
                 times: Iterable[Dict[str, Any]] = (),
                 testimony: Sequence[Tuple[str, Optional[int], str]] = (),
                 intimation_dates: Iterable[Any] = (), statement_text: str = "",
                 doc_types: Optional[Dict[str, str]] = None,
                 statement_pending: bool = False,
                 identifiers: Sequence[Dict[str, Any]] = (),
                 event_conflicts: Optional[Dict[str, Dict[str, Any]]] = None,
                 unverified_amounts: Iterable[Any] = (),
                 doc_labels: Optional[Dict[str, str]] = None,
                 fire_ila: bool = False, appointment_dates: Iterable[Any] = (),
                 incident_premises: Iterable[str] = (),
                 record_values: Optional[Iterable[str]] = None,
                 contract_passages: Sequence[Tuple[str, Optional[int], str]] = (),
                 unreliable_docs: Iterable[str] = (), name_extra: str = "",
                 uncertain_words: Iterable[str] = (),
                 section_passages: Optional[Dict[str, Sequence[Tuple[str, Optional[int], str]]]] = None,
                 insured_name: str = ""):
        # what this evidence was built from: a SECTION VIEW (section_view) is the same
        # evidence with the section's own located passages added
        self._args = {k: v for k, v in locals().items() if k not in ("self", "section_passages")}
        self.section_passages = dict(section_passages or {})
        self._views: Dict[str, "Evidence"] = {}
        # the insured's name as the case records it: a media report names it only where its
        # own text does (the newspaper / police section rules)
        self.insured_name = str(insured_name or "")
        times = list(times)
        # documents whose transcription is unreliable (handwriting OCR nothing else
        # corroborates, evidence_reconcile.document_reliability): they support no NAME
        self.unreliable_docs = set(unreliable_docs or ())
        # FIELD-level misreadings of otherwise reliable transcriptions (one OCR-misread word of
        # an entity name, evidence_reconcile.document_reliability): that word supports no name,
        # the document's other words still do
        self.uncertain_words = {str(w).lower() for w in uncertain_words or () if str(w).strip()}
        self._name_pool: Optional[set] = None
        self._name_extra = str(name_extra or "")
        # our own survey records (a joint inspection report, minutes of meeting, a list
        # recording what was physically verified during our visit) whose transcription is
        # reliable: the only source of OUR observations (our_survey_records)
        self.survey_records = our_survey_records(doc_types or {}, passages, self.unreliable_docs)
        # the Fire ILA profile's own rules (non-receipt of a document nobody requested,
        # an accidental cause nobody recorded, a damage detail nobody recorded, a
        # same-day comparison with no dated event): never applied to another family
        self.fire_ila = bool(fire_ila)
        # premises words of an incident site the documents give OTHER than the place
        # of loss on record ('warehouse located at Chandwa'): never our inspection site
        self.incident_premises = set(incident_premises or ())
        # the recorded date(s) the survey was assigned to us (appointment evidence)
        self.appointment_dates = set()
        for x in appointment_dates or ():
            self.appointment_dates |= set(dates_in(x) if isinstance(x, str) else [tuple(x)])
        # the same identifier / event date read differently by the claim documents
        # (evidence_reconcile): a superseded reading is replaced, a disputed one or
        # an uncorroborated date is never printed as fact
        self.identifiers = [r for r in identifiers or () if isinstance(r, dict)]
        self.event_conflicts = dict(event_conflicts or {})
        # documentary amounts read only from a scanned page and stated by no other
        # source: they require confirmation before any sentence states them
        self.unverified_amounts = {int(a) for a in unverified_amounts or ()
                                   if str(a).strip().lstrip("-").isdigit()}
        # {document: client-facing label} -- how an attribution names a document
        self.doc_labels = dict(doc_labels or {})
        values = [str(v) for v in values if v]
        # the case record's own values: a figure / date they state is located there
        self.values = [_clean(v) for v in values]
        # {document: classified type} -- how a re-attributed fact names its source
        self.doc_types = dict(doc_types or {})
        # a statement exists but is NOT verified: it is evidence for nothing (its
        # document is out of the passages) and a sentence citing it is re-attributed
        # to the document that records the fact, or removed
        self.statement_pending = bool(statement_pending)
        self.passages = [(d, p, _clean(t)) for d, p, t in passages if str(t or "").strip()]
        # VERIFIED testimony (a statement that passed its fidelity gate or that the
        # surveyor confirmed), in English: it supports a fact only while the report
        # keeps the fact attributed to its speaker.
        self.testimony = [(d, p, _clean(t)) for d, p, t in testimony if str(t or "").strip()]
        self.testimony_numbers = _numbers("\n".join(t for _, _, t in self.testimony))
        # Fire ILA: the numeric RANGES the evidence states ('5 to 10 minutes'), apart
        # from the testimony's -- two figures found apart are not a stated range
        self.ranges = _ranges("\n".join(t for _, _, t in self.passages) + "\n" + "\n".join(
            str(v) for v in values if v))
        self.testimony_ranges = _ranges("\n".join(t for _, _, t in self.testimony))
        # ... and the distances / durations it states WITH their unit ('100 metres')
        self.unit_figures = _unit_figures("\n".join(t for _, _, t in self.passages) + "\n" + "\n".join(
            str(v) for v in values if v))
        self.testimony_unit_figures = _unit_figures("\n".join(t for _, _, t in self.testimony))
        # every English statement text (verified or draft) -- for repetition only
        self.statement_sentences = [x.strip() for x in re.split(
            r"(?<=[.!?])\s+|\n+", "\n".join([str(statement_text or "")]
                                            + [t for _, _, t in self.testimony]))
            if x.strip()]
        self.testimony_facts: List[Dict[str, Any]] = []
        if self.testimony:
            from backend.rag.statement_fidelity import statement_facts
            self.testimony_facts = [f for _, _, t in self.testimony for f in statement_facts(t)]
        # the recorded date(s) the loss was intimated to the insurer
        self.intimation_dates = set()
        for x in list(intimation_dates) + [str(t.get("value") or "") for t in times
                                           if isinstance(t, dict) and t.get("event_type")
                                           == "intimation_time_to_insurer"]:
            self.intimation_dates |= set(dates_in(x) if isinstance(x, str) else [tuple(x)])
        self.text = "\n".join(t for _, _, t in self.passages)
        vals = " \n ".join(str(v) for v in values if v)
        self.all_text = self.text + "\n" + _clean(vals)
        self.quantities = [(float(q), _unit(u)) for q, u in quantities]
        # a same-unit sum of the evidence's own quantities is an authorised figure
        self.numbers = _numbers(self.all_text) | set(sum_quantities(self.quantities).values())
        self.received = [_doc_tokens(x) for x in received if _doc_tokens(x)]
        self.requested = [_doc_tokens(x) for x in requested if _doc_tokens(x)]
        self.times = [t for t in times if isinstance(t, dict)]
        # Fire ILA, statement-only content: what a source OTHER than the statement records
        # -- the claim documents and the case record's own values (never a derived note,
        # a reconciliation finding or the policy wording, which can quote the statement or
        # name a fire-safety term) -- and, for About the Insured only, the policy schedule
        self.record_values = [_clean(str(v)) for v in (values if record_values is None
                                                       else record_values) if v]
        self.contract_text = "\n".join(_clean(t) for _, _, t in contract_passages if str(t or "").strip())
        self._t_index: Dict[str, Any] = {}

    def section_view(self, section: str) -> "Evidence":
        """This evidence with `section`'s own located passages added (fire_sections: the
        CONSTRUCTION / NEWSPAPER-POLICE passages of every active document, the policy schedule
        included) -- the same rules, read against what that section may write from. Itself when
        the section has none."""
        extra = [x for x in self.section_passages.get(section) or () if x not in self._args["passages"]]
        if not extra:
            return self
        if section not in self._views:
            kw = dict(self._args)
            self._views[section] = Evidence(list(kw.pop("passages")) + extra, **kw)
        return self._views[section]

    def name_supported(self, name: str) -> bool:
        """Every distinctive word of a proper name is written by a RELIABLE claim passage,
        a case value or the statement text (an OCR variant allowed) -- a passage of an
        unreliable transcription never supports a name."""
        from backend.rag.evidence_reconcile import _distinct_words, _word_seen
        if self._name_pool is None:
            # the case record's own values only: a derived field (the fact ledger, a note,
            # an earlier location field) can carry the unreliable document's own reading
            txt = "\n".join([t for d, _, t in self.passages if d not in self.unreliable_docs]
                            + list(self.record_values) + [t for _, _, t in self.testimony]
                            + list(self.statement_sentences) + [self.contract_text, self._name_extra])
            self._name_pool = set(re.findall(r"[a-z]{3,}", txt.lower())) - self.uncertain_words
        from backend.rag.incident_taxonomy import INSTITUTION_TYPES
        if INSTITUTION_TYPES.match(str(name or "").strip()):
            return True                  # a generic institution TYPE ('Forensic Science Laboratory'), no proper name
        return all(_word_seen(w, self._name_pool) for w in _distinct_words(name)
                   if w not in self.uncertain_words) and not any(
            w in self.uncertain_words for w in _distinct_words(name))

    def records(self, rx: "re.Pattern") -> bool:
        """True when a passage RECORDS the term: an occurrence that is not an option
        of a form's choice list ('Wet / Burnt / Choked with smoke') and is not a
        label answered N/A."""
        for m in rx.finditer(self.text):
            pre, post = self.text[max(0, m.start() - 4):m.start()], self.text[m.end():m.end() + 4]
            if "/" in pre or "/" in post:
                continue
            tail = self.text[m.end():m.end() + 40]
            if re.match(r"[^\n]{0,25}?(?:</td>\s*<td>|:|\|)\s*(?:n/?a|nil|none|no)\b", tail, re.I):
                continue
            ls, le = self.text.rfind("\n", 0, m.start()) + 1, self.text.find("\n", m.end())
            if _in_address(self.text[ls:le if le >= 0 else len(self.text)], m.start() - ls):
                continue             # a postal address (a letterhead) records no loss fact
            return True
        return False

    def where(self, rx: "re.Pattern") -> Optional[Dict[str, Any]]:
        """{document, page, excerpt} of the first claim-document passage that RECORDS
        the term (the `records` rule), or None."""
        return self._where(rx, self.passages)

    def where_testimony(self, rx: "re.Pattern") -> Optional[Dict[str, Any]]:
        return self._where(rx, self.testimony)

    def locate(self, claim: str, testimony: bool = False) -> Optional[Dict[str, Any]]:
        """{document, page, excerpt} where this claim's own date / time / figure is
        recorded: the verified statement first for an attributed claim, then the
        claim documents, then the case record. None when no location exists -- a
        location is never invented."""
        dates, times = set(dates_in(claim)), set(_times_in(claim))
        rest = _TIME_RE.sub(" ", _DATE_RE.sub(" ", claim))
        nums = {_num(m.group(0).rstrip(",.")) for m in _NUM_RE.finditer(rest)} - {None}
        pools = ([self.testimony] if testimony else []) + [
            self.passages, [("case record", None, v) for v in self.values]]
        tests = ((_DATE_RE, lambda g: bool(set(dates_in(g)) & dates)),
                 (_TIME_RE, lambda g: bool(set(_times_in(g)) & times)),
                 (_NUM_RE, lambda g: _num(g.rstrip(",.")) in nums))
        for pool in pools:
            for d, p, t in pool:
                for rx, ok in tests:
                    for m in rx.finditer(t):
                        if ok(m.group(0)):
                            return {"document": d, "page": p,
                                    "excerpt": _excerpt(t[max(0, m.start() - 60):m.end() + 60])}
        return None

    def label(self, doc: str) -> str:
        """The client-facing name of a document, by its classified TYPE."""
        from backend.rag.report_text import CLIENT_DOC_LABELS
        return CLIENT_DOC_LABELS.get(str(self.doc_types.get(doc) or "").upper(),
                                     "documents on record")

    @staticmethod
    def _where(rx: "re.Pattern", passages) -> Optional[Dict[str, Any]]:
        for d, p, t in passages:
            if Evidence([(d, p, t)]).records(rx):
                m = rx.search(t)
                return {"document": d, "page": p,
                        "excerpt": re.sub(r"\s+", " ", t[max(0, m.start() - 60):m.end() + 60]).strip()}
        return None


# A postal-address line: a number plus a street word (a letterhead, a risk address).
# Fail-closed: a loss fact printed inside an address line is not read as a finding.
_ADDRESS_LINE = re.compile(r"(?=.*\b\d+\b)(?=.*\b(?:road|street|marg|lane|nagar|sector|"
                           r"plot|near|opp\.?|hospital|colony|enclave|phase)\b)", re.I)
_STREET_WORD = re.compile(r"\b(?:road|street|marg|lane|nagar|sector|plot|near|opp\.?|hospital|"
                          r"colony|enclave|phase)\b", re.I)


def _in_address(line: str, pos: int) -> bool:
    """Is the term at `pos` part of a postal address? Decided on the SENTENCE that
    holds it, never the whole line: OCR prints a whole handwritten paragraph as one
    line, and one address inside it ('12, Station Road, near ...') used to disqualify
    every fact the paragraph records. A short sentence with a number and a street
    word is an address (a letterhead); in a long one only a term inside an address
    span is -- a number, the street word that follows it within a few words, and
    the locality words after it ('12, Station Road, near ...')."""
    from backend.rag.report_text import split_sentences
    cur = 0
    for sent in split_sentences(line):
        start = line.find(sent, cur)
        start = cur if start < 0 else start
        end = start + len(sent)
        cur = end
        if start <= pos < end or end >= len(line):
            if not _ADDRESS_LINE.search(sent):
                return False
            if len(sent.split()) <= 30:
                return True
            rel = pos - start
            for n in re.finditer(r"\b\d+[A-Za-z]?\b", sent):
                w = _STREET_WORD.search(sent, n.end(), n.end() + 30)
                if w and n.start() <= rel < w.end() + 40:
                    return True
            return False
    return bool(_ADDRESS_LINE.search(line))


def _clean(t: str) -> str:
    t = re.sub(r"<br\s*/?>", " ", str(t or ""), flags=re.I)
    t = re.sub(r"</t[dh]>\s*<t[dh][^>]*>", " : ", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t).replace("&amp;", "&")
    return re.sub(r"[ \t]+", " ", t)


_NUM_RE = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


def _num(s: str) -> Optional[float]:
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


# A numeric RANGE ('5 to 10 minutes', '5-10 mins', '5 से 10 मिनट'): never part of a date
# or an identifier. A sentence stating one needs the same range on record (Fire ILA).
_RANGE_RE = re.compile(r"(?<![\d/.,-])(\d+(?:\.\d+)?)\s*(?:-|–|—|to|से)\s*(\d+(?:\.\d+)?)(?![\d/.,-])"
                       r"(?=\s*(?:minutes?|mins?|hours?|hrs?|days?|seconds?|secs?|feet|ft|metres?|"
                       r"meters?|kms?|मिनट|घंटे|घंटा|दिन))", re.I)


def _ranges(text: str) -> set:
    return {(_num(m.group(1)), _num(m.group(2))) for m in _RANGE_RE.finditer(text or "")}


_UNIT_CANON_RE = (("km", r"kms?|kilomet(?:er|re)s?|किलोमीटर"), ("m", r"m|mtrs?|met(?:er|re)s?|मीटर"),
                  ("min", r"mins?|minutes?|मिनट"), ("h", r"hrs?|hours?|घंटे|घंटा"),
                  ("ft", r"ft|feet|foot|फीट"))
_UNIT_FIG_RE = re.compile(r"(?<![\d/.,-])(\d+(?:\.\d+)?)\s*(" + "|".join(
    rx for _, rx in _UNIT_CANON_RE) + r")(?![A-Za-z\u0900-\u097F])", re.I)


def _unit_figures(text: str) -> set:
    """{(value, unit)} of every distance / duration stated with its unit."""
    out = set()
    for m in _UNIT_FIG_RE.finditer(text or ""):
        u = next(c for c, rx in _UNIT_CANON_RE if re.fullmatch(rx, m.group(2), re.I))
        out.add((_num(m.group(1)), u))
    return out


def claim_figures(text: str) -> set:
    """The FIGURES a claim states, as values -- a time's ':00' minutes are not a figure
    of their own ('5:00 AM' states 5), and a citation ('(Annexure: 03-JIR.pdf)') states
    none."""
    t = re.sub(r"\(\s*annex(?:ure)?\b[^)]*\)", " ", str(text or ""), flags=re.I)
    return _numbers(re.sub(r"\b(\d{1,2})[:.]00\b", r"\1", t))


def _numbers(text: str) -> set:
    out = set()
    for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", text or ""):
        v = _num(m.group(0).rstrip(",."))
        if v is not None:
            out.add(v)
    return out


_UNIT_ALIASES = {"kg": "kg", "kgs": "kg", "kilogram": "kg", "kilograms": "kg",
                 "pcs": "pcs", "pc": "pcs", "piece": "pcs", "pieces": "pcs", "nos": "pcs",
                 "no": "pcs", "number": "pcs", "numbers": "pcs", "units": "unit", "unit": "unit",
                 "pkt": "pkt", "pkts": "pkt", "packet": "pkt", "packets": "pkt",
                 "pack": "pkt", "packs": "pkt", "pouch": "pouch", "pouches": "pouch",
                 "bag": "bag", "bags": "bag", "carton": "carton", "cartons": "carton",
                 "box": "box", "boxes": "box", "ltr": "l", "litre": "l", "litres": "l",
                 "l": "l", "mt": "t", "tonne": "t", "tonnes": "t", "ton": "t"}


def _unit(u: str) -> str:
    k = re.sub(r"[^a-z]", "", str(u or "").lower())
    return _UNIT_ALIASES.get(k, k)


def sum_quantities(quantities: Iterable[Tuple[float, str]]) -> Dict[str, float]:
    """Unit-aware aggregation: one total PER UNIT; unlike units are never added
    (20 packets + 124 pieces stays 20 pkt and 124 pcs, never 144 'units')."""
    out: Dict[str, float] = {}
    for q, u in quantities:
        uu = _unit(u)
        if uu:
            out[uu] = out.get(uu, 0.0) + float(q)
    return out


_DOC_GENERIC = {"card", "copy", "certificate", "form", "list", "of", "item", "items", "the",
                "a", "an", "and", "document", "documents", "details", "proof", "registration",
                "duly", "completed", "filled", "signed", "original", "required", "for", "bill",
                "s", "no", "pdf"}


def _doc_tokens(name: str) -> frozenset:
    words = re.findall(r"[a-z]+", str(name or "").lower())
    return frozenset(w for w in words if w not in _DOC_GENERIC and len(w) > 2)


# ── Sentences ───────────────────────────────────────────────────────────────
_LEAD_RE = re.compile(r"^(\s*(?:[•◦➤*\-]|\d+[.)])\s*)")


def _sentences(body: str) -> List[str]:
    # report_text's ONE splitter: never after 'No.' / 'Ltd.' / 'M/s.' / an initial
    from backend.rag.report_text import split_sentences
    return split_sentences(body)


def _balanced(s: str) -> bool:
    return s.count("(") == s.count(")") and s.count("“") == s.count("”")


# ── Rules ───────────────────────────────────────────────────────────────────
_NEG_RE = re.compile(
    r"\b(?:no|not|nor|without|never|absence\s+of|ruled\s+out)\b[^.;]{0,50}?\b"
    r"(evidence|signs?|traces?|indications?|forced|forcible|break[\s-]?in|malicious|"
    r"tamper\w*|third[\s-]?part(?:y|ies)|foul\s+play|sabotage|miscreants?)\b", re.I)
_NEG_NEAR = re.compile(r"\b(?:no|not|nil|none|without|never|absent)\b", re.I)

# PHYSICAL loss-adjusting conditions, by TERM: the evidence must record the term
# itself (its stem), never a neighbour that merely sounds plausible for the peril.
_PHYSICAL_RE = re.compile(
    r"\b(?:elevat\w*|raised\s+(?:platform|level|racks?|shelves|shelf)|pallets?|"
    r"(?:higher|upper)\s+(?:level|shelf|shelves|racks?)s?|"
    r"above\s+the\s+(?:water|flood)\s+level|stored\s+at\s+(?:a\s+)?height|"
    r"moisture(?:\s+penetration)?|seepage|damp(?:ness)?|mou?ld\w*|fung\w*|swell\w*|"
    r"swollen|segregat\w*|salvag\w*|dried|drying|sun[\s-]*dried|rust\w*|"
    r"deteriorat\w*|decompos\w*|rott\w*|spoil\w*)\b", re.I)
# PHYSICAL facts by CONCEPT: the evidence must record the same concept (any of its
# words). A building of "02 floors" is not a "ground-floor" shop; a flood is not
# "heavy rainfall"; stock listed as safe is not stock "stored separately".
_CONCEPTS = (
    ("weather", re.compile(r"\b(?:(?:heavy|incessant|torrential|continuous)\s+)?"
                           r"(?:rain\w*|downpour|cloud[\s-]?burst|monsoon|precipitation|"
                           r"thunderstorm|showers)\b", re.I)),
    ("floor_level", re.compile(r"\b(?:ground[\s-]*(?:floor|level)|first[\s-]*floor|"
                               r"(?:upper|lower|top|second|third)[\s-]+floor|basement|"
                               r"mezzanine|g\s*\+\s*\d|plinth(?:\s+level)?)\b", re.I)),
    ("floor_material", re.compile(r"\b(?:grout\w*|tiled|tiles|mosaic|marble|granite|"
                                  r"concrete|cement(?:ed)?|kota(?:\s+stone)?|vitrified|"
                                  r"earthen|kutcha|kachcha)\s+(?:floor\w*|surface)\b|"
                                  r"\bfloor(?:ing)?\s+(?:of|made\s+of|finished\s+with)\s+"
                                  r"(?:grout|tile|mosaic|marble|granite|concrete|cement|"
                                  r"kota|earth)\w*", re.I)),
    ("storage_arrangement", re.compile(r"\b(?:separately|kept\s+apart|isolated|"
                                       r"separate\s+(?:\w+\s+){0,2}(?:area|room|place|portion|"
                                       r"location|godown|store\w*)|stacked|on\s+(?:racks?|"
                                       r"shelves|shelf|pallets?)|in\s+(?:racks?|shelves))\b",
                                       re.I)),
)

_RECEIPT_RE = re.compile(
    r"\b(?:received|furnished|provided|submitted|collected|handed\s+over|produced|"
    r"made\s+available|obtained|verified|enclosed|shared)\b", re.I)
_DOC_WORD_RE = re.compile(r"\b(?:certificate|copy|copies|document|documents|bill|card|form|"
                          r"registration|proof|statement|list|lists|invoice|kyc)\b", re.I)
# A receipt verb that states NON-receipt: negated ("were not provided", "yet to be
# submitted") or still to come ("would be provided by email").
_NOT_RECEIVED_PRE = re.compile(r"(?:\b(?:not|never|yet\s+to(?:\s+be)?|no\s+longer)\b(?:\s+\w+){0,2}|"
                               r"\b(?:will|would|shall|to|may|might|could)\s+(?:be\s+)?(?:\w+\s+)?)\s*$",
                               re.I)


def _not_received(s: str) -> bool:
    """True when EVERY receipt verb in `s` is negated or prospective."""
    hits = list(_RECEIPT_RE.finditer(s))
    return bool(hits) and all(_NOT_RECEIVED_PRE.search(s[max(0, m.start() - 40):m.start()])
                              for m in hits)


# ── Fire ILA rules (Evidence.fire_ila) ───────────────────────────────────────
# NON-RECEIPT of a document is a recorded status, never an inference from a file
# the case does not hold: 'No fire service report has been furnished' needs that
# report on a recorded request list.
_FIRE_DOC_NOUN_RE = re.compile(r"\b(?:report|reports|record|records|documentation|documents?|certificates?|"
                               r"cop(?:y|ies)|bills?|invoices?|fir|statements?|lists?|proofs?|registers?|"
                               r"estimates?|quotations?|photographs?|panchnama|diary|entry)\b", re.I)
_NONE_FURNISHED_RE = re.compile(r"\bno\b[^.;]{0,140}?\b(?:has|have|had|was|were|is|are)\s+(?:yet\s+)?"
                                r"(?:been\s+)?(?:furnished|provided|submitted|received|produced|made\s+"
                                r"available|shared|obtained)\b", re.I)
_ABSENCE_DOC_RE = re.compile(r"\b(?:absence|lack|non[\s-]?(?:submission|receipt|availability|production))"
                             r"\s+of\b", re.I)
# A CAUSE conclusion: accidental / not deliberate is a finding a record must make.
_ACCIDENTAL_RE = re.compile(r"\baccidental\w*|\bby\s+accident\b|\baccident\s+in\s+nature\b|"
                            r"\bnot\s+(?:deliberate|intentional|wilful|willful)\b|\bno\s+foul\s+play\b", re.I)
_ACCIDENT_REC = re.compile(r"\baccident", re.I)
# DAMAGE DETAIL a generic 'damaged' / 'burnt' never establishes: the term itself
# must be recorded (charring is not burning, deformation is not damage).
_DAMAGE_DETAIL_RE = re.compile(r"\b(?:charr\w*|melt\w*|molten|deform\w*|buckl\w*|warp\w*|"
                               r"blister\w*|scorch\w*|soot\w*|smoke[\s-]*(?:stain\w*|damage\w*|affected|"
                               r"blacken\w*)|heat[\s-]*(?:damage\w*|exposure|affected|distort\w*|stress\w*)|"
                               r"internal\s+(?:component|wiring|circuit\w*|part)s?|"
                               r"(?:electrical|electronic)\s+(?:component|fitting|wiring|circuit)s?\s+"
                               r"(?:were\s+|was\s+)?(?:damaged|burnt|affected))\b", re.I)
# A SAME-DAY comparison names its reference event: alone it states nothing checkable.
_SAME_DAY_RE = re.compile(r"\b(?:on\s+)?the\s+same\s+(?:day|date|evening|night|morning|afternoon)\b|"
                          r"\bsame[\s-]day\b", re.I)


def _fire_doc_status(s: str, ev: "Evidence") -> Optional[str]:
    """The reason a NON-RECEIPT statement about a document is unsupported (Fire
    ILA): the case holds no record of that document being requested. None = no
    such statement, or a recorded request covers it."""
    neg = (_not_received(s) or _NONE_FURNISHED_RE.search(s) or _ABSENCE_DOC_RE.search(s))
    if not neg or not _FIRE_DOC_NOUN_RE.search(s):
        return None
    if _ABSENCE_DOC_RE.search(s) is None and not _RECEIPT_RE.search(s):
        return None
    low = _stems(re.findall(r"[a-z]+", s.lower()))
    for req in ev.requested:
        rq = _stems(req)
        if rq and (rq <= low or len(rq & low) >= 2):
            return None
    return ("DOCUMENT_STATUS_UNSUPPORTED (no record shows this document was requested; a file the "
            "case does not hold is not a document 'not furnished')")


# A figure written AS money: 'Rs. 2,40,000', 'INR 50000', '₹ 1,000', '2,40,000/-'.
_MONEY_RE = re.compile(r"(?:\brs\.?|\binr\b|₹)\s*(\d[\d,]*(?:\.\d+)?)|(\d[\d,]*(?:\.\d+)?)\s*/-", re.I)

_TIME_RE = re.compile(r"(?<![\d:.])\b(\d{1,2})[:.](\d{2})(?:[:.]\d{2})?\s*(?:hrs?|hours)?\s*(am|pm|a\.m\.|p\.m\.)?|"
                      r"(?<![\d:.])\b(\d{1,2})\s*(am|pm|a\.m\.|p\.m\.)", re.I)
# EVENTS: what a clause says HAPPENED at a time / on a date. One event is never
# another: noticed is not occurred, noticed is not intimated, the insurer's
# intimation is not the surveyor's appointment.
_INTIMATE_RE = re.compile(
    r"\bintimat\w*|\b(?:informed|notified|advised|apprised)\s+(?:the\s+)?(?:insurers?|"
    r"underwriters?|insurance\s+company)|\breported\s+(?:the\s+(?:loss|claim|incident)\s+)?"
    r"to\s+(?:the\s+)?(?:insurers?|insurance|underwriters?)|\b(?:lodged|registered)\s+"
    r"(?:a|the)\s+claim", re.I)
_TO_SURVEYOR_RE = re.compile(r"\bto\s+(?:us|the\s+surveyors?|our\s+office)\b", re.I)
_OCCUR_RE = re.compile(r"\b(?:occurred|commenced|started|began|broke\s+out|took\s+place|"
                       r"happened|erupted|struck)\b", re.I)
_DISCOVER_RE = re.compile(r"\b(?:noticed|discovered|observed|found|saw|came\s+to\s+know)\b",
                          re.I)
_IMMEDIATE_RE = re.compile(r"\b(?:immediately|promptly|forthwith|without\s+(?:any\s+)?delay|"
                           r"at\s+once|on\s+the\s+same\s+day|same[\s-]day|instantly)\b", re.I)
_IMMEDIATE_REC = re.compile(r"\b(?:immediately|promptly|forthwith|without\s+(?:any\s+)?delay|"
                            r"at\s+once|same[\s-]day|instantly)\b[^.\n]{0,80}(?:intimat|inform|"
                            r"notif|report)|(?:intimat|inform|notif|report)\w*[^.\n]{0,80}"
                            r"\b(?:immediately|promptly|forthwith|without\s+(?:any\s+)?delay|"
                            r"at\s+once|same[\s-]day|instantly)\b", re.I)
_PRECISE_RE = re.compile(r"\b(?:exactly|precisely|sharp)\b", re.I)
_TOTAL_RE = re.compile(r"\b(?:total(?:l?ing|led|s)?|aggregat\w*|altogether|in\s+all|"
                       r"sum\s+of|combined)\b\s*(?:of\s+|to\s+)?(?:rs\.?\s*|inr\s*)?"
                       r"(\d[\d,]*(?:\.\d+)?)", re.I)
# ATTRIBUTION: a clause that says whose account it is. Testimony supports a fact
# only while the report keeps it attributed.
_ATTRIB_RE = re.compile(r"\b(?:stated|states|according\s+to|as\s+per|reported(?:ly)?|"
                        r"informed\s+(?:us|that)|as\s+informed\s+by|told|claimed|mentioned|deposed|"
                        r"testif\w*|in\s+(?:her|his|their)\s+statement|said|recalled|"
                        r"explained|records\s+that|as\s+recorded)\b", re.I)

_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul",
                                            "aug", "sep", "oct", "nov", "dec"))}
_DATE_RE = re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b|"
                      r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|"
                      r"nov|dec)[a-z]*\.?,?\s+(\d{4})\b", re.I)


def dates_in(s: str) -> List[Tuple[int, int, int]]:
    """(year, month, day) of every dd-mm-yyyy / dd/mm/yyyy / '05 Oct 2026' date."""
    out = []
    for m in _DATE_RE.finditer(str(s or "")):
        try:
            if m.group(1):
                out.append((int(m.group(3)), int(m.group(2)), int(m.group(1))))
            else:
                out.append((int(m.group(6)), _MONTHS[m.group(5).lower()[:3]], int(m.group(4))))
        except (KeyError, ValueError):
            continue
    return out


def _norm_time(h: str, m: str, ap: str) -> Tuple[int, int]:
    hh, mm = int(h), int(m or 0)
    ap = (ap or "").lower().replace(".", "")
    if ap == "pm" and hh < 12:
        hh += 12
    if ap == "am" and hh == 12:
        hh = 0
    return hh, mm


def _times_in(s: str) -> List[Tuple[int, int]]:
    out = []
    for m in _TIME_RE.finditer(s or ""):
        if m.group(1):
            out.append(_norm_time(m.group(1), m.group(2), m.group(3)))
        else:
            out.append(_norm_time(m.group(4), "0", m.group(5)))
    return out


def _stems(words: Iterable[str]) -> set:
    return {w[:5] for w in words if w}


def _event_kind(s: str) -> str:
    """The event a clause times: insurer intimation, surveyor appointment, occurrence,
    discovery -- or '' when it names none."""
    if _INTIMATE_RE.search(s):
        return "surveyor" if _TO_SURVEYOR_RE.search(s) else "intimation"
    if re.search(r"\b(?:deputed|appointed|instructed|assigned)\b", s, re.I):
        return "surveyor"
    if _OCCUR_RE.search(s):
        return "occurrence"
    if _DISCOVER_RE.search(s):
        return "discovery"
    return ""


_KIND_TYPES = {"intimation": ("intimation_time_to_insurer",),
               "surveyor": ("intimation_time_to_surveyor",),
               "occurrence": ("loss_occurrence_time",),
               "discovery": ("loss_discovery_time", "witness_notice_time")}


def _excerpt(t: str, n: int = 160) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip()[:n]


# ── Statement-only content (Fire ILA) ────────────────────────────────────────
# A clause restating what ONLY the written statement records rests on the statement,
# whatever its figures: numbers are one signal, never the only one. It is found
# deterministically, two ways --
#   TERMS  two or more of its fact words -- not only place names -- recorded together
#          in ONE statement sentence and by no claim document / case-record value ('the
#          warehouse was filled with thick smoke' <- 'a large cloud of smoke was rising'
#          in the godown);
#   TIME   a clock time only the statement states ('at approximately 5:00 PM' <-
#          'approximately 5 o'clock').
# Such a clause stands only ATTRIBUTED to a statement that supports testimony
# (COMPLETE or verified); one known incomplete / unaccounted supports nothing, so the
# clause is withheld and recorded for review. A single shared word is never enough.
TESTIMONY_ONLY = "TESTIMONY_ONLY_UNVERIFIED"
TESTIMONY_UNATTRIBUTED = "TESTIMONY_UNATTRIBUTED"
TESTIMONY_ATTRIBUTED = "TESTIMONY_ATTRIBUTED"
# Words that state no fact of their own: function words, hedges, attribution /
# knowledge verbs, location verbs and report vocabulary.
_FACT_STOP = frozenset((
    "about", "above", "according", "across", "after", "again", "against", "along", "already",
    "also", "although", "among", "another", "approx", "approximately", "around", "away", "because",
    "been", "before", "being", "below", "between", "both", "came", "come", "comes", "could",
    "date", "dated", "days", "document", "documents", "does", "done", "during", "each",
    "either", "even", "every", "further", "furthermore", "given", "have", "having", "hence",
    "here", "however", "immediately", "informed", "insured", "insurer", "insurers", "into",
    "just", "know", "known", "later", "located", "made", "make", "many", "mentioned", "more",
    "most", "much", "near", "nearby", "nearly", "neither", "noted", "noticed", "observed",
    "only", "onto", "other", "over", "place", "placed", "premise", "premises", "record",
    "recorded", "records", "reportedly", "reported", "roughly", "said", "same", "seen",
    "several", "should", "shall", "since", "situated", "some", "such", "stated", "states",
    "statement", "still", "subsequently", "surveyor", "surveyors", "than", "that", "their",
    "them", "then", "there", "thereafter", "therefore", "these", "they", "this", "those",
    "through", "thus", "time", "told", "toward", "towards", "under", "until", "upon", "very",
    "were", "what", "when", "where", "whether", "which", "while", "whom", "whose", "will",
    "with", "within", "without", "would", "written", "found", "saw", "witnessed", "loss",
    "claim", "claimed", "from", "your", "yours", "ours", "theirs", "itself", "himself",
    "herself", "themselves", "myself", "ourselves", "might", "must", "cannot", "behind",
    "beside", "besides", "beyond", "down", "else", "enough", "ever", "except", "inside",
    "instead", "less", "like", "maybe", "never", "next", "none", "nothing", "once", "otherwise",
    "outside", "perhaps", "quite", "rather", "really", "something", "soon", "though", "till",
    "together", "unless", "whatever", "took", "take", "taken", "takes", "give", "gave", "gives",
    "getting", "gets"))
# Spelling variants of one fact word (premises: a godown IS a warehouse).
_TERM_SYNONYMS = {"godown": ("godown", "warehouse"), "warehouse": ("godown", "warehouse")}
# The case's PLACES name where something is, not what happened: two of them listed
# together ('my showroom, godown and outlet are rented') state no fact of the clause
# naming them, so a match needs at least one word that is not a place.
_PLACE_WORDS = frozenset(("godown", "warehouse", "store", "storeroom", "factory", "plant",
                          "showroom", "outlet", "shop", "office", "branch", "building", "workshop",
                          "unit", "site", "house", "shed", "room"))
_OCLOCK_RE = re.compile(r"\b(\d{1,2})\s*o['’]?\s*clock\b", re.I)
# OUR observation: never re-attributed to a statement ('According to the statement, we observed')
_OBS_PRED_RE = re.compile(r"\b(?:exhibit(?:ed|s|ing)|(?:was|were)\s+(?:also\s+|clearly\s+)?(?:evident|observed|noticed)|"
                          r"(?:was|were)\s+found\s+(?:damaged|with|to\s+be|that)|it\s+was\s+found\s+that|"
                          r"(?:clearly\s+)?visible\s+(?:damage|signs?|marks?)|inspected\s+during\s+our\s+survey|"
                          r"we\s+(?:\w+\s+){0,2}?(?:observed|noticed|found|saw|inspected|verified))\b", re.I)
_OUR_OBS_RE = re.compile(r"\bwe\s+(?:\w+\s+){0,2}?(?:observed|noticed|found|saw|inspected|verified|"
                         r"confirmed|recorded)\b|\bour\s+(?:\w+\s+){0,2}?(?:inspection|observation|"
                         r"survey|verification)\b", re.I)


def _singular(w: str) -> str:
    """The singular of a plural fact word, never shorter than four letters ('keys' stays)."""
    if len(w) > 5 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 5 and re.search(r"(?:ss|x|z|ch|sh)es$", w):
        return w[:-2]
    if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _tkey(w: str) -> str:
    """A spelling-insensitive key of a fact word: possessive, plural and British /
    American spelling folded, the first six letters (a word and its inflections share
    one: 'installed' / 'installation')."""
    w = re.sub(r"['’]s$", "", str(w or "").lower())
    w = _singular(w)
    w = re.sub(r"our$", "or", w)          # neighbour / neighbor
    w = re.sub(r"tre$", "ter", w)         # metre / meter
    return w[:6]


def _fact_words(text: str) -> List[str]:
    """The fact words of a clause, in order, once each (>= 4 letters, not _FACT_STOP)."""
    out = []
    for w in re.findall(r"[a-z]+(?:['’][a-z]+)?", str(text or "").lower()):
        w = re.sub(r"['’]s$", "", w)
        if len(w) >= 4 and w not in _FACT_STOP and w not in out:
            out.append(w)
    return out


def _key_index(text: str) -> Dict[str, set]:
    """{first four letters: {keys}} of every word of `text` -- a fast prefix lookup."""
    idx: Dict[str, set] = {}
    for w in re.findall(r"[a-z]+(?:['’][a-z]+)?", str(text or "").lower()):
        k = _tkey(w)
        if len(k) >= 4:
            idx.setdefault(k[:4], set()).add(k)
    return idx


def _has_word(idx: Dict[str, set], word: str) -> bool:
    """True when the indexed text holds `word` (or a synonym), inflection-insensitive:
    two keys match on their common prefix of at least four letters."""
    for alt in _TERM_SYNONYMS.get(_singular(word), (word,)):
        k = _tkey(alt)
        for c in idx.get(k[:4], ()):
            n = min(len(k), len(c))
            if n >= 4 and k[:n] == c[:n]:
                return True
    return False


def _clock_times(text: str) -> set:
    """Every clock time a text states: '5:00 PM', '17.00 hrs', and 'N o'clock' (either
    half of the day -- the statement's own words do not say which)."""
    out = set(_times_in(text))
    for m in _OCLOCK_RE.finditer(str(text or "")):
        h = int(m.group(1))
        out.update({(h % 24, 0)} | ({(h + 12, 0)} if h < 12 else set()))
    return out


def _t_sources(ev: "Evidence", section: str) -> Dict[str, Any]:
    """Cached per Evidence: the index of what the non-statement sources record, its
    clock times, and each statement sentence's index and times."""
    key = "about" if section in ABOUT_SECTIONS else "loss"
    hit = ev._t_index.get(key)
    if hit is None:
        other = "\n".join([ev.text] + ev.record_values + ([ev.contract_text] if key == "about" else []))
        hit = {"index": _key_index(other),
               "times": _clock_times(other) | {tuple(t.get("hm") or ()) for t in ev.times if t.get("hm")},
               "statement": [(st, _key_index(st), _clock_times(st)) for st in ev.statement_sentences]}
        ev._t_index[key] = hit
    return hit


def testimony_only(claim: str, ev: "Evidence", section: str = "") -> Optional[Dict[str, Any]]:
    """Fire ILA: {terms, times, statement} when `claim` restates what only the written
    statement on record records -- two or more of its fact words (not only place names)
    found together in ONE statement sentence and in no claim document / case-record
    value, or a clock time only the statement states. None otherwise (no statement, a
    non-Fire report, a single shared word). Pure; a claim with no figure is checked too."""
    if not ev.fire_ila or not ev.statement_sentences:
        return None
    src = _t_sources(ev, section)
    words = [w for w in _fact_words(claim) if not _has_word(src["index"], w)]
    times = [t for t in _times_in(claim) if t not in src["times"]]
    if not (words or times):
        return None
    best = None
    for st, idx, st_times in src["statement"]:
        hw = [w for w in words if _has_word(idx, w)]
        ht = [t for t in times if t in st_times]
        terms = len(hw) >= 2 and any(_singular(w) not in _PLACE_WORDS for w in hw)
        if (terms or ht) and (best is None or len(hw) + len(ht) > best[0]):
            best = (len(hw) + len(ht), hw, ht, st)
    if not best:
        return None
    return {"terms": best[1], "times": ["%02d:%02d" % t for t in best[2]], "statement": best[3]}


def _testimony_issue(s: str, ev: "Evidence", section: str, attributed: bool
                     ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """(statement-only content, the reason it does not stand as written). The reason is
    None when there is no such content, or when the clause keeps it attributed to a
    statement that supports testimony (COMPLETE or verified)."""
    tm = testimony_only(s, ev, section)
    if not tm:
        return None, None
    what = ", ".join(["'%s'" % w for w in tm["terms"]] + tm["times"])
    if not ev.testimony:
        return tm, ("%s (only the written statement on record records %s; its completeness is not "
                    "established, so it supports nothing)" % (TESTIMONY_ONLY, what))
    if attributed:
        return tm, None
    return tm, ("%s (only the written statement on record records %s; stated as an established fact)"
                % (TESTIMONY_UNATTRIBUTED, what))


_LOWER_FIRST = frozenset(("a", "an", "the", "upon", "on", "at", "in", "during", "after", "before",
                          "when", "while", "it", "this", "that", "these", "those", "there", "his",
                          "her", "their", "its", "some", "several", "many", "one", "two", "three",
                          "by", "from", "as", "following", "subsequently", "thereafter", "then"))


_DOUBLE_ATTR_RE = re.compile(r"According to the written statement on record,\s+the\s+(?:written\s+)?statement"
                             r"(?:\s+on\s+record)?\s+(?:further\s+|also\s+)?(?:records|states|mentions|notes)"
                             r"\s+that\s+", re.I)
_STMT_LEAD_RE = re.compile(r"(?:the\s+)?(?:written\s+)?statement(?:\s+on\s+record)?(?:\s+(?:dated|of)\s+[^,]{1,40})?"
                           r"\s+(?:further\s+|also\s+)?(?:records|states|mentions|notes|says|reports|indicates)"
                           r"(?P<that>\s+that)?\b", re.I)


def _attribute_to_statement(s: str) -> str:
    """'According to the written statement on record, ...' + the sentence -- '' when it
    already names a source or states OUR observation (never 'the statement says we saw')."""
    s = s.strip()
    if not s or _ATTR_LEAD.search(s[:60]) or _OUR_OBS_RE.search(s):
        return ""
    # already attributed in its own words ('The statement records that ...'): one
    # attribution, never 'According to the written statement on record, the statement records'
    own = _STMT_LEAD_RE.match(s)
    if own:
        rest = s[own.end():].strip()
        return ("According to the written statement on record, " + rest[:1].lower() + rest[1:]
                if rest and own.group("that") else s)
    first = re.match(r"[A-Za-z]+", s)
    if first and first.group(0).lower() in _LOWER_FIRST and s[1:2].islower():
        s = s[0].lower() + s[1:]
    return "According to the written statement on record, " + s


# ── CONSTRUCTION / NEWSPAPER-POLICE (Fire ILA): the section rules ──────────────
# Read against the section's own evidence (Evidence.section_view). Construction: every
# structural term is recorded; OUR observation ('during our inspection ...') only as our
# survey record records it; a feature's ABSENCE only where a record affirmatively records it
# (our survey record, when stated as observed); a measurement with its unit and its kind of
# area (built-up vs plot) as recorded; construction only -- never the business or the damage.
# Media / police: a reference number as a police record prints it; 'registered' only for a
# recorded registration; never 'proves / confirms / established'; never 'no FIR / not
# reported' unless recorded; the insured named by a news report only where its text does.
from backend.rag.fire_sections import CONSTRUCTION_KEY as _CONSTRUCTION, NEWS_KEY as _NEWS, WATER_KEY as _WATER
SECTION_RULE_KEYS = (_CONSTRUCTION, _NEWS)
from backend.rag.report_text import INCIDENT_SUBSECTION_LABELS as _INCIDENT_LABELS  # noqa: E402
# Sections about the INSURED itself (the about-view: the policy's own facts may support them, a
# document status never belongs in them): About the Insured, and the Bajaj General Fire FSR's
# Nature of Business.
ABOUT_SECTIONS = ("about_the_insured", "fsr_nature_of_business")
# The Bajaj General Fire FSR's own model-written sections (fire_fsr): checked by the same rules as
# the Fire sections; its other prose reuses the Fire keys above.
FIRE_FSR_PROSE_KEYS = ("fsr_nature_of_business", _WATER)
_C_TERMS = tuple((n, re.compile(rx, re.I)) for n, rx in (
    ("RCC", r"\bR\.?\s?C\.?\s?C\.?(?![a-z])|reinforced\s+(?:cement\s+)?concrete"),
    ("steel", r"\bsteel\b|\bM\.?\s?S\.?\s+(?:structure|frame\w*|truss\w*|columns?|sheds?|girders?)\b|\bPEB\b|"
              r"pre[\s-]?engineered"),
    ("sheet", r"\bsheet(?:s|ed|ing)?\b"), ("shed", r"\bsheds?\b"), ("truss", r"\btruss(?:es)?\b|\bpurlins?\b"),
    ("brick", r"\bbrick\w*|\bmasonry\b|\bblock\s*work\b"), ("concrete", r"\bconcrete\b"),
    ("kutcha", r"\bkutcha\b|\bkachcha\b|\bkacha\b|\bkuchha\b"), ("pucca", r"\bpucca\b|\bpukka\b|\bpakka\b"),
    ("temporary", r"\btemporary\b|\bmakeshift\b"),
    ("floors", r"\b[BLG]\s*\+\s*\d\b|\bG\s*\+\s*(?:\d|[IVX]{1,3})\b|\b(?:single|double|one|two|three|four|five|"
               r"six|\d{1,2})[\s-]*(?:stor(?:e)?(?:y|ys|ies|eys|ied))\b|\bmulti[\s-]?stor\w*"),
    ("basement", r"\bbasement\b"), ("mezzanine", r"\bmezzanine\b"), ("slab", r"\bslabs?\b"),
    ("tiles", r"\btiled\b|\btiles?\b"), ("thatch", r"\bthatch\w*"), ("timber", r"\btimber\b|\bwooden\b|\bbamboo\b"),
    ("polycarbonate", r"\bpolycarbonate\b"), ("asbestos", r"\basbestos\b|\bA\.?\s?C\.?\s+sheet"),
    ("GI", r"\bG\.?\s?I\.?\s+(?:sheet|roof)\w*|\bgalvani[sz]ed\b"), ("fibre", r"\bfib(?:re|er)\b|\bFRP\b"),
    ("tin", r"\btin\s+(?:sheet|roof|shed)\w*"), ("built-up area", r"\bbuilt[\s-]*up\b|\bcovered\s+area\b|\bplinth\s+area\b|"
                                                                r"\bcarpet\s+area\b"),
    ("plot area", r"\bplot\b|\bland\s+area\b")))
_C_STRUCTURAL_RE = re.compile(r"\b(?:construct\w*|structur\w*|buildings?|blocks?|floors?|stor(?:e)?y|stor(?:e)?ys|"
                              r"storied|stories|roof\w*|walls?|columns?|beams?|plinth|foundations?|built[\s-]*up|"
                              r"area|frame\w*|truss\w*|slabs?|sheet\w*|sheds?|annex\w*|extensions?|mezzanine|"
                              r"basement|kutcha|pucca|steel|brick\w*|masonry|concrete|R\.?\s?C\.?\s?C\.?)(?![a-z])",
                              re.I)
_C_BUSINESS_RE = re.compile(r"\b(?:manufactur\w*|engaged\s+in|business|trading|processing|production|machines?|"
                            r"machinery|equipment|stocks?|inventory|raw\s+materials?|finished\s+goods|products?|"
                            r"operations?|occupancy|dyeing|bleaching|printing|turnover)\b", re.I)
_C_DAMAGE_RE = re.compile(r"\b(?:damag\w*|broken|burnt|burned|charred|crack\w*|collaps\w*|destroy\w*|torn|"
                          r"dent(?:ed|s)?|gutted|blown\s+(?:off|away)|caved\s+in|fallen|leak\w*|punctur\w*|"
                          r"shatter\w*|smash\w*|hail\w*|storm\w*|flood\w*|inundat\w*|"
                          r"fire(?![\s-]?(?:resist\w*|proof|rated|retardant|walls?|safety|fighting|hydrants?|exits?|"
                          r"escapes?|alarms?|extinguish\w*|NOC)))\b", re.I)
# a negation -- never the abbreviation 'No.' of a number ('FIR No. 12' records a FIR)
_C_NEG_RE = re.compile(r"\b(?:no(?!\s*\.?\s*[:#-]?\s*\d)|not|nor|neither|without|never|nil|none|absent|"
                       r"absence\s+of|free\s+(?:from|of))\b", re.I)
_LEGAL_FORM = frozenset(("private", "limited", "company", "corporation", "industries", "enterprises", "llp"))
_C_OBS_RE = re.compile(r"\bduring\s+(?:our|the)\s+(?:physical\s+|site\s+)?(?:inspection|survey|visit)\b|"
                       r"\b(?:at\s+the\s+time\s+of|in\s+the\s+course\s+of)\s+(?:our|the)\s+(?:inspection|survey|visit)\b",
                       re.I)
# a measurement with its unit -- area or length -- and the unit family it belongs to
_C_MEASURE_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(sq\.?\s*(?:ft|feet)\b\.?|square\s+f(?:ee|oo)t\b|sqft\b|sft\b|ft2\b|"
    r"sq\.?\s*(?:m|mt|mtr|mtrs|metres?|meters?)\b\.?|square\s+met(?:er|re)s?\b|sqm\b|m2\b|"
    r"sq\.?\s*(?:yds?|yards?)\b\.?|square\s+yards?\b|acres?\b|hectares?\b|"
    r"(?:ft|feet|foot)\b\.?|(?:m|mtrs?|metres?|meters?)\b\.?)", re.I)
_C_FACTOR = {("sqm", "sqft"): 10.7639, ("sqft", "sqm"): 0.092903, ("m", "ft"): 3.28084, ("ft", "m"): 0.3048}
_C_BUILT_RE = re.compile(r"\b(?:built[\s-]*up|covered|plinth|carpet|floor|constructed|construction|super\s+built)\b",
                         re.I)
_C_LAND_RE = re.compile(r"\b(?:plot|land|site|campus|project|compound)\b", re.I)


def _c_unit(u: str) -> str:
    u = re.sub(r"[\s.]+", "", str(u or "").lower())
    if re.search(r"^(?:sq|square)", u) or u in ("sqft", "sft", "ft2", "sqm", "m2"):
        return ("sqft" if re.search(r"f(?:ee|oo)?t|sft", u) else "sqyd" if "y" in u else "sqm")
    if "acre" in u:
        return "acre"
    if "hect" in u:
        return "ha"
    return "ft" if re.search(r"f(?:ee|oo)?t", u) else "m"


def _c_measures(text: str) -> List[Tuple[float, str, int]]:
    """(value, unit family, position) of every measurement with its unit."""
    out = []
    for m in _C_MEASURE_RE.finditer(str(text or "")):
        v = _num(m.group(1))
        if v is not None:
            out.append((v, _c_unit(m.group(2)), m.start()))
    return out


def _c_area_kind(text: str, pos: int) -> str:
    """'built' / 'land' -- the label a measurement stands under (the words before it), or ''."""
    head = str(text or "")[max(0, pos - 70):pos]
    head = re.split(r"[.;]\s", head)[-1]
    b, l = list(_C_BUILT_RE.finditer(head)), list(_C_LAND_RE.finditer(head))
    if not (b or l):
        return ""
    return "built" if (b[-1].start() if b else -1) > (l[-1].start() if l else -1) else "land"


def _negated_terms(s: str) -> List[str]:
    """The construction terms a clause states as ABSENT ('no kutcha construction or temporary
    shed structures', 'free from kutcha construction')."""
    out = []
    for m in _C_NEG_RE.finditer(s):
        tail = re.split(r"[.;:]|\b(?:but|however|whereas|while)\b", s[m.end():m.end() + 90], maxsplit=1)[0]
        out += [n for n, rx in _C_TERMS if rx.search(tail) and n not in out]
    return out


def _records_absence(rx: "re.Pattern", pool: Sequence[Tuple[str, Optional[int], str]]) -> bool:
    """A passage records the feature as ABSENT: the term with a negation beside it ('Kutcha
    construction: Nil', 'No temporary structure was observed')."""
    for _d, _p, t in pool:
        for m in rx.finditer(t):
            if _C_NEG_RE.search(t[max(0, m.start() - 60):m.end() + 60]):
                return True
    return False


def _construction_rule(s: str, ev: "Evidence", attributed: bool) -> Optional[str]:
    # each sub-sentence on its own ('... 2,400 sq. m. During our inspection, ...' is two
    # statements the splitter keeps together after the unit's abbreviation)
    parts = [x for x in re.split(r"(?<=[.;])\s+(?=[A-Z])", s) if x.strip()]
    if len(parts) > 1:
        # A qualification of the preceding construction discrepancy adds no new
        # physical fact. Keep it only beside a validated structural description;
        # a free-standing generic sentence is still outside this section.
        qualification = re.compile(r"\s*(?:the|this)\s+(?:difference|discrepancy)\s+"
                                   r"(?:requires?|remains?\s+subject\s+to)\s+(?:verification|confirmation|review)[.!]?\s*$", re.I)
        structural = [x for x in parts if not qualification.fullmatch(x)]
        if structural and any(_C_STRUCTURAL_RE.search(x) for x in structural):
            return next((w for w in (_construction_rule(x, ev, attributed) for x in structural) if w), None)
        return "CONSTRUCTION_OFF_SCOPE (a qualification needs its construction context)"
    if not _C_STRUCTURAL_RE.search(s) or (_C_BUSINESS_RE.search(s) and not any(rx.search(s) for _, rx in _C_TERMS)):
        return "CONSTRUCTION_OFF_SCOPE (the construction section describes the premises' construction only)"
    if _C_DAMAGE_RE.search(s):
        return "CONSTRUCTION_DAMAGE_OFF_SCOPE (damage and the incident belong to Nature & Extent / Circumstances)"
    observed = bool(_C_OBS_RE.search(s) or _OUR_OBS_RE.search(s) or _OBS_PRED_RE.search(s)) and not attributed
    survey = [(d, p, t) for d, p, t in ev.passages if d in ev.survey_records]
    # an attributed statement fact ('the insured stated that the godown is a tin shed') rests on
    # the statement's own text, never on our observation
    pool = survey if observed else list(ev.passages) + (list(ev.testimony) if attributed else [])
    neg = _negated_terms(s)
    for name, rx in _C_TERMS:
        if not rx.search(s):
            continue
        if name in neg:
            if not _records_absence(rx, pool):
                return ("CONSTRUCTION_ABSENCE_UNSUPPORTED (%s: no %s affirmatively records its absence)"
                        % (name, "survey record of ours" if observed else "document"))
            continue
        if not any(rx.search(t) for _d, _p, t in pool):
            return ("CONSTRUCTION_OBSERVATION_UNSUPPORTED (%s: our survey record does not record it)" % name
                    if observed else "CONSTRUCTION_TERM_UNSUPPORTED (%s: no document records it)" % name)
    have = [(v, u, t, pos) for _d, _p, t in pool for v, u, pos in _c_measures(t)]
    said = _c_measures(s)
    for v, u, pos in said:
        if any(abs(v - hv) < 1e-6 and u == hu for hv, hu, _t, _p in have):
            kind = _c_area_kind(s, pos)
            kinds = {_c_area_kind(t, p) for hv, hu, t, p in have if abs(v - hv) < 1e-6 and u == hu} - {""}
            if kind and kinds and kind not in kinds:
                return ("CONSTRUCTION_AREA_KIND_MISMATCH (%g %s is recorded as a %s area, not a %s area)"
                        % (v, u, "/".join(sorted(kinds)), kind))
            continue
        # a conversion is printed only as DERIVED, beside the recorded figure it converts
        if re.search(r"\bderived\b", s[max(0, pos - 30):pos + 60], re.I) and any(
                abs(v - ov * _C_FACTOR.get((ou, u), 0)) <= 0.01 * v for ov, ou, op in said if op != pos):
            continue
        return ("CONSTRUCTION_MEASURE_UNSUPPORTED (%g %s - no %s records this measurement)"
                % (v, u, "survey record of ours" if observed else "document"))
    return None


_P_REF_RE = re.compile(r"\b(?:F\.?\s?I\.?\s?R\.?|e[\s-]?complaint|complaint|N\.?C\.?R\.?|G\.?\s?D\.?|D\.?\s?D\.?|diary|"
                       r"case|crime)\s*(?:No\.?|Number|#)?\s*[:.\-]?\s*([A-Z]{0,4}[\-/]?\d[\w/\-]*)", re.I)
_P_POLICE_RE = re.compile(r"\bF\.?\s?I\.?\s?R\.?(?![a-z])|first\s+information\s+report|\bpolice\b|\bcomplaint\b|"
                          r"\bN\.?C\.?R\.?\b|\bthana\b|\bdiary\b|थाना|पुलिस", re.I)
_P_REGISTERED_RE = re.compile(r"\bregist(?:ered|ration)\b", re.I)
_P_REG_EVIDENCE_RE = re.compile(r"\bregist\w*|\bF\.?\s?I\.?\s?R\.?\s*(?:No|number|#)|\bcase\s+(?:no|crime)|"
                                r"\bcrime\s+no|\bu/s\b|\bunder\s+sections?\s+\d|पंजीकृत|दर्ज", re.I)
_P_CONFIRM_RE = re.compile(r"\b(?:prov(?:e|es|ed|en|ing)|confirm(?:s|ed|ing|ation)?|establish(?:es|ed|ing)?|"
                           r"conclusive\w*|corroborat\w*|substantiat\w*|concluded|verif(?:y|ies|ied))\b", re.I)
_P_SOURCE_RE = re.compile(r"\b(?:news\w*|clipping|cutting|article|media|publication|report\w*|F\.?\s?I\.?\s?R\.?|"
                          r"complaint|police|investigation|fire\s*(?:brigade|service|station|officer)|panch\w*nama|"
                          r"tehsildar|patwari|authority|certificate)\b", re.I)
# INCIDENT REPORTING (FIRE-1): the fire brigade / service, its attendance, its own report, and an
# absence of it -- each only as a record on file states it
_P_FIRE_RE = re.compile(r"\bfire\s*(?:brigade|service|services|station|tenders?|engines?|officer|department)\b|"
                        r"\bdamkal\b|अग्निशमन|दमकल", re.I)
_P_ATTEND_RE = re.compile(r"\battend\w*|\barrived\b|\breached\b|\bdoused\b|\bextinguish\w*|\bcontrolled\b", re.I)
_P_FIRE_DOC_RE = re.compile(r"\b(?:report|certificate|occurrence|fire\s+call\s+(?:no|number|slip))\b", re.I)
_P_FIRE_ABSENT_RE = re.compile(r"\bno\s+fire\s*(?:brigade|service|tender)\w*|\bfire\s*(?:brigade|service|tenders?)\s+"
                               r"(?:was|were|had|has)\s+not\s+(?:been\s+)?(?:called|informed|intimated|summoned)|"
                               r"\bfire\s*(?:brigade|service|tenders?)\s+(?:did|could)\s+not\s+(?:attend|arrive|reach)|"
                               r"\bwithout\s+(?:the\s+)?(?:help|assistance|aid)\s+of\s+(?:the\s+)?fire\s*(?:brigade|service)",
                               re.I)
_P_NOT_FILED_RE = re.compile(r"\bno\s+(?:F\.?\s?I\.?\s?R\.?|police\s+(?:complaint|report|case)|complaint|newspaper|"
                             r"news|media)\b|\b(?:F\.?\s?I\.?\s?R\.?|complaint|police\s+report)\s+(?:was|has|had)\s+not\s+"
                             r"(?:been\s+)?(?:lodged|filed|registered|reported|made)|\bnot\s+(?:been\s+)?(?:reported|"
                             r"intimated)\s+to\s+(?:the\s+)?police\b|\bwithout\s+(?:any\s+)?(?:F\.?\s?I\.?\s?R|police)",
                             re.I)
_P_MEDIA_RE = re.compile(r"\b(?:news\w*|clipping|cutting|article|media|publication|published|paper)\b", re.I)
_P_NOT_NAMED_RE = re.compile(r"\b(?:does|did|do)\s+not\s+(?:name|mention|identify|refer)|\bwithout\s+(?:naming|"
                             r"identifying|mentioning)|\bnot\s+(?:expressly\s+)?(?:named|mentioned|identified)", re.I)


# '<subject> states / records / certifies ...': a subject naming an AUTHORITY's record needs a source on
# file that IS that authority's record (fire_sections source role) -- never a witness passage, a claim
# form or a survey report that mentions the authority
# the subject ENDS with a record noun (an optional printed reference in brackets after it)
_RECORD_SUBJECT_RE = re.compile(
    r"^\s*(?:The|A|An)\s+(?P<subj>[^.;:“”\"]{0,120}?\b(?:records?|reports?|certificates?|FIR|F\.I\.R\.?|entry|diary|"
    r"G\.?\s?D|D\.?\s?D|DDR|NCR|panch\w*nama|panchnama|memo|letter|communication|complaint|findings?)\b(?:\s*\([^)]{0,80}\))?)"
    r"\s+(?:states?|records?|reports?|certif(?:ies|y)|shows?|notes?|mentions?|confirms?|establish(?:es)?|"
    r"is\s+on\s+file)\b", re.I)


def _record_subject_rule(s: str, ev: "Evidence") -> Optional[str]:
    m = _RECORD_SUBJECT_RE.match(s)
    if not m:
        return None
    rest = s[m.end():]
    q = re.search(r"[“\"](.{6,600}?)[”\"]", rest)
    # an UNQUOTED paraphrase / summary ('records that X') is the record's content too: X must be
    # recorded by the SAME record unit that establishes the identity, never by another page
    content = None if q else re.sub(r"^\s*(?:that\b|:)?\s*", "", rest).strip()
    return _record_binding(m.group("subj"), q.group(1) if q else None, ev, content or None)


# FIRE-1 final correction -- RECORD IDENTITY. '<subject> states ...' stands only when ONE source
# record on file establishes everything the subject names: the authority role (fire_sections source
# role), the document kind it names (an OEM report is an OEM report, never a JIR), every proper
# name it uses (a Delhi FIR never stands as a 'Mumbai police FIR') and every reference it prints --
# and, for a quotation, the quoted words on that same record. Used by the verbatim shortcut AND the
# ordinary guard path.
_SUBJECT_KINDS = (
    (re.compile(r"\bO\.?E\.?M\b|\bmanufacturer\w*|\bservice\s+(?:engineer|report|cent(?:re|er))", re.I), (),
     re.compile(r"\bO\.?E\.?M\b|\bmanufacturer|\bservice\s+(?:engineer|report|cent(?:re|er))", re.I)),
    (re.compile(r"\bjoint\s+inspection|\bJ\.?I\.?R\b", re.I), ("JIR",), re.compile(r"\bjoint\s+inspection|\bJIR\b", re.I)),
    (re.compile(r"\bminutes\b|\bM\.?O\.?M\b", re.I), ("MOM",), re.compile(r"\bminutes\s+of\b|\bMOM\b", re.I)),
    (re.compile(r"\bclaim\s+form\b", re.I), ("CLAIM_FORM",), re.compile(r"\bclaim\s+form\b", re.I)),
    (re.compile(r"\bsurvey\s+report\b", re.I), ("SURVEY",), re.compile(r"\bsurvey\s+report\b", re.I)),
    (re.compile(r"\binvoice\b", re.I), ("INVOICE",), re.compile(r"\b(?:tax\s+)?invoice\b", re.I)),
    (re.compile(r"\bstatement\b|\baffidavit\b", re.I), ("STATEMENT", "DECLARATION"),
     re.compile(r"\bstatement\b|\baffidavit\b", re.I)),
)
# words a subject uses to NAME a kind of record, never an identity of its own
_GENERIC_SUBJECT_WORDS = {
    "the", "a", "an", "of", "its", "own", "record", "records", "report", "reports", "certificate", "entry", "diary",
    "memo", "letter", "communication", "complaint", "finding", "findings", "no", "number", "fire", "brigade",
    "service", "services", "station", "department", "officer", "tender", "tenders", "emergency", "police", "fir",
    "first", "information", "general", "daily", "local", "authority", "official", "inspector", "government",
    "panchanama", "panchnama", "oem", "manufacturer", "joint", "inspection", "minutes", "meeting", "claim", "form",
    "survey", "invoice", "statement", "affidavit", "news", "newspaper", "paper", "cutting", "clipping", "intimation"}


# FIRE-1 boundary correction -- a POLICE record's KIND is part of its identity: an FIR, a General
# Diary (GD), a Daily Diary (DD) entry, a DDR and an NCR are different records. The kind a subject
# names must be the kind the record's own head prints first (its title), never merely 'a police
# record'.
_POLICE_KINDS = (
    ("FIR", re.compile(r"\bF\.?\s?I\.?\s?R\b|\bfirst\s+information\s+report|प्राथमिकी", re.I)),
    ("GD", re.compile(r"\bG\.?\s?D\b(?!\.?\s?R\b)|\bgeneral\s+diary", re.I)),
    ("DDR", re.compile(r"\bD\.?\s?D\.?\s?R\b|\bdaily\s+diary\s+report", re.I)),
    ("DD", re.compile(r"\bD\.?\s?D\b(?!\.?\s?R\b)|\bdaily\s+diary(?!\s+report)", re.I)),
    ("NCR", re.compile(r"\bN\.?\s?C\.?\s?R\b|\bnon[\s-]?cogni[sz]able", re.I)),
)


def _police_kinds(text: str) -> List[str]:
    return [k for k, rx in _POLICE_KINDS if rx.search(text or "")]


def _record_police_kind(text: str) -> str:
    """The police record kind the text's HEAD prints first ('' when it prints none)."""
    head = str(text or "")[:300]
    hits = [(m.start(), k) for k, rx in _POLICE_KINDS for m in [rx.search(head)] if m]
    return min(hits)[1] if hits else ""


# a word that DESCRIBES a record without naming an identity ('the concerned police station's record')
_SUBJECT_MODIFIERS = {
    "concerned", "said", "relevant", "above", "aforesaid", "written", "registered", "available", "signed",
    "original", "copy", "jurisdictional", "nearest", "attending", "respective", "same", "this", "that",
    "such", "his", "her", "their", "our", "your", "issued", "on", "file", "in", "by", "for", "and", "dated",
    "gd", "dd", "ddr", "ncr", "e", "efir", "entry", "diary", "ps", "thana", "insured", "claimant", "witness",
    "owner", "surveyor", "surveyors", "repairer", "company", "site", "loss", "incident", "attendance", "occurrence",
    "call", "slip", "preliminary", "final", "initial", "detailed", "brief", "inquiry", "enquiry", "investigation",
    "spot", "case", "crime", "reference", "ref", "local", "station", "with"}
_REF_TOKEN_RE = re.compile(r"[A-Z0-9][A-Z0-9/\-.]*\d[A-Z0-9/\-]*", re.I)


def _ref_core(tok: str) -> str:
    """A printed reference without its record-kind prefix or trailing separators ('FIR/45/2026' ->
    '45/2026'); the digits and their separators are the identifier and stay whole."""
    t = str(tok or "").strip().strip(".-/").upper()
    core = re.sub(r"^(?:E[\-\s]?)?(?:F\.?I\.?R|G\.?D|D\.?D\.?R?|N\.?C\.?R|NO|REF)\.?[\-/.\s]+(?=\d)", "", t)
    return core if re.search(r"\d", core) else t


def _ref_tokens(text: str) -> set:
    return {_ref_core(m.group(0)) for m in _REF_TOKEN_RE.finditer(str(text or ""))}


# FIRE-1 acceptance correction -- ONE logical record establishes every identity component (kind,
# authority, name, reference, quoted words). Identity is never assembled from a whole document: a
# page is one record unit, and another page of the SAME document joins it only on deterministic
# evidence of the same record -- an explicit continuation mark at its head (printing no other
# record reference), or, with no record title of its own at its head, the same labelled record
# reference. A Delhi FIR on page 1 and a Mumbai FIR on page 2 stay two records (fail closed).
_UNIT_REF_RE = re.compile(r"\b(?:F\.?\s?I\.?\s?R|G\.?\s?D|D\.?\s?D\.?\s?R?|N\.?\s?C\.?\s?R|entry|case|crime|diary|report|"
                          r"certificate|call|occurrence)\s*(?:No\.?|Number|#)\s*[:.\-]?\s*([A-Z]{0,4}[\-/]?\d[\w/\-]*)", re.I)
_CONTINUATION_RE = re.compile(r"^\s*\(?\s*(?:contd|cont['’]?d|continued|continuation)\b", re.I)


def _record_units(ev: "Evidence") -> Dict[Tuple[str, str], Tuple[str, str]]:
    """{(document, page): (the record unit's text, the unit's first page text)}."""
    from backend.rag import fire_sections as _FS
    by_doc: Dict[str, List[Tuple[Any, str]]] = {}
    for d, p, t in ev.passages:
        by_doc.setdefault(d, []).append((p, str(t or "")))
    out: Dict[Tuple[str, str], Tuple[str, str]] = {}
    for d, pages in by_doc.items():
        pages.sort(key=lambda x: (_FS._page(x[0]) is None, _FS._page(x[0]) or 0))
        refs = [{_ref_core(m.group(1)) for m in _UNIT_REF_RE.finditer(t)} for _p, t in pages]
        group = list(range(len(pages)))
        for i in range(1, len(pages)):
            t = _FS._clean(pages[i][1]).lstrip()
            prev = [k for k in range(i) if group[k] == group[i - 1]]
            prev_refs = set().union(*(refs[k] for k in prev))
            if _CONTINUATION_RE.search(t) and refs[i] <= prev_refs:
                group[i] = group[i - 1]
                continue
            titled = any((m := rx.search(t[:200])) and m.start() <= 120 for _r, rx in _FS._ROLE_TITLES)
            same = next((k for k in range(i) if refs[i] and refs[i] == refs[k]), None)
            if not titled and same is not None:
                group[i] = group[same]
        for i, (p, _t) in enumerate(pages):
            members = [k for k in range(len(pages)) if group[k] == group[i]]
            out[(d, str(p))] = ("\n".join(pages[k][1] for k in members), _FS._clean(pages[members[0]][1]).lstrip())
    return out


# FIRE-1 semantic paraphrase grounding -- '<record> records that X' stands only when ONE sentence of
# that record states the PROPOSITION X: every content word of X (actor, action, object, qualifier)
# in that sentence, inflection aside (a closed list of irregular forms and of explicit equivalents,
# never a fuzzy synonym), every figure / date / clock time of X there too, and the SAME polarity
# (a negation governing the matched words on one side only is a contradiction). Word overlap with
# the record is never support. Deterministic, offline; fails closed.
_P_NEG_RE = re.compile(r"\b(?:not|no|never|none|nobody|nothing|neither|nor|without|unable|denied|denies|deny|"
                       r"cannot|can't|didn't|wasn't|weren't|isn't|aren't|hasn't|haven't|hadn't|couldn't|won't|"
                       r"wouldn't|don't|doesn't)\b|n['’]t\b", re.I)
_P_NUM_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split())}
# irregular forms of one verb / noun (never two different words)
_P_IRREGULAR = {"saw": "see", "seen": "see", "sees": "see", "heard": "hear", "burnt": "burn", "found": "find",
                "took": "take", "taken": "take", "gave": "give", "given": "give", "came": "come", "went": "go",
                "gone": "go", "caught": "catch", "fell": "fall", "fallen": "fall", "broke": "break",
                "broken": "break", "told": "tell", "said": "say", "made": "make", "spread": "spread",
                "began": "begin", "begun": "begin", "felt": "feel", "held": "hold", "kept": "keep",
                "left": "leave", "lost": "lose", "met": "meet", "ran": "run", "rose": "rise", "risen": "rise",
                "stood": "stand", "struck": "strike", "thrown": "throw", "threw": "throw", "wrote": "write",
                "written": "write", "men": "man", "women": "woman", "people": "person", "persons": "person"}
# explicit equivalents of ONE fact (closed list; anything else must be the same word)
_P_EQUIV = {"arriv": "reach", "electric": "electrical"}
_P_STOP = {"the", "a", "an", "and", "that", "this", "these", "those", "was", "were", "is", "are", "be", "been",
           "being", "has", "have", "had", "did", "does", "do", "it", "its", "he", "she", "they", "them", "his",
           "her", "their", "there", "which", "who", "whom", "of", "to", "at", "on", "in", "by", "for", "as",
           "also", "then", "hrs", "hours", "hour", "am", "pm", "approximately", "about", "around"}


def _p_stem(w: str) -> str:
    w = w.lower().strip("'’")
    w = _P_IRREGULAR.get(w, w)
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf) and not w.endswith("ss"):
            w = w[:-len(suf)]
            break
    w = w[:-1] if len(w) > 3 and w.endswith("e") else w
    w = re.sub(r"(.)\1$", r"\1", w) if len(w) > 3 else w          # 'stopp' (stopped) -> 'stop'
    return _P_EQUIV.get(w, w)


# FIRE-1 relation binding (2026-11-24) -- the words of a proposition must belong to ONE clause of the
# record and stand there in the SAME roles: ACTOR -> ACTION -> OBJECT / QUALIFIERS, polarity, figures.
# A source sentence is split into atomic clauses (';' ',' and / but / while / whereas / although /
# however / after / before / when / because, only where BOTH sides carry a finite verb), a reported-
# speech frame ('X told Y that Z', 'X stated that Z', 'Police recorded that Z') is two clauses: the
# speaker's act and the content Z, whose pronoun subject is the speaker (the ONLY pronoun resolved);
# a recipient ('the police' in 'told the police') is never Z's actor. A pronoun anywhere else, a
# passive with no 'by' agent, or a clause with no finite verb gives NO actor -- a claim naming an
# actor then fails closed. Deterministic, offline, no synonym list beyond the closed tables above.
_P_WORD_RE = re.compile(r"[A-Za-z]+(?:['’][a-z]+)?|\d[\d,:./-]*\d|\d|[,;:]")
_P_BOUND = {"and", "but", "while", "whilst", "whereas", "although", "though", "however", "after", "before",
            "when", "because", "whereupon"}
_P_AUX = {"was", "were", "is", "are", "am", "be", "been", "being", "had", "has", "have", "did", "does", "do",
          "will", "would", "could", "can", "may", "might", "shall", "should", "must"}
_P_BE = {"was", "were", "is", "are", "am", "be", "been", "being"}
_P_DET = {"the", "a", "an", "this", "that", "these", "those", "its", "his", "her", "their", "our", "my", "your",
          "each", "every", "any", "some", "no"}
_P_PREP = {"near", "from", "at", "in", "on", "of", "to", "with", "during", "inside", "outside", "behind", "under",
           "over", "into", "after", "before", "around"}
# a preposition that relates a complement to the action (never interchangeable with the object)
_P_ROLE_PREP = {"near", "from", "in", "inside", "within", "outside", "on", "onto", "upon", "under", "over", "behind",
                "beside", "at", "into", "through", "with", "to", "towards", "toward", "across", "along", "against",
                "around", "below", "above", "beneath", "during", "for", "off", "out"}
_P_PREP_EQ = {"inside": "in", "within": "in", "onto": "on", "upon": "on", "toward": "towards", "beneath": "under",
              "below": "under"}
_P_PRON = {"he", "she", "they", "it", "him", "her", "them", "i", "we", "who", "which", "whom"}
_P_NOT_VERB = {"insured", "hundred", "shed", "speed", "need", "seed", "feed", "accused", "deceased", "concerned",
               "aforesaid", "said"}
_P_PAST = {w for w, v in _P_IRREGULAR.items() if v not in ("man", "woman", "person")} | {"spoke", "spoken"}
_P_SPEECH = {_p_stem(w) for w in (
    "told tell tells informed informs stated states said says reported reports recorded records alleged alleges "
    "mentioned mentions deposed declared complained narrated submitted confirmed confirms certified certifies "
    "noted notes explained claimed admitted").split()}


def _p_norm(text: str) -> str:
    t = re.sub(r"\bNo\.?\s*(?=\d)", "number ", str(text or ""))          # 'FIR No. 245' is no negation
    t = re.sub(r"['’]s\b", "", t)                                        # possessive
    return re.sub(r"\b(" + "|".join(_P_NUM_WORDS) + r")\b", lambda m: _P_NUM_WORDS[m.group(1).lower()], t, flags=re.I)


def _p_verb_at(ws: List[str], i: int) -> Optional[Tuple[int, int, bool]]:
    """(first token of the verb group, the verb's token, passive) when a finite verb starts at i."""
    lw = ws[i].lower()
    if not lw[0].isalpha():
        return None
    if lw in _P_AUX:
        j = i + 1
        while j < len(ws) and _P_NEG_RE.fullmatch(ws[j]):
            j += 1
        while j < len(ws) and ws[j].lower() in _P_AUX:          # 'has been', 'did not have'
            j += 1
        if j < len(ws) and ws[j][0].isalpha() and ws[j].lower() not in _P_STOP and ws[j].lower() not in _P_DET:
            part = ws[j].lower().endswith("ed") or ws[j].lower() in _P_PAST
            return i, j, part and ws[j - 1].lower() in _P_BE
        return i, i, False                                      # a copula: 'the panel was in flames'
    if i and ws[i][0].isupper():
        return None                                             # a proper name mid-sentence
    if i and ws[i - 1].lower() in _P_DET:
        return None                                             # 'the insured', 'the burnt motor'
    if lw in _P_NOT_VERB:
        return None
    if lw in _P_PAST or (len(lw) > 4 and lw.endswith("ed")) or (lw.endswith("s") and _p_stem(lw) in _P_SPEECH):
        return i, i, False
    return None


def _p_first_verb(ws: List[str]) -> Optional[Tuple[int, int, bool]]:
    for i in range(len(ws)):
        v = _p_verb_at(ws, i)
        if v:
            return v
    return None


def _p_np(ws: List[str]) -> Tuple[Optional[set], Optional[str], bool]:
    """(content stems, head stem, is-a-pronoun) of a noun phrase; (None, None, ...) = no actor."""
    if ";" in ws or ":" in ws or "," in ws:
        ws = ws[max(k for k, w in enumerate(ws) if w in ",;:") + 1:]   # after a leading phrase
    words = [w for w in ws if w[0].isalpha()]
    content = [w for w in words if w.lower() not in _P_STOP and w.lower() not in _P_DET
               and w.lower() not in _P_PRON and not _P_NEG_RE.fullmatch(w)]
    if not content:
        return None, None, any(w.lower() in _P_PRON for w in words)
    stems = [_p_stem(w) for w in content]
    return set(stems), stems[-1], False


def _p_clauses(ws: List[str], speaker=None) -> List[Dict[str, Any]]:
    """The atomic clauses of one sentence's tokens (see above)."""
    cuts = [k for k, w in enumerate(ws) if w in ",;" or w.lower() in _P_BOUND]
    segs, start = [], 0
    for k in cuts + [len(ws)]:
        segs.append([start, k, ws[k].lower() if k < len(ws) else ""])
        start = k + 1
    merged: List[List[Any]] = []
    for seg in segs:                                            # a verbless segment joins its neighbour
        if seg[0] >= seg[1]:
            continue
        has_v = _p_first_verb(ws[seg[0]:seg[1]]) is not None
        if merged and (not has_v or not merged[-1][3]):
            merged[-1][1] = seg[1]
            merged[-1][3] = merged[-1][3] or has_v
        else:
            merged.append([seg[0], seg[1], seg[2], has_v])
    out: List[Dict[str, Any]] = []
    prev_agent = None
    for n, (a, b, _cut, _hv) in enumerate(merged):
        cw = ws[a:b]
        v = _p_first_verb(cw)
        if not v:
            out.append({"verb": None, "agent": None, "head": None, "words": cw, "obj": set(), "rels": []})
            continue
        g, vi, passive = v
        tail = cw[vi + 1:]
        inner = None
        if _p_stem(cw[vi]) in _P_SPEECH and "that" in [w.lower() for w in tail[:8]]:
            t = [w.lower() for w in tail].index("that")
            if _p_first_verb(tail[:t]) is None:
                inner, tail = tail[t + 1:], tail[:t]
        agent_ws = cw[:g]
        stems, head, pron = _p_np(agent_ws)
        if passive:
            by = [k for k, w in enumerate(tail) if w.lower() == "by"]
            patient = stems or set()
            end = len(tail)
            if by:                                              # 'by the witness' ends at a preposition
                end = next((k for k in range(by[0] + 2, len(tail)) if tail[k].lower() in _P_PREP
                            or not tail[k][0].isalnum()), len(tail))
            stems, head, pron = _p_np(tail[by[0] + 1:end]) if by else (None, None, False)
            rest = (tail[:by[0]] + tail[end:] if by else tail)
            obj, rels = _p_roles(rest)
            obj = patient | obj
        else:
            if stems is None and pron and speaker is not None and n == 0:
                stems, head, pron = speaker                     # 'X stated that HE saw ...'
            elif stems is None and not pron and not [w for w in agent_ws if w[0].isalpha()] and prev_agent:
                stems, head, pron = prev_agent                  # '... and called the police'
            lead = agent_ws[:max([k for k, w in enumerate(agent_ws) if w in ",;:"] or [-1]) + 1]
            obj, rels = _p_roles(tail)
            rels = _p_roles([w for w in lead if w[0].isalpha()], lead=True)[1] + rels
        verb = "be" if cw[vi].lower() in _P_AUX else _p_stem(cw[vi])
        if verb == "reach":                     # 'reached the premises' == 'arrived at the premises'
            obj = obj | set().union(*[x for pr, x in rels if pr == "at"])
            rels = [r for r in rels if r[0] != "at"]
        cl = {"verb": verb, "agent": stems, "head": head, "pronoun": pron and stems is None,
              "words": cw[:vi + 1] + tail, "obj": obj, "rels": rels}
        out.append(cl)
        prev_agent = (stems, head, False) if stems is not None else None
        if inner:
            sub = _p_clauses(inner, (stems, head, False) if stems is not None else None)
            out.extend(sub)
            # a coordinated continuation after the reported content ('... that the insured observed
            # smoke and SAW flames') belongs to the content's own actor, never to the speaker
            last = sub[-1] if sub else None
            prev_agent = (last["agent"], last["head"], False) if last and last.get("agent") is not None else None
    return out


def _p_roles(ws: List[str], lead: bool = False) -> Tuple[set, List[Tuple[str, set]]]:
    """(direct object stems, [(preposition, its complement stems)]) of the words after a verb: the
    words before the first material preposition are the object, each preposition owns the words up
    to the next one -- 'saw the guard near the panel' is object {guard}, ('near', {panel})."""
    obj: set = set()
    rels: List[Tuple[str, set]] = []
    cur = None
    for w in ws:
        lw = w.lower()
        if lw in _P_ROLE_PREP:
            cur = (_P_PREP_EQ.get(lw, lw), set())
            rels.append(cur)
            continue
        if not w[0].isalpha() or lw in _P_STOP or lw in _P_DET or lw in _P_PRON or lw in _P_BE or lw in _P_AUX                 or _P_NEG_RE.fullmatch(w):
            continue
        (cur[1] if cur is not None else obj).add(_p_stem(w))
    if lead and obj:
        rels.insert(0, ("", obj))
        obj = set()
    return obj, rels


def _p_props(text: str) -> List[Dict[str, Any]]:
    text = _p_norm(text)
    cls = _p_clauses(_P_WORD_RE.findall(text))
    for cl in cls:
        t = " ".join(cl.pop("words"))
        cl["neg"] = bool(_P_NEG_RE.search(t))
        cl["figs"], cl["dates"], cl["times"] = claim_figures(t), set(dates_in(t)), _clock_times(t)
        cl["all"] = (cl["agent"] or set()) | cl["obj"] | set().union(*[x for _p, x in cl["rels"]]) | ({cl["verb"]} if cl["verb"] else set()) | {
            _p_stem(w) for w in t.split() if w[0].isalpha() and w.lower() not in _P_STOP}
    return cls


def _p_supports(c: Dict[str, Any], s: Dict[str, Any]) -> bool:
    """Does source clause `s` state claim clause `c` -- same actor, action, object, polarity, figures?"""
    if c["neg"] != s["neg"] or not (c["figs"] <= s["figs"] and c["dates"] <= s["dates"] and c["times"] <= s["times"]):
        return False
    if c["verb"] is None:                       # a verbless claim: every word inside ONE clause
        need = {x for x in c["all"] if x not in _P_DET and x not in _P_PRON and not _P_NEG_RE.fullmatch(x)}
        return need <= s["all"]
    if c["verb"] != s["verb"] or c["pronoun"]:
        return False
    if c["agent"] is not None and (s["agent"] is None or c["head"] != s["head"] or not c["agent"] <= s["agent"]):
        return False
    if not c["obj"] <= s["obj"]:
        return False                            # the object must be the source's object, never its complement
    return all(not x or any(p == q and x <= y for q, y in s["rels"]) for p, x in c["rels"])


def supports_proposition(claim: str, record_text: str) -> bool:
    """True when ONE sentence of `record_text` states the proposition `claim`: every clause of the
    claim is stated by a clause of that sentence in the same roles (see above)."""
    from backend.rag.report_text import split_sentences
    claims = [c for c in _p_props(claim) if c["verb"] is not None or c["all"] or c["figs"]]
    if not claims:
        return True                       # the attribution states no proposition to check
    sents = [s for line in str(record_text or "").splitlines() for s in split_sentences(line) if s.strip()]
    for s in sents:
        src = _p_props(s)
        if all(any(_p_supports(c, x) for x in src) for c in claims):
            return True
    return False


def _record_binding(subject: str, quote: Optional[str], ev: "Evidence",
                    content: Optional[str] = None) -> Optional[str]:
    """None when one record on file establishes the subject's role, kind, names and references
    (and holds `quote`, when one is given, or records the paraphrased `content` -- `_text_records`
    over the record unit's own text); else the reason it does not."""
    subj = str(subject or "")
    need = _subject_roles(subj)
    kinds = [(types, head_rx) for rx, types, head_rx in _SUBJECT_KINDS if rx.search(subj)]
    pkinds = _police_kinds(re.sub(r"\([^)]*\)", " ", subj))
    # every word the subject uses to NAME an identity (a place / body / person), in ANY case -- not a
    # kind-of-record word or a describing word ('mumbai' / 'MUMBAI' / 'Mumbai' alike)
    names = [w for w in (re.sub(r"['’]s$", "", x) for x in re.findall(r"[^\W\d_][\w\-'’]*", re.sub(
             r"\([^)]*\)", " ", subj))) if len(w) >= 3 and w.lower() not in _GENERIC_SUBJECT_WORDS
             and w.lower() not in _SUBJECT_MODIFIERS]
    refs = [_ref_core(x) for x in _REF_TOKEN_RE.findall(subj)]
    if not (need or kinds or pkinds or names or refs):
        return None                       # the subject names no record identity
    norm = lambda t: re.sub(r"\s+", " ", str(t or "")).strip().lower()
    from backend.rag import fire_sections as _FS
    roles = _record_roles(ev)
    units = _record_units(ev)              # ONE record per unit -- never the whole document
    q = norm(quote) if quote else ""
    for d, p, t in ev.passages:
        unit, unit_head = units.get((d, str(p)), (str(t or ""), str(t or "")))
        if need and _FS.role_of(roles, d, p) not in need:
            continue
        if kinds:
            dtype = str(ev.doc_types.get(d) or "").upper()
            labels = " ".join(str(x) for x in (ev.doc_labels.get(d), ev.label(d), _FS.type_label(dtype)) if x)
            head = _FS._clean(t).lstrip()[:300]
            if not all(dtype in types or head_rx.search(labels) or head_rx.search(head) for types, head_rx in kinds):
                continue
        if pkinds:
            # the record's own kind: its page head's title, else its record unit's first page title
            own = _record_police_kind(_FS._clean(t).lstrip()) or _record_police_kind(unit_head)
            if own not in pkinds:
                continue                  # a GD / DD is never an FIR (and an FIR never a GD)
        whole = norm(unit)
        if any(not re.search(r"(?<!\w)" + re.escape(w.lower()) + r"(?!\w)", whole) for w in names):
            continue
        if refs and not set(refs) <= _ref_tokens(unit):
            continue                      # whole reference tokens only: 45/2026 is never 245/2026
        if q and q not in whole:
            continue
        if content and not supports_proposition(content, unit):
            continue                      # the record does not state THAT proposition
        return None
    what = "/".join(list(need or ()) + ["named-kind" for _ in kinds[:1]]) or "named"
    return ("RECORD_SOURCE_UNSUPPORTED (no %s record on file establishes the attribution%s)"
            % (what.replace("_", " "), " and its quoted words" if q else
               " and its recorded content" if content else ""))


# an AUTHORITY stated as the observer ('The police observed smoke'): the authority's own record must
# state that very observation, its actor included -- the insured's account is never the police's
_AUTH_ACTOR_RE = re.compile(
    r"^\s*(?:The\s+)?(?P<subj>(?:local\s+|jurisdictional\s+|attending\s+)?(?:police|fire\s*(?:brigade|services?|"
    r"station|department|officers?|tenders?|personnel))\b[^.,;:]{0,40}?)\s+(?:had\s+|has\s+)?(?:observed|found|"
    r"noticed|saw|detected|inspected|examined|discovered|witnessed)\b", re.I)


def _authority_actor_rule(s: str, ev: "Evidence") -> Optional[str]:
    m = _AUTH_ACTOR_RE.match(s)
    need = _subject_roles(m.group("subj")) if m else None
    if not need:
        return None
    from backend.rag import fire_sections as _FS
    roles, units = _record_roles(ev), _record_units(ev)
    if any(_FS.role_of(roles, d, p) in need and supports_proposition(s, units.get((d, str(p)), (t, ""))[0])
           for d, p, t in ev.passages):
        return None
    return "RECORD_SOURCE_UNSUPPORTED (no %s record on file states that observation)" % "/".join(need).replace("_", " ")


def _news_rule(s: str, ev: "Evidence") -> Optional[str]:
    why = _record_subject_rule(s, ev) or _authority_actor_rule(s, ev)
    if why:
        return why
    police = [t for _d, _p, t in ev.passages if _P_POLICE_RE.search(t)]
    for m in _P_REF_RE.finditer(s):
        tok = re.sub(r"[\s.]", "", m.group(1)).lower()
        if not any(_ref_core(tok) in _ref_tokens(t) for t in police):   # whole reference tokens
            return "POLICE_REFERENCE_UNSUPPORTED (%s - no police record on record prints it)" % m.group(1)
    if _P_REGISTERED_RE.search(s) and _P_POLICE_RE.search(s) and \
            not any(_P_REG_EVIDENCE_RE.search(t) for t in police):
        return "POLICE_REGISTRATION_UNSUPPORTED (no police record shows a registration)"
    cm = _P_CONFIRM_RE.search(s)
    if cm and re.search(r"\b(?:not|cannot|never|no)\b[^.;]{0,25}$", s[:cm.start()], re.I):
        cm = None                    # 'does not establish' states no confirmation
    if cm and _P_SOURCE_RE.search(s):
        stem = re.escape(cm.group(0).lower()[:6])
        if not any(re.search(r"\b" + stem, t, re.I) for _d, _p, t in ev.passages
                   if _P_POLICE_RE.search(t) or _P_MEDIA_RE.search(t)):
            return ("MEDIA_POLICE_CONFIRMATION_UNSUPPORTED ('%s' - a news report / police record shows what was "
                    "published / reported, not that it is established)" % cm.group(0))
    if _P_NOT_FILED_RE.search(s):
        word = re.compile(r"\b(?:F\.?\s?I\.?\s?R|police|complaint|news\w*|media)\b", re.I)
        if not _records_absence(word, ev.passages):
            return "POLICE_ABSENCE_UNSUPPORTED (no document records that no report was made)"
    if _P_FIRE_RE.search(s):
        fire = [t for _d, _p, t in ev.passages if _P_FIRE_RE.search(t)]
        if _P_FIRE_ABSENT_RE.search(s) and not any(_P_FIRE_ABSENT_RE.search(t) for _d, _p, t in ev.passages):
            return "FIRE_SERVICE_ABSENCE_UNSUPPORTED (no document records that the fire brigade was not involved)"
        if _P_ATTEND_RE.search(s) and not _P_FIRE_ABSENT_RE.search(s) and \
                not any(_P_ATTEND_RE.search(t) for t in fire):
            return "FIRE_SERVICE_ATTENDANCE_UNSUPPORTED (no record on file states the fire brigade's attendance)"
        if re.search(r"\b(?:fire\s*(?:brigade|service)\w*|fire\s+station)['’]?s?\s+(?:own\s+)?(?:report|certificate)\b|"
                     r"\b(?:report|certificate)\s+(?:issued\s+)?(?:by|of|from)\s+(?:the\s+)?fire\s*(?:brigade|service|station)",
                     s, re.I) and not any(_P_FIRE_DOC_RE.search(t) for t in fire):
            return "FIRE_SERVICE_REPORT_UNSUPPORTED (no fire brigade report / certificate is on file)"
    if ev.insured_name and _P_MEDIA_RE.search(s) and not _P_NOT_NAMED_RE.search(s):
        from backend.rag.evidence_reconcile import _distinct_words
        words = [w for w in _distinct_words(ev.insured_name) if len(w) >= 4 and w not in _LEGAL_FORM]
        low = s.lower()
        if words and any(re.search(r"\b" + re.escape(w), low) for w in words):
            from backend.rag.fire_sections import _MEDIA_RE as _FS_MEDIA
            media = " ".join(t for _d, _p, t in ev.passages if _FS_MEDIA.search(t) and not _P_POLICE_RE.search(t)).lower()
            if media and not all(re.search(r"\b" + re.escape(w), media) for w in words if re.search(
                    r"\b" + re.escape(w), low)):
                return "MEDIA_PREMISES_UNSUPPORTED (the news report on record does not name the insured)"
    return None


_RECORD_QUOTE_RE = re.compile(r"^\s*(?:The|A)\s[^“”\"]{3,90}?\sstates:\s*[“\"](.{12,600})[”\"]\s*$")


def _verbatim_record_quote(body: str, ev: "Evidence") -> bool:
    """INCIDENT REPORTING: the whole line is ONE attributed quotation ('The fire brigade's record
    (Fire Report No. X) states: "..."') whose quoted words a located passage prints word for word
    (spacing / case aside) and whose subject names no figure the passage lacks."""
    m = _RECORD_QUOTE_RE.match(str(body or ""))
    if not m:
        return False
    norm = lambda t: re.sub(r"\s+", " ", str(t or "")).strip().lower()
    q = norm(m.group(1))
    head = body[:m.start(1)]
    if _P_CONFIRM_RE.search(head) or _P_FIRE_ABSENT_RE.search(head) or _P_NOT_FILED_RE.search(head):
        return False                 # the attribution itself asserts nothing
    if _record_binding(re.sub(r"\s+states:\s*[“\"]?\s*$", "", head), m.group(1), ev):
        return False                 # no ONE record establishes the named identity and holds the words
    from backend.rag import fire_sections as _FS
    roles = _record_roles(ev)
    refs = {_ref_core(x) for x in _REF_TOKEN_RE.findall(head)}
    units = _record_units(ev)
    for d, p, t in ev.passages:
        unit = units.get((d, str(p)), (str(t or ""), ""))[0]
        nt = norm(unit)
        if not (q and q in nt and refs <= _ref_tokens(unit)):
            continue
        # the quote must come from the SAME record the attribution names: the subject's authority
        # is that passage's own source role, or the subject names that document's kind
        role = _FS.role_of(roles, d, p)
        need = _subject_roles(head)
        if need is not None:
            if role in need:
                return True
            continue
        labels = {str(x).lower() for x in (ev.doc_labels.get(d), ev.label(d), _FS.type_label(ev.doc_types.get(d)))
                  if x and x != "documents on record"}
        if any(lb in head.lower() for lb in labels):
            return True
        if _INTIMATION_SUBJECT_RE.search(head) and _FS.classify_record(
                {"quote": m.group(1), "source_role": role}) == "fire_service_intimation":
            return True
    return False


# the authority an attribution's SUBJECT names -> the source roles that may be quoted under it
# (fire_sections.OFFICIAL_ROLES); None = the subject names no authority (a document / an intimation)
_INTIMATION_SUBJECT_RE = re.compile(r"^\s*The\s+record\s+of\s+the\s+intimation\s+to\s+the\s+fire\s+brigade\b", re.I)
_SUBJECT_ROLES = (
    (re.compile(r"\bpanch\s*a?\s*nama\b|\bpanchnama\b", re.I), ("panchanama", "police", "local_authority")),
    (re.compile(r"\bF\.?\s?I\.?\s?R\b|\bpolice\b|\bthana\b|\bG\.?\s?D\.?\b(?:\s*entry)?|\bDDR\b|\bD\.?\s?D\.?\s+entry|"
                r"\bD\.?\s?D\b(?!\.?\s?R\b)|\bN\.?C\.?R\b|\bgeneral\s+diary|\bdaily\s+diary", re.I), ("police",)),
    (re.compile(r"\bfire\s*(?:brigade|services?|station|department|officer|tenders?)|\bfire\s+report|"
                r"\bfire\s*(?:&|and)\s*emergency", re.I), ("fire_service",)),
    (re.compile(r"\blocal\s+authority|\btehsildar|\btahsildar|\bpatwari|\blekhpal|\btalathi|\bsarpanch|"
                r"\bgram\s+panchayat|\bmunicipal|\bnagar\s+(?:nigam|palika)|\bcollector|\bS\.?D\.?M\b", re.I),
     ("local_authority",)),
    (re.compile(r"\bofficial\b|\binspector\b|\bauthority\b|\bgovernment\b", re.I), ("other_official",)),
)


def _subject_roles(head: str) -> Optional[Tuple[str, ...]]:
    if _INTIMATION_SUBJECT_RE.search(head):
        return None
    for rx, roles in _SUBJECT_ROLES:
        if rx.search(head):
            return roles
    return None


def _record_roles(ev: "Evidence") -> Dict[str, Any]:
    """The source role of every (document, page) the evidence holds (fire_sections.roles_from_pages,
    the longest text of each page -- a whole page carries its own head)."""
    if getattr(ev, "_fs_roles", None) is None:
        from backend.rag import fire_sections as _FS
        best: Dict[Tuple[str, Any], str] = {}
        for d, p, t in ev.passages:
            if len(str(t or "")) > len(best.get((d, p), "")):
                best[(d, p)] = str(t or "")
        pages: Dict[str, List[Tuple[Any, str]]] = {}
        for (d, p), t in best.items():
            pages.setdefault(d, []).append((p, t))
        ev._fs_roles = _FS.roles_from_pages(pages, ev.doc_types)
    return ev._fs_roles


def _section_rule(s: str, ev: "Evidence", section: str, attributed: bool) -> Optional[str]:
    """The reason a CONSTRUCTION / NEWSPAPER-POLICE claim does not stand, or None. Every proper
    name it states is written by the evidence (always, in these sections)."""
    for nm in _proper_names(s):
        if not ev.name_supported(nm):
            return "PROPER_NAME_UNSUPPORTED (%s)" % nm
    return (_construction_rule(s, ev, attributed) if section == _CONSTRUCTION else
            _news_rule(s, ev) if section == _NEWS else None)


def _findings(s: str, ev: "Evidence", perils: set, section: str, ctx_attrib: bool = False
              ) -> Tuple[List[str], List[Dict[str, Any]], Optional[str]]:
    """(claim types, support sources, reason) of ONE claim. The reason is the first
    rule the claim fails (None = every material part supported). A material part is
    supported by the passage recording that very term / figure / event -- never by
    word overlap with the sentence."""
    types: List[str] = []
    srcs: List[Dict[str, Any]] = []
    attributed = ctx_attrib or bool(_ATTRIB_RE.search(s))
    testimony = [False]

    def need(kind: str, rx: "re.Pattern") -> bool:
        hit = ev.where(rx)
        if hit:
            srcs.append(dict(hit, claim=kind))
            return True
        hit = ev.where_testimony(rx)
        if hit and attributed:
            testimony[0] = True
            srcs.append(dict(hit, claim=kind, testimony=True))
            return True
        return False

    # Fire ILA, CONSTRUCTION / NEWSPAPER-POLICE: the section's own rules first
    if ev.fire_ila and section in SECTION_RULE_KEYS:
        why_s = _section_rule(s, ev, section, attributed)
        if why_s:
            types.append("section")
            return types, srcs, why_s
        # a conversion the section rule verified as DERIVED is not a figure of the record
        s = re.sub(r"\(\s*derived\b[^)]*\)", " ", s, flags=re.I)
    # Fire ILA, a case holding an UNRELIABLE transcription: a PROPER NAME (place, person,
    # organisation) only as a reliable source writes it -- never an OCR garble of
    # handwriting the model 'repaired' into a name
    if ev.fire_ila and (ev.unreliable_docs or ev.uncertain_words):
        for nm in _proper_names(s):
            if not ev.name_supported(nm):
                types.append("name")
                return types, srcs, "PROPER_NAME_UNSUPPORTED (%s)" % nm
    # Fire ILA: OUR observation ('we inspected', 'exhibited', 'was evident') only where a
    # survey record of ours exists (our_survey_records): an insured's damage list, a mail
    # or a statement is its author's record, never our finding -- in every Fire case, not
    # only one holding an unreliable transcription
    if ev.fire_ila and _OBS_PRED_RE.search(s) and not attributed and not ev.survey_records:
        types.append("observation")
        return types, srcs, "OBSERVATION_UNSUPPORTED (no reliable survey record of ours records it)"

    # PERIL language of a peril the loss is not
    if perils:
        for p, rx in _PERIL_LANGUAGE.items():
            if p in perils or (p == "flood" and "water_damage" in perils):
                continue
            if rx.search(s):
                types.append("peril")
                if not need("peril", rx):
                    return types, srcs, "PERIL_LANGUAGE_UNSUPPORTED (%s term in a %s loss)" % (
                        p, "/".join(sorted(perils)))
        if perils <= {"burglary"} and _PHYSICAL_DAMAGE_RE.search(s):
            types.append("peril")
            if not need("peril", _PHYSICAL_DAMAGE_RE):
                return types, srcs, "PERIL_LANGUAGE_UNSUPPORTED (physical damage in a theft loss)"
    # NEGATIVE finding nobody recorded
    m = _NEG_RE.search(s)
    if m:
        types.append("negative")
        key = m.group(1).lower()
        obj = re.findall(r"[a-z]{4,}", s[m.end():m.end() + 40].lower())[:2]
        words = [w for w in ([key] if key not in ("evidence", "sign", "signs", "trace",
                                                    "traces", "indication", "indications")
                             else []) + obj if w]
        found = None
        for w in words:
            for d, p, t in ev.passages:
                for hit in re.finditer(re.escape(w[:6]), t, re.I):
                    win = t[max(0, hit.start() - 60):hit.end() + 60]
                    if _NEG_NEAR.search(win):
                        found = {"document": d, "page": p, "excerpt": _excerpt(win)}
                        break
                if found:
                    break
            if found:
                break
        if not found:
            return types, srcs, "NEGATIVE_FINDING_UNSUPPORTED"
        srcs.append(dict(found, claim="negative"))
    # NUMBERS: every figure in the evidence; a TOTAL a total the evidence prints
    # or a same-unit sum of its own quantities (DERIVED)
    for tm in _TOTAL_RE.finditer(s):
        n = _num(tm.group(1))
        if n is None:
            continue
        types.append("total")
        printed = any(_num(x.group(1)) == n for x in re.finditer(
            r"\btotal\b[^\n\d]{0,40}?(\d[\d,]*(?:\.\d+)?)", ev.all_text, re.I))
        summed = n in set(sum_quantities(ev.quantities).values())
        if not (printed or summed):
            return types, srcs, ("TOTAL_UNSUPPORTED (%s is not a total the documents print or a "
                                 "same-unit sum)" % tm.group(1))
        if summed and not printed:
            srcs.append({"claim": "total", "derived": "same-unit sum of the item quantities"})
    # an AMOUNT read only from a scanned page and stated by no other source is not
    # printed as a definite figure until the surveyor confirms it
    for mm in _MONEY_RE.finditer(s):
        v = _num((mm.group(1) or mm.group(2) or "").rstrip(",."))
        if v is not None and int(round(v)) in ev.unverified_amounts:
            types.append("amount")
            return types, srcs, ("AMOUNT_UNVERIFIED (%s is read only from a scanned page and no "
                                 "other source states it)" % mm.group(0).strip())
    # an EVENT DATE the documents state differently: no reading is stated as fact;
    # a dispute is never resolved here
    if ev.event_conflicts:
        # the date each clause's EVENT governs (evidence_reconcile.clause_events, the
        # association the reconciliation itself read) -- never every date in the
        # sentence: 'the note dated X records that it arrived on Y' dates the arrival Y
        from backend.rag.evidence_reconcile import clause_events
        for evt, d, _t in clause_events(s):
            c = ev.event_conflicts.get(evt) or {}
            dated = {r["date"]: len(r.get("docs") or []) for r in c.get("readings") or []}
            if d not in dated:
                continue
            types.append("event:" + evt.lower())
            # every reading of a date the documents disagree on is disputed -- a
            # stored record from an older rule that 'corroborated' one is no different
            if len(dated) >= 2:
                return types, srcs, ("EVENT_DATE_DISPUTED (the documents state different %s "
                                     "dates - requires confirmation)" % evt.lower())
    for nm in _NUM_RE.finditer(s):
        v = _num(nm.group(0).rstrip(",."))
        if v is None:
            continue
        if "number" not in types:
            types.append("number")
        if v in ev.numbers:
            continue
        if v in ev.testimony_numbers and attributed:
            testimony[0] = True
            continue
        return types, srcs, "NUMBER_UNSUPPORTED (%s)" % nm.group(0)
    if ev.fire_ila:
        # a RANGE is one figure: '5 to 10 minutes' needs that range on record, never a
        # 5 and a 10 found apart (one document's '10, 15 minutes', another's '5')
        for rm in _RANGE_RE.finditer(s):
            key = (_num(rm.group(1)), _num(rm.group(2)))
            if key in ev.ranges:
                continue
            if key in ev.testimony_ranges and attributed:
                testimony[0] = True
                continue
            types.append("number")
            return types, srcs, ("RANGE_UNSUPPORTED (%s - no document on record states this range)"
                                 % rm.group(0).strip())
        # a distance / duration is a figure WITH its unit: '100 metres' needs 100 metres on
        # record, never a 100 that is an amount or a count somewhere else
        for key in sorted(_unit_figures(s)):
            if key in ev.unit_figures:
                continue
            if key in ev.testimony_unit_figures and attributed:
                testimony[0] = True
                continue
            types.append("number")
            return types, srcs, ("QUANTITY_UNSUPPORTED (%g %s - no document on record states it)" % key)
    # PHYSICAL conditions nobody recorded -- by term, then by concept
    for pm in _PHYSICAL_RE.finditer(s):
        types.append("physical")
        if not need("physical", re.compile(re.escape(pm.group(0)[:6]), re.I)):
            return types, srcs, "PHYSICAL_CONDITION_UNSUPPORTED (%s)" % pm.group(0)
    for name, rx in _CONCEPTS:
        pm = rx.search(s)
        if pm:
            types.append("physical:" + name)
            # weather is one concept (rain / downpour / monsoon); a floor, a floor
            # material or a storage arrangement is the SAME term (an address's
            # 'C Block Basement' never makes a shop a basement shop)
            if name != "weather":
                rx = re.compile(r"\b" + r"[\s-]*".join(
                    re.escape(w) for w in re.split(r"[\s-]+", pm.group(0).strip())) + r"\b", re.I)
            if not need(name, rx):
                return types, srcs, "PHYSICAL_CONDITION_UNSUPPORTED (%s: %s)" % (name, pm.group(0))
    if ev.fire_ila:
        # A technical term in an uncertain or negated source is not evidence
        # for a confirmed cause. Policy wording is absent from ev.passages.
        technical = re.compile(r"short[\s-]*circuit\w*|electrical\s+(?:fault|failure)|\barcing\b|over[\s-]?heat\w*", re.I)
        causal = re.compile(r"\b(?:caused\s+by|due\s+to|resulted\s+from|confirmed|established|determined)\b", re.I)
        uncertain = re.compile(r"\b(?:not|no|possible|possibly|suspected|suspect|unconfirmed|uncertain|may|might|reported|reportedly)\b", re.I)
        if technical.search(s) and causal.search(s) and not uncertain.search(s):
            for term in technical.finditer(s):
                term_rx = re.compile(re.escape(term.group()).replace(r"\ ", r"\s+"), re.I)
                supported = any(term_rx.search(source_sentence) and not uncertain.search(source_sentence)
                    and (causal.search(source_sentence) or re.search(r"\bcause(?:\s+of\s+(?:loss|fire))?\s*[:\-]", source_sentence, re.I))
                    for _doc, _page, body in ev.passages for source_sentence in _sentences(body))
                if not supported:
                    types.append("cause")
                    return types, srcs, "CAUSE_CONFIRMATION_UNSUPPORTED (uncertain or negated source terms do not establish %s)" % term.group()
        # the insured's / a witness's account of a document stays theirs (attributed)
        why_doc = None if attributed else _fire_doc_status(s, ev)
        if why_doc:
            types.append("document_status")
            return types, srcs, why_doc
        if _ACCIDENTAL_RE.search(s):
            types.append("cause")
            if not need("cause", _ACCIDENT_REC):
                return types, srcs, ("CAUSE_CONCLUSION_UNSUPPORTED (no claim document records an "
                                     "accidental / non-deliberate cause)")
        for dm in _DAMAGE_DETAIL_RE.finditer(s):
            types.append("damage_detail")
            words = re.findall(r"[a-z]+", dm.group(0).lower())
            rx = re.compile(r"\b" + re.escape(words[0][:5]) + (
                r"\w*\W+(?:\w+\W+){0,3}?" + re.escape(words[1][:5]) if len(words) > 1 else ""), re.I)
            if not need("damage_detail", rx):
                return types, srcs, ("DAMAGE_DETAIL_UNSUPPORTED (%s - a generic 'damaged' / 'burnt' "
                                     "record does not establish it)" % dm.group(0))
    # DOCUMENT STATUS: requested / pending is never received / furnished
    if _RECEIPT_RE.search(s) and _DOC_WORD_RE.search(s):
        types.append("document_status")
        if section in ABOUT_SECTIONS:
            return types, srcs, ("DOCUMENT_STATUS_OUT_OF_SECTION (About the Insured describes "
                                 "the insured)")
        low = _stems(re.findall(r"[a-z]+", s.lower()))
        # "were NOT provided" / "would be provided by email" states that a requested
        # document has NOT been received -- exactly what the record says
        if not _not_received(s):
            for req in ev.requested:
                rq = _stems(req)
                if rq and rq <= low and not any(rq <= _stems(r) or _stems(r) <= rq
                                                for r in ev.received if r):
                    return types, srcs, ("DOCUMENT_STATUS_UNSUPPORTED (%s is recorded as requested, "
                                         "not received)" % " ".join(sorted(req)))
        srcs.append({"claim": "document_status", "document": "case record",
                     "excerpt": "documents collected / requested"})
    # EVENTS: a time / date is stated only as the event it was recorded for
    event_body = s
    if ev.fire_ila:
        # A source citation names the document, not the event being dated:
        # 'As reported in the claim intimation, on X a fire broke out ...'
        # dates the fire. The insurer was not necessarily intimated on X.
        # Strip only this leading citation; an actual notification clause in
        # the remaining text still goes through all event/date/time checks.
        event_body = re.sub(
            r"^\s*(?:as\s+(?:reported|recorded|stated|noted|mentioned)\s+in|according\s+to|as\s+per)\s+"
            r"(?:the\s+)?(?:claim\s+)?intimation(?:\s+(?:mail|email|notice))?\s*,\s*", "", s, flags=re.I)
    kind = _event_kind(event_body)
    times, dates = _times_in(event_body), dates_in(event_body)
    if kind and (times or dates or _IMMEDIATE_RE.search(s)):
        types.append("event:" + kind)
    if kind and ev.times:
        for t in times:
            kinds = {x.get("event_type") for x in ev.times if tuple(x.get("hm") or ()) == t}
            if kinds and not kinds & set(_KIND_TYPES[kind]):
                return types, srcs, "EVENT_TIME_RELABELLED (%02d:%02d is recorded as %s, not %s)" % (
                    t[0], t[1], "/".join(sorted(str(k) for k in kinds)), kind)
    if ev.fire_ila and kind == "intimation" and times:
        _rec = {tuple(x.get("hm") or ()) for x in (ev.times or [])
                if set(_KIND_TYPES["intimation"]) & {x.get("event_type")}}
        for t in times:
            if t not in _rec:
                return types, srcs, ("EVENT_TIME_UNSUPPORTED (no document records an intimation "
                                     "at %02d:%02d)" % (t[0], t[1]))
    if kind == "intimation" and dates:
        for d in dates:
            if d not in ev.intimation_dates:
                return types, srcs, ("EVENT_DATE_RELABELLED (%02d-%02d-%04d is not a recorded date "
                                     "of intimation to the insurer)" % (d[2], d[1], d[0]))
        srcs.append({"claim": "event:intimation", "document": "case record",
                     "excerpt": "date of intimation"})
    # (Fire ILA: a same-day comparison is checked against the events' own recorded
    # dates in guard_text -- an unrelated 'reports to be mailed immediately' passage
    # never supports it)
    _imm_s = _SAME_DAY_RE.sub(" ", s) if ev.fire_ila else s
    if kind in ("intimation", "surveyor") and _IMMEDIATE_RE.search(_imm_s) \
            and not ev.where(_IMMEDIATE_REC):
        return types, srcs, "EVENT_TIMING_UNSUPPORTED (no document records when it was intimated)"
    if times and _PRECISE_RE.search(s) and not ev.where(_PRECISE_RE):
        types.append("event:precision")
        return types, srcs, "EVENT_PRECISION_UNSUPPORTED (an approximate time stated as exact)"
    # an event a witness / the insured recorded is never OUR observation
    if times and re.search(r"\b(?:we|our)\b", s, re.I) and not attributed:
        recorded = {x.get("event_type") for x in ev.times if tuple(x.get("hm") or ()) in times}
        said = any(t in times for f in ev.testimony_facts for t in _times_in(" ".join(f.get("time") or [])))
        if recorded & {"loss_discovery_time", "witness_notice_time", "loss_occurrence_time"} or said:
            types.append("event:actor")
            return types, srcs, ("EVENT_ACTOR_CHANGED (a time the insured / a witness recorded is not "
                                 "the surveyor's own observation)")
    if ev.fire_ila and ev.statement_sentences:
        # what only the written statement records, with or without a figure (Fire ILA)
        tm, why_t = _testimony_issue(s, ev, section, attributed)
        if tm:
            if why_t:
                types.append("testimony")
                return types, srcs, why_t
            testimony[0] = True
            srcs.append({"claim": "testimony", "testimony": True,
                         "document": ev.testimony[0][0], "page": ev.testimony[0][1],
                         "excerpt": _excerpt(tm["statement"])})
    # (a fact the NEWSPAPER / POLICE section attributes to a police / media record is that record's,
    # never the statement's: the statement's semantic lock reads statement-attributed clauses only)
    why = _testimony_lock(s, ev) if attributed and not (
        section == _NEWS and not re.search(r"\b(?:stat(?:ed|es|ement)|informed|told)\b", s, re.I)) else None
    if why:
        types.append("testimony")
        return types, srcs, why
    if testimony[0]:
        types.append("testimony")
    return types, srcs, None


_APPROX_WORDS = re.compile(r"\b(?:about|around|approximately|approx\.?|nearly|roughly|"
                           r"almost|some)\b", re.I)
_NOT_DIRECT = ("was_informed", "heard", "believed", "suspected")


def _testimony_lock(s: str, ev: "Evidence") -> Optional[str]:
    """THE SEMANTIC LOCK of an attributed statement fact: grammar may change; the
    event, the approximation, the negation and the kind of knowledge may not. The
    fact a clause restates is found by its time / quantity."""
    if not ev.testimony_facts:
        return None
    times = set(_times_in(s))
    nums = {n for n in _numbers(s)}
    for f in ev.testimony_facts:
        f_times = set(_times_in(" ".join(f.get("time") or [])))
        f_nums = _numbers(" ".join(f.get("quantity") or []))
        if not ((times & f_times) or (nums & f_nums)):
            continue
        if f.get("uncertainty") == "approximate" and (not _APPROX_WORDS.search(s) or _PRECISE_RE.search(s)):
            return "TESTIMONY_MEANING_CHANGED (an approximate statement fact stated as exact)"
        if f.get("uncertainty") == "uncertain" and not re.search(
                r"\b(?:may|might|possibly|probably|perhaps|believed|suspected|not\s+sure|appear\w*)\b",
                s, re.I):
            return "TESTIMONY_MEANING_CHANGED (an uncertain statement fact stated as certain)"
        if bool(f.get("negation")) != bool(re.search(r"\b(?:no|not|never|nothing|none|without)\b|n't\b",
                                                    s, re.I)):
            return "TESTIMONY_MEANING_CHANGED (the statement's negation changed)"
        k = f.get("knowledge_type")
        if k in _NOT_DIRECT and re.search(r"\b(?:saw|seen|noticed|observed|witnessed|found)\b", s, re.I) \
                and not re.search(r"\b(?:informed|told|heard|believed|suspected|came\s+to\s+know)\b", s, re.I):
            return "TESTIMONY_MEANING_CHANGED (reported knowledge stated as direct observation)"
        if k == "saw" and _OCCUR_RE.search(s) and not _DISCOVER_RE.search(s):
            return "TESTIMONY_MEANING_CHANGED (when it was noticed stated as when it occurred)"
    return None


def assess(claim: str, ev: "Evidence", perils: set, section: str,
           ctx_attrib: bool = False) -> Dict[str, Any]:
    """The support record of ONE atomic claim (internal, never printed):
    claim_text, claim_type, support_type (SUPPORTED / DERIVED / ATTRIBUTED_TESTIMONY /
    UNSUPPORTED, or NOT_MATERIAL for a clause stating no material fact),
    source_document, source_page, source_excerpt, entailment_status."""
    types, srcs, why = _findings(claim, ev, perils, section, ctx_attrib)
    if why:
        st, ent = "UNSUPPORTED", "not_entailed"
    elif "testimony" in types:
        st, ent = "ATTRIBUTED_TESTIMONY", "attributed"
    elif any(x.get("derived") for x in srcs):
        st, ent = "DERIVED", "derived"
    elif types:
        st, ent = "SUPPORTED", "entailed"
    else:
        st, ent = "NOT_MATERIAL", "not_assessed"
    first = next((x for x in srcs if x.get("document")), {})
    if not first and st in ("SUPPORTED", "ATTRIBUTED_TESTIMONY"):
        first = ev.locate(claim, testimony=st == "ATTRIBUTED_TESTIMONY") or {}
        if not first:
            # a material claim whose evidence cannot be located is not "supported":
            # marked, never given an invented document / page
            st, ent = INSUFFICIENT, "unlocated"
    rec = {"claim_text": claim, "claim_type": types or ["descriptive"], "support_type": st,
           "source_document": first.get("document"), "source_page": first.get("page"),
           "source_excerpt": first.get("excerpt"), "entailment_status": ent}
    if st == "DERIVED":
        rec["derivation"] = {"basis": next(x["derived"] for x in srcs if x.get("derived")),
                             "source_facts": ["%g %s" % (q, u) for q, u in ev.quantities],
                             "unit_totals": sum_quantities(ev.quantities)}
    if why:
        rec["reason"] = why
    return rec


INSUFFICIENT = "SUPPORT_INSUFFICIENT"


def _check(sentence: str, ev: "Evidence", perils: set, section: str,
           ctx_attrib: bool = False) -> Optional[str]:
    """The reason this sentence states an unsupported material claim, or None --
    judged on the whole sentence AND on each of its atomic claims (an event verb in
    one clause never lends its meaning to a date in another)."""
    why = _findings(sentence, ev, perils, section, ctx_attrib)[2]
    if why:
        return why
    parts = clauses(sentence)
    if len(parts) > 1:
        att = ctx_attrib or _attributed_head(sentence)
        for _, c in parts:
            why = _findings(c.rstrip(" .") + ".", ev, perils, section, att)[2]
            if why:
                return why
    return None


def _attributed_head(sentence: str) -> bool:
    """True when the sentence's OPENING claim attributes it ('According to the
    insured, ...', 'The insured stated that ...'): its later clauses carry that
    attribution."""
    parts = clauses(sentence)
    return bool(parts and _ATTRIB_RE.search(parts[0][1]))


# ATOMIC CLAIMS: a sentence is split where a new claim begins -- a clause
# introduced by a conjunction / participle after a comma or semicolon, or an
# 'and' that opens a new action ('... at 06:00 AM and immediately informed the
# insurer'). Evidence for one claim never carries the next.
_CLAUSE_SPLIT = re.compile(
    r"(?:,\s+|;\s+)(?=(?:and|but|while|whereas|with|which|resulting|where|including|stored|"
    r"kept|corroborating|detailing|as|after|before|then|thereby|leading|causing)\b)|"
    r"\s+(?=and\s+(?:immediately|then|subsequently|later|promptly|thereafter|also|was|were|"
    r"had|has|is|are|informed|intimated|reported|notified|our|we)\b)", re.I)
_INDEPENDENT = re.compile(r"(?:and|but|while|whereas)\s+((?:our|the|we|it|this|they|he|she|"
                          r"his|her|their)\b.*)", re.I | re.S)


def clauses(sentence: str) -> List[Tuple[str, str]]:
    """[(separator, clause)] -- the first separator is ''. Joining them back is the
    sentence."""
    out, pos, sep = [], 0, ""
    for m in _CLAUSE_SPLIT.finditer(sentence):
        out.append((sep, sentence[pos:m.start()]))
        sep, pos = m.group(0), m.end()
    out.append((sep, sentence[pos:]))
    return [(a, b) for a, b in out if b.strip()]


def _guard_sentence(s: str, ev: "Evidence", perils: set, section: str
                    ) -> Tuple[str, Optional[str]]:
    """(kept text, reason) -- the whole sentence, the sentence without its
    unsupported claims, or '' with the reason it went. A removed claim takes the
    clauses that depend on it; an independent clause after it stands alone."""
    sm = _STATEMENT_CITE_RE.match(s) if ev.statement_pending else None
    if sm:
        return _reattribute(s[sm.end():], ev, perils, section)
    sm = _STATEMENT_CITE_RE.match(s) if (ev.fire_ila and ev.testimony) else None
    if sm:
        # Fire ILA: what the report attributes to the statement must be in the statement
        # -- a figure it does not state (a bill's amount, the case record's estimate, an
        # older narrative's timing) is never the witness's; the fact keeps the document
        # that records it, or goes
        miss = claim_figures(s[sm.end():]) - claim_figures("\n".join(t for _, _, t in ev.testimony))
        if miss:
            return _figure_reattribute(s[sm.end():], ev, perils, section, miss)
    if ev.statement_pending:
        b = _drop_statement_basis(s)
        if b != s:
            new, why = _guard_sentence(b, ev, perils, section)
            return new, why or REATTRIBUTED + " (the unverified statement removed from the stated basis)"
    why = _check(s, ev, perils, section)
    if not why:
        return s, None
    if why.startswith(TESTIMONY_UNATTRIBUTED):
        # Fire ILA: what only a statement that supports testimony records stands only as
        # ITS account -- the whole sentence attributed to it, else withheld
        new = _attribute_to_statement(s)
        if new and not _check(new, ev, perils, section):
            return new, why.replace(TESTIMONY_UNATTRIBUTED, TESTIMONY_ATTRIBUTED, 1).replace(
                "stated as an established fact", "attributed to it")
    if why.startswith("OBSERVATION_UNSUPPORTED"):
        # the observation verb governs every clause of its list: the sentence goes whole
        # (a trimmed tail -- 'The breather damaged.' -- would still read as our finding)
        return "", why
    parts = clauses(s)
    if why.startswith("EVENT_TIME_RELABELLED") and len(parts) == 1:
        # the recorded event, under its own name, in place of the relabelled one
        t = _times_in(s)
        hit = next((x for x in ev.times if tuple(x.get("hm") or ()) in t
                    and x.get("event_type") in ("loss_discovery_time", "witness_notice_time")), None)
        if hit:
            return "The loss was reportedly first noticed on %s." % hit.get("value"), why
        return "", why
    if len(parts) == 1:
        return "", why
    att = _attributed_head(s)
    bad = [bool(_check(c.rstrip(" .") + ".", ev, perils, section, att)) for _, c in parts]
    sents, cur = [], None
    for i, (sep, c) in enumerate(parts):
        if bad[i]:
            if cur is not None:
                sents.append(cur)
            cur = None
            continue
        if i == 0:
            cur = c
        elif cur is None:
            # after a removed claim: an independent clause starts a new sentence,
            # a dependent one goes with the claim it depended on (Fire ILA: so does
            # one that compares with it -- 'and the survey was assigned on the same
            # day' has no day left to be the same as)
            m = _INDEPENDENT.match(c.strip())
            if m and not (ev.fire_ila and (_SAME_DAY_RE.search(c) or _BACKREF.search(c))):
                cur = m.group(1)[:1].upper() + m.group(1)[1:]
        else:
            cur += sep + c
    if cur is not None:
        sents.append(cur)
    kept = []
    for x in sents:
        x = x.strip().rstrip(" ,;:.") + "."
        if len(x.split()) >= 4 and _balanced(x) and not _check(x, ev, perils, section):
            kept.append(x)
    return " ".join(kept), why


# A sentence that cites the insured's STATEMENT as its source ("According to the
# insured's statement recorded during the survey, ...").  The last alternative
# catches the bare testimonial construction ("The insured stated that ..."), so
# pending evidence cannot evade the gate merely by omitting "statement".
_STATEMENT_CITE_RE = re.compile(
    r"^\s*(?:(?:according\s+to|as\s+per|as\s+stated\s+in|as\s+recorded\s+in|in)\s+(?:the\s+)?"
    r"(?:(?:insured|owner|proprietor|eyewitness|witness)['’]?s?\s+|his\s+|her\s+|their\s+)?"
    r"(?:written\s+)?statement\b[^,]{0,80},\s*"
    r"|(?:the\s+)?(?:insured|owner|proprietor)['’]?s?\s+statement\s+(?:records?|states?|"
    r"mentions?|indicates?|reveals?)\s+that\s+"
    r"|(?:the\s+)?(?:insured|owner|proprietor|eyewitness|witness)\s+(?:stated|said|reported|"
    r"mentioned|indicated|revealed)\s+that\s+"
    # the statement itself as the subject, and a maker named by pronoun ('He further
    # stated that ...') -- the same testimony, whatever the wording
    r"|(?:the\s+)?(?:written\s+)?statement\s+(?:on\s+record\s+)?(?:records?|states?|mentions?|"
    r"indicates?|reveals?)\s+that\s+"
    r"|(?:he|she|they)\s+(?:further\s+|also\s+|then\s+)?(?:stated|said|mentioned|added|"
    r"deposed|recalled)\s+that\s+)", re.I)
REATTRIBUTED = "TESTIMONY_REATTRIBUTED"
UNVERIFIED = "TESTIMONY_UNVERIFIED"


def _reattribute(rest: str, ev: "Evidence", perils: set, section: str
                 ) -> Tuple[str, Optional[str]]:
    """A sentence citing a statement that is NOT verified: the fact is stated on the
    claim document that records it ("As recorded in the joint inspection report,
    ..."), or the sentence goes. The statement itself supports nothing."""
    rest = rest.strip()
    if rest[:1].isupper() and rest[1:2].islower():
        rest = rest[0].lower() + rest[1:]
    if not rest or _check(rest, ev, perils, section):
        return "", UNVERIFIED + " (the statement is not verified and no claim document records it)"
    rec = assess(rest, ev, perils, section)
    doc = rec.get("source_document") if rec["support_type"] in ("SUPPORTED", "DERIVED") else None
    if not doc or doc == "case record":
        loc = ev.locate(rest)
        doc = loc and loc.get("document")
    if doc and ev.fire_ila and doc != "case record" and not _doc_records(rest, ev, doc):
        # Fire ILA: a passage holding one date or figure of the fact is not a record of
        # the fact -- the document must state its figures and its words
        doc = None
    if not doc and ev.fire_ila:
        # assess()/locate() may select a survey page merely because it shares
        # a location number with the incident. Before rejecting the account,
        # check every admissible claim document for the WHOLE fact. Pending
        # statement pages and policy wording are already excluded from passages.
        # Keep the same words/figures test; never relax testimony verification.
        candidates = [d for d in dict.fromkeys(d for d, _, _ in ev.passages) if _doc_records(rest, ev, d)]
        candidates.sort(key=lambda d: (str(ev.doc_types.get(d) or ""), ev.label(d),
                                       " ".join(t for dn, _, t in ev.passages if dn == d)))
        doc = candidates[0] if candidates else None
    if not doc:
        return "", UNVERIFIED + " (the statement is not verified and no claim document records it)"
    new = "As recorded in the %s, %s" % (ev.label(doc) if doc != "case record" else "case record", rest)
    return new, REATTRIBUTED + " (cited the unverified statement; recorded in %s)" % doc


def _doc_records(claim: str, ev: "Evidence", doc: str) -> bool:
    """Fire ILA: `doc` RECORDS the claim -- every figure it states and at least 60% of
    its content words (6-letter stems) are in that document's own passages. Never a
    similar amount, a shared date or the same incident in other words."""
    cache = ev.__dict__.setdefault("_doc_text", {})
    if doc not in cache:
        cache[doc] = " ".join(t for d, _, t in ev.passages if d == doc).lower()
    text = cache[doc]
    words = {w for w in re.findall(r"[a-z]{4,}", str(claim or "").lower()) if w not in _ATTR_STOP}
    # a 5-letter stem of the singular: an OCR spelling ('Acceserios') and a plural ('clips'
    # beside 'wire clip') are the same word
    hit = {w for w in words if re.search(r"\b" + re.escape(re.sub(r"(?<=..)s$", "", w)[:5]), text)}
    return (claim_figures(claim) <= claim_figures(text)
            and set(dates_in(claim)) <= set(dates_in(text))
            and _clock_times(claim) <= _clock_times(text)
            and (not words or len(hit) / len(words) >= 0.6))


def _figure_reattribute(rest: str, ev: "Evidence", perils: set, section: str, miss: set
                        ) -> Tuple[str, Optional[str]]:
    """Fire ILA: a sentence citing the statement for a figure the statement does not
    state. Restated on the ONE claim document whose text holds every figure of it (and
    passes the guard), else removed. Never re-attributed by word share."""
    rest = rest.strip()
    if rest[:1].isupper() and rest[1:2].islower():
        rest = rest[0].lower() + rest[1:]
    fig = ", ".join(("%g" % v) for v in sorted(miss))
    docs = sorted({d for d, _, _ in ev.passages if _doc_records(rest, ev, d)})
    if rest and len(docs) == 1 and ev.doc_labels.get(docs[0]) and not _check(rest, ev, perils, section):
        return ("As recorded in the %s, %s" % (ev.doc_labels[docs[0]], rest),
                "TESTIMONY_FIGURE_REATTRIBUTED (the written statement on record does not state %s; "
                "recorded in %s)" % (fig, docs[0]))
    return "", ("TESTIMONY_FIGURE_UNSUPPORTED (the written statement on record does not state %s "
                "and no one claim document records the whole fact)" % fig)


_BASIS_RE = re.compile(r"^(\s*(?:based\s+on|on\s+the\s+basis\s+of|considering)\s+)(.+?),\s+"
                       r"(?=(?:the|it|we|this|our)\s+(?:\w+\s+){0,3}?(?:appears?|is|was|were|are|"
                       r"seems?|has|have|can|could|may|might|would|stands?)\b)", re.I)


def _drop_statement_basis(s: str) -> str:
    """'Based on the physical evidence, the statement recorded and the condition of
    the stock, the loss ...' -> the same basis without the statement (unverified)."""
    m = _BASIS_RE.match(s)
    if not m or "statement" not in m.group(2).lower():
        return s
    items = [x.strip() for x in re.split(r",\s*|\s+and\s+", m.group(2)) if x.strip()]
    keep = [x for x in items if "statement" not in x.lower()]
    if not keep:
        rest = s[m.end():]
        return rest[:1].upper() + rest[1:]
    basis = keep[0] if len(keep) == 1 else ", ".join(keep[:-1]) + " and " + keep[-1]
    return m.group(1) + basis + ", " + s[m.end():]


def _verbatim_statement(s: str, ev: "Evidence") -> bool:
    """True when the sentence reproduces a statement sentence (the verified or the
    draft English statement) near word for word."""
    import difflib
    w = re.findall(r"[a-z0-9]+", s.lower())
    if len(w) < 8:
        return False
    for st in ev.statement_sentences:
        sw = re.findall(r"[a-z0-9]+", st.lower())
        if len(sw) >= 6 and difflib.SequenceMatcher(None, w, sw, autojunk=False).ratio() >= 0.85:
            return True
    return False


# A sentence that only makes sense with the one before it: an anaphor whose referent
# was in a removed sentence. Expletive 'it' ("It was stated that ...") refers back to
# nothing and is not one.
_ANAPHOR_START = re.compile(
    r"^\s*(?:(?:however|thereafter|also),?\s+)?(?:they|them|these|those|such|the\s+same|the\s+said|"
    r"the\s+above|which)\b", re.I)
_BACKREF = re.compile(r"\b(?:the\s+same|the\s+said)\b", re.I)
_THEY = re.compile(r"\b(?:they|them)\b", re.I)
_NOT_PLURAL = {"this", "was", "has", "does", "his", "hers", "its", "premises", "address", "process",
               "business", "access", "basis", "analysis", "status", "gross", "loss", "glass",
               "class", "less", "unless", "across", "thus", "plus", "bonus", "versus", "focus"}


# Who 'they' can be without a plural: a group or an organisation ('the insured
# informed that they would submit ...', 'the CFS staff stated that they ...').
_COLLECTIVE = {"insured", "staff", "people", "police", "team", "crew", "management", "personnel",
               "company", "firm", "family", "department", "insurer", "insurers", "authority",
               "administration", "office", "branch", "union", "committee", "board", "society"}


_REFERENT = re.compile(r"\b(?:the\s+same|the\s+said|the\s+above|such|these|those)\s+"
                       r"(?:[a-z]+\s+){0,2}?([a-z]{4,})\b", re.I)


def _dangling(s: str, prior: str = "") -> bool:
    """A sentence whose referent went with the removed sentence before it. 'The said
    container' / 'these items' still has a referent when the KEPT text before it
    names that noun (the whole word, singular or plural -- 'containment' is not
    'container'); it is not removed then."""
    m = _REFERENT.search(s)
    if m:
        noun = re.sub(r"(?<=[a-z]{3})(?:es|s)$", "", m.group(1).lower())
        if re.search(r"\b" + re.escape(noun) + r"(?:es|e|s)?\b", prior or "", re.I):
            return False
    if _ANAPHOR_START.match(s) or _BACKREF.search(s):
        return True
    m = _THEY.search(s)
    if not m:
        return False
    head = s[:m.start()]
    plural = [w for w in re.findall(r"\b[A-Za-z]{4,}s\b(?!['’])", head)
              if w.lower() not in _NOT_PLURAL and not re.search(r"(?:ss|us|is)$", w.lower())]
    group = [w for w in re.findall(r"\b([A-Za-z]+)\b(?!['’]s)", head) if w.lower() in _COLLECTIVE]
    return not (plural or group)


def _fragment(s: str) -> bool:
    """A sentence left incomplete: it ends on an abbreviation that announces a value
    with no value after it ('bearing No.', 'by M/s.', 'Rs.'). A quantity is not one
    ('found 12 Nos.'), and neither is a short sentence ('No casualty.')."""
    m = re.search(r"(\S*)\s+(?:no|nos|m/s|rs|dated)\.?\s*$", " " + s.strip(), re.I)
    return bool(m) and not re.fullmatch(r"[\d.,/()\-]+", m.group(1) or "")


# An attribution to a NAMED document: "as recorded in the destuffing tally report, ..."
_ATTR_LEAD = re.compile(r"\b(?:as\s+(?:recorded|stated|mentioned|noted|reflected|shown)\s+in|as\s+per|"
                        r"according\s+to)\s+(?:the\s+)?", re.I)
_DOC_WORDS = {"report", "sheet", "note", "notes", "minutes", "record", "form", "letter", "statement",
              "survey", "tally", "challan", "invoice", "estimate", "certificate", "receipt"}


# Fire ILA: a claim intimation / mail / bill / list is a document an attribution names too
_FIRE_DOC_WORDS = {"intimation", "mail", "email", "e-mail", "bill", "list", "notification"}


def _attr_doc(s: str, extra: Iterable[str] = ()) -> Optional[Tuple[int, int, str]]:
    """(start, end, name) of the document an attribution names: up to six words
    after the lead, ending at the last document word ('destuffing tally report')."""
    m = _ATTR_LEAD.search(s)
    if not m:
        return None
    doc_words = _DOC_WORDS | set(extra or ())
    words = list(re.finditer(r"[A-Za-z][A-Za-z'’-]*", s[m.end():m.end() + 80]))[:6]
    last = None
    for i, w in enumerate(words):
        if i and s[m.end() + words[i - 1].end():m.end() + w.start()].strip():
            break                                    # a comma / stop ends the name
        if w.group(0).lower() in doc_words:
            last = w
    if not last:
        return None
    return m.end(), m.end() + last.end(), s[m.end():m.end() + last.end()]
_ATTR_STOP = {"were", "was", "been", "have", "has", "had", "that", "this", "with", "from", "into",
              "items", "item", "found", "condition", "recorded", "stated", "noted", "inside", "also",
              "both", "there", "their", "which", "said", "subject", "being", "they", "them", "then",
              "than", "such", "only", "each", "other", "after", "before", "under", "over", "about",
              "were", "there", "these", "those", "would", "could", "should", "shall", "will", "made",
              "same", "while", "where", "when", "upon", "all", "the"}
_GENERIC_DOC = {"report", "sheet", "note", "notes", "minutes", "record", "form", "letter",
                "copy", "document", "documents", "the", "of", "and"}


def _check_attribution(s: str, ev: "Evidence") -> Tuple[str, Optional[str]]:
    """(sentence, reason). A sentence attributing a claim to a NAMED claim document
    that does not record it, while another claim document records all of it, names
    the document that does. Anything less certain is left as written."""
    hit = _attr_doc(s, _FIRE_DOC_WORDS if ev.fire_ila else ())
    if not hit or not ev.passages:
        return s, None
    d0, d1, name = hit
    want = {_stem5(w) for w in re.findall(r"[a-z]+", name.lower()) if w not in _GENERIC_DOC and len(w) > 2}
    if not want:
        return s, None
    docs = sorted({d for d, _, _ in ev.passages})

    def label_tokens(d):
        return {_stem5(w) for w in re.findall(r"[a-z]+", str(ev.doc_labels.get(d) or "").lower())
                if w not in _GENERIC_DOC and len(w) > 2}

    def tokens(d):
        return {_stem5(t) for t in _doc_tokens(d)} | label_tokens(d)
    # Fire ILA: the document an attribution names is found by what its CONTENT is (its
    # label); its file name is only a candidate hint when no content label carries the
    # words -- the claim is then checked against that document's TEXT either way. Every
    # other family keeps matching name and label together, unchanged.
    named = [d for d in docs if want & label_tokens(d)] if ev.fire_ila else []
    pick = label_tokens if named else tokens
    named = named or [d for d in docs if want & tokens(d)]
    if ev.fire_ila and len(named) > 1:
        # Fire ILA: 'the claim intimation' names the document whose type / name carries
        # BOTH its words, not every document that shares one ('claim bill')
        best = max(len(want & pick(d)) for d in named)
        named = [d for d in named if len(want & pick(d)) == best]
    if len(named) != 1:
        return s, None
    claim = s[d1:] if len(s[d1:].split()) >= 3 else s[:d0]
    words = {w for w in re.findall(r"[a-z]{4,}", claim.lower()) if w not in _ATTR_STOP}
    if not words:
        return s, None
    text_of = {d: " ".join(t for dd, _, t in ev.passages if dd == d).lower() for d in docs}
    has = lambda d: {w for w in words if re.search(r"\b" + re.escape(w[:6]), text_of[d])}
    # Fire ILA: a document records the claim only with its FIGURES too (never by word share)
    figs = claim_figures(claim) if ev.fire_ila else set()
    has_all = lambda d: has(d) == words and figs <= claim_figures(text_of[d])
    if has_all(named[0]):
        return s, None
    other = [d for d in docs if d != named[0] and has_all(d)]
    if len(other) != 1 or not ev.doc_labels.get(other[0]):
        if ev.fire_ila:
            return _fire_attribution(s, ev, named[0], words, len(has(named[0])) / len(words),
                                     figs, claim_figures(text_of[named[0]]))
        return s, None
    new = s[:d0] + ev.doc_labels[other[0]] + s[d1:]
    return new, ("ATTRIBUTION_CORRECTED (the %s does not record it; the %s does)"
                 % (ev.doc_labels.get(named[0]) or named[0], ev.doc_labels[other[0]]))


def _fire_attribution(s: str, ev: "Evidence", named: str, words: set, named_share: float,
                      figs: Optional[set] = None, named_figs: Optional[set] = None
                      ) -> Tuple[str, Optional[str]]:
    """Fire ILA: a sentence attributed to a claim document that does not record it,
    while the statement on record states it, is the maker's account -- attributed
    to the statement, never to a document that says something else. One that
    neither records is not left on a false attribution. A FIGURE decides first: the
    statement is credited only when it states every figure of the claim, and a figure
    neither the named document nor the statement states leaves no attribution."""
    tw = " ".join(t for _, _, t in ev.testimony).lower()
    t_share = (len({w for w in words if re.search(r"\b" + re.escape(w[:6]), tw)}) / len(words)) if tw else 0.0
    lead = _ATTR_LEAD.search(s)
    hit = _attr_doc(s, _FIRE_DOC_WORDS)
    if not lead or not hit:
        return s, None
    figs = set(figs or ())
    t_figs_ok = figs <= claim_figures(tw)
    claim = s[hit[1]:] if len(s[hit[1]:].split()) >= 3 else s[:hit[0]]
    if figs and not t_figs_ok and not _doc_records(claim, ev, named):
        # a figure-bearing claim the named document does not RECORD (its figures and its
        # words -- digits elsewhere in it, a phone number or a date, are not the fact)
        # and the statement does not state either: the ONE document that does record it
        # takes the attribution, else no attribution stands
        rec = [d for d in sorted({d for d, _, _ in ev.passages})
               if d != named and ev.doc_labels.get(d) and _doc_records(claim, ev, d)]
        if len(rec) == 1:
            new = s[:hit[0]] + ev.doc_labels[rec[0]] + s[hit[1]:]
            return new, ("ATTRIBUTION_CORRECTED (the %s does not record it; the %s does)"
                         % (ev.doc_labels.get(named) or named, ev.doc_labels[rec[0]]))
        return "", ("ATTRIBUTION_UNSUPPORTED (the %s does not record it and neither does the "
                    "statement on record)" % (ev.doc_labels.get(named) or named))
    if figs and not t_figs_ok and not figs <= set(named_figs or ()):
        return "", ("ATTRIBUTION_UNSUPPORTED (the %s does not record %s and neither does the "
                    "statement on record)" % (ev.doc_labels.get(named) or named, ", ".join(
                        "%g" % v for v in sorted(figs - set(named_figs or ())))))
    if t_figs_ok and t_share >= 0.6 and round(t_share - named_share, 6) >= 0.2:
        new = s[:lead.start()] + "According to the written statement on record" + s[hit[1]:]
        new = new[:1].upper() + new[1:]
        return new, ("ATTRIBUTION_CORRECTED (the %s does not record it; the statement on record states it)"
                     % (ev.doc_labels.get(named) or named))
    if named_share < 0.34 and t_share < 0.34:
        return "", ("ATTRIBUTION_UNSUPPORTED (the %s does not record it and no other document or "
                    "statement on record does)" % (ev.doc_labels.get(named) or named))
    return s, None


def _stem5(w: str) -> str:
    return str(w or "")[:5]


def _strip_disputed_dates(sent: str, ev: "Evidence") -> Tuple[str, str]:
    """(sentence, reason): 'destuffed on <date> [at <time>]' where the documents date
    that event differently loses only the date phrase -- the event and the rest of
    the sentence are not in dispute. A date not in that form is left to _check."""
    if not ev.event_conflicts:
        return sent, ""
    from backend.rag.evidence_reconcile import clause_events
    out, cut = sent, []
    for evt, d, _t in clause_events(sent):
        c = ev.event_conflicts.get(evt) or {}
        if d not in {r.get("date") for r in c.get("readings") or [] if isinstance(r, dict)} \
                or len(c.get("readings") or []) < 2:
            continue
        dd, mm, yy = d.split("-")
        date = (r"0?%d[-/.]0?%d[-/.](?:%s|%s)" % (int(dd), int(mm), yy, yy[2:]))
        rx = re.compile(r",?\s+on\s+" + date + r"(?!\d)(?:\s*(?:at|@)?\s*\d{1,2}[:.]\d{2}"
                        r"(?:\s*(?:hrs?|hours)\b)?)?", re.I)
        new = rx.sub("", out, count=1)
        if new != out:
            out = new
            cut.append("%s %s" % (evt.lower(), d))
    if not cut:
        return sent, ""
    return out, ("EVENT_DATE_DISPUTED (%s - the documents state different dates, the date "
                 "is removed, requires confirmation)" % ", ".join(cut))


_PREMISES_SYNONYMS = {"godown": ("godown", "warehouse"), "warehouse": ("godown", "warehouse"),
                      "store": ("store", "storeroom"), "factory": ("factory", "plant"),
                      "showroom": ("showroom",), "outlet": ("outlet",), "shop": ("shop",)}
_INSPECT_RE = re.compile(r"\b(?:inspection|inspected|surveyed|survey\s+(?:was\s+)?(?:conducted|carried\s+out|held)|"
                         r"visit(?:ed)?)\b", re.I)


def _strip_inspection_site(sent: str, ev: "Evidence") -> Tuple[str, str]:
    """Fire ILA: (sentence, reason). While the claim documents place the INCIDENT at
    premises other than the recorded place of loss, a clause stating that OUR
    inspection was at those premises ('during the joint inspection at the godown
    premises') loses that location phrase -- no record shows we inspected the site
    of origin; the inspection and what it found stay."""
    if not ev.fire_ila or not ev.incident_premises or not _INSPECT_RE.search(sent):
        return sent, ""
    words = "|".join(sorted({w for p in ev.incident_premises for w in _PREMISES_SYNONYMS.get(p, (p,))}))
    rx = re.compile(r",?\s+(?:at|in)\s+the\s+(?:insured['’]s\s+)?(?:[A-Z][\w-]+\s+)?(?:%s)\b"
                    r"(?:\s+premises)?(?:\s+(?:located|situated)\s+(?:at|in)\s+[A-Z][\w-]+)?" % words, re.I)
    out, cut = sent, []
    for m in list(rx.finditer(sent)):
        before = sent[max(0, m.start() - 80):m.start()]
        if not _INSPECT_RE.search(before) or re.search(r"\b(?:no|not|never|without)\b[^,;.]*$", before, re.I):
            continue
        out = out.replace(m.group(0), "", 1)
        cut.append(m.group(0).strip(" ,"))
    if not cut:
        return sent, ""
    return re.sub(r"\s{2,}", " ", out), ("INSPECTION_SITE_UNSUPPORTED (the documents place the incident at "
                                         "%s; no record shows our inspection there)" % "; ".join(cut))


def _same_day_unsupported(sent: str, prior: List[str], ev: "Evidence") -> Optional[str]:
    """Fire ILA: the reason a SAME-DAY comparison is unsupported -- it carries no date
    of its own and the sentence before it states none; or its event (the survey
    assigned, the loss intimated) was not recorded on the date it compares with.
    None = not such a sentence, or supported."""
    if not ev.fire_ila or not _SAME_DAY_RE.search(sent) or dates_in(sent):
        return None
    ref = dates_in(prior[0] if prior else "")
    if not ref:
        return "COMPARISON_UNSUPPORTED (a same-day comparison with no dated event before it)"
    kind = _event_kind(_SAME_DAY_RE.sub(" ", sent))
    have = (ev.appointment_dates if kind == "surveyor" else
            ev.intimation_dates if kind == "intimation" else None)
    if have is not None and ref[-1] not in have:
        return ("COMPARISON_UNSUPPORTED (no record dates the %s on %02d-%02d-%04d)"
                % ("survey assignment" if kind == "surveyor" else "intimation",
                   ref[-1][2], ref[-1][1], ref[-1][0]))
    return None


def guard_text(text: str, ev: "Evidence", perils: set, section: str
               ) -> Tuple[str, List[Dict[str, Any]]]:
    """(guarded text, sentence records). Bullet markers and paragraphs kept; a
    bullet whose every sentence went is dropped. Every record carries the support
    record of each atomic claim it holds (`claims`); `evidence` lists their sources."""
    recs: List[Dict[str, Any]] = []
    out_lines = []
    kept_before: List[str] = []          # sentences kept on earlier lines of the section
    for line in str(text or "").split("\n"):
        m = _LEAD_RE.match(line)
        lead, body = (m.group(1), line[m.end():]) if m else ("", line)
        if not body.strip():
            out_lines.append(line)
            continue
        if section == _NEWS and not lead and body.strip() in _INCIDENT_LABELS:
            # an INCIDENT REPORTING subsection label (fire_sections.compose_incident): structure the
            # code wrote from the grounded records, not a claim -- it stays with its records
            out_lines.append(line)
            continue
        if section == _NEWS and _verbatim_record_quote(body, ev):
            # '<record> states: "<its own sentence>"' -- the record's words quoted exactly as a located
            # passage prints them and attributed to it: the record says it, nothing is asserted beyond
            recs.append({"section": section, "text": body.strip(), "status": "kept",
                         "reason": "VERBATIM_RECORD_QUOTE (the located record's own words, attributed)"})
            out_lines.append(line)
            kept_before.append(body.strip())
            continue
        if ev.identifiers:
            # an identifier the documents read differently: the corroborated reading
            # replaces one that fails its format check; a disputed one never prints
            from backend.rag.evidence_reconcile import apply_identifiers
            body, _chg = apply_identifiers(body, ev.identifiers)
            for c in _chg:
                recs.append({"section": section, "text": c, "status": "identifier",
                             "reason": "IDENTIFIER_RECONCILED (%s)" % c})
        keep = []
        removed_before = False
        for sent in _sentences(body):
            sent = sent.strip()
            if removed_before and _dangling(sent, " ".join(keep + kept_before)):
                # its subject went with the sentence before it ("they would be provided
                # by email" after the documents sentence was removed): no orphan
                recs.append({"section": section, "text": sent, "status": "removed",
                             "reason": "DEPENDS_ON_REMOVED_SENTENCE (its referent was removed)",
                             "claims": [assess(sent, ev, perils, section)]})
                continue
            removed_before = False
            why_cmp = _same_day_unsupported(sent, (keep + kept_before)[-1:] or [""], ev)
            if why_cmp:
                recs.append({"section": section, "text": sent, "status": "removed",
                             "reason": why_cmp, "claims": [assess(sent, ev, perils, section)]})
                removed_before = True
                continue
            _orig = sent
            sent, _why_date = _strip_disputed_dates(sent, ev)
            if _why_date:
                recs.append({"section": section, "text": sent, "status": "kept", "trimmed": _orig,
                             "reason": _why_date})
            sent, _why_attr = _check_attribution(sent, ev)
            if _why_attr and not sent:
                recs.append({"section": section, "text": _orig, "status": "removed", "reason": _why_attr,
                             "claims": [assess(_orig, ev, perils, section)]})
                removed_before = True
                continue
            if _why_attr:
                recs.append({"section": section, "text": sent, "status": "attribution",
                             "reason": _why_attr})
            sent, _why_site = _strip_inspection_site(sent, ev)
            if _why_site:
                recs.append({"section": section, "text": sent, "status": "kept", "trimmed": _orig,
                             "reason": _why_site})
            # With a pending statement, deal with its explicit or bare
            # testimonial attribution before the no-verbatim rule.  Otherwise an
            # exact statement-only fact would be removed for the wrong reason
            # instead of being re-attributed to an independent document (or
            # explicitly marked TESTIMONY_UNVERIFIED).
            if ev.statement_pending and _STATEMENT_CITE_RE.match(sent):
                new, why = _guard_sentence(sent, ev, perils, section)
            elif _verbatim_statement(sent, ev) and not (
                    ev.fire_ila and not re.search(r"\b(?:I|my|mine)\b", sent)
                    and any(_doc_records(sent, ev, d) for d in {d for d, _, _ in ev.passages})):
                # the statement is quoted in full in its own section; outside it a
                # statement fact is re-worded and attributed, never copied
                new, why = "", "TESTIMONY_VERBATIM_REPEAT (a statement sentence copied outside the quote)"
            else:
                new, why = _guard_sentence(sent, ev, perils, section)
            if new and _fragment(new):
                new, why = "", (why or "") + ("; " if why else "") + \
                    "FRAGMENT (an incomplete sentence is never printed)"
            if not new or why:
                removed_before = True
            if new:
                keep.append(new)
                cl = [assess(c.strip(), ev, perils, section, _attributed_head(new))
                      for _, c in clauses(new)]
                rec = {"section": section, "text": new, "status": "kept", "claims": cl,
                       "evidence": [{"document": r["source_document"], "page": r["source_page"],
                                     "support": r["source_excerpt"]}
                                    for r in cl if r["source_document"]]}
                if ev.fire_ila:
                    # the claim documents whose own text records this sentence's terms and
                    # figures (fire_evidence's consistency check reads their kind)
                    rec["recorded_docs"] = sorted(d for d in {d for d, _, _ in ev.passages}
                                                  if _doc_records(new, ev, d))
                _named = _attr_doc(new, _FIRE_DOC_WORDS) if ev.fire_ila else None
                if _named:
                    # the source the sentence CLAIMS, beside the documents whose own text
                    # records its terms and figures (a term-level check, never proof of
                    # meaning) and where each material claim is located;
                    # _check_attribution has already corrected a false attribution
                    _said = new[_named[1]:] if len(new[_named[1]:].split()) >= 3 else new[:_named[0]]
                    rec["claimed_source"] = _named[2]
                    rec["recorded_in"] = sorted({str(ev.doc_labels.get(d) or d)
                                                 for d in {d for d, _, _ in ev.passages}
                                                 if _doc_records(_said, ev, d)})
                    rec["located_in"] = sorted({str(ev.doc_labels.get(r["source_document"])
                                                    or r["source_document"])
                                                for r in cl if r.get("source_document")})
                if why:
                    rec.update(trimmed=sent, reason=why, removed_claims=[
                        r for r in (assess(c.strip(), ev, perils, section, _attributed_head(sent))
                                    for _, c in clauses(sent))
                        if r["support_type"] == "UNSUPPORTED"])
                recs.append(rec)
            else:
                recs.append({"section": section, "text": sent, "status": "removed",
                             "reason": why, "claims": [assess(sent, ev, perils, section)]})
        if keep:
            out_lines.append(lead + " ".join(keep))
            kept_before.extend(keep)
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()
    if section == _NEWS and any(ln.strip() in _INCIDENT_LABELS for ln in out.split("\n")):
        # a subsection label whose every record the guard removed goes with them
        paras = [p for p in out.split("\n\n")]
        out = "\n\n".join(p for i, p in enumerate(paras)
                          if not (p.strip() in _INCIDENT_LABELS
                                  and (i + 1 >= len(paras) or paras[i + 1].strip() in _INCIDENT_LABELS)))
    return out, recs


# (the CONSTRUCTION and NEWSPAPER-POLICE sections come LAST: a sentence they repeat from an
# earlier section is theirs to lose, never the existing sections')
GUARDED_KEYS = ("fire_circumstances", "fire_nature_extent", "fire_observations",
                "fire_pp_cause", "about_the_insured") + SECTION_RULE_KEYS
# The model-written prose of the OTHER report families: the case-level narrative
# every report shares (repo_narrative's prefetch pass) and each report type's own
# sections. Exact fields are never model-written and never listed here.
COMMON_PROSE_KEYS = ("page1_survey_brief", "preamble", "about_the_insured",
                     "project_description", "item_description")
_REPORT_PROSE = {"ILA": ("ila_occurrence",),
                 "FSR": ("incident_in_brief", "cause_of_loss", "nature_extent_of_damage",
                         "observation_and_findings", "our_observations")}
# every key the contract may be asked to check, whatever wrote it
MODEL_PROSE_KEYS = tuple(dict.fromkeys(GUARDED_KEYS + COMMON_PROSE_KEYS
                                       + _REPORT_PROSE["ILA"] + _REPORT_PROSE["FSR"] + FIRE_FSR_PROSE_KEYS))
# The Bajaj General Fire FSR's prose in the guard's order (fire_fsr.PROSE_KEYS): Nature of Business,
# Circumstances, Nature & Extent, Water level (its Cause of Loss is the template's standard sentence,
# never model text).
FIRE_FSR_GUARD_ORDER = ("fsr_nature_of_business", "fire_circumstances", "fire_nature_extent", _WATER)


def prose_keys(report_type: str = "ILA", department: str = "") -> Tuple[str, ...]:
    """The model-written prose a report of this family prints, in reading order:
    the Fire ILA's own sections for a Fire ILA, the Bajaj General Fire FSR's for a Fire
    FSR, else the common narrative plus the report type's sections. ONE contract for
    every family; what is checked never depends on the department (the peril comes from
    the recorded cause, perils_of)."""
    rt = str(report_type or "ILA").strip().upper()
    if str(department or "").strip().lower() == "fire":
        return FIRE_FSR_GUARD_ORDER if rt == "FSR" else GUARDED_KEYS
    return COMMON_PROSE_KEYS + _REPORT_PROSE.get(rt, _REPORT_PROSE["ILA"])


def _norm_words(s: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", str(s or "").lower())


_DUP_STOP = set("the a an of to and in on at by for with was were is are be been being has had have "
                "that this these those from as its it their our we which during after before also all "
                "any into upon over under further same such there than then thus while whereas per due".split())
# What a point says ABOUT its fact -- observed by us, reported, recorded, not verified, pending,
# negated: a point with a status word the other lacks is a different finding, never a repeat
_STATUS_KEYS = {"observ", "inspec", "verifi", "found", "noted", "report", "stated", "inform", "claime",
                "record", "unable", "could", "pendin", "requir", "confir", "not", "no", "never", "cannot"}


def _point(line: str) -> Tuple[set, set, set]:
    """(content-word keys, figures, status keys) of one point / paragraph: what it SAYS,
    wording aside."""
    keys = {_tkey(w) for w in re.findall(r"[a-z]+", str(line or "").lower())
            if (len(w) > 2 or w == "no") and w not in _DUP_STOP}
    return keys, set(re.findall(r"\d+(?:[.:,/-]\d+)*", str(line or ""))), keys & _STATUS_KEYS


def _says_nothing_more(a: Tuple[set, set, set], b: Tuple[set, set, set]) -> bool:
    """Point `a` carries no fact point `b` does not: every figure of `a` and at least 85%
    of its content words are in `b`, and both say it with the SAME status (observed /
    reported / not / pending ...: a negation never 'contains' its affirmative) -- a
    substantial point only (8+ content words)."""
    return (len(a[0]) >= 8 and a[1] <= b[1] and a[2] == b[2]
            and len(a[0] & b[0]) >= 0.85 * len(a[0]))


def _drop_restated_points(lines: List[str], seen_points: List[Tuple[set, set, set]], section: str
                          ) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Fire ILA: a point (bullet / paragraph) that says nothing another point of this
    section, or of an EARLIER section, does not say is removed -- the same finding in
    other words. The fuller of two points stays (of two equal ones, the first); unique
    material information is never removed, nor a section's last point. `seen_points`
    grows with what this section keeps."""
    pts = {i: _point(ln) for i, ln in enumerate(lines) if ln.strip()}
    drop: Dict[int, str] = {}
    for i, p in pts.items():
        if any(_says_nothing_more(p, s) for s in seen_points):
            drop[i] = "already stated in an earlier section"
            continue
        for j, q in pts.items():
            if j != i and j not in drop and _says_nothing_more(p, q) and (
                    not _says_nothing_more(q, p) or j < i):
                drop[i] = "the same finding as another point of this section"
                break
    if drop and len(drop) == len(pts):
        drop.pop(max(pts))                     # a section never loses its last point
    recs = [{"section": section, "text": lines[i].strip(), "status": "removed",
             "reason": REPEAT_TAG + " (%s)" % why} for i, why in sorted(drop.items())]
    seen_points.extend(p for i, p in pts.items() if i not in drop)
    return [ln for i, ln in enumerate(lines) if i not in drop], recs


def drop_repeats(text: str, seen: List[List[str]], section: str,
                 seen_points: Optional[List[Tuple[set, set, set]]] = None
                 ) -> Tuple[str, List[Dict[str, Any]]]:
    """Each section has its own job: a sentence that repeats, near word for word, a
    sentence an EARLIER section already prints is removed here (the fact still
    prints once). A section never loses its last sentence this way. `seen` grows.
    `seen_points` (Fire ILA): the same finding in OTHER words is removed too, point by
    point (_drop_restated_points)."""
    import difflib
    recs: List[Dict[str, Any]] = []
    lines = str(text or "").split("\n")
    total = sum(len(_sentences(ln)) for ln in lines if ln.strip())
    out_lines, mine = [], []
    for line in lines:
        m = _LEAD_RE.match(line)
        lead, body = (m.group(1), line[m.end():]) if m else ("", line)
        if not body.strip():
            out_lines.append(line)
            continue
        keep = []
        for sent in _sentences(body):
            w = _norm_words(sent)
            dup = len(w) >= 10 and any(
                difflib.SequenceMatcher(None, w, x, autojunk=False).ratio() >= 0.85 for x in seen)
            if dup and total - len(recs) > 1:
                recs.append({"section": section, "text": sent.strip(), "status": "removed",
                             "reason": REPEAT_TAG + " (already stated in an earlier section)"})
                continue
            keep.append(sent.strip())
            mine.append(w)
        if keep:
            out_lines.append(lead + " ".join(keep))
    seen.extend(mine)
    if seen_points is not None:
        out_lines, more = _drop_restated_points(out_lines, seen_points, section)
        recs += more
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip(), recs


REPEAT_TAG = "SECTION_REPEAT"
_CITES_EVIDENCE = {"fire_pp_cause"}


def apply(fields: Dict[str, Any], prov: Dict[str, Any], ev: Evidence,
          keys: Sequence[str] = GUARDED_KEYS) -> List[Dict[str, Any]]:
    """Guard every model-written section in `keys` in place. A value the surveyor
    typed (manual provenance) is never touched. A sentence repeating an earlier
    section near word for word is dropped (`drop_repeats`). Writes SUPPORT_KEY
    (JSON, surveyor only) and the NARRATIVE_CLAIM_REMOVED notes into
    _coverage_notes; returns the sentence records."""
    perils = perils_of(fields)
    recs: List[Dict[str, Any]] = []
    seen: List[List[str]] = []
    # Fire ILA: the same finding in other words is a repeat too (point by point)
    seen_points: Optional[List[Tuple[set, set, set]]] = [] if ev.fire_ila else None
    for k in keys:
        v = fields.get(k)
        if not isinstance(v, str) or not v.strip():
            continue
        if str(((prov or {}).get(k) or {}).get("source") or "") in ("manual", "user", "user_saved"):
            seen.extend(_norm_words(s) for ln in v.split("\n") for s in _sentences(ln))
            if seen_points is not None:
                seen_points.extend(_point(ln) for ln in v.split("\n") if ln.strip())
            continue
        # one attribution, never two ('According to the written statement on record, the
        # statement records that ...' -- an earlier guard's prefix on an attributed sentence)
        v = _DOUBLE_ATTR_RE.sub("According to the written statement on record, ", v)
        new, r = guard_text(v, ev.section_view(k), perils, k)
        if k in _CITES_EVIDENCE:
            # the cause is reasoned FROM the observations: citing one is its job
            rr = []
            seen.extend(_norm_words(s) for ln in new.split("\n") for s in _sentences(ln))
        else:
            new, rr = drop_repeats(new, seen, k, seen_points)
        recs += r + rr
        if new != fields.get(k):
            fields[k] = new
    removed = [r for r in recs if (r["status"] == "removed" or r.get("trimmed"))
               and not str(r.get("reason") or "").startswith(REPEAT_TAG)]
    # what a generation already removed (persisted with the asset) stays named: the
    # text read back is the guarded text, so this run alone would find nothing
    try:
        _prev_removed = json.loads(fields.get(REMOVED_KEY) or "[]")
    except (TypeError, ValueError):
        _prev_removed = []
    _seen_rm = set()
    removed_all = []
    for r in [x for x in _prev_removed if isinstance(x, dict)] + [
            {"section": r["section"], "text": r.get("trimmed") or r["text"],
             "reason": str(r.get("reason") or "")} for r in removed]:
        k = (r.get("section"), r.get("text"), r.get("reason"))
        if k not in _seen_rm:
            _seen_rm.add(k)
            removed_all.append(r)
    if removed_all:
        fields[REMOVED_KEY] = json.dumps(removed_all, ensure_ascii=False)
    removed = removed_all
    fields[SUPPORT_KEY] = json.dumps({"version": VERSION, "perils": sorted(perils),
                                      "sentences": recs}, ensure_ascii=False)
    prev = [n.strip() for n in str(fields.get("_coverage_notes") or "").split(";")
            if n.strip() and not n.strip().startswith(NOTE_TAG)]
    notes = ["%s: %s - '%s'" % (NOTE_TAG, r["section"], re.sub(
        r"[;\s]+", " ", (r.get("trimmed") or r["text"]))[:140] + " (" + str(r.get("reason")
        or "").replace(";", ",") + ")") for r in removed]
    if prev or notes:
        fields["_coverage_notes"] = "; ".join(prev + notes)
    return recs + review_edits(fields, prov, ev)


EDIT_TAG = "NARRATIVE_EDIT_REVIEW"
_MANUAL = ("manual", "user", "user_saved")
# the narrative sections a surveyor edits: the guarded ones, and the Fire Builder's
# Observations (the model's points plus the composed ones, edited as one text)
EDIT_REVIEW_KEYS = GUARDED_KEYS + ("fire_observations_final",)


def review_edits(fields: Dict[str, Any], prov: Dict[str, Any], ev: Evidence,
                 keys: Sequence[str] = EDIT_REVIEW_KEYS) -> List[Dict[str, Any]]:
    """The surveyor's OWN text (manual provenance) is never rewritten; a sentence of it
    stating as fact what only an unusable statement records -- or, unattributed, what
    only a usable one records -- is named to the surveyor (NARRATIVE_EDIT_REVIEW in
    _coverage_notes, surveyor-only) and printed as typed. Replaces its own notes."""
    recs: List[Dict[str, Any]] = []
    perils = None
    for k in keys:
        v = fields.get(k)
        if not (isinstance(v, str) and v.strip()
                and str(((prov or {}).get(k) or {}).get("source") or "") in _MANUAL):
            continue
        for ln in v.split("\n"):
            m = _LEAD_RE.match(ln)
            for sent in _sentences(ln[m.end():] if m else ln):
                sent = sent.strip()
                why = _testimony_issue(sent, ev.section_view(k), k, bool(_ATTRIB_RE.search(sent)))[1] if sent else None
                if why:
                    recs.append({"section": k, "text": sent, "status": "review", "reason": why})
        # Fire ILA: every other evidence finding the guard would have made on generated text
        # (an unsupported figure, a peril the documents do not record, our observation with
        # no survey record of ours, an attribution to a document that does not record it
        # ...): named for the surveyor's review on a COPY -- the typed text is never changed
        if not ev.fire_ila:
            continue
        if perils is None:
            perils = perils_of(fields)
        flagged = {r["text"] for r in recs if r["section"] == k}
        for r in guard_text(v, ev.section_view(k), perils, k)[1]:
            why = str(r.get("reason") or "")
            said = str(r.get("trimmed") or r.get("text") or "").strip()
            if (r.get("status") in ("removed", "attribution") or r.get("trimmed")) and why and said \
                    and said not in flagged and not why.startswith(REPEAT_TAG):
                flagged.add(said)
                recs.append({"section": k, "text": said, "status": "review", "reason": why})
    notes = ["%s: %s - '%s' (%s, the edit is printed as typed)" % (
        EDIT_TAG, r["section"], re.sub(r"[;\s]+", " ", r["text"])[:140], r["reason"].replace(";", ","))
        for r in recs]
    prev = [n.strip() for n in str(fields.get("_coverage_notes") or "").split(";")
            if n.strip() and not n.strip().startswith(EDIT_TAG)]
    if notes or len(prev) != len([n for n in str(fields.get("_coverage_notes") or "").split(";") if n.strip()]):
        fields["_coverage_notes"] = "; ".join(prev + notes)
    return recs


# ── Evidence from a case ────────────────────────────────────────────────────
_DOC_HEAD = re.compile(r"(?m)^=====\s*DOCUMENT:\s*(.+?)\s*\(TYPE:[^)]*\)\s*=====\s*$")


def passages_from_bundle(bundle: str, exclude: Iterable[str] = ()) -> List[Tuple[str, Optional[int], str]]:
    """(document, page, text) from the narrative bundle; documents read AS the
    policy are excluded (the policy wording is never evidence of a loss fact)."""
    ex = {str(x).strip() for x in exclude}
    parts = _DOC_HEAD.split(bundle or "")
    out = []
    for i in range(1, len(parts) - 1, 2):
        doc = parts[i].strip()
        if doc in ex:
            continue
        chunks = re.split(r"(?m)^\[p(\d+)\]\s*$", parts[i + 1])
        if len(chunks) == 1:
            out.append((doc, None, chunks[0]))
            continue
        if chunks[0].strip():
            out.append((doc, None, chunks[0]))
        for j in range(1, len(chunks) - 1, 2):
            out.append((doc, int(chunks[j]), chunks[j + 1]))
    return out


def _json_list(v: Any) -> List[Any]:
    if isinstance(v, list):
        return v
    try:
        x = json.loads(v) if isinstance(v, str) and v.strip() else []
    except ValueError:
        try:
            import ast
            x = ast.literal_eval(v)
        except Exception:
            return [ln.strip(" •-") for ln in str(v or "").split("\n") if ln.strip(" •-")]
    return x if isinstance(x, list) else []


_QTY_LINE = re.compile(r"[—–-]\s*(\d[\d,]*(?:\.\d+)?)\s*([A-Za-z.]+)\s*$")


def _unreliable_docs(repo: Dict[str, Any], fields: Dict[str, Any], prov: Optional[Dict[str, Any]]) -> set:
    """Documents whose transcription nothing corroborates (evidence_reconcile)."""
    try:
        from backend.rag.evidence_reconcile import document_reliability
        from backend.rag.repo_fill import case_record
        return {d for d, r in document_reliability(repo, case_record(fields, prov or {})).items()
                if not r.get("reliable", True)}
    except Exception:
        return set()


def _uncertain_words(repo: Dict[str, Any], fields: Dict[str, Any], prov: Optional[Dict[str, Any]]) -> set:
    """The field-level misread words of otherwise reliable transcriptions (evidence_reconcile)."""
    try:
        from backend.rag.evidence_reconcile import document_reliability
        from backend.rag.repo_fill import case_record
        return {w for r in document_reliability(repo, case_record(fields, prov or {})).values()
                if r.get("reliable", True) for w in r.get("uncertain_words") or ()}
    except Exception:
        return set()


def evidence_for(repo: Dict[str, Any], fields: Dict[str, Any],
                 exclude_docs: Iterable[str] = (), prov: Optional[Dict[str, Any]] = None,
                 fire_ila: bool = False) -> Evidence:
    """The case's evidence for the guard: claim-document passages, the authoritative
    case values, the affected-item quantities, the documents' RECORDED status (a
    document the case holds is not thereby 'furnished': only a collected / received
    list says so), the typed event times, the recorded date of intimation and the
    VERIFIED statement (testimony, attributed use only)."""
    passages = passages_from_bundle(str((repo or {}).get("_cache_bundle") or ""), exclude_docs)
    # a statement's own pages are never a claim-document passage: its English text is
    # TESTIMONY (attributed use only, verified or a complete draft awaiting review);
    # a statement known to be incomplete is evidence for nothing
    from backend.rag.statement_fidelity import statement_page_map
    s_map = statement_page_map(fields)
    if s_map:
        passages = [(d, p, t) for d, p, t in passages
                    if not (d in s_map and (not s_map[d] or p is None or p in s_map[d]))]
    doc_types = {n: str((d or {}).get("doc_type") or "")
                 for n, d in ((repo or {}).get("documents") or {}).items()}
    narrative = set(GUARDED_KEYS) | {"fire_eyewitness", "fire_statement", SUPPORT_KEY,
                                     "_coverage_notes", "fire_observations_final",
                                     "ila_occurrence", "preamble", "fire_preamble",
                                     "incident_in_brief", "cause_of_loss", "our_observations",
                                     "nature_extent_of_damage", "observation_and_findings",
                                     "page1_survey_brief", "project_description",
                                     "item_description", "fire_insured_claim",
                                     "fire_provision_text", "insured_claim",
                                     "fire_semantic", "_fire_seed", "_regarding_full",
                                     # reconciliation findings and removal records are
                                     # surveyor notes about the evidence, not evidence
                                     "_identifier_readings", "_event_readings",
                                     "_unverified_amounts", "_insured_interest", REMOVED_KEY,
                                     # the Fire evidence package and its consistency findings
                                     # quote the documents: a digest, never a source
                                     "_fire_evidence_package", "_narrative_consistency",
                                     # source-language text the English backstop dropped from
                                     # the report's own values (report._fire_fmt): never evidence
                                     "_english_removed",
                                     # the CONSTRUCTION / NEWSPAPER-POLICE records quote the
                                     # documents: a digest, never a source a claim is located in
                                     "fire_construction_facts", "fire_newspaper_police_facts",
                                     # the Bajaj General Fire FSR's own sections and records
                                     "fsr_nature_of_business", _WATER, "fsr_water_level_facts"}
    # every statement text / attribution / review record is testimony or a surveyor
    # record, never a case-record value a claim could be "located" in; neither is a value the
    # Fire FSR composed for presentation (its derived / manual rows, bank readings)
    values = [str(v) for k, v in (fields or {}).items()
              if k not in narrative and k != "_narrative_quality" and isinstance(v, (str, int, float))
              and not str(k).startswith(("fire_pp_", "fire_eyewitness", "_statement_", "bfsr_", "_fsr_"))
              and not (s_map and k in ("_canonical_fact_ledger", "_fire_loss_brief"))]
    if s_map:
        # the fact ledger and the loss brief carry every document's facts, the statement's
        # included: statement facts are testimony, never a case-record value a claim is
        # located in. The ledger keeps its other documents' entries; the brief (a digest --
        # the claim documents speak in their own passages) is left out whole
        try:
            _led = json.loads((fields or {}).get("_canonical_fact_ledger") or "[]")
            values.append(json.dumps([r for r in _led if isinstance(r, dict)
                                      and str(r.get("source") or "") not in s_map], ensure_ascii=False))
        except (TypeError, ValueError):
            pass
    qty = []
    for ln in str((fields or {}).get("item_quantity") or "").split("\n"):
        m = _QTY_LINE.search(ln.strip())
        if m and _num(m.group(1)) is not None:
            qty.append((_num(m.group(1)), m.group(2)))
    received = [str(x) for x in _json_list((fields or {}).get("documents_collected"))]
    requested = [str(x) for x in _json_list((fields or {}).get("documents_requested"))]
    times = _json_list((fields or {}).get(EVENT_TIMES_KEY)) or event_times(passages)
    intim = [str((fields or {}).get(k) or "") for k in INTIMATION_DATE_KEYS]
    from backend.rag.statement_fidelity import verified_statement
    testimony = verified_statement(fields, prov)
    # the cross-document reconciliation's findings (repo_fill.reconcile_facts)
    from backend.rag import evidence_reconcile as _ER
    idents = _json_list((fields or {}).get(_ER.IDENTIFIER_KEY))
    try:
        econf = json.loads((fields or {}).get(_ER.EVENT_KEY) or "{}")
    except (TypeError, ValueError):
        econf = {}
    unver = [x.get("amount") for x in _json_list((fields or {}).get(_ER.UNVERIFIED_AMOUNTS_KEY))
             if isinstance(x, dict)]
    labels = {d: _ER.doc_label(repo, d) for d in {d for d, _, _ in passages}}
    from backend.rag.statement_fidelity import is_text_key
    # Fire ILA: premises of an incident site the documents give other than the place
    # of loss on record (repo_fill.incident_locations)
    inc_prem = set()
    if fire_ila:
        from backend.rag.loc_match import location_match
        place = str((fields or {}).get("fire_loss_location") or (fields or {}).get("location_of_loss") or "")
        for r in _json_list((fields or {}).get("_incident_locations")):
            v = str((r or {}).get("value") or "") if isinstance(r, dict) else ""
            if v and place and not location_match(place, v)[0]:
                inc_prem |= {w for w in re.findall(r"[a-z]+", v.lower()) if w in _PREMISES_SYNONYMS}
    # what a source other than the statement records (statement-only content, Fire ILA):
    # the case record's own values -- never a derived note that can quote the statement --
    # and, for About the Insured, the policy documents' text
    record = [str(v) for k, v in (fields or {}).items() if isinstance(v, (str, int, float))
              and (k in CASE_RECORD_KEYS
                   or str(((prov or {}).get(k) or {}).get("source") or "") in ("website_api", "api"))]
    ex_docs = {str(x).strip() for x in exclude_docs}
    contract = ([(d, p, t) for d, p, t in passages_from_bundle(str((repo or {}).get("_cache_bundle") or ""))
                 if d in ex_docs]
                # the policy as READ (its structured particulars): the bundle may carry no policy
                # text at all, and a financier / occupancy the statement also names is still the
                # policy's fact
                + [("policy", None, str((fields or {}).get(k))) for k in POLICY_FACT_KEYS
                   if str((fields or {}).get(k) or "").strip()]) if fire_ila else []
    # CONSTRUCTION / NEWSPAPER-POLICE (Fire ILA): each section also reads its own located passages
    # (fire_sections: every active document, the policy schedule included); a statement's own
    # pages stay testimony there too
    sec_pass: Dict[str, List[Tuple[str, Optional[int], str]]] = {}
    if fire_ila:
        from backend.rag import fire_sections as _FS
        _pk = _FS.pack_of(repo or {})
        for _k in SECTION_RULE_KEYS + (_WATER,):
            sec_pass[_k] = [(d, p, t) for d, p, t in _FS.passages(_pk, _k)
                            if not (d in s_map and (not s_map[d] or p is None or p in s_map[d]))]
    _insd = re.sub(r"^\s*M/s\.?\s*", "", str((fields or {}).get("insured") or "").split("\n")[0], flags=re.I)
    return Evidence(passages, values, qty, received, requested, times, incident_premises=inc_prem,
                    section_passages=sec_pass, insured_name=_insd if fire_ila else "",
                    record_values=record, contract_passages=contract,
                    testimony=testimony, intimation_dates=intim,
                    statement_text="\n".join(str(v or "") for k, v in (fields or {}).items()
                                             if is_text_key(k)),
                    doc_types=doc_types, statement_pending=bool(s_map) and not testimony,
                    identifiers=[r for r in idents if isinstance(r, dict)],
                    event_conflicts=econf if isinstance(econf, dict) else {},
                    unverified_amounts=unver, doc_labels=labels, fire_ila=fire_ila,
                    unreliable_docs=_unreliable_docs(repo, fields, prov) if fire_ila else (),
                    uncertain_words=_uncertain_words(repo, fields, prov) if fire_ila else (),
                    # the affected items as the table prints them: an item's own name is the
                    # table's word, never an invented place or person
                    name_extra="\n".join(str((fields or {}).get(k) or "") for k in (
                        "item_quantity", "affected_items_specification", "affected_item_name",
                        "fire_affected_items")),
                    # the case record's date_of_appointment is the legacy name of its
                    # INTIMATION date (case_api): an appointment date only from a
                    # document or the surveyor
                    appointment_dates=([str((fields or {}).get("date_of_appointment") or "")]
                                       if str(((prov or {}).get("date_of_appointment") or {}).get("source")
                                              or "") not in ("website_api", "api") else [])
                    + [str(x.get("date") or "") for x in _json_list((fields or {}).get("_appointment_evidence"))
                       if isinstance(x, dict)])


# The case-record keys that hold the date the loss was intimated to the insurer.
INTIMATION_DATE_KEYS = ("date_of_intimation", "intimation_date")
# The case record's own keys (case_api's mapping of the website API claim record): a
# source other than the statement whatever the provenance map says.
CASE_RECORD_KEYS = frozenset((
    "insured", "insurer", "ref_no", "date_of_appointment", "date_of_intimation", "policy_no",
    "type_of_policy", "policy_period", "insurer_claim_no", "appointed_by", "date_of_survey",
    "held_in_presence_of", "location_of_loss", "date_of_loss", "md_intimated_loss",
    "cause_of_loss_brief", "intimate_person", "insured_claim_no"))
# The policy's facts as read from the contract (deterministic, never the claim narrative):
# a source of About the Insured, never of a loss fact.
POLICY_FACT_KEYS = ("policy_particulars", "fire_policy_occupancy", "fire_risk_location", "fire_si_rows")


# ── Typed event times ───────────────────────────────────────────────────────
# Labels a claim document prints beside a time, by the EVENT they time. Never
# inferred: a time with no such label is not typed.
_EVENT_LABELS = (
    ("witness_notice_time", re.compile(r"(?:witness\w*\s+(?:noticed|saw|observed)|"
                                       r"guard\s+(?:noticed|saw|observed))", re.I)),
    ("loss_discovery_time", re.compile(r"(?:time\s+of\s+loss\s+notice|loss\s+(?:first\s+)?"
                                       r"noticed|first\s+noticed|discover\w*|noticed\s+(?:at|on))",
                                       re.I)),
    ("intimation_time_to_insurer", re.compile(r"(?:intimat\w*\s+(?:to\s+(?:the\s+)?insurer|"
                                              r"date|time|on)|claim\s+(?:registered|intimated|"
                                              r"lodged))", re.I)),
    ("intimation_time_to_surveyor", re.compile(r"(?:appoint\w*|deput\w*)\s+(?:date|time|on)",
                                               re.I)),
    ("loss_occurrence_time", re.compile(r"(?:date\s*(?:&|and)?\s*time\s+of\s+(?:loss|incident|"
                                        r"occurrence)(?!\s+notice)|time\s+of\s+(?:loss|incident|"
                                        r"occurrence)(?!\s+notice))", re.I)),
)


def event_times(passages: Sequence[Tuple[str, Optional[int], str]]) -> List[Dict[str, Any]]:
    """[{event_type, value, hm, source, page, confidence}] -- every time a claim
    document prints under a label naming its event. Two events may share a date;
    neither is ever relabelled as the other."""
    out: List[Dict[str, Any]] = []
    for doc, page, text in passages:
        flat = _clean(text)
        for ln in re.split(r"\n|(?<=</tr>)", flat):
            ln = re.sub(r"\s+", " ", ln).strip()
            if not ln:
                continue
            for etype, rx in _EVENT_LABELS:
                lm = rx.search(ln)
                if not lm:
                    continue
                tail = ln[lm.end():lm.end() + 80]
                tm = _TIME_RE.search(tail)
                if not tm:
                    break
                val = re.sub(r"^[\s:|\-]+", "", tail[:tm.end()]).strip()
                hm = _times_in(tail[tm.start():tm.end()])[0]
                rec = {"event_type": etype, "value": val, "hm": list(hm),
                       "source": doc, "page": page, "confidence": "labelled"}
                if rec not in out:
                    out.append(rec)
                break
    return out


def event_lines(times: Iterable[Dict[str, Any]]) -> List[str]:
    """VERIFIED-FACT lines for the narrative prompt, each event under its own name."""
    names = {"loss_occurrence_time": "Time the loss OCCURRED",
             "loss_discovery_time": "Time the loss was first NOTICED / discovered "
                                    "(NOT an intimation time)",
             "witness_notice_time": "Time a witness NOTICED it (NOT an intimation time)",
             "intimation_time_to_insurer": "Time the loss was INTIMATED to the insurer",
             "intimation_time_to_surveyor": "Time the survey was ASSIGNED to us"}
    return ["- %s: %s (%s%s)" % (names.get(t.get("event_type"), t.get("event_type")),
                                 t.get("value"), t.get("source"),
                                 (", page %s" % t["page"]) if t.get("page") else "")
            for t in times if isinstance(t, dict)]


if __name__ == "__main__":                                   # self-check, offline
    ev = Evidence([("JIR", 2, "Date & Time of loss notice : 02/10/2026 at 06:00 AM\n"
                    "Salvage condition (Wet / Burnt / Choked with smoke / Heat affected) : "
                    "Water Damage Condition\nWe noticed 02 ft water mark on wall.")],
                  quantities=[(20, "pkt"), (124, "pcs")], requested=["Udyam Certificate"],
                  received=["Aadhar Card"],
                  times=event_times([("JIR", 2, "Date & Time of loss notice : 02/10/2026 at "
                                      "06:00 AM")]))
    fl = {"flood"}
    assert _check("Stock was found burnt.", ev, fl, "x")
    assert not _check("We noticed a 2 ft water mark on the wall.", ev, fl, "x")
    assert _check("No evidence of forced entry was observed.", ev, fl, "x")
    assert _check("Spices totalling 144 units were damaged.", ev, fl, "x")
    assert _check("A copy of the Udyam Certificate was received.", ev, fl, "x")
    assert _check("The loss was intimated on 02-10-2026 at 06:00 AM.", ev, fl, "x")
    assert sum_quantities([(20, "packets"), (124, "pcs"), (8, "pkt")]) == {"pkt": 28.0, "pcs": 124.0}
    st = Evidence([("JIR", 1, "Fire at the shop; stock burnt.")], fire_ila=True, statement_pending=True,
                  statement_text="I saw thick black smoke rising from the rear shed.")
    assert _check("Thick black smoke was rising from the rear shed.", st, {"fire"}, "x")   # no figure
    assert not _check("Stock was burnt at the shop.", st, {"fire"}, "x")
    print("narrative_guard self-check OK")
