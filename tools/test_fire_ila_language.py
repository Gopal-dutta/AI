"""tools/test_fire_ila_language.py -- the Fire ILA reads in ENGLISH, whatever the language
of the documents (offline: zero network / provider calls).

  L1  the English backstop (report_text.english_split / to_english_text): what it drops is
      returned verbatim; its text is identical to the earlier implementation (reference copy
      below) for every input, so no report family prints differently; source_script_words
  L2  the report-language check (fire_evidence.language_check) on composed reports: an
      English report names nothing; a passage in Hindi CRITICAL; a name / term / numeral
      left in Devanagari MAJOR; Hindi written in Latin letters MAJOR; text the backstop
      dropped from a printed value MAJOR (a gloss MINOR) -- surveyor-typed text and a custom
      field included; Latin identifiers, transliterated single terms and the quotation never;
      the source reading located (document + page) only on a real match; each finding's
      release id bound to its exact text
  L3  affected items from a list printed in Hindi: the extraction's English rows print, the
      source reading stays internal, figures / units / ratings / serials kept; an uncertain
      translation MAJOR, a figure the English row lost CRITICAL, one it added MAJOR (a
      number word one-ten is no addition); a cell left in Hindi CRITICAL and never marked
      [unclear]; an untranslated list is withheld AND named, never silently lost
  L4  technical terms: the component and condition the English row states are the
      extraction's own (never substituted deterministically) and read as damaged property
  L5  the eyewitness statement: a complete faithful translation prints between Quote and
      Unquote with no finding; Hindi left in the English text is a structure finding and a
      statement blocker (FINAL refused), the quotation printed as recorded, never cut; a name
      kept in Devanagari is cleared only by the explicit approval of that exact text (an edit
      withdraws it); two witnesses kept apart; bilingual; unreadable markers stay the
      unreadable gate's; an 'English' statement carrying Hindi is never auto-verified; the
      source transcription retained internally
  L6  the prompts (Fire only): item rows in English + source_text + translation_uncertain,
      names never guessed, the statement and narrative language rules; every other family's
      extraction question and narrative prompts unchanged
  L7  the real path: prepare -> GET (the Builder's release review) -> DRAFT -> FINAL refused
      (409, the same ids) -> the surveyor's corrections and records -> FINAL issued; a
      CRITICAL item is never closed by 'the text stands'; zero provider calls on GET /
      generation / render
  L8  DOCX + PDF: every Devanagari word a draft prints is named; the corrected report prints
      none; the quotation is the approved English
  L9  purity and protected values: the composed report is identical with the check stubbed
      out; claim / policy numbers, dates, parties, place and amounts unchanged
  L10 other report families: Engineering ILA through the real path is untouched and its
      prompts carry no Fire rule; property_evidence's relationships are unchanged
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

from tools import _report_quality_fixture as FX  # noqa: E402

TMP = FX.tmpdir("fire_ila_language_")
FX.offline(TMP)

from fastapi import HTTPException  # noqa: E402
from backend.api import report as R  # noqa: E402
from backend.rag import report_text as RTX  # noqa: E402
from backend.rag import fire_evidence as FE  # noqa: E402
from backend.rag import affected_items as AI  # noqa: E402
from backend.rag import repo_fill as RF  # noqa: E402
from backend.rag import statement_fidelity as SF  # noqa: E402
from backend.rag import doc_repo as DR  # noqa: E402
from backend.rag import repo_narrative as RN  # noqa: E402
from backend.rag import narrative_guard as NG  # noqa: E402
from backend.rag import source_roles as SRO  # noqa: E402
from backend.rag.evidence_reconcile import release_items  # noqa: E402

CHECKS, FAILS = 0, []
DEV = re.compile(r"[ऀ-ॿ]")


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def section(title, fn):
    print("\n" + title)
    try:
        fn()
    except Exception as e:                          # a crash is a failure, never a pass
        import traceback
        traceback.print_exc()
        ok(False, "%s crashed: %s: %s" % (title, type(e).__name__, e))


flat = FX.flat


def model(prov_over=None, drop=(), report_extra=None, **over):
    f = copy.deepcopy(FX.FIRE_FIELDS)
    for k in drop:
        f.pop(k, None)
    f.update(over)
    p = copy.deepcopy(FX.FIRE_PROV)
    p.update(prov_over or {})
    # the Fire formatting pass exactly as generation runs it (_fire_fmt: what the English
    # backstop drops is kept for the report-language check)
    return R.compose_fire_ila(dict({"raw_fields": R._fire_fmt(f), "field_provenance": p}, **(report_extra or {})))


def lang(m):
    """The report-language findings (check 13) of a composed model."""
    return [f for f in json.loads(m["values"].get(FE.FINDINGS_KEY) or "[]") if f.get("check") == 13]


def codes(fs):
    return sorted(f["code"] for f in fs)


def sec(m, key):
    return next((s for s in m["sections"] if s and s.get("key") == key), None)


def index(repo):
    """The repo's per-field index as doc_repo.build_repo writes it."""
    from backend.rag.source_roles import classify_source_roles
    texts = {}
    for d, _p, t in NG.passages_from_bundle(repo.get("_cache_bundle") or ""):
        texts[d] = texts.get(d, "") + "\n" + t
    by_field = {}
    for fn, doc in repo["documents"].items():
        doc.setdefault("source_roles", classify_source_roles(texts.get(fn, "")))
        for k, v in (doc.get("fields") or {}).items():
            by_field.setdefault(k, []).append({"value": v, "source": fn,
                                               "pages": (doc.get("field_pages") or {}).get(k, ""),
                                               "source_roles": doc["source_roles"],
                                               "fact_status": "RECORDED_IN_DOCUMENT",
                                               "doc_type": doc.get("doc_type")})
    repo["by_field"] = by_field
    repo["doc_types"] = {fn: d.get("doc_type") for fn, d in repo["documents"].items()}
    return repo


# ═══ Fixtures (synthetic; nothing names a real case, insured or insurer) ═════════════
# A handwritten damage list in Hindi, and the rows a compliant extraction returns for it:
# English cells, the row's own reading in its script, the words it could not render.
HI_LIST_DOC = "qz-hindi-damage-list.pdf"
HI_LIST_PAGE = ("क्षतिग्रस्त सामान की सूची\n"
                "1. ट्रांसफार्मर 100 केवीए, क्र. सं. QZ-7781 - 1 नग - तेल निकल गया\n"
                "2. एचटी बुशिंग - 3 नग - टूट गई\n"
                "3. टैंक - एक नग - मुड़ गया\n"
                "4. खंभा पीसीसी 9 मीटर - 2 नग - टूट गया\n"
                "5. केबल 25 मीटर - जल गई")
HI_ROWS = [
    {"item": "Transformer", "specification": "100 kVA, Sr. No. QZ-7781", "quantity": "1", "unit": "No.",
     "condition": "Oil leaked", "source_text": "ट्रांसफार्मर | 100 केवीए, क्र. सं. QZ-7781 | 1 नग | तेल निकल गया"},
    {"item": "HT bushing", "quantity": "3", "unit": "Nos", "condition": "Broken",
     "source_text": "एचटी बुशिंग | 3 नग | टूट गई"},
    {"item": "Transformer tank", "quantity": "1", "unit": "No.", "condition": "Bent",
     "source_text": "टैंक | एक, नग | मुड़ गया"},
    {"item": "Electric pole", "specification": "PCC, 9 m", "quantity": "2", "unit": "Nos", "condition": "Broken",
     "source_text": "खंभा | पीसीसी 9 मीटर | 2 नग | टूट गया", "translation_uncertain": ["पीसीसी"]},
    {"item": "Cable", "condition": "Burnt", "source_text": "केबल 25 मीटर | जल गई"},
]
# The same kind of list returned untranslated (an extraction that ignored the rule).
RAW_LIST_DOC = "qz-hindi-raw-list.pdf"
RAW_ROWS = [{"item": "मीटर बोर्ड", "condition": "जल गया"},
            {"item": "स्विच", "quantity": "4", "condition": "पिघल गए"}]


