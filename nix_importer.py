"""Import from Nix-built Python environments without searching the filesystem.

Nix knows every file of an environment when it builds it, so Python should
not rediscover them with stat and listdir calls on every start. An *index*
records the modules under one directory together with their bytecode, where
its symlinks lead, and the files of its distribution metadata. At runtime it
answers `find_spec` from memory and loads bytecode from a memory map. Misses
are answered from memory too: the directories an index covers are immutable,
so absence in the index means absence on disk.

Build an index with `python nix_importer.py PREFIX DIRECTORY OUTPUT` for
the modules under PREFIX/DIRECTORY. Naming other indexes after OUTPUT
copies their bytecode instead of compiling again, which is how an
environment's index is built quickly while holding everything it serves in
one file.

An index file holds the bytecode of its modules and the text of its
metadata files, then the marshalled metadata `(magic, prefix, directory,
trees)`, then the metadata's length in four little-endian bytes. `trees`
maps each top-level directory, and "" for the top-level files, to
marshalled `(dirs, modules, links, texts)`: the directories under it; its
modules, `__init__` among them, keyed by path without suffix, each as
`(suffix, bytecode)` where `bytecode` is `(offset, length)` in this file, or
None for a module Python loads on its own, such as an extension or source
that did not compile; a package is a directory with an `__init__` module; the
symlinks among those directories and modules, keyed by path, as their real
paths, with "" for the indexed directory itself in tree ""; and, for a
`.dist-info` or `.egg-info` directory, its files keyed by relative path as
`(offset, length)` of their content in this file.

Activate indexes with `install(...)`, normally from a `.pth` file in the
environment's site-packages. Each index is served at its recorded
`prefix/directory` and, if it is installed from an environment's
site-packages, at the same directory under that environment as it was
named, so a symlinked profile of an environment works unchanged and several
environments can be active in one process. Setting `NIX_PYTHON_IMPORT=0`
makes `install` do nothing. Besides imports, `install` makes `os.path.exists`,
`os.path.realpath` and `linecache.checkcache` answer from memory for the
module files an index has found, and `importlib.metadata` read the
distributions of indexed directories from the index.
"""

import io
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
# The directories importlib.metadata reads distributions from.
METADATA = (".dist-info", ".egg-info")
# Never descended: bytecode caches, and site-packages nested in a standard
# library, which belongs to the environment's own index.
SKIP = {"__pycache__", "site-packages"}
SITE = "{}/python{}.{}{}/site-packages".format(
    sys.platlibdir, *sys.version_info[:2], sys.abiflags
)
# Set to "0", install does nothing: Python imports as it would without indexes.
SWITCH = "NIX_PYTHON_IMPORT"
# The real path of every module file an index has found, by the path Python
# knows it under. Such files never change, so this answers os.path.exists,
# os.path.realpath and linecache.checkcache for them without a syscall.
found = {}


