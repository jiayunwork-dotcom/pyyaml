# YAML 脱敏配置扩展 —— 交付与使用说明

本交付在任务自带的 PyYAML 6.0.3 源码（`lib/yaml/`，系统未安装 PyYAML）上
扩展了两个安全入口：

- `yaml.safe_dump(source, redact_paths=paths)`：把 **YAML 字符串**
  `source` 按路径脱敏，返回脱敏后的 YAML 字符串；传 `stream=out`（或第二
  位置参数）时写入文本流并返回 `None`。
- `yaml.safe_load(stream, require_redacted=paths)`：收件人验收入口。
  只有每条路径解析到的声明值都恰好是字符串 `[REDACTED]` 时，才返回普通
  `SafeLoader` 加载的数据；否则抛 `yaml.YAMLError`。

省略新参数或传 `None` 时，两个函数与原生 PyYAML 行为完全一致。

## 1. 文件清单

| 路径 | 作用 |
| --- | --- |
| `lib/yaml/redact.py` | 核心实现：路径校验、单文档组合、文档约束校验、合并感知的声明解析、声明槽位替换、节点图序列化、验收检查 |
| `lib/yaml/budget.py` | 展开节点预算核心：参数校验（`validate_budget`）与共享计数（`check_expanded_budget` / `count_expanded_nodes`），读写两侧同一套规则 |
| `lib/yaml/__init__.py` | 在 `safe_dump` / `safe_load` / `safe_load_all` 上接线 `redact_paths` / `require_redacted` / `max_expanded_nodes`（无新参数时走原逻辑） |
| `redact_yaml.py` | 顶层引导模块与命令行：自动把 `lib/` 加入 `sys.path`，导出 `redact_dump`、`verify_redacted_load`、`validate_paths`、`REDACTED_VALUE`；`python3 redact_yaml.py redact/verify ...` 可直接处理任意文件 |
| `yaml/__init__.py` | 工作区 `import yaml` 的透明引导（把包搜索路径重定向到 `lib/yaml`），保证任意启动方式都用到扩展版 |
| `conftest.py` / `sitecustomize.py` | pytest / 解释器启动时的 `lib/` 路径兜底 |
| `test_redact.py` | 50 个标准库 `unittest` 用例，覆盖全部规格条款（`python3 test_redact.py`） |
| `test_budget.py` | 56 个展开节点预算回归用例：计数规则、合并夹具、读写共用预算用法（`python3 test_budget.py`） |
| `demo/config.yaml` | 发件方原始配置（敏感声明、`<<` 合并链、列表下标、容器/标量别名） |
| `demo/redaction_paths.py` | 发件方与验收方共享的 `PATHS` |
| `demo/sender.py` | **发件入口用法**：生成 `demo/config.redacted.yaml` 并自检 |
| `demo/receiver.py` | **验收入口用法**：`require_redacted` 验收 + 副本改一处默认值演示继承联动 |
| `demo/config.redacted.yaml` | 已生成的脱敏配置（可直接发给收件人） |
| `demo/config.copy.yaml` | 验收方修改默认值后的副本（演示产物） |

## 2. 运行环境与命令

本机只有 `/usr/bin/python3`（3.11），PyYAML 以源码形式位于 `lib/`，
无需 pip、无需编译 C 扩展（自动使用纯 Python 实现）。

```bash
# 发件：生成 demo/config.redacted.yaml
python3 demo/sender.py

# 验收：检查脱敏文件，并生成副本演示“改一处默认值，继承一起更新”
python3 demo/receiver.py

# 完整测试（49 个用例，不依赖 pytest）
python3 test_redact.py

# 展开节点预算回归测试（56 个用例，不依赖 pytest）
python3 test_budget.py
```

脚本与测试都会自行把 `lib/` 加入 `sys.path`，在任意当前目录下运行均可；
也可以显式指定：

```bash
PYTHONPATH=/workspace/lib python3 demo/sender.py
PYTHONPATH=/workspace/lib python3 -m unittest -v test_redact
```

不写 Python 代码也能用顶层 CLI（路径用元组字面量，可重复 `--path`）：

```bash
python3 redact_yaml.py redact demo/config.yaml \
  --path '("admin_token",)' \
  --path '("database_defaults", "password")' \
  -o /tmp/config.redacted.yaml
python3 redact_yaml.py verify /tmp/config.redacted.yaml \
  --path '("admin_token",)' \
  --path '("database_defaults", "password")'
```

