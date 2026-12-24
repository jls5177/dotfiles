vim.g.mapleader = " "
vim.g.maplocalleader = "\\"
vim.g.lazyvim_picker = "fzf"
vim.g.ai_cmp = false
vim.g.lazyvim_json = require("editor.state").dir .. "/lazyvim.json"

local root = vim.fn.stdpath("data") .. "/lazy"
local editor_lock = require("editor.lock")
local path, lockfile, verify = editor_lock.prepare(vim.fn.stdpath("config"), root)
vim.opt.rtp:prepend(path)

require("lazy").setup({
  spec = {
    { "LazyVim/LazyVim", tag = "v16.1.0", pin = true, import = "lazyvim.plugins" },
    { import = "lazyvim.plugins.extras.editor.fzf" },
    { import = "lazyvim.plugins.extras.lang.clangd" },
    { import = "lazyvim.plugins.extras.lang.python" },
    { import = "lazyvim.plugins.extras.lang.rust" },
    { import = "lazyvim.plugins.extras.lang.go" },
    { import = "lazyvim.plugins.extras.lang.yaml" },
    { import = "lazyvim.plugins.extras.lang.json" },
    { import = "lazyvim.plugins.extras.lang.markdown" },
    { import = "lazyvim.plugins.extras.ai.copilot" },
    { import = "plugins" },
    { "folke/lazy.nvim", pin = true },
  },
  root = root,
  lockfile = lockfile,
  install = { missing = vim.env.DOTFILES_PLUGIN_SYNC ~= "1" },
  checker = { enabled = false },
  change_detection = { enabled = false },
  local_spec = false,
  rocks = { enabled = false },
})
verify()
editor_lock.command()
