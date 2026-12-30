# 整机断网开关：放行名单加“说明”一列

> 2026-12-30 注记：设计评审 2 轮收敛（D1～D13）；代码已落地（未提交），代码评审 1 轮可合并（0 高 0 中 3 低，低级已修），单测全过；§8 第 9～12 条待用户 sudo 重装后做。与 `feature-dns-guard.md`（代码已写、未提交）同一工作树，一起发版、一起重装。

## 1. 背景

`clash-killswitch list` 只显示“地址 + 来源”，看不出每个地址是干什么的（行号均为本工作树当前状态，含未提交的查号码保护改动；下文 `KR` 指 `src/agent_net_guard/data/killswitch/killswitch-root`，`ST` 指 `src/agent_net_guard/killswitch_status.py`）：

- 来源有三种：Clash 节点、Clash 直连名单（tun 段 `route-exclude-address`）、额外名单。前两种的备注在 `merge_allow` 里写死为空（`KR:736-737`），只有额外名单有备注（`KR:747`）。
- 节点行按“节点：{note}”显示（`ST:97`、`ST:192`），备注恒为空，所以冒号后是空的。
- 直连名单里的地址不一定都在自有服务器名单里（例如只给 VPN 客户端直连用的 VPN 服务器），本机现状就有这样一条。

## 2. 目标 / 非目标

- 目标 1：`list` 与 `reload` 的每行都有“说明”列，“来源”列保留。
- 目标 2：节点行自动填 Clash 配置里的节点名；同一地址有多个节点时写“N 个节点共用：…”，过长截断。
- 目标 3：任何地址都能用命令补说明；没写的显示“无说明”，并提示怎么补。
- 非目标：不改变放行哪些地址、规则怎么生成、自检怎么判定；不改自有服务器的放行条件；不动查号码保护的代码。

## 3. 假设与约束

- **`own_servers` 的格式不能变**：看门狗 `load_own_servers` 对每项做 `ipaddress.ip_address(str(item))`，任一项失败就整份按空名单处理（`src/agent_net_guard/guard.py:418-424`）。已开着的会话跑的是旧看门狗、每轮重读设置文件；一旦把某项改成带说明的字典，这些会话会把自有服务器全部当成未登记，正在直连它们的会话会被暂停。旧版 root 程序增删自有服务器时也会丢掉非字符串项（`KR:2468`），退回上一版后会丢名单。
- **节点名不可信**：Clash 配置由普通用户可写，AI 会话也能改。节点名只用于显示，不参与任何判断；显示前去掉不可打印字符，并总带“节点名：”或“N 个节点共用：”前缀，免得把名字起成一句说明来冒充用户写的话（§5.1 E）。核对名单时以地址为准，手册写明。
- 说明会进入 `config.json`、状态文件与日志（均为 644，本机所有用户可读），手册写明不要写密码。

## 4. 涉及模块

| 区域 | 行号锚点（当前工作树） | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| `KR` MSGS `usage` | `:154-156`、`:185-187` 邻近 | 新增 / 修改 | `own-server add IP` 行加 `[NOTE]`；其后加 `config note IP [NOTE]` |
| `KR` MSGS `config_usage` | `:253-256` | 修改 | 加 `note IP [NOTE]`，其余文字不变 |
| `KR` MSGS 报错 | `:300` 之后 | 新增 | `note_missing`、`notes_too_many` |
| `KR` MSGS 屏幕输出 | `:310` 之后 | 新增 | 来源短名、说明列、提示文字 |
| `KR` 解析 | `parse_clash_yaml` 之后（`:535` 邻近） | 新增 | `parse_node_names(text)` |
| `KR` 纯函数 | `source_text` 之后（`:797` 邻近） | 新增 | `config_notes`、`set_note`、`allow_notes`、`note_text`、`pad_cell`、`screen_text` |
| `KR` `allow_entries` | `:767-775` | 修改 | allow.json 有 `notes` 时，每条带 `note`、`node_names`、`node_count` |
| `KR` `_plan_reload` | `:1968-1997` | 修改 | 算说明、打印说明列、写进 `data["notes"]`、比较时计入 |
| `KR` `cmd_config` | `:2435`、`:2438`、`:2463-2475` 及其后、`:2486` | 修改 / 新增 | `own-server add` 接受说明；新增 `note` 分支；`config show` 输出经 `screen_text`；docstring 与“日志含哪些字段”的注释同步 |
| `ST` MSGS、`cmd_list` | `:26-49`、`:101` 之后、`:290-293` | 新增 / 修改 | 帮助文字提到说明；说明列、表头、“无说明”提示、旧数据回落 |
| `tests/test_killswitch.py`、`tests/test_public.py` | 文件末尾 `if __name__` 之前 | 新增 | §8 用例 |
| `docs/manual/killswitch-operations.md` | `:24`、`:38`、§5.0（`:132-153`）、§5.4、§9、§10 设置文件一行（`:377`） | 修改 | 说明列、补说明命令、升级后 reload 一次 |
| `README.md`、`README.zh-CN.md` | 断网开关功能段（`README.md:51-59`、`README.zh-CN.md:47-54`） | 新增 | 各一条 |
| `CHANGELOG.md` | Unreleased 的 Added 末尾 | 新增 | 一条 |

