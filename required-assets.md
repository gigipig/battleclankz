# Clankship — Required Assets

Nothing exists yet — the `assets/` directory is empty. The renderer falls back to colored rectangles, so assets can be added incrementally.

---

## Tiles & Grid

| Asset | Filename |
|---|---|
| Water tile (dark) | `assets/tiles/water_dark.png` |
| Water tile (light, for checkerboard) | `assets/tiles/water_light.png` |
| Hit marker (X) | `assets/tiles/hit_marker.png` |
| Miss marker (dot/splash) | `assets/tiles/miss_marker.png` |
| Grid cursor / highlight | `assets/tiles/cursor_highlight.png` |
| Fog of war tile | `assets/tiles/fog.png` |

## Ships (each needs horizontal + vertical orientation)

| Asset | Filename |
|---|---|
| Carrier (5-seg) bow | `assets/ships/carrier_bow_h.png` / `_v.png` |
| Carrier mid segment | `assets/ships/carrier_mid_h.png` / `_v.png` |
| Carrier stern | `assets/ships/carrier_stern_h.png` / `_v.png` |
| Battleship (4-seg) bow | `assets/ships/battleship_bow_h.png` / `_v.png` |
| Battleship mid segment | `assets/ships/battleship_mid_h.png` / `_v.png` |
| Battleship stern | `assets/ships/battleship_stern_h.png` / `_v.png` |
| Cruiser (3-seg) bow | `assets/ships/cruiser_bow_h.png` / `_v.png` |
| Cruiser mid segment | `assets/ships/cruiser_mid_h.png` / `_v.png` |
| Cruiser stern | `assets/ships/cruiser_stern_h.png` / `_v.png` |
| Submarine (3-seg) bow | `assets/ships/submarine_bow_h.png` / `_v.png` |
| Submarine mid segment | `assets/ships/submarine_mid_h.png` / `_v.png` |
| Submarine stern | `assets/ships/submarine_stern_h.png` / `_v.png` |
| Destroyer (2-seg) bow | `assets/ships/destroyer_bow_h.png` / `_v.png` |
| Destroyer stern | `assets/ships/destroyer_stern_h.png` / `_v.png` |
| Ship segment damaged overlay | `assets/ships/damage_overlay.png` |
| Ship sunk overlay | `assets/ships/sunk_overlay.png` |
| Shield indicator overlay | `assets/ships/shield_overlay.png` |

## VFX / Animations (sprite sheets or frame sequences)

| Asset | Filename |
|---|---|
| Hit explosion (spritesheet) | `assets/vfx/explosion.png` |
| Miss water splash (spritesheet) | `assets/vfx/splash.png` |
| Napalm fire spread (spritesheet) | `assets/vfx/napalm_fire.png` |
| Ship sinking (spritesheet) | `assets/vfx/ship_sinking.png` |
| Chest reveal / opening (spritesheet) | `assets/vfx/chest_open.png` |
| Screen fade transition | `assets/vfx/fade_overlay.png` |

## Items & Chests

| Asset | Filename |
|---|---|
| Chest (hidden/on-grid) | `assets/items/chest_hidden.png` |
| Chest (revealed) | `assets/items/chest_revealed.png` |
| Napalm weapon icon | `assets/items/weapon_napalm.png` |
| Sniper/Turbo Missile icon | `assets/items/weapon_sniper.png` |
| Standard shot icon | `assets/items/weapon_standard.png` |
| Shield powerup icon (weak) | `assets/items/powerup_shield_weak.png` |
| Shield powerup icon (medium) | `assets/items/powerup_shield_medium.png` |
| Shield powerup icon (strong) | `assets/items/powerup_shield_strong.png` |
| Move ship powerup icon | `assets/items/powerup_move.png` |
| Aztec Gold coin icon | `assets/items/currency_gold.png` |
| Liar's Dice icon | `assets/items/currency_dice.png` |
| Empty inventory slot | `assets/items/slot_empty.png` |
| Inventory slot frame (common/white) | `assets/items/slot_frame_common.png` |
| Inventory slot frame (uncommon/green) | `assets/items/slot_frame_uncommon.png` |
| Inventory slot frame (rare/blue) | `assets/items/slot_frame_rare.png` |
| Inventory slot frame (epic/purple) | `assets/items/slot_frame_epic.png` |
| Inventory slot frame (legendary/orange) | `assets/items/slot_frame_legendary.png` |

