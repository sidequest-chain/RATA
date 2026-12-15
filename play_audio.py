# -*- coding: utf-8 -*-
from datetime import datetime, time as dt_time, timedelta
import hashlib
import logging
import os
import re
import subprocess
import time
from typing import Optional, Union

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib  # Fallback for Python < 3.11

try:
    import resource
except ImportError:
    resource = None

import vlc

def resolve_working_dir(script_path: Optional[str] = None, env: Optional[dict] = None) -> str:
    """Resolve working directory: RATA_DIR env -> script directory (if config.toml exists) -> ~/Radio."""
    env_map = os.environ if env is None else env
    env_dir = env_map.get("RATA_DIR")
    if isinstance(env_dir, str) and env_dir.strip():
        return os.path.abspath(os.path.expanduser(env_dir.strip()))

    script_dir = os.path.dirname(os.path.abspath(script_path or __file__))
    if os.path.isfile(os.path.join(script_dir, "config.toml")):
        return script_dir

    return os.path.abspath(os.path.expanduser("~/Radio"))


# Working directories and file paths
WORKING_DIR = resolve_working_dir()
CONFIG_PATH = os.path.join(WORKING_DIR, "config.toml")
LOG_DIR = os.path.join(WORKING_DIR, "logs")
LOG_FILE: Optional[str] = None

CONFIG_ERROR_RETRY_SECONDS = 60
ANNOUNCEMENT_TIMEOUT_SECONDS = 300

# Configure root logger and common formatter (file handlers are attached at runtime)
logger = logging.getLogger()
logger.setLevel(logging.INFO)
log_formatter = logging.Formatter("%(asctime)s %(levelname)s:%(message)s")


def setup_logging(log_dir: Optional[str] = None, now: Optional[datetime] = None) -> str:
    """Configure daily file logging, rotating out any previous FileHandlers."""
    global LOG_FILE

    target_dir = log_dir or LOG_DIR
    os.makedirs(target_dir, exist_ok=True)

    current_dt = now or datetime.now()
    current_log_filename = os.path.join(target_dir, current_dt.strftime("%m%d%Y") + ".log")

    for handler in logger.handlers[:]:
        if isinstance(handler, logging.FileHandler):
            handler.close()
            logger.removeHandler(handler)

    file_handler = logging.FileHandler(current_log_filename, encoding="utf-8")
    file_handler.setFormatter(log_formatter)
    logger.addHandler(file_handler)

    LOG_FILE = current_log_filename
    logging.info("Logging setup/reconfigured. Now logging to: %s", LOG_FILE)
    return current_log_filename


def log_memory_usage(enabled: bool = False) -> None:
    """Log peak process resident set size (RSS) when enabled on Unix systems."""
    if not enabled or resource is None:
        return
    try:
        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        logging.info("Memory Usage (RSS): %s KB", usage)
    except Exception as exc:
        logging.error("Failed to log memory usage: %s", exc)


