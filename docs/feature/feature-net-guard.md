# claude 网络闸门（claude-net-guard）方案

> 2026-12-17 注记（0.2.0 改名）：包改名为 agent-net-guard（源码 `src/agent_net_guard/`，包装脚本 `data/agent-shim` 装成 claude、codex 两个名字），断网开关改名为 clash-killswitch（程序 `/usr/local/libexec/clash-killswitch/`、标签 `io.github.jakoes-wu.clash-killswitch`、锚点 `com.apple/clash-killswitch`、状态 `/Library/Application Support/clash-killswitch/state/`、设置 `/Library/Application Support/clash-killswitch/config.json`）。文中旧名字是当时的记录，不再回改；改名与 codex 支持见 [改名方案](feature-agent-rename.md)。

> 2026-12-17 注记（公开发布）：文中路径与部署方式是公开前的旧布局。现在源码在 `src/claude_net_guard/`（包装脚本 `data/claude`、看门狗 `guard.py`、状态命令 `killswitch_status.py`、断网开关 `data/killswitch/`），由 `claude-net-guard-setup install-shim` 复制安装；自有服务器名单从看门狗里写死改为 root 设置文件（`killswitch-root config own-server`）；Clash 用户由 `config set-clash-user` 指定。详见 [公开发布方案](feature-public-release.md)。

> 2026-12-11 注记（搬迁）：本方案连同代码、回归脚本已从 `作者的共享配置目录` 迁入独立仓库 `本仓库`（历史随迁）。仓库内位置：脚本 `bin/`、回归 `tests/run.py`、方案 `docs/feature/`。部署位置不变：`包装脚本 claude` 等三个文件现为指向本仓库 `bin/` 的软链（由仓库 `install.sh` 建立），下文出现的 `<安装目录>/...` 均指部署位置；`tests/run.py`、`作者的共享配置目录/playbook/*.md` 已改为仓库内的 `tests/run.py`、`docs/feature/*.md`。

> 2026-10-09 注记：已落地。合规定义按“不得经物理网卡直连、出站不得是 DIRECT”，防护为 L1 启动前检查 + L2 运行期看门狗，违规时暂停、合规后自动恢复，以个人脚本实现，保留应急开关。代码：`包装脚本 claude`、`claude-net-guard`（检查 `check_status`，连接检查 `find_violations`，看门狗主循环 `cmd_watch`）；回归脚本 `tests/run.py`；`~/.zshrc` 第 303–304 行加 PATH（备份 `~/.zshrc.bak.20261009_190341`）。与初稿的两处差异：主进程直连时改用 SIGKILL（见 §5.1）；T7 的对端改用 TEST-NET 地址。

## 1. 背景

用户要求：运行 `claude` 及 `claude-*` 时，网络只能经 Clash 出去；不合规时切断网络并给出提示。

本机实测事实（2026-10-09）：

- 代理内核是 Clash Verge Rev 的 `verge-mihomo`，以 root 服务运行；控制接口是 unix socket `/var/run/clash-verge-service/users/501/verge-mihomo.sock`，属主是当前用户，读取不需要密钥。
- `GET /configs` 返回 `mode`、`tun.enable`、`tun.device`（当前为 `utun1024`，地址 198.18.0.1/30）；`GET /proxies/<名>` 返回节点 `type` 与选择器 `now`；`GET /connections` 每条连接带 `metadata.sourceIP/sourcePort/inboundPort/inboundName` 和 `chains`。
- multi-claude 生成的启动命令把 `HTTPS_PROXY` 设为 `127.0.0.1:7901–7903`，这些端口是 mihomo 的监听器。claude 主进程的连接全部是 `127.0.0.1:<本地端口> -> 127.0.0.1:790x`，mihomo 记录里的 `rule` 为空，出站由监听器直接绑定（`<节点名 1>`、`<节点名 2>`，两者 `type` 都是 `Vless`）。
- 未设代理的连接经 TUN 时，`lsof` 看到的本地地址是 `198.18.0.1`，对端是 fake-ip `198.18.x.x`；物理网卡 `en0` 地址为 <本机 en0 地址>。
- `route -n get 1.1.1.1` 当前出口为 `utun1024`；Clash 配置 `strict-route: false`，程序绑定 `en0` 时可以绕过 TUN。
- `~/.local/bin/claude` 是指向 `~/.local/share/claude/versions/<版本>` 的软链，会随自动更新改指；所有 `claude-*` 启动命令末尾都是 `exec claude`，经 PATH 查找（multi-claude `src/multi_claude/launcher.py:77`）。`~/.zshrc:302` 把 `~/.local/bin` 放到 PATH 前部；交互 zsh 的 `claude` 是别名，展开后同样经 PATH 查找。

