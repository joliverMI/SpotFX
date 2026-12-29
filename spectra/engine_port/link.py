"""One connection to an engine's socket.

The engine reads one JSON message a line and answers each request with one
reply line, in the order the requests came. After a watch message the
connection is a feed: the engine writes lines until the watcher closes it.

`Link` is the request side. `post()` writes a message at once and hands
back the future of its reply, so a caller that cannot await still keeps its
place in the order; `request()` awaits that reply. `feed()` opens a
connection of its own for one watch message.
"""
from __future__ import annotations

import asyncio
from collections import deque
from typing import AsyncIterator, Awaitable, Callable, Optional

from spectra.engine_port import messages as m

#: The longest line either side sends; the engine's own limit.
LINE_LIMIT = 8 * 1024 * 1024
CONNECT_TIMEOUT_S = 1.0
REPLY_TIMEOUT_S = 2.0

#: Opens a connection: () -> (reader, writer), as asyncio.open_connection.
Connect = Callable[[], Awaitable[tuple]]


class LinkDown(ConnectionError):
    """The engine's socket is not answering."""


async def open_tcp(host: str, port: int) -> tuple:
    return await asyncio.open_connection(host, port, limit=LINE_LIMIT)


def tcp(host: str, port: int) -> Connect:
    async def connect():
        return await open_tcp(host, port)
    return connect


def _line(msg: m.Message) -> bytes:
    return m.encode(msg).encode("utf-8") + b"\n"


def _seen(reply: "asyncio.Future") -> None:
    """Read a failed reply's exception, so one nobody awaits is not logged
    as never retrieved."""
    if not reply.cancelled():
        reply.exception()


class Link:
    def __init__(self, connect: Connect) -> None:
        self._connect = connect
        self._writer = None
        self._reading: Optional[asyncio.Task] = None
        self._waiting: deque[asyncio.Future] = deque()

    @property
    def up(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    @property
    def peer(self) -> Optional[tuple]:
        """The address this connection reached, or None while it is down
        or has no address (a test's pipe)."""
        if not self.up:
            return None
        return self._writer.get_extra_info("peername")

    @property
    def unanswered(self) -> int:
        """How many lines written here the engine has not answered yet."""
        return len(self._waiting)

    async def open(self) -> None:
        self.close()
        reader, writer = await asyncio.wait_for(self._connect(), CONNECT_TIMEOUT_S)
        self._writer = writer
        self._reading = asyncio.get_running_loop().create_task(
            self._read(reader, writer), name="engine-link-read")

    def post(self, msg: m.Message) -> "asyncio.Future[m.Message]":
        """Write `msg` now; the future of its reply. Never waits."""
        if not self.up:
            raise LinkDown("the engine's socket is not connected")
        reply = asyncio.get_running_loop().create_future()
        reply.add_done_callback(_seen)
        self._writer.write(_line(msg))
        self._waiting.append(reply)
        return reply

    async def request(self, msg: m.Message,
                      timeout_s: float = REPLY_TIMEOUT_S) -> m.Message:
        reply = self.post(msg)
        try:
            return await asyncio.wait_for(reply, timeout_s)
        except asyncio.TimeoutError:
            # Replies come in order, so a missing one leaves every later
            # reply matched to the wrong request.
            self.close()
            raise LinkDown(f"the engine did not answer {msg.KIND} "
                           f"within {timeout_s} s") from None

    async def drain(self) -> None:
        """Wait until the lines written so far have left this process."""
        if self.up:
            await self._writer.drain()

    async def _read(self, reader, writer) -> None:
        try:
            while True:
                line = await reader.readline()
                if not line or not self._waiting:
                    break
                reply = self._waiting.popleft()
                if reply.done():
                    continue
                try:
                    reply.set_result(m.decode(line))
                except m.MessageError as exc:
                    reply.set_exception(exc)
        except (OSError, ValueError):
            # ValueError: a line over LINE_LIMIT.
            pass
        finally:
            if self._writer is writer:
                self._reading = None
                self.close()

    def close(self) -> None:
        writer, self._writer = self._writer, None
        reading, self._reading = self._reading, None
        if reading is not None and reading is not asyncio.current_task():
            reading.cancel()
        if writer is not None:
            writer.close()
        while self._waiting:
            reply = self._waiting.popleft()
            if not reply.done():
                reply.set_exception(LinkDown("the engine's connection closed"))


async def feed(connect: Connect, msg: m.Message) -> AsyncIterator[m.Message]:
    """Each line the engine sends after `msg`, on a connection of its own,
    until the engine closes it."""
    reader, writer = await asyncio.wait_for(connect(), CONNECT_TIMEOUT_S)
    try:
        writer.write(_line(msg))
        while True:
            line = await reader.readline()
            if not line:
                return
            yield m.decode(line)
    finally:
        writer.close()
