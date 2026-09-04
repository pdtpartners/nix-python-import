"""Import from Nix-built Python environments without searching the filesystem.

Nix knows every file of an environment when it builds it, so Python should
not rediscover them with stat and listdir calls on every start. An *index*
records the modules under one directory together with their bytecode. At
runtime it answers `find_spec` from memory and loads bytecode from a memory
map. Misses are answered from memory too: the directories an index covers
are immutable, so absence in the index means absence on disk.

Build an index with `python nix_importer.py PREFIX DIRECTORY OUTPUT` for
the modules under PREFIX/DIRECTORY. Naming other indexes after OUTPUT
reuses their bytecode by reference instead of compiling again, which is how
an environment's index stays small while sharing the bytecode of every
package it contains.

An index file holds the bytecode compiled for it, then the marshalled
metadata `(magic, files, prefix, directory, trees)`, then the metadata's
length in four little-endian bytes. `files` lists the indexes whose bytecode
this one reuses. `trees` maps each top-level directory, and "" for the
top-level files, to marshalled `(dirs, modules)`: the directories under it,
and its modules keyed by path without suffix, each as `(suffix, bytecode)`
where `bytecode` is `(file, offset, length)` in `files`, or in this index
when `file` is None, or None for a module Python loads on its own, such as
an extension or source that did not compile.

Activate indexes with `install(...)`, normally from a `.pth` file in the
environment's site-packages. Each index is served at its recorded
`prefix/directory` and at the same directory under the environment this
module was imported from, so a symlinked profile of an environment works
unchanged.
"""

import marshal
import mmap
import os
import sys

# The import machinery is already loaded under these names during startup;
# importlib.machinery and importlib.util would load four more modules.
import _frozen_importlib as bootstrap
import _frozen_importlib_external as external
import _imp

MAGIC_NUMBER = external.MAGIC_NUMBER
# FileFinder's precedence between files that name the same module.
SUFFIXES = external.EXTENSION_SUFFIXES + external.SOURCE_SUFFIXES + external.BYTECODE_SUFFIXES
# Never descended: bytecode caches, and site-packages nested in a standard
# library, which belongs to the environment's own index.
SKIP = {"__pycache__", "site-packages"}
SITE = "{}/python{}.{}{}/site-packages".format(
    sys.platlibdir, *sys.version_info[:2], sys.abiflags
)
# The prefix of the environment this module was imported from, if any.
here = os.path.dirname(__file__)
PREFIX = here[: -len(SITE) - 1] if here.endswith("/" + SITE) else None


def mapped(file):
    """The contents of file as a read-only memory map."""
    fd = os.open(file, os.O_RDONLY)
    try:
        return memoryview(mmap.mmap(fd, 0, access=mmap.ACCESS_READ))
    finally:
        os.close(fd)


class Index:
    """The modules under one directory, and where their bytecode is.

    Installed in sys.path_hooks, it serves that directory and its
    subdirectories, at the recorded prefix and at the environment's.
    """

    def __init__(self, file):
        view = mapped(file)
        size = int.from_bytes(view[-4:], "little")
        magic, self.files, self.prefix, self.directory, self.trees = marshal.loads(
            view[-4 - size : -4]
        )
        if magic != MAGIC_NUMBER:
            raise ImportError(f"{file} holds bytecode for another Python")
        self.file = file
        self.maps = {None: view}
        self.roots = {f"{self.prefix}/{self.directory}"}
        if PREFIX:
            self.roots.add(f"{PREFIX}/{self.directory}")

    def __call__(self, path):
        for root in self.roots:
            if path == root:
                return Finder(self, root, "")
            if path.startswith(root + "/"):
                subdir = path[len(root) + 1 :]
                if subdir in self.tree(subdir)[0]:
                    return Finder(self, root, subdir)
        raise ImportError(f"{path} is not indexed by {self.file}")

    def tree(self, key):
        """The (dirs, modules) of the top-level directory holding key.

        Trees are parsed on first use, so a process only pays for the
        packages it imports. Top-level files share the tree "".
        """
        top = key.partition("/")[0]
        if top not in self.trees:
            top = ""
        tree = self.trees[top]
        if isinstance(tree, bytes):
            dirs, modules = marshal.loads(tree)
            tree = self.trees[top] = (frozenset(dirs), modules)
        return tree

    def read(self, file, offset, length):
        if file not in self.maps:
            self.maps[file] = mapped(self.files[file])
        return self.maps[file][offset : offset + length]


class Finder(external.FileFinder):
    """The finder for one directory of an index: subdir under root.

    A FileFinder, so pkgutil and pkg_resources treat indexed directories
    as the ordinary directories they are.
    """

    def __init__(self, index, root, subdir):
        super().__init__(f"{root}/{subdir}" if subdir else root)
        self.index = index
        self.root = root
        self.subdir = subdir

    def find_spec(self, fullname, target=None):
        key = fullname.rpartition(".")[2]
        if self.subdir:
            key = f"{self.subdir}/{key}"
        dirs, modules = self.index.tree(key)
        if key in modules:
            suffix, bytecode = modules[key]
            location = f"{self.root}/{key}{suffix}"
            loader = Loader(fullname, location, self.index, bytecode) if bytecode else None
            return external.spec_from_file_location(fullname, location, loader=loader)
        if key in dirs:
            spec = bootstrap.ModuleSpec(fullname, None, is_package=True)
            spec.submodule_search_locations = [f"{self.root}/{key}"]
            return spec
        return None


