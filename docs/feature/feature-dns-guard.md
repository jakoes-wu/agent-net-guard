# 整机断网开关：查号码保护（DNS 不经内网查号台外泄）

> 2026-12-31 注记：本文引用的内网放行规则 `pass out quick inet to <ks_lan>` 自 0.4.2 起带 `no state`（IPv6 链路本地那条相同），条数与先后顺序不变，见 [修复方案](../bugfix/fix-killswitch-lan-inbound.md)。

> 2026-12-30 注记：方案已定（用户确认“改”，并定下：本次只新增一个开关“查号码保护”、默认关；新功能只在开关打开时生效，且只在断网开关打开时生效；部署与测试不得影响已开的会话，尤其不能让会话走直连或连不上；连不上外网要能自动或一条命令恢复，并能退回上一版），代码待落地。第 1～3 轮设计评审后修订（D1～D24），第 3 轮收敛。

## 1. 背景

断网开关（`data/killswitch/killswitch-root`）只放行回环、Clash 的 TUN 网卡、放行名单地址和全部内网地址（`render_rules`，`killswitch-root:628-653`；`<ks_lan>` 含 10/8、172.16/12、192.168/16、169.254/16、组播；IPv6 放行 `fe80::/10`、`ff00::/8`）。

本机实测（2026-12-30）：

- 系统查号码用的是当前主网络服务的查号台。公司 VPN 客户端连上时用 `networksetup -setdnsservers <服务> <VPN 查号台…> <原有查号台…>` 改写该服务的手工查号台，断开时设回 `empty`（客户端日志可见 `Set unset dns content: networksetup -setdnsservers '<服务>' empty`）。热点、路由器经 DHCP 下发的查号台也是内网地址；热点的解析配置里还出现过 IPv6 链路本地查号台（`fe80::…%<网卡>`）。
- 这些内网查号台走 VPN 网卡或物理网卡，不进 Clash 的 TUN，Clash 的 `dns-hijack: any:53` 截不到；断网开关放行内网地址，也不拦。查号台再把查询转到公网，目标网站的域名服务器看到的查询来源是这些查号台的出口（实测为境内运营商地址，并带出查询方网段的 ECS 信息），与经 Clash 节点建立的连接来源对不上。
- 发往公网查号台的查询按默认路由进 TUN，由 Clash 截下、以 fake-ip 回答（实测返回 `198.18.x.x`）。

## 2. 目标 / 非目标

- 目标 1：断网开关打开、且“查号码保护”打开时，本机所有查号码请求只由 Clash 回答，不发往任何内网或链路本地查号台。
- 目标 2：保护的打开与关闭、新版安装与退回，都不让已开的会话走直连；查号码出问题时能自动恢复，或用一条命令关掉保护、退回上一版程序；新版程序损坏时也有不依赖它的退回办法。
- 目标 3：两个开关任一关闭时，本功能完全不起作用：各网络服务的查号台恢复为保护前（或外部最后一次写入）的设置，锚点里没有本功能的规则。
- 非目标：不处理程序自带的加密查号（DoH / DoT 走 TCP 443/853，进 TUN 由 Clash 处理）；不处理 mDNS（5353）；不改 Clash 配置；不改系统 `net.inet.ip.check_interface`；不提供“内网域名转给公司查号台”（用户只用 IP 访问公司内网）。

## 3. 假设与约束

