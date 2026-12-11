"""Canonical report-text layer — ONE implementation, every consumer.

Three concerns that were previously solved (inconsistently) inside the PDF
renderer, the DOCX renderer, the prefetch cleaner and the frontend:

  MONEY     every rendered amount is "Rs. <Indian-grouped>"
  LISTS     one canonical list representation: bullet vs ordered, explicit
            nesting level, exactly one marker per item, never both
  ENGLISH   report data is English regardless of the source document language

Nothing here extracts, judges or invents. Every function is deterministic,
offline and idempotent: running it twice changes nothing.

Import from backend only. The frontend consumes the canonical text that these
functions already produced upstream.
"""
from __future__ import annotations

import re
import unicodedata
from typing import List, NamedTuple

# ─────────────────────────────────────────────────────────────────────────────
# MONEY — one formatter for every rendered amount
# ─────────────────────────────────────────────────────────────────────────────
# Presentation only. Nothing here changes a calculation, a stored figure or a
# numeric comparison; it decides how an already-decided number is printed.

# "INR-105723/-" (a form's dash after the currency mark) is the same marked amount.
_CUR_PREFIX_RE = re.compile(r"^\s*(?:₹\s*|inr\.?\s*|rs\.?\s*)+(?:-\s*(?=\d))?", re.I)
_BARE_AMT_RE = re.compile(r"^\d[\d,]*(?:\.\d+)?(?:\s*/-)?$")


def group_inr(digits: str) -> str:
    """Indian digit grouping (last three digits, then pairs). Input may already
    be grouped, correctly or not; the grouping is always recomputed."""
    s = (digits or "").strip().replace(",", "")
    neg = s.startswith("-")
    if neg:
        s = s[1:]
    frac = ""
    if "." in s:
        s, _, frac = s.partition(".")
        frac = "." + frac if frac else ""
    if not s.isdigit():
        return digits
    s = s.lstrip("0") or "0"
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return ("-" if neg else "") + s + frac


def _trim_zero_paise(amount: str) -> str:
    """A whole-rupee figure prints without its .00 tail; a real paise value is
    kept. (Examples live in tools/test_report_text.py, not here: a production
    module must carry no case figures.)"""
    return re.sub(r"\.0+(?=\s*(?:/-)?$)", "", amount)


def fmt_money(v) -> str:
    """Render one monetary field as "Rs. <grouped>".

    Accepts an int, a float, a bare numeric string, an already-prefixed value
    and prose. Prose that merely CONTAINS a figure (a percentage-of-claim
    excess with a stated minimum, say) is not a single amount, so it is routed
    through money_in_text instead of being prefixed as a whole. Blank stays
    blank; a non-numeric value is returned untouched.
    """
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        s = f"{v:.2f}" if isinstance(v, float) else str(v)
    else:
        s = str(v).strip()
    if not s:
        return ""
    body = _CUR_PREFIX_RE.sub("", s).strip()
    if _BARE_AMT_RE.match(body):
        return "Rs. " + _trim_zero_paise(group_inr(body.rstrip("-").rstrip("/").strip()))
    return money_in_text(s)


# A currency-marked figure ANYWHERE in prose. Only marked figures are touched:
# a bare number in prose may be a quantity, a capacity or a count, and guessing
# would print "Rs." on a panel count.
_MONEY_IN_TEXT_RE = re.compile(
    r"(?:₹|\bINR\b\.?|\bRs\b\.?|\bRupees\b)\s*"
    r"(\d[\d,]*(?:\.\d+)?)",
    re.I)


def money_in_text(s: str) -> str:
    """Normalise every currency-marked figure inside *s* to "Rs. <grouped>".

    Leaves unmarked numbers alone. Idempotent: "Rs. 3,35,214" re-normalises to
    itself.
    """
    if not s:
        return s
    s = str(s)

    def _sub(m):
        return "Rs. " + _trim_zero_paise(group_inr(m.group(1)))

    return _MONEY_IN_TEXT_RE.sub(_sub, s)


# ─────────────────────────────────────────────────────────────────────────────
# LISTS — one canonical representation
# ─────────────────────────────────────────────────────────────────────────────
# The canonical text form (what is stored, shown in the Report Builder and
# handed to both renderers) is one item per line:
#
#   level 1 bullet   "• text"
#   level 2 bullet   "◦ text"
#   ordered          "1. text"   (the source's own numbering, preserved)
#   heading / prose  the line itself, no marker
#
# The renderers turn a marker into a real hanging-indent list item. They never
# have to decide what KIND of list a line belongs to — that is decided here,
# once.

BULLET = "•"       # • level 1
SUB_BULLET = "◦"   # ◦ level 2
_BULLET_GLYPHS = "•➤●▪○►‣∙⁃◦"
_BULLET_CLASS = re.escape(_BULLET_GLYPHS)

# Ordered markers, as the source prints them: 1. 1) (1) a. a) i. iv)
_ORDERED_RE = re.compile(r"^\(?(\d{1,3}|[a-zA-Z]|[ivxlcIVXLC]{1,5})[.)]\s+")
# A leading bullet glyph, optionally repeated ("• ➤ x" from two passes).
_LEAD_BULLET_RE = re.compile(rf"^\s*(?:[{_BULLET_CLASS}]\s*)+")
# Inline marker mid-line: several items flattened onto one line by extraction.
_INLINE_BULLET_RE = re.compile(rf"(?<=\S)\s+[{_BULLET_CLASS}]\s+")
# Only applied to a line already identified as a list line, so the blast radius
# is bounded: a marker must follow real content and precede a word.
_INLINE_ORDERED_RE = re.compile(r"(?<=[^\s\d,.])\s+(\d{1,3}[.)])\s+(?=[A-Za-z])")


class ListItem(NamedTuple):
    text: str
    level: int          # 1 = top level, 2 = nested
    kind: str           # "bullet" | "ordered" | "plain"
    marker: str         # "" for bullet/plain, the source marker for ordered


def _indent_level(raw_line: str) -> int:
    """Nesting from leading whitespace or from the sub-bullet glyph."""
    lead = len(raw_line) - len(raw_line.lstrip(" \t"))
    stripped = raw_line.lstrip(" \t")
    if stripped.startswith(SUB_BULLET):
        return 2
    return 2 if lead >= 3 else 1


