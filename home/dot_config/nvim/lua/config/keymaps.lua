local map = vim.keymap.set
local search = require("editor.search")
local copilot = require("editor.copilot")
local sourcegraph = require("editor.sourcegraph")

local function tree()
  local open = Snacks.picker.get({ source = "explorer" })[1]
  if open then
    open:close()
  else
    local spec = search.spec("workspace", vim.api.nvim_buf_get_name(0))
    Snacks.explorer({ cwd = spec.yocto and spec.cwd or LazyVim.root() })
  end
end
for _, key in ipairs({ "<leader>e", "<leader>fe" }) do
  map("n", key, tree, { desc = "Workspace file tree" })
end
for _, key in ipairs({ "<leader><space>", "<leader>ff" }) do
  map("n", key, function() search.open("workspace", true) end, { desc = "Workspace files" })
end
for _, key in ipairs({ "<leader>/", "<leader>sg", "<leader>sw" }) do
  map("n", key, function() search.open("workspace") end, { desc = "Search workspace" })
end
map("n", "<leader>fp", function() require("editor.sources").files() end, { desc = "Patched source files (all recipes)" })
map("n", "<leader>sp", function() require("editor.sources").grep() end, { desc = "Search patched sources (all recipes)" })
map("n", "<leader>fP", function() require("editor.sources").tree() end, { desc = "Patched source tree (all recipes)" })
map("n", "<leader>sr", function() search.open("recipe") end, { desc = "Search recipe" })
map("n", "<leader>sk", function() search.open("kernel") end, { desc = "Search kernel" })
map("n", "<leader>sX", function() sourcegraph.search(vim.fn.expand("<cword>")) end, { desc = "Sourcegraph word" })
map("x", "<leader>sX", function() sourcegraph.search(sourcegraph.selection()) end, { desc = "Sourcegraph selection" })
map("n", "<leader>sQ", function() sourcegraph.search(vim.fn.expand("<cword>"), true) end, { desc = "Sourcegraph query" })
map("x", "<leader>sQ", function() sourcegraph.search(sourcegraph.selection(), true) end, { desc = "Sourcegraph query" })
map("n", "<leader>ua", copilot.cycle, { desc = "Cycle Copilot mode" })
map("i", "<M-;>", copilot.suggest, { desc = "Request or cycle Copilot suggestion" })
map("i", "<M-l>", function()
  if copilot.allowed(0) and copilot.mode() ~= "off" and package.loaded["copilot.suggestion"] then
    require("copilot.suggestion").accept()
  end
end, { desc = "Accept Copilot suggestion" })
for key, direction in pairs({ h = "Left", j = "Down", k = "Up", l = "Right" }) do
  map("n", "<C-" .. key .. ">", "<cmd>TmuxNavigate" .. direction .. "<cr>", {
    desc = "Navigate " .. direction:lower() .. " split or pane",
  })
end
copilot.setup()
