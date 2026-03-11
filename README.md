# pizerobot

A production-ready **voice assistant robot** for the Raspberry Pi Zero / Zero W.

```
Speech → Wake Word → STT → LLM → TTS → Playback
```

---

## 1. System Architecture

```
┌─────────────────────────────────────────────────────────┐
│                      main.py                            │
│               State machine + orchestrator              │
└──────┬──────────────────────────────────────────────────┘
       │
       ├── [Thread] AudioIO ──────→ PCM queue (continuous)
       │
       ├── [Idle]    WakeWordDetector ── Vosk partial-result
       │
       ├── [Listen]  SpeechToText ───── Vosk final-result
       │
       ├── [Process] DeepSeekLLM ────── REST API + history
       │
       ├── [Speak]   TextToSpeech ───── Google TTS / espeak
       │
       └── [Always]  LEDStatus ──────── RPi.GPIO state machine
```

### Data Flow

```
Microphone (USB)
   │ PCM 16-bit 16 kHz mono
   ▼
AudioIO.capture_thread  ──→  queue.Queue (up to 50 chunks = ~12.5 s)
   │
   ├─ WakeWordDetector.process_chunk()     [IDLE state]
   │     Vosk partial result + energy gate
   │     └─ "hey robot" detected → trigger
   │
   ├─ SpeechToText.transcribe()           [LISTENING state]
   │     Vosk streaming + silence detection
   │     └─ "what is the weather?" (string)
   │
   ├─ DeepSeekLLM.chat()                  [PROCESSING state]
   │     POST /v1/chat/completions
   │     └─ "I don't have internet access to …" (string)
   │
   ├─ TextToSpeech.synthesize()           [SPEAKING state]
   │     Google Cloud TTS → MP3 bytes
   │     └─ b'\xff\xfb…' (MP3)
   │
   └─ AudioIO.play_audio()
         pydub → speaker (3.5 mm / USB)
```

---

## 2. Hardware Wiring

### Minimum setup

| Component   | Connection                        |
|-------------|-----------------------------------|
| USB mic     | Pi Zero USB port (via OTG adapter)|
| Speaker     | Pi Zero 3.5 mm audio jack         |

### LED indicator (optional)

```
Pi Zero BCM  Signal
───────────  ──────────
GPIO 17      IDLE      (LED + 220 Ω → GND)
GPIO 27      LISTENING (LED + 220 Ω → GND)
GPIO 22      PROCESSING(LED + 220 Ω → GND)
GPIO 23      SPEAKING  (LED + 220 Ω → GND)
GND          Common ground
```

### Push-button (optional)

```
GPIO 25 (configurable via BUTTON_PIN) ─┬─ Button ─── 3.3V
                                        └─ 10 kΩ ──── GND
```
Set `BUTTON_PIN=25` in `.env` to enable manual trigger without saying the wake word.

---

## 3. Raspberry Pi OS Setup

```bash
# 1. Flash Raspberry Pi OS Lite (32-bit, Bullseye or Bookworm)
#    https://www.raspberrypi.com/software/

# 2. Enable SSH & configure WiFi before first boot:
#    Create /boot/ssh (empty file)
#    Create /boot/wpa_supplicant.conf:
cat > /boot/wpa_supplicant.conf <<EOF
country=US
ctrl_interface=DIR=/var/run/wpa_supplicant GROUP=netdev
update_config=1
network={
    ssid="Your_WiFi_Name"
    psk="Your_WiFi_Password"
}
EOF

# 3. SSH into the Pi, then clone this repo:
git clone https://github.com/yourname/pizerobot.git
cd pizerobot

# 4. Run the setup script (installs all deps + downloads Vosk model):
bash setup.sh
```

---

## 4. Dependency Installation

```bash
# System packages (handled by setup.sh):
sudo apt-get install -y python3-pip portaudio19-dev libasound2-dev espeak ffmpeg

# Python packages:
pip3 install -r robot_assistant/requirements.txt
```

---

## 5. Requirements

| Package                    | Purpose                         |
|----------------------------|---------------------------------|
| `vosk`                     | Offline speech recognition      |
| `pyaudio`                  | Microphone capture (PortAudio)  |
| `pydub`                    | MP3 decode + playback           |
| `simpleaudio`              | PCM playback fallback           |
| `requests`                 | DeepSeek HTTP API calls         |
| `google-cloud-texttospeech`| Natural TTS audio               |
| `pyttsx3`                  | Offline TTS fallback            |
| `RPi.GPIO`                 | LED / button GPIO (Pi only)     |
| `python-dotenv`            | Load `.env` config              |

---

## 6. Environment Configuration

```bash
cp .env.example .env
nano .env   # fill in DEEPSEEK_API_KEY and optionally Google creds
```

Key variables:

| Variable                         | Default                     | Description                       |
|----------------------------------|-----------------------------|-----------------------------------|
| `DEEPSEEK_API_KEY`               | *(required)*                | DeepSeek API key                  |
| `GOOGLE_APPLICATION_CREDENTIALS` | *(optional)*                | Google service-account JSON path  |
| `WAKE_WORD`                      | `hey robot`                 | Trigger phrase                    |
| `VOSK_MODEL_PATH`                | `models/vosk-model-small-…` | Path to Vosk model directory      |
| `MAX_TOKENS`                     | `256`                       | Max LLM response tokens           |
| `SILENCE_TIMEOUT`                | `2.0`                       | Seconds of silence to stop STT    |
| `TTS_FALLBACK`                   | `true`                      | Use espeak if Google TTS fails    |
| `LED_ENABLED`                    | `true`                      | Enable GPIO LEDs                  |
| `BUTTON_PIN`                     | `-1`                        | GPIO pin for push-button (-1=off) |
| `LOG_LEVEL`                      | `INFO`                      | Logging verbosity                 |

---

## 7. Project Structure

```
pizerobot/
├── robot_assistant/
│   ├── __init__.py          version string
│   ├── config.py            all configuration (env-driven)
│   ├── logger.py            rotating file + console logging
│   ├── led_status.py        GPIO LED state machine
│   ├── audio_io.py          mic capture + speaker playback
│   ├── wake_word.py         Vosk-based wake-word detection
│   ├── speech_to_text.py    Vosk streaming STT
│   ├── llm_deepseek.py      DeepSeek API client + history
│   ├── text_to_speech.py    Google TTS + espeak fallback
│   ├── main.py              state machine + runtime loop
│   └── requirements.txt     Python dependencies
├── models/                  Vosk model directory (downloaded by setup.sh)
├── .env.example             configuration template
├── .env                     your secrets (git-ignored)
└── setup.sh                 one-shot installer
```

---

## 8. Running the Robot

```bash
# Verify audio devices:
python3 -m robot_assistant.audio_io --list-devices

# Start the assistant:
python3 -m robot_assistant.main

# Or directly:
python3 robot_assistant/main.py
```

### Auto-start with systemd

```bash
bash setup.sh --systemd
sudo systemctl enable pizerobot
sudo systemctl start  pizerobot
sudo journalctl -u pizerobot -f   # follow logs
```

---

## 9. Performance Optimization for Pi Zero

| Technique                        | Benefit                            |
|----------------------------------|------------------------------------|
| Vosk **small** model (~40 MB)    | Fits in 512 MB RAM; loads in ~2 s  |
| Chunk size 4000 (250 ms)         | Fewer context switches, lower CPU  |
| Energy gate before STT           | ~50% CPU reduction during silence  |
| `max_tokens=256`                 | Shorter LLM round-trips            |
| TTS LRU cache (20 entries)       | Repeat phrases free of API call    |
| Shared Vosk model instance       | One load = ~50 MB saved            |
| `nice -n -5 python3 …`           | Higher OS scheduling priority      |
| GPU memory split to 16 MB        | More RAM for Python processes      |

**GPU memory split** — add to `/boot/config.txt`:
```
gpu_mem=16
```

---

## 10. Optional Improvements

### Camera (visual context)
```bash
# Pi Zero with Camera Module v2:
sudo apt-get install -y python3-picamera2
# Capture an image and encode it for a multimodal LLM API.
```

### Motor driver (movement)
```python
# Use RPi.GPIO PWM for servo control:
import RPi.GPIO as GPIO
GPIO.setup(18, GPIO.OUT)
pwm = GPIO.PWM(18, 50)   # 50 Hz servo signal
pwm.start(7.5)           # centre position
```

### Edge AI / local LLM
```bash
# whisper.cpp — faster than Python Whisper on armv6:
git clone https://github.com/ggerganov/whisper.cpp
make -j4
./main -m models/ggml-tiny.en.bin -f audio.wav

# llama.cpp — Phi-2 quantized (requires Pi 4 / 8 GB for usable speed):
git clone https://github.com/ggerganov/llama.cpp
make -j4
./main -m models/phi-2.Q4_K_M.gguf -p "Hello"
```

---

## Troubleshooting

| Symptom                           | Fix                                                       |
|-----------------------------------|-----------------------------------------------------------|
| `ALSA: no soundcards found`       | `sudo modprobe snd_bcm2835` or check USB audio card       |
| Vosk model not found              | `bash setup.sh --download-model`                          |
| `DEEPSEEK_API_KEY` error          | Edit `.env` and add your key                              |
| Robot responds slowly             | Reduce `MAX_TOKENS`; check WiFi signal                    |
| Wake word not detected            | Lower `VAD_ENERGY_THRESHOLD` in `.env`                    |
| Too many false wake-word triggers | Raise `VAD_ENERGY_THRESHOLD` or change `WAKE_WORD`        |
| GPIO permission error             | `sudo usermod -aG gpio $USER` then log out and back in    |
