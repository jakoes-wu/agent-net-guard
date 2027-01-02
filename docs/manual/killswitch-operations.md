# 整机断网开关操作手册

整机断网开关打开后，本机只能经 Clash 上公网：Clash 退出、被切成直连，或者某个程序绕开 Clash 直连公网时，这些流量都会被系统防火墙（pf）丢掉。局域网（路由器、局域网里的其它设备）不受影响：本机能连它们，它们也能连进本机（0.4.1 及以前开着开关时连不进本机，见[修复说明](../bugfix/fix-killswitch-lan-inbound.md)）。例外是 IPv6：只放行链路本地地址（`fe80` 开头），别的设备用其它 IPv6 地址连进来时，应答会被拦。设计与实测记录见 [方案文档](../feature/feature-killswitch.md)。

本手册按 0.2.0 版编写，命令与提示文字摘自 `src/agent_net_guard/data/killswitch/killswitch-root` 和 `src/agent_net_guard/killswitch_status.py`。下文示例是中文输出：root 程序的语言用 `sudo /usr/local/libexec/clash-killswitch/killswitch-root config set-lang zh` 设置，`clash-killswitch` 的语言用 `agent-net-guard-setup lang zh` 设置，两者默认都是英文。

## 1. 先记住三件事

- **改动都要 sudo 密码**：开、关、刷新名单、改额外名单都要用户本人输入 sudo 密码；AI 工具会话（受守护的程序，如 claude、codex、agy）只能看状态，关不掉开关。
- **在干净的终端里输 sudo**：建议先输入 `/bin/zsh -f`，再输 sudo 命令（不加载 `~/.zshrc`，AI 工具会话改不到这个环境，也截不到密码）。
- **开关状态重启后保持**：开着重启，开机后在登录前就会装回（2026-12-12 实测，内核启动后 29 秒）；关着重启，开机后仍是关的。

下文命令里的 `KS` 指 `/usr/local/libexec/clash-killswitch/killswitch-root`。可以先在 `/bin/zsh -f` 里设一次：

```sh
KS=/usr/local/libexec/clash-killswitch/killswitch-root
```

## 2. 常用命令速查

| 要做的事 | 命令 | 要 sudo |
| ---- | ---- | ---- |
| 看状态 | `clash-killswitch status` | 否 |
| 看放行名单（地址、来源与说明） | `clash-killswitch list` | 否 |
| 打开 | `sudo $KS on` | 是 |
| 关闭（临时停用） | `sudo $KS off` | 是 |
| 刷新放行名单 | `sudo $KS reload`，看完差异后输入 `yes` | 是 |
| 列出额外名单 | `sudo $KS allow-extra list` | 是 |
| 新增放行地址 | 先按 5.1 选方法：多数写进 Clash 的 route-exclude-address 再 `reload`；少数用 `sudo $KS allow-extra add <IP> <备注>` 再 `reload` | 是 |
| 停用 / 启用某个地址 | `sudo $KS allow-extra disable <IP>`（或 `enable`），再 `reload` | 是 |
| 手动自检一次 | `sudo $KS selfcheck` | 是 |
| 看拦截计数 | `sudo pfctl -a com.apple/clash-killswitch -vs rules` | 是 |
| 看开关日志 | `tail -n 50 /var/log/clash-killswitch.log` | 否 |
| 看看门狗提醒 | `grep killswitch ~/Library/Logs/agent-net-guard.log \| tail` | 否 |
| 应急清空规则 | `sudo pfctl -a com.apple/clash-killswitch -F all` | 是 |
| 查看设置 | `sudo $KS config show` | 是 |
| 指定 Clash 用户 | `sudo $KS config set-clash-user <用户名>` | 是 |
| 允许受守护的程序直连自有服务器 | `sudo $KS config own-server add <IP> [说明]`（或 `remove <IP>`） | 是 |
| 给名单里的地址写说明 | `sudo $KS config note <IP> <说明>`（不给说明则删除），再 `reload` | 是 |
| 打开查号码保护 | `sudo $KS config dns-guard on <IP> [<IP>…]`（不给 IP 用上次保存的） | 是 |
| 关闭查号码保护 | `sudo $KS config dns-guard off` | 是 |
| 退回安装的上一版 | `sudo $KS rollback` | 是 |
| 卸载 | `sudo $KS uninstall` | 是 |
| 帮助 | `$KS -h`、`clash-killswitch -h` | 否 |

## 3. 看状态

```sh
clash-killswitch status
```

正常时输出类似：

```text
开关设定：打开
自检结果：ok
放行名单：5 条（clash-killswitch list 查看）；TUN 网卡：utun1024
上次自检：2026-12-13 00:33:48（8 秒前）
```

各行含义：

