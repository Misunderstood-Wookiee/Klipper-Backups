# QIDI X-Plus3 Klipper configuration

[![Klipper configuration tests](https://github.com/Misunderstood-Wookiee/Klipper-Backups/actions/workflows/klipper_config_validation.yml/badge.svg?branch=Qidi_Plus3_Freediv3.00)](https://github.com/Misunderstood-Wookiee/Klipper-Backups/actions/workflows/klipper_config_validation.yml?query=branch%3AQidi_Plus3_Freediv3.00)

Configuration backup for a QIDI X-Plus3 running Klipper and [FreeDi](https://github.com/Phil1988/FreeDi). It includes Beacon probing and input shaping, print macros, and optional modules for nozzle cleaning, bed soaking, line purging, pressure advance, and case lighting.

## Configuration

- [printer.cfg](printer_data/config/printer.cfg): printer hardware and includes.
- [macros.cfg](printer_data/config/macros.cfg): print, homing, and control macros.
- [modules](printer_data/config/modules): additional macros and integrations.

The configuration is specific to this printer. Check hardware settings and calibration before using it on another machine. [freedi.cfg](printer_data/config/freedi.cfg) is tracked; review it for sensitive values before publishing backups.

### Calibration camera guard

The calibration camera module pauses an active Crowsnest service during Beacon
calibration measurements, Z homing, bed meshing, and resonance or Shake&Tune
measurements. During print start it restores a previously active webcam and waits
for a snapshot before purge; it otherwise leaves the camera alone during active
or paused prints. A camera that was already stopped is left stopped. If
restoration fails, the operation fails and a watchdog continues trying to restore
it.

The module requires Moonraker's local service-control API and a webcam snapshot
at `http://127.0.0.1:8080/?action=snapshot`. Install the configuration files and
link `modules/helper_scripts/calibration_camera.py` into Klipper's `klippy/extras`
directory before restarting Klipper. The Crowsnest systemd start limit can delay
recovery after several rapid calibration runs; in that case the watchdog retries
until the service can start.

## Backups

The `BACKUP_CONFIGS` macro runs [Klipper-Backup](https://github.com/Staubgeborener/Klipper-Backup) on the printer. Supply an optional commit message with `BACKUP_CONFIGS MESSAGE="Your message"`.

## Configuration tests

With Python 3.12 or newer, install the test dependencies once:

```sh
python -m pip install -r requirements-test.txt
```

Run the tests offline:

```sh
python -m unittest discover -s tests -v
```

GitHub Actions also runs the tests on pushes and pull requests. These checks do
not replace Klipper startup or hardware validation.
