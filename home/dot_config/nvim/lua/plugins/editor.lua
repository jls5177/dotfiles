local copilot = require("editor.copilot")

return {
  {
    "ibhagwan/fzf-lua",
    keys = {
      { "<leader><space>", false },
      { "<leader>/", false },
      { "<leader>sg", false },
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
  { "folke/snacks.nvim", keys = { { "<leader>e", false }, { "<leader>fe", false } } },
  {
    "nvim-treesitter/nvim-treesitter",
    build = function()
      local root = vim.fn.stdpath("data") .. "/lazy"
      if vim.env.DOTFILES_PARSER_REBUILD == "1" then
        require("editor.lock").rebuild_parsers(root)
        return
      end
      if vim.env.DOTFILES_NVIM_CHECK == "1" then
        return
      end
      local treesitter = require("nvim-treesitter")
      treesitter.setup({ install_dir = require("editor.lock").parser_dir(root) })
      if #treesitter.get_installed("parsers") == 0 then
        return
      end
      local task = treesitter.update(nil, { summary = true })
      local finished, installed = task:pwait(240000)
      if not finished or installed ~= true then
        task:close()
        error("Tree-sitter update did not finish")
      end
    end,
    opts = function(_, opts)
      opts.install_dir = require("editor.lock").parser_dir(vim.fn.stdpath("data") .. "/lazy")
      if vim.env.DOTFILES_NVIM_CHECK == "1" or vim.env.DOTFILES_PLUGIN_SYNC == "1" then
        opts.ensure_installed = {}
      else
        opts.ensure_installed = opts.ensure_installed or {}
        vim.list_extend(opts.ensure_installed, require("editor.lock").parsers)
      end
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
