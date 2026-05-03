# Desired Assets

Tracks assets we'd *like* to add but don't yet have. Existing fallbacks
(re-using nearby icons / placeholder rectangles) keep the game playable
until these arrive.

## Item icons (currently sharing existing sprites)

These items reuse a similar icon as a placeholder. Unique art would help
visually distinguish them in inventory/shop:

| Item | Currently using | Wanted |
|---|---|---|
| `plague_strike` | `weapon_napalm` | Sickly-green plague variant |
| `soul_burn` | `weapon_napalm` | Purple/black flame variant |
| `kraken_grasp` | `weapon_hellfire` | Tentacle / cross splash icon |
| `meteor_shower` | `weapon_hellfire` | Falling-meteor cluster icon |
| `tidal_wave` | `weapon_carpet` | Diagonal-slash wave icon |
| `void_implosion` | `weapon_hellfire` | Dark-singularity / collapsing-star icon |
| `nuke` | `weapon_hellfire` | Mushroom-cloud icon |
| `chain_lightning` | `weapon_scatter` | Forked-lightning icon |
| `barnacle_armor` | `powerup_blessing` | Encrusted-hull / barnacle icon |
| `ghost_ship` | `powerup_blessing` | Translucent-spectral-ship icon |
| `oracle_eye` | `powerup_outpost` | All-seeing eye icon |

## Sound effects

Most are covered by `assets/sfx/` (incl. cannons, shrines, whoosh moved
from `newsounds/`). Still wanted:

| Key | Wanted |
|---|---|
| `chain_lightning` | Crackling-arc SFX (currently `warwolf` reused) |
| `meteor_impact` | Earthy thud + debris (currently `siege_destroy` reused) |
| `tidal_crash` | Heavy water surge (currently `siege_destroy` reused) |
| `oracle_chime` | Mystical ping for reveal_ship (currently `shop_reroll` reused) |
| `phase_shift` | Soft warp for ghost_ship (currently `shield_absorb` reused) |

## Music

Battle music is now a randomised playlist from `assets/music/battle/*.mp3`
(13 tracks). Still wanted:
- `assets/music/menu_theme_alt.ogg` — second menu track, pick at random
- `assets/music/shop_alt.ogg` — second shop loop variant

## VFX

Existing VFX (explosion, splash, napalm_fire, ship_sinking, chest_open)
cover the basics. Wanted:
- `assets/vfx/lightning_arc.png` — overlay sprite for chain_lightning jumps
- `assets/vfx/meteor_streak.png` — frame sequence for meteor_shower
- `assets/vfx/diag_slash.png` — overlay for tidal_wave path
- `assets/vfx/void_implode.png` — collapsing ring for void_implosion echoes

## Notes

- All wanted assets are *nice-to-have*. Game runs fine without them.
- New items declare `image` / `sound` keys in `data/items.json`; when art
  arrives, drop the file into `assets/items/` (or `assets/sfx/`) and the
  loader picks it up with no code change.
