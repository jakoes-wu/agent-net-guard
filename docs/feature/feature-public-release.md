# 公开发布到 GitHub 与 PyPI

> 2026-12-17 注记（0.2.0 改名）：包改名为 agent-net-guard（源码 `src/agent_net_guard/`，包装脚本 `data/agent-shim` 装成 claude、codex 两个名字），断网开关改名为 clash-killswitch（程序 `/usr/local/libexec/clash-killswitch/`、标签 `io.github.jakoes-wu.clash-killswitch`、锚点 `com.apple/clash-killswitch`、状态 `/Library/Application Support/clash-killswitch/state/`、设置 `/Library/Application Support/clash-killswitch/config.json`）。文中旧名字是当时的记录，不再回改；改名与 codex 支持见 [改名方案](feature-agent-rename.md)。

> 2026-12-17 注记：设计评审 7 轮收敛（第 1–4 轮一位评审员、第 5 轮起因新增“中英文输出”另两位评审员；累计 D1–D42）；用户已同意编码。2026-12-17 代码与文档已在工作树（孤儿分支 `public-main`）落地：代码评审 4 轮收敛（第 1 轮 1 中 13 低，第 2、3 轮各 1 中，均为隐私扫描漏扫 / 出错仍报通过，已修并补单测；第 4 轮可合并，2 条低级随后修掉）；单测 90 项、端到端 `tests/run.py --skip T7,T15` 27 项通过，隐私扫描（含 `--history public-main`）通过。本地首个提交在 public-main，尚未建远端、未推送、未发 PyPI。

## 1. 背景

claude-net-guard 至今只在作者本机使用，仓库没有远端，项目说明写着“不推公开远端”，原因是代码里写死了私人设置：

| 位置 | 写死的内容 |
| ---- | ---- |
| `bin/claude-net-guard:58-64` | 自有服务器固定名单 `OWN_SERVER_IPS`（4 个公网 IP） |
| `killswitch/killswitch-root:53-56` | Clash 配置文件路径（含用户名）`CLASH_YAML_PATH`、属主 uid `CLASH_YAML_UID = 501` |
| `killswitch/killswitch-root:82-86` | 额外名单缺省内容 `DEFAULT_EXTRA` 把作者的 VPN 服务器地址设为默认启用：照原样发布，每个用户首次安装都会放行它 |
| `killswitch/killswitch-root:10,15,56,533-535`、`killswitch/install-root.sh:8-9`、`bin/claude:5`、`bin/claude-net-guard:63` | 注释与报错文字里的用户名、VPN 服务器地址 |
| `tests/test_killswitch.py`（约 40 处，如 `:29-74`、`:206-263`、`:313-316`、`:377-388`） | 测试数据用的是真实节点与服务器地址、VPN 名称 |
| `docs/feature/*.md`、`docs/manual/*.md`、`CLAUDE.md`、`README.md` | 中转机、自有服务器、局域网主机地址，账号邮箱，用户名，个人目录 |
| git 历史（13 个提交） | 历次提交出现过 39 个不同的 IPv4 地址 |

另外，现在的安装方式（`install.sh` 把 作者本机的部署目录 里的脚本软链到仓库 `bin/`）只适合作者本机。

用户 2026-12-17 要求：参照 multi-claude 的标准，把它发布到 GitHub 和 PyPI，并注明支持的操作系统。同日用户定了四点：

1. 公开仓库从头开始：只有一个干净的首次提交，本机旧仓库连同完整历史保留、不公开；
2. 写死的个人设置改成安装时写进管理员专属文件；
3. 设计文档抹去私人信息后公开；
4. 发布后本机改用公开版，以后只维护一份。

## 2. 目标 / 非目标

目标：

1. GitHub 公开仓库 `jakoes-wu/claude-net-guard` 与 PyPI 包 `claude-net-guard`（12-17 核过：两个名字都没人用）。仓库里没有任何私人信息，配套文件、README、CI、发布流程与 multi-claude 一致。
2. 任何 macOS 用户都能按 README 装好用上：私人设置由用户安装时自己配，代码里不再写死。
3. 本机从“软链到私有仓库”切换到“装 PyPI 版”，切换前后放行与拦截的行为一致，显示语言由中文变为英文。
4. 命令输出支持中英文，默认英文，用户可以改成中文（用户 2026-12-17 定）。

非目标：

- 不支持 Linux / Windows。断网开关用 macOS 的 pf 和 launchd，看门狗用 macOS 的路由套接字和 `lsof`；README 与 PyPI 分类只写 macOS。
- 不改看门狗与断网开关的判定逻辑、规则内容和安全约束。
- 不改 multi-claude：它只按名字调用 `claude`，不认这个包。

## 3. 假设与约束

- 看门狗只用标准库；`requires-python = ">=3.9"`，与 macOS 自带的 `/usr/bin/python3`（3.9.6）一致。断网开关的 root 程序仍固定用命令行工具里的 Python（`/Library/Developer/CommandLineTools/usr/bin/python3`），前提是装了 Xcode 命令行工具。
- 只支持 Clash Verge Rev（mihomo 内核）：看门狗读 `/var/run/clash-verge-service/users/<uid>/verge-mihomo.sock`（`bin/claude-net-guard:823-824`），断网开关读 Clash Verge Rev 的 `clash-verge.yaml`。
- 安全约束沿用 `docs/feature/feature-killswitch.md` §3：凡普通用户可写的东西都不可信。所以：
  - 新的设置文件放在 root 所有、普通用户不可写的目录，只能经 `sudo` 改；
  - pip 装出来的包目录归普通用户可写，root 程序仍只从 root 暂存目录安装，不在包目录里以 root 执行。
- PyPI 用 Trusted Publishing（同 multi-claude 的 `pypi.yml`）。前提是用户本人在 pypi.org 把本仓库登记为 pending publisher；这一步只有用户能做。
- 首个版本号 `0.1.0`。

## 4. 涉及模块

