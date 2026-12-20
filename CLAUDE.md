# agent-net-guard 项目说明

- **改坏了会让受守护的程序起不来**：包装脚本报错或看门狗误判，所有经包装脚本启动的程序（名单见
  `~/.config/agent-net-guard/programs`，默认 claude、codex、agy）都会被拒绝启动或
  被暂停。应急用 `AGENT_NET_GUARD=off claude ...`。改动先在工作树里测好，装到本机用 `agent-net-guard-setup install-shim`。
- **运行环境**：`data/agent-shim`（按程序名单装成多个名字）是 POSIX `sh`，外部命令一律写绝对路径；`guard.py` 与 `killswitch_status.py` 被复制出去后用 macOS 自带
  `/usr/bin/python3`（3.9）运行，root 程序 `data/killswitch/killswitch-root` 用命令行工具里的
  `/Library/Developer/CommandLineTools/usr/bin/python3 -I` 运行；都只用标准库、不 import 包内模块，不引入第三方依赖。
- **中英文**：面向用户的文字一律进各文件的 `MSGS` 表（英文、中文各一份），日志保持英文；状态文件里存代码，显示时再翻译。
- **验证**：单元测试 `/usr/bin/python3 -m unittest tests.test_public tests.test_killswitch`；端到端
  `/usr/bin/python3 tests/run.py`（除 T7 外都用假控制接口 `tests/fakectl.py`；T7 要真实 Clash TUN、会经物理网卡直连一次，
  T15、T17 会运行本机 multi-claude、multi-codex 启动命令，有别的会话在用网时加 `--skip T7,T15,T17`；T18 用真 tmux、不联网）。
- **HUD 的 tmux**：看门狗暂停时必须先停 Codex HUD 的私有 tmux 服务再停窗格程序、恢复时反过来，否则 tmux 会立即把被停的
  窗格放开（`guard.py` 的 `stopped_servers`）。
- **公开仓库**：代码、测试、文档只用文档网段地址和虚构名字；提交前跑 `bash scripts/check_public.sh`。
  自有服务器名单只在 root 所有的设置文件里（`killswitch-root config own-server`），不写进仓库。
- **README**：中英两份同步改，`README.md` 只用绝对链接；演示图用 `scripts/make-assets.py` 重新生成。
