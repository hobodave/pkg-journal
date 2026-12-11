"""Unit and UI-safety regression tests for pkg-journal and its Omarchy plugin."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

import sys

sys.path.insert(0, str(ROOT))

from pkg_journal.db import JournalDB
from pkg_journal.pacman import OwnershipIndex, parse_pacman_log, parse_size_bytes
from pkg_journal.tracker import extract_commands_from_shell_line, resolve_process_packages


class TestDatabase(unittest.TestCase):
    def test_record_and_deduplicate_increment(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = JournalDB(Path(td) / "journal.db")
            db.record_usage("oh-my-pi", "omp", "shell", ts=1000, increment=True)
            db.record_usage("oh-my-pi", "omp", "proc", ts=1200, increment=False)
            db.record_usage("oh-my-pi", "omp", "shell", ts=1500, increment=True)

            usage = db.all_usage()["oh-my-pi"]
            self.assertEqual(usage["first_seen"], 1000)
            self.assertEqual(usage["last_seen"], 1500)
            self.assertEqual(usage["run_count"], 2)
            self.assertEqual(usage["last_binary"], "omp")
            self.assertEqual(usage["last_source"], "shell")

    def test_pin_and_unpin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = JournalDB(Path(td) / "journal.db")
            db.pin("mise-bin", "dev toolchain")
            self.assertTrue(db.is_pinned("mise-bin"))
            self.assertEqual(db.all_pinned()["mise-bin"]["reason"], "dev toolchain")
            self.assertTrue(db.unpin("mise-bin"))
            self.assertFalse(db.is_pinned("mise-bin"))


class TestShellAndProcessResolution(unittest.TestCase):
    def test_extract_commands_handles_env_wrappers_and_pipes(self) -> None:
        cmds = extract_commands_from_shell_line(
            "FOO=1 BAR=2 sudo -u root env codex --help | jq '.items' && omp status"
        )
        self.assertEqual(cmds, ["codex", "jq", "omp"])

    def test_extract_commands_ignores_comments_and_empty(self) -> None:
        self.assertEqual(extract_commands_from_shell_line("   # comment"), [])
        self.assertEqual(extract_commands_from_shell_line(""), [])

    def test_resolve_process_catches_opt_and_runtime_scripts(self) -> None:
        idx = OwnershipIndex(
            exact_paths={
                "/usr/bin/omp": "oh-my-pi",
                "/usr/lib/oh-my-pi/bin/omp": "oh-my-pi",
                "/usr/lib/playwright-cli/cli.js": "playwright-cli",
            },
            bin_names={"omp": "oh-my-pi", "playwright-cli": "playwright-cli"},
            dir_prefixes=[("/opt/Grok Bot/", "grok-bot")],
        )
        self.assertEqual(
            resolve_process_packages("/opt/Grok Bot/grok-bot", ["/opt/Grok Bot/grok-bot"], idx),
            [("grok-bot", "grok-bot")],
        )
        self.assertEqual(
            resolve_process_packages(
                "/usr/bin/node",
                ["node", "/usr/lib/playwright-cli/cli.js", "open"],
                idx,
            ),
            [("playwright-cli", "cli.js")],
        )


class TestPacmanParsing(unittest.TestCase):
    def test_parse_size_bytes(self) -> None:
        self.assertEqual(parse_size_bytes("10.0 MiB"), 10 * 1024 * 1024)
        self.assertEqual(parse_size_bytes("512 KiB"), 512 * 1024)

    def test_parse_pacman_log_tracks_upgrades_and_resets_on_remove(self) -> None:
        now = int(time.time())
        log_text = (
            "[2026-11-01T10:00:00-0600] [ALPM] installed demo-pkg (1.0-1)\n"
            "[2026-11-15T10:00:00-0600] [ALPM] upgraded demo-pkg (1.0-1 -> 1.1-1)\n"
            "[2026-12-05T10:00:00-0600] [ALPM] upgraded demo-pkg (1.1-1 -> 1.2-1)\n"
            "[2026-11-01T10:00:00-0600] [ALPM] installed old-pkg (1.0-1)\n"
            "[2026-11-05T10:00:00-0600] [ALPM] upgraded old-pkg (1.0-1 -> 1.1-1)\n"
            "[2026-11-10T10:00:00-0600] [ALPM] removed old-pkg (1.1-1)\n"
            "[2026-12-01T10:00:00-0600] [ALPM] installed old-pkg (2.0-1)\n"
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "pacman.log"
            p.write_text(log_text, encoding="utf-8")
            stats = parse_pacman_log(p, now=now)
            self.assertEqual(stats["demo-pkg"].upgrades_total, 2)
            self.assertEqual(stats["old-pkg"].upgrades_total, 0)


class TestPluginUiSafety(unittest.TestCase):
    def test_model_js_neutralizes_markup_and_bounds_payload(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")

        model_src = (ROOT / "Model.js").read_text(encoding="utf-8")
        # Strip QML `.pragma library` directive for node evaluation.
        js_body = model_src.replace(".pragma library", "")
        harness = js_body + r"""
