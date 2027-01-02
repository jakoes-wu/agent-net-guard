# claude 网络闸门：整机断网开关与看门狗即时触发方案

> 2026-12-17 注记（0.2.0 改名）：包改名为 agent-net-guard（源码 `src/agent_net_guard/`，包装脚本 `data/agent-shim` 装成 claude、codex 两个名字），断网开关改名为 clash-killswitch（程序 `/usr/local/libexec/clash-killswitch/`、标签 `io.github.jakoes-wu.clash-killswitch`、锚点 `com.apple/clash-killswitch`、状态 `/Library/Application Support/clash-killswitch/state/`、设置 `/Library/Application Support/clash-killswitch/config.json`）。文中旧名字是当时的记录，不再回改；改名与 codex 支持见 [改名方案](feature-agent-rename.md)。

> 2026-12-17 注记（公开发布）：文中路径与部署方式是公开前的旧布局。现在源码在 `src/claude_net_guard/`（包装脚本 `data/claude`、看门狗 `guard.py`、状态命令 `killswitch_status.py`、断网开关 `data/killswitch/`），由 `claude-net-guard-setup install-shim` 复制安装；自有服务器名单从看门狗里写死改为 root 设置文件（`killswitch-root config own-server`）；Clash 用户由 `config set-clash-user` 指定。详见 [公开发布方案](feature-public-release.md)。

> 2026-12-11 注记（搬迁）：本方案连同代码、回归脚本已从 `作者的共享配置目录` 迁入独立仓库 `本仓库`（历史随迁）。仓库内位置：脚本 `bin/`、回归 `tests/run.py`、方案 `docs/feature/`。部署位置不变：`包装脚本 claude` 等三个文件现为指向本仓库 `bin/` 的软链（由仓库 `install.sh` 建立），下文出现的 `<安装目录>/...` 均指部署位置；`tests/run.py`、`作者的共享配置目录/playbook/*.md` 已改为仓库内的 `tests/run.py`、`docs/feature/*.md`。

> 2026-12-11 注记（A 修订）：用户 12-11 决定开工做 A，并定：① VPN A、VPN B 两个 VPN 的服务器地址放行，每条带备注；② 192.0.2.221（Clash 直连名单新增、用途待用户回忆）先以停用条目写入，用户想起来后手工打开，看门狗名单同样以注释写入（**2026-12-12 预检确认它就是 VPN A 的服务器**，按决定 ① 改为额外名单默认启用、带备注；看门狗名单保持注释，见 §7；用户 12-12 确认“192.0.2.221 是 VPN A，那它是要放行的”）；①′ 用户 12-12 定：VPN B（连接地址 `vpn-b.example.com`，域名）不常用，不放行、直接忽略：A 打开时 VPN B 连不上，需要用时先 `off`；③ 实测（§10）、回归、安装等用户通知后再做（有其它会话在用本机网络）。本次修订：按 12-11 现状更新 §1、§3 事实；新增手工维护的额外名单 `allow-extra.conf` 与子命令 `allow-extra`（§5.1）；自检发现 Clash 名单里有地址不在放行名单时由看门狗提醒（§5.1、§5.2）；安装源改为本仓库 `killswitch/`，安装脚本改名 `install-root.sh`（与仓库根目录的部署脚本 `install.sh` 区分）；B 已实施，§4 中 B 的行收为一行；新增 §10 Q4。

> 2026-10-26 注记：方案待用户确认，代码未动。用户已定：看门狗（B）常开，整机断网开关（A）单独开关、互不替代；先写文档，确认后再改。已过独立设计评审第 1 轮（3 高 6 中 6 低）、第 2 轮（0 高 4 中 4 低）、第 3 轮（1 高 3 中 6 低）、第 4 轮（1 高 5 中 4 低）、第 5 轮（0 高 3 中 5 低）、第 6 轮（0 高 2 中 5 低），均已按评审修订；第 7 轮（0 高 0 中 6 低）收敛，判定达到可编码标准，6 条低级问题已一并修订。
>
> 2026-10-26 注记（实施状态）：用户选“只做看门狗即时触发”，B 已编码（`claude-net-guard` 的 `find_mihomo_pid` / `RouteWatcher` / `EventWaiter.wait_for_event` / `quick_check` / `read_killswitch_alert` 与 `cmd_watch` 主循环；B5 的状态提醒一并实现，状态文件不存在时不起作用），`run.py` 22 项（原 14 项 + B1a/B1b/B1c/B2/B3/B7/B5a/B5b）全部通过，B4 真实环境实测见 §5.1。A 暂缓，留待用户再发起（需用户在场做 §10 Q1–Q3）。代码未提交。

## 1. 背景

现有闸门（`feature-net-guard.md`）由包装脚本 `包装脚本 claude` 与看门狗 `claude-net-guard` 组成。（本段为 B 实施前的现状，行号已过时。）看门狗每轮检查后 `time.sleep(args.interval)`（`claude-net-guard:408`；默认 1 s，常量 `:38`，可由环境变量 `CLAUDE_NET_GUARD_INTERVAL` 覆盖，`:441`；回归脚本 `run.py:27` 设为 0.3），违规时 SIGSTOP 暂停 claude 进程树。

2026-10-26 核实的现状：

- claude 主流量经启动命令里的 `HTTPS_PROXY=http://127.0.0.1:7901`（`~/.local/bin/claude-<账号>`）进入 mihomo 的专用入口。该入口在 `clash-verge.yaml:13-19` 绑定节点 `<节点名>`。Clash 退出时 7901 无人监听，主流量连接失败，不会改走物理网卡。
- claude 运行的子命令若不认代理环境变量，走 TUN（`utun1024`，`auto-route: true`，`strict-route: false`）：
  - Clash 被切成直连模式或全局选 DIRECT：这类流量经 mihomo 直连出站，看门狗下一轮（≤1 s + 一轮检查耗时）才发现。
  - Clash 内核退出：TUN 与路由消失，默认路由回到 `en0`（网关 <局域网网关>），这类流量直接走物理网卡，同样要等下一轮。
- 用户要求：这两种情况都要拦住，不让 claude 访问公网。
- 2026-12-11 补充核实：本机另有两个 VPN 客户端，它们要连外网上的服务器。Clash 正常时，除 `route-exclude-address` 外的公网都被路由进 utun1024（`netstat -rn -f inet` 已核，走 <局域网网关> 的只有 default），所以它们的外连**很可能经 TUN、A 不拦**；Clash 退出后才会走物理网卡而被拦。它们是否绑定物理网卡（绑定则 Clash 正常时也被拦）以 root 运行、免 sudo 查不到，留 §10 Q4 实测。额外名单放行其服务器地址后，两种情况都能连：
  - VPN A（VPN A 的客户端进程，以 root 运行，配置 `network.toml` 普通用户不可读），虚拟网卡 `utun4`、地址 <VPN 内网地址>；VPN 内网主机 的 VPN 内网网段走它（`route -n get <VPN 内网主机>` 出口为 utun4）。
  - VPN B（VPN B 的客户端，服务进程常驻），连接时才建隧道。用户 12-12 定：VPN B（连接地址 `vpn-b.example.com`，域名）不常用，不放行、直接忽略（见开头注记）。
  - 两者的服务器地址未查到（§10 Q4）。隧道里面的流量去 <VPN 内网网段>、<另一私网网段> 等私网，属已放行网段。

## 2. 目标 / 非目标

目标：

1. **A 整机断网开关**：打开时，除回环与 Clash 的 TUN 网卡外，所有网卡上只放行“连代理节点、局域网、Clash 配置里排除在 TUN 外的地址、用户手工维护的额外地址（两个 VPN 的服务器，每条带备注）、基础网络维持流量”，其余出站包一律丢弃。Clash 退出或被切成直连时零空档。开关状态跨重启保持。
2. **B 看门狗即时触发**：Clash 内核退出、路由真实变化时立即检查并暂停，不再等满 1 秒。B 与 A 并存、始终生效。
3. A 意图为开但规则失效、或守护进程停止自检时，看门狗弹通知提醒。
4. 额外名单里的条目可以停用：停用的地址即使在 Clash 直连名单里也不放行，用户经 sudo 子命令手工启用。首次生成名单时 192.0.2.221（VPN A 服务器，12-12 预检确认）以启用条目写入。
5. Clash 名单（节点地址、直连名单）里出现放行名单之外的地址时（换了节点或加了直连服务器却没刷新名单），看门狗弹通知提醒执行 `reload`；A 打开时这些地址连不上，换节点后不刷新会整机断网。

非目标：

- 不按进程区分流量（A 管整机，不只 claude）。
- 不改 Clash 配置，不处理 Clash 自身稳定性。
- 不处理“多个看门狗重复通知”（另行处理）。

## 3. 假设与约束

