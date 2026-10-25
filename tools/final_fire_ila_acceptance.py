"""Reproducible synthetic acceptance using the REAL upload-to-report pathway.

Run via tools/run_validation.py --suite test_final_fire_ila_acceptance.
Only providers/embeddings and the background scheduling boundary are faked by
the maintained incremental fixture. Ingestion, text reads, caches, extraction
orchestration, reconciliation, narratives, guards, Builder and renderers are real.
"""
from __future__ import annotations
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")]
import _incremental_fixture as IF
from backend.rag import doc_repo as DR, repo_narrative as RN, statement_fidelity as SF
from backend.rag import fire_sections as FS, fire_evidence as FE, narrative_quality as NQ
from backend.rag import narrative_guard as NG
from backend.api import report as R
from backend.rag import ingestion as ING

FIX = ROOT / "tools/fixtures/final_fire_ila_acceptance"
OUT = ROOT / "audit/final_fire_ila_acceptance_20261024"
DATA = json.loads((FIX / "evidence.json").read_text(encoding="utf-8"))
CHECKS, FAILS, REQUESTS, GENERATED, NEGATIVES = 0, [], [], {}, []

def check(value, detail):
    global CHECKS
    CHECKS += 1
    if not value:
        FAILS.append(detail)
        print("FAIL", detail, flush=True)

