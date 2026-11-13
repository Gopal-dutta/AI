"""Offline regression checks for the item-43 report-content corrections.

Covers, generically and without a single real case value:

  1. affected items - name / specification / quantity / unit reach the
     dedicated report field and both renderers, and an unclear quantity is
     never fabricated
  2. project type never becomes the insured's business, the About-the-Insured
     text or a project fact
  3. About the Insured - the insured-name lookup is the last evidence tier and
     is mocked here (never a real web call)
  4. Insured's Business comes from evidence, never from the project template
  5. Project Details is written only where project evidence exists
  6. policy excess prints in sentence case without changing the condition
  7. Regarding carries the policy's OWN name and number
  8. Insured's Claim quotes the ESTIMATED loss, never the claim bill
  9. the ILA occurrence section is 7 points at most, delay point included
 10. CCTV / guards stay separate and the security OCR fix still applies

NO PROVIDER CALL, NO WEB CALL, NO REAL CASE DATA.

    venv\\Scripts\\python.exe tools\\test_report_content_43.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import io
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

FAIL: list = []
N = 0


def ck(cond, msg):
    global N
    N += 1
    if not cond:
        FAIL.append(msg)


# ONE canonical bullet marker for the whole product: the Report Builder, the
# PDF and the DOCX all show this glyph, because it is what the source writes.
from backend.rag.report_text import BULLET
DASH = "—"


# ── 1. Affected items: structured evidence reaches the report ───────────────
def t_items():
    from backend.rag.repo_fill import build_affected_items_spec, _item_lines

    rows = [
        {"item": "Alpha Grill 2000", "specification": "Sandwich Griller",
         "quantity": "1", "unit": "No.", "category": "Cooking appliances"},
        {"item": "Beta Induction X", "specification": "Induction",
         "quantity": "2", "unit": "Nos.", "category": "Cooking appliances"},
        {"item": "Gamma Notebook", "specification": None,
         "quantity": "1", "unit": "Pc.", "category": "Computer equipment"},
        # quantity genuinely unclear in the source
        {"item": "Delta Grinder", "specification": "Model D9",
         "quantity": None, "unit": None, "category": None},
    ]
    spec = build_affected_items_spec(rows)
    ck("Alpha Grill 2000" in spec, "item name lost")
    ck("Sandwich Griller" in spec, "specification lost")
    ck("2" in spec and "Nos." in spec, "quantity/unit lost")
    ck("Gamma Notebook" in spec, "item without a specification lost")
    ck("Delta Grinder" in spec and "Model D9" in spec,
       "item with no quantity dropped instead of kept")
    ck(not re.search(rf"Delta Grinder[^\n]*{DASH}", spec),
       "a quantity was fabricated for an item that states none")
    ck("Cooking appliances" in spec and "Computer equipment" in spec,
       "document's own grouping lost")
    ck(spec.count(BULLET) == 4, "one bullet per item expected")
    ck("and 1 more" not in spec and "..." not in spec, "items summarised away")

    # no grouping in the source -> no invented grouping
    plain = build_affected_items_spec([{"item": "Widget", "quantity": "5",
                                        "unit": "Nos"}])
    ck("<b>" not in plain, "a grouping heading was invented")
    ck("Widget" in plain and "5 Nos" in plain, "plain row lost detail")

    # older repos: {item, quantity} pairs and bare strings still work
    ck("Cable" in build_affected_items_spec([{"item": "Cable",
                                              "quantity": "100 Mtr"}]),
       "v1 item pair no longer supported")
    ck("Loose text" in build_affected_items_spec(["Loose text"]),
       "bare string item list no longer supported")
    ck(build_affected_items_spec([]) == "",
       "no item evidence must produce no spec, not a placeholder")
    ck(_item_lines(rows)[0].startswith("Alpha Grill 2000"),
       "quantity field line lost the item name")


def t_items_reach_field():
    """fill_exact_fields writes the cell from the item evidence, so the model
    is never asked for it."""
    from backend.rag.repo_fill import fill_exact_fields

    repo = {
        "doc_types": {"jir.pdf": "JIR"},
        "documents": {"jir.pdf": {"doc_type": "JIR", "fields": {
            "item_quantities": [
                {"item": "Alpha Pump", "specification": "AP-12", "condition": "Damaged",
                 "quantity": "3", "unit": "Nos"},
            ]}}},
        "by_field": {"item_quantities": [{
            "value": [{"item": "Alpha Pump", "specification": "AP-12", "condition": "Damaged",
                       "quantity": "3", "unit": "Nos"}],
            "source": "jir.pdf", "doc_type": "JIR"}]},
    }
    f, p = fill_exact_fields(repo, {}, {})
    v = f.get("affected_items_specification", "")
    ck("Alpha Pump" in v and "AP-12" in v and "3 Nos" in v,
       "structured items did not reach affected_items_specification")
    ck(str(p.get("affected_items_specification", {})).startswith("{'source': 'repo"),
       "affected items provenance not recorded as repo evidence")

    # an API/manual value is authoritative and is never overwritten
    f2, p2 = fill_exact_fields(
        repo, {"affected_items_specification": "USER TEXT"},
        {"affected_items_specification": {"source": "manual"}})
    ck(f2["affected_items_specification"] == "USER TEXT",
       "a manual affected-items value was overwritten by extraction")


def t_items_render():
    """The detail must survive the render-time cleaners into PDF and DOCX."""
    from backend.api.report import _compose_affected_items
    src = ("<b>Cooking appliances</b>\n"
           f"{BULLET} Alpha Grill 2000 (Sandwich Griller) {DASH} 1 No.\n"
           f"{BULLET} Beta Induction X (Induction) {DASH} 2 Nos.")
    for is_fsr in (False, True):
        out = _compose_affected_items({"affected_items_specification": src,
                                       "affected_item_name": "Stolen stock"},
                                      is_fsr)
        ck("Alpha Grill 2000" in out and "Sandwich Griller" in out,
           f"name/spec lost at render (fsr={is_fsr})")
        ck("2 Nos." in out, f"quantity lost at render (fsr={is_fsr})")
        ck("Cooking appliances" in out, f"grouping lost at render (fsr={is_fsr})")


# ── 2/4/5. Project type must not become a fact ──────────────────────────────
def t_no_project_templates():
    src = io.open("backend/rag/report_prefetch.py", encoding="utf-8").read()
    for bad in ("Electric Generation Station - Solar Plant",
                "Electric Generation Station – Solar Power Station",
                "Electric Generation Station - Wind Farm",
                "Electric Generation Station – Wind Power"):
        ck(f'= "{bad}"' not in src and f'] = "{bad}"' not in src,
           f"a business description is still manufactured from technology words: {bad}")

    sch = io.open("backend/rag/report_schema.py", encoding="utf-8").read()
    i = sch.index('key="solar_insured_business"')
    j = sch.index("FieldDef(", i + 10)
    block = sch[i:j]
    ck("solar_power_plant" not in block and "generation_station" not in block
       and "Solar\\s*Plant" not in block,
       "the insured-business field still matches technology words anywhere")
    ck("Business|Nature" in block or "Business\\s*of" in block,
       "the insured-business hints are no longer label-anchored")

    # no case's own place name may act as a global hint
    ck("akhandhana" not in sch.lower(),
       "a real case's location is hardcoded as a regex hint")


def t_prompts_carry_no_project_type():
    from backend.rag import repo_narrative as rn
    facts = "Insured: Example Traders Pvt Ltd"
    for sub in ("Solar", "WTG", "Erection"):
        about = rn._p_about(facts, sub)
        ck(sub.lower() not in about.lower(),
           f"About the Insured prompt names the project type ({sub})")
        proj = rn._p_project_desc(facts, sub)
        ck(sub.lower() not in proj.lower(),
           f"Project Details prompt names the project type ({sub})")
        occ = rn._p_ila_occurrence(facts, sub)
        ck(sub.lower() not in occ.lower(),
           f"ILA occurrence prompt names the project type ({sub})")
    for word in ("modules, inverters", "nacelle", "blades"):
        ck(word not in rn._p_project_desc(facts, "Solar"),
           f"Project Details prompt still supplies '{word}' as the answer shape")


def t_project_evidence_gate():
    from backend.rag import repo_narrative as rn
    ck(not rn._has_project_evidence({"insured": "Example Traders"}),
       "a case with no project fact counts as having project evidence")
    ck(not rn._has_project_evidence({"solar_project_capacity": "NA"}),
       "'NA' counts as project evidence")
    ck(rn._has_project_evidence({"solar_project_capacity": "40 MW"}),
       "a stated capacity is not recognised as project evidence")
    ck(rn._has_project_evidence({"erection_principal": "Example Principal"}),
       "a stated principal is not recognised as project evidence")
    ck(rn._project_para("NONE") == "",
       "an explicit NONE still fills Project Details")
    ck(rn._project_para("The plant has a stated capacity of 40 MW.").startswith("The plant"),
       "a real project paragraph was dropped")


def t_business_from_evidence_not_project(monkey_desc):
    """Same project type, three different trades -> three different answers,
    and the project type never supplies one. Web lookup is MOCKED."""
    from backend.rag import business_lookup as bl
    from backend.rag import repo_narrative as rn

    calls = []

    def _stub(name):
        calls.append(name)
        return monkey_desc

    orig = bl._web_lookup
    os.environ['INSURED_BUSINESS_WEB_LOOKUP'] = 'true'  # mocked lookup, explicit opt-in
    bl._web_lookup = _stub
    bl.lookup_insured_business.cache_clear()
    try:
        hint = rn._insured_business_hint({"insured": "Example Widget Works Pvt Ltd"})
        ck(calls, "the insured-name lookup was not reached when the case is silent")
        ck("UNCONFIRMED" in hint, "the lookup result is not marked unconfirmed")
        ck("never use it for any policy, coverage, project, loss or claim fact"
           in hint.lower().replace("  ", " "),
           "the lookup result is not restricted to line-of-business use")
        # a documented business is never second-guessed and costs nothing
        calls.clear()
        bl.lookup_insured_business.cache_clear()
        ck(rn._insured_business_hint(
            {"insured": "Example Widget Works Pvt Ltd",
             "insured_business": "Manufacture of pharmaceutical formulations"}) == "",
           "a documented business still triggered a lookup")
        ck(not calls, "a lookup was paid for although the documents state the business")
    finally:
        bl._web_lookup = orig
        bl.lookup_insured_business.cache_clear()


def t_business_generic_cases():
    """Project type Solar / WTG / Erection with an unrelated trade each."""
    from backend.rag import business_lookup as bl
    orig = bl._web_lookup
    os.environ['INSURED_BUSINESS_WEB_LOOKUP'] = 'true'  # mocked lookup, explicit opt-in
    try:
        for trade in ("manufactures foodservice and refrigeration equipment",
                      "manufactures cotton textiles and yarn",
                      "manufactures pharmaceutical formulations"):
            bl._web_lookup = (lambda t: (lambda n: f"Example Widget Works Pvt Ltd {t}."))(trade)
            bl.lookup_insured_business.cache_clear()
            got = bl.lookup_insured_business("Example Widget Works Pvt Ltd")
            ck(trade.split()[1] in got, f"business lookup lost the trade: {trade}")
            for word in ("solar", "wind", "erection", "power generation"):
                ck(word not in got.lower(),
                   f"a project-type word leaked into the business description: {word}")
    finally:
        bl._web_lookup = orig
        bl.lookup_insured_business.cache_clear()


# ── 6. Policy excess sentence case ──────────────────────────────────────────
def t_excess_case():
    from backend.api.report import _excess_sentence_case as f
    got = f("EXCESS-5% OF CLAIM AMOUNT SUB. TO MIN. OF RS 10000/-")
    ck(got == "5% of claim amount subject to min. of Rs 10000/-", f"excess case: {got!r}")
    ck("5%" in got and "10000/-" in got, "excess normalisation changed the figures")
    mixed = "5% of claim amount subject to a minimum of Rs 10,000/-"
    ck(f(mixed) == mixed, "a value that is already sentence case was rewritten")
    ck(f("<b>Material Damage</b>") == "<b>Material Damage</b>",
       "a bold heading row was rewritten as a value")
    ck(f(f"{BULLET} EXCESS- 5% OF CLAIM AMOUNT").startswith(BULLET),
       "the bullet marker was lost")
    ck("INR" in f("AOA/AOY LIMIT OF INR 5 CR"), "a currency acronym was lower-cased")
    ck(f("NIL") == "Nil", "a one-word excess was not sentence-cased")


# ── 7. Regarding ────────────────────────────────────────────────────────────
def t_regarding():
    from backend.api.report import _compose_regarding_v2
    raw = {
        "affected_item_name": "Stock of trading goods",
        "claim_bill_amount": "412500",
        "md_intimated_loss": "335214",
        "cause_of_loss_short": "theft by forcible entry",
        "date_of_loss": "24-07-2026",
        "type_of_policy": "Burglary Insurance Policy",
        "policy_no": "EX/0000/0000/00000000",
        "location_of_loss": "Example Industrial Area, Example City",
    }
    t = _compose_regarding_v2(raw, "")
    ck("Burglary Insurance Policy" in t, "the policy's own name is missing")
    ck("EX/0000/0000/00000000" in t, "the policy number is missing")
    ck("and Policy Number EX/0000" in t,
       "the closing sentence does not name the policy number in full")
    ck("Insurance Policy and Policy Number" in t,
       "the generic form replaced the policy name")
    ck("Example Industrial Area" not in t, "the loss location leaked into Regarding")
    ck("theft by forcible entry" in t, "the incident description is missing")
    ck("24-07-2026" in t, "the date of loss is missing")
    ck(t.count("EX/0000/0000/00000000") == 1, "the policy number is stated twice")

    # a different case must produce that case's policy name
    raw2 = dict(raw, type_of_policy="Industrial All Risk Insurance Policy",
                policy_no="OG-00-0000-0000-00000000")
    t2 = _compose_regarding_v2(raw2, "")
    ck("Industrial All Risk Insurance Policy" in t2, "policy name not case-driven")
    ck("Burglary" not in t2, "a previous case's policy name persisted")

    # no name extracted -> the number alone, nothing invented
    t3 = _compose_regarding_v2(dict(raw, type_of_policy=""), "")
    ck("Policy Number EX/0000/0000/00000000" in t3,
       "with no policy name the number is not carried alone")
    ck("captioned" not in t3, "a stand-in policy name is still written")


# ── 8. Insured's Claim = the estimate ───────────────────────────────────────
def t_insured_claim_uses_estimate():
    src = io.open("backend/rag/report_prefetch.py", encoding="utf-8").read()
    i = src.index('if _is_blankish(fields.get("insured_claim")):')
    block = src[i:i + 2200]
    ck("md_loss_raw = (fields.get(\"md_intimated_loss\"" in block,
       "Insured's Claim no longer reads the estimated loss")
    ck("_bill_raw or (fields.get(\"md_intimated_loss\"" not in block,
       "the claim bill is still substituted for the estimated loss")

    # the API maps estimatedLoss into that field
    api = io.open("backend/api/case_api.py", encoding="utf-8").read()
    ck('summary.get("estimatedLoss")' in api and '"md_intimated_loss"' in api,
       "the API's estimatedLoss no longer maps to the estimated-loss field")

    # the amount regex cannot quote a two-digit fragment out of prose
    rx = re.compile(
        r"(?:MD[\s\-–]*)?(?:INR\.?|Rs\.?|₹)?\s*"
        r"(\d[\d,]{2,}(?:\.\d+)?|\d+(?:\.\d+)?(?=\s*(?:Lakhs?|Lacs?|Crore|Cr\.?)))"
        r"\s*(Lakhs?|Lacs?|Crore|Cr\.?)?", re.I)
    ck(not rx.search("intimated within 14 days of the loss"),
       "a stray small number in prose can still be quoted as the claim amount")
    ck(rx.search("335,214.00").group(1) == "335,214.00", "a real figure is not matched")
    ck(rx.search("INR 43 Lakhs").group(1) == "43", "a scale-word figure is not matched")


def t_claim_vs_estimate_separate():
    from backend.api.report import _authoritative_claim_amount
    # Regarding quotes the current claimed amount when one is supported ...
    got = _authoritative_claim_amount({"claim_bill_amount": "412500",
                                       "md_intimated_loss": "335214"})
    ck("4,12,500" in got, f"Regarding does not quote the claim bill: {got!r}")
    # ... and the estimate when it is the only figure there is
    got2 = _authoritative_claim_amount({"md_intimated_loss": "335214"})
    ck("3,35,214" in got2, f"Regarding does not fall back to the estimate: {got2!r}")


# ── 9. ILA occurrence ──────────────────────────────────────────────────────
def t_ila_bullets():
    # Report-quality pass (2026-10-07): no deterministic ceiling (a cap dropped
    # supported material points); a run of one-fact micro bullets is grouped.
    from backend.rag.repo_narrative import _ila_bullets
    many = "\n".join(f"- point {i}: a distinct material finding about the loss, stated in full." for i in range(1, 11))
    ck(len(_ila_bullets(many).split("\n")) == 10, "a distinct supported point was cut")
    few = "- only one point"
    ck(len(_ila_bullets(few).split("\n")) == 1, "a short list was padded")
    micro = "\n".join(f"- item {i} damaged." for i in range(1, 6))
    ck(len(_ila_bullets(micro).split("\n")) == 1, "a micro-bullet inventory was not grouped")


def t_ila_delay_within_ceiling():
    from backend.api.report import _obs_blocks
    raw = {"ila_occurrence": "\n".join(f"{BULLET} observation number {i}"
                                       for i in range(1, 9)),
           "date_of_loss": "01-01-2026", "date_of_intimation": "01-03-2026"}
    rep = {"report_type": "ILA", "sub_type": "Solar", "raw_fields": raw}
    blocks = _obs_blocks(rep, raw, False)
    lines = [l for l in blocks[0][1].split("\n") if l.strip()]
    ck(len(lines) == 9, f"every point plus ONE delay point ({len(lines)})")
    ck("delay" in lines[-1].lower() and sum("delay" in l.lower() for l in lines) == 1,
       "a breach of the 14-day rule produced no (or more than one) delay point")

    # inside 14 days -> no delay point at all
    raw2 = dict(raw, date_of_intimation="10-01-2026")
    lines2 = [l for l in _obs_blocks({"report_type": "ILA", "sub_type": "Solar",
                                      "raw_fields": raw2}, raw2, False)[0][1].split("\n")
              if l.strip()]
    ck(not any("delay" in l.lower() for l in lines2),
       "a delay point was written although the gap is within 14 days")
    ck(len(lines2) == 8, "a supported point was dropped when there is no delay")


# ── 10. Security: CCTV is not guards; the OCR fix stands ────────────────────
def t_security():
    from backend.api.report import _sec_wording
    got = _sec_wording("The entry gate has 2 no. of clock systems")
    ck("lock" in got and "clock" not in got, f"security OCR fix lost: {got!r}")
    ck("2 lock systems" in got or "2 locks" in got, f"count wording: {got!r}")
    # a genuine clock elsewhere is untouched
    from backend.api.report import _SECURITY_KEYS
    ck("cctv_detail" in _SECURITY_KEYS and "security_guards" in _SECURITY_KEYS,
       "CCTV and guards are no longer separate fields")
    src = io.open("backend/rag/repo_fill.py", encoding="utf-8").read()
    ck('("security_guards",        "security_guards"' in src,
       "the guard count is no longer fed only by guard evidence")
    ck('("cctv_detail",            "cctv_detail"' in src,
       "the CCTV count is no longer fed only by CCTV evidence")


# ── PDF + DOCX: the item detail is actually printed ────────────────────────
def t_render_formats():
    tmp = tempfile.mkdtemp()
    os.environ["REPORTS_DIR"] = tmp
    import backend.env_loader as _el
    _orig = _el.load_project_env
    _el.load_project_env = lambda *a, **k: None      # .env would reclaim REPORTS_DIR
    try:
        import importlib
        import backend.api.report as R
        importlib.reload(R)
        raw = {
            "insured": "Example Traders Private Limited\n1 Example Road, Example City - 000000",
            "insurer": "Example General Insurance Co Ltd\n2 Example Street, Example City - 000000",
            "policy_no": "EX/0000/0000/00000000",
            "type_of_policy": "Burglary Insurance Policy",
            "date_of_loss": "24-07-2026",
            "location_of_loss": "Example Industrial Area",
            "affected_item_name": "Stock of trading goods",
            "affected_items_specification": (
                "<b>Cooking appliances</b>\n"
                f"{BULLET} Alpha Grill 2000 (Sandwich Griller) {DASH} 1 No.\n"
                f"{BULLET} Beta Induction X (Induction) {DASH} 2 Nos.\n"
                "<b>Computer equipment</b>\n"
                f"{BULLET} Gamma Notebook {DASH} 1 Pc."),
            "policy_excess": "EXCESS-5% OF CLAIM AMOUNT SUB. TO MIN. OF RS 10000/-",
            "md_intimated_loss": "335214",
            "ila_occurrence": "\n".join(f"{BULLET} observation {i}" for i in range(1, 8)),
        }
        for rt in ("ILA", "FSR"):
            rep = {"report_type": rt, "sub_type": "Solar", "department": "Engineering",
                   "case_id": "EX_TEST_0000", "raw_fields": raw,
                   "sections": {}, "generated_at": "01-01-2026"}
            pdf = R._render_pdf(rep, "EX_TEST_0000")
            doc = R._render_docx(rep, "EX_TEST_0000")
            import fitz
            txt = "".join(p.get_text() for p in fitz.open(pdf))
            ck("Alpha Grill 2000" in txt, f"PDF lost the item name ({rt})")
            ck("Sandwich Griller" in txt, f"PDF lost the specification ({rt})")
            ck("2 Nos." in txt, f"PDF lost the quantity/unit ({rt})")
            ck("Cooking appliances" in txt, f"PDF lost the grouping ({rt})")
            # Sentence case is preserved AND the amount is canonical money:
            # ONE formatter, Indian grouping, "Rs. " prefix, no "/-" tail.
            ck("subject to min. of Rs. 10,000" in txt,
               f"PDF did not print the excess in canonical sentence case ({rt})")
            ck("EXCESS-5%" not in txt, f"PDF printed the shouted excess ({rt})")
            ck("<b>" not in txt and "\x00" not in txt, f"PDF markup/NUL ({rt})")

            from docx import Document
            d = Document(doc)
            dtxt = "\n".join(p.text for p in d.paragraphs)
            for t in d.tables:
                for r in t.rows:
                    for c in r.cells:
                        dtxt += "\n" + c.text
            ck("Alpha Grill 2000" in dtxt, f"DOCX lost the item name ({rt})")
            ck("Sandwich Griller" in dtxt, f"DOCX lost the specification ({rt})")
            ck("2 Nos." in dtxt, f"DOCX lost the quantity/unit ({rt})")
            ck("subject to min. of Rs. 10,000" in dtxt,
               f"DOCX did not print the excess in canonical sentence case ({rt})")
            ck("<b>" not in dtxt and "\x00" not in dtxt, f"DOCX markup/NUL ({rt})")
    finally:
        _el.load_project_env = _orig
        os.environ.pop("REPORTS_DIR", None)


# ── production code carries no case-specific value ─────────────────────────
def t_no_hardcoding():
    """No case-specific value may sit in a string the code actually USES.

    Docstrings and comments are documentation (they carry worked examples on
    purpose) and are excluded: only live string literals are scanned.
    """
    import ast
    import glob
    banned = re.compile(
        r"Electric Generation Station\s*[-–]\s*(Solar|Wind)|akhandhana|"
        r"Warehouse\s*5\b", re.I)
    for f in glob.glob("backend/**/*.py", recursive=True):
        if "__pycache__" in f:
            continue
        try:
            tree = ast.parse(io.open(f, encoding="utf-8", errors="ignore").read())
        except SyntaxError:
            continue
        docs = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)):
                body = getattr(node, "body", None)
                if body and isinstance(body[0], ast.Expr) and \
                        isinstance(body[0].value, ast.Constant) and \
                        isinstance(body[0].value.value, str):
                    docs.add(id(body[0].value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and id(node) not in docs:
                m = banned.search(node.value)
                if m:
                    ck(False, "case-specific value in live code: "
                              f"{f}:{node.lineno} {m.group(0)!r}")


if __name__ == "__main__":
    t_items()
    t_items_reach_field()
    t_items_render()
    t_no_project_templates()
    t_prompts_carry_no_project_type()
    t_project_evidence_gate()
    t_business_from_evidence_not_project(
        "Example Widget Works Pvt Ltd manufactures industrial widgets and gearboxes.")
    t_business_generic_cases()
    t_excess_case()
    t_regarding()
    t_insured_claim_uses_estimate()
    t_claim_vs_estimate_separate()
    t_ila_bullets()
    t_ila_delay_within_ceiling()
    t_security()
    t_render_formats()
    t_no_hardcoding()

    print(f"checks: {N}   failed: {len(FAIL)}")
    for f in FAIL:
        print("  FAIL:", f)
    sys.exit(1 if FAIL else 0)
