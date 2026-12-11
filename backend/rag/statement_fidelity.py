"""backend/rag/statement_fidelity.py — the Fire ILA STATEMENT CONTRACT.

Zero AI, zero network, deterministic. Three questions are kept apart, and a
pending answer to the last never changes the first:

  A. PRESENCE      is a genuine statement on record? (a statement record, or a
                   document whose own extraction records one: `_statement_detected`)
  B. CONTENT       has ALL of it been transcribed and translated? COMPLETE /
                   INCOMPLETE (named pages or passages missing) / UNACCOUNTED (a
                   record whose completeness was never accounted page by page)
  C. VERIFICATION  has THAT text been verified against its SOURCE? AUTO_VERIFIED
                   (an English statement read word for word from its digital text) /
                   HUMAN_APPROVED (the surveyor's explicit, attributed approval of
                   this translation of this source, `_statement_approval`) /
                   PENDING_REVIEW

A genuine statement ALWAYS keeps its STATEMENT OF EYEWITNESS section: the complete
candidate text prints between Quote and Unquote, labelled as a DRAFT (outside the
quotation) until it is verified; a FINAL issue waits for review (`release_blockers`).
Saving, autosaving, editing, reopening or downloading never verify anything, and a
surveyor's edit is a new translation that needs its own approval. The approval is
bound to the source content hash, the transcription and the translation: a change
to any of them withdraws it.

The AUTOMATED checks (evidence for the reviewer, never a substitute for review):

  COMPLETE_SOURCE_COVERAGE  the transcription covers the source text it came from;
  TRANSCRIPTION_FIDELITY    no word the source text does not carry (a model
                            "correction" of the OCR is a guess: 'इस पॉलिसी के अलावा'
                            read by OCR as 'इस देरी के अलावा' became 'इस दुकान के अलावा');
                            a source read from an IMAGE never passes automatically;
  TRANSLATION_FIDELITY      English source: the translation IS the transcription.
                            Other languages require human semantic verification;
                            matching figures cannot establish faithful meaning.
  STRUCTURE                 the full-statement contract (`structure_findings`): a
                            segment twice where the source has it once, segments out
                            of the source's order, a segment left untranslated, an
                            English text far shorter than its source (a summary
                            fails even when it names every headline fact).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

PASS, FAIL = "PASS", "FAIL"
UNVERIFIABLE = "REQUIRES_SOURCE_IMAGE_VERIFICATION"
REQUIRES = "STATEMENT_REQUIRES_CONFIRMATION"
VERIFIED = "VERIFIED"
# The record's SOURCE is not a statement at all: an incident notice, a joint
# inspection report, minutes, a tally -- documents that record facts, not anyone's
# testimony. Never quoted, never a draft statement; the document stays claim evidence.
NOT_A_STATEMENT = "NOT_A_STATEMENT"
NOT_STATEMENT_TAG = "STATEMENT_SOURCE_NOT_A_STATEMENT"
# Affirmative evidence of a non-statement form at the head of the source text.
_FORM_HEAD = re.compile(r"^\W*(?:incident\s+notes?|incident\s+report|joint\s+inspection|"
                        r"minutes\s+of\s+(?:the\s+)?meeting|container\s+movement|tally\s+sheet|"
                        r"(?:lcl\s+)?container\s+de[\s-]*stuff\w*|survey\s+report|claim\s+form|"
                        r"this\s+is\s+to\s+inform|we\s+(?:hereby\s+)?(?:wish\s+to\s+)?inform)",
                        re.I)
_STATEMENT_TITLE = re.compile(r"\bstatement\b|\bbayan\b|बयान|\bdeposition\b|\baffidavit\b", re.I)
# A statement of ACCOUNTS / STOCK / LOSS is a record of figures, never anyone's testimony.
_NOT_TESTIMONY_TITLE = re.compile(
    r"\b(?:stock|bank|accounts?|financial|loss|claim|bill|ledger|cash|salary|tax|gst|position|"
    r"inventory|quantity|damage|purchases?|sales?|interest)\s+statement\b|"
    r"\bstatement\s+of\s+(?:accounts?|stock|loss|claim|damages?|affairs|purchases?|sales|"
    r"transactions?|charges)\b", re.I)


def testimony_title(head: str) -> bool:
    """A statement TITLE ('Statement', 'बयान', 'Affidavit') that is not a statement of
    accounts / stock / loss (a record of figures, never anyone's testimony)."""
    return bool(_STATEMENT_TITLE.search(_NOT_TESTIMONY_TITLE.sub(" ", str(head or ""))))
# First-person singular: what a witness / the insured says THEY saw or did.
_FIRST_PERSON = re.compile(r"(?<![A-Za-z])I(?![A-Za-z])|\b(?:my|me|myself)\b|मैं|मैंने|मेरा|मेरी|"
                           r"मुझे|আমি|আমার|હું|મેં")


def statement_source_role(src: str) -> str:
    """'' when the text may be a statement; else what it is instead ('notice').
    Only AFFIRMATIVE evidence decides: a form / notice title at its head, no
    statement title and no first-person account."""
    text = str(src or "").strip()
    # A survey form's printed question is not a statement title. Letterheads
    # can push that form well beyond the first 300 characters.
    without_prompt = re.sub(
        r"occurrence\s+of\s+loss\s*/?\s*(?:<[^>]+>\s*)*statement\s+of\s+eyewitness",
        "", text, flags=re.I)
    survey_cells = re.findall(
        r"survey\s+particulars|total\s+project\s+capacity|solar\s+panel\s+supplier|"
        r"rating\s+of\s+individual|points\s+discussed\s+and\s+agreed", without_prompt, re.I)
    standalone = re.search(
        r"(?:^|\n)\s*(?:#{1,4}\s*)?(?:written\s+|witness\s+)?"
        r"(?:statement|deposition|affidavit|\u092c\u092f\u093e\u0928)\s*(?:of\s+[^\n<]+)?\s*(?:$|\n)",
        without_prompt, re.I)
    firsthand = len(re.findall(r"\bI\s+(?:was|am|saw|heard|noticed|found|went|called|have|had|observed)\b",
                               without_prompt)) >= 2
    if len(set(x.lower() for x in survey_cells)) >= 2 and not standalone and not firsthand:
        return "survey form"
    head = without_prompt[:300]
    if testimony_title(head) or len(_FIRST_PERSON.findall(without_prompt)) >= 2:
        return ""
    if is_mail_correspondence(without_prompt):
        # an e-mail (its own From / Sent|Date / To header, no testimony title and no
        # first-person account) is correspondence, never a signed written statement
        return "correspondence"
    return "notice" if _FORM_HEAD.search(head) else ""


_MAIL_LINE = {k: re.compile(p, re.I | re.M) for k, p in (
    ("from", r"^\W{0,4}from\b\s*:?\s*\S"), ("when", r"^\W{0,4}(?:sent|date)\b\s*:?\s*\S"),
    ("to", r"^\W{0,4}to\b\s*:?\s*\S"), ("subject", r"^\W{0,4}(?:#+\s*)?(?:subject\s*:|re\s*:|fw\s*:|fwd\s*:)"))}


def is_mail_correspondence(text: str) -> bool:
    """An e-mail by its own header block: From, Sent / Date and To lines (a Subject /
    'Re:' line counts for a missing date) in the first 1,500 characters."""
    head = re.sub(r"<[^>]+>", "\n", str(text or ""))[:1500]
    hits = {k for k, rx in _MAIL_LINE.items() if rx.search(head)}
    return "from" in hits and "to" in hits and bool(hits & {"when", "subject"})
COVERAGE_MIN = 1.0
SUBSTITUTION_MAX = 0.0             # share of words the source does not carry: none -- a
                                   # "corrected" word is a guess the source never verified
NOTE_TAG = "STATEMENT_FIDELITY_PENDING"
KEPT_TAG = "STATEMENT_REGENERATION_KEPT"     # a regeneration's incomplete read never replaced it

# Whitespace / punctuation separate words; Indic vowel signs and viramas are NOT
# word characters to `\w`, so a `\w+` tokenizer would cut every Devanagari word.
_WORD_RE = re.compile(r"[^\s.,;:!?।॥\"'“”‘’()\[\]{}<>|/\\=+*–—-]+", re.U)


def _words(t: str) -> List[str]:
    t = re.sub(r"<[^>]+>", " ", str(t or ""))
    return [w.lower() for w in _WORD_RE.findall(t)]


def _nums(t: str) -> List[str]:
    return [re.sub(r"^0+(?=\d)", "", x) for x in re.findall(r"\d+", str(t or ""))]


def _norm_doc(n: str) -> str:
    return str(n or '').strip().casefold()


def source_text(repo: Dict[str, Any], record: Dict[str, Any]) -> str:
    """The stored text (OCR or digital) of the statement's own source document."""
    from backend.rag.narrative_guard import passages_from_bundle
    want = _norm_doc(record.get("source_document"))
    pages = _pages_of(record)
    return "\n".join(t for d, _p, t in passages_from_bundle(str((repo or {}).get("_cache_bundle") or ""))
                     if want and _norm_doc(d) == want and (not pages or _p in pages))


def image_source(upload_dir: str, record: Dict[str, Any]) -> bool:
    """True when the statement was READ FROM AN IMAGE: an image file, or a PDF whose
    pages are full-page scans. Unknown (file not found) is not an image."""
    want = _norm_doc(record.get("source_document"))
    if not (upload_dir and want and os.path.isdir(upload_dir)):
        return bool(re.search(r'\.(?:pdf|png|jpe?g|tiff?|bmp|webp)$', want, re.I))
    for fn in os.listdir(upload_dir):
        if _norm_doc(fn) != want:
            continue
        path = os.path.join(upload_dir, fn)
        if re.search(r"\.(?:jpe?g|png|tiff?|bmp|webp)$", fn, re.I):
            return True
        if fn.lower().endswith(".pdf"):
            try:
                from backend.ocr.engine import _scanned_page_set
                return bool(_scanned_page_set(path))
            except Exception:
                return True
    return bool(re.search(r'\.(?:pdf|png|jpe?g|tiff?|bmp|webp)$', want, re.I))


def check(record: Dict[str, Any], src: str, from_image: bool) -> Dict[str, Any]:
    """The three gate results + the unverified words. Pure."""
    orig = str(record.get("transcription_original") or "")
    eng = str(record.get("translation_english") or "")
    english = str(record.get("source_language") or "").lower().startswith("english")
    tw, sw = _words(orig), _words(src)
    # the source is ACCOUNTED by every segment in reading order -- the quoted body
    # and its metadata (letterhead, addressee, date, signature), which are not
    # testimony but are not missing testimony either
    segs = [g for g in (record.get("segments") or []) if isinstance(g, dict)]
    aw = _words("\n".join(str(g.get("original") or "") for g in segs)) if segs else tw
    out: Dict[str, Any] = {"unverified": []}
    metadata_only = bool(re.fullmatch(
        r"\s*(?:statement\s+(?:recorded|obtained)|witness\s+available)\s*[:=\-]?\s*(?:yes|no)?\s*[.!]?\s*",
        src, re.I))
    if not sw or not tw or metadata_only:
        out.update(complete_source_coverage=FAIL, transcription_fidelity=FAIL,
                   translation_fidelity=FAIL, reason="no stored source text for the statement")
    else:
        sm = difflib.SequenceMatcher(None, sw, aw, autojunk=False)
        matched = sum(b.size for b in sm.get_matching_blocks())
        coverage = matched / len(sw)
        subs = []
        for op, a1, a2, b1, b2 in sm.get_opcodes():
            if op in ("replace", "insert"):
                subs.append({"transcription": " ".join(aw[b1:b2]),
                             "source": " ".join(sw[a1:a2])})
        added = sum(len(s["transcription"].split()) for s in subs)
        out["coverage"] = round(coverage, 3)
        out["complete_source_coverage"] = PASS if coverage >= COVERAGE_MIN else FAIL
        out["unverified"] = subs[:40]
        if from_image:
            out["transcription_fidelity"] = UNVERIFIABLE
        else:
            out["transcription_fidelity"] = PASS if added <= SUBSTITUTION_MAX * len(aw) else FAIL
        if english:
            out["translation_fidelity"] = (PASS if _words(eng) == tw and
                                          out["transcription_fidelity"] == PASS else FAIL)
        elif out["transcription_fidelity"] != PASS:
            out["translation_fidelity"] = UNVERIFIABLE
        else:
            missing = [n for n in _nums(orig) if n not in set(_nums(eng))]
            # Matching figures cannot establish faithful translation of a
            # denial, speaker, cause or uncertainty. A human must verify it.
            out["translation_fidelity"] = UNVERIFIABLE if not missing and eng.strip() else FAIL
            if missing:
                out["translation_missing_figures"] = missing
    out["structure"] = structure_findings(record, src)
    if out["structure"]:
        out["contract"] = FAIL
    out["review_hints"] = review_hints(record, src)
    uncertain = any(h["code"] in ("EQUIPMENT_RATING_AMBIGUOUS", "PROPER_NAME_READINGS_DIFFER",
                                  "TRANSLATION_GRAMMAR_REVIEW") for h in out["review_hints"])
    out["status"] = (VERIFIED if not out["structure"] and not uncertain and all(out.get(k) == PASS for k in (
        "complete_source_coverage", "transcription_fidelity", "translation_fidelity"))
        else REQUIRES)
    return out


# A translation shorter than this share of its source's words is not the whole
# statement (Hindi -> English runs ~0.7-1.0; a summary of a page is far below).
TRANSLATION_MIN_RATIO = 0.5


def structure_findings(record: Dict[str, Any], src: str = "") -> List[Dict[str, str]]:
    """[{code, detail}] -- the full-statement contract, deterministic: evidence for
    the reviewer and a failed automated check, never a verification. Pure.

      DUPLICATED_SEGMENT              a segment the record carries more often than
                                      the source text does
      REORDERED_SEGMENTS              segments out of page order, or out of the order
                                      the source text prints them in
      SEGMENT_UNTRANSLATED            an original segment with no English
      TRANSLATION_SHORTER_THAN_SOURCE the English text is far shorter than the
                                      original transcription (a summary)"""
    segs = [g for g in (record.get("segments") or []) if isinstance(g, dict)
            and str(g.get("kind") or "body") in ("body", "declaration")]
    if not segs:
        # an earlier single-record shape: its paragraphs (no per-segment English)
        segs = [{"original": p} for p in
                re.split(r"\n\s*\n", str(record.get("transcription_original") or "")) if p.strip()]
    out: List[Dict[str, str]] = []
    srcj = " %s " % " ".join(_words(src))
    counts: Dict[str, int] = {}
    for g in segs:
        k = " ".join(_words(g.get("original")))
        if len(k.split()) >= 4:
            counts[k] = counts.get(k, 0) + 1
    dups = {k for k, n in counts.items() if n > 1 and srcj.count(" %s " % k) < n}
    for k in dups:
        out.append({"code": "DUPLICATED_SEGMENT", "detail": "'%s' appears %d times, the source text %d" % (
            k[:80], counts[k], srcj.count(" %s " % k))})
    # the order of the segments, each duplicate counted once (where it first stands)
    seen, ordered = set(), []
    for g in segs:
        k = " ".join(_words(g.get("original")))
        if k in dups and k in seen:
            continue
        seen.add(k)
        ordered.append(g)
    pages = [g.get("page") for g in ordered if isinstance(g.get("page"), int)]
    # each segment's opening words, searched in the source AFTER the previous one;
    # found only before it = out of order (a repeated opening is not a reordering)
    last, reordered = 0, False
    for g in ordered:
        w = _words(g.get("original"))
        if len(w) < 5:
            continue
        ph = " %s " % " ".join(w[:5])
        i = srcj.find(ph, last)
        if i >= 0:
            last = i + 1
        elif srcj.find(ph) >= 0:
            reordered = True
    if pages != sorted(pages) or reordered:
        out.append({"code": "REORDERED_SEGMENTS",
                    "detail": "the segments are not in the source's order (pages %s)" % pages})
    english = str(record.get("source_language") or "").lower().startswith("english")
    for g in segs:
        if str(g.get("original") or "").strip() and "english" in g and not str(g.get("english") or "").strip():
            out.append({"code": "SEGMENT_UNTRANSLATED",
                        "detail": "'%s' has no English" % re.sub(r"\s+", " ", str(g["original"]))[:80]})
    ow = len(_words(record.get("transcription_original")))
    ew = len(_words(MARKER_RE.sub(" ", HOLE_RE.sub(" ", str(record.get("translation_english") or "")))))
    if not english and ow >= 20 and ew < TRANSLATION_MIN_RATIO * ow:
        out.append({"code": "TRANSLATION_SHORTER_THAN_SOURCE",
                    "detail": "the English text has %d words for %d in the original transcription" % (ew, ow)})
    # every word of the English text is English: a word left in the source script is an
    # untranslated passage, or a name whose English spelling the reviewer confirms
    left = [(g.get("page"), untranslated_words(g.get("english"))) for g in segs if "english" in g]
    left = [(p, w) for p, w in left if w] or [
        (None, w) for w in [untranslated_words(record.get("translation_english"))] if w]
    for page, words in left:
        out.append({"code": "UNTRANSLATED_IN_ENGLISH",
                    "detail": "the English text%s still carries %d word(s) in the source script: '%s'" % (
                        " (page %s)" % page if page else "", len(words), " ".join(words[:8]))})
    # Do not repair a malformed critical date by guessing its century/year.
    # This also catches OCR that faithfully survives English-to-English copying.
    from datetime import date
    for value in (record.get("transcription_original"), record.get("translation_english")):
        for m in re.finditer(r"(?<![\d/.-])(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})(?!\d)", str(value or "")):
            day, month, year = m.groups()
            try:
                if len(year) == 3:
                    raise ValueError("three-digit year")
                date(int(year) + (2000 if len(year) == 2 else 0), int(month), int(day))
            except ValueError:
                finding = {"code": "INVALID_STATEMENT_DATE",
                           "detail": "'%s' is not a valid complete date; compare with the source page" % m.group()}
                if finding not in out:
                    out.append(finding)
    if re.search(r"\bQuote\b.*?\bUnquote\b|(?m:^\s*(?:Quote|Unquote)\s*$)",
                 str(record.get("translation_english") or ""), re.I | re.S):
        out.append({"code": "EMBEDDED_QUOTATION_MARKERS",
                    "detail": "quotation delimiters belong to the renderer, not the statement body"})
    return out


def untranslated_words(text: Any) -> List[str]:
    """The words of an English statement text still in a source script (an unreadable
    marker or a hole aside)."""
    from backend.rag.report_text import source_script_words
    return source_script_words(MARKER_RE.sub(" ", HOLE_RE.sub(" ", str(text or ""))))


# The registration state codes of Indian vehicles (the official list, incl. the BH series):
# a reading with another prefix ('RS-19-GC-1716') is a probable misreading of the source.
_IN_STATE_CODES = frozenset(
    "AN AP AR AS BR CG CH DD DL DN GA GJ HP HR JH JK KA KL LA LD MH ML MN MP MZ NL OD OR PB PY RJ SK TN TR "
    "TS UK UP WB BH".split())
_REG_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2})[\s\-.]?(\d{1,2})[\s\-.]?([A-Za-z]{0,3})[\s\-.]?(\d{4})(?![0-9])")
_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{1,5}\s*[/\-]\s*\d[\w/\-]{2,15})(?![\w/])")
_DANGLING_COUNT_RE = re.compile(r"\b(?:and|or)\s+(?:two|three|four|five|six|seven|eight|nine|ten|\d+)\s+"
                                r"(?:later|then|after|afterwards|thereafter|the|a|an)\b", re.I)