def parse_list(text: str) -> List[ListItem]:
    """Split *text* into canonical list items.

    The single place that decides bullet-vs-ordered. Rules, in order:

      1. A line whose content begins with a source ordered marker IS ordered.
         Any bullet glyph in front of it is extraction noise and is dropped —
         this is what produced "• 1. First point".
      2. A line beginning with a bullet glyph and no ordered marker is a
         bullet, at the level its glyph/indent implies.
      3. Anything else is plain (a heading, or a paragraph).
      4. Items flattened onto one line are split back apart, so numbered items
         can never print side by side.
    """
    if not text:
        return []
    out: List[ListItem] = []
    for raw in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not raw.strip():
            out.append(ListItem("", 1, "plain", ""))
            continue
        level = _indent_level(raw)
        body = _LEAD_BULLET_RE.sub("", raw).strip()
        had_bullet = body != raw.strip()
        is_ordered_line = bool(_ORDERED_RE.match(body))
        # Split a flattened run into separate items before classifying.
        pieces = [body]
        if had_bullet or is_ordered_line:
            pieces = [p for p in _INLINE_BULLET_RE.split(body) if p.strip()]
            pieces = [q for p in pieces
                      for q in _INLINE_ORDERED_RE.sub(r"\n\1 ", p).split("\n")
                      if q.strip()]
        for piece in pieces:
            piece = _LEAD_BULLET_RE.sub("", piece).strip()
            m = _ORDERED_RE.match(piece)
            if m:
                out.append(ListItem(piece[m.end():].strip(), level,
                                    "ordered", m.group(0).strip()))
            elif had_bullet:
                out.append(ListItem(piece, level, "bullet", ""))
            else:
                out.append(ListItem(piece, level, "plain", ""))
    return out


def render_list(items: List[ListItem]) -> str:
    """Canonical text form of parsed items. Exactly one marker per item."""
    lines = []
    for it in items:
        if not it.text:
            lines.append("")
        elif it.kind == "ordered":
            lines.append(f"{it.marker} {it.text}")
        elif it.kind == "bullet":
            lines.append(f"{SUB_BULLET if it.level >= 2 else BULLET} {it.text}")
        else:
            lines.append(it.text)
    return "\n".join(lines)


def normalize_list_text(text: str) -> str:
    """parse_list + render_list. The function every consumer calls.

    Idempotent, so it is safe at more than one choke point:

        "➤ a\n• 1. b\n1. c  2. d"
        -> "• a\n1. b\n1. c\n2. d"
    """
    if not text or not isinstance(text, str):
        return text
    if not any(ch in text for ch in _BULLET_GLYPHS) and "\n" not in text \
       and not _ORDERED_RE.match(text.lstrip()):
        return text        # plain single-line value: nothing to normalise
    return render_list(parse_list(text))


def is_list_text(text: str) -> bool:
    """True when *text* carries at least one real list item."""
    return any(it.kind in ("bullet", "ordered") for it in parse_list(text or ""))


# ─────────────────────────────────────────────────────────────────────────────
# ENGLISH — the report language never follows the document language
# ─────────────────────────────────────────────────────────────────────────────
# Translation itself belongs upstream, where the model reads the document and
# is instructed to answer in English (see the repo_narrative / doc_repo prompt
# rules). This layer is the deterministic backstop for what still arrives in a
# source script: it removes unsupported source-language prose rather than
# inventing a translation, and it never touches an identifier.
_NON_LATIN = (
    "ऀ-ॿ"   # Devanagari
    "ঀ-৿"   # Bengali / Assamese
    "਀-੿"   # Gurmukhi
    "઀-૿"   # Gujarati
    "଀-୿"   # Odia
    "஀-௿"   # Tamil
    "ఀ-౿"   # Telugu
    "ಀ-೿"   # Kannada
    "ഀ-ൿ"   # Malayalam
)
_NON_LATIN_RE = re.compile(f"[{_NON_LATIN}]")
# A parenthetical that is wholly source-script: a gloss beside English text
# ("Copper bus-bar plates (<devanagari>)"). The English already carries the fact.
_SCRIPT_GLOSS_RE = re.compile(
    f"\\s*[(\\[]\\s*[^()\\[\\]]*[{_NON_LATIN}][^()\\[\\]]*\\s*[)\\]]")
# Malformed / undisplayable output from a bad decode or a font-less glyph.
_BAD_CHARS_RE = re.compile("[�\x00-\x08\x0b\x0c\x0e-\x1f\x7f\xad​-‏]")
# An identifier must survive verbatim, so a segment containing one is never
# dropped for script reasons.
_IDENTIFIER_RE = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9/_-]{4,}"          # policy / claim / serial / model
    r"|\b\d{4,}\b"                            # any long number
    r"|[\w.+-]+@[\w-]+\.[\w.]+",              # e-mail
    re.I)


def _script_ratio(s: str) -> float:
    letters = [c for c in s if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if _NON_LATIN_RE.match(c)) / len(letters)


def has_non_english(s: str) -> bool:
    return bool(s) and bool(_NON_LATIN_RE.search(str(s)))


# Sentence-level segments of one line ('।' ends a Hindi sentence): the unit the
# backstop keeps or drops, and the unit the report-language check names.
LANG_SEGMENT_RE = re.compile(r"(?<=[.!?;])\s+|(?<=।)\s*")
_SRC_PUNCT = "।॥"


def source_script_words(s) -> List[str]:
    """Every whitespace-separated word of `s` carrying a source-script letter or
    numeral (its punctuation alone is not a word), outer punctuation trimmed."""
    out = []
    for tok in str(s or "").split():
        if any(_NON_LATIN_RE.match(c) and c not in _SRC_PUNCT for c in tok):
            tok = tok.strip(".,;:!?()[]{}\"'“”‘’।॥-–—")
            if tok:
                out.append(tok)
    return out


