"""Item and inventory system.

Items are data objects loaded from JSON. Each player entity gets an
Inventory component with 8 slots. Items can be weapons, powerups,
or consumables.

Key rule from the design: a player cannot pick up a revealed chest
item unless they already had an empty slot BEFORE the chest was revealed.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


# ---------------------------------------------------------------------------
# Rarity
# ---------------------------------------------------------------------------

class Rarity(Enum):
    COMMON = "common"
    UNCOMMON = "uncommon"
    RARE = "rare"
    EPIC = "epic"
    LEGENDARY = "legendary"


RARITY_COLORS: dict[str, tuple[int, int, int]] = {}
RARITY_WEIGHTS: dict[str, int] = {}
SHOP_PRICES: dict[str, int] = {}


# ---------------------------------------------------------------------------
# Item
# ---------------------------------------------------------------------------

@dataclass
class Item:
    """A game item — weapon or powerup. Schema (data/items.json):

      id, name, type, effect, rarity, uses,
      image, image2, sound, droprate, shoprate, shopcost_avg,
      description, extra(...)
    """
    item_id: str
    name: str
    description: str
    rarity: Rarity
    uses: int  # -1 = infinite
    effect: str
    type: str = "weapon"  # "weapon" | "powerup"
    image: str = ""       # e.g. "weapon_napalm" → assets/items/weapon_napalm.png
    image2: str = ""
    sound: str = ""       # audio key registered in AudioManager
    droprate: int = 0     # weight in chest pool (0 = never drops in chests)
    shoprate: int = 0     # weight in shop pool (0 = never appears in shop)
    shopcost_avg: int = 0 # gold price; 0 = use rarity table fallback
    extra: dict = field(default_factory=dict)

    @property
    def color(self) -> tuple[int, int, int]:
        return RARITY_COLORS.get(self.rarity.value, (200, 200, 200))

    @property
    def is_weapon(self) -> bool:
        return self.type == "weapon"

    @property
    def is_consumable(self) -> bool:
        return self.uses > 0

    def use(self) -> bool:
        """Consume one use. Returns False if no uses left."""
        if self.uses == -1:
            return True  # infinite
        if self.uses <= 0:
            return False
        self.uses -= 1
        return True

    def copy(self) -> Item:
        """Create a fresh copy (for giving from templates)."""
        return Item(
            item_id=self.item_id,
            name=self.name,
            description=self.description,
            rarity=self.rarity,
            uses=self.uses,
            effect=self.effect,
            type=self.type,
            image=self.image,
            image2=self.image2,
            sound=self.sound,
            droprate=self.droprate,
            shoprate=self.shoprate,
            shopcost_avg=self.shopcost_avg,
            extra=dict(self.extra),
        )


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------

INVENTORY_SIZE = 8


@dataclass
class Inventory:
    """8-slot inventory for a player."""
    slots: list[Item | None] = field(default_factory=lambda: [None] * INVENTORY_SIZE)

    @property
    def empty_count(self) -> int:
        return sum(1 for s in self.slots if s is None)

    @property
    def is_full(self) -> bool:
        return self.empty_count == 0

    def has_empty_slot(self) -> bool:
        return any(s is None for s in self.slots)

    def add_item(self, item: Item) -> bool:
        """Add item to first empty slot. Returns False if full."""
        for i, slot in enumerate(self.slots):
            if slot is None:
                self.slots[i] = item
                return True
        return False

    def remove_at(self, index: int) -> Item | None:
        """Remove and return item at index."""
        if 0 <= index < INVENTORY_SIZE:
            item = self.slots[index]
            self.slots[index] = None
            return item
        return None

    def consume(self, item: Item) -> bool:
        """Drop one charge from `item`; remove from inventory if exhausted."""
        for i, slot in enumerate(self.slots):
            if slot is item:
                slot.use()
                if slot.uses == 0:
                    self.slots[i] = None
                return True
        return False

    def get_weapons(self) -> list[tuple[int, Item]]:
        """Return (slot_index, item) for all weapons in inventory."""
        return [(i, item) for i, item in enumerate(self.slots) if item is not None and item.is_weapon]


# ---------------------------------------------------------------------------
# Currency
# ---------------------------------------------------------------------------

@dataclass
class Currency:
    """Player's currency holdings."""
    gold: int = 0
    liars_dice: int = 0


