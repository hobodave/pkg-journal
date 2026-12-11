# Package Journal (`hobodave.pkg-journal`)

An Omarchy shell plugin, background usage tracker, and TUI that keeps a journal of when you actually run your installed apps — paired with 90-day `pacman` upgrade churn — so you can spot forgotten, update-heavy packages without guessing.

![Package Journal preview](preview.png)

`pkg-journal` **never** uninstalls anything automatically.

## Install on Omarchy

1. Add and enable the bar widget:

```bash
omarchy plugin add https://github.com/hobodave/pkg-journal.git --enable
```

2. Enable the background usage tracker (`pkg-journald.service`), CLI symlink, and bash hook — either by clicking **Enable tracker** inside the bar popup, or from a terminal:

```bash
~/.config/omarchy/plugins/hobodave.pkg-journal/scripts/install
```

## Bar Widget

- Displays a compact package icon (`󰏖`) in the Omarchy bar, showing a stale count and urgent accent when stale apps cross your configured threshold.
- **Left-click:** opens the popup card with tracking summary, 90-day churn, top review candidates, **Open TUI**, and **Refresh**.
- **Right-click:** refreshes immediately.
- **Middle-click:** opens the interactive TUI in a terminal via `omarchy-launch-tui`.

Configurable via `omarchy bar set hobodave.pkg-journal <key> <value>` or Omarchy's bar settings:

| Setting | Default | Description |
|---|---|---|
| `staleDays` | `30` | Days without use before an app is marked stale |
| `minSizeMb` | `10` | Minimum installed size (MiB) to highlight in the popup |
| `alertCount` | `5` | Stale app count that highlights the bar icon |
| `refreshIntervalMin` | `15` | Background refresh interval for the widget |
| `showCount` | `true` | Show stale count beside the bar icon |

## CLI & TUI

Run `pkg-journal` in any terminal (or click **Open TUI** in the popup):

- `pkg-journal` / `pkg-journal tui` — interactive browser with tabs (`Stale/Unseen`, `Heavy Churn`, `All`, `Active`, `Pinned`), sorting (`s`), search (`/`), pinning (`p`), marking (`m`), and read-only `sudo pacman -Rns ...` command copy (`c`).
- `pkg-journal heavy [--unseen-only]` — apps ranked by 90-day update churn (`size × upgrades`).
- `pkg-journal stale [--days 30] [--min-size-mb 10]` — stale and unseen apps.
- `pkg-journal active` — recently observed apps.
- `pkg-journal info <pkg>` — usage, churn, owned binaries, and reverse dependencies.
- `pkg-journal pin <pkg> [reason]` / `pkg-journal unpin <pkg>` — keep packages out of stale warnings.
- `pkg-journal status` — daemon status and journal stats.

## How Tracking Works

Omarchy mounts `/` with `noatime`, so filesystem access times don't reflect binary usage. Instead, `pkg-journald.service` runs entirely in user space (no `sudo`) and combines three signals into `~/.local/share/pkg-journal/journal.db`:

1. **Bash hook** (`shell/bash-hook.sh`) — zero-fork `PROMPT_COMMAND` hook writing command lines to `$XDG_RUNTIME_DIR/pkg-journal.spool`.
2. **Hyprland IPC** — listens to `.socket2.sock` `openwindow` events and maps `StartupWMClass` + window PIDs to owning packages.
3. **Periodic `/proc` sweep (every 30s)** — resolves running binaries and Electron/Node/Python scripts back to owning packages, deduplicated per package so multi-process apps count as one session per launch.

Kernel, header, firmware, and library packages without user-facing binaries or `.desktop` entries are automatically excluded from app review lists (and remain visible under the `All` tab or with `--include-system`).

## Dependencies

Uses only tools already shipped with Omarchy (no external Python packages or `sudo` required):

- `python3` (standard library only: `sqlite3`, `curses`, `socket`)
- `pacman` (read-only queries and `/var/log/pacman.log`)
- `systemd` (`systemctl --user` for `pkg-journald.service`)
- `hyprctl` (Hyprland IPC window tracking)
- `wl-copy` (optional, for copying the suggested `pacman -Rns` command from the TUI)

## Uninstall

```bash
~/.config/omarchy/plugins/hobodave.pkg-journal/scripts/uninstall
omarchy plugin remove hobodave.pkg-journal
```
