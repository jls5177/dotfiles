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
        self.tmp = tempfile.TemporaryDirectory(prefix="editor-test-", dir=os.environ.get("EDITOR_TEST_DIR", ROOT))
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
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
        self.assertEqual({p for p in files if p.startswith("scripts/")}, {"scripts/yocto-clangd"})
        self.assertTrue(all(p.startswith((".config/nvim/", ".config/tmux/", ".local/state/dotfiles-editor/", "scripts/"))
                            for p in files))
        lock = self.home / ".config/nvim/lazy-lock.json"
        self.assertFalse(lock.stat().st_mode & 0o222)
        self.assertTrue(os.access(self.home / "scripts/yocto-clangd", os.X_OK))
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
        self.assertIn(".config/tmux/tmux.conf", result.stderr)
        self.assertFalse(tmux.exists())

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

    def test_client_scopes_protection_rename_and_index(self):
        for relative in ("build/alpha/workspace/sources/one/a.c", "build/alpha/workspace/sources/two/a.c",
                         "build/alpha/tmp/work-shared/linux/k.c", "build/beta/workspace/sources/one/a.c",
                         "build/gamma/workspace/sources/one/a.c", "build/alpha/workspace/sources/missing/a.c",
                         "build/alpha/workspace/sources/stale/a.c", "plain/a.c"):
            self.file(relative)
        self.file("plain/.git/HEAD")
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
            import json, sys
            inp = sys.stdin.buffer
            out = sys.stdout.buffer
            while line := inp.readline():
                size = int(line.split(b":")[1])
                while inp.readline().strip():
                    pass
                msg = json.loads(inp.read(size))
                method = msg.get("method")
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
          same(search.spec("kernel", current).cwd, root .. "/project/kernel")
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
          open("project/kernel/a.dts")
          same(vim.bo.filetype, "dts")
          require("editor.recipes").jump()
          assert(vim.api.nvim_buf_get_name(0):match("/a%.dtsi$"))
        """)

    def test_copilot_modes_number_events_and_write_only_clipboard(self):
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

    def test_seed_changes_restore_plugins_but_local_updates_survive_restart(self):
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
          package.loaded["lazy.core.config"] = { plugins = { sample = { dir = repo, url = "fixture" } } }
          local _, runtime, finish = lock.prepare(root .. "/profile", root .. "/plugins")
          finish()
          same(git("rev-parse", "HEAD"), pin)
          git("checkout", "--detach", updated)
          state.write(runtime, "local update")
          lock.prepare(root .. "/profile", root .. "/plugins")
          same(git("rev-parse", "HEAD"), updated)
          same(state.read(runtime), "local update")
          state.write(path, state.read(path) .. "\\n")
          _, runtime, finish = lock.prepare(root .. "/profile", root .. "/plugins")
          finish()
          same(git("rev-parse", "HEAD"), pin)
          same(state.read(runtime), state.read(path))
        """)


if __name__ == "__main__":
    unittest.main()
