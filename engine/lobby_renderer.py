"""Top-down rendering for the open-ocean lobby.

Reuses the battle's *visual vocabulary* — neon panels via
``theme.draw_panel``, the same fonts/accents, baked water tiles from
``engine.theme.make_water_tile``, and composed ship sprites from
``assets/ships/`` driven by ``FleetRoster`` — but **not** the battle's
bestui cockpit chrome (that frame was designed around the
radar/grid metaphor and looks wrong wrapped around an open ocean).

The sea fills the whole window; HUD panels float over the corners.
Sprites and water tiles are cached on the ``BattleRenderer`` instance
so they're baked once, not per frame.
"""

from __future__ import annotations

import math

import pygame

from engine import theme as th
from engine.sea import SHIP_RADIUS, WORLD_RADIUS

from entities.components import (
<<<<<<< HEAD
    CannonReady, FleetRoster, Heading, Name, SeaPosition, ShipPhysics,
=======
    FleetRoster, Heading, Name, SeaPosition, ShipPhysics,
>>>>>>> e9eab24 (nuts lobby)
)


# Pixels per world unit. Larger = camera zoomed in.
TILE_PX = 36

# Pixels per ship-segment cell when composing ship sprites for the lobby.
# Picked so a length-5 carrier is ~120 px long — visually prominent
# without overwhelming the viewport.
SHIP_CELL_PX = 22

_SHIP_KINDS = ("carrier", "battleship", "cruiser", "submarine", "destroyer")


<<<<<<< HEAD
def render_lobby(renderer, screen: pygame.Surface, world, local_id: int,
                 active_cannonballs: list | None = None) -> None:
<<<<<<< HEAD
=======
def render_lobby(renderer, screen: pygame.Surface, world, local_id: int) -> None:
>>>>>>> e9eab24 (nuts lobby)
    """Draw the open-ocean lobby. ``renderer`` is a ``BattleRenderer`` —
    we borrow its sprite cache + theme registry."""
    win_w, win_h = screen.get_size()
    cx, cy = win_w // 2, win_h // 2
=======
    """Draw the open-ocean lobby.

    ``renderer`` is the same ``BattleRenderer`` used for the battle screen
    — we borrow its sprite cache + theme registry so ship art and water
    tiles match exactly, but the layout itself is independent.
    """
    layout = renderer.layout

    # Sea fills the whole window — no battle chrome here.
    viewport = pygame.Rect(0, 0, layout.win_w, layout.win_h)
    cx = viewport.x + viewport.w // 2
    cy = viewport.y + viewport.h // 2

    # Solid deep navy under everything (covers the window even when the
    # camera is far enough out that the playable circle doesn't fill it).
    screen.fill(th.BG_DEEPER)
>>>>>>> 940e72d (lobby)

    # Camera centred on local player (or origin if not yet known).
    local_pos = world.get_component(local_id, SeaPosition)
    cam_x = local_pos.x if local_pos is not None else 0.0
    cam_y = local_pos.y if local_pos is not None else 0.0

    def to_screen(wx: float, wy: float) -> tuple[int, int]:
        return (
            int(cx + (wx - cam_x) * TILE_PX),
            int(cy + (wy - cam_y) * TILE_PX),
        )

    _draw_water(renderer, screen, viewport, cam_x, cam_y, to_screen)
    _draw_world_edge(screen, to_screen)
    _draw_rocks(screen, world, viewport, to_screen)
    _draw_ships(renderer, screen, world, viewport, local_id, to_screen)
    if active_cannonballs:
        _draw_cannonballs(screen, to_screen, active_cannonballs)

    # HUD overlays — neon panels floating over the sea.
    _draw_status_panel(renderer, screen, world, local_id)
    _draw_player_list(renderer, screen, world, local_id)


# ---------------------------------------------------------------------------
# Water
# ---------------------------------------------------------------------------

def _bake_water_tiles(renderer) -> tuple[pygame.Surface, pygame.Surface]:
    """Return (light, dark) lobby water-tile sprites, baked once per
    renderer instance at TILE_PX size."""
    cache = getattr(renderer, "_lobby_water", None)
    if cache is not None and cache[0].get_width() == TILE_PX:
        return cache
    light = th.make_water_tile(
        TILE_PX, th.WATER_LIGHT,
        (th.WATER_LIGHT[0] + 8, th.WATER_LIGHT[1] + 12, th.WATER_LIGHT[2] + 18),
    )
    dark = th.make_water_tile(
        TILE_PX, th.WATER_DARK,
        (th.WATER_DARK[0] + 8, th.WATER_DARK[1] + 12, th.WATER_DARK[2] + 18),
    )
    renderer._lobby_water = (light, dark)
    return light, dark


