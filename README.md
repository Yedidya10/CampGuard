# CampGuard ⛺🛡️
Modular Camping Security System — Sensor Fusion & Audio Deterrence.

## MVP Focus: Human Threat Detection
Four sensors fused on a Raspberry Pi 4 hub to detect and deter intruders:

| Sensor | Role | Interface |
|--------|------|-----------|
| **RCWL-0516** (Microwave) | Broad 360° wake trigger | GPIO 17 |
| **LD2410** (mmWave Radar) | Precision distance validation | UART 256kbps |
| **USB Microphone** | Audio classification (footsteps, zipper) | USB Audio |
| **Speaker** | Ghost Presence deterrence | 3.5mm jack |

## Architecture

### 3-Layer Detection Pipeline
```
SLEEPING ──[microwave]──► WATCHING ──[mmWave ≤1.5m]──► VALIDATING
                                                           │
                                          [zipper/threat audio consensus]
                                                           ▼
COOLDOWN ◄── DETERRING ◄── ALERT ◄──timeout── PRE_ALERT
                                                  │
                                        [BLE phone found] → SLEEPING
                                        [manual disarm]   → SLEEPING
```

### Resident Recognition (BLE Phone)
The resident's phone broadcasts a BLE Service UUID via a beacon app.
The hub detects it via RSSI — if the phone is nearby, alarms are suppressed.
If the phone is left in the tent, a 15-second disarm window allows manual override.

### Ghost Presence Deterrence
Camping-appropriate human sounds only — snoring, coughing, yawning, "Who's there?!".
Four escalation levels with randomized timing to avoid pattern recognition.

### Distance Gates (LD2410)
| Gate | Distance | Zone | Action |
|------|----------|------|--------|
| 0 | 0–75 cm | CRITICAL | Immediate escalation |
| 1 | 75–150 cm | DANGER | Confirm + escalate |
| 2 | 150–225 cm | WARNING | Validate with audio AI |
| 3–5 | 225–450 cm | WATCH | Log only |
| 6–8 | 450–675 cm | IGNORE | Disabled |

## Project Structure
```
hub/
  hub_main.py            # Main orchestrator + Flask web dashboard
  config.py              # Centralized configuration
  threat_engine.py       # Sensor fusion state machine
  resident_monitor.py    # BLE phone proximity detection
  database_manager.py    # SQLite event logging
  sensors/
    rcwl0516.py          # Microwave GPIO driver
    ld2410.py            # mmWave UART driver
    microphone.py        # Audio capture (16kHz mono)
    speaker.py           # Audio playback (pygame)
  audio/
    classifier.py        # YAMNet TFLite audio classification
    deterrence.py        # Ghost Presence engine
    sounds/              # WAV files (sleep/, stir/, wake/, alert/)
sentinel/                # [Roadmap] ESP32-C3 zipper nodes
tools/
  ld2410_monitor.py      # LD2410 real-time debug dashboard
tests/
  test_threat_engine.py  # State machine unit tests (56 tests)
  test_resident_monitor.py
  test_audio_classifier.py
  test_ld2410.py         # Hardware tests
  test_microphone.py
  test_speaker.py
  test_ble_sentinel.py
  test_system.py
```

## Setup Instructions
1. Navigate to project root: `cd CampGuard`
2. Create virtual environment: `python3 -m venv .venv && source .venv/bin/activate`
3. Install dependencies: `pip install flask bleak pyserial sounddevice numpy pygame tflite-runtime`
4. Download YAMNet model: place `yamnet.tflite` and `yamnet_class_map.csv` in `hub/audio/`
5. Add WAV sound files to `hub/audio/sounds/{sleep,stir,wake,alert}/`
6. Run: `cd hub && python hub_main.py`
7. Open dashboard: `http://<pi-ip>:5000`

## Running Tests
```bash
source .venv/bin/activate
# Unit tests (no hardware needed)
pytest tests/test_threat_engine.py tests/test_resident_monitor.py tests/test_audio_classifier.py -v
# Hardware tests (on Raspberry Pi with sensors connected)
pytest -m hardware -v
```

## Roadmap
- **Sentinel nodes**: XIAO ESP32-C3 with BMA400 accelerometer for zipper motion detection (BLE)
- **Animal detection**: Sensor fusion for wildlife deterrence
- **Mobile app**: Companion BLE beacon + push notifications
- **Solar power**: Off-grid power management

## Hardware Specifications
- **Hub**: Raspberry Pi 4
- **Microwave**: RCWL-0516 (GPIO 17)
- **mmWave**: LD2410 (UART /dev/ttyAMA0 @ 256000 baud)
- **Microphone**: USB audio input (16kHz mono)
- **Speaker**: 3.5mm audio jack
- **[Roadmap] Sentinel**: XIAO ESP32-C3 + BMA400 + 150mAh LiPo