- macOS 自带 pf。`/etc/pf.conf` 含 `anchor "com.apple/*"`，开机由 `/System/Library/LaunchDaemons/com.apple.pfctl.plist`（`RunAtLoad`）执行 `pfctl -f /etc/pf.conf`，所以开机后主规则集里有这个引用点。**假设放在 `com.apple/` 下的子锚点会被求值**，因此不改 `/etc/pf.conf`。该假设须在实施第一步实测（§10 Q1）。
- pf 不按程序名过滤；按用户过滤（`user root`）macOS 是否支持未核实，本方案不依赖它。
- `/dev/pf` 只有 root 可读写。看门狗（普通用户）无法直接查询 pf，只能读 root 守护进程写出的状态文件。
- 节点 `server` 当前全是 IPv4（2026-12-11 核：17 个节点项，去重为 198.51.100.87、198.51.100.40；ownexit 计划停用 198.51.100.87）；`route-exclude-address` 为 192.0.2.136、192.0.2.90、198.51.100.40、192.0.2.169、192.0.2.221（均 /32，与 Clash 扩展脚本 `Script.js` 的 `DIRECT_IPS` 一致；192.0.2.221 由用户决定首次停用）。不支持域名节点：出现域名时 `reload` 报错并要求用户手工给出 IP。
- **安全约束**（claude 会话以用户 <用户> 身份运行，凡该用户可写的东西都视为不可信）：
  - root 执行的脚本、规则、状态、令牌全部放 root 所有、普通用户不可写的目录。`/usr/local` 本身为 root:wheel 755，但其下 `bin`、`lib`、`sbin` 归 <用户>（已核），所以安装时新建 `/usr/local/libexec/claude-killswitch` 并核对它与 `/usr/local/libexec` 都归 root、其他用户不可写；不满足则拒绝安装。`/usr/local/libexec` 本机当前不存在（已核），<用户> 无法在 root 所有的 `/usr/local` 下抢先建它；不存在时由安装脚本以 root:wheel 755 创建。
  - 所有以 root 执行的程序与脚本（`killswitch-root`、`install-root.sh`）都不信任调用者的环境。`install-root.sh` 第一行起执行 `PATH=/usr/bin:/bin:/usr/sbin:/sbin; export PATH; umask 022`，所有命令写绝对路径（本机 `/opt/homebrew/bin` 为普通用户所有且 777、`/usr/local/bin` 归 <用户>，均排在 `/usr/bin` 前，已核）。`killswitch-root`：首行 `#!/Library/Developer/CommandLineTools/usr/bin/python3 -I`。不用 `/usr/bin/python3`：它是 xcrun 垫片，会按环境变量 `DEVELOPER_DIR` 选解释器（本机实测 `DEVELOPER_DIR=/nonexistent /usr/bin/python3 -I` 报 `missing DEVELOPER_DIR path`），`-I` 管不到这一层。该路径是指向 `../../Library/Frameworks/Python3.framework/Versions/3.9/bin/python3` 的符号链接，链上各级当前都归 root:wheel（已核）；安装时逐级核对整条链（每个目录与最终文件）归 root 且组和其他人不可写，不满足拒绝安装。`-I` 不加载用户包目录和当前目录；程序启动第一步清空 `os.environ`，只放回固定 PATH；临时文件只写到状态目录（root 700），不用 `tempfile` 默认目录；外部命令一律写绝对路径（`/sbin/pfctl` 等），子进程环境只传 `PATH=/usr/bin:/bin:/usr/sbin:/sbin`；`clash-verge.yaml` 路径写死为 `/Users/<用户>/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev/clash-verge.yaml`，不用 `~` 或 `$HOME`。sudo 是否保留用户 PATH / HOME 未核实（`/etc/sudoers` 普通用户不可读），按“会保留”设计。
  - 本仓库（`本仓库`，<用户> 可写）下的文件只作安装源，不以 root 原地执行。安装分两步（§5.1 安装）：先把源文件内容以“普通用户读、root 写新文件”的方式放进 root 所有的暂存目录（不用 `ditto` / `cp -p`：本机实测 `ditto`，含 `--noacl`，都会把源文件的访问控制列表和符号链接原样带过去，`chmod -R go-w` 清不掉访问控制列表），用户通读、算哈希的对象是暂存副本，最后执行的也是暂存目录里的 `install-root.sh`，这样“看过的”与“执行的”是同一份、claude 会话无法中途调包。所有涉及 sudo 的命令在干净的 shell 里输入：先执行 `/bin/zsh -f`（不加载 `~/.zshrc`、`~/.zprofile`，二者归普通用户可写，已核），再用绝对路径 `/usr/bin/sudo`、`/usr/bin/shasum`、`/usr/bin/less`，避免别名或函数劫持命令、截获 sudo 密码。安装脚本只做“建目录、复制、改属主与权限、加载守护进程”，尽量短，便于人工通读。残余风险见 §7。
  - `clash-verge.yaml`（<用户> 644，已核）是不可信输入：不自动跟随，名单只在用户经 sudo 执行 `reload` 并确认差异后更新。
  - 禁止为本功能配置 sudo 免密（NOPASSWD）。当前 `sudo -n true` 返回“需要密码”（已核）。
  - 额外名单 `allow-extra.conf` 放状态目录（root 700），只经 `sudo killswitch-root allow-extra …` 修改，不提供“sudo 打开编辑器改文件”的用法：sudo 下的编辑器可能加载用户可写的配置（如 `~/.vimrc`），等于让 claude 会话以 root 执行代码。

## 4. 涉及模块

| 区域 | 位置（基线） | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| root 侧程序源 | `本仓库/killswitch/killswitch-root` | 新增 | Python 脚本，首行 `#!/Library/Developer/CommandLineTools/usr/bin/python3 -I`（见 §3，不得用 `/usr/bin/python3`），子命令见 §5.1；安装后在 root 目录执行 |
| 守护进程描述源 | `本仓库/killswitch/com.claude.killswitch.plist` | 新增 | LaunchDaemon：`RunAtLoad` + `StartInterval` 10 s，执行 `killswitch-root selfcheck` |
| 安装脚本源 | `本仓库/killswitch/install-root.sh` | 新增 | 从暂存目录（root 所有）复制到 root 目录、核属主与解释器链、`launchctl bootstrap`；流程见 §5.1 安装。卸载不在这里，由已安装的 `killswitch-root uninstall` 负责 |
| 只读状态命令 | 本仓库 `bin/claude-killswitch` | 新增 | 只有 `status` 与 `-h`，读状态文件，不调 sudo |
| 安装位置 | `/usr/local/libexec/claude-killswitch/`（root:wheel 755） | 新增 | 放 `killswitch-root`、生成的规则文件 |
| 守护进程 | `/Library/LaunchDaemons/com.claude.killswitch.plist` | 新增 | 安装脚本复制 |
| 状态 | `/Library/Application Support/claude-killswitch/`（root 700） | 新增 | `intent`（on/off）、`allow.json`（已确认名单）、`allow-extra.conf`（手工额外名单，root 600）、`token`（pf 令牌）、`lock`（子命令互斥锁）、`expected-rules`（期望规则条数）、`selfcheck-note`（2b 日志去重）、`scan-last`（2b 防抖）、`scan-pid`（2b 读取子进程） |
| 对外状态 | `/var/run/claude-killswitch.status`（root 写、644） | 新增 | 一行 JSON，见 §5.2 |
| 看门狗即时触发（B） | `bin/claude-net-guard` | 已实施（`e67dbd7`） | 本次不改 |
| 看门狗自有服务器名单 | `bin/claude-net-guard:58-62`（`OWN_SERVER_IPS`） | 修改（仅注释） | 加一行注释掉的 `192.0.2.221` 及说明（VPN A 服务器，连它的不是 claude，无需放行），行为不变 |
| 看门狗 A 状态提醒 | `bin/claude-net-guard:355-376`（`read_killswitch_alert`） | 修改 | 按 broken → 陈旧 → 名单提醒的顺序返回一个原因及其类别（§5.1） |
| 看门狗主循环提醒处 | `bin/claude-net-guard:760-766` | 修改 | 按类别记 `killswitch_broken` 或 `killswitch_notice`，通知前缀相应区分 |
| 部署清单 | 仓库 `install.sh:54`（`files=`） | 修改 | 加入 `claude-killswitch` |
| 回归脚本 | `tests/run.py:465-466`（B5 用例表） | 新增用例 | B5c：状态文件带 `unlisted` 时提醒、不暂停 |
| 单元测试 | `tests/test_killswitch.py` | 新增 | 免 sudo 测 `killswitch-root` 的解析、合并、规则生成（U1–U6，§8） |

## 5. 方案

### 5.1 实现要点

**A：pf 锚点规则（`com.apple/claude-killswitch`，由 `killswitch-root` 生成）**

```text
table <ks_lan>     const { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16, 224.0.0.0/4, 255.255.255.255 }
table <ks_v6_ok>   const { fe80::/10, ff00::/8 }
table <ks_allow>   const { <allow.json 中已确认的 IPv4 主机地址> }

block drop out quick inet proto udp to 198.51.100.1 port 9     # 自检探针：确认锚点确实被执行
pass  out quick on lo0 no state                                 # 回环不建状态，见下
pass  out quick on <TUN 网卡名，取自 allow.json 中的 device，须匹配 ^utun[0-9]+$>
pass  out quick inet proto udp from any port 68 to any port 67 # DHCP
pass  out quick inet to <ks_lan> no state                      # 0.4.2 起不建状态，见下
pass  out quick inet to <ks_allow>
pass  out quick inet6 to <ks_v6_ok> no state
block drop out quick inet all
block drop out quick inet6 all
```

- 回环一条必须写 `no state`（2026-12-12 实测）：带默认 `keep state` 时，连 127.0.0.1 的 Clash 代理端口（7900–7904 实测）全部超时（原因推断为本机连本机的包先“出”后“进” lo0、“进”的一次被判状态不符丢弃，未读 pf 源码或抓包证实），claude 报接口错误、新会话被看门狗拒绝启动；改 `no state` 后 0.03 s 连通。脚本与输出见 `作者本机的实测目录 diag-lo0.sh`、`diag-lo0-out.txt`。
- 内网两条 0.4.2 起也写 `no state`：默认写法只认本机主动发起的连接，别的设备连进来时本机的应答被拦、对方一直超时。见 [修复方案](../bugfix/fix-killswitch-lan-inbound.md)。
- 不再按“物理网卡列表”展开，改为“除回环和 Clash 的 TUN 外一律受限”。新插的 USB 网卡、iPhone 共享网络立即受限，没有空档。其它 VPN 的 utun 也受限（见 §7）。
- 原草案的 IPv6 写法 `to ! { fe80::/10, ff00::/8 }` 在本机 `pfctl -nvf -` 报 `syntax error`（已核），改为表 `<ks_v6_ok>`，该写法可解析（已核）。`<ks_allow>` 只放 IPv4，因为 Clash `ipv6: false`、节点全是 IPv4。
- 直连模式下 mihomo 从物理网卡直连任意公网 IP，不在 `<ks_allow>` 里的全部被丢弃，因此“误改成直连”也被拦住。

