# Read allowlisted assignments literally; do not execute local configuration.
dotfiles_env_data() {
    local file="$1" line key allowed
    shift
    [[ -r "$file" ]] || return 0
    while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line%$'\r'}"
        case "$line" in ""|\#*) continue ;; esac
        [[ "$line" == *=* ]] || continue
        key="${line%%=*}"
        for allowed in "$@"; do
            if [[ "$key" == "$allowed" ]]; then
                printf '%s\n' "$line"
                break
            fi
        done
    done < "$file"
}
