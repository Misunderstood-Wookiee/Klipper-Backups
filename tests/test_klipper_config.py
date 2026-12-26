import ast
import configparser
import glob
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from jinja2 import Environment, StrictUndefined, TemplateError


CONFIG_DIR = Path(__file__).resolve().parents[1] / "printer_data" / "config"
NOZZLE_CONFIG = CONFIG_DIR / "modules" / "helper_scripts" / "clean_nozzle.cfg"
TEMPLATES = Environment(
    variable_start_string="{",
    variable_end_string="}",
    undefined=StrictUndefined,
)


def load_config(path):
    parser = configparser.RawConfigParser(
        strict=False, inline_comment_prefixes=("#", ";")
    )
    parser.read_file(io.StringIO(config_text(path)), source=str(path))
    return parser


def config_text(path):
    return "\n".join(
        line.split("#", 1)[0] for line in path.read_text(encoding="utf-8").splitlines()
    )


def duplicate_options(path):
    lines = config_text(path).splitlines()
    duplicates = []
    while True:
        parser = configparser.RawConfigParser(
            strict=True, inline_comment_prefixes=("#", ";")
        )
        try:
            parser.read_file(io.StringIO("\n".join(lines)), source=str(path))
            return duplicates
        except configparser.DuplicateOptionError as error:
            duplicates.append((error.section, error.option, error.lineno))
            lines[error.lineno - 1] = ""


def validate_config(config):
    for section in config.sections():
        if section.lower().startswith(("gcode_macro ", "delayed_gcode ")):
            if not config.has_option(section, "gcode"):
                raise ValueError(f"[{section}] is missing gcode")
        for option, value in config.items(section, raw=True):
            if option == "gcode" or option.endswith("_gcode"):
                TEMPLATES.from_string(value)
            if section.lower().startswith("gcode_macro ") and option.startswith("variable_"):
                json.dumps(ast.literal_eval(value), separators=(",", ":"))


def check_includes(path, stack=()):
    path = path.resolve()
    if path in stack:
        raise ValueError(f"Recursive include: {path}")
    config = load_config(path)
    for section in config.sections():
        if not section.startswith("include "):
            continue
        pattern = section[len("include ") :].strip()
        matches = sorted(glob.glob(str(path.parent / pattern)))
        if not matches and not glob.has_magic(pattern):
            raise FileNotFoundError(f"{path}: missing include {pattern}")
        for match in matches:
            check_includes(Path(match), (*stack, path))


def macro_variables(section):
    return {
        key[len("variable_") :]: ast.literal_eval(value)
        for key, value in section.items()
        if key.startswith("variable_")
    }


def reject_action(message):
    raise ValueError(message)


def render_nozzle(*, state="standby", homed="xyz", temperature=180, settings=None, params=None):
    section = load_config(NOZZLE_CONFIG)["gcode_macro CLEAN_NOZZLE"]
    variables = macro_variables(section)
    variables.update(settings or {})
    printer = {
        "gcode_macro CLEAN_NOZZLE": variables,
        "toolhead": {
            "homed_axes": homed,
            "axis_minimum": {"x": -10, "y": 0, "z": 0},
            "axis_maximum": {"x": 250, "y": 250, "z": 250},
        },
        "extruder": {"temperature": temperature},
        "print_stats": {"state": state},
    }
    return TEMPLATES.from_string(section["gcode"]).render(
        printer=printer, params=params or {}, action_raise_error=reject_action
    )