def norm(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()

def write(name, value):
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


class Provider:
    """Context-dependent offline responses; unknown requests raise immediately."""
    def __init__(self):
        self.phase, self.calls, self.mode = "setup", [], None

    def complete(self, prompt, **kwargs):
        return self.cached_complete(prompt, **kwargs)

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kwargs):
        p, context = str(prompt), str(cache_context or "")
        seen = p + "\n" + context
        docs = sorted(set(re.findall(r"===== DOCUMENT: (.+?) \(TYPE:", seen)))
        docs = sorted(set(docs + [n for n in DATA["documents"] if n in seen]))
        late = "latest verified total is 12 Nos" in seen
        kind, answer = None, None
        def present(name):
            return name in seen
        if "Split the text into SEGMENTS" in p or "TRANSCRIBE the written STATEMENT" in p:
            kind = "statement"
            names = [n for n,d in DATA["documents"].items() if d["type"] == "STATEMENT" and n in seen]
            records = []
            for name in names:
                body = DATA["documents"][name]["text"].split("\n", 2)[2]
                role = DATA["documents"][name]["fields"]["statement_by"]
                heading = "Statement of " + role
                records.append(dict(source_document=name, source_pages="1", maker_name="", maker_role=role,
                    speaker_role=role, statement_date="", source_language="English", confidence="medium" if "[illegible]" in body else "high",
                    transcription_original=body, translation_english=body,
                    unreadable_spans=["[illegible]"] if "[illegible]" in body else [], segments=[
                        dict(page=1, kind="letterhead", original=DATA["marker"], english=DATA["marker"], unclear=[]),
                        dict(page=1, kind="heading", original=heading, english=heading, unclear=[]),
                        dict(page=1, kind="body", original=body, english=body,
                             unclear=["[illegible]"] if "[illegible]" in body else [])]))
            answer = dict(found=bool(records), statements=records, pages_without_statement_text=[])
        elif p.startswith(("Read the WHOLE policy schedule", "Read the policy schedule")):
            kind, answer = "policy_read", DATA["policy_structure"]
            if "its upload file name is '03-Endorsement.txt'" in p:
                answer = dict(facts={"policy_no": DATA["policy"]}, sum_insured_rows=[], excess=[],
                              endorsements=[{"name": "Rooftop solar inclusion", "text": "Included within the existing P&M SI; no additional SI"}])
        elif "You are re-checking which rows" in p:
            kind = "policy_relevance"
            ids = re.findall(r"(?m)^\s*([a-z_]+:\d+)\s*::", p)
            docs = docs or ["policy_row:" + row_id for row_id in ids]
            answer = {"rows": [dict(id=i, applies_to_loss=True, relevance="Fire loss at the scheduled premises; retain the scheduled property and fire excess") for i in ids]}
            if not ids:
                raise AssertionError("Policy relevance request supplied no row identifiers")
        elif p.startswith("Write 'About the Insured'"):
            kind = "about_the_insured"
            assert "processes and packs grain products" in seen
            answer = DATA["insured"] + " operates an agro processing and grain packing unit at " + DATA["place"] + "."
        elif "FIRE REPORT FACTS" in p:
            kind = "fire_semantic"
            answer = dict(affected_premises="affected rooftop inverter room", actual_premises_use="being used as an agro processing unit",
                insured_business_short="agro processing unit", loss_nature="fire damage", occupancy_conforms="yes",
                property_match=dict(insured_category="", damaged_items="", comes_under_definition="", excluded_items=""))
        elif "'CONSTRUCTION' section" in p:
            kind = FS.CONSTRUCTION_KEY
            facts = []
            def cf(document, quote, attribute, value, basis="documentary", status="present"):
                assert quote in seen, (kind, quote)
                facts.append(dict(document=document, page=1, quote=quote, attribute=attribute, value=value, basis=basis, status=status))
            cf("02-Policy.txt", "Built-up area: 2,400 sq. m", "area_built_up", "2,400 sq. m")
            cf("09-Construction.txt", "Measured built-up area: 2,500 sq. m", "area_built_up", "2,500 sq. m")
            cf("05-JIR first.txt", "G+1 RCC framed building with a GI sheet roof", "floors", "G+1", "survey_observation")
            cf("05-JIR first.txt", "GI sheet roof over the rear shed on steel trusses", "roof", "GI sheet roof on steel trusses", "survey_observation")
            cf("05-JIR first.txt", "No kutcha or temporary structures were observed in the premises", "temporary_structure",
               "No kutcha or temporary structures", "survey_observation", "absent")
            if late:
                cf("06-JIR second.txt", "GI sheet roof over the rear shed on steel trusses was confirmed", "roof",
                   "GI sheet roof on steel trusses", "survey_observation")
            answer = dict(facts=facts, paragraphs=[
                "During our survey, the premises were observed as a G+1 RCC framed building with a GI sheet roof over the rear shed on steel trusses. "
                "No kutcha or temporary structures were observed in the premises.",
                "The policy schedule records a built-up area of 2,400 sq. m, while the site construction record gives 2,500 sq. m. "
                "The difference requires verification. The plot area is not treated as built-up area."])
        elif "'NEWSPAPER CUTTING / POLICE REPORT' section" in p:
            kind = FS.NEWS_KEY
            records, paragraphs = [], []
            if present("12-Newspaper.txt"):
                records.append(dict(type="media", document="12-Newspaper.txt", page=1,
                    quote="Fictional Veyra Chronicle, test edition, dated 22-07-2026", publication="Fictional Veyra Chronicle",
                    published_date="22-07-2026", reported_incident_date="20-07-2026", insured_premises_named="no"))
                paragraphs.append("The Fictional Veyra Chronicle dated 22-07-2026 reports a fire on 20-07-2026 at an agro processing unit "
                                  "in Veyra Test Industrial Estate. The article does not name the insured and does not establish a technical cause.")
            if present("13-Police record.txt"):
                records.append(dict(type="police", document="13-Police record.txt", page=1, quote="Complaint/GD No: SYN/GD/TEST/022",
                    record_type="Complaint/GD entry", reference_no="SYN/GD/TEST/022", police_station="Fictional Veyra Test Police Station",
                    registration_date="22-07-2026", reported_incident_date="20-07-2026", investigation_status="Inquiry remains pending"))
                paragraphs.append("The complaint was registered at Fictional Veyra Test Police Station under GD No. SYN/GD/TEST/022 on "
                                  "22-07-2026. It records the reported fire on 20-07-2026. Inquiry remains pending.")
            elif "Police complaint reference SYN/GD/TEST/022" in seen:
                records.append(dict(type="police", document="05-JIR first.txt", page=1,
                    quote="Police complaint reference SYN/GD/TEST/022 was mentioned by the insured; its copy was requested",
                    embedded="quoted in another document", record_type="reported complaint reference",
                    reference_no="SYN/GD/TEST/022"))
                paragraphs.append("During the first inspection, the insured mentioned police complaint reference SYN/GD/TEST/022. "
                                  "A copy of the complaint was requested.")
            answer = dict(records=records, paragraphs=paragraphs)
        elif "CIRCUMSTANCES OF LOSS" in p and "Write the" in p:
            kind = "fire_circumstances"
            assert "fire tender arrived at 3:01 PM" in seen
            answer = ("The insured reported a fire on 20-07-2026 at " + DATA["place"] + ". At about 2:30 PM the security guard "
                "first noticed smoke from the rooftop inverter room. He informed the plant manager at 2:35 PM. "
                "The manager isolated the main breaker and called the fire brigade at 2:42 PM.\n\n"
                "The fire tender arrived at 3:01 PM and the fire was extinguished by 3:35 PM. "
                "The exact cause of the fire remains to be established.")
            if late:
                answer += " The inverter was subsequently dismantled for inspection, and the insured ordered a replacement inverter."
        elif "NATURE & EXTENT OF DAMAGE" in p and "Write the" in p:
            kind = "fire_nature_extent"
            if late:
                answer = ("The 50 kW solar inverter was burnt externally. After dismantling, its IGBT power module and DC capacitor bank "
                    "were found burnt internally. The latest verified total is 12 Nos solar PV modules of 540 Wp each. "
                    "The modules had cracked glass and burn marks, with four additional modules having micro-cracks identified by EL testing. "
                    "The insured's initial reported figure of 10 modules was subject to physical verification. "
                    "A replacement inverter has been ordered. Its installation and commissioning remain pending. "
                    "The damaged inverter and modules were preserved as salvage.")
            else:
                answer = ("The 50 kW solar inverter was burnt externally, and 8 Nos solar PV modules of 540 Wp each had cracked glass "
                    "and burn marks. The insured initially reported 10 affected modules, subject to physical verification. "
                    "The inverter had not been dismantled and its internal condition could not be verified. Further testing is pending.")
        elif "OBSERVATIONS & FINDINGS" in p and "Write the" in p:
            kind = "fire_observations"
            intro = "During our first visit" if late else "During our survey"
            lines = [intro + " on 25-07-2026, we inspected the inverter room and observed external burning of the inverter "
                     "and damage to 8 Nos solar PV modules. The internal condition could not then be verified because the inverter had not been dismantled."]
            if late:
                assert "06-08-2026" in p, "Second visit evidence missing from actual observation prompt"
                lines.append("During our second visit on 06-08-2026, the inverter was dismantled in our presence. Its IGBT power module and DC "
                    "capacitor bank were burnt internally. EL testing confirmed four additional micro-cracked modules, giving a total of 12 damaged modules.")
            lines.extend(["The walls of the inverter room carried soot.",
                "The AC distribution board and earthing were found intact, as recorded in the technical inspection report.",
                "The repair quotation dated 28-07-2026 totals Rs. 14,20,000. The scope remains subject to technical verification."])
            if late:
                lines.append("The replacement inverter has been ordered, but installation and commissioning remain pending. The damaged property was preserved as salvage.")
            if present("15-Supplementary correspondence.txt"):
                lines.append("The police complaint copy and newspaper clipping have been submitted. Purchase records and the final OEM cause report remain awaited.")
            answer = "\n".join("- " + x for x in lines)
        elif "'CAUSE OF LOSS' for the POLICY PURVIEW" in p:
            kind = "fire_pp_cause"
            answer = ("The insured reported a fire in the rooftop inverter room. The technical report states that an electrical fault is one possible "
                      "explanation, subject to further testing. The exact cause has not been established. "
                      "The technical workshop reported that a short circuit has not been confirmed.")
        else:
            named = re.search(r"its upload file name is '([^']+)'", p) or re.search(r"text of '([^']+)'", p)
            if named and named.group(1) in DATA["documents"]:
                name = named.group(1)
                kind, answer = "extract:" + name, DATA["documents"][name]["fields"]
                assert DATA["marker"] in p, "Extraction must receive the actual marked source text"
            elif p.startswith(("Extract specifics from documents", "Extract one report field")):
                kind, answer = "legacy_extraction", {"about_the_insured": DATA["insured"] + " operates an agro processing and grain packing unit."}
            else:
                raise AssertionError("UNKNOWN OFFLINE REQUEST: " + p[:180])
        if self.mode and kind == self.mode[0]:
            answer = self.mode[1]
        raw = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        self.calls.append(kind)
        REQUESTS.append(dict(phase=self.phase, purpose=kind, section=kind if not kind.startswith("extract:") else None,
            input_evidence_identifiers=docs or ([kind.split(":",1)[1]] if kind.startswith("extract:") else []),
            prompt_sha256=hashlib.sha256(p.encode()).hexdigest(), context_sha256=hashlib.sha256(context.encode()).hexdigest(),
            response_sha256=hashlib.sha256(raw.encode()).hexdigest(), response=raw, response_status="empty" if not raw.strip() else "returned",
            max_tokens=max_tokens, guard_result="pending" if kind.startswith("fire_") or kind in ("statement","about_the_insured") else "not_a_narrative",
            source_revision=None))
        return raw


