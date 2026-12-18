"""Check the index format, symlink handling and bytecode reuse."""

import importlib.machinery
import importlib.util
import marshal
import tempfile
import unittest
from pathlib import Path

from support import pack, write
import nix_importer

EXTENSION = importlib.machinery.EXTENSION_SUFFIXES[0]


def entries(index):
    """Combine the module tables from all the trees in an index."""
    result = {}
    for top in list(index.trees):
        result.update(index.tree(top)[1])
    return result


def value(index, key):
    suffix, bytecode = entries(index)[key]
    namespace = {}
    exec(marshal.loads(index.read(*bytecode)), namespace)
    return namespace["VALUE"]


class PackTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.tmp = Path(self.temporary.name).resolve()
        self.addCleanup(self.temporary.cleanup)

    def test_records_every_module_file_and_directory(self):
        root = self.tmp / "site"
        write(root / "alpha.py", "VALUE = 42\n")
        write(root / "broken.py", "def broken(:\n")
        write(root / "package/__init__.py", "VALUE = 'package'\n")
        write(root / "package.py", "VALUE = 'shadowed module'\n")
        write(root / f"native{EXTENSION}")
        write(root / "native.py", "VALUE = 'shadowed source'\n")
        write(root / "namespace/child.py", "VALUE = 'namespace'\n")
        write(root / "namespace/data/readme.txt")
        write(root / "__init__.py")
        write(root / "__pycache__/stale.cpython-313.pyc")
        write(root / "site-packages/nested.py")
        write(root / "alpha-1.0.dist-info/METADATA", "Name: alpha\r\n")
        write(root / "alpha-1.0.dist-info/licenses/LICENSE", "MIT\n")

        first = self.tmp / "first.idx"
        pack(self.tmp, "site", first)
        data = first.read_bytes()
        pack(self.tmp, "site", first)
        self.assertEqual(data, first.read_bytes())

        index = nix_importer.Index(str(first))
        self.assertEqual((index.prefix, index.directory), (str(self.tmp), "site"))
        found = entries(index)
        self.assertEqual(
            {key: suffix for key, (suffix, _) in found.items()},
            {
                "__init__": ".py",
                "alpha": ".py",
                "broken": ".py",
                "native": EXTENSION,
                "package": ".py",
                "package/__init__": ".py",
                "namespace/child": ".py",
            },
        )
        self.assertEqual(sorted(index.trees), ["", "alpha-1.0.dist-info", "namespace", "package"])
        self.assertEqual(index.tree("namespace")[0], {"namespace", "namespace/data"})
        # With no symlinks, the root is the only real path we need to store.
        self.assertEqual([tree[2] for tree in map(index.tree, index.trees)], [{"": str(root)}, {}, {}, {}])
        self.assertEqual(index.real("package/__init__.py"), str(root / "package/__init__.py"))
        texts = index.tree("alpha-1.0.dist-info")[3]
        self.assertEqual(sorted(texts), ["METADATA", "licenses/LICENSE"])
        self.assertEqual(bytes(index.read(*texts["METADATA"])), b"Name: alpha\r\n")
        self.assertEqual([tree[3] for tree in map(index.tree, ["", "namespace", "package"])], [{}, {}, {}])
        self.assertIsNone(found["broken"][1])
        self.assertIsNone(found["native"][1])
        self.assertEqual(value(index, "alpha"), 42)
        self.assertEqual(value(index, "package"), "shadowed module")
        self.assertEqual(value(index, "package/__init__"), "package")
        self.assertEqual(marshal.loads(index.read(*found["alpha"][1])).co_filename, str(root / "alpha.py"))

    def test_missing_directory_gives_an_empty_index(self):
        output = self.tmp / "empty.idx"
        pack(self.tmp, "absent", output)
        index = nix_importer.Index(str(output))
        self.assertEqual((entries(index), list(index.trees)), ({}, [""]))

    def test_symlinks_are_followed_but_cycles_are_not(self):
        root = self.tmp / "site"
        write(root / "pkg/sub/module.py", "VALUE = 1\n")
        (root / "pkg/alias").symlink_to(root / "pkg/sub")
        (root / "pkg/loop").symlink_to(root)
        output = self.tmp / "loop.idx"
        pack(self.tmp, "site", output)
        index = nix_importer.Index(str(output))
        self.assertEqual(set(entries(index)), {"pkg/sub/module", "pkg/alias/module"})
        self.assertEqual(index.tree("pkg")[0], {"pkg", "pkg/sub", "pkg/alias"})
        self.assertEqual(index.tree("pkg")[2], {"pkg/alias": str(root / "pkg/sub")})
        self.assertEqual(index.real("pkg/alias/module.py"), str(root / "pkg/sub/module.py"))

    def test_bytecode_is_copied_from_indexes_of_the_resolved_source(self):
        # Both packages provide winner.py. The link in the final environment
        # determines which bytecode to reuse, even under a different filename.
        one, two, final = self.tmp / "one", self.tmp / "two", self.tmp / "final"
        write(one / "winner.py", "VALUE = 'one'\n")
        write(one / "only_cached.py", "VALUE = 'not selected'\n")
        write(one / "namespace/one.py", "VALUE = 'one'\n")
        write(two / "winner.py", "VALUE = 'two'\n")
        write(two / "collision/__init__.py", "VALUE = 'package'\n")
        write(two / "namespace/two.py", "VALUE = 'two'\n")
        write(final / "uncached.py", "VALUE = 'compiled'\n")
        (final / "winner.py").symlink_to(two / "winner.py")
        (final / "renamed.py").symlink_to(two / "winner.py")
        (final / "collision").symlink_to(two / "collision")
        (final / "namespace").mkdir()
        (final / "namespace/one.py").symlink_to(one / "namespace/one.py")
        (final / "namespace/two.py").symlink_to(two / "namespace/two.py")

        one_index, two_index = self.tmp / "one.idx", self.tmp / "two.idx"
        pack(self.tmp, "one", one_index)
        pack(self.tmp, "two", two_index)
        output = self.tmp / "final.idx"
        completed = pack(self.tmp, "final", output, reuse=[one_index, one_index, two_index])
        self.assertIn("6 modules, 1 compiled, 5 reused", completed.stderr)

        index = nix_importer.Index(str(output))
        self.assertEqual(
            {key: value(index, key) for key in entries(index)},
            {
                "collision/__init__": "package",
                "namespace/one": "one",
                "namespace/two": "two",
                "renamed": "two",
                "uncached": "compiled",
                "winner": "two",
            },
        )
        self.assertEqual(index.tree("")[2], {"": str(final), "renamed.py": str(two / "winner.py"), "winner.py": str(two / "winner.py")})
        self.assertEqual(index.tree("collision")[2], {"collision": str(two / "collision")})
        self.assertEqual(index.real("namespace/one.py"), str(one / "namespace/one.py"))
        two = nix_importer.Index(str(two_index))
        self.assertEqual(
            bytes(index.read(*entries(index)["winner"][1])), bytes(two.read(*entries(two)["winner"][1]))
        )

        (final / "winner.py").unlink()
        (final / "winner.py").symlink_to(one / "winner.py")
        completed = pack(self.tmp, "final", output, reuse=[one_index, two_index])
        self.assertIn("1 compiled, 5 reused", completed.stderr)
        self.assertEqual(value(nix_importer.Index(str(output)), "winner"), "one")

    def test_index_for_another_python_is_rejected(self):
        write(self.tmp / "site/module.py", "VALUE = 1\n")
        index = self.tmp / "site.idx"
        pack(self.tmp, "site", index)
        data = bytearray(index.read_bytes())
        magic = importlib.util.MAGIC_NUMBER
        data[data.rfind(magic) : data.rfind(magic) + 4] = bytes(b ^ 0xFF for b in magic)
        index.write_bytes(data)
        with self.assertRaisesRegex(AssertionError, "another Python"):
            pack(self.tmp, "site", self.tmp / "out.idx", reuse=[index])


if __name__ == "__main__":
    unittest.main(verbosity=2)
