"""Event bus for decoupled system communication.

Any system can emit events, any system can listen. This prevents the
spaghetti that happens when combat needs to talk to UI needs to talk
to sound needs to talk to networking. Instead:

    bus = EventBus()
    bus.on(DamageDealt, update_health_bar)
    bus.on(DamageDealt, play_hit_sound)
    bus.on(DamageDealt, broadcast_to_clients)
    bus.emit(DamageDealt(target=goblin, amount=5))

Each listener fires independently. Adding a new system (sound, particles,
achievements, networking) means adding listeners — never modifying emitters.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Type
from collections import defaultdict
from enum import Enum, auto


# ---------------------------------------------------------------------------
# Base event
# ---------------------------------------------------------------------------

@dataclass
class Event:
    """Base class for all events. Subclass with relevant fields."""
    pass


# ---------------------------------------------------------------------------
# Event priority — controls listener execution order
# ---------------------------------------------------------------------------

class Priority(Enum):
    """Listener priority. Lower value fires first."""
    FIRST = auto()   # validation, cancellation checks
    NORMAL = auto()   # standard game logic
    LATE = auto()     # UI, sound, cosmetic reactions
    LAST = auto()     # networking, logging, analytics


# ---------------------------------------------------------------------------
# Event bus
# ---------------------------------------------------------------------------

class EventBus:
    """Central publish/subscribe hub.

    Supports:
    - Priority ordering (validators before logic before UI)
    - Event cancellation (a validator can stop propagation)
    - One-shot listeners (fire once then auto-remove)
    - Scoped listener groups (remove all listeners for a system at once)
    """

    def __init__(self) -> None:
        # event_type -> list of (priority, callback, one_shot, group)
        self._listeners: dict[Type[Event], list[_Listener]] = defaultdict(list)
        self._sorted: dict[Type[Event], bool] = defaultdict(lambda: True)

    def on(
        self,
        event_type: Type[Event],
        callback: Callable[[Event], Any],
        priority: Priority = Priority.NORMAL,
        one_shot: bool = False,
        group: str | None = None,
    ) -> None:
        """Register a listener for an event type."""
        listener = _Listener(priority, callback, one_shot, group)
        self._listeners[event_type].append(listener)
        self._sorted[event_type] = False

    def off(
        self,
        event_type: Type[Event],
        callback: Callable[[Event], Any],
    ) -> None:
        """Remove a specific listener."""
        self._listeners[event_type] = [
            l for l in self._listeners[event_type] if l.callback is not callback
        ]

    def off_group(self, group: str) -> None:
        """Remove all listeners in a named group.

        Useful for cleanup: ``bus.off_group("level_3")`` removes everything
        that was specific to floor 3 when the player descends.
        """
        for event_type in self._listeners:
            self._listeners[event_type] = [
                l for l in self._listeners[event_type] if l.group != group
            ]

    def emit(self, event: Event) -> Event:
        """Fire an event to all registered listeners.

        Returns the event (which listeners may have mutated/cancelled).
        """
        event_type = type(event)
        listeners = self._listeners.get(event_type)
        if not listeners:
            return event

        if not self._sorted[event_type]:
            listeners.sort(key=lambda l: l.priority.value)
            self._sorted[event_type] = True

        to_remove: list[_Listener] = []
        for listener in listeners:
            if getattr(event, "cancelled", False):
                break
            listener.callback(event)
            if listener.one_shot:
                to_remove.append(listener)

        for listener in to_remove:
            listeners.remove(listener)

        return event

    def clear(self) -> None:
        """Remove all listeners. Used between levels or in tests."""
        self._listeners.clear()
        self._sorted.clear()


# ---------------------------------------------------------------------------
# Internal
# ---------------------------------------------------------------------------

@dataclass
class _Listener:
    priority: Priority
    callback: Callable[[Event], Any]
    one_shot: bool
    group: str | None


# ---------------------------------------------------------------------------
# Common event types — game systems will define more alongside their logic
# ---------------------------------------------------------------------------

@dataclass
class Cancelled(Event):
    """Mixin-style: add ``cancelled: bool = False`` to any event that
    validators should be able to block."""
    cancelled: bool = False


# ---------------------------------------------------------------------------
# Event serialization — same shape as Action.to_dict so the multiplayer
# host can broadcast captured events to clients without each event class
# knowing about the wire format.
# ---------------------------------------------------------------------------

_EVENT_REGISTRY: dict[str, Type[Event]] = {}


def register_event(cls: Type[Event]) -> Type[Event]:
    """Decorator: mark an Event subclass as wire-serializable."""
    _EVENT_REGISTRY[cls.__name__] = cls
    return cls


def event_to_dict(event: Event) -> dict:
    """Serialize an event to a JSON-safe envelope `{type, fields}`."""
    from dataclasses import asdict
    return {"type": event.__class__.__name__, "fields": asdict(event)}


def event_from_dict(payload: dict) -> Event:
    """Rebuild an Event from a `to_dict()` envelope. Raises on unknown type."""
    type_name = payload.get("type")
    fields = payload.get("fields") or {}
    cls = _EVENT_REGISTRY.get(type_name)
    if cls is None:
        raise ValueError(f"Unknown event type: {type_name!r}")
    return cls(**fields)


def registered_events() -> dict[str, Type[Event]]:
    """Read-only view of the event registry (name -> class)."""
    return dict(_EVENT_REGISTRY)


# ---------------------------------------------------------------------------
# Battleships events
# ---------------------------------------------------------------------------

@register_event
@dataclass
class ShipPlaced(Event):
    entity_id: int = 0
    ship_id: str = ""
    x: int = 0
    y: int = 0
    horizontal: bool = True


@register_event
@dataclass
class ShotFired(Event):
    shooter_id: int = 0
    target_id: int = 0
    x: int = 0
    y: int = 0
    hit: bool = False
    sunk_ship: str = ""  # ship name if sunk, empty otherwise
    # Length of `sunk_ship` (0 when not a sink). Lets receivers compute
    # gold via GOLD_PER_SINK[length] without needing the target's full
    # fleet metadata — important for MP / server-auth where the shooter
    # doesn't have authoritative access to the target's ship lengths.
    length: int = 0
    # True when a shield absorbed the shot — the tile is "damaged" but
    # not destroyed. Renderer paints DAMAGED on the shooter's tracking;
    # next shot at the same tile resolves normally (likely a HIT).
    damaged: bool = False


@register_event
@dataclass
class AllShipsPlaced(Event):
    """Fired when all players have finished placing ships."""
    pass


@register_event
@dataclass
class ChestRevealed(Event):
    """A hidden chest was found when a shot missed on that tile."""
    shooter_id: int = 0
    x: int = 0
    y: int = 0


@register_event
@dataclass
class PowerupUsed(Event):
    """A player used a powerup — all players are notified (but not the details)."""
    user_id: int = 0
    powerup_name: str = ""


@register_event
@dataclass
class BattleOver(Event):
    winner_id: int = 0
    loser_id: int = 0


@register_event
@dataclass
class TurnChanged(Event):
    """Server signals whose turn it is now.

    Emitted after any action that may end a turn — UseWeaponAction,
    ShootAction. Powerups and Buy/Sell don't trigger this since they
    don't end turn. ``next_entity_id`` is the player who should act
    next; clients compare against their ``local_id``.
    """
    next_entity_id: int = 0


@register_event
@dataclass
class PhaseChanged(Event):
    """Server signals a session-wide phase transition.

    Phases match the solo state machine: ``"placement"``, ``"battle"``,
    ``"rewards"``, ``"shop"``, ``"match_over"``. Clients subscribe to
    drive music transitions, render-state swaps, and per-phase UI
    (e.g. show the shop screen). For ``"match_over"``, ``winner_id``
    identifies who won; zero on draw / pre-match.

    The server is the only emitter — clients should never publish this.
    """
    phase: str = ""
    winner_id: int = 0


@register_event
@dataclass
class ShipRevealed(Event):
    """An Oracle's-Eye-style scan exposed a whole ship to ``viewer_id``.

    The viewer's renderer treats ``segments`` as a translucent ship hint
    over their tracking grid — UNKNOWN tiles in the set draw as a faint
    pink outline so the player knows where to aim. Already-resolved
    HIT/MISS tiles render normally on top.

    ``segments`` is a list of ``[x, y]`` pairs (lists, not tuples — the
    JSON wire layer flattens tuples to lists, so subscribers should
    iterate as ``for x, y in event.segments`` and treat each pair as
    indexable).

    Server filters this event to ``viewer_id`` only — the target whose
    ship was revealed never receives it (no UI clutter, no leak of
    "I oracle'd you" intel).
    """
    viewer_id: int = 0
    target_id: int = 0
    ship_name: str = ""
    segments: list = field(default_factory=list)


@register_event
@dataclass
<<<<<<< HEAD
class CannonballFired(Event):
    """A ship fired its cannon. Broadcast to all clients so every
    peer can animate the arc. The trajectory is fully specified so
    clients don't need to re-simulate: lerp from (start) to (end)
    over ``flight_time`` seconds, with a visual height arc.

    ``reload_remaining`` is the shooter's new reload countdown — lets
    the shooter's own HUD update without a separate message.
    """
    shooter_id: int = 0
    start_x: float = 0.0
    start_y: float = 0.0
    end_x: float = 0.0
    end_y: float = 0.0
    flight_time: float = 1.8
    reload_remaining: float = 2.5


@register_event
@dataclass
class CannonballLanded(Event):
    """Emitted by the server's physics tick when a cannonball's flight
    time expires. Landing position included for VFX (splash).
    Future: carry damage / hit info once encounter system exists.
    """
    shooter_id: int = 0
    x: float = 0.0
    y: float = 0.0


@register_event
@dataclass
=======
>>>>>>> e9eab24 (nuts lobby)
class ShipMoved(Event):
    """Open-ocean lobby — server broadcasts each ship's authoritative
    pose every physics tick (or every Nth tick for bandwidth).

    The fields are exactly what the view world's ``SeaPosition``,
    ``Heading``, and ``ShipPhysics`` need to update — replay snaps to
    the new values without interpolation. (Smoothing can land later as
    a renderer-side concern; the wire stays simple.)
    """
    entity_id: int = 0
    x: float = 0.0
    y: float = 0.0
    angle: float = 0.0
    speed: float = 0.0
    target: float = 0.0
<<<<<<< HEAD
    reload_remaining: float = 0.0
=======
>>>>>>> e9eab24 (nuts lobby)


@register_event
@dataclass
class FleetRosterChanged(Event):
    """Server tells a client their (or another player's) FleetRoster
    changed — typically after a ``BattleOver`` mutation in MP.

    ``ships`` is a list of serializable dicts (``ShipTemplate.__dict__``
    shape: ``{ship_id, name, length, color}``). Replay-side rebuilds
    them into ``ShipTemplate`` instances and overwrites the entity's
    ``FleetRoster.ships``. Color tuples round-trip through JSON as
    lists; the rebuild step coerces back to ``tuple``.

    Broadcast to all clients so each side's view of every roster stays
    synced — useful for the upcoming lobby where a sailing player's
    ship-count badge needs to update when an off-screen encounter
    finishes.
    """
    entity_id: int = 0
    ships: list = field(default_factory=list)  # list[dict]


@register_event
@dataclass
class MissesCleared(Event):
    """Movement or repair effect erased MISS markers from a fleet's view.

    The actor (``entity_id``) used a relocation or repair item; per the game
    rule those effects wipe *every* miss-marker the actor has accumulated on
    their own board, and mirror the change onto each opposing tracking grid
    (so the opponent loses that search information too). Listeners fade the
    cleared markers on whichever panel the player is currently viewing and
    play the accompanying SFX.

    The event fires once per *affected* fleet, not once per item use:
      - one emission with ``entity_id = actor`` for the actor's own grid
      - one emission per opposing fleet whose tracking actually changed
    """
    entity_id: int = 0
    tiles: list = field(default_factory=list)  # list[tuple[int, int]]