def item_repo(raw_list=False):
    docs = {HI_LIST_DOC: {"doc_type": "CLAIM_FORM", "src_hash": "sha-hi-list",
                          "fields": {"item_quantities": copy.deepcopy(HI_ROWS)},
                          "field_pages": {"item_quantities": "1"}}}
    bundle = "===== DOCUMENT: %s (TYPE: CLAIM_FORM) =====\n[p1]\n%s\n" % (HI_LIST_DOC, HI_LIST_PAGE)
    if raw_list:
        docs[RAW_LIST_DOC] = {"doc_type": "CLAIM_FORM", "src_hash": "sha-raw-list",
                              "fields": {"item_quantities": copy.deepcopy(RAW_ROWS)},
                              "field_pages": {"item_quantities": "2"}}
        bundle += "===== DOCUMENT: %s (TYPE: CLAIM_FORM) =====\n[p2]\n%s\n" % (
            RAW_LIST_DOC, "\n".join("%s - %s" % (r["item"], r["condition"]) for r in RAW_ROWS))
    return index({"documents": docs, "_cache_bundle": bundle})


# Statements: a guard's handwritten Hindi statement over two pages, and a driver's bilingual one.
GUARD_DOC = "qz-guard-bayan.pdf"
GUARD_PAGES = {
    1: "बयान\nमैं क्यूज़ेड पाल, गोदाम पर सुरक्षा गार्ड हूँ। दिनांक 04/10/2026 की रात मैं ड्यूटी पर था।",
    2: ("रात लगभग 2:30 बजे मैंने ट्रांसफार्मर से धुआँ और तेल निकलते देखा। मैंने तुरंत मालिक को फोन किया। "
        "मैंने आग नहीं देखी।\nहस्ताक्षर\nक्यूज़ेड पाल"),
}
GUARD_EN = ["I, Qzz Pal, am a security guard at the godown. On the night of 04/10/2026 I was on duty.",
            "At about 2:30 AM I saw smoke and oil coming out of the transformer. I immediately phoned the "
            "owner. I did not see any fire."]
GUARD_LEFT = ("At about 2:30 AM I saw smoke and oil coming out of the transformer. मैंने तुरंत मालिक को फोन "
              "किया। I did not see any fire.")
GUARD_NAME_KEPT = "I, क्यूज़ेड पाल, am a security guard at the godown. On the night of 04/10/2026 I was on duty."
DRIVER_DOC = "qz-driver-bayan.pdf"
DRIVER_SRC = ("मेरा नाम क्यूज़ेड राम है, मैं ड्राइवर हूँ। On 04/10/2026 I parked the truck near the transformer at "
              "9 PM. मैं रात 10 बजे घर चला गया।")
DRIVER_EN = ("My name is Qzz Ram, I am a driver. On 04/10/2026 I parked the truck near the transformer at 9 PM. "
             "I went home at 10 PM.")


def _seg(page, kind, original, english=""):
    return {"page": page, "kind": kind, "original": original, "english": english, "unclear": []}


def guard_segments(mode="clean"):
    p1_body = GUARD_PAGES[1].split("\n", 1)[1]
    p2_body = GUARD_PAGES[2].split("\nहस्ताक्षर")[0]
    e1 = GUARD_NAME_KEPT if mode == "name_kept" else GUARD_EN[0]
    e2 = GUARD_LEFT if mode == "hindi_left" else GUARD_EN[1]
    return {1: [_seg(1, "heading", "बयान"), _seg(1, "body", p1_body, e1)],
            2: [_seg(2, "body", p2_body, e2), _seg(2, "signature", "हस्ताक्षर\nक्यूज़ेड पाल")]}


GUARD_META = {"maker_name": "Qzz Pal", "maker_role": "Security Guard", "statement_date": "",
              "source_language": "Hindi"}
DRIVER_META = {"maker_name": "Qzz Ram", "maker_role": "Driver", "statement_date": "",
               "source_language": "Hindi and English"}

# Circumstances a model wrote with three language defects: a Hindi sentence (no identifier:
# the backstop drops it), a Hindi sentence carrying an identifier (printed), a Devanagari term.
CIRC_HI = ("On 04-10-2026 at about 2:30 AM the security guard noticed smoke and oil coming out of the "
           "transformer and informed the owner, as recorded in the claim documents.\n\n"
           "गार्ड ने फायर ब्रिगेड को सूचना नहीं दी।\n\n"
           "ट्रांसफार्मर QZ-7781 का तेल पूरी तरह निकल गया था।\n\n"
           "The ट्रांसफार्मर was attended by the electricity department.")
CIRC_EN = ("On 04-10-2026 at about 2:30 AM the security guard noticed smoke and oil coming out of the "
           "transformer and informed the owner, as recorded in the claim documents.")


class Router(FX.ScriptRouter):
    """The report-quality router, plus the full-statement request answered page by page from
    the fixtures above, and the circumstances given here. Records every prompt in full."""

    def __init__(self, guard_mode="clean", circumstances=CIRC_HI):
        super().__init__()
        self.guard_mode, self.circ, self.prompts = guard_mode, circumstances, []

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        p = str(prompt or "")
        self.prompts.append(p)
        if "Split the text into SEGMENTS" in p:
            self.calls.append({"task": task, "max_tokens": max_tokens, "head": p[:120], "stmt": True})
            doc = re.search(r"(?m)^DOCUMENT: (.+)$", p).group(1).strip()
            pages = [int(x) for x in re.findall(r"(?m)^\[PAGE (\d+)\]$", p)]
            if doc == GUARD_DOC:
                segs, meta = guard_segments(self.guard_mode), dict(GUARD_META)
                if self.guard_mode == "name_kept":
                    meta["maker_name"] = ""
                out = [g for pg in pages for g in segs.get(pg, [])]
            else:
                out, meta = [_seg(1, "body", DRIVER_SRC, DRIVER_EN)], DRIVER_META
            return json.dumps({"found": True, "statements": [dict(meta, segments=out)],
                               "pages_without_statement_text": []}, ensure_ascii=False)
        if "TRANSCRIBE the written STATEMENT" in p:
            self.calls.append({"task": task, "max_tokens": max_tokens, "head": p[:120], "stmt": True})
            return json.dumps({"found": False})
        if "CIRCUMSTANCES OF LOSS" in p and "Write the" in p:
            self.calls.append({"task": task, "max_tokens": max_tokens, "head": p[:120]})
            return self.circ
        return super().cached_complete(prompt, cache_context, task, max_tokens, system)