def english_split(s: str, threshold: float = 0.34):
    """(the English backstop's text, what it removed) for one report value.

    * a wholly source-script parenthetical gloss is dropped (the English beside
      it already states the fact);
    * a sentence or line that is mostly source script and carries no identifier
      is dropped — omitting unsupported detail, never guessing a translation;
    * a segment carrying an identifier is kept verbatim, script and all;
    * malformed / undisplayable characters are removed.

    `removed` lists each dropped piece verbatim ({'text', 'gloss'}), so the Fire
    ILA's report-language check names it instead of losing it silently. Nothing
    is translated here and nothing is added. A value that is already English is
    returned unchanged.
    """
    if not s or not isinstance(s, str):
        return s, []
    s = unicodedata.normalize("NFC", _BAD_CHARS_RE.sub("", s))
    if not _NON_LATIN_RE.search(s):
        return s, []
    removed = [{"text": m.group(0).strip(), "gloss": True} for m in _SCRIPT_GLOSS_RE.finditer(s)]
    s = _SCRIPT_GLOSS_RE.sub("", s)

    kept_lines = []
    for line in s.split("\n"):
        if not _NON_LATIN_RE.search(line):
            kept_lines.append(line)
            continue
        # Sentence-level, so one source-script sentence does not cost the
        # English sentences beside it.
        keep = []
        for p in LANG_SEGMENT_RE.split(line):
            if not _NON_LATIN_RE.search(p) or _IDENTIFIER_RE.search(p) or _script_ratio(p) < threshold:
                keep.append(p)
            elif p.strip():
                removed.append({"text": p.strip(), "gloss": False})
        joined = " ".join(x for x in (p.strip() for p in keep) if x)
        if joined:
            kept_lines.append(joined)
    out = "\n".join(kept_lines)
    return re.sub(r"[ \t]{2,}", " ", out).strip(), removed


def to_english_text(s: str, threshold: float = 0.34) -> str:
    """Deterministic English backstop for one report value (english_split's text)."""
    return english_split(s, threshold)[0]


# ─────────────────────────────────────────────────────────────────────────────
# PARTIES — a legal entity's name ends at its legal-form suffix
# ─────────────────────────────────────────────────────────────────────────────
# Insured and insurer are stored as "NAME\nADDRESS". Documents and combined API
# values run the unit, plot, sector or city on after the legal form ("X LTD-
# Unit-II", "X Ltd. Plot 7 Sector 9 ..."). Text after the LAST legal-form
# suffix of the name line is address, never name: it moves to the head of the
# address block and nothing is dropped. A name with no legal-form suffix (a
# proprietorship) is left as it is — there is no safe place to cut it.
# ponytail: suffix heuristic; a trade name printed after "Ltd." moves to the
# address too. Acceptable: nothing is lost and the legal name stays exact.
_LEGAL_FORM_RE = re.compile(
    r"(?:\b(?:co|company)\.?\s+)?(?:\b(?:private|pvt|public)\.?\s*)?"
    r"(?:\(\s*opc\s*\)\s*)?"
    r"\b(?:limited\s+liability\s+partnership|limited|ltd|llp|llc|plc|"
    r"incorporated|inc|corporation|corp)\b\.?"
    r"|&\s*co\b\.?", re.I)


def _alnum(s: str) -> str:
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


# Document furniture that is never part of a party's address: a running page
# marker or the policy wording that follows it ("... Company Limited Page 2 of 4
# AGREED BANK CLAUSE Terrorism ..."). A text layer that reads one page per line
# runs the next page's header into the insurer's name line; what follows the
# legal form there is not an address. An address line is cut at the first
# such marker, and dropped when nothing address-like precedes it.
_PARTY_NOISE_RE = re.compile(
    r"\bpage\s*\d+\s*(?:of|/)\s*\d+\b|\b(?:clauses?|endorsements?|exclusions?|"
    r"warrant(?:y|ies|ed)|terrorism|coverages?|deductibles?|premium|sum\s+insured|"
    r"attached\s+to\s+and\s+forming)\b", re.I)


def _party_address_lines(lines) -> list:
    out = []
    for ln in lines:
        ln = clean_address(_PARTY_NOISE_RE.split(ln, maxsplit=1)[0]).strip(" \t,;:-–—")
        if ln:
            out.append(ln)
    return out


def split_party(value) -> tuple:
    """(legal name, address) of an insured / insurer value.

    Deterministic, idempotent. The name keeps any "M/s." prefix it carries;
    the address is the remaining lines joined by newlines ("" when none)."""
    lines = [ln.strip() for ln in str(value or "").split("\n") if ln.strip()]
    if not lines:
        return "", ""
    head, rest = lines[0], lines[1:]
    runs = list(_LEGAL_FORM_RE.finditer(head))
    if runs and runs[-1].start() > 0:
        tail = head[runs[-1].end():].strip(" \t,;:-–—.")
        tail = re.sub(r"^\((.*)\)$", r"\1", tail).strip()
        if tail:
            head = head[:runs[-1].end()].rstrip(" ,;:-–—")
            if _alnum(tail) not in _alnum(" ".join(rest)):
                rest = ([tail + ", " + rest[0]] + rest[1:]) if rest else [tail]
    return head, "\n".join(_party_address_lines(rest))


def canonical_party(value) -> str:
    """"NAME\nADDRESS" with the name cut at its legal form (see split_party)."""
    name, addr = split_party(value)
    return name + ("\n" + addr if addr else "")


def merge_party(authoritative, other="") -> str:
    """The authoritative value's legal NAME (the website API's), with its own
    address when it carries one, else `other`'s address (a document's). The
    name is never taken from `other` while the authoritative one exists."""
    name, addr = split_party(authoritative)
    if not name:
        return canonical_party(other)
    if not addr:
        addr = split_party(other)[1]
    return name + ("\n" + addr if addr else "")


_HONORIFIC_RE = re.compile(
    r"^\s*(?:m\s*/\s*s|mr|mrs|ms|miss|master|shri|shree|sri|sh|smt|shrimati|srimati|"
    r"kumari|km|dr|late)\b\.?\s*", re.I)
_TRADE_WORD_RE = re.compile(
    r"\b(?:enterprises?|traders?|trading|stores?|agenc(?:y|ies)|industr(?:y|ies)|sons|"
    r"brothers|bros|associates|foundation|services|solutions|works|mills|udyog|mart|"
    r"centre|center|company|co)\b", re.I)
# Where a person's NAME ends and what the document says ABOUT them begins: a
# relationship (S/O, D/O, W/O, H/O, C/O, R/O, "son of", "wife of", "care of",
# "resident of"), a comma, a parenthesis, a colon, a line break or an age.
# Everything from the first of these on is context, never name.
_PERSON_CONTEXT_RE = re.compile(
    r"\s*(?:[,;:(\[\n]|\b[sdwhcr]\s*/\s*o\b\.?|\b(?:son|daughter|wife|husband|"
    r"widow|care|resident)\s+of\b|\baged?\s*[:\-]?\s*\d)", re.I)


