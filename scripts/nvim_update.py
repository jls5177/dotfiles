#!/usr/bin/env python3
"""Generate and verify an updated seed without touching the installed editor."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "home/dot_config/nvim"
SEED = CONFIG / "readonly_lazy-lock.json"


def isolated(profile):
    env = os.environ.copy()
    for key, dirname in {
        "HOME": "home", "XDG_CONFIG_HOME": "config", "XDG_STATE_HOME": "state", "XDG_CACHE_HOME": "cache",
        "XDG_DATA_HOME": "data", "XDG_RUNTIME_DIR": "runtime", "TMPDIR": "scratch",
    }.items():
        directory = profile / dirname
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        env[key] = str(directory)
    config = Path(env["XDG_CONFIG_HOME"]) / "nvim"
    shutil.copytree(CONFIG, config)
    shutil.copyfile(SEED, config / "lazy-lock.json")
    (config / SEED.name).unlink()
    for key in ("NVIM_APPNAME", "NVIM", "VIM", "VIMRUNTIME", "VIMINIT", "EXINIT", "GIT_DIR", "GIT_WORK_TREE"):
        env.pop(key, None)
    env.update(XDG_CONFIG_DIRS=str(profile / "config"), XDG_DATA_DIRS=str(profile / "data"),
               GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1", DOTFILES_NVIM_CHECK="1")
    return env, config / "lazy-lock.json"


def headless(nvim, env, command):
    result = subprocess.run([nvim, "--headless", "-i", "NONE", "-c", command, "-c", "qa!"],
                            env=env, cwd=env["HOME"], text=True, capture_output=True, timeout=600)
    if result.returncode or re.search(r"(?m)^E\d+:|Error detected|Error in ", result.stdout + result.stderr):
        raise ValueError("headless Neovim failed:\n" + (result.stderr or result.stdout).strip()[-4000:])


def main():
    nvim = shutil.which(os.environ.get("NVIM_BIN", "nvim"))
    if not nvim:
        sys.exit("Neovim is required; install Neovim 0.13 or set NVIM_BIN.")
    with tempfile.TemporaryDirectory(prefix=".nvim-update-", dir=ROOT) as tmp:
        stage = Path(tmp)
        env, copy = isolated(stage)
        initial = json.loads(copy.read_text())
        headless(nvim, env, """lua local ok, err = pcall(function()
          assert(vim.fn.has("nvim-0.13") == 1, "Neovim 0.13 or later is required")
          require("lazy.manage").update({ wait = true, show = false })
          for name, plugin in pairs(require("lazy.core.config").plugins) do
            assert(not require("lazy.core.plugin").has_errors(plugin), "Lazy update failed: " .. name)
          end
        end); if not ok then io.stderr:write(tostring(err) .. "\\n"); vim.cmd.cquit() end""".replace("\n", " "))
        runtime = Path(env["XDG_STATE_HOME"]) / "nvim/dotfiles/lazy-lock.json"
        new = json.loads(runtime.read_text())
        new["lazy.nvim"] = initial["lazy.nvim"]
        if new.get("LazyVim") != initial["LazyVim"]:
            raise ValueError("LazyVim changed; update its pinned release separately")
        formatted = "{\n" + ",\n".join(
            f'  {json.dumps(name)}: {{ "branch": {json.dumps(pin["branch"])}, "commit": {json.dumps(pin["commit"])} }}'
            for name, pin in sorted(new.items())
        ) + "\n}\n"
        copy.write_text(formatted)
        # Reopen the existing profile with the prior installed revisions, not
        # merely the already-updated checkouts from Lazy's update command.
        plugins = Path(env["XDG_DATA_HOME"]) / "nvim/lazy"
        for name, pin in initial.items():
            if new.get(name) != pin and (plugins / name / ".git").is_dir():
                subprocess.run(["git", "-C", str(plugins / name), "checkout", "--detach", pin["commit"]],
                               env=env, check=True, capture_output=True)
        runtime.write_text(SEED.read_text())
        headless(nvim, env, """lua local ok, err = pcall(function()
          local lock = require("editor.lock")
          local state = require("editor.state")
          local seed = state.read(vim.fn.stdpath("config") .. "/lazy-lock.json")
          local synced, failure
          vim.notify = function(message, ...)
            synced = synced or message == "Plugins synced. Restart Neovim."
            if message:match("^PluginSync failed") then failure = message end
          end
          vim.cmd.PluginSync()
          assert(vim.wait(300000, function() return synced or failure end), "PluginSync timed out")
          assert(synced, failure)
          assert(state.read(lock.stamp) == vim.fn.sha256(seed), "PluginSync did not apply the seed")
        end); if not ok then io.stderr:write(tostring(err) .. "\\n"); vim.cmd.cquit() end""".replace("\n", " "))
        headless(nvim, env, """lua local ok, err = pcall(function()
          assert(not vim.g.autoformat and not vim.o.autowrite, "automatic edits are enabled")
          assert(vim.wait(10000, function() return vim.fn.exists(":YoctoIndex") == 2 end),
            "editor startup did not finish")
          vim.api.nvim_exec_autocmds("User", { pattern = "VeryLazy" })
          require("lazy").load({ plugins = { "blink.cmp" } })
          assert(not vim.tbl_contains(require("blink.cmp.config").sources.default, "copilot"),
            "Copilot is a completion source")
          assert(not package.loaded["copilot"], "Copilot ran during startup")
          local state = require("editor.state")
          local seed = state.read(vim.fn.stdpath("config") .. "/lazy-lock.json")
          assert(state.read(state.dir .. "/lazy-seed.sha256") == vim.fn.sha256(seed),
            "seed was not applied by PluginSync")
          vim.cmd.checkhealth({ args = {"lazy", "lazyvim"} })
          assert(vim.wait(10000, function() return vim.bo.filetype == "checkhealth" end),
            "checkhealth did not finish")
          for _, line in ipairs(vim.api.nvim_buf_get_lines(0, 0, -1, false)) do
            assert(not line:find("ERROR", 1, true), line)
          end
        end); if not ok then io.stderr:write(tostring(err) .. "\\n"); vim.cmd.cquit() end""".replace("\n", " "))
        subprocess.run([sys.executable, str(ROOT / "tests/test_nvim.py"), "NeovimTests"],
                       cwd=ROOT, env={**env, "NVIM_BIN": nvim}, check=True)
        subprocess.run([sys.executable, str(ROOT / "tests/test_sourcegraph.py")],
                       cwd=ROOT, env={**env, "NVIM_BIN": nvim}, check=True)
        fixture = Path(env["HOME"])
        (fixture / ".git").mkdir()
        (fixture / "meta").mkdir()
        (fixture / "kernel").mkdir()
        (fixture / "meta/fixture.bb").write_text("require fixture.inc\n")
        for name in ("fixture.inc", "fixture.bbappend"):
            (fixture / "meta" / name).touch()
        headless(nvim, env, "lua dofile(" + json.dumps(str(ROOT / "tests/editor_keypress.lua")) + "); "
                 "assert(vim.wait(30000, function() return vim.uv.fs_stat('keypress-result.txt') end))")
        if formatted != SEED.read_text():
            candidate = stage / "readonly_lazy-lock.json"
            candidate.write_text(formatted)
            candidate.replace(SEED)
            print("Updated Neovim seed lock; review it with git diff.")
        else:
            print("The Neovim seed lock is up to date.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Neovim update failed; seed unchanged: {error}")
