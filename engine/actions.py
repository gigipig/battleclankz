"""Action/command pattern — the single path for all game mutations.

Every change to game state starts as an Action:
  - Player clicks the enemy grid → ShootAction
  - AI decides to attack → ShootAction
  - Network client sends intent → deserialized into an Action

Actions are validated, executed, and produce Results. This gives us:
  - Networking for free (serialize actions over the wire)
  - AI parity (AI and players use the same interface)
  - Undo/replay capability
  - Clean separation of intent from execution
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from enum import Enum, auto

if TYPE_CHECKING:
    from engine.events import EventBus
    from engine.ecs import World


# ---------------------------------------------------------------------------
# Action results
# ---------------------------------------------------------------------------

class ResultType(Enum):
    SUCCESS = auto()
    FAILURE = auto()  # invalid but not an error (walk into wall)
    ERROR = auto()    # shouldn't happen (bug)


@dataclass
class ActionResult:
    result_type: ResultType
    message: str = ""
    data: dict = field(default_factory=dict)

    @property
    def succeeded(self) -> bool:
        return self.result_type == ResultType.SUCCESS

    @staticmethod
    def success(message: str = "", **data) -> ActionResult:
        return ActionResult(ResultType.SUCCESS, message, data)

    @staticmethod
    def failure(message: str = "", **data) -> ActionResult:
        return ActionResult(ResultType.FAILURE, message, data)


# ---------------------------------------------------------------------------
# Base action
# ---------------------------------------------------------------------------

@dataclass
class Action:
    """Base class for all actions.

    Subclasses implement ``execute()`` which receives the world and event bus.
    The action pattern means game logic lives in focused, testable units
    rather than scattered across a monolithic update function.
    """
    entity_id: int  # the entity performing the action

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        raise NotImplementedError

    # ---- Network serialization ---------------------------------------
    # Actions flow over the wire as small JSON envelopes of the form
    #   {"type": "<ActionName>", "fields": {...dataclass fields...}}
    # A host deserializes, validates, executes, and then broadcasts
    # the resulting events to connected clients.

    def to_dict(self) -> dict:
        """Serialize this action to a JSON-safe dict."""
        from dataclasses import asdict
        return {"type": self.__class__.__name__, "fields": asdict(self)}


# Registry of serializable Action types. Subclasses add themselves via
# ``register_action``; ``action_from_dict`` looks the type up by name.
_ACTION_REGISTRY: dict[str, type[Action]] = {}


def register_action(cls: type[Action]) -> type[Action]:
    """Decorator: register an Action subclass for network deserialization."""
    _ACTION_REGISTRY[cls.__name__] = cls
    return cls


def action_from_dict(payload: dict) -> Action:
    """Rebuild an Action from a to_dict() payload. Raises on unknown types."""
    type_name = payload.get("type")
    fields = payload.get("fields") or {}
    cls = _ACTION_REGISTRY.get(type_name)
    if cls is None:
        raise ValueError(f"Unknown action type: {type_name!r}")
    return cls(**fields)


def registered_actions() -> dict[str, type[Action]]:
    """Read-only view of the action registry (name -> class)."""
    return dict(_ACTION_REGISTRY)


# ---------------------------------------------------------------------------
# Battleships actions
# ---------------------------------------------------------------------------

@register_action
@dataclass
class PlaceShipAction(Action):
    """Place a ship on this entity's grid."""
    ship_index: int = 0  # index into the ship templates list
    x: int = 0
    y: int = 0
    horizontal: bool = True

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from engine.events import ShipPlaced
        from engine.grid import templates_for
        from entities.components import Fleet

        fleet = world.get_component(self.entity_id, Fleet)
        if fleet is None:
            return ActionResult.failure("Entity has no fleet")

        grid = fleet.grid
        # Roster-aware: MP players have a per-entity FleetRoster; solo
        # falls back to the global ``ship_templates`` resource.
        templates = templates_for(world, self.entity_id)
        if self.ship_index < 0 or self.ship_index >= len(templates):
            return ActionResult.failure("Invalid ship index")

        template = templates[self.ship_index]

        # Check if this ship type is already placed
        for ship in grid.ships:
            if ship.ship_id == template.ship_id:
                return ActionResult.failure(f"{template.name} already placed")

        ship = grid.place_ship(template, self.x, self.y, self.horizontal)
        if ship is None:
            return ActionResult.failure("Invalid placement")

        bus.emit(ShipPlaced(
            entity_id=self.entity_id,
            ship_id=template.ship_id,
            x=self.x, y=self.y,
            horizontal=self.horizontal,
        ))

        # Check if THIS fleet is now fully placed.
        if len(grid.ships) == len(templates):
            fleet.ships_placed = True
            # And if EVERY fleet in the world is now placed, fire
            # AllShipsPlaced so MP / multi-party setups can transition
            # to battle without each peer tracking placement counts.
            # Solo benefits too: NPC's fleet is pre-placed at setup, so
            # this fires the moment the player finishes placement.
            from engine.events import AllShipsPlaced
            if all(f.ships_placed for _, f in world.query(Fleet)):
                bus.emit(AllShipsPlaced())

        return ActionResult.success(f"Placed {template.name}")


