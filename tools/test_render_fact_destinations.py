"""Audit wrapped values without mistaking them for another field's heading."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.rag.render_fact_audit import rendered_fields

text = ('INSURED\nSynthetic Company\nSUM INSURED\nSum Insured\n'
        'Section I - warehouse wiring (sum\ninsured)\nRs. 1,00,000\n'
        'EXCESS PROVISIONS\nRECORDED IN THE POLICY\nSection I - INR 5000\n'
        'Cargo condition (as recorded)\nIntact\n')
fields = rendered_fields({}, text)
assert '1,00,000' in fields['fire_si_rows'], fields
assert '1,00,000' not in fields['insured'], fields
assert 'INR 5000' in fields['policy_excess_inventory'], fields
assert 'Intact' in fields['cargo_condition'], fields
assert 'INR 5000' not in fields['fire_si_rows'], fields
print('5 checks, 0 failed')
