"""Server-side AI driver — runs an NPC entity inside a Server.

Bot model for solo and (later) lobby NPCs: the AI lives on the server
side, reads world state directly, and applies actions through
``Server.apply_as`` (the no-connection variant of ``_handle_action``).

Solo: instantiated at setup with the player's id as ``target_id``.
Calls ``take_turn()`` on the NPC's turn; the server broadcasts the
resulting events to the player Client like any other action.

Lobby: each NPC encountered will get its own AIDriver, all sharing the
same Server. The driver only needs the entities it acts on, so it
slots in cleanly under multi-player conditions.

What the driver owns:
  * AIState (difficulty + memory of past shots)
  * NPC's inventory (the NPC entity has an ``Inventory`` component on
    server side, populated at setup with a small starting weapons set)
  * Bus subscriptions on the server's bus to update AIState (via
    ShotFired) and roll loot from chest reveals (via ChestRevealed).

What the driver doesn't do:
  * Place ships — solo's setup pre-places the NPC's fleet randomly.
  * Powerups — current solo NPCs only fire weapons. Adding a "use
    shield when hurt" heuristic later is a one-method extension.
"""

from __future__ import annotations

import random

from engine.actions import UseWeaponAction
from engine.ai import AIState, ai_pick_shot, ai_update_after_shot
from engine.events import ChestRevealed, ShotFired
from engine.items import Inventory, roll_chest_loot

from entities.components import Fleet


class AIDriver:
    """One bot driving one NPC entity on a Server."""

    def __init__(self, server, npc_id: int, player_id: int,
                 ai_state: AIState | None = None,
                 weapon_chance: float = 0.30) -> None:
        self.server = server
        self.npc_id = npc_id
        self.player_id = player_id
        self.ai_state = ai_state or AIState(difficulty="medium")
        self.weapon_chance = weapon_chance

        # Subscribe to server bus to update AI memory + roll chest loot.
        # Both fire BEFORE broadcast, but that ordering is irrelevant —
        # the AI driver doesn't share state with subscribers on client
        # bus instances.
        server.engine.bus.on(ShotFired, self._on_shot)
        server.engine.bus.on(ChestRevealed, self._on_chest)

    # ------------------------------------------------------------------
    # Bus reactions — keep AI state aligned with server reality
    # ------------------------------------------------------------------

    def _on_shot(self, event: ShotFired) -> None:
        if event.shooter_id != self.npc_id:
            return
        # ai_update_after_shot wants segment list on a sink so it can
        # purge that ship from its hunt-mode targets. Server has the
        # player's fleet directly.
        sunk_segs = None
        if event.sunk_ship:
            player_fleet = self.server.engine.world.get_component(
                self.player_id, Fleet,
            )
            if player_fleet is not None:
                for ship in player_fleet.grid.ships:
                    if ship.name == event.sunk_ship:
                        sunk_segs = ship.segments
                        break
        ai_update_after_shot(
            self.ai_state, event.x, event.y, event.hit, sunk_segs,
        )

    def _on_chest(self, event: ChestRevealed) -> None:
        # NPC reveals a chest on player's grid → roll loot for NPC.
        # Only `item` outcomes matter (NPCs don't spend gold/dice).
        if event.shooter_id != self.npc_id:
            return
        npc_inv = self.server.engine.world.get_component(
            self.npc_id, Inventory,
        )
        if npc_inv is None:
            return
        loot = roll_chest_loot()
        if loot.get("type") == "item" and npc_inv.has_empty_slot():
            npc_inv.add_item(loot["item"])

    # ------------------------------------------------------------------
    # Turn entry point
    # ------------------------------------------------------------------

    def take_turn(self) -> None:
        """Pick + apply one shot. Caller decides when to call (server
        TurnChanged event puts the NPC on the clock).

        Returns silently on no-op (no available targets, no fleet).
        """
        npc_fleet = self.server.engine.world.get_component(
            self.npc_id, Fleet,
        )
        if npc_fleet is None:
            return
        shot = ai_pick_shot(self.ai_state, npc_fleet.grid)
        if shot is None:
            return
        x, y = shot

        # 30% chance to fire a special weapon (matches solo's NPC AI).
        # Standard-shot effect is excluded so the AI doesn't waste
        # "specials" on a one-tile shot it would have made anyway.
        weapon = None
        npc_inv = self.server.engine.world.get_component(
            self.npc_id, Inventory,
        )
        if npc_inv and random.random() < self.weapon_chance:
            specials = [
                w for _, w in npc_inv.get_weapons()
                if w.effect != "single_shot"
            ]
            if specials:
                weapon = random.choice(specials)

        weapon_id = weapon.item_id if weapon else "standard_shot"
        action = UseWeaponAction(
            entity_id=self.npc_id, target_id=self.player_id,
            x=x, y=y, weapon_id=weapon_id,
        )
        result = self.server.apply_as(self.npc_id, action)
        # Consume on success (matches solo's per-charge weapon model).
        if result.succeeded and weapon and weapon.is_consumable:
            if npc_inv is not None:
                npc_inv.consume(weapon)

    # ------------------------------------------------------------------
    # Per-round reset — caller invokes when a new match round starts
    # ------------------------------------------------------------------

    def reset_for_new_round(self, ai_state: AIState | None = None) -> None:
        """Clear AI memory at round start. Inventory persists per the
        solo design (the NPC keeps its weapons across rounds within a
        run); pass a fresh AIState if difficulty changed."""
        if ai_state is not None:
            self.ai_state = ai_state
        else:
            self.ai_state = AIState(difficulty=self.ai_state.difficulty)
