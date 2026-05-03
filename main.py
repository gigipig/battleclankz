"""Clankship — entry point.

Run: python main.py
"""

from __future__ import annotations

import random
import pygame

from engine.ecs import World
from engine.events import EventBus, ShotFired, BattleOver, ChestRevealed
from engine.game_state import StateStack, State
from engine.grid import BattleGrid, TileState, load_ship_templates
from engine.battle_renderer import BattleRenderer
from engine.actions import PlaceShipAction, ShootAction, ActionResult
from engine.ai import AIState, ai_pick_shot, ai_update_after_shot
from engine.items import (
    load_item_catalog, Inventory, Currency, Item, INVENTORY_SIZE,
    get_weighted_random_item, get_shop_items, get_shop_price, get_item_by_id,
    roll_chest_loot, RARITY_COLORS,
)
from engine import data_loader
from engine.audio import load_all_audio
from entities.components import Player, Fleet, Name, IsNPC


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

GOLD_PER_SINK = {2: 10, 3: 20, 4: 30, 5: 50}  # ship length -> gold reward
NPC_TURN_DELAY_MS = 600  # milliseconds to pause before NPC shoots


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


def setup() -> tuple[World, EventBus, BattleRenderer, StateStack, int, int]:
    world = World()
    bus = EventBus()

    # Load data
    data_loader.load_all()
    load_item_catalog()
    templates = load_ship_templates()
    world.set_resource("ship_templates", templates)
    world.set_resource("turn", 0)

    player_id = create_player(world)
    # Difficulty scales with the run length (turn resource), bounded to the
    # three buckets defined in data/npcs.json.
    round_num = world.get_resource("turn") or 0
    diff_ladder = ["easy", "easy", "medium", "medium", "hard"]
    chosen_difficulty = diff_ladder[min(round_num, len(diff_ladder) - 1)]
    npc_id = create_npc(world, difficulty=chosen_difficulty)

    # Player gets inventory and currency
    world.set_resource("player_inventory", Inventory())
    world.set_resource("player_currency", Currency())

    # NPC places ships randomly
    npc_fleet = world.get_component(npc_id, Fleet)
    npc_fleet.grid.place_ships_randomly(templates)
    npc_fleet.ships_placed = True

    # NPC gets a small starting inventory of weapons
    npc_inv = Inventory()
    for _ in range(random.randint(1, 3)):
        npc_inv.add_item(get_weighted_random_item())
    world.set_resource("npc_inventory", npc_inv)

    renderer = BattleRenderer()
    states = StateStack(State.PLACEMENT)

    # Pick a random portrait for this NPC encounter (requires sprites loaded later,
    # so init_display() wires them first — we pick again after that in main()).

    # Audio
    audio = load_all_audio()
    world.set_resource("audio", audio)

    return world, bus, renderer, states, player_id, npc_id


def start_battle(world: World, npc_id: int, player_id: int) -> None:
    """Called when placement ends — spawn chests on both grids so each side
    has loot the other can uncover."""
    npc_fleet = world.get_component(npc_id, Fleet)
    npc_fleet.grid.spawn_chests()
    player_fleet = world.get_component(player_id, Fleet)
    player_fleet.grid.spawn_chests()


# ---------------------------------------------------------------------------
# Weapon effects
# ---------------------------------------------------------------------------

def _fire_at_tile(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: EventBus,
    shooter_id: int,
    target_id: int,
) -> tuple[bool, str | None, bool]:
    """Fire a single shot at (x,y). Updates both grids and emits ShotFired
    (and ChestRevealed if applicable) so listeners — gold, streaks, effects —
    fire for area-weapon collateral the same way they do for direct shots.

    Returns (hit, sunk_name, chest_found).
    """
    if not target_grid.in_bounds(x, y):
        return False, None, False
    if shooter_grid.tracking[y][x] != TileState.UNKNOWN:
        return False, None, False  # already shot
    result, sunk, chest_found = target_grid.receive_shot(x, y)
    if result == TileState.UNKNOWN or result == TileState.SHIELDED:
        return False, None, False
    shooter_grid.tracking[y][x] = result
    is_hit = result == TileState.HIT
    sunk_name = sunk.name if sunk else ""
    bus.emit(ShotFired(
        shooter_id=shooter_id,
        target_id=target_id,
        x=x, y=y,
        hit=is_hit,
        sunk_ship=sunk_name,
    ))
    if chest_found:
        bus.emit(ChestRevealed(
            shooter_id=shooter_id,
            x=x, y=y,
        ))
    return is_hit, sunk_name or None, chest_found


