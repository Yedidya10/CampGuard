"""
Tests for the ThreatEngine state machine.
All sensor inputs are mocked — no hardware required.
"""

import time
import pytest
from unittest.mock import MagicMock, patch, PropertyMock

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'hub'))

from threat_engine import ThreatEngine, State
from sensors.ld2410 import TargetData, TARGET_MOVING, TARGET_STATIONARY, TARGET_NONE
from audio.classifier import ClassificationResult, CATEGORY_ZIPPER, CATEGORY_THREAT, CATEGORY_NEUTRAL


# Mock log_event globally so tests don't hit a real database
@pytest.fixture(autouse=True)
def mock_db(monkeypatch):
    import threat_engine as _te
    monkeypatch.setattr(_te, "log_event", lambda *a, **kw: None)


# ─── Fixtures ────────────────────────────────────────────────────────────────

@pytest.fixture
def mock_components():
    """Create mocked sensor and service objects."""
    rcwl = MagicMock()
    rcwl.read.return_value = False

    ld2410 = MagicMock()
    ld2410.get_target.return_value = TargetData()  # no target by default

    mic = MagicMock()
    mic.get_rms.return_value = 0.01
    import numpy as np
    mic.get_frame.return_value = np.zeros(15360, dtype=np.float32)

    speaker = MagicMock()
    speaker.is_playing = False

    classifier = MagicMock()
    classifier.classify.return_value = ClassificationResult()
    classifier.has_consensus.return_value = False
    classifier.reset_consensus.return_value = None

    deterrence = MagicMock()
    deterrence.current_level = 0

    resident = MagicMock()
    resident.is_nearby.return_value = False
    resident.is_phone_in_tent.return_value = False
    resident.get_last_rssi.return_value = None

    return {
        'rcwl': rcwl, 'ld2410': ld2410, 'mic': mic, 'speaker': speaker,
        'classifier': classifier, 'deterrence': deterrence, 'resident': resident,
    }


@pytest.fixture
def engine(mock_components):
    """Create a ThreatEngine with mocked components (not started)."""
    e = ThreatEngine(
        rcwl0516=mock_components['rcwl'],
        ld2410=mock_components['ld2410'],
        microphone=mock_components['mic'],
        speaker=mock_components['speaker'],
        classifier=mock_components['classifier'],
        deterrence=mock_components['deterrence'],
        resident_monitor=mock_components['resident'],
    )
    # Override timeouts for fast tests
    e._watching_timeout = 0.5
    e._validating_timeout = 0.5
    e._pre_alert_disarm = 0.5
    e._deterring_no_target = 0.5
    e._cooldown_duration = 0.5
    return e


def make_target(state=TARGET_MOVING, distance_cm=100):
    """Helper: create a TargetData at given distance."""
    t = TargetData()
    t.state = state
    t.state_name = {0: "none", 1: "moving", 2: "stationary", 3: "both"}[state]
    t.moving_distance_cm = distance_cm if state in (TARGET_MOVING, 3) else 0
    t.stationary_distance_cm = distance_cm if state in (TARGET_STATIONARY, 3) else 0
    t.moving_energy = 80
    t.stationary_energy = 60
    t.detection_distance_cm = distance_cm
    t.timestamp = time.monotonic()
    return t


# ─── State Transition Tests ──────────────────────────────────────────────────

class TestSleepingState:
    def test_initial_state_is_sleeping(self, engine):
        assert engine.state == State.SLEEPING

    def test_microwave_trigger_transitions_to_watching(self, engine, mock_components):
        """SLEEPING → WATCHING when microwave fires."""
        engine._handle_sleeping()
        assert engine.state == State.SLEEPING  # no trigger yet

        engine._on_microwave_motion()  # simulate ISR
        engine._handle_sleeping()
        assert engine.state == State.WATCHING

    def test_microwave_suppressed_when_resident_nearby(self, engine, mock_components):
        """SLEEPING stays SLEEPING when resident phone detected."""
        mock_components['resident'].is_nearby.return_value = True
        engine._on_microwave_motion()
        engine._handle_sleeping()
        assert engine.state == State.SLEEPING

    def test_disarmed_ignores_microwave(self, engine):
        """When disarmed, set_armed(False) forces SLEEPING regardless of triggers."""
        engine._on_microwave_motion()
        engine._handle_sleeping()
        assert engine.state == State.WATCHING  # would transition if armed
        # Now disarm — should force back to SLEEPING
        engine.set_armed(False)
        assert engine.state == State.SLEEPING


