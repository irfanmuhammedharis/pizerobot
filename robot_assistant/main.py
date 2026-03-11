"""
main.py — Orchestrator and runtime loop for the Pi Zero Voice Assistant Robot.

State machine
-------------
    IDLE       → listening for wake word (continuous, low CPU)
    LISTENING  → recording the user's command
    PROCESSING → sending text to LLM, waiting for reply
    SPEAKING   → playing the TTS response

Pipeline per interaction
------------------------
    1. WakeWordDetector detects "hey robot"
    2. AudioIO.drain_queue() discards stale audio
    3. SpeechToText.transcribe() records user's speech → text
    4. DeepSeekLLM.chat(text)                          → response
    5. TextToSpeech.synthesize(response)               → audio bytes
    6. AudioIO.play_audio(audio_bytes)

Run
---
    python3 -m robot_assistant.main
    # or
    python3 robot_assistant/main.py

Stop
----
    Ctrl-C  (SIGINT) or  kill <pid>  (SIGTERM) — both trigger a clean shutdown.
"""

import signal
import sys
import time

from robot_assistant import config
from robot_assistant.audio_io import AudioIO
from robot_assistant.led_status import LEDStatus, RobotState
from robot_assistant.llm_deepseek import DeepSeekLLM
from robot_assistant.logger import get_logger
from robot_assistant.speech_to_text import SpeechToText
from robot_assistant.text_to_speech import TextToSpeech
from robot_assistant.wake_word import WakeWordDetector

log = get_logger(__name__)

# ---------------------------------------------------------------------------
# Optional: GPIO button support
# ---------------------------------------------------------------------------

_BUTTON_PRESSED = False


def _button_callback(channel: int) -> None:
    """Called by RPi.GPIO interrupt when the push-button is pressed."""
    global _BUTTON_PRESSED
    _BUTTON_PRESSED = True
    log.debug("Button pressed on GPIO %d.", channel)


def _setup_button() -> bool:
    """Register a falling-edge interrupt on BUTTON_PIN.  Returns True on success."""
    pin = config.BUTTON_PIN
    if pin < 0:
        return False
    try:
        import RPi.GPIO as GPIO  # type: ignore[import]

        GPIO.setmode(GPIO.BCM)
        GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
        GPIO.add_event_detect(
            pin,
            GPIO.FALLING,
            callback=_button_callback,
            bouncetime=300,
        )
        log.info("Push-button enabled on GPIO %d.", pin)
        return True
    except (ImportError, RuntimeError) as exc:
        log.debug("Button GPIO not available: %s", exc)
    return False


# ---------------------------------------------------------------------------
# Shutdown
# ---------------------------------------------------------------------------

_shutdown = False


