#!/usr/bin/env python3
"""Isolated editor profile and Neovim tests; no plugin network is needed."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
NVIM = shutil.which(os.environ.get("NVIM_BIN", "nvim"))
CHEZMOI = shutil.which(os.environ.get("CHEZMOI", "chezmoi"))


class Profile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            prefix="editor-test-", dir=os.environ.get("EDITOR_TEST_DIR") or os.environ.get("TMPDIR") or ROOT,
        )
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.env = os.environ.copy()
        for name in ("NVIM_APPNAME", "NVIM", "VIM", "VIMRUNTIME", "VIMINIT", "EXINIT", "CFG_FILE", "DRYRUN",
                     "MAKEFLAGS", "MFLAGS", "GIT_DIR", "GIT_WORK_TREE"):
            self.env.pop(name, None)
        for key, dirname in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                             ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "runtime"),
                             ("XDG_CONFIG_DIRS", "config"), ("XDG_DATA_DIRS", "data"), ("TMPDIR", "scratch")):
            directory = self.base / dirname
            directory.mkdir(exist_ok=True)
            self.env[key] = str(directory)
        self.home = Path(self.env["HOME"])
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.env["PATH"] = f"{self.bin}:{self.env['PATH']}"

    def script(self, name, contents):
        path = self.bin / name
        path.write_text(textwrap.dedent(contents).lstrip())
        path.chmod(0o755)
        return path

    def run_command(self, *args, check=True):
        result = subprocess.run(args, env=self.env, cwd=self.base, text=True, capture_output=True, timeout=40)
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result


@unittest.skipUnless(CHEZMOI, "chezmoi not installed")
class EditorInstallTests(Profile):
    def setUp(self):
        super().setUp()
        (self.bin / "chezmoi").symlink_to(CHEZMOI)
        for tool, version in (("nvim", "NVIM v0.13.0"), ("fzf", "0.60.0"),
                              ("tmux", "tmux 3.4"), ("tree-sitter", "tree-sitter 0.26.1"), ("fd", "fd 1.0")):
            self.script(tool, f'#!/bin/sh\nprintf "%s\\n" "{version}"\n')
        for tool in ("clangd", "cc", "curl", "tar", "git", "rg"):
            self.script(tool, "#!/bin/sh\nexit 0\n")
        self.repo = self.base / "repo"
        self.repo.mkdir()
        shutil.copy(ROOT / "Makefile", self.repo)
        (self.repo / "scripts").mkdir()
        shutil.copy(ROOT / "scripts/editor.py", self.repo / "scripts")
        self.source = self.repo / "home"
        self.source.mkdir()
        for profile in ("nvim", "tmux"):
            shutil.copytree(ROOT / "home/dot_config" / profile, self.source / "dot_config" / profile)
        (self.source / "scripts").mkdir()
        (self.source / "scripts/executable_yocto-clangd").write_text("#!/bin/sh\nexit 0\n")
        for name in ("dot_zshrc", "dot_gitconfig", "encrypted_private_key.age",
                     ".chezmoiexternal.toml", "run_once_fail.sh"):
            (self.source / name).write_text("not part of the editor\n")

    def install(self, *options, check=True):
        return self.run_command("make", "--no-print-directory", "-C", str(self.repo), "editor", *options, check=check)

    def test_allowlist_preview_and_noop(self):
        preview = self.install("DRYRUN=true")
        self.assertIn("create .config/nvim/init.lua", preview.stdout)
        self.assertEqual(list(self.home.iterdir()), [])
        self.install()
        files = {p.relative_to(self.home).as_posix() for p in self.home.rglob("*") if p.is_file()}
        self.assertEqual({p for p in files if p.startswith("scripts/")}, {"scripts/yocto-clangd", "scripts/vim"})
        self.assertTrue(all(p.startswith((".config/nvim/", ".config/tmux/", ".local/state/dotfiles-editor/", "scripts/"))
                            for p in files))
        lock = self.home / ".config/nvim/lazy-lock.json"
        self.assertFalse(lock.stat().st_mode & 0o222)
        self.assertTrue(os.access(self.home / "scripts/yocto-clangd", os.X_OK))
        self.script("nvim", '#!/bin/sh\nprintf "nvim:%s\\n" "$@"\n')
        self.assertEqual(self.run_command(str(self.home / "scripts/vim"), "-R", "a b.c").stdout, "nvim:-R\nnvim:a b.c\n")
        (self.bin / "nvim").unlink()
        (self.bin / "nvim").symlink_to(self.home / "scripts/vim")
        looped = subprocess.run([self.home / "scripts/vim", "--version"], env=self.env, capture_output=True, timeout=20)
        self.assertNotIn(b"nvim:", looped.stdout)
        (self.bin / "nvim").unlink()
        self.script("nvim", '#!/bin/sh\nprintf "%s\\n" "NVIM v0.13.0"\n')
        times = {p: (self.home / p).stat().st_mtime_ns for p in files}
        self.assertIn("up to date", self.install().stdout)
        self.assertEqual(times, {p: (self.home / p).stat().st_mtime_ns for p in files})
        managed = self.source / "dot_config/nvim/init.lua"
        managed.write_text("-- upstream change\n")
        self.assertIn("update .config/nvim/init.lua", self.install("DRYRUN=true").stdout)
        self.install()
        self.assertEqual((self.home / ".config/nvim/init.lua").read_text(), managed.read_text())

    def test_conflicts_are_preflighted_even_if_desired_bytes_match(self):
        self.install()
        init = self.home / ".config/nvim/init.lua"
        tmux = self.home / ".config/tmux/tmux.conf"
        (self.source / "dot_config/nvim/init.lua").write_text("-- local\n")
        init.write_text("-- local\n")
        tmux.unlink()
        result = self.install(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(".config/nvim/init.lua", result.stderr)
        self.assertFalse(tmux.exists())

    def test_preserve_parent_modes_recreate_missing_and_remove_retired_files(self):
        for parent in (".config", "scripts"):
            (self.home / parent).mkdir(mode=0o700)
        obsolete = self.source / "dot_config/nvim/lua/retired.lua"
        obsolete.write_text("-- old\n")
        self.install()
        for parent in (".config", "scripts"):
            self.assertEqual((self.home / parent).stat().st_mode & 0o777, 0o700)
            (self.home / parent).chmod(0o750)
        init = self.home / ".config/nvim/init.lua"
        init.unlink()
        obsolete.unlink()
        preview = self.install("DRYRUN=true").stdout
        self.assertIn("recreate .config/nvim/init.lua", preview)
        self.assertIn("remove .config/nvim/lua/retired.lua", preview)
        self.assertTrue((self.home / ".config/nvim/lua/retired.lua").exists())
        self.install()
        self.assertTrue(init.exists())
        self.assertFalse((self.home / ".config/nvim/lua/retired.lua").exists())
        self.assertIn("up to date", self.install().stdout)
        for parent in (".config", "scripts"):
            self.assertEqual((self.home / parent).stat().st_mode & 0o777, 0o750)

    def test_retired_modified_file_conflicts(self):
        obsolete = self.source / "dot_config/nvim/lua/retired.lua"
        obsolete.write_text("-- old\n")
        self.install()
        obsolete.unlink()
        target = self.home / ".config/nvim/lua/retired.lua"
        target.write_text("-- local\n")
        self.assertIn("retired.lua", self.install(check=False).stderr)
        self.assertEqual(target.read_text(), "-- local\n")

    def test_refuses_existing_config_symlinks_and_full_dotfiles(self):
        nvim = self.home / ".config/nvim"
        nvim.mkdir(parents=True)
        (nvim / "local.vim").write_text("local\n")
        self.assertIn(".config/nvim/local.vim", self.install(check=False).stderr)
        external = self.base / "external"
        external.mkdir()
        (self.home / "scripts").symlink_to(external, target_is_directory=True)
        self.assertIn("  scripts\n", self.install(check=False).stderr)
        self.assertEqual(list(external.iterdir()), [])
        default = self.home / ".config/chezmoi/jls5177-default/chezmoi.yaml"
        default.parent.mkdir(parents=True)
        default.touch()
        self.assertIn("Normal dotfiles", self.install(check=False).stderr)
        self.assertFalse((nvim / "init.lua").exists())
        # The opt-in skips only that refusal; existing files still stop the install.
        blocked = self.install("EDITOR_ALONGSIDE=1", check=False)
        self.assertNotIn("Normal dotfiles", blocked.stderr)
        self.assertIn("  scripts\n", blocked.stderr)
        (nvim / "local.vim").unlink()
        (self.home / "scripts").unlink()
        self.install("EDITOR_ALONGSIDE=1")
        self.assertTrue((nvim / "init.lua").exists())
        self.assertEqual(default.read_text(), "")


@unittest.skipUnless(NVIM, "Neovim not installed")
class NeovimTests(Profile):
    def setUp(self):
        super().setUp()
        version = self.run_command(NVIM, "--version").stdout.splitlines()[0]
        match = re.search(r"v(\d+)\.(\d+)", version)
        if not match or tuple(map(int, match.groups())) < (0, 13):
            self.skipTest("Neovim 0.13+ required")
        self.env["TEST_CONFIG"] = str(ROOT / "home/dot_config/nvim")
        self.env["TEST_ROOT"] = str(self.base)

    def file(self, name, content="int main(void) { return 0; }\n"):
        path = self.base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def lua(self, code):
        file = self.file("check.lua", """
          vim.opt.rtp:prepend(vim.env.TEST_CONFIG)
          vim.cmd("filetype plugin on")
          local root = vim.env.TEST_ROOT
          local function open(path)
            vim.cmd.edit({ args = { root .. "/" .. path }, magic = { file = false } })
            return vim.api.nvim_get_current_buf()
          end
          local function same(actual, expected)
            assert(vim.deep_equal(actual, expected), vim.inspect(actual) .. " != " .. vim.inspect(expected))
          end
          local function run()
        """ + textwrap.dedent(code) + """
          end
          local ok, err = xpcall(run, debug.traceback)
          if not ok then
            io.stderr:write(err .. "\\n")
            vim.cmd("cquit!")
          end
          vim.cmd("qa!")
        """)
        result = self.run_command(NVIM, "-u", "NONE", "--headless", "-i", "NONE", "-l", str(file))
        self.assertNotRegex(result.stderr, r"(?m)^E\d+:|Error in ")
        return result

    def test_protection_is_local_fast_and_does_not_invoke_resolver(self):
        self.file("build/conf/local.conf")
        self.file("build/tmp/work/override.c")
        self.file("build/tmp-blue/work-shared/kernel.c")
        self.file("scratch/tmp/work/loose.c")
        for fixture in range(100):
            self.file(f"scratch/dir/file{fixture}.c")
        self.lua("""
          local protect = require("editor.protect")
          local calls = 0
          require("editor.yocto").resolve = function() calls = calls + 1; return {} end
          protect.setup()
          open("scratch/tmp/work/loose.c")
          assert(vim.bo.modifiable and not vim.bo.readonly, "non-Yocto tmp/work was blocked")
          open("build/tmp-blue/work-shared/kernel.c")
          assert(not vim.bo.modifiable and vim.bo.readonly, "tmp variant was not protected")
          open("build/tmp/work/override.c")
          assert(not vim.bo.modifiable, "build output was not protected")
          local changes = {}
          for i = 0, 99 do changes[vim.uri_from_fname(root .. "/scratch/dir/file" .. i .. ".c")] = {} end
          local start = vim.uv.hrtime()
          assert(not protect.check({ changes = changes }))
          assert((vim.uv.hrtime() - start) / 1e6 < 50, "100-file protection check exceeded 50 ms")
          same(calls, 0)
        """)

    def test_inline_copilot_requires_project_and_rejects_credentials(self):
        secrets = ("secrets.py", "secrets.h", "arduino_secrets.h", "passwords.py", "vault_pass.py", "id_rsa", "key.P12", "cert.pfx", "store.jks", "db.kdbx", "sign.gpg", "backup.asc",
                   ".gnupg/a", ".git-credentials", ".npmrc", ".pypirc", ".pgpass", ".my.cnf", ".kube/config",
                   ".docker/config.json", ".aws/config", ".azure/profile.json", "gh/hosts.yml", "rclone.conf",
                   "prod-secret.json", "foo.env", "foo.env.local", "vars.tfvars", "a.tfstate",
                   "chezmoi/age-identity.txt", "age/keys.txt", "sourcegraph/editor.json", ".zsh_history",
                   ".local/share/fish/fish_history", "etc/shadow-", "tmp/ansible-password-file",
                   "application_default_credentials.json", ".htpasswd", ".authinfo.gpg", "a.keystore",
                   "containers/auth.json", "wpa_supplicant.conf", "test.kubeconfig", "vault/token", "vault/password")
        self.env["TEST_SECRET_NAMES"] = json.dumps(secrets)
        for name in (*secrets, "keymap.key.c", "secretary.cpp", "id_table.c", "id_allocator.hpp",
                     "secret_store.cpp", "vault/worker.c", "chezmoi/worker.c"):
            self.file("repo/" + name)
        self.file("repo/.git/HEAD")
        self.file("loose.c")
        (self.base / "repo/alias.c").symlink_to(self.base / "repo/id_rsa")
        self.lua("""
          local copilot = require("editor.copilot")
          local state = require("editor.state")
          state.write(state.dir .. "/copilot-mode", "inline\\n")
          local real_root = vim.fs.root
          vim.fs.root = function(path, markers)
            local found = real_root(path, markers)
            return found and vim.startswith(found, root .. "/") and found or nil
          end
          assert(not copilot.should_attach(open("loose.c")), "inline attached to a loose file")
          for _, name in ipairs(vim.json.decode(vim.env.TEST_SECRET_NAMES)) do
            assert(not copilot.allowed(open("repo/" .. name)), "credential was eligible: " .. name)
          end
          assert(not copilot.allowed(open("repo/alias.c")))
          assert(copilot.should_attach(open("repo/keymap.key.c")))
          assert(copilot.should_attach(open("repo/secretary.cpp")))
          for _, src in ipairs({"id_table.c", "id_allocator.hpp", "secret_store.cpp", "vault/worker.c", "chezmoi/worker.c"}) do
            assert(copilot.should_attach(open("repo/" .. src)), src .. " should not be excluded")
          end
          local notice
          vim.notify = function(text) notice = text end
          open("repo/.htpasswd")
          copilot.suggest()
          assert(notice and notice:find("credential", 1, true))
          open("loose.c")
          copilot.suggest()
          assert(notice and notice:find("project", 1, true))
        """)

    def test_kernel_checkout_chooses_a_build_and_keeps_its_own_clangd(self):
        self.file("ws/linux/a.c")
        self.file("ws/build/one/tmp/work-shared/m/kernel-source/a.c")
        for name in ("checkout-db", "build-db"):
            (self.base / name).mkdir()
        self.script("yocto-clangd", f"""\
            #!{sys.executable}
            import json, os, pathlib, sys
            root = pathlib.Path(os.environ["TEST_ROOT"])
            args = sys.argv[1:]
            with open(root / "calls", "a") as calls:
                calls.write(json.dumps(args) + "\\n")
            if args[0] == "index":
                print(json.dumps({{"scopes": {{"kernel": {{"database_dir": str(root / "checkout-db")}}}}}}))
                sys.exit()
            info = {{"version": 1, "scope": "kernel", "build": str(root / "ws/build/one"), "query_drivers": [],
                     "state": "ok", "database_dir": str(root / "build-db"), "index_command": None, "choices": []}}
            if "/ws/linux/" in args[-1]:
                info.update(source=str(root / "ws/linux"), database_dir=str(root / "checkout-db"))
                if "--choices" in args or not any('"index"' in call for call in open(root / "calls")):
                    info.update(state="missing", build=None, database_dir=None, reason="not indexed", choices=[
                        {{"build": "/b/one", "object": "/b/one/obj", "kernel": "6.1.51", "recipe": "linux-demo"}},
                        {{"build": "/b/two", "object": "/b/two/obj", "kernel": "6.1.99", "recipe": "linux-demo"}},
                        {{"build": "/b/two", "object": "/b/two/other", "kernel": "6.1.99", "recipe": "linux-demo"}}])
            print(json.dumps(info))
        """)
        self.script("clangd", f"""\
            #!{sys.executable}
            import json, sys
            inp, out = sys.stdin.buffer, sys.stdout.buffer
            while line := inp.readline():
                size = int(line.split(b":")[1])
                while inp.readline().strip():
                    pass
                msg = json.loads(inp.read(size))
                if msg.get("method") == "exit":
                    break
                if "id" in msg:
                    payload = json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": {{"capabilities": {{}}}}}}).encode()
                    out.write(f"Content-Length: {{len(payload)}}\\r\\n\\r\\n".encode() + payload)
                    out.flush()
        """)
        self.lua("""
          local notices, shown, labels = {}, {}, nil
          vim.notify = function(message, _, opts)
            notices[#notices + 1] = message
            shown[#shown + 1] = opts or {}
          end
          vim.ui.select = function(items, opts, done)
            labels = vim.tbl_map(opts.format_item, items)
            done(items[2])
          end
          local yocto = require("editor.yocto")
          require("config.autocmds")
          yocto.setup("clangd", { cmd = { "clangd" }, filetypes = { "c" }, root_markers = { ".git" } })
          local function client(buf) return vim.lsp.get_clients({ bufnr = buf, name = "clangd" })[1] end
          local function calls()
            return vim.tbl_map(vim.json.decode, vim.fn.readfile(root .. "/calls"))
          end
          local built = open("ws/build/one/tmp/work-shared/m/kernel-source/a.c")
          assert(vim.wait(5000, function() return client(built) end))
          local first = client(built).id
          local buf = open("ws/linux/a.c")
          assert(vim.wait(5000, function() return #notices > 0 end))
          assert(notices[#notices]:find("choose a build", 1, true), notices[#notices])
          same(shown[#shown].timeout, false)
          local id = shown[#shown].id
          assert(not client(buf), "clangd started without any settings")
          vim.cmd("YoctoIndex")
          assert(vim.wait(5000, function() return client(buf) end), vim.inspect(notices))
          assert(vim.wait(5000, function() return notices[#notices] == "Index finished" end), vim.inspect(notices))
          same({ shown[#shown].id, shown[#shown].timeout }, { id, 3000 })
          same(labels, { "one  (Linux 6.1.51, linux-demo)", "two  (Linux 6.1.99, linux-demo)  /b/two/obj",
            "two  (Linux 6.1.99, linux-demo)  /b/two/other" })
          local index = vim.tbl_filter(function(call) return call[1] == "index" end, calls())
          same(index, { { "index", "/b/two/obj", "--kernel", "--source", root .. "/ws/linux", "--json" } })
          assert(client(buf).id ~= first and client(built).id == first, "the two kernels shared or replaced a clangd")
          same(client(buf).config.root_dir, root .. "/ws/linux")
          vim.fn.mkdir(root .. "/elsewhere/linux/.git", "p")
          local resolve = yocto.resolve
          yocto.resolve = function() return { state = "ok", source = root .. "/elsewhere/linux", build = root .. "/ws/build/one" } end
          same(require("editor.search").spec("workspace", root .. "/elsewhere/linux/a.c").cwd, root .. "/elsewhere/linux")
          yocto.resolve = resolve
          labels = nil
          vim.cmd("YoctoIndex!")
          assert(vim.wait(5000, function() return labels end), "! did not ask again")
          assert(vim.wait(5000, function() return notices[#notices] == "Index finished" end))
          local system = vim.system
          for _ = 1, 2 do
            vim.system = function(argv, ...)
              if argv[2] == "index" then error("cannot start") end
              return system(argv, ...)
            end
            vim.cmd("YoctoIndex!")
            assert(notices[#notices]:find("cannot start", 1, true), "a failed start blocked the next one")
          end
          vim.system = system

          -- Another recipe's message has its own identity, and goes away once it is resolved.
          local hidden = {}
          Snacks = { notifier = { hide = function(id) hidden[#hidden + 1] = id end } }
          local states = { a = "missing", b = "missing" }
          yocto.resolve = function(path)
            local name = path:match("(%w)%.c$")
            return { state = states[name], build = root, scope = "userspace", recipe = name, database_dir = root .. "/build-db",
              index_command = { "yocto-clangd", "index", root, "--recipe", name } }
          end
          yocto.attach(open("ws/linux/a.c"))
          local first_id = shown[#shown].id
          yocto.attach(open("ws/linux/b.c"))
          assert(shown[#shown].id ~= first_id, "two recipes share one message")
          states.b = "ok"
          yocto.attach(vim.api.nvim_get_current_buf())
          same(hidden, { shown[#shown].id })

          -- A kernel has one index, so choosing another recipe for it replaces the message.
          local recipe = "linux-a"
          yocto.resolve = function()
            return { state = "missing", build = root, scope = "kernel", recipe = recipe, source = root .. "/ws/linux",
              index_command = { "yocto-clangd", "index", recipe } }
          end
          yocto.attach(open("ws/linux/k1.c"))
          first_id = shown[#shown].id
          recipe = "linux-b"
          yocto.attach(open("ws/linux/k2.c"))
          assert(notices[#notices]:find("linux-b", 1, true), notices[#notices])
          same(shown[#shown].id, first_id)
        """)

    def test_client_scopes_protection_rename_and_index(self):
        for relative in ("build/alpha/workspace/sources/one/a.c", "build/alpha/workspace/sources/two/a.c",
                         "build/alpha/tmp/work-shared/linux/k.c", "build/beta/workspace/sources/one/a.c",
                         "build/gamma/workspace/sources/one/a.c", "build/alpha/workspace/sources/missing/a.c",
                         "build/alpha/workspace/sources/stale/a.c", "plain/a.c"):
            self.file(relative)
        self.file("plain/.git/HEAD")
        for build, scope in (("alpha", "userspace"), ("alpha", "userspace-second"),
                             ("alpha", "kernel"), ("beta", "userspace"), ("gamma", "userspace")):
            (self.base / "build" / build / "database" / scope).mkdir(parents=True)
        self.file("build/alpha/conf/local.conf")
        self.file("build/alpha/workspace/sources/one/crash.c")
        target = self.file("build/alpha/tmp/work/one/protected.c")
        (self.base / "alias.c").symlink_to(target)
        self.script("yocto-clangd", f"""\
            #!{sys.executable}
            import json, os, pathlib, sys
            root = pathlib.Path(os.environ["TEST_ROOT"])
            args = sys.argv[1:]
            if args[0] == "index":
                (root / "indexed").touch()
                sys.exit()
            path = pathlib.Path(args[-1]).resolve()
            parts = path.relative_to(root).parts
            info = {{"version": 1, "state": "none"}}
            if parts[0] == "build":
                build = root / "build" / parts[1]
                scope = "kernel" if "work-shared" in parts else "userspace"
                status = ("missing" if parts[1] == "gamma" and not (root / "indexed").exists() else
                          "unindexed" if "missing" in parts else "stale" if "stale" in parts else "ok")
                info.update(build=str(build), scope=scope, state=status,
                    database_dir=str(build / "database" / scope) +
                        ("-second" if parts[1] == "alpha" and scope == "userspace" and
                         (root / "generation").exists() else "") if status in ("ok", "stale") else None,
                    query_drivers=["/sdk/bin/gcc", "/sdk/bin/g++"],
                    index_command=["yocto-clangd", "index", str(build), "--recipe", "one"])
            print(json.dumps(info))
        """)
        self.script("clangd", f"""\
            #!{sys.executable}
            import json, os, pathlib, signal, sys
            inp = sys.stdin.buffer
            out = sys.stdout.buffer
            while line := inp.readline():
                size = int(line.split(b":")[1])
                while inp.readline().strip():
                    pass
                msg = json.loads(inp.read(size))
                method = msg.get("method")
                if method == "textDocument/didOpen" and msg["params"]["textDocument"]["uri"].endswith("/crash.c"):
                    os.kill(os.getpid(), signal.SIGKILL)
                if method == "exit":
                    break
                if "id" not in msg:
                    continue
                result = {{"capabilities": {{"textDocumentSync": 1, "renameProvider": True}}}} if method == "initialize" else None
                payload = json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": result}}).encode()
                out.write(f"Content-Length: {{len(payload)}}\\r\\n\\r\\n".encode() + payload)
                out.flush()
        """)
        self.lua("""
          local notices = {}
          vim.notify = function(message) notices[#notices+1] = message end
          vim.g.yocto_clangd_jobs = 2
          local yocto = require("editor.yocto")
          require("config.autocmds")
          local function client(buf)
            return vim.lsp.get_clients({ bufnr = buf, name = "clangd" })[1]
          end
          local function attached(buf)
            assert(vim.wait(5000, function() return client(buf) ~= nil end), vim.inspect(notices))
            return client(buf)
          end
          yocto.setup("clangd", { cmd = { "clangd" }, filetypes = { "c" }, root_markers = { ".git" } })
          local one = open("build/alpha/workspace/sources/one/a.c")
          local a = attached(one)
          local lease = "/.lease-" .. vim.uv.os_getpid()
          assert(vim.uv.fs_stat(a.config._yocto_database .. lease), "active database was not leased")
          local two = open("build/alpha/workspace/sources/two/a.c")
          same(a.id, attached(two).id)
          local kernel = open("build/alpha/tmp/work-shared/linux/k.c")
          local k = attached(kernel)
          local b = attached(open("build/beta/workspace/sources/one/a.c"))
          assert(a.id ~= k.id and a.id ~= b.id)
          same(a.config.cmd, { "nice", "-n", "10", "clangd", "-j=2",
            "--compile-commands-dir=" .. root .. "/build/alpha/database/userspace",
            "--query-driver=/sdk/bin/gcc,/sdk/bin/g++" })
          same(attached(open("build/alpha/workspace/sources/stale/a.c")).id, a.id)
          local stale_messages = #notices
          open("build/alpha/workspace/sources/stale/a.c")
          same(#notices, stale_messages)
          vim.fn.writefile({}, root .. "/generation")
          yocto.attach(two)
          local generation = attached(two)
          assert(generation.id ~= a.id and generation.config._yocto_database:match("second$"))
          same(attached(one).id, generation.id)
          same(client(kernel).id, k.id)
          assert(vim.wait(3000, function() return not vim.uv.fs_stat(a.config._yocto_database .. lease) end))
          local missing = open("build/alpha/workspace/sources/missing/a.c")
          assert(not client(missing))
          local unindexed = open("build/gamma/workspace/sources/one/a.c")
          assert(not client(unindexed))
          assert(notices[#notices]:find("yocto-clangd index " .. root .. "/build/gamma --recipe one", 1, true))
          vim.cmd.YoctoIndex()
          assert(attached(unindexed).id ~= a.id)
          local previous = attached(unindexed).id
          vim.cmd.YoctoIndex()
          assert(vim.wait(5000, function() return client(unindexed) and client(unindexed).id ~= previous end))
          local normal = open("plain/a.c")
          assert(not attached(normal).config._yocto_database)
          vim.g.yocto_clangd_executable = root .. "/no-clangd"
          local previous_notices = #notices
          local absent = open("build/alpha/workspace/sources/missing/no-clangd.c")
          assert(not client(absent))
          same(#notices, previous_notices)
          vim.g.yocto_clangd_executable = nil
          local protected = open("alias.c")
          assert(vim.bo[protected].readonly and not vim.bo[protected].modifiable)
          vim.g.yocto_clangd_cmd = root .. "/absent"
          same(yocto.resolve(root .. "/alias.c").state, "none")
          local edit = { changes = {
            [vim.uri_from_bufnr(normal)] = {{
              range = { start = { line = 0, character = 0 }, ["end"] = { line = 0, character = 3 } },
              newText = "void",
            }},
            [vim.uri_from_bufnr(protected)] = {},
          } }
          vim.lsp.handlers["textDocument/rename"](nil, edit, { client_id = attached(normal).id })
          assert(notices[#notices]:find("Refusing workspace edit", 1, true))
          same(vim.api.nvim_buf_get_lines(normal, 0, 1, false)[1], "int main(void) { return 0; }")
          local response = vim.lsp.handlers["workspace/applyEdit"](nil, {
            edit = { documentChanges = {{ kind = "rename", oldUri = vim.uri_from_bufnr(normal),
              newUri = vim.uri_from_fname(root .. "/build/alpha/tmp/work/new.c") }} },
          }, { client_id = attached(normal).id })
          assert(not response.applied and response.failureReason:find("disposable", 1, true))
          vim.g.yocto_clangd_cmd = "yocto-clangd"
          local crash = open("build/alpha/workspace/sources/one/crash.c")
          assert(vim.wait(8000, function()
            return vim.iter(notices):any(function(msg) return msg:find("restart limit", 1, true) end)
          end), "clangd crash did not reach the bounded restart limit")
          assert(vim.wait(3000, function() return not client(crash) end))
          assert(not vim.uv.fs_stat(generation.config._yocto_database .. lease))
          assert(vim.uv.fs_stat(k.config._yocto_database .. lease))
          k:stop(true)
          assert(vim.wait(3000, function() return not vim.uv.fs_stat(k.config._yocto_database .. lease) end))
          vim.wait(300)
          assert(not client(kernel), "deliberately stopped clangd restarted")
        """)

    @unittest.skipUnless(shutil.which("rg"), "ripgrep not installed")
    def test_search_roots_picker_commands_and_recipe_jumps(self):
        for relative in ("project/.git/HEAD", "project/.gitignore", "project/build/demo/conf/local.conf",
                         "project/build/demo/tmp/noise.c", "project/sstate-cache/noise.c",
                         "project/shared-downloads/noise.c", "project/build/demo/workspace/sources/one/target.c",
                         "project/meta/recipes/one_1.bb", "project/meta/recipes/include.inc",
                         "project/meta/classes/demo.bbclass", "project/other/one_%.bbappend",
                         "project/other/one_2.bbappend", "project/kernel/a.dts", "project/kernel/a.dtsi"):
            self.file(relative, "needle\n")
        self.file("project/.gitignore", "build/\n**/target.c\n")
        self.file("project/meta/recipes/one_1.bb", "require include.inc\ninherit demo\n")
        self.file("project/kernel/a.dts", '#include "a.dtsi"\n')
        self.lua("""
          local paths = require("editor.paths")
          local search = require("editor.search")
          require("editor.yocto").resolve = function()
            return { build = root .. "/project/build/demo",
              recipe_root = root .. "/project/build/demo/workspace/sources/one", kernel_root = root .. "/project/kernel" }
          end
          require("config.autocmds")
          open("project/meta/recipes/one_1.bb")
          same(vim.bo.filetype, "bitbake")
          local current = vim.api.nvim_buf_get_name(0)
          same(search.spec("workspace", current).cwd, root .. "/project")
          same(search.spec("recipe", current).cwd, root .. "/project/build/demo/workspace/sources/one")
          search.kernel(current, function(kernel) same(kernel, root .. "/project/kernel") end)
          local captured
          package.loaded["fzf-lua"] = {
            files = function(opts) captured = opts end,
            live_grep = function(opts) captured = opts end,
          }
          local function results(cmd)
            local result = vim.system({ "sh", "-c", cmd }, { cwd = captured.cwd, text = true }):wait()
            assert(result.code == 0, result.stderr)
            return result.stdout
          end
          search.open("workspace", true)
          local files = results(captured.cmd)
          assert(files:find("workspace/sources/one/target.c", 1, true) and not files:find("noise.c", 1, true))
          search.open("workspace")
          local hits = results(captured.cmd .. " needle")
          assert(hits:find("workspace/sources/one/target.c", 1, true) and not hits:find("noise.c", 1, true))
          require("editor.recipes").jump()
          assert(vim.api.nvim_buf_get_name(0):match("/include%.inc$"))
          open("project/meta/recipes/one_1.bb")
          vim.api.nvim_win_set_cursor(0, {2, 9})
          require("editor.recipes").jump()
          assert(vim.api.nvim_buf_get_name(0):match("/demo%.bbclass$"))
          open("project/meta/recipes/one_1.bb")
          require("editor.recipes").appends()
          assert(vim.api.nvim_buf_get_name(0):match("/one_%%%.bbappend$"))
          results(captured.cmd .. " -- -needle || true")
          search.open("kernel")
          assert(captured.rg_opts:match(" %-e$"), "a query starting with a dash would be read as a flag")
          vim.fn.mkdir(root .. "/ordinary/.git", "p")
          require("editor.yocto").resolve = function() return { state = "none" } end
          open("ordinary/a.c")
          local asked = {}
          LazyVim = { pick = function(name) return function() asked[#asked + 1] = name end end }
          captured = nil
          search.open("workspace", true)
          search.open("workspace")
          same(asked, { "files", "live_grep" })
          assert(not captured, "an ordinary project lost LazyVim's pickers")
          require("editor.yocto").resolve = function()
            return { build = root .. "/project/build/demo", kernel_root = root .. "/project/kernel" }
          end
          open("project/kernel/a.dts")
          same(vim.bo.filetype, "dts")
          require("editor.recipes").jump()
          assert(vim.api.nvim_buf_get_name(0):match("/a%.dtsi$"))
        """)

    def test_layer_device_trees_use_the_unpacked_kernel(self):
        shared = "ws/build/{}/tmp/work-shared/{}/kernel-source/"
        self.file("ws/build/one/conf/local.conf")
        for path in ("arch/arm/boot/dts/soc/soc.dtsi", "include/dt-bindings/gpio/chip.h", "include/other/chip.h"):
            self.file(shared.format("one", "m1") + path)
        self.file("ws/meta/dts/board.dts", '#include "near.dtsi"\n#include "soc.dtsi"\n'
                                           '#include <dt-bindings/gpio/chip.h>\n#include "missing.dtsi"\n')
        self.file("ws/meta/dts/near.dtsi")
        self.file(shared.format("two", "m2") + "arch/arm/boot/dts/soc/soc.dtsi")
        self.lua("""
          require("config.autocmds")
          require("editor.yocto").resolve = function() return { state = "none" } end
          local messages, choices, picked = {}, nil, nil
          vim.notify = function(message) messages[#messages + 1] = message end
          vim.ui.select = function(items, _, done) choices = items; done(items[#items]) end
          local kernel = root .. "/ws/build/one/tmp/work-shared/m1/kernel-source"
          local function jump(line)
            open("ws/meta/dts/board.dts")
            vim.api.nvim_win_set_cursor(0, {line, 0})
            require("editor.recipes").jump()
            return vim.api.nvim_buf_get_name(0)
          end
          same(jump(1), root .. "/ws/meta/dts/near.dtsi")
          same(jump(2), kernel .. "/arch/arm/boot/dts/soc/soc.dtsi")
          same(jump(3), kernel .. "/include/dt-bindings/gpio/chip.h")
          jump(4)
          same(messages[#messages], "No missing.dtsi found")
          package.loaded["fzf-lua"] = { live_grep = function(opts) picked = opts.cwd end }
          open("ws/meta/dts/board.dts")
          require("editor.search").open("kernel")
          same(picked, kernel)
          assert(not choices, "one kernel needs no choice")
          vim.fn.mkdir(root .. "/ws/build/two/conf", "p")
          require("editor.search").open("kernel")
          same(#choices, 2)
          same(picked, root .. "/ws/build/two/tmp/work-shared/m2/kernel-source")
          jump(2)
          same(#choices, 2)
          open("ws/meta/dts/board.dts")
          require("editor.yocto").index(0)
          assert(messages[#messages]:find("Device trees don't need an index", 1, true))
        """)

    def test_patched_sources_are_listed_searched_and_opened_as_real_files(self):
        work = "ws/build/one/tmp/work/arm-oe-linux/"
        self.file("ws/build/one/conf/local.conf")
        for path in ("app/1.0/git/src/main.c", "app/1.0/build/generated.c", "app/1.0/git/.pc/main.c",
                     "loose/1.0/tool.c", "loose/1.0/temp/log.c"):
            self.file(work + path, "needle\n")
        self.file("ws/meta/a.bb")
        helper = self.base / "yocto-clangd"
        helper.symlink_to(ROOT / "home/scripts/executable_yocto-clangd")
        self.env["XDG_CACHE_HOME"] = str(self.base / "cache")
        self.lua("""
          vim.g.yocto_clangd_cmd = root .. "/yocto-clangd"
          require("config.autocmds")
          local opts
          package.loaded["fzf-lua"] = { files = function(o) opts = o end, live_grep = function(o) opts = o end }
          local function run(command)
            local result = vim.system({ "sh", "-c", command }, { cwd = opts.cwd, text = true }):wait()
            return result.stdout
          end
          local function ask(action)
            opts = nil
            open("ws/meta/a.bb")
            require("editor.sources")[action]()
            assert(vim.wait(10000, function() return opts end), "picker did not open")
            for _, bare in ipairs({ "%s%-0", "%s%-%-%s", "%s%-%-hidden" }) do
              assert(not (opts.raw_cmd or opts.cmd):match(bare), "fzf-lua would rewrite " .. bare)
            end
          end
          ask("files")
          local files = vim.split(vim.trim(run(opts.raw_cmd)), "\\n")
          table.sort(files)
          same(files, { "app/src/main.c", "loose/tool.c" })
          ask("grep")
          local hits = run(opts.cmd .. " needle")
          assert(hits:find("app/src/main.c", 1, true) and not hits:find("generated", 1, true), hits)
          same(opts.actions["alt-i"], false)
          vim.fn.delete(root .. "/ws/build/one/tmp/work/arm-oe-linux/app", "rf")
          ask("grep")
          assert(run(opts.cmd .. " needle"):find("^[^\\n]*loose/tool.c"), "a single file's name was left out")
          ask("files")
          for _, path in ipairs({ "src/main.c" }) do
            vim.fn.mkdir(root .. "/ws/build/one/tmp/work/arm-oe-linux/app/1.0/git/src", "p")
            vim.fn.writefile({ "needle" }, root .. "/ws/build/one/tmp/work/arm-oe-linux/app/1.0/git/" .. path)
          end
          ask("files")
          for path, target in pairs({ ["app/src/main.c"] = "app/1.0/git/src/main.c", ["loose/tool.c"] = "loose/1.0/tool.c" }) do
            vim.cmd.edit(opts.cwd .. "/" .. path)
            same(vim.api.nvim_buf_get_name(0), root .. "/ws/build/one/tmp/work/arm-oe-linux/" .. target)
            assert(not vim.bo.modifiable, "disposable source was editable")
          end
        """)

    def test_compatible_string_opens_its_driver(self):
        kernel = "linux/"
        self.file(kernel + "Kbuild")
        self.file(kernel + "drivers/i2c/i2c-chip.c", '/* "acme,chip-i2c" */\nid = {\n\t{ .compatible = "acme,chip-i2c" },\n};\n')
        self.file(kernel + "drivers/leds/leds.c", '\t{ .compatible = "gpio-leds" },\n')
        self.file(kernel + "arch/mips/board.c", '\t{ .compatible = "gpio-leds" },\n\t{ .compatible = "acme,soc" },\n')
        self.file(kernel + "drivers/clk/a.c", 'CLK_OF_DECLARE(a, "fixed-clock", setup);\n')
        self.file(kernel + "drivers/clk/b.c", '{ .compatible = "fixed-clock" },\n{ .compatible = "fixed-clock" },\n')
        self.file(kernel + "arch/arm/boot/dts/board.dts",
                  'compatible = "acme,chip-i2c";\ncompatible = "acme,new-i2c",\n\t"acme,chip-i2c";\n'
                  'compatible = "gpio-leds";\ncompatible = "acme,soc";\ncompatible = "fixed-clock";\n'
                  'compatible = "acme.chip-i2c";\nstatus;\npinctrl-names = "gpio-leds";\n')
        self.file(kernel + "arch/arm/include/asm/Kbuild")
        self.file(kernel + "arch/arm/include/asm/io.h")
        self.lua("""
          require("config.autocmds")
          require("editor.yocto").resolve = function() return { state = "none" } end
          local message, choices
          vim.notify = function(text) message = text end
          vim.ui.select = function(items) choices = items end
          local function go(line, column, wait)
            message, choices = nil, nil
            open("linux/arch/arm/boot/dts/board.dts")
            vim.api.nvim_win_set_cursor(0, {line, column or 0})
            vim.api.nvim_feedkeys("gd", "mx", false)
            local dts = vim.api.nvim_get_current_buf()
            vim.wait(wait or 5000, function() return message or choices or vim.api.nvim_get_current_buf() ~= dts end)
            return vim.api.nvim_buf_get_name(0):sub(#root + 8) .. ":" .. vim.api.nvim_win_get_cursor(0)[1]
          end
          same(go(1, 18), "drivers/i2c/i2c-chip.c:3")
          vim.cmd.normal({ args = { vim.keycode("<C-o>") }, bang = true })
          assert(vim.api.nvim_buf_get_name(0):match("/board%.dts$"), "Ctrl-o did not return")
          same(go(2), "drivers/i2c/i2c-chip.c:3")
          go(2, 18)
          assert(message:find("No driver for acme,new-i2c", 1, true))
          same(go(4), "drivers/leds/leds.c:1")
          same(go(5), "arch/mips/board.c:2")
          go(6)
          same(#choices, 2)
          go(7)
          assert(message:find("No driver", 1, true), "the dot was treated as a wildcard")
          go(1, 18, 0)
          same(go(4, 18), "drivers/leds/leds.c:1")
          go(9, 18, 300)
          assert(not message and not choices, "another property was looked up")
          require("editor.search").kernel(root .. "/linux/arch/arm/include/asm/io.h", function(kernel)
            same(kernel, root .. "/linux")
          end)
        """)

    def test_copilot_modes_number_events_and_write_only_clipboard(self):
        self.file(".git/HEAD")
        for file in ("source.c", ".env.dev", "identity.age", "key.pem", "id.key", ".netrc", "credentials",
                     "vault.json", "vault/anything", "home/.ssh/passphrase"):
            self.file(file)
        (self.base / "symlink.c").symlink_to(self.base / ".env.dev")
        self.env["SSH_CONNECTION"] = "test"
        self.lua("""
          require("config.options")
          require("config.autocmds")
          local copilot = require("editor.copilot")
          local attachments = {}
          local enabled = true
          local refreshed = 0
          package.loaded.lazy = { load = function() end }
          package.loaded["copilot.client"] = {
            buf_attach = function(_, buf) attachments[buf] = true end,
            buf_detach_if_attached = function(buf) attachments[buf] = nil end,
            is_disabled = function() return not enabled end,
          }
          package.loaded["copilot.suggestion"] = {
            dismiss = function() end,
            setup = function()
              local group = vim.api.nvim_create_augroup("copilot.suggestion", { clear = true })
              vim.api.nvim_create_autocmd("CursorMovedI", {
                group = group, callback = function() refreshed = refreshed + 1 end,
              })
            end,
          }
          package.loaded["copilot.command"] = {
            enable = function() enabled = true end, disable = function() enabled = false end,
          }
          copilot.guard()
          require("copilot.suggestion").setup()
          copilot.setup()
          local buf = open("source.c")
          local client = require("copilot.client")
          same(copilot.mode(), "manual")
          client.buf_attach(false, buf)
          assert(not attachments[buf] and not vim.b.copilot_suggestion_auto_trigger)
          vim.api.nvim_exec_autocmds("CursorMovedI", {})
          same(refreshed, 0)
          copilot.cycle()
          assert(attachments[buf] and vim.b.copilot_suggestion_auto_trigger)
          vim.api.nvim_exec_autocmds("CursorMovedI", {})
          same(refreshed, 1)
          for _, secret in ipairs({".env.dev", "identity.age", "key.pem", "id.key", ".netrc", "credentials",
            "vault.json", "vault/anything", "home/.ssh/passphrase", "symlink.c"}) do
            local hidden = open(secret)
            client.buf_attach(true, hidden)
            assert(not attachments[hidden], secret)
            vim.api.nvim_exec_autocmds("CursorMovedI", {})
            same(refreshed, 1)
          end
          copilot.cycle()
          same(copilot.mode(), "off")
          assert(not enabled and not next(attachments))
          package.loaded["editor.copilot"] = nil
          same(require("editor.copilot").mode(), "off")
          copilot.cycle()
          same(copilot.mode(), "manual")
          open("source.c")
          assert(vim.wo.number and vim.wo.relativenumber)
          vim.api.nvim_exec_autocmds("InsertEnter", {})
          assert(vim.wo.number and not vim.wo.relativenumber)
          vim.api.nvim_exec_autocmds("InsertLeave", {})
          assert(vim.wo.relativenumber)
          local first = vim.api.nvim_get_current_win()
          vim.cmd.vsplit()
          assert(not vim.wo[first].relativenumber and vim.wo.relativenumber)
          vim.api.nvim_exec_autocmds("FocusLost", {})
          assert(not vim.wo.relativenumber)
          vim.api.nvim_exec_autocmds("FocusGained", {})
          assert(vim.wo.relativenumber)
          vim.fn.setreg('"', "local")
          same(vim.g.clipboard.paste["+"](), { {"local"}, "v" })
          assert(not vim.g.autoformat and not vim.o.autowrite and not vim.o.autowriteall)
        """)

    def test_seed_changes_do_not_update_installed_plugins_at_startup(self):
        repos = self.base / "plugins"
        repos.mkdir()
        pins = {}
        for name in ("LazyVim", "lazy.nvim", "sample"):
            repo = repos / name
            self.run_command("git", "init", "-q", "-b", "main", str(repo))
            for value in ("initial", "local update"):
                self.file(f"plugins/{name}/file", value)
                self.run_command("git", "-C", str(repo), "add", "file")
                self.run_command("git", "-C", str(repo), "-c", "user.name=Test", "-c",
                                 "user.email=test@example.org", "commit", "-qm", value)
            pins[name] = {"branch": "main", "commit": self.run_command(
                "git", "-C", str(repo), "rev-parse", "HEAD~1").stdout.strip()}
        self.file("plugins/LazyVim/lua/lazyvim/init.lua", "")
        self.file("plugins/lazy.nvim/lua/lazy/init.lua", "")
        self.file("profile/lazy-lock.json", json.dumps(pins))
        self.lua("""
          local state = require("editor.state")
          local lock = require("editor.lock")
          local path = root .. "/profile/lazy-lock.json"
          local repo = root .. "/plugins/sample"
          local function git(...)
            local result = vim.system({ "git", "-C", repo, ... }, { text = true }):wait()
            assert(result.code == 0, result.stderr)
            return vim.trim(result.stdout)
          end
          local updated = git("rev-parse", "main")
          local pin = vim.json.decode(state.read(path)).sample.commit
          local runtime = lock.runtime
          state.write(lock.stamp, vim.fn.sha256(state.read(path)))
          local runtime_pins = vim.json.decode(state.read(path))
          runtime_pins.sample.commit = updated
          state.write(runtime, vim.json.encode(runtime_pins))
          lock.prepare(root .. "/profile", root .. "/plugins")
          same(git("rev-parse", "HEAD"), updated)
          local seed = vim.json.decode(state.read(path))
          seed.addition = seed.sample
          state.write(path, vim.json.encode(seed))
          local messages = {}
          vim.notify = function(text) messages[#messages + 1] = text end
          local system = vim.system
          vim.system = function() error("startup ran a Git process") end
          local _, _, finish = lock.prepare(root .. "/profile", root .. "/plugins")
          vim.system = system
          finish()
          same(git("rev-parse", "HEAD"), updated)
          local actual = vim.json.decode(state.read(runtime))
          same(actual.sample.commit, updated)
          same(actual.addition, seed.addition)
          assert(vim.wait(1000, function() return #messages > 0 end))
          same(messages, {"Plugin updates are ready. Run :PluginSync"})
        """)

    def test_plugin_sync_prefetches_before_restoring_and_retries_interrupted_build(self):
        repos = self.base / "plugins"
        repos.mkdir()
        pins, updated = {}, {}
        for name in ("LazyVim", "lazy.nvim", "nvim-treesitter"):
            repo = repos / name
            self.run_command("git", "init", "-q", "-b", "main", str(repo))
            for value in ("initial", "updated"):
                relative = f"plugins/{name}/file"
                if name == "nvim-treesitter":
                    relative = f"plugins/{name}/lua/nvim-treesitter.lua"
                content = """
                  local install_dir
                  return {
                    setup = function(opts) install_dir = opts.install_dir end,
                    get_available = function() return { "cpp" } end,
                    install = function(langs)
                      assert(vim.deep_equal(langs, { "cpp" }))
                      return { pwait = function()
                        vim.fn.mkdir(install_dir .. "/parser", "p")
                        vim.fn.writefile({ "%s" }, install_dir .. "/parser/cpp.so")
                        return true, true
                      end }
                    end,
                  }
                """ % value if name == "nvim-treesitter" else value
                self.file(relative, content)
                self.run_command("git", "-C", str(repo), "add", ".")
                self.run_command("git", "-C", str(repo), "-c", "user.name=Test", "-c",
                                 "user.email=test@example.org", "commit", "-qm", value)
            pins[name] = {"branch": "main", "commit": self.run_command(
                "git", "-C", str(repo), "rev-parse", "HEAD~1").stdout.strip()}
            updated[name] = {"branch": "main", "commit": self.run_command(
                "git", "-C", str(repo), "rev-parse", "HEAD").stdout.strip()}
        self.file("config/nvim/lazy-lock.json", json.dumps(updated))
        self.file("old.json", json.dumps(pins))
        self.file("next.json", json.dumps(updated))
        self.lua("""
          local state = require("editor.state")
          local lock = require("editor.lock")
          local sync = require("editor.plugin_sync")
          local seed = vim.fn.stdpath("config") .. "/lazy-lock.json"
          local repo = root .. "/plugins/nvim-treesitter"
          local old_seed = state.read(root .. "/old.json")
          local next_seed = state.read(root .. "/next.json")
          state.write(lock.runtime, old_seed)
          state.write(lock.stamp, vim.fn.sha256(old_seed))
          local before, after = vim.json.decode(old_seed), vim.json.decode(next_seed)
          local plugins = {}
          local function command(dir, ...)
            local value = vim.system({"git", "-C", dir, ...}, { text = true }):wait()
            assert(value.code == 0, value.stderr)
            return vim.trim(value.stdout)
          end
          for name, revision in pairs(before) do
            local dir = root .. "/plugins/" .. name
            command(dir, "checkout", "--detach", revision.commit)
            plugins[name] = { name = name, dir = dir, url = "fixture", _ = { installed = true } }
          end
          package.loaded["lazy.core.config"] = { plugins = plugins, options = { root = root .. "/plugins" } }
          package.loaded["lazy.manage.git"] = { info = function(dir) return { commit = command(dir, "rev-parse", "HEAD") } end }
          local lockfile = {}
          package.loaded["lazy.manage.lock"] = lockfile
          package.loaded["lazy.core.plugin"] = { has_errors = function() return false end }
          local legacy = vim.fn.stdpath("data") .. "/site/parser/cpp.so"
          state.write(legacy, "old binary")
          local interrupt = true
          package.loaded["lazy.manage"] = {
            run = function(_, opts)
              for _, plugin in ipairs(opts.plugins) do
                command(plugin.dir, "checkout", "--detach", lockfile.lock[plugin.name].commit)
              end
            end,
            build = function()
              if interrupt then error("interrupted build") end
              lock.rebuild_parsers(root .. "/plugins")
            end,
          }
          local invalid = vim.deepcopy(after)
          invalid["nvim-treesitter"].commit = string.rep("d", 40)
          state.write(seed, vim.json.encode(invalid))
          local ok, failure = pcall(sync.worker)
          assert(not ok and failure:find("Could not fetch", 1, true))
          for name, revision in pairs(before) do
            same(command(plugins[name].dir, "rev-parse", "HEAD"), revision.commit)
          end
          state.write(seed, next_seed)
          local stale = repo .. "/.git/index.lock"
          state.write(stale, "")
          ok, failure = pcall(sync.worker)
          assert(not ok and failure:find(stale, 1, true))
          vim.uv.fs_unlink(stale)
          ok, failure = pcall(sync.worker)
          assert(not ok and failure:find("interrupted build", 1, true))
          same(state.read(lock.runtime), old_seed)
          interrupt = false
          sync.worker()
          local next_pin = vim.json.decode(next_seed)["nvim-treesitter"].commit
          local parser = vim.fn.stdpath("data") .. "/dotfiles-parsers/" .. next_pin .. "/parser/cpp.so"
          assert(state.read(parser) == "updated\\n", "seed update did not rebuild the installed parser")
          same(state.read(legacy), "old binary")
          same(state.read(lock.runtime), next_seed)
          same(state.read(lock.stamp), vim.fn.sha256(next_seed))
        """)


if __name__ == "__main__":
    unittest.main()
