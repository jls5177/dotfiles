#!/usr/bin/env python3
"""Serialize cache mutations and clear staging left by interrupted operations."""

import datetime
import fcntl
import os
from pathlib import Path
import shutil
import sys


def remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def main():
    cache, source = map(Path, sys.argv[1:3])
    command = sys.argv[3:]
    descriptor = os.open(cache, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("dotfiles: another age operation is running.")
    if descriptor != 9:
        os.dup2(descriptor, 9)
        os.close(descriptor)
    os.set_inheritable(9, True)
    lock = cache / ".age-operation"
    for path in source.glob(".rekey.*"):
        # Older releases did not write a marker. Backups mean they might
        # already have started publication; do not guess.
        old = path / "old"
        if (path / "publication-started").exists() or (
                not (path / "transaction-v1").exists() and old.is_dir() and any(old.iterdir())):
            sys.exit(f"dotfiles: interrupted rotation; restore or complete it before retrying. "
                     f"Recovery files: {path} and {cache}/.rekey-identity.*")
    stale = os.path.lexists(lock)
    remove(lock)
    for parent, pattern in ((source, ".rekey.*"), (cache, ".age-identity.*"), (cache, ".rekey-identity.*")):
        for path in parent.glob(pattern):
            remove(path)
            stale = True
    if stale:
        print("dotfiles: removed stale age lock or staging files.", file=sys.stderr)
    lock.mkdir(mode=0o700)
    (lock / "owner").write_text(f"{os.getpid()} {datetime.datetime.now(datetime.timezone.utc).isoformat()}\n")
    os.environ["DOTFILES_AGE_LOCK_PID"] = str(os.getpid())
    os.execv(command[0], command)


if __name__ == "__main__":
    try:
        main()
    except OSError as error:
        sys.exit(f"dotfiles: age lock: {error}")
