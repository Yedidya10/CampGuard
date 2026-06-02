"""Integration tests for speaker audio output (3.5mm headphone jack)."""

import os
import subprocess

import pytest

ALARM_WAV_PATH = os.path.join(os.path.dirname(__file__), "..", "hub", "alarm.wav")
HEADPHONE_CARD = "Headphones"

pytestmark = [pytest.mark.hardware, pytest.mark.speaker]


def _get_playback_devices():
    """Return the raw output of 'aplay -l'."""
    result = subprocess.run(
        ["aplay", "-l"], capture_output=True, text=True, timeout=5
    )
    return result.stdout


def _get_card_number(card_name):
    """Find ALSA card number by name substring."""
    output = _get_playback_devices()
    for line in output.splitlines():
        if line.startswith("card") and card_name in line:
            return line.split(":")[0].replace("card ", "").strip()
    return None


class TestSpeakerDetection:
    """Verify the audio output device (3.5mm jack) is available."""

    def test_playback_devices_listed(self):
        """aplay should list at least one playback device."""
        output = _get_playback_devices()
        assert "card" in output.lower(), (
            "No playback devices found. Check ALSA configuration."
        )

    def test_headphone_jack_present(self):
        """The bcm2835 Headphones card (3.5mm jack) should be available."""
        output = _get_playback_devices()
        assert HEADPHONE_CARD in output, (
            f"'{HEADPHONE_CARD}' not found in playback devices. "
            "The 3.5mm audio jack may be disabled."
        )

    def test_headphone_card_has_subdevices(self):
        """The headphone card should have available subdevices."""
        output = _get_playback_devices()
        in_headphone_section = False
        for line in output.splitlines():
            if HEADPHONE_CARD in line:
                in_headphone_section = True
            elif in_headphone_section and "Subdevice" in line:
                # e.g. "  Subdevices: 8/8" — at least one available
                return
            elif in_headphone_section and line.startswith("card"):
                break
        pytest.fail("No subdevices found for the Headphones card")


class TestAlarmSoundFile:
    """Verify the alarm.wav file exists and is valid."""

    def test_alarm_file_exists(self):
        """hub/alarm.wav should exist."""
        assert os.path.isfile(ALARM_WAV_PATH), (
            f"Alarm file not found at {ALARM_WAV_PATH}"
        )

    def test_alarm_file_not_empty(self):
        """alarm.wav should not be an empty file."""
        assert os.path.getsize(ALARM_WAV_PATH) > 0, "alarm.wav is empty (0 bytes)"

    def test_alarm_file_is_valid_wav(self):
        """alarm.wav should have a valid WAV header (RIFF...WAVE)."""
        with open(ALARM_WAV_PATH, "rb") as f:
            header = f.read(12)
        assert header[:4] == b"RIFF", "File does not start with RIFF header"
        assert header[8:12] == b"WAVE", "File is not a valid WAV (missing WAVE marker)"

    def test_alarm_file_readable_by_aplay(self):
        """aplay --dump-hw-params should accept the WAV file without errors."""
        result = subprocess.run(
            ["aplay", "--dump-hw-params", "-d", "0", ALARM_WAV_PATH],
            capture_output=True, text=True, timeout=5
        )
        # aplay prints hw params to stderr even on success, so check it didn't
        # report a format error
        combined = result.stdout + result.stderr
        assert "Invalid" not in combined and "can't play" not in combined.lower(), (
            f"aplay cannot parse alarm.wav: {combined}"
        )


class TestSpeakerPlayback:
    """Verify audio can actually be played through the speaker."""

    def test_play_short_tone_via_speaker_test(self):
        """speaker-test should produce output without errors on the headphone card."""
        card_num = _get_card_number(HEADPHONE_CARD)
        if card_num is None:
            pytest.skip("Headphones card not found")

        result = subprocess.run(
            ["speaker-test", "-D", f"hw:{card_num},0", "-c", "1",
             "-t", "sine", "-f", "440", "-l", "1", "-p", "1"],
            capture_output=True, text=True, timeout=10
        )
        assert result.returncode == 0, (
            f"speaker-test failed (exit {result.returncode}): {result.stderr}"
        )

    def test_play_alarm_wav(self):
        """Playing alarm.wav via aplay on the headphone jack should succeed."""
        card_num = _get_card_number(HEADPHONE_CARD)
        if card_num is None:
            pytest.skip("Headphones card not found")

        if not os.path.isfile(ALARM_WAV_PATH):
            pytest.skip("alarm.wav not found")

        result = subprocess.run(
            ["aplay", "-D", f"hw:{card_num},0", "-d", "2", ALARM_WAV_PATH],
            capture_output=True, text=True, timeout=10
        )
        assert result.returncode == 0, (
            f"aplay failed (exit {result.returncode}): {result.stderr}"
        )

    def test_pygame_mixer_init(self):
        """pygame.mixer should initialize without errors (used by hub code)."""
        try:
            from pygame import mixer
        except ImportError:
            pytest.skip("pygame not installed")

        mixer.init()
        assert mixer.get_init() is not None, "pygame mixer failed to initialize"
        mixer.quit()

    def test_pygame_load_alarm(self):
        """pygame.mixer should load alarm.wav without errors."""
        try:
            from pygame import mixer
        except ImportError:
            pytest.skip("pygame not installed")

        if not os.path.isfile(ALARM_WAV_PATH):
            pytest.skip("alarm.wav not found")

        mixer.init()
        try:
            sound = mixer.Sound(ALARM_WAV_PATH)
            assert sound.get_length() > 0, "alarm.wav has 0 duration"
        finally:
            mixer.quit()
