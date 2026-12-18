# 改名 agent-net-guard、断网开关改名 clash-killswitch、看门狗支持 codex（0.2.0）

> 2026-12-17 注记：方案阶段，代码待落地。基线为 `public-main` 的 `e000535`（0.1.0 公开版），下文行号均指该提交。

## 1. 背景

- 0.1.0 以 `claude-net-guard` 发布到 GitHub 与 PyPI，含两部分：只管 `claude` 的启动检查与看门狗；可选的整机断网开关（pf 规则，管整台电脑）。
- 断网开关的命令叫 `claude-killswitch`，launchd 标签叫 `com.claude.killswitch`（`data/killswitch/com.claude.killswitch.plist:12`、`killswitch-root:54`）。它管的是整机流量（终端里的 claude、codex、App、浏览器），名字却像只管 claude；标签以 `com.claude.` 开头，读起来像 Claude 官方出品。
- 用户同时用 claude 与 codex，要求看门狗也管 codex（用户 12-17 确认）。看门狗管了 codex 以后，包名 `claude-net-guard` 也与内容不符。
- 用户已定（12-17）：一个仓库；包名、仓库名改为 `agent-net-guard`；断网开关改名 `clash-killswitch`；看门狗加 codex 支持；作为 0.2.0 一次做完。

## 2. 目标 / 非目标

目标：

1. 包、仓库、命令、系统内路径全部换成新名字：包 `agent-net-guard`（模块 `agent_net_guard`），命令 `agent-net-guard`、`agent-net-guard-setup`、`clash-killswitch`；断网开关的 launchd 标签、pf 锚点、程序目录、状态 / 日志 / 设置文件改成 `clash-killswitch` 系列。
2. 看门狗同时接管 `claude` 与 `codex`：同一份包装脚本按自身文件名区分，启动检查、运行中暂停与恢复、绕过 Clash 直连的处置对两者一致；codex 经 Codex HUD 的私有 tmux 会话运行时同样受管。
3. 已装 0.1.0 断网开关的机器，装新版时自动接过旧版的设置与开关状态，并卸掉旧版，全程不出现“两套都没在拦”的空档。

非目标：

- 不管 VS Code 插件、Codex 桌面 App 等不经 PATH 启动的程序（仍只能靠断网开关）。
- 不管脱离包装脚本生命周期的 codex：`codex remote-control` / `app-server` 守护进程；HUD 以 `--detach` 启动、或用户从 HUD 的 tmux 会话分离（detach）后仍在后台运行的 codex；HUD 的 cmux 后端。
- 不改看门狗与断网开关的判定规则（什么算合规、名单怎么算）。
- 不给旧名字留兼容层：不保留 `claude-killswitch` 命令、不认 `CLAUDE_NET_GUARD*` 环境变量、不读旧语言文件（见 §6）。
- 不改 multi-claude / multi-codex / Codex HUD。

## 3. 假设与约束

- codex 经 PATH 启动：multi-codex 生成的启动命令末行为 `exec codex "$@"`（multi-codex `src/multi_codex/launcher.py:116`）。
- Codex HUD（用户本机 `~/.local/bin/codex`，内容为导出 `CODEX_HUD_CODEX_BIN=<真 codex 绝对路径>` 后运行 HUD 的 `cli.mjs`）有三种运行方式（HUD `cli.mjs:2673-2808`）：
  - 不在 tmux 里、有 tmux（用户本机的常态）：起一个**私有 tmux 服务**（`tmux -S <每次启动新建的 socket> -f /dev/null new-session -d -s <名> node cli.mjs __run-codex ...`），再 attach 上去。tmux 服务进程脱离到 PID 1 下，窗格里的 `node cli.mjs __run-codex` → 真 codex 不在包装脚本的进程树里。
  - 已在 tmux 里：在当前 tmux 里分出 HUD 窗格，自己以子进程方式运行 `node cli.mjs __run-codex` → 真 codex（在进程树里）。
  - `--no-hud`、`--backend none`、找不到 tmux，或 `--version` 这类参数：直接以子进程运行真 codex（在进程树里）。
- 12-17 本地实验（假 codex、`--detach --backend tmux`，不联网）确认：私有 tmux 服务进程的命令行完整保留 `-S <socket>` 与 `new-session -d -s <名>`，父进程为 1；包装脚本导出的环境变量传进了窗格里的进程。
- codex 的 npm 入口 `bin/codex.js` 在 Node 支持 `process.execve` 时原地换成原生程序，否则以子进程方式运行原生程序（codex-cli 0.172.0 `bin/codex.js:236-249`）。真正联网的原生程序之上可能有 0～3 层只转发的外壳（HUD 的 node、`__run-codex` 的 node、codex.js 的 node）。
- 包装脚本与看门狗仍只用 POSIX sh 与系统 `/usr/bin/python3` 标准库（沿用 0.1.0 约束，`guard.py:8-10`）。
- 0.1.0 实际用户极少（发布当天），旧名字不做兼容层；升级说明写进 CHANGELOG 与手册。
- PyPI 新项目 `agent-net-guard` 需要维护者在 pypi.org 登记 pending publisher（仓库 `jakoes-wu/agent-net-guard`、工作流 `pypi.yml`、环境 `pypi`）；GitHub 仓库改名后旧地址自动跳转。

