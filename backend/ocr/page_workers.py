"""Bounded OCR page processes, including on Windows.

A Python thread cannot cancel a hung OCR/native-library call. Each page runs
in a disposable process; its deadline includes startup and provider work.
"""
import multiprocessing
from multiprocessing.connection import wait
import subprocess
import sys
import time


def _worker(connection, args, case):
    try:
        from backend.ocr import engine
        from backend.llm.router import case_scope
        with case_scope(case, "ocr_page"):
            result = engine._process_page(*args)
        connection.send((True, result))
    except Exception as exc:
        connection.send((False, type(exc).__name__))
    finally:
        connection.close()


def _stop(process):
    if process.is_alive():
        # Native OCR can launch Tesseract children. Terminating only their
        # Python parent leaves those executables running on Windows.
        if sys.platform == "win32":
            try:
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               capture_output=True, timeout=2,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if process.is_alive():
            process.terminate()
    process.join(timeout=0.2)
    if process.is_alive():
        process.kill()
        process.join(timeout=0.2)
    if not process.is_alive():
        process.close()  # Release Windows process/sentinel handles after reaping.


def run_pages(tasks, workers, timeout, case="", target=None):
    """Yield (index, text, method). Failed pages are explicit, never successes."""
    ctx = multiprocessing.get_context("spawn")
    pending = iter(tasks)
    active = {}
    exhausted = False
    try:
        while active or not exhausted:
            while len(active) < max(1, workers) and not exhausted:
                try:
                    index, args = next(pending)
                except StopIteration:
                    exhausted = True
                    break
                read, write = ctx.Pipe(duplex=False)
                process = ctx.Process(target=target or _worker, args=(write, args, case), daemon=True)
                deadline = time.monotonic() + timeout
                try:
                    process.start()
                except Exception:
                    if process.pid is not None:
                        _stop(process)
                    else:
                        process.close()
                    read.close()
                    write.close()
                    yield index, "", "failed"
                    continue
                write.close()
                active[read] = (index, process, deadline)
            if not active:
                continue
            remaining = max(0, min(x[2] for x in active.values()) - time.monotonic())
            ready = set(wait(list(active), timeout=min(remaining, 0.1)))
            for connection, (index, process, deadline) in list(active.items()):
                result = None
                if connection in ready:
                    try:
                        ok, payload = connection.recv()
                        result = payload if ok else (index, "", "failed")
                    except (EOFError, OSError):
                        result = (index, "", "failed")
                elif time.monotonic() >= deadline:
                    result = (index, "", "timeout")
                elif not process.is_alive():
                    result = (index, "", "failed")
                if result is not None:
                    _stop(process)
                    connection.close()
                    del active[connection]
                    yield result
    finally:
        for connection, (_, process, _) in active.items():
            _stop(process)
            connection.close()
