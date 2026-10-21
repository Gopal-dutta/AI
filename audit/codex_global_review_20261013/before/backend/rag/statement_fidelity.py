"""backend/rag/statement_fidelity.py — the QUALITY GATE of a quoted statement.

Zero AI, zero network, deterministic. A complete statement record is not an
ACCURATE one: the model transcribes from the OCR text, and where the OCR of a
handwritten page is wrong the model "repairs" it by guessing ('इस पॉलिसी के अलावा'
read by OCR as 'इस देरी के अलावा' became 'इस दुकान के अलावा' -> "apart from this shop").
The SOURCE PAGE is authoritative; OCR is an intermediate representation.

A statement enters Quote / Unquote only when all three hold:

  COMPLETE_SOURCE_COVERAGE  the transcription covers the source text it came from
                            (>= COVERAGE_MIN of the source's words, in order);
  TRANSCRIPTION_FIDELITY    the transcription says what the source text says: no
                            word the source does not carry (a model "correction" of
                            the OCR is a guess, never verified) beyond a trivial
                            tolerance -- and a source read from an IMAGE (a scanned /
                            photographed / handwritten page) can never pass here,
                            because only the source image could verify it and this
                            path has no image check;
  TRANSLATION_FIDELITY      English source: the translation IS the transcription.
                            Other languages require human semantic verification;
                            matching figures cannot establish faithful meaning.

Otherwise the record carries status STATEMENT_REQUIRES_CONFIRMATION: the Builder
shows the extracted draft as "Requires statement verification" (the words that
could not be verified named), the report never quotes it, and a surveyor's own
edit of the statement becomes the quotation -- the source / OCR provenance stays
in the record.
"""
from __future__ import annotations

import difflib
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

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
# First-person singular: what a witness / the insured says THEY saw or did.
_FIRST_PERSON = re.compile(r"(?<![A-Za-z])I(?![A-Za-z])|\b(?:my|me|myself)\b|मैं|मैंने|मेरा|मेरी|"
                           r"मुझे|আমি|আমার|હું|મેં")


def statement_source_role(src: str) -> str:
    """'' when the text may be a statement; else what it is instead ('notice').
    Only AFFIRMATIVE evidence decides: a form / notice title at its head, no
    statement title and no first-person account."""
    head = str(src or "").strip()[:300]
    if _STATEMENT_TITLE.search(head) or len(_FIRST_PERSON.findall(str(src or ""))) >= 2:
        return ""
    return "notice" if _FORM_HEAD.search(head) else ""
COVERAGE_MIN = 1.0
SUBSTITUTION_MAX = 0.0             # share of words the source does not carry: none -- a
                                   # "corrected" word is a guess the source never verified
NOTE_TAG = "STATEMENT_FIDELITY_PENDING"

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
    _, pages = statement_pages({"fire_statement": record})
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
    out: Dict[str, Any] = {"unverified": []}
    metadata_only = bool(re.fullmatch(
        r"\s*(?:statement\s+(?:recorded|obtained)|witness\s+available)\s*[:=\-]?\s*(?:yes|no)?\s*[.!]?\s*",
        src, re.I))
    if not sw or not tw or metadata_only:
        out.update(complete_source_coverage=FAIL, transcription_fidelity=FAIL,
                   translation_fidelity=FAIL, reason="no stored source text for the statement")
    else:
        sm = difflib.SequenceMatcher(None, sw, tw, autojunk=False)
        matched = sum(b.size for b in sm.get_matching_blocks())
        coverage = matched / len(sw)
        subs = []
        for op, a1, a2, b1, b2 in sm.get_opcodes():
            if op in ("replace", "insert"):
                subs.append({"transcription": " ".join(tw[b1:b2]),
                             "source": " ".join(sw[a1:a2])})
        added = sum(len(s["transcription"].split()) for s in subs)
        out["coverage"] = round(coverage, 3)
        out["complete_source_coverage"] = PASS if coverage >= COVERAGE_MIN else FAIL
        out["unverified"] = subs[:40]
        if from_image:
            out["transcription_fidelity"] = UNVERIFIABLE
        else:
            out["transcription_fidelity"] = PASS if added <= SUBSTITUTION_MAX * len(tw) else FAIL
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
    out["status"] = (VERIFIED if all(out.get(k) == PASS for k in (
        "complete_source_coverage", "transcription_fidelity", "translation_fidelity"))
        else REQUIRES)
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


