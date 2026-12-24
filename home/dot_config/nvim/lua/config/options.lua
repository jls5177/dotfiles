vim.g.autoformat = false
vim.g.ai_cmp = false
-- Without "lsp": an indexed recipe's clangd root is its whole build directory.
vim.g.root_spec = { { ".git", "lua" }, "cwd" }
vim.opt.autowrite = false
vim.opt.autowriteall = false
vim.opt.number = true
vim.opt.relativenumber = true

require("editor.clipboard").setup()
