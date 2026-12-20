# 受守护程序名单集中成一处（并加入 agy）

> 2026-12-20 注记：方案阶段，代码待落地。基线 `public-main` `f7bc3c9`（0.2.1）。
> 2026-12-20 用户回来后改定（第 4 轮起）：名单以用户文件为准、代码里不写程序名，文件丢了用安装时留下的默认名单兜底；评审与测试通过后发版（0.3.0）并换装本机。

## 1. 背景

看门狗守护哪些程序，现在写死在多处，加一个程序要同时改：

| 位置 | 写死的内容 |
| ---- | ---- |
| `src/agent_net_guard/guard.py:141-143` | `PROGS`、`PROG`、`RESUME_CMDS`（各程序“接着上次对话”的命令，用于提示文字 `{resume}`） |
| `src/agent_net_guard/guard.py:1202` | `--prog` 的 `choices=PROGS` |
| `src/agent_net_guard/setup_cmd.py:34` | `PROGRAMS`（install-shim 装哪些包装、`--programs` 默认值与校验） |
| `src/agent_net_guard/setup_cmd.py:67` | `bad_programs` 文案写死 “claude and codex” |
| `src/agent_net_guard/data/agent-shim:32-41` | `case "$prog" in claude\|codex)`：只许以这两个名字运行 |
| `src/agent_net_guard/data/agent-shim:66-70` | 嵌套判定按 `"$self_dir"/claude`、`"$self_dir"/codex` 匹配祖先命令行 |

另有许多文字里列着这两个名字（文件头、帮助、README、手册、pyproject 描述等，只改文字、不影响行为）。这些不逐行列举，改用 §8 末尾的“文字完整性验收”命令逐条判定改或保留。`scripts/make-assets.py`（演示图）本期不重新生成，见 §2 非目标。

用户要求：把这些抽成一处配置；这次顺带加入 Google Antigravity 命令行 `agy`（1.6.1，`~/.local/bin/agy`）。

agy 已核事实（2026-12-20 本机）：

- 单个 Go 程序，交互运行时（PID 57790）没有子进程，对外连接都在它自己身上、都经 Clash TUN（本地 198.18.0.1）。
- “接着上次对话”：`agy -c`（`agy --help`：`-c  Short alias for --continue`，`--continue  Continue the most recent conversation`）。
- 共享后台服务：`agy server start` 会在后台起一个共享服务，之后的 agy 连到它上面干活（`agy server --help`）；当前 `agy server status` 为 `inactive`，即默认不起。

## 2. 目标 / 非目标

目标：

1. 受守护程序（名字 + 续接命令）以用户文件 `~/.config/agent-net-guard/programs` 为准；`guard.py`、`setup_cmd.py`、`agent-shim` 都不写程序名。
2. 包里带一份默认名单 `data/programs.default`（claude、codex、agy）：install-shim 在用户文件不存在时用它生成用户文件，并把它复制进 DIR；用户文件读不了或没有一条有效项时，看门狗退回这份默认名单，照常能启动并提示。
3. 默认名单加入 `agy`（续接 `agy -c`）。

非目标：

- 不改 Codex HUD 的专门处理（`guard.py:740-826`，只认 codex-hud 自己的特征，与名单无关）。
- 不覆盖 agy 的共享后台服务（见 §7 已知限制）；不给各程序注入额外参数。
- 不改 root 程序 `killswitch-root`（`:131`、`:157` 帮助里的 “claude / codex” 只是文字；改它要用户 sudo 重装）。
- 不重新生成 README 演示动画（`scripts/make-assets.py`）：动画里只演示 claude、codex，加 agy 不影响其正确性。
- 用户文件里删掉某个程序后，该程序被拒绝启动（以文件为准，用户 12-20 选定），不做“内置不可删”。

## 3. 假设与约束

- `guard.py` 被复制到 DIR 后由 `/usr/bin/python3`（3.9）独立运行，不能 import 包内模块（项目 CLAUDE.md）；反方向 `setup_cmd.py` 可以 `from . import guard`（guard 模块级只有常量与 `resolve_lang()`，无副作用，见 `guard.py:38-310` 模块级语句）。
- 用户文件与语言文件同目录（`guard.py:46` `LANG_FILE`），按 `os.path.expanduser` 取当前用户 HOME；环境变量 `AGENT_NET_GUARD_PROGRAMS` 非空时改用它指定的路径（与 `AGENT_NET_GUARD_SOCK`、`AGENT_NET_GUARD_LANG` 同一做法，供测试与排查）。
- 用户文件由普通用户可写（被守护的 AI 也能写）。设计须保证：改这个文件不能让任何已装包装的程序**脱离守护**（最多让它起不来），也不能借安装覆盖看门狗脚本或默认名单。
- 已装包装的程序每次启动都先过 `check`（`agent-shim:124`），`check` 按名单拒绝不在名单里的名字 → 从文件删掉 claude 的结果是 claude 起不来（退出 75），不是不受守护。
- DIR 里的文件可能是手工拷贝而不是 install-shim 装的：看门狗找默认名单只看自己所在目录（其次包内 data/），所以 README 要求升级用 install-shim，手工拷贝时 `programs.default` 要一起拷。

