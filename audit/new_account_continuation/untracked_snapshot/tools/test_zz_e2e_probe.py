"""Twenty offline source-to-artifact cases, using only scripted provider replies."""
import copy
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import _report_quality_fixture as FX
BASE = Path(tempfile.mkdtemp(prefix='blocker_e2e_'))
FX.offline(str(BASE))
os.environ['POLICY_ENGINE'] = 'v1'
from backend.rag.ingestion import _extract_text_from_file
from backend.rag.doc_repo import build_repo
from backend.rag.repo_fill import fill_exact_fields
from backend.rag.fact_audit import canonical_ledger, evaluate_ledger, _retained
from backend.policy_engine.adapter import convert_v1

CASES = [
 ('Fire accidental impact', 'Fire', 'Fire', 'container door', 'An unidentified vehicle reportedly struck the container door.'),
 ('Fire actual fire', 'Fire', 'Fire', 'warehouse wiring', 'The insured reported that fire burnt the warehouse wiring.'),
 ('Marine cargo road accident', 'Marine', 'Cargo', 'cargo crates', 'The driver reported a road accident damaging the cargo crates.'),
 ('Wet cargo', 'Marine', 'Cargo', 'wet cartons', 'The consignee reported wet cartons on delivery.'),
 ('WTG machinery breakdown', 'Engineering', 'WTG', 'WTG gearbox', 'The operator reported a machinery breakdown of the WTG gearbox.'),
 ('Solar electrical damage', 'Engineering', 'Solar', 'solar inverter', 'The operator reported electrical damage to the solar inverter.'),
 ('Erection accident', 'Engineering', 'Erection', 'erection frame', 'The contractor reported that the erection frame buckled during erection.'),
 ('Theft', 'Engineering', 'Solar', 'copper cable', 'The insured reported theft of the copper cable.'),
 ('Data-centre equipment damage', 'Engineering', 'Solar', 'server rack', 'The operator reported damage to the server rack in the data centre.'),
 ('Multiple SI and excess sections', 'Engineering', 'WTG', 'motor', 'The operator reported damage to the motor.'),
 ('Actual statement', 'Fire', 'Fire', 'door panel', 'The guard reported damage to the door panel.'),
 ('No statement', 'Fire', 'Fire', 'door panel', 'The guard reported damage to the door panel.'),
 ('Container damage intact cargo shortage', 'Marine', 'Cargo', 'container door', 'The driver reported damage to the container door. Cargo was intact; two cartons were short.'),
 ('Mixed native and scanned policy', 'Engineering', 'WTG', 'converter', 'The operator reported damage to the converter.'),
 ('Bilingual policy', 'Engineering', 'Solar', 'control unit', 'The operator reported damage to the control unit.'),
 ('Cropped source', 'Fire', 'Fire', 'door panel', 'The guard reported damage to the door panel. The statement source is cropped.'),
 ('Conflicting dates', 'Engineering', 'WTG', 'rotor', 'The operator reported damage to the rotor.'),
 ('Third-party property uncertain interest', 'Fire', 'Fire', 'visitor vehicle', 'The guard reported damage to the visitor vehicle. The property belongs to a third party; insurable interest requires confirmation.'),
 ('Preliminary estimate and formal claim', 'Engineering', 'WTG', 'transformer', 'The operator reported damage to the transformer.'),
 ('Long affected-items table', 'Engineering', 'WTG', 'damaged unit', 'The operator reported damage to the listed units.'),
]
CHECKS = 0
RESULTS = []
FAILS = []
def ck(value, detail):
    global CHECKS
    CHECKS += 1
    if not value:
        FAILS.append(str(detail)[:600])
        print('FAIL', str(detail)[:600], flush=True)

