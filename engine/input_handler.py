"""Input handler — translates raw pygame events into game Actions.

State-aware: different game states have different key mappings.
The handler doesn't execute anything — it returns an Action that the
game loop validates and executes. This keeps input cleanly separated
from game logic and makes remapping/rebinding trivial.
"""

from __future__ import annotations

import pygame
from engine.actions import Action, MoveAction, WaitAction


# ---------------------------------------------------------------------------
# Key mappings — easily extended or loaded from config
# ---------------------------------------------------------------------------

MOVE_KEYS = {
    # Arrow keys
    pygame.K_UP: (0, -1),
    pygame.K_DOWN: (0, 1),
    pygame.K_LEFT: (-1, 0),
    pygame.K_RIGHT: (1, 0),
    # Vi keys
    pygame.K_k: (0, -1),
    pygame.K_j: (0, 1),
    pygame.K_h: (-1, 0),
    pygame.K_l: (1, 0),
    # Diagonals (vi)
    pygame.K_y: (-1, -1),
    pygame.K_u: (1, -1),
    pygame.K_b: (-1, 1),
    pygame.K_n: (1, 1),
    # Numpad
    pygame.K_KP8: (0, -1),
    pygame.K_KP2: (0, 1),
    pygame.K_KP4: (-1, 0),
    pygame.K_KP6: (1, 0),
    pygame.K_KP7: (-1, -1),
    pygame.K_KP9: (1, -1),
    pygame.K_KP1: (-1, 1),
    pygame.K_KP3: (1, 1),
}

WAIT_KEYS = {
    pygame.K_PERIOD,
    pygame.K_KP5,
}


# ---------------------------------------------------------------------------
# Handler
# ---------------------------------------------------------------------------

def handle_input(player_id: int) -> Action | None:
    """Process pygame events and return an Action or None.

    Returns None if no action-producing input occurred (mouse move,
    window resize, etc.). The game loop should only advance the turn
    when an Action is returned.
    """
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            raise SystemExit()

        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                raise SystemExit()

            if event.key in MOVE_KEYS:
                dx, dy = MOVE_KEYS[event.key]
                return MoveAction(entity_id=player_id, dx=dx, dy=dy)

            if event.key in WAIT_KEYS:
                return WaitAction(entity_id=player_id)

    return None