不改：`parse_clash_yaml`、`merge_allow`、`validate_clash`、`render_rules`、`write_status`、`_selfcheck*`、`debounce_scan`、全部 `dns_*` 函数、`guard.py`、`install-root.sh`。

## 5. 方案

### 5.1 实现要点

**A. 说明存哪**：`config.json` 新增字段 `notes`：`{"<地址>": "<说明>"}`。它与 `own_servers` 相互独立：写说明不会让受守护的程序多连任何地址。

**B. 命令**

- `config note IP 说明…`：新增或覆盖。`config note IP`（完全不给说明参数）：删除，本来没有时报错 `note_missing`。给了参数但全是空白（如空变量 `""`）：报用法错误，不当成删除。
- `config own-server add IP [说明…]`：带说明时在同一次写入里存进 `notes`；不带时不动已有说明。给了说明但全是空白时与 `config note` 一样报用法错误。说明的第一个词能解析成 IP 时也报用法错误，免得把 `add IP1 IP2` 当成“IP2 是说明”而少加一台。地址已在名单里时照旧报 `own_exists`、什么都不写，手册写明这时用 `config note`。
- `config own-server remove IP`：仍只接受一个地址；不删说明，因为该地址可能仍在直连名单里。
- 两个写入口都经 `set_note(cfg, ip, note)`：说明最多 64 条，超过报 `notes_too_many`（`_update_config` 写前不查大小，而设置文件超过 64 KB 会整份失效，连带自有服务器名单与查号码保护）。
- 地址用 `validate_own_server` 校验（IPv4 / IPv6 公网单地址），说明用 `_check_note(note, None)` 校验（最多 120 字、只含可打印字符）。两者都在取锁前做，不合格不写文件。
- 输出“设置已保存。”和“地址在放行名单里时，运行 reload 后显示；全部说明用 config show 看”：地址输错或只在自有服务器名单里时，`list` 不会出现它。`_update_config` 只改本字段，其它字段（含 `dns_guard`）原样保留。
- `notes` 不是字典时：读取按空处理；写入时换成新字典。

**C. 节点名**：`parse_node_names(text)` 返回 `{地址: [节点名…]}`。

- 单独成一个函数，不动 `parse_clash_yaml`：后者决定放行范围，不为显示用途改它。
- 只看 proxies 段；按与 `parse_clash_yaml` 相同的规则认节点（第一个 `- ` 的缩进、该行键所在列），在该列按完整键名取 `name` 与 `server`（`servername` 不算），两者先后不限；嵌套键下的 `name` 不取。
- 值的处理：成对单引号（`''` 还原成 `'`）、成对双引号（还原 `\"`、`\\`、`\xXX`、`\uXXXX`、`\UXXXXXXXX`）、裸值去掉 ` #` 之后的注释；先判引号再去注释，引号内的 ` #` 保留；还原后再把不可打印字符和“；”“;”换成空格（“；”是显示时的分隔符）、连续空白并成一个。
- 地址经 `validate_host_ip` 规整，不合格的跳过。本函数不抛任何异常：转义超出 0x10FFFF 或位数不足时按原文保留（`main` 只接 `KillswitchError`，`chr()` 越界会让 reload 带堆栈退出），名字取不到只影响显示。

**D. 合成**：`allow_notes(allow, names, cfg_notes, extra_entries)` 对名单里每个地址产出 `{"note", "node_names", "node_count"}`：

