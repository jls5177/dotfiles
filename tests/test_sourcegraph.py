#!/usr/bin/env python3
"""Test the Sourcegraph editor client without a network or real credentials."""

import shutil
import sys
import unittest

import test_nvim


@unittest.skipUnless(test_nvim.NVIM, "Neovim not installed")
class SourcegraphTests(test_nvim.Profile):
    lua = test_nvim.NeovimTests.lua
    file = test_nvim.NeovimTests.file

    def setUp(self):
        super().setUp()
        if self.run_command(test_nvim.NVIM, "--headless", "-u", "NONE", "-i", "NONE", "-c",
                            "if !has('nvim-0.13') | cquit | endif", "-c", "qa", check=False).returncode:
            self.skipTest("Neovim 0.13+ required")
        self.env.update(TEST_CONFIG=str(test_nvim.ROOT / "home/dot_config/nvim"), TEST_ROOT=str(self.base))
        self.script("curl", f"""\
            #!{sys.executable}
            import json, os, pathlib, sys, time
            request = sys.stdin.read()
            token = "fixture-access-" + "token"
            assert all(token not in arg for arg in sys.argv)
            assert sys.argv[1:4] == ["--disable", "--config", "-"]
            assert "--location" not in sys.argv and "-L" not in sys.argv
            assert "Authorization: token " + token in request
            root = pathlib.Path(os.environ["TEST_ROOT"])
            (root / "curl-argv.json").write_text(json.dumps(sys.argv))
            rev = "a" * 40
            repo = "git.example.com/demo/code"
            status, code = 200, 0
            def write(data):
                sys.stdout.write(data)
                sys.stdout.flush()
            def event(kind, payload):
                write("event: " + kind + "\\r\\ndata: " + json.dumps(payload) + "\\r\\n\\r\\n")
            if "currentUser" in request:
                write(json.dumps(dict(data=dict(currentUser=dict(username="fixture-user")))))
            elif "searchContexts" in request:
                page2 = "cursor-two" in request
                response = dict(nodes=[dict(spec="version-two" if page2 else "@demo/version-one")],
                                pageInfo=dict(hasNextPage=not page2, endCursor=None if page2 else "cursor-two"))
                write(json.dumps(dict(data=dict(searchContexts=response))))
            elif "commit(rev:" in request:
                assert rev in request and "main.c" in request
                file = dict(binary=False, content="line 1\\n\\x1b[31mline 2\\x1b[0m\\n/* vim: set ft=sh: */\\n")
                write(json.dumps(dict(data=dict(repository=dict(commit=dict(oid=rev, file=file))))))
            elif "q=unauthorized" in request:
                sys.stderr.write(token)
                status, code = 401, 22
            elif "q=redirect" in request:
                status = 302
            elif "q=timeout" in request:
                code = 28
                time.sleep(0.03)
            elif "q=cancel" in request:
                (root / "curl-started").touch()
                time.sleep(10)
            elif "q=error" in request:
                event("error", dict(message=token))
            elif "q=incomplete" in request:
                event("progress", dict(done=True))
            else:
                assert "v=V3" in request
                write("event: mat")
                time.sleep(0.02)
                write("ches\\r\\ndata: [{{broken\\r\\n\\r\\n")
                write("event: alert\\r\\ndata: ")
                time.sleep(0.02)
                write(json.dumps(dict(title="watch out\\x1b[31m " + token)) + "\\r\\n\\r\\n")
                event("matches", [
                    dict(type="content", repository=repo, commit=rev, path="src/main.c",
                         lineMatches=[dict(line="place\\x1b[2J\\x00" + token, lineNumber=1)]),
                    dict(type="path", repository=repo, commit=rev, path="src/a;$(echo bad).c"),
                    dict(type="symbol", repository=repo, commit=rev, path="src/main.c",
                         symbols=[dict(url="https://untrusted.example/#L3", name="hello", line=2)]),
                    dict(type="repo", repository=repo, description="example repo"),
                    dict(type="path", repository=repo, commit=rev, path="../escape"),
                    dict(type="repo", repository="git.example.com/\\nescape"),
                    dict(type="path", repository=repo, commit="main", path="src/not-pinned.c"),
                ])
                if "q=server-limit" in request:
                    event("progress", dict(done=True, skipped=[dict(reason="display")]))
                event("done", {{}})
            write("\\nDOTFILES_SOURCEGRAPH_HTTP:" + str(status))
            sys.exit(code)
        """)

    def test_stream_bounds_protocol_and_credentials(self):
        self.lua(r"""
          local sg = require("editor.sourcegraph")
          local client = require("editor.sg_client")
          local token = "fixture-access-" .. "token"
          local config = assert(client.validate({ url = "https://sourcegraph.example.com/", token = token }))
          same(config.url, "https://sourcegraph.example.com")
          assert(not client.validate({ url = "http://sourcegraph.example.com", token = token }))
          assert(not client.validate({ url = "https://other.example@sourcegraph.example.com", token = token }))
          assert(not client.validate({ url = "https://sourcegraph.example.com", token = "a\r\nheader" }))
          assert(not client.validate({ url = "https://sourcegraph.example.com", token = token, ca = "relative" }))
          assert(client.save(config))
          local path = client.config_path()
          same(bit.band(vim.uv.fs_stat(path).mode, 511), 384)
          same(client.load(), config)
          vim.uv.fs_chmod(path, 420)
          local missing, failure = client.load()
          assert(not missing and failure:find("private"))
          assert(not client.save(config))
          local target = path .. "-backup"
          assert(vim.uv.fs_rename(path, target))
          assert(vim.uv.fs_chmod(target, 384))
          assert(vim.uv.fs_symlink(target, path))
          assert(not client.load() and not client.save(config))
          assert(vim.uv.fs_unlink(path))
          assert(vim.uv.fs_rename(target, path))

          local function stream(query, opts, cancel)
            local value
            local stop = sg.stream(config, query, opts, function(err, rows, report)
              value = { err = err, rows = rows, report = report }
            end)
            assert(not value, "search callback was synchronous")
            if cancel then
              assert(vim.wait(3000, function() return vim.uv.fs_stat(root .. "/curl-started") ~= nil end))
              stop()
            end
            assert(vim.wait(3000, function() return value ~= nil end))
            return value
          end
          same(sg.literal("repo:x + \\\n/"), [[patternType:regexp /repo:x \+ \\\n\//]])
          local success = stream("success", {})
          assert(not success.err and success.report.malformed and not success.report.limit)
          same(#success.rows, 4)
          same(success.rows[1].line, 2)
          same(success.rows[1].text, "place [redacted]")
          same(success.rows[2].path, "src/a;$(echo bad).c")
          same(success.rows[3].line, 3)
          assert(not success.rows[4].path)
          same(success.report.alerts, { "watch out [redacted]" })
          local limited = stream("success", { limit = 2 })
          assert(not limited.err and limited.report.limit and #limited.rows == 2)
          assert(stream("server-limit", {}).report.limit)
          assert(stream("error", {}).err:find("reported a search error", 1, true))
          assert(stream("unauthorized", {}).err:find("HTTP 401", 1, true))
          assert(stream("redirect", {}).err:find("HTTP 302", 1, true))
          assert(stream("timeout", { timeout = 50 }).err:find("timed out", 1, true))
          assert(stream("incomplete", {}).err:find("before the done event", 1, true))
          assert(stream("cancel", {}, true).err:find("cancelled", 1, true))
          local argv = table.concat(vim.fn.readfile(root .. "/curl-argv.json"))
          assert(not argv:find(token, 1, true))
        """)

    @unittest.skipUnless(shutil.which("rg"), "ripgrep not installed")
    def test_login_context_picker_exact_buffer_and_local_actions(self):
        repo = self.base / "ws/nested"
        repo.mkdir(parents=True)
        self.run_command("git", "init", "-q", str(repo))
        self.run_command("git", "-C", str(repo), "remote", "add", "origin", "git@git.example.com:demo/code.git")
        self.file("ws/nested/src/main.c", "local version\nsecond local line\n")
        self.lua("""
          local sg = require("editor.sourcegraph")
          local client = require("editor.sg_client")
          local notices = {}
          vim.notify = function(text) notices[#notices+1] = text end
          vim.fn.input = function() return "https://sourcegraph.example.com" end
          vim.fn.inputsecret = function() return "fixture-access-" .. "token" end
          sg.setup()
          vim.cmd.SourcegraphLogin()
          assert(vim.wait(3000, function() return #notices > 0 end))
          same(notices, { "fixture-user" })
          local config = assert(client.load())
          same(sg.context(config), "global")
          vim.ui.select = function(options, opts, callback)
            same(options, { "global", "@demo/version-one", "version-two" })
            callback(options[3])
          end
          vim.cmd.SourcegraphContext()
          assert(vim.wait(3000, function() return sg.context(config) == "version-two" end))
          vim.opt.modeline = true
          vim.g.yocto_clangd_executable = root .. "/never-start"
          local clangd = require("editor.yocto")
          clangd.setup("clangd", { cmd = { "clangd" }, filetypes = { "c" } })
          vim.cmd.cd(root .. "/ws")
          local picker
          package.loaded["fzf-lua"] = {
            fzf_exec = function(lines, opts) picker = { lines = lines, opts = opts } end,
          }
          sg.search("needle")
          assert(vim.wait(3000, function() return picker ~= nil end))
          assert(picker.opts.prompt:find("version-two", 1, true))
          assert(picker.lines[1]:find("@aaaaaaaaaa src/main.c:2", 1, true))
          assert(not table.concat(picker.lines):find("\\27", 1, true))
          local prefix = "sourcegraph://git.example.com/demo/code@" .. string.rep("a", 40) .. "/src/"
          local other = vim.api.nvim_create_buf(false, true)
          vim.api.nvim_buf_set_name(other, prefix .. "main.cpp")
          vim.b[other].sourcegraph_loaded = true
          picker.opts.actions["ctrl-q"]({ picker.lines[1] })
          assert(vim.fn.getqflist()[1].bufnr ~= other, "quickfix reused a partial buffer name")
          vim.cmd.cc()
          assert(vim.wait(3000, function() return vim.b.sourcegraph_loaded end))
          local buf = vim.api.nvim_get_current_buf()
          assert(vim.api.nvim_buf_get_name(buf):match("^sourcegraph://git%.example%.com/demo/code@a+/src/main%.c$"))
          same(vim.api.nvim_win_get_cursor(0)[1], 2)
          same(vim.api.nvim_buf_get_lines(buf, 1, 2, false), { "line 2" })
          same(vim.bo[buf].filetype, "c")
          assert(vim.bo[buf].readonly and not vim.bo[buf].modifiable and not vim.bo[buf].modeline
            and not vim.bo[buf].swapfile and not vim.bo[buf].buflisted)
          assert(not require("editor.copilot").allowed(buf))
          same(#vim.lsp.get_clients({ bufnr = buf }), 0)

          picker.opts.actions["enter"]({ picker.lines[3] })
          same(vim.api.nvim_win_get_cursor(0)[1], 3)
          local url
          package.loaded["vim.ui.clipboard.osc52"] = {
            copy = function() return function(parts) url = parts[1] end end,
          }
          vim.env.SSH_CONNECTION = "fixture"
          picker.opts.actions["ctrl-o"]({ picker.lines[2] })
          assert(url:find("/-/blob/src/a%3B%24%28echo%20bad%29.c?L1", 1, true), url)
          picker.opts.actions["ctrl-l"]({ picker.lines[1] })
          assert(vim.wait(3000, function() return vim.api.nvim_buf_get_name(0):match("/nested/src/main%.c$") end))
          same(vim.api.nvim_buf_get_lines(0, 0, 1, false), { "local version" })
          assert(notices[#notices]:find("may differ", 1, true))
          vim.api.nvim_buf_delete(buf, { unload = true })
          assert(not vim.api.nvim_buf_is_loaded(buf))
          picker.opts.actions["enter"]({ picker.lines[3] })
          assert(vim.wait(3000, function()
            return vim.api.nvim_get_current_buf() == buf and vim.api.nvim_buf_line_count(buf) == 3
          end), "unloaded result did not display fetched content")
          same(vim.api.nvim_win_get_cursor(0)[1], 3)
          vim.cmd.edit(root .. "/ws/nested/src/main.c")
          vim.api.nvim_buf_delete(buf, { force = true })
          picker.opts.actions["enter"]({ picker.lines[1] })
          assert(vim.wait(3000, function() return vim.api.nvim_buf_get_name(0) == prefix .. "main.c" end))
        """)


if __name__ == "__main__":
    unittest.main()