def _draw_water(renderer, screen, viewport, cam_x, cam_y, to_screen) -> None:
    light, dark = _bake_water_tiles(renderer)

    # Tile bounds covering the viewport — half-extents in tile units.
    half_tx = viewport.w // (2 * TILE_PX) + 2
    half_ty = viewport.h // (2 * TILE_PX) + 2
    cam_tx = int(math.floor(cam_x))
    cam_ty = int(math.floor(cam_y))

    r2 = WORLD_RADIUS * WORLD_RADIUS
    for ty_ in range(cam_ty - half_ty, cam_ty + half_ty + 1):
        for tx_ in range(cam_tx - half_tx, cam_tx + half_tx + 1):
            wx, wy = tx_ + 0.5, ty_ + 0.5
            if wx * wx + wy * wy > r2:
                continue
            sx, sy = to_screen(tx_, ty_)
            tile = dark if (tx_ + ty_) & 1 else light
            screen.blit(tile, (sx, sy))


def _draw_world_edge(screen, to_screen) -> None:
    """Decorative pink boundary ring at WORLD_RADIUS."""
    edge_center = to_screen(0, 0)
    edge_radius_px = int(WORLD_RADIUS * TILE_PX)
    pygame.draw.circle(
        screen, th.ACCENT_PINK_DIM, edge_center, edge_radius_px,
        max(2, TILE_PX // 12),
    )


# ---------------------------------------------------------------------------
# Rocks
# ---------------------------------------------------------------------------

def _draw_rocks(screen, world, viewport, to_screen) -> None:
    rocks = world.get_resource("sea_rocks") or []
    for rk in rocks:
        rsx, rsy = to_screen(rk.x, rk.y)
        r = max(5, int(rk.radius * TILE_PX))
        # Cheap viewport cull (with a rock's worth of margin).
        if rsx + r < viewport.x or rsx - r > viewport.right:
            continue
        if rsy + r < viewport.y or rsy - r > viewport.bottom:
            continue

        # Drop shadow — soft, offset down-right.
        shadow = pygame.Surface((r * 2 + 6, r * 2 + 6), pygame.SRCALPHA)
        pygame.draw.ellipse(
            shadow, (0, 0, 0, 110),
            (0, 0, r * 2 + 6, r * 2 + 6),
        )
        screen.blit(shadow, (rsx - r - 1, rsy - r + 2))

        # Body — 3 overlapping circles for an irregular silhouette.
        # Offsets are deterministic from world coords so rocks don't shimmer.
        seedx = (int(rk.x * 31.7) ^ int(rk.y * 17.3)) & 0xFFFF
        ox = ((seedx & 7) - 4)
        oy = (((seedx >> 4) & 7) - 4)
        body_main = (88, 96, 112)
        body_dark = (52, 58, 72)
        body_light = (130, 138, 152)
        pygame.draw.circle(screen, body_dark, (rsx + ox + 2, rsy + oy + 2), r)
        pygame.draw.circle(screen, body_main, (rsx + ox, rsy + oy), r)
        pygame.draw.circle(
            screen, body_main,
            (rsx - r // 3 + ox, rsy + r // 4 + oy),
            int(r * 0.7),
        )
        # Lit-edge highlight on the top-left.
        pygame.draw.circle(
            screen, body_light,
            (rsx - r // 3 + ox, rsy - r // 3 + oy),
            max(2, r // 4),
        )
        # Cyan-dim rim — matches the battle theme's cool-tone outlines.
        pygame.draw.circle(screen, th.ACCENT_CYAN_DIM, (rsx, rsy), r, 1)


# ---------------------------------------------------------------------------
# Ships
# ---------------------------------------------------------------------------

def _ship_kind_and_length(world, eid: int) -> tuple[str, int]:
    """Pick the ship-id + length for a lobby entity. Falls back to a
    destroyer if the entity has no FleetRoster yet."""
    roster = world.get_component(eid, FleetRoster)
    if roster is not None and roster.ships:
        tpl = roster.ships[0]
        kind = getattr(tpl, "ship_id", "carrier") or "carrier"
        if kind not in _SHIP_KINDS:
            kind = "carrier"
        length = max(2, int(getattr(tpl, "length", 3) or 3))
        return kind, length
    return "destroyer", 2


def _bake_ship_sprite(renderer, kind: str, length: int) -> pygame.Surface | None:
    """Return a horizontal ship strip (bow on the right) for ``kind`` at
    ``length`` cells, composed from ``assets/ships/<kind>_<part>_h.png``.

    Cached on the renderer keyed by (kind, length, SHIP_CELL_PX). Returns
    None if the required sprites aren't loaded (renderer fell back during
    asset load) — caller draws a fallback shape instead.
    """
    cache = getattr(renderer, "_lobby_ship_cache", None)
    if cache is None:
        cache = {}
        renderer._lobby_ship_cache = cache

    key = (kind, length, SHIP_CELL_PX)
    cached = cache.get(key)
    if cached is not None:
        return cached

    sprites = renderer._sprites
    bow = sprites.get(f"{kind}_bow_h")
    stern = sprites.get(f"{kind}_stern_h")
    mid = sprites.get(f"{kind}_mid_h")
    if bow is None or stern is None:
        return None
    if length >= 3 and mid is None:
        return None

    cs = SHIP_CELL_PX
    bow = pygame.transform.smoothscale(bow, (cs, cs))
    stern = pygame.transform.smoothscale(stern, (cs, cs))
    if mid is not None:
        mid = pygame.transform.smoothscale(mid, (cs, cs))

    strip = pygame.Surface((cs * length, cs), pygame.SRCALPHA)
    # Build with bow on the RIGHT so heading=0 (east) faces +x naturally:
    # [stern][mid]*(L-2)[bow]
    strip.blit(stern, (0, 0))
    for i in range(1, length - 1):
        strip.blit(mid, (cs * i, 0))
    strip.blit(bow, (cs * (length - 1), 0))

    cache[key] = strip
    return strip


def _draw_ships(renderer, screen, world, viewport, local_id, to_screen) -> None:
    for eid, pos, heading, _phys in world.query(
        SeaPosition, Heading, ShipPhysics,
    ):
        ssx, ssy = to_screen(pos.x, pos.y)
        # Cull ships well off-viewport.
        if not (viewport.x - 80 < ssx < viewport.right + 80
                and viewport.y - 80 < ssy < viewport.bottom + 80):
            continue
        is_local = (eid == local_id)
<<<<<<< HEAD
        _draw_ship(screen, world, eid, ssx, ssy, heading.angle, is_local)

<<<<<<< HEAD
    # 6. Cannonballs.
    if active_cannonballs:
        _draw_cannonballs(screen, to_screen, active_cannonballs)

    # 7. HUD.
=======
    # 6. HUD.
>>>>>>> e9eab24 (nuts lobby)
    _draw_hud(renderer, screen, world, local_id)
=======
        _draw_ship(renderer, screen, world, eid, ssx, ssy,
                   heading.angle, is_local)
>>>>>>> 940e72d (lobby)


def _draw_ship(renderer, screen, world, eid: int, sx: int, sy: int,
               angle: float, is_local: bool) -> None:
    kind, length = _ship_kind_and_length(world, eid)
    strip = _bake_ship_sprite(renderer, kind, length)

    if strip is not None:
        # Rotate around the ship's centre. pygame.rotate is CCW in math
        # convention; angle increases clockwise in screen space, so negate.
        rotated = pygame.transform.rotate(strip, -math.degrees(angle))
        rect = rotated.get_rect(center=(sx, sy))

        # Subtle shadow under the rotated sprite for depth.
        shadow_surf = pygame.Surface(rect.size, pygame.SRCALPHA)
        shadow_surf.blit(rotated, (0, 0))
        shadow_surf.fill((0, 0, 0, 140), special_flags=pygame.BLEND_RGBA_MULT)
        screen.blit(shadow_surf, (rect.x + 2, rect.y + 3))

        screen.blit(rotated, rect)
    else:
        # Fallback: triangle (the old visual) so the lobby still works
        # if ship sprites failed to load.
        _draw_ship_triangle(screen, sx, sy, angle, is_local)

    # Selection ring — cyan for others, pink for the local ship. Sits
    # under the name label so it reads even on busy water.
    ring_color = th.ACCENT_PINK if is_local else th.ACCENT_CYAN
    ring_r = max(int(SHIP_CELL_PX * 0.45 * length), int(SHIP_RADIUS * TILE_PX * 1.6))
    # Faded "scan" ring — wider, dimmer.
    pygame.draw.circle(screen, ring_color, (sx, sy), ring_r, 1)

    # Name label below ship (offset relative to the ring).
    name_comp = world.get_component(eid, Name)
    if name_comp is not None and name_comp.name:
        label = th.Fonts.mono_small.render(
            name_comp.name, True, th.TEXT,
        )
        lx = sx - label.get_width() // 2
        ly = sy + ring_r + 4
        # Shadow for contrast over water.
        shadow = th.Fonts.mono_small.render(name_comp.name, True, (0, 0, 0))
        screen.blit(shadow, (lx + 1, ly + 1))
        screen.blit(label, (lx, ly))


def _draw_ship_triangle(screen, sx, sy, angle, is_local) -> None:
    bow = (1.4 * TILE_PX, 0)
    stern_l = (-0.7 * TILE_PX, 0.55 * TILE_PX)
    stern_r = (-0.7 * TILE_PX, -0.55 * TILE_PX)
    cos_a, sin_a = math.cos(angle), math.sin(angle)

    def rot(p):
        x, y = p
        return (sx + int(x * cos_a - y * sin_a),
                sy + int(x * sin_a + y * cos_a))

    pts = [rot(bow), rot(stern_l), rot(stern_r)]
    hull = th.ACCENT_PINK if is_local else th.ACCENT_CYAN
    pygame.draw.polygon(screen, hull, pts)
    pygame.draw.polygon(
        screen, th.ACCENT_PINK if is_local else th.ACCENT_CYAN, pts, 2,
    )


# ---------------------------------------------------------------------------
# Cannonballs
# ---------------------------------------------------------------------------

<<<<<<< HEAD
def _draw_cannonballs(screen: pygame.Surface, to_screen, balls: list) -> None:
    """Draw each in-flight cannonball as a shadow + arcing ball."""
    MAX_ARC_LIFT_PX = int(TILE_PX * 1.2)
    BASE_BALL_R = max(4, TILE_PX // 8)

    for ball in balls:
        t = ball["elapsed"] / max(0.001, ball["flight_time"])
        t = max(0.0, min(1.0, t))

        gx = ball["start_x"] + (ball["end_x"] - ball["start_x"]) * t
        gy = ball["start_y"] + (ball["end_y"] - ball["start_y"]) * t
        sx, sy = to_screen(gx, gy)

        h = 4.0 * t * (1.0 - t)

        shadow_r = max(3, int(BASE_BALL_R * (0.5 + 0.5 * (1.0 - h))))
        shadow_surf = pygame.Surface((shadow_r * 2, shadow_r), pygame.SRCALPHA)
        pygame.draw.ellipse(shadow_surf, (0, 0, 0, 100),
                            (0, 0, shadow_r * 2, shadow_r))
        screen.blit(shadow_surf, (sx - shadow_r, sy - shadow_r // 2))

        lift_px = int(MAX_ARC_LIFT_PX * h)
        ball_r = max(3, int(BASE_BALL_R * (0.7 + 0.8 * h)))
        ball_color = (
            int(255 * (1.0 - h * 0.3)),
            int(230 * (1.0 - h * 0.5)),
            int(80 + 120 * h),
        )
        pygame.draw.circle(screen, ball_color, (sx, sy - lift_px), ball_r)
        pygame.draw.circle(screen, (255, 255, 255), (sx, sy - lift_px), ball_r, 1)


# ---------------------------------------------------------------------------
# HUD: status panel (Activity Log slot)
# ---------------------------------------------------------------------------

def _draw_status_panel(renderer, screen: pygame.Surface, world, local_id: int) -> None:
    """Speed / heading / cannon / controls — floating panel, top-right."""
    layout = renderer.layout
    PAD = 16
    PANEL_W, PANEL_H = 280, 200
    rect = pygame.Rect(
        layout.win_w - PANEL_W - PAD, PAD, PANEL_W, PANEL_H,
    )

    inner = th.draw_panel(
        screen, rect, title="STATUS",
        accent=th.ACCENT_PINK, body_color=th.PANEL_BG_DARK,
    )

    phys = world.get_component(local_id, ShipPhysics)
    heading = world.get_component(local_id, Heading)
    cannon = world.get_component(local_id, CannonReady)
<<<<<<< HEAD
=======
def _draw_hud(renderer, screen: pygame.Surface, world, local_id: int) -> None:
    """Top-left readout: speed, heading, online ships."""
    phys = world.get_component(local_id, ShipPhysics)
    heading = world.get_component(local_id, Heading)
>>>>>>> e9eab24 (nuts lobby)
    online = sum(1 for _ in world.query(SeaPosition, Heading, ShipPhysics))
=======
>>>>>>> 940e72d (lobby)

    lines: list[tuple[str, tuple[int, int, int]]] = []
    if phys is not None:
        speed_pct = int(abs(phys.speed) / max(0.1, phys.max_forward) * 100)
        sign = "FWD" if phys.speed > 0.05 else (
            "REV" if phys.speed < -0.05 else "---"
        )
        lines.append((f"SPEED   {sign} {speed_pct:>3d}%", th.TEXT))
    if heading is not None:
<<<<<<< HEAD
        deg = math.degrees(heading.angle) % 360
        lines.append((f"HEADING {deg:>5.0f}°", th.TEXT_DIM))
    if cannon is not None:
        if cannon.reload_remaining > 0:
            pct = cannon.reload_remaining / cannon.RELOAD_SECS
            filled = int((1.0 - pct) * 10)
            bar = "█" * filled + "░" * (10 - filled)
            lines.append((
                f"CANNON  [{bar}]",
                th.ACCENT_PINK_DIM,
            ))
        else:
            lines.append(("CANNON  ██████████  READY", th.ACCENT_GREEN))
    lines.append(("", th.TEXT))
    lines.append(("[W/S] THROTTLE", th.TEXT_MUTED))
    lines.append(("[A/D] TURN", th.TEXT_MUTED))
    lines.append(("[SPACE] FIRE", th.TEXT_MUTED))
    lines.append(("[ESC]  QUIT", th.TEXT_MUTED))

<<<<<<< HEAD
    pad = 12
    bg = pygame.Rect(pad, pad, 400, 22 * len(lines) + 12)
=======
        deg = (math.degrees(heading.angle)) % 360
        lines.append((f"HEADING {deg:>5.0f}°", th.TEXT_DIM))
    lines.append((f"SHIPS ONLINE  {online}", th.ACCENT_CYAN))
    lines.append(("[W/S] throttle  [A/D] turn 45°  [Esc] quit", th.TEXT_MUTED))

    pad = 12
    bg = pygame.Rect(pad, pad, 360, 22 * len(lines) + 12)
>>>>>>> e9eab24 (nuts lobby)
    surf = pygame.Surface(bg.size, pygame.SRCALPHA)
    surf.fill((*th.PANEL_BG_DARK, 200))
    screen.blit(surf, bg.topleft)
    pygame.draw.rect(screen, th.PANEL_BORDER, bg, 1)

    for i, (text, color) in enumerate(lines):
=======
    y = inner.y + 6
    for text, color in lines:
        if not text:
            y += 6
            continue
>>>>>>> 940e72d (lobby)
        s = th.Fonts.mono_small.render(text, True, color)
        screen.blit(s, (inner.x + 8, y))
        y += s.get_height() + 2


def _draw_player_list(renderer, screen: pygame.Surface, world, local_id: int) -> None:
    """Online-players panel — floating top-left."""
    layout = renderer.layout
    PAD = 16
    PANEL_W, PANEL_H = 240, 200
    rect = pygame.Rect(PAD, PAD, PANEL_W, PANEL_H)

    inner = th.draw_panel(
        screen, rect, title="FLEETS ONLINE",
        accent=th.ACCENT_CYAN, body_color=th.PANEL_BG_DARK,
    )

    entries: list[tuple[int, str]] = []
    for eid, _pos, _heading, _phys in world.query(
        SeaPosition, Heading, ShipPhysics,
    ):
        nm = world.get_component(eid, Name)
        entries.append((eid, nm.name if (nm and nm.name) else f"SHIP {eid}"))

    # Local first, then others alphabetical.
    entries.sort(key=lambda e: (e[0] != local_id, e[1].lower()))

    y = inner.y + 6
    for eid, name in entries[:6]:
        color = th.ACCENT_PINK if eid == local_id else th.TEXT
        marker = "►" if eid == local_id else "·"
        line = th.Fonts.mono_small.render(f"{marker} {name}", True, color)
        screen.blit(line, (inner.x + 8, y))
        y += line.get_height() + 3
        if y > inner.bottom - 4:
            break

    # Footer: total count.
    count = sum(1 for _ in world.query(SeaPosition, Heading, ShipPhysics))
    footer = th.Fonts.mono_small.render(
        f"TOTAL  {count}", True, th.ACCENT_CYAN_DIM,
    )
    fx = inner.x + 8
    fy = inner.bottom - footer.get_height() - 4
    if fy > y:
        screen.blit(footer, (fx, fy))


