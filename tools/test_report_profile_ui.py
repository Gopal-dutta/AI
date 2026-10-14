"""Exercise the real Streamlit setup widgets with no backend or providers."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'frontend')]
from streamlit.testing.v1 import AppTest

APP = '''
import streamlit as st
from state.session import init_state, reset_rb
from views import report
init_state()
if st.session_state.pop('_test_reset', False):
    reset_rb()
report._source_documents = lambda: None
report.ws.report_profile = lambda: st.session_state.get('_test_profile', {})
report._setup()
'''
checks, failures = 0, []


def check(condition, message):
    global checks
    checks += 1
    print(('PASS ' if condition else 'FAIL ') + message)
    if not condition:
        failures.append(message)


def app(profile):
    at = AppTest.from_string(APP, default_timeout=30)
    at.session_state['_test_profile'] = profile
    return at.run()


for profile in ({}, {'status': 'CONFIRMATION_REQUIRED', 'claim_type': 'CUSTODY'},
                {'status': 'RESOLVED', 'department': 'Unsupported'}):
    at = app(profile)
    check(not at.exception, 'missing or unsupported profile renders without an invalid widget default')
    if not at.exception:
        check(at.button_group(key='setup_dept').value is None,
              'no automatic department for missing or unsupported profile')
        check(at.button(key='setup_go').disabled, 'report preparation waits for a valid selection')

at = app({'status': 'CONFIRMATION_REQUIRED'})
at.button_group(key='setup_dept').set_value('Fire').run()
check(not at.exception and not at.button(key='setup_go').disabled,
      'explicit Fire selection is usable')
at.button_group(key='setup_dept').set_value('Engineering').run()
check(not at.exception, 'Fire to Engineering does not reuse an invalid Fire subtype')
if not at.exception:
    check(at.button(key='setup_go').disabled, 'Engineering needs an explicit project subtype')
    at.button_group(key='setup_sub').set_value('WTG').run()
    check(not at.exception and not at.button(key='setup_go').disabled,
          'explicit Engineering and WTG selection is usable')
    at.session_state['_test_reset'] = True
    at.run()
    check(not at.exception and at.button_group(key='setup_dept').value is None,
          'reset removes the previous case department widget state')

for department in ('Fire', 'Marine', 'Engineering'):
    at = app({'status': 'RESOLVED', 'department': department})
    check(not at.exception and at.button_group(key='setup_dept').value == department,
          'supported resolved department renders: ' + department)

print('%d checks, %d failed' % (checks, len(failures)))
sys.exit(bool(failures))
