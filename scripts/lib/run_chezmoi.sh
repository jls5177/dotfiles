#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=scripts/lib/age_cache.sh
source "${SCRIPTS_ROOT}/lib/age_cache.sh"

fail() { printf 'dotfiles: %s\n' "$*" >&2; exit 1; }

cmd="${1:-}"
[[ -n "$cmd" ]] || fail 'Specify a chezmoi command.'
shift

case "${DOTFILES_SHELL:-zsh}" in zsh|fish) ;; *) fail 'DOTFILES_SHELL must be zsh or fish.' ;; esac
case "${DOTFILES_WORK:-0}" in 0|1) ;; *) fail 'DOTFILES_WORK must be 1 or 0.' ;; esac
case "${DOTFILES_MINIMAL:-0}" in 0|1) ;; *) fail 'DOTFILES_MINIMAL must be 1 or 0.' ;; esac

base=(--source "$SRC_DIR" --config "$CFG_FILE" --debug=false --verbose=false)
[[ -z "${DST_DIR:-}" ]] || base+=(--destination "$DST_DIR")
# Keep chezmoi's state beside the config, also when the home is redirected.
base+=(--persistent-state "$(dirname "$CFG_FILE")/chezmoistate.boltdb")

run() {
  if [[ "${DRYRUN:-false}" == true ]]; then
    printf 'DRYRUN chezmoi'
    printf ' %q' "${base[@]}" "$@"
    printf '\n'
  else
    chezmoi "${base[@]}" "$@"
  fi
}

exclude=
keep=()
add_exclude() {
  if [[ "$exclude" == none ]]; then exclude=; fi
  [[ "$1" == none || ",$exclude," == *,"$1",* ]] || exclude="${exclude:+$exclude,}$1"
}
while (( $# )); do
  case "$1" in
    --exclude|-x) [[ $# -ge 2 && -n "$2" ]] || fail 'Missing --exclude value.'; add_exclude "$2"; shift ;;
    --exclude=*) add_exclude "${1#*=}" ;;
    -x?*) add_exclude "${1#-x}" ;;
    --) keep+=("$@"); break ;;
    --debug|--debug=*|--verbose|--verbose=*|-v|-vv|-vvv) ;;
    --force|--dry-run|-n|--no-tty|--no-pager|--apply|-a|\
    --recursive|--recursive=*|-r|--parent-dirs|-P|--source-path|--encrypt|\
    --include=*|--path-style=*|--promptDefaults|--promptChoice=*|--promptBool=*|--promptString=*)
      keep+=("$1") ;;
    --include|-i|--path-style|-p|--promptChoice|--promptBool|--promptString)
      [[ $# -ge 2 && -n "$2" ]] || fail "Missing $1 value."
      keep+=("$1" "$2")
      shift ;;
    -*) fail "Unsupported wrapper option: $1." ;;
    *) keep+=("$1") ;;
  esac
  shift
done

schema=""
if [[ -f "$CFG_FILE" && "${DRYRUN:-false}" != true ]]; then
  schema=$(chezmoi "${base[@]}" execute-template '{{ if and (eq (get . "schema_version" | toString) "2") (kindIs "bool" (get . "work")) (hasKey . "email_work") (hasKey . "email_personal") }}2{{ end }}')
  if [[ "$cmd" != init && -n "${DOTFILES_SHELL:-}${DOTFILES_WORK:-}" ]]; then
    saved=$(chezmoi "${base[@]}" execute-template '{{ includeTemplate "shell" . }}:{{ get . "work" }}')
    case ":${DOTFILES_WORK:-}" in :1) work=true ;; :0) work=false ;; *) work="${saved#*:}" ;; esac
    if [[ "${DOTFILES_SHELL:-${saved%:*}}:$work" != "$saved" && -n "$schema" ]]; then
      fail 'Profile or shell selection is saved. Run make reinit with your overrides, then make apply.'
    fi
  fi
fi

init_config() {
  local backup
  if [[ -f "$CFG_FILE" && -z "$schema" && "${DRYRUN:-false}" != true ]]; then
    backup="$CFG_FILE.pre-v2.$(date +%Y%m%d%H%M%S).$$"
    (umask 077; set -o noclobber; cat "$CFG_FILE" > "$backup")
    printf 'dotfiles: migrating saved configuration (backup: %s).\n' "$backup" >&2
  fi
  (umask 077; run init --config-path "$CFG_FILE" --data=true "$@")
}

