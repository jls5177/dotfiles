import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import time
import unittest
import uuid


ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "home/scripts/executable_yocto-clangd"


def write(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def executable(path):
    write(path, "#!/bin/sh\nexit 99\n").chmod(0o700)
    return path


class YoctoClangdTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / f".yocto-test-{uuid.uuid4().hex}"
        self.root.mkdir(mode=0o700)
        self.addCleanup(shutil.rmtree, self.root)
        self.cache = self.root / "cache with spaces"
        self.build = self.make_build("workspace one")
        self.env = dict(os.environ, XDG_CACHE_HOME=str(self.cache), HOME=str(self.root),
                        TMPDIR=str(self.root), PYTHONDONTWRITEBYTECODE="1")

    def make_build(self, workspace):
        root = self.root / workspace / "build" / "qemuarm64"
        (root / "conf").mkdir(parents=True)
        (root / "tmp").mkdir()
        return root

    def make_recipe(self, name="bmcweb", build=None, tmp="tmp", nested="", src="git", version="1.0"):
        build = build or self.build
        work = build / tmp / "work" / "cortex-a35-poky-linux" / name / version
        bdir = work / "build" / nested
        cc = executable(work / "recipe-sysroot-native/usr/bin/aarch64-poky-linux/aarch64-poky-linux-g++")
        source = write(work / src / "main source.cpp")
        db = bdir / "compile_commands.json"
        args = [cc.name, "-DNAME=a b", "-c", os.path.relpath(source, bdir)]
        entries = [{"file": args[-1], "directory": str(bdir), "arguments": args}]
        write(db, json.dumps(entries))
        return work, source, db, cc, entries

    def run_tool(self, *args, exit=0, env=None):
        result = subprocess.run([sys.executable, str(TOOL), *map(str, args)],
                                env=env or self.env, text=True, capture_output=True,
                                timeout=10)
        self.assertEqual(result.returncode, exit, result.stderr or result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def index(self, *names, build=None, exit=0):
        recipes = [value for name in names for value in ("--recipe", name)]
        return self.run_tool("index", build or self.build, *recipes, "--json", exit=exit)

    def resolve(self, path):
        return json.loads(self.run_tool("resolve", "--json", path).stdout)

    def status(self):
        return json.loads(self.run_tool("status", self.build, "--json").stdout)

    def read_scope(self, result):
        return json.loads((Path(result["database_dir"]) / "compile_commands.json").read_text())

    def test_normalizes_command_and_arguments_and_merges_by_recipe(self):
        _, source, db, cc, entries = self.make_recipe(nested="target build")
        first = entries[0]
        first["arguments"][1:1] = ["-Werror", "-Werror=format-security", "-Wconversion"]
        first["command"] = " ".join(map(shlex.quote, first.pop("arguments")))
        entries.append(dict(first, command=first["command"].replace("a b", "different")))
        write(db, json.dumps(entries))
        self.assertIn("bmcweb", self.run_tool("index", self.build, exit=1).stderr)
        run = json.loads(self.index("bmcweb", build=db).stdout)
        self.assertEqual(run["scopes"]["userspace"]["duplicates"][str(source)], ["bmcweb"] * 2)
        result = self.resolve(source)
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["query_drivers"], [str(cc)])
        self.assertEqual(self.read_scope(result), [
            {"directory": str(db.parent), "file": str(source),
             "arguments": [str(cc), "-Werror=format-security", "-Wconversion",
                           "-DNAME=a b", "-c", entries[0]["file"]]}])
        _, other, other_db, _, _ = self.make_recipe("phosphor-logging", src="sources-unpack/source")
        self.assertEqual(self.resolve(other)["state"], "unindexed")
        self.index("phosphor-logging")
        self.assertEqual({item["file"] for item in self.read_scope(self.resolve(other))},
                         {str(other), str(source)})
        other_db.unlink()
        self.index("phosphor-logging", exit=1)
        self.assertEqual([item["file"] for item in self.read_scope(self.resolve(source))],
                         [str(source)])

    def test_two_builds_and_symlink_protection(self):
        work, source, _, cc, _ = self.make_recipe()
        b2 = self.make_build("workspace two")
        _, other, _, other_cc, _ = self.make_recipe(build=b2, tmp="multiconfig/sim/tmp")
        header = write(work / "recipe-sysroot/usr/include/test.hpp")
        alias = self.root / "alias.hpp"
        alias.symlink_to(header)
        r = self.resolve(alias)
        self.assertEqual((r["state"], r["recipe"], r["protected"]), ("missing", "bmcweb", True))
        self.assertFalse(self.cache.exists())
        self.index("bmcweb")
        self.index("bmcweb", build=b2)
        r, second = self.resolve(alias), self.resolve(other)
        self.assertEqual(r["recipe_root"], str(source.parent))
        self.assertEqual(second["state"], "ok")
        self.assertNotEqual(r["database_dir"], second["database_dir"])
        self.assertEqual(r["query_drivers"], [str(cc)])
        self.assertEqual(second["query_drivers"], [str(other_cc)])
        plain = write(self.root / "ordinary.c")
        self.assertEqual(self.resolve(plain)["state"], "none")

    def test_stale_database_checkout_and_shards(self):
        work, source, db, _, entries = self.make_recipe(src="sources-unpack/source")
        self.index("bmcweb")
        initial = self.resolve(source)
        index = Path(initial["database_dir"]) / ".cache/clangd/index"
        stale_shard = write(index / (source.name + ".12345678ABCDEF01.idx"))
        entries[0]["arguments"].insert(1, "-DREBUILT")
        write(db, json.dumps(entries))
        self.assertEqual(self.resolve(source)["state"], "stale")
        self.assertEqual(self.status()["recipes"]["bmcweb"]["state"], "stale")
        self.index("bmcweb")
        self.assertFalse((Path(self.resolve(source)["database_dir"]) /
                          ".cache/clangd/index" / stale_shard.name).exists())
        self.assertIn("-DREBUILT", self.read_scope(self.resolve(source))[0]["arguments"])
        outside = self.root / "external checkout" / "bmcweb"
        file = write(outside / "lib" / "edit.cpp")
        (outside / "oe-workdir").symlink_to(work, target_is_directory=True)
        checkout = self.build / "workspace/sources/bmcweb"
        checkout.parent.mkdir(parents=True)
        checkout.symlink_to(outside, target_is_directory=True)
        for path in (checkout / "lib/edit.cpp", file):
            resolved = self.resolve(path)
            self.assertFalse(resolved["protected"])
            self.assertEqual((resolved["state"], resolved["recipe_root"]),
                             ("stale", str(outside)))
        self.index("bmcweb")
        r = self.resolve(file)
        self.assertEqual(r["state"], "unindexed")
        self.assertIn("not be built", r["reason"])
        db_entry = dict(entries[0], file=str(file))
        write(db, json.dumps([db_entry]))
        self.index("bmcweb")
        self.assertEqual(self.resolve(file)["state"], "ok")
        checkout.unlink()
        self.index("bmcweb")
        db.unlink()
        self.assertIn("removed", self.resolve(source)["reason"])

    def test_refresh_preserves_only_unchanged_shards(self):
        _, source, db, _, entries = self.make_recipe()
        _, other, other_db, _, other_entries = self.make_recipe("phosphor-logging")
        kept = other.with_name("other.cpp")
        other.rename(kept)
        other_entries[0]["file"] = str(kept)
        write(other_db, json.dumps(other_entries))
        removed_file = write(source.with_name("removed.cpp"))
        entries.append(dict(entries[0], file=str(removed_file)))
        write(db, json.dumps(entries))
        self.index("bmcweb", "phosphor-logging")
        previous = Path(self.resolve(source)["database_dir"]) / ".cache/clangd/index"
        suffix = ".12345678ABCDEF01.idx"
        changed = write(previous / (source.name + suffix), "stale")
        stable = write(previous / (kept.name + suffix), "reused")
        inode = stable.stat().st_ino
        header = write(previous / ("header.h" + suffix), "header")
        write(previous / (removed_file.name + suffix), "removed")
        write(previous / ("added.cpp" + suffix), "existing shard from a different context")
        write(previous / "temporary.idx", "not a shard")
        (previous / ("evil.cpp" + suffix)).symlink_to(stable)

        # Recreating a byte-identical database changes metadata, not its commands.
        new_db = write(db.with_suffix(".new"), db.read_text())
        new_db.replace(db)
        self.assertEqual(self.resolve(source)["state"], "ok")
        self.assertEqual(self.status()["recipes"]["bmcweb"]["state"], "indexed")
        entries[0]["arguments"].insert(1, "-DNEW_FLAGS")
        new_file = write(source.with_name("added.cpp"))
        entries[1] = dict(entries[0], file=str(new_file))
        write(db, json.dumps(entries))
        self.index("bmcweb")
        current = Path(self.resolve(source)["database_dir"]) / ".cache/clangd/index"
        self.assertEqual({p.name for p in current.iterdir()}, {stable.name, header.name})
        self.assertEqual((current / stable.name).stat().st_ino, inode)
        self.assertNotIn(changed.name, {p.name for p in current.iterdir()})
        self.assertEqual(self.resolve(kept)["state"], "ok")

    def test_client_lease_and_startup_grace_keep_old_generations(self):
        _, source, _, _, _ = self.make_recipe()
        self.index("bmcweb")
        first = Path(self.resolve(source)["database_dir"])
        self.index("bmcweb")
        live = Path(self.resolve(source)["database_dir"])
        lease = write(live / f".lease-{os.getpid()}")
        self.index("bmcweb")
        self.index("bmcweb")
        self.assertTrue(first.is_dir(), "a new generation without a lease needs startup grace")
        for generation in (first, live):
            for marker in (generation / "manifest.json", generation / ".retired", generation):
                if marker.exists():
                    os.utime(marker, (1, 1))
        self.index("bmcweb")
        self.assertFalse(first.exists())
        self.assertTrue((live / "compile_commands.json").is_file())
        lease.unlink()
        self.index("bmcweb")
        self.assertFalse(live.exists())

    def test_driver_hardlink_and_identical_replacement_keep_shards(self):
        _, source, _, cc, _ = self.make_recipe()
        self.index("bmcweb")
        old = Path(self.resolve(source)["database_dir"])
        shard = write(old / ".cache/clangd/index" / (source.name + ".12345678ABCDEF01.idx"))
        os.link(cc, self.root / "other recipe compiler")
        self.assertEqual(self.resolve(source)["state"], "ok")
        replacement = cc.with_suffix(".new")
        shutil.copyfile(cc, replacement)
        replacement.chmod(0o700)
        replacement.replace(cc)
        self.assertEqual(self.resolve(source)["state"], "ok")
        self.index("bmcweb")
        new = Path(self.resolve(source)["database_dir"])
        self.assertTrue((new / ".cache/clangd/index" / shard.name).is_file())
        cc.write_text("#!/bin/sh\nexit 98\n")
        self.assertEqual(self.resolve(source)["state"], "stale")

    def test_prefers_configured_version_and_then_devtool_workdir(self):
        old, _, db, _, entries = self.make_recipe()
        newer, _, newer_db, _, newer_entries = self.make_recipe(version="2.0")
        checkout = write(self.build / "workspace/sources/bmcweb/real.cpp")
        entries[0]["file"] = newer_entries[0]["file"] = str(checkout)
        write(db, json.dumps(entries))
        write(newer_db, json.dumps(newer_entries))
        old_log = write(old / "temp/log.do_configure")
        os.utime(old_log, (1, 1))
        write(newer / "temp/log.do_configure")
        self.index("bmcweb")
        self.assertEqual(self.read_scope(self.resolve(checkout))[0]["directory"], str(newer_db.parent))
        (checkout.parent / "oe-workdir").symlink_to(old, target_is_directory=True)
        self.index("bmcweb")
        self.assertEqual(self.read_scope(self.resolve(checkout))[0]["directory"], str(db.parent))

    def test_resolve_staleness_is_local_but_repair_includes_other_recipes(self):
        _, file, _, _, _ = self.make_recipe()
        _, other, db, _, entries = self.make_recipe("phosphor-logging")
        self.index("bmcweb", "phosphor-logging")
        entries[0]["arguments"].insert(1, "-DNEW_FLAGS")
        write(db, json.dumps(entries))
        clean, stale = self.resolve(file), self.resolve(other)
        self.assertEqual(clean["state"], "ok")
        self.assertEqual(stale["state"], "stale")
        self.assertEqual(clean["index_command"][3:], ["--recipe", "bmcweb", "--refresh-stale"])

    def test_automatic_refresh_drops_a_vanished_recipe_without_failing_requested_recipe(self):
        _, source, _, _, _ = self.make_recipe()
        vanished, _, _, _, _ = self.make_recipe("phosphor-logging")
        self.index("bmcweb", "phosphor-logging")
        previous = self.resolve(source)["database_dir"]
        shutil.rmtree(vanished)
        argv = self.resolve(source)["index_command"]
        result = self.run_tool(*argv[1:], "--json")
        published = json.loads(result.stdout)["scopes"]["userspace"]["database_dir"]
        self.assertNotEqual(published, previous)
        self.assertIn("phosphor-logging: dropped", result.stderr)
        self.assertEqual(self.resolve(source)["database_dir"], published)
        self.index("phosphor-logging", exit=1)

    def test_strips_wrappers_without_querying_them(self):
        _, source, db, cc, entries = self.make_recipe()
        entry = entries[0]
        wrapper = executable(self.root / "ccache")
        entry["arguments"][0:0] = [str(wrapper), "icecc", "distcc"]
        write(db, json.dumps(entries))
        self.index("bmcweb")
        self.assertEqual(self.resolve(source)["query_drivers"], [str(cc)])
        masquerade = self.root / cc.name
        masquerade.symlink_to(wrapper)
        entry["arguments"] = [str(masquerade), *entry["arguments"][4:]]
        write(db, json.dumps(entries))
        self.index("bmcweb")
        self.assertEqual(self.resolve(source)["query_drivers"], [str(cc)])

    def test_rejects_unapproved_compilers_and_replacement_symlinks(self):
        _, source, db, cc, entries = self.make_recipe()
        _, _, _, other, _ = self.make_recipe("phosphor-logging")
        outside = executable(self.root / "outside-g++")
        hostile = []
        for path in (other, outside, cc.with_name("g++[fake]")):
            hostile.append(dict(entries[0], arguments=[str(path), "-c", "any"]))
        write(db, json.dumps(hostile))
        result = self.index("bmcweb", exit=1)
        self.assertIn("outside approved sysroots", result.stderr)
        self.assertIn("passed exactly", result.stderr)
        self.assertEqual(self.status()["recipes"]["bmcweb"]["state"], "not-indexable")
        write(db, json.dumps(entries))
        self.assertEqual(self.status()["recipes"]["bmcweb"]["state"], "unindexed")
        self.index("bmcweb")
        cc.unlink()
        cc.symlink_to(outside)
        response = self.resolve(source)
        self.assertEqual((response["state"], response["query_drivers"]), ("stale", []))
        self.assertIn("outside approved sysroots", self.index("bmcweb", exit=1).stderr)

    def test_all_skips_non_target_and_reports_unbuilt_reasons(self):
        for name in ("bmcweb", "bmcweb-native", "nativesdk-bmcweb", "gcc-cross-aarch64"):
            self.make_recipe(name)
        work, _, db, _, _ = self.make_recipe("make-demo")
        db.unlink()
        write(work / "temp/log.do_compile")
        write(self.build / "workspace/sources/draft/file.c")
        self.make_recipe("unknown-demo")[2].unlink()
        self.run_tool("index", self.build, "--all", "--json")
        recipes = self.status()["recipes"]
        self.assertEqual(set(recipes), {"bmcweb", "make-demo", "draft", "unknown-demo"})
        self.assertEqual(recipes["bmcweb"]["state"], "indexed")
        for name, reason in [("make-demo", "probably Make or Autotools"),
                             ("draft", "Not built"), ("unknown-demo", "Unknown")]:
            self.assertEqual(recipes[name]["state"], "not-indexable")
            self.assertIn(reason, recipes[name]["reason"])

    def test_cache_redirect_into_build_is_rejected(self):
        self.make_recipe()
        self.cache.mkdir()
        (self.cache / "yocto-clangd").symlink_to(self.build / "conf", target_is_directory=True)
        result = self.index("bmcweb", exit=1)
        self.assertIn("outside the build", result.stderr)
        self.assertEqual(list((self.build / "conf").iterdir()), [])

    def make_kernel(self):
        work, _, _, cc, _ = self.make_recipe("linux-demo")
        obj = work / "linux-qemuarm64-build"
        write(obj / ".config", "# generated\n")
        cmd = write(obj / "drivers/.demo.o.cmd", "command line\n")
        root = self.build / "tmp/work-shared/qemuarm64/kernel-source"
        source = write(root / "drivers/demo.c")
        header = write(root / "include/demo.h")
        (obj / "source").symlink_to(root, target_is_directory=True)
        write(root / "scripts/clang-tools/gen_compile_commands.py", f"""
import argparse, json, os, time
from pathlib import Path
p = argparse.ArgumentParser()
p.add_argument('-d')
p.add_argument('-o')
p.add_argument('path')
a = p.parse_args()
assert a.path == a.d == {str(obj)!r}
assert Path(a.path) not in Path(a.o).parents
marker = os.environ.get('TEST_GENERATOR_MARKER')
if marker:
    Path(marker).touch()
    time.sleep(25)
entries = [{{'directory': a.d, 'file': {str(source)!r}, 'arguments': [
    {cc.name!r}, '-mabi=lp64', '-nostdinc', '-fconserve-stack', '-I./include',
    '-I' + os.path.relpath({str(root / "arch")!r}, a.d), '-isystem', 'source/lib', '-Isource/net', '-I' + {str(root / "include")!r}, '-DOTHER=' + {str(root)!r} + '-old', '-c', {str(source)!r}
]}}]
entries.append(dict(entries[0], arguments=['gcc', '-c', {str(source)!r}]))
Path(a.o).write_text(json.dumps(entries))
""")
        return obj, cmd, source, header

    def set_version(self, tree, version):
        numbers = zip(("VERSION", "PATCHLEVEL", "SUBLEVEL"), version.split("."))
        write(tree / "Kbuild")
        write(tree / "Makefile", "# SPDX\n" + "".join(f"{name} = {value}\n" for name, value in numbers))

    def make_checkout(self, path, version="6.1.51"):
        checkout = self.root / path
        write(checkout / "drivers/demo.c")
        write(checkout / "drivers/new.c")
        write(checkout / "include/demo.h")
        self.set_version(checkout, version)
        return checkout

    def test_kernel_checkout_uses_the_settings_of_a_matching_build(self):
        obj, cmd, source, _ = self.make_kernel()
        kernel = source.parents[1]
        self.set_version(kernel, "6.1.51")
        self.assertEqual(self.resolve(self.make_checkout("workspace one/unbuilt") / "drivers/demo.c")["choices"], [],
                         "offered a build that does not say what it compiled")
        write(obj / "include/config/kernel.release", "6.1.51-demo\n")
        checkout = self.make_checkout("workspace one/linux tree", "6.1.60")
        files = sorted(checkout.rglob("*"))
        r = self.resolve(checkout / "drivers/new.c")
        self.assertEqual((r["state"], r["build"], r["source"], r["protected"]),
                         ("missing", str(self.build), str(checkout), False))
        self.assertEqual(r["index_command"][1:], ["index", str(obj), "--kernel", "--source", str(checkout)])
        self.assertEqual(self.run_tool(*r["index_command"][1:]).stderr, "", "host tools caused a warning")
        for name in ("drivers/demo.c", "drivers/new.c", "include/demo.h"):
            r = self.resolve(checkout / name)
            self.assertEqual((r["state"], r["scope"], r["kernel_root"]), ("ok", "kernel", str(checkout)))
        entry, = self.read_scope(r)
        self.assertEqual((entry["file"], entry["directory"]), (str(checkout / "drivers/demo.c"), str(obj)))
        self.assertIn("-I./include", entry["arguments"], "generated headers come from the build")
        self.assertIn(f"-I{checkout}/include", entry["arguments"])
        for argument in (f"-I{checkout}/arch", f"{checkout}/lib", f"-I{checkout}/net"):
            self.assertIn(argument, entry["arguments"], "a relative path still leads to the build's tree")
        self.assertIn(f"-DOTHER={kernel}-old", entry["arguments"], "a longer name was rewritten")
        self.assertIn(str(self.build), entry["arguments"][0])
        self.assertEqual(sorted(checkout.rglob("*")), files, "the checkout was changed")
        self.assertEqual(self.resolve(source)["state"], "missing", "the build's own kernel index is separate")

        write(cmd, "different command\n")
        self.assertEqual(self.resolve(checkout / "drivers/demo.c")["state"], "stale")
        self.set_version(checkout, "6.18.0")
        r = self.resolve(checkout / "drivers/demo.c")
        self.assertEqual((r["state"], r["index_command"], r["database_dir"]), ("missing", None, None))
        self.assertIn("6.18", r["reason"])
        self.assertIn("would not fit", self.run_tool("index", obj, "--kernel", "--source", checkout, exit=1).stderr)
        self.assertIn("leave out --source", self.run_tool("index", obj, "--kernel", "--source", kernel, exit=1).stderr)
        self.run_tool("index", obj, "--recipe", "x", "--source", checkout, exit=1)

    def test_kernel_checkout_offers_builds_and_leaves_ordinary_trees_alone(self):
        alone = self.make_checkout("elsewhere/linux")
        r = self.resolve(alone / "drivers/demo.c")
        self.assertEqual((r["state"], r["build"], r["choices"]), ("none", None, []))
        self.assertIn("--source", r["reason"])
        first = self.build
        checkout = self.make_checkout("workspace one/linux")
        objects = []
        for name, version in (("qemuarm64", "6.1.51"), ("newer", "6.1.99"), ("other", "6.18.1")):
            self.build = first.parent / name
            (self.build / "conf").mkdir(parents=True, exist_ok=True)
            (self.build / "tmp").mkdir(exist_ok=True)
            obj, _, source, _ = self.make_kernel()
            self.set_version(source.parents[1], version)
            if name == "other":
                write(obj / "include/config/kernel.release", version + "\n")
            else:
                write(obj / "include/generated/utsrelease.h", f'#define UTS_RELEASE "{version}-demo"\n')
            objects.append((obj, source.parents[1]))
        r = self.resolve(checkout / "drivers/demo.c")
        self.assertEqual([(c["kernel"], c["object"]) for c in r["choices"]],
                         [("6.1.51", str(objects[0][0])), ("6.1.99", str(objects[1][0]))])
        self.assertIsNone(r["index_command"])
        self.run_tool("index", objects[1][0], "--kernel", "--source", checkout)
        r = self.resolve(checkout / "drivers/demo.c")
        self.assertEqual((r["state"], r["build"], r["choices"]), ("ok", str(first.parent / "newer"), []))
        again = json.loads(self.run_tool("resolve", "--choices", "--json", checkout / "drivers/demo.c").stdout)
        self.assertEqual(len(again["choices"]), 2)
        shutil.rmtree(self.cache)
        write(checkout / ".git/config", f'[remote "origin"]\n\turl = {objects[1][1]}\n')
        r = self.resolve(checkout / "drivers/demo.c")
        self.assertEqual((r["build"], r["choices"]), (str(first.parent / "newer"), []), "cloned from this build")
        again = json.loads(self.run_tool("resolve", "--choices", "--json", checkout / "drivers/demo.c").stdout)
        self.assertEqual([c["kernel"] for c in again["choices"]], ["6.1.99", "6.1.51"])
        self.run_tool("index", objects[1][0], "--kernel", "--source", checkout)
        shutil.rmtree(objects[1][0])
        r = self.resolve(checkout / "drivers/demo.c")
        self.assertEqual((r["state"], r["build"]), ("missing", str(first)), "its build is gone")

        # The build uses this very tree, which then moves to another version without a rebuild.
        write(objects[0][0] / "include/config/kernel.release", "6.1.51-demo\n")
        self.run_tool("index", objects[0][0], "--kernel", "--source", checkout)
        self.set_version(objects[0][1], "6.18.0")
        self.assertEqual(self.resolve(checkout / "drivers/demo.c")["state"], "ok", "still what was built")
        self.set_version(checkout, "6.18.0")
        self.assertNotEqual(self.resolve(checkout / "drivers/demo.c")["build"], str(first))
        self.set_version(checkout, "6.1.51")
        database = write(checkout / "compile_commands.json", "[]")
        self.assertEqual(self.resolve(checkout / "drivers/demo.c")["state"], "none", "its own commands come first")
        database.unlink()

        link = first.parents[1] / "linked"
        self.make_build("elsewhere")
        link.symlink_to(self.make_checkout("elsewhere/linked tree"), target_is_directory=True)
        self.assertEqual(self.resolve(link / "drivers/demo.c")["build"], str(first), "found through the link")
        own = self.make_checkout("workspace one/configured")
        write(own / "compile_commands.json", "[]")
        self.assertEqual(self.resolve(own / "drivers/demo.c")["state"], "none")

    def test_kernel_picks_the_object_directory_for_each_tree(self):
        """A recipe update leaves the old object directory; a devtool checkout can still match it."""
        old, _, source, _ = self.make_kernel()
        kernel = source.parents[1]
        generator = kernel / "scripts/clang-tools/gen_compile_commands.py"
        write(old / "include/config/kernel.release", "6.1.51-old\n")
        os.utime(old / ".config", (2_000_000_000, 2_000_000_000))
        work = old.parent.with_name("2.0")
        shutil.copytree(old.parent, work, symlinks=True)
        new = work / old.name
        write(new / "include/config/kernel.release", "6.1.193-new\n")
        os.utime(new / ".config", (1_000_000_000, 1_000_000_000))
        text = generator.read_text().replace(f"assert a.path == a.d == {str(old)!r}", "assert a.path == a.d")
        write(generator, text.replace(str(old.parent), "@@").replace("'@@", "a.d + '/..").replace("@@", str(new.parent)))
        self.set_version(kernel, "6.1.193")
        checkout = self.make_checkout("workspace one/build/qemuarm64/workspace/sources/linux-demo", "6.1.51")

        r = self.resolve(source)
        self.assertEqual(r["index_command"][1:], ["index", str(new), "--kernel"])
        self.run_tool("index", self.build, "--kernel")
        r = self.resolve(source)
        self.assertEqual((r["state"], self.read_scope(r)[0]["directory"]), ("ok", str(new)))

        r = self.resolve(checkout / "drivers/demo.c")
        self.assertEqual((r["state"], r["source"], r["protected"]), ("missing", str(checkout), False))
        self.assertEqual(r["index_command"][2], str(old))
        self.run_tool(*r["index_command"][1:])
        r = self.resolve(checkout / "drivers/demo.c")
        entry, = self.read_scope(r)
        self.assertEqual((r["state"], entry["file"], entry["directory"]),
                         ("ok", str(checkout / "drivers/demo.c"), str(old)))
        self.assertEqual(self.resolve(source)["state"], "ok", "the two indexes replaced each other")

        # A compatible version is better than a newer build of another one.
        write(new / "include/config/kernel.release", "6.18.1-new\n")
        os.utime(old / ".config", (500_000_000, 500_000_000))
        self.assertEqual(self.resolve(source)["index_command"][2], str(old))
        write(new / "include/config/kernel.release", "6.1.193-new\n")

        # A second tree of the same build, as with multiconfig, does not compete with the first.
        other = self.build / "tmp-b"
        shutil.copytree(self.build / "tmp", other, symlinks=True)
        workdir = other / old.parent.relative_to(self.build / "tmp")
        write(workdir / old.name / "include/config/kernel.release", "6.1.51-b\n")
        (checkout / "oe-workdir").symlink_to(workdir)
        shutil.rmtree(self.cache)
        r = self.resolve(checkout / "drivers/demo.c")
        self.assertEqual((r["choices"], r["index_command"][2]), ([], str(workdir / old.name)))
        self.run_tool("index", self.build, "--kernel", "--source", checkout)
        self.assertEqual(self.resolve(checkout / "drivers/demo.c")["state"], "ok", "indexed another build")

        # A build named explicitly wins over devtool's, also through a symlink.
        real = old.rename(self.build / "moved-object")
        old.symlink_to(real)
        self.run_tool("index", old, "--kernel", "--source", checkout)
        r = self.resolve(checkout / "drivers/demo.c")
        manifest = json.loads((Path(r["database_dir"]) / "manifest.json").read_text())
        self.assertEqual(manifest["kernel"]["object"], str(old))
        old.unlink()
        real.rename(old)
        self.run_tool("index", self.build, "--kernel", "--source", checkout)
        r = self.resolve(checkout / "drivers/demo.c")
        self.assertEqual((r["state"], r["index_command"][2]), ("ok", str(workdir / old.name)))
        self.run_tool("index", old, "--kernel", "--source", checkout)
        write(new / "include/config/kernel.release", "6.18.1-new\n")
        (checkout / "oe-workdir").unlink()
        (checkout / "oe-workdir").symlink_to(new.parent)
        r = self.resolve(checkout / "drivers/demo.c")
        self.assertEqual((r["state"], r["index_command"][2]), ("stale", str(old)), "offered an incompatible kernel")
        self.run_tool(*r["index_command"][1:])
        self.assertEqual(self.resolve(checkout / "drivers/demo.c")["state"], "ok", "indexing did not settle it")
        write(new / "include/config/kernel.release", "6.1.193-new\n")
        shutil.rmtree(other)
        (checkout / "oe-workdir").unlink()

        # A checkout elsewhere notices when the build it borrows from is updated.
        distant = self.make_checkout("elsewhere/linux", "6.1.193")
        self.run_tool("index", old, "--kernel", "--source", distant)
        r = self.resolve(distant / "drivers/demo.c")
        self.assertEqual((r["state"], r["index_command"][2]), ("stale", str(new)))

        # After another update, the index of the previous version is out of date.
        self.run_tool("index", old, "--kernel")
        r = self.resolve(source)
        self.assertEqual((r["state"], r["index_command"][2]), ("stale", str(new)))
        self.run_tool(*r["index_command"][1:])
        self.assertEqual(self.resolve(source)["state"], "ok")

        # A checkout that is only a link to the build's own tree is that tree.
        shutil.rmtree(checkout)
        checkout.symlink_to(kernel, target_is_directory=True)
        r = self.resolve(checkout / "drivers/demo.c")
        self.assertNotIn("--source", r["index_command"])
        self.run_tool(*r["index_command"][1:])

    def test_kernel_separate_scope_and_detects_build_changes(self):
        _, user, _, _, _ = self.make_recipe()
        obj, cmd, source, header = self.make_kernel()
        self.index("bmcweb")
        self.run_tool("index", obj, "--kernel")
        r = self.resolve(header)
        self.assertEqual((r["scope"], r["recipe"], r["state"], r["protected"]),
                         ("kernel", "linux-demo", "ok", True))
        self.assertEqual(r["kernel_root"], str(source.parents[1]))
        self.assertEqual(self.resolve(cmd)["scope"], "kernel")
        args = self.read_scope(r)[0]["arguments"]
        self.assertNotIn("-mabi=lp64", args)
        self.assertIn("-nostdinc", args)
        self.assertIn("-fconserve-stack", args)
        self.assertNotEqual(r["database_dir"], self.resolve(user)["database_dir"])
        index = Path(r["database_dir"]) / ".cache/clangd/index"
        shard = write(index / (source.name + ".12345678ABCDEF01.idx"), "kernel")
        inode = shard.stat().st_ino
        write(cmd, "command line\nnew dependency listing\n")
        self.assertEqual(self.resolve(header)["state"], "ok")
        self.run_tool("index", obj, "--kernel")
        current = Path(self.resolve(header)["database_dir"]) / ".cache/clangd/index"
        self.assertEqual((current / shard.name).stat().st_ino, inode)
        write(cmd, "different command\n")
        self.assertEqual(self.resolve(header)["state"], "stale")
        self.assertEqual(self.status()["scopes"]["kernel"]["state"], "stale")

    def test_killed_writer_keeps_old_generation_and_lock_is_released(self):
        obj, _, source, _ = self.make_kernel()
        self.run_tool("index", obj, "--kernel")
        previous = self.resolve(source)["database_dir"]
        marker = self.root / "generator-ready"
        waiter = subprocess.Popen(
            [sys.executable, str(TOOL), "index", str(obj), "--kernel"],
            env=dict(self.env, TEST_GENERATOR_MARKER=str(marker)),
            start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < deadline and waiter.poll() is None:
                time.sleep(0.02)
            self.assertTrue(marker.exists(), "index never reached generator")
            self.assertIn("another index run", self.run_tool("index", obj, "--kernel", exit=1).stderr)
            self.assertEqual(self.resolve(source)["database_dir"], previous)
        finally:
            if waiter.poll() is None:
                os.killpg(waiter.pid, signal.SIGKILL)
            waiter.wait(timeout=5)
        self.assertEqual(self.resolve(source)["database_dir"], previous)
        self.run_tool("index", obj, "--kernel")
        current = Path(self.resolve(source)["database_dir"])
        self.assertNotEqual(str(current), previous)
        self.assertEqual(set(current.parent.glob(".kernel-*")), {Path(previous), current})


    def test_sources_links_each_recipe_to_its_patched_source(self):
        work = self.build / "tmp/work"
        arm, other = work / "arm-poky-linux", work / "mips-poky-linux"
        layouts = {
            "from-git": "1.0/git/main.c", "tarball": "2.1/tarball-2.1/main.c", "new-git": "1/sources-unpack/git/main.c",
            "local": "1/sources/main.c", "custom": "1/src/main.c",
        }
        for recipe, path in layouts.items():
            write(arm / recipe / path)
            write(arm / recipe / path.split("/")[0] / "image/usr/bin/output")
        write(arm / "tarball/2.1/sources-unpack/fix.patch")
        write(other / "from-git/1.0/git/main.c")
        flat = arm / "flat/1"
        for name in ("tool name.c", "build/x.o", "temp/log", "autom4te.cache/a", "tool.o"):
            write(flat / name)
        write(flat / "tool").write_bytes(b"\x7fELFbinary")
        for path in ("zlib-native/1/git/a.c", "restored-from-cache/1/temp/log", "image/1/rootfs/etc/x",
                     "libgcc/1/gcc-14/x"):
            write(arm / path)
        checkout = write(self.build / "workspace/sources/from-git/main.c").parent

        def publish():
            result = json.loads(self.run_tool("sources", self.build, "--json").stdout)
            listed = Path(result["list"]).read_bytes().decode().split("\0")[:-1]
            return Path(result["directory"]), result["recipes"], listed

        farm, recipes, listed = publish()
        self.assertEqual(recipes, sorted([*layouts, "flat"]))
        self.assertEqual((farm / "from-git").resolve(), checkout.resolve())
        for recipe in set(layouts) - {"from-git"}:
            self.assertEqual((farm / recipe / "main.c").resolve(), (arm / recipe / layouts[recipe]).resolve())
        self.assertEqual([p.name for p in (farm / "flat").iterdir()], ["tool name.c"])
        self.assertIn("flat/tool name.c", listed)

        # Refreshing follows changes and never removes anything outside the link directory.
        shutil.rmtree(checkout)
        shutil.rmtree(arm / "local")
        (flat / "tool name.c").rename(flat / "renamed.c")
        farm, recipes, _ = publish()
        self.assertNotIn("local", recipes)
        self.assertFalse(os.path.lexists(farm / "local"))
        self.assertEqual((farm / "from-git").resolve(), (arm / "from-git/1.0/git").resolve())
        self.assertEqual([p.name for p in (farm / "flat").iterdir()], ["renamed.c"])
        # Files that someone put in the link directory, or links in its place, are left alone.
        stray = write(farm / "flat/notes.txt")
        self.assertIn("unexpected content", self.run_tool("sources", self.build, exit=1).stderr)
        self.assertTrue(stray.is_file())
        stray.unlink()
        shutil.rmtree(flat)
        publish()
        self.assertFalse((farm / "flat").exists())
        self.assertTrue((arm / "custom/1/src/main.c").is_file())
        shutil.rmtree(farm)
        elsewhere = write(self.root / "elsewhere/keep.txt")
        farm.symlink_to(elsewhere.parent, target_is_directory=True)
        self.assertIn("must not be a link", self.run_tool("sources", self.build, exit=1).stderr)
        self.assertTrue(elsewhere.is_file())

    def test_sources_handles_partial_and_unreadable_recipes(self):
        work = self.build / "tmp/work/board-poky-linux"
        for path in ("mixed/1/main.c", "mixed/1/include/a.h", "unpacked/1/sources-unpack/main.c",
                     "unpacked/1/sources-unpack/include/a.h", "good/1/git/a.c", "good/1/image/x",
                     "linux-acme/6/linux-board-build/Makefile", "linux-firmware/1/git/WHENCE",
                     "helper/1/upstream-1/main.c", "helper/1/sources-unpack/helper.sh",
                     "tree/1/CMakeLists.txt", "tree/1/src/main.c",
                     "bus/1/main.c", "bus/1/i2c/bus.c", "bus/1/spi/bus.c"):
            write(work / path)
        kernel = write(self.build / "tmp/work-shared/board/kernel-source/Kbuild").parent
        blocked = work / "good/1/image"
        blocked.chmod(0)
        self.addCleanup(blocked.chmod, 0o700)
        farm = Path(json.loads(self.run_tool("sources", self.build, "--json").stdout)["directory"])
        self.assertEqual({p.name for p in (farm / "mixed").iterdir()}, {"main.c", "include"})
        self.assertEqual((farm / "unpacked").resolve(), (work / "unpacked/1/sources-unpack").resolve())
        self.assertEqual((farm / "good").resolve(), (work / "good/1/git").resolve())
        self.assertEqual((farm / "linux-acme").resolve(), kernel.resolve(), "unconfigured kernel")
        self.assertEqual((farm / "linux-firmware").resolve(), (work / "linux-firmware/1/git").resolve())
        self.assertEqual((farm / "helper").resolve(), (work / "helper/1/upstream-1").resolve())
        self.assertEqual({p.name for p in (farm / "tree").iterdir()}, {"CMakeLists.txt", "src"})
        self.assertEqual({p.name for p in (farm / "bus").iterdir()}, {"main.c", "i2c", "spi"})


if __name__ == "__main__":
    unittest.main()
