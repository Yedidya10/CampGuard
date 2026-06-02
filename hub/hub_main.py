"""
CampGuard Hub — Main Orchestrator
====================================
Initializes all sensors, starts the threat engine state machine,
and serves the web dashboard.

Sensors:
  - RCWL-0516 (microwave motion — GPIO)
  - LD2410 (mmWave radar — UART)
  - USB Microphone (audio capture)
  - Speaker (deterrence playback)

Intelligence:
  - YAMNet audio classifier (zipper, footsteps, etc.)
  - Ghost Presence deterrence engine
  - Resident phone BLE recognition

Usage:
    cd hub/
    python hub_main.py
"""

import sys
import signal
import logging
import threading
from flask import Flask, render_template_string, redirect, url_for, jsonify

# ─── Logging ─────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)-18s] %(levelname)-7s %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("campguard")

# ─── Imports ─────────────────────────────────────────────────────────────────

from database_manager import (
    init_db, get_armed_status, set_armed_status,
    log_event, get_recent_events, get_recent_alerts,
)
from config import (
    RCWL0516_GPIO_PIN, RCWL0516_DEBOUNCE_MS,
    LD2410_BAUD_RATE, GATE_SENSITIVITY,
    LD2410_MAX_MOVING_GATE, LD2410_MAX_STATIC_GATE, LD2410_NO_ONE_DURATION_S,
    MIC_SAMPLE_RATE, MIC_CHANNELS, MIC_BUFFER_SECONDS, MIC_FRAME_DURATION_S,
    SPEAKER_SAMPLE_RATE,
    RESIDENT_BLE_UUID, RESIDENT_RSSI_NEARBY, RESIDENT_RSSI_INSIDE,
    RESIDENT_HYSTERESIS_SCANS, BLE_SCAN_INTERVAL_S,
)
from sensors.rcwl0516 import RCWL0516
from sensors.ld2410 import LD2410
from sensors.microphone import Microphone
from sensors.speaker import Speaker
from audio.classifier import AudioClassifier
from audio.deterrence import DeterrenceEngine
from resident_monitor import ResidentMonitor
from threat_engine import ThreatEngine

# ─── Initialize Components ──────────────────────────────────────────────────

init_db()

# Sensors
rcwl = RCWL0516(gpio_pin=RCWL0516_GPIO_PIN, debounce_ms=RCWL0516_DEBOUNCE_MS)
ld2410 = LD2410(baud=LD2410_BAUD_RATE)
mic = Microphone(sample_rate=MIC_SAMPLE_RATE, channels=MIC_CHANNELS,
                 buffer_seconds=MIC_BUFFER_SECONDS, frame_duration=MIC_FRAME_DURATION_S)
speaker = Speaker(sample_rate=SPEAKER_SAMPLE_RATE)

# Audio intelligence
classifier = AudioClassifier()
deterrence = DeterrenceEngine(speaker)

# Resident recognition
resident = ResidentMonitor(
    target_uuid=RESIDENT_BLE_UUID,
    rssi_nearby=RESIDENT_RSSI_NEARBY,
    rssi_inside=RESIDENT_RSSI_INSIDE,
    hysteresis_scans=RESIDENT_HYSTERESIS_SCANS,
    scan_interval=BLE_SCAN_INTERVAL_S,
)

# Threat engine (core state machine)
engine = ThreatEngine(
    rcwl0516=rcwl,
    ld2410=ld2410,
    microphone=mic,
    speaker=speaker,
    classifier=classifier,
    deterrence=deterrence,
    resident_monitor=resident,
)

# ─── Flask Web Dashboard ────────────────────────────────────────────────────

