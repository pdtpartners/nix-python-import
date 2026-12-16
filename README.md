# nix-python-import

[![ci][ci-badge]][ci]

`nix-python-import` makes Python import faster in Nix-built environments.

Nix knows every file of an environment when it builds it, so Python should
not rediscover them with thousands of `stat`, `listdir` and `open` calls every
time a process starts. Instead, the environment ships an *index* of its
modules, their bytecode, its symlinks and its distribution metadata, and a
small importer answers imports, path lookups and metadata queries from it.

The whole implementation is one dependency-free Python file,
[`nix_importer.py`](./nix_importer.py). It is both the importer and the tool
that builds indexes.

## Results

Measured on `python3.withPackages (ps: [ ps.numpy ])` against the same
environment built with `withPackagesIndexed`, Linux, warm page cache, median
of 15 runs. The last three workloads run after `import numpy`:

| Workload                      | Standard                                | Indexed                               |
| ----------------------------- | --------------------------------------- | ------------------------------------- |
| Startup, no-op                | 12.6 ms, 553 syscalls, 8 store paths    | 13.2 ms, 494 syscalls, 8 store paths  |
| `import numpy`                | 70.3 ms, 3,374 syscalls, 12 store paths | 64.1 ms, 755 syscalls, 12 store paths |
| `inspect.getmodule`           | 74.0 ms, 5,848 syscalls, 12 store paths | 64.5 ms, 800 syscalls, 12 store paths |
| `importlib.metadata`          | 90.2 ms, 4,816 syscalls, 15 store paths | 80.0 ms, 898 syscalls, 15 store paths |
| `inspect.getsource`, 20 times | 71.2 ms, 3,403 syscalls, 12 store paths | 64.4 ms, 762 syscalls, 12 store paths |

Fewer syscalls matter most where each one is slow, such as a Nix store
served over a network filesystem. On a store that fetches each store path on
first use, the number of distinct store paths a process touches matters as
much, so an indexed environment keeps everything its imports need in its
own store path. Run the benchmark on Linux with:

```sh
nix run github:pdtpartners/nix-python-import#bench
```

## Usage

```nix
let
  npi = import /path/to/nix-python-import;
  pkgs = import <nixpkgs> {
    overlays = [ npi.overlay ];
  };
in
pkgs.python3.withPackagesIndexed (ps: [
  ps.numpy
  ps.scipy
])
```

To decorate one interpreter without applying the overlay globally:

```nix
let
  npi = import /path/to/nix-python-import;
  pkgs = import <nixpkgs> { };
  python = npi.forPython {
    inherit pkgs;
    python = pkgs.python3;
  };
in
python.withPackagesIndexed (ps: [ ps.numpy ps.scipy ])
```

For flake consumers, the same are exposed as the following outputs:
- `nix-python-import.overlays.default`
- `nix-python-import.lib.forPython`

The overlay changes no store paths: `withPackagesIndexed` and
`buildEnvIndexed` are added beside `withPackages` and `buildEnv` as passthru
attributes, so nothing downstream rebuilds.

### Indexing every environment

A second overlay, `npi.overlayEverywhere` or the flake output
`overlays.everywhere`, goes further: for every interpreter, `withPackages`
and `buildEnv` themselves build indexed environments, so every Python
environment in the package set is indexed, with no opt-out:

```nix
let
  npi = import /path/to/nix-python-import;
  pkgs = import <nixpkgs> {
    overlays = [ npi.overlayEverywhere ];
  };
in
pkgs.python3.withPackages (ps: [ ps.numpy ])
```

Unlike the default overlay, this changes the store path of every Python
environment, and so of everything built with one. Hundreds of nixpkgs
packages build with a `withPackages` environment, `gobject-introspection`
among them, so much of nixpkgs that involves Python rebuilds from source
instead of coming from the binary cache; use it with a binary cache of your
own. Interpreters and Python packages keep their store paths, and
interpreters that cannot build indexes, such as cross-compiled ones, keep
their standard environments.

## Import behavior

`withPackagesIndexed` follows the same import rules as a regular
`withPackages` environment; only the lookup changes. `PYTHONPATH`, user
site-packages, `.pth` files, zip imports, custom import hooks and runtime
changes to `sys.path` keep their usual precedence, and namespace packages can
span indexed and non-indexed paths as usual.

Pure-Python modules run from indexed bytecode, while native extensions are
opened from their original files by CPython. Module paths are unchanged, so
tracebacks, `inspect.getsource()`, `importlib.resources` and distribution
metadata continue to work.

