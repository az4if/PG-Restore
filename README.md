# PG Restore

Restore and back up PostgreSQL databases (local or cloud) from a clean Windows desktop app.
Light, dark or system theme.

![logo](assets/white-orginal.png)

## Features

**Restore** from `.sql`, `.sql.gz`, `.dump` / `.backup` (custom), `.tar` or a directory dump, into any database
(local, Neon, Supabase, Aiven, RDS, ...). Cloud-friendly mode, ignore-errors mode, single-transaction safety,
plain-language error hints, passwords hidden in the log.

**Backup** a database to a local file:

| Format | Extension | Use it when |
|---|---|---|
| Custom archive (recommended) | `.dump` | Default. Compressed, restores fast, lets you restore parts. |
| Plain SQL | `.sql` | You want readable text that any tool can load. |
| Compressed SQL | `.sql.gz` | Readable SQL, but small. |
| Folder (parallel) | folder | Big databases: dumps several tables at once. |

Options: structure + data / structure only / data only, and a "portable" switch that skips owners and
permissions so the backup restores cleanly on any server. The file is written under a temporary name and only
moved into place when `pg_dump` succeeds, then verified, so a failed or cancelled backup never leaves a broken file.

**Themes:** Light, Dark or System (follows Windows live). Window icon and logo adapt to the theme.

## Build `PG-Restore-Setup.exe`

1. Put the PostgreSQL client tools into `pgsql\bin`: **`psql.exe`, `pg_restore.exe`, `pg_dump.exe`** and all the
   `.dll` files from the same PostgreSQL `bin` folder (use the same or a newer version than your databases).
2. Install Python 3.10+ (with tcl/tk) from python.org.
3. Double-click **`build_setup.bat`**.

It installs the Python requirements, builds the app, installs Inno Setup if it is missing (via winget, or a direct
download), and produces a single installer:

```
installer_output\PG-Restore-Setup.exe
```

The installer needs no admin rights by default (per-user install), adds a Start menu entry, an optional desktop
shortcut and an uninstaller. Installing a newer `PG-Restore-Setup.exe` upgrades an existing install in place.

## Run from source

```
pip install -r requirements.txt
python pg_restore_gui.py
```

## Project layout

| File | Purpose |
|---|---|
| `pg_restore_gui.py` | The window (CustomTkinter UI, themes, dialogs) |
| `engine.py` | Connection test, restore and backup workers |
| `pgcore.py` | URL handling, hints, backup formats, tool lookup, settings |
| `PG Restore.spec` | PyInstaller build definition |
| `installer/setup.iss` | Inno Setup script (the Setup.exe) |
| `tools/make_icons.py` | Regenerates all icons and installer artwork from the logo |
| `build_setup.bat` | One-click build |

Settings (theme, last backup folder/format) are stored in `%APPDATA%\PG Restore\settings.json`.
Connection URLs and passwords are never saved.

## Notes

- `pg_dump` refuses to back up a server that is newer than itself. Use tools of the same or a newer version.
- Poolers (Neon `-pooler`, Supabase port 6543) are unreliable for backup/restore; the app warns you and suggests
  the direct connection.
- After changing the logo in `assets/black-orginal.png`, run `python tools/make_icons.py` and rebuild.
