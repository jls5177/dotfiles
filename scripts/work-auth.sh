#!/usr/bin/env bash
set -euo pipefail
umask 077

root=$(cd "$(dirname "$0")/.." && pwd -P)
# shellcheck source=scripts/lib/age_cache.sh
source "$root/scripts/lib/age_cache.sh"
# shellcheck source=home/scripts/executable_git-credential-azdo-lab
source "$root/home/scripts/executable_git-credential-azdo-lab"

if [[ "${DRYRUN:-false}" == true ]]; then
  printf 'DRYRUN work-auth (no changes)\n'
  exit
fi

age::valid_identity "$HOME/.config/chezmoi/age-identity.txt" || die 'Unlock secrets first: make unlock.'
load_vault_env
[[ -f "$VAULT_CACERT" && -r "$VAULT_CACERT" ]] || die 'Install the CA named by VAULT_CACERT and rerun make work-auth.'

credential_path
if ! type -P git-credential-azdo >/dev/null; then
  [[ "${LABTOOLS_SYNC_URL:-}" =~ ^https://[^[:space:]]+$ ]] || die 'Set LABTOOLS_SYNC_URL in vault.env to the lab tools sync script.'
  for tool in curl openssl mise uv; do
    command -v "$tool" >/dev/null || die "Install $tool (make apply installs it for the work profile), then rerun make work-auth."
  done
  sync=$(mktemp "${TMPDIR:-/tmp}/labtools-sync.XXXXXX")
  trap 'rm -f "$sync"' EXIT
  curl -fsS --proto '=https' --connect-timeout 10 --cacert "$VAULT_CACERT" -o "$sync" "$LABTOOLS_SYNC_URL" ||
    die 'Could not download the lab tools sync script; check that the lab is reachable.'
  LABTOOLS_CA="$VAULT_CACERT" sh "$sync" </dev/null || die 'The lab tools sync failed; fix the reported problem and rerun make work-auth.'
  type -P git-credential-azdo >/dev/null || die 'The lab tools sync did not install git-credential-azdo.'
fi

command -v vault >/dev/null || die 'Install the Vault CLI, then rerun make work-auth.'
vault token lookup </dev/null >/dev/null 2>&1 || die 'Vault login is not valid; run vault login in your Terminal, then rerun make work-auth.'
[[ -n "${AZDO_TEST_PATH:-}" && "$AZDO_TEST_PATH" != *$'\r'* ]] ||
  die 'Set AZDO_TEST_PATH in vault.env to a dev.azure.com repository path.'
if ! printf 'protocol=https\nhost=dev.azure.com\npath=%s\n\n' "$AZDO_TEST_PATH" |
    GIT_TERMINAL_PROMPT=0 bash "$root/home/scripts/executable_git-credential-azdo-lab" get 2>/dev/null |
    awk '/^password=./ { found = 1 } END { exit !found }'; then
  die 'The helper did not return a credential; check Vault access for AZDO_TEST_PATH and retry.'
fi

mkdir -p "$HOME/.config/dotfiles"
touch "$HOME/.config/dotfiles/work-auth.ready"
printf 'dotfiles: Azure DevOps helper verified; run make apply to enable it for the work profile.\n'
