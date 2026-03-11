"""
config.py — Central configuration for the Pi Zero Voice Assistant Robot.

All tuneable parameters live here. Override via environment variables or
a .env file loaded by python-dotenv before importing this module.
"""

import os
from dotenv import load_dotenv

# Load .env from the project root (two levels up from this file)
_project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(_project_root, ".env"))

# ---------------------------------------------------------------------------
# Audio capture
# ---------------------------------------------------------------------------

# Sample rate: 16 kHz is the minimum Vosk accepts and keeps CPU low
AUDIO_RATE: int = 16000

# Mono capture — USB mics on Pi Zero are always mono
AUDIO_CHANNELS: int = 1

# Chunk size in samples.  4000 samples = 250 ms at 16 kHz.
# Larger chunks = less CPU context-switching; smaller = lower latency.
AUDIO_CHUNK: int = 4000

# PyAudio device index for the USB microphone.
# None = PyAudio picks the default input device.
# Run  `python3 -m robot_assistant.audio_io --list-devices`  to find yours.
AUDIO_DEVICE_INDEX: int | None = int(os.getenv("AUDIO_DEVICE_INDEX", -1)) if os.getenv("AUDIO_DEVICE_INDEX") else None

# ---------------------------------------------------------------------------
# Wake-word detection
# ---------------------------------------------------------------------------

# The phrase that wakes the robot.  Keep it 2-3 syllables for reliability.
WAKE_WORD: str = os.getenv("WAKE_WORD", "hey robot")

# ---------------------------------------------------------------------------
# Vosk speech-to-text
# ---------------------------------------------------------------------------

# Path to the unpacked Vosk model directory.
# Recommended: vosk-model-small-en-us-0.22  (~40 MB, fits Pi Zero RAM)
VOSK_MODEL_PATH: str = os.getenv(
    "VOSK_MODEL_PATH",
    os.path.join(_project_root, "models", "vosk-model-small-en-us-0.22"),
)

# Energy threshold for voice-activity detection (RMS amplitude).
# Frames below this level are treated as silence.  Tune for your mic.
VAD_ENERGY_THRESHOLD: int = int(os.getenv("VAD_ENERGY_THRESHOLD", "300"))

# Seconds of continuous silence that end a recording session.
SILENCE_TIMEOUT: float = float(os.getenv("SILENCE_TIMEOUT", "2.0"))

# Maximum recording duration (seconds) — safety valve against open mics.
MAX_RECORD_SECONDS: int = int(os.getenv("MAX_RECORD_SECONDS", "15"))

# ---------------------------------------------------------------------------
# DeepSeek LLM
# ---------------------------------------------------------------------------

DEEPSEEK_API_KEY: str = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_API_URL: str = os.getenv(
    "DEEPSEEK_API_URL", "https://api.deepseek.com/v1/chat/completions"
)
DEEPSEEK_MODEL: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

# System prompt injected at the start of every conversation.
SYSTEM_PROMPT: str = os.getenv(
    "SYSTEM_PROMPT",
    (
        "You are a helpful, friendly robot assistant running on a Raspberry Pi. "
        "Be concise — keep answers under 3 sentences unless more detail is needed. "
        "Avoid markdown formatting; speak in plain, natural language."
    ),
)

# Number of user/assistant turns kept in history (each turn = 2 messages).
MAX_HISTORY_TURNS: int = int(os.getenv("MAX_HISTORY_TURNS", "6"))

# Token budget for each LLM response.  256 keeps latency low on Pi Zero.
MAX_TOKENS: int = int(os.getenv("MAX_TOKENS", "256"))

# HTTP timeout (seconds) for DeepSeek API calls.
LLM_TIMEOUT: int = int(os.getenv("LLM_TIMEOUT", "30"))

# Retry attempts on transient network errors.
LLM_RETRIES: int = int(os.getenv("LLM_RETRIES", "3"))

# ---------------------------------------------------------------------------
# Text-to-speech
# ---------------------------------------------------------------------------

# Language / voice code for Google Cloud TTS.
GOOGLE_TTS_LANGUAGE: str = os.getenv("GOOGLE_TTS_LANGUAGE", "en-US")

# Google Cloud TTS voice name.  "en-US-Standard-C" is female, natural.
GOOGLE_TTS_VOICE: str = os.getenv("GOOGLE_TTS_VOICE", "en-US-Standard-C")

# Path to the Google service-account JSON credentials file.
# Also honoured automatically by the Google Cloud client library via the
# GOOGLE_APPLICATION_CREDENTIALS environment variable.
GOOGLE_CREDS_FILE: str = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "")

# Fall back to pyttsx3/espeak when Google TTS is unavailable.
TTS_FALLBACK: bool = os.getenv("TTS_FALLBACK", "true").lower() == "true"

# ---------------------------------------------------------------------------
# LED GPIO pins  (BCM numbering)
# ---------------------------------------------------------------------------

LED_ENABLED: bool = os.getenv("LED_ENABLED", "true").lower() == "true"

# Each LED state lights one pin; others are cleared.
LED_PIN_IDLE: int = int(os.getenv("LED_PIN_IDLE", "17"))       # steady dim
LED_PIN_LISTEN: int = int(os.getenv("LED_PIN_LISTEN", "27"))   # listening
LED_PIN_PROCESS: int = int(os.getenv("LED_PIN_PROCESS", "22")) # thinking
LED_PIN_SPEAK: int = int(os.getenv("LED_PIN_SPEAK", "23"))     # speaking

# Optional push-button GPIO pin.  Set to -1 to disable.
BUTTON_PIN: int = int(os.getenv("BUTTON_PIN", "-1"))

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()
LOG_FILE: str = os.getenv(
    "LOG_FILE",
    os.path.join(os.path.expanduser("~"), ".pizerobot", "robot.log"),
)
