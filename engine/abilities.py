"""Weapon-effect helpers — pure functions that mutate two grids and emit
events through the bus.

Lives in `engine/` (not `main.py`) so `engine.actions.UseWeaponAction` can
import without a circular dep, and so the multiplayer loop can dispatch the
same effects.

Every helper goes through ``_fire_at_tile`` so each affected tile emits the
same ``ShotFired`` (and ``ChestRevealed``) events as a direct shot. This
guarantees gold, streaks, and visual effects fire identically for area
weapons and direct hits — see ``analysis.md`` §2 #1/#2/#13.
"""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from engine.events import ShotFired, ChestRevealed
from engine.grid import BattleGrid, TileState

if TYPE_CHECKING:
    from engine.events import EventBus
    from engine.items import Item


# ---------------------------------------------------------------------------
# Single-tile primitive
# ---------------------------------------------------------------------------

def _fire_at_tile(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
) -> tuple[bool, str | None, bool]:
    """Fire a single shot at (x,y). Returns (hit, sunk_name, chest_found)."""
    if not target_grid.in_bounds(x, y):
        return False, None, False
    # Allow re-firing on DAMAGED — area weapons that catch a previously
    # shielded tile finish it off the same way a manual second shot would.
    if shooter_grid.tracking[y][x] not in (TileState.UNKNOWN, TileState.DAMAGED):
        return False, None, False  # already shot
    result, sunk, chest_found = target_grid.receive_shot(x, y)
    if result == TileState.UNKNOWN:
        return False, None, False
    if result == TileState.SHIELDED:
        shooter_grid.tracking[y][x] = TileState.DAMAGED
        bus.emit(ShotFired(
            shooter_id=shooter_id,
            target_id=target_id,
            x=x, y=y,
            hit=False,
            sunk_ship="",
            length=0,
            damaged=True,
        ))
        return False, None, False
    shooter_grid.tracking[y][x] = result
    is_hit = result == TileState.HIT
    sunk_name = sunk.name if sunk else ""
    sunk_length = sunk.length if sunk else 0
    bus.emit(ShotFired(
        shooter_id=shooter_id,
        target_id=target_id,
        x=x, y=y,
        hit=is_hit,
        sunk_ship=sunk_name,
        length=sunk_length,
    ))
    if chest_found:
        bus.emit(ChestRevealed(shooter_id=shooter_id, x=x, y=y))
    return is_hit, sunk_name or None, chest_found


# ---------------------------------------------------------------------------
# Area / chain helpers
# ---------------------------------------------------------------------------

def apply_area_effect(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    tiles: list[tuple[int, int]],
    weapon_name: str,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
) -> list[str]:
    messages = []
    hits = 0
    sunk_names = []
    for tx, ty in tiles:
        hit, sunk_name, _ = _fire_at_tile(
            target_grid, shooter_grid, tx, ty,
            bus, shooter_id, target_id,
        )
        if hit:
            hits += 1
        if sunk_name:
            sunk_names.append(sunk_name)
    if hits:
        messages.append(f"{weapon_name}: {hits} hit(s)!")
    else:
        messages.append(f"{weapon_name}: all miss!")
    for name in sunk_names:
        messages.append(f"{name} SUNK!")
    return messages


