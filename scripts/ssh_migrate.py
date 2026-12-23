#!/usr/bin/env python3
"""Move legacy SSH configuration without changing its first-value ordering."""

import argparse
import os
from pathlib import Path
import re
import secrets
import sys


BASE = (Path(__file__).resolve().parents[1] / "home/.chezmoitemplates/ssh-base").read_bytes()
KEX = b"    KexAlgorithms ^mlkem768x25519-sha256,sntrup761x25519-sha512\n"
START = re.compile(rb"^\s*#\s*(?:>{3}.*\bmanaged\b|.*\b(?:begin|start)\b.*\bmanaged\b|.*\bmanaged\b.*\b(?:begin|start)\b)", re.I)
END = re.compile(rb"^\s*#\s*(?:<{3}|.*\b(?:end|stop)\b.*\bmanaged\b|.*\bmanaged\b.*\b(?:end|stop)\b)", re.I)
BOUNDARY = re.compile(rb"^\s*(?:host|match)(?:\s|=)", re.I)


def directive(lines):
    return next((line for line in lines if line.strip() and not line.lstrip().startswith(b"#")), b"")


def split_config(original):
    lines = original.splitlines(keepends=True)
    result = {}
    local = []
    i = 0
    while i < len(lines):
        if not START.match(lines[i]):
            local.append(lines[i])
            i += 1
            continue
        end = i + 1
        while end < len(lines) and not END.match(lines[end]):
            if START.match(lines[end]):
                raise ValueError("nested tool-managed markers; move these blocks manually")
            end += 1
        if end == len(lines):
            raise ValueError("unclosed tool-managed block; review its markers")
        block = lines[i:end + 1]
        first, following = directive(block), directive(lines[end + 1:])
        # Include inherits the current predicate, then restores it on return.
        # Extract only blocks that reset it and do not supply downstream scope.
        if (first and not BOUNDARY.match(first)) or (following and not BOUNDARY.match(following)):
            raise ValueError("a tool-managed block crosses a Host/Match boundary; move it manually")
        fragment = f"tool-{len(result) + 1:03d}.inc"
        result[fragment] = b"".join(block)
        local.append(f"Match all\n    Include config.d/{fragment}\n".encode())
        i = end + 1
    result["local.conf"] = b"".join(local)
    return result


def write_private(path, contents):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(contents)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write migration and retain the original backup")
    args = parser.parse_args()
    ssh = Path(os.environ.get("DST_DIR") or Path.home()) / ".ssh"
    config = ssh / "config"
    fragments = ssh / "config.d"
    if ssh.is_symlink() or config.is_symlink() or fragments.is_symlink():
        raise ValueError("refusing a symlinked SSH config path")
    if not config.exists():
        print("dotfiles: no existing SSH config; make apply will create it.")
        return
    if not config.is_file():
        raise ValueError("SSH config is not a regular file")
    original = config.read_bytes()
    if original in (BASE, BASE + KEX):
        print("dotfiles: SSH config is already managed.")
        return
    if original.startswith(BASE):
        raise ValueError("entries were appended to the managed config; move them to config.d before reapplying")
    if any(fragments.glob("*.conf")):
        raise ValueError("existing config.d/*.conf may change precedence; merge these entries manually")
    parts = split_config(original)
    if any(os.path.lexists(fragments / name) for name in parts):
        raise ValueError("an SSH migration destination already exists; review config.d before proceeding")
    if not args.apply or os.environ.get("DRYRUN") == "true":
        print(f"dotfiles: would back up SSH config and write {len(parts)} fragment(s); "
              "run make ssh-migrate SSH_MIGRATE_ARGS=--apply.")
        return

    backup = ssh / f"config.pre-dotfiles.{secrets.token_hex(6)}"
    stage = ssh / f".config.migrate.{secrets.token_hex(6)}"
    written = []
    made_fragments = not fragments.exists()
    try:
        write_private(backup, original)
        fragments.mkdir(mode=0o700, exist_ok=True)
        for name, content in parts.items():
            path = fragments / name
            write_private(path, content)
            written.append(path)
        write_private(stage, BASE)
        if config.read_bytes() != original:
            raise ValueError("SSH config changed during migration; retry after closing the tool editing it")
        ssh.chmod(0o700)
        fragments.chmod(0o700)
        stage.replace(config)
    except BaseException:
        stage.unlink(missing_ok=True)
        for path in written:
            path.unlink()
        if made_fragments and fragments.is_dir():
            fragments.rmdir()
        raise
    print(f"dotfiles: SSH config migrated; backup: {backup.name}. Run make apply.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"dotfiles: SSH migration: {error}")
