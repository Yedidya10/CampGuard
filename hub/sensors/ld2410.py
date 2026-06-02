"""
LD2410 mmWave Sensor — UART Driver
====================================
Continuous-read driver extracted from tools/ld2410_monitor.py.
Provides parsed target data and gate configuration commands.

Usage:
    sensor = LD2410("/dev/ttyAMA0")
    sensor.start()
    target = sensor.get_target()
    print(target)
    sensor.stop()
"""

import os
import time
import threading
import logging
from dataclasses import dataclass, field
from typing import Optional

import serial

logger = logging.getLogger(__name__)

# ─── Protocol Constants (from LD2410 datasheet) ─────────────────────────────

BAUD_RATE = 256_000

DATA_HEADER = bytes([0xF4, 0xF3, 0xF2, 0xF1])
DATA_TAIL   = bytes([0xF8, 0xF7, 0xF6, 0xF5])
CMD_HEADER  = bytes([0xFD, 0xFC, 0xFB, 0xFA])
CMD_TAIL    = bytes([0x04, 0x03, 0x02, 0x01])

# Data frame byte offsets
OFF_DATA_TYPE      = 6   # 0x01=engineering, 0x02=normal
OFF_DATA_HEAD      = 7   # 0xAA
OFF_TARGET_STATE   = 8
OFF_MOVE_DIST_LO   = 9
OFF_MOVE_DIST_HI   = 10
OFF_MOVE_ENERGY    = 11
OFF_STILL_DIST_LO  = 12
OFF_STILL_DIST_HI  = 13
OFF_STILL_ENERGY   = 14
OFF_DETECT_DIST_LO = 15
OFF_DETECT_DIST_HI = 16
OFF_ENG_MOVE_GATES = 19
OFF_ENG_STILL_GATES = 28
TOTAL_GATES = 9

# Command bytes
CMD_ENABLE_CONF  = 0xFF
CMD_DISABLE_CONF = 0xFE
CMD_SET_DISTANCE = 0x60
CMD_ENABLE_ENG   = 0x62
CMD_DISABLE_ENG  = 0x63
CMD_SET_SENSITIVITY = 0x64

# Target state constants
TARGET_NONE       = 0x00
TARGET_MOVING     = 0x01
TARGET_STATIONARY = 0x02
TARGET_BOTH       = 0x03

TARGET_STATE_NAMES = {
    TARGET_NONE: "none",
    TARGET_MOVING: "moving",
    TARGET_STATIONARY: "stationary",
    TARGET_BOTH: "both",
}


def build_command(cmd_byte: int, value: bytes = None) -> bytes:
    """Build an LD2410 command frame."""
    frame = bytearray(CMD_HEADER)
    payload = bytearray([cmd_byte, 0x00])
    if value:
        payload.extend(value)
    length = len(payload)
    frame.extend([length & 0xFF, (length >> 8) & 0xFF])
    frame.extend(payload)
    frame.extend(CMD_TAIL)
    return bytes(frame)


# ─── Data Classes ────────────────────────────────────────────────────────────

@dataclass
class TargetData:
    """Parsed target information from a single LD2410 frame."""
    state: int = TARGET_NONE
    state_name: str = "none"
    moving_distance_cm: int = 0
    moving_energy: int = 0
    stationary_distance_cm: int = 0
    stationary_energy: int = 0
    detection_distance_cm: int = 0
    engineering: bool = False
    gate_move_energy: list = field(default_factory=lambda: [0] * TOTAL_GATES)
    gate_still_energy: list = field(default_factory=lambda: [0] * TOTAL_GATES)
    timestamp: float = 0.0

    @property
    def has_target(self) -> bool:
        return self.state != TARGET_NONE

    @property
    def closest_distance_cm(self) -> int:
        """Return the closest detected target distance."""
        if self.state == TARGET_MOVING:
            return self.moving_distance_cm
        if self.state == TARGET_STATIONARY:
            return self.stationary_distance_cm
        if self.state == TARGET_BOTH:
            return min(self.moving_distance_cm, self.stationary_distance_cm)
        return 0

    @property
    def closest_gate(self) -> int:
        """Return the gate index for the closest target."""
        if not self.has_target:
            return -1
        return self.closest_distance_cm // 75

    def in_perimeter(self, max_gate: int = 2) -> bool:
        """Check if target is within the danger perimeter."""
        if not self.has_target:
            return False
        return self.closest_gate <= max_gate


