"""Visual theme — palette, fonts, and panel chrome helpers.

Single source of truth for the design-template look (deep-navy command deck
with magenta/cyan accents). Every renderer should read colors from here so
that a palette change propagates everywhere.
"""

from __future__ import annotations

import glob as _glob
import os
import pygame

# ---------------------------------------------------------------------------
# Palette
# ---------------------------------------------------------------------------

BG_DEEP = (10, 14, 35)
BG_DEEPER = (6, 9, 24)

PANEL_BG = (18, 26, 56)
PANEL_BG_DARK = (12, 18, 42)
PANEL_BORDER = (60, 80, 130)
PANEL_BORDER_DIM = (38, 52, 92)

ACCENT_PINK = (236, 72, 153)
ACCENT_PINK_DIM = (140, 40, 92)
ACCENT_CYAN = (34, 211, 238)
ACCENT_CYAN_DIM = (22, 130, 150)
ACCENT_GOLD = (250, 204, 21)
ACCENT_GREEN = (74, 222, 128)

HEALTH_RED = (239, 68, 68)
SHIELD_BLUE = (96, 165, 250)

GRID_LINE_DIM = (40, 60, 100)
GRID_LINE_BRIGHT = (90, 130, 200)

WATER_DARK = (22, 32, 70)
WATER_LIGHT = (28, 40, 86)

TEXT = (220, 230, 245)
TEXT_DIM = (130, 150, 185)
TEXT_MUTED = (90, 110, 145)

# Difficulty pill colors
DIFFICULTY_COLORS = {
    "easy": (74, 222, 128),
    "medium": (250, 204, 21),
    "hard": (239, 68, 68),
}

# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------

_FONT_PATH = os.path.join("assets", "fonts", "main.ttf")
_FONT_BOLD_PATH = os.path.join("assets", "fonts", "main_bold.ttf")


class Fonts:
    """Lazy-built font registry. Call init() once after pygame.font.init()."""

    title: pygame.font.Font  # large, screen-title size
    header: pygame.font.Font  # panel headers (small caps)
    body: pygame.font.Font   # standard text
    body_bold: pygame.font.Font
    mono: pygame.font.Font   # monospace, log lines / coords
    mono_small: pygame.font.Font
    huge: pygame.font.Font   # giant TURN number
    big: pygame.font.Font    # large counters

    @classmethod
    def init(cls) -> None:
        pygame.font.init()
        custom = os.path.exists(_FONT_PATH)
        bold = os.path.exists(_FONT_BOLD_PATH)
        if custom:
            cls.body = pygame.font.Font(_FONT_PATH, 14)
            cls.body_bold = pygame.font.Font(_FONT_BOLD_PATH if bold else _FONT_PATH, 14)
            cls.header = pygame.font.Font(_FONT_BOLD_PATH if bold else _FONT_PATH, 12)
            cls.title = pygame.font.Font(_FONT_BOLD_PATH if bold else _FONT_PATH, 22)
            cls.big = pygame.font.Font(_FONT_BOLD_PATH if bold else _FONT_PATH, 28)
            cls.huge = pygame.font.Font(_FONT_BOLD_PATH if bold else _FONT_PATH, 40)
        else:
            cls.body = pygame.font.SysFont("consolas,monospace", 14)
            cls.body_bold = pygame.font.SysFont("consolas,monospace", 14, bold=True)
            cls.header = pygame.font.SysFont("consolas,monospace", 12, bold=True)
            cls.title = pygame.font.SysFont("consolas,monospace", 22, bold=True)
            cls.big = pygame.font.SysFont("consolas,monospace", 28, bold=True)
            cls.huge = pygame.font.SysFont("consolas,monospace", 40, bold=True)
        # Mono lanes always use a system mono so coord text stays aligned.
        cls.mono = pygame.font.SysFont("consolas,monospace", 13)
        cls.mono_small = pygame.font.SysFont("consolas,monospace", 11)


# ---------------------------------------------------------------------------
# Panel chrome
# ---------------------------------------------------------------------------

HEADER_HEIGHT = 22
HEADER_INSET = 10


