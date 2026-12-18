# nix-python-import

[![ci][ci-badge]][ci]

`nix-python-import` speeds up Python imports in Nix environments. Nix
already knows which files are in the environment at build time. It can
save Python thousands of filesystem calls by packing the module paths
and bytecode into an index.

In our Linux benchmark, indexing cut the number of system calls for
`import numpy` from 3,374 to 755. Elapsed time fell from 70.3 ms to 64.1 ms.
Running `python -c 'pass'` took an extra 0.6 ms.

## Usage

Add the default overlay and use `withPackagesIndexed` wherever you want
an indexed environment. Replace `/path/to/nix-python-import` with the path
to your checkout.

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

The overlay adds two builders to each native CPython 3 interpreter.
`withPackagesIndexed` takes the same package selection function as
`withPackages`. You can also pass any of the usual `buildEnv.override`
options to `buildEnvIndexed.override`.

Both builders live in `passthru`, so adding the overlay leaves existing
store paths unchanged. You choose which environments to index.

### Without an overlay

Use `forPython` to add the builders to a single interpreter.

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

### Index every environment

`overlayEverywhere` replaces `withPackages` and `buildEnv` with their indexed
versions. This also affects environments that nixpkgs builds internally.

```nix
let
  npi = import /path/to/nix-python-import;
  pkgs = import <nixpkgs> {
    overlays = [ npi.overlayEverywhere ];
  };
in
pkgs.python3.withPackages (ps: [ ps.numpy ])
```

**Expect rebuilds.** Each indexed environment gets a new store path, as
does anything built with it. That includes packages you might not expect,
such as `gobject-introspection`. Consider using your own binary cache if
you enable indexing across nixpkgs.

The overlay leaves the interpreter and individual Python packages alone.
Cross-compiled interpreters keep their usual environments because the
indexer needs to run the target interpreter at build time.

### Flake outputs

With `nix-python-import` as a flake input, you can skip the local import
and substitute the corresponding flake output in each example.

| Local checkout | Flake input |
| --- | --- |
| `npi.overlay` | `nix-python-import.overlays.default` |
| `npi.forPython` | `nix-python-import.lib.forPython` |
| `npi.overlayEverywhere` | `nix-python-import.overlays.everywhere` |

## Benchmarks

The [benchmark](./tests/bench.py) compares
`python3.withPackages (ps: [ ps.numpy ])` with the same environment built
using `withPackagesIndexed`. Each row includes interpreter startup.
The last three include `import numpy` too.

| Workload                      | Standard                                | Indexed                               |
| ----------------------------- | --------------------------------------- | ------------------------------------- |
| Startup, no-op                | 12.6 ms, 553 syscalls, 8 store paths    | 13.2 ms, 494 syscalls, 8 store paths  |
| `import numpy`                | 70.3 ms, 3,374 syscalls, 12 store paths | 64.1 ms, 755 syscalls, 12 store paths |
| `inspect.getmodule`           | 74.0 ms, 5,848 syscalls, 12 store paths | 64.5 ms, 800 syscalls, 12 store paths |
| `importlib.metadata`          | 90.2 ms, 4,816 syscalls, 15 store paths | 80.0 ms, 898 syscalls, 15 store paths |
| `inspect.getsource`, 20 times | 71.2 ms, 3,403 syscalls, 12 store paths | 64.4 ms, 762 syscalls, 12 store paths |

Times are medians of 15 runs on Linux with a warm page cache. The benchmark
uses separate `strace` runs to count system calls and distinct store paths,
including symlink targets.

Fewer filesystem calls can make a bigger difference when the Nix store
lives on a network filesystem. If your store fetches whole paths on first
access, the path count matters too. It stayed the same in all five tests.

You can run the benchmark on Linux with Nix.

```sh
nix run github:pdtpartners/nix-python-import#bench
```

## Import behavior

Python still checks built-in and frozen modules first, then searches
`sys.path` in order. The importer adds a hook for each index at the front
of `sys.path_hooks`. You can give a custom hook priority by inserting it
ahead of the index hooks.

`PYTHONPATH`, user site-packages, `.pth` files and zip archives work as
usual. You can change `sys.path` at runtime, and a namespace package can
span indexed and unindexed directories.

Within an indexed directory, Python trusts the index. If a module is
missing, the search moves on to the next entry without checking the disk.
That's safe because files in the Nix store are immutable.

The importer loads pure Python modules from bytecode and keeps their
original filenames for tracebacks, `inspect` and `importlib.resources`.
CPython loads native extensions directly from disk. If a source file
fails to compile at build time, Python tries it again on import, so you
still get a `SyntaxError` at the usual point.

### Limitations

A `.pth` file activates the importer during `site` initialization.
`python -S` and embedded interpreters that skip `site` bypass it.
`python -O` and `python -OO` also bypass it because the index contains
only unoptimized bytecode.

Using `ignoreCollisions` to shadow standard library modules is unsupported.

## How it works

[`nix_importer.py`](./nix_importer.py) builds the indexes and handles
imports. It uses only the Python standard library.

### Building the indexes

Nix indexes the standard library once per interpreter and `site-packages`
once per package. Environments that share an interpreter or a package
can reuse that work.

After `buildEnv` runs your `postBuild` script, the indexer scans the
finished environment. It follows symlinks to find the right bytecode
for each source file, even when two packages provide the same filename.
The indexer copies that bytecode from the package indexes and compiles
any new source files.

The environment keeps local copies of the importer and the standard
library index alongside its own index in `site-packages`. Loading pure
Python bytecode then requires no reads from individual package store paths.

### Looking up modules

At startup, the importer memory-maps both indexes. It decodes the entries
for each top-level directory on first use. Each index recognizes both the
original store path and the prefix Python used to load the importer.
Run Python through a symlink such as `./result` and module filenames
keep that prefix.

The importer also uses the index to avoid repeated filesystem checks in
the standard library.

- A single call to `inspect.getmodule()` can walk the symlinks for every
  loaded module. The importer caches real paths for modules it finds,
  including those Python loaded from indexed directories before activation.
  It patches `os.path.exists()` and `os.path.realpath()` to use that cache.
- `inspect.getsource()` reads the source file on the first call. For cached
  module paths, `linecache.checkcache()` skips the usual size and timestamp
  checks on subsequent calls. It still checks files elsewhere.
- `importlib.metadata` gets distribution metadata through
  `PathFinder.find_distributions()`. The importer reads `.dist-info` and
  `.egg-info` files from the index for queries such as `version()` and
  `entry_points()`. Python scans other directories in `sys.path` order.

## Development

Run the Python tests from the repository root.

```sh
nix develop
python3 -m unittest discover --verbose --start-directory tests
```

`nix flake check` also runs the [Nix integration tests](./tests/nix).
They cover activation, both overlays, `forPython`, cross-compilation and
imports from scientific Python packages.

## License

[MIT](./LICENSE)

[ci-badge]: https://github.com/pdtpartners/nix-python-import/actions/workflows/ci.yml/badge.svg
[ci]: https://github.com/pdtpartners/nix-python-import/actions?query=workflow%3ACI