- **开关设定**：打开 / 关闭，即您最后一次运行 `on` 还是 `off`，重启后保持。守护进程按它维持实际状态：设定为打开时，规则被清掉会自动装回；设定为关闭时不装规则。
- **自检结果**：
  - `ok`：规则在、防火墙开着、自检探针确实被拦；
  - `repaired`：刚发现规则被清掉或防火墙被关，已自动装回；
  - `broken`：装回也没成功，括号里是原因（见第 8 节）；
  - `off`：开关关着。
- **上次自检**：守护进程每 10 秒自检一次。这里如果停在几分钟以前，说明守护进程停了（电脑刚睡醒时除外）。
- 有下面这几行时要处理：
  - `Clash 里不在放行名单的地址：…`：Clash 用到了名单外的地址，开关打开时这些地址连不上，要 `reload`（见第 5 节）；
  - `读 Clash 配置：…`：Clash 配置读不了或有不支持的写法（见第 8 节）；
  - `额外名单改了还没 reload`：改了额外名单还没生效，运行 `reload`。
- **查号码保护**：`关`、`开，等断网开关打开后生效`、`开，查号码改问 …（由 Clash 回答）`，或 `未知（旧版 root 程序）`（开关程序是 0.3.0 及以前的版本）。后面可能跟“N 个服务用着别的程序设的公网查号台”（这些查询同样由 Clash 回答，见 3.1）、“已改回 N 次”（别的程序改了查号台、被改了回来）和“问题：…”（见 3.1）。

### 3.1 查号码保护

断网开关只拦公网，内网地址一律放行。系统查号码（DNS）用的是网络服务上的查号台：公司 VPN、热点、路由器下发的通常是内网地址，查询走 VPN 或物理网卡，不经 Clash，查号台再替您问公网，目标网站的域名服务器看到的是这些查号台的出口。

第一次打开必须写出用哪几个公网查号台，例如 `sudo $KS config dns-guard on 1.1.1.1`；地址会存进设置，以后只写 `config dns-guard on` 就行，换地址时再写一次。

打开查号码保护后：

- 各网络服务的查号台都设成您给的公网地址（最多 4 个，不能在放行名单里）。发往公网地址的查询进 Clash 的 TUN，由 Clash 回答。
- 发往内网 / 链路本地查号台 53 端口的查询被拦下（兜底）。
- 每 10 秒检查一次：VPN 客户端等改了查号台，就把它写入的值记成新的“原设置”，再改回来。
- 别的程序设的是公网查号台、而且走 Clash 的网卡时（例如 Clash Verge 的“DNS 设置”开关打开后，它会一直把当前网络的查号台设成自己的公网列表），这些查询照样由 Clash 回答，保护就不改回，只记成“原设置”，免得两边每 10 秒来回改。混了内网地址、或留空交给路由器分配的，照样改回。
- 关闭保护、关闭断网开关、退回上一版、卸载时，各服务恢复成原设置（VPN 连着时就是 VPN 想要的设置）。

只有两个开关都开着时才起作用；默认关。打开时会先检查：Clash 的 dns 段不能用内网地址、`system`、`dhcp://`（否则 Clash 自己也查不到）；这些地址的路由必须走 Clash 网卡。然后改设置、核对系统真的只用这几个查号台、实际查一次号码。任一步不通过就自动恢复原设置、把保护关掉，并说明原因。

```sh
sudo $KS config dns-guard on 203.0.113.53 198.51.100.53
sudo $KS config dns-guard off
```

状态里“问题：…”的含义：

- `查号台不走 Clash 网卡`：TUN 没开或这些地址被排除在 TUN 外，本轮不改设置。
- `尚未打开`：设置里开着，但还没成功打开过（例如断网开关打开时 Clash 的 dns 段不合格），运行一次 `config dns-guard on`。
- `系统仍在用别的查号台`：设置改好了，但系统解析配置里还有别的查号台（例如 IPv6 路由器下发的），没装拦截规则；`config dns-guard off` 关掉，或换网络后重新 `on`。
- `有服务的查号台还没恢复`：关闭后恢复没全部成功，守护进程每 10 秒重试。
- `本轮没做完，下一轮继续`：网络命令异常慢，剩下的服务下一轮再查。

Clash 挂掉时查不到号码（报“找不到主机”），与断网开关本身的效果一致，不会外泄。

## 4. 临时关闭与重新打开

```sh
/bin/zsh -f
sudo /usr/local/libexec/clash-killswitch/killswitch-root off
# ……做需要直连的事……
sudo /usr/local/libexec/clash-killswitch/killswitch-root on
```

