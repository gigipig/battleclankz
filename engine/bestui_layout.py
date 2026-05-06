"""bestui layout — maps ui_regions.json polygon regions to UI panel rects,
using assets/ui/bestui2.png as the full-window background.

Set ENABLED = True to activate (also set irl_layout.ENABLED = False).
All region coordinates come from ui_regions.json at native 1024×1024.
"""

from __future__ import annotations
import json
import os
import pygame

ENABLED = True

_REGION_FILE = "ui_regions.json"
_BG_PATH = "assets/ui/bestui2.png"

NATIVE_W = 1024
NATIVE_H = 1024

DEFAULT_WIN_W = NATIVE_W
DEFAULT_WIN_H = NATIVE_H


def _load_regions() -> dict[str, list]:
    try:
        with open(_REGION_FILE) as f:
            data = json.load(f)
        return {r["name"]: r["points"] for r in data["regions"]}
    except Exception:
        return {}


_REGIONS: dict[str, list] = _load_regions()


def region_rect(name: str, sx: float = 1.0, sy: float = 1.0) -> pygame.Rect:
    """Bounding box of a named region polygon, scaled to window coords."""
    pts = _REGIONS.get(name)
    if not pts:
        return pygame.Rect(0, 0, 100, 40)
    xs = [p[0] * sx for p in pts]
    ys = [p[1] * sy for p in pts]
    x, y = min(xs), min(ys)
    w, h = max(xs) - x, max(ys) - y
    return pygame.Rect(int(x), int(y), int(w), int(h))


def compute_rects(win_w: int, win_h: int) -> dict[str, pygame.Rect]:
    """All 7 named region rects scaled to the given window size."""
    sx = win_w / NATIVE_W
    sy = win_h / NATIVE_H
    return {name: region_rect(name, sx, sy) for name in _REGIONS}


def load_background(win_w: int, win_h: int) -> "pygame.Surface | None":
    """Load and scale bestui2.png to (win_w, win_h)."""
    if not os.path.exists(_BG_PATH):
        return None
    try:
        img = pygame.image.load(_BG_PATH).convert()
        if img.get_size() != (win_w, win_h):
            img = pygame.transform.smoothscale(img, (win_w, win_h))
        return img
    except Exception:
        return None
