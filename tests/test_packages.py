#!/usr/bin/env python3
"""Package manifest and bootstrap tests using only fake package managers."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from check_packages import entries


ROOT = Path(__file__).resolve().parents[1]


class PackageTests(unittest.TestCase):
    def test_manifests_parse_without_duplicates(self):
        packages = list(entries())
        self.assertEqual(len(packages), len(set(packages)))
        self.assertIn(("packages-arch.txt", "arch", "go-yq"), packages)
        self.assertIn(("packages-arch-work.txt", "arch", "azure-cli"), packages)
        self.assertNotIn(("packages-arch.txt", "arch", "azure-cli"), packages)

    def test_sync_never_upgrades_installed_homebrew_packages(self):
        hooks = [path.read_text() for path in (ROOT / "home").glob("run_*")]
        bundles = [line for text in hooks for line in text.splitlines()
                   if "brew bundle install" in line and "log::" not in line]
        self.assertTrue(bundles)
        self.assertTrue(all("--no-upgrade" in line for line in bundles), bundles)
        installs = [line.strip() for text in hooks for line in text.splitlines()
                    if "brew install" in line and "command -v" not in line and "log::" not in line
                    and not line.strip().startswith('"')]
        self.assertTrue(all("HOMEBREW_NO_INSTALL_UPGRADE=1" in line for line in installs), installs)

    def test_bootstrap_does_not_refresh_pacman_database_unattended(self):
        with tempfile.TemporaryDirectory(prefix="package-test-", dir=ROOT) as tmp:
            root = Path(tmp)
            home = root / "home"
            home.mkdir()
            bin_dir = root / "bin"
            bin_dir.mkdir()
            (root / "arch-release").write_text('ID=cachyos\nID_LIKE="arch"\n')
            dotfiles = home / "jls5177-dotfiles"
            (dotfiles / ".git").mkdir(parents=True)
            script = root / "bootstrap.sh"
            script.write_text((ROOT / "bootstrap.sh").read_text().replace(
                'detect_os /etc/os-release', f'detect_os "{root / "arch-release"}"'))
            commands = {
                "uname": "echo Linux",
                "id": "echo 1000",
                "sudo": 'if [ "$*" = "-n -v" ]; then exit 0; fi; shift; "$@"',
                "pacman": 'echo "pacman $*" >> "$LOG"; exit "${PACMAN_STATUS:-0}"',
                "brew": 'echo brew >> "$LOG"; exit 99',
                "make": 'echo make >> "$LOG"',
                "git": "exit 0",
            }
            for name, content in commands.items():
                file = bin_dir / name
                file.write_text("#!/bin/sh\n" + content + "\n")
                file.chmod(0o755)
            log = root / "commands.log"
            env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(home),
                   "CI": "1", "LOG": str(log), "TMPDIR": str(root)}
            for status in ("0", "1"):
                with self.subTest(status=status):
                    log.write_text("")
                    result = subprocess.run(["sh", script], env={**env, "PACMAN_STATUS": status},
                                            cwd=home, text=True, capture_output=True)
                    expected = ["pacman -S --needed --noconfirm git make age chezmoi python"]
                    if status == "0":
                        expected.append("make")
                        self.assertEqual(result.returncode, 0, result.stderr)
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("sudo pacman -Syu", result.stderr)
                    self.assertEqual(log.read_text().splitlines(), expected)


if __name__ == "__main__":
    unittest.main()