- `note`：先取 `cfg_notes`，没有再取额外名单里该地址启用条目的备注。从 `extra_entries` 取而不从 `allow[ip]["note"]` 取：地址同时在 Clash 名单里时，`merge_allow` 保留先放进去的 Clash 来源，备注是空的（`KR:747` 的 `setdefault`）；
- `node_names`：只对来源为节点的地址，节点名用“, ”连接，超过 120 字截断并以“…”结尾；`node_count` 为节点名个数。

结果存进 allow.json 的新顶层字段 `notes`，`sources` 不变。不依赖语言，显示时再拼。

**E. 显示**（两个程序各一份，互相不能 import）：

- 说明 = 用户写的说明在前、节点名在后，非空的用“；”（英文“; ”）连接。节点名部分总带前缀：1 个时为“节点名：a”，多个时为“N 个节点共用：a, b, …”。都空时为“无说明”。
- 列宽按显示宽度补齐（`unicodedata.east_asian_width` 为 W / F 的算 2），来源用短名“Clash 节点 / Clash 直连名单 / 额外名单”。
- 打印前按标准输出的编码把编不出的字符换成 `?`（`screen_text`）：节点名常有中文和国旗，终端用 ISO8859-1 / US-ASCII 时直接打印会抛 `UnicodeEncodeError`，`reload` 会中断。
- `list` 示例：

```text
放行名单（3 条，截至 2026-12-30 08:00:00）：
  地址             来源            说明
  198.51.100.40    Clash 节点      中转机；2 个节点共用：node-a, node-b
  203.0.113.10     Clash 直连名单  网站服务器
  192.0.2.221      Clash 直连名单  无说明
补说明：sudo … config note <地址> <说明>，再 sudo … reload
```

- 最后一行只在有“无说明”时出现。
- `list` 遇到没有 `note` 键的数据（root 程序是旧版，或升级后还没 reload）时：按原格式显示，末尾提示“还没有说明：root 程序升级后运行一次 sudo … reload”。
- `reload` 的每行为“地址 来源 说明 ← 新增”；`← 删除`、“被停用条目挡掉”两类行不变。

**F. 何时生效**：说明在 `reload` 时算好。`_plan_reload` 把 `notes` 的差异并入 `sources_changed`，所以只有说明变化时走现成的“不问 yes、不重装规则，只重写 allow.json”分支（`KR:2015-2027`）；地址有变化时照旧要输 `yes`。自检每 10 秒把 allow.json 的内容写进状态文件，`list` 最迟 10 秒后更新。说明改了没 reload 时不做持续提醒（只影响显示），命令输出和手册写明“改完再 reload 一次”。

### 5.2 接口变更

- 新增命令 `config note IP [说明]`；`config own-server add IP` 可带说明，原写法不变。
- `config.json` 新字段 `notes`；`own_servers` 不变。
- allow.json 新顶层字段 `notes`；`ips`、`device`、`sources` 不变。
- 状态文件 `allow[]` 每条新增 `note`（字符串）、`node_names`（字符串）、`node_count`（整数），只在 allow.json 有 `notes` 时出现；`ip`、`source` 不变。
- `list`、`reload` 的文字输出多一列（仅供人看，仓库内没有程序解析它）。
- 兼容：旧版 root 程序忽略 `config.json` 的 `notes` 并原样保留；它 reload 时若地址或来源有变化，会写出没有 `notes` 的 allow.json；没变化则不重写，`notes` 留着但它不读。旧版 `clash-killswitch` 忽略状态里的新字段。

reference sibling 回补检查：N/A——仓库无 `docs/reference/`，接口说明在操作手册，与本方案同步落地。

## 6. 备选方案与决策

| 备选 | 结论 | 理由 |
| ---- | ---- | ---- |
| `own_servers` 的项允许写成 `{ip, note}` | 否决 | 已开的旧看门狗会把整份名单当空（§3）；退回旧版后会丢项 |
| 说明只能写给自有服务器 | 否决 | 直连名单里有非自有服务器的地址；为写说明把它加进自有服务器，等于多放行受守护的程序直连它 |
| `parse_clash_yaml` 顺带返回节点名 | 否决 | 要改返回值与全部调用处；放行解析不该为显示承担改动 |
| 自检时实时合成说明 | 否决 | 要改自检路径；与额外名单“改完 reload”的习惯也不一致 |
| 用户目录下放“地址 → 说明”文件 | 否决（待办已定） | 与名单脱节，且 AI 会话可改 |

