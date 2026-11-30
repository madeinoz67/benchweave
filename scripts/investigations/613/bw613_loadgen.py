"""CPU load generator for the issue #613 loaded condition.

author: Stephen Eaton

Bounded by construction. One process runs one single-threaded deterministic
busy loop, so a generator can never occupy more than one CPU. It ends at
whichever of these comes first:

- the stop file appears (the runner touches it when a loaded block ends), or
- ``--max-seconds`` elapse: a wall-clock ceiling, so a runner that dies hard
  leaves generators that still stop by themselves.

The runner also caps how many generators it starts and writes both ceilings
into each record's ``load_profile``. The loop runs at full duty cycle: that
is the ADR's load definition (contention scaled to effective capacity), and
throttling it would change the loaded arm.

The work is fixed-point integer arithmetic on a 61-bit state, so every
generator does the same work and the rate depends only on the host.

    python bw613_loadgen.py <stop-file> [--max-seconds N]

On exit it prints one JSON line: the iterations completed, the elapsed
seconds, what stopped it and the final state. The runner records the rate so
a reader can confirm the generators ran and see how much they were contended
themselves.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

_CHUNK = 1_000_000
_MASK = (1 << 61) - 1
DEFAULT_MAX_SECONDS = 120.0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("stop_file", type=Path)
    parser.add_argument("--max-seconds", type=float, default=DEFAULT_MAX_SECONDS)
    args = parser.parse_args(argv)
    ceiling = max(0.0, args.max_seconds)
    state = 0x2545F4914F6CDD1D
    iterations = 0
    started = time.monotonic()
    deadline = started + ceiling
    stopped_by = "ceiling"
    while True:
        if args.stop_file.exists():
            stopped_by = "stop-file"
            break
        if time.monotonic() >= deadline:
            break
        for _ in range(_CHUNK):
            state = (state * 6364136223846793005 + 1442695040888963407) & _MASK
        iterations += _CHUNK
    elapsed = time.monotonic() - started
    print(
        json.dumps(
            {
                "iterations": iterations,
                "elapsed_s": round(elapsed, 3),
                "rate_per_s": round(iterations / elapsed) if elapsed else None,
                "stopped_by": stopped_by,
                "max_seconds": ceiling,
                "state": state,
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