- **依赖 Clash TUN 截查号**：保护打开后，系统查号台被设成用户指定的公网地址，这些地址的查询必须经 TUN 交给 Clash（TUN 开着、`dns-hijack` 含 `any:53`）。打开时和每次自检都核对“这些地址的路由走 TUN 网卡”（`route -n get`）；不满足时不改设置，并在状态里报告。
- **依赖 Clash 自己查号不走内网**：拦截规则会挡住发往内网 53 端口的所有查询，包括 Clash 自己发的。所以 Clash 的 `nameserver`、`default-nameserver`、`proxy-server-nameserver`、`direct-nameserver`、`fallback` 以及 `nameserver-policy` 的值里不能有内网地址、`system` 或 `dhcp://`。`config dns-guard on` 和 `cmd_on`（保护开着时）都只读检查 `clash-verge.yaml` 的 dns 段，有这些写法就拒绝打开保护（本机现状全是 `tls://` / `https://`，满足）。
- **指定的公网查号台**：须是公网 IPv4，不在放行名单里（放行名单地址被 route-exclude 排除在 TUN 外，会被直接发出，等于直连查号），最多 4 个。
- **“手工查号台盖住 DHCP 与路由器通告下发的查号台”未经实测**，尤其是 IPv6 链路本地查号台。方案不依赖这个假设成立：试运行判据含“`scutil --dns` 的所有缺省解析器里都只有指定的查号台”（§5.1 D），不满足就自动恢复，不会进入“内网查号台被拦、周期性卡顿”的状态。本机端到端在热点下验证一次（§8 第 13 条），结果补进本节。2026-12-30 本机实测：iPhone USB 热点下，打开后系统解析器里原有的 `fe80` 查号台和 VPN、热点下发的查号台都没了，只剩指定值，假设成立；随身 Wi-Fi 下路由器 DHCP 下发的查号台同样被盖住。
- 公司 VPN 客户端只在连上那一刻写一次查号台（据其日志，每次连接只有一条 `Set Tunnel DNS config`）。自检每 10 s 一次，最长约 10 s 内改回。本机这款客户端断开时设回 `empty`（日志实测）；若某客户端断开时写回的恰好是 `servers`，这次写入识别不到，记录的原值会停在上一次 VPN 写入的值上（关闭保护时需手工核对）。
- 实测（测试域名 + `/etc/resolver` 隔离）：内网查号台被拦而它排在列表前面时，系统约每 63 s 重试它一次，每次卡 6.2 s。所以本方案以“改设置”为主、“拦截”只作兜底，并且拦截规则只在“设置已确认改好”之后才装。
- **看门狗**（`guard.py`）对断网开关状态只发提醒、不暂停会话（`guard.py:1286`“只提醒，不暂停 claude”，`:1294-1301` 只记事件、发通知）。状态文件超过 `KS_STALE_S`（30 s，`guard.py:438`）没更新时，它会发“守护进程超过 30 秒未自检”的提醒（`:744-745`）。本方案要保证正常使用时不触发这条提醒。
- 转发方案不可用（实测，见 §6）。

## 4. 涉及模块

基线：public-main `4cc09ef`。

| 区域 | 行号锚点 | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| `killswitch-root` 常量区 | `:39-101` | 新增 | `NETWORKSETUP`、`DSCACHEUTIL`、`KILLALL`、`SCUTIL` 绝对路径；`DNS_ORIG_PATH`、`DNS_APPLIED_PATH`（`STATE_DIR` 下）；`DNS_TRIAL_NAME`、`DNS_TRIAL_TRIES`、`DNS_TRIAL_TIMEOUT_S`、`DNS_SERVERS_MAX`、`DNS_CMD_TIMEOUT_S`、`DNS_ROUND_BUDGET_S` |
| `killswitch-root` `MSGS` | `:110-298` | 修改 / 新增 | 帮助文字加 `config dns-guard`、`rollback`；`config_usage` 加 dns-guard；新增保护相关提示与 `dns.*` 代码文字（中英） |
| `killswitch-root` `parse_clash_yaml` 之后 | `:397-459` 邻近 | 新增 | `parse_clash_dns(text)`：只读 dns 段的 5 个列表键与 `nameserver-policy` 的值，返回不合格条目列表 |
| `killswitch-root` `render_rules` | `:628-653` | 修改 | 新参数 `dns_block`（缺省 False）；为 True 时在 `:648`（`pass out quick inet to <ks_lan>`）之前插入两行拦截规则；为 False 时输出与现在逐字相同 |
| `killswitch-root` `render_rules` 之后 | 新增 | 新增 | `validate_dns_servers`、`parse_services`、`parse_getdnsservers`、`parse_scutil_dns` |
| `killswitch-root` 设置读写 | `_update_config :808` 之后 | 新增 | `dns_guard_config(cfg)`：返回 (enabled, servers)，字段缺失或不合格按关闭 |
| `killswitch-root` `_load_rules` | `:1001-1008` | 修改 | 用 `dns_block_wanted()` 决定是否带拦截行 |
| `killswitch-root` `check_rules` | `:1084-1106` | 修改 | 多核一项：锚点里有没有拦截行，要与 `dns_block_wanted()` 一致，不一致记问题 `dns_rules_mismatch`（触发重装） |
| `killswitch-root` `_load_rules` 之后 | 新增 | 新增 | `dns_effective`、`dns_block_wanted`、`dns_services`、`dns_get`、`dns_set`、`dns_activate`、`dns_enforce`、`dns_deactivate`、`dns_restore`、`dns_trial`、`dns_route_ok`、`touch_status`、`DnsAccept`（公网查号台放行，2026-12-30 补） |
| `killswitch-root` `write_status` | `:1134-1153` | 修改 | 新字段 `dns_guard`；`fixes` 等计数从上一份状态带过来 |
| `killswitch-root` `cmd_on` | `:1269-1304` | 修改 | 规则装好、pf 启用后，保护开着就先 `dns_activate()` 再 `_selfcheck`（`:1293`） |
| `killswitch-root` `_off` | `:1307-1324` | 修改 | 清锚点（拦截行随之消失）之后 `dns_restore()` |
| `killswitch-root` `_selfcheck` | `:1338-1389` | 修改 | 先按现有逻辑写状态，再在本轮预算内做查号码相关的事，最后补写 `dns_guard` 字段 |
| `killswitch-root` `cmd_uninstall` | `:1409-1432` | 修改 | `_off` 之后若 `dns-orig.json` 仍在（恢复没全部成功），拒绝继续并打印手工恢复命令，仿 `uninstall_flush`（`:1415-1421`） |
| `killswitch-root` `cmd_config` | `:1617-1677` | 修改 | 新增 `config dns-guard on [IP…]` / `config dns-guard off` |
| `killswitch-root` `main` | `:1679-` | 修改 | 新子命令 `rollback` |
| `install-root.sh` | `:89` 与 `:92` 之间 | 修改 | 覆盖前把现有 `killswitch-root` 存为 `${DEST}/killswitch-root.prev`（内容不同时） |
| `killswitch_status.py` | `MSGS :26-115`、`cmd_status :189-216` | 修改 | `status` 多一行“查号码保护”；状态里没有 `dns_guard` 字段时显示“未知（旧版 root 程序）” |
| `tests/test_killswitch.py` | 末尾 | 新增 | 见 §8 单测项 |
| `docs/manual/killswitch-operations.md` | 第 2、3、6、9、10 节 | 修改 | 新命令、状态行、应急（含不依赖新版程序的退回）、文件位置 |
| `README.md`、`README.zh-CN.md`、`CHANGELOG.md` | 断网开关一节、Unreleased | 修改 | 简述新功能与默认关闭 |

