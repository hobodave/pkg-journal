"""Background usage tracker daemon (bash spool + Hyprland IPC + /proc sweep)."""

from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from .db import JournalDB, default_spool_path
from .pacman import (
    OwnershipIndex,
    build_ownership_index,
    load_explicit_packages,
    pacman_local_mtime,
)

WRAPPER_COMMANDS = frozenset(
    {
        "sudo",
        "doas",
        "env",
        "time",
        "nice",
        "ionice",
        "nohup",
        "command",
        "exec",
        "setsid",
        "watch",
        "strace",
        "ltrace",
        "timeout",
        "xargs",
        "caffeinate",
        "chrt",
        "taskset",
    }
)

RUNTIME_BASENAMES = frozenset(
    {
        "node",
        "nodejs",
        "bun",
        "deno",
        "python",
        "python3",
        "ruby",
        "perl",
        "bash",
        "sh",
        "zsh",
        "fish",
        "dash",
        "java",
        "electron",
        "electron31",
        "electron32",
        "electron33",
        "electron34",
        "electron35",
        "electron36",
        "electron37",
    }
)

ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
CHAIN_SPLIT_RE = re.compile(r"\s*(?:\|\||&&|[|;&])\s*")


def extract_commands_from_shell_line(line: str) -> list[str]:
    """Extract executable command tokens from a shell command line."""
    text = line.strip()
    if not text or text.startswith("#"):
        return []

    found: list[str] = []
    for segment in CHAIN_SPLIT_RE.split(text):
        tokens = segment.strip().split()
        i = 0
        while i < len(tokens):
            tok = tokens[i].strip("\"'()")
            if not tok:
                i += 1
                continue
            if ENV_ASSIGN_RE.match(tok):
                i += 1
                continue
            if tok in WRAPPER_COMMANDS:
                i += 1
                # Skip flags (and their values for common value-taking flags) passed to wrappers.
                while i < len(tokens) and tokens[i].startswith("-"):
                    flag = tokens[i]
                    i += 1
                    if flag in ("-u", "-g", "-C", "-n", "-t", "-s", "-k", "--user", "--group", "--interval") and i < len(tokens):
                        i += 1
                if tok == "timeout" and i < len(tokens) and re.match(r"^\d", tokens[i]):
                    i += 1
                continue
            # Ignore redirections or shell keywords.
            if tok in ("if", "then", "else", "elif", "fi", "for", "while", "do", "done", "case", "esac", "!", "{", "}"):
                i += 1
                continue
            if tok[0] in ("<", ">"):
                i += 2
                continue
            found.append(tok)
            break
    return found


