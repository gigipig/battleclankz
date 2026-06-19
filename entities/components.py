"""Component definitions — pure data, no behavior.

Components are small, focused data containers attached to entities.
New mechanics = new components, not new class hierarchies.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Player:
    """Tag component — marks an entity as player-controlled."""
    pass


@dataclass
class Name:
    """Display name for an entity."""
    name: str = "unnamed"


@dataclass
class Fleet:
    """Tracks a player's fleet state — their grid and placement status."""
    grid: object = None  # BattleGrid instance (avoid circular import)
    ships_placed: bool = False


@dataclass
class FleetRoster:
    """Persistent per-player ship list.

    In MP this is the meta-progression: every encounter starts with a
    Carrier(5) only, win → next standard ship appended (cap at the full
    standard 5-ship fleet), loss → reset to a single Carrier. Mutated
    only by the server on ``BattleOver`` and synced to clients via the
    ``FleetRosterChanged`` event (see ``engine/events.py`` and
    ``engine/replay.py``).

    Solo entities don't get this component — placement falls back to the
    global ``ship_templates`` resource so the existing 5-ship solo flow
    is unchanged. The resolver is ``engine/grid.py::templates_for``.
    """
    ships: list = field(default_factory=list)  # list[ShipTemplate]


@dataclass
class SeaPosition:
    """Continuous-coordinate position in the open-ocean lobby world.

    Units are world tiles (the renderer scales by tile-pixel size).
    Origin (0, 0) is the centre of the circular sea; +x = east, +y =
    south (matches pygame screen-space). Tile rendering is purely
    visual — ship motion is float-continuous, not tile-locked.
    """
    x: float = 0.0
    y: float = 0.0


@dataclass
class Heading:
    """Ship facing in radians. 0 = east (+x), pi/2 = south (+y).

    Ships turn in 45° quanta via ``TurnShipAction``; the action snaps
    ``angle`` to the nearest pi/4 step and applies the 80% speed cut.
    """
    angle: float = 0.0


@dataclass
class ShipPhysics:
    """Linear motion state for a sailing ship.

    The lobby's physics tick (``engine/sea.py::step_world``) advances
    ``speed`` toward ``target`` each frame, capped at ``max_forward`` /
    ``max_reverse`` (signed: negative = reverse). When no input is
    held, the client should send ``SetThrottleAction(target=0.0)`` so
    drag pulls speed back to zero. ``accel`` is in units/sec².
    """
    speed: float = 0.0          # current signed speed (units/sec)
    target: float = 0.0         # desired signed speed
<<<<<<< HEAD
    max_forward: float = 10.0
    max_reverse: float = -3.0
    accel: float = 7.0


@dataclass
class CannonReady:
    """Cannon reload state for a sailing ship.

    ``reload_remaining`` counts down from RELOAD_SECS to 0 in the
    server's physics tick. ``FireCannonAction`` is rejected while > 0.
    """
    reload_remaining: float = 0.0
    RELOAD_SECS: float = 2.5
=======
    max_forward: float = 8.0
    max_reverse: float = -2.5
    accel: float = 5.0
>>>>>>> e9eab24 (nuts lobby)


@dataclass
class IsNPC:
    """Tag component — marks an entity as CPU-controlled."""
    difficulty: str = "medium"  # easy, medium, hard
    npc_id: str = "default"     # key into data/npcs.json
    personality: str = "balanced"
    traits: list = field(default_factory=list)
    dialogue: dict = field(default_factory=dict)
    portrait_key: str = ""
