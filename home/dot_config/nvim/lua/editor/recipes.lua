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
  local dts = vim.bo.filetype == "dts"
  local function find(root)
    return vim.tbl_filter(function(path)
      return path:sub(-#token - 1) == "/" .. token
    end, matches(root, vim.fs.basename(token)))
  end
  local found = find(dts and info.kernel_root or paths.workspace(file, info.build))
  -- A layer's device tree includes files that only the unpacked kernel has.
  if dts and #found == 0 and not info.kernel_root then
    for _, kernel in ipairs(paths.kernels(file)) do
      vim.list_extend(found, find(kernel))
    end
  end
  pick(found, token)
end

-- The strings of the compatible property at the cursor: the one under it, or else all of them.
local function compatible_strings()
  local row, col = unpack(vim.api.nvim_win_get_cursor(0))
  local first = row
  while first > 1 and first > row - 20 and not vim.fn.getline(first):find("=", 1, true) do
    first = first - 1
    if vim.fn.getline(first):find("[;{}]") then
      return {}
    end
  end
  if not vim.fn.getline(first):match("^%s*compatible%s*=") then
    return {}
  end
  local strings = {}
  for i, line in ipairs(vim.api.nvim_buf_get_lines(0, first - 1, first + 19, false)) do
    for left, text, right in line:gmatch('()"([^"]*)"()') do
      if first + i - 1 == row and col + 1 >= left and col + 1 < right then
        return { text }
      end
      strings[#strings + 1] = text
    end
    if line:find(";", 1, true) then
      break
    end
  end
  return strings
end

-- Call done with { [string] = { { file, line }, ... } } for the drivers under dirs.
local function drivers(kernel, strings, dirs, done)
  dirs = vim.tbl_filter(function(dir) return paths.isdir(kernel .. "/" .. dir) end, dirs)
  if #dirs == 0 then
    done({})
    return
  end
  local escaped = vim.tbl_map(function(text) return (text:gsub("[^%w_,/-]", "\\%0")) end, strings)
  local argv = { "rg", "--no-messages", "--no-ignore", "--no-heading", "--with-filename", "--line-number", "--null",
    "--color=never", "--glob", "*.{c,h}", "--regexp",
    [[(\.compatible\s*=\s*|(DECLARE\w*|IRQCHIP_MATCH)\s*\(.*)"(]] .. table.concat(escaped, "|") .. ')"', "--" }
  vim.system(vim.list_extend(argv, dirs), { cwd = kernel, text = true }, vim.schedule_wrap(function(result)
    local found, seen = {}, {}
    for file, line, text in (result.stdout or ""):gmatch("([^%z\n]+)%z(%d+):([^\n]*)") do
      for _, name in ipairs(strings) do
        if not seen[name .. "\0" .. file] and text:find('"' .. name .. '"', 1, true) then
          seen[name .. "\0" .. file] = true
          found[name] = found[name] or {}
          table.insert(found[name], { file = file, line = tonumber(line) })
        end
      end
    end
    done(found)
  end))
end

local request = 0

-- Jump from a compatible string to the driver that matches it.
function M.driver()
  request = request + 1
  local current = request
  local strings = compatible_strings()
  if #strings == 0 then
    vim.cmd.normal({ args = { "gd" }, bang = true })
    return
  end
  local win, buf = vim.api.nvim_get_current_win(), vim.api.nvim_get_current_buf()
  search.kernel(vim.api.nvim_buf_get_name(0), function(kernel)
    local function open(hit)
      if hit then
        vim.cmd("normal! m'")
        vim.cmd.edit({ args = { kernel .. "/" .. hit.file }, magic = { file = false } })
        vim.api.nvim_win_set_cursor(0, { hit.line, 0 })
        vim.cmd("normal! ^zz")
      end
    end
    -- Board code for other architectures lists many generic strings, so look there last.
    local places = { { "drivers", "sound", "net" }, { "arch" } }
    local function look(place)
      if not places[place] then
        vim.notify("No driver for " .. table.concat(strings, ", ")
          .. " in this kernel. Space s X searches Sourcegraph.", vim.log.levels.WARN)
        return
      end
      drivers(kernel, strings, places[place], function(found)
        if current ~= request or vim.api.nvim_get_current_win() ~= win or vim.api.nvim_get_current_buf() ~= buf then
          return
        end
        for _, text in ipairs(strings) do
          local hits = found[text]
          if hits and #hits == 1 then
            open(hits[1])
            return
          elseif hits then
            table.sort(hits, function(a, b) return a.file < b.file end)
            vim.ui.select(hits, {
              prompt = "Drivers for " .. text,
              format_item = function(hit) return hit.file .. ":" .. hit.line end,
            }, open)
            return
          end
        end
        look(place + 1)
      end)
    end
    look(1)
  end)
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
      if event.match == "dts" then
        vim.keymap.set("n", "gd", M.driver, { buffer = event.buf, desc = "Driver for compatible string" })
      end
      if event.match == "bitbake" then
        vim.keymap.set("n", "<leader>sb", M.appends, { buffer = event.buf, desc = "Recipe appends" })
      end
    end,
  })
end

return M