## 4. 涉及模块

| 区域 | 行号锚点（e000535） | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| 包目录 | `src/claude_net_guard/` | 改名 | `git mv` 为 `src/agent_net_guard/` |
| pyproject.toml | `:6`、`:8`、`:11`、`:29-31`、`:34-36`、`:39`、`:45` | 修改 | 包名、描述、关键词加 codex、三个入口、URL、version attr、package-data |
| `__init__.py` | `:1-3` | 修改 | 说明改新名；版本 0.2.0 |
| 包装脚本 | `data/claude` 全文 | 改名 + 修改 | 改名 `data/agent-shim`（§5.1 B） |
| guard.py 常量 | `:37-38`、`:42-43`、`:234`、`:290`、`:295` | 修改 | 前缀、日志、语言变量与文件、设置文件、状态文件、root 程序路径 |
| guard.py 文字 | `:47`、`:67-78`、`:103-114` | 修改 | “claude”改成 `{prog}` 占位；续接提示按程序给（`claude --resume` / `codex resume --last`） |
| guard.py 环境变量 | `:376-378`、`:392`、`:469`、`:897`、`:903`、`:908`、`:1044-1049` | 修改 | `CLAUDE_NET_GUARD_*` → `AGENT_NET_GUARD_*` |
| guard.py 进程树 | `process_tree` `:724-737` | 修改 | 加入私有 tmux 服务子树（§5.1 C1）；返回子进程表 |
| guard.py 连接检查 | `find_violations` `:758-841` | 修改 | 同时返回本轮 `list_sockets` 结果（`:763`） |
| guard.py 主进程 | 新函数，邻近 `process_tree` 之后；调用处 `:949`、`:964-974`、`:985-986` | 新增 + 修改 | 主进程链（§5.1 C2）；SIGWINCH 发给链上进程 |
| guard.py 参数 | `main` `:1028-1050`；`cmd_check` `:843`、`cmd_watch` `:860` | 修改 | 新增 `--prog`（缺省 `claude`）；日志事件带 `prog` |
| killswitch_status.py | `:2-10`、`:20-23`、`:27-68`、`:227`、`:255` | 修改 | 命令名、状态文件、root 程序路径、语言变量、名单路径提示 |
| setup_cmd.py | `:1-10`、`:25-37`、`:40-118`、`:191-233`、`:273` | 修改 | 新名字；`install-shim` 装 `claude`、`codex` 两份包装脚本；`--check` 两者都核并提示 PATH 里残留的旧目录（§5.1 D） |
| killswitch-root 常量 | `:39-65` | 修改 | 程序目录、状态目录、状态 / 日志 / plist 路径、标签、设置目录、锚点（§5.1 E） |
| killswitch-root 文字 | `:4-22`、`:92`、`:99-150`、`:257`、`:574`、`:642-643`、`:1034` | 修改 | 命令名、路径、日志前缀、探测报文 |
| killswitch-root 状态目录 | `ensure_state_dir` `:701-709`；`cmd_uninstall` `:1372-1397` | 修改 | 新布局与父目录校验；卸载顺序 |
| killswitch-root 新子命令 | 邻近 `cmd_uninstall` `:1397` 之后追加；参数分派处 | 新增 | `adopt-legacy`（§5.1 F） |
| install-root.sh | `:6-34`、`:61`、`:93`、`:96-106` | 修改 | 新路径与标签；建新布局；加载新版后调用 `adopt-legacy` |
| plist | 文件名与 `:7`、`:12`、`:15`、`:25` | 改名 + 修改 | `io.github.jakoes-wu.clash-killswitch.plist` |
| tests/test_public.py、test_killswitch.py、run.py | 全文中的旧名字；`run.py` T15 `:554-602` | 修改 + 新增 | 改名；新增用例（§8） |
| tests/fakectl.py | `:4`、`:9-10` | 修改 | 说明里的命令名 |
| scripts/check_public.sh | `:6`、`:57` | 修改 | 黑名单变量与路径改新名 |
| scripts/make-assets.py | `:63-65`、`:75-112`、`:200-210` | 修改 | 新命令名；演示加 codex 被拒一行；预览图标语 |
| .github/workflows | `ci.yml:29`、`:42-43`、`:53-56`；`pypi.yml:42-43`；`release.yml:26-38` | 修改 | 新路径、入口名、包文件名、归档名 |
| LICENSE | `:3` | 修改 | 版权行项目名 |
| README.md / README.zh-CN.md | 全文 | 修改 | 新名字；分两部分讲；加 codex 与 HUD 说明；加“与 Anthropic、OpenAI 无关”声明 |
| docs/manual/killswitch-operations.md | 全文 | 修改 | 命令与路径改新名；补“从 0.1.0 升级”一节 |
| CHANGELOG.md、CONTRIBUTING.md、SECURITY.md、CLAUDE.md | 相关段落 | 修改 | 新名字；CHANGELOG 列出全部改名与升级步骤 |
| 旧方案四份 | `docs/feature/feature-{net-guard,killswitch,killswitch-list,public-release}.md` 顶部 | 修改 | 只加一行注记“0.2.0 起名字改为…，正文保留当时名字” |

