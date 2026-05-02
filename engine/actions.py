"""Action/command pattern — the single path for all game mutations.

Every change to game state starts as an Action:
  - Player presses arrow key → MoveAction
  - AI decides to attack → MeleeAction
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
# Movement
# ---------------------------------------------------------------------------

@register_action
@dataclass
class MoveAction(Action):
    """Attempt to move an entity by (dx, dy) on the grid."""
    dx: int = 0
    dy: int = 0

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        from engine.events import EntityMoved
        from entities.components import Position

        pos = world.get_component(self.entity_id, Position)
        if pos is None:
            return ActionResult.failure("Entity has no position")

        new_x = pos.x + self.dx
        new_y = pos.y + self.dy

        game_map = world.get_resource("game_map")
        if game_map is None:
            return ActionResult.failure("No map loaded")

        if not game_map.is_walkable(new_x, new_y):
            return ActionResult.failure("Blocked")

        # Check for entity collision — future: trigger bump-attack here
        blocker = game_map.get_blocking_entity_at(new_x, new_y, world)
        if blocker is not None:
            return ActionResult.failure("Path blocked by entity", blocker_id=blocker)

        old_x, old_y = pos.x, pos.y
        pos.x = new_x
        pos.y = new_y

        bus.emit(EntityMoved(
            entity_id=self.entity_id,
            old_x=old_x, old_y=old_y,
            new_x=new_x, new_y=new_y,
        ))
        return ActionResult.success()


@register_action
@dataclass
class WaitAction(Action):
    """Do nothing — skip a turn."""

    def execute(self, world: World, bus: EventBus) -> ActionResult:
        return ActionResult.success("Waited")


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
        from entities.components import Fleet

        fleet = world.get_component(self.entity_id, Fleet)
        if fleet is None:
            return ActionResult.failure("Entity has no fleet")

        grid = fleet.grid
        templates = world.get_resource("ship_templates")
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

        # Check if all ships placed
        if len(grid.ships) == len(templates):
            fleet.ships_placed = True

        return ActionResult.success(f"Placed {template.name}")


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

        # Validate: haven't shot here before
        from engine.grid import TileState
        if shooter_grid.tracking[self.y][self.x] != TileState.UNKNOWN:
            return ActionResult.failure("Already shot here")

        # Fire the shot
        result, sunk_ship, chest_found = target_grid.receive_shot(self.x, self.y)

        if result == TileState.UNKNOWN:
            return ActionResult.failure("Invalid shot")

        # Shield absorbed — attacker sees a "miss" but tracking stays
        # UNKNOWN so they can re-shoot this tile later.
        if result == TileState.SHIELDED:
            bus.emit(ShotFired(
                shooter_id=self.entity_id,
                target_id=self.target_id,
                x=self.x, y=self.y,
                hit=False,
                sunk_ship="",
            ))
            return ActionResult.success(
                "Miss!",
                hit=False,
                sunk="",
                extra_turn=False,
                chest_found=False,
                shielded=True,
            )

        # Update shooter's tracking grid
        shooter_grid.tracking[self.y][self.x] = result

        is_hit = result == TileState.HIT
        sunk_name = sunk_ship.name if sunk_ship else ""

        bus.emit(ShotFired(
            shooter_id=self.entity_id,
            target_id=self.target_id,
            x=self.x, y=self.y,
            hit=is_hit,
            sunk_ship=sunk_name,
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

        return ActionResult.success(
            "Hit!" if is_hit else "Miss!",
            hit=is_hit,
            sunk=sunk_name,
            extra_turn=is_hit,  # hit grants another turn
            chest_found=chest_found,
        )
