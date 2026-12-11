"""Synthetic offline quotation, property allocation and quantity presentation regression."""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import _report_quality_fixture as FX
TMP = FX.tmpdir("fire_quotation_consolidation_")
FX.offline(TMP)
from backend.api import report as R
from backend.rag import affected_items as AI, fire_coverage as FC
from backend.rag import statement_fidelity as SF
from docx import Document
from docx.oxml.ns import qn
import fitz

CHECKS, FAILS = 0, []
def ok(condition, message):
    global CHECKS
    CHECKS += 1
    if not condition:
        FAILS.append(message)
        print("FAIL", message)

H = FX.Harness(FX.fire_case(), "syn_fire_quotation_consolidation")
handed = H.prepare_narrative()
base = H.generate(copy.deepcopy(handed))
original = copy.deepcopy(base)

for count in (1, 2, 4):
    rep = copy.deepcopy(base)
    sec = next(s for s in rep["fire_ila"]["sections"] if s["key"] == "eyewitness")
    blocks = []
    for i in range(count):
        # Full multiline translated/English/manual source bodies, including
        # literal standalone marker words that must not count as presentation.
        body = ["I was informed of smoke; I did not witness ignition. Source %d." % i,
                "The reading was [illegible]. I reported it to the manager.",
                "Quote", "Unquote", "The words Quote and Unquote are written in my account."]
        if count == 4 and i == 2:
            body += ["Paragraph %d: I preserved the damaged module for inspection and did not discard it." % j
                     for j in range(95)]
        body.append("Closing declaration of source %d: this is my complete statement." % i)
        blocks.append(dict(intro=["The written statement of speaker %d was obtained." % i],
                           label="Statement of speaker %d:" % i,
                           intro_edited=i == 1, note=["Source %d review pending." % i] if i % 2 else [],
                           quote=body, statement_id="synthetic-%d" % i, draft=bool(i % 2)))
    sec["blocks"] = blocks
    before = copy.deepcopy(sec)
    events = R._statement_presentation(sec)
    ok(sec == before, "presentation does not mutate separate records/history")
    ok(sum(e["kind"] == "intro" for e in events) == 1, "one introduction")
    ok([e["text"] for e in events if e["kind"] == "marker"] == ["Quote", "Unquote"], "one marker pair")
    ok([e["text"] for e in events if e["kind"] == "testimony"] == [q for b in blocks for q in b["quote"]],
       "complete ordered testimony unchanged, including literal marker words")
    opening = next(i for i,e in enumerate(events) if e["kind"] == "marker")
    ok(all(i < opening for i,e in enumerate(events) if e["kind"] == "note"), "review notices outside quote")
    ok(not count > 1 or [e["text"] for e in events if e["kind"] == "speaker"] == [b["label"] for b in blocks],
       "editorial speaker labels separate from testimony")
    d, p = H.render(rep)
    document = Document(d)
    markers = []
    for paragraph in document.element.body.iter(qn("w:p")):
        from docx.text.paragraph import Paragraph
        para = Paragraph(paragraph, document)
        if para.text in ("Quote", "Unquote") and any(r.bold and r.italic and r.underline for r in para.runs):
            markers.append(para.text)
    ok(markers == ["Quote", "Unquote"], "DOCX actual styled standalone markers, count %d" % count)
    with fitz.open(p) as pdf:
        markers = [span["text"].strip() for page in pdf for block in page.get_text("dict")["blocks"]
                   for line in block.get("lines", []) for span in line["spans"]
                   if span["text"].strip() in ("Quote", "Unquote") and span["flags"] & 16 and span["flags"] & 2]
        ok(markers == ["Quote", "Unquote"], "PDF actual styled standalone markers, count %d" % count)
        ok(all(page.get_text().strip() for page in pdf), "no blank PDF pages")
        if count == 4:
            ok(len(pdf) > 3, "long testimony spans pages")
    for kind, text in (("DOCX", FX.docx_text(d)), ("PDF", FX.pdf_body_text(p))):
        flat = FX.flat(text)
        position = 0
        for b in blocks:
            body = FX.flat(" ".join(b["quote"]))
            found = flat.find(body, position)
            ok(found >= position, "%s complete source in order, count %d" % (kind, count))
            position = found + len(body)

ok(base == original, "original report remains unchanged after repeated renderings")
legacy = {"intro": "A written statement was obtained.", "quote": ["I saw smoke."]}
ok([e["text"] for e in R._statement_presentation(legacy) if e["kind"] == "testimony"] == legacy["quote"],
   "legacy saved report remains complete")
