"""Workspace-level ``yaml`` shim package.

The task ships the complete, extended PyYAML 6.0.3 source under
``/workspace/lib/yaml`` (see ``setup.py`` with ``package_dir={'': 'lib'}``);
nothing is installed into site-packages.  This directory previously held
only the Cython sources (``_yaml.pyx`` ...) and, without an ``__init__``,
Python treated it as a namespace package named ``yaml`` that lacked
``safe_dump``.

This ``__init__`` redirects the package's submodule search path to the
bundled source tree and executes its ``__init__.py`` in this module's
namespace, so that plain ``import yaml`` from the workspace (for example
``python3 -c "import yaml"`` or a pytest launched from /workspace without
``PYTHONPATH``) transparently gets the extended
``yaml.safe_dump(..., redact_paths=...)`` /
``yaml.safe_load(..., require_redacted=...)`` implementation.

Scripts and the test suite also insert ``/workspace/lib`` on ``sys.path``
themselves, so this shim is only an additional convenience bootstrap.
"""

import os

_WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LIB_YAML_DIR = os.path.join(_WORKSPACE, "lib", "yaml")
_REAL_INIT = os.path.join(_LIB_YAML_DIR, "__init__.py")

# Redirect all relative/submodule lookups (yaml.error, yaml.redact, ...)
# to the bundled package source.
__path__ = [_LIB_YAML_DIR]
__file__ = _REAL_INIT

with open(_REAL_INIT, "r", encoding="utf-8") as _handle:
    exec(compile(_handle.read(), _REAL_INIT, "exec"), globals())