def person_name_core(value) -> str:
    """The NAME a document gives a person, without the honorific in front of
    it and without the relationship / address / age that follows it.

    "Sri A B C, S/O Sri D C" + address  ->  "A B C"
    "Smt. A B W/O B C"                  ->  "A B"
    Deterministic; the name's own words and spelling are never changed."""
    v = str(value or "").strip()
    m = _PERSON_CONTEXT_RE.search(v)
    if m:
        v = v[:m.start()]
    prev = None
    while prev != v:                       # "Mr. Dr. X" / "Shri Sri X"
        prev, v = v, _HONORIFIC_RE.sub("", v, count=1)
    return re.sub(r"\s+", " ", v).strip(" .-")


def extend_person_name(name: str, doc_names, min_docs: int = 2) -> tuple:
    """(name, [supporting document values]) -- a PERSON's name completed from
    the documents when the authoritative value is a shortened form of it.

    "Ravi Kumar" + documents saying "RAVI KUMAR SINGH" -> "Ravi Kumar
    Singh". Every value is compared on its person_name_core -- honorifics,
    S/O / D/O / W/O relationships, addresses after a comma are context, not
    name, so "Sri Ravi Kumar Singh, S/O Sri X" supports the same completion
    as "RAVI KUMAR SINGH". Only when: the name carries no legal form (an
    entity's legal name is never altered); at least `min_docs` document values
    agree on the SAME completion and none offers a different one; the
    completion is whole words after the name in a spaced document value; and
    no trade word ("Enterprises", "Stores") is involved -- a trade name is a
    different party. Otherwise the name is returned unchanged. Nothing is
    invented, and the longest string is never preferred for being longest."""
    name = str(name or "").strip()
    if not name or _LEGAL_FORM_RE.search(name) or _TRADE_WORD_RE.search(name):
        return name, []
    base = _alnum(person_name_core(name))
    if len(base) < 4:
        return name, []
    rems: dict = {}
    for d0 in doc_names or []:
        d = person_name_core(str(d0 or "").split("\n")[0])
        if not d or _LEGAL_FORM_RE.search(d) or _TRADE_WORD_RE.search(d):
            continue
        c = _alnum(d)
        if c.startswith(base) and len(c) > len(base) and c[len(base):].isalpha():
            rems.setdefault(c[len(base):], []).append(d)
    if len(rems) != 1:
        return name, []
    rem, support = next(iter(rems.items()))
    if len(support) < min_docs or len(rem) < 2:
        return name, []
    # The completion must be WHOLE WORDS in a spaced document value.
    for d in support:
        toks = d.split()
        for n in range(1, len(toks)):
            if _alnum(" ".join(toks[:n])) == base and _alnum(" ".join(toks[n:])) == rem:
                extra = " ".join(toks[n:])
                extra = extra.upper() if name.isupper() else " ".join(
                    t[:1].upper() + t[1:].lower() for t in extra.split())
                return name + " " + extra, support
    return name, []


# ─────────────────────────────────────────────────────────────────────────────
# IDENTIFIERS survive text cleanup
# ─────────────────────────────────────────────────────────────────────────────
# Markdown emphasis with underscores opens and closes OUTSIDE a word. The old
# `_{1,2}(.*?)_{1,2}` also ate the underscores INSIDE identifiers: the note tag
# FIRE_LOSS_LOCATION became FIRELOSSLOCATION (so the writer that owns FIRE_
# notes could no longer recognise and replace its own, and they accumulated),
# and a file name like "scan_17_pm" lost its separators.
MD_UNDERSCORE_RE = re.compile(
    r"(?<![A-Za-z0-9_])_{1,2}(?=\S)(.+?)(?<=\S)_{1,2}(?![A-Za-z0-9_])", re.DOTALL)
# A number run into its UNIT ("20MW", "11KV", "5HP") gets a space. A token that
# is an IDENTIFIER -- letters before the digits, or digits after the letters
# ("3A450975", "MH12AB", "OG26A7") -- is never split, and neither is an
# ordinal ("1ST").
NUM_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d[\d.,]*)(?!(?:ST|ND|RD|TH)\b)([A-Z][A-Za-z]*)(?![A-Za-z0-9])")
# A token right after an identifier LABEL is an identifier, never a quantity: a
# voyage number's direction letter ('voyage 41207N'), 'Model No. 3KW', 'Seal No.
# 778AB' keep their form.
_ID_LABEL_BEFORE = re.compile(
    r"\b(?:voy(?:age)?|igm|seal|serial|s/?n|model|part|job|ref(?:erence)?|container|vehicle|"
    r"reg(?:istration|n)?|invoice|bill|b/?l|lr|gr|challan|docket|awb|flight|tally\s+sheet|"
    r"no|number)\b\.?(?:\s*(?:no\b\.?|number\b))?\s*[:#.\-–]*\s*$", re.I)


def space_number_units(text: str) -> str:
    """'20MW' -> '20 MW' (NUM_UNIT_RE); a token right after an identifier label stays whole."""
    def sub(m: "re.Match") -> str:
        if _ID_LABEL_BEFORE.search(text[max(0, m.start() - 32):m.start()]):
            return m.group(0)
        return m.group(1) + " " + m.group(2)
    return NUM_UNIT_RE.sub(sub, text or "")


# ─────────────────────────────────────────────────────────────────────────────
# CLIENT TEXT — no extraction scaffolding
# ─────────────────────────────────────────────────────────────────────────────
# A citation whose document name was lost (a name that was wholly source-script
# and dropped by to_english_text, or never filled) is an empty "(Annexure: )".
# It cites nothing, so it goes -- a citation that names a document is kept.
_EMPTY_ANNEX_RE = re.compile(
    r"[ \t]*\(\s*(?:attached\s+as\s+)?\(\s*annexure\s*[:\-–]?\s*\)\s*\)"
    r"|[ \t]*(?:,\s*)?attached\s+as\s+\(\s*annexure\s*[:\-–]?\s*\)"
    r"|[ \t]*\(\s*annexure\s*[:\-–]?\s*\)", re.I)
