# pkg-journal

Lightweight application & package usage journal for Arch Linux / Omarchy.

Tracks when explicitly installed packages are actually used (CLI binaries and GUI apps) and pairs that with `pacman` installed size and 90-day upgrade churn from `/var/log/pacman.log` so you can make informed cleanup decisions without guessing.

`pkg-journal` **never** uninstalls packages automatically.

## Architecture

1. **Background tracker (`pkg-journald.service`)** — zero-root `systemd --user` service combining:
   - **Bash hook** (`shell/bash-hook.sh`) — zero-fork `PROMPT_COMMAND` hook writing command lines to `$XDG_RUNTIME_DIR/pkg-journal.spool`.
   - **Hyprland IPC** — listens on `.socket2.sock` for `openwindow` events and resolves `StartupWMClass` + PID executable.
   - **Periodic `/proc` sweep** (every 30s) — deduplicated per package so multi-process Electron/Chromium apps count as 1 session per launch and still keep `last_seen` updated while running.
2. **SQLite journal** — stored at `~/.local/share/pkg-journal/journal.db`.
3. **CLI & TUI (`~/.local/bin/pkg-journal`)**:
   - `pkg-journal` / `pkg-journal tui` — interactive curses browser with tabs (`Stale/Unseen`, `Heavy Churn`, `All`, `Active`, `Pinned`), sorting, search (`/`), pinning (`p`), marking (`m`), and read-only `pacman -Rns` command preview/copy (`c`).
   - `pkg-journal heavy [--unseen-only]` — apps ranked by 90-day update churn (`size × upgrades`).
   - `pkg-journal stale [--days 30] [--min-size-mb 10]` — stale / unseen apps.
   - `pkg-journal active` — recently observed apps.
   - `pkg-journal info <pkg>` — full usage, churn, owned binaries, and reverse dependency details.
   - `pkg-journal pin <pkg> [reason]` / `pkg-journal unpin <pkg>` — exclude packages from stale warnings.
   - `pkg-journal status` — check daemon state and database stats.
4. **Omarchy shell plugin (`davida.pkg-journal`)** — symlinked into `~/.config/omarchy/plugins/davida.pkg-journal`:
   - Compact bar icon (`󰏖`), showing a stale count and urgent highlight when stale apps cross the threshold.
   - Left-click opens the `PopupCard` with tracking stats, top review candidates, **Open TUI**, and **Refresh**.
   - Right-click refreshes; middle-click opens the TUI directly.