def hindi_case(guard_mode="clean", circumstances=CIRC_HI, statements=(GUARD_DOC, DRIVER_DOC), raw_list=False):
    """The report-quality Fire case with the Hindi damage list as its printed list and the
    Hindi statements as its statement documents (their pages as the stored OCR text)."""
    c = FX.fire_case()
    repo = c["repo"]
    repo["documents"].pop(FX.FIRE_STMT_FILE, None)
    head = "===== DOCUMENT: %s (TYPE: STATEMENT) =====\n[p1]\n%s" % (FX.FIRE_STMT_FILE, FX.STATEMENT_EN)
    bundle = repo["_cache_bundle"].replace(head, "").rstrip("\n") + "\n"
    items = item_repo(raw_list)
    repo["documents"].update(items["documents"])
    bundle += items["_cache_bundle"]
    for d in statements:
        pages = GUARD_PAGES if d == GUARD_DOC else {1: DRIVER_SRC}
        bundle += "===== DOCUMENT: %s (TYPE: STATEMENT) =====\n%s\n" % (
            d, "\n".join("[p%d]\n%s" % (pg, t) for pg, t in sorted(pages.items())))
        repo["documents"][d] = {"doc_type": "STATEMENT", "src_hash": "sha-" + d,
                                "fields": {"statement_by": "Security Guard" if d == GUARD_DOC else "Driver"}}
    repo["_cache_bundle"] = bundle
    index(repo)
    c["fields"].pop("fire_eyewitness", None)
    c["fields"].pop("affected_items_specification", None)
    c["fields"][RF.AFFECTED_ITEMS_STRUCTURED_KEY] = HI_LIST_DOC
    c["router"] = Router(guard_mode, circumstances)
    return c


SIDS = iter("zqx_fire_lang_%02d" % i for i in range(1, 99))


def run_case(case):
    H = FX.Harness(case, next(SIDS))
    H.prepare_narrative()
    return H


def finalize_error(H, payload, **extra):
    try:
        H.generate(payload, finalize=True, **extra)
        return {}
    except HTTPException as e:
        return e.detail if isinstance(e.detail, dict) else {"code": str(e.detail)}


def record(item, basis, note="compared with the source document", who="QA Reviewer"):
    return {"conflict_id": item["id"], "readings": item.get("note", ""), "confirmed_value": "",
            "basis": basis, "basis_note": note, "confirmed_by": who, "confirmed_at": "2026-10-22T10:00:00"}


def approval_for(fields, idx=0, text=None, accept=True):
    rec = SF.container(fields.get(SF.STATEMENT_KEY))["statements"][idx]
    return SF.make_approval(rec, fields.get(SF.text_key(idx)) if text is None else text,
                            "QA Reviewer", "2026-10-22T10:00:00", accept_marked_unreadable=accept)


def stmt_idx(fields, doc):
    return next(i for i, r in enumerate(SF.container(fields.get(SF.STATEMENT_KEY))["statements"])
                if r.get("source_document") == doc)


def quotes(text):
    t = flat(text)
    return [m.group(1).strip() for m in re.finditer(r"(?:^| )Quote (.*?) Unquote(?: |$)", t)]


# ═══ L1 the English backstop ══════════════════════════════════════════════════════════
def _old_to_english_text(s, threshold=0.34):
    """The backstop exactly as it was before english_split (the reference)."""
    if not s or not isinstance(s, str):
        return s
    s = unicodedata.normalize("NFC", RTX._BAD_CHARS_RE.sub("", s))
    if not RTX._NON_LATIN_RE.search(s):
        return s
    s = RTX._SCRIPT_GLOSS_RE.sub("", s)
    kept = []
    for line in s.split("\n"):
        if not RTX._NON_LATIN_RE.search(line):
            kept.append(line)
            continue
        parts = re.split(r"(?<=[.!?;])\s+|(?<=।)\s*", line)
        keep = [p for p in parts if not RTX._NON_LATIN_RE.search(p) or RTX._IDENTIFIER_RE.search(p)
                or RTX._script_ratio(p) < threshold]
        joined = " ".join(x for x in (p.strip() for p in keep) if x)
        if joined:
            kept.append(joined)
    return re.sub(r"[ \t]{2,}", " ", "\n".join(kept)).strip()


CORPUS = [None, "", 0, 1234, "Plain English. Two sentences.", "Copper bus-bar plates (तांबे की प्लेट)",
          "The godown shutter was cut open. गोदाम का शटर काटा गया। Cable stolen.",
          "Panel damaged.\nপ্যানেল ক্ষতিগ্রস্ত\nCable stolen.", "QZ-7781 ट्रांसफार्मर", "ट्रांसफार्मर",
          "The ट्रांसफार्मर tank was bent.", "गार्ड ने धुआँ देखा। The guard called the owner.",
          "• ट्रांसफार्मर — 1 नग (तेल निकल गया)\n• Bushing — 3 Nos. (Broken)", "राम कुमार", "२५ नग",
          "Claim SYN-CLM-0001 / Policy SYN/BLUS/2026/1111", "mail qz@example.com पर भेजा",
          "தமிழ் உரை மட்டும்", "తెలుగు వచనం", "Mixed: gaya tha aur nahi hua", "Rs. 9,74,135/- का नुकसान",
          "Line one\n\nगार्ड ने देखा।\n\nLine three", "A (ಕನ್ನಡ) gloss", "�bad\x07chars", "।", "x।y"]


def l1():
    same = [s for s in CORPUS if RTX.to_english_text(s) == _old_to_english_text(s)]
    ok(len(same) == len(CORPUS), "L1 to_english_text is identical to the earlier backstop on all %d inputs "
       "(every report family prints exactly as before)" % len(CORPUS))
    for s in CORPUS:
        if isinstance(s, str) and s:
            kept, removed = RTX.english_split(s)
            if kept != RTX.to_english_text(s):
                ok(False, "L1 english_split text == to_english_text: %r" % s)
    kept, removed = RTX.english_split("The godown shutter was cut open. गोदाम का शटर काटा गया। Cable stolen.")
    ok(kept == "The godown shutter was cut open. Cable stolen." and removed == [
        {"text": "गोदाम का शटर काटा गया।", "gloss": False}], "L1 a dropped Hindi sentence is returned verbatim")
    kept, removed = RTX.english_split("Copper bus-bar plates (तांबे की प्लेट)")
    ok(kept == "Copper bus-bar plates" and removed == [{"text": "(तांबे की प्लेट)", "gloss": True}],
       "L1 a dropped gloss is returned as a gloss")
    ok(RTX.english_split("Plain English.") == ("Plain English.", []), "L1 English: nothing removed")
    ok(RTX.source_script_words("The ट्रांसफार्मर, २५ नग। QZ-1") == ["ट्रांसफार्मर", "२५", "नग"],
       "L1 source_script_words: words and numerals, punctuation trimmed: %s"
       % RTX.source_script_words("The ट्रांसफार्मर, २५ नग। QZ-1"))
    ok(RTX.source_script_words("Clean English । text") == [] and RTX.source_script_words(None) == [],
       "L1 a danda alone is punctuation, not a word")