## 5. 方案

### 5.1 实现要点

**A. 名字对照表（全仓库统一按此替换）**

| 旧 | 新 |
| ---- | ---- |
| 包 `claude-net-guard` / 模块 `claude_net_guard` | `agent-net-guard` / `agent_net_guard` |
| 命令 `claude-net-guard`、`claude-net-guard-setup` | `agent-net-guard`、`agent-net-guard-setup` |
| 命令 `claude-killswitch` | `clash-killswitch` |
| 日志前缀 `[claude-net-guard]`、`[claude-killswitch]` | `[agent-net-guard]`、`[clash-killswitch]` |
| `~/Library/Logs/claude-net-guard.log` | `~/Library/Logs/agent-net-guard.log` |
| `~/.config/claude-net-guard/lang`、`CLAUDE_NET_GUARD_LANG` | `~/.config/agent-net-guard/lang`、`AGENT_NET_GUARD_LANG` |
| 其余 `CLAUDE_NET_GUARD*` 环境变量 | `AGENT_NET_GUARD*`（含应急开关 `AGENT_NET_GUARD=off`） |
| `~/.local/share/claude-net-guard/bin` | `~/.local/share/agent-net-guard/bin` |
| `/usr/local/libexec/claude-killswitch/`、`.staging` | `/usr/local/libexec/clash-killswitch/`、`.staging` |
| `/Library/Application Support/claude-killswitch/`（状态，700） | `/Library/Application Support/clash-killswitch/state/`（700） |
| `/Library/Application Support/claude-net-guard/config.json` | `/Library/Application Support/clash-killswitch/config.json`（目录 755、文件 644） |
| `/var/run/claude-killswitch.status`、`/var/log/claude-killswitch.log` | `/var/run/clash-killswitch.status`、`/var/log/clash-killswitch.log` |
| 标签 `com.claude.killswitch`，plist 同名 | `io.github.jakoes-wu.clash-killswitch`，plist 同名 |
| pf 锚点 `com.apple/claude-killswitch` | `com.apple/clash-killswitch`（必须留在 `com.apple/` 下，系统主规则集只自动求值这一层的锚点） |
| 探测报文 `claude-killswitch-probe` | `clash-killswitch-probe` |

设置文件改放到断网开关自己的目录下：它只由 `killswitch-root config` 写（`killswitch-root:55-59`），看门狗只读（`guard.py:242-251` 的 `_safe_root_file` 校验目录与文件属主，对新目录同样成立，只改常量 `:234`）。

**B. 通用包装脚本 `data/agent-shim`**

- `prog=$(basename -- "$0")`；只接受 `claude`、`codex`，其它名字报错退出 2。
- **嵌套判定（跳过检查）**：仅当环境变量 `AGENT_NET_GUARD_ACTIVE` 的值是一个**仍在运行、且是本进程祖先**的 PID 时（sh 里沿 `ps -o ppid= -p` 向上走，最多 32 层），且该 PID 的命令行（`ps -o args= -p`）含本目录下的 `claude` 或 `codex` 路径（防 PID 复用成无关祖先）时，本次不再做检查、不再起看门狗，只找真程序并 `exec`：外层看门狗已覆盖本进程所在的整棵树。变量存在但不满足（外层已退出，例如从 HUD 的 tmux 分离后又在该 tmux 里新开窗口；或本进程在 HUD 的 tmux 窗格里、外层不是祖先）→ 按非嵌套处理，正常检查、起看门狗。
- **找真程序**：在 PATH 里找第一个名为 `$prog` 的可执行文件，跳过本目录（沿用 `data/claude:28-42`）。只要 `AGENT_NET_GUARD_ACTIVE` 存在（不论外层是否还活着），另外跳过 Codex HUD 的包装：文件前 5 行含 `CODEX_HUD_CODEX_BIN` 或 `Managed by Codex HUD` 任一即算。这样 HUD 的 `CODEX_HUD_CODEX_BIN` 即使指向本包装脚本（HUD 安装时取 PATH 上第一个 codex，HUD `cli.mjs:1928-1968`），也只会形成“包装 → HUD → 包装（跳过 HUD）→ 真 codex”，不会循环。
- **层数兜底**：包装脚本每次运行把 `AGENT_NET_GUARD_DEPTH` 加 1 后导出；超过 4 层报错退出 2（“包装脚本嵌套过深，可能形成循环”），防 HUD 改版后标记识别失效时死循环。
- 非嵌套时：`export AGENT_NET_GUARD_ACTIVE=$$`，然后 `check --prog "$prog"`、后台 `watch --prog "$prog" --root $$`，前台运行真程序（信号处理、不 exec、透传退出码沿用 `data/claude:58-79`）。
- 应急开关 `AGENT_NET_GUARD=off`；提示前缀 `[agent-net-guard]`，“找不到真正的 X”带程序名。

