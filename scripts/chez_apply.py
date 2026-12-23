#!/usr/bin/env python3
"""Apply public and encrypted files independently, without exposing secrets."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys


def flags(include=(), exclude=()):
    result = []
    if include:
        result.append(f"--include={','.join(include)}")
    if exclude:
        result.append(f"--exclude={','.join(sorted(exclude))}")
    return result


def backup(destination, recorded, status, intended_dirs, snapshot):
    candidates = []
    for line in status.split("\n"):
        if not line:
            continue
        if len(line) < 4 or line[2] != " " or not line[3:].startswith("/"):
            raise ValueError("cannot safely interpret chezmoi status")
        if line[1] not in "MD":
            continue
        path = Path(line[3:])
        relative = path.relative_to(destination)
        if ".." in relative.parts:
            raise ValueError("cannot safely interpret chezmoi target path")
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            if line[1] == "D" or path not in intended_dirs():
                raise ValueError(f"directory would be removed or replaced: {relative}; move it aside first")
        elif line[3:] in recorded:
            continue
        elif stat.S_ISLNK(mode) or stat.S_ISREG(mode):
            candidates.append((path, relative))
        else:
            raise ValueError(f"cannot back up special file: {relative}")
    if not candidates:
        return 0
    previous_umask = os.umask(0o077)
    try:
        snapshot.mkdir(parents=True, exist_ok=True)
        for path, relative in candidates:
            target = snapshot / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target, follow_symlinks=False)
    finally:
        os.umask(previous_umask)
    return len(candidates)


def main():
    exclude, dest, count, *args = sys.argv[1:]
    dest = Path(dest).resolve()
    count = int(count)
    base, args = ["chezmoi", *args[:count], "--color=false", "--no-pager"], args[count:]
    exclude = set(filter(None, exclude.split(","))) - {"none"}
    requested = set()
    selection = []
    force = dry_run = no_tty = False
    options = iter(args)
    for arg in options:
        if arg == "--":
            selection.extend(["--", *options])
            break
        if arg in ("--include", "-i") or arg.startswith("--include="):
            requested.update((arg.split("=", 1)[1] if "=" in arg else next(options)).split(","))
        elif arg == "--force":
            force = True
        elif arg in ("--dry-run", "-n"):
            dry_run = True
        elif arg == "--no-tty":
            no_tty = True
        elif arg in ("--recursive", "--recursive=true", "--recursive=false", "--parent-dirs", "-P", "-r", "--source-path"):
            selection.append(arg)
        elif arg.startswith("-"):
            raise ValueError(f"unsupported apply option: {arg}")
        else:
            selection.append(arg)

    def capture(*args):
        result = subprocess.run([*base, *args], stdout=subprocess.PIPE, check=True)
        return os.fsdecode(result.stdout)

    failures = []
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    snapshot = Path.home() / ".local/state/dotfiles/backup" / timestamp
    backed_up = 0
    dirs = None

    def intended_dirs():
        nonlocal dirs
        if dirs is None:
            data = json.loads(capture("managed", "--no-tty", "--path-style=all", "--include=dirs"))
            dirs = {Path(entry["absolute"]) for entry in data.values()}
        return dirs

    def apply(label, include, excluded, interactive=False, hooks=False):
        nonlocal backed_up
        select = flags(include, excluded)
        tty = interactive and not no_tty and all(os.isatty(fd) for fd in (0, 1, 2))
        conflict = ["--force"] if force else ([] if tty else ["--error-on-conflict"])
        if not tty:
            conflict.append("--no-tty")
        if dry_run:
            conflict.append("--dry-run")
        command = [*base, "apply", "--keep-going", *conflict, *select, *selection]
        try:
            if not (hooks or dry_run):
                status = capture("status", "--no-tty", "--path-style=absolute", *select, *selection)
                backed_up += backup(dest, recorded, status, intended_dirs, snapshot)
            result = subprocess.run(command, check=False)
            if result.returncode:
                failures.append(label)
            elif tty and not (force or hooks or dry_run):
                # Choosing "skip" exits apply successfully; verify checks names only.
                if subprocess.run([*base, "verify", "--no-tty", *select, *selection]).returncode:
                    failures.append(label)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            print(f"dotfiles: {label}: {error}", file=sys.stderr)
            failures.append(label)

    recorded = json.loads(capture("state", "get-bucket", "--bucket=entryState", "--no-tty"))
    public_select = requested - {"encrypted", "scripts"}
    if not requested or public_select:
        apply("public targets", sorted(public_select), exclude | {"encrypted", "scripts"}, interactive=True)
    if os.environ.get("DOTFILES_UNLOCKED") == "true" and "encrypted" not in exclude and (
            not requested or requested.intersection({"all", "encrypted", "files"})):
        apply("encrypted targets", ["encrypted"], exclude | {"scripts"})
    if "scripts" not in exclude and (not requested or requested.intersection({"all", "scripts"})):
        apply("hooks", ["scripts"], exclude | {"encrypted"}, hooks=True)
    if snapshot.exists():
        print(f"dotfiles: backup of pre-existing files ({backed_up} complete): {snapshot}", file=sys.stderr)
    if failures:
        sys.exit("dotfiles: apply left work unfinished in: " + ", ".join(failures) +
                 ". Inspect make status before retrying.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError, StopIteration) as error:
        sys.exit(f"dotfiles: could not prepare apply: {error}")
