import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import team_on
from team_on import KeepActiveController


class KeepActiveControllerTests(unittest.TestCase):
    def test_enable_sends_an_immediate_activity_pulse(self):
        pulse_sent = threading.Event()
        controller = KeepActiveController(pulse_sent.set, interval_seconds=60)
        self.addCleanup(controller.stop)

        controller.enable()

        self.assertTrue(pulse_sent.wait(0.5))

    def test_enabled_controller_repeats_activity_pulses(self):
        second_pulse_sent = threading.Event()
        pulse_count = 0

        def pulse():
            nonlocal pulse_count
            pulse_count += 1
            if pulse_count >= 2:
                second_pulse_sent.set()

        controller = KeepActiveController(pulse, interval_seconds=0.02)
        self.addCleanup(controller.stop)

        controller.enable()

        self.assertTrue(second_pulse_sent.wait(0.5))

    def test_disable_stops_future_activity_pulses(self):
        second_pulse_sent = threading.Event()
        pulse_count = 0

        def pulse():
            nonlocal pulse_count
            pulse_count += 1
            if pulse_count >= 2:
                second_pulse_sent.set()

        controller = KeepActiveController(pulse, interval_seconds=0.02)
        self.addCleanup(controller.stop)
        controller.enable()
        self.assertTrue(second_pulse_sent.wait(0.5))

        controller.disable()
        count_after_disable = pulse_count
        threading.Event().wait(0.08)

        self.assertEqual(count_after_disable, pulse_count)

    def test_toggle_switches_between_enabled_and_disabled(self):
        controller = KeepActiveController(lambda: None, interval_seconds=60)
        self.addCleanup(controller.stop)

        self.assertFalse(controller.enabled)
        controller.toggle()
        self.assertTrue(controller.enabled)
        controller.toggle()
        self.assertFalse(controller.enabled)

    def test_pulse_failure_keeps_controller_enabled_and_retries_later(self):
        second_attempt = threading.Event()
        attempt_times = []

        def flaky_pulse():
            attempt_times.append(time.monotonic())
            if len(attempt_times) == 1:
                raise OSError("SendInput failed")
            second_attempt.set()

        controller = KeepActiveController(flaky_pulse, interval_seconds=0.02)
        self.addCleanup(controller.stop)

        controller.enable()

        self.assertTrue(second_attempt.wait(0.5))
        self.assertTrue(controller.enabled)
        self.assertGreaterEqual(attempt_times[1] - attempt_times[0], 0.015)

    def test_pulse_error_and_recovery_are_reported_to_the_ui(self):
        second_attempt = threading.Event()
        results = []
        attempts = 0

        def flaky_pulse():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise OSError("SendInput failed")
            second_attempt.set()

        controller = KeepActiveController(
            flaky_pulse,
            interval_seconds=0.02,
            on_pulse_error=lambda error: results.append(("error", str(error))),
            on_pulse_success=lambda: results.append(("success", None)),
        )
        self.addCleanup(controller.stop)

        controller.enable()

        self.assertTrue(second_attempt.wait(0.5))
        deadline = time.monotonic() + 0.5
        while len(results) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(
            [("error", "SendInput failed"), ("success", None)],
            results[:2],
        )

    def test_state_changes_are_reported_to_the_ui(self):
        states = []
        controller = KeepActiveController(
            lambda: None,
            interval_seconds=60,
            on_state_change=states.append,
        )
        self.addCleanup(controller.stop)

        controller.enable()
        controller.disable()

        self.assertEqual([True, False], states)

    def test_controller_can_be_enabled_again_after_disable(self):
        second_pulse_sent = threading.Event()
        pulse_count = 0

        def pulse():
            nonlocal pulse_count
            pulse_count += 1
            if pulse_count == 2:
                second_pulse_sent.set()

        controller = KeepActiveController(pulse, interval_seconds=60)
        self.addCleanup(controller.stop)
        controller.enable()
        deadline = time.monotonic() + 0.5
        while pulse_count < 1 and time.monotonic() < deadline:
            time.sleep(0.01)

        controller.disable()
        controller.enable()

        self.assertTrue(second_pulse_sent.wait(0.5))

    def test_stopped_controller_cannot_be_enabled_again(self):
        pulse_sent = threading.Event()
        controller = KeepActiveController(pulse_sent.set, interval_seconds=60)

        controller.stop()
        controller.enable()

        self.assertFalse(pulse_sent.wait(0.05))


