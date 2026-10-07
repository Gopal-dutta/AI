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

_CUR_PREFIX_RE = re.compile(r"^\s*(?:₹\s*|inr\.?\s*|rs\.?\s*)+", re.I)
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


def to_english_text(s: str, threshold: float = 0.34) -> str:
    """Deterministic English backstop for one report value.

    * a wholly source-script parenthetical gloss is dropped (the English beside
      it already states the fact);
    * a sentence or line that is mostly source script and carries no identifier
      is dropped — omitting unsupported detail, never guessing a translation;
    * a segment carrying an identifier is kept verbatim, script and all;
    * malformed / undisplayable characters are removed.

    Nothing is translated here and nothing is added. A value that is already
    English is returned unchanged.
    """
    if not s or not isinstance(s, str):
        return s
    s = unicodedata.normalize("NFC", _BAD_CHARS_RE.sub("", s))
    if not _NON_LATIN_RE.search(s):
        return s
    s = _SCRIPT_GLOSS_RE.sub("", s)

    kept_lines = []
    for line in s.split("\n"):
        if not _NON_LATIN_RE.search(line):
            kept_lines.append(line)
            continue
        # Sentence-level, so one source-script sentence does not cost the
        # English sentences beside it.
        parts = re.split(r"(?<=[.!?;])\s+|(?<=।)\s*", line)
        keep = [p for p in parts
                if not _NON_LATIN_RE.search(p)
                or _IDENTIFIER_RE.search(p)
                or _script_ratio(p) < threshold]
        joined = " ".join(x for x in (p.strip() for p in keep) if x)
        if joined:
            kept_lines.append(joined)
    out = "\n".join(kept_lines)
    return re.sub(r"[ \t]{2,}", " ", out).strip()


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
        ln = _PARTY_NOISE_RE.split(ln, maxsplit=1)[0].strip(" \t,;:-–—")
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