行号是私有仓库 main `197ca80` 的状态。

| 区域 | 行号锚点 | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| 看门狗 | `bin/claude-net-guard` 整个文件 | 移动 | 移到 `src/claude_net_guard/guard.py`，入口 `main()`（`:805`）不变 |
| 看门狗：自有服务器名单 | `bin/claude-net-guard:58-64` | 修改 | 写死的名单改为读设置文件 `own_servers`（§5.1 B） |
| 看门狗：名单使用处 | `bin/claude-net-guard:431-438` | 修改 | `OWN_SERVER_IPS` 改为函数参数 / 每轮读到的集合 |
| 安装命令 | `src/claude_net_guard/setup_cmd.py` | 新增 | 第三个入口命令 `claude-net-guard-setup`，子命令 `install-shim`、`killswitch-files`（§5.1 C、D）；看门狗本身不加子命令 |
| 只读状态命令 | `bin/claude-killswitch` 整个文件 | 移动 | 移到 `src/claude_net_guard/killswitch_status.py` |
| 只读状态命令：入口 | `bin/claude-killswitch:96` | 修改 | `def main(argv)` 改为 `main(argv=None)`，为空时取 `sys.argv[1:]`：作为入口命令被调用时不传参数 |
| 只读状态命令：Clash 设置一行 | `bin/claude-killswitch` 的 `cmd_status` | 新增 | 显示状态字段 `clash_config`（§5.1 B） |
| 包装脚本 | `bin/claude` | 移动 | 移到 `src/claude_net_guard/data/claude`；调用方式不变；`:5` 部署说明改写；`:34`、`:39` 两句提示按语言输出（§5.1 H） |
| 假控制接口 | `bin/claude-net-guard-fakectl` | 移动 | 移到 `tests/fakectl.py`，只供测试、不进包 |
| root 程序 | `killswitch/killswitch-root` | 移动 | 移到 `src/claude_net_guard/data/killswitch/killswitch-root` |
| root 程序：写死的 Clash 设置 | `killswitch/killswitch-root:53-56` | 修改 | 删掉常量，改读设置文件 `clash_yaml`、`clash_uid`（§5.1 B） |
| root 程序：读 Clash 配置 | `killswitch/killswitch-root:526-535` | 修改 | 路径、属主取自设置；设置没配时 `reload` 报错并提示怎么配 |
| root 程序：额外名单缺省内容 | `killswitch/killswitch-root:82-86` | 修改 | `DEFAULT_EXTRA` 只留两行说明，不含任何地址 |
| root 程序：读 Clash 配置的子进程 | `killswitch/killswitch-root:580-617`、`:1050-1053`（`_scan-clash`） | 修改 | 先读设置文件取路径和 uid；未配置时返回代码 `clash_not_configured` |
| root 程序：状态 | `killswitch/killswitch-root:740-756`（`write_status`） | 修改 | 新增字段 `clash_config` |
| root 程序：reload 只换来源说明 | `killswitch/killswitch-root:808`、`:812-820`（`_plan_reload`、`cmd_reload`） | 修改 | 地址不变但 `sources` 不同时只重写 `allow.json`（§5.1 H“兼容”） |
| root 程序：卸载 | `killswitch/killswitch-root:983`（`cmd_uninstall`） | 修改 | 一并删除设置目录 |
| root 程序：新子命令 | killswitch-root 的子命令分派处 | 新增 | `config show`、`config set-clash-user <用户名>`、`config own-server add/remove <IP>`、`config set-lang en|zh`；新写公网单地址校验（现有 `validate_host_ip`，`:116-131`，只认 IPv4，不复用） |
| root 安装脚本、launchd 描述 | `killswitch/install-root.sh`、`killswitch/com.claude.killswitch.plist` | 移动 | 移到 `data/killswitch/`；安装脚本额外建好设置目录 |
| 本机部署脚本 | `install.sh` | 删除 | 由 `claude-net-guard-setup install-shim` 取代 |
| 测试 | `tests/run.py:26-27`、`:59`、`:65` | 修改 | 被测目录改为：先用 `PYTHONPATH=src /usr/bin/python3 -m claude_net_guard.setup_cmd install-shim --dir <临时目录>` 搭出 `claude` + `claude-net-guard`，再把临时目录放进 PATH；假控制接口路径改为 `tests/fakectl.py` |
| 测试 | `tests/run.py:574-590`（`main`） | 新增 | `--skip T7,T15` 参数 |
| 测试 | `tests/test_killswitch.py:16`、`:353` 及全部测试数据 | 修改 | 加载路径改为包内位置；真实地址统一换成文档网段（192.0.2.0/24、198.51.100.0/24、203.0.113.0/24）；新增 P2–P6 用例 |
| 打包 | `pyproject.toml`、`src/claude_net_guard/__init__.py` | 新增 | 同 multi-claude：setuptools、`dynamic version`、包数据；三个入口命令 `claude-net-guard = claude_net_guard.guard:main`、`claude-killswitch = claude_net_guard.killswitch_status:main`、`claude-net-guard-setup = claude_net_guard.setup_cmd:main` |
| 输出语言：看门狗 | `bin/claude-net-guard` 全部面向用户的文字（以 P14 静态扫描结果为全集） | 修改 | 改为按语言取文字；日志一律英文（§5.1 H） |
| 输出语言：状态命令 | `bin/claude-killswitch` 全部输出（以 P14 为全集） | 修改 | 同上 |
| 输出语言：root 程序 | `killswitch/killswitch-root` 全部输出（以 P14 为全集）；`:707-726`、`:690`、`:703` 的原因与探针结果；`:313` 按“节点”判断；`:340-347` 的 `allow_entries`；`:78-80` 的 `SCAN_ERR_*`；`:319`、`:807` 名单来源；`:925` 等 `reason` | 修改 | 输出按语言取文字；写进状态文件、名单文件的说明改为不随语言变的代码（§5.1 H） |
| 输出语言：包装脚本、安装脚本、安装命令 | `bin/claude:34`、`:39`；`killswitch/install-root.sh` 的提示；`setup_cmd.py` | 修改 / 新增 | 包装脚本按语言输出；`install-root.sh` 中英各一行；`claude-net-guard-setup lang` 子命令 |
| CI 与发布 | `.github/workflows/ci.yml`、`pypi.yml`、`release.yml` | 新增 | 照抄 multi-claude，平台只留 macOS（§5.1 F） |
| 配套文件 | `README.md`、`README.zh-CN.md`、`LICENSE`、`CHANGELOG.md`、`CONTRIBUTING.md`、`SECURITY.md` | 新增 / 改写 | 按技能 `github-readme` |
| 演示素材 | `scripts/make-assets.py`、`docs/assets/` | 新增 | 演示动画与分享预览图，数据全虚构 |
| 隐私扫描 | `scripts/check_public.sh` | 新增 | 参照 ownexit；黑名单放仓库外 |
| 文档 | `docs/feature/*.md`、`docs/manual/killswitch-operations.md`、`README.md` | 修改 | 抹去私人信息（以 `check_public.sh` 全量扫描为准，不靠抽样）；手册改写安装、配置、升级步骤 |
| 项目说明 | `CLAUDE.md` | 修改 | 删“仓库不推公开远端”，部署说明改为 PyPI 版 |

