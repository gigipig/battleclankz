# Battleclankz — Redesign Plan

The headline goal is a **graphical redesign toward `design-template.png`** — a sleek, sci-fi command-deck UI built on the existing dual-grid layout. Underlying gameplay (`engine/grid.py`, `engine/actions.py`, `engine/ai.py`, `network/peer.py`) stays intact; this work concentrates in `engine/battle_renderer.py`, plus a new layout/theme module and surgical edits to `engine/game_state.py` and `engine/items.py`. Asset sourcing is intentionally the **last** step so we don't block on art.

---

## Phase A — Content/Balance Sprint *(highest priority — from `sources.txt`)*

These land BEFORE Phase 2/3 polish since they directly drive moment-to-moment fun. Strategic order: schema → content → drops/economy → audio → cleanup.

### A1. Item-schema refactor *(unlocks everything else)*

Move `data/items.json` to a **single unified dictionary spec** so adding/tuning items is a one-line edit, not a code change. Per `sources.txt`:

```json
{
  "id": "...", "name": "...", "type": "weapon|powerup",
  "effect": "...", "rarity": "...", "uses": N,
  "image": "assets/items/weapon_x.png",
  "image2": "assets/items/weapon_x_alt.png",
  "sound": "assets/sfx/x.ogg",
  "droprate": <weight in chest pool>,
  "shoprate": <weight in shop pool>,
  "shopcost_avg": <gold>,
  "extra": { ... effect-specific ... }
}
```

- Update `engine/items.py`: `Item` dataclass gains `image`, `image2`, `sound`, `droprate`, `shoprate`, `shopcost_avg`. Loader reads new fields, falls back to rarity defaults if missing.
- `get_shop_items()` → weights by per-item `shoprate` (or `RARITY_WEIGHTS` if missing).
- `roll_chest_loot()` item branch → weights by per-item `droprate` (or `RARITY_WEIGHTS`).
- `get_shop_price()` returns `shopcost_avg` when set, else rarity table.
- `data/shop.json` price overrides become redundant — delete the duplication.
- `engine/battle_renderer.py` reads `item.image` / `item.image2` instead of hard-coded sprite key map.
- `engine/audio.py` autoloads any item-declared `sound`.

### A2. New abilities (≥10), more unique, some overpowered

Add to `data/items.json`. Reuse existing icons where the meaning carries. Examples:

| ID | Type | Effect | Rarity | Uses | Notes |
|---|---|---|---|---|---|
| `plague_strike` | weapon | `napalm_chain` | rare | 2 | 70% spread, can chain up to 4 tiles — "infectious" per sources |
| `kraken_grasp` | weapon | `cross_strike` | epic | 1 | + pattern: target + 4 cardinal neighbors |
| `meteor_shower` | weapon | `random_barrage` | epic | 1 | 6 random tiles on enemy grid, weighted toward unknown |
| `soul_burn` | weapon | `napalm_chain` | epic | 1 | 100% spread, chains 6 tiles |
| `tidal_wave` | weapon | `clear_diag` | epic | 1 | Hits both diagonals through target |
| `void_implosion` | weapon | `blast_3x3_chain` | legendary | 1 | 3x3 + 50% chance each hit triggers a second 3x3 — OP, expensive, rare drop |
| `ghost_ship` | powerup | `phase_ship` | rare | 1 | One ship becomes immune to next 2 hits (different from shield: re-rolls position once) |
| `oracle_eye` | powerup | `reveal_ship` | rare | 1 | Reveals one full enemy ship's location |
| `chain_lightning` | weapon | `chain` | rare | 2 | Hit + jumps to 2 random unknowns |
| `nuke` | weapon | `blast_5x5` | legendary | 1 | OP — 1 use, expensive, rare drop |
| `siren_song` | powerup | `swap_ships` | epic | 1 | Swap positions of two of your own ships |
| `barnacle_armor` | powerup | `shield_all` | epic | 1 | +1 shield to every ship |

Implement effect dispatchers in `main.py::_apply_weapon` (and the matching apply_* helpers) for any new effect keys. Re-use `apply_area_effect` so events still flow correctly.

### A3. Buff weak items (war_wolf, tile-hopping spreaders)

