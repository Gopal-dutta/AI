"""Offline safety regressions for owned disposable test storage."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from _test_workspace import TEST_ROOT, TestWorkspace


class WorkspaceTests(unittest.TestCase):
    def test_success_and_scoped_environment(self):
        original = dict(os.environ)
        with TestWorkspace('housekeeping-success') as work:
            path = work.path
            env = work.environment()
            self.assertEqual(Path(env['TEMP']).parent, path)
            (path/'disposable.pdf').write_bytes(b'synthetic')
            self.assertEqual(os.environ, original)
        self.assertFalse(path.exists())

    def test_readonly_generated_files(self):
        import stat
        with TestWorkspace('housekeeping-readonly') as work:
            path = work.path
            file = path/'generated.bin'
            file.write_bytes(b'synthetic read-only fixture')
            file.chmod(stat.S_IREAD)
        self.assertFalse(path.exists())

    def test_exception_and_assertion_cleanup(self):
        for error in (RuntimeError, AssertionError, KeyboardInterrupt):
            with self.assertRaises(error):
                with TestWorkspace('housekeeping-exception') as work:
                    path = work.path
                    raise error('synthetic failure')
            self.assertFalse(path.exists())

    def test_unrelated_sibling_untouched(self):
        with TestWorkspace('housekeeping-sentinel') as sibling:
            sentinel = sibling.path/'keep.txt'
            sentinel.write_text('unique unrelated evidence')
            with TestWorkspace('housekeeping-delete') as work:
                (work.path/'discard.docx').write_bytes(b'test')
            self.assertEqual(sentinel.read_text(), 'unique unrelated evidence')

    def test_path_traversal_rejected(self):
        for name in ('../outside', 'D:/outside', '.', 'a/b', 'a\\b'):
            with self.assertRaises(ValueError):
                TestWorkspace(name)

    def test_environment_cannot_redirect_root(self):
        with unittest.mock.patch.dict(os.environ, {'TEMP': 'C:/Windows/Temp',
                                                   'CLAIMBRAIN_TEST_ROOT': 'C:/'}):
            with TestWorkspace('housekeeping-env') as work:
                self.assertEqual(work.path.parent, TEST_ROOT)

    def test_tampered_marker_retained(self):
        work = TestWorkspace('housekeeping-marker').__enter__()
        marker = work.path/'.claimbrain-test-owner.json'
        original = marker.read_text()
        try:
            marker.write_text(json.dumps({'token': 'wrong'}))
            with self.assertRaises(ValueError):
                work.cleanup()
            self.assertTrue(work.path.exists())
        finally:
            marker.write_text(original)
            work.cleanup()

    def test_git_worktree_retained(self):
        with TestWorkspace('housekeeping-git') as work:
            git = work.path/'.git'
            git.write_text('gitdir: D:/protected-worktree')
            try:
                with self.assertRaises(ValueError):
                    work.cleanup()
            finally:
                git.unlink()

    def test_junction_scope_refused(self):
        with TestWorkspace('housekeeping-target') as target:
            sentinel = target.path/'keep.txt'
            sentinel.write_text('keep')
            with TestWorkspace('housekeeping-junction') as work:
                link = work.path/'junction'
                subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target.path)],
                               check=True, capture_output=True)
                try:
                    with self.assertRaises(ValueError):
                        work.cleanup()
                    self.assertEqual(sentinel.read_text(), 'keep')
                finally:
                    os.rmdir(link)  # Remove only the junction itself, never its target.

    def test_limits_and_budget(self):
        with TestWorkspace('housekeeping-limit', budget_bytes=4096) as work:
            with self.assertRaises(RuntimeError):
                with TestWorkspace('housekeeping-blocked', max_active=1):
                    pass
            (work.path/'large.bin').write_bytes(b'x'*8192)
            with self.assertRaises(RuntimeError):
                work.check_budget()

    def test_timeout_kills_grandchild(self):
        with TestWorkspace('housekeeping-timeout') as work:
            pidfile = work.path/'grandchild.pid'
            script = ("import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c',"
                      "'import time; time.sleep(120)']); "
                      "open(sys.argv[1],'w').write(str(p.pid)); time.sleep(120)")
            with self.assertRaises(subprocess.TimeoutExpired):
                work.run([sys.executable, '-c', script, str(pidfile)], timeout=2,
                         env=work.environment(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            pid = int(pidfile.read_text())
            self.assertFalse(process_alive(pid))

    def test_normal_exit_kills_grandchild(self):
        with TestWorkspace('housekeeping-descendant') as work:
            pidfile = work.path/'grandchild.pid'
            script = ("import subprocess,sys; p=subprocess.Popen([sys.executable,'-c',"
                      "'import time; time.sleep(120)']); open(sys.argv[1],'w').write(str(p.pid))")
            result = work.run([sys.executable, '-c', script, str(pidfile)], timeout=10,
                              env=work.environment(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.assertEqual(result.returncode, 0)
            self.assertFalse(process_alive(int(pidfile.read_text())))

    def test_failed_subprocess_cleanup(self):
        with TestWorkspace('housekeeping-failure') as work:
            path = work.path
            result = work.run([sys.executable, '-c', 'raise SystemExit(7)'], timeout=10,
                              env=work.environment())
            self.assertEqual(result.returncode, 7)
        self.assertFalse(path.exists())

    def test_subprocess_budget_failure_cleanup(self):
        with self.assertRaises(RuntimeError):
            with TestWorkspace('housekeeping-runtime-budget', budget_bytes=4096) as work:
                path = work.path
                work.run([sys.executable, '-c',
                          "import sys; open(sys.argv[1],'wb').write(b'x'*8192)",
                          str(path/'large.bin')], env=work.environment(), timeout=10)
        self.assertFalse(path.exists())

    def test_failed_process_stop_retains_workspace(self):
        work = TestWorkspace('housekeeping-stop-failure').__enter__()
        class FailedJob:
            def close(self):
                raise RuntimeError('synthetic termination failure')
        work.jobs.append(FailedJob())
        try:
            with self.assertRaises(RuntimeError):
                work.cleanup()
            self.assertTrue(work.path.exists())
        finally:
            work.jobs.clear()
            work.cleanup()

    def test_cancel_running_subprocess(self):
        import time
        sleep = time.sleep
        cancelled = False
        def cancel_once(delay):
            nonlocal cancelled
            if not cancelled:
                cancelled = True
                raise KeyboardInterrupt
            sleep(delay)
        with self.assertRaises(KeyboardInterrupt):
            with TestWorkspace('housekeeping-cancel') as work:
                path = work.path
                with mock.patch('_test_workspace.time.sleep', side_effect=cancel_once):
                    work.run([sys.executable, '-c', 'import time; time.sleep(120)'],
                             env=work.environment())
        self.assertFalse(path.exists())


def process_alive(pid):
    import ctypes
    from ctypes import wintypes
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.OpenProcess.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    handle = api.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    code = wintypes.DWORD()
    try:
        if not api.GetExitCodeProcess(handle, ctypes.byref(code)):
            raise ctypes.WinError(ctypes.get_last_error())
        return code.value == 259
    finally:
        api.CloseHandle(handle)


if __name__ == '__main__':
    from unittest import mock
    unittest.main()
