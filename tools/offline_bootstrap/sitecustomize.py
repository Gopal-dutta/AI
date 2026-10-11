"""Defence in depth for validation subprocesses, including their Python children.

The audit hook survives monkeypatches of socket.connect made by old fixtures.
Real workspace writes and network transports are refused before execution.
"""
import os
from pathlib import Path
import sys

_protected = Path(os.environ['AKG_VALIDATION_PROTECTED_ROOT']).resolve()
_events = os.environ.get('AKG_VALIDATION_SAFETY_LOG')


def _inside(path):
    if not isinstance(path, (str, bytes, os.PathLike)):
        return False
    try:
        Path(os.fsdecode(path)).resolve().relative_to(_protected)
        return True
    except (ValueError, OSError):
        return False


def _refuse(kind):
    if _events:
        with open(_events, 'a', encoding='utf-8') as f:
            f.write(kind + '\n')
    raise RuntimeError('OFFLINE_VALIDATION_REFUSED: ' + kind)


def _audit(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto'):
        # Windows asyncio socketpair is loopback and contains no provider traffic.
        if event == 'socket.connect' and len(args) > 1:
            address = args[1]
            if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
                import traceback
                if any(x.name == 'socketpair' and x.filename.endswith('socket.py')
                       for x in traceback.extract_stack(limit=12)):
                    return
        _refuse('NETWORK')
    if event == 'open':
        path, mode, flags = args
        writing = any(c in (mode or '') for c in 'wax+') or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        if writing and _inside(path):
            _refuse('PROTECTED_WORKSPACE_WRITE')
    if event in ('os.remove', 'os.rmdir', 'os.mkdir', 'os.rename', 'os.link', 'os.symlink'):
        if any(_inside(p) for p in args[:2]):
            _refuse('PROTECTED_WORKSPACE_MUTATION')
    if event == 'sqlite3.connect' and args and _inside(args[0]):
        _refuse('PROTECTED_DATABASE')


sys.addaudithook(_audit)
os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                  INSURED_BUSINESS_WEB_LOOKUP='false', CHAT_EXTERNAL_LOOKUP='false')
