"""Pytest collection bootstrap for the workspace.

The YAML package used by this task lives in ``lib/`` (the repository's
``setup.py`` declares ``package_dir={'': 'lib'}``) and is not installed into
site-packages.  Make sure every pytest process started from the workspace
imports that copy, which carries the ``redact_paths`` /
``require_redacted`` extension.
"""

import os
import sys

_LIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib")
if os.path.isdir(_LIB) and _LIB not in sys.path:
    sys.path.insert(0, _LIB)
