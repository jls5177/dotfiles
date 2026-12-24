#!/usr/bin/env python3
"""Age/chezmoi integration against entirely synthetic identities and homes."""

import errno
import os
from pathlib import Path
import pty
import select
import shutil
import signal
import stat
import subprocess
import tarfile
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
CHEZMOI = shutil.which(os.environ.get("CHEZMOI", "chezmoi"))
BASH = "/bin/bash"


class Isolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dotfiles-private-test-", dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.source = self.repo / "home"
        self.source.mkdir()
        self.home = self.base / "home"
        self.home.mkdir()
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.cfg = self.base / "config" / "chezmoi.yaml"
        self.state = self.cfg.parent / "chezmoistate.boltdb"
        self.identity = self.home / ".config/chezmoi/age-identity.txt"
        self.env = {
            "HOME": str(self.home), "USER": "test-dotfiles",
            "PATH": f"{self.bin}:{Path(CHEZMOI).parent}:{os.environ['PATH']}",
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_CACHE_HOME": str(self.base / "cache"),
            "XDG_STATE_HOME": str(self.base / "state"),
            "XDG_DATA_HOME": str(self.base / "data"),
            "TMPDIR": str(self.base), "TERM": "dumb", "LC_ALL": "C",
            "CFG_FILE": str(self.cfg), "SRC_DIR": str(self.repo),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(self.home / ".gitconfig"),
        }
        shutil.copytree(ROOT / "scripts", self.repo / "scripts")
        for name in (".chezmoi.yaml.tmpl",):
            shutil.copy2(ROOT / "home" / name, self.source / name)
        shutil.copytree(ROOT / "home/.chezmoitemplates", self.source / ".chezmoitemplates")
        shutil.copy2(ROOT / ".chezmoiroot", self.repo / ".chezmoiroot")
        shutil.copy2(ROOT / "Makefile", self.repo / "Makefile")
        subprocess.run(["git", "init", "-q", self.repo], env=self.env, check=True)
        self.stub("brew", "exit 0")
        self.stub("cc", "exit 0")
        shutil.copy2(ROOT / "home/.chezmoiignore", self.source / ".chezmoiignore")

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
        return path

    def command(self, *args, check=True, input=None, cwd=None):
        result = subprocess.run([str(arg) for arg in args], env=self.env, cwd=cwd or self.home,
                                text=True, capture_output=True, input=input, timeout=20)
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def tty(self, *args, answers=(), prompt=b"TEST_AGE_PROMPT", check=True):
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.home)
            os.execvpe(str(args[0]), [str(arg) for arg in args], self.env)
        output = b""
        sent = 0
        deadline = time.monotonic() + 20
        try:
            while time.monotonic() < deadline:
                ready, _, _ = select.select([fd], [], [], 0.1)
                if not ready:
                    continue
                try:
                    chunk = os.read(fd, 8192)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    break
                if not chunk:
                    break
                output += chunk
                while sent < len(answers) and output.count(prompt) > sent:
                    answer = answers[sent]
                    if answer == "\x03":
                        # The prompt is flushed before the child starts its
                        # read. Give slow emulated children time to get there.
                        time.sleep(0.2)
                        os.write(fd, b"\x03")
                    else:
                        os.write(fd, answer.encode() + b"\r")
                    sent += 1
            else:
                os.killpg(pid, signal.SIGKILL)
                self.fail(f"process waited for an unexpected prompt: {output!r}")
        finally:
            os.close(fd)
            _, status = os.waitpid(pid, 0)
        text = output.decode(errors="replace").replace("\r\n", "\n")
        self.assertEqual(sent, len(answers), text)
        if check:
            self.assertEqual(os.waitstatus_to_exitcode(status), 0, text)
        return os.waitstatus_to_exitcode(status), text

    def wrapper(self, *args, check=True):
        return self.command(BASH, self.repo / "scripts/chez.sh", *args, check=check)

    def raw(self, *args, check=True):
        return self.command(CHEZMOI, "--config", self.cfg, "--source", self.repo,
                            "--destination", self.home, "--persistent-state", self.state,
                            "--cache", self.base / "cache", *args, check=check)