Three parts of the standard library ask the filesystem questions whose
answers Nix fixed at build time, and the index answers them instead:

- `os.path.exists()` and `os.path.realpath()` of a module file the index
  has found return without a syscall. `inspect.getmodule()` calls both for
  every imported module, and `realpath` walks every symlink of an
  environment, which made it the largest source of `lstat` calls in an
  indexed process.
- `importlib.metadata` reads the distributions of an indexed directory from
  the index, so `entry_points()`, `version()`, `metadata()` and
  `distributions()` open no `dist-info` files. Directories on `sys.path`
  that are not indexed are still scanned, in `sys.path` order.
- `linecache.checkcache()` never revalidates a file the index has found,
  as it cannot have changed. Files elsewhere keep their size and mtime
  checks.

Only what an index has found is answered from it: a module imported before
the importer was activated, or a frozen module such as `importlib.machinery`
whose `__file__` names a source file it was not loaded from, is still
resolved on the filesystem.

The index is authoritative for the directories it covers, which are
immutable store paths: a module missing from the index is reported missing
without touching the filesystem. Source that failed to compile at build time
is left to Python's own loader, which raises the `SyntaxError` at import.

The importer is activated by a `.pth` file during normal `site`
initialization, so `python -S` and embedded interpreters that skip `site`
do not enable it. Indexes hold bytecode for optimization level 0 only, so
`python -O` and `python -OO` run without the importer. Packages that
shadow standard library modules through `ignoreCollisions` are not
supported.

Several indexed environments can be active in one process, such as a
second environment's site-packages added through `NIX_PYTHONPATH` or
`site.addsitedir`: each serves its own directories and leaves the others to
theirs.

To run an indexed environment without the importer, for example to rule it
out while debugging, set `NIX_PYTHON_IMPORT=0`. Python then imports exactly
as it would from the same environment built with `withPackages`.

## How it works

An index describes one directory: the modules found under it and where
their bytecode is, where its symlinks lead, and the files of its
`.dist-info` and `.egg-info` directories. Building one is a scan plus
`compile()` under the interpreter it is for, run at Nix build time:

- one index per interpreter for its standard library,
- one index per package for its site-packages,
- one index per environment for its final site-packages, built after the
  environment is assembled. Instead of compiling again it copies the
  bytecode from the package indexes, so it holds everything it serves.

The environment's site-packages holds that index, a copy of the standard
library index, and the importer itself rather than links to them, so a
process importing pure-Python modules touches no store path beyond the
environment's and the interpreter's. The `.pth` file installs both indexes.
Each becomes an entry in `sys.path_hooks` that claims the `sys.path` entries
it covers and serves `find_spec` from memory. Bytecode is read zero-copy from
the memory-mapped index files.

Indexes record absolute store paths, and are also served at the same
relative paths under the environment whose site-packages the `.pth` file
was found in, as Python spells it. That is what makes a symlinked profile
or `nix build` result of an environment work: Python sees the symlink
spelling everywhere, and so does the index. Because each environment's
indexes are bound to its own prefix only, a second environment in the same
process never claims the first one's directories.

Path hooks were chosen over a `sys.meta_path` finder so that Python's own
rules stay in charge: built-in and frozen modules first, `sys.path` order
authoritative, other hooks and finders ahead of ours keeping their priority.

Whenever the finder resolves a module, it records the real path of its file,
derived from the index's symlinks: a path that is not a recorded symlink is
its parent's real path plus its name. `install` then replaces
`os.path.exists`, `os.path.realpath` and `linecache.checkcache` with
functions that answer for recorded files from that table and fall back to
the originals otherwise, and `PathFinder.find_distributions`, which
`importlib.metadata` consults, with one that serves indexed directories
from their indexes. A `PathDistribution` is given a path object that reads
its files from the index, so everything built on `importlib.metadata`
works unchanged.

## Development

```sh
nix develop
python3 -m unittest discover --verbose --start-directory tests
```

`nix flake check` runs the unit tests and the checks in `tests/nix`, which
cover activation, the overlay and library API, the everywhere overlay, and
real scientific stacks.

## License

The source code developed for nix-python-import is licensed under MIT License.

[ci-badge]: https://github.com/pdtpartners/nix-python-import/actions/workflows/ci.yml/badge.svg
[ci]: https://github.com/pdtpartners/nix-python-import/actions?query=workflow%3ACI
