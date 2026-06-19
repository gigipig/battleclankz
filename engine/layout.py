"""Resolution-independent battle-screen layout.

`compute_layout(win_w, win_h)` is a pure function — given a viewport size
it returns rects for every UI region. Both grids stay square at any size;
the right column scales between min/max widths; the bottom action bar is
fixed-height. Re-call on VIDEORESIZE to reflow.
"""

from __future__ import annotations

from dataclasses import dataclass
import pygame

from engine.grid import GRID_SIZE
from engine import irl_layout
from engine import bestui_layout


# Sizing constants — tuned to keep the design-template proportions.
MIN_WIN_W = 1024
MIN_WIN_H = 720

OUTER_PAD = 12
GRID_GAP = 12              # vertical gap between the two grids
COL_GAP = 12               # gap between left grid column and right side panels
PANEL_GAP = 8              # gap between stacked side panels
BOTTOM_BAR_H = 96
GRID_LABEL_PAD = 22        # space inside each grid panel for column letters / row numbers

SIDE_PANEL_MIN_W = 280
SIDE_PANEL_MAX_W = 360


@dataclass
class Layout:
    """All UI rects for the battle screen at a given window size."""
    win_w: int
    win_h: int
    cell_size: int

    # Grid panels (full panel including header + label gutters)
    enemy_panel: pygame.Rect
    own_panel: pygame.Rect

    # Inside the panel, where the actual 10x10 grid origin sits (top-left cell)
    enemy_origin: tuple[int, int]
    own_origin: tuple[int, int]

    # Right column panels
    turn_panel: pygame.Rect
    npc_panel: pygame.Rect
    powerups_panel: pygame.Rect
    inventory_panel: pygame.Rect
    weapon_panel: pygame.Rect
    log_panel: pygame.Rect

    # Bottom action bar
    bottom_bar: pygame.Rect
    command_panel: pygame.Rect
    health_panel: pygame.Rect
    shields_panel: pygame.Rect
    status_panel: pygame.Rect
    button_end_turn: pygame.Rect
    button_powerup: pygame.Rect
    button_retreat: pygame.Rect
    button_options: pygame.Rect

    # IRL backdrop geometry (None when the photo background is disabled).
    irl: "irl_layout.IrlGeometry | None" = None

    # bestui mode — separate cell sizes per grid when the two grids differ.
    # 0 means "fall back to cell_size". Set by _compute_layout_bestui.
    enemy_cell_size: int = 0
    own_cell_size: int = 0
    bestui: bool = False