class RadioPlayer:
    """Manages a persistent VLC instance and background/announcement playback."""

    def __init__(self, audio_device_name: Optional[str]) -> None:
        self.audio_device_name = audio_device_name
        self.instance = None
        self.player = None
        self.current_volume = 100
        self._init_vlc()

    def _init_vlc(self) -> None:
        """Initialize (or reinitialize) the underlying VLC instance and media player."""
        if self.player:
            self.player.release()
            self.player = None
        if self.instance:
            self.instance.release()
            self.instance = None

        args = ["--aout=alsa", "--no-video"]
        if self.audio_device_name:
            args.append(f"--alsa-audio-device={self.audio_device_name}")
        else:
            logging.warning("No audio device provided to RadioPlayer, using default device.")

        try:
            self.instance = vlc.Instance(*args)
            self.player = self.instance.media_player_new()
            logging.info("Initialized VLC Instance with device: %s", self.audio_device_name)
        except Exception as exc:
            logging.error("Failed to initialize VLC: %s", exc)

    def play_file(self, file_path: str, volume: Optional[int] = None) -> bool:
        """Start playing a background audio file and return whether playback started."""
        if not self.instance or not self.player:
            logging.error("VLC not initialized, cannot play.")
            return False

        if not os.path.exists(file_path):
            logging.error("File not found: %s", file_path)
            return False

        if volume is not None:
            self.current_volume = volume

        media = self.instance.media_new(file_path)
        try:
            self.player.set_media(media)
        finally:
            if hasattr(media, "release"):
                media.release()

        self.player.audio_set_volume(self.current_volume)
        result = self.player.play()
        if result == -1:
            logging.error("VLC failed to start playback for %s.", file_path)
            return False

        logging.info("Started playing %s with volume %s.", file_path, self.current_volume)
        return True

    def stop(self) -> None:
        """Stop background playback."""
        if self.player:
            self.player.stop()
            logging.info("Stopped playback.")

    def set_volume(self, volume: int) -> None:
        """Set playback volume for the background media player."""
        self.current_volume = volume
        if self.player:
            self.player.audio_set_volume(volume)

    def get_state(self):
        """Return current VLC player state, or NothingSpecial if uninitialized."""
        if self.player:
            return self.player.get_state()
        return vlc.State.NothingSpecial

    def play_announcement(self, file_path: str, timeout: float = ANNOUNCEMENT_TIMEOUT_SECONDS) -> bool:
        """Play a one-shot announcement safely with error and timeout guards."""
        if not self.instance:
            logging.error("VLC instance not initialized, cannot play announcement.")
            return False

        if not os.path.exists(file_path):
            logging.error("Announcement file not found: %s", file_path)
            return False

        temp_player = self.instance.media_player_new()
        media = self.instance.media_new(file_path)
        try:
            temp_player.set_media(media)
        finally:
            if hasattr(media, "release"):
                media.release()

        try:
            temp_player.audio_set_volume(100)
            if temp_player.play() == -1:
                logging.error("Failed to start announcement playback: %s", file_path)
                return False

            logging.info("Playing announcement: %s", file_path)
            now_mono = time.monotonic()
            deadline = now_mono + timeout
            start_deadline = now_mono + min(10.0, timeout)
            started = False

            while True:
                state = temp_player.get_state()
                if state in (vlc.State.Playing, vlc.State.Buffering):
                    started = True

                if state == vlc.State.Ended:
                    logging.info("Announcement finished.")
                    return True

                if state == vlc.State.Error:
                    logging.error("Announcement playback error for: %s", file_path)
                    return False

                now_mono = time.monotonic()
                if state == vlc.State.Stopped:
                    if started:
                        logging.info("Announcement finished (stopped after playback).")
                        return True
                    if now_mono >= start_deadline:
                        logging.error("Announcement stopped before starting: %s", file_path)
                        return False

                if state == vlc.State.NothingSpecial and now_mono >= start_deadline:
                    logging.error("Announcement did not start in time: %s", file_path)
                    return False

                if now_mono >= deadline:
                    logging.error("Announcement timed out after %ss: %s", timeout, file_path)
                    return False

                time.sleep(0.5)
        finally:
            temp_player.stop()
            temp_player.release()

    def release(self) -> None:
        """Stop playback and release all VLC player and instance resources."""
        if self.player:
            self.player.stop()
            self.player.release()
            self.player = None
        if self.instance:
            self.instance.release()
            self.instance = None
        logging.info("Released VLC resources.")


def parse_time_native(value) -> dt_time:
    """Parse native TOML time/datetime objects or 'HH:MM[:SS]' strings into datetime.time."""
    if isinstance(value, datetime):
        return value.time().replace(microsecond=0)
    if isinstance(value, dt_time):
        return value.replace(microsecond=0)
    if isinstance(value, str):
        cleaned = value.strip()
        for fmt in ("%H:%M:%S", "%H:%M"):
            try:
                return datetime.strptime(cleaned, fmt).time()
            except ValueError:
                continue
    raise ValueError(f"Unsupported time format: {value!r}")


def normalize_time_key(key) -> str:
    """Normalize an announcement schedule key into 'HH:MM' format."""
    return parse_time_native(key).strftime("%H:%M")


def load_config(file_path: str) -> Optional[dict]:
    """Load and validate configuration from a TOML file."""
    required_keys = (
        "default_open_time",
        "default_close_time",
        "time_before_opening",
        "time_after_closing",
        "config_check_interval",
    )
    try:
        with open(file_path, "rb") as f:
            config = tomllib.load(f)

        missing = [key for key in required_keys if key not in config]
        if missing:
            raise ValueError(f"Missing required configuration keys: {', '.join(missing)}")

        parse_time_native(config["default_open_time"])
        parse_time_native(config["default_close_time"])

        interval = config["config_check_interval"]
        if isinstance(interval, bool) or not isinstance(interval, (int, float)) or interval <= 0:
            raise ValueError(f"config_check_interval must be a positive number, got {interval!r}")

        for offset_key in ("time_before_opening", "time_after_closing"):
            offset_val = config[offset_key]
            if isinstance(offset_val, bool) or not isinstance(offset_val, (int, float)):
                raise ValueError(f"{offset_key} must be a number, got {offset_val!r}")

        logging.info("Configuration file loaded successfully.")
        return config
    except Exception as exc:
        logging.error("Error loading configuration file %s: %s", file_path, exc)
        return None


