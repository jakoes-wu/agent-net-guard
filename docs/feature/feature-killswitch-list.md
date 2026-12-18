# 整机断网开关：免 sudo 查看放行名单

> 2026-12-17 注记（0.2.0 改名）：包改名为 agent-net-guard（源码 `src/agent_net_guard/`，包装脚本 `data/agent-shim` 装成 claude、codex 两个名字），断网开关改名为 clash-killswitch（程序 `/usr/local/libexec/clash-killswitch/`、标签 `io.github.jakoes-wu.clash-killswitch`、锚点 `com.apple/clash-killswitch`、状态 `/Library/Application Support/clash-killswitch/state/`、设置 `/Library/Application Support/clash-killswitch/config.json`）。文中旧名字是当时的记录，不再回改；改名与 codex 支持见 [改名方案](feature-agent-rename.md)。

> 2026-12-17 注记（公开发布）：文中路径与部署方式是公开前的旧布局。现在源码在 `src/claude_net_guard/`（包装脚本 `data/claude`、看门狗 `guard.py`、状态命令 `killswitch_status.py`、断网开关 `data/killswitch/`），由 `claude-net-guard-setup install-shim` 复制安装；自有服务器名单从看门狗里写死改为 root 设置文件（`killswitch-root config own-server`）；Clash 用户由 `config set-clash-user` 指定。详见 [公开发布方案](feature-public-release.md)。

> 2026-12-13 注记：用户同意本做法（“照这个做法做”）；代码已落地（`killswitch/killswitch-root` 的 `allow_entries`、`allow_entries_safe`、`write_status` 的 `allow` 字段；`bin/claude-killswitch` 的 `cmd_list`），单测 47 项通过；代码评审 1 轮可合并（5 条低级已修）；`tests/run.py` 24/25，T15b 失败为 multi-claude 启动前查出口国家偶发 TLS 断开（10 次 4 次，与本改动无关）；L4 待用户重装后实测。

## 1. 背景

放行名单存在 root 700 目录里的 `allow.json`（`killswitch/killswitch-root:39-40`），普通用户看不到；现有看法都要 sudo：读 `allow.json`、`pfctl -a com.apple/claude-killswitch -t ks_allow -T show`、`reload`。`claude-killswitch status` 只显示条数（`bin/claude-killswitch:48`）。用户要求不用 sudo 也能看名单。

## 2. 目标 / 非目标

- 目标：新增只读命令 `claude-killswitch list`，列出当前放行名单的每个地址与来源，并标明开关开着（名单生效中）还是关着（名单未生效）。
- 非目标：不提供免 sudo 修改名单的途径；不改名单合并规则、防火墙规则与看门狗逻辑。

## 3. 假设与约束

- 名单内容（公网地址 + 来源 / 备注）不按机密处理：节点与直连地址本就在 claude 会话可读的 `clash-verge.yaml` 里，额外名单的地址与备注也写在方案文档中（用户 12-13 已知悉并同意）。
- 改 root 程序后须用户按操作手册第 9 节重装才生效；重装前新的 `list` 读到的是旧版状态文件（没有名单字段），要给出明确提示，不能报错退出或显示空名单冒充“没有放行”。

## 4. 涉及模块

| 区域 | 行号锚点（main `afc3ddc`） | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| `killswitch/killswitch-root` 纯函数区 | `compute_extra_pending` 之后（`:333-336` 邻近） | 新增 | `allow_entries(data)`：把 `allow.json` 数据转成 `[{"ip","source"}]`，形状不对返回空列表 |
| `killswitch/killswitch-root` `load_allow` 之后 | `:478-483` 邻近 | 新增 | `allow_entries_safe()`：读 `allow.json` 并转换，读或解析失败返回空列表（不让自检因此中断） |
| `killswitch/killswitch-root` `write_status` | `:721-735` | 修改 | 状态多一个字段 `allow`（缺省空列表） |
| `killswitch/killswitch-root` `_off` | `:879` | 修改 | 写状态时带上 `allow_entries_safe()` |
| `killswitch/killswitch-root` `_selfcheck` | `:901`、`:941` | 修改 | 关着时带 `allow_entries_safe()`；开着时带 `allow_entries(allow)`；`:905`“没有放行名单”保持空列表 |
| `bin/claude-killswitch` | `USAGE :17-27`、`cmd_status :46-55`、`main :60-67` | 修改 / 新增 | 新增 `cmd_list`；`main` 接受 `list`；`status` 名单行加“`claude-killswitch list` 查看” |
| `tests/test_killswitch.py` | `U6Status` 之后 | 新增 | `allow_entries` 单测；`claude-killswitch list` 三种状态文件的输出 |
| `docs/manual/killswitch-operations.md` | 第 2、3、5 节 | 修改 | 速查表与“看名单”说明改用 `list` |

