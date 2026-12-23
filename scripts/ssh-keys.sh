#!/usr/bin/env bash
set -euo pipefail
umask 077

die() { printf 'dotfiles: %s\n' "$*" >&2; exit 1; }
ssh_dir="${DST_DIR:-$HOME}/.ssh"
if [[ "${DRYRUN:-false}" == true ]]; then
  printf 'DRYRUN ssh-keys (no changes)\n'
  exit
fi
[[ ! -L "$ssh_dir" ]] || die 'Refusing a symlinked .ssh directory.'
mkdir -p "$ssh_dir"
chmod 700 "$ssh_dir"
lock="$ssh_dir/.keygen-lock"
mkdir "$lock" 2>/dev/null || die 'Another key operation is running; check before removing .keygen-lock.'
trap 'rm -f "$lock/key" "$lock/key.pub"; rmdir "$lock"' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
comment="$(id -un)@$(uname -n)"

generate() {
  local type="$1" key="$ssh_dir/$2"
  if [[ ! -e "$key" && ! -L "$key" && ! -e "$key.pub" && ! -L "$key.pub" ]]; then
    ( : </dev/tty ) 2>/dev/null || die 'Run make ssh-keys in a Terminal for the ssh-keygen passphrase prompt.'
    ssh-keygen -q -t "$type" -C "$comment" -f "$lock/key" </dev/tty
    ln "$lock/key.pub" "$key.pub" || die 'Public key appeared during generation; no existing file was overwritten.'
    if ! ln "$lock/key" "$key"; then
      rm -f "$key.pub"
      die 'Private key appeared during generation; no existing file was overwritten.'
    fi
    rm -f "$lock/key" "$lock/key.pub"
  fi
  if [[ -f "$key.pub" && ! -L "$key.pub" ]]; then
    printf '%s\n' "$3"
    cat "$key.pub"
  else
    printf 'dotfiles: no public key at %s.pub; existing files were not modified.\n' "$key" >&2
  fi
}

generate ed25519 id_ed25519 'Register with GitHub, GitLab, and SSH servers that accept Ed25519:'
supported=$(ssh-keygen -? 2>&1 || :)
if [[ "$supported" == *mldsa44-ed25519* ]]; then
  generate mldsa44-ed25519 id_mldsa44_ed25519 'Register only with SSH servers that accept ML-DSA/Ed25519 (not GitHub or GitLab):'
else
  printf 'dotfiles: ssh-keygen does not advertise mldsa44-ed25519; skipped.\n'
fi
