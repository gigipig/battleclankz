# MP Migration to Server-Authoritative — Reference

Companion to `plan.md` §5. This is the working spec the migration steps are
checked against. The audit was done against `main.py` (the canonical
implementation); anything in MP that doesn't carry these forward is a
regression.

---

## Priority order for the migration

Each step is independently shippable. Don't combine — keep diffs small
enough that a regression points at one step.

1. **Schema additions** — no behavior change. Add `length` to `ShotFired`,
   add `PhaseChanged` event, make `result.data["shielded"]` always present.
   Unblocks per-ship-length gold + cross-mode music coordination later.
2. **Extract `engine/handlers.py`** — lift `on_shot` / `on_chest` /
   `on_battle_over` / `on_misses_cleared` into shared factories taking a
   `HandlerContext`. Solo + current MP both adopt them. Doing this BEFORE
   MP migration means the server-auth migration consumes the same
   factories — no rewrite.
3. **Migrate MP to Server/Client.** Host runs `Server` with two `Client`s
   (one `LocalConnection`, one `TCPConnection`). Wire format = the `KIND_*`
   constants in `engine/server.py`. Bumps PROTOCOL_VERSION to 3.
4. **Close UI gaps** in MP (post-migration): coord-buffer typing,
   END TURN / X / P / TAB buttons, right-click discard, shop-music
   transition. Pure input + audio — no architecture.
5. **Add REWARDS phase** in MP. Server tracks per-player phase; gate
   transitions on "all players advanced." Carry `victory.dice_base` from
   `data/rewards.json` instead of MP's current flat `+1`.

---

## Solo audit — the source of truth

### State machine
`PLACEMENT → PLAYING → GAME_OVER → REWARDS → SHOPPING → PLACEMENT`.
Defeat path: `GAME_OVER → setup() reset` (full fresh world).

