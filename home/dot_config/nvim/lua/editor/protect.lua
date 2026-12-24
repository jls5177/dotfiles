local M = {}
local paths = require("editor.paths")

function M.path(path)
  if path == "" then
    return false
  end
  local info = require("editor.yocto").resolve(path)
  if info.build and type(info.protected) == "boolean" then
    return info.protected
  end
  local canonical = paths.real(path)
  for build in vim.fs.parents(canonical) do
    if paths.isdir(build .. "/conf") then
      local parts = vim.split(canonical:sub(#build + 2), "/", { plain = true })
      local tmp
      for i = 1, math.min(#parts, 6) do
        local part = parts[i]
        if tmp and (part == "work" or part == "work-shared") then
          return true
        end
        tmp = tmp or part == "tmp" or part:match("^tmp[-_.]")
      end
    end
  end
  return false
end

function M.check(edit)
  local function check_uri(uri)
    if type(uri) == "string" and uri:sub(1, 5) == "file:" then
      local path = vim.uri_to_fname(uri)
      if M.path(path) then
        return "Refusing workspace edit in disposable Yocto output: " .. path
      end
    end
  end
  for uri in pairs(edit.changes or {}) do
    local message = check_uri(uri)
    if message then
      return message
    end
  end
  for _, change in ipairs(edit.documentChanges or {}) do
    local message = check_uri(change.uri) or check_uri(change.oldUri) or check_uri(change.newUri)
      or check_uri(change.textDocument and change.textDocument.uri)
    if message then
      return message
    end
  end
end

function M.setup()
  vim.api.nvim_create_autocmd({ "BufReadPost", "BufNewFile", "BufFilePost" }, {
    group = vim.api.nvim_create_augroup("DotfilesDisposable", { clear = true }),
    callback = function(event)
      local buf = event.buf
      local previous = vim.b[buf].dotfiles_disposable
      if M.path(vim.api.nvim_buf_get_name(buf)) then
        if not previous then
          vim.b[buf].dotfiles_disposable = { modifiable = vim.bo[buf].modifiable, readonly = vim.bo[buf].readonly }
          vim.notify("Read-only Yocto output; use a devtool checkout to edit.")
        end
        vim.bo[buf].modifiable = false
        vim.bo[buf].readonly = true
      elseif previous then
        vim.bo[buf].modifiable = previous.modifiable
        vim.bo[buf].readonly = previous.readonly
        vim.b[buf].dotfiles_disposable = nil
      end
    end,
  })
  local apply = vim.lsp.util.apply_workspace_edit
  vim.lsp.util.apply_workspace_edit = function(edit, ...)
    local message = M.check(edit)
    if message then
      vim.notify(message, vim.log.levels.WARN)
      error(message, 0)
    end
    return apply(edit, ...)
  end
  local rename = vim.lsp.handlers["textDocument/rename"]
  vim.lsp.handlers["textDocument/rename"] = function(err, edit, ctx, ...)
    local message = edit and M.check(edit)
    if message then
      vim.notify(message, vim.log.levels.WARN)
      return
    end
    return rename(err, edit, ctx, ...)
  end
end

return M