## 5. 方案

### 5.1 实现要点

- `allow_entries(data)`：`data` 为 dict 且 `ips` 为列表时，按 `ips` 顺序输出 `{"ip": ip, "source": sources.get(ip, "")}`，最多 `ALLOW_MAX` 条；其它情况返回 `[]`。
- 自检每 10 s 整份重写状态时带上名单，`on` / `off` 当场写；`reload` 不写状态，名单变化最迟在下一次自检（≤10 s）反映到 `list`。
- `claude-killswitch list` 读 `/var/run/claude-killswitch.status`：
  - 文件不存在：同 `status`，打印“整机断网开关未安装”，退出码 0；
  - 读不懂：stderr 报错，退出码 1；
  - 没有 `allow` 字段：打印“开关程序是旧版，状态里没有名单；请按操作手册第 9 节重装，或用 sudo … 查看”，退出码 0；
  - 正常：首行“开关设定：打开（名单生效中）”或“关闭（名单未生效）”，再“放行名单（N 条，<上次自检时间>）：”，每行“地址 来源”；名单为空打印“放行名单为空”。

### 5.2 接口变更

- 状态文件 `/var/run/claude-killswitch.status` 新增字段 `allow`：`[{"ip": str, "source": str}]`。向后兼容：看门狗（`bin/claude-net-guard` 的 `read_killswitch_alert`）只按键名读既有字段，多一个字段不影响；旧版 root 程序写的状态没有该字段，`list` 按上面第三种情况处理。
- 命令 `claude-killswitch` 新增子命令 `list`；`status`、`-h` 保持。
- 无 `docs/reference/*` 改动。

## 6. 备选方案与决策

- 另写一个 644 的名单文件：多一个文件要在安装、卸载里维护，状态文件已是 root 写、所有人可读的现成通道，选择复用。
- 把 `allow.json` 改成 644：它所在目录是 700，要连目录权限一起放开，暴露面更大，不选。

## 7. 影响分析

- 正向：`write_status` 的调用方只有 `_off`、`_selfcheck`（3 处），都改；看门狗读状态文件只取既有键（`bin/claude-net-guard` `read_killswitch_alert`），新字段不改变提醒逻辑。
- 运行时：自检关着时多读一次 `allow.json`（几百字节），每 10 s 一次；状态文件从约 190 字节增到约 1 KB（名单上限 32 条、备注上限 120 字）。
- 失败路径：`allow.json` 损坏时 `allow_entries_safe()` 返回空列表，自检照常写状态（开着时原本就会在 `load_allow` 处失败，行为不变）。
- 可见性：名单变成所有本机程序可读，见 §3。

## 8. 回归测试

| 编号 | 做法 | 判据 |
| ---- | ---- | ---- |
| L1 | 单测 `allow_entries`：正常数据、缺 `sources`、`ips` 不是列表、`None` | 输出顺序与 `ips` 一致；后三种分别为来源空串、`[]`、`[]` |
| L2 | 单测 `claude-killswitch list`：状态文件分别为开着带名单、关着带名单、没有 `allow` 字段、不存在 | 输出首行与名单行符合 §5.1；退出码 0 |
| L3 | 原有单测 38 项、`tests/run.py` 全量 | 全部通过 |
| L4 | 用户重装后实测：`claude-killswitch list` | 与 `sudo cat …/allow.json` 的地址和来源一致；`off` 后首行变“关闭（名单未生效）”，`on` 后恢复 |

## 9. 日志 / 观测点

- 不新增日志；状态文件 `allow` 字段即观测点：`python3 -c 'import json;print(json.load(open("/var/run/claude-killswitch.status"))["allow"])'`。