**C1. 私有 tmux 服务子树（`process_tree`）**

- 现有 `ps -A -o pid=,ppid=`（`:726`）扩成 `ps -A -o pid=,ppid=,args=` 一次调用；每行按空白最多切两刀（`split(None, 2)`），PID、PPID 取前两段，第三段整体作为命令行。
- **只认 HUD 的私有 socket**：socket 路径必须匹配 `*/codex-hud/tmux/*.sock`（HUD 固定放在其状态目录下，`cli.mjs:2384-2391`），且不含空白。用户自己用 `tmux -S <别的路径>` 起的会话即使被树里的程序 attach，也不会并入。HUD 状态目录路径含空白时无法可靠解析，不跟随，日志记一次 `tmux_follow_skip reason=space`，codex 只受启动检查保护（README 写明）。
- **发现**：root 后代中命令名（命令行第一段的 basename）为 `tmux`、命令行含 `-S <符合上条的路径>` 的进程（HUD 的 new-session / attach / set-option 等客户端），取出路径；在全量进程里找父进程为 1、命令名为 `tmux`、命令行同时含 `-S <同一路径>` 与 `new-session` 的进程，即该私有服务。
- **记住并持续跟随**：watch 进程内保存已跟随的 `{服务 PID: socket 路径}`；之后每轮只要该 PID 仍存在且命令行仍含同一 `-S` 路径，就继续并入它的子树，不再依赖当轮树里是否有 tmux 客户端（HUD 在 new-session 与 attach 之间有几条短命令，中间存在没有客户端的空隙，`cli.mjs:2462-2491`）。PID 不存在或命令行不符即删除该记录（防 PID 复用）。
- 把服务的全部后代并入 PID 列表，服务进程本身不并入。
- **暂停时先停 tmux 服务、再停窗格程序；恢复时先放开窗格程序、再放开服务；结束会话时 SIGKILL 之后放开服务**（`cmd_watch` 的 `stopped_servers`、`release_servers`）。原因：tmux 发现窗格首进程被停，会立即对整个窗格进程组发 SIGCONT；只停窗格首进程以下的进程则能保持暂停（12-17 本机 tmux 3.7b 两次不联网实验；首版只停窗格程序，T18 实测暂停不住）。代价：暂停期间 HUD 的 tmux 界面一起冻住；树里的 tmux 客户端本来就随整树暂停，用户可见的效果不变。
- 返回值增加子进程表 `children` 与各 tmux 服务的直接子进程，供 C2 使用。

**C2. 主进程链**

现状：主进程 = 包装脚本的直接子进程（`guard.py:724-737`）；主进程直连 → 结束整个会话，子进程直连 → 只结束那一个（`:964-974`）；恢复后对主进程发 SIGWINCH（`:985-986`）。

改法：新函数 `main_chain(tops, children, conn_pids, ends)`，`tops` = root 的直接子进程 ∪ 每个已跟随 tmux 服务的直接子进程中**命令行含 `__run-codex` 的那些**。HUD 在同一会话里另起的面板窗格（`node render-cli.mjs`，会联网刷新额度，`render-cli.mjs:550`）不是 top，按普通子进程处理：它直连只结束它自己，codex 会话保留。

- 每轮开始先把 `ends` 与本轮进程集合取交集，去掉已退出的 PID（防 PID 复用让链停在无关的新进程上）。

- 从每个 top 向下走：当前节点**恰好一个子进程**、**本轮没有任何带对端的连接**（含回环、TUN、物理网卡，取 `find_violations` 返回的 `list_sockets` 全量结果），且**不在 `ends` 里**时，把它的唯一子进程也算主进程，继续；否则停在当前节点。
- `ends`：watch 进程内保存的集合；某节点一旦本轮有任何带对端的连接，就加入 `ends`，以后各轮链到它即停。走代理监听端口时 API 连接对端是 127.0.0.1，也算“有连接”；原生程序空闲断开连接后，仍按 `ends` 停在它这一层，不会越过它把唯一子进程当主进程。
- `find_violations` 抛异常（`:955-959`）拿不到连接表时，本轮退化为“tops 即主进程”（0.1.0 行为）。
- claude：原生 claude 第一层就有连接 → 链停在第一层，与 0.1.0 相同；唯一例外是启动后尚未建立任何连接的短暂窗口，若此时它恰好只有一个子进程且该子进程直连，会被当主进程结束整个会话（更严，不会更松）。
- codex：各层 node 外壳没有连接，链走到原生程序；原生程序一旦有过连接即为终点。
- SIGWINCH（`:985-986`）改发给链上全部进程，原生 codex 因此能收到重画信号。暂停 / 恢复仍作用于整棵树（含 tmux 子树）。
- 日志 `kill_session` / `kill_proc` 带 `chain=<主进程链 PID>`。

