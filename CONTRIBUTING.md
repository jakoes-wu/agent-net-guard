# Contributing

**English** | [简体中文](#参与贡献)

Thanks for your interest in agent-net-guard!

## Ground rules

- The wrapper `src/agent_net_guard/data/agent-shim` is POSIX `sh`. The watchdog `guard.py` and the killswitch program
  run with the system Python (`/usr/bin/python3`, 3.9 on current macOS): standard library only, no imports from
  the package, no newer APIs such as `str.removeprefix` or `list[str]` annotations.
- Fail closed: when a check cannot be completed, pause or refuse instead of letting traffic through.
- Every user-facing message goes into the file's `MSGS` table with an English and a Chinese text. Logs stay in
  English.
- Use documentation addresses (`192.0.2.x`, `198.51.100.x`, `203.0.113.x`) in code, tests and docs; no real IPs,
  host names, user names or personal paths. `scripts/check_public.sh` rejects them.

## Development

```sh
/usr/bin/python3 -m unittest tests.test_public tests.test_killswitch   # unit tests, no network, no sudo
python3 -m pyflakes src tests src/agent_net_guard/data/killswitch/killswitch-root
bash scripts/check_public.sh                                            # privacy scan of tracked files
```

The end-to-end suite starts real processes against the fake controller `tests/fakectl.py`. It needs macOS with
Clash TUN on (it reads the TUN device name once from Clash's controller socket) and does not change Clash. CI does
not run it:

```sh
/usr/bin/python3 tests/run.py                 # all cases
/usr/bin/python3 tests/run.py --skip T7,T15,T17   # when other sessions are using the network
```

T7 makes one direct connection over the physical interface; T15 and T17 run the local multi-claude and multi-codex
launchers. T18 needs tmux (it starts one private tmux server and makes no network connection) and is skipped
without it.

## Releasing

1. Open a release PR that bumps `__version__` in `src/agent_net_guard/__init__.py`, `guard.py` and
   `killswitch_status.py` (the last two run without the package and keep their own copy), and moves the `Unreleased` section of `CHANGELOG.md` under the new
   version.
2. After it is merged and CI on `main` passes, tag the merge commit and publish the release with your own
   credentials: `gh release create vX.Y.Z --notes-file ...` (a release created with the workflow token would not
   trigger the release workflows).
3. The `Release assets` workflow uploads `agent-net-guard-vX.Y.Z.tar.gz` and `SHA256SUMS`; the `PyPI` workflow
   publishes the package through Trusted Publishing (environment `pypi`). Both fail if `__version__` does not match
   the tag. Check that `pipx install agent-net-guard` installs the new version.
4. If the commands shown in the demo changed, run `python3 scripts/make-assets.py` (needs Pillow) and commit the
   new `docs/assets/`.

## Pull requests

1. Open an issue first for larger changes.
2. Add or update tests for the behavior you change.
3. Update both `README.md` and `README.zh-CN.md` when user-facing behavior changes, and add an entry to
   `CHANGELOG.md`. Links in `README.md` must be absolute (`https://...`) or page anchors, because the file is also
   the PyPI project page.

---

## 参与贡献

感谢关注 agent-net-guard！

### 基本规则

- 包装脚本 `src/agent_net_guard/data/agent-shim` 用 POSIX `sh`。看门狗 `guard.py` 和断网开关程序用系统 Python
  （`/usr/bin/python3`，当前 macOS 上是 3.9）运行：只用标准库，不 import 本包的其它模块，不用 `str.removeprefix`、
  `list[str]` 注解这类新 API。
- 失败即关闭：检查做不完时宁可暂停或拒绝，也不放行流量。
- 面向用户的每条提示都写进该文件的 `MSGS` 表，同时给英文和中文。日志保持英文。
- 代码、测试和文档里只用文档网段地址（`192.0.2.x`、`198.51.100.x`、`203.0.113.x`），不写真实 IP、主机名、用户名和
  个人路径；`scripts/check_public.sh` 会拦下。

### 开发

```sh
/usr/bin/python3 -m unittest tests.test_public tests.test_killswitch   # 单元测试，不联网、不用 sudo
python3 -m pyflakes src tests src/agent_net_guard/data/killswitch/killswitch-root
bash scripts/check_public.sh                                            # 对已跟踪文件做隐私扫描
```

端到端测试用假控制接口 `tests/fakectl.py` 启动真实进程。它需要 macOS 且 Clash TUN 已开启（会从 Clash 控制接口读一次
TUN 网卡名），不改动 Clash。CI 不运行它：

```sh
/usr/bin/python3 tests/run.py                 # 全部用例
/usr/bin/python3 tests/run.py --skip T7,T15,T17   # 有其它会话在用网时
```

T7 会经物理网卡直连一次；T15、T17 会运行本机的 multi-claude、multi-codex 启动命令。T18 需要 tmux（只起一个私有
tmux 服务、不联网），没有 tmux 时跳过。

### 发版

1. 开一个发版 PR：改 `src/agent_net_guard/__init__.py`、`guard.py`、`killswitch_status.py` 里的 `__version__`（后两个
   不经本包运行，各留一份），并把 `CHANGELOG.md` 的 `Unreleased` 一节移到新版本下。
2. 合并且 `main` 上 CI 通过后，给合并提交打标签，用自己的凭据发布：`gh release create vX.Y.Z --notes-file ...`
   （用工作流令牌创建的发布不会触发发布工作流）。
3. `Release assets` 工作流上传 `agent-net-guard-vX.Y.Z.tar.gz` 和 `SHA256SUMS`；`PyPI` 工作流经 Trusted Publishing
   （环境 `pypi`）发布到 PyPI。`__version__` 与标签不一致时两者都会失败。最后确认 `pipx install agent-net-guard`
   装到的是新版本。
4. 演示里的命令有变化时，运行 `python3 scripts/make-assets.py`（需要 Pillow）并提交新的 `docs/assets/`。

### Pull request

1. 较大的改动先开 issue 讨论。
2. 改了行为就补上或更新对应测试。
3. 面向用户的行为有变化时，同时更新 `README.md` 和 `README.zh-CN.md`，并在 `CHANGELOG.md` 记一条。`README.md` 里的
   链接必须是绝对地址（`https://...`）或页内锚点，因为它也是 PyPI 项目页。
