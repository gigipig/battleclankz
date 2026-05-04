"""Clankship — entry point.

Run: python main.py
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

import pygame

from engine.ecs import World
from engine.events import (
    AllShipsPlaced, BattleOver, ChestRevealed, EventBus, MissesCleared,
    PhaseChanged, ShipRevealed, ShotFired, TurnChanged,
)
from engine.game_state import StateStack, State
from engine.grid import BattleGrid, load_ship_templates
from engine.battle_renderer import BattleRenderer
from engine.actions import (
    PlaceShipAction,
    ShieldAction, ShieldAllAction, RepairAction, MoveShipAction, RevealShipAction,
    BuyAction, SellAction, RerollShopAction, EndTurnAction, PlaceChestAction,
    UseWeaponAction,
)
from engine.ai import AIState, ai_pick_shot, ai_update_after_shot
from engine.ai_driver import AIDriver
from engine.client import Client
from engine.items import (
    load_item_catalog, Inventory, Currency, Item, INVENTORY_SIZE,
    get_weighted_random_item, get_shop_items,
    roll_chest_loot,
)
from engine import data_loader
from engine.audio import load_all_audio
from engine.handlers import (
    HandlerContext, make_on_shot, make_on_chest,
    make_on_battle_over, make_on_misses_cleared, make_on_ship_revealed,
)
from engine.server import Server
from engine.transport import make_local_pair
from entities.components import Player, Fleet, Name, IsNPC


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

GOLD_PER_SINK = {2: 10, 3: 20, 4: 30, 5: 50}  # ship length -> gold reward
NPC_TURN_DELAY_MS = 600  # milliseconds to pause before NPC shoots

# Layered impact sounds — picked at random per resolved tile so consecutive
# shots don't sound identical. Per-weapon firing sounds live on Item.sound.
HIT_SFX_POOL = ("hit", "hit_a", "hit_boom", "hit_deep", "hit_huge", "hit_tearing")
MISS_SFX_POOL = ("splash_a", "splash_b", "splash_c")

# Powerup effects whose target tile is on the ENEMY grid, not own grid.
ENEMY_TARGETED_POWERUPS = {"reveal_ship"}


def _powerup_target_hint(item) -> str:
    """One-line message on what to click to apply a powerup."""
    if item.effect in ENEMY_TARGETED_POWERUPS:
        return f"{item.name} — click an ENEMY tile to apply"
    return f"{item.name} — click your fleet to apply"


# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

def create_player(world: World) -> int:
    eid = world.create_entity()
    grid = BattleGrid()
    world.add_component(eid, Player())
    world.add_component(eid, Fleet(grid=grid))
    world.add_component(eid, Name(name="Player"))
    return eid


def create_npc(world: World, difficulty: str | None = None) -> int:
    """Create an NPC entity using a random profile from data/npcs.json.

    If `difficulty` is provided, picks an NPC matching that difficulty.
    """
    profile = data_loader.random_npc_profile(difficulty) or {}
    eid = world.create_entity()
    grid = BattleGrid()

    npc_id = profile.get("id", "default")
    name = profile.get("name", "Enemy")
    diff = profile.get("difficulty", difficulty or "medium")
    portrait_key = f"portrait_{npc_id}"

    world.add_component(eid, Fleet(grid=grid))
    world.add_component(eid, Name(name=name))
    world.add_component(eid, IsNPC(
        difficulty=diff,
        npc_id=npc_id,
        personality=profile.get("personality", "balanced"),
        traits=list(profile.get("traits", [])),
        dialogue=dict(profile.get("dialogue", {})),
        portrait_key=portrait_key,
    ))
    return eid


@dataclass
class SoloSession:
    """Bundle of everything a solo run needs.

    Solo is the in-process specialisation of the server-auth model
    (Minecraft pattern): one ``Server`` owning the authoritative world,
    one human ``Client`` connected via ``LocalConnection``, one
    ``AIDriver`` running the NPC entity directly on the server side.

    The ``world``/``bus`` aliases point at the player's view world —
    everything the renderer and input handlers read from. Mutations
    happen on the server (combat) or on the view world (private state
    like inventory + shop). Per ``mp_migration.md``, this keeps the
    client/server split honest: shop/inventory are client-local, all
    grid + ship + chest state is server-authoritative.
    """
    server: "Server"
    client: "Client"
    ai_driver: "AIDriver"
    renderer: BattleRenderer
    states: StateStack
    player_id: int
    npc_id: int
    audio: object

    @property
    def world(self) -> World:
        return self.client.view.world

    @property
    def bus(self) -> EventBus:
        return self.client.view.bus


def setup(audio=None, renderer=None, round_num: int = 0) -> SoloSession:
    """Build a fresh solo session.

    ``audio`` and ``renderer`` are optional so callers can preserve
    them across defeat-resets (rebuilding pygame Surfaces every restart
    is wasteful). When omitted, this function creates them — typical
    on the very first call from ``main()``.
    """
    data_loader.load_all()
    load_item_catalog()
    templates = load_ship_templates()

    if audio is None:
        audio = load_all_audio()
    if renderer is None:
        renderer = BattleRenderer()
    # Wipe any per-battle visual state lingering from a previous round
    # (oracle reveals, miss-fade timers). Renderer is reused across
    # rounds; without this, oracle pins from round 1 would persist
    # onto round 2's tracking grid.
    if hasattr(renderer, "reset_battle_overlays"):
        renderer.reset_battle_overlays()

    # ---- Server: holds the authoritative world ----
    server = Server()
    server.engine.world.set_resource("ship_templates", templates)
    server.engine.world.set_resource("turn", round_num)

    # Player + NPC entities. Order locks IDs (player=1, npc=2) the same
    # way MP does, so cross-mode debugging stays consistent.
    player_id = server.engine.world.create_entity()
    npc_id = server.engine.world.create_entity()

    server.engine.world.add_component(player_id, Player())
    server.engine.world.add_component(player_id, Name(name="Player"))
    server.engine.world.add_component(player_id, Fleet(grid=BattleGrid()))

    # NPC profile from data/npcs.json — difficulty scales with run depth.
    diff_ladder = ["easy", "easy", "medium", "medium", "hard"]
    chosen_difficulty = diff_ladder[min(round_num, len(diff_ladder) - 1)]
    profile = data_loader.random_npc_profile(chosen_difficulty) or {}
    npc_id_str = profile.get("id", "default")
    npc_name = profile.get("name", "Enemy")
    npc_diff = profile.get("difficulty", chosen_difficulty)
    server.engine.world.add_component(npc_id, Name(name=npc_name))
    server.engine.world.add_component(npc_id, IsNPC(
        difficulty=npc_diff,
        npc_id=npc_id_str,
        personality=profile.get("personality", "balanced"),
        traits=list(profile.get("traits", [])),
        dialogue=dict(profile.get("dialogue", {})),
        portrait_key=f"portrait_{npc_id_str}",
    ))
    server.engine.world.add_component(npc_id, Fleet(grid=BattleGrid()))

    # NPC fleet pre-placed (server-side authoritative).
    npc_fleet = server.engine.world.get_component(npc_id, Fleet)
    npc_fleet.grid.place_ships_randomly(templates)
    npc_fleet.ships_placed = True

    # NPC inventory — server-side state the AIDriver reads.
    npc_inv = Inventory()
    for _ in range(random.randint(1, 3)):
        npc_inv.add_item(get_weighted_random_item())
    server.engine.world.add_component(npc_id, npc_inv)

    # ---- Player Client (LocalConnection — in-process queues) ----
    p_conn_server, p_conn_client = make_local_pair()
    server.add_player(p_conn_server, player_id)
    player_client = Client(p_conn_client, local_id=player_id)

    # Player view world: same shape as MP, with Inventory + Currency
    # as components (per-entity) so BuyAction/SellAction route through
    # the component lookup path.
    while player_client.view.world._next_id <= max(player_id, npc_id):
        player_client.view.world.create_entity()
    player_client.view.world.set_resource("ship_templates", templates)
    player_client.view.world.set_resource("turn", round_num)
    player_client.view.world.add_component(player_id, Player())
    player_client.view.world.add_component(player_id, Name(name="Player"))
    player_client.view.world.add_component(player_id, Fleet(grid=BattleGrid()))
    player_client.view.world.add_component(player_id, Inventory())
    player_client.view.world.add_component(player_id, Currency())
    player_client.view.world.add_component(npc_id, Name(name=npc_name))
    player_client.view.world.add_component(npc_id, IsNPC(
        difficulty=npc_diff,
        npc_id=npc_id_str,
        personality=profile.get("personality", "balanced"),
        traits=list(profile.get("traits", [])),
        dialogue=dict(profile.get("dialogue", {})),
        portrait_key=f"portrait_{npc_id_str}",
    ))
    player_client.view.world.add_component(npc_id, Fleet(grid=BattleGrid()))

    # Audio resource — handlers + UI code expect to find it on world.
    player_client.view.world.set_resource("audio", audio)

    # ---- AI Driver (server-side bot) ----
    ai_driver = AIDriver(
        server, npc_id, player_id, AIState(difficulty=npc_diff),
    )

    states = StateStack(State.PLACEMENT)

    return SoloSession(
        server=server, client=player_client, ai_driver=ai_driver,
        renderer=renderer, states=states,
        player_id=player_id, npc_id=npc_id, audio=audio,
    )


def start_battle(session: SoloSession) -> None:
    """Called when placement ends — spawn chests on both grids
    server-side. ChestRevealed events broadcast to the player Client
    when a chest is shot at."""
    session.server.engine.apply(PlaceChestAction(entity_id=session.npc_id))
    session.server.engine.apply(PlaceChestAction(entity_id=session.player_id))


def _fresh_streak(player_id: int, npc_id: int) -> dict:
    """Per-player clean-sink streak tracker."""
    return {
        player_id: {"miss_since_sink": 0, "mult": 1.0},
        npc_id:    {"miss_since_sink": 0, "mult": 1.0},
    }


def _fresh_stats() -> dict:
    return {"shots": 0, "hits": 0, "sunk": 0}


@dataclass
class BattleReset:
    """Per-battle state bundle returned by ``_reset_battle_state``.

    Keeps the reset paths from the defeat-restart and SHOP→PLACEMENT
    transitions in lockstep — adding a new per-battle field means adding
    it once here, not twice in main().
    """
    is_player_turn: bool = True
    ai_state: AIState | None = None
    battle_over: bool = False
    player_won: bool = False
    selected_weapon: Item | None = None
    npc_turn_timer: int = 0
    coord_buffer: str = ""
    reward_gold: int = 0
    stats: dict = field(default_factory=_fresh_stats)
    streak: dict = field(default_factory=dict)


def _reset_battle_state(player_id: int, npc_id: int, difficulty: str) -> BattleReset:
    return BattleReset(
        ai_state=AIState(difficulty=difficulty),
        streak=_fresh_streak(player_id, npc_id),
    )


# ---------------------------------------------------------------------------
# Placement phase input
# ---------------------------------------------------------------------------

def handle_placement(
    world: World,
    bus: EventBus,
    renderer: BattleRenderer,
    player_id: int,
) -> tuple[int | None, bool, int, bool]:
    """Process all placement events in the queue.

    Returns (selected_ship_idx_or_None, place_flag, rotate_count, cancel_flag).
    rotate_count is the number of rotations requested (each flips orientation).
    cancel_flag is True if the player clicked outside the grid to drop the held ship.
    All events are consumed so nothing is dropped.
    """
    templates = world.get_resource("ship_templates")
    fleet = world.get_component(player_id, Fleet)
    placed_ids = [s.ship_id for s in fleet.grid.ships]

    selected = None
    place = False
    rotations = 0
    cancel = False

    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            raise SystemExit()

        if event.type == pygame.VIDEORESIZE:
            renderer.on_resize(event.w, event.h)
            continue

        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                raise SystemExit()
            if pygame.K_1 <= event.key <= pygame.K_5:
                idx = event.key - pygame.K_1
                if idx < len(templates) and templates[idx].ship_id not in placed_ids:
                    selected = idx
            if event.key == pygame.K_r:
                rotations += 1

        if event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 1:
                mx, my = event.pos
                # Left-click off the placement grid cancels the current selection.
                if renderer.screen_to_grid(mx, my, "bottom") is None:
                    cancel = True
                else:
                    place = True
            if event.button == 3:
                rotations += 1

    return selected, place, rotations, cancel


# ---------------------------------------------------------------------------
# Battle phase input
# ---------------------------------------------------------------------------

def handle_battle_input(
    renderer: BattleRenderer,
    coord_buffer: str,
) -> tuple[tuple[int, int] | None, tuple[int, int] | None, str | None, str]:
    """Process all battle events.

    Returns (shot_coords, own_click_coords, key_action, new_coord_buffer).

    shot_coords: left-click on the enemy (top) grid OR a confirmed typed coord.
    own_click_coords: left-click on your own (bottom) grid — used to target powerups.
    key_action:
      'item_0'...'item_7' — select inventory slot
      'item_clear'        — clear selection
      'discard'           — discard selected item
      'discard_<n>'       — right-click inventory slot
      'powerup_<n>'       — click a powerup-strip slot
      'btn_end_turn' / 'btn_powerup' / 'btn_retreat' / 'btn_options'
    new_coord_buffer: command-console buffer after this frame's input
      (e.g. "B", "B7"). Cleared on Enter/Esc/space.
    """
    shot = None
    own_click = None
    key_action = None
    buf = coord_buffer or ""

    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            raise SystemExit()

        if event.type == pygame.VIDEORESIZE:
            renderer.on_resize(event.w, event.h)
            continue

        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                # Esc clears typed coord first; quits if buffer was already empty.
                if buf:
                    buf = ""
                    continue
                raise SystemExit()
            if event.key == pygame.K_BACKSPACE:
                buf = buf[:-1]
                continue
            if event.key == pygame.K_RETURN:
                # Try to commit the typed coordinate as a shot on the enemy grid.
                coords = _parse_coord(buf)
                if coords is not None:
                    shot = coords
                else:
                    key_action = "btn_end_turn"
                buf = ""
                continue
            # Letter A-J → coord column
            if pygame.K_a <= event.key <= pygame.K_j and not (event.mod & pygame.KMOD_CTRL):
                # Don't conflict with item hotkeys (1-8) or shortcuts. Letters
                # only feed the buffer if the first char slot is empty.
                if not buf or not buf[0].isalpha():
                    buf = chr(ord("A") + (event.key - pygame.K_a)) + buf[1:]
                else:
                    buf = chr(ord("A") + (event.key - pygame.K_a)) + buf[1:]
                continue
            # Digits 1-9 → row digit when typing a coord, OR inventory hotkey when buffer empty.
            if pygame.K_1 <= event.key <= pygame.K_9:
                digit = event.key - pygame.K_0
                if buf and buf[0].isalpha():
                    # Append digit; wait for Enter to commit (so B10 works).
                    new_buf = buf + str(digit)
                    if len(new_buf) <= 3:
                        buf = new_buf
                    continue
                # Empty buffer → inventory hotkey for slots 1..INVENTORY_SIZE.
                if 1 <= digit <= min(INVENTORY_SIZE, 9):
                    key_action = f"item_{digit - 1}"
                    continue
            if event.key == pygame.K_0:
                # 0 only meaningful as the second digit of "10" inside a coord.
                if buf and buf[0].isalpha() and len(buf) == 2 and buf[1] == "1":
                    buf = buf + "0"
                continue
            if event.key == pygame.K_q:
                key_action = "item_clear"
                buf = ""
            elif event.key == pygame.K_x:
                key_action = "discard"
                buf = ""
            elif event.key == pygame.K_p:
                key_action = "btn_powerup"
                buf = ""
            elif event.key == pygame.K_r:
                key_action = "btn_retreat"
                buf = ""
            elif event.key == pygame.K_TAB:
                key_action = "btn_options"
                buf = ""

        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            mx, my = event.pos
            # Buttons first — they overlap the grid only at extreme small sizes.
            btn = renderer.button_at(mx, my)
            if btn is not None:
                key_action = f"btn_{btn}"
                continue
            # Powerup strip click
            pidx = renderer.powerup_slot_at(mx, my)
            if pidx is not None:
                key_action = f"powerup_{pidx}"
                continue
            # Inventory slot click → select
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

        # Right-click inventory slot — discard
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
            iidx = renderer.inventory_slot_at(*event.pos)
            if iidx is not None:
                key_action = f"discard_{iidx}"

    return shot, own_click, key_action, buf


def _parse_coord(buf: str) -> tuple[int, int] | None:
    """Parse a typed coord like 'B7' or 'A10' into (col, row). None if invalid."""
    if not buf or len(buf) < 2:
        return None
    letter = buf[0].upper()
    if not ("A" <= letter <= "J"):
        return None
    try:
        row = int(buf[1:])
    except ValueError:
        return None
    if not (1 <= row <= 10):
        return None
    return ord(letter) - ord("A"), row - 1


# ---------------------------------------------------------------------------
# Game over input
# ---------------------------------------------------------------------------

def handle_game_over_input(renderer: BattleRenderer | None = None) -> str | None:
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            raise SystemExit()
        if event.type == pygame.VIDEORESIZE and renderer is not None:
            renderer.on_resize(event.w, event.h)
            continue
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                raise SystemExit()
            if event.key == pygame.K_SPACE:
                return "restart"
    return None


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def main() -> None:
    pygame.init()

    session = setup()
    screen = session.renderer.init_display()
    # Convenience aliases — session.X everywhere is verbose, but the
    # underlying objects stay the same as before-migration so the
    # renderer/input code reads unchanged.
    server = session.server
    client = session.client
    ai_driver = session.ai_driver
    world = session.world          # client.view.world
    bus = session.bus              # client.view.bus
    renderer = session.renderer
    states = session.states
    player_id = session.player_id
    npc_id = session.npc_id
    audio = session.audio
    npc_tag = world.get_component(npc_id, IsNPC)
    npc_name = world.get_component(npc_id, Name)
    renderer.new_enemy_portrait(npc_tag.portrait_key if npc_tag else None)
    renderer.set_enemy_label(npc_name.name if npc_name else "Enemy",
                             npc_tag.difficulty if npc_tag else "")
    clock = pygame.time.Clock()

    templates = world.get_resource("ship_templates")
    player_fleet = world.get_component(player_id, Fleet)
    # `npc_fleet` is the SERVER's NPC fleet — the player's view of the
    # NPC fleet stays an empty placeholder (we never see opponent ships).
    # Code that needs ship-template lookup for an opponent sink (gold
    # awards) reads `event.length` from ShotFired now, not the fleet.
    npc_fleet = server.engine.world.get_component(npc_id, Fleet)
    inventory = world.get_component(player_id, Inventory)
    currency = world.get_component(player_id, Currency)

    # Placement state
    selected_ship: int | None = None
    horizontal = True
    cursor_grid: tuple[int, int] | None = None

    # Battle state
    is_player_turn = True
    ai_state = AIState(difficulty=(npc_tag.difficulty if npc_tag else "medium"))
    battle_over = False
    player_won = False
    selected_weapon: Item | None = None  # None = standard shot

    # NPC turn delay
    npc_turn_timer: int = 0  # ms remaining before NPC fires

    # Typed-coordinate buffer for the COMMAND CONSOLE panel ("B7\n" → shoot)
    coord_buffer: str = ""

    # Reward/shop state
    reward_choices: list[Item] = []
    reward_gold: int = 0  # tracks gold earned this battle
    shop_items: list[Item] = []
    world.set_resource("shop_items", shop_items)

    # Battle stats — reset on each new battle
    stats = _fresh_stats()
    # Clean-sink streak tracker, keyed by shooter id. A ship sunk without
    # any misses since the previous sink grants a +0.2 additive gold
    # multiplier that keeps accumulating until a miss resets it.
    streak = _fresh_streak(player_id, npc_id)

    audio = world.get_resource("audio")

    # Start menu music
    audio.play_music("assets/music/battle/oriath_dock.mp3")

    def npc_say(key: str) -> None:
        """Pull an NPC dialogue line by key and show it in the log."""
        tag = world.get_component(npc_id, IsNPC)
        if tag is None:
            return
        line = tag.dialogue.get(key)
        if not line:
            return
        renderer.add_message(f"{world.get_component(npc_id, Name).name}: {line}", (200, 170, 230))

    # Shared bus subscribers — solo and MP both register from this set
    # (engine/handlers.py). Anything mode-specific (NPC chest loot,
    # NPC-actor MissesCleared fade, battle-over flag mutation) gets
    # plumbed through callbacks below or registered as a separate listener.
    def _bump_reward_gold(amt: int) -> None:
        nonlocal reward_gold
        reward_gold += amt

    def _set_battle_over(won: bool) -> None:
        nonlocal battle_over, player_won
        battle_over = True
        player_won = won

    handler_ctx = HandlerContext(
        renderer=renderer,
        audio=audio,
        world=world,
        local_id=player_id,
        streak=streak,
        stats=stats,
        on_gold_earned=_bump_reward_gold,
        on_taunt=npc_say,
        gold_per_sink=lambda length: GOLD_PER_SINK.get(length, 15),
        on_battle_over=_set_battle_over,
    )

    def on_npc_chest(event: ChestRevealed) -> None:
        """Solo-only NPC chest-reveal loot. The shared `on_chest` handler
        does the SFX + animation + (when local-shooter) loot roll; this
        listener covers the case the shared module deliberately leaves
        out — opponent-shooter loot rolling for the NPC's inventory."""
        if event.shooter_id == player_id:
            return  # shared handler covered this
        npc_inv = world.get_resource("npc_inventory")
        loot = roll_chest_loot()
        kind = loot.get("type", "empty")
        if kind == "item" and npc_inv is not None and npc_inv.has_empty_slot():
            npc_inv.add_item(loot["item"])
            renderer.add_message(
                f"Enemy looted: {loot['item'].name}!", (200, 100, 100),
            )
        elif kind == "item":
            renderer.add_message(
                "Enemy found a chest but couldn't carry the loot.",
                (150, 150, 170),
            )
        else:
            renderer.add_message("Enemy found a hidden chest...", (150, 150, 170))

    def on_npc_misses_cleared(event: MissesCleared) -> None:
        """NPC-actor MissesCleared — fades the player's tracking panel
        + logs the "Enemy repositioned" line. Shared handler only fires
        on local-actor case, so this listener picks up the other side."""
        if event.entity_id != npc_id or not event.tiles:
            return
        n = len(event.tiles)
        renderer.start_miss_fade("tracking", list(event.tiles))
        audio.play("whoosh")
        renderer.add_message(
            f"Enemy repositioned! {n} of your tracking mark{'s' if n != 1 else ''} erased.",
            (240, 130, 90),
        )

    bus.on(ShotFired, make_on_shot(handler_ctx))
    bus.on(ChestRevealed, make_on_chest(handler_ctx))
    bus.on(ChestRevealed, on_npc_chest)
    bus.on(BattleOver, make_on_battle_over(handler_ctx))
    bus.on(MissesCleared, make_on_misses_cleared(handler_ctx))
    bus.on(MissesCleared, on_npc_misses_cleared)
    bus.on(ShipRevealed, make_on_ship_revealed(handler_ctx))

    # Server-auth turn management: server emits TurnChanged after each
    # shoot. Update local is_player_turn + reset NPC delay timer when
    # turn flips to the NPC.
    def _on_turn_changed(event: TurnChanged) -> None:
        nonlocal is_player_turn, npc_turn_timer
        is_player_turn = (event.next_entity_id == player_id)
        if not is_player_turn:
            npc_turn_timer = NPC_TURN_DELAY_MS
    bus.on(TurnChanged, _on_turn_changed)

    from engine.audio import MUSIC_END_EVENT

    while True:
        dt = clock.tick(60)
        mx, my = pygame.mouse.get_pos()

        # Battle-music rotation: pygame fires MUSIC_END_EVENT when the
        # current track finishes — pick the next random battle track.
        for _ in pygame.event.get(MUSIC_END_EVENT):
            audio.advance_battle_music()

        # Server-auth tick: process any actions queued by the previous
        # frame's input (player Client.send_action calls + AI driver
        # apply_as), then drain inbound events on the player Client to
        # fire bus subscribers (audio, log, VFX, turn-state updates).
        # Solo runs both in-process so this is essentially zero latency.
        server.tick()
        client.tick()
        for ack in client.take_acks():
            # Most acks are succeeded=True; we don't need to consume
            # weapons here because solo's per-action consumption sites
            # (PLAYING + powerup branches below) handle it inline once
            # they see succeeded. Failure path: surface the message so
            # the player knows why their action was rejected.
            if not ack.succeeded and ack.message:
                renderer.add_message(
                    f"Rejected: {ack.message}", (200, 80, 80),
                )

        # ---------------------------------------------------------------
        # PLACEMENT
        # ---------------------------------------------------------------
        if states.current == State.PLACEMENT:
            cursor_grid = renderer.screen_to_grid(mx, my, "bottom")
            placed_ids = [s.ship_id for s in player_fleet.grid.ships]

            ship_sel, place_flag, rotations, cancel_flag = handle_placement(world, bus, renderer, player_id)

            # Apply rotations (odd number = flip, even = no change)
            if rotations % 2 == 1:
                horizontal = not horizontal

            if ship_sel is not None:
                selected_ship = ship_sel

            if cancel_flag and selected_ship is not None:
                renderer.add_message("Ship returned to roster. Pick another with 1-5.", (150, 180, 210))
                selected_ship = None
                # Skip the auto-select-next below this frame so the cancel is visible.
                cancel_flag = True

            if place_flag and selected_ship is not None and cursor_grid is not None:
                # Send through the Client; the server applies, broadcasts
                # ShipPlaced (privacy-filtered to placer), and replay.py
                # mutates the view fleet. AllShipsPlaced fires when both
                # fleets are placed — which is "now" since the NPC's
                # fleet is pre-placed at setup. The transition gates on
                # ships_placed in the view to avoid jumping to battle
                # before the replay caught up.
                client.send_action(PlaceShipAction(
                    entity_id=player_id,
                    ship_index=selected_ship,
                    x=cursor_grid[0],
                    y=cursor_grid[1],
                    horizontal=horizontal,
                ))
                renderer.add_message(
                    f"Placing {templates[selected_ship].name}...",
                    (50, 200, 100),
                )
                selected_ship = None

            # Drain server + client again so any ship just sent gets
            # placed in the view this frame (eliminates the one-frame
            # blank-cursor flicker after a click).
            server.tick()
            client.tick()
            client.take_acks()

            if player_fleet.ships_placed and states.current == State.PLACEMENT:
                start_battle(session)
                states.replace(State.PLAYING)
                audio.play_battle_music()
                renderer.add_message("All ships placed! Battle begins!", (255, 255, 100))
                npc_say("intro")

            # Auto-select next unplaced ship (but not on the frame we just cancelled).
            if selected_ship is None and not cancel_flag:
                placed_ids = [s.ship_id for s in player_fleet.grid.ships]
                for i, t in enumerate(templates):
                    if t.ship_id not in placed_ids:
                        selected_ship = i
                        break

            renderer.render_placement(
                screen,
                player_fleet.grid,
                templates,
                selected_ship,
                cursor_grid,
                horizontal,
                placed_ids,
            )

        # ---------------------------------------------------------------
        # BATTLE
        # ---------------------------------------------------------------
        elif states.current == State.PLAYING:
            if is_player_turn and not battle_over:
                cursor_grid = renderer.screen_to_grid(mx, my, "top")
                shot, own_click, key_action, coord_buffer = handle_battle_input(
                    renderer, coord_buffer,
                )

                # New action-bar buttons
                if key_action == "btn_end_turn":
                    # Manual end-turn: forfeit the rest of the turn. If the
                    # player typed a coord but didn't commit, give them a hint
                    # rather than wasting it.
                    if coord_buffer:
                        renderer.add_message(
                            f"Press Enter to commit {coord_buffer.upper()}, or click END TURN again to forfeit.",
                            (200, 180, 80),
                        )
                        coord_buffer = ""  # let next press actually forfeit
                    else:
                        # EndTurnAction is purely a "pass" signal; doesn't
                        # mutate world state. Apply on view to log it,
                        # then manually flip turn (no TurnChanged event
                        # since EndTurn isn't a Shoot/UseWeapon).
                        ar, _ = client.view.apply(
                            EndTurnAction(entity_id=player_id),
                        )
                        renderer.add_message(ar.message, (200, 180, 80))
                        is_player_turn = False
                        npc_turn_timer = NPC_TURN_DELAY_MS
                        selected_weapon = None
                elif key_action == "btn_powerup":
                    # Auto-select first powerup in the strip if any.
                    powerups = [s for s in inventory.slots if s is not None and not s.is_weapon]
                    if powerups:
                        selected_weapon = powerups[0]
                        renderer.add_message(
                            _powerup_target_hint(selected_weapon),
                            selected_weapon.color,
                        )
                    else:
                        renderer.add_message("No power-ups available.", (200, 150, 50))
                elif key_action == "btn_retreat":
                    renderer.add_message("RETREAT not yet implemented.", (200, 150, 50))
                elif key_action == "btn_options":
                    renderer.add_message("Options menu coming soon.", (150, 180, 210))
                elif key_action and key_action.startswith("powerup_"):
                    pidx = int(key_action.split("_")[1])
                    powerups = [s for s in inventory.slots if s is not None and not s.is_weapon]
                    if pidx < len(powerups):
                        selected_weapon = powerups[pidx]
                        renderer.add_message(
                            _powerup_target_hint(selected_weapon),
                            selected_weapon.color,
                        )

                # Handle selection / discard keys
                if key_action == "item_clear":
                    selected_weapon = None
                    renderer.add_message("Selected: Standard Shot", (150, 180, 210))
                elif key_action == "discard":
                    if selected_weapon is not None:
                        name = selected_weapon.name
                        # Force-remove regardless of remaining charges.
                        for i, s in enumerate(inventory.slots):
                            if s is selected_weapon:
                                inventory.remove_at(i)
                                break
                        renderer.add_message(f"Discarded {name}", (200, 150, 50))
                        selected_weapon = None
                elif key_action and key_action.startswith("discard_"):
                    slot_idx = int(key_action.split("_")[1])
                    item = inventory.slots[slot_idx] if slot_idx < len(inventory.slots) else None
                    if item is not None:
                        if item is selected_weapon:
                            selected_weapon = None
                        inventory.remove_at(slot_idx)
                        renderer.add_message(f"Discarded {item.name}", (200, 150, 50))
                elif key_action and key_action.startswith("item_"):
                    slot_idx = int(key_action.split("_")[1])
                    item = inventory.slots[slot_idx] if slot_idx < len(inventory.slots) else None
                    if item is None:
                        renderer.add_message("Empty slot", (120, 130, 150))
                    else:
                        selected_weapon = item
                        if item.is_weapon:
                            renderer.add_message(f"Weapon: {item.name}", item.color)
                        else:
                            renderer.add_message(
                                _powerup_target_hint(item),
                                item.color,
                            )

                # Non-weapon item applied on own grid click (shield / move ship).
                # All powerup mutations now route through Actions for network /
                # AI parity (analysis.md Phase 5.1).
                if own_click is not None and selected_weapon is not None and not selected_weapon.is_weapon:
                    cx, cy = own_click
                    eff = selected_weapon.effect
                    action = None
                    sfx = None
                    if eff in ("shield", "phase_ship"):
                        action = ShieldAction(
                            entity_id=player_id, x=cx, y=cy,
                            strength=int(selected_weapon.extra.get("strength", 1)),
                        )
                        sfx = "shield_absorb"
                    elif eff == "shield_all":
                        action = ShieldAllAction(
                            entity_id=player_id,
                            strength=int(selected_weapon.extra.get("strength", 1)),
                        )
                        sfx = "shield_absorb"
                    elif eff == "repair":
                        action = RepairAction(entity_id=player_id, x=cx, y=cy)
                        sfx = "repair"
                    elif eff == "move_ship":
                        action = MoveShipAction(
                            entity_id=player_id, x=cx, y=cy,
                            direction=int(selected_weapon.extra.get("direction", 1)),
                        )
                        sfx = "item_pickup"
                    if action is not None:
                        # Server-auth: shield/move/repair mutate the
                        # actor's grid (server's authoritative copy).
                        # apply_as broadcasts events (incl. MissesCleared
                        # from move/repair) to the player Client, where
                        # replay.py + bus handlers update the view + UI.
                        ar = server.apply_as(player_id, action)
                        renderer.add_message(ar.message, (200, 180, 80))
                        if ar.succeeded:
                            if sfx:
                                audio.play(sfx)
                            if eff in ("shield", "phase_ship", "repair"):
                                renderer.spawn_effect("chest_open", cx, cy, "bottom", 400)
                            inventory.consume(selected_weapon)
                            if selected_weapon.uses == 0:
                                selected_weapon = None
                    elif eff != "reveal_ship":
                        renderer.add_message(
                            f"{selected_weapon.name} can't target the fleet.",
                            (200, 180, 80),
                        )

                # Reveal-style powerup: click on ENEMY grid to use.
                if (shot is not None and selected_weapon is not None
                        and not selected_weapon.is_weapon
                        and selected_weapon.effect == "reveal_ship"):
                    ar = server.apply_as(player_id, RevealShipAction(
                        entity_id=player_id, target_id=npc_id,
                        x=shot[0], y=shot[1],
                    ))
                    # Successful reveals get their flavor line from the
                    # ShipRevealed bus handler (with segment count); only
                    # surface the ack message on a "nothing in those
                    # waters" outcome so the player knows it consumed.
                    if not ar.data.get("ship_name"):
                        renderer.add_message(ar.message, (200, 180, 80))
                    audio.play("shop_reroll")
                    inventory.consume(selected_weapon)
                    if selected_weapon.uses == 0:
                        selected_weapon = None
                    shot = None  # consume the click — don't fire as a normal shot

                # Guard against accidental enemy-grid clicks while a non-weapon
                # powerup is selected — players were losing turns by misclicking.
                # Reveal-style powerups already handled their click above.
                if (shot is not None and selected_weapon is not None
                        and not selected_weapon.is_weapon):
                    renderer.add_message(
                        f"{selected_weapon.name} can't fire — press Q to clear it first.",
                        (200, 180, 80),
                    )
                    shot = None

                if shot is not None:
                    weapon_id = selected_weapon.item_id if (
                        selected_weapon and selected_weapon.is_weapon
                    ) else ""
                    if selected_weapon and selected_weapon.is_weapon and selected_weapon.sound:
                        audio.play(selected_weapon.sound)
                    else:
                        audio.play("cannon")
                    renderer.start_player_shot(
                        selected_weapon, shot[0], shot[1],
                        own_grid=player_fleet.grid,
                    )
                    # Server-auth: apply through the server. Events
                    # broadcast back to the Client; replay.py mirrors
                    # the tracking grid mutation. TurnChanged event
                    # flips is_player_turn via _on_turn_changed handler.
                    result = server.apply_as(
                        player_id,
                        UseWeaponAction(
                            entity_id=player_id, target_id=npc_id,
                            x=shot[0], y=shot[1], weapon_id=weapon_id,
                        ),
                    )
                    if result.succeeded:
                        was_shielded = result.data.get("shielded", False)
                        if was_shielded:
                            audio.play("shield_absorb")
                        for m in result.data.get("messages", []):
                            renderer.add_message(m, (255, 140, 50))
                        if selected_weapon and selected_weapon.is_weapon:
                            # Consume the weapon — even a shielded shot uses up the charge.
                            if selected_weapon.is_consumable and selected_weapon.effect != "single_shot":
                                inventory.consume(selected_weapon)
                                if selected_weapon.uses == 0:
                                    selected_weapon = None
                    elif result.message:
                        renderer.add_message(result.message, (200, 150, 50))

            elif not is_player_turn and not battle_over:
                # NPC turn with delay. ai_driver runs server-side and
                # applies via Server.apply_as — broadcasts events to the
                # player Client + emits TurnChanged. Audio for the
                # opponent's shot fires from the shared on_shot handler
                # on view bus when ShotFired is replayed (no need to
                # play "cannon" inline). The clean-sink/hit/miss logs
                # are also handled there.
                pygame.event.pump()
                npc_turn_timer -= dt
                if npc_turn_timer <= 0:
                    ai_driver.take_turn()
                    # If the AI somehow took no shot (no valid targets
                    # — battle should already be over), break the loop
                    # so we don't busy-spin waiting for a TurnChanged
                    # that won't arrive.
                    if not battle_over and is_player_turn is False:
                        # Reset timer in case AI got extra_turn (hit) —
                        # _on_turn_changed already does this when turn
                        # flips back to NPC; this covers the no-action
                        # safety case.
                        npc_turn_timer = NPC_TURN_DELAY_MS

            if battle_over:
                states.replace(State.GAME_OVER)

            awaiting_target = (
                selected_weapon is not None and not selected_weapon.is_weapon
            )
            renderer.render_battle(
                screen,
                player_fleet.grid,
                cursor_grid,
                is_player_turn,
                player_fleet.grid.ships_remaining(),
                npc_fleet.grid.ships_remaining(),
                inventory=inventory,
                currency=currency,
                selected_item=selected_weapon,
                mouse_pos=(mx, my),
                awaiting_target=awaiting_target,
                turn_number=(world.get_resource("turn") or 0) + 1,
                coord_buffer=coord_buffer,
            )

        # ---------------------------------------------------------------
        # GAME OVER
        # ---------------------------------------------------------------
        elif states.current == State.GAME_OVER:
            renderer.render_game_over(screen, player_won, stats=stats, gold_earned=reward_gold)
            result = handle_game_over_input(renderer)
            if result == "restart":
                if player_won:
                    # Always award liar's dice on victory (per sources.txt — players
                    # weren't seeing dice often enough). Tunable via rewards.json
                    # `victory.dice_base`; default to 2 if missing.
                    try:
                        dice_award = int(
                            data_loader.get("rewards")
                                .get("rewards", {})
                                .get("victory", {})
                                .get("dice_base", 2)
                        )
                    except Exception:
                        dice_award = 2
                    if dice_award > 0:
                        currency.liars_dice += dice_award
                        audio.play("gold_collect")
                        renderer.add_message(
                            f"Lucky Dice +{dice_award}! ({currency.liars_dice} total)",
                            (255, 215, 0),
                        )
                    # Generate reward choices (reward_gold already tracked by on_shot)
                    reward_choices = [get_weighted_random_item() for _ in range(3)]
                    states.replace(State.REWARDS)
                else:
                    # Lost — full reset. setup() builds a fresh
                    # SoloSession (new server, new client, new ai_driver,
                    # new view world). All the local nonlocal vars
                    # (world, bus, player_id, etc.) get rebound to the
                    # new objects. The closures (npc_say,
                    # _bump_reward_gold, _set_battle_over,
                    # on_npc_chest, on_npc_misses_cleared,
                    # _on_turn_changed) use late-binding name lookups,
                    # so they automatically follow the rebind.
                    session = setup(audio=audio, renderer=renderer)
                    server = session.server
                    client = session.client
                    ai_driver = session.ai_driver
                    states = session.states
                    player_id = session.player_id
                    npc_id = session.npc_id
                    world = session.world
                    bus = session.bus
                    npc_tag = world.get_component(npc_id, IsNPC)
                    npc_name = world.get_component(npc_id, Name)
                    renderer.new_enemy_portrait(npc_tag.portrait_key if npc_tag else None)
                    renderer.set_enemy_label(
                        npc_name.name if npc_name else "Enemy",
                        npc_tag.difficulty if npc_tag else "",
                    )
                    templates = world.get_resource("ship_templates")
                    player_fleet = world.get_component(player_id, Fleet)
                    npc_fleet = server.engine.world.get_component(npc_id, Fleet)
                    inventory = world.get_component(player_id, Inventory)
                    currency = world.get_component(player_id, Currency)
                    selected_ship = None
                    horizontal = True
                    reward_choices = []
                    shop_items = []
                    world.set_resource("shop_items", shop_items)
                    rb = _reset_battle_state(
                        player_id, npc_id,
                        difficulty=(npc_tag.difficulty if npc_tag else "medium"),
                    )
                    is_player_turn = rb.is_player_turn
                    ai_state = rb.ai_state
                    ai_driver.reset_for_new_round(ai_state)
                    battle_over = rb.battle_over
                    player_won = rb.player_won
                    selected_weapon = rb.selected_weapon
                    npc_turn_timer = rb.npc_turn_timer
                    coord_buffer = rb.coord_buffer
                    reward_gold = rb.reward_gold
                    stats = rb.stats
                    streak = rb.streak
                    handler_ctx = HandlerContext(
                        renderer=renderer, audio=audio, world=world,
                        local_id=player_id, streak=streak, stats=stats,
                        on_gold_earned=_bump_reward_gold,
                        on_taunt=npc_say,
                        gold_per_sink=lambda length: GOLD_PER_SINK.get(length, 15),
                        on_battle_over=_set_battle_over,
                    )
                    bus.on(ShotFired, make_on_shot(handler_ctx))
                    bus.on(ChestRevealed, make_on_chest(handler_ctx))
                    bus.on(ChestRevealed, on_npc_chest)
                    bus.on(BattleOver, make_on_battle_over(handler_ctx))
                    bus.on(MissesCleared, make_on_misses_cleared(handler_ctx))
                    bus.on(MissesCleared, on_npc_misses_cleared)
                    bus.on(TurnChanged, _on_turn_changed)

        # ---------------------------------------------------------------
        # REWARDS — pick 1 of 3
        # ---------------------------------------------------------------
        elif states.current == State.REWARDS:
            hover = renderer.reward_card_at(mx, my, len(reward_choices))
            renderer.render_rewards(screen, reward_choices, hover, reward_gold)

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    raise SystemExit()
                if event.type == pygame.VIDEORESIZE:
                    renderer.on_resize(event.w, event.h)
                    continue
                if event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        raise SystemExit()
                    pick = None
                    if event.key == pygame.K_1:
                        pick = 0
                    elif event.key == pygame.K_2:
                        pick = 1
                    elif event.key == pygame.K_3:
                        pick = 2
                    if pick is not None and pick < len(reward_choices):
                        chosen = reward_choices[pick]
                        if inventory.add_item(chosen):
                            audio.play("item_pickup")
                            renderer.add_message(f"Picked up {chosen.name}!", chosen.color)
                        else:
                            renderer.add_message("Inventory full! Reward lost.", (200, 50, 50))
                        # Generate shop inventory and move to shop
                        shop_items = get_shop_items(random.randint(3, 4))
                        world.set_resource("shop_items", shop_items)
                        audio.play_music("assets/music/shop.ogg")
                        states.replace(State.SHOPPING)
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    pick = renderer.reward_card_at(mx, my, len(reward_choices))
                    if pick is not None:
                        chosen = reward_choices[pick]
                        if inventory.add_item(chosen):
                            audio.play("item_pickup")
                            renderer.add_message(f"Picked up {chosen.name}!", chosen.color)
                        else:
                            renderer.add_message("Inventory full! Reward lost.", (200, 50, 50))
                        shop_items = get_shop_items(random.randint(3, 4))
                        world.set_resource("shop_items", shop_items)
                        audio.play_music("assets/music/shop.ogg")
                        states.replace(State.SHOPPING)

        # ---------------------------------------------------------------
        # SHOP — spend gold between rounds
        # ---------------------------------------------------------------
        elif states.current == State.SHOPPING:
            hover = renderer.shop_card_at(mx, my, len(shop_items))
            renderer.render_shop(screen, shop_items, currency, inventory, hover, mouse_pos=(mx, my))

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    raise SystemExit()
                if event.type == pygame.VIDEORESIZE:
                    renderer.on_resize(event.w, event.h)
                    continue
                # Right-click own inventory slot in shop → sell for half price
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
                    if hasattr(renderer, "_shop_inv_rects"):
                        for i, rect in enumerate(renderer._shop_inv_rects):
                            if rect.collidepoint(event.pos):
                                # Shop is client-local (server has no
                                # opinion on shopping); apply to view.
                                ar, _ = client.view.apply(
                                    SellAction(entity_id=player_id, slot_index=i),
                                )
                                color = (255, 215, 0) if ar.succeeded else (200, 50, 50)
                                renderer.add_message(ar.message, color)
                                if ar.succeeded:
                                    audio.play("gold_collect")
                                break

                if event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        raise SystemExit()

                    # Buy with number keys
                    buy_idx = None
                    if pygame.K_1 <= event.key <= pygame.K_5:
                        buy_idx = event.key - pygame.K_1

                    if buy_idx is not None and buy_idx < len(shop_items):
                        item = shop_items[buy_idx]  # for color hint pre-buy
                        # Shop is client-local — apply on view.
                        ar, _ = client.view.apply(
                            BuyAction(entity_id=player_id, shop_index=buy_idx),
                        )
                        color = item.color if ar.succeeded else (200, 50, 50)
                        renderer.add_message(ar.message, color)
                        if ar.succeeded:
                            audio.play("shop_buy")
                        # shop_items is a reference to the same list as the world
                        # resource — Action mutated it in place.

                    # Liar's dice to refresh shop
                    if event.key == pygame.K_d and currency.liars_dice > 0:
                        ar, _ = client.view.apply(
                            RerollShopAction(
                                entity_id=player_id, count=random.randint(3, 4),
                            ),
                        )
                        if ar.succeeded:
                            shop_items = world.get_resource("shop_items")
                            audio.play("shop_reroll")
                            renderer.add_message(ar.message, (255, 215, 0))
                        else:
                            renderer.add_message(ar.message, (200, 50, 50))

                    # Continue to next battle
                    if event.key == pygame.K_SPACE:
                        # Start new round — reset grids on BOTH server
                        # (authoritative) AND view (renderer-readable).
                        # Inventory + currency persist via the view's
                        # Player components.
                        round_num = (server.engine.world.get_resource("turn") or 0) + 1
                        server.engine.world.set_resource("turn", round_num)
                        world.set_resource("turn", round_num)

                        # Fresh server-side grids
                        server_player_fleet = server.engine.world.get_component(player_id, Fleet)
                        server_player_fleet.grid = BattleGrid()
                        server_player_fleet.ships_placed = False
                        server_npc_fleet = server.engine.world.get_component(npc_id, Fleet)
                        server_npc_fleet.grid = BattleGrid()
                        server_npc_fleet.grid.place_ships_randomly(templates)
                        server_npc_fleet.ships_placed = True

                        # Fresh view-side grids (renderer reads from here)
                        player_fleet.grid = BattleGrid()
                        player_fleet.ships_placed = False
                        view_npc_fleet = world.get_component(npc_id, Fleet)
                        view_npc_fleet.grid = BattleGrid()
                        view_npc_fleet.ships_placed = False  # view never sees opponent ships

                        # Roll a new NPC profile per round — difficulty scales with run depth.
                        diff_ladder = ["easy", "easy", "medium", "medium", "hard"]
                        chosen_difficulty = diff_ladder[min(round_num, len(diff_ladder) - 1)]
                        profile = data_loader.random_npc_profile(chosen_difficulty) or {}
                        # Update IsNPC on both server (for AI) and view (for renderer dialogue lookup)
                        for w in (server.engine.world, world):
                            tag = w.get_component(npc_id, IsNPC)
                            name = w.get_component(npc_id, Name)
                            if tag is not None and profile:
                                tag.npc_id = profile.get("id", tag.npc_id)
                                tag.difficulty = profile.get("difficulty", chosen_difficulty)
                                tag.personality = profile.get("personality", tag.personality)
                                tag.traits = list(profile.get("traits", []))
                                tag.dialogue = dict(profile.get("dialogue", {}))
                                tag.portrait_key = f"portrait_{tag.npc_id}"
                                if name is not None:
                                    name.name = profile.get("name", name.name)
                        npc_tag = world.get_component(npc_id, IsNPC)
                        npc_name = world.get_component(npc_id, Name)

                        # Fresh NPC weapons for new round (server-side
                        # Inventory component on the NPC entity).
                        new_npc_inv = Inventory()
                        for _ in range(random.randint(1, 3)):
                            new_npc_inv.add_item(get_weighted_random_item())
                        server.engine.world.add_component(npc_id, new_npc_inv)

                        # Reset battle state + AI memory
                        selected_ship = None
                        horizontal = True
                        rb = _reset_battle_state(
                            player_id, npc_id,
                            difficulty=npc_tag.difficulty if npc_tag else "medium",
                        )
                        ai_driver.reset_for_new_round(rb.ai_state)
                        is_player_turn = rb.is_player_turn
                        ai_state = rb.ai_state
                        battle_over = rb.battle_over
                        player_won = rb.player_won
                        selected_weapon = rb.selected_weapon
                        npc_turn_timer = rb.npc_turn_timer
                        coord_buffer = rb.coord_buffer
                        reward_gold = rb.reward_gold
                        # In-place reset: handler_ctx (registered once on
                        # the view bus) holds references to these dicts.
                        # Rebinding the locals would orphan that handler.
                        stats.clear()
                        stats.update(_fresh_stats())
                        streak.clear()
                        streak.update(_fresh_streak(player_id, npc_id))

                        states.replace(State.PLACEMENT)
                        audio.play_music("assets/music/battle/oriath_dock.mp3")
                        renderer.messages.clear()
                        renderer.new_enemy_portrait(npc_tag.portrait_key if npc_tag else None)
                        renderer.set_enemy_label(
                            npc_name.name if npc_name else "Enemy",
                            npc_tag.difficulty if npc_tag else "",
                        )
                        renderer.add_message(f"Round {round_num + 1} — Place your ships!", (255, 255, 100))


if __name__ == "__main__":
    import sys as _sys
    # LAN multiplayer: `python3 main.py --host [port]` or `--join HOST[:port]`.
    # Everything else (no args, or unknown args) runs the solo game.
    from mp_battle import parse_mp_args, run_multiplayer
    mp = parse_mp_args(_sys.argv[1:])
    if mp is not None:
        role, host, port, name = mp
        _sys.exit(run_multiplayer(role, host, port, name=name))
    main()
