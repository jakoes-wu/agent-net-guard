# agent-net-guard

[English](README.md) | **简体中文**

[![Release](https://img.shields.io/github/v/release/jakoes-wu/agent-net-guard)](https://github.com/jakoes-wu/agent-net-guard/releases)
[![CI](https://github.com/jakoes-wu/agent-net-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/jakoes-wu/agent-net-guard/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/agent-net-guard)](https://pypi.org/project/agent-net-guard/)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![Platform](https://img.shields.io/badge/platform-macOS-lightgrey)

让 Mac 上的 Claude Code 和 Codex CLI 只经 Clash 上网：网络不合规时 `claude`、`codex` 拒绝启动；运行中 Clash 的 TUN
一断，它们就被暂停。另有可选的整机断网开关（`clash-killswitch`），Clash 不在时整台 Mac 都上不了公网。

```sh
pipx install agent-net-guard
agent-net-guard-setup install-shim     # 把 `claude`、`codex` 包装脚本复制到 ~/.local/share/agent-net-guard/bin
```

然后把该目录放到 `PATH` 最前面，照常运行 `claude`、`codex` 即可。

![agent-net-guard 演示：安装包装脚本、Clash TUN 关闭时 claude 与 codex 被拒绝启动、查看断网开关状态](https://raw.githubusercontent.com/jakoes-wu/agent-net-guard/main/docs/assets/demo.gif)

<sub>演示连的是假的 Clash 控制接口，路径和数字都是示例。</sub>

本包分两部分，互不依赖，可以只用其中一个。

**看门狗**（`agent-net-guard`，管在终端里启动的 `claude` 和 `codex`）：

- **每次启动前检查** —— Clash TUN 已开启并处于启用状态、访问公网的路由经过它、Clash 不是直连模式、本机代理端口
  连得上，否则程序不启动。
- **运行中盯着** —— 约每秒一次，路由变化或 Clash 内核退出时立即检查。网络一出问题，整个进程树被暂停，恢复后
  自动继续。
- **拦下直连** —— 经物理网卡直接连公网的进程会被结束；被 Clash 经 `DIRECT` 出站发出去的连接会被断开。
- **覆盖 Codex HUD** —— `codex` 跑在 Codex HUD 起的私有 tmux 会话里时，看门狗同样跟进去管。

看门狗管不到下面这些，只能靠断网开关：

- 不经 `PATH` 上包装脚本启动的程序（桌面应用、自带程序文件的编辑器插件）；
- 包装脚本退出后仍在运行的 `codex`：`codex remote-control` / `app-server`、以 `--detach` 启动的 Codex HUD、从 HUD
  的 tmux 会话分离（detach）后留在后台的、HUD 的 cmux 后端；
- Codex HUD 的状态目录路径含空格时：不跟随它的 tmux 会话（日志记一次 `tmux_follow_skip`），其中的 `codex` 只有启动
  检查。

**整机断网开关**（`clash-killswitch`，可选，管整台 Mac）：

- 一组 pf 防火墙规则，只放行经 Clash、Clash 节点和放行名单的流量；Clash 退出后任何程序（含桌面应用、浏览器）都上
  不了公网。一个 launchd 守护进程每 10 秒自检一次规则。

两部分都支持中英文：`agent-net-guard-setup lang zh` 切换提示语言，默认英文。

## 工作原理

```text
claude / codex ──▶ 同名包装脚本（排在 PATH 最前）
                     ├─ agent-net-guard check ──▶ 不合规：打印原因，退出码 75
                     ├─ agent-net-guard watch ──▶ 暂停 / 结束进程 / 断开连接
                     └─ 真正的 claude / codex（PATH 里的下一个，在前台运行）
```

包装脚本是同一个很短的 `sh` 脚本，装成两个名字。它在 `PATH` 里找下一个与自己同名、但不是自己的程序，先做检查，
再在后台起看门狗，然后在前台运行真正的程序，参数和退出码原样透传。按名字调用 `claude`、`codex` 的启动命令（例如
[multi-claude](https://github.com/jakoes-wu/multi-claude)、[multi-codex](https://github.com/jakoes-wu/multi-codex)
生成的各账号启动命令）同样经过包装脚本。

看门狗通过 Clash Verge Rev 服务模式的控制接口读取 Clash 状态
（`/var/run/clash-verge-service/users/<uid>/verge-mihomo.sock`）。它用系统自带的 `/usr/bin/python3` 运行，只用标准库。
检查本身出错时，它宁可暂停程序，也不放任未经检查的流量。看门狗退出时程序若仍处于暂停状态，会结束这些进程。

程序的主进程自己经物理网卡直连时，整个会话被结束（这种连接会一直绑在物理网卡上，暂停后无法安全恢复）；子进程
直连时只结束那个子进程。`codex` 的主进程这样认定：从启动的进程沿“只有一个子进程”的链往下走，越过原生程序前面那
几层 Node.js 启动外壳，停在第一个有网络连接的进程。

整机断网开关独立运作。一个 root 程序装好 pf 锚点和上面的 launchd 守护进程。断网开关失效时看门狗只提醒，不会因此
暂停任何程序。

## 准备工作

- macOS，有系统 Python `/usr/bin/python3`（随命令行工具安装：`xcode-select --install`）。
- [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev)，开启**服务模式**和 **TUN**。
- 安装本包需要 Python 3.9+ 和 [pipx](https://pipx.pypa.io/)（`brew install pipx`）。
- 仅断网开关需要：管理员账号。安装它以及 `on` / `off` / `reload` / `config` 要用 `sudo`；包装脚本、看门狗和
  `clash-killswitch status` 都不用。

## 安装

```sh
pipx install agent-net-guard
agent-net-guard-setup install-shim
```

`install-shim` 把四个文件（`claude`、`codex`、`agent-net-guard`、`clash-killswitch`）复制到
`~/.local/share/agent-net-guard/bin`（用 `--dir` 换目录；只包装一个程序用 `--programs claude` 或
`--programs codex`）。复制的是独立副本而不是链接：包装脚本用 `/usr/bin/python3` 运行它们，与 pipx 环境无关。目标处已有
内容不同的同名文件时，先另存为 `<文件名>.bak.<时间戳>`。每次升级后都要重新运行一次 `install-shim`。

只想用断网开关的，可以跳过 `install-shim`，直接看下面第 4 步。

## 快速上手

1. 把包装脚本目录放到 `PATH` 最前面，排在真正的 `claude`、`codex` 所在目录之前。在 `~/.zshrc` 里加：

   ```sh
   export PATH="$HOME/.local/share/agent-net-guard/bin:$PATH"
   ```

2. 新开一个终端，核对安装：它比较副本与包里的文件是否一致，并检查 `PATH` 里第一个 `claude`、`codex` 是不是包装
   脚本：

   ```sh
   agent-net-guard-setup install-shim --check
   ```

3. 先检查一次网络，然后照常使用 `claude`、`codex`：

   ```sh
   agent-net-guard check      # 合规时退出码 0，否则打印原因并以 1 退出
   claude
   codex
   ```

4. 可选：安装断网开关。下面的命令导出它的三个文件，并打印哈希值和要在干净 shell 里执行的 `sudo` 步骤：

   ```sh
   agent-net-guard-setup killswitch-files --out ~/clash-killswitch-files
   ```

   照打印的步骤做（`install-root.sh`，然后 `config set-clash-user <你的用户名>`、`reload`、`on`），再用
   `clash-killswitch status` 确认。完整说明见[断网开关操作手册](docs/manual/killswitch-operations.md)。

## 从 claude-net-guard 0.1.0 升级

0.2.0 改了包名和命令名，旧名字不再保留：

```sh
pipx uninstall claude-net-guard
pipx install agent-net-guard
agent-net-guard-setup install-shim
```

把 `~/.zshrc` 里的 `~/.local/share/claude-net-guard/bin` 改成 `~/.local/share/agent-net-guard/bin`，新开终端运行
`agent-net-guard-setup install-shim --check`（旧目录仍在 `PATH` 里时它会指出来）。然后删掉
`~/.local/share/claude-net-guard` 和 `~/.config/claude-net-guard`；原来用中文的，再运行一次
`agent-net-guard-setup lang zh`。

装过 0.1.0 断网开关的，照第 4 步装新版即可：新版的 `install-root.sh` 会接过旧版的设置、状态和放行名单，先把新规则
装好，再卸掉旧版。细节见[断网开关操作手册](docs/manual/killswitch-operations.md)。

## 命令

| 命令 | 作用 |
| ---- | ---- |
| `agent-net-guard check [--prog claude\|codex]` | 检查一次；合规退出码 0，否则打印原因并以 1 退出 |
| `agent-net-guard watch --root PID` | 运行中的看门狗，由包装脚本拉起，不用手工运行 |
| `agent-net-guard-setup install-shim [--dir DIR] [--programs 列表] [--check]` | 复制包装脚本等文件，或核对已装副本 |
| `agent-net-guard-setup killswitch-files --out DIR` | 导出断网开关的文件，附哈希值和安装步骤 |
| `agent-net-guard-setup lang [en\|zh]` | 查看或设置本用户的输出语言 |
| `clash-killswitch status` / `list` | 断网开关状态与放行名单，只读，不用 `sudo` |
| `sudo /usr/local/libexec/clash-killswitch/killswitch-root -h` | 断网开关控制：`on`、`off`、`reload` 等 |

包装脚本拒绝启动程序时退出码为 75，在 `PATH` 里找不到真正的程序时为 127，其余情况透传程序自己的退出码。

| 环境变量 | 作用 |
| ---- | ---- |
| `AGENT_NET_GUARD=off` | 本次跳过检查和看门狗（会打印警告） |
| `AGENT_NET_GUARD_LANG=en\|zh` | 输出语言，优先于 `agent-net-guard-setup lang` 的设置 |
| `AGENT_NET_GUARD_SOCK` | 控制接口 socket 路径，不是 Clash Verge Rev 默认位置时设置 |
| `AGENT_NET_GUARD_PROBE_IP` | 路由必须经过 TUN 的探测地址（默认 `1.1.1.1`） |
| `AGENT_NET_GUARD_INTERVAL` | 两次完整检查之间的秒数（默认 1） |

## 文件位置

| 路径 | 内容 |
| ---- | ---- |
| `~/.local/share/agent-net-guard/bin/` | 两个包装脚本及两个辅助副本 |
| `~/.config/agent-net-guard/lang` | 语言选择（`en` 或 `zh`） |
| `~/Library/Logs/agent-net-guard.log` | 日志：`refuse`、`pause`、`resume`、`kill_session`、`kill_proc`、`tmux_follow` 等 |
| `/Library/Application Support/clash-killswitch/config.json` | root 所有的设置：Clash 用户、自有服务器、语言 |
| `/Library/Application Support/clash-killswitch/state/` | 断网开关状态与放行名单（仅 root 可读） |
| `/usr/local/libexec/clash-killswitch/` | 断网开关程序 |
| `/Library/LaunchDaemons/io.github.jakoes-wu.clash-killswitch.plist` | 断网开关自检守护进程 |
| `/var/run/clash-killswitch.status` | 断网开关状态，供 `clash-killswitch status` 和看门狗读取 |
| `/var/log/clash-killswitch.log` | 断网开关日志 |

## 支持的平台

| 项目 | 支持情况 |
| ---- | ---- |
| Apple 芯片上的 macOS 27 | 在 macOS 27.3（arm64）上人工测过：包装脚本、看门狗、断网开关 |
| 其他 macOS 版本、Intel Mac | 未测试 |
| Linux、Windows | 不支持：看门狗用到 macOS 的路由 socket 和 `lsof`，断网开关用到 pf 和 launchd |
| Clash 客户端 | Clash Verge Rev 服务模式（已测）；其他基于 mihomo 的客户端可用 `AGENT_NET_GUARD_SOCK` 指定（未测） |
| Codex HUD | 跟随它的私有 tmux 会话（用 tmux 3.7b 和仿 HUD 启动方式的替身测过） |
| Python | 安装本包需 3.9+；包装脚本和看门狗用 `/usr/bin/python3` 运行 |

CI 在 GitHub 的 macOS 机器上用 Python 3.9 和 3.12 运行：静态检查、单元测试、隐私扫描、打包，以及各命令的 `-h`。
端到端测试 `tests/run.py` 要起真实进程，在 Mac 上手工运行（见 [CONTRIBUTING](CONTRIBUTING.md)）。

## 安全说明

- 看门狗以你的用户身份运行。同一用户下运行的程序也能停掉它，或设置 `AGENT_NET_GUARD=off`。它防的是误操作和网络
  故障，不防恶意进程。断网开关以 root 运行，覆盖整台 Mac。
- `claude`、`codex` 只能直连 root 所有的设置文件里列出的自有服务器，用 `sudo killswitch-root config own-server add|remove`
  修改。只有断网开关程序会写这个文件，所以放行自有服务器需要先装好断网开关（不必打开）。每个地址还必须在 Clash 的
  `route-exclude-address` 里；只看 Clash 运行中的配置不可信，因为你的用户就能改它。
- 只用哈希值与 `killswitch-files` 打印结果一致的文件安装断网开关，并按打印的步骤在干净 shell（`/bin/zsh -f`）里执行。

## 常见问题

**有东西被拦了，先看哪里？**
运行 `agent-net-guard check`，它会列出全部原因。再看 `~/Library/Logs/agent-net-guard.log`。断网开关用
`clash-killswitch status`。

**Clash 本身坏了，我要先 `claude update`。**
运行 `AGENT_NET_GUARD=off claude update`，只在这一次跳过检查和看门狗。

**我的会话被结束了，而不是暂停。**
是主进程自己经物理网卡直连了。这种连接会一直绑在物理网卡上，会话无法安全恢复。修好网络后用 `claude --resume`
或 `codex resume --last` 继续。

**Codex HUD 的界面不动了。**
`codex` 被暂停期间，看门狗把 Codex HUD 的私有 tmux 会话也一起暂停（否则 tmux 会立即把被暂停的程序放开）。网络恢复
合规后自动继续。

**桌面应用或其他程序管不管？**
看门狗只管经包装脚本启动、且包装脚本仍在运行的 `claude`、`codex`（管不到的情形见上文）。断网开关管整台 Mac 上的
所有程序。

## 卸载

```sh
sudo /usr/local/libexec/clash-killswitch/killswitch-root uninstall   # 只在装过断网开关时需要
rm -r ~/.local/share/agent-net-guard ~/.config/agent-net-guard
pipx uninstall agent-net-guard
```

再删掉 `~/.zshrc` 里的 `PATH` 那一行。断网开关的 `uninstall` 会删除它的程序、守护进程、状态以及
`/Library/Application Support/clash-killswitch` 下的设置。日志 `~/Library/Logs/agent-net-guard.log` 和
`/var/log/clash-killswitch.log` 会保留，需要时自行删除。

## 参与贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。单元测试：

```sh
/usr/bin/python3 -m unittest tests.test_public tests.test_killswitch
```

## 许可证

[MIT](LICENSE)。与 Anthropic、OpenAI 及 Clash 各项目无关；Claude Code、Codex、Clash 是各自所有者的名称。