`guard.py` 只在 `MSGS` 加一条 `ks.dns_rules_mismatch` 的中英文（`tests/test_public.py` 的 `test_shared_ks_codes_consistent` 要求三处 `ks.*` 条目一致），逻辑不改。

## 5. 方案

### 5.1 实现要点

**A. 三个判定（唯一判定点）**

- `dns_effective()`：意图文件为 `on`，且 `config.json` 的 `dns_guard.enabled` 为 true，且 `servers` 合格。
- 已改设置标记 `dns-applied`（`STATE_DIR` 下的空文件，root 600）：只在“各服务已设成指定查号台、且 `scutil --dns` 核对通过”之后创建；任何恢复动作开始前先删除。
- `dns_block_wanted()` = `dns_effective()` 且 `dns-applied` 存在。锚点里带不带拦截行，只由它决定（`_load_rules`、`check_rules` 都用它）。

所以：拦截行一定晚于“设置改好”出现，早于“设置改回”消失。中途崩溃时，自检看到“标记已删 / 不生效而锚点里有拦截行”，会按 `dns_rules_mismatch` 重装成不带拦截行的规则，不会留下“查号台是内网的、拦截行却在”的状态。

**B. 记下原设置与恢复**

- `dns_services()`：`networksetup -listallnetworkservices` 去掉首行说明，逐行取名（行首 `*` 表示停用，去掉 `*`；名字里的空格原样保留，只去掉行尾换行）。
- `dns_get(svc)`：`networksetup -getdnsservers <svc>`，一行一个地址；“There aren't any DNS Servers set on …” 记为空列表（= 用 DHCP 下发的）。认不出的输出视为失败，该服务本轮不改。
- `dns-orig.json`（root 600，原子写）：`{"<服务名>": [IP…]}`。
  - `dns_activate` 首次记录：文件不存在时，把每个服务的当前值写进去。文件已存在就不覆盖（防止“上次没恢复就崩了，这次把我们自己设的值当成原值”）。
  - 跟随外部写入：`dns_enforce` 发现某服务的当前值不等于指定查号台、且剔除 `servers` 内地址后不等于文件里记的值，说明外部（如 VPN 客户端连上、断开）刚写过，先把这个值剔除其中属于 `servers` 的地址后（VPN 客户端会把“原有查号台”即我们设的地址接在后面；剔除后为空就记为空列表。只有 `servers` 全部出现在这个值里才剔除：别的工具的列表恰好含其中一两个时，那是它自己的值，剔掉就恢复不全），记成该服务新的原值，再改回指定查号台。这样关闭保护时，恢复的是外部最后一次写入的值：VPN 连着时关，恢复成 VPN 想要的设置；VPN 断开后关，恢复成 `empty`。
  - 记录之后新出现的服务：首次见到时按上一条记下它的当前值。
- `dns_deactivate()`：固定顺序——① 删 `dns-applied`（此后 `dns_block_wanted()` 为假）；② 意图为 on 时按不带拦截行重装规则；③ `dns_restore()`。所有关闭路径（试运行失败、`config dns-guard off`、`rollback`）都调用它。
- `dns_restore()`：`dns-applied` 若还在先删，再逐个服务按原值 `-setdnsservers <svc> <ip…>`，原值为空列表用 `empty`。全部成功后删 `dns-orig.json`；有失败的保留文件、写日志，下一次自检继续恢复。最后清系统查号缓存（`dscacheutil -flushcache`、`killall -HUP mDNSResponder`）。
- 每次 `networksetup` 子进程超时 `DNS_CMD_TIMEOUT_S`（3 s）。

