"""tools/test_fire_ila_statement_contract.py -- the Fire ILA STATEMENT CONTRACT
(statement_fidelity `fire-stmt-2` + repo_narrative.statement_path), offline.

Zero network / provider calls: a scripted provider answers the full-statement
transcription request PAGE BY PAGE from the fixtures below, whose approved English
translations are written independently here; every other prompt comes from the
report-quality fixture. The production path runs end to end: explicit narrative
preparation -> GET (the Builder's hand-over) -> generation -> DOCX + PDF, and the
REAL Builder's statement review through Streamlit AppTest.

  S1  multi-page handwritten Hindi: complete, in order, first / last page facts,
      hearsay, negation, uncertainty, money, names, the closing declaration;
      letterhead / addressee / date / signature kept apart (not testimony, not
      missing); the record's identity, hash, maker, date, pages, segments
  S2  the quoted body in the Builder, the saved narrative asset, the report model,
      DOCX and PDF == the approved translation (layout-only normalisation)
  S3  section order; a pending review keeps the section (review state in the record + gate, no printed label);
      the attribution names the maker and date as the statement records them
  S4  saving / autosaving / editing / reopening / downloading is never approval;
      an explicit approval of the exact text is, and it persists; an edit, a new
      transcription or a replaced source withdraws it; FINAL never bypasses (a
      case record saying FINAL included)
  S5  hiding / deleting / emptying the section never satisfies the gate
  S6  an English typed statement read from digital text verifies word for word
  S7  bilingual; several makers never merged; no statement -> no section
  S8  incomplete: a window the provider never completed is decomposed and the
      missing page is marked WHERE it stands; detected-but-not-transcribed keeps
      the section with its status
  S9  the full-statement contract: a summary (even one naming every headline
      fact), a duplicated and a reordered segment are detected; a summary-shaped
      answer is refused
  S10 generic sanitizers never touch the quotation; summaries elsewhere stay
      attributed and never replace it; a statement edit marks them stale
  S11 the REAL Builder: the review panel, the explicit Approve action, an edit
      withdrawing it
  S12 zero provider calls on GET / generation / rendering / repeated downloads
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
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

from tools import _report_quality_fixture as FX  # noqa: E402

TMP = FX.tmpdir("fire_stmt_contract_")
FX.offline(TMP)

from fastapi import HTTPException  # noqa: E402
from backend.api import report as R  # noqa: E402
from backend.rag import statement_fidelity as SF  # noqa: E402
from backend.rag import repo_narrative as RN  # noqa: E402

CHECKS, FAILS = 0, []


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

# ═══ Fixtures: the statements as their sources print them ════════════════════
# A handwritten Hindi statement over three pages (a scan: never auto-verified).
HI_DOC = "qz-proprietor-statement.pdf"
HI_PAGES = {
    1: ("QZZ TRADERS\nदिनांक: 06/10/2026\nसेवा में,\nशाखा प्रबंधक, क्यूज़ेड बीमा कंपनी\n"
        "विषय: आग से हुए नुकसान के संबंध में बयान\n"
        "मैं क्यूज़ेड कुमार, क्यूज़ेड ट्रेडर्स का प्रोपराइटर हूँ। दिनांक 04/10/2026 को शाम लगभग 5 बजे "
        "हमारे गोदाम में आग लग गई।"),
    2: ("मुझे पड़ोसी दुकानदार ने फोन पर बताया कि गोदाम से धुआँ निकल रहा है। मैं लगभग 10 मिनट में पहुँचा। "
        "मैंने आग लगते हुए नहीं देखा। मेरे अनुसार आग शायद बिजली के शॉर्ट सर्किट से लगी होगी, लेकिन "
        "मुझे पक्का नहीं पता। गोदाम में रखे [अस्पष्ट] और बैटरियाँ जल गईं। अनुमानित नुकसान लगभग "
        "रु. 9,74,135/- है।"),
    3: ("फायर ब्रिगेड को 101 पर फोन किया गया। उस समय गोदाम में कोई व्यक्ति नहीं था।\n"
        "मैं घोषणा करता हूँ कि ऊपर दी गई जानकारी मेरी जानकारी के अनुसार सत्य है।\n"
        "हस्ताक्षर\nक्यूज़ेड कुमार\nप्रोपराइटर"),
}
# The APPROVED English translation, paragraph by paragraph (first-page facts,
# hearsay, negation, uncertainty, the figure, the last page and the declaration).
HI_EN = [
    "I, Qzz Kumar, am the proprietor of Qzz Traders. On 04/10/2026 at about 5 PM a fire broke out "
    "in our godown.",
    "I was told on the phone by a neighbouring shopkeeper that smoke was coming out of the godown. "
    "I reached in about 10 minutes. I did not see the fire start. In my opinion the fire was possibly "
    "caused by an electrical short circuit, but I do not know for certain. The [unclear] and the "
    "batteries kept in the godown were burnt. The estimated loss is about Rs. 9,74,135/-.",
    "The fire brigade was called on 101. Nobody was in the godown at that time.",
    "I declare that the above information is true to the best of my knowledge.",
]
HI_EXPECTED = "\n\n".join(HI_EN)


def _seg(kind, original, english=""):
    return {"kind": kind, "original": original, "english": english, "unclear": []}


HI_SEGMENTS = {
    1: [_seg("letterhead", "QZZ TRADERS"), _seg("date", "दिनांक: 06/10/2026"),
        _seg("addressee", "सेवा में,\nशाखा प्रबंधक, क्यूज़ेड बीमा कंपनी"),
        _seg("heading", "विषय: आग से हुए नुकसान के संबंध में बयान"),
        _seg("body", HI_PAGES[1].split("बयान\n", 1)[1], HI_EN[0])],
    2: [dict(_seg("body", HI_PAGES[2], HI_EN[1]), unclear=["[unclear]"])],
    3: [_seg("body", HI_PAGES[3].split("\n")[0], HI_EN[2]),
        _seg("declaration", HI_PAGES[3].split("\n")[1], HI_EN[3]),
        _seg("signature", "हस्ताक्षर\nक्यूज़ेड कुमार\nप्रोपराइटर")],
}
HI_META = {"maker_name": "Qzz Kumar", "maker_role": "Proprietor", "statement_date": "06/10/2026",
           "source_language": "Hindi"}

# A typed English statement over two pages (digital text: verifiable word for word).
EN_DOC = "qz-guard-statement.txt"
EN_BODY1 = ("I am working as security guard at the godown since 2023. On 04-10-2026 I was on day duty "
            "at the gate. At about 4:45 PM I noticed smoke from the rear side of the godown. I did not "
            "see anybody near the godown.")
EN_BODY2 = ("I informed the proprietor on phone at about 4:50 PM. I was told by the driver that the fire "
            "started near the battery rack, but I did not see it myself.")
EN_DECL = "I declare that the above statement is true."
EN_PAGES = {1: "Statement of Security Guard\n" + EN_BODY1,
            2: EN_BODY2 + "\n" + EN_DECL + "\nSd/- Security Guard"}
EN_SEGMENTS = {1: [_seg("heading", "Statement of Security Guard"), _seg("body", EN_BODY1, EN_BODY1)],
               2: [_seg("body", EN_BODY2, EN_BODY2), _seg("declaration", EN_DECL, EN_DECL),
                   _seg("signature", "Sd/- Security Guard")]}
EN_META = {"maker_name": "", "maker_role": "Security Guard", "statement_date": "",
           "source_language": "English"}
EN_EXPECTED = "\n\n".join([EN_BODY1, EN_BODY2, EN_DECL])

# A bilingual statement (Hindi and English in one account).
BI_DOC = "qz-driver-statement.pdf"
BI_SRC = ("मेरा नाम क्यूज़ेड सिंह है, मैं ड्राइवर हूँ। On 04/10/2026 I was loading batteries in the "
          "godown till 4:30 PM. मैं 4:30 बजे गोदाम से निकल गया था। I did not smoke inside the godown.")
BI_EN = ("My name is Qzz Singh, I am a driver. On 04/10/2026 I was loading batteries in the godown "
         "till 4:30 PM. I left the godown at 4:30. I did not smoke inside the godown.")
BI_SEGMENTS = {1: [_seg("body", BI_SRC, BI_EN)]}
BI_META = {"maker_name": "Qzz Singh", "maker_role": "Driver", "statement_date": "",
           "source_language": "Hindi and English"}

STATEMENT_DOCS = {HI_DOC: (HI_PAGES, HI_SEGMENTS, HI_META),
                  EN_DOC: (EN_PAGES, EN_SEGMENTS, EN_META),
                  BI_DOC: ({1: BI_SRC}, BI_SEGMENTS, BI_META)}

# Circumstances that summarise the statement ATTRIBUTED, and copy one sentence of it
# word for word (which the contract removes: the full text is quoted in its section).
CIRCUMSTANCES = (
    "According to the written statement on record, the proprietor was told on the phone by a "
    "neighbouring shopkeeper that smoke was coming out of the godown.\n\n"
    "I declare that the above information is true to the best of my knowledge.")


class Router(FX.ScriptRouter):
    """The report-quality router, plus the FULL-STATEMENT request answered page by
    page from the fixtures. `fail`: (document, page) whose request never completes;
    `mode`: 'summary' | 'duplicate' | 'reorder' | 'refuse' answers."""

    def __init__(self, fail=(), mode=""):
        super().__init__()
        self.fail, self.mode = set(fail), mode

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        p = str(prompt or "")
        if "Split the text into SEGMENTS" in p:
            self.calls.append({"task": task, "max_tokens": max_tokens, "head": p[:120], "stmt": True})
            doc = re.search(r"(?m)^DOCUMENT: (.+)$", p).group(1).strip()
            pages = [int(x) for x in re.findall(r"(?m)^\[PAGE (\d+)\]$", p)]
            if any((doc, pg) in self.fail for pg in pages):
                return ""                              # the provider never completed it
            _src, segs_by_page, meta = STATEMENT_DOCS[doc]
            segs = [dict(g, page=pg) for pg in pages for g in segs_by_page.get(pg, [])]
            body = [g for g in segs if g["kind"] == "body"]
            if self.mode == "duplicate" and body:
                segs = segs + [copy.deepcopy(body[0])]
            if self.mode == "reorder" and len(body) > 1:
                segs = [g for g in segs if g is not body[0] and g is not body[1]] + [body[1], body[0]]
            if self.mode == "summary":
                # every original kept, ONE short English summary naming every headline fact
                segs = [dict(g, english="") for g in segs]
                segs[-2 if len(segs) > 1 else -1]["english"] = (
                    "On 04/10/2026 at about 5 PM a fire broke out in the godown, possibly due to a "
                    "short circuit; the loss is about Rs. 9,74,135/-.")
            if self.mode == "refuse":
                segs = [dict(g, english="In brief, a fire broke out in the godown.") for g in segs]
            return json.dumps({"found": True, "statements": [dict(meta, segments=segs)],
                               "pages_without_statement_text": []}, ensure_ascii=False)
        if "TRANSCRIBE the written STATEMENT" in p:
            # the whole-case search (no candidate statement document): nothing found
            self.calls.append({"task": task, "max_tokens": max_tokens, "head": p[:120], "stmt": True})
            return json.dumps({"found": False})
        if "CIRCUMSTANCES OF LOSS" in p and "Write the" in p:
            self.calls.append({"task": task, "max_tokens": max_tokens, "head": p[:120]})
            # An incomplete/absent/unusable statement supports no chronology.
            # The remaining intimation records the fire and loss date; answer
            # from that source instead of scripting an inadmissible quotation.
            return ("A fire was reported at the showroom on 30-09-2026."
                    if self.fail or self.mode or not getattr(self, "has_statement", True) else CIRCUMSTANCES)
        return super().cached_complete(prompt, cache_context, task, max_tokens, system)


def make_case(stmt_docs=(HI_DOC,), router=None, detected_only=(), case_status=None):
    """The report-quality Fire case with `stmt_docs` as its statement documents (each
    page in the bundle as the OCR / digital text the pipeline stored). A document in
    `detected_only` is a statement whose extraction records it but whose pages hold
    no stored text (an unreadable scan)."""
    c = FX.fire_case()
    # Statement approval is tested independently of the required reserve decision.
    # This is an explicit synthetic surveyor entry, never an application default.
    c['fields']['fire_provision_amount']='10000'
    c['prov']['fire_provision_amount']={'source':'manual'}
    repo = c["repo"]
    repo["documents"].pop(FX.FIRE_STMT_FILE, None)
    head = "===== DOCUMENT: %s (TYPE: STATEMENT) =====\n[p1]\n%s" % (FX.FIRE_STMT_FILE, FX.STATEMENT_EN)
    bundle = repo["_cache_bundle"].replace(head, "").rstrip("\n")
    for d in stmt_docs:
        pages = STATEMENT_DOCS[d][0]
        bundle += "\n===== DOCUMENT: %s (TYPE: STATEMENT) =====\n%s" % (
            d, "\n".join("[p%d]\n%s" % (pg, t) for pg, t in sorted(pages.items())))
        repo["documents"][d] = {"doc_type": "STATEMENT", "src_hash": "sha-" + d,
                                "fields": {"statement_by": STATEMENT_DOCS[d][2]["maker_role"]}}
    for d in detected_only:
        bundle += "\n===== DOCUMENT: %s (TYPE: STATEMENT) =====\n[p1]\n" % d
        repo["documents"][d] = {"doc_type": "STATEMENT", "src_hash": "sha-" + d,
                                "fields": {"statement_by": "Proprietor", "statement_date": "06/10/2026"},
                                "field_pages": {"statement_by": "1"}}
    repo["_cache_bundle"] = bundle + "\n"
    c["fields"].pop("fire_eyewitness", None)
    if case_status:
        c["fields"]["case_status"] = case_status
    c["router"] = router or Router()
    c["router"].has_statement = bool(stmt_docs)
    return c


SIDS = iter("zqx_stmtc_%02d" % i for i in range(1, 99))


def run_case(case):
    H = FX.Harness(case, next(SIDS))
    H.prepare_narrative()
    return H


def quotes(text):
    """Every Quote ... Unquote body of a rendered text, flattened, in order."""
    t = flat(text)
    return [m.group(1).strip() for m in re.finditer(r"(?:^| )Quote (.*?) Unquote(?: |$)", t)]


def stmt_sec(rep):
    return next((s for s in rep["fire_ila"]["sections"] if s.get("key") == "eyewitness"), None)


def generate(H, payload, **extra):
    return H.generate(payload, **extra)


def finalize_error(H, payload, **extra):
    """The 409 detail of a FINAL issue, {} when it is issued."""
    try:
        H.generate(payload, finalize=True, **extra)
        return {}
    except HTTPException as e:
        return e.detail if isinstance(e.detail, dict) else {"code": str(e.detail)}


def reviewed(H, payload):
    """`payload` with the surveyor's attributed review of every OPEN narrative finding of
    the report it generates (the release review, evidence_reconcile: a CRITICAL item needs
    an evidence-linked basis, a MAJOR one a documented review)."""
    rep = H.generate(dict(payload))
    recs = [{"conflict_id": i["id"], "readings": i.get("note", ""), "confirmed_value": "",
             "basis": "REVIEWED_NOT_MATERIAL" if i.get("severity") == "critical" else "ACKNOWLEDGED_AS_WRITTEN",
             "basis_note": "reviewed against the source documents", "confirmed_by": "QA Reviewer",
             "confirmed_at": "2026-10-21T10:00:00"}
            for i in (rep.get("release") or {}).get("review_items") or [] if i.get("status") == "open"]
    return dict(payload, _conflict_confirmations=json.dumps(recs))


def approval_for(fields, idx=0, text=None, accept=True, who="QA Reviewer"):
    rec = SF.container(fields.get(SF.STATEMENT_KEY))["statements"][idx]
    return SF.make_approval(rec, fields.get(SF.text_key(idx)) if text is None else text,
                            who, "2026-10-14T10:00:00", accept_marked_unreadable=accept)


# ═══ S1 / S2 / S3 the multi-page Hindi statement end to end ═══════════════════
STATE = {}


def s1_s3():
    case = make_case()
    H = run_case(case)
    r = case["router"]
    handed = H.handed()
    cont = SF.container(handed.get(SF.STATEMENT_KEY))
    ok(cont.get("contract") == SF.CONTRACT and len(cont["statements"]) == 1,
       "S1 one statement record under the current contract")
    rec = cont["statements"][0]
    ok(rec.get("source_document") == HI_DOC and rec.get("pages") == [1, 2, 3]
       and rec.get("source_hash") == "sha-" + HI_DOC, "S1 identity: document, every page, content hash")
    ok(rec.get("speaker_name") == "Qzz Kumar" and rec.get("speaker_role") == "Proprietor"
       and rec.get("statement_date") == "06/10/2026", "S1 maker and date as the statement records them")
    ok(rec.get("completeness") == SF.COMPLETE and not rec.get("missing_pages"),
       "S1 every page accounted for: COMPLETE")
    kinds = [g["kind"] for g in rec.get("segments") or []]
    ok(kinds == ["letterhead", "date", "addressee", "heading", "body", "body", "body", "declaration",
                 "signature"], "S1 ordered segments, metadata kept apart: %s" % kinds)
    ok(all(m["kind"] not in ("body", "declaration") for m in rec.get("metadata_segments") or [])
       and len(rec.get("metadata_segments") or []) == 5, "S1 letterhead / date / addressee / heading / "
                                                         "signature are metadata, never testimony")
    ok(flat(rec.get("translation_english")) == flat(HI_EXPECTED),
       "S1 the record's English == the approved translation")
    ok("QZZ TRADERS" not in rec["translation_english"] and "हस्ताक्षर" not in rec["transcription_original"],
       "S1 letterhead and signature are not quoted")
    fid = rec.get("fidelity") or {}
    ok(fid.get("status") == SF.REQUIRES and fid.get("transcription_fidelity") == SF.UNVERIFIABLE,
       "S1 a handwritten scan is never verified automatically")
    ok(fid.get("complete_source_coverage") == SF.PASS and not fid.get("structure"),
       "S1 the full-statement contract holds (coverage incl. metadata, no structural finding)")
    # S2 the quoted body everywhere it lives
    ok(flat(handed.get("fire_eyewitness")) == flat(HI_EXPECTED), "S2 Builder: the complete English statement")
    asset = Path(TMP) / "uploads" / H.sid / "reports" / "ILA.narrative.json"
    saved = json.loads(asset.read_text(encoding="utf-8")) if asset.exists() else {}
    saved_f = saved.get("fields") or saved
    ok(flat(saved_f.get("fire_eyewitness")) == flat(HI_EXPECTED)
       and SF.container(saved_f.get(SF.STATEMENT_KEY))["statements"][0]["translation_english"]
       == rec["translation_english"], "S2 the saved narrative asset holds the same statement")
    rep = H.generate(dict(handed))
    sec = stmt_sec(rep)
    ok(sec is not None and flat(" ".join(sec["blocks"][0]["quote"])) == flat(HI_EXPECTED),
       "S2 report model: the quotation == the approved translation")
    ok(len(sec["blocks"][0]["quote"]) == 4, "S2 the substantive paragraph sequence is kept (4 paragraphs)")
    docx, pdf = H.render(rep)
    dt, pt = FX.docx_text(docx), FX.pdf_body_text(pdf)
    for name, t in (("DOCX", dt), ("PDF", pt)):
        q = quotes(t)
        # narrative contract (2026-11-20): no translation-status notice prints; the translation is
        # still distinguished (no Quote/Unquote, its representation recorded for the review)
        ok(not q and flat(HI_EXPECTED) in flat(t) and 'pending verification' not in t
           and sec["blocks"][0].get("representation") == "Unverified English translation"
           and sec["blocks"][0].get("review_notes"), "S2 %s: faithful translation distinguished from an original English quotation"
           % name)
        ft = flat(t)
        ci, si, ni = ft.find("CIRCUMSTANCES OF LOSS"), ft.find(sec['title']), ft.find("NATURE & EXTENT")
        ok(0 <= ci < si < ni, "S3 %s: circumstances, classified statement, nature retain registered order" % name)
        qi = ft.find(flat(sec['blocks'][0]['quote'][0]),si)
        # the AKG layout (2026-10-15): the introduction, no printed draft label (the review
        # state stays in the block and the release gate below)
        ok(ft.find(SF.DRAFT_NOTE, si) < 0, "S3 %s: no draft label printed" % name)
        intro = ft[si:qi]
        ok(intro.count('Qzz Kumar')==1 and 'was obtained' not in intro,
           "S3 %s: the introduction names the maker the statement records: %r" % (name, intro[:200]))
        ok(not re.search(r"(?i)we (?:met|recorded)|during (?:our|the) survey", intro),
           "S3 %s: never 'during our survey we met / recorded'" % name)
        ok(SF.DRAFT_NOTE not in (q[0] if q else ""), "S3 %s: the label is not part of the quotation" % name)
    keys = [s.get("key") for s in rep["fire_ila"]["sections"] if s]
    # 2026-10-24 order: the statement sits between Circumstances and NEWSPAPER CUTTING / POLICE
    # REPORT, which Nature & Extent follows (report.FIRE_SECTION_ORDER)
    ok(keys.index("circumstances") + 1 == keys.index("eyewitness") == keys.index("newspaper_police") - 1
       == keys.index("nature") - 2,
       "S3 report model order: circumstances, eyewitness, newspaper / police, nature")
    rel = rep.get("release") or {}
    ok(rel.get("state") == "DRAFT_STATEMENT_REVIEW_PENDING"
       and {b["code"] for b in rel.get("statement_blockers") or []}
       == {"STATEMENT_REVIEW_REQUIRED", "STATEMENT_UNREADABLE_UNRESOLVED"},
       "S3 a pending review is a DRAFT with its reasons: %s" % rel.get("statement_blockers"))
    STATE.update(H=H, case=case, handed=handed, rec=rec, rep=rep, router=r)


# ═══ S4 / S5 the review workflow and the release gate ═════════════════════════
def s4_s5():
    H, handed, r = STATE["H"], STATE["handed"], STATE["router"]
    n0 = len(r.calls)
    # saving / autosaving / reopening / downloading the Builder's own values: no approval
    rep = H.generate(dict(handed))
    H.render(rep)
    H.render(rep)
    ok({b["code"] for b in rep["release"]["statement_blockers"]} >= {"STATEMENT_REVIEW_REQUIRED"},
       "S4 an autosave of the handed statement is no approval")
    err = finalize_error(H, dict(handed))
    ok(err.get("code") == "STATEMENT_REVIEW_REQUIRED" and "Statement review" in str(err.get("detail")),
       "S4 FINAL is refused with an actionable reason: %s" % str(err.get("detail"))[:160])
    # the case record saying FINAL never bypasses the report's own gate
    ok(finalize_error(H, dict(handed, case_status="FINAL")).get("code") == "STATEMENT_REVIEW_REQUIRED",
       "S4 a case record status FINAL does not bypass the review")
    # an echoed copy of the statement RECORD is never an edit (it is derived, not typed)
    stale = SF.container(handed[SF.STATEMENT_KEY])
    stale["statements"][0]["translation_english"] = "QA stale record text."
    rep_r = H.generate(dict(handed, **{SF.STATEMENT_KEY: json.dumps(stale)}))
    ok("QA stale record text" not in json.dumps(rep_r["raw_fields"].get(SF.STATEMENT_KEY), ensure_ascii=False),
       "S4 a statement record posted back by the Builder never replaces the current one")
    # an EDIT of the text (manual provenance) is a new translation, not an approval
    edited = dict(handed, fire_eyewitness=handed["fire_eyewitness"].replace("about 10 minutes",
                                                                             "about ten minutes"))
    rep_e = H.generate(edited)
    ok("about ten minutes" in " ".join(stmt_sec(rep_e)["blocks"][0]["quote"])
       and stmt_sec(rep_e)["blocks"][0].get("draft") is True
       and SF.DRAFT_NOTE not in stmt_sec(rep_e)["blocks"][0]["note"],
       "S4 an edited statement prints as typed, still a draft in its record (no printed label)")
    ok(finalize_error(H, edited).get("code") == "STATEMENT_REVIEW_REQUIRED",
       "S4 manual provenance alone is never proof of a faithful translation")
    ok(len(r.calls) == n0, "S12 every generation / render above made zero provider calls")

    # the APPROVAL on a fresh case (the Builder posts what it holds)
    case2 = make_case()
    H2 = run_case(case2)
    h2 = H2.handed()
    n2 = len(case2["router"].calls)
    # an explicit approval WITHOUT accepting the marked passage still waits for it
    rep_a = H2.generate(dict(h2, **{SF.APPROVAL_KEY: json.dumps([approval_for(h2, accept=False)])}))
    ok([b["code"] for b in rep_a["release"]["statement_blockers"]] == ["STATEMENT_UNREADABLE_UNRESOLVED"],
       "S4 an approval that does not accept the [unclear] passage leaves it open")
    # the explicit approval of exactly this text, accepting the marked passage
    appr = approval_for(h2)
    approved = dict(h2, **{SF.APPROVAL_KEY: json.dumps([appr])})
    rep_ok = H2.generate(approved)
    sec = stmt_sec(rep_ok)
    # what is left is the narrative review of the report as composed (its own gate)
    _open = [i for i in rep_ok["release"].get("review_items") or [] if i.get("status") == "open"]
    ok(not rep_ok["release"]["statement_blockers"] and not any(i["kind"] == "statement" for i in _open)
       and rep_ok["release"]["state"] == ("DRAFT_NARRATIVE_REVIEW_PENDING" if _open else "DRAFT"),
       "S4 the explicit approval clears the statement")
    ok(sec["blocks"][0]["note"] == ['English translation.'] and sec["blocks"][0]["verification"] == SF.HUMAN_APPROVED,
       "S4 an approved translation retains its translation label and source approval")
    ok("[unclear]" in " ".join(sec["blocks"][0]["quote"]),
       "S4 accepting an unreadable passage keeps its marker, nothing is manufactured")
    _e = finalize_error(H2, approved)
    ok(_e.get("code") == ("NARRATIVE_REVIEW_REQUIRED" if _open else None),
       "S4 with the statement approved, FINAL waits only on the narrative review: %s" % _e.get("code"))
    ok(not finalize_error(H2, reviewed(H2, approved)),
       "S4 FINAL issues once the statement is approved and the narrative review is recorded")
    d1, p1 = H2.render(rep_ok)
    for name, t in (("DOCX", FX.docx_text(d1)), ("PDF", FX.pdf_body_text(p1))):
        ok(SF.DRAFT_NOTE not in flat(t) and not quotes(t) and flat(HI_EXPECTED) in flat(t) and 'English translation.' in t,
           "S4 %s: the approved translation prints labelled and complete" % name)
    # the approval persists: reopening (a fresh read) + the same approval record
    again = H2.handed()
    ok(not H2.generate(dict(again, **{SF.APPROVAL_KEY: json.dumps([appr])}))["release"]["statement_blockers"],
       "S4 the approval persists for the exact version across a reopen")
    # a layout-only change (line wraps, spacing) keeps it
    wrapped = dict(approved, fire_eyewitness=approved["fire_eyewitness"].replace(". ", ".\n", 2))
    ok(not H2.generate(wrapped)["release"]["statement_blockers"], "S4 a layout-only change keeps the approval")
    # a new transcription (the original text changed) withdraws it
    f_tx = dict(approved)
    cont = SF.container(f_tx[SF.STATEMENT_KEY])
    cont["statements"][0]["transcription_original"] = cont["statements"][0]["transcription_original"].replace(
        "10 मिनट", "दस मिनट")
    f_tx[SF.STATEMENT_KEY] = json.dumps(cont, ensure_ascii=False)
    v_tx = SF.statement_views(f_tx)[0]
    ok(v_tx["verification"] == SF.PENDING_REVIEW and any("transcription" in x for x in v_tx["approval_rejected"]),
       "S4 a changed transcription withdraws the approval: %s" % v_tx["approval_rejected"])
    # a REPLACED source document (another content hash) withdraws it
    case2["repo"]["documents"][HI_DOC]["src_hash"] = "sha-replaced"
    codes = {b["code"] for b in H2.generate(approved)["release"]["statement_blockers"]}
    ok({"STATEMENT_SOURCE_CHANGED", "STATEMENT_REVIEW_REQUIRED"} <= codes,
       "S4 a replaced source document withdraws the approval: %s" % sorted(codes))
    case2["repo"]["documents"][HI_DOC]["src_hash"] = "sha-" + HI_DOC
    ok(not H2.generate(approved)["release"]["statement_blockers"], "S4 ... restored, the approval holds again")
    # S5 hiding / deleting the section never satisfies the gate
    for label, extra in (("hidden", {"hidden_sections": ["3. REPORT NARRATIVE"]}),
                         ("deleted", {"deleted_fields": {"3. REPORT NARRATIVE": ["fire_eyewitness"]}})):
        err = finalize_error(H2, approved, **extra)
        ok(err.get("code") == "STATEMENT_REVIEW_REQUIRED"
           and any(b["code"] == "STATEMENT_SECTION_REMOVED" for b in err.get("statement_blockers") or []),
           "S5 a %s statement section blocks FINAL (STATEMENT_SECTION_REMOVED)" % label)
    # a word changed after the approval withdraws it (this edit persists in the case)
    changed = dict(approved, fire_eyewitness=approved["fire_eyewitness"].replace("Nobody", "No one"))
    rep_c = H2.generate(changed)
    ok("STATEMENT_REVIEW_REQUIRED" in {b["code"] for b in rep_c["release"]["statement_blockers"]},
       "S4 an edit after the approval withdraws it")
    err = finalize_error(H2, dict(approved, fire_eyewitness=""))
    ok(err.get("code") == "STATEMENT_REVIEW_REQUIRED"
       and any(b["code"] == "STATEMENT_SECTION_REMOVED" for b in err.get("statement_blockers") or []),
       "S5 an emptied statement section blocks FINAL (STATEMENT_SECTION_REMOVED)")
    ok(len(case2["router"].calls) == n2, "S12 approvals, generations and renders made zero provider calls")


# ═══ S6 / S7 English typed, bilingual, several makers, none ═══════════════════
def s6_s7():
    case = make_case((HI_DOC, EN_DOC, BI_DOC))
    H = run_case(case)
    handed = H.handed()
    cont = SF.container(handed.get(SF.STATEMENT_KEY))
    docs = [r["source_document"] for r in cont["statements"]]
    ok(sorted(docs) == sorted([HI_DOC, EN_DOC, BI_DOC]), "S7 three makers, three statements: %s" % docs)
    idx = {d: i for i, d in enumerate(docs)}
    views = {v["record"]["source_document"]: v for v in SF.statement_views(handed)}
    ok(views[EN_DOC]["verification"] == SF.AUTO_VERIFIED and not views[EN_DOC]["blockers"],
       "S6 a typed English statement read from digital text is verified word for word")
    ok(flat(handed.get(SF.text_key(idx[EN_DOC]))) == flat(EN_EXPECTED),
       "S6 the English statement is its own transcription (body + declaration)")
    ok(views[BI_DOC]["verification"] == SF.PENDING_REVIEW, "S7 a bilingual statement needs review")
    rep = H.generate(dict(handed))
    blocks = stmt_sec(rep)["blocks"]
    ok(len(blocks) == 3, "S7 one block per maker, never merged")
    docx, pdf = H.render(rep)
    for name, t in (("DOCX", FX.docx_text(docx)), ("PDF", FX.pdf_body_text(pdf))):
        q = quotes(t)
        ok(q == [flat(EN_EXPECTED)] and all(flat(body) in flat(t) for body in (HI_EXPECTED, EN_EXPECTED, BI_EN)),
           "S7 %s: only verified English is quoted; each full translation remains separate" % name)
        positions=[flat(t).find(flat(' '.join(b['quote']))) for b in blocks]
        ok(all(x>=0 for x in positions) and positions==sorted(positions),
           "S7 %s: every body remains intact and in record order" % name)
        ok(all(flat(b["label"]) in flat(t) for b in blocks),
           "S7 %s: each maker has a separate editorial label" % name)
        ft = flat(t)
        ok("Security Guard" in ft and "Qzz Singh, Driver" in ft and all('was obtained' not in x for b in blocks for x in b['intro']),
           "S7 %s: each block introduced with its own maker" % name)
        ok(ft.count(SF.DRAFT_NOTE) == 0 and SF.DRAFT_NOTE_EN not in ft
           and sorted(bool(b.get("draft")) for b in blocks) == [False, True, True],
           "S7 %s: verification modes remain distinct and translations still await review" % name)
    # FINAL waits for BOTH translations, not the verified one
    err = finalize_error(H, dict(handed))
    ok(err.get("code") == "STATEMENT_REVIEW_REQUIRED" and len(err.get("statement_blockers") or []) >= 2,
       "S7 FINAL waits for every maker's review")
    apprs = [approval_for(handed, idx[HI_DOC]), approval_for(handed, idx[BI_DOC])]
    ok(not finalize_error(H, reviewed(H, dict(handed, **{SF.APPROVAL_KEY: json.dumps(apprs)}))),
       "S7 both approvals (the English one verified) and the narrative review -> FINAL")
    # no statement at all: no section, no empty Quote / Unquote, no gate
    c0 = make_case(())
    H0 = run_case(c0)
    h0 = H0.handed()
    rep0 = H0.generate(dict(h0))
    d0, p0 = H0.render(rep0)
    ok(stmt_sec(rep0) is None and not rep0["release"]["statement_blockers"],
       "S7 no statement on record: no section, nothing to review")
    ok(all("Quote" not in flat(t).split() and "STATEMENT OF EYEWITNESS" not in flat(t)
           for t in (FX.docx_text(d0), FX.pdf_text(p0))), "S7 no fabricated / empty Quote ... Unquote")
    ok(any(c.get("stmt") for c in c0["router"].calls), "S7 the case was searched once for a statement")


# ═══ S8 incomplete and detected-but-not-transcribed ═══════════════════════════
def s8():
    case = make_case(router=Router(fail={(HI_DOC, 2)}))
    H = run_case(case)
    calls = [c for c in case["router"].calls if c.get("stmt")]
    ok(len(calls) == 4, "S8 the incomplete window is decomposed into its pages (1 + 3 requests): %d"
       % len(calls))
    handed = H.handed()
    rec = SF.container(handed[SF.STATEMENT_KEY])["statements"][0]
    ok(rec.get("completeness") == SF.INCOMPLETE and rec.get("missing_pages") == [2],
       "S8 the page never completed is MISSING, never 'ready'")
    paras = [x for x in rec["translation_english"].split("\n\n") if x.strip()]
    ok(paras == [HI_EN[0], "[source page 2 not transcribed]", HI_EN[2], HI_EN[3]],
       "S8 the hole is marked where the page stands: %s" % [p[:30] for p in paras])
    rep = H.generate(dict(handed))
    _b0 = stmt_sec(rep)["blocks"][0]
    note = " ".join(_b0.get("review_notes") or [])
    ok("page(s) 2" in note and "not the complete statement" in note and not _b0["note"],
       "S8 the specific completeness status is kept for review, never printed (narrative contract)")
    ok("STATEMENT_INCOMPLETE" in {b["code"] for b in rep["release"]["statement_blockers"]},
       "S8 FINAL waits for the complete statement")
    ok("9,74,135" not in json.dumps(stmt_sec(rep), ensure_ascii=False),
       "S8 nothing of the missing page is invented")
    # a statement the documents record but whose pages hold no readable text
    c2 = make_case((), detected_only=("qz-unreadable-statement.pdf",))
    H2 = run_case(c2)
    h2 = H2.handed()
    rep2 = H2.generate(dict(h2))
    sec2 = stmt_sec(rep2)
    ok(sec2 is not None and not sec2["blocks"][0]["quote"]
       and "not yet been transcribed" in " ".join(sec2["blocks"][0]["intro"]),
       "S8 detected but not transcribed: the section stays with its status, no empty quotation")
    ok("STATEMENT_NOT_TRANSCRIBED" in {b["code"] for b in rep2["release"]["statement_blockers"]},
       "S8 ... and FINAL waits for it")
    d2, p2 = H2.render(rep2)
    for name, t in (("DOCX", FX.docx_text(d2)), ("PDF", FX.pdf_text(p2))):
        ok(sec2['title'] in flat(t) and 'not yet been transcribed' in flat(t) and not quotes(t),
           "S8 %s: the section prints its status, never Quote ... Unquote" % name)
    # an explicit regeneration whose statement read comes back incomplete never
    # replaces the complete statement already on record
    c3 = make_case()
    H3 = run_case(c3)
    c3["router"].fail = {(HI_DOC, 2)}
    n3 = len(c3["router"].calls)
    R.prepare_report_narrative(H3.sid, regenerate=True, **H3.args())
    ok(len(c3["router"].calls) > n3, "S8 the explicit regeneration ran (billed by design)")
    h3 = H3.handed()
    rec3 = SF.container(h3[SF.STATEMENT_KEY])["statements"][0]
    ok(rec3.get("completeness") == SF.COMPLETE and flat(h3.get("fire_eyewitness")) == flat(HI_EXPECTED),
       "S8 an incomplete regeneration never replaces the complete statement on record")
    ok("STATEMENT_REGENERATION_KEPT" in str(h3.get("_coverage_notes") or ""),
       "S8 ... and every read names it to the surveyor")


# ═══ S9 the full-statement contract ═══════════════════════════════════════════
def s9():
    for mode, code in (("summary", "TRANSLATION_SHORTER_THAN_SOURCE"), ("duplicate", "DUPLICATED_SEGMENT"),
                       ("reorder", "REORDERED_SEGMENTS")):
        case = make_case(router=Router(mode=mode))
        H = run_case(case)
        handed = H.handed()
        recs = SF.container(handed[SF.STATEMENT_KEY])["statements"]
        found = [f["code"] for r in recs for f in (r.get("fidelity") or {}).get("structure") or []]
        ok(code in found, "S9 a %s answer is detected (%s): %s" % (mode, code, found))
        ok(all((r.get("fidelity") or {}).get("contract") == SF.FAIL for r in recs if r.get("fidelity")),
           "S9 ... the full-statement contract FAILS for it")
        rep = H.generate(dict(handed))
        ok("STATEMENT_REVIEW_REQUIRED" in {b["code"] for b in rep["release"]["statement_blockers"]},
           "S9 ... and it cannot be issued without the surveyor's review")
    # the summary names every headline fact and still fails
    s = ("On 04/10/2026 at about 5 PM a fire broke out in the godown, possibly due to a short circuit; "
         "the loss is about Rs. 9,74,135/-.")
    rec = {"source_language": "Hindi", "transcription_original": "\n\n".join(HI_PAGES.values()),
           "translation_english": s}
    ok([f["code"] for f in SF.structure_findings(rec, "\n".join(HI_PAGES.values()))]
       == ["TRANSLATION_SHORTER_THAN_SOURCE"], "S9 a summary naming every headline fact fails the contract")
    ok(not SF.structure_findings({"source_language": "Hindi", "translation_english": HI_EXPECTED,
                                  "transcription_original": "\n\n".join(
                                      g["original"] for p in (1, 2, 3) for g in HI_SEGMENTS[p]
                                      if g["kind"] in ("body", "declaration"))},
                                 "\n".join(HI_PAGES.values())),
       "S9 the approved translation passes it")
    # a summary-shaped answer is refused outright; presence is never lost
    case = make_case(router=Router(mode="refuse"))
    H = run_case(case)
    handed = H.handed()
    ok(not SF.container(handed.get(SF.STATEMENT_KEY))["statements"],
       "S9 an answer that opens like a summary is never stored as the statement")
    rep = H.generate(dict(handed))
    sec = stmt_sec(rep)
    ok(sec is not None and not sec["blocks"][0]["quote"]
       and "STATEMENT_NOT_TRANSCRIBED" in {b["code"] for b in rep["release"]["statement_blockers"]},
       "S9 ... the statement on record keeps its section with the not-transcribed status")


# ═══ S10 sanitizers, summaries elsewhere, stale summaries ═════════════════════
def s10():
    H, handed = STATE["H"], STATE["handed"]
    rep = STATE["rep"]
    quote = " ".join(stmt_sec(rep)["blocks"][0]["quote"])
    for tok in ("Rs. 9,74,135/-", "Qzz Kumar", "Qzz Traders", "04/10/2026", "101", "I did not see the fire start",
                "but I do not know for certain", "possibly caused", "I was told on the phone"):
        ok(tok in quote, "S10 the quotation keeps %r untouched (money / names / dates / negation / hearsay)" % tok)
    circ = handed.get("fire_circumstances") or ""
    ok(('According to the written statement on record' in circ or 'The insured reported' in circ or
        'The statement maker reported:' in circ) and 'told on the phone' in circ,
       "S10 Circumstances keep the ATTRIBUTED summary of the statement")
    ok("I declare that the above information" not in circ,
       "S10 a statement sentence copied word for word outside the quote is removed")
    ok(flat(handed["fire_eyewitness"]) == flat(HI_EXPECTED), "S10 the summary never replaces the quotation")
    views = SF.statement_views(handed)
    ok(views and not views[0]["stale_summaries"], "S10 the summaries were written from this text")
    edited = dict(handed, fire_eyewitness=handed["fire_eyewitness"].replace("about 10 minutes", "about 20 minutes"))
    pv = {"fire_eyewitness": {"source": "manual"}}
    ok(SF.statement_views(edited, pv)[0]["stale_summaries"],
       "S10 a statement edit marks the summaries written from it stale")
    rev = json.loads(R.compose_fire_ila({"raw_fields": R._apply_fmt(dict(edited)), "field_provenance": pv})
                     ["values"]["_statement_review"])
    ok(rev and rev[0].get("stale_summaries") is True, "S10 ... and the Builder is told")


# ═══ S11 the REAL Builder's statement review (AppTest) ════════════════════════
def s11():
    import requests

    class _Resp:
        status_code = 200
        content = b""
        headers = {}

        def __init__(self, data):
            self._d = data

        def raise_for_status(self):
            return None

        def json(self):
            return self._d

    def _route(method, url, **kw):
        path = url.split("/api", 1)[-1].split("?")[0]
        if path == "/health":
            return {"status": "ok", "llm_available": True, "mode": "cloud", "provider": "x",
                    "models": ["m"], "llm_failures": 0, "degraded": False}
        if path == "/credits":
            return {"budget_usd": 25, "spent_usd": 1, "left_usd": 24, "low": False, "exhausted": False,
                    "degraded": False, "llm_failures": 0}
        if path == "/workspaces":
            return {"workspaces": ["zqx_stmt_builder"]}
        if path == "/case/list":
            return {"cases": []}
        if path.startswith("/workspace/") and path.endswith("/files"):
            return {"files": [{"name": "qz-proprietor-statement.pdf", "indexed": True, "fields": 3}]}
        if path.startswith("/overrides/") and path.endswith("/clauses"):
            return {"candidates": [], "selections": []}
        if path.startswith("/overrides/"):
            return {"overrides": {}, "field_overrides": {}, "header_overrides": {}}
        if path.startswith("/photos"):
            return {"photos": []}
        return {}
    real = (requests.get, requests.post, requests.delete)
    requests.get = lambda url, **kw: _Resp(_route("GET", url, **kw))
    requests.post = lambda url, **kw: _Resp(_route("POST", url, **kw))
    requests.delete = lambda url, **kw: _Resp(_route("DELETE", url, **kw))
    try:
        from streamlit.testing.v1 import AppTest
        # a fresh case: what the Builder is handed, untouched by any earlier edit
        H3 = run_case(make_case())
        handed = H3.handed()
        at = AppTest.from_file(str(ROOT / "frontend" / "app.py"), default_timeout=180)
        at.session_state["session_id"] = "zqx_stmt_builder"
        for k, v in {"page": "report", "rb_step": 3, "rb_department": "Fire", "rb_report_type": "ILA",
                     "rb_sub_type": "Fire", "rb_prefetch_status": "ready",
                     "rb_fields": copy.deepcopy(handed)}.items():
            at.session_state[k] = v
        at.run()
        ok(not at.exception, "S11 the Fire Builder renders: %s" % [str(e.value)[:160] for e in at.exception])
        texts = {w.key: w for w in at.text_area}
        tw = texts.get("stmt_text_fire_eyewitness")
        ok(tw is not None and flat(tw.value) == flat(HI_EXPECTED),
           "S11 the review shows the complete English text, editable")
        ok(texts.get("stmt_orig_fire_eyewitness") is not None
           and "क्यूज़ेड" in texts["stmt_orig_fire_eyewitness"].value,
           "S11 ... beside the original transcription")
        ok(any("requires source verification" in str(w.value) for w in at.warning),
           "S11 the draft state is shown")
        who = next((w for w in at.text_input if w.key == "stmt_who_fire_eyewitness"), None)
        cb = next((w for w in at.checkbox if w.key == "stmt_ok_fire_eyewitness"), None)
        acc = next((w for w in at.checkbox if w.key == "stmt_acc_fire_eyewitness"), None)
        btn = next((b for b in at.button if "Approve this translation" in str(b.label)), None)
        ok(all(x is not None for x in (who, cb, acc, btn)),
           "S11 the explicit approval form (reviewer, comparison, unreadable passages)")
        ok(not json.loads(at.session_state["rb_fields"].get(SF.APPROVAL_KEY) or "[]"),
           "S11 opening / rendering the Builder approves nothing")
        who.set_value("QA Reviewer")
        cb.check()
        acc.check()
        btn.click()
        at.run()
        recs = json.loads(at.session_state["rb_fields"].get(SF.APPROVAL_KEY) or "[]")
        ok(len(recs) == 1 and recs[0].get("translation_sha") == SF.text_sha(handed["fire_eyewitness"])
           and recs[0].get("reviewed_by") == "QA Reviewer" and recs[0].get("accept_marked_unreadable"),
           "S11 Approve writes ONE review record bound to the text on screen")
        rep = H3.generate(dict(at.session_state["rb_fields"]))
        ok(not rep["release"]["statement_blockers"], "S11 the backend accepts the Builder's approval")
        tw = next(w for w in at.text_area if w.key == "stmt_text_fire_eyewitness")
        tw.set_value(handed["fire_eyewitness"].replace("Nobody", "No one"))
        at.run()
        ok(any("Earlier approval withdrawn" in str(c.value) for c in at.caption),
           "S11 an edit after the approval withdraws it on screen")
        rep2 = H3.generate(dict(at.session_state["rb_fields"],
                                        fire_eyewitness=handed["fire_eyewitness"].replace("Nobody", "No one")))
        ok("STATEMENT_REVIEW_REQUIRED" in {b["code"] for b in rep2["release"]["statement_blockers"]},
           "S11 ... and the backend agrees")
    except ImportError as e:                      # streamlit missing: say so, never pass
        ok(False, "S11 AppTest unavailable: %s" % e)
    finally:
        requests.get, requests.post, requests.delete = real


section("S1 / S2 / S3. A multi-page handwritten Hindi statement, end to end", s1_s3)
section("S4 / S5. Review workflow and the release gate", s4_s5)
section("S6 / S7. English typed, bilingual, several makers, none", s6_s7)
section("S8. Incomplete and not transcribed", s8)
section("S9. The full-statement contract", s9)
section("S10. Sanitizers, summaries elsewhere, stale summaries", s10)
section("S11. The real Builder's statement review", s11)
ok(FX.NET["calls"] == 0, "S12 zero network / provider calls")
print("\nfire ila statement contract: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
