git-backup() {
    local root="${1:-.}" group="${2:-backup}" host="${DOTFILES_GIT_BACKUP_HOST:-}"
    local assignment gitdir repo dest url branch default branches tags origin head
    local found=0 pushed=0 skipped=0 failed=0
    if [[ -z "$host" ]]; then
        # shellcheck source=/dev/null
        source "$HOME/.config/shell/env-data.bash"
        while IFS= read -r assignment; do
            host="${assignment#*=}"
        done < <(dotfiles_env_data "$HOME/.config/dotfiles/local.env" DOTFILES_GIT_BACKUP_HOST)
    fi
    if [[ -z "$host" ]]; then
        printf '%s\n' 'Set DOTFILES_GIT_BACKUP_HOST to a Git SSH hostname in your environment or ~/.config/dotfiles/local.env.' >&2
        return 2
    fi
    if [[ "$host" == -* || "$host" == *[!a-zA-Z0-9.-]* ]]; then
        printf '%s\n' 'DOTFILES_GIT_BACKUP_HOST must be a hostname (no user, port, URL, or spaces).' >&2
        return 2
    fi
    if ! command -v gum >/dev/null 2>&1; then
        printf '%s\n' 'git-backup requires gum for interactive push confirmation.' >&2
        return 2
    fi
    root="$(cd -- "$root" && pwd -P)" || return
    while IFS= read -r -d '' gitdir; do
        found=$((found + 1))
        repo="${gitdir%/.git}"
        branches="$(git -C "$repo" for-each-ref refs/heads | wc -l)"
        tags="$(git -C "$repo" for-each-ref refs/tags | wc -l)"
        origin="$(git -C "$repo" symbolic-ref -q --short refs/remotes/origin/HEAD)" || origin=""
        head="$(git -C "$repo" symbolic-ref -q --short HEAD)" || head=""
        default=""
        for branch in "${origin#origin/}" dev main master mainline "$head"; do
            if [[ -n "$branch" ]] && git -C "$repo" show-ref --verify --quiet "refs/heads/$branch"; then
                default="$branch"
                break
            fi
        done
        if [[ -z "$default" ]]; then
            printf 'Skipping %s: no usable local branch\n' "$repo"
            skipped=$((skipped + 1))
            continue
        fi
        case "$(gum choose --header "$repo [$default, $((branches)) branches, $((tags)) tags]" Push Skip Quit </dev/tty)" in
            Push) ;;
            Skip) skipped=$((skipped + 1)); continue ;;
            *) break ;;
        esac
        dest="$(gum input --header 'group/subgroup/repo' --value "$group/${repo##*/}" </dev/tty)" || dest=""
        dest="${dest#/}"
        dest="${dest%.git}"
        if [[ "$dest" != */* || "$dest" == *[!a-zA-Z0-9_./-]* ]]; then
            skipped=$((skipped + 1))
            continue
        fi
        group="${dest%/*}"
        url="git@${host}:${dest}.git"
        printf '\n%s -> %s\n' "$repo" "$url"
        if git -C "$repo" push --recurse-submodules=no "$url" "refs/heads/$default:refs/heads/$default" &&
           git -C "$repo" push --recurse-submodules=no "$url" 'refs/heads/*:refs/heads/*' 'refs/tags/*:refs/tags/*'; then
            pushed=$((pushed + 1))
        else
            printf 'Backup failed: %s\n' "$repo" >&2
            failed=$((failed + 1))
        fi
    done < <(find "$root" -mindepth 1 -type d -name .git -prune -print0)
    printf '\nFound: %s  Pushed: %s  Skipped: %s  Failed: %s\n' "$found" "$pushed" "$skipped" "$failed"
    [[ "$failed" == 0 ]]
}