**C. 打开：`config dns-guard on [IP…]`**

1. 校验查号台（§3）。给了 IP 就用给的，否则用 `config.json` 里已存的；一个都没有时报错。
2. 只读检查 Clash 的 dns 段（`parse_clash_dns`），不合格拒绝并列出条目。
3. 锁内写 `config.json`：`dns_guard = {"enabled": true, "servers": [...]}`（`_update_config`，日志记前后全文）。
4. 断网开关意图不是 `on`：提示“已保存，断网开关打开后生效”，结束，不改任何网络设置。
5. 意图为 `on`：执行 `dns_activate()`：
   1. `dns_route_ok`：每个查号台 `route -n get` 的网卡必须等于 `allow.json` 的 `device`。不满足就不改设置，`enabled` 改回 false，报“查号台不走 Clash 网卡”。
   2. 首次记录原设置（B）→ 每个服务设为 `servers` → 试运行 D 的第 1 步（`scutil --dns` 核对）通过后创建 `dns-applied` → 按 `dns_block_wanted()` 重装规则（此时带拦截行）→ 试运行 D 的第 2 步。
   3. 任一步失败：先锁内把 `enabled` 改回 false，再调用 `dns_deactivate()`（删标记 → 不带拦截行重装 → 恢复设置），提示“查号码试运行失败，已自动恢复原设置”及细节。断网开关本身不受影响，命令退出码非 0。

**D. 试运行 `dns_trial()`（只在打开时做，持锁）**

1. 解析配置核对：`scutil --dns` 里所有缺省解析器（`DNS configuration` 与 `for scoped queries` 两部分中不带 `domain` 的条目）只含指定查号台或 E 节“公网查号台放行”认可的地址，没有内网或 `fe80` 地址。最多等 3 s（每 0.5 s 查一次，系统写入解析配置有延迟）。
2. 实际查号：清系统查号缓存后，用 `dscacheutil -q host -a name <DNS_TRIAL_NAME>`（缺省 `www.apple.com`）查最多 3 次，每次子进程超时 5 s，间隔 1 s，任一次拿到 IPv4 地址即成功。答案是否在 `198.18.0.0/15` 只写日志、不作判据。
3. 每一步开始前调用 `touch_status()`（`dns_activate` / `dns_restore` 的逐个服务取值、设置循环里也每个服务调用一次，覆盖 `config on/off`、`_off`、`rollback`、`uninstall` 持锁期间）：只把上一份状态的 `checked_at` 刷新成当前时间并重写状态文件，避免持锁期间自检被跳过、看门狗报“超过 30 秒未自检”。试运行总时长上限约 3 + 18 s。

**E. 自检 `_selfcheck`（每 10 s）**

- 先按现有逻辑完成规则核对与重装，并 `write_status`（`checked_at` 按时刷新）。`check_rules` 多核 `dns_rules_mismatch`：锚点里是否有拦截行（规则文本含 `port = 53` 且为 `block return`）要与 `dns_block_wanted()` 一致，不一致时按现有流程重装。
- 然后在 `DNS_ROUND_BUDGET_S`（6 s）内做查号码相关的事：每次发起 `networksetup` / `scutil` 前，剩余预算须不少于 `DNS_CMD_TIMEOUT_S`（3 s），否则停下，剩余服务留到下一轮（单轮查号码部分最长 6 s）：
  - 不生效（意图 off 或保护关）：存在 `dns-orig.json` 就 `dns_restore()`。
  - 生效：`dns_enforce()`：
    - 先 `dns_route_ok`，不满足就不改设置，`problem = "route"`。
    - `dns-orig.json` 不存在时不改设置，只报 `problem = "not_activated"`（首次记录只由 `dns_activate` 负责）。
    - 逐个服务比对当前值与 `servers`（地址集合相同即算相同、不看顺序：别的工具写同一组地址只是顺序不同时，按顺序比会把它们全剔掉、原值误记成空列表），不同就按 B 跟随外部写入；当前值属于下面“公网查号台放行”的就留着不改（值变了时记一条 `dns-guard: kept <svc> [...] (public, via <device>)`），否则改回，日志一条 `dns-guard: reset <svc> from [<旧值>]`，并累计 `fixes`、记 `last_fix_at`、`last_fix_service`。
    - **公网查号台放行**（`DnsAccept`，2026-12-30 本机实测后补）：别的工具也在维持自己的查号台时，见一次改回一次会每 10 s 来回拉锯。实测 Clash Verge 的“DNS 设置”开关打开时，每隔约 10 s 把当前上网服务的查号台改成它的公网列表，一分钟内被改回 6 次。当前值同时满足以下四条就留着：非空（空 = 交给 DHCP / 路由器通告）；全是公网 IPv4（内网、回环、链路本地、IPv6 一律不放）；不在放行名单；路由走 Clash 网卡（同一轮内按地址缓存，预算不足没查到的按不合格）。这些查询照样由 Clash 回答，不会漏。
    - 本轮确有改动时清一次系统查号缓存。
    - `dns-applied` 不存在、而全部服务已是指定值时（`dns_activate` 在“设置已改”与“建标记”之间中断过），先做试运行第 1 步的 `scutil --dns` 核对（只读、不涉及外网，同样认可公网查号台放行的地址）：通过才补建标记（下一轮 `check_rules` 据此装上拦截行）；不通过就不建标记、不装拦截，报 `problem = "scutil"`，设置保持指定值（查询仍交给 Clash，不会卡顿），等用户 `config dns-guard off` 或重新 `on`。