## 4. 涉及模块

| 区域 | 行号锚点（public-main f7bc3c9） | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| guard.py 常量 | `:140-143` | 修改 | `PROGS`/`RESUME_CMDS` 删除，换成 `PROGRAMS_FILE`、`programs_file()`、`DEFAULT_PROGRAMS_NAME`、`RESERVED_NAMES`、`SYSTEM_BIN_DIRS`、`PROGRAM_NAME_RE`、`RESUME_MAX_LEN`、`PROGRAMS_MAX_BYTES`、`parse_programs()`、`default_programs_paths()`、`load_programs()`、`get_programs()`（首次用到才读，结果缓存在 `_programs_cache`）；模块级不读名单 |
| data/programs.default | 新文件 | 新增 | 默认名单：claude、codex、agy |
| guard.py msg | `:153` | 修改 | `RESUME_CMDS.get` → 按需 `get_programs()` 取续接命令 |
| guard.py MSGS / msg | `:106-123`、`:152` | 修改 | `help_desc`、`help_prog` 文案不再写死两个名字；`help_epilog` 补一句 `AGENT_NET_GUARD_PROGRAMS`；新增 `unknown_prog`、`programs_fallback`、`prog_generic`；`:152` 空 `PROG` 时填 `prog_generic` |
| guard.py main / cmd_check | `:1202-1209`、`:962-968` | 修改 | 去掉 `choices`，`--prog` 默认 `None`（不给时只做网络检查、不核名单）；`check` 给了 `--prog` 时校验名单、退回默认名单时提示，拒绝时记 `refuse` 日志 |
| setup_cmd.py | `:34-38`、`:44-79`、`:128`、`:216-260`（含 `:230` 文件清单顺序、`:233` `--check` 循环解包、`:258-260` 安装循环与权限）、`:312` | 修改 | 名单取自 `guard.load_programs()`；`SHIM_FILES` 改三元组带权限、`programs.default` 排第一、包装脚本排在 `SHIM_FILES` 之后（现 `:230` 是包装在前）；`:233`、`:258` 按三元组解包；`:260` 的 `_install_file(..., 0o755)` 改按文件取权限；用户文件不存在时生成；文案改动态名单；跳过行提示 |
| pyproject.toml 包数据 | `[tool.setuptools.package-data]` 一节 | 修改 | 确认 `data/programs.default` 进 wheel（编码时核现有写法） |
| agent-shim | `:1-15`、`:31-41`、`:66-70` | 修改 / 删除 | 删名字白名单（交给看门狗 `check` 校验）；嵌套判定改通用 |
| tests/test_public.py | 文件头（`:36` 固定语言处）、R3（`:794-`）、SetupTests（`:314-317` 逐文件断言 0o755）、P6b（`:375-382`） | 修改 / 新增 | 文件头设 `AGENT_NET_GUARD_PROGRAMS`；其余见 §8 |
| README.md / README.zh-CN.md、docs/manual/killswitch-operations.md | 按 §8 文字完整性验收命令 | 修改 | 名单文件位置与格式、默认三个、升级后重跑 install-shim、装 agy 后核 `install-shim --check`（agy 安装程序会改 shell 配置把真程序排到包装前）、agy 共享服务限制、`AGENT_NET_GUARD_PROGRAMS`；其余“claude、codex”文字改“受守护的程序” |
| .github/workflows/ci.yml | `:58-59` | 修改 | 冒烟补核 `programs.default` 与 `agy` 包装 |
| tests/run.py | `:94` 子进程环境、`:812-819` install_shim | 修改 | 进程开头设 `os.environ["AGENT_NET_GUARD_PROGRAMS"]` 指向临时目录里的名单（install_shim 在进程内、看门狗子进程经 `:94` 继承，一次覆盖）；install_shim 显式传 `--programs claude,codex,agy` |
| CHANGELOG.md | `:7` `## [Unreleased]` 之下 | 新增 | 新增 `## [0.3.0] - <发版日>` 一节（Unreleased 现为空，保留空标题） |
| 版本号三处 | `__init__.py:7`、`guard.py:38`、`killswitch_status.py:18` | 修改 | 0.3.0 |
| CLAUDE.md、pyproject.toml | `CLAUDE.md:3-5`、`pyproject.toml:8,12` | 修改 | 描述里的程序名 |

## 5. 方案

### 5.1 实现要点

**A. 名单文件与 guard.py 读取**（替换 `guard.py:140-143`）

默认名单 `src/agent_net_guard/data/programs.default`：

```text
# agent-net-guard: programs to guard, one per line: <name> [command to resume the last conversation]
# agent-net-guard 受守护的程序，每行一个：<名字> [接着上次对话的命令]
claude claude --resume
codex codex resume --last
agy agy -c
```

