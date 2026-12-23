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
command -v mise >/dev/null || die 'Install mise with your package manager, then rerun make work-auth.'
if ! type -P git-credential-azdo >/dev/null; then
  [[ -n "${AZDO_MISE_TOOL:-}" && "$AZDO_MISE_TOOL" != -* ]] || die 'Set AZDO_MISE_TOOL in vault.env to the private mise tool spec.'
  export GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND='ssh -o BatchMode=yes'
  mise --yes install "$AZDO_MISE_TOOL" </dev/null >/dev/null 2>&1 ||
    die 'mise could not install the private helper; check your mise configuration and repository access.'
  helper=$(mise which --tool "$AZDO_MISE_TOOL" git-credential-azdo 2>/dev/null) &&
    [[ "$helper" == /* && -x "$helper" ]] || die 'mise did not locate git-credential-azdo.'
  mkdir -p "$HOME/.local/bin"
  ln -s "$helper" "$HOME/.local/bin/git-credential-azdo" ||
    die 'Could not link the helper into ~/.local/bin; check for an existing file.'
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
