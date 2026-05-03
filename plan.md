# Battleclankz — Redesign Plan

The headline goal is a **graphical redesign toward `design-template.png`** — a sleek, sci-fi command-deck UI built on the existing dual-grid layout. Underlying gameplay (`engine/grid.py`, `engine/actions.py`, `engine/ai.py`, `network/peer.py`) stays intact; this work concentrates in `engine/battle_renderer.py`, plus a new layout/theme module and surgical edits to `engine/game_state.py` and `engine/items.py`. Asset sourcing is intentionally the **last** step so we don't block on art.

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

## Phase 2 — Dynamic water + ambient polish

Cheap wins that make the redesigned screen feel alive.

1. **Animated water tiles.** Pre-bake 4 frames of the water texture with shifted ripple offsets; `BattleRenderer` cycles frames at ~3 fps. Pre-bake at current `cell_size`; rebuild on resize.
2. **Pulse on hover.** Cursor cell border alpha sin-waves between 60% and 100% over 800ms.
3. **Hit/miss feedback flash.** When a shot resolves, briefly flash the entire enemy-grid panel border in pink (hit) or cyan (miss) for 200ms via the existing `Effect` system.
4. **Battle-log fade-in.** New log entries slide in from the right with a 250ms fade.

---

## Phase 3 — Gameplay polish surfaced by the new UI

Items already on the wishlist (`plan.txt`, `plan-first.md`) that the new layout makes natural to add.

1. **Resizable + larger boards** — covered structurally in Phase 0, but also tune defaults so each grid takes ~45% viewport height at 1280×800.
2. **Aspect-ratio fix for portraits.** In `_load_sprite`, when target size is square, letterbox non-square sources instead of stretching. Affects NPC portraits called out in `plan-first.md`.
3. **Retreat into hit tiles.** Extend `engine/grid.py::retreat()` so a ship can occupy previously-hit tiles (ship segments take damage on entry equal to existing hits). Wire to the new `RETREAT` button.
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