## 7. 影响分析

- **放行范围**：`merge_allow`、规则生成、`ks_allow` 表都不动；`notes` 不进规则。
- **已开的会话**：`own_servers` 与 `result` 等字段不变。看门狗读状态文件只用 `read_killswitch_alert` 里的字段，不读 `allow`。
- **自检**：`allow_entries` 在开关打开时直接调用（`KR:2203`），抛异常会让自检写不出状态。所以 `notes` 类型不对时按没有处理，单条类型不对时按空说明处理，不抛异常。
- **升级当下**：allow.json 还没有 `notes`，`list` 按原格式显示并提示 reload；第一次 reload 若地址没变，不问 `yes`、不重装规则。
- **节点改名**：不会触发“名单过期”提醒（`compute_unlisted` 只比地址），下次 reload 才更新名字。
- **日志**：`cmd_config` 照旧把改动前后的设置全文写进日志，其中会含说明。
- **体积**：最多 32 条、每条说明与节点名各不超过 120 字，状态文件增加不超过约 25 KB；本机 6 条约 1 KB。`config.json` 上限 64 KB，超过会被判为不合格，因此两个写入口都限制说明不超过 64 条。
- **退回上一版**：旧 root 程序的状态里没有说明，`list` 按原格式显示（`clash-killswitch` 仍是新版时末尾多一行提示）；`config.json` 的 `notes` 保留，再升级后仍在。
- **查号码保护**：`cmd_config` 的 `dns-guard` 分支在本方案改动之前返回，不受影响。

## 8. 回归测试

单元测试：

1. `parse_node_names`：同地址两个节点；`name` 在 `server` 前与后；单双引号、双引号转义（含越界的 `\UFFFFFFFF`）、引号内的 ` #`、行尾注释；`servername` 与嵌套 `name` 不取；不可打印字符；域名 server 跳过；行内写法、空文本返回空字典。
2. `allow_notes`：用户说明与节点名并存；说明优先于额外名单备注；同一地址既在直连名单又在额外名单时取到备注；停用条目不取；超过 120 字截断。
3. `config note` 新增、覆盖、删除、删除不存在的；非法地址、超长、不可打印、空白说明、超过 64 条时报错且文件不变；`own_servers`、`dns_guard`、不认识的字段不变。
4. `config own-server add IP 说明`：`own_servers` 仍为纯字符串列表，`guard.load_own_servers` 读出 `ok`；不带说明时不动已有说明；`remove` 保留说明；`add IP1 IP2`、`remove IP 多余词`、`add IP ""` 报用法错误；已在名单时带说明也不写。
5. `reload`：旧 allow.json → 不问 yes、不重装规则、写出 `notes`；再跑一次无变化；改说明后再跑只重写文件；输出含说明列；地址有新增时仍询问。
6. `allow_entries`：无 `notes` 时与原输出相同；`notes` 为列表、单条为字符串、`node_count` 为字符串时不抛异常。
7. `list` 中英文：多节点、说明与节点名并存、“无说明”与提示、全部有说明时无提示、旧数据回落、中文列对齐；名为“中转机；网站服务器”的节点显示时带前缀且不含分隔符；标准输出为 ASCII 时 `list`、`reload`、`config show` 不抛异常。
8. 既有 179 条不改断言、全部通过；`bash scripts/check_public.sh` 通过。

本机端到端（重装后，sudo 由用户执行）：

9. 重装后、reload 前：`list` 按原格式显示并提示 reload；放行地址与重装前相同。
10. `sudo $KS reload`：地址未变则不问 yes；约 10 秒后 `list` 的节点行显示节点名。
11. 用 `config note` 导入说明再 reload：每条都有说明；`config show` 里 `own_servers` 与导入前相同；已开会话的看门狗日志没有新的 `own_servers_config state=invalid`。
12. 锚点规则与 `ks_allow` 表条数与 reload 前相同，`status` 自检为 ok。

## 9. 日志 / 观测点

- `/var/log/clash-killswitch.log`：`config note <地址> set|removed before=… after=…`；reload 仍为 `allow updated count=…`。
- `clash-killswitch list`；状态文件 `allow[]` 的 `note`、`node_names`、`node_count`。
