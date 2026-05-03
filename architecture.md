# Clankship — Architecture

## Tech Stack

- **Language:** Python 3.10+
- **Rendering:** pygame-ce
- **Networking:** TCP sockets with newline-delimited JSON frames

## Entry points

- `python main.py` — solo vs AI
- `python main.py --host [port]` / `python main.py --join HOST[:port]` — LAN 1v1

## Module breakdown

| Path                        | Role                                                                                            |
| --------------------------- | ----------------------------------------------------------------------------------------------- |
| `main.py`                   | Solo game loop, weapon-effect helpers, listener wiring                                          |
| `mp_battle.py`              | LAN 1v1 loop — runs in parallel to the solo loop today                                          |
| `engine/ecs.py`             | Lightweight ECS — entity ids, component dict, query/index, resources                            |
| `engine/actions.py`         | Command pattern (`PlaceShipAction`, `ShootAction`) + JSON serialization registry                |
| `engine/events.py`          | EventBus with priority + groups; battle events (`ShotFired`, `ChestRevealed`, `BattleOver`, …)   |
| `engine/grid.py`            | 10×10 `BattleGrid` — placement, shot resolution, chests, shields, ship movement                 |
| `engine/game_state.py`      | Phase enum + StateStack (PLACEMENT → PLAYING → GAME_OVER → REWARDS → SHOPPING)                  |
| `engine/items.py`           | Inventory (8 slots), Item catalog, rarity, currency, chest/shop loot rolls                      |
| `engine/ai.py`              | NPC shooting brain (random / hunt / hunt+target)                                                |
| `engine/audio.py`           | SFX + music with graceful degradation                                                           |
| `engine/data_loader.py`     | JSON loader for ships/items/npcs/chests/shop/rewards + content hash for MP handshake            |
| `engine/battle_renderer.py` | All pygame drawing — placement, battle, shop, rewards, game-over, transient effects             |
| `entities/components.py`    | Pure-data components — `Player`, `Fleet`, `Name`, `IsNPC`                                        |
| `network/peer.py`           | TCP peer, background recv thread, thread-safe send                                              |
| `network/protocol.py`       | Frame encode/decode, kinds (`hello`, `placed`, `shoot`, `shot_result`, …), version + hash       |
| `data/*.json`               | All game content — `ships.json`, `items.json`, `npcs.json`, `chests.json`, `shop.json`, …        |

## Key design patterns

- **ECS-lite.** Entities are int ids, components are dataclasses, systems are plain functions. No inheritance hierarchies.
- **Action pattern.** All gameplay-mutating intents go through `Action.execute(world, bus)`; today only `PlaceShipAction` and `ShootAction` are wired through. Powerup/weapon effects still live as free functions in `main.py` — see `analysis.md` §3.
- **Event bus.** Priority-ordered pub/sub (`FIRST → NORMAL → LATE → LAST`) decouples gold, audio, renderer effects, and stats from the action layer.
- **Data-driven content.** Adding a new ship, NPC, weapon, or loot drop is a JSON edit — no code change.
- **MP handshake with content hash.** Peers compare `data/*.json` hashes at connect time so mismatched data files refuse to connect (see `mp_battle.py`).

## State machine (solo)

```
MAIN_MENU → PLACEMENT → PLAYING → GAME_OVER ─┬─ (won)  → REWARDS → SHOPPING → PLACEMENT
                                             └─ (lost) → reset run, back to PLACEMENT
```

## Dependencies

```bash
python -m pip install -r requirements.txt
```