**A：额外名单 `allow-extra.conf`（状态目录内，root 600）**

- 格式：每行一条“`<IPv4> <备注>`”；行首 `#` 后（可隔空格）紧跟 IPv4 的是停用条目；其余以 `#` 开头的行是注释；空行忽略。地址校验同 `reload` 第 2 步（单个公网 IPv4 主机地址，裸地址或 /32）；备注是地址后的剩余文字，去掉首尾空白，只允许可打印字符、不超过 120 字；同一地址只能出现一次。任何一行不合格，读取它的命令整体报错、不更新名单（自检则记日志、沿用当前名单）。
- 合并：放行名单 = Clash 节点地址 ∪ `route-exclude-address` 单主机 ∪ 额外名单启用条目 − 额外名单停用条目。总数上限 32 不变。停用条目恰好是当前 Clash 节点地址时，`reload` 打印警告（A 打开时该节点连不上）但照常执行。
- 子命令 `allow-extra`（`sudo killswitch-root allow-extra …`）：`list` 打印全部条目（启用 / 停用、备注）；`add <IPv4> <备注>` 新增启用条目，已存在报错；`enable <IPv4>` / `disable <IPv4>` 切换启用 / 停用，地址不存在报错。改完不自动生效，打印“请运行 `sudo /usr/local/libexec/claude-killswitch/killswitch-root reload` 生效”。持锁写入（与其它子命令同一把锁），写临时文件、`fsync` 后原子替换，再 `fsync` 所在目录，避免替换后断电丢改动。改了却没 `reload` 时，自检把状态 `extra_pending` 置 true，`claude-killswitch status` 提示。
- 首次生成：文件不存在时一律按默认内容读取；`on`、`reload` 确认生效、`allow-extra add|enable|disable` 时把默认内容写盘（`reload` 无变化、`allow-extra list` 只读不写；不在安装脚本里写，安装脚本保持只做复制）：

```text
# claude-killswitch 额外放行名单：每行“地址 备注”；行首加 # 的地址为停用（即使在 Clash 直连名单里也不放行）。
# 只用 sudo killswitch-root allow-extra add|enable|disable 修改，改完运行 reload 生效。
192.0.2.221 VPN A 服务器（tcp <端口>，VPN 内网网段 VPN 内网网段；2026-12-12 预检确认，经本机网卡直连、不经 Clash）
```

- VPN A 服务器 192.0.2.221 已作为默认启用条目写入（见上）。VPN B 按用户 12-12 决定不放行；以后要放行，先解析 `vpn-b.example.com` 当前地址，再 `allow-extra add <地址> "VPN B"`。

**A：root 侧程序 `killswitch-root`（用户执行 `sudo /usr/local/libexec/claude-killswitch/killswitch-root <子命令>`）**

- `reload`：
  1. 打开 `clash-verge.yaml` 时用 `O_RDONLY | O_NOFOLLOW | O_NONBLOCK`，`fstat` 校验是普通文件、不超过 1 MiB、只有一个链接名（`st_nlink == 1`）且属主 uid 为 501（<用户>），不满足则报错（该文件 <用户> 可写，可能被换成指向 FIFO 或 `/dev/zero` 的链接，或硬链接到 <用户> 本读不到的文件）。按段读取（无 PyYAML，用逐行状态机：以“行首无缩进的 `key:`”切分顶层段）：只取顶层 `proxies:` 段内各节点那一层的 `server:` 值（节点列表项 `- ` 之后键所在的列；`alpn` 这类节点内更深的列表不算新节点），proxies 段里出现行内写法（`proxies: [...]`、`- {…, server: …}`）或嵌套键下的 `server:` 一律报错，不跳过也不误收；以及顶层 `tun:` 段内 `route-exclude-address:` 下的列表项和 `device:` 值；其它段一律忽略。本机该文件 `dns:` 段 `fallback-filter.ipcidr`（`:126-128`）有 `240.0.0.0/4`、`0.0.0.0/32`，不得被读入。
  2. 逐项校验：任何 `server:` 的值不是 IPv4 字面量（如域名）即报错，不跳过；只接受单个公网 IPv4 主机地址（裸地址或 /32），拒绝其它前缀长度、私有 / 保留 / 组播地址、`0.0.0.0`、域名；一个节点都没读到也报错（多半是配置格式变了，照样生效会让 Clash 连不上任何节点）；总数上限 32；`device` 须匹配 `^utun[0-9]+$`。任一项不合格则整体报错，不更新。
  3. 读额外名单（不存在时按默认内容参与计算，默认文件在取锁后写入），按上面的合并规则算出新名单，与当前 `allow.json` 比较，打印新增 / 删除的地址（各带来源：节点 / Clash 直连 / 额外名单备注）、被停用条目挡掉的地址与网卡名，用户输入 `yes` 才写入 `allow.json`。第 1–3 步的解析、比较、等用户确认都在锁外进行（避免用户停在确认提示时长时间持锁，自检被跳过、`checked_at` 陈旧而误报）；确认后再取锁，核对 `allow.json` 与 `allow-extra.conf` 在此期间都未变（比较锁外读到的原始字节与取锁后重读的字节，不用修改时间或 inode；变了就报错重来），写入；意图为 on 时随即重新加载规则，再释放锁。
  4. 读到的值只写进规则文件与 `allow.json`，不拼进 shell 命令（子进程一律列表形式调用）。
- `on`：`allow.json` 不存在时先走 `reload`；写意图 on → 生成规则文件 → `pfctl -a com.apple/claude-killswitch -f <规则文件>` → `pfctl -E` 取令牌写 `token` → 立即 `selfcheck` 并打印结果；装规则或取令牌失败时，原意图为 off 的回滚为 off（清空锚点、释放令牌）再报错，原意图已为 on 的保持不动（守护进程照旧维持）；`allow.json` 不存在时调用的 `reload` 在取锁前执行（同 `reload` 的取锁时机），2b 扫描也在取锁前执行；结果里 `unlisted` 或 `unlisted_error` 非空时当场打印警告（“这些地址此刻已连不上”）和 `reload` 命令。
- `off`：写意图 off → `pfctl -a com.apple/claude-killswitch -F all` → `pfctl -X <令牌>`（令牌无效时忽略，记日志）→ 打印“已关闭，整机网络恢复原状”（0.4.2 起，规则没清掉或查号台没全部恢复时说明原因并返回 1）。自检修复时若重新 `pfctl -E`，只保存最新令牌，旧令牌丢失，`off` 后 pf 可能仍处于启用状态；此时锚点已清空、主规则集只有系统原有规则，对网络无影响，不额外处理。
- 互斥：`on` / `off` / `reload` / `selfcheck` / `uninstall` 在命令入口对状态目录里的 `lock` 文件加一次排他锁（`fcntl.flock`），持锁读意图、做完全部动作再释放（`reload` 的取锁时机见上）。flock 的锁按“打开的文件”计，同一进程再开一次同一文件也会互斥（评审实测返回 errno 35），所以**只在入口取一次锁**，子命令之间的调用一律调不取锁的内部实现函数：`on` → `_reload()`（`allow.json` 不存在时；这是首装，确认提示停在锁内，但此时意图尚未为 on，自检被跳过也不会误报陈旧）、`_load_rules()`、`_selfcheck()`；`reload` → `_load_rules()`（意图为 on 时）；`uninstall` → `_off()`；`selfcheck` 修复时 → `_load_rules()`。用户命令拿不到锁就等（最多 15 s，超时报错）；`selfcheck` 拿不到锁就跳过本轮（`LOCK_NB`），避免“自检读到 on → 用户 off 清空锚点 → 自检判条数不符又装回”。
- `selfcheck`（守护进程每 10 s 调用，也可手动）：
  1. 意图为 off：锚点规则非空时清空并记日志（兜住“off 与自检并发”或旧版本残留），写状态 `result=off`（`unlisted` 空数组、`unlisted_error` 空字符串、`extra_pending` false，均不计算），结束。
  2. 意图为 on 时逐项核：pf 已启用（`pfctl -s info` 含 `Status: Enabled`）、主规则集含 `anchor "com.apple/*"`（`pfctl -s rules`）、锚点规则条数与期望条数一致（装载一律加 `-o none` 关闭 pfctl 的规则优化，避免重排合并；期望条数取生成文件经 `/sbin/pfctl -o none -nvf <文件>` 解析后的规则数，`on` / `reload` 时记入状态目录）、`<ks_allow>` 条数与 `allow.json` 一致。
  2b. 名单是否过期（只提醒、不改名单）：守护进程入口的 `selfcheck` 在**取锁之前**执行，执行前先不持锁读一次意图，为 off 就跳过 2b、不更新 `scan-last`（A 关着时不以 root 读不可信文件）；`on` 也执行 2b：扫描同样在取锁前以子进程完成（限时 2 s），结果交给锁内的 `_selfcheck()`，并当场用原始结果警告。读取放在子进程里（`killswitch-root` 的内部子命令 `_scan-clash`，结果经标准输出返回 JSON），父进程等 2 s，超时就发 SIGKILL、不等它退出、按“读取超时”继续往下走（`signal.alarm` 打断不了卡在网络卷等处的不可中断等待，子进程能保证自检本身不被拖住、launchd 下一轮照常启动）。按 `reload` 第 1–2 步同样的方式读 `clash-verge.yaml`：节点地址与 `route-exclude-address` 单主机中，既不在 `allow.json`、也不是额外名单停用条目的，写进状态 `unlisted`。读不到、超时、解析或校验失败（如出现域名节点、网段）时 `unlisted` 写空数组，`unlisted_error` 写固定文字（读取失败 / 读取超时 / 有 reload 无法接受的项，三选一，不带变化的细节），看门狗照样提醒；细节记日志，同一原因不重复记（上次记过的原因存状态目录 `selfcheck-note`，因为每次自检是新进程）。不影响 `result`。防误报：Clash Verge 重写该文件时可能读到半份，所以本次结果与上次结果（存状态目录 `scan-last`）相同才写进状态，不同时状态沿用上次写入的值；因此提醒最多晚一个自检周期（约 10–20 s）。`on` 的当场警告用本次扫描的原始结果，不经这道防抖（刚换完节点就 `on` 时也能当场看到）。上一个读取子进程还活着时（PID 记在状态目录 `scan-pid`，用 `kill(pid, 0)` 探测且核对其命令行含 `_scan-clash`），不再新起，直接按“读取超时”处理，避免持续卡住时子进程每 10 s 累积一个。放在锁外是因为该路径的上级目录归 <用户>，可被换成指向慢速或卡住的位置，持锁读会让用户的 `off` 等锁超时。该文件不可信，这一步的结果只用于提醒，绝不写进 `allow.json` 或规则。
  3. 发一个 UDP 包到 198.51.100.1:9，确认探针规则的包计数增加（证明锚点确实被执行，不只是“规则还在”）。没网时（Wi‑Fi 关闭且 Clash 未运行，无去往该地址的路由）发包前先 `route -n get` 预检无路由、或 `sendto` 报 `ENETUNREACH`，包到不了 pf，此项记为跳过、不算失败，状态里注明 `probe=skipped`（`EHOSTUNREACH` 不当跳过：pf 丢包本身也可能返回它，结果只看探针计数）。持续 broken 时只在首次与原因变化时写日志（上一轮状态已是 broken 则不重复记“发现问题 / 重新装载失败”）。
  4. 任一项失败就重新加载（只有 pf 状态不是 Enabled 时才重新 `pfctl -E` 取令牌），再核一次：通过写 `repaired`，仍失败写 `broken`，全部通过写 `ok`。
