# Clankship — architecture & progression review

## 1. The shape of the codebase right now

You have three layered systems that don't all pull their weight:

- **ECS / Action / Event bus** (`engine/ecs.py`, `actions.py`, `events.py`) — designed for a server-authoritative, network-replayable game. Solid foundations.
- **Direct main-loop game logic** (`main.py`) — what actually runs the game. Bypasses most of the ECS/Action machinery. Powerups/weapons are functions called by the loop, not Actions.
- **Multiplayer side-channel** (`mp_battle.py`, `network/peer.py`, `network/protocol.py`) — a parallel, simplified universe. Doesn't use World, doesn't use Actions, has its own message kinds (`KIND_SHOOT`, `KIND_SHOT_RESULT`) that bypass `encode_action`/`decode_action`.

The ambition (Action-pattern → JSON envelopes → host-validated → broadcast events) is exactly right for what you want next. It just isn't wired up yet — `_ACTION_REGISTRY` only contains `MoveAction`, `WaitAction`, `PlaceShipAction`, `ShootAction`. Powerup/weapon mutations live as free functions in `main.py` (`apply_napalm_spread`, `apply_shield_to_ship`, `apply_move_ship`, ...).

## 2. Bugs and game-correctness issues

### Economy / events (most impactful)

1. **Sniper / area weapons don't award gold for ships they sink.** `ShootAction.execute` emits one `ShotFired` event for the centre tile based on `receive_shot`'s return. For a sniper, that initial shot is HIT-but-not-yet-sunk (only one segment hit so far); `apply_sniper_effect` then walks the rest of the ship's segments and flips them to HIT directly, with no event. The on_shot listener in `main.py:631` only awards gold when `event.sunk_ship` is set — so sniper kills give no gold and don't bump the clean-sink streak. Same problem for `apply_blast_3x3`, `blast_5x5`, `clear_row`, `clear_col`, `carpet_bomb`, `scatter`: the loose tiles call `_fire_at_tile` directly, not the action layer, so no `ShotFired` events are emitted. The renderer prints "X SUNK!" but the player gets nothing.
   - Fix: have `_fire_at_tile` emit a `ShotFired` event (it already has the data), or have the area helpers re-issue `ShootAction`s, or make on_shot reconcile gold from area-weapon results explicitly.

2. **Area weapons silently consume chests.** `_fire_at_tile` calls `target_grid.receive_shot`, which converts a CHEST tile into a MISS and returns `chest_found=True`, but `_fire_at_tile` discards the chest flag. So a torpedo salvo or carpet bomb that crosses a chest tile destroys it without rolling loot. Any chest under an area weapon is just gone.
   - Fix: bubble `chest_found` out of `_fire_at_tile` and emit `ChestRevealed` in `apply_area_effect`.

3. **Shielded shot deadlocks LAN multiplayer.** In `mp_battle._run_battle`, the defender's branch for `result == TileState.SHIELDED` (lines 232–235) sends `shot_result(result="shielded")` and never sets `my_turn = True`. The attacker's matching branch (line 282–284) sets `my_turn = False`. Result: both peers stuck with `my_turn=False`, no one shoots, game freezes. Currently latent because MP doesn't grant items, but the moment shields land in MP this fires.
   - Fix: defender sets `my_turn = True` after sending the shielded reply (mirroring the miss branch).

4. **Shielded hits don't consume the weapon, hits do.** In `main.py:943`, the area-weapon application is gated on `not was_shielded`, then weapon `use()` is called inside that block. So if your turbo-missile hits a shielded ship, the missile isn't consumed — free shot. Probably not intended.

### Multiplayer-only issues

5. **Enemy ship counter never decreases in MP.** `mp_battle.py:336` passes `sum(1 for _ in templates)` as the opponent's `enemy_ships_remaining`, recomputed every frame. The HUD shows the constant initial count even after the player sinks every enemy ship.
   - Fix: track local `my_sinks` (already counted) and pass `len(templates) - my_sinks`, or extend `shot_result` with a `ships_left` field.

6. **MP has no chests, no items, no powerups, no NPC dialogue.** Architectural: the MP path forks at `mp_battle.run_multiplayer` and reimplements placement/battle from scratch instead of using the same loop with a peer-as-input adapter. Every feature that lands in solo (gold, sniper, scatter, sonar, repair, move ship, shop, rewards) silently breaks in MP. This is the biggest source of future bug surface.

