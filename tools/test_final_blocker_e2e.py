"""Twenty offline scenarios through the REAL production path, checked by destination.

Per scenario: source files on disk -> the real prefetch (precompute_report_assets:
parsing, source roles, document extraction answered by a scripted provider, policy
structure, the deterministic excess inventory, chronology, affected items,
statement, the common narrative, persistence) -> POST narrative (the report-type
narrative, scripted) -> GET (what the Report Builder is handed) -> generation with
the Builder's own payload -> DOCX + PDF -> the artifacts re-read.

Every value is checked UNDER ITS LABELLED DESTINATION in each artifact
(render_fact_audit.rendered_fields), never by whole-document text presence, and
DOCX and PDF must carry the same checked facts. The acceptance invariants are
counted across the corpus and written to audit/final_blocker_acceptance.json.

Offline: the socket layer and every provider entry point are poisoned; storage is a
temporary tree; no real case is read. venv\\Scripts\\python.exe tools\\test_final_blocker_e2e.py
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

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
for _d in ('doc_repo', 'field_cache', 'storage', 'uploads', 'reports', 'report_count'):
    (BASE / _d).mkdir(exist_ok=True)
os.environ.update(DOC_REPO_DIR=str(BASE / 'doc_repo'), FIELD_CACHE_DIR=str(BASE / 'field_cache'),
                  STORAGE_DIR=str(BASE / 'storage'), POLICY_ENGINE='v1')
import backend.db.user_overrides_db as UO
UO._DB_PATH = str(BASE / 'storage' / 'chat.db')         # never the real overrides store
import backend.rag.report_prefetch as RP
RP._report_count_dir = lambda sid: str(BASE / 'report_count' / sid)
import backend.rag.business_lookup as BL
BL.lookup_insured_business = lambda name: ''
import backend.llm.router as RT
from backend.api import report as R
from backend.rag.fact_audit import _retained
from backend.rag.render_fact_audit import audit_artifact, rendered_fields

CHECKS = 0
FAILS = []
METRICS = dict(EXCESS_SOURCE_CANDIDATES=0, EXCESS_SOURCE_CANDIDATES_MISSING=0, MATERIAL_FACTS=0,
               MATERIAL_FACTS_ACCOUNTED=0, MATERIAL_FACTS_UNACCOUNTED=0, SUPPORTED_FIELDS_MISSING=0,
               FABRICATED_STATEMENT_COUNT=0, FALSE_STATEMENT_PREAMBLE=0,
               UNRELATED_INVENTORY_IN_AFFECTED_ITEMS=0, UNSUPPORTED_CROSS_PERIL_COUNT=0,
               DOCX_PDF_FACTUAL_MISMATCH=0, READ_TIME_PAID_CALLS=0, WRONG_AMOUNT_ROLE=0,
               WITHHELD_VALUE_PRINTED=0, CASE_CROSS_TALK=0, SCENARIOS_COMPLETED=0)
METRICS.update(SUPPORTED_SI_MISSING=0, WRONG_DESTINATION_FACTS=0,
               SHORTAGE_PROMOTED_TO_DAMAGE=0, BUILDER_FACTS_MISSING=0)
RESULTS = []


def ck(value, detail, metric=None):
    global CHECKS
    CHECKS += 1
    if not value:
        FAILS.append(str(detail)[:700])
        if metric:
            METRICS[metric] += 1


class Scripted:
    """Recorded provider answers matched on the prompt's own words. Counts every
    call; an unknown prompt family is recorded and answered blank (the pipeline's
    own fail-closed behaviour), never invented."""
    def __init__(self, answers, narrative, statement):
        self.answers, self.narrative, self.statement = answers, narrative, statement
        self.calls, self.unknown = [], []

    def cached_complete(self, prompt, cache_context='', task='deep', max_tokens=2048, system='', **kw):
        p = str(prompt)
        self.calls.append(p[:120])
        if 'TRANSCRIBE the written STATEMENT' in p:
            return json.dumps(self.statement)
        if 'FIRE REPORT FACTS' in p:
            return '{}'
        if p.startswith('Read the WHOLE policy schedule') or p.startswith('Read the policy schedule'):
            return json.dumps(self.answers['policy_structure'])
        # Narrative requests also quote source filenames in their evidence.
        # Match the operation before looking for an extraction filename: a
        # structured fact JSON object is not a narrative response.
        if p.startswith('Write') or any(x in p for x in ('Occurrence of Loss & Observation', 'POLICY PURVIEW',
                                                        'preamble')):
            return self.narrative
        for filename, facts in self.answers.items():
            if filename != 'policy_structure' and ("'" + filename + "'") in p:
                return json.dumps(facts)
        if 'You are re-checking which rows' in p:
            return ''                         # no verdict: every provision requires confirmation
        if p.startswith(('Extract specifics from documents', 'Extract one report field')):
            return ''                         # the legacy recovery pass: nothing more is recorded
        if "'About the Insured'" in p:
            return ''                         # no document states the insured's business
        self.unknown.append(p[:160])
        return ''

    def complete(self, prompt, task='deep', max_tokens=2048, system='', **kw):
        return self.cached_complete(prompt, '', task, max_tokens, system)


# (name, department, sub type, affected item, the account the documents record)
CASES = [
 ('Fire accidental impact', 'Fire', 'Fire', 'reefer container door', 'An unknown trailer reportedly hit the front side of the reefer container door.'),
 ('Fire actual fire', 'Fire', 'Fire', 'warehouse wiring', 'The insured reported that a fire burnt the warehouse wiring.'),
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
 ('Cropped statement source', 'Fire', 'Fire', 'door panel', 'The guard reported damage to the door panel. The statement source is cropped.'),
 ('Conflicting dates', 'Engineering', 'WTG', 'rotor', 'The operator reported damage to the rotor.'),
 ('Third-party property uncertain interest', 'Fire', 'Fire', 'visitor vehicle', 'The guard reported damage to the visitor vehicle. The property belongs to a third party; insurable interest requires confirmation.'),
 ('Preliminary estimate, repair estimate and formal claim', 'Engineering', 'WTG', 'transformer', 'The operator reported damage to the transformer.'),
 ('Long affected-items table', 'Engineering', 'WTG', 'damaged unit', 'The operator reported damage to the listed units.'),
]

# Excess wording in the shapes real schedules print it (no case literal).
DASHED_EXCESS = ('--- Sec I: Physical damage to equipment within the terminal ---\n'
                 'Total Asset Value under Sec I: INR 9,00,00,000 (liability limited to Rs. 5,00,00,000/- for AOA/AOY)\n'
                 '--- Excess under Sec I ---\n'
                 '- AOG perils: 5% of claim amount subject to min. Rs. 1,00,000\n'
                 '- Other than AOG: Rs. 50,000\n'
                 '--- Sec II: Third Party Liability ---\n'
                 'Top Location limit: Rs. 30,00,00,000\n'
                 '--- Excess under Sec II ---\n'
                 '- Laden Reefer Container: 5% of claim amount subject to min. Rs. 1,00,000\n'
                 '- Other than above: Rs. 50,000\n'
                 'It covers liability of cargo and containers in the insured\'s care and custody.\n')
TRANSPOSED_EXCESS = ('\n[TABLE]\nEXCESS for Section I and II : |  |  | \nSl. No. | For Storage &\nErection Claims | For Testing\n'
                     'Claims | For Acts of God\nClaims\n1 | 5 % of the claim\namount subject to a\nminimum of ` 75000 | '
                     '5 % of the claim\namount subject to a\nminimum of ` 200000 | 10 % of the claim\namount subject to a\n'
                     'minimum of ` 3,00,000\n[/TABLE]\n')
PACKAGE_EXCESS = ('Deductibles: The following first amounts of each and every loss shall be borne by the Insured: '
                  'SECTION I - Fire & Allied Perils Insurance: Excess of Rs. 5,000 for each claim '
                  'SECTION III - Machinery Breakdown: For Furnace Transformers 2% of Sum insured subject to minimum '
                  'Rs. 2,500/- for each and every occurrence. For all other items 1% of Sum Insured subject to a '
                  'minimum of Rs. 2,500/- for each and every occurrence. SECTION V - Burglary Insurance: 5% of the '
                  'claim amount subject to minimum of Rs.5,000/- for each and every occurrence. SECTION VI - Money '
                  'Insurance: 5% of the claim amount subject to minimum of Rs.5,000/- for each and every occurrence. '
                  'Important Note: subject to the policy wordings. ' + 'Synthetic policy wording continues. ' * 6)


def case_files(number, name, dept, subtype, item, account):
    policy_no = 'SYN-FINAL-%03d' % number
    facts = dict(policy_no=policy_no, policy_period='01-01-2026 to 31-12-2026',
                 insured='Synthetic Industries Limited', insurer='Synthetic Assurance Limited',
                 type_of_policy='Marine Cargo Policy' if dept == 'Marine' else 'Equipment Damage Policy')
    si_rows = [dict(description=item, amount='1,00,000', level=1, section='Section I', value_kind='main_si')]
    excess = 'Section I\nExcess: 5% subject to minimum INR 10000\n'
    if number == 1:
        excess = DASHED_EXCESS
        si_rows += [dict(description=label, amount=amount, level=1, section=section, value_kind=kind)
                    for label, amount, section, kind in (
                        ('Declared value', '9,00,000', 'Section I', 'main_si'),
                        ('Location limit', '8,00,000', 'Section I', 'limit'),
                        ('AOA limit', '2,00,000', 'Section II', 'limit'),
                        ('AOY limit', '3,00,000', 'Section II', 'limit'),
                        ('Liability limit', '4,00,000', 'Section II', 'limit_of_liability'),
                        ('Extension sublimit', '50,000', 'Section IV', 'sub_limit'),
                        ('Aggregate limit', '6,00,000', 'Section IV', 'limit'))]
    if number == 10:
        si_rows.append(dict(description='Liability', amount='3,00,000', level=1, section='Section II', value_kind='main_si'))
        excess += 'Section II\nLiability excess: 2% subject to minimum CHF 750\n' + TRANSPOSED_EXCESS
    if number == 9:
        excess = PACKAGE_EXCESS
    policy = 'POLICY SCHEDULE\n' + '\n'.join(k.replace('_', ' ') + ': ' + v for k, v in facts.items()) + '\n'
    policy += '\n'.join(r['section'] + '\nSum insured ' + r['description'] + ': INR ' + r['amount'] for r in si_rows)
    policy += '\n' + excess
    if number == 15:
        policy += '\nबीमा पॉलिसी / Policy schedule\n'
    rows = [dict(item=item, quantity='1', unit='No.', condition='Damaged')]
    if number == 20:
        rows = [dict(item='Damaged unit %03d' % i, quantity='1', unit='No.', condition='Damaged') for i in range(1, 81)]
    if number == 13:
        rows += [dict(item='Cargo cartons', quantity='20', condition='Intact'),
                 dict(item='Short cartons', quantity='2', category='Tally shortage', condition='Short received')]
    jir = dict(date_of_loss='04-10-2026', location_of_loss='Synthetic premises', item_quantities=rows,
               reported_loss=account)
    jir_text = ('JOINT INSPECTION REPORT\nDate of loss: 04-10-2026\nLocation of loss: Synthetic premises\n'
                + account + '\n' + '\n'.join(' | '.join(str(v) for v in r.values()) for r in rows))
    if number == 19:
        jir.update(estimated_loss='INR 20000')
        jir_text += '\nPreliminary estimate: INR 20000'
    documents = {('policy.pdf' if number == 14 else 'policy.txt'): policy, 'jir.txt': jir_text}
    answers = {('policy.pdf' if number == 14 else 'policy.txt'): facts, 'jir.txt': jir,
               'policy_structure': dict(facts=facts, sum_insured_rows=si_rows)}
    statement = 'I did not see a collision.'
    if number == 11:
        documents['statement.txt'] = 'Statement of eyewitness\n' + statement
        answers['statement.txt'] = {'statement_summary': statement, 'statement_by': 'Security Guard'}
    if number == 16:
        documents['cropped_statement.png'] = 'Statement of eyewitness\nI saw the [cropped]'
        answers['cropped_statement.png'] = {'statement_summary': 'I saw the [cropped]'}
    if number == 17:
        documents['intimation.txt'] = 'Claim intimation\nDate of loss: 05-10-2026\nIncident reported by insured.'
        answers['intimation.txt'] = {'date_of_loss': '05-10-2026'}
    if number == 19:
        documents['repair_quotation_invoice.txt'] = ('Repair quotation\nRepairer: Synthetic Repairs\nRepair estimate: INR 24000\n'
                                                     'Claim bill: INR 27000')
        answers['repair_quotation_invoice.txt'] = {'repair_estimate': 'INR 24000', 'claim_bill_amount': 'INR 27000'}
        documents['intimation.txt'] = 'Claim intimation\nIntimated loss: INR 22000'
        answers['intimation.txt'] = {'reported_loss_amount': 'INR 22000'}
    if dept == 'Marine':
        documents['consignment_note_gr.txt'] = ('LORRY RECEIPT / CONSIGNMENT NOTE\nGR No: SYN-GR-%03d\nGR date: 01-10-2026\n'
                                                'Consignor: Synthetic Exporters Limited\nConsignee: Synthetic Traders Limited\n'
                                                'Transporter: Synthetic Carriers\nVehicle No: SY01AB%04d\n'
                                                'Goods: Packed machine parts in cartons\nPackages: 22 cartons\n'
                                                'From: Synthetic Port To: Synthetic City' % (number, number))
        answers['consignment_note_gr.txt'] = dict(lr_no='SYN-GR-%03d' % number, lr_date='01-10-2026',
                                                  consignor='Synthetic Exporters Limited',
                                                  consignee='Synthetic Traders Limited',
                                                  transporter='Synthetic Carriers', vehicle_no='SY01AB%04d' % number,
                                                  cargo_description='Packed machine parts in cartons',
                                                  packages='22 cartons', transit_from='Synthetic Port',
                                                  transit_to='Synthetic City')
        documents['invoice.txt'] = 'INVOICE\nInvoice No: SYN-INV-%03d\nInvoice date: 01-10-2026' % number
        answers['invoice.txt'] = dict(invoice_no='SYN-INV-%03d' % number, invoice_date='01-10-2026')
    stmt = {'found': False}
    if number == 11:
        stmt = dict(found=True, source_document='statement.txt', source_pages='1', source_language='English',
                    transcription_original='Statement of eyewitness\n' + statement,
                    translation_english='Statement of eyewitness\n' + statement, speaker_role='Security Guard')
    if number == 16:
        stmt = dict(found=True, source_document='cropped_statement.png', source_pages='1', source_language='English',
                    transcription_original='I saw the [cropped]', translation_english='I saw the [cropped]')
    return policy_no, documents, answers, stmt, statement


def write_sources(folder, number, documents):
    """The files as an upload holds them; a PNG and a mixed native / scanned PDF
    through their own intake (OCR answered locally)."""
    folder.mkdir(parents=True)
    ocr = {}
    for filename, content in documents.items():
        path = folder / filename
        if filename.endswith('.png'):
            from PIL import Image
            Image.new('RGB', (120, 60), 'white').save(path)
            ocr[filename] = content
        elif filename.endswith('.pdf'):
            import fitz
            book = fitz.open()
            book.new_page().insert_textbox(fitz.Rect(30, 30, 540, 740), content)
            book.new_page()
            book.save(path)
            book.close()
            ocr[filename] = content
        else:
            path.write_text(content, encoding='utf-8')
    return ocr


def fake_pdf(content):
    def run(path, *a, **k):
        return {'pages': [{'page': 1, 'text': content, 'method': 'native_pdf'},
                          {'page': 2, 'text': 'Section II\nStorage excess: CHF 500', 'method': 'fake_ocr'}]}
    return run


def flat(text):
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def dest(report, text, key):
    return rendered_fields(report, text).get(key, '')


for number, (name, dept, subtype, item, account) in enumerate(CASES, 1):
    sid = 'synthetic_final_%03d' % number
    policy_no, documents, answers, stmt_answer, statement = case_files(number, name, dept, subtype, item, account)
    folder = BASE / 'uploads' / sid
    ocr = write_sources(folder, number, documents)
    router = Scripted(answers, account, stmt_answer)
    RT.get_router = lambda *a, **k: router
    try:
        patches = [patch('backend.ocr.engine.extract_image_text', side_effect=lambda *a, **k: ocr.get(
            os.path.basename(str(a[0])) if a else '', next(iter(ocr.values()), '')))]
        if number == 14:
            patches.append(patch('backend.ocr.engine.extract_pdf_text',
                                 side_effect=fake_pdf(documents['policy.pdf'])))
        for p in patches:
            p.start()
        try:
            out = RP.precompute_report_assets(sid, None, include_observation=True, department=dept,
                                              report_type='ILA', sub_type=subtype)
        finally:
            for p in patches:
                p.stop()
        ck(out.get('status') == 'ready', (name, 'prefetch ready', out.get('status'), out.get('error')))
        ck(not router.unknown, (name, 'only scripted prompt families', router.unknown[:3]))
        from backend.rag.doc_repo import load_repo
        repo = load_repo(sid) or {}
        ck(repo.get('doc_types', {}).get('jir.txt') == 'JIR', (name, 'source roles', repo.get('doc_types')))
        # the Report Builder: explicit narrative preparation, then a read
        args = dict(report_type='ILA', sub_type=subtype, department=dept)
        R.prepare_report_narrative(sid, **args)
        handed = R.get_prefetch_status(sid, **args)['prefetch']['fields']
        before = len(router.calls)
        req = R.ReportRequest(session_id=sid, manual_fields=copy.deepcopy(handed), header_overrides={}, **args)
        report = R._generate_report_impl(req)['report']
        docx = R._render_docx(copy.deepcopy(report), sid)
        pdf = R._render_pdf(copy.deepcopy(report), sid)
        reads = len(router.calls) - before
        ck(reads == 0, (name, 'GET / generation / rendering made a provider call', reads), 'READ_TIME_PAID_CALLS')
        raw = report['raw_fields']
        dt, pt = FX.docx_text(docx), FX.pdf_text(pdf)

        # ── lifecycle and fact accounting ───────────────────────────────────
        gates = json.loads(raw.get('_lifecycle_gates') or '{}')
        need = ('POST_INGEST', 'POST_EXTRACTION', 'POST_POLICY', 'PRE_NARRATIVE', 'POST_NARRATIVE', 'PRE_RENDER')
        ck(set(need) <= set(gates), (name, 'every lifecycle transition recorded', sorted(gates)))
        ck(not [s for s, g in gates.items() if isinstance(g, dict) and g.get('error')],
           (name, 'no gate failed', {s: g.get('error') for s, g in gates.items() if isinstance(g, dict) and g.get('error')}))
        canon = report['quality'].get('fact_gate') or {}
        METRICS['MATERIAL_FACTS'] += int(canon.get('material_facts') or 0)
        METRICS['MATERIAL_FACTS_ACCOUNTED'] += int(canon.get('accounted') or 0)
        METRICS['MATERIAL_FACTS_UNACCOUNTED'] += int(canon.get('unaccounted') or 0)
        METRICS['SUPPORTED_FIELDS_MISSING'] += int(canon.get('supported_fields_missing') or 0)
        ck(canon.get('unaccounted') == 0 and canon.get('supported_fields_missing') == 0,
           (name, 'canonical accounting', canon.get('failed')))
        artifacts = {}
        for kind, path in (('docx', docx), ('pdf', pdf)):
            gate = audit_artifact(report, path)
            ck(gate is not None, (name, kind, 'artifact gate ran'))
            gate = gate or {}
            artifacts[kind] = {k: gate.get(k) for k in ('material_facts', 'accounted', 'unaccounted',
                                                         'supported_fields_missing', 'withheld_but_printed', 'passed')}
            METRICS['WITHHELD_VALUE_PRINTED'] += int(gate.get('withheld_but_printed') or 0)
            ck(gate.get('unaccounted') == 0 and gate.get('supported_fields_missing') == 0,
               (name, kind, 'artifact accounting', [(f['semantic_type'], f['status'], f['report_destination'])
                                                    for f in gate.get('facts') or []
                                                    if f['status'] in ('UNACCOUNTED', 'WITHHELD_BUT_PRINTED')]))
        ck(json.loads(raw['_canonical_fact_ledger']) == __import__('backend.rag.fact_audit', fromlist=['x'])
           .canonical_ledger(load_repo(sid) or {}, dept), (name, 'the ledger survives formatting unchanged'))

        # ── destination-aware facts, DOCX = PDF ─────────────────────────────
        checked = {}

        def at(key, value, label, *, metric=None, absent=False):
            got = []
            for kind, text in (('docx', dt), ('pdf', pt)):
                d = dest(report, text, key)
                hit = _retained(value, [d])
                got.append(hit)
                ck(hit != absent, (name, kind, label, key, value, flat(d)[:240]), metric)
                if hit == absent:
                    METRICS['WRONG_DESTINATION_FACTS'] += 1
            checked[(key, str(value))] = got
            if got[0] != got[1]:
                METRICS['DOCX_PDF_FACTUAL_MISMATCH'] += 1
        at('policy_no', policy_no, 'policy number')
        policy_type = answers[next(k for k in documents if k.startswith('policy.'))]['type_of_policy']
        at('type_of_policy', policy_type, 'specific policy type')
        at('policy_period', '01-01-2026', 'policy inception')
        at('policy_period', '31-12-2026', 'policy expiry')
        for key, value in (('policy_no', policy_no), ('type_of_policy', policy_type)):
            ck(_retained(value, [handed.get(key, '')]), (name, 'Builder', key), 'BUILDER_FACTS_MISSING')
        expected_si = answers['policy_structure']['sum_insured_rows']
        si_key = 'fire_si_rows' if dept == 'Fire' else 'policy_reference_values'
        for row in expected_si:
            for value in (row['description'], row['amount'], row['section']):
                at(si_key, value, 'supported recorded SI at its labelled destination', metric='SUPPORTED_SI_MISSING')
            for stage, values in (('Builder', handed), ('canonical', raw)):
                ck(_retained([row['description'], row['amount']], [values.get('policy_reference_values', '')]),
                   (name, stage, 'unresolved SI retained', row), 'SUPPORTED_SI_MISSING')
        for kind, text in (('docx', dt), ('pdf', pt)):
            si_text = dest(report, text, si_key)
            ck('To Be Filled By User' not in si_text, (name, kind, 'supported SI is not a placeholder'),
               'SUPPORTED_SI_MISSING')
            if dept == 'Fire':
                ck('requires confirmation' in si_text.lower(), (name, kind, 'SI applicability explicit'))
                total_text = dest(report, text, 'fire_total_sum_insured')
                # This row may end at a page boundary; the following page's
                # missing reference-number header is not part of the SI value.
                ck(flat(total_text).lower().startswith('requires confirmation; see the recorded policy values below.'),
                   (name, kind, 'an unresolved total is a confirmation state, not a blank slot'), 'SUPPORTED_SI_MISSING')
        if dept == 'Fire':
            ck('requires confirmation' in str(handed.get('fire_total_sum_insured') or '').lower(),
               (name, 'Builder total also carries the confirmation state'), 'SUPPORTED_SI_MISSING')
        if number == 1:
            for label in ('declared value', 'location limit', 'limit, any one accident', 'aggregate limit',
                          'limit of liability', 'sub-limit', 'sum insured'):
                at(si_key, label, 'SI types stay distinct', metric='SUPPORTED_SI_MISSING')
            ck(not re.search(r'\d', str(raw.get('fire_total_sum_insured') or '')) and not raw.get('sum_insured'),
               (name, 'unresolved figures never become a selected headline or total'))
        at('date_of_loss', '04-10-2026' if number != 17 else (
            '05-10-2026' if '05-10-2026' in flat(dest(report, dt, 'date_of_loss')) else '04-10-2026'), 'date of loss')
        aff_key = 'affected_items_rows'
        at(aff_key, item if number != 20 else 'Damaged unit 080', 'affected item')
        if number != 20:
            at(aff_key, 'Damaged', 'the row\'s recorded damage condition')
        # every located excess provision, figure by figure, in the inventory row
        from backend.rag.repo_fill import _schedule_docs
        cands = [r for fn in _schedule_docs(repo) for r in (repo['documents'][fn].get('excess_candidates') or [])]
        METRICS['EXCESS_SOURCE_CANDIDATES'] += len(cands)
        ck(cands, (name, 'the policy\'s excess provisions were located'))
        for c in cands:
            figures = re.findall(r'\d[\d,]*(?:\.\d+)?\s*%?', re.sub(r'(?<=\d),(?=\d)', '', c['condition']))
            if dept == 'Fire':
                # 2026-10-14 (Fire ILA presentation): the approved Fire ILA prints no
                # 'Excess provisions recorded in the policy' row; every located provision
                # stays in its canonical field (Builder, audit, policy reasoning) --
                # retained, never lost and never printed as the applicable excess
                ck(_retained([f.replace(' ', '') for f in figures], [str(raw.get('policy_excess_inventory') or '')]),
                   (name, 'excess provision not retained internally', c['condition']),
                   'EXCESS_SOURCE_CANDIDATES_MISSING')
                continue
            missing = [kind for kind, text in (('docx', dt), ('pdf', pt))
                       if not _retained([f.replace(' ', '') for f in figures], [dest(report, text, 'policy_excess_inventory')])]
            ck(not missing, (name, 'excess provision missing', c['condition'], missing), 'EXCESS_SOURCE_CANDIDATES_MISSING')
        if dept == 'Fire':
            ck(all('EXCESS PROVISIONS RECORDED IN THE POLICY' not in flat(t) for t in (dt, pt)),
               (name, 'no recorded-provisions inventory row in the Fire ILA'))
        for kind, text in (('docx', dt), ('pdf', pt)):
            app = flat(dest(report, text, 'applicable_excess') + ' ' + dest(report, text, 'fire_excess_rows'))
            ck(re.search(r'requires confirmation', app, re.I), (name, kind, 'applicability stays unresolved', app[:200]))
        if number == 1:
            ck(len(cands) == 4, (name, 'dashed native shape: four provisions', [c['condition'] for c in cands]))
        if number == 10:
            ck(len(cands) == 5, (name, 'two sections + three transposed categories', [c['condition'] for c in cands]))
        if number == 9:
            ck(len(cands) == 5, (name, 'package schedule: five section-wise entries', [c['condition'] for c in cands]))
        if number == 14:
            ck(any('Storage excess' in c['condition'] for c in cands), (name, 'the scanned page\'s provision'))

        # ── statement: actual testimony only, never fabricated ──────────────
        if number == 11:
            at('fire_eyewitness', statement, 'the actual statement between Quote and Unquote')
            ck(all('statement of the security guard' in t.lower() for t in (dt, pt)),
               (name, 'the preamble names the statement\'s own author'))
        else:
            for kind, text in (('docx', dt), ('pdf', pt)):
                ck(statement not in text, (name, kind, 'no fabricated statement'), 'FABRICATED_STATEMENT_COUNT')
                ck(not re.search(r'(?:recorded|obtained|took)\s+(?:the|his|her)\s+statement', text, re.I),
                   (name, kind, 'no statement-recording claim without a statement'), 'FALSE_STATEMENT_PREAMBLE')
        if number == 16:
            # 2026-10-14 (statement contract fire-stmt-2): a genuine statement whose
            # source is incomplete keeps its section with the completeness status --
            # the words the source carries, the hole marked, nothing invented -- as a
            # labelled draft; a FINAL issue waits (it used to be withheld entirely)
            from backend.rag import statement_fidelity as SFC
            rec = (SFC.container(handed.get('fire_statement'))['statements'] or [{}])[0]
            ck((rec.get('fidelity') or {}).get('status') not in (None, 'VERIFIED'),
               (name, 'the cropped statement requires verification in the Builder', rec.get('fidelity')))
            for kind, text in (('docx', dt), ('pdf', pt)):
                t = flat(text)
                q = t.find('Quote ')
                # the narrative contract (2026-11-20): no completeness / review status prints; the
                # gap stays marked IN the quotation, the status in the record + release gate
                ck(q > 0 and 'I saw the [cropped]' in t[q:] and t.find('Incomplete') < 0
                   and t.find('requires source verification') < 0,
                   (name, kind, 'the incomplete statement prints with its gap marked in place, no status notice, nothing invented'),
                   'FABRICATED_STATEMENT_COUNT')
            ck({'STATEMENT_INCOMPLETE', 'STATEMENT_REVIEW_REQUIRED'}
               <= {b['code'] for b in (report.get('release') or {}).get('statement_blockers') or []},
               (name, 'a FINAL issue waits for the complete, reviewed statement'))

        # ── affected items: only affected property ──────────────────────────
        if number == 13:
            for kind, text in (('docx', dt), ('pdf', pt)):
                aff = flat(dest(report, text, aff_key))
                ck('Cargo cartons' not in aff and 'Short cartons' not in aff,
                   (name, kind, 'no intact cargo / shortage promoted', aff[:200]), 'UNRELATED_INVENTORY_IN_AFFECTED_ITEMS')
                ck('Short cartons' not in aff, (name, kind, 'shortage stays out of damage'), 'SHORTAGE_PROMOTED_TO_DAMAGE')
            at('shortage_details', 'Short cartons', 'the shortage in its own field')
            at('cargo_condition', 'Cargo cartons', 'the intact cargo in its own field')
        if dept == 'Marine':
            at('consignor', 'Synthetic Exporters Limited', 'consignor')
            at('consignee', 'Synthetic Traders Limited', 'consignee')
            at('lr_no', 'SYN-GR-%03d' % number, 'consignment note')
            at('transporter', 'Synthetic Carriers', 'carrier')
            at('vehicle_no', 'SY01AB%04d' % number, 'vehicle')
            at('invoice_no', 'SYN-INV-%03d' % number, 'invoice')
            at('packages', '22 cartons', 'packages belong to shipment')
            ck('Synthetic Port' not in str(raw.get('appointed_by') or ''),
               (name, 'GR From is not Appointed By'))
            for kind, text in (('docx', dt), ('pdf', pt)):
                ck(not re.search(r'PROJECT DETAILS|DETAIL ABOUT THE SECURITY', text),
                   (name, kind, 'no Engineering-only section in a cargo report'))
        if number == 20:
            for kind, text in (('docx', dt), ('pdf', pt)):
                aff = dest(report, text, aff_key)
                ck(all(('Damaged unit %03d' % i) in aff for i in range(1, 81)), (name, kind, 'all 80 rows'))

        # ── amounts: each role in its own destination ───────────────────────
        if number == 19:
            at('initial_estimate', '20000', 'preliminary estimate')
            at('repair_estimate', '24000', 'repair estimate')
            at('claim_bill_amount', '27000', 'formal claim')
            at('md_intimated_loss', '22000', 'intimated loss')
            for wrong, value in (('initial_estimate', '27000'), ('claim_bill_amount', '20000'),
                                 ('repair_estimate', '27000'), ('initial_estimate', '24000')):
                at(wrong, value, 'an amount in another role\'s destination', absent=True, metric='WRONG_AMOUNT_ROLE')

        # ── conflicts: surfaced to the surveyor, never resolved silently ────
        if number == 17:
            notes = str(handed.get('_fact_conflicts') or '')
            ck('04-10-2026' in notes and '05-10-2026' in notes and 'intimation.txt' in notes,
               (name, 'both dates and their sources in the Builder\'s reconciliation panel', notes))
            for kind, text in (('docx', dt), ('pdf', pt)):
                ck('FACT_CONFLICT' not in text and 'intimation.txt' not in text,
                   (name, kind, 'surveyor-only note never printed'))
        if number == 18:
            at('fire_circumstances', 'insurable interest requires confirmation', 'uncertain interest kept as stated')

        # ── cross-peril: an impact loss never reads as a fire ───────────────
        if number in (1, 11, 12, 16, 18):
            for kind, text in (('docx', dt), ('pdf', pt)):
                narrative = ' '.join(dest(report, text, k) for k in ('fire_circumstances', 'fire_nature_extent',
                                                                     'fire_observations'))
                ck(not re.search(r'\b(?:burnt|burned|charred|smoke|fire broke out|flames?)\b', narrative, re.I),
                   (name, kind, 'no fire language for a loss that was not a fire'), 'UNSUPPORTED_CROSS_PERIL_COUNT')

        # ── isolation: nothing of another scenario in this one ──────────────
        for other in range(1, len(CASES) + 1):
            if other != number:
                ck('SYN-FINAL-%03d' % other not in dt + pt, (name, 'another case\'s policy number', other), 'CASE_CROSS_TALK')
        METRICS['SCENARIOS_COMPLETED'] += 1
        evidence = BASE / ('scenario_%03d.json' % number)
        evidence.write_text(json.dumps(dict(report=report, builder=handed), ensure_ascii=False, indent=2), encoding='utf-8')
        RESULTS.append(dict(name=name, department=dept, sub_type=subtype, docx=str(docx), pdf=str(pdf),
                            state_evidence=str(evidence),
                            source_documents=list(documents), excess_candidates=len(cands),
                            canonical_gate={k: canon.get(k) for k in ('material_facts', 'accounted', 'unaccounted',
                                                                       'supported_fields_missing', 'dispositions')},
                            artifacts=artifacts, gates=sorted(gates),
                            destination_checks=len(checked)))
        print('DONE', number, name, flush=True)
    except Exception as exc:
        import traceback
        ck(False, (name, 'CRASH', traceback.format_exc()[-1600:]))
        print('CRASH', number, name, traceback.format_exc()[-1600:], flush=True)

ck(FX.NET['calls'] == 0, 'no real provider or network attempts')
summary = dict(scenarios=RESULTS, checks=CHECKS, failures=len(FAILS), metrics=METRICS)
Path('audit').mkdir(exist_ok=True)
Path('audit/final_blocker_acceptance.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
print(json.dumps(METRICS, indent=1))
if FAILS:
    for f in FAILS[:60]:
        print('FAIL', f)
    raise SystemExit('%d of %d checks failed' % (len(FAILS), CHECKS))
print(f'{CHECKS} checks, 0 failed')