## 2. 目标 / 非目标

目标：

1. 启动前检查（L1）：不合规时拒绝启动 claude，打印中文原因。
2. 运行期看门狗（L2）：每秒检查一次；发现不合规就暂停整棵 claude 进程树（SIGSTOP），弹系统通知并在终端写提示；恢复合规后自动继续（SIGCONT）。
3. 覆盖经 PATH 启动的 `claude` 与全部 `claude-*`。

非目标：

- 内核级零窗口断网（pf / Network Extension）。
- 不经 PATH 的 claude：VS Code 扩展自带的二进制、`multi-claude code` 打开的面板、已经在运行的后台 supervisor 及其后台会话。
- 不修改 Clash 配置（包括 `strict-route`）和 multi-claude 仓库代码。

## 3. 假设与约束

- **合规定义**：claude 进程树的每条外连，要么到本机回环地址，要么本地地址是 TUN 地址；凡本地地址是其它网卡地址（en0 等物理网卡、其它 VPN 的 utun）且对端是公网地址的，算“物理网卡直连”。凡能在 mihomo `/connections` 里按源端口对上的连接，其 `chains[0]`（实际出站节点）的类型不得是 `Direct` / `Reject`。
- **对端放行网段**（不算公网）：127.0.0.0/8、10.0.0.0/8、172.16.0.0/12、192.168.0.0/16、169.254.0.0/16、::1、fe80::/10、fc00::/7。局域网设备都在私网段内，经物理网卡直连属正常。
- **自有服务器放行**（2026-10-31 用户决定）：对端落在 Clash `tun.route-exclude-address` 里的单台主机（/32、/128）也放行，每轮从 mihomo 运行中的 `/configs` 读取；整机断网开关（A）取的是同一个配置项，但读的是配置文件 `clash-verge.yaml`，还会并入节点 IP。这些地址由 Clash 全局扩展脚本 `Script.js` 的 DIRECT-IPS 段设为直连、不进 TUN，claude 连它们只能走物理网卡；放行前，claude 里对这些服务器的 ssh 会在握手中途被当成“物理网卡直连”杀掉（退出 137，ownexit `status` 报 `reason=hostkey-probe`）。名单里的网段（如 `0.0.0.0/0`）不放行，照旧算违规。对端还必须在看门狗写死的固定名单 `OWN_SERVER_IPS`（192.0.2.90、198.51.100.40、192.0.2.169、192.0.2.136）里：Clash 运行中的配置 claude 同一用户就能改，两份都有才放行；新增直连服务器时两处都要改。只对新启动的 claude 会话生效，已在跑的看门狗进程仍是旧代码。
- 回环连接如果连到的不是 mihomo 端口（本地 MCP、IDE 桥接），一律放行，不追查。
- 运行环境：macOS 自带 `/usr/bin/python3`（3.9.6，导入 json 约 60 ms）、`lsof`、`route`、`osascript`；看门狗只用 Python 标准库，经 unix socket 直接访问控制接口，不依赖 curl / jq。
- 控制接口路径默认 `/var/run/clash-verge-service/users/$UID/verge-mihomo.sock`，可用环境变量 `CLAUDE_NET_GUARD_SOCK` 覆盖（测试用假控制接口也走这里）。

## 4. 涉及模块

