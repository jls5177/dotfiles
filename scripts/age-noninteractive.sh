#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=scripts/lib/age_cache.sh
root=$(cd "$(dirname "$0")/.." && pwd -P)
source "$root/scripts/lib/age_cache.sh"

for arg in "$@"; do
  case "$arg" in
    -d|--decrypt)
      if ! age::cached "$HOME/.config/chezmoi/age-identity.txt" "$root/home/age-recipients.txt"; then
        printf 'dotfiles: cached age identity unavailable; run make unlock.\n' >&2
        exit 1
      fi
      break ;;
  esac
done
exec age "$@"
