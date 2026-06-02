"""
Threat Engine — Sensor Fusion State Machine
=============================================
Central decision engine that fuses data from all sensors:
  RCWL-0516 (microwave) → LD2410 (mmWave) → Microphone (audio AI)

State flow:
  SLEEPING → WATCHING → VALIDATING → PRE_ALERT → ALERT → DETERRING → COOLDOWN

Includes resident phone BLE recognition and manual disarm window.

Usage:
    engine = ThreatEngine(rcwl, ld2410, mic, speaker, classifier,
                          deterrence, resident_monitor)
    engine.start()
    ...
    engine.request_disarm()   # resident presses button
    ...
    engine.stop()
"""

import time
import enum
import threading
import logging
from typing import Optional, Callable

from hub.database_manager import log_event

logger = logging.getLogger(__name__)


class State(enum.Enum):
    SLEEPING   = "sleeping"
    WATCHING   = "watching"
    VALIDATING = "validating"
    PRE_ALERT  = "pre_alert"
    ALERT      = "alert"
    DETERRING  = "deterring"
    COOLDOWN   = "cooldown"


class ThreatEngine:
    """Sensor fusion state machine for camping security."""

    def __init__(self, rcwl0516, ld2410, microphone, speaker,
                 classifier, deterrence, resident_monitor,
                 on_state_change: Optional[Callable] = None):
        """
        Args:
            rcwl0516: RCWL0516 sensor instance.
            ld2410: LD2410 sensor instance.
            microphone: Microphone instance.
            speaker: Speaker instance.
            classifier: AudioClassifier instance.
            deterrence: DeterrenceEngine instance.
            resident_monitor: ResidentMonitor instance.
            on_state_change: Optional callback(old_state, new_state) for UI updates.
        """
        self._rcwl = rcwl0516
        self._ld2410 = ld2410
        self._mic = microphone
        self._speaker = speaker
        self._classifier = classifier
        self._deterrence = deterrence
        self._resident = resident_monitor
        self._on_state_change = on_state_change

        # State
        self._state = State.SLEEPING
        self._state_entered_at = time.monotonic()
        self._armed = True
        self._disarm_requested = False
        self._microwave_triggered = False
        self._lock = threading.Lock()

        # Thread
        self._thread: Optional[threading.Thread] = None
        self._running = False

        # Import timeouts from config
        from hub.config import (
            WATCHING_TIMEOUT_S, VALIDATING_TIMEOUT_S, PRE_ALERT_DISARM_S,
            DETERRING_NO_TARGET_S, COOLDOWN_DURATION_S, PERIMETER_MAX_GATE,
        )
        self._watching_timeout = WATCHING_TIMEOUT_S
        self._validating_timeout = VALIDATING_TIMEOUT_S
        self._pre_alert_disarm = PRE_ALERT_DISARM_S
        self._deterring_no_target = DETERRING_NO_TARGET_S
        self._cooldown_duration = COOLDOWN_DURATION_S
        self._perimeter_gate = PERIMETER_MAX_GATE

    # ─── Public API ──────────────────────────────────────────────────────

    def start(self):
        """Start the threat engine loop."""
        self._running = True
        # Register RCWL-0516 callback
        self._rcwl.start(on_motion=self._on_microwave_motion)
        self._thread = threading.Thread(target=self._engine_loop, daemon=True, name="threat_engine")
        self._thread.start()
        logger.info("ThreatEngine started in state: %s", self._state.value)

    def stop(self):
        """Stop the engine and all deterrence."""
        self._running = False
        self._deterrence.stop()
        if self._thread:
            self._thread.join(timeout=3)
        logger.info("ThreatEngine stopped")

    def request_disarm(self):
        """Called when resident presses disarm button or uses web UI."""
        with self._lock:
            self._disarm_requested = True
            logger.info("Disarm requested")

    def set_armed(self, armed: bool):
        """Arm or disarm the system."""
        with self._lock:
            self._armed = armed
            if not armed:
                self._deterrence.set_level(0)
                self._transition(State.SLEEPING)
            logger.info("System %s", "ARMED" if armed else "DISARMED")

    @property
    def state(self) -> State:
        with self._lock:
            return self._state

    @property
    def state_name(self) -> str:
        return self.state.value

    @property
    def is_armed(self) -> bool:
        with self._lock:
            return self._armed

    def get_status(self) -> dict:
        """Get current engine status for dashboard."""
        with self._lock:
            target = self._ld2410.get_target()
            return {
                "state": self._state.value,
                "armed": self._armed,
                "resident_nearby": self._resident.is_nearby(),
                "phone_in_tent": self._resident.is_phone_in_tent(),
                "deterrence_level": self._deterrence.current_level,
                "ld2410_target": {
                    "has_target": target.has_target if target else False,
                    "state": target.state_name if target else "none",
                    "closest_cm": target.closest_distance_cm if target else 0,
                    "closest_gate": target.closest_gate if target else -1,
                } if target else None,
                "microwave_active": self._rcwl.read() if hasattr(self._rcwl, 'read') else False,
                "mic_rms": self._mic.get_rms(),
            }

    # ─── State Machine ───────────────────────────────────────────────────

    def _transition(self, new_state: State):
        """Transition to a new state."""
        old = self._state
        if old == new_state:
            return
        self._state = new_state
        self._state_entered_at = time.monotonic()
        logger.info("State: %s → %s", old.value, new_state.value)
        log_event("state_change", details={"from": old.value, "to": new_state.value})
        if self._on_state_change:
            try:
                self._on_state_change(old, new_state)
            except Exception as e:
                logger.error("State change callback error: %s", e)

    def _time_in_state(self) -> float:
        """Seconds since entering the current state."""
        return time.monotonic() - self._state_entered_at

    def _on_microwave_motion(self):
        """RCWL-0516 interrupt callback."""
        with self._lock:
            self._microwave_triggered = True
            logger.debug("Microwave motion detected")

    def _engine_loop(self):
        """Main state machine loop — runs at ~4 Hz."""
        while self._running:
            try:
                with self._lock:
                    if not self._armed:
                        time.sleep(1)
                        continue

                state = self._state

                if state == State.SLEEPING:
                    self._handle_sleeping()
                elif state == State.WATCHING:
                    self._handle_watching()
                elif state == State.VALIDATING:
                    self._handle_validating()
                elif state == State.PRE_ALERT:
                    self._handle_pre_alert()
                elif state == State.ALERT:
                    self._handle_alert()
                elif state == State.DETERRING:
                    self._handle_deterring()
                elif state == State.COOLDOWN:
                    self._handle_cooldown()

            except Exception as e:
                logger.error("Engine loop error: %s", e)

            time.sleep(0.25)  # ~4 Hz tick rate

    # ─── State Handlers ──────────────────────────────────────────────────

    def _handle_sleeping(self):
        """SLEEPING: Wait for RCWL-0516 microwave trigger."""
        with self._lock:
            triggered = self._microwave_triggered
            self._microwave_triggered = False

        if triggered:
            # Check if resident is nearby — skip if so
            if self._resident.is_nearby():
                logger.debug("Microwave trigger suppressed — resident nearby")
                return

            log_event("motion", sensor_source="rcwl0516")
            self._classifier.reset_consensus()
            self._transition(State.WATCHING)

    def _handle_watching(self):
        """WATCHING: RCWL-0516 fired — check LD2410 for target in perimeter."""
        target = self._ld2410.get_target()

        if target and target.in_perimeter(self._perimeter_gate):
            log_event("presence", sensor_source="ld2410",
                      threat_level="warning",
                      details={"distance_cm": target.closest_distance_cm,
                               "gate": target.closest_gate,
                               "state": target.state_name})
            self._transition(State.VALIDATING)
            return

        # Timeout — no confirmation from LD2410
        if self._time_in_state() > self._watching_timeout:
            logger.debug("WATCHING timeout — no LD2410 confirmation")
            self._transition(State.SLEEPING)

    def _handle_validating(self):
        """VALIDATING: LD2410 confirmed target — run audio classification."""
        # Keep checking LD2410
        target = self._ld2410.get_target()
        if not target or not target.has_target:
            if self._time_in_state() > self._validating_timeout:
                logger.debug("VALIDATING timeout — target lost")
                self._transition(State.WATCHING)
            return

        # Run audio classification
        frame = self._mic.get_frame()
        result = self._classifier.classify(frame)

        # Zipper detected — immediate escalation
        if result.is_zipper and self._classifier.has_consensus("zipper"):
            log_event("zipper", sensor_source="microphone",
                      threat_level="critical",
                      details={"confidence": result.confidence,
                               "distance_cm": target.closest_distance_cm})
            self._transition(State.PRE_ALERT)
            return

        # Threat sound (footsteps, etc.) with consensus
        if self._classifier.has_consensus("threat"):
            log_event("audio", sensor_source="microphone",
                      threat_level="danger",
                      details={"class": result.top_class,
                               "confidence": result.confidence})
            self._transition(State.PRE_ALERT)
            return

        # Sustained presence in perimeter (even without audio confirmation)
        if target.in_perimeter(1) and self._time_in_state() > 5:
            # Someone in DANGER zone for 5+ seconds
            log_event("presence", sensor_source="ld2410",
                      threat_level="danger",
                      details={"sustained_seconds": self._time_in_state(),
                               "distance_cm": target.closest_distance_cm})
            self._transition(State.PRE_ALERT)
            return

        # Timeout
        if self._time_in_state() > self._validating_timeout:
            logger.debug("VALIDATING timeout — no audio confirmation")
            self._transition(State.WATCHING)

    def _handle_pre_alert(self):
        """PRE_ALERT: Check BLE phone, then run disarm countdown."""
        # Check 1: Is resident's phone nearby?
        if self._resident.is_nearby():
            log_event("resident_detected", sensor_source="ble",
                      details={"rssi": self._resident.get_last_rssi()})
            logger.info("PRE_ALERT suppressed — resident phone detected")
            self._deterrence.set_level(0)
            self._transition(State.SLEEPING)
            return

        # Start light deterrence (waking up sounds)
        if self._deterrence.current_level < 2:
            self._deterrence.set_level(2)

        # Play warning beep for resident who might not have phone
        elapsed = self._time_in_state()
        if elapsed < 1:
            # First entry — play subtle warning
            log_event("alert", threat_level="pre_alert",
                      details={"disarm_seconds": self._pre_alert_disarm})

        # Check for manual disarm
        with self._lock:
            if self._disarm_requested:
                self._disarm_requested = False
                log_event("disarm", details={"method": "manual", "elapsed": elapsed})
                logger.info("Manual disarm accepted (%.1fs)", elapsed)
                self._deterrence.set_level(0)
                self._transition(State.SLEEPING)
                return

        # Countdown expired — escalate to full alert
        if elapsed > self._pre_alert_disarm:
            logger.warning("Disarm window expired — escalating to ALERT")
            self._transition(State.ALERT)

    def _handle_alert(self):
        """ALERT: Full threat confirmed — activate deterrence."""
        log_event("alert", threat_level="alert",
                  details={"deterrence_level": 3})

        # Start at level 3 (waking up / verbal)
        self._deterrence.set_level(3)
        self._transition(State.DETERRING)

    def _handle_deterring(self):
        """DETERRING: Active deterrence — escalate if target persists."""
        target = self._ld2410.get_target()

        if target and target.in_perimeter(self._perimeter_gate):
            # Target still present — consider escalating
            if self._time_in_state() > 10 and self._deterrence.current_level < 4:
                self._deterrence.escalate()
                log_event("deterrence", details={"level": self._deterrence.current_level})
        else:
            # Target gone — start cooldown countdown
            if self._time_in_state() > self._deterring_no_target:
                logger.info("Target gone for %ds — entering cooldown", self._deterring_no_target)
                self._deterrence.de_escalate()
                self._transition(State.COOLDOWN)

        # Check for manual disarm during deterrence
        with self._lock:
            if self._disarm_requested:
                self._disarm_requested = False
                log_event("disarm", details={"method": "manual_during_deterrence"})
                self._deterrence.set_level(0)
                self._transition(State.SLEEPING)

    def _handle_cooldown(self):
        """COOLDOWN: Post-alert wind-down period."""
        # Gradually reduce deterrence
        if self._deterrence.current_level > 1:
            self._deterrence.de_escalate()

        if self._time_in_state() > self._cooldown_duration:
            self._deterrence.set_level(0)
            self._transition(State.SLEEPING)

        # But re-escalate if target returns
        target = self._ld2410.get_target()
        if target and target.in_perimeter(self._perimeter_gate):
            logger.info("Target returned during cooldown — re-escalating")
            self._transition(State.DETERRING)
