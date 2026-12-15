# RATA (Retail Audio Timing Application)

Look, if you need simple background music and announcements in your shop, and you've got a Raspberry Pi lying around, RATA is basically that script that just... does it. No fancy frills, no complex setups (at least for the technical people). You tell it what music to play, when to make an announcement, and it just runs in the background.

It's built with the idea that if something works reliably, you stick with it. You set it up, forget about it, and your customers get their tunes and timely messages. It's especially handy for smaller places that don't need expensive, over-engineered sound systems.

As an IT technician myself, I use this exact script across a chain of stores. It perfectly fulfills its purpose as a low-cost solution that simply works, which means management doesn't have a reason to complain. It's the kind of practical tool that solves a problem without creating new ones.

**Development style:** This project gets updates when the developer either feels like adding something new, or more importantly, when there's an actual need to make it work with newer systems or fix something. It's not on a strict release schedule, but it gets the job done.

## Index

* [Requirements](#requirements)
* [Installation](#installation)
* [Audio Device Configuration](#audio-device-configuration)
* [Configuration](#configuration)
  * [Operating Hours & Weekly Schedule](#operating-hours--weekly-schedule)
  * [Background Music](#background-music)
  * [Announcements](#announcements)
  * [Config Reload & Memory Logging](#config-reload--memory-logging)
* [Running as a Systemd Service](#running-as-a-systemd-service)
* [Logs & Troubleshooting](#logs--troubleshooting)
* [Testing](#testing)
* [License](#license)

## Requirements

* **Target OS:** Raspberry Pi OS Trixie (Debian 13) and Bookworm (Debian 12). Headless Lite is the default deployment target.
* **Python:** 3.11+ (Raspberry Pi OS Trixie includes Python 3.13 with standard-library `tomllib`; no `pip` or `venv` packages are needed). Older Raspberry Pi OS Bullseye (Python 3.9) additionally requires `sudo apt-get install -y python3-tomli`.
* **System Packages (Headless Default):** `vlc-bin`, `vlc-plugin-base`, `python3-vlc`, and `alsa-utils` installed with `--no-install-recommends` (avoids Qt6, GTK3, X11, and Wayland GUI dependencies).

## Installation

1. Clone the repository into `~/Radio` (or any target directory):

```sh
sudo apt-get update
sudo apt-get install -y git
git clone https://github.com/sidequest-chain/RATA.git ~/Radio
cd ~/Radio
```

2. Install system audio dependencies using either option below:

**Headless (Default / Recommended for Raspberry Pi OS Lite):**

```sh
sudo apt-get update
sudo apt-get install -y --no-install-recommends vlc-bin vlc-plugin-base python3-vlc alsa-utils
```

**Full VLC (Optional, if desktop VLC GUI and video output plugins are also required):**

```sh
sudo apt-get update
sudo apt-get install -y vlc python3-vlc alsa-utils
```

*(If you use `./install_service.sh` in the service setup step, pass `--install-deps` for the headless package set or `--install-deps-full` for the full package set.)*

## Audio Device Configuration

List available ALSA playback devices:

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

Set `audio_output_device` in `config.toml`:

* `""` (empty): auto-detects the Raspberry Pi headphone/analog ALSA output via `aplay -l`, falling back to checking `/dev/snd/pcmC0D0p` and `/dev/snd/pcmC1D0p`.
* `"hw:X,Y"`: targets a specific ALSA hardware device (e.g., `"hw:2,0"` on Raspberry Pi OS Lite).
* `"default"`: routes audio through the ALSA default device (`pipewire-alsa`) on Raspberry Pi OS Desktop (PipeWire) if direct `hw:X,Y` access fails with *Device or resource busy*.

## Configuration

Edit `config.toml` in your RATA directory. At startup, `play_audio.py` resolves `WORKING_DIR` in this order:

1. `RATA_DIR` environment variable (if set),
2. the directory containing `play_audio.py` (when `config.toml` exists in the same directory),
3. fallback `~/Radio`.

### Operating Hours & Weekly Schedule

`config.toml` uses TOML v1.0.0 native times (`HH:MM:SS`) and inline weekday tables:

```toml
audio_output_device = ""
background_music_folder = "bgmusic"

default_open_time = 09:00:00
default_close_time = 21:00:00
time_before_opening = 15
time_after_closing = 15

[weekly_schedule]
# monday = { open_time = 11:00:00, close_time = 18:30:00 }
monday    = {}
tuesday   = {}
```

* Playback runs between `(open_time - time_before_opening)` and `(close_time + time_after_closing)`, including windows that cross midnight.
* Legacy store configs using quoted time strings (`"09:00"`) and `[weekly_schedule.<day>]` tables remain 100% supported.
* At midnight, `play_audio.py` rotates the log file and recomputes the new weekday's schedule and announcements.

### Background Music

1. Create `bgmusic/` inside the working directory, or set `background_music_folder` to an absolute path or a path relative to the working directory.
2. Place `.mp3` or `.wav` files in that directory.
3. Tracks are sorted case-insensitively by filename and played in a continuous loop during the active schedule window. If a track enters `vlc.State.Error`, playback advances to the next file.

### Announcements

Configure daily announcements in `default_announcements`, or override specific weekdays under `[announcements]`:

```toml
default_announcements = { "12:00" = "announcements/noon_chime.mp3" }

[announcements]
friday = { "12:00" = "announcements/noon_chime.mp3", "18:00" = "announcements/weekend_promo.mp3" }
```

* Relative paths are resolved against `WORKING_DIR`; absolute paths are also supported.
* A non-empty weekday table under `[announcements]` replaces `default_announcements` for that day.
* When an announcement triggers, background music volume is set to `20%` and restored to `100%` in a `finally` block regardless of whether playback succeeds, errors, or times out.

### Config Reload & Memory Logging

* `config_check_interval` (default: `120` minutes) sets how often `play_audio.py` hashes `config.toml` using monotonic elapsed time and reloads on change. To apply edits immediately, run `sudo systemctl restart radio.service`.
* `enable_memory_logging = true` logs process peak RSS memory in KB via `resource.getrusage` on startup, track switches, and end-of-day stops.

## Running as a Systemd Service

### Option 1: Automatic Setup (`install_service.sh`)

Run from the cloned RATA directory:

```sh
chmod +x install_service.sh
./install_service.sh --install-deps
```

`install_service.sh` performs the following steps:

1. Detects the target non-root user (`<username>` argument -> `$SUDO_USER` -> current user; refuses implicit `root`) and script directory.
2. Ensures `bgmusic/` exists and adds the target user to the `audio` group if present.
3. Checks required packages or installs them (`--install-deps` for headless `vlc-bin vlc-plugin-base python3-vlc alsa-utils`, or `--install-deps-full` for desktop `vlc`).
4. Writes `/etc/systemd/system/radio.service` with `WorkingDirectory` and `Environment=RATA_DIR` set to the script directory.
5. Runs `systemctl daemon-reload`, `systemctl enable radio.service`, and `systemctl restart radio.service` (skip restart with `--no-start`).

### Option 2: Manual Setup

Create `/etc/systemd/system/radio.service` (replace `<user>` and `/home/<user>/Radio` with your system username and directory):

```ini
[Unit]
Description=RATA Player Service
After=multi-user.target sound.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 /home/<user>/Radio/play_audio.py
WorkingDirectory=/home/<user>/Radio
Environment=RATA_DIR=/home/<user>/Radio
StandardOutput=journal
StandardError=journal
Restart=always
RestartSec=5
User=<user>

[Install]
WantedBy=multi-user.target
```

Enable and start the service:

```sh
sudo systemctl daemon-reload
sudo systemctl enable radio.service
sudo systemctl start radio.service
```

## Logs & Troubleshooting

* Service status and live `systemd` journal output:
  ```sh
  sudo systemctl status radio.service
  sudo journalctl -u radio.service -f
  ```
* Daily application logs are written to `<working_dir>/logs/MMDDYYYY.log`.
* To test headless audio output directly on the target device without `play_audio.py`:
  ```sh
  cvlc --aout alsa --no-video --alsa-audio-device default /path/to/test.mp3
  ```

## Testing

Run the unit test suite (uses mocked `vlc` so no audio hardware is required):

```sh
python3 -m unittest discover -s tests -v
```

## License

Licensed under the **EUPL 1.2**. See [LICENSE](LICENSE).
