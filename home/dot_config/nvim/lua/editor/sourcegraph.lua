local client = require("editor.sg_client")
local state = require("editor.state")
local uv = vim.uv
local M = {}
local active
local locations = {}
local context_path = state.dir .. "/sourcegraph-context.json"

local function notify(text, level)
  vim.notify(text, level or vim.log.levels.INFO, { title = "Sourcegraph" })
end

local function load()
  local config, err = client.load()
  if not config then
    notify(err, vim.log.levels.WARN)
  end
  return config
end

function M.login()
  local previous = client.load()
  local url = vim.fn.input("Sourcegraph HTTPS URL: ", previous and previous.url or "")
  if url == "" then
    return
  end
  -- Unlike input(), inputsecret() does not add the response to input history.
  local token = vim.fn.inputsecret("Sourcegraph access token: ")
  if token == "" then
    return
  end
  local config, err = client.validate({ url = url, token = token, ca = previous and previous.ca })
  if not config then
    return notify(err, vim.log.levels.ERROR)
  end
  client.graphql(config, "query { currentUser { username } }", nil, function(failure, data)
    local user = data and data.currentUser
    if failure or type(user) ~= "table" or type(user.username) ~= "string" or user.username == "" then
      return notify(failure or "Sourcegraph did not identify an authenticated user", vim.log.levels.ERROR)
    end
    local saved, save_error = client.save(config)
    if not saved then
      return notify(save_error, vim.log.levels.ERROR)
    end
    notify(client.clean(client.redact(user.username, config.token)):sub(1, 160))
  end)
end

local function valid_context(spec)
  return type(spec) == "string" and #spec <= 180 and spec:match("^[@%w._/-]+$")
end

function M.context(config)
  local ok, data = pcall(vim.json.decode, state.read(context_path) or "")
  return ok and type(data) == "table" and data.url == config.url and valid_context(data.spec) and data.spec or "global"
end