@register_action
@dataclass
class ShieldAction(Action):
    """Apply N shield charges to the ship at (x, y) on this entity's own grid.

    Used by the `shield` and `phase_ship` powerup effects (Rusty Plating,
    Iron Hull, Cursed Barrier, Paladin's Blessing, Ghost Ship).
    """
    x: int = 0
    y: int = 0
    strength: int = 1

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from entities.components import Fleet

        fleet = world.get_component(self.entity_id, Fleet)
        if fleet is None:
            return ActionResult.failure("Entity has no fleet")
        ship = fleet.grid.get_ship_at(self.x, self.y)
        if ship is None:
            return ActionResult.failure("No ship at that tile.")
        if ship.is_sunk(fleet.grid):
            return ActionResult.failure(f"{ship.name} is already sunk.")
        ship.shield += int(self.strength)
        return ActionResult.success(
            f"Shield applied to {ship.name} (+{self.strength})",
            ship_name=ship.name,
        )


@register_action
@dataclass
class ShieldAllAction(Action):
    """Apply +N shield charges to every surviving ship on this entity's grid.

    Used by Barnacle Armor (`shield_all` effect).
    """
    strength: int = 1

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from entities.components import Fleet

        fleet = world.get_component(self.entity_id, Fleet)
        if fleet is None:
            return ActionResult.failure("Entity has no fleet")
        applied = 0
        for ship in fleet.grid.ships:
            if not ship.is_sunk(fleet.grid):
                ship.shield += int(self.strength)
                applied += 1
        if applied == 0:
            return ActionResult.failure("No surviving ships to armor.")
        return ActionResult.success(
            f"Barnacle Armor: +{self.strength} shield to {applied} ship(s)!",
            ships_armored=applied,
        )


# ---------------------------------------------------------------------------
# Game-rule helper: movement & repair clear miss markers
# ---------------------------------------------------------------------------
#
# Every relocation- or repair-style effect erases the MISS markers on the
# actor's own grid (and mirrors that on each opposing fleet's tracking grid).
# This is the *cost* of healing/moving — the opponent loses the search pins
# they earned. RepairAction and MoveShipAction call this helper after a
# successful mutation; future relocators (e.g. SwapShipsAction for Siren
# Song) should call it too so the rule stays uniform.

def _apply_movement_clears_misses(world: "World", bus: "EventBus", entity_id: int) -> None:
    """Apply the movement/repair clears-misses rule. See module docstring."""
    from engine.events import MissesCleared
    from entities.components import Fleet

    own_fleet = world.get_component(entity_id, Fleet)
    if own_fleet is None:
        return
    cleared = own_fleet.grid.clear_misses()
    if not cleared:
        return
    # The actor sees the misses on their own grid fade.
    bus.emit(MissesCleared(entity_id=entity_id, tiles=list(cleared)))
    # Every opposing fleet had those same coords pinned as misses on their
    # tracking grid — revert them to UNKNOWN so they can re-shoot.
    for other_id, other_fleet in world.query(Fleet):
        if other_id == entity_id:
            continue
        mirrored = other_fleet.grid.clear_tracking_at(cleared)
        if mirrored:
            bus.emit(MissesCleared(entity_id=other_id, tiles=list(mirrored)))