# Language about the EXTRACTION rather than the evidence, at the head of a
# sentence: "According to the extracted text, the loss occurred ..." states the
# fact behind a description of our own pipeline. Only these generic wordings
# are removed; a real source ("As per FIR ...", "The policy schedule states
# ...") names a document and is never touched.
_META_LEAD_RE = re.compile(
    r"(?:(?:according\s+to|as\s+per|based\s+on)\s+(?:the\s+)?"
    r"(?:extracted|ocr(?:'d|-read)?|scanned|digiti[sz]ed)\s+(?:text|data|output|content)"
    r"|(?:the\s+)?(?:extracted|ocr(?:'d)?)\s+(?:text|data)\s+"
    r"(?:states?|shows?|indicates?|mentions?|says?)(?:\s+that)?"
    r"|the\s+(?:uploaded\s+)?documents?\s+(?:says?|states?)\s+that)"
    r"\s*[,:]?\s*", re.I)
# Only at the head of a sentence, line or list item.
_META_AT_HEAD_RE = re.compile(
    r"(?:^|(?<=[.!?]\s)|(?<=[•◦]\s))(?:" + _META_LEAD_RE.pattern + r")(\S)",
    re.I | re.M)


def strip_extraction_language(s: str) -> str:
    """Remove empty annexure citations and extraction meta-language; the fact
    the sentence states is kept and its first letter capitalised."""
    if not s or not isinstance(s, str):
        return s
    out = _EMPTY_ANNEX_RE.sub("", s)
    return _META_AT_HEAD_RE.sub(lambda m: m.group(1).upper(), out)


def canonical_report_text(s: str) -> str:
    """English + canonical money + canonical lists, in that order.

    The one call a report-data writer makes. Order matters: language first (so
    a dropped segment cannot leave a stray marker), then money, then lists (so
    the marker pass sees the final text).
    """
    if not s or not isinstance(s, str):
        return s
    return normalize_list_text(money_in_text(strip_extraction_language(to_english_text(s))))


# ─────────────────────────────────────────────────────────────────────────────
# SOURCE SOFT WRAPS — a PDF's visual line breaks are not report structure
# ─────────────────────────────────────────────────────────────────────────────
# A policy schedule printed "Plant &\nMachinery,lift,gen.set,painting\nbooth":
# the line breaks are where the PDF column ended. Carried into a justified Word
# paragraph each one is a manual line break, and Word stretches the line that
# ends in it to the full measure -- the giant word gaps. A comma with no space
# after it glues a run of words into one unbreakable token, which stretches the
# line BEFORE it the same way. Deterministic; structure is kept: a blank line
# (paragraph), a list item, a line that closes a sentence and a "Label:" line
# are never joined. Never applied to an address (its lines are intended).
_WRAP_MARKER_RE = re.compile(
    rf"^\s*(?:[{_BULLET_CLASS}\-*]\s|\(?(?:\d{{1,3}}|[a-zA-Z]|[ivxIVX]{{1,5}})[.)]\s)")
_WRAP_LABEL_RE = re.compile(r"^\s*[A-Za-z][\w /.&()-]{0,30}:\s")
_WRAP_CLOSE_RE = re.compile(r"[.!?:;]['\")\]”’]*\s*$")
_SPACE_RUN_RE = re.compile(r"[ \t   ]+")
_COMMA_GLUE_RE = re.compile(r"(?<=[A-Za-z)]),(?=[A-Za-z(]|\d)")


def _wrap_line(s: str) -> str:
    return _COMMA_GLUE_RE.sub(", ", _SPACE_RUN_RE.sub(" ", s)).strip()


def collapse_source_soft_wraps(text, phrase: bool = False) -> str:
    """`phrase` -- ONE logical item (a table label, a policy row, an excess
    clause): every line break, tab, NBSP and run of spaces is one space.
    Otherwise (prose): a single line break inside a paragraph is a visual wrap
    unless the line closes a sentence or the next line is a list item / a
    'Label:' line. Idempotent."""
    if not text or not isinstance(text, str):
        return text
    s = text.replace("\r\n", "\n").replace("\r", "\n")
    if phrase:
        return _wrap_line(s.replace("\n", " "))
    out: List[str] = []
    for para in re.split(r"\n[ \t ]*\n", s):
        lines = [_wrap_line(ln) for ln in para.split("\n")]
        merged: List[str] = []
        for ln in (x for x in lines if x):
            if (merged and not _WRAP_MARKER_RE.match(ln) and not _WRAP_LABEL_RE.match(ln)
                    and not _WRAP_CLOSE_RE.search(merged[-1])):
                merged[-1] = merged[-1] + " " + ln
            else:
                merged.append(ln)
        if merged:
            out.append("\n".join(merged))
    return "\n\n".join(out)


# ─────────────────────────────────────────────────────────────────────────────
# REPORT CASING — a shouting source never shouts in the report
# ─────────────────────────────────────────────────────────────────────────────
# Only SHOUTING text is touched (>= 70% of its letters upper case): a value
# already written in mixed case keeps every capital it has, so a proper noun
# typed normally is never lowered. Inside shouting text the deterministic layer
# cannot tell a proper noun from a word, so it keeps what it CAN recognise --
# protected acronyms, units after a figure, identifiers (any token glued to a
# digit), initials (B.M.), vowel-less tokens (SGL) -- and the caller may name
# the case's own proper phrases (`keep`: insured, insurer, places), restored in
# their own casing. Never `.lower()` over a whole report.
PROTECTED_TOKENS = frozenset((
    "SCADA", "CCTV", "OEM", "IGBT", "WTG", "AC", "DC", "SI", "BI", "MD", "FIR", "JIR",
    "GST", "PAN", "LOR", "ILA", "FSR", "MOM", "UPS", "VFD", "PLC", "PCB", "LED",
    "LCD", "CNC", "HVAC", "SMPS", "PV", "HT", "LT", "BLUS", "STFI", "EEI", "CPM",
    "NOC", "GI", "PVC", "HDPE", "RCC", "LPG", "CNG", "GPS", "ATM", "CPU", "DG",
    "II", "III", "IV", "VI", "VII", "VIII", "IX", "XI", "XII", "INR", "USA", "UK"))
_UNIT_CANON = {"MW": "MW", "KW": "kW", "KV": "kV", "KVA": "kVA", "KWH": "kWh",
               "MWH": "MWh", "TPH": "TPH", "MVA": "MVA", "KWP": "kWp", "MWP": "MWp",
               "MVAR": "MVAr", "HP": "HP", "RPM": "RPM", "MM": "mm", "KG": "kg",
               "KM": "km", "MT": "MT", "KL": "kL"}
