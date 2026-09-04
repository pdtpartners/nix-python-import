#!/usr/bin/env python3
"""Measure the wall time, syscall counts and store paths shown in the README.

Usage: bench.py STRACE STANDARD INDEXED, the last two being Python interpreters.
"""

import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WORKLOADS = (
    ("Startup, no-op", "pass"),
    ("`import numpy`", "import numpy"),
    ("`inspect.getmodule`", "import inspect, numpy; inspect.getmodule(numpy.show_config.__code__)"),
    ("`importlib.metadata`", "import numpy; from importlib import metadata; metadata.entry_points(); metadata.version('numpy')"),
    ("`inspect.getsource`, 20 times", "import inspect, numpy; [inspect.getsource(numpy.show_config) for _ in range(20)]"),
)
RUNS = 15
QUOTED = re.compile(r'"(/nix/store/[^"]*)"')
STORE = re.compile(r"/nix/store/[a-z0-9]{32}-[^/]+")


def wall_time(python, source):
    """Median milliseconds to run source in a fresh interpreter."""
    times = []
    for _ in range(RUNS):
        started = time.perf_counter()
        subprocess.run([python, "-I", "-c", source], check=True, capture_output=True)
        times.append(time.perf_counter() - started)
    return statistics.median(times) * 1000


def syscalls(strace, python, source):
    """Count the syscalls of running source in a fresh interpreter."""
    with tempfile.TemporaryDirectory() as directory:
        summary = Path(directory, "summary")
        subprocess.run(
            [strace, "-qq", "-f", "-c", "-U", "calls,name", "-o", summary, "--", python, "-I", "-c", source],
            check=True,
            capture_output=True,
            env={**os.environ, "LC_ALL": "C"},
        )
        total = [line for line in summary.read_text().splitlines() if line.strip().endswith("total")]
        return int(total[-1].split()[0])


def store_paths(strace, python, source):
    """Count the store paths touched by running source in a fresh interpreter, symlink targets included."""
    with tempfile.TemporaryDirectory() as directory:
        trace = Path(directory, "trace")
        subprocess.run(
            [strace, "-qq", "-f", "-e", "trace=%file", "-o", trace, "--", python, "-I", "-c", source],
            check=True,
            capture_output=True,
        )
        paths = set()
        for path in QUOTED.findall(trace.read_text()):
            for resolved in (path, os.path.realpath(path)):
                paths.update(STORE.findall(resolved))
        return len(paths)


def main(strace, *pythons):
    print("| Workload | Standard | Indexed |")
    print("| --- | --- | --- |", flush=True)
    for label, source in WORKLOADS:
        cells = []
        for python in pythons:
            cells.append(
                f"{wall_time(python, source):.1f} ms, {syscalls(strace, python, source):,} syscalls, "
                f"{store_paths(strace, python, source)} store paths"
            )
        print(f"| {label} | {' | '.join(cells)} |", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
