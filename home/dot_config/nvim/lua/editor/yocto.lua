local M = {}
local notified, indexing = {}, {}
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

function M.resolve(path)
  local cmd = helper()
  if cmd and path ~= "" then
    local result = vim.system({ cmd, "resolve", "--json", path }, { text = true, timeout = 1000 }):wait()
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

local function notice(info)
  local command = display_command(info.index_command)
  local subject = info.state == "stale" and info.database_dir or command
  local key = table.concat({ info.build or "", info.scope or "", info.state, subject or "" }, "\n")
  if notified[key] then
    return
  end
  notified[key] = true
  local status = "Yocto clangd: " .. info.state .. (info.reason and " — " .. info.reason or "")
  if command ~= "" then
    status = status .. "\nRun :YoctoIndex or " .. command
  end
  vim.notify(status, vim.log.levels.WARN)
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

function M.attach(buf, resolved)
  if not clangd or not vim.api.nvim_buf_is_loaded(buf) or vim.bo[buf].buftype ~= ""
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
  if info.state ~= "none" and info.state ~= "ok" then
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
      if client.config._yocto_build == info.build and client.config._yocto_scope == info.scope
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
  config.root_dir = info.build or vim.fs.root(buf, config.root_markers)
  config._yocto_database = info.database_dir
  config._yocto_build = info.build
  config._yocto_scope = info.scope
  vim.lsp.start(config, {
    bufnr = buf,
    reuse_client = function(client, candidate)
      if client.name ~= candidate.name or client:is_stopped() then
        return false
      end
      if candidate._yocto_database or client.config._yocto_database then
        return candidate._yocto_database == client.config._yocto_database
          and candidate._yocto_build == client.config._yocto_build
          and candidate._yocto_scope == client.config._yocto_scope
      end
      return candidate.root_dir == client.config.root_dir
    end,
  })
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
  vim.api.nvim_create_autocmd("FileType", {
    group = vim.api.nvim_create_augroup("DotfilesClangd", { clear = true }),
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

function M.index(buf)
  local info = M.resolve(vim.api.nvim_buf_get_name(buf))
  if not info.build or not info.index_command or #info.index_command == 0 then
    vim.notify("Yocto clangd: no index command for this file", vim.log.levels.WARN)
    return
  end
  local key = info.build .. "\n" .. info.scope
  if indexing[key] then
    vim.notify("Yocto clangd: indexing already running for this build and scope")
    return
  end
  local args = vim.deepcopy(info.index_command)
  args[1] = helper()
  if not args[1] then
    return
  end
  indexing[key] = true
  vim.notify("Yocto clangd: running " .. display_command(info.index_command))
  vim.system(args, { text = true }, vim.schedule_wrap(function(result)
    indexing[key] = nil
    if result.code ~= 0 then
      vim.notify("Yocto index failed: " .. vim.trim(result.stderr or ""), vim.log.levels.ERROR)
      return
    end
    for _, client in ipairs(vim.lsp.get_clients({ name = "clangd", _uninitialized = true })) do
      if client.config._yocto_build == info.build and client.config._yocto_scope == info.scope then
        for _, attached in ipairs(vim.tbl_keys(client.attached_buffers)) do
          vim.lsp.buf_detach_client(attached, client.id)
        end
        client:stop(true)
      end
    end
    for _, candidate in ipairs(vim.api.nvim_list_bufs()) do
      if clangd and vim.api.nvim_buf_is_loaded(candidate) and vim.tbl_contains(clangd.filetypes, vim.bo[candidate].filetype) then
        local resolved = M.resolve(vim.api.nvim_buf_get_name(candidate))
        if resolved.build == info.build and resolved.scope == info.scope then
          M.attach(candidate, resolved)
        end
      end
    end
    vim.notify("Yocto clangd: index finished")
  end))
end

function M.command()
  vim.api.nvim_create_user_command("YoctoIndex", function()
    M.index(vim.api.nvim_get_current_buf())
  end, { desc = "Build the current Yocto index and restart clangd" })
end

return M