def apply_napalm_spread(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: EventBus,
    shooter_id: int,
    target_id: int,
) -> list[str]:
    """Apply napalm spread: 45% chance to hit an adjacent tile. Returns messages."""
    messages = []
    if random.random() < 0.45:
        adjacents = []
        for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]:
            nx, ny = x + dx, y + dy
            if target_grid.in_bounds(nx, ny):
                if shooter_grid.tracking[ny][nx] == TileState.UNKNOWN:
                    adjacents.append((nx, ny))
        if adjacents:
            sx, sy = random.choice(adjacents)
            hit, sunk_name, _ = _fire_at_tile(
                target_grid, shooter_grid, sx, sy, bus, shooter_id, target_id,
            )
            coord = f"{chr(65 + sx)}{sy + 1}"
            if hit:
                messages.append(f"Napalm spreads to {coord} — HIT!")
                if sunk_name:
                    messages.append(f"{sunk_name} SUNK by napalm!")
            else:
                messages.append(f"Napalm spreads to {coord} — miss")
    return messages


def apply_sniper_effect(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: EventBus,
    shooter_id: int,
    target_id: int,
) -> list[str]:
    """If the sniper shot hit, destroy the entire ship."""
    messages = []
    ship = target_grid.get_ship_at(x, y)
    if ship and not ship.is_sunk(target_grid):
        for sx, sy in ship.segments:
            if target_grid.own[sy][sx] == TileState.SHIP:
                _fire_at_tile(
                    target_grid, shooter_grid, sx, sy,
                    bus, shooter_id, target_id,
                )
        messages.append(f"Turbo Missile obliterates {ship.name}!")
    return messages


def apply_area_effect(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    tiles: list[tuple[int, int]],
    weapon_name: str,
    bus: EventBus,
    shooter_id: int,
    target_id: int,
) -> list[str]:
    """Fire at multiple tiles. Returns messages."""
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


def apply_scatter(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: EventBus,
    shooter_id: int,
    target_id: int,
) -> list[str]:
    """Hit target + 1-2 random adjacent unknown tiles."""
    extra_count = random.randint(1, 2)
    adjacents = []
    for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0), (-1, -1), (1, -1), (-1, 1), (1, 1)]:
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
    bus: EventBus,
    shooter_id: int,
    target_id: int,
) -> list[str]:
    """Blast in a radius x radius area centered on (x, y)."""
    half = radius // 2
    tiles = []
    for dy in range(-half, half + 1):
        for dx in range(-half, half + 1):
            if dx == 0 and dy == 0:
                continue  # center already hit by the shot action
            tiles.append((x + dx, y + dy))
    return apply_area_effect(
        target_grid, shooter_grid, tiles, weapon_name,
        bus, shooter_id, target_id,
    )


def apply_clear_row(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    y: int,
    bus: EventBus,
    shooter_id: int,
    target_id: int,
) -> list[str]:
    """Fire across every tile in a row."""
    tiles = [(c, y) for c in range(target_grid.size)]
    return apply_area_effect(
        target_grid, shooter_grid, tiles, "Broadside",
        bus, shooter_id, target_id,
    )


def apply_clear_col(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int,
    bus: EventBus,
    shooter_id: int,
    target_id: int,
) -> list[str]:
    """Fire down every tile in a column."""
    tiles = [(x, r) for r in range(target_grid.size)]
    return apply_area_effect(
        target_grid, shooter_grid, tiles, "Torpedo Salvo",
        bus, shooter_id, target_id,
    )


def apply_carpet_bomb(
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: EventBus,
    shooter_id: int,
    target_id: int,
) -> list[str]:
    """5x1 horizontal strike centered on (x, y)."""
    tiles = [(x + dx, y) for dx in range(-2, 3) if dx != 0]
    return apply_area_effect(
        target_grid, shooter_grid, tiles, "Carpet Bomb",
        bus, shooter_id, target_id,
    )


