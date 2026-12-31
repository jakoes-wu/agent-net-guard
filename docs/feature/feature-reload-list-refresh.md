# reload 后名单立即可见，帮助补全 root 命令，状态末尾命令分行

> 2026-12-30 注记：方案已定（用户 12-30 同意“两处小改都做”），代码待落地。

## 1. 背景

- `clash-killswitch list` 读状态文件 `/var/run/clash-killswitch.status` 的 `allow` 字段（`killswitch_status.py` `cmd_list`），该字段只由守护进程自检写（`killswitch-root` `_selfcheck_rules` → `write_status(..., allow=allow_entries(allow))`，每 10 秒一次）。
- `reload` 只重写 `allow.json`（`cmd_reload` 两个分支都只调 `_write_allow`），不碰状态文件。所以 `config note` + `reload` 后马上 `list`，最多 10 秒内仍显示旧说明；`reload` 却已打印“来源说明已更新”，用户以为没生效。
- `clash-killswitch -h`（`killswitch_status.py` MSGS `usage`）的 root 命令只列 on / off / reload / allow-extra list，没列 0.4.0 新加的 `config dns-guard on|off`、`config note`、`rollback`，用户找不到。

## 2. 目标 / 非目标

目标：

1. `reload` 写完 `allow.json` 后，同一把锁里把状态文件的 `allow` 字段换成新名单，`list` 立即显示新说明 / 新地址。
2. `clash-killswitch -h` 补列 `config note`、`config dns-guard on|off`、`rollback`，并指明完整命令见 `killswitch-root -h`。
3. `clash-killswitch status` 末尾的开 / 关 / 刷新名单三条命令改为每条一行（用户 12-30 追加），方便整行拷贝。

非目标：不改自检频率；不让 `reload` 触发整轮自检（不改 `result`、`checked_at`、`allow_count` 等其它字段）；不改 `killswitch-root -h`。

## 3. 假设与约束

- 自检写状态时持同一把用户锁（`cmd_selfcheck` 取 `Lock(0)` 后才 `_selfcheck`），`reload` 在锁内改状态文件不会与自检交错写。
- 状态文件不存在或读不懂（守护进程从未跑过）时 `reload` 不新建它：`read_status()` 返回空字典就跳过，由下一轮自检写。

## 4. 涉及模块

| 区域 | 行号锚点（基线 83123c4） | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| `src/agent_net_guard/data/killswitch/killswitch-root` `_write_allow` 后 | 约 2296 | 新增 | `_refresh_status_allow(data)`：读状态、只换 `allow` 字段、原子写回；任何异常只记日志不抛 |
| 同文件 `cmd_reload` | 约 2266-2290 | 修改 | 两个分支在锁内各调一次 `_refresh_status_allow(data)`：只改说明分支在 `_write_allow` 之后；地址变化分支在 `_load_rules` 之后（装规则失败时不提前显示新名单） |
| 同文件 MSGS `reload_sources` | 约 341 | 修改 | 中英文末尾各补一句“clash-killswitch list 已可看到”，其余不变 |
| `src/agent_net_guard/killswitch_status.py` MSGS `usage` | 约 28-60 | 修改 | 中英文各补三行命令与一句“完整命令：{cmd} -h（不用 sudo）” |
| `src/agent_net_guard/killswitch_status.py` MSGS `line_hint` | 约 97-98 | 修改 | 三条命令由同一行改为每条一行，说明在前、对齐 |
| `tests/test_killswitch.py` | 新增用例 | 新增 | reload 只改说明 / 改地址两条路径后状态文件 `allow` 立即更新、其它字段不变；无状态文件时不新建 |
| `tests/test_public.py` | 新增断言 | 新增 | `-h` 中英文都含 `config note`、`dns-guard`、`rollback` |
| `docs/manual/killswitch-operations.md` | 157、210 | 修改 | 去掉“最多 10 秒才反映”，改为 reload 后立即可见；自检仍每 10 秒刷新 |
| `README.md` / `README.zh-CN.md` | 如有同类说法 | 修改 | 同步 |
| `CHANGELOG.md`、三处版本号 | — | 修改 | 0.4.1 |

## 5. 方案

### 5.1 实现要点

- `_refresh_status_allow(data)`：`st = read_status()`；空则返回；`st["allow"] = allow_entries(data)`；`atomic_write(STATUS_PATH, json.dumps(st, ensure_ascii=False) + "\n", 0o644)`；记日志 `status allow refreshed after reload count=N`。整个函数包 `try/except Exception` 只记日志：显示用字段失败不能让 reload 报错（allow.json 已写成功）。
- 只改 `allow`：`allow_count`、`device` 等由自检核过规则后再写，reload 不越权宣称“已生效”。开关关着时自检同样写 `allow`（list 据 intent 标“未生效”），所以不分开关状态都刷新。
- 不调 `write_status`：它会整份重写、重置 `checked_at` 并处理 `dns_guard` 计数，越权。

### 5.2 接口变更

- 状态文件格式不变，只是 `allow` 字段刷新时机多了 reload。
- `reload` 输出文字（只改说明分支）改措辞；`clash-killswitch -h` 增加内容。无命令、参数变化。
- reference sibling 回补检查：N/A——仓库无 `docs/reference/`。

## 6. 备选方案与决策

- 只在提示里写“约 10 秒后 list 才显示”：零风险但体验差，用户已因此误判一次；否决。
- reload 后直接跑一轮 `_selfcheck`：会扫描 Clash、可能做查号码保护维持，耗时且副作用多；否决。

## 7. 影响分析

- 状态文件的读者：`clash-killswitch status/list`（只读 `allow` 与其它字段）、看门狗 `guard.py`（不读 `allow`，已 grep）。只换 `allow` 不影响看门狗判定。
- 并发：自检与 reload 都在用户锁内写状态；`dns_guard` 字段原样保留（读-改-写），不会丢改回计数。
- 失败路径：读写状态异常只记日志，reload 退出码与输出不变。

## 8. 回归测试

1. 单测：只改说明的 reload → 状态 `allow` 带新说明，`checked_at`、`result`、`dns_guard` 与之前相同。
2. 单测：地址变化的 reload（非交互）→ 状态 `allow` 为新名单。
3. 单测：无状态文件时 reload 不新建状态文件。
4. 单测：`-h` 中英文含新命令。
4b. 单测：`line_hint` 中英文各 3 行、每行一条 sudo 命令（`test_status_hint_one_command_per_line`）。
5. 全量单测 `python3 -m unittest tests.test_public tests.test_killswitch` 通过。
6. 本机：装新 root 程序后 `config note <IP> <说明>` + `reload`，紧接着（1 秒内）`clash-killswitch list` 显示新说明；`status` 自检仍 ok。

## 9. 日志 / 观测点

- `/var/log/clash-killswitch.log`：`status allow refreshed after reload count=N`；失败时 `status allow refresh failed: <err>`。
