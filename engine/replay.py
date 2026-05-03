"""Replay server-emitted events onto a client's view world.

Server-authoritative model: the server owns the only authoritative
World. Each client maintains a *view world* — a local mirror used by
the renderer to draw grid state. Events arriving from the server tell
the client what changed; this module applies the equivalent grid
mutations to the view world so the renderer sees the new state.

Mutations are best-effort. If a fleet referenced by the event isn't in
the view (e.g., open-ocean partial visibility), the no-op is fine — the
view just doesn't show that ship's state.

Keep this module event-shape-only. Audio + log + animation reactions
live on the bus subscribers (engine/handlers.py once that lands), not
here. This module is purely "make the view reflect the authoritative
state after this event."
"""

from __future__ import annotations

from engine.events import (
    BattleOver, ChestRevealed, Event, MissesCleared, ShipPlaced, ShotFired,
)
from engine.grid import TileState
from engine.ecs import World

from entities.components import Fleet


def replay_event(world: World, event: Event) -> None:
    """Mutate ``world`` to reflect ``event``.

    Doesn't fire any subscribers — caller does that separately
    (typically via ``Engine.emit(event)`` after this returns).
    """
    if isinstance(event, ShotFired):
        _replay_shot(world, event)
    elif isinstance(event, MissesCleared):
        _replay_misses_cleared(world, event)
    # ChestRevealed, BattleOver, ShipPlaced, AllShipsPlaced, PowerupUsed
    # don't directly mutate grid state the renderer reads — they're
    # informational. Audio + animation hooks listen on the bus.


def _replay_shot(world: World, event: ShotFired) -> None:
    """A shot resolved server-side. The server's action wrote two tiles:
    the target's grid.own (HIT/MISS) and the shooter's grid.tracking
    (HIT/MISS). Mirror both onto the view world."""
    tile = TileState.HIT if event.hit else TileState.MISS

    target_fleet = world.get_component(event.target_id, Fleet)
    if target_fleet is not None and _in_bounds(target_fleet.grid.own, event.x, event.y):
        # Don't clobber a ship segment with WATER. The server-side
        # receive_shot already chose HIT/MISS; we just trust it.
        target_fleet.grid.own[event.y][event.x] = tile

    shooter_fleet = world.get_component(event.shooter_id, Fleet)
    if shooter_fleet is not None and _in_bounds(shooter_fleet.grid.tracking, event.x, event.y):
        shooter_fleet.grid.tracking[event.y][event.x] = tile


def _replay_misses_cleared(world: World, event: MissesCleared) -> None:
    """Movement/repair cleared MISS markers. The server emits two events
    per such action:

      * primary: ``entity_id == actor`` — actor's own grid had MISSes
        cleared (those tiles revert to WATER on grid.own).
      * mirror:  ``entity_id == other`` per opposing fleet — that other
        fleet's tracking had MISSes cleared (revert to UNKNOWN on
        grid.tracking).

    The two cases are mutually exclusive at any given tile (an actor's
    grid.own had MISS but their grid.tracking didn't, and vice versa for
    the mirror), so we can safely revert whichever we find. This avoids
    needing a discriminator field on the event itself.
    """
    fleet = world.get_component(event.entity_id, Fleet)
    if fleet is None:
        return
    grid = fleet.grid
    for x, y in event.tiles:
        if not (0 <= y < len(grid.own) and 0 <= x < len(grid.own[y])):
            continue
        if grid.own[y][x] == TileState.MISS:
            grid.own[y][x] = TileState.WATER
        if grid.tracking[y][x] == TileState.MISS:
            grid.tracking[y][x] = TileState.UNKNOWN


def _in_bounds(arr: list[list], x: int, y: int) -> bool:
    return 0 <= y < len(arr) and 0 <= x < len(arr[y])