# ═══ L2 the report-language check on composed reports ══════════════════════════════════
def l2():
    m0 = model()
    ok(lang(m0) == [], "L2 an English report names nothing (identifiers in Latin letters included)")
    hi_sent, hi_id = "गार्ड ने फायर ब्रिगेड को सूचना नहीं दी।", "ट्रांसफार्मर QZ-7781 का तेल पूरी तरह निकल गया था।"
    m = model(fire_circumstances=CIRC_HI)
    circ = " ".join(sec(m, "circumstances")["paras"])
    fs = lang(m)
    by = {f["code"]: [x for x in fs if x["code"] == f["code"]] for f in fs}
    ok(hi_sent not in circ and hi_id in circ, "L2 the backstop drops the Hindi sentence, keeps the one with an "
                                              "identifier (unchanged behaviour)")
    om = [f for f in by.get("UNTRANSLATED_TEXT_OMITTED", []) if f["text"] == hi_sent]
    ok(len(om) == 1 and om[0]["severity"] == "major" and om[0]["section"] == "circumstances"
       and "CIRCUMSTANCES OF LOSS" in om[0]["detail"],
       "L2 the dropped sentence is NAMED (never silently lost): MAJOR, section + field")
    pr = [f for f in by.get("UNTRANSLATED_TEXT", []) if f["text"] == hi_id]
    ok(len(pr) == 1 and pr[0]["severity"] == "critical", "L2 a printed Hindi passage is CRITICAL")
    tm = [f for f in by.get("SOURCE_SCRIPT_TERM", []) if "ट्रांसफार्मर" in f["detail"] and f["section"] == "circumstances"]
    ok(len(tm) == 1 and tm[0]["severity"] == "major", "L2 a Devanagari term inside English is MAJOR")
    ok(all(f.get("scope") and f.get("action") and f.get("category") for f in fs),
       "L2 every finding carries its scope, category and action")
    # a name / numerals in Devanagari; Hindi in Latin letters; transliterated single terms
    mp = model(fire_pp_cause="The loss occurred at ग्राम क्यूज़ेडपुर near the substation.")
    ok([(f["code"], f["section"], f["severity"]) for f in lang(mp)] == [("SOURCE_SCRIPT_TERM", "cause", "major")]
       and "ग्राम क्यूज़ेडपुर" in lang(mp)[0]["detail"],
       "L2 a place name left in Devanagari is named for its established English spelling")
    m2 = model(fire_nature_extent="The stock of राम ट्रेडर्स was damaged. २५ cartons were wet.",
               fire_pp_cause="Transformer ka tel nikal gaya aur bushing toot gayi thi.",
               fire_circumstances="The kirana goods in the godown, atta and dal, were affected.")
    f2 = lang(m2)
    ok(sorted((f["code"], f["section"]) for f in f2) == [("SOURCE_SCRIPT_TERM", "nature"),
                                                         ("SOURCE_SCRIPT_TERM", "nature"),
                                                         ("TRANSLITERATED_TEXT", "cause")],
       "L2 a name, numerals (MAJOR each), a Hindi sentence in Latin letters (MAJOR); 'kirana', 'godown', "
       "'atta', 'dal' are no finding: %s" % [(f["code"], f["section"]) for f in f2])
    # a gloss; an excess clause; a surveyor-typed section; a custom field; a printed SI label
    m3 = model(fire_nature_extent="Copper plates (तांबे की प्लेटें) were burnt.",
               fire_excess_rows=json.dumps([{"claim_type": "Fire", "text": "5% of claim amount. यह शर्त सभी "
                                                                         "दावों पर लागू होगी।"}], ensure_ascii=False),
               fire_status="Documents awaited. सभी बिल जमा किए जाने हैं।",
               prov_over={"fire_status": {"source": "manual"}},
               report_extra={"custom_fields": {"5. FINAL DETAILS": [
                   {"key": "qz", "label": "Remarks", "value": "Reviewed. आगे की जांच बाकी है।"}]}})
    f3 = {(f["code"], f["section"]) for f in lang(m3)}
    ok(("SOURCE_GLOSS_OMITTED", "nature") in f3 and next(f for f in lang(m3) if f["code"] == "SOURCE_GLOSS_OMITTED")
       ["severity"] == "minor", "L2 a dropped gloss is MINOR (the English beside it carries it)")
    ok(("UNTRANSLATED_TEXT_OMITTED", "policy particulars") in f3, "L2 a mixed-language policy condition: its "
                                                                  "Hindi sentence is named, never lost silently")
    ok(("UNTRANSLATED_TEXT_OMITTED", "status") in f3, "L2 the surveyor's own typed text is never dropped silently")
    ok(("UNTRANSLATED_TEXT_OMITTED", "custom") in f3, "L2 Hindi in an unexpected field (a custom field) is named")
    status_txt = " ".join(sec(m3, "status")["paras"])
    ok("Documents awaited." in status_txt and not DEV.search(status_txt),
       "L2 the typed text is printed as the backstop prints it -- nothing translated or replaced")
    # release ids: bound to the exact text (finding_id reads Latin letters only)
    m4 = model(fire_circumstances="गार्ड ने धुआँ देखा। मालिक को सूचना दी गई।")
    ids = [i["id"] for i in release_items({}, lang(m4))]
    ok(len(ids) == 2 and len(set(ids)) == 2, "L2 two different Hindi sentences are two release items")
    ok(ids == [i["id"] for i in release_items({}, lang(model(fire_circumstances="गार्ड ने धुआँ देखा। मालिक को "
                                                                               "सूचना दी गई।")))],
       "L2 the ids are stable across compositions")
    ids2 = [i["id"] for i in release_items({}, lang(model(fire_circumstances="गार्ड ने आग देखी। मालिक को "
                                                                            "सूचना दी गई।")))]
    ok(ids2[1:] == ids[1:] and ids2[0] != ids[0], "L2 a changed word is a new item; the other keeps its id")
    # the source reading: located only on a real match (three words in a row / a whole short run)
    stmt = {"contract": SF.CONTRACT, "found": True, "statements": [{
        "statement_id": "s1", "source_document": GUARD_DOC, "pages": [1, 2], "source_pages": "1-2",
        "speaker_role": "Security Guard", "source_language": "Hindi",
        "segments": [_seg(2, "body", "मैंने तुरंत मालिक को फोन किया।", "I phoned the owner.")],
        "transcription_original": "मैंने तुरंत मालिक को फोन किया।", "translation_english": "I phoned the owner.",
        "completeness": "COMPLETE"}]}
    m5 = model(**{SF.STATEMENT_KEY: json.dumps(stmt, ensure_ascii=False), "fire_eyewitness": "I phoned the owner.",
                  "fire_circumstances": "मैंने तुरंत मालिक को फोन किया। गार्ड ने मालिक को सूचना दी।"})
    ev = {f["text"]: f["evidence"] for f in lang(m5)}
    ok(ev.get("मैंने तुरंत मालिक को फोन किया।") == [{"document": GUARD_DOC, "label": "source reading", "page": 2}],
       "L2 a passage copied from a source is located (document + page): %s" % ev.get("मैंने तुरंत मालिक को फोन किया।"))
    ok((ev.get("गार्ड ने मालिक को सूचना दी।") or [{}])[0].get("document") == "",
       "L2 two common words shared with a source locate nothing (no false attribution)")
    # the quotation is the statement review's: no language item for it
    stmt2 = copy.deepcopy(stmt)
    stmt2["statements"][0]["translation_english"] = "I, राम कुमार, phoned the owner."
    m6 = model(**{SF.STATEMENT_KEY: json.dumps(stmt2, ensure_ascii=False),
                  "fire_eyewitness": "I, राम कुमार, phoned the owner."})
    ok(not [f for f in lang(m6) if f["section"] == "statement"] and "राम कुमार" in " ".join(
        sec(m6, "eyewitness")["blocks"][0]["quote"]),
       "L2 the quotation is never a language finding (the statement review owns it) and prints as recorded")