String.prototype.arg = function(val) {
  let out = String(this);
  for (let i = 1; i <= 9; i++) {
    const token = "%" + i;
    if (out.includes(token)) return out.replace(token, String(val));
  }
  return out;
};
const evilPayload = JSON.stringify({
  trackingDays: 40,
  staleDays: 30,
  totalApps: 100,
  activeCount: 20,
  staleCount: 3,
  unseenCount: 10,
  unseenHeavyCount: 4,
  pinnedCount: 1,
  staleSizeText: "<img src='https://example.invalid/t'>1.2 GiB",
  unseenHeavySizeText: "<b>500 MiB</b>",
  candidateChurnSizeText: "2.0 GiB",
  items: Array.from({ length: 20 }, (_, i) => ({
    name: i === 0 ? '<img src="https://example.invalid/tracker">evil-pkg' : 'pkg-' + i,
    status: 'stale',
    sizeText: '<b>100 MiB</b>',
    upgrades90d: 5,
    lastSeenText: '<a href="https://example.invalid">40d ago</a>',
    churnText90d: '500 MiB'
  }))
});
const parsed = parseSummary(evilPayload);
if (!parsed) throw new Error("parseSummary returned null");
if (parsed.items.length !== 6) throw new Error("expected items bounded to 6, got " + parsed.items.length);
if (parsed.items[0].name.includes("<") || parsed.items[0].name.includes(">")) {
  throw new Error("markup leaked in item name: " + parsed.items[0].name);
}
if (parsed.staleSizeText.includes("<") || parsed.staleSizeText.includes(">")) {
  throw new Error("markup leaked in staleSizeText: " + parsed.staleSizeText);
}
const tooltip = buildTooltip(
  parsed,
  "",
  (k) => k === "tooltip.stale" ? "Package Journal — %1 (%2)" : k,
  (k, n) => "%1 stale apps",
  (n) => String(n)
);
if (tooltip.includes("<") || tooltip.includes(">")) {
  throw new Error("markup leaked into tooltip sink: " + tooltip);
}
const errTooltip = buildTooltip(
  null,
  '<img src="https://example.invalid/err">boom',
  (k) => k === "tooltip.error" ? "Package Journal — %1" : k,
  (k) => k,
  (n) => String(n)
);
if (errTooltip.includes("<") || errTooltip.includes(">")) {
  throw new Error("markup leaked into error tooltip sink: " + errTooltip);
}
// Oversized payload must be rejected.
const huge = JSON.stringify({ items: [{ name: "a".repeat(70000) }] });
if (parseSummary(huge) !== null) throw new Error("oversized payload was not rejected");
console.log("UI_SAFETY_OK");
"""
        proc = subprocess.run(
            [node, "-e", harness],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        self.assertIn("UI_SAFETY_OK", proc.stdout)

    def test_qml_uses_plaintext_everywhere(self) -> None:
        import re

        for fname in ("BarWidget.qml", "PopupBody.qml"):
            qml_src = (ROOT / fname).read_text(encoding="utf-8")
            self.assertIsNone(
                re.search(r"(?<![A-Za-z0-9_])Text\s*\{", qml_src),
                f"Use PlainText instead of raw Text in {fname}",
            )
        plain_qml = (ROOT / "PlainText.qml").read_text(encoding="utf-8")
        self.assertIn("textFormat: Text.PlainText", plain_qml)


if __name__ == "__main__":
    unittest.main()
