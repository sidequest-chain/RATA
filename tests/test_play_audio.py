import logging
import os
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import datetime, time as dt_time
from unittest import mock

# Provide a lightweight vlc stub before importing play_audio when python-vlc is absent
if "vlc" not in sys.modules:
    _vlc_stub = types.ModuleType("vlc")

    class _StubState:
        NothingSpecial = 0
        Opening = 1
        Buffering = 2
        Playing = 3
        Paused = 4
        Stopped = 5
        Ended = 6
        Error = 7

    _vlc_stub.State = _StubState
    _vlc_stub.Instance = mock.MagicMock()
    sys.modules["vlc"] = _vlc_stub

import play_audio  # noqa: E402


class FakeMedia:
    def __init__(self, path):
        self.path = path
        self.released = False

    def release(self):
        self.released = True


class FakePlayer:
    def __init__(self, states=None, play_return=0):
        self._states = list(states) if states is not None else [play_audio.vlc.State.NothingSpecial]
        self._play_return = play_return
        self.media = None
        self.volume = 100
        self.volume_history = []
        self.play_calls = []
        self.stopped = False
        self.released = False

    def set_media(self, media):
        self.media = media

    def audio_set_volume(self, volume):
        self.volume = volume
        self.volume_history.append(volume)

    def play(self):
        self.play_calls.append(self.media.path if self.media else None)
        if self._play_return == 0 and self._states == [play_audio.vlc.State.NothingSpecial]:
            self._states = [play_audio.vlc.State.Playing]
        return self._play_return

    def stop(self):
        self.stopped = True

    def release(self):
        self.released = True

    def get_state(self):
        if len(self._states) > 1:
            return self._states.pop(0)
        return self._states[0]


class FakeVLCInstance:
    def __init__(self, bg_player=None, temp_players=None):
        self.bg_player = bg_player or FakePlayer()
        self.temp_players = list(temp_players or [])
        self.created_players = []
        self.created_media = []
        self.released = False

    def media_player_new(self):
        if not self.created_players:
            player = self.bg_player
        elif self.temp_players:
            player = self.temp_players.pop(0)
        else:
            player = FakePlayer()
        self.created_players.append(player)
        return player

    def media_new(self, path):
        media = FakeMedia(path)
        self.created_media.append(media)
        return media

    def release(self):
        self.released = True


