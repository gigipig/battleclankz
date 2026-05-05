"""LAN 1v1 multiplayer — server-authoritative.

Host process owns a ``Server`` with two clients connected:
  * the host's own player on a ``LocalConnection`` (in-process queue)
  * the joiner on a ``TCPConnection`` (wraps ``network.peer.Peer``)

Joiner process owns one ``Client`` connected to the host's server over
TCP. Both clients hold a passive ``view`` world (``Client.view``) that
the renderer + audio handlers (``engine/handlers.py``) read from. The
view is mutated only by replaying server events (``engine/replay.py``).

Authority model:
  * **Server** owns the only authoritative grid state — ships, hits,
    shields, chests, turn-end logic. Combat actions
    (``UseWeapon``/``Shield``/``Move``/``Repair``/``Reveal``) +
    placement (``PlaceShipAction``) go to the server, applied via
    ``Engine.apply``, events broadcast back.
  * **Client** owns its private inventory + currency + shop offerings.
    Buy/Sell/Reroll apply to the client's view world directly — the
    server has no opinion on shopping.
  * Inventory consumption happens on the client *after* the server's
    ack confirms the action, so a rejected shot doesn't burn a charge.

Wire frames (from ``engine/server.py``):
  * ``KIND_ACTION`` — client → server: serialized Action
  * ``KIND_ACK``    — server → originator: ActionResult summary
  * ``KIND_EVENT``  — server → client(s): serialized Event

Plus the ``KIND_HELLO`` exchange happens once before the server takes
ownership of the TCP socket (so both sides agree on protocol version,
content hash, names, and seed for the first-turn decision).

Phase coordination:
  * Placement → Battle: server emits ``AllShipsPlaced`` once both
    fleets are placed (PlaceShipAction's enhanced check).
  * Battle → Shop: server emits ``BattleOver`` when one fleet is sunk.
  * Shop → next round: each client sends ``SignalReadyAction`` on
    SPACE; server tallies and emits ``PhaseChanged(phase="placement")``
    when both have signalled.
"""

from __future__ import annotations

import random
import sys
import time
from typing import Optional

import pygame

from engine import data_loader
from engine.actions import (
    BuyAction, EndTurnAction, MoveShipAction, PlaceChestAction,
    PlaceShipAction, RepairAction, RerollShopAction, RevealShipAction,
    SellAction, ShieldAction, ShieldAllAction, SignalReadyAction,
    UseWeaponAction,
)
from engine.audio import MUSIC_END_EVENT, load_all_audio
from engine.battle_renderer import BattleRenderer
from engine.client import Client
from engine.events import (
    AllShipsPlaced, BattleOver, ChestRevealed, MissesCleared,
    PhaseChanged, ShipRevealed, ShotFired, TurnChanged,
)
from engine.grid import (
    BattleGrid, TileState, load_ship_templates, starting_roster,
)
from engine.handlers import (
    HandlerContext, make_on_battle_over, make_on_chest,
    make_on_misses_cleared, make_on_ship_revealed, make_on_shot,
)
from engine.input import handle_battle_input
from engine.items import (
    Currency, Inventory, get_shop_items, load_item_catalog,
)
from engine.server import Server
from engine.transport import TCPConnection, make_local_pair

from entities.components import Fleet, FleetRoster, Name, Player

from network import protocol
from network.peer import (
    DEFAULT_PORT, Peer, client_connect, host_listen, local_ip_guess,
)


# Stored once by run_multiplayer so inner helpers can advance the battle
# playlist on MUSIC_END_EVENT without threading the audio manager
# through every signature.
_AUDIO = None


def _drain_music_events() -> None:
    if _AUDIO is None:
        return
    if pygame.event.get(MUSIC_END_EVENT):
        _AUDIO.advance_battle_music()


# ---------------------------------------------------------------------------
# Wait/transition screens
# ---------------------------------------------------------------------------

