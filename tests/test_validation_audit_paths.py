"""Old timestamp and new named/batched results remain visible to audit consumers."""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from _test_workspace import TestWorkspace


def load(name):
    path = Path(__file__).resolve().parents[1]/'tools'/(name+'.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AuditPathsTests(unittest.TestCase):
    def test_summary_creates_missing_output_directory(self):
        module = load('summarize_fire_final_offline')
        with TestWorkspace('housekeeping-new-summary') as work:
            root = work.path/'fixture'
            (root/'tools').mkdir(parents=True)
            (root/'tools/test_one.py').write_text('# synthetic suite')
            output = root/'audit/new-summary'
            self.assertFalse(output.exists())
            with mock.patch.multiple(module, ROOT=root, OUT=output, PRODUCTION=[]), \
                 mock.patch.object(module.subprocess, 'check_output', return_value=b'fixture-sha'), \
                 contextlib.redirect_stdout(io.StringIO()):
                module.main()
            result = json.loads((output/'validation_summary.json').read_text())
            self.assertEqual(result['missing'], ['test_one'])
            self.assertTrue((output/'SUITES.md').is_file())

    def test_historical_and_batched_results_are_summarized(self):
        module = load('summarize_fire_final_offline')
        with TestWorkspace('housekeeping-audit-paths') as work:
            root = work.path
            (root/'tools').mkdir()
            for suite in ('test_old', 'test_new'):
                (root/'tools'/(suite+'.py')).write_text('# synthetic fixture')
            (root/'backend').mkdir()
            source = root/'backend/source.py'
            source.write_text('# unchanged source')
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            for folder, suite in (('1792855892514958901', 'test_old'), ('task/batch-1', 'test_new')):
                output = root/'audit/validation'/folder
                output.mkdir(parents=True)
                row = dict(suite=suite, passed=True, checks=1, failed_checks=0,
                           return_code=0, log='audit/example.log', skips=[], safety_refusals=[])
                result = dict(source_manifest={'backend\\source.py': digest}, suites=[row],
                              tier='smoke', duration_s=1)
                (output/'result.json').write_text(json.dumps(result))
            out = root/'summary'
            out.mkdir()
            with mock.patch.multiple(module, ROOT=root, OUT=out, PRODUCTION=['backend/source.py']), \
                 mock.patch.object(module.subprocess, 'check_output', return_value=b'fixture-sha'), \
                 contextlib.redirect_stdout(io.StringIO()):
                module.main()
            summary = json.loads((out/'validation_summary.json').read_text())
            self.assertEqual(summary['suites_completed'], 2)
            self.assertEqual(summary['missing'], [])
            self.assertEqual(summary['passed'], 2)

    def test_failure_register_finds_nested_full_result(self):
        module = load('global_failure_register')
        with TestWorkspace('housekeeping-failure-register') as work:
            root = work.path
            output = root/'audit/validation/task/batch-1'
            output.mkdir(parents=True)
            (output/'result.json').write_text(json.dumps(dict(
                tier='full', duration_s=1, suites=[], source_manifest={}, failures=0)))
            with mock.patch.object(module, 'ROOT', root), contextlib.redirect_stdout(io.StringIO()):
                module.main()
            result = json.loads((root/'audit/global_failure_register.json').read_text())
            self.assertEqual(result['final_full_result'], str(Path('audit/validation/task/batch-1/result.json')))


if __name__ == '__main__':
    unittest.main()
