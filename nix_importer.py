"""Build and load Python module indexes for immutable Nix store paths.

    python nix_importer.py PREFIX DIRECTORY OUTPUT [INDEX ...]

This writes an index of PREFIX/DIRECTORY to OUTPUT. Pass existing indexes
to reuse bytecode for files that resolve to the same store path.

At startup, a .pth file calls install() to register the indexes as path
hooks. Each finder can rule out a missing module without checking the disk
because the directory hasn't changed since the build.

File format
-----------
The file starts with bytecode and distribution metadata. A marshalled
tuple (magic, prefix, directory, trees) follows. The last four bytes give
the tuple's size in bytes, in little-endian order.

Each top-level directory has its own entry in trees. The empty key ""
holds the remaining top-level files. Each entry is a separately marshalled
tuple (dirs, modules, links, texts).

* dirs lists directories relative to the index root.
* modules maps suffixless paths, including pkg/__init__, to (suffix,
  bytecode). Bytecode is an (offset, length) pair or None if Python must
  load the file itself, as with extensions and sources that failed to compile.
* links maps symlinks to their real paths. The "" entry in the "" tree
  records the real path of the root.
* texts maps paths relative to a .dist-info or .egg-info directory to
  (offset, length) pairs. All offsets count bytes from the start of the file.
"""

import io
import marshal
import mmap
import os
import sys

# CPython has already loaded these frozen modules. Importing the public
# importlib.machinery and importlib.util wrappers would load four more.
import _frozen_importlib as bootstrap
import _frozen_importlib_external as external
import _imp

MAGIC_NUMBER = external.MAGIC_NUMBER
# Match FileFinder's search order when several files define the same module.
SUFFIXES = external.EXTENSION_SUFFIXES + external.SOURCE_SUFFIXES + external.BYTECODE_SUFFIXES
METADATA = (".dist-info", ".egg-info")
# Skip bytecode caches. The environment indexes site-packages separately
# from the standard library.
SKIP = {"__pycache__", "site-packages"}
SITE = "{}/python{}.{}{}/site-packages".format(
    sys.platlibdir, *sys.version_info[:2], sys.abiflags
)
SWITCH = "NIX_PYTHON_IMPORT"
# Map each module's __file__ to its real path. Both are stable in the store.
found = {}


class Index:
    """A memory-mapped index that doubles as a sys.path_hooks entry.

    Accept paths under both the original store prefix and the prefix
    where Python found this environment's .pth file.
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
        """Return (dirs, modules, links, texts) for the tree containing key.

        Decode each tree on first use. A process that imports one package
        can leave the others in their serialized form.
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
        """Resolve a path relative to the index root without following links on disk."""
        links = self.tree(path)[2]
        if path in links:
            return links[path]
        parent, _, name = path.rpartition("/")
        return f"{self.real(parent)}/{name}"

    def distributions(self, root, name=None):
        """Yield distributions in root, optionally filtering by normalized name."""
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
    """Find modules in one indexed directory.

    Subclass FileFinder so pkgutil and pkg_resources recognize the finder.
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
        # FileFinder prefers a package over a same-named module. A directory
        # without __init__ comes last, as part of a namespace package.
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
    """Load indexed bytecode while keeping the source file available to inspect."""

    def __init__(self, fullname, path, index, bytecode):
        super().__init__(fullname, path)
        self.index = index
        self.bytecode = bytecode

    def get_code(self, fullname):
        code = marshal.loads(self.index.read(*self.bytecode))
        # Reused bytecode still names the source in the original package.
        _imp._fix_co_filename(code, self.path)
        return code


class Metadata:
    """Give PathDistribution a path into the index.

    Read metadata here. Return a real pathlib.Path for the parent so
    locate_file() can find installed files outside the metadata directory.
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


# Capture each fallback in a default argument. If this module is reloaded,
# wrappers already in use still call the functions they replaced.
def exists(path, original=os.path.exists):
    return path in found or original(path)


def realpath(path, original=os.path.realpath, **kwargs):
    return found.get(path) or original(path, **kwargs)


def find_distributions(context=None, original=external.PathFinder.find_distributions):
    """Search in path order, delegating unindexed entries to PathFinder."""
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
    """Register new indexes and cache module paths for os.path and linecache.

    Set NIX_PYTHON_IMPORT=0 to disable the importer.
    Skip optimized runs because the index contains only level 0 bytecode.
    Open all new indexes before changing any hooks in case one fails to load.
    """
    if os.environ.get(SWITCH) == "0" or sys.flags.optimize:
        return
    installed = {getattr(hook, "file", None) for hook in sys.path_hooks}
    indexes = [Index(file) for file in files if file not in installed]
    for index in indexes:
        sys.path_hooks.insert(0, index)
        # Python only consults path hooks on a cache miss.
        for entry in list(sys.path_importer_cache):
            try:
                index(entry)
            except ImportError:
                continue
            del sys.path_importer_cache[entry]
        # Startup imports ran before the finder could record their paths.
        for module in list(sys.modules.values()):
            file = getattr(module, "__file__", None)
            for root in index.roots:
                if file and file.startswith(root + "/"):
                    found[file] = index.real(file[len(root) + 1 :])
    import linecache  # Wait until the standard library index is active.

    def checkcache(filename=None, original=linecache.checkcache):
        for filename in list(linecache.cache) if filename is None else [filename]:
            if filename not in found:
                original(filename)

    os.path.exists, os.path.realpath, linecache.checkcache = exists, realpath, checkcache
    external.PathFinder.find_distributions = staticmethod(find_distributions)


def walk(root):
    """Yield (subdir, filenames) under root, skipping links that form cycles."""
    pending = [("", ())] if os.path.isdir(root) else []
    while pending:
        subdir, ancestors = pending.pop()
        status = os.stat(os.path.join(root, subdir))
        identity = (status.st_dev, status.st_ino)
        # Two links to the same directory are valid on separate branches.
        if identity in ancestors:
            continue
        with os.scandir(os.path.join(root, subdir)) as entries:
            entries = sorted(entries, key=lambda entry: entry.name)
        yield subdir, [entry.name for entry in entries if entry.is_file()]
        for entry in entries:
            if entry.is_dir() and entry.name not in SKIP:
                pending.append((os.path.join(subdir, entry.name), ancestors + (identity,)))


def scan(root):
    """Collect directories, module suffixes and distribution metadata filenames.

    Record pkg/__init__ like any other module. Finder needs that entry
    for both "import pkg" and "import pkg.__init__".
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
    """Index prefix/directory, reusing bytecode when the source paths match."""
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
    # Store the root and any paths Index.real() can't derive from their parents.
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

    # Serialize each top-level directory separately so Index.tree can load it on demand.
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
