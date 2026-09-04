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

| Workload       | Standard             | Indexed              |
| -------------- | -------------------- | -------------------- |
| Startup, no-op | 12.5 ms, 553 syscalls | 12.8 ms, 480 syscalls |
| `import numpy` | 72.1 ms, 3,374 syscalls | 65.4 ms, 744 syscalls |

Fewer syscalls matter most where each one is slow, such as a Nix store
served over a network filesystem. Run the benchmark on Linux with:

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
  environment is assembled. Instead of compiling again it references the
  bytecode in the package indexes, so it holds metadata only.

The environment's `.pth` file installs the standard library index and the
environment index. Each becomes an entry in `sys.path_hooks` that claims the
`sys.path` entries it covers and serves `find_spec` from memory. Bytecode is
read zero-copy from memory-mapped index files, which are mapped on first use.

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