## 3. 发件方用法

```python
import yaml

PATHS = (
    ("database_defaults", "password"),   # 字符串 = 映射键，按 << 优先级找到实际声明
    ("defaults", "database", "password"),# 经合并链指向同一声明
    ("servers", 0, "ssh", "private_key"),# 非负整数 = 列表下标；路径必须以映射键结尾
    ("support_email",),
)

source = open("config.yaml", encoding="utf-8").read()

# 形式一：返回脱敏 YAML 字符串
redacted_text = yaml.safe_dump(source, redact_paths=PATHS)

# 形式二：写入文本流，成功返回 None；失败时 out 不会被写入
with open("config.redacted.yaml", "w", encoding="utf-8") as out:
    result = yaml.safe_dump(source, out, redact_paths=PATHS)  # 第二参即 stream
assert result is None
```

脱敏是**声明级替换**：每条路径按输入文档解析，找到真正声明该键的那个
映射条目（`owner` + 存储的 pair），把该条目的**值槽位**换成全新的字符串
标量 `[REDACTED]`（输出中写作带引号的 `'[REDACTED]'`，避免被解析成流序列）。
因此：

- 多条路径指向同一声明只替换一次（演示中 11 条路径归并为 7 个声明，
  成品里 `[REDACTED]` 恰好出现 7 次）；
- 经 `<<` 继承该声明的位置、经容器别名访问该映射的位置，都看到遮罩值；
- 其他声明保持原值——即使两个条目共用同一个标量锚点
  （`a: &s secret` / `b: *s` 且只脱敏 `a` 时，`b` 仍是 `secret`）；
- 输出保留每个 `<<` 的接收者、来源与顺序（包括被显式键盖过的来源），
  保留容器别名共享与成环关系，锚点可改名（本实现统一重命名为 `id001`…）；
- 对成品用同一组路径再脱敏一次，文本字节级不变（幂等）。

## 4. 收件方验收与“副本改默认值”

```python
import yaml

with open("config.redacted.yaml", encoding="utf-8") as stream:
    config = yaml.safe_load(stream, require_redacted=PATHS)
# 所有路径的声明值均为字符串 "[REDACTED]" -> 返回普通安全加载的数据；
# 任一不符 -> 抛 yaml.YAMLError。
```

验收通过后，收件人把脱敏配置复制一份，只改一处非敏感默认值
（`defaults.timeout_seconds: 30 -> 60`）：

```bash
cp demo/config.redacted.yaml demo/config.copy.yaml
# 编辑 demo/config.copy.yaml 中 defaults 下的 timeout_seconds
```

由于 `staging`、`production` 都以 `<<: *defaults` 继承 `defaults`，重新
加载副本后三处超时同时变为 60（`demo/receiver.py` 已自动演示并断言）：

```
修改前 timeout_seconds -> defaults=30 staging=30 production=30
修改后 timeout_seconds -> defaults=60 staging=60 production=60
```

脱敏字段与合并/共享结构在副本中保持不变。

## 5. 路径与异常契约

- `paths` 必须是**非空元组**，其中每条路径也必须是**非空元组**；
- 路径元素：`str` 选映射键；`int`（且非负）选列表元素；`bool` 无效
  （`True/False` 虽是 `int` 子类，会被显式拒绝）；浮点、`None` 等其他类型
  无效；
- 路径必须以字符串映射键结束，且最终选中一个已有标量
  （str/int/float/bool/null 标签）；
- 路径参数本身或路径在文档中无法解析（缺键、下标越界、类型不符、
  末元素是下标或选中容器等）→ `ValueError`；
- 文档问题 → `yaml.YAMLError`，包括：
  - 不是恰好一份 YAML 文档（0 份或多份）；
  - 解析/扫描错误；
  - 出现允许类型之外的标签（如 `!!timestamp`、`!!binary`、`!custom`、
    `!!python/...`）；
  - 映射键不是字符串；普通键重复；一个映射出现多个 `<<`；
  - `<<` 的来源不是映射或“映射组成的列表”；
  - 合并关系成环；
- 验收时路径可解析但声明值不是精确的字符串 `[REDACTED]`
  （仍是密钥、被改成别的值、未加引号写成序列 `[REDACTED]` 等）→
  `yaml.YAMLError`；
- 文档或路径校验失败时，`stream` 不会收到任何写入（先序列化到
  `StringIO`，全部成功后才 `stream.write`）。