- `war_wolf`: chance 45% → 75%; chain 1 → 3; can hit own-ship-adjacent unknowns.
- `napalm`: chance 45% → 65%; chain 1 → 3.
- `catapult_volley`: extra splashes 1-2 → 2-3.
- "Tile hopping ones" should chain further per `sources.txt` ("more infectious"). Implement a generic `apply_chain_spread(chance, max_chain)` and route napalm/war_wolf/plague_strike through it.

### A4. Remove the "single-shot weapon" item

Per `sources.txt`: drop the cannon/sniper-style **single-target one-shot kill** item. Concretely: remove `sniper` (Turbo Missile) from `data/items.json` weapons list, the shop pool, and the `_apply_weapon` dispatch. The default `standard_shot` (basic attack) **stays** — it's the baseline shot, not the dud being complained about.

### A5. Shop/chest rebalance

- Cheap items get **more uses, lower price** (e.g. shield_weak: 1 use → 3 uses, 10g → 8g).
- OP items get **1-2 uses, higher price, lower shop weight, lower chest weight** (e.g. legendary 1 use, 200g, shop weight 2, chest weight 2).
- Bump per-board chest count `data/chests.json::max_per_board` 3 → 5.
- Item-type drops in chests should be *more common across the board*. Bump item-drop weight in every loot table by ~30%.
- Liar's-dice drops in chests: bump `amount_min/amount_max` and dice-drop weight in every table.

### A6. End-of-battle dice award (before shop)

In `main.py` REWARDS state transition into SHOPPING: award `currency.liars_dice += 1` (win) or `+0` (loss already gives nothing) before generating shop. Show a message: "Lucky Dice +1". Mirror in `mp_battle.py` between rounds.

### A7. Audio — cannon SFX + random battle soundtrack rotation

- Move `assets/newsounds/cannon*.mp3` → `assets/sfx/`. Wire `cannon` SFX key in `engine/audio.py` and play on every shot fire (replacing or layering with the existing `shot_fire`).
- Move long mp3 tracks (`04. Cavern of Anger.mp3`, `12. Den.mp3`, `15. Arakaali.mp3`, `19. Solaris Temple.mp3`, `24. Belly of the Beast.mp3`, `35. Bridge Encampment.mp3`, `37. Oriath Dock.mp3`) → `assets/music/battle/`.
- `AudioManager.play_battle_music()`: picks a random track from `assets/music/battle/`. When a track ends (poll `pygame.mixer.music.get_busy()`), pick the next random one (no immediate repeat). Use `pygame.mixer.music.set_endevent(USEREVENT)` so the main loop can rotate.
- `assets/newsounds/shrine*.x-wav` and `acceleration.x-wav`: rename to `.wav`, route to chest reveal / item pickup.

### A8. Desired-assets.md

After above lands, list any sound or icon we still need (most should be covered by existing assets + newsounds rotation).

### Sequencing

A1 (schema) → A2 (new items use new schema) → A3-A5 (balance edits) → A6 (dice award, ~10 LoC) → A7 (audio wiring) → A8 (audit gap doc).

---

## Game rule — movement/repair clears miss markers

Every relocation- or repair-style effect a fleet uses on itself has the same
visibility cost: it erases **every** MISS marker on the actor's own grid,
and mirrors that erase on each opposing fleet's tracking grid. The opponent
loses the search information they earned at those tiles.

- Game-rule primitives live in `engine/grid.py`: `clear_misses()` (own grid)
  and `clear_tracking_at(tiles)` (mirror).
- Orchestrated by `_apply_movement_clears_misses(world, bus, entity_id)` in
  `engine/actions.py`. Currently called by `RepairAction` and `MoveShipAction`
  after a successful mutation. Future relocators (e.g. the planned
  `SwapShipsAction` for Siren Song) **must** call it too — keeping the rule
  uniform is the whole point.
- Emits one `MissesCleared(entity_id, tiles)` event per affected fleet.
- Renderer (`engine/battle_renderer.py`): `start_miss_fade(kind, tiles)`
  drives a 3-second linear-alpha cyan-ring overlay (peaks at 140/255 — kept
  subtle on purpose) on the panel where the misses sat (`"own"` =
  bottom panel, `"tracking"` = top panel).
- Audio: `audio.play("whoosh")` (assets/sfx/acceleration.wav) on each
  emission.
