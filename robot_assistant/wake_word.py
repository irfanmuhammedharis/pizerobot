"""
wake_word.py — Lightweight wake-word detection for the Pi Zero Robot.

Strategy
--------
We use Vosk in partial-result streaming mode.  Each incoming audio chunk is
fed to a KaldiRecognizer; we check whether the configured wake phrase appears
in the partial transcript (case-insensitive substring match).

An energy gate (RMS amplitude check) is applied first so the recogniser is
only invoked on frames that actually contain speech.  This roughly halves
CPU usage during silence.

Why not pvporcupine?
    - Porcupine is excellent but requires a per-keyword model trained by
      Picovoice; the free tier covers "Hey Siri" etc. but not custom phrases.
    - Vosk's partial-result approach allows any phrase and requires only the
      already-downloaded Vosk model.

Usage:
    from robot_assistant.wake_word import WakeWordDetector
    detector = WakeWordDetector(model)          # pass loaded vosk.Model
    detected = detector.process_chunk(chunk)   # True when phrase heard
"""

import json
import struct

import vosk  # type: ignore[import]

from robot_assistant import config
from robot_assistant.logger import get_logger

log = get_logger(__name__)


def _rms(pcm_bytes: bytes) -> float:
    """Root-mean-square amplitude of a signed 16-bit little-endian PCM buffer."""
    if not pcm_bytes:
        return 0.0
    count = len(pcm_bytes) // 2
    if count == 0:
        return 0.0
    shorts = struct.unpack(f"<{count}h", pcm_bytes[:count * 2])
    return (sum(s * s for s in shorts) / count) ** 0.5


class WakeWordDetector:
    """Stateful streaming wake-word detector backed by Vosk.

    Parameters
    ----------
    model:
        A pre-loaded ``vosk.Model`` instance shared with ``SpeechToText``
        (loading once saves ~50 MB RAM on Pi Zero).
    wake_phrase:
        The phrase to listen for, e.g. ``"hey robot"``.
    energy_threshold:
        Minimum RMS amplitude to consider a chunk as speech.
    """

    def __init__(
        self,
        model: vosk.Model,
        wake_phrase: str = "",
        energy_threshold: int = 0,
    ) -> None:
        self._wake_phrase = (wake_phrase or config.WAKE_WORD).lower().strip()
        self._energy_threshold = energy_threshold or config.VAD_ENERGY_THRESHOLD

        # A separate recogniser instance so it doesn't interfere with STT.
        self._rec = vosk.KaldiRecognizer(model, config.AUDIO_RATE)
        self._rec.SetMaxAlternatives(0)
        self._rec.SetWords(False)  # word-level timestamps not needed here

        self._consecutive_silent = 0
        log.info(
            "WakeWordDetector ready.  Phrase: '%s', Energy threshold: %d.",
            self._wake_phrase,
            self._energy_threshold,
        )

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def process_chunk(self, audio_chunk: bytes) -> bool:
        """Feed one PCM chunk; return True if the wake phrase is detected.

        This is designed to be called in a tight loop — it is fast and
        does not block.
        """
        if not audio_chunk:
            return False

        # Energy gate — skip silent frames.
        if _rms(audio_chunk) < self._energy_threshold:
            self._consecutive_silent += 1
            # After 8 consecutive silent chunks (~2 s), reset the recogniser
            # to discard stale partial hypotheses and save memory.
            if self._consecutive_silent >= 8:
                self._rec.Reset()
                self._consecutive_silent = 0
            return False

        self._consecutive_silent = 0

        # Feed to Vosk.
        if self._rec.AcceptWaveform(audio_chunk):
            # Full result — parse and check.
            text = self._parse_result(self._rec.Result())
        else:
            # Partial result — faster response for wake-word purposes.
            text = self._parse_partial(self._rec.PartialResult())

        if not text:
            return False

        detected = self._wake_phrase in text.lower()
        if detected:
            log.debug("Wake word matched in: '%s'", text)
            self.reset()
        return detected

    def reset(self) -> None:
        """Clear recogniser state — call after wake word is confirmed."""
        self._rec.Reset()
        self._consecutive_silent = 0

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_result(json_str: str) -> str:
        try:
            return json.loads(json_str).get("text", "")
        except (json.JSONDecodeError, AttributeError):
            return ""

    @staticmethod
    def _parse_partial(json_str: str) -> str:
        try:
            return json.loads(json_str).get("partial", "")
        except (json.JSONDecodeError, AttributeError):
            return ""
