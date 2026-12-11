"""CLI entrypoint for pkg-journal."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from typing import Any

from . import __version__
from .db import JournalDB, default_spool_path
from .report import (
    PackageRecord,
    build_report,
    format_age,
    format_bytes,
    format_date,
    summarize_for_plugin,
)
from .tracker import UsageTracker
from .tui import run_tui

BASH_HOOK_SNIPPET = r'''# pkg-journal bash usage hook (zero-fork, writes to XDG_RUNTIME_DIR spool)
__pkg_journal_last_hist=""
__pkg_journal_hook() {
  local entry num cmd spool
  entry=$(builtin history 1 2>/dev/null) || return 0
  [[ -z $entry ]] && return 0
  entry="${entry#"${entry%%[![:space:]]*}"}"
  num="${entry%%[[:space:]]*}"
  [[ $num == "$__pkg_journal_last_hist" ]] && return 0
  __pkg_journal_last_hist="$num"
  cmd="${entry#"$num"}"
  cmd="${cmd#"${cmd%%[![:space:]]*}"}"
  [[ -z $cmd ]] && return 0
  spool="${XDG_RUNTIME_DIR:-/tmp}/pkg-journal.spool"
  printf '%s\t%s\n' "${EPOCHSECONDS:-$(date +%s)}" "$cmd" >> "$spool" 2>/dev/null || true
}
if [[ ";${PROMPT_COMMAND:-};" != *";__pkg_journal_hook;"* ]]; then
  if declare -p PROMPT_COMMAND 2>/dev/null | grep -q 'declare -a'; then
    PROMPT_COMMAND+=(__pkg_journal_hook)
  else
    PROMPT_COMMAND="__pkg_journal_hook${PROMPT_COMMAND:+;$PROMPT_COMMAND}"
  fi
fi
'''


def _print_table(records: list[PackageRecord], now: int) -> None:
    if not records:
        print("No matching packages.")
        return
    name_w = min(36, max(12, max(len(r.name) for r in records)))
    hdr = (
        f"{'PACKAGE':<{name_w}}  {'STATUS':<7}  {'LAST USED':>10}  "
        f"{'RUNS':>5}  {'SIZE':>10}  {'UPD90':>5}  {'CHURN90':>10}"
    )
    print(hdr)
    print("-" * len(hdr))
    for r in records:
        last_used = format_age(r.last_seen, now=now, empty="unseen")
        size_s = format_bytes(r.installed_size)
        churn_s = format_bytes(r.churn_bytes_90d) if r.churn_bytes_90d else "-"
        name = r.name if len(r.name) <= name_w else r.name[: name_w - 1] + "…"
        print(
            f"{name:<{name_w}}  {r.status:<7}  {last_used:>10}  "
            f"{r.run_count:>5}  {size_s:>10}  {r.upgrades_90d:>5}  {churn_s:>10}"
        )


def _cmd_summary(args: argparse.Namespace) -> int:
    data = summarize_for_plugin(
        stale_days=args.stale_days,
        min_size_mb=args.min_size_mb,
        limit=args.limit,
    )
    if args.json:
        print(json.dumps(data))
        return 0

    print(
        f"pkg-journal — tracking {data['trackingDays']}d · {data['totalApps']} apps ({data['totalExplicit']} explicit)"
    )
    print(
        f"  active: {data['activeCount']}  stale (>{data['staleDays']}d): {data['staleCount']} ({data['staleSizeText']})  "
        f"unseen: {data['unseenCount']} ({data['unseenHeavyCount']} >= {args.min_size_mb} MiB, {data['unseenHeavySizeText']})  "
        f"pinned: {data['pinnedCount']}"
    )
    if data["items"]:
        print("\nTop review candidates (by size + 90d update churn):")
        for item in data["items"]:
            upd = f"{item['upgrades90d']} upd/90d" if item["upgrades90d"] else "no recent upd"
            print(
                f"  - {item['name']:<28} {item['sizeText']:>10}  {upd:<14}  last: {item['lastSeenText']}"
            )
    return 0


def _cmd_stale(args: argparse.Namespace) -> int:
    records, meta = build_report(stale_days=args.days)
    if not args.include_system:
        records = [r for r in records if r.is_app]
    min_bytes = args.min_size_mb * 1024 * 1024
    allowed = {"stale", "unseen"} if args.include_unseen else {"stale"}
    filtered = [
        r
        for r in records
        if r.status in allowed and r.installed_size >= min_bytes
    ]
    if not filtered and not args.include_unseen and meta["trackingDays"] < args.days:
        # Early in journal lifetime, also show unseen packages when user asks for stale.
        filtered = [
            r
            for r in records
            if r.status == "unseen" and r.installed_size >= min_bytes
        ]
        if not args.json:
            print(
                f"(Tracking for {int(meta['trackingDays'])}d < {args.days}d stale threshold — "
                "showing unseen packages sorted by churn)\n"
            )
    filtered.sort(key=lambda r: (r.churn_score, r.installed_size), reverse=True)
    if args.limit > 0:
        filtered = filtered[: args.limit]
    if args.json:
        print(json.dumps([r.to_dict() for r in filtered], indent=2))
        return 0
    _print_table(filtered, meta["now"])
    return 0


def _cmd_heavy(args: argparse.Namespace) -> int:
    records, meta = build_report(stale_days=args.days)
    filtered = [r for r in records if not r.pinned and (args.include_system or r.is_app)]
    if args.unseen_only:
        filtered = [r for r in filtered if r.status in ("stale", "unseen")]
    filtered.sort(key=lambda r: (r.churn_bytes_90d, r.churn_score, r.installed_size), reverse=True)
    if args.limit > 0:
        filtered = filtered[: args.limit]
    if args.json:
        print(json.dumps([r.to_dict() for r in filtered], indent=2))
        return 0
    _print_table(filtered, meta["now"])
    return 0


def _cmd_active(args: argparse.Namespace) -> int:
    records, meta = build_report(stale_days=args.days)
    filtered = [r for r in records if r.last_seen is not None]
    filtered.sort(key=lambda r: (r.last_seen or 0, r.run_count), reverse=True)
    if args.limit > 0:
        filtered = filtered[: args.limit]
    if args.json:
        print(json.dumps([r.to_dict() for r in filtered], indent=2))
        return 0
    _print_table(filtered, meta["now"])
    return 0


def _cmd_info(args: argparse.Namespace) -> int:
    records, meta = build_report(stale_days=args.days, include_binaries=True)
    match = next((r for r in records if r.name == args.package), None)
    if match is None:
        print(f"Package '{args.package}' is not in explicitly installed packages (pacman -Qe).", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(match.to_dict(), indent=2))
        return 0
    print(f"Package:      {match.name} {match.version}")
    print(f"Description:  {match.description}")
    print(f"Status:       {match.status}" + (f" ({match.pin_reason})" if match.pin_reason else ""))
    print(f"Size:         {format_bytes(match.installed_size)}")
    print(f"Installed:    {format_date(match.install_date)}")
    print(
        f"Upgrades:     {match.upgrades_30d} (30d) / {match.upgrades_90d} (90d) / "
        f"{match.upgrades_total} (total), last {format_age(match.last_upgraded, now=meta['now'])}"
    )
    print(f"90d churn:    {format_bytes(match.churn_bytes_90d)} (score {match.churn_score})")
    print(
        f"Last used:    {format_age(match.last_seen, now=meta['now'], empty='never')} "
        f"(runs: {match.run_count}"
        + (f", last: {match.last_binary} via {match.last_source}" if match.last_binary else "")
        + ")"
    )
    print(f"Binaries:     {', '.join(match.binaries) if match.binaries else 'none in /usr/bin'}")
    print(f"Required by:  {', '.join(match.required_by) if match.required_by else 'none'}")
    print(f"Optional for: {', '.join(match.optional_for) if match.optional_for else 'none'}")
    return 0


def _cmd_pin(args: argparse.Namespace) -> int:
    db = JournalDB()
    reason = " ".join(args.reason).strip()
    db.pin(args.package, reason)
    print(f"Pinned {args.package}" + (f" ({reason})" if reason else ""))
    return 0


def _cmd_unpin(args: argparse.Namespace) -> int:
    db = JournalDB()
    if db.unpin(args.package):
        print(f"Unpinned {args.package}")
        return 0
    print(f"{args.package} was not pinned.")
    return 1


def _cmd_pinned(_args: argparse.Namespace) -> int:
    db = JournalDB()
    pins = db.all_pinned()
    if not pins:
        print("No pinned packages.")
        return 0
    for pkg, info in sorted(pins.items()):
        reason = f" — {info['reason']}" if info["reason"] else ""
        print(f"{pkg}{reason}")
    return 0


def _cmd_status(_args: argparse.Namespace) -> int:
    db = JournalDB()
    usage = db.all_usage()
    pins = db.all_pinned()
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "is-active", "pkg-journald.service"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        svc_state = proc.stdout.strip() or "inactive"
    except (OSError, subprocess.SubprocessError):
        svc_state = "unknown"

    print(f"pkg-journal {__version__}")
    print(f"  daemon:         {svc_state} (pkg-journald.service)")
    print(f"  database:       {db.path}")
    print(f"  spool:          {default_spool_path()}")
    print(f"  tracking since: {format_date(db.tracking_since())} ({format_age(db.tracking_since())})")
    print(f"  observed pkgs:  {len(usage)}")
    print(f"  pinned pkgs:    {len(pins)}")
    return 0


def _cmd_scan_now(_args: argparse.Namespace) -> int:
    tracker = UsageTracker()
    spool_n = tracker.drain_spool()
    proc_n = tracker.scan_proc()
    print(f"Scanned spool ({spool_n} events) and /proc ({proc_n} events).")
    return 0


def _cmd_daemon(args: argparse.Namespace) -> int:
    tracker = UsageTracker(
        proc_interval=args.proc_interval,
        spool_interval=args.spool_interval,
    )
    tracker.run_forever()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pkg-journal",
        description="Track Arch/Omarchy package usage and update churn to spot unused packages.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_tui = sub.add_parser("tui", help="Launch interactive TUI browser")
    p_tui.add_argument("--stale-days", type=int, default=30)
    p_tui.add_argument("--tab", choices=["stale", "heavy", "all", "active", "pinned"], default="heavy")
    p_tui.set_defaults(func=lambda a: (run_tui(stale_days=a.stale_days, initial_tab=a.tab), 0)[1])

    p_sum = sub.add_parser("summary", help="Print journal summary (or JSON for the Omarchy widget)")
    p_sum.add_argument("--json", action="store_true")
    p_sum.add_argument("--stale-days", type=int, default=30)
    p_sum.add_argument("--min-size-mb", type=int, default=10)
    p_sum.add_argument("--limit", type=int, default=8)
    p_sum.set_defaults(func=_cmd_summary)

    p_stale = sub.add_parser("stale", help="List stale / unseen apps")
    p_stale.add_argument("--days", type=int, default=30)
    p_stale.add_argument("--min-size-mb", type=int, default=0)
    p_stale.add_argument("--include-unseen", action="store_true")
    p_stale.add_argument("--include-system", action="store_true", help="Include kernel/library/meta packages")
    p_stale.add_argument("--limit", type=int, default=30)
    p_stale.add_argument("--json", action="store_true")
    p_stale.set_defaults(func=_cmd_stale)

    p_heavy = sub.add_parser("heavy", help="List apps ranked by 90-day update churn")
    p_heavy.add_argument("--days", type=int, default=30)
    p_heavy.add_argument("--limit", type=int, default=25)
    p_heavy.add_argument("--unseen-only", action="store_true")
    p_heavy.add_argument("--include-system", action="store_true", help="Include kernel/library/meta packages")
    p_heavy.add_argument("--json", action="store_true")
    p_heavy.set_defaults(func=_cmd_heavy)

    p_act = sub.add_parser("active", help="List recently observed packages")
    p_act.add_argument("--days", type=int, default=30)
    p_act.add_argument("--limit", type=int, default=30)
    p_act.add_argument("--json", action="store_true")
    p_act.set_defaults(func=_cmd_active)

    p_info = sub.add_parser("info", help="Show detailed usage & churn info for one package")
    p_info.add_argument("package")
    p_info.add_argument("--days", type=int, default=30)
    p_info.add_argument("--json", action="store_true")
    p_info.set_defaults(func=_cmd_info)

    p_pin = sub.add_parser("pin", help="Pin a package so it is excluded from stale warnings")
    p_pin.add_argument("package")
    p_pin.add_argument("reason", nargs="*")
    p_pin.set_defaults(func=_cmd_pin)

    p_unpin = sub.add_parser("unpin", help="Remove a pin from a package")
    p_unpin.add_argument("package")
    p_unpin.set_defaults(func=_cmd_unpin)

    p_pinned = sub.add_parser("pinned", help="List pinned packages")
    p_pinned.set_defaults(func=_cmd_pinned)

    p_status = sub.add_parser("status", help="Show daemon and database status")
    p_status.set_defaults(func=_cmd_status)

    p_scan = sub.add_parser("scan-now", help="Immediately drain shell spool and sweep /proc")
    p_scan.set_defaults(func=_cmd_scan_now)

    p_daemon = sub.add_parser("daemon", help="Run the background usage tracker daemon")
    p_daemon.add_argument("--proc-interval", type=float, default=30.0)
    p_daemon.add_argument("--spool-interval", type=float, default=3.0)
    p_daemon.set_defaults(func=_cmd_daemon)

    p_hook = sub.add_parser("bash-hook", help="Print the zero-fork bash PROMPT_COMMAND hook")
    p_hook.set_defaults(func=lambda _a: (print(BASH_HOOK_SNIPPET, end=""), 0)[1])

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        if sys.stdout.isatty() and sys.stdin.isatty():
            run_tui()
            return 0
        args = parser.parse_args(["summary"])
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
