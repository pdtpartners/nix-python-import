#!/usr/bin/env python3
"""Generate the README benchmark tables.

    bench.py STRACE STANDARD INDEXED

Pass the paths to strace and the two Python interpreters. Measure elapsed
time separately so tracing doesn't affect it.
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
    """Return the median runtime in milliseconds, including interpreter startup."""
    times = []
    for _ in range(RUNS):
        started = time.perf_counter()
        subprocess.run([python, "-I", "-c", source], check=True, capture_output=True)
        times.append(time.perf_counter() - started)
    return statistics.median(times) * 1000


def syscalls(strace, python, source):
    """Return call counts and total system time in milliseconds across all threads."""
    with tempfile.TemporaryDirectory() as directory:
        summary = Path(directory, "summary")
        subprocess.run(
            [strace, "-qq", "-f", "-c", "-U", "calls,total-time,name", "-o", summary, "--", python, "-I", "-c", source],
            check=True,
            capture_output=True,
            env={**os.environ, "LC_ALL": "C"},
        )
        counts = {}
        for line in summary.read_text().splitlines():
            fields = line.split()
            if len(fields) == 3 and fields[0].isdigit():
                calls, seconds, name = fields
                counts[name] = int(calls)
                if name == "total":
                    return counts, float(seconds) * 1000
        raise ValueError("Missing total in strace summary")


def store_paths(strace, python, source):
    """Count distinct store paths in the file trace, including symlink targets."""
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


def numpy_table(standard, indexed):
    print("| Metric | Without index | With index | Reduction |")
    print("| --- | ---: | ---: | ---: |")
    for label, before in standard.items():
        after = indexed[label]
        reduction = f"{1 - after / before:.1%}" if before else "—"
        if isinstance(before, int):
            print(f"| {label} | {before:,} | {after:,} | {reduction} |")
        else:
            print(f"| {label} | {before:.2f} ms | {after:.2f} ms | {reduction} |")
    print()


def main(strace, *pythons):
    rows = []
    numpy = []
    for label, source in WORKLOADS:
        cells = []
        for python in pythons:
            elapsed = wall_time(python, source)
            counts, system = syscalls(strace, python, source)
            if source == "import numpy":
                times = [system] + [syscalls(strace, python, source)[1] for _ in range(RUNS - 1)]
                numpy.append({
                    "Total syscalls": counts["total"],
                    "`newfstatat`": counts.get("newfstatat", 0),
                    "`openat`": counts.get("openat", 0),
                    "Time in syscalls": statistics.median(times),
                    "Elapsed time": elapsed,
                })
            paths = store_paths(strace, python, source)
            cells.append(f"{elapsed:.1f} ms, {counts['total']:,} syscalls, {paths} store paths")
        rows.append(f"| {label} | {' | '.join(cells)} |")

    numpy_table(*numpy)
    print("| Workload | Standard | Indexed |")
    print("| --- | --- | --- |")
    print(*rows, sep="\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