class ConfigurationTests(unittest.TestCase):
    def test_config_files_parse_and_gcode_templates_compile(self):
        paths = sorted(CONFIG_DIR.rglob("*.cfg"))
        self.assertTrue(paths, "No Klipper configuration files found")
        for path in paths:
            with self.subTest(path=path.relative_to(CONFIG_DIR)):
                validate_config(load_config(path))

    def test_no_unexpected_duplicate_options(self):
        allowed = {
            ("printer.cfg", "temperature_fan Mainboard_fan", "sensor_type"): 1,
        }
        for path in sorted(CONFIG_DIR.rglob("*.cfg")):
            with self.subTest(path=path.relative_to(CONFIG_DIR)):
                for section, option, line in duplicate_options(path):
                    key = (path.relative_to(CONFIG_DIR).as_posix(), section, option)
                    remaining = allowed.get(key, 0)
                    self.assertGreater(
                        remaining, 0, f"{path}:{line}: duplicate {option} in [{section}]"
                    )
                    allowed[key] = remaining - 1

    def test_rejects_bad_config_templates_and_variables(self):
        cases = (
            ("broken option\n", configparser.Error),
            ("[gcode_macro BAD]\ndescription: no gcode\n", ValueError),
            ("[gcode_macro BAD]\ngcode:\n  {% if %}\n", TemplateError),
            ("[gcode_macro BAD]\ngcode:\n  {1|unknown_filter}\n", TemplateError),
            ("[gcode_macro BAD]\nvariable_data: {1, 2}\ngcode:\n  G28\n", TypeError),
            ('[gcode_macro BAD]\ngcode:\n  {"hello#world"}\n', TemplateError),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.cfg"
            for content, error in cases:
                with self.subTest(content=content), self.assertRaises(error):
                    path.write_text(content, encoding="utf-8")
                    validate_config(load_config(path))

    def test_duplicate_detection_reports_all_duplicate_options(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "duplicates.cfg"
            path.write_text(
                "[printer]\noption: 1\noption: 2\noption: 3\nother: 1\nother: 2\n",
                encoding="utf-8",
            )
            self.assertEqual(
                duplicate_options(path),
                [("printer", "option", 3), ("printer", "option", 4), ("printer", "other", 6)],
            )

    def test_printer_includes_exist_and_are_not_recursive(self):
        check_includes(CONFIG_DIR / "printer.cfg")

    def test_include_validation_rejects_missing_files_and_cycles(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            main = root / "printer.cfg"
            main.write_text("[include missing.cfg]\n", encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                check_includes(main)
            main.write_text("[include child.cfg]\n", encoding="utf-8")
            (root / "child.cfg").write_text("[include printer.cfg]\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Recursive include"):
                check_includes(main)
            main.write_text("[include optional/*.cfg]\n", encoding="utf-8")
            check_includes(main)


class CleanNozzleTests(unittest.TestCase):
    def test_cold_unhomed_printer_homes_heats_and_verifies_before_wiping(self):
        output = render_nozzle(
            homed="",
            temperature=20,
            settings={"wipe_temp": 180, "min_wipe_temp": 150, "end_x": -7, "end_y": 160},
        )
        self.assertLess(output.index("G28"), output.index("_CLEAN_NOZZLE_CHECK_HOMED"))
        self.assertLess(output.index("M109 S180.0"), output.index("_CLEAN_NOZZLE_CHECK_TEMP"))
        self.assertLess(output.index("_CLEAN_NOZZLE_CHECK_POSITION"), output.index("G1 X-7 Y160"))
        self.assertIn("RESTORE_GCODE_STATE NAME=CLEAN_NOZZLE_STATE", output)

    def test_printing_and_paused_do_not_power_down_or_rehome(self):
        for state in ("printing", "paused"):
            with self.subTest(state=state):
                output = render_nozzle(state=state)
                self.assertNotIn("M104 S0", output)
                self.assertNotIn("_CLEAN_NOZZLE_COOL", output)
                self.assertNotIn("G28", output)

    def test_invalid_settings_are_rejected(self):
        for settings in ({"passes": 0}, {"safe_travel_z": 300}, {"position_tolerance": 0}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                render_nozzle(settings=settings)

    def test_cleanup_can_be_disabled_for_one_wipe(self):
        output = render_nozzle(params={"HOME_AFTER_WIPE": "0", "POWERDOWN_AFTER_WIPE": "0"})
        self.assertNotIn("M104 S0", output)
        self.assertNotIn("_CLEAN_NOZZLE_COOL", output)
        self.assertNotIn("G28", output)


class PrintStartTests(unittest.TestCase):
    def test_beacon_calibration_uses_supported_temperature_wait(self):
        config = load_config(CONFIG_DIR / "macros.cfg")
        start = config["gcode_macro PRINT_START"]["gcode"]
        warmup = re.search(
            r"(?m)^\s*M109\s+S200\s*(?:;[^\n]*)?\n\s*_CALIBRATION_CAMERA_BEGIN"
            r"\s*\n\s*G28 Z METHOD=contact CALIBRATE=1\b",
            start,
        )
        self.assertIsNotNone(warmup, "Expected M109 S200 immediately before Beacon calibration")
        output = TEMPLATES.from_string(config["gcode_macro M109"]["gcode"]).render(
            params={"S": "200"}
        )
        self.assertIn("M104 S200", output)
        self.assertIn("TEMPERATURE_WAIT SENSOR=extruder MINIMUM=200.0 MAXIMUM=201.0", output)


class HomingTests(unittest.TestCase):
    def render_home(self, params, rawparams):
        config = load_config(CONFIG_DIR / "macros.cfg")
        printer = {
            "configfile": {"settings": {
                "tmc2209 stepper_x": {"run_current": 1.0},
                "tmc2209 stepper_y": {"run_current": 1.0},
            }},
            "toolhead": {
                "homed_axes": "xyz",
                "axis_maximum": {"x": 280, "y": 280},
                "position": {"x": 0, "y": 0},
            },
        }
        return TEMPLATES.from_string(config["gcode_macro G28"]["gcode"]).render(
            params=params, rawparams=rawparams, printer=printer,
        )

    def test_beacon_options_are_forwarded_to_z_only(self):
        output = self.render_home(
            {"Z": "0", "METHOD": "=contact", "CALIBRATE": "=1"},
            "Z METHOD=contact CALIBRATE=1",
        )
        self.assertIn("G28.1 Z METHOD=contact CALIBRATE=1", output)
        self.assertNotIn("G28.1 X", output)
        self.assertNotIn("G28.1 Y", output)

    def test_proximity_value_does_not_request_x_homing(self):
        output = self.render_home({"Z": "0", "METHOD": "=proximity"}, "Z METHOD=proximity")
        self.assertIn("G28.1 Z METHOD=proximity", output)
        self.assertNotIn("G28.1 X", output)

    def test_no_axis_homes_all_and_preserves_calibration_override(self):
        output = self.render_home({"CALIBRATE": "=0"}, "CALIBRATE=0")
        self.assertIn("G28.1 X", output)
        self.assertIn("G28.1 Y", output)
        self.assertIn("G28.1 Z CALIBRATE=0", output)


if __name__ == "__main__":
    unittest.main()
