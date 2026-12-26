# Klipper-Backup 💾 
[![Klipper configuration tests](https://github.com/Misunderstood-Wookiee/Klipper-Backups/actions/workflows/klipper_config_validation.yml/badge.svg?branch=Qidi_Plus3_Freediv3.00)](https://github.com/Misunderstood-Wookiee/Klipper-Backups/actions/workflows/klipper_config_validation.yml?query=branch%3AQidi_Plus3_Freediv3.00)

Klipper backup script for manual or automated GitHub backups 

This backup is provided by [Klipper-Backup](https://github.com/Staubgeborener/Klipper-Backup).

## FreeDi configuration

`printer_data/config/freedi.cfg` is excluded from Git backups because it contains
an API key. Keep a separate, secure backup of this file; it must be restored
manually when setting up the printer.

## Configuration tests

Install Python 3.12 or newer and run the same checks used by GitHub Actions:

```sh
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

The tests parse the `.cfg` files, check the includes from `printer.cfg`, compile
G-code templates with Klipper's Jinja delimiters, and exercise nozzle-wipe
safety behavior using simulated printer state. GitHub Actions runs them on
pushes, pull requests, and manual dispatch.

These are offline checks, not a Klipper startup or hardware simulation. They
cannot validate hardware pins, installed extensions, all configuration values,
or whether movements are safe on the printer. Wildcard includes may match no
files, as they do in Klipper.