class PersistentMousePulseTests(unittest.TestCase):
    def test_pulse_leaves_cursor_at_the_new_position(self):
        cursor_x = 100
        targets = []

        def get_position():
            return cursor_x, 50

        def send_move(x, y):
            nonlocal cursor_x
            targets.append((x, y))
            cursor_x = x

        pulse = team_on.PersistentMousePulse(
            get_position=get_position,
            get_horizontal_bounds=lambda: (0, 1920),
            send_move=send_move,
        )

        before, after = pulse()

        self.assertEqual([(101, 50)], targets)
        self.assertEqual((100, 50), before)
        self.assertEqual((101, 50), after)
        self.assertEqual(101, cursor_x)

    def test_consecutive_pulses_alternate_direction(self):
        cursor_x = 100
        targets = []

        def get_position():
            return cursor_x, 50

        def send_move(x, y):
            nonlocal cursor_x
            targets.append((x, y))
            cursor_x = x

        pulse = team_on.PersistentMousePulse(
            get_position=get_position,
            get_horizontal_bounds=lambda: (0, 1920),
            send_move=send_move,
        )

        pulse()
        pulse()

        self.assertEqual([(101, 50), (100, 50)], targets)
        self.assertEqual(100, cursor_x)

    def test_pulse_moves_inward_at_right_screen_edge(self):
        cursor_x = 1919
        targets = []

        def send_move(x, y):
            nonlocal cursor_x
            targets.append((x, y))
            cursor_x = x

        pulse = team_on.PersistentMousePulse(
            get_position=lambda: (cursor_x, 50),
            get_horizontal_bounds=lambda: (0, 1920),
            send_move=send_move,
        )

        pulse()

        self.assertEqual([(1918, 50)], targets)
        self.assertEqual(1918, cursor_x)

    def test_pulse_moves_inward_at_left_screen_edge(self):
        cursor_x = 100
        targets = []

        def get_position():
            return cursor_x, 50

        def send_move(x, y):
            nonlocal cursor_x
            targets.append((x, y))
            cursor_x = x

        pulse = team_on.PersistentMousePulse(
            get_position=get_position,
            get_horizontal_bounds=lambda: (0, 1920),
            send_move=send_move,
        )
        pulse()
        cursor_x = 0
        targets.clear()

        pulse()

        self.assertEqual([(1, 50)], targets)
        self.assertEqual(1, cursor_x)

    def test_pulse_targets_negative_virtual_desktop_coordinates(self):
        cursor_x = -1000
        targets = []

        def send_move(x, y):
            nonlocal cursor_x
            targets.append((x, y))
            cursor_x = x

        pulse = team_on.PersistentMousePulse(
            get_position=lambda: (cursor_x, 50),
            get_horizontal_bounds=lambda: (-1920, 1920),
            send_move=send_move,
        )

        pulse()

        self.assertEqual([(-999, 50)], targets)


    def test_pulse_raises_when_the_cursor_does_not_move(self):
        # Production failure: SendInput reports success but the pointer
        # transform swallows the move, so the cursor never leaves its spot.
        pulse = team_on.PersistentMousePulse(
            get_position=lambda: (100, 50),
            get_horizontal_bounds=lambda: (0, 1920),
            send_move=lambda x, y: None,
        )

        with self.assertRaises(OSError) as raised:
            pulse()

        self.assertIn("(100, 50)", str(raised.exception))


class NormalizedMouseTargetTests(unittest.TestCase):
    def test_virtual_desktop_pixel_maps_to_the_normalized_range(self):
        rect = (0, 0, 1920, 1080)

        self.assertEqual(
            (0, 0), team_on._normalize_to_virtual_desktop(0, 0, rect)
        )
        self.assertEqual(
            (65535, 65535),
            team_on._normalize_to_virtual_desktop(1919, 1079, rect),
        )

    def test_negative_virtual_desktop_origin_is_subtracted(self):
        rect = (-1920, 0, 3840, 1080)

        self.assertEqual(
            (0, 0), team_on._normalize_to_virtual_desktop(-1920, 0, rect)
        )


