"""Engine — the single seam both solo and multiplayer run through.

Wraps a `World` + `EventBus` and gives callers one verb: `apply(action)`.
Every `Event` emitted while the action runs is captured and returned, so
the multiplayer host can forward them to a peer (and a future replay
recorder can stream them to disk) without any subscriber bookkeeping.

Solo loop today still calls `action.execute(world, bus)` directly; that
path is byte-for-byte equivalent to `Engine.apply(action)`. Migrating
solo onto Engine in a follow-up is mechanical — the seam is here.

Why a thin facade rather than a full game-tick reducer:
  - Actions already encode all mutations (engine/actions.py).
  - Events already cover everything subscribers care about.
  - The only thing missing was a single place to plug "send these
    events to the network" without each Action knowing about networking.
"""

from __future__ import annotations

from typing import Callable, Optional

from engine.actions import Action, ActionResult
from engine.ecs import World
from engine.events import Event, EventBus


class Engine:
    """World + EventBus + apply(action) -> (result, events).

    The captured-events list is the contract MP relies on: the host
    runs an action, gets back the events, and broadcasts them. The
    capturing wrapper is installed once at construction so every Action
    (including weapon dispatchers that emit cascading ShotFired events)
    is included automatically.
    """

    def __init__(self) -> None:
        self.world = World()
        self.bus = EventBus()
        self._captured: list[Event] = []
        self._capturing: bool = False
        self._original_emit: Callable[[Event], Event] = self.bus.emit

        def capturing_emit(event: Event) -> Event:
            if self._capturing:
                self._captured.append(event)
            return self._original_emit(event)

        self.bus.emit = capturing_emit  # type: ignore[assignment]

    def apply(self, action: Action) -> tuple[ActionResult, list[Event]]:
        """Run `action` against the world, returning (result, emitted_events).

        Events are captured in emit-order, including any cascaded events
        emitted by subscribers (subscribers don't normally emit, but if
        one does, it's captured too — desirable for MP forwarding).
        """
        self._capturing = True
        self._captured = []
        try:
            result = action.execute(self.world, self.bus)
        finally:
            events = self._captured
            self._captured = []
            self._capturing = False
        return result, events

    def emit(self, event: Event) -> Event:
        """Emit an event without capturing — for events that arrived from
        the network and should fire local subscribers (audio, renderer)
        but must not be re-broadcast back."""
        return self._original_emit(event)