- 开机：守护进程 `RunAtLoad` 即执行一次 `selfcheck`。上次的令牌重启后失效，按“重新取令牌”处理。系统 `com.apple.pfctl` 与本守护进程的先后顺序不确定，若系统加载 `/etc/pf.conf` 在后并清掉子锚点，最迟 10 s 后被自检补回，这段开机窗口记入 §7。
- 安装（全部在 `/bin/zsh -f` 中输入）：
  1. 暂存：`/usr/local/libexec` 不存在时先 `/usr/bin/sudo /bin/mkdir -m 755 /usr/local/libexec`；`/usr/bin/sudo /bin/rm -rf /usr/local/libexec/claude-killswitch.staging`，再 `/usr/bin/sudo /bin/mkdir -m 755` 新建该目录。三个文件（`install-root.sh`、`killswitch-root`、`com.claude.killswitch.plist`）逐个用 `/bin/cat 本仓库/killswitch/<名> | /usr/bin/sudo /usr/bin/tee /usr/local/libexec/claude-killswitch.staging/<名> > /dev/null` 写入：读取以 <用户> 身份进行（源文件若被换成指向机密文件的链接，读不到 <用户> 本来读不到的东西），写入由 root 新建普通文件，不继承源文件的访问控制列表、属主和链接。随后 `/usr/bin/sudo /bin/chmod -N` 各文件，`/bin/ls -le` 确认暂存目录及三个文件都没有访问控制列表条目、都是普通文件。
  2. 审阅：用 `/usr/bin/less` 通读暂存目录里的 `install-root.sh`、`killswitch-root`、plist，用 `/usr/bin/shasum -a 256` 记下三者哈希，并与源文件的哈希对一次（三方一致：源文件、暂存副本、安装后文件）。
  3. 执行：`/usr/bin/sudo /bin/sh /usr/local/libexec/claude-killswitch.staging/install-root.sh`。脚本只从自己所在的暂存目录复制，不再读本仓库；先用 `/bin/ls -lde` 核 `/usr/local/libexec`、正式目录与解释器链：属主 root、组和其他人不可写、无访问控制列表条目、除解释器链本身外不是符号链接，不满足即中止；再用 `/bin/cat 源 > 目标` 新建正式文件（不保留暂存文件的元数据），`/usr/sbin/chown root:wheel`、`/bin/chmod 755`（plist 644）、`/bin/chmod -N`，服务已加载（`/bin/launchctl print system/com.claude.killswitch` 返回 0）时先 `/bin/launchctl bootout system/com.claude.killswitch`，再 `/bin/launchctl bootstrap system <plist>`（重装 / 升级走同一路径），最后删除暂存目录。
  4. 判据：用户用 `/usr/bin/shasum -a 256` 对安装后文件再算一次，与第 2 步一致。
- 卸载：`/usr/bin/sudo /usr/local/libexec/claude-killswitch/killswitch-root uninstall`。依次执行 `/bin/launchctl bootout system/com.claude.killswitch`（先停守护进程，免得它在卸载过程中把规则装回）、`off`（清空锚点失败或清空后锚点仍有规则即中止卸载并报错，不删工具，提示先用 §9 应急命令）、删除 plist、状态目录、`/var/run/claude-killswitch.status`，最后删除正式目录（含自身）。

**A：只读状态命令 `claude-killswitch status`**

- 读 `/var/run/claude-killswitch.status`，打印意图、结果、名单条数、上次自检时间、`unlisted`（名单外地址）、`unlisted_error`、`extra_pending`（为 true 时提示“额外名单改了还没 reload”），以及开 / 关 / 刷新名单的 sudo 命令原文。
- 不调 sudo，不提供开 / 关功能。开关只能由用户输入 sudo 密码执行 root 目录里的程序，claude 会话无法关掉 A。

**B：看门狗即时触发**（已实施 `e67dbd7`；本节与 §5.2 中 B 相关的行号为 10-26 基线，已过时，以代码为准）

- `find_mihomo_pid()`：`pgrep -x verge-mihomo`，取不到返回 None；测试可用环境变量覆盖（§5.2）。
- `RouteWatcher`：普通用户打开 `AF_ROUTE` 原始 socket。读到的每条消息按消息头 `rtm_type`（第 4 字节）过滤，只认 `RTM_ADD`(1)、`RTM_DELETE`(2)、`RTM_CHANGE`(3)、`RTM_NEWADDR`(0xc)、`RTM_DELADDR`(0xd)、`RTM_IFINFO`(0xe)，其余（`RTM_GET`(4)、`RTM_MISS`(7)、`RTM_RESOLVE`(0xb) 等）丢弃；带 `RTF_LLINFO` 标志的 ARP / 邻居表项也丢弃。
  - 理由：本机实测空闲 5 秒收到 34 条路由消息，其中 32 条是 `RTM_GET`、2 条 `RTM_MISS`（2026-10-26 复核评审 D2）。看门狗自己每轮执行 `route -n get` 也会产生 `RTM_GET`，不过滤就会互相唤醒、常态空转。
  - 白名单定稿前，用 `route -n monitor` 分别在“空闲”和“浏览网页、跑一个 claude 会话”两种状态下各测 60 秒，统计通过过滤的消息数并写回本节。判据：两种状态下都 ≤ 6 次/分钟。
  - 2026-10-26 实测（B4，新旧看门狗同窗各接一个假 claude、连真实 Clash，各 60 s）：空闲时原始消息 452 条（`RTM_GET` 412、`RTM_MISS` 40），通过过滤 0 条，`quick_ok=0`、`full_checks=41`；有流量时（循环 curl 五个网站 + 本 claude 会话在用）原始 452 条，通过过滤 2 条（`RTM_ADD`、`RTM_DELETE` 各 1），`quick_ok=2`、`full_checks=43`。两种状态都满足判据，白名单不再收窄。看门狗 CPU 60 s 内新版 0.72 / 0.75 s、旧版 0.62 / 0.62 s：被丢弃的 `RTM_GET` 仍会唤醒一次 kqueue（约 7 次/秒），多出约 0.1 s/分钟。
  - 超过判据时再收窄：`RTM_IFINFO` 只认 `en*` / `utun*` 网卡（排除频繁上下线的 `awdl0`、`llw0`），`RTM_ADD` / `RTM_DELETE` 只认默认路由与 `utun*` 相关条目（排除带 `RTF_WASCLONED` 的克隆主机路由）。
- `wait_for_event(timeout)`：看门狗启动时建一个持久的 `select.kqueue`，路由 socket 只注册一次；等待 ① mihomo 进程退出（`KQ_FILTER_PROC` + `KQ_NOTE_EXIT`）、② 路由 socket 可读、③ 超时。路由 socket 可读时读空积压消息，只有通过过滤的才算事件。一次 `kevent` 可能同时返回多个事件（本机实测进程退出与管道可读同批返回；mihomo 退出时 utun1024 被拆，路由删除消息也几乎同时到），所以返回的是**触发原因集合**（`mihomo_exit` / `route_change` / `timer` 的子集），不是单值。
  - 退出事件按 PID 注册，**同一个 PID 只注册一次**（`KQ_EV_ADD | KQ_EV_ONESHOT`，记下“已注册的 PID”）。缓存 PID 变化且不为 None 时才注册新 PID；PID 为 None 或已知已退出时不注册。“已退出”标记在 `find_mihomo_pid()` 再次返回任意 PID 时清除（`pgrep` 不返回僵尸，返回的必是活进程；新 mihomo 恰好复用旧号时也能重新注册）。测试变量 `CLAUDE_NET_GUARD_MIHOMO_PID` 生效时 `find_mihomo_pid()` 永远返回同一个 PID，此时只在 PID 变化时清除标记，避免对已结束的测试进程反复注册、每 0.2 s 快检一次。
  - 注册用单独的 `kq.control([事件], 0)` 调用（只注册不等待），这样 PID 已不存在时抛 `ProcessLookupError`（已核）；若实现把注册与等待合在一次 `control([事件], N, 超时)` 里，则不抛异常而是返回带 `KQ_EV_ERROR`、`data=3`（ESRCH）的事件，须同样处理。对僵尸进程注册与进程不存在一样报 ESRCH（第 7 轮评审实测抛 `ProcessLookupError(3)`），按同一分支处理。PID 已不存在时：本次返回一次 `mihomo_exit`，并把该 PID 记为已退出，之后不再注册它，避免每次等待都立即返回。
