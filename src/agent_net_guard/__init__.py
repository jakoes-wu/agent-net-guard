"""agent-net-guard：只允许受守护的 AI 命令行工具（默认 claude、codex、agy）经 Clash 出网的 macOS 网络闸门（看门狗 + 可选的整机断网开关）。

guard.py、killswitch_status.py 会被 agent-net-guard-setup install-shim 原样复制出去、由 /usr/bin/python3
直接运行，所以它们各自写一份 __version__，不 import 本模块；发版前由单测核对三处一致。
"""

__version__ = "0.3.0"
