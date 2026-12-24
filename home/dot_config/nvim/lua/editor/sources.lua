-- Browse the patched source of every recipe in a build, without build output.
-- yocto-clangd publishes a directory of links, <recipe> -> source, so paths stay short.
local paths = require("editor.paths")
local M = {}
local chosen = {}
local rg = { "--no-messages", "--hidden", "--no-require-git", "--no-ignore-parent", "--no-ignore-global", "--glob", "!.git",
  "--glob", "!.pc", "--glob", "!.libs", "--glob", "!*.{o,a,lo,la,so,ko,pyc,gch}" }

local function with_build(done)
  local file = vim.api.nvim_buf_get_name(0)
  local info = require("editor.yocto").resolve(file)
  if info.build then
    done(info.build)
    return
  end
  local root, yocto = paths.workspace(file)
  local builds = yocto and paths.builds(root) or {}
  if #builds == 0 then
    vim.notify("No Yocto build found for this file or directory", vim.log.levels.WARN)
  elseif #builds == 1 or vim.tbl_contains(builds, chosen[root]) then
    done(chosen[root] or builds[1])
  else
    vim.ui.select(builds, {
      prompt = "Build (remembered until you quit)",
      format_item = function(path) return path:sub(#root + 2) end,
    }, function(build)
      if build then
        chosen[root] = build
        done(build)
      end
    end)
  end
end

local function publish(done)
  local helper = require("editor.yocto").helper()
  if not helper then
    vim.notify("yocto-clangd is not installed", vim.log.levels.WARN)
    return
  end
  with_build(function(build)
    vim.system({ helper, "sources", "--json", build }, { text = true }, vim.schedule_wrap(function(result)
      local ok, info = pcall(vim.json.decode, result.stdout or "")
      if result.code ~= 0 or not ok then
        vim.notify("Could not list recipe sources: " .. vim.trim(result.stderr or ""), vim.log.levels.ERROR)
      elseif #info.recipes == 0 then
        vim.notify("No unpacked recipe sources in " .. build, vim.log.levels.WARN)
      else
        done(info)
      end
    end))
  end)
end

-- Quoted because fzf-lua inspects commands: it moves its own flags before a bare "--",
-- and a bare "-0" makes it expect results separated by NUL.
-- The flags it toggles with these keys would also land in the wrong place, so turn those off.
local actions = { ["alt-i"] = false, ["alt-h"] = false, ["alt-f"] = false }

local function command(args, query)
  local words = vim.tbl_map(vim.fn.shellescape, args)
  return "xargs '-0' rg " .. table.concat(words, " ") .. " '--'" .. query .. " < ../sources.list"
end

function M.files()
  publish(function(info)
    require("fzf-lua").files({
      cwd = info.directory, prompt = "sources> ", actions = actions,
      raw_cmd = command(vim.list_extend({ "--files" }, rg), ""),
    })
  end)
end

function M.grep()
  publish(function(info)
    local args = vim.list_extend({ "--with-filename", "--column", "--line-number", "--no-heading", "--color=always", "--smart-case" }, rg)
    require("fzf-lua").live_grep({
      cwd = info.directory, prompt = "sources> ", actions = actions, rg_glob = false, no_column_hide = true,
      cmd = "sh -c " .. vim.fn.shellescape(command(args, ' "$1"')) .. " rg",
    })
  end)
end

function M.tree()
  publish(function(info)
    Snacks.explorer({ cwd = info.directory, follow_file = false, exclude = { ".pc", ".libs", "*.o", "*.a", "*.lo" } })
  end)
end

function M.setup()
  -- Neovim resolves the <recipe> directory links itself. Recipes without a source directory have links to
  -- single files, which it does not resolve; show the real file so clangd and other jumps see one path.
  vim.api.nvim_create_autocmd("BufReadPost", {
    group = vim.api.nvim_create_augroup("DotfilesSources", { clear = true }),
    pattern = "*/yocto-clangd/*/sources/*/*",
    callback = function(event)
      local link = event.buf
      local name = vim.api.nvim_buf_get_name(link)
      local target = vim.uv.fs_realpath(name)
      if target and target ~= name and name:find("/yocto%-clangd/[^/]+/sources/") then
        vim.api.nvim_buf_set_name(link, target)
      end
    end,
  })
end

return M