### Audio cues — every site
| Trigger | Cue | Notes |
|---|---|---|
| Hit | `play_delayed(random.choice(HIT_SFX_POOL), 100-340ms)` | Player shots use 300-340ms (projectile travel); NPC/wire shots use 100-150ms |
| Miss | `play_delayed(random.choice(MISS_SFX_POOL), 100-340ms)` | Same delay rule |
| Sink | `play("ship_sunk")` | |
| Player sink | `play("gold_collect")` | On gold award |
| Chest reveal | `play("chest_reveal")` | |
| Chest gold loot | `play("gold_collect")` | |
| Chest dice/item loot | `play("chest_open")` | |
| Victory | `play("victory")` + `play_music("victory.ogg")` | |
| Defeat | `play("defeat")` + `play_music("defeat.ogg")` | |
| Misses cleared | `play("whoosh")` | |
| Weapon fire | `play(weapon.sound or "cannon")` | At fire site, before action |
| Shield absorb | `play("shield_absorb")` | On shielded result |
| Shield apply | `play("shield_absorb")` | On Shield/ShieldAll/PhaseShip success |
| Repair | `play("repair")` | |
| MoveShip | `play("item_pickup")` | |
| Reveal | `play("shop_reroll")` | (yes, that's the cue) |
| Reward pickup | `play("item_pickup")` | |
| Buy | `play("shop_buy")` | |
| Reroll shop | `play("shop_reroll")` | |
| Sell | `play("gold_collect")` | |
| Enter shop | `play_music("shop.ogg")` | **MP doesn't switch — gap** |
| Round start | `play_music("oriath_dock.mp3")` then `play_battle_music()` after placement | |
| Battle music rotation | `MUSIC_END_EVENT` → `advance_battle_music()` | |

### Visual effects (renderer)
- `start_player_shot(weapon, x, y)` — projectile animation, ~280-320 ms travel
- `start_enemy_shot_indicator(weapon)` — opponent's weapon badge by portrait
- `start_weapon_splash(weapon, "top")` — large weapon icon over target panel
- `spawn_effect("explosion", x, y, which, 500, delay_ms=vfx_delay)` on hit
- `spawn_effect("ship_sinking", x, y, which, 900, delay_ms=vfx_delay)` on sink
- `spawn_effect("splash", x, y, which, 350, delay_ms=vfx_delay)` on miss
- `spawn_effect("chest_open", x, y, which, 700)` on chest, **also 400ms on shield/repair tile**
- `start_miss_fade(kind, tiles)` on MissesCleared (kind = "own" or "tracking" by `event.entity_id`)

### Streak / gold mechanics
- Per-shooter `streak[id] = {miss_since_sink, mult}`
- `GOLD_PER_SINK = {2:10, 3:20, 4:30, 5:50}` by ship length, fallback 15
- Clean sink (`miss_since_sink == 0`) → `mult += 0.2`; non-clean sink → `mult = 1.0`; miss → `mult = 1.0`
- Player gold = `round(GOLD_PER_SINK[ship.length] * mult)`
- `reward_gold` accumulates across the battle (shown on game-over screen)

### NPC dialogue
- `npc_say(key)` pulls from `npc.dialogue[key]`
- Keys: `intro`, `hit`, `sunk`, `miss`, `player_hit`, `player_sunk`, `player_miss`, `victory`, `defeat`
- 35% chance on hit/sink; 20% chance on miss; always on intro/victory/defeat
- N/A in MP today — but the hook is reusable for chat between humans later

### Item-use mechanics
- **Weapon** at enemy grid: `UseWeaponAction(weapon_id)`. Fires `start_player_shot` BEFORE action. Plays `weapon.sound or "cannon"`. Consumes one charge if `is_consumable and effect != "single_shot"`. **Shielded shots still consume the charge.** `result.data["messages"]` carries area-effect log lines, color `(255,140,50)`.
- **Powerup** at own grid: `ShieldAction` / `ShieldAllAction` / `RepairAction` / `MoveShipAction`. On success: SFX + `chest_open` VFX (for shield/phase/repair) + consume.
- **Reveal** at enemy grid: `RevealShipAction`. Plays `shop_reroll`, consumes. Only powerup whose target is the enemy grid.
- **Guard**: clicking enemy grid with non-weapon, non-reveal powerup → warning + click NOT consumed (no turn lost).

### Inputs (full list — solo BATTLE state)
- **Keys**: `1-9` select inventory slot; `Q` clear; `X` discard selected; `P` btn_powerup; `R` btn_retreat; `TAB` btn_options; `A-J` + `0-9` build coord buffer; `Enter` commit (or end-turn if empty); `Backspace` delete; `ESC` clear-buffer-then-quit.
- **Mouse**: left-click button → `btn_*`; left-click powerup strip → select; left-click inventory slot → select; left-click own grid → powerup target; left-click enemy grid → shoot. Right-click inventory → discard slot; right-click in shop → sell.
- **Shop keys**: `1-5` buy, `D` reroll (costs liar's dice), `SPACE` next round, `ESC` quit.
- **Reward keys**: `1-3` or click to pick.

### Phase-transition logic
- Placement complete → `start_battle(world, bus, npc_id, player_id)` calls `PlaceChestAction` for **BOTH** entities. Then `play_battle_music()` + `npc_say("intro")`.
- BattleOver → `states.replace(GAME_OVER)`.
- GAME_OVER + win + restart → award `victory.dice_base` (default 2) liar's dice from `data/rewards.json`, plus `play("gold_collect")` + log line, then 3 reward choices via `get_weighted_random_item()`.
- REWARDS → SHOPPING: `play_music("shop.ogg")`, generate `get_shop_items(random.randint(3,4))`.
- SHOPPING + SPACE → next round: increment `turn`, fresh grids, **new NPC profile by difficulty ladder** `["easy","easy","medium","medium","hard"][min(round, 4)]`, **new NPC inventory** (1-3 random items), reset battle state, `play_music("oriath_dock.mp3")`.
- GAME_OVER + loss + restart → full `setup()` (fresh world, fresh inventory, fresh everything; bus listeners re-attached).

### Per-round reset
- `turn` resource increments
- BOTH grids replaced with `BattleGrid()`
- NPC re-placed; new profile; new weapons
- AIState recreated
- streak + stats reset
- **inventory + currency PERSIST**

### Edge cases
- `ESC` clears coord buffer first, only quits on second press.
- Shielded shot: `result.data["shielded"] = True`, special audio, charge still consumed.
- `single_shot` effect is exempt from consumption (legacy escape hatch — sniper item).
- `start_battle` calls `PlaceChestAction` for BOTH sides — chests on player's grid get found by NPC's shots.
- NPC chest reveal: only `item` outcome adds to `npc_inventory`; gold/dice → flavor message.
- NPC weapon AI: 30% per turn, picks from `effect != "single_shot"` only.
- Coord buffer: 'A' updates `buf[0]`; digits append (so `B10` works); only commits on Enter.
- `btn_end_turn` with non-empty buffer: first press is a hint; second forfeits.
- `npc_turn_timer = NPC_TURN_DELAY_MS (600)` after every player turn-ending action.

---

## Gap matrix — solo vs current MP

Tracking what's missing (regressions to fix in migration), partial (verify
post-migration), and present (carry forward).

| Mechanic | Solo | MP today | Migration action |
|---|---|---|---|
| Placement | ✅ | ✅ | carry |
| Chest placement at battle start | ✅ both fleets | ✅ | carry |
| Standard shot | ✅ | ✅ | carry |
| Weapon use (item_id) | ✅ | ✅ | carry |
| Powerup on own grid | ✅ | ✅ | carry |
| Reveal-ship powerup | ✅ | ✅ | carry |
| Per-shooter streak + clean-sink mult | ✅ | ✅ | carry (handlers move to shared module) |
| **Gold scaled by ship length** | ✅ via `GOLD_PER_SINK[length]` | ❌ flat 25 | **fix in step 1**: add `length` to ShotFired |
| Stats {shots, hits, sunk} | ✅ | ✅ | carry |
| `start_player_shot` projectile | ✅ | ✅ (1517957) | carry |
| `start_enemy_shot_indicator` | ✅ | ✅ | carry |
| `start_weapon_splash` | ✅ | ✅ | carry |
| Hit/miss SFX delay tuned to projectile | ✅ player 300-340ms, NPC 100-150ms | partial | verify post-migration |
| Shield-absorbed audio + charge consumption | ✅ | ⚠️ partial | verify; ensure `result.data["shielded"]` always populated |
| Single-shot consumption exemption | ✅ | ✅ | carry |
| Powerup misclick guard ("can't fire") | ✅ | ✅ | carry |
| Coord buffer typing (`B7` + Enter) | ✅ | ❌ | **add in step 4** |
| END TURN button | ✅ | ❌ | **add in step 4** |
| Right-click discard inventory slot | ✅ | ❌ | **add in step 4** |
| `Q` clear selection | ✅ | ✅ | carry |
| `X` discard selected | ✅ | ❌ | **add in step 4** |
| `P` btn_powerup auto-select | ✅ | ❌ | **add in step 4** |
| Reward 1-of-3 between battles | ✅ | ❌ | **add in step 5** |
| Liar's dice on victory | ✅ from rewards.json | ⚠️ flat +1 per shop entry | **fix in step 5** |
| Music: shop.ogg on entering shop | ✅ | ❌ | **add in step 5** (PhaseChanged event) |
| NPC dialogue lines | ✅ | N/A | hook reusable for chat |
| Defeat → full reset | ✅ | ❌ MP exits | **add in step 5** |

---

## Migration step checklists

### Step 1 — Schema additions (no behavior change) ✅
- [x] `engine/events.py`: `ShotFired` gains `length: int = 0` field
- [x] `engine/events.py`: new `PhaseChanged(phase: str, winner_id: int = 0)` event, registered for serialization
- [x] `engine/actions.py::ShootAction.execute`: populate `length=sunk_ship.length if sunk_ship else 0` on emit
- [x] `engine/actions.py::ShootAction.execute`: explicit `shielded=False` in non-shielded paths so `result.data["shielded"]` is always present
- [x] `engine/abilities.py::_fire_at_tile`: populate `length` on its ShotFired emissions
- [x] Smoke test: round-trip ShotFired + PhaseChanged through `event_to_dict` / `event_from_dict`
- [x] Solo + MP still play correctly (no behavior change expected)

### Step 2 — Extract `engine/handlers.py` ✅
- [x] New module with `HandlerContext` dataclass
- [x] Factory functions `make_on_shot(ctx)`, `make_on_chest(ctx)`, `make_on_battle_over(ctx)`, `make_on_misses_cleared(ctx)`
- [x] Solo's npc_say + reward_gold accumulator wired through `ctx.on_taunt` + `ctx.on_gold_earned` callbacks
- [x] `gold_per_sink` callback in ctx: solo passes `lambda length: GOLD_PER_SINK.get(length, 15)`; MP uses the default (`DEFAULT_GOLD_PER_SINK`, same scaling)
- [x] `main.py`: build a `HandlerContext`, register the four factories on `bus`, delete local `on_*` defs. Defeat-restart path also rebuilds ctx + re-registers.
- [x] `mp_battle.py`: same, but on the per-engine bus. Opponent-actor MissesCleared still handled in `replay_remote_event` (mode-specific, gone after step 3).
- [x] Solo + MP behaviorally identical — verified by all four smoke tests
- [x] **Bonus**: MP now uses per-ship-length gold (Carrier 5 → 60g w/ x1.2 mult; was flat 25g). Closes one of the gap-matrix items as a side-effect.

### Step 3 — Migrate MP to Server/Client ✅
- [x] `mp_battle.py`: host instantiates `Server`, builds local `Client` for itself, accepts TCP `Peer`, wraps in `TCPConnection`, attaches as second client
- [x] Joiner: instantiates `Client(TCPConnection(peer), local_id=2)`
- [x] Both clients wire `engine/handlers.py` factories to `client.view.bus`
- [x] Per-round reset via `_reset_round(server, client, ...)` helper (clears server + view grids; resets stats/streak in mp_battle.py)
- [x] Wire format: dropped `KIND_RESULT` in favor of `engine/server.py`'s `KIND_ACK` + `KIND_EVENT`. PROTOCOL_VERSION → 3.
- [x] Mirror-suppression code DELETED — server-auth has one source of truth, no mirror events to suppress
- [x] `_replay_remote_event` closure DELETED — `engine/replay.py` covers ShotFired + MissesCleared + ShipPlaced
- [x] **Schema additions for server-auth**: `TurnChanged` event (server emits after each shoot, clients update `state["my_turn"]`); `SignalReadyAction` (clients signal "shop done", server tallies and emits `PhaseChanged` when both ready); `PlaceShipAction.execute` now emits `AllShipsPlaced` when ALL fleets are placed (not just the actor's); `replay.py` now mutates view grid for `ShipPlaced`
- [x] **Server-side coordination**: `Server._handle_action` emits `TurnChanged` after `UseWeaponAction`/`ShootAction`; tracks per-phase ready-set in `_tally_ready` and emits `PhaseChanged` when all clients signal
- [x] LAN smoke test: `/tmp/mp_serverauth.py` — two threads, real TCP, full handshake → placement → battle → BattleOver, all 5 ships sunk, both clients agree on win/loss
- [x] Old symmetric-model tests (`/tmp/mp_smoke.py`, `/tmp/mp_gold_check.py`) are obsolete — they tested `_build_engine`/`_wire_subscribers` which don't exist in server-auth. Coverage moved to `/tmp/mp_serverauth.py`.

### Step 4 — Close UI gaps in MP
- [ ] Coord-buffer typing (port `_parse_coord` and the A-J/0-9/Enter/Backspace handling)
- [ ] END TURN button (clicks + Enter on empty buffer)
- [ ] X discard selected, P auto-select first powerup, TAB options stub
- [ ] Right-click inventory → discard slot
- [ ] Shop-music transition on entering shop (subscribe to `PhaseChanged` event)

### Step 5 — Add REWARDS phase to MP
- [ ] New `SignalAdvancedAction(entity_id, phase: str)` for "I've advanced past phase X"
- [ ] Server tracks per-player phase; emits `PhaseChanged(phase=...)` when all players have advanced
- [ ] After BattleOver: server emits `PhaseChanged(phase="rewards")`; clients render reward picker
- [ ] After all picks: server emits `PhaseChanged(phase="shop")`
- [ ] After all SPACE-ready in shop: `PhaseChanged(phase="placement")`
- [ ] Liar's dice award: read `victory.dice_base` from `rewards.json` (matches solo)
- [ ] Loss path: server emits `PhaseChanged(phase="match_over")` with winner_id; clients can re-handshake or close

### Step 6 — Solo migration ✅

**6a (b3abefa)** — `engine/ai_driver.py` + `Server.apply_as()`. Server-side bot for NPC entities. Subscribes to ShotFired / ChestRevealed on server bus to update AIState + roll chest loot. `Server.apply_as(entity_id, action)` is the connection-less variant of `_handle_action` (no ack), used by in-process actors.

**6b** — `main.py` refactored to run on Server + Client + AIDriver:
- [x] `setup()` now returns a `SoloSession` dataclass bundling server, client, ai_driver, renderer, states, ids
- [x] Player Inventory + Currency moved from world resources to components on the view world's player entity (matches MP)
- [x] Combat actions (`UseWeapon`, `Shield`, `ShieldAll`, `Move`, `Repair`, `Reveal`) route through `server.apply_as(player_id, action)` — same broadcast semantics as MP, no connection-queue latency
- [x] `EndTurnAction` applies on `client.view.engine` (purely a "pass" signal)
- [x] Shop actions (`Buy`, `Sell`, `RerollShop`) apply on `client.view.engine` — shopping is private state, server doesn't care
- [x] Inline AI block replaced with `ai_driver.take_turn()` + NPC_TURN_DELAY_MS pacing
- [x] `is_player_turn` now updated by `TurnChanged` event handler (server emits after each combat action)
- [x] `replay.py` updated to set `fleet.ships_placed = True` when the last ship is placed (mirrors PlaceShipAction's behavior)
- [x] Defeat-restart path: `setup(audio=audio, renderer=renderer)` rebuilds the entire SoloSession; pygame Surface preserved
- [x] Per-round reset: rebuilds both server-side and view-side fleets + NPC profile + NPC inventory + AI state
- [x] What's preserved: all audio cues + VFX timing (via shared engine/handlers.py); NPC dialogue (`npc_say`) via `ctx.on_taunt`; per-ship-length gold scaling via ShotFired.length; NPC chest loot rolling (via AIDriver._on_chest server-side listener); streak / clean-sink multiplier; all input handling unchanged; all renderer code unchanged
- [x] Verified via `/tmp/solo_serverauth.py`: setup builds session, placement routes through server, AI driver fires, TurnChanged events drive turn flow correctly. All other smoke tests still pass.

---

## Where we are now

| Phase | Status |
|---|---|
| 1. Schema additions | ✅ |
| 2. Shared `engine/handlers.py` | ✅ |
| 3. MP → Server/Client | ✅ |
| 4. MP UI gaps (coord-buffer, END TURN, X discard, P powerup, shop music) | deferred |
| 5. REWARDS phase in MP + dice from rewards.json + defeat reset | deferred |
| 6. Solo → Server/Client + AIDriver | ✅ |
| 7. Lobby + sea map | next |

Both solo and MP now run on the same Server + Client architecture. Lobby work (§7) can begin without ripping anything up.
