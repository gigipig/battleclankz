"""Server — owns the only authoritative World.

Clients send Actions; the server validates ownership, applies them via
``Engine.apply``, captures emitted events, and broadcasts those events
to every connected client. Each client's renderer/audio/log handlers
fire from their *own* view world's bus (see ``engine/client.py``);
this module never reaches into rendering.

Solo and multiplayer instantiate the same Server. The only difference
is the kind of ``Connection`` plugged into ``add_player``:

  * Solo — host attaches one ``LocalConnection`` for the human player
    and (eventually) one more for the AI driver. Both run in the same
    process; ``tick()`` fires from the renderer loop.

  * Multiplayer — host attaches one ``LocalConnection`` for itself
    (paired with its in-process Client) and one ``TCPConnection`` per
    remote player.

Wire frames are ``(kind, payload)`` tuples; the kinds are namespaced
under this module so future evolution doesn't collide with the legacy
``network.protocol`` constants used by ``mp_battle.py`` today.

Privacy: certain events leak information they shouldn't (ShipPlaced
exposes coordinates of the placer's fleet). Server applies a per-event
filter before broadcast — see ``_visibility_for``.
"""

from __future__ import annotations

from typing import Iterable

from engine.actions import (
    Action, ShootAction, SignalReadyAction, UseWeaponAction, action_from_dict,
)
from engine.engine import Engine
from engine.events import (
    Event, PhaseChanged, ShipPlaced, ShipRevealed, ChestRevealed, TurnChanged,
    event_to_dict,
)
from engine.transport import Connection


# Wire kinds the Server cares about. Clients use the matching set on
# the Client side. Keep these short — they're sent on every frame.
KIND_ACTION = "action"   # client → server: Action.to_dict()
KIND_EVENT = "event"     # server → client: event_to_dict()
KIND_ACK = "ack"         # server → originator: ActionResult summary


