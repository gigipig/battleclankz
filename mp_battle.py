"""LAN 1v1 multiplayer over the unified Engine.

Both peers run their own ``engine.engine.Engine``. Each World has the
same shape — one entity per player — and we agree on entity IDs at
handshake time:

  - entity 1 = host's player
  - entity 2 = client's player

So a serialized ``UseWeaponAction(entity_id=1, target_id=2, ...)``
resolves to the same fleets on either side.

Wire protocol (network/protocol.py):
  - HELLO / BYE   — control plane
  - PLACED        — "I've finished placing all my ships"
  - ACTION        — sender's intent. The peer that owns the *target* of
                    the action runs it through their Engine, captures the
                    resulting events, and sends them back as one RESULT
                    frame. Self-targeted actions (Buy/Sell/Reroll/Place)
                    don't cross the wire — each peer applies them locally.
  - RESULT        — outcome of an applied action: events to replay on
                    the requester's bus + whose turn is next.
  - READY         — "I've finished shopping; bring on the next round."

The engine's bus is also where audio + renderer subscribers hang, so the
same handler set that solo uses fires here for free. The only MP-specific
plumbing is mirroring grid mutations for events that arrived over the
wire (the action ran on the peer's side, so this side needs to apply
the local-grid side-effect by hand) — see ``_replay_remote_event``.
"""

from __future__ import annotations

import random
import sys
import time
from typing import Optional

import pygame

from engine import data_loader
from engine.actions import (
    PlaceShipAction, PlaceChestAction, BuyAction, SellAction,
    RerollShopAction, UseWeaponAction, ShootAction, ShieldAction,
    ShieldAllAction, RepairAction, MoveShipAction, RevealShipAction,
)
from engine.audio import load_all_audio, MUSIC_END_EVENT
from engine.battle_renderer import BattleRenderer
from engine.engine import Engine
from engine.events import (
    BattleOver, ChestRevealed, MissesCleared, ShotFired,
)
from engine.grid import BattleGrid, TileState, load_ship_templates
from engine.items import (
    Currency, Inventory, get_shop_items, load_item_catalog, roll_chest_loot,
)

from entities.components import Fleet, Name, Player

from network import protocol
from network.peer import (
    DEFAULT_PORT, Peer, client_connect, host_listen, local_ip_guess,
)


# ---------------------------------------------------------------------------
# Constants — kept in lockstep with main.py so MP feels identical to solo.
# ---------------------------------------------------------------------------

HIT_SFX_POOL = ("hit", "hit_a", "hit_boom", "hit_deep", "hit_huge", "hit_tearing")
MISS_SFX_POOL = ("miss", "splash_a", "splash_b", "splash_c")
GOLD_PER_MP_SINK = 25  # MP doesn't carry ship length; flat reward is fine

# Stored once by run_multiplayer so the inner loops can advance the battle
# playlist on MUSIC_END_EVENT without threading the audio manager through
# every helper signature.
_AUDIO = None


def _drain_music_events() -> None:
    if _AUDIO is None:
        return
    if pygame.event.get(MUSIC_END_EVENT):
        _AUDIO.advance_battle_music()


# ---------------------------------------------------------------------------
# Wait/transition screens — minimal overlay so the player isn't staring
# at a frozen window between phases.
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
# Engine setup — both peers build the same World shape so wire-serialized
# actions resolve to the same fleets on either side.
# ---------------------------------------------------------------------------

def _build_engine(role: str, my_name: str, opp_name: str
                  ) -> tuple[Engine, int, int]:
    """Construct a per-peer Engine. Returns (engine, local_id, opponent_id).

    Entity IDs are sequential from 1; whoever the host is gets id 1 and
    the client gets id 2 on BOTH sides, so an Action serialized on one
    peer references the same logical entities on the other.
    """
    engine = Engine()
    world = engine.world

    host_id = world.create_entity()
    client_id = world.create_entity()
    if role == "host":
        local_id, opponent_id = host_id, client_id
    else:
        local_id, opponent_id = client_id, host_id

    # Local entity — full player setup. Inventory and Currency live as
    # components (per-entity) so BuyAction etc. resolve through the
    # component path rather than the solo-only resource keys.
    world.add_component(local_id, Player())
    world.add_component(local_id, Name(name=my_name))
    world.add_component(local_id, Fleet(grid=BattleGrid()))
    world.add_component(local_id, Inventory())
    world.add_component(local_id, Currency())

    # Opponent placeholder — just enough for actions arriving from the
    # peer (UseWeaponAction's shooter_grid lookup) to find a Fleet. The
    # placeholder grid coincidentally mirrors the opponent's tracking
    # state but we never render it.
    world.add_component(opponent_id, Name(name=opp_name))
    world.add_component(opponent_id, Fleet(grid=BattleGrid()))

    return engine, local_id, opponent_id