# ═══ L3 / L4 affected items from a list printed in Hindi ════════════════════════════
def l3_l4():
    repo = item_repo()
    fields = {RF.AFFECTED_ITEMS_STRUCTURED_KEY: HI_LIST_DOC}
    src = RF._fire_source_item_rows(repo, fields, {})
    ok([r["item"] for r in src] == ["Transformer", "HT bushing", "Transformer tank", "Electric pole", "Cable"],
       "L3 every English row of the Hindi list is the printed list (read as damaged property)")
    ok(all(r.get("source_text") and "|" in r.get("source_english", "") for r in src)
       and src[3].get("translation_uncertain") == ["पीसीसी"],
       "L3 each row keeps its source reading and its English before reconciliation (internal)")
    m = model(**{RF.FIRE_ITEM_SOURCE_KEY: json.dumps(src, ensure_ascii=False)})
    tbl = next(r for r in sec(m, "claim_details")["rows"] if r["label"] == "AFFECTED ITEMS")["items_table"]
    cells = [b["cells"] for b in tbl["body"] if "cells" in b]
    ok(not DEV.search(json.dumps(m["sections"], ensure_ascii=False)),
       "L3 the report prints no Devanagari: the source reading never reaches a printed cell")
    hdr = tbl["headers"]
    spec, qty, cond = (hdr.index("Specification / Particulars"), hdr.index("Quantity / Extent"),
                       hdr.index(AI.RECORDED_CONDITION_HEADER))
    ok(cells[0][spec] == "100 kVA, Sr. No. QZ-7781" and cells[1][qty] == "3 Nos." and cells[3][spec] == "PCC, 9 m",
       "L3 figures, units, ratings and serial numbers exactly as the source prints them: %s"
       % [c[spec] for c in cells])
    # L4 the spec's own examples: the component and condition are the extraction's own
    pairs = [(c[1], c[cond]) for c in cells]
    ok(pairs[:4] == [("Transformer", "Oil leaked"), ("HT bushing", "Broken"), ("Transformer tank", "Bent"),
                     ("Electric pole", "Broken")],
       "L4 'transformer oil leaked', 'bushing broken', 'tank bent', 'pole broken' print as extracted: %s" % pairs)
    ok(all(SRO.property_evidence(r, repo["documents"][HI_LIST_DOC])["relationship"] == "DAMAGED_PROPERTY"
           for r in HI_ROWS), "L4 the English conditions read as damaged property")
    fs = lang(m)
    got = sorted((f["code"], f["severity"], re.search(r"row (\d+)", f["detail"]).group(1)) for f in fs)
    ok(got == [("TRANSLATION_FIGURE_MISSING", "critical", "5"), ("TRANSLATION_UNCERTAIN", "major", "4")],
       "L3 row 4 uncertain (MAJOR), row 5 lost '25' (CRITICAL); 'एक' -> 1 adds nothing: %s" % got)
    miss = next(f for f in fs if f["code"] == "TRANSLATION_FIGURE_MISSING")
    ok("25" in miss["detail"] and any("केबल 25 मीटर" in v for v in miss["values"])
       and miss["evidence"] == [{"document": HI_LIST_DOC, "label": "affected-items source list", "page": "1"}],
       "L3 the finding shows the source reading and its document / page")
    iss = json.loads(m["values"]["_affected_items_issues"])
    ok([i["code"] for i in iss] == ["TRANSLATION_UNCERTAIN"], "L3 the Builder's table issues name the uncertain "
                                                              "translation: %s" % [i["code"] for i in iss])
    # a figure the English adds
    add_rows = [dict(src[1], quantity="30", source_english="HT bushing | 30 | Nos | Broken")]
    fa = lang(model(**{RF.FIRE_ITEM_SOURCE_KEY: json.dumps(add_rows, ensure_ascii=False)}))
    ok(codes(fa) == ["TRANSLATION_FIGURE_ADDED", "TRANSLATION_FIGURE_MISSING"]
       and next(f for f in fa if f["code"] == "TRANSLATION_FIGURE_ADDED")["severity"] == "major",
       "L3 a figure the English row adds is MAJOR (30 for 3): %s" % codes(fa))
    # a row left in Hindi: CRITICAL, never marked [unclear]
    hi_row = [{"row_id": HI_LIST_DOC + "#1", "source_document": HI_LIST_DOC, "source_page": "1",
               "item": "ट्रांसफार्मर", "specification": "100 केवीए", "quantity": "1", "unit": "नग",
               "condition": "तेल निकल गया", "condition_basis": "as_recorded"}]
    mh = model(**{RF.FIRE_ITEM_SOURCE_KEY: json.dumps(hi_row, ensure_ascii=False)})
    fh = lang(mh)
    ok([(f["code"], f["severity"]) for f in fh if f["section"] == "affected items"] == [("UNTRANSLATED_TEXT", "critical")],
       "L3 a row left in Hindi is ONE critical finding naming every cell")
    cells_h = [b["cells"] for b in next(r for r in sec(mh, "claim_details")["rows"]
                                        if r["label"] == "AFFECTED ITEMS")["items_table"]["body"] if "cells" in b]
    ok(all(AI.UNCLEAR not in c for c in cells_h[0]), "L3 an untranslated cell is never marked [unclear]: %s" % cells_h)
    ok("NOT_IN_ENGLISH" in [i["code"] for i in json.loads(mh["values"]["_affected_items_issues"])],
       "L3 ... and the Builder's table issues say so")
    # a list returned untranslated: withheld (fail closed) and NAMED, never silently lost
    repo2 = item_repo(raw_list=True)
    rel = SRO.property_evidence(RAW_ROWS[0], repo2["documents"][RAW_LIST_DOC])
    ok(rel["relationship"] == "REFERENCE_ONLY" and rel["reason"].startswith("CONDITION_UNTRANSLATED"),
       "L3 an untranslated row is not read as damage, and the reason says why: %s" % rel["reason"])
    un = RF.untranslated_item_rows(repo2)
    ok(un == [{"document": RAW_LIST_DOC, "count": 2, "page": "2", "rows": [
        "मीटर बोर्ड (जल गया)", "स्विच — 4 (पिघल गए)"]}], "L3 the withheld rows per document: %s" % un)
    repo3 = copy.deepcopy(repo2)
    repo3["documents"][RAW_LIST_DOC]["fields"]["item_quantities"].append({"item": "पंखा", "condition": "intact"})
    ok(RF.untranslated_item_rows(repo3)[0]["count"] == 2,
       "L3 a row withheld for a reason that could be read (recorded intact) is not an untranslated row")
    f_rd = dict(fields)
    RF.fire_read_evidence(repo2, f_rd, {})
    mw = model(**{k: v for k, v in f_rd.items() if k in (RF.FIRE_ITEM_SOURCE_KEY, RF.UNTRANSLATED_ROWS_KEY)})
    w = [f for f in lang(mw) if f["code"] == "UNTRANSLATED_ROWS_WITHHELD"]
    ok(len(w) == 1 and w[0]["severity"] == "major" and w[0]["evidence"][0]["document"] == RAW_LIST_DOC
       and "2 item row(s)" in w[0]["detail"], "L3 the read-time evidence names the untranslated list for review")


