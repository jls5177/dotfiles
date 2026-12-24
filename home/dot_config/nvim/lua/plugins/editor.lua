local copilot = require("editor.copilot")

return {
  {
    "ibhagwan/fzf-lua",
    keys = {
      { "<leader>ff", false },
      { "<leader>sw", false, mode = { "n", "x" } },
      { "<leader>sk", false },
      { "<leader>sb", false },
    },
  },
  {
    "MagicDuck/grug-far.nvim",
    keys = function(_, keys)
      for _, key in ipairs(keys) do
        if key[1] == "<leader>sr" then
          key[1] = "<leader>sJ"
        end
      end
      return keys
    end,
  },
  { "folke/snacks.nvim", keys = { { "<leader>e", false } } },
  {
    "nvim-treesitter/nvim-treesitter",
    opts = function(_, opts)
      opts.install_dir = require("editor.lock").parser_dir(vim.fn.stdpath("data") .. "/lazy", true)
    end,
  },
  { "mason-org/mason.nvim", enabled = false },
  { "mason-org/mason-lspconfig.nvim", enabled = false },
  { "iamcco/markdown-preview.nvim", enabled = false },
  { "fang2hou/blink-copilot", enabled = false },
  {
    "saghen/blink.cmp",
    opts = function(_, opts)
      opts.sources.default = vim.tbl_filter(function(source)
        return source ~= "copilot"
      end, opts.sources.default or {})
      if opts.sources.providers then
        opts.sources.providers.copilot = nil
      end
      opts.fuzzy = { implementation = "lua" }
    end,
  },
  {
    "neovim/nvim-lspconfig",
    opts = {
      servers = {
        clangd = { mason = false },
        bashls = { mason = false },
      },
      setup = { clangd = require("editor.yocto").setup },
    },
  },
  {
    "zbirenbaum/copilot.lua",
    event = false,
    build = false,
    opts = {
      should_attach = copilot.should_attach,
      workspace_folders = {},
      server_opts_overrides = {
        workspace_folders = {},
        settings = { telemetry = { telemetryLevel = "off" } },
      },
      suggestion = {
        enabled = true,
        auto_trigger = false,
        trigger_on_accept = false,
        keymap = { accept = false, next = false, prev = false },
      },
    },
    config = function(_, opts)
      copilot.guard()
      require("copilot").setup(opts)
      if copilot.mode() == "off" then
        require("copilot.command").disable()
      end
    end,
  },
  {
    "christoomey/vim-tmux-navigator",
    cmd = { "TmuxNavigateLeft", "TmuxNavigateDown", "TmuxNavigateUp", "TmuxNavigateRight" },
    init = function()
      vim.g.tmux_navigator_no_mappings = 1
      vim.g.tmux_navigator_save_on_switch = 0
    end,
  },
}