def apply_shield_to_ship(
    own_grid: BattleGrid,
    x: int, y: int,
    strength: int,
) -> tuple[bool, str]:
    """Apply shield charges to the ship at (x, y) on the player's own grid."""
    ship = own_grid.get_ship_at(x, y)
    if ship is None:
        return False, "No ship at that tile."
    if ship.is_sunk(own_grid):
        return False, f"{ship.name} is already sunk."
    ship.shield += strength
    return True, f"Shield applied to {ship.name} (+{strength})"


def apply_move_ship(
    own_grid: BattleGrid,
    x: int, y: int,
    direction: int,
) -> tuple[bool, str]:
    """Move the ship at (x, y) forward (1) or backward (-1) by 2 tiles.

    Forward = bow direction. The ship must not overlap another ship or
    leave the grid; hit/miss tiles under the old position are cleared.
    """
    ship = own_grid.get_ship_at(x, y)
    if ship is None:
        return False, "No ship at that tile."
    if ship.is_sunk(own_grid):
        return False, f"{ship.name} is already sunk."
    if any(own_grid.own[sy][sx] == TileState.HIT for sx, sy in ship.segments):
        return False, f"{ship.name} is damaged — cannot move."

    dx = direction * (1 if ship.horizontal else 0) * 2
    dy = direction * (0 if ship.horizontal else 1) * 2
    old_segments = list(ship.segments)
    new_segments = [(sx + dx, sy + dy) for sx, sy in old_segments]
    # Bounds
    for sx, sy in new_segments:
        if not own_grid.in_bounds(sx, sy):
            return False, "Not enough room to move."
    # No collision with other ships
    old_set = set(old_segments)
    for sx, sy in new_segments:
        if (sx, sy) in old_set:
            continue
        tile = own_grid.own[sy][sx]
        if tile == TileState.SHIP:
            return False, "Blocked by another ship."

    # Move by updating the ship's anchor; segments is derived
    for sx, sy in old_segments:
        own_grid.own[sy][sx] = TileState.WATER
    ship.x += dx
    ship.y += dy
    for sx, sy in ship.segments:
        own_grid.own[sy][sx] = TileState.SHIP
    return True, f"{ship.name} moved."


def apply_sonar(
    target_grid: BattleGrid,
    x: int, y: int,
) -> list[str]:
    """Reveal whether ships exist in a 3x3 area. No damage."""
    found = 0
    for dy in range(-1, 2):
        for dx in range(-1, 2):
            nx, ny = x + dx, y + dy
            if target_grid.in_bounds(nx, ny):
                tile = target_grid.own[ny][nx]
                if tile == TileState.SHIP:
                    found += 1
    if found:
        return [f"Sonar: {found} ship segment(s) detected nearby!"]
    else:
        return ["Sonar: area clear — no ships detected."]


def apply_scout(
    target_grid: BattleGrid,
    x: int, y: int,
) -> list[str]:
    """Scouting Outpost: wider 5x5 scan. Reports segments found."""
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


def apply_repair(own_grid: BattleGrid, x: int, y: int) -> tuple[bool, str]:
    """Villager Crew: restore one hit segment on the ship at (x, y)."""
    ship = own_grid.get_ship_at(x, y)
    if ship is None:
        return False, "No ship at that tile."
    if ship.is_sunk(own_grid):
        return False, f"{ship.name} is already lost."
    for sx, sy in ship.segments:
        if own_grid.own[sy][sx] == TileState.HIT:
            own_grid.own[sy][sx] = TileState.SHIP
            return True, f"Crew patched {ship.name} at ({sx},{sy})."
    return False, f"{ship.name} has no damage to repair."