- Excluded by design: `shield`, `shield_all`, `phase_ship`, `reveal_ship`.
  Shields are defensive, not relocation; reveal is informational. If
  `phase_ship` later becomes "re-roll position" rather than "extra shield",
  it should opt into the rule via the same helper.

---

## Guiding constraints

- **Don't break the ECS / action / network layers.** All changes must remain compatible with the host-authoritative `Action` flow (`network/peer.py` + `network/protocol.py`). Rendering changes never alter authoritative state.
- **Resolution-independent UI.** The renderer must lay out from a `pygame.Rect` viewport, not hard-coded `win_w`/`win_h`. Grids stay square and pixel-aligned at any window size.
- **Placeholder-friendly.** Every new visual element must look acceptable as a flat-color rectangle so we can ship the redesign before final art lands.
- **Data-driven content unchanged.** `data/*.json` schemas stay the same; only display layers evolve.

---

## Phase 0 — Foundation: theme + layout system *(blocks everything else)*

Goal: introduce a single source of truth for colors, fonts, panel chrome, and screen layout so subsequent phases just consume it.

1. **`engine/theme.py` (new).** Centralize the design-template palette:
   - `BG_DEEP = (10, 14, 35)` — base deep navy
   - `PANEL_BG = (18, 26, 56)`, `PANEL_BORDER = (60, 80, 130)`
   - `ACCENT_PINK = (236, 72, 153)`, `ACCENT_CYAN = (34, 211, 238)`, `ACCENT_GOLD = (250, 204, 21)`
   - `HEALTH_RED = (239, 68, 68)`, `SHIELD_BLUE = (96, 165, 250)`
   - `GRID_LINE_DIM = (40, 60, 100)`, `GRID_LINE_BRIGHT = (90, 130, 200)`
   - Font registry (`title`, `header`, `body`, `mono_small`) — pick a free monospace/condensed sci-fi face (e.g. *Orbitron*, *Share Tech Mono*, or *JetBrains Mono*) and bundle in `assets/fonts/`. Fall back to system mono on failure.
   - Helpers: `draw_panel(surface, rect, title=None, accent=ACCENT_PINK)` — renders the bordered panel with header strip and small caps title used everywhere in the mockup.
2. **`engine/layout.py` (new).** Pure function `compute_layout(win_w, win_h) -> Layout` returning rects for: enemy grid, own grid, turn panel, npc panel, powerups panel, inventory panel, weapon-system panel, battle-log panel, command-console, health, shields, status, action buttons. Rules:
   - Two grids stack on the **left** column, each constrained to ~45% of viewport height (per `plan-first.md`), kept square; `cell_size = grid_px // 10`.
   - Right column = side panels stacked, width scales with leftover horizontal space (min 280px, max 420px).
   - Bottom action bar = fixed 96px tall.
   - Min window 1024×720; the layout function is also the resize handler.
3. **Make the window resizable.** In `engine/battle_renderer.py::init_display`, set `pygame.display.set_mode(..., pygame.RESIZABLE)`. In `main.py` event loop, on `pygame.VIDEORESIZE` call `renderer.on_resize(w, h)` which recomputes the layout and re-derives `cell_size`. Re-bake water tiles at the new cell size.
4. **Wire `BattleRenderer` to read from `Layout`.** Replace every direct use of `self.top_origin`, `self.bottom_origin`, `self.side_panel_x`, `self.win_w`, `self.win_h` with `self.layout.<rect>`. No visual change yet — this is the refactor that makes Phase 1+ tractable.

**Definition of done:** game runs identically, but resizing the window keeps both grids square, centered, and proportional, and all panels reflow.

---

## Phase 1 — Visual redesign of battle screen *(the core deliverable)*

This is the phase that makes the game **look like the mockup**. Each sub-step is shippable on its own.

### 1a. Panel chrome + section headers

Replace the current "draw text + flat fill" side panel with `theme.draw_panel(...)` for each region. Every panel gets:
- 1px outer border in `PANEL_BORDER`
- A 22px-tall header strip in `ACCENT_PINK` with small-caps title (e.g. `■ ENEMY WATERS`, `■ TURN 12`, `■ POWER-UPS`)
- `PANEL_BG` interior

Apply to: enemy grid, own grid, turn panel, npc panel, powerups, inventory, weapon system, battle log, and bottom-bar segments.

### 1b. Grid styling

