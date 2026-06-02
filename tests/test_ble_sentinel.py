"""Integration tests for BMA400 sentinel via BLE (Bleak)."""

import asyncio

import pytest

try:
    from bleak import BleakScanner
    from bleak.exc import BleakBluetoothNotAvailableError
    BLEAK_AVAILABLE = True
except ImportError:
    BLEAK_AVAILABLE = False
    BleakBluetoothNotAvailableError = None

pytestmark = [pytest.mark.hardware, pytest.mark.ble]

SENTINEL_NAME = "CampGuard_Sentinel"
ENVIRONMENTAL_SENSING_UUID = "0000181a-0000-1000-8000-00805f9b34fb"
BLE_SCAN_TIMEOUT = 5  # seconds
SENTINEL_SCAN_TIMEOUT = 10  # seconds


def run_async(coro):
    """Helper to run async coroutines in sync test context."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture
def discovered_sentinel():
    """Scan for the CampGuard_Sentinel BLE device. Skip if not found."""
    if not BLEAK_AVAILABLE:
        pytest.skip("bleak not installed")

    async def _scan():
        devices = await BleakScanner.discover(timeout=SENTINEL_SCAN_TIMEOUT, return_adv=True)
        for addr, (device, adv_data) in devices.items():
            if device.name and SENTINEL_NAME in device.name:
                return device, adv_data
        return None

    try:
        result = run_async(_scan())
    except BleakBluetoothNotAvailableError as e:
        pytest.skip(f"Bluetooth adapter not available: {e}")
    if result is None:
        pytest.skip(
            f"'{SENTINEL_NAME}' not found — ESP32 may not be powered on or in range"
        )
    return result


class TestBleAdapterAvailability:
    """Verify the Bluetooth adapter is present and functional."""

    @pytest.mark.skipif(not BLEAK_AVAILABLE, reason="bleak not installed")
    def test_ble_scan_completes(self):
        """A BLE scan should complete without errors (adapter is functional)."""
        async def _scan():
            devices = await BleakScanner.discover(timeout=BLE_SCAN_TIMEOUT)
            return devices

        try:
            devices = run_async(_scan())
        except BleakBluetoothNotAvailableError as e:
            pytest.skip(f"Bluetooth adapter not available: {e}")
        assert isinstance(devices, list), "BLE scan did not return a list"

    @pytest.mark.skipif(not BLEAK_AVAILABLE, reason="bleak not installed")
    def test_ble_scan_finds_any_device(self):
        """BLE scan should discover at least one device in the environment."""
        async def _scan():
            devices = await BleakScanner.discover(timeout=BLE_SCAN_TIMEOUT)
            return devices

        try:
            devices = run_async(_scan())
        except BleakBluetoothNotAvailableError as e:
            pytest.skip(f"Bluetooth adapter not available: {e}")
        assert len(devices) > 0, (
            "No BLE devices found. Check that the Bluetooth adapter is enabled: "
            "sudo hciconfig hci0 up"
        )


class TestSentinelDiscovery:
    """Verify the CampGuard Sentinel ESP32 is discoverable via BLE."""

    def test_sentinel_found(self, discovered_sentinel):
        """The sentinel device should be discoverable by name."""
        device, _ = discovered_sentinel
        assert SENTINEL_NAME in device.name

    def test_sentinel_has_address(self, discovered_sentinel):
        """The sentinel should have a valid BLE MAC address."""
        device, _ = discovered_sentinel
        assert device.address is not None
        assert len(device.address) > 0

    def test_sentinel_rssi_valid(self, discovered_sentinel):
        """RSSI should be within a valid range (-100 to 0 dBm)."""
        _, adv_data = discovered_sentinel
        rssi = adv_data.rssi
        assert -100 <= rssi <= 0, (
            f"RSSI {rssi} dBm is outside valid range (-100 to 0)"
        )


class TestSentinelAdvertisement:
    """Verify the sentinel's BLE advertisement content."""

    def test_advertises_environmental_sensing(self, discovered_sentinel):
        """The sentinel should advertise the Environmental Sensing service (UUID 0x181A)."""
        _, adv_data = discovered_sentinel
        service_uuids = [u.lower() for u in adv_data.service_uuids]
        assert ENVIRONMENTAL_SENSING_UUID in service_uuids, (
            f"Expected service UUID {ENVIRONMENTAL_SENSING_UUID} not found in "
            f"advertised UUIDs: {adv_data.service_uuids}"
        )

    def test_advertisement_data_not_empty(self, discovered_sentinel):
        """The advertisement should contain some data (not completely empty)."""
        _, adv_data = discovered_sentinel
        has_data = (
            len(adv_data.service_uuids) > 0
            or len(adv_data.manufacturer_data) > 0
            or len(adv_data.service_data) > 0
            or adv_data.local_name is not None
        )
        assert has_data, "Advertisement data is completely empty"