- `off` 输出“已关闭，整机网络恢复原状。”，之后守护进程不会再装回规则，直到下次 `on`。
  如果提示“拦截规则没能清掉”或“查号台没能全部恢复”，开关已经设为关闭，约 10 秒内自检会接着处理；仍不行就运行提示里给出的命令。
- `on` 输出“已打开。自检：ok”。如果还没有放行名单，`on` 会先走一遍 `reload`，要输 `yes` 确认。
- `on` 时如果发现 Clash 里有名单外的地址，会提示“警告：<地址> 不在放行名单里……请运行 … reload”。开关照样打开，只是这些地址此刻连不上。
- 需要先关开关的场合：
  - 连酒店、机场这类要网页登录的 Wi‑Fi：Clash 起来之前登录页打不开；
  - 用服务器地址不在放行名单里的 VPN；
  - 临时要用不经 Clash 的直连（包括 Clash 里走 DIRECT 的端口或规则）。

## 5. 放行名单怎么来、怎么改

放行名单由三部分合成，最多 32 条：

1. Clash 配置里所有节点的服务器地址；
2. Clash 配置里 `route-exclude-address` 的单个主机地址（Clash 直连名单）；
3. 额外名单里启用的地址。

额外名单里停用的地址，即使出现在 1、2 里也不放行。局域网网段（10.x、172.16–31.x、192.168.x）、169.254.x、组播、DHCP、IPv6 链路本地地址本来就放行，不用也不能加进名单。

名单只在用户运行 `reload` 并输入 `yes` 后才更新。Clash 配置改了不会自动跟随，因为 AI 工具会话也能改那个文件。

### 5.0 查看名单

```sh
clash-killswitch list
```

输出类似：

```text
开关设定：打开（名单生效中）
放行名单（2 条，截至 2026-12-13 08:00:00）：
  地址             来源               说明
  198.51.100.40    Clash 节点         中转机；2 个节点共用：node-a, node-b
  192.0.2.221      额外名单           VPN 服务器（……）
```

- 来源为“Clash 节点”“Clash 直连名单”或“额外名单”。
- 说明由两部分组成：您写的说明在前；节点地址后面自动带上 Clash 配置里的节点名（“节点名：…”或“N 个节点共用：…”，过长会截断）。
- 节点名来自 Clash 配置，您账号下的任何程序都能改，**不能当作核对依据**；认地址，不认名字。
- “无说明”：还没写，按 5.5 补。
- 末尾提示“还没有说明：开关程序升级后运行一次 … reload”：升级后还没 `reload` 过，或 root 程序是旧版。
- 开关关着时首行为“关闭（名单未生效）”：列出的是下次 `on` 时会用的名单。
- 设定为打开但自检没过时，第二行会提示“注意：自检结果为 broken（原因）”，这时名单不一定在生效，按第 8 节处理。
- 名单由守护进程每 10 秒写一次；`reload` 写完名单会当场更新这份显示，紧接着 `list` 就能看到。
- 提示“开关程序是旧版”：root 程序还没按第 9 节重装，可先用 `sudo /bin/cat '/Library/Application Support/clash-killswitch/state/allow.json'` 看。
- 只看额外名单（含停用条目）：`sudo $KS allow-extra list`。

### 5.1 添加新的放行地址（白名单）

放行名单不能直接编辑，要先想清楚发往这个地址的流量是怎么出去的。开关只拦从真实网卡（Wi‑Fi、USB 网卡等）直接出去的流量；进了 Clash 网卡的流量一律放行，是否走代理由 Clash 决定。

| 情况 | 做法 |
| ---- | ---- |
| 普通网站、服务，经 Clash 代理访问就行 | 什么都不用加 |
| 新的代理节点（中转机） | 在 Clash 里加好节点后 `reload`，它以“Clash 节点”进名单 |
| 某个程序要绕开 Clash、直接连这个地址（VPN 服务器、组网服务器、要直连的 ssh 主机等） | 方法一：写进 Clash 的 route-exclude-address |
| 程序自己从真实网卡连出去、不经 Clash（如部分 VPN 客户端，见第 8 节“VPN 连不上”），或 Clash 按规则直连它，而 Clash 配置里又没排除它 | 方法二：额外名单 |

两种情况都拿不准时用方法一：它同时让流量绕开 Clash 和让开关放行。只加额外名单、不在 route-exclude-address 里时，普通程序的流量仍会进 Clash 网卡，放行对它没有作用。

**方法一：写进 Clash 的 route-exclude-address**

1. 在 Clash Verge Rev 里把地址加进 TUN 设置的 `route-exclude-address`，写单个地址 `203.0.113.10/32`，让 Clash 重新载入配置。开关读的是 Clash Verge Rev 生成的 `clash-verge.yaml`，可以这样确认已写进去：

   ```sh
   grep -n '203.0.113.10' ~/Library/Application\ Support/io.github.clash-verge-rev.clash-verge-rev/clash-verge.yaml
   ```