def apply_napalm_chain(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
    chance: float = 0.65,
    max_chain: int = 3,
    label: str = "Napalm",
) -> list[str]:
    """Infectious tile-spread: each step has `chance` to ignite an adjacent
    unknown tile, repeating up to `max_chain` times."""
    messages: list[str] = []
    visited: set[tuple[int, int]] = {(x, y)}
    cx, cy = x, y
    for _ in range(max_chain):
        if random.random() >= chance:
            break
        adjacents = []
        for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]:
            nx, ny = cx + dx, cy + dy
            if (nx, ny) in visited:
                continue
            if not target_grid.in_bounds(nx, ny):
                continue
            if shooter_grid.tracking[ny][nx] != TileState.UNKNOWN:
                continue
            adjacents.append((nx, ny))
        if not adjacents:
            break
        sx, sy = random.choice(adjacents)
        visited.add((sx, sy))
        hit, sunk_name, _ = _fire_at_tile(
            target_grid, shooter_grid, sx, sy, bus, shooter_id, target_id,
        )
        coord = f"{chr(65 + sx)}{sy + 1}"
        if hit:
            messages.append(f"{label} spreads to {coord} — HIT!")
            if sunk_name:
                messages.append(f"{sunk_name} SUNK by {label}!")
        else:
            messages.append(f"{label} spreads to {coord} — miss")
        cx, cy = sx, sy
    return messages


def apply_scatter(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
    min_extra: int = 1,
    max_extra: int = 2,
) -> list[str]:
    """Hit target + min..max random adjacent unknown tiles."""
    extra_count = random.randint(min_extra, max_extra)
    adjacents = []
    for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0),
                   (-1, -1), (1, -1), (-1, 1), (1, 1)]:
        nx, ny = x + dx, y + dy
        if target_grid.in_bounds(nx, ny) and shooter_grid.tracking[ny][nx] == TileState.UNKNOWN:
            adjacents.append((nx, ny))
    random.shuffle(adjacents)
    tiles = adjacents[:extra_count]
    return apply_area_effect(
        target_grid, shooter_grid, tiles, "Scatter Shot",
        bus, shooter_id, target_id,
    )


def apply_blast(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    radius: int,
    weapon_name: str,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
) -> list[str]:
    """Blast in a radius x radius area centered on (x, y), excluding center."""
    half = radius // 2
    tiles = []
    for dy in range(-half, half + 1):
        for dx in range(-half, half + 1):
            if dx == 0 and dy == 0:
                continue
            tiles.append((x + dx, y + dy))
    return apply_area_effect(
        target_grid, shooter_grid, tiles, weapon_name,
        bus, shooter_id, target_id,
    )


def apply_clear_row(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    y: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
    label: str = "Broadside",
) -> list[str]:
    tiles = [(c, y) for c in range(target_grid.size)]
    return apply_area_effect(
        target_grid, shooter_grid, tiles, label,
        bus, shooter_id, target_id,
    )


def apply_clear_col(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
    label: str = "Torpedo Salvo",
) -> list[str]:
    tiles = [(x, r) for r in range(target_grid.size)]
    return apply_area_effect(
        target_grid, shooter_grid, tiles, label,
        bus, shooter_id, target_id,
    )


def apply_carpet_bomb(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
    label: str = "Carpet Bomb",
) -> list[str]:
    tiles = [(x + dx, y) for dx in range(-2, 3) if dx != 0]
    return apply_area_effect(
        target_grid, shooter_grid, tiles, label,
        bus, shooter_id, target_id,
    )


def apply_cross_strike(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
    label: str = "Kraken's Grasp",
) -> list[str]:
    tiles = [(x + dx, y + dy) for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]]
    return apply_area_effect(
        target_grid, shooter_grid, tiles, label,
        bus, shooter_id, target_id,
    )


def apply_random_barrage(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
    count: int = 6,
    label: str = "Meteor Shower",
) -> list[str]:
    candidates = [
        (cx, cy)
        for cy in range(target_grid.size)
        for cx in range(target_grid.size)
        if shooter_grid.tracking[cy][cx] == TileState.UNKNOWN
    ]
    random.shuffle(candidates)
    return apply_area_effect(
        target_grid, shooter_grid, candidates[:count], label,
        bus, shooter_id, target_id,
    )


