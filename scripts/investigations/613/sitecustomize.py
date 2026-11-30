"""Import-time shim that arms the issue #613 child-process tracer.

author: Stephen Eaton

Python imports ``sitecustomize`` from the first ``sys.path`` entry that has
one, so the measurement runner puts this directory on ``PYTHONPATH`` and
every child of the gates command inherits the tracer's arming condition. The
tracer itself decides whether a process is one it traces (``bw613_trace.arm``).

A ``sitecustomize`` further along ``sys.path`` still runs: this shim loads the
next one it finds under a private module name, so an interpreter that relied
on one keeps its behaviour.
"""

from __future__ import annotations

import contextlib
import importlib.util
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))

if os.environ.get("BW613_TRACE_DIR"):
    # The probe never breaks an interpreter it was not meant for.
    with contextlib.suppress(Exception):
        from bw613_trace import arm

        arm()


def _chain() -> None:
    for entry in sys.path:
        if not entry or os.path.abspath(entry) == _HERE:
            continue
        candidate = os.path.join(entry, "sitecustomize.py")
        if not os.path.isfile(candidate):
            continue
        spec = importlib.util.spec_from_file_location("_bw613_chained_sitecustomize", candidate)
        if spec is not None and spec.loader is not None:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        return


_chain()
