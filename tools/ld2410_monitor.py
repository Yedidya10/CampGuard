#!/usr/bin/env python3
"""
LD2410 mmWave Sensor — Real-Time Monitor
=========================================
Live terminal dashboard showing parsed sensor data:
  - Target state (moving / stationary / both / none)
  - Moving & stationary target distance and energy
  - Detection distance
  - Per-gate energy levels (engineering mode)
  - Frame rate & raw hex

Usage:
    python tools/ld2410_monitor.py                   # auto-detect port
    python tools/ld2410_monitor.py /dev/ttyAMA0      # specify port
    python tools/ld2410_monitor.py --eng              # request engineering mode
"""

import os
import sys
import time
import signal
import argparse
from collections import deque
from datetime import datetime

import serial
from rich.console import Console
from rich.live import Live
from rich.table import Table
from rich.panel import Panel
from rich.layout import Layout
from rich.text import Text
from rich import box

# ─── LD2410 Protocol Constants ───────────────────────────────────────────────

BAUD_RATE = 256000
SERIAL_PORTS = ["/dev/ttyAMA0", "/dev/serial0"]

# Frame markers
DATA_HEADER = bytes([0xF4, 0xF3, 0xF2, 0xF1])
DATA_TAIL   = bytes([0xF8, 0xF7, 0xF6, 0xF5])
CMD_HEADER  = bytes([0xFD, 0xFC, 0xFB, 0xFA])
CMD_TAIL    = bytes([0x04, 0x03, 0x02, 0x01])

# Data frame byte offsets (from ESPHome reference)
OFF_DATA_TYPE    = 6   # 0x01=engineering, 0x02=normal
OFF_DATA_HEAD    = 7   # 0xAA
OFF_TARGET_STATE = 8
OFF_MOVE_DIST_LO = 9
OFF_MOVE_DIST_HI = 10
OFF_MOVE_ENERGY  = 11
OFF_STILL_DIST_LO = 12
OFF_STILL_DIST_HI = 13
OFF_STILL_ENERGY  = 14
OFF_DETECT_DIST_LO = 15
OFF_DETECT_DIST_HI = 16
# Engineering mode: per-gate data starts at byte 19 (move) and 28 (still)
OFF_ENG_MOVE_GATES = 19
OFF_ENG_STILL_GATES = 28
TOTAL_GATES = 9

TARGET_STATES = {
    0x00: ("No Target",       "dim white"),
    0x01: ("Moving",          "bold yellow"),
    0x02: ("Stationary",      "bold cyan"),
    0x03: ("Moving+Stationary","bold red"),
}

# ─── Command Helpers (for engineering mode toggle) ───────────────────────────

CMD_ENABLE_CONF  = 0xFF
CMD_DISABLE_CONF = 0xFE
CMD_ENABLE_ENG   = 0x62
CMD_DISABLE_ENG  = 0x63


def build_command(cmd_byte, value=None):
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


def enable_engineering_mode(conn):
    """Send commands to enable engineering mode on LD2410."""
    # Enable config mode
    conn.write(build_command(CMD_ENABLE_CONF, b'\x01\x00'))
    time.sleep(0.1)
    conn.read(conn.in_waiting)  # drain ack
    # Enable engineering mode
    conn.write(build_command(CMD_ENABLE_ENG))
    time.sleep(0.1)
    conn.read(conn.in_waiting)
    # Disable config mode
    conn.write(build_command(CMD_DISABLE_CONF))
    time.sleep(0.1)
    conn.read(conn.in_waiting)


# ─── Frame Parser ────────────────────────────────────────────────────────────

