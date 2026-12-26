import json
import logging
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


URL = os.environ.get("CALIBRATION_CAMERA_MOONRAKER_URL", "http://127.0.0.1:7125")
SNAPSHOT = os.environ.get(
    "CALIBRATION_CAMERA_SNAPSHOT_URL", "http://127.0.0.1:8080/?action=snapshot"
)
SERVICE = os.environ.get("CALIBRATION_CAMERA_SERVICE", "crowsnest")
LOG_PATH = os.environ.get(
    "CALIBRATION_CAMERA_LOG", "~/printer_data/logs/calibration_camera.log"
)
COMMANDS = (
    "G28",
    "G28.1",
    "BEACON_CALIBRATE",
    "BEACON_AUTO_CALIBRATE",
    "CARTOGRAPHER_CALIBRATE",
    "CARTOGRAPHER_ESTIMATE_BACKLASH",
    "CARTOGRAPHER_THRESHOLD_SCAN",
    "SCANNER_CALIBRATE",
    "SCANNER_ESTIMATE_BACKLASH",
    "SCANNER_THRESHOLD_SCAN",
    "BED_MESH_CALIBRATE",
    "SHAPER_CALIBRATE",
    "RESHAPER_CALIBRATE",
    "TEST_RESONANCES",
    "_EXCITATE_AXIS_AT_FREQ",
    "_AXES_MAP_CALIBRATION",
    "_COMPARE_BELTS_RESPONSES",
    "_AXES_SHAPER_CALIBRATION",
    "_CREATE_VIBRATIONS_PROFILE",
    "EXCITATE_AXIS_AT_FREQ",
    "AXES_MAP_CALIBRATION",
    "COMPARE_BELTS_RESPONSES",
    "AXES_SHAPER_CALIBRATION",
    "CREATE_VIBRATIONS_PROFILE",
)


def request(path, data=None):
    payload = None if data is None else json.dumps(data).encode()
    headers = {} if payload is None else {"Content-Type": "application/json"}
    req = urllib.request.Request(URL + path, data=payload, headers=headers)
    with urllib.request.urlopen(req, timeout=5) as response:
        result = json.load(response)
    if "error" in result:
        raise RuntimeError(str(result["error"]))
    return result["result"]


def camera_state():
    info = request("/machine/system_info")
    return info["system_info"]["service_state"][SERVICE]["active_state"]


def change_camera(action):
    request("/machine/services/" + action, {"service": SERVICE})
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = camera_state()
        if state == "failed":
            raise RuntimeError("%s service entered a failed state" % SERVICE)
        if state == ("active" if action == "start" else "inactive"):
            if action == "stop":
                return
            try:
                with urllib.request.urlopen(SNAPSHOT, timeout=2) as response:
                    if response.status == 200 and response.read(1):
                        return
            except (OSError, urllib.error.URLError):
                pass
        time.sleep(0.5)
    raise RuntimeError("%s did not reach the requested state" % SERVICE)


def watchdog(fd, ready_fd):
    log_path = Path(LOG_PATH).expanduser()
    logging.basicConfig(filename=str(log_path), level=logging.INFO)
    os.write(ready_fd, b"1")
    os.close(ready_fd)
    with os.fdopen(fd, "rb") as pipe:
        if pipe.read(1) == b"1":
            return
    while True:
        try:
            change_camera("start")
            logging.info("Restored %s after calibration or Klipper exit", SERVICE)
            return
        except (OSError, KeyError, ValueError, RuntimeError) as error:
            logging.error("Unable to restore %s: %s", SERVICE, error)
            time.sleep(10)


