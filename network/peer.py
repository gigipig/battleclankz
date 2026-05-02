"""TCP peer for LAN 1v1 multiplayer.

Simplest reliable shape:
  - One TCP socket between two processes.
  - Each line of UTF-8 JSON is one frame (see network/protocol.py).
  - A background thread reads the socket and pushes frames into a Queue
    so the pygame main loop can poll without blocking.
  - Sends take a tiny lock so the main thread and any future timer
    threads can share the socket safely.

Peer-to-peer — no "host is authoritative" layer. For a 2-player game
with deterministic hit/miss rules this is fine and keeps the design
trivial. If we ever add items/timers/RNG, promote one side to host.
"""

from __future__ import annotations

import queue
import socket
import threading
from typing import Optional

from network.protocol import encode, decode


DEFAULT_PORT = 5565


class Peer:
    """One side of the two-player TCP link."""

    def __init__(self, sock: socket.socket, remote_addr: tuple[str, int]) -> None:
        self.sock = sock
        self.remote_addr = remote_addr
        self.rx: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self._tx_lock = threading.Lock()
        self._buf = b""
        self._stop = False
        self.error: Optional[str] = None
        self.sock.setblocking(True)
        self._thread = threading.Thread(target=self._recv_loop, daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------
    # I/O
    # ------------------------------------------------------------------

    def send(self, kind: str, payload=None) -> bool:
        """Send a framed message. Returns False if the peer is dead."""
        if self._stop:
            return False
        try:
            with self._tx_lock:
                self.sock.sendall(encode(kind, payload))
            return True
        except OSError as e:
            self.error = f"send failed: {e}"
            self._stop = True
            return False

    def poll(self) -> Optional[tuple[str, object]]:
        """Non-blocking read of the next incoming frame, or None."""
        try:
            return self.rx.get_nowait()
        except queue.Empty:
            return None

    def drain(self) -> list[tuple[str, object]]:
        """Pull every currently-queued frame (keeps main loop flowing)."""
        out = []
        while True:
            item = self.poll()
            if item is None:
                return out
            out.append(item)

    def _recv_loop(self) -> None:
        while not self._stop:
            try:
                data = self.sock.recv(4096)
            except OSError as e:
                self.error = f"recv failed: {e}"
                self._stop = True
                return
            if not data:
                self._stop = True
                return
            self._buf += data
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                if not line:
                    continue
                try:
                    kind, payload = decode(line)
                except Exception as e:
                    self.error = f"bad frame: {e}"
                    self._stop = True
                    return
                self.rx.put((kind, payload))

    @property
    def connected(self) -> bool:
        return not self._stop

    def close(self) -> None:
        self._stop = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

def local_ip_guess() -> str:
    """Best-effort guess at the LAN IP to print for the client to type in."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Doesn't actually send packets — just picks the route's local IP.
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    except OSError:
        ip = "127.0.0.1"
    finally:
        s.close()
    return ip


def host_listen(port: int = DEFAULT_PORT, timeout_s: float | None = None) -> Peer:
    """Bind, listen, and accept one client. Blocking."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port))
    srv.listen(1)
    if timeout_s is not None:
        srv.settimeout(timeout_s)
    try:
        client_sock, addr = srv.accept()
    finally:
        srv.close()
    client_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return Peer(client_sock, addr)


def client_connect(host: str, port: int = DEFAULT_PORT, timeout_s: float = 10.0) -> Peer:
    """Open a TCP connection to a host. Blocking until connected or error."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout_s)
    sock.connect((host, port))
    sock.settimeout(None)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return Peer(sock, (host, port))