- `quick_check()`：只做本地检查，不访问控制接口：
  - mihomo 进程在不在：本次触发原因为 `mihomo_exit`（含注册时报 `ProcessLookupError`）时，以事件为准判该 PID 已退出，不再用 `os.kill(pid, 0)` 推翻——退出事件到达时进程常处于僵尸态（尚未被父进程回收），本机实测 `kill(pid, 0)` 仍成功、`ps` 显示 `Z`；随后执行 `find_mihomo_pid()`（`pgrep` 不返回僵尸），只有返回一个与它不同的新 PID 才判存活并更新缓存，否则判不合规。其它触发原因下用 `os.kill(pid, 0)`，只有 `ProcessLookupError` 判为已退出；判为已退出时再执行一次 `find_mihomo_pid()` 复核，取到新 PID 就更新缓存（随后由 `wait_for_event` 注册）并判为存活，取不到才判为不合规。mihomo 以 root 运行，普通用户探测得到 `PermissionError`（本机实测，PID 91955），这表示进程存在，判为存活；其它 `OSError` 记日志并判为存活，交给随后的完整检查；
  - 缓存的 TUN 网卡名是否 UP（`interface_state`，`:106`）；
  - 去 1.1.1.1 的路由是否走该网卡（`route_interface`，`:122`）。
  - TUN 网卡名取最近一次成功完整检查里 `/configs` 返回的 `tun.device`（`check_status`，`:160-161`；需给 `Status` 加 `device` 字段，见 §4）。完整检查出错时保留上一次的值。
  - 缓存的网卡名或 PID 为空（看门狗启动时 Clash 未运行、控制接口出错导致 `check_status` 在 `:157` 提前返回）时，快检跳过对应项，交给随后的完整检查。
- 主循环：
  - 触发原因集合含 `mihomo_exit` 或 `route_change` 时先跑快检，集合含 `mihomo_exit` 即按 `mihomo_exit` 处理（优先于 `route_change`，避免僵尸态被 `kill(pid, 0)` 判活）。快检不合规与完整检查不合规共用同一套暂停逻辑：每次都 SIGSTOP（快检沿用上次完整检查 `process_tree` 得到的 pids，不现取；随后的完整检查再补停新起的子进程）、置 `paused=True`、`ok_rounds` 清零、沿用 `notifier.send`；只有从未暂停转为暂停时才记 `pause`（沿用 `if not paused`），`quick_pause` 计数在快检判不合规时加 1。即：不合规立即 SIGSTOP，记 `event=pause trigger=<原因>`，同时把 `ok_rounds` 清零（否则上一轮已累计 1 次合规、本轮完整检查又合规，就会在同一轮恢复，快检的暂停当场作废；现有清零只在 `:391-392` 的完整检查违规分支），`pause` 事件的 `reasons` 填快检的原因（如“mihomo 已退出”“TUN 网卡 utun1024 未启用”“默认路由不走 utun1024”）；之后照常进入完整检查的节拍（不跳过，保证 PID、网卡名缓存与恢复计数照常推进；完整检查也判违规时因已处于暂停不会重复记 `pause`，沿用 `:395-397` 的 `if not paused`）；合规则内存计数 `quick_ok` 加 1（不逐次写日志，避免刷屏）。`quick_ok` 与 `quick_pause` 计数在每次 `pause` 事件和 `watch_stop` 事件里作为字段输出（日志函数 `log_event`，`claude-net-guard:285`，不分级别）。
  - `timer` 与现在一样只跑完整检查。
  - 节拍：完整检查之间最小间隔为 `args.interval`，从上一次完整检查**结束**算到下一次**开始**（与现在“检查完再 `sleep(args.interval)`”一致；默认 1 s，事件不让完整检查变频繁；回归脚本设 0.3 时照样 0.3，原有用例的等待时限不受影响）；事件只提前触发快检。`mihomo_exit` 不受节流，到达即快检。`route_change` 两次快检间隔不小于 0.2 s，0.2 s 内到达的事件合并：把触发原因并入“待处理原因集合”（取并集，`mihomo_exit` 不会被后来的 `route_change` 覆盖），等距上次快检满 0.2 s 再跑一次快检（`wait_for_event` 的超时取“距下次可快检”与“距下次完整检查”的较小值）。完整检查是同步执行的（`ps -A` 约 0.14 s、`lsof` 约 0.04–0.10 s，评审实测），期间到达的事件在它结束后立即处理。
  - 每次完整检查后（不论合规与否）重新取 mihomo PID 更新缓存，变化时由下一次 `wait_for_event` 注册。
  - 状态走向示例：Clash 退出 → `mihomo_exit` → 快检判不合规并暂停 → 完整检查判违规 → 之后只剩超时与路由事件，每秒一次完整检查；Clash 重启 → 完整检查取到新 PID、合规 → 连续 2 轮合规后恢复（`RESUME_AFTER_OK_ROUNDS`）。
- A 状态提醒：每 10 次完整检查读一次状态文件（事件唤醒不计数；默认约 10–13 s，回归脚本里约 5–6 s，含完整检查自身耗时），以下情况弹通知“整机断网开关已打开但失效：<原因>”（同一原因 60 s 去重，沿用 `NOTIFY_DEDUP_S`，`:44`），不暂停 claude：
  - `intent=on` 且 `result=broken`；
  - `intent=on` 且 `checked_at` 超过 30 s 未更新（守护进程停了）。电脑睡眠期间守护进程不跑，唤醒后 `checked_at` 必然陈旧，所以只有看门狗自己最近 30 s 一直连续运行（相邻两次完整检查的墙钟间隔都不超过 5 s，说明期间没睡眠）时才判陈旧。
  - `intent=on`、`checked_at` 距今不超过 `KS_STALE_S`（状态新鲜）、`unlisted` 非空或 `unlisted_error` 非空：原因为“Clash 里有地址不在放行名单：<地址，顿号分隔>，请运行 sudo /usr/local/libexec/claude-killswitch/killswitch-root reload”，或“Clash 配置<unlisted_error 文字>，名单可能过期，请检查后运行 sudo …/killswitch-root reload”（同一组地址文字不变，沿用去重）。这类不是失效，日志另记事件 `killswitch_notice`、通知前缀为“整机断网开关提醒：”，与失效的 `killswitch_broken` /“整机断网开关已打开但失效：”区分。优先级：`broken` → 陈旧 → 名单提醒（守护进程停了时状态里的 `unlisted` 是旧值，不能盖住陈旧提醒）。名单提醒另要求状态新鲜：看门狗刚启动或刚睡醒的 30 s 内陈旧分支还不成立，若不加这个条件会把守护进程停掉前留下的旧 `unlisted` 当作当前问题报出来。函数只返回一个原因，附带它属于失效还是提醒。
  - 状态文件不存在视为 A 未安装，不提醒。

### 5.2 接口变更

- 新增 root 命令 `/usr/local/libexec/claude-killswitch/killswitch-root on|off|reload|selfcheck|uninstall|allow-extra list|add|enable|disable|-h`（须 sudo）；另有内部子命令 `_scan-clash`，仅供自检调用，不在 `-h` 里列出。
- 新增只读命令 `claude-killswitch status|-h`。
- 新增安装脚本源 `本仓库/killswitch/install-root.sh`，只从 root 暂存目录 `/usr/local/libexec/claude-killswitch.staging/install-root.sh` 以 sudo 执行，无参数；卸载走 `killswitch-root uninstall`。
- 新增状态文件 `/var/run/claude-killswitch.status`，一行 JSON，字段：
  - `intent`：on / off；
  - `result`：ok / repaired / broken / off；
  - `reason`：失败时的原因；
  - `allow_count`、`device`；
  - `unlisted`：见 §5.1 自检 2b，IPv4 字符串升序，最多 8 个，无则空数组；
  - `unlisted_error`：见 §5.1 自检 2b，固定文字三选一，无则空字符串；
  - `extra_pending`：额外名单的启用 / 停用与 `allow.json` 不一致（改了额外名单但没 `reload`）时为 true，`claude-killswitch status` 据此提示，看门狗不提醒；
  - `checked_at`：Unix 秒。
- 看门狗日志（`log_event` 对字段值做 `json.dumps`，`claude-net-guard:288`，所以字符串带引号、列表为 JSON 数组）：
  - `pause` 新增 `trigger`（触发原因集合，按字母序排的 JSON 数组，如 `trigger=["mihomo_exit", "route_change"]`；完整检查触发时为 `["timer"]`）、`quick_ok`、`quick_pause`；旧字段不变。
  - `watch_stop` 新增 `quick_ok`、`quick_pause`、`full_checks`。
  - 新增事件 `killswitch_broken`，字段 `reason`（文字固定，陈旧时另带 `stale_s` 秒数）；同一原因只在首次出现时记一条（通知仍按 60 s 去重重复提醒），原因消失后再出现会重新记。
  - 新增事件 `killswitch_notice`（2026-12-11），字段 `reason`：名单提醒，文字随地址组变化（同一组地址文字不变），记录与去重规则同 `killswitch_broken`；与 `killswitch_broken` 共用“上次原因”，原因在两类之间切换也会重新记。
  - 新增事件 `watch_error`，字段 `reason`：注册 mihomo 退出事件失败（ESRCH 以外的错误）、快检探测 mihomo 遇到 `PermissionError` / `ProcessLookupError` 以外的错误时记录，看门狗照常运行、交给完整检查；事件源（路由 socket、测试管道、kqueue）创建或等待出错时也记录，并退回到与改动前相同的定时检查（`SleepWaiter`），不让看门狗退出。
- 看门狗新增仅供测试用的环境变量：
  - `CLAUDE_NET_GUARD_MIHOMO_PID`：指定 mihomo PID，不调 `pgrep`；
  - `CLAUDE_NET_GUARD_EVENT_FIFO`：指定一个命名管道，代替 `AF_ROUTE` 作事件源，每读到一行算一次 `route_change`。看门狗以 `os.O_RDWR | os.O_NONBLOCK` 打开（自己占一个写端，打开不阻塞，测试方写完关闭后也不会持续报“读到结尾”而空转）；
  - `CLAUDE_NET_GUARD_QUICK_DEVICE`：快检使用的网卡名，不取缓存；
  - `CLAUDE_NET_GUARD_KS_STATUS`：状态文件路径。
  - 未设置时行为与正式运行一致。