```python
PROGRAMS_FILE = os.path.expanduser("~/.config/agent-net-guard/programs")

def programs_file():
    """用户名单路径：环境变量 AGENT_NET_GUARD_PROGRAMS 非空时用它，否则 PROGRAMS_FILE。调用时读，不在导入时取值。"""
DEFAULT_PROGRAMS_NAME = "programs.default"
# DIR 里看门狗自己的文件名：用户文件若写了它们，install-shim 会拿包装脚本覆盖它们，必须拒绝
RESERVED_NAMES = ("agent-net-guard", "clash-killswitch", DEFAULT_PROGRAMS_NAME)
# 系统命令目录：看门狗自己经 PATH 调 route、ifconfig、ps、lsof、pgrep、osascript（guard.py:365,380,397,778,862,944），
# 这些名字若被包装，check 时会“看门狗 → 包装 → check → 看门狗 …”递归到层数上限，之后所有会话都起不来
SYSTEM_BIN_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
RESUME_MAX_LEN = 80
PROGRAM_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")  # 只收小写：包装脚本按调用时敲的名字取 prog

def parse_programs(path):
    """读一个名单文件，返回 (programs, skipped)；programs 为有序 dict 名字→续接命令，skipped 为 [(行号, 原因代码)]。
    读不了（不存在、不是普通文件、不是 UTF-8、任何异常）返回 (None, [])，绝不抛出。"""

def default_programs_paths():
    """默认名单候选：本文件所在目录的 programs.default（DIR 里的副本），其次 data/programs.default（包内运行）。"""

def load_programs(path=None):
    """返回 (programs, skipped, source, used)。path 为 None 时取 programs_file()。used 为实际用上的文件路径（"none" 时为 None）。
    用户文件读得了且至少一条有效 → source="user"；否则依次试默认名单候选，读到至少一条有效 → source="default"
    （skipped 仍报用户文件的跳过行）；都不行 → ({}, skipped, "none", None)。绝不抛出：模块级抛异常会让 watch 起不来，
    而包装脚本不核 watch 结果就前台运行真程序。"""

def get_programs():
    """首次调用时 load_programs() 并缓存到 _programs_cache，之后直接返回缓存。"""
```

逐行规则（两种文件同一套）：`#` 开头与空行忽略；每行 `名字 [续接命令…]`，续接命令省略时取名字本身。

- 名字不合 `PROGRAM_NAME_RE` → 跳过，原因 `bad_name`（含大写的一律在这里挡掉，后面不必再考虑大小写；macOS 缺省文件系统不分大小写，`Agent-Net-Guard` 与 `agent-net-guard` 是同一个文件）；
- 名字在 `RESERVED_NAMES`，或 `SYSTEM_BIN_DIRS` 任一目录下存在同名文件（`os.path.lexists`）→ 跳过，`reserved`；
- 续接命令含不可打印字符（`str.isprintable()` 为假，含终端转义的 ESC）或长于 `RESUME_MAX_LEN` → 跳过，`bad_resume`（续接命令会原样写进终端提示与系统通知，`guard.py:936`）；
- 同名重复 → 只取第一次，后面的 `duplicate`。
- 文件超过 64 KB 只读前 64 KB，用独立常量 `PROGRAMS_MAX_BYTES = 64 * 1024`，不复用定义在 `guard.py:249` 的 `CONFIG_MAX_BYTES`。
- 打开方式：`os.open(path, O_RDONLY | O_NONBLOCK)` 后 `os.fstat` 确认是普通文件再读（不是就关掉句柄、按读失败处理），命名管道不会卡住启动。
- `default_programs_paths()` 用 `os.path.dirname(os.path.abspath(__file__))` 取本文件目录（不用 realpath：DIR 里的副本要先找同目录的 `programs.default`；DIR 里放的若是指向包的链接，第二个候选 data/ 兜住）。

模块级不读名单（D17：避免导入期依赖后面才定义的名字、异常被吞成空名单；也让 `watch` 启动时不读文件，D20），只定义 `_programs_cache = None`；`PROG = ""`（由 `main()` 按 `--prog` 设置；已核模块级与 `main()` 设置 PROG 之前的 `msg()` 调用都不含 `{prog}`、`{resume}`）。`msg()` 只在 `kw` 里没有 `resume` 且模板含 `{resume}` 时才 `get_programs()[0].get(PROG, PROG)`。`watch` 用到 `{resume}` 的只有结束会话的提示 `killed_session`，它在结束进程之后才发（`guard.py:1118-1123`），读名单卡住也不推迟结束会话。

**B. guard.py：命令行校验**（`:1202-1209`）

