local paths = require("editor.paths")
local M = {}
M.exclude = { ".git", "tmp", "downloads", "sstate-cache", "ccache", "*-downloads", "*-sstate", "*-ccache" }

function M.spec(scope, path)
  local info = require("editor.yocto").resolve(path)
  -- A kernel checkout may borrow the settings of a build in another workspace; search around the file.
  local cwd, yocto = paths.workspace(path, not info.source and info.build or nil)
  if scope == "recipe" then
    return info.recipe_root and { cwd = info.recipe_root, yocto = true }
  end
  return { cwd = cwd, yocto = yocto, workspace = yocto }
end

function M.rg_args(spec, files, devtool)
  local args = files and { "--files" }
    or { "--no-messages", "--column", "--line-number", "--no-heading", "--color=always", "--smart-case" }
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

-- Call done(root) with the kernel source for file: its own, or one unpacked by the workspace's builds.
function M.kernel(file, done)
  local own = require("editor.yocto").resolve(file).kernel_root
  local checkout = vim.fs.root(file, function(name, dir)
    return name == "Kbuild" and paths.isdir(dir .. "/drivers")
  end)
  if own or checkout then
    done(own or checkout)
    return
  end
  local kernels, root = paths.kernels(file)
  if #kernels > 1 then
    vim.ui.select(kernels, {
      prompt = "Kernel source",
      format_item = function(path) return path:sub(#root + 2) end,
    }, function(path)
      if path then
        done(path)
      end
    end)
  elseif kernels[1] then
    done(kernels[1])
  else
    vim.notify("No unpacked kernel source found; build the kernel recipe first", vim.log.levels.WARN)
  end
end

function M.open(scope, files)
  local file = vim.api.nvim_buf_get_name(0)
  if scope == "kernel" then
    M.kernel(file, function(root) M.run(scope, { cwd = root, yocto = true }, files) end)
    return
  end
  local spec = M.spec(scope, file)
  if not spec then
    vim.notify("No Yocto " .. scope .. " source directory for this file", vim.log.levels.WARN)
    return
  end
  if not spec.yocto then
    LazyVim.pick(files and "files" or "live_grep")()
    return
  end
  M.run(scope, spec, files)
end

function M.run(scope, spec, files)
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
      opts.rg_opts = quote(args) .. " -e"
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
      opts.cmd = files and normal or normal .. " -e"
    else
      local sources = "rg " .. quote(M.rg_args(spec, files, true))
      if files then
        opts.cmd = normal .. " .; " .. sources .. " " .. quote(devtool)
      else
        opts.cmd = "sh -c " .. vim.fn.shellescape(normal .. ' -- "$1" .; '
          .. sources .. ' -- "$1" ' .. quote(devtool)) .. " rg"
        opts.rg_glob = false
        opts.no_column_hide = true
        -- fzf-lua would add the flags these toggle to sh, not rg.
        opts.actions = { ["alt-i"] = false, ["alt-h"] = false, ["alt-f"] = false }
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
