#!/usr/bin/env python3
"""Add the dotfiles include without taking ownership of OpenSSH config."""

import os
from pathlib import Path
import re
import stat
import sys
import tempfile


INCLUDE = b"Include ~/.ssh/config.d/*.conf\n"
INCLUDE_LINE = re.compile(rb"""^[ \t]*include[ \t=]+(["']?)~/\.ssh/config\.d/\*\.conf\1[ \t]*(?:\r?\n)?$""", re.I)
SCOPE = re.compile(rb"^[ \t]*(?:host|match)[ \t=]", re.I)


def write_config(config):
    if any(path.is_symlink() for path in (config.parent, config, config.parent / "config.d")):
        raise ValueError("refusing a symlinked SSH configuration path")
    config.parent.mkdir(mode=0o700, exist_ok=True)
    if stat.S_IMODE(config.parent.stat().st_mode) != 0o700:
        config.parent.chmod(0o700)
    if not config.exists():
        with config.open("xb") as file:
            file.write(INCLUDE)
        return
    if not config.is_file():
        raise ValueError("SSH config is not a regular file")
    original = config.read_bytes()
    lines = original.splitlines(keepends=True)
    copies = [i for i, line in enumerate(lines) if INCLUDE_LINE.fullmatch(line)]
    boundary = next((i for i, line in enumerate(lines) if SCOPE.match(line)), len(lines))
    if len(copies) == 1 and copies[0] < boundary and lines[copies[0]] == INCLUDE:
        return
    replacement = INCLUDE + b"".join(line for i, line in enumerate(lines) if i not in copies)
    backup = config.with_name("config.pre-dotfiles")
    try:
        with backup.open("xb") as file:
            file.write(original)
    except FileExistsError:
        if backup.is_symlink() or not backup.is_file():
            raise ValueError("SSH config backup is not a regular file")
    with tempfile.NamedTemporaryFile(dir=config.parent, prefix=".config.dotfiles.", delete=False) as file:
        staged = Path(file.name)
        try:
            file.write(replacement)
            file.close()
            if config.is_symlink() or config.read_bytes() != original:
                raise ValueError("SSH config changed during apply; retry after the editing tool finishes")
            staged.replace(config)
        finally:
            staged.unlink(missing_ok=True)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        write_config(Path(sys.argv[1]))
    except (OSError, ValueError) as error:
        sys.exit(f"dotfiles: SSH config: {error}")