def get_current_time() -> dt_time:
    """Return the current local wall-clock time without microseconds."""
    return datetime.now().replace(microsecond=0).time()


def get_today_schedule(config: dict, now: Optional[datetime] = None) -> tuple[dt_time, dt_time]:
    """Return parsed (open_time, close_time) for the weekday of 'now'."""
    current_dt = now or datetime.now()
    today = current_dt.strftime("%A").lower()

    default_open_time = config["default_open_time"]
    default_close_time = config["default_close_time"]

    weekly_schedule = config.get("weekly_schedule", {})
    day_schedule = weekly_schedule.get(today, {}) if isinstance(weekly_schedule, dict) else {}
    if not isinstance(day_schedule, dict):
        day_schedule = {}

    open_raw = day_schedule.get("open_time", default_open_time)
    close_raw = day_schedule.get("close_time", default_close_time)
    return parse_time_native(open_raw), parse_time_native(close_raw)


def get_today_announcements(config: dict, now: Optional[datetime] = None) -> dict[str, str]:
    """Return normalized {'HH:MM': filepath} announcements for the weekday of 'now'."""
    current_dt = now or datetime.now()
    today = current_dt.strftime("%A").lower()

    default_announcements = config.get("default_announcements", {})
    if not isinstance(default_announcements, dict):
        default_announcements = {}

    all_announcements = config.get("announcements", {})
    day_announcements = all_announcements.get(today) if isinstance(all_announcements, dict) else None
    raw_announcements = day_announcements if day_announcements else default_announcements

    normalized: dict[str, str] = {}
    if not isinstance(raw_announcements, dict):
        return normalized

    for time_key, file_path in raw_announcements.items():
        try:
            normalized_key = normalize_time_key(time_key)
        except ValueError:
            logging.warning("Skipping invalid announcement time key %r.", time_key)
            continue
        normalized[normalized_key] = str(file_path)

    return normalized


def compute_daily_schedule(
    config: dict, now: Optional[datetime] = None
) -> tuple[dt_time, dt_time, dict[str, str]]:
    """Compute (start_time, end_time, announcements) for the date of 'now'."""
    current_dt = now or datetime.now()
    open_time, close_time = get_today_schedule(config, now=current_dt)
    time_before_opening = config["time_before_opening"]
    time_after_closing = config["time_after_closing"]

    start_time = (
        datetime.combine(current_dt.date(), open_time) - timedelta(minutes=time_before_opening)
    ).time()
    end_time = (
        datetime.combine(current_dt.date(), close_time) + timedelta(minutes=time_after_closing)
    ).time()
    announcements = get_today_announcements(config, now=current_dt)
    return start_time, end_time, announcements


def is_time_between(begin_time: dt_time, end_time: dt_time, check_time: Optional[dt_time] = None) -> bool:
    """Return True if check_time lies within [begin_time, end_time], supporting midnight wrap."""
    if check_time is None:
        check_time = get_current_time()
    if begin_time <= end_time:
        return begin_time <= check_time <= end_time
    return check_time >= begin_time or check_time <= end_time


