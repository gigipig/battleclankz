"""Transport — one bidirectional channel between a client and the server.

Both solo and multiplayer use the same Server/Client pair (engine/server.py,
engine/client.py); the only thing that differs is HOW the bytes (well —
small JSON-shaped dicts) move between them.

Two implementations:

  - ``LocalConnection`` — paired in-process queues. Use when client and
    server live in the same process (solo play, or a host playing
    locally on their own server). Zero serialization, zero networking,
    no thread coordination required beyond the queue itself.

  - ``TCPConnection`` — wraps ``network.peer.Peer``. Use for remote
    clients connecting over LAN/internet. The Peer already handles
    framing, JSON encode/decode, and the background recv thread.

Frames are ``(kind: str, payload: dict)`` tuples — same shape the
existing ``network.protocol`` module uses, so the migration is a
straight swap.
"""

from __future__ import annotations

import queue
from typing import Protocol

from network.peer import Peer


class Connection(Protocol):
    """One end of a client↔server channel.

    Symmetric API on both sides — the side a Connection is on is
    determined by who holds it (a Server holds N; a Client holds 1).
    """

    def send(self, kind: str, payload: dict) -> bool:
        """Push a frame to the other end. Returns False if the channel
        is closed; never blocks."""
        ...

    def drain(self) -> list[tuple[str, dict]]:
        """Pull every frame that's arrived since the last call. Empty
        list if nothing waiting; never blocks."""
        ...

    @property
    def connected(self) -> bool: ...

    def close(self) -> None: ...


# ---------------------------------------------------------------------------
# In-process pair
# ---------------------------------------------------------------------------

class LocalConnection:
    """In-process queue-backed connection. Always paired — see
    ``make_local_pair()``."""

    def __init__(
        self,
        outbox: "queue.Queue[tuple[str, dict]]",
        inbox: "queue.Queue[tuple[str, dict]]",
    ) -> None:
        self._tx = outbox
        self._rx = inbox
        self._closed = False

    def send(self, kind: str, payload: dict) -> bool:
        if self._closed:
            return False
        self._tx.put((kind, payload))
        return True

    def drain(self) -> list[tuple[str, dict]]:
        out: list[tuple[str, dict]] = []
        while True:
            try:
                out.append(self._rx.get_nowait())
            except queue.Empty:
                return out

    @property
    def connected(self) -> bool:
        return not self._closed

    def close(self) -> None:
        self._closed = True


def make_local_pair() -> tuple[LocalConnection, LocalConnection]:
    """Create a connected pair. ``a.send(...)`` arrives in ``b.drain()``
    and vice versa."""
    qa: "queue.Queue[tuple[str, dict]]" = queue.Queue()
    qb: "queue.Queue[tuple[str, dict]]" = queue.Queue()
    # a writes to qb (b's inbox), reads from qa (a's inbox)
    a = LocalConnection(outbox=qb, inbox=qa)
    b = LocalConnection(outbox=qa, inbox=qb)
    return a, b


# ---------------------------------------------------------------------------
# TCP wrapper
# ---------------------------------------------------------------------------

class TCPConnection:
    """Wraps ``network.peer.Peer`` so it satisfies the ``Connection``
    protocol. Peer already does background recv + JSON framing; this is
    a pass-through with the right method names."""

    def __init__(self, peer: Peer) -> None:
        self._peer = peer

    def send(self, kind: str, payload: dict) -> bool:
        return self._peer.send(kind, payload)

    def drain(self) -> list[tuple[str, dict]]:
        return self._peer.drain()

    @property
    def connected(self) -> bool:
        return self._peer.connected

    def close(self) -> None:
        self._peer.close()
