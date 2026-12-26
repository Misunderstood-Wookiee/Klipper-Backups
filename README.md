# Klipper-Backup 💾 
[![Klipper configuration tests](https://github.com/Misunderstood-Wookiee/Klipper-Backups/actions/workflows/klipper_config_validation.yml/badge.svg?branch=Qidi_Plus3_Freediv3.00)](https://github.com/Misunderstood-Wookiee/Klipper-Backups/actions/workflows/klipper_config_validation.yml?query=branch%3AQidi_Plus3_Freediv3.00)

Klipper backup script for manual or automated GitHub backups 

This backup is provided by [Klipper-Backup](https://github.com/Staubgeborener/Klipper-Backup).

## FreeDi configuration

`printer_data/config/freedi.cfg` is excluded from Git backups because it contains
an API key. Keep a separate, secure backup of this file; it must be restored
manually when setting up the printer.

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