## 5. 方案

### 5.1 实现要点

**A. 仓库与历史**

1. 在私有仓库建工作树 `../claude-net-guard.worktrees/public`，用孤儿分支 `public-main`（没有任何旧提交）做全部改动。
2. 推送前由 `scripts/check_public.sh` 扫描工作区：
   - IPv4 白名单是一份精确清单：回环 127.0.0.0/8、文档网段（192.0.2.0/24、198.51.100.0/24、203.0.113.0/24）、fake-ip 段 198.18.0.0/15、探测地址 1.1.1.1、0.0.0.0、广播 255.255.255.255，以及代码里网段定义用到的网络地址（10.0.0.0、172.16.0.0、192.168.0.0、169.254.0.0、224.0.0.0、240.0.0.0）。测试里现有的其它地址（随手写的公网地址、私网主机地址）一律换成文档网段或上面的网络地址，不进白名单；
   - 本地黑名单（用户名、邮箱、个人目录、私人主机名）放仓库外的 `~/.config/claude-net-guard/public-blacklist.txt`。
3. 防误推私有历史：
   - 私有仓库加 `pre-push` 钩子，只允许把 `public-main` 推成远端 `main`，以及推 `v*` 标签；
   - 远端只配 `origin`，并设 `remote.origin.push = refs/heads/public-main:refs/heads/main`。
4. 本机切换完成后（§5.1 G）：先删工作树（`git worktree remove`），再把旧 `main` 改名为 `private-history`、`public-main` 改名为 `main`，避免改名已在别的工作树里检出的分支。

**B. 设置文件（取代写死的私人设置）**

- **位置**：`/Library/Application Support/claude-net-guard/config.json`。目录 root:wheel 755，文件 root:wheel 644。看门狗以普通用户身份运行，能读不能写。
- **内容**：

  ```json
  {"clash_user": "alice", "clash_uid": 501,
   "clash_yaml": "/Users/alice/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev/clash-verge.yaml",
   "own_servers": ["203.0.113.10"], "lang": "en"}
  ```

- **谁来写**：只有 root 程序的 `config` 子命令（经 sudo），写法沿用它现有的“临时文件 → fsync → 原子改名”。`set-clash-user`、`own-server`、`set-lang` 各管一部分字段，每个子命令都是：取锁 → 读全文 → 只改自己负责的字段 → 原子写，不认识的字段原样保留。
  - `config set-clash-user <用户名>`：用 `/usr/bin/id -u <用户名>` 取 uid，按该用户的家目录拼出 Clash 配置路径，并核对文件存在、属主是该 uid。用户名由敲 sudo 的人当面给出，所以“运行时不从环境推断”的约束仍然成立。
    - 这与原注释“不从环境或用户数据库推断”（`killswitch-root:56`）不同：原意是运行时不自行推断，现在用户名由敲 sudo 的人当面给出，uid 和家目录只在这一刻查一次、写进 root 文件，之后运行时只读文件。改代码时同步改这条注释。
  - `config own-server add|remove <IP>`：只接受单个公网 IPv4 / IPv6 地址，新写校验函数（现有 `validate_host_ip` 只认 IPv4）。
- **谁来建目录**：`install-root.sh` 建 `/Library/Application Support/claude-net-guard`（root:wheel 755）。所以**放行自有服务器需要先装断网开关的 root 程序**；装了不打开也可以（安装本身不打开开关，`install-root.sh` 末尾只加载自检守护进程）。README 写明这一点。
- **卸载**：`uninstall` 连同设置目录一并删除，之后看门狗按空名单处理。手册的卸载、重装两节写明：重装后先执行 `set-clash-user` 和 `own-server add`，再新开 claude，否则对自有服务器的 ssh 会被当成直连结束。
- **看门狗怎么读**：每轮完整检查时读一次。
  - 读之前核目录和文件都是 root 所有、组和其他人不可写、不是符号链接；不满足或文件不存在时按“空名单”处理，即不放行任何自有服务器，比现在更严；
  - 只在状态变化时记日志。
  - 双源约束不变：对端必须同时在 Clash 的 `route-exclude-address` 和设置文件 `own_servers` 里才放行。