_SMALL_WORDS = frozenset(("a", "an", "and", "as", "at", "by", "for", "from", "in",
                          "into", "of", "on", "or", "the", "to", "with", "per"))
_LEGAL_CANON = {"M/S": "M/s", "M/S.": "M/s.", "LTD": "Ltd", "LTD.": "Ltd.", "PVT": "Pvt",
                "PVT.": "Pvt.", "LLP": "LLP", "CO.": "Co.", "RS": "Rs", "RS.": "Rs.",
                "NO.": "No.", "NOS": "Nos", "NOS.": "Nos."}
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'.&/-]*")
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])(\s+)")


def is_shouting(s) -> bool:
    letters = [c for c in str(s or "") if c.isalpha() and c.isascii()]
    return len(letters) >= 4 and sum(c.isupper() for c in letters) / len(letters) >= 0.7


def _keep_upper(w: str) -> bool:
    core = w.strip(".'&/-")
    up = core.upper()
    return (up in PROTECTED_TOKENS
            or bool(re.fullmatch(r"(?:[A-Za-z]\.)+[A-Za-z]?\.?", w))         # B.M., K.W
            or (len(core) >= 2 and core.isalpha() and not re.search(r"[AEIOUY]", up)))


def _case_token(w: str, after_figure: bool, title: bool, first: bool) -> str:
    up = w.upper()
    if after_figure and up.rstrip(".") in _UNIT_CANON:
        return _UNIT_CANON[up.rstrip(".")] + w[len(up.rstrip(".")):]
    if up in _LEGAL_CANON:
        return _LEGAL_CANON[up]
    if _keep_upper(w):
        return up
    if "/" in w.strip("/") and w.replace("/", "").isalpha():
        return "/".join(_case_token(p, False, title, first and i == 0)
                        for i, p in enumerate(w.split("/")))
    if "-" in w.strip("-"):
        return "-".join(_case_token(p, False, title, first and i == 0) if p else p
                        for i, p in enumerate(w.split("-")))
    low = w.lower()
    if title and not (low in _SMALL_WORDS and not first):
        return low[:1].upper() + low[1:]
    return low


def _restyle(s: str, title: bool, keep) -> str:
    out, pos, first = [], 0, True
    for m in _TOKEN_RE.finditer(s):
        out.append(s[pos:m.start()])
        tok = m.group(0)
        glued = m.start() > 0 and s[m.start() - 1].isdigit()
        after_fig = bool(re.search(r"\d\s?$", s[max(0, m.start() - 2):m.start()]))
        if glued and tok.upper().rstrip(".") not in _UNIT_CANON:
            out.append(tok)                       # part of an identifier: as written
        elif m.end() < len(s) and s[m.end()].isdigit():
            out.append(tok)                       # 'ABC123', 'SG-2100X': identifier
        else:
            out.append(_case_token(tok, after_fig, title, first))
        first, pos = False, m.end()
    out.append(s[pos:])
    r = "".join(out)
    for k in keep or ():
        k = str(k or "").strip()
        if len(k) >= 3:
            r = re.sub(re.escape(k), lambda _m, _k=k: _k, r, flags=re.I)
    return r


def _cap_first(s: str) -> str:
    """Capital first letter -- only when the sentence opens with a word ('5% of
    claim' stays as it is)."""
    m = re.search(r"[A-Za-z0-9]", s)
    if not m or not s[m.start()].isalpha():
        return s
    return s[:m.start()] + s[m.start()].upper() + s[m.start() + 1:]


def smart_title(text, keep=(), segments: bool = False) -> str:
    """An ITEM / SPECIFICATION label in Smart Title Case, only when it shouts:
    'SGL MAKE 2100 KW WIND POWER GENERATOR' -> 'SGL Make 2100 kW Wind Power
    Generator'. Figures, identifiers and protected acronyms are kept.
    `segments`: a comma-separated item LIST (a policy row) -- each item that
    shouts or is all lower case is titled on its own, a mixed-case item is kept.
    Spelling is never corrected: the words are the source's."""
    if not text or not isinstance(text, str):
        return text
    if segments:
        # only a list that SHOUTS somewhere is a raw source list; a label already
        # written in sentence case ("Contents (Stock, furniture ...)") is kept
        if not any(is_shouting(seg) for seg in text.split(", ")):
            return text
        return ", ".join(_restyle(seg, True, keep) if (is_shouting(seg) or (
            seg.islower() and len(seg.split()) <= 4)) else seg for seg in text.split(", "))
    if not is_shouting(text):
        return text
    return "\n".join(_restyle(ln, True, keep) for ln in text.split("\n"))


def style_prose(text, keep=()) -> str:
    """Professional sentence case for SHOUTING sentences of prose; a sentence
    already in mixed case is untouched. Per line and per sentence, so one
    shouting line inside normal prose is fixed alone. Idempotent."""
    if not text or not isinstance(text, str):
        return text
    lines = []
    for ln in text.split("\n"):
        raw = _SENT_SPLIT_RE.split(ln)
        # an abbreviation ('PVT.', 'NO.', 'MR.', 'B.M.') does not end a sentence
        parts: List[str] = []
        for i in range(0, len(raw), 2):
            seg, gap = raw[i], (raw[i + 1] if i + 1 < len(raw) else "")
            if parts and _ABBREV_END_RE.search(parts[-2] if len(parts) >= 2 else ""):
                parts[-2] += parts[-1] + seg
                parts[-1] = gap
            else:
                parts += [seg, gap]
        changed = False
        for i in range(0, len(parts), 2):
            if is_shouting(parts[i]):
                lead = re.match(rf"^\s*(?:[{_BULLET_CLASS}\-*]\s*)?", parts[i]).group(0)
                parts[i] = lead + _cap_first(_restyle(parts[i][len(lead):], False, ()))
                changed = True
        out = "".join(parts)
        if changed:
            for k in keep or ():
                k = str(k or "").strip()
                if len(k) >= 3:
                    out = re.sub(re.escape(k), lambda _m, _k=k: _k, out, flags=re.I)
        lines.append(out)
    return "\n".join(lines)