# ═══ L5 the eyewitness statement ════════════════════════════════════════════════════
def l5():
    # a complete faithful translation
    H = run_case(hindi_case("clean"))
    h = H.handed()
    gi = stmt_idx(h, GUARD_DOC)
    rec = SF.container(h[SF.STATEMENT_KEY])["statements"][gi]
    ok(flat(rec["translation_english"]) == flat("\n\n".join(GUARD_EN)), "L5 the record's English is the complete "
                                                                          "faithful translation")
    ok(DEV.search(rec["transcription_original"]) and all(DEV.search(g["original"]) for g in rec["segments"]),
       "L5 the source Hindi transcription is retained in the record for comparison")
    ok(not [s for s in (rec.get("fidelity") or {}).get("structure") or [] if s["code"] == "UNTRANSLATED_IN_ENGLISH"],
       "L5 no structure finding for a translation that is English throughout")
    views = {v["record"]["source_document"]: v for v in SF.statement_views(h)}
    ok(not [b for b in views[GUARD_DOC]["blockers"] if b[0] == "STATEMENT_UNTRANSLATED_TEXT"]
       and not [b for b in views[DRIVER_DOC]["blockers"] if b[0] == "STATEMENT_UNTRANSLATED_TEXT"],
       "L5 no untranslated-text blocker (the guard's or the bilingual driver's)")
    rep = H.generate(dict(h))
    blocks = next(s for s in rep["fire_ila"]["sections"] if s.get("key") == "eyewitness")["blocks"]
    ok(len(blocks) == 2, "L5 two witnesses, two blocks, never merged")
    ok(sorted(flat(" ".join(b["quote"])) for b in blocks) == sorted([flat(" ".join(GUARD_EN)), flat(DRIVER_EN)]),
       "L5 each maker's complete English statement is quoted")
    ok(not [f for f in lang(rep["fire_ila"]) if f["section"] == "statement"],
       "L5 the introductions are English (makers named as the statements record them)")
    d, p = H.render(rep)
    for name, t in (("DOCX", FX.docx_text(d)), ("PDF", FX.pdf_text(p))):
        quoted = quotes(FX.pdf_body_text(p) if name == "PDF" else t)
        ok(len(quoted) == 1 and all(body in quoted[0] for body in (flat(" ".join(GUARD_EN)), flat(DRIVER_EN))),
           "L5 %s: one quotation preserves the complete approved English of each maker" % name)
        ok(quoted == [flat(" ".join(b["label"] + " " + " ".join(b["quote"]) for b in blocks))],
           "L5 %s: quotation equals the labelled bodies exactly, in record order" % name)
        ok(all(flat(b["label"]) in quoted[0] for b in blocks),
           "L5 %s: each maker identified separately inside the quotation" % name)
    # Hindi left in the English text: a structure finding + a statement blocker; printed as recorded
    H2 = run_case(hindi_case("hindi_left"))
    h2 = H2.handed()
    rec2 = SF.container(h2[SF.STATEMENT_KEY])["statements"][stmt_idx(h2, GUARD_DOC)]
    st2 = [s for s in rec2["fidelity"].get("structure") or [] if s["code"] == "UNTRANSLATED_IN_ENGLISH"]
    ok(len(st2) == 1 and "(page 2)" in st2[0]["detail"] and "मैंने तुरंत मालिक" in st2[0]["detail"],
       "L5 the automated check names the untranslated words and their page: %s" % st2)
    v2 = next(v for v in SF.statement_views(h2) if v["record"]["source_document"] == GUARD_DOC)
    ok(any(b[0] == "STATEMENT_UNTRANSLATED_TEXT" and "मैंने तुरंत मालिक" in b[1] for b in v2["blockers"]),
       "L5 a statement blocker shows the untranslated text")
    rep2 = H2.generate(dict(h2))
    q2 = " ".join(next(b for b in next(s for s in rep2["fire_ila"]["sections"] if s.get("key") == "eyewitness")
                       ["blocks"] if GUARD_DOC in str(b.get("statement_id")) or True)["quote"])
    ok("मैंने तुरंत मालिक को फोन किया।" in json.dumps(rep2["fire_ila"]["sections"], ensure_ascii=False),
       "L5 the quotation prints as recorded -- never silently cut")
    err = finalize_error(H2, dict(h2))
    ok(err.get("code") == "STATEMENT_REVIEW_REQUIRED" and any(
        b["code"] == "STATEMENT_UNTRANSLATED_TEXT" for b in err.get("statement_blockers") or []),
       "L5 FINAL is refused while the statement carries untranslated text: %s" % err.get("code"))
    # a name kept in Devanagari: cleared only by the explicit approval of that exact text
    H3 = run_case(hindi_case("name_kept", statements=(GUARD_DOC,)))
    h3 = H3.handed()
    v3 = SF.statement_views(h3)[0]
    ok(any(b[0] == "STATEMENT_UNTRANSLATED_TEXT" and "क्यूज़ेड पाल" in b[1] for b in v3["blockers"]),
       "L5 a name kept in Devanagari (never a guessed spelling) is named for the reviewer")
    appr = dict(h3, **{SF.APPROVAL_KEY: json.dumps([approval_for(h3)])})
    v3a = SF.statement_views(appr)[0]
    ok(v3a["verification"] == SF.HUMAN_APPROVED and not v3a["blockers"],
       "L5 the explicit approval of that exact text clears it (an approved source quotation)")
    edited = dict(appr, fire_eyewitness=appr["fire_eyewitness"].replace("godown", "warehouse"))
    v3e = SF.statement_views(edited, {"fire_eyewitness": {"source": "manual"}})[0]
    ok(v3e["verification"] == SF.PENDING_REVIEW and any(b[0] == "STATEMENT_UNTRANSLATED_TEXT" for b in v3e["blockers"]),
       "L5 an edit after the approval withdraws it -- the name is named again")
    fixed = appr["fire_eyewitness"].replace("क्यूज़ेड पाल", "Qzz Pal")
    v3f = SF.statement_views(dict(h3, fire_eyewitness=fixed), {"fire_eyewitness": {"source": "manual"}})[0]
    ok(not [b for b in v3f["blockers"] if b[0] == "STATEMENT_UNTRANSLATED_TEXT"],
       "L5 the reviewer's established spelling clears the untranslated-text blocker (approval still required)")
    # unreadable markers stay the unreadable gate's
    ok(SF.untranslated_words("I saw [unclear] near the [illegible] gate. [source page 2 not transcribed]") == [],
       "L5 an unreadable / hole marker is never an untranslated word")
    # an 'English' statement carrying Hindi is never auto-verified
    src = "I am the guard. मैंने धुआँ देखा। I called the owner."
    rec_en = {"source_language": "English", "transcription_original": src, "translation_english": src}
    fid = SF.check(rec_en, src, from_image=False)
    ok(fid["status"] == SF.REQUIRES and [s["code"] for s in fid["structure"]] == ["UNTRANSLATED_IN_ENGLISH"],
       "L5 a statement labelled English but carrying Hindi needs review (never AUTO_VERIFIED)")
    rec_ok = {"source_language": "English", "transcription_original": "I am the guard.",
              "translation_english": "I am the guard."}
    ok(SF.check(rec_ok, "I am the guard.", from_image=False)["status"] == SF.VERIFIED,
       "L5 a genuine English statement from digital text still verifies word for word")


# ═══ L6 the prompts ═══════════════════════════════════════════════════════════════
_TAIL = ("Extract EVERY field from the REQUIRED FIELD VOCABULARY given in the cached context that actually "
         "appears anywhere in the text below. Return ONLY fields for which the value is explicitly supported by "
         "THIS document. OMIT fields that are missing; do NOT emit nulls. Never invent, infer, or borrow a value "
         "from another document. Read the WHOLE text, including tables and sections far down the page (survey "
         "particulars, security details, project capacity, held-at, etc. are often deep in the text).\n\n"
         "Return ONLY one valid JSON object containing the found fields.")