PROVIDER = Provider()
IF.ROUTER = PROVIDER
IF.RT.get_router = lambda *a, **k: PROVIDER
IF.API = DATA["api"]
IF.DOCS = {n:d["text"] for n,d in DATA["documents"].items()}
ORIGINAL_GENERATE = RN.generate_narrative

def traced_generate(*args, **kwargs):
    before = len(REQUESTS)
    result = ORIGINAL_GENERATE(*args, **kwargs)
    for request in REQUESTS[before:]:
        k = request["purpose"]
        if k == "statement":
            views=SF.statement_views(result.get("fields",{}))
            request["guard_result"]={"stage":"generation before report composition",
                "views":[{name:view.get(name) for name in ("key","content","verification","draft","blockers")} for view in views],
                "report_generation_failed":result.get("failed",[])}
        if k in RN.FIRE_NARRATIVE_KEYS or k == "about_the_insured":
            request["guard_result"] = {"failed": k in result.get("failed", []),
                "reason": result.get("failure_reasons", {}).get(k),
                "active_text_sha256": hashlib.sha256(str(result.get("fields", {}).get(k, "")).encode()).hexdigest()}
            if k in FS.SECTION_KEYS:
                request["guard_result"]["section_record_status"] = FS.load(result.get("fields", {}).get(FS.FACTS_KEY[k])).get("status")
    return result

