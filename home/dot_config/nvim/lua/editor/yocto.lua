local M = {}
local notified, indexing = {}, {}
local leases, restarts = {}, {}
local leaving = false
local clangd

local function executable()
  local name = vim.g.yocto_clangd_executable or (clangd and clangd.cmd[1]) or "clangd"
  if vim.fn.executable(name) == 0 then
    return nil
  end
  -- macOS may expose an xcrun shim even without the Command Line Tools.
  if name == "clangd" and vim.fn.exepath(name) == "/usr/bin/clangd" and vim.uv.os_uname().sysname == "Darwin" then
    local found = vim.system({ "xcrun", "--find", "clangd" }, { text = true }):wait()
    if found.code ~= 0 then
      return nil
    end
    return vim.trim(found.stdout)
  end
  return name
end

local function helper()
  local cmd = vim.g.yocto_clangd_cmd or "yocto-clangd"
  if vim.fn.executable(cmd) == 1 then
    return cmd
  end
  if not vim.g.yocto_clangd_cmd then
    cmd = vim.fn.expand("~/scripts/yocto-clangd")
    if vim.fn.executable(cmd) == 1 then
      return cmd
    end
  end
end
M.helper = helper

-- What an index belongs to: a build, or a kernel checkout that borrows a build's settings.
local function owner(info)
  return info.source or info.build
end

function M.resolve(path, choose)
  local cmd = helper()
  if cmd and path ~= "" then
    local argv = { cmd, "resolve", "--json", path }
    if choose then
      table.insert(argv, 3, "--choices")
    end
    local result = vim.system(argv, { text = true, timeout = 1000 }):wait()
    local ok, info = pcall(vim.json.decode, result.stdout or "", { luanil = { object = true } })
    if result.code == 0 and ok and type(info) == "table" and info.version == 1 and type(info.state) == "string" then
      return info
    end
    return { state = "error", reason = "the resolver did not return a valid result" }
  end
  return { state = "none" }
end

local function display_command(argv)
  return table.concat(vim.tbl_map(function(arg)
    return arg:match("^[%w_./-]+$") and arg or vim.fn.shellescape(arg)
  end, argv or {}), " ")
end

local visible = {}

local function message_id(info)
  -- A kernel has one index for each owner, whichever recipe built it.
  local recipe = info.scope ~= "kernel" and info.recipe or ""
  return table.concat({ "yocto-clangd", owner(info) or "", info.scope or "", recipe }, ":")
end

-- Show one message per recipe or kernel, which stays until it is dismissed, replaced or resolved.
local function tell(info, message, level, brief)
  visible[message_id(info)] = not brief or nil
  vim.notify(message, level or vim.log.levels.INFO, {
    id = message_id(info),
    title = "Yocto clangd",
    timeout = brief and 3000 or false,
  })
end

local function resolved_message(info)
  local id = message_id(info)
  if visible[id] then
    visible[id] = nil
    if Snacks then
      Snacks.notifier.hide(id)
    end
  end
end

local function notice(info)
  local command = display_command(info.index_command)
  local subject = info.state == "stale" and info.database_dir or command
  local key = table.concat({ owner(info) or "", info.scope or "", info.state, subject or "" }, "\n")
  if notified[key] then
    return
  end
  notified[key] = true
  local titles = { missing = "No index yet", unindexed = "Not in the index", stale = "Index is out of date" }
  local status = (titles[info.state] or info.state) .. (info.reason and ": " .. info.reason or "")
  if command ~= "" then
    status = status .. "\nRun :YoctoIndex or " .. command
  elseif #(info.choices or {}) > 0 then
    status = status .. "\nRun :YoctoIndex to choose a build."
  end
  tell(info, status .. "\n(Space u n hides this; Space n shows past messages)", vim.log.levels.WARN)
end