def l6():
    q = DR._build_doc_question("CLAIM_FORM", "qz.pdf", fire=True)
    ok(all(x in q for x in ('"source_text"', '"translation_uncertain"', "never another component",
                            "exactly as printed", "never guessed", "FILE NAME IS NEVER EVIDENCE")),
       "L6 Fire extraction: rows in English + source_text + translation_uncertain, names never guessed")
    ok(DR._build_doc_question("JIR", "x.pdf") == "This document was auto-classified as: JIR (file: x.pdf), "
       "but do NOT let that limit you.\n\n" + _TAIL, "L6 every other family's extraction question is byte-identical")
    sp = RN._p_fire_statement_pages(GUARD_DOC, [(1, GUARD_PAGES[1])])
    ok("every other word in English" in sp and "never a guessed spelling" in sp,
       "L6 the statement request: English throughout, a name never guessed")
    ok("never guessed" in RN._p_fire_eyewitness("", "Fire"), "L6 the single-record statement request too")
    ok("LANGUAGE: every word in plain English" in RN._FIRE_EVIDENCE_RULE
       and all("LANGUAGE: every word in plain English" in fn("", "Fire") for fn in (
           RN._p_fire_circumstances, RN._p_fire_nature, RN._p_fire_observations, RN._p_fire_pp_cause)),
       "L6 every Fire prose request carries the language rule")
    ok("plain English" in RN._SYSTEM if hasattr(RN, "_SYSTEM") else True, "L6 (the shared English rule stays)")


# ═══ L7 / L8 the real path, DOCX + PDF ══════════════════════════════════════════════
def l7_l8():
    case = hindi_case("name_kept")
    H = run_case(case)
    n0 = len(case["router"].calls)
    a = H.args()
    pf = H.R.get_prefetch_status(H.sid, **a)["prefetch"]
    h = pf["fields"]
    view = {i["id"]: i for i in pf.get("review_items") or [] if i.get("code") in FE._RULES and
            str(i.get("code")).startswith(("UNTRANSLATED", "SOURCE_", "TRANSLAT"))}
    ok({i["code"] for i in view.values()} >= {"UNTRANSLATED_TEXT", "UNTRANSLATED_TEXT_OMITTED", "SOURCE_SCRIPT_TERM",
                                              "TRANSLATION_UNCERTAIN", "TRANSLATION_FIGURE_MISSING"},
       "L7 the Builder's release review shows the language items: %s" % sorted({i["code"] for i in view.values()}))
    ok(all(i.get("status") == "open" and i.get("text") and i.get("action") for i in view.values()
           if i["severity"] in ("critical", "major")), "L7 each one open, with its text and the action to take")
    ok(any("NARRATIVE_CONSISTENCY: UNTRANSLATED" in n for n in str(h.get("_coverage_notes") or "").split(";")),
       "L7 ... and named in the reconciliation panel")
    # DRAFT: printed, labelled pending in the release record, never silently cleaned
    rep = H.generate(dict(h))
    rel = rep.get("release") or {}
    sup = rep["raw_fields"].get(NG.SUPPORT_KEY)
    try:
        sup_ok = bool(sup) and isinstance(json.loads(sup), dict) and DEV.search(sup)
    except ValueError:
        sup_ok = False
    ok(sup_ok, "L7 the guard's support record survives generation in a Hindi case (the consistency "
               "check's attribution input)")
    gen = {i["id"]: i for i in rel.get("review_items") or []}
    ok(set(view) <= set(gen), "L7 the ids the Builder shows are the ids generation names")
    d, p = H.render(rep)
    dt = FX.docx_text(d)
    words = set(RTX.source_script_words(dt))
    named = " ".join(json.dumps(i, ensure_ascii=False) for i in gen.values()) + " " + json.dumps(
        rel.get("statement_blockers") or [], ensure_ascii=False)
    unnamed = sorted(w for w in words if w not in named)
    ok(words and not unnamed, "L8 every Devanagari word the draft DOCX prints is named by a finding or the "
                              "statement review (%d words, unnamed: %s)" % (len(words), unnamed))
    # the record is the server's: carried forward after a generation saved the stripped
    # sections, never handed to the client, never replaced by a posted copy
    om_ids = {i["id"] for i in gen.values() if i["code"] == "UNTRANSLATED_TEXT_OMITTED"}
    pf2 = H.R.get_prefetch_status(H.sid, **a)["prefetch"]
    ok(om_ids and om_ids <= {i["id"] for i in pf2.get("review_items") or []},
       "L7 after a generation saved the stripped section, the dropped text is still named (same id)")
    ok(R.FIRE_LANG_REMOVED_KEY not in pf2["fields"] and R.FIRE_LANG_REMOVED_KEY not in h,
       "L7 the record is never handed to the client")
    forged = H.generate(dict(h, **{R.FIRE_LANG_REMOVED_KEY: "{}"}))
    ok(om_ids <= {i["id"] for i in forged["release"]["review_items"]},
       "L7 a posted copy of the record never silences it")
    # FINAL waits: statement first (its own gate), then the language items
    ok(finalize_error(H, dict(h)).get("code") == "STATEMENT_REVIEW_REQUIRED", "L7 FINAL waits for the statement")
    gi = stmt_idx(h, GUARD_DOC)
    good = dict(h, **{SF.text_key(gi): h[SF.text_key(gi)].replace("क्यूज़ेड पाल", "Qzz Pal")})
    good[SF.APPROVAL_KEY] = json.dumps([approval_for(good, gi), approval_for(good, stmt_idx(h, DRIVER_DOC))])
    err = finalize_error(H, good)
    open_codes = {i["code"] for i in err.get("review_items") or []}
    ok(err.get("code") == "NARRATIVE_REVIEW_REQUIRED" and {"UNTRANSLATED_TEXT", "TRANSLATION_FIGURE_MISSING"}
       <= open_codes, "L7 FINAL refused (409) while the language items are open: %s" % sorted(open_codes))
    # a CRITICAL item is never closed by 'the text stands'
    rep_g = H.generate(dict(good))
    crit = next(i for i in rep_g["release"]["review_items"] if i["code"] == "TRANSLATION_FIGURE_MISSING")
    rec_bad = dict(good, _conflict_confirmations=json.dumps([record(crit, "ACKNOWLEDGED_AS_WRITTEN")]))
    st = next(i for i in H.generate(rec_bad)["release"]["review_items"] if i["id"] == crit["id"])
    ok(st["status"] == "open", "L7 'acknowledged as written' never closes a CRITICAL translation item")
    rec_ok = dict(good, _conflict_confirmations=json.dumps([record(crit, "ORIGINAL_DOCUMENT_SIGHTED",
                                                                   "list page 1: cable 25 m")]))
    st = next(i for i in H.generate(rec_ok)["release"]["review_items"] if i["id"] == crit["id"])
    ok(st["status"] == "resolved", "L7 the evidence-linked record of the original document resolves it")
    # the surveyor CORRECTS: English circumstances, the table rows completed in English
    rows = json.loads(good[AI.ROWS_KEY])
    rows[4]["specification"] = "25 m"
    fixed = dict(good, fire_circumstances=CIRC_EN, **{AI.ROWS_KEY: json.dumps(rows, ensure_ascii=False)})
    rep_f = H.generate(dict(fixed))
    left = [i for i in rep_f["release"]["review_items"] if i["code"] in FE._RULES
            and str(i["code"]).startswith(("UNTRANSLATED", "SOURCE_", "TRANSLAT"))]
    ok(not left, "L7 the corrections close every language item (no record needed): %s" % [i["code"] for i in left])
    others = [i for i in rep_f["release"]["review_items"] if i.get("status") == "open"]
    recs = [record(i, "REVIEWED_NOT_MATERIAL" if i["severity"] == "critical" else "ACKNOWLEDGED_AS_WRITTEN")
            for i in others]
    final_payload = dict(fixed, _conflict_confirmations=json.dumps(recs))
    ok(not finalize_error(H, final_payload), "L7 FINAL issues once corrected and every other item is reviewed")
    rep_final = H.generate(final_payload, finalize=True)
    d2, p2 = H.render(rep_final)
    for name, t in (("DOCX", FX.docx_text(d2)), ("PDF", FX.pdf_text(p2))):
        ok(not DEV.search(t), "L8 %s: the FINAL report prints no Devanagari anywhere" % name)
        quoted = quotes(FX.pdf_body_text(p2) if name == "PDF" else t)
        blocks = next(s for s in rep_final["fire_ila"]["sections"] if s["key"] == "eyewitness")["blocks"]
        ok(len(quoted) == 1 and all(body in quoted[0] for body in (flat(" ".join(GUARD_EN)), flat(DRIVER_EN)))
           and quoted == [flat(" ".join(b["label"] + " " + " ".join(b["quote"]) for b in blocks))],
           "L8 %s: one quotation preserves the complete approved English in speaker order" % name)
        ok("PCC, 9 m" in t and "QZ-7781" in t and "25 m" in t, "L8 %s: technical values printed as recorded" % name)
    ok(len(case["router"].calls) == n0, "L7 GET, every generation and every render made zero provider calls")