class Secrets(Isolated):
    old_value = "SYNTHETIC_TARGET_SECRET\n"
    new_value = "SYNTHETIC_DESTINATION_VERSION\n"
    target = ".private-data"

    def setUp(self):
        super().setUp()
        self.age = shutil.which("age")
        self.key = self.base / "test-identity"
        self.recipient = self.source / "age-recipients.txt"
        self.encrypted = self.source / "encrypted_private_dot_private-data.age"
        self.bundle = self.source / "key.txt.age"
        self.command("age-keygen", "-o", self.key)
        self.command("age-keygen", "-y", "-o", self.recipient, self.key)
        self.encrypt(self.encrypted, self.old_value)
        self.bundle.write_text("synthetic passphrase bundle; handled only by the stub\n")
        (self.source / "dot_public").write_text("public file\n")
        (self.source / "run_onchange_unlocked.sh.tmpl").write_text(
            '#!/bin/sh\n{{ if eq (includeTemplate "unlocked" .) "true" }}\n'
            'echo completed >> "$HOME/completions"\n{{ end }}\n')
        self.env.update(REAL_AGE=self.age, KEY=str(self.key), BUNDLE=str(self.bundle))
        self.stub("age", '''
case " $* " in
  " -d $BUNDLE "|*" -p "*)
    test -t 0 || { echo 'unexpected non-TTY prompt attempt' >&2; exit 72; }
    echo TEST_AGE_PROMPT
    IFS= read -r answer || exit 72
    [ "$answer" = correct ] || exit 73
    if [ "$#" = 2 ]; then cat "$KEY"; exit; fi
    shift 3; out=$1; shift
    "$REAL_AGE" -a -R "$(dirname "$BUNDLE")/age-recipients.txt" -o "$out" "$1"
    ;;
  *)
    if [ "${FAIL_REKEY_VERIFY:-0}" = 1 ]; then
      case "$*" in *"/plain/identity "*"/new/"*) exit 74 ;; esac
    fi
    exec "$REAL_AGE" "$@" ;;
esac'''.replace("echo TEST_AGE_PROMPT", "echo TEST_AGE_PROMPT >&2"))

    def encrypt(self, path, value):
        self.command(self.age, "-a", "-R", self.recipient, "-o", path, input=value)

    def cache_identity(self):
        self.identity.parent.mkdir(parents=True, exist_ok=True)
        self.identity.write_bytes(self.key.read_bytes())

    def add_seed(self):
        source = self.source / "dot_config/rclone/create_encrypted_private_rclone.conf.age"
        source.parent.mkdir(parents=True, exist_ok=True)
        self.encrypt(source, self.old_value)
        return source, self.home / ".config/rclone/rclone.conf"

    def exact_external(self):
        archive = self.base / "local.tar"
        member = self.base / "current-plugin"
        member.write_text("current\n")
        with tarfile.open(archive, "w") as tar:
            tar.add(member, "plugins/current")
        (self.source / ".chezmoiexternal.toml").write_text(
            f'[".oh-my-zsh"]\ntype = "archive"\nurl = "{archive.as_uri()}"\nexact = true\n')
        obsolete = self.home / ".oh-my-zsh/plugins/fig"
        obsolete.mkdir(parents=True)
        (obsolete / "user-file").write_text("my custom plugin\n")
        return obsolete

    def test_exact_external_pruning_and_unrelated_blocked_directory(self):
        obsolete = self.exact_external()
        blocked = self.home / ".blocked"
        blocked.mkdir()
        (blocked / "saved").touch()
        (self.source / "dot_blocked").write_text("would replace a directory")
        (self.source / "run_after_marker").write_text('#!/bin/sh\ntouch "$HOME/hook-ran"\n')
        result = self.wrapper("apply", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(".blocked", result.stderr)
        self.assertTrue((blocked / "saved").exists())
        self.assertTrue((self.home / ".public").exists())
        self.assertFalse(obsolete.exists())
        self.assertFalse((self.home / "hook-ran").exists())
        paths = list((self.home / ".local/state/dotfiles/backup").glob("*/.oh-my-zsh/plugins/fig/user-file"))
        self.assertEqual([path.read_text() for path in paths], ["my custom plugin\n"])

    def test_pruning_backs_up_edited_recorded_files_only(self):
        obsolete = self.exact_external()
        external = self.source / ".chezmoiexternal.toml"
        config = external.read_text()
        external.unlink()
        old = self.source / "dot_oh-my-zsh/plugins/fig"
        old.mkdir(parents=True)
        for name in ("edited", "unchanged"):
            (old / name).write_text("managed\n")
        self.wrapper("apply")
        (obsolete / "edited").write_text("local edit\n")
        shutil.rmtree(old.parent.parent)
        external.write_text(config)
        self.wrapper("apply")
        self.assertFalse(obsolete.exists())
        backups = self.home / ".local/state/dotfiles/backup"
        self.assertEqual([p.read_text() for p in backups.glob("*/.oh-my-zsh/plugins/fig/edited")],
                         ["local edit\n"])
        self.assertFalse(list(backups.glob("*/.oh-my-zsh/plugins/fig/unchanged")))

    def test_approved_directory_keeps_pending_child_changes(self):
        root = self.source / "private_dot_example"
        root.mkdir()
        (root / "child").write_text("first\n")
        self.wrapper("apply")
        dest = self.home / ".example"
        dest.chmod(0o755)
        (root / "child").write_text("second\n")
        self.tty(BASH, self.repo / "scripts/chez.sh", "apply",
                 answers=("overwrite",), prompt=b"[q]uit")
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)
        self.assertEqual((dest / "child").read_text(), "second\n")
        shutil.rmtree(dest)
        (root / "child").write_text("restored\n")
        self.tty(BASH, self.repo / "scripts/chez.sh", "apply", answers=("o",), prompt=b"[q]uit")
        self.assertEqual((dest / "child").read_text(), "restored\n")

    def test_deliberate_skip_succeeds_runs_hooks_and_prompts_again(self):
        second = self.source / "dot_second"
        second.write_text("managed second\n")
        self.wrapper("apply")
        for name in (".public", ".second"):
            (self.home / name).write_text("local\n")
        (self.source / "run_after_marker").write_text('#!/bin/sh\ntouch "$HOME/hook-ran"\n')
        for answers in (("s", "skip"), ("S",)):
            code, output = self.tty(BASH, self.repo / "scripts/chez.sh", "apply",
                                    answers=answers, prompt=b"[q]uit", check=False)
            self.assertEqual(code, 0, output)
            self.assertEqual(output.count("skipped by request:"), 1)
            self.assertIn(".public, .second", output)
            self.assertTrue((self.home / "hook-ran").exists())
        (self.home / "hook-ran").unlink()
        result = self.wrapper("apply", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.home / "hook-ran").exists())
        (self.home / ".public").write_text("public file\n")
        (self.home / ".second").write_text("managed second\n")
        _, output = self.tty(BASH, self.repo / "scripts/chez.sh", "apply")
        self.assertNotIn("has local changes", output)

    def test_prompt_shortcuts_and_interrupt(self):
        self.wrapper("apply")
        (self.home / ".public").write_text("edit\n")
        script = self.repo / "scripts/chez.sh"
        for answers, expected in ((("\x03",), 130), (("q",), 1), (("d", "O"), 0)):
            code, output = self.tty(BASH, script, "apply", answers=answers,
                                    prompt=b"[q]uit", check=False)
            self.assertEqual(code, expected, output)
            self.assertIn("[d]iff [o]verwrite [O]verwrite all [s]kip [S]kip all [q]uit", output)
            self.assertNotIn("Traceback", output)
        self.assertEqual((self.home / ".public").read_text(), "public file\n")

    def test_oversize_external_removal_is_skipped_without_blocking_other_targets(self):
        obsolete = self.exact_external()
        large = obsolete / "large"
        with large.open("wb") as file:
            file.truncate(64 * 1024 * 1024 + 1)
        result = self.wrapper("apply", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("backup limit", result.stderr)
        self.assertTrue(large.exists())
        self.assertTrue((self.home / ".oh-my-zsh/plugins/current").exists())
        self.assertTrue((self.home / ".public").exists())

    def test_quit_stops_before_any_later_write_or_hook(self):
        self.cache_identity()
        self.wrapper("apply")
        (self.home / ".public").write_text("edited")
        (self.source / "dot_z-later").write_text("later")
        self.encrypt(self.source / "encrypted_dot_z-later-secret.age", self.new_value)
        (self.source / "run_after_marker").write_text('#!/bin/sh\ntouch "$HOME/hook-ran"\n')
        code, output = self.tty(BASH, self.repo / "scripts/chez.sh", "apply",
                                answers=("quit",), prompt=b"[q]uit", check=False)
        self.assertNotEqual(code, 0, output)
        self.assertIn("stopped", output)
        for path in (".z-later", ".z-later-secret", "hook-ran"):
            self.assertFalse((self.home / path).exists(), path)

    def test_publication_recovery_survives_all_secret_commands(self):
        self.cache_identity()
        repo_stage = self.source / ".rekey.interrupted"
        (repo_stage / "old").mkdir(parents=True)
        (repo_stage / "old/0").write_bytes(self.encrypted.read_bytes())
        (repo_stage / "publication-started").touch()
        key_stage = self.identity.parent / ".rekey-identity.interrupted"
        key_stage.mkdir()
        (key_stage / "identity").write_bytes(self.key.read_bytes())
        for cmd in ("lock", "unlock", "rekey"):
            result = self.command(BASH, self.repo / "scripts/secrets.sh", cmd, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(str(repo_stage), result.stderr)
            self.assertTrue((repo_stage / "old/0").exists())
            self.assertTrue((key_stage / "identity").exists())
        (repo_stage / "publication-started").unlink()
        # A legacy staging directory with backups but no marker is ambiguous.
        result = self.command(BASH, self.repo / "scripts/secrets.sh", "lock", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((repo_stage / "old/0").exists())
        # New staging explicitly identifies itself as pre-publication.
        (repo_stage / "transaction-v1").touch()
        self.command(BASH, self.repo / "scripts/secrets.sh", "lock")
        self.assertFalse(repo_stage.exists())

    def test_save_secret_updates_seed_and_adds_private_source_without_unlock(self):
        source, seed = self.add_seed()
        seed.parent.mkdir(parents=True)
        seed.write_text("refreshed synthetic credentials\n")
        result = self.command("make", "save-secret", f"FILE={seed}", cwd=self.repo)
        self.assertNotIn("refreshed synthetic credentials", result.stdout + result.stderr)
        self.assertEqual(self.command(self.age, "-d", "-i", self.key, source).stdout, seed.read_text())
        new = self.home / ".config/dotfiles/local.env"
        new.parent.mkdir()
        new.write_text("NEW=synthetic\n")
        self.command("make", "save-secret", f"FILE={new}", cwd=self.repo)
        stored = self.source / "dot_config/dotfiles/encrypted_private_local.env.age"
        self.assertEqual(self.command(self.age, "-d", "-i", self.key, stored).stdout, new.read_text())
        self.assertFalse(self.identity.exists())
        previous = source.read_bytes()
        self.stub("age", 'printf "partial ciphertext"; exit 91')
        result = self.command("make", "save-secret", f"FILE={seed}", cwd=self.repo, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(source.read_bytes(), previous)
        self.assertFalse(list(source.parent.glob(".save-secret.*")))

    def test_save_secret_names_map_to_original_or_leave_nothing(self):
        for name in ("readonly_tok", "private_x/value", ".dot_file", "literal_x/value", "dot_file"):
            with self.subTest(name=name):
                path = self.home / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("synthetic secret\n")
                before = set(self.source.rglob("*"))
                result = self.command("make", "save-secret", f"FILE={path}", cwd=self.repo, check=False)
                additions = set(self.source.rglob("*")) - before
                if result.returncode:
                    self.assertFalse(additions)
                else:
                    saved, = (candidate for candidate in additions if candidate.is_file())
                    self.assertEqual(self.raw("target-path", saved).stdout.strip(), str(path))

    def test_backup_with_symlinked_home(self):
        actual = self.home
        alias = self.base / "home-alias"
        alias.symlink_to(actual, target_is_directory=True)
        self.env.update(HOME=str(alias), DST_DIR=str(alias))
        (actual / ".public").write_text("preexisting\n")
        self.wrapper("apply")
        items = list((actual / ".local/state/dotfiles/backup").glob("*/.public"))
        self.assertEqual([item.read_text() for item in items], ["preexisting\n"])

    def test_legacy_terminal_upgrade_then_silent_noop(self):
        # Take only public files from the old revision; the fixture has its own age bundle.
        for name in ("dot_gitconfig", "dot_zshrc.tmpl"):
            (self.source / name).write_text(self.command(
                "git", "show", f"8e503dd:home/{name}", cwd=ROOT).stdout)
        obsolete = self.exact_external()
        old_plugin = self.source / "dot_oh-my-zsh/plugins/rbfu"
        old_plugin.mkdir(parents=True)
        (old_plugin / "recorded").write_text("previously managed\n")
        external = self.source / ".chezmoiexternal.toml"
        external_text = external.read_text()
        external.unlink()
        _, seed = self.add_seed()
        self.cache_identity()
        apply_script = self.repo / "scripts/chez_apply.py"
        updated_apply = apply_script.read_text()
        apply_script.write_text(self.command("git", "show", "cfa62c2:scripts/chez_apply.py", cwd=ROOT).stdout)
        try:
            self.wrapper("apply")
        finally:
            apply_script.write_text(updated_apply)
        shutil.rmtree(old_plugin)
        shutil.rmtree(old_plugin.parent.parent)
        external.write_text(external_text)
        seed.write_text("synthetic refreshed token\n")
        for path in (self.home / ".gitconfig", self.home / ".zshrc"):
            path.write_text(f"locally edited {path.name}\n")
        ssh = self.home / ".ssh/config"
        ssh.parent.mkdir()
        tool = "Host vm\n  Port 1234\n# <<< wavespace managed <<<\n"
        ssh.write_text("# >>> wavespace managed >>>\n" + tool)
        hook = self.source / "run_after_80_ssh-include.sh.tmpl"
        shutil.copy2(ROOT / "home" / hook.name, hook)
        (self.source / "run_onchange_after_81_fixture.sh").write_text(
            '#!/bin/sh\nprintf "once\\n" >> "$HOME/fixture-hooks"\n')
        legacy = ("data:\n  name: Synthetic Owner\n  email: owner@microsoft.com\n"
                  "  config_state: {headless: true, minimal: false}\n  osid: darwin\n")
        self.cfg.write_text(legacy)
        code, output = self.tty(BASH, self.repo / "scripts/chez.sh", "apply",
                                answers=("overwrite all",), prompt=b"[q]uit")
        self.assertEqual(code, 0)
        self.assertIn("migrating saved configuration", output)
        self.assertNotIn("TEST_AGE_PROMPT", output)
        self.assertFalse(obsolete.exists())
        self.assertFalse((self.home / ".oh-my-zsh/plugins/rbfu").exists())
        self.assertEqual(ssh.read_text(), "Include ~/.ssh/config.d/*.conf\n# >>> wavespace managed >>>\n" + tool)
        self.assertEqual(seed.read_text(), "synthetic refreshed token\n")
        backups = list((self.home / ".local/state/dotfiles/backup").iterdir())
        self.assertEqual(len(backups), 1)
        backup = backups[0]
        for name in (".gitconfig", ".zshrc"):
            self.assertEqual((backup / name).read_text(), f"locally edited {name}\n")
        self.assertFalse((backup / ".oh-my-zsh/plugins/rbfu").exists())
        probe = [ssh, seed, self.home / ".gitconfig", self.home / ".zshrc", self.home / "fixture-hooks"]
        before = [path.stat().st_mtime_ns for path in probe]
        _, output = self.tty(BASH, self.repo / "scripts/chez.sh", "apply")
        self.assertEqual(output, "")
        self.assertEqual([path.stat().st_mtime_ns for path in probe], before)
        self.assertEqual(probe[-1].read_text(), "once\n")

    def test_tty_public_conflict_does_not_hide_encrypted_result(self):
        self.cache_identity()
        self.wrapper("apply")
        (self.home / ".public").write_text("reviewer public edit\n")
        (self.home / self.target).write_text("encrypted conflict sentinel\n")
        (self.source / "dot_other").write_text("public follow-up")
        self.encrypt(self.source / "encrypted_dot_other-secret.age", self.new_value)
        (self.source / "run_after_check-order.sh").write_text(
            '#!/bin/sh\nset -eu\ntest -f "$HOME/.other"\n'
            'test -f "$HOME/.other-secret"\necho after >> "$HOME/apply-order"\n')
        self.env["TERM"] = "dumb"
        rc, output = self.tty(BASH, self.repo / "scripts/chez.sh", "apply",
                              answers=("diff", "skip"), prompt=b"[q]uit", check=False)
        self.assertNotEqual(rc, 0, output)
        self.assertIn("reviewer public edit", output)
        self.assertIn("public", output)
        self.assertIn("encrypted", output)
        self.assertNotIn("encrypted conflict sentinel", output)
        self.assertNotIn(self.new_value.strip(), output)
        self.assertEqual((self.home / ".other").read_text(), "public follow-up")
        self.assertEqual((self.home / ".other-secret").read_text(), self.new_value)
        self.assertFalse((self.home / "apply-order").exists())
        self.assertEqual((self.home / "completions").read_text(), "completed\n")

    def test_first_overwrite_backs_up_only_unrecorded_changes(self):
        self.wrapper("apply")
        (self.home / ".public").write_text("recorded edit")
        (self.source / "dot_new").write_text("new contents")
        new = self.home / ".new"
        new.write_text("preexisting contents")
        new.chmod(0o640)
        (self.source / "symlink_dot_link").write_text(".new")
        (self.home / ".link").symlink_to(".public")
        (self.source / "dot_same").write_text("same")
        same = self.home / ".same"
        same.write_text("same")
        same.chmod((self.home / ".public").stat().st_mode & 0o777)
        result = self.wrapper("apply", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("backup", result.stderr)
        snapshots = list((self.home / ".local/state/dotfiles/backup").iterdir())
        self.assertEqual(len(snapshots), 1)
        snapshot = snapshots[0]
        self.assertEqual(stat.S_IMODE(snapshot.stat().st_mode), 0o700)
        self.assertEqual({item.name for item in snapshot.iterdir()}, {".new", ".link"})
        self.assertEqual((snapshot / ".new").read_text(), "preexisting contents")
        self.assertEqual(stat.S_IMODE((snapshot / ".new").stat().st_mode), 0o640)
        self.assertEqual(os.readlink(snapshot / ".link"), ".public")
        self.assertEqual(new.read_text(), "new contents")
        self.wrapper("apply", check=False)
        self.assertEqual(list(snapshot.parent.iterdir()), snapshots)

    def test_seed_never_touches_existing_file_and_is_skipped_by_locked_cat(self):
        _, seed = self.add_seed()
        self.assertEqual(self.wrapper("cat", seed).stdout, "")
        self.cache_identity()
        self.wrapper("apply")
        self.assertEqual(seed.read_text(), self.old_value)
        seed.write_text("test token refresh")
        seed.chmod(0o640)
        before = seed.stat().st_mtime_ns
        self.wrapper("apply")
        self.assertEqual(seed.read_text(), "test token refresh")
        self.assertEqual((seed.stat().st_mtime_ns, stat.S_IMODE(seed.stat().st_mode)), (before, 0o640))
        self.assertNotIn("rclone.conf", self.wrapper("status").stdout)

    def test_rotated_recipient_counts_as_locked(self):
        self.cache_identity()
        self.wrapper("apply")
        rotated = self.base / "rotated"
        self.command("age-keygen", "-pq", "-o", rotated)
        self.recipient.unlink()
        self.command("age-keygen", "-y", "-o", self.recipient, rotated)
        self.encrypted.unlink()
        self.encrypt(self.encrypted, self.new_value)
        for cmd in ("apply", "status"):
            result = self.wrapper(cmd)
            self.assertEqual(result.stderr.count("run make unlock"), 1)
        self.assertEqual((self.home / self.target).read_text(), self.old_value)

    def test_stale_age_lock_and_locked_rekey_from_home(self):
        source, seed = self.add_seed()
        self.wrapper("init")
        seed.parent.mkdir(parents=True)
        seed.write_text("current seed")
        (self.home / self.target).write_text("current other secret")
        self.identity.parent.mkdir(parents=True, exist_ok=True)
        lock = self.identity.parent / ".age-operation"
        lock.mkdir()
        (lock / "owner").write_text("999999 Thu Jan 1 00:00:00 1970\n")
        leftovers = [self.source / ".rekey.stale",
                     self.identity.parent / ".age-identity.stale",
                     self.identity.parent / ".rekey-identity.stale"]
        for path in leftovers:
            path.mkdir()
            (path / "old").write_text("synthetic residue")
        _, output = self.tty(BASH, self.repo / "scripts/secrets.sh", "rekey", answers=("correct",))
        self.assertIn("stale", output)
        self.assertFalse(any(path.exists() for path in leftovers))
        self.assertEqual(self.command(self.age, "-d", "-i", self.identity, source).stdout, "current seed")
        for path in leftovers:
            path.mkdir()
        self.command(BASH, self.repo / "scripts/secrets.sh", "lock")
        self.assertFalse(any(path.exists() for path in leftovers))
        self.assertFalse(self.identity.exists())

    def test_locked_no_read_with_pipe_or_controlling_tty(self):
        for args in (("init",), ("apply",), ("status",), ("diff",),
                     ("verify",), ("cat", self.target)):
            with self.subTest(args=args):
                result = self.wrapper(*args)
                self.assertEqual((result.stdout + result.stderr).count("run make unlock"), 1)
                _, output = self.tty(BASH, self.repo / "scripts/chez.sh", *args)
                self.assertEqual(output.count("run make unlock"), 1)
                self.assertNotIn("TEST_AGE_PROMPT", output)
        self.assertTrue((self.home / ".public").exists())
        self.assertFalse((self.home / self.target).exists())
        self.assertFalse((self.home / "completions").exists())
        args = ("cat", self.target)
        result = self.raw(*args, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("run make unlock", result.stderr)

    def test_bash32_init_without_arguments_and_dryrun_exclusions(self):
        # Bash 3.2 + ASK uses an empty init argument array.
        self.env["ASK"] = "1"
        self.cache_identity()
        self.cfg.parent.mkdir()
        self.stub("chezmoi", """
[ "$5" = --debug=false ] || exit 3
printf 'initialized\\n' > "$CFG_FILE"
""")
        self.wrapper("init")
        self.assertTrue(self.cfg.exists())
        (self.bin / "chezmoi").unlink()
        self.identity.unlink()
        self.env.pop("ASK")
        self.cfg.unlink()
        self.env["DRYRUN"] = "true"
        preview = self.command("make", "apply", cwd=self.repo)
        self.assertIn("DRYRUN chezmoi", preview.stdout)
        self.assertNotIn("Installing required tools", preview.stdout)
        self.assertFalse(self.cfg.exists())
        self.assertFalse((self.home / ".public").exists())
        preview = self.wrapper("diff", "--exclude", "externals", "--exclude=scripts")
        self.assertEqual(preview.stdout.count("--exclude"), 1)
        for name in ("externals", "scripts", "encrypted"):
            self.assertIn(name, preview.stdout)

    def test_wrong_passphrase_then_idempotent_unlock_and_lock(self):
        script = self.repo / "scripts/secrets.sh"
        result = self.command(BASH, script, "unlock", check=False)
        self.assertNotEqual(result.returncode, 0)
        code, output = self.tty(BASH, script, "unlock", answers=("incorrect",), check=False)
        self.assertNotEqual(code, 0, output)
        self.assertEqual(list(self.identity.parent.iterdir()), [])
        self.wrapper("apply")
        self.tty(BASH, script, "unlock", answers=("correct",))
        self.assertEqual(stat.S_IMODE(self.identity.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.identity.parent.stat().st_mode), 0o700)
        deployed = self.home / self.target
        self.assertEqual(deployed.read_text(), self.old_value)
        before = deployed.stat().st_mtime_ns
        result = self.command(BASH, script, "unlock")
        self.assertIn("already unlocked", result.stdout)
        self.wrapper("apply")
        self.assertEqual(deployed.stat().st_mtime_ns, before)
        self.assertEqual((self.home / "completions").read_text(), "completed\n")
        self.command(BASH, script, "lock")
        self.assertFalse(self.identity.exists())
        self.assertEqual(deployed.read_text(), self.old_value)

    def test_status_and_diff_never_print_either_secret(self):
        self.tty(BASH, self.repo / "scripts/secrets.sh", "unlock", answers=("correct",))
        (self.home / self.target).write_text(self.new_value)
        (self.home / ".public").write_text("changed public file\n")
        self.env["VERBOSE"] = "2"
        for cmd in ("diff", "status"):
            result = self.wrapper(cmd, "--verbose", "--debug")
            output = result.stdout + result.stderr
            self.assertIn(self.target, output)
            self.assertNotIn(self.old_value.strip(), output)
            self.assertNotIn(self.new_value.strip(), output)
            self.assertNotIn("diff --git a/.private-data", output)
        self.assertIn("changed public file", self.wrapper("diff").stdout)

    def test_rekey_rollback_and_full_length_pq_recipient(self):
        script = self.repo / "scripts/secrets.sh"
        self.tty(BASH, script, "unlock", answers=("correct",))
        (self.home / self.target).write_text(self.new_value)
        paths = self.bundle, self.recipient, self.encrypted, self.identity
        before = [path.read_bytes() for path in paths]
        self.env["FAIL_REKEY_VERIFY"] = "1"
        code, output = self.tty(BASH, script, "rekey", self.target,
                                answers=("correct",), check=False)
        self.assertNotEqual(code, 0, output)
        self.assertIn("Verification failed", output)
        self.assertEqual([path.read_bytes() for path in paths], before)
        self.assertEqual(list(self.source.glob(".rekey.*")), [])
        self.assertEqual(list(self.identity.parent.iterdir()), [self.identity])
        self.env.pop("FAIL_REKEY_VERIFY")
        self.env["FAIL_REKEY_RENAME"] = self.bundle.name
        self.stub("mv", '''
case "$*" in *"/new/"*"/$FAIL_REKEY_RENAME") exit 75 ;; esac
exec /bin/mv "$@"
''')
        code, output = self.tty(BASH, script, "rekey", self.target,
                                answers=("correct",), check=False)
        self.assertNotEqual(code, 0, output)
        self.assertEqual([path.read_bytes() for path in paths], before)
        self.assertEqual(list(self.source.glob(".rekey.*")), [])
        self.assertEqual(list(self.identity.parent.iterdir()), [self.identity])
        (self.bin / "mv").unlink()
        self.env.pop("FAIL_REKEY_RENAME")
        self.tty(BASH, script, "rekey", self.target, answers=("correct",))
        self.assertTrue(self.recipient.read_text().startswith("age1pq1"))
        self.assertGreater(len(self.recipient.read_text()), 1900)
        self.assertEqual(self.wrapper("cat", self.target).stdout, self.new_value)
        fresh = self.home / ".new-secret"
        fresh.write_text("other synthetic secret\n")
        self.raw("add", "--encrypt", fresh)
        fresh.unlink()
        self.wrapper("apply", "--force")
        self.assertEqual(fresh.read_text(), "other synthetic secret\n")

    def test_removed_ssh_sources_leave_destinations_intact(self):
        ssh_source = self.source / "private_dot_ssh"
        ssh_source.mkdir()
        for name in ("id_ecdsa_msft", "id_rsa_msft", "id_rsa_personal"):
            self.encrypt(ssh_source / f"encrypted_private_{name}.age", f"synthetic {name}\n")
            (ssh_source / f"private_{name}.pub").write_text(f"synthetic public {name}\n")
        for kind in ("rsa", "ecdsa"):
            for suffix in ("", ".pub"):
                (ssh_source / f"symlink_id_{kind}{suffix}").write_text(f"id_{kind}_msft{suffix}")
        self.tty(BASH, self.repo / "scripts/secrets.sh", "unlock", answers=("correct",))
        ssh = self.home / ".ssh"
        before = {path.name: os.readlink(path) if path.is_symlink() else path.read_bytes()
                  for path in ssh.iterdir()}
        self.assertEqual(len(before), 10)
        for path in ssh_source.iterdir():
            path.unlink()
        shutil.copytree(ROOT / "home/private_dot_ssh", ssh_source, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("*encrypted_*"))
        for name in before:
            self.assertNotIn(f".ssh/{name}\n", self.wrapper("managed").stdout)
        self.wrapper("apply")
        for name, content in before.items():
            path = ssh / name
            self.assertEqual(os.readlink(path) if path.is_symlink() else path.read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
