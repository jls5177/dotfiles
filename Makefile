LOGFILE?=$(HOME)/.local/state/dotfiles/install.log

ifneq ($(strip $(DOTFILES_SHELL)),)
ifneq ($(DOTFILES_SHELL),zsh)
ifneq ($(DOTFILES_SHELL),fish)
$(error DOTFILES_SHELL must be zsh or fish)
endif
endif
endif

# Setup directory helper variables
export SOURCE_DIR  := $(CURDIR)
export SCRIPTS_DIR := $(CURDIR)/scripts

# Setup logging helpers
export LOGGER      := $(SCRIPTS_DIR)/make_rules/log_status.sh
LOG_STATUS = "${LOGGER}" status
LOG_INFO = "${LOGGER}" info
LOG_DEBUG = "${LOGGER}" debug

# Set default goal to "apply"
default: apply

.PHONY: help
help:
	@echo "Personal dotfiles (chezmoi). Usage: make [VAR=value] <goal>"
	@echo ""
	@echo "Goals:"
	@echo "  apply        Apply the chezmoi state to \$$HOME (default goal)"
	@echo "  status       Show pending changes (unlocked secrets by name only)"
	@echo "  diff         Show pending diffs (unlocked secrets by name only)"
	@echo "  cat          Show target contents: make cat TARGET=.zshrc"
	@echo "  verify       Verify the destination matches the chezmoi state"
	@echo "  editor       Install only Neovim, tmux and editor helpers"
	@echo "  nvim-update  Update and test the Neovim plugin lock in isolation"
	@echo "  init         Initialize the chezmoi state/config"
	@echo "  reinit       Re-run initialization, recreating the config"
	@echo "  unlock       Unlock and apply secrets (age passphrase once)"
	@echo "  lock         Remove the cached age identity"
	@echo "  rekey        Rotate to PQ age (optional REKEY_FILES='.path ...')"
	@echo "  save-secret  Save a local file encrypted: make save-secret FILE=..."
	@echo "  ssh-keys     Generate missing per-machine SSH keys"
	@echo "  work-auth    Test and enable Azure DevOps credentials"
	@echo "  install-tools  Install required tools for the current platform"
	@echo "  mas          Install macOS App Store apps after signing in"
	@echo "  test         Validate isolated shell deployment and helper behavior"
	@echo "  check-packages  Check package manifests using public registries"
	@echo "  help         Show this help"
	@echo ""
	@echo "Variables:"
	@echo "  ASK=1        Prompt for all config values during (re)init"
	@echo "  DOTFILES_SHELL=zsh|fish  Select shell during (re)init (default: zsh)"
	@echo "  DOTFILES_MINIMAL=1  Skip optional packages during initialization"
	@echo "  DOTFILES_WORK=1|0  Enable or disable the work profile during (re)init"
	@echo "  DRYRUN=true  Preview wrapper operations without changing files"
	@echo "  VERBOSE=1|2  Enable installer logs (chezmoi debug/verbose is disabled)"
	@echo "  CFG_FILE=... Override the chezmoi config path"

## Allows the caller to move the destination folder (mostly for testing)
# export DST_DIR?=$(HOME)/test_home

export CFG_FILE?=$(HOME)/.config/chezmoi/jls5177-default/chezmoi.yaml
export TARGET FILE

export DRYRUN?=false

.PHONY: install-tools
install-tools:
	@$(LOG_STATUS) "Installing required tools.."
	@umask 022; mkdir -p "$(dir $(LOGFILE))"
	@bash -o pipefail -c 'bash ./scripts/install_tools.sh 2>&1 | tee -a "$$1"' -- "$(LOGFILE)"

.PHONY: start-deps
start-deps:
	@$(LOG_STATUS) "Ensuring dependencies.."

.PHONY: ensure-deps
ifneq ($(DRYRUN),true)
ensure-deps: | start-deps install-tools
endif

.PHONY: test
test:
	@python3 tests/test_secrets.py
	@python3 tests/test_profiles.py
	@python3 tests/test_shells.py
	@python3 tests/test_packages.py
	@python3 tests/test_mac_workspace.py
	@python3 tests/test_nvim.py

.PHONY: editor nvim-update
editor:
	@python3 scripts/editor.py

nvim-update:
	@python3 scripts/nvim_update.py

.PHONY: check-packages mas
check-packages:
	@python3 tests/check_packages.py

mas:
	@test "$$(uname -s)" = Darwin || { echo 'Mac App Store apps require macOS.' >&2; exit 1; }
	@brew bundle install --jobs 1 --file home/Brewfile-mas

.PHONY: init
init: | ensure-deps
	@$(LOG_STATUS) "initializing Chezmoi state"
	@$(SCRIPTS_DIR)/chez.sh init

.PHONY: reinit
reinit: | ensure-deps
	@$(LOG_STATUS) "reinitializing Chezmoi state"
	@$(SCRIPTS_DIR)/chez.sh init

.PHONY: apply
apply: | ensure-deps
	@$(LOG_STATUS) "Applying chezmoi.."
	@$(SCRIPTS_DIR)/chez.sh apply

.PHONY: status
status:
	@$(LOG_STATUS) "fetching Chezmoi status"
	@$(SCRIPTS_DIR)/chez.sh status --exclude externals

.PHONY: status-secrets
status-secrets: status

.PHONY: diff cat unlock lock rekey save-secret ssh-keys work-auth
diff:
	@$(SCRIPTS_DIR)/chez.sh diff --exclude externals

cat:
	@test -n "$$TARGET" || { echo 'Usage: make cat TARGET=.zshrc' >&2; exit 1; }
	@$(SCRIPTS_DIR)/chez.sh cat "$$TARGET"

unlock lock:
	@bash "$(SCRIPTS_DIR)/secrets.sh" "$@"

rekey:
	@bash "$(SCRIPTS_DIR)/secrets.sh" rekey $(REKEY_FILES)

save-secret:
	@$(SCRIPTS_DIR)/chez.sh save-secret "$$FILE"

ssh-keys:
	@bash "$(SCRIPTS_DIR)/ssh-keys.sh"

work-auth:
	@bash "$(SCRIPTS_DIR)/work-auth.sh"

.PHONY: verify
verify:
	@$(LOG_STATUS) "verifying Chezmoi state"
	@$(SCRIPTS_DIR)/chez.sh verify --exclude externals

.PHONY: post-chezmoi
post-chezmoi:
	@$(LOG_STATUS) "Starting post-apply actions"
	@$(LOG_STATUS) "Post-apply setup complete"