# Identifier LABELS that stay upper case inside a restyled segment ('GSTIN 10AB...').
_SEGMENT_KEEP = frozenset(("GSTIN", "IFSC", "PIN", "CIN", "MSME", "UDYAM", "NEFT", "RTGS",
                           "KYC", "UPI", "IFS", "PAN", "TIN", "VAT", "HSN", "SAC", "IEC"))


def _segment_word(tok: str) -> bool:
    """A SHOUTED WORD: >= 3 upper-case letters with a vowel that is not a protected
    acronym, an identifier label or a unit ('BUXAR', 'TRADERS'; never 'CCTV', 'GSTIN',
    'KW', 'SGL')."""
    core = tok.strip(".'&/-")
    letters = re.sub(r"[-/']", "", core)
    return (len(letters) >= 3 and letters.isalpha() and letters.isupper()
            and bool(re.search(r"[AEIOU]", letters)) and core not in PROTECTED_TOKENS
            and core not in _SEGMENT_KEEP and core not in _UNIT_CANON)


def deshout_segments(text, keep=()) -> str:
    """Natural capitalisation of a SHOUTED SEGMENT inside an otherwise mixed-case
    sentence -- an address, a person's / business / bank name pasted in capitals
    ('... at A/C NO- 508/2, AT- ARA BUXAR ROAD, ... BIHAR, 802301, in the presence of
    ...' -> '... at A/C No- 508/2, At- Ara Buxar Road, ... Bihar, 802301, ...'). A segment
    is a run of upper-case tokens holding at least TWO shouted words (_segment_word); it
    is Smart-Title-cased by the one restyler (protected acronyms, units after a figure,
    identifiers glued to a digit, initials, vowel-less tokens kept; digits and
    punctuation untouched). A lone capitalised word, an acronym pair ('HDFC BANK') and
    mixed-case text are never touched; `keep` restores the case's own names in their
    own casing. Spelling never changes. Idempotent. Not for testimony (the statement
    has its own preservation contract) or a whole shouting sentence (style_prose)."""
    if not text or not isinstance(text, str):
        return text
    lines = []
    for ln in text.split("\n"):
        runs, cur = [], []
        for m in _TOKEN_RE.finditer(ln):
            if m.group(0).upper() == m.group(0):
                cur.append(m)
            elif cur:
                runs.append(cur)
                cur = []
        if cur:
            runs.append(cur)
        changed = False
        for run in reversed(runs):
            words = [m for m in run if _segment_word(m.group(0))
                     and not (m.start() > 0 and ln[m.start() - 1].isdigit())
                     and not (m.end() < len(ln) and ln[m.end()].isdigit())]
            if len(words) < 2:
                continue
            a, b = run[0].start(), run[-1].end()
            ln = ln[:a] + _restyle(ln[a:b], True, ()) + ln[b:]
            changed = True
        if changed:
            for k in keep or ():
                k = str(k or "").strip()
                if len(k) >= 3:
                    ln = re.sub(re.escape(k), lambda _m, _k=k: _k, ln, flags=re.I)
        lines.append(ln)
    return "\n".join(lines)


_ABBREV_END_RE = re.compile(
    r"(?:\b(?:pvt|ltd|co|no|nos|mr|mrs|ms|dr|shri|smt|sr|jr|st|rs|vs|etc|m/s|inc|corp)\.|"
    r"\b[A-Za-z]\.)$", re.I)

# ONE sentence splitter for every pass that removes, keeps or compares sentences
# (narrative_guard, the cause guard). A full stop after an abbreviation or an
# initial ('bearing No. ABCU 1234567', 'X Ltd. CFS', 'M/s. X', 'Rs. 500')
# never ends a sentence: splitting there let a pass remove the middle of one
# sentence and print 'bearing No.' / an address tail as fragments.
# 'etc.' is left out on purpose: it usually does end a sentence.
_SENT_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(“\"'‘])")
# 'No.' / 'Nos.' after a NUMBER is a quantity ('found 12 Nos.') and may end a
# sentence; before a value ('bearing No. X') it never does.
_NO_SPLIT_END_RE = re.compile(
    r"(?:\b(?:pvt|ltd|co|mr|mrs|ms|dr|shri|smt|sr|jr|st|rs|vs|m/s|inc|corp|govt|"
    r"dept|ref|sl|approx|viz|i\.e|e\.g|s/o|d/o|w/o|c/o)\.|(?<!\d)(?<!\d\s)\b(?:no|nos)\.|"
    r"(?<![\w.])[A-Za-z]\.)$", re.I)


def split_sentences(text) -> List[str]:
    """The sentences of one line / paragraph, never cut after an abbreviation or
    an initial. Joining them with single spaces restores the text."""
    out: List[str] = []
    for part in _SENT_BOUNDARY_RE.split(str(text or "")):
        if out and _NO_SPLIT_END_RE.search(out[-1].rstrip()):
            out[-1] = out[-1].rstrip() + " " + part
        else:
            out.append(part)
    return [s for s in out if s.strip()]


# ─────────────────────────────────────────────────────────────────────────────
# SECTION BODIES — a body never repeats the heading the renderer prints
# ─────────────────────────────────────────────────────────────────────────────
# A model section that opens with its own heading ("# CAUSE OF LOSS The insured
# ...", "ABOUT THE INSURED The insured is ...", "About the Insured:") prints the
# heading twice. Only a LEADING copy is removed, and only when it is marked as a
# heading: a markdown '#', a closing ':' / dash / line break, or a SHOUTED title
# followed by the body's own capitalised first word. "Cause of loss is attributed
# to ..." is a sentence and is kept.
SECTION_HEADINGS = {
    "about_the_insured": ("About the Insured", "About Insured"),
    "preamble": ("Preamble",), "fire_preamble": ("Preamble",),
    "fire_circumstances": ("Circumstances of Loss", "Circumstances of the Loss"),
    "incident_in_brief": ("Incident in Brief",),
    "cause_of_loss": ("Cause of Loss",), "fire_pp_cause": ("Cause of Loss",),
    "pp_cause_of_loss": ("Cause of Loss",),
    "nature_extent_of_damage": ("Nature and Extent of Damage", "Nature & Extent of Damage"),
    "fire_nature_extent": ("Nature and Extent of Damage", "Nature & Extent of Damage"),
    "observation_and_findings": ("Observations and Findings", "Observations & Findings",
                                 "Observations"),
    "our_observations": ("Observations and Findings", "Observations & Findings", "Observations"),
    "fire_observations": ("Observations and Findings", "Observations & Findings", "Observations"),
    "fire_observations_final": ("Observations and Findings", "Observations & Findings",
                                "Observations"),
    "ila_occurrence": ("Occurrence of Loss and Observation", "Occurrence of Loss & Observation"),
    "project_description": ("Project Description", "Project Details"),
    "fire_insured_claim": ("Insured's Claim",), "fire_status": ("Status",),
    "fire_construction": ("Construction",),
    "fire_newspaper_police_report": ("Incident Reporting / External Corroboration",
                                     "Newspaper Cutting / Police Report", "Newspaper Cutting", "Police Report"),
}

