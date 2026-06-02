"""
Speaker — Audio Playback Service
==================================
Non-blocking WAV playback via pygame.mixer with volume control.

Usage:
    speaker = Speaker()
    speaker.start()
    speaker.play("hub/audio/sounds/sleep/snore_01.wav", volume=0.4)
    speaker.set_volume(0.8)
    speaker.stop_playback()
    speaker.stop()
"""

import os
import threading
import logging
import queue
from typing import Optional

logger = logging.getLogger(__name__)

try:
    from pygame import mixer as _mixer
    _HAS_MIXER = True
except ImportError:
    _HAS_MIXER = False
    logger.warning("pygame.mixer not available — Speaker will run in stub mode")


class Speaker:
    """Non-blocking audio playback via pygame.mixer."""

    def __init__(self, sample_rate: int = 44_100):
        self._sr = sample_rate
        self._volume = 0.5
        self._initialized = False
        self._play_queue: queue.Queue = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._running = False

    def start(self):
        """Initialize mixer and start playback worker."""
        self._running = True

        if not _HAS_MIXER:
            logger.info("Speaker stub: start (no pygame)")
            return

        try:
            _mixer.init(frequency=self._sr)
            self._initialized = True
            logger.info("Speaker initialized at %d Hz", self._sr)
        except Exception as e:
            logger.error("Speaker init failed: %s", e)
            return

        self._worker = threading.Thread(target=self._playback_loop, daemon=True, name="speaker")
        self._worker.start()

    def stop(self):
        """Stop playback and shut down mixer."""
        self._running = False
        self._play_queue.put(None)  # sentinel to unblock worker
        if self._worker:
            self._worker.join(timeout=2)
        if self._initialized:
            _mixer.quit()
            self._initialized = False
        logger.info("Speaker stopped")

    def play(self, wav_path: str, volume: Optional[float] = None):
        """Queue a WAV file for playback.

        Args:
            wav_path: Path to .wav file.
            volume: Playback volume 0.0-1.0. None = use current default.
        """
        if not os.path.isfile(wav_path):
            logger.warning("Sound file not found: %s", wav_path)
            return
        self._play_queue.put((wav_path, volume))

    def play_blocking(self, wav_path: str, volume: Optional[float] = None):
        """Play a WAV file and wait for it to finish."""
        if not self._initialized:
            return
        vol = volume if volume is not None else self._volume
        try:
            sound = _mixer.Sound(wav_path)
            sound.set_volume(vol)
            channel = sound.play()
            if channel:
                while channel.get_busy():
                    pass
        except Exception as e:
            logger.error("Playback error: %s", e)

    def stop_playback(self):
        """Stop any currently playing audio immediately."""
        if self._initialized:
            _mixer.stop()

    def set_volume(self, volume: float):
        """Set default playback volume (0.0 – 1.0)."""
        self._volume = max(0.0, min(1.0, volume))

    @property
    def is_playing(self) -> bool:
        if not self._initialized:
            return False
        return _mixer.get_busy()

    def _playback_loop(self):
        while self._running:
            try:
                item = self._play_queue.get(timeout=1)
            except queue.Empty:
                continue

            if item is None:
                break

            wav_path, volume = item
            vol = volume if volume is not None else self._volume

            try:
                sound = _mixer.Sound(wav_path)
                sound.set_volume(vol)
                sound.play()
                logger.debug("Playing: %s (vol=%.2f)", wav_path, vol)
            except Exception as e:
                logger.error("Playback error (%s): %s", wav_path, e)