local function command(config, info, binary)
  local cmd = vim.deepcopy(config.cmd)
  cmd[1] = binary
  cmd[#cmd + 1] = "-j=" .. (vim.g.yocto_clangd_jobs or 4)
  if info.database_dir then
    cmd[#cmd + 1] = "--compile-commands-dir=" .. info.database_dir
    if #(info.query_drivers or {}) > 0 then
      cmd[#cmd + 1] = "--query-driver=" .. table.concat(info.query_drivers, ",")
    end
    local priority = tonumber(vim.g.yocto_clangd_nice) or 10
    if priority > 0 and vim.fn.executable("nice") == 1 then
      cmd = { "nice", "-n", tostring(priority), unpack(cmd) }
    end
  end
  return cmd
end

local function lease(database)
  if not database then
    return function() end
  end
  local path = database .. "/.lease-" .. vim.uv.os_getpid()
  if not leases[path] then
    local fd = vim.uv.fs_open(path, "w", 384)
    if not fd then
      local key = "lease:" .. database
      if not notified[key] then
        notified[key] = true
        vim.notify("Yocto clangd: could not lease the index; try reopening the buffer", vim.log.levels.WARN)
      end
      return
    end
    vim.uv.fs_close(fd)
    leases[path] = 0
  end
  leases[path] = leases[path] + 1
  return function()
    if not leases[path] then
      return
    end
    leases[path] = leases[path] - 1
    if leases[path] == 0 then
      leases[path] = nil
      vim.uv.fs_unlink(path)
    end
  end
end

local function restart(key, buffers)
  local now = vim.uv.now()
  local history = restarts[key] or { times = {} }
  history.times = vim.tbl_filter(function(when) return now - when < 600000 end, history.times)
  restarts[key] = history
  if #history.times >= 3 then
    if not history.warned then
      history.warned = true
      vim.notify("clangd restart limit reached (3 in 10 minutes); not restarting", vim.log.levels.WARN)
    end
    return
  end
  history.warned = false
  history.times[#history.times + 1] = now
  vim.schedule(function()
    if not leaving then
      for _, buffer in ipairs(buffers) do
        M.attach(buffer)
      end
    end
  end)
end

function M.attach(buf, resolved)
  if leaving or not clangd or not vim.api.nvim_buf_is_loaded(buf) or vim.bo[buf].buftype ~= ""
    or not vim.tbl_contains(clangd.filetypes, vim.bo[buf].filetype)
  then
    return
  end
  local path = vim.api.nvim_buf_get_name(buf)
  if path == "" then
    return
  end
  local binary = executable()
  if not binary then
    return
  end
  local info = resolved or M.resolve(path)
  if info.state == "ok" then
    resolved_message(info)
  elseif info.state ~= "none" then
    notice(info)
  end
  local usable = info.state == "none" or (info.database_dir and (info.state == "ok" or info.state == "stale"))
  for _, client in ipairs(vim.lsp.get_clients({ bufnr = buf, name = "clangd", _uninitialized = true })) do
    if not usable or client.config._yocto_database ~= info.database_dir then
      vim.lsp.buf_detach_client(buf, client.id)
      if not next(client.attached_buffers) then
        client:stop(true)
      end
    end
  end
  if not usable then
    return
  end
  local migrate = {}
  if info.database_dir then
    for _, client in ipairs(vim.lsp.get_clients({ name = "clangd", _uninitialized = true })) do
      if client.config._yocto_build == owner(info) and client.config._yocto_scope == info.scope
        and client.config._yocto_database ~= info.database_dir
      then
        for _, attached in ipairs(vim.tbl_keys(client.attached_buffers)) do
          vim.lsp.buf_detach_client(attached, client.id)
          migrate[attached] = true
        end
        client:stop(true)
      end
    end
  end

  local config = vim.deepcopy(clangd)
  config.cmd = command(config, info, binary)
  config.root_dir = info.database_dir and owner(info) or vim.fs.root(buf, config.root_markers)
  config._yocto_database = info.database_dir
  config._yocto_build = info.database_dir and owner(info)
  config._yocto_scope = info.scope
  local function reusable(client, candidate)
    if client.name ~= candidate.name or client:is_stopped() then
      return false
    end
    if candidate._yocto_database or client.config._yocto_database then
      return candidate._yocto_database == client.config._yocto_database
        and candidate._yocto_build == client.config._yocto_build
        and candidate._yocto_scope == client.config._yocto_scope
    end
    return candidate.root_dir == client.config.root_dir
  end
  local existing
  for _, client in ipairs(vim.lsp.get_clients({ name = "clangd", _uninitialized = true })) do
    if reusable(client, config) then
      existing = client.id
      break
    end
  end
  local release
  if not existing then
    release = lease(info.database_dir)
    if not release then
      return
    end
    local upstream = config.on_exit
    config.on_exit = function(code, signal, id)
      release()
      local client = vim.lsp.get_client_by_id(id)
      if not leaving and client and not client._is_stopping and (code ~= 0 or signal ~= 0)
        and next(client.attached_buffers)
      then
        restart(info.database_dir or config.root_dir or "<standalone>", vim.tbl_keys(client.attached_buffers))
      end
      for _, callback in ipairs(type(upstream) == "function" and { upstream } or upstream or {}) do
        callback(code, signal, id)
      end
    end
  end
  local id = vim.lsp.start(config, {
    bufnr = buf,
    reuse_client = function(client) return client.id == existing end,
  })
  if not id and release then
    release()
  end
  for attached in pairs(migrate) do
    local next_info = M.resolve(vim.api.nvim_buf_get_name(attached))
    if attached ~= buf and next_info.database_dir == info.database_dir then
      M.attach(attached, next_info)
    end
  end
end

function M.setup(server, opts)
  vim.lsp.config(server, opts)
  clangd = vim.lsp.config[server]
  local group = vim.api.nvim_create_augroup("DotfilesClangd", { clear = true })
  vim.api.nvim_create_autocmd("VimLeavePre", {
    group = group,
    callback = function()
      leaving = true
      for _, client in ipairs(vim.lsp.get_clients({ name = "clangd", _uninitialized = true })) do
        client:stop(true)
      end
    end,
  })
  vim.api.nvim_create_autocmd("VimLeave", {
    group = group,
    callback = function()
      for path in pairs(leases) do
        vim.uv.fs_unlink(path)
      end
      leases = {}
    end,
  })
  vim.api.nvim_create_autocmd("FileType", {
    group = group,
    pattern = clangd.filetypes,
    callback = function(event)
      M.attach(event.buf)
    end,
  })
  vim.schedule(function()
    for _, buf in ipairs(vim.api.nvim_list_bufs()) do
      if #vim.lsp.get_clients({ bufnr = buf, name = server, _uninitialized = true }) == 0 then
        M.attach(buf)
      end
    end
  end)
  return true
end

function M.index(buf, choose)
  if vim.bo[buf].filetype == "dts" then
    vim.notify("Device trees don't need an index. Use gf on an include, or search with Space s w and Space s k.")
    return
  end
  local info = M.resolve(vim.api.nvim_buf_get_name(buf), choose)
  if #(info.choices or {}) > 0 then
    local function label(choice)
      return vim.fs.basename(choice.build) .. "  (Linux " .. choice.kernel .. ", " .. choice.recipe .. ")"
    end
    local count = {}
    for _, choice in ipairs(info.choices) do
      count[label(choice)] = (count[label(choice)] or 0) + 1
    end
    vim.ui.select(info.choices, {
      prompt = "Build to take the kernel settings from",
      format_item = function(choice)
        -- One build can hold several kernels that differ only in where they were built.
        return label(choice) .. (count[label(choice)] > 1 and "  " .. choice.object or "")
      end,
    }, function(choice)
      if choice then
        info.build = choice.build
        info.index_command = { "yocto-clangd", "index", choice.object, "--kernel", "--source", info.source }
        M.run_index(info)
      end
    end)
    return
  end
  if not info.build or not info.index_command or #info.index_command == 0 then
    vim.notify(info.reason or "Only C and C++ source inside a Yocto build can be indexed", vim.log.levels.WARN)
    return
  end
  M.run_index(info)
end

function M.run_index(info)
  local key = owner(info) .. "\n" .. info.scope
  if indexing[key] then
    vim.notify("Yocto clangd: indexing already running for this build and scope")
    return
  end
  local args = vim.deepcopy(info.index_command)
  args[1] = helper()
  if not args[1] then
    return vim.notify("Yocto index failed: yocto-clangd is no longer available", vim.log.levels.ERROR)
  end
  args[#args + 1] = "--json"
  indexing[key] = true
  tell(info, "Indexing: " .. display_command(info.index_command))
  local started, failure = pcall(vim.system, args, { text = true }, vim.schedule_wrap(function(result)
    indexing[key] = nil
    local ok, report = pcall(vim.json.decode, result.stdout or "", { luanil = { object = true } })
    local published = ok and type(report) == "table"
      and vim.tbl_get(report, "scopes", info.scope, "database_dir")
    local details = vim.trim(result.stderr or "")
    if result.code ~= 0 then
      if details == "" then
        local reasons = {}
        for name, recipe in pairs(ok and type(report) == "table" and report.recipes or {}) do
          if recipe.reason then
            reasons[#reasons + 1] = name .. ": " .. recipe.reason
          end
        end
        table.sort(reasons)
        details = #reasons > 0 and table.concat(reasons, "\n") or ("exit status " .. result.code)
      end
      tell(info, "Yocto index failed: " .. details, vim.log.levels.ERROR)
    elseif details ~= "" then
      vim.notify(details, vim.log.levels.WARN, { title = "Yocto clangd" })
    end
    if result.code ~= 0 and not published then
      return
    end
    for _, client in ipairs(vim.lsp.get_clients({ name = "clangd", _uninitialized = true })) do
      if client.config._yocto_build == owner(info) and client.config._yocto_scope == info.scope then
        for _, attached in ipairs(vim.tbl_keys(client.attached_buffers)) do
          vim.lsp.buf_detach_client(attached, client.id)
        end
        client:stop(true)
      end
    end
    for _, candidate in ipairs(vim.api.nvim_list_bufs()) do
      if clangd and vim.api.nvim_buf_is_loaded(candidate) and vim.tbl_contains(clangd.filetypes, vim.bo[candidate].filetype) then
        local resolved = M.resolve(vim.api.nvim_buf_get_name(candidate))
        if owner(resolved) == owner(info) and resolved.scope == info.scope then
          M.attach(candidate, resolved)
        end
      end
    end
    if result.code == 0 then
      tell(info, "Index finished", nil, true)
    end
  end))
  if not started then
    indexing[key] = nil
    tell(info, "Yocto index failed: " .. tostring(failure), vim.log.levels.ERROR)
  end
end

function M.command()
  vim.api.nvim_create_user_command("YoctoIndex", function(opts)
    M.index(vim.api.nvim_get_current_buf(), opts.bang)
  end, { bang = true, desc = "Index the current recipe or kernel (! chooses a kernel checkout's build again)" })
end

return M
