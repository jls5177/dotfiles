#!/usr/bin/env python3
"""Encrypt one regular destination file without exposing its contents."""

import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


def main():
    source, destination, file, *flags = sys.argv[1:]
    source = Path(source).resolve()
    destination = Path(os.path.abspath(destination))
    file = Path(os.path.abspath(os.path.expanduser(file)))
    relative = file.relative_to(destination)
    if not relative.parts or not stat.S_ISREG(file.lstat().st_mode) or any(
            path.is_symlink() for path in file.parents if path.is_relative_to(destination) and path != destination):
        raise ValueError("expected a regular file under the destination, with no symlinked parents")
    if file == destination / ".config/chezmoi/age-identity.txt":
        raise ValueError("refusing to publish the cached identity")

    def lookup(path):
        result = subprocess.run(["chezmoi", *flags, "--no-tty", "source-path", "--", str(path)],
                                capture_output=True, check=False)
        if result.returncode == 0:
            return Path(os.fsdecode(result.stdout.rstrip(b"\n")))
        if b": not managed" not in result.stderr:
            raise ValueError("chezmoi could not map the target")

    target = lookup(file)
    if target is not None:
        if not target.name.startswith(("encrypted_", "create_encrypted_", "modify_encrypted_")) or not target.name.endswith(".age"):
            raise ValueError("target already has a non-encrypted source; move it aside first")
        if not target.is_file() or target.is_symlink():
            raise ValueError("encrypted source must be a regular file")
    else:
        parent = file.parent
        while parent != destination and (managed := lookup(parent)) is None:
            parent = parent.parent
        folder = source if parent == destination else managed
        for part in file.parent.relative_to(parent).parts:
            folder /= "dot_" + part[1:] if part.startswith(".") else part
        name = relative.name
        if name.endswith(".tmpl") or any(char in str(relative) for char in "\r\n"):
            raise ValueError("cannot safely map this source name")
        if name.startswith("."):
            name = "dot_" + name[1:]
        elif name.startswith(("dot_", "literal_")):
            name = "literal_" + name
        target = folder / f"encrypted_private_{name}.age"
        if os.path.lexists(target):
            raise ValueError("source path already exists but is not managed")

    if not target.parent.resolve().is_relative_to(source):
        raise ValueError("source path is outside the checkout")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".save-secret.", delete=False) as staged:
        path = Path(staged.name)
        try:
            subprocess.run(["age", "-a", "-R", source / "age-recipients.txt", file],
                           stdin=subprocess.DEVNULL, stdout=staged, check=True)
            staged.close()
            os.chmod(path, stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o644)
            path.replace(target)
        finally:
            path.unlink(missing_ok=True)
    print(f"dotfiles: saved encrypted source {target.relative_to(source)}.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"dotfiles: could not save secret: {error}")
