#!/usr/bin/env bash

# enable unofficial bash strict mode
set -euo pipefail
IFS=$'\n\t'

SRC_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")"/.. && pwd -P)
SCRIPTS_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=scripts/lib/init.sh
source "${SCRIPTS_ROOT}/lib/init.sh"
trap - ERR

# Make sure common user bin directories are on the path
export PATH="$HOME/bin:$HOME/.local/bin:$SRC_ROOT/bin:$PATH"
util::setup_brew

# Single environment: secrets are encrypted in-repo with age (see home/key.txt.age)
export SRC_DIR="${SRC_DIR:-$SRC_ROOT}"
export CFG_FILE="${CFG_FILE:-$HOME/.config/chezmoi/jls5177-default/chezmoi.yaml}"

# shellcheck source=scripts/lib/run_chezmoi.sh
. "${SCRIPTS_ROOT}/lib/run_chezmoi.sh" "$@"
