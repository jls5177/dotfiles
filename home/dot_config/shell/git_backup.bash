# Upload LFS objects first: GitLab rejects refs whose objects it lacks, and the LFS
# pre-push hook that normally sends them may not be installed in the repository.
_git_backup_lfs() {
    local repo="$1" url="$2" default="$3"
    if [[ ! -d "$repo/.git/lfs/objects" && -z "$(git -C "$repo" log --branches --tags -1 \
        --format=%h -Sfilter=lfs -- '*.gitattributes')" ]]; then
        return 0
    fi
    # GitLab creates a new project when a push connects; LFS needs it to exist.
    git -C "$repo" push --quiet --dry-run --no-verify --recurse-submodules=no "$url" \
        "refs/heads/${default}:refs/heads/${default}" || return
    if ! git -C "$repo" -c lfs.locksverify=false lfs push --all "$url"; then
        printf 'LFS upload failed for %s; its branches were not pushed.\n' "$repo" >&2
        printf 'If objects are reported missing, download them first: git -C "%s" lfs fetch --all\n' "$repo" >&2
        return 1
    fi
}

git-backup() {
    local root="${1:-.}" group="${2:-backup}" host="${DOTFILES_GIT_BACKUP_HOST:-}"
    local assignment gitdir repo dest url branch default branches tags origin head
    local entry label picked rc index=0 pushed=0 failed=0
    local -a entries labels failures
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
        printf '%s\n' 'git-backup requires gum for interactive repository selection.' >&2
        return 2
    fi
    root="$(cd -- "$root" && pwd -P)" || return
    # zsh also sources this file: brace variables before ":" (zsh parses $name:r as
    # a modifier) and avoid numeric array subscripts (zsh arrays start at 1).
    entries=()
    labels=()
    failures=()
    while IFS= read -r -d '' gitdir; do
        repo="${gitdir%/.git}"
        branches="$(git -C "$repo" for-each-ref refs/heads | wc -l)"
        tags="$(git -C "$repo" for-each-ref refs/tags | wc -l)"
        origin="$(git -C "$repo" symbolic-ref -q --short refs/remotes/origin/HEAD)" || origin=""
        head="$(git -C "$repo" symbolic-ref -q --short HEAD)" || head=""
        default=""
        for branch in "${origin#origin/}" dev main master mainline "$head"; do
            if [[ -n "$branch" ]] && git -C "$repo" show-ref --verify --quiet "refs/heads/${branch}"; then
                default="$branch"
                break
            fi
        done
        if [[ -z "$default" ]]; then
            printf 'Skipping %s: no usable local branch\n' "$repo"
            continue
        fi
        index=$((index + 1))
        label="${repo#"${root%/}"/}"
        [[ "$repo" != "$root" ]] || label="${repo##*/}"
        entries+=("${default}"$'\t'"${repo}")
        labels+=("${index}. ${label} [${default}, $((branches)) branches, $((tags)) tags]")
    done < <(find "$root" -mindepth 1 -type d -name .git -prune -print0 | sort -z)
    if [[ "$index" == 0 ]]; then
        printf 'No repositories to back up under %s\n' "$root"
        return 0
    fi

    picked="$(gum choose --no-limit --height "${GUM_CHOOSE_HEIGHT:-20}" \
        --header 'Repositories to push (x: toggle, ctrl+a: all/none, enter: continue, esc: cancel)' \
        "${labels[@]}" </dev/tty)" || picked=""
    if [[ -z "$picked" ]]; then
        printf '%s\n' 'Nothing selected.'
        return 0
    fi

    index=0
    for entry in "${entries[@]}"; do
        index=$((index + 1))
        case $'\n'"$picked" in
            *$'\n'"${index}. "*) ;;
            *) continue ;;
        esac
        default="${entry%%$'\t'*}"
        repo="${entry#*$'\t'}"
        rc=0
        dest="$(gum input --header "${repo}: group/subgroup/repo (esc: skip, ctrl+c: stop)" \
            --value "${group}/${repo##*/}" </dev/tty)" || rc=$?
        [[ "$rc" != 130 ]] || break
        [[ "$rc" == 0 ]] || continue
        dest="${dest#/}"
        dest="${dest%.git}"
        if [[ "$dest" != */* || "$dest" == *[!a-zA-Z0-9_./-]* ]]; then
            printf 'Skipping %s: invalid destination "%s"\n' "$repo" "$dest" >&2
            continue
        fi
        group="${dest%/*}"
        url="git@${host}:${dest}.git"
        printf '\n%s -> %s\n' "$repo" "$url"
        if _git_backup_lfs "$repo" "$url" "$default" &&
           git -C "$repo" -c lfs.locksverify=false push --recurse-submodules=no "$url" "refs/heads/${default}:refs/heads/${default}" &&
           git -C "$repo" -c lfs.locksverify=false push --recurse-submodules=no "$url" 'refs/heads/*:refs/heads/*' 'refs/tags/*:refs/tags/*'; then
            pushed=$((pushed + 1))
        else
            failed=$((failed + 1))
            failures+=("$repo")
        fi
    done
    printf '\nFound: %s  Pushed: %s  Skipped: %s  Failed: %s\n' \
        "${#entries[@]}" "$pushed" "$((${#entries[@]} - pushed - failed))" "$failed"
    if [[ "$failed" != 0 ]]; then
        printf 'Backup failed: %s\n' "${failures[@]}" >&2
        return 1
    fi
}
