"""Battleships renderer — draws grids, ships, shots, and HUD.

Layout (battle phase):
  +-------------------------+
  |     ENEMY WATERS        |
  |  A B C D E F G H I J   |
  |  [tracking grid 10x10] |  <-- your hits/misses on the enemy
  +-------------------------+
  +-------------------------+
  |     YOUR FLEET          |
  |  A B C D E F G H I J   |
  |  [own grid 10x10]      |  <-- your ships + enemy hits/misses on you
  +-------------------------+
  [HUD / messages]

During placement phase, own grid is centered with ship roster beside it.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pygame

from engine.grid import BattleGrid, TileState, GRID_SIZE, Ship

if TYPE_CHECKING:
    from engine.ecs import World
    from engine.items import Inventory, Currency, Item


# ---------------------------------------------------------------------------
# Colors
# ---------------------------------------------------------------------------

COLORS = {
    "bg": (15, 25, 40),
    "water": (30, 60, 90),
    "water_light": (40, 75, 110),
    "ship": (140, 140, 150),
    "hit": (200, 50, 50),
    "miss": (100, 100, 120),
    "sunk": (120, 30, 30),
    "grid_line": (50, 80, 110),
    "label": (150, 180, 210),
    "cursor": (255, 255, 100),
    "text": (220, 220, 230),
    "text_dim": (120, 130, 150),
    "hit_marker": (255, 80, 60),
    "miss_marker": (150, 150, 170),
    "hud_bg": (20, 30, 50),
}

COLUMN_LABELS = "ABCDEFGHIJ"


# Maps item.item_id → icon sprite key. Fallback to first-letter badge if missing.
ITEM_ICON: dict[str, str] = {
    "standard_shot": "weapon_standard",
    "scatter_shot": "weapon_scatter",
    "napalm": "weapon_napalm",
    "depth_charge": "weapon_depth",
    "broadside": "weapon_broadside",
    "torpedo_salvo": "weapon_salvo",
    "sniper": "weapon_sniper",
    "carpet_bomb": "weapon_carpet",
    "sonar_ping": "weapon_sonar",
    "hellfire": "weapon_hellfire",
    "trebuchet": "weapon_trebuchet",
    "catapult_volley": "weapon_catapult",
    "siege_roller": "weapon_siege_roller",
    "war_wolf": "weapon_warwolf",
    "move_ship_fwd": "powerup_move",
    "move_ship_back": "powerup_move",
    "shield_weak": "powerup_shield_weak",
    "shield_medium": "powerup_shield_medium",
    "shield_strong": "powerup_shield_strong",
    "paladin_blessing": "powerup_blessing",
    "villager_repair": "powerup_repair",
    "outpost_scout": "powerup_outpost",
}

NPC_PORTRAITS = [
    "portrait_commander", "portrait_warlord",
    "portrait_techpriest", "portrait_elite",
    "portrait_pirate", "portrait_alien", "portrait_scientist",
    "portrait_teutonic", "portrait_paladin", "portrait_raider", "portrait_frantic",
]


class Effect:
    """Transient on-screen effect: a sprite drawn at a grid cell for N ms."""

    __slots__ = ("sprite_key", "col", "row", "which", "remaining_ms")

    def __init__(self, sprite_key: str, col: int, row: int, which: str, lifetime_ms: int) -> None:
        self.sprite_key = sprite_key
        self.col = col
        self.row = row
        self.which = which  # "top" or "bottom"
        self.remaining_ms = lifetime_ms


# ---------------------------------------------------------------------------
# Renderer
# ---------------------------------------------------------------------------

class BattleRenderer:
    """Renders the battleships game."""

    def __init__(
        self,
        cell_size: int = 40,
        grid_size: int = GRID_SIZE,
        padding: int = 20,
        hud_height: int = 100,
        grid_gap: int = 16,
    ) -> None:
        self.cell = cell_size
        self.grid_n = grid_size
        self.padding = padding
        self.hud_height = hud_height
        self.grid_gap = grid_gap
        self.label_margin = 28  # space for row/column labels
        self.title_height = 26  # space for grid title text
        self.side_panel_w = 280

        # Grid pixel dimensions
        self.grid_px = grid_size * cell_size

        # Window dimensions — stacked vertically
        # [pad] [title+labels+grid] [gap] [title+labels+grid] [pad] [hud]
        grid_block = self.title_height + self.label_margin + self.grid_px
        self.win_w = self.padding + self.label_margin + self.grid_px + self.padding + self.side_panel_w
        self.win_h = self.padding + grid_block + self.grid_gap + grid_block + self.padding + self.hud_height

        # Grid origins: (x, y) of top-left cell (after labels/title)
        grid_x = self.padding + self.label_margin
        self.top_origin = (grid_x, self.padding + self.title_height + self.label_margin)
        self.bottom_origin = (grid_x, self.padding + grid_block + self.grid_gap + self.title_height + self.label_margin)

        # Side panel x position (right of grid)
        self.side_panel_x = self.padding + self.label_margin + self.grid_px + self.padding

        # Fonts (initialized on init_display)
        self.font: pygame.font.Font | None = None
        self.font_small: pygame.font.Font | None = None
        self.font_large: pygame.font.Font | None = None

        # Message log
        self.messages: list[tuple[str, tuple[int, int, int]]] = []
        self.max_messages = 3

        # Sprite cache
        self._sprites: dict[str, pygame.Surface] = {}

        # Active transient effects (explosions, splashes, etc.)
        self._effects: list[Effect] = []

        # Portrait assigned to the current enemy (chosen on first draw)
        self._enemy_portrait: str | None = None
        self._enemy_name: str = ""
        self._enemy_difficulty: str = ""

    def init_display(self) -> pygame.Surface:
        """Create the pygame window."""
        screen = pygame.display.set_mode((self.win_w, self.win_h))
        pygame.display.set_caption("Clankship")
        pygame.font.init()

        # Try custom pixel font, fall back to system monospace
        font_path = "assets/fonts/main.ttf"
        bold_path = "assets/fonts/main_bold.ttf"
        if os.path.exists(font_path):
            self.font = pygame.font.Font(font_path, 14)
            self.font_small = pygame.font.Font(font_path, 12)
            if os.path.exists(bold_path):
                self.font_large = pygame.font.Font(bold_path, 20)
            else:
                self.font_large = pygame.font.Font(font_path, 20)
        else:
            self.font = pygame.font.SysFont("monospace", 14)
            self.font_small = pygame.font.SysFont("monospace", 12)
            self.font_large = pygame.font.SysFont("monospace", 18, bold=True)

        self._load_sprites()
        return screen

    # ------------------------------------------------------------------
    # Sprite loading
    # ------------------------------------------------------------------

    def _make_tiled_bg(self, path: str, size: tuple[int, int]) -> pygame.Surface:
        """Load an image and tile it to fill `size`. Falls back to dark fill."""
        surf = pygame.Surface(size)
        surf.fill(COLORS["bg"])
        if not os.path.exists(path):
            return surf
        try:
            tile = pygame.image.load(path).convert()
        except Exception:
            return surf
        # Darken tile slightly so overlaid UI stays readable
        dark = pygame.Surface(tile.get_size())
        dark.fill((0, 0, 0))
        dark.set_alpha(90)
        tw, th = tile.get_size()
        for ty in range(0, size[1], th):
            for tx in range(0, size[0], tw):
                surf.blit(tile, (tx, ty))
                surf.blit(dark, (tx, ty))
        return surf

    def _make_water_tile(self, base: tuple[int, int, int], ripple: tuple[int, int, int]) -> pygame.Surface:
        """Generate a faint AoE-style water tile: solid base with subtle ripples."""
        surf = pygame.Surface((self.cell, self.cell))
        surf.fill(base)
        # Two diagonal ripple lines, faint
        for i in range(0, self.cell, 6):
            pygame.draw.line(surf, ripple, (0, i), (i, 0), 1)
        # A scatter of brighter specks for glint
        import random as _r
        rng = _r.Random(hash(base) & 0xFFFF)  # deterministic per-shade
        glint = (min(255, base[0] + 40), min(255, base[1] + 40), min(255, base[2] + 40))
        for _ in range(5):
            sx = rng.randint(2, self.cell - 3)
            sy = rng.randint(2, self.cell - 3)
            surf.set_at((sx, sy), glint)
        return surf

    def _load_sprite(self, key: str, path: str, size: tuple[int, int] | None = None) -> None:
        """Load a sprite, scale to size, and cache it."""
        if not os.path.exists(path):
            return
        try:
            img = pygame.image.load(path).convert_alpha()
            if size:
                img = pygame.transform.scale(img, size)
            self._sprites[key] = img
        except Exception:
            pass

    def _load_sprites(self) -> None:
        """Load all game sprites into the cache."""
        cell = (self.cell, self.cell)

        # Tiles — water is procedurally generated (AoE-style faint checkerboard)
        self._sprites["water_dark"] = self._make_water_tile((24, 58, 96), (30, 72, 118))
        self._sprites["water_light"] = self._make_water_tile((34, 72, 112), (44, 88, 132))
        self._load_sprite("hit_marker", "assets/tiles/hit_marker.png", cell)
        self._load_sprite("miss_marker", "assets/tiles/miss_marker.png", cell)
        self._load_sprite("cursor", "assets/tiles/cursor_highlight.png", cell)
        self._load_sprite("fog", "assets/tiles/fog.png", cell)

        # Ship overlays
        self._load_sprite("damage_overlay", "assets/ships/damage_overlay.png", cell)
        self._load_sprite("sunk_overlay", "assets/ships/sunk_overlay.png", cell)
        self._load_sprite("shield_overlay", "assets/ships/shield_overlay.png", cell)

        # Ship segments — load horizontal variants, derive vertical by 90° CW rotation.
        # Guarantees seam alignment between stacked segments; the hand-drawn _v
        # variants were drawn independently and didn't tile cleanly.
        for ship in ("carrier", "battleship", "cruiser", "submarine", "destroyer"):
            for part in ("bow", "mid", "stern"):
                key_h = f"{ship}_{part}_h"
                self._load_sprite(key_h, f"assets/ships/{key_h}.png", cell)
                if key_h in self._sprites:
                    self._sprites[f"{ship}_{part}_v"] = pygame.transform.rotate(
                        self._sprites[key_h], -90
                    )

        # Item icons (for inventory slots)
        for item_name in (
            "weapon_napalm", "weapon_sniper", "weapon_standard",
            "weapon_scatter", "weapon_depth", "weapon_broadside",
            "weapon_salvo", "weapon_carpet", "weapon_sonar", "weapon_hellfire",
            "weapon_trebuchet", "weapon_catapult", "weapon_siege_roller", "weapon_warwolf",
            "powerup_shield_weak", "powerup_shield_medium", "powerup_shield_strong",
            "powerup_move", "powerup_blessing", "powerup_repair", "powerup_outpost",
            "currency_gold", "currency_dice",
            "chest_hidden", "chest_revealed", "medkit", "medkit_large", "ammo_crate",
        ):
            self._load_sprite(item_name, f"assets/items/{item_name}.png", (24, 24))
        # Also keep larger variants for cards / shop
        for item_name in (
            "weapon_napalm", "weapon_sniper", "weapon_standard",
            "weapon_scatter", "weapon_depth", "weapon_broadside",
            "weapon_salvo", "weapon_carpet", "weapon_sonar", "weapon_hellfire",
            "weapon_trebuchet", "weapon_catapult", "weapon_siege_roller", "weapon_warwolf",
            "powerup_shield_weak", "powerup_shield_medium", "powerup_shield_strong",
            "powerup_move", "powerup_blessing", "powerup_repair", "powerup_outpost",
        ):
            self._load_sprite(f"{item_name}_lg", f"assets/items/{item_name}.png", (64, 64))

        # Slot frames and portraits
        for rarity in ("common", "uncommon", "rare", "epic", "legendary"):
            self._load_sprite(f"slot_{rarity}", f"assets/items/slot_frame_{rarity}.png", (28, 28))
            self._load_sprite(f"slot_{rarity}_sm", f"assets/items/slot_frame_{rarity}.png", (24, 24))
        self._load_sprite("slot_empty", "assets/items/slot_empty.png", (28, 28))
        self._load_sprite("slot_empty_sm", "assets/items/slot_empty.png", (24, 24))
        for npc in ("pirate", "scientist", "alien", "default",
                    "commander", "warlord", "techpriest", "elite",
                    "teutonic", "paladin", "raider", "frantic"):
            self._load_sprite(f"portrait_{npc}", f"assets/portraits/npc_{npc}.png", (72, 72))

        # UI backgrounds — tiled (menu) + placeholder patterns skipped
        win = (self.win_w, self.win_h)
        self._sprites["menu_bg"] = self._make_tiled_bg("assets/ui/menu_bg.png", win)
        # shop_bg / reward_bg in the pack are placeholder dashed frames that
        # leave visible corner artifacts when stretched — fall back to the
        # tiled menu bg so every screen has the same nautical netting look.
        self._sprites["shop_bg"] = self._sprites["menu_bg"]
        self._sprites["reward_bg"] = self._sprites["menu_bg"]

        # HUD bar, turn indicators, inventory panel, tooltip
        self._load_sprite("hud_bg", "assets/ui/hud_bg.png", (self.win_w, self.hud_height))
        self._load_sprite("turn_yours", "assets/ui/turn_yours.png", (180, 32))
        self._load_sprite("turn_enemy", "assets/ui/turn_enemy.png", (180, 32))
        self._load_sprite("inventory_bg", "assets/ui/inventory_bg.png", (200, 140))
        self._load_sprite("tooltip_bg", "assets/ui/tooltip_bg.png")

        # Card frame for shop (a plain white-bordered frame).
        # reward_card.png is a fully-illustrated card (not a frame) — we skip it
        # and let the reward layout fall back to a clean dark fill.
        self._load_sprite("shop_card", "assets/ui/shop_card.png", (140, 130))

        # Buttons (loaded at a reasonable size; rescaled per-use if needed)
        self._load_sprite("button_normal", "assets/ui/button_normal.png", (160, 36))
        self._load_sprite("button_hover", "assets/ui/button_hover.png", (160, 36))
        self._load_sprite("button_pressed", "assets/ui/button_pressed.png", (160, 36))

        # Splash / banners
        self._load_sprite("splash_logo", "assets/ui/splash_logo.png")
        self._load_sprite("victory_banner", "assets/ui/victory_banner.png")
        self._load_sprite("defeat_banner", "assets/ui/defeat_banner.png")

        # VFX — loaded at cell size for on-grid use (explosion/splash/etc.),
        # fade_overlay full window
        self._load_sprite("explosion", "assets/vfx/explosion.png", cell)
        self._load_sprite("splash", "assets/vfx/splash.png", cell)
        self._load_sprite("napalm_fire", "assets/vfx/napalm_fire.png", cell)
        self._load_sprite("ship_sinking", "assets/vfx/ship_sinking.png", cell)
        self._load_sprite("chest_open", "assets/vfx/chest_open.png", cell)
        self._load_sprite("fade_overlay", "assets/vfx/fade_overlay.png", win)

    def add_message(self, text: str, color: tuple[int, int, int] = (220, 220, 230)) -> None:
        """Add a message to the log."""
        self.messages.append((text, color))
        if len(self.messages) > self.max_messages:
            self.messages.pop(0)

    # ------------------------------------------------------------------
    # Transient effects (VFX)
    # ------------------------------------------------------------------

    def spawn_effect(self, sprite_key: str, col: int, row: int, which: str, lifetime_ms: int = 450) -> None:
        """Queue a transient sprite overlay at a grid cell."""
        if sprite_key not in self._sprites:
            return
        self._effects.append(Effect(sprite_key, col, row, which, lifetime_ms))

    def new_enemy_portrait(self, portrait_key: str | None = None) -> None:
        """Set (or randomise) the portrait for the current enemy.

        When `portrait_key` is given and loaded, use it. Otherwise pick a
        random portrait from the pre-loaded NPC portrait pool.
        """
        import random as _r
        if portrait_key and portrait_key in self._sprites:
            self._enemy_portrait = portrait_key
            return
        candidates = [k for k in NPC_PORTRAITS if k in self._sprites]
        self._enemy_portrait = _r.choice(candidates) if candidates else None

    def set_enemy_label(self, name: str, difficulty: str = "") -> None:
        """Store the NPC's display name/difficulty for the side panel."""
        self._enemy_name = name
        self._enemy_difficulty = difficulty

    def _icon_for(self, item) -> pygame.Surface | None:
        """Return the sprite for an item, or None to fall back to a letter badge."""
        if item is None:
            return None
        key = ITEM_ICON.get(item.item_id)
        return self._sprites.get(key) if key else None

    def _icon_lg_for(self, item) -> pygame.Surface | None:
        if item is None:
            return None
        key = ITEM_ICON.get(item.item_id)
        return self._sprites.get(f"{key}_lg") if key else None

    def _wrap_text(self, text: str, font: pygame.font.Font, max_width: int) -> list[str]:
        """Word-wrap `text` so each rendered line fits within max_width pixels."""
        words = text.split()
        lines: list[str] = []
        current = ""
        for w in words:
            trial = (current + " " + w).strip()
            if font.size(trial)[0] <= max_width:
                current = trial
            else:
                if current:
                    lines.append(current)
                current = w
        if current:
            lines.append(current)
        return lines

    def _draw_item_card(
        self,
        screen: pygame.Surface,
        rect: pygame.Rect,
        item,
        rarity_color: tuple,
        hovered: bool,
        card_sprite_key: str,
        footer_text: str,
        footer_color: tuple,
    ) -> None:
        """Shared card layout: icon-on-top, name/rarity/desc stacked below."""
        # Background
        if card_sprite_key in self._sprites:
            bg = pygame.transform.smoothscale(self._sprites[card_sprite_key], (rect.w, rect.h))
            screen.blit(bg, rect.topleft)
        else:
            fill = (45, 50, 65) if hovered else (25, 30, 45)
            screen.fill(fill, rect)

        # Rarity bar + border
        screen.fill(rarity_color, pygame.Rect(rect.x, rect.y, rect.w, 4))
        border_color = COLORS["cursor"] if hovered else COLORS["grid_line"]
        pygame.draw.rect(screen, border_color, rect, 2)

        # Icon centered at top
        icon_lg = self._icon_lg_for(item)
        icon_sz = 72
        icon_y = rect.y + 12
        if icon_lg is not None:
            scaled = pygame.transform.smoothscale(icon_lg, (icon_sz, icon_sz))
            screen.blit(scaled, (rect.x + rect.w // 2 - icon_sz // 2, icon_y))

        # Text block below icon — shrink name font if it still overflows the card
        y = icon_y + icon_sz + 8
        max_name_w = rect.w - 16
        name_font = self.font
        name_surf = name_font.render(item.name, True, rarity_color)
        if name_surf.get_width() > max_name_w:
            name_font = self.font_small
            name_surf = name_font.render(item.name, True, rarity_color)
        # Final fallback: draw into a smaller rect by scaling
        if name_surf.get_width() > max_name_w:
            ratio = max_name_w / name_surf.get_width()
            name_surf = pygame.transform.smoothscale(
                name_surf,
                (max_name_w, max(1, int(name_surf.get_height() * ratio))),
            )
        screen.blit(name_surf, (rect.x + rect.w // 2 - name_surf.get_width() // 2, y))
        y += name_surf.get_height() + 2

        rar_surf = self.font_small.render(item.rarity.value.upper(), True, rarity_color)
        screen.blit(rar_surf, (rect.x + rect.w // 2 - rar_surf.get_width() // 2, y))
        y += rar_surf.get_height() + 4

        # Description — wrap within card minus padding
        for line in self._wrap_text(item.description, self.font_small, rect.w - 16):
            line_surf = self.font_small.render(line, True, COLORS["text_dim"])
            screen.blit(line_surf, (rect.x + rect.w // 2 - line_surf.get_width() // 2, y))
            y += line_surf.get_height() + 1

        # Footer text (e.g., price or key hint) at bottom
        if footer_text:
            foot_surf = self.font.render(footer_text, True, footer_color)
            screen.blit(
                foot_surf,
                (rect.x + rect.w // 2 - foot_surf.get_width() // 2, rect.bottom - foot_surf.get_height() - 6),
            )

    # ------------------------------------------------------------------
    # Coordinate conversion
    # ------------------------------------------------------------------

    def screen_to_grid(self, sx: int, sy: int, which: str = "top") -> tuple[int, int] | None:
        """Convert screen pixel to grid (col, row). Returns None if outside."""
        origin = self.top_origin if which == "top" else self.bottom_origin
        gx = (sx - origin[0]) // self.cell
        gy = (sy - origin[1]) // self.cell
        if 0 <= gx < self.grid_n and 0 <= gy < self.grid_n:
            return gx, gy
        return None

    def which_grid(self, sx: int, sy: int) -> str | None:
        """Determine which grid a screen position falls on."""
        if self.screen_to_grid(sx, sy, "top") is not None:
            return "top"
        if self.screen_to_grid(sx, sy, "bottom") is not None:
            return "bottom"
        return None

    # ------------------------------------------------------------------
    # Placement phase
    # ------------------------------------------------------------------

    def render_placement(
        self,
        screen: pygame.Surface,
        grid: BattleGrid,
        templates: list,
        current_ship_idx: int | None,
        cursor_pos: tuple[int, int] | None,
        horizontal: bool,
        ships_placed: list[str],
    ) -> None:
        """Render the placement phase — own grid with ship roster on side."""
        self._draw_background(screen, "menu_bg")

        # Draw the grid in the bottom position (where own fleet lives in battle)
        self._draw_own_grid(screen, self.bottom_origin, grid)
        self._draw_labels(screen, self.bottom_origin, "YOUR FLEET")

        # Ship preview at cursor
        if current_ship_idx is not None and cursor_pos is not None:
            template = templates[current_ship_idx]
            self._draw_ship_preview(screen, self.bottom_origin, cursor_pos, template, horizontal, grid)

        # Ship roster on side panel
        self._draw_ship_roster(screen, templates, current_ship_idx, ships_placed)

        # Title (splash logo if present, else text)
        if "splash_logo" in self._sprites:
            logo = self._sprites["splash_logo"]
            # Scale logo to fit the side panel width if huge
            lw = min(logo.get_width(), 200)
            lh = int(logo.get_height() * (lw / logo.get_width()))
            logo_scaled = pygame.transform.smoothscale(logo, (lw, lh))
            screen.blit(logo_scaled, (self.side_panel_x, self.padding - 4))
        title = self.font_large.render("PLACE YOUR SHIPS", True, COLORS["label"])
        screen.blit(title, (self.padding, self.padding))

        # Instructions
        self._draw_placement_instructions(screen)

        # HUD
        self._draw_hud(screen)

        pygame.display.flip()

    # ------------------------------------------------------------------
    # Battle phase
    # ------------------------------------------------------------------

    def render_battle(
        self,
        screen: pygame.Surface,
        player_grid: BattleGrid,
        cursor_pos: tuple[int, int] | None,
        is_player_turn: bool,
        own_ships_remaining: int,
        enemy_ships_remaining: int,
        inventory: Inventory | None = None,
        currency: Currency | None = None,
        selected_item: Item | None = None,
        mouse_pos: tuple[int, int] = (0, 0),
        awaiting_target: bool = False,
    ) -> None:
        """Render the battle phase.

        player_grid is the PLAYER's BattleGrid — we read:
          - player_grid.tracking for the top panel (our shots on enemy)
          - player_grid.own for the bottom panel (our ships + enemy shots on us)
        """
        self._draw_background(screen)

        # Top grid: tracking (our hits/misses on enemy)
        self._draw_tracking_grid(screen, self.top_origin, player_grid)
        self._draw_labels(screen, self.top_origin, "ENEMY WATERS")

        # Bottom grid: own fleet (our ships + incoming hits)
        self._draw_own_grid(screen, self.bottom_origin, player_grid)
        self._draw_labels(screen, self.bottom_origin, "YOUR FLEET")

        # Transient VFX on both grids
        self._draw_and_tick_effects(screen)

        # Cursor on top (tracking) grid
        if cursor_pos is not None and is_player_turn:
            gx, gy = cursor_pos
            ox, oy = self.top_origin
            rect = pygame.Rect(ox + gx * self.cell, oy + gy * self.cell, self.cell, self.cell)
            if "cursor" in self._sprites:
                screen.blit(self._sprites["cursor"], rect.topleft)
            else:
                cursor_surf = pygame.Surface((self.cell, self.cell), pygame.SRCALPHA)
                cursor_surf.fill((255, 255, 100, 80))
                screen.blit(cursor_surf, rect.topleft)
                pygame.draw.rect(screen, COLORS["cursor"], rect, 2)

        # Side panel info
        self._draw_battle_side_panel(
            screen, is_player_turn, own_ships_remaining, enemy_ships_remaining,
            inventory, currency, selected_item, awaiting_target,
        )

        # HUD
        self._draw_hud(screen)

        # Inventory tooltip on hover
        if inventory is not None:
            hovered_item = self.inventory_item_at(mouse_pos[0], mouse_pos[1], inventory)
            if hovered_item is not None:
                self.draw_tooltip(screen, hovered_item, mouse_pos[0], mouse_pos[1])

        pygame.display.flip()

    def inventory_item_at(self, mx: int, my: int, inventory) -> object | None:
        """Check if mouse is over an inventory slot, return the item or None."""
        if not hasattr(self, '_inv_slot_rects'):
            return None
        for i, rect in enumerate(self._inv_slot_rects):
            if rect.collidepoint(mx, my):
                if i < len(inventory.slots):
                    return inventory.slots[i]
        return None

    # ------------------------------------------------------------------
    # Game over
    # ------------------------------------------------------------------

    def render_game_over(
        self,
        screen: pygame.Surface,
        won: bool,
        stats: dict | None = None,
        gold_earned: int = 0,
    ) -> None:
        self._draw_background(screen, "menu_bg")
        banner_key = "victory_banner" if won else "defeat_banner"
        banner_h = 0
        if banner_key in self._sprites:
            banner = self._sprites[banner_key]
            # Scale to at most 70% of window width
            max_w = int(self.win_w * 0.7)
            if banner.get_width() > max_w:
                ratio = max_w / banner.get_width()
                banner = pygame.transform.smoothscale(
                    banner,
                    (max_w, int(banner.get_height() * ratio)),
                )
            bx = self.win_w // 2 - banner.get_width() // 2
            by = self.win_h // 2 - banner.get_height() // 2 - 120
            screen.blit(banner, (bx, by))
            banner_h = banner.get_height()
        else:
            text = "VICTORY!" if won else "DEFEAT!"
            color = (50, 200, 100) if won else (200, 50, 50)
            surf = self.font_large.render(text, True, color)
            screen.blit(surf, (self.win_w // 2 - surf.get_width() // 2, self.win_h // 2 - 120))

        # --- Stats panel ---
        if stats is not None:
            shots = int(stats.get("shots", 0))
            hits = int(stats.get("hits", 0))
            sunk = int(stats.get("sunk", 0))
            acc = (hits / shots * 100.0) if shots else 0.0
            lines = [
                ("Shots fired", str(shots)),
                ("Hits", str(hits)),
                ("Accuracy", f"{acc:.1f}%"),
                ("Ships sunk", str(sunk)),
            ]
            if won and gold_earned:
                lines.append(("Gold earned", f"+{gold_earned}"))

            panel_w = 340
            row_h = 28
            panel_h = len(lines) * row_h + 32
            panel_x = self.win_w // 2 - panel_w // 2
            panel_y = self.win_h // 2 - panel_h // 2 + 10

            bg = pygame.Surface((panel_w, panel_h), pygame.SRCALPHA)
            bg.fill((15, 25, 40, 200))
            screen.blit(bg, (panel_x, panel_y))
            pygame.draw.rect(
                screen,
                (50, 200, 100) if won else (200, 90, 90),
                pygame.Rect(panel_x, panel_y, panel_w, panel_h),
                2,
            )
            header = self.font.render("BATTLE STATS", True, COLORS["cursor"])
            screen.blit(header, (panel_x + panel_w // 2 - header.get_width() // 2, panel_y + 8))
            for i, (label, value) in enumerate(lines):
                ly = panel_y + 32 + i * row_h
                lbl = self.font_small.render(label, True, COLORS["label"])
                val = self.font.render(value, True, COLORS["text"])
                screen.blit(lbl, (panel_x + 20, ly + 4))
                screen.blit(val, (panel_x + panel_w - 20 - val.get_width(), ly))

        sub = self.font.render(
            "Press SPACE to continue" if won else "Press SPACE to try again or ESC to quit",
            True, COLORS["text_dim"],
        )
        screen.blit(sub, (self.win_w // 2 - sub.get_width() // 2, self.win_h - 70))
        pygame.display.flip()

    # ------------------------------------------------------------------
    # Rewards screen
    # ------------------------------------------------------------------

    def render_rewards(
        self,
        screen: pygame.Surface,
        choices: list,
        hover_index: int | None,
        gold_earned: int,
    ) -> None:
        """Render end-of-battle reward selection — pick 1 of 3."""
        from engine.items import RARITY_COLORS, get_shop_price

        self._draw_background(screen, "reward_bg")

        # Title
        title = self.font_large.render("BATTLE REWARDS", True, (255, 215, 0))
        screen.blit(title, (self.win_w // 2 - title.get_width() // 2, 30))

        gold_text = self.font.render(f"+{gold_earned} gold earned from battle!", True, (255, 215, 0))
        screen.blit(gold_text, (self.win_w // 2 - gold_text.get_width() // 2, 60))

        sub = self.font.render("Choose one free reward (1-3):", True, COLORS["text"])
        screen.blit(sub, (self.win_w // 2 - sub.get_width() // 2, 90))

        # Draw choices — icon-on-top card layout
        card_w = 200
        card_h = 240
        gap = 20
        total_w = len(choices) * card_w + (len(choices) - 1) * gap
        start_x = max(self.padding, self.win_w // 2 - total_w // 2)
        cards_y = 130

        self._reward_card_rects = []
        for i, item in enumerate(choices):
            x = start_x + i * (card_w + gap)
            rect = pygame.Rect(x, cards_y, card_w, card_h)
            self._reward_card_rects.append(rect)

            rarity_color = RARITY_COLORS.get(item.rarity.value, (100, 100, 100))
            footer_color = COLORS["cursor"] if hover_index == i else COLORS["text_dim"]
            self._draw_item_card(
                screen, rect, item, rarity_color,
                hovered=(hover_index == i),
                card_sprite_key="reward_card",
                footer_text=f"Press {i + 1}",
                footer_color=footer_color,
            )

        self._draw_hud(screen)
        pygame.display.flip()

    def reward_card_at(self, sx: int, sy: int, num_cards: int) -> int | None:
        """Check if screen pos hits a reward card. Returns index or None."""
        if not hasattr(self, '_reward_card_rects'):
            return None
        for i, rect in enumerate(self._reward_card_rects):
            if i < num_cards and rect.collidepoint(sx, sy):
                return i
        return None

    # ------------------------------------------------------------------
    # Shop screen
    # ------------------------------------------------------------------

    def render_shop(
        self,
        screen: pygame.Surface,
        shop_items: list,
        currency,
        inventory,
        hover_index: int | None,
        mouse_pos: tuple[int, int] = (0, 0),
    ) -> None:
        """Render the between-round shop."""
        from engine.items import RARITY_COLORS, get_shop_price

        self._draw_background(screen, "shop_bg")

        title = self.font_large.render("SHOP", True, (255, 215, 0))
        screen.blit(title, (self.win_w // 2 - title.get_width() // 2, 20))

        # Gold display
        gold_surf = self.font.render(f"Gold: {currency.gold}   Dice: {currency.liars_dice}", True, (255, 215, 0))
        screen.blit(gold_surf, (self.win_w // 2 - gold_surf.get_width() // 2, 50))

        inv_text = f"Inventory: {8 - inventory.empty_count}/8 slots used"
        screen.blit(self.font_small.render(inv_text, True, COLORS["text_dim"]),
                     (self.win_w // 2 - 80, 72))

        # Items — icon-on-top card layout (up to 4 cards across)
        n = max(1, len(shop_items))
        gap = 16
        avail = self.win_w - 2 * self.padding - (n - 1) * gap
        card_w = min(180, max(150, avail // max(n, 1)))
        card_h = 240
        total_w = n * card_w + (n - 1) * gap
        start_x = max(self.padding, self.win_w // 2 - total_w // 2)
        cards_y = 100

        self._shop_card_rects = []
        for i, item in enumerate(shop_items):
            x = start_x + i * (card_w + gap)
            rect = pygame.Rect(x, cards_y, card_w, card_h)
            self._shop_card_rects.append(rect)

            rarity_color = RARITY_COLORS.get(item.rarity.value, (100, 100, 100))
            price = get_shop_price(item)
            can_afford = currency.gold >= price and inventory.has_empty_slot()
            price_color = (255, 215, 0) if can_afford else (200, 50, 50)

            self._draw_item_card(
                screen, rect, item, rarity_color,
                hovered=(hover_index == i),
                card_sprite_key="shop_card",
                footer_text=f"{price}g   [{i + 1}]",
                footer_color=price_color,
            )

        # Instructions
        inst_y = cards_y + card_h + 16
        inst = "1-4 Buy   D Reroll   Right-click slot Sell   SPACE Continue"
        inst_surf = self.font_small.render(inst, True, COLORS["text_dim"])
        screen.blit(inst_surf, (self.win_w // 2 - inst_surf.get_width() // 2, inst_y))

        # Inventory display
        self._draw_shop_inventory(screen, inventory, inst_y + 30)

        self._draw_hud(screen)

        # Tooltip on shop inventory hover
        if hasattr(self, '_shop_inv_rects'):
            for i, rect in enumerate(self._shop_inv_rects):
                if rect.collidepoint(mouse_pos) and i < len(inventory.slots) and inventory.slots[i] is not None:
                    self.draw_tooltip(screen, inventory.slots[i], mouse_pos[0], mouse_pos[1])
                    break

        pygame.display.flip()

    def _draw_shop_inventory(self, screen: pygame.Surface, inventory, y: int) -> None:
        from engine.items import RARITY_COLORS
        ox = self.win_w // 2 - 110
        screen.blit(self.font_small.render("Your inventory:", True, COLORS["label"]), (ox, y))
        y += 16
        slot_size = 28
        gap = 3
        self._shop_inv_rects = []
        for i, slot in enumerate(inventory.slots):
            rx = ox + i * (slot_size + gap)
            rect = pygame.Rect(rx, y, slot_size, slot_size)
            self._shop_inv_rects.append(rect)
            if slot is not None:
                frame_key = f"slot_{slot.rarity.value}"
                if frame_key in self._sprites:
                    screen.blit(self._sprites[frame_key], rect.topleft)
                else:
                    rc = RARITY_COLORS.get(slot.rarity.value, (100, 100, 100))
                    screen.fill(rc, rect)
                icon = self._icon_for(slot)
                if icon is not None:
                    screen.blit(icon, (rx + 2, y + 2))
                else:
                    letter = self.font_small.render(slot.name[0], True, (0, 0, 0))
                    screen.blit(letter, (rx + slot_size // 2 - letter.get_width() // 2,
                                         y + slot_size // 2 - letter.get_height() // 2))
            else:
                if "slot_empty" in self._sprites:
                    screen.blit(self._sprites["slot_empty"], rect.topleft)
                else:
                    screen.fill((30, 35, 50), rect)
            pygame.draw.rect(screen, COLORS["grid_line"], rect, 1)

    def shop_card_at(self, sx: int, sy: int, num_cards: int) -> int | None:
        if not hasattr(self, '_shop_card_rects'):
            return None
        for i, rect in enumerate(self._shop_card_rects):
            if i < num_cards and rect.collidepoint(sx, sy):
                return i
        return None

    # ------------------------------------------------------------------
    # Backgrounds / VFX tick
    # ------------------------------------------------------------------

    def _draw_background(self, screen: pygame.Surface, key: str | None = None) -> None:
        """Draw a full-window background sprite if available, else fallback color."""
        if key and key in self._sprites:
            screen.blit(self._sprites[key], (0, 0))
        else:
            screen.fill(COLORS["bg"])

    def _draw_and_tick_effects(self, screen: pygame.Surface) -> None:
        """Draw active transient effects on top of both grids and decay their lifetimes."""
        # Approximate a fixed 16ms frame for decay (clock.tick(60) in main loop).
        dt = 16
        alive: list[Effect] = []
        for eff in self._effects:
            sprite = self._sprites.get(eff.sprite_key)
            if sprite is None:
                continue
            origin = self.top_origin if eff.which == "top" else self.bottom_origin
            rect = pygame.Rect(
                origin[0] + eff.col * self.cell,
                origin[1] + eff.row * self.cell,
                self.cell, self.cell,
            )
            # Fade out in the last 40% of life
            ratio = max(0.0, min(1.0, eff.remaining_ms / 450.0))
            if ratio < 0.4:
                faded = sprite.copy()
                faded.set_alpha(int(255 * (ratio / 0.4)))
                screen.blit(faded, rect.topleft)
            else:
                screen.blit(sprite, rect.topleft)
            eff.remaining_ms -= dt
            if eff.remaining_ms > 0:
                alive.append(eff)
        self._effects = alive

    # ------------------------------------------------------------------
    # Grid drawing internals
    # ------------------------------------------------------------------

    def _blit_or_fill(self, screen: pygame.Surface, key: str, rect: pygame.Rect, fallback_color: tuple) -> None:
        """Blit a cached sprite if available, otherwise fill with color."""
        sprite = self._sprites.get(key)
        if sprite:
            screen.blit(sprite, rect.topleft)
        else:
            screen.fill(fallback_color, rect)

    def _get_ship_sprite_key(self, grid: BattleGrid, col: int, row: int) -> str | None:
        """Determine the correct ship segment sprite key for a cell."""
        ship = grid.get_ship_at(col, row)
        if not ship:
            return None
        orient = "h" if ship.horizontal else "v"
        idx = ship.segments.index((col, row)) if (col, row) in ship.segments else -1
        if idx == 0:
            part = "bow"
        elif idx == len(ship.segments) - 1:
            part = "stern"
        else:
            part = "mid"
        return f"{ship.ship_id}_{part}_{orient}"

    def _draw_own_grid(
        self,
        screen: pygame.Surface,
        origin: tuple[int, int],
        grid: BattleGrid,
    ) -> None:
        """Draw the player's own grid — ships visible, incoming hits/misses shown."""
        ox, oy = origin
        cell = self.cell

        for row in range(self.grid_n):
            for col in range(self.grid_n):
                rect = pygame.Rect(ox + col * cell, oy + row * cell, cell, cell)
                tile = grid.own[row][col]
                water_key = "water_dark" if (row + col) % 2 == 0 else "water_light"
                water_color = COLORS["water"] if (row + col) % 2 == 0 else COLORS["water_light"]

                if tile == TileState.WATER or tile == TileState.CHEST:
                    self._blit_or_fill(screen, water_key, rect, water_color)
                    if tile == TileState.CHEST and "chest_hidden" in self._sprites:
                        # Own grid shows chest to the player (but not to enemy tracking grid)
                        screen.blit(self._sprites["chest_hidden"], rect.topleft)
                elif tile == TileState.SHIP:
                    # Draw water underneath, then ship sprite on top
                    self._blit_or_fill(screen, water_key, rect, water_color)
                    ship_key = self._get_ship_sprite_key(grid, col, row)
                    if ship_key and ship_key in self._sprites:
                        screen.blit(self._sprites[ship_key], rect.topleft)
                    else:
                        ship = grid.get_ship_at(col, row)
                        color = ship.color if ship else COLORS["ship"]
                        screen.fill(color, rect)
                elif tile == TileState.HIT:
                    self._blit_or_fill(screen, water_key, rect, water_color)
                    # Draw damage overlay then hit marker
                    if "damage_overlay" in self._sprites:
                        screen.blit(self._sprites["damage_overlay"], rect.topleft)
                    if "hit_marker" in self._sprites:
                        screen.blit(self._sprites["hit_marker"], rect.topleft)
                    else:
                        self._draw_x(screen, rect, COLORS["hit_marker"])
                elif tile == TileState.MISS:
                    self._blit_or_fill(screen, water_key, rect, water_color)
                    if "miss_marker" in self._sprites:
                        screen.blit(self._sprites["miss_marker"], rect.topleft)
                    else:
                        self._draw_dot(screen, rect, COLORS["miss_marker"])
                else:
                    self._blit_or_fill(screen, water_key, rect, water_color)

                pygame.draw.rect(screen, COLORS["grid_line"], rect, 1)

    def _draw_tracking_grid(
        self,
        screen: pygame.Surface,
        origin: tuple[int, int],
        grid: BattleGrid,
    ) -> None:
        """Draw the tracking grid — what the player knows about the enemy."""
        ox, oy = origin
        cell = self.cell

        for row in range(self.grid_n):
            for col in range(self.grid_n):
                rect = pygame.Rect(ox + col * cell, oy + row * cell, cell, cell)
                tile = grid.tracking[row][col]
                water_key = "water_dark" if (row + col) % 2 == 0 else "water_light"
                water_color = COLORS["water"] if (row + col) % 2 == 0 else COLORS["water_light"]

                # Base water tile
                self._blit_or_fill(screen, water_key, rect, water_color)

                # Overlays for hits/misses
                if tile == TileState.HIT:
                    if "hit_marker" in self._sprites:
                        screen.blit(self._sprites["hit_marker"], rect.topleft)
                    else:
                        self._draw_x(screen, rect, COLORS["hit_marker"])
                elif tile == TileState.MISS:
                    if "miss_marker" in self._sprites:
                        screen.blit(self._sprites["miss_marker"], rect.topleft)
                    else:
                        self._draw_dot(screen, rect, COLORS["miss_marker"])
                elif tile == TileState.UNKNOWN:
                    # Fog of war on unknown tiles
                    if "fog" in self._sprites:
                        screen.blit(self._sprites["fog"], rect.topleft)

                pygame.draw.rect(screen, COLORS["grid_line"], rect, 1)

    def _draw_labels(
        self,
        screen: pygame.Surface,
        origin: tuple[int, int],
        title: str,
    ) -> None:
        """Draw title, column letters, and row numbers around a grid."""
        ox, oy = origin
        cell = self.cell

        # Title above labels
        title_surf = self.font.render(title, True, COLORS["label"])
        screen.blit(title_surf, (ox, oy - self.label_margin - self.title_height + 4))

        for i in range(self.grid_n):
            # Column labels (A-J) above grid
            label = self.font_small.render(COLUMN_LABELS[i], True, COLORS["label"])
            screen.blit(label, (ox + i * cell + cell // 2 - label.get_width() // 2, oy - 14))

            # Row labels (1-10) to the left
            label = self.font_small.render(str(i + 1), True, COLORS["label"])
            screen.blit(label, (ox - self.label_margin + 4, oy + i * cell + cell // 2 - label.get_height() // 2))

    # ------------------------------------------------------------------
    # Placement helpers
    # ------------------------------------------------------------------

    def _draw_ship_roster(
        self,
        screen: pygame.Surface,
        templates: list,
        current_idx: int | None,
        placed: list[str],
    ) -> None:
        """Draw the ship selection roster on the side panel."""
        ox = self.side_panel_x
        oy = self.bottom_origin[1]

        header = self.font.render("SHIPS", True, COLORS["label"])
        screen.blit(header, (ox, oy - 26))

        for i, tmpl in enumerate(templates):
            y = oy + i * 45
            is_placed = tmpl.ship_id in placed
            is_selected = (i == current_idx)

            color = COLORS["text_dim"] if is_placed else COLORS["text"]
            if is_selected:
                color = COLORS["cursor"]
            prefix = "[x] " if is_placed else "[ ] "
            name_surf = self.font.render(f"{prefix}{tmpl.name} ({tmpl.length})", True, color)
            screen.blit(name_surf, (ox, y))

            # Ship preview bar
            for s in range(tmpl.length):
                r = pygame.Rect(ox + s * 18, y + 20, 16, 10)
                bar_color = COLORS["text_dim"] if is_placed else tuple(tmpl.color)
                screen.fill(bar_color, r)
                pygame.draw.rect(screen, COLORS["grid_line"], r, 1)

    def _draw_ship_preview(
        self,
        screen: pygame.Surface,
        origin: tuple[int, int],
        cursor_pos: tuple[int, int],
        template,
        horizontal: bool,
        grid: BattleGrid,
    ) -> None:
        """Draw a ghost preview of ship placement."""
        ox, oy = origin
        cell = self.cell
        gx, gy = cursor_pos
        valid = grid.can_place_ship(template, gx, gy, horizontal)

        for i in range(template.length):
            cx, cy = (gx + i, gy) if horizontal else (gx, gy + i)

            if 0 <= cx < self.grid_n and 0 <= cy < self.grid_n:
                rect = pygame.Rect(ox + cx * cell, oy + cy * cell, cell, cell)
                ghost = pygame.Surface((cell, cell), pygame.SRCALPHA)
                ghost.fill((50, 200, 50, 100) if valid else (200, 50, 50, 100))
                screen.blit(ghost, rect.topleft)
                border_color = (255, 255, 255) if valid else (255, 100, 100)
                pygame.draw.rect(screen, border_color, rect, 2)

    def _draw_placement_instructions(self, screen: pygame.Surface) -> None:
        ox = self.side_panel_x
        y = self.bottom_origin[1] + 260

        instructions = [
            "1-5: Select ship",
            "R / Right-click: Rotate",
            "Left-click grid: Place",
            "All placed -> Battle!",
        ]
        for i, text in enumerate(instructions):
            surf = self.font_small.render(text, True, COLORS["text_dim"])
            screen.blit(surf, (ox, y + i * 16))

    # ------------------------------------------------------------------
    # Battle side panel
    # ------------------------------------------------------------------

    def _draw_battle_side_panel(
        self,
        screen: pygame.Surface,
        is_player_turn: bool,
        own_remaining: int,
        enemy_remaining: int,
        inventory: Inventory | None = None,
        currency: Currency | None = None,
        selected_item: Item | None = None,
        awaiting_target: bool = False,
    ) -> None:
        from engine.items import RARITY_COLORS

        ox = self.side_panel_x
        oy = self.top_origin[1]
        panel_w = self.side_panel_w - 10

        # --- Row 1: Turn indicator (full width of panel) ---
        turn_key = "turn_yours" if is_player_turn else "turn_enemy"
        if turn_key in self._sprites:
            turn_sprite = pygame.transform.smoothscale(self._sprites[turn_key], (panel_w, 40))
            screen.blit(turn_sprite, (ox, oy))
        else:
            turn_text = "YOUR TURN" if is_player_turn else "ENEMY TURN"
            turn_color = COLORS["cursor"] if is_player_turn else COLORS["text_dim"]
            screen.blit(self.font_large.render(turn_text, True, turn_color), (ox, oy))
        y = oy + 48

        # --- Row 2: Portrait + ship counters side-by-side ---
        portrait_right = ox + panel_w
        portrait_size = 72
        if self._enemy_portrait and self._enemy_portrait in self._sprites:
            portrait = self._sprites[self._enemy_portrait]
            screen.blit(portrait, (portrait_right - portrait_size, y))

        text_x = ox
        screen.blit(self.font.render("Enemy ships", True, COLORS["hit_marker"]), (text_x, y))
        screen.blit(self.font_large.render(str(enemy_remaining), True, COLORS["hit_marker"]), (text_x, y + 18))
        screen.blit(self.font.render("Your ships", True, COLORS["text"]), (text_x, y + 44))
        screen.blit(self.font_large.render(str(own_remaining), True, COLORS["text"]), (text_x, y + 62))

        # NPC name + difficulty under the portrait (right-aligned).
        if self._enemy_name:
            name_surf = self.font_small.render(self._enemy_name, True, COLORS["text"])
            nx = portrait_right - name_surf.get_width()
            screen.blit(name_surf, (nx, y + portrait_size))
            if self._enemy_difficulty:
                diff_color = {
                    "easy": (120, 200, 120),
                    "medium": (230, 200, 100),
                    "hard": (230, 110, 110),
                }.get(self._enemy_difficulty, COLORS["text_dim"])
                diff_surf = self.font_small.render(self._enemy_difficulty.upper(), True, diff_color)
                dx = portrait_right - diff_surf.get_width()
                screen.blit(diff_surf, (dx, y + portrait_size + 14))
        y += portrait_size + 28

        # --- Row 3: Currency (gold + dice on one line) ---
        if currency is not None:
            gold_color = (255, 215, 0)
            cx = ox
            if "currency_gold" in self._sprites:
                screen.blit(self._sprites["currency_gold"], (cx, y - 4))
                screen.blit(self.font.render(str(currency.gold), True, gold_color), (cx + 28, y))
            else:
                screen.blit(self.font.render(f"Gold: {currency.gold}", True, gold_color), (cx, y))
            cx += 100
            if "currency_dice" in self._sprites:
                screen.blit(self._sprites["currency_dice"], (cx, y - 4))
                screen.blit(self.font.render(str(currency.liars_dice), True, COLORS["text"]), (cx + 28, y))
            else:
                screen.blit(self.font.render(f"Dice: {currency.liars_dice}", True, COLORS["text"]), (cx, y))
            y += 30

        # --- Row 4: Selected item / active weapon ---
        sel_name = selected_item.name if selected_item else "Standard Shot"
        sel_color = selected_item.color if selected_item else COLORS["text_dim"]
        screen.blit(self.font_small.render("Selected:", True, COLORS["label"]), (ox, y))
        screen.blit(self.font.render(sel_name, True, sel_color), (ox, y + 14))
        if awaiting_target and selected_item is not None:
            hint = "Click your fleet to apply"
            screen.blit(self.font_small.render(hint, True, COLORS["cursor"]), (ox, y + 32))
        y += 52

        # --- Row 5: Inventory grid (4 cols × 2 rows, 36px slots) ---
        self._inv_slot_rects = []
        if inventory is not None:
            slot_size = 36
            slot_gap = 4
            cols = 4
            inv_w = cols * slot_size + (cols - 1) * slot_gap + 8
            inv_h = 2 * slot_size + slot_gap + 28

            if "inventory_bg" in self._sprites:
                inv_bg = pygame.transform.smoothscale(self._sprites["inventory_bg"], (inv_w, inv_h))
                screen.blit(inv_bg, (ox - 4, y - 4))
            screen.blit(self.font_small.render("Inventory  (1-8 select, Q clear, X discard)", True, COLORS["label"]), (ox, y))
            y += 18

            for i, slot in enumerate(inventory.slots):
                row_i = i // cols
                col_i = i % cols
                rx = ox + col_i * (slot_size + slot_gap)
                ry = y + row_i * (slot_size + slot_gap)
                rect = pygame.Rect(rx, ry, slot_size, slot_size)
                self._inv_slot_rects.append(rect)

                is_selected = (selected_item is not None and slot is selected_item)

                if slot is not None:
                    frame_key = f"slot_{slot.rarity.value}"
                    if frame_key in self._sprites:
                        framed = pygame.transform.smoothscale(self._sprites[frame_key], (slot_size, slot_size))
                        screen.blit(framed, rect.topleft)
                    else:
                        rarity_color = RARITY_COLORS.get(slot.rarity.value, (100, 100, 100))
                        screen.fill(rarity_color, rect)
                    icon = self._icon_for(slot)
                    if icon is not None:
                        icon_scaled = pygame.transform.smoothscale(icon, (slot_size - 8, slot_size - 8))
                        screen.blit(icon_scaled, (rx + 4, ry + 4))
                    else:
                        letter = self.font.render(slot.name[0], True, (0, 0, 0))
                        screen.blit(letter, (rx + slot_size // 2 - letter.get_width() // 2,
                                             ry + slot_size // 2 - letter.get_height() // 2))
                    # Uses counter in corner (skip for unlimited)
                    if slot.uses > 0:
                        u = self.font_small.render(str(slot.uses), True, (255, 255, 255))
                        u_bg = pygame.Rect(rx + slot_size - u.get_width() - 4, ry + 2, u.get_width() + 4, u.get_height())
                        screen.fill((0, 0, 0), u_bg)
                        screen.blit(u, u_bg.topleft)
                else:
                    if "slot_empty" in self._sprites:
                        empty = pygame.transform.smoothscale(self._sprites["slot_empty"], (slot_size, slot_size))
                        screen.blit(empty, rect.topleft)
                    else:
                        screen.fill((30, 35, 50), rect)

                border = COLORS["cursor"] if is_selected else COLORS["grid_line"]
                pygame.draw.rect(screen, border, rect, 2 if is_selected else 1)

                # Slot number label
                num_surf = self.font_small.render(str(i + 1), True, COLORS["text"])
                num_bg = pygame.Rect(rx + 1, ry + 1, num_surf.get_width() + 2, num_surf.get_height())
                screen.fill((0, 0, 0), num_bg)
                screen.blit(num_surf, (rx + 2, ry + 1))

    # ------------------------------------------------------------------
    # HUD (message log)
    # ------------------------------------------------------------------

    def _draw_hud(self, screen: pygame.Surface) -> None:
        hud_y = self.win_h - self.hud_height
        hud_rect = pygame.Rect(0, hud_y, self.win_w, self.hud_height)
        if "hud_bg" in self._sprites:
            screen.blit(self._sprites["hud_bg"], (0, hud_y))
        else:
            screen.fill(COLORS["hud_bg"], hud_rect)
        pygame.draw.line(screen, COLORS["grid_line"], (0, hud_y), (self.win_w, hud_y), 1)

        for i, (text, color) in enumerate(self.messages):
            surf = self.font.render(text, True, color)
            screen.blit(surf, (self.padding, hud_y + 8 + i * 22))

    # ------------------------------------------------------------------
    # Drawing primitives
    # ------------------------------------------------------------------

    def _draw_x(self, screen: pygame.Surface, rect: pygame.Rect, color: tuple) -> None:
        m = 7
        pygame.draw.line(screen, color, (rect.x + m, rect.y + m), (rect.right - m, rect.bottom - m), 3)
        pygame.draw.line(screen, color, (rect.right - m, rect.y + m), (rect.x + m, rect.bottom - m), 3)

    def _draw_dot(self, screen: pygame.Surface, rect: pygame.Rect, color: tuple) -> None:
        pygame.draw.circle(screen, color, rect.center, 4)

    # ------------------------------------------------------------------
    # Tooltips
    # ------------------------------------------------------------------

    def draw_tooltip(self, screen: pygame.Surface, item, mx: int, my: int) -> None:
        """Draw a tooltip box for an item near the mouse position."""
        from engine.items import RARITY_COLORS

        if item is None:
            return

        rarity_color = RARITY_COLORS.get(item.rarity.value, (150, 150, 150))
        lines = [
            (item.name, rarity_color),
            (item.rarity.value.upper(), rarity_color),
            (item.description, COLORS["text_dim"]),
        ]
        if item.uses > 0:
            lines.append((f"Uses: {item.uses}", COLORS["text_dim"]))
        elif item.uses == -1:
            lines.append(("Unlimited uses", COLORS["text_dim"]))

        # Measure tooltip size
        line_h = 16
        pad = 8
        max_w = 0
        rendered = []
        for text, color in lines:
            surf = self.font_small.render(text, True, color)
            rendered.append(surf)
            max_w = max(max_w, surf.get_width())

        tip_w = max_w + pad * 2
        tip_h = len(rendered) * line_h + pad * 2

        # Position: above and to the right of cursor, clamped to screen
        tx = mx + 12
        ty = my - tip_h - 4
        if tx + tip_w > self.win_w:
            tx = mx - tip_w - 4
        if ty < 0:
            ty = my + 20

        # Draw background (skinned if asset exists)
        bg_rect = pygame.Rect(tx, ty, tip_w, tip_h)
        if "tooltip_bg" in self._sprites:
            scaled = pygame.transform.smoothscale(self._sprites["tooltip_bg"], (tip_w, tip_h))
            screen.blit(scaled, bg_rect.topleft)
        else:
            pygame.draw.rect(screen, (25, 30, 50), bg_rect)
        pygame.draw.rect(screen, rarity_color, bg_rect, 1)

        # Rarity bar at top
        pygame.draw.rect(screen, rarity_color, pygame.Rect(tx, ty, tip_w, 2))

        # Draw text
        for i, surf in enumerate(rendered):
            screen.blit(surf, (tx + pad, ty + pad + i * line_h))