def apply_clear_diag(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
    label: str = "Tidal Wave",
    half_len: int = 4,
) -> list[str]:
    """Both diagonals through (x,y), clipped to ±half_len so the effect
    stays in line with other epic-rarity weapons (kraken=5, meteor=6,
    siege_roller=10). Default ±4 caps the tile count near 16."""
    n = target_grid.size
    tiles: list[tuple[int, int]] = []
    for d in range(-half_len, half_len + 1):
        if d == 0:
            continue
        a, b = x + d, y + d
        if 0 <= a < n and 0 <= b < n:
            tiles.append((a, b))
        a, b = x + d, y - d
        if 0 <= a < n and 0 <= b < n:
            tiles.append((a, b))
    return apply_area_effect(
        target_grid, shooter_grid, tiles, label,
        bus, shooter_id, target_id,
    )


def apply_chain_jump(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
    jumps: int = 2,
    radius: int = 3,
    label: str = "Chain Lightning",
) -> list[str]:
    """Walking jumps: pick an unknown tile within `radius` of the previous
    strike, repeat. Falls back to any unknown if nothing nearby — keeps
    the chain feeling connected instead of teleporting across the grid."""
    n = target_grid.size

    def unknowns_near(cx: int, cy: int, used: set[tuple[int, int]]) -> list[tuple[int, int]]:
        return [
            (nx, ny)
            for ny in range(max(0, cy - radius), min(n, cy + radius + 1))
            for nx in range(max(0, cx - radius), min(n, cx + radius + 1))
            if (nx, ny) not in used
            and (nx, ny) != (cx, cy)
            and shooter_grid.tracking[ny][nx] == TileState.UNKNOWN
        ]

    used: set[tuple[int, int]] = {(x, y)}
    chain_tiles: list[tuple[int, int]] = []
    cx, cy = x, y
    for _ in range(jumps):
        nearby = unknowns_near(cx, cy, used)
        if not nearby:
            # Fall back to any unknown so the weapon doesn't fizzle.
            nearby = [
                (gx, gy)
                for gy in range(n) for gx in range(n)
                if (gx, gy) not in used
                and shooter_grid.tracking[gy][gx] == TileState.UNKNOWN
            ]
            if not nearby:
                break
        nx, ny = random.choice(nearby)
        chain_tiles.append((nx, ny))
        used.add((nx, ny))
        cx, cy = nx, ny
    return apply_area_effect(
        target_grid, shooter_grid, chain_tiles, label,
        bus, shooter_id, target_id,
    )


