local state = require("editor.state")
local M = {}

local function git(dir, ...)
  return vim.system({ "git", "-C", dir, ... }, { text = true }):wait()
end

local function checked(result)
  assert(result.code == 0, vim.trim(result.stderr or "git failed"))
end

local function bootstrap(root, name, repo, commit, branch)
  local dir = root .. "/" .. name
  if not vim.uv.fs_stat(dir) then
    vim.fn.mkdir(root, "p")
    local stage = dir .. "." .. vim.uv.os_getpid()
    local ok, err = pcall(function()
      vim.fn.mkdir(stage, "p")
      checked(git(stage, "init", "-q"))
      checked(git(stage, "remote", "add", "origin", "https://github.com/" .. repo .. ".git"))
      checked(git(stage, "fetch", "--filter=blob:none", "origin",
        "+refs/heads/" .. branch .. ":refs/remotes/origin/" .. branch, commit))
      checked(git(stage, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/" .. branch))
      checked(git(stage, "checkout", "--detach", commit))
      local moved, move_error = vim.uv.fs_rename(stage, dir)
      assert(moved or git(dir, "rev-parse", "HEAD").stdout == commit .. "\n", move_error)
    end)
    vim.fn.delete(stage, "rf")
    assert(ok, err)
  end
  return dir
end

local function checkout(dir, commit)
  if git(dir, "rev-parse", "HEAD").stdout == commit .. "\n" then
    return
  end
  if git(dir, "cat-file", "-e", commit .. "^{commit}").code ~= 0 then
    checked(git(dir, "fetch", "origin", commit))
  end
  checked(git(dir, "checkout", "--detach", "--recurse-submodules", commit))
end

function M.prepare(config, root)
  local seed = assert(state.read(config .. "/lazy-lock.json"), "Missing Neovim seed lock")
  local pins = vim.json.decode(seed)
  local runtime = state.dir .. "/lazy-lock.json"
  local stamp = state.dir .. "/lazy-seed.sha256"
  local hash = vim.fn.sha256(seed)
  local changed = state.read(stamp) ~= hash or not state.read(runtime)
  if changed then
    state.write(runtime, seed)
  end

  local path
  for name, repo in pairs({ ["lazy.nvim"] = "folke/lazy.nvim", LazyVim = "LazyVim/LazyVim" }) do
    local pin = assert(pins[name], "Missing seed pin for " .. name)
    local dir = bootstrap(root, name, repo, pin.commit, pin.branch)
    checkout(dir, pin.commit)
    if name == "lazy.nvim" then
      path = dir
    end
  end

  if changed then
    for name, pin in pairs(pins) do
      local dir = root .. "/" .. name
      if vim.uv.fs_stat(dir) and name ~= "LazyVim" and name ~= "lazy.nvim" then
        checkout(dir, pin.commit)
      end
    end
  end
  return path, runtime, function()
    if changed then
      for name, plugin in pairs(require("lazy.core.config").plugins) do
        local pin = pins[name]
        if plugin.url and (not pin or git(plugin.dir, "rev-parse", "HEAD").stdout ~= pin.commit .. "\n") then
          error("Plugin " .. name .. " does not match the seed lock")
        end
      end
      state.write(stamp, hash)
    end
  end
end

return M
