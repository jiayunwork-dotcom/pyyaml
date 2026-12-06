#!/usr/bin/env python3
"""验收方入口：检查收到的脱敏配置，并演示“副本改一处默认值，继承它的
配置一起更新”。

步骤：
1. 读取 demo/config.redacted.yaml；
2. 调用 ``yaml.safe_load(stream, require_redacted=PATHS)``：
   所有路径解析到的声明值都必须是字符串 ``[REDACTED]``，否则抛
   ``yaml.YAMLError``；通过后返回普通安全加载的数据（合并已按标准
   SafeLoader 展开，别名/循环语义与普通 safe_load 一致）；
3. 把脱敏副本复制为 demo/config.copy.yaml，只改一处非敏感默认值
   ``defaults.timeout_seconds: 30 -> 60``；由于 staging/production 都通过
   ``<<: *defaults`` 继承 defaults，重新加载后所有环境的超时一起变成 60。

直接运行：  python3 demo/receiver.py
"""

import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.path.dirname(HERE)
sys.path.insert(0, WORKSPACE)
sys.path.insert(0, os.path.join(WORKSPACE, "lib"))

import yaml  # noqa: E402
from redaction_paths import PATHS  # noqa: E402

REDACTED_PATH = os.path.join(HERE, "config.redacted.yaml")
COPY_PATH = os.path.join(HERE, "config.copy.yaml")

OLD_DEFAULT = "timeout_seconds: 30"
NEW_DEFAULT = "timeout_seconds: 60"


def accept_redacted():
    with open(REDACTED_PATH, "r", encoding="utf-8") as handle:
        stream = handle.read()

    # 验收：任一目标不是字符串 [REDACTED] 都会抛 yaml.YAMLError。
    config = yaml.safe_load(stream, require_redacted=PATHS)

    print("[receiver] 验收通过：%d 条路径上的声明值均为字符串 [REDACTED]"
          % len(PATHS))
    print("[receiver] 抽查继承链路中的遮罩值：")
    print("  admin_token                         = %r"
          % config["admin_token"])
    print("  database_defaults.password          = %r"
          % config["database_defaults"]["password"])
    print("  defaults.database.password          = %r"
          % config["defaults"]["database"]["password"])
    print("  staging.database.password           = %r"
          % config["staging"]["database"]["password"])
    print("  production.database.password        = %r"
          % config["production"]["database"]["password"])
    print("  staging.api.token                    = %r"
          % config["staging"]["api"]["token"])
    print("  servers[0].ssh.private_key           = %r"
          % config["servers"][0]["ssh"]["private_key"])
    print("  servers[1].ssh.private_key           = %r"
          % config["servers"][1]["ssh"]["private_key"])
    print("  support_email                        = %r"
          % config["support_email"])
    print("  backup_contact（共用标量别名的其他声明，保持原值）= %r"
          % config["backup_contact"])
    return config


def tweak_copy():
    shutil.copyfile(REDACTED_PATH, COPY_PATH)
    with open(COPY_PATH, "r", encoding="utf-8") as handle:
        text = handle.read()

    occurrences = text.count(OLD_DEFAULT)
    if occurrences != 1:
        raise RuntimeError(
            "expected exactly one %r in the redacted copy, found %d"
            % (OLD_DEFAULT, occurrences)
        )
    text = text.replace(OLD_DEFAULT, NEW_DEFAULT, 1)
    with open(COPY_PATH, "w", encoding="utf-8") as handle:
        handle.write(text)

    with open(COPY_PATH, "r", encoding="utf-8") as handle:
        copied = yaml.safe_load(handle)

    before = yaml.safe_load(
        open(REDACTED_PATH, encoding="utf-8").read(),
        require_redacted=PATHS,
    )
    print("[receiver] 已生成副本 %s" % COPY_PATH)
    print("[receiver] 副本中修改一处默认值：defaults.%s" % NEW_DEFAULT)
    print("  修改前 timeout_seconds -> defaults=%s staging=%s production=%s"
          % (before["defaults"]["timeout_seconds"],
             before["staging"]["timeout_seconds"],
             before["production"]["timeout_seconds"]))
    print("  修改后 timeout_seconds -> defaults=%s staging=%s production=%s"
          % (copied["defaults"]["timeout_seconds"],
             copied["staging"]["timeout_seconds"],
             copied["production"]["timeout_seconds"]))

    assert copied["defaults"]["timeout_seconds"] == 60
    assert copied["staging"]["timeout_seconds"] == 60
    assert copied["production"]["timeout_seconds"] == 60
    # 脱敏值与合并结构在副本中保持不变。
    assert copied["staging"]["database"]["password"] == "[REDACTED]"
    print("[receiver] OK：改一处默认值，所有经 << 继承它的配置一起更新；"
          "脱敏字段不受影响。")


def main():
    if not os.path.exists(REDACTED_PATH):
        raise SystemExit(
            "缺少 %s，请先运行 python3 demo/sender.py" % REDACTED_PATH
        )
    accept_redacted()
    tweak_copy()


if __name__ == "__main__":
    main()