- 不涉及 `docs/reference/*`。

## 6. 备选方案与决策

- **A 做成“开 A 就停 B”的二选一**：否决（用户已定）。切换瞬间两边都可能不在保护；A 开着时 claude 断网也不会自动暂停、提示原因。
- **改 `/etc/pf.conf` 加自有锚点**：备选。系统升级可能覆盖该文件；只在 §10 Q1 实测 `com.apple/` 子锚点不被求值时才采用。
- **名单跟随 `clash-verge.yaml` 自动刷新**：否决。该文件 claude 会话可写，自动跟随等于让 claude 会话给 A 开白名单（评审 D3）。
- **按物理网卡列表展开规则**：否决。新网卡出现到下次刷新之间有空档（评审 D5）。
- **为 claude 建专用系统用户、pf 按用户拦截**：否决。要迁移账号目录与钥匙串登录，改动面过大，且 macOS pf 的用户匹配能力未核实。

## 7. 影响分析

- **整机网络（A 打开时）**：
  - Clash 正常时，公网流量走 TUN，A 不拦截；局域网里的其它设备照常可连。
  - Clash 退出时，所有软件都上不了公网；需要网页登录的 Wi‑Fi（酒店、机场）连不上登录页，须先 `off`。
  - 规则模式下走 DIRECT 的流量（如国内网站直连）会被丢弃。当前是全局模式，不受影响，将来切规则模式时要注意。
  - 其它 VPN 的 utun 网卡（本机有 utun0–5，多为系统服务使用）出公网受限。接力、隔空投送等走 IPv6 链路本地地址，已放行；是否受影响见 K9。
- **Clash 正常时也可能受影响的域名解析**：`clash-verge.yaml` 的 `fake-ip-filter` 里有 `time.*.com`、`ntp.*.com`、`*.msftncsi.com`、`*.lan`、`*.local` 等，这些由 mihomo 真实解析。解析服务器中：
  - `nameserver` 有 203.0.113.88、`https://doh.pub/…`、`https://dns.alidns.com/…`；
  - `default-nameserver` 有 `system`、两个公共 DNS 地址 和两个 IPv6 地址；
  - mihomo 若从物理网卡直连这些服务器，查询会被 A 丢弃，系统对时等可能失败。`system` 通常是路由器（局域网，已放行）。
  - 是否直连须实测（§10 Q2）。不预先放行 这两个公共 DNS 的 53 端口：放行后 Clash 退出时任何进程都能直连它们做 DNS，留下一条外传通道。
- **权限面**：
  - 新增 root 守护进程，只执行 root 目录里的程序。
  - 安装经 root 暂存目录：用户审阅与执行的是同一份 root 所有的副本，claude 会话无法在审阅后调包。
  - 残余风险：<用户> 属于 `access_bpf` 组，本机装有 Wireshark 的 `org.wireshark.ChmodBPF`（会把 `/dev/bpf*` 改成该组可读写）。当前 `/dev/bpf0` 为 `crw------- root wheel`，不可利用；ChmodBPF 一旦生效，<用户> 可经 BPF 直接注入以太网帧，pf 拦不住。开 A 期间不要让 ChmodBPF 生效（不启动 Wireshark 的权限助手）。
  - 残余风险：用户打开终端本身仍经过 <用户> 可写的东西（终端应用的偏好设置可配“启动时执行命令”，`/bin/zsh -f` 之前的那个 shell 会加载 `~/.zshrc`）。“claude 会话关不掉 A、截不到 sudo 密码”的前提是这些在用户输入 `/bin/zsh -f` 之前没有被篡改；本方案不处理，用户可在怀疑时改用另一个管理员账户的登录会话执行安装与开关。
  - root 程序以 `python3 -I`、绝对路径命令、固定 PATH 运行，不受调用者 PATH / HOME 影响（§3）。
  - 开关与名单变更都要 sudo 密码；claude 会话能读状态，不能改。
- **系统重新加载 pf 的窗口**：开机时系统加载 `/etc/pf.conf` 若晚于本守护进程，或运行期间其它系统服务（如互联网共享）重新加载 pf 清掉子锚点，最长约 10 s 不受 A 保护（B 仍在），由自检补回。运行期间是否会发生见 §10 Q1。
- **解释器路径依赖**：root 程序固定用命令行工具里的 Python。Xcode 命令行工具升级或卸载后该路径可能失效，守护进程起不来；看门狗靠“状态 30 s 未更新”提醒发现，处置为先 `xcode-select --install` 恢复命令行工具（解释器不在时 `killswitch-root` 包括 `off` / `uninstall` 都跑不起来，应急用 §9 的 `pfctl -a … -F all`），再按 §5.1 重新安装（安装时会重新核解释器链）。
- **看门狗（B）**：
  - 运行时：每个看门狗多 1 个 kqueue 和 1 个路由 socket。过滤后空闲时应几乎不触发（定稿读数见 §5.1）；真实路由变化（换 Wi‑Fi、开关 Clash）时触发快检，每次两条本地命令，最多每 0.2 s 一次。每次完整检查后多一次 `pgrep` 子进程，每个看门狗每秒一次。
  - 对 Clash 的负担：不增加。快检不访问控制接口，完整检查仍最多每秒一次（§5.1 节拍）。
  - 行为：Clash 内核退出后，暂停从约 1 s 缩到事件到达即暂停（预计几十毫秒，待实测）；恢复仍要连续 2 轮合规（`RESUME_AFTER_OK_ROUNDS`，`:41`），与现在一致。直连模式的发现速度不变，仍靠每秒完整检查，A 打开时由 A 兜底。
  - Clash Verge 切换订阅 / 设置若会重启内核，每次重启多一次短暂停顿（待实测，§10 Q3）。
- **两个 VPN**：VPN A 服务器已在额外名单，隧道照常建立，VPN 内网主机照常可连。VPN B 不放行（用户 12-12 决定）：A 打开时它的隧道建不起来，需要用时先 `off`。VPN A 若还会与其它节点直接打洞互连（对端是变化的公网地址），这部分直连会被拦，退回经服务器中转，速度可能变慢（§10 Q4 实测）。服务器地址若是域名且解析结果变了，VPN 会连不上，需 `allow-extra` 更新。
- **192.0.2.221（VPN A 服务器）**：它在 Clash 直连名单里，VPN A 连它走本机网卡、不经 TUN（12-12 预检：`VPN A 客户端` 由 <本机 en0 地址> 直连其 tcp <端口>）。额外名单默认启用它，A 打开后VPN 内网网段照常可连；若误把它 `disable` + `reload`，VPN A 会断开、VPN 内网主机连不上。看门狗名单里它保持注释：连它的是 VPN A 客户端 不是 claude，claude 里直连它照旧按违规处理。
- **换节点 / 加直连服务器**：A 打开时 Clash 用到放行名单外的地址就连不上（换节点后整机断网）。自检每 10 s 比对一次（连续两次一致才写入状态），看门狗约 20–30 s 内弹通知提醒 `reload`。读该文件的子进程若卡死，自检按“读取超时”给出 `unlisted_error` 并照常完成，不会让自检整体停掉；被 SIGKILL 但卡在内核里的子进程会残留到等待结束；同一时刻最多残留一个（见 §5.1 2b 的 `scan-pid`）。自检以 root 读不可信的 `clash-verge.yaml`：沿用 `reload` 的安全读法（不跟随链接、限大小、逐行状态机），结果只用于提醒。
- **A 与 B 的互动**：A 打开且 Clash 退出时，B 照样暂停 claude 并提示原因；Clash 恢复后 B 自动放行，A 无需操作。

## 8. 回归测试

A 的用例需 sudo，由用户在场执行；B 的用例由 `run.py` 自动跑。

