local state = require("editor.state")
local lock = require("editor.lock")
local uv = vim.uv
local M = {}

local function acquire()
  vim.fn.mkdir(state.dir, "p", 448)
  local path = lock.mutex
  return uv.fs_open(path, "a", 384)
end

local function git(dir, offline, ...)
  local result = vim.system({ "git", "-C", dir, ... }, {
    text = true, timeout = 30000,
    env = { GIT_TERMINAL_PROMPT = "0", GIT_NO_LAZY_FETCH = offline and "1" or "0" },
  }):wait()
  return result.code == 0, vim.trim(result.stderr or "")
end

local function prefetch(plugin, pin)
  local function available()
    return git(plugin.dir, true, "archive", "--format=tar", "-o", "/dev/null", pin.commit)
  end
  if available() then
    return
  end
  assert(git(plugin.dir, true, "fetch", "--no-tags", "origin", pin.commit))
  -- On a partial clone Git may fetch missing trees/blobs lazily here, still
  -- before any checkout or build. Confirm all objects are then available offline.
  assert(git(plugin.dir, false, "archive", "--format=tar", "-o", "/dev/null", pin.commit))
  assert(available())
end

local function check_index_lock(plugin)
  local path = plugin.dir .. "/.git/index.lock"
  if uv.fs_lstat(path) then
    error("Git index lock exists: " .. path
      .. ". If no Git process is using it, remove that file and run :PluginSync again.", 0)
  end
end

function M.worker()
  local config = require("lazy.core.config")
  local git_info = require("lazy.manage.git").info
  local seed = assert(state.read(vim.fn.stdpath("config") .. "/lazy-lock.json"))
  local pins = vim.json.decode(seed)
  local targets = {}
  for name, pin in pairs(pins) do
    local plugin = config.plugins[name]
    if not plugin and uv.fs_stat(config.options.root .. "/" .. name .. "/.git") then
      plugin = { name = name, dir = config.options.root .. "/" .. name, _ = { installed = true } }
    end
    if plugin and plugin._.installed then
      assert(type(pin.commit) == "string" and #pin.commit == 40 and pin.commit:match("^%x+$"),
        "Invalid seed revision for " .. name)
      targets[#targets + 1] = plugin
    end
    for name, plugin in pairs(config.plugins) do
      if plugin.url and not plugin._.is_local and not plugin._.installed then
        error("Missing plugin " .. name .. "; restart Neovim to install it before syncing", 0)
      end
    end
  end
  table.sort(targets, function(a, b) return a.name < b.name end)
  for _, plugin in ipairs(targets) do
    check_index_lock(plugin)
    print("Checking " .. plugin.name)
    local ok, err = pcall(prefetch, plugin, pins[plugin.name])
    if not ok then
      error("Could not fetch " .. plugin.name .. ": " .. tostring(err), 0)
    end
  end
  for _, plugin in ipairs(targets) do
    check_index_lock(plugin)
  end
  for _, plugin in ipairs(targets) do
    local clean, detail = git(plugin.dir, true, "diff", "--quiet", "HEAD", "--")
    if not clean then
      error("Cannot restore locally modified plugin " .. plugin.name .. ": " .. detail, 0)
    end
  end

  local ts = config.plugins["nvim-treesitter"]
  if ts and uv.fs_stat(vim.fn.stdpath("data") .. "/site/parser") then
    local path = state.dir .. "/legacy-parsers.sha"
    local info = git_info(ts.dir)
    if not state.read(path) and info and info.commit then
      state.write(path, info.commit)
    end
  end
  local restore = require("lazy.manage.lock")
  restore.lock, restore._loaded = pins, true
  vim.env.GIT_NO_LAZY_FETCH = "1"
  print("Restoring plugin checkouts")
  local lazy = require("lazy.manage")
  lazy.run({
    pipeline = { { "git.checkout", lockfile = true }, "plugin.docs" },
  }, { plugins = targets, wait = true, show = false })
  local builds = {}
  for _, plugin in ipairs(targets) do
    local info = git_info(plugin.dir)
    assert(info and info.commit == pins[plugin.name].commit, "Checkout did not reach seed pin: " .. plugin.name)
    if config.plugins[plugin.name] then
      builds[#builds + 1] = plugin
    end
  end
  print("Running plugin builds")
  vim.env.DOTFILES_PARSER_REBUILD = "1"
  lazy.build({ plugins = builds, wait = true, show = false })
  for _, plugin in ipairs(builds) do
    assert(not require("lazy.core.plugin").has_errors(plugin), "Plugin build failed: " .. plugin.name)
  end
  assert(state.read(vim.fn.stdpath("config") .. "/lazy-lock.json") == seed, "Seed changed during sync; retry")
  state.write(lock.runtime, seed)
  state.write(lock.stamp, vim.fn.sha256(seed))
end

function M.start()
  if vim.fn.executable("python3") == 0 then
    return vim.notify("PluginSync needs Python 3 for its process lock", vim.log.levels.ERROR)
  end
  local fd = acquire()
  if not fd then
    return vim.notify("PluginSync could not open its process lock", vim.log.levels.ERROR)
  end
  uv.fs_close(fd)
  local launcher = [[import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_RDWR)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(75)
os.set_inheritable(fd, True)
os.execv(sys.argv[2], sys.argv[2:])
]]
  local command = [[lua local ok, err = pcall(require("editor.plugin_sync").worker);
    if not ok then io.stderr:write(tostring(err) .. "\n"); vim.cmd.cquit() end]]
  local output, errors = {}, {}
  local function progress(_, chunk)
    if chunk then
      output[#output + 1] = chunk
      if #output > 30 then table.remove(output, 1) end
      local step = chunk:match("(Checking [^\r\n]+)") or chunk:match("(Restoring plugin checkouts)")
        or chunk:match("(Running plugin builds)")
      if step then
        vim.schedule(function() vim.api.nvim_echo({ { "PluginSync: " .. step } }, false, {}) end)
      end
    end
  end
  local ok, err = pcall(vim.system, { "python3", "-c", launcher, lock.mutex,
    vim.v.progpath, "--headless", "-i", "NONE", "-c", command, "-c", "qa!" }, {
    text = true, env = { DOTFILES_PLUGIN_SYNC = "1" },
    stdout = progress,
    stderr = function(_, chunk)
      if chunk then
        errors[#errors + 1] = chunk
        if #errors > 30 then table.remove(errors, 1) end
        progress(nil, chunk)
      end
    end,
  }, vim.schedule_wrap(function(result)
    if result.code == 75 then
      vim.notify("PluginSync is already running in another Neovim", vim.log.levels.WARN)
    elseif result.code == 0 and result.signal == 0 then
      vim.notify("Plugins synced. Restart Neovim.")
    else
      local detail = vim.trim(table.concat(errors))
      if detail == "" then detail = vim.trim(table.concat(output)) end
      if detail == "" then detail = "worker exit " .. result.code end
      vim.notify("PluginSync failed: " .. detail:sub(-3000) .. "\nRun :PluginSync again after resolving it.",
        vim.log.levels.ERROR)
    end
  end))
  if not ok then
    vim.notify("PluginSync could not start: " .. tostring(err), vim.log.levels.ERROR)
  end
end

return M
