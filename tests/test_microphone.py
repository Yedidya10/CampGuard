"""Integration tests for USB microphone audio input."""

import pytest
import numpy as np
import sounddevice as sd


pytestmark = [pytest.mark.hardware, pytest.mark.microphone]

SAMPLE_RATE = 44100
RECORD_DURATION = 1  # seconds
CHANNELS = 1


class TestMicrophoneDetection:
    """Verify a USB microphone is detected by the system."""

    def test_audio_devices_enumerated(self):
        """sounddevice should enumerate at least one audio device."""
        devices = sd.query_devices()
        assert len(devices) > 0, "No audio devices found on system"

    def test_input_device_exists(self, input_audio_device):
        """At least one audio input device should be available."""
        assert input_audio_device["max_input_channels"] > 0

    def test_input_device_has_name(self, input_audio_device):
        """The input device should have a non-empty name."""
        assert len(input_audio_device["name"].strip()) > 0

    def test_input_device_has_sample_rate(self, input_audio_device):
        """The input device should report a default sample rate."""
        assert input_audio_device["default_samplerate"] > 0


class TestMicrophoneRecording:
    """Verify the microphone can record audio data."""

    def test_record_returns_array(self, usb_mic_device):
        """Recording should return a numpy array."""
        device_idx = usb_mic_device["index"] if "index" in usb_mic_device else None
        # Find device index from the devices list
        devices = sd.query_devices()
        for i, d in enumerate(devices):
            if d["name"] == usb_mic_device["name"]:
                device_idx = i
                break

        recording = sd.rec(
            int(RECORD_DURATION * SAMPLE_RATE),
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            device=device_idx,
            dtype="float32",
        )
        sd.wait()
        assert isinstance(recording, np.ndarray)

    def test_record_correct_shape(self, usb_mic_device):
        """Recorded array should have the expected shape (samples x channels)."""
        devices = sd.query_devices()
        device_idx = next(
            i for i, d in enumerate(devices) if d["name"] == usb_mic_device["name"]
        )
        expected_samples = int(RECORD_DURATION * SAMPLE_RATE)

        recording = sd.rec(
            expected_samples,
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            device=device_idx,
            dtype="float32",
        )
        sd.wait()
        assert recording.shape == (expected_samples, CHANNELS), (
            f"Unexpected shape: {recording.shape}, expected ({expected_samples}, {CHANNELS})"
        )

    def test_record_not_all_zeros(self, usb_mic_device):
        """Recorded audio should not be completely silent (all zeros = broken mic)."""
        devices = sd.query_devices()
        device_idx = next(
            i for i, d in enumerate(devices) if d["name"] == usb_mic_device["name"]
        )

        recording = sd.rec(
            int(RECORD_DURATION * SAMPLE_RATE),
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            device=device_idx,
            dtype="float32",
        )
        sd.wait()
        assert not np.all(recording == 0), (
            "Recording is completely silent (all zeros). "
            "Check microphone connection and ALSA configuration."
        )


class TestMicrophoneAudioLevel:
    """Verify meaningful audio levels from the microphone."""

    def test_rms_above_noise_floor(self, usb_mic_device):
        """RMS audio level should be above absolute zero (mic is capturing something)."""
        devices = sd.query_devices()
        device_idx = next(
            i for i, d in enumerate(devices) if d["name"] == usb_mic_device["name"]
        )

        recording = sd.rec(
            int(RECORD_DURATION * SAMPLE_RATE),
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            device=device_idx,
            dtype="float32",
        )
        sd.wait()
        rms = np.sqrt(np.mean(recording ** 2))
        assert rms > 0, "RMS level is exactly 0 — microphone may be disconnected"

    def test_peak_level_below_clipping(self, usb_mic_device):
        """Peak audio level should not be at clipping threshold (1.0 for float32)."""
        devices = sd.query_devices()
        device_idx = next(
            i for i, d in enumerate(devices) if d["name"] == usb_mic_device["name"]
        )

        recording = sd.rec(
            int(RECORD_DURATION * SAMPLE_RATE),
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            device=device_idx,
            dtype="float32",
        )
        sd.wait()
        peak = np.max(np.abs(recording))
        assert peak < 1.0, (
            f"Peak level is {peak:.4f} (clipping). "
            "Reduce microphone gain or check for hardware issues."
        )


class TestMicrophoneSampleRate:
    """Verify sample rate compatibility."""

    def test_supports_44100(self, usb_mic_device):
        """Device should support 44100 Hz sample rate."""
        devices = sd.query_devices()
        device_idx = next(
            i for i, d in enumerate(devices) if d["name"] == usb_mic_device["name"]
        )
        try:
            sd.check_input_settings(device=device_idx, samplerate=44100, channels=1)
        except sd.PortAudioError:
            pytest.fail("Device does not support 44100 Hz sample rate")

    def test_supports_48000(self, usb_mic_device):
        """Device should support 48000 Hz sample rate."""
        devices = sd.query_devices()
        device_idx = next(
            i for i, d in enumerate(devices) if d["name"] == usb_mic_device["name"]
        )
        try:
            sd.check_input_settings(device=device_idx, samplerate=48000, channels=1)
        except sd.PortAudioError:
            pytest.skip("Device does not support 48000 Hz (not critical)")