def apply_blast_chain(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
    recurse_chance: float = 0.5,
    max_recursions: int = 2,
) -> list[str]:
    msgs = apply_blast(
        target_grid, shooter_grid, x, y, 3, "Void Implosion",
        bus, shooter_id, target_id,
    )
    footprint = [(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    for (tx, ty) in footprint:
        if not target_grid.in_bounds(tx, ty):
            continue
        if max_recursions <= 0:
            break
        if shooter_grid.tracking[ty][tx] != TileState.HIT:
            continue
        if random.random() >= recurse_chance:
            continue
        max_recursions -= 1
        msgs.append(f"Implosion echoes at {chr(65 + tx)}{ty + 1}!")
        msgs.extend(apply_blast(
            target_grid, shooter_grid, tx, ty, 3, "Void Echo",
            bus, shooter_id, target_id,
        ))
    return msgs


# ---------------------------------------------------------------------------
# Reveal helpers (no damage)
# ---------------------------------------------------------------------------

def apply_sonar(target_grid: BattleGrid, x: int, y: int) -> list[str]:
    """Reveal whether ships exist in a 3x3 area. No damage."""
    found = 0
    for dy in range(-1, 2):
        for dx in range(-1, 2):
            nx, ny = x + dx, y + dy
            if target_grid.in_bounds(nx, ny):
                if target_grid.own[ny][nx] == TileState.SHIP:
                    found += 1
    if found:
        return [f"Sonar: {found} ship segment(s) detected nearby!"]
    return ["Sonar: area clear — no ships detected."]


def apply_scout(target_grid: BattleGrid, x: int, y: int) -> list[str]:
    """Wider 5x5 scan; reports segments found."""
    found = 0
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            nx, ny = x + dx, y + dy
            if target_grid.in_bounds(nx, ny):
                if target_grid.own[ny][nx] == TileState.SHIP:
                    found += 1
    if found:
        return [f"Outpost: {found} enemy segment(s) within 5x5 perimeter!"]
    return ["Outpost: no enemy segments in sight."]


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def dispatch(
    effect: str,
    is_hit: bool,
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: "EventBus",
    shooter_id: int,
    target_id: int,
    weapon: "Item | None" = None,
) -> list[str]:
    """Single dispatch table for every weapon effect."""
    extra = (weapon.extra if weapon is not None else None) or {}
    if effect == "napalm_chain":
        return apply_napalm_chain(
            target_grid, shooter_grid, x, y, bus, shooter_id, target_id,
            chance=float(extra.get("chance", 0.65)),
            max_chain=int(extra.get("max_chain", 3)),
            label=(weapon.name if weapon else "Napalm"),
        )
    elif effect == "scatter":
        return apply_scatter(
            target_grid, shooter_grid, x, y, bus, shooter_id, target_id,
            min_extra=int(extra.get("min_extra", 1)),
            max_extra=int(extra.get("max_extra", 2)),
        )
    elif effect == "blast_3x3":
        return apply_blast(
            target_grid, shooter_grid, x, y, 3,
            weapon.name if weapon else "Blast",
            bus, shooter_id, target_id,
        )
    elif effect == "blast_5x5":
        return apply_blast(
            target_grid, shooter_grid, x, y, 5,
            weapon.name if weapon else "Hellfire Barrage",
            bus, shooter_id, target_id,
        )
    elif effect == "blast_3x3_chain":
        return apply_blast_chain(
            target_grid, shooter_grid, x, y, bus, shooter_id, target_id,
            recurse_chance=float(extra.get("recurse_chance", 0.5)),
            max_recursions=int(extra.get("max_recursions", 2)),
        )
    elif effect == "clear_row":
        return apply_clear_row(
            target_grid, shooter_grid, y, bus, shooter_id, target_id,
            label=(weapon.name if weapon else "Broadside"),
        )
    elif effect == "clear_col":
        return apply_clear_col(
            target_grid, shooter_grid, x, bus, shooter_id, target_id,
            label=(weapon.name if weapon else "Torpedo Salvo"),
        )
    elif effect == "carpet_bomb":
        return apply_carpet_bomb(
            target_grid, shooter_grid, x, y, bus, shooter_id, target_id,
            label=(weapon.name if weapon else "Carpet Bomb"),
        )
    elif effect == "cross_strike":
        return apply_cross_strike(
            target_grid, shooter_grid, x, y, bus, shooter_id, target_id,
            label=(weapon.name if weapon else "Kraken's Grasp"),
        )
    elif effect == "random_barrage":
        return apply_random_barrage(
            target_grid, shooter_grid, x, y, bus, shooter_id, target_id,
            count=int(extra.get("count", 6)),
            label=(weapon.name if weapon else "Meteor Shower"),
        )
    elif effect == "clear_diag":
        return apply_clear_diag(
            target_grid, shooter_grid, x, y, bus, shooter_id, target_id,
            label=(weapon.name if weapon else "Tidal Wave"),
            half_len=int(extra.get("half_len", 4)),
        )
    elif effect == "chain_jump":
        return apply_chain_jump(
            target_grid, shooter_grid, x, y, bus, shooter_id, target_id,
            jumps=int(extra.get("jumps", 2)),
            radius=int(extra.get("radius", 3)),
            label=(weapon.name if weapon else "Chain Lightning"),
        )
    elif effect == "sonar":
        return apply_sonar(target_grid, x, y)
    elif effect == "scout":
        return apply_scout(target_grid, x, y)
    return []
