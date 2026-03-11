"""
text_to_speech.py — Text-to-Speech with Google Cloud TTS + offline fallback.

Primary path  : Google Cloud Text-to-Speech API  (natural, low-latency MP3)
Fallback path : pyttsx3 → espeak via subprocess    (fully offline, robotic)

Caching
-------
Synthesised audio is cached in an LRU dict (default 20 entries, ~2 MB) keyed
by (text, voice_name).  Common responses like "I didn't catch that" are free
after the first synthesis call.  This reduces API calls and latency on Pi Zero.

Usage:
    tts = TextToSpeech()
    mp3_bytes = tts.synthesize("Hello, I am your robot assistant.")
    # pass mp3_bytes to AudioIO.play_audio(mp3_bytes, is_mp3=True)
"""

import hashlib
import io
import os
import subprocess
import tempfile
import wave
from collections import OrderedDict
from typing import Optional

from robot_assistant import config
from robot_assistant.logger import get_logger

log = get_logger(__name__)

# Maximum number of cached responses (text → audio bytes).
_CACHE_SIZE = 20


class TextToSpeech:
    """Synthesises speech from text.

    Parameters
    ----------
    language_code:
        BCP-47 language tag, e.g. ``"en-US"``.
    voice_name:
        Google TTS voice, e.g. ``"en-US-Standard-C"``.
    use_google:
        Try Google Cloud TTS first.  Falls back to pyttsx3/espeak when
        False or when the Google client is unavailable.
    cache_size:
        LRU cache capacity (number of distinct phrases).
    """

    def __init__(
        self,
        language_code: str = "",
        voice_name: str = "",
        use_google: bool = True,
        cache_size: int = _CACHE_SIZE,
    ) -> None:
        self._language_code = language_code or config.GOOGLE_TTS_LANGUAGE
        self._voice_name = voice_name or config.GOOGLE_TTS_VOICE
        self._use_google = use_google
        self._google_client = None

        # LRU cache: OrderedDict where oldest entry is at the front.
        self._cache: OrderedDict[str, bytes] = OrderedDict()
        self._cache_size = cache_size

        if self._use_google:
            self._google_client = self._init_google_client()

        backend = "Google Cloud TTS" if self._google_client else "pyttsx3/espeak"
        log.info("TextToSpeech ready.  Backend: %s.", backend)

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def synthesize(self, text: str) -> bytes:
        """Convert *text* to audio bytes (MP3 or WAV depending on backend).

        Returns
        -------
        bytes
            Audio data.  MP3 when Google TTS is used; WAV for fallback.
            Empty bytes on total failure (caller should handle gracefully).
        """
        if not text or not text.strip():
            return b""

        text = text.strip()
        cache_key = self._cache_key(text)

        # Check cache first.
        cached = self._cache_get(cache_key)
        if cached is not None:
            log.debug("TTS cache hit for: '%s'", text[:50])
            return cached

        # Try Google first, then fallback.
        audio_bytes: bytes = b""

        if self._google_client:
            audio_bytes = self._google_tts(text)

        if not audio_bytes and config.TTS_FALLBACK:
            log.info("Falling back to offline TTS for: '%s'", text[:50])
            audio_bytes = self._fallback_tts(text)

        if audio_bytes:
            self._cache_put(cache_key, audio_bytes)

        return audio_bytes

    # ------------------------------------------------------------------
    # Google Cloud TTS
    # ------------------------------------------------------------------

    def _init_google_client(self):
        """Attempt to initialise the Google Cloud TTS client."""
        try:
            from google.cloud import texttospeech  # type: ignore[import]

            creds_path = config.GOOGLE_CREDS_FILE
            if creds_path and os.path.isfile(creds_path):
                os.environ.setdefault("GOOGLE_APPLICATION_CREDENTIALS", creds_path)

            client = texttospeech.TextToSpeechClient()
            log.debug("Google Cloud TTS client initialised.")
            return client
        except ImportError:
            log.info(
                "google-cloud-texttospeech not installed.  "
                "Install it with: pip3 install google-cloud-texttospeech"
            )
        except Exception as exc:
            log.warning("Google Cloud TTS init failed: %s", exc)
        return None

    def _google_tts(self, text: str) -> bytes:
        """Synthesise *text* via Google Cloud TTS.  Returns MP3 bytes or b''."""
        try:
            from google.cloud import texttospeech  # type: ignore[import]

            synthesis_input = texttospeech.SynthesisInput(text=text)

            voice = texttospeech.VoiceSelectionParams(
                language_code=self._language_code,
                name=self._voice_name,
            )

            audio_config = texttospeech.AudioConfig(
                audio_encoding=texttospeech.AudioEncoding.MP3,
                speaking_rate=1.05,   # slightly faster — sounds less robotic
                pitch=0.0,
            )

            log.debug("Calling Google TTS API for: '%s'", text[:60])
            response = self._google_client.synthesize_speech(
                input=synthesis_input,
                voice=voice,
                audio_config=audio_config,
            )

            log.debug(
                "Google TTS returned %d bytes for %d chars.",
                len(response.audio_content),
                len(text),
            )
            return response.audio_content

        except Exception as exc:
            log.warning("Google TTS synthesis failed: %s", exc)
            return b""

    # ------------------------------------------------------------------
    # Offline fallback TTS
    # ------------------------------------------------------------------

    def _fallback_tts(self, text: str) -> bytes:
        """Synthesise via pyttsx3 or espeak subprocess.  Returns WAV bytes."""
        # Try pyttsx3 first (uses eSpeak on Linux, native on macOS/Win).
        result = self._pyttsx3_tts(text)
        if result:
            return result

        # Raw espeak subprocess — available by default on Pi OS.
        return self._espeak_tts(text)

    def _pyttsx3_tts(self, text: str) -> bytes:
        """Use pyttsx3 to save speech to a temp WAV file; return bytes."""
        try:
            import pyttsx3  # type: ignore[import]

            engine = pyttsx3.init()
            engine.setProperty("rate", 160)   # words per minute
            engine.setProperty("volume", 1.0)

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp_path = tmp.name

            engine.save_to_file(text, tmp_path)
            engine.runAndWait()
            engine.stop()

            with open(tmp_path, "rb") as f:
                wav_bytes = f.read()
            os.unlink(tmp_path)

            if len(wav_bytes) < 44:  # WAV header is 44 bytes
                raise ValueError("pyttsx3 produced an empty file.")

            log.debug("pyttsx3 synthesised %d bytes.", len(wav_bytes))
            return wav_bytes

        except ImportError:
            log.debug("pyttsx3 not installed, trying espeak subprocess.")
        except Exception as exc:
            log.warning("pyttsx3 synthesis error: %s", exc)
        return b""

    def _espeak_tts(self, text: str) -> bytes:
        """Invoke espeak directly to produce WAV bytes via stdout."""
        try:
            result = subprocess.run(
                [
                    "espeak",
                    "-v", "en",         # English voice
                    "-s", "160",        # speed (words per minute)
                    "-a", "200",        # amplitude 0-200
                    "--stdout",         # write WAV to stdout
                    text,
                ],
                capture_output=True,
                timeout=15,
                check=True,
            )
            wav_bytes = result.stdout
            if len(wav_bytes) < 44:
                raise ValueError("espeak returned empty audio.")
            log.debug("espeak synthesised %d bytes.", len(wav_bytes))
            return wav_bytes

        except FileNotFoundError:
            log.error(
                "espeak not found.  Install with: sudo apt-get install espeak"
            )
        except subprocess.CalledProcessError as exc:
            log.error("espeak error (rc=%d): %s", exc.returncode, exc.stderr)
        except subprocess.TimeoutExpired:
            log.error("espeak timed out.")
        except Exception as exc:
            log.error("espeak synthesis error: %s", exc)
        return b""

    # ------------------------------------------------------------------
    # LRU cache helpers
    # ------------------------------------------------------------------

    def _cache_key(self, text: str) -> str:
        raw = f"{text}|{self._voice_name}"
        return hashlib.md5(raw.encode()).hexdigest()

    def _cache_get(self, key: str) -> Optional[bytes]:
        if key in self._cache:
            # Move to end (most recently used).
            self._cache.move_to_end(key)
            return self._cache[key]
        return None

    def _cache_put(self, key: str, value: bytes) -> None:
        if key in self._cache:
            self._cache.move_to_end(key)
        else:
            self._cache[key] = value
            if len(self._cache) > self._cache_size:
                # Evict the oldest (front) entry.
                self._cache.popitem(last=False)
