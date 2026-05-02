"""Audio manager — sound effects and music for Clankship."""

from __future__ import annotations

import os
import pygame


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
        self.sfx_volume = 0.7
        self.music_volume = 0.5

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
            pass  # silently skip missing/broken audio

    def play(self, key: str) -> None:
        if not self.enabled:
            return
        snd = self._sounds.get(key)
        if snd:
            try:
                snd.play()
            except pygame.error:
                pass

    # ------------------------------------------------------------------
    # Music
    # ------------------------------------------------------------------

    def play_music(self, path: str, loops: int = -1, fade_ms: int = 500) -> None:
        if not self.enabled or not os.path.exists(path):
            return
        if self._current_music == path:
            return  # already playing
        try:
            pygame.mixer.music.load(path)
            pygame.mixer.music.set_volume(self.music_volume)
            pygame.mixer.music.play(loops, fade_ms=fade_ms)
            self._current_music = path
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
    }
    for key, path in sfx_map.items():
        audio.load_sound(key, path)

    return audio
