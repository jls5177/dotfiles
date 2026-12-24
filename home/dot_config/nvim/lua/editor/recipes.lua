local paths = require("editor.paths")
local search = require("editor.search")
local M = {}

local function matches(root, glob)
  local argv = { "rg", "--files", "--hidden", "--no-ignore" }
  for _, excluded in ipairs(search.exclude) do
    vim.list_extend(argv, { "--glob", "!" .. excluded })
  end
  vim.list_extend(argv, { "--glob", "!build/*", "--glob", glob })
  -- ripgrep's positive glob overrides other globs for matching files, but not
  -- excluded parent directories.
  local result = vim.system(argv, { cwd = root, text = true }):wait()
  local hits = {}
  if result.code == 0 then
    for _, name in ipairs(vim.split(result.stdout, "\n", { trimempty = true })) do
      hits[#hits + 1] = vim.fs.joinpath(root, name)
    end
  end
  table.sort(hits)
  return hits
end

local function pick(hits, label)
  local function open(path)
    if path then
      vim.cmd.edit({ args = { path }, magic = { file = false } })
    end
  end
  if #hits == 0 then
    vim.notify("No " .. label .. " found", vim.log.levels.WARN)
  elseif #hits == 1 then
    open(hits[1])
  else
    vim.ui.select(hits, { prompt = label }, open)
  end
end

function M.jump()
  local file = vim.api.nvim_buf_get_name(0)
  local line = vim.api.nvim_get_current_line()
  local action, targets = line:match("^%s*([%w_]+)%s+([^#]+)")
  if vim.bo.filetype == "dts" then
    targets = line:match('^%s*#%s*include%s+[<"]([^>"]+)') or line:match('^%s*/include/%s*"([^"]+)')
    action = targets and "include"
  end
  if not (action == "include" or action == "require" or action == "inherit" or action == "inherit_defer") then
    vim.cmd.normal({ args = { "gf" }, bang = true })
    return
  end
  local token = targets and targets:match("[^%s]+")
  if action:match("^inherit") then
    local col = vim.api.nvim_win_get_cursor(0)[2] + 1
    local start = assert(line:find(targets, 1, true))
    for left, word, right in targets:gmatch("()(%S+)()") do
      if col >= start + left - 1 and col < start + right - 1 then
        token = word
        break
      end
    end
    token = token and token .. ".bbclass"
  end
  if not token or not token:match("^[%w_./+-]+$") then
    vim.notify("Only literal include/class paths are supported", vim.log.levels.WARN)
    return
  end
  for dir in vim.fs.parents(file) do
    local local_path = vim.fs.joinpath(dir, token)
    if vim.uv.fs_stat(local_path) then
      pick({ local_path }, token)
      return
    end
  end
  local info = require("editor.yocto").resolve(file)
  local root = vim.bo.filetype == "dts" and info.kernel_root or paths.workspace(file, info.build)
  local found = matches(root, vim.fs.basename(token))
  if token:find("/", 1, true) then
    found = vim.tbl_filter(function(path)
      return path:sub(-#token - 1) == "/" .. token
    end, found)
  end
  pick(found, token)
end

function M.appends()
  local file = vim.api.nvim_buf_get_name(0)
  local stem = vim.fs.basename(file):match("^(.*)%.bb$")
  if not stem then
    vim.notify("Open a .bb recipe to find its appends", vim.log.levels.WARN)
    return
  end
  local name = stem:match("^(.*)_[^_]+$") or stem
  local root = paths.workspace(file)
  local found = vim.tbl_filter(function(path)
    local append = vim.fs.basename(path):sub(1, -10)
    local wildcard = append:find("%", 1, true)
    return append == stem or (wildcard and wildcard == #append
      and append:sub(1, wildcard - 1) == stem:sub(1, wildcard - 1))
  end, matches(root, name .. "*.bbappend"))
  pick(found, "Recipe appends")
end

function M.setup()
  vim.filetype.add({
    extension = { bb = "bitbake", bbappend = "bitbake", bbclass = "bitbake", dts = "dts", dtsi = "dts", dtso = "dts" },
  })
  vim.api.nvim_create_autocmd("FileType", {
    group = vim.api.nvim_create_augroup("DotfilesRecipe", { clear = true }),
    pattern = { "bitbake", "dts" },
    callback = function(event)
      vim.keymap.set("n", "gf", M.jump, { buffer = event.buf, desc = "Jump to include or class" })
      if event.match == "bitbake" then
        vim.keymap.set("n", "<leader>sb", M.appends, { buffer = event.buf, desc = "Recipe appends" })
      end
    end,
  })
end

return M
