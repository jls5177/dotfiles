#!/usr/bin/env python3
"""Apply only the editor profile, without loading the main chezmoi source state."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile


SOURCE = Path(__file__).resolve().parents[1] / "home"
STATE = Path(".local/state/dotfiles-editor")
CONFIG = b"umask: 18\n"
SAFE_LUA = re.compile(r"(?:[a-z0-9_-]+/)*[a-z0-9_-]+\.lua\Z")

# The full dotfiles alias vim in the shell configuration, which this profile leaves alone. A command also
# covers $EDITOR and Git.
VIM = b"""#!/bin/sh
# Installed by `make editor`: vim opens Neovim. /usr/bin/vim is unchanged.
nvim=$(command -v nvim) && ! [ "$nvim" -ef "$0" ] && exec "$nvim" "$@"
exec /usr/bin/vim "$@"
"""

# Executable(s), minimum version, pacman, Homebrew, apt.
TOOLS = (
    (("chezmoi",), None, "chezmoi", "chezmoi", None),
    (("git",), None, "git", "git", "git"),
    (("nvim",), (0, 13, 0), "neovim", "neovim", "neovim"),
    (("tmux",), (3, 4), "tmux", "tmux", "tmux"),
    (("rg",), None, "ripgrep", "ripgrep", "ripgrep"),
    (("fzf",), (0, 59), "fzf", "fzf", "fzf"),
    (("fd", "fdfind"), None, "fd", "fd", "fd-find"),
    (("tree-sitter",), (0, 26, 1), "tree-sitter-cli", "tree-sitter-cli", "tree-sitter-cli"),
    (("cc",), None, "gcc", None, "build-essential"),
    (("curl",), None, "curl", "curl", "curl"),
    (("tar",), None, "tar", "gnu-tar", "tar"),
)


def output(command, **kwargs):
    return subprocess.run(command, check=True, capture_output=True, **kwargs).stdout


def exists(path):
    return os.path.lexists(path)


def normal_profile(home):
    config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    explicit = os.environ.get("CFG_FILE")
    return any(exists(path) for path in (
        home / "scripts/dotfiles-helper",
        home / ".config/chezmoi/jls5177-default/chezmoi.yaml",
        config / "chezmoi/jls5177-default/chezmoi.yaml",
        *((Path(explicit),) if explicit else ()),
    ))


def prerequisites():
    missing = []
    for names, minimum, *packages in TOOLS:
        name = next((found for candidate in names if (found := shutil.which(candidate))), None)
        if name and minimum:
            try:
                version = re.search(rb"\d+(?:\.\d+)+", output([name, "--version"]
                                    if names[0] != "tmux" else [name, "-V"]))
                parsed = tuple(int(part) for part in version[0].split(b".")) if version else ()
                parsed += (0,) * max(0, len(minimum) - len(parsed))
                valid = parsed >= minimum
            except subprocess.CalledProcessError:
                valid = False
        else:
            valid = bool(name)
        if not valid:
            label = names[0] + (" >= " + ".".join(map(str, minimum)) if minimum else "")
            missing.append((label, packages))
    if not missing:
        return
    print("Missing editor prerequisites: " + ", ".join(item[0] for item in missing), file=sys.stderr)
    commands = (("pacman", "sudo pacman -S --needed"), ("brew", "brew install"),
                ("apt-get", "sudo apt-get install"))
    for i, (tool, prefix) in enumerate(commands):
        if not shutil.which(tool):
            continue
        packages = list(dict.fromkeys(item[1][i] for item in missing if item[1][i]))
        if packages:
            print(f"  {prefix} {shlex.join(packages)}", file=sys.stderr)
        if tool == "brew" and any(item[0] == "cc" for item in missing):
            print("  xcode-select --install", file=sys.stderr)
        break
    if any(item[0] == "chezmoi" for item in missing) and shutil.which("apt-get") and not (
            shutil.which("pacman") or shutil.which("brew")):
        print("  Install chezmoi from its upstream release (not packaged in Debian stable).", file=sys.stderr)
    print("If your package manager lacks the required version, use the matching upstream release.", file=sys.stderr)
    raise SystemExit(1)


def clangd_hint():
    if shutil.which("clangd"):
        return
    if sys.platform == "darwin":
        hint = "xcode-select --install"
    elif shutil.which("pacman"):
        hint = "sudo pacman -S --needed clang"
    elif shutil.which("apt-get"):
        hint = "sudo apt-get install clangd"
    else:
        return
    print(f"Optional C/C++ navigation (clangd): {hint}", file=sys.stderr)


def payload():
    nvim = SOURCE / "dot_config/nvim"
    rows = [
        (".config/nvim/init.lua", nvim / "init.lua", 0o644),
        (".config/nvim/lazy-lock.json", nvim / "readonly_lazy-lock.json", 0o444),
        (".config/tmux/tmux.conf", SOURCE / "dot_config/tmux/tmux.conf", 0o644),
    ]
    for path in sorted((nvim / "lua").rglob("*.lua")):
        rel = path.relative_to(nvim / "lua").as_posix()
        if not SAFE_LUA.fullmatch(rel):
            raise ValueError("unsupported editor source: " + rel)
        rows.append((".config/nvim/lua/" + rel, path, 0o644))
    helper = SOURCE / "scripts/executable_yocto-clangd"
    if exists(helper):
        rows.append(("scripts/yocto-clangd", helper, 0o755))
    for target, path, mode in rows:
        if unsafe_parent(SOURCE.parent, path) or path.is_symlink() or not path.is_file():
            raise ValueError("editor source must be a regular file: " + target)
        yield Path(target), path.read_bytes(), mode
    yield Path("scripts/vim"), VIM, 0o755


def signature(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode):
        return None
    return {"type": "file", "mode": stat.S_IMODE(st.st_mode),
            "contentsSHA256": hashlib.sha256(path.read_bytes()).hexdigest()}


def unsafe_parent(home, path):
    for parent in reversed(path.parents):
        if parent != home and home in parent.parents and exists(parent):
            if parent.is_symlink() or not parent.is_dir():
                return parent.relative_to(home)
    return None


def apply(home, state, dry_run):
    config = state / "chezmoi.yaml"
    db = state / "chezmoistate.boltdb"
    for entry, expected in ((config, stat.S_ISREG), (db, stat.S_ISREG), (state / "cache", stat.S_ISDIR)):
        if exists(entry) and not expected(entry.lstat().st_mode):
            raise ValueError("refusing unsafe editor state: " + entry.name)
    if exists(config) and (not config.is_file() or config.read_bytes() != CONFIG):
        raise ValueError("editor chezmoi configuration has changed")
    base = ["chezmoi", "--config", str(config), "--destination", str(home),
            "--persistent-state", str(db), "--cache", str(state / "cache"),
            "--no-tty", "--error-on-conflict", "--refresh-externals=never"]
    recorded = json.loads(output([*base, "state", "get-bucket", "--bucket=entryState"])) if exists(db) else {}
    rows = list(payload())
    known = {home / target for target, _, _ in rows}
    conflicts, changes, retired = set(), [], []
    for name, previous in recorded.items():
        path = Path(name)
        if not path.is_relative_to(home) or path in known or previous.get("type") != "file":
            continue
        target = path.relative_to(home)
        if ".." in target.parts or not (target in (Path("scripts/yocto-clangd"), Path("scripts/vim"))
                or any(root in target.parents for root in (Path(".config/nvim"), Path(".config/tmux")))):
            continue
        parent = unsafe_parent(home, path)
        if parent:
            conflicts.add(parent)
        elif exists(path):
            if signature(path) == previous:
                retired.append(target)
            else:
                conflicts.add(target)
    for target, data, mode in rows:
        path = home / target
        parent = unsafe_parent(home, path)
        if parent:
            conflicts.add(parent)
            continue
        previous = recorded.get(str(path))
        current = signature(path) if exists(path) else None
        if exists(path) and (not previous or not current or current != previous):
            conflicts.add(target)
            continue
        desired = {"type": "file", "mode": mode, "contentsSHA256": hashlib.sha256(data).hexdigest()}
        if desired != current:
            action = "update" if current else "recreate" if previous else "create"
            changes.append((target, data, mode, action))

    for subtree in (home / ".config/nvim", home / ".config/tmux"):
        if not subtree.is_symlink() and not unsafe_parent(home, subtree) and subtree.is_dir():
            for path in subtree.rglob("*"):
                if (path.is_symlink() or not path.is_dir()) and path not in known and path.relative_to(home) not in retired:
                    conflicts.add(path.relative_to(home))
    if conflicts:
        print("Editor install stopped; move or resolve these existing files first:", file=sys.stderr)
        for path in sorted(conflicts):
            print(f"  {path}", file=sys.stderr)
        raise SystemExit(1)
    if not changes and not retired:
        print("Editor profile is up to date.")
        return
    if dry_run:
        for target, _, _, action in changes:
            print(f"{action} {target}")
        for target in retired:
            print(f"remove {target}")
        return

    if not exists(config):
        config.write_bytes(CONFIG)
    profile = ["--include=files,remove", "--exclude=encrypted,externals,scripts", "--recursive=false"]
    with tempfile.TemporaryDirectory(prefix="source-", dir=state) as source:
        source = Path(source)
        for target, data, mode, action in changes:
            (home / target).parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            parts = ["dot_" + part[1:] if part.startswith(".") else part for part in target.parts]
            prefix = {0o444: "readonly_", 0o755: "executable_"}.get(mode, "")
            path = source.joinpath(*parts[:-1], prefix + parts[-1])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            if action == "recreate":
                if exists(home / target):
                    raise ValueError("target reappeared during apply: " + str(target))
                subprocess.run([*base, "state", "delete", "--bucket=entryState", "--key", str(home / target)],
                               check=True)
                print(f"recreate {target}", flush=True)
        for target in retired:
            parts = ["dot_" + part[1:] if part.startswith(".") else part for part in target.parts]
            path = source.joinpath(*parts[:-1], "remove_" + parts[-1])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            print(f"remove {target}", flush=True)
        subprocess.run([*base, "--source", str(source), "apply", *profile, "--",
                        *(str(home / target) for target, *_ in changes), *(str(home / target) for target in retired)],
                       check=True)
    print(f"Editor profile installed ({len(changes)} files written, {len(retired)} removed).")


def main():
    home = Path.home().resolve(strict=True)
    if normal_profile(home) and os.environ.get("EDITOR_ALONGSIDE") != "1":
        sys.exit("Normal dotfiles are already installed or configured; use their normal apply instead.\n"
                 "If that install is too old to include the editor, run: make editor EDITOR_ALONGSIDE=1")
    state = home / STATE
    if state.is_symlink() or unsafe_parent(home, state):
        sys.exit("Refusing unsafe editor state directory.")
    prerequisites()
    clangd_hint()
    if os.environ.get("DRYRUN") == "true":
        apply(home, state, True)
    else:
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            apply(home, state, False)
        finally:
            os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Editor install failed: {error}")