- 最后再写一次状态，只更新 `dns_guard` 字段。
- 查号码部分的任何失败只写日志和 `dns_guard.problem`，不改变 `result`。

**F. 拦截规则（兜底）**

`render_rules(device, allow_ips, dns_block=True)` 在 `pass out quick inet to <ks_lan>`（`:648`）之前插入：

```text
block return out quick inet proto { udp tcp } from any to <ks_lan> port 53
block return out quick inet6 proto { udp tcp } from any to <ks_v6_ok> port 53
```

位置在 `pass out quick on <device>`（`:646`）和 DHCP 放行（`:647`）之后，经 TUN 的流量与 DHCP 不受影响。pfctl 展开 `{ udp tcp }` 后锚点里实际多 4 条；`expected_rule_count` 按渲染结果计数，条数自动一致。

**G. 关闭：`config dns-guard off`**

锁内把 `enabled` 改为 false（保留 `servers`），然后按 B 的固定顺序 `dns_deactivate()`（删标记 → 意图为 on 时不带拦截行重装 → 恢复设置）。

**H. 断网开关的 on / off / 卸载**

- `cmd_on`：规则装好、pf 启用后，若保护开关为开，先复查 Clash dns 段：不合格时把 `enabled` 改回 false、不改任何设置，输出单列一行原因，状态 `problem = "clash_dns"`；合格则 `dns_activate()`（含试运行），再 `_selfcheck`。试运行失败按 C.5.3 处理，但 `on` 本身仍算成功（断网保护已生效），输出里单列一行保护失败原因。
- `_off`：写意图 off、清空锚点（拦截行随之消失）并 `write_status(intent="off")` 之后，再 `dns_restore()`（此时 `touch_status` 刷新的是已标为 off 的状态，不会短暂显示“保护正常”），保证“开关关了 = 查号台恢复原样”。
- `cmd_uninstall`：`_off` 之后若 `dns-orig.json` 仍存在（恢复没有全部成功），拒绝继续，打印每个服务的手工恢复命令（`sudo networksetup -setdnsservers '<服务>' <原值或 empty>`），不删任何文件。

**I. 退回上一版**

- `install-root.sh` 在 `:89`（建好 `${DEST}`）之后、`:92`（覆盖程序）之前：`${DEST}/killswitch-root` 存在且与暂存目录里的新版内容不同时，复制为 `${DEST}/killswitch-root.prev`（root:wheel 755，`chmod -N`）。
- `sudo killswitch-root rollback`：
  1. 没有 `.prev`，或 `.prev` 用命令行工具的 python3 `-I` 编译检查不通过 → 报错退出，不做任何改动。
  2. 锁内把保护开关改为 false（保留 `servers`），执行 `dns_deactivate()`。`dns-orig.json` 仍在（恢复没有全部成功）时拒绝继续，打印手工恢复命令。
  3. 把 `.prev` 内容写到同目录临时文件、设属主与权限、`rename` 覆盖 `killswitch-root`（原子替换）；替换前把当前版另存为 `killswitch-root.next`，便于换回。
  4. `launchctl kickstart -k system/<LABEL>` 重启守护进程，提示“已退回上一版，用 `clash-killswitch status` 确认”。守护进程是每 10 s 一次的定时任务、每次重新读程序文件，这一步只是让旧版早几秒接手：本机实测它曾超时（`rollback: kickstart timed out …`），旧版照样在下一次定时运行时接手，所以失败只记日志。
- **新版程序跑不起来时的退回**（写进手册第 6 节，不依赖新版程序；全程断网保护不留空档）：
  1. `sudo launchctl bootout system/io.github.jakoes-wu.clash-killswitch`（停守护进程，免得它在中途改设置）；
  2. `sudo cp /usr/local/libexec/clash-killswitch/killswitch-root.prev /usr/local/libexec/clash-killswitch/killswitch-root`；
  3. 原意图为 on（`sudo cat "/Library/Application Support/clash-killswitch/state/intent"`）时，执行 `sudo …/killswitch-root on`：旧版重新渲染规则并原子替换锚点（不带拦截行，替换期间没有空档，`_load_rules :1001-1008`）；原意图为 off 时跳过；
  4. 按 `sudo cat "/Library/Application Support/clash-killswitch/state/dns-orig.json"` 逐个 `sudo networksetup -setdnsservers '<服务>' <原值或 empty>`，然后删掉该文件和同目录的 `dns-applied`；
  5. `sudo launchctl bootstrap system /Library/LaunchDaemons/io.github.jakoes-wu.clash-killswitch.plist`。
  - 旧版 `check_rules` 只比条数（`:1095-1099`），expected-rules 由新版写入，所以第 3 步的重新装载不能省。