def _reset_round(engine: Engine, local_id: int, opponent_id: int) -> None:
    """Fresh BattleGrids for both fleets; clear any per-round resources."""
    local_fleet = engine.world.get_component(local_id, Fleet)
    opp_fleet = engine.world.get_component(opponent_id, Fleet)
    if local_fleet is not None:
        local_fleet.grid = BattleGrid()
        local_fleet.ships_placed = False
    if opp_fleet is not None:
        opp_fleet.grid = BattleGrid()
        opp_fleet.ships_placed = False
    engine.world.set_resource("shop_items", [])


# ---------------------------------------------------------------------------
# Bus subscribers — mirror solo's handlers so audio, log lines, gold, and
# fade animations all light up exactly the same way in MP.
# ---------------------------------------------------------------------------

def _wire_subscribers(engine: Engine, renderer: BattleRenderer, audio,
                      local_id: int, opponent_id: int, state: dict):
    """Subscribe handlers to the local engine's bus, and return a
    `replay_remote_event(event)` callable for the wire-receive path.

    `state` carries the per-round mutables the loops need: ``battle_over``,
    ``i_won``, ``stats``, ``streak``. Using a dict keeps the closure
    surface flat instead of nesting yet more layers of nonlocal vars.

    The returned `replay_remote_event` closes over `renderer`/`audio` so
    opponent-side events arriving over the wire can mutate local-only
    state (tracking grid, fade animation, log line) before firing on the
    bus. We can't do this in a generic bus subscriber because some
    MissesCleared cases (the local mirror emission) share `entity_id`
    with the local-actor case and would double-clear our tracking.
    """
    streak: dict = state.setdefault("streak", {})
    streak.setdefault(local_id, {"miss_since_sink": 0, "mult": 1.0})
    streak.setdefault(opponent_id, {"miss_since_sink": 0, "mult": 1.0})
    currency = engine.world.get_component(local_id, Currency)
    inventory = engine.world.get_component(local_id, Inventory)

    def on_shot(event: ShotFired) -> None:
        coord = f"{chr(65 + event.x)}{event.y + 1}"
        which = "top" if event.shooter_id == local_id else "bottom"
        # Local shots get an animated projectile (~320ms) that needs to
        # *land* before the impact VFX fires. Opponent shots only show an
        # informational badge, so resolve immediately.
        is_local_shot = event.shooter_id == local_id
        vfx_delay = 280 if is_local_shot else 0
        sfx_delay_lo, sfx_delay_hi = (300, 340) if is_local_shot else (100, 150)
        # Show the opponent's incoming-fire indicator the moment we hear about
        # their shot. ShotFired doesn't carry a weapon_id today (MP fires
        # standard_shot only), so the badge falls back to the standard icon.
        if not is_local_shot:
            renderer.start_enemy_shot_indicator(None)
        sk = streak.setdefault(
            event.shooter_id, {"miss_since_sink": 0, "mult": 1.0},
        )

        if event.shooter_id == local_id:
            stats = state.setdefault(
                "stats", {"shots": 0, "hits": 0, "sunk": 0},
            )
            stats["shots"] += 1
            if event.hit:
                stats["hits"] += 1
            if event.sunk_ship:
                stats["sunk"] += 1

        if event.hit:
            audio.play_delayed(
                random.choice(HIT_SFX_POOL), random.randint(sfx_delay_lo, sfx_delay_hi),
            )
            renderer.spawn_effect("explosion", event.x, event.y, which, 500, delay_ms=vfx_delay)
            if event.sunk_ship:
                audio.play("ship_sunk")
                renderer.spawn_effect(
                    "ship_sinking", event.x, event.y, which, 900, delay_ms=vfx_delay,
                )
                clean = sk["miss_since_sink"] == 0
                sk["mult"] = sk["mult"] + 0.2 if clean else 1.0
                sk["miss_since_sink"] = 0
                if event.shooter_id == local_id and currency is not None:
                    gold = int(round(GOLD_PER_MP_SINK * sk["mult"]))
                    currency.gold += gold
                    audio.play("gold_collect")
                    label = (
                        f"Clean sink! +{gold} gold (x{sk['mult']:.1f})"
                        if clean and sk["mult"] > 1.0
                        else f"+{gold} gold!"
                    )
                    renderer.add_message(label, (255, 215, 0))
                msg = (
                    f"You sink {event.sunk_ship} at {coord}!"
                    if event.shooter_id == local_id
                    else f"{event.sunk_ship} SUNK at {coord}!"
                )
            else:
                msg = (
                    f"You hit at {coord}!"
                    if event.shooter_id == local_id
                    else f"Hit on your fleet at {coord}."
                )
            color = (255, 80, 60) if event.shooter_id == local_id else (230, 90, 90)
            renderer.add_message(msg, color)
        else:
            audio.play_delayed(
                random.choice(MISS_SFX_POOL), random.randint(sfx_delay_lo, sfx_delay_hi),
            )
            renderer.spawn_effect("splash", event.x, event.y, which, 350, delay_ms=vfx_delay)
            who = "You" if event.shooter_id == local_id else "Opponent"
            renderer.add_message(
                f"{who} miss at {coord}.", (150, 150, 170),
            )
            sk["miss_since_sink"] += 1
            sk["mult"] = 1.0

    def on_chest(event: ChestRevealed) -> None:
        audio.play("chest_reveal")
        which = "top" if event.shooter_id == local_id else "bottom"
        renderer.spawn_effect("chest_open", event.x, event.y, which, 700)
        # Loot accrues to whoever shot at the chest. The owner of the
        # grid (target side) sees the SFX/animation but no inventory
        # change. Both sides locally roll loot only when they're the
        # shooter, so the opponent can't pad your inventory.
        if event.shooter_id != local_id or currency is None or inventory is None:
            return
        loot = roll_chest_loot()
        kind = loot.get("type", "empty")
        if kind == "gold":
            amt = loot["amount"]
            currency.gold += amt
            audio.play("gold_collect")
            renderer.add_message(f"Chest! +{amt} gold", (255, 215, 0))
        elif kind == "dice":
            amt = loot["amount"]
            currency.liars_dice += amt
            audio.play("chest_open")
            renderer.add_message(f"Chest! +{amt} liar's dice", (255, 215, 0))
        elif kind == "item":
            item = loot["item"]
            if inventory.add_item(item):
                audio.play("chest_open")
                renderer.add_message(
                    f"Chest! Found: {item.name} ({item.rarity.value})",
                    item.color,
                )
            else:
                renderer.add_message(
                    f"Chest held {item.name} but no empty slot — lost!",
                    (200, 150, 50),
                )
        else:
            renderer.add_message("Chest was empty...", (150, 150, 170))

    def on_battle_over(event: BattleOver) -> None:
        state["battle_over"] = True
        state["i_won"] = (event.winner_id == local_id)
        if state["i_won"]:
            audio.play("victory")
            audio.play_music("assets/music/victory.ogg", loops=0)
        else:
            audio.play("defeat")
            audio.play_music("assets/music/defeat.ogg", loops=0)

    def on_misses_cleared(event: MissesCleared) -> None:
        # Only react to the actor=local case here. Opponent-actor
        # MissesCleared events arrive over the wire and are handled in
        # ``_replay_remote_event`` so we can mutate the local tracking
        # grid (the action ran on the peer's side, not ours).
        if event.entity_id != local_id or not event.tiles:
            return
        n = len(event.tiles)
        renderer.start_miss_fade("own", list(event.tiles))
        audio.play("whoosh")
        renderer.add_message(
            f"Fleet repositioned — {n} miss mark{'s' if n != 1 else ''} cleared.",
            (90, 200, 230),
        )

    engine.bus.on(ShotFired, on_shot)
    engine.bus.on(ChestRevealed, on_chest)
    engine.bus.on(BattleOver, on_battle_over)
    engine.bus.on(MissesCleared, on_misses_cleared)

    def replay_remote_event(event) -> None:
        """Apply local-side mutations for a wire-received event, then fire
        it on the local bus so audio/renderer subscribers react.

        The action that produced this event ran on the peer, so the
        peer's World already saw the side-effects. Our World needs the
        equivalent mutation by hand for anything the renderer reads
        from grid state (tracking marks, miss-clear mirrors).
        """
        if isinstance(event, ShotFired) and event.shooter_id == local_id:
            local_fleet = engine.world.get_component(local_id, Fleet)
            if local_fleet is not None:
                local_fleet.grid.tracking[event.y][event.x] = (
                    TileState.HIT if event.hit else TileState.MISS
                )
        if isinstance(event, MissesCleared) and event.entity_id == opponent_id:
            local_fleet = engine.world.get_component(local_id, Fleet)
            if local_fleet is not None and event.tiles:
                local_fleet.grid.clear_tracking_at(event.tiles)
            n = len(event.tiles)
            if n:
                renderer.start_miss_fade("tracking", list(event.tiles))
                audio.play("whoosh")
                renderer.add_message(
                    f"Enemy repositioned! {n} of your tracking "
                    f"mark{'s' if n != 1 else ''} erased.",
                    (240, 130, 90),
                )
        engine.emit(event)

    return replay_remote_event