| 区域 | 位置 | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| 包装脚本 | `包装脚本 claude` | 新增 | POSIX sh：找到真正的 claude、L1 检查、后台起看门狗、前台运行 claude、透传退出码 |
| 检查与看门狗 | `claude-net-guard` | 新增 | `/usr/bin/python3` 脚本，子命令 `check`、`watch --root PID`、`-h` |
| 假控制接口 | `tests/fakectl.py` | 新增 | 测试用：在 unix socket 上模拟 mihomo 的 `/configs`、`/proxies`、`/connections`，状态从 JSON 文件读取并可热改 |
| PATH | `~/.zshrc:302` 之后 | 新增一行 | `export PATH="<安装目录>:$PATH"`；改前先备份为 `~/.zshrc.bak.<时间戳>` |
| 回归脚本 | `tests/run.py` | 新增 | 自动跑 §8 中可用假控制接口完成的各项 |
| 日志 | `~/Library/Logs/claude-net-guard.log` | 运行时生成 | 每次暂停、恢复、拒绝启动、结束进程各一行 |

## 5. 方案

### 5.1 实现要点

**包装脚本 `claude`（POSIX sh）**

1. 遍历 PATH，取第一个“不是本脚本所在目录”的可执行 `claude` 作为真正的 claude；找不到就报错并返回 127。
2. `CLAUDE_NET_GUARD=off` 时，向 stderr 打印醒目的“已关闭网络闸门”警告，直接 `exec` 真正的 claude（作为 Clash 本身故障时运行 `claude update` 等命令的应急出口）。
3. 运行 `claude-net-guard check`；不通过就原样输出原因并返回 75。
4. `trap ':' INT`：用户按 Ctrl-C 时，信号会发给整个前台进程组，claude 自己处理；包装脚本只是不退出。注意用“空处理函数”而不是忽略信号，因为忽略状态会经 exec 继承给子进程。`trap 'pkill -TERM -P $$' TERM HUP`：转发给子进程。
5. `claude-net-guard watch --root $$ &` 起看门狗。非交互 sh 的后台任务 stdin 指向 /dev/null，且自动忽略 SIGINT，正合适。
6. **在前台运行**真正的 claude（不用 exec，也不用 `&`），然后 `rc=$?`、结束看门狗、`exit $rc`。

为什么不能直接 exec：2026-10-09 在伪终端里实测，如果 claude 是交互 zsh 的直接子进程，看门狗发 SIGSTOP 后 zsh 会报 `suspended` 并收回终端，SIGCONT 也回不到前台。改成 sh 在前台等待 claude 后，SIGSTOP / SIGCONT 不会惊动 zsh；Ctrl-C 后子进程以 130 退出，并透传给 zsh（`$?=130`）。实验脚本是本会话 scratchpad 里的 `jobtest2.py`，编码时转为回归 T6。

**`claude-net-guard check`（L1，每一项失败都给出中文原因）**

- C1：控制接口能连上，且 `/configs` 返回合法 JSON。失败原因示例：“连不上 Clash 控制接口（<路径>），请确认 Clash Verge 已运行”。
- C2：`tun.enable` 为 true；`tun.device` 网卡存在且处于 UP 状态。
- C3：`route -n get 1.1.1.1` 的出口网卡等于 `tun.device`（探测 IP 可用 `CLAUDE_NET_GUARD_PROBE_IP` 覆盖）。
- C4：`mode` 不是 `direct`。`mode` 为 `global` 时，从 `GLOBAL` 沿选择器 `now` 解析到叶子节点，其类型不得是 `Direct` / `Reject`。`rule` 模式在这一步放行，由 L2 逐连接检查。
- C5：环境里的 `HTTPS_PROXY` / `https_proxy`（以 `https_proxy` 为准时同样处理）如果指向回环地址，该端口必须能连上。

检查全部通过返回 0，否则返回 1。

**`claude-net-guard watch --root PID`（L2）**

每 1 秒执行一轮：

1. 用 `ps -A -o pid=,ppid=,stat=` 求 root 的全部后代，排除看门狗自身及其子进程。root 已退出则看门狗退出。
2. 状态检查：重跑 C1–C4。
3. 连接检查：对后代进程运行 `lsof -nP -a -p <pids> -i`，取 TCP ESTABLISHED 和带 `->` 的 UDP。
   - 本地地址不是回环也不是 TUN 地址、且对端不在放行网段内的，记为“物理网卡直连”，并记下所属进程。
   - 能在 `/connections` 里按“源地址 + 源端口”对上的，取 `chains[0]`，用 `/proxies` 查类型；`Direct` / `Reject` 记为“出站为 DIRECT”。
