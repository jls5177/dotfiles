#!/usr/bin/env python3
"""Behavior tests with a private filesystem and simulated macOS commands."""
import errno
import fcntl
import json
import os
from pathlib import Path
import plistlib
import pty
import pwd
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "home/scripts/executable_mac-workspace"
UUID = "A98CA64D-A481-4BD6-8972-FBF79206C0F2"
PENDING = "mac-workspace.pending.workspace"
ENCRYPT_PENDING = f"mac-workspace.pending-encrypt.{UUID}"
AGENTS = ["/System/Library/CoreServices/APFSUserAgent", "/System/Library/CoreServices/CSUserAgent"]
SECURITY = "/usr/bin/security"
STOCK = b"/home\t\tauto_home\t-nobrowse,hidefromfinder"
OD_PATH = r"/Automount/\/home"
OD_NAME = "dsAttrTypeStandard:RecordName"
OD_META = "dsAttrTypeStandard:MetaAutomountMap"
OD_INFO = "dsAttrTypeStandard:AutomountInformation"
FAKE = r'''
import json
import os
from pathlib import Path
import plistlib
import pwd
import shlex
import sys
import time

tool = Path(sys.argv[0]).name
root = Path(sys.argv[0]).absolute().parent.parent
args = sys.argv[1:]
state_file = root / "fake.json"
data = json.loads(state_file.read_text())
volumes, keys = data["volumes"], data["keys"]
agents = ["/System/Library/CoreServices/APFSUserAgent", "/System/Library/CoreServices/CSUserAgent"]
security = "/usr/bin/security"
encrypt_pending = "mac-workspace.pending-encrypt." + data["uuid"]
od_name = "dsAttrTypeStandard:RecordName"
od_meta = "dsAttrTypeStandard:MetaAutomountMap"
od_info = "dsAttrTypeStandard:AutomountInformation"
records = data.setdefault("records", {})

def save():
    state_file.write_text(json.dumps(data))

def log(*details):
    with (root / "calls.jsonl").open("a") as out:
        print(json.dumps([tool, args, list(details)]), file=out)

if tool == "sudo":
    log(dict(os.environ))
    if data.get("refuse_sudo"):
        print("sudo: first diagnostic\nsudo: second diagnostic", end="", file=sys.stderr)
        sys.exit(1)
    if data.get("sudo_tty_prompt"):
        print("sudo: pre-start diagnostic", end="", file=sys.stderr, flush=True)
        with open("/dev/tty", "r+b", buffering=0) as tty:
            tty.write(b"FAKE sudo password: ")
            assert os.read(tty.fileno(), 1) == b"\n"
    if args[0] == "-A":
        args = args[1:]
    assert args[:3] == ["/bin/bash", "-p", "-c"], args[:3]
    change = data.get("sudo_change", {})
    if "uuid" in change:
        volumes[0]["APFSVolumeUUID"] = change["uuid"]
        keys[change["uuid"]] = keys.pop(data["uuid"])
        save()
    if "synthetic" in change:
        (root / "etc/synthetic.conf").write_text(change["synthetic"])
    if "state" in change:
        (root / "Library/Application Support/mac-workspace/volume.workspace").write_text(change["state"])
    os.environ.update(SUDO_USER=pwd.getpwuid(os.getuid()).pw_name, SUDO_UID=str(os.getuid()))
    os.environ.update(data.get("sudo_identity", {}))
    os.execv(args[0], args)

def plist(value):
    sys.stdout.buffer.write(plistlib.dumps(value))

def stdin_pass():
    line = sys.stdin.read()
    assert line.endswith("\n") and line.count("\n") == 1
    return line[:-1]

def by_uuid(uuid):
    return next(v for v in volumes if v["APFSVolumeUUID"] == uuid)

def complete_home():
    home = records.get("/home", {})
    return home.get(od_meta) == ["auto_master"] and home.get(od_info) == ["-null"]

if tool == "diskutil":
    if args[:2] == ["info", "-plist"]:
        log()
        if args[2] == "/":
            plist({"APFSContainerReference": data["container"]})
        else:
            vol = next(v for v in volumes if v["DeviceIdentifier"] == args[2])
            plist({"VolumeUUID": vol["APFSVolumeUUID"],
                   "FilesystemName": vol.get("filesystem", "Case-sensitive APFS"),
                   "MountPoint": vol.get("mount", "/Volumes/" + vol["Name"])})
    elif args[:3] == ["apfs", "list", "-plist"]:
        log()
        containers = [{"ContainerReference": data["container"],
                       "Volumes": volumes}]
        external = {"ContainerReference": "disk31", "Volumes": data["other"]}
        if len(args) == 3:
            containers.append(external)
        else:
            assert args[3:] == [data["container"]], args
        plist({"Containers": containers})
    elif args[:2] == ["apfs", "addVolume"]:
        assert args[2:6] == [data["container"], "Case-sensitive APFS", "workspace",
                             "-stdinpassphrase"], args
        secret = stdin_pass()
        log("add", secret == keys.get(data["pending"], {}).get("secret"))
        if data.get("fail_add"):
            sys.exit(1)
        volumes.append({"Name": args[4], "APFSVolumeUUID": data["uuid"],
                        "DeviceIdentifier": data["container"] + "s8", "Roles": [],
                        "FileVault": True, "secret": secret})
        (root / "Volumes" / args[4]).mkdir()
        save()
        if data.get("interrupt_add"):
            sys.exit(1)
    elif args[:2] == ["apfs", "unlockVolume"]:
        assert args[3:] == ["-user", args[2], "-verify", "-stdinpassphrase"], args
        correct = by_uuid(args[2]).get("secret") == stdin_pass()
        if data.get("verify_delay"):
            data["verify_delay"] -= 1
            save()
            correct = False
        log("verify", correct)
        sys.exit(0 if correct else 1)
    elif args[:2] == ["apfs", "encryptVolume"]:
        assert args[3:] == ["-user", "disk", "-stdinpassphrase"], args
        secret = stdin_pass()
        log("encrypt", secret == keys.get(args[2], {}).get("secret")
            == keys.get(encrypt_pending, {}).get("secret"))
        if data.get("fail_encrypt"):
            sys.exit(1)
        volume = by_uuid(args[2])
        volume.update(FileVault=True, secret=secret)
        save()
        if data.get("interrupt_encrypt"):
            sys.exit(1)
    else:
        raise AssertionError(args)
elif tool == "security":
    if args and args[0] == "dump-keychain":
        log()
        assert args == ["dump-keychain", "-a", str(root / "Library/Keychains/System.keychain")]
        def dump(account, service, trusted, key=None):
            print(f'keychain: "{args[-1]}"')
            print('class: "genp"')
            print('attributes:')
            print(f'    "acct"<blob>="{account}"')
            print(f'    "svce"<blob>="{service}"')
            if key:
                print(f'    0x00000007 <blob>="{key["label"]}"')
                print(f'    "icmt"<blob>="{key["comment"]}"')
            if key and key.get("acl") == "unknown":
                print("access: <unknown>")
                return
            has_any = key is not None and "any_acl" in key
            print(f"access: {4 if has_any else 3} entries")
            print("""    entry 0:
        authorizations (1): encrypt
        applications: <null>
    entry 1:
        authorizations (6): decrypt derive export_clear export_wrapped mac sign
        don't-require-password
        description: workspace""")
            if trusted is None:
                print("        applications: <null>")
            else:
                print(f"        applications ({len(trusted)}):")
                for i, app in enumerate(trusted):
                    print(f"            {i}: {app} (OK)")
            print("""    entry 2:
        authorizations (1): change_acl
        applications (1):
            0: /usr/bin/security (OK)""")
            if has_any:
                print("""    entry 3:
        authorizations (1): any""")
                if key["any_acl"] is None:
                    print("        applications: <null>")
                else:
                    print("        applications (1):\n            0: /usr/bin/security (OK)")
        dump(data["uuid"], "unrelated-service", None)
        for item, key in keys.items():
            dump(item, item, key["trusted"], key)
        dump("unrelated-account", data["uuid"], [security])
        sys.exit(0)
    if args == ["-i"]:
        argv = shlex.split(sys.stdin.read())
        assert argv[0] == "add-generic-password" and "-U" not in argv and "-A" not in argv
        item = argv[argv.index("-s") + 1]
        assert argv[argv.index("-a") + 1] == item
        assert argv[-1] == str(root / "Library/Keychains/System.keychain")
        log("store", item)
        trusted = [argv[i + 1] for i, flag in enumerate(argv) if flag == "-T"]
        log("trust", item, trusted)
        assert trusted == ([security] if item in (data["pending"], encrypt_pending) else agents)
        strict_result = data.get("strict_write") if item == data["uuid"] else None
        if not data.get("fail_store") and strict_result != "drop" and item not in keys:
            keys[item] = {field: argv[argv.index(flag) + 1] for field, flag in
                          [("secret", "-w"), ("kind", "-D"), ("label", "-l"),
                           ("comment", "-j")]}
            keys[item]["trusted"] = trusted
            if strict_result == "mis-acl":
                keys[item]["any_acl"] = [security]
            save()
        sys.exit(0)  # security -i can report success even if its command failed.
    item = args[args.index("-s") + 1]
    log("read" if "-w" in args else args[0], item)
    if item not in keys:
        sys.exit(44)
    key = keys[item]
    for flag, field in [("-D", "kind"), ("-l", "label")]:
        if flag in args and args[args.index(flag) + 1] != key[field]:
            sys.exit(44)
    if args[0] == "delete-generic-password":
        if data.get("fail_delete"):
            sys.exit(1)
        del keys[item]
        save()
    elif "-w" in args:
        if key["trusted"] is not None and security not in key["trusted"]:
            if not data.get("allow_once"):
                sys.exit(36)
            data["allow_once"] = False
            save()
        print(key["secret"])
    else:
        print('    "icmt"<blob>="' + key["comment"] + '"')
elif tool == "dscl":
    log()
    if args[:4] == ["-plist", ".", "-readall", "/Automount"]:
        assert args[4:] == [od_name, od_meta, od_info]
        plist([{od_name: [name], **attrs} for name, attrs in records.items()])
    elif args == [".", "-read", "/Users/" + data["user"], "NFSHomeDirectory"]:
        print("NFSHomeDirectory: /Users/" + data["user"])
    elif args[:2] in ([".", "-create"], [".", "-delete"]):
        create = args[1] == "-create"
        path = args[2]
        assert path == r"/Automount/\/home", args
        if not create:
            if len(args) == 4:
                del records["/home"][args[3]]
            else:
                link = root / "System/Volumes/Data/home" / data["user"]
                log("delete-home-record", link.is_symlink())
                del records["/home"]
        else:
            record = records.setdefault("/home", {})
            if len(args) > 3:
                attr, value = args[3:]
                if attr == od_meta:
                    assert record.get(od_info) == ["-null"]
                    if data.get("interrupt_meta"):
                        sys.exit(1)
                record[attr] = [value]
        save()
    else:
        raise AssertionError(args)
elif tool == "mount":
    log()
    default = [] if complete_home() else ["/System/Volumes/Data/home"]
    for point in data.get("autofs", default):
        print(f"map auto_home on {root}{point} (autofs, automounted, nobrowse)")
elif tool == "automount":
    log()
    assert args == ["-vc"]
    if not data.get("busy"):
        active = not complete_home()
        if active and data.get("block_restore"):
            sys.exit(1)
        data["autofs"] = ["/System/Volumes/Data/home"] if active else []
        save()
    if data.get("automount_error") or data.get("busy"):
        sys.exit(1)
elif tool == "chown":
    log()
    assert Path(args[-1]).is_relative_to(root)
    if data.get("pause_staging") and Path(args[-1]).name.startswith(".mac-workspace."):
        (root / "paused").touch()
        deadline = time.monotonic() + 10
        while not (root / "resume").exists():
            assert time.monotonic() < deadline, "setup was not resumed"
            time.sleep(0.01)
    if data.get("interrupt_staging") and Path(args[-1]).name.startswith(".mac-workspace."):
        import signal
        signal.signal(signal.SIGINT, lambda *_: None)
        signal.signal(signal.SIGTERM, lambda *_: None)
        (root / "staging-ready").touch()
        time.sleep(2)
    if args[-1].endswith("/Volumes/workspace") and data.get("fail_volume_chown"):
        sys.exit(1)
else:
    raise AssertionError(tool)
'''