def detect_raspberry_pi_audio_device() -> Union[str, None]:
    """Auto-detect an ALSA playback device for Raspberry Pi analog/headphone output."""
    logging.info("Attempting to auto-detect Raspberry Pi audio device...")
    try:
        result = subprocess.run(["aplay", "-l"], capture_output=True, text=True, check=False)
        if result.returncode == 0:
            lines = result.stdout.splitlines()
            device_pattern = re.compile(r"card (\d+): .*\[(.*)\].*device (\d+):")

            found_devices = []
            for line in lines:
                match = device_pattern.search(line)
                if match:
                    card_num = match.group(1)
                    description = match.group(2).lower()
                    device_num = match.group(3)

                    is_headphone = "headphones" in description
                    is_analog = "analog" in description or "analogue" in description
                    is_bcm2835 = "bcm2835" in description
                    is_hdmi = "hdmi" in description

                    if is_headphone or is_analog or (is_bcm2835 and not is_hdmi):
                        device_str = f"hw:{card_num},{device_num}"
                        logging.info("Found potential device: %s with description: %s", device_str, description)
                        if is_headphone:
                            found_devices.insert(0, device_str)
                        else:
                            found_devices.append(device_str)

            if found_devices:
                selected_device = found_devices[0]
                logging.info("Auto-detected audio device from 'aplay -l': %s", selected_device)
                return selected_device
        else:
            logging.warning("'aplay -l' failed: %s. Stderr: %s", result.returncode, result.stderr)

    except FileNotFoundError:
        logging.warning("'aplay' command not found. Cannot auto-detect using 'aplay -l'.")
    except Exception as exc:
        logging.error("Error during 'aplay -l' parsing: %s", exc)

    logging.info("Falling back to checking common ALSA device nodes for Raspberry Pi.")
    common_devices = ["hw:0,0", "hw:1,0"]

    for device in common_devices:
        try:
            parts = device.split(":")
            if len(parts) == 2:
                card_device = parts[1].split(",")
                if len(card_device) == 2:
                    device_path = f"/dev/snd/pcmC{card_device[0]}D{card_device[1]}p"
                    if os.path.exists(device_path):
                        logging.info("Verified existence of fallback device: %s (found %s)", device, device_path)
                        return device
        except Exception as exc:
            logging.error("Error checking fallback device %s: %s", device, exc)

    logging.warning("No common ALSA devices (hw:0,0 or hw:1,0) found via file check.")
    return None


def get_file_hash(file_path: str) -> str:
    """Return the MD5 hex digest of a file's contents."""
    hasher = hashlib.md5()
    with open(file_path, "rb") as f:
        hasher.update(f.read())
    return hasher.hexdigest()


def resolve_music_folder(config: dict, working_dir: str = WORKING_DIR) -> Optional[str]:
    """Resolve the background music folder from config (supporting relative paths) or default 'bgmusic'."""
    configured = config.get("background_music_folder")
    default_music_folder = os.path.join(working_dir, "bgmusic")

    if isinstance(configured, str) and configured.strip():
        candidate = os.path.expanduser(configured.strip())
        if not os.path.isabs(candidate):
            candidate = os.path.join(working_dir, candidate)
        if os.path.isdir(candidate):
            return candidate
        logging.warning("Configured background_music_folder not found: %s. Falling back to default.", candidate)

    if os.path.isdir(default_music_folder):
        logging.info("Using default background music folder: %s", default_music_folder)
        return default_music_folder

    logging.warning("No valid music folder found. No background music will play.")
    return None


def load_audio_files(music_folder_path: str) -> list[str]:
    """Return deterministically sorted .mp3 and .wav file paths inside music_folder_path."""
    audio_files: list[str] = []
    if not os.path.isdir(music_folder_path):
        logging.warning("Music folder not found: %s", music_folder_path)
        return audio_files

    for file_name in sorted(os.listdir(music_folder_path), key=str.lower):
        if file_name.lower().endswith((".mp3", ".wav")):
            audio_files.append(os.path.join(music_folder_path, file_name))

    if not audio_files:
        logging.warning("No audio files found in: %s", music_folder_path)
    else:
        logging.info("Loaded audio files: %s", audio_files)
    return audio_files


