"""Client — thin adapter for one player's view of an authoritative server.

The Client owns:

  * a ``Connection`` to the server (local in-process, or TCP)
  * its ``local_id`` — the entity id this client controls
  * a ``view`` Engine — a passive mirror world used by the renderer
    and audio handlers, mutated only by replaying server events
    (never by ``apply``)

Game loop pattern::

    client = Client(conn, local_id=1)
    client.view.bus.on(ShotFired, audio_on_shot)
    client.view.bus.on(BattleOver, on_battle_over)

    while running:
        client.tick()                 # drain server frames, fire bus
        if user_clicked_a_tile:
            client.send_action(UseWeaponAction(...))
        renderer.render(client.view.world)

The Client never calls ``apply`` on its view world — all state changes
arrive via events from the server, which ``replay`` translates into
view-world mutations (engine/replay.py).
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.actions import Action, ActionResult, ResultType
from engine.engine import Engine
from engine.events import Event, event_from_dict
from engine.replay import replay_event
from engine.server import KIND_ACK, KIND_ACTION, KIND_EVENT
from engine.transport import Connection


@dataclass
class Ack:
    """Server's response to one of our actions."""
    succeeded: bool
    message: str
    data: dict


class Client:
    def __init__(self, conn: Connection, local_id: int,
                 view: Engine | None = None) -> None:
        self.conn = conn
        self.local_id = local_id
        # The view is the renderer's source of truth. Subscribers (audio,
        # battle log, miss fades) hang off this bus.
        self.view: Engine = view if view is not None else Engine()
        # Last few acks queued for the caller. Most clients only care
        # about the most recent one — but we keep a list so a fast loop
        # doesn't drop one.
        self._pending_acks: list[Ack] = []

    # ------------------------------------------------------------------
    # Send
    # ------------------------------------------------------------------

    def send_action(self, action: Action) -> bool:
        """Push ``action`` to the server. Authority lives there; nothing
        is applied locally. The server's response (and any resulting
        events) arrive via the next ``tick()``."""
        if action.entity_id != self.local_id:
            # Server would reject this anyway — fail fast for clarity.
            self._pending_acks.append(Ack(
                succeeded=False,
                message=(
                    f"client local_id={self.local_id} can't issue action "
                    f"with entity_id={action.entity_id}"
                ),
                data={},
            ))
            return False
        return self.conn.send(KIND_ACTION, action.to_dict())

    # ------------------------------------------------------------------
    # Receive
    # ------------------------------------------------------------------

    def tick(self) -> list[Event]:
        """Drain incoming server frames. For each event:

          * mutate the view world via ``replay_event``
          * emit on view bus so subscribers (audio, renderer, log) fire

        Returns the list of events processed this tick — most callers
        don't need it (subscribers handle reactions) but tests find it
        useful to assert against.
        """
        events: list[Event] = []
        for kind, payload in self.conn.drain():
            if kind == KIND_EVENT:
                try:
                    event = event_from_dict(payload)
                except Exception:
                    continue
                replay_event(self.view.world, event)
                self.view.emit(event)
                events.append(event)
            elif kind == KIND_ACK:
                self._pending_acks.append(Ack(
                    succeeded=bool(payload.get("succeeded", False)),
                    message=str(payload.get("message", "")),
                    data=dict(payload.get("data", {})),
                ))
        return events

    def take_acks(self) -> list[Ack]:
        """Pop and return all pending action acks. Empty list if none.
        Caller should check this after every ``tick()`` to react to its
        own action results (next-turn, weapon-consumed, errors)."""
        out, self._pending_acks = self._pending_acks, []
        return out

    @property
    def connected(self) -> bool:
        return self.conn.connected

    def close(self) -> None:
        self.conn.close()


def ack_to_result(ack: Ack) -> ActionResult:
    """Adapter: re-shape a server Ack into the ActionResult callers
    used to get from ``action.execute(...)`` directly. Useful while
    code is being migrated off direct-execute calls."""
    return ActionResult(
        result_type=ResultType.SUCCESS if ack.succeeded else ResultType.FAILURE,
        message=ack.message,
        data=dict(ack.data),
    )