def review_hints(record: Dict[str, Any], src: str = "") -> List[Dict[str, str]]:
    """[{code, detail}] -- points the reviewer should compare against the SOURCE IMAGE.
    Evidence for the review, never a verification, never a change to the quotation:
      IDENTIFIER_FORMAT_UNUSUAL  a vehicle registration with no valid state code
      DUPLICATE_READING          one code read twice with different characters
      PHRASE_POSSIBLY_MISSING    a number with nothing it counts ('and two later'): a
                                 line of the source may not have been read"""
    out: List[Dict[str, str]] = []
    texts = " \n".join(str(record.get(k) or "") for k in ("transcription_original", "translation_english"))
    for reading in dict.fromkeys(re.findall(r"\b[SOIlBZ]\s*(?:HP|kW|kVA|MW)\b", texts + "\n" + src, re.I)):
        out.append({"code": "EQUIPMENT_RATING_AMBIGUOUS",
                    "detail": "'%s' contains a letter where a numeric rating is expected; compare the "
                              "source image and corroborating equipment evidence, without guessing a digit" % reading})
    english = str(record.get("translation_english") or "")
    if re.search(r"\bour own said\b|\bhere have our\b", english, re.I):
        out.append({"code": "TRANSLATION_GRAMMAR_REVIEW",
                    "detail": "Literal source word order may have distorted the English meaning; review the "
                              "complete translation against the original language."})
    company_names = re.findall(r"\b([A-Z][a-z]+(?:\s+Energ\w+)?)\s+Company\b", english)
    name_variants = any(a.split()[0].lower() != b.split()[0].lower() and
                        difflib.SequenceMatcher(None, a.split()[0].lower(), b.split()[0].lower()).ratio() >= 0.65
                        for i, a in enumerate(company_names) for b in company_names[i + 1:])
    if name_variants:
        out.append({"code": "PROPER_NAME_READINGS_DIFFER",
                    "detail": "Company names have different readings (%s); retain the source words and "
                              "confirm the identity and spelling from corroborating evidence." % ", ".join(dict.fromkeys(company_names))})
    for m in _REG_RE.finditer(texts):
        if m.group(1).upper() not in _IN_STATE_CODES and m.group(3):
            r = "%s-%s-%s-%s" % (m.group(1).upper(), m.group(2), m.group(3).upper(), m.group(4))
            hint = {"code": "IDENTIFIER_FORMAT_UNUSUAL",
                    "detail": "vehicle registration '%s' has no valid state code ('%s') - a probable misreading; "
                              "check it against the source image" % (r, m.group(1).upper())}
            if hint not in out:
                out.append(hint)
    codes = list(dict.fromkeys(re.sub(r"\s+", "", c).upper() for c in _CODE_RE.findall(texts)))
    for i, a in enumerate(codes):
        for b in codes[i + 1:]:
            na, nb = re.sub(r"[^A-Z0-9]", "", a), re.sub(r"[^A-Z0-9]", "", b)
            if na != nb and na[:3] == nb[:3] and abs(len(na) - len(nb)) <= 2 and \
                    __import__("difflib").SequenceMatcher(None, na, nb).ratio() >= 0.75:
                out.append({"code": "DUPLICATE_READING",
                            "detail": "'%s' and '%s' look like two readings of one code - confirm which the "
                                      "source prints" % (a, b)})
    for m in _DANGLING_COUNT_RE.finditer(str(record.get("translation_english") or "")):
        out.append({"code": "PHRASE_POSSIBLY_MISSING",
                    "detail": "'%s' counts nothing - part of the source line may not have been read; compare "
                              "with the source image" % m.group(0)})
    return out