class TestConfigAndScheduling(unittest.TestCase):
    def setUp(self):
        self.repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.repo_config = os.path.join(self.repo_root, "config.toml")

    def test_load_repo_config_template(self):
        cfg = play_audio.load_config(self.repo_config)
        self.assertIsNotNone(cfg)
        self.assertEqual(play_audio.parse_time_native(cfg["default_open_time"]), dt_time(9, 0))
        self.assertEqual(play_audio.parse_time_native(cfg["default_close_time"]), dt_time(21, 0))
        self.assertEqual(cfg["weekly_schedule"]["monday"], {})
        self.assertEqual(cfg["config_check_interval"], 120)

    def test_backward_compatibility_legacy_config(self):
        legacy_toml = """
audio_output_device = "hw:1,0"
default_open_time = "09:00"
default_close_time = "21:00"
time_before_opening = 15
time_after_closing = 15
config_check_interval = 120

[weekly_schedule.monday]
open_time = "11:00"
close_time = "18:30"

[default_announcements]
"12:30" = "noon.mp3"

[announcements.monday]
"9:05" = "monday_open.wav"
"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "config.toml")
            with open(cfg_path, "w", encoding="utf-8") as f:
                f.write(legacy_toml)
            cfg = play_audio.load_config(cfg_path)
            self.assertIsNotNone(cfg)

            monday_dt = datetime(2026, 12, 14, 10, 0)  # Monday
            tuesday_dt = datetime(2026, 12, 15, 10, 0)  # Tuesday

            mon_start, mon_end, mon_ann = play_audio.compute_daily_schedule(cfg, now=monday_dt)
            tue_start, tue_end, tue_ann = play_audio.compute_daily_schedule(cfg, now=tuesday_dt)

            self.assertEqual(mon_start, dt_time(10, 45))
            self.assertEqual(mon_end, dt_time(18, 45))
            self.assertEqual(mon_ann, {"09:05": "monday_open.wav"})

            self.assertEqual(tue_start, dt_time(8, 45))
            self.assertEqual(tue_end, dt_time(21, 15))
            self.assertEqual(tue_ann, {"12:30": "noon.mp3"})

    def test_invalid_or_missing_config_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(play_audio.load_config(os.path.join(tmp, "missing.toml")))

            for bad_interval in (0, -10, True):
                bad_path = os.path.join(tmp, f"bad_{bad_interval}.toml")
                with open(bad_path, "w", encoding="utf-8") as f:
                    f.write(
                        f"default_open_time = 09:00:00\n"
                        f"default_close_time = 21:00:00\n"
                        f"time_before_opening = 15\n"
                        f"time_after_closing = 15\n"
                        f"config_check_interval = {str(bad_interval).lower()}\n"
                    )
                self.assertIsNone(play_audio.load_config(bad_path))

    def test_parse_time_native_and_normalize_key(self):
        self.assertEqual(play_audio.parse_time_native(dt_time(9, 15, 30)), dt_time(9, 15, 30))
        self.assertEqual(play_audio.parse_time_native(datetime(2026, 1, 1, 8, 5, 0)), dt_time(8, 5, 0))
        self.assertEqual(play_audio.parse_time_native("09:00"), dt_time(9, 0))
        self.assertEqual(play_audio.parse_time_native("09:00:30"), dt_time(9, 0, 30))
        with self.assertRaises(ValueError):
            play_audio.parse_time_native("invalid")

        self.assertEqual(play_audio.normalize_time_key("9:00"), "09:00")
        self.assertEqual(play_audio.normalize_time_key("09:00:00"), "09:00")
        self.assertEqual(play_audio.normalize_time_key(dt_time(9, 5)), "09:05")

    def test_is_time_between(self):
        self.assertTrue(play_audio.is_time_between(dt_time(8, 45), dt_time(21, 15), dt_time(8, 45)))
        self.assertTrue(play_audio.is_time_between(dt_time(8, 45), dt_time(21, 15), dt_time(12, 0)))
        self.assertTrue(play_audio.is_time_between(dt_time(8, 45), dt_time(21, 15), dt_time(21, 15)))
        self.assertFalse(play_audio.is_time_between(dt_time(8, 45), dt_time(21, 15), dt_time(22, 0)))

        # Midnight wrap
        self.assertTrue(play_audio.is_time_between(dt_time(22, 0), dt_time(2, 0), dt_time(23, 30)))
        self.assertTrue(play_audio.is_time_between(dt_time(22, 0), dt_time(2, 0), dt_time(0, 30)))
        self.assertFalse(play_audio.is_time_between(dt_time(22, 0), dt_time(2, 0), dt_time(12, 0)))

        # Equal begin and end
        self.assertTrue(play_audio.is_time_between(dt_time(10, 0), dt_time(10, 0), dt_time(10, 0)))
        self.assertFalse(play_audio.is_time_between(dt_time(10, 0), dt_time(10, 0), dt_time(10, 1)))


class TestFilesAndAudioDevice(unittest.TestCase):
    def test_resolve_working_dir_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = os.path.join(tmp, "custom_rata")
            env_dir = os.path.join(tmp, "env_rata")
            no_cfg_dir = os.path.join(tmp, "no_cfg")
            os.makedirs(app_dir)
            os.makedirs(env_dir)
            os.makedirs(no_cfg_dir)

            script_in_app = os.path.join(app_dir, "play_audio.py")
            with open(os.path.join(app_dir, "config.toml"), "w", encoding="utf-8") as f:
                f.write("config_check_interval = 120\n")

            # 1. RATA_DIR environment override (supports ~ expansion)
            with mock.patch.dict(os.environ, {"USERPROFILE": tmp, "HOME": tmp}, clear=False):
                self.assertEqual(
                    play_audio.resolve_working_dir(script_path=script_in_app, env={"RATA_DIR": "~/env_rata"}),
                    os.path.abspath(env_dir),
                )

            # 2. Adjacent config.toml alongside play_audio.py
            self.assertEqual(
                play_audio.resolve_working_dir(script_path=script_in_app, env={}),
                os.path.abspath(app_dir),
            )

            # 3. Fallback to ~/Radio when neither RATA_DIR nor adjacent config.toml exists
            with mock.patch.dict(os.environ, {"USERPROFILE": tmp, "HOME": tmp}, clear=False):
                self.assertEqual(
                    play_audio.resolve_working_dir(
                        script_path=os.path.join(no_cfg_dir, "play_audio.py"),
                        env={},
                    ),
                    os.path.join(tmp, "Radio"),
                )

    def test_resolve_music_folder_relative_absolute_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            bg_default = os.path.join(tmp, "bgmusic")
            custom_rel = os.path.join(tmp, "store_music")
            custom_abs = os.path.join(tmp, "abs_music")
            os.makedirs(bg_default)
            os.makedirs(custom_rel)
            os.makedirs(custom_abs)

            # Relative path resolves against working_dir even if cwd is elsewhere
            self.assertEqual(
                play_audio.resolve_music_folder({"background_music_folder": "store_music"}, working_dir=tmp),
                custom_rel,
            )
            self.assertEqual(
                play_audio.resolve_music_folder({"background_music_folder": custom_abs}, working_dir=tmp),
                custom_abs,
            )
            # Missing custom folder falls back to default bgmusic
            self.assertEqual(
                play_audio.resolve_music_folder({"background_music_folder": "does_not_exist"}, working_dir=tmp),
                bg_default,
            )

        with tempfile.TemporaryDirectory() as empty_tmp:
            self.assertIsNone(play_audio.resolve_music_folder({}, working_dir=empty_tmp))

    def test_load_audio_files_sorted_and_filtered(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("z_track.mp3", "A_track.WAV", "notes.txt", "b_track.mp3"):
                with open(os.path.join(tmp, name), "wb") as f:
                    f.write(b"data")

            files = play_audio.load_audio_files(tmp)
            self.assertEqual(
                [os.path.basename(p) for p in files],
                ["A_track.WAV", "b_track.mp3", "z_track.mp3"],
            )

    def test_detect_raspberry_pi_audio_device_prefers_headphones(self):
        aplay_out = (
            "**** List of PLAYBACK Hardware Devices ****\n"
            "card 0: vc4hdmi0 [vc4-hdmi-0], device 0: MAI PCM i2s-hifi-0 [MAI PCM i2s-hifi-0]\n"
            "card 1: vc4hdmi1 [vc4-hdmi-1], device 0: MAI PCM i2s-hifi-0 [MAI PCM i2s-hifi-0]\n"
            "card 2: Headphones [bcm2835 Headphones], device 0: bcm2835 Headphones [bcm2835 Headphones]\n"
        )
        fake_res = subprocess.CompletedProcess(["aplay", "-l"], 0, stdout=aplay_out, stderr="")
        with mock.patch.object(play_audio.subprocess, "run", return_value=fake_res):
            self.assertEqual(play_audio.detect_raspberry_pi_audio_device(), "hw:2,0")


class TestRadioPlayer(unittest.TestCase):
    def _make_player(self, fake_instance):
        with mock.patch.object(play_audio.vlc, "Instance", return_value=fake_instance):
            return play_audio.RadioPlayer("hw:1,0")

    def test_play_announcement_normal_flow_and_cleanup(self):
        temp = FakePlayer(states=[play_audio.vlc.State.Playing, play_audio.vlc.State.Ended])
        inst = FakeVLCInstance(temp_players=[temp])
        rp = self._make_player(inst)

        with tempfile.TemporaryDirectory() as tmp:
            ann = os.path.join(tmp, "ann.mp3")
            with open(ann, "wb") as f:
                f.write(b"audio")
            with mock.patch.object(play_audio.time, "sleep"):
                ok = rp.play_announcement(ann)

        self.assertTrue(ok)
        self.assertTrue(temp.stopped)
        self.assertTrue(temp.released)
        self.assertTrue(inst.created_media[0].released)

    def test_play_announcement_error_returns_false_immediately(self):
        temp = FakePlayer(states=[play_audio.vlc.State.Error])
        inst = FakeVLCInstance(temp_players=[temp])
        rp = self._make_player(inst)

        with tempfile.TemporaryDirectory() as tmp:
            ann = os.path.join(tmp, "ann.mp3")
            with open(ann, "wb") as f:
                f.write(b"audio")
            with mock.patch.object(play_audio.time, "sleep") as sleep_mock:
                ok = rp.play_announcement(ann)

        self.assertFalse(ok)
        sleep_mock.assert_not_called()
        self.assertTrue(temp.stopped)
        self.assertTrue(temp.released)
        self.assertTrue(inst.created_media[0].released)

    def test_play_announcement_play_failure_and_timeout(self):
        temp_fail = FakePlayer(play_return=-1)
        temp_hang = FakePlayer(states=[play_audio.vlc.State.Playing])
        inst = FakeVLCInstance(temp_players=[temp_fail, temp_hang])
        rp = self._make_player(inst)

        with tempfile.TemporaryDirectory() as tmp:
            ann = os.path.join(tmp, "ann.mp3")
            with open(ann, "wb") as f:
                f.write(b"audio")

            self.assertFalse(rp.play_announcement(ann))
            self.assertTrue(temp_fail.released)

            mono_values = iter([0.0, 0.0, 11.0])
            with (
                mock.patch.object(play_audio.time, "monotonic", side_effect=lambda: next(mono_values)),
                mock.patch.object(play_audio.time, "sleep"),
            ):
                self.assertFalse(rp.play_announcement(ann, timeout=10.0))
            self.assertTrue(temp_hang.released)

    def test_init_vlc_passes_headless_and_alsa_args(self):
        inst = FakeVLCInstance()
        with mock.patch.object(play_audio.vlc, "Instance", return_value=inst) as instance_mock:
            play_audio.RadioPlayer("hw:2,0")
        instance_mock.assert_called_once_with("--aout=alsa", "--no-video", "--alsa-audio-device=hw:2,0")

        inst2 = FakeVLCInstance()
        with mock.patch.object(play_audio.vlc, "Instance", return_value=inst2) as instance_mock2:
            play_audio.RadioPlayer(None)
        instance_mock2.assert_called_once_with("--aout=alsa", "--no-video")

    def test_release_stops_and_releases_player_and_instance(self):
        bg = FakePlayer()
        inst = FakeVLCInstance(bg_player=bg)
        rp = self._make_player(inst)

        rp.release()
        self.assertTrue(bg.stopped)
        self.assertTrue(bg.released)
        self.assertTrue(inst.released)
        self.assertIsNone(rp.player)
        self.assertIsNone(rp.instance)


class TestMainLoopIntegration(unittest.TestCase):
    def _close_file_handlers(self):
        for handler in play_audio.logger.handlers[:]:
            if isinstance(handler, logging.FileHandler):
                handler.close()
                play_audio.logger.removeHandler(handler)

    def tearDown(self):
        self._close_file_handlers()

    def _write_config(self, cfg_path, content):
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write(content)

    def test_missing_config_returns_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                with (
                    mock.patch.object(play_audio, "WORKING_DIR", tmp),
                    mock.patch.object(play_audio, "CONFIG_PATH", os.path.join(tmp, "missing.toml")),
                    mock.patch.object(play_audio, "LOG_DIR", os.path.join(tmp, "logs")),
                ):
                    self.assertFalse(play_audio.main())
            finally:
                self._close_file_handlers()

    def test_config_reload_uses_monotonic_120m_and_releases_vlc(self):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                cfg_path = os.path.join(tmp, "config.toml")
                log_dir = os.path.join(tmp, "logs")
                bg_dir = os.path.join(tmp, "bgmusic")
                os.makedirs(bg_dir)
                with open(os.path.join(bg_dir, "song.mp3"), "wb") as f:
                    f.write(b"mp3")

                base_cfg = (
                    'audio_output_device = "hw:1,0"\n'
                    'background_music_folder = "bgmusic"\n'
                    "config_check_interval = 120\n"
                    "default_open_time = 09:00:00\n"
                    "default_close_time = 21:00:00\n"
                    "time_before_opening = 15\n"
                    "time_after_closing = 15\n"
                    "[weekly_schedule]\n"
                    "[announcements]\n"
                )
                self._write_config(cfg_path, base_cfg)

                bg = FakePlayer()
                inst = FakeVLCInstance(bg_player=bg)
                mono_times = iter([0.0, 3600.0, 7200.0])

                def fake_monotonic():
                    val = next(mono_times)
                    if val == 7200.0:
                        self._write_config(cfg_path, base_cfg.replace("21:00:00", "22:00:00"))
                    return val

                class FixedDateTime(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return datetime(2026, 12, 15, 10, 0, 0)

                with (
                    mock.patch.object(play_audio, "WORKING_DIR", tmp),
                    mock.patch.object(play_audio, "CONFIG_PATH", cfg_path),
                    mock.patch.object(play_audio, "LOG_DIR", log_dir),
                    mock.patch.object(play_audio, "datetime", FixedDateTime),
                    mock.patch.object(play_audio.vlc, "Instance", return_value=inst),
                    mock.patch.object(play_audio.time, "monotonic", side_effect=fake_monotonic),
                    mock.patch.object(play_audio.time, "sleep"),
                ):
                    reloaded = play_audio.main()

                self.assertTrue(reloaded)
                self.assertTrue(inst.released)
                self.assertTrue(bg.stopped)
                self.assertTrue(bg.released)
            finally:
                self._close_file_handlers()

    def test_midnight_rollover_updates_schedule_announcements_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                cfg_path = os.path.join(tmp, "config.toml")
                log_dir = os.path.join(tmp, "logs")
                bg_dir = os.path.join(tmp, "bgmusic")
                os.makedirs(bg_dir)
                with open(os.path.join(bg_dir, "song.mp3"), "wb") as f:
                    f.write(b"mp3")
                with open(os.path.join(tmp, "tue.mp3"), "wb") as f:
                    f.write(b"ann")

                cfg_content = (
                    'audio_output_device = "hw:1,0"\n'
                    'background_music_folder = "bgmusic"\n'
                    "config_check_interval = 120\n"
                    "default_open_time = 09:00:00\n"
                    "default_close_time = 21:00:00\n"
                    "time_before_opening = 15\n"
                    "time_after_closing = 15\n"
                    "[weekly_schedule]\n"
                    "monday = { open_time = 09:00:00, close_time = 17:00:00 }\n"
                    "tuesday = { open_time = 10:00:00, close_time = 18:00:00 }\n"
                    "[announcements]\n"
                    'monday = { "10:00" = "mon.mp3" }\n'
                    'tuesday = { "09:50" = "tue.mp3" }\n'
                )
                self._write_config(cfg_path, cfg_content)

                bg = FakePlayer()
                tue_temp = FakePlayer(states=[play_audio.vlc.State.Playing, play_audio.vlc.State.Ended])
                inst = FakeVLCInstance(bg_player=bg, temp_players=[tue_temp])

                now_iter = iter([
                    datetime(2026, 12, 14, 23, 59, 0),  # initial
                    datetime(2026, 12, 14, 23, 59, 1),  # iter 1 (Monday night, outside window)
                    datetime(2026, 12, 15, 9, 50, 0),   # iter 2 (Tuesday morning: rollover + announcement + start window)
                    datetime(2026, 12, 15, 9, 50, 1),   # iter 3 -> triggers reload exit via changed config
                ])

                class SequenceDateTime(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return next(now_iter)

                mono_calls = [0]

                def fake_monotonic():
                    mono_calls[0] += 1
                    if mono_calls[0] >= 5:
                        self._write_config(cfg_path, cfg_content + "\n# changed\n")
                        return 99999.0
                    return 0.0

                with (
                    mock.patch.object(play_audio, "WORKING_DIR", tmp),
                    mock.patch.object(play_audio, "CONFIG_PATH", cfg_path),
                    mock.patch.object(play_audio, "LOG_DIR", log_dir),
                    mock.patch.object(play_audio, "datetime", SequenceDateTime),
                    mock.patch.object(play_audio.vlc, "Instance", return_value=inst),
                    mock.patch.object(play_audio.time, "monotonic", side_effect=fake_monotonic),
                    mock.patch.object(play_audio.time, "sleep"),
                ):
                    reloaded = play_audio.main()

                self.assertTrue(reloaded)
                self.assertTrue(os.path.exists(os.path.join(log_dir, "12142026.log")))
                self.assertTrue(os.path.exists(os.path.join(log_dir, "12152026.log")))
                self.assertEqual(tue_temp.play_calls, [os.path.join(tmp, "tue.mp3")])
                self.assertEqual(bg.play_calls, [os.path.join(bg_dir, "song.mp3")])
            finally:
                self._close_file_handlers()

    def test_track_error_advances_and_announcement_restores_volume(self):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                cfg_path = os.path.join(tmp, "config.toml")
                log_dir = os.path.join(tmp, "logs")
                bg_dir = os.path.join(tmp, "bgmusic")
                os.makedirs(bg_dir)
                with open(os.path.join(bg_dir, "1_bad.mp3"), "wb") as f:
                    f.write(b"bad")
                with open(os.path.join(bg_dir, "2_good.mp3"), "wb") as f:
                    f.write(b"good")
                with open(os.path.join(tmp, "ann.mp3"), "wb") as f:
                    f.write(b"ann")

                cfg_content = (
                    'audio_output_device = "hw:1,0"\n'
                    'background_music_folder = "bgmusic"\n'
                    "config_check_interval = 120\n"
                    "default_open_time = 09:00:00\n"
                    "default_close_time = 21:00:00\n"
                    "time_before_opening = 15\n"
                    "time_after_closing = 15\n"
                    'default_announcements = { "10:00" = "ann.mp3" }\n'
                    "[weekly_schedule]\n"
                    "[announcements]\n"
                )
                self._write_config(cfg_path, cfg_content)

                bg = FakePlayer(states=[play_audio.vlc.State.Error, play_audio.vlc.State.Playing])
                ann_player = FakePlayer(states=[play_audio.vlc.State.Error])
                inst = FakeVLCInstance(bg_player=bg, temp_players=[ann_player])

                class FixedDateTime(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return datetime(2026, 12, 15, 10, 0, 0)

                mono_calls = [0]

                def fake_monotonic():
                    mono_calls[0] += 1
                    if mono_calls[0] >= 4:
                        self._write_config(cfg_path, cfg_content + "\n# trigger exit\n")
                        return 99999.0
                    return 0.0

                with (
                    mock.patch.object(play_audio, "WORKING_DIR", tmp),
                    mock.patch.object(play_audio, "CONFIG_PATH", cfg_path),
                    mock.patch.object(play_audio, "LOG_DIR", log_dir),
                    mock.patch.object(play_audio, "datetime", FixedDateTime),
                    mock.patch.object(play_audio.vlc, "Instance", return_value=inst),
                    mock.patch.object(play_audio.time, "monotonic", side_effect=fake_monotonic),
                    mock.patch.object(play_audio.time, "sleep"),
                ):
                    reloaded = play_audio.main()

                self.assertTrue(reloaded)
                self.assertEqual(bg.play_calls, [os.path.join(bg_dir, "2_good.mp3")])
                self.assertEqual(bg.volume_history[:2], [20, 100])
                self.assertEqual(bg.volume, 100)
            finally:
                self._close_file_handlers()


if __name__ == "__main__":
    unittest.main()