**D. `agent-net-guard-setup install-shim`**

- `SHIM_FILES` 改为：`claude` ← `data/agent-shim`，`codex` ← `data/agent-shim`，`agent-net-guard` ← `guard.py`，`clash-killswitch` ← `killswitch_status.py`。
- 新参数 `--programs claude,codex`（缺省两个都装）。没装 codex 的人装了 codex 包装，运行时也只是得到“找不到真正的 codex”（127），不影响别的程序。
- `--check`：对每个装了的程序核“PATH 里第一个同名命令在本目录”（`_first_claude_on_path` `:191-200` 改为按名字查）；另外 PATH 里含 `~/.local/share/claude-net-guard/bin` 时提示“旧版目录仍在 PATH 里，请删掉”并判失败。

**E. killswitch-root 新路径**

- 常量按 A 表替换（`:39-65`）。
- `ensure_state_dir`（`:701-709`）先建并核父目录 `clash-killswitch/`（root:wheel、755、组和其他人不可写、不是符号链接），再建并核 `state/`（root、700）。
- `cmd_uninstall` 删除顺序：`state/` 内文件 → `state/` → `config.json` → `clash-killswitch/` → 程序目录。

**F. 从 0.1.0 平滑接管：`killswitch-root adopt-legacy`**

只由 `install-root.sh` 在新版装好、加载之后调用（root、无参数）。旧装判定：旧 plist `/Library/LaunchDaemons/com.claude.killswitch.plist` 或旧状态目录存在。不存在时什么都不做、返回 0。存在时按序：

1. 持新锁（`Lock`，`:808-815`）与旧锁（旧状态目录下的 `lock`，用同样的 flock 方式），直到第 5 步结束。旧守护进程的自检拿不到旧锁会跳过本轮（`:1360-1363`），旧版用户命令会等待。
2. 复制设置：新 `config.json` 不存在且旧 `config.json` 存在 → 用读设置文件的同一套校验（属主、大小、JSON）读旧文件后写为新文件（644）。
3. 复制状态：**只要旧装存在，就以旧版为准覆盖新 `state/`** 中的 `intent`、`allow.json`、`allow-extra.conf`（600，root；旧文件缺哪个就删新目录里的同名文件）；其余状态文件不复制。
4. 意图为 on 时：`_load_rules(allow)`（`:964-972`）→ `_enable_pf()`（`:974-981`，取得新令牌）→ `check_rules(allow)`（`:1047-1069`，核 pf 启用、锚点、条数、表条数、探针）无问题才算成功。失败 → 清空新锚点、释放新令牌、删除新 `state/` 中第 3 步复制的三个文件、`launchctl bootout` 新标签，报错退出；旧版保持原样（仍在拦）。之后修好问题重跑安装，第 3 步会再次以旧版为准复制，不会出现“新为 off、旧被卸”的情况。
5. 卸旧：`launchctl bootout system/com.claude.killswitch` → `pfctl -a com.apple/claude-killswitch -F all` → 读旧令牌并 `pfctl -X <令牌>` 释放 → 删旧 plist、旧程序目录、旧状态目录、旧设置目录、旧状态文件。旧日志 `/var/log/claude-killswitch.log` 保留。
6. 写日志 `adopted legacy 0.1.0 install intent=<on|off> config=<copied|kept|none>` 并打印。

第 4 步先装新规则、第 5 步才清旧规则：两组锚点名单相同且都带 quick（`killswitch-root:605-629`），同时生效等于叠加同一套限制，不会多放行；任何时刻至少有一组在拦。新守护进程在 adopt 前已加载：没有 intent 时按 off 处理、只清自己的锚点（`:1301-1307`）；adopt 持新锁期间它的自检跳过本轮。

`install-root.sh`：在 `launchctl bootstrap` 新标签（`:101-104`）之后追加 `"${DEST}/killswitch-root" adopt-legacy`，失败时以非零退出并提示“旧版仍在运行，按手册排查”。

**G. 文档与 README**

- README 分两节：“看门狗（claude、codex，不需要管理员密码）”与“整机断网开关 clash-killswitch（可选，需要 sudo，管整台电脑）”；写清各自防什么、防不了什么（不经 PATH 的插件 / App、脱离会话的后台 codex 只能靠断网开关）；说明 Codex HUD 的私有 tmux 会话受管、分离后的不受管。
- 加声明：本项目与 Anthropic、OpenAI 无关，Claude、Codex 为其各自的商标。
- 手册新增“从 0.1.0 升级”：`pipx uninstall claude-net-guard` → `pipx install agent-net-guard` → `agent-net-guard-setup install-shim`（或 `--dir` 指到原目录）→ 把 shell 启动文件里 PATH 的旧目录改成新目录、删掉旧目录 → 新开终端 `agent-net-guard-setup install-shim --check` 通过 → `killswitch-files` 导出、按原步骤 sudo 安装（自动接管旧版）→ `clash-killswitch status` 核对。

