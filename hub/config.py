"""
CampGuard — Centralized Configuration
======================================
All tunable parameters for the sensor fusion pipeline,
distance gates, audio classification, deterrence, and
resident recognition.
"""

# ─── LD2410 mmWave Distance Gates ────────────────────────────────────────────
# Each gate = 75 cm.  Index → (min_cm, max_cm)
# Gate 0: 0-75cm  |  Gate 1: 75-150cm  |  Gate 2: 150-225cm  | ...
GATE_RESOLUTION_CM = 75
TOTAL_GATES = 9

# Zone definitions (gate index boundaries, inclusive)
ZONE_CRITICAL = (0, 0)    # 0-75 cm — touching / cutting tent
ZONE_DANGER   = (1, 1)    # 75-150 cm — standing at tent wall
ZONE_WARNING  = (2, 2)    # 150-225 cm — approaching
ZONE_WATCH    = (3, 5)    # 225-450 cm — general activity
ZONE_IGNORE   = (6, 8)    # 450-675 cm — too far, likely passersby

# Perimeter threshold: gates 0-2 (≤225 cm) trigger validation
PERIMETER_MAX_GATE = 2
PERIMETER_MAX_CM = (PERIMETER_MAX_GATE + 1) * GATE_RESOLUTION_CM  # 225 cm

# Per-gate sensitivity (moving, stationary).  0 = disabled, 100 = max.
GATE_SENSITIVITY = {
    #  gate: (moving, stationary)
    0: (90, 90),   # CRITICAL
    1: (80, 80),   # DANGER
    2: (70, 60),   # WARNING
    3: (40, 30),   # WATCH
    4: (40, 30),
    5: (40, 30),
    6: (0,  0),    # IGNORE (disabled)
    7: (0,  0),
    8: (0,  0),
}

# Max detection distance (in gates) — gates beyond this are ignored by sensor
LD2410_MAX_MOVING_GATE = 5
LD2410_MAX_STATIC_GATE = 5
LD2410_NO_ONE_DURATION_S = 5  # seconds before "no target" declared

# ─── LD2410 UART ─────────────────────────────────────────────────────────────
LD2410_BAUD_RATE = 256_000
LD2410_SERIAL_PORTS = ["/dev/ttyAMA0", "/dev/serial0"]

# ─── RCWL-0516 Microwave Sensor ─────────────────────────────────────────────
RCWL0516_GPIO_PIN = 17        # BCM numbering — physical pin 11
RCWL0516_DEBOUNCE_MS = 500    # ignore re-triggers within this window

# ─── Microphone (Audio Capture) ──────────────────────────────────────────────
MIC_SAMPLE_RATE = 16_000      # Hz — YAMNet requirement
MIC_CHANNELS = 1              # mono
MIC_BUFFER_SECONDS = 30       # circular buffer size
MIC_FRAME_DURATION_S = 0.96   # YAMNet input frame length

# ─── Audio Classification (YAMNet) ──────────────────────────────────────────
YAMNET_MODEL_PATH = "hub/audio/yamnet.tflite"
YAMNET_LABELS_PATH = "hub/audio/yamnet_class_map.csv"

# Class index in YAMNet for zipper sound
YAMNET_ZIPPER_CLASS = 372

# Threat category mapping: YAMNet class display_name → category
# Categories: THREAT, NEUTRAL, ZIPPER, HUMAN_PRESENCE
THREAT_AUDIO_CLASSES = {
    "Walk, footsteps",
    "Run",
    "Shuffling",
    "Scissors",
    "Tap",
    "Knock",
}
NEUTRAL_AUDIO_CLASSES = {
    "Wind",
    "Rain",
    "Rain on surface",
    "Raindrop",
    "Bird",
    "Bird vocalization, bird call, bird song",
    "Insect",
    "Cricket",
    "Rustling leaves",
}

CLASSIFIER_CONFIDENCE_THRESHOLD = 0.60   # minimum score to consider
CLASSIFIER_ZIPPER_THRESHOLD = 0.50       # lower bar for zipper (distinctive)
CLASSIFIER_CONSENSUS_FRAMES = 3          # consecutive frames needed
CLASSIFIER_CONSENSUS_WINDOW = 4          # out of last N frames

# ─── Threat Engine — State Machine Timeouts ──────────────────────────────────
WATCHING_TIMEOUT_S = 10       # WATCHING → SLEEPING if no LD2410 confirm
VALIDATING_TIMEOUT_S = 15     # VALIDATING → WATCHING if audio unclear
PRE_ALERT_DISARM_S = 15       # disarm countdown before escalating to ALERT
DETERRING_NO_TARGET_S = 30    # DETERRING → COOLDOWN if target gone
COOLDOWN_DURATION_S = 60      # COOLDOWN → SLEEPING

# ─── Resident Recognition (BLE Phone Beacon) ────────────────────────────────
# The resident's phone runs a BLE beacon app broadcasting this Service UUID.
RESIDENT_BLE_UUID = "0000abcd-0000-1000-8000-00805f9b34fb"

# RSSI threshold: higher (less negative) = closer.
# -60 dBm ≈ 3-5 meters in open air.
RESIDENT_RSSI_NEARBY = -60      # dBm — "resident is near the tent"
RESIDENT_RSSI_INSIDE = -35      # dBm — "phone is inside the tent"
RESIDENT_HYSTERESIS_SCANS = 3   # consecutive scans to confirm presence
BLE_SCAN_INTERVAL_S = 2.0       # how often to scan for resident phone

# ─── Ghost Presence — Deterrence Audio ───────────────────────────────────────
SOUNDS_DIR = "hub/audio/sounds"

# Escalation levels
DETERRENCE_LEVELS = {
    1: {
        "name": "passive_sleep",
        "description": "Snoring, heavy breathing — someone's asleep",
        "volume": 0.35,      # 0.0 – 1.0  (pygame scale)
        "sounds_subdir": "sleep",
        "interval_range": (8, 30),   # seconds between clips
        "silence_chance": 0.2,       # 20% chance of silence gap
        "silence_range": (30, 120),  # silence gap duration
    },
    2: {
        "name": "light_sleep",
        "description": "Coughing, throat clearing, bed shifting",
        "volume": 0.50,
        "sounds_subdir": "stir",
        "interval_range": (5, 15),
        "silence_chance": 0.1,
        "silence_range": (10, 40),
    },
    3: {
        "name": "waking_up",
        "description": "Yawning, stretching, sleepy mumble",
        "volume": 0.70,
        "sounds_subdir": "wake",
        "interval_range": (3, 10),
        "silence_chance": 0.05,
        "silence_range": (5, 15),
    },
    4: {
        "name": "alert_vocal",
        "description": "Who's there?!, aggressive cough, movement",
        "volume": 0.90,
        "sounds_subdir": "alert",
        "interval_range": (2, 6),
        "silence_chance": 0.0,
        "silence_range": (0, 0),
    },
}

# Time-of-day baseline deterrence level (when system is armed but idle)
# These play periodically to give impression of occupied tent
NIGHT_HOURS = (22, 6)    # 22:00 – 06:00
EVENING_HOURS = (18, 22)  # 18:00 – 22:00
MORNING_HOURS = (6, 9)    # 06:00 – 09:00

BASELINE_LEVEL_NIGHT = 1     # passive snoring
BASELINE_LEVEL_EVENING = 2   # light activity
BASELINE_LEVEL_MORNING = 2

# ─── Speaker ─────────────────────────────────────────────────────────────────
SPEAKER_SAMPLE_RATE = 44_100