`--prog` 去掉 `choices`，默认 `None`（代码里不再出现程序名）。包装脚本总会传（`agent-shim:124,134`），所以不给 `--prog` 只出现在人手工诊断时：`check` 不核名单、只做网络检查，`watch` 的提示里 `{prog}` 为空串——帮助示例与 README 里不带 `--prog` 的诊断用法保持可用，不必改。`PROG = args.prog or ""`；`msg()`（`guard.py:152`）改为 `kw.setdefault("prog", PROG or <MSGS["prog_generic"] 当前语言>)`，新增 `prog_generic`（“the program” / “程序”），手工诊断时 `refuse_head`（`guard.py:70`）读作“已拒绝启动程序”而不是空着（D36）。给了 `--prog` 时（校验块插在 `guard.py:1209` 设置 `PROG` 之后，`refuse` 日志的 `prog=` 字段才有值，D37）：`check` 在名单来源为 "default" 先向 stderr 打印 `programs_fallback`（“{path} is missing or has no valid entry; using the default list {default}”，`default` 取 `load_programs` 返回的 used），照常往下检查。只有 `check` 拒绝未知名字（含名单为空的 "none"）；`watch` 对任何 `--prog` 照常看守（未知名字只影响提示里的 `{prog}`、`{resume}`，`resume` 退回名字本身）。理由：包装脚本 `watch &` 后不核结果就前台运行真程序（`agent-shim:134-139`），`watch` 若拒绝，check 通过之后用户文件被改（AI 可写），程序就无人看守。`parse_args` 之后：

```python
if args.command == "check" and args.prog is not None:
    programs, _skipped, source, used = get_programs()
    if source == "default":
        print(msg("programs_fallback", path=programs_file(), default=used), file=sys.stderr)
    if args.prog not in programs:
        log_event(os.getppid(), "refuse", reasons=["unknown_prog"], programs_file=programs_file(), source=source)   # 名单导致的拒绝事后可查
        print(msg("unknown_prog", prog=args.prog, known=", ".join(programs), path=programs_file()), file=sys.stderr)
        return 2
```

提示文字的归属：`unknown_prog`、`programs_fallback` 进 guard.py 的 MSGS；`programs_created`、`programs_skipped`、`programs_missing`、`reason.bad_name`、`reason.reserved`、`reason.duplicate`、`reason.bad_resume` 进 setup_cmd.py 的 MSGS，setup_cmd 需要 fallback 提示时直接用 `guard.msg("programs_fallback", …)`，不另定义一份。P10（`tests/test_public.py:414-420`）遍历 `MODULES` 里两个模块的表，自动覆盖。

`unknown_prog` 文案：英文 “{prog} is not a guarded program (guarded: {known}; add more in {path}); not started”，中文对应。包装脚本 `check ... || exit 75`（`agent-shim:124`），所以 PATH 里有同名真程序时，未知名字最终退出码 75、真程序不启动；PATH 里没有同名真程序时，包装脚本在找真程序那步就退出 127（`agent-shim:101-108`，在 `check` 之前）。原来两种情况都是包装脚本自己退出 2。

**C. setup_cmd.py**

- `from . import guard`，一律在调用时用 `guard.programs_file()`、`guard.load_programs()`（不在 import 时取值）；删 `PROGRAMS` 常量。
- `SHIM_FILES` 改为 `(名字, 包内相对路径, 权限)` 三元组，顺序 `("programs.default", "data/programs.default", 0o644)`、`("agent-net-guard", "guard.py", 0o755)`、`("clash-killswitch", "killswitch_status.py", 0o755)`；`:260` 按三元组的权限安装，各包装脚本仍 0o755、排在这三项之后。顺序的理由见 §7“升级替换”。
- `install-shim`（非 `--check`）开头：`programs_file()` 不存在（`os.path.lexists` 为假）时，`os.makedirs` 其目录后把包内默认名单复制过去（0644），打印 `programs_created`；已存在一律不动（不覆盖用户改过的）。之后再 `load_programs()` 取名单。
- `--programs` 默认值 `None`，表示“名单全部”（不能在 `add_argument` 时算死）；`_parse_programs(value, known)` 按名单校验；`bad_programs` 文案改 “--programs only accepts: {known}: {v}”。
- 对 `skipped` 每项打印 `programs_skipped`（“{path} line {n} ignored: {reason}”，reason 取 `reason.bad_name`、`reason.reserved`、`reason.duplicate`、`reason.bad_resume`），不影响退出码；source 为 "default" 时打印 `guard.msg("programs_fallback", …)`。
- `--check`：多核 DIR 里的 `programs.default` 与包内一致（随 `SHIM_FILES` 自然覆盖）；用户文件不存在时打印 `programs_missing`（“run install-shim to create it”）并判不合格。
- 帮助与 `path_hint`、`lang_set` 文案里的 “claude / codex” 改成 “the guarded programs” / “受守护的程序”，`help_programs` 写明名单来自 `~/.config/agent-net-guard/programs`（可用 `AGENT_NET_GUARD_PROGRAMS` 改）。

**D. agent-shim**

