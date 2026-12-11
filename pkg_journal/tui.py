"""Interactive curses TUI for reviewing package usage and update churn."""

from __future__ import annotations

import curses
import shutil
import subprocess
from typing import Any

from .db import JournalDB
from .report import PackageRecord, build_report, format_age, format_bytes, format_date

TABS = [
    ("stale", "1:Stale/Unseen"),
    ("heavy", "2:Heavy Churn"),
    ("all", "3:All"),
    ("active", "4:Active"),
    ("pinned", "5:Pinned"),
]

SORTS = [
    ("churn", "Churn"),
    ("size", "Size"),
    ("upgrades", "Upgrades 90d"),
    ("last_used", "Last Used"),
    ("install_date", "Installed"),
    ("name", "Name"),
]


def _truncate(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width == 1:
        return text[:1]
    return text[: width - 1] + "…"


def _sort_records(records: list[PackageRecord], sort_key: str) -> list[PackageRecord]:
    if sort_key == "size":
        return sorted(records, key=lambda r: (r.installed_size, r.churn_score), reverse=True)
    if sort_key == "upgrades":
        return sorted(records, key=lambda r: (r.upgrades_90d, r.upgrades_total, r.installed_size), reverse=True)
    if sort_key == "last_used":
        return sorted(records, key=lambda r: (r.last_seen is not None, r.last_seen or 0, r.name))
    if sort_key == "install_date":
        return sorted(records, key=lambda r: (r.install_date or 0, r.name))
    if sort_key == "name":
        return sorted(records, key=lambda r: r.name)
    # Default: churn
    return sorted(records, key=lambda r: (r.churn_score, r.churn_bytes_90d, r.installed_size), reverse=True)


def _filter_records(
    records: list[PackageRecord], tab: str, query: str
) -> list[PackageRecord]:
    if tab == "stale":
        out = [r for r in records if r.is_app and r.status in ("stale", "unseen")]
    elif tab == "heavy":
        out = [
            r
            for r in records
            if r.is_app and not r.pinned and (r.upgrades_90d > 0 or r.installed_size >= 20 * 1024 * 1024)
        ]
    elif tab == "active":
        out = [r for r in records if r.status == "active"]
    elif tab == "pinned":
        out = [r for r in records if r.pinned]
    else:
        out = list(records)

    q = query.strip().lower()
    if q:
        out = [
            r
            for r in out
            if q in r.name.lower()
            or q in r.description.lower()
            or any(q in b.lower() for b in r.binaries)
        ]
    return out


def _copy_clipboard(text: str) -> bool:
    if not shutil.which("wl-copy"):
        return False
    try:
        subprocess.run(["wl-copy"], input=text, text=True, timeout=3, check=True)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def _prompt_string(stdscr: Any, prompt: str, initial: str = "") -> str | None:
    h, w = stdscr.getmaxyx()
    buf = list(initial)
    curses.curs_set(1)
    try:
        while True:
            stdscr.move(h - 1, 0)
            stdscr.clrtoeol()
            line = _truncate(prompt + "".join(buf), w - 1)
            stdscr.addstr(h - 1, 0, line, curses.A_REVERSE)
            stdscr.refresh()
            ch = stdscr.getch()
            if ch in (27,):  # Esc
                return None
            if ch in (10, 13, curses.KEY_ENTER):
                return "".join(buf)
            if ch in (curses.KEY_BACKSPACE, 127, 8):
                if buf:
                    buf.pop()
            elif 32 <= ch <= 126:
                buf.append(chr(ch))
    finally:
        curses.curs_set(0)


def _show_command_modal(stdscr: Any, packages: list[str]) -> str:
    h, w = stdscr.getmaxyx()
    cmd = "sudo pacman -Rns " + " ".join(packages)
    copied = _copy_clipboard(cmd)

    box_w = min(w - 4, max(54, min(92, len(cmd) + 8)))
    box_h = 9
    top = max(1, (h - box_h) // 2)
    left = max(1, (w - box_w) // 2)

    win = curses.newwin(box_h, box_w, top, left)
    win.box()
    win.addstr(1, 2, _truncate(f"Removal command for {len(packages)} package(s) (NOT executed):", box_w - 4), curses.A_BOLD)
    # Wrap command up to 2 lines
    inner = box_w - 4
    line1 = cmd[:inner]
    line2 = cmd[inner : inner * 2] if len(cmd) > inner else ""
    win.addstr(3, 2, line1)
    if line2:
        win.addstr(4, 2, _truncate(line2, inner))
    note = "Copied to clipboard via wl-copy." if copied else "Copy manually (wl-copy not available)."
    win.addstr(6, 2, _truncate(note + " Press any key to close.", box_w - 4), curses.A_DIM)
    win.refresh()
    win.getch()
    return "Copied pacman command to clipboard" if copied else "Displayed pacman removal command"


def run_tui(db: JournalDB | None = None, stale_days: int = 30, initial_tab: str = "heavy") -> None:
    journal = db or JournalDB()
    tab_keys = [t[0] for t in TABS]
    tab_idx = tab_keys.index(initial_tab) if initial_tab in tab_keys else 0

    def _main(stdscr: Any) -> None:
        nonlocal tab_idx
        curses.curs_set(0)
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_YELLOW, -1)  # stale/warn
        curses.init_pair(2, curses.COLOR_GREEN, -1)   # active
        curses.init_pair(3, curses.COLOR_CYAN, -1)    # pinned/accent
        curses.init_pair(4, curses.COLOR_RED, -1)     # marked

        sort_idx = 0
        query = ""
        cursor = 0
        scroll = 0
        marked: set[str] = set()
        flash_msg = ""

        records, meta = build_report(db=journal, stale_days=stale_days, include_binaries=True)

        def reload_data() -> None:
            nonlocal records, meta
            records, meta = build_report(db=journal, stale_days=stale_days, include_binaries=True)

        while True:
            tab_key = TABS[tab_idx][0]
            sort_key, sort_label = SORTS[sort_idx]
            visible = _sort_records(_filter_records(records, tab_key, query), sort_key)

            if not visible:
                cursor = 0
                scroll = 0
            else:
                cursor = max(0, min(len(visible) - 1, cursor))

            stdscr.erase()
            h, w = stdscr.getmaxyx()
            if h < 12 or w < 50:
                stdscr.addstr(0, 0, "Terminal too small for pkg-journal TUI")
                stdscr.refresh()
                if stdscr.getch() in (ord("q"), 27):
                    return
                continue

            # Header line
            active_n = sum(1 for r in records if r.status == "active")
            stale_n = sum(1 for r in records if r.status == "stale")
            unseen_n = sum(1 for r in records if r.status == "unseen")
            pinned_n = sum(1 for r in records if r.pinned)
            tdays = int(meta.get("trackingDays", 0))
            header = (
                f" pkg-journal · tracking {tdays}d · {len(records)} explicit · "
                f"{active_n} active · {stale_n} stale · {unseen_n} unseen · {pinned_n} pinned"
            )
            stdscr.addstr(0, 0, _truncate(header, w - 1).ljust(w - 1), curses.A_REVERSE)

            # Tabs + sort + search bar
            col = 1
            for idx, (_k, label) in enumerate(TABS):
                attr = curses.A_BOLD | curses.A_UNDERLINE if idx == tab_idx else curses.A_DIM
                if col + len(label) + 2 < w:
                    stdscr.addstr(1, col, label, attr)
                    col += len(label) + 2
            right_info = f"Sort: {sort_label}"
            if query:
                right_info = f"/{query}  |  " + right_info
            if marked:
                right_info = f"Marked: {len(marked)}  |  " + right_info
            if len(right_info) + 2 < w - col:
                stdscr.addstr(1, w - len(right_info) - 1, right_info, curses.color_pair(3))

            # Table header
            detail_h = 7
            table_top = 3
            table_h = max(3, h - table_top - detail_h - 2)

            if cursor < scroll:
                scroll = cursor
            elif cursor >= scroll + table_h:
                scroll = cursor - table_h + 1

            pkg_col = max(18, w - 58)
            col_hdr = (
                f" {'F':2} {'PACKAGE':<{pkg_col}} {'STATUS':<7} {'LAST USED':>10} "
                f"{'RUNS':>5} {'SIZE':>10} {'UPD90':>5} {'CHURN90':>10}"
            )
            stdscr.addstr(2, 0, _truncate(col_hdr, w - 1), curses.A_BOLD)

            # Rows
            for row_i in range(table_h):
                idx = scroll + row_i
                y = table_top + row_i
                if idx >= len(visible):
                    break
                r = visible[idx]
                flags = ("*" if r.name in marked else " ") + ("P" if r.pinned else " ")
                last_used = format_age(r.last_seen, now=meta["now"], empty="unseen")
                size_s = format_bytes(r.installed_size)
                churn_s = format_bytes(r.churn_bytes_90d) if r.churn_bytes_90d else "-"
                line = (
                    f" {flags:2} {_truncate(r.name, pkg_col):<{pkg_col}} "
                    f"{r.status:<7} {last_used:>10} {r.run_count:>5} "
                    f"{size_s:>10} {r.upgrades_90d:>5} {churn_s:>10}"
                )
                line = _truncate(line, w - 1)
                if idx == cursor:
                    attr = curses.A_REVERSE
                elif r.name in marked:
                    attr = curses.color_pair(4) | curses.A_BOLD
                elif r.status == "active":
                    attr = curses.color_pair(2)
                elif r.status == "stale":
                    attr = curses.color_pair(1)
                elif r.pinned:
                    attr = curses.color_pair(3)
                else:
                    attr = curses.A_NORMAL
                stdscr.addstr(y, 0, line.ljust(w - 1) if idx == cursor else line, attr)

            # Detail panel separator + info
            sep_y = table_top + table_h
            stdscr.hline(sep_y, 0, curses.ACS_HLINE, w - 1)

            if visible:
                sel = visible[cursor]
                d1 = f" {sel.name} {sel.version} — {sel.description}"
                d2 = (
                    f" Installed: {format_date(sel.install_date)} · Size: {format_bytes(sel.installed_size)} · "
                    f"Upgrades: {sel.upgrades_30d} (30d) / {sel.upgrades_90d} (90d) / {sel.upgrades_total} (all) · "
                    f"Last upd: {format_age(sel.last_upgraded, now=meta['now'], empty='never')}"
                )
                src = f" via {sel.last_source}" if sel.last_source else ""
                bused = f" ({sel.last_binary})" if sel.last_binary else ""
                d3 = (
                    f" Usage: last {format_age(sel.last_seen, now=meta['now'], empty='never')}{bused}{src} · "
                    f"Runs: {sel.run_count} · 90d churn: {format_bytes(sel.churn_bytes_90d)}"
                )
                bins_txt = ", ".join(sel.binaries[:8]) + ("…" if len(sel.binaries) > 8 else "") if sel.binaries else "none in /usr/bin"
                d4 = f" Binaries: {bins_txt}"
                req_txt = ", ".join(sel.required_by[:6]) if sel.required_by else "none"
                opt_txt = ", ".join(sel.optional_for[:6]) if sel.optional_for else "none"
                d5 = f" Required by: {req_txt} · Optional for: {opt_txt}"
                if sel.pinned and sel.pin_reason:
                    d5 += f" · Pinned: {sel.pin_reason}"
                stdscr.addstr(sep_y + 1, 0, _truncate(d1, w - 1), curses.A_BOLD)
                stdscr.addstr(sep_y + 2, 0, _truncate(d2, w - 1))
                stdscr.addstr(sep_y + 3, 0, _truncate(d3, w - 1))
                stdscr.addstr(sep_y + 4, 0, _truncate(d4, w - 1), curses.A_DIM)
                stdscr.addstr(sep_y + 5, 0, _truncate(d5, w - 1), curses.A_DIM)
            else:
                stdscr.addstr(sep_y + 2, 2, "No packages match this view/filter.", curses.A_DIM)

            # Footer keybindings / flash message
            footer = (
                flash_msg
                if flash_msg
                else " 1-5:tabs  s:sort  /:search  p:pin  m:mark  c:pacman cmd  r:refresh  q:quit"
            )
            stdscr.addstr(h - 1, 0, _truncate(footer, w - 1).ljust(w - 1), curses.A_REVERSE)
            flash_msg = ""
            stdscr.refresh()

            ch = stdscr.getch()
            if ch in (ord("q"), 27):
                if query and ch == 27:
                    query = ""
                    cursor = 0
                else:
                    return
            elif ch in (curses.KEY_DOWN, ord("j")):
                if visible:
                    cursor = min(len(visible) - 1, cursor + 1)
            elif ch in (curses.KEY_UP, ord("k")):
                cursor = max(0, cursor - 1)
            elif ch in (curses.KEY_NPAGE, 4):  # PgDn / Ctrl-D
                if visible:
                    cursor = min(len(visible) - 1, cursor + max(1, table_h // 2))
            elif ch in (curses.KEY_PPAGE, 21):  # PgUp / Ctrl-U
                cursor = max(0, cursor - max(1, table_h // 2))
            elif ch == ord("g"):
                cursor = 0
            elif ch == ord("G"):
                if visible:
                    cursor = len(visible) - 1
            elif ch in (ord("1"), ord("2"), ord("3"), ord("4"), ord("5")):
                tab_idx = ch - ord("1")
                cursor = 0
                scroll = 0
            elif ch == ord("s"):
                sort_idx = (sort_idx + 1) % len(SORTS)
                cursor = 0
                scroll = 0
            elif ch == ord("/"):
                entered = _prompt_string(stdscr, "Search: ", query)
                if entered is not None:
                    query = entered
                    cursor = 0
                    scroll = 0
            elif ch == ord("p") and visible:
                sel = visible[cursor]
                if sel.pinned:
                    journal.unpin(sel.name)
                    flash_msg = f" Unpinned {sel.name}"
                else:
                    journal.pin(sel.name, "pinned in TUI")
                    flash_msg = f" Pinned {sel.name} (excluded from stale warnings)"
                reload_data()
            elif ch == ord("m") and visible:
                sel = visible[cursor]
                if sel.name in marked:
                    marked.remove(sel.name)
                else:
                    marked.add(sel.name)
            elif ch == ord("c") and visible:
                targets = sorted(marked) if marked else [visible[cursor].name]
                flash_msg = " " + _show_command_modal(stdscr, targets)
            elif ch == ord("r"):
                reload_data()
                flash_msg = " Refreshed package usage and pacman data"

    curses.wrapper(_main)