## NPC Portraits

| Asset | Filename |
|---|---|
| Pirate captain portrait | `assets/portraits/npc_pirate.png` |
| Scientist portrait | `assets/portraits/npc_scientist.png` |
| Alien commander portrait | `assets/portraits/npc_alien.png` |
| Generic NPC portrait (fallback) | `assets/portraits/npc_default.png` |

More portraits as NPC personalities are defined in `data/npcs.json`.

## UI Elements

| Asset | Filename |
|---|---|
| Main menu background | `assets/ui/menu_bg.png` |
| Button normal state | `assets/ui/button_normal.png` |
| Button hover state | `assets/ui/button_hover.png` |
| Button pressed state | `assets/ui/button_pressed.png` |
| HUD background bar | `assets/ui/hud_bg.png` |
| Turn indicator (your turn) | `assets/ui/turn_yours.png` |
| Turn indicator (enemy turn) | `assets/ui/turn_enemy.png` |
| Shop background | `assets/ui/shop_bg.png` |
| Shop item card frame | `assets/ui/shop_card.png` |
| Reward screen background | `assets/ui/reward_bg.png` |
| Reward card frame | `assets/ui/reward_card.png` |
| Tooltip background (9-slice) | `assets/ui/tooltip_bg.png` |
| Inventory panel background | `assets/ui/inventory_bg.png` |
| Splash screen / logo | `assets/ui/splash_logo.png` |
| Victory banner | `assets/ui/victory_banner.png` |
| Defeat banner | `assets/ui/defeat_banner.png` |

## Fonts

| Asset | Filename |
|---|---|
| Primary game font (pixel/mono) | `assets/fonts/main.ttf` |
| Bold / heading font | `assets/fonts/main_bold.ttf` |

## Sound Effects

| Asset | Filename |
|---|---|
| Shot fired | `assets/sfx/shot_fire.ogg` |
| Hit / explosion | `assets/sfx/hit.ogg` |
| Miss / water splash | `assets/sfx/miss_splash.ogg` |
| Ship sunk | `assets/sfx/ship_sunk.ogg` |
| Chest reveal | `assets/sfx/chest_reveal.ogg` |
| Chest open / loot | `assets/sfx/chest_open.ogg` |
| UI click / button | `assets/sfx/ui_click.ogg` |
| UI hover | `assets/sfx/ui_hover.ogg` |
| Item pickup | `assets/sfx/item_pickup.ogg` |
| Gold collected | `assets/sfx/gold_collect.ogg` |
| Shop purchase | `assets/sfx/shop_buy.ogg` |
| Shop reroll (liar's dice) | `assets/sfx/shop_reroll.ogg` |
| Shield hit (absorb) | `assets/sfx/shield_absorb.ogg` |
| Napalm spread | `assets/sfx/napalm_spread.ogg` |
| Victory fanfare | `assets/sfx/victory.ogg` |
| Defeat sting | `assets/sfx/defeat.ogg` |

## Music

| Asset | Filename |
|---|---|
| Main menu theme | `assets/music/menu_theme.ogg` |
| Battle music | `assets/music/battle.ogg` |
| Shop music | `assets/music/shop.ogg` |
| Victory music | `assets/music/victory.ogg` |
| Defeat music | `assets/music/defeat.ogg` |

## Data Files (not art, but still needed)

| File | Status |
|---|---|
| `data/ships.json` | **Exists** |
| `data/items.json` | Missing |
| `data/npcs.json` | Missing |
| `data/shop.json` | Missing |
| `data/chests.json` | Missing |
| `data/rewards.json` | Missing |
