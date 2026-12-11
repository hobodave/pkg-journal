"""Pacman metadata, file-ownership index, and upgrade-churn log parser."""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable

SIZE_UNITS = {
    "B": 1,
    "KiB": 1024,
    "MiB": 1024**2,
    "GiB": 1024**3,
    "TiB": 1024**4,
}

PACMAN_LOG_RE = re.compile(
    r"^\[(?P<ts>[^\]]+)\]\s+\[ALPM\]\s+(?P<action>installed|upgraded|removed)\s+(?P<pkg>[^\s]+)\s+"
)

BIN_DIRS = ("/usr/bin/", "/usr/sbin/", "/usr/local/bin/", "/bin/", "/sbin/")


@dataclass
class PackageMeta:
    name: str
    version: str = ""
    description: str = ""
    installed_size: int = 0
    install_date: int | None = None
    groups: list[str] = field(default_factory=list)
    required_by: list[str] = field(default_factory=list)
    optional_for: list[str] = field(default_factory=list)
    binaries: list[str] = field(default_factory=list)


@dataclass
class ChurnStats:
    upgrades_total: int = 0
    upgrades_30d: int = 0
    upgrades_90d: int = 0
    last_upgraded: int | None = None
    first_installed: int | None = None


@dataclass
class OwnershipIndex:
    exact_paths: dict[str, str] = field(default_factory=dict)
    bin_names: dict[str, str] = field(default_factory=dict)
    dir_prefixes: list[tuple[str, str]] = field(default_factory=list)
    wm_classes: dict[str, str] = field(default_factory=dict)
    pkg_binaries: dict[str, list[str]] = field(default_factory=dict)
    app_packages: set[str] = field(default_factory=set)

    def resolve_path(self, path: str) -> str | None:
        if not path:
            return None
        candidates = [path]
        try:
            real = os.path.realpath(path)
            if real and real != path:
                candidates.append(real)
        except OSError:
            pass
        for cand in candidates:
            pkg = self.exact_paths.get(cand)
            if pkg:
                return pkg
            for prefix, owner in self.dir_prefixes:
                if cand.startswith(prefix):
                    return owner
        return None

    def resolve_command(self, cmd: str) -> str | None:
        if not cmd:
            return None
        if "/" in cmd:
            pkg = self.resolve_path(cmd)
            if pkg:
                return pkg
            cmd = os.path.basename(cmd)
        pkg = self.bin_names.get(cmd)
        if pkg:
            return pkg
        for d in ("/usr/bin", "/usr/local/bin"):
            candidate = os.path.join(d, cmd)
            if os.path.lexists(candidate):
                pkg = self.resolve_path(candidate)
                if pkg:
                    return pkg
        return None

    def resolve_wm_class(self, wm_class: str) -> str | None:
        if not wm_class:
            return None
        key = wm_class.strip().lower()
        if key in self.wm_classes:
            return self.wm_classes[key]
        if key in self.bin_names:
            return self.bin_names[key]
        return None


def _c_env() -> dict[str, str]:
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    return env


def parse_size_bytes(raw: str) -> int:
    parts = raw.strip().split()
    if len(parts) != 2:
        return 0
    try:
        val = float(parts[0])
    except ValueError:
        return 0
    unit = SIZE_UNITS.get(parts[1], 1)
    return int(val * unit)


def parse_pacman_date(raw: str) -> int | None:
    text = raw.strip()
    if not text:
        return None
    for fmt in ("%a %b %d %H:%M:%S %Y", "%a %d %b %Y %I:%M:%S %p %Z"):
        try:
            dt = datetime.strptime(text, fmt)
            return int(dt.timestamp())
        except ValueError:
            continue
    return None


def _parse_list_field(raw: str) -> list[str]:
    text = raw.strip()
    if not text or text == "None":
        return []
    return [tok for tok in text.split() if tok and tok != "None"]


def load_explicit_packages() -> dict[str, PackageMeta]:
    """Load metadata for all explicitly installed packages via `pacman -Qei`."""
    try:
        proc = subprocess.run(
            ["pacman", "-Qei"],
            capture_output=True,
            text=True,
            env=_c_env(),
            check=True,
            timeout=15,
        )
    except (subprocess.SubprocessError, FileNotFoundError):
        return {}

    packages: dict[str, PackageMeta] = {}
    current: dict[str, str] = {}
    last_key: str | None = None

    def flush() -> None:
        if "Name" not in current:
            return
        name = current["Name"].strip()
        if not name:
            return
        packages[name] = PackageMeta(
            name=name,
            version=current.get("Version", "").strip(),
            description=current.get("Description", "").strip(),
            installed_size=parse_size_bytes(current.get("Installed Size", "")),
            install_date=parse_pacman_date(current.get("Install Date", "")),
            groups=_parse_list_field(current.get("Groups", "")),
            required_by=_parse_list_field(current.get("Required By", "")),
            optional_for=_parse_list_field(current.get("Optional For", "")),
        )

    for line in proc.stdout.splitlines():
        if not line.strip():
            flush()
            current = {}
            last_key = None
            continue
        if line[0].isspace() and last_key:
            current[last_key] = current.get(last_key, "") + " " + line.strip()
            continue
        if ":" in line:
            key, val = line.split(":", 1)
            key = key.strip()
            current[key] = val.strip()
            last_key = key
    flush()
    return packages


