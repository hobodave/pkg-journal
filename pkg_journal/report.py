"""Reporting, scoring, and JSON summary generation for pkg-journal."""

from __future__ import annotations

import math
import subprocess
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from .db import JournalDB
from .pacman import (
    ChurnStats,
    PackageMeta,
    build_ownership_index,
    load_explicit_packages,
    parse_pacman_log,
)


@dataclass
class PackageRecord:
    name: str
    version: str
    description: str
    installed_size: int
    install_date: int | None
    groups: list[str]
    required_by: list[str]
    optional_for: list[str]
    binaries: list[str]
    is_app: bool
    first_seen: int | None
    last_seen: int | None
    run_count: int
    last_binary: str
    last_source: str
    upgrades_total: int
    upgrades_30d: int
    upgrades_90d: int
    last_upgraded: int | None
    pinned: bool
    pin_reason: str
    status: str  # "active", "stale", "unseen", "pinned"
    days_since_use: int | None
    churn_bytes_90d: int
    churn_score: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def format_bytes(num_bytes: int) -> str:
    value = float(max(0, num_bytes))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024.0 or unit == "TiB":
            if unit in ("B", "KiB"):
                return f"{int(round(value))} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{int(num_bytes)} B"


def format_age(ts: int | None, now: int | None = None, empty: str = "never") -> str:
    if not ts:
        return empty
    now_ts = int(now if now is not None else time.time())
    delta = max(0, now_ts - ts)
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    days = delta // 86400
    if days < 60:
        return f"{days}d ago"
    months = days // 30
    if months < 24:
        return f"{months}mo ago"
    return f"{days // 365}y ago"