def _marked_draft(record: Dict[str, Any], fid: Dict[str, Any]) -> str:
    """The transcription with every word the source text does not carry shown as
    '[unclear: <word>]' -- a draft for the surveyor, never a quotation."""
    t = str(record.get("transcription_original") or "")
    for s in fid.get("unverified") or []:
        w = s.get("transcription") or ""
        if w and len(w) < 60:
            t = re.sub(r"(?<![^\W_])" + re.escape(w) + r"(?![^\W_])",
                       "[unclear: " + w + "]", t, count=1, flags=re.I)
    return t


def _upload_dir_of(repo: Dict[str, Any]) -> str:
    try:
        from backend.rag.ingestion import session_upload_dir
        sid = str((repo or {}).get("_session_id") or "")
        return session_upload_dir(sid) if sid else ""
    except Exception:
        return ""


# 'Date...06/10/2026....' -- the statement's own dated line (its letterhead's Date slot,
# or a 'Dated:' line); read from the statement's OWN source text, never another document.
_OWN_DATE_RE = re.compile(r"(?:^|\n)\W*(?:date[d]?|दिनांक|तारीख)\W{0,12}?(\d{1,2}\s*[./-]\s*\d{1,2}\s*[./-]"
                          r"\s*\d{2,4})", re.I)


def _own_date(src: str) -> str:
    """The statement's own date as its source prints it (dd-mm-yyyy), '' when it has
    none or prints two different ones."""
    found = []
    for m in _OWN_DATE_RE.finditer(str(src or "")):
        d = re.sub(r"\s+", "", m.group(1))
        parts = re.split(r"[./-]", d)
        if len(parts) == 3 and all(p.isdigit() for p in parts):
            y = parts[2] if len(parts[2]) == 4 else "20" + parts[2]
            v = "%02d-%02d-%s" % (int(parts[0]), int(parts[1]), y)
            if v not in found:
                found.append(v)
    return found[0] if len(found) == 1 else ""


