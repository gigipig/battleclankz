"""Shared pygame input handling for solo + MP battle phases.

Click-driven only — no typed coordinates. Solo and MP both consume these
helpers and dispatch the resulting key_action / shot / own_click triple.

QUIT and Escape both surface as `key_action == "quit"` so the caller (not
this module) decides whether that means SystemExit (solo) or "return to
lobby" (MP).
"""

from __future__ import annotations

import pygame

from engine.battle_renderer import BattleRenderer
from engine.items import INVENTORY_SIZE


def handle_battle_input(
    renderer: BattleRenderer,
) -> tuple[tuple[int, int] | None, tuple[int, int] | None, str | None]:
    """Drain pygame events for the BATTLE phase.

    Returns ``(shot_coords, own_click_coords, key_action)``:
      * ``shot_coords`` — left-click on the enemy (top) grid
      * ``own_click_coords`` — left-click on your own (bottom) grid (powerups)
      * ``key_action`` — one of:
          ``'item_0'..'item_7'``  inventory slot select (1-8 hotkey or click)
          ``'item_clear'``        clear selection (Q)
          ``'discard'``           discard selected slot (X)
          ``'discard_<n>'``       right-click inventory slot
          ``'powerup_<n>'``       click powerup-strip slot
          ``'btn_end_turn' | 'btn_powerup' | 'btn_retreat' | 'btn_options'``
          ``'quit'``              QUIT event or Escape pressed
    """
    shot = None
    own_click = None
    key_action = None

    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            return shot, own_click, "quit"

        if event.type == pygame.VIDEORESIZE:
            renderer.on_resize(event.w, event.h)
            continue

        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                return shot, own_click, "quit"
            if pygame.K_1 <= event.key <= pygame.K_9:
                digit = event.key - pygame.K_0
                if 1 <= digit <= min(INVENTORY_SIZE, 9):
                    key_action = f"item_{digit - 1}"
                continue
            if event.key == pygame.K_q:
                key_action = "item_clear"
            elif event.key == pygame.K_x:
                key_action = "discard"
            elif event.key == pygame.K_p:
                key_action = "btn_powerup"
            elif event.key == pygame.K_r:
                key_action = "btn_retreat"
            elif event.key == pygame.K_TAB:
                key_action = "btn_options"

        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            mx, my = event.pos
            btn = renderer.button_at(mx, my)
            if btn is not None:
                key_action = f"btn_{btn}"
                continue
            pidx = renderer.powerup_slot_at(mx, my)
            if pidx is not None:
                key_action = f"powerup_{pidx}"
                continue
            iidx = renderer.inventory_slot_at(mx, my)
            if iidx is not None:
                key_action = f"item_{iidx}"
                continue

            grid_side = renderer.which_grid(mx, my)
            if grid_side == "top":
                coords = renderer.screen_to_grid(mx, my, "top")
                if coords is not None:
                    shot = coords
            elif grid_side == "bottom":
                coords = renderer.screen_to_grid(mx, my, "bottom")
                if coords is not None:
                    own_click = coords

        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
            iidx = renderer.inventory_slot_at(*event.pos)
            if iidx is not None:
                key_action = f"discard_{iidx}"

    return shot, own_click, key_action
