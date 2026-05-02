"""Component definitions — pure data, no behavior.

Components are small, focused data containers attached to entities.
New mechanics = new components, not new class hierarchies.

Future components (not implemented yet, just showing extensibility):
    - Fighter(hp, max_hp, attack, defense)
    - Inventory(capacity, items)
    - AI(behavior_type, state)
    - StatusEffects(effects)
    - Equipment(slots)
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Position:
    """Grid position on the map."""
    x: int = 0
    y: int = 0


@dataclass
class Renderable:
    """How to draw this entity.

    glyph: fallback character for ASCII mode or debug
    color: (r, g, b) tuple
    sprite_key: key into the asset manager for sprite-based rendering
    render_order: lower draws first (terrain < items < actors < effects)
    """
    glyph: str = "?"
    color: tuple[int, int, int] = (255, 255, 255)
    sprite_key: str = ""
    render_order: int = 0


class RenderOrder:
    """Constants for draw ordering."""
    CORPSE = 0
    ITEM = 1
    ACTOR = 2
    EFFECT = 3


@dataclass
class Player:
    """Tag component — marks an entity as player-controlled."""
    pass


@dataclass
class BlocksMovement:
    """Tag component — this entity blocks tile movement."""
    pass


@dataclass
class Name:
    """Display name for an entity."""
    name: str = "unnamed"


# ---------------------------------------------------------------------------
# Battleships components
# ---------------------------------------------------------------------------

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
