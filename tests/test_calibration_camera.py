import importlib.util
import os
import unittest
from pathlib import Path
from unittest.mock import patch


PATH = (
    Path(__file__).resolve().parents[1]
    / "printer_data" / "config" / "modules" / "helper_scripts" / "calibration_camera.py"
)
spec = importlib.util.spec_from_file_location("calibration_camera", PATH)
camera = importlib.util.module_from_spec(spec)
spec.loader.exec_module(camera)


class CommandError(Exception):
    pass


class FakeReactor:
    def __init__(self):
        self.time = 0

    def monotonic(self):
        return self.time

    def pause(self, until):
        self.time = until


class FakeGCode:
    def __init__(self):
        self.commands = {}
        self.scripts = []

    def register_command(self, name, handler):
        if handler is None:
            return self.commands.pop(name, None)
        self.commands[name] = handler

    def run_script_from_command(self, script):
        self.scripts.append(script)

    def respond_info(self, message):
        pass


class FakePrinter:
    command_error = CommandError

    def __init__(self):
        self.reactor = FakeReactor()
        self.gcode = FakeGCode()
        self.state = "standby"

    def get_reactor(self):
        return self.reactor

    def register_event_handler(self, event, handler):
        pass

    def lookup_object(self, name):
        if name == "gcode":
            return self.gcode
        if name == "print_stats":
            return self
        raise KeyError(name)

    def get_status(self, eventtime):
        return {"state": self.state}


class FakeConfig:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer


class FakeCommand:
    def __init__(self, **params):
        self.params = params

    def get(self, name, default=None):
        return self.params.get(name, default)


