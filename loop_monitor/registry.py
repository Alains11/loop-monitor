"""Loop-core shim: canonical code in loop_core.registry; vendored fallback default.

Until loop-core is published and added as a dependency, _vendored_registry.py
keeps this repo self-contained/offline. LOOP_USE_CORE=1 (loop-core installed)
switches canonical names to the shared implementation; repo-specific
names/defaults remain vendored.
"""

import os as _os

from ._vendored_registry import (  # noqa: F401
    DEMO_ACTIVE_MODEL,
    SENSITIVE_FIELDS,
    load_registry,
    normalize_registry,
)

__all__ = [
    "DEMO_ACTIVE_MODEL",
    "SENSITIVE_FIELDS",
    "load_registry",
    "normalize_registry",
    "USING_LOOP_CORE",
]

USING_LOOP_CORE = False
if _os.environ.get("LOOP_USE_CORE") == "1":
    try:
        from loop_core.registry import (  # noqa: F401  # type: ignore[no-redef]
            DEMO_ACTIVE_MODEL,
            SENSITIVE_FIELDS,
            load_registry,
            normalize_registry,
        )

        USING_LOOP_CORE = True
    except ImportError:
        pass
