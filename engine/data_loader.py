"""Centralised JSON content loader.

Every data/*.json file in the game flows through this module so that:
  - a single call populates all content at startup
  - content is cached (loaded once, read many times)
  - paths and validation live in one place
  - a future multiplayer host can compute a single content hash for
    handshake (clients must match before a match starts)

Usage:
    data = load_all()
    data["chests"]["loot_tables"]["common_chest"]
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


DATA_DIR = Path(__file__).parent.parent / "data"

# Files expected under data/. Missing files are skipped (not all content
# is required at the same time).
_FILES = {
    "ships": "ships.json",
    "items": "items.json",
    "npcs": "npcs.json",
    "chests": "chests.json",
    "shop": "shop.json",
    "rewards": "rewards.json",
}

_cache: dict[str, dict] = {}
_content_hash: str | None = None


def _load_file(name: str) -> dict | None:
    path = DATA_DIR / _FILES[name]
    if not path.exists():
        return None
    with open(path) as f:
        return json.load(f)


def load_all(force: bool = False) -> dict[str, dict]:
    """Load every known data/*.json, cache it, and return {key: parsed}.

    Missing files become empty dicts so callers can do safe .get() lookups.
    """
    global _content_hash
    if _cache and not force:
        return _cache
    _cache.clear()
    for key in _FILES:
        parsed = _load_file(key)
        _cache[key] = parsed if parsed is not None else {}

    h = hashlib.sha256()
    for key in sorted(_cache):
        h.update(key.encode())
        h.update(json.dumps(_cache[key], sort_keys=True).encode())
    _content_hash = h.hexdigest()[:16]
    return _cache


def get(name: str) -> dict:
    """Fetch one parsed JSON by key (loads if needed)."""
    if not _cache:
        load_all()
    return _cache.get(name, {})


def content_hash() -> str:
    """Short hash of all loaded content — for multiplayer handshake."""
    if _content_hash is None:
        load_all()
    return _content_hash or ""


# ---------------------------------------------------------------------------
# NPC profile helpers
# ---------------------------------------------------------------------------

def npc_profiles() -> list[dict]:
    """All NPC definitions from npcs.json."""
    return list(get("npcs").get("npcs", []))


def npc_by_id(npc_id: str) -> dict | None:
    for npc in npc_profiles():
        if npc.get("id") == npc_id:
            return npc
    return None


def random_npc_profile(difficulty: str | None = None) -> dict | None:
    """Pick a random NPC, optionally filtered by difficulty."""
    import random as _r
    pool = npc_profiles()
    if difficulty:
        pool = [n for n in pool if n.get("difficulty") == difficulty] or pool
    if not pool:
        return None
    return _r.choice(pool)


def difficulty_modifiers(difficulty: str) -> dict:
    """NPC difficulty tuning block, e.g. {"accuracy_bonus": 0.1, ...}."""
    return get("npcs").get("difficulty_modifiers", {}).get(difficulty, {})
