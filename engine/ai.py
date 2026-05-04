"""NPC AI for battleships — shot selection logic.

Three difficulty levels:
  - easy:   pure random (pick any unknown tile)
  - medium: hunt mode (random until hit, then try adjacent)
  - hard:   hunt+target (follow the line after two adjacent hits)
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from engine.grid import BattleGrid, TileState, GRID_SIZE


@dataclass
class AIState:
    """Tracks AI decision-making state between turns."""
    difficulty: str = "medium"
    # Hunt mode: tiles to investigate after a hit
    hunt_queue: list[tuple[int, int]] = field(default_factory=list)
    # All hits so far (for target mode)
    hits: list[tuple[int, int]] = field(default_factory=list)


def ai_pick_shot(state: AIState, tracking: BattleGrid) -> tuple[int, int] | None:
    """Choose where to shoot next. Returns (x, y) or None if no valid targets."""
    if state.difficulty == "easy":
        return _pick_random(tracking)
    elif state.difficulty == "medium":
        return _pick_hunt(state, tracking)
    else:  # hard
        return _pick_hunt_target(state, tracking)


def ai_update_after_shot(state: AIState, x: int, y: int, hit: bool, sunk_ship_segments: list[tuple[int, int]] | None = None) -> None:
    """Update AI state after a shot result.

    If a ship was sunk, pass its segments so the AI clears those
    hits from its tracking state and stops hunting around them.
    """
    if hit:
        state.hits.append((x, y))
        # Add adjacent tiles to hunt queue
        for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]:
            nx, ny = x + dx, y + dy
            if 0 <= nx < GRID_SIZE and 0 <= ny < GRID_SIZE:
                if (nx, ny) not in state.hunt_queue:
                    state.hunt_queue.append((nx, ny))

    if sunk_ship_segments:
        # Remove sunk ship's hits from tracking — stop hunting them
        seg_set = set(sunk_ship_segments)
        state.hits = [h for h in state.hits if h not in seg_set]
        state.hunt_queue = [h for h in state.hunt_queue if h not in seg_set]


def _is_shootable(tile: TileState) -> bool:
    """Tiles the AI can still fire at — UNKNOWN (untouched) or
    DAMAGED (a shielded shot that didn't destroy)."""
    return tile == TileState.UNKNOWN or tile == TileState.DAMAGED


def _pick_random(tracking: BattleGrid) -> tuple[int, int] | None:
    """Pick a random shootable tile. DAMAGED tiles get priority — they
    are guaranteed ship segments that just need finishing."""
    damaged: list[tuple[int, int]] = []
    unknowns: list[tuple[int, int]] = []
    for row in range(tracking.size):
        for col in range(tracking.size):
            tile = tracking.tracking[row][col]
            if tile == TileState.DAMAGED:
                damaged.append((col, row))
            elif tile == TileState.UNKNOWN:
                unknowns.append((col, row))
    if damaged:
        return random.choice(damaged)
    if not unknowns:
        return None
    return random.choice(unknowns)


def _pick_hunt(state: AIState, tracking: BattleGrid) -> tuple[int, int] | None:
    """Hunt mode: try hunt queue first, else random."""
    while state.hunt_queue:
        x, y = state.hunt_queue.pop(0)
        if _is_shootable(tracking.tracking[y][x]):
            return x, y
    return _pick_random(tracking)


def _pick_hunt_target(state: AIState, tracking: BattleGrid) -> tuple[int, int] | None:
    """Hunt+target: if we have 2+ adjacent hits, follow the line."""
    if len(state.hits) >= 2:
        last = state.hits[-1]
        prev = state.hits[-2]
        dx = last[0] - prev[0]
        dy = last[1] - prev[1]

        if abs(dx) + abs(dy) == 1:
            nx, ny = last[0] + dx, last[1] + dy
            if 0 <= nx < GRID_SIZE and 0 <= ny < GRID_SIZE:
                if _is_shootable(tracking.tracking[ny][nx]):
                    return nx, ny
            nx, ny = prev[0] - dx, prev[1] - dy
            if 0 <= nx < GRID_SIZE and 0 <= ny < GRID_SIZE:
                if _is_shootable(tracking.tracking[ny][nx]):
                    return nx, ny

    return _pick_hunt(state, tracking)
