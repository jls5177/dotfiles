#!/usr/bin/env bash

age::valid_identity() {
  [[ -f "$1" && ! -L "$1" ]] && LC_ALL=C awk '
    /^#|^[[:space:]]*$/ { next }
    /^AGE-SECRET-KEY-(PQ-)?1[0-9A-Z]+$/ { keys++; next }
    { bad = 1 }
    END { exit (keys != 1 || bad) }
  ' "$1"
}

age::require_version() {
  local version hint
  version=$(age --version 2>/dev/null) || version=
  if [[ "$version" =~ ^v?([0-9]+)\.([0-9]+)(\.|$) ]] &&
    (( BASH_REMATCH[1] > 1 || (BASH_REMATCH[1] == 1 && BASH_REMATCH[2] >= 3) )); then
    return 0
  fi
  case "$(uname -s)" in
    Darwin) hint='Run brew install age or brew upgrade age.' ;;
    Linux)
      if command -v pacman >/dev/null 2>&1; then
        hint='Upgrade your Arch system with pacman -Syu age.'
      else
        hint='Install a current age release (https://github.com/FiloSottile/age/releases) or brew upgrade age.'
      fi ;;
    *) hint='Install a current age release from https://github.com/FiloSottile/age/releases.' ;;
  esac
  printf 'dotfiles: age >= 1.3 is required (found %s). %s\n' "${version:-none}" "$hint" >&2
  return 1
}

age::sources() {
  find "$1" -type d -name '.rekey.*' -prune -o -type f \
    \( -name 'encrypted_*.age' -o -name 'create_encrypted_*.age' -o -name 'modify_encrypted_*.age' \) -print0
}

age::is_source() {
  case "${1##*/}" in
    encrypted_*.age|create_encrypted_*.age|modify_encrypted_*.age) return 0 ;;
    *) return 1 ;;
  esac
}

age::cached() {
  local recipient
  age::valid_identity "$1" || return 1
  recipient=$(age-keygen -y "$1" 2>/dev/null) || return 1
  [[ -n "$recipient" ]] && grep -Fqx -- "$recipient" "$2"
}

age::private_dir() {
  local candidate i=0
  while (( i < 20 )); do
    candidate="$1/.$2.$$.$RANDOM"
    if mkdir -m 700 "$candidate" 2>/dev/null; then
      printf '%s\n' "$candidate"
      return
    fi
    i=$((i + 1))
  done
  return 1
}
