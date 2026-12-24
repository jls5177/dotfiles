local paths = require("editor.paths")
local M = {}
M.exclude = { ".git", "tmp", "downloads", "sstate-cache", "ccache", "*-downloads", "*-sstate", "*-ccache" }

function M.spec(scope, path)
  local info = require("editor.yocto").resolve(path)
  local cwd, yocto = paths.workspace(path, info.build)
  if scope == "recipe" then
    return info.recipe_root and { cwd = info.recipe_root, yocto = true }
  elseif scope == "kernel" then
    return info.kernel_root and { cwd = info.kernel_root, yocto = true }
  end
  return { cwd = cwd, yocto = yocto, workspace = yocto }
end

function M.rg_args(spec, files, devtool)
  local args = files and { "--files" }
    or { "--column", "--line-number", "--no-heading", "--color=always", "--smart-case" }
  vim.list_extend(args, { "--hidden", "--glob", "!.git" })
  if spec.yocto then
    for _, name in ipairs(M.exclude) do
      vim.list_extend(args, { "--glob", "!" .. name })
    end
    if devtool then
      vim.list_extend(args, { "--no-ignore", "--follow" })
    elseif spec.workspace then
      vim.list_extend(args, { "--glob", "!build/*/workspace/sources" })
    end
  end
  return args
end

function M.open(scope, files)
  local spec = M.spec(scope, vim.api.nvim_buf_get_name(0))
  if not spec then
    vim.notify("No Yocto " .. scope .. " source directory for this file", vim.log.levels.WARN)
    return
  end
  local args = M.rg_args(spec, files)
  local function quote(list)
    return table.concat(vim.tbl_map(function(arg)
      return arg:match("^%-%-[%w=-]+$") and arg or vim.fn.shellescape(arg)
    end, list), " ")
  end
  local fzf = require("fzf-lua")
  local opts = { cwd = spec.cwd, prompt = scope .. "> " }
  if not spec.workspace then
    if files then
      opts.cmd = "rg " .. quote(args)
    else
      opts.rg_opts = quote(args)
    end
  else
    local devtool = {}
    for _, build in ipairs(paths.builds(spec.cwd)) do
      local source = build .. "/workspace/sources"
      if paths.isdir(source) then
        devtool[#devtool + 1] = "./" .. source:sub(#spec.cwd + 2)
      end
    end
    local normal = "rg " .. quote(args)
    if #devtool == 0 then
      opts.cmd = normal
    else
      local sources = "rg " .. quote(M.rg_args(spec, files, true))
      if files then
        opts.cmd = normal .. " .; " .. sources .. " " .. quote(devtool)
      else
        opts.cmd = "sh -c " .. vim.fn.shellescape(normal .. ' -- "$1" .; '
          .. sources .. ' -- "$1" ' .. quote(devtool)) .. " rg"
        opts.rg_glob = false
        opts.no_column_hide = true
      end
    end
  end
  if files then
    fzf.files(opts)
  else
    fzf.live_grep(opts)
  end
end

return M
