"""Audio manager — sound effects and music for Clankship."""

from __future__ import annotations

import os
import random
import threading
import pygame


# Pygame user-event id reserved for "current music track ended" — used by the
# main loop to advance battle-music rotation without polling.
MUSIC_END_EVENT = pygame.USEREVENT + 1


class AudioManager:
    """Handles SFX playback and background music."""

    def __init__(self) -> None:
        # Audio device can be unavailable (no sound card, running under sudo
        # without PulseAudio access, CI, etc). Fail silently and let the rest
        # of the game run — play()/play_music() become no-ops.
        self.enabled = True
        try:
            pygame.mixer.init()
        except pygame.error:
            self.enabled = False
        self._sounds: dict[str, pygame.mixer.Sound] = {}
        self._current_music: str = ""
        self._battle_playlist: list[str] = []
        self._battle_last: str = ""
        self._in_battle_rotation: bool = False
        self.sfx_volume = 0.7
        self.music_volume = 0.5
        if self.enabled:
            try:
                pygame.mixer.music.set_endevent(MUSIC_END_EVENT)
            except pygame.error:
                pass

    # ------------------------------------------------------------------
    # Sound effects
    # ------------------------------------------------------------------

    def load_sound(self, key: str, path: str) -> None:
        if not self.enabled or not os.path.exists(path):
            return
        try:
            snd = pygame.mixer.Sound(path)
            snd.set_volume(self.sfx_volume)
            self._sounds[key] = snd
        except Exception:
            pass

    def play(self, key: str) -> None:
        if not self.enabled:
            return
        snd = self._sounds.get(key)
        if snd:
            try:
                snd.play()
            except pygame.error:
                pass

    def play_delayed(self, key: str, delay_ms: int) -> None:
        if not self.enabled:
            return
        snd = self._sounds.get(key)
        if not snd:
            return
        def _fire():
            try:
                snd.play()
            except pygame.error:
                pass
        t = threading.Timer(delay_ms / 1000.0, _fire)
        t.daemon = True
        t.start()

    # ------------------------------------------------------------------
    # Music
    # ------------------------------------------------------------------

    def play_music(self, path: str, loops: int = -1, fade_ms: int = 500) -> None:
        if not self.enabled or not os.path.exists(path):
            return
        if self._current_music == path:
            return
        try:
            pygame.mixer.music.load(path)
            pygame.mixer.music.set_volume(self.music_volume)
            pygame.mixer.music.play(loops, fade_ms=fade_ms)
            self._current_music = path
            self._in_battle_rotation = False
        except Exception:
            pass

    def stop_music(self, fade_ms: int = 300) -> None:
        if not self.enabled:
            return
        try:
            pygame.mixer.music.fadeout(fade_ms)
        except pygame.error:
            pass
        self._current_music = ""
        self._in_battle_rotation = False

    # ------------------------------------------------------------------
    # Battle music rotation
    # ------------------------------------------------------------------

    def set_battle_playlist(self, paths: list[str]) -> None:
        """Register the pool of battle-music tracks (filtered to existing files)."""
        self._battle_playlist = [p for p in paths if os.path.exists(p)]

    def play_battle_music(self) -> None:
        """Pick a random battle track (avoiding the immediately-previous one)
        and play it once. The main loop should call `advance_battle_music()`
        when MUSIC_END_EVENT fires to chain into the next track."""
        if not self.enabled or not self._battle_playlist:
            return
        choices = [p for p in self._battle_playlist if p != self._battle_last]
        if not choices:
            choices = list(self._battle_playlist)
        track = random.choice(choices)
        self._battle_last = track
        try:
            pygame.mixer.music.load(track)
            pygame.mixer.music.set_volume(self.music_volume)
            pygame.mixer.music.play(loops=0)
            self._current_music = track
            self._in_battle_rotation = True
        except Exception:
            pass

    def advance_battle_music(self) -> None:
        """Called by the main loop when the previous track finishes."""
        if self._in_battle_rotation:
            self.play_battle_music()


def _list_battle_tracks() -> list[str]:
    folder = "assets/music/battle"
    if not os.path.isdir(folder):
        return []
    out = []
    for fn in sorted(os.listdir(folder)):
        if fn.lower().endswith((".mp3", ".ogg", ".wav")):
            out.append(os.path.join(folder, fn))
    return out


