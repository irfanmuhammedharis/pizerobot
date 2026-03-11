"""
audio_io.py — Low-level audio capture and playback for the Pi Zero Robot.

Capture:
    A background thread reads PCM frames from PyAudio and pushes them into a
    thread-safe queue.  Consumers call `get_chunk()` to receive raw bytes.

Playback:
    `play_audio()` accepts raw PCM bytes or MP3 bytes and plays them through
    the default ALSA output (3.5 mm jack or HDMI).  On systems without a
    display manager, `aplay` / `ffplay` is invoked via subprocess for
    reliability on Pi Zero Lite.

Usage:
    with AudioIO() as audio:
        audio.start_capture()
        chunk = audio.get_chunk()   # blocks up to timeout
        audio.play_audio(mp3_bytes)
        audio.stop_capture()

CLI helper:
    python3 -m robot_assistant.audio_io --list-devices
"""

import io
import queue
import struct
import subprocess
import sys
import threading
import time
from typing import Optional

from robot_assistant.logger import get_logger

log = get_logger(__name__)


class AudioIO:
    """Manages microphone capture and speaker playback via PyAudio.

    Parameters
    ----------
    rate:      Sample rate in Hz (default 16 000).
    channels:  Number of input channels (default 1 — mono).
    chunk:     Frames per read (default 4 000 = 250 ms at 16 kHz).
    device_index:
        PyAudio input device index.  None = system default.
    queue_maxsize:
        Maximum audio chunks buffered before old ones are discarded.
        At 250 ms/chunk this is ~12.5 seconds of buffered audio.
    """

    def __init__(
        self,
        rate: int = 16_000,
        channels: int = 1,
        chunk: int = 4_000,
        device_index: Optional[int] = None,
        queue_maxsize: int = 50,
    ) -> None:
        self._rate = rate
        self._channels = channels
        self._chunk = chunk
        self._device_index = device_index
        self._queue: queue.Queue[bytes] = queue.Queue(maxsize=queue_maxsize)
        self._pyaudio = None
        self._stream = None
        self._capture_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    def __enter__(self) -> "AudioIO":
        self._open_pyaudio()
        return self

    def __exit__(self, *_) -> None:
        self.stop_capture()
        self._close_pyaudio()

    # ------------------------------------------------------------------
    # Capture
    # ------------------------------------------------------------------

    def start_capture(self) -> None:
        """Open the microphone and start the background capture thread."""
        if self._capture_thread and self._capture_thread.is_alive():
            return  # already running

        self._open_pyaudio()
        self._stop_event.clear()

        self._stream = self._pyaudio.open(
            format=self._pyaudio.get_format_from_width(2),  # 16-bit
            channels=self._channels,
            rate=self._rate,
            input=True,
            input_device_index=self._device_index,
            frames_per_buffer=self._chunk,
        )

        self._capture_thread = threading.Thread(
            target=self._capture_loop,
            name="AudioCapture",
            daemon=True,
        )
        self._capture_thread.start()
        log.info(
            "Audio capture started (rate=%d, chunk=%d, device=%s).",
            self._rate,
            self._chunk,
            self._device_index,
        )

    def stop_capture(self) -> None:
        """Signal the capture thread to stop and wait for it."""
        self._stop_event.set()
        if self._capture_thread:
            self._capture_thread.join(timeout=3.0)
            self._capture_thread = None
        if self._stream:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception as exc:
                log.warning("Stream close error: %s", exc)
            self._stream = None
        log.debug("Audio capture stopped.")

    def get_chunk(self, timeout: float = 1.0) -> Optional[bytes]:
        """Return the next raw PCM chunk from the queue, or None on timeout."""
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain_queue(self) -> None:
        """Discard all buffered audio — call before a new recording session."""
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    # ------------------------------------------------------------------
    # Playback
    # ------------------------------------------------------------------

    def play_audio(self, audio_data: bytes, is_mp3: bool = True) -> None:
        """Play *audio_data* (MP3 or raw PCM) through the system speaker.

        Tries pydub → simpleaudio first; falls back to ffplay / aplay via
        subprocess for maximum compatibility on Pi OS Lite.
        """
        if not audio_data:
            log.warning("play_audio called with empty data — skipping.")
            return

        if is_mp3:
            self._play_mp3(audio_data)
        else:
            self._play_pcm(audio_data)

    # ------------------------------------------------------------------
    # Device listing helper
    # ------------------------------------------------------------------

    def list_devices(self) -> None:
        """Print all available PyAudio devices to stdout."""
        pa = self._get_pyaudio()
        count = pa.get_device_count()
        print(f"\n{'Index':>5}  {'Name':<45}  {'In':>3}  {'Out':>3}")
        print("-" * 62)
        for i in range(count):
            info = pa.get_device_info_by_index(i)
            print(
                f"{i:>5}  {info['name']:<45}  "
                f"{int(info['maxInputChannels']):>3}  "
                f"{int(info['maxOutputChannels']):>3}"
            )
        pa.terminate()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _open_pyaudio(self) -> None:
        if self._pyaudio is None:
            import pyaudio  # lazy import — not needed on every dev machine

            self._pyaudio = pyaudio.PyAudio()

    def _close_pyaudio(self) -> None:
        if self._pyaudio:
            try:
                self._pyaudio.terminate()
            except Exception:
                pass
            self._pyaudio = None

    @staticmethod
    def _get_pyaudio():
        import pyaudio
        return pyaudio.PyAudio()

    def _capture_loop(self) -> None:
        """Continuous read loop executed in the capture thread."""
        while not self._stop_event.is_set():
            try:
                data = self._stream.read(self._chunk, exception_on_overflow=False)
                if self._queue.full():
                    # Drop oldest chunk to keep latency low.
                    try:
                        self._queue.get_nowait()
                    except queue.Empty:
                        pass
                self._queue.put_nowait(data)
            except OSError as exc:
                log.error("Microphone read error: %s", exc)
                time.sleep(0.1)  # brief back-off before retry

    # --- Playback implementations ---

    def _play_mp3(self, mp3_bytes: bytes) -> None:
        """Play MP3 via pydub/simpleaudio, falling back to ffplay."""
        try:
            from pydub import AudioSegment
            from pydub.playback import play as pydub_play

            segment = AudioSegment.from_file(io.BytesIO(mp3_bytes), format="mp3")
            pydub_play(segment)
            return
        except Exception as exc:
            log.debug("pydub playback failed (%s), trying subprocess.", exc)

        # Fallback: ffplay (installed via ffmpeg on Pi OS)
        self._subprocess_play(mp3_bytes, "mp3")

    def _play_pcm(self, pcm_bytes: bytes) -> None:
        """Play raw 16-bit 16 kHz mono PCM via simpleaudio or aplay."""
        try:
            import simpleaudio as sa

            wave_obj = sa.play_buffer(
                pcm_bytes,
                num_channels=self._channels,
                bytes_per_sample=2,
                sample_rate=self._rate,
            )
            wave_obj.wait_done()
            return
        except Exception as exc:
            log.debug("simpleaudio failed (%s), trying aplay.", exc)

        # Fallback: aplay (ALSA)
        self._subprocess_play(pcm_bytes, "pcm")

    def _subprocess_play(self, audio_bytes: bytes, fmt: str) -> None:
        if fmt == "mp3":
            cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", "-"]
        else:
            cmd = [
                "aplay",
                "-q",
                "-f", "S16_LE",
                "-r", str(self._rate),
                "-c", str(self._channels),
            ]
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
            proc.communicate(input=audio_bytes, timeout=30)
        except FileNotFoundError:
            log.error(
                "Neither pydub/simpleaudio nor %s found.  Install ffmpeg or alsa-utils.",
                cmd[0],
            )
        except subprocess.TimeoutExpired:
            proc.kill()
            log.warning("Audio playback subprocess timed out.")
        except Exception as exc:
            log.error("Audio playback error: %s", exc)


# ---------------------------------------------------------------------------
# CLI helper
# ---------------------------------------------------------------------------

def _rms(data: bytes) -> float:
    """Return the root-mean-square amplitude of a 16-bit PCM buffer."""
    if not data:
        return 0.0
    count = len(data) // 2
    shorts = struct.unpack(f"<{count}h", data)
    mean_sq = sum(s * s for s in shorts) / count
    return mean_sq ** 0.5


if __name__ == "__main__":
    if "--list-devices" in sys.argv:
        AudioIO().list_devices()
    else:
        print("Usage: python3 -m robot_assistant.audio_io --list-devices")
