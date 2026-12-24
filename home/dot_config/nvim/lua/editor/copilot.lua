local state = require("editor.state")
local paths = require("editor.paths")
local M = {}
local file = state.dir .. "/copilot-mode"
local next_mode = { off = "manual", manual = "inline", inline = "off" }
local requested = {}
local private_dirs = { ".ssh", ".gnupg", ".kube", ".aws", ".azure", ".vault" }
local private_names = {
  ".git-credentials", ".npmrc", ".pypirc", ".pgpass", ".my.cnf", "rclone.conf", "shadow", "shadow-",
  "gshadow", "gshadow-", "master.passwd", "master.passwd-", "fish_history", ".bash_history", ".zsh_history",
  ".sh_history", ".history", ".python_history", ".psql_history", ".lesshst", ".node_repl_history",
  "application_default_credentials.json", ".htpasswd", "wpa_supplicant.conf",
}
local private_ext = { age = true, pem = true, key = true, p12 = true, pfx = true, jks = true, kdbx = true,
  gpg = true, asc = true, tfvars = true, tfstate = true, keystore = true, kubeconfig = true }
local source_ext = { c = true, cc = true, cpp = true, cxx = true, h = true, hh = true, hpp = true, hxx = true,
  go = true, rs = true, py = true, lua = true, js = true, ts = true, java = true, swift = true, rb = true }

function M.mode()
  local mode = vim.trim(state.read(file) or "")
  return next_mode[mode] and mode or "manual"
end

local function secret(path)
  path = path:lower()
  local name = vim.fs.basename(path)
  local ext = name:match("%.([^.]+)$")
  local source = source_ext[ext]
  local stem = name:gsub("%.[^.]*$", "")
  -- Source files that exist to hold secrets, unlike code about them such as secret_store.cpp.
  if stem:match("%f[%w]secrets?$") or stem:match("%f[%w]passwords?$") or stem:match("%f[%w]vault_pass$") then
    return true
  end
  if vim.tbl_contains(private_names, name) or private_ext[ext]
    or not source and name:match("^id_") and not name:match("%.pub$")
    or name:match("^%.authinfo")
    or name:match("^%.env") or name:match("%.env$") or name:find(".env.", 1, true)
    or name:match("%.tfstate%.") or name:match("%.tfvars%.")
    or name:match("^%.?credentials") or name:match("^%.?netrc")
    or not source and (name:match("^%.?vault") or name:match("%f[%w]secrets?%f[%W]")
      or name:match("%f[%w]passw[do][^._-]*%f[%W]"))
    or name:match("^%.?age[-_.]identity") or name:match("^%.?[^/]*_history$")
    or path:match("/%.docker/config%.json$") or path:match("/gh/hosts%.yml$")
    or path:match("/age/keys%.txt$") or path:match("/sourcegraph/editor%.json$") or path:match("/containers/auth%.json$")
    or path:match("^/run/") or path:match("^/var/run/") or path:match("^/private/var/run/") or path:match("^/dev/shm/")
  then
    return true
  end
  for _, dir in ipairs(private_dirs) do
    if path:find("/" .. dir .. "/", 1, true) then
      return true
    end
  end
  for dir in vim.fs.dirname(path):gmatch("[^/]+") do
    if not source and (dir == "vault" or dir == "chezmoi" or dir:match("^%.?vault[-_.]")
      or dir:match("%f[%w]secrets?%f[%W]"))
    then
      return true
    end
  end
  return false
end

local function project(buf)
  local path = paths.real(vim.api.nvim_buf_get_name(buf))
  if vim.fs.root(path, ".git") then
    return true
  end
  for dir in vim.fs.parents(path) do
    if #paths.builds(dir) > 0 or (paths.isdir(dir .. "/conf")
      and (paths.isdir(dir .. "/tmp") or paths.isdir(dir .. "/workspace")))
    then
      return true
    end
  end
  return false
end

function M.allowed(buf)
  local path = vim.api.nvim_buf_get_name(buf)
  return vim.bo[buf].buftype == "" and vim.bo[buf].buflisted and path ~= ""
    and not secret(path) and not secret(paths.real(path)) and not require("editor.sg_client").is_config(path)
end

function M.should_attach(buf)
  local mode = M.mode()
  return M.allowed(buf) and ((mode == "inline" and project(buf)) or (mode == "manual" and requested[buf] == true))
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
            if M.mode() == "inline" and M.should_attach(event.buf) then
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
  if mode == "inline" and M.should_attach(buf) then
    require("lazy").load({ plugins = { "copilot.lua" } })
    require("copilot.client").buf_attach(false, buf)
  elseif not M.allowed(buf) and package.loaded["copilot.client"] then
    require("copilot.client").buf_detach_if_attached(buf)
  end
end

function M.suggest()
  local buf = vim.api.nvim_get_current_buf()
  if not M.allowed(buf) then
    return vim.notify("Copilot: unavailable for a credential or non-file buffer")
  elseif not project(buf) then
    return vim.notify("Copilot: open a file in a Git or Yocto project")
  elseif M.mode() == "off" then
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