class Index:
    """The modules under one directory, where their bytecode and real paths are, and its metadata.

    Installed in sys.path_hooks, it serves that directory and its
    subdirectories at the recorded prefix and, for an index file in the
    site-packages of an environment, under that environment as the file
    was named. An environment's .pth file names its indexes by the
    site-packages Python found it in, so a symlinked profile is served under
    the profile, and each environment in a process under its own prefix only.
    """

    def __init__(self, file):
        fd = os.open(file, os.O_RDONLY)
        try:
            self.view = memoryview(mmap.mmap(fd, 0, access=mmap.ACCESS_READ))
        finally:
            os.close(fd)
        size = int.from_bytes(self.view[-4:], "little")
        magic, self.prefix, self.directory, self.trees = marshal.loads(self.view[-4 - size : -4])
        if magic != MAGIC_NUMBER:
            raise ImportError(f"{file} holds bytecode for another Python")
        self.file = file
        self.roots = {f"{self.prefix}/{self.directory}"}
        site = os.path.dirname(file)
        if site.endswith("/" + SITE):
            self.roots.add(f"{site[: -len(SITE) - 1]}/{self.directory}")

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
        """The (dirs, modules, links, texts) of the top-level directory holding key.

        Trees are parsed on first use, so a process only pays for the
        packages it imports. Top-level files share the tree "".
        """
        top = key.partition("/")[0]
        if top not in self.trees:
            top = ""
        tree = self.trees[top]
        if isinstance(tree, bytes):
            dirs, modules, links, texts = marshal.loads(tree)
            tree = self.trees[top] = (frozenset(dirs), modules, links, texts)
        return tree

    def real(self, path):
        """The real path of an indexed directory or module file, given relative to the index."""
        links = self.tree(path)[2]
        if path in links:
            return links[path]
        parent, _, name = path.rpartition("/")
        return f"{self.real(parent)}/{name}"

    def distributions(self, root, name=None):
        """The distributions of the metadata directories in root, all or those of name."""
        from importlib import metadata

        wanted = metadata.Prepared(name).normalized
        for top in self.trees:
            if top.lower().endswith(METADATA):
                stem = top.lower().rpartition(".")[0].partition("-")[0]
                if wanted in (None, metadata.Prepared.normalize(stem)):
                    yield metadata.PathDistribution(Metadata(self, root, top, self.tree(top)[3]))

    def read(self, offset, length):
        return self.view[offset : offset + length]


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
        dirs, modules = self.index.tree(key)[:2]
        # In FileFinder's order: a directory with an __init__ module is a
        # package, ahead of a module of the same name, and a directory
        # without one is a namespace portion, behind it. __init__ is
        # otherwise a module like any other, so pkg.__init__ imports as one.
        if key in dirs and f"{key}/__init__" in modules:
            key, search = f"{key}/__init__", [f"{self.root}/{key}"]
        elif key in modules:
            search = None
        elif key in dirs:
            spec = bootstrap.ModuleSpec(fullname, None, is_package=True)
            spec.submodule_search_locations = [f"{self.root}/{key}"]
            return spec
        else:
            return None
        suffix, bytecode = modules[key]
        location = f"{self.root}/{key}{suffix}"
        found[location] = self.index.real(key + suffix)
        loader = Loader(fullname, location, self.index, bytecode) if bytecode else None
        return external.spec_from_file_location(
            fullname, location, loader=loader, submodule_search_locations=search
        )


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


class Metadata:
    """A metadata directory of an index, or a file in it, as the path of a PathDistribution.

    importlib.metadata reads distributions through the joinpath, parent and
    read_text of a path, so given one of these instead of a pathlib.Path, a
    PathDistribution reads its files from the index.
    """

    def __init__(self, index, root, name, texts):
        self.index = index
        self.root = root
        self.name = name
        self.texts = texts

    def __str__(self):
        return f"{self.root}/{self.name}"

    def joinpath(self, child):
        return Metadata(self.index, self.root, f"{self.name}/{child}", self.texts)

    __truediv__ = joinpath

    @property
    def parent(self):
        import pathlib

        return pathlib.Path(str(self)).parent

    def read_text(self, encoding="utf-8"):
        offset, length = self.texts[self.name.partition("/")[2]]
        return io.TextIOWrapper(io.BytesIO(self.index.read(offset, length)), encoding).read()


# install replaces os.path.exists, os.path.realpath, linecache.checkcache and
# PathFinder.find_distributions with these, which answer for found files and
# indexed directories and otherwise fall back to the original, bound as a
# default when each is defined so that a reload of this module leaves earlier
# replacements working.
def exists(path, original=os.path.exists):
    return path in found or original(path)


def realpath(path, original=os.path.realpath, **kwargs):
    return found.get(path) or original(path, **kwargs)


def find_distributions(context=None, original=external.PathFinder.find_distributions):
    """PathFinder.find_distributions, reading indexed directories from their indexes."""
    from importlib import metadata

    context = context or metadata.DistributionFinder.Context()
    indexes = {
        root: hook for hook in sys.path_hooks if isinstance(hook, Index) for root in hook.roots
    }
    for path in context.path:
        if path in indexes:
            yield from indexes[path].distributions(path, context.name)
        else:
            single = metadata.DistributionFinder.Context(name=context.name, path=[path])
            yield from original(single)