- **root 程序怎么读**：`reload`、自检和读 Clash 配置的子进程 `_scan-clash` 都先读设置，读之前做与看门狗相同的校验（root 所有、不可被他人写、不是链接）。上级目录 `/Library/Application Support` 为 root:admin 755，已核。`clash_yaml` 或 `clash_uid` 缺失或校验不过时：
  - `reload` 报“先运行 sudo … config set-clash-user <用户名>”并退出 2，已装载的规则和名单不动；
  - `_scan-clash` 返回代码 `clash_not_configured`（与现有三种扫描错误并列，见 §5.1 H）；
  - 自检照常维护规则，状态里新增字段 `clash_config`，取值 `ok` / `missing` / `invalid`。`write_status` 每次调用都写这个字段，包括开关关着时提前写状态的分支（`killswitch-root:917-919`），否则开关关着时会被误显示为“旧版”。
- **状态命令显示**：`claude-killswitch status` 新增一行“Clash 设置：已配置 / 未配置 / 设置文件不安全”。状态文件里没有这个字段（root 程序还是旧版）时显示“Clash 设置：未知（root 程序为旧版，请重装）”。

**C. 包装脚本与 `install-shim`**

- 看门狗与状态命令只用标准库，各是一个独立文件。为保留原设计“看门狗固定用系统自带 `/usr/bin/python3` 运行、不依赖其它 Python 环境”（`docs/feature/feature-net-guard.md` 的前提）：
  - `install-shim` 把包里的文件**复制**成独立脚本，不链向 pipx 的入口；
  - 包装脚本调用方式不变，仍是 `/usr/bin/python3 "$guard"`；只有两句提示按语言输出（§5.1 H）。
  
  这样，Homebrew 升级或清理 pipx 所用的 Python 时，已装好的闸门不受影响。
- `claude-net-guard-setup install-shim [--dir DIR]`（默认 `~/.local/share/claude-net-guard/bin`）在 DIR 里放三个文件，都是 755：
  - `claude`：包装脚本；
  - `claude-net-guard`：`guard.py`；
  - `claude-killswitch`：`killswitch_status.py`。
  
  三个文件原样复制，不改任何字节：包里的 `guard.py`、`killswitch_status.py` 首行本来就写 `#!/usr/bin/python3`。文件来源取 `setup_cmd.py` 所在的包目录（`os.path.dirname(__file__)`），不经 PATH 查找。
- **安装命令单独一个入口 `claude-net-guard-setup`**：它不会被复制进 DIR，所以不会被 DIR 里的副本遮住。
  - pipx 把它放在 `~/.local/bin`，每次调用都落到当前安装的包上；首次切换时私有版的同名软链也遮不住它。
  - 复制进 DIR 的 `claude-net-guard` 只有 `check`、`watch` 两个子命令，与现在一致。
- **两个被复制的文件只用标准库，不得 import `claude_net_guard` 包内任何模块**（包括 `__version__`）：副本在 DIR 里由 `/usr/bin/python3` 直接运行，没有包环境，一旦 import 包内模块就会起不来，所有 claude 都被拒绝启动（`bin/claude:43`）。需要版本号时在文件里各写一个常量，由 P7 核对与 `__init__.__version__` 一致。
- 已有的同名普通文件或软链先备份为 `<名>.bak.<时间戳>`（软链按原样备份，不跟随目标）。替换用“临时名 → 原子改名”，沿用 `install.sh` 的做法。
- 不改用户的 shell 启动文件，只打印一句：把 DIR 放到 PATH 最前、排在真正 claude 所在目录之前。
- `--check`：逐个按 sha256 比对 DIR 里三个文件与包里的原件，不一致就提示“升级后请重跑 `claude-net-guard-setup install-shim`”，退出 1。
- 升级流程：`pipx upgrade claude-net-guard` 之后要重跑 `claude-net-guard-setup install-shim`，README 与手册写明。代价是多一步，换来闸门不依赖 pipx 的 Python。

**D. 断网开关的安装**

- `claude-net-guard-setup killswitch-files --out DIR`：把三个 root 文件复制到 DIR，打印它们的 sha256 和后续步骤。
- 后续步骤即手册第 9 节的四步，暂存来源从仓库路径换成 DIR。
- 用户可以拿打印出的哈希，与 GitHub release 附件 `SHA256SUMS` 里同版本源码包解出的文件对照。
- 安装脚本 `install-root.sh` 只多一步：`/Library/Application Support/claude-net-guard` 不存在时建好（root:wheel 755）。

**E. 包结构**

```text
src/claude_net_guard/__init__.py          __version__ = "0.1.0"
src/claude_net_guard/guard.py             claude-net-guard 入口
src/claude_net_guard/killswitch_status.py claude-killswitch 入口
src/claude_net_guard/setup_cmd.py         claude-net-guard-setup 入口
src/claude_net_guard/data/claude
src/claude_net_guard/data/killswitch/{killswitch-root,install-root.sh,com.claude.killswitch.plist}
```

`pyproject.toml` 的 `[tool.setuptools.package-data]` 写明确的 `data/*`、`data/killswitch/*`，不用递归通配。不依赖 wheel 保留可执行位：`install-shim` 显式 chmod 755，root 文件经 `cat` + `chmod` 安装。分类只写 `Operating System :: MacOS`、Python 3.9–3.13。

**F. CI 与发布**

- `ci.yml`：
  - 平台：`macos-latest`，Python 3.9、3.12。首次实跑时确认 arm64 runner 能装 3.9；装不上就把下限那一格换成 `macos-13`。
  - 依次跑：pyflakes → 测试不得写死家目录 → README 相对链接检查 → `check_public.sh` → 单测 `tests/test_killswitch.py`（含 P2–P6、P10–P12、P14、P15）→ 打包检查（P7）。
  - **不跑 `tests/run.py`**：它一启动就向真实的 Clash 控制接口取数据（`tests/run.py:39-41,57`），而且“合规”类用例要求真实 TUN 网卡和走它的公网路由（`bin/claude-net-guard:457-468`），runner 上都没有。`run.py` 只在装有 Clash TUN 的本机运行，README 与 CONTRIBUTING 写明。
- `pypi.yml`、`release.yml`：照抄 multi-claude，包名、wheel 名换成 `claude_net_guard`。
- 发布流程同 multi-claude：功能 PR → 发版 PR → `gh release create`。首发即 `v0.1.0`。