- 删 `:31-41` 名字白名单。理由：非嵌套路径下一步就是 `check --prog "$prog"`，看门狗按名单拒绝未知名字（B）；嵌套路径（外层看门狗已覆盖本进程）和 `AGENT_NET_GUARD=off` 应急路径原本就不检查，放行同名真程序不扩大风险——前者仍在外层看门狗之下，后者本就是用户显式关掉。
- 嵌套判定 `:66-70` 改为通用：从祖先命令行里取 `"$self_dir"/` 之后到下一个空格的名字 `n`，`n` 不为空、不含 `/`、不是 `agent-net-guard`/`clash-killswitch`，且 `"$self_dir/$n"` 与本脚本 `"$self_dir/$prog"` 内容相同（`/usr/bin/cmp -s`）才算嵌套（`programs.default` 内容不同，天然不会被误认）。这样任何名字的包装都认，又保留“防 PID 复用：祖先确实是本目录的包装脚本”的原意。
- 头注释 `:1-15` 改为“同一份脚本按名单装成多个名字”。

### 5.2 接口变更

- 新增用户文件 `~/.config/agent-net-guard/programs`（install-shim 不存在时生成，格式见 A），名单以它为准。
- 新增包数据 `data/programs.default`，install-shim 复制进 DIR。
- `agent-net-guard check|watch --prog`：由“可选、默认 claude、只收两项”改为“可选、无默认、任意名字”；`check` 给了 `--prog` 且不在名单时退出 2（文案 `unknown_prog`，记 `refuse` 日志），不给时不核名单；`watch` 不校验。
- 新增环境变量 `AGENT_NET_GUARD_PROGRAMS`：指定用户名单路径（测试、排查用）。
- `agent-net-guard-setup install-shim --programs`：默认由 `claude,codex` 改为名单全部（缺省多装 `agy`）。
- 包装脚本以不在名单的名字运行：原退出 2、提示“只能以 claude 或 codex 运行”；现在 PATH 里有同名真程序时退出 75、提示 `unknown_prog`，没有时退出 127、提示“找不到真正的 <名字>”。
- `setup_cmd.PROGRAMS` 常量删除（只有测试引用，`tests/test_public.py:314`）。
- 版本 0.3.0。

无 `docs/reference/*` 改动，sibling 回补检查 N/A。

## 6. 备选方案与决策

- **包装脚本自己读名单**：sh 里再解析一遍名单，两处维护，否决。
- **每次启动包装脚本都调一次 python 查名字**：多一次 python 启动（约 30–50 ms），而非嵌套路径本来就要调 `check`，等价且更慢，否决。
- **代码内置三个、文件只能追加**（第 1–3 轮的方案）：用户 12-20 改为以文件为准。
- **完全只读用户文件、不兜底**：文件被误删或写坏时 claude、codex、agy 全部起不来，用户 12-20 选兜底。

## 7. 影响分析

