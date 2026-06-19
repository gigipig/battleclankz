"""Top-down rendering for the open-ocean lobby.

Camera follows the local player's ship; world is drawn around it.
Reuses ``engine/theme.py`` colours and the existing
``BattleRenderer``'s baked water-tile sprites so the lobby feels
visually consistent with the battle screen.

Drawn from back to front:
  1. Water tiles (checkered light/dark, infinite-tiled around camera).
  2. Coastal-edge boundary ring (decorative pink line at WORLD_RADIUS).
  3. Rocks (gray circles).
  4. Other players' ships (triangle pointing along ``Heading``).
  5. Local player's ship (same shape, accent-pink fill).
  6. HUD overlay — speed/heading readout, online-player count.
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


<<<<<<< HEAD
def render_lobby(renderer, screen: pygame.Surface, world, local_id: int,
                 active_cannonballs: list | None = None) -> None:
=======
def render_lobby(renderer, screen: pygame.Surface, world, local_id: int) -> None:
>>>>>>> e9eab24 (nuts lobby)
    """Draw the open-ocean lobby. ``renderer`` is a ``BattleRenderer`` —
    we borrow its sprite cache + theme registry."""
    win_w, win_h = screen.get_size()
    cx, cy = win_w // 2, win_h // 2

    # Camera centred on local player (or origin if not yet known).
    local_pos = world.get_component(local_id, SeaPosition)
    cam_x = local_pos.x if local_pos is not None else 0.0
    cam_y = local_pos.y if local_pos is not None else 0.0

    def to_screen(wx: float, wy: float) -> tuple[int, int]:
        return (
            int(cx + (wx - cam_x) * TILE_PX),
            int(cy + (wy - cam_y) * TILE_PX),
        )

    # 1. Background — solid deep navy under everything else.
    screen.fill(th.BG_DEEPER)

    # Water tiles. Tile world space at integer-tile resolution; only
    # render tiles that cross the viewport.
    half_tx = win_w // (2 * TILE_PX) + 2
    half_ty = win_h // (2 * TILE_PX) + 2
    cam_tx = int(math.floor(cam_x))
    cam_ty = int(math.floor(cam_y))

    water_radius = WORLD_RADIUS  # only draw water inside the playable circle
    for ty_ in range(cam_ty - half_ty, cam_ty + half_ty + 1):
        for tx_ in range(cam_tx - half_tx, cam_tx + half_tx + 1):
            wx, wy = tx_ + 0.5, ty_ + 0.5
            if wx * wx + wy * wy > water_radius * water_radius:
                continue
            sx, sy = to_screen(tx_, ty_)
            color = th.WATER_DARK if (tx_ + ty_) & 1 else th.WATER_LIGHT
            pygame.draw.rect(screen, color, (sx, sy, TILE_PX + 1, TILE_PX + 1))

    # 2. Coastal-edge boundary ring.
    edge_center = to_screen(0, 0)
    edge_radius_px = int(WORLD_RADIUS * TILE_PX)
    pygame.draw.circle(
        screen, th.ACCENT_PINK_DIM, edge_center, edge_radius_px,
        max(2, TILE_PX // 12),
    )

    # 3. Rocks.
    rocks = world.get_resource("sea_rocks") or []
    for rk in rocks:
        rsx, rsy = to_screen(rk.x, rk.y)
        # Only draw if within the viewport (cheap cull).
        if -50 < rsx < win_w + 50 and -50 < rsy < win_h + 50:
            pygame.draw.circle(
                screen, (90, 95, 105), (rsx, rsy),
                max(4, int(rk.radius * TILE_PX)),
            )
            pygame.draw.circle(
                screen, (50, 55, 65), (rsx, rsy),
                max(4, int(rk.radius * TILE_PX)), 2,
            )

    # 4 + 5. Ships.
    for eid, pos, heading, _phys in world.query(
        SeaPosition, Heading, ShipPhysics,
    ):
        ssx, ssy = to_screen(pos.x, pos.y)
        # Cull ships well off-screen.
        if not (-60 < ssx < win_w + 60 and -60 < ssy < win_h + 60):
            continue
        is_local = (eid == local_id)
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


def _draw_ship(screen: pygame.Surface, world, eid: int,
               sx: int, sy: int, angle: float, is_local: bool) -> None:
    """Triangle pointing along ``angle``. Local ship is accent-pink;
    others are accent-cyan. Roster's first-ship colour shades the hull
    interior so different fleets are distinguishable at a glance."""
    # Triangle in local space (bow forward along +x), then rotate.
    bow = (1.4 * TILE_PX, 0)
    stern_l = (-0.7 * TILE_PX, 0.55 * TILE_PX)
    stern_r = (-0.7 * TILE_PX, -0.55 * TILE_PX)
    cos_a, sin_a = math.cos(angle), math.sin(angle)

    def rot(p):
        x, y = p
        return (sx + int(x * cos_a - y * sin_a),
                sy + int(x * sin_a + y * cos_a))

    pts = [rot(bow), rot(stern_l), rot(stern_r)]

    # Hull colour from the player's roster (first ship). Fall back to
    # accent colours if no roster yet.
    roster = world.get_component(eid, FleetRoster)
    hull = (
        roster.ships[0].color if roster and roster.ships
        else (th.ACCENT_PINK if is_local else th.ACCENT_CYAN)
    )
    edge = th.ACCENT_PINK if is_local else th.ACCENT_CYAN

    pygame.draw.polygon(screen, hull, pts)
    pygame.draw.polygon(screen, edge, pts, 2)

    # Name label below ship.
    name_comp = world.get_component(eid, Name)
    if name_comp is not None and name_comp.name:
        label = th.Fonts.mono_small.render(
            name_comp.name, True, th.TEXT,
        )
        lx = sx - label.get_width() // 2
        ly = sy + int(0.9 * TILE_PX)
        screen.blit(label, (lx, ly))


<<<<<<< HEAD
def _draw_cannonballs(screen: pygame.Surface, to_screen, balls: list) -> None:
    """Draw each in-flight cannonball as a shadow + arcing ball.

    Top-down visual trick: the "arc" is shown by scaling the ball
    larger and drawing it slightly offset upward (negative screen-y)
    at the arc peak. The shadow stays at the ground position.
    """
    MAX_ARC_LIFT_PX = int(TILE_PX * 1.2)   # max screen-y offset at peak
    BASE_BALL_R = max(4, TILE_PX // 8)

    for ball in balls:
        t = ball["elapsed"] / max(0.001, ball["flight_time"])
        t = max(0.0, min(1.0, t))

        # Ground (shadow) position — straight lerp.
        gx = ball["start_x"] + (ball["end_x"] - ball["start_x"]) * t
        gy = ball["start_y"] + (ball["end_y"] - ball["start_y"]) * t
        sx, sy = to_screen(gx, gy)

        # Arc height factor (parabola peaking at t=0.5).
        h = 4.0 * t * (1.0 - t)

        # Shadow — small translucent dark ellipse on the ground.
        shadow_r = max(3, int(BASE_BALL_R * (0.5 + 0.5 * (1.0 - h))))
        shadow_surf = pygame.Surface((shadow_r * 2, shadow_r), pygame.SRCALPHA)
        pygame.draw.ellipse(shadow_surf, (0, 0, 0, 100),
                            (0, 0, shadow_r * 2, shadow_r))
        screen.blit(shadow_surf, (sx - shadow_r, sy - shadow_r // 2))

        # Ball — grows at peak, lifts off screen.
        lift_px = int(MAX_ARC_LIFT_PX * h)
        ball_r = max(3, int(BASE_BALL_R * (0.7 + 0.8 * h)))
        ball_color = (
            int(255 * (1.0 - h * 0.3)),   # slightly cooler at peak
            int(230 * (1.0 - h * 0.5)),
            int(80 + 120 * h),
        )
        pygame.draw.circle(screen, ball_color,
                           (sx, sy - lift_px), ball_r)
        pygame.draw.circle(screen, (255, 255, 255),
                           (sx, sy - lift_px), ball_r, 1)


def _draw_hud(renderer, screen: pygame.Surface, world, local_id: int) -> None:
    """Top-left readout: speed, heading, cannon status, online ships."""
    phys = world.get_component(local_id, ShipPhysics)
    heading = world.get_component(local_id, Heading)
    cannon = world.get_component(local_id, CannonReady)
=======
def _draw_hud(renderer, screen: pygame.Surface, world, local_id: int) -> None:
    """Top-left readout: speed, heading, online ships."""
    phys = world.get_component(local_id, ShipPhysics)
    heading = world.get_component(local_id, Heading)
>>>>>>> e9eab24 (nuts lobby)
    online = sum(1 for _ in world.query(SeaPosition, Heading, ShipPhysics))

    lines: list[tuple[str, tuple[int, int, int]]] = []
    if phys is not None:
        speed_pct = int(abs(phys.speed) / max(0.1, phys.max_forward) * 100)
        sign = "FWD" if phys.speed > 0.05 else (
            "REV" if phys.speed < -0.05 else "---"
        )
        lines.append((f"SPEED  {sign} {speed_pct:>3d}%", th.TEXT))
    if heading is not None:
<<<<<<< HEAD
        deg = math.degrees(heading.angle) % 360
        lines.append((f"HEADING {deg:>5.0f}°", th.TEXT_DIM))
    if cannon is not None:
        if cannon.reload_remaining > 0:
            pct = cannon.reload_remaining / cannon.RELOAD_SECS
            bar = "█" * int((1.0 - pct) * 10) + "░" * int(pct * 10)
            lines.append((
                f"CANNON  [{bar}] {cannon.reload_remaining:.1f}s",
                th.ACCENT_PINK_DIM,
            ))
        else:
            lines.append(("CANNON  ██████████  READY", th.ACCENT_GREEN))
    lines.append((f"SHIPS ONLINE  {online}", th.ACCENT_CYAN))
    lines.append(("[W/S] throttle  [A/D] turn  [SPC] fire  [Esc] quit",
                  th.TEXT_MUTED))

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
        s = th.Fonts.mono_small.render(text, True, color)
        screen.blit(s, (bg.x + 8, bg.y + 6 + i * 22))
