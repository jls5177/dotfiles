#!/usr/bin/env python3
"""Profile migration, Git identity and SSH ordering with real Git and OpenSSH."""

import json
import shutil
import stat
import unittest

from test_secrets import BASH, Isolated, ROOT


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
        for hook in (ROOT / "home").glob("run_*ssh-include*.tmpl"):
            shutil.copy2(hook, self.source)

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
            ("ssh://git@ssh.dev.azure.com/v3/team/project/repo", work),
            ("ssh://team@vs-ssh.visualstudio.com/project/repo", work),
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

    def test_first_apply_migration_honors_overrides(self):
        self.cfg.parent.mkdir()
        self.cfg.write_text("data:\n  name: Saved\n  email: saved@microsoft.com\n"
                            "  config_state: {headless: true, minimal: false, shell: zsh}\n")
        self.env.update(DOTFILES_WORK="0", DOTFILES_SHELL="fish", DOTFILES_MINIMAL="1")
        self.wrapper("apply")
        data = json.loads(self.raw("data").stdout)
        self.assertFalse(data["work"])
        self.assertEqual(data["config_state"], {"headless": True, "minimal": True, "shell": "fish"})
        self.assertEqual(data["email_work"], "saved@microsoft.com")
        self.env["DOTFILES_MINIMAL"] = "0"
        self.wrapper("init")
        self.assertFalse(json.loads(self.raw("data").stdout)["config_state"]["minimal"])

    def test_ssh_key_comment_uses_uname_not_hostname(self):
        self.stub("uname", '[ "$1" = -n ] && echo test-node')
        self.stub("hostname", "echo incorrect-host; exit 99")
        self.stub("ssh-keygen", '''
[ "$1" != '-?' ] || exit 1
printf 'TEST_AGE_PROMPT\\n'
read -r ignored
while [ "$1" != -C ]; do shift; done
comment=$2
while [ "$1" != -f ]; do shift; done
printf 'private fixture\\n' > "$2"
printf 'ssh-ed25519 PUBLIC %s\\n' "$comment" > "$2.pub"
''')
        _, output = self.tty(BASH, self.repo / "scripts/ssh-keys.sh", answers=("",))
        self.assertIn("@test-node", output)

    def test_ssh_include_preserves_tool_bytes_and_followup_edits(self):
        ssh = self.home / ".ssh"
        ssh.mkdir()
        config = ssh / "config"
        include = b"Include ~/.ssh/config.d/*.conf\n"
        original = (b"# local settings\r\nHost studio\n  User before\n"
                    b"# >>> wavespace managed >>>\nHost vm\n  Port 1234\n"
                    b"# <<< wavespace managed <<<\n"
                    b"Host explicit\n  KexAlgorithms curve25519-sha256\n"
                    b"Host *\n  Compression yes")
        config.write_bytes(original + b"\n" + include)
        apply = self.wrapper("apply")
        self.assertEqual(config.read_bytes(), include + original + b"\n")
        backup = ssh / "config.pre-dotfiles"
        self.assertEqual(backup.read_bytes(), original + b"\n" + include)
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        self.assertNotIn(".ssh/config\n", self.wrapper("managed").stdout)
        if shutil.which("ssh") and "darwin" == json.loads(self.raw("data").stdout)["osid"]:
            self.assertIn("KexAlgorithms", apply.stdout + apply.stderr)
        rewritten = config.read_bytes().replace(b"1234", b"4321")
        config.write_bytes(rewritten)
        self.wrapper("apply")
        self.assertEqual(config.read_bytes(), rewritten)
        self.assertEqual(backup.read_bytes(), original + b"\n" + include)
        # OpenSSH resolves ~ using the account database, not the fixture HOME.
        fixture = self.base / "ssh-config"
        fixture.write_text(config.read_text().replace("~/.ssh/", f"{ssh}/"))
        for alias, expected in (("studio", "user before"), ("vm", "port 4321"),
                                ("explicit", "kexalgorithms curve25519-sha256")):
            self.assertIn(expected, self.command("ssh", "-G", "-F", fixture, alias).stdout)
        self.assertNotIn("KexAlgorithms ^", "\n".join(p.read_text() for p in (ssh / "config.d").glob("*.conf")))

    def test_ssh_include_creates_private_config_and_refuses_symlink(self):
        self.wrapper("apply")
        config = self.home / ".ssh/config"
        self.assertEqual(config.read_text(), "Include ~/.ssh/config.d/*.conf\n")
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(config.parent.stat().st_mode), 0o700)
        self.assertFalse((config.parent / "config.pre-dotfiles").exists())
        config.unlink()
        other = self.base / "other-config"
        other.write_text("Host tool\n  Port 3456\n")
        config.symlink_to(other)
        result = self.wrapper("apply", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("symlink", result.stderr)
        self.assertTrue(config.is_symlink())
        self.assertEqual(other.read_text(), "Host tool\n  Port 3456\n")

    def test_ssh_include_leaves_private_directory_untouched_on_repeat(self):
        self.wrapper("apply")
        ssh = self.home / ".ssh"
        config = ssh / "config"
        # Exercise the same hook with the rest of apply present.
        before = (ssh.stat().st_ctime_ns, config.stat().st_ctime_ns)
        self.wrapper("apply")
        self.assertEqual((ssh.stat().st_ctime_ns, config.stat().st_ctime_ns), before)
        ssh.chmod(0o755)
        self.command("python3", self.repo / "scripts/ssh_include.py", config)
        self.assertEqual(stat.S_IMODE(ssh.stat().st_mode), 0o700)

    def test_macos_kex_only_when_supported(self):
        self.wrapper("apply")
        ssh = self.home / ".ssh"
        target = ".ssh/config.d/99-dotfiles-kex.conf"
        fixture = self.base / "ssh-config"
        algorithms = self.command("ssh", "-Q", "kex").stdout.splitlines()
        expected_kex = ["mlkem768x25519-sha256", "sntrup761x25519-sha512"]
        if set(expected_kex).issubset(algorithms):
            result = self.raw("--override-data", '{"chezmoi":{"os":"darwin"}}', "cat", target)
            self.assertIn("KexAlgorithms ^" + ",".join(expected_kex), result.stdout)
            (self.home / target).write_text(result.stdout)
            fixture.write_text(f"Include {ssh}/config.d/*.conf\n")
            options = self.command("ssh", "-G", "-F", fixture, "unlisted").stdout.splitlines()
            kex = next(line.split()[1] for line in options if line.startswith("kexalgorithms "))
            self.assertEqual(kex.split(",")[:2], expected_kex)
        result = self.raw("--override-data", '{"chezmoi":{"os":"linux"}}', "cat", target)
        self.assertNotIn("KexAlgorithms", result.stdout)
        self.stub("ssh", 'printf "%s\\n" "curve25519-sha256"')
        result = self.raw("--override-data", '{"chezmoi":{"os":"darwin"}}', "cat", target)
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
        result = self.command(BASH, script, check=False)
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
        result = self.command(BASH, script, check=False)
        self.assertIn("run vault login", result.stderr)
        self.assertNotIn("synthetic-not-for-logs", result.stdout + result.stderr)
        self.assertFalse(marker.exists())
        self.stub("vault", "echo synthetic-not-for-logs; exit 0")
        result = self.command(BASH, script)
        self.assertNotIn("synthetic-not-for-logs", result.stdout + result.stderr)
        self.assertTrue(marker.exists())

    def test_work_auth_installs_missing_helper_with_lab_sync(self):
        script = self.repo / "scripts/work-auth.sh"
        self.identity.parent.mkdir(parents=True)
        self.command("age-keygen", "-o", self.identity)
        env_file = self.home / ".config/dotfiles/vault.env"
        env_file.parent.mkdir(parents=True)
        ca = env_file.parent / "test-ca.pem"
        ca.touch()
        base = (f"VAULT_ADDR=https://vault.example.invalid\nVAULT_CACERT={ca}\n"
                "AZDO_TEST_PATH=example/project/_git/repo\n")
        marker = env_file.parent / "work-auth.ready"
        self.env["PATH"] = f"{self.bin}:/usr/bin:/bin"
        for tool in ("mise", "uv"):
            self.stub(tool, "exit 0")
        self.stub("vault", "exit 0")
        self.stub("curl", """
while [ $# -gt 0 ]; do
  case "$1" in --cacert) ca=$2; shift ;; -o) out=$2; shift ;; https://*) url=$1 ;; esac
  shift
done
[ "$url" = https://git.example.invalid/sync.sh ] && [ -f "$ca" ] || exit 60
cat > "$out" <<'SYNC'
[ -f "$LABTOOLS_CA" ] || exit 1
mkdir -p "$HOME/.local/bin"
printf '#!/bin/sh\nprintf "password=synthetic\\n"\n' > "$HOME/.local/bin/git-credential-azdo"
chmod +x "$HOME/.local/bin/git-credential-azdo"
SYNC
""")
        for url in ("", "LABTOOLS_SYNC_URL=http://git.example.invalid/sync.sh\n"):
            env_file.write_text(base + url)
            result = self.command(BASH, script, check=False)
            self.assertIn("Set LABTOOLS_SYNC_URL", result.stderr)
            self.assertFalse(marker.exists())
        env_file.write_text(base + "LABTOOLS_SYNC_URL=https://git.example.invalid/sync.sh\n")
        self.command(BASH, script)
        self.assertTrue(marker.exists())
        self.assertEqual(list(self.home.parent.glob("**/labtools-sync.*")), [])


if __name__ == "__main__":
    unittest.main()
