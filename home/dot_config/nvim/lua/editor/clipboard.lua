local M = {}

function M.setup()
  if not (vim.env.SSH_CONNECTION or vim.env.SSH_TTY or vim.env.TMUX) then
    return
  end
  local osc52 = require("vim.ui.clipboard.osc52")
  local function local_register()
    return { vim.fn.getreg('"', 1, true), vim.fn.getregtype('"') }
  end
  vim.opt.clipboard = ""
  vim.g.clipboard = {
    name = "OSC 52 (write only)",
    copy = { ["+"] = osc52.copy("+"), ["*"] = osc52.copy("*") },
    paste = { ["+"] = local_register, ["*"] = local_register },
    cache_enabled = 0,
  }
  vim.api.nvim_create_autocmd("TextYankPost", {
    group = vim.api.nvim_create_augroup("DotfilesClipboard", { clear = true }),
    callback = function()
      local event = vim.v.event
      if event.operator == "y" and event.regname ~= "+" and event.regname ~= "*" then
        osc52.copy("+")(event.regcontents)
      end
    end,
  })
end

return M