pending = {"blocks": [{"intro": ["Statement text awaited."], "note": ["Review required."], "quote": []}]}
ok(not any(e["kind"] == "marker" for e in R._statement_presentation(pending)), "no empty fabricated quotation")

for value, expected in (("1 Nos.", "1 No."), ("12 No.", "12 Nos."), ("1 Sets", "1 Set"),
                        ("2 Set", "2 Sets"), ("1.00 Nos.", "1.00 No."), ("0 Set", "0 Sets"),
                        ("1 kWp", "1 kWp"), ("1 sq. m", "1 sq. m"), ("1 set/hour", "1 set/hour"),
                        ("1 No./m", "1 No./m"), ("1,00,000 No.", "1,00,000 Nos."),
                        ("1-2 Nos.", "1-2 Nos."), ("1 No. (burnt)", "1 No. (burnt)")):
    ok(AI.display_count_units(value) == expected, "display unit %r" % value)
row = dict(item="Synthetic inverter", quantity="1 Nos.", specification="50 kW")
saved = copy.deepcopy(row)
ok("1 No." in str(AI.table([row], normalize_count_units=True)) and row == saved,
   "manual/API quantity display preserves saved row")
ok("1 Nos." in str(AI.table([row])), "other report families keep their approved table presentation")
ok(AI.display_quantity("1", "Sets") == "1 Set", "source quantity singular display")
unit_report = copy.deepcopy(base)
unit_table = AI.table([dict(item="Synthetic item %d" % i, quantity=value) for i,value in enumerate(
    ("1 Nos.", "12 No.", "1 Sets", "2 Set", "1 kWp"))], normalize_count_units=True)
claim_section = next(s for s in unit_report["fire_ila"]["sections"] if s["key"] == "claim_details")
item_row = next(r for r in claim_section["rows"] if r.get("items_table"))
item_row["items_table"] = unit_table
d, p = H.render(unit_report)
for kind,text in (("DOCX", FX.docx_text(d)), ("PDF", FX.pdf_text(p))):
    flat = FX.flat(text)
    ok(all(value in flat for value in ("1 No.", "12 Nos.", "1 Set", "2 Sets", "1 kWp")),
       kind + " affected-item table displays singular/plural and preserves technical units")

schedule = [dict(description="Building", amount="10000000"),
            dict(description="Plant & Machinery", amount="5000000"), dict(description="Stock", amount="2000000")]
allocation = FC.assessment({}, ["50 kW solar inverter", "540 Wp PV modules"], schedule)
ok(all(a["potential_schedule_entries"] == ["Plant & Machinery"] for a in allocation),
   "solar machinery not allocated to unrelated Building/Stock entries")
ok(all(a["status"] == "REQUIRES_REVIEW" for a in allocation), "category match never final applicability")
f = copy.deepcopy(FX.FIRE_FIELDS)
f.update(si_ai_rows=json.dumps(schedule), fire_si_rows=json.dumps(schedule),
         _fire_property_schedule=json.dumps(schedule),
         fire_affected_items="Solar inverter — 1 Nos.\nPV modules — 12 Nos.",
         affected_item_name="solar inverter and PV modules", fire_item_rows_source=json.dumps([
             dict(item="Solar inverter", quantity="1", unit="Nos."), dict(item="PV modules", quantity="12", unit="Nos.")]),
         fire_semantic=json.dumps({"property_match": {}}), fire_covered_items="[]")
m = R.compose_fire_ila({"raw_fields": R._apply_fmt(f), "field_provenance": copy.deepcopy(FX.FIRE_PROV)})
purview = str(next(s for s in m["sections"] if s["key"] == "purview"))
ok("cover applicable to this loss is" not in purview and "potentially relevant scheduled cover" in purview,
   "actual composer uses provisional property allocation")
policy_section = next(s for s in m["sections"] if s["key"] == "policy_particulars")
ok(all(R.fmt_money(r["amount"]) in json.dumps(policy_section) for r in schedule), "scheduled SI amounts retained")

# Introduction evidence contract: an indirect informant is never said to have
# been met or to have witnessed the event just because a statement exists.
rec = dict(speaker_role="director", maker_name="Synthetic Director", translation_english="I was informed by telephone.")
intro = SF.introduction(rec, [], text=rec["translation_english"])
ok("met" not in intro and "witnessed" not in intro and "obtained" in intro, "indirect maker not survey attendee/eyewitness")
print("%d checks, %d failed" % (CHECKS, len(FAILS)))
raise SystemExit(bool(FAILS))
