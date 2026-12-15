# RATA — AI Agent & Developer Directives (AGENTS.md)

> **READ THIS FIRST BEFORE MODIFYING CODE.**
> This document establishes mandatory engineering directives, architectural invariants, and verification rules for AI agents and contributors working in the RATA repository.

---

## 1. Project Mission & Target Runtime

RATA (Retail Audio Timing Application) is a lightweight, unattended background music and announcement scheduler built for Raspberry Pi store deployments.

* **Target OS:** Raspberry Pi OS Trixie (Debian 13), running as a `systemd` service (`radio.service`).
* **Target Python:** Python 3.13 (minimum supported: Python 3.11+ using stdlib `tomllib`).
* **System Packages:** `vlc-bin`, `vlc-plugin-base`, `python3-vlc`, `alsa-utils` (installed via `apt --no-install-recommends` for headless operation; `RadioPlayer` passes `--aout=alsa` and `--no-video`).
* **License:** EUPL 1.2 (`LICENSE`).

---

## 2. Core Engineering Principles

* **Surgical Scope:** Modify only the files and logic required for the requested feature or bug fix. Avoid unsolicited rewrites of working code.
* **English Source Standard:** All code, inline comments, docstrings, logging messages, and documentation in the repository must be written in clear, idiomatic English.
* **Operational Observability:** Preserve structured `logging` diagnostics so store deployments remain debuggable via daily log files (`logs/MMDDYYYY.log`) and `journalctl -u radio.service`.

---

## 3. Architectural & Reliability Invariants

Never violate the following invariants:

1. **Zero External `pip` / TOML Dependencies:**
   * Configuration parsing must use Python's standard library `tomllib` (with an optional fallback to `tomli` only for older Python runtimes). Never introduce `pip`-only dependencies that break system-package deployment on Debian/Raspberry Pi OS.
2. **100% Backward Compatibility with Existing Store Configs:**
   * The repository template uses TOML v1.0.0 native times (`09:00:00`) and inline tables (`monday = {}`), but `play_audio.py` must continue to parse legacy `"HH:MM"` string times and `[weekly_schedule.<day>]` sections without error.
3. **Midnight Rollover Completeness:**
   * When the calendar date changes, RATA must rotate the log file **and** recompute the new weekday's opening/closing schedule and announcements (and reset `last_announcement_time`).
4. **Monotonic Config Reload Timing:**
   * Periodic `config.toml` change detection must use `time.monotonic()` elapsed seconds (`config_check_interval * 60`), never modulo arithmetic on `datetime.minute` (`0..59`), which breaks for intervals `>= 60`.
5. **VLC Resource Safety & Non-Hanging Loops:**
   * All `vlc.Media`, `vlc.MediaPlayer`, and `vlc.Instance` objects must be cleanly released (`release()`), including on configuration reload and shutdown.
   * Announcement playback must guard against `vlc.State.Error`, `vlc.State.Stopped`, failed `play() == -1`, and timeouts, and must **always** restore background music volume inside a `finally` block.
   * Background playback must recover from `vlc.State.Error` by advancing tracks instead of stalling.
6. **No Tight Error Loops:**
   * Missing or malformed `config.toml` must pause (`CONFIG_ERROR_RETRY_SECONDS`) before retrying so a broken config never causes 100% CPU usage or fills the SD card with logs.
7. **Cross-Platform Testability:**
   * Guard Unix-only modules (`resource`) and avoid filesystem/logging side effects at module import time so `unittest` suites run cleanly on both Windows and Linux.
8. **User- and Path-Agnostic Working Directory Resolution:**
   * Resolve `WORKING_DIR` via `resolve_working_dir()` in order `RATA_DIR` environment variable -> directory containing `play_audio.py` (when `config.toml` exists alongside it) -> `~/Radio`, avoiding hardcoded usernames such as `pi`.

---

## 4. Git & Version Control Directives

* **Conventional Commits:** Use Conventional Commits (`feat:`, `fix:`, `refactor:`, `docs:`, `chore:`, `test:`).
* **The Why, Not the What:** Write commit messages that explain *why* the change was needed, what failure mode or operational need it addresses, and its impact on system reliability—not just a file-by-file diff summary.
* **No Unsolicited Git Mutations:** Never stage or commit changes automatically without explicit user instruction.
* **User-Controlled Remote Pushes:** Never run `git push` automatically unless explicitly instructed by the user.

---

## 5. Repository File Map

| File | Purpose |
| :--- | :--- |
| `play_audio.py` | Main daemon: VLC player wrapper, ALSA device detection, schedule/announcement loop, config reload, daily logging. |
| `install_service.sh` | Idempotent `systemd` installer that detects target non-root user and script directory, checks/installs `apt` dependencies, and configures `radio.service`. |
| `config.toml` | Default TOML v1.0.0 configuration template for audio output, music folder, schedule, and announcements. |
| `readme.md` | Installation, audio device detection, configuration, `systemd` service setup, and testing documentation. |
| `tests/test_play_audio.py` | Unit and integration tests (with mocked VLC) covering scheduling, error handling, reloads, and rollover. |
| `AGENTS.md` | Repository directives, architectural invariants, and verification checklist for AI agents and developers. |
| `.gitattributes` | Line-ending enforcement (`*.sh` kept as LF for Linux compatibility). |
| `LICENSE` | EUPL 1.2 license text. |

---

## 6. Mandatory Pre-Verification Checklist

Before concluding any task or creating commits, verify all of the following:

1. **Run the Full Test Suite:**
   ```sh
   python3 -m unittest discover -s tests -v
   ```
   *(All tests must pass with zero failures or errors.)*
2. **Verify Clean Module Import:**
   Confirm importing `play_audio` performs no filesystem side effects (`~/Radio/logs` is not created on import).
3. **Review Diff:**
   ```sh
   git status
   git diff
   ```
   Confirm changes are minimal, surgical, and free of stray or temporary files.
