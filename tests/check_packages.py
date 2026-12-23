#!/usr/bin/env python3
"""Check public package metadata without running any package managers."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from io import BytesIO
import json
from pathlib import Path
import re
import sys
import tarfile
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


HOME = Path(__file__).resolve().parents[1] / "home"
BREW_ENTRY = re.compile(r'^\s*(brew|cask|tap|mas|go|npm)\s+"([^"]+)"(.*)$')
ARCH_NAME = re.compile(r"[a-z0-9][a-z0-9@._+-]*")


def arch_manifest(path):
    packages = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        if not ARCH_NAME.fullmatch(line):
            raise ValueError(f"{path.name}:{number}: invalid package entry")
        if line in packages:
            raise ValueError(f"{path.name}:{number}: duplicate package: {line}")
        packages.append(line)
    if not packages:
        raise ValueError(f"{path.name}: empty manifest")
    return packages


def entries():
    for path in sorted(HOME.glob("Brewfile*")):
        # The existing Amazon overlay is private; never send its metadata to public APIs.
        if path.name == "Brewfile-Amzn":
            continue
        seen = set()
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            match = BREW_ENTRY.fullmatch(line)
            if not match:
                raise ValueError(f"{path.name}:{number}: unsupported Brewfile entry")
            kind, name, options = match.groups()
            if kind == "mas":
                app_id = re.search(r"\bid:\s*(\d+)", options)
                if not app_id:
                    raise ValueError(f"{path.name}:{number}: missing App Store ID")
                name = app_id.group(1)
            if (kind, name) in seen:
                raise ValueError(f"{path.name}:{number}: duplicate entry: {name}")
            seen.add((kind, name))
            yield path.name, kind, name
    seen = set()
    for path in sorted(HOME.glob("packages-arch*.txt")):
        for name in arch_manifest(path):
            if name in seen:
                raise ValueError(f"{path.name}: package already in another Arch manifest: {name}")
            seen.add(name)
            yield path.name, "arch", name


def fetch(url, as_json=True, missing_ok=False, binary=False):
    request = Request(url, headers={"User-Agent": "dotfiles-package-check/1.0"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=20) as response:
                if as_json:
                    return json.load(response)
                return response.read() if binary else response.read().decode()
        except HTTPError as error:
            if error.code == 404 and missing_ok:
                return None
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
        except URLError:
            if attempt == 2:
                raise


def tap_repository(tap):
    owner, repo = tap.split("/")
    return f"{owner}/homebrew-{repo.removeprefix('homebrew-')}"


@lru_cache(maxsize=1)
def arch_index():
    """Read the same official sync databases pacman uses, without touching local state."""
    packages = set()
    for repo in ("core", "extra", "multilib"):
        url = f"https://geo.mirror.pkgbuild.com/{repo}/os/x86_64/{repo}.db"
        data = fetch(url, as_json=False, binary=True)
        with tarfile.open(fileobj=BytesIO(data), mode="r:*") as archive:
            for member in archive:
                if member.isfile() and member.name.endswith("/desc"):
                    fields = archive.extractfile(member).read().decode().splitlines()
                    packages.add(fields[fields.index("%NAME%") + 1])
    return frozenset(packages)


def arch_api_package(name):
    data = fetch(f"https://archlinux.org/packages/search/json/?name={quote(name, safe='')}")
    return any(pkg["pkgname"] == name and pkg["repo"].lower() in {"core", "extra", "multilib"}
               and pkg["arch"] in {"x86_64", "any"} for pkg in data["results"])


def verify(kind, name):
    slug = quote(name, safe="")
    if kind == "arch":
        if not arch_api_package(name):
            raise ValueError("not found in an official stable x86_64 repository")
    elif kind == "tap":
        data = fetch(f"https://api.github.com/repos/{tap_repository(name)}")
        if data.get("disabled") or data.get("archived"):
            raise ValueError("tap repository is disabled or archived")
        if data["full_name"].lower() != tap_repository(name).lower():
            raise ValueError(f"tap moved to {data['full_name']}")
    elif kind in {"brew", "cask"}:
        if "/" in name:
            tap, package = name.rsplit("/", 1)
            folders = ("Formula", "HomebrewFormula", "") if kind == "brew" else ("Casks", "Casks/" + package[0], "")
            base = f"https://raw.githubusercontent.com/{tap_repository(tap)}/HEAD/"
            for folder in folders:
                source = fetch(base + (folder + "/" if folder else "") + package + ".rb",
                               as_json=False, missing_ok=True)
                if source is None:
                    continue
                disabled = re.search(r"^\s*(disable!.*)$", source, re.M)
                if disabled:
                    raise ValueError("disabled by tap: " + disabled[1])
                deprecated = re.search(r"^\s*(deprecate!.*)$", source, re.M)
                return deprecated[1] if deprecated else None
            raise ValueError("formula or cask not found in tap")
        folder = "formula" if kind == "brew" else kind
        data = fetch(f"https://formulae.brew.sh/api/{folder}/{slug}.json")
        if data["name" if kind == "brew" else "token"] != name:
            raise ValueError("renamed; use the current canonical name")
        if data.get("disabled"):
            raise ValueError(f"disabled {data.get('disable_date')}: {data.get('disable_reason')}")
        if data.get("deprecated"):
            return (f"deprecated {data.get('deprecation_date')}: {data.get('deprecation_reason')}; "
                    f"disables {data.get('disable_date') or 'on an unspecified date'}")
    elif kind == "mas":
        data = fetch(f"https://itunes.apple.com/lookup?id={slug}&country=us")
        if not any(str(app.get("trackId")) == name for app in data["results"]):
            raise ValueError("not currently listed in the US Mac App Store")
    elif kind == "go":
        module = "/".join(quote(piece, safe="") for piece in name.split("/"))
        if not fetch(f"https://proxy.golang.org/{module}/@latest").get("Version"):
            raise ValueError("no Go module version found")
    elif kind == "npm":
        data = fetch(f"https://registry.npmjs.org/{slug}/latest")
        if data.get("name") != name or not data.get("version"):
            raise ValueError("no npm release found")
        if data.get("deprecated"):
            return f"npm deprecation: {data['deprecated']}"
    return None


def check(entry):
    path, kind, name = entry
    label = f"{path}: {kind} {name}"
    try:
        warning = verify(kind, name)
    except (ValueError, KeyError, URLError, TimeoutError) as error:
        return False, f"ERROR {label}: {error}"
    return True, f"WARNING {label}: {warning}" if warning else ""


def main():
    try:
        packages = list(entries())
    except ValueError as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 1
    arch = [entry for entry in packages if entry[1] == "arch"]
    public = [entry for entry in packages if entry[1] != "arch"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        other_results = [pool.submit(check, entry) for entry in public]
        # A failed API preflight should not trigger a request storm. The public
        # Arch mirror carries the official x86_64 databases as an alternative.
        try:
            if arch:
                arch_api_package(arch[0][2])
            arch_results = list(pool.map(check, arch))
        except (URLError, TimeoutError):
            arch_results = [(False, "") for _ in arch]
        if any(not ok for ok, _ in arch_results):
            try:
                index = arch_index()
            except (URLError, TimeoutError, tarfile.TarError, ValueError) as error:
                print(f"ERROR Arch sync database fallback: {error}", file=sys.stderr)
            else:
                print("Using the official Arch sync databases where the package API could not verify an entry.",
                      file=sys.stderr)
                arch_results = [
                    result if result[0] else
                    (True, "") if entry[2] in index else
                    (False, f"ERROR {entry[0]}: arch {entry[2]}: missing from official x86_64 databases")
                    for entry, result in zip(arch, arch_results)
                ]
        results = [future.result() for future in other_results] + arch_results
    for _, message in results:
        if message:
            print(message, file=sys.stderr)
    passed = sum(ok for ok, _ in results)
    print(f"Verified {passed}/{len(packages)} public entries. Skipped private Brewfile-Amzn.")
    return int(passed != len(packages))


if __name__ == "__main__":
    raise SystemExit(main())