**H. 发布顺序**

1. `release.yml`、`pypi.yml`、`ci.yml` 已随本方案改名（§4）。
2. 合入 public-main 并推送后，在 GitHub 把仓库 `jakoes-wu/claude-net-guard` 改名为 `jakoes-wu/agent-net-guard`；本地 `remote.origin.url` 改新地址。
3. 维护者在 pypi.org 登记 `agent-net-guard` 的 pending publisher。
4. 推 `v0.2.0` 标签，按 `pypi.yml` / `release.yml` 发布。
5. PyPI 上 `claude-net-guard` 不再发新版（§10 Q3）。

### 5.2 接口变更

- 删除：命令 `claude-net-guard`、`claude-net-guard-setup`、`claude-killswitch`；全部 `CLAUDE_NET_GUARD*` 环境变量；旧路径（A 表左列）。
- 新增：命令 `agent-net-guard`、`agent-net-guard-setup`、`clash-killswitch`（行为与旧同名命令相同）；看门狗参数 `--prog claude|codex`；`install-shim --programs`；`killswitch-root adopt-legacy`；环境变量 `AGENT_NET_GUARD*`，其中 `AGENT_NET_GUARD_ACTIVE` 由包装脚本设置、标记嵌套。
- 修改：状态文件、设置文件的位置（格式不变）；launchd 标签与 pf 锚点名。
- 兼容性：不向后兼容（非目标已声明）；从 0.1.0 升级按手册一次性迁移，断网开关的设置与状态由 `adopt-legacy` 自动接过。
- 不涉及 `docs/reference/*`，无 reference sibling 回补问题。

## 6. 备选方案与决策

- **拆成两个仓库**（`clash-killswitch` 独立）：看门狗管了 codex 后两部分用户基本重合；拆开后状态文件与设置文件变成跨仓库约定。否决。
- **保留旧命令与环境变量作兼容层一个版本**：实际用户极少；兼容层要在三个入口、包装脚本、看门狗里各加一套别名，并带来 pipx 同名命令冲突。否决，改为写清升级步骤。
- **主进程按进程名认（node / sh 一律当外壳）**：npm 安装的 claude 本身就是 node，会被误当外壳。否决。
- **HUD 场景强制 `--backend none` 或拒绝启动**：会让用户失去 HUD 面板，改变用户现有用法。否决，改为跟随私有 tmux 服务（C1）。

## 7. 影响分析

- **改名波及面**：入口、路径、环境变量全部变化。正向：包装脚本 → 看门狗 → 状态 / 设置文件 → root 程序，四者同版本一起换，路径常量各自写死，需逐一对齐（guard.py `:234`、`:290`、`:295`；killswitch_status.py `:20-21`；setup_cmd.py `:28-29`；killswitch-root `:39-65`；install-root.sh `:29-34`）。反向：multi-claude、multi-codex 的 `src` 与 `docs` 没有引用旧名字（已 grep，0 处）。
- **升级时 PATH**：`install-shim` 不改 shell 启动文件（`setup_cmd.py:11`）。若旧目录仍排在 PATH 前面，claude 仍由 0.1.0 旧看门狗管，它读的旧状态文件已被删，codex 不受管。由手册步骤与 `--check` 的旧目录提示兜住（D、G）。
- **断网开关升级**：失败路径见 §5.1 F 第 4 步，只剩旧版在拦；成功路径上两个守护进程只在第 4～5 步之间共存（秒级），各管各的锚点。旧看门狗（若用户还没换 PATH）读不到旧状态文件时按“没装断网开关”处理（`guard.py:591-593`），只是不再提醒。
- **进程树改动**：`ps` 改成带 args 的一次调用，输出变长（每进程一行命令行），每轮多几十 KB 文本解析，CPU 增量在毫秒级；tmux 子树只在树里出现 `tmux -S` 客户端时才查。
- **主进程判定改动**：claude 只在“启动后尚未建立任何连接”的窗口内可能更严；codex 在各种代理方式下都停在原生程序。
- **嵌套跳过**：`AGENT_NET_GUARD_ACTIVE` 会被整棵树继承。外层仍是祖先时，codex 或 claude 里再起的 claude / codex 不再单独起看门狗，由外层看门狗覆盖，直连只结束该进程；外层已退出（如 HUD tmux 分离后新开窗口）时正常检查、各起看门狗，不会静默放过。变量存在时一律跳过 HUD 包装，所以分离后在该 tmux 里新开的 codex 不再套 HUD 面板，属可接受的体验差异。HUD 窗格里外层仍活着但不是祖先（如 `CODEX_HUD_CODEX_BIN` 指向包装脚本、或在私有 tmux 里新开窗口）时，内外两个看门狗并存：外层暂停时内层被一起冻住，外层恢复后内层只在仍不合规时再暂停，直连处置只会更严；用户可见的后果只是暂停 / 恢复提示各出一遍。
- **codex 暂停 / 恢复**：SIGWINCH 发给链上进程（含原生 codex）；界面恢复效果需实测（§8 R9）。HUD 私有 tmux 服务随暂停一起停住（C1），暂停期间该 tmux 不能切换、分离，恢复后照常；用户自己的 tmux 不受影响（服务不在跟随名单里，窗格首进程是用户的 shell、不被停）。
- **运行时开销**：`main_chain` 只在已有结果上计算，不增加 `lsof` 调用。
- **部署形态**：只装看门狗、不装断网开关时，读不到设置文件 → 自有服务器名单按空处理（与 0.1.0 相同）。
- **CI**：模块路径改名，三个工作流同步改，否则 CI 或发布直接失败（R1、R12 会发现）。

