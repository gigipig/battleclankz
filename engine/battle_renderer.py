"""Battleships renderer — sci-fi command-deck UI built on engine.layout.

Layout (battle phase):
  +-----------------+ +----------+
  |  ENEMY WATERS   | | TURN N   |
  |   tracking 10x10| | NPC      |
  +-----------------+ | POWERUPS |
  +-----------------+ | INVENTORY|
  |  YOUR FLEET     | | WEAPON   |
  |   own 10x10     | | LOG      |
  +-----------------+ +----------+
  | CMD | HP | SHD | STATUS | [END][PWR][RET][OPT] |
  +-------------------------------------------------+

All positioning comes from `engine.layout.compute_layout(win_w, win_h)`.
The window is RESIZABLE; `on_resize(w, h)` recomputes layout and re-bakes
water tiles at the new cell size.
"""

from __future__ import annotations

import os
import random
from typing import TYPE_CHECKING

import pygame

from engine.grid import BattleGrid, TileState, GRID_SIZE
from engine import layout as layoutmod
from engine import irl_layout
from engine import bestui_layout
from engine import theme as th

if TYPE_CHECKING:
    from engine.items import Inventory, Currency, Item


# ---------------------------------------------------------------------------
# Backward-compat color dict (still consumed by mp_battle.py)
# ---------------------------------------------------------------------------

COLORS = {
    "bg": th.BG_DEEP,
    "water": th.WATER_DARK,
    "water_light": th.WATER_LIGHT,
    "ship": (140, 140, 150),
    "hit": th.ACCENT_PINK,
    "miss": th.ACCENT_CYAN,
    "sunk": (120, 30, 30),
    "grid_line": th.GRID_LINE_DIM,
    "label": th.TEXT_DIM,
    "cursor": th.ACCENT_PINK,
    "text": th.TEXT,
    "text_dim": th.TEXT_DIM,
    "hit_marker": th.ACCENT_PINK,
    "miss_marker": th.ACCENT_CYAN,
    "hud_bg": th.PANEL_BG_DARK,
}

COLUMN_LABELS = "ABCDEFGHIJ"