- 兼容性：旧版程序忽略 `config.json` 里的 `dns_guard` 字段（`_update_config` 保留不认识的字段，`:808-829`）；新版“拦截行不装”时的规则与旧版逐字相同，旧版的 expected-rules 核对不会误判；`dns-orig.json`、`dns-applied` 在退回前已删。

**K. 编码时补定的细节**

- `parse_clash_dns` 由 `scan_clash_inline` 一并调用，扫描结果多一个 `dns_bad` 键（文件读到了就有）；没有该键（Clash 配置读不到）也按“不合格”处理。报错只带“键: 协议://主机”，不带 DoH 路径（可能含私人令牌）。
- `config dns-guard on` 换地址（保护生效中、地址与已存的不同）时先按旧地址完整 `dns_deactivate()`，再按新地址打开；否则旧地址会被当成外部写入记成原值。
- `dns_enforce` 逐个服务前只要求剩余预算不少于一次命令超时，读完、改之前再查一次；起点按 `int(time.time() // 10) % 服务数` 轮换，命令异常慢时后面的服务也轮得到。
- `dns_restore` 每恢复好一个服务就从 `dns-orig.json` 删掉它（已不存在的服务同样删掉），一轮做不完时下一轮从剩下的接着做。
- `rollback` 在 `dns_deactivate()` 之后再核锚点：意图为 on 且仍有 `block return … port = 53` 时拒绝（旧版只比条数，认不出残留的拦截行）。
- `cmd_on` 的子进程扫描结果里没有 `dns_bad`（超时等）时，锁外当场再读一次 Clash 配置，不因偶发读取失败关掉保护。
- 换地址时“先完整恢复”的判据是 `dns-orig.json` 存在（不只看是否生效）。Clash dns 段里的回环地址不算不合格（拦截规则只拦内网段）。
- 写状态时 `dns_guard` 字段计算出错，退回 `{"problem": "status_error"}`，不影响状态文件其余字段。
- 打开时试运行第 1 步同样认可公网查号台放行的地址：别的工具在这几秒里把当前服务改回它的公网列表，不算失败。

**J. 日志（英文，固定前缀 `dns-guard:`）**

`dns-guard: on servers=[...]`、`dns-guard: saved originals {...}`、`dns-guard: original updated <svc> [...]`、`dns-guard: scutil check ok|failed resolvers=[...]`、`dns-guard: trial ok answer=<ip> fake=<bool> elapsed=<s>`、`dns-guard: trial failed step=<route|set_failed|scutil|trial> detail=...; restoring`、`dns-guard: reset <svc> from [...]`、`dns-guard: kept <svc> [...] (public, via <device>)`、`dns-guard: restore <svc> to [...]`、`dns-guard: restore failed <svc>: ...`、`dns-guard: route not via <device>: <ip> -> <if>`、`dns-guard: clash dns rejected [...]`、`dns-guard: round budget exceeded, <n> services left`、`rollback: replaced with killswitch-root.prev`。

### 5.2 接口变更

- 新增命令：`sudo killswitch-root config dns-guard on [IP…]`、`sudo killswitch-root config dns-guard off`、`sudo killswitch-root rollback`。帮助文字同步。
- `config.json` 新字段 `dns_guard`：`{"enabled": bool, "servers": [IPv4…]}`，缺失即关闭。旧版程序忽略。
- 状态目录新文件 `dns-orig.json`、`dns-applied`（root 600），只在保护生效期间存在。
- 安装目录新文件 `killswitch-root.prev`、`killswitch-root.next`（升级或退回后存在）。
- 状态文件新字段 `dns_guard`：`{"enabled": bool, "effective": bool, "applied": bool, "servers": [...], "problem": "" | "route" | "not_activated" | "scutil" | "clash_dns" | "set_failed" | "restore_pending" | "budget", "fixes": int, "last_fix_at": int, "last_fix_service": str, "kept": int}`。`kept` 是最近一轮留着别的程序所设公网查号台的服务数（见 §5.1 E“公网查号台放行”），不生效时为 0，旧版 root 程序没有该字段。`fixes`、`last_fix_at`、`last_fix_service` 每次写状态时从上一份状态带过来。看门狗不读；`clash-killswitch status` 显示。
- 锚点规则：拦截生效时多 4 条 `block return … port = 53`；不生效时与 0.3.0 逐字相同。
- 兼容性：不打开保护时，除 `status` 多一行“查号码保护：关”、安装时多留一份 `.prev` 外，行为与 0.3.0 相同。

