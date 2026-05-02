"""Game map — wraps tcod for dungeon generation, FOV, and pathfinding.

The map owns the tile grid. Entities are NOT stored here — they live in
the ECS World. The map answers spatial questions:
  - Is this tile walkable?
  - Is this tile transparent (for FOV)?
  - What entity is blocking this tile?

Generation algorithms are swappable functions that return a GameMap.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
import numpy as np
import tcod.map
import tcod.path
import tcod.los

if TYPE_CHECKING:
    from engine.ecs import World


# ---------------------------------------------------------------------------
# Tile data
# ---------------------------------------------------------------------------

# Structured dtype for tile properties — extensible via new fields
tile_dt = np.dtype([
    ("walkable", bool),
    ("transparent", bool),
    ("explored", bool),  # has the player ever seen this tile?
])


def new_tile(*, walkable: bool, transparent: bool) -> np.ndarray:
    """Helper to create a single tile value."""
    return np.array((walkable, transparent, False), dtype=tile_dt)


# Tile presets
WALL = new_tile(walkable=False, transparent=False)
FLOOR = new_tile(walkable=True, transparent=True)


# ---------------------------------------------------------------------------
# Rectangular room helper
# ---------------------------------------------------------------------------

@dataclass
class RectRoom:
    """An axis-aligned rectangular room."""
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def center(self) -> tuple[int, int]:
        return (self.x1 + self.x2) // 2, (self.y1 + self.y2) // 2

    @property
    def inner(self) -> tuple[slice, slice]:
        """The interior area (excludes walls)."""
        return slice(self.x1 + 1, self.x2), slice(self.y1 + 1, self.y2)

    def intersects(self, other: RectRoom) -> bool:
        return (
            self.x1 <= other.x2 and self.x2 >= other.x1
            and self.y1 <= other.y2 and self.y2 >= other.y1
        )


# ---------------------------------------------------------------------------
# Game map
# ---------------------------------------------------------------------------

class GameMap:
    """The spatial grid that entities exist on."""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.tiles = np.full((width, height), fill_value=WALL, dtype=tile_dt)
        self.visible = np.full((width, height), fill_value=False)
        self.rooms: list[RectRoom] = []

    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def is_walkable(self, x: int, y: int) -> bool:
        if not self.in_bounds(x, y):
            return False
        return bool(self.tiles[x, y]["walkable"])

    def is_transparent(self, x: int, y: int) -> bool:
        if not self.in_bounds(x, y):
            return False
        return bool(self.tiles[x, y]["transparent"])

    def get_blocking_entity_at(self, x: int, y: int, world: World) -> int | None:
        """Return the ID of a blocking entity at (x, y), or None."""
        from entities.components import Position, BlocksMovement

        for eid, pos, _ in world.query(Position, BlocksMovement):
            if pos.x == x and pos.y == y:
                return eid
        return None

    # -------------------------------------------------------------------
    # FOV
    # -------------------------------------------------------------------

    def compute_fov(self, x: int, y: int, radius: int = 8) -> None:
        """Recompute visible tiles from (x, y) using tcod's FOV."""
        transparency = np.array(self.tiles["transparent"], dtype=np.bool_)
        # tcod expects [y, x] order (row-major) but we store [x, y],
        # so transpose for the FOV call and transpose back
        self.visible = tcod.map.compute_fov(
            transparency.T,
            pov=(y, x),
            radius=radius,
            algorithm=tcod.constants.FOV_SYMMETRIC_SHADOWCAST,
        ).T
        # Mark visible tiles as explored
        self.tiles["explored"] |= self.visible

    # -------------------------------------------------------------------
    # Pathfinding
    # -------------------------------------------------------------------

    def get_path(self, start_x: int, start_y: int, end_x: int, end_y: int) -> list[tuple[int, int]]:
        """A* path between two points. Returns list of (x, y) steps."""
        cost = np.array(self.tiles["walkable"], dtype=np.int8).T
        graph = tcod.path.SimpleGraph(cost=cost, cardinal=2, diagonal=3)
        pathfinder = tcod.path.Pathfinder(graph)
        pathfinder.add_root((start_y, start_x))
        path_yx = pathfinder.path_to((end_y, end_x)).tolist()
        return [(x, y) for y, x in path_yx]


# ---------------------------------------------------------------------------
# Dungeon generation — swappable algorithms
# ---------------------------------------------------------------------------

def generate_dungeon(
    width: int = 80,
    height: int = 45,
    max_rooms: int = 15,
    room_min_size: int = 6,
    room_max_size: int = 12,
    rng: np.random.Generator | None = None,
) -> GameMap:
    """Generate a dungeon using the classic BSP/room-and-corridor approach."""
    if rng is None:
        rng = np.random.default_rng()

    game_map = GameMap(width, height)
    rooms: list[RectRoom] = []

    for _ in range(max_rooms):
        w = rng.integers(room_min_size, room_max_size + 1)
        h = rng.integers(room_min_size, room_max_size + 1)
        x = rng.integers(0, width - w - 1)
        y = rng.integers(0, height - h - 1)

        room = RectRoom(x, y, x + w, y + h)

        if any(room.intersects(other) for other in rooms):
            continue

        # Carve the room
        game_map.tiles[room.inner] = FLOOR

        if rooms:
            # Connect to previous room with an L-shaped corridor
            prev_cx, prev_cy = rooms[-1].center
            new_cx, new_cy = room.center
            if rng.random() < 0.5:
                _carve_h_tunnel(game_map, prev_cx, new_cx, prev_cy)
                _carve_v_tunnel(game_map, prev_cy, new_cy, new_cx)
            else:
                _carve_v_tunnel(game_map, prev_cy, new_cy, prev_cx)
                _carve_h_tunnel(game_map, prev_cx, new_cx, new_cy)

        rooms.append(room)

    game_map.rooms = rooms
    return game_map


def _carve_h_tunnel(game_map: GameMap, x1: int, x2: int, y: int) -> None:
    lo, hi = min(x1, x2), max(x1, x2) + 1
    game_map.tiles[lo:hi, y] = FLOOR


def _carve_v_tunnel(game_map: GameMap, y1: int, y2: int, x: int) -> None:
    lo, hi = min(y1, y2), max(y1, y2) + 1
    game_map.tiles[x, lo:hi] = FLOOR
