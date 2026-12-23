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
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
CHEZMOI = shutil.which(os.environ.get("CHEZMOI", "chezmoi"))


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
            "TMPDIR": str(self.base), "TERM": "xterm", "LC_ALL": "C",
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
        (self.source / ".chezmoiignore").write_text("key.txt.age\nage-recipients.txt\n")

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

    def tty(self, *args, answers=(), check=True):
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
                while sent < len(answers) and output.count(b"TEST_AGE_PROMPT") > sent:
                    os.write(fd, answers[sent].encode() + b"\n")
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
        return self.command("bash", self.repo / "scripts/chez.sh", *args, check=check)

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

    def test_locked_no_read_with_pipe_or_controlling_tty(self):
        for args in (("init",), ("apply",), ("status",), ("diff",),
                     ("verify",), ("cat", self.target)):
            with self.subTest(args=args):
                result = self.wrapper(*args)
                self.assertEqual((result.stdout + result.stderr).count("run make unlock"), 1)
                _, output = self.tty("bash", self.repo / "scripts/chez.sh", *args)
                self.assertEqual(output.count("run make unlock"), 1)
                self.assertNotIn("TEST_AGE_PROMPT", output)
        self.assertTrue((self.home / ".public").exists())
        self.assertFalse((self.home / self.target).exists())
        self.assertFalse((self.home / "completions").exists())
        args = ("cat", self.target)
        result = self.raw(*args, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("run make unlock", result.stderr)

    def test_dryrun_and_single_exclusion_flag(self):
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
        result = self.command("bash", script, "unlock", check=False)
        self.assertNotEqual(result.returncode, 0)
        code, output = self.tty("bash", script, "unlock", answers=("incorrect",), check=False)
        self.assertNotEqual(code, 0, output)
        self.assertEqual(list(self.identity.parent.iterdir()), [])
        self.wrapper("apply")
        self.tty("bash", script, "unlock", answers=("correct",))
        self.assertEqual(stat.S_IMODE(self.identity.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.identity.parent.stat().st_mode), 0o700)
        deployed = self.home / self.target
        self.assertEqual(deployed.read_text(), self.old_value)
        before = deployed.stat().st_mtime_ns
        result = self.command("bash", script, "unlock")
        self.assertIn("already unlocked", result.stdout)
        self.wrapper("apply")
        self.assertEqual(deployed.stat().st_mtime_ns, before)
        self.assertEqual((self.home / "completions").read_text(), "completed\n")
        self.command("bash", script, "lock")
        self.assertFalse(self.identity.exists())
        self.assertEqual(deployed.read_text(), self.old_value)

    def test_status_and_diff_never_print_either_secret(self):
        self.tty("bash", self.repo / "scripts/secrets.sh", "unlock", answers=("correct",))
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
        self.tty("bash", script, "unlock", answers=("correct",))
        (self.home / self.target).write_text(self.new_value)
        paths = self.bundle, self.recipient, self.encrypted, self.identity
        before = [path.read_bytes() for path in paths]
        self.env["FAIL_REKEY_VERIFY"] = "1"
        code, output = self.tty("bash", script, "rekey", self.target,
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
        code, output = self.tty("bash", script, "rekey", self.target,
                                answers=("correct",), check=False)
        self.assertNotEqual(code, 0, output)
        self.assertEqual([path.read_bytes() for path in paths], before)
        self.assertEqual(list(self.source.glob(".rekey.*")), [])
        self.assertEqual(list(self.identity.parent.iterdir()), [self.identity])
        (self.bin / "mv").unlink()
        self.env.pop("FAIL_REKEY_RENAME")
        self.tty("bash", script, "rekey", self.target, answers=("correct",))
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
        self.tty("bash", self.repo / "scripts/secrets.sh", "unlock", answers=("correct",))
        ssh = self.home / ".ssh"
        before = {path.name: os.readlink(path) if path.is_symlink() else path.read_bytes()
                  for path in ssh.iterdir()}
        self.assertEqual(len(before), 10)
        for path in ssh_source.iterdir():
            path.unlink()
        shutil.copytree(ROOT / "home/private_dot_ssh", ssh_source, dirs_exist_ok=True)
        for name in before:
            self.assertNotIn(f".ssh/{name}\n", self.wrapper("managed").stdout)
        self.wrapper("apply")
        for name, content in before.items():
            path = ssh / name
            self.assertEqual(os.readlink(path) if path.is_symlink() else path.read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