class LD2410Frame:
    """Parsed LD2410 data frame."""

    def __init__(self, raw):
        self.raw = raw
        self.valid = False
        self.engineering = False
        self.target_state = 0
        self.move_distance = 0
        self.move_energy = 0
        self.still_distance = 0
        self.still_energy = 0
        self.detect_distance = 0
        self.gate_move_energy = [0] * TOTAL_GATES
        self.gate_still_energy = [0] * TOTAL_GATES
        self._parse()

    def _parse(self):
        if len(self.raw) < 12:
            return
        if self.raw[OFF_DATA_HEAD] != 0xAA:
            return

        self.engineering = self.raw[OFF_DATA_TYPE] == 0x01
        self.target_state = self.raw[OFF_TARGET_STATE]
        self.move_distance = self.raw[OFF_MOVE_DIST_LO] | (self.raw[OFF_MOVE_DIST_HI] << 8)
        self.move_energy = self.raw[OFF_MOVE_ENERGY]
        self.still_distance = self.raw[OFF_STILL_DIST_LO] | (self.raw[OFF_STILL_DIST_HI] << 8)
        self.still_energy = self.raw[OFF_STILL_ENERGY]
        self.detect_distance = self.raw[OFF_DETECT_DIST_LO] | (self.raw[OFF_DETECT_DIST_HI] << 8)

        if self.engineering and len(self.raw) >= OFF_ENG_STILL_GATES + TOTAL_GATES:
            for i in range(TOTAL_GATES):
                self.gate_move_energy[i] = self.raw[OFF_ENG_MOVE_GATES + i]
                self.gate_still_energy[i] = self.raw[OFF_ENG_STILL_GATES + i]

        self.valid = True