# ─── Stream Parser ───────────────────────────────────────────────────────────

class _StreamParser:
    """Extract complete frames from a continuous byte stream."""

    def __init__(self):
        self._buf = bytearray()

    def feed(self, data: bytes):
        """Feed raw bytes, yield TargetData for each complete frame."""
        self._buf.extend(data)
        while True:
            idx = self._buf.find(DATA_HEADER)
            if idx == -1:
                self._buf = self._buf[-3:] if len(self._buf) >= 3 else self._buf
                break
            if idx > 0:
                self._buf = self._buf[idx:]

            tail_idx = self._buf.find(DATA_TAIL, 4)
            if tail_idx == -1:
                break

            raw = bytes(self._buf[:tail_idx + 4])
            self._buf = self._buf[tail_idx + 4:]

            target = self._parse_frame(raw)
            if target:
                yield target

    @staticmethod
    def _parse_frame(raw: bytes) -> Optional[TargetData]:
        if len(raw) < 12:
            return None
        if raw[OFF_DATA_HEAD] != 0xAA:
            return None

        t = TargetData(timestamp=time.monotonic())
        t.engineering = raw[OFF_DATA_TYPE] == 0x01
        t.state = raw[OFF_TARGET_STATE]
        t.state_name = TARGET_STATE_NAMES.get(t.state, "unknown")
        t.moving_distance_cm = raw[OFF_MOVE_DIST_LO] | (raw[OFF_MOVE_DIST_HI] << 8)
        t.moving_energy = raw[OFF_MOVE_ENERGY]
        t.stationary_distance_cm = raw[OFF_STILL_DIST_LO] | (raw[OFF_STILL_DIST_HI] << 8)
        t.stationary_energy = raw[OFF_STILL_ENERGY]
        t.detection_distance_cm = raw[OFF_DETECT_DIST_LO] | (raw[OFF_DETECT_DIST_HI] << 8)

        if t.engineering and len(raw) >= OFF_ENG_STILL_GATES + TOTAL_GATES:
            for i in range(TOTAL_GATES):
                t.gate_move_energy[i] = raw[OFF_ENG_MOVE_GATES + i]
                t.gate_still_energy[i] = raw[OFF_ENG_STILL_GATES + i]

        return t


# ─── Main Driver ─────────────────────────────────────────────────────────────

