pymctp-analyze() {
    local file="${1:-}" tool="${DOTFILES_PYMCTP_BIN:-pymctp}" base
    if [[ -z "$file" || ! -f "$file" ]]; then
        printf '%s\n' 'Usage: pymctp-analyze <existing tcpdump text file>' >&2
        return 2
    fi
    if ! command -v "$tool" >/dev/null 2>&1; then
        printf '%s\n' 'Install pymctp or set DOTFILES_PYMCTP_BIN to its executable.' >&2
        return 1
    fi
    [[ "$file" == -* ]] && file="./$file"
    base="${file%.txt}"
    "$tool" analyze-tcpdump -tz utc --triage --response-timeout 0.7 \
        --packet-log "$base.decoded.txt" "$file" > "$base.triage.txt" || return
    printf 'Analysis complete: %s and %s\n' "$base.decoded.txt" "$base.triage.txt"
}
