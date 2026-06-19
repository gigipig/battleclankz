"""IRL background layout — places the battle UI inside the photo backdrop
``assets/ui/irl-megabackground-cropped.png``.

The photo is portrait (2043×2826) and shows two regions where boards live:
* a near-rectangular CRT-style area at the top (the radar / enemy waters)
* a trapezoidal panel near the bottom (the local fleet board), foreshortened
  by camera angle so its bottom edge is wider than its top.

Coordinates here are in image pixels; everything else (radar rect, local
quad, perspective coefficients, click hit-testing) is derived from these.
The geometry scales linearly with the rendered image size so the regions
keep registering with the photo at any window scale.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pygame
from PIL import Image


# Toggle the photo backdrop on/off. When False, layout falls back to the
# original sci-fi command deck rendering.
ENABLED = False


# Path to the backdrop, plus its native dimensions.
BG_PATH = "assets/ui/irl-megabackground-cropped.png"
IMG_W = 2043
IMG_H = 2826
ASPECT = IMG_W / IMG_H  # ~0.7228 (portrait)


# Default window dimensions when the IRL backdrop is active. The window
# splits into: photo (left), vertical sidebar (right), action bar (bottom).
# Sized to fit comfortably on 1080p with room for the OS taskbar; the
# auto-sizer in BattleRenderer.init_display further shrinks these on
# smaller displays. Resizable in both directions.
DEFAULT_WIN_W = 1100
DEFAULT_WIN_H = 940

# Min size keeps the sidebar legible and the photo readable. Set low
# enough to be usable on 1366×768 laptops after taskbar reservations.
MIN_WIN_W = 760
MIN_WIN_H = 640

# Margin reserved for OS chrome (titlebar, taskbar, dock) when auto-sizing
# the window down to fit the user's display.
SCREEN_MARGIN_W = 80
SCREEN_MARGIN_H = 120


def fit_to_display(screen_w: int, screen_h: int) -> tuple[int, int]:
    """Clamp the preferred default window size so it fits on the given
    display, leaving room for OS chrome. Returns the size to actually use.
    """
    max_w = max(MIN_WIN_W, screen_w - SCREEN_MARGIN_W)
    max_h = max(MIN_WIN_H, screen_h - SCREEN_MARGIN_H)
    return min(DEFAULT_WIN_W, max_w), min(DEFAULT_WIN_H, max_h)


# Radar (enemy) region in image pixels — measured corners then averaged
# to a clean rectangle since the CRT itself is upright in the photo.
_RADAR_TL = (294, 386)
_RADAR_TR = (1800, 386)
_RADAR_BL = (455, 1519)
_RADAR_BR = (1631, 1508)

# Average to a symmetric rectangle (per user instructions).
_R_TOP = (_RADAR_TL[1] + _RADAR_TR[1]) // 2
_R_BOT = (_RADAR_BL[1] + _RADAR_BR[1]) // 2
_R_LEFT = (_RADAR_TL[0] + _RADAR_BL[0]) // 2
_R_RIGHT = (_RADAR_TR[0] + _RADAR_BR[0]) // 2

RADAR_RECT_IMG = pygame.Rect(_R_LEFT, _R_TOP, _R_RIGHT - _R_LEFT, _R_BOT - _R_TOP)

# Local board (your fleet) — kept as a quadrilateral. Camera angle gives
# the bottom edge a wider span than the top edge; the trapezoid mirrors that.
LOCAL_QUAD_IMG = (
    (297, 1720),   # TL
    (1817, 1708),  # TR
    (2017, 2442),  # BR
    (52, 2487),    # BL
)


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class IrlGeometry:
    """All IRL-derived rects/quads at a given window size."""
    win_w: int
    win_h: int

    # Where the photo is blitted (matches the window when the window aspect
    # matches the image; otherwise letterboxed and centred).
    photo_rect: pygame.Rect
    photo_scale: float  # win px per image px

    # Radar (rectangular) region in window coords.
    radar_rect: pygame.Rect

    # Local board (trapezoid) corners in window coords, TL→TR→BR→BL.
    local_quad: tuple[
        tuple[int, int], tuple[int, int], tuple[int, int], tuple[int, int]
    ]
    local_bbox: pygame.Rect  # axis-aligned bounding box of the quad

    # Off-screen surface size used for the local board (rectangular). The
    # rendered surface is then perspective-warped into local_quad.
    local_src_size: int  # square side length in pixels

    # PIL perspective coefficients mapping (output px, in local_bbox-local
    # coords) -> (input px, in the local_src_size×local_src_size source).
    local_warp_coeffs: tuple[
        float, float, float, float, float, float, float, float
    ]


def compute_irl_geometry(win_w: int, win_h: int) -> IrlGeometry:
    """Return all IRL geometry for the given window size."""
    win_w = max(MIN_WIN_W, win_w)
    win_h = max(MIN_WIN_H, win_h)

    sidebar_w = _sidebar_width(win_w)

    # The photo lives in the LEFT region (window width minus sidebar +
    # margins). Aspect-fit so the photo never distorts; letterbox is
    # absorbed symmetrically inside the photo region.
    photo_max_w = max(200, win_w - sidebar_w - EDGE_INSET * 2 - SIDEBAR_GAP)
    photo_max_h = win_h  # photo extends full height; action bar overlays bottom
    scale = min(photo_max_w / IMG_W, photo_max_h / IMG_H)
    pw = int(round(IMG_W * scale))
    ph = int(round(IMG_H * scale))
    px = EDGE_INSET + (photo_max_w - pw) // 2
    py = (win_h - ph) // 2
    photo_rect = pygame.Rect(px, py, pw, ph)

    def img_to_win(p: tuple[float, float]) -> tuple[int, int]:
        return (int(round(p[0] * scale)) + px, int(round(p[1] * scale)) + py)

    # Radar
    rr = RADAR_RECT_IMG
    rad_tl = img_to_win((rr.x, rr.y))
    rad_br = img_to_win((rr.x + rr.w, rr.y + rr.h))
    radar_rect = pygame.Rect(rad_tl[0], rad_tl[1],
                             rad_br[0] - rad_tl[0], rad_br[1] - rad_tl[1])

    # Local trapezoid
    local_quad = tuple(img_to_win(p) for p in LOCAL_QUAD_IMG)
    xs = [p[0] for p in local_quad]
    ys = [p[1] for p in local_quad]
    local_bbox = pygame.Rect(min(xs), min(ys),
                             max(xs) - min(xs), max(ys) - min(ys))

    # Source surface side: pick a comfortable resolution proportional to the
    # widest edge of the trapezoid so we don't over- or under-sample.
    longest = max(local_bbox.w, local_bbox.h)
    local_src_size = max(200, int(longest * 1.05))

    # Coefficients map (output → input). Output is in bbox-local coords.
    src_corners = (
        (0, 0),
        (local_src_size, 0),
        (local_src_size, local_src_size),
        (0, local_src_size),
    )
    dst_corners = tuple(
        (p[0] - local_bbox.x, p[1] - local_bbox.y) for p in local_quad
    )
    coeffs = _find_perspective_coeffs(src_corners, dst_corners)

    return IrlGeometry(
        win_w=win_w,
        win_h=win_h,
        photo_rect=photo_rect,
        photo_scale=scale,
        radar_rect=radar_rect,
        local_quad=local_quad,
        local_bbox=local_bbox,
        local_src_size=local_src_size,
        local_warp_coeffs=coeffs,
    )


# ---------------------------------------------------------------------------
# Window chrome layout
#
# The IRL window splits into three regions:
#   * left    — the photo backdrop with the radar (rectangle) at top and the
#               local board (perspective-warped trapezoid) at bottom
#   * right   — the original sidebar, in its original order:
#                 TURN → NPC → POWER-UPS → INVENTORY → WEAPON → LOG
#   * bottom  — the action bar, full width
#
# All floating panels sit ``EDGE_INSET`` px in from the window border per
# the user spec ("floating a little (~5) inwards onto the image").
# ---------------------------------------------------------------------------

EDGE_INSET = 5
SIDEBAR_GAP = 8     # gap between photo region and sidebar column
PANEL_GAP_Y = 6     # vertical gap between stacked sidebar panels
ACTION_BAR_H = 88

SIDEBAR_W_MIN = 270
SIDEBAR_W_MAX = 360
SIDEBAR_W_FRAC = 0.28

# Sidebar weights mirror the original landscape layout so the visual
# hierarchy (TURN tall, NPC tallest, etc.) stays consistent.
_SIDEBAR_WEIGHTS = (0.12, 0.24, 0.16, 0.20, 0.12, 0.16)


def _sidebar_width(win_w: int) -> int:
    """Sidebar column width clamped to a sensible range."""
    return max(SIDEBAR_W_MIN, min(SIDEBAR_W_MAX, int(win_w * SIDEBAR_W_FRAC)))


def compute_irl_panels(geom: IrlGeometry):
    """Compute placements for the right sidebar (6 panels in original order)
    plus the bottom action bar.

    Returns a dict of pygame.Rects keyed by panel name.
    """
    win_w = geom.win_w
    win_h = geom.win_h
    sidebar_w = _sidebar_width(win_w)

    # Action bar: pinned to the bottom, full window width.
    action_bar = pygame.Rect(
        EDGE_INSET,
        win_h - ACTION_BAR_H - EDGE_INSET,
        win_w - EDGE_INSET * 2,
        ACTION_BAR_H,
    )

    # Sidebar column on the right, above the action bar.
    sidebar_x = win_w - sidebar_w - EDGE_INSET
    sidebar_y = EDGE_INSET
    sidebar_h = action_bar.y - EDGE_INSET - sidebar_y

    available = max(60 * len(_SIDEBAR_WEIGHTS),
                    sidebar_h - PANEL_GAP_Y * (len(_SIDEBAR_WEIGHTS) - 1))
    heights = [max(60, int(available * w)) for w in _SIDEBAR_WEIGHTS]
    overflow = sum(heights) - available
    if overflow > 0:
        heights[-1] = max(60, heights[-1] - overflow)

    cy = sidebar_y
    panels = []
    for h in heights:
        panels.append(pygame.Rect(sidebar_x, cy, sidebar_w, h))
        cy += h + PANEL_GAP_Y
    turn_panel, npc_panel, powerups_panel, inventory_panel, weapon_panel, log_panel = panels

    # Action bar internal split (matches original landscape layout).
    BUTTON_AREA_W = max(380, int(action_bar.w * 0.36))
    BUTTON_GAP = 8
    info_w = action_bar.w - BUTTON_AREA_W - 8
    seg_w = info_w // 4
    bx = action_bar.x
    by = action_bar.y
    bh = action_bar.h
    command_panel = pygame.Rect(bx, by, seg_w, bh)
    health_panel = pygame.Rect(bx + seg_w, by, seg_w, bh)
    shields_panel = pygame.Rect(bx + seg_w * 2, by, seg_w, bh)
    status_panel = pygame.Rect(bx + seg_w * 3, by, seg_w, bh)
    btn_x = action_bar.x + action_bar.w - BUTTON_AREA_W
    btn_w = (BUTTON_AREA_W - BUTTON_GAP * 3) // 4
    btn_h = bh - 16
    btn_y = by + 8
    button_end_turn = pygame.Rect(btn_x, btn_y, btn_w, btn_h)
    button_powerup = pygame.Rect(btn_x + (btn_w + BUTTON_GAP), btn_y, btn_w, btn_h)
    button_retreat = pygame.Rect(btn_x + (btn_w + BUTTON_GAP) * 2, btn_y, btn_w, btn_h)
    button_options = pygame.Rect(btn_x + (btn_w + BUTTON_GAP) * 3, btn_y, btn_w, btn_h)

    return {
        "turn_panel": turn_panel,
        "npc_panel": npc_panel,
        "powerups_panel": powerups_panel,
        "inventory_panel": inventory_panel,
        "weapon_panel": weapon_panel,
        "log_panel": log_panel,
        "action_bar": action_bar,
        "command_panel": command_panel,
        "health_panel": health_panel,
        "shields_panel": shields_panel,
        "status_panel": status_panel,
        "button_end_turn": button_end_turn,
        "button_powerup": button_powerup,
        "button_retreat": button_retreat,
        "button_options": button_options,
    }


def compute_irl_grid_origin(radar_rect: pygame.Rect, grid_size: int):
    """Pick a cell size + grid origin for the radar so the 10×10 fits with
    label gutters on top and left. Returns (cell_size, origin_xy).
    """
    LABEL_PAD = 18
    PAD = 6
    avail_w = radar_rect.w - PAD * 2 - LABEL_PAD
    avail_h = radar_rect.h - PAD * 2 - LABEL_PAD
    cell_size = max(20, min(avail_w, avail_h) // grid_size)
    grid_px = cell_size * grid_size
    ox = radar_rect.x + PAD + LABEL_PAD + (avail_w - grid_px) // 2
    oy = radar_rect.y + PAD + LABEL_PAD + (avail_h - grid_px) // 2
    return cell_size, (ox, oy)


# ---------------------------------------------------------------------------
# Perspective math
# ---------------------------------------------------------------------------

def _find_perspective_coeffs(src_corners, dst_corners):
    """Solve for the 8 PIL perspective coefficients.

    For each output pixel (x, y), PIL samples the input image at:
        in_x = (a*x + b*y + c) / (g*x + h*y + 1)
        in_y = (d*x + e*y + f) / (g*x + h*y + 1)

    `src_corners` = the input image's 4 corners (the source).
    `dst_corners` = where those corners should land in output space.
    """
    matrix = []
    for s, t in zip(src_corners, dst_corners):
        matrix.append([t[0], t[1], 1, 0, 0, 0, -s[0] * t[0], -s[0] * t[1]])
        matrix.append([0, 0, 0, t[0], t[1], 1, -s[1] * t[0], -s[1] * t[1]])
    A = np.array(matrix, dtype=float)
    B = np.array(src_corners, dtype=float).reshape(8)
    coeffs = np.linalg.solve(A, B)
    return tuple(coeffs.tolist())


def warp_point(coeffs, x: float, y: float) -> tuple[float, float]:
    """Apply the same coeffs we hand to PIL — useful for inverse mouse mapping.

    Given (x, y) in the OUTPUT (warped) space, returns the corresponding
    point in the INPUT (rectangular) space.
    """
    a, b, c, d, e, f, g, h = coeffs
    denom = g * x + h * y + 1.0
    if abs(denom) < 1e-9:
        return (-1.0, -1.0)
    return ((a * x + b * y + c) / denom, (d * x + e * y + f) / denom)


def point_in_quad(quad, x: float, y: float) -> bool:
    """True iff (x, y) lies inside the convex quad (TL, TR, BR, BL)."""
    n = len(quad)
    sign = 0
    for i in range(n):
        x0, y0 = quad[i]
        x1, y1 = quad[(i + 1) % n]
        cross = (x1 - x0) * (y - y0) - (y1 - y0) * (x - x0)
        if cross == 0:
            continue
        s = 1 if cross > 0 else -1
        if sign == 0:
            sign = s
        elif sign != s:
            return False
    return True


# ---------------------------------------------------------------------------
# Surface warp via PIL
# ---------------------------------------------------------------------------

def warp_surface_to_quad(
    src_surface: pygame.Surface,
    geom: IrlGeometry,
) -> pygame.Surface:
    """Perspective-warp a square source surface into the local trapezoid.

    Returns a pygame surface sized to ``geom.local_bbox``; blit at
    ``geom.local_bbox.topleft`` to place it correctly in the window.
    """
    raw = pygame.image.tostring(src_surface, "RGBA")
    w, h = src_surface.get_size()
    pil = Image.frombytes("RGBA", (w, h), raw)

    out_w = geom.local_bbox.w
    out_h = geom.local_bbox.h
    warped = pil.transform(
        (out_w, out_h),
        Image.PERSPECTIVE,
        geom.local_warp_coeffs,
        Image.BILINEAR,
    )
    data = warped.tobytes()
    return pygame.image.fromstring(data, (out_w, out_h), "RGBA").convert_alpha()


# ---------------------------------------------------------------------------
# Click hit-testing
# ---------------------------------------------------------------------------

def screen_to_local_grid(
    sx: int,
    sy: int,
    geom: IrlGeometry,
    grid_size: int,
) -> tuple[int, int] | None:
    """Convert a window-space mouse position to (col, row) on the local
    (trapezoid-warped) board. Returns None if the click is outside the quad.
    """
    if not point_in_quad(geom.local_quad, sx, sy):
        return None
    # Mouse in bbox-local coords
    mx = sx - geom.local_bbox.x
    my = sy - geom.local_bbox.y
    src_x, src_y = warp_point(geom.local_warp_coeffs, mx, my)
    cell = geom.local_src_size / grid_size
    col = int(src_x // cell)
    row = int(src_y // cell)
    if 0 <= col < grid_size and 0 <= row < grid_size:
        return col, row
    return None


# ---------------------------------------------------------------------------
# Photo loader
# ---------------------------------------------------------------------------

def load_photo(win_w: int, win_h: int) -> pygame.Surface | None:
    """Load and scale the backdrop. Returns None if the file is missing."""
    if not Path(BG_PATH).exists():
        return None
    try:
        raw = pygame.image.load(BG_PATH).convert_alpha()
    except Exception:
        return None
    geom = compute_irl_geometry(win_w, win_h)
    scaled = pygame.transform.smoothscale(raw, (geom.photo_rect.w, geom.photo_rect.h))
    # If photo doesn't cover the window (letterbox), wrap onto a window-sized
    # surface filled with deep background.
    if geom.photo_rect.size == (win_w, win_h):
        return scaled
    canvas = pygame.Surface((win_w, win_h)).convert()
    canvas.fill((6, 9, 24))
    canvas.blit(scaled, geom.photo_rect.topleft)
    return canvas