class LD2410:
    """LD2410 mmWave sensor driver with background reading thread."""

    def __init__(self, port: str = None, baud: int = BAUD_RATE):
        self._port = port
        self._baud = baud
        self._conn: Optional[serial.Serial] = None
        self._parser = _StreamParser()
        self._latest: Optional[TargetData] = None
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._running = False

    def _find_port(self) -> Optional[str]:
        from hub.config import LD2410_SERIAL_PORTS
        for p in LD2410_SERIAL_PORTS:
            if os.path.exists(p):
                return p
        return None

    def start(self):
        """Open serial port and start background reader."""
        port = self._port or self._find_port()
        if not port:
            raise RuntimeError("No LD2410 serial port found")

        self._conn = serial.Serial(port, self._baud, timeout=0.1)
        self._running = True
        self._thread = threading.Thread(target=self._read_loop, daemon=True, name="ld2410")
        self._thread.start()
        logger.info("LD2410 started on %s @ %d baud", port, self._baud)

    def stop(self):
        """Stop reading and close serial port."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)
        if self._conn and self._conn.is_open:
            self._conn.close()
        logger.info("LD2410 stopped")

    def get_target(self) -> Optional[TargetData]:
        """Return the latest parsed target data (thread-safe)."""
        with self._lock:
            return self._latest

    # ─── Configuration Commands ──────────────────────────────────────────

    def _send_config_cmd(self, cmd_byte: int, value: bytes = None):
        """Send a configuration command (enter config mode, send, exit)."""
        if not self._conn:
            raise RuntimeError("LD2410 not connected")
        # Enter config mode
        self._conn.write(build_command(CMD_ENABLE_CONF, b'\x01\x00'))
        time.sleep(0.1)
        self._conn.read(self._conn.in_waiting)
        # Send command
        self._conn.write(build_command(cmd_byte, value))
        time.sleep(0.1)
        self._conn.read(self._conn.in_waiting)
        # Exit config mode
        self._conn.write(build_command(CMD_DISABLE_CONF))
        time.sleep(0.1)
        self._conn.read(self._conn.in_waiting)

    def set_max_distance(self, max_moving_gate: int, max_static_gate: int,
                         no_one_duration_s: int = 5):
        """Set maximum detection distance for moving and static targets.

        Args:
            max_moving_gate: 1-8 (gate index).
            max_static_gate: 1-8 (gate index).
            no_one_duration_s: Seconds before declaring "no one" (1-65535).
        """
        value = bytearray()
        # Word 0: max moving distance
        value.extend(b'\x00\x00')
        value.extend(max_moving_gate.to_bytes(4, 'little'))
        # Word 1: max static distance
        value.extend(b'\x01\x00')
        value.extend(max_static_gate.to_bytes(4, 'little'))
        # Word 2: no-one duration
        value.extend(b'\x02\x00')
        value.extend(no_one_duration_s.to_bytes(4, 'little'))

        self._send_config_cmd(CMD_SET_DISTANCE, bytes(value))
        logger.info("LD2410 max distance: moving=%d, static=%d, timeout=%ds",
                     max_moving_gate, max_static_gate, no_one_duration_s)

    def set_gate_sensitivity(self, gate: int, moving_sens: int, static_sens: int):
        """Set sensitivity for a specific gate (0-8) or all gates (gate=0xFFFF).

        Args:
            gate: Gate index (0-8) or 0xFFFF for all gates.
            moving_sens: 0-100 sensitivity for moving targets.
            static_sens: 0-100 sensitivity for stationary targets.
        """
        value = bytearray()
        # Word 0: gate number
        value.extend(b'\x00\x00')
        if gate == 0xFFFF:
            value.extend(b'\xFF\xFF\x00\x00')
        else:
            value.extend(gate.to_bytes(4, 'little'))
        # Word 1: moving sensitivity
        value.extend(b'\x01\x00')
        value.extend(moving_sens.to_bytes(4, 'little'))
        # Word 2: stationary sensitivity
        value.extend(b'\x02\x00')
        value.extend(static_sens.to_bytes(4, 'little'))

        self._send_config_cmd(CMD_SET_SENSITIVITY, bytes(value))
        logger.debug("LD2410 gate %s sensitivity: moving=%d, static=%d",
                      "ALL" if gate == 0xFFFF else str(gate), moving_sens, static_sens)

    def configure_gates(self, gate_config: dict):
        """Apply a full gate sensitivity configuration.

        Args:
            gate_config: Dict mapping gate index → (moving_sens, static_sens).
        """
        for gate_idx, (mov, sta) in sorted(gate_config.items()):
            self.set_gate_sensitivity(gate_idx, mov, sta)
            time.sleep(0.05)

    def enable_engineering_mode(self):
        """Enable engineering mode (per-gate energy readings)."""
        self._send_config_cmd(CMD_ENABLE_ENG)
        logger.info("LD2410 engineering mode enabled")

    # ─── Background Reader ───────────────────────────────────────────────

    def _read_loop(self):
        while self._running:
            try:
                data = self._conn.read(256)
                if not data:
                    continue
                for target in self._parser.feed(data):
                    with self._lock:
                        self._latest = target
            except serial.SerialException as e:
                logger.error("LD2410 serial error: %s", e)
                time.sleep(1)
            except Exception as e:
                logger.error("LD2410 reader error: %s", e)
                time.sleep(0.1)