2. 写说明（可选，见 5.5），再刷新名单：

   ```sh
   /bin/zsh -f
   KS=/usr/local/libexec/clash-killswitch/killswitch-root
   sudo $KS config note 203.0.113.10 某某服务器（用途、端口、加入日期）
   sudo $KS reload        # 核对打印的差异，标“← 新增”的就是这条，然后输入 yes
   ```

3. 核对：

   ```sh
   clash-killswitch list                          # 来源一栏应为“Clash 直连名单”
   route -n get 203.0.113.10 | grep interface     # 应为真实网卡（如 en0），不是 Clash 网卡
   ```

   最后实际连一次（ssh、VPN 登录等）确认能通。

**方法二：加进额外名单**

```sh
/bin/zsh -f
KS=/usr/local/libexec/clash-killswitch/killswitch-root
sudo $KS allow-extra add 203.0.113.10 某某服务器（用途、端口、加入日期）
sudo $KS reload        # 核对打印的差异，标“← 新增”的就是这条，然后输入 yes
clash-killswitch status
```

- 同一地址两种方法都用了也没关系，`list` 只显示先读到的来源（节点 → Clash 直连名单 → 额外名单）。
- 只接受单个公网 IPv4 地址（可带 `/32`），不接受域名、网段、私网地址。
- 备注最多 120 个字，写清是什么服务器、为什么放行。
- 地址已经在名单里（不论启用还是停用）会报错，这时改用 `enable`。
- 输出“已新增。请运行 … reload 生效。”：**不 reload 就不生效**，status 会一直提示“额外名单改了还没 reload”。

### 5.2 停用、重新启用

```sh
sudo $KS allow-extra disable 192.0.2.221   # 停用（文件里该行前面加 #）
sudo $KS allow-extra enable 192.0.2.221    # 重新启用
sudo $KS reload
```

停用某个 VPN 服务器的地址并 reload 后，开关打开期间这个 VPN 会断开，经它访问的内网也连不上。

### 5.3 换了 Clash 节点或订阅之后

Clash 用到名单外的地址后，大约 20～30 秒内看门狗会弹通知“整机断网开关提醒：Clash 里有地址不在放行名单：…”，status 里也会列出这些地址。处理：

```sh
sudo $KS reload    # 核对新增 / 删除的地址，确认是自己换的节点再输入 yes
```

不认识的地址不要 `yes`，先查 Clash 配置为什么多了它。

### 5.4 reload 输出怎么看

- `放行名单（N 条）：` 下面每行是“地址 来源 说明”，含义同 5.0；
- `← 新增`、`← 删除`：与当前生效名单相比的变化；
- `被停用条目挡掉`：Clash 里有这个地址，但被额外名单停用了；
- `警告：停用条目 … 是当前 Clash 节点地址`：开关打开时这个节点连不上；
- `名单地址没变，来源说明已更新（未重装规则）。`：只有说明或节点名变了，不用输 `yes`；
- `名单没有变化。`：不用确认，直接结束；
- 输入 `yes` 以外的内容输出“未更新。”，什么都不改。

### 5.5 给地址写说明

```sh
sudo $KS config note 192.0.2.221 VPN 服务器（谁的、做什么用）
sudo $KS reload        # 只改了说明时不用输 yes，紧接着 clash-killswitch list 就能看到
```

- 任何来源的地址都能写；再写一次就是覆盖，不给说明（`config note <IP>`）就是删除。改完要再 `reload` 一次，没有持续提醒。
- 说明只用于显示，不会多放行任何地址，也不会让受守护的程序多直连任何地址。
- 登记自有服务器时可以一起写：`config own-server add <IP> <说明>`。地址已经登记过会报错、说明也不会写进去，这时用 `config note`。移除自有服务器不会删掉它的说明。
- 额外名单的备注照样显示；同一地址又用 `config note` 写了说明时，显示后者。
- 每条最多 120 个字，最多 64 条。设置文件、状态文件和日志本机所有用户都能读，**不要写密码**。
- 地址不在放行名单里（例如输错了一位）时也能保存，但 `list` 里看不到；全部说明用 `sudo $KS config show` 查看。

## 6. 应急：网络被拦得用不了

按顺序试：

1. **正常关闭**：`sudo $KS off`。
2. **`off` 跑不起来**（例如提示找不到 Python）：

   ```sh
   sudo pfctl -a com.apple/clash-killswitch -F all
   ```

   这条只清空规则、不改开关状态：如果守护进程还活着、开关还是“打开”，10 秒内会被装回去。这种情况再加一条停掉守护进程：

   ```sh
   sudo launchctl bootout system/io.github.jakoes-wu.clash-killswitch
   ```

   网络恢复后，按第 9 节重新安装（重装会重新加载守护进程）。