- Replace the AoE-style procedural water with a darker, subtly-textured tile (deep navy with faint diagonal scanlines) so the magenta hit markers and cyan miss markers pop. Keep the 2-tone checker but reduce contrast.
- Column letters / row numbers rendered in the new mono font, dim cyan, **inside** the panel (above first row / left of first column), per the mockup.
- Hover/cursor cell: thick `ACCENT_PINK` border + soft inner glow. Selected target cell (after click confirmation): solid pink corner brackets.
- Hits: filled magenta circle with crosshair ring (matches mockup's `⊕` symbol). Misses: hollow cyan circle.

### 1c. Right column — info panels (top-to-bottom)

| Panel | Source data | Notes |
|---|---|---|
| **TURN N** | `game_state.turn_number` | Big mono number, accent pink, with "TURN" label above |
| **NPC PROFILE** | `_enemy_portrait`, `_enemy_name`, `_enemy_difficulty` | Portrait left, "ENEMY SHIPS / YOUR SHIPS" counters right, gold badge for currency, difficulty pill (color-coded) |
| **POWER-UPS** | filter `Inventory` for `category == "powerup"` | 4-slot horizontal strip with icon + count badge; clickable |
| **INVENTORY** | `Inventory.slots` (8) | 4×2 grid of rarity-framed slots with count badges; "DRAG & SELECT" subtitle |
| **WEAPON SYSTEM** | `selected_item or "Standard Shot"` | Icon + name + 1-line description ("Reliable. Balanced. Always effective.") |
| **BATTLE LOG** | `self.messages` (expand cap from 3 → 8) | Scrolling list, color-coded: own actions cyan, enemy actions pink, system gold |

Split powerups out of the unified inventory **at the display layer only** — `Inventory` still holds everything, the renderer just filters by `Item.category`. No data migration.

### 1d. Bottom action bar

96px tall, full width, with four labeled segments and four buttons:

| Segment | Renders |
|---|---|
| **COMMAND CONSOLE** | "CHOOSE TARGET COORDINATE [A-J] [1-10]" + the keyboard-typed coordinate buffer (new: support typing `B7` then Enter, alongside existing mouse click) |
| **HEALTH** | One heart per remaining player ship segment; lost segments shown as empty heart outlines |
| **SHIELDS** | One shield icon per active shield charge (from `engine/items.py` shield logic) |
| **STATUS** | "SYSTEMS ONLINE / ALL WEAPONS READY" — derived flags (e.g. dim "WEAPONS READY" if no targetable weapon selected) |
| Buttons | `END TURN`, `POWER-UP`, `RETREAT`, `OPTIONS` — pink-bordered with icon glyph; clickable + hotkeys (Enter / P / R / Esc) |

Keep buttons functional with simple flat-color renders; skinning happens in Phase 4.

### 1e. Apply theme to placement / shop / rewards / game-over screens

Reuse `draw_panel` on the existing `render_placement`, `render_shop`, `render_rewards`, `render_game_over` so the whole game feels coherent — not just the battle screen.

**Definition of done:** screenshot of the running game is visibly the same composition as `design-template.png`, even with placeholder rectangles standing in for missing icons.

---

## Phase 2 — Ambient polish

Cheap wins that make the redesigned screen feel alive.

1. **~~Animated water tiles.~~** *Dropped — will use a screenshot / animated gif in marketing copy instead. Static water reads fine in-game.*
2. **Pulse on hover.** Cursor cell border alpha sin-waves between 60% and 100% over 800ms.
3. **Hit/miss feedback flash.** When a shot resolves, briefly flash the entire enemy-grid panel border in pink (hit) or cyan (miss) for 200ms via the existing `Effect` system.
4. **Battle-log fade-in.** New log entries slide in from the right with a 250ms fade.

---

## Phase 3 — Gameplay polish surfaced by the new UI

Items already on the wishlist (`plan.txt`, `plan-first.md`) that the new layout makes natural to add.

1. **Resizable + larger boards** — covered structurally in Phase 0, but also tune defaults so each grid takes ~45% viewport height at 1280×800.
2. **Aspect-ratio fix for portraits.** In `_load_sprite`, when target size is square, letterbox non-square sources instead of stretching. Affects NPC portraits called out in `plan-first.md`.
3. **~~Retreat into hit tiles.~~** *Dropped — the movement-into-hit-tiles rule contradicts core battleships rules and the current implementation is buggy. The `RETREAT` button stays as a hook for a future, properly-spec'd retreat mechanic.*
4. **Multiplayer items + shop.** Today MP has no economy. Make the host run the same shop/reward flow between rounds, broadcasting offers/picks via a new `SHOP_OFFER` / `SHOP_PICK` action in `engine/actions.py` + `network/protocol.py`. Default match length: best-of-7 (configurable via flag).
5. **`--name` flag for MP.** Already partially supported in CLI parsing; thread through `network/peer.py` so the opponent's panel uses the chosen name instead of "Player 2".
6. **End-of-battle liar's dice.** Award 1 dice on win; tune drop tables in `data/chests.json` and `data/rewards.json` so dice show up mid-game.
7. **Weapon variety + balance.** Add 2–3 new entries to `data/items.json` (e.g. *Chain Lightning*, *Smoke Screen*, *EMP Pulse*). Buff `war_wolf` and `sniper` damage/cost so they're competitive with AOE clears.
8. **More mid-game items.** Increase chest spawn count from 3–4 to 4–6 and tweak `data/chests.json` weights.

---

## Phase 4 — Asset pass *(final step, per request)*

Only after the redesigned UI is shippable with placeholders.

1. **Audit gaps.** Run the game, list every sprite key that fell through to the placeholder code path. Group by: panel chrome, ship sprites, weapon icons, NPC portraits, VFX, fonts, audio.
2. **Source assets.** Free / CC0 sources first: itch.io, Kenney.nl, OpenGameArt, Freesound. Where licensing allows, generate variants with the existing palette so everything matches the redesign.
3. **Music.** New ambient battle track (slow synth + sub-bass works with the sci-fi look) + tense shop loop. Wire through `engine/audio.py` (already has graceful degradation, so missing files don't crash).
4. **Final font.** Lock in the chosen sci-fi mono and ship it under `assets/fonts/`.
5. **Polish pass.** With real assets in place, tune spacing, padding, and accent intensities — small tweaks only; the layout should not need to change.

---

## Suggested execution order & rough scope

| Phase | Effort | Risk | Why this order |
|---|---|---|---|
| 0 — Theme + layout + resize | M | Low | Unblocks everything; pure refactor |
| 1 — Visual redesign | L | Low–Med | The core deliverable; ships standalone |
| 2 — Dynamic water + polish | S | Low | Cheap, high-impact |
| 3 — Gameplay polish | M | Med | Touches networking + game state — do after UI is stable so regressions are obvious |
| 4 — Asset pass | M | Low | Last, by design |

Anything risky (the MP shop sync in 3.4, the retreat-into-hit-tiles rules in 3.3) should land behind a feature flag in `engine/game_state.py` so a bad iteration doesn't break solo play.

---

## Phase 5 — Architecture: server-authoritative refactor *(active)*

Direction set: the game is heading toward an open-ocean lobby with N players + NPCs sharing a sailing world. That demands an authoritative server. We're building toward "single-player = local server + one client; multiplayer = same server, more clients" — the Minecraft / Factorio pattern.

**Done — foundations:**
1. ~~Promote every gameplay mutation to an Action.~~ ✅ All twelve action classes (`engine/actions.py`) serialize via `to_dict`/`from_dict`.
2. ~~Engine seam.~~ ✅ `engine/engine.py` (`World + EventBus + apply(action) → (result, events)`).
3. ~~MP items + audio + shop.~~ ✅ Wire protocol KIND_ACTION/KIND_RESULT, `mp_battle.py` runs on Engine, inventory selection + powerups + shop all work.
4. ~~Server/Client/Transport scaffolding.~~ ✅ `engine/server.py` (authoritative), `engine/client.py` (thin view), `engine/transport.py` (LocalConnection in-process, TCPConnection wrapping Peer), `engine/replay.py` (event → view-world mutation). End-to-end smoke test passes for both transports. `main.py` and `mp_battle.py` untouched — both still work on the old symmetric model.

**Next — migration sequence (full audit + checklists in `mp_migration.md`):**

5. **Schema additions** (no behavior change). Add `length: int = 0` to `ShotFired` so per-ship-length gold works post-migration; add `PhaseChanged` event for cross-mode music + state coordination; ensure `result.data["shielded"]` is always populated by `ShootAction`.

6. **Extract `engine/handlers.py`** BEFORE migration. Lift `on_shot`/`on_chest`/`on_battle_over`/`on_misses_cleared` into shared factories taking a `HandlerContext`. Solo + current MP both adopt them; the migration in step 7 then doesn't have to rewrite handler logic. Watch out: solo's `npc_say` is a callback the context optionally wraps; clean-sink flavor lines work universally via `event.shooter_id != ctx.local_id`.

7. **Migrate MP to Server/Client.** Host runs Server with two Clients (one local, one TCP). Drop `KIND_RESULT` for `engine/server.py`'s `KIND_ACK` + `KIND_EVENT`. PROTOCOL_VERSION → 3. Eliminates the mirror-suppression hack and `_replay_remote_event` closure; `engine/replay.py` does the job.

8. **Close UI gaps in MP** (post-migration): coord-buffer typing (`B7` + Enter), END TURN button, X discard, P auto-powerup, right-click discard, shop-music transition. Pure UI wiring — no architecture.

9. **Add REWARDS phase to MP.** Server tracks per-player phase via `SignalAdvancedAction` + emits `PhaseChanged` events. Reward picker between battle and shop. Read `victory.dice_base` from `data/rewards.json` instead of MP's flat `+1`. Defeat path → `PhaseChanged(phase="match_over")`.

10. **Migrate solo onto Server/Client.** `main.py` instantiates an in-process Server with two local Clients — one for the human, one for an AI driver that consumes opponent perception and emits actions on the NPC's behalf. Removes `main.py`'s direct `action.execute` calls. Worth doing once lobby work needs unified player handling; not urgent before then.

11. **Lobby + sea map.** Headless server hosting many players. New components for `SeaPosition`, `Course`, `Heading`. Encounter detection: when two players' positions overlap, server spawns a battle session (sub-engine with its own World seeded from both players' fleets). Battle ends → results applied back to lobby state. Per-player persistence (gold, inventory survive between encounters).

**Deferred — skip unless concrete need arises:**

9. ~~Replace StateStack with a phase enum.~~ Pure cleanup. Solo's state machine works fine; skip unless overlay UI changes the constraint.
10. ~~Centralise gold/streak behind `TileResolved`.~~ Bundle with #6 if/when extracting handlers.
11. ~~`reset_run(...) -> RunContext` helper.~~ Pure cleanup; not blocking anything.

---

## Side notes — later ideas

### Weapon-fire splash animation *(landed — commit ea42320)*

Big weapon icon centered over the firing-target grid panel, ~500ms
(scale-in / hold / fade-grow). Reads `item.image2` if set, else
`item.image`, else falls back to `weapon_standard`. Lives in
`engine/battle_renderer.py::start_weapon_splash`. The 22 weapons each have
a unique `image` already, so the splash is varied out of the box; no
`image2` keys are wired and bulk-promoting modern gun sprites for `image2`
was rejected as visually anachronistic for this art style.

### Use the gun-sprite pool (`Assets-Named/`, 41 files) — when a fitting feature exists

The gun pool doesn't fit *centered screen-space* uses (clashes with the
fantasy/PoE icon style of existing weapon art). It fits *spatial* uses
where a gun naturally lives ON or NEAR a ship. Candidate features, in
ascending scope:

1. **Muzzle-flash overlay near firing ship.** When a ship fires, briefly
   show a small (~32–48px) gun sprite at the firing ship's bow/midpoint
   for ~250ms. Picked per-weapon via a new `Item.muzzle_sprite` key (or
   `image2`, repurposed). Reuses existing `Effect` system at the firing
   ship's position. Cheap.
2. **Mounted-weapon overlay on placed ships.** Permanent small gun sprite
   on the ship when a strong weapon is equipped (or always-on per ship
   class). Needs a per-ship anchor offset, otherwise ~free.
3. **Animated projectile from firing ship → target tile.** New
   feature — projectile-animation system, source/target geometry, frame
   sequence. Bigger lift; only worth it if the muzzle-flash above feels
   thin. Risk: looks ridiculous if the projectile sprite doesn't match
   the weapon (a meteor shouldn't be fired from an AK74 muzzle).

All three are renderer-only and decoupled from the MP/Action refactor.
Promote `Assets-Named/*.png` into `assets/items/weapon_gun_<name>.png`
when implementing — the renderer's auto-loader picks them up.