# ═══ L9 purity and protected values ═════════════════════════════════════════════════
def l9():
    over = {"fire_circumstances": CIRC_HI, RF.FIRE_ITEM_SOURCE_KEY: json.dumps(
        RF._fire_source_item_rows(item_repo(), {RF.AFFECTED_ITEMS_STRUCTURED_KEY: HI_LIST_DOC}, {}),
        ensure_ascii=False)}
    m = model(**over)
    real = FE.language_check
    FE.language_check = lambda *a, **k: []
    try:
        m_off = model(**over)
    finally:
        FE.language_check = real
    vals = {k: v for k, v in m["values"].items() if k != FE.FINDINGS_KEY}
    vals_off = {k: v for k, v in m_off["values"].items() if k != FE.FINDINGS_KEY}
    ok(m["sections"] == m_off["sections"] and m["page1"] == m_off["page1"] and vals == vals_off,
       "L9 the check names, never rewrites: the composed report is identical with it stubbed out")
    base = model()
    claim = lambda mm: {r["label"]: r.get("value") for r in sec(mm, "claim_details")["rows"] if r["label"] != "AFFECTED ITEMS"}
    pol = lambda mm: {r["label"]: r.get("value") for r in sec(mm, "policy_particulars")["rows"]}
    ok(m["page1"] == base["page1"] and claim(m) == claim(base) and pol(m) == pol(base),
       "L9 claim / policy numbers, insured, insurer, dates, place, cause and amounts unchanged by Hindi elsewhere")
    # JSON records in the Fire formatting pass: one carrying Hindi survives cell by cell (the
    # backstop over its text as one line broke the guard's support record and the Builder's
    # table); an English one is formatted exactly as before
    support = json.dumps({"sentences": [{"text": "Oil leaked.", "claims": [{"support_type": "SUPPORTED",
                         "source_document": HI_LIST_DOC, "excerpt": "[1] ट्रांसफार्मर - तेल निकल गया।"}]}]},
                         ensure_ascii=False)
    out = R._fire_fmt({NG.SUPPORT_KEY: support})
    ok(json.loads(out[NG.SUPPORT_KEY])["sentences"][0]["claims"][0]["excerpt"] == "[1] ट्रांसफार्मर - तेल निकल गया।",
       "L9 a Hindi-carrying JSON record survives the Fire pass intact")
    plain = R._apply_fmt({"fire_circumstances": "The guard saw smoke. गार्ड ने देखा।"})
    ok(plain == {"fire_circumstances": "The guard saw smoke."} and R.FIRE_LANG_REMOVED_KEY not in plain,
       "L9 every other family's formatting pass is unchanged: no collector, no record")
    eng = json.dumps([{"item": "Glass Door", "specification": "Rs 5000", "condition": "cracked on 30/09/2026"}])
    ok(R._fire_fp(eng) == re.sub(r"[\W_]+", "", R._gc(eng)).lower() and R._gc_payload(eng) == R._gc(eng),
       "L9 an English table's fingerprint and normalisation are unchanged")
    hi_tbl = json.dumps([{"item": "ट्रांसफार्मर", "condition": "तेल निकल गया।"}], ensure_ascii=False)
    hi_tbl2 = json.dumps([{"item": "Transformer", "condition": "तेल निकल गया।"}], ensure_ascii=False)
    ok(R._fire_fp(hi_tbl) and R._fire_fp(hi_tbl) != R._fire_fp(hi_tbl2)
       and json.loads(R._gc_payload(hi_tbl))[0]["item"] == "ट्रांसफार्मर",
       "L9 a table carrying Hindi keeps its cells and every edit of them is seen (it fingerprinted as '')")


# ═══ L10 other report families ═══════════════════════════════════════════════════════
def l10():
    case = FX.eng_case()

    class EngRouter(FX.ScriptRouter):
        def __init__(self):
            super().__init__()
            self.prompts = []

        def cached_complete(self, prompt, *a, **k):
            self.prompts.append(str(prompt or ""))
            return super().cached_complete(prompt, *a, **k)
    case["router"] = EngRouter()
    H = FX.Harness(case, next(SIDS))
    H.prepare_narrative()
    rep = H.generate(dict(H.handed()))
    d, p = H.render(rep)
    ok(rep.get("fire_ila") is None and not json.loads(rep["raw_fields"].get(FE.FINDINGS_KEY) or "[]"),
       "L10 Engineering ILA: no Fire composer, no language findings")
    ok(case["router"].prompts and not any("LANGUAGE: every word in plain English" in x or "source_text" in x
                                          for x in case["router"].prompts),
       "L10 Engineering prompts carry no Fire language rule")
    ok(not DEV.search(FX.docx_text(d)), "L10 the Engineering DOCX renders as before")
    eng_rows = [{"item": "IGBT module", "condition": "Burnt"}, {"item": "Spare", "condition": "intact"},
                {"item": "Cable", "category": "STOCK LIST"}, {"item": "Panel"}]
    rels = [SRO.property_evidence(r, {"fields": {"item_quantities": eng_rows}})["relationship"] for r in eng_rows]
    ok(rels == ["DAMAGED_PROPERTY", "UNAFFECTED_PROPERTY", "INVENTORY", "REFERENCE_ONLY"],
       "L10 property_evidence relationships are unchanged for English rows: %s" % rels)


section("L1. The English backstop", l1)
section("L2. The report-language check", l2)
section("L3 / L4. Affected items from a list in Hindi; technical terms", l3_l4)
section("L5. The eyewitness statement", l5)
section("L6. The prompts", l6)
section("L7 / L8. The real path; DOCX + PDF", l7_l8)
section("L9. Purity and protected values", l9)
section("L10. Other report families", l10)
ok(FX.NET["calls"] == 0, "zero network / provider calls")
print("\nfire ila language: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
