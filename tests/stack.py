"""Import a stack of packages in an indexed environment.

Usage: stack.py MODULE... Every module imported from the environment's
site-packages must have come from the index.
"""

import importlib
import os
import sys

import nix_importer

for name in sys.argv[1:]:
    assert isinstance(importlib.import_module(name).__loader__, nix_importer.Loader), name

site = os.path.dirname(nix_importer.__file__)
for module in list(sys.modules.values()):
    origin = getattr(getattr(module, "__spec__", None), "origin", None) or ""
    if origin.startswith(f"{site}/") and origin.endswith(".py") and module is not nix_importer:
        assert isinstance(module.__loader__, nix_importer.Loader), origin
