local M = { dir = vim.fn.stdpath("state") .. "/dotfiles" }

function M.read(path)
  local file = io.open(path, "rb")
  if not file then
    return nil
  end
  local data = file:read("*a")
  file:close()
  return data
end

function M.write(path, data)
  vim.fn.mkdir(vim.fs.dirname(path), "p", 448)
  local stage = path .. "." .. vim.uv.os_getpid()
  local file = assert(io.open(stage, "wb"))
  assert(file:write(data))
  assert(file:close())
  assert(vim.uv.fs_rename(stage, path))
end

return M