# ---------------------------------------------------------------------------
# Item catalog — loaded from JSON
# ---------------------------------------------------------------------------

_ALL_ITEMS: list[Item] = []
_ALL_WEAPONS: list[Item] = []
_ALL_POWERUPS: list[Item] = []


_KNOWN_FIELDS = {
    "id", "name", "description", "rarity", "uses", "effect",
    "type", "image", "image2", "sound",
    "droprate", "shoprate", "shopcost_avg",
}


def _build_item(d: dict, default_type: str = "weapon") -> Item:
    """Create an Item from a JSON dict, packing unknown keys into extra.

    Accepts both the new unified schema and the legacy weapons/powerups
    layout (where `type` is implied by which list the entry came from).
    """
    extras_inline = d.get("extra")
    if isinstance(extras_inline, dict):
        extra = dict(extras_inline)
    else:
        extra = {k: v for k, v in d.items() if k not in _KNOWN_FIELDS and k != "extra"}
    return Item(
        item_id=d["id"],
        name=d["name"],
        description=d.get("description", ""),
        rarity=Rarity(d.get("rarity", "common")),
        uses=int(d.get("uses", 1)),
        effect=d["effect"],
        type=d.get("type", default_type),
        image=d.get("image", ""),
        image2=d.get("image2", ""),
        sound=d.get("sound", ""),
        droprate=int(d.get("droprate", 0)),
        shoprate=int(d.get("shoprate", 0)),
        shopcost_avg=int(d.get("shopcost_avg", 0)),
        extra=extra,
    )


def load_item_catalog(path: str | None = None) -> None:
    """Load items from JSON into the catalog. Call once at startup."""
    global _ALL_ITEMS, _ALL_WEAPONS, _ALL_POWERUPS

    if path is None:
        path = str(Path(__file__).parent.parent / "data" / "items.json")
    with open(path) as f:
        data = json.load(f)

    for k, v in data.get("rarity_colors", {}).items():
        RARITY_COLORS[k] = tuple(v)
    RARITY_WEIGHTS.update(data.get("rarity_weights", {}))
    SHOP_PRICES.update(data.get("shop_prices", {}))

    _ALL_ITEMS = []
    if "items" in data:
        for entry in data["items"]:
            _ALL_ITEMS.append(_build_item(entry))
    else:
        # Legacy: separate weapons / powerups arrays.
        for w in data.get("weapons", []):
            _ALL_ITEMS.append(_build_item(w, default_type="weapon"))
        for p in data.get("powerups", []):
            _ALL_ITEMS.append(_build_item(p, default_type="powerup"))

    _ALL_WEAPONS = [i for i in _ALL_ITEMS if i.is_weapon]
    _ALL_POWERUPS = [i for i in _ALL_ITEMS if not i.is_weapon]


def get_random_item(rarity_filter: str | None = None) -> Item:
    """Get a random item from the catalog (copy)."""
    pool = _ALL_ITEMS
    if rarity_filter:
        pool = [i for i in pool if i.rarity.value == rarity_filter]
    if not pool:
        pool = _ALL_ITEMS
    return random.choice(pool).copy()


def _shop_weight(item: Item) -> int:
    if item.shoprate > 0:
        return item.shoprate
    return RARITY_WEIGHTS.get(item.rarity.value, 10)


def _drop_weight(item: Item) -> int:
    if item.droprate > 0:
        return item.droprate
    return RARITY_WEIGHTS.get(item.rarity.value, 10)


def get_weighted_random_item() -> Item:
    """Get a random item weighted by shop rate (general fallback)."""
    pool = [i for i in _ALL_ITEMS if i.shoprate > 0 or i.droprate > 0]
    if not pool:
        pool = list(_ALL_ITEMS)
    weights = [max(1, _shop_weight(i)) for i in pool]
    return random.choices(pool, weights=weights, k=1)[0].copy()