@register_action
@dataclass
class RepairAction(Action):
    """Patch one damaged segment on the ship at (x, y) on this entity's grid.

    Used by Villager Crew (`repair` effect). Applying this also wipes every
    MISS marker on the actor's grid (and the corresponding tracking misses
    on opposing grids) — see ``_apply_movement_clears_misses``.
    """
    x: int = 0
    y: int = 0

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from engine.grid import TileState
        from entities.components import Fleet

        fleet = world.get_component(self.entity_id, Fleet)
        if fleet is None:
            return ActionResult.failure("Entity has no fleet")
        grid = fleet.grid
        ship = grid.get_ship_at(self.x, self.y)
        if ship is None:
            return ActionResult.failure("No ship at that tile.")
        if ship.is_sunk(grid):
            return ActionResult.failure(f"{ship.name} is already lost.")
        for sx, sy in ship.segments:
            if grid.own[sy][sx] == TileState.HIT:
                grid.own[sy][sx] = TileState.SHIP
                _apply_movement_clears_misses(world, bus, self.entity_id)
                return ActionResult.success(
                    f"Crew patched {ship.name} at ({sx},{sy}).",
                    ship_name=ship.name, sx=sx, sy=sy,
                )
        return ActionResult.failure(f"{ship.name} has no damage to repair.")


@register_action
@dataclass
class MoveShipAction(Action):
    """Slide the ship at (x, y) forward (1) or backward (-1) by 2 tiles.

    Used by Full Steam Ahead / Reverse Engines (`move_ship` effect).
    Requires the ship to be undamaged and the destination clear.
    Successful moves also wipe every MISS marker on the actor's grid (and
    the corresponding tracking misses on opposing grids) —
    see ``_apply_movement_clears_misses``.
    """
    x: int = 0
    y: int = 0
    direction: int = 1

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from engine.grid import TileState
        from entities.components import Fleet

        fleet = world.get_component(self.entity_id, Fleet)
        if fleet is None:
            return ActionResult.failure("Entity has no fleet")
        grid = fleet.grid
        ship = grid.get_ship_at(self.x, self.y)
        if ship is None:
            return ActionResult.failure("No ship at that tile.")
        if ship.is_sunk(grid):
            return ActionResult.failure(f"{ship.name} is already sunk.")
        if any(grid.own[sy][sx] == TileState.HIT for sx, sy in ship.segments):
            return ActionResult.failure(f"{ship.name} is damaged — cannot move.")

        dx = self.direction * (1 if ship.horizontal else 0) * 2
        dy = self.direction * (0 if ship.horizontal else 1) * 2
        old_segments = list(ship.segments)
        new_segments = [(sx + dx, sy + dy) for sx, sy in old_segments]
        for sx, sy in new_segments:
            if not grid.in_bounds(sx, sy):
                return ActionResult.failure("Not enough room to move.")
        old_set = set(old_segments)
        for sx, sy in new_segments:
            if (sx, sy) in old_set:
                continue
            if grid.own[sy][sx] == TileState.SHIP:
                return ActionResult.failure("Blocked by another ship.")

        for sx, sy in old_segments:
            grid.own[sy][sx] = TileState.WATER
        ship.x += dx
        ship.y += dy
        for sx, sy in ship.segments:
            grid.own[sy][sx] = TileState.SHIP
        _apply_movement_clears_misses(world, bus, self.entity_id)
        return ActionResult.success(
            f"{ship.name} moved.",
            ship_name=ship.name,
        )


@register_action
@dataclass
class RevealShipAction(Action):
    """Reveal one full enemy ship near (x, y) to this entity.

    Used by Oracle's Eye (`reveal_ship` effect). Picks the ship with the
    most segments inside a 5x5 around the click (ties broken by smallest
    distance to the click), then emits a ``ShipRevealed`` event carrying
    that ship's full segment list. The shooter's renderer hangs onto the
    segments as a translucent pink overlay on the tracking grid — the
    player still has to fire the shots, but they know exactly where.

    Skipped tiles (already HIT/MISS on the tracking grid) are excluded
    from the overlay since they no longer need a hint.
    """
    target_id: int = 0
    x: int = 0
    y: int = 0

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from engine.events import ShipRevealed
        from engine.grid import TileState
        from entities.components import Fleet

        target_fleet = world.get_component(self.target_id, Fleet)
        if target_fleet is None:
            return ActionResult.failure("Target has no fleet")
        viewer_fleet = world.get_component(self.entity_id, Fleet)

        grid = target_fleet.grid

        candidates: list[tuple[int, int, object]] = []
        for ship in grid.ships:
            if ship.is_sunk(grid):
                continue
            in_area = sum(
                1 for sx, sy in ship.segments
                if abs(sx - self.x) <= 2 and abs(sy - self.y) <= 2
            )
            if in_area == 0:
                continue
            min_dist = min(
                abs(sx - self.x) + abs(sy - self.y)
                for sx, sy in ship.segments
            )
            candidates.append((in_area, -min_dist, ship))

        if not candidates:
            return ActionResult.success(
                "Oracle: nothing in those waters.",
                ship_name="",
            )

        candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
        ship = candidates[0][2]

        if viewer_fleet is not None:
            segments = [
                [sx, sy] for sx, sy in ship.segments
                if viewer_fleet.grid.tracking[sy][sx] == TileState.UNKNOWN
            ]
        else:
            segments = [[sx, sy] for sx, sy in ship.segments]

        bus.emit(ShipRevealed(
            viewer_id=self.entity_id,
            target_id=self.target_id,
            ship_name=ship.name,
            segments=segments,
        ))
        return ActionResult.success(
            f"Oracle reveals the {ship.name}!",
            ship_name=ship.name,
        )


