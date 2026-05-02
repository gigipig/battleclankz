# Battleships Roguelike — Architecture

## Tech Stack

- **Language:** Python 3
- **Rendering:** pygame-ce (community edition)
- **Roguelike algorithms:** python-tcod (FOV, pathfinding, dungeon generation)
- **Networking:** asyncio + TCP sockets (direct IP host/client)
- **Distribution:** PyInstaller (standalone executables per platform)
- **Steam (future):** steamworks-py

## Core Design Principles

### Everything Is Code
No GUI editors, no scene trees, no inspector panels. Every aspect of the game lives in source files that can be read, written, and reasoned about programmatically. This maximizes what Claude can directly build and modify.

### Data-Driven Content
Monsters, items, abilities, and level definitions live in JSON data files. New content can be added without touching game code. Code defines behavior; data defines variety.

### ECS-Lite (Entity Component System)
Game entities are composed of small, focused components (Fighter, Inventory, AI, etc.) rather than deep inheritance hierarchies. This keeps deep game logic clean and extensible without framework overhead.

### Start Simple, Grow Incrementally
- Rendering starts with colored rectangles or placeholder sprites, upgradeable to polished art with zero code changes
- Game logic starts with basic movement and combat, expandable to deep systems
- Multiplayer is additive — single-player works first, networking layers on top

### Tile-Based Grid
All gameplay occurs on a 2D tile grid. Sprites are rendered per-tile. This keeps rendering simple, collision trivial, and maps easy to reason about.

### Turn-Based Everything
Game logic and networking are both turn-based. The host validates actions and broadcasts state. No real-time synchronization complexity.

### Cross-Platform From Day One
- Develop on Linux
- Target Linux + Windows (Mac possible)
- PyInstaller bundles standalone executables per platform
- No platform-specific dependencies

### Shareware Distribution Model
Content gating in game logic (e.g. demo: floors 1-5, full: all floors). No engine licensing concerns. Free demo, paid full version.

## Project Structure

```
battleships/
├── main.py              # entry point, game loop
├── engine/
│   ├── game_map.py      # tcod-powered dungeon generation, FOV, pathfinding
│   ├── renderer.py      # pygame sprite/tile rendering
│   ├── input_handler.py # keyboard/mouse → game actions
│   └── game_state.py    # turn management, state machine
├── entities/
│   ├── actor.py         # players, monsters
│   ├── items.py         # equipment, consumables
│   └── components.py    # ECS-style: Fighter, Inventory, AI
├── network/
│   ├── host.py          # TCP server, game state authority
│   └── client.py        # connects to host, sends actions
├── assets/
│   └── tiles/           # placeholder PNGs, swap later
└── data/
    └── monsters.json    # data-driven definitions
```

## Dependencies

```bash
python3 -m pip install pygame-ce python-tcod
```

## Networking Model

- Direct IP-to-IP connection (one player hosts, others connect)
- Host is authoritative — validates all actions, owns game state
- Clients send intended actions, receive confirmed state updates
- TCP for reliability (turn-based doesn't need UDP speed)
- Designed to layer onto single-player without restructuring core logic