def _handle_signal(signum, frame) -> None:
    global _shutdown
    log.info("Signal %d received — shutting down.", signum)
    _shutdown = True


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    global _BUTTON_PRESSED, _shutdown

    log.info("=" * 60)
    log.info("Pi Zero Voice Assistant Robot  starting up.")
    log.info("Wake word  : '%s'", config.WAKE_WORD)
    log.info("STT model  : %s", config.VOSK_MODEL_PATH)
    log.info("LLM model  : %s", config.DEEPSEEK_MODEL)
    log.info("=" * 60)

    # Register shutdown handlers.
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    # --- Initialise subsystems ---

    led = LEDStatus()
    led.set_state(RobotState.PROCESSING)  # "boot" indication

    # Load Vosk model once; share between WakeWordDetector and SpeechToText.
    try:
        vosk_model = SpeechToText.load_model()
    except FileNotFoundError as exc:
        log.critical(str(exc))
        led.cleanup()
        sys.exit(1)

    stt = SpeechToText(vosk_model)
    wake = WakeWordDetector(vosk_model)
    llm = DeepSeekLLM()
    tts = TextToSpeech()

    button_enabled = _setup_button()

    # --- Greet on startup ---
    startup_msg = "Robot assistant ready. Say hey robot to begin."
    log.info(startup_msg)
    led.set_state(RobotState.SPEAKING)
    _speak(tts, audio_io=None, text=startup_msg, led=led)

    # --- Open audio I/O ---
    audio = AudioIO(
        rate=config.AUDIO_RATE,
        channels=config.AUDIO_CHANNELS,
        chunk=config.AUDIO_CHUNK,
        device_index=config.AUDIO_DEVICE_INDEX,
    )

    try:
        audio.start_capture()
        log.info("Listening for wake word: '%s'", config.WAKE_WORD)
        led.set_state(RobotState.IDLE)

        while not _shutdown:
            # -------------------------------------------------------
            # Phase 1: IDLE — listen for wake word or button press
            # -------------------------------------------------------
            chunk = audio.get_chunk(timeout=0.5)

            # Check for button-triggered wake.
            if button_enabled and _BUTTON_PRESSED:
                _BUTTON_PRESSED = False
                log.info("Button wake — skipping wake-word check.")
                triggered = True
            elif chunk is not None:
                triggered = wake.process_chunk(chunk)
            else:
                triggered = False

            if not triggered:
                continue

            # -------------------------------------------------------
            # Phase 2: LISTENING — record the user's command
            # -------------------------------------------------------
            log.info("Wake word detected!  Recording command …")
            led.set_state(RobotState.LISTENING)

            # Acknowledge audibly so the user knows we're listening.
            ack_bytes = tts.synthesize("Yes?")
            if ack_bytes:
                audio.stop_capture()          # pause mic during ack playback
                audio.play_audio(ack_bytes)
                audio.start_capture()         # resume mic

            audio.drain_queue()               # discard audio captured during ack
            wake.reset()

            transcript = stt.transcribe(audio.get_chunk)
            log.info("Transcript: '%s'", transcript)

            if not transcript.strip():
                log.info("Empty transcript — returning to idle.")
                led.set_state(RobotState.IDLE)
                continue

            # -------------------------------------------------------
            # Phase 3: PROCESSING — query the LLM
            # -------------------------------------------------------
            led.set_state(RobotState.PROCESSING)
            log.info("Querying LLM …")

            response = llm.chat(transcript)
            log.info("LLM response: '%s'", response[:120])

            # -------------------------------------------------------
            # Phase 4: SPEAKING — synthesise and play the response
            # -------------------------------------------------------
            led.set_state(RobotState.SPEAKING)
            _speak(tts, audio, response, led)

            # Return to idle.
            led.set_state(RobotState.IDLE)
            log.info("Returning to idle.  Listening for '%s' …", config.WAKE_WORD)

    except KeyboardInterrupt:
        log.info("Keyboard interrupt received.")
    except Exception as exc:
        log.critical("Unhandled exception in main loop: %s", exc, exc_info=True)
    finally:
        log.info("Shutting down …")
        try:
            audio.stop_capture()
        except Exception:
            pass
        led.cleanup()
        log.info("Robot assistant stopped.")


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _speak(tts: TextToSpeech, audio_io: "AudioIO | None", text: str, led: LEDStatus) -> None:
    """Synthesise *text* and play it.  Handles synthesis failure gracefully."""
    try:
        audio_bytes = tts.synthesize(text)
        if not audio_bytes:
            log.warning("TTS returned empty audio for: '%s'", text[:60])
            return

        # Determine format from bytes header.
        is_mp3 = audio_bytes[:3] == b"ID3" or audio_bytes[:2] == b"\xff\xfb"

        if audio_io is None:
            # On very first call (before audio.start_capture) use a temp AudioIO.
            tmp_audio = AudioIO()
            tmp_audio.play_audio(audio_bytes, is_mp3=is_mp3)
        else:
            # Pause capture while speaking to avoid feedback.
            audio_io.stop_capture()
            audio_io.play_audio(audio_bytes, is_mp3=is_mp3)
            audio_io.start_capture()

    except Exception as exc:
        log.error("Speech playback error: %s", exc)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    main()
