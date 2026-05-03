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
from engine.events import Event, event_from_dict, event_to_dict


PROTOCOL_VERSION = 2


def encode(kind: str, payload) -> bytes:
    """Serialize a message to a newline-terminated bytes frame."""
    msg = {"kind": kind, "payload": payload}
    return (json.dumps(msg) + "\n").encode("utf-8")


def decode(line: bytes) -> tuple[str, object]:
    """Parse a single newline-stripped wire frame. Returns (kind, payload)."""
    msg = json.loads(line.decode("utf-8"))
    return msg.get("kind", ""), msg.get("payload")


def encode_action(action: Action) -> bytes:
    """Shortcut: serialize an Action to an 'action' frame."""
    return encode("action", action.to_dict())


def decode_action(payload) -> Action:
    """Shortcut: pull an Action from an 'action' frame payload."""
    return action_from_dict(payload)


def hello_frame(player_name: str, content_hash: str) -> bytes:
    return encode("hello", {
        "version": PROTOCOL_VERSION,
        "player_name": player_name,
        "content_hash": content_hash,
    })


def welcome_frame(entity_id: int, seed: int) -> bytes:
    return encode("welcome", {
        "version": PROTOCOL_VERSION,
        "entity_id": entity_id,
        "seed": seed,
    })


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
KIND_CHAT = "chat"              # {text}


def action_frame(action: Action) -> bytes:
    """Wire-encode an Action so the target peer can run it."""
    return encode(KIND_ACTION, action.to_dict())


def result_frame(events: list, next_turn: int, message: str = "",
                 succeeded: bool = True) -> bytes:
    """Wire-encode an apply outcome — events captured + whose turn is next."""
    return encode(KIND_RESULT, {
        "events": [event_to_dict(e) for e in events],
        "next_turn": int(next_turn),
        "message": message,
        "succeeded": bool(succeeded),
    })


def parse_action(payload) -> Action:
    return action_from_dict(payload)


def parse_events(payload) -> list:
    """Pull the event list out of a KIND_RESULT payload."""
    return [event_from_dict(d) for d in payload.get("events", [])]