@unittest.skipUnless(sys.platform == "darwin" and os.geteuid() != 0,
                     "requires stock macOS tools and a non-root user")
class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="workspace-test-", dir=ROOT / "tests")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.user = pwd.getpwuid(os.getuid()).pw_name
        self.env = {"MAC_WORKSPACE_TEST_ROOT": str(self.root), "TMPDIR": str(self.root),
                    "HOME": str(self.root)}
        for directory in ("bin", "private/etc", "Library/Application Support", "Volumes",
                          "System/Volumes/Data", f"Users/{self.user}"):
            (self.root / directory).mkdir(parents=True)
        (self.root / "etc").symlink_to("private/etc")
        self.synth = self.root / "etc/synthetic.conf"
        self.auto = self.root / "etc/auto_master"
        self.auto.write_bytes(b"# automount\n" + STOCK + b"\n/net -hosts\n")
        self.home_link = self.root / "System/Volumes/Data/home" / self.user
        self.state = self.root / "Library/Application Support/mac-workspace"
        self.log = self.root / "calls.jsonl"
        self.data_path = self.root / "fake.json"
        self.data_path.write_text(json.dumps({
            "container": "disk87", "uuid": UUID, "pending": PENDING,
            "volumes": [], "other": [], "keys": {}, "user": self.user,
        }))
        for command in ("diskutil", "security", "dscl", "mount", "automount",
                        "chown", "sudo"):
            path = self.root / "bin" / command
            path.write_text(f"#!{sys.executable}\n" + FAKE)
            path.chmod(0o755)

    def configure(self, **fields):
        self.data_path.write_text(json.dumps({**self.data(), **fields}))

    def data(self):
        return json.loads(self.data_path.read_text())

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def operations(self):
        return [details for tool, args, details in self.calls()
                if details and details[0] in ("store", "read", "add", "verify",
                                               "encrypt", "delete-generic-password")]

    def run_tool(self, *args, ok=True, elevations=None):
        before = len(self.calls())
        result = subprocess.run(["/bin/bash", TOOL, *args], env=self.env, cwd=self.root,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        if elevations is None:
            elevations = int(bool(args) and "--dry-run" not in args and
                             args[0] in ("setup", "encrypt", "passphrase", "uninstall"))
        self.assertEqual(sum(tool == "sudo" for tool, _, _ in self.calls()[before:]),
                         elevations, args)
        return result

    def install_volume(self, encrypted=True, secret="existing-test-pass", key=True, **fields):
        vol = {"Name": "workspace", "APFSVolumeUUID": UUID, "DeviceIdentifier": "disk87s8",
               "Roles": [], "FileVault": encrypted, "secret": secret, **fields}
        (self.root / "Volumes/workspace").mkdir(exist_ok=True)
        keys = {UUID: {"secret": secret, "kind": "Encrypted Volume Password",
                       "label": "workspace", "comment": "",
                       "trusted": [*AGENTS, SECURITY]}} if key else {}
        self.configure(volumes=[vol], keys=keys)

    def assert_private(self, secret, *results):
        self.assertRegex(secret, r"^[0-9a-f]{96}$")
        self.assert_not_in_elevation(secret)
        for _, args, _ in self.calls():
            self.assertTrue(all(secret not in arg for arg in args))
        for result in results:
            self.assertNotIn(secret, result.stdout + result.stderr)

    def assert_not_in_elevation(self, secret):
        for tool, args, details in self.calls():
            if tool == "sudo":
                self.assertFalse(any(secret in arg for arg in args))
                self.assertFalse(any(secret in key or secret in value
                                     for key, value in details[0].items()))

    def test_askpass_refusal_does_not_start_or_retry_operation(self):
        self.configure(refuse_sudo=True)
        before = self.data()
        self.env["SUDO_ASKPASS"] = str(self.root / "bin/askpass")
        result = self.run_tool("setup", "--link", "work", "--home", ok=False)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.splitlines(),
                         ["sudo: first diagnostic", "sudo: second diagnostic",
                          "mac-workspace: Elevation did not start; no changes were made."])
        self.assertEqual(self.data(), before)
        self.assertFalse(self.state.exists() or self.synth.exists() or self.home_link.is_symlink())
        self.assertFalse(any(tool in ("security", "chown", "automount")
                             for tool, _, _ in self.calls()))
        self.assertEqual([args[0] for tool, args, _ in self.calls() if tool == "sudo"], ["-A"])

    def test_sudo_prompt_still_reaches_controlling_terminal(self):
        self.install_volume()
        self.configure(sudo_tty_prompt=True)
        pid, master = pty.fork()
        if pid == 0:
            try:
                os.chdir(self.root)
                os.execve("/bin/bash", ["/bin/bash", str(TOOL), "setup"], self.env)
            finally:
                os._exit(127)
        output = b""
        prompted = False
        deadline = time.monotonic() + 10
        try:
            while time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], max(0, deadline - time.monotonic()))
                if not ready:
                    break
                try:
                    chunk = os.read(master, 4096)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    break
                if not chunk:
                    break
                output += chunk
                if not prompted and b"FAKE sudo password: " in output:
                    prompted = True
                    os.write(master, b"\n")
            done, status = 0, 0
            while time.monotonic() < deadline:
                done, status = os.waitpid(pid, os.WNOHANG)
                if done:
                    break
                time.sleep(0.01)
            if done:
                pid = 0
            self.assertTrue(prompted, output)
            self.assertTrue(done and os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0, output)
            self.assertNotIn(b"pre-start diagnostic", output)
            self.assertNotIn(b"Elevation did not start", output)
            self.assertIn(b"WARNING: The System keychain decrypt ACL", output)
        finally:
            os.close(master)
            if pid:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    def test_passphrase_keeps_stdout_and_secret_out_of_elevation(self):
        secret = "existing-private-test-passphrase"
        self.install_volume(secret=secret)
        result = self.run_tool("passphrase", "workspace")
        self.assertEqual(result.stdout, secret + "\n")
        self.assertNotIn(secret, result.stderr)
        self.assert_not_in_elevation(secret)

    def test_sudo_identity_must_match_before_any_operation(self):
        for identity in ({"SUDO_UID": "0"}, {"SUDO_USER": "other-user"}):
            with self.subTest(identity=identity):
                self.configure(sudo_identity=identity)
                result = self.run_tool("setup", ok=False)
                self.assertIn("Sudo user and UID do not match", result.stderr)
                self.assertFalse(self.state.exists() or self.operations())
                self.assertFalse((self.state.parent / ".mac-workspace-operation.lock").exists())

    def test_setup_rechecks_volume_uuid_after_elevation(self):
        other_uuid = "5E74C4C0-ACB3-44D2-8646-10FFAD3D0360"
        self.assert_setup_rejects_elevation_change({"uuid": other_uuid}, "changed since preflight")

    def test_setup_rechecks_synthetic_config_after_elevation(self):
        self.assert_setup_rejects_elevation_change({"synthetic": "work\tVolumes/other\n"},
                                                   "Conflicting synthetic mapping")

    def test_setup_rechecks_saved_record_after_elevation(self):
        other_uuid = "5E74C4C0-ACB3-44D2-8646-10FFAD3D0360"
        self.assert_setup_rejects_elevation_change({"state": f"existing\t{other_uuid}\n"},
                                                   "Saved configuration for workspace does not match")

    def assert_setup_rejects_elevation_change(self, change, message):
        self.install_volume()
        self.synth.write_text("# unchanged\n")
        record = self.state / "volume.workspace"
        if "state" in change:
            self.run_tool("setup")
        expected = self.data()
        expected["sudo_change"] = change
        if "uuid" in change:
            expected["volumes"][0]["APFSVolumeUUID"] = change["uuid"]
            expected["keys"][change["uuid"]] = expected["keys"].pop(UUID)
            expected.setdefault("records", {})
        self.configure(sudo_change=change)
        before = len(self.calls())
        result = self.run_tool("setup", "--link", "work", "--home", ok=False)
        self.assertIn(message, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertFalse(self.home_link.exists() or self.home_link.is_symlink())
        self.assertEqual(self.synth.read_text(), change.get("synthetic", "# unchanged\n"))
        self.assertEqual(sorted(p.name for p in self.state.iterdir()) if self.state.exists() else [],
                         ["volume.workspace"] if "state" in change else [])
        if "state" in change:
            self.assertEqual(record.read_text(), change["state"])
        self.assertTrue(self.data() == expected, "simulated disk, Keychain or directory data changed")
        self.assertFalse(any(tool in ("security", "chown", "automount") or
                             (tool == "dscl" and args[:2] in ([".", "-create"], [".", "-delete"]))
                             for tool, args, _ in self.calls()[before:]))

    def test_setup_holds_operation_lock_during_staged_write(self):
        self.install_volume()
        self.configure(pause_staging=True)
        lock = self.state.parent / ".mac-workspace-operation.lock"
        with subprocess.Popen(["/bin/bash", TOOL, "setup"], env=self.env, cwd=self.root,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            try:
                deadline = time.monotonic() + 10
                while not (self.root / "paused").exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue((self.root / "paused").exists(), "did not reach the staged write")
                with lock.open() as contender:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                (self.root / "resume").touch()
                stdout, stderr = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, stdout + stderr)
        with lock.open() as contender:
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_signals_keep_exit_status_and_clean_staging_files(self):
        self.install_volume()
        self.configure(interrupt_staging=True)
        ready = self.root / "staging-ready"
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=sig):
                ready.unlink(missing_ok=True)
                before = len(self.calls())
                with subprocess.Popen(["/bin/bash", TOOL, "setup"], env=self.env, cwd=self.root,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True) as process:
                    try:
                        deadline = time.monotonic() + 10
                        while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                            time.sleep(0.01)
                        self.assertTrue(ready.exists(), "did not reach the staged write")
                        process.send_signal(sig)
                        stdout, stderr = process.communicate(timeout=10)
                    finally:
                        if process.poll() is None:
                            process.kill()
                    self.assertEqual(process.returncode, 128 + sig, stdout + stderr)
                self.assertEqual(sum(tool == "sudo" for tool, _, _ in self.calls()[before:]), 1)
                self.assertEqual(list(self.state.glob(".mac-workspace.*")), [])
                self.assertFalse((self.state / "volume.workspace").exists())

    def test_create_uses_startup_container_and_saves_before_create_and_delete(self):
        result = self.run_tool("setup", "--quota", "50g")
        seen = self.operations()
        for before, after in zip(
                [["store", PENDING], ["read", PENDING], ["add", True],
                 ["verify", True], ["store", UUID]],
                [["read", PENDING], ["add", True], ["verify", True],
                 ["store", UUID], ["delete-generic-password", PENDING]]):
            self.assertLess(seen.index(before), seen.index(after))
        self.assertNotIn(["read", UUID], seen)
        self.assertIn(["apfs", "addVolume", "disk87", "Case-sensitive APFS",
                       "workspace", "-stdinpassphrase", "-quota", "50g"],
                      [args for tool, args, _ in self.calls() if tool == "diskutil"])
        self.assertIn([str(os.getuid()), str(self.root / "Volumes/workspace")],
                      [args for tool, args, _ in self.calls() if tool == "chown"])
        relevant = [(tool, details) for tool, args, details in self.calls()
                    if (tool == "chown" and args[-1].endswith("/Volumes/workspace"))
                    or details == ["delete-generic-password", PENDING]]
        self.assertEqual(relevant, [("chown", []), ("security", ["delete-generic-password", PENDING])])
        self.assert_private(self.data()["keys"][UUID]["secret"], result)
        self.assertIn("Back up the passphrase", result.stdout)
        before = len(self.calls())
        rerun = self.run_tool("setup").stdout
        self.assertIn("verified when it was saved", rerun)
        self.assertIn("was not rechecked", rerun)
        self.assertIn("mac-workspace passphrase workspace from Terminal", rerun)
        self.assertNotIn("Back up the passphrase", rerun)
        self.assertFalse(any(details == ["read", UUID] or
                             (tool == "chown" and args[-1].endswith("/Volumes/workspace"))
                             for tool, args, details in self.calls()[before:]))
        self.assertIn("Startup APFS container: disk87", self.run_tool().stdout)

    def test_keychain_failure_blocks_create_and_encrypt(self):
        self.configure(fail_store=True)
        for args in (("setup",), ("encrypt", "workspace")):
            if args[0] == "encrypt":
                self.install_volume(encrypted=False, key=False)
            with self.subTest(command=args[0]):
                result = self.run_tool(*args, ok=False)
                self.assertIn("expected ownership marker", result.stderr)
                self.assertFalse(any(op[0] in ("add", "encrypt") for op in self.operations()))

    def assert_strict_write_rejected(self, strict_result, command):
        create = command == "setup"
        pending = PENDING if create else ENCRYPT_PENDING
        if not create:
            self.install_volume(encrypted=False, key=False)
        self.configure(strict_write=strict_result)
        args = (command,) if create else (command, "workspace")
        result = self.run_tool(*args, ok=False)
        self.assertIn("Local users can read", result.stderr)
        self.assertIn("expected ownership marker" if strict_result == "drop" else "strict decrypt ACL",
                      result.stderr)
        seen = self.operations()
        self.assertLess(seen.index(["read", pending]), seen.index(["store", UUID]))
        self.assertFalse(any(op[0] in ("encrypt", "delete-generic-password") for op in seen))
        self.assertNotIn("Back up the passphrase", result.stdout)
        data = self.data()
        self.assertEqual(data["volumes"][0]["FileVault"], create)
        self.assert_private(data["keys"][pending]["secret"], result)
        self.assertEqual(UUID in data["keys"], strict_result == "mis-acl")
        self.assertFalse((self.state / "volume.workspace").exists())

    def test_create_keeps_pending_if_strict_write_is_dropped(self):
        self.assert_strict_write_rejected("drop", "setup")

    def test_create_keeps_pending_if_strict_write_has_wrong_acl(self):
        self.assert_strict_write_rejected("mis-acl", "setup")

    def test_encrypt_keeps_pending_if_strict_write_is_dropped(self):
        self.assert_strict_write_rejected("drop", "encrypt")

    def test_encrypt_keeps_pending_if_strict_write_has_wrong_acl(self):
        self.assert_strict_write_rejected("mis-acl", "encrypt")

    def test_create_resume_refuses_strict_item_owned_by_another_user(self):
        self.configure(fail_volume_chown=True)
        self.run_tool("setup", ok=False)
        keys = self.data()["keys"]
        keys[UUID]["comment"] = "mac-workspace:create:other-owner"
        self.configure(keys=keys, fail_volume_chown=False)
        result = self.run_tool("setup", ok=False)
        self.assertIn("does not belong to this creation", result.stderr)
        self.assertEqual(self.data()["keys"], keys)
        self.assertFalse((self.state / "volume.workspace").exists())

    def test_encrypt_resume_refuses_strict_item_with_foreign_marker(self):
        self.install_volume(encrypted=False, key=False)
        self.configure(fail_encrypt=True)
        self.run_tool("encrypt", "workspace", ok=False)
        keys = self.data()["keys"]
        keys[UUID]["comment"] = "mac-workspace:create:other-owner"
        self.configure(keys=keys, fail_encrypt=False)
        before = self.operations().count(["encrypt", True])
        result = self.run_tool("encrypt", "workspace", ok=False)
        self.assertIn("not from an interrupted encrypt", result.stderr)
        self.assertEqual(self.data()["keys"], keys)
        self.assertEqual(self.operations().count(["encrypt", True]), before)

    def test_interrupted_create_resumes_with_same_passphrase(self):
        self.configure(interrupt_add=True)
        first = self.run_tool("setup", ok=False)
        self.assertIn("Local users can read", first.stderr)
        secret = self.data()["keys"][PENDING]["secret"]
        second = self.run_tool("setup")
        self.assertEqual(self.data()["keys"][UUID]["secret"], secret)
        self.assertNotIn(PENDING, self.data()["keys"])
        self.assertEqual(self.operations().count(["add", True]), 1)
        self.assertLess(self.operations().index(["verify", True]),
                        self.operations().index(["store", UUID]))
        self.assert_private(secret, first, second)

    def test_create_resumes_before_volume_and_after_strict_item(self):
        self.configure(fail_add=True)
        first = self.run_tool("setup", ok=False)
        pending_secret = self.data()["keys"][PENDING]["secret"]
        before = len(self.operations())
        self.assertIn(f"Incomplete: pending System keychain item {PENDING}",
                      self.run_tool("status", ok=False).stdout)
        self.assertEqual(len(self.operations()), before)
        self.configure(fail_add=False, fail_volume_chown=True)
        second = self.run_tool("setup", ok=False)
        self.assertEqual(self.data()["keys"][UUID]["secret"], pending_secret)
        self.assertEqual(self.data()["keys"][PENDING]["secret"], pending_secret)
        self.configure(fail_volume_chown=False)
        finished = self.run_tool("setup")
        self.assertEqual(self.operations().count(["store", UUID]), 1)
        self.assertNotIn(["read", UUID], self.operations())
        self.assertEqual(set(self.data()["keys"]), {UUID})
        self.assert_private(pending_secret, first, second, finished)

    def test_encrypt_saves_before_encryption_and_reuses_after_failure(self):
        self.install_volume(encrypted=False, key=False)
        self.configure(fail_encrypt=True)
        failed = self.run_tool("encrypt", "workspace", ok=False)
        secret = self.data()["keys"][UUID]["secret"]
        self.assertEqual(self.data()["keys"][ENCRYPT_PENDING]["secret"], secret)
        self.assertIn("Local users can read", failed.stderr)
        self.configure(fail_encrypt=False, verify_delay=1)
        success = self.run_tool("encrypt", "workspace")
        seen = self.operations()
        self.assertEqual(seen, [["store", ENCRYPT_PENDING], ["read", ENCRYPT_PENDING],
                                ["store", UUID], ["encrypt", True],
                                ["read", ENCRYPT_PENDING], ["encrypt", True],
                                ["verify", False], ["verify", True],
                                ["delete-generic-password", ENCRYPT_PENDING]])
        self.assertEqual(self.data()["volumes"][0]["secret"], secret)
        self.assertIn("background", success.stdout)
        self.assert_private(secret, failed, success)
        denied = self.run_tool("passphrase", "workspace", ok=False)
        self.assertIn("exit 36", denied.stderr)
        self.assertIn("Allow, not Always Allow", denied.stderr)
        self.configure(allow_once=True)
        exposed = self.run_tool("passphrase", "workspace")
        self.assertEqual(exposed.stdout, secret + "\n")
        self.assertIn("Warning:", exposed.stderr)
        self.assertNotIn(secret, exposed.stderr)

    def test_encrypt_finishes_when_conversion_started_before_cleanup(self):
        self.install_volume(encrypted=False, key=False)
        self.configure(interrupt_encrypt=True)
        failed = self.run_tool("encrypt", "workspace", ok=False)
        self.assertTrue(self.data()["volumes"][0]["FileVault"])
        self.assertIn(ENCRYPT_PENDING, self.data()["keys"])
        self.assertIn(ENCRYPT_PENDING, self.run_tool("status", ok=False).stdout)
        self.assertIn("incomplete", self.run_tool("setup", ok=False).stderr)
        finished = self.run_tool("encrypt", "workspace")
        self.assertEqual(self.operations().count(["encrypt", True]), 1)
        self.assertEqual(self.operations().count(["store", UUID]), 1)
        self.assertNotIn(["read", UUID], self.operations())
        self.assertNotIn(ENCRYPT_PENDING, self.data()["keys"])
        self.assert_private(self.data()["keys"][UUID]["secret"], failed, finished)

    def test_strict_item_without_pending_blocks_unfinished_volume_operations(self):
        self.install_volume(encrypted=False)
        data = self.data()
        data["keys"][UUID].update(trusted=AGENTS, comment="mac-workspace:encrypt")
        self.configure(keys=data["keys"])
        self.assertIn("pending item is missing", self.run_tool("encrypt", "workspace", ok=False).stderr)
        self.assertFalse(self.operations())
        self.configure(volumes=[])
        (self.root / "Volumes/workspace").rmdir()
        self.assertIn("volume is missing", self.run_tool("setup", ok=False).stderr)
        self.assertFalse(self.operations())
        self.assertEqual(self.data()["keys"], data["keys"])

    def test_legacy_restricted_item_requires_desktop_approval_to_adopt(self):
        self.install_volume()
        keys = self.data()["keys"]
        keys[UUID]["trusted"] = AGENTS
        self.configure(keys=keys)
        result = self.run_tool("setup", "--link", "work", ok=False)
        self.assertIn("exit 36", result.stderr)
        self.assertIn("Allow, not Always Allow", result.stderr)
        self.assertFalse(self.state.exists() or self.synth.exists())
        self.assertEqual(self.operations(), [["read", UUID]])
        self.assertEqual(self.data()["keys"], keys)

    def test_adopted_legacy_item_does_not_need_passphrase_again(self):
        self.install_volume()
        adopted = self.run_tool("setup")
        self.assertIn("saved passphrase verified", adopted.stdout)
        record = self.state / "volume.workspace"
        self.assertEqual(record.read_text(), f"existing\t{UUID}\n")

        keys = self.data()["keys"]
        for trusted, exposed in ((AGENTS, False), ([*AGENTS, SECURITY], True)):
            with self.subTest(exposed=exposed):
                keys[UUID]["trusted"] = trusted
                self.configure(keys=keys)
                before = len(self.calls())
                state_before = (record.stat().st_ino, record.stat().st_mtime_ns,
                                self.state.stat().st_mtime_ns, self.data_path.stat().st_mtime_ns)
                result = self.run_tool("setup")
                self.assertIn("verified when the volume was adopted", result.stdout)
                self.assertIn("was not rechecked", result.stdout)
                self.assertIn("mac-workspace passphrase workspace from Terminal", result.stdout)
                self.assertNotIn("Back up the passphrase", result.stdout)
                self.assertEqual("WARNING: The System keychain decrypt ACL" in result.stderr, exposed)
                self.assertEqual(state_before, (record.stat().st_ino, record.stat().st_mtime_ns,
                                               self.state.stat().st_mtime_ns, self.data_path.stat().st_mtime_ns))
                self.assertFalse(any(tool == "chown" or "-w" in args or
                                     (details and details[0] == "verify")
                                     for tool, args, details in self.calls()[before:]))

    def test_legacy_adoption_record_does_not_bypass_safety_checks(self):
        self.install_volume()
        self.run_tool("setup")
        record = self.state / "volume.workspace"
        keys = self.data()["keys"]
        keys[UUID]["trusted"] = AGENTS
        before = len(self.operations())

        record.chmod(0o666)
        result = self.run_tool("setup", ok=False)
        self.assertIn("Unsafe owner or permissions", result.stderr)
        record.chmod(0o644)

        for invalid_keys, message in (
                ({}, "adoption refused"),
                ({UUID: {**keys[UUID], "label": "other"}}, "unexpected attributes"),
                ({**keys, PENDING: {**keys[UUID], "comment": "foreign"}}, "belongs to another setup")):
            with self.subTest(message=message):
                self.configure(keys=invalid_keys)
                self.assertIn(message, self.run_tool("setup", ok=False).stderr)
        self.assertEqual(len(self.operations()), before)

    def test_adoption_refuses_missing_or_wrong_passphrase(self):
        self.install_volume(key=False)
        self.assertIn("adoption refused", self.run_tool("setup", ok=False).stderr)
        self.install_volume()
        data = self.data()
        data["keys"][UUID]["secret"] = "wrong"
        self.configure(keys=data["keys"])
        self.assertIn("did not verify", self.run_tool("setup", ok=False).stderr)
        self.assertEqual(self.operations(), [["read", UUID], ["verify", False]])
        self.assertFalse(self.state.exists())

    def test_adoption_and_status_report_only_matching_decrypt_acl(self):
        for acl, warning in (("security", "/usr/bin/security"), ("any", "any application"),
                             ("safe", None), ("unknown", None)):
            with self.subTest(acl=acl):
                self.install_volume()
                keys = self.data()["keys"]
                keys[UUID]["acl"] = acl
                if acl == "any":
                    keys[UUID]["trusted"] = None
                elif acl == "safe":
                    keys[UUID]["trusted"] = AGENTS
                self.configure(keys=keys, allow_once=(acl == "safe"))
                for args in (("status",), ("setup",)):
                    before = len(self.calls())
                    result = self.run_tool(*args)
                    combined = result.stdout + result.stderr
                    if warning:
                        self.assertRegex(combined, rf"WARNING:.*{warning}")
                    else:
                        self.assertNotIn("WARNING:", combined)
                    if acl == "unknown":
                        self.assertIn("ACL could not be checked", combined)
                    calls = self.calls()[before:]
                    self.assertTrue(any(tool == "security" and argv[0] == "dump-keychain"
                                        for tool, argv, _ in calls))
                    self.assertFalse(any(tool == "chown" and argv[-1].endswith("/Volumes/workspace")
                                         for tool, argv, _ in calls))
                self.assertEqual(self.data()["keys"], keys)

    def test_any_authorization_can_expose_decrypt(self):
        for trusted, message in ((None, "any application"), ([SECURITY], SECURITY)):
            with self.subTest(trusted=trusted):
                self.install_volume()
                keys = self.data()["keys"]
                keys[UUID].update(trusted=AGENTS, any_acl=trusted)
                self.configure(keys=keys)
                self.assertIn(f"trusts {message}", self.run_tool("status").stderr)

    def test_duplicate_name_and_foreign_mount_refused(self):
        self.install_volume()
        volumes = self.data()["volumes"]
        self.configure(volumes=volumes * 2)
        self.assertIn("More than one", self.run_tool("setup", ok=False, elevations=0).stderr)
        self.configure(volumes=[])
        self.assertIn("not this volume", self.run_tool("setup", ok=False, elevations=0).stderr)
        self.assertFalse(self.operations())

    def test_synthetic_add_noop_preserves_unterminated_bytes_and_conflicts(self):
        self.install_volume()
        original = b"# tabs and spaces \t \nother\tVolumes/other\n# no final LF"
        self.synth.write_bytes(original)
        self.synth.chmod(0o640)
        self.run_tool("setup", "--link", "/work")
        self.assertEqual(self.synth.read_bytes(), b"work\tVolumes/workspace\n" + original)
        original_stat = self.synth.stat()
        self.assertEqual(original_stat.st_mode & 0o777, 0o640)
        self.run_tool("setup", "--link", "work")
        self.assertEqual((self.synth.stat().st_ino, self.synth.stat().st_mtime_ns),
                         (original_stat.st_ino, original_stat.st_mtime_ns))
        self.assertEqual(len(list(self.synth.parent.glob("synthetic.conf.mac-workspace.*"))), 1)
        fragments = self.synth.parent / "synthetic.d"
        fragments.mkdir()
        (fragments / "other").write_text("nix\tVolumes/other\n")
        self.assertIn("Conflicting synthetic mapping",
                      self.run_tool("setup", "--link", "nix", ok=False, elevations=0).stderr)
        (self.root / "real").mkdir()
        self.assertIn("Something other than",
                      self.run_tool("setup", "--link", "real", ok=False, elevations=0).stderr)
        self.run_tool("uninstall")
        self.assertEqual(self.synth.read_bytes(), original)

    def test_home_creates_exact_override_then_reruns_without_writes(self):
        self.install_volume()
        original, original_stat = self.auto.read_bytes(), self.auto.stat()
        self.run_tool("setup", "--home")
        mutation = [args for tool, args, _ in self.calls() if tool == "dscl" and
                    args[:2] == [".", "-create"]]
        self.assertEqual(mutation, [[".", "-create", OD_PATH],
                                    [".", "-create", OD_PATH, OD_INFO, "-null"],
                                    [".", "-create", OD_PATH, OD_META, "auto_master"]])
        self.assertEqual(self.data()["records"], {"/home": {OD_INFO: ["-null"],
                                                           OD_META: ["auto_master"]}})
        self.assertEqual(self.auto.read_bytes(), original)
        self.assertEqual(self.auto.stat().st_ino, original_stat.st_ino)
        self.assertEqual(self.auto.stat().st_mtime_ns, original_stat.st_mtime_ns)
        self.assertEqual(os.readlink(self.home_link), f"/Users/{self.user}")
        self.assertIn("pending reboot", self.run_tool().stdout)

        def stat(path):
            info = path.lstat()
            return info.st_ino, info.st_mtime_ns

        tracked = (self.auto, self.home_link, self.state, self.state / "home-link",
                   self.state / "home-ready", self.state / "home-record")
        before = list(map(stat, tracked))
        calls = len(self.calls())
        self.run_tool("setup", "--home")
        self.assertEqual(list(map(stat, tracked)), before)
        self.assertFalse(any(tool == "automount" or
                             (tool == "dscl" and args[:2] == [".", "-create"])
                             for tool, args, _ in self.calls()[calls:]))
        self.run_tool("uninstall")
        self.assertEqual(self.auto.read_bytes(), original)
        self.assertFalse(self.home_link.is_symlink())
        self.assertEqual(self.data()["records"], {})
        self.assertIn(["delete-home-record", False], [details for _, _, details in self.calls()])

    def test_native_absolute_home_link_needs_synthetic_mapping_for_reboot(self):
        self.install_volume()
        (self.root / "home").symlink_to("/System/Volumes/Data/home")
        result = self.run_tool("setup", "--home")
        self.assertIn(f"/home/{self.user}: link OK; no reboot needed", result.stdout)
        self.assertEqual(self.synth.read_bytes(), b"home\tSystem/Volumes/Data/home\n")
        self.assertTrue(self.home_link.is_symlink())
        self.synth.unlink()
        self.assertIn("broken (missing synthetic mapping)", self.run_tool("status", ok=False).stdout)
        self.run_tool("setup", "--home")
        self.run_tool("uninstall")
        self.assertEqual(self.synth.read_bytes(), b"")

    def test_home_directory_may_belong_to_the_configured_user_only(self):
        source = TOOL.read_text()
        base = self.home_link.parent
        base.mkdir()

        def check(user, mode=0o755, function="home_base_check"):
            base.chmod(mode)
            functions = "".join(
                source[source.index(f"\n{name}() {{"):].split("\n}\n", 1)[0] + "\n}\n"
                for name in ("say", "die", "exists", "safe_permissions", "safe_dir", "home_base_check")
                if f"\n{name}() {{\n" in source)
            script = ("set -euo pipefail\ndie() { echo \"$*\" >&2; exit 1; }\n"
                      "exists() { [[ -e $1 || -L $1 ]]; }\n" + functions +
                      f'OWNER=0 HOME_BASE=$1 user=$2\n{function} "$1"\n')
            return subprocess.run(["/bin/bash", "-c", script, "check", base, user],
                                  capture_output=True, text=True).returncode == 0

        self.assertTrue(check(self.user))
        self.assertFalse(check("nobody"))
        self.assertFalse(check(self.user, 0o775))
        self.assertFalse(check(self.user, function="safe_dir"))

    def test_status_reports_home_setup_that_stopped_before_the_link(self):
        self.install_volume()
        self.home_link.parent.mkdir()
        self.home_link.symlink_to(f"/Users/{self.user}")
        self.home_link.parent.chmod(0o775)
        self.run_tool("setup", "--home", ok=False)
        self.assertIn("setup is incomplete", self.run_tool("status", ok=False).stdout)
        self.home_link.parent.chmod(0o755)
        self.run_tool("setup", "--home")
        self.assertEqual((self.state / "home-link").read_text(), f"existing\t/Users/{self.user}\n")
        self.run_tool()
        self.run_tool("uninstall")
        self.assertTrue(self.home_link.is_symlink())

    def test_home_partial_record_is_inert_and_busy_setup_resumes(self):
        self.install_volume()
        self.configure(interrupt_meta=True, autofs=["/System/Volumes/Data/home"])
        self.assertIn("Cannot complete", self.run_tool("setup", "--home", ok=False).stderr)
        self.assertEqual(self.data()["records"], {"/home": {OD_INFO: ["-null"]}})
        self.assertFalse(self.home_link.is_symlink())
        self.configure(interrupt_meta=False, busy=True,
                       records={"/home": {OD_META: ["auto_master"]}})
        self.assertIn("rerun setup after reboot", self.run_tool("setup", "--home", ok=False).stderr)
        self.assertEqual(self.data()["records"]["/home"][OD_META], ["auto_master"])
        self.assertIn([".", "-delete", OD_PATH, OD_META],
                      [args for tool, args, _ in self.calls() if tool == "dscl"])
        self.assertFalse(self.home_link.is_symlink())
        self.assertIn("autofs is still mounted", self.run_tool("status", ok=False).stdout)
        self.configure(busy=False, autofs=[])
        self.run_tool("setup", "--home")
        self.assertTrue(self.home_link.is_symlink())

    def test_home_foreign_records_and_custom_entries_are_not_changed(self):
        self.install_volume()
        unfamiliar = b"\t/home custom_home -nobrowse\n"
        self.auto.write_bytes(unfamiliar)
        self.assertIn("Unfamiliar", self.run_tool("setup", "--home", ok=False, elevations=0).stderr)
        self.assertEqual(self.auto.read_bytes(), unfamiliar)
        self.assertFalse(self.home_link.is_symlink())
        self.auto.write_bytes(STOCK)
        for foreign in ({"/home": {OD_INFO: ["-hosts"], OD_META: ["auto_master"]}},
                        {"/home,automountMapName=auto_master":
                         {OD_INFO: ["-null"], OD_META: ["auto_master"]}}):
            self.configure(records=foreign)
            self.assertIn("Conflicting local Open Directory",
                          self.run_tool("setup", "--home", ok=False, elevations=0).stderr)
            self.assertEqual(self.data()["records"], foreign)
            self.assertFalse(self.state.exists())
        self.configure(records={}, autofs=[])
        self.home_link.parent.mkdir()
        self.home_link.write_text("untouched")
        self.assertIn("Conflicting path",
                      self.run_tool("setup", "--home", ok=False, elevations=0).stderr)
        self.assertEqual(self.home_link.read_text(), "untouched")
        self.assertEqual(self.auto.read_bytes(), STOCK)

    def test_setup_refuses_someone_elses_partial_home_record(self):
        self.install_volume()
        for attrs in ({OD_INFO: ["-null"]}, {OD_META: ["auto_master"]}):
            with self.subTest(attrs=attrs):
                records = {"/home": attrs}
                self.configure(records=records)
                result = self.run_tool("setup", "--home", ok=False, elevations=0)
                self.assertIn("incomplete local Open Directory /home record already exists", result.stderr)
                self.assertEqual(self.data()["records"], records)
                self.assertFalse(self.state.exists() or self.synth.exists())

    def test_uninstall_preserves_preexisting_and_changed_artifacts(self):
        self.install_volume()
        original_auto = self.auto.read_bytes()
        original = b"work\tVolumes/workspace\n"
        self.synth.write_bytes(original)
        self.home_link.parent.mkdir()
        self.home_link.symlink_to(f"/Users/{self.user}")
        existing = {"/home": {OD_INFO: ["-null"], OD_META: ["auto_master"]}}
        self.configure(records=existing)
        self.run_tool("setup", "--link", "work", "--home")
        self.run_tool("setup", "--link", "nix")
        self.run_tool("setup", "--link", "work", "--home")
        self.run_tool("setup", "--link", "nix")
        with self.synth.open("ab") as out:
            out.write(b"unchanged\tVolumes/custom\n")
        result = self.run_tool("uninstall")
        self.assertIn("Volumes and keychain items were kept", result.stdout)
        self.assertEqual(self.synth.read_bytes(), original + b"unchanged\tVolumes/custom\n")
        self.assertEqual(self.auto.read_bytes(), original_auto)
        self.assertTrue(self.home_link.is_symlink())
        self.assertFalse(self.state.exists())
        self.assertEqual(self.data()["records"], existing)
        self.assertIn(UUID, self.data()["keys"])
        self.assertTrue((self.root / "Volumes/workspace").is_dir())

    def test_home_override_survives_reset_and_uninstall_keeps_other_records(self):
        self.install_volume()
        original = self.auto.read_bytes()
        self.run_tool("setup", "--home")
        self.auto.write_bytes(original)
        self.assertIn("local Open Directory override active", self.run_tool("status").stdout)
        other = {"/net": {OD_META: ["auto_master"], OD_INFO: ["-hosts"]}}
        self.configure(records={**self.data()["records"], **other})
        self.run_tool("uninstall")
        self.assertEqual(self.auto.read_bytes(), original)
        self.assertEqual(self.data()["autofs"], ["/System/Volumes/Data/home"])
        self.assertFalse(self.home_link.is_symlink() or self.state.exists())
        self.assertEqual(self.data()["records"], other)

    def test_uninstall_retries_after_interruption_restoring_stock(self):
        self.install_volume()
        original = self.auto.read_bytes()
        self.run_tool("setup", "--home")
        self.configure(block_restore=True)
        self.run_tool("uninstall", ok=False)
        self.assertEqual(self.auto.read_bytes(), original)
        self.assertEqual(self.data()["autofs"], [])
        self.assertTrue(self.state.exists())
        self.assertFalse(self.home_link.is_symlink())
        self.configure(block_restore=False)
        self.run_tool("uninstall")
        self.assertEqual(self.auto.read_bytes(), original)
        self.assertFalse(self.home_link.is_symlink() or self.state.exists())

    def test_autofs_result_matters_more_than_automount_exit(self):
        self.install_volume()
        self.configure(automount_error=True, autofs=["/System/Volumes/Data/home"])
        self.run_tool("setup", "--home")
        self.assertEqual(self.data()["autofs"], [])
        self.run_tool("uninstall")
        self.assertEqual(self.data()["autofs"], ["/System/Volumes/Data/home"])
        self.assertFalse(self.state.exists())

    def test_uninstall_preserves_foreign_home_record_and_hidden_link(self):
        self.install_volume()
        self.run_tool("setup", "--home", "--link", "work")
        records = {"/home": {OD_INFO: ["-hosts"], OD_META: ["auto_master"]}}
        self.configure(records=records, autofs=["/System/Volumes/Data/home"])
        result = self.run_tool("uninstall")
        self.assertIn("hidden", result.stdout)
        self.assertIn("record changed; not removed", result.stdout)
        self.assertEqual(self.data()["records"], records)
        self.assertTrue(self.home_link.is_symlink())
        self.assertEqual(self.synth.read_bytes(), b"")
        self.assertFalse(self.state.exists())

    def test_uninstall_recovers_missing_override_by_rerunning_setup(self):
        self.install_volume()
        self.run_tool("setup", "--home")
        self.configure(records={}, autofs=["/System/Volumes/Data/home"])
        self.assertIn("setup --home", self.run_tool("uninstall", ok=False).stderr)
        self.assertTrue(self.state.exists() and self.home_link.is_symlink())
        self.run_tool("setup", "--home")
        self.run_tool("uninstall")
        self.assertFalse(self.home_link.is_symlink() or self.state.exists())

    def test_uninstall_cleans_abandoned_regular_state_staging_files(self):
        self.install_volume()
        self.run_tool("setup")
        abandoned = self.state / ".mac-workspace.123.12345.6789"
        abandoned.write_text("staging data")
        self.run_tool("uninstall")
        self.assertFalse(self.state.exists())

    def test_stale_operation_lock_with_reused_pid_does_not_block_setup(self):
        self.install_volume()
        old_lock = self.state.parent / ".mac-workspace-operation.lock"
        old_lock.write_text(f"{os.getpid()}\n")
        self.run_tool("setup", "--link", "work")
        self.assertEqual(self.synth.read_bytes(), b"work\tVolumes/workspace\n")
        with old_lock.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertIn("Another mac-workspace operation is running",
                          self.run_tool("uninstall", ok=False).stderr)
        self.assertEqual(self.synth.read_bytes(), b"work\tVolumes/workspace\n")

    def test_dry_runs_do_not_change_files_or_use_keychain(self):
        def snapshot():
            return {str(p.relative_to(self.root)): (p.lstat().st_ino, p.lstat().st_mtime_ns)
                    for p in self.root.rglob("*") if p != self.log}

        self.log.touch()
        before = snapshot()
        self.assertIn("Would create", self.run_tool("setup", "--link", "work", "--home", "--dry-run").stdout)
        self.assertIn("Dry run", self.run_tool("uninstall", "--dry-run").stdout)
        self.assertEqual(snapshot(), before)
        self.assertFalse(any(tool in ("security", "automount", "chown") or
                             (tool == "dscl" and args[:2] == [".", "-create"])
                             for tool, args, _ in self.calls()))


class IgnoreTests(unittest.TestCase):
    def test_mac_workspace_is_ignored_only_off_darwin(self):
        with tempfile.TemporaryDirectory(prefix="workspace-template-", dir=ROOT / "tests") as directory:
            tmp = Path(directory)
            config = tmp / "config.json"
            config.write_text(json.dumps({"data": {"osid": "test", "config_state": {
                "minimal": True, "shell": "zsh"}}}))
            for platform in ("linux", "darwin"):
                with self.subTest(platform=platform):
                    result = subprocess.run([
                        os.environ.get("CHEZMOI", "chezmoi"), "--config", config, "--source", ROOT,
                        "--destination", tmp, "--cache", tmp / "cache",
                        "--persistent-state", tmp / "state", "--override-data",
                        json.dumps({"chezmoi": {"os": platform}}), "execute-template",
                        "--file", ROOT / "home/.chezmoiignore",
                    ], cwd=tmp, env={**os.environ, "TMPDIR": str(tmp)},
                       capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual("scripts/mac-workspace" in result.stdout.splitlines(),
                                     platform != "darwin")


if __name__ == "__main__":
    unittest.main()
