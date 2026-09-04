# nix-python-import

[![ci][ci-badge]][ci]

`nix-python-import` makes Python import faster in Nix-built environments.

Nix knows every file of an environment when it builds it, so Python should
not rediscover them with thousands of `stat`, `listdir` and `open` calls every
time a process starts. Instead, the environment ships an *index* of its
modules and their bytecode, and a small importer answers imports from it.

The whole implementation is one dependency-free Python file,
[`nix_importer.py`](./nix_importer.py). It is both the importer and the tool
that builds indexes.

## Results

Measured on `python3.withPackages (ps: [ ps.numpy ])` against the same
environment built with `withPackagesIndexed`, Linux, warm page cache, median
of 15 runs:

| Workload       | Standard                              | Indexed                             |
| -------------- | ------------------------------------- | ----------------------------------- |
| Startup, no-op | 13.9 ms, 513 syscalls, 6 store paths  | 14.7 ms, 433 syscalls, 6 store paths |
| `import numpy` | 83.2 ms, 3,322 syscalls, 10 store paths | 74.1 ms, 682 syscalls, 10 store paths |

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

The overlay changes no store paths: `withPackagesIndexed` is added beside
`withPackages` as a passthru attribute, so nothing downstream rebuilds.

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

## How it works

An index describes one directory: the modules found under it, and where
their bytecode is. Building one is a scan plus `compile()` under the
interpreter it is for, run at Nix build time:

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
relative paths under whichever prefix the importer was imported from. That
is what makes a symlinked profile or `nix build` result of an environment
work: Python sees the symlink spelling everywhere, and so does the index.

Path hooks were chosen over a `sys.meta_path` finder so that Python's own
rules stay in charge: built-in and frozen modules first, `sys.path` order
authoritative, other hooks and finders ahead of ours keeping their priority.

## Development

```sh
nix develop
python3 -m unittest discover --verbose --start-directory tests
```

`nix flake check` runs the unit tests and the checks in `tests/nix`, which
cover activation, the overlay and library API, and real scientific stacks.

## License

The source code developed for nix-python-import is licensed under MIT License.

[ci-badge]: https://github.com/pdtpartners/nix-python-import/actions/workflows/ci.yml/badge.svg
[ci]: https://github.com/pdtpartners/nix-python-import/actions?query=workflow%3ACI
