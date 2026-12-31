"""Loop-core shim: canonical code in loop_core.traces; vendored fallback default.

Until loop-core is published and added as a dependency, _vendored_traces.py
keeps this repo self-contained/offline. LOOP_USE_CORE=1 (loop-core installed)
switches canonical names to the shared implementation; repo-specific
names/defaults remain vendored.
"""

import os as _os

from ._vendored_traces import (  # noqa: F401
    PILLARS,
    SEVERITIES,
    SEVERITY_RANK,
    TRACE_FIELDS,
    TraceReadResult,
    find_trace_files,
    normalize_trace,
    parse_timestamp,
    read_trace_file,
    read_traces_dir,
    sort_traces,
)

__all__ = [
    "PILLARS",
    "SEVERITIES",
    "SEVERITY_RANK",
    "TRACE_FIELDS",
    "TraceReadResult",
    "find_trace_files",
    "normalize_trace",
    "parse_timestamp",
    "read_trace_file",
    "read_traces_dir",
    "sort_traces",
    "USING_LOOP_CORE",
]

USING_LOOP_CORE = False
if _os.environ.get("LOOP_USE_CORE") == "1":
    try:
        from loop_core.traces import (  # noqa: F401  # type: ignore[no-redef]
            PILLARS,
            SEVERITIES,
            SEVERITY_RANK,
            TRACE_FIELDS,
            TraceReadResult,
            find_trace_files,
            normalize_trace,
            parse_timestamp,
            read_trace_file,
            read_traces_dir,
            sort_traces,
        )

        USING_LOOP_CORE = True
    except ImportError:
        pass
