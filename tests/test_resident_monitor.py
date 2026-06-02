"""
Tests for the ResidentMonitor BLE phone detection.
Uses mocked BLE scanning — no hardware required.
"""

import time
import pytest
from unittest.mock import MagicMock, AsyncMock, patch

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'hub'))

from resident_monitor import ResidentMonitor


@pytest.fixture
def monitor():
    """Create a ResidentMonitor with test UUID."""
    m = ResidentMonitor(
        target_uuid="0000abcd-0000-1000-8000-00805f9b34fb",
        rssi_nearby=-60,
        rssi_inside=-35,
        hysteresis_scans=2,  # faster for tests
        scan_interval=0.1,
    )
    return m


class TestResidentMonitorState:
    def test_initial_state_not_nearby(self, monitor):
        assert monitor.is_nearby() is False

    def test_initial_state_phone_not_in_tent(self, monitor):
        assert monitor.is_phone_in_tent() is False

    def test_initial_no_rssi(self, monitor):
        assert monitor.get_last_rssi() is None

    def test_seconds_since_never_seen(self, monitor):
        assert monitor.seconds_since_last_seen() == float("inf")


class TestStateUpdates:
    def test_nearby_after_hysteresis(self, monitor):
        """Phone detected at nearby RSSI for hysteresis_scans → is_nearby=True."""
        # Simulate consecutive detections
        monitor._update_state(-50)  # above -60 threshold
        assert monitor.is_nearby() is False  # need 2 consecutive

        monitor._update_state(-45)
        assert monitor.is_nearby() is True

    def test_not_nearby_after_absent(self, monitor):
        """Phone disappears for hysteresis_scans → is_nearby=False."""
        monitor._update_state(-50)
        monitor._update_state(-45)
        assert monitor.is_nearby() is True

        monitor._update_state(None)  # not found
        monitor._update_state(None)
        assert monitor.is_nearby() is False

    def test_phone_in_tent_strong_rssi(self, monitor):
        """Very strong RSSI (-30) → phone_in_tent=True."""
        monitor._update_state(-30)
        assert monitor.is_phone_in_tent() is True

    def test_phone_in_tent_resets_on_loss(self, monitor):
        """Phone in tent resets when signal lost."""
        monitor._update_state(-30)
        assert monitor.is_phone_in_tent() is True

        monitor._update_state(None)
        assert monitor.is_phone_in_tent() is False

    def test_rssi_too_weak_not_nearby(self, monitor):
        """RSSI below threshold (too far) → not nearby."""
        monitor._update_state(-75)  # below -60
        monitor._update_state(-80)
        assert monitor.is_nearby() is False

    def test_last_rssi_tracked(self, monitor):
        monitor._update_state(-55)
        assert monitor.get_last_rssi() == -55

        monitor._update_state(-42)
        assert monitor.get_last_rssi() == -42

    def test_last_seen_updates(self, monitor):
        monitor._update_state(-50)
        assert monitor.seconds_since_last_seen() < 1.0


class TestEdgeCases:
    def test_empty_uuid_disables_monitor(self, monitor):
        """Empty UUID means monitor won't start."""
        m = ResidentMonitor(target_uuid="")
        m.start()
        # Should return immediately without starting thread
        assert m._thread is None

    def test_hysteresis_prevents_flapping(self, monitor):
        """Alternating present/absent doesn't trigger nearby."""
        monitor._update_state(-50)
        monitor._update_state(None)
        monitor._update_state(-50)
        monitor._update_state(None)
        assert monitor.is_nearby() is False

    def test_rssi_on_boundary(self, monitor):
        """RSSI exactly at threshold is counted as nearby."""
        monitor._update_state(-60)  # exactly at threshold
        monitor._update_state(-60)
        assert monitor.is_nearby() is True
