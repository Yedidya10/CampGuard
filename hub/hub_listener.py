import asyncio
from bleak import BleakScanner
from pygame import mixer  # Audio library

# Configuration
TARGET_NAME = "CampGuard_Sentinel"
ALARM_SOUND_FILE = "alarm.wav" # Ensure this file exists in the same folder

# Initialize the audio mixer
mixer.init()
try:
    alert_sound = mixer.Sound(ALARM_SOUND_FILE)
except:
    print(f"⚠️ Warning: Could not find {ALARM_SOUND_FILE}. Audio will be disabled.")
    alert_sound = None

def detection_callback(device, advertisement_data):
    """
    Triggered when a BLE packet is received.
    If it's our Sentinel, play the alarm sound.
    """
    if device.name == TARGET_NAME:
        print(f"🚨 ALERT: Motion detected on {device.address}")
        
        # Play the sound if available
        if alert_sound:
            alert_sound.play()
            
        print(f"Signal Strength (RSSI): {advertisement_data.rssi} dBm")
        print("-" * 30)

async def main():
    """
    Main hub loop
    """
    print(f"🔍 CampGuard Hub Active. Listening for: {TARGET_NAME}")
    
    scanner = BleakScanner(detection_callback)
    
    async with scanner:
        while True:
            await asyncio.sleep(1.0)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nHub system terminated.")