3. **最后手段**：`sudo pfctl -d` 关掉整个系统防火墙。守护进程活着时同样会在 10 秒内重新打开它，要配合上一步。
4. **查号码出问题**（打开查号码保护后查不到号码）：`sudo $KS config dns-guard off`，各服务恢复原设置、拦截撤掉。
5. **新版有问题，退回上一版**：`sudo $KS rollback`。它先关查号码保护、恢复查号台、撤掉拦截规则（撤不掉就停下：等约 10 秒让守护进程撤掉，或运行 `sudo $KS reload`，再重新 `rollback`；不要 `off`，那会让整机暂时没有断网保护），再把安装时留下的上一版换回来、重启守护进程；当前版另存为 `killswitch-root.next`，要换回时同样用下面的手工步骤（把 `.prev` 换成 `.next`）。
6. **新版程序跑不起来、`rollback` 也用不了**：逐条执行（全程断网保护不中断）：

   ```sh
   D=/usr/local/libexec/clash-killswitch
   S="/Library/Application Support/clash-killswitch/state"
   sudo launchctl bootout system/io.github.jakoes-wu.clash-killswitch
   sudo cp $D/killswitch-root.prev $D/killswitch-root
   sudo cat "$S/intent"                      # 是 on 才执行下一行
   sudo $D/killswitch-root on                # 旧版重新装规则（不带查号码拦截），替换期间不断网
   sudo cat "$S/dns-orig.json"               # 有这个文件才执行下面两行，按其中每个服务逐条恢复
   sudo networksetup -setdnsservers '<服务名>' <原来的地址，或 empty>
   sudo rm -f "$S/dns-orig.json" "$S/dns-applied"
   sudo launchctl bootstrap system /Library/LaunchDaemons/io.github.jakoes-wu.clash-killswitch.plist
   ```

   手工退回不改设置文件：以后再升级时，下一次 `on` 会重新打开查号码保护（含试运行）；不想要就先 `config dns-guard off`。
7. **升级接管失败、0.1.0 旧版仍在拦**：旧版用的是旧名字，第 2 条里的两条命令换成
   `sudo pfctl -a com.apple/claude-killswitch -F all` 与 `sudo launchctl bootout system/com.claude.killswitch`。

## 7. 日志与排查

- 开关日志 `/var/log/clash-killswitch.log`（普通用户可读），记录 `on`、`off`、名单更新（含全部地址）、`allow-extra` 改动、自检发现的问题与修复、各命令失败原因。
- 看门狗日志 `~/Library/Logs/agent-net-guard.log`：
  - `event=killswitch_broken`：开关打开但失效，或守护进程停了；通知前缀“整机断网开关已打开但失效：”；
  - `event=killswitch_notice`：名单外地址、读 Clash 配置出错，只提醒、不暂停；通知前缀“整机断网开关提醒：”。
  - 已经在跑的老会话用的是旧看门狗，没有这两类提醒；新开的会话才有。
- 拦截计数：`sudo pfctl -a com.apple/clash-killswitch -vs rules`。最后两条 `block drop out quick inet all` / `inet6 all` 的 Packets 增长，说明有流量被拦了；第一条（发往 198.51.100.1 端口 9）是自检探针，每 10 秒加一。
- 查号码保护：开关日志里 `dns-guard:` 开头的行（打开、试运行、改回、恢复、失败原因），退回上一版是 `rollback:`。查号码拦截规则是锚点里 `block return … port = 53` 那几条，它们的 Packets 正常应长期为 0，增长说明有程序直接问内网查号台。
- 守护进程状态：`sudo launchctl print system/io.github.jakoes-wu.clash-killswitch | head`。

## 8. 常见问题

