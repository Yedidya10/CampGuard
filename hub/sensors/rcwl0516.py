"""
RCWL-0516 Microwave Motion Sensor — GPIO Driver
=================================================
Digital output sensor: HIGH when motion detected.
Connected to Raspberry Pi GPIO pin (BCM numbering).

Usage:
    sensor = RCWL0516(gpio_pin=17)
    sensor.start(on_motion=my_callback)
    ...
    sensor.stop()
"""

import time
import threading
import logging

logger = logging.getLogger(__name__)

try:
    import RPi.GPIO as GPIO
    _HAS_GPIO = True
except ImportError:
    _HAS_GPIO = False
    logger.warning("RPi.GPIO not available — RCWL0516 will run in stub mode")


class RCWL0516:
    """RCWL-0516 microwave motion sensor driver."""

    def __init__(self, gpio_pin: int = 17, debounce_ms: int = 500):
        self._pin = gpio_pin
        self._debounce_ms = debounce_ms
        self._callback = None
        self._last_trigger = 0.0
        self._running = False

    def start(self, on_motion=None):
        """Begin listening for motion events.

        Args:
            on_motion: Callable invoked (no args) on each debounced motion event.
        """
        self._callback = on_motion
        self._running = True

        if not _HAS_GPIO:
            logger.info("RCWL0516 stub: start (no GPIO)")
            return

        GPIO.setmode(GPIO.BCM)
        GPIO.setup(self._pin, GPIO.IN, pull_up_down=GPIO.PUD_DOWN)
        GPIO.add_event_detect(
            self._pin,
            GPIO.RISING,
            callback=self._isr,
            bouncetime=self._debounce_ms,
        )
        logger.info("RCWL0516 started on GPIO%d (debounce %dms)", self._pin, self._debounce_ms)

    def stop(self):
        """Stop listening and clean up GPIO."""
        self._running = False
        if _HAS_GPIO:
            try:
                GPIO.remove_event_detect(self._pin)
            except Exception:
                pass
            try:
                GPIO.cleanup(self._pin)
            except Exception:
                pass
        logger.info("RCWL0516 stopped")

    def read(self) -> bool:
        """Poll current pin state. True = motion detected right now."""
        if not _HAS_GPIO:
            return False
        return GPIO.input(self._pin) == GPIO.HIGH

    def _isr(self, channel):
        """Interrupt service routine — called on rising edge."""
        if not self._running:
            return
        now = time.monotonic()
        if now - self._last_trigger < self._debounce_ms / 1000.0:
            return
        self._last_trigger = now
        logger.debug("RCWL0516 motion detected")
        if self._callback:
            # Run callback in a separate thread to avoid blocking GPIO ISR
            threading.Thread(target=self._callback, daemon=True).start()
