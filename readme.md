# RATA (Retail Audio Timing Application)

If you need simple background music and scheduled announcements in a shop on a Raspberry Pi, RATA is built to stay out of your way and run reliably. You configure your opening hours, music folder, and optional announcements in `config.toml`, and the script handles playback, volume ducking, midnight schedule rollovers, and daily log rotation automatically.

## Technical Overview

* **Target Platform:** Raspberry Pi OS Trixie (Debian 13) and Bookworm (Debian 12).
* **Runtime:** Python 3.11+ (Raspberry Pi OS Trixie ships with Python 3.13 and built-in `tomllib`, so no `pip` or `venv` packages are required). Older Raspberry Pi OS Bullseye (Python 3.9) additionally requires `sudo apt install -y python3-tomli`.
* **System Dependencies:** `vlc`, `python3-vlc`, and `alsa-utils`.
* **Config Standard:** TOML v1.0.0 native times (`HH:MM:SS`), with full backward compatibility for legacy `"HH:MM"` string configs and `[weekly_schedule.<day>]` sections.

## Installation

1. Update your Raspberry Pi and install the required system packages:

```sh
sudo apt update && sudo apt upgrade -y
sudo apt install -y vlc python3-vlc alsa-utils git
```

2. Clone the repository into `~/Radio` (or any directory you prefer):

```sh
git clone https://github.com/sidequest-chain/RATA.git ~/Radio
cd ~/Radio
```

*(Alternatively, `./install_service.sh --install-deps` in the service setup step can install `vlc`, `python3-vlc`, and `alsa-utils` for you.)*

## Finding the Correct Audio Device

List available playback hardware devices with:

```sh
aplay -l
```

Example output:

```text
**** List of PLAYBACK Hardware Devices ****
card 0: vc4hdmi0 [vc4-hdmi-0], device 0: MAI PCM i2s-hifi-0 [MAI PCM i2s-hifi-0]
card 1: vc4hdmi1 [vc4-hdmi-1], device 0: MAI PCM i2s-hifi-0 [MAI PCM i2s-hifi-0]
card 2: Headphones [bcm2835 Headphones], device 0: bcm2835 Headphones [bcm2835 Headphones]
```

* **Raspberry Pi OS Trixie Lite (ALSA):** Leave `audio_output_device = ""` in `config.toml` to auto-detect the headphone/analog jack, or set a specific ALSA device such as `"hw:2,0"`.
* **Raspberry Pi OS Trixie Desktop (PipeWire):** If direct hardware access (`hw:X,Y`) reports *Device or resource busy* because PipeWire owns the card, set `audio_output_device = "default"` so ALSA routes cleanly through `pipewire-alsa`.

## Configuration

Place `config.toml` inside your RATA working directory. At startup, `play_audio.py` resolves its working directory automatically in this order:

1. `RATA_DIR` environment variable (if set),
2. the directory containing `play_audio.py` (when `config.toml` exists alongside it),
3. fallback `~/Radio/`.

### Operating Hours & Native Time Syntax

```toml
audio_output_device = ""
background_music_folder = "bgmusic"

default_open_time = 09:00:00
default_close_time = 21:00:00

[weekly_schedule]
# monday = { open_time = 11:00:00, close_time = 18:30:00 }
monday    = {}
tuesday   = {}
```

Legacy store configurations using quoted strings (`"09:00"`) and `[weekly_schedule.monday]` sections continue to work without any changes.

### Background Music

1. Create a `bgmusic` directory inside your working directory (or set `background_music_folder` to an absolute path or a path relative to the working directory).
2. Place `.mp3` or `.wav` files in that directory.
3. Tracks are sorted deterministically by filename and played in a loop during operating hours (adjusted by `time_before_opening` and `time_after_closing`).

### Announcements

Configure daily announcements under `default_announcements`, or override specific weekdays under `[announcements]`:

```toml
default_announcements = { "12:00" = "announcements/noon_chime.mp3" }

[announcements]
friday = { "12:00" = "announcements/noon_chime.mp3", "18:00" = "announcements/weekend_promo.mp3" }
```

* Relative file paths are resolved against the RATA working directory; absolute paths are also supported.
* If a weekday table under `[announcements]` is non-empty, it replaces `default_announcements` for that day.
* During an announcement, background music volume automatically ducks to `20%` and is restored to `100%` once the announcement finishes (or errors).

### Automatic Config Reload & Memory Logging

* `config_check_interval` (default: `120` minutes) controls how often `play_audio.py` checks `config.toml` for changes and reloads automatically. To apply edits immediately without waiting, run `sudo systemctl restart radio.service`.
* Set `enable_memory_logging = true` to log process RSS memory usage in KB at startup, track changes, and end-of-day stops for troubleshooting.

## Setup the Service (Systemd)

### Option 1: Automatic Setup with `install_service.sh` (Recommended)

Run the installer script from your RATA directory. It automatically detects your current non-root username and directory, creates `bgmusic/` if missing, ensures the user is in the `audio` group, writes `/etc/systemd/system/radio.service`, and enables/starts the service:

```sh
chmod +x install_service.sh
./install_service.sh
```

Useful flags and options:

* `./install_service.sh --install-deps` — also installs `vlc`, `python3-vlc`, and `alsa-utils` via `apt-get`.
* `./install_service.sh --no-start` — installs and enables the unit without starting it yet.
* `./install_service.sh <username>` — installs the service for a specific system user instead of the current user.

### Option 2: Manual Setup

Create `/etc/systemd/system/radio.service` (replace `User=pi` and `/home/pi/Radio` with your actual Raspberry Pi username and RATA directory):

```ini
[Unit]
Description=RATA Player Service
After=multi-user.target sound.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 /home/pi/Radio/play_audio.py
WorkingDirectory=/home/pi/Radio
Environment=RATA_DIR=/home/pi/Radio
StandardOutput=journal
StandardError=journal
Restart=always
RestartSec=5
User=pi

[Install]
WantedBy=multi-user.target
```

Enable and start the service:

```sh
sudo systemctl daemon-reload
sudo systemctl enable radio.service
sudo systemctl start radio.service
```

## Logs

View service logs in real time:

```sh
sudo journalctl -u radio.service -f
```

Daily application logs are also written to `logs/` inside your working directory (for example, `12152026.log`).

## Testing

Run the unit test suite (mocks VLC so it executes without audio hardware):

```sh
python3 -m unittest discover -s tests -v
```

## License

Licensed under the **EUPL 1.2**. See [LICENSE](LICENSE) for full terms.
