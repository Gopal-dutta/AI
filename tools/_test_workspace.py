"""Owned, bounded disposable storage for development subprocesses only.

No environment variable can redirect deletion. A fresh workspace holds a lock
until all its children have stopped. Unknown or linked contents fail closed.
"""
from __future__ import annotations

import contextlib
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time
import uuid

TEST_ROOT = Path('D:/ClaimBrain_TestWorkspace')


class ProcessJob:
    """Windows job: closing its handle terminates every descendant."""
    def __init__(self):
        class Basic(ctypes.Structure):
            _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64),
                        ('flags', wintypes.DWORD), ('minimum', ctypes.c_size_t),
                        ('maximum', ctypes.c_size_t), ('active', wintypes.DWORD),
                        ('affinity', ctypes.c_size_t), ('priority', wintypes.DWORD),
                        ('scheduling', wintypes.DWORD)]
        class Extended(ctypes.Structure):
            _fields_ = [('basic', Basic), ('io', ctypes.c_uint64 * 6),
                        ('process_memory', ctypes.c_size_t), ('job_memory', ctypes.c_size_t),
                        ('peak_process', ctypes.c_size_t), ('peak_job', ctypes.c_size_t)]
        self.api = ctypes.WinDLL('kernel32', use_last_error=True)
        self.api.CreateJobObjectW.restype = wintypes.HANDLE
        self.api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.api.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self.api.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                      ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self.api.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = Extended()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            self.close()
            raise ctypes.WinError(ctypes.get_last_error())

    def attach_and_resume(self, proc):
        if not self.api.AssignProcessToJobObject(self.handle, wintypes.HANDLE(int(proc._handle))):
            raise ctypes.WinError(ctypes.get_last_error())
        resume = ctypes.WinDLL('ntdll').NtResumeProcess
        resume.argtypes = [wintypes.HANDLE]
        if resume(wintypes.HANDLE(int(proc._handle))) != 0:
            raise RuntimeError('Could not resume isolated test process')

    def close(self):
        if self.handle:
            # Termination is asynchronous. Wait for ALL descendants before deletion.
            if not self.api.TerminateJobObject(self.handle, 1):
                raise ctypes.WinError(ctypes.get_last_error())
            class Accounting(ctypes.Structure):
                _fields_ = [('times', ctypes.c_int64 * 4), ('faults', wintypes.DWORD),
                            ('total', wintypes.DWORD), ('active', wintypes.DWORD),
                            ('terminated', wintypes.DWORD)]
            deadline = time.monotonic() + 30
            while True:
                info = Accounting()
                if not self.api.QueryInformationJobObject(self.handle, 1, ctypes.byref(info),
                                                         ctypes.sizeof(info), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                if not info.active:
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError('Process tree did not stop; retain workspace')
                time.sleep(.05)
            self.api.CloseHandle(self.handle)
            self.handle = None


def reject_links(path):
    """Check every existing ancestor, including Windows junctions."""
    for item in (path, *path.parents):
        if item.exists() or item.is_symlink():
            try:
                info = item.lstat()
            except FileNotFoundError:
                # A live test can unlink a temporary journal after exists().
                # Continue checking the remaining ancestors for links.
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError('Linked/reparse path refused: ' + str(item))


def tree_bytes(path):
    def scan_error(error):
        if not isinstance(error, FileNotFoundError):
            raise error  # os.walk otherwise silently ignores unreadable directories.
    total = 0
    for folder, dirs, files in os.walk(path, followlinks=False, onerror=scan_error):
        for name in dirs + files:
            item = Path(folder) / name
            reject_links(item)
            if item.is_file():
                try:
                    total += item.stat().st_size
                except FileNotFoundError:
                    pass  # Deleted after is_file(); it consumes no storage now.
    return total


@contextlib.contextmanager
def allocation_lock(root):
    import msvcrt
    lock = root / '.allocation.lock'
    reject_links(lock)
    # Never replace/unlink this inode or truncate it before acquiring its byte.
    # Windows byte-range locks can cover bytes beyond EOF on a new empty file.
    with os.fdopen(os.open(lock, os.O_RDWR | os.O_CREAT, 0o600), 'r+b') as handle:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        try:
            handle.seek(0)
            handle.write(b'0')
            handle.truncate(1)  # Repair previous append growth while exclusively held.
            handle.flush()
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def diagnostic_tail(path, limit=65536):
    """Read bounded failure evidence without loading an entire test transcript."""
    with Path(path).open('rb') as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        stream.seek(max(0, size - limit))
        text = stream.read(limit).decode('utf-8', errors='replace').replace('\r\n', '\n')
        return text.encode('utf-8')[-limit:].decode('utf-8', errors='ignore')


def contain_legacy_test(filename, module_name):
    """Keep old CLI tests unchanged inside the maintained offline source sandbox.

    Imported modules retain their existing import semantics. The parent runner
    owns timeouts, storage monitoring and cleanup, including failed assertions.
    """
    if module_name != '__main__':
        return
    script = Path(filename).resolve()
    # Recognize a real allocated source tree, not an environment-variable bypass.
    if script.parent.name == 'tools' and script.parent.parent.name == 'source':
        workspace = script.parent.parent.parent
        if workspace.parent == TEST_ROOT:
            reject_links(workspace)
            marker = workspace / '.claimbrain-test-owner.json'
            reject_links(marker)
            owner = json.loads(marker.read_text(encoding='utf-8'))
            if workspace.name == owner['task'] + '-' + owner['token']:
                return
            raise ValueError('Legacy test workspace ownership check failed')
    import sys
    try:
        from .run_validation import main
    except ImportError:
        from run_validation import main
    forwarded = ['--suite-arg=' + argument for argument in sys.argv[1:]]
    sys.argv = [str(script.parent / 'run_validation.py'), '--tier', 'component',
                '--suite', script.stem, '--task', 'legacy-' + script.stem,
                '--preserve-suite-return-code'] + forwarded
    raise SystemExit(main())


class TestWorkspace:
    __test__ = False

    def __init__(self, task, *, budget_bytes=2 * 1024**3, max_active=2):
        if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}', task):
            raise ValueError('Use a simple task name, without paths')
        if budget_bytes <= 0 or max_active <= 0:
            raise ValueError('Storage limits must be positive')
        self.task, self.budget_bytes, self.max_active = task, budget_bytes, max_active
        self.token = uuid.uuid4().hex
        self.path = TEST_ROOT / (task + '-' + self.token)
        self.processes = []
        self.jobs = []
        self.deleted_bytes = 0
        self.created = False

    def __enter__(self):
        reject_links(TEST_ROOT)
        TEST_ROOT.mkdir(parents=True, exist_ok=True)
        reject_links(TEST_ROOT / '.allocation.lock')
        with allocation_lock(TEST_ROOT):
            # Abandoned directories consume a slot until reviewed; never reap by age/PID alone.
            occupied = [p for p in TEST_ROOT.iterdir() if p.is_dir()]
            if any(p.name.startswith(self.task + '-') for p in occupied):
                raise RuntimeError('Task workspace already exists; review it before retrying')
            if len(occupied) >= self.max_active:
                raise RuntimeError('Test workspace limit reached; review retained workspaces')
            self.path.mkdir()
            self.created = True
            (self.path / '.claimbrain-test-owner.json').write_text(json.dumps({
                'token': self.token, 'task': self.task, 'pid': os.getpid(),
                'created': time.time(), 'budget_bytes': self.budget_bytes}), encoding='utf-8')
        return self

    def environment(self, base=None):
        temp = self.path / 'temp'
        temp.mkdir(exist_ok=True)
        env = dict(os.environ if base is None else base)
        env.update(TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp),
                   PYTHONDONTWRITEBYTECODE='1')
        return env

    def check_budget(self):
        size = tree_bytes(self.path)
        if size > self.budget_bytes:
            raise RuntimeError('Test storage budget exceeded; explicit approval needed for larger run')
        return size

    @staticmethod
    def stop(proc):
        # /T stops rendering/OCR grandchildren before the workspace is removed.
        if proc.poll() is None:
            result = subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                                    capture_output=True)
            if result.returncode and proc.poll() is None:
                raise RuntimeError('Cannot stop test process tree; retaining workspace')
            proc.wait(timeout=30)

    def run(self, command, *, timeout=None, **kwargs):
        started = time.monotonic()
        job = ProcessJob()
        self.jobs.append(job)
        try:
            # Suspend before assignment so even fast grandchildren cannot escape the job.
            kwargs['creationflags'] = kwargs.get('creationflags', 0) | 0x4
            proc = subprocess.Popen(command, **kwargs)
        except BaseException:
            job.close()
            raise
        self.processes.append(proc)
        try:
            job.attach_and_resume(proc)
            while proc.poll() is None:
                self.check_budget()
                if timeout is not None and time.monotonic() - started >= timeout:
                    raise subprocess.TimeoutExpired(command, timeout)
                time.sleep(.2)
            self.check_budget()
            return subprocess.CompletedProcess(command, proc.returncode)
        finally:
            job.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=30)

    def cleanup(self):
        if not self.created:
            return
        for job in self.jobs:
            job.close()  # Failed tree termination must block all file deletion.
        for proc in self.processes:
            self.stop(proc)
        if self.path.parent != TEST_ROOT or self.path.name != self.task + '-' + self.token:
            raise ValueError('Workspace containment check failed')
        reject_links(self.path)
        marker = self.path / '.claimbrain-test-owner.json'
        reject_links(marker)
        if json.loads(marker.read_text(encoding='utf-8'))['token'] != self.token:
            raise ValueError('Workspace ownership check failed')
        self.deleted_bytes = tree_bytes(self.path)  # full preflight, before any deletion
        for folder, dirs, files in os.walk(self.path):
            if '.git' in files or (Path(folder).name == '.git' and 'worktrees' in dirs):
                raise ValueError('Git worktree refused')
        def remove_readonly(function, filename, exc):
            item = Path(filename)
            if not item.is_relative_to(self.path):
                raise ValueError('Cleanup callback escaped workspace')
            reject_links(item)
            if not isinstance(exc[1], PermissionError) or item.stat().st_mode & stat.S_IWRITE:
                raise exc[1]
            item.chmod(stat.S_IWRITE | stat.S_IREAD)
            function(filename)
        shutil.rmtree(self.path, onerror=remove_readonly)
        self.created = False

    def __exit__(self, *exc):
        self.cleanup()
