dotfiles_conda_path() {
    local prefix candidate
    local -a prefixes=(/opt/homebrew /usr/local)
    if candidate="$(type -P conda)"; then
        printf '%s\n' "$candidate"
        return
    fi
    if [[ -n "${HOMEBREW_PREFIX:-}" ]]; then
        prefixes=("$HOMEBREW_PREFIX")
    fi
    for prefix in "${prefixes[@]}"; do
        for candidate in "$prefix/anaconda3" "$prefix/Caskroom/anaconda/base" "$prefix/Caskroom/miniconda/base"; do
            if [[ -x "$candidate/bin/conda" ]]; then
                printf '%s\n' "$candidate/bin/conda"
                return
            fi
        done
    done
}
