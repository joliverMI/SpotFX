"""Home Assistant over REST and its websocket, with the standard library only.

The service runs under the system interpreter (the unit does not use the
app's venv), so there is no `websockets` package to lean on.  REST reads the
two switches and posts the phone question; the websocket is the only place
a notification action arrives, so the tap needs it.

Re-implemented from the same design as the House service's own `ha.py`,
which is read-only to this repository and belongs to Homelab/House.

The token is held in memory and sent as a bearer header.  It is never
logged, never returned in an answer, and a redirect is refused outright so
it cannot be carried to wherever a redirect points.
"""
import base64
import hashlib
import json
import os
import socket
import struct
import urllib.error
import urllib.parse
import urllib.request

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 8 * 1024 * 1024


class HAError(Exception):
    """Home Assistant did not answer, or refused the connection."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class HA:
    def __init__(self, url, token):
        self.url = url.rstrip("/")
        self.token = token

    def rest(self, method, path, body=None, timeout=60):
        """(status, parsed JSON or text).  Raises HAError only when nothing answered."""
        headers, data = {}, None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
        try:
            # Inside: an unset or half-written address is refused here.
            request = urllib.request.Request(self.url + path, data=data, headers=headers,
                                             method=method)
            with opener.open(request, timeout=timeout) as answer:
                status, text = answer.status, answer.read().decode(errors="replace")
        except urllib.error.HTTPError as error:
            status, text = error.code, error.read().decode(errors="replace")
        except (OSError, ValueError) as error:
            raise HAError(f"Home Assistant did not answer: {type(error).__name__}") from None
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text

    def state(self, entity_id):
        """The state word, or None when it cannot be read.

        None is not "off": every caller that gates on a switch treats an
        unreadable switch as the closed answer.
        """
        try:
            status, body = self.rest("GET", f"/api/states/{entity_id}", timeout=10)
        except HAError:
            return None
        if status != 200 or not isinstance(body, dict) or body.get("entity_id") != entity_id:
            return None
        return body.get("state")

    def socket(self, timeout=60):
        return Socket(self.url, self.token, timeout)


def _xor(data, key):
    return bytes(byte ^ key[index % 4] for index, byte in enumerate(data))


def write_frame(sock, opcode, data):
    size = len(data)
    if size < 126:
        head = struct.pack("!BB", 0x80 | opcode, 0x80 | size)
    elif size < 65536:
        head = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, size)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, size)
    key = os.urandom(4)
    sock.sendall(head + key + _xor(data, key))


def read_message(file, sock):
    """The next whole text message, answering pings.  None when it closed."""
    parts = b""
    while True:
        head = file.read(2)
        if len(head) < 2:
            return None
        first, second = head
        size = second & 0x7F
        if size == 126:
            size = struct.unpack("!H", file.read(2))[0]
        elif size == 127:
            size = struct.unpack("!Q", file.read(8))[0]
        if size + len(parts) > MAX_MESSAGE:
            return None
        key = file.read(4) if second & 0x80 else None
        data = file.read(size)
        if len(data) < size:
            return None
        if key:
            data = _xor(data, key)
        opcode = first & 0x0F
        if opcode == 8:
            return None
        if opcode == 9:
            write_frame(sock, 10, data)
            continue
        if opcode == 10:
            continue
        parts += data
        if first & 0x80:
            return parts.decode(errors="replace")


def accept_key(key):
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()


class Socket:
    """One authenticated websocket to Home Assistant."""

    def __init__(self, url, token, timeout=60):
        target = urllib.parse.urlsplit(url)
        self.sent = 0
        # With no host, create_connection dials this computer and would hand
        # whatever listens there the token.
        if not target.hostname:
            raise HAError("Home Assistant has no address set")
        try:
            self.sock = socket.create_connection((target.hostname, target.port or 8123), timeout=timeout)
            if target.scheme == "https":
                import ssl
                self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=target.hostname)
            self.file = self.sock.makefile("rb")
            key = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall((f"GET /api/websocket HTTP/1.1\r\nHost: {target.netloc}\r\n"
                               f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
            if b" 101 " not in self.file.readline():
                raise HAError("Home Assistant refused the websocket")
            while self.file.readline() not in (b"\r\n", b""):
                pass
            self.receive()
            self.send({"type": "auth", "access_token": token})
            if self.receive().get("type") != "auth_ok":
                raise HAError("Home Assistant refused the key")
        except OSError as error:
            raise HAError(f"Home Assistant did not answer: {type(error).__name__}") from None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        try:
            self.file.close()
            self.sock.close()
        except OSError:
            pass

    def send(self, message):
        write_frame(self.sock, 1, json.dumps(message).encode())

    def receive(self):
        text = read_message(self.file, self.sock)
        if text is None:
            raise HAError("Home Assistant closed the connection")
        return json.loads(text)

    def call(self, kind, **fields):
        self.sent += 1
        try:
            self.send({"type": kind, "id": self.sent, **fields})
            while True:
                answer = self.receive()
                if answer.get("id") == self.sent and answer.get("type") == "result":
                    break
        except OSError as error:
            raise HAError(f"Home Assistant stopped answering: {type(error).__name__}") from None
        if not answer.get("success"):
            raise HAError(f"Home Assistant refused {kind}: {(answer.get('error') or {}).get('message')}")
        return answer.get("result")