@register_action
@dataclass
class ShootAction(Action):
    """Fire a shot at the opponent's grid."""
    target_id: int = 0  # the entity being shot at
    x: int = 0
    y: int = 0

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from engine.events import ShotFired, BattleOver, ChestRevealed
        from entities.components import Fleet

        target_fleet = world.get_component(self.target_id, Fleet)
        if target_fleet is None:
            return ActionResult.failure("Target has no fleet")

        shooter_fleet = world.get_component(self.entity_id, Fleet)
        if shooter_fleet is None:
            return ActionResult.failure("Shooter has no fleet")

        target_grid = target_fleet.grid
        shooter_grid = shooter_fleet.grid

        # Validate: haven't shot here before. DAMAGED is allowed — the
        # first shot scratched a shield; the shooter can come back and
        # finish the tile off on a later turn.
        from engine.grid import TileState
        if shooter_grid.tracking[self.y][self.x] not in (
            TileState.UNKNOWN, TileState.DAMAGED,
        ):
            return ActionResult.failure("Already shot here")

        # Fire the shot
        result, sunk_ship, chest_found = target_grid.receive_shot(self.x, self.y)

        if result == TileState.UNKNOWN:
            return ActionResult.failure("Invalid shot")

        # Shield absorbed — paint DAMAGED on the shooter's tracking and
        # end their turn (extra_turn=False). The next shot at this tile
        # finds shield depleted and resolves normally.
        if result == TileState.SHIELDED:
            shooter_grid.tracking[self.y][self.x] = TileState.DAMAGED
            bus.emit(ShotFired(
                shooter_id=self.entity_id,
                target_id=self.target_id,
                x=self.x, y=self.y,
                hit=False,
                sunk_ship="",
                length=0,
                damaged=True,
            ))
            return ActionResult.success(
                "Shielded!",
                hit=False,
                sunk="",
                extra_turn=False,
                chest_found=False,
                shielded=True,
                damaged=True,
            )

        # Update shooter's tracking grid
        shooter_grid.tracking[self.y][self.x] = result

        is_hit = result == TileState.HIT
        sunk_name = sunk_ship.name if sunk_ship else ""
        sunk_length = sunk_ship.length if sunk_ship else 0

        bus.emit(ShotFired(
            shooter_id=self.entity_id,
            target_id=self.target_id,
            x=self.x, y=self.y,
            hit=is_hit,
            sunk_ship=sunk_name,
            length=sunk_length,
        ))

        # Chest found
        if chest_found:
            bus.emit(ChestRevealed(
                shooter_id=self.entity_id,
                x=self.x, y=self.y,
            ))

        # Check for victory
        if target_grid.all_ships_sunk():
            bus.emit(BattleOver(
                winner_id=self.entity_id,
                loser_id=self.target_id,
            ))

        # `shielded=False` is set explicitly (not omitted) so callers
        # can do `result.data["shielded"]` without a defensive `.get(...)`.
        # Important for MP / server-auth: the wire layer serializes
        # data exactly, and downstream consumers shouldn't have to know
        # which fields might or might not be present.
        return ActionResult.success(
            "Hit!" if is_hit else "Miss!",
            hit=is_hit,
            sunk=sunk_name,
            length=sunk_length,
            extra_turn=is_hit,  # hit grants another turn
            chest_found=chest_found,
            shielded=False,
        )