def apply(fields: Dict[str, Any], prov: Dict[str, Any], repo: Dict[str, Any],
          upload_dir: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Gate the statement record in `fields` in place. Returns the fidelity result
    (or None when there is no statement). A surveyor-confirmed statement (manual
    provenance on fire_eyewitness) is the quotation and is not re-gated."""
    raw = fields.get("fire_statement")
    try:
        rec = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
    except ValueError:
        return None
    if not isinstance(rec, dict) or not rec.get("translation_english"):
        return None
    if upload_dir is None:
        try:
            from backend.rag.ingestion import session_upload_dir
            upload_dir = session_upload_dir(str((repo or {}).get("_session_id") or "")) \
                if (repo or {}).get("_session_id") else ""
        except Exception:
            upload_dir = ""
    src_text = source_text(repo, rec)
    manual = str(((prov or {}).get("fire_eyewitness") or {}).get("source") or "") in (
        "manual", "user", "user_saved")
    role = "" if manual else statement_source_role(src_text)
    prev = [n.strip() for n in str(fields.get("_coverage_notes") or "").split(";")
            if n.strip() and not n.strip().startswith((NOTE_TAG, NOT_STATEMENT_TAG))]
    if role:
        # an incident notice / form is not testimony: nothing is quoted from it and
        # its pages stay evidence for the narrative (statement_pages names none)
        fid = {"status": NOT_A_STATEMENT, "source_role": role,
               "reason": "the source reads as an incident notice / form, not a statement"}
        rec["fidelity"] = fid
        fields["fire_statement"] = json.dumps(rec, ensure_ascii=False)
        fields["fire_eyewitness"] = ""
        prev.append("%s: %s reads as an incident notice / form (no statement title, no first-person "
                    "account) - it is not quoted as testimony and its facts remain claim evidence"
                    % (NOT_STATEMENT_TAG, rec.get("source_document") or "the source"))
        fields["_coverage_notes"] = "; ".join(prev)
        return fid
    fid = check(rec, src_text, image_source(upload_dir or "", rec))
    if fid["status"] == REQUIRES:
        fid["draft_marked"] = _marked_draft(rec, fid)
    rec["fidelity"] = fid
    fields["fire_statement"] = json.dumps(rec, ensure_ascii=False)
    if fid["status"] == REQUIRES:
        why = ", ".join("%s %s" % (k.replace("_", " "), fid.get(k)) for k in (
            "complete_source_coverage", "transcription_fidelity", "translation_fidelity"))
        prev.append("%s: the statement (%s) requires verification against its source before it "
                    "is quoted - %s" % (NOTE_TAG, rec.get("source_document") or "statement",
                                        why.replace(";", ",")))
    if prev or fields.get("_coverage_notes"):
        fields["_coverage_notes"] = "; ".join(prev)
    return fid


def statement_pages(fields: Dict[str, Any]) -> Tuple[str, set]:
    """(source document, its statement pages) of the case's statement record --
    ('', set()) when there is none. An empty page set means the whole document."""
    raw = (fields or {}).get("fire_statement")
    try:
        rec = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
    except ValueError:
        rec = {}
    rec = rec if isinstance(rec, dict) else {}
    if (rec.get("fidelity") or {}).get("status") == NOT_A_STATEMENT:
        return "", set()                  # not a statement: its pages are claim evidence
    pages = set()
    for x in (rec.get("pages") if isinstance(rec.get("pages"), list) else
              re.split(r"[,\s]+", str(rec.get("source_pages") or ""))):
        a, _, b = str(x).partition("-")
        if a.strip().isdigit():
            pages.update(range(int(a), int(b if b.strip().isdigit() else a) + 1))
    return str(rec.get("source_document") or "").strip(), pages


def verified_statement(fields: Dict[str, Any], prov: Optional[Dict[str, Any]] = None
                       ) -> List[Tuple[str, Optional[int], str]]:
    """[(source document, page, English text)] of the statement ONLY when it is
    verified testimony: the surveyor's own statement text (manual provenance on
    fire_eyewitness) or a record whose fidelity gate passed. A statement that
    requires confirmation is never testimony for another section."""
    f = fields or {}
    src = str(((prov or {}).get("fire_eyewitness") or {}).get("source") or "")
    raw = f.get("fire_statement")
    try:
        rec = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
    except ValueError:
        rec = {}
    rec = rec if isinstance(rec, dict) else {}
    doc = str(rec.get("source_document") or "statement")
    page = (rec.get("pages") or [None])[0] if isinstance(rec.get("pages"), list) else None
    if src in ("manual", "user", "user_saved") and str(f.get("fire_eyewitness") or "").strip():
        return [(doc, page, str(f["fire_eyewitness"]))]
    if (rec.get("fidelity") or {}).get("status") == VERIFIED and rec.get("translation_english"):
        return [(doc, page, str(rec["translation_english"]))]
    return []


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
    """True when the record's fidelity gate did not pass (a draft, not a quotation)."""
    if isinstance(rec, str):
        try:
            rec = json.loads(rec or "{}")
        except ValueError:
            return False
    return isinstance(rec, dict) and (rec.get("fidelity") or {}).get("status") == REQUIRES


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
    print("statement_fidelity self-check OK")
