import os
import pytest
import serial
import sounddevice as sd

# LD2410 UART configuration
LD2410_BAUD_RATE = 256000
LD2410_SERIAL_PORTS = ["/dev/ttyAMA0", "/dev/serial0"]


def _find_serial_port():
    """Find the first available serial port for the LD2410."""
    for port in LD2410_SERIAL_PORTS:
        if os.path.exists(port):
            return port
    return None


@pytest.fixture
def serial_port_path():
    """Return the path to an available UART serial port, or skip."""
    port = _find_serial_port()
    if port is None:
        pytest.skip("No UART serial port found (tried: {})".format(", ".join(LD2410_SERIAL_PORTS)))
    return port


@pytest.fixture
def serial_connection(serial_port_path):
    """Open and yield a serial connection to the LD2410, then close it."""
    conn = serial.Serial(serial_port_path, LD2410_BAUD_RATE, timeout=3)
    yield conn
    conn.close()


@pytest.fixture
def input_audio_device():
    """Return info about the first available audio input device, or skip."""
    devices = sd.query_devices()
    for dev in devices:
        if dev["max_input_channels"] > 0:
            return dev
    pytest.skip("No audio input device found")


@pytest.fixture
def usb_mic_device():
    """Return info about a USB microphone specifically, or skip."""
    devices = sd.query_devices()
    for dev in devices:
        if dev["max_input_channels"] > 0 and "usb" in dev["name"].lower():
            return dev
    # Fallback: return any input device
    for dev in devices:
        if dev["max_input_channels"] > 0:
            return dev
    pytest.skip("No USB microphone found")