def apply(fields: Dict[str, Any], prov: Dict[str, Any], repo: Dict[str, Any],
          upload_dir: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Run the AUTOMATED checks on every statement record in `fields`, in place, and
    stamp what the review is bound to (the source document's content hash) and what
    the source itself states (its own date). Returns the first record's result (None
    when there is no statement). Nothing here verifies a statement for issue: a check
    that does not pass leaves the statement a labelled DRAFT, still printed."""
    cont = container(fields.get("fire_statement"))
    if not cont["statements"]:
        return None
    if upload_dir is None:
        upload_dir = _upload_dir_of(repo)
    docs = {_norm_doc(n): d for n, d in ((repo or {}).get("documents") or {}).items()
            if isinstance(d, dict)}
    prev = [n.strip() for n in str(fields.get("_coverage_notes") or "").split(";")
            if n.strip() and not n.strip().startswith((NOTE_TAG, NOT_STATEMENT_TAG, KEPT_TAG))]
    if cont.get("regeneration_kept"):
        prev.append("%s: the last statement read was %s - the complete statement already on record is "
                    "kept" % (KEPT_TAG, cont["regeneration_kept"]))
    first = None
    for i, rec in enumerate(cont["statements"]):
        if not (rec.get("translation_english") or rec.get("transcription_original")):
            continue
        src_text = source_text(repo, rec)
        doc = docs.get(_norm_doc(rec.get("source_document"))) or {}
        cur = str(doc.get("src_hash") or "")
        if cur and not rec.get("source_hash"):
            rec["source_hash"] = cur
        # the document was replaced after this statement was transcribed from it: the
        # record (and any approval of it) belongs to the earlier version
        if cur and rec.get("source_hash") and cur != str(rec["source_hash"]):
            rec["source_changed"] = cur
        else:
            rec.pop("source_changed", None)
        if not rec.get("statement_date"):
            own = _own_date(src_text)
            if own:
                rec["statement_date"], rec["statement_date_basis"] = own, "the statement's own dated line"
        manual = str(((prov or {}).get(text_key(i)) or {}).get("source") or "") in MANUAL_SOURCES
        role = "" if manual else statement_source_role(src_text)
        if role:
            # an incident notice / form is not testimony: nothing is quoted from it and
            # its pages stay evidence for the narrative (statement_pages names none)
            fid = {"status": NOT_A_STATEMENT, "source_role": role,
                   "reason": "the source reads as %s, not a statement" % (
                       "e-mail correspondence" if role == "correspondence" else "an incident notice / form")}
            rec["fidelity"] = fid
            fields[text_key(i)] = ""
            prev.append("%s: %s reads as %s (no statement title, no first-person "
                        "account) - it is not quoted as testimony and its facts remain claim evidence"
                        % (NOT_STATEMENT_TAG, rec.get("source_document") or "the source",
                           "e-mail correspondence" if role == "correspondence" else "an incident notice / form"))
        else:
            fid = check(rec, src_text, image_source(upload_dir or "", rec))
            if fid["status"] == REQUIRES:
                fid["draft_marked"] = _marked_draft(rec, fid)
            hints = review_hints(rec, src_text)
            if hints:
                fid["review_hints"] = hints
            if src_text and rec.get("contract") != CONTRACT:
                # an earlier contract never accounted its completeness page by page:
                # the source text its transcription does not carry is listed for the
                # reviewer (letterhead / addressee / signature, or missing testimony)
                fid["source_not_in_transcription"] = _uncovered_runs(
                    src_text, rec.get("transcription_original") or "")
            rec["fidelity"] = fid
            if fid["status"] == REQUIRES:
                why = ", ".join("%s %s" % (k.replace("_", " "), fid.get(k)) for k in (
                    "complete_source_coverage", "transcription_fidelity", "translation_fidelity"))
                prev.append("%s: the statement (%s) is printed as a DRAFT until it is verified against "
                            "its source - automated checks: %s" % (
                                NOTE_TAG, rec.get("source_document") or "statement", why.replace(";", ",")))
        first = first or fid
    store(fields, cont)
    if prev or fields.get("_coverage_notes"):
        fields["_coverage_notes"] = "; ".join(prev)
    return first


def _pages_of(rec: Dict[str, Any]) -> set:
    pages = set()
    for x in (rec.get("pages") if isinstance(rec.get("pages"), list) else
              re.split(r"[,\s]+", str(rec.get("source_pages") or ""))):
        a, _, b = str(x).partition("-")
        if a.strip().isdigit():
            pages.update(range(int(a), int(b if b.strip().isdigit() else a) + 1))
    return pages


def statement_page_map(fields: Dict[str, Any]) -> Dict[str, set]:
    """{source document: its statement pages} of every statement on record (an
    empty set = the whole document). A source that is not a statement is absent:
    its pages stay claim evidence."""
    out: Dict[str, set] = {}
    for rec in container((fields or {}).get("fire_statement"))["statements"]:
        if (rec.get("fidelity") or {}).get("status") == NOT_A_STATEMENT:
            continue
        doc = str(rec.get("source_document") or "").strip()
        if doc:
            pages = _pages_of(rec)
            out[doc] = set() if (doc in out and not out[doc]) or not pages else (out.get(doc, set()) | pages)
    return out


def statement_pages(fields: Dict[str, Any]) -> Tuple[str, set]:
    """(source document, its statement pages) of the case's FIRST statement record --
    ('', set()) when there is none. An empty page set means the whole document."""
    for rec in container((fields or {}).get("fire_statement"))["statements"]:
        if (rec.get("fidelity") or {}).get("status") == NOT_A_STATEMENT:
            return "", set()              # not a statement: its pages are claim evidence
        return str(rec.get("source_document") or "").strip(), _pages_of(rec)
    return "", set()


def verified_statement(fields: Dict[str, Any], prov: Optional[Dict[str, Any]] = None
                       ) -> List[Tuple[str, Optional[int], str]]:
    """[(source document, page, English text)] of every statement usable as
    ATTRIBUTED testimony elsewhere in the report ('The insured stated ...'): a genuine
    statement whose English text is on record -- verified, or a complete candidate
    awaiting review (a FINAL issue waits for that review; the testimony is never our
    observation and never more than what it says). Only a statement whose source
    coverage is ESTABLISHED (COMPLETE) -- or one verified (HUMAN_APPROVED /
    AUTO_VERIFIED) -- supports anything: one known to be INCOMPLETE, one whose
    completeness was never accounted for (UNACCOUNTED: an older record, a check that
    did not run), one that is not a statement at all, or text a surveyor removed,
    supports nothing (its section still prints, as a labelled draft)."""
    out = []
    for v in statement_views(fields or {}, prov or {}):
        if v.get("index") is None or not v.get("text", "").strip() or v.get("removed"):
            continue
        if v["content"] != COMPLETE and v["verification"] not in (HUMAN_APPROVED, AUTO_VERIFIED):
            continue
        rec = v["record"]
        page = (rec.get("pages") or [None])[0] if isinstance(rec.get("pages"), list) else None
        out.append((str(rec.get("source_document") or "statement"), page, v["text"]))
    return out


# ── Statement FACTS (outside Quote / Unquote) ───────────────────────────────
# The verified English statement, sentence by sentence, as factual units holding
# ONLY what the statement says. A property the sentence does not state is absent,
# never filled. The report may re-word a fact (with attribution); the SEMANTIC
# LOCK (narrative_guard) keeps its actor, event, time, approximation, negation and
# kind of knowledge.
_KNOWLEDGE = (("was_informed", r"\b(?:was|were|been)\s+(?:informed|told)|came\s+to\s+know|"
                               r"learnt|learned|got\s+(?:a\s+)?(?:call|information)"),
              ("heard", r"\bheard\b"),
              ("believed", r"\b(?:believe[ds]?|think|thought|feel|felt)\b"),
              ("suspected", r"\bsuspect\w*|\bdoubt\w*"),
              ("saw", r"\b(?:saw|seen|see|noticed|observed|found|discovered|watched)\b"),
              ("reported", r"\b(?:reported|informed|intimated|told|called)\b"))
_APPROX_RE = re.compile(r"\b(?:about|around|approximately|approx\.?|nearly|roughly|almost|"
                        r"some|or\s+so)\b", re.I)
_UNCERTAIN_RE = re.compile(r"\b(?:perhaps|maybe|may|might|possibly|probably|likely|"
                           r"not\s+sure|unsure|seems?|appears?)\b", re.I)
_NEGATION_RE = re.compile(r"\b(?:no|not|never|nothing|none|nobody|neither|nor|without)\b|n't\b",
                          re.I)
_S_TIME_RE = re.compile(r"\b\d{1,2}[:.]\d{2}\s*(?:hrs?|hours)?\s*(?:am|pm|a\.m\.|p\.m\.)?|"
                        r"\b\d{1,2}\s*(?:am|pm|a\.m\.|p\.m\.)|\b\d{1,2}\s+o'?clock", re.I)
_S_DATE_RE = re.compile(r"\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b|\b\d{1,2}(?:st|nd|rd|th)?\s+"
                        r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+\d{4}",
                        re.I)
_S_QTY_RE = re.compile(r"\b\d[\d,]*(?:\.\d+)?\s*(?:feet|foot|ft|inch\w*|metres?|meters?|m|cm|"
                       r"kg|kgs|litres?|nos?\.?|pieces?|pcs|bags?|packets?|cartons?|boxes|"
                       r"floors?|rooms?|days?|hours?|minutes?)\b", re.I)
_S_PLACE_RE = re.compile(r"\b(?:in|inside|at|into|near|from)\s+(?:the|my|our|his|her|their)\s+"
                         r"([a-z]+(?:\s+[a-z]+){0,2})", re.I)


def statement_facts(text: str, speaker: str = "") -> List[Dict[str, Any]]:
    """[{actor, action, knowledge_type, date, time, location, quantity, uncertainty,
    negation, source_span, text}] -- one unit per statement sentence that states
    something (a date, a time, a quantity or an act of knowledge). Pure,
    deterministic; a property the sentence does not state is not in its unit."""
    out: List[Dict[str, Any]] = []
    t = str(text or "")
    for m in re.finditer(r"[^.!?\n]+[.!?]?", t):
        s = m.group(0).strip()
        if len(s.split()) < 3:
            continue
        u: Dict[str, Any] = {"text": s, "source_span": [m.start(), m.end()]}
        if re.match(r"(?i)\s*(?:i|we|my|our)\b", s) or re.search(r"(?i)\b(?:i|we)\b", s):
            u["actor"] = speaker or "speaker"
        for kind, rx in _KNOWLEDGE:
            km = re.search(rx, s, re.I)
            if km:
                u["knowledge_type"], u["action"] = kind, km.group(0).lower()
                break
        for key, rx in (("date", _S_DATE_RE), ("time", _S_TIME_RE), ("quantity", _S_QTY_RE)):
            vals = [x.group(0).strip() for x in rx.finditer(s)]
            if vals:
                u[key] = vals
        pm = _S_PLACE_RE.search(s)
        if pm:
            u["location"] = pm.group(0)
        if _APPROX_RE.search(s):
            u["uncertainty"] = "approximate"
        if _UNCERTAIN_RE.search(s):
            u["uncertainty"] = "uncertain"
        if _NEGATION_RE.search(s):
            u["negation"] = True
        if any(k in u for k in ("date", "time", "quantity", "knowledge_type")):
            out.append(u)
    return out


def requires_confirmation(rec: Any) -> bool:
    """True when the (first) record's automated checks did not pass: a draft until
    it is verified -- printed, labelled, never presented as a verified quotation."""
    recs = container(rec)["statements"]
    return bool(recs) and (recs[0].get("fidelity") or {}).get("status") == REQUIRES


# ═════════════════════════════════════════════════════════════════════════════
# The STATEMENT CONTRACT: records, review, release
# ═════════════════════════════════════════════════════════════════════════════
CONTRACT = "fire-stmt-2"
STATEMENT_KEY = "fire_statement"
APPROVAL_KEY = "_statement_approval"      # the surveyor's explicit review records (Builder metadata)
DETECTED_KEY = "_statement_detected"      # documents whose own extraction records a statement
DRAFT_NOTE = "Draft English translation — requires source verification."
DRAFT_NOTE_EN = "Draft transcription — requires source verification."
HUMAN_APPROVED, AUTO_VERIFIED, PENDING_REVIEW = "HUMAN_APPROVED", "AUTO_VERIFIED", "PENDING_REVIEW"
COMPLETE, INCOMPLETE, UNACCOUNTED = "COMPLETE", "INCOMPLETE", "UNACCOUNTED"
NOT_TRANSCRIBED = "NOT_TRANSCRIBED"
# How the reviewer established the text. Typing in the statement box is none of these.
APPROVAL_BASES = {"SOURCE_COMPARED": "compared with every source page: complete and faithful"}
MANUAL_SOURCES = ("manual", "user", "user_saved")
MAX_STATEMENTS = 6
# An explicit marker for an unreadable span ('[illegible]', '[unclear]',
# '[illegible in source]', '[source page 2 not transcribed]' is NOT one: that is a hole).
MARKER_RE = re.compile(r"\[\s*(?:illegible|unclear|unreadable|not\s+legible)\b[^\]]{0,80}\]", re.I)
# A HOLE: part of the statement is missing from its source or its transcription
# ('[source page 2 not transcribed]', an OCR '[cropped]' / '[cut off]' edge).
HOLE_RE = re.compile(r"\[\s*source\s+page\s+\d+[^\]]{0,60}not\s+transcribed[^\]]{0,40}\]|"
                     r"\[\s*(?:cropped|cut[\s-]*off|truncated|incomplete|text\s+missing)\b[^\]]{0,40}\]", re.I)
_TEXT_KEY_RE = re.compile(r"^fire_eyewitness(?:_(\d+))?$")
_OWNER_ROLE_RE = re.compile(r"\b(?:proprietor|proprietress|owner|partner|director|managing\s+director)\b", re.I)
_ROLE_WORD_RE = re.compile(
    r"\b(?:guard|watchman|security|employee|staff|worker|supervisor|manager|owner|proprietor|"
    r"proprietress|director|partner|driver|operator|neighbou?r|accountant|clerk|engineer|technician|"
    r"representative|in-?charge|caretaker|attendant|helper|cashier|salesman|witness|occupant|tenant|"
    r"insured|deponent|executive|officer|assistant|lineman|electrician|foreman|agent|chairman|"
    r"secretary|president)\b", re.I)


# a KINSHIP word names a relation to someone the record does not name: never a person's
# name ('The written statement of Mother') and, without its possessor, no description
_KIN_RE = re.compile(r"\b(?:mother|father|son|daughter|wife|husband|brother|sister|uncle|aunt|"
                     r"nephew|niece|grand(?:son|daughter|father|mother)|(?:son|daughter)-in-law|"
                     r"relative|family\s+member)\b", re.I)
_LATIN_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'\-]{1,60}$")
_SELF_NAME_RE = re.compile(r"^\s*(?:(?i:(?:respected\s+|dear\s+)?(?:sir|madam)(?:\s*/\s*madam)?)\s*[,:]?\s*)?"
                           r"(?:I|My\s+name\s+is)\s*,?\s+(?:Mr\.?\s+|Mrs\.?\s+|Ms\.?\s+|Shri\s+|Smt\.?\s+)?"
                           r"((?:[A-Z][a-z]+)(?:\s+[A-Z][a-z]+){0,3})(?=[\s,]+(?:[a-z]|S/O|D/O|W/O)|\s*,|$)")


def maker_name_latin(rec: Dict[str, Any]) -> str:
    """The statement maker's name in the report's (Latin) script: the record's own name
    when it is written so, else the name the English text gives its speaker in the first
    person ('I Qzam Rao am working ...'); '' when neither -- a source-script name is
    never printed in an English report, and no name is borrowed from another document."""
    nm = re.sub(r"\s+", " ", str((rec or {}).get("speaker_name") or "")).strip(" .,;")
    if nm and _LATIN_NAME_RE.match(nm) and not (_ROLE_WORD_RE.search(nm) or _KIN_RE.search(nm)):
        return nm
    en = str((rec or {}).get("translation_english") or "")
    m = _SELF_NAME_RE.match(en)
    if m and not _ROLE_WORD_RE.search(m.group(1)):
        return m.group(1).strip()
    return _latin_spelling(nm, en) if nm and re.search(r"[ऀ-ॿ]", nm) else ""


# Devanagari consonants -> one Latin class each (aspiration / y / h dropped, as _skel does)
_DEVA = dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमरलळवशषस",
                 "kkggnccjjnttddnttddnppbbmrllvsss"))


def _skel(word: str) -> str:
    """A name word's consonant skeleton, script-blind: 'Ramrao' and 'रामराव' both 'rmr(v)',
    'Patil' and 'पाटील' both 'ptl' -- vowels, aspiration and y never count."""
    if re.search(r"[ऀ-ॿ]", word):
        out = []
        for i, ch in enumerate(word):
            if ch in "ंँ":            # anusvara / chandrabindu: m before a labial, else n
                out.append("m" if word[i + 1:i + 2] in ("प", "फ", "ब", "भ", "म") else "n")
            else:
                out.append(_DEVA.get(ch, ""))
        return "".join(out)
    w = re.sub(r"[^a-z]", "", word.lower()).replace("ch", "c").replace("sh", "s").replace("ph", "p")
    w = w.replace("f", "p").replace("w", "v").replace("z", "j").replace("q", "k").replace("x", "ks")
    return re.sub(r"[aeiouyh]", "", w)


def _latin_spelling(name: str, english: str) -> str:
    """The Latin spelling the statement's OWN English text gives a name its record holds in a
    source script: the run of as many capitalised words whose consonant skeletons match word
    for word (difflib ratio >= 0.75, same first consonant). '' when none -- never a guess.
    ponytail: Devanagari only; add a script's consonant table when another script needs it."""
    src = [_skel(w) for w in name.split() if _skel(w)]
    if not src:
        return ""
    for run in re.findall(r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*", english):
        words = run.split()
        for i in range(len(words) - len(src) + 1):
            cand = words[i:i + len(src)]
            sk = [_skel(w) for w in cand]
            if all(s and t and s[0] == t[0] and difflib.SequenceMatcher(None, s, t).ratio() >= 0.75
                   for s, t in zip(src, sk)):
                return " ".join(cand)
    return ""


def text_key(i: int) -> str:
    """The Builder / report key of statement i's English text (0 -> fire_eyewitness)."""
    return "fire_eyewitness" if not i else "fire_eyewitness_%d" % (i + 1)


def intro_key(i: int) -> str:
    """The derived key of statement i's attribution line (editable in the Builder)."""
    return "fire_eyewitness_intro" if not i else "fire_eyewitness_intro_%d" % (i + 1)


def is_text_key(key: Any) -> bool:
    return bool(_TEXT_KEY_RE.match(str(key or "")))


def text_sha(text: Any) -> str:
    """The identity of a statement text: layout-only normalisation (every whitespace
    run, a source soft wrap, a paragraph break) never changes it; a word does."""
    t = unicodedata.normalize("NFC", str(text or ""))
    return hashlib.sha256(re.sub(r"\s+", "", t).encode("utf-8")).hexdigest()[:16]


def container(raw: Any) -> Dict[str, Any]:
    """{'contract', 'found', 'statements': [record, ...], ...} of a stored value. A
    single record (an earlier contract) is ONE statement; unreadable -> none."""
    try:
        v = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
    except ValueError:
        v = {}
    if not isinstance(v, dict):
        return {"contract": "", "found": False, "statements": []}
    if isinstance(v.get("statements"), list):
        out = dict(v)
        out["statements"] = [r for r in v["statements"] if isinstance(r, dict)][:MAX_STATEMENTS]
        return out
    if v.get("translation_english") or v.get("transcription_original") or v.get("fidelity"):
        return {"contract": str(v.get("contract") or ""), "found": True, "statements": [v],
                "legacy_single": True}
    return {"contract": str(v.get("contract") or ""), "found": bool(v.get("found")),
            "statements": [], **{k: v[k] for k in ("status", "searched", "reason") if k in v}}


def store(fields: Dict[str, Any], cont: Dict[str, Any]) -> None:
    """Write the records back in the shape they were read (a single earlier-contract
    record stays a single record)."""
    if cont.get("legacy_single") and len(cont.get("statements") or []) == 1:
        fields[STATEMENT_KEY] = json.dumps(cont["statements"][0], ensure_ascii=False)
    else:
        fields[STATEMENT_KEY] = json.dumps({k: v for k, v in cont.items() if k != "legacy_single"},
                                           ensure_ascii=False)


def record_id(rec: Dict[str, Any]) -> str:
    """A statement's stable identity: its own id, else its source document + pages."""
    rid = str((rec or {}).get("statement_id") or "").strip()
    if rid:
        return rid
    base = "%s|%s" % (_norm_doc((rec or {}).get("source_document")), str((rec or {}).get("source_pages") or ""))
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:12]


def _json_records(raw: Any) -> List[Dict[str, Any]]:
    try:
        v = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or [])
    except ValueError:
        v = []
    if isinstance(v, dict):
        v = [v]
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def approval_error(appr: Dict[str, Any], rec: Dict[str, Any], text: str) -> str:
    """'' when `appr` is a valid explicit review of THIS text of THIS statement's
    source; else why it does not count. Bound to the source content hash, the
    transcription and the translation: changing any of them withdraws it."""
    if not isinstance(appr, dict):
        return "is not a review record"
    if str(appr.get("statement_id") or "") != record_id(rec):
        return "names another statement"
    if str(appr.get("translation_sha") or "") != text_sha(text):
        return "was made for a different English text (the translation changed after it was approved)"
    if str(appr.get("transcription_sha") or "") != text_sha(rec.get("transcription_original")):
        return "was made for a different transcription of the source"
    if rec.get("source_changed") or (
            rec.get("source_hash") and str(appr.get("source_hash") or "") != str(rec["source_hash"])):
        return "was made for a different version of the source document"
    if str(appr.get("basis") or "") not in APPROVAL_BASES:
        return "states no review basis"
    if not str(appr.get("reviewed_by") or "").strip() or not str(appr.get("reviewed_at") or "").strip():
        return "is not attributed (who, when)"
    return ""