# ---------------------------------------------------------------------------
# Placement — local-only; we just notify the peer when we're done.
# ---------------------------------------------------------------------------

def _run_placement(engine: Engine, renderer: BattleRenderer,
                   screen: pygame.Surface, peer: Peer,
                   templates: list, local_id: int) -> bool:
    """Local player picks ship positions. Returns False if quit/disconnect."""
    fleet = engine.world.get_component(local_id, Fleet)
    if fleet is None:
        return False
    grid = fleet.grid

    clock = pygame.time.Clock()
    selected_ship: Optional[int] = 0
    horizontal = True
    placed_ids: list[str] = []
    remote_ready = False
    local_ready = False

    renderer.add_message(
        "Place your ships (1-5 pick, R rotate, click to place)",
        (255, 255, 100),
    )

    while True:
        clock.tick(60)
        mx, my = pygame.mouse.get_pos()
        cursor = renderer.screen_to_grid(mx, my, "bottom")

        _drain_music_events()

        for kind, payload in peer.drain():
            if kind == protocol.KIND_PLACED:
                remote_ready = True
                renderer.add_message(
                    "Opponent has placed their ships.", (180, 200, 255),
                )
            elif kind == protocol.KIND_BYE:
                return False
        if not peer.connected:
            renderer.add_message("Opponent disconnected.", (230, 80, 80))
            return False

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
                and not local_ready):
            result, _events = engine.apply(PlaceShipAction(
                entity_id=local_id, ship_index=selected_ship,
                x=cursor[0], y=cursor[1], horizontal=horizontal,
            ))
            if result.succeeded:
                placed_ids = [s.ship_id for s in grid.ships]
                template = templates[selected_ship]
                renderer.add_message(f"Placed {template.name}", (50, 200, 100))
                selected_ship = None

        if selected_ship is None and not cancel:
            for i, t in enumerate(templates):
                if t.ship_id not in placed_ids:
                    selected_ship = i
                    break

        if len(placed_ids) == len(templates) and not local_ready:
            local_ready = True
            # Spawn our chests now that the fleet is placed; they'll be
            # discoverable when the opponent shoots into MISS tiles.
            engine.apply(PlaceChestAction(entity_id=local_id))
            if not peer.send(protocol.KIND_PLACED):
                renderer.add_message(
                    "Failed to notify opponent.", (230, 80, 80),
                )
                return False
            renderer.add_message(
                "Waiting for opponent to finish placing...", (255, 255, 100),
            )

        if local_ready and remote_ready:
            return True

        renderer.render_placement(
            screen, grid, templates,
            selected_ship if not local_ready else None,
            cursor, horizontal, placed_ids,
        )