# ---------------------------------------------------------------------------
# Weapon use — combines the central shoot + area/chain dispatch in one action
# ---------------------------------------------------------------------------

@register_action
@dataclass
class UseWeaponAction(Action):
    """Fire `weapon_id` at (x, y). The action wraps a ShootAction (central
    tile + events) plus the area/chain effect dispatch from
    `engine/abilities.py`. Result data echoes ShootAction's fields and adds
    `messages: list[str]` for the area-effect commentary.

    `weapon_id` is the inventory item's `item_id`. ``None`` (or
    ``"standard_shot"``) means a plain ShootAction with no extra effect.
    """
    target_id: int = 0
    x: int = 0
    y: int = 0
    weapon_id: str = ""

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from engine.abilities import dispatch
        from engine.events import BattleOver
        from engine.items import get_item_by_id
        from entities.components import Fleet

        # Step 1 — the central shot.
        shoot = ShootAction(
            entity_id=self.entity_id, target_id=self.target_id,
            x=self.x, y=self.y,
        )
        shot = shoot.execute(world, bus)
        if not shot.succeeded:
            return shot

        msgs: list[str] = []
        weapon = None
        if self.weapon_id and self.weapon_id != "standard_shot":
            weapon = get_item_by_id(self.weapon_id)

        # Step 2 — extra effect, only on a real (not shielded) shot.
        was_shielded = bool(shot.data.get("shielded", False))
        if weapon is not None and not was_shielded:
            target_fleet = world.get_component(self.target_id, Fleet)
            shooter_fleet = world.get_component(self.entity_id, Fleet)
            msgs = dispatch(
                weapon.effect,
                bool(shot.data.get("hit", False)),
                target_fleet.grid, shooter_fleet.grid,
                self.x, self.y,
                bus, self.entity_id, self.target_id,
                weapon=weapon,
            )
            # Re-check victory after area weapons.
            if target_fleet.grid.all_ships_sunk():
                bus.emit(BattleOver(
                    winner_id=self.entity_id,
                    loser_id=self.target_id,
                ))

        data = dict(shot.data)
        data["messages"] = msgs
        return ActionResult.success(shot.message, **data)


# ---------------------------------------------------------------------------
# Shop / economy actions
# ---------------------------------------------------------------------------
#
# Per-entity inventory/currency (component on the entity) takes precedence
# over the legacy single-player resource keys. Solo still uses resources;
# multiplayer attaches Inventory/Currency components to each player so two
# fleets coexist in one World without colliding.

def _inventory_for(world: "World", entity_id: int):
    """Resolve this entity's Inventory — component first, resource fallback."""
    from engine.items import Inventory
    inv = world.get_component(entity_id, Inventory)
    if inv is not None:
        return inv
    return world.get_resource("player_inventory")


def _currency_for(world: "World", entity_id: int):
    """Resolve this entity's Currency — component first, resource fallback."""
    from engine.items import Currency
    cur = world.get_component(entity_id, Currency)
    if cur is not None:
        return cur
    return world.get_resource("player_currency")


@register_action
@dataclass
class BuyAction(Action):
    """Spend gold to add `shop_items[shop_index]` into the player's inventory."""
    shop_index: int = 0

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from engine.items import get_shop_price

        shop = world.get_resource("shop_items") or []
        inventory = _inventory_for(world, self.entity_id)
        currency = _currency_for(world, self.entity_id)
        if shop is None or inventory is None or currency is None:
            return ActionResult.failure("Shop state missing")
        if not (0 <= self.shop_index < len(shop)):
            return ActionResult.failure("Invalid shop slot")
        item = shop[self.shop_index]
        price = get_shop_price(item)
        if currency.gold < price:
            return ActionResult.failure("Not enough gold!")
        if not inventory.has_empty_slot():
            return ActionResult.failure("Inventory full!")
        currency.gold -= price
        inventory.add_item(item)
        shop.pop(self.shop_index)
        return ActionResult.success(
            f"Bought {item.name} for {price}g",
            item_id=item.item_id, price=price,
        )