app = Flask(__name__)

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
    <title>CampGuard Dashboard</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta charset="utf-8">
    <style>
        * { box-sizing: border-box; }
        body { font-family: 'Segoe UI', Tahoma, sans-serif; text-align: center;
               background: #0a0a0a; color: #e0e0e0; margin: 0; padding: 15px; }

        .header { font-size: 1.8em; margin: 10px 0; }
        .card { background: #1a1a1a; padding: 20px; border-radius: 12px;
                margin: 12px auto; max-width: 500px;
                box-shadow: 0 4px 12px rgba(0,0,0,0.5); }

        .status-bar { display: flex; justify-content: space-between; align-items: center;
                      padding: 12px; border-radius: 8px; margin-bottom: 15px; font-size: 1.1em; }
        .armed { background: rgba(76,175,80,0.15); border: 1px solid #4caf50; color: #4caf50; }
        .disarmed { background: rgba(244,67,54,0.15); border: 1px solid #f44336; color: #f44336; }

        .state-badge { display: inline-block; padding: 6px 16px; border-radius: 20px;
                       font-weight: bold; font-size: 0.95em; margin: 8px 4px; }
        .state-sleeping { background: #1b5e20; color: #a5d6a7; }
        .state-watching { background: #e65100; color: #ffcc80; }
        .state-validating { background: #f57f17; color: #fff9c4; }
        .state-pre_alert { background: #bf360c; color: #ffccbc; }
        .state-alert, .state-deterring { background: #b71c1c; color: #ef9a9a; }
        .state-cooldown { background: #1a237e; color: #c5cae9; }

        .sensor-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 15px 0; }
        .sensor-item { background: #222; padding: 10px; border-radius: 8px; text-align: center; }
        .sensor-label { font-size: 0.75em; color: #888; text-transform: uppercase; }
        .sensor-value { font-size: 1.3em; font-weight: bold; margin-top: 4px; }

        button { padding: 14px 24px; font-size: 1.1em; cursor: pointer; border-radius: 8px;
                 border: none; width: 100%; font-weight: bold; margin: 5px 0; transition: 0.2s; }
        .btn-arm { background: #4caf50; color: white; }
        .btn-disarm { background: #f44336; color: white; }
        .btn-panic { background: #ff6f00; color: white; font-size: 1.3em; padding: 18px; }

        .event-log { text-align: right; margin-top: 15px; }
        .event-item { background: #1e1e1e; padding: 8px 12px; margin: 4px 0;
                      border-radius: 6px; font-size: 0.85em; display: flex;
                      justify-content: space-between; align-items: center; }
        .event-type { font-weight: bold; }
        .event-time { color: #666; font-size: 0.8em; }

        .deterrence-bar { height: 8px; background: #333; border-radius: 4px; margin: 8px 0; }
        .deterrence-fill { height: 100%; border-radius: 4px; transition: width 0.3s; }
        .det-0 { width: 0%; }
        .det-1 { width: 25%; background: #4caf50; }
        .det-2 { width: 50%; background: #ff9800; }
        .det-3 { width: 75%; background: #f44336; }
        .det-4 { width: 100%; background: #d50000; }
    </style>
</head>
<body>
    <div class="header">⛺ CampGuard Hub</div>

    <div class="card">
        <div class="status-bar {{ 'armed' if status.armed else 'disarmed' }}">
            <span>{{ 'מערכת מחוממשת 🛡️' if status.armed else 'מערכת כבויה 🟢' }}</span>
            <span class="state-badge state-{{ status.state }}">{{ status.state | upper }}</span>
        </div>

        {% if status.armed and status.state in ('pre_alert', 'alert', 'deterring') %}
        <form action="/disarm" method="post">
            <button type="submit" class="btn-panic">⚡ כיבוי אזעקה מיידי</button>
        </form>
        {% endif %}

        <div class="sensor-grid">
            <div class="sensor-item">
                <div class="sensor-label">מיקרוגל</div>
                <div class="sensor-value" style="color: {{ '#f44336' if status.microwave_active else '#4caf50' }}">
                    {{ '🔴 תנועה' if status.microwave_active else '🟢 שקט' }}
                </div>
            </div>
            <div class="sensor-item">
                <div class="sensor-label">mmWave</div>
                <div class="sensor-value">
                    {% if status.ld2410_target and status.ld2410_target.has_target %}
                        <span style="color: #f44336">{{ status.ld2410_target.closest_cm }} ס"מ</span>
                    {% else %}
                        <span style="color: #4caf50">אין יעד</span>
                    {% endif %}
                </div>
            </div>
            <div class="sensor-item">
                <div class="sensor-label">דייר (BLE)</div>
                <div class="sensor-value" style="color: {{ '#4caf50' if status.resident_nearby else '#888' }}">
                    {{ '📱 בקרבת מקום' if status.resident_nearby else '📱 לא נמצא' }}
                </div>
            </div>
            <div class="sensor-item">
                <div class="sensor-label">הרתעה</div>
                <div class="sensor-value">
                    רמה {{ status.deterrence_level }}
                    <div class="deterrence-bar">
                        <div class="deterrence-fill det-{{ status.deterrence_level }}"></div>
                    </div>
                </div>
            </div>
        </div>

        <form action="/toggle" method="post">
            <button type="submit" class="{{ 'btn-disarm' if status.armed else 'btn-arm' }}">
                {{ 'כיבוי מערכת' if status.armed else 'הפעלת מערכת' }}
            </button>
        </form>
    </div>

    <div class="card event-log">
        <h3>אירועים אחרונים</h3>
        {% if events %}
            {% for ev in events %}
            <div class="event-item">
                <span class="event-type">
                    {% if ev.event_type == 'motion' %}🔶 תנועה
                    {% elif ev.event_type == 'presence' %}🔴 נוכחות
                    {% elif ev.event_type == 'zipper' %}🔓 רוכסן!
                    {% elif ev.event_type == 'alert' %}🚨 אזעקה
                    {% elif ev.event_type == 'disarm' %}✅ כיבוי
                    {% elif ev.event_type == 'resident_detected' %}📱 דייר
                    {% elif ev.event_type == 'state_change' %}🔄 מצב
                    {% elif ev.event_type == 'deterrence' %}🔊 הרתעה
                    {% else %}📋 {{ ev.event_type }}
                    {% endif %}
                </span>
                <span class="event-time">{{ ev.timestamp }}</span>
            </div>
            {% endfor %}
        {% else %}
            <p style="color: #555;">אין אירועים עדיין</p>
        {% endif %}
    </div>

    <script>setTimeout(() => location.reload(), 3000);</script>
</body>
</html>
"""


@app.route('/')
def index():
    status = engine.get_status()
    events = get_recent_events(limit=15)
    return render_template_string(HTML_TEMPLATE, status=status, events=events)


@app.route('/toggle', methods=['POST'])
def toggle_system():
    current = engine.is_armed
    engine.set_armed(not current)
    set_armed_status(not current)
    return redirect(url_for('index'))


@app.route('/disarm', methods=['POST'])
def disarm_now():
    """Emergency disarm — used during PRE_ALERT / ALERT / DETERRING."""
    engine.request_disarm()
    return redirect(url_for('index'))


@app.route('/api/status')
def api_status():
    """JSON API for status polling."""
    return jsonify(engine.get_status())


@app.route('/api/events')
def api_events():
    """JSON API for recent events."""
    return jsonify(get_recent_events(limit=30))


# ─── Startup & Shutdown ─────────────────────────────────────────────────────

def start_all():
    """Initialize and start all components."""
    logger.info("=" * 50)
    logger.info("  CampGuard Hub — Starting up")
    logger.info("=" * 50)

    # Start sensors
    ld2410.start()
    logger.info("✅ LD2410 mmWave sensor started")

    # Configure gates
    try:
        ld2410.set_max_distance(LD2410_MAX_MOVING_GATE, LD2410_MAX_STATIC_GATE,
                                LD2410_NO_ONE_DURATION_S)
        ld2410.configure_gates(GATE_SENSITIVITY)
        logger.info("✅ LD2410 gates configured")
    except Exception as e:
        logger.warning("⚠️ LD2410 gate config failed: %s", e)

    mic.start()
    logger.info("✅ Microphone started")

    speaker.start()
    logger.info("✅ Speaker started")

    # Load audio classifier
    if classifier.load():
        logger.info("✅ YAMNet audio classifier loaded")
    else:
        logger.warning("⚠️ YAMNet not loaded — audio classification disabled")

    # Start resident monitor
    resident.start()
    logger.info("✅ Resident BLE monitor started")

    # Start deterrence engine
    deterrence.start()
    logger.info("✅ Deterrence engine started")

    # Start threat engine (also starts RCWL-0516)
    if get_armed_status():
        engine.set_armed(True)
    engine.start()
    logger.info("✅ Threat engine started")

    logger.info("=" * 50)
    logger.info("  All systems operational")
    logger.info("=" * 50)


def stop_all():
    """Gracefully shut down all components."""
    logger.info("Shutting down...")
    engine.stop()
    rcwl.stop()
    ld2410.stop()
    mic.stop()
    speaker.stop()
    resident.stop()
    logger.info("Shutdown complete")


# ─── Main Entry Point ───────────────────────────────────────────────────────

if __name__ == "__main__":
    # Handle Ctrl+C gracefully
    def sigint_handler(sig, frame):
        stop_all()
        sys.exit(0)

    signal.signal(signal.SIGINT, sigint_handler)

    # Start all subsystems
    start_all()

    # Start Flask web server (blocking)
    app.run(host='0.0.0.0', port=5000, debug=False, use_reloader=False)