## 6. 语义优先级（与规格一致）

解析某映射中的键时依次：

1. 接收映射自身的显式普通键（无论它在文本中位于 `<<` 之前还是之后）；
2. 唯一 `<<` 的来源：来源是映射则单源，是序列则按列表顺序；
3. 每个来源内部同样“自身显式键优先、其合并来源次之”，递归处理；
4. 合并列表中靠前的来源优先。

容器可经别名共享或成环（普通值的别名环允许，例如
`a: &x {b: *x}`）；仅 `<<` 合并边不允许成环。

## 7. 测试覆盖

`test_redact.py` 共 50 个用例，分为：向后兼容（省略/`None`）、路径参数
`ValueError` 矩阵、文档约束 `YAMLError` 矩阵、路径解析 `ValueError`
矩阵、脱敏语义（合并声明、多路径去重、显式覆盖与来源保留、合并列表顺序、
来源继承、容器别名共享、容器环、标量别名独立性双向、字节级幂等、标量类型
保持、列表嵌套下标、bytes 输入）、验收负例（篡改/未加引号标记）、
发件/验收脚本与顶层 CLI 的子进程端到端，以及引导模块一致性。另对
400 组随机嵌套文档做过模糊验证（脱敏→验收→幂等→无值漂移，0 失败）。

## 8. 展开节点预算：读写共用 `max_expanded_nodes`

接收方会沿引用逐处检查配置：读、写 YAML 共用同一份展开节点预算。四个
纯 Python 入口都接受 `max_expanded_nodes=N`：

```python
import yaml

# 读：单文档 / 多文档流 / 直接使用 SafeLoader
data = yaml.safe_load(stream, max_expanded_nodes=N)
docs = list(yaml.safe_load_all(stream, max_expanded_nodes=N))   # 每份文档单独计数
loader = yaml.SafeLoader(stream, max_expanded_nodes=N)          # get_single_data()/get_data() 都检查

# 写：按实际要输出的 YAML 计数（保留已有别名关系）
yaml.safe_dump(data, stream=out, max_expanded_nodes=N)
```

**参数契约**：省略或传 `None` 时行为与原生完全一致；其余值必须是正整数
（`True`/`False` 虽是 `int` 子类也不接受），否则抛 `ValueError`。

**计数规则**（对每份文档的组合节点图单独计数）：

- 标量、序列、映射各算一个节点，根节点也算；映射的键和值都算；
- 别名按所指子树在该处展开计数（同一节点被引用几次就展开几次）；
- 合并键 `<<` 让接收映射计入各来源**递归合并后**的所有键和值，
  被覆盖的也算；合并键自身、合并序列、来源映射的外层在合并位置不计，
  来源映射在文档其他位置照常计数；
- 普通字符串键 `"<<"`（带引号、`str` 标签）照普通键算；
- 恰好 `N` 个节点可以通过，超过才拒绝。

**失败语义**：遇到超额或展开循环（别名环/合并环）抛 `yaml.YAMLError`。
被拒绝的文档在加载时不会调用任何已注册的 YAML 构造器，也不返回数据；
`safe_dump` 一侧则保证 `out.write` 一次都不会被调用（先表示成节点图、
计数通过后才序列化）。通过预算的加载保留别名身份与合并优先级；
`safe_load_all` 支持只能向前读的流，按需交付文档，后续文档失败不影响
已经返回的文档。

**读写一致性**：`safe_dump` 按它实际要输出的 YAML 计数，因此输出用同一
`N` 读回必然通过预算：

```python
text = yaml.safe_dump(config, max_expanded_nodes=N)   # 写侧通过
data = yaml.safe_load(text, max_expanded_nodes=N)     # 同一 N 读回必然通过
```

**与脱敏搭配**：`yaml.safe_dump(source, redact_paths=paths,
max_expanded_nodes=N)` 核对的是**脱敏后**的 YAML；
`yaml.safe_load(stream, require_redacted=paths, max_expanded_nodes=N)`
则脱敏验收与预算**两项都通过**才返回数据（任一失败都是
`yaml.YAMLError`）。

需要直接清点某份文档的展开节点数时，可用
`yaml.count_expanded_nodes(yaml.compose(text, Loader=yaml.SafeLoader))`；
`test_budget.py` 的 `TestReadWriteBudgetUsage` 给出了完整的收发双方
共用预算示例（含 `demo/config.redacted.yaml` 端到端：该交付物展开后
恰好 121 个节点）。