reference sibling 回补检查：N/A——仓库无 `docs/reference/`，接口说明在操作手册 `docs/manual/killswitch-operations.md`，与本方案同步落地。

## 6. 备选方案与决策

| 备选 | 结论 | 依据（2026-12-30 实测，独立锚点、假地址，不影响其它程序） |
| ---- | ---- | ---- |
| pf 把发往内网 53 端口的查询转给 127.0.0.1 上的 Clash 查号台（route-to lo0 + rdr） | 否决 | 查询送到了本机监听程序（临时回显程序收到、已回），但回包到不了发起方 |
| pf 把这类查询塞进 Clash 的 TUN（route-to utun） | 否决 | Clash 立即回答，但 `net.inet.ip.check_interface=1` 下回包从 TUN 进、目的是另一块网卡的地址，被系统丢弃；在出口网卡上改来源地址后仍不通 |
| 只拦内网 53 端口、不改设置 | 否决 | 内网查号台排在前面时约每 63 s 卡 6.2 s（6 分钟 108 次查询中 6 次） |
| 关掉 `check_interface` | 否决 | 改整机安全设置，超出本工具职责 |
| 在 VPN 客户端里关掉“设置 DNS” | 不采用 | 不确定有此选项；换网络、重装后易失效，且管不到 DHCP、IPv6 路由器通告下发的查号台 |

## 7. 影响分析

- **已开的会话**：保护生效只改“以后查号码问谁”，答案仍来自 Clash，连接仍进 TUN 经节点。本功能不新增任何放行，不可能变成直连。改设置瞬间已建立的连接不受影响；系统缓存被清后，下一次访问多一次查询（毫秒级）。
- **试运行失败**：拦截行只在解析配置核对通过后才装，所以第 1 步失败时没有拦截、只恢复设置；第 2 步失败时最多约 18 s 内会话的新查询失败（Claude Code 会重试），随后自动恢复。
- **中途崩溃**：任何时刻被杀，自检都会按 A 的判定把拦截行与设置对齐，最坏情况是“设置已改回内网、没有拦截”，即回到保护前，不会断网。
- **Clash 挂掉**（保护生效时）：系统问公网查号台 → 没有 TUN → 断网开关拦下 → 查不到。与现状“Clash 挂了上不了网”一致，报错从“连接超时”变为“找不到主机”。不外泄。
- **公司 VPN**：连上时写入的查号台约 10 s 内被改回，并被记为新的原值；这 10 s 内发往内网查号台的查询会被拦截规则挡住（可能卡一次约 6 s）。断开时客户端设回 `empty`，同样被记下并改回。用 IP 访问公司内网不受影响。VPN 客户端用域名连自己的服务器时，Clash 正常就由 Clash 解析；Clash 挂掉时解析不到，手册建议在 hosts 写死。
- **换网络**：新服务在下一次自检被记下原值并设成公网查号台。
- **看门狗**：不读新字段，`result` 不因本功能变化。自检先写状态、查号码部分有每轮预算，试运行期间刷新 `checked_at`，正常使用不会触发“超过 30 秒未自检”的提醒。
- **自检开销**：生效时每 10 s 多 1 次 `-listallnetworkservices` 和每个服务 1 次 `-getdnsservers`（本机 5 个服务，约 6 次子进程，实测单次几十毫秒量级，待编码后量）；只有不一致时才写设置。
- **退回**：查号台已恢复、拦截已撤；经 `rollback` 子命令退回时旧版保留 `dns_guard` 字段（`enabled=false`），日后再升级保护仍为关；手工退回（新版跑不起来时）不会改 `config.json`，日后再升级、下一次 `on` 时保护会重新打开（含试运行），手册注明可先 `config dns-guard off`。
- **卸载**：恢复成功才删文件；恢复失败拒绝卸载并给出手工命令。

## 8. 回归测试

单元测试（`tests/test_killswitch.py`，用假的 `networksetup`、`route`、`scutil`、`dscacheutil` 输出）：

