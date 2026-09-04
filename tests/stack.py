"""Import a stack of packages in an indexed environment.

Usage: stack.py MODULE... Every module imported from the environment's
site-packages must have come from the index, and inspecting the imported
code or reading the environment's distribution metadata must not touch
site-packages on the filesystem.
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
    """Record in touched the calls of the named functions of module on paths under site."""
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
    source = inspect.getsource(function)  # the one read of the source file
    touched.clear()
    assert inspect.getsource(function) == source
    assert not touched, touched
