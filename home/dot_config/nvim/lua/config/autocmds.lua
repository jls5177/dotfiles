local group = vim.api.nvim_create_augroup("DotfilesEditor", { clear = true })

local function numbers(relative)
  return function()
    if vim.wo.number then
      vim.wo.relativenumber = relative and vim.fn.mode():sub(1, 1) ~= "i"
    end
  end
end

vim.api.nvim_create_autocmd({ "BufEnter", "WinEnter", "FocusGained", "InsertLeave" }, {
  group = group,
  callback = numbers(true),
})
vim.api.nvim_create_autocmd({ "BufLeave", "WinLeave", "FocusLost", "InsertEnter" }, {
  group = group,
  callback = numbers(false),
})

require("editor.protect").setup()
require("editor.recipes").setup()
require("editor.sources").setup()
require("editor.yocto").command()
require("editor.sourcegraph").setup()