@register_action
@dataclass
class SellAction(Action):
    """Sell the inventory item in `slot_index` for half its shop price."""
    slot_index: int = 0

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from engine.items import get_shop_price

        inventory = _inventory_for(world, self.entity_id)
        currency = _currency_for(world, self.entity_id)
        if inventory is None or currency is None:
            return ActionResult.failure("Player state missing")
        if not (0 <= self.slot_index < len(inventory.slots)):
            return ActionResult.failure("Invalid inventory slot")
        item = inventory.slots[self.slot_index]
        if item is None:
            return ActionResult.failure("Empty slot")
        sale_price = max(1, get_shop_price(item) // 2)
        currency.gold += sale_price
        inventory.remove_at(self.slot_index)
        return ActionResult.success(
            f"Sold {item.name} for {sale_price}g",
            item_id=item.item_id, sale_price=sale_price,
        )


@register_action
@dataclass
class RerollShopAction(Action):
    """Spend one liar's-die to roll a new shop inventory."""
    count: int = 4  # how many slots to roll

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from engine.items import get_shop_items

        currency = _currency_for(world, self.entity_id)
        if currency is None:
            return ActionResult.failure("Player state missing")
        if currency.liars_dice <= 0:
            return ActionResult.failure("No liar's dice to spend")
        currency.liars_dice -= 1
        new_shop = get_shop_items(int(self.count))
        world.set_resource("shop_items", new_shop)
        return ActionResult.success(
            "Shop refreshed! (-1 die)",
            shop_size=len(new_shop),
        )


# ---------------------------------------------------------------------------
# Turn / setup actions
# ---------------------------------------------------------------------------

@register_action
@dataclass
class EndTurnAction(Action):
    """Pass control to the next player. Today this is a hint flag the
    main loop reads via `result.data["passed"]`; the loop is still
    responsible for advancing turn state. Once 5.2 lands and the loop
    becomes ``Engine.tick(actions) -> events``, this Action will own the
    turn flip directly via a TurnAdvanced event.
    """

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        return ActionResult.success("Turn passed.", passed=True)


@register_action
@dataclass
class SignalReadyAction(Action):
    """Client → server: 'I've finished phase X (e.g. shopping)'.

    Server-side coordination action. The Server tracks per-player ready
    sets in a session resource (``"ready_set:{phase}"``) and, when all
    connected players have signalled, emits a ``PhaseChanged`` event +
    clears the set. Used today for the SHOP → next-round transition;
    extends to the REWARDS phase once that lands.

    Doesn't mutate any game state — purely a coordination signal.
    """
    phase: str = ""

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        # The per-player tracking + PhaseChanged emission lives in
        # engine/server.py — this action only validates that a phase
        # was named. Server reads result.data to know which phase to
        # tally for; emitting the event is the server's responsibility.
        if not self.phase:
            return ActionResult.failure("SignalReadyAction needs a phase")
        return ActionResult.success(
            f"Ready for {self.phase}.",
            phase=self.phase,
            entity_id=self.entity_id,
        )


@register_action
@dataclass
class PlaceChestAction(Action):
    """Spawn hidden chests on this entity's grid (uses the chest config in
    data/chests.json for `max_per_board`)."""
    count: int = 0  # 0 → use default from chests.json

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from entities.components import Fleet

        fleet = world.get_component(self.entity_id, Fleet)
        if fleet is None:
            return ActionResult.failure("Entity has no fleet")
        spawned = fleet.grid.spawn_chests(self.count or None)
        return ActionResult.success(
            f"Spawned {len(spawned)} chest(s).",
            count=len(spawned),
        )


# ---------------------------------------------------------------------------
# Open-ocean lobby — sailing actions
# ---------------------------------------------------------------------------

@register_action
@dataclass
class TurnShipAction(Action):
<<<<<<< HEAD
    """Rotate the actor's heading continuously while A/D are held.

    ``direction`` is +1 (right/CW) or -1 (left/CCW). ``dt`` is the
    time-step in seconds — the lobby sends one of these each physics
    tick for every frame a turn key is held, passing the actual tick
    dt so the angular delta is frame-rate independent.

    A small speed drag proportional to dt is also applied (see
    ``engine/sea.py:TURN_DRAG_PER_S``).
    """
    direction: int = 1   # +1 = right/CW, -1 = left/CCW
    dt: float = 0.033    # seconds (default ≈ 30 Hz tick)
=======
    """Snap the actor's heading by one 45° quantum (left = -1, right = +1)
    and apply the 80%-speed-loss turn penalty.

    Used in the open-ocean lobby. The penalty is the design hook that
    makes "going straight" rewarding — accelerate slowly, but high max
    speed pays off if you commit to a heading.
    """
    direction: int = 1  # +1 = right/CW, -1 = left/CCW
>>>>>>> e9eab24 (nuts lobby)

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from engine.sea import apply_turn
        from entities.components import Heading, ShipPhysics

        if self.direction not in (-1, 1):
            return ActionResult.failure("Turn direction must be ±1")
        heading = world.get_component(self.entity_id, Heading)
        phys = world.get_component(self.entity_id, ShipPhysics)
        if heading is None or phys is None:
            return ActionResult.failure("Entity isn't a sailing ship")
<<<<<<< HEAD
        apply_turn(heading, phys, self.direction, self.dt)
        return ActionResult.success(
            "Turned.", angle=heading.angle, speed=phys.speed,
=======
        apply_turn(heading, phys, self.direction)
        return ActionResult.success(
            "Turned.",
            angle=heading.angle, speed=phys.speed,
>>>>>>> e9eab24 (nuts lobby)
        )


@register_action
@dataclass
<<<<<<< HEAD
class FireCannonAction(Action):
    """Fire the ship's cannon. Rejected while reloading (2.5 s).

    Range = BOAT_LENGTH_UNITS * 3.5 + forward_speed * 0.35 world units —
    going faster gives a bit more range. The landing point is stored in
    the world's ``"cannonballs"`` resource list so ``sea.step_world``
    can tick the flight and emit ``CannonballLanded``.
    """

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        import math
        from engine.events import CannonballFired
        from entities.components import CannonReady, Heading, SeaPosition, ShipPhysics

        cannon = world.get_component(self.entity_id, CannonReady)
        if cannon is None:
            return ActionResult.failure("No cannon on this ship")
        if cannon.reload_remaining > 0:
            return ActionResult.failure(
                f"Reloading — {cannon.reload_remaining:.1f}s remaining",
            )

        pos = world.get_component(self.entity_id, SeaPosition)
        heading = world.get_component(self.entity_id, Heading)
        phys = world.get_component(self.entity_id, ShipPhysics)
        if pos is None or heading is None:
            return ActionResult.failure("Ship has no position or heading")

        fwd_speed = phys.speed if phys else 0.0
        # One "boat length" ≈ 2.1 world units (bow 1.4 + stern 0.7).
        boat_length = 2.1
        range_ = boat_length * 3.5 + max(0.0, fwd_speed) * 0.35
        flight_time = 1.8  # seconds — tune for desired arc feel

        end_x = pos.x + math.cos(heading.angle) * range_
        end_y = pos.y + math.sin(heading.angle) * range_

        # Register ball in flight so step_world can advance it.
        balls = list(world.get_resource("cannonballs") or [])
        balls.append({
            "shooter_id": self.entity_id,
            "start_x": pos.x, "start_y": pos.y,
            "end_x": end_x, "end_y": end_y,
            "elapsed": 0.0, "flight_time": flight_time,
        })
        world.set_resource("cannonballs", balls)

        cannon.reload_remaining = cannon.RELOAD_SECS

        bus.emit(CannonballFired(
            shooter_id=self.entity_id,
            start_x=pos.x, start_y=pos.y,
            end_x=end_x, end_y=end_y,
            flight_time=flight_time,
            reload_remaining=cannon.RELOAD_SECS,
        ))
        return ActionResult.success("Fired!")


@register_action
@dataclass
=======
>>>>>>> e9eab24 (nuts lobby)
class SetThrottleAction(Action):
    """Set the actor's target speed (signed: + forward, - reverse, 0 drift).

    Clients send this on key press/release — the server clamps to the
    ship's max_forward / max_reverse during the physics tick.
    """
    target: float = 0.0

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from entities.components import ShipPhysics

        phys = world.get_component(self.entity_id, ShipPhysics)
        if phys is None:
            return ActionResult.failure("Entity isn't a sailing ship")
        # Clamp to the ship's own caps so the wire can't request silly
        # values. The physics tick re-clamps too — this is just neat.
        if self.target > phys.max_forward:
            phys.target = phys.max_forward
        elif self.target < phys.max_reverse:
            phys.target = phys.max_reverse
        else:
            phys.target = float(self.target)
        return ActionResult.success(
            "Throttle set.", target=phys.target,
        )
