"""Integration tests for LD2410 mmWave presence sensor over UART."""

import os
import time

import pytest
import serial

# LD2410 UART configuration (must match conftest.py)
LD2410_BAUD_RATE = 256000
LD2410_SERIAL_PORTS = ["/dev/ttyAMA0", "/dev/serial0"]

# LD2410 data frame markers
DATA_FRAME_HEADER = bytes([0xF4, 0xF3, 0xF2, 0xF1])
DATA_FRAME_TAIL = bytes([0xF8, 0xF7, 0xF6, 0xF5])

# LD2410 target states
TARGET_STATE_NONE = 0x00
TARGET_STATE_MOVING = 0x01
TARGET_STATE_STATIONARY = 0x02
TARGET_STATE_BOTH = 0x03


pytestmark = [pytest.mark.hardware, pytest.mark.ld2410]


class TestLD2410PortAvailability:
    """Verify the UART port exists and is accessible."""

    def test_serial_port_exists(self, serial_port_path):
        """At least one known serial port path should exist on the system."""
        assert os.path.exists(serial_port_path), (
            f"Serial port {serial_port_path} does not exist"
        )

    def test_serial_port_readable(self, serial_port_path):
        """The serial port should be readable by the current user."""
        assert os.access(serial_port_path, os.R_OK), (
            f"No read permission on {serial_port_path}. "
            "Add user to 'dialout' group: sudo usermod -aG dialout $USER"
        )


class TestLD2410SerialConnection:
    """Verify serial connection can be established at the correct baud rate."""

    def test_open_connection(self, serial_port_path):
        """Opening a serial connection at 256000 baud should succeed."""
        conn = serial.Serial(serial_port_path, LD2410_BAUD_RATE, timeout=2)
        assert conn.is_open
        conn.close()

    def test_baud_rate(self, serial_connection):
        """The connection should be configured at 256000 baud."""
        assert serial_connection.baudrate == LD2410_BAUD_RATE

    def test_connection_closes_cleanly(self, serial_port_path):
        """Opening and closing a connection should not raise."""
        conn = serial.Serial(serial_port_path, LD2410_BAUD_RATE, timeout=2)
        conn.close()
        assert not conn.is_open


class TestLD2410DataReception:
    """Verify raw data is received from the LD2410 sensor."""

    def test_receives_bytes(self, serial_connection):
        """The sensor should transmit data within 3 seconds."""
        serial_connection.reset_input_buffer()
        data = serial_connection.read(256)
        assert len(data) > 0, "No data received from LD2410 within timeout"

    def test_continuous_data_flow(self, serial_connection):
        """Multiple consecutive reads should all return data (sensor streams continuously)."""
        serial_connection.reset_input_buffer()
        for i in range(3):
            chunk = serial_connection.read(128)
            assert len(chunk) > 0, f"Read #{i+1}: no data received"
            time.sleep(0.1)


class TestLD2410FrameStructure:
    """Verify received data contains valid LD2410 frame structure."""

    def _read_buffer(self, conn, size=1024, duration=2):
        """Read data from sensor for a given duration."""
        conn.reset_input_buffer()
        time.sleep(duration)
        bytes_waiting = conn.in_waiting
        return conn.read(max(bytes_waiting, size))

    def test_contains_data_frame_header(self, serial_connection):
        """Raw data should contain the LD2410 data frame header (F4 F3 F2 F1)."""
        data = self._read_buffer(serial_connection)
        assert DATA_FRAME_HEADER in data, (
            "Data frame header (F4 F3 F2 F1) not found in received data. "
            f"Received {len(data)} bytes: {data[:64].hex()}"
        )

    def test_contains_data_frame_tail(self, serial_connection):
        """Raw data should contain the LD2410 data frame tail (F8 F7 F6 F5)."""
        data = self._read_buffer(serial_connection)
        assert DATA_FRAME_TAIL in data, (
            "Data frame tail (F8 F7 F6 F5) not found in received data. "
            f"Received {len(data)} bytes: {data[:64].hex()}"
        )

    def test_complete_frame_extractable(self, serial_connection):
        """Should be able to extract at least one complete frame (header...tail)."""
        data = self._read_buffer(serial_connection, size=2048, duration=3)
        header_idx = data.find(DATA_FRAME_HEADER)
        if header_idx == -1:
            pytest.fail("No frame header found in data")
        tail_idx = data.find(DATA_FRAME_TAIL, header_idx + 4)
        if tail_idx == -1:
            pytest.fail("No frame tail found after header")

        frame = data[header_idx:tail_idx + 4]
        # Minimum frame: 4 (header) + 2 (length) + 1 (type) + 1 (head) + ... + 4 (tail)
        assert len(frame) >= 12, f"Frame too short ({len(frame)} bytes)"


class TestLD2410PresenceDetection:
    """Parse LD2410 data frames and validate presence/distance values."""

    def _extract_first_data_frame(self, conn):
        """Read and extract the first complete data frame from the sensor."""
        conn.reset_input_buffer()
        time.sleep(2)
        bytes_waiting = conn.in_waiting
        data = conn.read(max(bytes_waiting, 2048))

        header_idx = data.find(DATA_FRAME_HEADER)
        if header_idx == -1:
            pytest.fail("No data frame header found")

        tail_idx = data.find(DATA_FRAME_TAIL, header_idx + 4)
        if tail_idx == -1:
            pytest.fail("No data frame tail found after header")

        return data[header_idx:tail_idx + 4]

    def test_target_state_valid(self, serial_connection):
        """Target state byte should be one of: none, moving, stationary, or both."""
        frame = self._extract_first_data_frame(serial_connection)
        # Frame layout: [header(4)] [length(2)] [type(1)] [head(1)] [target_state(1)] ...
        if len(frame) < 9:
            pytest.skip("Frame too short to extract target state")

        target_state = frame[8]
        valid_states = {TARGET_STATE_NONE, TARGET_STATE_MOVING,
                        TARGET_STATE_STATIONARY, TARGET_STATE_BOTH}
        assert target_state in valid_states, (
            f"Invalid target state: 0x{target_state:02X}. "
            f"Expected one of: {', '.join(f'0x{s:02X}' for s in valid_states)}"
        )

    def test_moving_target_distance_in_range(self, serial_connection):
        """Moving target distance should be 0-600 cm."""
        frame = self._extract_first_data_frame(serial_connection)
        if len(frame) < 11:
            pytest.skip("Frame too short to extract moving distance")

        # Moving target distance: bytes 9-10 (little-endian, in cm)
        distance = int.from_bytes(frame[9:11], byteorder="little")
        assert 0 <= distance <= 600, (
            f"Moving target distance out of range: {distance} cm (expected 0-600)"
        )

    def test_stationary_target_distance_in_range(self, serial_connection):
        """Stationary target distance should be 0-600 cm."""
        frame = self._extract_first_data_frame(serial_connection)
        if len(frame) < 16:
            pytest.skip("Frame too short to extract stationary distance")

        # Stationary target distance: bytes 12-13 (little-endian, in cm)
        distance = int.from_bytes(frame[12:14], byteorder="little")
        assert 0 <= distance <= 600, (
            f"Stationary target distance out of range: {distance} cm (expected 0-600)"
        )
