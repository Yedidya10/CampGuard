"""
Resident Monitor — BLE Phone Proximity Detection
==================================================
Detects the resident's phone via a BLE beacon Service UUID.
Uses RSSI hysteresis to determine if the resident is nearby.

Solves iOS/Android MAC randomization by matching on stable UUID,
not on the randomized MAC address.

Usage:
    monitor = ResidentMonitor(target_uuid="0000abcd-...")
    monitor.start()
    if monitor.is_nearby():
        print("Resident is near — suppress alarm")
    monitor.stop()
"""

import asyncio
import threading
import time
import logging
from collections import deque
from typing import Optional

logger = logging.getLogger(__name__)

try:
    from bleak import BleakScanner
    _HAS_BLEAK = True
except ImportError:
    _HAS_BLEAK = False
    logger.warning("bleak not available — ResidentMonitor will run in stub mode")


class ResidentMonitor:
    """BLE-based resident phone detection using Service UUID matching."""

    def __init__(self, target_uuid: str,
                 rssi_nearby: int = -60,
                 rssi_inside: int = -35,
                 hysteresis_scans: int = 3,
                 scan_interval: float = 2.0):
        """
        Args:
            target_uuid: Service UUID the resident's phone beacon broadcasts.
            rssi_nearby: RSSI threshold for "resident nearby" (e.g. -60 dBm ≈ 3-5m).
            rssi_inside: RSSI threshold for "phone inside tent" (e.g. -35 dBm).
            hysteresis_scans: Consecutive scans required to confirm state change.
            scan_interval: Seconds between BLE scans.
        """
        self._target_uuid = target_uuid.lower()
        self._rssi_nearby = rssi_nearby
        self._rssi_inside = rssi_inside
        self._hysteresis = hysteresis_scans
        self._scan_interval = scan_interval

        # State
        self._nearby = False
        self._phone_in_tent = False
        self._recent_rssi: deque = deque(maxlen=10)
        self._nearby_count = 0
        self._absent_count = 0
        self._last_seen: float = 0.0

        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._lock = threading.Lock()

    def start(self):
        """Start background BLE scanning."""
        if not self._target_uuid or self._target_uuid == "":
            logger.info("ResidentMonitor: no UUID configured, disabled")
            return

        self._running = True
        self._thread = threading.Thread(target=self._scan_loop, daemon=True, name="resident_ble")
        self._thread.start()
        logger.info("ResidentMonitor started, looking for UUID: %s", self._target_uuid)

    def stop(self):
        """Stop background scanning."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=5)
        logger.info("ResidentMonitor stopped")

    def is_nearby(self) -> bool:
        """True if resident's phone is detected within nearby range."""
        with self._lock:
            return self._nearby

    def is_phone_in_tent(self) -> bool:
        """True if phone appears to be inside the tent (very strong RSSI)."""
        with self._lock:
            return self._phone_in_tent

    def get_last_rssi(self) -> Optional[int]:
        """Return the most recent RSSI reading, or None if never seen."""
        with self._lock:
            return self._recent_rssi[-1] if self._recent_rssi else None

    def seconds_since_last_seen(self) -> float:
        """Seconds since the phone was last detected."""
        with self._lock:
            if self._last_seen == 0.0:
                return float("inf")
            return time.monotonic() - self._last_seen

    # ─── Internal ────────────────────────────────────────────────────────

    def _scan_loop(self):
        """Run BLE scans in a loop using a dedicated asyncio event loop."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._async_scan_loop())
        except Exception as e:
            logger.error("ResidentMonitor scan loop error: %s", e)
        finally:
            loop.close()

    async def _async_scan_loop(self):
        while self._running:
            try:
                found_rssi = await self._do_scan()
                self._update_state(found_rssi)
            except Exception as e:
                logger.error("BLE scan error: %s", e)
            await asyncio.sleep(self._scan_interval)

    async def _do_scan(self) -> Optional[int]:
        """Perform a single BLE scan and return RSSI if target UUID found."""
        if not _HAS_BLEAK:
            return None

        devices = await BleakScanner.discover(timeout=self._scan_interval)
        for device in devices:
            adv = device.metadata.get("uuids", [])
            # bleak returns UUIDs as lowercase strings
            for uuid in adv:
                if self._target_uuid in uuid.lower():
                    rssi = device.rssi if hasattr(device, 'rssi') else None
                    if rssi is None:
                        rssi = device.metadata.get("rssi", -100)
                    logger.debug("Resident phone found: %s RSSI=%d", device.address, rssi)
                    return rssi
        return None

    def _update_state(self, rssi: Optional[int]):
        """Update nearby/absent state with hysteresis."""
        with self._lock:
            if rssi is not None:
                self._recent_rssi.append(rssi)
                self._last_seen = time.monotonic()

                if rssi >= self._rssi_nearby:
                    self._nearby_count += 1
                    self._absent_count = 0
                else:
                    # Seen but too far away
                    self._nearby_count = 0
                    self._absent_count += 1

                # Phone in tent detection (very strong signal)
                self._phone_in_tent = rssi >= self._rssi_inside

            else:
                # Not found in this scan
                self._nearby_count = 0
                self._absent_count += 1
                self._phone_in_tent = False

            # Apply hysteresis
            if self._nearby_count >= self._hysteresis:
                if not self._nearby:
                    logger.info("Resident phone detected nearby (RSSI avg: %d)",
                                sum(list(self._recent_rssi)[-self._hysteresis:]) // self._hysteresis)
                self._nearby = True
            elif self._absent_count >= self._hysteresis:
                if self._nearby:
                    logger.info("Resident phone no longer nearby")
                self._nearby = False
