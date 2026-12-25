# Personal dotfiles

This repository hosts my personal set of [dotfiles](https://dotfiles.github.io/). I've published these files to multiple git servers which are more than likely outdated. For the latest version of my dotfiles please use my primary repo: <https://github.com/jls5177/dotfiles>

**Note:** This repo is heavily inspired by Ben Mezger's dotfile repo: <https://github.com/benmezger/dotfiles>

## Architecture

This package deploys a single Chezmoi state from the `home/` directory
(`.chezmoiroot = home`). Managed secrets such as rclone credentials are encrypted
with [age](https://age-encryption.org). The passphrase-protected private identity
is in `home/key.txt.age`; the public recipient is in `home/age-recipients.txt`.
SSH login keys are local to each machine and no longer managed by this repo.

> Earlier versions used a second "secrets" Chezmoi state backed by LastPass.
> That has been removed in favour of in-repo age encryption.

Everything is driven through a Makefile to ensure a consistent environment when
running Chezmoi.

## Installation

### Quick start (fresh machine)

On a vanilla **macOS**, **Ubuntu**, or **Arch/CachyOS** system none of `git`, `make`,
`age`, or `chezmoi` may be available. The `bootstrap.sh` script installs those
prerequisites and Python 3, clones this repo, and runs `make`:

```shell
sh -c "$(curl -fsSL https://raw.githubusercontent.com/jls5177/dotfiles/chezmoi/bootstrap.sh)"
```

> Use the command-substitution form above (not `curl … | sh`) so your terminal
> stays attached for administrator and optional configuration prompts. A fresh
> bootstrap does not ask for an age passphrase.

Bootstrap honours a few environment variables: `ASK=1` (prompt for profile settings),
`DOTFILES_MINIMAL=1` (skip optional package bundles), `DOTFILES_DIR` (checkout path),
and `DOTFILES_REF` (branch/tag). Example: `ASK=1 sh -c "$(curl -fsSL …bootstrap.sh)"`.

Set `DOTFILES_SHELL=fish` on that command to select Fish. The default is Zsh.

### Prerequisites

* [`age`](https://age-encryption.org) 1.3 or later is required for `make unlock`
  and `make rekey`. Older distributions may require a newer official release or
  Homebrew package. Locked installs do not need the passphrase.

The following environment variables can be set to configure Chezmoi behavior:

* `ASK`: Set to `1` if you want to enable chezmoi to prompt you for all values during initialization. Which you should always enable unless you are deploying into an environment without a TTY terminal.

For example, you can enable `ASK` by running `ASK=1 make reinit`.

### Manual install (repo already cloned)

```shell
cd ~/jls5177-dotfiles && ASK=1 make
```

### Selecting Zsh or Fish

The selected shell is saved **per machine** in Chezmoi's `config_state.shell`.
Both implementations stay in this repository; only the selected shell's files
and framework/plugin downloads are managed. Existing configurations without a
shell selection continue to use Zsh.

```shell
# Fresh installation
DOTFILES_SHELL=fish make

# Switch an initialized machine (use zsh to switch back)
DOTFILES_SHELL=fish make reinit
make apply

# Include identity/minimal-mode prompts
DOTFILES_SHELL=fish ASK=1 make reinit
```

`DOTFILES_SHELL` accepts only `zsh` or `fish`. It is an initialization input,
not an apply-time override: reinitialize before changing an existing selection.
`ASK=1` also offers a shell choice. Reinitializing without a new shell choice
preserves the saved shell, along with the other saved settings.

Switching does **not** delete inactive-shell files or uninstall packages. It
stops updating those files and downloading their plugins until you switch back.
A fresh Fish installation does not download Oh My Zsh or Zsh plugins, nor
explicitly install Zsh. An OS-provided or previously installed Zsh is left alone.
The existing email/domain and OS exclusions also apply to Fish helpers.

On CachyOS, interactive Fish shells also load the distribution's own settings
(`fastfetch` greeting, `eza` aliases, `update`, command-finished notifications).
They load first, so these dotfiles win where both define something. To turn off
the greeting, define an empty `fish_greeting` function.

Both shells use `~/.config/starship.toml` for the prompt. Zsh still uses Oh My
Zsh for its plugins, but no longer loads Agnoster. Fish uses its built-in
autosuggestions, highlighting, completion, and history, without a plugin manager.
Starship unifies the prompt, **not** the rest of the shell configuration.
The prompt works with an ordinary font; a Nerd Font improves optional tool icons.

The selected shell and Starship are installed even in minimal mode. On
CachyOS and other Arch derivatives, `pacman` also supplies fzf and all optional
system packages; Homebrew is not used. The lists are [`packages-arch.txt`](home/packages-arch.txt)
and [`packages-arch-work.txt`](home/packages-arch-work.txt) (work profile only).
Changing an active manifest reruns the package hook. If the database is missing
or stale, bootstrap asks before a full upgrade. For unattended setup, run
`sudo pacman -Syu` yourself, then retry. The installer never refreshes without
upgrading and does not replace a conflicting installed `yq` with `go-yq`.

On Arch, `west` uses pipx, Copilot CLI and Corepack use npm under `~/.local`,
and `rustup` comes from pacman unless another Rust toolchain is already available.
Run `rustup default stable` if no Rust toolchain is configured.
The separate `rust-analyzer` package provides the editor's LSP server;
`rustup` selects the toolchain used to build projects.
`byobu`, `dasel`, and `lstr` are optional AUR packages and are not installed.

Nonminimal macOS and Ubuntu installs use `Brewfile-common` and their
platform bundles. The work bundle adds CLI tools; the Azure CLI and Edge
casks are macOS-only. After signing in to the Mac App Store, run `make mas`
separately so an App Store failure cannot block setup. The private Amazon
bundle remains macOS-only and uses the personal email's domain. Minimal mode
skips optional bundles but does not alter the Ubuntu apt list.

### Prerequisite installation and administrator access

`make install-tools` installs missing prerequisites with pacman on Arch.
Elsewhere it discovers Homebrew on PATH or in its standard locations and loads
its environment. Repeated runs reuse installed tools.

Creating the default Homebrew prefix or installing native system packages may
require administrator access. The scripts use cached/passwordless sudo when
available, otherwise prompt through sudo if stdin is a terminal. Logging output
through `tee` does not suppress that prompt. Neither the scripts nor this
repository store your sudo password.

Without a terminal, or with `CI`/`NONINTERACTIVE` set to a nonempty value, the
scripts do not prompt: provision the required tools, arrange appropriate
passwordless permissions, or authenticate and retry in the same terminal:

```shell
sudo -v
make install-tools
```

An installer or logging failure stops Make before initialization/apply proceeds.
Installer stdout and stderr are saved in `~/.local/state/dotfiles/install.log`.

Optional bundles use Chezmoi `run_onchange`: relevant manifest edits, profile
changes, and minimal-mode changes trigger installation; unchanged applies do
not check for packages removed by hand. The repaired Linux bundle hook reruns
on the next `make apply` because its rendered contents changed; resetting
Chezmoi state is not necessary. To intentionally change saved deployment
options, use `ASK=1 make reinit` followed by `make apply`.

### What carries over to Fish?

| Feature | Fish support / migration |
| --- | --- |
| Git/SSH/rclone, Kitty and desktop configs, encrypted secrets | Unchanged; these are not Zsh programs |
| Executable Bash/POSIX/Expect/Python scripts | Keep their interpreters; invoke them normally rather than sourcing them |
| PATH, editor, locale, Go/Rust, Agency/CDE/depot_tools | Native Fish environment setup; PATH additions are deduplicated and not written as universal variables |
| Autosuggestions, highlighting, completion and history | Built into Fish; `prevd`/`nextd` replace directory-history navigation |
| Prompt | Shared Starship configuration, native initialization in each shell |
| direnv, fnm, pyenv, fzf, pipx and VS Code hooks | Native Fish hooks when the tools are installed; fzf 0.48+ uses `fzf --fish`, with older key-binding-file fallback |
| Zsh autoenv | Fish uses direnv instead; migrate `.autoenv.zsh` to Bash-compatible `.envrc`, review it, then run `direnv allow`. Enter/leave logic is not mechanically interchangeable |
| NVM | Fish uses fnm instead. Install the required Node versions with fnm and preserve project `.nvmrc`/`.node-version` files; `nvm.sh` is not sourced |
| Git aliases, forgit, Kitty shortcuts, extract, wd | Fish aliases/functions; forgit aliases such as `ga`/`gd` retain precedence over plain Git aliases |
| Last working directory | Restored when an interactive Fish starts in `$HOME`; state is stored under `$XDG_STATE_HOME/dotfiles` (default `~/.local/state/dotfiles`) |
| Microsoft BitBake/RM/ADO and Amazon Brazil/SAM/Odin/Midway helpers | Work profile or Amazon email, plus OS filtering; shell-changing behavior uses Fish functions, command-only forgit/RM/ADO logic uses explicit Bash runners |

Fish cannot source Zsh plugins or Bash startup scripts. Optional Fish hooks
run only for interactive sessions. Export tool overrides for command-only
helpers (for example `set -gx FORGIT_COPY_CMD wl-copy` or `set -gx LOG_FILE ...`)
so their Bash subprocesses inherit them. The repository's common Git aliases
and custom helper commands are supplied; the entire OMZ alias namespace is not
replicated. Git-extras and Homebrew commands remain ordinary executables.

The legacy `ado-generate-pat` and `ado-push-pat` commands have been removed.
`ado-push`, `ado-pull`, and `ado-fetch` remain and use Git's configured credential
helper; see `make work-auth` below.
Credentials must remain outside the repository.

Both shells load only `VAULT_ADDR` and `VAULT_CACERT` from
`~/.config/dotfiles/vault.env`, if present. See `vault.env.example` for the
literal `KEY=value` format; the file is not executed. `git-backup` needs
`DOTFILES_GIT_BACKUP_HOST` in the environment or `~/.config/dotfiles/local.env`.
Set that to an SSH hostname, not a URL. It opens a checklist with nothing
selected (`x` toggles a repository, `ctrl+a` toggles all or none), then asks for
each selected repository's destination. Repositories that use Git LFS also upload
their LFS objects, which needs `git-lfs`. The work-only `pymctp-analyze` uses
`pymctp` on PATH or the executable at `DOTFILES_PYMCTP_BIN`.
`git-gen-commit` drafts commit messages with locally installed Ollama models;
it does not install Ollama, download models, or commit without confirmation.

Some company helpers require tools not included here. In particular, CDD's
`dev-tool` is missing from this repository: set `DEV_TOOL_BIN` to an installed
executable before using `cdd_*`. Midway needs the existing Amazon Alfred workflow.
Fish's `git-package` is a function so its final `cd` affects the current shell.
Fish Perl paths use `$HOME/perl5` instead of the legacy hardcoded macOS home.
`bbdbgrefresh` retains the existing build layout; it does not discover newer
Yocto package layouts automatically.

### Changing the login shell

Deployment **does not** change your account's login shell or `/etc/shells`.
After applying, the post-install message prints the installed shell path and
manual switching command when needed. Check that the resolved path appears in
`/etc/shells`; ask your administrator to register it if necessary, then run:

```shell
chsh -s /absolute/path/to/fish
```

Start a new login session afterward. Kitty currently follows your account's
default shell, so deploying Fish files alone does not make Kitty start Fish.
You can run `fish` explicitly to try it without changing your login shell.

### Validation

With `chezmoi`, `age` 1.3+, Git, OpenSSH, `fish`, `zsh`, and Python 3 installed, run `make test` (or
`CHEZMOI=/path/to/chezmoi make test`). The tests use temporary homes/configuration
and fake company commands: they do not install packages, download externals,
decrypt real secrets, or change account settings. The matrix renders macOS/Ubuntu/Arch
and CachyOS targets, and covers fake sudo/installer failures and terminal handling.
ShellCheck and manifest-only Ruby checks run when their interpreters are available
(override with `SHELLCHECK=...` and `RUBY=...`). Actual interactive validation on
each OS remains necessary before claiming live platform/service compatibility.
Run `make check-packages` separately to check public manifest entries against
the vendor registries. It needs network access and skips the private Amazon bundle.

### Rerunning Initialization

Reinitialize to change saved profile choices. Existing pre-profile configs
migrate on the first wrapper command, without prompts, with a private
`.pre-v2.*` backup next to the config.

```shell
ASK=1 make reinit
```

### Make Goals

The included makefile is a thin wrapper around Chezmoi commands. Here is a brief breakdown of each supported goal:

* `init` -> `chezmoi init`
* `apply` -> applies public files, encrypted files, then hooks. In a Terminal,
  public conflicts offer `[d]iff`, `[o]verwrite`, `[O]verwrite all`, `[s]kip`,
  `[S]kip all`, and `[q]uit`. Overwrite backs up the file; quit stops before
  applying anything. Deliberate skips are summarized and do not block hooks.
  Unresolved conflicts block hooks; encrypted conflicts are name-only and never prompt.
* `status` / `diff` -> changes, with unlocked secrets shown by name/status only
* `status-secrets` -> compatibility alias for `status`
* `verify` -> `chezmoi verify`
* `help` -> list the available goals and variables

Run `make help` for the full list including supported variables.

Before overwriting an existing file that Chezmoi has never recorded, apply
backs it up to `~/.local/state/dotfiles/backup/<timestamp>/`, preserving its
mode or symlink. Exact externals may prune obsolete directories after backing
up unrecorded or locally edited files (up to 4,096 entries and 64 MiB per subtree). Other
directory removals or replacements are skipped with a message; unrelated files
still apply.

### Neovim and tmux

On a build host that needs to keep its own shell, Git, SSH and credentials,
clone the repo, then run `make editor DRYRUN=true` to preview and `make editor`
to install just the editor profile. It prints the package command if tools are
missing; it never installs packages or needs age. It keeps its own state in
`~/.local/state/dotfiles-editor` and stops rather than overwriting local editor
files. If an older install of the full dotfiles is present, it refuses unless you
add `EDITOR_ALONGSIDE=1`. **Do not run `make unlock` on an editor-only host.** It also adds
`~/scripts/vim`, which opens Neovim without changing the shell configuration. Start with `tmux`,
then type `nvim`. With the full dotfiles, `vim` and `$EDITOR` use Neovim when
it is installed.

The first Neovim launch needs network access for the locked plugins and
Tree-sitter parsers. Use Neovim 0.13 or later and tmux 3.4 or later. If Debian's
packages are older, use the upstream Neovim and Tree-sitter CLI releases and
install chezmoi from its upstream release. For C/C++ navigation, use Apple
`clangd` from the Command Line Tools on macOS, `apt install clangd` on
Debian/Ubuntu, or `pacman -S clang` on Arch. Without `clangd`, text search
still works.
`make nvim-update` tests plugin updates in isolation before writing the seed
lock for review. Neovim keeps its writable copy outside the deployed config.
Startup uses installed plugins without updating them. When a new seed is
available, run `:PluginSync` (requires Python 3), then restart Neovim. Sync
checks every pin before changing checkouts and rebuilds installed parsers.
If interrupted, rerun `:PluginSync`. If it reports a Git `index.lock`,
check that no Git process is using that path before removing the lock.

| Key | Action |
| --- | --- |
| `Space Space` / `Space e` | Find workspace files / toggle the file tree |
| `Space /` | Search text in the workspace |
| `Space s r` / `Space s k` | Search text in the current recipe / the unpacked kernel |
| `Space f p` / `Space s p` / `Space f P` | Every recipe's patched source: find a file / search text / browse the tree |
| `Space ,` / `Ctrl-o` / `Ctrl-i` | Switch between open files / go back / go forward |
| `Space s J` | Search and replace across files |
| `gd` / `gr` / `Space c r` | Definition / references / rename |
| `gd` on a device tree `compatible` string | Open the kernel driver that matches it |
| `gf` / `Space s b` | Follow an include or class / find BitBake appends |
| `Space n` / `Space u n` | Show past notifications / hide the ones on screen |
| `:YoctoIndex` / `:YoctoIndex!` | Index the current recipe or kernel, then restart its clangd / choose a kernel checkout's build again |
| `Space u f` | Toggle format on save (off initially) |
| `Space u a` / `Alt-;` / `Alt-l` | Cycle Copilot mode / request or cycle a suggestion / accept |
| `y` / `Ctrl-h/j/k/l` | Yank to your local terminal clipboard over SSH / move across splits and panes |
| `Ctrl-b` then `\|`, `-`, or `Ctrl-l` | Split side by side, split top and bottom, or clear the shell |

Copilot starts in manual mode; use `:Copilot auth` only when you want to sign
in. Inline suggestions are limited to projects. Yocto `tmp/work` and
`tmp/work-shared` buffers are read-only and reject
workspace edits. Use a `devtool` checkout to edit. If needed, set
`vim.g.yocto_clangd_jobs` (default `4`) or `vim.g.yocto_clangd_nice` (default
`10`) in Neovim before opening source files.

#### Sourcegraph search

Run `:SourcegraphLogin` with your instance URL (for example,
`https://sourcegraph.example.com`) and an access token. Neovim verifies the
token before saving it to `~/.config/sourcegraph/editor.json` (mode `0600`,
not managed by chezmoi). For a private CA, add a `ca` field with its absolute
PEM path to the JSON file. Use `:SourcegraphContext` to choose a context
(default: global).

`Space s X` searches for the word or selection literally. `Space s Q` edits
the full query. `:SourcegraphCancel` stops an in-flight search. In results,
`Enter` opens the exact revision read-only, `Ctrl-l` opens a matching local
file if found, `Ctrl-o` opens the web page (copies its URL over SSH), and
`Ctrl-q` sends file results to quickfix.

### Helper Scripts

* `scripts/chez.sh`: Wrapper for `init`, `apply`, `diff`, `status`, `verify`,
  `managed`, `cat`, and `add`. Use raw Chezmoi for other commands.

### clangd for Yocto builds

Point `yocto-clangd` at an existing build (a directory with `conf` and `tmp`):

```sh
yocto-clangd index ~/openbmc/build/qemuarm64 --recipe bmcweb
yocto-clangd index ~/openbmc/build/qemuarm64 --kernel
yocto-clangd status ~/openbmc/build/qemuarm64
yocto-clangd resolve --json path/to/file.cpp
```

Repeat `--recipe` to index several recipes at once, or use `--all` for all
available target userspace recipes. Selected recipes replace their prior
entries without discarding other recipes. For duplicate source files the first
valid entry wins, ordered by recipe name, then database path, then entry order.
For each target, the index uses the devtool `oe-workdir` when present or the
most recently configured work directory. `resolve` reports staleness for the
open file's recipe; its `index_command` also refreshes any other stale recipes.
Kernel commands are generated separately. When updates have left several object
directories, `--kernel` uses the one that matches the kernel source's version,
then the newest; pass an object directory as BUILD to choose another. A kernel
`devtool` checkout has its own index, taken from the build that matches it.

A kernel checkout outside a build has no compile settings of its own. Add
`--source CHECKOUT` to `--kernel` to index it with the settings of a build of
the same kernel (`VERSION.PATCHLEVEL`). In Neovim, `:YoctoIndex` does this for a
checkout in a directory above which `build/MACHINE` exists, and asks when several
builds fit; `:YoctoIndex!` asks again. Nothing is written to the checkout. A
checkout with its own `compile_commands.json` is left alone.

`yocto-clangd sources BUILD` publishes a directory with one link per recipe to
its patched source, leaving out build output, and prints its path. The
`Space f p`, `Space s p` and `Space f P` keys use it. A `devtool` checkout
replaces the build's copy. Recipes restored from shared state have no source;
unpack and patch every recipe, without building, with
`bitbake IMAGE --runall=patch`. Toolchain sources and duplicate kernel headers
and U-Boot copies are left out.

The tool never runs BitBake or a compiler and writes only to its own cache
under `${XDG_CACHE_HOME:-~/.cache}/yocto-clangd`. Re-index after a build or
devtool change; publishing carries over clangd shards except for new, removed
or changed compile commands. clangd validates its own shard format. For manual
clangd use, take `--compile-commands-dir` from `database_dir` and
`--query-driver` from the comma-joined exact paths in `query_drivers`. Keep
an empty `.lease-<pid>` in that directory while your client uses it, where
`<pid>` is that client's process ID. Known compiler wrappers (`ccache`,
`icecc`, and `distcc`) are bypassed, not passed to clangd. Use only
trusted builds: clangd can execute those compiler paths, and `--kernel` runs
the build's own kernel generator. Start with selected recipes and a small
clangd job count.

The cache drops blanket `-Werror` so Clang-only warnings remain warnings.
Explicit `-Werror=…` rules and actual compiler errors still appear.

Exit codes: `0` success (including `resolve` for ordinary files), `1` no
usable requested index or an operational error, `2` command-line usage error,
and `130` interrupted. Rejected commands are reported without hiding usable
entries. `status` and `resolve` never rebuild a cache.

### macOS workspace

`mac-workspace` creates or adopts a case-sensitive, encrypted APFS volume in
the startup disk's container and keeps its passphrase in the System keychain.
It can also configure a root shortcut such as `/work` and maintain a
`/home/$USER` link. `make apply` only installs the script; it does not run setup.

On a fresh Mac, download the script to a file, inspect it, and run it as your
normal user. No Homebrew is required:

```shell
curl -fL -o mac-workspace https://raw.githubusercontent.com/jls5177/dotfiles/chezmoi/home/scripts/executable_mac-workspace
/bin/bash ./mac-workspace setup --link work --home --dry-run
/bin/bash ./mac-workspace setup --link work --home
```

- `mac-workspace status` (also the default) checks configuration without sudo.
- `mac-workspace setup [--name workspace] [--link work] [--home] [--quota 50g] [--dry-run]`
  creates or adopts the volume. The shortcuts are optional; quota is for new
  volumes only. Reboot after synthetic mappings change.
- `mac-workspace encrypt VOLUME` starts encryption of an existing volume.
  Check `diskutil apfs list` for progress.
- `mac-workspace passphrase VOLUME` prints the secret. To back it up in a
  password manager, run this privately from Terminal in a desktop session and
  choose **Allow**, not **Always Allow**, or use Keychain Access.
- `mac-workspace uninstall [--dry-run]` removes unchanged settings it added,
  without deleting volumes or keychain entries.

Each privileged command invokes `sudo` at most once. `status` and dry runs
never invoke it. Set `SUDO_ASKPASS` to use an askpass helper without a terminal.
The macOS Keychain **Allow** prompt is separate from sudo authentication.

`--home` uses a local Open Directory record to override the stock `/home`
automount, without editing `/etc/auto_master`. Updates that reset that file
do not remove the record. Setup ensures a synthetic `/home` mapping for future
boots; if autofs is busy, reboot and rerun setup to finish.

Completed UUID items trust only macOS's two volume agents for automatic
unlock. Setup does not read back a UUID item created by `mac-workspace`.
Adopting an existing volume requires verifying its passphrase the first time;
if macOS denies access, retry from Terminal on the desktop and choose **Allow**.
On subsequent setup runs, a matching saved adoption record lets setup check
the UUID item's attributes and access controls without rechecking the passphrase.
To view the saved passphrase, run `mac-workspace passphrase VOLUME` from Terminal.

After an interruption, keep the UUID item and any `mac-workspace.pending.NAME`
or `mac-workspace.pending-encrypt.UUID` item. **Local users can read a pending
item** until you rerun the original command and it finishes. `status` flags
pending items as incomplete. If an item is missing or the passphrase is wrong,
recover it with Keychain Access; do not delete or recreate the volume to fix a
keychain error. Synthetic mapping backups are saved alongside
`/etc/synthetic.conf`.

If `status` warns that a legacy keychain item trusts `security` or any
application, first back up the passphrase with `mac-workspace passphrase VOLUME`.
In **Keychain Access > System > the volume's item > Access Control**, remove
`security` from the trusted list. If all applications are allowed, switch to
prompting for access and keep the macOS volume agents trusted. `mac-workspace`
may prompt for access afterwards.

### Managing secrets

`make unlock` verifies and caches the identity in
`~/.config/chezmoi/age-identity.txt` (0600), then applies skipped files and
hooks. It asks for the age passphrase once per machine or key rotation.
`make lock` removes the cached key, not any secrets already deployed. Keep the
machine and its backups protected. A cached key for an old recipient counts
as locked. The encrypted `rclone.conf` seeds a missing file only; existing
files and refreshed tokens are left alone. Raw `chezmoi` using the generated config
(`--config ~/.config/chezmoi/jls5177-default/chezmoi.yaml`) fails rather than
prompting when an encrypted file needs a missing identity.
Raw `chezmoi diff` excludes encrypted files by default; do not override its
exclusions. Use `make diff` to see encrypted changes by name.

```shell
# Add/update an encrypted secret without unlocking:
make save-secret FILE=~/.config/dotfiles/vault.env
# Refresh the seed without overwriting a running rclone configuration:
make save-secret FILE=~/.config/rclone/rclone.conf

# explicitly print target contents (including plaintext if unlocked)
make cat TARGET=.config/dotfiles/vault.env
```

Run `make rekey` in a Terminal to rotate to an age post-quantum identity. It
asks for a new passphrase, verifies every replacement before publishing, and
updates the local cache. It normally reads the current encrypted sources; if
the old identity is unavailable it uses the deployed files instead. Select
specific replacements from deployed files with
`make rekey REKEY_FILES='.config/rclone/rclone.conf'`; for whitespace in paths,
pass quoted paths directly to `bash scripts/secrets.sh rekey`. Do not run
concurrent apply, Git operations, or file edits during rotation. Review and
commit the new ciphertexts, recipients file, and key bundle together. Rotating
age does not revoke credentials or remove the old ciphertext from Git history.
Plaintext rotation staging stays under `~/.config/chezmoi`. Before publication,
stale staging is removed automatically. If publication started or rollback
failed, `make unlock`, `make rekey`, and `make lock` stop and identify the
recovery directories. Keep both directories until you have restored or
completed and verified the set. The repository staging directory's `paths`
file maps the numbered backups to source paths in NUL-delimited order.

For future secret-dependent templates and scripts, use
`eq (includeTemplate "unlocked" .) "true"` as a render-time guard. The wrapper
sets this only after checking the cached recipient. For
`run_onchange`, put the guarded body inside the template condition; unlocking
then changes its hash and runs the body.

### SSH

`make apply` ensures `Include ~/.ssh/config.d/*.conf` appears once before any
`Host` or `Match` stanza. It creates a missing config at mode 0600, backs up
an existing config once as `config.pre-dotfiles` before changing it, and
leaves tools' marked blocks in place. Symlinked config paths are refused.
Chezmoi manages only its shards in `config.d/`; keep your own files there or
in the main config. On macOS, explicit `KexAlgorithms` in the main config
takes precedence over the optional dotfiles preference.

Run `make ssh-keys` in a Terminal. It never replaces existing keys and creates
Ed25519 and, on supported OpenSSH versions, an ML-DSA/Ed25519 hybrid key. Empty
passphrases are accepted by `ssh-keygen`. Register only the Ed25519 public key
with GitHub/GitLab. Test replacement login before retiring old shared keys.

### Profiles and Azure DevOps authentication

Set `DOTFILES_WORK=1` or `0` on first setup or `make reinit`. `ASK=1` prompts
for name, personal email, and work settings. Git uses personal email by
default, work email if any remote matches Azure DevOps, and respects a
per-repository `user.email`. GitHub and Gist use `gh` when available.

Unlock first, then provide a private `~/.config/dotfiles/vault.env` and CA
file (see `vault.env.example`). If the helper is missing, `make work-auth`
installs it with the lab tools sync script named by `LABTOOLS_SYNC_URL`,
trusting only your CA file for that download. It then requests
a test credential without printing it. The helper keeps its own Vault sign-in;
if the test fails, run the `git-credential-azdo vault-login` command it prints. Run `make apply` after success to enable
the helper; without the marker Git uses its default helpers. Remove
`~/.config/dotfiles/work-auth.ready` and apply to disable the integration.