def get_item_by_id(item_id: str) -> Item | None:
    """Look up an item template by ID."""
    for item in _ALL_ITEMS:
        if item.item_id == item_id:
            return item.copy()
    return None


def get_shop_items(count: int = 4) -> list[Item]:
    """Generate a random shop inventory weighted by per-item shoprate."""
    pool = [i for i in _ALL_ITEMS if i.shoprate > 0]
    if not pool:
        pool = [i for i in _ALL_ITEMS if i.item_id != "standard_shot"]
    weights = [max(1, _shop_weight(i)) for i in pool]
    items = []
    for _ in range(count):
        items.append(random.choices(pool, weights=weights, k=1)[0].copy())
    return items


def get_shop_price(item: Item) -> int:
    """Per-item shopcost_avg if set, otherwise rarity table."""
    if item.shopcost_avg > 0:
        return item.shopcost_avg
    return SHOP_PRICES.get(item.rarity.value, 25)


# ---------------------------------------------------------------------------
# Chest loot rolls (data-driven from chests.json)
# ---------------------------------------------------------------------------

_RARITY_ORDER = ["common", "uncommon", "rare", "epic", "legendary"]


def _weighted_pick(entries: list[dict], weight_key: str = "weight"):
    """Choose one entry from a list using its `weight` field."""
    total = sum(max(0, int(e.get(weight_key, 0))) for e in entries)
    if total <= 0:
        return entries[0] if entries else None
    roll = random.uniform(0, total)
    acc = 0.0
    for e in entries:
        acc += max(0, int(e.get(weight_key, 0)))
        if roll <= acc:
            return e
    return entries[-1]


def _item_within_rarity(rarity_max: str) -> Item | None:
    """Return a random item with rarity <= rarity_max, weighted by droprate."""
    if rarity_max not in _RARITY_ORDER:
        return get_weighted_random_item()
    max_idx = _RARITY_ORDER.index(rarity_max)
    allowed = {r for i, r in enumerate(_RARITY_ORDER) if i <= max_idx}
    pool = [i for i in _ALL_ITEMS if i.rarity.value in allowed and i.droprate > 0]
    if not pool:
        pool = [i for i in _ALL_ITEMS if i.rarity.value in allowed and i.item_id != "standard_shot"]
    if not pool:
        return None
    weights = [max(1, _drop_weight(i)) for i in pool]
    return random.choices(pool, weights=weights, k=1)[0].copy()


def roll_chest_loot() -> dict:
    """Roll one chest's loot from data/chests.json.

    Returns a dict with a ``type`` key:
      - {"type": "gold", "amount": int}
      - {"type": "dice", "amount": int}
      - {"type": "item", "item": Item}
      - {"type": "empty"}
    """
    from engine.data_loader import get

    cfg = get("chests").get("chests", {})
    tables = cfg.get("loot_tables", {})
    if not tables:
        item = get_weighted_random_item()
        return {"type": "item", "item": item} if item else {"type": "empty"}

    table_entries = [{"name": name, **tbl} for name, tbl in tables.items()]
    table = _weighted_pick(table_entries)
    if not table:
        return {"type": "empty"}

    drop = _weighted_pick(table.get("drops", []))
    if not drop:
        return {"type": "empty"}

    dtype = drop.get("type", "empty")
    if dtype == "gold":
        amt = random.randint(int(drop.get("amount_min", 1)), int(drop.get("amount_max", 1)))
        return {"type": "gold", "amount": amt}
    if dtype == "dice":
        amt = random.randint(int(drop.get("amount_min", 1)), int(drop.get("amount_max", 1)))
        return {"type": "dice", "amount": amt}
    if dtype == "item":
        item = _item_within_rarity(drop.get("rarity_max", "rare"))
        if item is None:
            return {"type": "empty"}
        return {"type": "item", "item": item}
    return {"type": "empty"}
