"""claude-net-guard：只允许 Claude Code 经 Clash 出网的 macOS 网络闸门（看门狗 + 可选的整机断网开关）。

guard.py、killswitch_status.py 会被 claude-net-guard-setup install-shim 原样复制出去、由 /usr/bin/python3
直接运行，所以它们各自写一份 __version__，不 import 本模块；发版前由单测核对三处一致。
"""

__version__ = "0.1.0"
