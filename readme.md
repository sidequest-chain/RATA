# RATA (Retail Audio Timing Application)

If you need simple background music and scheduled announcements in a shop on a Raspberry Pi, RATA is built to stay out of your way and run reliably. You configure your opening hours, music folder, and optional announcements in `config.toml`, and the script handles playback, volume ducking, midnight schedule rollovers, and daily log rotation automatically.

## Technical Overview

* **Target Platform:** Raspberry Pi OS Trixie (Debian 13) — also compatible with Bookworm and Bullseye.
* **Runtime:** Python 3.11+ (Raspberry Pi OS Trixie ships with Python 3.13 and built-in `tomllib`, so no `pip` or `venv` packages are required).
* **System Dependencies:** `vlc`, `python3-vlc`, and `alsa-utils`.
* **Config Standard:** TOML v1.0.0 native times (`HH:MM:SS`), with full backward compatibility for legacy `"HH:MM"` string configs and `[weekly_schedule.<day>]` sections.

## Installation

Update your Raspberry Pi and install the required system packages:

```sh
sudo apt update && sudo apt upgrade -y
sudo apt install -y vlc python3-vlc alsa-utils
```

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

Place `config.toml` inside your working directory (default: `~/Radio/`).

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

1. Create a `bgmusic` directory inside `~/Radio/` (or set `background_music_folder` to an absolute path or a path relative to `~/Radio/`).
2. Place `.mp3` or `.wav` files in that directory.
3. Tracks are sorted deterministically by filename and played in a loop during operating hours (adjusted by `time_before_opening` and `time_after_closing`).

## Setup the Service (Systemd)

Create `/etc/systemd/system/radio.service` to run RATA in the background and start automatically on boot:

```ini
[Unit]
Description=RATA Player Service
After=multi-user.target sound.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 /home/pi/Radio/play_audio.py
WorkingDirectory=/home/pi/Radio
StandardOutput=journal
StandardError=journal
Restart=always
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

Daily application logs are also written to `~/Radio/logs/` (for example, `12152026.log`).

## Testing

Run the unit test suite (mocks VLC so it executes without audio hardware):

```sh
python3 -m unittest discover -s tests -v
```