- **正向：用户删掉某程序**：已装的包装仍在，启动时 `check` 拒绝（75），不会不受守护；`watch` 不看名单。
- **正向：用户文件丢失 / 写坏**：退回 DIR 里的 `programs.default`，照常启动并提示；DIR 里也没有默认名单（如手工只拷了看门狗）→ 名单为空，所有包装启动都被拒（75），提示里给出用户文件路径。
- **正向：guard.py** `get_programs()` 被 `msg()`（所有带 `{resume}` 的提示）与 `main()` 使用；`watch`/`check` 的判定逻辑不看程序名（日志 `prog=` 字段只记录，`guard.py:913`），行为不变。
- **正向：setup_cmd.py** `install-shim` 多装 `agy` 包装：没装 agy 的机器上运行 `agy` 得到“PATH 里找不到真正的 agy”（`agent-shim:101-108`，退出 127）；`command -v agy` 会找到包装脚本（与真没有 agy 不同，只影响用 `command -v` 探测 agy 的脚本）。`--check` 核包装在 PATH 最前（`setup_cmd.py:244-249`），不要求真程序存在；但它逐个核 DIR 里的文件（`setup_cmd.py:230-240`），已装 0.2.1 的机器 DIR 里没有 agy 包装，升级后不重跑 `install-shim` 时 `--check` 报不合格——README 写明“升级后重跑 install-shim”（它同时生成用户文件、复制默认名单）。
- **升级替换**（D18）：新版看门狗要和 `programs.default`、新包装一起换上。README 要求用 `install-shim` 升级：它先生成用户文件，再按 `programs.default` → `agent-net-guard` → `clash-killswitch` → 各包装脚本的顺序装，每个文件“写临时名 → 原子改名”（`setup_cmd.py:189-202`）。不用 `cp` 原地覆盖：覆盖过程中新开的会话可能读到半截的 `agent-net-guard`，`watch` 在 import 时崩掉而真程序照常运行（`agent-shim:134-139`）。这个顺序保证新看门狗上位时默认名单与用户文件已在，新包装上位时新看门狗已在；旧包装配新看门狗也能用。升级只影响之后新开的会话。维护者本机的具体换装步骤（含路径、备份与验收）不写进仓库。
- **部署现状会让包装失效**（D25）：PATH 里真程序目录排在包装目录前面时，包装根本不被调用（本方案之外的部署问题，例如 agy 安装程序会往 shell 配置末尾加一行把 `~/.local/bin` 提到最前）。`install-shim --check` 已核“包装在 PATH 最前”（`setup_cmd.py:244-249`）能查出；README 写明：装完或升级 agy 后，在你实际用来启动这些程序的每种 shell 里核对包装排在最前（如 `zsh -lic 'command -v agy'`、`bash -lc 'command -v agy'`，各自都应指向 DIR），再跑 `install-shim --check`；只在一种终端里通过不代表所有入口都受守护（D39）。
- **反向：包装脚本未知名字** 由退出 2 变为：PATH 里有同名真程序时 75、没有时 127（同 §5.2）；只有手工把包装复制成别的名字才会遇到。
- **反向：嵌套判定** 从“名字是 claude/codex”变为“内容与本脚本相同”：DIR 里只有包装与两个看门狗脚本（`setup_cmd.py:35-38`），后者内容不同、且名字被排除，不会误判；外层经未解析的链接目录启动时路径对不上，按非嵌套处理（多检查一次），与原注释 `:67` 同。
- **安全：用户文件可被 AI 改写**：删项只会让该程序起不来；加项最多多装一个包装；看门狗文件名（含 `programs.default`）与系统命令目录里已有的名字一律拒绝（防覆盖看门狗、防看门狗调系统命令时递归自锁）；`watch` 不因名单变化退出（D1）；读文件任何异常只退回默认名单。仍可能的情况：追加 `node` 这类不在系统目录、但别的工具会调用的名字，install-shim 会多装它的包装，之后每次调用 `node` 都要过闸门（不合规时拒绝），属于“多守护”方向；install-shim 打印本次装了哪些包装（`installed` 行，已有），用户能看见多出的名字。续接命令只进提示文字、不被执行，且限可打印字符与长度。
- **运行时**：`check` 启动多读一个小文件（不存在时一次 `open` 失败）；`watch` 只在第一次出含 `{resume}` 的提示时才读；无新进程、无网络。
- **已知限制：读名单可能被卡住**（D20）：`O_NONBLOCK` 只防命名管道；用户文件若被换成指向挂起的网络卷的链接，`check` 会卡在读文件（程序起不来，不会脱离守护），`watch` 会在第一次出提示时卡住。与现有 `resolve_lang` 读 `~/.config/agent-net-guard/lang`（`guard.py:131-139`）同类，本期不处理。
- **agy 已知限制**：`agy server start` 起的共享服务脱离启动它的进程树，看门狗跟不到；之后连到它的 agy 会话的网络活在共享服务里做，看门狗也看不到。断网开关（pf）不分程序，仍挡住直连。README 写明。
- **开发期间**：只在工作树开发、临时目录测试（测试统一用 `AGENT_NET_GUARD_PROGRAMS` 指向临时名单），不运行 `install-shim` 到真实目录，不影响任何正在运行的会话。
- **安全：环境变量 `AGENT_NET_GUARD_PROGRAMS`**：被守护的 AI 能设它，效果与改 HOME 或改用户文件相同，最多影响 `check` 放不放行；`watch` 不看名单，不新增脱离守护的路径。

## 8. 回归测试

单元测试 `/usr/bin/python3 -m unittest tests.test_public tests.test_killswitch`（全部原有用例仍通过），新增：

测试与本机真实配置隔开（D15、D27、D35）：`tests/test_public.py` 文件头（与 `:36` 固定语言同处）设 `os.environ["AGENT_NET_GUARD_PROGRAMS"]` 指向一个不存在、也不会被创建的路径（`tempfile.gettempdir()` 下带随机后缀的不存在路径），只作兜底；`TmpCase.setUp`（`:90-92`）再用 `mock.patch.dict(os.environ, {"AGENT_NET_GUARD_PROGRAMS": <self.tmp>/cfg/programs})` 给每个用例单独的、起初不存在的路径，并清 `t_guard` 与 `setup_cmd.guard` 两个模块实例的 `_programs_cache`（`addCleanup` 恢复）。这样 `t_guard`（`:31` 另载）、`setup_cmd.guard`、子进程（继承环境）都覆盖，且用例结果不依赖执行顺序（“名单不存在时生成”“缺名单时 `--check` 不合格”每个用例都成立）。需要特定名单的用例在 `self.tmp/cfg/programs` 写文件。测试阶段（换装前）跑完核真实 `~/.config/agent-net-guard/` 仍只有原来的 `public-blacklist.txt`（D34：换装后会多出 `programs`，此判据只用于换装前）。