def _draw_wait_screen(renderer: BattleRenderer, screen: pygame.Surface,
                      title: str, subtitle: str = "") -> None:
    from engine.battle_renderer import COLORS
    renderer._draw_background(screen, "menu_bg")
    t = renderer.font_large.render(title, True, COLORS["text"])
    screen.blit(t, (renderer.win_w // 2 - t.get_width() // 2,
                    renderer.win_h // 2 - 40))
    if subtitle:
        s = renderer.font.render(subtitle, True, COLORS["text_dim"])
        screen.blit(s, (renderer.win_w // 2 - s.get_width() // 2,
                        renderer.win_h // 2 + 20))
    pygame.display.flip()


# ---------------------------------------------------------------------------
# Setup helpers
# ---------------------------------------------------------------------------

def _build_server(my_name: str, opp_name: str, templates: list,
                  peer: Peer) -> tuple[Server, "LocalConnection", int, int]:
    """Host-only: build the Server with two player entities + connect both
    clients (host = local; joiner = TCP).

    Returns (server, host_local_conn, host_id=1, joiner_id=2). The
    `host_local_conn` is the LocalConnection the host's Client wraps.
    """
    server = Server()
    server.engine.world.set_resource("ship_templates", templates)

    host_id = server.engine.world.create_entity()       # 1
    joiner_id = server.engine.world.create_entity()     # 2

    server.engine.world.add_component(host_id, Player())
    server.engine.world.add_component(host_id, Name(name=my_name))
    server.engine.world.add_component(host_id, Fleet(grid=BattleGrid()))
    server.engine.world.add_component(
        host_id, FleetRoster(ships=starting_roster(templates)),
    )
    server.engine.world.add_component(joiner_id, Name(name=opp_name))
    server.engine.world.add_component(joiner_id, Fleet(grid=BattleGrid()))
    server.engine.world.add_component(
        joiner_id, FleetRoster(ships=starting_roster(templates)),
    )

    host_conn_server, host_conn_client = make_local_pair()
    server.add_player(host_conn_server, host_id)
    server.add_player(TCPConnection(peer), joiner_id)

    return server, host_conn_client, host_id, joiner_id


def _build_client_view(client: Client, my_name: str, opp_name: str,
                       templates: list, local_id: int,
                       opponent_id: int) -> None:
    """Populate the client's view world: same shape as the server's so
    actions and events resolve to the same logical entities.

    The ``view`` Engine pre-creates two entities so view-side IDs match
    server-side IDs (1 = host, 2 = joiner). Inventory + Currency live as
    components on the local entity only — the opponent's inventory is
    private state we never see.
    """
    # Pre-create entities to lock in IDs 1 and 2 deterministically.
    while client.view.world._next_id <= max(local_id, opponent_id):
        client.view.world.create_entity()
    client.view.world.set_resource("ship_templates", templates)

    client.view.world.add_component(local_id, Player())
    client.view.world.add_component(local_id, Name(name=my_name))
    client.view.world.add_component(local_id, Fleet(grid=BattleGrid()))
    client.view.world.add_component(
        local_id, FleetRoster(ships=starting_roster(templates)),
    )
    client.view.world.add_component(local_id, Inventory())
    client.view.world.add_component(local_id, Currency())

    client.view.world.add_component(opponent_id, Name(name=opp_name))
    client.view.world.add_component(opponent_id, Fleet(grid=BattleGrid()))
    client.view.world.add_component(
        opponent_id, FleetRoster(ships=starting_roster(templates)),
    )


def _reset_round(server: Optional[Server], client: Client,
                 local_id: int, opponent_id: int) -> None:
    """Fresh BattleGrids on both sides so the next round starts empty."""
    if server is not None:
        for eid in (local_id, opponent_id):
            f = server.engine.world.get_component(eid, Fleet)
            if f is not None:
                f.grid = BattleGrid()
                f.ships_placed = False
    for eid in (local_id, opponent_id):
        f = client.view.world.get_component(eid, Fleet)
        if f is not None:
            f.grid = BattleGrid()
            f.ships_placed = False
    client.view.world.set_resource("shop_items", [])


# ---------------------------------------------------------------------------
# Phase 1 — placement
# ---------------------------------------------------------------------------

def _run_placement(client: Client, server: Optional[Server], peer: Peer,
                   renderer: BattleRenderer, screen: pygame.Surface,
                   templates: list, local_id: int, state: dict,
                   audio) -> bool:
    """Local placement loop. Sends PlaceShipAction to server; transitions
    when server emits AllShipsPlaced.

    ``templates`` is the fallback list (the standard 5 ships) — actual
    placement uses this player's ``FleetRoster`` if present so the
    progression rule (win → +1 ship; loss → reset to Carrier) shapes
    each round's placement.
    """
    fleet = client.view.world.get_component(local_id, Fleet)
    if fleet is None:
        return False
    grid = fleet.grid

    # Resolve the per-round ship list from the player's persistent
    # roster. Server-side validation in PlaceShipAction.execute uses the
    # same resolver (engine.grid.templates_for), so view + auth agree.
    roster_comp = client.view.world.get_component(local_id, FleetRoster)
    templates = list(roster_comp.ships) if (
        roster_comp and roster_comp.ships) else templates

    state["all_placed"] = False
    one_shot_listener = client.view.bus.on(
        AllShipsPlaced,
        lambda _e: state.update({"all_placed": True}),
        one_shot=True,
    )

    clock = pygame.time.Clock()
    selected_ship: Optional[int] = 0
    horizontal = True
    placed_ids: list[str] = []
    pending_indexes: set[int] = set()  # ship indexes we've sent but not yet seen ack for

    renderer.add_message(
        "Place your ships (1-5 pick, R rotate, click to place)",
        (255, 255, 100),
    )

    while True:
        clock.tick(60)
        mx, my = pygame.mouse.get_pos()
        cursor = renderer.screen_to_grid(mx, my, "bottom")
        _drain_music_events()

        # Server tick (host only) drains both clients' inputs and
        # broadcasts events. Joiner relies on the host running this.
        if server is not None:
            server.tick()

        # Client tick: drain inbound events, fire on view.bus (handlers
        # + the one-shot AllShipsPlaced listener above).
        client.tick()

        # Process any acks from the server about our PlaceShipActions.
        for ack in client.take_acks():
            # Even on failure the renderer logs it; the user can retry.
            if not ack.succeeded:
                renderer.add_message(
                    f"Placement rejected: {ack.message}", (200, 80, 80),
                )

        if not client.connected:
            renderer.add_message("Opponent disconnected.", (230, 80, 80))
            return False

        # --- Local input ---
        place_flag = False
        rotate = 0
        cancel = False
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                return False
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    return False
                if pygame.K_1 <= event.key <= pygame.K_5:
                    idx = event.key - pygame.K_1
                    if (idx < len(templates)
                            and templates[idx].ship_id not in placed_ids):
                        selected_ship = idx
                if event.key == pygame.K_r:
                    rotate += 1
            if event.type == pygame.MOUSEBUTTONDOWN:
                if event.button == 1:
                    if renderer.screen_to_grid(mx, my, "bottom") is None:
                        cancel = True
                    else:
                        place_flag = True
                elif event.button == 3:
                    rotate += 1

        if rotate % 2 == 1:
            horizontal = not horizontal

        if cancel and selected_ship is not None:
            renderer.add_message("Ship returned to roster.", (150, 180, 210))
            selected_ship = None

        if (place_flag and selected_ship is not None and cursor is not None
                and templates[selected_ship].ship_id not in placed_ids):
            # Send to server. ShipPlaced replay updates the view grid
            # when the server confirms; until then the slot is "pending"
            # so the user can't click-spam the same ship into the void.
            client.send_action(PlaceShipAction(
                entity_id=local_id, ship_index=selected_ship,
                x=cursor[0], y=cursor[1], horizontal=horizontal,
            ))
            pending_indexes.add(selected_ship)
            selected_ship = None

        # Refresh placed_ids from view grid (replay updates it as
        # ShipPlaced events arrive). Auto-advance to next unplaced slot.
        placed_ids = [s.ship_id for s in grid.ships]
        for idx in list(pending_indexes):
            if templates[idx].ship_id in placed_ids:
                pending_indexes.discard(idx)

        if selected_ship is None and not cancel:
            for i, t in enumerate(templates):
                if t.ship_id not in placed_ids and i not in pending_indexes:
                    selected_ship = i
                    break

        # All ships placed locally + opponent done? AllShipsPlaced from
        # server is the gate.
        if state["all_placed"]:
            return True

        # If we're done locally but opponent isn't, keep the renderer
        # informative.
        local_done = len(placed_ids) == len(templates)
        if local_done and selected_ship is not None:
            selected_ship = None  # nothing left to hold

        renderer.render_placement(
            screen, grid, templates,
            selected_ship if not local_done else None,
            cursor, horizontal, placed_ids,
        )


# ---------------------------------------------------------------------------
# Phase 2 — battle
# ---------------------------------------------------------------------------

def _run_battle(client: Client, server: Optional[Server], peer: Peer,
                renderer: BattleRenderer, screen: pygame.Surface,
                templates: list, local_id: int, opponent_id: int,
                state: dict, audio) -> Optional[bool]:
    """Battle loop. Returns True/False (won) or None on quit."""
    clock = pygame.time.Clock()
    state["battle_over"] = False
    state["i_won"] = False

    fleet = client.view.world.get_component(local_id, Fleet)
    inventory = client.view.world.get_component(local_id, Inventory)
    currency = client.view.world.get_component(local_id, Currency)
    if fleet is None:
        return None
    grid = fleet.grid

    selected_weapon = None
    awaiting_action = False
    pending_consume: Optional[Inventory] = None  # the weapon to consume on ack

    renderer.add_message(
        "Your turn." if state["my_turn"] else "Opponent's turn.",
        (255, 255, 100) if state["my_turn"] else (180, 180, 220),
    )

    while not state["battle_over"]:
        clock.tick(60)
        mx, my = pygame.mouse.get_pos()
        cursor = renderer.screen_to_grid(mx, my, "top")
        _drain_music_events()

        if server is not None:
            server.tick()
        client.tick()

        # Acks: when an action we sent succeeds, consume the item we
        # held in `pending_consume`. On failure, log it and don't
        # consume — players keep their charges on rejected shots.
        for ack in client.take_acks():
            awaiting_action = False
            if ack.succeeded:
                if pending_consume is not None and inventory is not None:
                    inventory.consume(pending_consume)
                    if pending_consume.uses == 0:
                        if pending_consume is selected_weapon:
                            selected_weapon = None
                pending_consume = None
                # Surface non-empty success messages (Reveal returns one).
                if ack.message and ack.data.get("names"):
                    renderer.add_message(ack.message, (180, 200, 255))
            else:
                pending_consume = None
                if ack.message:
                    renderer.add_message(
                        f"Rejected: {ack.message}", (200, 150, 50),
                    )

        if not client.connected:
            renderer.add_message("Opponent disconnected.", (230, 80, 80))
            return None

        own_left = grid.ships_remaining()
        sunk_count = state.get("stats", {}).get("sunk", 0)
        enemy_left = max(0, len(templates) - sunk_count)

        # --- Input: selection any time, use only on local turn ---
        # Shared handler returns (shot, own_click, key_action). MP-side
        # gating: if it's not our turn or we're awaiting an ack, drop
        # the grid clicks (selection-only key_actions still apply).
        shot, own_click, key_action = handle_battle_input(renderer)
        if key_action == "quit":
            return None

        enemy_click: Optional[tuple[int, int]] = None
        if shot is not None and state["my_turn"] and not awaiting_action:
            sx, sy = shot
            if grid.tracking[sy][sx] == TileState.UNKNOWN:
                enemy_click = shot
        if own_click is not None and (not state["my_turn"] or awaiting_action):
            own_click = None

        # Dispatch key_action — selection any time, end-turn / button
        # actions gated on my_turn.
        if key_action == "item_clear":
            if selected_weapon is not None:
                renderer.add_message(
                    "Selected: Standard Shot", (150, 180, 210),
                )
            selected_weapon = None
        elif key_action and key_action.startswith("item_"):
            idx = int(key_action.split("_")[1])
            if (inventory is not None and idx < len(inventory.slots)
                    and inventory.slots[idx] is not None):
                selected_weapon = inventory.slots[idx]
                renderer.add_message(
                    f"Selected: {selected_weapon.name}",
                    selected_weapon.color,
                )
        elif key_action and key_action.startswith("powerup_"):
            pidx = int(key_action.split("_")[1])
            if inventory is not None:
                powerups = [
                    s for s in inventory.slots
                    if s is not None and not s.is_weapon
                ]
                if pidx < len(powerups):
                    selected_weapon = powerups[pidx]
                    renderer.add_message(
                        f"Selected: {selected_weapon.name}",
                        selected_weapon.color,
                    )
        elif key_action == "btn_powerup":
            if inventory is not None:
                powerups = [
                    s for s in inventory.slots
                    if s is not None and not s.is_weapon
                ]
                if powerups:
                    selected_weapon = powerups[0]
                    renderer.add_message(
                        f"Selected: {selected_weapon.name}",
                        selected_weapon.color,
                    )
                else:
                    renderer.add_message(
                        "No power-ups available.", (200, 150, 50),
                    )
        elif key_action == "btn_end_turn":
            if state["my_turn"] and not awaiting_action:
                client.send_action(EndTurnAction(entity_id=local_id))
                renderer.add_message("Turn passed.", (200, 180, 80))
                selected_weapon = None
                awaiting_action = True
        elif key_action == "btn_retreat":
            renderer.add_message(
                "RETREAT not yet implemented.", (200, 150, 50),
            )
        elif key_action == "btn_options":
            renderer.add_message(
                "Options menu coming soon.", (150, 180, 210),
            )
        elif key_action in ("discard",) or (
                key_action and key_action.startswith("discard_")):
            renderer.add_message(
                "Discard not yet supported in multiplayer.",
                (200, 150, 50),
            )

        # --- Powerup on own grid (Shield / ShieldAll / Repair / Move) ---
        if (own_click is not None and selected_weapon is not None
                and not selected_weapon.is_weapon
                and selected_weapon.effect != "reveal_ship"
                and state["my_turn"]):
            cx, cy = own_click
            eff = selected_weapon.effect
            sub_action = None
            if eff in ("shield", "phase_ship"):
                sub_action = ShieldAction(
                    entity_id=local_id, x=cx, y=cy,
                    strength=int(selected_weapon.extra.get("strength", 1)),
                )
            elif eff == "shield_all":
                sub_action = ShieldAllAction(
                    entity_id=local_id,
                    strength=int(selected_weapon.extra.get("strength", 1)),
                )
            elif eff == "repair":
                sub_action = RepairAction(entity_id=local_id, x=cx, y=cy)
            elif eff == "move_ship":
                sub_action = MoveShipAction(
                    entity_id=local_id, x=cx, y=cy,
                    direction=int(selected_weapon.extra.get("direction", 1)),
                )
            if sub_action is not None:
                client.send_action(sub_action)
                pending_consume = selected_weapon
                awaiting_action = True
            elif eff != "reveal_ship":
                renderer.add_message(
                    f"{selected_weapon.name} can't target the fleet.",
                    (200, 180, 80),
                )

        # --- Reveal-style powerup on enemy grid ---
        if (enemy_click is not None and selected_weapon is not None
                and not selected_weapon.is_weapon
                and selected_weapon.effect == "reveal_ship"):
            px, py = enemy_click
            client.send_action(RevealShipAction(
                entity_id=local_id, target_id=opponent_id, x=px, y=py,
            ))
            pending_consume = selected_weapon
            awaiting_action = True
            renderer.add_message(
                f"Oracle scans {chr(65 + px)}{py + 1}...",
                (220, 220, 230),
            )
            enemy_click = None

        # --- Guard: non-reveal powerup on enemy grid → warn, don't fire ---
        if (enemy_click is not None and selected_weapon is not None
                and not selected_weapon.is_weapon):
            renderer.add_message(
                f"{selected_weapon.name} can't fire — press Q to clear it first.",
                (200, 180, 80),
            )
            enemy_click = None

        # --- Weapon (or no selection = standard shot) on enemy grid ---
        if enemy_click is not None:
            px, py = enemy_click
            weapon_id = (
                selected_weapon.item_id
                if (selected_weapon and selected_weapon.is_weapon)
                else "standard_shot"
            )
            if (selected_weapon and selected_weapon.is_weapon
                    and selected_weapon.sound):
                audio.play(selected_weapon.sound)
            else:
                audio.play("cannon")
            if hasattr(renderer, "start_weapon_splash"):
                renderer.start_weapon_splash(selected_weapon, "top")
            if hasattr(renderer, "start_player_shot"):
                renderer.start_player_shot(
                    selected_weapon, px, py, own_grid=grid,
                )
            client.send_action(UseWeaponAction(
                entity_id=local_id, target_id=opponent_id,
                x=px, y=py, weapon_id=weapon_id,
            ))
            pending_consume = (
                selected_weapon
                if (selected_weapon and selected_weapon.is_weapon
                    and selected_weapon.is_consumable
                    and selected_weapon.effect != "single_shot")
                else None
            )
            awaiting_action = True
            renderer.add_message(
                f"You fire at {chr(65 + px)}{py + 1}...",
                (220, 220, 230),
            )

        awaiting_target = (
            selected_weapon is not None and not selected_weapon.is_weapon
        )
        renderer.render_battle(
            screen, grid, cursor,
            state["my_turn"] and not awaiting_action,
            own_left,
            enemy_left,
            inventory=inventory,
            currency=currency,
            selected_item=selected_weapon,
            mouse_pos=(mx, my),
            awaiting_target=awaiting_target,
        )

    return state["i_won"]


# ---------------------------------------------------------------------------
# Phase 3 — shop (local; coordinated via SignalReadyAction)
# ---------------------------------------------------------------------------

def _run_shop(client: Client, server: Optional[Server], peer: Peer,
              renderer: BattleRenderer, screen: pygame.Surface,
              local_id: int, state: dict, audio) -> Optional[bool]:
    """Local shop loop. SPACE → SignalReadyAction → server tallies and
    emits PhaseChanged(phase='placement') when both ready."""
    clock = pygame.time.Clock()

    # Shop music — solo uses the same file directly. play_music is a
    # no-op when the requested track is already current, so calling it
    # repeatedly is fine.
    audio.play_music("assets/music/shop.ogg")

    # Roll a fresh shop locally — each peer's offerings are private.
    shop = get_shop_items(random.randint(3, 4))
    client.view.world.set_resource("shop_items", shop)

    inventory = client.view.world.get_component(local_id, Inventory)
    currency = client.view.world.get_component(local_id, Currency)
    if inventory is None or currency is None:
        return True

    # Free dice on round transition (Phase A6 in plan.md).
    currency.liars_dice += 1
    renderer.add_message("Lucky Dice +1", (255, 215, 0))

    state["shop_phase_done"] = False
    one_shot = client.view.bus.on(
        PhaseChanged,
        lambda e: state.update({"shop_phase_done": True})
            if e.phase == "placement" else None,
        one_shot=False,  # may receive other PhaseChanged in future; we filter
    )

    local_ready = False

    while True:
        clock.tick(60)
        mx, my = pygame.mouse.get_pos()
        _drain_music_events()
        if server is not None:
            server.tick()
        client.tick()

        for ack in client.take_acks():
            if not ack.succeeded and ack.message:
                renderer.add_message(ack.message, (200, 80, 80))

        if not client.connected:
            return None

        if state.get("shop_phase_done"):
            return True

        hover = renderer.shop_card_at(mx, my, len(shop))

        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                return None
            if ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE:
                return None
            if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 3:
                if hasattr(renderer, "_shop_inv_rects"):
                    for i, rect in enumerate(renderer._shop_inv_rects):
                        if rect.collidepoint(ev.pos):
                            res, _ = client.view.apply(SellAction(
                                entity_id=local_id, slot_index=i,
                            ))
                            color = (255, 215, 0) if res.succeeded else (200, 50, 50)
                            renderer.add_message(res.message, color)
                            if res.succeeded:
                                audio.play("gold_collect")
                            break
            if ev.type == pygame.KEYDOWN:
                buy_idx = None
                if pygame.K_1 <= ev.key <= pygame.K_5:
                    buy_idx = ev.key - pygame.K_1
                if buy_idx is not None and buy_idx < len(shop):
                    item = shop[buy_idx]
                    res, _ = client.view.apply(BuyAction(
                        entity_id=local_id, shop_index=buy_idx,
                    ))
                    color = item.color if res.succeeded else (200, 50, 50)
                    renderer.add_message(res.message, color)
                    if res.succeeded:
                        audio.play("shop_buy")
                if ev.key == pygame.K_d and currency.liars_dice > 0:
                    res, _ = client.view.apply(RerollShopAction(
                        entity_id=local_id, count=random.randint(3, 4),
                    ))
                    if res.succeeded:
                        shop = client.view.world.get_resource("shop_items")
                        audio.play("shop_reroll")
                        renderer.add_message(res.message, (255, 215, 0))
                    else:
                        renderer.add_message(res.message, (200, 50, 50))
                if ev.key == pygame.K_SPACE and not local_ready:
                    local_ready = True
                    client.send_action(SignalReadyAction(
                        entity_id=local_id, phase="placement",
                    ))
                    renderer.add_message(
                        "Ready — waiting for opponent...", (90, 200, 230),
                    )

        renderer.render_shop(
            screen, shop, currency, inventory, hover, mouse_pos=(mx, my),
        )


# ---------------------------------------------------------------------------
# Top-level entrypoint
# ---------------------------------------------------------------------------

def run_multiplayer(role: str, host_addr: Optional[str] = None,
                    port: int = DEFAULT_PORT,
                    name: Optional[str] = None) -> int:
    """role is 'host' or 'join'. Returns process exit code."""
    if not (1024 <= port <= 65535):
        print(
            f"[mp] port {port} out of range — pick 1024-65535\n"
            f"     (lower ports require root, which breaks audio/config).",
            flush=True,
        )
        return 2

    pygame.init()
    data_loader.load_all()
    load_item_catalog()
    templates = load_ship_templates()

    renderer = BattleRenderer()
    screen = renderer.init_display()
    pygame.display.set_caption(f"Clankship — LAN ({role})")
    audio = load_all_audio()
    global _AUDIO
    _AUDIO = audio

    # --- Connect ---
    if role == "host":
        ip = local_ip_guess()
        _draw_wait_screen(
            renderer, screen, "HOSTING",
            f"Share {ip}:{port} with your opponent",
        )
        pygame.event.pump()
        try:
            peer = host_listen(port)
        except OSError as e:
            _draw_wait_screen(renderer, screen, "HOST FAILED", str(e))
            time.sleep(2.5)
            return 1
    else:
        _draw_wait_screen(renderer, screen, "CONNECTING",
                          f"{host_addr}:{port}")
        pygame.event.pump()
        try:
            peer = client_connect(host_addr or "127.0.0.1", port)
        except OSError as e:
            _draw_wait_screen(renderer, screen, "CONNECT FAILED", str(e))
            time.sleep(2.5)
            return 1

    # --- HELLO handshake (still raw Peer here — server takes ownership after) ---
    seed = random.randint(0, 1_000_000)
    my_name = (name or "").strip() or role
    content_hash = data_loader.content_hash()
    peer.send(protocol.KIND_HELLO, {
        "version": protocol.PROTOCOL_VERSION,
        "player_name": my_name,
        "content_hash": content_hash,
        "seed": seed,
    })
    remote_hello = None
    deadline = time.monotonic() + 10.0
    while remote_hello is None and time.monotonic() < deadline:
        for kind, payload in peer.drain():
            if kind == protocol.KIND_HELLO:
                remote_hello = payload
                break
            elif kind == protocol.KIND_BYE:
                peer.close()
                return 1
        if not peer.connected:
            _draw_wait_screen(renderer, screen, "DISCONNECTED", "")
            time.sleep(1.5)
            return 1
        pygame.event.pump()
        _draw_wait_screen(renderer, screen, "HANDSHAKING", "")
        time.sleep(0.05)
    if remote_hello is None:
        _draw_wait_screen(renderer, screen, "HANDSHAKE TIMEOUT", "")
        time.sleep(2.0)
        peer.close()
        return 1

    if remote_hello.get("version") != protocol.PROTOCOL_VERSION:
        _draw_wait_screen(
            renderer, screen, "VERSION MISMATCH",
            f"you={protocol.PROTOCOL_VERSION} peer={remote_hello.get('version')}",
        )
        time.sleep(2.5)
        peer.close()
        return 1

    remote_hash = remote_hello.get("content_hash")
    if remote_hash and remote_hash != content_hash:
        print(
            f"[mp] data hash mismatch: local={content_hash} "
            f"remote={remote_hash} — continuing anyway "
            f"(ship/item differences may cause desync).",
            flush=True,
        )
        _draw_wait_screen(
            renderer, screen, "DATA MISMATCH (continuing)",
            "Files differ — gameplay may desync.",
        )
        time.sleep(1.2)

    opponent_name = str(remote_hello.get("player_name") or "Opponent")
    their_seed = int(remote_hello.get("seed") or 0)
    if seed > their_seed:
        my_turn_first = True
    elif seed < their_seed:
        my_turn_first = False
    else:
        my_turn_first = (role == "host")

    # --- Build Server (host only) + Client ---
    if role == "host":
        server, client_conn, local_id, opponent_id = _build_server(
            my_name, opponent_name, templates, peer,
        )
    else:
        server = None
        client_conn = TCPConnection(peer)
        local_id, opponent_id = 2, 1

    client = Client(client_conn, local_id=local_id)
    _build_client_view(client, my_name, opponent_name, templates,
                       local_id, opponent_id)

    renderer.set_enemy_label(opponent_name, "")
    renderer.new_enemy_portrait()

    # --- Wire shared handlers + per-mode listeners on view bus ---
    state: dict = {
        "battle_over": False,
        "i_won": False,
        "my_turn": my_turn_first,
        "stats": {"shots": 0, "hits": 0, "sunk": 0},
        "streak": {
            local_id: {"miss_since_sink": 0, "mult": 1.0},
            opponent_id: {"miss_since_sink": 0, "mult": 1.0},
        },
    }

    def _set_battle_over(won: bool) -> None:
        state["battle_over"] = True
        state["i_won"] = won

    handler_ctx = HandlerContext(
        renderer=renderer, audio=audio, world=client.view.world,
        local_id=local_id, streak=state["streak"], stats=state["stats"],
        on_battle_over=_set_battle_over,
    )
    client.view.bus.on(ShotFired, make_on_shot(handler_ctx))
    client.view.bus.on(ChestRevealed, make_on_chest(handler_ctx))
    client.view.bus.on(BattleOver, make_on_battle_over(handler_ctx))
    client.view.bus.on(MissesCleared, make_on_misses_cleared(handler_ctx))
    client.view.bus.on(ShipRevealed, make_on_ship_revealed(handler_ctx))

    # MP-specific: opponent-actor MissesCleared. Server-auth model means
    # the action ran on the server (shared world), so replay.py mutates
    # the view world correctly. The shared on_misses_cleared only fires
    # on local-actor case; this listener handles opponent-actor case
    # (fade tracking + log line).
    def on_opponent_misses_cleared(event: MissesCleared) -> None:
        if event.entity_id != opponent_id or not event.tiles:
            return
        n = len(event.tiles)
        renderer.start_miss_fade("tracking", list(event.tiles))
        audio.play("whoosh")
        renderer.add_message(
            f"Enemy repositioned! {n} of your tracking "
            f"mark{'s' if n != 1 else ''} erased.",
            (240, 130, 90),
        )

    client.view.bus.on(MissesCleared, on_opponent_misses_cleared)

    # Turn coordination: server emits TurnChanged after each shot.
    client.view.bus.on(
        TurnChanged,
        lambda e: state.update({"my_turn": e.next_entity_id == local_id}),
    )

    audio.play_battle_music()

    # --- Match loop ---
    while True:
        _reset_round(server, client, local_id, opponent_id)
        # In-place reset: handler_ctx holds references to these dicts.
        # Reassigning the keys would orphan the handler from the new dict.
        state["stats"].clear()
        state["stats"].update({"shots": 0, "hits": 0, "sunk": 0})
        state["streak"].clear()
        state["streak"].update({
            local_id: {"miss_since_sink": 0, "mult": 1.0},
            opponent_id: {"miss_since_sink": 0, "mult": 1.0},
        })
        state["my_turn"] = my_turn_first
        state["battle_over"] = False
        state["i_won"] = False

        if not _run_placement(client, server, peer, renderer, screen,
                              templates, local_id, state, audio):
            client.close()
            return 0

        # Place chests on the server's grids — server-authoritative,
        # broadcast nothing. Each client's view stays chest-blind until
        # ChestRevealed (correct: chests are hidden until shot).
        if server is not None:
            server.engine.apply(PlaceChestAction(entity_id=local_id))
            server.engine.apply(PlaceChestAction(entity_id=opponent_id))

        won = _run_battle(
            client, server, peer, renderer, screen,
            templates, local_id, opponent_id, state, audio,
        )
        if won is None:
            client.close()
            return 0

        renderer.render_game_over(screen, won, stats=state["stats"])
        time.sleep(1.6)

        cont = _run_shop(client, server, peer, renderer, screen,
                         local_id, state, audio)
        if cont is None:
            client.close()
            return 0

        # Both players signalled ready — next round starts in placement.
        # Switch back to battle music for placement + the upcoming fight.
        audio.play_battle_music()

        my_turn_first = not my_turn_first


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_mp_args(argv: list[str]) -> Optional[tuple[str, Optional[str], int, Optional[str]]]:
    if not argv:
        return None
    args = list(argv)

    name: Optional[str] = None
    for i, a in enumerate(args):
        if a == "--name" and i + 1 < len(args):
            name = args[i + 1]
            del args[i:i + 2]
            break

    if not args:
        return None

    if args[0] == "--host":
        port = DEFAULT_PORT
        if len(args) >= 2:
            try:
                port = int(args[1])
            except ValueError:
                pass
        return ("host", None, port, name)
    if args[0] == "--join":
        if len(args) < 2:
            return None
        target = args[1]
        if ":" in target:
            host, _, port_s = target.partition(":")
            try:
                port = int(port_s)
            except ValueError:
                port = DEFAULT_PORT
        else:
            host = target
            port = DEFAULT_PORT
        return ("join", host, port, name)
    return None


if __name__ == "__main__":
    parsed = parse_mp_args(sys.argv[1:])
    if parsed is None:
        print(
            "usage: python3 mp_battle.py --host [port] | "
            "--join HOST[:port] [--name NAME]"
        )
        sys.exit(2)
    role, host, port, name = parsed
    sys.exit(run_multiplayer(role, host, port, name=name))
