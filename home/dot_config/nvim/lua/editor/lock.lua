local state = require("editor.state")
local uv = vim.uv
local M = {}
local bootstrap_repos = { ["lazy.nvim"] = "folke/lazy.nvim", LazyVim = "LazyVim/LazyVim" }

local function git(dir, ...)
  return vim.system({ "git", "-C", dir, ... }, {
    text = true, timeout = 30000, env = { GIT_TERMINAL_PROMPT = "0" },
  }):wait()
end

local function checked(result)
  assert(result.code == 0, vim.trim(result.stderr or "git failed"))
end

local function head(dir)
  return vim.trim(git(dir, "rev-parse", "HEAD").stdout or "")
end

local function bootstrap(root, name, repo, pin)
  local dir = root .. "/" .. name
  if uv.fs_stat(dir) then
    return
  end
  vim.fn.mkdir(root, "p")
  local stage = dir .. "." .. uv.os_getpid()
  local ok, err = pcall(function()
    vim.fn.mkdir(stage, "p")
    checked(git(stage, "init", "-q"))
    checked(git(stage, "remote", "add", "origin", "https://github.com/" .. repo .. ".git"))
    checked(git(stage, "fetch", "--filter=blob:none", "origin",
      "+refs/heads/" .. pin.branch .. ":refs/remotes/origin/" .. pin.branch, pin.commit))
    checked(git(stage, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/" .. pin.branch))
    checked(git(stage, "checkout", "--detach", pin.commit))
    local moved, move_error = uv.fs_rename(stage, dir)
    assert(moved or head(dir) == pin.commit, move_error)
  end)
  vim.fn.delete(stage, "rf")
  assert(ok, err)
end

local function fetch(dir, commit)
  if git(dir, "cat-file", "-e", commit .. "^{commit}").code ~= 0 then
    checked(git(dir, "fetch", "origin", commit))
  end
  -- Partial clones can have the commit but not its blobs. Materialize the
  -- target tree before moving any checkout.
  checked(git(dir, "archive", "--format=tar", "-o", "/dev/null", commit))
end

local function checkout(dir, commit)
  if head(dir) ~= commit then
    checked(git(dir, "checkout", "--detach", "--recurse-submodules", commit))
  end
end

function M.prepare(config, root)
  local seed = assert(state.read(config .. "/lazy-lock.json"), "Missing Neovim seed lock")
  local pins = vim.json.decode(seed)
  local runtime = state.dir .. "/lazy-lock.json"
  local stamp = state.dir .. "/lazy-seed.sha256"
  local journal = state.dir .. "/lazy-seed.pending.json"
  local warning = state.dir .. "/lazy-seed.warned"
  local hash = vim.fn.sha256(seed)
  local function warn()
    if state.read(warning) ~= hash then
      state.write(warning, hash)
      vim.schedule(function()
        vim.notify("Neovim seed update incomplete; using the previous plugin lock and retrying next start.",
          vim.log.levels.WARN)
      end)
    end
  end
  local function rollback(transaction)
    for name, revision in pairs(transaction.previous) do
      checkout(root .. "/" .. name, revision)
    end
    if transaction.runtime then
      state.write(runtime, transaction.runtime)
    else
      uv.fs_unlink(runtime)
    end
    uv.fs_unlink(journal)
  end
  local saved = state.read(journal)
  if saved then
    local pending = vim.json.decode(saved)
    if state.read(stamp) ~= pending.hash or not state.read(runtime) then
      rollback(pending)
    else
      uv.fs_unlink(journal)
    end
  end
  local old = state.read(runtime)
  local changed = state.read(stamp) ~= hash or not old
  local path = root .. "/lazy.nvim"
  if not changed then
    return path, runtime, function() end
  end

  local transaction = { previous = {}, runtime = old, hash = hash }
  local updates = {}
  local ok, err = pcall(function()
    for name, pin in pairs(pins) do
      local dir = root .. "/" .. name
      if uv.fs_stat(dir) then
        local revision = head(dir)
        if revision ~= pin.commit then
          assert(revision ~= "", "plugin checkout is not readable")
          fetch(dir, pin.commit)
          updates[name] = pin.commit
          transaction.previous[name] = revision
        end
      end
    end
    for name, repo in pairs(bootstrap_repos) do
      bootstrap(root, name, repo, assert(pins[name], "Missing seed pin for " .. name))
    end
    state.write(journal, vim.json.encode(transaction))
    for name, commit in pairs(updates) do
      checkout(root .. "/" .. name, commit)
    end
    if old then
      M.rebuild_parsers(root, pins, updates["nvim-treesitter"] ~= nil)
    end
    state.write(runtime, seed)
  end)
  if not ok then
    if state.read(journal) then
      rollback(transaction)
    end
    assert(old and uv.fs_stat(path), err)
    warn()
    return path, runtime, function() end
  end

  return path, runtime, function()
    local plugins = require("lazy.core.config").plugins
    local builds = {}
    for name, plugin in pairs(plugins) do
      local pin = pins[name]
      if plugin.url and (not pin or head(plugin.dir) ~= pin.commit) then
        error("Plugin " .. name .. " does not match the seed lock")
      end
      if updates[name] and plugin.build and name ~= "nvim-treesitter" then
        builds[#builds + 1] = plugin
      end
    end
    if #builds > 0 then
      require("lazy.manage").build({ plugins = builds, wait = true, show = false })
      for _, plugin in ipairs(builds) do
        assert(not require("lazy.core.plugin").has_errors(plugin), "Plugin build failed: " .. plugin.name)
      end
    end
    state.write(stamp, hash)
    uv.fs_unlink(journal)
    uv.fs_unlink(warning)
  end
end

function M.parser_dir(root, allow_legacy)
  local commit = head(root .. "/nvim-treesitter")
  local data = vim.fn.stdpath("data")
  local path = data .. "/dotfiles-parsers/" .. (commit ~= "" and commit or "initial")
  if allow_legacy and not uv.fs_stat(path) and uv.fs_stat(data .. "/site/parser") then
    return data .. "/site"
  end
  return path
end

function M.rebuild_parsers(root, pins, changed)
  local plugin = root .. "/nvim-treesitter"
  if not changed or not pins["nvim-treesitter"] then
    return
  end
  local destination = M.parser_dir(root)
  if uv.fs_stat(destination .. "/.complete") then
    return
  end
  local dirs = { vim.fn.stdpath("data") .. "/site/parser" }
  local base = vim.fs.dirname(destination)
  if uv.fs_stat(base) then
    for name in vim.fs.dir(base) do
      if name:match("^%x+$") and base .. "/" .. name ~= destination then
        dirs[#dirs + 1] = base .. "/" .. name .. "/parser"
      end
    end
  end
  local langs = {}
  for _, dir in ipairs(dirs) do
    if uv.fs_stat(dir) then
      for file in vim.fs.dir(dir) do
        local lang = file:match("^([%w_]+)%.so$")
        if lang then
          langs[lang] = true
        end
      end
    end
  end
  if not next(langs) then
    return
  end
  local stage = destination .. "." .. uv.os_getpid()
  local rtp = vim.o.runtimepath
  local ok, err = pcall(function()
    vim.fn.mkdir(stage, "p")
    vim.opt.rtp:prepend(plugin)
    local treesitter = require("nvim-treesitter")
    treesitter.setup({ install_dir = stage })
    local available = {}
    for _, lang in ipairs(treesitter.get_available()) do
      if langs[lang] then
        available[#available + 1] = lang
      end
    end
    if #available > 0 then
      local task = treesitter.install(available, { force = true, summary = true })
      local finished, installed = task:pwait(240000)
      if not finished or installed ~= true then
        task:close()
        error("Tree-sitter rebuild did not finish")
      end
    end
    state.write(stage .. "/.complete", "")
    if uv.fs_stat(destination) then
      vim.fn.delete(destination, "rf")
    end
    assert(uv.fs_rename(stage, destination))
  end)
  vim.o.runtimepath = rtp
  for name in pairs(package.loaded) do
    if name == "nvim-treesitter" or name:match("^nvim%-treesitter%.") then
      package.loaded[name] = nil
    end
  end
  vim.fn.delete(stage, "rf")
  assert(ok, err)
end

return M
