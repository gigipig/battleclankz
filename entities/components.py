"""Component definitions — pure data, no behavior.

Components are small, focused data containers attached to entities.
New mechanics = new components, not new class hierarchies.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Player:
    """Tag component — marks an entity as player-controlled."""
    pass


@dataclass
class Name:
    """Display name for an entity."""
    name: str = "unnamed"


@dataclass
class Fleet:
    """Tracks a player's fleet state — their grid and placement status."""
    grid: object = None  # BattleGrid instance (avoid circular import)
    ships_placed: bool = False


@dataclass
class IsNPC:
    """Tag component — marks an entity as CPU-controlled."""
    difficulty: str = "medium"  # easy, medium, hard
    npc_id: str = "default"     # key into data/npcs.json
    personality: str = "balanced"
    traits: list = field(default_factory=list)
    dialogue: dict = field(default_factory=dict)
    portrait_key: str = ""