def load_all_audio() -> AudioManager:
    """Create and populate the audio manager with all game sounds."""
    audio = AudioManager()

    sfx_map = {
        "shot_fire": "assets/sfx/shot_fire.ogg",
        "hit": "assets/sfx/hit.ogg",
        "miss": "assets/sfx/miss_splash.ogg",
        "ship_sunk": "assets/sfx/ship_sunk.ogg",
        "chest_reveal": "assets/sfx/chest_reveal.ogg",
        "chest_open": "assets/sfx/chest_open.ogg",
        "ui_click": "assets/sfx/ui_click.ogg",
        "ui_hover": "assets/sfx/ui_hover.ogg",
        "item_pickup": "assets/sfx/item_pickup.ogg",
        "gold_collect": "assets/sfx/gold_collect.ogg",
        "shop_buy": "assets/sfx/shop_buy.ogg",
        "shop_reroll": "assets/sfx/shop_reroll.ogg",
        "shield_absorb": "assets/sfx/shield_absorb.ogg",
        "napalm": "assets/sfx/napalm_spread.ogg",
        "victory": "assets/sfx/victory.ogg",
        "defeat": "assets/sfx/defeat.ogg",
        "siege_fire": "assets/sfx/siege_fire.wav",
        "siege_destroy": "assets/sfx/siege_destroy.wav",
        "repair": "assets/sfx/repair.wav",
        "warwolf": "assets/sfx/warwolf.wav",
        "cannon": "assets/sfx/cannon.mp3",
        "cannon2": "assets/sfx/cannon2.mp3",
        "cannon3": "assets/sfx/cannon3.mp3",
        "shrine": "assets/sfx/shrine2.wav",
        "shrine_alt": "assets/sfx/shrine3.wav",
        "whoosh": "assets/sfx/acceleration.wav",
        # Hit/miss variety pools (layered after a tile resolves).
        "hit_a": "assets/sfx/damage_hit.mp3",
        "hit_boom": "assets/sfx/damage_hit_boom.mp3",
        "hit_deep": "assets/sfx/damage_hit_deep_minor.mp3",
        "hit_huge": "assets/sfx/damage_hit_huge_explosion.mp3",
        "hit_tearing": "assets/sfx/damage_hit_ship_tearing.mp3",
        "splash_a": "assets/sfx/splash2.mp3",
        "splash_b": "assets/sfx/splash3.mp3",
        "splash_c": "assets/sfx/splash4.mp3",
        "splash_wilhelm": "assets/sfx/freesound_community-wilhelm-splash-14579.mp3",
        # Half-Life weapon firing samples — one per weapon for unique character.
        "fire_dbarrel": "assets/sfx/halflife1weapons/valve/sound/weapons/dbarrel1.wav",
        "fire_sbarrel": "assets/sfx/halflife1weapons/valve/sound/weapons/sbarrel1.wav",
        "fire_glauncher": "assets/sfx/halflife1weapons/valve/sound/weapons/glauncher.wav",
        "fire_glauncher2": "assets/sfx/halflife1weapons/valve/sound/weapons/glauncher2.wav",
        "fire_357_a": "assets/sfx/halflife1weapons/valve/sound/weapons/357_shot1.wav",
        "fire_357_b": "assets/sfx/halflife1weapons/valve/sound/weapons/357_shot2.wav",
        "fire_pistol_a": "assets/sfx/halflife1weapons/valve/sound/weapons/pl_gun1.wav",
        "fire_pistol_b": "assets/sfx/halflife1weapons/valve/sound/weapons/pl_gun2.wav",
        "fire_pistol_c": "assets/sfx/halflife1weapons/valve/sound/weapons/pl_gun3.wav",
        "fire_hks_a": "assets/sfx/halflife1weapons/valve/sound/weapons/hks1.wav",
        "fire_hks_b": "assets/sfx/halflife1weapons/valve/sound/weapons/hks2.wav",
        "fire_hks_c": "assets/sfx/halflife1weapons/valve/sound/weapons/hks3.wav",
        "fire_rocket_launch": "assets/sfx/halflife1weapons/valve/sound/weapons/rocketfire1.wav",
        "fire_rocket_impact": "assets/sfx/halflife1weapons/valve/sound/weapons/rocket1.wav",
        "fire_explode_a": "assets/sfx/halflife1weapons/valve/sound/weapons/explode3.wav",
        "fire_explode_b": "assets/sfx/halflife1weapons/valve/sound/weapons/explode4.wav",
        "fire_explode_c": "assets/sfx/halflife1weapons/valve/sound/weapons/explode5.wav",
        "fire_biggun": "assets/sfx/halflife1weapons/valve/sound/ambience/biggun1.wav",
        "fire_rifle": "assets/sfx/halflife1weapons/valve/sound/ambience/rifle1.wav",
        # Half-Life mechanical samples — used for powerups that "engage" hardware.
        "mech_cock": "assets/sfx/halflife1weapons/valve/sound/weapons/scock1.wav",
        "mech_clip_a": "assets/sfx/halflife1weapons/valve/sound/items/9mmclip1.wav",
        "mech_clip_b": "assets/sfx/halflife1weapons/valve/sound/items/9mmclip2.wav",
        "mech_reload_a": "assets/sfx/halflife1weapons/valve/sound/weapons/reload1.wav",
        "mech_reload_b": "assets/sfx/halflife1weapons/valve/sound/weapons/reload2.wav",
        "mech_reload_c": "assets/sfx/halflife1weapons/valve/sound/weapons/reload3.wav",
        "mech_clipinsert": "assets/sfx/halflife1weapons/valve/sound/items/clipinsert1.wav",
        "mech_cliprelease": "assets/sfx/halflife1weapons/valve/sound/items/cliprelease1.wav",
        "mech_pl_shell_a": "assets/sfx/halflife1weapons/valve/sound/player/pl_shell1.wav",
        "mech_pl_shell_b": "assets/sfx/halflife1weapons/valve/sound/player/pl_shell2.wav",
        "mech_pl_shell_c": "assets/sfx/halflife1weapons/valve/sound/player/pl_shell3.wav",
    }
    for key, path in sfx_map.items():
        audio.load_sound(key, path)

    audio.set_battle_playlist(_list_battle_tracks())

    return audio
