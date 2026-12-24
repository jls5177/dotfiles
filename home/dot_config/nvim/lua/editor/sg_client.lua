local uv = vim.uv
local M = {}

function M.config_path()
  return vim.fn.expand("~/.config/sourcegraph/editor.json")
end

function M.is_config(path)
  local config = M.config_path()
  local real = uv.fs_realpath(config)
  return path == config or (real ~= nil and real == uv.fs_realpath(path))
end

function M.redact(text, token)
  if token and token ~= "" then
    return (text:gsub(vim.pesc(token), "[redacted]"))
  end
  return text
end

function M.clean(text, multiline)
  if type(text) ~= "string" then
    return ""
  end
  text = text:gsub("\27%[[0-?]*[ -/]*[@-~]", ""):gsub("\27%][^\7\27]*\7", "")
    :gsub("\27%][^\7\27]*\27\\", "")
  text = text:gsub(multiline and "[%z\1-\8\11-\31\127]" or "[%z\1-\31\127]", " ")
  return (text:gsub("\194[\128-\159]", ""):gsub("\226\128[\139-\143\170-\174]", "")
    :gsub("\226\129[\166-\169]", ""))
end

function M.validate(config)
  if type(config) ~= "table" or type(config.url) ~= "string" or #config.url > 2048 then
    return nil, "Sourcegraph requires an HTTPS URL"
  end
  local authority, path = config.url:match("^https://([^/]+)(.*)$")
  local host, port
  if authority then
    host, port = authority:match("^(%[[%x:]+%]):?(%d*)$")
    if not host then
      host, port = authority:match("^([%w.-]+):?(%d*)$")
    end
  end
  if not host or (port ~= "" and (tonumber(port) < 1 or tonumber(port) > 65535))
    or not path:match("^[/%w._~-]*$") or (path .. "/"):find("/%.%.?/")
  then
    return nil, "Sourcegraph requires an HTTPS URL without user info, query, or fragment"
  end
  if type(config.token) ~= "string" or #config.token > 4096 or not config.token:match("^[%w._~+/=%-]+$") then
    return nil, "Invalid Sourcegraph access token"
  end
  if config.url:find(config.token, 1, true) then
    return nil, "Sourcegraph token must not be part of the URL"
  end
  if config.ca ~= nil and (type(config.ca) ~= "string" or config.ca:sub(1, 1) ~= "/"
    or config.ca:find("[%z\1-\31\127]") or vim.fn.filereadable(config.ca) ~= 1)
  then
    return nil, "Sourcegraph CA must be a readable absolute file path"
  end
  return { url = (config.url:gsub("/+$", "")), token = config.token, ca = config.ca }
end

local function private(stat)
  return stat and stat.type == "file" and stat.uid == uv.getuid() and bit.band(stat.mode, 63) == 0
end

local function check_directory(path)
  local dir, _, err = uv.fs_lstat(vim.fs.dirname(path))
  return (not dir and err == "ENOENT") or (dir and dir.type == "directory" and dir.uid == uv.getuid()
    and bit.band(dir.mode, 18) == 0)
end

function M.load()
  local path = M.config_path()
  local stat, _, err = uv.fs_lstat(path)
  if not stat and err == "ENOENT" then
    return nil, "Run :SourcegraphLogin to configure Sourcegraph"
  end
  if not private(stat) or not check_directory(path) then
    return nil, "Sourcegraph config must be an owned, private regular file (chmod 600; no symlinks)"
  end
  local fd = uv.fs_open(path, uv.constants.O_RDONLY + uv.constants.O_NONBLOCK, 0)
  if not fd then
    return nil, "Could not read Sourcegraph config"
  end
  local opened = uv.fs_fstat(fd)
  local current = uv.fs_lstat(path)
  local data = private(opened) and private(current) and opened.ino == stat.ino and opened.dev == stat.dev
    and current.ino == stat.ino and current.dev == stat.dev and opened.size <= 16384
    and uv.fs_read(fd, 16385, 0)
  uv.fs_close(fd)
  if not data or #data > 16384 then
    return nil, "Could not safely read Sourcegraph config"
  end
  local ok, decoded = pcall(vim.json.decode, data)
  if not ok then
    return nil, "Invalid Sourcegraph config JSON"
  end
  return M.validate(decoded)
end

