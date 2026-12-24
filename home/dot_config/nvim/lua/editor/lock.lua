local state = require("editor.state")
local uv = vim.uv
local M = {
  runtime = state.dir .. "/lazy-lock.json",
  stamp = state.dir .. "/lazy-seed.sha256",
  mutex = state.dir .. "/plugin-sync",
}
local repos = { ["lazy.nvim"] = "folke/lazy.nvim", LazyVim = "LazyVim/LazyVim" }
local notified

local function bootstrap(root, name, repo, pin, entry)
  local dir = root .. "/" .. name
  if uv.fs_stat(dir .. entry) then
    return
  end
  vim.fn.mkdir(root, "p")
  local stage = dir .. "." .. uv.os_getpid()
  local function git(...)
    local result = vim.system({ "git", "-C", stage, ... }, {
      text = true, timeout = 30000, env = { GIT_TERMINAL_PROMPT = "0" },
    }):wait()
    assert(result.code == 0, vim.trim(result.stderr or "Git failed"))
  end
  local ok, err = pcall(function()
    vim.fn.mkdir(stage, "p")
    git("init", "-q")
    git("remote", "add", "origin", "https://github.com/" .. repo .. ".git")
    git("fetch", "--filter=blob:none", "origin",
      "+refs/heads/" .. pin.branch .. ":refs/remotes/origin/" .. pin.branch, pin.commit)
    git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/" .. pin.branch)
    git("checkout", "--detach", pin.commit)
    assert(uv.fs_rename(stage, dir) or uv.fs_stat(dir .. entry))
  end)
  vim.fn.delete(stage, "rf")
  assert(ok, err)
end

function M.prepare(config, root)
  local seed = assert(state.read(config .. "/lazy-lock.json"), "Missing Neovim seed lock")
  local pins = vim.json.decode(seed)
  local path = root .. "/lazy.nvim"
  local entries = { ["lazy.nvim"] = "/lua/lazy/init.lua", LazyVim = "/lua/lazyvim/init.lua" }
  local first = not uv.fs_stat(path .. entries["lazy.nvim"]) or not uv.fs_stat(root .. "/LazyVim" .. entries.LazyVim)
  local hash = vim.fn.sha256(seed)
  if first then
    for name, repo in pairs(repos) do
      bootstrap(root, name, repo, assert(pins[name], "Missing seed pin for " .. name), entries[name])
    end
    state.write(M.runtime, seed)
  else
    local old = state.read(M.runtime)
    local valid, runtime = pcall(vim.json.decode, old or "")
    if not valid or type(runtime) ~= "table" then
      runtime = {}
    end
    local merged = not valid
    for name, pin in pairs(pins) do
      if not uv.fs_stat(root .. "/" .. name) then
        if not vim.deep_equal(runtime[name], pin) then
          runtime[name] = pin
          merged = true
        end
      end
    end
    if merged then
      state.write(M.runtime, vim.json.encode(runtime) .. "\n")
    end
  end
  return path, M.runtime, function()
    if first then
      local lazy = require("lazy.manage.git")
      for name, plugin in pairs(require("lazy.core.config").plugins) do
        if plugin.url then
          local info = lazy.info(plugin.dir)
          if not pins[name] or not info or info.commit ~= pins[name].commit then
            vim.schedule(function() vim.notify("Plugin updates are ready. Run :PluginSync") end)
            notified = true
            return
          end
        end
      end
      state.write(M.stamp, hash)
    elseif not notified and state.read(M.stamp) ~= hash and vim.env.DOTFILES_PLUGIN_SYNC ~= "1" then
      notified = true
      vim.schedule(function() vim.notify("Plugin updates are ready. Run :PluginSync") end)
    end
  end
end

function M.parser_dir(root)
  local git = require("lazy.manage.git").info(root .. "/nvim-treesitter")
  local data = vim.fn.stdpath("data")
  local path = data .. "/dotfiles-parsers/" .. (git and git.commit or "initial")
  -- Only use the legacy parser tree until the first explicit sync.
  local legacy = state.read(state.dir .. "/legacy-parsers.sha")
  if not uv.fs_stat(path) and (not legacy or (git and legacy == git.commit)) and uv.fs_stat(data .. "/site/parser")
  then
    return data .. "/site"
  end
  return path
end

-- Parsers this configuration needs besides LazyVim's own.
M.parsers = { "bitbake", "devicetree" }

function M.rebuild_parsers(root)
    local destination = M.parser_dir(root)
    if destination == vim.fn.stdpath("data") .. "/site" then
      local info = assert(require("lazy.manage.git").info(root .. "/nvim-treesitter"))
      destination = vim.fn.stdpath("data") .. "/dotfiles-parsers/" .. info.commit
    end
    local present = vim.iter(M.parsers):all(function(lang)
      return uv.fs_stat(destination .. "/parser/" .. lang .. ".so")
    end)
    if present and uv.fs_stat(destination .. "/.complete") then
      return
    end
    local data = vim.fn.stdpath("data")
    local base = data .. "/dotfiles-parsers"
    local dirs = { data .. "/site/parser", destination .. "/parser" }
    if uv.fs_stat(base) then
      for name in vim.fs.dir(base) do
        if name:match("^%x+$") then
          dirs[#dirs + 1] = base .. "/" .. name .. "/parser"
        end
      end
    end
    local used = {}
    for _, dir in ipairs(dirs) do
      if uv.fs_stat(dir) then
        for file in vim.fs.dir(dir) do
          local lang = file:match("^([%w_]+)%.so$")
          if lang then used[lang] = true end
        end
      end
    end
    if not next(used) then return end
    for _, lang in ipairs(M.parsers) do used[lang] = true end
    local rtp = vim.o.runtimepath
    vim.opt.rtp:prepend(root .. "/nvim-treesitter")
    local stage = destination .. "." .. uv.os_getpid()
    local ok, err = pcall(function()
      local treesitter = require("nvim-treesitter")
      treesitter.setup({ install_dir = stage })
      local langs = vim.tbl_filter(function(lang) return used[lang] end, treesitter.get_available())
      if #langs > 0 then
        local task = treesitter.install(langs, { summary = true })
        local finished, installed = task:pwait(240000)
        if not finished or installed ~= true then
          task:close()
          error("Tree-sitter rebuild did not finish")
        end
      end
      state.write(stage .. "/.complete", "")
      if uv.fs_stat(destination) then vim.fn.delete(destination, "rf") end
      assert(uv.fs_rename(stage, destination))
    end)
    vim.o.runtimepath = rtp
    vim.fn.delete(stage, "rf")
    assert(ok, err)
end

function M.command()
  vim.api.nvim_create_user_command("PluginSync", function() require("editor.plugin_sync").start() end,
    { desc = "Apply the managed plugin seed and rebuild plugins" })
end

return M