**G. 本机切换**（发布后，用户在场时做）

先写设置、后换包装脚本，避免出现“新看门狗已生效、自有服务器名单还空着”的窗口：

1. `pipx install claude-net-guard`；
2. 用 `claude-net-guard-setup killswitch-files` 取出 root 文件，按新手册 sudo 重装 root 程序（建好设置目录）；
3. `sudo … config set-clash-user <本机用户名>`；
4. `sudo … config own-server add` 现有四个地址；
5. `claude-net-guard-setup install-shim --dir 作者本机的部署目录`：替换现有三个软链；多出的 `claude-net-guard-fakectl` 软链先备份再删除。`~/.zshrc` 不用改；
6. `sudo … reload`：地址不变时也会把 `allow.json` 的来源说明换成新格式（§5.1 H“兼容”），10 秒内的下一次自检随之更新状态文件，避免英文界面里夹着旧的中文来源；
7. 核对，比对内容而不是比对文字（含此前跳过的 T7、T15）：
   - 开关设定、自检结果、放行名单的地址集合与条数、每个地址的来源类别，与切换前一致；
   - 新开一个 claude 会话正常；
   - 看门狗对自有服务器的 ssh 不误杀。

`allow-extra.conf` 等已有状态在 root 目录里原样保留。

**H. 输出语言：中英文，默认英文**

- **原则**：只有“显示给人看”的那一刻才按语言取文字。凡是写进文件、留给别的程序读的内容，一律用不随语言变的代码或英文，这样换语言后旧数据照样能读。这些文件包括状态文件、`allow.json`、看门狗与 root 程序的日志。

- **文字表与 `msg()`**：
  - 每个要显示文字的文件各带一张自己的表，形如 `MSGS = {"key": ("English", "中文")}`，用 `msg(key, **kw)` 取文字。
  - 不做共用模块：被复制出去的看门狗和状态命令不能 import 包内模块（§5.1 C），root 程序又是单独安装的。
  - 表里同一条的中英两句，占位符必须一致，由 P10 检查。
  - **`msg()` 本身绝不抛异常**：中文句缺失或格式化失败时退回英文句；英文句也失败时，返回 key 加参数的原样文字。拒绝启动、暂停、结束进程这几条闸门路径不能因为取文字出错而改变结果（P15）。

- **原因一律以“代码 + 参数”的形式生成，再分别格式化**：
  - 适用范围：看门狗的拒绝 / 暂停原因 `Status.reasons`（约 13 处生成），`read_killswitch_alert` 的提醒，root 程序的 `KillswitchError`（27 处抛出）和 `note_once` 的细节。
  - 这些地方都改为生成 `(code, args)`：
    - 写日志时按英文格式化；
    - 显示到终端和发系统通知时，按用户语言格式化；
    - 去重仍按“代码 + 参数”比较，与显示语言无关。
  - 所以 `read_killswitch_alert` 改为返回 `(code, args)`，由调用方分别格式化。
  - 需要跨进程或落盘时：`_scan-clash` 经标准输出传回的 `detail`（`killswitch-root:555`、`:560`、`:587-614`）写成 `{"code": …, "args": […]}`；`note_once`（`:761-766`）的去重键用 `json.dumps(…, sort_keys=True)` 的结果。
  - `KillswitchError` 带上 `code` 和 `args`：打印给用户时按 root 程序的语言（`killswitch-root:1064`），写日志时用英文（`:1065`）。

- **用户这边怎么选语言**：看门狗、状态命令、安装命令、包装脚本按以下顺序取：
  1. 环境变量 `CLAUDE_NET_GUARD_LANG`，取值 `en` 或 `zh`；
  2. 用户文件 `~/.config/claude-net-guard/lang`，内容 `en` 或 `zh`；
  3. 缺省英文。
  
  补充规则：
  - 不跟随系统的 `LANG`，按用户要求默认英文。其它取值或读文件失败时按英文，不报错。
  - 语言不涉及安全，所以放在用户目录。
  - 包装脚本（sh）先看环境变量，否则在文件存在时用 `read -r` 读 `$HOME/.config/claude-net-guard/lang` 的第一行；只认 `zh`，其余一律按英文。
  - 常驻的 `watch` 只在启动时取一次语言，运行中改了语言，下一个新开的会话才生效。
  - 不要在 multi-claude 的启动命令里设 `CLAUDE_NET_GUARD_LANG`：T15a 会把 `CLAUDE_NET_GUARD` 开头的变量判为违规（`tests/run.py:551`）。要固定语言就用用户文件，手册里写明这一点。
  - `claude-net-guard-setup lang [en|zh]`：不带参数时显示当前语言和它来自哪一处；带参数时写用户文件（临时文件 → 原子改名）。

- **root 程序怎么选语言**：
  - 它启动第一步就清空环境变量（`killswitch-root:1043-1044`），所以不读环境变量和用户文件，改读设置文件 `config.json` 的 `lang` 字段（§5.1 B）。
  - 读设置文件时的校验与 §5.1 B 相同。校验不过、没有这个字段或取值不是 `en` / `zh` 时，一律按英文，而且不影响 `clash_config` 的判定。
  - 用 `sudo … config set-lang en|zh` 设置。
  - `install-root.sh` 不接受参数（`install-root.sh:14-21`），它的提示中英文各打一行。

