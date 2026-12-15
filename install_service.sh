#!/usr/bin/env bash
set -euo pipefail

SERVICE_NAME="radio.service"
SERVICE_PATH="/etc/systemd/system/${SERVICE_NAME}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"

INSTALL_DEPS=false
INSTALL_DEPS_FULL=false
START_SERVICE=true
EXPLICIT_USER=""

usage() {
    cat <<'EOF'
Usage: ./install_service.sh [OPTIONS] [USERNAME]

Install and configure RATA as a systemd service (radio.service).
Automatically detects the script directory and target non-root user.

Options:
  --install-deps       Install headless audio dependencies via apt-get:
                       vlc-bin, vlc-plugin-base, python3-vlc, alsa-utils
                       (uses --no-install-recommends to skip GUI/X11 packages)
  --install-deps-full  Install full desktop vlc, python3-vlc, and alsa-utils
  --no-start           Enable the service without starting/restarting it now
  -h, --help           Show this help message

Arguments:
  USERNAME             Optional system user to run radio.service as
                       (defaults to $SUDO_USER if invoked via sudo, else current user)
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --install-deps)
            INSTALL_DEPS=true
            shift
            ;;
        --install-deps-full)
            INSTALL_DEPS_FULL=true
            shift
            ;;
        --no-start)
            START_SERVICE=false
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        -*)
            echo "Error: Unknown option '$1'." >&2
            usage >&2
            exit 1
            ;;
        *)
            if [[ -n "$EXPLICIT_USER" ]]; then
                echo "Error: Unexpected extra argument '$1'." >&2
                usage >&2
                exit 1
            fi
            EXPLICIT_USER="$1"
            shift
            ;;
    esac
done

if [[ -n "$EXPLICIT_USER" ]]; then
    TARGET_USER="$EXPLICIT_USER"
elif [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]]; then
    TARGET_USER="${SUDO_USER}"
else
    TARGET_USER="$(id -un)"
fi

if [[ -z "$EXPLICIT_USER" && "$TARGET_USER" == "root" ]]; then
    echo "Error: Refusing to implicitly configure ${SERVICE_NAME} to run as root." >&2
    echo "Run as your regular user (./install_service.sh) or specify a username: ./install_service.sh <username>" >&2
    exit 1
fi

if ! id "$TARGET_USER" >/dev/null 2>&1; then
    echo "Error: User '${TARGET_USER}' does not exist on this system." >&2
    exit 1
fi

if [[ ! -f "${SCRIPT_DIR}/play_audio.py" ]]; then
    echo "Error: play_audio.py not found in ${SCRIPT_DIR}." >&2
    exit 1
fi

if [[ ! -f "${SCRIPT_DIR}/config.toml" ]]; then
    echo "Error: config.toml not found in ${SCRIPT_DIR}." >&2
    exit 1
fi

SUDO=""
if [[ "$EUID" -ne 0 ]]; then
    if ! command -v sudo >/dev/null 2>&1; then
        echo "Error: This script requires root privileges (sudo not found)." >&2
        exit 1
    fi
    SUDO="sudo"
fi

TARGET_GROUP="$(id -gn "$TARGET_USER")"
BGMUSIC_DIR="${SCRIPT_DIR}/bgmusic"
if [[ ! -d "$BGMUSIC_DIR" ]]; then
    mkdir -p "$BGMUSIC_DIR"
    if [[ "$EUID" -eq 0 ]]; then
        chown "${TARGET_USER}:${TARGET_GROUP}" "$BGMUSIC_DIR"
    fi
fi

if [[ "$INSTALL_DEPS_FULL" == true ]]; then
    echo "Installing full system dependencies (vlc, python3-vlc, alsa-utils)..."
    $SUDO apt-get update
    $SUDO apt-get install -y vlc python3-vlc alsa-utils
elif [[ "$INSTALL_DEPS" == true ]]; then
    echo "Installing headless system dependencies (vlc-bin, vlc-plugin-base, python3-vlc, alsa-utils)..."
    $SUDO apt-get update
    $SUDO apt-get install -y --no-install-recommends vlc-bin vlc-plugin-base python3-vlc alsa-utils
else
    missing_deps=()
    if ! command -v cvlc >/dev/null 2>&1 && ! command -v vlc >/dev/null 2>&1; then
        missing_deps+=("vlc-bin")
    fi
    if command -v dpkg-query >/dev/null 2>&1; then
        if ! dpkg-query -W -f='${Status}' vlc-plugin-base 2>/dev/null | grep -q "install ok installed"; then
            missing_deps+=("vlc-plugin-base")
        fi
    fi
    if ! python3 -c "import vlc" >/dev/null 2>&1; then
        missing_deps+=("python3-vlc")
    fi
    if ! command -v aplay >/dev/null 2>&1; then
        missing_deps+=("alsa-utils")
    fi
    if [[ ${#missing_deps[@]} -gt 0 ]]; then
        echo "Warning: Missing dependencies detected: ${missing_deps[*]}" >&2
        echo "Install them with: sudo apt-get install -y --no-install-recommends vlc-bin vlc-plugin-base python3-vlc alsa-utils (or re-run with --install-deps)" >&2
    fi
fi

if getent group audio >/dev/null 2>&1; then
    if ! id -nG "$TARGET_USER" | tr ' ' '\n' | grep -qx "audio"; then
        echo "Adding '${TARGET_USER}' to the 'audio' group..."
        $SUDO usermod -aG audio "$TARGET_USER"
    fi
fi

echo "Writing ${SERVICE_PATH} (User=${TARGET_USER}, WorkingDirectory=${SCRIPT_DIR})..."
$SUDO tee "$SERVICE_PATH" >/dev/null <<EOF
[Unit]
Description=RATA Player Service
After=multi-user.target sound.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 ${SCRIPT_DIR}/play_audio.py
WorkingDirectory=${SCRIPT_DIR}
Environment=RATA_DIR=${SCRIPT_DIR}
StandardOutput=journal
StandardError=journal
Restart=always
RestartSec=5
User=${TARGET_USER}

[Install]
WantedBy=multi-user.target
EOF

echo "Reloading systemd and enabling ${SERVICE_NAME}..."
$SUDO systemctl daemon-reload
$SUDO systemctl enable "$SERVICE_NAME"

if [[ "$START_SERVICE" == true ]]; then
    echo "Starting ${SERVICE_NAME}..."
    $SUDO systemctl restart "$SERVICE_NAME"
fi

echo ""
echo "RATA service installed successfully."
echo "  User:             ${TARGET_USER}"
echo "  Directory:        ${SCRIPT_DIR}"
echo "  Service unit:     ${SERVICE_PATH}"
echo ""
echo "Useful commands:"
echo "  sudo systemctl status ${SERVICE_NAME}"
echo "  sudo journalctl -u ${SERVICE_NAME} -f"