class TestWatchingState:
    def test_ld2410_in_perimeter_transitions_to_validating(self, engine, mock_components):
        """WATCHING → VALIDATING when LD2410 confirms target ≤ gate 2."""
        engine._transition(State.WATCHING)
        mock_components['ld2410'].get_target.return_value = make_target(TARGET_MOVING, 100)
        engine._handle_watching()
        assert engine.state == State.VALIDATING

    def test_ld2410_out_of_perimeter_stays_watching(self, engine, mock_components):
        """WATCHING stays if target is beyond perimeter."""
        engine._transition(State.WATCHING)
        mock_components['ld2410'].get_target.return_value = make_target(TARGET_MOVING, 400)
        engine._handle_watching()
        assert engine.state == State.WATCHING

    def test_watching_timeout_returns_to_sleeping(self, engine, mock_components):
        """WATCHING → SLEEPING after timeout."""
        engine._transition(State.WATCHING)
        engine._state_entered_at = time.monotonic() - 10  # force timeout
        engine._handle_watching()
        assert engine.state == State.SLEEPING


class TestValidatingState:
    def test_zipper_consensus_transitions_to_pre_alert(self, engine, mock_components):
        """VALIDATING → PRE_ALERT when zipper detected with consensus."""
        engine._transition(State.VALIDATING)
        mock_components['ld2410'].get_target.return_value = make_target(TARGET_MOVING, 80)

        result = ClassificationResult(
            top_class="Zipper (clothing)", confidence=0.7,
            category=CATEGORY_ZIPPER, is_zipper=True
        )
        mock_components['classifier'].classify.return_value = result
        mock_components['classifier'].has_consensus.return_value = True

        engine._handle_validating()
        assert engine.state == State.PRE_ALERT

    def test_threat_consensus_transitions_to_pre_alert(self, engine, mock_components):
        """VALIDATING → PRE_ALERT when threat audio consensus reached."""
        engine._transition(State.VALIDATING)
        mock_components['ld2410'].get_target.return_value = make_target(TARGET_MOVING, 120)

        result = ClassificationResult(
            top_class="Walk, footsteps", confidence=0.8, category=CATEGORY_THREAT
        )
        mock_components['classifier'].classify.return_value = result
        mock_components['classifier'].has_consensus.side_effect = \
            lambda cat: cat == "threat"

        engine._handle_validating()
        assert engine.state == State.PRE_ALERT

    def test_neutral_audio_stays_validating(self, engine, mock_components):
        """VALIDATING stays when audio is neutral (wind, rain)."""
        engine._transition(State.VALIDATING)
        mock_components['ld2410'].get_target.return_value = make_target(TARGET_MOVING, 150)

        result = ClassificationResult(
            top_class="Wind", confidence=0.9, category=CATEGORY_NEUTRAL
        )
        mock_components['classifier'].classify.return_value = result
        engine._handle_validating()
        assert engine.state == State.VALIDATING

    def test_target_lost_returns_to_watching(self, engine, mock_components):
        """VALIDATING → WATCHING when target disappears and timeout."""
        engine._transition(State.VALIDATING)
        mock_components['ld2410'].get_target.return_value = TargetData()  # no target
        engine._state_entered_at = time.monotonic() - 10
        engine._handle_validating()
        assert engine.state == State.WATCHING


class TestPreAlertState:
    def test_ble_phone_suppresses_to_sleeping(self, engine, mock_components):
        """PRE_ALERT → SLEEPING when resident phone detected."""
        engine._transition(State.PRE_ALERT)
        mock_components['resident'].is_nearby.return_value = True
        engine._handle_pre_alert()
        assert engine.state == State.SLEEPING

    def test_manual_disarm_returns_to_sleeping(self, engine, mock_components):
        """PRE_ALERT → SLEEPING when manual disarm requested."""
        engine._transition(State.PRE_ALERT)
        engine.request_disarm()
        engine._handle_pre_alert()
        assert engine.state == State.SLEEPING

    def test_timeout_escalates_to_alert(self, engine, mock_components):
        """PRE_ALERT → ALERT when disarm window expires."""
        engine._transition(State.PRE_ALERT)
        engine._state_entered_at = time.monotonic() - 10  # force timeout
        engine._handle_pre_alert()
        assert engine.state == State.ALERT

    def test_pre_alert_starts_deterrence(self, engine, mock_components):
        """PRE_ALERT activates deterrence level 2."""
        engine._transition(State.PRE_ALERT)
        engine._handle_pre_alert()
        mock_components['deterrence'].set_level.assert_called()


class TestAlertState:
    def test_alert_activates_deterrence_and_transitions(self, engine, mock_components):
        """ALERT → DETERRING with deterrence level 3."""
        engine._transition(State.ALERT)
        engine._handle_alert()
        assert engine.state == State.DETERRING
        mock_components['deterrence'].set_level.assert_called_with(3)


