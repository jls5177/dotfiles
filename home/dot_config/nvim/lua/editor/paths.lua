local M = {}

function M.real(path)
  local dir = vim.uv.fs_realpath(path)
  if dir then
    return dir
  end
  dir = vim.fs.normalize(vim.fn.fnamemodify(path, ":p"), { expand_env = false })
  local tail = {}
  while dir ~= "/" do
    local real = vim.uv.fs_realpath(dir)
    if real then
      return vim.fs.joinpath(real, unpack(tail))
    end
    table.insert(tail, 1, vim.fs.basename(dir))
    dir = vim.fs.dirname(dir)
  end
  return vim.fs.joinpath(dir, unpack(tail))
end

function M.isdir(path)
  local stat = vim.uv.fs_stat(path)
  return stat and stat.type == "directory"
end

function M.builds(root)
  local builds = {}
  local parent = root .. "/build"
  local scan = vim.uv.fs_scandir(parent)
  if scan then
    while true do
      local entry = vim.uv.fs_scandir_next(scan)
      if not entry then
        break
      end
      local path = parent .. "/" .. entry
      if M.isdir(path .. "/conf")
        and (M.isdir(path .. "/tmp") or M.isdir(path .. "/workspace/sources"))
      then
        builds[#builds + 1] = path
      end
    end
  end
  table.sort(builds)
  return builds
end

-- Kernel sources unpacked by the builds of the workspace that contains path.
function M.kernels(path)
  local root, yocto = M.workspace(path)
  local kernels = {}
  for _, build in ipairs(yocto and M.builds(root) or {}) do
    for _, pattern in ipairs({ "/tmp/work-shared/*/kernel-source", "/tmp[-_.]*/work-shared/*/kernel-source" }) do
      vim.list_extend(kernels, vim.fn.glob(vim.fn.escape(build, "\\*?[{`$") .. pattern, true, true))
    end
  end
  kernels = vim.tbl_filter(M.isdir, kernels)
  table.sort(kernels)
  return kernels, root
end

function M.workspace(path, build)
  if build then
    local parent = vim.fs.dirname(build)
    return vim.fs.basename(parent) == "build" and vim.fs.dirname(parent) or parent, true
  end
  local function find(start)
    if M.isdir(start) and #M.builds(start) > 0 then
      return start
    end
    for dir in vim.fs.parents(start) do
      if #M.builds(dir) > 0 then
        return dir
      end
    end
  end
  local cwd = vim.fn.getcwd()
  local root = path ~= "" and (find(path) or find(M.real(path)))
  local project = path ~= "" and vim.fs.root(path, ".git")
  if not root and not project then
    root = find(cwd)
  end
  if root then
    return root, true
  end
  return project or vim.fs.root(cwd, ".git") or cwd, false
end

return M
