"""Entity Component System (lite).

Entities are just integer IDs.
Components are plain dataclasses — pure data, no behavior.
Systems are functions that query components and act on them.

This avoids the "class explosion" problem of inheritance-based designs
(Player extends Actor extends Entity, MagicSword extends Sword extends
Weapon extends Item extends Entity...) and makes it trivial to compose
new entity types from existing parts:

    # A mimic: looks like an item, fights like a monster
    world.add_component(mimic, Appearance(glyph="!", color="gold"))
    world.add_component(mimic, Fighter(hp=20, attack=8))
    world.add_component(mimic, AI(behavior="ambush"))

The World also stores "resources" — singleton data that isn't tied to any
entity (the game map, turn counter, camera position, etc.).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Type, TypeVar, Iterator

T = TypeVar("T")


class World:
    """Container for all entities, components, and global resources."""

    def __init__(self) -> None:
        self._next_id: int = 1
        # entity_id -> {component_type: component_instance}
        self._entities: dict[int, dict[Type, Any]] = {}
        # component_type -> set of entity_ids that have it
        self._component_index: dict[Type, set[int]] = {}
        # named global resources (game_map, turn_counter, etc.)
        self._resources: dict[str, Any] = {}

    # -------------------------------------------------------------------
    # Entity lifecycle
    # -------------------------------------------------------------------

    def create_entity(self) -> int:
        """Create a new entity and return its ID."""
        eid = self._next_id
        self._next_id += 1
        self._entities[eid] = {}
        return eid

    def destroy_entity(self, entity_id: int) -> None:
        """Remove an entity and all its components."""
        components = self._entities.pop(entity_id, {})
        for comp_type in components:
            self._component_index.get(comp_type, set()).discard(entity_id)

    def entity_exists(self, entity_id: int) -> bool:
        return entity_id in self._entities

    # -------------------------------------------------------------------
    # Components
    # -------------------------------------------------------------------

    def add_component(self, entity_id: int, component: Any) -> None:
        """Attach a component to an entity. Replaces if type already exists."""
        comp_type = type(component)
        self._entities[entity_id][comp_type] = component
        if comp_type not in self._component_index:
            self._component_index[comp_type] = set()
        self._component_index[comp_type].add(entity_id)

    def remove_component(self, entity_id: int, comp_type: Type) -> None:
        """Remove a component type from an entity."""
        self._entities.get(entity_id, {}).pop(comp_type, None)
        self._component_index.get(comp_type, set()).discard(entity_id)

    def get_component(self, entity_id: int, comp_type: Type[T]) -> T | None:
        """Get a specific component from an entity, or None."""
        return self._entities.get(entity_id, {}).get(comp_type)

    def has_component(self, entity_id: int, comp_type: Type) -> bool:
        return comp_type in self._entities.get(entity_id, {})

    # -------------------------------------------------------------------
    # Queries — the heart of ECS
    # -------------------------------------------------------------------

    def query(self, *comp_types: Type) -> Iterator[tuple[int, ...]]:
        """Yield (entity_id, comp1, comp2, ...) for all entities that
        have ALL of the requested component types.

        Usage:
            for eid, pos, fighter in world.query(Position, Fighter):
                # process entities that can fight and have a position
        """
        if not comp_types:
            return

        # Start with the smallest index set for efficiency
        sets = []
        for ct in comp_types:
            s = self._component_index.get(ct)
            if not s:
                return  # no entities have this component
            sets.append(s)

        candidates = min(sets, key=len)
        for eid in candidates:
            components = self._entities.get(eid)
            if components is None:
                continue
            result = [eid]
            missing = False
            for ct in comp_types:
                comp = components.get(ct)
                if comp is None:
                    missing = True
                    break
                result.append(comp)
            if not missing:
                yield tuple(result)

    def query_single(self, *comp_types: Type) -> tuple | None:
        """Like query() but returns only the first match, or None."""
        for result in self.query(*comp_types):
            return result
        return None

    # -------------------------------------------------------------------
    # Resources — global singletons
    # -------------------------------------------------------------------

    def set_resource(self, name: str, resource: Any) -> None:
        self._resources[name] = resource

    def get_resource(self, name: str) -> Any | None:
        return self._resources.get(name)

    # -------------------------------------------------------------------
    # Introspection
    # -------------------------------------------------------------------

    def all_entities(self) -> list[int]:
        return list(self._entities.keys())

    def all_components(self, entity_id: int) -> dict[Type, Any]:
        return dict(self._entities.get(entity_id, {}))