- **存进文件的内容改成代码**（全集如下）：
  - **状态文件 `unlisted_error`**：三种固定文字（`:78-80`）加上新增的一种，改为代码 `read_failed` / `timeout` / `invalid` / `clash_not_configured`。
  - **状态文件 `reason`**：
    - 自检发现的问题（`killswitch-root:707-726` 的 `check_rules`，以及 `:925`）改为代码，全集为 `no_allow_list` / `pf_disabled` / `anchor_missing` / `rule_count_mismatch` / `table_count_mismatch` / `probe_unreadable` / `probe_not_counted`；
    - 多个问题时用逗号连接；
    - 变化的数字（实际 / 期望条数等）放进新字段 `reason_detail`，统一用英文写；
    - `:956` 的“是否再记一次日志”改为同时比较 `reason` 和 `reason_detail`；
    - 看门狗提醒、`claude-killswitch status` 和 `list`（`bin/claude-killswitch:49`、`:83`）都在翻译后的原因后面附上 `reason_detail`，与现在能看到条数等细节一致（P12）。
  - **状态文件 `probe`**：`probe_once` 的返回值（`:690`、`:703`、`:722-724`）由中文改为代码：`ok`、`skipped`（`:687`、`:697`）、`not_run` 不变，两种失败分别为 `probe_unreadable`、`probe_not_counted`（与 reason 代码同名）。
  - **`allow.json` 的 `sources`**：
    - 由中文说明（`:319` 的“额外名单：<备注>”等，`:807` 写入）改为 `{"kind": "node" | "clash_direct" | "extra", "note": <用户写的备注>}`；
    - `merge_allow` 里按 `src == "节点"` 判断节点的地方（`:313`）改为判断 kind。
  - **状态文件 `allow[].source`**（由 `allow_entries` 生成，`:340-347`，`claude-killswitch list` 读的就是它）：新格式原样传字典，旧格式（字符串）原样传字符串；list 按类型显示，字典按 kind 翻译、备注原样显示，字符串原样显示。
  - **兼容**：读到旧格式时（`sources` 值是字符串，或者 `reason` / `unlisted_error` / `probe` 不是已知代码）原样显示，不报错。root 程序重装后的第一次自检，就会用新格式覆盖状态里的 `reason`、`probe`、`unlisted_error`；`allow.json` 和 `allow[].source` 要等下一次 `reload` 才换成新格式，所以本机切换时安排一次 `reload`（§5.1 G）。
    - 现在的 `reload` 只在地址集合或网卡变化时才写文件（`killswitch-root:808`、`:819-821`），地址不变就打印“名单没有变化”直接返回。为此改成：地址和网卡都没变、但算出的 `sources` 与 `allow.json` 里的不同（包括旧的字符串格式）时，不问 yes、不重装规则，取锁后核对文件没被改动，只重写 `allow.json` 并提示“来源说明已更新”。这样只改备注也会生效，但不触发确认和重装规则，因为放行的地址没变。

- **日志一律英文**：看门狗 `log_event` 的字段名本来就是英文，字段值改成英文或代码；root 程序日志同理。项目和全局文档里没有按中文关键字检索日志的用法，手册只有 `grep killswitch`（`docs/manual/killswitch-operations.md:34`），这里用的是英文事件名。

- **系统通知**（看门狗的 `Notifier`）：跟随用户语言。通知按整条文字去重（`bin/claude-net-guard:604-608`），所以换语言后新开的会话会把同一件事再通知一次，这是预期行为。

- **本机**：用户 12-17 定“本机换成英文，后面需要的时候再切回中文”。切换（§5.1 G）时不设语言，按缺省英文；以后要中文时，运行 `claude-net-guard-setup lang zh` 和 `sudo … config set-lang zh`。

### 5.2 接口变更

| 接口 | 变更 | 兼容性 |
| ---- | ---- | ---- |
| 入口命令 `claude-net-guard-setup`（`install-shim`、`killswitch-files`） | 新增 | 无影响 |
| root 程序子命令 `config …` | 新增 | 无影响 |
| 设置文件 `/Library/Application Support/claude-net-guard/config.json` | 新增 | 没有它时：看门狗不放行自有服务器，`reload` 要求先配 |
| 部署脚本 `install.sh` | 删除 | 本机由 §5.1 G 取代 |
| 环境变量 `CLAUDE_NET_GUARD_LANG`、用户文件 `~/.config/claude-net-guard/lang`、`claude-net-guard-setup lang`、root 子命令 `config set-lang`、设置字段 `lang` | 新增 | 缺省英文，即公开版默认输出从中文变为英文 |
| 状态文件 `unlisted_error`、`reason` 的取值；新字段 `reason_detail`；`allow.json` 的 `sources` 格式 | 修改：中文文字改为代码 | 新读取方遇到旧格式原样显示；旧读取方遇到新格式会显示代码（本机切换时两边一起升级） |
| 日志里 `reason` 等字段的文字 | 修改：中文改英文 | 按旧中文关键字检索日志的做法要改 |
| 状态文件字段 `clash_config` | 新增 | 新状态命令遇到旧 root 程序（无此字段）显示“未知” |
| `_scan-clash` 错误代码 `clash_not_configured` | 新增 | 看门狗按整条值去重，新增一种取值不影响旧逻辑 |
| 状态文件 `probe`、`allow[].source` 的取值格式 | 修改：中文改为代码 / 字典 | 读取方对旧格式原样显示 |
| 看门狗、状态命令的已有子命令、参数、退出码 | 不变 | — |

不涉及 `docs/reference/*`。

## 6. 备选方案与决策

- **改写旧历史后公开**：用户 12-17 已否决，原因是漏抹一处就泄露。
- **私人设置放用户目录**：用户 12-17 已否决。Claude 会话能改它，等于能自己给自己放行。
- **包装脚本直接调 pipx 的入口命令**：两个问题。一是看门狗改为依赖 pipx 所用的 Python，Homebrew 升级或清理它之后所有 claude 都起不来；二是入口脚本和真正的 claude 默认都在 `~/.local/bin`，替身必须排在它前面，仍需另一个目录。所以改为 `install-shim` 复制独立脚本。

## 7. 影响分析

