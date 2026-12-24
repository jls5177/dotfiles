local map = vim.keymap.set
local search = require("editor.search")
local copilot = require("editor.copilot")
local sourcegraph = require("editor.sourcegraph")

map("n", "<leader>e", function()
  local tree = Snacks.picker.get({ source = "explorer" })[1]
  if tree then
    tree:close()
  else
    Snacks.explorer({ cwd = search.spec("workspace", vim.api.nvim_buf_get_name(0)).cwd })
  end
end, { desc = "Workspace file tree" })
map("n", "<leader>ff", function() search.open("workspace", true) end, { desc = "Workspace files" })
map("n", "<leader>sw", function() search.open("workspace") end, { desc = "Search workspace" })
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
