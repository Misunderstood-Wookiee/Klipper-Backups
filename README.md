# Klipper-Backup 💾 
Klipper backup script for manual or automated GitHub backups 

This backup is provided by [Klipper-Backup](https://github.com/Staubgeborener/Klipper-Backup).

## FreeDi configuration

`printer_data/config/freedi.cfg` is excluded from Git backups because it contains
an API key. Keep a separate, secure backup of this file; it must be restored
manually when setting up the printer.

The file was previously tracked, so removing it from future backups does not
remove it from existing Git history, remote copies, or clones. Treat any API
key committed there as compromised: revoke or rotate it and update the local
FreeDi configuration. Removing the old file from published history requires a
separate coordinated history rewrite and cannot remove copies already made.
