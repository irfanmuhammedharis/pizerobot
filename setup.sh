#!/usr/bin/env bash
# =============================================================================
# setup.sh — One-shot setup script for the Pi Zero Voice Assistant Robot
#
# Usage:
#   bash setup.sh                   # full install
#   bash setup.sh --download-model  # download Vosk model only
#   bash setup.sh --list-devices    # list audio devices and exit
# =============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODELS_DIR="$SCRIPT_DIR/models"
MODEL_NAME="vosk-model-small-en-us-0.22"
MODEL_URL="https://alphacephei.com/vosk/models/${MODEL_NAME}.zip"
ENV_FILE="$SCRIPT_DIR/.env"
ENV_EXAMPLE="$SCRIPT_DIR/.env.example"

# Colours
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
info()    { echo -e "${GREEN}[INFO]${NC}  $*"; }
warn()    { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error()   { echo -e "${RED}[ERROR]${NC} $*" >&2; }

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

check_pi() {
    if [[ "$(uname -m)" != "armv6l" && "$(uname -m)" != "armv7l" ]]; then
        warn "Not running on a Raspberry Pi (arch=$(uname -m))."
        warn "GPIO and some Pi-specific packages will be skipped."
    fi
}

install_system_deps() {
    info "Installing system dependencies …"
    sudo apt-get update -qq
    sudo apt-get install -y --no-install-recommends \
        python3-pip \
        python3-dev \
        portaudio19-dev \
        libasound2-dev \
        espeak \
        ffmpeg \
        unzip \
        wget \
        2>/dev/null || true
    info "System dependencies installed."
}

install_python_deps() {
    info "Installing Python dependencies …"
    pip3 install --upgrade pip --quiet
    pip3 install -r "$SCRIPT_DIR/robot_assistant/requirements.txt" --quiet
    info "Python dependencies installed."
}

download_vosk_model() {
    mkdir -p "$MODELS_DIR"
    if [[ -d "$MODELS_DIR/$MODEL_NAME" ]]; then
        info "Vosk model already present at $MODELS_DIR/$MODEL_NAME"
        return
    fi
    info "Downloading Vosk model: $MODEL_NAME (~40 MB) …"
    wget -q --show-progress -O "$MODELS_DIR/${MODEL_NAME}.zip" "$MODEL_URL"
    info "Extracting model …"
    unzip -q "$MODELS_DIR/${MODEL_NAME}.zip" -d "$MODELS_DIR"
    rm -f "$MODELS_DIR/${MODEL_NAME}.zip"
    info "Vosk model ready at $MODELS_DIR/$MODEL_NAME"
}

configure_alsa_usb_mic() {
    # Make USB audio card the default ALSA capture device.
    ASOUNDRC="$HOME/.asoundrc"
    if [[ -f "$ASOUNDRC" ]]; then
        warn "$ASOUNDRC already exists — skipping ALSA configuration."
        warn "To use a USB mic, add:  defaults.ctl.card 1; defaults.pcm.card 1"
        return
    fi
    USB_CARD=$(aplay -l 2>/dev/null | grep -i usb | head -1 | grep -oP 'card \K[0-9]+' || true)
    if [[ -n "$USB_CARD" ]]; then
        cat > "$ASOUNDRC" <<EOF
defaults.ctl.card $USB_CARD
defaults.pcm.card $USB_CARD
EOF
        info "ALSA configured to use USB audio card $USB_CARD."
    else
        warn "No USB audio card detected — configure ALSA manually if needed."
    fi
}

setup_env_file() {
    if [[ -f "$ENV_FILE" ]]; then
        info ".env already exists — skipping."
    else
        cp "$ENV_EXAMPLE" "$ENV_FILE"
        warn ".env created from .env.example."
        warn "Edit $ENV_FILE and add your DEEPSEEK_API_KEY (and Google creds if needed)."
    fi
}

setup_autostart_systemd() {
    SERVICE_FILE="/etc/systemd/system/pizerobot.service"
    PYTHON=$(which python3)
    USER=$(whoami)
    info "Creating systemd service: $SERVICE_FILE"
    sudo tee "$SERVICE_FILE" > /dev/null <<EOF
[Unit]
Description=Pi Zero Voice Assistant Robot
After=network-online.target sound.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$SCRIPT_DIR
ExecStart=$PYTHON -m robot_assistant.main
Restart=on-failure
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
    sudo systemctl daemon-reload
    info "Service installed.  Start with:  sudo systemctl start pizerobot"
    info "Enable on boot with:  sudo systemctl enable pizerobot"
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

case "${1:-}" in
    --download-model)
        download_vosk_model
        exit 0
        ;;
    --list-devices)
        python3 -m robot_assistant.audio_io --list-devices
        exit 0
        ;;
    --systemd)
        setup_autostart_systemd
        exit 0
        ;;
    --help|-h)
        echo "Usage: bash setup.sh [--download-model | --list-devices | --systemd | --help]"
        exit 0
        ;;
esac

echo ""
echo "============================================================"
echo "  Pi Zero Voice Assistant Robot — Setup"
echo "============================================================"
echo ""

check_pi
install_system_deps
install_python_deps
download_vosk_model
configure_alsa_usb_mic
setup_env_file

echo ""
echo "============================================================"
echo "  Setup complete!"
echo ""
echo "  Next steps:"
echo "  1. Edit .env and add your DEEPSEEK_API_KEY"
echo "  2. (Optional) Add Google Cloud TTS credentials"
echo "  3. Run:  python3 -m robot_assistant.main"
echo "  4. Say 'hey robot' and start talking!"
echo "============================================================"
echo ""
