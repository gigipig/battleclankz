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
    BattleOver, ChestRevealed, Event, FleetRosterChanged, MissesCleared,
    ShipMoved, ShipPlaced, ShotFired,
)
from engine.grid import ShipTemplate, TileState
from engine.ecs import World

from entities.components import (
    Fleet, FleetRoster, Heading, SeaPosition, ShipPhysics,
)


def replay_event(world: World, event: Event) -> None:
    """Mutate ``world`` to reflect ``event``.

    Doesn't fire any subscribers — caller does that separately
    (typically via ``Engine.emit(event)`` after this returns).
    """
    if isinstance(event, ShotFired):
        _replay_shot(world, event)
    elif isinstance(event, MissesCleared):
        _replay_misses_cleared(world, event)
    elif isinstance(event, ShipPlaced):
        _replay_ship_placed(world, event)
    elif isinstance(event, FleetRosterChanged):
        _replay_fleet_roster_changed(world, event)
    elif isinstance(event, ShipMoved):
        _replay_ship_moved(world, event)
    # ChestRevealed, BattleOver, AllShipsPlaced, PowerupUsed,
    # TurnChanged, PhaseChanged don't mutate grid state — they're
    # informational. Audio + animation hooks listen on the bus.


def _replay_ship_placed(world: World, event: ShipPlaced) -> None:
    """Mirror a server-side ship placement onto the placer's view grid.

    Privacy: the server only broadcasts ShipPlaced to the placer
    (engine/server.py::_visibility_for), so this only runs on the
    placer's client. Idempotent — if the ship is already on the grid
    (e.g., client predicted), the underlying ``grid.place_ship`` returns
    None and we leave the grid alone.
    """
    fleet = world.get_component(event.entity_id, Fleet)
    if fleet is None:
        return
    templates = world.get_resource("ship_templates") or []
    template = next(
        (t for t in templates if t.ship_id == event.ship_id), None,
    )
    if template is None:
        return
    # Skip if a ship with this id is already on the grid (idempotent
    # against re-replays or client-side prediction overlap).
    for ship in fleet.grid.ships:
        if ship.ship_id == event.ship_id:
            return
    fleet.grid.place_ship(template, event.x, event.y, event.horizontal)
    # Mirror PlaceShipAction's ships_placed flip when the fleet
    # reaches the full ship count. Solo's PLACEMENT → PLAYING
    # transition gates on this flag.
    if len(fleet.grid.ships) == len(templates):
        fleet.ships_placed = True


def _replay_shot(world: World, event: ShotFired) -> None:
    """A shot resolved server-side. The server's action wrote two tiles:
    the target's grid.own (HIT/MISS) and the shooter's grid.tracking
    (HIT/MISS/DAMAGED). Mirror both onto the view world.

    Damaged shots: shield absorbed the hit. Tracking shows DAMAGED;
    target's own grid stays SHIP (the ship is intact, just shield drained)."""
    if event.damaged:
        shooter_fleet = world.get_component(event.shooter_id, Fleet)
        if shooter_fleet is not None and _in_bounds(
            shooter_fleet.grid.tracking, event.x, event.y,
        ):
            shooter_fleet.grid.tracking[event.y][event.x] = TileState.DAMAGED
        return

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


def _replay_fleet_roster_changed(
    world: World, event: FleetRosterChanged,
) -> None:
    """Sync the view-side ``FleetRoster`` after a server-side mutation.

    JSON round-trips ``ShipTemplate.color`` from tuple → list, so coerce
    back to tuple here — placement/rendering treat it as an RGB tuple.
    """
    new_ships = [
        ShipTemplate(
            ship_id=d["ship_id"],
            name=d["name"],
            length=d["length"],
            color=tuple(d["color"]),
        )
        for d in event.ships
    ]
    roster = world.get_component(event.entity_id, FleetRoster)
    if roster is None:
        world.add_component(
            event.entity_id, FleetRoster(ships=new_ships),
        )
    else:
        roster.ships = new_ships


def _replay_ship_moved(world: World, event: ShipMoved) -> None:
    """Snap a ship's view-side pose to the server's authoritative state.

    If the entity has the sea-physics components, update them in place;
    otherwise add fresh ones (covers the "first ShipMoved arrives
    before the entity was created locally" race — mostly theoretical
    in LAN, but cheap to handle).
    """
    pos = world.get_component(event.entity_id, SeaPosition)
    if pos is None:
        world.add_component(event.entity_id, SeaPosition(x=event.x, y=event.y))
    else:
        pos.x, pos.y = event.x, event.y

    heading = world.get_component(event.entity_id, Heading)
    if heading is None:
        world.add_component(event.entity_id, Heading(angle=event.angle))
    else:
        heading.angle = event.angle

    phys = world.get_component(event.entity_id, ShipPhysics)
    if phys is None:
        world.add_component(
            event.entity_id,
            ShipPhysics(speed=event.speed, target=event.target),
        )
    else:
        phys.speed = event.speed
        phys.target = event.target


def _in_bounds(arr: list[list], x: int, y: int) -> bool:
    return 0 <= y < len(arr) and 0 <= x < len(arr[y])