1. `render_rules(dns_block=False)` 与改动前逐字相同；`True` 时多两行，位置在 `<ks_lan>` 放行之前、`on <device>` 与 DHCP 之后。
2. `validate_dns_servers`：内网、组播、IPv6、放行名单内地址、超过 4 个都拒绝。
3. `parse_services`：含 `*` 停用行、名字含多个空格与结尾空格；`parse_getdnsservers`：多地址、“There aren't any…”、认不出的输出。
4. `parse_clash_dns`：`system`、`dhcp://`、内网地址、`#DIRECT` 后缀、`tls://` / `https://`、`nameserver-policy` 里的内网地址各一例。
5. `parse_scutil_dns`：缺省与带作用域两部分、带 `domain` 的补充解析器被忽略、`fe80::…%en6`。
6. 生效判定：意图 off、开关 off、`servers` 为空时都不生效，这些情况下自检不调用 `-setdnsservers`（假命令记录为空）。
7. 打开：记原值 → 设置 → 核对通过 → 建标记 → 规则带拦截行 → 查号成功；核对失败 → 不装拦截、恢复原值、`enabled` 回 false；查号失败 → 先撤拦截再恢复。
8. `dns-orig.json` 已存在时 `dns_activate` 不覆盖；`dns-orig.json` 不存在时 `dns_enforce` 不改设置、报 `not_activated`。
9. 跟随外部写入：服务被改成 `[10.x, 我们的地址]` → 原值记为 `[10.x]` 并改回；之后被设回 `empty` → 原值更新为空；关闭后恢复成最后一次外部写入的值。
10. 拦截行残留：`dns-applied` 不存在而锚点有拦截行 → 自检报 `dns_rules_mismatch` 并重装成不带拦截行；试运行查号失败那一支，撤回后锚点里没有 `port = 53`。
    另：中断后补建——`dns-orig.json` 在、标记不在、各服务已是指定值 → `scutil` 核对通过才建标记；核对不通过不建、不装拦截、报 `scutil`。
11. 预算：假 `networksetup` 每次卡 3 s 时，单轮自检总时长不超过 10 s，状态 `checked_at` 每轮刷新，剩余服务下一轮继续；试运行期间 `checked_at` 间隔小于 30 s。
12. 恢复失败：`_off` 后 `dns-orig.json` 保留；`uninstall`、`rollback` 拒绝继续并打印手工命令；`rollback` 无 `.prev` 或 `.prev` 编译失败时不做任何改动。

本机端到端（顺序按“先不影响、后小步改动”排）：

13. 手工查号台能否盖住在用服务上 IPv6 路由器通告下发的链路本地查号台：只能在第 15 条（以及之后切到热点时）由试运行的 `scutil --dns` 核对得出，本条不单独验证。核对显示 `fe80` 仍在缺省解析器里时，试运行失败并自动恢复，§3 的假设记为“不成立”，再议。
14. 升级安装后、未打开保护：`status` 显示“查号码保护：关”；锚点规则条数与升级前相同；各服务查号台不变（逐个 `-getdnsservers` 与升级前记录比对）；`.prev` 存在且等于旧版。
15. 在 Wi-Fi、公司 VPN 未连时打开保护：试运行成功；各服务查号台为指定值；`scutil --dns` 缺省解析器只有指定值；`dscacheutil -q host -a name www.apple.com` 返回 198.18.x；另开一个会话跑一次 `claude -p` 小问题，已开会话持续可用。
16. 连上公司 VPN：10 s 内日志出现 `dns-guard: reset` 与 `original updated`；之后系统查号返回 198.18.x；用 IP 访问公司内网照常。
17. 断开公司 VPN：服务被设回 `empty` 后 10 s 内又被改回，原值记为空。
18. `config dns-guard off`：各服务恢复为最后一次外部写入的值，锚点条数回到原数，`dns-orig.json`、`dns-applied` 不存在。
19. 断网开关 `off` 再 `on`（保护开着）：off 时恢复，on 时重新生效并试运行。
20. `rollback`：退回后 `shasum` 等于旧版，查号台为原值，`status` 正常；再按手册用 `.next` 换回。
21. 既有回归：`tests/run.py --skip T7,T15,T17`（有会话在用网时）。
22. 公网查号台放行（单测 `D13KeepPublic`）：公网且走 Clash 网卡的列表留着、记成原值、关保护时恢复它，只记一条 `kept`；混了内网、在放行名单、路由不走 Clash 网卡、IPv6、空列表都改回；与指定查号台部分重叠的列表不被剔除；打开时别的工具紧跟着改回公网列表仍能打开成功。
23. 本机：Clash Verge 的“DNS 设置”开着、随身 Wi-Fi 为当前服务、保护的查号台与 Clash Verge 的不同：一分钟内日志只有一条 `kept`、没有 `reset`，`fixes` 不再增长。

## 9. 日志 / 观测点

- `/var/log/clash-killswitch.log` 中 `dns-guard:`、`rollback:` 前缀各行（§5.1 J）。
- `clash-killswitch status` 的“查号码保护”行；状态文件 `dns_guard` 字段。
- 系统侧：`scutil --dns`；`networksetup -getdnsservers <服务>`；`sudo pfctl -a com.apple/clash-killswitch -vs rules | grep -A1 'port = 53'` 的拦截计数（正常应长期为 0，增长说明有程序直接问内网查号台）。

## 10. 开放问题

- 手工查号台能否盖住 IPv6 路由器通告下发的链路本地查号台（§3），待 §8 第 13、15 条实测；不成立时保护会在试运行时自动恢复、无法打开，届时再议。
