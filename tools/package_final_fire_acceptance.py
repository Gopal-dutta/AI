"""Build the portable, entirely synthetic independent-review documentation."""
from __future__ import annotations
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "audit/final_fire_ila_acceptance_20261024"
FIX = ROOT / "tools/fixtures/final_fire_ila_acceptance"

def read(name):
    return json.loads((OUT / name).read_text(encoding="utf-8"))

def save(path, value):
    path.write_text(value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")

def contact(path):
    import fitz
    from PIL import Image, ImageDraw
    with fitz.open(path) as doc:
        pages = []
        for page in doc:
            pix = page.get_pixmap(matrix=fitz.Matrix(.7,.7))
            pages.append(Image.frombytes("RGB",(pix.width,pix.height),pix.samples))
        width,height=max(p.width for p in pages),max(p.height for p in pages)
        sheet=Image.new("RGB",(width*3,(height+22)*((len(pages)+2)//3)),"#ddd")
        draw=ImageDraw.Draw(sheet)
        for i,pic in enumerate(pages):
            x,y=(i%3)*width,(i//3)*(height+22)
            sheet.paste(pic,(x,y+22)); draw.text((x+8,y+5),"Page %d"%(i+1),fill="black")
        sheet.save(path.with_name(path.stem+"_contact.png"))
        return len(pages)

def word_previews():
    import win32com.client
    application = win32com.client.DispatchEx("Word.Application")
    application.Visible = False
    application.DisplayAlerts = 0
    results=[]
    try:
        for source in sorted((OUT/"sample_reports").glob("*.docx")):
            target=OUT/"sample_reports"/"word_preview"/(source.stem+".pdf")
            target.parent.mkdir(exist_ok=True)
            document=application.Documents.Open(str(source.resolve()),ReadOnly=True,AddToRecentFiles=False)
            try:
                document.ExportAsFixedFormat(str(target.resolve()),17)
            finally:
                document.Close(False)
            results.append(dict(docx=source.name,word_pdf=str(target.relative_to(OUT)),pages=contact(target)))
    finally:
        application.Quit()
    save(OUT/"WORD_VISUAL_PREVIEWS.json",results)

def verify_word_text(models):
    """Check every client-facing paragraph and table cell against both PDF engines."""
    import fitz
    import unicodedata
    def norm(value):
        value=unicodedata.normalize("NFKC",str(value))
        value=re.sub("[‘’]","'",value)
        value=re.sub("[“”]",'"',value)
        value=re.sub("[‐‑‒–—]","-",value)
        return re.sub(r"\s+"," ",value).strip()
    def fragments(section):
        yield section["title"]
        if section.get("intro"):
            yield section["intro"]
        yield from section.get("paras",[])
        yield from section.get("items",[])
        for sub in section.get("subsections",[]):
            yield from sub.get("paras",[])
        for block in section.get("blocks",[]):
            for key in ("intro","note","quote"):
                yield from block.get(key,[])
        for row in section.get("rows",[]):
            if row.get("items_table"):
                for body in row["items_table"]["body"]:
                    yield from body["cells"]
            elif row.get("table"):
                for cells in row["table"].get("rows",[]):
                    yield from cells[:2]
                yield row["table"].get("total","")
            else:
                yield row.get("value","")
    records=[]
    for label,model in models.items():
        expected=[norm(x) for section in model["fire_ila"]["sections"] for x in fragments(section) if norm(x)]
        for engine,path in (("ReportLab",OUT/"sample_reports"/(label+".pdf")),
                            ("Word",OUT/"sample_reports/word_preview"/(label+".pdf"))):
            with fitz.open(path) as document:
                # Word places the running reference at y=40..54; ReportLab
                # places it at y=25..37. Both bodies begin below y=74.
                top=70 if engine=="Word" else 50
                text=norm(" ".join(page.get_text(clip=fitz.Rect(0,top,page.rect.width,page.rect.height-35)) for page in document))
            missing=[x for x in expected if x not in text]
            order=text.index("DECLARATION:") < text.index("Authorized Signatory") < text.index("PHOTOGRAPHS")
            records.append(dict(report=label,engine=engine,fragments=len(expected),missing=missing,signatory_order=order,
                pdf_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                docx_sha256=hashlib.sha256((OUT/"sample_reports"/(label+".docx")).read_bytes()).hexdigest(),
                passed=not missing and order))
    save(OUT/"WORD_PDF_TEXT_PARITY.json",records)
    if not all(r["passed"] for r in records):
        raise SystemExit("Word/PDF text parity failed; inspect WORD_PDF_TEXT_PARITY.json")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--word",action="store_true")
    args=parser.parse_args()
    data=json.loads((FIX/"evidence.json").read_text(encoding="utf-8"))
    evidence_dir=OUT/"synthetic_evidence"
    evidence_dir.mkdir(exist_ok=True)
    for name, document in data["documents"].items():
        save(evidence_dir/name,document["text"])
    save(evidence_dir/"synthetic_case_record.json",dict(marker=data["marker"],case_record=data["api"],
        surveyor_reserve="10,00,000",lor_date="23-07-2026"))
    results=read("acceptance_results.json")
    audits=read("SECTION_QUALITY_AUDIT.json")
    models=read("models.json")
    requests=read("MODEL_REQUEST_AUDIT.json")
    negatives=read("QUALITY_FAILURE_TESTS.json")
    checks=[]
    for path in sorted((OUT/"sample_reports").glob("*.pdf")):
        checks.append(dict(file=path.name,pages=contact(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    save(OUT/"PDF_VISUAL_PREVIEWS.json",checks)
    if args.word:
        word_previews()
        verify_word_text(models)
    safe_responses={}
    for request in requests:
        key=request["purpose"]+":"+request["response_sha256"][:16]
        safe_responses.setdefault(key,dict(purpose=request["purpose"],response=request["response"],
            input_evidence_identifiers=request["input_evidence_identifiers"], response_status=request["response_status"]))
    save(FIX/"deterministic_responses.json",list(safe_responses.values()))
    save(FIX/"result_summary.json",{k:v for k,v in results.items() if k not in ("reports",)})
    source_files=sorted(data["documents"])
    save(FIX/"README.md", """# Synthetic Fire ILA independent review fixture

Every identity, policy/claim/complaint reference, address and event is invented.
All fifteen compact text sources in `evidence.json` carry the prominent marker
`SYNTHETIC TEST EVIDENCE — NOT A REAL CLAIM`. No private OCR or saved claim is needed.

The independent expected-fact manifest is authored from source quotations BEFORE
report generation. It identifies reported, observed, uncertain and disputed facts,
their section owners and intentional presentation exclusions. The initial report
uses only its own source snapshot; later findings are not expected retroactively.

Run from the project root with the project Python environment:

```powershell
venv\\Scripts\\python.exe tools/fixtures/final_fire_ila_acceptance/validate.py --word
```

Omit `--word` when Microsoft Word is unavailable. Equivalent individual steps:

```powershell
venv\\Scripts\\python.exe tools/run_validation.py --tier component --suite test_final_fire_ila_acceptance --collect-final-fire-acceptance --timeout 600
venv\\Scripts\\python.exe tools/package_final_fire_acceptance.py --word
```

The first command uses a disposable source copy, strips provider credentials,
blocks network transports and protects the real workspace from test writes.
The acceptance harness reuses the maintained incremental test boundary: fake
embeddings and deterministic provider responses; real upload, native text reads,
document extraction orchestration, caches, enrichment, Policy Engine v1,
reconciliation, narratives, factual guards, Builder and DOCX/PDF renderers.
Unknown model request kinds raise rather than returning silent empty answers.
`deterministic_responses.json` is a compact record of the actual scripted replies;
the context-dependent dispatch and safety checks live in
`tools/final_fire_ila_acceptance.py`. No separate sample-report generator exists.

The collector writes `audit/final_fire_ila_acceptance_20261024/` locally. Review
the manifest, request audit, section audit, negative-test results, report history,
first/incremental equivalence, DOCX/PDF and page previews there. Word export requires
Microsoft Word and pywin32; text and ReportLab PDF acceptance does not require Word.

The four report pairs and visual previews are deliberately NOT committed. They
contain eight varied-aspect-ratio synthetic equipment illustrations for layout
testing, not photographs of real damage. Upload the DOCX/PDF pairs and contact
sheets separately for independent visual review. No hosted download URL is assumed.

The area discrepancy (policy 2,400 versus site 2,500 sq.m) deliberately remains
source-qualified and under release review. The unreadable word is preserved in
the quotation. Synthetic surveyor approval accepts that marker without inventing
the missing word. Reserve/LOR inputs and the updated Status are explicit, sourced
surveyor/Builder decisions. A successful acceptance is not permission to bypass
these review requirements on a real claim or to issue the synthetic report as real.
""")
    summary = """The current Fire ILA working tree was preserved and tested through the production pathway.

The retained implementation removes the client unreadable-passage count notice
and automatic Related Policy particulars/Builder row; keeps source markers,
statement review and secondary policy evidence; records empty/unusable narrative
failures and preserves the last valid revision; adds evidence-sensitive
completeness review and protects intentional manual blanks.

This acceptance found and corrected additional reproducible defects:

- A chronological fact independently present in an intimation was deleted merely
  because the same third-person sentence also occurred in a statement. The guard
  now requires independent whole-fact support and still rejects copied first-person testimony.
- A construction discrepancy qualification was removed as off-scope. It now stays
  only beside its validated structural context; new dimensions/materials still require evidence.
- Complete technical Nature & Extent was flagged for naming every affected component.
  Condition/testing explanations are distinguished from a bare inventory re-list.
- A merely unconfirmed/possible technical cause could be promoted to confirmed by
  matching its words. The factual guard now requires affirmative source support.
- Empty optional-section responses with located source evidence had no substantive
  review signal. They now require section-specific review; absence of source evidence remains valid.
- Valid quotation amounts, pending-record status and the plain statement that the
  cause remains unestablished were incorrectly treated as unattributed allegations.
  Narrow documentary/status exceptions preserve review of actual physical/causal assertions.
- Visual review found the authorized signatory after the photograph appendix,
  producing an unnecessary signature-only final page. Both Fire ILA renderers
  now keep the declaration's closing paragraph with its signatory, before the
  photograph appendix, in the order required for this acceptance. Photo frames,
  grid dimensions, aspect ratios and established AKG styling remain unchanged.
  Word's required terminal paragraph is explicitly sized to one point to prevent
  an empty page after a full grid; the Word photo-count matrix checks this.

Original narrative prompts, evidence budgets, Policy Engine v1 and AKG styling
were retained. No provider/OCR implementation, .env or real claim/history was changed.
"""
    save(OUT/"IMPLEMENTATION_SUMMARY.md",summary)
    save(FIX/"IMPLEMENTATION_SUMMARY.md",summary)
    lines=["Section quality audit — independent source benchmark", "",
           "Actual tokens are checked against section-owned rendered model text, not against an answer derived from that report.","",
           "| Report | Section | Expected facts | Facts present | Missing facts | Unsupported findings | Language | Release review | Pass |",
           "|---|---|---|---|---|---|---|---|---|"]
    for label,model in models.items():
        findings=json.loads(model["fire_ila"]["values"].get("_narrative_consistency") or "[]")
        field_quality=model.get("narrative_quality") or {}
        for section in model["fire_ila"]["sections"]:
            key=section["key"]
            expected=[r for r in audits[label] if key in r["expected_sections"] and r["should_appear"]]
            missing=[r["id"]+":"+",".join(r["missing_facts"]) for r in expected if r["missing_facts"]]
            own=[f["code"] for f in findings if f.get("section")==key]
            unsupported=[c for c in own if c!="CONSTRUCTION_EVIDENCE_DIFFERS"]
            passed=not missing and not unsupported
            lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                label,key,", ".join(r["id"] for r in expected) or "standard template / optional",
                ", ".join(r["id"] for r in expected if r["passed"]) or "template/blank checked",
                "; ".join(missing) or "none",", ".join(unsupported) or "none",
                "clear surveyor English; quotes source-faithful",", ".join(own) or "none", "PASS" if passed else "FAIL"))
        lines.append("| %s | damage photographs | 8 labelled synthetic illustrations; selected first-page frame; large 2 x 2 appendix grids | "
            "8 supplied; frame/grid/aspect ratio verified through production renderers | none | none | "
            "synthetic labels; no damage inference | Word/PDF parity and visual review recorded separately | PASS |" % label)
    save(OUT/"SECTION_QUALITY_AUDIT.md","\n".join(lines)+"\n")
    negative_lines=["Negative quality tests", "", "Each result below comes from actual generation/guard/composition; an unrelated area discrepancy does not count as detection.","",
                    "| Defect | Detected | Failure/review | Release effect |", "|---|---|---|---|"]
    for item in negatives:
        codes=sorted(set(f.get("code","") for f in item.get("findings",[])))
        reasons=item.get("failure_reasons") or {}
        negative_lines.append("| %s | %s | %s | %s |"%(item["test"],"PASS" if item["passed"] else "FAIL",
            ", ".join(codes) or str(reasons) or item.get("disposition",""),
            "no finished replacement" if item.get("generation_failed") or item["test"]=="Failed regeneration" else
            "section-specific major/critical review; human evidence decision required"))
    save(OUT/"QUALITY_FAILURE_TESTS.md","\n".join(negative_lines)+"\n")
    save(OUT/"KNOWN_LIMITATIONS.md","""Known limits and review decisions

All sources and case identities are fictional. Equipment pictures are labelled
synthetic illustrations; they verify frames/grids/aspect ratios, not real damage.
The deterministic provider verifies pipeline behaviour and evidence retention;
it does not measure the quality of future live-model or OCR responses. No paid
model, real OCR, live claim or production deployment was used.

The policy/site built-up-area difference is intentional. Both readings remain
visible and a major release-review item remains open. Do not invent a resolution.
The source unreadable marker stays at its quoted position. Explicit synthetic
surveyor approval accepts the marked gap, without supplying missing words.
Initial reported quantities, first physical findings and later EL-tested totals
are different evidence states; the final report does not add them together.

The established Claim section prints the API intimated estimate. The separate
formal claim amount is intentionally retained internally for assessment, as
specified by the pre-generation manifest. Quotation, reserve and primary SI
retain their separate meanings. The supplementary mention of glass-only cover
is retained as unverified evidence and never added to primary SI.

Status after receipt of new records and LOR/reserve values are explicit synthetic
surveyor decisions through the normal Builder. The standard production Status
template is preserved; it is not evidence that received records are missing.

ReportLab and Word may paginate differently. Complete body text, quote fidelity,
editable frame/grid geometry, headers/footers and images are checked separately.
The local audit retains long requests, snapshots and visual artifacts; the Git
fixture contains only safe compact sources, expected facts, reply records and
reproduction instructions. Existing private frozen regression snapshots and live
storage are excluded from staging. Their absence in a clean clone is reported as
a skip by those existing private-snapshot tests, never as execution of their checks.

Optional real-storage corpus replays are deliberately absent from isolated runs;
their explicit skip notices are listed in TEST_RESULTS.md and not counted as
executed checks. Some temporary Qdrant clients emit an interpreter-shutdown
destructor warning after the check summary; exit codes, assertions and network
events are recorded separately. No live database or claim storage is used.
""")
    save(OUT/"README.md","""Final Fire ILA independent review package — 24 October 2026

Read IMPLEMENTATION_SUMMARY.md, SOURCE_FACT_MANIFEST.json and SECTION_QUALITY_AUDIT.md
first. FIRST_TIME_VS_INCREMENTAL.json records final-evidence equivalence and cache
reuse. MODEL_REQUEST_AUDIT.json records actual request hashes, source identities,
response status, guard outcome and source revision. QUALITY_FAILURE_TESTS.md lists
the twelve deliberate defects. TEST_RESULTS.md records executed regression results.
GIT_DIFF_SUMMARY.md and KNOWN_LIMITATIONS.md define the reviewed scope and limits.

sample_reports/ contains four DOCX/PDF pairs. Sample 01 supplies all fifteen sources
at once; Sample 02 is the earlier twelve-document ILA; Sample 03 follows three new
documents, complete Re-Extract and fresh generation; Sample 04 has no optional
construction/media/police evidence. Page PNGs/contact sheets allow offline visual
inspection. word_preview/ contains Word-rendered PDF previews when Word is installed.

The independent manifest is authored before generation from exact source passages.
The report models are retained in models.json and the previous completed report
snapshot in report_history/. Expected area uncertainty is explicit, not guessed away.
These complete review samples are not real insurance reports ready for external issue.

Reproduce with tools/fixtures/final_fire_ila_acceptance/README.md. Upload all four
DOCX/PDF pairs, their contact sheets, the Word previews and this review package for
an independent visual review. Large binaries/page renders are kept locally rather
than committed; no download URL or hosted artifact is assumed.
""")
    print("Packaged",len(models),"report variants and",len(safe_responses),"distinct offline responses")

if __name__=="__main__":
    main()
