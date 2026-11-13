"""Fire statement fidelity, offline: the text between Quote and Unquote is the
COMPLETE statement -- its own words (English source) or their complete English
translation -- never a model summary.

Covers: the structured statement record (repo_narrative.statement_record) and
its deterministic guards; an English and a non-English synthetic statement
through the REAL production path (prepare narrative -> Builder hand-over ->
_generate_report_impl -> DOCX + PDF); Quote / Unquote placement; speaker
identity; [illegible] / [unclear]; a Builder edit of the statement round trip;
the asset reused by GET polling and both renderers with ZERO further provider
calls. Zero network: sockets and every provider entry point are poisoned.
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from tools import _report_quality_fixture as FX  # noqa: E402

TMP = FX.tmpdir("stmt_fidelity_")
FX.offline(TMP)

from backend.rag import repo_narrative as RN  # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("  FAIL", msg)


def sentences(s):
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+", FX.flat(s)) if x.strip()]


# ── 1. the record and its guards (unit) ──────────────────────────────────────
rec = RN.statement_record(json.dumps(FX.STATEMENT_EN_ANSWER))
ok(rec.get("translation_english") == RN._statement_text(FX.STATEMENT_EN),
   "60 English source: the quote IS the transcription (visual wraps only)")
ok("I seen smoke" in rec["translation_english"] and "I saw smoke" not in rec["translation_english"],
   "English source: a model 'translation' that fixes the grammar is never printed")
ok(rec["speaker_name"] == "", "77 a contact person the statement never names is not its author")
ok(rec["speaker_role"] == "Security Guard", "speaker role from the statement itself")
ok("[illegible]" in rec["translation_english"] and "[illegible]" in rec["unreadable_spans"],
   "75 [illegible] kept, and listed")
for summary in ("Summary of the witness statement: smoke was seen.",
                "The witness stated in brief that smoke was seen at 4:50 AM.",
                "The substance of the statement was that a fire occurred.",
                "In brief, the guard saw smoke."):
    bad = dict(FX.STATEMENT_HI_ANSWER, translation_english=summary)
    ok(RN.statement_record(json.dumps(bad)) == {}, "61 a summary is refused: " + summary[:30])
ok(RN.statement_record(json.dumps({"found": False})) == {}, "no statement -> no record")
ok(RN.statement_record("NONE") == {}, "a non-JSON answer -> no record")
hi = RN.statement_record(json.dumps(FX.STATEMENT_HI_ANSWER))
ok(hi["translation_english"] == RN._statement_text(FX.STATEMENT_HI_EN),
   "72 non-English source: the complete translation is the quote")
ok(hi["transcription_original"] == RN._statement_text(FX.STATEMENT_HI),
   "the original-language transcription is kept in the record")
ok("[unclear]" in hi["translation_english"], "76 [unclear] kept")
named = dict(FX.STATEMENT_EN_ANSWER, transcription_original=FX.STATEMENT_EN + " My name is Ramesh Guardian.",
             speaker_name="Ramesh Guardian")
ok(RN.statement_record(json.dumps(named))["speaker_name"] == "Ramesh Guardian",
   "a name the statement itself gives is kept")
ok(RN._statement_text("Quote: I saw smoke. Unquote") == "I saw smoke.",
   "Quote / Unquote never inside the stored statement")
ok(RN._statement_text("I saw  smoke\nfrom the store.\n\nI called 101.") ==
   "I saw smoke from the store.\n\nI called 101.", "OCR spaces / visual wraps go, paragraphs stay")
# The statement call: complete-transcription budget, and a retry never asks for brevity.
src = Path(ROOT / "backend/rag/repo_narrative.py").read_text(encoding="utf-8")
ok("_budget = max(_max_tokens, 6000) if _stmt" in src and '_again_tail = ("" if _stmt' in src,
   "the statement call has room for the whole text and no 'be concise' retry")
ok("fire_eyewitness" not in RN._FIRE_PROSE_KEYS, "testimony is never edited by the cause guard")


# ── 2. production path, English and non-English ──────────────────────────────
def run(answer, sid):
    case = FX.fire_case(answer)
    H = FX.Harness(case, sid)
    r = case["router"]
    built = H.prepare_narrative()
    n_gen = len(r.calls)
    for _ in range(20):
        H.handed()
    ok(len(r.calls) == n_gen, "84 20 GET polls make no provider call (%s)" % sid)
    handed = H.handed()
    rep = H.generate(dict(handed))
    if answer.get('source_language') != 'English':
        from backend.rag.statement_fidelity import requires_confirmation
        ok(requires_confirmation(handed.get('fire_statement')),
           'a translated draft requires verification, even when every figure agrees')
        # The rest of this renderer test exercises the APPROVED path. 2026-10-14
        # (statement contract fire-stmt-2): an edit is never an approval -- the
        # surveyor's explicit review record, bound to this source, transcription and
        # English text, is (it used to append a line and count the edit as one).
        from backend.rag import statement_fidelity as SFC
        _rec = SFC.container(handed.get('fire_statement'))['statements'][0]
        confirmed = dict(handed)
        # the fixture's [unclear] passage is accepted as unreadable in the source
        confirmed[SFC.APPROVAL_KEY] = json.dumps([SFC.make_approval(
            _rec, handed.get('fire_eyewitness'), 'QA Reviewer', '2026-10-14T10:00:00',
            accept_marked_unreadable=True)])
        rep = H.generate(confirmed)
        ok(not (rep.get('release') or {}).get('statement_blockers'),
           'the explicit approval of the exact text clears the statement for a FINAL issue')
    docx, pdf = H.render(rep)
    ok(len(r.calls) == n_gen, "85 generation + DOCX + PDF make no provider call (%s)" % sid)
    stmt_calls = [c for c in r.calls if "TRANSCRIBE" in c["head"] or c["max_tokens"] >= 6000]
    ok(len(stmt_calls) == 1, "exactly one statement call (%s)" % sid)
    # Compare the body text: when a faithful quote spans pages, running page
    # numbers and the reference header are outside the quotation in the PDF.
    # Their positions must not be mistaken for inserted source-statement words.
    import fitz
    with fitz.open(pdf) as document:
        body_text = "\n".join(page.get_text(clip=fitz.Rect(
            0, 50, page.rect.width, page.rect.height - 35)) for page in document)
    return H, case, built, handed, rep, FX.docx_text(docx), body_text


for variant, answer, expected in (("EN", FX.STATEMENT_EN_ANSWER, FX.STATEMENT_EN),
                                  ("HI", FX.STATEMENT_HI_ANSWER, FX.STATEMENT_HI_EN)):
    H, case, built, handed, rep, dtx, ptx = run(answer, f"zqx_stmt_{variant.lower()}")
    want = RN._statement_text(expected)
    ok(handed.get("fire_eyewitness") == want,
       f"{variant} 81 the Builder shows the complete English statement (not JSON, not a summary)")
    ok(not str(handed.get("fire_eyewitness")).lstrip().startswith("{"), f"{variant} Builder statement is not JSON")
    # fire-stmt-2: the stored value is a CONTAINER of statement records (one per maker)
    from backend.rag import statement_fidelity as SFC
    rec2 = (SFC.container(handed.get("fire_statement"))["statements"] or [{}])[0]
    ok(rec2.get("source_document") == FX.FIRE_STMT_FILE, f"{variant} provenance: the record keeps its source")
    model = rep["fire_ila"]
    st = next(s for s in model["sections"] if s.get("kind") == "statement")
    ok([q for q in st["quote"]] == [x.strip() for x in want.split("\n") if x.strip()],
       f"{variant} 83 the report model's quote == the statement, line for line")
    for doc_name, txt in (("DOCX", dtx), ("PDF", ptx)):
        flat_t = FX.flat(txt)
        qi, ui = flat_t.find("Quote "), flat_t.find(" Unquote")
        body = flat_t[qi + len("Quote "):ui] if 0 <= qi < ui else ""
        ok(qi >= 0 and ui > qi, f"{variant} {doc_name} 78/79 Quote ... Unquote present in order")
        ok(FX.flat(body) == FX.flat(want), f"{variant} {doc_name} 60/72 complete statement between "
                                            f"Quote and Unquote: {FX.flat(body)[:90]!r}")
        exp = sentences(want)
        got = sentences(body)
        ok(got == exp, f"{variant} {doc_name} 63/73 every sentence, in order, nothing added (74)")
        after = flat_t[ui + len(" Unquote"):].lstrip()
        ok(not re.match(r"[:\-]", after) and not after.lower().startswith(("summary", "in brief")),
           f"{variant} {doc_name} 80 nothing summarised after Unquote")
        ok("Rakesh" not in flat_t[:qi].split("STATEMENT OF EYEWITNESS")[-1],
           f"{variant} {doc_name} 77 the contact person is not named as the speaker")
        ok(not re.search(r"\bThe (?:security guard|witness) (?:stated|said)", body),
           f"{variant} {doc_name} 71 no third-person conversion inside the quote")
    ok(FX.flat(dtx).count(FX.flat(want)[:60]) == 1, f"{variant} the statement is printed once (no reuse)")
    if variant == "EN":
        for tok in ("30-09-2026", "4:30 AM", "4:50 AM", "101", "5:20 AM", "7:00 AM", "7:30 AM"):
            ok(tok in FX.flat(ptx) and tok in FX.flat(dtx), "64/65/66 kept: " + tok)
        ok("Mr. Sunil" in FX.flat(dtx) and "Mr. Sunil" in FX.flat(ptx), "67 names kept")
        for neg in ("I did not see any person", "I do not know how the fire started",
                    "but I did not see it myself"):
            ok(neg in FX.flat(dtx) and neg in FX.flat(ptx), "68 negation kept: " + neg)
        for unc in ("At about 4:30 AM", "At approximately 4:50 AM"):
            ok(unc in FX.flat(dtx), "69 uncertainty kept: " + unc)
        ok(FX.flat(dtx).count("I did not see") >= 2, "70 repeated evidential wording kept")
        ok("I was told by the neighbour" in FX.flat(dtx), "told-vs-saw distinction kept")
        ok(re.search(r"\bI\b", body) is not None, "62 first person kept")
        ok("[illegible]" in dtx and "[illegible]" in ptx, "75 [illegible] printed")
        # Other sections never copy the quotation.
        for sec in model["sections"]:
            if sec.get("kind") in ("paras", "bullets") and sec.get("key") != "eyewitness":
                text = " ".join(sec.get("paras") or sec.get("items") or [])
                ok("I seen smoke" not in text, "the quotation is not reused in " + sec.get("key", ""))
    else:
        ok("[unclear]" in dtx and "[unclear]" in ptx, "76 [unclear] printed")
        ok(not re.search(r"[ऀ-ॿ]", FX.flat(dtx)), "the report quotes the English translation only")

    # ── 3. Builder edit of the statement: edit 1, then edit 2 ───────────────
    for n, extra in ((1, " I also saw QAEDITONE sparks."), (2, " I also saw QAEDITTWO sparks.")):
        pay = dict(handed)
        pay["fire_eyewitness"] = want + extra
        rep_e = H.generate(pay)
        d, p = H.render(rep_e)
        dt, pt = FX.flat(FX.docx_text(d)), FX.flat(FX.pdf_text(p))
        mark = extra.strip().split()[3]
        ok(mark in dt and mark in pt, f"{variant} edit {n}: the edited complete statement prints (DOCX + PDF)")
        if n == 2:
            ok("QAEDITONE" not in dt and "QAEDITONE" not in pt, f"{variant} edit 2 replaces edit 1")
        st_e = next(s for s in rep_e["fire_ila"]["sections"] if s.get("kind") == "statement")
        ok(FX.flat(" ".join(st_e["quote"])) == FX.flat(want + extra),
           f"{variant} edit {n}: no hidden summary overwrites the edited statement")
        # fire-stmt-2: saving an edit is never the approval -- a FINAL issue waits for the
        # explicit review; the AKG layout (2026-10-15) prints no draft label: the review state
        # stays in the statement block and the release gate
        from backend.rag import statement_fidelity as SFC
        ok(any(b["code"] == "STATEMENT_REVIEW_REQUIRED"
               for b in (rep_e.get("release") or {}).get("statement_blockers") or []),
           f"{variant} edit {n}: an edit is never an approval (FINAL waits for the review)")
        _blk = (st_e.get("blocks") or [{}])[0]
        ok(_blk.get("draft") is True and _blk.get("verification") == SFC.PENDING_REVIEW,
           f"{variant} edit {n}: the block keeps its draft / pending review state")
        for _nm, _t in (("DOCX", dt), ("PDF", pt)):
            _note = SFC.DRAFT_NOTE if variant == "HI" else SFC.DRAFT_NOTE_EN
            ok(_t.find(FX.flat(_note)) < 0 and 0 <= _t.find("as per which the sequence of loss is quoted as under")
               < _t.find("Quote "),
               f"{variant} edit {n} {_nm}: the AKG introduction before Quote, no draft label printed")
        ok(case["router"].calls and all(c["max_tokens"] for c in case["router"].calls),
           "router bookkeeping")

ok(FX.NET["calls"] == 0, "zero network / provider calls")
print(f"\nstatement fidelity: {CHECKS} checks, {len(FAILS)} failed")
sys.exit(1 if FAILS else 0)
