"""Spawn-safe controlled workers; no provider calls."""
import os
import time


def reusable(connection, args, case):
    count = 0
    while True:
        index, delay, action = args
        if action == 'crash':
            os._exit(7)
        if action == 'bad':
            connection.send((True, ('wrong-index', '', 'bad')))
            return
        time.sleep(delay)
        count += 1
        connection.send((True, (index, f'{os.getpid()}:{count}:{case}', 'controlled')))
        try:
            args = connection.recv()
        except EOFError:
            return
        if args is None:
            return


def child_then_exit(connection, args, case):
    import subprocess
    import sys
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(90)'],
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    connection.send((True, (0, str(child.pid), 'child_created')))
    connection.close()


def controlled_ocr(connection, args, case):
    import backend.env_loader as EL
    EL.load_project_env = lambda *a, **k: None
    from backend.ocr import engine as E
    from backend.ocr.page_workers import _worker
    calls = 0
    def process(path, index, image, total, docid):
        nonlocal calls
        calls += 1
        return index, f'{os.getpid()}:{calls}:{case}', 'controlled'
    E._process_page = process
    _worker(connection, args, case)


def child_then_hang(connection, args, case):
    from pathlib import Path
    import subprocess
    import sys
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(90)'],
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    Path(args[0]).write_text(str(child.pid))
    time.sleep(90)
