# claude-net-guard

[English](README.md) | **简体中文**

[![Release](https://img.shields.io/github/v/release/jakoes-wu/claude-net-guard)](https://github.com/jakoes-wu/claude-net-guard/releases)
[![CI](https://github.com/jakoes-wu/claude-net-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/jakoes-wu/claude-net-guard/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/claude-net-guard)](https://pypi.org/project/claude-net-guard/)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![Platform](https://img.shields.io/badge/platform-macOS-lightgrey)

让 Mac 上的 Claude Code 只经 Clash 上网：网络不合规时 `claude` 拒绝启动；运行中 Clash 的 TUN 一断，`claude` 就被暂停。

```sh
pipx install claude-net-guard
claude-net-guard-setup install-shim     # 把 `claude` 包装脚本复制到 ~/.local/share/claude-net-guard/bin
```

然后把该目录放到 `PATH` 最前面，照常运行 `claude` 即可。

![claude-net-guard 演示：安装包装脚本、Clash TUN 关闭时 claude 被拒绝启动、查看断网开关状态](https://raw.githubusercontent.com/jakoes-wu/claude-net-guard/main/docs/assets/demo.gif)

<sub>演示连的是假的 Clash 控制接口，路径和数字都是示例。</sub>

- **每次启动前检查** —— Clash TUN 已开启并处于启用状态、访问公网的路由经过它、Clash 不是直连模式、本机代理端口
  连得上，否则 `claude` 不启动。
- **运行中盯着** —— 约每秒一次，路由变化或 Clash 内核退出时立即检查。网络一出问题，整个 `claude` 进程树被暂停，
  恢复后自动继续。
- **拦下直连** —— 经物理网卡直接连公网的进程会被结束；被 Clash 经 `DIRECT` 出站发出去的连接会被断开。
- **可选的整机断网开关** —— 一组 pf 防火墙规则，只放行经 Clash、Clash 节点和放行名单的流量；Clash 退出后任何程序
  都上不了公网。
- **中英文** —— `claude-net-guard-setup lang zh` 切换提示语言，默认英文。

## 工作原理

```text
claude ──▶ 包装脚本 `claude`（排在 PATH 最前）
             ├─ claude-net-guard check ──▶ 不合规：打印原因，退出码 75
             ├─ claude-net-guard watch ──▶ 暂停 / 结束进程 / 断开连接
             └─ 真正的 claude（PATH 里的下一个，在前台运行）
```

包装脚本是一个很短的 `sh` 脚本。它在 `PATH` 里找下一个不是自己的 `claude`，先做检查，再在后台起看门狗，然后在前台
运行真正的 `claude`，参数和退出码原样透传。按名字调用 `claude` 的启动命令（例如
[multi-claude](https://github.com/jakoes-wu/multi-claude) 生成的 `claude-<账号>`）同样经过包装脚本。

看门狗通过 Clash Verge Rev 服务模式的控制接口读取 Clash 状态
（`/var/run/clash-verge-service/users/<uid>/verge-mihomo.sock`）。它用系统自带的 `/usr/bin/python3` 运行，只用标准库。
检查本身出错时，它宁可暂停 `claude`，也不放任未经检查的流量。看门狗退出时 `claude` 若仍处于暂停状态，会结束这些进程。

整机断网开关独立、可选。一个 root 程序装好 pf 锚点和一个 launchd 守护进程，守护进程每 10 秒自检一次。断网开关失效时
看门狗只提醒，不会因此暂停 `claude`。

## 准备工作

- macOS，有系统 Python `/usr/bin/python3`（随命令行工具安装：`xcode-select --install`）。
- [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev)，开启**服务模式**和 **TUN**。
- 安装本包需要 Python 3.9+ 和 [pipx](https://pipx.pypa.io/)（`brew install pipx`）。
- 仅断网开关需要：管理员账号。安装它以及 `on` / `off` / `reload` / `config` 要用 `sudo`；包装脚本、看门狗和
  `claude-killswitch status` 都不用。

## 安装

```sh
pipx install claude-net-guard
claude-net-guard-setup install-shim
```

`install-shim` 把三个文件（`claude`、`claude-net-guard`、`claude-killswitch`）复制到
`~/.local/share/claude-net-guard/bin`（可用 `--dir` 换目录）。是复制而不是链接：包装脚本用 `/usr/bin/python3` 运行它们，
不依赖 pipx 环境。目标位置已有内容不同的文件时，旧文件保留为 `<文件名>.bak.<时间戳>`。每次升级后重新运行一次
`install-shim`。

## 快速上手

1. 把包装脚本所在目录放到 `PATH` 最前面，排在真正 `claude` 所在目录（官方安装为 `~/.local/bin`）之前。在 `~/.zshrc` 里：

   ```sh
   export PATH="$HOME/.local/share/claude-net-guard/bin:$PATH"
   ```

2. 新开一个终端，检查安装。它会把复制出去的文件和包里的比对，并确认 `PATH` 里第一个 `claude` 就是包装脚本：

   ```sh
   claude-net-guard-setup install-shim --check
   ```

3. 检查一次网络，然后照常使用 `claude`：

   ```sh
   claude-net-guard check      # 合规返回 0，否则打印原因并返回 1
   claude
   ```

4. 可选：安装整机断网开关。下面的命令导出它的三个文件，并打印它们的哈希值和要在干净 shell 里执行的 `sudo` 步骤：

   ```sh
   claude-net-guard-setup killswitch-files --out ~/claude-killswitch-files
   ```

   按打印的步骤执行（`install-root.sh`，然后 `config set-clash-user <你的用户名>`、`reload`、`on`），再用
   `claude-killswitch status` 查看。完整说明见[断网开关操作手册](docs/manual/killswitch-operations.md)。

## 命令

| 命令 | 作用 |
| ---- | ---- |
| `claude-net-guard check` | 检查一次；合规返回 0，否则打印原因并返回 1 |
| `claude-net-guard watch --root PID` | 运行期看门狗；由包装脚本启动，不手动运行 |
| `claude-net-guard-setup install-shim [--dir DIR] [--check]` | 复制包装脚本文件，或检查它们 |
| `claude-net-guard-setup killswitch-files --out DIR` | 导出断网开关文件，附哈希值和安装步骤 |
| `claude-net-guard-setup lang [en\|zh]` | 查看或设置当前用户的输出语言 |
| `claude-killswitch status` / `list` | 断网开关状态和放行名单，只读，不用 `sudo` |
| `sudo /usr/local/libexec/claude-killswitch/killswitch-root -h` | 断网开关控制：`on`、`off`、`reload` 等 |

包装脚本拒绝启动 `claude` 时退出码为 75，在 `PATH` 里找不到真正的 `claude` 时为 127；其余情况返回 `claude` 自己的退出码。

| 环境变量 | 作用 |
| ---- | ---- |
| `CLAUDE_NET_GUARD=off` | 本次运行跳过检查和看门狗（会打印警告） |
| `CLAUDE_NET_GUARD_LANG=en\|zh` | 输出语言；优先于 `claude-net-guard-setup lang` |
| `CLAUDE_NET_GUARD_SOCK` | 控制接口路径，你的不是 Clash Verge Rev 默认位置时用 |
| `CLAUDE_NET_GUARD_PROBE_IP` | 用来检查路由是否经过 TUN 的地址（默认 `1.1.1.1`） |
| `CLAUDE_NET_GUARD_INTERVAL` | 两次完整检查之间的秒数（默认 1） |

## 文件位置

| 路径 | 内容 |
| ---- | ---- |
| `~/.local/share/claude-net-guard/bin/` | 包装脚本及两个配套副本 |
| `~/.config/claude-net-guard/lang` | 你选的语言（`en` 或 `zh`） |
| `~/Library/Logs/claude-net-guard.log` | 日志：`refuse`、`pause`、`resume`、`kill_session`、`kill_proc` 等 |
| `/Library/Application Support/claude-net-guard/config.json` | root 所有的设置：Clash 用户、自有服务器、语言 |
| `/usr/local/libexec/claude-killswitch/` | 断网开关程序 |
| `/Library/Application Support/claude-killswitch/` | 断网开关状态与放行名单（仅 root） |
| `/Library/LaunchDaemons/com.claude.killswitch.plist` | 断网开关自检守护进程 |
| `/var/run/claude-killswitch.status` | 断网开关状态，`claude-killswitch status` 和看门狗读取 |
| `/var/log/claude-killswitch.log` | 断网开关日志 |

## 支持的平台

| 项目 | 支持情况 |
| ---- | ---- |
| macOS 27，Apple 芯片 | 在 macOS 27.3（arm64）上手工实测：包装脚本、看门狗、断网开关 |
| 其它 macOS 版本、Intel Mac | 未测试 |
| Linux、Windows | 不支持：看门狗用到 macOS 的路由套接字和 `lsof`，断网开关用到 pf 和 launchd |
| Clash 客户端 | Clash Verge Rev 服务模式（已测试）；其它基于 mihomo 的客户端可用 `CLAUDE_NET_GUARD_SOCK` 指定（未测试） |
| Python | 本包需要 3.9+；包装脚本和看门狗用 `/usr/bin/python3` 运行 |

CI 在 GitHub 的 macOS 机器上用 Python 3.9 和 3.12 运行：代码检查、单元测试、隐私扫描、打包并运行各命令的 `-h`。
端到端测试 `tests/run.py` 会启动真实进程，在 Mac 上手工运行（见 [CONTRIBUTING](CONTRIBUTING.md)）。

## 安全说明

- 闸门以你的用户身份运行。同一用户下的程序也能停掉它，或设 `CLAUDE_NET_GUARD=off`。它防的是误操作和网络故障，
  不防恶意进程。断网开关以 root 运行，管整台 Mac。
- `claude` 只能直连 root 所有的设置文件里列出的自有服务器，名单用 `sudo killswitch-root config own-server add|remove`
  修改。这个设置文件只由断网开关程序写，所以要放行自有服务器得先装断网开关（不必打开它）。每个地址还必须在 Clash
  的 `route-exclude-address` 里；只看 Clash 运行中的配置不可信，因为你的用户就能改它。
- 只安装哈希值与 `killswitch-files` 打印结果一致的文件，并按打印的步骤在干净 shell（`/bin/zsh -f`）里执行。

## 常见问题

**被拦了，先看哪里？**
运行 `claude-net-guard check`，它会打印全部原因；再看 `~/Library/Logs/claude-net-guard.log`。断网开关的问题用
`claude-killswitch status` 查看。

**Clash 本身坏了，我要运行 `claude update`。**
运行 `CLAUDE_NET_GUARD=off claude update`，只对这一次跳过检查和看门狗。

**会话被结束了，而不是暂停。**
是 `claude` 主进程自己经物理网卡连了出去。这种连接会一直绑在物理网卡上，无法安全地恢复会话。修好网络后运行
`claude --resume` 继续。

**管得到 Claude 桌面版或其它程序吗？**
包装脚本和看门狗只管经包装脚本启动的 `claude`。整机断网开关管整台 Mac 上的所有程序。

## 卸载

```sh
sudo /usr/local/libexec/claude-killswitch/killswitch-root uninstall   # 只在装过断网开关时运行
rm -r ~/.local/share/claude-net-guard ~/.config/claude-net-guard
pipx uninstall claude-net-guard
```

再从 `~/.zshrc` 删掉 `PATH` 那一行。断网开关的 `uninstall` 会删除它的程序、守护进程、状态，以及
`/Library/Application Support/claude-net-guard` 里的设置。日志 `~/Library/Logs/claude-net-guard.log` 和
`/var/log/claude-killswitch.log` 保留，不需要可自行删除。

## 参与贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。单元测试：

```sh
/usr/bin/python3 -m unittest tests.test_public tests.test_killswitch
```

## 许可证

[MIT](LICENSE)
