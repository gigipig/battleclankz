"""Battleships grid — the core game board.

Each player has two grids:
  - own_grid: where their ships are, tracks incoming hits
  - tracking_grid: what they know about the opponent's board

Tile states (own grid):
  WATER    — empty ocean
  SHIP     — ship segment (intact)
  HIT      — ship segment that's been hit
  MISS     — shot landed here, no ship
  CHEST    — hidden chest (looks like water to opponent)

Tile states (tracking grid):
  UNKNOWN  — haven't shot here
  HIT      — shot hit a ship
  MISS     — shot missed
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path


class TileState(IntEnum):
    """Tile states for grids."""
    WATER = 0
    SHIP = 1
    HIT = 2
    MISS = 3
    CHEST = 4
    UNKNOWN = 5  # tracking grid only
    SHIELDED = 6  # internal: shield absorbed the hit (not stored in grid)
    DAMAGED = 7  # tracking grid only — shield absorbed a hit, can re-shoot to destroy


GRID_SIZE = 10


@dataclass
class Ship:
    """A placed ship on the grid."""
    ship_id: str
    name: str
    length: int
    x: int  # top-left column
    y: int  # top-left row
    horizontal: bool  # True = left-to-right, False = top-to-bottom
    color: tuple[int, int, int] = (180, 180, 180)
    shield: int = 0  # remaining shield hits (0 = no shield)

    @property
    def segments(self) -> list[tuple[int, int]]:
        """Return list of (x, y) coordinates this ship occupies."""
        if self.horizontal:
            return [(self.x + i, self.y) for i in range(self.length)]
        else:
            return [(self.x, self.y + i) for i in range(self.length)]

    def is_sunk(self, grid: BattleGrid) -> bool:
        """Check if every segment of this ship has been hit."""
        return all(grid.own[y][x] == TileState.HIT for x, y in self.segments)


@dataclass
class ShipTemplate:
    """Blueprint for a ship before placement."""
    ship_id: str
    name: str
    length: int
    color: tuple[int, int, int]


def load_ship_templates(path: str | None = None) -> list[ShipTemplate]:
    """Load ship definitions from JSON."""
    if path is None:
        path = str(Path(__file__).parent.parent / "data" / "ships.json")
    with open(path) as f:
        data = json.load(f)
    return [
        ShipTemplate(
            ship_id=s["id"],
            name=s["name"],
            length=s["length"],
            color=tuple(s["color"]),
        )
        for s in data["ships"]
    ]


def starting_roster(templates: list[ShipTemplate]) -> list[ShipTemplate]:
    """The starting MP fleet roster: just the largest ship (Carrier, 5).

    First template in ``data/ships.json`` is the Carrier — the rest of
    the standard fleet is earned by winning encounters in the lobby.
    """
    return [templates[0]] if templates else []


def templates_for(world, entity_id: int) -> list[ShipTemplate]:
    """Return the ship list to seed placement for ``entity_id``.

    If the entity has a ``FleetRoster`` component (MP players), use it.
    Otherwise fall back to the world's global ``ship_templates``
    resource (solo, lobby NPCs without per-entity rosters, etc).
    """
    from entities.components import FleetRoster
    roster = world.get_component(entity_id, FleetRoster)
    if roster is not None and roster.ships:
        return list(roster.ships)
    return world.get_resource("ship_templates") or []


class BattleGrid:
    """One player's battle grid — owns their ships and tracks shots."""

    def __init__(self, size: int = GRID_SIZE) -> None:
        self.size = size
        # Own grid: where this player's ships are
        self.own: list[list[TileState]] = [
            [TileState.WATER] * size for _ in range(size)
        ]
        # Tracking grid: what this player knows about opponent
        self.tracking: list[list[TileState]] = [
            [TileState.UNKNOWN] * size for _ in range(size)
        ]
        # Ships placed on this grid
        self.ships: list[Ship] = []

    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.size and 0 <= y < self.size

    # ------------------------------------------------------------------
    # Ship placement
    # ------------------------------------------------------------------

    def can_place_ship(self, template: ShipTemplate, x: int, y: int, horizontal: bool) -> bool:
        """Check if a ship can be placed at the given position."""
        if horizontal:
            coords = [(x + i, y) for i in range(template.length)]
        else:
            coords = [(x, y + i) for i in range(template.length)]

        for cx, cy in coords:
            if not self.in_bounds(cx, cy):
                return False
            if self.own[cy][cx] != TileState.WATER:
                return False
        return True

    def place_ship(self, template: ShipTemplate, x: int, y: int, horizontal: bool) -> Ship | None:
        """Place a ship on the grid. Returns the Ship if successful, None if invalid."""
        if not self.can_place_ship(template, x, y, horizontal):
            return None

        ship = Ship(
            ship_id=template.ship_id,
            name=template.name,
            length=template.length,
            x=x, y=y,
            horizontal=horizontal,
            color=template.color,
        )
        for sx, sy in ship.segments:
            self.own[sy][sx] = TileState.SHIP
        self.ships.append(ship)
        return ship

    def place_ships_randomly(self, templates: list[ShipTemplate]) -> bool:
        """Place all ships randomly. Returns True if successful."""
        for template in templates:
            placed = False
            for _ in range(200):  # attempts
                x = random.randint(0, self.size - 1)
                y = random.randint(0, self.size - 1)
                horizontal = random.choice([True, False])
                if self.can_place_ship(template, x, y, horizontal):
                    self.place_ship(template, x, y, horizontal)
                    placed = True
                    break
            if not placed:
                return False
        return True

    # ------------------------------------------------------------------
    # Chests
    # ------------------------------------------------------------------

    def spawn_chests(self, count: int | None = None) -> list[tuple[int, int]]:
        """Spawn hidden chests on random empty water tiles. Call after all ships placed.

        When `count` is None, reads `data/chests.json::chests.max_per_board`
        (defaulting to 5) and spawns 3..max so each board has a generous
        sprinkle of loot.
        """
        if count is None:
            try:
                from engine.data_loader import get
                cfg = get("chests").get("chests", {})
                cap = int(cfg.get("max_per_board", 5))
            except Exception:
                cap = 5
            count = random.randint(3, max(3, cap))
        water_tiles = []
        for row in range(self.size):
            for col in range(self.size):
                if self.own[row][col] == TileState.WATER:
                    water_tiles.append((col, row))
        random.shuffle(water_tiles)
        spawned = []
        for x, y in water_tiles[:count]:
            self.own[y][x] = TileState.CHEST
            spawned.append((x, y))
        return spawned

    # ------------------------------------------------------------------
    # Shooting
    # ------------------------------------------------------------------

    def receive_shot(self, x: int, y: int) -> tuple[TileState, Ship | None, bool]:
        """Process an incoming shot at (x, y) on this grid.

        Returns (result_state, ship_if_sunk, chest_found).
        - HIT + Ship + False if the hit sinks the ship
        - HIT + None + False if hit but ship still afloat
        - MISS + None + False if miss on water
        - MISS + None + True if miss on a chest tile
        - UNKNOWN + None + False if already shot here (invalid)
        """
        if not self.in_bounds(x, y):
            return TileState.UNKNOWN, None, False

        tile = self.own[y][x]

        if tile == TileState.HIT or tile == TileState.MISS:
            return TileState.UNKNOWN, None, False  # already shot here

        if tile == TileState.SHIP:
            # Check for shield
            ship_at = self.get_ship_at(x, y)
            if ship_at and ship_at.shield > 0:
                ship_at.shield -= 1
                # Shield absorbs the hit — tile stays SHIP, attacker can retry later
                return TileState.SHIELDED, None, False

            self.own[y][x] = TileState.HIT
            # Check if the ship at this position is sunk
            for ship in self.ships:
                if (x, y) in ship.segments and ship.is_sunk(self):
                    return TileState.HIT, ship, False
            return TileState.HIT, None, False

        chest_found = (tile == TileState.CHEST)
        self.own[y][x] = TileState.MISS
        return TileState.MISS, None, chest_found

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def all_ships_sunk(self) -> bool:
        """Check if all ships on this grid have been sunk."""
        return all(ship.is_sunk(self) for ship in self.ships)

    def ships_remaining(self) -> int:
        """Count ships still afloat."""
        return sum(1 for ship in self.ships if not ship.is_sunk(self))

    def get_ship_at(self, x: int, y: int) -> Ship | None:
        """Return the ship occupying this tile, if any."""
        for ship in self.ships:
            if (x, y) in ship.segments:
                return ship
        return None

    # ------------------------------------------------------------------
    # Ship movement (powerup)
    # ------------------------------------------------------------------

    def can_move_ship(self, ship: Ship, distance: int) -> bool:
        """Check if a ship can move by `distance` tiles along its orientation.

        Positive = forward (right/down), negative = backward (left/up).
        """
        old_segs = set(ship.segments)
        if ship.horizontal:
            new_x = ship.x + distance
            new_segs = [(new_x + i, ship.y) for i in range(ship.length)]
        else:
            new_y = ship.y + distance
            new_segs = [(ship.x, new_y + i) for i in range(ship.length)]

        for nx, ny in new_segs:
            if not self.in_bounds(nx, ny):
                return False
            # Allow overlap with the ship's own current position
            if (nx, ny) not in old_segs:
                tile = self.own[ny][nx]
                if tile not in (TileState.WATER, TileState.CHEST):
                    return False
        return True

    # ------------------------------------------------------------------
    # Movement/repair side-effect: clearing miss markers
    # ------------------------------------------------------------------
    #
    # Game rule: any movement or repair effect a fleet uses on itself
    # erases every MISS marker on that fleet's own grid (and the matching
    # entries on opposing tracking grids). The cost: opponents lose the
    # search information they had built up. The methods below are the
    # primitive both halves of that rule are built on; ``actions.py``
    # orchestrates the cross-grid mirror.

    def clear_misses(self) -> list[tuple[int, int]]:
        """Reset every MISS tile on this own grid back to WATER.

        Returns the list of cleared (x, y) positions so callers can mirror
        the change on opposing tracking grids and feed the renderer's fade
        animation.
        """
        cleared: list[tuple[int, int]] = []
        for ry in range(self.size):
            for cx in range(self.size):
                if self.own[ry][cx] == TileState.MISS:
                    self.own[ry][cx] = TileState.WATER
                    cleared.append((cx, ry))
        return cleared

    def clear_tracking_at(self, tiles: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """Reset tracking entries at ``tiles`` back to UNKNOWN where they
        currently show MISS. Returns the subset that actually changed —
        the renderer fades only real reverts, not no-ops."""
        cleared: list[tuple[int, int]] = []
        for x, y in tiles:
            if self.in_bounds(x, y) and self.tracking[y][x] == TileState.MISS:
                self.tracking[y][x] = TileState.UNKNOWN
                cleared.append((x, y))
        return cleared

    def move_ship(self, ship: Ship, distance: int) -> bool:
        """Move a ship by `distance` tiles. Returns True if successful."""
        if not self.can_move_ship(ship, distance):
            return False

        old_segs = ship.segments
        # Clear old position
        for sx, sy in old_segs:
            if self.own[sy][sx] == TileState.SHIP:
                self.own[sy][sx] = TileState.WATER

        # Update position
        if ship.horizontal:
            ship.x += distance
        else:
            ship.y += distance

        # Set new position
        for sx, sy in ship.segments:
            self.own[sy][sx] = TileState.SHIP

        return True
