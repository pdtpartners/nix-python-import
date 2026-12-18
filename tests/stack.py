"""Check indexed imports and file access in a Python environment.

    stack.py MODULE ...

Check the loader for each requested module and its Python dependencies.
Once imports finish, only the first source lookup should need to read
from site-packages.
"""

import importlib
import inspect
import io
import os
import sys
from importlib import metadata

import nix_importer

modules = [importlib.import_module(name) for name in sys.argv[1:]]
for module in modules:
    assert isinstance(module.__loader__, nix_importer.Loader), module.__name__

site = os.path.dirname(nix_importer.__file__)
for module in list(sys.modules.values()):
    origin = getattr(getattr(module, "__spec__", None), "origin", None) or ""
    if origin.startswith(f"{site}/") and origin.endswith(".py") and module is not nix_importer:
        assert isinstance(module.__loader__, nix_importer.Loader), origin

touched = []


def spy(module, *names):
    """Record calls to the named functions for paths under site-packages."""
    for name in names:

        def wrapper(path, *args, function=getattr(module, name), name=name, **kwargs):
            if isinstance(path, (str, os.PathLike)) and os.fspath(path).startswith(site):
                touched.append((name, os.fspath(path)))
            return function(path, *args, **kwargs)

        setattr(module, name, wrapper)


spy(os, "stat", "lstat", "readlink", "listdir")
spy(io, "open")
functions = [
    next(f for f in vars(module).values() if inspect.isfunction(f) and f.__code__.co_filename in nix_importer.found)
    for module in modules
]
for function in functions:
    assert inspect.getmodule(function.__code__), function
assert metadata.entry_points() is not None
for name in [distribution.metadata["Name"] for distribution in metadata.distributions()]:
    assert metadata.version(name)
assert not touched, touched

for function in functions:
    source = inspect.getsource(function)  # Populate linecache before measuring.
    touched.clear()
    assert inspect.getsource(function) == source
    assert not touched, touched