def make_approval(rec: Dict[str, Any], text: str, reviewed_by: str, reviewed_at: str,
                  accept_marked_unreadable: bool = False, basis: str = "SOURCE_COMPARED") -> Dict[str, Any]:
    """The review record the Builder's explicit 'Approve' action writes (the
    frontend builds the identical record: frontend/views/report/statement.py)."""
    return {"statement_id": record_id(rec), "source_document": str(rec.get("source_document") or ""),
            "source_hash": str(rec.get("source_hash") or ""),
            "transcription_sha": text_sha(rec.get("transcription_original")),
            "translation_sha": text_sha(text), "basis": basis,
            "accept_marked_unreadable": bool(accept_marked_unreadable),
            "reviewed_by": str(reviewed_by or "").strip(), "reviewed_at": str(reviewed_at or "").strip(),
            "contract": CONTRACT}


def _uncovered_runs(src: str, transcription: str, min_words: int = 4) -> List[str]:
    """Runs of >= `min_words` source words that the transcription does not carry
    (for the reviewer: letterhead, addressee, signature -- or missing testimony)."""
    sw, tw = _words(src), _words(transcription)
    if not sw:
        return []
    sm = difflib.SequenceMatcher(None, sw, tw, autojunk=False)
    out = []
    for op, a1, a2, _b1, _b2 in sm.get_opcodes():
        if op in ("delete", "replace") and a2 - a1 >= min_words:
            out.append(" ".join(sw[a1:a2])[:160])
    return out[:20]