- **所有新开的 claude**：包装脚本调用方式不变，但看门狗换成了从包里复制的新版，出错会导致所有 claude 起不来。本机切换前先在临时目录装一份跑回归；应急仍可用 `CLAUDE_NET_GUARD=off`（`bin/claude:38-41`）。
- **升级后忘了重跑 `install-shim`**：闸门继续用旧副本，功能不缺，只是没升级；`claude-net-guard-setup install-shim --check` 能查出来（它总是落到当前安装的包上）。
- **看门狗每轮多读一个小文件**：每轮完整检查（缺省 1 秒一次）多一次 `stat` 和读几百字节，可忽略；读失败按空名单处理，只会更严。
- **自有服务器放行**：设置文件没配好之前，看门狗会把 claude 里对自有服务器的 ssh 当直连杀掉（同 2026-10-31 之前的行为）。本机切换已把写设置排在替换包装脚本之前（§5.1 G 第 2–5 步），不留这个窗口。
- **断网开关自检**：设置没配时 `reload` 被拒，但已装载的规则和名单不变，不会因升级而放开。
- **输出语言改造是重构，不是只追加**：要改动看门狗、状态命令、root 程序里全部面向用户的输出，以及原因的生成方式（`Status.reasons` 约 13 处、`read_killswitch_alert`、`KillswitchError` 27 处、`note_once`），其中包括拒绝启动、暂停、结束进程这几条闸门路径。
  - 失效后果：取文字出错会让看门狗异常退出，包装脚本随即退出 75（`bin/claude:43`），所有 claude 都起不来；`watch` 出错则看门狗崩溃，会话失去看管。
  - 对策：`msg()` 绝不抛异常（§5.1 H），由 P14 查漏翻译、由 P15 验证出错时闸门结果不变；本机切换前先在临时目录跑全套回归。
- **输出语言**：默认从中文变为英文。本机切换后也是英文（用户 12-17 定）。测试里断言中文文字的用例（`tests/run.py`、`tests/test_killswitch.py`）要改成显式设语言后再断言，否则切换缺省语言后会失败。
- **状态与名单格式**：存储改用代码后，看门狗按 `unlisted_error` 去重的逻辑不变（仍是整条值比较）；本机重装 root 程序后的第一次自检，状态文件就换成新格式。
- **公开用户的额外名单**：`DEFAULT_EXTRA` 去掉地址后，首次安装时额外名单为空；本机已有的 `allow-extra.conf` 不受影响（只在文件不存在时写缺省内容）。
- **multi-claude**：只按名字找 `claude`，PATH 顺序不变，不受影响（README“与 multi-claude 的配合”一节随之更新）。
- **现有私有仓库**：改动都在工作树里做；`main` 和本机软链在切换前保持原样，新开的 claude 照旧用私有版。

## 8. 回归测试

| 编号 | 验证 | 方法 |
| ---- | ---- | ---- |
| P1 | 原有回归全过 | 本机：`tests/run.py --skip T7,T15`、`tests/test_killswitch.py`；T7、T15 在本机切换时补跑 |
| P2 | 设置文件缺失、属主不对、可被他人写、是软链 | 单测：看门狗按空名单处理且只记一次日志 |
| P3 | 设置文件里有 `own_servers` | 单测：对端同时在两处才放行，只在一处不放行 |
| P4 | root 程序 `config` 子命令 | 单测：解析、拒绝私网 / 网段 / 非法地址，IPv6 公网地址可加；原子写 |
| P4b | `_scan-clash`、状态字段 | 单测：设置缺失时返回代码 `clash_not_configured`、`clash_config=missing`；状态命令对旧格式显示“未知” |
| P5 | `reload` 在设置未配时被拒 | 单测：退出 2、提示文字含 `set-clash-user` |
| P6 | `install-shim` 新装、重装、遇到普通文件或软链先备份、副本与原件 sha256 一致、`--check` 能发现内容不一致 | 单测（临时目录） |
| P6b | 副本脱离包环境可运行 | 单测：清空 PYTHONPATH，在临时目录用 `/usr/bin/python3` 跑副本 `claude-net-guard -h`、`check`（指向假控制接口）和 `claude-killswitch -h`；`claude-killswitch status` 只在状态文件不存在时断言输出“未安装”、退出 0（状态路径是写死的常量 `bin/claude-killswitch:15`，不新增覆盖开关；本机有该文件时只读不写，跳过这一条断言）；另用 AST 检查两文件没有 import `claude_net_guard` |
| P7 | 打包 | `python -m build`、`twine check --strict`；在临时 venv 里 `pip install dist/*.whl` 后，`claude-net-guard -h`、`claude-killswitch -h`、`claude-net-guard-setup -h` 都可用，包数据齐全 |
| P10 | 文字表完整 | 单测：各文件文字表每条都有中英两句、占位符集合一致；遍历全部 key 用两种语言各格式化一次不抛异常 |
| P11 | 语言选择 | 单测：环境变量 > 用户文件 > 缺省英文；非法取值按英文；root 程序只看设置文件的 `lang`；`setup lang` 原子写 |
| P12 | 存储改代码后的显示与兼容 | 单测：`unlisted_error`、`reason`（含 `reason_detail` 附在后面）、`probe`、`sources` 新格式按两种语言显示；旧格式（中文字符串）原样显示；地址不变、来源为旧格式时 `reload` 只重写 `allow.json`、不重装规则 |
| P13 | 原有用例按类别改写 | 断言屏幕输出的用例（如 `tests/run.py` T2–T4、C5，`:134-152`）分别在 `en` 与 `zh` 下跑，`zh` 用 `CLAUDE_NET_GUARD_LANG=zh` 和临时 config.json；断言日志字段的用例（B5a `:467`、B5c-b `:493`、`:503`）改为写入代码、断言日志里的英文代码，并另留一例旧格式，验证原样显示；断言存储值的单测（`tests/test_killswitch.py:227`、`:238`、`:315`）改为断言代码 |
| P14 | 没有漏翻译 | 静态检查：用 AST 扫看门狗、状态命令、安装命令、root 程序，`MSGS` 表以外不得出现含中文的字符串常量（文档字符串和注释除外）；sh 脚本的注释不检查（与 Python 的注释一样不翻译）；包装脚本里的中文提示只能出现在中文分支；`install-root.sh` 不读语言，每条中文提示紧挨着都要有一条对应的英文提示。另在 `en` 下运行全部 `-h`、`status`、`list` 和 root 程序的 `-h`，断言输出里没有中文 |
| P15 | 取文字出错时闸门不变 | 单测：把某条文字换成占位符对不上的句子后，`check` 仍然拒绝并退出 1（包装脚本因此退出 75），`watch` 不崩 |
| P8 | 隐私 | `check_public.sh` 对工作区通过；公开分支只有一个提交；`DEFAULT_EXTRA` 不含地址 |
| P9 | 本机切换后 | §5.1 G 第 7 步各项（比对内容，不比对文字） |

