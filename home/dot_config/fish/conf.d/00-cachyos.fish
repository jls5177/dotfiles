# Load CachyOS's own Fish settings first, so the shards after this one take priority.
if not status is-interactive
    return
end
if test -f /usr/share/cachyos-fish-config/cachyos-config.fish
    source /usr/share/cachyos-fish-config/cachyos-config.fish
end
