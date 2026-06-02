"""
Ghost Presence — Camping Audio Deterrence Engine
==================================================
Plays realistic "occupied tent" sounds through the speaker to deter
intruders. Only uses camping-appropriate human sounds:
snoring, coughing, yawning, throat clearing, movement, "Who's there?!"

Escalation levels:
  1 — Passive sleep: snoring, heavy breathing
  2 — Light sleep: coughing, throat clearing, bed shifting
  3 — Waking up: yawning, stretching, sleepy mumble
  4 — Alert vocal: "מי שם?!" / "Who's there?!", aggressive sounds

Usage:
    engine = DeterrenceEngine(speaker)
    engine.start()
    engine.set_level(2)
    engine.escalate()     # 2 → 3
    engine.stop()
"""

import os
import time
import random
import logging
import threading
from typing import Optional, List
from datetime import datetime

logger = logging.getLogger(__name__)


class DeterrenceEngine:
    """Graduated audio deterrence with randomized camping sounds."""

    def __init__(self, speaker, sounds_dir: str = None, levels_config: dict = None):
        """
        Args:
            speaker: Speaker instance with .play(path, volume) method.
            sounds_dir: Base directory containing sound subdirectories.
            levels_config: Dict of level → config (from hub.config.DETERRENCE_LEVELS).
        """
        from hub.config import SOUNDS_DIR, DETERRENCE_LEVELS
        self._speaker = speaker
        self._sounds_dir = sounds_dir or SOUNDS_DIR
        self._levels = levels_config or DETERRENCE_LEVELS

        self._current_level = 0  # 0 = off
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

        # Cache discovered sound files per level
        self._sound_cache: dict = {}

    def start(self):
        """Start the deterrence playback loop."""
        self._running = True
        self._thread = threading.Thread(target=self._playback_loop, daemon=True, name="deterrence")
        self._thread.start()
        logger.info("DeterrenceEngine started")

    def stop(self):
        """Stop deterrence and any playing audio."""
        self._running = False
        self._current_level = 0
        self._speaker.stop_playback()
        if self._thread:
            self._thread.join(timeout=3)
        logger.info("DeterrenceEngine stopped")

    def set_level(self, level: int):
        """Set the deterrence escalation level (1-4, or 0 to silence)."""
        with self._lock:
            old = self._current_level
            self._current_level = max(0, min(level, max(self._levels.keys())))
            if old != self._current_level:
                logger.info("Deterrence level: %d → %d", old, self._current_level)

    def escalate(self):
        """Increase deterrence level by 1."""
        with self._lock:
            max_level = max(self._levels.keys())
            if self._current_level < max_level:
                self._current_level += 1
                logger.info("Deterrence escalated to level %d", self._current_level)

    def de_escalate(self):
        """Decrease deterrence level by 1."""
        with self._lock:
            if self._current_level > 0:
                self._current_level -= 1
                logger.info("Deterrence de-escalated to level %d", self._current_level)

    @property
    def current_level(self) -> int:
        with self._lock:
            return self._current_level

    def get_baseline_level(self) -> int:
        """Get the appropriate baseline deterrence level for the current time."""
        from hub.config import (NIGHT_HOURS, EVENING_HOURS, MORNING_HOURS,
                                BASELINE_LEVEL_NIGHT, BASELINE_LEVEL_EVENING,
                                BASELINE_LEVEL_MORNING)
        hour = datetime.now().hour

        night_start, night_end = NIGHT_HOURS
        if night_start <= hour or hour < night_end:
            return BASELINE_LEVEL_NIGHT

        eve_start, eve_end = EVENING_HOURS
        if eve_start <= hour < eve_end:
            return BASELINE_LEVEL_EVENING

        morn_start, morn_end = MORNING_HOURS
        if morn_start <= hour < morn_end:
            return BASELINE_LEVEL_MORNING

        return 0  # Daytime — no baseline deterrence

    # ─── Internal ────────────────────────────────────────────────────────

    def _get_sounds(self, level: int) -> List[str]:
        """Get list of WAV files for a given level, with caching."""
        if level in self._sound_cache:
            return self._sound_cache[level]

        config = self._levels.get(level)
        if not config:
            return []

        subdir = os.path.join(self._sounds_dir, config["sounds_subdir"])
        if not os.path.isdir(subdir):
            logger.warning("Sound directory not found: %s", subdir)
            return []

        files = [
            os.path.join(subdir, f)
            for f in os.listdir(subdir)
            if f.lower().endswith(".wav")
        ]
        self._sound_cache[level] = files
        logger.debug("Cached %d sounds for level %d (%s)", len(files), level, subdir)
        return files

    def _playback_loop(self):
        """Main loop: play random sounds at configured intervals."""
        while self._running:
            with self._lock:
                level = self._current_level

            if level == 0:
                time.sleep(1)
                continue

            config = self._levels.get(level)
            if not config:
                time.sleep(1)
                continue

            sounds = self._get_sounds(level)
            if not sounds:
                logger.debug("No sounds available for level %d", level)
                time.sleep(5)
                continue

            # Random silence gap
            if random.random() < config.get("silence_chance", 0):
                silence_min, silence_max = config.get("silence_range", (10, 30))
                silence = random.uniform(silence_min, silence_max)
                logger.debug("Silence gap: %.1fs", silence)
                self._interruptible_sleep(silence)
                continue

            # Pick and play a random sound
            sound_file = random.choice(sounds)
            volume = config["volume"] * random.uniform(0.9, 1.1)  # ±10% variation
            volume = max(0.0, min(1.0, volume))

            logger.debug("Playing L%d: %s (vol=%.2f)", level, os.path.basename(sound_file), volume)
            self._speaker.play(sound_file, volume=volume)

            # Wait for interval before next sound
            interval_min, interval_max = config.get("interval_range", (5, 15))
            interval = random.uniform(interval_min, interval_max)
            self._interruptible_sleep(interval)

    def _interruptible_sleep(self, duration: float):
        """Sleep that can be interrupted by stop()."""
        end = time.monotonic() + duration
        while self._running and time.monotonic() < end:
            time.sleep(min(0.5, end - time.monotonic()))