# Legacy fallback mapping. Items now declare `image` directly in items.json
# (see engine/items.py::Item.image); this map only catches old data files
# during transition.
ITEM_ICON: dict[str, str] = {
    "standard_shot": "weapon_standard",
    "scatter_shot": "weapon_scatter",
    "napalm": "weapon_napalm",
    "depth_charge": "weapon_depth",
    "broadside": "weapon_broadside",
    "torpedo_salvo": "weapon_salvo",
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


def _icon_key_for(item) -> str | None:
    """Resolve an item's sprite key — prefers `item.image` (new schema),
    falls back to the legacy ITEM_ICON map."""
    if item is None:
        return None
    img = getattr(item, "image", "") or ""
    if img:
        return img
    return ITEM_ICON.get(item.item_id)

NPC_PORTRAITS = [
    "portrait_commander", "portrait_warlord",
    "portrait_techpriest", "portrait_elite",
    "portrait_pirate", "portrait_alien", "portrait_scientist",
    "portrait_teutonic", "portrait_paladin", "portrait_raider", "portrait_frantic",
]


class Effect:
    """Transient on-screen sprite drawn at a grid cell for N ms.

    ``delay_ms`` lets callers schedule the effect to appear later — used to
    sync hit/miss VFX with the player's projectile arrival rather than
    triggering at the moment the action resolves on the engine side.
    """

    __slots__ = ("sprite_key", "col", "row", "which",
                 "remaining_ms", "lifetime_ms", "delay_ms")

    def __init__(self, sprite_key: str, col: int, row: int, which: str,
                 lifetime_ms: int, delay_ms: int = 0) -> None:
        self.sprite_key = sprite_key
        self.col = col
        self.row = row
        self.which = which  # "top" or "bottom"
        self.remaining_ms = lifetime_ms
        self.lifetime_ms = lifetime_ms
        self.delay_ms = max(0, int(delay_ms))


class _SmokePuff:
    """A single drifting smoke cloud — grows + fades over its lifetime,
    drifts upward with a small lateral wobble."""

    __slots__ = ("x", "y", "vx", "vy", "remaining_ms", "lifetime_ms",
                 "start_r", "max_r", "shade")

    def __init__(self, x: float, y: float, vx: float, vy: float,
                 lifetime_ms: int, start_r: float, max_r: float,
                 shade: int) -> None:
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.lifetime_ms = lifetime_ms
        self.remaining_ms = lifetime_ms
        self.start_r = start_r
        self.max_r = max_r
        self.shade = shade


class WeaponShot:
    """Player's outgoing shot — a charge phase (cannon rumbles + emits smoke
    at the muzzle) followed by an accelerating projectile that arcs up to the
    clicked enemy tile. Spatial, grounded, communicates *direction* of fire."""

    __slots__ = (
        "sprite_key", "src_x", "src_y", "dst_x", "dst_y",
        "remaining_ms", "lifetime_ms",
        "charge_ms", "charge_remaining_ms", "fired",
        "puffs", "next_puff_ms",
        "show_cannon",
    )
    CHARGE_MS = 220
    LIFETIME_MS = 320
    # Cannon height as a multiple of cell_size. _draw_cannon and
    # start_player_shot both reference this so the muzzle offset is
    # consistent — keep them in sync.
    H_CELLS = 1.8

    def __init__(self, sprite_key: str, src: tuple[int, int], dst: tuple[int, int],
                 show_cannon: bool = True) -> None:
        self.sprite_key = sprite_key
        self.src_x, self.src_y = src
        self.dst_x, self.dst_y = dst
        self.lifetime_ms = self.LIFETIME_MS
        self.remaining_ms = self.LIFETIME_MS
        # Keep the charge timing identical in both modes so the impact-VFX
        # delay configured by handlers (vfx_delay=500ms) lines up with the
        # actual landing moment regardless of show_cannon.
        self.charge_ms = self.CHARGE_MS
        self.charge_remaining_ms = self.CHARGE_MS
        self.fired = False
        self.puffs: list[_SmokePuff] = []
        self.next_puff_ms = 0
        self.show_cannon = show_cannon


class WeaponBadge:
    """NPC's incoming shot indicator — small icon pinned next to the NPC
    portrait, soft fade in/out. Informational, no flying."""

    __slots__ = ("sprite_key", "remaining_ms", "lifetime_ms")
    LIFETIME_MS = 700

    def __init__(self, sprite_key: str) -> None:
        self.sprite_key = sprite_key
        self.lifetime_ms = self.LIFETIME_MS
        self.remaining_ms = self.LIFETIME_MS


# ---------------------------------------------------------------------------
# Renderer
# ---------------------------------------------------------------------------

if bestui_layout.ENABLED:
    DEFAULT_WIN_W = bestui_layout.DEFAULT_WIN_W
    DEFAULT_WIN_H = bestui_layout.DEFAULT_WIN_H
elif irl_layout.ENABLED:
    DEFAULT_WIN_W = irl_layout.DEFAULT_WIN_W
    DEFAULT_WIN_H = irl_layout.DEFAULT_WIN_H
else:
    DEFAULT_WIN_W = 1280
    DEFAULT_WIN_H = 800


class BattleRenderer:
    """Renders the battleships game. Layout-driven, resolution-independent."""

    def __init__(self) -> None:
        # Initial dimensions; the window can be resized at runtime.
        self.layout = layoutmod.compute_layout(DEFAULT_WIN_W, DEFAULT_WIN_H)

        # Sprite + log state
        self._sprites: dict[str, pygame.Surface] = {}
        self._explosion_frames: list[pygame.Surface] = []
        self._water_frames: list[pygame.Surface] = []        # base school frames
        self._water_mirror_frames: list[pygame.Surface] = []  # 180°-flipped, delayed
        self._water_own_frames: list[pygame.Surface] = []     # own-grid size (colour match)
        self._water_own_mirror_frames: list[pygame.Surface] = []
        self.WATER_MIRROR_DELAY = 44  # frames offset (~4 s at 10 fps)
        self._effects: list[Effect] = []
        self._weapon_shots: list[WeaponShot] = []
        self._weapon_badges: list[WeaponBadge] = []
        self.messages: list[tuple[str, tuple[int, int, int]]] = []
        self.max_messages = 8  # plan: expand from 3 → 8

        # Enemy/NPC display info
        self._enemy_portrait: str | None = None
        self._enemy_name: str = ""
        self._enemy_difficulty: str = ""

        # Click-target rects (set by render_battle so input can hit-test)
        self._inv_slot_rects: list[pygame.Rect] = []
        self._inv_items: list[object | None] = []
        self._powerup_slot_rects: list[pygame.Rect] = []
        self._powerup_items: list[object | None] = []
        self._button_rects: dict[str, pygame.Rect] = {}

        # Fading miss-markers — the visual side of the movement/repair
        # clears-misses rule. Keyed by (panel_kind, x, y) where panel_kind
        # is "own" (bottom panel) or "tracking" (top panel). Value is the
        # remaining lifetime in ms. Decremented each frame in
        # ``_draw_and_tick_effects``.
        self._miss_fades: dict[tuple[str, int, int], int] = {}
        self.MISS_FADE_MS = 3000

        # Oracle-revealed enemy-ship segments — overlay on the tracking
        # grid. Filled by ``mark_ship_revealed`` (called from a
        # ShipRevealed bus subscriber). Survives until those tiles
        # resolve to HIT/MISS or ``reset_overlays`` runs between battles.
        self._revealed_segments: set[tuple[int, int]] = set()

    # ------------------------------------------------------------------
    # Backward-compat shims (mp_battle.py + main.py still read these)
    # ------------------------------------------------------------------

    @property
    def cell(self) -> int:
        return self.layout.cell_size

    @property
    def grid_n(self) -> int:
        return GRID_SIZE

    @property
    def win_w(self) -> int:
        return self.layout.win_w

    @property
    def win_h(self) -> int:
        return self.layout.win_h

    @property
    def top_origin(self) -> tuple[int, int]:
        return self.layout.enemy_origin

    @property
    def bottom_origin(self) -> tuple[int, int]:
        return self.layout.own_origin

    @property
    def side_panel_x(self) -> int:
        return self.layout.turn_panel.x

    @property
    def font(self) -> pygame.font.Font:
        return th.Fonts.body

    @property
    def font_small(self) -> pygame.font.Font:
        return th.Fonts.mono_small

    @property
    def font_large(self) -> pygame.font.Font:
        return th.Fonts.title

    # ------------------------------------------------------------------
    # Display init / resize
    # ------------------------------------------------------------------

    def init_display(self) -> pygame.Surface:
        # Auto-shrink the IRL default if it exceeds the user's display
        # (a 1080p screen leaves ~1040 px after the taskbar). Without this
        # the window can spawn taller than the screen and become unusable.
        if self.layout.irl is not None:
            try:
                pygame.display.init()
                info = pygame.display.Info()
                target = irl_layout.fit_to_display(info.current_w, info.current_h)
            except pygame.error:
                target = (self.layout.win_w, self.layout.win_h)
            if target != (self.layout.win_w, self.layout.win_h):
                self.layout = layoutmod.compute_layout(*target)

        screen = pygame.display.set_mode(
            (self.layout.win_w, self.layout.win_h),
            pygame.RESIZABLE,
        )
        # Window managers (tiling WMs, narrow displays) can refuse the
        # requested size and hand back a smaller surface. If we keep the
        # original layout we'll draw panels off-screen and clicks won't
        # land — recompute the layout to match the surface we actually got.
        actual_w, actual_h = screen.get_size()
        if (actual_w, actual_h) != (self.layout.win_w, self.layout.win_h):
            self.layout = layoutmod.compute_layout(actual_w, actual_h)
        pygame.display.set_caption("Clankship")
        th.Fonts.init()
        self._load_sprites()
        return screen

    def on_resize(self, w: int, h: int) -> pygame.Surface:
        """Handle pygame.VIDEORESIZE — reflow layout and rebuild cell-sized assets."""
        self.layout = layoutmod.compute_layout(w, h)
        screen = pygame.display.set_mode(
            (self.layout.win_w, self.layout.win_h),
            pygame.RESIZABLE,
        )
        # Cell size may have changed; rebuild any sprites baked at cell size.
        self._load_sprites()
        return screen

    # ------------------------------------------------------------------
    # Sprite loading
    # ------------------------------------------------------------------

    def _load_sprite(self, key: str, path: str, size: tuple[int, int] | None = None) -> None:
        if not os.path.exists(path):
            return
        try:
            img = pygame.image.load(path).convert_alpha()
            if size:
                tw, th_ = size
                # Letterbox non-square sources into a square target instead of
                # stretching — fixes squashed NPC portraits called out in
                # plan-first.md. Otherwise just scale to the requested size.
                sw, sh = img.get_size()
                if tw == th_ and sw != sh and sw > 0 and sh > 0:
                    scale = min(tw / sw, th_ / sh)
                    nw = max(1, int(round(sw * scale)))
                    nh = max(1, int(round(sh * scale)))
                    scaled = pygame.transform.smoothscale(img, (nw, nh))
                    canvas = pygame.Surface((tw, th_), pygame.SRCALPHA)
                    canvas.blit(scaled, ((tw - nw) // 2, (th_ - nh) // 2))
                    img = canvas
                else:
                    img = pygame.transform.scale(img, size)
            self._sprites[key] = img
        except Exception:
            pass

    def _strip_checker_background(
        self, surface: pygame.Surface, shades: tuple[int, ...],
    ) -> None:
        """Mutate ``surface`` so any pixel whose RGB is a uniform gray with
        value in ``shades`` becomes fully transparent. Used for sprite sheets
        that fake transparency with a Photoshop-style light-gray checker
        instead of a real alpha channel."""
        try:
            rgb = pygame.surfarray.pixels3d(surface)
            alpha = pygame.surfarray.pixels_alpha(surface)
            r = rgb[:, :, 0]
            g = rgb[:, :, 1]
            b = rgb[:, :, 2]
            uniform_gray = (r == g) & (g == b)
            mask = None
            for s in shades:
                m = uniform_gray & (r == s)
                mask = m if mask is None else (mask | m)
            if mask is not None:
                alpha[mask] = 0
            del rgb
            del alpha
        except Exception:
            # surfarray needs numpy; if unavailable, fall back to a slow
            # per-pixel scan so the visual still works (just at load cost).
            w, h = surface.get_size()
            shade_set = set(shades)
            transparent = (0, 0, 0, 0)
            for y in range(h):
                for x in range(w):
                    px = surface.get_at((x, y))
                    if px.r == px.g == px.b and px.r in shade_set:
                        surface.set_at((x, y), transparent)

    def _make_tiled_bg(self, path: str, size: tuple[int, int]) -> pygame.Surface:
        surf = pygame.Surface(size)
        surf.fill(th.BG_DEEP)
        if not os.path.exists(path):
            return surf
        try:
            tile = pygame.image.load(path).convert()
        except Exception:
            return surf
        dark = pygame.Surface(tile.get_size())
        dark.fill((0, 0, 0))
        dark.set_alpha(140)  # heavier dim so panels read on top
        tw, th_ = tile.get_size()
        for ty in range(0, size[1], th_):
            for tx in range(0, size[0], tw):
                surf.blit(tile, (tx, ty))
                surf.blit(dark, (tx, ty))
        return surf

    def _load_sprites(self) -> None:
        cell = (self.layout.cell_size, self.layout.cell_size)
        cs = self.layout.cell_size

        # Water tiles — re-baked at current cell size.
        self._sprites["water_dark"] = th.make_water_tile(
            cs, th.WATER_DARK,
            (th.WATER_DARK[0] + 8, th.WATER_DARK[1] + 12, th.WATER_DARK[2] + 18),
        )
        self._sprites["water_light"] = th.make_water_tile(
            cs, th.WATER_LIGHT,
            (th.WATER_LIGHT[0] + 8, th.WATER_LIGHT[1] + 12, th.WATER_LIGHT[2] + 18),
        )
        grid_px = GRID_SIZE * cs
        self._water_frames = th.load_water_anim_frames(grid_px)
        self._water_mirror_frames = [
            pygame.transform.flip(f, True, True) for f in self._water_frames
        ]
        own_cs = self.layout.own_cell_size or cs
        if own_cs != cs:
            own_grid_px = GRID_SIZE * own_cs
            self._water_own_frames = th.load_water_anim_frames(own_grid_px)
            self._water_own_mirror_frames = [
                pygame.transform.flip(f, True, True) for f in self._water_own_frames
            ]
        else:
            self._water_own_frames = self._water_frames
            self._water_own_mirror_frames = self._water_mirror_frames

        self._load_sprite("hit_marker", "assets/tiles/hit_marker.png", cell)
        self._load_sprite("miss_marker", "assets/tiles/miss_marker.png", cell)
        self._load_sprite("cursor", "assets/tiles/cursor_highlight.png", cell)
        self._load_sprite("fog", "assets/tiles/fog.png", cell)

        # Ship overlays
        self._load_sprite("damage_overlay", "assets/ships/damage_overlay.png", cell)
        self._load_sprite("sunk_overlay", "assets/ships/sunk_overlay.png", cell)
        self._load_sprite("shield_overlay", "assets/ships/shield_overlay.png", cell)

        # Ship segments — load horizontal, derive vertical by 90° CW rotation.
        for ship in ("carrier", "battleship", "cruiser", "submarine", "destroyer"):
            for part in ("bow", "mid", "stern"):
                key_h = f"{ship}_{part}_h"
                self._load_sprite(key_h, f"assets/ships/{key_h}.png", cell)
                if key_h in self._sprites:
                    self._sprites[f"{ship}_{part}_v"] = pygame.transform.rotate(
                        self._sprites[key_h], -90,
                    )

        # Item icons — load every PNG in assets/items so new items can be added
        # by dropping a file in the folder + referencing it via items.json `image`.
        # Currency/chests/medkit etc. don't need a `_lg` variant; everything
        # else gets one for shop/reward cards.
        non_card_keys = {
            "currency_gold", "currency_dice", "currency_jewel", "currency_jewel2",
            "chest_hidden", "chest_revealed", "medkit", "medkit_large", "ammo_crate",
            "slot_empty",
        }
        try:
            item_files = [
                fn for fn in os.listdir("assets/items")
                if fn.lower().endswith(".png") and not fn.startswith("slot_frame_")
            ]
        except OSError:
            item_files = []
        for fn in item_files:
            key = fn[:-4]  # strip .png
            self._load_sprite(key, f"assets/items/{fn}", (28, 28))
            if key not in non_card_keys:
                self._load_sprite(f"{key}_lg", f"assets/items/{fn}", (64, 64))

        # Cannon sprite for the pre-shot charge VFX. Loaded at native size
        # (we preserve aspect ratio at draw time) and pre-rotated so the
        # muzzle points up — trajectory is vertical own→enemy panel.
        cannon_path = "assets/items/cannon-sprite.png"
        if os.path.exists(cannon_path):
            try:
                raw = pygame.image.load(cannon_path).convert_alpha()
                self._sprites["cannon_up"] = pygame.transform.rotate(raw, 90)
            except Exception:
                pass

        # Slot frames + portraits
        for rarity in ("common", "uncommon", "rare", "epic", "legendary"):
            self._load_sprite(f"slot_{rarity}", f"assets/items/slot_frame_{rarity}.png", (40, 40))
            self._load_sprite(f"slot_{rarity}_sm", f"assets/items/slot_frame_{rarity}.png", (28, 28))
        self._load_sprite("slot_empty", "assets/items/slot_empty.png", (40, 40))
        self._load_sprite("slot_empty_sm", "assets/items/slot_empty.png", (28, 28))
        for npc in ("pirate", "scientist", "alien", "default",
                    "commander", "warlord", "techpriest", "elite",
                    "teutonic", "paladin", "raider", "frantic"):
            self._load_sprite(f"portrait_{npc}", f"assets/portraits/npc_{npc}.png", (72, 72))

        # UI background — heavily darkened tiled pattern.
        self._sprites["menu_bg"] = self._make_tiled_bg(
            "assets/ui/menu_bg.png", (self.layout.win_w, self.layout.win_h),
        )
        self._sprites["shop_bg"] = self._sprites["menu_bg"]
        self._sprites["reward_bg"] = self._sprites["menu_bg"]

        # IRL backdrop — full-window photo when irl_layout.ENABLED.
        if self.layout.irl is not None:
            photo = irl_layout.load_photo(self.layout.win_w, self.layout.win_h)
            if photo is not None:
                self._sprites["irl_bg"] = photo

        # bestui backdrop — bestui2.png scaled to window.
        if self.layout.bestui:
            bg = bestui_layout.load_background(self.layout.win_w, self.layout.win_h)
            if bg is not None:
                self._sprites["bestui_bg"] = bg

        # Splash / banners
        self._load_sprite("splash_logo", "assets/ui/splash_logo.png")
        self._load_sprite("victory_banner", "assets/ui/victory_banner.png")
        self._load_sprite("defeat_banner", "assets/ui/defeat_banner.png")

        # VFX
        self._load_sprite("explosion", "assets/vfx/explosion.png", cell)
        self._load_sprite("splash", "assets/vfx/splash.png", cell)

        # Animated explosion sheet — 5x5 frames played in row-major order
        # over the lifetime of an "explosion" Effect. The source PNG is
        # paletted with NO real alpha — its "transparent" look is a faked
        # white/light-gray (255/238) checker. Strip those two shades to
        # alpha=0 before slicing so the burst doesn't render with a white
        # square halo on the dark grid.
        self._explosion_frames = []
        sheet_path = "assets/items/explosion-sprite-5x5.png"
        if os.path.exists(sheet_path):
            try:
                sheet = pygame.image.load(sheet_path).convert_alpha()
                self._strip_checker_background(sheet, shades=(255, 238))
                sw, sh = sheet.get_size()
                fw, fh = sw // 5, sh // 5
                # Explosion overflows the impact tile substantially so the
                # burst reads as a real impact, not a tile-sized icon.
                target = max(28, int(cs * 2.4))
                for r in range(5):
                    for c in range(5):
                        sub = sheet.subsurface(
                            pygame.Rect(c * fw, r * fh, fw, fh),
                        ).copy()
                        # nearest-neighbor scale — smoothscale bleeds the
                        # newly-zero-alpha pixels into the burst edges.
                        sub = pygame.transform.scale(sub, (target, target))
                        self._explosion_frames.append(sub)
            except Exception:
                self._explosion_frames = []
        self._load_sprite("napalm_fire", "assets/vfx/napalm_fire.png", cell)
        self._load_sprite("ship_sinking", "assets/vfx/ship_sinking.png", cell)
        self._load_sprite("chest_open", "assets/vfx/chest_open.png", cell)
        self._load_sprite("fade_overlay", "assets/vfx/fade_overlay.png",
                          (self.layout.win_w, self.layout.win_h))

    # ------------------------------------------------------------------
    # Public API: messages, effects, NPC info
    # ------------------------------------------------------------------

    def add_message(self, text: str, color: tuple[int, int, int] = th.TEXT) -> None:
        self.messages.append((text, color))
        if len(self.messages) > self.max_messages:
            self.messages.pop(0)

    def spawn_effect(self, sprite_key: str, col: int, row: int, which: str,
                     lifetime_ms: int = 450, delay_ms: int = 0) -> None:
        if sprite_key not in self._sprites:
            return
        self._effects.append(Effect(sprite_key, col, row, which, lifetime_ms, delay_ms))

    def _resolve_weapon_sprite(self, item) -> str | None:
        """Pick the best loaded sprite key for an item. Prefers image2 (when
        callers wire a dedicated launch sprite), then image, then a generic
        fallback. Returns None if nothing matches."""
        candidates: list[str] = []
        if item is not None:
            for attr in ("image2", "image"):
                key = getattr(item, attr, "") or ""
                if key:
                    candidates.append(key)
        candidates.append("weapon_standard")
        for key in candidates:
            if key in self._sprites:
                return key
        return None

    def start_player_shot(self, item, target_col: int, target_row: int,
                          own_grid: "BattleGrid | None" = None) -> None:
        """Player just fired at (col, row) on the enemy grid. Animate the
        cannon firing a projectile that arcs up to the clicked enemy tile.

        The cannon is positioned on a random *intact* ship tile from the
        local fleet — feels like one of our turrets is taking the shot. Falls
        back to the bottom-row launch point if no ship tile is alive (or no
        grid was passed)."""
        key = self._resolve_weapon_sprite(item)
        if key is None:
            return
        cs = self.layout.cell_size
        enemy_x, enemy_y = self.layout.enemy_origin
        col = max(0, min(GRID_SIZE - 1, int(target_col)))
        row = max(0, min(GRID_SIZE - 1, int(target_row)))
        dst = (enemy_x + col * cs + cs // 2, enemy_y + row * cs + cs // 2)

        # IRL mode: own panel is perspective-warped, so axis-aligned cannon
        # draws don't line up with tiles. Launch from the bottom-center of
        # the warped panel bbox and skip the cannon visual entirely.
        if self.layout.irl is not None:
            bbox = self.layout.irl.local_bbox
            src = (bbox.x + bbox.w // 2, bbox.y + bbox.h - 4)
            self._weapon_shots.append(WeaponShot(key, src, dst, show_cannon=False))
            return

        own_x, own_y = self.layout.own_origin
        src_col, src_row = col, GRID_SIZE - 1
        if own_grid is not None:
            living: list[tuple[int, int]] = []
            for ry in range(GRID_SIZE):
                row_state = own_grid.own[ry]
                for rx in range(GRID_SIZE):
                    if row_state[rx] == TileState.SHIP:
                        living.append((rx, ry))
            if living:
                src_col, src_row = random.choice(living)

        # Cannon sits CENTERED on the chosen ship tile; src is the muzzle
        # position (top of cannon), half the cannon height above the tile
        # center. Smoke vents from there and the projectile launches from
        # there.
        cannon_h = max(20, int(cs * WeaponShot.H_CELLS))
        tile_cx = own_x + src_col * cs + cs // 2
        tile_cy = own_y + src_row * cs + cs // 2
        src = (tile_cx, tile_cy - cannon_h // 2)
        self._weapon_shots.append(WeaponShot(key, src, dst))

    def start_enemy_shot_indicator(self, item) -> None:
        """Enemy just fired. Surface a small weapon-icon badge next to the
        NPC portrait — informational only, no flying overlay."""
        key = self._resolve_weapon_sprite(item)
        if key is None:
            return
        self._weapon_badges.append(WeaponBadge(key))

    def start_miss_fade(
        self,
        kind: str,
        tiles: list[tuple[int, int]],
        duration_ms: int | None = None,
    ) -> None:
        """Begin a subtle fade-out at each tile to communicate that a
        movement or repair effect erased the miss marker that used to live
        there.

        ``kind`` is ``"own"`` (bottom panel — your fleet) or ``"tracking"``
        (top panel — your view of the opponent). Re-fading an already-fading
        tile resets its lifetime, which is fine — successive heals stack
        cleanly.
        """
        if duration_ms is None:
            duration_ms = self.MISS_FADE_MS
        for x, y in tiles:
            self._miss_fades[(kind, int(x), int(y))] = int(duration_ms)

    def mark_ship_revealed(self, segments) -> None:
        """Add Oracle-revealed segments to the tracking-grid overlay.

        Accepts the shape carried by ``ShipRevealed.segments`` — list of
        [x, y] pairs (lists post wire-deserialize, tuples in-process).
        Already-resolved HIT/MISS tiles render normally on top, so the
        overlay is only a hint, never a state mutation.
        """
        for pair in segments:
            x, y = int(pair[0]), int(pair[1])
            self._revealed_segments.add((x, y))

    def reset_battle_overlays(self) -> None:
        """Clear per-battle visual state. Call between battles."""
        self._revealed_segments.clear()
        self._miss_fades.clear()
        self._effects.clear()
        self._weapon_shots.clear()
        self._weapon_badges.clear()

    def new_enemy_portrait(self, portrait_key: str | None = None) -> None:
        import random as _r
        if portrait_key and portrait_key in self._sprites:
            self._enemy_portrait = portrait_key
            return
        candidates = [k for k in NPC_PORTRAITS if k in self._sprites]
        self._enemy_portrait = _r.choice(candidates) if candidates else None

    def set_enemy_label(self, name: str, difficulty: str = "") -> None:
        self._enemy_name = name
        self._enemy_difficulty = difficulty

    # ------------------------------------------------------------------
    # Coordinate conversion + hit-testing
    # ------------------------------------------------------------------

    def screen_to_grid(self, sx: int, sy: int, which: str = "top") -> tuple[int, int] | None:
        # IRL mode: the local (bottom) board is a perspective-warped trapezoid.
        # Reverse the warp to recover the (col, row) under the cursor. The
        # radar (top) stays a normal rectangle and uses the simple path.
        if which == "bottom" and self.layout.irl is not None:
            return irl_layout.screen_to_local_grid(sx, sy, self.layout.irl, GRID_SIZE)
        origin = self.layout.enemy_origin if which == "top" else self.layout.own_origin
        if which == "bottom" and self.layout.own_cell_size:
            cs = self.layout.own_cell_size
        else:
            cs = self.layout.cell_size
        gx = (sx - origin[0]) // cs
        gy = (sy - origin[1]) // cs
        if 0 <= gx < GRID_SIZE and 0 <= gy < GRID_SIZE:
            return gx, gy
        return None

    def which_grid(self, sx: int, sy: int) -> str | None:
        if self.screen_to_grid(sx, sy, "top") is not None:
            return "top"
        if self.screen_to_grid(sx, sy, "bottom") is not None:
            return "bottom"
        return None

    def inventory_item_at(self, mx: int, my: int, inventory) -> object | None:
        # Check both regular inventory + powerup strip — both surface tooltips.
        for i, rect in enumerate(self._inv_slot_rects):
            if rect.collidepoint(mx, my):
                if i < len(self._inv_items):
                    return self._inv_items[i]
        for i, rect in enumerate(self._powerup_slot_rects):
            if rect.collidepoint(mx, my):
                if i < len(self._powerup_items):
                    return self._powerup_items[i]
        return None

    def button_at(self, mx: int, my: int) -> str | None:
        """Return button id ('end_turn'|'powerup'|'retreat'|'options') if clicked, else None."""
        for name, rect in self._button_rects.items():
            if rect.collidepoint(mx, my):
                return name
        return None

    def powerup_slot_at(self, mx: int, my: int) -> int | None:
        """Index into the visible powerup strip, or None."""
        for i, rect in enumerate(self._powerup_slot_rects):
            if rect.collidepoint(mx, my):
                return i
        return None

    def inventory_slot_at(self, mx: int, my: int) -> int | None:
        for i, rect in enumerate(self._inv_slot_rects):
            if rect.collidepoint(mx, my):
                return i
        return None

    # ------------------------------------------------------------------
    # Battle render entry
    # ------------------------------------------------------------------

    def render_battle(
        self,
        screen: pygame.Surface,
        player_grid: BattleGrid,
        cursor_pos: tuple[int, int] | None,
        is_player_turn: bool,
        own_ships_remaining: int,
        enemy_ships_remaining: int,
        inventory: "Inventory | None" = None,
        currency: "Currency | None" = None,
        selected_item: "Item | None" = None,
        mouse_pos: tuple[int, int] = (0, 0),
        awaiting_target: bool = False,
        turn_number: int = 1,
    ) -> None:
        self._draw_background(screen)

        irl = self.layout.irl
        # ---- Grid panels ----
        if self.layout.bestui:
            # Background image provides all chrome — draw grids without panels.
            self._draw_grid_panel(
                screen, self.layout.enemy_panel, self.layout.enemy_origin,
                "ENEMY WATERS", th.ACCENT_PINK, player_grid, tracking=True,
                chrome=False, labels=True,
            )
            self._draw_grid_panel(
                screen, self.layout.own_panel, self.layout.own_origin,
                "YOUR FLEET", th.ACCENT_CYAN, player_grid, tracking=False,
                chrome=False, labels=True,
                cell_size_override=self.layout.own_cell_size or self.layout.cell_size,
            )
        elif irl is not None:
            # Radar = rectangular fit inside photo; chrome off (photo is the chrome).
            self._draw_grid_panel(
                screen, self.layout.enemy_panel, self.layout.enemy_origin,
                "ENEMY WATERS", th.ACCENT_PINK, player_grid, tracking=True,
                chrome=False, labels=True,
            )
            # Local board = perspective-warped trapezoid.
            self._draw_local_board_irl(screen, player_grid)
        else:
            self._draw_grid_panel(
                screen, self.layout.enemy_panel, self.layout.enemy_origin,
                "ENEMY WATERS", th.ACCENT_PINK, player_grid, tracking=True,
            )
            self._draw_grid_panel(
                screen, self.layout.own_panel, self.layout.own_origin,
                "YOUR FLEET", th.ACCENT_CYAN, player_grid, tracking=False,
            )

        # ---- Transient effects ----
        self._draw_and_tick_effects(screen)

        # ---- Cursor on enemy grid ----
        if cursor_pos is not None and is_player_turn:
            self._draw_cursor(screen, cursor_pos, on="top")

        # ---- Right column ----
        if not self.layout.bestui:
            self._draw_turn_panel(screen, turn_number)
        self._draw_npc_panel(screen, own_ships_remaining, enemy_ships_remaining,
                             currency, selected_item)
        self._draw_powerups_panel(screen, inventory, selected_item)
        self._draw_inventory_panel(screen, inventory, selected_item)
        self._draw_weapon_panel(screen, selected_item)
        weapon_line: str | None = None
        if self.layout.bestui:
            if selected_item is not None:
                weapon_line = f"> {selected_item.name.upper()}"
            elif awaiting_target:
                weapon_line = "> STANDARD SHOT"
        self._draw_log_panel(screen, weapon_line=weapon_line)

        # ---- Bottom action bar ----
        self._draw_bottom_bar(
            screen, player_grid, awaiting_target, selected_item,
            enemy_remaining=enemy_ships_remaining,
        )

        # ---- Tooltip on hover ----
        if inventory is not None:
            hovered = self.inventory_item_at(mouse_pos[0], mouse_pos[1], inventory)
            if hovered is not None:
                self.draw_tooltip(screen, hovered, mouse_pos[0], mouse_pos[1])

        pygame.display.flip()

    # ------------------------------------------------------------------
    # Grid panel
    # ------------------------------------------------------------------

    def _draw_grid_panel(
        self,
        screen: pygame.Surface,
        panel: pygame.Rect,
        origin: tuple[int, int],
        title: str,
        accent: tuple[int, int, int],
        grid: BattleGrid,
        tracking: bool,
        chrome: bool = True,
        labels: bool = True,
        cell_size_override: int | None = None,
    ) -> None:
        if chrome:
            th.draw_panel(screen, panel, title=title, accent=accent)

        ox, oy = origin
        cs = cell_size_override if cell_size_override is not None else self.layout.cell_size

        # Column letters above + row numbers left, both inside the panel.
        if labels:
            label_color = th.ACCENT_CYAN if self.layout.bestui else th.ACCENT_CYAN_DIM
            for i in range(GRID_SIZE):
                label = th.Fonts.mono_small.render(COLUMN_LABELS[i], True, label_color)
                screen.blit(label, (ox + i * cs + cs // 2 - label.get_width() // 2, oy - 14))
                num = th.Fonts.mono_small.render(str(i + 1), True, label_color)
                screen.blit(num, (ox - 14, oy + i * cs + cs // 2 - num.get_height() // 2))

        layout_cs = self.layout.cell_size
        grid_px = GRID_SIZE * cs

        # --- Animated full-grid water background ---
        if self._water_frames:
            # Pick the right frame list — own grid is pre-baked at its own size
            # so both panels show identical colour with no runtime rescaling.
            own_cs = self.layout.own_cell_size or layout_cs
            use_own = (cs == own_cs and own_cs != layout_cs)
            frames_base   = self._water_own_frames   if use_own else self._water_frames
            frames_mirror = self._water_own_mirror_frames if use_own else self._water_mirror_frames

            n = len(frames_base)
            fidx = (pygame.time.get_ticks() // 100) % n
            midx = (fidx + self.WATER_MIRROR_DELAY) % n

            base_frame   = frames_base[fidx]
            mirror_frame = frames_mirror[midx]

            if base_frame.get_width() != grid_px:
                base_frame   = pygame.transform.scale(base_frame,   (grid_px, grid_px))
                mirror_frame = pygame.transform.scale(mirror_frame, (grid_px, grid_px))

            screen.blit(base_frame, (ox, oy))
            screen.blit(mirror_frame, (ox, oy), special_flags=pygame.BLEND_RGB_MAX)

            # Grid lines so cells are distinguishable
            line_col = (30, 55, 110)
            for i in range(GRID_SIZE + 1):
                pygame.draw.line(screen, line_col, (ox + i * cs, oy), (ox + i * cs, oy + grid_px))
                pygame.draw.line(screen, line_col, (ox, oy + i * cs), (ox + grid_px, oy + i * cs))
        else:
            # Static per-cell tiles fallback
            if cs != layout_cs:
                wdark = pygame.transform.scale(self._sprites["water_dark"], (cs, cs))
                wlight = pygame.transform.scale(self._sprites["water_light"], (cs, cs))
            else:
                wdark = self._sprites["water_dark"]
                wlight = self._sprites["water_light"]

        if cs != layout_cs:
            fog = pygame.transform.scale(self._sprites["fog"], (cs, cs)) if "fog" in self._sprites else None
            dmg_overlay = pygame.transform.scale(self._sprites["damage_overlay"], (cs, cs)) if "damage_overlay" in self._sprites else None
            chest_hidden = pygame.transform.scale(self._sprites["chest_hidden"], (cs, cs)) if "chest_hidden" in self._sprites else None
        else:
            fog = self._sprites.get("fog")
            dmg_overlay = self._sprites.get("damage_overlay")
            chest_hidden = self._sprites.get("chest_hidden")

        # Cell content (markers, ships, fog — water already handled above)
        for row in range(GRID_SIZE):
            for col in range(GRID_SIZE):
                rect = pygame.Rect(ox + col * cs, oy + row * cs, cs, cs)
                if not self._water_frames:
                    screen.blit(wdark if (row + col) % 2 == 0 else wlight, rect.topleft)

                if tracking:
                    tile = grid.tracking[row][col]
                    if tile == TileState.HIT:
                        self._draw_hit_marker(screen, rect)
                    elif tile == TileState.MISS:
                        self._draw_miss_marker(screen, rect)
                    elif tile == TileState.DAMAGED:
                        self._draw_damaged_marker(screen, rect)
                    elif tile == TileState.UNKNOWN:
                        if (col, row) in self._revealed_segments:
                            self._draw_revealed_hint(screen, rect)
                        elif fog is not None:
                            screen.blit(fog, rect.topleft)
                else:
                    tile = grid.own[row][col]
                    if tile == TileState.SHIP:
                        self._draw_ship_segment(screen, grid, col, row, rect)
                    elif tile == TileState.HIT:
                        self._draw_ship_segment(screen, grid, col, row, rect)
                        if dmg_overlay is not None:
                            screen.blit(dmg_overlay, rect.topleft)
                        self._draw_hit_marker(screen, rect)
                    elif tile == TileState.MISS:
                        self._draw_miss_marker(screen, rect)
                    elif tile == TileState.CHEST:
                        if chest_hidden is not None:
                            screen.blit(chest_hidden, rect.topleft)

                # Movement/repair fade: a MISS marker that was just cleared
                # lingers on top of the cell at decreasing alpha for ~3s.
                fade_key = ("tracking" if tracking else "own", col, row)
                fade_remaining = self._miss_fades.get(fade_key)
                if fade_remaining is not None and fade_remaining > 0:
                    self._draw_miss_fade(screen, rect, fade_remaining)

                pygame.draw.rect(screen, th.GRID_LINE_DIM, rect, 1)

    def _draw_local_board_irl(
        self,
        screen: pygame.Surface,
        grid: BattleGrid,
        ship_preview: tuple | None = None,
    ) -> None:
        """Render the local (own) board into a square offscreen surface, then
        perspective-warp into the photo's trapezoidal panel.

        ``ship_preview`` is an optional tuple ``(template, cursor_pos, horizontal)``
        used during the placement screen — drawn onto the source surface
        before the warp so the ghost obeys the same perspective.
        """
        irl = self.layout.irl
        if irl is None:
            return
        src_size = irl.local_src_size
        cs = src_size // GRID_SIZE
        # Recentre so the cs * GRID_SIZE block sits inside src_size with
        # any leftover pixels split symmetrically (transparent border).
        margin = (src_size - cs * GRID_SIZE) // 2
        src = pygame.Surface((src_size, src_size), pygame.SRCALPHA)
        # Subtle dark backing so the warped grid reads against the photo.
        pygame.draw.rect(
            src, (8, 14, 28, 180),
            pygame.Rect(margin, margin, cs * GRID_SIZE, cs * GRID_SIZE),
        )
        # Render cells/ships/markers without panel chrome onto the source.
        self._draw_grid_panel(
            src,
            pygame.Rect(0, 0, src_size, src_size),
            (margin, margin),
            "", th.ACCENT_CYAN, grid, tracking=False,
            chrome=False, labels=False,
            cell_size_override=cs,
        )
        # Optional ship preview during placement.
        if ship_preview is not None:
            template, cursor_pos, horizontal = ship_preview
            if cursor_pos is not None:
                self._draw_ship_preview_into(
                    src, (margin, margin), cs, cursor_pos, template, horizontal, grid,
                )

        warped = irl_layout.warp_surface_to_quad(src, irl)
        # Soft drop-shadow around the trapezoid (drawn before the warped board
        # so the shadow appears outside its edges).
        self._draw_quad_shadow(screen, irl.local_quad)
        screen.blit(warped, irl.local_bbox.topleft)
        # Faint inner border tracing the trapezoid for definition.
        pygame.draw.polygon(screen, (8, 14, 28), irl.local_quad, 2)

    def _draw_ship_preview_into(
        self,
        target: pygame.Surface,
        origin: tuple[int, int],
        cs: int,
        cursor_pos: tuple[int, int],
        template,
        horizontal: bool,
        grid: BattleGrid,
    ) -> None:
        """Variant of _draw_ship_preview that paints onto an arbitrary surface
        at a given cell size — used so the preview is warped along with the
        local board in IRL mode."""
        ox, oy = origin
        gx, gy = cursor_pos
        valid = grid.can_place_ship(template, gx, gy, horizontal)
        for i in range(template.length):
            cx, cy = (gx + i, gy) if horizontal else (gx, gy + i)
            if 0 <= cx < GRID_SIZE and 0 <= cy < GRID_SIZE:
                rect = pygame.Rect(ox + cx * cs, oy + cy * cs, cs, cs)
                ghost = pygame.Surface((cs, cs), pygame.SRCALPHA)
                color = (74, 222, 128, 90) if valid else (239, 68, 68, 90)
                ghost.fill(color)
                target.blit(ghost, rect.topleft)
                border = th.ACCENT_GREEN if valid else th.HEALTH_RED
                pygame.draw.rect(target, border, rect, 2)

    def _draw_quad_shadow(
        self,
        screen: pygame.Surface,
        quad: tuple[tuple[int, int], ...],
        spread: int = 14,
        layers: int = 4,
    ) -> None:
        """Soft drop-shadow around a polygon. Layers a few translucent
        polygons stepped outwards from the quad's centroid to fake a blur."""
        cx = sum(p[0] for p in quad) / len(quad)
        cy = sum(p[1] for p in quad) / len(quad)
        for i in range(layers, 0, -1):
            offset = spread * i / layers
            alpha = int(50 * (i / layers))
            pts = []
            for px, py in quad:
                dx, dy = px - cx, py - cy
                length = max(1.0, (dx * dx + dy * dy) ** 0.5)
                pts.append((px + dx / length * offset, py + dy / length * offset))
            shadow = pygame.Surface((screen.get_width(), screen.get_height()),
                                    pygame.SRCALPHA)
            pygame.draw.polygon(shadow, (0, 0, 0, alpha), pts)
            screen.blit(shadow, (0, 0))

    def _draw_glow_text(
        self,
        screen: pygame.Surface,
        text: str,
        pos: tuple[int, int],
        color: tuple[int, int, int],
        font: pygame.font.Font,
        spread: int = 2,
    ) -> None:
        th.draw_glow_text(screen, text, pos, color, font, spread)

    def _draw_ship_segment(
        self,
        screen: pygame.Surface,
        grid: BattleGrid,
        col: int,
        row: int,
        rect: pygame.Rect,
    ) -> None:
        ship = grid.get_ship_at(col, row)
        if not ship:
            return
        orient = "h" if ship.horizontal else "v"
        idx = ship.segments.index((col, row)) if (col, row) in ship.segments else -1
        if idx == 0:
            part = "bow"
        elif idx == len(ship.segments) - 1:
            part = "stern"
        else:
            part = "mid"
        key = f"{ship.ship_id}_{part}_{orient}"
        sprite = self._sprites.get(key)
        if sprite is not None:
            if sprite.get_size() != (rect.w, rect.h):
                sprite = pygame.transform.scale(sprite, (rect.w, rect.h))
            screen.blit(sprite, rect.topleft)
        else:
            screen.fill(ship.color, rect)

    def _draw_hit_marker(self, screen: pygame.Surface, rect: pygame.Rect) -> None:
        cx, cy = rect.center
        r = max(6, rect.w // 3)
        pygame.draw.circle(screen, th.ACCENT_PINK, (cx, cy), r)
        pygame.draw.circle(screen, (255, 255, 255), (cx, cy), r - 3)
        pygame.draw.circle(screen, th.ACCENT_PINK, (cx, cy), r - 6)
        # Crosshair lines for the ⊕ feel
        pygame.draw.line(screen, th.ACCENT_PINK, (cx - r - 2, cy), (cx + r + 2, cy), 1)
        pygame.draw.line(screen, th.ACCENT_PINK, (cx, cy - r - 2), (cx, cy + r + 2), 1)

    def _draw_miss_marker(self, screen: pygame.Surface, rect: pygame.Rect) -> None:
        cx, cy = rect.center
        r = max(5, rect.w // 4)
        pygame.draw.circle(screen, th.ACCENT_CYAN, (cx, cy), r, 2)

    def _draw_damaged_marker(self, screen: pygame.Surface, rect: pygame.Rect) -> None:
        """Shield-absorbed marker: a cracked shield ring. Reads as
        "you struck this tile but a shield held — try again." Uses
        SHIELD_BLUE so it parses distinctly from pink hits / cyan misses.
        """
        cx, cy = rect.center
        r = max(6, rect.w // 3)
        pygame.draw.circle(screen, th.SHIELD_BLUE, (cx, cy), r, 2)
        pygame.draw.circle(screen, th.SHIELD_BLUE, (cx, cy), r - 4, 1)
        # Crack slash across the ring.
        pygame.draw.line(
            screen, th.ACCENT_GOLD,
            (cx - r + 1, cy + r - 2), (cx + r - 2, cy - r + 1), 2,
        )

    def _draw_revealed_hint(self, screen: pygame.Surface, rect: pygame.Rect) -> None:
        """Faint ship-segment hint on Oracle-revealed tracking tiles.

        Drawn instead of the fog overlay on UNKNOWN tiles that are in
        ``_revealed_segments``. Translucent pink fill + corner brackets
        so the player reads it as "ship is here, go shoot it," without
        claiming the tile is already hit.
        """
        cs = rect.w
        surf = pygame.Surface((cs, cs), pygame.SRCALPHA)
        surf.fill((*th.ACCENT_PINK, 55))
        bracket = (*th.ACCENT_PINK, 200)
        thickness = 2
        arm = max(4, cs // 4)
        # Four corner brackets — read clearly at any cell size.
        pygame.draw.line(surf, bracket, (2, 2), (2 + arm, 2), thickness)
        pygame.draw.line(surf, bracket, (2, 2), (2, 2 + arm), thickness)
        pygame.draw.line(surf, bracket, (cs - 3, 2), (cs - 3 - arm, 2), thickness)
        pygame.draw.line(surf, bracket, (cs - 3, 2), (cs - 3, 2 + arm), thickness)
        pygame.draw.line(surf, bracket, (2, cs - 3), (2 + arm, cs - 3), thickness)
        pygame.draw.line(surf, bracket, (2, cs - 3), (2, cs - 3 - arm), thickness)
        pygame.draw.line(surf, bracket, (cs - 3, cs - 3), (cs - 3 - arm, cs - 3), thickness)
        pygame.draw.line(surf, bracket, (cs - 3, cs - 3), (cs - 3, cs - 3 - arm), thickness)
        screen.blit(surf, rect.topleft)

    def _draw_miss_fade(self, screen: pygame.Surface, rect: pygame.Rect, remaining_ms: int) -> None:
        """Draw a fading miss-ring on a cell that was just cleared by a
        movement/repair effect. Subtle by design: starts well below full
        alpha and decays linearly to invisible over MISS_FADE_MS."""
        ratio = max(0.0, min(1.0, remaining_ms / float(self.MISS_FADE_MS)))
        alpha = int(140 * ratio)  # peak 140/255 — visible but quiet
        if alpha <= 0:
            return
        cs = rect.w
        surf = pygame.Surface((cs, cs), pygame.SRCALPHA)
        cx, cy = cs // 2, cs // 2
        r = max(5, cs // 4)
        color = (*th.ACCENT_CYAN, alpha)
        pygame.draw.circle(surf, color, (cx, cy), r, 2)
        screen.blit(surf, rect.topleft)

    def _draw_cursor(self, screen: pygame.Surface, cursor_pos: tuple[int, int], on: str) -> None:
        gx, gy = cursor_pos
        ox, oy = self.layout.enemy_origin if on == "top" else self.layout.own_origin
        if on == "bottom" and self.layout.own_cell_size:
            cs = self.layout.own_cell_size
        else:
            cs = self.layout.cell_size
        rect = pygame.Rect(ox + gx * cs, oy + gy * cs, cs, cs)
        # Inner pink fill, low alpha
        glow = pygame.Surface((cs, cs), pygame.SRCALPHA)
        glow.fill((*th.ACCENT_PINK, 50))
        screen.blit(glow, rect.topleft)
        pygame.draw.rect(screen, th.ACCENT_PINK, rect, 2)
        th.draw_corner_brackets(screen, rect, th.ACCENT_PINK, length=8, thickness=2)

    # ------------------------------------------------------------------
    # Right-column panels
    # ------------------------------------------------------------------

    def _draw_turn_panel(self, screen: pygame.Surface, turn_number: int) -> None:
        rect = self.layout.turn_panel
        inner = th.draw_panel(screen, rect, title=f"TURN {turn_number}", accent=th.ACCENT_PINK)
        # Big number centered
        num_surf = th.Fonts.huge.render(str(turn_number), True, th.ACCENT_PINK)
        screen.blit(
            num_surf,
            (inner.x + inner.w // 2 - num_surf.get_width() // 2,
             inner.y + inner.h // 2 - num_surf.get_height() // 2),
        )

    def _draw_npc_panel(
        self,
        screen: pygame.Surface,
        own_remaining: int,
        enemy_remaining: int,
        currency: "Currency | None",
        selected_item: "Item | None",
    ) -> None:
        rect = self.layout.npc_panel

        if self.layout.bestui:
            pad = 10
            NEON_RED = (255, 50, 50)
            cy = rect.y + pad

            # Enemy name at top — word-wrap to fit panel width
            if self._enemy_name:
                font = th.Fonts.header
                max_w = rect.w - pad * 2
                words = self._enemy_name.upper().split()
                lines: list[str] = []
                cur = ""
                for w in words:
                    trial = (cur + " " + w).strip()
                    if font.size(trial)[0] <= max_w:
                        cur = trial
                    else:
                        if cur:
                            lines.append(cur)
                        cur = w
                if cur:
                    lines.append(cur)
                for line in lines[:3]:
                    self._draw_glow_text(screen, line, (rect.x + pad, cy), th.TEXT_DIM, font, spread=1)
                    cy += font.size(line)[1] + 2
                cy += 4  # small gap after name

            # Enemy ship count
            self._draw_glow_text(screen, "ENEMY", (rect.x + pad, cy), NEON_RED, th.Fonts.header)
            self._draw_glow_text(screen, str(enemy_remaining), (rect.x + pad, cy + 14), NEON_RED, th.Fonts.big)
            # Own ship count
            self._draw_glow_text(screen, "YOU", (rect.x + pad, cy + 56), th.ACCENT_CYAN, th.Fonts.header)
            self._draw_glow_text(screen, str(own_remaining), (rect.x + pad, cy + 70), th.ACCENT_CYAN, th.Fonts.big)
            return

        inner = th.draw_panel(screen, rect, title="NPC PROFILE", accent=th.ACCENT_PINK)

        pad = 10
        x = inner.x + pad
        y = inner.y + pad
        portrait_size = min(72, inner.h - pad * 2)
        portrait_x = inner.right - pad - portrait_size

        # Counters block (left side)
        screen.blit(th.Fonts.header.render("ENEMY SHIPS", True, th.ACCENT_PINK), (x, y))
        screen.blit(th.Fonts.big.render(str(enemy_remaining), True, th.ACCENT_PINK), (x, y + 14))
        screen.blit(th.Fonts.header.render("YOUR SHIPS", True, th.ACCENT_CYAN), (x, y + 50))
        screen.blit(th.Fonts.big.render(str(own_remaining), True, th.ACCENT_CYAN), (x, y + 64))

        # Currency line (Weapon System panel handles "selected" display).
        cy = y + 100
        if currency is not None:
            gold_text = th.Fonts.body_bold.render(str(currency.gold), True, th.ACCENT_GOLD)
            if "currency_gold" in self._sprites:
                gicon = pygame.transform.smoothscale(self._sprites["currency_gold"], (16, 16))
                screen.blit(gicon, (x, cy))
                screen.blit(gold_text, (x + 22, cy - 1))
            else:
                # Fallback: $ glyph + amount
                tag = th.Fonts.body_bold.render("◉", True, th.ACCENT_GOLD)
                screen.blit(tag, (x, cy - 1))
                screen.blit(gold_text, (x + tag.get_width() + 6, cy - 1))
            if currency.liars_dice:
                dice_text = th.Fonts.body.render(f"×{currency.liars_dice}", True, th.TEXT_DIM)
                screen.blit(dice_text, (x + 60, cy - 1))

        # Portrait (right side)
        if self._enemy_portrait and self._enemy_portrait in self._sprites:
            portrait = pygame.transform.smoothscale(
                self._sprites[self._enemy_portrait], (portrait_size, portrait_size),
            )
            screen.blit(portrait, (portrait_x, y))
        # Name + difficulty pill under portrait — shrink font and truncate to fit
        # the right column so the label never overflows the panel.
        if self._enemy_name:
            max_label_w = inner.right - portrait_x - 4
            label_font = th.Fonts.body_bold
            name_surf = label_font.render(self._enemy_name.upper(), True, th.TEXT)
            if name_surf.get_width() > max_label_w:
                label_font = th.Fonts.mono_small
                name_surf = label_font.render(self._enemy_name.upper(), True, th.TEXT)
                # Final fallback: truncate with ellipsis
                if name_surf.get_width() > max_label_w:
                    text = self._enemy_name.upper()
                    while text and label_font.size(text + "…")[0] > max_label_w:
                        text = text[:-1]
                    name_surf = label_font.render((text + "…") if text else "", True, th.TEXT)
            name_x = portrait_x + portrait_size // 2 - name_surf.get_width() // 2
            name_x = max(portrait_x, min(name_x, inner.right - name_surf.get_width() - 2))
            screen.blit(name_surf, (name_x, y + portrait_size + 2))
            if self._enemy_difficulty:
                diff_color = th.DIFFICULTY_COLORS.get(self._enemy_difficulty, th.TEXT_DIM)
                pill_cx = portrait_x + portrait_size // 2
                pill = th.draw_pill(
                    screen,
                    (pill_cx, y + portrait_size + 22),
                    self._enemy_difficulty,
                    fg=diff_color,
                )
                # Shift pill back inside the panel if it overflows.
                overflow = pill.right - (inner.right - 2)
                if overflow > 0:
                    pill_cx -= overflow
                    th.draw_pill(
                        screen,
                        (pill_cx, y + portrait_size + 22),
                        self._enemy_difficulty,
                        fg=diff_color,
                    )

    def _draw_powerups_panel(
        self,
        screen: pygame.Surface,
        inventory: "Inventory | None",
        selected_item: "Item | None",
    ) -> None:
        if self.layout.bestui:
            self._powerup_slot_rects = []
            self._powerup_items = []
            return
        rect = self.layout.powerups_panel
        inner = th.draw_panel(screen, rect, title="POWER-UPS", accent=th.ACCENT_PINK, icon="⚡")

        self._powerup_slot_rects = []
        self._powerup_items = []
        if inventory is None:
            return

        powerups = [s for s in inventory.slots if s is not None and not s.is_weapon]
        slot_count = 4
        gap = 8
        slot_size = min(48, (inner.w - 20 - gap * (slot_count - 1)) // slot_count)
        total_w = slot_count * slot_size + (slot_count - 1) * gap
        sx = inner.x + (inner.w - total_w) // 2
        sy = inner.y + (inner.h - slot_size - 14) // 2

        for i in range(slot_count):
            slot_rect = pygame.Rect(sx + i * (slot_size + gap), sy, slot_size, slot_size)
            self._powerup_slot_rects.append(slot_rect)
            item = powerups[i] if i < len(powerups) else None
            self._powerup_items.append(item)
            self._draw_item_slot(screen, slot_rect, item, selected_item)
            if item is not None:
                # Small label under slot
                short = item.name.split()[0][:6].upper()
                lbl = th.Fonts.mono_small.render(short, True, th.TEXT_DIM)
                screen.blit(lbl, (slot_rect.centerx - lbl.get_width() // 2, slot_rect.bottom + 1))

    def _draw_inventory_panel(
        self,
        screen: pygame.Surface,
        inventory: "Inventory | None",
        selected_item: "Item | None",
    ) -> None:
        self._inv_slot_rects = []
        self._inv_items: list[object | None] = []

        if self.layout.bestui:
            if inventory is None:
                return
            rect = self.layout.inventory_panel
            cols, rows, gap, pad = 4, 2, 6, 8
            avail_w = rect.w - pad * 2
            avail_h = rect.h - pad * 2
            slot_size = max(8, min(
                (avail_w - gap * (cols - 1)) // cols,
                (avail_h - gap * (rows - 1)) // rows,
            ))
            total_w = cols * slot_size + gap * (cols - 1)
            total_h = rows * slot_size + gap * (rows - 1)
            sx = rect.x + (rect.w - total_w) // 2
            sy = rect.y + (rect.h - total_h) // 2
            for i, slot in enumerate(inventory.slots[:cols * rows]):
                r, c = i // cols, i % cols
                slot_rect = pygame.Rect(sx + c * (slot_size + gap), sy + r * (slot_size + gap), slot_size, slot_size)
                self._inv_slot_rects.append(slot_rect)
                self._inv_items.append(slot)
                self._draw_item_slot(screen, slot_rect, slot, selected_item, hotkey=str(i + 1))
            return

        rect = self.layout.inventory_panel
        inner = th.draw_panel(
            screen, rect, title="INVENTORY", accent=th.ACCENT_PINK, icon="◆",
        )
        # Subtitle
        sub = th.Fonts.mono_small.render("DRAG & SELECT", True, th.TEXT_DIM)
        screen.blit(sub, (inner.right - sub.get_width() - 8, inner.y + 2))

        if inventory is None:
            return

        cols = 4
        rows = 2
        gap = 6
        pad = 10
        avail_w = max(1, inner.w - pad * 2 - gap * (cols - 1))
        avail_h = max(1, inner.h - 18 - gap * (rows - 1) - pad)
        slot_size = max(8, min(avail_w // cols, avail_h // rows))
        total_w = cols * slot_size + gap * (cols - 1)
        total_h = rows * slot_size + gap * (rows - 1)
        sx = inner.x + (inner.w - total_w) // 2
        sy = inner.y + 16 + (inner.h - 16 - total_h) // 2

        for i, slot in enumerate(inventory.slots[: cols * rows]):
            r = i // cols
            c = i % cols
            rx = sx + c * (slot_size + gap)
            ry = sy + r * (slot_size + gap)
            slot_rect = pygame.Rect(rx, ry, slot_size, slot_size)
            self._inv_slot_rects.append(slot_rect)
            self._inv_items.append(slot)
            self._draw_item_slot(screen, slot_rect, slot, selected_item, hotkey=str(i + 1))

    def _draw_item_slot(
        self,
        screen: pygame.Surface,
        rect: pygame.Rect,
        item,
        selected_item,
        hotkey: str | None = None,
    ) -> None:
        from engine.items import RARITY_COLORS

        if item is not None:
            if self.layout.bestui:
                # No frame clutter — just the icon, full-size.
                icon_key = _icon_key_for(item)
                icon = self._sprites.get(icon_key) if icon_key else None
                if icon is not None:
                    icon_scaled = pygame.transform.smoothscale(icon, (rect.w, rect.h))
                    screen.blit(icon_scaled, rect.topleft)
                else:
                    letter = th.Fonts.body_bold.render(item.name[0], True, th.TEXT)
                    screen.blit(letter, (rect.centerx - letter.get_width() // 2,
                                         rect.centery - letter.get_height() // 2))
            else:
                frame_key = f"slot_{item.rarity.value}"
                if frame_key in self._sprites:
                    framed = pygame.transform.smoothscale(
                        self._sprites[frame_key], (rect.w, rect.h),
                    )
                    screen.blit(framed, rect.topleft)
                else:
                    rc = RARITY_COLORS.get(item.rarity.value, th.PANEL_BG)
                    pygame.draw.rect(screen, (rc[0] // 3, rc[1] // 3, rc[2] // 3), rect)
                    pygame.draw.rect(screen, rc, rect, 2)
                icon_key = _icon_key_for(item)
                icon = self._sprites.get(icon_key) if icon_key else None
                if icon is not None:
                    pad = max(4, rect.w // 8)
                    icon_scaled = pygame.transform.smoothscale(
                        icon, (rect.w - pad * 2, rect.h - pad * 2),
                    )
                    screen.blit(icon_scaled, (rect.x + pad, rect.y + pad))
                else:
                    letter = th.Fonts.body_bold.render(item.name[0], True, th.TEXT)
                    screen.blit(letter, (rect.centerx - letter.get_width() // 2,
                                         rect.centery - letter.get_height() // 2))
            # Uses badge bottom-right
            if item.uses > 0:
                badge_text = str(item.uses)
                badge = th.Fonts.mono_small.render(badge_text, True, th.TEXT)
                bw = badge.get_width() + 4
                bh = badge.get_height()
                br = pygame.Rect(rect.right - bw - 2, rect.bottom - bh - 2, bw, bh)
                pygame.draw.rect(screen, (0, 0, 0), br)
                pygame.draw.rect(screen, th.ACCENT_PINK, br, 1)
                screen.blit(badge, (br.x + 2, br.y))
        else:
            if not self.layout.bestui:
                pygame.draw.rect(screen, th.PANEL_BG_DARK, rect)
                pygame.draw.rect(screen, th.PANEL_BORDER_DIM, rect, 1)

        # Hotkey badge top-left
        if hotkey:
            hk = th.Fonts.mono_small.render(hotkey, True, th.TEXT_DIM)
            screen.blit(hk, (rect.x + 3, rect.y + 1))

        # Selected highlight
        if item is not None and selected_item is not None and item is selected_item:
            pygame.draw.rect(screen, th.ACCENT_PINK, rect, 2)
            th.draw_corner_brackets(screen, rect, th.ACCENT_PINK, length=6, thickness=2)

    def _draw_weapon_panel(self, screen: pygame.Surface, selected_item) -> None:
        if self.layout.bestui:
            return
        rect = self.layout.weapon_panel
        inner = th.draw_panel(screen, rect, title="WEAPON SYSTEM", accent=th.ACCENT_PINK, icon="◎")

        pad = 10
        # Icon left — clamp to 1 so we never call smoothscale with a
        # non-positive size on very thin panels (IRL bottom strip).
        icon_size = max(1, min(40, inner.h - pad * 2))
        icon_rect = pygame.Rect(inner.x + pad, inner.y + (inner.h - icon_size) // 2,
                                icon_size, icon_size)
        if selected_item is not None:
            icon_key = _icon_key_for(selected_item)
            icon = self._sprites.get(f"{icon_key}_lg") or self._sprites.get(icon_key) if icon_key else None
            if icon is not None:
                scaled = pygame.transform.smoothscale(icon, (icon_size, icon_size))
                screen.blit(scaled, icon_rect.topleft)
            else:
                pygame.draw.rect(screen, th.PANEL_BG_DARK, icon_rect)
                pygame.draw.rect(screen, th.ACCENT_PINK, icon_rect, 1)
        else:
            pygame.draw.rect(screen, th.PANEL_BG_DARK, icon_rect)
            pygame.draw.rect(screen, th.ACCENT_CYAN, icon_rect, 1)
            t = th.Fonts.body_bold.render("●", True, th.ACCENT_CYAN)
            screen.blit(t, (icon_rect.centerx - t.get_width() // 2,
                            icon_rect.centery - t.get_height() // 2))

        text_x = icon_rect.right + 12
        name = (selected_item.name if selected_item else "Standard Shot").upper()
        screen.blit(th.Fonts.body_bold.render(name, True, th.ACCENT_PINK), (text_x, inner.y + pad))
        desc = (selected_item.description if selected_item
                else "Reliable. Balanced. Always effective.")
        # One-line wrap
        max_w = inner.right - text_x - pad
        font = th.Fonts.mono_small
        words = desc.split()
        lines: list[str] = []
        cur = ""
        for w in words:
            trial = (cur + " " + w).strip()
            if font.size(trial)[0] <= max_w:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        for i, line in enumerate(lines[:2]):
            screen.blit(font.render(line, True, th.TEXT_DIM),
                        (text_x, inner.y + pad + 16 + i * 14))

    def _draw_log_panel(self, screen: pygame.Surface, weapon_line: str | None = None) -> None:
        rect = self.layout.log_panel

        if self.layout.bestui:
            NEON_GREEN = (0, 255, 128)
            pad_left = rect.x + int(rect.w * 0.15)  # 15% indent from left edge
            pad_top, line_h = 8, 15
            avail_w = rect.right - pad_left - 6
            max_lines = max(1, (rect.h - pad_top * 2) // line_h)
            msgs: list[tuple[str, tuple[int, int, int]]] = list(self.messages)
            if weapon_line:
                msgs = msgs + [(weapon_line, NEON_GREEN)]
            for i, (text, _) in enumerate(msgs[-max_lines:]):
                font = th.Fonts.mono_small
                t = text
                while font.size(t)[0] > avail_w and len(t) > 4:
                    t = t[:-1]
                if t != text:
                    t = t[:-1] + "…"
                self._draw_glow_text(screen, t, (pad_left, rect.y + pad_top + i * line_h),
                                     NEON_GREEN, font, spread=2)
            return

        inner = th.draw_panel(screen, rect, title="BATTLE LOG", accent=th.ACCENT_PINK, icon="≡")
        pad = 8
        line_h = 14
        max_lines = max(1, (inner.h - pad * 2) // line_h)
        msgs = self.messages[-max_lines:]
        for i, (text, color) in enumerate(msgs):
            # Truncate to width
            font = th.Fonts.mono_small
            t = text
            while font.size(t)[0] > inner.w - pad * 2 and len(t) > 4:
                t = t[:-1]
            if t != text:
                t = t[:-1] + "…"
            surf = font.render(t, True, color)
            screen.blit(surf, (inner.x + pad, inner.y + pad + i * line_h))

    # ------------------------------------------------------------------
    # Bottom action bar
    # ------------------------------------------------------------------

    def _count_health(self, grid: BattleGrid) -> tuple[int, int]:
        intact = 0
        total = 0
        for ship in grid.ships:
            for sx, sy in ship.segments:
                total += 1
                if grid.own[sy][sx] == TileState.SHIP:
                    intact += 1
        return intact, total

    def _count_shields(self, grid: BattleGrid) -> int:
        return sum(getattr(ship, "shield", 0) for ship in grid.ships)

    def _draw_bottom_bar(
        self,
        screen: pygame.Surface,
        own_grid: BattleGrid,
        awaiting_target: bool,
        selected_item,
        enemy_remaining: int = 0,
    ) -> None:

        if self.layout.bestui:
            # Minimal neon buttons only — ship counts are shown in npc_panel.
            self._button_rects = {}
            self._draw_button(screen, self.layout.button_end_turn, "END TURN", "↵", (0, 255, 128))
            self._button_rects["end_turn"] = self.layout.button_end_turn
            self._draw_button(screen, self.layout.button_retreat, "SURRENDER", "⚑", (255, 50, 50))
            self._button_rects["retreat"] = self.layout.button_retreat
            return
        else:
            # HEALTH
            hp = th.draw_panel(screen, self.layout.health_panel, title="HEALTH",
                               accent=th.HEALTH_RED, icon="♥")
            intact, total = self._count_health(own_grid)
            self._draw_heart_row(screen, hp, intact, total)

            # SHIELDS
            sh = th.draw_panel(screen, self.layout.shields_panel, title="SHIELDS",
                               accent=th.SHIELD_BLUE, icon="◈")
            shields = self._count_shields(own_grid)
            self._draw_shield_row(screen, sh, shields)

        # STATUS
        st = th.draw_panel(screen, self.layout.status_panel, title="STATUS",
                           accent=th.ACCENT_GREEN)
        screen.blit(th.Fonts.mono_small.render("SYSTEMS ONLINE", True, th.ACCENT_GREEN),
                    (st.x + 8, st.y + 8))
        weapons_ready = selected_item is None or selected_item.is_weapon
        ready_color = th.ACCENT_GREEN if weapons_ready else th.TEXT_MUTED
        screen.blit(th.Fonts.mono_small.render("ALL WEAPONS READY", True, ready_color),
                    (st.x + 8, st.y + 22))
        if awaiting_target:
            screen.blit(th.Fonts.mono_small.render("> AWAITING TARGET", True, th.ACCENT_PINK),
                        (st.x + 8, st.y + 36))

        # BUTTONS
        self._button_rects = {}
        self._draw_button(screen, self.layout.button_end_turn, "END TURN", "↵", th.ACCENT_PINK)
        self._button_rects["end_turn"] = self.layout.button_end_turn
        self._draw_button(screen, self.layout.button_powerup, "POWER-UP", "⚡", th.ACCENT_GOLD)
        self._button_rects["powerup"] = self.layout.button_powerup
        self._draw_button(screen, self.layout.button_retreat, "SURRENDER", "⚑", th.ACCENT_CYAN)
        self._button_rects["retreat"] = self.layout.button_retreat

    def _draw_heart_row(self, screen, rect, intact: int, total: int) -> None:
        if total <= 0:
            return
        size = 14
        gap = 4
        max_per_row = max(1, (rect.w - 16) // (size + gap))
        for i in range(total):
            r = i // max_per_row
            c = i % max_per_row
            cx = rect.x + 8 + c * (size + gap)
            cy = rect.y + 4 + r * (size + gap)
            color = th.HEALTH_RED if i < intact else th.PANEL_BORDER
            self._draw_heart(screen, (cx, cy), size, color, filled=(i < intact))

    def _draw_heart(self, screen, pos, size, color, filled: bool) -> None:
        x, y = pos
        # Simple chunky heart from two circles + triangle
        pygame.draw.circle(screen, color, (x + size // 4, y + size // 4), size // 4)
        pygame.draw.circle(screen, color, (x + 3 * size // 4, y + size // 4), size // 4)
        pts = [(x, y + size // 3), (x + size, y + size // 3),
               (x + size // 2, y + size)]
        pygame.draw.polygon(screen, color, pts)
        if not filled:
            inner_color = th.PANEL_BG_DARK
            pygame.draw.circle(screen, inner_color, (x + size // 4, y + size // 4), size // 4 - 2)
            pygame.draw.circle(screen, inner_color, (x + 3 * size // 4, y + size // 4), size // 4 - 2)

    def _draw_shield_row(self, screen, rect, shields: int) -> None:
        size = 16
        gap = 6
        for i in range(shields):
            cx = rect.x + 8 + i * (size + gap)
            cy = rect.y + 4
            pts = [(cx + size // 2, cy), (cx + size, cy + size // 3),
                   (cx + size, cy + 2 * size // 3),
                   (cx + size // 2, cy + size),
                   (cx, cy + 2 * size // 3), (cx, cy + size // 3)]
            pygame.draw.polygon(screen, th.SHIELD_BLUE, pts)
            pygame.draw.polygon(screen, (255, 255, 255), pts, 1)
        if shields == 0:
            screen.blit(
                th.Fonts.mono_small.render("NONE", True, th.TEXT_MUTED),
                (rect.x + 8, rect.y + 8),
            )

    def _draw_button(self, screen, rect, label: str, icon: str, accent) -> None:
        # Flat fill with accent border + small icon glyph + label.
        pygame.draw.rect(screen, th.PANEL_BG, rect)
        pygame.draw.rect(screen, accent, rect, 2)
        # Center icon + label as one block
        icon_surf = th.Fonts.body_bold.render(icon, True, accent)
        # Pick a label font that fits — shrink to mono_small if needed.
        font = th.Fonts.body_bold
        text_surf = font.render(label, True, th.TEXT)
        gap = 6
        total_w = icon_surf.get_width() + gap + text_surf.get_width()
        if total_w > rect.w - 12:
            font = th.Fonts.mono_small
            text_surf = font.render(label, True, th.TEXT)
            total_w = icon_surf.get_width() + gap + text_surf.get_width()
        start_x = rect.x + (rect.w - total_w) // 2
        screen.blit(icon_surf, (start_x, rect.centery - icon_surf.get_height() // 2))
        screen.blit(text_surf, (start_x + icon_surf.get_width() + gap,
                                rect.centery - text_surf.get_height() // 2))

    # ------------------------------------------------------------------
    # Background + effects
    # ------------------------------------------------------------------

    def _draw_background(self, screen: pygame.Surface, key: str | None = None) -> None:
        # bestui mode: photo backdrop for battle/placement; menu_bg for other screens.
        if key is None and self.layout.bestui and "bestui_bg" in self._sprites:
            screen.blit(self._sprites["bestui_bg"], (0, 0))
            return
        # IRL mode: photo backdrop fills the window unless a specific
        # non-battle background was requested (game over / shop screens).
        if key is None and "irl_bg" in self._sprites:
            screen.blit(self._sprites["irl_bg"], (0, 0))
            return
        if key and key in self._sprites:
            screen.blit(self._sprites[key], (0, 0))
        else:
            screen.fill(th.BG_DEEPER)

    def _draw_and_tick_effects(self, screen: pygame.Surface) -> None:
        dt = 16
        alive: list[Effect] = []
        cs = self.layout.cell_size
        is_irl = self.layout.irl is not None
        for eff in self._effects:
            # Honour scheduled delay — invisible until the timer hits zero.
            if eff.delay_ms > 0:
                eff.delay_ms = max(0, eff.delay_ms - dt)
                alive.append(eff)
                continue
            sprite = self._sprites.get(eff.sprite_key)
            has_anim_frames = (
                eff.sprite_key == "explosion" and bool(self._explosion_frames)
            )
            if sprite is None and not has_anim_frames:
                continue
            # In IRL mode the local (bottom) board is perspective-warped, so
            # axis-aligned effect sprites would not register against the
            # warped cells. Tick them but skip the visual blit until effects
            # are routed through the warp pipeline.
            if is_irl and eff.which != "top":
                eff.remaining_ms -= dt
                if eff.remaining_ms > 0:
                    alive.append(eff)
                continue
            origin = self.layout.enemy_origin if eff.which == "top" else self.layout.own_origin
            rect = pygame.Rect(origin[0] + eff.col * cs, origin[1] + eff.row * cs, cs, cs)
            if has_anim_frames:
                # Animated 5×5 explosion: pick frame from elapsed-fraction of
                # lifetime; centered on the tile, frames carry their own alpha
                # so no extra fade.
                frames = self._explosion_frames
                lifetime = max(1, eff.lifetime_ms)
                elapsed = max(0, lifetime - eff.remaining_ms)
                idx = min(len(frames) - 1, int(elapsed / lifetime * len(frames)))
                frame = frames[idx]
                fr = frame.get_rect(
                    center=(rect.x + cs // 2, rect.y + cs // 2),
                )
                screen.blit(frame, fr.topleft)
            else:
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

        # Tick the movement/repair miss fades. Drawing already happened in
        # _draw_grid_panel; this just ages each entry and drops the dead.
        if self._miss_fades:
            self._miss_fades = {
                k: rem - dt
                for k, rem in self._miss_fades.items()
                if rem - dt > 0
            }

        # Player projectiles (flying weapon icon, own panel → target tile)
        # and enemy shot badges (small icon by NPC portrait). Drawn last so
        # they sit on top of grid + tile VFX.
        if self._weapon_shots:
            self._draw_and_tick_shots(screen, dt)
        if self._weapon_badges:
            self._draw_and_tick_badges(screen, dt)

    def _draw_and_tick_shots(self, screen: pygame.Surface, dt: int) -> None:
        alive: list[WeaponShot] = []
        size = max(20, int(self.layout.cell_size * 1.1))
        cs = self.layout.cell_size
        for sh in self._weapon_shots:
            sprite = self._sprites.get(sh.sprite_key)
            if sprite is None:
                continue

            charging = sh.charge_remaining_ms > 0

            if charging:
                if sh.show_cannon:
                    # Pre-fire rumble: small puffs vent from the muzzle while
                    # the charge winds up.
                    sh.next_puff_ms -= dt
                    if sh.next_puff_ms <= 0:
                        sh.next_puff_ms = random.randint(35, 70)
                        sh.puffs.append(_SmokePuff(
                            x=sh.src_x + random.uniform(-cs * 0.10, cs * 0.10),
                            y=sh.src_y - cs * 0.05,
                            vx=random.uniform(-0.012, 0.012) * cs,
                            vy=random.uniform(-0.05, -0.02) * cs,
                            lifetime_ms=random.randint(260, 380),
                            start_r=cs * 0.06,
                            max_r=cs * random.uniform(0.18, 0.26),
                            shade=random.randint(170, 200),
                        ))
                    shake_x = random.randint(-2, 2)
                    shake_y = random.randint(-1, 1)
                    self._draw_cannon(screen, sh, offset=(shake_x, shake_y))
                    self._tick_and_draw_puffs(screen, sh, dt)
                sh.charge_remaining_ms -= dt
                if sh.charge_remaining_ms <= 0 and not sh.fired:
                    if sh.show_cannon:
                        self._spawn_fire_burst(sh)
                    sh.fired = True
                alive.append(sh)
                continue

            # Projectile only renders while in flight — at impact (remaining
            # <= 0) it disappears instantly; the explosion VFX takes over.
            in_flight = sh.remaining_ms > 0
            if in_flight:
                travel_t = 1.0 - max(0.0, sh.remaining_ms / sh.lifetime_ms)  # 0 → 1
                # ease-in: t' = t² — projectile starts slow at the muzzle then
                # accelerates into the target. Arc factor 0.85 → 1.15 reads
                # more ballistic at a glance.
                tp = travel_t * travel_t
                x = sh.src_x + (sh.dst_x - sh.src_x) * tp
                y = sh.src_y + (sh.dst_y - sh.src_y) * tp
                arc = -cs * 1.15 * (4 * tp * (1 - tp))
                y += arc
                try:
                    scaled = pygame.transform.smoothscale(sprite, (size, size))
                except (pygame.error, ValueError):
                    scaled = pygame.transform.scale(sprite, (size, size))
                alpha = int(255 * min(1.0, travel_t / 0.20)) if travel_t < 0.20 else 255
                scaled.set_alpha(max(0, min(255, alpha)))
                rect = scaled.get_rect(center=(int(x), int(y)))
                screen.blit(scaled, rect.topleft)

            if sh.show_cannon:
                # Cannon recoil — kicks down then settles over ~180ms.
                elapsed_after_fire = sh.lifetime_ms - sh.remaining_ms
                recoil_t = max(0.0, min(1.0, elapsed_after_fire / 180.0))
                recoil_offset_y = int(cs * 0.18 * (1.0 - recoil_t) ** 2)
                self._draw_cannon(screen, sh, offset=(0, recoil_offset_y))
                self._tick_and_draw_puffs(screen, sh, dt)

            sh.remaining_ms -= dt
            if sh.remaining_ms > 0 or sh.puffs:
                alive.append(sh)
        self._weapon_shots = alive

    def _draw_cannon(self, screen: pygame.Surface, sh: WeaponShot,
                     offset: tuple[int, int] = (0, 0)) -> None:
        """Draw the cannon at the launch point with its muzzle aligned to
        ``sh.src``. ``offset`` shifts the cannon (used for charge-shake and
        post-fire recoil)."""
        cannon = self._sprites.get("cannon_up")
        if cannon is None:
            return
        cs = self.layout.cell_size
        sw, sh_px = cannon.get_size()
        if sw <= 0 or sh_px <= 0:
            return
        # Size by height — pre-rotation source is ~2:1 (now 1:2 after rotate);
        # sizing by width would push the body well past the grid edge. Height
        # factor lives on WeaponShot so start_player_shot's muzzle offset
        # stays consistent with what's drawn here.
        target_h = max(20, int(cs * WeaponShot.H_CELLS))
        target_w = max(14, int(target_h * sw / sh_px))
        try:
            scaled = pygame.transform.smoothscale(cannon, (target_w, target_h))
        except (pygame.error, ValueError):
            scaled = pygame.transform.scale(cannon, (target_w, target_h))
        cx = sh.src_x + offset[0]
        cy = sh.src_y + target_h // 2 + offset[1]
        rect = scaled.get_rect(center=(int(cx), int(cy)))
        screen.blit(scaled, rect.topleft)

    def _spawn_fire_burst(self, sh: WeaponShot) -> None:
        """Big puff cluster + a few sharper flash puffs at the muzzle when
        the cannon fires."""
        cs = self.layout.cell_size
        for _ in range(6):
            sh.puffs.append(_SmokePuff(
                x=sh.src_x + random.uniform(-cs * 0.12, cs * 0.12),
                y=sh.src_y + random.uniform(-cs * 0.08, cs * 0.04),
                vx=random.uniform(-0.06, 0.06) * cs,
                vy=random.uniform(-0.10, -0.04) * cs,
                lifetime_ms=random.randint(380, 520),
                start_r=cs * 0.10,
                max_r=cs * random.uniform(0.32, 0.46),
                shade=random.randint(190, 225),
            ))
        for _ in range(3):
            sh.puffs.append(_SmokePuff(
                x=sh.src_x + random.uniform(-cs * 0.06, cs * 0.06),
                y=sh.src_y + random.uniform(-cs * 0.04, cs * 0.04),
                vx=random.uniform(-0.10, 0.10) * cs,
                vy=random.uniform(-0.16, -0.08) * cs,
                lifetime_ms=random.randint(140, 220),
                start_r=cs * 0.08,
                max_r=cs * random.uniform(0.20, 0.30),
                shade=240,
            ))

    def _tick_and_draw_puffs(self, screen: pygame.Surface, sh: WeaponShot,
                             dt: int) -> None:
        if not sh.puffs:
            return
        alive: list[_SmokePuff] = []
        for p in sh.puffs:
            p.x += p.vx * dt * 0.01
            p.y += p.vy * dt * 0.01
            prog = 1.0 - max(0.0, p.remaining_ms / p.lifetime_ms)
            r = p.start_r + (p.max_r - p.start_r) * prog
            if prog < 0.30:
                a = 200 * (prog / 0.30)
            else:
                a = 200 * (1.0 - (prog - 0.30) / 0.70)
            alpha = max(0, min(220, int(a)))
            if alpha > 0 and r > 0.5:
                d = max(2, int(r * 2))
                surf = pygame.Surface((d, d), pygame.SRCALPHA)
                pygame.draw.circle(
                    surf, (p.shade, p.shade, p.shade, alpha),
                    (d // 2, d // 2), max(1, int(r)),
                )
                screen.blit(surf, (int(p.x - r), int(p.y - r)))
            p.remaining_ms -= dt
            if p.remaining_ms > 0:
                alive.append(p)
        sh.puffs = alive

    def _draw_and_tick_badges(self, screen: pygame.Surface, dt: int) -> None:
        alive: list[WeaponBadge] = []
        npc_panel = self.layout.npc_panel
        size = 36
        for bd in self._weapon_badges:
            sprite = self._sprites.get(bd.sprite_key)
            if sprite is None:
                continue
            t = 1.0 - max(0.0, bd.remaining_ms / bd.lifetime_ms)  # 0 → 1
            # Ease in (0..15%), hold (15..70%), ease out (70..100%).
            if t < 0.15:
                alpha = int(255 * (t / 0.15))
            elif t < 0.70:
                alpha = 255
            else:
                alpha = int(255 * (1.0 - (t - 0.70) / 0.30))
            try:
                scaled = pygame.transform.smoothscale(sprite, (size, size))
            except (pygame.error, ValueError):
                scaled = pygame.transform.scale(sprite, (size, size))
            scaled.set_alpha(max(0, min(255, alpha)))
            # Pin to top-right of the NPC portrait panel, slightly inset.
            rect = scaled.get_rect()
            rect.topright = (npc_panel.right - 8, npc_panel.top + 8)
            screen.blit(scaled, rect.topleft)
            bd.remaining_ms -= dt
            if bd.remaining_ms > 0:
                alive.append(bd)
        self._weapon_badges = alive

    # ------------------------------------------------------------------
    # Placement screen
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
        self._draw_background(screen)

        irl = self.layout.irl
        if self.layout.bestui:
            own_cs = self.layout.own_cell_size or self.layout.cell_size
            # Own fleet grid in "Your Battlefield" — no chrome, correct cell size.
            self._draw_grid_panel(
                screen, self.layout.own_panel, self.layout.own_origin,
                "PLACE YOUR SHIPS", th.ACCENT_PINK, grid, tracking=False,
                chrome=False, labels=True, cell_size_override=own_cs,
            )
            if current_ship_idx is not None and cursor_pos is not None:
                self._draw_ship_preview(
                    screen, self.layout.own_origin, cursor_pos,
                    templates[current_ship_idx], horizontal, grid,
                    cell_size=own_cs,
                )
            # Shipyard selector in the "Player Icon" / turn_panel region.
            self._draw_shipyard(screen, self.layout.turn_panel,
                                templates, current_ship_idx, ships_placed)
            # Instructions overlaid on the "Main Battlefield" (big empty screen).
            self._draw_placement_instructions(screen, self.layout.enemy_panel,
                                              horizontal, ships_placed, templates)
            # Compact controls hint in the weapons/command area.
            self._draw_placement_bar(screen, current_ship_idx, horizontal, templates, ships_placed)

        elif irl is not None:
            # Local board with optional ship-preview ghost, warped together.
            preview = None
            if current_ship_idx is not None and cursor_pos is not None:
                preview = (templates[current_ship_idx], cursor_pos, horizontal)
            self._draw_local_board_irl(screen, grid, ship_preview=preview)
            # Roster
            roster_rect = pygame.Rect(
                self.layout.turn_panel.x, self.layout.turn_panel.y,
                self.layout.turn_panel.w,
                self.layout.log_panel.bottom - self.layout.turn_panel.y,
            )
            self._draw_placement_roster(screen, roster_rect,
                                        templates, current_ship_idx, ships_placed)
            self._draw_placement_bar(screen, current_ship_idx, horizontal, templates, ships_placed)

        else:
            # Standard layout — two-grid split.
            self._draw_grid_panel(
                screen, self.layout.own_panel, self.layout.own_origin,
                "PLACE YOUR SHIPS", th.ACCENT_PINK, grid, tracking=False,
            )
            if current_ship_idx is not None and cursor_pos is not None:
                self._draw_ship_preview(
                    screen, self.layout.own_origin, cursor_pos,
                    templates[current_ship_idx], horizontal, grid,
                )
            roster_rect = pygame.Rect(
                self.layout.turn_panel.x, self.layout.turn_panel.y,
                self.layout.turn_panel.w,
                self.layout.log_panel.bottom - self.layout.turn_panel.y,
            )
            self._draw_placement_roster(screen, roster_rect,
                                        templates, current_ship_idx, ships_placed)
            self._draw_placement_bar(screen, current_ship_idx, horizontal, templates, ships_placed)

        pygame.display.flip()

    def _draw_shipyard(
        self,
        screen: pygame.Surface,
        rect: pygame.Rect,
        templates: list,
        current_ship_idx: int | None,
        ships_placed: list[str],
    ) -> None:
        """Compact ship-selector for the bestui 'Player Icon' / turn_panel region."""
        NEON_GREEN = (0, 255, 128)
        pad = 6
        x = rect.x + pad
        y = rect.y + pad
        line_h = max(13, (rect.h - pad * 2) // max(1, len(templates)))
        for i, tmpl in enumerate(templates):
            placed = tmpl.ship_id in ships_placed
            selected = (i == current_ship_idx)
            if placed:
                color, prefix, spread = th.TEXT_MUTED, "✓", 1
            elif selected:
                color, prefix, spread = NEON_GREEN, f"[{i + 1}]", 2
            else:
                color, prefix, spread = th.ACCENT_CYAN, f"[{i + 1}]", 1
            label = f"{prefix} {tmpl.name[:8].upper()}"
            self._draw_glow_text(screen, label, (x, y), color, th.Fonts.mono_small, spread=spread)
            y += line_h

    def _draw_placement_roster(
        self,
        screen: pygame.Surface,
        rect: pygame.Rect,
        templates: list,
        current_ship_idx: int | None,
        ships_placed: list[str],
    ) -> None:
        inner = th.draw_panel(screen, rect, title="SHIP ROSTER", accent=th.ACCENT_PINK)
        pad = 8
        x = inner.x + pad
        y = inner.y + pad
        seg_w = max(8, min(14, (inner.w - pad * 2) // 5 - 2))
        for i, tmpl in enumerate(templates):
            placed = tmpl.ship_id in ships_placed
            selected = (i == current_ship_idx)
            color = th.ACCENT_PINK if selected else (th.TEXT_DIM if placed else th.TEXT)
            prefix = "[x]" if placed else f"[{i + 1}]"
            label = f"{prefix} {tmpl.name.upper()} ({tmpl.length})"
            screen.blit(th.Fonts.mono_small.render(label, True, color), (x, y))
            y += 14
            for s in range(tmpl.length):
                r = pygame.Rect(x + s * (seg_w + 2), y, seg_w, 7)
                seg_color = th.PANEL_BORDER if placed else tuple(tmpl.color)
                pygame.draw.rect(screen, seg_color, r)
                pygame.draw.rect(screen, th.PANEL_BORDER, r, 1)
            y += 18

    def _draw_placement_instructions(
        self,
        screen: pygame.Surface,
        rect: pygame.Rect,
        horizontal: bool,
        ships_placed: list[str],
        templates: list,
    ) -> None:
        NEON_GREEN = (0, 255, 128)
        pad = 14
        # Big progress counter — centered on the main battlefield screen
        progress = f"{len(ships_placed)} / {len(templates)} PLACED"
        prog_w = th.Fonts.big.size(progress)[0]
        prog_h = th.Fonts.big.size(progress)[1]
        px = rect.centerx - prog_w // 2
        py = rect.y + pad
        self._draw_glow_text(screen, progress, (px, py), NEON_GREEN, th.Fonts.big, spread=3)

        orient = "HORIZONTAL" if horizontal else "VERTICAL"
        lines = [
            ("1-5", "select ship"),
            ("R / RMB", "rotate"),
            ("LMB GRID", "place ship"),
            ("ESC", "quit"),
            ("ORIENT:", orient),
        ]
        lx = rect.x + pad
        ly = py + prog_h + 18
        for key, desc in lines:
            key_w = th.Fonts.body_bold.size(key)[0]
            key_h = th.Fonts.body_bold.size(key)[1]
            self._draw_glow_text(screen, key, (lx, ly), th.ACCENT_CYAN, th.Fonts.body_bold, spread=1)
            self._draw_glow_text(screen, desc, (lx + key_w + 10, ly), th.TEXT_DIM, th.Fonts.body, spread=1)
            ly += key_h + 8

    def _draw_placement_bar(self, screen, current_ship_idx, horizontal, templates, placed) -> None:
        if self.layout.bestui:
            # Instructions are already shown on the main battlefield — skip bar.
            return
        bar = self.layout.bottom_bar
        inner = th.draw_panel(screen, bar, title="PLACEMENT CONTROLS", accent=th.ACCENT_PINK)
        pad = 12
        lines = [
            "1-5: SELECT SHIP",
            "R / RIGHT-CLICK: ROTATE",
            "LEFT-CLICK GRID: PLACE",
            f"ORIENTATION: {'HORIZONTAL' if horizontal else 'VERTICAL'}",
        ]
        for i, ln in enumerate(lines):
            screen.blit(th.Fonts.mono.render(ln, True, th.TEXT_DIM),
                        (inner.x + pad + (i % 2) * 240, inner.y + 8 + (i // 2) * 18))
        progress = f"{len(placed)} / {len(templates)} PLACED"
        psurf = th.Fonts.body_bold.render(progress, True, th.ACCENT_PINK)
        screen.blit(psurf, (inner.right - psurf.get_width() - pad, inner.centery - psurf.get_height() // 2))

    def _draw_ship_preview(self, screen, origin, cursor_pos, template, horizontal, grid,
                           cell_size: int | None = None) -> None:
        ox, oy = origin
        cs = cell_size if cell_size is not None else self.layout.cell_size
        gx, gy = cursor_pos
        valid = grid.can_place_ship(template, gx, gy, horizontal)
        for i in range(template.length):
            cx, cy = (gx + i, gy) if horizontal else (gx, gy + i)
            if 0 <= cx < GRID_SIZE and 0 <= cy < GRID_SIZE:
                rect = pygame.Rect(ox + cx * cs, oy + cy * cs, cs, cs)
                ghost = pygame.Surface((cs, cs), pygame.SRCALPHA)
                color = (74, 222, 128, 90) if valid else (239, 68, 68, 90)
                ghost.fill(color)
                screen.blit(ghost, rect.topleft)
                border = th.ACCENT_GREEN if valid else th.HEALTH_RED
                pygame.draw.rect(screen, border, rect, 2)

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
        if banner_key in self._sprites:
            banner = self._sprites[banner_key]
            max_w = int(self.layout.win_w * 0.6)
            if banner.get_width() > max_w:
                ratio = max_w / banner.get_width()
                banner = pygame.transform.smoothscale(
                    banner,
                    (max_w, int(banner.get_height() * ratio)),
                )
            bx = self.layout.win_w // 2 - banner.get_width() // 2
            by = self.layout.win_h // 2 - banner.get_height() // 2 - 120
            screen.blit(banner, (bx, by))
        else:
            text = "VICTORY!" if won else "DEFEAT!"
            color = th.ACCENT_GREEN if won else th.HEALTH_RED
            surf = th.Fonts.huge.render(text, True, color)
            screen.blit(surf, (self.layout.win_w // 2 - surf.get_width() // 2,
                               self.layout.win_h // 2 - 140))

        if stats is not None:
            shots = int(stats.get("shots", 0))
            hits = int(stats.get("hits", 0))
            sunk = int(stats.get("sunk", 0))
            acc = (hits / shots * 100.0) if shots else 0.0
            lines = [
                ("SHOTS FIRED", str(shots)),
                ("HITS", str(hits)),
                ("ACCURACY", f"{acc:.1f}%"),
                ("SHIPS SUNK", str(sunk)),
            ]
            if won and gold_earned:
                lines.append(("GOLD EARNED", f"+{gold_earned}"))

            panel_w = 360
            row_h = 30
            panel_h = len(lines) * row_h + 50
            panel_x = self.layout.win_w // 2 - panel_w // 2
            panel_y = self.layout.win_h // 2 - panel_h // 2 + 20
            inner = th.draw_panel(
                screen, pygame.Rect(panel_x, panel_y, panel_w, panel_h),
                title="BATTLE STATS",
                accent=th.ACCENT_GREEN if won else th.HEALTH_RED,
            )
            for i, (label, value) in enumerate(lines):
                ly = inner.y + 12 + i * row_h
                lbl = th.Fonts.mono_small.render(label, True, th.TEXT_DIM)
                val = th.Fonts.body_bold.render(value, True, th.TEXT)
                screen.blit(lbl, (inner.x + 16, ly + 4))
                screen.blit(val, (inner.right - val.get_width() - 16, ly))

        sub = th.Fonts.body.render(
            "PRESS SPACE TO CONTINUE" if won else "PRESS SPACE TO TRY AGAIN — ESC TO QUIT",
            True, th.TEXT_DIM,
        )
        screen.blit(sub, (self.layout.win_w // 2 - sub.get_width() // 2,
                          self.layout.win_h - 60))
        pygame.display.flip()

    # ------------------------------------------------------------------
    # Rewards screen
    # ------------------------------------------------------------------

    def render_rewards(self, screen, choices, hover_index, gold_earned) -> None:
        from engine.items import RARITY_COLORS

        self._draw_background(screen, "menu_bg")

        title_surf = th.Fonts.huge.render("BATTLE REWARDS", True, th.ACCENT_GOLD)
        screen.blit(title_surf,
                    (self.layout.win_w // 2 - title_surf.get_width() // 2, 30))
        gold_text = th.Fonts.body.render(
            f"+{gold_earned} GOLD EARNED", True, th.ACCENT_GOLD,
        )
        screen.blit(gold_text,
                    (self.layout.win_w // 2 - gold_text.get_width() // 2, 80))
        sub = th.Fonts.body.render("CHOOSE ONE FREE REWARD (1-3)", True, th.TEXT_DIM)
        screen.blit(sub, (self.layout.win_w // 2 - sub.get_width() // 2, 108))

        card_w = 220
        card_h = 280
        gap = 24
        total_w = len(choices) * card_w + (len(choices) - 1) * gap
        start_x = max(20, self.layout.win_w // 2 - total_w // 2)
        cards_y = 150
        self._reward_card_rects = []
        for i, item in enumerate(choices):
            x = start_x + i * (card_w + gap)
            rect = pygame.Rect(x, cards_y, card_w, card_h)
            self._reward_card_rects.append(rect)
            rarity_color = RARITY_COLORS.get(item.rarity.value, th.TEXT_DIM)
            self._draw_card(
                screen, rect, item, rarity_color,
                hovered=(hover_index == i),
                footer_text=f"PRESS {i + 1}",
            )
        pygame.display.flip()

    def reward_card_at(self, sx, sy, num_cards):
        if not hasattr(self, "_reward_card_rects"):
            return None
        for i, rect in enumerate(self._reward_card_rects):
            if i < num_cards and rect.collidepoint(sx, sy):
                return i
        return None

    # ------------------------------------------------------------------
    # Shop screen
    # ------------------------------------------------------------------

    def render_shop(self, screen, shop_items, currency, inventory, hover_index, mouse_pos=(0, 0)) -> None:
        from engine.items import RARITY_COLORS, get_shop_price

        self._draw_background(screen, "menu_bg")

        title_surf = th.Fonts.huge.render("SHOP", True, th.ACCENT_GOLD)
        screen.blit(title_surf, (self.layout.win_w // 2 - title_surf.get_width() // 2, 24))

        header = th.Fonts.body_bold.render(
            f"GOLD {currency.gold}     DICE {currency.liars_dice}",
            True, th.ACCENT_GOLD,
        )
        screen.blit(header, (self.layout.win_w // 2 - header.get_width() // 2, 70))

        inv_text = th.Fonts.mono_small.render(
            f"INVENTORY {8 - inventory.empty_count}/8", True, th.TEXT_DIM,
        )
        screen.blit(inv_text, (self.layout.win_w // 2 - inv_text.get_width() // 2, 92))

        n = max(1, len(shop_items))
        gap = 16
        avail = self.layout.win_w - 40 - (n - 1) * gap
        card_w = min(200, max(160, avail // max(n, 1)))
        card_h = 280
        total_w = n * card_w + (n - 1) * gap
        start_x = max(20, self.layout.win_w // 2 - total_w // 2)
        cards_y = 120

        self._shop_card_rects = []
        for i, item in enumerate(shop_items):
            x = start_x + i * (card_w + gap)
            rect = pygame.Rect(x, cards_y, card_w, card_h)
            self._shop_card_rects.append(rect)
            rarity_color = RARITY_COLORS.get(item.rarity.value, th.TEXT_DIM)
            price = get_shop_price(item)
            can_afford = currency.gold >= price and inventory.has_empty_slot()
            footer_color = th.ACCENT_GOLD if can_afford else th.HEALTH_RED
            self._draw_card(
                screen, rect, item, rarity_color,
                hovered=(hover_index == i),
                footer_text=f"{price}G  [{i + 1}]",
                footer_color=footer_color,
            )

        inst = "1-4 BUY    D REROLL    RIGHT-CLICK SLOT SELL    SPACE CONTINUE"
        inst_surf = th.Fonts.mono_small.render(inst, True, th.TEXT_DIM)
        screen.blit(inst_surf, (self.layout.win_w // 2 - inst_surf.get_width() // 2,
                                cards_y + card_h + 16))

        self._draw_shop_inventory(screen, inventory, cards_y + card_h + 50)

        if hasattr(self, "_shop_inv_rects"):
            for i, rect in enumerate(self._shop_inv_rects):
                if rect.collidepoint(mouse_pos) and i < len(inventory.slots) and inventory.slots[i] is not None:
                    # Shop context — show the right-click sell value alongside item info.
                    self.draw_tooltip(
                        screen, inventory.slots[i], mouse_pos[0], mouse_pos[1],
                        show_sell_value=True,
                    )
                    break

        pygame.display.flip()

    def _draw_card(self, screen, rect, item, rarity_color, hovered, footer_text="", footer_color=None) -> None:
        if footer_color is None:
            footer_color = th.TEXT_DIM
        # Background panel + accent header
        title_color = th.ACCENT_PINK if hovered else rarity_color
        inner = th.draw_panel(screen, rect, title=item.name.upper(), accent=title_color)

        # Icon centered top
        icon_key = _icon_key_for(item)
        icon = self._sprites.get(f"{icon_key}_lg") if icon_key else None
        icon_size = 80
        icon_y = inner.y + 12
        if icon is not None:
            scaled = pygame.transform.smoothscale(icon, (icon_size, icon_size))
            screen.blit(scaled, (inner.centerx - icon_size // 2, icon_y))
        else:
            r = pygame.Rect(inner.centerx - icon_size // 2, icon_y, icon_size, icon_size)
            pygame.draw.rect(screen, th.PANEL_BG_DARK, r)
            pygame.draw.rect(screen, rarity_color, r, 2)

        # Rarity text
        rar = th.Fonts.mono_small.render(item.rarity.value.upper(), True, rarity_color)
        screen.blit(rar, (inner.centerx - rar.get_width() // 2, icon_y + icon_size + 6))

        # Description (wrapped)
        font = th.Fonts.mono_small
        words = item.description.split()
        lines: list[str] = []
        cur = ""
        for w in words:
            trial = (cur + " " + w).strip()
            if font.size(trial)[0] <= inner.w - 16:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        desc_y = icon_y + icon_size + 24
        for i, ln in enumerate(lines[:5]):
            t = font.render(ln, True, th.TEXT_DIM)
            screen.blit(t, (inner.centerx - t.get_width() // 2, desc_y + i * 14))

        # Footer
        if footer_text:
            f = th.Fonts.body_bold.render(footer_text, True, footer_color)
            screen.blit(f, (inner.centerx - f.get_width() // 2, inner.bottom - f.get_height() - 8))

    def _draw_shop_inventory(self, screen, inventory, y) -> None:
        ox = self.layout.win_w // 2 - 160
        screen.blit(th.Fonts.mono_small.render("YOUR INVENTORY", True, th.TEXT_DIM), (ox, y))
        y += 18
        slot_size = 32
        gap = 4
        self._shop_inv_rects = []
        for i, slot in enumerate(inventory.slots):
            rx = ox + i * (slot_size + gap)
            rect = pygame.Rect(rx, y, slot_size, slot_size)
            self._shop_inv_rects.append(rect)
            self._draw_item_slot(screen, rect, slot, None)

    def shop_card_at(self, sx, sy, num_cards):
        if not hasattr(self, "_shop_card_rects"):
            return None
        for i, rect in enumerate(self._shop_card_rects):
            if i < num_cards and rect.collidepoint(sx, sy):
                return i
        return None

    # ------------------------------------------------------------------
    # Tooltip
    # ------------------------------------------------------------------

    def draw_tooltip(
        self,
        screen: pygame.Surface,
        item,
        mx: int,
        my: int,
        show_sell_value: bool = False,
    ) -> None:
        from engine.items import RARITY_COLORS, get_shop_price

        if item is None:
            return
        rarity_color = RARITY_COLORS.get(item.rarity.value, th.TEXT_DIM)
        lines = [
            (item.name, rarity_color),
            (item.rarity.value.upper(), rarity_color),
            (item.description, th.TEXT_DIM),
        ]
        if item.uses > 0:
            lines.append((f"Uses: {item.uses}", th.TEXT_DIM))
        elif item.uses == -1:
            lines.append(("Unlimited uses", th.TEXT_DIM))
        if show_sell_value:
            # Mirrors SellAction: half of the buy price, floored to 1g.
            sale = max(1, get_shop_price(item) // 2)
            lines.append((f"Sell: {sale}g  (right-click)", th.ACCENT_GOLD))

        line_h = 16
        pad = 8
        max_w = 0
        rendered = []
        for text, color in lines:
            surf = th.Fonts.mono_small.render(text, True, color)
            rendered.append(surf)
            max_w = max(max_w, surf.get_width())
        tip_w = max_w + pad * 2
        tip_h = len(rendered) * line_h + pad * 2

        tx = mx + 12
        ty = my - tip_h - 4
        if tx + tip_w > self.layout.win_w:
            tx = mx - tip_w - 4
        if ty < 0:
            ty = my + 20

        bg_rect = pygame.Rect(tx, ty, tip_w, tip_h)
        pygame.draw.rect(screen, th.PANEL_BG_DARK, bg_rect)
        pygame.draw.rect(screen, rarity_color, bg_rect, 1)
        pygame.draw.rect(screen, rarity_color, pygame.Rect(tx, ty, tip_w, 2))
        for i, surf in enumerate(rendered):
            screen.blit(surf, (tx + pad, ty + pad + i * line_h))
