"""Indexed imports behave exactly like Python's own, only without the syscalls."""

import importlib.util
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from support import IMPORTER, PTH, pack, run, write
from nix_importer import SITE


class ImporterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls.temporary.name).resolve()
        cls.site = cls.tmp / "site"
        cls.other = cls.tmp / "other"
        cls.override = cls.tmp / "override"

        write(cls.site / "fixture/__init__.py", 'VALUE = "indexed package"\n')
        write(
            cls.site / "fixture/child.py",
            '''
            def compute(value=40):
                """Return a predictable test value."""
                return value + 2
            ''',
        )
        write(cls.site / "fixture/data/payload.txt", "resource payload\n")
        write(cls.site / "__init__.py", "VALUE = 'top-level __init__'\n")
        # A module shadowed by a package of its name, and one hiding a
        # directory of its name that is no package.
        write(cls.site / "shadowed.py", "VALUE = 'module'\n")
        write(cls.site / "shadowed/__init__.py", "VALUE = 'package'\n")
        write(cls.site / "portion.py", "VALUE = 'module'\n")
        write(cls.site / "portion/leaf.py", "VALUE = 'leaf'\n")
        write(
            cls.site / "fixture-1.2.3.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: fixture\nVersion: 1.2.3\n",
        )
        write(cls.site / "fixture-1.2.3.dist-info/entry_points.txt", "[fixture.plugins]\nchild = fixture.child\n")
        write(cls.site / "fixture-1.2.3.dist-info/top_level.txt", "fixture\n")
        write(cls.site / "fixture-1.2.3.dist-info/licenses/LICENSE", "MIT\r\nlicense\n")
        write(cls.override / "mutable-0.1.dist-info/METADATA", "Metadata-Version: 2.1\nName: mutable\nVersion: 0.1\n")
        # A package behind a chain of symlinks and a directory merged file by
        # file, as buildEnv lays out an environment.
        cls.store = cls.tmp / "store"
        write(cls.store / "chained/__init__.py", "VALUE = 'chained'\n")
        write(cls.store / "chained/deep/leaf.py", "VALUE = 'leaf'\n")
        (cls.tmp / "link").symlink_to(cls.store)
        (cls.site / "chained").symlink_to(cls.tmp / "link/chained")
        write(cls.store / "merged/one.py", "VALUE = 'one'\n")
        write(cls.site / "merged/two.py", "VALUE = 'two'\n")
        (cls.site / "merged/one.py").symlink_to(cls.tmp / "link/merged/one.py")
        write(cls.site / "namespace/first.py", "VALUE = 'first'\n")
        write(cls.other / "namespace/second.py", "VALUE = 'second'\n")
        write(cls.override / "namespace/mutable.py", "VALUE = 'mutable'\n")
        write(cls.site / "errno.py", "WRONG_LOADER = True\n")
        write(cls.site / "stat.py", "WRONG_LOADER = True\n")
        write(cls.site / "broken.py", "def invalid syntax(:\n")
        write(cls.site / "optimized.py", 'DEBUG = __debug__\n')
        for name in ("priority", "runtime", "zipped"):
            write(cls.site / f"{name}.py", "SOURCE = 'index'\n")
            write(cls.override / f"{name}.py", "SOURCE = 'override'\n")

        extension = Path(importlib.util.find_spec("_csv").origin)
        cls.extension = cls.site / extension.name
        shutil.copy2(extension, cls.extension)
        shutil.copy2(extension, cls.override / extension.name)
        # A package whose __init__ is an extension module.
        cls.extension_init = cls.site / "extpkg" / ("__init__" + extension.name.removeprefix("_csv"))
        cls.extension_init.parent.mkdir()
        shutil.copy2(extension, cls.extension_init)
        cls.zip = cls.tmp / "override.zip"
        with zipfile.ZipFile(cls.zip, "w") as archive:
            archive.writestr("zipped.py", "SOURCE = 'zip'\n")

        cls.index = cls.tmp / "site.idx"
        cls.other_index = cls.tmp / "other.idx"
        pack(cls.tmp, "site", cls.index)
        pack(cls.tmp, "other", cls.other_index)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def run_indexed(self, source, **kwargs):
        kwargs.setdefault("indexes", [self.index, self.other_index])
        kwargs.setdefault("path", [self.site, self.other])
        return run(source, **kwargs)

    def test_package_attributes_subimports_and_inspection(self):
        self.run_indexed(
            f"""
            import inspect, os, pkgutil, nix_importer
            import fixture
            from fixture import child

            assert fixture.VALUE == "indexed package"
            assert child.compute() == 42
            assert list(fixture.__path__) == [{str(self.site / "fixture")!r}]
            assert isinstance(fixture.__loader__, nix_importer.Loader)
            assert child.compute.__code__.co_filename == child.__file__
            assert "predictable" in inspect.getsource(child.compute)
            assert [m.name for m in pkgutil.iter_modules(fixture.__path__)] == ["child"]
            assert ("fixture", True) in [(m.name, m.ispkg) for m in pkgutil.iter_modules([{str(self.site)!r}])]
            """
        )

    def test_init_is_a_module_in_its_own_right(self):
        # As in CPython, pkg.__init__ is a module of its own sharing the
        # package's file, and an __init__ at the root is the module __init__.
        self.run_indexed(
            f"""
            import importlib.machinery, importlib.util, sys, nix_importer
            import fixture, fixture.__init__, __init__
            init = sys.modules["fixture.__init__"]
            assert init is not fixture and init.VALUE == fixture.VALUE
            assert init.__file__ == fixture.__file__ and not hasattr(init, "__path__")
            assert isinstance(init.__loader__, nix_importer.Loader)
            assert __init__.VALUE == "top-level __init__" and __init__.__file__ == {str(self.site / "__init__.py")!r}
            assert isinstance(__init__.__loader__, nix_importer.Loader)
            # An extension __init__, which its loader alone would call a package.
            assert importlib.util.find_spec("extpkg").submodule_search_locations == [{str(self.site / "extpkg")!r}]
            spec = importlib.machinery.PathFinder.find_spec("extpkg.__init__", [{str(self.site / "extpkg")!r}])
            assert spec.origin == {str(self.extension_init)!r} and spec.submodule_search_locations is None, spec
            """
        )

    def test_packages_precede_modules_which_precede_namespace_portions(self):
        # FileFinder's order between a directory and a file of one name.
        self.run_indexed(
            f"""
            import shadowed, portion
            assert shadowed.VALUE == "package" and list(shadowed.__path__) == [{str(self.site / "shadowed")!r}]
            assert portion.VALUE == "module" and not hasattr(portion, "__path__")
            """
        )

    def test_resources(self):
        self.run_indexed(
            """
            from importlib import resources
            import fixture

            assert resources.files(fixture).joinpath("data", "payload.txt").read_text() == "resource payload\\n"
            """
        )

    def test_paths_of_found_modules_are_answered_from_the_index(self):
        # inspect.getmodule resolves the real path of every imported module,
        # which walks every symlink of an environment; the index knows them.
        self.run_indexed(
            f"""
            import inspect, os, fixture.child, chained.deep.leaf, merged.one, merged.two
            real = {{
                fixture.child: {str(self.site / "fixture/child.py")!r},
                chained: {str(self.store / "chained/__init__.py")!r},
                chained.deep.leaf: {str(self.store / "chained/deep/leaf.py")!r},
                merged.one: {str(self.store / "merged/one.py")!r},
                merged.two: {str(self.site / "merged/two.py")!r},
            }}
            spy(os, "stat", "lstat", "readlink", prefix={str(self.site)!r})
            for module, path in real.items():
                assert os.path.exists(module.__file__) and os.path.realpath(module.__file__) == path, module
            assert inspect.getmodule(fixture.child.compute.__code__) is fixture.child  # scans every module
            assert not touched, touched
            assert not os.path.exists({str(self.site / "fixture/missing.py")!r}) and touched
            """
        )

    def test_modules_imported_before_installation_are_covered(self):
        self.run_indexed(
            f"""
            import os, fixture, nix_importer
            nix_importer.install({str(self.index)!r})
            spy(os, "stat", "lstat", "readlink", prefix={str(self.site)!r})
            assert os.path.realpath(fixture.__file__) == {str(self.site / "fixture/__init__.py")!r}
            assert not touched, touched
            """,
            indexes=[],
        )

    def test_distribution_metadata_is_read_from_the_index(self):
        # The distributions of an indexed directory come from the index, in
        # sys.path order with those of other directories, which are scanned.
        self.run_indexed(
            f"""
            import io, os, pathlib
            from importlib import metadata
            spy(os, "stat", "listdir", prefix={str(self.site)!r})
            spy(io, "open", prefix={str(self.site)!r})
            assert metadata.version("fixture") == "1.2.3"
            assert metadata.version("Fixture") == "1.2.3"
            assert [d.metadata["Name"] for d in metadata.distributions()] == ["mutable", "fixture"]
            assert metadata.packages_distributions() == {{"fixture": ["fixture"]}}
            (plugin,) = metadata.entry_points(group="fixture.plugins")
            assert plugin.name == "child" and plugin.load().compute() == 42 and plugin.dist.version == "1.2.3"
            fixture = metadata.distribution("fixture")
            assert fixture.read_text("licenses/LICENSE") == "MIT\\nlicense\\n"
            assert fixture.read_text("RECORD") is None and fixture.files is None
            assert fixture.locate_file("fixture/child.py") == pathlib.Path({str(self.site / "fixture/child.py")!r})
            assert str(fixture._path) == {str(self.site / "fixture-1.2.3.dist-info")!r}
            assert not touched, touched
            try:
                metadata.version("missing")
            except metadata.PackageNotFoundError:
                pass
            """,
            env={"PYTHONPATH": str(self.override)},
        )

    def test_source_lines_of_found_modules_are_not_revalidated(self):
        # linecache checks a cached file's size and mtime on every use;
        # files in an index cannot change, files elsewhere are still checked.
        self.run_indexed(
            f"""
            import inspect, linecache, os, fixture.child, namespace.mutable
            first = inspect.getsourcelines(fixture.child.compute)
            spy(os, "stat", prefix={str(self.site)!r})
            assert inspect.getsourcelines(fixture.child.compute) == first
            linecache.checkcache()
            assert not touched, touched
            assert inspect.getsource(namespace.mutable) == "VALUE = 'mutable'\\n"
            with open(namespace.mutable.__file__, "w") as handle:
                handle.write("VALUE = 'changed'\\n")
            assert inspect.getsource(namespace.mutable) == "VALUE = 'changed'\\n"
            """,
            path=[self.site, self.other, self.override],
        )

    def test_namespace_portions_merge_across_indexes_and_pythonpath(self):
        self.run_indexed(
            f"""
            import namespace, namespace.first, namespace.second, namespace.mutable
            assert sorted(namespace.__path__) == sorted([
                {str(self.site / "namespace")!r},
                {str(self.other / "namespace")!r},
                {str(self.override / "namespace")!r},
            ]), list(namespace.__path__)
            assert (namespace.first.VALUE, namespace.second.VALUE, namespace.mutable.VALUE) == ("first", "second", "mutable")
            """,
            path=[self.site, self.other, self.override],
        )

    def test_builtin_and_frozen_finders_keep_precedence(self):
        self.run_indexed(
            """
            import importlib, importlib.machinery, sys
            sys.modules.pop("errno", None)
            errno = importlib.import_module("errno")
            assert errno.__spec__.origin == "built-in" and not hasattr(errno, "WRONG_LOADER")
            if importlib.machinery.FrozenImporter.find_spec("stat") is not None:
                sys.modules.pop("stat", None)
                assert importlib.import_module("stat").__spec__.origin == "frozen"
            """
        )

    def test_pythonpath_entries_keep_priority(self):
        self.run_indexed(
            """
            import priority, nix_importer
            assert priority.SOURCE == "override"
            assert not isinstance(priority.__loader__, nix_importer.Loader)
            """,
            env={"PYTHONPATH": str(self.override)},
        )

    def test_indexed_root_named_by_pythonpath_is_accelerated(self):
        self.run_indexed(
            """
            import priority, nix_importer
            assert priority.SOURCE == "index"
            assert isinstance(priority.__loader__, nix_importer.Loader)
            """,
            path=[],
            env={"PYTHONPATH": str(self.site)},
        )

    def test_extension_modules(self):
        # The site directory precedes the standard library here, as an
        # environment's site-packages does not, so its _csv copy wins.
        self.run_indexed(
            f"""
            import importlib.machinery, sys, nix_importer, _csv
            assert _csv.__file__ == {str(self.extension)!r}, _csv.__file__
            assert _csv.writer is not None
            finder = sys.path_importer_cache[{str(self.site)!r}]
            assert isinstance(finder, nix_importer.Finder)
            assert isinstance(_csv.__spec__.loader, importlib.machinery.ExtensionFileLoader)
            """,
            path=[],
            env={"PYTHONPATH": str(self.site)},
        )
        self.run_indexed(
            f"""
            import _csv
            assert _csv.__file__ == {str(self.override / self.extension.name)!r}
            """,
            path=[],
            env={"PYTHONPATH": os.pathsep.join([str(self.override), str(self.site)])},
        )

    def test_custom_path_hook_and_zip_keep_priority(self):
        self.run_indexed(
            f"""
            import importlib.util, sys

            class Loader:
                def create_module(self, spec): return None
                def exec_module(self, module): module.SOURCE = "custom"

            class Finder:
                def find_spec(self, fullname, target=None):
                    return importlib.util.spec_from_loader(fullname, Loader()) if fullname == "priority" else None

            def hook(path):
                if path == {str(self.site)!r}: return Finder()
                raise ImportError

            sys.path_hooks.insert(0, hook)
            sys.path_importer_cache.clear()
            import priority, zipped
            assert priority.SOURCE == "custom"
            assert zipped.SOURCE == "zip" and ".zip" in zipped.__file__
            """,
            env={"PYTHONPATH": str(self.zip)},
        )

    def test_runtime_sys_path_changes_take_effect(self):
        self.run_indexed(
            f"""
            import importlib, sys, nix_importer
            import runtime
            assert runtime.SOURCE == "index" and isinstance(runtime.__loader__, nix_importer.Loader)
            del sys.modules["runtime"]
            sys.path.insert(0, {str(self.override)!r})
            importlib.invalidate_caches()
            import runtime
            assert runtime.SOURCE == "override"
            """
        )

    def test_compile_failure_raises_from_source(self):
        self.run_indexed(
            f"""
            try:
                import broken
            except SyntaxError as error:
                assert error.filename == {str(self.site / "broken.py")!r}, error.filename
            else:
                raise AssertionError("invalid source imported")
            """
        )

    def test_index_is_authoritative_for_its_directories(self):
        write(self.site / "late.py", "VALUE = 1\n")
        try:
            self.run_indexed(
                """
                try:
                    import late
                except ImportError:
                    pass
                else:
                    raise AssertionError("a file added after indexing was found")
                """
            )
        finally:
            (self.site / "late.py").unlink()

    def test_optimized_interpreters_run_unindexed(self):
        self.run_indexed(
            """
            import sys, optimized
            assert sys.flags.optimize == 1 and optimized.DEBUG is False
            assert not any(type(hook).__module__ == "nix_importer" for hook in sys.path_hooks)
            """,
            flags=["-O"],
        )

    def test_install_is_idempotent_and_atomic(self):
        self.run_indexed(
            f"""
            import importlib, sys, nix_importer
            hooks = [hook for hook in sys.path_hooks if isinstance(hook, nix_importer.Index)]
            assert len(hooks) == 2
            importlib.reload(nix_importer)
            nix_importer.install({str(self.index)!r}, {str(self.other_index)!r})
            assert [hook for hook in sys.path_hooks if type(hook).__name__ == "Index"] == hooks
            try:
                nix_importer.install({str(self.tmp / "third.idx")!r}, {str(self.tmp / "missing.idx")!r})
            except FileNotFoundError:
                pass
            assert [hook for hook in sys.path_hooks if type(hook).__name__ == "Index"] == hooks
            import fixture, linecache, os
            assert importlib.reload(fixture).VALUE == "indexed package"
            spy(os, "stat", "lstat", prefix={str(self.site)!r})
            assert os.path.exists(fixture.__file__) and os.path.realpath(fixture.__file__) == fixture.__file__
            linecache.checkcache()
            assert not touched, touched
            """
        )

    def environment(self, name, module):
        """An indexed environment, laid out and activated as Nix builds it, and a symlinked profile of it.

        Its site-packages holds the importer, its index and the .pth file
        that installs it, and a module of the given name.
        """
        store = self.tmp / f"{name}-store"
        profile = self.tmp / f"{name}-profile"
        site = store / SITE
        write(site / f"{module}.py", f"VALUE = {name!r}\n")
        (site / "nix_importer.py").symlink_to(IMPORTER)
        write(site / "00-nix-python-import.pth", PTH.format(indexes="sitedir + '/nix_importer.idx'"))
        pack(store, SITE, site / "nix_importer.idx")
        (profile / SITE).parent.mkdir(parents=True)
        (profile / SITE).symlink_to(site)
        return store, profile

    def test_environment_is_served_under_the_spelling_its_index_is_found_by(self):
        # A symlinked profile of an environment finds its .pth file, and so
        # its index, under the profile; the index built at the store path
        # serves both.
        store, profile = self.environment("relocated", "relocated")
        run(
            f"""
            import site, sys, nix_importer
            site.addsitedir({str(profile / SITE)!r})
            import relocated
            assert relocated.__file__ == {str(profile / SITE / "relocated.py")!r}, relocated.__file__
            assert isinstance(relocated.__loader__, nix_importer.Loader)
            [index] = [hook for hook in sys.path_hooks if isinstance(hook, nix_importer.Index)]
            assert index.roots == {{{str(store / SITE)!r}, {str(profile / SITE)!r}}}, index.roots
            """,
            importer=profile / SITE,
        )

    def test_environments_in_one_process_each_keep_their_own_modules(self):
        # A second environment's site-packages, added as NIX_PYTHONPATH adds
        # it, imports the importer the first already imported, but serves
        # only its own directory.
        _, first = self.environment("first", "from_first")
        second, _ = self.environment("second", "from_second")
        run(
            f"""
            import site, sys, nix_importer
            site.addsitedir({str(first / SITE)!r})
            site.addsitedir({str(second / SITE)!r})
            assert sum(isinstance(hook, nix_importer.Index) for hook in sys.path_hooks) == 2
            import from_first, from_second
            assert from_first.__file__ == {str(first / SITE / "from_first.py")!r}, from_first.__file__
            assert from_second.__file__ == {str(second / SITE / "from_second.py")!r}, from_second.__file__
            for module in (from_first, from_second):
                assert isinstance(module.__loader__, nix_importer.Loader), module
            """,
            importer=first / SITE,
        )

    def test_off_switch_runs_unindexed(self):
        self.run_indexed(
            """
            import sys, fixture
            assert fixture.VALUE == "indexed package"
            assert not any(type(hook).__module__ == "nix_importer" for hook in sys.path_hooks)
            assert type(fixture.__loader__).__module__ != "nix_importer"
            """,
            env={"NIX_PYTHON_IMPORT": "0"},
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