class CalibrationCamera:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.service = config.get("service", "crowsnest")
        self.z_uses_probe = (
            config.has_section("stepper_z")
            and config.getsection("stepper_z").get("endstop_pin", None)
            == "probe:z_virtual_endstop"
        )
        self.environment = os.environ.copy()
        self.environment.update({
            "CALIBRATION_CAMERA_MOONRAKER_URL": config.get(
                "moonraker_url", "http://127.0.0.1:7125"
            ).rstrip("/"),
            "CALIBRATION_CAMERA_SNAPSHOT_URL": config.get(
                "snapshot_url", "http://127.0.0.1:8080/?action=snapshot"
            ),
            "CALIBRATION_CAMERA_SERVICE": self.service,
            "CALIBRATION_CAMERA_LOG": config.get(
                "watchdog_log", "~/printer_data/logs/calibration_camera.log"
            ),
        })
        self.depth = 0
        self.watchdog_fd = None
        self.gcode.register_command("_CALIBRATION_CAMERA_BEGIN", self.cmd_begin)
        self.gcode.register_command("_CALIBRATION_CAMERA_END", self.cmd_end)
        self.printer.register_event_handler("klippy:ready", self.wrap_commands)
        self.printer.register_event_handler("gcode:command_error", self.on_error)
        self.printer.register_event_handler("klippy:shutdown", self.on_shutdown)
        self.printer.register_event_handler("klippy:disconnect", self.on_shutdown)

    def control(self, action):
        try:
            process = subprocess.Popen(
                [sys.executable, os.path.realpath(__file__), "--control", action],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=self.environment,
            )
        except OSError as error:
            raise self.printer.command_error("Unable to start camera control: %s" % error)
        deadline = self.reactor.monotonic() + 45
        while process.poll() is None:
            now = self.reactor.monotonic()
            if now >= deadline:
                process.kill()
                process.wait()
                raise self.printer.command_error("Camera control timed out")
            self.reactor.pause(min(now + 0.1, deadline))
        output = process.communicate()[0].decode("utf-8", "replace").strip()
        if process.returncode:
            raise self.printer.command_error("Camera control failed: " + output)
        return output

    def begin(self, startup=False):
        if self.depth:
            self.depth += 1
            return True
        print_stats = self.printer.lookup_object("print_stats", None)
        if print_stats is None:
            raise self.printer.command_error(
                "Camera guard requires print_stats; configure virtual_sdcard"
            )
        state = print_stats.get_status(self.reactor.monotonic())["state"]
        if not startup and state in ("printing", "paused"):
            return False
        state = self.control("status")
        if state == "inactive":
            return False
        if state != "active":
            raise self.printer.command_error("%s service is %s" % (self.service, state))
        self.gcode.run_script_from_command("M400")
        read_fd, write_fd = os.pipe()
        ready_read, ready_write = os.pipe()
        try:
            child = subprocess.Popen(
                [sys.executable, os.path.realpath(__file__), "--watchdog",
                 str(read_fd), str(ready_write)],
                pass_fds=(read_fd, ready_write),
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=self.environment,
            )
        except OSError as error:
            os.close(write_fd)
            os.close(ready_read)
            raise self.printer.command_error("Unable to start camera watchdog: %s" % error)
        finally:
            os.close(read_fd)
            os.close(ready_write)
        self.watchdog_fd = write_fd
        os.set_blocking(ready_read, False)
        deadline = self.reactor.monotonic() + 5
        ready = b""
        try:
            while not ready and child.poll() is None and self.reactor.monotonic() < deadline:
                try:
                    ready = os.read(ready_read, 1)
                except BlockingIOError:
                    self.reactor.pause(self.reactor.monotonic() + 0.1)
                if not ready:
                    self.reactor.pause(self.reactor.monotonic() + 0.1)
        finally:
            os.close(ready_read)
        if ready != b"1":
            self.close_watchdog()
            raise self.printer.command_error("Camera recovery watchdog failed to start")
        try:
            self.control("stop")
        except self.printer.command_error:
            self.close_watchdog()
            raise
        self.depth = 1
        self.gcode.respond_info("%s paused for calibration" % self.service)
        return True

    def close_watchdog(self):
        if self.watchdog_fd is not None:
            os.close(self.watchdog_fd)
            self.watchdog_fd = None

    def end(self):
        if not self.depth:
            return
        self.depth -= 1
        if self.depth:
            return
        try:
            self.gcode.run_script_from_command("M400")
            self.control("start")
            self.gcode.respond_info("%s restored after calibration" % self.service)
            try:
                os.write(self.watchdog_fd, b"1")
            except OSError as error:
                logging.warning("Camera watchdog exited before acknowledgement: %s", error)
        finally:
            self.close_watchdog()

    def wrap_commands(self):
        for name in COMMANDS:
            if name.startswith("SCANNER_") and self.cartographer_scanner() is None:
                continue
            self.wrap_command(name)

    def cartographer_scanner(self):
        scanner = self.printer.lookup_object("scanner", None)
        if scanner is not None and "cartographer" in (
            getattr(scanner, "sensor", None), getattr(scanner, "sensor_alt", None)
        ):
            return scanner
        return None

    def cartographer_homing(self):
        if not self.z_uses_probe:
            return False
        probe = self.printer.lookup_object("probe", None)
        cartographer = self.printer.lookup_object("cartographer", None)
        if cartographer is not None and getattr(probe, "cartographer", None) is cartographer:
            return True
        scanner = self.cartographer_scanner()
        return (
            scanner is not None
            and getattr(probe, "scanner", None) is scanner
        )

    def wrap_command(self, name):
        previous = self.gcode.register_command(name, None)
        if previous is None:
            return

        def wrapped(gcmd):
            if name in ("G28", "G28.1"):
                beacon = self.printer.lookup_object("beacon", None)
                if beacon is not None and getattr(beacon, "homing_helper", None) is not None:
                    return previous(gcmd)
                if self.cartographer_homing():
                    return previous(gcmd)
                axes = [gcmd.get(axis, None) is not None for axis in "XYZ"]
                if any(axes) and not axes[2]:
                    return previous(gcmd)
            entered = self.begin()
            try:
                previous(gcmd)
                if (name in ("BEACON_CALIBRATE", "CARTOGRAPHER_CALIBRATE",
                             "SCANNER_CALIBRATE")
                        and gcmd.get("SKIP_MANUAL_PROBE", None) is None):
                    self.wrap_command("ACCEPT")
                    self.wrap_command("NEXT")
            finally:
                if entered:
                    self.end()

        self.gcode.register_command(name, wrapped)

    def cmd_begin(self, gcmd):
        self.begin(startup=True)

    def cmd_end(self, gcmd):
        self.end()

    def on_error(self):
        if self.depth:
            self.depth = 1
            try:
                self.end()
            except self.printer.command_error as error:
                logging.error("Failed to restore %s: %s", self.service, error)
                self.gcode.respond_info("%s recovery failed; watchdog will retry" % self.service)

    def on_shutdown(self):
        self.depth = 0
        self.close_watchdog()


def load_config(config):
    return CalibrationCamera(config)


if __name__ == "__main__":
    try:
        if sys.argv[1] == "--watchdog":
            watchdog(int(sys.argv[2]), int(sys.argv[3]))
        elif sys.argv[1] == "--control":
            action = sys.argv[2]
            if action == "status":
                print(camera_state())
            elif action in ("start", "stop"):
                change_camera(action)
            else:
                raise ValueError("Invalid camera action")
        else:
            raise ValueError("Invalid camera mode")
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