function M.pick_context()
  local config = load()
  if not config then
    return
  end
  local page_query = [[query($first: Int!, $after: String) {
    searchContexts(first: $first, after: $after) {
      nodes { spec } pageInfo { hasNextPage endCursor }
    }
  }]]
  local options, seen, cursors = { "global" }, { global = true }, {}
  local function page(cursor, count)
    client.graphql(config, page_query, { first = 50, after = cursor }, function(err, data)
      local result = data and data.searchContexts
      if err or type(result) ~= "table" or type(result.nodes) ~= "table" or type(result.pageInfo) ~= "table" then
        return notify(err or "Invalid Sourcegraph search contexts response", vim.log.levels.WARN)
      end
      for _, node in ipairs(result.nodes) do
        local spec = type(node) == "table" and node.spec
        if valid_context(spec) and not seen[spec] and not spec:find(config.token, 1, true) then
          seen[spec] = true
          options[#options + 1] = spec
        end
      end
      local next_cursor = result.pageInfo.endCursor
      if result.pageInfo.hasNextPage and count < 20 then
        if type(next_cursor) ~= "string" or cursors[next_cursor] then
          return notify("Invalid Sourcegraph search context cursor", vim.log.levels.WARN)
        end
        cursors[next_cursor] = true
        return page(next_cursor, count + 1)
      end
      if result.pageInfo.hasNextPage then
        notify("Sourcegraph context list capped at 20 pages", vim.log.levels.WARN)
      end
      vim.ui.select(options, { prompt = "Sourcegraph context [" .. M.context(config) .. "]" }, function(spec)
        if spec then
          state.write(context_path, vim.json.encode({ url = config.url, spec = spec }) .. "\n")
        end
      end)
    end)
  end
  page(nil, 1)
end

function M.literal(text)
  if text == "" then
    return ""
  end
  return "patternType:regexp /" .. text:gsub("[\\/.^$|?*+()%[%]{}]", "\\%0")
    :gsub("\r", "\\r"):gsub("\n", "\\n"):gsub("\t", "\\t") .. "/"
end

local function items(value)
  return type(value) == "table" and value or {}
end

local function name(value)
  return type(value) == "string" and value ~= "" and #value <= 4096 and not value:find("[%z\1-\31\127]")
end

local function relative(value)
  return name(value) and value:sub(1, 1) ~= "/" and not value:find("//", 1, true)
    and not ("/" .. value .. "/"):find("/%.%.?/")
end

local function revision(value)
  return type(value) == "string" and (#value == 40 or #value == 64) and value:match("^%x+$")
end

local function matches(match, emit)
  if type(match) ~= "table" or not relative(match.repository) or match.repository:sub(1, 2) == "-/" then
    return
  end
  local function entry(text, line)
    line = tonumber(line)
    return emit({ repo = match.repository, path = match.path, rev = match.commit,
      line = line and math.max(1, math.min(2147483647, math.floor(line))) or 1,
      text = text })
  end
  if match.type == "repo" then
    return emit({ repo = match.repository, text = match.description })
  elseif not relative(match.path) or not revision(match.commit) then
    return
  elseif match.type == "path" then
    return entry("[path]")
  elseif match.type == "content" then
    for _, result in ipairs(items(match.lineMatches)) do
      if type(result) == "table" and entry(result.line, (tonumber(result.lineNumber) or 0) + 1) == false then
        return false
      end
    end
  elseif match.type == "symbol" then
    for _, symbol in ipairs(items(match.symbols)) do
      if type(symbol) == "table" then
        local line = type(symbol.url) == "string" and symbol.url:match("[?#]L(%d+)$")
        if entry(symbol.name, line or symbol.line) == false then
          return false
        end
      end
    end
  end
end

function M.stream(config, query, options, done)
  local results, report = {}, { alerts = {} }
  local limit, complete = options.limit or 200, false
  return client.request(config, "/.api/search/stream", {
    query = { "v=V3", "t=keyword", "cm=false", "max-line-len=500", "display=" .. limit, "q=" .. query },
    timeout = options.timeout,
    event = function(frame)
      local kind, payload
      for line in frame:gmatch("[^\r\n]+") do
        local field, value = line:match("^([%a]+): ?(.*)$")
        if field == "event" then
          kind = value
        elseif field == "data" then
          payload = payload and (payload .. "\n" .. value) or value
        end
      end
      if not kind or not payload then
        return
      end
      local ok, data = pcall(vim.json.decode, payload)
      if not ok or type(data) ~= "table" then
        report.malformed = true
        return
      end
      if kind == "matches" and vim.islist(data) then
        for _, match in ipairs(items(data)) do
          if matches(match, function(row)
            if row.repo:find(config.token, 1, true) or (row.path and row.path:find(config.token, 1, true)) then
              return
            end
            if #results == limit then
              report.limit = true
              return false
            end
            row.text = client.clean(client.redact(type(row.text) == "string" and row.text or "", config.token))
            results[#results + 1] = row
          end) == false then
            return false
          end
        end
      elseif kind == "progress" then
        for _, skip in ipairs(items(data.skipped)) do
          local reason = type(skip) == "table" and skip.reason
          if reason == "display" or (type(reason) == "string" and reason:find("limit", 1, true)) then
            report.limit = true
          elseif reason == "shard-timeout" then
            report.partial = true
          end
        end
      elseif kind == "alert" and #report.alerts < 5 then
        local message = client.clean(client.redact(type(data.title) == "string" and data.title or "Search alert",
          config.token))
        report.alerts[#report.alerts + 1] = message:sub(1, 300)
      elseif kind == "error" then
        return false, "Sourcegraph reported a search error"
      elseif kind == "done" then
        complete = true
      end
    end,
  }, function(err)
    if not err and not complete and not report.limit then
      err = "Sourcegraph stream ended before the done event"
    end
    done(err, results, report)
  end)
end

local function encode(value)
  return (value:gsub("[^%w._~/-]", function(char) return ("%%%02X"):format(char:byte()) end))
end

local function location(row)
  return encode(row.repo) .. (row.rev and "@" .. row.rev or "")
end

local function uri(row)
  return "sourcegraph://" .. location(row) .. "/" .. encode(row.path)
end

function M.web(config, row)
  local url = config.url .. "/" .. location(row)
  if row.path then
    url = url .. "/-/blob/" .. encode(row.path) .. "?L" .. row.line
  end
  if vim.env.SSH_CONNECTION or vim.env.SSH_TTY or vim.env.TMUX then
    require("vim.ui.clipboard.osc52").copy("+")({ url })
    notify("Sourcegraph URL copied")
  elseif not vim.ui.open(url) then
    notify("Could not open the Sourcegraph URL", vim.log.levels.WARN)
  end
end

local function prepare_buffer(buf)
  local bo = vim.bo[buf]
  bo.buftype, bo.bufhidden, bo.buflisted = "nofile", "hide", false
  bo.modeline, bo.swapfile, bo.undofile = false, false, false
end

local function fetch(config, row, buf, opened)
  prepare_buffer(buf)
  if opened then
    vim.b[buf].sourcegraph_open_line = row.line
  end
  if vim.b[buf].sourcegraph_loading then
    return
  end
  vim.b[buf].sourcegraph_loading = true
  vim.bo[buf].modifiable, vim.bo[buf].readonly = false, true
  local query = [[query($repo: String!, $revision: String!, $path: String!) {
    repository(name: $repo) { commit(rev: $revision) { oid file(path: $path) { binary content } } }
  }]]
  client.graphql(config, query, { repo = row.repo, revision = row.rev, path = row.path }, function(err, data)
    local commit = data and type(data.repository) == "table" and data.repository.commit
    local file = type(commit) == "table" and commit.oid == row.rev and commit.file
    if not vim.api.nvim_buf_is_valid(buf) then
      return
    end
    vim.b[buf].sourcegraph_loading = nil
    local open_line = vim.b[buf].sourcegraph_open_line
    vim.b[buf].sourcegraph_open_line = nil
    if err or type(file) ~= "table" or file.binary or type(file.content) ~= "string" then
      return notify(err or "Sourcegraph did not return a text file at that exact revision", vim.log.levels.WARN)
    end
    local bo = vim.bo[buf]
    bo.readonly, bo.modifiable = false, true
    local content = client.clean(client.redact(file.content, config.token), true)
    vim.api.nvim_buf_set_lines(buf, 0, -1, false, vim.split(content:gsub("\n$", ""), "\n", { plain = true }))
    -- Assign filetype after the buffer is locked; filetype plugins can run but
    -- the nofile buffer is excluded by both LSP and Copilot.
    bo.modified, bo.modifiable, bo.readonly = false, false, true
    bo.filetype = vim.filetype.match({ filename = row.path, contents = {} }) or ""
    vim.b[buf].sourcegraph_loaded = true
    if open_line then
      vim.api.nvim_set_current_buf(buf)
    end
    if vim.api.nvim_get_current_buf() == buf then
      vim.api.nvim_win_set_cursor(0, { math.min(open_line or row.line, vim.api.nvim_buf_line_count(buf)), 0 })
    end
  end)
end

local function buffer(label)
  for _, buf in ipairs(vim.api.nvim_list_bufs()) do
    if vim.api.nvim_buf_get_name(buf) == label then
      return buf
    end
  end
  local buf = vim.api.nvim_create_buf(false, true)
  prepare_buffer(buf)
  vim.api.nvim_buf_set_name(buf, label)
  return buf
end

function M.open(config, row)
  if not row.path then
    return M.web(config, row)
  end
  local buf = buffer(uri(row))
  if not vim.api.nvim_buf_is_loaded(buf) then
    vim.b[buf].sourcegraph_loaded = nil
    vim.fn.bufload(buf)
  end
  if vim.b[buf].sourcegraph_loaded then
    vim.api.nvim_set_current_buf(buf)
    vim.api.nvim_win_set_cursor(0, { math.min(row.line, vim.api.nvim_buf_line_count(buf)), 0 })
  else
    fetch(config, row, buf, true)
  end
end

local function remote_name(remote)
  local value = remote:match("^%w[%w+.-]*://(.+)$") or remote:gsub("^([^/]+):", "%1/")
  local host, path = value:match("^([^/]+)/(.+)$")
  if not host then
    return ""
  end
  host = host:gsub("^.*@", "")
  return (host .. "/" .. path:gsub("/+$", ""):gsub("%.git$", "")):lower()
end

function M.local_file(row, root)
  if not row.path then
    return notify("This Sourcegraph result has no file", vim.log.levels.WARN)
  end
  local git = { "git", "--no-optional-locks", "-C" }
  local checked = {}
  local function visit(dir, found, done)
    if checked[dir] then
      return done()
    end
    checked[dir] = true
    local cmd = vim.list_extend(vim.deepcopy(git), {
      dir, "config", "--local", "--no-includes", "--null", "--get-regexp", "^remote\\..*\\.url$",
    })
    vim.system(cmd, { text = true, timeout = 1500, stderr = function() end }, vim.schedule_wrap(function(result)
      if result.code == 0 then
        for line in result.stdout:gmatch("[^%z]+") do
          local remote = line:match("^[^\n]+\n(.+)$")
          if remote and remote_name(remote) == row.repo:lower() then
            local path = uv.fs_realpath(dir .. "/" .. row.path)
            local canonical = uv.fs_realpath(dir)
            if path and canonical and path:sub(1, #canonical + 1) == canonical .. "/" and vim.fn.filereadable(path) == 1 then
              return found(path)
            end
          end
        end
      end
      done()
    end))
  end
  local function found(path)
    notify("Local checkout may differ from the Sourcegraph revision", vim.log.levels.WARN)
    vim.cmd.edit({ args = { path }, magic = { file = false } })
    vim.api.nvim_win_set_cursor(0, { math.min(row.line, vim.api.nvim_buf_line_count(0)), 0 })
  end
  local search = { "rg", "--files", "--hidden", "--no-ignore", "--null", "--glob", "**/.git/config",
    "--glob", "**/.git" }
  for _, noise in ipairs(require("editor.search").exclude) do
    if noise ~= ".git" then
      vim.list_extend(search, { "--glob", "!" .. noise })
    end
  end
  visit(root, found, function()
    for _, build in ipairs(require("editor.paths").builds(root)) do
      local source = build .. "/workspace/sources"
      if require("editor.paths").isdir(source) then
        vim.list_extend(search, { "--glob", source:sub(#root + 2) .. "/**/.git/config",
          "--glob", source:sub(#root + 2) .. "/**/.git" })
      end
    end
    vim.system(search, { cwd = root, timeout = 3500, stderr = function() end }, vim.schedule_wrap(function(result)
      local dirs = {}
      for file in (result.stdout or ""):gmatch("[^%z]+") do
        local dir = file:match("^(.*)/%.git/config$") or file:match("^(.*)/%.git$")
        if dir then
          dirs[#dirs + 1] = root .. "/" .. dir
        end
        if #dirs == 150 then
          break
        end
      end
      local function next_dir(index)
        if not dirs[index] then
          return notify("No matching local checkout and file found under the workspace", vim.log.levels.WARN)
        end
        visit(dirs[index], found, function() next_dir(index + 1) end)
      end
      next_dir(1)
    end))
  end)
end

local function pick(config, results, root, context)
  local lines = {}
  for index, row in ipairs(results) do
    local label = client.clean(client.redact(row.repo, config.token))
      .. (row.rev and "@" .. row.rev:sub(1, 10) or "")
    if row.path then
      label = label .. " " .. client.clean(client.redact(row.path, config.token)) .. ":" .. row.line
    end
    lines[index] = index .. "\t" .. label .. "  " .. row.text
  end
  local function action(callback)
    return function(selected)
      local row = selected[1] and results[tonumber(selected[1]:match("^(%d+)\t"))]
      if row then
        callback(row)
      end
    end
  end
  local server = { url = config.url }
  require("fzf-lua").fzf_exec(lines, {
    no_resume = true,
    prompt = "Sourcegraph [" .. context .. "]> ",
    fzf_opts = { ["--delimiter"] = "\t", ["--with-nth"] = "2..", ["--multi"] = true },
    actions = {
      ["enter"] = action(function(row)
        local fresh = load()
        if fresh and fresh.url == server.url then
          M.open(fresh, row)
        end
      end),
      ["ctrl-l"] = action(function(row) M.local_file(row, root) end),
      ["ctrl-o"] = action(function(row) M.web(server, row) end),
      ["ctrl-q"] = function(selected)
        local entries = {}
        for _, value in ipairs(#selected > 0 and selected or lines) do
          local row = results[tonumber(value:match("^(%d+)\t"))]
          if row and row.path then
            local label = uri(row)
            locations[label] = { url = server.url, row = row }
            entries[#entries + 1] = { bufnr = buffer(label), lnum = row.line, text = row.text }
          end
        end
        if #entries == 0 then
          return notify("No file matches to export")
        end
        vim.fn.setqflist({}, " ", { title = "Sourcegraph", items = entries })
        vim.cmd.copen()
      end,
    },
  })
end

function M.search(text, typed)
  local config = load()
  if not config then
    return
  end
  if client.is_config(vim.api.nvim_buf_get_name(0)) or (text and text:find(config.token, 1, true)) then
    return notify("Refusing to search Sourcegraph credentials", vim.log.levels.WARN)
  end
  local context = M.context(config)
  local root = require("editor.paths").workspace(vim.api.nvim_buf_get_name(0))
  local function search(query)
    if not query or query == "" then
      return
    end
    if query:find(config.token, 1, true) then
      return notify("Refusing to search Sourcegraph credentials", vim.log.levels.WARN)
    end
    if active then
      active()
    end
    local cancel
    local scoped = query:match("^%s*context:") or context == "global"
    local full = scoped and query or "context:" .. context .. " (" .. query .. ")"
    cancel = M.stream(config, full, {}, function(err, results, report)
      if active ~= cancel then
        return
      end
      active = nil
      if err then
        return notify(err, vim.log.levels.WARN)
      end
      for _, alert in ipairs(report.alerts) do
        notify("Sourcegraph alert: " .. alert, vim.log.levels.WARN)
      end
      if report.limit then
        notify("Sourcegraph result limit hit; narrow the search", vim.log.levels.WARN)
      end
      if report.malformed or report.partial then
        notify("Sourcegraph returned partial results (malformed event or server timeout)", vim.log.levels.WARN)
      end
      if #results == 0 then
        return notify("No Sourcegraph matches")
      end
      pick(config, results, root, context)
    end)
    active = cancel
  end
  if typed then
    vim.ui.input({ prompt = "Sourcegraph query [" .. context .. "]: ", default = M.literal(text or "") }, search)
  else
    search(M.literal(text or ""))
  end
end

function M.selection()
  local begin, finish = vim.fn.getpos("v"), vim.fn.getpos(".")
  local lines = vim.fn.getregion(begin, finish, { type = vim.fn.mode() })
  vim.cmd.normal({ args = { "\27" }, bang = true })
  return table.concat(lines, "\n")
end

function M.setup()
  vim.api.nvim_create_user_command("SourcegraphLogin", M.login, { desc = "Verify and save Sourcegraph credentials" })
  vim.api.nvim_create_user_command("SourcegraphContext", M.pick_context, { desc = "Select a Sourcegraph context" })
  vim.api.nvim_create_user_command("SourcegraphCancel", function()
    if active then
      active()
    end
  end, { desc = "Cancel the active Sourcegraph search" })
  local group = vim.api.nvim_create_augroup("DotfilesSourcegraph", { clear = true })
  vim.api.nvim_create_autocmd({ "BufReadPre", "BufNewFile", "BufFilePost" }, {
    group = group,
    callback = function(event)
      local path = vim.api.nvim_buf_get_name(event.buf)
      if path ~= "" and client.is_config(path) then
        vim.bo[event.buf].swapfile, vim.bo[event.buf].undofile, vim.bo[event.buf].modeline = false, false, false
        vim.bo[event.buf].buflisted = false
      end
    end,
  })
  vim.api.nvim_create_autocmd({ "BufReadCmd", "BufEnter" }, {
    group = group,
    pattern = "sourcegraph://*",
    callback = function(event)
      prepare_buffer(event.buf)
      local found = locations[vim.api.nvim_buf_get_name(event.buf)]
      local config = found and not vim.b[event.buf].sourcegraph_loaded
        and not vim.b[event.buf].sourcegraph_loading and load()
      if config and config.url == found.url then
        local row = vim.deepcopy(found.row)
        -- Quickfix positions the initially empty buffer; restore its requested
        -- line after the remote file arrives.
        local current = vim.fn.getqflist()[vim.fn.getqflist({ idx = 0 }).idx]
        if current and current.bufnr == event.buf then
          row.line = current.lnum
        end
        fetch(config, row, event.buf, false)
      elseif not vim.b[event.buf].sourcegraph_loaded then
        vim.bo[event.buf].modifiable, vim.bo[event.buf].readonly = false, true
      end
    end,
  })
end

return M
