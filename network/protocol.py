"""Network wire protocol for Clankship multiplayer.

Symmetric peer-to-peer over a single TCP socket, framed by newlines.

Each message is a JSON envelope `{"kind": "<kind>", "payload": <...>}`.
The two interesting kinds are:

  - **action** — sender's intent. The peer that owns the *target* of
    the action runs it through its `Engine`, captures the resulting
    events, and sends them back as `event` frames. (For non-targeted
    actions like Buy/Sell, the originator just runs them locally and
    doesn't put them on the wire.)
  - **event** — a serialized `engine.events.Event`. The receiver feeds
    it into its local bus (via `Engine.emit`, NOT `apply`) so audio,
    renderer, and tracking-grid mirroring fire just like in solo play.

Other kinds (hello/bye/rematch) are control plane and stay simple JSON.
"""

from __future__ import annotations

import json

from engine.actions import Action, action_from_dict


PROTOCOL_VERSION = 3


def encode(kind: str, payload) -> bytes:
    """Serialize a message to a newline-terminated bytes frame."""
    msg = {"kind": kind, "payload": payload}
    return (json.dumps(msg) + "\n").encode("utf-8")


def decode(line: bytes) -> tuple[str, object]:
    """Parse a single newline-stripped wire frame. Returns (kind, payload)."""
    msg = json.loads(line.decode("utf-8"))
    return msg.get("kind", ""), msg.get("payload")


# ---------------------------------------------------------------------------
# Gameplay message kinds (LAN 1v1)
# ---------------------------------------------------------------------------
# The turn-holding peer sends SHOOT; the target peer runs receive_shot on
# their own grid and answers with SHOT_RESULT. Both sides keep turn state
# in sync by applying the same rule (hit → keep turn).

KIND_HELLO = "hello"            # version + content hash + name + seed
KIND_BYE = "bye"                # clean disconnect
KIND_PLACED = "placed"          # sender finished placing ships
KIND_ACTION = "action"          # serialized Action; target's peer runs it
KIND_RESULT = "result"          # apply outcome from target → shooter:
                                #   {events: [...], next_turn: entity_id,
                                #    message: str, succeeded: bool}
KIND_READY = "ready"            # sender finished shopping / wants next round


def parse_action(payload) -> Action:
    return action_from_dict(payload)