| 现象 | 原因 | 解决办法 |
| ---- | ---- | ---- |
| 开关打开后，某个 Clash 节点或新订阅连不上 | 新节点地址不在放行名单 | `sudo $KS reload`，核对后输入 `yes` |
| reload 报“节点 server 不是单个 IPv4 主机地址：<域名>” | 订阅里的节点用域名，pf 规则写不了域名（status 显示“读 Clash 配置：有 reload 无法接受的项”） | 换回用 IP 的节点或订阅；必须用域名节点时，先 `off` 再用 |
| reload 报“放行名单 N 条，超过上限 32” | 订阅节点太多，或配置被改坏 | 先检查 Clash 配置；确实要用就 `off` |
| reload 报“Clash 配置 proxies 段没有读到任何节点 server” | Clash 配置格式变了或读到半份文件 | 等 Clash 写完配置再试；仍报错就看配置文件 |
| reload 报“确认期间名单或额外名单被改动” | 等 `yes` 的时候别的 sudo 命令改了名单 | 重新运行 `reload` |
| allow-extra add 报“不是公网地址” | 加的是局域网 / 保留地址 | 不用加，局域网本来就放行 |
| allow-extra add 报“已有 <IP>” | 地址已在额外名单（可能是停用的） | 改用 `allow-extra enable <IP>` |
| status 提示“额外名单改了还没 reload” | 改完额外名单没 reload | `sudo $KS reload` |
| status 显示 `repaired` | 规则被清掉或防火墙被关（系统重新加载防火墙、手动 pfctl），已自动装回 | 无需处理；频繁出现就查日志里的原因 |
| status 显示 `broken` | 装回失败，括号里是原因 | 看 `/var/log/clash-killswitch.log`，按原因处理；必要时 `off` 再 `on` |
| “上次自检”停在很久以前，看门狗报失效 | 守护进程没在跑，常见于 Xcode 命令行工具升级或卸载后 Python 路径失效 | 运行 `xcode-select --install` 恢复命令行工具，再按第 9 节重装；期间要网络就按第 6 节应急 |
| Clash 退出后，所有软件都上不了公网 | 设计行为 | 重新打开 Clash；要临时直连就 `off` |
| VPN 连不上 | 它的服务器不在放行名单，或该条目被停用 | `allow-extra add <IP> <备注>`（或 `enable`）再 `reload`；不想放行就用之前 `off`、用完 `on` |
| 刚退出 Clash 时 VPN 断了一下 | VPN 在重连 | 等十来秒 |
| Clash 里走 DIRECT 的程序或规则连不上 | DIRECT 出站走物理网卡，不经代理 | 设计行为；需要时 `off` |
| 酒店 / 机场 Wi‑Fi 的登录页打不开 | Clash 起来之前登录页走直连，被拦 | 先 `off`，登录完 `on` |
| Clash 用规则模式时，按规则直连的网站打不开 | 规则模式下 DIRECT 走物理网卡，被拦 | 设计行为；这类网站要经代理，或改用全局模式 |
| 系统对时、`.local` 这类名字解析异常 | Clash 走直连查这些名字时被拦 | 作者本机实测正常；出现时把日志和时间记下来再分析 |
| config 报“设置文件 … 不安全或读不懂” | 设置文件被手工改坏，或属主、权限不对 | 先 `sudo /bin/cat '/Library/Application Support/clash-killswitch/config.json'` 看内容，再 `sudo /bin/rm` 删掉它，重新做第 9 节第 6、7 步（登记过自有服务器的要重新登记） |
| reload 报“Clash 设置未配置，请先运行 …” | 还没指定用哪个用户的 Clash Verge Rev 配置 | `sudo $KS config set-clash-user <用户名>` |
| sudo 命令报“须以 root 运行” | 忘了加 sudo | 加上 `sudo` |
| 按第 9 节重装后 `list` 仍提示“开关程序是旧版” | 整段一次性粘贴，命令被 sudo 密码提示吃掉，安装没执行（没有出现“已安装”） | 按第 9 节一步一步来，每次只粘贴一步里的命令 |

## 9. 安装、升级与卸载

升级（装了新版本的 agent-net-guard 之后）与首次安装走同一流程。先用普通用户导出三个文件，它会打印各文件的哈希值和下面
这些步骤（`<导出目录>` 已替换成实际路径）：

```sh
agent-net-guard-setup killswitch-files --out ~/clash-killswitch-files
```

然后一步一步来，**每次只粘贴一步里的命令，等它跑完再贴下一步**：`/bin/zsh -f` 会换一个 shell，`sudo -v` 和 `reload` 会等您输入，
和它们一起贴进去的后面几行会丢，结果安装那一步根本没执行（作者实际遇到过：命令全贴进去了，但没有任何输出，程序还是旧版）。
开始前要先装好命令行工具（`xcode-select --install`），Clash Verge Rev 已打开 TUN。

第 1 步：开一个干净的终端环境：

```sh
/bin/zsh -f
```

第 2 步：单独输一次密码（之后几分钟内的 sudo 不再问密码）：

```sh
/usr/bin/sudo -v
```

第 3 步：把三个文件放进 root 所有的暂存目录（全新的 Mac 没有 `/usr/local/libexec`，第一条负责建，已有时不改它）：

```sh
/usr/bin/sudo /bin/mkdir -p -m 755 /usr/local/libexec
SRC=<导出目录>
STG=/usr/local/libexec/clash-killswitch.staging
/usr/bin/sudo /bin/rm -rf $STG
/usr/bin/sudo /bin/mkdir -m 755 $STG
for f in install-root.sh killswitch-root io.github.jakoes-wu.clash-killswitch.plist; do
  /bin/cat $SRC/$f | /usr/bin/sudo /usr/bin/tee $STG/$f > /dev/null
done
/usr/bin/sudo /bin/chmod -N $STG/*
```

