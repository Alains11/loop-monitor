"""loop-monitor: single dashboard for The Loop suite.

Reads the shared JSONL trace contract emitted by the Operate, Verify, and
Improve & Govern repos, plus the Govern model registry, and renders one
local dashboard (127.0.0.1:8090) with an owner-only chat over the snapshot.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
