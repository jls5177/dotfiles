() {
  local assignment
  source "$HOME/.config/shell/env-data.bash"
  while IFS= read -r assignment; do
    export "$assignment"
  done < <(dotfiles_env_data "$HOME/.config/dotfiles/vault.env" VAULT_ADDR VAULT_CACERT)
}