4. 处置：
   - **状态不合规**（C1–C4 任一失败）：如果尚未暂停，就对全部后代进程 SIGSTOP。
   - **物理网卡直连**：所属进程如果不是 claude 主进程（root 的直接子进程），就对它 SIGKILL，因为被暂停的进程无法关闭已建立的直连，直连又会一直走物理网卡，暂停后无法恢复；所属进程如果就是 claude 主进程，就对整棵进程树 SIGKILL，并提示用 `claude --resume` 继续该会话。不用 SIGTERM，是因为被暂停的进程要先恢复才能处理 SIGTERM，恢复的那一刻它还会继续发数据。
   - **出站为 DIRECT**：通过控制接口 `DELETE /connections/<id>` 断开该连接，然后暂停。
   - 每次处置：写日志，`osascript` 弹通知，向 `/dev/tty` 写一行“`[claude-net-guard] 已暂停 claude（PID …）：<原因>；恢复合规后自动继续`”，并响一次终端提示音。
5. 恢复：处于暂停时，连续 2 轮检查全部合规，就对全部后代 SIGCONT，对 claude 主进程发 SIGWINCH 促使界面重绘，再写一行“已恢复”并弹通知。
6. 失败即关闭：一轮检查里出现未预期的异常，按“状态不合规”处理（暂停），并把异常写进日志。

### 5.2 接口变更

- 新增命令：`claude-net-guard check`、`claude-net-guard watch --root PID`、`claude-net-guard -h`。
- 新增环境变量：`CLAUDE_NET_GUARD=off`（关闭闸门并告警）、`CLAUDE_NET_GUARD_SOCK`（控制接口路径）、`CLAUDE_NET_GUARD_PROBE_IP`（C3 探测 IP）、`CLAUDE_NET_GUARD_INTERVAL`（轮询间隔，默认 1 秒，仅供测试调小）。
- 行为变化：`claude` 被包装后，进程树多一层 `sh` 和一个看门狗；拒绝启动时返回 75。
- 不涉及 `docs/reference/*`，无 reference 回补项。

## 6. 备选方案与决策

- 直接 exec 加看门狗：被实测否决（会触发交互 shell 的作业控制）。
- 只靠 `GLOBAL.now` 加 mode 判定：否决。claude 主流量走监听器绑定的出站，不受 mode 和 GLOBAL 影响；必须逐连接看 `chains`。
- pf 内核断网：用户选择不做（L3）。

## 7. 影响分析

- **启动链**：所有经 PATH 的 `claude` 调用（交互、`-p`、`claude mcp`、multi-claude 的 `run` / `mcp` 等子命令）都会多一次 L1 检查，约 0.1–0.3 秒（Python 启动、socket 请求、route）。
- **进程关系**：claude 不再是交互 shell 的直接子进程。multi-claude 的占用检查按进程名 `claude` 识别，不受影响；`$$` 不再等于 claude PID，依赖这一点的脚本目前在本机未发现。
- **信号**：Ctrl-C 由 claude 自己处理；Ctrl-Z 会同时暂停 sh 和 claude，`fg` 后一起继续；关闭终端（HUP）会转发给子进程，看门狗随 root 退出。
- **资源**：每秒一次 ps + lsof（实测约 50 ms）+ 3 次 socket 请求；每个会话一个看门狗，CPU 预计 <2%。
- **自动更新**：真正的 claude 每次启动时动态查找，软链改指后仍然可用。
- **漏洞窗口**：两次检查之间（≤1 秒）新建的直连或 DIRECT 连接，在被发现前已经发出数据；监听器如果被改成绑定 DIRECT，第一批请求同样会在窗口内出去。
- **覆盖不到**：见非目标；子进程如果脱离进程树（被 launchd 收养），也不在检查范围。
- **非 zsh 入口**：从 IDE 终端、tmux 新开的 shell 都会读 `~/.zshrc`，同样生效；GUI 直接拉起的进程不读 `~/.zshrc`。

