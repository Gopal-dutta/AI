"""Document-scoped, bounded OCR workers with enforceable page deadlines."""
import multiprocessing
from multiprocessing.connection import wait
import os
import signal
import subprocess
import sys
import time


def _worker(connection, args, case):
    from backend.ocr import engine
    from backend.llm.router import case_scope
    while True:
        try:
            with case_scope(case, "ocr_page"):
                result = engine._process_page(*args)
            connection.send((True, result))
        except Exception as exc:
            connection.send((False, type(exc).__name__))
        args = None  # An idle worker retains model state, not its last page image.
        try:
            args = connection.recv()
        except EOFError:
            return
        if args is None:
            return


def _entry(connection, gate, target, args, case):
    # Assign the Windows job before any target can launch descendants.
    if sys.platform != "win32":
        os.setsid()
    gate.wait()
    try:
        (target or _worker)(connection, args, case)
    finally:
        connection.close()


class _WindowsJob:
    """Kill-on-close job owns descendants even after the parent process exits."""
    def __init__(self, process):
        import ctypes as C
        from ctypes import wintypes as W
        self.kernel = C.WinDLL("kernel32", use_last_error=True)
        k = self.kernel
        k.CreateJobObjectW.argtypes = (C.c_void_p, W.LPCWSTR)
        k.CreateJobObjectW.restype = W.HANDLE
        k.SetInformationJobObject.argtypes = (W.HANDLE, C.c_int, C.c_void_p, W.DWORD)
        k.AssignProcessToJobObject.argtypes = (W.HANDLE, W.HANDLE)
        k.OpenProcess.argtypes = (W.DWORD, W.BOOL, W.DWORD)
        k.OpenProcess.restype = W.HANDLE
        k.TerminateJobObject.argtypes = (W.HANDLE, W.UINT)
        k.QueryInformationJobObject.argtypes = (W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.c_void_p)
        k.CloseHandle.argtypes = (W.HANDLE,)
        class Basic(C.Structure):
            _fields_ = [("per_process", C.c_int64), ("per_job", C.c_int64),
                        ("flags", W.DWORD), ("minimum", C.c_size_t), ("maximum", C.c_size_t),
                        ("active_limit", W.DWORD), ("affinity", C.c_size_t),
                        ("priority", W.DWORD), ("scheduling", W.DWORD)]
        class Extended(C.Structure):
            _fields_ = [("basic", Basic), ("io", C.c_uint64 * 6),
                        ("process_memory", C.c_size_t), ("job_memory", C.c_size_t),
                        ("peak_process", C.c_size_t), ("peak_job", C.c_size_t)]
        self.handle = k.CreateJobObjectW(None, None)
        if not self.handle:
            raise C.WinError(C.get_last_error())
        try:
            info = Extended()
            info.basic.flags = 0x2000  # KILL_ON_JOB_CLOSE
            if not k.SetInformationJobObject(self.handle, 9, C.byref(info), C.sizeof(info)):
                raise C.WinError(C.get_last_error())
            ph = k.OpenProcess(0x0100 | 0x0001, False, process.pid)
            if not ph:
                raise C.WinError(C.get_last_error())
            try:
                if not k.AssignProcessToJobObject(self.handle, ph):
                    raise C.WinError(C.get_last_error())
            finally:
                k.CloseHandle(ph)
        except BaseException:
            k.CloseHandle(self.handle)
            self.handle = None
            raise

    def close(self):
        if not self.handle:
            return
        import ctypes as C
        from ctypes import wintypes as W
        class Accounting(C.Structure):
            _fields_ = [("times", C.c_int64 * 4), ("faults", W.DWORD),
                        ("total", W.DWORD), ("active", W.DWORD), ("terminated", W.DWORD)]
        try:
            if not self.kernel.TerminateJobObject(self.handle, 1):
                raise C.WinError(C.get_last_error())
            deadline = time.monotonic() + 2
            while True:
                info = Accounting()
                if not self.kernel.QueryInformationJobObject(self.handle, 1, C.byref(info), C.sizeof(info), None):
                    raise C.WinError(C.get_last_error())
                if not info.active:
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("OCR process tree did not terminate")
                time.sleep(.01)
        finally:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def _stop(process, job=None):
    try:
        if job is not None:
            job.close()
        elif sys.platform != "win32" and isinstance(process.pid, int):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        elif process.is_alive() and sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           capture_output=True, timeout=2, creationflags=subprocess.CREATE_NO_WINDOW)
    finally:
        if process.is_alive():
            process.terminate()
        process.join(timeout=.2)
        if process.is_alive():
            process.kill()
            process.join(timeout=.2)
        if not process.is_alive():
            process.close()


