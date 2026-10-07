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

A clause can be removed instead of its whole sentence when the unsupported claim
sits in a trailing clause and what precedes it stands on its own (balanced
brackets); otherwise the sentence goes. Testimony (the quoted statement) and
manual edits are never touched by this layer.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SUPPORT_KEY = "_narrative_support"
EVENT_TIMES_KEY = "_event_times"
NOTE_TAG = "NARRATIVE_CLAIM_REMOVED"
VERSION = "ng1"

# ── Perils ──────────────────────────────────────────────────────────────────
_PERIL_CAUSE = {
    "fire": re.compile(r"\bfire\b|\bburn|\bblaze|\bflame|short[\s-]*circuit|\bsmoke", re.I),
    "flood": re.compile(r"flood|inundat|water[\s-]*logg|submerg|\bbaadh|बाढ़|बाढ", re.I),
    "storm": re.compile(r"storm|cyclone|tempest|hurricane|typhoon|\bgale\b|tornado", re.I),
    "burglary": re.compile(r"burglar|theft|\bstolen|robbery|house[\s-]*break|dacoit|"
                           r"\bloot", re.I),
    "lightning": re.compile(r"lightning", re.I),
    "earthquake": re.compile(r"earthquake|seismic", re.I),
    "water_damage": re.compile(r"pipe\s+burst|bursting|overflow|leakage|water\s+tank", re.I),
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
    nothing names one (the peril guard then stays silent)."""
    txt = " ".join(str((raw or {}).get(k) or "") for k in
                   ("cause_of_loss_brief", "cause_of_loss_short", "_fire_loss_brief"))
    sem = (raw or {}).get("fire_semantic")
    if isinstance(sem, str):
        try:
            sem = json.loads(sem or "{}")
        except ValueError:
            sem = {}
    if isinstance(sem, dict):
        txt += " " + str(sem.get("loss_nature") or "")
    m = re.search(r"Reported cause:\s*([^\n]+)", txt)
    txt = m.group(1) + " " + txt if m else txt
    return {p for p, rx in _PERIL_CAUSE.items() if rx.search(txt)}


def damage_word(raw: Dict[str, Any]) -> str:
    """'damaged/burnt' only for a fire loss; 'damaged' otherwise."""
    return "damaged/burnt" if "fire" in perils_of(raw) else "damaged"


# ── Evidence ────────────────────────────────────────────────────────────────
class Evidence:
    """The case evidence the guard checks against: claim-document passages (doc,
    page, text), the case record's values, the affected-item quantities, and the
    documents' recorded status."""

    def __init__(self, passages: Sequence[Tuple[str, Optional[int], str]],
                 values: Iterable[str] = (), quantities: Iterable[Tuple[float, str]] = (),
                 received: Iterable[str] = (), requested: Iterable[str] = (),
                 times: Iterable[Dict[str, Any]] = ()):
        self.passages = [(d, p, _clean(t)) for d, p, t in passages if str(t or "").strip()]
        self.text = "\n".join(t for _, _, t in self.passages)
        vals = " \n ".join(str(v) for v in values if v)
        self.all_text = self.text + "\n" + _clean(vals)
        self.quantities = [(float(q), _unit(u)) for q, u in quantities]
        # a same-unit sum of the evidence's own quantities is an authorised figure
        self.numbers = _numbers(self.all_text) | set(sum_quantities(self.quantities).values())
        self.received = [_doc_tokens(x) for x in received if _doc_tokens(x)]
        self.requested = [_doc_tokens(x) for x in requested if _doc_tokens(x)]
        self.times = [t for t in times if isinstance(t, dict)]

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
            return True
        return False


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
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(“\"'])")


def _sentences(body: str) -> List[str]:
    return [s for s in _SENT_SPLIT.split(body) if s.strip()]


def _balanced(s: str) -> bool:
    return s.count("(") == s.count(")") and s.count("“") == s.count("”")


# ── Rules ───────────────────────────────────────────────────────────────────
_NEG_RE = re.compile(
    r"\b(?:no|not|nor|without|never|absence\s+of|ruled\s+out)\b[^.;]{0,50}?\b"
    r"(evidence|signs?|traces?|indications?|forced|forcible|break[\s-]?in|malicious|"
    r"tamper\w*|third[\s-]?part(?:y|ies)|foul\s+play|sabotage|miscreants?)\b", re.I)
_NEG_NEAR = re.compile(r"\b(?:no|not|nil|none|without|never|absent)\b", re.I)

_PHYSICAL_RE = re.compile(
    r"\b(?:elevat\w*|raised\s+(?:platform|level|racks?|shelves|shelf)|pallets?|"
    r"(?:higher|upper)\s+(?:level|shelf|shelves|racks?|floor)s?|"
    r"above\s+the\s+(?:water|flood)\s+level|stored\s+at\s+(?:a\s+)?height|"
    r"moisture(?:\s+penetration)?|seepage|damp(?:ness)?|mou?ld\w*|fung\w*|swell\w*|"
    r"swollen|segregat\w*|salvag\w*|dried|drying|sun[\s-]*dried|rust\w*|"
    r"deteriorat\w*|decompos\w*|rott\w*|spoil\w*)\b", re.I)

_RECEIPT_RE = re.compile(
    r"\b(?:received|furnished|provided|submitted|collected|handed\s+over|produced|"
    r"made\s+available|obtained|verified|enclosed|shared)\b", re.I)
_DOC_WORD_RE = re.compile(r"\b(?:certificate|copy|copies|document|documents|bill|card|form|"
                          r"registration|proof|statement|list|lists|invoice|kyc)\b", re.I)

_TIME_RE = re.compile(r"\b(\d{1,2})[:.](\d{2})\s*(?:hrs?|hours)?\s*(am|pm|a\.m\.|p\.m\.)?|"
                      r"\b(\d{1,2})\s*(am|pm|a\.m\.|p\.m\.)", re.I)
_INTIMATE_RE = re.compile(r"\bintimat\w*|\breported\s+to\s+(?:the\s+)?(?:insurer|insurance)", re.I)
_TOTAL_RE = re.compile(r"\b(?:total(?:l?ing|led|s)?|aggregat\w*|altogether|in\s+all|"
                       r"sum\s+of|combined)\b\s*(?:of\s+|to\s+)?(?:rs\.?\s*|inr\s*)?"
                       r"(\d[\d,]*(?:\.\d+)?)", re.I)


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


def _check(sentence: str, ev: Evidence, perils: set, section: str) -> Optional[str]:
    """The reason this sentence states an unsupported material claim, or None."""
    s = sentence
    # PERIL language of a peril the loss is not
    if perils:
        for p, rx in _PERIL_LANGUAGE.items():
            if p in perils:
                continue
            if p == "flood" and "water_damage" in perils:
                continue
            if rx.search(s) and not ev.records(rx):
                return "PERIL_LANGUAGE_UNSUPPORTED (%s term in a %s loss)" % (
                    p, "/".join(sorted(perils)))
        if perils <= {"burglary"} and _PHYSICAL_DAMAGE_RE.search(s) \
                and not ev.records(_PHYSICAL_DAMAGE_RE):
            return "PERIL_LANGUAGE_UNSUPPORTED (physical damage in a theft loss)"
    # NEGATIVE finding nobody recorded
    m = _NEG_RE.search(s)
    if m:
        key = m.group(1).lower()
        obj = re.findall(r"[a-z]{4,}", s[m.end():m.end() + 40].lower())[:2]
        words = [w for w in ([key] if key not in ("evidence", "sign", "signs", "trace",
                                                    "traces", "indication", "indications")
                             else []) + obj if w]
        supported = False
        for w in words:
            for hit in re.finditer(re.escape(w[:6]), ev.text, re.I):
                win = ev.text[max(0, hit.start() - 60):hit.end() + 60]
                if _NEG_NEAR.search(win):
                    supported = True
                    break
            if supported:
                break
        if not supported:
            return "NEGATIVE_FINDING_UNSUPPORTED"
    # NUMBERS: every figure in the evidence; a TOTAL a total the evidence prints
    # or a same-unit sum of its own quantities
    for tm in _TOTAL_RE.finditer(s):
        n = _num(tm.group(1))
        if n is None:
            continue
        printed = any(_num(x.group(1)) == n for x in re.finditer(
            r"\btotal\b[^\n\d]{0,40}?(\d[\d,]*(?:\.\d+)?)", ev.all_text, re.I))
        summed = n in set(sum_quantities(ev.quantities).values())
        if not (printed or summed):
            return "TOTAL_UNSUPPORTED (%s is not a total the documents print or a same-unit sum)" \
                % tm.group(1)
    for nm in _NUM_RE.finditer(s):
        v = _num(nm.group(0).rstrip(",."))
        if v is None or v in ev.numbers:
            continue
        return "NUMBER_UNSUPPORTED (%s)" % nm.group(0)
    # PHYSICAL conditions nobody recorded
    for pm in _PHYSICAL_RE.finditer(s):
        if not ev.records(re.compile(re.escape(pm.group(0)[:6]), re.I)):
            return "PHYSICAL_CONDITION_UNSUPPORTED (%s)" % pm.group(0)
    # DOCUMENT STATUS
    if _RECEIPT_RE.search(s):
        if section == "about_the_insured" and _DOC_WORD_RE.search(s):
            return "DOCUMENT_STATUS_OUT_OF_SECTION (About the Insured describes the insured)"
        low = set(re.findall(r"[a-z]+", s.lower()))
        for req in ev.requested:
            if req and req <= low and not any(req <= r or r <= req for r in ev.received if r):
                return "DOCUMENT_STATUS_UNSUPPORTED (%s is recorded as requested, not received)" \
                    % " ".join(sorted(req))
    # TIME re-labelled as intimation
    if _INTIMATE_RE.search(s) and ev.times:
        for t in _times_in(s):
            kinds = {x.get("event_type") for x in ev.times if tuple(x.get("hm") or ()) == t}
            if kinds and not any(str(k).startswith("intimation") for k in kinds):
                return "EVENT_TIME_RELABELLED (%02d:%02d is recorded as %s, not intimation)" % (
                    t[0], t[1], "/".join(sorted(str(k) for k in kinds)))
    return None


def _guard_sentence(s: str, ev: Evidence, perils: set, section: str) -> Tuple[str, Optional[str]]:
    """(kept text, reason) -- the whole sentence, a trimmed sentence, or '' with
    the reason it went."""
    why = _check(s, ev, perils, section)
    if not why:
        return s, None
    if why.startswith("EVENT_TIME_RELABELLED"):
        # the recorded event, under its own name, in place of the relabelled one
        t = _times_in(s)
        hit = next((x for x in ev.times if tuple(x.get("hm") or ()) in t
                    and x.get("event_type") in ("loss_discovery_time", "witness_notice_time")), None)
        if hit:
            return "The loss was reportedly first noticed on %s." % hit.get("value"), why
        return "", why
    parts = re.split(r",\s+(?=(?:with|which|while|and|as|where|whereas|including|"
                     r"all\s+of\s+which|but)\b)", s)
    for k in range(len(parts) - 1, 0, -1):
        head = ", ".join(parts[:k]).rstrip(" ,;:")
        if len(head.split()) >= 5 and _balanced(head) and not _check(head + ".", ev, perils, section):
            if re.match(r"and\b", parts[k]) and ", " in head:
                # 'A, B, and <cut>' -> 'A and B': the list keeps its conjunction
                head = " and ".join(head.rsplit(", ", 1))
            return head + ".", why
    return "", why


def _support(s: str, ev: Evidence) -> List[Dict[str, Any]]:
    words = {w for w in re.findall(r"[a-z]{4,}", s.lower())} - _STOP
    best = []
    for d, p, t in ev.passages:
        tl = t.lower()
        hit = sorted(w for w in words if w in tl)
        if hit:
            best.append((len(hit), d, p, hit))
    best.sort(key=lambda x: -x[0])
    return [{"document": d, "page": p, "support": ", ".join(h[:8])} for _, d, p, h in best[:1]]


_STOP = {"that", "with", "this", "were", "which", "from", "have", "been", "there", "their",
         "during", "into", "also", "being", "said", "such", "these", "those", "where", "while",
         "about", "approximately", "survey", "insured", "premises", "stated", "reportedly"}


def guard_text(text: str, ev: Evidence, perils: set, section: str
               ) -> Tuple[str, List[Dict[str, Any]]]:
    """(guarded text, sentence records). Bullet markers and paragraphs kept; a
    bullet whose every sentence went is dropped."""
    recs: List[Dict[str, Any]] = []
    out_lines = []
    for line in str(text or "").split("\n"):
        m = _LEAD_RE.match(line)
        lead, body = (m.group(1), line[m.end():]) if m else ("", line)
        if not body.strip():
            out_lines.append(line)
            continue
        keep = []
        for sent in _sentences(body):
            new, why = _guard_sentence(sent.strip(), ev, perils, section)
            if new:
                keep.append(new)
                recs.append({"section": section, "text": new, "status": "kept",
                             "evidence": _support(new, ev),
                             **({"trimmed": sent.strip(), "reason": why} if why else {})})
            else:
                recs.append({"section": section, "text": sent.strip(), "status": "removed",
                             "reason": why})
        if keep:
            out_lines.append(lead + " ".join(keep))
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()
    return out, recs


GUARDED_KEYS = ("fire_circumstances", "fire_nature_extent", "fire_observations",
                "fire_pp_cause", "about_the_insured")


def apply(fields: Dict[str, Any], prov: Dict[str, Any], ev: Evidence,
          keys: Sequence[str] = GUARDED_KEYS) -> List[Dict[str, Any]]:
    """Guard every model-written section in `keys` in place. A value the surveyor
    typed (manual provenance) is never touched. Writes SUPPORT_KEY (JSON, surveyor
    only) and the NARRATIVE_CLAIM_REMOVED notes into _coverage_notes; returns the
    sentence records."""
    perils = perils_of(fields)
    recs: List[Dict[str, Any]] = []
    for k in keys:
        v = fields.get(k)
        if not isinstance(v, str) or not v.strip():
            continue
        if str(((prov or {}).get(k) or {}).get("source") or "") in ("manual", "user", "user_saved"):
            continue
        new, r = guard_text(v, ev, perils, k)
        recs += r
        if new != v:
            fields[k] = new
    removed = [r for r in recs if r["status"] == "removed" or r.get("trimmed")]
    fields[SUPPORT_KEY] = json.dumps({"version": VERSION, "perils": sorted(perils),
                                      "sentences": recs}, ensure_ascii=False)
    prev = [n.strip() for n in str(fields.get("_coverage_notes") or "").split(";")
            if n.strip() and not n.strip().startswith(NOTE_TAG)]
    notes = ["%s: %s - '%s'" % (NOTE_TAG, r["section"], re.sub(
        r"[;\s]+", " ", (r.get("trimmed") or r["text"]))[:140] + " (" + str(r.get("reason")
        or "").replace(";", ",") + ")") for r in removed]
    if prev or notes:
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


def evidence_for(repo: Dict[str, Any], fields: Dict[str, Any],
                 exclude_docs: Iterable[str] = ()) -> Evidence:
    """The case's evidence for the guard: claim-document passages, the authoritative
    case values, the affected-item quantities, received / requested documents and
    the typed event times (event_times)."""
    passages = passages_from_bundle(str((repo or {}).get("_cache_bundle") or ""), exclude_docs)
    narrative = set(GUARDED_KEYS) | {"fire_eyewitness", "fire_statement", SUPPORT_KEY,
                                     "_coverage_notes", "fire_observations_final",
                                     "ila_occurrence", "preamble", "fire_preamble",
                                     "incident_in_brief", "cause_of_loss", "our_observations",
                                     "nature_extent_of_damage", "observation_and_findings",
                                     "page1_survey_brief", "project_description",
                                     "item_description", "fire_insured_claim",
                                     "fire_provision_text", "insured_claim",
                                     "fire_semantic", "_fire_seed", "_regarding_full"}
    values = [str(v) for k, v in (fields or {}).items()
              if k not in narrative and isinstance(v, (str, int, float))
              and not str(k).startswith("fire_pp_")]
    qty = []
    for ln in str((fields or {}).get("item_quantity") or "").split("\n"):
        m = _QTY_LINE.search(ln.strip())
        if m and _num(m.group(1)) is not None:
            qty.append((_num(m.group(1)), m.group(2)))
    received = [str(x) for x in _json_list((fields or {}).get("documents_collected"))]
    received += [re.sub(r"\.\w+$", "", str(d)) for d in ((repo or {}).get("documents") or {})]
    requested = [str(x) for x in _json_list((fields or {}).get("documents_requested"))]
    times = _json_list((fields or {}).get(EVENT_TIMES_KEY)) or event_times(passages)
    return Evidence(passages, values, qty, received, requested, times)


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
    print("narrative_guard self-check OK")