class DiagnosticLoggingTests(unittest.TestCase):
    def test_logger_writes_diagnostic_messages_to_the_requested_file(self):
        with tempfile.TemporaryDirectory() as directory:
            log_path = Path(directory) / "teamon.log"
            logger = team_on.create_diagnostic_logger(log_path)

            logger.info("pulse before=(100, 50) after=(101, 50)")
            for handler in logger.handlers:
                handler.flush()

            self.assertIn("pulse before=", log_path.read_text(encoding="utf-8"))
            for handler in list(logger.handlers):
                handler.close()
                logger.removeHandler(handler)


class TrayStatusTests(unittest.TestCase):
    def test_pulse_error_turns_icon_orange_and_success_restores_green(self):
        icon = SimpleNamespace(icon=None, title="")
        logger = SimpleNamespace(
            error=lambda *args: None,
            info=lambda *args: None,
        )
        app = team_on.TeamOnApp.__new__(team_on.TeamOnApp)
        app._icon = icon
        app._logger = logger
        app._controller = SimpleNamespace(enabled=True)
        app._active_icon = "green"
        app._error_icon = "orange"
        app._pulse_has_error = False

        app._on_pulse_error(OSError("SendInput failed"))

        self.assertEqual("orange", icon.icon)
        self.assertIn("pulse error", icon.title)

        app._on_pulse_success()

        self.assertEqual("green", icon.icon)
        self.assertEqual("TeamOn - Enabled", icon.title)

    def test_pulse_error_logs_which_window_held_focus(self):
        # A pulse blocked by UIPI is indistinguishable from any other silent
        # failure unless the log names the elevated foreground window.
        errors = []
        app = team_on.TeamOnApp.__new__(team_on.TeamOnApp)
        app._icon = SimpleNamespace(icon=None, title="")
        app._logger = SimpleNamespace(
            error=lambda *args: errors.append(args),
            info=lambda *args: None,
        )
        app._controller = SimpleNamespace(enabled=True)
        app._active_icon = "green"
        app._error_icon = "orange"
        app._pulse_has_error = False

        with mock.patch.object(
            team_on,
            "_get_foreground_window_description",
            return_value="WindowsTerminal.exe pid=35640 elevated=True",
        ):
            app._on_pulse_error(OSError("cursor did not move"))

        self.assertIn("WindowsTerminal.exe pid=35640 elevated=True", errors[0])

    def test_pulse_error_reporting_survives_a_failing_foreground_lookup(self):
        # The diagnostic must never be able to swallow the error report that
        # turns the icon orange -- that report is the only user-visible signal.
        errors = []
        icon = SimpleNamespace(icon=None, title="")
        app = team_on.TeamOnApp.__new__(team_on.TeamOnApp)
        app._icon = icon
        app._logger = SimpleNamespace(
            error=lambda *args: errors.append(args),
            info=lambda *args: None,
        )
        app._controller = SimpleNamespace(enabled=True)
        app._active_icon = "green"
        app._error_icon = "orange"
        app._pulse_has_error = False

        with mock.patch.object(
            team_on,
            "_get_foreground_window_description",
            side_effect=OSError("access denied"),
        ):
            app._on_pulse_error(OSError("cursor did not move"))

        self.assertEqual(1, len(errors))
        self.assertEqual("orange", icon.icon)


class BuildSpecTests(unittest.TestCase):
    def test_exe_requests_elevation_so_uipi_cannot_swallow_pulses(self):
        # Without a requireAdministrator manifest the packaged app runs at
        # medium integrity, and every pulse sent while an elevated window has
        # focus is discarded with no error -- the whole bug this guards.
        spec = Path(__file__).with_name("TeamOn.spec").read_text(encoding="utf-8")

        self.assertIn("uac_admin=True", spec)


if __name__ == "__main__":
    unittest.main()