第 4 步：与 `killswitch-files` 打印的哈希值逐个比对，**有一个对不上就停在这里**；`ls` 应列出三个普通文件、没有访问控制列表条目：

```sh
/bin/ls -le $STG
/usr/bin/shasum -a 256 $STG/*
```

想先通读审阅的，单独输入下面这条，看完按 `q` 退出（另两个文件同样）：

```sh
/usr/bin/less $STG/killswitch-root
```

第 5 步：安装，并核对 `killswitch-root` 的哈希值与第 4 步一致：

```sh
/usr/bin/sudo /bin/sh $STG/install-root.sh
/usr/bin/shasum -a 256 /usr/local/libexec/clash-killswitch/killswitch-root
```

升级到这里为止，输入 `exit` 退出。断网开关原来开着的，约 10 秒后自检会自动换上新版的规则。

第 6 步（只在首次安装时做）：指定 Clash Verge Rev 是哪个用户在用（`killswitch-files` 打印的步骤里已填好当前用户名）：

```sh
KS=/usr/local/libexec/clash-killswitch/killswitch-root
/usr/bin/sudo $KS config set-clash-user <你的用户名>
```

需要让受守护的程序直连自有服务器时再登记它，该地址还须在 Clash 的 route-exclude-address 里：

```sh
/usr/bin/sudo $KS config own-server add <IP>
```

第 7 步（只在首次安装时做）：生成放行名单，核对后输入 `yes`：

```sh
/usr/bin/sudo $KS reload
```

第 8 步（可选）：打开断网开关：

```sh
/usr/bin/sudo $KS on
```

第 9 步：核对状态，退出干净的终端环境：

```sh
clash-killswitch status
exit
```

**装好的标志**：第 5 步输出“已安装。……”，指纹与第 4 步一致；首次安装时下一行是“下一步：……”（照第 6 步起做），重装或升级时已设过 Clash 用户，下一行改为“设置已保留……”（第 6、7 步不用做）；约 10 秒后 `clash-killswitch list` 能列出名单（不再提示“开关程序是旧版”）。没有看到“已安装”就说明没装上，从第 1 步重来。

- 安装脚本只从暂存目录复制，装完会删掉暂存目录；重装时守护进程先停再起。设置文件
  `/Library/Application Support/clash-killswitch/config.json` 重装时保留。
- 从 0.3.0 及以前的版本升级后运行一次 `sudo $KS reload`，放行名单才有说明列；地址没变时不用输 `yes`，也不重装规则。
- 安装不改变开关状态：原来开着的，重装后守护进程会按“打开”装回规则；首次安装后要自己 `on`。
- 包装脚本、看门狗和只读状态命令由普通用户用 `agent-net-guard-setup install-shim` 安装，用 `install-shim --check` 核对。
- 升级时安装脚本把原来的程序存成 `/usr/local/libexec/clash-killswitch/killswitch-root.prev`（内容不同才存），`rollback` 和第 6 节的手工退回都用它。
- 卸载会先恢复查号台；没能全部恢复时停下，打印每个服务的手工恢复命令，不删任何文件。

### 9.1 从 0.1.0（claude-net-guard）升级

0.2.0 起断网开关改名为 clash-killswitch，程序、守护进程、锚点和目录都换了名字（对照见第 10 节）。升级就按上面第 1～4 步
装新版，**第 6、7 步不用做**：第 5 步的 `install-root.sh` 装好新版后会自动接管旧版，按下面的顺序进行，任何时刻至少有一套规则在拦：

1. 以旧版为准，复制设置文件（新版已有设置文件时保留新版的）、开关设定、放行名单和额外名单；
2. 旧版开着时，用新锚点装好规则、打开 pf 并核对规则；
3. 核对通过后才停掉旧守护进程、清空旧锚点、删除旧文件（旧日志 `/var/log/claude-killswitch.log` 保留）。

