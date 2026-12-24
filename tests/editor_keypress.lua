-- Run against an installed profile. Audit after all plugins have loaded, then
-- exercise mappings through the input queue (also runs inside a real tmux pane).
local function run()
  local picked, renamed, accepted, suggested
  local fzf = require("fzf-lua")
  fzf.files = function(opts) picked = opts.prompt end
  fzf.live_grep = function(opts) picked = opts.prompt end

  -- Starting Copilot would fetch its server and use credentials. Load its spec
  -- and mappings without attaching the service in the fixture.
  package.loaded["copilot"] = { setup = function() end }
  package.loaded["copilot.client"] = {
    buf_attach = function() end, buf_detach_if_attached = function() end, is_disabled = function() return false end,
  }
  package.loaded["copilot.command"] = { disable = function() end }
  package.loaded["copilot.suggestion"] = {
    accept = function() accepted = true end, setup = function() end, dismiss = function() end,
  }
  require("editor.copilot").suggest = function() suggested = true end
  if not vim.g.did_very_lazy then
    vim.api.nvim_exec_autocmds("User", { pattern = "VeryLazy" })
  end
  assert(vim.wait(10000, function() return type(Snacks) == "table" end))
  require("lazy").load({ plugins = vim.tbl_keys(require("lazy.core.config").plugins) })
  -- Outside a Yocto workspace, the search keys use LazyVim's own pickers.
  vim.fn.mkdir("build/demo/conf", "p")
  vim.fn.mkdir("build/demo/tmp", "p")
  vim.cmd.edit("meta/fixture.bb")
  assert(vim.bo.filetype == "bitbake")
  local map = function(lhs, mode)
    return vim.fn.maparg(lhs, mode, false, true)
  end
  local expected = {
    n = { ["<Space>e"] = "Workspace file tree", ["<Space>fe"] = "Workspace file tree",
      ["<Space>ff"] = "Workspace files", ["<Space><Space>"] = "Workspace files",
      ["<Space>/"] = "Search workspace", ["<Space>sg"] = "Search workspace",
      ["<Space>sw"] = "Search workspace", ["<Space>sr"] = "Search recipe",
      ["<Space>fp"] = "Patched source files (all recipes)", ["<Space>fP"] = "Patched source tree (all recipes)",
      ["<Space>sp"] = "Search patched sources (all recipes)", ["<Space>sk"] = "Search kernel", ["<Space>sb"] = "Recipe appends",
      ["<Space>sX"] = "Sourcegraph word", ["<Space>sQ"] = "Sourcegraph query",
      ["<Space>ua"] = "Cycle Copilot mode", ["<Space>sJ"] = "Search and Replace",
      gf = "Jump to include or class", ["<C-h>"] = "Navigate left split or pane",
      ["<C-j>"] = "Navigate down split or pane", ["<C-k>"] = "Navigate up split or pane",
      ["<C-l>"] = "Navigate right split or pane" },
    x = { ["<Space>sX"] = "Sourcegraph selection", ["<Space>sQ"] = "Sourcegraph query" },
    i = { ["<M-;>"] = "Request or cycle Copilot suggestion", ["<M-l>"] = "Accept Copilot suggestion" },
  }
  local dump, mismatches = {}, {}
  for mode, keys in pairs(expected) do
    for lhs, desc in pairs(keys) do
      local actual = tostring(map(lhs, mode).desc)
      dump[#dump + 1] = mode .. " " .. lhs .. " " .. actual
      if actual ~= desc then
        mismatches[#mismatches + 1] = mode .. " " .. lhs .. " expected " .. desc .. ", got " .. actual
      end
    end
  end
  local function press(keys)
    vim.api.nvim_feedkeys(vim.keycode(keys), "mx", false)
  end
  local source = vim.api.nvim_get_current_buf()
  table.sort(dump)
  vim.fn.writefile(dump, "mapping-audit.txt")
  local yocto = require("editor.yocto")
  yocto.resolve = function()
    return { state = "none", recipe_root = vim.fn.getcwd() .. "/meta", kernel_root = vim.fn.getcwd() .. "/kernel" }
  end
  if #mismatches > 0 then
    error(table.concat(mismatches, "\n"))
  end
  vim.api.nvim_set_current_buf(source)
  vim.api.nvim_win_set_cursor(0, { 1, 0 })
  for keys, prompt in pairs({ [" "] = "workspace> ", ["/"] = "workspace> ", ff = "workspace> ", sw = "workspace> ", sr = "recipe> ", sk = "kernel> " }) do
    picked = nil
    press(" " .. keys)
    if picked ~= prompt then
      mismatches[#mismatches + 1] = keys .. " did not invoke " .. prompt
    end
  end
  press("gf")
  assert(vim.api.nvim_buf_get_name(0):match("/fixture%.inc$"))
  vim.api.nvim_set_current_buf(source)
  press(" sb")
  assert(vim.api.nvim_buf_get_name(0):match("/fixture%.bbappend$"))
  vim.api.nvim_set_current_buf(source)
  local explorer, explored = Snacks.explorer
  Snacks.explorer = function(opts) explored = opts.cwd end
  press(" e")
  Snacks.explorer = explorer
  assert(explored == vim.fn.getcwd(), "Space e did not open the workspace tree")
  local sourcegraph = require("editor.sourcegraph")
  local search = sourcegraph.search
  local sent
  sourcegraph.search = function(word, typed) sent = { word, typed } end
  vim.api.nvim_win_set_cursor(0, { 1, 0 })
  press(" sX")
  assert(sent and sent[1] == "require" and not sent[2], "Space sX did not search the current word")
  press(" sQ")
  assert(sent and sent[1] == "require" and sent[2], "Space sQ did not open the typed search")
  sourcegraph.search = search
  local copilot = require("editor.copilot")
  local state = require("editor.state")
  state.write(state.dir .. "/copilot-mode", "manual\n")
  press("i<M-;><M-l><Esc>")
  assert(suggested and accepted, "Copilot insert mappings did not invoke their actions")
  local before = copilot.mode()
  press(" ua")
  assert(copilot.mode() ~= before, "Space ua did not cycle Copilot")
  vim.opt.splitright = false
  vim.cmd.vsplit()
  local left = vim.api.nvim_get_current_win()
  press("<C-l>")
  assert(vim.api.nvim_get_current_win() ~= left, "Ctrl-l did not navigate the split")
  press("<C-h>")
  assert(vim.api.nvim_get_current_win() == left, "Ctrl-h did not navigate the split")
  vim.cmd.only()
  vim.opt.splitbelow = false
  vim.cmd.split()
  local top = vim.api.nvim_get_current_win()
  press("<C-j>")
  assert(vim.api.nvim_get_current_win() ~= top, "Ctrl-j did not navigate the split")
  press("<C-k>")
  assert(vim.api.nvim_get_current_win() == top, "Ctrl-k did not navigate the split")
  vim.cmd.only()
  -- The default LazyVim LSP rename is intentionally kept, not reimplemented.
  local rpc = function(dispatch)
    return {
      request = function(method, _, callback)
        if method == "initialize" then
          vim.schedule(function() callback(nil, { capabilities = { renameProvider = true } }) end)
        elseif method == "textDocument/rename" then
          renamed = true
        end
        return true, 1
      end,
      notify = function() return true end,
      is_closing = function() return false end,
      terminate = function() dispatch.on_exit(0, 0) end,
    }
  end
  vim.lsp.start({ name = "fixture", cmd = rpc, root_dir = vim.fn.getcwd() })
  assert(vim.wait(3000, function() return map("<Space>cr", "n").desc == "Rename" end))
  dump[#dump + 1] = "n <Space>cr " .. tostring(map("<Space>cr", "n").desc)
  vim.ui.input = function(_, callback) callback("renamed") end
  press(" cr")
  assert(renamed, "rename did not call the LSP mapping")
  press(" sJ")
  assert(vim.bo.filetype == "grug-far", "Space sJ did not open search and replace")
  table.sort(dump)
  vim.fn.writefile(dump, "mapping-audit.txt")
  assert(#mismatches == 0, table.concat(mismatches, "\n"))
end

vim.schedule(function()
  local ok, err = xpcall(run, debug.traceback)
  vim.fn.writefile({ ok and "pass" or tostring(err) }, "keypress-result.txt")
  if not ok then
    io.stderr:write(tostring(err) .. "\n")
  end
  vim.cmd(ok and "qa!" or "cquit!")
end)
