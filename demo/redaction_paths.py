"""发件方与验收方约定好的脱敏路径清单。

``PATHS`` 是一个非空元组，每条路径也是非空元组：

* 字符串元素 = 映射键（按 ``<<`` 合并优先级解析到“实际声明该键”的条目）；
* 非负整数元素 = 列表下标；
* 布尔值无效；每条路径必须以映射键结束并选中已有标量。

注意前四条路径里有三条最终指向同一个声明
``database_defaults.password``，脱敏时只替换一次。
"""

PATHS = (
    ("admin_token",),                                   # 顶层敏感标量
    ("database_defaults", "password"),                  # 数据库密码的声明处
    ("defaults", "database", "password"),               # 经 defaults.database 的合并
    ("staging", "database", "password"),                # 经 staging -> defaults -> database 两层合并
    ("api_defaults", "key"),                            # API key 声明处
    ("api_defaults", "token"),                          # API token 声明处
    ("defaults", "api", "key"),                         # 经 defaults.api 合并
    ("staging", "api", "token"),                        # 经 staging -> defaults -> api 两层合并
    ("servers", 0, "ssh", "private_key"),               # 列表下标 + 嵌套映射
    ("servers", 1, "ssh", "private_key"),
    ("support_email",),                                 # 与 backup_contact 共用标量别名
)