7. **Invalid duplicate shot is silently swallowed.** Defender code on `SHOOT` for an already-shot tile (`result == UNKNOWN`) replies "miss" and passes the turn. A buggy or malicious peer can effectively skip the defender's turn by shooting their own previous tiles — and there's no validation. Minor, but worth fixing when MP becomes more than two friends on a couch.

8. **Handshake content_hash is computed but never compared.** `mp_battle.py:457` builds `content_hash` and sends it; the receiver checks `version` only (line 487). Mismatched data files won't be caught.

### Solo-loop quality issues

9. **State stack semantics are unused.** `StateStack` advertises push/pop/replace, but `main.py` only ever calls `replace`. The "overlay inventory on top of battle" use case isn't realised. Either lean in (use `push` for INVENTORY/PAUSED so they overlay) or simplify to `current_state: State`.

10. **Dead roguelike scaffolding.** `engine/input_handler.py` (vi/numpad MOVE_KEYS), `engine/renderer.py`, `engine/game_map.py` (tcod dungeon), `entities/components.py:Position/Renderable/RenderOrder/BlocksMovement`, `MoveAction`/`WaitAction` are all from the original roguelike pivot and unused. They confuse the architecture story (architecture.md still references them). Either delete or move to a `legacy/` folder.

11. **Reset-on-defeat path is fragile.** `main.py:1083–1115` rebuilds World, bus, renderer, and re-registers listeners. The re-registered closures still reference Python locals from the original main scope; `nonlocal` saves you, but it's the kind of thing that breaks the day someone forgets to add `nonlocal` to a new variable. A `reset_run(world, bus, ...) -> RunContext` helper that returns a single context object would be safer than 30 lines of reassignment.

12. **Listener lifetime.** `bus.on(...)` in main.py never `bus.off`s. After a defeat-reset, the OLD bus dies with its listeners attached; no leak in practice, but combined with #11 it makes the lifecycle hard to follow. Either use `group=` and `off_group` cleanly, or move listener registration into a setup helper that's called on each reset.

13. **Gold awarded for area-weapon clean-sink streak is also broken.** Even setting aside #1, the streak is only updated in the on_shot listener; area weapons that sink ships without firing a `ShotFired` event don't move the streak counter at all.

14. **NPC weapon use logic is only invoked if the NPC has weapons in its starter inventory** — the reset-on-shop reseeds it, but the NPC never picks up chests (chests only spawn on the NPC grid in `start_battle`, line 126). The "Could also spawn on player grid if desired" comment is the actual gap: the player never has chests on their own grid for the NPC to find.

15. **Magic numbers in renderer.** The inventory legend reads "(1-8 select…)" hardcoded at battle_renderer.py:1243; should reference `INVENTORY_SIZE`.

## 3. Simplifications I'd make before going further

**Promote every gameplay mutation to an Action.** Right now `ShootAction` is the only "real" Action. Make `ShieldAction`, `RepairAction`, `MoveShipAction`, `UseWeaponAction(weapon_id, x, y)`, `BuyAction`, `SellAction`, `RerollShopAction`, `EndTurnAction`, `PlaceChestAction`. Every Action has `to_dict`/`from_dict` (already implemented). The benefit: solo loop, AI, and network all funnel through `world.apply(action)`. No more "the function that mutates the grid". Dead ends like the area-weapon gold/chest bugs disappear because every tile change goes through the same path.

**Merge solo and multiplayer loops.** The ideal shape:

```
loop:
    action = source.next_action()        # input adapter: keyboard, AI, network
    result = world.apply(action)         # validates, mutates, emits events
    sink.send_events(bus.recent())       # output adapter: render, audio, network
```

`source` is `KeyboardInputSource`, `AIInputSource`, `NetworkInputSource`. `sink` is renderer + audio + (optionally) network broadcaster. mp_battle.py and the solo loop become two assemblies of the same parts. Today they're 600 lines of duplicated state machine.

**Replace StateStack with a phase enum unless you actually need overlays.** If/when you add a real inventory overlay, push/pop pays off; until then `phase: Phase` is clearer.

**Centralise the streak/gold awarding** in one listener that consumes a richer event (e.g. `TileResolved` with shooter, target, x, y, hit, sunk_ship, chest_loot). Today the on_shot closure is the de facto god-listener; making it explicit lets area weapons emit one TileResolved per affected tile and get gold/chest behaviour for free.

**Don't recompute `inventory.get_weapons()` etc. inline in the loop.** Tiny but the NPC-weapon chance check (`main.py:994`) plus the per-shot find-and-remove-by-`is` pattern in inventory consumption (line 967) is brittle. A single `inventory.consume(item)` method would replace the four near-duplicate `for i, s in enumerate(...): if s is selected_weapon: inventory.remove_at(i); break` blocks.