function M.save(config)
  local valid, validation_error = M.validate(config)
  if not valid then
    return nil, validation_error
  end
  local path = M.config_path()
  local dir = vim.fs.dirname(path)
  local stat, _, err = uv.fs_lstat(path)
  if not check_directory(path) or (not private(stat) and err ~= "ENOENT") then
    return nil, "Refusing to replace an unsafe Sourcegraph config"
  end
  vim.fn.mkdir(dir, "p", 448)
  if not check_directory(path) then
    return nil, "Refusing to use an unsafe Sourcegraph config directory"
  end
  local temp = dir .. "/.editor-" .. uv.os_getpid() .. "-" .. uv.hrtime()
  local fd = uv.fs_open(temp, "wx", 384)
  if not fd then
    return nil, "Could not create a private Sourcegraph config"
  end
  local data = vim.json.encode(valid) .. "\n"
  local success = uv.fs_fchmod(fd, 384) and uv.fs_write(fd, data, 0) == #data and uv.fs_fsync(fd)
  local closed = uv.fs_close(fd)
  if success and closed and uv.fs_rename(temp, path) then
    return true
  end
  uv.fs_unlink(temp)
  return nil, "Could not save Sourcegraph config"
end

local function quote(value)
  return '"' .. value:gsub("\\", "\\\\"):gsub('"', '\\"'):gsub("\n", "\\n"):gsub("\r", "\\r") .. '"'
end

local marker = "\nDOTFILES_SOURCEGRAPH_HTTP:"

-- Pass the header (and query) via stdin. Ignore curlrc, restrict protocols,
-- and never follow a redirect or relay curl/server diagnostics verbatim.
function M.request(config, endpoint, opts, done)
  local lines = {
    "url = " .. quote(config.url .. endpoint),
    "header = " .. quote("Authorization: token " .. config.token),
    "header = " .. quote("Accept: " .. (opts.event and "text/event-stream" or "application/json")),
  }
  if config.ca then
    lines[#lines + 1] = "cacert = " .. quote(config.ca)
  end
  if opts.data then
    lines[#lines + 1] = 'header = "Content-Type: application/json"'
    lines[#lines + 1] = "data-raw = " .. quote(vim.json.encode(opts.data))
  else
    lines[#lines + 1] = "get"
    for _, field in ipairs(opts.query or {}) do
      lines[#lines + 1] = "data-urlencode = " .. quote(field)
    end
  end
  local curl = vim.g.sourcegraph_curl or "curl"
  local timeout = opts.timeout or 20000
  local args = { curl, "--disable", "--config", "-", "--proto", "=https", "--max-redirs", "0",
    "--silent", "--no-buffer", "--max-filesize", tostring(opts.max_bytes or 8 * 1024 * 1024),
    "--fail", "--write-out", marker .. "%{http_code}",
    "--max-time", tostring(timeout / 1000) }
  local task, finished
  local bytes, pending = 0, ""
  local function finish(err, body)
    if not finished then
      finished = true
      vim.schedule(function() done(err, body) end)
    end
  end
  local function stop(reason)
    finish(reason)
    if task then
      pcall(task.kill, task, 15)
    end
  end
  local ok, handle = pcall(vim.system, args, {
    stdin = table.concat(lines, "\n") .. "\n",
    timeout = timeout + 1000,
    stderr = function() end,
    stdout = function(err, data)
      if finished then
        return
      end
      if err then
        stop("Sourcegraph response could not be read")
      elseif data then
        bytes = bytes + #data
        if bytes > (opts.max_bytes or 8 * 1024 * 1024) then
          stop("Sourcegraph response exceeded the size limit")
          return
        end
        pending = pending .. data
        if opts.event then
          while true do
            local first, last = pending:find("\r?\n\r?\n")
            if not first then
              break
            end
            local event = pending:sub(1, first - 1)
            pending = pending:sub(last + 1)
            local handled, keep, reason = pcall(opts.event, event)
            if not handled then
              stop("Invalid Sourcegraph search event")
              return
            end
            if keep == false then
              stop(reason)
              return
            end
          end
        end
      end
    end,
  }, function(result)
    if finished then
      return
    end
    local status = tonumber(pending:match(marker .. "(%d%d%d)$")) or 0
    if status == 401 or status == 403 then
      finish("Sourcegraph authentication failed (HTTP " .. status .. "); run :SourcegraphLogin")
    elseif result.code == 28 or result.code == 124 then
      finish("Sourcegraph request timed out")
    elseif result.code == 63 then
      finish("Sourcegraph response exceeded the size limit")
    elseif status ~= 0 and (status < 200 or status >= 300) then
      finish("Sourcegraph request failed (HTTP " .. status .. ")")
    elseif result.code ~= 0 or status == 0 then
      finish("Sourcegraph connection failed")
    else
      finish(nil, pending:sub(1, -#marker - 4))
    end
  end)
  if ok then
    task = handle
  else
    finish("Could not start curl for Sourcegraph")
  end
  return function() stop("Sourcegraph search cancelled") end
end

function M.graphql(config, query, variables, done)
  M.request(config, "/.api/graphql", { data = { query = query, variables = variables } }, function(err, body)
    if err then
      return done(err)
    end
    local ok, data = pcall(vim.json.decode, body, { luanil = { object = true } })
    if not ok or type(data) ~= "table" or data.errors or type(data.data) ~= "table" then
      return done("Sourcegraph GraphQL request failed")
    end
    done(nil, data.data)
  end)
end

return M
