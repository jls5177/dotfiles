#!/usr/bin/env python3
"""Profile migration, Git identity and SSH ordering with real Git and OpenSSH."""

import json
import shutil
import stat
import unittest

from test_secrets import Isolated, ROOT


class Profiles(Isolated):
    def setUp(self):
        super().setUp()
        for name in (".chezmoiignore", "dot_gitconfig", "dot_gitconfig.local.tmpl",
                     "dot_gitconfig.work.tmpl", "private_dot_ssh"):
            source = ROOT / "home" / name
            if source.is_dir():
                shutil.copytree(source, self.source / name)
            else:
                shutil.copy2(source, self.source / name)
        (self.source / "scripts").mkdir()
        shutil.copy2(ROOT / "home/scripts/executable_git-credential-azdo-lab", self.source / "scripts")

    def test_legacy_make_migration_preserves_data_and_backup(self):
        self.env["USER"] = "simonjus"
        self.cfg.parent.mkdir()
        legacy = """encryption: age
age:
  command: age
  identity: "/synthetic/key.txt.age"
  recipient: "unused"
data:
  config_state:
    headless: true
    minimal: false
  name: "Saved Name"
  email: "saved-work@microsoft.com"
  osid: darwin
"""
        self.cfg.write_text(legacy)
        self.command("make", "apply", cwd=self.repo)
        data = json.loads(self.raw("data").stdout)
        self.assertEqual(data["schema_version"], 2)
        self.assertEqual(data["config_state"], {"headless": True, "minimal": False, "shell": "zsh"})
        self.assertTrue(data["work"])
        self.assertEqual(data["name"], "Saved Name")
        self.assertEqual(data["email_work"], "saved-work@microsoft.com")
        self.assertEqual(data["email_personal"], "justin@simonctl.com")
        backups = list(self.cfg.parent.glob("chezmoi.yaml.pre-v2.*"))
        self.assertEqual([path.read_text() for path in backups], [legacy])
        self.assertEqual(stat.S_IMODE(backups[0].stat().st_mode), 0o600)
        self.env.update(DOTFILES_WORK="0", DOTFILES_SHELL="fish")
        self.command("make", "reinit", cwd=self.repo)
        data = json.loads(self.raw("data").stdout)
        self.assertFalse(data["work"])
        self.assertEqual(data["email_work"], "saved-work@microsoft.com")
        self.assertEqual(data["config_state"], {"headless": True, "minimal": False, "shell": "fish"})
        self.assertEqual(list(self.cfg.parent.glob("chezmoi.yaml.pre-v2.*")), backups)

    def test_git_identity_remote_matrix_and_credential_gate(self):
        self.env["USER"] = "simonjus"
        self.env["DOTFILES_WORK"] = "1"
        self.wrapper("apply")
        local = self.home / ".gitconfig.local"
        self.assertNotIn("visualstudio.com\"]", local.read_text())
        marker = self.home / ".config/dotfiles/work-auth.ready"
        marker.parent.mkdir(parents=True)
        marker.touch()
        self.wrapper("apply")
        config = local.read_text()
        self.assertEqual(config.count("git-credential-azdo-lab"), 5)
        self.assertEqual(config.count("useHttpPath = true"), 1)
        self.assertEqual(config.count("gh auth git-credential"), 2)
        personal = "justin@simonctl.com"
        work = "justin.simon@microsoft.com"
        remote_matrix = (
            ("https://github.com/example/repo", personal),
            ("https://dev.azure.com/team/project/_git/repo", work),
            ("https://team@dev.azure.com/team/project/_git/repo", work),
            ("https://team.visualstudio.com/project/_git/repo", work),
            ("git@ssh.dev.azure.com:v3/team/project/repo", work),
            ("team@vs-ssh.visualstudio.com:v3/team/project/repo", work),
            ("https://dev.azure.com.example.invalid/team/repo", personal),
            ("git@ssh.dev.azure.com:v2/team/project/repo", personal),
        )
        git_repo = self.base / "git-project"
        self.command("git", "init", "-q", git_repo)
        git = ("git", "-C", git_repo)
        self.assertEqual(self.command(*git, "config", "user.email").stdout.strip(), personal)
        for url, expected in remote_matrix:
            with self.subTest(url=url):
                self.command(*git, "config", "remote.origin.url", url)
                self.assertEqual(self.command(*git, "config", "user.email").stdout.strip(), expected)
        self.command(*git, "config", "remote.origin.url", remote_matrix[0][0])
        self.command(*git, "config", "remote.work.url", remote_matrix[1][0])
        self.assertEqual(self.command(*git, "config", "user.email").stdout.strip(), work)
        self.command(*git, "config", "--local", "user.email", "overridden@example.invalid")
        self.assertEqual(self.command(*git, "config", "user.email").stdout.strip(), "overridden@example.invalid")
        self.command(*git, "config", "--unset", "user.email")
        self.env["DOTFILES_WORK"] = "0"
        self.wrapper("init")
        self.wrapper("apply")
        self.assertEqual(self.command(*git, "config", "user.email").stdout.strip(), personal)
        self.assertNotIn("git-credential-azdo-lab", local.read_text())

    def test_ssh_migration_equivalence_and_macos_kex(self):
        ssh = self.home / ".ssh"
        ssh.mkdir()
        config = ssh / "config"
        original = """# Keep these bytes
Host alpha overlap
  User preferred
  Port 2345

# >>> test managed
Host beta overlap
  User tool
  Port 3456
# <<< test managed

Host beta gamma
  User fallback
  Port 4567

# BEGIN another tool managed
Host delta
  User another
# END another tool managed

Match host delta
  Port 5678

Host *
  Compression yes
"""
        config.write_text(original)
        self.wrapper("init")
        result = self.wrapper("apply")
        self.assertIn("keeping existing SSH config", result.stderr)
        self.assertEqual(config.read_text(), original)
        aliases = ("alpha", "overlap", "beta", "gamma", "delta", "unlisted")
        # OpenSSH obtains ~/ from getpwuid, not $HOME. Translate includes only
        # in disposable test copies, keeping the installed config untouched.
        fixture = self.base / "ssh-config"

        def expanded(source, output):
            output.write_text(source.read_text().replace("~/.ssh/", f"{ssh}/")
                              .replace("Include config.d/", f"Include {ssh}/config.d/"))

        expanded(config, fixture)
        resolved = {host: self.command("ssh", "-G", "-F", fixture, host).stdout for host in aliases}
        migration = self.repo / "scripts/ssh_migrate.py"
        self.command("python3", migration)
        self.assertEqual(config.read_text(), original)
        self.assertFalse((ssh / "config.d/local.conf").exists())
        self.command("python3", migration, "--apply")
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(ssh.stat().st_mode), 0o700)
        backups = list(ssh.glob("config.pre-dotfiles.*"))
        self.assertEqual([p.read_text() for p in backups], [original])
        for tool in ("test", "another tool"):
            self.assertFalse(any(tool + " managed" in p.read_text() for p in ssh.glob("config.d/*.conf")))
            self.assertTrue(any(tool + " managed" in p.read_text() for p in ssh.glob("config.d/*.inc")))
        local = ssh / "config.d/local.conf"
        self.assertLess(local.read_text().index("Host alpha"), local.read_text().index("Host beta gamma"))
        expanded(local, local)
        expanded(config, fixture)
        for host in aliases:
            self.assertEqual(self.command("ssh", "-G", "-F", fixture, host).stdout, resolved[host])
        self.command("python3", migration, "--apply")
        self.assertEqual(list(ssh.glob("config.pre-dotfiles.*")), backups)
        self.wrapper("apply")
        expanded(config, fixture)
        algorithms = self.command("ssh", "-Q", "kex").stdout.splitlines()
        expected_kex = ["mlkem768x25519-sha256", "sntrup761x25519-sha512"]
        if set(expected_kex).issubset(algorithms):
            # Render the Darwin path even in the Linux test container.
            result = self.raw("--override-data", '{"chezmoi":{"os":"darwin"}}', "cat", ".ssh/config")
            self.assertIn("KexAlgorithms ^" + ",".join(expected_kex), result.stdout)
            fixture.write_text(result.stdout.replace("~/.ssh/", f"{ssh}/"))
            options = self.command("ssh", "-G", "-F", fixture, "unlisted").stdout.splitlines()
            kex = next(line.split()[1] for line in options if line.startswith("kexalgorithms "))
            self.assertEqual(kex.split(",")[:2], expected_kex)
        result = self.raw("--override-data", '{"chezmoi":{"os":"linux"}}', "cat", ".ssh/config")
        self.assertNotIn("KexAlgorithms", result.stdout)
        self.stub("ssh", 'printf "%s\\n" "curve25519-sha256"')
        result = self.raw("--override-data", '{"chezmoi":{"os":"darwin"}}', "cat", ".ssh/config")
        self.assertNotIn("KexAlgorithms", result.stdout)

    def test_azdo_env_is_data_and_helper_found_with_minimal_path(self):
        env_file = self.home / ".config/dotfiles/vault.env"
        env_file.parent.mkdir(parents=True)
        marker = self.home / "should-not-execute"
        ca = env_file.parent / f"CA $(touch should-not-execute).pem"
        ca.touch()
        env_file.write_bytes(f"# fixture\r\nVAULT_ADDR=https://vault.example.invalid\r\n"
                             f"VAULT_CACERT=~/.config/dotfiles/{ca.name}".encode())
        home_bin = self.home / ".local/bin"
        home_bin.mkdir(parents=True)
        helper = self.stub("git-credential-azdo", """printf '%s\\n' "$VAULT_ADDR" "$VAULT_CACERT" "$1"; cat""")
        helper.rename(home_bin / helper.name)
        self.env["PATH"] = "/usr/bin:/bin"
        script = self.repo / "home/scripts/executable_git-credential-azdo-lab"
        result = self.command("/bin/bash", script, "get", input="synthetic request\n")
        self.assertEqual(result.stdout.splitlines(), ["https://vault.example.invalid", str(ca),
                                                       "get", "synthetic request"])
        self.assertFalse(marker.exists())
        env_file.write_text(f"VAULT_ADDR=https://vault.example.invalid\nVAULT_TOKEN=$(touch {marker})\n")
        result = self.command("/bin/bash", script, "get", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertFalse(marker.exists())

    def test_work_auth_writes_marker_only_after_success_and_hides_credential(self):
        script = self.repo / "scripts/work-auth.sh"
        result = self.command("bash", script, check=False)
        self.assertIn("Unlock secrets first", result.stderr)
        self.identity.parent.mkdir(parents=True)
        self.command("age-keygen", "-o", self.identity)
        env_file = self.home / ".config/dotfiles/vault.env"
        env_file.parent.mkdir(parents=True)
        ca = env_file.parent / "test-ca.pem"
        ca.touch()
        env_file.write_text(f"VAULT_ADDR=https://vault.example.invalid\nVAULT_CACERT={ca}\n"
                            "AZDO_TEST_PATH=example/project/_git/repo\n")
        self.stub("mise", "exit 99")
        self.stub("git-credential-azdo", """
[ "$1" = get ] && grep -q '^path=example/project/_git/repo$' || exit 99
printf 'username=synthetic\\npassword=synthetic-not-for-logs\\n'
""")
        self.stub("vault", "echo synthetic-not-for-logs; exit 1")
        marker = env_file.parent / "work-auth.ready"
        result = self.command("bash", script, check=False)
        self.assertIn("run vault login", result.stderr)
        self.assertNotIn("synthetic-not-for-logs", result.stdout + result.stderr)
        self.assertFalse(marker.exists())
        self.stub("vault", "echo synthetic-not-for-logs; exit 0")
        result = self.command("bash", script)
        self.assertNotIn("synthetic-not-for-logs", result.stdout + result.stderr)
        self.assertTrue(marker.exists())


if __name__ == "__main__":
    unittest.main()
