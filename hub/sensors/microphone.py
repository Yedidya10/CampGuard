"""
USB Microphone — Audio Capture Service
========================================
Continuous 16 kHz mono recording with a circular buffer.
Provides on-demand 960 ms frames for YAMNet inference.

Usage:
    mic = Microphone()
    mic.start()
    frame = mic.get_frame()   # numpy array, shape (15360,)
    rms = mic.get_rms()
    mic.stop()
"""

import threading
import logging
from collections import deque

import numpy as np

logger = logging.getLogger(__name__)

try:
    import sounddevice as sd
    _HAS_SD = True
except ImportError:
    _HAS_SD = False
    logger.warning("sounddevice not available — Microphone will run in stub mode")


class Microphone:
    """Continuous audio capture with circular buffer."""

    def __init__(self, sample_rate: int = 16_000, channels: int = 1,
                 buffer_seconds: int = 30, frame_duration: float = 0.96,
                 device: int = None):
        self._sr = sample_rate
        self._channels = channels
        self._frame_samples = int(sample_rate * frame_duration)
        self._buffer_samples = sample_rate * buffer_seconds
        self._device = device

        # Circular buffer: stores flat float32 samples
        self._buffer = np.zeros(self._buffer_samples, dtype=np.float32)
        self._write_pos = 0
        self._lock = threading.Lock()
        self._stream = None
        self._running = False

    def start(self):
        """Start audio capture stream."""
        if not _HAS_SD:
            logger.info("Microphone stub: start (no sounddevice)")
            self._running = True
            return

        self._running = True
        self._stream = sd.InputStream(
            samplerate=self._sr,
            channels=self._channels,
            dtype="float32",
            blocksize=1024,
            device=self._device,
            callback=self._audio_callback,
        )
        self._stream.start()
        logger.info("Microphone started: %d Hz, %d ch, device=%s",
                     self._sr, self._channels, self._device or "default")

    def stop(self):
        """Stop audio capture."""
        self._running = False
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        logger.info("Microphone stopped")

    def get_frame(self) -> np.ndarray:
        """Return the most recent 960 ms frame as float32 array.

        Returns:
            numpy array of shape (frame_samples,), dtype float32, values in [-1, 1].
        """
        with self._lock:
            end = self._write_pos
            start = end - self._frame_samples
            if start >= 0:
                return self._buffer[start:end].copy()
            else:
                # Wrap around
                return np.concatenate([
                    self._buffer[start:],
                    self._buffer[:end],
                ]).copy()

    def get_rms(self) -> float:
        """Return RMS energy of the most recent frame."""
        frame = self.get_frame()
        return float(np.sqrt(np.mean(frame ** 2)))

    def _audio_callback(self, indata, frames, time_info, status):
        """sounddevice callback — runs on audio thread."""
        if status:
            logger.debug("Audio status: %s", status)
        if not self._running:
            return

        # Flatten to mono if needed
        samples = indata[:, 0] if indata.ndim > 1 else indata.flatten()

        with self._lock:
            n = len(samples)
            end = self._write_pos + n
            if end <= self._buffer_samples:
                self._buffer[self._write_pos:end] = samples
            else:
                first = self._buffer_samples - self._write_pos
                self._buffer[self._write_pos:] = samples[:first]
                self._buffer[:n - first] = samples[first:]
            self._write_pos = end % self._buffer_samples
