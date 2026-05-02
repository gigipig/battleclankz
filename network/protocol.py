"""Network wire protocol for Clankship multiplayer.

The host is authoritative. Clients submit intents (Actions); the host
validates + executes them and broadcasts resulting events back. Every
message is a single JSON object followed by a newline — simple and
easy to frame over TCP.

Envelope:
    {"kind": "<kind>", "payload": <...>}

Kinds:
    "hello"   — first client-to-host frame: version + content hash
    "welcome" — host-to-client: assigns entity_id, confirms match
    "action"  — client-to-host: serialized Action
    "event"   — host-to-client: serialized game event (shot, chest, ...)
    "error"   — either direction: fatal protocol error, connection closes
    "ping"    — liveness
    "pong"    — liveness

This module only handles encoding/decoding. Sockets, lobby flow, and
state reconciliation live in their own modules so we can unit-test
the protocol without spinning up a server.
"""

from __future__ import annotations

import json

from engine.actions import Action, action_from_dict


PROTOCOL_VERSION = 1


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

KIND_HELLO = "hello"
KIND_WELCOME = "welcome"
KIND_PLACED = "placed"            # sender finished placing ships
KIND_BEGIN = "begin"              # host confirms battle start + first turn
KIND_SHOOT = "shoot"              # {x, y}
KIND_SHOT_RESULT = "shot_result"  # {x, y, result, sunk_ship}
KIND_BATTLE_OVER = "battle_over"  # sender is defeated
KIND_REMATCH = "rematch"          # sender requests another round
KIND_CHAT = "chat"                # {text}
KIND_BYE = "bye"                  # clean disconnect


def shoot_frame(x: int, y: int) -> bytes:
    return encode(KIND_SHOOT, {"x": int(x), "y": int(y)})


def shot_result_frame(x: int, y: int, result: str, sunk_ship: str = "") -> bytes:
    """result is one of: 'hit', 'miss', 'shielded'."""
    return encode(KIND_SHOT_RESULT, {
        "x": int(x), "y": int(y),
        "result": result,
        "sunk_ship": sunk_ship,
    })
