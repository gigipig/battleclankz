"""Shared bus subscribers — single source of truth for audio + log + VFX
reactions to gameplay events.

Solo and MP both run subscribers off the engine's bus. Before this module
existed, those subscribers were copy-pasted in `main.py` and `mp_battle.py`
(and would-be third copies in any future server-side AI driver). Recent
commits had to mirror identical splash + delayed-VFX edits into both copies
by hand — `1517957 mirror weapon-fire splash + delayed VFX into mp_battle`
makes the drift risk concrete.

Pattern: callers build a ``HandlerContext`` carrying everything the handlers
need (renderer, audio, world, local entity id, streak/stats dicts, optional
mode-specific callbacks) and register the factory outputs on whichever bus
they own. Each factory returns a closure over the context.

Mode-specific behaviour stays at the call site, not in here:

  * **NPC dialogue** (`npc_say` in `main.py`) is solo-only. Pass a callback
    via ``ctx.on_taunt``; the shared handler RNG-gates calls into it.
  * **NPC chest loot** is solo-only. The shared `on_chest` handles the
    local player's loot roll; solo's `main.py` registers a separate
    listener for the NPC-shooter case.
  * **Opponent-actor `MissesCleared`** is mode-specific. Solo handles it
    in a separate listener (same module file). Current symmetric MP
    handles it in `replay_remote_event` (because the action ran on the
    peer, so the local fleet tracking has to be cleared by hand). After
    the server-auth migration, both modes converge on the shared handler
    here.

Callers also choose how to surface battle-over state — solo updates
nonlocal flags, MP updates a state dict — so we expose a callback hook
(``ctx.on_battle_over``) instead of mandating one shape.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Callable

from engine.events import (
    BattleOver, ChestRevealed, MissesCleared, ShipRevealed, ShotFired,
)
from engine.items import Currency, Inventory, roll_chest_loot

from entities.components import Name


# Layered impact-sound pools. Picked at random per resolved tile so
# consecutive shots don't sound identical. Per-weapon firing sounds
# live on Item.sound and are played at the firing site, not here.
HIT_SFX_POOL = ("hit", "hit_a", "hit_boom", "hit_deep", "hit_huge", "hit_tearing")
MISS_SFX_POOL = ("splash_a", "splash_b", "splash_c")

# Default ship-length → base-gold table. Solo can override this via
# `ctx.gold_per_sink`; both modes get the same scaling now that
# `ShotFired.length` carries the data through to receivers.
DEFAULT_GOLD_PER_SINK = {2: 10, 3: 20, 4: 30, 5: 50}


def _default_gold_for_length(length: int) -> int:
    return DEFAULT_GOLD_PER_SINK.get(length, 15)


@dataclass
class HandlerContext:
    """Everything the shared bus handlers need.

    ``local_id`` is the entity this client/loop represents (solo:
    `player_id`; MP: this peer's `local_id`). All ``shooter_id ==
    local_id`` checks key off it.

    ``streak`` and ``stats`` are mutable dicts the handlers update in
    place — same dicts solo and MP already use, just plumbed through
    the context.
    """

    renderer: Any
    audio: Any
    world: Any
    local_id: int
    streak: dict
    stats: dict

    # Optional callbacks. None = "this mode doesn't care about that hook."

    # Solo accumulates `reward_gold` for the game-over screen. MP doesn't
    # have a per-battle accumulator today; pass None.
    on_gold_earned: Callable[[int], None] | None = None

    # Solo's `npc_say` — RNG-gated taunt lines. MP has no NPC; pass None.
    on_taunt: Callable[[str], None] | None = None

    # Map ship length → base gold. Solo passes a closure over its
    # GOLD_PER_SINK table; MP passes the same default.
    gold_per_sink: Callable[[int], int] = field(default=_default_gold_for_length)

    # How the mode wants to surface battle-end. Solo writes nonlocal
    # flags; MP writes a state dict. The handler just calls this with
    # `won: bool` after firing victory/defeat audio + music.
    on_battle_over: Callable[[bool], None] | None = None


# ---------------------------------------------------------------------------
# Factories — build closures over ctx, return them for `bus.on(...)`.
# ---------------------------------------------------------------------------

def make_on_shot(ctx: HandlerContext) -> Callable[[ShotFired], None]:
    """Audio + VFX + streak + stats + gold reactions to a resolved shot.

    Mirrors solo's `on_shot` exactly:
      * Local shots: 500ms VFX delay + 520-560ms SFX delay, so the
        impact lands when the projectile arrives. Total launch budget is
        cannon charge (~220ms) + projectile travel (~320ms).
      * Opponent shots: 0ms VFX delay + 100-150ms SFX delay (no
        projectile to wait for, just an informational badge).
      * Stats incremented only when local is the shooter.
      * Streak: clean sink (`miss_since_sink == 0`) bumps mult by 0.2;
        non-clean sink resets to 1.0; miss resets to 1.0.
      * Gold awarded on local-player sinks: `gold_per_sink(length) * mult`.
      * NPC clean-sink flavor line when shooter is the opponent.
    """

    def on_shot(event: ShotFired) -> None:
        coord = f"{chr(65 + event.x)}{event.y + 1}"
        is_local_shot = event.shooter_id == ctx.local_id
        which = "top" if is_local_shot else "bottom"
        # Local shots run a charge phase (~220ms cannon rumble + smoke) and
        # then an accelerating projectile (~320ms travel) that needs to
        # *land* before the impact VFX fires. Opponent shots only show an
        # informational badge, so resolve immediately.
        vfx_delay = 500 if is_local_shot else 0
        sfx_lo, sfx_hi = (520, 560) if is_local_shot else (100, 150)

        # Show the opponent's incoming-fire indicator the moment we hear
        # about their shot. Renderer falls back to the standard icon when
        # ShotFired doesn't carry a weapon_id (today it doesn't — that's
        # a separate schema cut).
        if not is_local_shot and hasattr(ctx.renderer, "start_enemy_shot_indicator"):
            ctx.renderer.start_enemy_shot_indicator(None)

        sk = ctx.streak.setdefault(
            event.shooter_id, {"miss_since_sink": 0, "mult": 1.0},
        )

        if is_local_shot:
            ctx.stats.setdefault("shots", 0)
            ctx.stats["shots"] += 1
            if event.hit:
                ctx.stats.setdefault("hits", 0)
                ctx.stats["hits"] += 1
            if event.sunk_ship:
                ctx.stats.setdefault("sunk", 0)
                ctx.stats["sunk"] += 1

        shooter_name_comp = ctx.world.get_component(event.shooter_id, Name)
        shooter_name = shooter_name_comp.name if shooter_name_comp else "???"

        if event.hit:
            ctx.audio.play_delayed(
                random.choice(HIT_SFX_POOL),
                random.randint(sfx_lo, sfx_hi),
            )
            ctx.renderer.spawn_effect(
                "explosion", event.x, event.y, which, 500, delay_ms=vfx_delay,
            )
            if event.sunk_ship:
                ctx.audio.play("ship_sunk")
                ctx.renderer.spawn_effect(
                    "ship_sinking", event.x, event.y, which, 900,
                    delay_ms=vfx_delay,
                )

                clean = sk["miss_since_sink"] == 0
                sk["mult"] = sk["mult"] + 0.2 if clean else 1.0
                sk["miss_since_sink"] = 0

                if is_local_shot:
                    base = ctx.gold_per_sink(event.length)
                    mult = sk["mult"]
                    gold = int(round(base * mult))
                    cur = _currency_for(ctx.world, ctx.local_id)
                    if cur is not None:
                        cur.gold += gold
                    if ctx.on_gold_earned is not None:
                        ctx.on_gold_earned(gold)
                    ctx.audio.play("gold_collect")
                    if clean and mult > 1.0:
                        ctx.renderer.add_message(
                            f"Clean sink! +{gold} gold (x{mult:.1f})",
                            (255, 215, 0),
                        )
                    else:
                        ctx.renderer.add_message(
                            f"+{gold} gold!", (255, 215, 0),
                        )
                elif clean and sk["mult"] > 1.0:
                    ctx.renderer.add_message(
                        f"Enemy clean sink! (x{sk['mult']:.1f})",
                        (230, 110, 110),
                    )

                msg = (
                    f"You sink {event.sunk_ship} at {coord}!"
                    if is_local_shot
                    else f"{event.sunk_ship} SUNK at {coord}!"
                )
            else:
                msg = (
                    f"You hit at {coord}!"
                    if is_local_shot
                    else f"{shooter_name} hits at {coord}!"
                )

            color = (255, 80, 60) if is_local_shot else (230, 90, 90)
            ctx.renderer.add_message(msg, color)

            # NPC taunts — RNG-gated so they don't spam.
            if ctx.on_taunt is not None and random.random() < 0.35:
                if not is_local_shot:
                    ctx.on_taunt("sunk" if event.sunk_ship else "hit")
                else:
                    ctx.on_taunt("player_sunk" if event.sunk_ship else "player_hit")
        elif event.damaged:
            # Shielded: shield absorbed but tile is now DAMAGED. Plays
            # the shield-absorb SFX (no splash) and shows a distinct log
            # line so the player knows to come back and finish it off.
            ctx.audio.play_delayed("shield_absorb", random.randint(sfx_lo, sfx_hi))
            ctx.renderer.spawn_effect(
                "splash", event.x, event.y, which, 350, delay_ms=vfx_delay,
            )
            who = "You" if is_local_shot else shooter_name
            verb = "damage" if is_local_shot else "damages"
            ctx.renderer.add_message(
                f"{who} {verb} a shielded tile at {coord} — strike it again to destroy!",
                (96, 165, 250),
            )
            # Shield breaks the streak the same way a miss does — no
            # ship was sunk this shot.
            sk["miss_since_sink"] += 1
            sk["mult"] = 1.0
        else:
            ctx.audio.play_delayed(
                random.choice(MISS_SFX_POOL),
                random.randint(sfx_lo, sfx_hi),
            )
            ctx.renderer.spawn_effect(
                "splash", event.x, event.y, which, 350, delay_ms=vfx_delay,
            )
            who = "You" if is_local_shot else shooter_name
            ctx.renderer.add_message(
                f"{who} miss{'es' if not is_local_shot else ''} at {coord}.",
                (150, 150, 170),
            )
            sk["miss_since_sink"] += 1
            sk["mult"] = 1.0
            if ctx.on_taunt is not None and random.random() < 0.20:
                ctx.on_taunt("miss" if not is_local_shot else "player_miss")

    return on_shot


def make_on_chest(ctx: HandlerContext) -> Callable[[ChestRevealed], None]:
    """Local-player chest-reveal reactions. Solo's NPC-shooter loot
    rolling is a separate listener registered by `main.py` (the shared
    handler doesn't know anything about an opponent's inventory)."""

    def on_chest(event: ChestRevealed) -> None:
        ctx.audio.play("chest_reveal")
        which = "top" if event.shooter_id == ctx.local_id else "bottom"
        ctx.renderer.spawn_effect(
            "chest_open", event.x, event.y, which, 700,
        )
        if event.shooter_id != ctx.local_id:
            return  # solo's NPC-loot listener handles the other case

        inventory = _inventory_for(ctx.world, ctx.local_id)
        currency = _currency_for(ctx.world, ctx.local_id)
        if inventory is None or currency is None:
            return

        # Capture slot availability BEFORE rolling so the design rule
        # "you must already have space to pick up" is enforced — players
        # can't shoot a chest with a full inventory and have the item
        # silently swap into a slot you just vacated.
        had_slot = inventory.has_empty_slot()
        loot = roll_chest_loot()
        kind = loot.get("type", "empty")

        if kind == "gold":
            amt = int(loot["amount"])
            currency.gold += amt
            if ctx.on_gold_earned is not None:
                ctx.on_gold_earned(amt)
            ctx.audio.play("gold_collect")
            ctx.renderer.add_message(f"Chest! +{amt} gold", (255, 215, 0))
        elif kind == "dice":
            amt = int(loot["amount"])
            currency.liars_dice += amt
            ctx.audio.play("chest_open")
            ctx.renderer.add_message(
                f"Chest! +{amt} liar's dice", (255, 215, 0),
            )
        elif kind == "item":
            item = loot["item"]
            if had_slot and inventory.add_item(item):
                ctx.audio.play("chest_open")
                ctx.renderer.add_message(
                    f"Chest! Found: {item.name} ({item.rarity.value})",
                    item.color,
                )
            else:
                ctx.renderer.add_message(
                    f"Chest held {item.name} but no empty slot — lost!",
                    (200, 150, 50),
                )
        else:
            ctx.renderer.add_message("Chest was empty...", (150, 150, 170))

    return on_chest


def make_on_battle_over(ctx: HandlerContext) -> Callable[[BattleOver], None]:
    """Audio + music + win/loss callback. Mode-specific state mutation
    happens via ``ctx.on_battle_over(won)`` so solo's nonlocal flags and
    MP's state dict both work without forcing one shape on the other."""

    def on_battle_over(event: BattleOver) -> None:
        won = (event.winner_id == ctx.local_id)
        if won:
            ctx.audio.play("victory")
            ctx.audio.play_music("assets/music/victory.ogg", loops=0)
            if ctx.on_taunt is not None:
                ctx.on_taunt("defeat")  # NPC's "I'm defeated" line
        else:
            ctx.audio.play("defeat")
            ctx.audio.play_music("assets/music/defeat.ogg", loops=0)
            if ctx.on_taunt is not None:
                ctx.on_taunt("victory")  # NPC's "I won" line
        if ctx.on_battle_over is not None:
            ctx.on_battle_over(won)

    return on_battle_over


def make_on_ship_revealed(ctx: HandlerContext) -> Callable[[ShipRevealed], None]:
    """Oracle's-Eye reveal — draw the segments as a translucent overlay
    on the local player's tracking grid.

    Server filters this event to ``viewer_id`` only, so in MP it should
    only ever land on the caster's client. We still gate on ``local_id``
    defensively (and so solo's fire-and-forget local emission, which
    isn't filtered, also works correctly)."""

    def on_ship_revealed(event: ShipRevealed) -> None:
        if event.viewer_id != ctx.local_id:
            return
        if not hasattr(ctx.renderer, "mark_ship_revealed"):
            return
        ctx.renderer.mark_ship_revealed(event.segments)
        n = len(event.segments)
        ctx.renderer.add_message(
            f"Oracle reveals the {event.ship_name} ({n} segment{'s' if n != 1 else ''})!",
            (200, 180, 80),
        )

    return on_ship_revealed


def make_on_misses_cleared(ctx: HandlerContext) -> Callable[[MissesCleared], None]:
    """Local-actor case only — the actor cleared their own grid's
    MISSes. Renders the cyan fade on the OWN panel + plays whoosh +
    logs a line.

    Opponent-actor `MissesCleared` events are handled mode-specifically:
      * Solo: registered as a separate listener in `main.py`.
      * Current symmetric MP: handled in `replay_remote_event` so it can
        also clear the local tracking grid (the action ran on the peer).
      * Future server-auth MP: replay.py mutates the view world; this
        handler still fires for the local-actor case via the bus.
    """

    def on_misses_cleared(event: MissesCleared) -> None:
        if event.entity_id != ctx.local_id or not event.tiles:
            return
        n = len(event.tiles)
        ctx.renderer.start_miss_fade("own", list(event.tiles))
        ctx.audio.play("whoosh")
        ctx.renderer.add_message(
            f"Fleet repositioned — {n} miss mark{'s' if n != 1 else ''} cleared.",
            (90, 200, 230),
        )

    return on_misses_cleared


# ---------------------------------------------------------------------------
# Internal — entity/resource lookups (component first, resource fallback
# for solo's pre-component world).
# ---------------------------------------------------------------------------

def _inventory_for(world: Any, entity_id: int):
    inv = world.get_component(entity_id, Inventory)
    if inv is not None:
        return inv
    return world.get_resource("player_inventory")


def _currency_for(world: Any, entity_id: int):
    cur = world.get_component(entity_id, Currency)
    if cur is not None:
        return cur
    return world.get_resource("player_currency")