## 8. 回归测试

multi-claude 或 Claude Code 升级后，运行 `/usr/bin/python3 tests/run.py`（仓库根目录下）全量回归即可（含 T15）。

测试默认使用假控制接口（`claude-net-guard-fakectl` + `CLAUDE_NET_GUARD_SOCK`），以及排在包装脚本之后的假 claude（一个打印 PID 后睡眠的脚本），不动真实的 Clash。T1、T9、T10、T11、T13 用真实环境。

| 编号 | 场景 | 判据 |
| ---- | ---- | ---- |
| T1 | 真实环境合规：`claude-<账号> -p "回复 ok"` | 正常输出；运行期间 `ps` 能看到看门狗；结束后看门狗退出 |
| T2 | 假接口 `tun.enable=false` 启动 | 返回 75，stderr 有“TUN 未开启” |
| T3 | 假接口 `mode=direct`；以及 `mode=global` 且 GLOBAL 叶子为 DIRECT | 都返回 75，原因分别正确 |
| T4 | `CLAUDE_NET_GUARD_SOCK` 指向不存在的路径 | 返回 75，提示连不上控制接口 |
| T5 | 运行中把假接口改成 `tun.enable=false` | 2 秒内假 claude 状态变成 `T`，日志与 tty 有暂停提示；改回后 3 秒内恢复 `S`，日志有“已恢复” |
| T6 | 伪终端里交互 zsh 运行包装脚本 + 假 claude，期间触发暂停与恢复，再按 Ctrl-C | zsh 不出现 `suspended`；退出码 130 透传 |
| T7 | 假 claude 内用 `curl --interface en0` 连 TEST-NET 地址 198.51.100.1（不在放行网段，又不属于任何真实服务，不会暴露本机 IP） | 1–2 秒内该 curl 被结束，日志记“物理网卡直连 + PID”；假 claude 继续运行 |
| T8 | 假接口在 `/connections` 返回一条源端口与假 claude 连接一致、`chains[0]` 为 DIRECT 的记录 | 看门狗调用了 DELETE（假接口记录到请求）并暂停 |
| T9 | 真实环境运行 `claude-<账号> --version`，以及别名 `claude --version` | 都经过包装脚本（日志或 `ps` 可见），输出版本号 |
| T10 | 把假“真 claude”放到另一个 PATH 目录，并让 `~/.local/bin/claude` 软链改指 | 包装脚本找到正确目标，不递归调用自己 |
| T11 | 会话内 Bash 工具运行 `claude -p` | 嵌套会话也有自己的看门狗，结束后无残留 |
| T12 | 关闭终端窗口（向 sh 发 HUP） | 假 claude 与看门狗都退出，无孤儿进程 |
| T13 | 真实会话运行 10 分钟 | 看门狗 CPU 占用 <2%，无误报暂停 |
| T14 | `CLAUDE_NET_GUARD=off claude --version` | 有警告，正常运行，无看门狗 |
| T15 | multi-claude 升级后自查：受管启动命令（含 claude-auto）末行仍是按名字 `exec claude`、不改 PATH / `CLAUDE_NET_GUARD*`；假接口设 TUN 关闭，逐个运行 `<启动命令> --version` 与 `multi-claude run <账号> -- claude --version` | 静态检查无问题；全部返回 75（返回 0 说明绕过了包装脚本，闸门已失效） |

## 9. 日志 / 观测点

- `~/Library/Logs/claude-net-guard.log`，前缀 `[claude-net-guard]`，每行带时间、root PID、动作（refuse / pause / resume / kill / term / error）、原因、相关进程 PID 与连接（本地地址 -> 对端、`chains`）。
- 终端：`/dev/tty` 上的一行中文提示；系统通知标题“claude 网络闸门”。
- 查看看门狗：`pgrep -fl '[c]laude-net-guard watch'`。
- 看门狗退出时进程树如果还在暂停（例如暂停中关了终端），会对整棵树 SIGKILL，日志记 `kill_session`。