1. `parse_programs` / `load_programs`：默认名单文件解析出 claude, codex, agy（顺序一致）；用户文件 `foo foo --resume` 与只写名字 `bar` → source "user"，只含这两项（不再自带三个）；注释 / 空行忽略；`bad*name`、`../x`、`Agent-Net-Guard`、`Claude` 按 `bad_name`，`agent-net-guard`、`programs.default`、`route`、`ps` 按 `reserved`，重复行按 `duplicate`，续接命令含 `\x1b[2J` 或超长按 `bad_resume` 跳过；用户文件不存在、非 UTF-8、目录、命名管道（`os.mkfifo`，断言 1 秒内返回）、全是无效行 → source "default"；默认名单候选也读不到 → ({}, …, "none")；`os.open` / `os.fstat` 被 mock 抛任意异常 → 不抛出。
2. `guard.main(["check"])` 不带 `--prog` 不读名单（mock `load_programs` 断言未被调用）、照常走网络检查；`guard.main(["check","--prog","nosuch"])` 返回 2、stderr 含 `unknown_prog` 文字（不连控制接口）、日志（`LOG_PATH` patch 到临时文件）有一行 `event=refuse` 含 `unknown_prog`；`--prog agy` 通过参数校验（用假控制接口路径，断言不是 2 的“未知程序”分支）；`guard.main(["watch","--prog","nosuch","--root",<不存在的 PID>])` 不走“未知程序”分支（mock `cmd_watch` 断言被调用）。
3. `PROG="agy"` 时 `msg("killed_session", conn="x")` 含 `agy -c`。
4. install-shim：用户文件不存在时生成（内容与包内默认一致、打印 `programs_created`），已存在不覆盖；默认装出 claude、codex、agy、两个看门狗脚本与 `programs.default`（0644）；用户文件只写 `claude` 与 `foo` 时只装这两个包装；`--check` 在用户文件缺失时判不合格；写 `agent-net-guard`、`route` 的行被跳过且打印 `programs_skipped`，看门狗脚本未被覆盖（sha256 与源一致）、DIR 里没有 `route`；`--programs nosuch` 返回 2、提示含当前名单；原 `tests/test_public.py:314-317` 改为按 `SHIM_FILES` 的权限逐个核（`programs.default` 为 0o644），包装按名单核 0o755。
5. 包装脚本（R3）：夹具改动——`setUp` 另装 `wbin/agy`、`real/agy`、`real/gemini`；假看门狗 `FAKE_GUARD` 加一条：`check` 时 `--prog` 不在 `T_KNOWN`（逗号分隔，默认 `claude,codex,agy`）就退出 2。用例：以 `agy` 名字非嵌套运行走 `check --prog agy`/`watch`；改写原 `test_other_name`（`tests/test_public.py:859-862`，原断言 2）为两条——有 `real/gemini` 时退出 75、`calls == ["check --prog gemini"]`、真程序没运行；把 `real/gemini` 删掉后退出 127、`calls == []`；嵌套判定对 `agy` 名字生效：`real/claude` 改为在设了 `T_CALL` 时执行 `$T_CALL`（经 PATH 调 `agy`），外层 claude 包装 → 内层 agy 包装，断言只检查一次、只起一个看门狗；祖先内容不同不算嵌套：在 wbin 放一个内容不同、名字不在排除表的脚本 `wbin/other`（`/bin/sh` 脚本，内部不用 exec、以子进程运行 `AGENT_NET_GUARD_ACTIVE=$$ /bin/sh <wbin>/agy`，于是它是内层包装的父进程、命令行含 `<wbin>/other`），断言内层 agy 仍走 `check`。
6. 中英文表 P10（占位符一致）、包装脚本中英两段形状检查仍通过。
7. P6b（`:375-382`，不带 `--prog`）原断言不变。新增同形态用例覆盖“DIR 里的副本 + 没有用户文件”（D16、D17、D26）：子进程环境 `AGENT_NET_GUARD_PROGRAMS` 指向临时目录里不存在的文件，运行 DIR 里的 `agent-net-guard check --prog claude`，断言 stderr 含 `programs_fallback`（找到了 DIR 里的 `programs.default`，来源不是 "none"）、退出 1 且含 “cannot reach the Clash controller”；再删掉 DIR 里的 `programs.default` 跑一次，断言退出 2、含 `unknown_prog`。

端到端 `/usr/bin/python3 tests/run.py --skip T7,T15,T17`（临时目录、假控制接口、假程序，不碰真实安装与 Clash 设置；T7 会直连、T15/T17 跑本机启动命令，按用户“不影响其它会话”的要求跳过）。run.py 开头设 `AGENT_NET_GUARD_PROGRAMS` 指向临时目录（不改 HOME：看门狗日志仍写真实 `~/Library/Logs/agent-net-guard.log`，`run.py:358` 要读它）；进程内的 install_shim（`:812-819`，显式传 `--programs claude,codex,agy`）在那里生成名单，看门狗子进程经 `:94` 继承同一路径，与本机真实名单无关。

