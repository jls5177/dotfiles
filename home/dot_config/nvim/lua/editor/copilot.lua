local state = require("editor.state")
local real = require("editor.paths").real
local M = {}
local file = state.dir .. "/copilot-mode"
local next_mode = { off = "manual", manual = "inline", inline = "off" }
local requested = {}

function M.mode()
  local mode = vim.trim(state.read(file) or "")
  return next_mode[mode] and mode or "manual"
end

local function secret(path)
  path = path:lower()
  local name = vim.fs.basename(path)
  return name:match("^%.env") or name:match("%.age$") or name:match("%.pem$") or name:match("%.key$")
    or name:match("^%.?credentials") or name:match("^%.?netrc") or name:find("vault", 1, true)
    or path:find("/.ssh/", 1, true) or path:match("/%.?vault[^/]*/")
    or path:match("^/run/") or path:match("^/var/run/") or path:match("^/private/var/run/")
    or path:match("^/dev/shm/")
end

function M.allowed(buf)
  local path = vim.api.nvim_buf_get_name(buf)
  return vim.bo[buf].buftype == "" and vim.bo[buf].buflisted and path ~= ""
    and not secret(path) and not secret(real(path)) and not require("editor.sg_client").is_config(path)
end

function M.should_attach(buf)
  local mode = M.mode()
  return M.allowed(buf) and (mode == "inline" or (mode == "manual" and requested[buf] == true))
end

function M.guard()
  local suggestion = require("copilot.suggestion")
  local setup = suggestion.setup
  suggestion.setup = function()
    setup()
    -- Upstream refreshes requested suggestions on cursor movement even with
    -- auto_trigger=false; gate all suggestion-producing events on inline mode.
    for _, autocmd in ipairs(vim.api.nvim_get_autocmds({
      group = "copilot.suggestion",
      event = { "InsertEnter", "BufEnter", "CursorMovedI", "TextChangedP" },
    })) do
      local callback = autocmd.callback
      if callback then
        vim.api.nvim_del_autocmd(autocmd.id)
        vim.api.nvim_create_autocmd(autocmd.event, {
          group = autocmd.group,
          desc = autocmd.desc,
          callback = function(event)
            if M.mode() == "inline" and M.allowed(event.buf) then
              callback(event)
            end
          end,
        })
      end
    end
  end
  local client = require("copilot.client")
  local attach = client.buf_attach
  client.buf_attach = function(force, buf)
    buf = vim._resolve_bufnr(buf or 0)
    if M.should_attach(buf) then
      return attach(force, buf)
    end
  end
  -- The first explicit :Copilot auth may need to wait for server setup.
  local use_client = client.use_client
  if use_client then
    client.use_client = function(callback)
      if M.mode() == "off" then
        vim.notify("Copilot is off; cycle to manual or inline first.")
        return
      end
      local deadline = vim.uv.now() + 30000
      local function ready()
        if M.mode() == "off" then
          return
        end
        local active = client.get()
        if active and active.initialized then
          use_client(callback)
        elseif not client.is_disabled() and vim.uv.now() < deadline then
          vim.defer_fn(ready, 100)
        else
          vim.notify("Copilot server is not ready; try :Copilot auth again.", vim.log.levels.WARN)
        end
      end
      ready()
    end
  end
end

function M.cycle()
  local mode = next_mode[M.mode()]
  state.write(file, mode .. "\n")
  requested = {}
  if package.loaded["copilot.client"] then
    local client = require("copilot.client")
    require("copilot.suggestion").dismiss()
    for _, buf in ipairs(vim.api.nvim_list_bufs()) do
      vim.b[buf].copilot_suggestion_auto_trigger = mode == "inline"
      if mode ~= "inline" then
        client.buf_detach_if_attached(buf)
      end
    end
    if mode == "off" then
      require("copilot.command").disable()
    elseif client.is_disabled() then
      require("copilot.command").enable()
    end
  end
  M.enter(vim.api.nvim_get_current_buf())
  vim.notify("Copilot: " .. mode)
end

function M.enter(buf)
  local mode = M.mode()
  vim.b[buf].copilot_suggestion_auto_trigger = mode == "inline"
  if mode == "inline" and M.allowed(buf) then
    require("lazy").load({ plugins = { "copilot.lua" } })
    require("copilot.client").buf_attach(false, buf)
  elseif not M.allowed(buf) and package.loaded["copilot.client"] then
    require("copilot.client").buf_detach_if_attached(buf)
  end
end

function M.suggest()
  local buf = vim.api.nvim_get_current_buf()
  if M.mode() == "off" or not M.allowed(buf) then
    return
  end
  requested[buf] = true
  require("lazy").load({ plugins = { "copilot.lua" } })
  local client = require("copilot.client")
  local deadline = vim.uv.now() + 30000
  local function suggest()
    if buf ~= vim.api.nvim_get_current_buf() or vim.fn.mode():sub(1, 1) ~= "i" or not M.should_attach(buf) then
      return
    end
    if client.setup_pending or (client.get() and not client.get().initialized) then
      if vim.uv.now() < deadline then
        vim.defer_fn(suggest, 100)
      end
      return
    end
    client.buf_attach(false, buf)
    if client.buf_is_attached(buf) then
      require("copilot.suggestion").next()
    end
  end
  vim.schedule(suggest)
end

function M.setup()
  local group = vim.api.nvim_create_augroup("DotfilesCopilot", { clear = true })
  vim.api.nvim_create_autocmd({ "BufEnter", "BufFilePost" }, {
    group = group,
    callback = function(event)
      M.enter(event.buf)
    end,
  })
  vim.api.nvim_create_autocmd({ "InsertLeave", "BufLeave", "BufWipeout" }, {
    group = group,
    callback = function(event)
      requested[event.buf] = nil
      if M.mode() ~= "inline" and package.loaded["copilot.client"] then
        require("copilot.client").buf_detach_if_attached(event.buf)
      end
    end,
  })
  vim.api.nvim_create_autocmd({ "TextChangedI", "TextChangedP" }, {
    group = group,
    callback = function(event)
      if M.mode() == "manual" and requested[event.buf] then
        requested[event.buf] = nil
        require("copilot.suggestion").dismiss()
        require("copilot.client").buf_detach_if_attached(event.buf)
      end
    end,
  })
  M.enter(vim.api.nvim_get_current_buf())
end

return M