def draw_panel(
    surface: pygame.Surface,
    rect: pygame.Rect,
    title: str | None = None,
    accent: tuple[int, int, int] = ACCENT_PINK,
    body_color: tuple[int, int, int] = PANEL_BG,
    border_color: tuple[int, int, int] = PANEL_BORDER,
    icon: str | None = "■",
) -> pygame.Rect:
    """Render the standard sci-fi panel: bordered box with optional pink header.

    Returns the inner content rect (below the header strip), which callers
    should use to place panel contents.
    """
    if rect.w <= 0 or rect.h <= 0:
        return rect

    surface.fill(body_color, rect)

    if title:
        # Header strip — solid accent fill behind small-caps title.
        header_rect = pygame.Rect(rect.x, rect.y, rect.w, HEADER_HEIGHT)
        # Soft tint by alpha-blending the accent over panel bg.
        header_surf = pygame.Surface((rect.w, HEADER_HEIGHT), pygame.SRCALPHA)
        header_surf.fill((*accent, 38))
        surface.blit(header_surf, header_rect.topleft)

        # Accent under-line below header.
        pygame.draw.line(
            surface, accent,
            (rect.x, rect.y + HEADER_HEIGHT - 1),
            (rect.right - 1, rect.y + HEADER_HEIGHT - 1),
            1,
        )

        label = title.upper()
        if icon:
            label = f"{icon} {label}"
        font = Fonts.header
        text = font.render(label, True, accent)
        surface.blit(
            text,
            (rect.x + HEADER_INSET, rect.y + (HEADER_HEIGHT - text.get_height()) // 2),
        )

        inner = pygame.Rect(rect.x, rect.y + HEADER_HEIGHT, rect.w, rect.h - HEADER_HEIGHT)
    else:
        inner = pygame.Rect(rect.x, rect.y, rect.w, rect.h)

    # Outer border — drawn last so it sits on top of header tint.
    pygame.draw.rect(surface, border_color, rect, 1)
    return inner


def draw_pill(
    surface: pygame.Surface,
    center: tuple[int, int],
    text: str,
    fg: tuple[int, int, int],
    bg: tuple[int, int, int] | None = None,
    font: pygame.font.Font | None = None,
    pad_x: int = 8,
    pad_y: int = 2,
) -> pygame.Rect:
    """Render a small rounded label pill (used for difficulty, status flags)."""
    if font is None:
        font = Fonts.header
    if bg is None:
        bg = (fg[0] // 5, fg[1] // 5, fg[2] // 5)
    surf = font.render(text.upper(), True, fg)
    w = surf.get_width() + pad_x * 2
    h = surf.get_height() + pad_y * 2
    rect = pygame.Rect(center[0] - w // 2, center[1] - h // 2, w, h)
    pygame.draw.rect(surface, bg, rect, border_radius=h // 2)
    pygame.draw.rect(surface, fg, rect, 1, border_radius=h // 2)
    surface.blit(surf, (rect.x + pad_x, rect.y + pad_y))
    return rect


def draw_corner_brackets(
    surface: pygame.Surface,
    rect: pygame.Rect,
    color: tuple[int, int, int],
    length: int = 6,
    thickness: int = 2,
) -> None:
    """Draw 4 short corner brackets — used for selected/cursor cells."""
    x1, y1, x2, y2 = rect.left, rect.top, rect.right - 1, rect.bottom - 1
    # TL
    pygame.draw.line(surface, color, (x1, y1), (x1 + length, y1), thickness)
    pygame.draw.line(surface, color, (x1, y1), (x1, y1 + length), thickness)
    # TR
    pygame.draw.line(surface, color, (x2, y1), (x2 - length, y1), thickness)
    pygame.draw.line(surface, color, (x2, y1), (x2, y1 + length), thickness)
    # BL
    pygame.draw.line(surface, color, (x1, y2), (x1 + length, y2), thickness)
    pygame.draw.line(surface, color, (x1, y2), (x1, y2 - length), thickness)
    # BR
    pygame.draw.line(surface, color, (x2, y2), (x2 - length, y2), thickness)
    pygame.draw.line(surface, color, (x2, y2), (x2, y2 - length), thickness)


def make_water_tile(
    cell: int,
    base: tuple[int, int, int],
    line_color: tuple[int, int, int],
    seed: int = 0,
) -> pygame.Surface:
    """Generate a deep-navy water tile with subtle diagonal scanlines.

    Re-bake whenever cell_size changes. Two-tone (passed via base) keeps the
    checkerboard rhythm; the scanlines + faint glints give it texture without
    fighting the magenta hit markers.
    """
    surf = pygame.Surface((cell, cell))
    surf.fill(base)
    # Diagonal scanlines, very faint — every 4 px.
    step = max(3, cell // 8)
    for i in range(-cell, cell, step):
        pygame.draw.line(surf, line_color, (i, 0), (i + cell, cell), 1)
    # Subtle vignette darken at corners
    dark = (max(0, base[0] - 6), max(0, base[1] - 6), max(0, base[2] - 6))
    pygame.draw.line(surf, dark, (0, 0), (cell - 1, 0), 1)
    pygame.draw.line(surf, dark, (0, 0), (0, cell - 1), 1)
    return surf


def load_water_anim_frames(
    grid_px: int,
    frames_dir: str = "assets/tiles/water_frames",
    gif_path: str = "assets/tiles/water_anim.gif",
) -> list[pygame.Surface]:
    """Load animated water frames scaled to grid_px × grid_px.

    Priority:
      1. assets/tiles/water_anim.gif  (drop any GIF here to override)
      2. assets/tiles/water_frames/frame_*.png  (ffmpeg-extracted PNGs)

    Returns a list of surfaces ready to blit as the full-grid background,
    or [] if no source is found.
    """
    raw_surfaces: list[pygame.Surface] = []

    # --- GIF via PIL ---
    if os.path.exists(gif_path):
        try:
            from PIL import Image as _PILImage  # type: ignore
            gif = _PILImage.open(gif_path)
            for frame_idx in range(getattr(gif, "n_frames", 1)):
                gif.seek(frame_idx)
                frame_rgba = gif.convert("RGBA")
                w, h = frame_rgba.size
                raw = pygame.image.frombuffer(
                    frame_rgba.tobytes(), (w, h), "RGBA"
                ).convert()
                raw_surfaces.append(raw)
        except Exception:
            raw_surfaces = []

    # --- PNG sequence fallback ---
    if not raw_surfaces:
        paths = sorted(_glob.glob(os.path.join(frames_dir, "frame_*.png")))
        for path in paths:
            try:
                raw_surfaces.append(pygame.image.load(path).convert())
            except Exception:
                pass

    if not raw_surfaces:
        return []

    return [
        pygame.transform.smoothscale(s, (grid_px, grid_px))
        for s in raw_surfaces
    ]


def render_text_with_shadow(
    surface: pygame.Surface,
    text: str,
    pos: tuple[int, int],
    color: tuple[int, int, int],
    font: pygame.font.Font,
    shadow: tuple[int, int, int] = (0, 0, 0),
) -> pygame.Rect:
    """Quick drop-shadow text — used for headline numbers."""
    shadow_surf = font.render(text, True, shadow)
    main = font.render(text, True, color)
    surface.blit(shadow_surf, (pos[0] + 1, pos[1] + 1))
    surface.blit(main, pos)
    return pygame.Rect(pos[0], pos[1], main.get_width(), main.get_height())


def draw_glow_text(
    surface: pygame.Surface,
    text: str,
    pos: tuple[int, int],
    color: tuple[int, int, int],
    font: pygame.font.Font,
    spread: int = 2,
) -> None:
    """Neon glow: blit text at small pixel offsets with low alpha for a bloom halo."""
    x, y = pos
    bloom = font.render(text, True, color)
    for s in range(spread, 0, -1):
        bloom.set_alpha(max(15, 70 // s))
        for dx, dy in ((-s, 0), (s, 0), (0, -s), (0, s)):
            surface.blit(bloom, (x + dx, y + dy))
    surface.blit(font.render(text, True, color), pos)