class LD2410StreamParser:
    """Streaming parser that extracts complete frames from a byte stream."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        """Feed raw bytes and yield complete LD2410Frame objects."""
        self.buf.extend(data)
        while True:
            idx = self.buf.find(DATA_HEADER)
            if idx == -1:
                # Keep last 3 bytes in case header is split
                self.buf = self.buf[-3:] if len(self.buf) >= 3 else self.buf
                break
            # Discard bytes before header
            if idx > 0:
                self.buf = self.buf[idx:]

            tail_idx = self.buf.find(DATA_TAIL, 4)
            if tail_idx == -1:
                break  # Incomplete frame, wait for more data

            frame_bytes = bytes(self.buf[:tail_idx + 4])
            self.buf = self.buf[tail_idx + 4:]
            yield LD2410Frame(frame_bytes)


# ─── Rich UI Rendering ──────────────────────────────────────────────────────

def energy_bar(value, width=20):
    """Create a colored energy bar string."""
    filled = int(value / 100 * width)
    if value > 70:
        color = "red"
    elif value > 40:
        color = "yellow"
    else:
        color = "green"
    bar = "█" * filled + "░" * (width - filled)
    return f"[{color}]{bar}[/] {value:3d}%"


def build_dashboard(frame, fps, frame_count, eng_mode, port):
    """Build the Rich layout for the dashboard."""
    layout = Layout()

    # ── Header ──
    header_text = Text()
    header_text.append("  LD2410 mmWave Monitor  ", style="bold white on blue")
    header_text.append(f"  {port}", style="dim")
    header_text.append(f"  │  FPS: {fps:.1f}", style="dim")
    header_text.append(f"  │  Frames: {frame_count}", style="dim")
    header_text.append(f"  │  Mode: {'Engineering' if eng_mode else 'Normal'}", style="dim")
    header_text.append(f"  │  {datetime.now().strftime('%H:%M:%S')}", style="dim")

    if not frame or not frame.valid:
        layout.update(Panel(
            Text("Waiting for sensor data...", style="dim italic", justify="center"),
            title="LD2410 Monitor",
            border_style="blue"
        ))
        return layout

    # ── Target State ──
    state_label, state_style = TARGET_STATES.get(
        frame.target_state, ("Unknown", "bold magenta")
    )
    state_text = Text(f"\n  Target State: {state_label}\n", style=state_style, justify="center")

    # ── Main Data Table ──
    data_table = Table(
        box=box.SIMPLE_HEAVY, show_header=True, header_style="bold",
        expand=True, padding=(0, 1)
    )
    data_table.add_column("Parameter", style="bold", justify="left", width=20)
    data_table.add_column("Value", justify="right", width=10)
    data_table.add_column("Energy", width=30)

    data_table.add_row(
        "Moving Distance",
        f"[yellow]{frame.move_distance}[/] cm",
        energy_bar(frame.move_energy),
    )
    data_table.add_row(
        "Stationary Distance",
        f"[cyan]{frame.still_distance}[/] cm",
        energy_bar(frame.still_energy),
    )
    data_table.add_row(
        "Detection Distance",
        f"[white]{frame.detect_distance}[/] cm",
        "",
    )

    # ── Engineering Mode Gate Table ──
    gate_panel = Text("")
    if frame.engineering:
        gate_table = Table(
            box=box.ROUNDED, show_header=True, header_style="bold magenta",
            expand=True, title="Gate Details", title_style="bold"
        )
        gate_table.add_column("Gate", justify="center", width=6)
        gate_table.add_column("Distance", justify="center", width=10)
        gate_table.add_column("Moving", width=28)
        gate_table.add_column("Still", width=28)

        for i in range(TOTAL_GATES):
            gate_dist = f"{i * 75} cm"  # Default 0.75m resolution
            gate_table.add_row(
                f"[bold]{i}[/]",
                gate_dist,
                energy_bar(frame.gate_move_energy[i]),
                energy_bar(frame.gate_still_energy[i]),
            )
        gate_panel = gate_table

    # ── Raw Hex ──
    hex_str = frame.raw[:32].hex(" ")
    if len(frame.raw) > 32:
        hex_str += " ..."
    raw_text = Text(f"  {hex_str}", style="dim")

    # ── Compose Layout ──
    layout.split_column(
        Layout(Panel(header_text, box=box.SIMPLE), size=3),
        Layout(state_text, size=3),
        Layout(Panel(data_table, title="Sensor Data", border_style="blue"), size=8),
        Layout(Panel(gate_panel, border_style="magenta") if frame.engineering else Layout("", size=0)),
        Layout(Panel(raw_text, title="Raw Frame", border_style="dim"), size=3),
    )
    return layout


# ─── Main Loop ───────────────────────────────────────────────────────────────

def find_serial_port():
    for port in SERIAL_PORTS:
        if os.path.exists(port):
            return port
    return None


def main():
    parser = argparse.ArgumentParser(description="LD2410 Real-Time Monitor")
    parser.add_argument("port", nargs="?", help="Serial port path")
    parser.add_argument("--eng", action="store_true", help="Enable engineering mode (per-gate data)")
    parser.add_argument("--baud", type=int, default=BAUD_RATE, help=f"Baud rate (default: {BAUD_RATE})")
    args = parser.parse_args()

    port = args.port or find_serial_port()
    if not port:
        print(f"Error: No serial port found. Tried: {', '.join(SERIAL_PORTS)}")
        sys.exit(1)

    console = Console()
    console.print(f"\n[bold blue]Connecting to LD2410 on {port} @ {args.baud} baud...[/]\n")

    conn = serial.Serial(port, args.baud, timeout=0.1)

    if args.eng:
        console.print("[yellow]Enabling engineering mode...[/]")
        enable_engineering_mode(conn)
        console.print("[green]Engineering mode enabled.[/]\n")

    stream_parser = LD2410StreamParser()
    last_frame = None
    frame_count = 0
    fps_window = deque(maxlen=50)
    eng_mode = args.eng
    running = True

    def handle_sigint(sig, frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, handle_sigint)

    try:
        with Live(console=console, refresh_per_second=10, screen=True) as live:
            while running:
                data = conn.read(256)
                if not data:
                    live.update(build_dashboard(last_frame, 0, frame_count, eng_mode, port))
                    continue

                for frame in stream_parser.feed(data):
                    now = time.monotonic()
                    fps_window.append(now)
                    frame_count += 1
                    last_frame = frame
                    eng_mode = frame.engineering

                # Calculate FPS
                fps = 0
                if len(fps_window) >= 2:
                    elapsed = fps_window[-1] - fps_window[0]
                    if elapsed > 0:
                        fps = (len(fps_window) - 1) / elapsed

                live.update(build_dashboard(last_frame, fps, frame_count, eng_mode, port))

    except KeyboardInterrupt:
        pass
    finally:
        if args.eng:
            console.print("\n[yellow]Disabling engineering mode...[/]")
            conn.write(build_command(CMD_ENABLE_CONF, b'\x01\x00'))
            time.sleep(0.1)
            conn.read(conn.in_waiting)
            conn.write(build_command(CMD_DISABLE_ENG))
            time.sleep(0.1)
            conn.read(conn.in_waiting)
            conn.write(build_command(CMD_DISABLE_CONF))
        conn.close()
        console.print("[green]Disconnected.[/]")


if __name__ == "__main__":
    main()