def detected(fields: Dict[str, Any]) -> List[Dict[str, Any]]:
    """[{document, pages, signals}] -- documents whose OWN extraction records a
    statement (repo_fill.statement_detection), whether or not one was transcribed."""
    return [d for d in _json_records((fields or {}).get(DETECTED_KEY)) if d.get("document")]


def statement_views(fields: Dict[str, Any], prov: Optional[Dict[str, Any]] = None,
                    deleted: Iterable[str] = (), hidden: bool = False) -> List[Dict[str, Any]]:
    """One view per genuine statement on record, in order -- what the report prints
    and why. Pure. Each view: index, record, key, text, content, verification,
    approval (valid record or None), approval_rejected, markers, holes, removed,
    stale_summaries, draft, blockers [(code, actionable reason)].

    A statement a document's extraction records but no transcription carries is a
    view of its own (index None, content NOT_TRANSCRIBED): presence is never
    withdrawn because its text is missing."""
    prov, f = prov or {}, fields or {}
    deleted = set(deleted or ())
    cont = container(f.get(STATEMENT_KEY))
    approvals = _json_records(f.get(APPROVAL_KEY))
    basis = cont.get("summaries_basis") if isinstance(cont.get("summaries_basis"), dict) else {}
    out: List[Dict[str, Any]] = []
    for i, rec in enumerate(cont["statements"]):
        fid = rec.get("fidelity") or {}
        if fid.get("status") == NOT_A_STATEMENT:
            continue
        k = text_key(i)
        edited = str((prov.get(k) or {}).get("source") or "") in MANUAL_SOURCES
        text = str(f[k] if (k in f and f.get(k) is not None) else rec.get("translation_english") or "")
        doc = str(rec.get("source_document") or "the statement")
        # B. CONTENT
        if str(rec.get("completeness") or "") == INCOMPLETE or rec.get("missing_pages") or HOLE_RE.search(text):
            content = INCOMPLETE
        elif str(rec.get("completeness") or "") == COMPLETE or fid.get("complete_source_coverage") == PASS:
            content = COMPLETE
        else:
            content = UNACCOUNTED
        # C. VERIFICATION (an approval of exactly this text, else the automated check)
        appr, rejected = None, []
        for a in approvals:
            if str(a.get("statement_id") or "") != record_id(rec):
                continue
            why = approval_error(a, rec, text)
            if why:
                rejected.append(why)
            else:
                appr = a
        if appr:
            verification = HUMAN_APPROVED
        elif fid.get("status") == VERIFIED and text_sha(text) == text_sha(rec.get("translation_english")):
            verification = AUTO_VERIFIED
        else:
            verification = PENDING_REVIEW
        # A lexical equality check cannot verify an ambiguous equipment rating.
        # The surveyor's approval remains bound to the exact quotation and source.
        fidelity_hints = review_hints(rec)
        if not appr and any(h["code"] in ("EQUIPMENT_RATING_AMBIGUOUS", "PROPER_NAME_READINGS_DIFFER",
                                          "TRANSLATION_GRAMMAR_REVIEW") for h in fidelity_hints):
            verification = PENDING_REVIEW
        markers = MARKER_RE.findall(text)
        holes = HOLE_RE.findall(text)
        removed = bool(k in deleted or hidden or (edited and not text.strip()))
        blockers: List[Tuple[str, str]] = []
        if removed:
            blockers.append(("STATEMENT_SECTION_REMOVED",
                             "the genuine statement in %s is on record but its section was removed or "
                             "emptied in the Report Builder - restore it (Report Narrative) before a FINAL "
                             "issue" % doc))
        else:
            if rec.get("source_changed"):
                blockers.append(("STATEMENT_SOURCE_CHANGED",
                                 "%s was replaced after its statement was transcribed - prepare the "
                                 "statement again from the current document and review it" % doc))
            if content == INCOMPLETE and verification != HUMAN_APPROVED:
                miss = ", ".join(str(p) for p in rec.get("missing_pages") or []) or "part of the text"
                blockers.append(("STATEMENT_INCOMPLETE",
                                 "the statement in %s is not completely transcribed (%s) - complete it from "
                                 "the source pages and approve it" % (doc, ("page(s) " + miss)
                                                                      if rec.get("missing_pages") else miss)))
            if content == UNACCOUNTED and verification != HUMAN_APPROVED:
                blockers.append(("STATEMENT_COMPLETENESS_UNACCOUNTED",
                                 "whether the text of the statement in %s covers its whole source has "
                                 "never been established (a record from before the source-coverage check) - "
                                 "compare it with the source pages and approve it, or prepare it again" % doc))
            if verification == PENDING_REVIEW:
                blockers.append(("STATEMENT_REVIEW_REQUIRED",
                                 "the English text of the statement in %s has not been verified against its "
                                 "source pages - review it under Statement review and approve it" % doc))
            if markers and not (appr and appr.get("accept_marked_unreadable")):
                blockers.append(("STATEMENT_UNREADABLE_UNRESOLVED",
                                 "the statement in %s carries %d unreadable / unclear passage(s) - resolve them "
                                 "from the source or accept them as unreadable when approving" % (doc, len(markers))))
            left = untranslated_words(text)
            if left and verification != HUMAN_APPROVED:
                # only the reviewer's explicit approval of this very text keeps a source-script
                # word in the quotation (a name whose English spelling the documents never give)
                blockers.append(("STATEMENT_UNTRANSLATED_TEXT",
                                 "the English text of the statement in %s still carries %d word(s) in the source "
                                 "script ('%s') - translate them (a name takes its established English spelling) "
                                 "or approve the text as it stands" % (doc, len(left), " ".join(left[:8]))))
            if holes:
                blockers.append(("STATEMENT_INCOMPLETE",
                                 "the statement in %s still marks untranscribed source pages" % doc))
        rid = record_id(rec)
        stale = bool(basis.get(rid)) and basis.get(rid) != text_sha(text)
        out.append({"index": i, "record": rec, "key": k, "intro_key": intro_key(i), "text": text,
                    "edited": edited, "content": content, "verification": verification,
                    "approval": appr, "approval_rejected": rejected, "markers": markers, "holes": holes,
                    "removed": removed, "stale_summaries": stale,
                    "draft": verification == PENDING_REVIEW,
                    "blockers": list(dict.fromkeys(blockers))})
    if not cont["statements"]:
        # A statement the SURVEYOR entered (typed into the Builder) with no record
        # behind it: printed as their statement, a draft until they approve it --
        # saving it is never the approval. Model text with no record behind it
        # (an earlier summary in fire_eyewitness) is never a quotation.
        k = text_key(0)
        text = str(f.get(k) or "")
        if text.strip() and str((prov.get(k) or {}).get("source") or "") in MANUAL_SOURCES:
            rec = {"statement_id": "surveyor-entered", "source_document": "", "source_pages": "",
                   "source_language": "English", "transcription_original": text,
                   "translation_english": text, "entered_by_surveyor": True}
            appr = next((a for a in approvals if str(a.get("statement_id") or "") == "surveyor-entered"
                         and str(a.get("translation_sha") or "") == text_sha(text)
                         and str(a.get("basis") or "") in APPROVAL_BASES
                         and str(a.get("reviewed_by") or "").strip()), None)
            markers = MARKER_RE.findall(text)
            blockers = []
            if k in deleted or hidden:
                blockers.append(("STATEMENT_SECTION_REMOVED", "the statement entered in the Report Builder "
                                 "was removed - restore it before a FINAL issue"))
            else:
                if not appr:
                    blockers.append(("STATEMENT_REVIEW_REQUIRED", "the statement entered in the Report "
                                     "Builder has not been approved against its source"))
                if markers and not (appr and appr.get("accept_marked_unreadable")):
                    blockers.append(("STATEMENT_UNREADABLE_UNRESOLVED", "the entered statement carries "
                                     "%d unreadable / unclear passage(s)" % len(markers)))
                if untranslated_words(text) and not appr:
                    blockers.append(("STATEMENT_UNTRANSLATED_TEXT", "the entered statement still carries words "
                                     "in the source script ('%s') - translate them or approve the text as it "
                                     "stands" % " ".join(untranslated_words(text)[:8])))
            out.append({"index": 0, "record": rec, "key": k, "intro_key": intro_key(0), "text": text,
                        "edited": True, "content": COMPLETE,
                        "verification": HUMAN_APPROVED if appr else PENDING_REVIEW, "approval": appr,
                        "approval_rejected": [], "markers": markers, "holes": [],
                        "removed": bool(k in deleted or hidden), "stale_summaries": False,
                        "draft": not appr, "blockers": blockers})
    seen_docs = {_norm_doc(v["record"].get("source_document")) for v in out}
    seen_docs |= {_norm_doc(r.get("source_document")) for r in cont["statements"]}
    for d in detected(f):
        if _norm_doc(d.get("document")) in seen_docs:
            continue
        doc = str(d.get("document"))
        out.append({"index": None, "record": {"source_document": doc, "source_pages": d.get("pages") or ""},
                    "key": "", "intro_key": "", "text": "", "edited": False,
                    "content": NOT_TRANSCRIBED, "verification": PENDING_REVIEW, "approval": None,
                    "approval_rejected": [], "markers": [], "holes": [], "removed": bool(hidden),
                    "stale_summaries": False, "draft": True, "signals": d.get("signals") or [],
                    "blockers": [("STATEMENT_NOT_TRANSCRIBED",
                                  "%s records a statement (%s) but its text has not been transcribed and "
                                  "translated - prepare the narrative again or type the complete statement "
                                  "from the source" % (doc, ", ".join(d.get("signals") or []) or "statement"))]})
    return out


