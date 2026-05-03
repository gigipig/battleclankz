"""Audio manager — sound effects and music for Clankship."""

from __future__ import annotations

import os
import random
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
        # Newly imported from assets/newsounds.
        "cannon": "assets/sfx/cannon.mp3",
        "cannon2": "assets/sfx/cannon2.mp3",
        "cannon3": "assets/sfx/cannon3.mp3",
        "shrine": "assets/sfx/shrine2.wav",
        "shrine_alt": "assets/sfx/shrine3.wav",
        "whoosh": "assets/sfx/acceleration.wav",
    }
    for key, path in sfx_map.items():
        audio.load_sound(key, path)

    audio.set_battle_playlist(_list_battle_tracks())

    return audio