# ---------------------------------------------------------------------------
# Battle — turn-based action exchange
# ---------------------------------------------------------------------------

def _run_battle(engine: Engine, renderer: BattleRenderer,
                screen: pygame.Surface, peer: Peer,
                local_id: int, opponent_id: int,
                state: dict, audio,
                templates: list, replay_remote_event) -> Optional[bool]:
    """Run one network battle. Returns True/False (won) or None on quit."""
    clock = pygame.time.Clock()
    state["battle_over"] = False
    state["i_won"] = False

    awaiting_result = False
    pending_shot: Optional[tuple[int, int]] = None
    enemy_ships_left = sum(1 for _ in templates)
    # Inventory selection — None means "standard shot." Mirrors solo's
    # `selected_weapon`. Powerups apply locally; weapons / reveal-ship
    # cross the wire as Actions.
    selected_weapon = None

    fleet = engine.world.get_component(local_id, Fleet)
    inventory = engine.world.get_component(local_id, Inventory)
    currency = engine.world.get_component(local_id, Currency)
    if fleet is None:
        return None
    grid = fleet.grid

    renderer.add_message(
        "Your turn." if state["my_turn"] else "Opponent's turn.",
        (255, 255, 100) if state["my_turn"] else (180, 180, 220),
    )

    while not state["battle_over"]:
        clock.tick(60)
        mx, my = pygame.mouse.get_pos()
        cursor = renderer.screen_to_grid(mx, my, "top")

        _drain_music_events()

        for kind, payload in peer.drain():
            if kind == protocol.KIND_ACTION:
                # Opponent fired at us (or used a wire-targeted powerup
                # like Oracle's Eye). Apply locally → events fire on
                # our bus (audio/renderer/grid state) → bundle the
                # captured events back as a RESULT so the shooter can
                # update their tracking + decide whose turn is next.
                action = protocol.parse_action(payload)
                result, events = engine.apply(action)
                # Turn flow:
                #   - failure (rejected shot) → sender retries, keeps turn
                #   - shot hit (extra_turn)   → shooter keeps turn
                #   - shot miss               → target gets the turn
                #   - non-shoot action (reveal, etc.) → sender keeps turn
                if not result.succeeded:
                    next_turn = action.entity_id
                elif isinstance(action, (UseWeaponAction, ShootAction)):
                    next_turn = (
                        action.entity_id
                        if result.data.get("extra_turn")
                        else getattr(action, "target_id", action.entity_id)
                    )
                else:
                    next_turn = action.entity_id
                # Suppress mirror MissesCleared when forwarding — the
                # receiver computes mirror semantics from the primary
                # emission (entity_id == actor) and the mirror would
                # land on the receiver as entity_id == their local_id,
                # which the bus handler treats as "I cleared misses on
                # my own grid" (wrong).
                from engine.events import event_to_dict
                wire_events = [
                    e for e in events
                    if not (isinstance(e, MissesCleared)
                            and e.entity_id != opponent_id)
                ]
                peer.send(protocol.KIND_RESULT, {
                    "events": [event_to_dict(e) for e in wire_events],
                    "next_turn": int(next_turn),
                    "message": result.message,
                    "succeeded": bool(result.succeeded),
                })
                if not result.succeeded:
                    renderer.add_message(
                        f"Rejected opponent's shot: {result.message}",
                        (200, 150, 50),
                    )
                # Update local turn state — opponent took their shot so
                # if extra_turn=False, control swings back to us.
                state["my_turn"] = (next_turn == local_id)

            elif kind == protocol.KIND_RESULT:
                # Response to our own action. Replay events on local
                # bus (audio/renderer/tracking grid) and update turn.
                from engine.events import event_from_dict
                for env in payload.get("events", []):
                    try:
                        e = event_from_dict(env)
                    except Exception:
                        continue
                    replay_remote_event(e)
                next_turn = int(payload.get("next_turn", local_id))
                msg = payload.get("message", "")
                succeeded = payload.get("succeeded", True)
                # next_turn == -1 is the informational-push convention
                # used when the sender broadcasts local powerup events
                # (e.g. RepairAction's MissesCleared). Don't flip turn
                # or clear awaiting_result on those.
                if next_turn != -1:
                    state["my_turn"] = (next_turn == local_id)
                    awaiting_result = False
                    pending_shot = None
                if msg:
                    color = (
                        (200, 150, 50) if not succeeded
                        # Reveal-style results are worth surfacing too,
                        # not just rejections — solo's Oracle line.
                        else (180, 200, 255)
                    )
                    renderer.add_message(
                        f"Shot rejected: {msg}" if not succeeded else msg,
                        color,
                    )

            elif kind == protocol.KIND_BYE:
                return None

        if not peer.connected:
            renderer.add_message("Opponent disconnected.", (230, 80, 80))
            return None

        # Compute remaining ship counts for the HUD. Local count comes
        # from our actual grid; opponent count we track by counting
        # `sunk` events we've emitted as the shooter.
        own_left = grid.ships_remaining()
        # Each entry in state["stats"]["sunk"] is a ship we've sunk,
        # so enemy_ships_left = total_templates - sunk_count.
        sunk_count = state.get("stats", {}).get("sunk", 0)
        enemy_ships_left = max(0, len(templates) - sunk_count)

        # --- Local input ---
        # Selection (1-8, Q, click inventory/powerup slot) is allowed
        # any time so the player can plan during the opponent's turn.
        # Actually USING the item (clicking a grid) only fires on our
        # turn and when not waiting on a peer result.
        enemy_click: Optional[tuple[int, int]] = None
        own_click: Optional[tuple[int, int]] = None
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                return None
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    return None
                # 1-8 → select inventory slot
                if pygame.K_1 <= event.key <= pygame.K_8:
                    idx = event.key - pygame.K_1
                    if (inventory is not None and idx < len(inventory.slots)
                            and inventory.slots[idx] is not None):
                        selected_weapon = inventory.slots[idx]
                        renderer.add_message(
                            f"Selected: {selected_weapon.name}",
                            selected_weapon.color,
                        )
                elif event.key == pygame.K_q:
                    if selected_weapon is not None:
                        renderer.add_message(
                            "Selected: Standard Shot", (150, 180, 210),
                        )
                    selected_weapon = None
            elif (event.type == pygame.MOUSEBUTTONDOWN
                    and event.button == 1):
                # Inventory grid click → select
                iidx = renderer.inventory_slot_at(event.pos[0], event.pos[1])
                if iidx is not None and inventory is not None:
                    if (iidx < len(inventory.slots)
                            and inventory.slots[iidx] is not None):
                        selected_weapon = inventory.slots[iidx]
                        renderer.add_message(
                            f"Selected: {selected_weapon.name}",
                            selected_weapon.color,
                        )
                    continue
                # Powerup strip click → select (filtered powerup-only)
                pidx = renderer.powerup_slot_at(event.pos[0], event.pos[1])
                if pidx is not None and inventory is not None:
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
                    continue
                # Grid clicks — gated on turn + not awaiting
                if not state["my_turn"] or awaiting_result:
                    continue
                gc_top = renderer.screen_to_grid(
                    event.pos[0], event.pos[1], "top",
                )
                if gc_top is not None:
                    if grid.tracking[gc_top[1]][gc_top[0]] == TileState.UNKNOWN:
                        enemy_click = gc_top
                    continue
                gc_bot = renderer.screen_to_grid(
                    event.pos[0], event.pos[1], "bottom",
                )
                if gc_bot is not None:
                    own_click = gc_bot

        # --- Powerup on own grid (Shield / ShieldAll / Repair / Move) ---
        # Applied locally; emitted events get broadcast as informational
        # pushes (next_turn=-1) so the opponent's tracking grid stays in
        # sync (MissesCleared from repair/move).
        if (own_click is not None and selected_weapon is not None
                and not selected_weapon.is_weapon
                and selected_weapon.effect != "reveal_ship"
                and state["my_turn"]):
            cx, cy = own_click
            eff = selected_weapon.effect
            sub_action = None
            sfx = None
            if eff in ("shield", "phase_ship"):
                sub_action = ShieldAction(
                    entity_id=local_id, x=cx, y=cy,
                    strength=int(selected_weapon.extra.get("strength", 1)),
                )
                sfx = "shield_absorb"
            elif eff == "shield_all":
                sub_action = ShieldAllAction(
                    entity_id=local_id,
                    strength=int(selected_weapon.extra.get("strength", 1)),
                )
                sfx = "shield_absorb"
            elif eff == "repair":
                sub_action = RepairAction(entity_id=local_id, x=cx, y=cy)
                sfx = "repair"
            elif eff == "move_ship":
                sub_action = MoveShipAction(
                    entity_id=local_id, x=cx, y=cy,
                    direction=int(selected_weapon.extra.get("direction", 1)),
                )
                sfx = "item_pickup"
            if sub_action is not None:
                ar, sub_events = engine.apply(sub_action)
                renderer.add_message(ar.message, (200, 180, 80))
                if ar.succeeded:
                    if sfx:
                        audio.play(sfx)
                    if eff in ("shield", "phase_ship", "repair"):
                        renderer.spawn_effect(
                            "chest_open", cx, cy, "bottom", 400,
                        )
                    if inventory is not None:
                        inventory.consume(selected_weapon)
                        if selected_weapon.uses == 0:
                            selected_weapon = None
                    # Forward events so opponent's tracking grid mirrors
                    # the move/repair (suppress the local mirror — see
                    # the docstring on _broadcast_local_emits's deletion).
                    from engine.events import event_to_dict
                    wire = [
                        e for e in sub_events
                        if not (isinstance(e, MissesCleared)
                                and e.entity_id != local_id)
                    ]
                    if wire:
                        peer.send(protocol.KIND_RESULT, {
                            "events": [event_to_dict(e) for e in wire],
                            "next_turn": -1,
                            "message": "",
                            "succeeded": True,
                        })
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
            action = RevealShipAction(
                entity_id=local_id, target_id=opponent_id, x=px, y=py,
            )
            if peer.send(protocol.KIND_ACTION, action.to_dict()):
                awaiting_result = True
                renderer.add_message(
                    f"Oracle scans {chr(65 + px)}{py + 1}...",
                    (220, 220, 230),
                )
                if inventory is not None:
                    inventory.consume(selected_weapon)
                    if selected_weapon.uses == 0:
                        selected_weapon = None
            enemy_click = None  # consumed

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
                renderer.start_player_shot(None, px, py)
            action = UseWeaponAction(
                entity_id=local_id, target_id=opponent_id,
                x=px, y=py, weapon_id=weapon_id,
            )
            if peer.send(protocol.KIND_ACTION, action.to_dict()):
                awaiting_result = True
                pending_shot = (px, py)
                renderer.add_message(
                    f"You fire at {chr(65 + px)}{py + 1}...",
                    (220, 220, 230),
                )
                # Consume the weapon up-front (matches solo: even a
                # shielded shot uses up the charge). standard_shot has
                # uses=-1 (infinite) so consume returns True but
                # doesn't reduce the count.
                if (selected_weapon and selected_weapon.is_weapon
                        and selected_weapon.is_consumable
                        and selected_weapon.effect != "single_shot"
                        and inventory is not None):
                    inventory.consume(selected_weapon)
                    if selected_weapon.uses == 0:
                        selected_weapon = None
            else:
                renderer.add_message("Send failed.", (230, 80, 80))

        # `awaiting_target` flag dims the cursor while a non-weapon
        # powerup is active (matches solo). Renderer reads this hint to
        # show the "click your fleet" prompt instead of the crosshair.
        awaiting_target = (
            selected_weapon is not None and not selected_weapon.is_weapon
        )
        renderer.render_battle(
            screen, grid, cursor,
            state["my_turn"] and not awaiting_result,
            own_left,
            enemy_ships_left,
            inventory=inventory,
            currency=currency,
            selected_item=selected_weapon,
            mouse_pos=(mx, my),
            awaiting_target=awaiting_target,
        )

    return state["i_won"]


