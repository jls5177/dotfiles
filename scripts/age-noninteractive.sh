#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=scripts/lib/age_cache.sh
source "$(dirname "$0")/lib/age_cache.sh"

for arg in "$@"; do
  case "$arg" in
    -d|--decrypt)
      if ! age::valid_identity "$HOME/.config/chezmoi/age-identity.txt"; then
        printf 'dotfiles: cached age identity unavailable; run make unlock.\n' >&2
        exit 1
      fi
      break ;;
  esac
done
exec age "$@"
