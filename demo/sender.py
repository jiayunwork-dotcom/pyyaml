#!/usr/bin/env python3
"""发件方入口：把 demo/config.yaml 按 redaction_paths.PATHS 脱敏并寄出。

演示扩展后的两个调用约定（见任务要求）：

1. ``yaml.safe_dump(source, redact_paths=paths)``
   ``source`` 是 YAML 字符串，返回脱敏后的 YAML 字符串；
2. ``yaml.safe_dump(source, stream=out, redact_paths=paths)``
   传入文本流时把结果写入该流，成功返回 ``None``；
   文档或路径校验失败时不会向 ``out`` 写入任何内容。

本脚本两种形式都会用到：先用返回字符串的形式拿到结果做自检，再用
``stream`` 形式正式写出 ``demo/config.redacted.yaml``（位置第二参数即
标准 ``safe_dump`` 的 ``stream``，等价于 ``stream=`` 关键字）。

直接运行：  python3 demo/sender.py
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.path.dirname(HERE)
# 无论从哪个目录启动，都确保导入工作区自带的、已扩展的 PyYAML。
sys.path.insert(0, WORKSPACE)
sys.path.insert(0, os.path.join(WORKSPACE, "lib"))

import yaml  # noqa: E402
from redaction_paths import PATHS  # noqa: E402

SOURCE_PATH = os.path.join(HERE, "config.yaml")
REDACTED_PATH = os.path.join(HERE, "config.redacted.yaml")


def main():
    with open(SOURCE_PATH, "r", encoding="utf-8") as handle:
        source = handle.read()

    # 形式 1：返回脱敏 YAML 字符串（收件人验收用的就是这份文本）。
    redacted_text = yaml.safe_dump(source, redact_paths=PATHS)
    if not isinstance(redacted_text, str):
        raise RuntimeError("redact mode should return a YAML string")

    # 自检：用同一组路径立刻验收字符串结果。
    checked = yaml.safe_load(redacted_text, require_redacted=PATHS)
    assert checked["admin_token"] == "[REDACTED]"

    # 形式 2：写入文本流，成功返回 None；失败时 out 不会被写入。
    with open(REDACTED_PATH, "w", encoding="utf-8") as out:
        result = yaml.safe_dump(source, out, redact_paths=PATHS)
    if result is not None:
        raise RuntimeError("stream mode must return None on success")

    # 两种形式产物一致。
    with open(REDACTED_PATH, "r", encoding="utf-8") as handle:
        on_disk = handle.read()
    assert on_disk == redacted_text

    print("[sender] 原始配置 : %s" % SOURCE_PATH)
    print("[sender] 脱敏配置 : %s" % REDACTED_PATH)
    print("[sender] 路径条数 : %d（指向同一声明的多条路径只替换一次）" % len(PATHS))
    print("[sender] 已用 require_redacted 自检通过；以下为寄出的脱敏配置：")
    print("-" * 72)
    print(redacted_text, end="")
    print("-" * 72)


if __name__ == "__main__":
    main()