def _extract_desktop_wm_hints(desktop_path: str) -> tuple[list[str], list[str]]:
    wm_classes: list[str] = []
    exec_bins: list[str] = []
    try:
        with open(desktop_path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("StartupWMClass="):
                    val = line.split("=", 1)[1].strip()
                    if val:
                        wm_classes.append(val.lower())
                elif line.startswith("Exec="):
                    val = line.split("=", 1)[1].strip()
                    if val:
                        first = val.split()[0].strip('"\'')
                        if first:
                            exec_bins.append(os.path.basename(first).lower())
    except OSError:
        pass
    return wm_classes, exec_bins


def build_ownership_index(explicit_names: Iterable[str]) -> OwnershipIndex:
    """Build fast binary, directory, and WM_CLASS lookup maps for explicit packages."""
    names = sorted(set(explicit_names))
    index = OwnershipIndex()
    if not names:
        return index

    try:
        proc = subprocess.run(
            ["pacman", "-Ql", *names],
            capture_output=True,
            text=True,
            env=_c_env(),
            check=False,
            timeout=20,
        )
    except (subprocess.SubprocessError, FileNotFoundError):
        return index

    prefix_owners: dict[str, set[str]] = defaultdict(set)
    pkg_bins: dict[str, set[str]] = defaultdict(set)
    app_pkgs: set[str] = set()

    for line in proc.stdout.splitlines():
        if " " not in line:
            continue
        pkg, path = line.split(" ", 1)
        if not path or path.endswith("/"):
            continue

        # Record executables in standard bin dirs and resolve symlinks.
        if path.startswith(BIN_DIRS):
            bname = os.path.basename(path)
            if bname:
                index.exact_paths[path] = pkg
                index.bin_names.setdefault(bname, pkg)
                pkg_bins[pkg].add(bname)
                if not pkg.endswith("-debug"):
                    app_pkgs.add(pkg)
                try:
                    real = os.path.realpath(path)
                    if real and real != path:
                        index.exact_paths.setdefault(real, pkg)
                except OSError:
                    pass
            continue

        # Track /opt/<app>/ and /usr/lib/<pkg>/ exclusive subtrees (Electron, Node, Python apps).
        if path.startswith("/opt/"):
            parts = path.split("/")
            if len(parts) >= 4:
                prefix = f"/opt/{parts[2]}/"
                prefix_owners[prefix].add(pkg)
                index.exact_paths[path] = pkg
                if not pkg.endswith("-debug"):
                    app_pkgs.add(pkg)
        elif path.startswith("/usr/lib/"):
            parts = path.split("/")
            if len(parts) >= 5 and parts[3] not in (
                "node_modules",
                "python3.14",
                "python3.13",
                "python3.12",
                "systemd",
                "udev",
                "tmpfiles.d",
                "sysusers.d",
            ):
                prefix = f"/usr/lib/{parts[3]}/"
                prefix_owners[prefix].add(pkg)
                if "/bin/" in path or path.endswith((".js", ".mjs", ".cjs", ".py", ".sh")):
                    index.exact_paths[path] = pkg
        elif path.startswith("/usr/share/applications/") and path.endswith(".desktop"):
            stem = Path(path).stem.lower()
            index.wm_classes.setdefault(stem, pkg)
            if not pkg.endswith("-debug"):
                app_pkgs.add(pkg)
            classes, execs = _extract_desktop_wm_hints(path)
            for c in classes:
                index.wm_classes.setdefault(c, pkg)
            for e in execs:
                index.wm_classes.setdefault(e, pkg)

    # Only keep directory prefixes owned by a single explicit package so shared dirs don't misattribute.
    unique_prefixes = [
        (prefix, next(iter(owners)))
        for prefix, owners in prefix_owners.items()
        if len(owners) == 1
    ]
    unique_prefixes.sort(key=lambda item: len(item[0]), reverse=True)
    index.dir_prefixes = unique_prefixes
    index.pkg_binaries = {pkg: sorted(bins) for pkg, bins in pkg_bins.items()}
    index.app_packages = app_pkgs
    return index


def parse_pacman_log(
    log_path: Path | str = "/var/log/pacman.log",
    now: int | None = None,
) -> dict[str, ChurnStats]:
    """Extract per-package upgrade counts and timestamps from /var/log/pacman.log."""
    path = Path(log_path)
    if not path.is_file():
        return {}

    now_ts = int(now if now is not None else time.time())
    cutoff_30 = now_ts - 30 * 86400
    cutoff_90 = now_ts - 90 * 86400
    stats: dict[str, ChurnStats] = {}

    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if "[ALPM]" not in line:
                    continue
                m = PACMAN_LOG_RE.match(line)
                if not m:
                    continue
                action = m.group("action")
                pkg = m.group("pkg")
                raw_ts = m.group("ts")
                try:
                    ts = int(datetime.fromisoformat(raw_ts).timestamp())
                except ValueError:
                    continue

                entry = stats.get(pkg)
                if entry is None:
                    entry = ChurnStats()
                    stats[pkg] = entry

                if action == "installed":
                    if entry.first_installed is None:
                        entry.first_installed = ts
                elif action == "upgraded":
                    entry.upgrades_total += 1
                    if ts >= cutoff_30:
                        entry.upgrades_30d += 1
                    if ts >= cutoff_90:
                        entry.upgrades_90d += 1
                    if entry.last_upgraded is None or ts > entry.last_upgraded:
                        entry.last_upgraded = ts
                elif action == "removed":
                    # Reset churn history if the package was removed and later reinstalled.
                    stats[pkg] = ChurnStats()
    except OSError:
        return {}

    return stats


def pacman_local_mtime() -> float:
    try:
        return os.stat("/var/lib/pacman/local").st_mtime
    except OSError:
        return 0.0
