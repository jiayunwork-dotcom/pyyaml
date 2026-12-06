"""Startup path bootstrap so ``import yaml`` from the workspace resolves to
the bundled, extended PyYAML source under ``lib/`` even when Python is
launched as ``python script.py`` / ``python -m pytest`` from /workspace.

The sender/receiver/test scripts also insert the path themselves, so this
file is only a convenience safety net.  It is intentionally idempotent and
does not monkeypatch anything: the extension lives in ``lib/yaml`` itself.
"""

import os
import sys

_LIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib")
if os.path.isdir(_LIB) and _LIB not in sys.path:
    sys.path.insert(0, _LIB)
