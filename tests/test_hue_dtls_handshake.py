"""A Hue area's stream opens although one handshake message is lost.

Intent (task SPEC-178): one lost datagram must not fail the open. python-mbedtls
writes a late flight into its buffer again but its wrapper does not send it, so
the driver has to.

The driver does a real DTLS handshake over loopback with a stand-in bridge that
loses one datagram. No Hue bridge and nothing off 127.0.0.1 is reached.
"""
from __future__ import annotations

import socket
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mbedtls import exceptions, tls

from fx.devices.hue import HueDevice

APPLICATION_ID = "stand-in-application"
CLIENT_KEY = "00112233445566778899aabbccddeeff"
# ClientHello, HelloVerifyRequest, ClientHello with cookie, the server's
# hello, the client's finish and the server's finish.
HANDSHAKE_DATAGRAMS = 6


class _StandInBridge:
    """The bridge's end of the entertainment stream. Counts the datagrams of
    both directions and loses number ``lose``. It never speaks on its own timer:
    it repeats itself only when the driver does, so every loss tests the
    driver's repeat."""

    def __init__(self, lose):
        self._lose = lose
        self.datagrams = 0
        self.frame = None
        self.got_frame = threading.Event()
        self._closing = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.settimeout(0.05)
        self.port = self._sock.getsockname()[1]
        self._context = tls.ServerContext(tls.DTLSConfiguration(
            pre_shared_key_store={APPLICATION_ID: bytes.fromhex(CLIENT_KEY)},
            ciphers=["TLS-PSK-WITH-AES-128-GCM-SHA256"],
            validate_certificates=False,
        ))
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def close(self):
        self._closing.set()
        self._thread.join(timeout=5)
        self._sock.close()

    def _lost(self):
        self.datagrams += 1
        return self.datagrams == self._lose

    def _new_session(self, address):
        session = self._context.wrap_buffers()
        session.setcookieparam(address[0].encode())
        return session

    def _flush(self, session, address):
        data = session.peek_outgoing(4096)
        if data:
            if not self._lost():
                self._sock.sendto(data, address)
            session.consume_outgoing(len(data))

    def _serve(self):
        session = address = None
        while not self._closing.is_set():
            try:
                data, sender = self._sock.recvfrom(4096)
            except socket.timeout:
                continue
            if session is None:
                address = sender
                session = self._new_session(address)
            if session._handshake_state is not tls.HandshakeStep.HANDSHAKE_OVER:
                if self._lost():
                    continue
            session.receive_from_network(data)
            try:
                while session._handshake_state is not tls.HandshakeStep.HANDSHAKE_OVER:
                    try:
                        session.do_handshake()
                    except tls.WantWriteError:
                        self._flush(session, address)
                self.frame = session.read(4096)
                if self.frame:
                    self.got_frame.set()
            except tls.HelloVerifyRequest:
                self._flush(session, address)
                session = self._new_session(address)
                continue
            except tls.WantReadError:
                pass
            except exceptions.TLSError:
                return
            self._flush(session, address)


def _hue_device(port):
    return HueDevice(None, {
        "name": "Stand-in Hues",
        "ip_address": "127.0.0.1",
        "group_name": "Stand-in",
        "udp_port": port,
        "hue_application_id": APPLICATION_ID,
        "clientkey": CLIENT_KEY,
    })


@pytest.mark.parametrize("lost", [None, *range(1, HANDSHAKE_DATAGRAMS + 1)])
def test_the_stream_opens_although_one_handshake_datagram_is_lost(lost):
    bridge = _StandInBridge(lost)
    try:
        stream = _hue_device(bridge.port)._open_dtls()
        try:
            stream.send(b"HueStream frame")
            assert bridge.got_frame.wait(timeout=2)
            assert bridge.frame == b"HueStream frame"
        finally:
            stream._socket.close()
        if lost is None:
            # Every datagram of a clean handshake is lost by one case above.
            assert bridge.datagrams == HANDSHAKE_DATAGRAMS
    finally:
        bridge.close()


class _FullSocket(socket.socket):
    """A UDP socket whose send buffer is full: every send is refused."""

    def send(self, data, flags=0):
        raise BlockingIOError(11, "Resource temporarily unavailable")


class _LateFlight:
    """A wrapper whose last flight sits in its buffer, and whose recv finds
    nothing, as the library's wrapper does on the WantRead path."""

    CHUNK_SIZE = 4096

    def __init__(self, raw):
        self._socket = raw
        self._buffer = self
        self.handshakes = 0

    def peek_outgoing(self, size):
        return b"the last flight"

    def consume_outgoing(self, size):
        raise AssertionError("a refused send must leave the flight in the buffer")

    def do_handshake(self):
        self.handshakes += 1
        raise BlockingIOError(11, "Resource temporarily unavailable")


def test_a_flush_the_socket_refuses_does_not_end_the_open(monkeypatch):
    """Intent: the review of pull request 663, finding L1. A flush whose send
    is refused must not leave the handshake loop: the loop goes on to its
    next attempt and then ends in the driver's own timeout."""
    device = _hue_device(0)
    monkeypatch.setattr(device, "HANDSHAKE_SELECT_TIMEOUT", 0.001)
    raw = _FullSocket(socket.AF_INET, socket.SOCK_DGRAM)
    raw.bind(("127.0.0.1", 0))
    wrapped = _LateFlight(raw)
    try:
        with pytest.raises(RuntimeError, match="timed out"):
            device._do_handshake_with_timeout(wrapped)
    finally:
        raw.close()
    assert wrapped.handshakes == device.HANDSHAKE_MAX_ATTEMPTS