def main() -> bool:
    """Run the playback loop. Returns True on config reload, False on fatal config error."""
    if not any(isinstance(handler, logging.FileHandler) for handler in logger.handlers):
        setup_logging()

    config = load_config(CONFIG_PATH)
    if config is None:
        logging.error("Failed to load configuration. Waiting before retry.")
        return False

    audio_device_from_config = config.get("audio_output_device")
    if isinstance(audio_device_from_config, str) and audio_device_from_config.strip():
        audio_device = audio_device_from_config.strip()
        logging.info("Using audio output device from config file: %s", audio_device)
    else:
        logging.info("Audio output device not configured. Attempting auto-detection.")
        audio_device = detect_raspberry_pi_audio_device()

    now_dt = datetime.now()
    start_time, end_time, announcements = compute_daily_schedule(config, now=now_dt)
    config_check_interval_seconds = float(config["config_check_interval"]) * 60.0

    logging.info("Initial schedule loaded: start time: %s, end time: %s", start_time, end_time)
    logging.info("Today's announcements: %s", announcements)

    enable_memory_logging = bool(config.get("enable_memory_logging", False))
    log_memory_usage(enable_memory_logging)

    last_hash = get_file_hash(CONFIG_PATH)
    last_config_check = time.monotonic()

    music_folder = resolve_music_folder(config, working_dir=WORKING_DIR)
    audio_files = load_audio_files(music_folder) if music_folder else []

    radio_player = RadioPlayer(audio_device)
    last_announcement_time: Optional[str] = None
    file_index = 0
    consecutive_errors = 0
    current_date = now_dt.date()

    try:
        while True:
            now_dt = datetime.now()
            now = now_dt.replace(microsecond=0).time()
            now_str = now.strftime("%H:%M")

            # Roll over logs, operating schedule, and announcements at midnight
            if now_dt.date() != current_date:
                setup_logging(now=now_dt)
                current_date = now_dt.date()
                start_time, end_time, announcements = compute_daily_schedule(config, now=now_dt)
                last_announcement_time = None
                logging.info(
                    "Day changed (%s). Updated schedule: start=%s, end=%s, announcements=%s",
                    current_date.isoformat(),
                    start_time,
                    end_time,
                    announcements,
                )

            # Check for scheduled announcements
            if now_str in announcements and last_announcement_time != now_str:
                announcement_file = os.path.expanduser(announcements[now_str])
                if not os.path.isabs(announcement_file):
                    announcement_file = os.path.join(WORKING_DIR, announcement_file)

                logging.info("Playing announcement: %s at %s", announcement_file, now_str)
                radio_player.set_volume(20)
                try:
                    radio_player.play_announcement(announcement_file)
                finally:
                    radio_player.set_volume(100)
                last_announcement_time = now_str

            # Manage background music playback
            if audio_files:
                if is_time_between(start_time, end_time, check_time=now):
                    state = radio_player.get_state()
                    if state == vlc.State.Ended:
                        logging.info("Finished playing %s.", audio_files[file_index])
                        file_index = (file_index + 1) % len(audio_files)
                        consecutive_errors = 0
                        radio_player.play_file(audio_files[file_index])
                        log_memory_usage(enable_memory_logging)
                    elif state == vlc.State.Error:
                        logging.error("Playback error on %s. Advancing to next track.", audio_files[file_index])
                        file_index = (file_index + 1) % len(audio_files)
                        consecutive_errors += 1
                        if consecutive_errors >= len(audio_files):
                            logging.error("All tracks encountered playback errors; pausing briefly before retry.")
                            time.sleep(5)
                            consecutive_errors = 0
                        radio_player.play_file(audio_files[file_index])
                        log_memory_usage(enable_memory_logging)
                    elif state in (vlc.State.NothingSpecial, vlc.State.Stopped):
                        logging.info("Within time window, starting playback.")
                        radio_player.play_file(audio_files[file_index])
                        log_memory_usage(enable_memory_logging)
                    elif state == vlc.State.Playing:
                        consecutive_errors = 0
                else:
                    if radio_player.get_state() not in (vlc.State.Stopped, vlc.State.NothingSpecial):
                        radio_player.stop()
                        log_memory_usage(enable_memory_logging)
            else:
                if radio_player.get_state() not in (vlc.State.Stopped, vlc.State.NothingSpecial):
                    radio_player.stop()
                    log_memory_usage(enable_memory_logging)

            # Check configuration file for changes at the configured monotonic interval
            now_mono = time.monotonic()
            if now_mono - last_config_check >= config_check_interval_seconds:
                last_config_check = now_mono
                try:
                    current_hash = get_file_hash(CONFIG_PATH)
                except OSError as exc:
                    logging.warning("Unable to read config file hash: %s", exc)
                else:
                    if current_hash != last_hash:
                        logging.info("Configuration change detected. Reloading main logic.")
                        return True

            time.sleep(1)
    finally:
        radio_player.release()


if __name__ == "__main__":
    setup_logging()
    logging.info("Starting the script.")
    while True:
        try:
            should_reload_immediately = main()
            if not should_reload_immediately:
                time.sleep(CONFIG_ERROR_RETRY_SECONDS)
        except KeyboardInterrupt:
            logging.info("Received KeyboardInterrupt, shutting down.")
            break
        except Exception:
            logging.exception("Unexpected error in main loop")
            time.sleep(CONFIG_ERROR_RETRY_SECONDS)