RN.generate_narrative = traced_generate


def sources(optional=True):
    result = {n:d["text"] for n,d in DATA["documents"].items()}
    if not optional:
        for n in ("09-Construction.txt", "12-Newspaper.txt", "13-Police record.txt", "15-Supplementary correspondence.txt"):
            result.pop(n)
        result["02-Policy.txt"] = re.sub(r"Construction:.*?Built-up area: 2,400 sq\. m\n", "", result["02-Policy.txt"], flags=re.S)
        result["05-JIR first.txt"] = result["05-JIR first.txt"].replace(
            "During our survey, the premises were observed as a G+1 RCC framed building with a GI sheet roof over the rear shed on steel trusses. "
            "No kutcha or temporary structures were observed in the premises.", "")
        result["05-JIR first.txt"] = result["05-JIR first.txt"].split("Police complaint reference")[0]
        result["06-JIR second.txt"] = result["06-JIR second.txt"].replace("The GI sheet roof over the rear shed on steel trusses was confirmed.", "")
    return result


def photos():
    from PIL import Image, ImageDraw, ImageFont
    paths = []
    for i, size in enumerate(((1000,650), (650,1000), (1200,700), (700,1100), (1100,700), (800,800), (1400,700), (700,1200))):
        pic = Image.new("RGB", size, "#e4e8ed")
        draw = ImageDraw.Draw(pic)
        draw.rectangle((size[0]*.15,size[1]*.2,size[0]*.85,size[1]*.75), fill="#64748b", outline="black", width=7)
        draw.line((size[0]*.2,size[1]*.3,size[0]*.7,size[1]*.6,size[0]*.35,size[1]*.7), fill="#a33322", width=18)
        try:
            label_font=ImageFont.truetype("arialbd.ttf",max(16,min(size)//26))
        except OSError:
            try:
                label_font=ImageFont.truetype("DejaVuSans-Bold.ttf",max(16,min(size)//26))
            except OSError:
                label_font=ImageFont.load_default()
        draw.rectangle((0,0,size[0],72),fill="#ffe08a")
        draw.text((20,20), "SYNTHETIC TEST IMAGE - NOT A REAL CLAIM", fill="black",font=label_font)
        draw.text((20,size[1]-50), "Fixture %02d: inverter / PV module illustration" % (i+1), fill="black")
        path = IF.BASE / ("synthetic_photo_%02d.jpg" % (i+1))
        pic.save(path)
        paths.append(str(path))
    return paths


def generate(sid, label, manual=None):
    pf = IF.read(sid)
    handed = copy.deepcopy(pf["fields"])
    # Explicitly attributed synthetic surveyor decisions, not model-generated facts.
    handed["fire_provision_amount"] = "10,00,000"
    handed["lor_date"] = "23-07-2026"
    if "15-Supplementary correspondence.txt" in DR.load_repo(sid)["documents"]:
        handed["fire_status"] = ("The List of preliminary required documents was issued by email on 23-07-2026. "
            "The police complaint copy and newspaper clipping have been submitted. Purchase records and the final OEM cause report remain awaited.")
    for i, record in enumerate(SF.container(handed.get(SF.STATEMENT_KEY))["statements"]):
        approvals = json.loads(handed.get(SF.APPROVAL_KEY) or "[]")
        approvals.append(SF.make_approval(record, handed.get(SF.text_key(i), record.get("translation_english", "")),
            "Synthetic acceptance reviewer", "2026-10-24T12:00:00", accept_marked_unreadable=True))
        handed[SF.APPROVAL_KEY] = json.dumps(approvals)
    if manual:
        handed.update(manual)
    req = R.ReportRequest(session_id=sid, manual_fields=handed, photo_paths=PHOTOS,
                          header_overrides={"page1_photo": PHOTOS[0], "regarding": DATA["marker"]}, **IF.ARGS)
    report = R._generate_report_impl(req)["report"]
    d = R._render_docx(copy.deepcopy(report), sid)
    p = R._render_pdf(copy.deepcopy(report), sid)
    folder = OUT / "sample_reports"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(d, folder / (label + ".docx"))
    shutil.copy2(p, folder / (label + ".pdf"))
    model = report["fire_ila"]
    values = {s["key"]: IF.section(model, s["key"]) for s in model["sections"]}
    raw = report["raw_fields"]
    for r in REQUESTS:
        if r["phase"] == PROVIDER.phase and r["source_revision"] is None:
            r["source_revision"] = raw.get("source_revision")
        if r["phase"] == PROVIDER.phase and r["purpose"] == "statement":
            r["guard_result"] = {"statement_review":json.loads(model["values"].get("_statement_review") or "{}"),
                "stage":"composed report with explicit synthetic surveyor approvals"}
        if r["phase"] == PROVIDER.phase and r["purpose"] == "about_the_insured" and r["guard_result"] == "pending":
            r["guard_result"] = {"stage":"report_composition",
                "active_text_sha256":hashlib.sha256(str(raw.get("about_the_insured", "")).encode()).hexdigest(),
                "removals":[x for x in json.loads(raw.get(NG.REMOVED_KEY) or "[]") if x.get("section")=="about_the_insured"]}
    source_texts = {n: (Path(ING.session_upload_dir(sid)) / n).read_text(encoding="utf-8")
                    for n in DR.load_repo(sid)["documents"]}
    GENERATED[label] = dict(sid=sid, report=report, sections=values, source_texts=source_texts,
                           docx=str(folder / (label+".docx")), pdf=str(folder / (label+".pdf")))
    return GENERATED[label]


def start(sid, names, contents, phase):
    PROVIDER.phase = phase
    IF.write_api(sid)
    up = IF.upload(sid, names, contents)
    check(len(up.get("files", [])) == len(names), phase + ": every source ingested")
    records = ING.document_records(sid)
    check(all(records.get(n, {}).get("status") == "indexed" for n in names), phase + ": every source indexed")
    IF.prepare(sid)
    check(bool(IF.read(sid)["fields"].get(R.NARRATIVE_ASSET_KEY)), phase + ": narrative completed")


def audit_manifest(sample, optional=True, late=True):
    results = []
    active = sample["source_texts"]
    for fact in DATA["manifest"]:
        applicable = (fact["source_text"] in active.get(fact["source_document"], "") or fact["category"] == "api_authority")
        if fact.get("stages") and ("final" if late else "initial") not in fact["stages"]:
            applicable = False
        if not applicable:
            continue
        text = " ".join(sample["sections"].get(k, "") for k in fact["expected_sections"])
        missing = [token for token in fact["expected_tokens"] if norm(token).casefold() not in norm(text).casefold()]
        passed = not missing if fact["should_appear"] else True
        results.append(dict(fact, actual_facts_present=[t for t in fact["expected_tokens"] if t not in missing], missing_facts=missing,
                            passed=passed, language_quality="professional surveyor English; source quotations retained"))
        check(passed, sample["sid"] + ": source fact " + fact["id"] + " missing " + repr(missing))
    return results


def check_render(sample):
    from docx import Document
    import fitz
    model = sample["report"]["fire_ila"]
    titles = [s["title"] for s in model["sections"]]
    check([s["key"] for s in model["sections"]] == list(R.FIRE_SECTION_ORDER) + ["declaration"], "required model section order")
    dt = IF.FX.docx_text(sample["docx"])
    pt = IF.FX.pdf_text(sample["pdf"])
    for kind, text in (("docx",dt),("pdf",pt)):
        flat = norm(text)
        at = 0
        for title in titles:
            found = flat.find(norm(title), at)
            check(found >= 0, sample["sid"] + ": " + kind + " heading order " + title)
            if found >= 0:
                at = found + len(norm(title))
        check("RELATED POLICY" not in text, kind + ": no unwanted policy row")
        check("passage(s) of the source" not in text, kind + ": no unreadable count notice")
        check("[illegible]" in text, kind + ": actual uncertainty marker retained")
        check(flat.index("DECLARATION:") < flat.index("Authorized Signatory") < flat.index("PHOTOGRAPHS"),
              kind + ": declaration and authorized signatory precede damage photographs")
        for key in ("circumstances", "nature", "construction", "newspaper_police"):
            sec = next(s for s in model["sections"] if s["key"] == key)
            body = " ".join(sec.get("paras") or [])
            body_flat = norm(IF.FX.pdf_body_text(sample["pdf"])) if kind == "pdf" else flat
            check(norm(body) in body_flat, kind + ": full composed " + key + " transferred")
    doc = Document(sample["docx"])
    check(len(doc.inline_shapes) >= 8, "DOCX embeds all synthetic illustrations")
    check(any("Page" in p.text for section in doc.sections for p in section.footer.paragraphs), "DOCX page-number footer present")
    with fitz.open(sample["pdf"]) as pdf:
        check(all(page.get_text().strip() or page.get_images() for page in pdf), "PDF contains no blank page")
        check(sum(len(page.get_images()) for page in pdf) >= 8, "PDF embeds all illustrations")
        check("Authorized Signatory" in pt, "authorized signatory retained")
        check("PHOTOGRAPHS" in pt.upper(), "damage photograph section retained")
        for i,page in enumerate(pdf):
            page.get_pixmap(matrix=fitz.Matrix(.8,.8)).save(str(OUT / "sample_reports" / (Path(sample["pdf"]).stem + "_page_%02d.png" % (i+1))))


def negative_tests(reference):
    pf = IF.read(reference["sid"])["fields"]
    repo = DR.load_repo(reference["sid"])
    cases = [
        ("Empty Nature", "fire_nature_extent", ""),
        ("Generic Circumstances", "fire_circumstances", "A fire occurred. The matter is under review."),
        ("Unsupported confirmed cause", "fire_pp_cause", "The fire was caused by a confirmed short circuit."),
        ("Wrong quantity", "fire_nature_extent", "The 50 kW solar inverter and 99 Nos solar PV modules were burnt."),
        ("Missing second visit", "fire_observations", "- During our first visit on 25-07-2026, the inverter was burnt externally."),
        ("Missing construction", FS.CONSTRUCTION_KEY, '{"facts": [], "paragraphs": []}'),
        ("Missing media/police", FS.NEWS_KEY, '{"records": [], "paragraphs": []}'),
        ("Unnatural English", "fire_observations", "- It is pertinent to mention that the aforementioned inverter was damaged."),
        ("Contradictory quantity", "fire_observations", "- We observed that 99 Nos solar PV modules were damaged."),
        ("Truncated response", "fire_nature_extent", "The inverter was damaged and"),
        ("Wrong schema", "fire_nature_extent", '{"unrelated_field":"not narrative"}'),
    ]
    for label,key,response in cases:
        PROVIDER.phase = "negative:" + label
        PROVIDER.mode = (key, response)
        result = RN.generate_narrative(repo, dict(pf), PROVIDER, sub_type="Fire", only_missing=False, keys={key})
        for request in REQUESTS:
            if request["phase"] == PROVIDER.phase:
                request["source_revision"] = pf.get("source_revision")
        PROVIDER.mode = None
        fields = dict(pf, **result.get("fields", {}))
        composed = R.compose_fire_ila({"raw_fields": fields, "field_provenance": {}})
        findings = FE._jl(composed["values"].get(FE.FINDINGS_KEY))
        removed = json.loads(fields.get("_narrative_removed") or fields.get("_narrative_claims_removed") or "[]")
        review = findings + FS.findings(fields) + NQ.validate({key:response})["findings"]
        detected = bool(result.get("failed") or review or removed)
        # Compare against the clean report's findings: an unrelated, deliberate
        # area discrepancy must never make a defective response look detected.
        homes = {"fire_circumstances":"circumstances", "fire_nature_extent":"nature", "fire_observations":"observations",
                 "fire_pp_cause":"cause", FS.CONSTRUCTION_KEY:"construction", FS.NEWS_KEY:"newspaper_police"}
        own = [f for f in review if f.get("section") in (key, homes.get(key), "newspaper / police")]
        from backend.rag.narrative_guard import REMOVED_KEY
        removals = json.loads(fields.get(REMOVED_KEY) or "[]")
        detected = bool(result.get("failed") or own or any(r.get("section") == key for r in removals))
        check(detected, "negative defect not detected: " + label)
        NEGATIVES.append(dict(test=label, section=key, passed=detected, generation_failed=result.get("failed", []),
            failure_reasons=result.get("failure_reasons", {}), findings=own,
            disposition="generation failure or section-specific release review; no invented replacement"))
    PROVIDER.phase = "negative:failed regeneration"
    asset = Path(R._narrative_asset_path(reference["sid"], "ILA"))
    before = json.loads(asset.read_text(encoding="utf-8"))
    PROVIDER.mode = ("fire_nature_extent", "")
    IF.prepare(reference["sid"], regenerate=True)
    PROVIDER.mode = None
    after = json.loads(asset.read_text(encoding="utf-8"))
    for request in REQUESTS:
        if request["phase"] == PROVIDER.phase:
            request["source_revision"] = pf.get("source_revision")
    saved_before, saved_after = before.get("fields") or before, after.get("fields") or after
    kept = saved_before.get("fire_nature_extent") == saved_after.get("fire_nature_extent")
    check(kept and R._generation_failure(reference["sid"], "ILA"), "failed regeneration preserves last valid asset and exposes failure")
    NEGATIVES.append(dict(test="Failed regeneration", passed=bool(kept and R._generation_failure(reference["sid"], "ILA")),
                          disposition="last valid report preserved; explicit regeneration required"))


def main():
    global PHOTOS
    OUT.mkdir(parents=True, exist_ok=True)
    write("SOURCE_FACT_MANIFEST.json", DATA["manifest"])  # independent benchmark BEFORE any report
    source_dir = OUT / "synthetic_evidence"
    source_dir.mkdir(exist_ok=True)
    for name,doc in DATA["documents"].items():
        (source_dir / name).write_text(doc["text"], encoding="utf-8")
    write("synthetic_evidence/synthetic_case_record.json", dict(marker=DATA["marker"], mapped_fields=DATA["api"]))
    PHOTOS = photos()
    contents = sources()
    start("syn_accept_full", list(contents), contents, "first_time_all_documents")
    first = generate("syn_accept_full", "sample_01_first_time_ILA")
    check(len(DR.load_repo(first["sid"])["documents"]) == 15, "first time reconciles all 15 documents")
    baseline = [n for n in contents if n not in DATA["later_documents"]]
    start("syn_accept_incremental", baseline, contents, "incremental_initial")
    initial = generate("syn_accept_incremental", "sample_02_initial_before_new_documents")
    old_revision = initial["report"]["raw_fields"].get("source_revision")
    workspace = Path(R._workspace_report_path(initial["sid"], "ILA"))
    initial_pointer = json.loads(workspace.read_text(encoding="utf-8"))
    old_snapshot = Path(os.environ["REPORTS_DIR"]) / initial["report"]["snapshot"]
    old_snapshot_hash = hashlib.sha256(old_snapshot.read_bytes()).hexdigest()
    old_sources = copy.deepcopy(DR.load_repo(initial["sid"])["documents"])
    PROVIDER.phase = "incremental_new_documents"
    call_at, embedded_at = len(PROVIDER.calls), len(IF.EMBED.texts)
    IF.upload(initial["sid"], DATA["later_documents"], contents)
    new_calls = PROVIDER.calls[call_at:]
    check({c.split(":",1)[1] for c in new_calls if c.startswith("extract:")} == set(DATA["later_documents"]), "only new documents extracted")
    check(not any(c.startswith("fire_") for c in new_calls), "upload does not recycle or regenerate report prose")
    fresh_repo = DR.load_repo(initial["sid"])
    new_revision = IF.read(initial["sid"])["fields"].get("source_revision")
    for request in REQUESTS:
        if request["phase"] == PROVIDER.phase:
            request["source_revision"] = new_revision
    check(all(fresh_repo["documents"][n]["src_hash"] == old_sources[n]["src_hash"] for n in baseline), "old source/text hashes reused")
    check(len(IF.EMBED.texts) > embedded_at, "new documents actually embedded locally")
    call_at, embedded_at = len(PROVIDER.calls), len(IF.EMBED.texts)
    PROVIDER.phase = "reextract_complete_evidence"
    IF.refresh(initial["sid"], force=True)
    for request in REQUESTS:
        if request["phase"] == PROVIDER.phase:
            request["source_revision"] = IF.read(initial["sid"])["fields"].get("source_revision")
    check(not any(c.startswith("extract:") or c == "policy_read" for c in PROVIDER.calls[call_at:]), "Re-Extract reuses complete old-plus-new fact caches")
    check(len(IF.EMBED.texts) == embedded_at, "Re-Extract does not re-embed unchanged documents")
    PROVIDER.phase = "incremental_regeneration"
    IF.prepare(initial["sid"], regenerate=True)
    after = generate(initial["sid"], "sample_03_after_reextract")
    check(after["report"]["raw_fields"].get("source_revision") != old_revision, "new evidence has distinct source revision")
    check(R.narrative_history(initial["sid"], "ILA"), "previous narrative remains in revision history")
    latest_pointer = json.loads(workspace.read_text(encoding="utf-8"))
    check(latest_pointer["revision"] > initial_pointer["revision"], "report revision increases after regeneration")
    check(any(h.get("snapshot") == old_snapshot.name for h in latest_pointer.get("history", []))
          and hashlib.sha256(old_snapshot.read_bytes()).hexdigest() == old_snapshot_hash,
          "previous completed report remains immutable and referenced by history")
    (OUT / "report_history").mkdir(exist_ok=True)
    shutil.copy2(old_snapshot, OUT / "report_history" / "initial_report_snapshot.json")
    check("06-JIR second.txt" in after["report"]["raw_fields"].get(FS.FACTS_KEY[FS.CONSTRUCTION_KEY], ""),
          "construction provenance incorporates the second physical survey")
    check(after["report"]["raw_fields"].get("claim_bill_amount") == "Rs. 16,80,000", "formal claim evidence retained without overwriting API estimate")
    check("SYN/GLASS/TEST/0002" in after["source_texts"]["15-Supplementary correspondence.txt"], "secondary-policy evidence retained internally")
    check(after["report"]["raw_fields"].get("date_of_survey") == "25-07-2026", "API first survey field remains authoritative")
    original_nature = IF.read(initial["sid"])["fields"].get("fire_nature_extent")
    manual_text = "Synthetic surveyor edit: testing and commissioning remain pending."
    edited = R._generate_report_impl(R.ReportRequest(session_id=initial["sid"], manual_fields=dict(IF.read(initial["sid"])["fields"],
        fire_nature_extent=manual_text), **IF.ARGS))["report"]
    check(edited["raw_fields"]["fire_nature_extent"] == manual_text, "genuine manual edit preserved")
    compare_keys = list(R.FIRE_SECTION_ORDER) + ["declaration"]
    equivalent = {k: norm(first["sections"][k]) == norm(after["sections"][k]) for k in compare_keys}
    check(all(equivalent.values()), "first-time vs final incremental material section equivalence " + repr(equivalent))
    write("FIRST_TIME_VS_INCREMENTAL.json", dict(section_equivalence=equivalent, old_revision=old_revision,
        new_revision=after["report"]["raw_fields"].get("source_revision"), only_new_extractions=new_calls,
        old_document_hashes_reused=True, previous_narrative_history=R.narrative_history(initial["sid"], "ILA")))
    optional_contents = sources(False)
    start("syn_accept_optional", list(optional_contents), optional_contents, "missing_optional_sources")
    optional = generate("syn_accept_optional", "sample_04_missing_optional_evidence")
    optional_sections = {s["key"]:s for s in optional["report"]["fire_ila"]["sections"]}
    check(optional_sections["construction"]["paras"] == [""] and optional_sections["newspaper_police"]["paras"] == [""],
          "optional headings retained with a single editable blank line")
    quality = {}
    for label,sample in GENERATED.items():
        print("AUDIT",label,flush=True)
        for key in ("circumstances", "nature", "observations", "purview"):
            check(sample["sections"][key] and "To Be Filled By User" not in sample["sections"][key], label + ": mandatory " + key)
        check("To Be Filled By User" not in " ".join(sample["sections"].values()), label + ": no unfinished client-facing placeholder")
        findings = FE._jl(sample["report"]["fire_ila"]["values"].get(FE.FINDINGS_KEY))
        check(not [f for f in findings if f.get("code") not in
                   ("CONSTRUCTION_EVIDENCE_DIFFERS", "PROPERTY_COVERAGE_UNRESOLVED")],
              label + ": no unexpected substantive release finding " + repr([f.get("code") for f in findings]))
        check(any(f.get("code") == "PROPERTY_COVERAGE_UNRESOLVED" for f in findings),
              label + ": provisional property allocation retains the existing surveyor review requirement")
        check_render(sample)
        quality[label] = audit_manifest(sample, optional=label != "sample_04_missing_optional_evidence", late=label != "sample_02_initial_before_new_documents")
    negative_tests(first)
    check(IF.FX.NET["calls"] == 0, "zero actual network/provider calls")
    for request in REQUESTS:
        if request["source_revision"] is None:
            request["source_revision"] = "pre-reconciliation:" + request["context_sha256"][:16]
    check(all(r["input_evidence_identifiers"] for r in REQUESTS), "every model request identifies its input evidence")
    check(all(r["guard_result"] != "pending" for r in REQUESTS), "every model request has a recorded guard outcome")
    write("MODEL_REQUEST_AUDIT.json", REQUESTS)
    write("SECTION_QUALITY_AUDIT.json", quality)
    write("QUALITY_FAILURE_TESTS.json", NEGATIVES)
    write("models.json", {k:v["report"] for k,v in GENERATED.items()})
    write("acceptance_results.json", dict(checks=CHECKS, failed_checks=len(FAILS), failures=FAILS, network_events=IF.FX.NET["calls"],
        provider_calls=0, reports={k:{"docx":"sample_reports/"+Path(v["docx"]).name,"pdf":"sample_reports/"+Path(v["pdf"]).name} for k,v in GENERATED.items()},
        section_equivalence=equivalent, manual_edits_protected=True, api_fields_protected=True))
    # Compact replay results belong with the safe fixtures; long request dumps,
    # page renders and report snapshots remain in the local audit package.
    print("ACCEPTANCE_ARTIFACT", str(OUT), flush=True)
    print("%d checks, %d failed" % (CHECKS,len(FAILS)),flush=True)
    return bool(FAILS)


if __name__ == "__main__":
    raise SystemExit(main())
