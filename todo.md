# Clankship — Master TODO

Status key: `[x]` done, `[ ]` not started, `[~]` in progress

---

## 1. Engine Skeleton
> Core architecture — ECS, actions, events, rendering, input, state machine.

- [x] ECS (World, entities, components, queries, resources)
- [x] Event bus (pub/sub, priorities, one-shot, groups, cancellation)
- [x] Action/command pattern (Action base, ActionResult, MoveAction, WaitAction)
- [x] Game map (tcod dungeon gen, FOV, pathfinding, tile dtype)
- [x] Renderer (terrain layers, entity layers, camera, sprite/fallback)
- [x] Input handler (keyboard → Action mapping, vi/arrow/numpad)
- [x] Game state stack (push/pop/replace, State enum)
- [x] Main loop integration (setup, input → action → update → render)

---

## 2. Battleships Grid & Core Rules
> Replace dungeon crawl with the actual battleships game board.

### 2.1 Grid System
- [x] Define grid dimensions (e.g. 10x10 per player)
- [x] Grid tile types: water (empty), ship segment, hit, miss, hidden chest
- [x] Player grid data structure (own grid + opponent tracking grid)
- [x] Grid coordinate system (A1–J10 style labels for UI)
- [x] Render player's own grid (ships visible, hits/misses marked)
- [x] Render opponent tracking grid (fog, hits, misses only)
- [x] Visual distinction between own grid and tracking grid

### 2.2 Ship Definitions
- [x] Ship data: name, length, orientation (horizontal/vertical)
- [x] Ship roster (define which ships each player gets — e.g. carrier 5, battleship 4, cruiser 3, submarine 3, destroyer 2)
- [x] Ship health tracking (per-segment hit status)
- [x] Ship sunk detection (all segments hit)
- [x] Ship data stored as JSON (data-driven)

### 2.3 Ship Placement Phase
- [x] Game state: PLACEMENT mode in StateStack
- [x] Click to pick up a ship from the roster
- [x] Right-click to rotate ship (horizontal ↔ vertical)
- [x] Left-click to place ship on grid
- [x] Placement validation: no overlap, within bounds
- [x] Place out-of-bounds to cancel / return ship to roster
- [x] Visual preview of ship at cursor position (green=valid, red=invalid)
- [x] UI showing remaining unplaced ships
- [x] "Ready" button / confirm when all ships placed
- [x] NPC placement: random valid placement algorithm
- [x] Transition from PLACEMENT → PLAYING once all players ready

### 2.4 Turn System (Shooting)
- [x] Turn order management (player 1 → player 2 → ...)
- [x] Shot action: select tile on opponent's tracking grid
- [x] Shot validation: can't shoot same tile twice
- [x] Hit detection: check opponent's grid for ship segment
- [x] Hit result: mark tile as hit, reveal on tracking grid
- [x] Miss result: mark tile as miss, reveal on tracking grid
- [x] **Extra turn on hit**: successful strike grants another turn
- [x] Sunk notification: announce when a full ship is destroyed
- [x] Turn indicator UI (whose turn it is)
- [ ] Shot animation / visual feedback (hit splash, miss splash)

### 2.5 Win/Loss Condition
- [x] Track remaining ships per player
- [x] Game over when all of one player's ships are sunk
- [x] Victory screen with stats (shots fired, accuracy, ships sunk)
- [ ] Transition to end-of-battle rewards (see section 6)
- [x] GAME_OVER state in StateStack

---

## 3. Items & Inventory System
> Weapons, powerups, and the 8-slot inventory.

### 3.1 Item Data Model
- [x] Item base component (name, description, rarity, item_type, icon)
- [x] Rarity tiers: Common (white), Uncommon (green), Rare (blue), Epic (purple), Legendary (orange)
- [x] Rarity color-coding in UI (WoW/MegaBonk style)
- [x] Item types enum: WEAPON, POWERUP, CONSUMABLE, CURRENCY
- [x] Item definitions in JSON (data-driven)

### 3.2 Inventory Component
- [x] Inventory component: 8 fixed slots
- [x] Add item to inventory (first empty slot)
- [x] Remove/drop item from inventory
- [x] Inventory full detection
- [x] **Pickup restriction**: cannot pick up an item once it is revealed — must already have an empty slot before seeing it
- [x] Use item action (consume from inventory, trigger effect)
- [ ] Inventory UI screen (INVENTORY state)
- [ ] Drag/click to rearrange items in slots
- [ ] Item tooltip (name, description, rarity, effect)

### 3.3 Weapons
- [x] Weapon base: name, damage pattern, special effect, uses (finite or infinite)
- [x] Default weapon: standard shot (1 tile, 1 damage)
- [x] Napalm: 1 damage + 45% chance to spread to adjacent tile
  - [x] Spread logic: pick random adjacent unwatched tile, apply damage
  - [ ] Spread visual effect (fire spreading)
  - [x] Spread can chain? (define max chain or single spread)
- [x] Sniper / Turbo Missile: destroys entire ship on hit
  - [x] On hit, reveal and destroy all segments of the struck ship
  - [x] Miss behaves like normal miss