def install(*files):
    """Serve imports, paths and metadata from these indexes; installing again is a no-op.

    Nothing is installed when NIX_PYTHON_IMPORT is 0, the off switch, nor
    under -O, as indexes hold bytecode for optimization level 0 only. Every
    index is opened before any is installed.
    """
    if os.environ.get(SWITCH) == "0" or sys.flags.optimize:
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
        # Modules imported before the index was installed, such as during startup.
        for module in list(sys.modules.values()):
            file = getattr(module, "__file__", None)
            for root in index.roots:
                if file and file.startswith(root + "/"):
                    found[file] = index.real(file[len(root) + 1 :])
    import linecache  # only now, so that it too is served from an index

    def checkcache(filename=None, original=linecache.checkcache):
        for filename in list(linecache.cache) if filename is None else [filename]:
            if filename not in found:
                original(filename)

    os.path.exists, os.path.realpath, linecache.checkcache = exists, realpath, checkcache
    external.PathFinder.find_distributions = staticmethod(find_distributions)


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
    """The directories under root, each module's suffix, and the files of metadata directories.

    Every file with a module suffix is a module, `__init__` included, keyed
    by its path without the suffix. Which directories are packages is left
    to Finder, as FileFinder leaves it to find_spec.
    """
    dirs = []
    modules = {}
    metadata = {}
    for subdir, names in walk(root):
        if subdir:
            dirs.append(subdir)
        top, _, rest = subdir.partition("/")
        if top.lower().endswith(METADATA):
            metadata.setdefault(top, []).extend(os.path.join(rest, name) for name in names)
        for name in names:
            suffix = next((s for s in SUFFIXES if name.endswith(s)), None)
            if suffix is None:
                continue
            key = os.path.join(subdir, name[: -len(suffix)])
            rank = SUFFIXES.index(suffix)
            if key not in modules or rank < modules[key][0]:
                modules[key] = (rank, suffix)
    return sorted(dirs), {key: modules[key][1] for key in sorted(modules)}, metadata


def pack(prefix, directory, output, reuse=()):
    """Write the index of prefix/directory to output, copying bytecode from reuse."""
    root = os.path.join(prefix, directory)
    reusable = {}
    for index in map(Index, reuse):
        for top in list(index.trees):
            for key, (suffix, bytecode) in index.tree(top)[1].items():
                if bytecode:
                    reusable[index.real(key + suffix)] = index.read(*bytecode)

    body = bytearray()
    modules = {}
    compiled = reused = 0
    dirs, suffixes, metadata = scan(root)
    real = {"": os.path.realpath(root)}
    real.update((dir, os.path.realpath(f"{root}/{dir}")) for dir in dirs)
    for key, suffix in suffixes.items():
        location = f"{root}/{key}{suffix}"
        real[key + suffix] = os.path.realpath(location)
        data = reusable.get(real[key + suffix])
        if data is not None:
            reused += 1
        elif suffix.endswith(tuple(external.SOURCE_SUFFIXES)):
            try:
                with open(location, "rb") as handle:
                    code = compile(handle.read(), location, "exec", dont_inherit=True, optimize=0)
            except Exception as error:
                print(f"{location}: {error}", file=sys.stderr)
            else:
                data = marshal.dumps(code)
                compiled += 1
        bytecode = None
        if data is not None:
            bytecode = (len(body), len(data))
            body += data
        modules[key] = (suffix, bytecode)
    # A symlink is a path whose real path is not its parent's real path plus its name.
    links = {
        path: real[path]
        for path in real
        if not path or real[path] != f"{real[os.path.dirname(path)]}/{os.path.basename(path)}"
    }
    texts = {}
    for top, names in metadata.items():
        for name in names:
            with open(f"{root}/{top}/{name}", "rb") as handle:
                data = handle.read()
            texts.setdefault(top, {})[name] = (len(body), len(data))
            body += data

    # Group entries by top-level directory; see Index.tree.
    trees = {"": ([], {}, {}, {})}
    trees.update((dir, ([], {}, {}, texts.get(dir, {}))) for dir in dirs if "/" not in dir)
    for dir in dirs:
        trees[dir.partition("/")[0]][0].append(dir)
    for key, entry in modules.items():
        trees.get(key.partition("/")[0], trees[""])[1][key] = entry
    for path in links:
        trees.get(path.partition("/")[0], trees[""])[2][path] = links[path]
    trees = {top: marshal.dumps(trees[top]) for top in sorted(trees)}

    meta = marshal.dumps((MAGIC_NUMBER, os.path.abspath(prefix), directory, trees))
    with open(output, "wb") as handle:
        handle.write(body + meta + len(meta).to_bytes(4, "little"))
    print(f"{output}: {len(modules)} modules, {compiled} compiled, {reused} reused", file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(f"usage: {sys.argv[0]} PREFIX DIRECTORY OUTPUT [INDEX ...]")
    pack(*sys.argv[1:4], sys.argv[4:])