class CalibrationCameraTests(unittest.TestCase):
    def setUp(self):
        self.printer = FakePrinter()
        self.guard = camera.CalibrationCamera(FakeConfig(self.printer))
        self.actions = []
        self.reader = None
        self.fail_action = None
        self.active = True
        self.guard.control = self.control

    def tearDown(self):
        self.guard.close_watchdog()
        if self.reader is not None:
            os.close(self.reader)

    def control(self, action):
        self.actions.append(action)
        if action == self.fail_action:
            raise CommandError("camera control failed")
        if action == "status":
            return "active" if self.active else "inactive"
        return ""

    def launch_watchdog(self, args, **kwargs):
        self.reader = os.dup(int(args[-2]))
        os.write(int(args[-1]), b"1")

        class Child:
            def poll(self):
                return None

        return Child()

    @patch.object(camera.subprocess, "Popen")
    def test_nested_calibration_restores_camera_only_after_last_operation(self, popen):
        popen.side_effect = self.launch_watchdog
        self.assertTrue(self.guard.begin(startup=True))
        self.assertTrue(self.guard.begin())
        self.guard.end()
        self.assertEqual(self.actions, ["status", "stop"])
        self.guard.end()
        self.assertEqual(self.actions, ["status", "stop", "start"])
        self.assertEqual(os.read(self.reader, 1), b"1")

    def test_active_print_or_paused_print_does_not_disable_camera(self):
        for state in ("printing", "paused"):
            with self.subTest(state=state):
                self.printer.state = state
                self.assertFalse(self.guard.begin())
        self.assertEqual(self.actions, [])

    def test_camera_already_off_is_left_off(self):
        self.active = False
        self.assertFalse(self.guard.begin())
        self.guard.end()
        self.assertEqual(self.actions, ["status"])

    def test_camera_in_transition_does_not_start_calibration(self):
        self.guard.control = lambda action: "deactivating"
        with self.assertRaisesRegex(CommandError, "deactivating"):
            self.guard.begin(startup=True)

    @patch.object(camera.subprocess, "Popen")
    def test_restart_failure_propagates_and_signals_watchdog(self, popen):
        popen.side_effect = self.launch_watchdog
        self.guard.begin(startup=True)
        self.fail_action = "start"
        with self.assertRaises(CommandError):
            self.guard.end()
        self.assertEqual(os.read(self.reader, 1), b"")
        self.assertIsNone(self.guard.watchdog_fd)

    @patch.object(camera.subprocess, "Popen")
    def test_stop_failure_signals_watchdog_and_stops_calibration(self, popen):
        popen.side_effect = self.launch_watchdog
        self.fail_action = "stop"
        with self.assertRaises(CommandError):
            self.guard.begin(startup=True)
        self.assertEqual(os.read(self.reader, 1), b"")
        self.assertIsNone(self.guard.watchdog_fd)

    @patch.object(camera.subprocess, "Popen")
    def test_command_error_during_print_start_restores_camera(self, popen):
        popen.side_effect = self.launch_watchdog
        self.guard.begin(startup=True)
        self.guard.on_error()
        self.assertEqual(self.actions, ["status", "stop", "start"])
        self.assertEqual(os.read(self.reader, 1), b"1")
        self.assertEqual(self.guard.depth, 0)

    @patch.object(camera.subprocess, "Popen")
    def test_shutdown_leaves_recovery_to_watchdog(self, popen):
        popen.side_effect = self.launch_watchdog
        self.guard.begin(startup=True)
        self.guard.on_shutdown()
        self.assertEqual(os.read(self.reader, 1), b"")
        self.assertEqual(self.guard.depth, 0)

    @patch.object(camera.subprocess, "Popen")
    def test_calibration_failure_restores_camera(self, popen):
        popen.side_effect = self.launch_watchdog

        def fail(gcmd):
            raise CommandError("calibration failed")

        self.printer.gcode.commands["BED_MESH_CALIBRATE"] = fail
        self.guard.wrap_commands()
        with self.assertRaisesRegex(CommandError, "calibration failed"):
            self.printer.gcode.commands["BED_MESH_CALIBRATE"](None)
        self.assertEqual(self.actions, ["status", "stop", "start"])

    @patch.object(camera.subprocess, "Popen")
    def test_homing_only_pauses_camera_for_z(self, popen):
        popen.side_effect = self.launch_watchdog
        self.printer.gcode.commands["G28.1"] = lambda gcmd: None
        self.guard.wrap_commands()
        self.printer.gcode.commands["G28.1"](FakeCommand(X="0"))
        self.assertEqual(self.actions, [])
        self.printer.gcode.commands["G28.1"](FakeCommand(Z="0"))
        self.assertEqual(self.actions, ["status", "stop", "start"])

    @patch.object(camera.subprocess, "Popen")
    def test_manual_beacon_finalization_pauses_camera(self, popen):
        popen.side_effect = self.launch_watchdog
        events = []

        def calibrate(gcmd):
            self.printer.gcode.register_command("ACCEPT", lambda gcmd: events.append("accept"))

        self.printer.gcode.commands["BEACON_CALIBRATE"] = calibrate
        self.guard.wrap_commands()
        self.printer.gcode.commands["BEACON_CALIBRATE"](FakeCommand())
        self.actions.clear()
        os.close(self.reader)
        self.reader = None
        self.printer.gcode.commands["ACCEPT"](FakeCommand())
        self.assertEqual(events, ["accept"])
        self.assertEqual(self.actions, ["status", "stop", "start"])


class CameraServiceTests(unittest.TestCase):
    @patch.object(camera.time, "sleep")
    @patch.object(camera, "request")
    def test_stop_waits_until_crowsnest_is_inactive(self, request, sleep):
        states = iter(("deactivating", "inactive"))

        def fake_request(path, data=None):
            if data is not None:
                return {}
            return {"system_info": {"service_state": {
                "crowsnest": {"active_state": next(states)},
            }}}

        request.side_effect = fake_request
        camera.change_camera("stop")
        sleep.assert_called_once_with(0.5)

    @patch.object(camera, "request")
    def test_failed_service_is_reported(self, request):
        request.side_effect = (
            {},
            {"system_info": {"service_state": {
                "crowsnest": {"active_state": "failed"},
            }}},
        )
        with self.assertRaisesRegex(RuntimeError, "failed state"):
            camera.change_camera("start")


if __name__ == "__main__":
    unittest.main()
