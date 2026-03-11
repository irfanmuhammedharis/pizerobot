"""
speech_to_text.py — Streaming speech-to-text using Vosk (offline).

After the wake word fires, the main loop calls ``SpeechToText.transcribe()``
which:
  1. Drains any stale audio from the capture queue.
  2. Reads new chunks from the microphone.
  3. Feeds them into a Vosk KaldiRecognizer.
  4. Stops when SILENCE_TIMEOUT seconds of silence are detected OR the
     MAX_RECORD_SECONDS safety cap is reached.
  5. Returns the final recognised text as a plain string.

Model loading
-------------
``load_model()`` is called once at startup.  The returned ``vosk.Model``
object is shared with ``WakeWordDetector`` to avoid loading the model twice
(loading takes ~2 s and uses ~50 MB RAM on Pi Zero).

Usage:
    model = SpeechToText.load_model()
    stt   = SpeechToText(model)
    wake  = WakeWordDetector(model)

    text  = stt.transcribe(audio_io.get_chunk)
"""

import json
import struct
import time
from typing import Callable, Optional

import vosk  # type: ignore[import]

from robot_assistant import config
from robot_assistant.logger import get_logger

log = get_logger(__name__)


def _rms(pcm_bytes: bytes) -> float:
    """Root-mean-square amplitude of a signed 16-bit little-endian PCM chunk."""
    if not pcm_bytes:
        return 0.0
    count = len(pcm_bytes) // 2
    if count == 0:
        return 0.0
    shorts = struct.unpack(f"<{count}h", pcm_bytes[:count * 2])
    return (sum(s * s for s in shorts) / count) ** 0.5


class SpeechToText:
    """Streaming offline speech recogniser backed by Vosk.

    Parameters
    ----------
    model:
        A pre-loaded ``vosk.Model``.  Load once and share with
        ``WakeWordDetector`` to keep memory use low.
    """

    def __init__(self, model: vosk.Model) -> None:
        self._model = model
        # A dedicated recogniser for full-utterance transcription.
        self._rec = vosk.KaldiRecognizer(model, config.AUDIO_RATE)
        self._rec.SetMaxAlternatives(0)
        self._rec.SetWords(False)
        log.info("SpeechToText initialised.")

    # ------------------------------------------------------------------
    # Class-level model loader
    # ------------------------------------------------------------------

    @staticmethod
    def load_model(model_path: str = "") -> vosk.Model:
        """Load and return a Vosk model from *model_path*.

        Logs progress because loading can take a few seconds on Pi Zero.
        """
        path = model_path or config.VOSK_MODEL_PATH
        log.info("Loading Vosk model from: %s", path)
        import os

        if not os.path.isdir(path):
            raise FileNotFoundError(
                f"Vosk model not found at '{path}'.  "
                "Download it with:  bash setup.sh --download-model"
            )

        # Suppress Vosk's own verbose logging on Pi Zero.
        vosk.SetLogLevel(-1)

        model = vosk.Model(path)
        log.info("Vosk model loaded successfully.")
        return model

    # ------------------------------------------------------------------
    # Main interface
    # ------------------------------------------------------------------

    def transcribe(
        self,
        get_chunk: Callable[[], Optional[bytes]],
        silence_timeout: float = 0.0,
        max_duration: float = 0.0,
    ) -> str:
        """Record an utterance and return the recognised text.

        Parameters
        ----------
        get_chunk:
            Callable (no args) that returns the next raw PCM chunk (bytes)
            or None on timeout.  Typically ``AudioIO.get_chunk``.
        silence_timeout:
            Seconds of silence that end the recording.  Defaults to
            ``config.SILENCE_TIMEOUT``.
        max_duration:
            Hard cap on recording length in seconds.  Defaults to
            ``config.MAX_RECORD_SECONDS``.

        Returns
        -------
        str
            The recognised transcript, stripped of leading/trailing
            whitespace.  Empty string if nothing was understood.
        """
        silence_timeout = silence_timeout or config.SILENCE_TIMEOUT
        max_duration = max_duration or config.MAX_RECORD_SECONDS

        # Fresh recogniser state for each utterance.
        self._rec.Reset()

        start_time = time.monotonic()
        silence_start: Optional[float] = None
        partial_text = ""
        chunks_processed = 0

        log.debug("Transcription started (silence_timeout=%.1fs, max=%.1fs).",
                  silence_timeout, max_duration)

        while True:
            elapsed = time.monotonic() - start_time

            # Safety cap — prevent endless recording.
            if elapsed >= max_duration:
                log.warning("Max recording duration reached (%.1f s).", max_duration)
                break

            chunk = get_chunk()
            if chunk is None:
                # Queue timeout — treat as brief silence.
                time.sleep(0.05)
                continue

            chunks_processed += 1
            is_silent = _rms(chunk) < config.VAD_ENERGY_THRESHOLD

            if is_silent:
                if silence_start is None:
                    silence_start = time.monotonic()
                elif (time.monotonic() - silence_start) >= silence_timeout:
                    log.debug("Silence timeout reached.")
                    break
            else:
                silence_start = None  # reset silence clock on speech

            # Feed to Vosk.
            if self._rec.AcceptWaveform(chunk):
                result = json.loads(self._rec.Result())
                word = result.get("text", "").strip()
                if word:
                    partial_text += (" " if partial_text else "") + word
                    log.debug("Vosk interim: '%s'", word)

        # Collect any buffered final result.
        final_result = json.loads(self._rec.FinalResult())
        final_words = final_result.get("text", "").strip()
        if final_words:
            partial_text += (" " if partial_text else "") + final_words

        transcript = partial_text.strip()
        log.info(
            "Transcription complete (%d chunks, %.2f s): '%s'",
            chunks_processed,
            time.monotonic() - start_time,
            transcript,
        )
        return transcript
