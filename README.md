# nix-python-import

[![ci][ci-badge]][ci]

`nix-python-import` cuts down on the filesystem calls Python makes when
importing modules in Nix-built environments. We use it in production at PDT.

Here's what it took to start Python and `import numpy` in our
[Linux benchmark](#results).

| Metric           | Without index | With index | Reduction |
| ---------------- | ------------: | ---------: | --------: |
| Total syscalls   |         3,344 |        707 |     78.9% |
| `newfstatat`     |           527 |         86 |     83.7% |
| `openat`         |           342 |         96 |     71.9% |
| Time in syscalls |      15.69 ms |    4.10 ms |     73.9% |
| Elapsed time     |    1210.06 ms | 1296.27 ms |     -7.1% |

Nix knows every file in an environment when it builds it, so why should
Python have to rediscover them with thousands of `stat`, `listdir` and
`open` calls every time you start a process?

Instead, the environment ships an *index* of its modules and their
bytecode. The nice thing about an immutable store is that we can trust
the index even when it tells us a module *isn't* there. Python can move
on to the next directory without checking the filesystem.

The whole implementation is one dependency-free Python file,
[`nix_importer.py`](./nix_importer.py). It is both the importer and the
tool that builds the indexes.

## Usage

If you already use `python3.withPackages`, you can keep your package
selection as is. Just add the overlay and change `withPackages` to
`withPackagesIndexed`, as in this example using a local checkout.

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

If you use `buildEnv.override` to customize your environment, there's a
`buildEnvIndexed.override` that takes the same options.

The overlay adds both builders to each native CPython 3 interpreter as
`passthru` attributes, so you can apply it without changing a single
store path. Nothing downstream rebuilds until you switch an environment
over.

### Without an overlay

If you'd like to try it on just one interpreter, `forPython` gives you
the same two builders without having to apply an overlay to nixpkgs.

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

### Indexing every environment

You can also go the other way and have `withPackages` and `buildEnv`
themselves build indexed environments. With `overlayEverywhere`, even
the calls to `withPackages` inside nixpkgs pick up the importer.

```nix
let
  npi = import /path/to/nix-python-import;
  pkgs = import <nixpkgs> {
    overlays = [ npi.overlayEverywhere ];
  };
in
pkgs.python3.withPackages (ps: [ ps.numpy ])
```

It's easy to underestimate how much of nixpkgs this will rebuild.
`gobject-introspection`, for instance, uses a Python environment at
build time. Changing the store path of that environment changes the
store path of `gobject-introspection` and, in turn, of everything that
depends on it. If you go this route, you'll probably want a binary
cache of your own.

The interpreter and individual Python packages keep their store paths.
Cross-compiled interpreters keep their usual environments as well, since
we need to run the target interpreter at build time to compile the bytecode.

### Flake outputs

If you have `nix-python-import` as a flake input, you can drop the
`npi = import ...` line in any of the examples above and use the
corresponding flake output.

| Local checkout | Flake input |
| --- | --- |
| `npi.overlay` | `nix-python-import.overlays.default` |
| `npi.forPython` | `nix-python-import.lib.forPython` |
| `npi.overlayEverywhere` | `nix-python-import.overlays.everywhere` |

## Results

We compared `python3.withPackages (ps: [ ps.numpy ])` with the same
environment built using `withPackagesIndexed` on x86-64 Linux, with
CPython 3.13.12 and NumPy 2.4.2.

| Workload                      | Standard                                  | Indexed                                 |
| ----------------------------- | ----------------------------------------- | --------------------------------------- |
| Startup, no-op                | 97.8 ms, 533 syscalls, 7 store paths      | 103.6 ms, 453 syscalls, 7 store paths   |
| `import numpy`                | 1210.1 ms, 3,344 syscalls, 11 store paths | 1296.3 ms, 707 syscalls, 11 store paths |
| `inspect.getmodule`           | 1667.4 ms, 5,820 syscalls, 11 store paths | 967.0 ms, 752 syscalls, 11 store paths  |
| `importlib.metadata`          | 1494.1 ms, 4,788 syscalls, 14 store paths | 1288.1 ms, 849 syscalls, 14 store paths |
| `inspect.getsource`, 20 times | 1413.8 ms, 3,372 syscalls, 11 store paths | 1125.8 ms, 715 syscalls, 11 store paths |

How much time does skipping a few thousand system calls actually save?
In an earlier run, starting Python and importing NumPy went from 70.3 ms
to 64.1 ms. On the heavily loaded machine we used for the tables above,
the same command took 7.1% longer with the index, even though Python
spent 73.9% less time in system calls.

We'd expect those calls to matter most if your Nix store lives on a
network filesystem. And if your store fetches a whole store path the
first time you touch it, you might also care how many distinct paths
Python visits along the way. We counted those too, including symlink
targets, and the count stayed the same in all five cases.

The [benchmark](./tests/bench.py) includes interpreter startup in every
row and `import numpy` in the last three workloads as well. Both timings
are medians of 15 runs with a warm page cache. We use `strace -f -c` to
measure system CPU time spent in syscalls across all threads and run
Python separately without tracing to measure elapsed time.

You can run the same benchmark on Linux with Nix.

```sh
nix run github:pdtpartners/nix-python-import#bench
```

## Import behavior

If you happen to name your script `numpy.py` and try to `import numpy`
from it, you can still end up importing your own script, just as you
would with `withPackages`.

We use path hooks so that Python's own import rules stay in charge.
Python checks built-in and frozen modules first, then works its way
down `sys.path`. The importer only gets a say when Python reaches a
directory we've indexed.

`PYTHONPATH`, user site-packages, `.pth` files, zip imports and runtime
changes to `sys.path` all work as usual, and a namespace package can span
indexed and unindexed directories. We install one hook per index at the
front of `sys.path_hooks`, so you can give a custom hook priority by
inserting it ahead of ours.

Pure Python modules run from indexed bytecode, but their filenames stay
the same. Tracebacks still point at your source files, and `inspect` and
`importlib.resources` can find them as usual. CPython loads native
extensions directly from disk. We also leave it up to Python to load
any source file that failed to compile at build time, so you get the
`SyntaxError` when you try to import it.

You can even use several indexed environments in the same process.
If you add another environment's `site-packages` through `NIX_PYTHONPATH`
or `site.addsitedir()`, each index handles its own directories.

If you're debugging an import and want to rule out the importer, set
`NIX_PYTHON_IMPORT=0` before starting Python. That saves you having to
rebuild the environment just to try the same command without the index.

### Limitations

A `.pth` file loads the importer during `site` initialization, so
`python -S` and embedded interpreters that skip `site` run without it.
The same goes for `python -O` and `python -OO`, since the index only
contains bytecode compiled at optimization level 0.

We don't support shadowing standard library modules with `ignoreCollisions`.

## How it works

### Building the indexes

Suppose you add SciPy to the NumPy environment we benchmarked above.
There's no reason to compile NumPy all over again, so Nix indexes
`site-packages` once per package, just as it indexes the standard
library once per interpreter.

There's still a little work to do once `buildEnv` has put the environment
together. Two packages might provide a file with the same name, or you
might have added files of your own in `postBuild`. We scan the finished
`site-packages` and follow the symlinks to see which files actually made
it into the environment. For each source file we can then copy the right
bytecode out of the package index, compiling only what's new.

Why copy the bytecode at all? If we left it in the package indexes,
you might have to fetch a separate store path for every package you
import. We keep the finished index, a copy of the standard library
index and the importer itself in the environment's `site-packages`,
so Python can load all that bytecode from a single store path.

### Looking up modules

At startup the importer memory-maps both indexes, but it only decodes
the entries for a top-level directory the first time it needs them.
In our NumPy and SciPy environment, you can `import numpy` without having
to unpack the list of modules in SciPy.

Each index recognizes both the absolute store path it recorded at build
time and the prefix where Python found that environment's `.pth` file.
If you run Python through a symlink such as `./result`, module filenames
keep that prefix. And if you add a second environment, its indexes use
its own prefix even though Python has already loaded the importer from
the first one.

### After the import

Even after Python has found and loaded a module, the standard library
keeps asking the filesystem questions whose answers Nix fixed at build
time. There are three places where we put the index to use again.

- A single call to `inspect.getmodule()` can walk the symlinks for every
  module you've imported. We already know where those symlinks lead,
  so the importer caches each indexed module's real path and patches
  `os.path.exists()` and `os.path.realpath()` to use that cache. It also
  picks up modules Python loaded from indexed directories before the
  importer got a chance to run.
- The first time you call `inspect.getsource()`, Python still has to
  read the source. Once it's in `linecache`, though, there's no reason
  to keep checking whether it's changed. `linecache.checkcache()` skips
  the size and timestamp checks for cached module paths and keeps doing
  them for files elsewhere.
- To answer a question as simple as `importlib.metadata.version("numpy")`,
  Python needs the distribution metadata. We pack the contents of
  `.dist-info` and `.egg-info` directories into the index as well, so
  `PathFinder.find_distributions()` can serve `version()` and
  `entry_points()` from it while still searching unindexed directories
  in `sys.path` order.

## Development

If you're working on the importer, you can run the Python tests directly
from the root of the repository.

```sh
nix develop
python3 -m unittest discover --verbose --start-directory tests
```

`nix flake check` runs those tests along with the [Nix integration
tests](./tests/nix), which cover activation, both overlays, `forPython`,
cross-compilation and imports from scientific Python packages.

## License

`nix-python-import` is licensed under the [MIT License](./LICENSE).

[ci-badge]: https://github.com/pdtpartners/nix-python-import/actions/workflows/ci.yml/badge.svg
[ci]: https://github.com/pdtpartners/nix-python-import/actions?query=workflow%3ACI