class PagePool:
    """Document lifetime for idle workers, across bounded raster batches."""
    def __init__(self):
        self.idle = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        error = None
        while self.idle:
            connection, process, job = self.idle.pop()
            try:
                _stop(process, job)
            except Exception as failure:
                error = failure
            finally:
                connection.close()
        if error is not None:
            raise error


def run_pages(tasks, workers, timeout, case="", target=None, reusable=None, pool=None):
    """One page in flight per child; first deadline includes startup.

    Custom single-shot test targets retain their protocol unless opting into
    reuse. The production worker retains imports and model state per document.
    """
    ctx = multiprocessing.get_context("spawn")
    reuse = target is None if reusable is None else reusable
    pending = iter(tasks)
    active = {}
    idle = pool.idle if pool is not None else []
    exhausted = False
    try:
        while active or not exhausted:
            while len(active) < max(1, workers) and not exhausted:
                try:
                    index, args = next(pending)
                except StopIteration:
                    exhausted = True
                    break
                deadline = time.monotonic() + timeout
                while idle:
                    connection, process, job = idle.pop()
                    if not process.is_alive() or connection.poll():
                        _stop(process, job)
                        connection.close()
                        continue
                    try:
                        connection.send(args)
                    except (BrokenPipeError, EOFError, OSError):
                        _stop(process, job)
                        connection.close()
                        continue  # no page was sent: replace the dead idle child
                    break
                else:
                    connection, write = ctx.Pipe(duplex=True)
                    gate = ctx.Event()
                    process = ctx.Process(target=_entry, args=(write, gate, target, args, case), daemon=True)
                    job = None
                    try:
                        process.start()
                        if sys.platform == "win32":
                            job = _WindowsJob(process)
                        gate.set()
                    except Exception:
                        if process.pid is not None:
                            _stop(process, job)
                        else:
                            process.close()
                        connection.close()
                        write.close()
                        yield index, "", "failed"
                        continue
                    write.close()
                active[connection] = (index, process, job, deadline)
            if not active:
                continue
            remaining = max(0, min(x[3] for x in active.values()) - time.monotonic())
            ready = set(wait(list(active), timeout=min(remaining, .1)))
            for connection, (index, process, job, deadline) in list(active.items()):
                result = None
                success = False
                if time.monotonic() >= deadline:
                    result = (index, "", "timeout")
                elif connection in ready:
                    try:
                        ok, payload = connection.recv()
                        success = bool(ok and isinstance(payload, tuple) and len(payload) == 3 and payload[0] == index)
                        result = payload if success else (index, "", "failed")
                    except (EOFError, OSError, ValueError, TypeError):
                        result = (index, "", "failed")
                elif not process.is_alive():
                    result = (index, "", "failed")
                if result is not None:
                    del active[connection]
                    if success and reuse and process.is_alive():
                        idle.append((connection, process, job))
                    else:
                        _stop(process, job)
                        connection.close()
                    yield result
    finally:
        remaining_workers = [(c, p, j) for c, (_, p, j, _) in active.items()]
        if pool is None:
            remaining_workers += idle
        cleanup_error = None
        for connection, process, job in remaining_workers:
            try:
                _stop(process, job)
            except Exception as exc:
                cleanup_error = exc
            finally:
                connection.close()
        if cleanup_error is not None:
            raise cleanup_error
