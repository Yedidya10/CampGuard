#include <Arduino.h>
#include <Wire.h>
#include <BLEDevice.h>
#include <BLEUtils.h>
#include <BLEServer.h>

// Configuration Constants
#define DEVICE_NAME "CampGuard_Sentinel"
#define WAKEUP_PIN GPIO_NUM_2  // Connect BMA400 INT1 to XIAO D2
#define ADVERTISE_DURATION 10000 // Advertise for 10 seconds after wake

/**
 * Initialize BLE and start advertising the movement event
 */
void startBleTransmission() {
    Serial.println("BLE: Starting advertisement...");
    BLEDevice::init(DEVICE_NAME);
    BLEServer *pServer = BLEDevice::createServer();
    BLEAdvertising *pAdvertising = BLEDevice::getAdvertising();
    
    pAdvertising->addServiceUUID(BLEUUID((uint16_t)0x181A)); // Environmental Sensing Service
    pAdvertising->setScanResponse(true);
    
    BLEDevice::startAdvertising();
    delay(ADVERTISE_DURATION); 
    BLEDevice::stopAdvertising();
    Serial.println("BLE: Transmission finished.");
}

/**
 * Configure BMA400 Registers for Ultra-Low Power Motion Detection (Gen1 Interrupt)
 * This allows the sensor to wake the ESP32 only when a specific movement threshold is met.
 */
void setupBma400() {
    // 1. Initialize I2C Communication (SDA=D4, SCL=D5)
    Wire.begin(6, 7); // Using GPIO numbers for XIAO ESP32-C3 D4=6, D5=7
    
    Serial.println("BMA400: Configuring registers...");

    // 2. Soft Reset the sensor to ensure a clean state
    writeRegister(0x7E, 0xB6); 
    delay(50);

    // 3. Set Power Mode to Normal (Required for advanced interrupt features)
    // Register 0x19: ACC_CONFIG0 -> Set to 0x02 (Normal Mode)
    writeRegister(0x19, 0x02);
    delay(10);

    // 4. Configure Generic Interrupt 1 (Gen1) for "Any-Motion" detection
    // Register 0x3F: GEN1INT_CONFIG0 -> Enable X, Y, Z axes (0xE0)
    writeRegister(0x3F, 0xE0); 

    // 5. Set Threshold (Sensitivity)
    // Register 0x41: GEN1INT_THRESHOLD -> Value between 0-255. 
    // Lower = More sensitive. 0x08 is a good starting point for zipper movement.
    writeRegister(0x41, 0x08); 

    // 6. Set Duration (How many samples must exceed threshold)
    // Register 0x43: GEN1INT_DURATION (LSB) -> Set to 0x05 for short vibrations
    writeRegister(0x43, 0x05);

    // 7. Map Generic Interrupt 1 to physical pin INT1
    // Register 0x21: INT1_MAP -> Set bit 2 (0x04) to map Gen1 to INT1 pin
    writeRegister(0x21, 0x04);

    // 8. Enable Gen1 Interrupt globally
    // Register 0x1F: INT_CONFIG0 -> Set bit 2 (0x04) to enable Gen1
    writeRegister(0x1F, 0x04);

    Serial.println("BMA400: Configuration complete. INT1 mapped to D2.");
}

/**
 * Helper function to write a single byte to a sensor register over I2C
 */
void writeRegister(byte reg, byte value) {
    Wire.beginTransmission(0x14); // BMA400 I2C Address
    Wire.write(reg);
    Wire.write(value);
    Wire.endTransmission();
}

void setup() {
    Serial.begin(115200);
    
    // Check the reason for waking up
    esp_sleep_wakeup_cause_t wakeup_reason = esp_sleep_get_wakeup_cause();

    if (wakeup_reason == ESP_SLEEP_WAKEUP_GPIO) {
        Serial.println("System: Woke up by Motion!");
        startBleTransmission();
    } else {
        Serial.println("System: Initial Boot.");
        setupBma400();
    }

    // Prepare for Deep Sleep
    Serial.println("System: Entering Deep Sleep. Waiting for movement...");
    
    // Configure D2 (GPIO 2) as the external wake-up trigger (Active High)
    esp_deep_sleep_enable_gpio_wakeup(1 << WAKEUP_PIN, ESP_GPIO_WAKEUP_GPIO_HIGH);
    
    esp_deep_sleep_start();
}

void loop() {
    // Loop is never reached because of Deep Sleep
}