- [ ] Weapon selection UI during turn (choose weapon before shooting)
- [x] Weapon use count tracking (if limited uses)
- [ ] Weapon use notification to all players (see powerup notification rule)
- [ ] More weapons (design space for future expansion)

### 3.4 Powerups
- [x] Powerup base: name, effect, duration/uses
- [x] Move ship: shift a ship forward or backward 2 tiles
  - [x] Validate new position (in bounds, no overlap)
  - [x] Update ship position on grid
  - [x] Only own ships can be moved
- [x] Shield: consumable, absorbs N hits on a ship
  - [x] Shield component on ship (shield_strength)
  - [x] Shield absorbs hit instead of damaging segment
  - [x] Shield strength variants (weak=1, medium=2, strong=3)
  - [ ] Visual indicator that a ship is shielded
- [x] **Powerup use notification**: PowerupUsed event defined
- [ ] More powerups (design space for future expansion)

---

## 4. Hidden Chests & Map Items
> Items spawned on the grid, revealed on miss.

- [x] Chest spawn system: 3–4 random chests placed on empty water tiles after all ships placed
- [x] Chest tile type in grid
- [x] Chest reveal trigger: when a shot misses on a chest tile
- [ ] Chest "unbox" animation/UI
- [x] Chest loot table: weighted random from (weapon, powerup, liar's dice, gold)
- [x] Loot rarity weighting
- [x] Pickup restriction enforcement: only collect if inventory has empty slot at time of reveal
- [x] If inventory full, chest contents are lost (or left on tile?)
- [ ] Chest visual: hidden until revealed, then show chest icon before loot

---

## 5. Currency System

### 5.1 Aztec Gold
- [x] Gold component/resource on player
- [x] Gold earned: awarded on sinking an enemy ship (amount scales with ship size)
- [x] Gold earned: found in treasure chests
- [x] Gold multiplier: clean-sink streak (+0.2 additive per consecutive no-miss sink; resets on miss)
- [x] Gold display in UI (persistent counter)
- [x] Gold persists across rounds

### 5.2 Liar's Dice (Reroll Tokens)
- [x] Liar's dice component/resource on player
- [x] Found in chests or as battle rewards
- [x] Use: refresh/reroll the shop (see section 7)
- [x] Liar's dice display in UI
- [x] Liar's dice persist across rounds

---

## 6. End-of-Battle Rewards
> What happens after a battle concludes.

- [x] Gold reward based on difficulty level
- [x] Reward screen UI
- [x] Three random (weighted) free choices presented
  - [x] Choice pool: weapons, liar's dice, powerups
  - [x] Rarity weighting on choices
  - [x] Player picks one of the three
- [x] Rewards added to inventory / currency
- [x] Transition to shop or next battle

---

## 7. Shop System
> Between-round shop for spending gold.

- [x] Shop state in StateStack (SHOP)
- [x] Shop available between rounds
- [x] Shop inventory: 3–5 random items
- [x] Items for sale: weapons, powerups, perks
- [x] Prices scale with rarity
- [x] Buy action: deduct gold, add item to inventory
- [x] Can't buy if inventory full
- [x] **Liar's dice to refresh**: spend a liar's dice to reroll shop inventory
- [x] Shop UI: item grid with name, description, rarity color, price
- [x] Items persist across rounds once purchased
- [x] Shop item pool defined in JSON (data-driven)

---

## 8. NPC / AI System
> CPU opponents with personality.

### 8.1 Basic AI
- [x] AI component on NPC entities
- [x] AI shot selection: random untried tile (baseline)
- [x] AI shot selection: hunt mode (after a hit, try adjacent tiles)
- [x] AI shot selection: hunt+target (after a hit, follow the line)
- [x] AI difficulty levels (easy=random, medium=hunt, hard=hunt+target)
- [x] AI ship placement (already stubbed as random — verify quality)
- [ ] AI item/weapon usage logic

### 8.2 NPC Personalities
- [x] Personality data model (name, portrait, flavor text, difficulty, traits)
- [x] Personality types: pirates, scientists, aliens, etc.
- [ ] Personality affects AI behavior (e.g. pirates are aggressive, scientists are methodical)
- [x] Personality affects dialogue/taunts
- [x] NPC data defined in JSON
- [x] NPC portrait display in battle UI
- [x] Pre-battle intro / flavor dialogue

---

## 9. Metagame & Progression
> Round structure, difficulty scaling, persistence.

- [x] Round/battle sequence (battle → rewards → shop → next battle)
- [ ] Difficulty scaling across rounds (more ships? smarter AI? fewer chests?)
- [x] Persistent inventory across rounds
- [x] Persistent currency across rounds
- [ ] Run tracking (how many battles survived)
- [ ] Permadeath / run-over condition (when you lose a battle?)
- [ ] Save/load game state between sessions
- [ ] High score / run history

---

## 10. Multiplayer (Network)
> Direct IP-to-IP, host authoritative.

### 10.1 Core Networking
- [x] TCP socket server (host)
- [x] TCP socket client (connect to host IP:port)
- [x] Connection handshake / lobby (CLI flags: --host / --join IP[:port])
- [x] Action serialization (JSON over wire)
- [~] Host validates all actions before applying (peer-to-peer for 2-player — upgrade when items/chests land in MP)
- [x] Host broadcasts confirmed state updates to all clients (shot_result)
- [x] Disconnect handling / reconnection (detect + exit; no reconnect yet)
- [x] Network error handling and timeouts

### 10.2 Multiplayer Game Flow
- [x] Lobby: players connect, see who's joined, host starts game (minimal CLI version)
- [x] Synchronized ship placement phase (both place locally; battle starts after both send "placed")
- [x] Turn order for multiplayer (1v1, alternating, hits keep turn — starter flips each round)
- [x] Each player has their own grid; each player shoots at one opponent per turn
- [x] Multiplayer win condition (1v1: last fleet standing)
- [ ] Multiplayer chat (simple text messages) — kind wired, UI still todo
- [ ] Spectator mode (after elimination, watch remaining players)
- [ ] Items / chests / powerups in MP (MVP is core rules only)
- [x] Money persists across LAN rematches in the same session

---

## 11. UI & UX
> Menus, HUD, polish.

### 11.1 Main Menu
- [ ] Main menu state (MAIN_MENU)
- [ ] New Game button
- [ ] Continue / Load button
- [ ] Settings button
- [ ] Quit button
- [ ] Menu navigation (keyboard + mouse)

### 11.2 In-Game HUD
- [ ] Turn indicator (your turn / opponent's turn)
- [ ] Current weapon display
- [ ] Inventory quick-view (8 slots along bottom/side)
- [ ] Gold counter
- [ ] Liar's dice counter
- [ ] Enemy ships remaining tracker
- [ ] Own ships remaining tracker
- [ ] Message log (last N events: "Hit!", "Miss!", "Ship sunk!", etc.)

### 11.3 Settings
- [ ] Keybinding display / remapping
- [ ] Volume controls (when audio is added)
- [ ] Fullscreen toggle
- [ ] Resolution options

### 11.4 Visual Polish
- [ ] Tile sprite assets (water, ship segments, hit markers, miss markers)
- [ ] Ship sprites (per ship type, per orientation)
- [ ] Explosion / hit animation
- [ ] Splash / miss animation
- [ ] Chest opening animation
- [ ] Screen transitions (fade between states)
- [ ] Cursor highlight on grid (which tile you're aiming at)
- [ ] Grid lines / labels (A–J, 1–10)

---

## 12. Audio
> Sound effects and music.

- [ ] Audio system integration (pygame mixer)
- [ ] Shot fired SFX
- [ ] Hit SFX
- [ ] Miss / splash SFX
- [ ] Ship sunk SFX
- [ ] Chest reveal SFX
- [ ] UI click / navigation SFX
- [ ] Background music (menu)
- [ ] Background music (battle)
- [ ] Background music (shop)
- [ ] Volume control / mute

---

## 13. Distribution & Packaging
> Making it downloadable and eventually Steam-ready.

- [ ] PyInstaller build script (Linux)
- [ ] PyInstaller build script (Windows)
- [ ] Asset bundling (sprites, sounds, JSON data included in build)
- [ ] Shareware content gating (demo: limited rounds/content, full: everything)
- [ ] Version numbering
- [ ] Splash screen / credits
- [ ] Steam integration stub (steamworks-py, achievements, cloud saves — future)

---

## 14. Data Files
> JSON-driven content definitions.

- [x] `data/ships.json` — ship roster definitions
- [x] `data/items.json` — all items (weapons, powerups) with stats and rarity
- [x] `data/npcs.json` — NPC personalities, difficulty, traits, dialogue
- [x] `data/shop.json` — shop item pools and price tiers
- [x] `data/chests.json` — chest loot tables and weights
- [x] `data/rewards.json` — end-of-battle reward pools
- [x] Data loader utility (read JSON, validate, create components)

---

## Build Order (Suggested)
> Rough priority for what to build next, based on dependencies.

1. **Grid system & ship placement** (2.1, 2.2, 2.3) — the core board
2. **Shooting & turn system** (2.4, 2.5) — playable battleships
3. **Basic NPC AI** (8.1) — so you can play solo
4. **Items & inventory** (3.1, 3.2) — the container for everything else
5. **Chests on map** (4) — items entering the game
6. **Weapons** (3.3) — napalm, sniper, etc.
7. **Powerups** (3.4) — ship move, shields
8. **Currency** (5) — gold and liar's dice
9. **Shop** (7) — spending gold between rounds
10. **End-of-battle rewards** (6) — the reward loop
11. **Metagame / progression** (9) — round sequence, persistence
12. **NPC personalities** (8.2) — flavor and variety
13. **UI polish** (11) — menus, HUD, animations
14. **Audio** (12) — SFX and music
15. **Multiplayer** (10) — networking layer
16. **Distribution** (13) — packaging and shareware
