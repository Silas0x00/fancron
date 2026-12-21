# fancron · Fan Mode Scheduler

English | [简体中文](README.zh-CN.md)

A **fan gear scheduler for fnOS (Feiniu NAS)**: define a few time ranges and the fan mode you want in each, and fancron switches automatically at the boundaries.

[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-fnOS-lightgrey.svg)](#requirements)

![fancron main interface](docs/screenshots/main.png)

Only two modes: **Quiet** and **Balanced**, switched automatically according to the schedule.

## Contents

- [Features](#features)
- [Screenshots](#screenshots)
- [Requirements](#requirements)
- [Installation](#installation)
- [Usage](#usage)
- [Configuration](#configuration)
- [Switch Log](#switch-log)
- [Temperature Log](#temperature-log)
- [How It Works](#how-it-works)
- [Permission Model](#permission-model)
- [Robustness & Security](#robustness--security)
- [Project Structure](#project-structure)
- [Development](#development)
- [FAQ](#faq)
- [Changelog](#changelog)
- [License](#license)
- [Disclaimer](#disclaimer)

## Features

- **Schedule**: split the day into non-overlapping start → end → mode periods; times not covered by any period run in **Balanced**. Overlaps are flagged while editing and cannot be added; changes are saved and applied immediately.
- **24-hour dial**: drag the two handles around the ring (or pick a time and fine-tune it with the arrow keys) to set start and end in one go, including periods that cross midnight; arcs occupied by other periods are marked on the ring, and the "Done" button is disabled with the conflicting period named if they overlap.
- **Instant switch**: the Quiet / Balanced buttons apply immediately and stay in effect until the next scheduled switch point; "Back to schedule" returns control to the timetable at once.
- **Temperature chart**: reads CPU temperature and plots the last 24 hours. History is persisted on disk and survives page reloads and app restarts; missing samples are left as gaps rather than filled with 0, and the line breaks at each gap. The chart area is always shown and distinguishes three placeholder states when there is no data: sensor unavailable / collecting data / API failure.
- **Fan speed**: displays fan RPM when the system exposes `hwmon` `fan*_input` nodes (read-only; hidden when unavailable).
- **Switch log**: records only the moment the effective mode changes; the disk keeps the latest 200 entries and the page shows the latest 200 in a collapsible section.
- **Zero external dependencies**: the backend uses only the Python standard library, and the frontend is plain static HTML / CSS / JS; no TCP port is opened — it listens on an app-local Unix socket only.

## Screenshots

The top image is the main interface: the active mode, the next switch time, the CPU temperature chart, the schedule, and the instant switches.

| 24-hour dial | Manual mode and switch log |
|---|---|
| ![Schedule dial](docs/screenshots/schedule-editor.png) | ![Manual switch](docs/screenshots/manual-mode.png) |

On the left, drag the two handles on the ring to adjust the start and end times, or use the "All day" shortcut. On the right, the fan was manually switched to Quiet: the page shows that it will return to the schedule automatically when due, with the switch log expanded below.

The three screenshots are `main.png`, `schedule-editor.png`, and `manual-mode.png` in `docs/screenshots/`.

## Requirements

- fnOS **1.1.3100** or later
- A model that supports fnOS fan gears (`fan_gear`); both `x86_64` and `arm64` work (pure Python scripts, no architecture-specific binaries)
- Python 3 as shipped with the system (standard library only, no third-party dependencies)

## Installation

The repository does not commit `.fpk` build artifacts (`dist/` is ignored by `.gitignore`). There are two ways to get an installable package:

1. Download `com.silasspace.fancron-<version>-all-fn.fpk` from [Releases](https://github.com/Silas0x00/fancron/releases);
2. Build it yourself following [Development](#development); the output goes to `dist/`.

Packages in Releases are signed with the developer certificate and contain `META-INF/signature.json`, `META-INF/checksums.json`, and `META-INF/developer.crt`. If manual installation reports an "unverified app", you installed an unsigned local debug build (a `--nosign` artifact); use the signed package for official releases.

Install from the fnOS App Center, or use `fnos-cli`:

```bash
fnos-cli app install-fpk dist/com.silasspace.fancron-0.4.1-all-fn.fpk --volume-id 2 --yes
```

After installation, open the management page from "风扇模式定时" on the fnOS desktop. Installation, upgrades, and uninstalls automatically prepare / refresh / clean up the privileged channel — **no manual commands are needed**. The install log is at `/var/log/fancron-install.log`.

## Usage

- **Schedule**: one period = start time → end time → mode; **periods cannot overlap**. Times not covered by a period run in Balanced (shown as "Remaining → Balanced (default)" at the end of the list). A period that crosses midnight (e.g. 22:00 → next day 08:00) **runs from its start day through the end of the next day**; the list marks its end time as "next day".
- **Edit a period**: click a time in a period to open the 24-hour dial, then drag the handles on the ring or select a time and fine-tune it with the arrow keys; "All day" sets the whole day in one click. The dialog also lets you pick the mode; **if the period overlaps another one, the overlap is shown and "Done / Add" is disabled**. By default only one 22:00–08:00 Quiet period is installed, with Balanced covering the rest of the day — ready out of the box.
- **Add a period**: fills in the largest free gap of the day by default; if the whole day is already covered, you are asked to adjust or delete an existing period first.
- **Changes apply instantly**: changing a time or mode, deleting, or adding needs no Save button; changes are submitted automatically and take effect immediately. The top-right corner shows "Saving… / Applied / Not applied", and a failure rolls back to the last applied config. A deleted period can be restored from the "Undo" toast.
- **Rule status**: the currently active period is marked as active now.
- **Instant switch**: clicking "Quiet / Balanced" on the page takes effect immediately and **stays in effect until the next scheduled switch point** (the page shows "manually set until HH:MM"). **Editing the schedule clears this manual override immediately** — changing the plan means you changed your mind; the "Back to schedule" button also clears it.
- Overlapping configs left over from older versions show a one-time repair bar, where you can click "Trim overlaps automatically" or adjust manually.
- Changes on the page take effect immediately; no app restart is needed.

## Configuration

Config is stored in `$TRIM_PKGETC/config.json` (usually `/vol2/@appconf/fancron/config.json`).

```json
{
  "version": 3,
  "rules": [
    { "start": "22:00", "end": "08:00", "mode": 1 },
    { "start": "08:00", "end": "22:00", "mode": 2 }
  ]
}
```

- `mode`: `1` Quiet / `2` Balanced
- Periods may not overlap: saving an overlapping config through the API returns 400 and names the two overlapping periods; the page also blocks it in real time. Times not covered by any period count as Balanced
- The daemon still matches rules in array order, but with the new interaction periods never overlap, so order no longer affects the result
- In the example the two periods are adjacent and do not overlap; equal `start` and `end` means all day
- Legacy (v1 / v2) configs are migrated automatically: weekday filters, the performance mode, enable/disable switches, and the dual-layer thresholds are dropped
- A corrupt config file is **never silently overwritten**: the original is renamed to `config.json.corrupt-<time>` before the default config is written
- Invalid rules are not discarded; they are highlighted in red on the page

## Switch Log

Stored in `$TRIM_PKGVAR/switch.log`; only mode changes are recorded:

```
2026-10-28 20:30:35  均衡 → 静音  按计划
2026-10-28 08:00:02  静音 → 均衡  按计划
```

Both disk and page keep the latest 200 entries.

## Temperature Log

Stored in `$TRIM_PKGVAR/temperature.jsonl`, one sample per line (roughly every 20 seconds, with a rolling window of 24 hours):

```json
{"t": "2026-12-20T10:00:00", "cpu": 42.5}
```

- When the sensor cannot read a temperature, nothing is recorded and nothing is filled with 0: **no record means no record**; the chart breaks at gaps and never connects across them
- The page fetches history every 15 seconds; when there is no chart, the chart area shows a placeholder distinguishing sensor unavailable, collecting data, and API failure
- Corrupt lines are skipped while valid records are kept

## How It Works

fnOS persists the fan gear in the `fan_gear` field of `/usr/trim/etc/trim_sysinfo.json`. fancron takes the **same official path** and requires no login state:

```
write fan_gear in /usr/trim/etc/trim_sysinfo.json
   → restart fnOS's sysinfo_service (on startup it re-reads this file and applies the gear to the hardware)
   → hardware gear, persisted file, and in-memory cache stay consistent
```

Restarting the service is required: `sysinfo_service` re-reads the config file **only at startup** (sending SIGHUP does not trigger a reload in testing), while the fnOS UI displays its in-memory cache. If you only edit the file, the hardware changes but the UI still shows the old value — this is the most common reason a setting "doesn't seem to apply". During the restart (1–2 seconds), system-info APIs are unavailable.

Reading the gear needs no privileges: just read the JSON file. Only writing needs privileges.

## Permission Model

Following the fnOS App Permissions "Root mode": **root exists only during installation preparation and the instant a gear is switched**; the long-running daemon and web service run entirely as the dedicated package user `fancron` (`cmd/main` drops privileges via `runuser`).

| Who | Identity | What it does |
|---|---|---|
| `cmd/install_callback`, `cmd/upgrade_callback`, `cmd/uninstall_callback` | root (lifecycle scripts) | Install / refresh / clean up the privileged helper and sudoers allowlist, fix directory ownership, then exit |
| Daemon started by `cmd/main` | package user `fancron` | Computes the schedule, runs the web service, reads temperature and gear. **Never touches root** |
| `/usr/local/lib/fancron/fanctl` | root | Writes `trim_sysinfo.json` + restarts `sysinfo_service`. Exits immediately when done |

Privilege exists only for the instant a gear is switched: the package user calls the one-shot helper through a sudoers allowlist; the helper writes the config and restarts the service as root, then exits immediately. The allowlist permits only this helper's fixed commands:

```
fancron ALL=(root) NOPASSWD: /usr/local/lib/fancron/fanctl get, \
  /usr/local/lib/fancron/fanctl set 1, /usr/local/lib/fancron/fanctl set 2, \
  /usr/local/lib/fancron/fanctl ping
```

The helper is owned by root, mode 0755, and lives under `/usr/local/lib`, so the package user cannot modify it — allowing it does not create a privilege-escalation path. The allowlist has no wildcards; these four commands are all the package user can run.

### Setup Is Automatic at Install Time

`config/privilege` uses `run-as: root`, and `install_callback` / `upgrade_callback` / `uninstall_callback` run as root via the App Center, automatically installing, refreshing, and cleaning up the privileged helper. The install log is at `/var/log/fancron-install.log`.

If automatic preparation fails (for example, because the source is not owned by root), an administrator can still run the fallback manually once:

```bash
sudo python3 /var/apps/com.silasspace.fancron/cmd/fanprep --allow-user-owned-source
```

`--allow-user-owned-source` only makes sense when an administrator runs it manually — automatic installation (`install_callback`) never allows installing source not owned by root.

### Trusted Code Lives in `cmd/`

When fnOS unpacks an app it creates two trees:

| Directory | Source | Owner |
|---|---|---|
| `cmd/` (lifecycle scripts, helper source) | extracted separately by the App Center | not part of app.tgz |
| `app/` (unpacked from app.tgz) | app.tgz | **package user** |

Code that needs root's trust must live in `cmd/`:

- `cmd/fanctl` — source of the privileged helper, copied to `/usr/local/lib/fancron/fanctl` at install time;
- `cmd/fanprep` — privileged preparation script: installs the helper, writes the allowlist, cleans up the old service, and fixes directory ownership.

Putting it in `app/` will always fail the ownership check: extracted files are owned by the package user, and scripts executed by root reject source "not owned by root" (that is exactly why 1.0.5 failed to install the helper on real hardware). An administrator running it manually can pass `--allow-user-owned-source` to allow it once — that is the administrator's own decision.

`cmd/main` runs a self-check at startup: if the helper is missing it installs it on the spot (possible when run-as=root); if that fails it logs exactly what the administrator needs to run.

### Manual Privilege Channel Setup

```bash
sudo install -d -m 0755 -o root -g root /usr/local/lib/fancron
sudo install -m 0755 -o root -g root /var/apps/com.silasspace.fancron/cmd/fanctl /usr/local/lib/fancron/fanctl
sudo sh -c 'cat > /etc/sudoers.d/fancron' <<'EOF'
fancron ALL=(root) NOPASSWD: /usr/local/lib/fancron/fanctl get, /usr/local/lib/fancron/fanctl set 1, /usr/local/lib/fancron/fanctl set 2, /usr/local/lib/fancron/fanctl ping
EOF
sudo chmod 0440 /etc/sudoers.d/fancron
```

> The app package contains **no** code that directly talks to `/usr/trim/lib/libtrim_machine.so` — that is an
> undocumented interface and explicitly forbidden by the developer agreement. If needed, use
> `extra/fangear.py` from the repository manually (not included in the package).

## Robustness & Security

- **Fail-closed authentication**: when all three `X-Trim-*` identity headers are absent, the request is treated as a local direct connection (the socket is 0600, so only the package user and root can connect); if any one of the headers is present, the request must pass full gateway identity verification (both userid and username present, and isadmin true). Anything missing is rejected.
- **Request body handling**: chunked or oversized request bodies are drained before the connection is closed, so leftover bytes cannot become the start line of the next request; invalid JSON is not treated as an empty object.
- **Signal safety**: signal handlers only set a stop flag and perform no I/O; the log lock is a reentrant `RLock`.
- **Corrupt config is never silently overwritten**: "missing" and "corrupt" are distinct states; a corrupt file is first renamed to `config.json.corrupt-<time>` before the default config is written; all config reads and writes are explicitly UTF-8.
- **Consistency checks in the build**: manifest, `app/ui/config` gatewayPrefix, daemon `APP_NAME`, and the public path and version in `cmd/main` must all agree; `build.py --check` fails on any mismatch. A reference to the undocumented `libtrim_machine.so` under `package/` also fails the build.

## Project Structure

```
fancron/
├── package/                  fnOS app source
│   ├── manifest              app metadata (package name, version, display name, …)
│   ├── ICON.PNG              64×64 package icon
│   ├── ICON_256.PNG          256×256 App Center icon
│   ├── config/
│   │   ├── privilege         run identity and permission declaration
│   │   └── resource          resource declaration
│   ├── cmd/                  lifecycle scripts (owned and executed by root via the App Center)
│   │   ├── main              start / stop / status; drops privileges to start the daemon
│   │   ├── install_* / upgrade_* / uninstall_* / config_*
│   │   ├── fanprep           privileged prep script (installs helper, writes allowlist, fixes ownership)
│   │   └── fanctl            one-shot privileged helper (writes gear + restarts sysinfo_service)
│   └── app/
│       ├── server/           daemon: fancron.py / fancfg.py / fansens.py
│       └── ui/               web admin page: index.html / app.js / dial.js / style.css / images/
├── tools/
│   ├── selftest.py           logic self-test (includes frontend temperature logic; needs node)
│   ├── selftest_temp.js
│   ├── make_icons.py         icon generation (needs Pillow)
│   └── preview.py            local preview (fake backend, rendering only)
├── extra/
│   └── fangear.py            emergency manual tool (not shipped in the app package)
├── docs/screenshots/         README screenshots (main / schedule-editor / manual-mode)
├── build.py                  FPK packager + source/artifact self-checks
├── .gitattributes            line ending and binary file markers
├── AGENTS.md                 operating and release guide for AI coding agents
├── CHANGELOG.md              full version history (single source of truth)
├── LICENSE
├── README.md                 English README (default)
└── README.zh-CN.md           简体中文 README
```

## Development

Requires Python 3; the frontend self-test needs Node.js; regenerating icons needs Pillow.

```bash
python3 tools/selftest.py     # logic self-test: schedule matching, conflict detection, config sanitizing, corrupt recovery, migration, frontend temperature logic
python3 build.py --check      # source checks only
python3 build.py              # build into dist/, with source and artifact self-checks
python3 build.py --bump       # bump version by 1 and build into dist/
python3 tools/make_icons.py   # regenerate icons
python3 tools/preview.py      # local preview UI (fake backend, rendering only)
python3 tools/preview.py /app/com-silasspace-fancron   # preview with gateway prefix
```

**Bump the version every time you package** — fnOS refuses to overwrite-install the same version, so always package with `python3 build.py --bump`: it bumps `version` in `package/manifest` and `VERSION` in `package/app/server/fancron.py` together by 1 (these are two copies of the same version; if they disagree, `build.py --check` catches it).

`build.py` replicates fnOS's `.fpk` container format (tar.gz containing `manifest` / `app.tgz` / `config/` / `cmd/` / icons, with `checksum = md5(app.tgz)` in `manifest`) and includes source and artifact self-checks. Its output is unsigned, equivalent to `fnpack build --nosign`, and is for local debugging and self-checks only.

Official release packages are built with fnOS's `fnpack` and require an imported developer certificate:

```bash
fnpack cert status                 # confirm the certificate is valid
fnpack build -d package            # build signed <appname>.fpk into the current directory
fnpack build -d package --nosign   # local debug package
```

`fnpack build` automatically writes `META-INF/signature.json`, `META-INF/checksums.json`, and `META-INF/developer.crt`. Any change to the app content requires re-signing and re-packaging; the developer center does not accept unsigned packages.

Every release follows [Semantic Versioning 2.0.0](https://semver.org/). The workflow is fixed: **develop on a separate branch and verify locally → build a signed test package on the branch for the maintainer to test → after sign-off, merge back to `main`, push to GitHub, and publish the matching Release with signed and source packages**; if testing finds a problem, go back to the branch, bump the version, and rebuild. See [AGENTS.md](AGENTS.md) for the full rules.

## FAQ

**Manual install says "unverified app" or there is no signature?** You installed a debug build produced by `build.py` or `fnpack build --nosign`. Download the signed package from Releases, or rebuild it with `fnpack build` following [Development](#development).

**The page shows Not Found?** The unified gateway public path for third-party apps must be `/app/{appname}` with no dots. Dots in the package name `com.silasspace.fancron` are replaced with hyphens, so the public path is `/app/com-silasspace-fancron`. This fix is included in the current version.

**Clicking "Quiet / Balanced" reports insufficient permissions?** The privileged channel is not ready. Check the install log `/var/log/fancron-install.log`; if it still fails, run the one-time fallback manually:

```bash
sudo python3 /var/apps/com.silasspace.fancron/cmd/fanprep --allow-user-owned-source
```

**Where are the logs?** Install: `/var/log/fancron-install.log`; upgrade: `/var/log/fancron-upgrade.log`; uninstall: `/var/log/fancron-uninstall.log`.

## Changelog

See [CHANGELOG.md](CHANGELOG.md) for the full version history, and [GitHub Releases](https://github.com/Silas0x00/fancron/releases) for the latest release.

Questions and suggestions belong in [GitHub Issues](https://github.com/Silas0x00/fancron/issues).

## License

Released under the **MIT** License; see [LICENSE](LICENSE) for the full text. Source files and scripts carry the `SPDX-License-Identifier: MIT` header.

## Disclaimer

This is an independent third-party app, not affiliated with Feiniu NAS / fnOS. The app package only calls fnOS public file and service interfaces, contains no third-party code, and uploads no data.