`bash scripts/check_public.sh` 通过。

CI（`.github/workflows/ci.yml:58-59`，wheel 安装后的冒烟）补 `test -f /tmp/shim/programs.default && test -x /tmp/shim/agy`，兜住“`programs.default` 进了 wheel”（D38）。

文字完整性验收（C）：编码完成后跑 `git grep -n -i -E 'claude|codex' -- src tests README.md README.zh-CN.md docs/manual CLAUDE.md pyproject.toml .github`，逐条判定：讲“受守护的程序”的改成通用说法或名单示例；本就专指 claude / codex 的（HUD 特征、`killswitch-root`、演示图脚本、R3 夹具里的真程序名等）保留。把“保留”的条目和原因列在代码评审派单里。

## 9. 日志 / 观测点

- 看门狗日志 `~/Library/Logs/agent-net-guard.log` 每行带 `prog=<名字>`（`guard.py:913`），agy 会话为 `prog=agy`。
- `install-shim` 对用户文件被跳过的行逐行打印 `programs_skipped`。
- 未知名字启动时 stderr 打印 `unknown_prog`，日志记 `event=refuse`、`reasons=["unknown_prog"]`。

## 修订说明

- 第 1 轮（plan-reviewer，0 高 3 中 5 低）全部采纳：D1 只在 `check` 拒绝未知名字、`watch` 照常看守；D2 保留名加系统命令目录里已有的名字、install-shim 打印追加名单；D3 测试夹具与退出码 75 / 127 两种情况写明、点名改写 `test_other_name`；D4 测试固定 `PROGRAMS_FILE`、run.py 显式传名单；D5 补全文字出处、演示图本期不重生成；D6 续接命令限可打印字符与长度；D7 `load_programs` 吞一切异常、非阻塞打开并核普通文件；D8 修正 §7 两处表述并要求 README 写“升级后重跑 install-shim”。
- 第 2 轮（同一评审员，0 高 1 中 4 低）全部采纳：D9 保留名、内置、重复按 casefold 比较并补用例；D10 §5.2 只对 check 校验；D11 §7 补 127；D12 改 mock `os.open`/`os.fstat`；D13 写清两个嵌套用例的构造。
- 第 3 轮（同一评审员）收敛：0 高 0 中 1 低；D14 采纳为名字只收小写（`Foo` 按 `bad_name` 跳过），casefold 比较保留作兜底。
- 第 4 轮前（用户 12-20 改定）：名单改为以用户文件为准、包内默认名单兜底，删掉内置名单与 `builtin` 规则；`--prog` 改必填；保留名加 `programs.default`；发版 0.3.0 并换装本机。
- 第 4 轮（新评审员，全面评审，0 高 5 中 4 低）全部采纳：D15 测试隔离改 patch `setup_cmd.guard.PROGRAMS_FILE`、run.py 写明依赖；D16 补 `help_epilog`、P6b、`:314-317`、`:260`、README 用法行；D17/D20 名单改为首次用到才读、独立常量 `PROGRAMS_MAX_BYTES`，读卡住写入已知限制；D18 写明换装步骤与顺序；D19 删 `programs_extra`、改“当前名单”；D21 缺 `--prog` 用 `SystemExit`；D22 用 abspath；D23 CHANGELOG 位置、版本号行、手册与 README 文字行。
- 第 5 轮（应派 Fable，账号无额度，Opus 代行高级评审，0 高 3 中 8 低）全部采纳，并按评审员的根因复盘简化：A 新增 `AGENT_NET_GUARD_PROGRAMS`，测试与 run.py 统一用它隔离（取代 patch 两个模块实例、取代 run.py 依赖本机名单）；B `--prog` 回到可选、无默认，不给时不核名单（撤回“必填”，帮助示例、README 诊断用法、P6b 不必改；D21 随之作废）；C 文字改动点改为 §8 一条 grep 验收；D 本机换装步骤移出仓库（D24），§7 只留升级顺序原则，并加“PATH 顺序让包装失效”一条（D25）；D26 由 A 解决；D27 由 A 解决；D28 移到私有步骤；D29 `load_programs` 多返回 used；D30 写明提示归属；D31 改用 `killed_session`；D32 拒绝记 `refuse` 日志；D33 补 `:230,:233,:258` 锚点；D34 判据限换装前。
- 第 6 轮（同一评审员复审，0 高 1 中 4 低）全部采纳：D35 每个用例在 `TmpCase.setUp` 单独设名单路径并清缓存；D36 空 `PROG` 填 `prog_generic`；D37 校验块插在 `:1209` 之后；D38 grep 加 `.github`、CI 补核 `programs.default` 与 agy；D39 README 改为每种 shell 都核。
- 第 7 轮（同一评审员复审）收敛：0 高 0 中 1 低；D40 兜底路径改为不存在、不创建的路径。
