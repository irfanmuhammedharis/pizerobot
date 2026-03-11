"""
led_status.py — GPIO LED state machine for the Pi Zero Voice Assistant Robot.

Hardware wiring (BCM pin numbers, configurable in config.py):
    GPIO 17 → 220 Ω resistor → LED (IDLE, steady on)
    GPIO 27 → 220 Ω resistor → LED (LISTENING, solid on)
    GPIO 22 → 220 Ω resistor → LED (PROCESSING, solid on)
    GPIO 23 → 220 Ω resistor → LED (SPEAKING, solid on)
    All LED cathodes → GND

On non-Raspberry Pi hardware (dev machines) RPi.GPIO is absent;
the class falls back to a no-op "mock" mode and logs state changes instead.

Usage:
    from robot_assistant.led_status import LEDStatus, RobotState
    led = LEDStatus()
    led.set_state(RobotState.LISTENING)
    # ... later ...
    led.cleanup()
"""

import threading
from enum import Enum

from robot_assistant.logger import get_logger

log = get_logger(__name__)


class RobotState(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"


# Map each state to the config attribute name that holds its GPIO pin.
_STATE_PIN_ATTR: dict[RobotState, str] = {
    RobotState.IDLE: "LED_PIN_IDLE",
    RobotState.LISTENING: "LED_PIN_LISTEN",
    RobotState.PROCESSING: "LED_PIN_PROCESS",
    RobotState.SPEAKING: "LED_PIN_SPEAK",
}


class LEDStatus:
    """Thread-safe LED state indicator.

    Parameters
    ----------
    enabled:
        Set to False to disable all GPIO operations (useful for testing).
    """

    def __init__(self, enabled: bool = True) -> None:
        from robot_assistant import config

        self._enabled = enabled and config.LED_ENABLED
        self._lock = threading.Lock()
        self._current_state: RobotState | None = None
        self._gpio_available = False
        self._pins: list[int] = []

        if not self._enabled:
            log.info("LED subsystem disabled via config.")
            return

        # Collect all configured LED pins.
        for pin_attr in _STATE_PIN_ATTR.values():
            pin = getattr(config, pin_attr, -1)
            if pin >= 0:
                self._pins.append(pin)

        self._gpio_available = self._setup_gpio()

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def set_state(self, state: RobotState) -> None:
        """Switch LEDs to reflect *state*.  Safe to call from any thread."""
        with self._lock:
            if state == self._current_state:
                return
            self._current_state = state
            log.debug("LED state → %s", state.value)
            if self._gpio_available:
                self._apply_gpio(state)

    def cleanup(self) -> None:
        """Turn off all LEDs and release GPIO resources."""
        if self._gpio_available:
            try:
                import RPi.GPIO as GPIO  # type: ignore[import]

                for pin in self._pins:
                    GPIO.output(pin, GPIO.LOW)
                GPIO.cleanup()
                log.debug("GPIO cleaned up.")
            except Exception as exc:  # pragma: no cover
                log.warning("GPIO cleanup error: %s", exc)
        self._gpio_available = False

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _setup_gpio(self) -> bool:
        """Initialise GPIO pins.  Returns True on success."""
        try:
            import RPi.GPIO as GPIO  # type: ignore[import]

            GPIO.setmode(GPIO.BCM)
            GPIO.setwarnings(False)
            for pin in self._pins:
                GPIO.setup(pin, GPIO.OUT, initial=GPIO.LOW)
            log.info("GPIO initialised.  Pins: %s", self._pins)
            return True
        except (ImportError, RuntimeError) as exc:
            log.info(
                "RPi.GPIO not available (%s). Running in mock LED mode.", exc
            )
            return False

    def _apply_gpio(self, state: RobotState) -> None:
        """Turn on the LED for *state* and turn off all others."""
        try:
            import RPi.GPIO as GPIO  # type: ignore[import]
            from robot_assistant import config

            target_attr = _STATE_PIN_ATTR[state]
            target_pin = getattr(config, target_attr, -1)

            for pin in self._pins:
                GPIO.output(pin, GPIO.HIGH if pin == target_pin else GPIO.LOW)
        except Exception as exc:  # pragma: no cover
            log.warning("GPIO write error: %s", exc)
