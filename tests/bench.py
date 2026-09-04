#!/usr/bin/env python3
"""Measure the wall time and syscall counts shown in the README.

Usage: bench.py STRACE STANDARD INDEXED, the last two being Python interpreters.
"""

import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WORKLOADS = (("Startup, no-op", "pass"), ("`import numpy`", "import numpy"))
RUNS = 15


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


def main(strace, *pythons):
    print("| Workload | Standard | Indexed |")
    print("| --- | --- | --- |", flush=True)
    for label, source in WORKLOADS:
        cells = [
            f"{wall_time(python, source):.1f} ms, {syscalls(strace, python, source):,} syscalls"
            for python in pythons
        ]
        print(f"| {label} | {' | '.join(cells)} |", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