export DOTFILES_UNLOCKED=false
if age::cached "$HOME/.config/chezmoi/age-identity.txt" "$SRC_DIR/home/age-recipients.txt"; then
  DOTFILES_UNLOCKED=true
elif [[ "$cmd" != save-secret ]]; then
  printf 'dotfiles: encrypted files skipped; run make unlock.\n' >&2
fi

args=()
(( ${#keep[@]} == 0 )) || args=("${keep[@]}")
if [[ "$cmd" == init ]]; then
  [[ "$DOTFILES_UNLOCKED" == true ]] || add_exclude encrypted
  [[ -z "$exclude" ]] || args+=(--exclude "$exclude")
  if [[ "${ASK:-0}" != 1 ]]; then
    args+=(--no-tty --error-on-conflict)
  fi
  for option in ${args[@]+"${args[@]}"}; do
    case "$option" in --apply|-a) fail 'Initialize first, then use make apply.' ;; esac
  done
  init_config ${args[@]+"${args[@]}"}
  exit
fi

if [[ ! -f "$CFG_FILE" ]]; then
  if [[ "${ASK:-0}" == 1 ]]; then
    init_config
  else
    init_config --no-tty
  fi
elif [[ -z "$schema" && "${DRYRUN:-false}" != true ]]; then
  ASK=0 init_config --no-tty
fi

case "$cmd" in
  apply)
    if [[ "${DRYRUN:-false}" == true ]]; then
      [[ ",$exclude," == *,encrypted,* ]] || add_exclude encrypted
      run apply --exclude "$exclude" ${args[@]+"${args[@]}"}
    else
      exec python3 "$SCRIPTS_ROOT/chez_apply.py" "$exclude" "${DST_DIR:-$HOME}" \
        "${#base[@]}" "${base[@]}" ${args[@]+"${args[@]}"}
    fi ;;
  diff|status|verify|managed)
    [[ "$DOTFILES_UNLOCKED" == true ]] || add_exclude encrypted
    [[ "$cmd" != verify ]] || add_exclude scripts
    public_exclude="$exclude"
    if [[ "$cmd" == diff ]]; then
      # `--` is allowed for paths; never append flags after it.
      add_exclude encrypted
      run diff --no-tty --no-pager --exclude "$exclude" ${args[@]+"${args[@]}"}
      if [[ "$DOTFILES_UNLOCKED" == true && ",$public_exclude," != *,encrypted,* ]]; then
        private_flags=(--no-tty)
        [[ -z "$public_exclude" ]] || private_flags+=(--exclude "$public_exclude")
        private_flags+=(--include encrypted)
        run status "${private_flags[@]}" ${args[@]+"${args[@]}"}
      fi
    else
      flags=(--no-tty)
      [[ -z "$exclude" ]] || flags+=(--exclude "$exclude")
      run "$cmd" "${flags[@]}" ${args[@]+"${args[@]}"}
    fi ;;
  cat)
    [[ -z "$exclude" ]] || fail 'cat does not support --exclude.'
    (( ${#args[@]} != 0 )) || fail 'Specify at least one target for cat.'
    targets=()
    for target in ${args[@]+"${args[@]}"}; do
      [[ "$target" != -* ]] || fail 'cat accepts destination paths only.'
      if [[ "$target" != /* ]]; then
        target="${DST_DIR:-$HOME}/${target#./}"
      fi
      if [[ "$DOTFILES_UNLOCKED" == false && "${DRYRUN:-false}" != true ]]; then
        path=$(chezmoi "${base[@]}" source-path -- "$target")
        age::is_source "$path" && continue
      fi
      targets+=("$target")
    done
    if (( ${#targets[@]} )); then
      run cat --no-tty -- "${targets[@]}"
    fi ;;
  add)
    # Encryption needs only the public recipients file.
    run add --no-tty --error-on-conflict ${args[@]+"${args[@]}"} ;;
  save-secret)
    [[ ${#args[@]} == 1 && -n "${args[0]}" ]] || fail 'Usage: make save-secret FILE=path'
    if [[ "${DRYRUN:-false}" == true ]]; then
      printf 'DRYRUN save-secret (no changes)\n'
    else
      exec python3 "$SCRIPTS_ROOT/save_secret.py" "$SRC_DIR/home" "${DST_DIR:-$HOME}" "${args[0]}" "${base[@]}"
    fi ;;
  *) fail "Unsupported wrapper command: $cmd. Use raw chezmoi for advanced commands." ;;
esac
