"""Focused containment, bounded transcript and lock regressions; synthetic data only."""
import ast
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools'))
from _test_workspace import (TestWorkspace, allocation_lock, contain_legacy_test,
                             diagnostic_tail)
import run_validation as runner


class CorrectionsTests(unittest.TestCase):
    def test_accounting_propagates_real_errors_and_preserves_open_database(self):
        import sqlite3
        from _test_workspace import tree_bytes, reject_links
        with TestWorkspace('correction-active-database') as work:
            root=work.path/'db-fixture'
            root.mkdir()
            database=root/'active.sqlite'
            with contextlib.closing(sqlite3.connect(database)) as connection:
                connection.execute('CREATE TABLE evidence (value TEXT)')
                connection.execute("INSERT INTO evidence VALUES ('verified')")
                before=database.read_bytes()
                self.assertGreater(tree_bytes(root),0)
                self.assertEqual(connection.execute('SELECT value FROM evidence').fetchone()[0],'verified')
                self.assertEqual(database.read_bytes(),before)
                self.assertTrue(database.exists())
                original_lstat=Path.lstat
                original_stat=Path.stat
                for error in (PermissionError('denied'),OSError(5,'I/O failure')):
                    def failing_lstat(path,*args,**kwargs):
                        if path==database:raise error
                        return original_lstat(path,*args,**kwargs)
                    with self.subTest(error=type(error).__name__,phase='link-check'), \
                         mock.patch.object(Path,'lstat',failing_lstat):
                        with self.assertRaises(type(error)):reject_links(database)
                    calls=[]
                    def failing_stat(path,*args,**kwargs):
                        if path==database and kwargs.get('follow_symlinks',True):
                            calls.append(path)
                            if len(calls)==3:raise error
                        return original_stat(path,*args,**kwargs)
                    with self.subTest(error=type(error).__name__,phase='size'), \
                         mock.patch.object(Path,'stat',failing_stat):
                        with self.assertRaises(type(error)):tree_bytes(root)
                    with self.subTest(error=type(error).__name__,phase='directory-scan'), \
                         mock.patch('os.scandir',side_effect=error):
                        with self.assertRaises(type(error)):tree_bytes(root)
                self.assertTrue(database.exists())
                self.assertEqual(connection.execute('SELECT value FROM evidence').fetchone()[0],'verified')

    def test_budget_scan_tolerates_unlinked_temporary_journal(self):
        from _test_workspace import tree_bytes
        with TestWorkspace('correction-vanishing-journal') as work:
            root = work.path/'journal-fixture'
            root.mkdir()
            victim = root/'storage.sqlite-journal'
            stable = root/'stable.bin'
            stable.write_bytes(b'kept')
            original_stat = Path.stat
            original_lstat = Path.lstat
            # Both actual races: exists -> lstat and is_file -> final size stat.
            for phase in ('lstat', 'size'):
                victim.write_bytes(b'transient')
                calls = []
                def racing_lstat(path, *args, **kwargs):
                    if path == victim and phase == 'lstat':
                        victim.unlink()
                    return original_lstat(path, *args, **kwargs)
                def racing_stat(path, *args, **kwargs):
                    if path == victim and kwargs.get('follow_symlinks', True):
                        calls.append(path)
                        if phase == 'size' and len(calls) == 3:
                            victim.unlink()
                    return original_stat(path, *args, **kwargs)
                with self.subTest(phase=phase), mock.patch.object(Path,'lstat',racing_lstat), \
                     mock.patch.object(Path,'stat',racing_stat):
                    self.assertEqual(tree_bytes(root),4)
                self.assertFalse(victim.exists())
                self.assertEqual(stable.read_bytes(),b'kept')

    def test_existing_lock_repaired_without_replacement(self):
        with TestWorkspace('correction-lock') as work:
            lock = work.path/'.allocation.lock'
            lock.write_bytes(b'0'*148)
            identity = lock.stat().st_ino
            for _ in range(4):
                with allocation_lock(work.path):
                    self.assertEqual(lock.stat().st_ino, identity)
                    self.assertEqual(lock.stat().st_size, 1)
                self.assertEqual(lock.read_bytes(), b'0')
            self.assertEqual(lock.stat().st_size, 1)

    def test_active_lock_blocks_contender_and_preserves_identity(self):
        with TestWorkspace('correction-lock-contention') as work:
            script = ("import sys; from pathlib import Path; "
                      "from _test_workspace import allocation_lock; "
                      "root=Path(sys.argv[1]); (root/'ready').touch(); "
                      "\nwith allocation_lock(root): (root/'acquired').touch()")
            errors = []
            def contender():
                try:
                    result = work.run([sys.executable, '-B', '-c', script, str(work.path)],
                                      env=work.environment(dict(os.environ, PYTHONPATH=str(ROOT/'tools'))),
                                      timeout=12, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self.assertEqual(result.returncode, 0)
                except BaseException as exc:
                    errors.append(exc)
            with allocation_lock(work.path):
                identity = (work.path/'.allocation.lock').stat().st_ino
                thread = threading.Thread(target=contender)
                thread.start()
                deadline = time.monotonic()+5
                while not (work.path/'ready').exists() and time.monotonic()<deadline:
                    time.sleep(.02)
                self.assertTrue((work.path/'ready').exists())
                time.sleep(.25)
                self.assertFalse((work.path/'acquired').exists())
            thread.join(15)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertTrue((work.path/'acquired').exists())
            self.assertEqual((work.path/'.allocation.lock').stat().st_ino, identity)
            self.assertEqual((work.path/'.allocation.lock').stat().st_size, 1)

    def test_legacy_entry_delegates_before_body(self):
        with mock.patch.object(runner, 'main', return_value=7) as main, \
             mock.patch.object(sys, 'argv', ['test_report_spec.py']):
            with self.assertRaises(SystemExit) as exit:
                contain_legacy_test(ROOT/'tools/test_report_spec.py', '__main__')
            self.assertEqual(exit.exception.code, 7)
            self.assertIn('test_report_spec', sys.argv)
            main.assert_called_once()

    def test_imported_legacy_module_does_not_delegate(self):
        with mock.patch.object(runner, 'main') as main:
            contain_legacy_test(ROOT/'tools/test_report_spec.py', 'tools.test_report_spec')
            main.assert_not_called()

    def test_legacy_arguments_are_forwarded(self):
        with mock.patch.object(runner, 'main', return_value=0), \
             mock.patch.object(sys, 'argv', ['test_provider_switch.py', '-v']):
            with self.assertRaises(SystemExit):
                contain_legacy_test(ROOT/'tools/test_provider_switch.py', '__main__')
            self.assertIn('--suite-arg=-v', sys.argv)

    def test_real_owned_source_does_not_recurse(self):
        with TestWorkspace('correction-legacy-recursion') as work:
            script = work.path/'source/tools/test_synthetic.py'
            script.parent.mkdir(parents=True)
            script.write_text('# fixture')
            with mock.patch.object(runner, 'main') as main:
                contain_legacy_test(script, '__main__')
                main.assert_not_called()

    def test_guard_precedes_imports_in_migrated_scripts(self):
        scripts = [p for p in (ROOT/'tools').glob('test_*.py')
                   if 'contain_legacy_test(__file__, __name__)' in p.read_text(encoding='utf-8-sig')]
        self.assertTrue(scripts)
        for script in scripts:
            name = str(script)
            tree = ast.parse(script.read_text(encoding='utf-8-sig'))
            body = tree.body
            while body and (isinstance(body[0], ast.Expr) or
                           isinstance(body[0], ast.ImportFrom) and body[0].module=='__future__'):
                body = body[1:]
            self.assertIsInstance(body[0], ast.If, name)
            self.assertIn('contain_legacy_test', ast.unparse(body[0]), name)

    def test_diagnostic_tail_is_bounded(self):
        with TestWorkspace('correction-tail') as work:
            log = work.path/'output.log'
            log.write_bytes(b'x'*100000+b'FAIL: final diagnostic')
            tail = diagnostic_tail(log, 4096)
            self.assertEqual(len(tail), 4096)
            self.assertTrue(tail.endswith('FAIL: final diagnostic'))

    def test_batch_wrapper_log_is_bounded(self):
        tree = ast.parse((ROOT/'tools/run_fire_final_offline.py').read_text())
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name=='run')
        with TestWorkspace('correction-batch-log') as work:
            class Child:
                stdout = io.BytesIO(b'x'*100000+b'last batch diagnostic')
                def __enter__(self): return self
                def __exit__(self, *exc): pass
                def wait(self): return 9
            namespace = dict(ROOT=ROOT, OUT=work.path, TASK='probe', suites=['test_synthetic'],
                             sys=sys, time=time, subprocess=subprocess)
            exec(compile(ast.Module(body=[function], type_ignores=[]), 'batch-log-test', 'exec'), namespace)
            with mock.patch.object(subprocess, 'Popen', return_value=Child()):
                row = namespace['run'](0)
            log = (work.path/'batch_1.log').read_bytes()
            self.assertEqual(row['return_code'], 9)
            self.assertEqual(len(log), 65536)
            self.assertTrue(log.endswith(b'last batch diagnostic'))

    def run_synthetic(self, script, *, budget=2*1024**3, timeout=10, preserve_exit=False):
        with TestWorkspace('correction-runner', budget_bytes=budget) as work:
            path = work.path
            root = path/'fixture-root'
            suite = root/'tools/test_synthetic.py'
            suite.parent.mkdir(parents=True)
            suite.write_text(script)
            args = SimpleNamespace(tier='component', subsystem=None, suite=['test_synthetic'],
                                   changed_files=False, task='probe', batch=None, timeout=timeout,
                                   collect_final_fire_acceptance=False,
                                   preserve_suite_return_code=preserve_exit)
            execute = work.run
            def monitored_run(*args, **kwargs):
                self.assertEqual(Path(kwargs['stdout'].name).parent, work.path)
                return execute(*args, **kwargs)
            with mock.patch.object(runner, 'ROOT', root), \
                 mock.patch.object(work, 'run', side_effect=monitored_run), \
                 mock.patch.object(runner, 'source_files', return_value=[Path('tools/test_synthetic.py')]), \
                 mock.patch.object(runner.subprocess, 'check_output', return_value=b'fixture-head'), \
                 mock.patch.object(runner.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)), \
                 contextlib.redirect_stdout(io.StringIO()):
                rc = runner.validate(args, work, None)
            row = json.loads((root/'audit/validation/probe/result.json').read_text())['suites'][0]
            evidence = (root/'audit/validation/probe/test_synthetic.log').read_bytes()
            self.assertLessEqual(len(evidence), 65536)
            self.assertFalse((path/'test_synthetic.log').exists())
        self.assertFalse(path.exists())
        return rc, row, evidence

    def test_failure_log_compacted_and_artifacts_removed(self):
        rc, row, evidence = self.run_synthetic(
            "from pathlib import Path\n"
            "for ext in ('pdf','docx','png','ocr'): Path('disposable.'+ext).write_bytes(b'fixture')\n"
            "print('x'*100000)\nprint('FAIL: synthetic')\nraise SystemExit(9)\n")
        self.assertEqual(rc, 1)
        self.assertEqual(row['return_code'], 9)
        self.assertIn(b'FAIL: synthetic', evidence)

    def test_legacy_child_exit_code_is_preserved(self):
        for code in (0, 1, 2, 7):
            rc, row, _ = self.run_synthetic('raise SystemExit(%d)\n' % code, preserve_exit=True)
            self.assertEqual(rc, code)
            self.assertEqual(row['return_code'], code)

    def test_log_growth_triggers_disposable_budget(self):
        rc, row, _ = self.run_synthetic("print('x'*100000, flush=True)\n", budget=16384)
        self.assertEqual(rc, 1)
        self.assertEqual(row['return_code'], 125)
        self.assertIn('budget exceeded', row['run_error'])

    def test_timeout_keeps_only_bounded_diagnostic(self):
        rc, row, evidence = self.run_synthetic(
            "import time\nprint('timeout diagnostic', flush=True)\ntime.sleep(120)\n", timeout=1)
        self.assertEqual(rc, 1)
        self.assertEqual(row['return_code'], 124)
        self.assertIn(b'timeout diagnostic', evidence)


if __name__ == '__main__':
    unittest.main()