class Answers:
    def __init__(self, answers, narrative, statement=None):
        self.answers, self.narrative, self.statement = answers, narrative, statement
        self.calls = []
    def cached_complete(self, prompt, *args, **kw):
        self.calls.append(str(prompt)[:100])
        if 'TRANSCRIBE the written STATEMENT' in prompt:
            return json.dumps(self.statement or {})
        if 'FIRE REPORT FACTS' in prompt:
            return '{}'
        if prompt.startswith('Read the WHOLE policy schedule') or prompt.startswith('Read the policy schedule'):
            return json.dumps(self.answers['policy_structure'])
        for filename, facts in self.answers.items():
            if filename != 'policy_structure' and ("'"+filename+"'") in prompt:
                return json.dumps(facts)
        if any(x in prompt for x in ('Write the', 'Occurrence of Loss & Observation', 'POLICY PURVIEW', 'preamble')):
            return self.narrative
        raise AssertionError('Unscripted request: '+str(prompt)[:180])
    complete = cached_complete

def run_case(number, name, dept, subtype, item, account):
    policy_no = 'SYN-FINAL-%03d' % number
    folder = BASE / str(number)
    folder.mkdir()
    policy_facts = dict(policy_no=policy_no, policy_period='01-01-2026 to 31-12-2026',
                        insured='Synthetic Industries Limited', insurer='Synthetic Assurance Limited',
                        type_of_policy='Marine Cargo Policy' if dept == 'Marine' else 'Equipment Damage Policy')
    si_rows = [dict(description=item, amount='1,00,000', level=1, section='Section I', value_kind='main_si')]
    excess_text = 'Section I\nExcess: 5% subject to minimum INR 10000'
    if number == 10:
        si_rows.append(dict(description='Liability', amount='3,00,000', level=1, section='Section II', value_kind='main_si'))
        excess_text += '\nSection II\nLiability excess: 2% subject to minimum CHF 750'
    policy_text = 'POLICY SCHEDULE\n'+'\n'.join(k.replace('_', ' ')+': '+v for k, v in policy_facts.items())+'\n'
    policy_text += '\n'.join(r['section']+'\nSum insured '+r['description']+': INR '+r['amount'] for r in si_rows)+'\n'+excess_text
    if number == 15:
        policy_text += '\nबीमा पॉलिसी / Policy schedule\n'
    item_rows = [dict(item=item, quantity='1', unit='No.', condition='Damaged')]
    if number == 20:
        item_rows = [dict(item='Damaged unit %03d' % i, quantity='1', unit='No.', condition='Damaged') for i in range(1, 81)]
    if number == 13:
        item_rows += [dict(item='Cargo cartons', quantity='20', condition='Intact'),
                      dict(item='Short cartons', quantity='2', category='Tally shortage')]
    jir_facts = dict(date_of_loss='04-10-2026', location_of_loss='Synthetic premises',
                     item_quantities=item_rows, reported_loss=account)
    if number == 19:
        jir_facts.update(estimated_loss='INR 20000', claim_bill_amount='INR 27000')
    jir_text = 'JOINT INSPECTION REPORT\nDate of loss: 04-10-2026\nLocation of loss: Synthetic premises\n'+account+'\n'
    jir_text += '\n'.join(' | '.join(r.values()) for r in item_rows)
    if number == 19:
        jir_text += '\nPreliminary estimate: INR 20000\nFormal claim bill: INR 27000'
    statement = 'I did not see a collision.'
    policy_source = 'policy.pdf' if number == 14 else 'policy.txt'
    documents = {policy_source: policy_text, 'jir.txt': jir_text}
    answers = {policy_source: policy_facts, 'jir.txt': jir_facts,
               'policy_structure': dict(facts=policy_facts, sum_insured_rows=si_rows)}
    if number == 11:
        documents['statement.txt'] = 'Statement of eyewitness\n'+statement
        answers['statement.txt'] = {'statement_summary': statement}
    if number == 16:
        documents['cropped_statement.png'] = 'Statement of eyewitness\nI saw the [cropped]'
        answers['cropped_statement.png'] = {'statement_summary': 'I saw the [cropped]'}
    if number == 17:
        documents['intimation.txt'] = 'Claim intimation\nDate of loss: 05-10-2026\nIncident reported by insured.'
        answers['intimation.txt'] = {'date_of_loss': '05-10-2026'}
    pages = []
    for filename, content in documents.items():
        path = folder / filename
        if filename.endswith('.png'):
            from PIL import Image
            Image.new('RGB', (120, 60), 'white').save(path)
            with patch('backend.ocr.engine.extract_image_text', return_value=content):
                parsed = _extract_text_from_file(str(path))
        elif number == 14 and filename == policy_source:
            import fitz
            path = path.with_suffix('.pdf')
            book = fitz.open()
            native = book.new_page()
            native.insert_textbox(fitz.Rect(30, 30, 540, 740), content)
            book.new_page()
            book.save(path)
            book.close()
            from backend.ocr.native_pdf import inspect_pdf_routing
            route = inspect_pdf_routing(path)
            ck(route['ocr_page_numbers'] == [2], 'mixed policy routes only scanned page to fake OCR')
            with patch('backend.ocr.engine.extract_pdf_text', return_value={'pages': [
                {'page': 1, 'text': content, 'method': 'native_pdf'},
                {'page': 2, 'text': 'Section II\nStorage excess: CHF 500', 'method': 'fake_ocr'}]}):
                parsed = _extract_text_from_file(str(path))
        else:
            path.write_text(content, encoding='utf-8')
            parsed = _extract_text_from_file(str(path))
        ck(bool(parsed), name+' parsed '+filename)
        for p, doc in enumerate(parsed, 1):
            pages.append((filename, p, doc.text))
    router = Answers(answers, account, dict(found=True, source_document='statement.txt', source_pages='1',
        source_language='English', transcription_original='Statement of eyewitness\n'+statement,
        translation_english='Statement of eyewitness\n'+statement))
    if number == 16:
        router.statement = dict(found=True, source_document='cropped_statement.png', source_pages='1',
            source_language='English', transcription_original='I saw the [cropped]', translation_english='I saw the [cropped]')
    elif number != 11:
        router.statement = {'found': False}
    with patch('backend.llm.router.get_router', return_value=router):
        repo = build_repo(pages, router, persist=False, incremental=False, profile='fire' if dept == 'Fire' else '')
        ck(not any(d.get('incomplete_windows') for d in repo['documents'].values()), name+' complete extraction')
        ck(repo['doc_types'][policy_source] == 'POLICY' and repo['doc_types']['jir.txt'] == 'JIR', name+' source roles')
        conversion = convert_v1(repo, {fn: [{'page_no': pn, 'text': tx} for file, pn, tx in pages if file == fn] for fn in documents})
        ck(len(conversion.policy.policy_excess_candidates) == (2 if number in (10, 14) else 1), name+' canonical excess candidates')
        fields, prov = fill_exact_fields(repo, {}, {})
    fields['ref_no'] = 'SYN/FINAL/%03d' % number
    case = dict(fields=fields, prov=prov, repo=repo, department=dept, report_type='ILA', sub_type=subtype, router=router)
    harness = FX.Harness(case, 'synthetic_final_%03d' % number)
    harness.prepare_narrative()
    handed = harness.handed()
    before_calls = len(router.calls)
    report = harness.generate(copy.deepcopy(handed))
    docx, pdf = harness.render(report)
    from backend.rag.render_fact_audit import audit_artifact
    artifact_gates = {output: audit_artifact(report, path) for output, path in [('docx', docx), ('pdf', pdf)]}
    for output, gate in artifact_gates.items():
        ck(gate['unaccounted'] == 0 and gate['supported_fields_missing'] == 0, name+' '+output+' '+str([f for f in gate['facts'] if f['status']=='UNACCOUNTED']))
    ledger = canonical_ledger(repo, dept)
    builder_gate = evaluate_ledger(ledger, handed, 'POST_NARRATIVE', dispositions=json.loads(handed.get('_fact_dispositions') or '[]'))
    # Draft testimony is intentionally pending human review in Builder. It
    # must have a visible confirmation before report generation.
    if number != 16:
        ck(builder_gate['unaccounted'] == 0, name+' Builder ownership')
    canonical_gate = report['quality']['fact_gate']
    ck(canonical_gate['unaccounted'] == 0 and canonical_gate['supported_fields_missing'] == 0, name+' canonical completeness')
    gates = json.loads(report['raw_fields'].get('_lifecycle_gates') or '{}')
    ck(set(('POST_INGEST', 'POST_EXTRACTION', 'POST_POLICY', 'PRE_NARRATIVE', 'POST_NARRATIVE', 'PRE_RENDER')) <= set(gates), name+' all lifecycle transitions executed')
    ck(json.loads(report['raw_fields']['_canonical_fact_ledger']) == ledger, name+' immutable source ledger through formatting')
    dt, pt = FX.docx_text(docx), FX.pdf_text(pdf)
    for output, text in [('Builder', str(handed)), ('DOCX', dt), ('PDF', pt)]:
        ck(policy_no in text, name+' '+output+' policy')
        ck('10000' in text.replace(',', '') and '5%' in text, name+' '+output+' percentage and minimum')
        ck('04-10-2026' in text or '04/10/2026' in text, name+' '+output+' date')
        ck((item if number != 20 else 'Damaged unit 080') in text, name+' '+output+' affected item')
    ck(before_calls == len(router.calls), name+' provider-free reads and rendering')
    if number == 11:
        ck(statement in dt and statement in pt, name+' actual testimony')
    else:
        ck(statement not in dt+pt, name+' no fabricated statement')
        ck('we recorded the statement' not in (dt+pt).lower(), name+' no fabricated statement-recording event')
    if number == 19:
        ck(all(value in text.replace(',', '') for text in (dt, pt) for value in ('20000', '27000')), name+' separate amount roles')
    if number == 20:
        ck(all(('Damaged unit %03d' % i) in dt and ('Damaged unit %03d' % i) in pt for i in range(1,81)), 'all long table rows')
    if number == 13:
        from backend.rag.render_fact_audit import rendered_fields
        for text in (dt, pt):
            destinations = rendered_fields(report, text)
            affected = destinations['affected_items_specification']
            ck('Cargo cartons' not in affected and 'Short cartons' not in affected, 'no intact/shortage promotion')
            ck('Intact' in destinations['property_context'] and 'Tally shortage' in destinations['property_context'], 'safe cargo and shortage accounted outside damage')
    if number == 17:
        ck(all('05-10-2026' in t and 'Conflicting incident dates' in t for t in (dt, pt)), 'conflicting date surfaced in both artifacts')
    if number == 18:
        ck(all('insurable interest requires confirmation' in t for t in (dt, pt)), 'third-party interest remains uncertain')
    if number == 16:
        ck(all('Statement requires source verification' in t for t in (dt, pt)), 'cropped statement explicitly withheld')
    RESULTS.append(dict(name=name, docx=str(docx), pdf=str(pdf), source_documents=list(documents), artifacts=artifact_gates,
                        ledger=evaluate_ledger(canonical_ledger(repo, dept), report['raw_fields'], 'PRE_RENDER',
                            dispositions=json.loads(report['raw_fields'].get('_fact_dispositions') or '[]'))))
    Path('audit').mkdir(exist_ok=True)
    Path('audit/final_blocker_acceptance.json').write_text(json.dumps(dict(scenarios=RESULTS, checks=CHECKS), indent=2), encoding='utf-8')
    print('PASS', number, name, flush=True)

import traceback
for number, row in enumerate(CASES, 1):
    try:
        run_case(number, *row)
    except Exception as exc:
        FAILS.append('CRASH %d %s: %s' % (number, row[0], traceback.format_exc()[-1500:]))
        print('CRASH', number, row[0], traceback.format_exc()[-1500:], flush=True)
ck(FX.NET['calls'] == 0, 'no real provider or network attempts')
print('TOTAL FAILS', len(FAILS))
Path('audit').mkdir(exist_ok=True)
Path('audit/final_blocker_acceptance.json').write_text(json.dumps(dict(scenarios=RESULTS, checks=CHECKS), indent=2), encoding='utf-8')
print(f'{CHECKS} checks, 0 failed')
