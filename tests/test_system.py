"""System readiness test — verify all sensor interfaces are accessible simultaneously."""

import os
import subprocess

import pytest
import sounddevice as sd

LD2410_SERIAL_PORTS = ["/dev/ttyAMA0", "/dev/serial0"]
ALARM_WAV_PATH = os.path.join(os.path.dirname(__file__), "..", "hub", "alarm.wav")

try:
    from bleak import BleakScanner
    from bleak.exc import BleakBluetoothNotAvailableError
    BLEAK_AVAILABLE = True
except ImportError:
    BLEAK_AVAILABLE = False
    BleakBluetoothNotAvailableError = None


pytestmark = pytest.mark.hardware


class TestSystemReadiness:
    """Single composite check that all 3 sensor interfaces are reachable."""

    def test_all_interfaces_available(self):
        """UART, audio input, and BLE adapter should all be accessible."""
        errors = []

        # 1. Check UART port for LD2410
        uart_found = any(os.path.exists(p) for p in LD2410_SERIAL_PORTS)
        if not uart_found:
            errors.append(
                f"UART: No serial port found (checked {', '.join(LD2410_SERIAL_PORTS)})"
            )

        # 2. Check audio input device
        try:
            devices = sd.query_devices()
            has_input = any(d["max_input_channels"] > 0 for d in devices)
            if not has_input:
                errors.append("AUDIO: No input device with max_input_channels > 0")
        except Exception as e:
            errors.append(f"AUDIO: Failed to query devices — {e}")

        # 3. Check speaker / audio output
        try:
            result = subprocess.run(
                ["aplay", "-l"], capture_output=True, text=True, timeout=5
            )
            if "Headphones" not in result.stdout:
                errors.append("SPEAKER: bcm2835 Headphones card not found in aplay -l")
        except Exception as e:
            errors.append(f"SPEAKER: Failed to query playback devices — {e}")

        if not os.path.isfile(ALARM_WAV_PATH):
            errors.append(f"SPEAKER: alarm.wav not found at {ALARM_WAV_PATH}")

        # 4. Check BLE adapter
        if not BLEAK_AVAILABLE:
            errors.append("BLE: bleak library not installed")
        else:
            import asyncio

            async def _check_ble():
                try:
                    await BleakScanner.discover(timeout=3)
                    return True
                except BleakBluetoothNotAvailableError:
                    return "Bluetooth adapter powered off — run: sudo hciconfig hci0 up"
                except Exception as e:
                    return str(e)

            loop = asyncio.new_event_loop()
            try:
                result = loop.run_until_complete(_check_ble())
            finally:
                loop.close()

            if result is not True:
                errors.append(f"BLE: Scan failed — {result}")

        assert len(errors) == 0, (
            "System readiness check failed:\n" + "\n".join(f"  - {e}" for e in errors)
        )