| 编号 | 场景 | 判据 |
| ---- | ---- | ---- |
| K1 | `on` 后、Clash 正常 | `status` 显示 ok；浏览器打开 google.com；`ssh` 局域网设备正常 |
| K1b（0.4.2 补） | `on` 后，从另一台机器连本机 22 端口（不能从本机连自己：走回环，不算数） | 连得上；K2 状态下同样连得上 |
| K2 | A 打开，退出 Clash | `curl -m5 --interface en0 https://1.1.1.1` 超时；`ping <局域网网关>` 通；重开 Clash 后 K1 判据恢复 |
| K3 | A 打开，Clash 切直连模式 | `curl -m5 https://1.1.1.1` 失败，且 `pfctl -a com.apple/claude-killswitch -vs rules` 中 `inet all` 那条的计数增加；切回全局后恢复 |
| K4 | A 打开，往 `clash-verge.yaml` 加一个假节点 IP | 不执行 `reload` 时 `allow_count` 不变；`reload` 打印该新增地址，输入 `yes` 后才变化；加 `0.0.0.0/1` 时 `reload` 报错不更新；把一个节点 `server` 改成域名时 `reload` 报错不更新；`dns` 段 `ipcidr` 下的 `240.0.0.0/4`、`0.0.0.0/32` 不出现在名单里（这两条也可用 `killswitch-root` 的解析函数做免 sudo 单测） |
| K5 | A 打开，手动 `sudo pfctl -a com.apple/claude-killswitch -F all` | 10 s 内状态 `repaired`，规则恢复 |
| K6 | A 打开，`sudo pfctl -d` | 10 s 内状态 `repaired`，`pfctl -s info` 为 Enabled |
| K7 | `off` | 状态 off；退出 Clash 后 `curl --interface en0` 能直连 |
| K7b | A 打开，循环执行 20 次 `off` / `on`，期间守护进程照常自检；最后停在 `off` | 等 20 s 后锚点规则为空（`pfctl -a com.apple/claude-killswitch -s rules` 无输出），状态 off |
| K8 | A 打开重启电脑；A 关闭重启电脑 | 前者在用户登录前状态已 ok（2026-12-12 用户定，原判据“开机后 ≤20 s”作废）；后者为 off |
| K9 | A 打开，基础流量 | `sudo ipconfig set en0 DHCP` 后能重新拿到地址；`ping6 fe80::1%en0` 不被丢；隔空投送能发现附近设备 |
| K10 | A 打开，插 USB 网卡或开 iPhone 共享网络 | 新网卡上 `curl --interface <新网卡> https://1.1.1.1` 立即失败 |
| K11 | 安装 / 卸载 | 源文件、暂存副本、安装后文件三方哈希一致（均由用户在 `/bin/zsh -f` 里用 `/usr/bin/shasum` 算）；`/bin/ls -lde` 显示 root 目录、`/usr/local/libexec` 及正式文件属主 root、无组和其他人写权限、无访问控制列表条目；预先给源文件加 `chmod +a "everyone allow write"` 再走安装，正式文件仍无访问控制列表；`killswitch-root uninstall` 后 `launchctl print system/com.claude.killswitch` 不存在、root 目录与状态目录已删 |
| K12 | A 打开，两个 VPN | Q4 的地址补入后：VPN A 下 `ssh` VPN 内网主机（VPN 内网网段）正常；**退出 Clash 后** VPN A 仍能 `ssh` VPN 内网主机（放行条目真正起作用的场景）；VPN B 连不上（不放行，用户 12-12 决定），`off` 后能连上；`allow-extra list` 中 VPN A 条目启用、备注正确 |
| K13 | A 打开，停用条目 | 首次生成的额外名单里 192.0.2.221 为启用、`pfctl -t ks_allow -T show` 含它、VPN A 在线（`ping -c3 <VPN 内网主机>` 通）；`allow-extra disable 192.0.2.221` + `reload` 后表里不含它、VPN A 断开、VPN 内网主机 ping 不通；`enable` + `reload` 后恢复 |
| K14 | A 打开，名单过期提醒 | 备份 `clash-verge.yaml` 后，在 `route-exclude-address` 加一个能通过校验、又不是 DNS 或其它公共服务的公网地址 203.0.113.4/32（只改文件、不在 Clash 里重新激活，运行中的 Clash 不受影响；203.0.113.0/24 等文档网段在 Python `ipaddress` 里 `is_global=False`，会被校验拒掉；203.0.113.9 等公共 DNS 不能用，放行后等于留 DNS 外传通道，见本节“域名解析”一条）：40 s 内状态 `unlisted` 含它，看门狗通知“Clash 里有地址不在放行名单”；`reload` 确认后 30 s 内 `unlisted` 为空；**收尾**：改回原文件（用备份覆盖），再 `reload` 确认删除该地址，`pfctl -a com.apple/claude-killswitch -t ks_allow -T show` 已无 203.0.113.4。测试期间若 Clash Verge 重新生成该文件冲掉了改动，重做本例 |
| U1 | 单测：解析 `clash-verge.yaml` 副本 | 只得到节点地址与 `route-exclude-address`；`dns` 段的 `240.0.0.0/4`、`0.0.0.0/32` 不出现；与 `server:` 同缩进的 `servername:` 不被读入（真实文件有 17 个，按完整键名 `server` 匹配）；域名节点、`0.0.0.0/1` 报错 |
| U2 | 单测：解析额外名单 | 启用 / 停用 / 注释 / 空行各自识别；重复地址、私网地址、控制字符备注、超长备注报错 |
| U3 | 单测：合并 | 停用条目挡掉 Clash 直连名单里的同一地址；停用节点地址给出警告；超过 32 条报错 |
| U4 | 单测：`allow-extra add/enable/disable` 的文件改写 | 改写后其它行（含注释）原样保留；对不存在的地址 enable 报错 |
| U5 | 单测：规则生成 | 生成文本含 TUN 网卡名与名单；网卡名不匹配 `^utun[0-9]+$` 报错 |
| U6 | 单测：`unlisted` 计算 | 名单外地址进 `unlisted`，停用条目不进；结果升序、最多 8 个；域名节点、网段给出对应的 `unlisted_error` 固定文字；`extra_pending` 在额外名单与 `allow.json` 不一致时为 true |
| B5c | `CLAUDE_NET_GUARD_KS_STATUS` 指向测试文件，三例：a `intent=on,result=ok,unlisted=["203.0.113.4"]`、`checked_at` 为当前；b `unlisted=[]`、`unlisted_error` 为固定文字；c `unlisted=["203.0.113.4"]` 且 `checked_at` 为 60 s 前 | a、b 约 10 s 内日志出现 `event=killswitch_notice`，`reason` 分别含 203.0.113.4、`unlisted_error` 文字；c 全程不出现 `killswitch_notice`，看门狗启动 30 s 以上（等待上限 60 s）出现 `killswitch_broken`（陈旧优先）；三例假 claude 都不是 `T` |
| B1 | （B1–B3、B5、B7 的日志判据只看本例 `root=<包装脚本 PID>` 的行：日志文件与真实会话的看门狗共用）回归脚本起一个 sleep 进程，`CLAUDE_NET_GUARD_MIHOMO_PID` 指向它，然后结束它；分两例：a 结束后故意不回收（保持僵尸态），b 结束后立即回收 | 设 `CLAUDE_NET_GUARD_INTERVAL=5`（完整检查 5 s 一次，用来区分“事件触发”与“定时触发”）；两例都在 1 s 内假 claude 进入 `T`，`pause` 事件的 `trigger` 数组含 `"mihomo_exit"` |
| B1c | 同 B1，但先往 `CLAUDE_NET_GUARD_EVENT_FIFO` 写一行，紧接着结束假 mihomo 进程且不回收 | 同 B1 设 `CLAUDE_NET_GUARD_INTERVAL=5`；1 s 内暂停，`trigger` 数组含 `"mihomo_exit"` |
| B2 | `CLAUDE_NET_GUARD_EVENT_FIFO` 写入一行，假控制接口正常 | claude 不被暂停；结束看门狗后 `watch_stop` 事件的 `quick_ok=1`；测试方关闭写端后 5 s 内看门狗 CPU 不升高（不空转） |
| B3 | B2 基础上再设 `CLAUDE_NET_GUARD_QUICK_DEVICE=utun9999` 并写入一行 | 日志出现 `pause`，其 `trigger` 数组含 `"route_change"`；随后完整检查合规，2 轮后恢复 |
| B4 | 真实环境：空闲 60 s；浏览网页并跑一个 claude 会话 60 s | 两种状态下路由事件触发的快检都 ≤ 6 次/分钟（读数写入结果，取 `watch_stop` 的 `quick_ok`）；完整检查次数 ≤ 60 次/分钟（`watch_stop` 新增 `full_checks` 计数）；看门狗 CPU 与改动前相当（`ps -o %cpu` 对照） |
| B5 | `CLAUDE_NET_GUARD_KS_STATUS` 指向测试文件：`intent=on,result=broken`；以及 `checked_at` 为 60 s 前 | 前者在看门狗启动后约 10 s 内、后者在启动后 35 s 以上（需看门狗先连续运行 30 s 才判陈旧，等待上限给 60 s）日志出现 `event=killswitch_broken`，假 claude 进程状态不是 `T` |
| B6 | 原有回归（12-11 为 22 项） | `run.py` 全部通过 |
| B7 | `CLAUDE_NET_GUARD_MIHOMO_PID=1`（root 进程，普通用户探测得 `PermissionError`），FIFO 写入一行 | 快检判 mihomo 存活，claude 不被暂停 |

## 9. 日志 / 观测点

- 看门狗：`~/Library/Logs/claude-net-guard.log`，`event=pause trigger=...`、`event=killswitch_broken reason=...`。
- 开关：`killswitch-root` 写 `/var/log/claude-killswitch.log`，记 on / off、加载、名单变更（列出增删地址）、自检修复 / 失败，前缀 `[claude-killswitch]`。
- 状态：`claude-killswitch status` 或 `cat /var/run/claude-killswitch.status`（含 `unlisted`）。
- 额外名单：`sudo /usr/local/libexec/claude-killswitch/killswitch-root allow-extra list`。
- pf 现场：`sudo pfctl -a com.apple/claude-killswitch -vs rules`（各条计数）、`sudo pfctl -a com.apple/claude-killswitch -t ks_allow -T show`、`sudo pfctl -s info`。
- 应急：`sudo /usr/local/libexec/claude-killswitch/killswitch-root off`；程序本身坏了时 `sudo pfctl -a com.apple/claude-killswitch -F all`。

## 10. 开放问题

实施第一步集中实测 Q1–Q4，读数写回本文。Q1–Q3 决定规则写法，须在编码定稿前完成；Q4 只决定额外名单里填哪些地址，不影响代码，编码可先行，地址在安装后用 `allow-extra add` 补入（2026-12-11 用户要求实测等其它会话结束后再做）。

