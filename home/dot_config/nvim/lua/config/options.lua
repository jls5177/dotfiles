vim.g.autoformat = false
vim.g.ai_cmp = false
-- An indexed recipe's clangd root is its whole build directory, so do not use LSP roots in Yocto workspaces.
vim.g.root_spec = {
  function(buf)
    local paths = require("editor.paths")
    local name = vim.api.nvim_buf_get_name(buf)
    local workspace, yocto = paths.workspace(name)
    if yocto then
      return vim.fs.root(name, ".git") or workspace
    end
    return LazyVim.root.detectors.lsp(buf)
  end,
  { ".git", "lua" },
  "cwd",
}
vim.opt.autowrite = false
vim.opt.autowriteall = false
vim.opt.number = true
vim.opt.relativenumber = true

require("editor.clipboard").setup()
