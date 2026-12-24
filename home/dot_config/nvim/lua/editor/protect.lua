local M = {}
local paths = require("editor.paths")

function M.path(path)
  if path == "" then
    return false
  end
  local canonical = paths.real(path)
  for tree in vim.fs.parents(canonical) do
    local name = vim.fs.basename(tree)
    if name == "work" or name == "work-shared" then
      local tmp, depth = false, 1
      for parent in vim.fs.parents(tree) do
        if tmp and paths.isdir(parent .. "/conf") then
          return true
        end
        local part = vim.fs.basename(parent)
        tmp = tmp or part == "tmp" or part:match("^tmp[-_.]") ~= nil
        depth = depth + 1
        if depth > 6 then
          break
        end
      end
    end
  end
  return false
end

function M.check(edit)
  local seen = {}
  local function check_uri(uri)
    if type(uri) == "string" and not seen[uri] and uri:sub(1, 5) == "file:" then
      seen[uri] = true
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
  local function guarded(edit, ...)
    local message = M.check(edit)
    if message then
      vim.notify(message, vim.log.levels.WARN)
      error(message, 0)
    end
    return apply(edit, ...)
  end
  vim.lsp.util.apply_workspace_edit = guarded
  local rename = vim.lsp.handlers["textDocument/rename"]
  vim.lsp.handlers["textDocument/rename"] = function(err, edit, ctx, ...)
    if not edit then
      return rename(err, edit, ctx, ...)
    end
    local client = vim.lsp.get_client_by_id(ctx.client_id)
    if client then
      local message = M.check(edit)
      if message then
        vim.notify(message, vim.log.levels.WARN)
        return
      end
      return apply(edit, client.offset_encoding)
    end
  end
end

return M
