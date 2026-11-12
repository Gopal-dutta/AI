"""Spawn-safe synthetic worker for deadline tests; no OCR or network."""
import time


def worker(connection, args, case):
    index, delay, fails = args
    time.sleep(delay)
    if fails:
        connection.close()
        return
    connection.send((True, (index, "synthetic page", "synthetic")))
    connection.close()


def worker_with_child(connection, args, case):
    import subprocess
    import sys
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                             creationflags=subprocess.CREATE_NO_WINDOW)
    connection.send((True, (0, str(child.pid), "child_created")))
    time.sleep(30)
