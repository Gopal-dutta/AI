"""Task-only child-process network guard, removed before commit."""
import socket
import threading
_context = threading.local()
_connect = socket.socket.connect
_pair = socket.socketpair
def refused(*args, **kwargs):
    raise RuntimeError('OFFLINE_REGRESSION_NETWORK_REFUSED_BEFORE_TRANSPORT')
def connect(sock, address):
    # Windows implements asyncio's socketpair with a private loopback pipe.
    # Permit only that synchronous construction, never arbitrary loopback APIs.
    if getattr(_context, 'pair', False) and address[0] in ('127.0.0.1', '::1'):
        return _connect(sock, address)
    return refused()
def socketpair(*args, **kwargs):
    _context.pair = True
    try:
        return _pair(*args, **kwargs)
    finally:
        _context.pair = False
socket.socketpair = socketpair
socket.socket.connect = connect
socket.socket.connect_ex = refused
socket.create_connection = socket.getaddrinfo = refused