def format_date(ts: int | None) -> str:
    if not ts:
        return "unknown"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def build_report(
    db: JournalDB | None = None,
    stale_days: int = 30,
    include_binaries: bool = False,
    now: int | None = None,
) -> tuple[list[PackageRecord], dict[str, Any]]:
    """Combine pacman metadata, upgrade churn, and SQLite usage records."""
    journal = db or JournalDB()
    now_ts = int(now if now is not None else time.time())
    tracking_since = journal.tracking_since()
    tracking_days = max(0.0, (now_ts - tracking_since) / 86400.0)

    explicit = load_explicit_packages()
    usage_map = journal.all_usage()
    pinned_map = journal.all_pinned()
    churn_map = parse_pacman_log(now=now_ts)
    index = build_ownership_index(explicit.keys()) if explicit else None
    bin_map = index.pkg_binaries if index else {}
    app_set = index.app_packages if index else set()

    records: list[PackageRecord] = []
    for name, meta in sorted(explicit.items()):
        usage = usage_map.get(name)
        pin = pinned_map.get(name)
        churn = churn_map.get(name, ChurnStats())

        first_seen = int(usage["first_seen"]) if usage else None
        last_seen = int(usage["last_seen"]) if usage else None
        run_count = int(usage["run_count"]) if usage else 0
        last_binary = str(usage["last_binary"]) if usage else ""
        last_source = str(usage["last_source"]) if usage else ""
        is_pinned = pin is not None
        pin_reason = str(pin["reason"]) if pin else ""

        days_since_use: int | None = None
        if last_seen is not None:
            days_since_use = max(0, (now_ts - last_seen) // 86400)

        if is_pinned:
            status = "pinned"
        elif last_seen is None:
            status = "unseen"
        elif days_since_use is not None and days_since_use >= stale_days:
            status = "stale"
        else:
            status = "active"

        # Churn bytes in last 90 days approximates repeated download/unpack cost.
        churn_bytes_90d = meta.installed_size * churn.upgrades_90d
        # Score emphasizes packages that are large, update often, and haven't been used.
        size_mb = meta.installed_size / (1024.0**2)
        idle_weight = 1.0
        if status == "unseen":
            idle_weight = 2.0
        elif status == "stale":
            idle_weight = 2.5
        elif status == "pinned":
            idle_weight = 0.25
        elif days_since_use is not None:
            idle_weight = 0.5 + min(1.5, days_since_use / max(1, stale_days))

        churn_score = round(size_mb * (1.0 + churn.upgrades_90d * 1.5) * idle_weight, 1)

        records.append(
            PackageRecord(
                name=name,
                version=meta.version,
                description=meta.description,
                installed_size=meta.installed_size,
                install_date=meta.install_date,
                groups=meta.groups,
                required_by=meta.required_by,
                optional_for=meta.optional_for,
                binaries=bin_map.get(name, []),
                is_app=name in app_set,
                first_seen=first_seen,
                last_seen=last_seen,
                run_count=run_count,
                last_binary=last_binary,
                last_source=last_source,
                upgrades_total=churn.upgrades_total,
                upgrades_30d=churn.upgrades_30d,
                upgrades_90d=churn.upgrades_90d,
                last_upgraded=churn.last_upgraded,
                pinned=is_pinned,
                pin_reason=pin_reason,
                status=status,
                days_since_use=days_since_use,
                churn_bytes_90d=churn_bytes_90d,
                churn_score=churn_score,
            )
        )

    meta_info = {
        "now": now_ts,
        "trackingSince": tracking_since,
        "trackingDays": round(tracking_days, 2),
        "staleDays": stale_days,
        "totalExplicit": len(records),
    }
    return records, meta_info


def _is_daemon_active() -> bool:
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "is-active", "--quiet", "pkg-journald.service"],
            timeout=2,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def summarize_for_plugin(
    db: JournalDB | None = None,
    stale_days: int = 30,
    min_size_mb: int = 10,
    limit: int = 8,
    now: int | None = None,
) -> dict[str, Any]:
    """Produce a compact, bounded JSON payload for the Omarchy bar widget."""
    records, meta = build_report(db=db, stale_days=stale_days, include_binaries=True, now=now)
    min_bytes = max(0, min_size_mb) * 1024 * 1024
    limit = max(1, min(20, limit))

    app_records = [r for r in records if r.is_app]
    stale_recs = [r for r in app_records if r.status == "stale"]
    unseen_recs = [r for r in app_records if r.status == "unseen"]
    active_recs = [r for r in app_records if r.status == "active"]
    pinned_recs = [r for r in records if r.status == "pinned"]

    # Candidates to surface in the popup: unpinned runnable apps that are stale or
    # unseen (with significant size or recent upgrade churn), sorted by churn_score.
    candidates = [
        r
        for r in app_records
        if not r.pinned
        and r.status in ("stale", "unseen")
        and (r.installed_size >= min_bytes or r.upgrades_90d >= 2)
    ]
    candidates.sort(key=lambda r: (r.status == "stale", r.churn_score, r.installed_size), reverse=True)

    dusty_bytes = sum(r.installed_size for r in stale_recs)
    unseen_heavy_recs = [r for r in unseen_recs if r.installed_size >= min_bytes]
    unseen_heavy_bytes = sum(r.installed_size for r in unseen_heavy_recs)
    churn_90d_bytes = sum(r.churn_bytes_90d for r in candidates)

    items = []
    for r in candidates[:limit]:
        items.append(
            {
                "name": r.name[:80],
                "status": r.status,
                "sizeBytes": r.installed_size,
                "sizeText": format_bytes(r.installed_size),
                "upgrades90d": r.upgrades_90d,
                "upgrades30d": r.upgrades_30d,
                "lastSeen": r.last_seen,
                "lastSeenText": format_age(r.last_seen, now=meta["now"], empty="unseen"),
                "churnBytes90d": r.churn_bytes_90d,
                "churnText90d": format_bytes(r.churn_bytes_90d),
                "runCount": r.run_count,
            }
        )

    tracking_days = float(meta["trackingDays"])
    mature = tracking_days >= stale_days

    return {
        "now": meta["now"],
        "daemonActive": _is_daemon_active(),
        "trackingSince": meta["trackingSince"],
        "trackingDays": int(math.floor(tracking_days)),
        "staleDays": stale_days,
        "mature": mature,
        "totalExplicit": len(records),
        "totalApps": len(app_records),
        "activeCount": len(active_recs),
        "staleCount": len(stale_recs),
        "unseenCount": len(unseen_recs),
        "unseenHeavyCount": len(unseen_heavy_recs),
        "pinnedCount": len(pinned_recs),
        "staleBytes": dusty_bytes,
        "staleSizeText": format_bytes(dusty_bytes),
        "unseenHeavyBytes": unseen_heavy_bytes,
        "unseenHeavySizeText": format_bytes(unseen_heavy_bytes),
        "candidateChurnBytes90d": churn_90d_bytes,
        "candidateChurnSizeText": format_bytes(churn_90d_bytes),
        "items": items,
    }
