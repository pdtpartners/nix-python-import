"""Build test indexes and run each import scenario in a fresh interpreter."""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMPORTER = ROOT / "nix_importer.py"
TIMEOUT = 120
INHERITED = (
    "NIX_PYTHON_IMPORT",
    "NIX_PYTHONPATH",
    "PYTHONHOME",
    "PYTHONNOUSERSITE",
    "PYTHONOPTIMIZE",
    "PYTHONPATH",
    "PYTHONSAFEPATH",
    "PYTHONUSERBASE",
)
# The .pth file of an indexed environment, as nix/indexed-env.nix writes it.
PTH = "import nix_importer; nix_importer.install({indexes})\n"
# Prefer the checkout over any installed copy of nix_importer.
sys.path.insert(0, str(ROOT))


def write(path, text=""):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


def check(command, **kwargs):
    completed = subprocess.run(
        command, text=True, capture_output=True, timeout=TIMEOUT, **kwargs
    )
    if completed.returncode:
        raise AssertionError(
            f"command failed: {command!r}\n{completed.stdout}\n{completed.stderr}"
        )
    return completed


def pack(prefix, directory, output, reuse=(), **kwargs):
    """Run the indexer with any existing indexes supplied by the test."""
    command = [sys.executable, str(IMPORTER), str(prefix), directory, str(output), *map(str, reuse)]
    return check(command, **kwargs)


def run(source, *, indexes=(), path=(), env=None, flags=(), importer=ROOT):
    """Install the indexes in a fresh interpreter, then run the test code.

    Put the importer directory first on sys.path and append the entries
    in path. Use env to set PYTHONPATH when a fixture needs higher priority.

    Test code can call spy(module, *names, prefix=...) to log calls under
    that prefix. Each entry in touched is a (function name, path) pair.
    """
    bootstrap = f"""
import os, sys
sys.path += {[str(p) for p in path]!r}
sys.path.insert(0, {str(importer)!r})
import nix_importer
nix_importer.install(*{[str(i) for i in indexes]!r})

touched = []
def spy(module, *names, prefix):
    for name in names:
        def wrapper(path, *args, function=getattr(module, name), name=name, **kwargs):
            if isinstance(path, (str, os.PathLike)) and os.fspath(path).startswith(prefix):
                touched.append((name, os.fspath(path)))
            return function(path, *args, **kwargs)
        setattr(module, name, wrapper)

exec(compile({textwrap.dedent(source)!r}, "<test>", "exec"), {{"__name__": "__main__", "spy": spy, "touched": touched}})
"""
    environment = {k: v for k, v in os.environ.items() if k not in INHERITED}
    environment.update(env or {})
    return check([sys.executable, *flags, "-c", bootstrap], env=environment)