# ---------------------------------------------------------------------------
# Shop — between rounds. Each peer rolls + spends locally; press SPACE
# to signal READY and wait for the opponent.
# ---------------------------------------------------------------------------

def _run_shop(engine: Engine, renderer: BattleRenderer,
              screen: pygame.Surface, peer: Peer,
              local_id: int, audio) -> Optional[bool]:
    """Local shop loop. Returns True to continue to next round, None on quit."""
    clock = pygame.time.Clock()

    # Roll a fresh shop and stash it on the local engine. BuyAction reads
    # `shop_items` from its world, so this is all the wiring needed.
    shop = get_shop_items(random.randint(3, 4))
    engine.world.set_resource("shop_items", shop)

    inventory = engine.world.get_component(local_id, Inventory)
    currency = engine.world.get_component(local_id, Currency)
    if inventory is None or currency is None:
        return True

    # Free dice on round transition — same gesture as the solo loop
    # (Phase A6). Encourages reroll experimentation.
    currency.liars_dice += 1
    renderer.add_message("Lucky Dice +1", (255, 215, 0))

    local_ready = False
    remote_ready = False

    while True:
        clock.tick(60)
        mx, my = pygame.mouse.get_pos()
        _drain_music_events()

        for kind, _payload in peer.drain():
            if kind == protocol.KIND_READY:
                if not remote_ready:
                    remote_ready = True
                    msg = (
                        "Opponent ready — waiting for you to press SPACE."
                        if not local_ready
                        else "Opponent ready — starting next round."
                    )
                    renderer.add_message(msg, (180, 200, 255))
            elif kind == protocol.KIND_BYE:
                return None
        if not peer.connected:
            return None

        hover = renderer.shop_card_at(mx, my, len(shop))

        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                return None
            if ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE:
                peer.send(protocol.KIND_BYE, {})
                return None
            if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 3:
                # Right-click own slot in shop → sell.
                if hasattr(renderer, "_shop_inv_rects"):
                    for i, rect in enumerate(renderer._shop_inv_rects):
                        if rect.collidepoint(ev.pos):
                            res, _ = engine.apply(SellAction(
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
                    item = shop[buy_idx]  # for color hint pre-buy
                    res, _ = engine.apply(BuyAction(
                        entity_id=local_id, shop_index=buy_idx,
                    ))
                    color = item.color if res.succeeded else (200, 50, 50)
                    renderer.add_message(res.message, color)
                    if res.succeeded:
                        audio.play("shop_buy")
                if ev.key == pygame.K_d and currency.liars_dice > 0:
                    res, _ = engine.apply(RerollShopAction(
                        entity_id=local_id, count=random.randint(3, 4),
                    ))
                    if res.succeeded:
                        shop = engine.world.get_resource("shop_items")
                        audio.play("shop_reroll")
                        renderer.add_message(res.message, (255, 215, 0))
                    else:
                        renderer.add_message(res.message, (200, 50, 50))
                if ev.key == pygame.K_SPACE and not local_ready:
                    local_ready = True
                    peer.send(protocol.KIND_READY, {})
                    renderer.add_message(
                        "Ready — waiting for opponent...", (90, 200, 230),
                    )

        renderer.render_shop(
            screen, shop, currency, inventory, hover, mouse_pos=(mx, my),
        )

        if local_ready and remote_ready:
            return True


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

    # --- Handshake ---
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

    # Soft check (warning, not block) on data hash — see Tony Bingus's
    # earlier fix. Tiny balance tweaks shouldn't kill LAN play.
    remote_hash = remote_hello.get("content_hash")
    if remote_hash and remote_hash != content_hash:
        print(
            f"[mp] data hash mismatch: local={content_hash} remote={remote_hash} "
            f"— continuing anyway (ship/item differences may cause desync).",
            flush=True,
        )
        _draw_wait_screen(
            renderer, screen, "DATA MISMATCH (continuing)",
            "Files differ — gameplay may desync.",
        )
        time.sleep(1.2)

    opponent_name = str(remote_hello.get("player_name") or "Opponent")
    their_seed = int(remote_hello.get("seed") or 0)

    # First-turn rule: higher seed goes first; tie → host.
    if seed > their_seed:
        my_turn_first = True
    elif seed < their_seed:
        my_turn_first = False
    else:
        my_turn_first = (role == "host")

    # --- Build engine + wire subscribers ---
    engine, local_id, opponent_id = _build_engine(role, my_name, opponent_name)
    engine.world.set_resource("ship_templates", templates)

    renderer.set_enemy_label(opponent_name, "")
    renderer.new_enemy_portrait()

    state: dict = {
        "battle_over": False,
        "i_won": False,
        "my_turn": my_turn_first,
        "stats": {"shots": 0, "hits": 0, "sunk": 0},
    }
    replay_remote_event = _wire_subscribers(
        engine, renderer, audio, local_id, opponent_id, state,
    )

    audio.play_battle_music()

    while True:
        # Per-round reset (fresh grids, fresh stats for this match).
        # `my_turn_first` is tracked separately from `state["my_turn"]`
        # because the in-battle value flips on hit/miss; we need the
        # original to seed the next round and to alternate fairly.
        _reset_round(engine, local_id, opponent_id)
        state["stats"] = {"shots": 0, "hits": 0, "sunk": 0}
        state["streak"] = {
            local_id: {"miss_since_sink": 0, "mult": 1.0},
            opponent_id: {"miss_since_sink": 0, "mult": 1.0},
        }
        state["my_turn"] = my_turn_first

        # --- Placement ---
        if not _run_placement(engine, renderer, screen, peer, templates, local_id):
            peer.close()
            return 0

        # --- Battle ---
        won = _run_battle(
            engine, renderer, screen, peer,
            local_id, opponent_id, state, audio, templates,
            replay_remote_event,
        )
        if won is None:
            peer.close()
            return 0

        # Brief game-over banner so the shop doesn't yank focus.
        renderer.render_game_over(screen, won, stats=state.get("stats"))
        time.sleep(1.6)
        # Bring battle music back for the shop to keep ambience alive.
        audio.play_battle_music()

        # --- Shop between rounds ---
        cont = _run_shop(engine, renderer, screen, peer, local_id, audio)
        if cont is None:
            peer.close()
            return 0

        # Flip first-turn rule for fairness on the next round.
        my_turn_first = not my_turn_first


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_mp_args(argv: list[str]) -> Optional[tuple[str, Optional[str], int, Optional[str]]]:
    """Return (role, host, port, name) if argv asks for MP, else None."""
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