class TestDeterringState:
    def test_target_gone_transitions_to_cooldown(self, engine, mock_components):
        """DETERRING → COOLDOWN when no target for timeout."""
        engine._transition(State.DETERRING)
        mock_components['ld2410'].get_target.return_value = TargetData()  # no target
        engine._state_entered_at = time.monotonic() - 60
        engine._handle_deterring()
        assert engine.state == State.COOLDOWN

    def test_target_persists_escalates_deterrence(self, engine, mock_components):
        """DETERRING escalates if target still in perimeter."""
        engine._transition(State.DETERRING)
        mock_components['ld2410'].get_target.return_value = make_target(TARGET_MOVING, 80)
        mock_components['deterrence'].current_level = 3
        engine._state_entered_at = time.monotonic() - 15
        engine._handle_deterring()
        mock_components['deterrence'].escalate.assert_called()

    def test_manual_disarm_during_deterring(self, engine, mock_components):
        """DETERRING → SLEEPING on manual disarm."""
        engine._transition(State.DETERRING)
        engine.request_disarm()
        engine._handle_deterring()
        assert engine.state == State.SLEEPING


class TestCooldownState:
    def test_cooldown_expires_to_sleeping(self, engine, mock_components):
        """COOLDOWN → SLEEPING after timeout."""
        engine._transition(State.COOLDOWN)
        engine._state_entered_at = time.monotonic() - 120
        engine._handle_cooldown()
        assert engine.state == State.SLEEPING

    def test_target_returns_re_escalates(self, engine, mock_components):
        """COOLDOWN → DETERRING if target returns."""
        engine._transition(State.COOLDOWN)
        mock_components['ld2410'].get_target.return_value = make_target(TARGET_MOVING, 100)
        engine._handle_cooldown()
        assert engine.state == State.DETERRING


# ─── Status API Test ─────────────────────────────────────────────────────────

class TestStatusAPI:
    def test_get_status_returns_dict(self, engine, mock_components):
        status = engine.get_status()
        assert 'state' in status
        assert 'armed' in status
        assert 'resident_nearby' in status
        assert 'deterrence_level' in status
        assert status['state'] == 'sleeping'

    def test_armed_status(self, engine):
        assert engine.is_armed is True
        engine.set_armed(False)
        assert engine.is_armed is False


# ─── Full Scenario Tests ────────────────────────────────────────────────────

class TestFullScenarios:
    def test_intruder_full_flow(self, engine, mock_components):
        """Full scenario: intruder approaches → zipper → alarm."""
        # 1. Microwave fires
        engine._on_microwave_motion()
        engine._handle_sleeping()
        assert engine.state == State.WATCHING

        # 2. LD2410 sees target at 100cm
        mock_components['ld2410'].get_target.return_value = make_target(TARGET_MOVING, 100)
        engine._handle_watching()
        assert engine.state == State.VALIDATING

        # 3. Zipper detected
        result = ClassificationResult(is_zipper=True, confidence=0.7, category=CATEGORY_ZIPPER)
        mock_components['classifier'].classify.return_value = result
        mock_components['classifier'].has_consensus.side_effect = \
            lambda cat: cat == "zipper"
        engine._handle_validating()
        assert engine.state == State.PRE_ALERT

        # 4. No BLE phone, disarm expires
        engine._state_entered_at = time.monotonic() - 20
        engine._handle_pre_alert()
        assert engine.state == State.ALERT

        # 5. Full deterrence
        engine._handle_alert()
        assert engine.state == State.DETERRING

    def test_resident_returns_without_phone(self, engine, mock_components):
        """Resident approaches without phone → disarms manually."""
        engine._on_microwave_motion()
        engine._handle_sleeping()
        mock_components['ld2410'].get_target.return_value = make_target(TARGET_MOVING, 120)
        engine._handle_watching()
        assert engine.state == State.VALIDATING

        # Sustained presence (5s in danger zone)
        mock_components['ld2410'].get_target.return_value = make_target(TARGET_MOVING, 60)
        engine._state_entered_at = time.monotonic() - 6
        engine._handle_validating()
        assert engine.state == State.PRE_ALERT

        # Resident disarms manually
        engine.request_disarm()
        engine._handle_pre_alert()
        assert engine.state == State.SLEEPING

    def test_false_alarm_wind(self, engine, mock_components):
        """Wind triggers microwave but no LD2410 confirmation → back to sleep."""
        engine._on_microwave_motion()
        engine._handle_sleeping()
        assert engine.state == State.WATCHING

        # No LD2410 target → timeout
        engine._state_entered_at = time.monotonic() - 15
        engine._handle_watching()
        assert engine.state == State.SLEEPING