**测试期间不影响其它会话**（用户 2026-12-17 要求，尤其不能让任何会话直连互联网）：

- 开发期间所有测试只在工作树和临时目录里跑。不碰 作者本机的部署目录 的部署软链、私有仓库 `main`、断网开关的 root 程序与 pf 规则，不用 sudo。
- 不跑会发真实外网流量的用例，在 `run.py` 用 `--skip` 跳过：
  - T7：子进程故意经 en0 直连 198.51.100.1，用来测看门狗能否结束它；
  - T15：经 multi-claude 启动命令跑启动前网络检查，会经代理连外网查出口国家。

  这两项留到本机切换（§5.1 G）时，用户在场、其它会话都停了再跑。
- 本机切换涉及所有新开的 claude，安排在用户在场、其它会话都停下时做。

## 9. 日志 / 观测点

- 看门狗日志 `~/Library/Logs/claude-net-guard.log` 新增事件 `own_servers_config`，带 `state=ok|missing|unsafe`、`count`，只在状态变化时记。
- root 程序日志 `/var/log/claude-killswitch.log` 记 `config` 每次改动的前后内容。
- `claude-killswitch status` 新增一行“Clash 设置：…”，取值见 §5.1 B。

## 10. 开放问题

- **Q2 演示动画**：默认用打桩的真实命令输出生成，内容为一次被拒启动和一次正常启动。

## 修订说明

第 1 轮评审（2026-12-17）后修订：

- D1：CI 不再跑 `run.py`，只在本机跑（§5.1 F）。
- D2、D6：`install-shim` 改为复制独立脚本，包装脚本仍用 `/usr/bin/python3`（§5.1 C）。
- D3、D4：§1 补全私人信息清单，`DEFAULT_EXTRA` 去掉地址，测试数据改用文档网段，白名单写成精确清单。
- D5：本机切换改为先写设置、后换包装脚本。
- D7：状态命令入口改为 `main(argv=None)`。
- D8：定义状态字段 `clash_config` 和 `_scan-clash` 的错误文字。
- D9：写明放行自有服务器需要先装 root 程序，卸载时删除设置目录。
- D10：补测试目录的搭法和 `--skip`。
- D11–D16：锚点改正；package-data 不用递归通配；CI 记下 Python 3.9 的待核项；补删 fakectl 软链；root 程序读设置同样做校验；IPv6 新写校验。

第 2 轮评审后修订：

- D17：安装类子命令拆成单独入口 `claude-net-guard-setup`，不复制进 DIR，不会被副本遮住。
- D18：写明两个被复制文件不得 import 包内模块；新增 P6b。
- D19：包内文件首行本来就是 `#!/usr/bin/python3`，原样复制，`--check` 按 sha256 比。
- D20：`write_status` 每次都写 `clash_config`。
- D21：手册卸载、重装两节提醒先重配设置。

第 3 轮评审后修订：

- D22：§4 打包行写明三个入口命令；P7 加 `claude-net-guard-setup -h`。
- D23：P6b 不再要求状态命令读临时状态文件。

用户决定后新增（2026-12-17）：

- 用户在“第一版输出用什么语言”上选了“支持中英文，默认英文，用户可以更改为中文”：删去非目标里“不翻成英文”和开放问题 Q1，新增目标 4、§5.1 H、§4 四行、§5.2 三行、§7 两条、P10–P13。

第 5 轮评审后修订（新评审员，D24–D35）：

- D24：列出 `reason` 代码全集、`reason_detail` 用英文、`:956` 同时比两者、看门狗提醒带细节；`probe` 改为代码。
- D25：补 `allow_entries` 与状态文件 `allow[].source` 的格式及兼容、`:313` 的节点判断；存储值的单测改为断言代码。
- D26：原因统一生成“代码 + 参数”，日志用英文、显示和通知用用户语言。
- D27：§7 承认这是重构，写明波及范围与失效后果；`msg()` 不抛异常；新增 P15。
- D28、D31、D32：清掉残留的旧说法；写明包装脚本怎么读语言；补 `config set-lang` 和 `lang` 字段。
- D29：新增 P14 静态查漏翻译；CI 补上 P10–P12、P14、P15。
- D30：P13 按“屏幕输出 / 日志字段 / 存储值”三类分开写。
- D33：`watch` 只在启动时取语言；换语言后再通知一次属于预期；不在启动命令里设语言变量。
- D34：删掉无法复现的行数，以 P14 为全集。
- D35：目标 3、§5.1 G、P9 改为比对内容不比对文字，切换时加一次 `reload`。

第 6 轮评审后修订（D36–D41）：

- D36：`reload` 在地址不变、来源说明不同时只重写 `allow.json`，本机切换的那次 reload 因此能换成新格式；§4 补一行，P12 补断言。
- D37：P14 对 sh 不查注释；`install-root.sh` 要求中英提示成对出现。
- D38：状态命令也附上 `reason_detail`。
- D39：probe 补上 `skipped`，并写明两种失败代码。
- D40：config 子命令读全文、只改自己的字段、保留不认识的字段。
- D41：`_scan-clash` 的 detail 与 `note_once` 去重键的存法。