def compute_layout(win_w: int, win_h: int) -> Layout:
    """Compute the full battle-screen layout for the given viewport size."""
    if bestui_layout.ENABLED:
        return _compute_layout_bestui(win_w, win_h)
    if irl_layout.ENABLED:
        return _compute_layout_irl(win_w, win_h)
    win_w = max(win_w, MIN_WIN_W)
    win_h = max(win_h, MIN_WIN_H)

    # ---- Bottom bar reserves fixed vertical space ----
    bottom_bar = pygame.Rect(
        OUTER_PAD,
        win_h - BOTTOM_BAR_H - OUTER_PAD,
        win_w - 2 * OUTER_PAD,
        BOTTOM_BAR_H,
    )

    # ---- Available area above the bottom bar ----
    body_y = OUTER_PAD
    body_h = bottom_bar.y - body_y - OUTER_PAD

    # ---- Right column width (clamped) ----
    side_w = max(SIDE_PANEL_MIN_W, min(SIDE_PANEL_MAX_W, int((win_w - 2 * OUTER_PAD) * 0.30)))
    left_w = win_w - 2 * OUTER_PAD - side_w - COL_GAP

    # ---- Two stacked grid panels ----
    panel_h = (body_h - GRID_GAP) // 2
    # Square grid area inside each panel: width = panel_w - 2*PAD, height = panel_h - HEADER - LABEL_PAD
    # Cell size is constrained by the smaller of (width-budget, height-budget).
    PANEL_PAD = 6
    HEADER_H = 22  # mirrors theme.HEADER_HEIGHT
    grid_w_budget = left_w - PANEL_PAD * 2 - GRID_LABEL_PAD
    grid_h_budget = panel_h - HEADER_H - PANEL_PAD * 2 - GRID_LABEL_PAD
    grid_px_max = min(grid_w_budget, grid_h_budget)
    cell_size = max(20, grid_px_max // GRID_SIZE)
    grid_px = cell_size * GRID_SIZE

    # Center the square grid within its panel.
    enemy_panel = pygame.Rect(OUTER_PAD, body_y, left_w, panel_h)
    own_panel = pygame.Rect(OUTER_PAD, body_y + panel_h + GRID_GAP, left_w, panel_h)

    def origin_in(panel: pygame.Rect) -> tuple[int, int]:
        # Inside the panel: header at top, then label gutter (top + left), then grid.
        avail_w = panel.w - PANEL_PAD * 2 - GRID_LABEL_PAD
        avail_h = panel.h - HEADER_H - PANEL_PAD * 2 - GRID_LABEL_PAD
        ox = panel.x + PANEL_PAD + GRID_LABEL_PAD + (avail_w - grid_px) // 2
        oy = panel.y + HEADER_H + PANEL_PAD + GRID_LABEL_PAD + (avail_h - grid_px) // 2
        return ox, oy

    enemy_origin = origin_in(enemy_panel)
    own_origin = origin_in(own_panel)

    # ---- Right column: stack of panels ----
    side_x = OUTER_PAD + left_w + COL_GAP
    side_y = body_y

    # Heights chosen to evoke the mockup. They sum to body_h with PANEL_GAPs.
    # Distribution: turn (12%), npc (24%), powerups (16%), inventory (20%),
    # weapon (12%), log (16%) — adjust if body_h shrinks.
    weights = [0.12, 0.24, 0.16, 0.20, 0.12, 0.16]
    available = body_h - PANEL_GAP * (len(weights) - 1)
    heights = [max(60, int(available * w)) for w in weights]
    # Normalize: ensure sum doesn't overshoot
    overflow = sum(heights) - available
    if overflow > 0:
        heights[-1] = max(60, heights[-1] - overflow)

    cy = side_y
    rects: list[pygame.Rect] = []
    for h in heights:
        rects.append(pygame.Rect(side_x, cy, side_w, h))
        cy += h + PANEL_GAP

    turn_panel, npc_panel, powerups_panel, inventory_panel, weapon_panel, log_panel = rects

    # ---- Bottom bar internal divisions ----
    # Layout: COMMAND CONSOLE | HEALTH | SHIELDS | STATUS | [4 buttons]
    # Buttons together take ~40% of bar width; the rest is split among 4 segments.
    BUTTON_AREA_W = max(380, int(bottom_bar.w * 0.36))
    BUTTON_GAP = 8
    info_w = bottom_bar.w - BUTTON_AREA_W - 8
    seg_w = info_w // 4
    bx = bottom_bar.x
    by = bottom_bar.y
    bh = bottom_bar.h

    command_panel = pygame.Rect(bx, by, seg_w, bh)
    health_panel = pygame.Rect(bx + seg_w, by, seg_w, bh)
    shields_panel = pygame.Rect(bx + seg_w * 2, by, seg_w, bh)
    status_panel = pygame.Rect(bx + seg_w * 3, by, seg_w, bh)

    btn_x = bottom_bar.x + bottom_bar.w - BUTTON_AREA_W
    btn_w = (BUTTON_AREA_W - BUTTON_GAP * 3) // 4
    btn_h = bh - 16
    btn_y = by + 8
    button_end_turn = pygame.Rect(btn_x, btn_y, btn_w, btn_h)
    button_powerup = pygame.Rect(btn_x + (btn_w + BUTTON_GAP), btn_y, btn_w, btn_h)
    button_retreat = pygame.Rect(btn_x + (btn_w + BUTTON_GAP) * 2, btn_y, btn_w, btn_h)
    button_options = pygame.Rect(btn_x + (btn_w + BUTTON_GAP) * 3, btn_y, btn_w, btn_h)

    return Layout(
        win_w=win_w,
        win_h=win_h,
        cell_size=cell_size,
        enemy_panel=enemy_panel,
        own_panel=own_panel,
        enemy_origin=enemy_origin,
        own_origin=own_origin,
        turn_panel=turn_panel,
        npc_panel=npc_panel,
        powerups_panel=powerups_panel,
        inventory_panel=inventory_panel,
        weapon_panel=weapon_panel,
        log_panel=log_panel,
        bottom_bar=bottom_bar,
        command_panel=command_panel,
        health_panel=health_panel,
        shields_panel=shields_panel,
        status_panel=status_panel,
        button_end_turn=button_end_turn,
        button_powerup=button_powerup,
        button_retreat=button_retreat,
        button_options=button_options,
        irl=None,
    )


def _compute_layout_irl(win_w: int, win_h: int) -> Layout:
    """Layout when the IRL backdrop is active.

    Boards live in image-derived regions (radar = rectangle, local = trapezoid).
    The original right-column sidebar collapses into top + bottom horizontal
    strips that float ~5 px inside the window edges, overlaying the photo's
    "negative space" (panel area above the radar, keyboard area below).
    """
    win_w = max(irl_layout.MIN_WIN_W, win_w)
    win_h = max(irl_layout.MIN_WIN_H, win_h)

    geom = irl_layout.compute_irl_geometry(win_w, win_h)
    panels = irl_layout.compute_irl_panels(geom)
    cell_size, enemy_origin = irl_layout.compute_irl_grid_origin(
        geom.radar_rect, GRID_SIZE,
    )

    # Local board "panel" = the trapezoid bounding box. The actual draw uses
    # the perspective warp inside this bbox. own_origin is unused for
    # rendering (the warp owns it) but kept for fallback hit-testing.
    own_panel = geom.local_bbox.copy()
    own_origin = (geom.local_bbox.x, geom.local_bbox.y)

    return Layout(
        win_w=win_w,
        win_h=win_h,
        cell_size=cell_size,
        enemy_panel=geom.radar_rect.copy(),
        own_panel=own_panel,
        enemy_origin=enemy_origin,
        own_origin=own_origin,
        turn_panel=panels["turn_panel"],
        npc_panel=panels["npc_panel"],
        powerups_panel=panels["powerups_panel"],
        inventory_panel=panels["inventory_panel"],
        weapon_panel=panels["weapon_panel"],
        log_panel=panels["log_panel"],
        bottom_bar=panels["action_bar"],
        command_panel=panels["command_panel"],
        health_panel=panels["health_panel"],
        shields_panel=panels["shields_panel"],
        status_panel=panels["status_panel"],
        button_end_turn=panels["button_end_turn"],
        button_powerup=panels["button_powerup"],
        button_retreat=panels["button_retreat"],
        button_options=panels["button_options"],
        irl=geom,
    )


def _compute_layout_bestui(win_w: int, win_h: int) -> Layout:
    """Layout driven by ui_regions.json + bestui2.png.

    Each named region becomes one or more Layout panel rects. The two grids
    use separate cell sizes because 'Main Battlefield' is much larger than
    'Your Battlefield'.
    """
    win_w = max(bestui_layout.NATIVE_W, win_w)
    win_h = max(bestui_layout.NATIVE_H, win_h)

    R = bestui_layout.compute_rects(win_w, win_h)

    # Helper: fit a 10×10 grid (with 14px label gutter) into a rect.
    LABEL_GUTTER = 14
    def _grid_fit(panel: pygame.Rect) -> tuple[int, tuple[int, int]]:
        avail_w = panel.w - LABEL_GUTTER
        avail_h = panel.h - LABEL_GUTTER
        cs = max(10, min(avail_w, avail_h) // GRID_SIZE)
        grid_px = cs * GRID_SIZE
        ox = panel.x + LABEL_GUTTER + (avail_w - grid_px) // 2
        oy = panel.y + LABEL_GUTTER + (avail_h - grid_px) // 2
        return cs, (ox, oy)

    enemy_panel = R["Main Battlefield"]
    own_panel   = R["Your Battlefield"]

    enemy_cs, enemy_origin = _grid_fit(enemy_panel)
    own_cs,   own_origin   = _grid_fit(own_panel)

    # Use the enemy (larger) cell size as the canonical cell_size so
    # effects and weapon shots land on the correct tiles.
    cell_size = enemy_cs

    # --- Right-column panels ---
    npc_panel = R["Opponent Information"]
    log_panel = R["Activity Log"]
    turn_panel = R["Player Icon"]

    # --- health region → health + shields (split left/right) ---
    h_rect = R["health"]
    half_w = h_rect.w // 2
    health_panel  = pygame.Rect(h_rect.x,          h_rect.y, half_w,           h_rect.h)
    shields_panel = pygame.Rect(h_rect.x + half_w, h_rect.y, h_rect.w - half_w, h_rect.h)

    # --- Weapons region → powerups / inventory / weapon / command+buttons ---
    w_rect = R["Weapons"]
    pw_h   = 32   # powerups strip
    inv_h  = 58   # inventory slots
    wep_h  = 28   # selected weapon display
    btn_h  = w_rect.h - pw_h - inv_h - wep_h  # remainder → command + buttons

    powerups_panel  = pygame.Rect(w_rect.x, w_rect.y,                   w_rect.w, pw_h)
    inventory_panel = pygame.Rect(w_rect.x, w_rect.y + pw_h,            w_rect.w, inv_h)
    weapon_panel    = pygame.Rect(w_rect.x, w_rect.y + pw_h + inv_h,    w_rect.w, wep_h)

    bar_y = w_rect.y + pw_h + inv_h + wep_h
    bar_h = max(btn_h, 22)
    bottom_bar    = pygame.Rect(w_rect.x, bar_y, w_rect.w, bar_h)
    cmd_w         = w_rect.w * 2 // 5
    command_panel = pygame.Rect(w_rect.x, bar_y, cmd_w, bar_h)
    status_panel  = pygame.Rect(-400, -400, 100, 40)  # hidden — not shown in bestui

    # Buttons: 4 equal-width buttons in the remaining width
    btn_area_x = w_rect.x + cmd_w + 4
    btn_area_w = w_rect.w - cmd_w - 4
    btn_gap    = 3
    btn_w      = (btn_area_w - btn_gap * 3) // 4
    btn_y_off  = (bar_h - min(bar_h, 20)) // 2
    def _btn(i: int) -> pygame.Rect:
        return pygame.Rect(
            btn_area_x + i * (btn_w + btn_gap),
            bar_y + btn_y_off,
            btn_w,
            min(bar_h, 20),
        )
    button_end_turn = _btn(0)
    button_powerup  = _btn(1)
    button_retreat  = _btn(2)
    button_options  = _btn(3)

    return Layout(
        win_w=win_w,
        win_h=win_h,
        cell_size=cell_size,
        enemy_panel=enemy_panel,
        own_panel=own_panel,
        enemy_origin=enemy_origin,
        own_origin=own_origin,
        turn_panel=turn_panel,
        npc_panel=npc_panel,
        powerups_panel=powerups_panel,
        inventory_panel=inventory_panel,
        weapon_panel=weapon_panel,
        log_panel=log_panel,
        bottom_bar=bottom_bar,
        command_panel=command_panel,
        health_panel=health_panel,
        shields_panel=shields_panel,
        status_panel=status_panel,
        button_end_turn=button_end_turn,
        button_powerup=button_powerup,
        button_retreat=button_retreat,
        button_options=button_options,
        irl=None,
        enemy_cell_size=enemy_cs,
        own_cell_size=own_cs,
        bestui=True,
    )