def _apply_weapon(
    effect: str,
    is_hit: bool,
    target_grid: BattleGrid,
    shooter_grid: BattleGrid,
    x: int, y: int,
    bus: EventBus,
    shooter_id: int,
    target_id: int,
) -> list[str]:
    """Dispatch weapon effect. Returns messages."""
    if effect == "napalm" and is_hit:
        return apply_napalm_spread(target_grid, shooter_grid, x, y, bus, shooter_id, target_id)
    elif effect == "sniper" and is_hit:
        return apply_sniper_effect(target_grid, shooter_grid, x, y, bus, shooter_id, target_id)
    elif effect == "scatter":
        return apply_scatter(target_grid, shooter_grid, x, y, bus, shooter_id, target_id)
    elif effect == "blast_3x3":
        return apply_blast(target_grid, shooter_grid, x, y, 3, "Depth Charge", bus, shooter_id, target_id)
    elif effect == "blast_5x5":
        return apply_blast(target_grid, shooter_grid, x, y, 5, "Hellfire Barrage", bus, shooter_id, target_id)
    elif effect == "clear_row":
        return apply_clear_row(target_grid, shooter_grid, y, bus, shooter_id, target_id)
    elif effect == "clear_col":
        return apply_clear_col(target_grid, shooter_grid, x, bus, shooter_id, target_id)
    elif effect == "carpet_bomb":
        return apply_carpet_bomb(target_grid, shooter_grid, x, y, bus, shooter_id, target_id)
    elif effect == "sonar":
        return apply_sonar(target_grid, x, y)
    elif effect == "scout":
        return apply_scout(target_grid, x, y)
    return []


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

    world, bus, renderer, states, player_id, npc_id = setup()
    screen = renderer.init_display()
    npc_tag = world.get_component(npc_id, IsNPC)
    npc_name = world.get_component(npc_id, Name)
    renderer.new_enemy_portrait(npc_tag.portrait_key if npc_tag else None)
    renderer.set_enemy_label(npc_name.name if npc_name else "Enemy",
                             npc_tag.difficulty if npc_tag else "")
    clock = pygame.time.Clock()

    templates = world.get_resource("ship_templates")
    player_fleet = world.get_component(player_id, Fleet)
    npc_fleet = world.get_component(npc_id, Fleet)
    inventory = world.get_resource("player_inventory")
    currency = world.get_resource("player_currency")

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

    # Battle stats — reset on each new battle
    stats = {"shots": 0, "hits": 0, "sunk": 0}

    # Clean-sink streak tracker, keyed by shooter id.
    # A ship sunk without any misses since the previous sink grants a
    # +0.2 additive gold multiplier that keeps accumulating until a miss
    # resets it. NPC doesn't earn gold yet but we track symmetrically.
    streak = {
        player_id: {"miss_since_sink": 0, "mult": 1.0},
        npc_id: {"miss_since_sink": 0, "mult": 1.0},
    }

    audio = world.get_resource("audio")

    # Start menu music
    audio.play_music("assets/music/menu_theme.ogg")

    def npc_say(key: str) -> None:
        """Pull an NPC dialogue line by key and show it in the log."""
        tag = world.get_component(npc_id, IsNPC)
        if tag is None:
            return
        line = tag.dialogue.get(key)
        if not line:
            return
        renderer.add_message(f"{world.get_component(npc_id, Name).name}: {line}", (200, 170, 230))

    # Wire up events
    def on_shot(event: ShotFired) -> None:
        nonlocal currency, reward_gold
        shooter_name = world.get_component(event.shooter_id, Name)
        name = shooter_name.name if shooter_name else "???"
        if event.shooter_id == player_id:
            stats["shots"] += 1
            if event.hit:
                stats["hits"] += 1
            if event.sunk_ship:
                stats["sunk"] += 1
        audio.play("shot_fire")
        # Which grid the splash/explosion lands on: player shooting → top (tracking),
        # enemy shooting → bottom (own fleet).
        which = "top" if event.shooter_id == player_id else "bottom"
        shooter_streak = streak.setdefault(
            event.shooter_id, {"miss_since_sink": 0, "mult": 1.0},
        )

        if event.hit:
            msg = f"{name} hits at {chr(65 + event.x)}{event.y + 1}!"
            audio.play("hit")
            renderer.spawn_effect("explosion", event.x, event.y, which, 500)
            if event.sunk_ship:
                msg += f" {event.sunk_ship} SUNK!"
                audio.play("ship_sunk")
                renderer.spawn_effect("ship_sinking", event.x, event.y, which, 900)

                # Clean-sink streak: no missed shots since the last sink
                # means this one was "consecutive without missing" — add
                # +0.2 to the gold multiplier. A miss resets it to 1.0.
                is_clean = shooter_streak["miss_since_sink"] == 0
                if is_clean:
                    shooter_streak["mult"] += 0.2
                else:
                    shooter_streak["mult"] = 1.0
                shooter_streak["miss_since_sink"] = 0

                # Award gold to player on sink (multiplier applies here).
                if event.shooter_id == player_id:
                    audio.play("gold_collect")
                    for ship in npc_fleet.grid.ships:
                        if ship.name == event.sunk_ship:
                            base_gold = GOLD_PER_SINK.get(ship.length, 15)
                            mult = shooter_streak["mult"]
                            gold = int(round(base_gold * mult))
                            currency.gold += gold
                            reward_gold += gold
                            if is_clean and mult > 1.0:
                                renderer.add_message(
                                    f"Clean sink! +{gold} gold (x{mult:.1f})",
                                    (255, 215, 0),
                                )
                            else:
                                renderer.add_message(f"+{gold} gold!", (255, 215, 0))
                            break
                elif is_clean and shooter_streak["mult"] > 1.0:
                    # NPC got a clean sink — flavor line so the player feels it.
                    renderer.add_message(
                        f"Enemy clean sink! (x{shooter_streak['mult']:.1f})",
                        (230, 110, 110),
                    )
            renderer.add_message(msg, (255, 80, 60))
            # NPC taunts — only on a chance, to avoid spam
            if random.random() < 0.35:
                if event.shooter_id == npc_id:
                    npc_say("sunk" if event.sunk_ship else "hit")
                elif event.shooter_id == player_id:
                    npc_say("player_sunk" if event.sunk_ship else "player_hit")
        else:
            audio.play("miss")
            renderer.spawn_effect("splash", event.x, event.y, which, 350)
            renderer.add_message(f"{name} misses at {chr(65 + event.x)}{event.y + 1}.", (150, 150, 170))
            shooter_streak["miss_since_sink"] += 1
            shooter_streak["mult"] = 1.0
            if random.random() < 0.20:
                if event.shooter_id == npc_id:
                    npc_say("miss")
                elif event.shooter_id == player_id:
                    npc_say("player_miss")

    def on_chest(event: ChestRevealed) -> None:
        nonlocal reward_gold
        audio.play("chest_reveal")
        which = "top" if event.shooter_id == player_id else "bottom"
        renderer.spawn_effect("chest_open", event.x, event.y, which, 700)

        if event.shooter_id != player_id:
            # NPC reveals: only item loot is meaningful (no NPC currency).
            # Gold/dice rolls fall through to a flavor message so the player
            # still gets feedback that the NPC "found something".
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
            return

        # Capture whether the player had an empty slot BEFORE revealing.
        # This enforces the design rule: you must already have space to pick up.
        had_slot = inventory.has_empty_slot()
        loot = roll_chest_loot()
        kind = loot.get("type", "empty")

        if kind == "gold":
            amt = loot["amount"]
            currency.gold += amt
            reward_gold += amt
            audio.play("gold_collect")
            renderer.add_message(f"Chest! +{amt} gold", (255, 215, 0))
        elif kind == "dice":
            amt = loot["amount"]
            currency.liars_dice += amt
            audio.play("chest_open")
            renderer.add_message(f"Chest! +{amt} liar's dice", (255, 215, 0))
        elif kind == "item":
            item = loot["item"]
            if had_slot and inventory.add_item(item):
                audio.play("chest_open")
                renderer.add_message(
                    f"Chest! Found: {item.name} ({item.rarity.value})", item.color,
                )
            else:
                renderer.add_message(
                    f"Chest held {item.name} but no empty slot — lost!", (200, 150, 50),
                )
        else:
            renderer.add_message("Chest was empty...", (150, 150, 170))

    def on_battle_over(event: BattleOver) -> None:
        nonlocal battle_over, player_won
        battle_over = True
        player_won = (event.winner_id == player_id)
        if player_won:
            audio.play("victory")
            audio.play_music("assets/music/victory.ogg", loops=0)
            npc_say("defeat")
        else:
            audio.play("defeat")
            audio.play_music("assets/music/defeat.ogg", loops=0)
            npc_say("victory")

    bus.on(ShotFired, on_shot)
    bus.on(ChestRevealed, on_chest)
    bus.on(BattleOver, on_battle_over)

    while True:
        dt = clock.tick(60)
        mx, my = pygame.mouse.get_pos()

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
                action = PlaceShipAction(
                    entity_id=player_id,
                    ship_index=selected_ship,
                    x=cursor_grid[0],
                    y=cursor_grid[1],
                    horizontal=horizontal,
                )
                action_result = action.execute(world, bus)
                if action_result.succeeded:
                    renderer.add_message(f"Placed {templates[selected_ship].name}", (50, 200, 100))
                    selected_ship = None
                    if player_fleet.ships_placed:
                        start_battle(world, npc_id, player_id)
                        states.replace(State.PLAYING)
                        audio.play_music("assets/music/battle.ogg")
                        renderer.add_message("All ships placed! Battle begins!", (255, 255, 100))
                        npc_say("intro")
                else:
                    renderer.add_message(action_result.message, (200, 50, 50))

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
                    # Manual end-turn: only meaningful if no shot was queued.
                    if shot is None:
                        renderer.add_message(
                            "Pick a target — left-click the enemy waters or type a coord (e.g. B7).",
                            (200, 180, 80),
                        )
                elif key_action == "btn_powerup":
                    # Auto-select first powerup in the strip if any.
                    powerups = [s for s in inventory.slots if s is not None and not s.is_weapon]
                    if powerups:
                        selected_weapon = powerups[0]
                        renderer.add_message(
                            f"{selected_weapon.name} — click your fleet to apply",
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
                            f"{selected_weapon.name} — click your fleet to apply",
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
                                f"{item.name} — click your fleet to apply",
                                item.color,
                            )

                # Non-weapon item applied on own grid click (shield / move ship)
                if own_click is not None and selected_weapon is not None and not selected_weapon.is_weapon:
                    cx, cy = own_click
                    applied_msg = None
                    if selected_weapon.effect == "shield":
                        strength = int(selected_weapon.extra.get("strength", 1))
                        ok, msg = apply_shield_to_ship(player_fleet.grid, cx, cy, strength)
                        applied_msg = msg
                        if ok:
                            audio.play("shield_absorb")
                            renderer.spawn_effect("chest_open", cx, cy, "bottom", 400)
                            inventory.consume(selected_weapon)
                            if selected_weapon.uses == 0:
                                selected_weapon = None
                    elif selected_weapon.effect == "repair":
                        ok, msg = apply_repair(player_fleet.grid, cx, cy)
                        applied_msg = msg
                        if ok:
                            audio.play("repair")
                            renderer.spawn_effect("chest_open", cx, cy, "bottom", 400)
                            inventory.consume(selected_weapon)
                            if selected_weapon.uses == 0:
                                selected_weapon = None
                    elif selected_weapon.effect == "move_ship":
                        direction = int(selected_weapon.extra.get("direction", 1))
                        ok, msg = apply_move_ship(player_fleet.grid, cx, cy, direction)
                        applied_msg = msg
                        if ok:
                            audio.play("item_pickup")
                            inventory.consume(selected_weapon)
                            if selected_weapon.uses == 0:
                                selected_weapon = None
                    else:
                        applied_msg = f"{selected_weapon.name} can't target the fleet."
                    if applied_msg:
                        renderer.add_message(applied_msg, (200, 180, 80))

                if shot is not None:
                    action = ShootAction(
                        entity_id=player_id,
                        target_id=npc_id,
                        x=shot[0],
                        y=shot[1],
                    )
                    result = action.execute(world, bus)
                    if result.succeeded:
                        is_hit = result.data.get("hit", False)
                        was_shielded = result.data.get("shielded", False)

                        # Apply weapon effects (only on real hit, not shield)
                        if was_shielded:
                            audio.play("shield_absorb")

                        if selected_weapon and selected_weapon.is_weapon:
                            if not was_shielded:
                                if selected_weapon.item_id in ("trebuchet", "catapult_volley", "siege_roller"):
                                    audio.play("siege_fire")
                                elif selected_weapon.item_id == "war_wolf":
                                    audio.play("warwolf")
                                msgs = _apply_weapon(
                                    selected_weapon.effect, is_hit,
                                    npc_fleet.grid, player_fleet.grid,
                                    shot[0], shot[1], bus, player_id, npc_id,
                                )
                                for m in msgs:
                                    renderer.add_message(m, (255, 140, 50))

                                # Re-check victory after area weapons
                                if npc_fleet.grid.all_ships_sunk() and not battle_over:
                                    bus.emit(BattleOver(
                                        winner_id=player_id,
                                        loser_id=npc_id,
                                    ))

                            # Consume the weapon — even a shielded shot uses up the charge.
                            if selected_weapon.is_consumable and selected_weapon.effect != "single_shot":
                                inventory.consume(selected_weapon)
                                if selected_weapon.uses == 0:
                                    selected_weapon = None

                        extra = result.data.get("extra_turn", False)
                        if not extra:
                            is_player_turn = False
                            npc_turn_timer = NPC_TURN_DELAY_MS
                    elif result.message:
                        renderer.add_message(result.message, (200, 150, 50))

            elif not is_player_turn and not battle_over:
                # NPC turn with delay
                pygame.event.pump()
                npc_turn_timer -= dt
                if npc_turn_timer <= 0:
                    npc_inv = world.get_resource("npc_inventory")
                    ai_shot = ai_pick_shot(ai_state, npc_fleet.grid)
                    if ai_shot is None:
                        is_player_turn = True
                        continue
                    shot_x, shot_y = ai_shot

                    # NPC randomly decides whether to use a weapon (30% chance)
                    npc_weapon = None
                    if npc_inv and random.random() < 0.30:
                        weapons = npc_inv.get_weapons()
                        # Don't pick standard_shot as a "special" weapon
                        special = [(i, w) for i, w in weapons if w.effect != "single_shot"]
                        if special:
                            slot_idx, npc_weapon = random.choice(special)

                    action = ShootAction(
                        entity_id=npc_id,
                        target_id=player_id,
                        x=shot_x,
                        y=shot_y,
                    )
                    result = action.execute(world, bus)
                    if result.succeeded:
                        hit = result.data.get("hit", False)
                        was_shielded = result.data.get("shielded", False)
                        sunk = result.data.get("sunk", "")

                        # NPC weapon effects
                        if npc_weapon:
                            if not was_shielded:
                                msgs = _apply_weapon(
                                    npc_weapon.effect, hit,
                                    player_fleet.grid, npc_fleet.grid,
                                    shot_x, shot_y, bus, npc_id, player_id,
                                )
                                for m in msgs:
                                    renderer.add_message(f"Enemy: {m}", (200, 100, 100))
                                # Check if player lost after area weapon
                                if player_fleet.grid.all_ships_sunk() and not battle_over:
                                    bus.emit(BattleOver(
                                        winner_id=npc_id,
                                        loser_id=player_id,
                                    ))
                            # Consume the weapon — shielded or not, the charge is spent.
                            if npc_weapon.is_consumable:
                                npc_inv.consume(npc_weapon)

                        # AI state tracking
                        sunk_segs = None
                        if sunk:
                            for ship in player_fleet.grid.ships:
                                if ship.name == sunk:
                                    sunk_segs = ship.segments
                                    break
                        ai_update_after_shot(ai_state, shot_x, shot_y, hit, sunk_segs)
                        extra = result.data.get("extra_turn", False)
                        if extra:
                            npc_turn_timer = NPC_TURN_DELAY_MS
                        else:
                            is_player_turn = True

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
                    # Generate reward choices (reward_gold already tracked by on_shot)
                    reward_choices = [get_weighted_random_item() for _ in range(3)]
                    states.replace(State.REWARDS)
                else:
                    # Lost — full reset
                    world, bus, renderer, states, player_id, npc_id = setup()
                    screen = renderer.init_display()
                    npc_tag = world.get_component(npc_id, IsNPC)
                    npc_name = world.get_component(npc_id, Name)
                    renderer.new_enemy_portrait(npc_tag.portrait_key if npc_tag else None)
                    renderer.set_enemy_label(
                        npc_name.name if npc_name else "Enemy",
                        npc_tag.difficulty if npc_tag else "",
                    )
                    templates = world.get_resource("ship_templates")
                    player_fleet = world.get_component(player_id, Fleet)
                    npc_fleet = world.get_component(npc_id, Fleet)
                    inventory = world.get_resource("player_inventory")
                    currency = world.get_resource("player_currency")
                    selected_ship = None
                    horizontal = True
                    is_player_turn = True
                    ai_state = AIState(difficulty="medium")
                    battle_over = False
                    player_won = False
                    selected_weapon = None
                    npc_turn_timer = 0
                    coord_buffer = ""
                    reward_choices = []
                    reward_gold = 0
                    shop_items = []
                    stats = {"shots": 0, "hits": 0, "sunk": 0}
                    streak = {
                        player_id: {"miss_since_sink": 0, "mult": 1.0},
                        npc_id: {"miss_since_sink": 0, "mult": 1.0},
                    }
                    bus.on(ShotFired, on_shot)
                    bus.on(ChestRevealed, on_chest)
                    bus.on(BattleOver, on_battle_over)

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
                                item = inventory.slots[i] if i < len(inventory.slots) else None
                                if item is not None:
                                    sale_price = max(1, get_shop_price(item) // 2)
                                    currency.gold += sale_price
                                    inventory.remove_at(i)
                                    audio.play("gold_collect")
                                    renderer.add_message(
                                        f"Sold {item.name} for {sale_price}g",
                                        (255, 215, 0),
                                    )
                                break

                if event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        raise SystemExit()

                    # Buy with number keys
                    buy_idx = None
                    if pygame.K_1 <= event.key <= pygame.K_5:
                        buy_idx = event.key - pygame.K_1

                    if buy_idx is not None and buy_idx < len(shop_items):
                        item = shop_items[buy_idx]
                        price = get_shop_price(item)
                        if currency.gold >= price and inventory.has_empty_slot():
                            currency.gold -= price
                            inventory.add_item(item)
                            audio.play("shop_buy")
                            renderer.add_message(f"Bought {item.name} for {price}g", item.color)
                            shop_items.pop(buy_idx)
                        elif currency.gold < price:
                            renderer.add_message("Not enough gold!", (200, 50, 50))
                        else:
                            renderer.add_message("Inventory full!", (200, 50, 50))

                    # Liar's dice to refresh shop
                    if event.key == pygame.K_d and currency.liars_dice > 0:
                        currency.liars_dice -= 1
                        shop_items = get_shop_items(random.randint(3, 4))
                        audio.play("shop_reroll")
                        renderer.add_message("Shop refreshed! (-1 die)", (255, 215, 0))

                    # Continue to next battle
                    if event.key == pygame.K_SPACE:
                        # Start new round — reset grids, keep inventory/currency
                        round_num = world.get_resource("turn") + 1
                        world.set_resource("turn", round_num)

                        # New grids for both players
                        new_player_grid = BattleGrid()
                        player_fleet.grid = new_player_grid
                        player_fleet.ships_placed = False

                        new_npc_grid = BattleGrid()
                        npc_fleet.grid = new_npc_grid
                        npc_fleet.grid.place_ships_randomly(templates)
                        npc_fleet.ships_placed = True

                        # Roll a new NPC profile per round — difficulty scales with run depth.
                        diff_ladder = ["easy", "easy", "medium", "medium", "hard"]
                        chosen_difficulty = diff_ladder[min(round_num, len(diff_ladder) - 1)]
                        profile = data_loader.random_npc_profile(chosen_difficulty) or {}
                        npc_tag = world.get_component(npc_id, IsNPC)
                        npc_name = world.get_component(npc_id, Name)
                        if npc_tag is not None and profile:
                            npc_tag.npc_id = profile.get("id", npc_tag.npc_id)
                            npc_tag.difficulty = profile.get("difficulty", chosen_difficulty)
                            npc_tag.personality = profile.get("personality", npc_tag.personality)
                            npc_tag.traits = list(profile.get("traits", []))
                            npc_tag.dialogue = dict(profile.get("dialogue", {}))
                            npc_tag.portrait_key = f"portrait_{npc_tag.npc_id}"
                            if npc_name is not None:
                                npc_name.name = profile.get("name", npc_name.name)

                        # Fresh NPC weapons for new round
                        new_npc_inv = Inventory()
                        for _ in range(random.randint(1, 3)):
                            new_npc_inv.add_item(get_weighted_random_item())
                        world.set_resource("npc_inventory", new_npc_inv)

                        # Reset battle state
                        selected_ship = None
                        horizontal = True
                        is_player_turn = True
                        ai_state = AIState(difficulty=npc_tag.difficulty if npc_tag else "medium")
                        battle_over = False
                        player_won = False
                        selected_weapon = None
                        npc_turn_timer = 0
                        coord_buffer = ""
                        reward_gold = 0
                        stats = {"shots": 0, "hits": 0, "sunk": 0}
                        streak = {
                            player_id: {"miss_since_sink": 0, "mult": 1.0},
                            npc_id: {"miss_since_sink": 0, "mult": 1.0},
                        }

                        states.replace(State.PLACEMENT)
                        audio.play_music("assets/music/menu_theme.ogg")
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
        role, host, port = mp
        _sys.exit(run_multiplayer(role, host, port))
    main()