# INCIDENT REPORTING / EXTERNAL CORROBORATION (Fire ILA): the subsection labels the section's
# stored text carries on lines of their own (fire_sections.compose_incident), in the order they
# print. Title Case, so the Fire casing pass (deshout_segments) leaves them as they are. A line
# that IS one of them is a subsection label, never a repeated section heading to strip.
INCIDENT_SUBSECTION_LABELS = (
    "Police Intimation", "Police Report / GD / DDR / FIR", "Fire Brigade Intimation",
    "Fire Brigade Attendance / Incident Report", "Newspaper Cutting", "Media Report",
    "Panchanama / Local Authority Record", "Other Official Corroboration")


def _heading_rx(title: str) -> str:
    """'Insured's Claim' -> a pattern tolerant of & / and, an optional possessive
    and a plural ending, any spacing / hyphenation between the words."""
    parts = []
    for w in re.findall(r"[A-Za-z]+(?:'s)?|&", title):
        if w == "&" or w.lower() == "and":
            parts.append(r"(?:&|and)")
        else:
            parts.append(re.escape(w.replace("'s", "")) + r"(?:['’]?s)?")
    return r"[\s\-/]*".join(parts)


def strip_section_heading(text, titles) -> str:
    """`text` without a leading copy of one of its section `titles`. Idempotent."""
    if not text or not isinstance(text, str) or not titles:
        return text
    if text.strip().split("\n", 1)[0].strip() in INCIDENT_SUBSECTION_LABELS:
        return text                   # a subsection label of its own section, not its heading
    for t in titles:
        m = re.match(r"\s*(#+\s*)?(\*\*)?(" + _heading_rx(t) + r")(\*\*)?", text, re.I)
        if not m:
            continue
        rest = text[m.end():]
        marked = bool(m.group(1)) or bool(re.match(r"[ \t]*(?:[:\-–—]|\n|$)", rest))
        shouted = (m.group(3).upper() == m.group(3)
                   and bool(re.match(r"[ \t]+[\"“(]?[A-Z0-9]", rest)))
        if marked or shouted:
            return re.sub(r"^[ \t]*[:\-–—]?[ \t]*\n?", "", rest).lstrip()
    return text


def strip_heading_for(key: str, text):
    """strip_section_heading with the titles of report key `key` (SECTION_HEADINGS)."""
    return strip_section_heading(text, SECTION_HEADINGS.get(key, ()))


# ─────────────────────────────────────────────────────────────────────────────
# ADDRESSES — extraction artefacts out, content kept
# ─────────────────────────────────────────────────────────────────────────────
def clean_address(text):
    """Remove separator-only segments ('-,', ', ,'), dangling / doubled commas,
    doubled spaces and a wrap hyphen ('Block- Taraiya' -> 'Block-Taraiya'). Lines,
    PIN codes and every segment carrying a letter or digit are kept. Idempotent."""
    if not text or not isinstance(text, str):
        return text
    out = []
    for ln in text.split("\n"):
        ln = re.sub(r"[ \t\xa0]+", " ", ln)
        ln = re.sub(r"(?<=[A-Za-z])- (?=[A-Za-z])", "-", ln)
        segs = [s.strip() for s in ln.split(",")]
        ln = ", ".join(s for s in segs if re.search(r"[A-Za-z0-9]", s)).strip(" ,;")
        if ln:
            out.append(ln)
    return "\n".join(out)


# ─────────────────────────────────────────────────────────────────────────────
# CAUSE vs ITEM — a cause phrase is never the affected property
# ─────────────────────────────────────────────────────────────────────────────
_CAUSE_LEAD_RE = re.compile(r"^\s*(?:due\s+to|owing\s+to|caused\s+by|because\s+of|on\s+account\s+of|"
                            r"as\s+a\s+result\s+of|resulting\s+from|arising\s+out\s+of)\b", re.I)
_BARE_PERIL_RE = re.compile(
    r"^(?:(?:a|an|the)\s+)?(?:heavy\s+)?(?:flood\w*|inundation|water[\s-]*logging|fire|"
    r"theft|burglary|house[\s-]*breaking|robbery|storm|cyclone|tempest|hurricane|typhoon|"
    r"wind\w*|earthquake|lightning|explosion|short[\s-]*circuit|rain\w*|landslide|"
    r"breakdown|machinery\s+breakdown|riot|strike|malicious\s+damage|accident\w*)"
    r"(?:\s+(?:damage|loss|incident))?$", re.I)


def is_cause_phrase(text, cause: str = "") -> bool:
    """True when `text` names a CAUSE / peril ('Due to flood.', 'FLOOD', 'Fire
    damage') rather than the damaged property -- or repeats the case's own cause."""
    t = re.sub(r"\s+", " ", str(text or "")).strip(" .,;:")
    if not t:
        return False
    if _CAUSE_LEAD_RE.match(t) or _BARE_PERIL_RE.match(t):
        return True
    c = re.sub(r"\s+", " ", str(cause or "")).strip(" .,;:").lower()
    return bool(c) and t.lower() == c


def cause_core(text) -> str:
    """'Due to flood.' -> 'flood': the cause without its connective or full stop."""
    t = re.sub(r"\s+", " ", str(text or "")).strip(" .,;:")
    return _CAUSE_LEAD_RE.sub("", t).strip(" .,;:")


# Client-facing name of a document by its CLASSIFIED type -- never its file name.
CLIENT_DOC_LABELS = {
    "POLICE": "police complaint", "INTIMATION": "claim intimation",
    "JIR": "joint inspection report", "MOM": "minutes of meeting",
    "INVOICE": "invoice", "STATEMENT": "statement", "POLICY": "policy document",
    "ENDORSEMENT": "policy endorsement",
}
