"""Small JSON state transactions: process lock plus atomic durable replacement."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import threading

_THREAD_LOCKS = [threading.RLock() for _ in range(128)]


@contextmanager
def state_lock(path):
    """Readers see old/new whole JSON; writers serialize across processes."""
    # Bounded locks avoid serializing every case behind one global writer.
    identity = os.path.normcase(os.path.abspath(path))
    with _THREAD_LOCKS[hash(identity) % len(_THREAD_LOCKS)]:
        lockpath = Path(str(path) + '.lock')
        lockpath.parent.mkdir(parents=True, exist_ok=True)
        with lockpath.open('a+b') as stream:
            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b'0')
                stream.flush()
            stream.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                stream.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name+'.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)
