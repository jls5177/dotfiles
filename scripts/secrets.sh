#!/usr/bin/env bash
set -euo pipefail
umask 077

root=$(cd "$(dirname "$0")/.." && pwd -P)
source_dir="${SRC_DIR:-$root}/home"
cache_dir="$HOME/.config/chezmoi"
identity="$cache_dir/age-identity.txt"
destination="${DST_DIR:-$HOME}"
export PATH="$HOME/bin:$HOME/.local/bin:$PATH:/opt/homebrew/bin:/usr/local/bin"
# shellcheck source=scripts/lib/age_cache.sh
source "$root/scripts/lib/age_cache.sh"

die() { printf 'dotfiles: %s\n' "$*" >&2; exit 1; }

command="${1:-}"
[[ "$command" =~ ^(unlock|lock|rekey)$ ]] || die 'Usage: secrets.sh unlock|lock|rekey [destination paths ...]'
shift
[[ "$command" == rekey || $# -eq 0 ]] || die 'Only rekey accepts paths.'
if [[ "${DRYRUN:-false}" == true ]]; then
  printf 'DRYRUN %s (no changes)\n' "$command"
  exit
fi

if [[ "$command" != lock ]]; then
  age::require_version || exit 1
  [[ -f "$source_dir/key.txt.age" && -f "$source_dir/age-recipients.txt" ]] || die 'The source age key or recipients file is missing.'
fi

if [[ "$command" == lock && ! -d "$cache_dir" ]]; then
  printf 'dotfiles: already locked.\n'
  exit
fi
mkdir -p "$cache_dir"
lock="$cache_dir/.age-operation"
mkdir "$lock" 2>/dev/null || die 'An age operation is already running; check before removing .age-operation.'
scratch=
cache_stage=
cache_stage_dir=
rollback=()
backups=()
committed=false
cleanup() {
  local result=$? i failed=false
  trap '' HUP INT TERM
  if [[ "$committed" == false ]]; then
    for ((i=${#rollback[@]}-1; i>=0; i--)); do
      if ! mv -f "${backups[i]}" "${rollback[i]}"; then
        failed=true
      fi
    done
  fi
  if [[ "$failed" == true ]]; then
    printf 'dotfiles: rollback incomplete; recovery files retained in %s.\n' "$scratch" >&2
    # Recovery files are ciphertext only.
    [[ -z "$scratch" ]] || rm -rf "$scratch/plain"
    result=1
  else
    [[ -z "$scratch" ]] || rm -rf "$scratch"
  fi
  [[ -z "$cache_stage" ]] || rm -f "$cache_stage"
  [[ -z "$cache_stage_dir" ]] || rmdir "$cache_stage_dir"
  rmdir "$lock"
  exit "$result"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ "$command" == lock ]]; then
  rm -f "$identity"
  printf 'dotfiles: cached age identity removed.\n'
  exit
fi
[[ ! -d "$identity" && ! -L "$identity" ]] || die 'Cached identity must be a regular file, not a directory or symlink.'

cache_candidate() {
  local candidate i=0
  while (( i < 20 )); do
    candidate="$cache_dir/.age-identity.$$.$RANDOM"
    if (set -o noclobber; : > "$candidate") 2>/dev/null; then
      cache_stage="$candidate"
      return
    fi
    i=$((i + 1))
  done
  die 'Could not reserve a private identity file.'
}

matches_sources() {
  local key="$1" source
  age::valid_identity "$key" || return 1
  # The probe also checks the recipient on a source tree with no encrypted files.
  printf 'dotfiles identity check' |
    age -R "$source_dir/age-recipients.txt" 2>/dev/null |
    age -d -i "$key" >/dev/null 2>&1 || return 1
  age::sources "$source_dir" |
    while IFS= read -r -d '' source; do
      age -d -i "$key" "$source" >/dev/null 2>&1 || return 1
    done
}

tty_required() {
  if ! ( : </dev/tty ) 2>/dev/null; then
    die "Run make $command from a Terminal with a controlling TTY."
  fi
}

if [[ "$command" == unlock ]]; then
  if matches_sources "$identity"; then
    chmod 600 "$identity"
    printf 'dotfiles: age identity already unlocked.\n'
  else
    if [[ -e "$identity" ]]; then
      printf 'dotfiles: cached identity no longer matches this checkout; unlock the current key.\n' >&2
    fi
    tty_required
    cache_candidate
    age -d "$source_dir/key.txt.age" < /dev/tty > "$cache_stage" || die 'Could not unlock the age identity.'
    matches_sources "$cache_stage" || die 'The unlocked identity does not match every encrypted source.'
    mv -f "$cache_stage" "$identity"
  fi
  rmdir "$lock"
  trap - EXIT HUP INT TERM
  exec "$root/scripts/chez.sh" apply
fi

tty_required
scratch=$(age::private_dir "$source_dir" rekey) || die 'Could not create a private rotation directory.'
mkdir "$scratch/plain" "$scratch/new" "$scratch/old"
command -v age-keygen >/dev/null || die 'Install age-keygen from age 1.3 or later.'
age-keygen -pq -o "$scratch/plain/identity" 2>/dev/null || die 'Could not generate a post-quantum age identity.'
age-keygen -y -o "$scratch/new/recipients" "$scratch/plain/identity"
age -p -a -o "$scratch/new/key" "$scratch/plain/identity" < /dev/tty || die 'Could not protect the new identity.'

sources=()
targets=()
from_home=()
printf 'encryption: age\nage:\n  command: /bin/false\n' > "$scratch/map.yaml"
state_args=(--config "$scratch/map.yaml" --source "$source_dir" --destination "$destination"
            --persistent-state "$scratch/state" --cache "$scratch/cache" --no-tty)
age::sources "$source_dir" > "$scratch/sources"
while IFS= read -r -d '' source; do
  [[ "$source" != "$scratch/"* ]] || continue
  target=$(chezmoi "${state_args[@]}" target-path -- "$source") || die 'Could not find an encrypted target.'
  sources+=("$source")
  targets+=("$target")
done < "$scratch/sources"

for target in "$@"; do
  case "$target" in /*) ;; *) target="$destination/${target#./}" ;; esac
  found=false
  for ((i=0; i<${#sources[@]}; i++)); do
    if [[ "$target" == "${targets[i]}" ]]; then
      from_home[i]=true
      found=true
      break
    fi
  done
  [[ "$found" == true ]] || die "Not an encrypted destination: $target"
done

old_available=false
if age::valid_identity "$identity" &&
   printf 'dotfiles identity check' | age -R "$source_dir/age-recipients.txt" 2>/dev/null |
     age -d -i "$identity" >/dev/null 2>&1; then
  old_available=true
fi
n=${#sources[@]}
for ((i=0; i<n; i++)); do
  if [[ "$old_available" == true && "${from_home[i]:-false}" == false ]]; then
    age -d -i "$identity" "${sources[i]}" > "$scratch/plain/$i" || die "Old identity cannot decrypt ${sources[i]##*/}."
  else
    [[ -f "${targets[i]}" && ! -L "${targets[i]}" ]] || die "Missing regular destination: ${targets[i]}"
    cat "${targets[i]}" > "$scratch/plain/$i"
  fi
  age -a -R "$scratch/new/recipients" -o "$scratch/new/$i" "$scratch/plain/$i"
  if ! age -d -i "$scratch/plain/identity" "$scratch/new/$i" | cmp -s - "$scratch/plain/$i"; then
    die "Verification failed for ${sources[i]##*/}; nothing was replaced."
  fi
done
rm -f "$scratch/plain/"[0-9]*

sources+=("$source_dir/key.txt.age" "$source_dir/age-recipients.txt")
mv "$scratch/new/key" "$scratch/new/$n"
mv "$scratch/new/recipients" "$scratch/new/$((n + 1))"
for ((i=0; i<n+2; i++)); do
  cp -p "${sources[i]}" "$scratch/old/$i"
  # Replacement source files contain only ciphertext or a public recipient.
  chmod 644 "$scratch/new/$i"
done
cache_stage_dir=$(age::private_dir "$cache_dir" rekey-identity) || die 'Could not reserve a private identity directory.'
cache_stage="$cache_stage_dir/identity"
cat "$scratch/plain/identity" > "$cache_stage"
rm -rf "$scratch/plain"
for ((i=0; i<n+2; i++)); do
  rollback+=("${sources[i]}")
  backups+=("$scratch/old/$i")
  mv -f "$scratch/new/$i" "${sources[i]}"
done
# Ignore catchable signals during the final atomic identity publication; either
# the rename fails and sources roll back, or the entire new set is installed.
trap '' HUP INT TERM
mv -f "$cache_stage" "$identity"
committed=true
printf 'dotfiles: rotated %s encrypted source(s) to post-quantum age. Review the working tree before publishing.\n' "$n"