## 4. N-party server with sea-lobby — feasibility

**Yes — your design supports it, with two real changes.**

The good news:
- ECS + EventBus + serializable Actions are the exact primitives an authoritative server needs.
- Battles are turn-based, low-bandwidth, naturally session-isolated.
- Data is JSON-driven with a content hash already plumbed for handshake verification.

What you need to add:

### 4.1 A real authoritative server process

Today `host_listen` accepts one client and merges host/client into the host's pygame loop. For N-party, split it:

- **`server.py`**: headless process. Owns one `World`, one `EventBus`, runs a tick loop (e.g. 10 Hz for the lobby, on-action for battles). Accepts many TCP connections, each gets a `client_id`. Receives `Action`s, validates against authority, applies, emits events, broadcasts to relevant clients only.
- **`client.py`**: thin pygame frontend. Takes input, sends `Action`s, receives event stream, renders. No World mutation locally except as a prediction layer (optional, can skip for v1 — turn-based forgiveness makes this fine).

`network/protocol.py` already has the envelope. Drop the special-cased `KIND_SHOOT`/`KIND_SHOT_RESULT` and use `encode_action`/`decode_action` for everything client→server, with `encode("event", event_dict)` server→client.

### 4.2 Lobby as an additional World layer

Add components:

```python
@dataclass
class SeaPosition:        # continuous or coarse-grid
    x: float
    y: float
    heading: float        # radians

@dataclass
class ShipLobbyState:     # the player's "macro" ship on the sea
    speed: float
    in_battle: bool = False
    battle_session_id: int | None = None
```

Add Actions:

- `SteerAction(heading_delta)` and/or `SetCourseAction(target_x, target_y)` — bandwidth-friendly.
- `EnterPortAction` — interactions with map features (shop towns, etc.).

Server tick advances `SeaPosition` of each ship by `speed * dt` along `heading`. Encounter detection: any pair within `R` of each other and not `in_battle` triggers an `EncounterStarted(a, b, session_id)` event. Server creates a battle session: a sub-state holding the two players' Fleet + Inventory + Currency, runs them through the existing PLACEMENT → PLAYING phases. Loot transfer at end. Players returned to the sea on victory; loser… your call (respawn at a port? lose the run?).

Network-wise the lobby is the only continuous-broadcast piece. Each client gets a periodic `LobbyDelta` with positions of ships in their visual range only (cheap fog-of-war on the sea). Battle messages stay turn-driven, only sent to the two participants.

### 4.3 Concrete sequencing to get there

Order of work that minimises wasted code:

1. Wire `_fire_at_tile` and area weapons through Actions (kills bugs #1, #2, #13 as a side effect).
2. Extract the loop body into `Engine.tick(actions_in) -> events_out` — same for solo and MP.
3. Introduce `InputSource` / `OutputSink` adapters; rewrite mp_battle as adapters, not a parallel loop.
4. Stand up a headless server that drives that engine over TCP. Port the existing 1v1 onto it (server is just hosting one battle session). At this point MP gains chests/items/shop "for free."
5. Add `SeaPosition` / `LobbyState` / steering Actions / encounter detection. Battle sessions become children of the lobby world.
6. Persistence: server-side player files keyed by name/account, so inventory and gold survive across logins.

The gap between today and step 4 is mechanical refactoring; steps 5–6 are the real new work. Total: probably 3–5k LoC of new code, ~500 LoC of deletions.

## 5. Top-3 quick wins

1. Emit `ShotFired` per tile from `_fire_at_tile` so area weapons award gold + reveal chests properly. Single-file change, fixes 4 bugs at once.
2. Set `my_turn = True` in mp_battle's shielded-shot defender branch — one line, prevents future MP deadlock.
3. Pass remaining-ship count in `shot_result` (or compute locally from `my_sinks`) so the MP HUD doesn't lie.

## 6. Status — what landed and what's deferred

This pass took every change that's localized to bug-fixing and skipped the architectural refactors, because the latter touch the same files where new gameplay (plan.md) is being added and would force a costly rebase later.

### Completed in this pass

- **#1 / #13** — `_fire_at_tile` now emits `ShotFired`; `apply_sniper_effect` walks remaining segments through it; area-weapon helpers thread `(bus, shooter_id, target_id)` through `apply_area_effect`. Sniper kills, scatter, blast 3×3 / 5×5, broadside, torpedo salvo, carpet bomb, and napalm spread now award gold and update the clean-sink streak. Verified by smoke test.
- **#2** — `_fire_at_tile` returns `chest_found` and emits `ChestRevealed`. Area weapons no longer silently consume chests.
- **#3** — defender shielded branch in `mp_battle._run_battle` sets `my_turn = True` (mirroring miss). Also surfaced a renderer message so the defender sees the absorption.
- **#4** — shielded hits now consume the weapon. Effect application is still gated on `not was_shielded`, but consumption runs unconditionally for both player and NPC paths.
- **#5** — `shot_result` now carries a `ships_left` field; the MP HUD tracks `enemy_ships_left` from peer responses instead of `len(templates)`. Legacy peers (no field) just don't update — non-fatal.
- **#7** — defender now rejects `SHOOT` for tiles already resolved on its own grid. Reply uses a new `result: "invalid"` so the attacker keeps its turn rather than silently losing it. Note: `tracking[y][x] != UNKNOWN` is the attacker-side guard; defender now also enforces `own[y][x] not in (HIT, MISS)`.
- **#8** — handshake compares `content_hash` and aborts with a "DATA MISMATCH" screen if the peer's data files differ. Optional on the wire so older peers without the field still connect.
- **#14** — `start_battle` spawns chests on the player's grid too, AND the on_chest listener now rolls real loot for the NPC: items get added to `npc_inventory` when there's room (gold/dice rolls fall through to a flavor message since the NPC has no currency).
- **#15** — inventory legend uses `INVENTORY_SIZE`; the matching `K_8` cap in `handle_battle_input` was also generalized so changing `INVENTORY_SIZE` actually reflows the slot keybinds.
- **#10 dead roguelike scaffolding** — deleted `engine/input_handler.py`, `engine/renderer.py`, `engine/game_map.py`, `MoveAction`, `WaitAction`, the `Position` / `Renderable` / `RenderOrder` / `BlocksMovement` components, and five never-emitted events (`EntityMoved`, `EntitySpawned`, `EntityRemoved`, `TurnAdvanced`, `MapGenerated`). `architecture.md` rewritten to match the current battleships codebase.
- **§3 `inventory.consume(item)` helper** — added to `engine/items.py` and replaces the four duplicated `for i, s in enumerate(...): if s is item: inventory.remove_at(i); break` blocks in `main.py` (player shield/repair/move-ship/weapon and the NPC weapon path). The discard path still removes by index regardless of remaining charges (intentional).

### Deferred (high conflict with plan.md feature work)

- **#6 — MP feature parity (chests / items / shop / NPC dialogue).** Architectural: requires merging the solo and MP loops behind a shared `Engine.tick(actions) -> events` plus `InputSource` / `OutputSink` adapters. Drops mp_battle's parallel state machine entirely.
- **§3 simplifications (remaining)**:
  - **Promote every gameplay mutation to an Action.** `ShieldAction`, `RepairAction`, `MoveShipAction`, `UseWeaponAction`, `BuyAction`, `SellAction`, `RerollShopAction`, `EndTurnAction`, `PlaceChestAction`. This is the single biggest payoff but rewrites every weapon/powerup call site in `main.py`. Should land before more powerups/weapons are added — otherwise each new feature has to be reworked twice.
  - **Replace StateStack with a phase enum** unless overlay UI lands.
  - **Centralise gold/streak awarding** behind a richer `TileResolved` event so `_fire_at_tile`'s per-tile `ShotFired` can be tightened up (right now `stats["shots"]` over-counts for area weapons — acceptable but ugly).
- **#9 — StateStack `push`/`pop`.** Tied to whether plan.md's "inventory overlay during battle" actually lands. Decide before refactoring.
- **#11 — fragile reset-on-defeat path.** Should become `reset_run(...)` when listener registration moves into a setup helper. Pairs with #12.
- **#12 — listener lifetime / `bus.off_group`.** Same scope as #11.
- **§4 — N-party server + sea lobby.** New work; depends on the §3 refactor landing first.

### Sequencing recommendation

1. Land plan.md gameplay features (powerups, perks, NPC personalities, shop variations) on the current call sites — they now share the `_fire_at_tile` event path, so gold/chest behaviour is consistent.
2. When feature work pauses, do the Action-promotion pass (§3) in one sweep. Update every new weapon/powerup added in step 1 to go through `world.apply(action)`.
3. With Actions in place, do the loop merge (`Engine.tick` + adapters), then the headless server (§4.1) — MP gains chests/items/shop "for free" at this point.
4. Lobby + persistence (§4.2, §4.3) is genuinely new work, sequenced last.