def _read_proc_starttime(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
        rparen = raw.rfind(")")
        if rparen == -1:
            return ""
        fields = raw[rparen + 2 :].split()
        # Field 22 in /proc/pid/stat is starttime (index 19 after comm).
        return fields[19] if len(fields) > 19 else ""
    except OSError:
        return ""


def _read_proc_exe_and_cmdline(pid: int) -> tuple[str, list[str]]:
    exe = ""
    try:
        exe = os.readlink(f"/proc/{pid}/exe")
        if exe.endswith(" (deleted)"):
            exe = exe[: -len(" (deleted)")]
    except OSError:
        pass
    cmdline: list[str] = []
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        if raw:
            cmdline = [part.decode("utf-8", errors="ignore") for part in raw.split(b"\x00") if part]
    except OSError:
        pass
    return exe, cmdline


def resolve_process_packages(
    exe: str, cmdline: list[str], index: OwnershipIndex
) -> list[tuple[str, str]]:
    """Map a process's exe and cmdline to owning explicit package(s)."""
    matches: list[tuple[str, str]] = []
    seen_pkgs: set[str] = set()

    def add(pkg: str | None, binary: str) -> None:
        if pkg and pkg not in seen_pkgs:
            seen_pkgs.add(pkg)
            matches.append((pkg, binary))

    if exe:
        pkg = index.resolve_path(exe)
        add(pkg, os.path.basename(exe))

    base = os.path.basename(exe).lower() if exe else ""
    inspect_cmdline = not matches or base in RUNTIME_BASENAMES or base.startswith(("python", "electron", "node"))
    if inspect_cmdline and cmdline:
        for arg in cmdline[:5]:
            if not arg or arg.startswith("-"):
                continue
            if "/" in arg:
                pkg = index.resolve_path(arg)
                if pkg:
                    add(pkg, os.path.basename(arg))
            else:
                pkg = index.resolve_command(arg)
                if pkg:
                    add(pkg, arg)
    return matches


class UsageTracker:
    """User-space daemon combining bash spool, Hyprland IPC, and /proc sweeps."""

    def __init__(
        self,
        db: JournalDB | None = None,
        spool_path: Path | None = None,
        proc_interval: float = 30.0,
        spool_interval: float = 3.0,
        heartbeat_interval: int = 600,
    ) -> None:
        self.db = db or JournalDB()
        self.spool_path = spool_path or default_spool_path()
        self.proc_interval = proc_interval
        self.spool_interval = spool_interval
        self.heartbeat_interval = heartbeat_interval
        self.uid = os.getuid()
        self._stop = threading.Event()
        self._index_lock = threading.Lock()
        self._index = OwnershipIndex()
        self._pacman_mtime: float = -1.0
        self._seen_pids: dict[tuple[int, str], list[tuple[str, str]]] = {}
        self._active_pkg_heartbeat: dict[str, int] = {}
        self.refresh_index(force=True)

    def refresh_index(self, force: bool = False) -> None:
        mtime = pacman_local_mtime()
        if not force and mtime == self._pacman_mtime:
            return
        pkgs = load_explicit_packages()
        index = build_ownership_index(pkgs.keys())
        with self._index_lock:
            self._index = index
            self._pacman_mtime = mtime

    def get_index(self) -> OwnershipIndex:
        with self._index_lock:
            return self._index

    def drain_spool(self) -> int:
        if not self.spool_path.exists():
            return 0
        processing = self.spool_path.with_suffix(".processing")
        try:
            os.replace(self.spool_path, processing)
        except FileNotFoundError:
            return 0
        except OSError:
            return 0

        events: list[tuple[str, str, str, int, bool]] = []
        index = self.get_index()
        now = int(time.time())
        try:
            with processing.open("r", encoding="utf-8", errors="ignore") as fh:
                for raw_line in fh:
                    raw_line = raw_line.strip()
                    if not raw_line:
                        continue
                    if "\t" in raw_line:
                        ts_str, cmd_line = raw_line.split("\t", 1)
                        try:
                            ts = int(ts_str)
                        except ValueError:
                            ts = now
                    else:
                        ts = now
                        cmd_line = raw_line

                    for cmd in extract_commands_from_shell_line(cmd_line):
                        pkg = index.resolve_command(cmd)
                        if pkg:
                            events.append((pkg, os.path.basename(cmd), "shell", ts, True))
        finally:
            try:
                processing.unlink(missing_ok=True)
            except OSError:
                pass

        return self.db.record_usage_batch(events)

    def scan_proc(self) -> int:
        now = int(time.time())
        index = self.get_index()
        live_keys: set[tuple[int, str]] = set()
        live_pkgs: dict[str, str] = {}

        try:
            proc_entries = os.listdir("/proc")
        except OSError:
            return 0

        for entry in proc_entries:
            if not entry.isdigit():
                continue
            pid = int(entry)
            try:
                st = os.stat(f"/proc/{pid}")
            except OSError:
                continue
            if st.st_uid != self.uid:
                continue

            starttime = _read_proc_starttime(pid)
            key = (pid, starttime)
            live_keys.add(key)

            matches = self._seen_pids.get(key)
            if matches is None:
                exe, cmdline = _read_proc_exe_and_cmdline(pid)
                matches = resolve_process_packages(exe, cmdline, index)
                self._seen_pids[key] = matches

            for pkg, binary in matches:
                live_pkgs.setdefault(pkg, binary)

        # Deduplicate per package so multi-process apps (Electron/Chromium) count as 1 run.
        events: list[tuple[str, str, str, int, bool]] = []
        for pkg, binary in live_pkgs.items():
            prev_hb = self._active_pkg_heartbeat.get(pkg)
            if prev_hb is None:
                events.append((pkg, binary, "proc", now, True))
                self._active_pkg_heartbeat[pkg] = now
            elif (now - prev_hb) >= self.heartbeat_interval:
                events.append((pkg, binary, "proc", now, False))
                self._active_pkg_heartbeat[pkg] = now

        # Prune exited processes and packages that no longer have any running PIDs.
        self._seen_pids = {k: v for k, v in self._seen_pids.items() if k in live_keys}
        self._active_pkg_heartbeat = {
            pkg: ts for pkg, ts in self._active_pkg_heartbeat.items() if pkg in live_pkgs
        }
        return self.db.record_usage_batch(events)

    def _hyprland_socket_path(self) -> Path | None:
        sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "").strip()
        runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
        if not runtime:
            return None
        hypr_dir = Path(runtime) / "hypr"
        if sig:
            sock = hypr_dir / sig / ".socket2.sock"
            if sock.exists():
                return sock
        # Fallback: pick newest signature directory if daemon started before env var populated.
        if hypr_dir.is_dir():
            candidates = sorted(
                hypr_dir.glob("*/.socket2.sock"),
                key=lambda p: p.stat().st_mtime if p.exists() else 0,
                reverse=True,
            )
            if candidates:
                return candidates[0]
        return None

    def _resolve_hyprland_window(self, address: str, wm_class: str) -> list[tuple[str, str]]:
        index = self.get_index()
        matches: list[tuple[str, str]] = []
        seen: set[str] = set()

        pkg = index.resolve_wm_class(wm_class)
        if pkg:
            seen.add(pkg)
            matches.append((pkg, wm_class))

        # Also inspect window PID via hyprctl to catch custom wrappers/Electron apps.
        if address:
            target = address if address.startswith("0x") else f"0x{address}"
            try:
                proc = subprocess.run(
                    ["hyprctl", "clients", "-j"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    clients = json.loads(proc.stdout)
                    for client in clients:
                        if str(client.get("address", "")).lower() == target.lower():
                            pid = int(client.get("pid") or 0)
                            if pid > 0:
                                exe, cmdline = _read_proc_exe_and_cmdline(pid)
                                for p, b in resolve_process_packages(exe, cmdline, index):
                                    if p not in seen:
                                        seen.add(p)
                                        matches.append((p, b))
                            break
            except (OSError, subprocess.SubprocessError, ValueError, TypeError):
                pass
        return matches

    def _hyprland_loop(self) -> None:
        while not self._stop.is_set():
            sock_path = self._hyprland_socket_path()
            if sock_path is None:
                self._stop.wait(10.0)
                continue
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.settimeout(5.0)
                    sock.connect(str(sock_path))
                    buf = b""
                    while not self._stop.is_set():
                        try:
                            chunk = sock.recv(4096)
                        except socket.timeout:
                            continue
                        if not chunk:
                            break
                        buf += chunk
                        while b"\n" in buf:
                            raw_line, buf = buf.split(b"\n", 1)
                            line = raw_line.decode("utf-8", errors="ignore").strip()
                            if not line.startswith("openwindow>>"):
                                continue
                            payload = line[len("openwindow>>") :]
                            parts = payload.split(",", 3)
                            if len(parts) < 3:
                                continue
                            address, _ws, wm_class = parts[0], parts[1], parts[2]
                            matches = self._resolve_hyprland_window(address, wm_class)
                            if matches:
                                now = int(time.time())
                                self.db.record_usage_batch(
                                    [(p, b, "hyprland", now, True) for p, b in matches]
                                )
            except OSError:
                self._stop.wait(5.0)

    def stop(self) -> None:
        self._stop.set()

    def run_forever(self) -> None:
        def _handle_signal(_signum: int, _frame: Any) -> None:
            self.stop()

        signal.signal(signal.SIGTERM, _handle_signal)
        signal.signal(signal.SIGINT, _handle_signal)

        hypr_thread = threading.Thread(target=self._hyprland_loop, daemon=True)
        hypr_thread.start()

        # Perform an immediate initial pass.
        self.drain_spool()
        self.scan_proc()
        last_proc = time.monotonic()

        while not self._stop.is_set():
            self.refresh_index(force=False)
            self.drain_spool()
            now_mono = time.monotonic()
            if (now_mono - last_proc) >= self.proc_interval:
                self.scan_proc()
                last_proc = now_mono
            self._stop.wait(self.spool_interval)