- **成功的标志**：第 5 步在“已安装。……”之前有一行“已接管 0.1.0 旧版（开关 on，设置文件 copied）并卸掉旧版。”（括号里是实际的开关设定与设置文件处理方式：copied 复制、kept 保留新版、none 旧版没有）。“已安装”之后一般是“设置已保留……”；旧版没设过 Clash 用户（如设置文件 none）时仍是“下一步：……”，照第 6 步起做。之后 `clash-killswitch status` 应为打开、自检正常，`clash-killswitch list` 的名单与升级前一致。
- **旧版文件不可信时停下**：旧设置文件或旧开关设定文件属主、权限不对（或读不懂）时，输出“接管旧版在第 2 / 3 步失败：legacy settings file … / legacy intent file …”，不接管、旧版照常在拦。用 `sudo /bin/cat` 看过内容后，修正属主权限（`sudo chown root:wheel`、`sudo chmod 644` 设置文件 / `600` 开关设定）或删掉该设置文件，再从第 1 步重装。
- **失败时**：输出“接管旧版在第 N 步失败……”或“新规则没通过核对……；已撤回，旧版保持运行”，安装脚本以失败退出。新版这边装上的规则、状态和守护进程已撤掉，旧版照常在拦。看明白原因后重新从第 1 步装一次即可，接管会再次以旧版为准。
- 没装过旧版时在“已安装”之前输出“没有发现 0.1.0 旧版，无需接管。”，属正常。
- 上次接管在卸旧版途中出错、旧守护进程已卸掉只剩残留文件时，重装只清残留，不再拿残留的旧状态覆盖新版。
- 普通用户这边：`pipx uninstall claude-net-guard`、`pipx install agent-net-guard`、`agent-net-guard-setup install-shim`，把 `~/.zshrc` 里的 `~/.local/share/claude-net-guard/bin` 改成 `~/.local/share/agent-net-guard/bin`，新开终端运行 `agent-net-guard-setup install-shim --check`（旧目录仍在 `PATH` 里会报出来），再删掉 `~/.local/share/claude-net-guard` 和 `~/.config/claude-net-guard`。

卸载：

```sh
sudo /usr/local/libexec/clash-killswitch/killswitch-root uninstall
```

依次停守护进程、关闭开关、删除规则、状态目录（含额外名单）、设置文件目录和安装文件，输出“已卸载：……均已删除。”。如果提示“锚点规则没能清空，已停止卸载”，先运行 `sudo pfctl -a com.apple/clash-killswitch -F all`，再卸载一次。重新安装后，额外名单恢复为默认内容（空），设置要重新做第 6、7 步，要打开再做第 8 步。

## 10. 文件位置

| 文件 | 用途 | 谁能改 |
| ---- | ---- | ---- |
| `/usr/local/libexec/clash-killswitch/killswitch-root` | 开关程序 | root |
| `/Library/LaunchDaemons/io.github.jakoes-wu.clash-killswitch.plist` | 守护进程（开机启动，每 10 秒自检） | root |
| `/Library/Application Support/clash-killswitch/state/` | 开关设定（文件 `intent`）、放行名单 `allow.json`、额外名单 `allow-extra.conf` | root（目录 700，只用命令改） |
| `/var/run/clash-killswitch.status` | 状态与放行名单，`clash-killswitch status` / `list` 读它 | root 写，所有人可读 |
| `/var/log/clash-killswitch.log` | 开关日志 | root 写，所有人可读 |
| `/Library/Application Support/clash-killswitch/config.json` | 设置：Clash 用户、自有服务器、地址说明（`notes`）、语言、查号码保护（`dns_guard`） | root（只用 `config` 子命令改） |
| `/Library/Application Support/clash-killswitch/state/dns-orig.json` | 查号码保护打开前各网络服务的查号台（全部恢复后删除） | root |
| `/Library/Application Support/clash-killswitch/state/dns-applied` | 标记：查号台已改好并核对过（有它才装拦截规则） | root |
| `/usr/local/libexec/clash-killswitch/killswitch-root.prev`、`.next` | 上一版程序（升级时留）、退回前的当前版（`rollback` 时留） | root |
| `clash-killswitch` | 只读状态命令（pipx 装的入口，或 `install-shim` 复制的副本） | 普通用户 |

0.1.0（claude-net-guard）用的旧名字，升级接管后都会删掉（旧日志除外）：

| 0.1.0 | 0.2.0 起 |
| ---- | ---- |
| `/usr/local/libexec/claude-killswitch/` | `/usr/local/libexec/clash-killswitch/` |
| `/Library/LaunchDaemons/com.claude.killswitch.plist`（标签 `com.claude.killswitch`） | `/Library/LaunchDaemons/io.github.jakoes-wu.clash-killswitch.plist` |
| pf 锚点 `com.apple/claude-killswitch` | pf 锚点 `com.apple/clash-killswitch` |
| `/Library/Application Support/claude-killswitch/` | `/Library/Application Support/clash-killswitch/state/` |
| `/Library/Application Support/claude-net-guard/config.json` | `/Library/Application Support/clash-killswitch/config.json` |
| `/var/run/claude-killswitch.status` | `/var/run/clash-killswitch.status` |
| `/var/log/claude-killswitch.log`（保留） | `/var/log/clash-killswitch.log` |
| 只读命令 `claude-killswitch` | 只读命令 `clash-killswitch` |