- **Q1** `com.apple/` 下的子锚点是否被求值、子锚点里的 `quick` 是否结束整个规则集的匹配、规则引用的 TUN 网卡在装规则后才出现时是否生效：装一条只拦 198.51.100.1 的探针规则和一条 `pass out quick on utun1024` 规则，`nc -u` 发包看计数，退出并重开 Clash 后再看一次。另执行 `sudo pfctl -a com.apple -s Anchors` 列出全部子锚点，逐个 `sudo pfctl -a com.apple/<名> -s rules` 导出，检查有无出站方向的 `pass … quick`（排在 `claude-killswitch` 之前求值的子锚点会抢先放行）；有则记录其匹配范围，评估是否需要改走 §6 的方案。再打开一次“互联网共享”并关闭，确认子锚点规则仍在（运行期间系统服务是否会重新加载 pf）。不成立则改走 §6 的改 `/etc/pf.conf` 方案（先备份）。
  - 2026-12-12 预检（脚本 `作者本机的实测目录 precheck.sh`，输出同目录 `precheck-out.txt`）：pf 原为 Disabled；主规则集含 `anchor "com.apple/*" all`；在 `com.apple/claude-ks-precheck` 装只拦 198.51.100.1:9 的规则后 `pfctl -E` 退出码 0、取得令牌，去往该地址的网卡为 utun1024，发 3 包计数 0→3，**子锚点确被求值（即使包走 TUN 网卡）**；清理后锚点 0 条、`pfctl -X` 释放令牌后 pf 回到 Disabled。
  - 2026-12-12 预检第 2 轮（脚本同目录 `precheck2.sh`，输出 `precheck2-out.txt`）：`com.apple` 下现有子锚点 `200.AirDrop`、`250.ApplicationFirewall` 均 0 条规则，无出站 `pass … quick`（另有上轮留下的空锚点名 `claude-ks-precheck`，0 条）；子锚点按名字排序求值（`claude-ks-pa` 先于 `claude-ks-pb`，两边都不带 quick 时只有后者记数）；先求值的 pa 带 `quick` 时记数落在 pa、pb 为 0，**子锚点里的 `quick` 结束整个规则集**；pf 已启用时再 `pfctl -E` 退出码 0 并另发令牌；两枚令牌释放后 pf 回到 Disabled。注意：`200.AirDrop`、`250.ApplicationFirewall` 排在 `claude-killswitch` 前面求值，系统日后若往里加出站 `pass quick` 会抢先放行（自检第 3 步的探针会发现）。仍待实测：TUN 网卡在装规则后才出现时规则是否生效（要退出并重开 Clash，放在本会话退出后的那一段做）。
- **Q2** mihomo 是否从物理网卡直连 DNS 服务器：A 打开后执行 `dscacheutil -q host -a name time.apple.com` 与 `sntp time.apple.com`，对照 `pfctl -vs rules` 的丢包计数。受影响时由用户决定：接受对时失败、在 Clash 里把这些解析交给代理（改 Clash 配置，不在本方案内），或放行特定解析器并接受上述外传通道。
- **Q3** Clash Verge 切换订阅 / 设置时是否重启内核：切换一次，看 mihomo PID 是否变化、看门狗日志是否多一次 `trigger` 含 `"mihomo_exit"` 的暂停。判读注意：若 mihomo 退出事件恰好在完整检查进行中到达、且该检查末尾已取不到 mihomo PID，这次退出事件会被忽略，暂停由同一轮完整检查（控制接口连不上）触发，`trigger` 记为 `["timer"]`；统计时把这类紧随退出的 `timer` 暂停也算作一次内核重启。
- **Q4** 两个 VPN 的服务器地址与连法（2026-12-11 新增）：`sudo /usr/bin/grep -nE 'uri|listeners' <VPN A 的配置文件>`（只看对端与监听行，不显示密钥）；VPN B 连上后 `sudo /usr/sbin/lsof -nP -i -c VPN B` 看它连的外网地址。两者都记下连接的**本地地址**：198.18.0.1 表示经 TUN（Clash 正常时 A 不拦），物理网卡地址（如 <本机 en0 地址>）表示绑定了物理网卡（Clash 正常时也会被拦）。VPN B 连上后再看 `netstat -rn -f inet` 推送了哪些路由：若推送了公网网段，隧道内去公网的流量走它的 utun，A 打开时被丢，需另行评估。地址是域名的记下域名与当前解析结果。A 打开后再看 VPN A 是否有发往其它公网地址的直连被丢（`pfctl -vs rules` 最后两条的计数、`VPN A 的命令行工具 peer` 的连接方式），判断打洞失败退回中转是否可接受。
  - 2026-12-12 预检：VPN A 配置对端为 `tcp://192.0.2.221:<端口>`，`VPN A 客户端`（root）由 <本机 en0 地址>（en0）直连该地址，不经 TUN——即 Clash 直连名单里的 192.0.2.221，已改为额外名单默认启用。VPN B 预检时未连接；用户 12-12 告知其连接地址为域名 `vpn-b.example.com`、不常用，定为不放行、直接忽略，Q4 中 VPN B 部分不再查。

## 附：2026-12-11 修订评审记录

- 第 1 轮（0 高 5 中 7 低）全部采纳：D1 VPN 走 TUN 还是物理网卡改为待实测，K12 加“退出 Clash 后”场景，Q4 记本地地址与 VPN B 推送路由；D2 K14/B5c 改用 203.0.113.9；D3 新增 `unlisted_error`；D4 提醒优先级改为 broken → 陈旧 → 名单；D5 自检 2b 移到锁外并限时 2 s；D6 名单提醒另记 `killswitch_notice`、通知前缀区分，§4 补主循环行；D7 reload 取锁后同时核对 `allow-extra.conf`，默认文件锁内写；D8 去重原因存 `selfcheck-note`；D9 `on` 当场警告名单过期；D10 B 段标注行号已过时；D11 U1 加 `servername:` 断言；D12 写入加 fsync，新增 `extra_pending`。
- 第 2 轮（0 高 2 中 3 低）全部采纳：D13 K14 测试地址改 203.0.113.4，收尾加 `reload` 删除并核对表；D14 名单提醒要求状态新鲜，B5c-c 判据改为全程无 `killswitch_notice`；D15 `on` 也执行 2b，读取改在子进程、超时 SIGKILL 不等待；D16 `status` 打印三个新字段，off 时取缺省值；D17 连续两次结果一致才写入状态（`scan-last`）。
- 第 3 轮（0 高 0 中 4 低）收敛，4 条低级一并采纳：D18 意图为 off 时跳过 2b；D19 `on` 当场警告用原始结果；D20 接口补 `_scan-clash`、`scan-pid` 防子进程累积；D21 K14 时限 40 s / 30 s。

## 附：2026-12-11 代码评审记录

- 第 1 轮（0 阻塞 0 高 2 中 9 低）：`on` 中途失败回滚意图；proxies 段只认节点那一层的 `server:`，行内 / 嵌套写法报错；低级项中卸载清空失败即中止、持续 broken 日志去重、读 Clash 配置拒绝硬链接并核属主、安装脚本对链接目录再核真实目录已改代码；探针跳过条件、`on` 的取锁时机、额外名单写盘时机、B5c 时间说法、§4 状态文件清单改方案文字与代码对齐。
- 第 2 轮（复审）：上轮问题全部修复，结论可合并；新提 2 条低级一并修掉：proxies 段键名带引号的 `server` 按节点读入、层级不对的照样报错；该报错只给行号，不带出行内容（节点行里可能有凭据）。

## 附：2026-12-12 本机实测记录

脚本与输出都在本机 `作者本机的实测目录 `：`precheck2.sh`、`diag-lo0.sh`、`accept1.sh`、`accept2.sh`、`accept3.sh`，各自的输出为同名 `*-out.txt`。用户要求实测期间本会话也只走 Clash，所以会让本机绕开 Clash 的项（乙部分）都在本会话退出后，由用户在自己的终端里跑。

- 回归：单测 38 项通过；`tests/run.py` 25/25 通过（修了 `Session.field()`：遇到含空格的 JSON 字符串字段会截断）。
- 首次 `on` 后，claude 连本机 Clash 代理端口 127.0.0.1:79xx 超时，新会话被看门狗拒绝启动；用户 `off` 后恢复。对照实测（`diag-lo0`）定位到回环规则：带默认 `keep state` 时 7900–7904 全部 2 s 超时，改成 `no state` 后 0.03 s 连通。已改 §5.1 的规则和 `render_rules`，补了单测，重装后通过。
- K1：claude 各账号端口 7901 / 7902 / 7904 / 7907 / 7909 都连得上，经代理访问 google 返回 200；两个账号的 netgate 都通过；局域网设备、VPN 内网主机、路由器都通；Q2 中 `dscacheutil` 和 `sntp` 正常（由 fake-ip 代答）。7900 是扩展脚本里的 `direct-7900`（DIRECT 出口），按设计被拦。
- K13（allow 表 5 条，含启用的 139）、K5（6.1 s 修复）、K6（10.3 s 修复）、K7b、K9：通过。
- K4 / K14：在 `route-exclude-address` 加入 203.0.113.4 后，6 s 内状态出现 `unlisted`，功能分支看门狗 10 s 内记下 `killswitch_notice`，没有暂停 claude；不执行 `reload` 时名单仍是 5 条，`reload` 并输入 yes 后变为 6 条、提醒消失；配置用备份还原后，再 `reload` 回到 5 条。报错类情形由单测 U1 覆盖。
- K11：三方哈希一致，无访问控制列表条目（源文件故意加的 `everyone allow write` 没有带过去）；卸载后状态目录确已删除（重装时额外名单按默认内容重建）。
- K2 / K12 / K3 / Q1：关 TUN 后出口变为 en0，被拦（计数 566→915），路由器与VPN 内网主机 照常；TUN 重新出现后放行生效、自检 ok；切直连模式被拦（计数 945→994）。完全退出 Clash 后直连被拦，VPN 内网主机 在第 10 秒恢复（VPN A 重连，首轮 8 s 超时属等得不够）；重开 Clash 后 7904 经代理返回 200。
- K7：开关关闭后锚点 0 条、pf Disabled，en0 直连苹果服务器 <苹果服务器地址> 返回 404（连得上）。1.1.1.1 在开关关闭时同样连不上，说明它在本机网络里本来就不可达，K2 / K3 判“被拦”依据的是拦截计数，K7 的直连对照改用 <苹果服务器地址>。
- K8：开关开着时重启，内核 23:21:21 启动，23:21:50 首次自检即装回（29 s，早于登录，期间不可能有 claude 在跑；用户 12-12 定判据改为“登录前装回”，按此判通过）；开关关着时重启（23:30），开机后保持关闭，直到用户手动 `on`。
- Q3：切换订阅后 mihomo PID 不变，内核没有重启；切到的订阅含域名节点，自检按设计记录 `unlisted_error`。
- 未测：K10（手头没有 USB 网卡或热点）。
