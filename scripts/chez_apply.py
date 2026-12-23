#!/usr/bin/env python3
"""Apply public and encrypted files independently, without exposing secrets."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys


PROMPT = "[d]iff [o]verwrite [O]verwrite all [s]kip [S]kip all [q]uit"
SHORTCUTS = dict(zip("doOsSq", ("diff", "overwrite", "overwrite all", "skip", "skip all", "quit")))


def flags(include=(), exclude=()):
    result = []
    if include:
        result.append(f"--include={','.join(include)}")
    if exclude:
        result.append(f"--exclude={','.join(sorted(exclude))}")
    return result


def changes(status):
    for line in status.split("\n"):
        if not line:
            continue
        if len(line) < 4 or line[2] != " " or not line[3:].startswith("/"):
            raise ValueError("cannot safely interpret chezmoi status")
        if line[1] != " ":
            yield line[:2], Path(os.path.abspath(line[3:]))


def external_backup(root, recorded):
    """Inspect a bounded subtree without traversing symlinks."""
    paths, budget, size = [], 4096, 0
    pending = [root]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                budget -= 1
                if budget < 0:
                    raise ValueError("exact external removal exceeds the 4096-entry backup limit")
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path)
                else:
                    info = entry.stat(follow_symlinks=False)
                    previous = recorded.get(entry.path, {})
                    expected = previous.get("contentsSHA256")
                    if stat.S_ISLNK(info.st_mode):
                        unchanged = (previous.get("type") == "symlink" and
                                     hashlib.sha256(os.fsencode(os.readlink(entry.path))).hexdigest() == expected)
                    elif stat.S_ISREG(info.st_mode):
                        unchanged = False
                        if previous.get("type") == "file" and expected:
                            with open(entry.path, "rb") as file:
                                digest = hashlib.sha256()
                                for chunk in iter(lambda: file.read(128 * 1024), b""):
                                    digest.update(chunk)
                            unchanged = digest.hexdigest() == expected
                    else:
                        raise ValueError("exact external contains a special file")
                    if unchanged:
                        continue
                    size += info.st_size
                    if size > 64 * 1024 * 1024:
                        raise ValueError("exact external removal exceeds the 64 MiB backup limit")
                    paths.append(Path(entry.path))
    return paths


def backup(destination, candidates, snapshot):
    if not candidates:
        return 0
    previous_umask = os.umask(0o077)
    try:
        snapshot.mkdir(parents=True, exist_ok=True)
        for path in candidates:
            target = snapshot / path.relative_to(destination)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target, follow_symlinks=False)
    finally:
        os.umask(previous_umask)
    return len(candidates)


def main():
    exclude, dest, count, *args = sys.argv[1:]
    dest = Path(os.path.abspath(dest))
    count = int(count)
    base, args = ["chezmoi", *args[:count], "--color=false", "--no-pager"], args[count:]
    exclude = set(filter(None, exclude.split(","))) - {"none"}
    requested = set()
    selection, targets = [], []
    force = dry_run = no_tty = False
    options = iter(args)
    for arg in options:
        if arg == "--":
            targets.extend(options)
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
            targets.append(arg)

    def capture(*args):
        result = subprocess.run([*base, *args], stdout=subprocess.PIPE, check=True)
        return os.fsdecode(result.stdout)

    failures, skipped = [], []
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    snapshot = Path.home() / ".local/state/dotfiles/backup" / timestamp
    backed_up = 0

    def managed(kind):
        return json.loads(capture("managed", "--no-tty", "--path-style=all", f"--include={kind}"))

    def apply(label, include, excluded, public=False, hooks=False):
        nonlocal backed_up
        select = flags(include, excluded)
        tty = public and not no_tty and all(os.isatty(fd) for fd in (0, 1, 2))
        command = [*base, "apply", "--no-tty", "--keep-going", *select]
        opts = ["--force" if force else "--error-on-conflict"]
        omitted, approved, candidates, changed = [], [], [], []
        approved_dirs, recreated = [], set()
        unresolved = False
        decision = ""
        directories = exact = None
        selected = [*selection, "--", *targets] if targets else selection
        try:
            if dry_run:
                opts.append("--dry-run")
            elif not hooks:
                for state, path in changes(capture("status", "--no-tty", "--path-style=absolute", *select, *selected)):
                    relative = path.relative_to(dest)
                    changed.append(path)
                    if any(parent in omitted for parent in path.parents):
                        continue
                    present = os.path.lexists(path)
                    known = str(path) in recorded
                    try:
                        is_dir = present and not path.is_symlink() and path.is_dir()
                        if (is_dir or (not present and known)) and directories is None:
                            directories = {item["absolute"] for item in managed("dirs").values()}
                        restores_dir = directories is not None and str(path) in directories and state[1] != "D"
                        if is_dir:
                            if state[1] == "D":
                                if exact is None:
                                    exact = {Path(item["absolute"]) for item in managed("externals").values()
                                             if Path(item["sourceRelative"]).name.startswith("exact_")}
                                if not any(parent in exact for parent in path.parents):
                                    raise ValueError("directory would be removed; move it aside first")
                                candidates.extend(external_backup(path, recorded))
                            elif str(path) not in directories:
                                raise ValueError("directory would be replaced; move it aside first")
                        elif present and not (path.is_file() or path.is_symlink()):
                            raise ValueError("cannot back up special file")
                    except (OSError, ValueError) as error:
                        print(f"dotfiles: {relative}: {error}", file=sys.stderr)
                        omitted.append(path)
                        unresolved = True
                        continue

                    if known and state[0] != " " and not force:
                        # Recreating an approved missing directory also restores
                        # its missing children, but never overwrites a present child.
                        choice = ("overwrite" if not present and not recreated.isdisjoint(path.parents)
                                  else decision)
                        while tty and not choice:
                            print(f"dotfiles: {relative} has local changes {PROMPT}: ",
                                  end="", file=sys.stderr, flush=True)
                            answer = sys.stdin.readline()
                            choice = SHORTCUTS.get(answer.strip(), answer.strip())
                            if not answer or choice == "quit":
                                sys.exit("dotfiles: apply stopped by request.")
                            if choice == "diff":
                                subprocess.run([*base, "diff", "--no-tty", *select, "--recursive=false",
                                                "--", str(path)], check=False)
                                choice = ""
                            elif choice not in ("overwrite", "overwrite all", "skip", "skip all"):
                                choice = ""
                        if choice in ("overwrite all", "skip all"):
                            decision = choice
                        if choice.startswith("overwrite"):
                            if restores_dir and (is_dir or not present):
                                approved_dirs.append(path)
                                if not present:
                                    recreated.add(path)
                            else:
                                approved.append(path)
                        else:
                            if choice in ("skip", "skip all"):
                                skipped.append(str(relative))
                            else:
                                print(f"dotfiles: leaving local changes to {relative}", file=sys.stderr)
                                unresolved = True
                            omitted.append(path)
                            continue
                    if present and (path.is_symlink() or path.is_file()) and (not known or force or path in approved):
                        candidates.append(path)
                backed_up += backup(dest, candidates, snapshot)

            def run(paths, options, skips=()):
                if skips:
                    patterns = [str(path.relative_to(dest)) for path in skips]
                    if any(pattern != pattern.strip() or pattern.startswith(("#", "!")) or
                           any(char in "*?[]\\{}\r\n" for char in pattern) for pattern in patterns):
                        # Do not rely on ignore glob parsing for literal special names.
                        safe = [path for path in changed if not any(path.is_relative_to(skip) for skip in skips)]
                        if safe:
                            run(["--recursive=false", "--", *map(str, safe)], options)
                        return
                    env = {**os.environ, "DOTFILES_APPLY_OMIT": json.dumps(
                        [entry for pattern in patterns for entry in (pattern, pattern + "/**")])}
                else:
                    env = os.environ
                if subprocess.run([*command, *options, *paths], env=env).returncode:
                    failures.append(label)

            if unresolved:
                failures.append(label)
            if approved_dirs:
                run(["--recursive=false", "--", *map(str, approved_dirs)], ["--force"])
            skips = [*omitted, *approved]
            if targets and "--source-path" not in selection:
                remaining = [target for target in targets if not any(
                    Path(os.path.abspath(target)).is_relative_to(path) for path in skips)]
                if remaining:
                    run([*selection, "--", *remaining], opts, skips)
            else:
                run(selected, opts, skips)
            if approved:
                run(["--recursive=false", "--", *map(str, approved)], ["--force"], omitted)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            print(f"dotfiles: {label}: {error}", file=sys.stderr)
            failures.append(label)

    recorded = {os.path.abspath(path): entry for path, entry in json.loads(
        capture("state", "get-bucket", "--bucket=entryState", "--no-tty")).items()}
    public_select = requested - {"encrypted", "scripts"}
    if not requested or public_select:
        apply("public targets", sorted(public_select), exclude | {"encrypted", "scripts"}, public=True)
    if os.environ.get("DOTFILES_UNLOCKED") == "true" and "encrypted" not in exclude and (
            not requested or requested.intersection({"all", "encrypted", "files"})):
        apply("encrypted targets", ["encrypted"], exclude | {"scripts"})
    if not failures and "scripts" not in exclude and (not requested or requested.intersection({"all", "scripts"})):
        apply("hooks", ["scripts"], exclude | {"encrypted"}, hooks=True)
    if snapshot.exists():
        print(f"dotfiles: backup of pre-existing files ({backed_up} complete): {snapshot}", file=sys.stderr)
    if skipped:
        print("dotfiles: skipped by request: " + ", ".join(skipped), file=sys.stderr)
    if failures:
        sys.exit("dotfiles: apply left work unfinished in: " + ", ".join(dict.fromkeys(failures)) +
                 ". Inspect make status before retrying.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\ndotfiles: apply interrupted.", file=sys.stderr)
        sys.exit(130)
    except (OSError, ValueError, subprocess.CalledProcessError, StopIteration) as error:
        sys.exit(f"dotfiles: could not prepare apply: {error}")
