#!/usr/bin/env python3
"""redact_yaml —— 脱敏配置扩展的引导模块与显式入口。

本工作区没有把 PyYAML 安装到系统 site-packages，完整的纯 Python
PyYAML 6.0.3 源码位于 ``lib/yaml``。导入本模块会：

1. 把 ``<workspace>/lib`` 放到 ``sys.path`` 最前面，使 ``import yaml``
   解析到这份已扩展的 PyYAML；
2. 暴露两个显式入口 :func:`redact_dump` 与
   :func:`verify_redacted_load`（即 ``yaml.safe_dump(...,
   redact_paths=...)`` 与 ``yaml.safe_load(...,
   require_redacted=...)`` 背后的实现）。

发件 / 验收的完整用法见 ``demo/sender.py``、``demo/receiver.py`` 与
``README.md``。
"""

import argparse
import ast
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_LIB = os.path.join(_HERE, "lib")
if os.path.isdir(_LIB) and _LIB not in sys.path:
    sys.path.insert(0, _LIB)

import yaml  # noqa: E402  (must follow the sys.path insertion above)
from yaml.redact import (  # noqa: E402
    REDACTED_VALUE,
    redact_dump,
    validate_paths,
    verify_redacted_load,
)

__all__ = [
    "yaml",
    "REDACTED_VALUE",
    "redact_dump",
    "verify_redacted_load",
    "validate_paths",
]


def _parse_path(text):
    """Parse one CLI ``--path`` value as a path tuple via literal_eval.

    Example: ``--path '("servers", 0, "ssh", "key")'``.
    """
    try:
        value = ast.literal_eval(text)
    except (ValueError, SyntaxError) as exc:
        raise argparse.ArgumentTypeError(
            "path must be a tuple literal like '(\"a\", 0, \"b\")': %s" % exc
        )
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="YAML redaction entry points "
                    "(yaml.safe_dump redact_paths / yaml.safe_load "
                    "require_redacted)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_redact = sub.add_parser(
        "redact", help="redact a YAML string/file at the given paths"
    )
    p_redact.add_argument("input", help="source YAML file (use - for stdin)")
    p_redact.add_argument(
        "--path", dest="paths", action="append", default=[], required=True,
        type=_parse_path,
        help="path tuple literal, e.g. '(\"db\", \"password\')'; repeatable",
    )
    p_redact.add_argument(
        "-o", "--output", default=None,
        help="output file; when omitted the redacted YAML is printed to stdout",
    )

    p_verify = sub.add_parser(
        "verify", help="verify a redacted YAML file against the paths"
    )
    p_verify.add_argument("input", help="redacted YAML file (use - for stdin)")
    p_verify.add_argument(
        "--path", dest="paths", action="append", default=[], required=True,
        type=_parse_path,
        help="path tuple literal; repeatable",
    )

    args = parser.parse_args(argv)
    paths = validate_paths(tuple(args.paths))

    if args.input == "-":
        text = sys.stdin.read()
    else:
        with open(args.input, "r", encoding="utf-8") as handle:
            text = handle.read()

    if args.command == "redact":
        # String form first: all validation/transform/serialization happens
        # before any output file is opened or stream is written.
        result_text = yaml.safe_dump(text, redact_paths=paths)
        if args.output:
            with open(args.output, "w", encoding="utf-8") as out:
                out.write(result_text)
            print("redacted %d path(s) -> %s" % (len(paths), args.output))
        else:
            sys.stdout.write(result_text)
        return 0

    data = yaml.safe_load(text, require_redacted=paths)
    print("OK: all %d path(s) are %r" % (len(paths), REDACTED_VALUE))
    print(yaml.safe_dump(data, sort_keys=False), end="")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, yaml.YAMLError, TypeError) as exc:
        print("redact_yaml: %s: %s" % (type(exc).__name__, exc),
              file=sys.stderr)
        raise SystemExit(1)