## 8. 回归测试

| 编号 | 内容 | 方式 | 通过标准 |
| ---- | ---- | ---- | ---- |
| R1 | 单测全量（改名后） | `/usr/bin/python3 -m unittest tests.test_public tests.test_killswitch` | 全过；用例数不少于改名前 |
| R2 | 旧名字残留扫描 | `git grep -nE 'claude-net-guard\|claude_net_guard\|CLAUDE_NET_GUARD\|claude-killswitch\|com\.claude\.killswitch'` | 只出现在 CHANGELOG、两份 README 与手册的“从 0.1.0 升级”及手册应急节、对照表、`adopt-legacy` 与 `--check` 的旧路径常量、旧方案正文 |
| R3 | 包装脚本 | 新单测：临时目录里放假 `claude`、假 `codex`、假 HUD 包装（含标记、指回包装目录） | 合规时运行对应假程序并透传退出码；不合规返回 75，提示里程序名正确；别的名字退出 2；`AGENT_NET_GUARD_ACTIVE` 指向活着的祖先时不检查、跳过假 HUD 直达假 codex；指向已退出或非祖先的 PID 时正常检查，但仍跳过假 HUD；`AGENT_NET_GUARD_DEPTH` 超限退出 2；不出现循环 |
| R4 | 主进程链 | 新单测：构造进程表、连接表与 `ends` | claude 型（第一层有连接、只有一个子进程）只有第一层；codex 型（两层外壳无连接、第三层有连接）三层都是主进程、原生程序的子进程不是；监听端口模式（第三层只有回环连接）同样停在第三层；第三层本轮无连接但在 `ends` 里仍停；连接表缺失时退化为 tops |
| R5 | tmux 子树 | 新单测：构造含 `tmux -S X attach` 客户端与“父进程 1、`tmux -S X ... new-session -d`”服务的进程表，另有一个用户自己的 tmux 服务 | 只并入同 socket 服务的后代，服务本身与用户 tmux 不并入；用户自己 `-S /tmp/x.sock` 的服务被树内客户端 attach 时不并入；跟随后下一轮树里没有客户端仍继续并入；服务 PID 换成别的进程后不再并入；tops 只含 `__run-codex`，面板进程不是 top |
| R6 | 端到端（改名后原有用例） | `/usr/bin/python3 tests/run.py --skip T7,T15,T17`（T7 走真实 TUN 与物理网卡，T15、T17 运行本机启动命令，三项在 R12 本机升级实测时、确认没有其它会话用网后补跑） | 全过 |
| R7 | codex 启动拒绝与运行中暂停 | `run.py` 新增 T16：假 codex（两层外壳 + 假原生进程）走包装脚本；TUN 关 → 75；运行中关 TUN → 整树暂停，打开 → 恢复。直连处置要经物理网卡，改由单测 `WatchLoop.test_codex_*` 覆盖：原生进程直连 → 结束整个会话，工具子进程直连 → 只结束它 | 都符合 |
| R8 | HUD 私有 tmux | `run.py` 新增 T18：真 tmux + 仿 HUD 的假脚本（起私有 tmux 服务、窗格首进程以子进程方式运行 `CODEX_HUD_CODEX_BIN`、另开面板窗格；真 HUD 的面板会联网，不用），本机没有 tmux 时 SKIP；运行中关 TUN，停住后再观察 1 秒 | 窗格里的假 codex 与面板保持暂停、打开后恢复；`CODEX_HUD_CODEX_BIN` 指向假 codex 与指向包装脚本两种都对；结束后无残留 tmux 服务与看门狗；单测 `test_pause_stops_tmux_server_first` 核“先停服务、结束后放开服务”的顺序 |
| R9 | codex 界面暂停与恢复（实机） | 维护者在终端开 codex（经 HUD），另一终端临时关 TUN 约 10 秒再打开 | codex 暂停、恢复后界面正常可继续输入 |
| R10 | multi-codex 启动命令被接住 | `run.py` 新增 T17（仿 T15）：扫受管启动命令末行为 `exec codex`、未改 PATH 与 `AGENT_NET_GUARD*`；设 `MULTI_CODEX_SKIP_NETCHECK=1`，假接口 TUN 关，逐个运行 `--version` | 全部返回 75；未装 multi-codex 时 SKIP（会运行本机启动命令，与 T15 同样只在无其它会话时跑） |
| R11 | 断网开关接管 0.1.0 | 单测：临时根目录伪造旧布局（旧 config、intent=on、allow.json、token），`adopt-legacy` 用可替换路径与假 `pfctl` / `launchctl` 运行 | 成功：新文件内容与旧一致，调用顺序为“装新规则 → 启 pf → 核规则 → bootout 旧 → 清旧锚点 → 释放旧令牌 → 删旧文件”；第 4 步失败：旧文件与旧标签不动、新三个状态文件已删、新标签已卸；失败后再跑一次且旧 intent=on → 新锚点装上规则 |
| R12 | 本机升级实测 | 按手册“从 0.1.0 升级”在本机走一遍 | `install-shim --check` 通过；`clash-killswitch status` 为 on / ok、名单与升级前一致；`launchctl print system/com.claude.killswitch` 报不存在；`pfctl -a com.apple/claude-killswitch -sr` 为空；升级全程另一终端每秒 `curl --interface en0` 直连公网始终失败 |
| R13 | 公开扫描 | `bash scripts/check_public.sh` 与 `--history` | 通过 |
| R14 | 打包 | 本地 `python -m build` 后在临时 venv 安装 | 三个新命令 `--version` 为 0.2.0；`install-shim` 装出 `claude`、`codex` 两份 |