def release_blockers(views: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """[{code, detail}] every statement condition a FINAL issue must wait for."""
    out = []
    for v in views:
        for code, why in v.get("blockers") or []:
            item = {"code": code, "detail": why}
            if item not in out:
                out.append(item)
    return out


def _date_text(v: str) -> str:
    m = re.search(r"(\d{1,2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{2,4})", str(v or ""))
    if not m:
        return ""
    y = m.group(3) if len(m.group(3)) == 4 else "20" + m.group(3)
    return "%02d-%02d-%s" % (int(m.group(1)), int(m.group(2)), y)


_QUOTED_AS_UNDER = "as per which the sequence of loss is quoted as under:"


def maker_description(rec: Dict[str, Any], insured_name: str = "", text: str = "") -> str:
    """WHO made the statement, as the statement itself records them: 'Qzam Rao, Senior
    Executive', 'the proprietor of the insured, M/s. X', 'the security guard', or ''. A name
    only when the statement gives it (in the report's script); the relationship to the
    insured only when the statement states an ownership role and names the insured."""
    role = re.sub(r"^(?:the|a|an)\s+", "", str(rec.get("speaker_role") or "").strip(), flags=re.I).rstrip(".,;")
    if rec.get("role_conflict"):
        # another record contradicts the role (another person in it, a non-owner relation, the
        # maker's own words): the name stands on its own, the role waits for the surveyor
        role = ""
    name = maker_name_latin(rec)
    body = " ".join(str(rec.get(k) or "") for k in ("transcription_original", "translation_english")) + " " + text
    ins = re.sub(r"^M/s\.?\s*", "", str(insured_name or "").split("\n")[0], flags=re.I).strip()
    core = [w for w in re.findall(r"[a-z]{3,}", ins.lower()) if w not in ("ltd", "limited", "pvt", "private",
                                                                        "the", "and", "company")]
    names_insured = bool(core) and all(w in body.lower() for w in core)
    if role and _KIN_RE.search(role) and not _ROLE_WORD_RE.search(role):
        role = ""                        # 'Mother' -- of whom? kept in the record, never a name
    if role and not _ROLE_WORD_RE.search(role):
        # the record names a PERSON where a role belongs: their name, as written (Latin only)
        name, role = (name or (role if _LATIN_NAME_RE.match(role) else "")), ""
    if not role:
        return name
    own = (" of the insured, M/s. %s" % ins) if (_OWNER_ROLE_RE.search(role) and names_insured) else ""
    if name:
        return "%s, %s%s" % (name, " ".join(w[:1].upper() + w[1:] for w in role.split()), own)
    # 'the security guard' (an acronym such as 'MD' keeps its capitals)
    return "the %s%s" % (role if (role.isupper() and len(role) <= 5) else role.lower(), own)


def _attendee_text(a: Dict[str, Any], insured: str) -> str:
    d = str(a.get("designation") or "").strip()
    cap = str(a.get("capacity") or "").strip()
    out = str(a.get("name") or "").strip() + ((", " + d) if d else "")
    if cap == "representative of the insured":
        out += (" and " if d else ", ") + "representative of the insured" + (", M/s. %s" % insured if insured else "")
    elif cap:
        out += " (%s)" % cap
    return out


def introduction(rec: Dict[str, Any], attendees: List[Dict[str, Any]] = (), insured_name: str = "",
                 recorded: bool = False, first: bool = True, text: str = "") -> str:
    """The AKG introduction of ONE statement block, ending '... as per which the sequence of
    loss is quoted as under:'. 'We met' names ONLY the persons a meeting / inspection record
    documents as met (survey_attendees) -- never a contact, an official or anyone a mail
    names; 'recorded' only when the maker is one of them and the statement was taken at the
    survey, else the written statement 'was obtained'. No pronoun is guessed; the date, the
    language and the review state stay in the record (the release gate reads them)."""
    ins = re.sub(r"^M/s\.?\s*", "", str(insured_name or "").split("\n")[0], flags=re.I).strip()
    met = [a for a in attendees or () if isinstance(a, dict) and a.get("met") and a.get("name")]
    maker = maker_description(rec, insured_name, text)
    if ", " in maker:
        maker += ","                         # 'of Qzam Rao, Senior Executive, was obtained'
    maker_att = next((a for a in met if a.get("statement_maker")), None)
    if not first:
        if recorded and maker_att:
            return "We also recorded the statement of %s, %s" % (_attendee_text(maker_att, ins), _QUOTED_AS_UNDER)
        # an unnamed maker is simply not named (the record keeps it), never a client-facing note
        return ("The written statement of %s was also obtained, %s" % (maker, _QUOTED_AS_UNDER) if maker
                else "A further written statement was obtained, " + _QUOTED_AS_UNDER)
    if met:
        listed = [_attendee_text(a, ins) for a in met]
        sep = "; " if any(", " in x for x in listed) else ", "       # items that carry commas
        who = listed[0] if len(listed) == 1 else sep.join(listed[:-1]) + sep.rstrip() + " and " + listed[-1]
        if recorded and maker_att:
            return ("During our survey, we met with %s, and recorded the statement%s, %s"
                    % (who, "" if len(met) == 1 else " of %s" % maker_att["name"], _QUOTED_AS_UNDER))
        lead = "During our survey, we met with %s. " % who
    else:
        lead = ""
    if maker:
        return lead + "The written statement of %s was obtained, %s" % (maker, _QUOTED_AS_UNDER)
    return lead + "A written statement was obtained, " + _QUOTED_AS_UNDER


if __name__ == "__main__":                                   # self-check, offline
    src = "मैं गार्ड हूँ। दिनांक 30-09-2026 को मैंने धुआँ देखा।"
    good = {"source_language": "Hindi", "transcription_original": src,
            "translation_english": "I am a guard. On 30-09-2026 I saw smoke."}
    assert check(good, src, False)["status"] == REQUIRES
    assert check(good, src, True)["status"] == REQUIRES             # image source: never automatic
    bad = dict(good, transcription_original=src.replace("धुआँ", "आग"))
    r = check(bad, src, False)
    assert r["status"] == REQUIRES and r["unverified"][0]["transcription"] == "आग"
    en = {"source_language": "English", "transcription_original": "I saw smoke at 4:50 AM.",
          "translation_english": "I saw smoke at 4:50 AM."}
    assert check(en, "I saw smoke at 4:50 AM.", False)["status"] == VERIFIED
    # the contract: a pending review never withdraws the statement; only an explicit,
    # attributed approval of THIS text verifies it; an edit withdraws the approval
    rec = dict(good, source_document="s.pdf", source_pages="1", fidelity={"status": REQUIRES})
    f = {STATEMENT_KEY: json.dumps(rec), "fire_eyewitness": good["translation_english"]}
    v = statement_views(f)[0]
    # a record from before the source-coverage check also names its unestablished completeness
    assert v["draft"] and v["text"] and [c for c, _ in v["blockers"]] == [
        "STATEMENT_COMPLETENESS_UNACCOUNTED", "STATEMENT_REVIEW_REQUIRED"]
    appr = make_approval(rec, v["text"], "Surveyor A", "2026-10-14T10:00:00")
    f[APPROVAL_KEY] = json.dumps([appr])
    v = statement_views(f)[0]
    assert v["verification"] == HUMAN_APPROVED and not v["blockers"]
    f["fire_eyewitness"] = v["text"] + " I also saw sparks."
    v = statement_views(f, {"fire_eyewitness": {"source": "manual"}})[0]
    assert v["verification"] == PENDING_REVIEW and v["approval_rejected"]
    assert text_sha("I saw\n\nsmoke.") == text_sha("I saw smoke.") != text_sha("I saw fire.")
    # the maker: a kinship word is never a name; a source-script name takes the Latin spelling
    # the statement's own English text gives it; a salutation before "I, <name>" is no bar
    _nm = "सुनीता रामराव पाटील"
    assert maker_description({"speaker_role": "Mother", "translation_english": "We lost panels."}) == ""
    assert maker_name_latin({"speaker_name": _nm, "translation_english":
                             "- Sunita Ramrao Patil. The plant is in my son's name, Ganesh Patil."}) == \
        "Sunita Ramrao Patil"
    assert maker_name_latin({"speaker_name": _nm, "translation_english": "Qzam Kumar Rao signed."}) == ""
    assert maker_name_latin({"translation_english": "Sir, I, Qzam Rao, of Qzz village."}) == "Qzam Rao"
    assert testimony_title("STATEMENT OF EYEWITNESS / INSURED") and testimony_title("बयान")
    assert not testimony_title("STOCK STATEMENT - M/s Demo") and not testimony_title("Statement of Accounts")
    # an approval belongs to the source version it was made against
    f2 = {STATEMENT_KEY: json.dumps(dict(rec, source_hash="h1")), "fire_eyewitness": good["translation_english"]}
    f2[APPROVAL_KEY] = json.dumps([make_approval(dict(rec, source_hash="h1"), good["translation_english"],
                                                 "Surveyor A", "2026-10-14T10:00:00")])
    assert statement_views(f2)[0]["verification"] == HUMAN_APPROVED
    apply(f2, {}, {"documents": {"s.pdf": {"src_hash": "h2"}}}, upload_dir="")
    v2 = statement_views(f2)[0]
    assert v2["verification"] == PENDING_REVIEW and "STATEMENT_SOURCE_CHANGED" in [c for c, _ in v2["blockers"]]
    # the full-statement contract: duplicated / reordered / untranslated / summarised
    src3 = "aa bb cc dd ee one. ff gg hh ii jj two. kk ll mm nn oo three."
    sg = [{"page": 1, "original": "aa bb cc dd ee one.", "english": "A one."},
          {"page": 1, "original": "ff gg hh ii jj two.", "english": "F two."},
          {"page": 2, "original": "kk ll mm nn oo three.", "english": "K three."}]
    rec3 = {"source_language": "Hindi", "transcription_original": src3, "translation_english": "x"}
    codes = lambda s: [f["code"] for f in structure_findings(dict(rec3, segments=s), src3)]
    assert codes(sg) == []
    assert codes(sg + [sg[0]]) == ["DUPLICATED_SEGMENT"]
    assert codes([sg[1], sg[0], sg[2]]) == ["REORDERED_SEGMENTS"]
    assert codes([sg[0], sg[1], dict(sg[2], english="")]) == ["SEGMENT_UNTRANSLATED"]
    long_src = " ".join("w%d" % i for i in range(40))
    assert [f["code"] for f in structure_findings({"source_language": "Hindi", "transcription_original": long_src,
                                                   "translation_english": "A short summary."}, long_src)] \
        == ["TRANSLATION_SHORTER_THAN_SOURCE"]
    own = {"speaker_role": "Proprietor", "source_language": "Hindi", "statement_date": "06/10/2026",
           "translation_english": "I own Sun Traders."}
    assert introduction(own, [], "M/s. Sun Traders") == (
        "The written statement of the proprietor of the insured, M/s. Sun Traders, was obtained, "
        "as per which the sequence of loss is quoted as under:")
    hin = {"speaker_name": "क्यूज़ेड राव", "speaker_role": "Senior Executive",
           "translation_english": "I Qzam Rao am working on the post of Senior Executive ..."}
    rep = [{"name": "Qzam Rao", "designation": "Senior Executive", "capacity": "representative of the insured",
            "met": True, "statement_maker": True}]
    assert introduction(hin, rep, "M/s. Demo Supply Limited", recorded=True) == (
        "During our survey, we met with Qzam Rao, Senior Executive and representative of the insured, "
        "M/s. Demo Supply Limited, and recorded the statement, as per which the sequence of loss is quoted as under:")
    two = rep + [{"name": "Asha Rao", "designation": "Store Keeper", "met": True}]
    assert "we met with Qzam Rao, Senior Executive and representative of the insured, M/s. D; and Asha Rao, " \
           "Store Keeper, and recorded the statement of Qzam Rao," in introduction(hin, two, "M/s. D", recorded=True)
    assert introduction(hin, [], "M/s. D").startswith("The written statement of Qzam Rao, Senior Executive, was")
    assert "क्यूज़ेड" not in introduction(hin, rep, "M/s. D", recorded=True)
    assert introduction({}, []) == "A written statement was obtained, " + _QUOTED_AS_UNDER
    print("statement_fidelity self-check OK")