class Loader(external.SourceFileLoader):
    """A source loader whose code comes from an index instead of the file."""

    def __init__(self, fullname, path, index, bytecode):
        super().__init__(fullname, path)
        self.index = index
        self.bytecode = bytecode

    def get_code(self, fullname):
        code = marshal.loads(self.index.read(*self.bytecode))
        _imp._fix_co_filename(code, self.path)
        return code


def install(*files):
    """Serve imports from these indexes; installing again is a no-op.

    Indexes hold bytecode for optimization level 0 only, so nothing is
    installed under -O. Every index is opened before any is installed.
    """
    if sys.flags.optimize:
        return
    installed = {getattr(hook, "file", None) for hook in sys.path_hooks}
    indexes = [Index(file) for file in files if file not in installed]
    for index in indexes:
        sys.path_hooks.insert(0, index)
        for entry in list(sys.path_importer_cache):
            try:
                index(entry)
            except ImportError:
                continue
            del sys.path_importer_cache[entry]


def walk(root):
    """Yield (subdir, file names) under root, following symlinks but not cycles."""
    pending = [("", ())] if os.path.isdir(root) else []
    while pending:
        subdir, ancestors = pending.pop()
        status = os.stat(os.path.join(root, subdir))
        identity = (status.st_dev, status.st_ino)
        if identity in ancestors:
            continue
        with os.scandir(os.path.join(root, subdir)) as entries:
            entries = sorted(entries, key=lambda entry: entry.name)
        yield subdir, [entry.name for entry in entries if entry.is_file()]
        for entry in entries:
            if entry.is_dir() and entry.name not in SKIP:
                pending.append((os.path.join(subdir, entry.name), ancestors + (identity,)))


def scan(root):
    """The directories under root, and the file suffix naming each module."""
    dirs = []
    modules = {}
    for subdir, names in walk(root):
        if subdir:
            dirs.append(subdir)
        for name in names:
            suffix = next((s for s in SUFFIXES if name.endswith(s)), None)
            if suffix is None:
                continue
            stem = name[: -len(suffix)]
            init = stem == "__init__"
            if init and not subdir:
                continue
            key = subdir if init else os.path.join(subdir, stem)
            rank = (not init, SUFFIXES.index(suffix))
            if key not in modules or rank < modules[key][0]:
                modules[key] = (rank, "/" + name if init else suffix)
    return sorted(dirs), {key: modules[key][1] for key in sorted(modules)}


def pack(prefix, directory, output, reuse=()):
    """Write the index of prefix/directory to output, reusing bytecode from reuse."""
    root = os.path.join(prefix, directory)
    reusable = {}
    for index in map(Index, reuse):
        for top in list(index.trees):
            for key, (suffix, bytecode) in index.tree(top)[1].items():
                if bytecode:
                    file, offset, length = bytecode
                    source = os.path.realpath(f"{index.prefix}/{index.directory}/{key}{suffix}")
                    reusable[source] = (index.file if file is None else index.files[file], offset, length)

    files = []
    body = bytearray()
    modules = {}
    compiled = reused = 0
    dirs, found = scan(root)
    for key, suffix in found.items():
        location = f"{root}/{key}{suffix}"
        bytecode = reusable.get(os.path.realpath(location))
        if bytecode:
            file, offset, length = bytecode
            if file not in files:
                files.append(file)
            bytecode = (files.index(file), offset, length)
            reused += 1
        elif suffix.endswith(tuple(external.SOURCE_SUFFIXES)):
            try:
                with open(location, "rb") as handle:
                    code = compile(handle.read(), location, "exec", dont_inherit=True, optimize=0)
            except Exception as error:
                print(f"{location}: {error}", file=sys.stderr)
            else:
                data = marshal.dumps(code)
                bytecode = (None, len(body), len(data))
                body += data
                compiled += 1
        modules[key] = (suffix, bytecode)

    # Group entries by top-level directory; see Index.tree.
    trees = {"": ([], {})}
    trees.update((dir, ([], {})) for dir in dirs if "/" not in dir)
    for dir in dirs:
        trees[dir.partition("/")[0]][0].append(dir)
    for key, entry in modules.items():
        trees.get(key.partition("/")[0], trees[""])[1][key] = entry
    trees = {top: marshal.dumps(trees[top]) for top in sorted(trees)}

    meta = marshal.dumps((MAGIC_NUMBER, files, os.path.abspath(prefix), directory, trees))
    with open(output, "wb") as handle:
        handle.write(body + meta + len(meta).to_bytes(4, "little"))
    print(f"{output}: {len(modules)} modules, {compiled} compiled, {reused} reused", file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(f"usage: {sys.argv[0]} PREFIX DIRECTORY OUTPUT [INDEX ...]")
    pack(*sys.argv[1:4], sys.argv[4:])
