"""Tile-based renderer using pygame-ce.

Fully decoupled from game logic — reads the World and GameMap to decide
what to draw, but never modifies them. Renders in layers:

  1. Terrain (floors, walls) — from GameMap tiles
  2. Entities (items, actors) — from ECS query, sorted by render_order
  3. Effects (future: particles, damage numbers)
  4. UI (future: health bars, messages)

Starts with colored rectangles. When sprite assets exist, swap them in
by setting sprite_key on Renderable components — renderer checks for
sprites first, falls back to rectangles.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import pygame

if TYPE_CHECKING:
    from engine.ecs import World
    from engine.game_map import GameMap


# ---------------------------------------------------------------------------
# Color palette — placeholder, easily themed later
# ---------------------------------------------------------------------------

COLORS = {
    "bg": (10, 10, 15),
    "wall_visible": (60, 60, 80),
    "wall_explored": (30, 30, 45),
    "floor_visible": (40, 40, 55),
    "floor_explored": (20, 20, 30),
    "fov_tint": (0, 0, 0),  # unused for now
}


# ---------------------------------------------------------------------------
# Renderer
# ---------------------------------------------------------------------------

class Renderer:
    """Renders the game world to a pygame surface."""

    def __init__(
        self,
        tile_size: int = 16,
        viewport_width: int = 60,
        viewport_height: int = 40,
    ) -> None:
        self.tile_size = tile_size
        self.viewport_w = viewport_width  # in tiles
        self.viewport_h = viewport_height  # in tiles
        self.pixel_w = viewport_width * tile_size
        self.pixel_h = viewport_height * tile_size

        # Camera position (top-left tile of viewport)
        self.camera_x = 0
        self.camera_y = 0

        # Sprite cache — loaded on demand
        self._sprites: dict[str, pygame.Surface] = {}

    def init_display(self) -> pygame.Surface:
        """Create the pygame window. Call once at startup."""
        screen = pygame.display.set_mode((self.pixel_w, self.pixel_h))
        pygame.display.set_caption("Battleships Roguelike")
        return screen

    def center_camera(self, x: int, y: int, map_w: int, map_h: int) -> None:
        """Center the camera on a tile position, clamped to map bounds."""
        self.camera_x = max(0, min(x - self.viewport_w // 2, map_w - self.viewport_w))
        self.camera_y = max(0, min(y - self.viewport_h // 2, map_h - self.viewport_h))

    def render(self, screen: pygame.Surface, world: World, game_map: GameMap) -> None:
        """Full render pass: terrain → entities."""
        screen.fill(COLORS["bg"])
        self._render_terrain(screen, game_map)
        self._render_entities(screen, world, game_map)
        pygame.display.flip()

    # -------------------------------------------------------------------
    # Terrain layer
    # -------------------------------------------------------------------

    def _render_terrain(self, screen: pygame.Surface, game_map: GameMap) -> None:
        ts = self.tile_size
        for vx in range(self.viewport_w):
            for vy in range(self.viewport_h):
                mx = vx + self.camera_x
                my = vy + self.camera_y
                if not game_map.in_bounds(mx, my):
                    continue

                tile = game_map.tiles[mx, my]
                visible = game_map.visible[mx, my]
                explored = tile["explored"]

                if not visible and not explored:
                    continue  # shroud — don't draw anything

                walkable = tile["walkable"]
                if visible:
                    color = COLORS["floor_visible"] if walkable else COLORS["wall_visible"]
                else:
                    color = COLORS["floor_explored"] if walkable else COLORS["wall_explored"]

                rect = pygame.Rect(vx * ts, vy * ts, ts, ts)
                screen.fill(color, rect)

    # -------------------------------------------------------------------
    # Entity layer
    # -------------------------------------------------------------------

    def _render_entities(self, screen: pygame.Surface, world: World, game_map: GameMap) -> None:
        from entities.components import Position, Renderable

        ts = self.tile_size

        # Collect and sort by render_order
        entities = list(world.query(Position, Renderable))
        entities.sort(key=lambda e: e[2].render_order)

        for eid, pos, renderable in entities:
            # Only draw if visible
            if not game_map.visible[pos.x, pos.y]:
                continue

            sx = (pos.x - self.camera_x) * ts
            sy = (pos.y - self.camera_y) * ts

            # Off-viewport culling
            if sx < 0 or sy < 0 or sx >= self.pixel_w or sy >= self.pixel_h:
                continue

            # Try sprite first, fall back to colored rectangle
            sprite = self._sprites.get(renderable.sprite_key)
            if sprite:
                screen.blit(sprite, (sx, sy))
            else:
                rect = pygame.Rect(sx, sy, ts, ts)
                screen.fill(renderable.color, rect)

    # -------------------------------------------------------------------
    # Asset management
    # -------------------------------------------------------------------

    def load_sprite(self, key: str, path: str) -> None:
        """Load a sprite from disk and cache it."""
        image = pygame.image.load(path).convert_alpha()
        image = pygame.transform.scale(image, (self.tile_size, self.tile_size))
        self._sprites[key] = image

    def load_tileset(self, path: str, tile_w: int, tile_h: int, mapping: dict[str, tuple[int, int]]) -> None:
        """Load a tileset image and slice it into named sprites.

        mapping: {"wall": (0, 0), "floor": (1, 0), "player": (0, 1), ...}
                 values are (column, row) in the tileset grid.
        """
        sheet = pygame.image.load(path).convert_alpha()
        for key, (col, row) in mapping.items():
            rect = pygame.Rect(col * tile_w, row * tile_h, tile_w, tile_h)
            tile_img = sheet.subsurface(rect)
            tile_img = pygame.transform.scale(tile_img, (self.tile_size, self.tile_size))
            self._sprites[key] = tile_img