class Server:
    """Authoritative game server.

    Construction is empty; the host wires up the Engine's world (player
    entities, ship templates, item catalog, etc.) before calling
    ``add_player``. Once players are attached, drive the loop with
    ``tick()`` from whatever main loop owns timing.
    """

    def __init__(self, engine: Engine | None = None) -> None:
        self.engine: Engine = engine if engine is not None else Engine()
        # entity_id ↔ connection (one client per player entity).
        self._conn_for_entity: dict[int, Connection] = {}
        self._entity_for_conn: dict[int, int] = {}  # id(conn) → entity_id
        self._last_action_sender: int = 0  # see _handle_action

    # ------------------------------------------------------------------
    # Membership
    # ------------------------------------------------------------------

    def add_player(self, conn: Connection, entity_id: int) -> None:
        """Attach a client connection bound to ``entity_id``.

        Caller is responsible for setting up the entity in the engine's
        world (Player + Fleet + Inventory + Currency components etc.)
        BEFORE calling this — Server doesn't presume a player schema.
        """
        self._conn_for_entity[entity_id] = conn
        self._entity_for_conn[id(conn)] = entity_id

    def remove_player(self, entity_id: int) -> None:
        conn = self._conn_for_entity.pop(entity_id, None)
        if conn is not None:
            self._entity_for_conn.pop(id(conn), None)
            conn.close()

    @property
    def player_ids(self) -> list[int]:
        return list(self._conn_for_entity.keys())

    # ------------------------------------------------------------------
    # Main loop hook
    # ------------------------------------------------------------------

    def tick(self) -> None:
        """Drain every client's input queue, apply actions, broadcast
        events. Non-blocking — call once per host frame."""
        for entity_id in list(self._conn_for_entity.keys()):
            conn = self._conn_for_entity.get(entity_id)
            if conn is None:
                continue
            for kind, payload in conn.drain():
                if kind == KIND_ACTION:
                    self._handle_action(entity_id, payload)
                # Other kinds (chat, ping, ...) added here as needed.

    # ------------------------------------------------------------------
    # Server-side actors (AI / NPC drivers)
    # ------------------------------------------------------------------

    def apply_as(self, entity_id: int, action: Action):
        """Apply an action on behalf of a server-side actor (no client
        connection needed).

        Used for NPC bots in solo and lobby modes — the AI runs in the
        same process as the server, so wire-serialization through a
        connection is wasteful. Same downstream behaviour as
        ``_handle_action``: broadcasts events to all clients, emits
        TurnChanged for combat actions, runs ready-tally for signals.

        Returns the ``ActionResult`` so the caller (typically an
        AIDriver) can decide what to do next without going through ack
        routing.
        """
        if action.entity_id != entity_id:
            from engine.actions import ActionResult, ResultType
            return ActionResult(
                ResultType.FAILURE,
                f"apply_as: entity_id {entity_id} can't act as {action.entity_id}",
            )
        self._last_action_sender = entity_id
        result, events = self.engine.apply(action)
        for event in events:
            self._broadcast_event(event)
        if (result.succeeded
                and isinstance(action, (ShootAction, UseWeaponAction))):
            extra = bool(result.data.get("extra_turn", False))
            target_id = getattr(action, "target_id", action.entity_id)
            next_id = action.entity_id if extra else target_id
            self._broadcast_event(TurnChanged(next_entity_id=next_id))
        if isinstance(action, SignalReadyAction) and result.succeeded:
            self._tally_ready(result.data.get("phase", ""))
        return result

    # ------------------------------------------------------------------
    # Action dispatch
    # ------------------------------------------------------------------

    def _handle_action(self, sender_id: int, payload: dict) -> None:
        try:
            action = action_from_dict(payload)
        except Exception as exc:
            self._send_to(sender_id, KIND_ACK, {
                "succeeded": False,
                "message": f"unparseable action: {exc}",
                "data": {},
            })
            return

        # Authority check: a client can only act AS its own entity.
        # Lets us trust action.entity_id throughout the action layer.
        if action.entity_id != sender_id:
            self._send_to(sender_id, KIND_ACK, {
                "succeeded": False,
                "message": (
                    f"unauthorized: client {sender_id} tried to act as "
                    f"entity {action.entity_id}"
                ),
                "data": {},
            })
            return

        # Captured for _tally_ready below. apply() doesn't expose the
        # sender, but the ready-tally path runs synchronously inside
        # _handle_action so a sender attribute is fine.
        self._last_action_sender = sender_id
        result, events = self.engine.apply(action)

        # Ack to the originator FIRST so they can update their UI
        # (next-turn, weapon-consumed, etc.) before the event flood.
        self._send_to(sender_id, KIND_ACK, {
            "succeeded": result.succeeded,
            "message": result.message,
            "data": dict(result.data),
        })

        # Then broadcast events to every relevant client.
        for event in events:
            self._broadcast_event(event)

        # Domain rule for turn-ending actions: shooter keeps turn on a
        # successful hit (extra_turn=True), otherwise the action's
        # target gets the turn. Powerups (Buy/Sell/Shield/Move/etc.)
        # don't end turn — only ShootAction + UseWeaponAction do.
        # Emitted AFTER the events so clients can update audio/log
        # for the shot before the turn indicator flips.
        if (result.succeeded
                and isinstance(action, (ShootAction, UseWeaponAction))):
            extra = bool(result.data.get("extra_turn", False))
            target_id = getattr(action, "target_id", action.entity_id)
            next_id = action.entity_id if extra else target_id
            self._broadcast_event(TurnChanged(next_entity_id=next_id))

        # Phase coordination: when every connected player has signalled
        # ready for phase X, broadcast PhaseChanged(phase=X) and clear
        # the tally. Lets clients gate transitions ("shop done" → next
        # round) without each peer tracking the other's state directly.
        if isinstance(action, SignalReadyAction) and result.succeeded:
            self._tally_ready(result.data.get("phase", ""))

    def _tally_ready(self, phase: str) -> None:
        if not phase:
            return
        key = f"ready_set:{phase}"
        ready: set[int] = self.engine.world.get_resource(key) or set()
        ready = set(ready)  # copy in case caller mutates
        ready.add(self._last_action_sender)
        if ready >= set(self._conn_for_entity.keys()):
            self.engine.world.set_resource(key, set())
            self._broadcast_event(PhaseChanged(phase=phase))
        else:
            self.engine.world.set_resource(key, ready)

    # ------------------------------------------------------------------
    # Event broadcast (with visibility rules)
    # ------------------------------------------------------------------

    def broadcast_event(self, event: Event) -> None:
        """Public API for the host to publish events the server itself
        generates (encounter detection, NPC tick events, etc.)."""
        self._broadcast_event(event)

    def _broadcast_event(self, event: Event) -> None:
        targets = self._visibility_for(event)
        envelope = event_to_dict(event)
        for entity_id in targets:
            self._send_to(entity_id, KIND_EVENT, envelope)

    def _visibility_for(self, event: Event) -> Iterable[int]:
        """Which player entities should receive this event.

        Default: all players. Overrides:

          * ``ShipPlaced`` — only the placer (placement is secret;
            opponents must discover ship locations through gameplay).
          * ``ChestRevealed`` — both shooter (saw the result) and the
            owner of the grid (their chest just got popped). Today
            both already get it via "all players," but future open-
            ocean visibility may need to gate this.
        """
        if isinstance(event, ShipPlaced):
            return [event.entity_id]
        if isinstance(event, ShipRevealed):
            # Only the oracle's caster sees the reveal — the target
            # already knows where their own ships are, and forwarding
            # the segment list would just be noise (and a tiny intel
            # leak: "I just got oracle'd").
            return [event.viewer_id]
        return list(self._conn_for_entity.keys())

    # ------------------------------------------------------------------
    # Internal send
    # ------------------------------------------------------------------

    def _send_to(self, entity_id: int, kind: str, payload: dict) -> bool:
        conn = self._conn_for_entity.get(entity_id)
        if conn is None or not conn.connected:
            return False
        return conn.send(kind, payload)