## 9. 日志 / 观测点

- 看门狗日志 `~/Library/Logs/agent-net-guard.log`：每条事件带 `prog=claude|codex`；`kill_session` / `kill_proc` 带 `chain=<主进程链 PID>`；首次并入 tmux 子树时记一次 `tmux_follow socket=<路径> server=<PID>`。
- 断网开关日志 `/var/log/clash-killswitch.log`：`adopt-legacy` 成功写 `adopted legacy 0.1.0 install intent=… config=…`；失败写 `adopt-legacy failed step=<1-5> reason=…` 并以非零退出。
- `clash-killswitch status`：升级后核对 “Setting: on / Self-check: ok / Allow list N”。

## 10. 开放问题（当前默认值）

- Q1 旧环境变量与旧语言文件是否兼容一个版本：默认不兼容（§6）。
- Q2 是否把本地私有仓库目录也改名：属维护者本机事务，不在本方案内。
- Q3 PyPI 上 `claude-net-guard` 是否再发一个“已改名”的末版：默认不发，README 与 GitHub 仓库跳转已足够。

## 修订说明

- 代码评审第 1 轮（0 高 2 中 7 低）后修订：adopt-legacy 以旧 plist 是否还在判断旧版是否仍装着，不在时只清残留、不再覆盖新状态；旧 intent 或旧设置文件不可信时停下（不当成“关”、不丢设置）；旧锁持到旧文件删完、旧 intent 最后删；看门狗主循环加收尾（异常退出也结束暂停中的进程树并放开 tmux 服务）、放开服务前核命令行、结束会话后本轮不再暂停；包装脚本嵌套判定核本目录路径；README 写明看门狗管不到的情形（§5.1 G）。
- 编码阶段（12-17）：T18 实测暂停不住，查明 tmux 会把被停的窗格放开，C1 改为暂停时一并停住私有 tmux 服务（§7、R8 同步）；包装脚本外部命令改绝对路径（PATH 很短时找不到 `dirname`）；直连处置用例从 T16 移到单测（经物理网卡，测试期间不做）。

- 第 3 轮评审收敛（0 高 0 中），顺手处理低级 D20–D23：§7 写明内外两个看门狗并存的情形、R8 加用例；B 嵌套判定加命令行核对；C1 命令名取 basename；C2 删多余说法。
- 第 2 轮评审（D13–D19）后修订：D13 tops 只取 `__run-codex`、面板按普通子进程（C2、R5、R8）；D14 嵌套判定要求外层 PID 活着且是祖先（B、R3）；D15 只认 `*/codex-hud/tmux/*.sock` 并记住已跟随的服务（C1、R5）；D16 ends 每轮取交集；D17 ps 行切两刀、路径含空白不跟随；D18 T7/T15/T17 在 R12 补跑；D19 HUD 包装识别加 `CODEX_HUD_CODEX_BIN` 并加层数兜底。
- 第 1 轮评审（D1–D12）后修订：D1 新增 §5.1 C1 跟随 HUD 私有 tmux 服务（本地实验核实服务进程命令行与环境继承）及 R5、R8；D2 主进程链改为“任何带对端的连接”且终点记忆（C2、R4）；D3/D4 重写 adopt-legacy（以旧版为准覆盖、失败删复制件、加 `_enable_pf`/`check_rules`/旧锁/释放旧令牌，R11）；D5 补 release.yml、LICENSE、fakectl.py、ci.yml:56；D6 手册 PATH 迁移与 `--check` 旧目录提示；D7 嵌套标记与跳过 HUD 包装（B、R3）；D8 SIGWINCH 改发链上进程；D9 pyproject 行号；D10 父目录校验；D11 外壳层数 0～3；D12 连接表缺失退化。
