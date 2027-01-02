#!/usr/bin/python3
"""AI 工具网络闸门（agent-net-guard）：只允许受守护的程序经 Clash（mihomo）出网，不合规时拒绝启动或暂停进程树。

前置条件：
  - macOS，系统自带 /usr/bin/python3（3.9+），只用标准库；依赖系统命令 ps、lsof、ifconfig、route、osascript。
  - Clash Verge Rev 的 mihomo 控制接口 unix socket 当前用户可读（默认
    /var/run/clash-verge-service/users/<uid>/verge-mihomo.sock，可用 AGENT_NET_GUARD_SOCK 覆盖）。
  - 由同目录的包装脚本（同一份脚本按名单装成多个名字，名单见 PROGRAMS_FILE）调用：先 `check --prog <名>`，通过后后台起
    `watch --prog <名> --root <包装脚本 PID>`，再在前台运行真正的程序。
  - codex 经 Codex HUD 运行时，真 codex 可能在 HUD 起的私有 tmux 服务下、不在包装脚本的后代里，
    watch 会跟随该服务（方案 docs/feature/feature-agent-rename.md §5.1 C1）。
  - 本文件由 `agent-net-guard-setup install-shim` 原样复制到 PATH 最前的目录，由 /usr/bin/python3 直接运行，
    没有包环境：只能 import 标准库，不得 import agent_net_guard 包内任何模块（方案 feature-public-release.md §5.1 C）。

合规定义（方案：仓库 docs/feature/feature-net-guard.md §3）：
  被守护程序进程树的外连只能到回环地址或经 TUN 网卡；本地地址是其它网卡、对端又是公网的连接，算“物理网卡直连”；
  对端是 Clash tun.route-exclude-address 里的单台主机（用户设为直连的自有服务器）时不算违规；
  能在 mihomo /connections 里按源地址和源端口对上的连接，实际出站节点不得是直连 / 拒绝类型。

职责边界：只读控制接口，唯一的写操作是 DELETE /connections/<id> 断开走直连出站的那条连接；不改 Clash 配置。
"""

import argparse
import http.client
import ipaddress
import json
import os
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import time
import urllib.parse

# 与包的 __init__.__version__ 保持一致（发版检查核对）；这里单独写一份，因为本文件不能 import 包内模块。
__version__ = "0.4.2"

PREFIX = "[agent-net-guard]"
LOG_PATH = os.path.expanduser("~/Library/Logs/agent-net-guard.log")

# —— 输出语言（方案 §5.1 H）——
# 只有显示给人看的那一刻才按语言取文字；日志一律英文（检索用），去重按“代码 + 参数”，与语言无关。
LANG_ENV = "AGENT_NET_GUARD_LANG"
LANG_FILE = os.path.expanduser("~/.config/agent-net-guard/lang")

# 每条：(英文, 中文)。同一条的两句占位符必须一致（单测 P10 检查）。
MSGS = {
    "notify_title": ("agent network guard ({prog})", "AI 工具网络闸门（{prog}）"),
    "ctl_unreachable": ("cannot reach the Clash controller ({sock}): {err}", "连不上 Clash 控制接口（{sock}）：{err}"),
    "ctl_http": ("Clash controller {method} {path} returned HTTP {status}",
                 "Clash 控制接口 {method} {path} 返回 HTTP {status}"),
    "ctl_bad_json": ("Clash controller response for {path} is not valid JSON", "Clash 控制接口 {path} 的响应不是合法 JSON"),
    "mihomo_exited": ("Clash core mihomo has exited (PID {pid})", "Clash 内核 mihomo 已退出（PID {pid}）"),
    "tun_down": ("TUN device {device} is missing or down", "TUN 网卡 {device} 不存在或未启用"),
    "route_not_tun": ("the route to the internet ({probe}) leaves via {via}, not the TUN device {device}",
                      "访问公网（{probe}）的路由出口是 {via}，不是 TUN 网卡 {device}"),
    "tun_disabled": ("Clash TUN is off", "Clash TUN 未开启"),
    "tun_device_empty": ("Clash reported an empty TUN device name", "Clash 返回的 TUN 网卡名为空"),
    "mode_direct": ("Clash is in direct mode", "Clash 处于直连模式（direct）"),
    "global_direct": ("in global mode GLOBAL currently selects {leaf} ({type}), which bypasses the proxy",
                      "全局模式下 GLOBAL 当前选的是 {leaf}（{type}），不经代理"),
    "proxy_port_down": ("{var} points to proxy port {host}:{port}, which is not reachable ({err})",
                        "{var} 指向的代理端口 {host}:{port} 连不上（{err}）"),
    "check_error": ("the guard's own check failed: {err}", "看门狗检查出错：{err}"),
    "direct_chain": ("a connection used a direct outbound: {desc}", "连接走了直连出站：{desc}"),
    "direct_chain_kept": ("a connection used a direct outbound: {desc} (disconnect failed: {err})",
                          "连接走了直连出站：{desc}（断开失败：{err}）"),
    "refuse_head": ("network is not compliant, {prog} was not started:", "网络不合规，已拒绝启动 {prog}："),
    "refuse_hint": ("Restore the Clash TUN and proxy settings and try again. If Clash itself is broken you can skip the "
                    "check once with AGENT_NET_GUARD=off (not recommended).",
                    "恢复 Clash 的 TUN 与代理设置后重试；Clash 本身故障时可临时用 AGENT_NET_GUARD=off 跳过（不推荐）。"),
    "paused": ("{prog} paused: {reasons}; it will continue once the network is compliant again",
               "已暂停 {prog}：{reasons}；恢复合规后自动继续"),
    "killed_session": ("the {prog} main process connected directly via a physical interface ({conn}); the session was "
                       "ended. Use {resume} once the network is fixed",
                       "{prog} 主进程经物理网卡直连（{conn}），已结束会话；网络恢复后可用 {resume} 继续"),
    "killed_proc": ("ended a child process that connected directly via a physical interface ({conn})",
                    "已结束经物理网卡直连的子进程（{conn}）"),
    "resumed": ("the network is compliant again, {prog} continues", "网络已恢复合规，{prog} 已继续运行"),
    "ks_broken_prefix": ("the killswitch is on but not working: {alert}", "整机断网开关已打开但失效：{alert}"),
    "ks_notice_prefix": ("killswitch notice: {alert}", "整机断网开关提醒：{alert}"),
    "ks_rules_broken": ("rules not in effect: {reason}", "规则失效：{reason}"),
    "ks_stale": ("the daemon has not checked in for over {seconds} seconds", "守护进程超过 {seconds} 秒未自检"),
    "ks_unlisted": ("Clash has addresses that are not on the allow list: {addrs}; run sudo {cmd} reload",
                    "Clash 里有地址不在放行名单：{addrs}，请运行 sudo {cmd} reload"),
    "ks_unlisted_error": ("Clash config: {err}; the allow list may be out of date, check it and run sudo {cmd} reload",
                          "Clash 配置：{err}，名单可能过期，请检查后运行 sudo {cmd} reload"),
    "unknown_reason": ("unknown reason", "未知原因"),
    "paren": (" ({v})", "（{v}）"),
    # 断网开关状态文件里的代码（root 程序写入，方案 §5.1 H）；与 killswitch_status.py 的同名条目保持一致。
    "ks.no_allow_list": ("no allow list", "没有放行名单"),
    "ks.pf_disabled": ("pf is disabled", "pf 未启用"),
    "ks.anchor_missing": ('the main ruleset lacks anchor "com.apple/*"', '主规则集缺 anchor "com.apple/*"'),
    "ks.rule_count_mismatch": ("anchor rule count does not match", "锚点规则条数与期望不符"),
    "ks.table_count_mismatch": ("ks_allow table size does not match the allow list", "ks_allow 表条数与名单不符"),
    "ks.probe_unreadable": ("cannot read the probe rule counter", "读不到探针规则计数"),
    "ks.probe_not_counted": ("the probe packet was not counted by the anchor rule (the anchor may not be evaluated)",
                             "探针包未被锚点规则计数（锚点可能未被求值）"),
    "ks.dns_rules_mismatch": ("the DNS block rules do not match the DNS guard state",
                              "查号码拦截规则与查号码保护的状态不符"),
    "ks.lan_rules_outdated": ("the local network rules are from an older version, so other devices cannot connect in",
                              "内网放行还是旧版规则，别的设备连不进本机"),
    "ks.read_failed": ("read failed", "读取失败"),
    "ks.timeout": ("read timed out", "读取超时"),
    "ks.invalid": ("has entries reload cannot accept", "有 reload 无法接受的项"),
    "ks.clash_not_configured": ("not configured", "未配置"),
    # argparse 帮助文字
    "help_desc": ("agent network guard: lets the guarded programs (listed in ~/.config/agent-net-guard/programs) "
                  "reach the network only through Clash (TUN or a mihomo listener).",
                  "AI 工具网络闸门：只允许受守护的程序（名单在 ~/.config/agent-net-guard/programs）经 Clash"
                  "（TUN 或 mihomo 监听器）出网。"),
    "help_epilog": ("Environment: AGENT_NET_GUARD_SOCK controller socket path; AGENT_NET_GUARD_PROBE_IP route probe IP "
                    "(default 1.1.1.1); AGENT_NET_GUARD_INTERVAL poll interval in seconds (default 1); "
                    "AGENT_NET_GUARD_LANG output language en|zh (default en, or ~/.config/agent-net-guard/lang); "
                    "AGENT_NET_GUARD_PROGRAMS path of the program list (default ~/.config/agent-net-guard/programs).\n"
                    "Examples:\n  agent-net-guard check\n  agent-net-guard check --prog codex\n  agent-net-guard watch --prog codex --root 12345\n"
                    "  AGENT_NET_GUARD_SOCK=/tmp/fake.sock agent-net-guard check",
                    "环境变量：AGENT_NET_GUARD_SOCK 控制接口路径；AGENT_NET_GUARD_PROBE_IP 路由探测 IP（默认 1.1.1.1）；"
                    "AGENT_NET_GUARD_INTERVAL 轮询间隔秒数（默认 1）；AGENT_NET_GUARD_LANG 输出语言 en|zh"
                    "（默认 en，或 ~/.config/agent-net-guard/lang）；AGENT_NET_GUARD_PROGRAMS 程序名单路径"
                    "（默认 ~/.config/agent-net-guard/programs）。\n"
                    "示例：\n  agent-net-guard check\n  agent-net-guard check --prog codex\n  agent-net-guard watch --prog codex --root 12345\n"
                    "  AGENT_NET_GUARD_SOCK=/tmp/fake.sock agent-net-guard check"),
    "help_check": ("check once before starting; exit 0 if compliant, otherwise print the reasons and exit 1",
                   "启动前检查一次，合规返回 0，否则打印原因并返回 1"),
    "help_watch": ("runtime watchdog for every descendant of --root", "运行期看门狗，监视 --root 的全部后代进程"),
    "help_prog": ("which program the wrapper is guarding; check refuses names not in the program list. Without it, "
                  "check only checks the network",
                  "包装脚本守护的是哪个程序；check 拒绝不在名单里的名字。不给时 check 只检查网络"),
    "prog_generic": ("the program", "程序"),
    "unknown_prog": ("{prog} is not a guarded program (guarded: {known}; add more in {path}); not started",
                     "{prog} 不是受守护的程序（名单：{known}；可在 {path} 里添加），已拒绝启动"),
    "programs_fallback": ("{path} is missing or has no valid entry; using the default list {default}",
                          "{path} 不存在或没有有效项，改用默认名单 {default}"),
    "help_root": ("PID of the wrapper script (the watchdog must be its child)", "包装脚本的 PID（看门狗必须是它的子进程）"),
}


def resolve_lang():
    """取输出语言：环境变量 > 用户文件 > 英文。只认 en / zh，其它取值或读失败一律英文，不报错（语言不影响闸门判定）。"""
    value = os.environ.get(LANG_ENV, "").strip().lower()
    if not value:
        try:
            with open(LANG_FILE, encoding="utf-8") as fh:
                value = fh.readline().strip().lower()
        except (OSError, UnicodeDecodeError):
            value = ""
    return "zh" if value == "zh" else "en"


# —— 受守护程序名单（方案 feature-program-table.md §5.1 A）——
# 名单以用户文件为准，代码里不写程序名；用户文件读不了或没有有效项时退回安装时放在本文件旁边的默认名单。
# 被守护的 AI 也能改这个文件，所以设计上改它只能让程序起不来（check 拒绝），不能让程序脱离看守：watch 不看名单。
PROGRAMS_FILE = os.path.expanduser("~/.config/agent-net-guard/programs")
PROGRAMS_ENV = "AGENT_NET_GUARD_PROGRAMS"
DEFAULT_PROGRAMS_NAME = "programs.default"
# DIR 里看门狗自己的文件名：名单写了它们，install-shim 会拿包装脚本覆盖它们，必须拒绝。
RESERVED_NAMES = ("agent-net-guard", "clash-killswitch", DEFAULT_PROGRAMS_NAME)
# 看门狗自己经 PATH 调 route、ifconfig、ps、lsof、pgrep、osascript 等系统命令；这些名字若被包装，
# check 时会“看门狗 → 包装 → check → 看门狗 …”一路递归，之后所有会话都起不来。系统命令目录里已有的名字一律拒绝。
SYSTEM_BIN_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
# 续接命令会原样写进终端提示与系统通知：限长度、只收可打印字符（挡住终端转义）。
RESUME_MAX_LEN = 80
# 名单文件读取上限；独立常量，不复用后面才定义的 CONFIG_MAX_BYTES（避免导入期依赖顺序）。
PROGRAMS_MAX_BYTES = 64 * 1024
# 只收小写：macOS 缺省文件系统不分大小写，大写名会和看门狗自己的文件撞名；包装脚本按调用名取 prog。
PROGRAM_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

# 由 main() 按 --prog 设置；不给 --prog（人手工诊断）时为空串，提示里用 prog_generic 代替。
PROG = ""
# get_programs() 的缓存。模块级不读名单：watch 启动时不碰文件，导入期也不依赖后面的定义。
_programs_cache = None
LANG = resolve_lang()  # watch 只在启动时取一次，运行中改语言下一个新会话才生效


def programs_file():
    """用户名单路径：环境变量 AGENT_NET_GUARD_PROGRAMS 非空时用它（测试、排查用），否则 PROGRAMS_FILE。
    每次调用时读，不在导入时取值：测试在导入之后才设环境变量。"""
    return os.environ.get(PROGRAMS_ENV) or PROGRAMS_FILE


def _read_small_file(path):
    """只读普通文件的前 PROGRAMS_MAX_BYTES 字节，按 UTF-8 解码。读不了返回 None，绝不抛出。
    O_NONBLOCK 打开再核普通文件：名单被换成命名管道时不会卡住启动。"""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except Exception:  # noqa: BLE001
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = os.read(fd, PROGRAMS_MAX_BYTES)
        return data.decode("utf-8")
    except Exception:  # noqa: BLE001
        return None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def parse_programs(path):
    """读一个名单文件，返回 (programs, skipped)：programs 为按文件顺序的 dict 名字→续接命令，
    skipped 为 [(行号, 原因代码)]，原因 bad_name / reserved / bad_resume / duplicate。
    读不了（不存在、不是普通文件、不是 UTF-8、任何异常）返回 (None, [])，绝不抛出。
    每行“名字 [续接命令…]”，续接命令省略时取名字本身；# 开头与空行忽略。"""
    text = _read_small_file(path)
    if text is None:
        return None, []
    programs, skipped = {}, []
    try:
        for lineno, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            name = parts[0]
            resume = parts[1].strip() if len(parts) > 1 else name
            if not PROGRAM_NAME_RE.match(name):
                skipped.append((lineno, "bad_name"))
            elif (name in RESERVED_NAMES or ".bak." in name or ".tmp." in name
                  or any(os.path.lexists(os.path.join(d, name)) for d in SYSTEM_BIN_DIRS)):
                # 含 .bak. / .tmp. 的名字会撞上 install-shim 自己的备份与临时文件
                skipped.append((lineno, "reserved"))
            elif len(resume) > RESUME_MAX_LEN or not resume.isprintable():
                skipped.append((lineno, "bad_resume"))
            elif name in programs:
                skipped.append((lineno, "duplicate"))
            else:
                programs[name] = resume
    except Exception:  # noqa: BLE001  解析出错按读不了处理，由调用方退回默认名单
        return None, []
    return programs, skipped


def default_programs_paths():
    """默认名单候选：本文件所在目录的 programs.default（install-shim 复制进 DIR 的那份），其次包内 data/。
    用 abspath 不用 realpath：DIR 里的副本要先找同目录；DIR 里若是指向包的链接，第二个候选兜住。"""
    here = os.path.dirname(os.path.abspath(__file__))
    return [os.path.join(here, DEFAULT_PROGRAMS_NAME), os.path.join(here, "data", DEFAULT_PROGRAMS_NAME)]


def load_programs(path=None):
    """返回 (programs, skipped, source, used)。path 为 None 时取 programs_file()。
    用户文件读得了且至少一条有效 → source "user"；否则依次试默认名单候选，读到至少一条有效 → "default"
    （skipped 仍报用户文件的跳过行）；都不行 → ({}, skipped, "none", None)。
    绝不抛出：包装脚本不核 watch 是否起来就前台运行真程序，名单读取出错不能连累看门狗。"""
    skipped = []
    try:
        path = path or programs_file()
        programs, skipped = parse_programs(path)
        if programs:
            return programs, skipped, "user", path
        for cand in default_programs_paths():
            fallback, _ = parse_programs(cand)
            if fallback:
                return fallback, skipped, "default", cand
    except Exception:  # noqa: BLE001
        pass
    return {}, skipped, "none", None


def get_programs():
    """首次调用时读名单并缓存，之后直接返回缓存（同一进程只读一次）。"""
    global _programs_cache
    if _programs_cache is None:
        _programs_cache = load_programs()
    return _programs_cache


def msg(key, lang=None, **kw):
    """按语言取文字并格式化。绝不抛异常：闸门的拒绝 / 暂停路径不能因为取文字出错而改变结果（P15）。
    中文缺失或格式化失败退回英文；英文也失败时返回 key 加参数的原样文字。"""
    lang = lang or LANG
    # 程序名与续接命令由包装脚本经 --prog 传入；文字里用 {prog}、{resume} 占位，调用处不必每次传。
    # 人手工诊断不给 --prog 时 PROG 为空，用通用词，免得提示里空着。
    if "prog" not in kw:
        generic = MSGS["prog_generic"]
        kw["prog"] = PROG or (generic[1] if lang == "zh" else generic[0])
    # 只有用到 {resume} 的文字才读名单：watch 里只有结束会话的提示用它，且在进程已结束之后才发。
    if "resume" not in kw and "{resume}" in "".join(MSGS.get(key, ("", ""))):
        try:
            kw["resume"] = get_programs()[0].get(PROG, PROG)
        except Exception:  # noqa: BLE001
            kw["resume"] = PROG
    try:
        # 参数里的 Msg / KsReason 按同一语言展开：日志（英文）里不能混进用户语言的文字
        kw = {k: (v.text(lang) if isinstance(v, (Msg, KsReason)) else v) for k, v in kw.items()}
    except Exception:  # noqa: BLE001
        pass
    pair = MSGS.get(key)
    if pair:
        for text in ((pair[1], pair[0]) if lang == "zh" else (pair[0],)):
            try:
                return text.format(**kw)
            except Exception:  # noqa: BLE001  取文字失败只能退回，不能让闸门因此改变行为
                continue
    return "{} {}".format(key, " ".join("{}={}".format(k, v) for k, v in sorted(kw.items())))


class Msg(object):
    """一条原因：代码 + 参数。显示 / 通知用 text()（用户语言），日志用 str()（英文），去重用 key()（与语言无关）。"""

    def __init__(self, code, **args):
        self.code = code
        self.args = args

    def text(self, lang=None):
        return msg(self.code, lang, **self.args)

    def __str__(self):
        return self.text("en")

    def key(self):
        return json.dumps([self.code, self.args], sort_keys=True, default=str)

    def __eq__(self, other):
        return isinstance(other, Msg) and self.key() == other.key()

    def __ne__(self, other):
        return not self.__eq__(other)

    def __hash__(self):
        return hash(self.key())


def translate_ks_codes(value, lang=None):
    """把断网开关状态里的代码（可能逗号连接多个）翻成 lang；不认识的值（旧版 root 程序写的中文）原样显示。"""
    lang = lang or LANG
    if not value:
        return msg("unknown_reason", lang)
    parts = []
    for code in str(value).split(","):
        code = code.strip()
        parts.append(msg("ks." + code, lang) if ("ks." + code) in MSGS else code)
    return ("；" if lang == "zh" else "; ").join(parts)


class KsReason(object):
    """断网开关状态里的原因代码（+ 英文条数细节），到显示那一刻才按语言翻译；str() 为英文，供日志与去重。"""

    def __init__(self, value, detail=""):
        self.value = value
        self.detail = detail or ""

    def text(self, lang=None):
        out = translate_ks_codes(self.value, lang)
        return out + msg("paren", lang, v=self.detail) if self.detail else out

    def __str__(self):
        return self.text("en")

# 每次等 Clash 控制接口回数据的上限。机器满负荷（如并行渲染视频）时 mihomo 回话会拖到 1～2 秒，
# 2 秒会频繁误判“连不上”而暂停 claude；Clash 内核真退出时连接会被立即拒绝，不受这个值影响。
CTL_TIMEOUT_S = 5.0
CMD_TIMEOUT_S = 3.0
DEFAULT_INTERVAL_S = 1.0
DEFAULT_PROBE_IP = "1.1.1.1"
# 暂停后要连续这么多轮全部合规才恢复，避免 Clash 切换配置的中间态反复暂停/恢复。
RESUME_AFTER_OK_ROUNDS = 2
# 同一原因的系统通知和终端提示在这段时间内只发一次；规则模式下某条规则一直指向直连时，
# 会出现“断开 → 暂停 → 恢复 → 重连又被断开”的循环，不节流会刷屏。
NOTIFY_DEDUP_S = 60.0

# mihomo 出站类型里，凡是不经代理节点的一律视为违规（/proxies 实测类型名）。
NON_PROXY_TYPES = frozenset(["Direct", "Reject", "RejectDrop"])

# 对端落在这些网段时不算“公网”：本机、局域网、链路本地。
# 刻意不用 ipaddress 的 is_private：它把 198.18.0.0/15 也算私有，而这正是 TUN fake-ip 段，
# 一旦 TUN 关闭，连向残留 fake-ip 的物理网卡连接会被误放行。
ALLOWED_REMOTE_NETS = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "::1/128", "fe80::/10", "fc00::/7")]

# 自有服务器名单所在的设置文件（方案 §5.1 B）。对端必须同时在这里的 own_servers 和 Clash 的
# tun.route-exclude-address 里才放行：Clash 运行中的配置 claude 同一用户就能改，只认 Clash 名单的话，
# claude 往里加一个公网 IP 就能让看门狗放行直连它。所以这份名单只能放在 root 所有、普通用户不可写的文件里，
# 由 sudo killswitch-root config own-server add|remove 维护；文件缺失或不安全时按空名单处理（比放行更严）。
CONFIG_DIR = "/Library/Application Support/clash-killswitch"
CONFIG_PATH = CONFIG_DIR + "/config.json"
CONFIG_MAX_BYTES = 64 * 1024

EXIT_OK = 0
EXIT_VIOLATION = 1


def _safe_root_file(path, owner_uid):
    """path 及其所在目录都须属 owner_uid、组和其他人不可写、不是符号链接；返回 (是否安全, 文件状态说明)。"""
    try:
        for p in (os.path.dirname(path), path):
            st = os.lstat(p)
            if os.path.islink(p) or st.st_uid != owner_uid or st.st_mode & 0o022:
                return False, "unsafe"
    except FileNotFoundError:
        return False, "missing"
    except OSError:
        return False, "unsafe"
    return True, "ok"


def load_own_servers(path=CONFIG_PATH, owner_uid=0):
    """读设置文件里的 own_servers，返回 (地址集合, 状态 ok|missing|unsafe|invalid)。

    任何异常都按空名单处理：不放行任何自有服务器只会更严，不会把直连放出去。owner_uid 只供单测传入当前用户。
    """
    safe, state = _safe_root_file(path, owner_uid)
    if not safe:
        return frozenset(), state
    try:
        with open(path, "rb") as fh:
            raw = fh.read(CONFIG_MAX_BYTES + 1)
        if len(raw) > CONFIG_MAX_BYTES:
            return frozenset(), "invalid"
        data = json.loads(raw.decode("utf-8"))
        ips = set()
        for item in data.get("own_servers") or []:
            ip = ipaddress.ip_address(str(item).strip())
            ips.add(ip)
        return frozenset(ips), "ok"
    except (OSError, ValueError, AttributeError, TypeError):
        return frozenset(), "invalid"

# —— 即时触发（方案：仓库 docs/feature/feature-killswitch.md §5.1 B）——
# 只有这几类路由消息代表路由表或网卡真的变了（<net/route.h>）：ADD/DELETE/CHANGE、NEWADDR/DELADDR、IFINFO。
# RTM_GET 必须丢弃：看门狗自己每轮跑 `route -n get` 就会产生它，不丢会自己把自己唤醒、常态空转。
ROUTE_WATCHED_TYPES = frozenset([0x1, 0x2, 0x3, 0xc, 0xd, 0xe])
ROUTE_TYPES_WITH_RT_FLAGS = frozenset([0x1, 0x2, 0x3])
RTF_LLINFO = 0x400  # ARP / 邻居表项，局域网里有设备收发就会频繁出现，与出网路径无关
# 路由事件触发的快检最小间隔；换 Wi-Fi、开关 Clash 时路由消息成串到达，合并成一次检查。
# mihomo 退出事件不受这个间隔限制。
QUICK_MIN_GAP_S = 0.2
MIHOMO_PROCESS_NAME = "verge-mihomo"

# —— 整机断网开关（A）状态提醒 ——
KS_STATUS_PATH = "/var/run/clash-killswitch.status"
KS_CHECK_EVERY_FULL_CHECKS = 10
# 守护进程每 10 s 自检一次；状态文件超过这么久没更新，说明守护进程停了。
KS_STALE_S = 30.0
# 名单提醒里给用户照抄的命令（整机断网开关安装位置，方案 §5.2）。
KS_ROOT_CMD = "/usr/local/libexec/clash-killswitch/killswitch-root"
# 相邻两次完整检查的墙钟间隔超过它，视为电脑睡眠过（睡眠期间守护进程也不跑，状态必然陈旧，不能据此报警）。
KS_AWAKE_GAP_S = 5.0


class ControllerError(Exception):
    """控制接口连不上、超时、HTTP 非 2xx 或响应不是 JSON；按“不合规”处理（失败即关闭）。args[0] 是一条 Msg。"""

    def reason(self):
        first = self.args[0] if self.args else None
        return first if isinstance(first, Msg) else Msg("check_error", err=str(first))


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, sock_path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.sock_path = sock_path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.sock_path)
        self.sock = sock


def ctl_request(sock_path, method, path):
    conn = UnixHTTPConnection(sock_path, CTL_TIMEOUT_S)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        body = resp.read()
    except (OSError, http.client.HTTPException) as exc:
        raise ControllerError(Msg("ctl_unreachable", sock=sock_path, err="{}: {}".format(type(exc).__name__, exc)))
    finally:
        conn.close()
    if not 200 <= resp.status < 300:
        raise ControllerError(Msg("ctl_http", method=method, path=path, status=resp.status))
    if method != "GET":
        return None
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        raise ControllerError(Msg("ctl_bad_json", path=path))


def run_cmd(argv):
    """运行只读系统命令，返回 stdout 文本；命令不存在或超时返回 None。"""
    try:
        proc = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=CMD_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.decode("utf-8", "replace")


def interface_state(device):
    """返回 (是否 UP 且 RUNNING, 该网卡的地址网段列表)；网卡不存在时返回 (False, [])。"""
    out = run_cmd(["ifconfig", device])
    if not out or "flags=" not in out:
        return False, []
    flags = re.search(r"flags=\w+<([^>]*)>", out)
    names = flags.group(1).split(",") if flags else []
    nets = []
    for m in re.finditer(r"inet (\d+\.\d+\.\d+\.\d+).*?netmask (0x[0-9a-f]+)", out):
        prefix = bin(int(m.group(2), 16)).count("1")
        nets.append(ipaddress.ip_network("{}/{}".format(m.group(1), prefix), strict=False))
    for m in re.finditer(r"inet6 ([0-9a-f:]+)(?:%\S+)? prefixlen (\d+)", out):
        nets.append(ipaddress.ip_network("{}/{}".format(m.group(1), m.group(2)), strict=False))
    return ("UP" in names and "RUNNING" in names), nets


def route_interface(ip):
    out = run_cmd(["route", "-n", "get", ip])
    m = re.search(r"interface:\s*(\S+)", out or "")
    return m.group(1) if m else None


def find_mihomo_pid():
    """返回 Clash 内核 mihomo 的 PID，没在运行返回 None。

    pgrep 不返回僵尸进程，所以这里拿到的一定是活进程（快检靠这一点区分“刚退出、还没被回收”的旧进程）。
    AGENT_NET_GUARD_MIHOMO_PID 仅供回归测试指定假进程；设了它就永远返回同一个 PID。
    """
    override = os.environ.get("AGENT_NET_GUARD_MIHOMO_PID")
    if override:
        try:
            return int(override)
        except ValueError:
            return None
    out = run_cmd(["pgrep", "-x", MIHOMO_PROCESS_NAME]) or ""
    pids = [int(x) for x in out.split() if x.isdigit()]
    return min(pids) if pids else None


class RouteWatcher(object):
    """路由变化事件源：普通用户可读的 AF_ROUTE 原始 socket，非阻塞，只交给 kqueue 等待可读。

    AGENT_NET_GUARD_EVENT_FIFO 仅供回归测试，用命名管道代替路由 socket，每读到一行算一次路由变化。
    管道以读写方式打开：自己占着一个写端，打开不阻塞，测试方关掉写端后也不会一直“读到结尾”而空转。
    """

    def __init__(self, fifo_path=None):
        self.is_fifo = bool(fifo_path)
        if self.is_fifo:
            self.sock = None
            self.fd = os.open(fifo_path, os.O_RDWR | os.O_NONBLOCK)
        else:
            self.sock = socket.socket(socket.AF_ROUTE, socket.SOCK_RAW, 0)
            self.sock.setblocking(False)
            self.fd = self.sock.fileno()

    def drain(self):
        """读空积压消息；其中至少一条代表真实路由 / 网卡变化时返回 True。"""
        relevant = False
        while True:
            try:
                data = os.read(self.fd, 4096) if self.is_fifo else self.sock.recv(4096)
            except (BlockingIOError, InterruptedError):
                return relevant
            if not data:
                return relevant
            if self.is_fifo:
                relevant = relevant or b"\n" in data
            else:
                relevant = relevant or route_message_relevant(data)


def route_message_relevant(data):
    """按消息头过滤一次 recv 读到的路由消息。头部布局：msglen(u16) version(u8) type(u8) index(u16) pad flags(i32)。"""
    offset = 0
    while offset + 4 <= len(data):
        msglen = int.from_bytes(data[offset:offset + 2], sys.byteorder)
        msg_type = data[offset + 3]
        if msg_type in ROUTE_WATCHED_TYPES:
            flags = 0
            if msg_type in ROUTE_TYPES_WITH_RT_FLAGS and offset + 12 <= len(data):
                flags = int.from_bytes(data[offset + 8:offset + 12], sys.byteorder)
            if not flags & RTF_LLINFO:
                return True
        if msglen <= 0:
            break
        offset += msglen
    return False


class SleepWaiter(object):
    """事件源不可用时的退路：只按定时节拍等待，行为与改动前的 sleep(interval) 相同。"""

    exited_pid = None

    def set_pid(self, pid):
        pass

    def wait_for_event(self, timeout_s):
        time.sleep(max(0.0, timeout_s))
        return {"timer"}


class EventWaiter(object):
    """看门狗的等待点：代替固定 sleep，在 mihomo 退出或路由变化时提前醒来。

    持有一个常驻 kqueue，路由事件源只注册一次。mihomo 退出按 PID 用一次性事件注册，同一个 PID 只注册一次；
    PID 已不在（含僵尸）时注册会报 ESRCH，此时直接报一次 mihomo_exit，并把该 PID 记为已退出、不再注册，
    否则每次等待都会立刻返回、空转。只在看门狗主线程里使用，不加锁。
    """

    def __init__(self, route_watcher, on_error):
        self.kq = select.kqueue()
        self.route_watcher = route_watcher
        self.kq.control([select.kevent(route_watcher.fd, select.KQ_FILTER_READ, select.KQ_EV_ADD)], 0)
        self.on_error = on_error
        self.pid = None             # 当前要盯的 mihomo PID（来自最近一次 find_mihomo_pid）
        self.registered_pid = None  # 已在 kqueue 注册过退出事件的 PID
        self.exited_pid = None      # 已确认退出的 PID，不再注册
        self.pid_is_override = bool(os.environ.get("AGENT_NET_GUARD_MIHOMO_PID"))

    def close(self):
        """出错退回定时检查时释放 kqueue 与事件源；关闭失败不影响看门狗继续运行。"""
        for closer in (self.kq.close, self.route_watcher.sock.close if self.route_watcher.sock else
                       (lambda: os.close(self.route_watcher.fd))):
            try:
                closer()
            except OSError:
                pass

    def set_pid(self, pid):
        """更新要盯的 PID。正式运行时 pgrep 只返回活进程，所以拿到任何 PID 都清除“已退出”标记
        （新 mihomo 恰好复用旧号时也能重新注册）；测试变量生效时永远是同一个 PID，只在变化时清除。"""
        if pid is None:
            self.pid = None
            return
        if pid != self.pid or not self.pid_is_override:
            if pid == self.exited_pid:
                self.registered_pid = None
            self.exited_pid = None
        self.pid = pid

    def wait_for_event(self, timeout_s):
        """最多等 timeout_s 秒，返回触发原因集合：mihomo_exit / route_change 的子集；超时且无事件返回 {"timer"}。

        同一批可能同时返回多个事件（mihomo 退出时 TUN 网卡被拆，路由删除消息几乎同时到），所以返回集合。
        返回空集合表示醒来了但没有值得处理的事件（如路由消息全被过滤），调用方重新算超时再等。
        """
        pid = self.pid
        if pid is not None and pid != self.registered_pid and pid != self.exited_pid:
            try:
                self.kq.control([select.kevent(pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                               select.KQ_NOTE_EXIT)], 0)
                self.registered_pid = pid
            except ProcessLookupError:
                # 进程已不在或是僵尸：本次报一次退出，之后不再注册它。
                self.registered_pid = pid
                self.exited_pid = pid
                return {"mihomo_exit"}
            except OSError as exc:
                # 其它注册失败不重试（否则每次等待都重复报错），退回到只靠完整检查发现 mihomo 退出。
                self.registered_pid = pid
                self.on_error("registering the mihomo exit event failed (PID {}): {}".format(pid, exc))
        events = self.kq.control(None, 4, max(0.0, timeout_s))
        if not events:
            return {"timer"}
        triggers = set()
        for ev in events:
            if ev.filter == select.KQ_FILTER_PROC:
                # 旧 PID 的注册在换了新 PID 后仍留在 kqueue 里，它的退出与当前 mihomo 无关，忽略。
                if ev.ident != self.pid:
                    continue
                # flags 带 EV_ERROR 只会是 ESRCH（进程已不在），与 NOTE_EXIT 同样按退出处理。
                if ev.flags & select.KQ_EV_ERROR or ev.fflags & select.KQ_NOTE_EXIT:
                    self.exited_pid = ev.ident
                    triggers.add("mihomo_exit")
            elif ev.filter == select.KQ_FILTER_READ and ev.ident == self.route_watcher.fd:
                if self.route_watcher.drain():
                    triggers.add("route_change")
        return triggers


def quick_check(triggers, mihomo_pid, mihomo_known_exited, device, probe_ip, on_error):
    """事件触发时的本地快检，不访问 Clash 控制接口（它可能正是退出的那个）。返回 (违规原因列表, 更新后的 mihomo PID)。

    只覆盖“Clash 内核退出”和“出网路由离开 TUN 网卡”两类；直连模式、直连出站等仍由随后的完整检查发现。
    mihomo_pid / device 为空（启动时 Clash 未运行或控制接口出错）时跳过对应项，交给完整检查。
    mihomo_known_exited：此前已收到该 PID 的退出事件。它可能仍是僵尸，kill(pid, 0) 会误判存活，所以同样以事件为准。
    返回的 PID 只会是传入值或 pgrep 新取到的活进程。
    """
    if mihomo_pid is not None:
        if "mihomo_exit" in triggers or mihomo_known_exited:
            # 退出事件到达时进程常是僵尸（还没被父进程回收），kill(pid, 0) 仍会成功，所以以事件为准，不再探测。
            gone = True
        else:
            try:
                os.kill(mihomo_pid, 0)
                gone = False
            except ProcessLookupError:
                gone = True
            except PermissionError:
                # mihomo 以 root 运行，普通用户探测得到 EPERM，这恰恰说明进程存在。
                gone = False
            except OSError as exc:
                on_error("probing mihomo (PID {}) failed: {}".format(mihomo_pid, exc))
                gone = False
        if gone:
            new_pid = find_mihomo_pid()
            if new_pid is None or new_pid == mihomo_pid:
                # mihomo 已退出就不用再查网卡和路由了，尽快暂停。
                return [Msg("mihomo_exited", pid=mihomo_pid)], mihomo_pid
            mihomo_pid = new_pid
    if device:
        up, _nets = interface_state(device)
        if not up:
            return [Msg("tun_down", device=device)], mihomo_pid
        via = route_interface(probe_ip)
        if via != device:
            return [Msg("route_not_tun", probe=probe_ip, via=via, device=device)], mihomo_pid
    return [], mihomo_pid


def read_killswitch_alert(path, now_wall_s, awake_since_wall_s):
    """读整机断网开关（A）的状态文件，返回 (原因 Msg, 附加日志字段, 类别)；不需要提醒返回 (None, {}, None)。

    类别 "broken"：A 意图为开但失效（规则失效、守护进程停了）；"notice"：A 正常，但 Clash 名单里有地址不在放行名单
    （换了节点或加了直连服务器没 reload，这些地址此刻连不上）。两类日志事件名和通知前缀不同，不能把提醒说成失效。
    判断顺序 broken → 陈旧 → 名单提醒：守护进程停了时状态里的 unlisted 是旧值，不能盖住“停了”这个更要紧的原因；
    名单提醒另要求状态新鲜（checked_at 在 KS_STALE_S 内），否则看门狗刚启动 / 刚睡醒的 30 s 里陈旧分支还不成立，
    会把守护进程停掉前留下的旧 unlisted 当成当前问题报出来。

    原因必须固定不变：日志按“原因是否变化”（代码 + 参数）记录、通知按整条文字 60 s 去重，参数里带变化的秒数
    会每次都刷（名单提醒随地址组变化，同一组地址不变；规则失效的条数细节 reason_detail 只在细节变化时变）。

    文件不存在视为 A 未安装，不提醒；内容不是预期的 JSON 也不提醒（A 由 root 守护进程整份写入）。
    “守护进程停了”只在看门狗自己已连续运行超过 KS_STALE_S 时才判：电脑刚睡醒时状态必然陈旧，不能误报。
    """
    try:
        with open(path, encoding="utf-8") as fh:
            state = json.loads(fh.read())
    except (OSError, ValueError):
        return None, {}, None
    if not isinstance(state, dict) or state.get("intent") != "on":
        return None, {}, None
    if state.get("result") == "broken":
        return Msg("ks_rules_broken", reason=KsReason(state.get("reason"), state.get("reason_detail"))), {}, "broken"
    checked_at = state.get("checked_at")
    if not isinstance(checked_at, (int, float)):
        return None, {}, None
    if now_wall_s - checked_at > KS_STALE_S and now_wall_s - awake_since_wall_s >= KS_STALE_S:
        return Msg("ks_stale", seconds=int(KS_STALE_S)), {"stale_s": int(now_wall_s - checked_at)}, "broken"
    if now_wall_s - checked_at > KS_STALE_S:
        return None, {}, None
    unlisted = state.get("unlisted")
    if isinstance(unlisted, list) and unlisted:
        return (Msg("ks_unlisted", addrs=", ".join(str(a) for a in unlisted), cmd=KS_ROOT_CMD), {}, "notice")
    if state.get("unlisted_error"):
        return (Msg("ks_unlisted_error", err=KsReason(state["unlisted_error"]), cmd=KS_ROOT_CMD), {}, "notice")
    return None, {}, None


def resolve_leaf(proxies, name):
    """沿选择器的 now 一路解析到实际节点，返回 (节点名, 类型)；遇到环或缺项时停在当前节点。"""
    seen = set()
    while name in proxies and name not in seen:
        seen.add(name)
        now = proxies[name].get("now")
        if not now:
            break
        name = now
    return name, proxies.get(name, {}).get("type", "")


class Status(object):
    """一次状态检查的结果。reasons 为空即合规；tun_nets 供连接检查判断“本地地址是否在 TUN 上”。
    device 是 /configs 里的 TUN 网卡名，空串表示没读到（控制接口出错），供快检缓存使用。"""

    def __init__(self):
        self.reasons = []
        self.tun_nets = []
        # Clash 排除在 TUN 外的单台主机（tun.route-exclude-address 里的 /32、/128）。这些地址是用户在 Clash
        # 扩展脚本里明确设为直连的自有服务器（SSH 登录用），系统本来就不让它们进 TUN，claude 连它们只能走物理网卡；
        # 不放行就会把 claude 里对这些服务器的 ssh 当场杀掉。只认单台主机：网段（如 0.0.0.0/0）照旧算违规，
        # 否则改一行 Clash 配置就能让整个闸门失效。整机断网开关（A）取的是同一个配置项，但它读配置文件
        # clash-verge.yaml（还会并入节点 IP），这里读 mihomo 运行中的 /configs。
        self.excluded_nets = []
        self.proxies = {}
        self.device = ""


def host_excludes(entries, own_servers):
    """route-exclude-address → 其中的单台主机网段列表；网段、无法解析、不在 own_servers（设置文件）里的项一律丢弃。"""
    nets = []
    for entry in entries or []:
        try:
            net = ipaddress.ip_network(str(entry).strip(), strict=False)
        except ValueError:
            continue
        if net.num_addresses == 1 and net.network_address in own_servers:
            nets.append(net)
    return nets


def check_status(sock_path, probe_ip, own_servers=frozenset()):
    """检查 Clash 当前状态（方案 C1–C4）。控制接口异常时直接返回，因为后续各项都依赖它。
    own_servers：设置文件里的自有服务器名单（load_own_servers），每轮由调用方读一次传入。"""
    status = Status()
    try:
        configs = ctl_request(sock_path, "GET", "/configs")
        status.proxies = (ctl_request(sock_path, "GET", "/proxies") or {}).get("proxies", {})
    except ControllerError as exc:
        status.reasons.append(exc.reason())
        return status

    tun = configs.get("tun") or {}
    status.excluded_nets = host_excludes(tun.get("route-exclude-address"), own_servers)
    device = tun.get("device") or ""
    status.device = device
    if not tun.get("enable"):
        status.reasons.append(Msg("tun_disabled"))
    elif not device:
        status.reasons.append(Msg("tun_device_empty"))
    else:
        up, nets = interface_state(device)
        status.tun_nets = nets
        if not up:
            status.reasons.append(Msg("tun_down", device=device))
        else:
            via = route_interface(probe_ip)
            if via != device:
                status.reasons.append(Msg("route_not_tun", probe=probe_ip, via=via, device=device))

    mode = str(configs.get("mode", "")).lower()
    if mode == "direct":
        status.reasons.append(Msg("mode_direct"))
    elif mode == "global":
        leaf, leaf_type = resolve_leaf(status.proxies, "GLOBAL")
        if leaf_type in NON_PROXY_TYPES:
            status.reasons.append(Msg("global_direct", leaf=leaf, type=leaf_type))
    return status


def check_proxy_env():
    """方案 C5：启动命令设的本机代理端口必须连得上，否则 claude 只会报网络错误而看不出原因。"""
    reasons = []
    for var in ("HTTPS_PROXY", "https_proxy"):
        value = os.environ.get(var)
        if not value:
            continue
        parts = urllib.parse.urlsplit(value)
        host, port = parts.hostname, parts.port
        if host not in ("127.0.0.1", "localhost", "::1") or not port:
            continue
        try:
            socket.create_connection((host, port), timeout=1.0).close()
        except OSError as exc:
            reasons.append(Msg("proxy_port_down", var=var, host=host, port=port, err=exc.strerror or str(exc)))
    return reasons


def ip_in(ip, nets):
    return any(ip.version == n.version and ip in n for n in nets)


def split_endpoint(text):
    """lsof 的 `203.0.113.4:443` 或 `[::1]:443` → (ip 对象, 端口)；解析失败返回 (None, None)。"""
    host, _, port = text.rpartition(":")
    host = host.strip("[]").split("%")[0]
    try:
        return ipaddress.ip_address(host), int(port)
    except ValueError:
        return None, None


# Codex HUD 的私有 tmux socket：固定在 HUD 状态目录的 codex-hud/tmux/ 下、以 .sock 结尾（HUD cli.mjs 的
# createPrivateTmuxSocketPath）。只认这一种，用户自己 tmux -S 起的会话即使被树里的程序 attach 也不并入。
# 路径不含空白才能从命令行里可靠切出来；含空白时不跟随（见 ProcTree.hud_skipped）。
HUD_SOCKET_RE = re.compile(r"(?:^|\s)-S\s+(\S*/codex-hud/tmux/[^/\s]+\.sock)(?=\s|$)")
HUD_SOCKET_HINT = "/codex-hud/tmux/"
HUD_RUN_MARK = "__run-codex"   # HUD 窗格里运行 codex 的那一层（另一个窗格是联网刷新额度的状态栏，不是主进程）


class ProcTree(object):
    """一次进程表快照的结果。

    pids：要管的全部进程（root 的后代 + 已跟随的 HUD 私有 tmux 服务的后代；看门狗自身及其后代除外）。
          tmux 服务进程本身不在其中：暂停时由 cmd_watch 另外先停服务、恢复时最后放开（见 pause 的注释）；
    tops：主进程链的起点（root 的直接子进程 + 各 tmux 服务下命令行含 __run-codex 的直接子进程）；
    children：父 PID → 子 PID 列表（已去掉看门狗自身）；
    new_servers：本轮新开始跟随的 [(服务 PID, socket)]；hud_skipped：见到 HUD socket 但路径含空白、无法跟随。"""

    def __init__(self, pids, tops, children, new_servers=(), hud_skipped=False):
        self.pids, self.tops, self.children = pids, tops, children
        self.new_servers, self.hud_skipped = list(new_servers), hud_skipped


def _is_tmux(args):
    first = args.split(None, 1)[0] if args.strip() else ""
    return os.path.basename(first) == "tmux"


def _hud_socket(args):
    m = HUD_SOCKET_RE.search(args)
    return m.group(1) if m else None


def process_tree(root, exclude_root, followed=None):
    """取 root 的进程树，并跟随 Codex HUD 的私有 tmux 服务（方案 feature-agent-rename.md §5.1 C1）。

    HUD 不在 tmux 里时会起一个私有 tmux 服务（父进程为 1），真 codex 跑在它的窗格里、不在 root 的后代中。
    followed 是调用方（watch）保存的 {服务 PID: socket}：一旦发现就一直跟随，直到该 PID 不在或命令行对不上
    （防 PID 复用）；不依赖当轮树里是否还有 tmux 客户端——HUD 在 new-session 与 attach 之间有几条短命令，
    中间存在没有客户端的空隙。"""
    if followed is None:
        followed = {}
    out = run_cmd(["ps", "-A", "-o", "pid=,ppid=,args="]) or ""
    procs = {}
    for line in out.splitlines():
        # 只切两刀：PID、PPID 之后整段都是命令行（里面的路径可能含空格）
        fields = line.split(None, 2)
        if len(fields) >= 2 and fields[0].isdigit() and fields[1].isdigit():
            procs[int(fields[0])] = (int(fields[1]), fields[2] if len(fields) > 2 else "")
    children = {}
    for pid, (ppid, _args) in procs.items():
        if pid != exclude_root:
            children.setdefault(ppid, []).append(pid)

    def descendants(starts):
        found, stack = [], list(starts)
        while stack:
            pid = stack.pop()
            found.append(pid)
            stack.extend(children.get(pid, []))
        return found

    own = descendants(children.get(root, []))
    new_servers, hud_skipped = [], False
    for pid in own:
        args = procs.get(pid, (0, ""))[1]
        if not _is_tmux(args):
            continue
        sock = _hud_socket(args)
        if sock is None:
            hud_skipped = hud_skipped or HUD_SOCKET_HINT in args
            continue
        for spid, (sppid, sargs) in procs.items():
            if (spid not in followed and sppid == 1 and _is_tmux(sargs) and "new-session" in sargs
                    and _hud_socket(sargs) == sock):
                followed[spid] = sock
                new_servers.append((spid, sock))
    for spid, sock in list(followed.items()):
        sppid, sargs = procs.get(spid, (0, ""))
        if sppid != 1 or not _is_tmux(sargs) or _hud_socket(sargs) != sock:
            del followed[spid]

    pids, seen = [], set()
    for pid in own:
        if pid not in seen:
            seen.add(pid)
            pids.append(pid)
    tops = set(children.get(root, []))
    for spid in followed:
        kids = children.get(spid, [])
        tops |= {k for k in kids if HUD_RUN_MARK in procs.get(k, (0, ""))[1]}
        for pid in descendants(kids):
            if pid not in seen:
                seen.add(pid)
                pids.append(pid)
    return ProcTree(pids, tops, children, new_servers, hud_skipped)


def main_chain(tops, children, conn_pids, ends):
    """主进程链（方案 §5.1 C2）：主进程自己直连只能结束整个会话，子进程直连只结束那一个，所以要认准“本体”。

    从每个起点往下走：当前节点恰好一个子进程、本轮没有任何带对端的连接（含回环、TUN）、也不在 ends 里，
    就把它的唯一子进程也算主进程——这些是只转发不联网的外壳（HUD 的 node、codex.js 的 node）。
    一旦某节点有过连接就记进 ends（调用方保存，每轮先与现存进程取交集），以后链到它即停：
    走代理监听端口时 API 连接对端是 127.0.0.1、原生程序空闲时可能一条连接都没有，都不能越过它，
    否则会把它唯一的工具子进程误当主进程。claude 原生程序第一层就有连接，链停在第一层，与 0.1.0 相同。"""
    chain = set()
    for top in tops:
        node, depth = top, 0
        while node is not None and depth < 64:
            chain.add(node)
            depth += 1
            if node in conn_pids:
                ends.add(node)
                break
            if node in ends:
                break
            kids = children.get(node, [])
            node = kids[0] if len(kids) == 1 else None
    return chain


def list_sockets(pids):
    """返回 [(pid, 本地 ip, 本地端口, 对端 ip, 对端端口)]，只含已有对端的 TCP/UDP 连接。"""
    if not pids:
        return []
    out = run_cmd(["lsof", "-nP", "-a", "-p", ",".join(str(p) for p in pids), "-i", "-F", "pn"]) or ""
    result, pid = [], None
    for line in out.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and "->" in line and pid is not None:
            local, remote = line[1:].split("->", 1)
            lip, lport = split_endpoint(local)
            rip, rport = split_endpoint(remote)
            if lip is not None and rip is not None:
                result.append((pid, lip, lport, rip, rport))
    return result


def find_violations(sock_path, status, pids):
    """连接检查（L2）。返回 (物理网卡直连列表, 直连出站列表, 本轮全部连接)。

    物理网卡直连元素为 (pid, 描述)；直连出站元素为 (mihomo 连接 id, 描述)；
    全部连接即 list_sockets 的结果，供主进程链判定“谁有连接”，免得再调一次 lsof。
    """
    sockets = list_sockets(pids)
    loopback = [ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128")]
    direct, to_match = [], {}
    for pid, lip, lport, rip, rport in sockets:
        desc = "PID {} {}:{} -> {}:{}".format(pid, lip, lport, rip, rport)
        on_loop = ip_in(lip, loopback) and ip_in(rip, loopback)
        on_tun = ip_in(lip, status.tun_nets)
        if on_loop or on_tun:
            # 这两类连接要么连到 mihomo 监听器、要么被 TUN 接走，出站由 mihomo 决定，下面按源端口查出站节点。
            to_match[(str(lip), lport)] = desc
        elif not ip_in(rip, ALLOWED_REMOTE_NETS) and not ip_in(rip, status.excluded_nets):
            direct.append((pid, desc))
    bad_chain = []
    if to_match:
        conns = (ctl_request(sock_path, "GET", "/connections") or {}).get("connections") or []
        for conn in conns:
            meta = conn.get("metadata") or {}
            key = (meta.get("sourceIP", ""), int(meta.get("sourcePort") or 0))
            chains = conn.get("chains") or []
            if key not in to_match or not chains:
                continue
            # mihomo 的 chains 从实际节点排到外层分组，chains[0] 才是真正拨号出去的那个。
            leaf_type = status.proxies.get(chains[0], {}).get("type", "")
            if leaf_type in NON_PROXY_TYPES or chains[0] in ("DIRECT", "REJECT"):
                bad_chain.append((conn.get("id", ""), "{} via outbound {} ({}, host={})".format(
                    to_match[key], chains[0], leaf_type or "?", meta.get("host", ""))))
    return direct, bad_chain, sockets


def log_event(root, event, **fields):
    """追加一行到日志文件；日志失败不影响闸门本身。"""
    parts = ["{} {} root={} event={} prog={}".format(time.strftime("%Y-%m-%d %H:%M:%S"), PREFIX, root, event, PROG)]
    parts.extend("{}={}".format(k, json.dumps(v, ensure_ascii=False)) for k, v in fields.items())
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(" ".join(parts) + "\n")
    except OSError:
        pass


class Notifier(object):
    """系统通知 + 终端提示，同一条消息在 NOTIFY_DEDUP_S 内只发一次。"""

    def __init__(self):
        self.last_sent = {}
        self.children = []

    def send(self, message):
        """message 是已按用户语言格式化好的文字；去重按整条文字（换语言后会再发一次，属预期）。"""
        now = time.monotonic()
        if now - self.last_sent.get(message, -NOTIFY_DEDUP_S) < NOTIFY_DEDUP_S:
            return
        self.last_sent[message] = now
        # claude 的界面把终端设成 raw 模式，不会把 \n 转成回车换行，所以显式写 \r\n。
        try:
            with open("/dev/tty", "w") as tty:
                tty.write("\a\r\n{} {}\r\n".format(PREFIX, message))
        except OSError:
            pass
        # 消息经 argv 传给 AppleScript，避免引号转义问题；不等待它结束，下一轮再回收。
        script = ["osascript", "-e", "on run argv", "-e",
                  'display notification (item 1 of argv) with title (item 2 of argv)', "-e", "end run", message,
                  msg("notify_title")]
        try:
            self.children.append(subprocess.Popen(script, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                  stderr=subprocess.DEVNULL))
        except OSError:
            pass
        self.children = [c for c in self.children if c.poll() is None]


def signal_all(pids, sig):
    for pid in pids:
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass


def cmd_check(args):
    status = check_status(args.sock, args.probe_ip)
    reasons = status.reasons + check_proxy_env()
    if not reasons:
        return EXIT_OK
    # 先记日志、再打印：取文字的任何问题都不能让拒绝变成放行（msg 本身不抛异常，这里再兜一层）。
    log_event(os.getppid(), "refuse", reasons=[str(r) for r in reasons])
    try:
        sys.stderr.write("{} {}\n".format(PREFIX, msg("refuse_head")))
        for reason in reasons:
            sys.stderr.write("  - {}\n".format(reason.text() if isinstance(reason, Msg) else reason))
        sys.stderr.write("{} {}\n".format(PREFIX, msg("refuse_hint")))
    except Exception:  # noqa: BLE001
        pass
    return EXIT_VIOLATION


def cmd_watch(args):
    root, me = args.root, os.getpid()
    stopping = {"flag": False}

    def on_term(signum, _frame):
        stopping["flag"] = True

    # 关终端时 HUP 会发给整个前台进程组；看门狗必须先处理完“暂停中的进程”再退出，不能被直接打死。
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGHUP, on_term)
    notifier = Notifier()
    paused, ok_rounds = False, 0
    # 快检沿用最近一次完整检查得到的进程树，不现取（ps 要 0.1 s 以上）；随后的完整检查再补停新起的子进程。
    pids, mains = [], set()
    followed = {}   # 已跟随的 HUD 私有 tmux 服务 {PID: socket}，见 process_tree
    ends = set()    # 主进程链终点（有过连接的进程），见 main_chain
    hud_skip_logged = False
    # 暂停时一并停住的 HUD 私有 tmux 服务。tmux 发现窗格里的程序被停，会立即 killpg(SIGCONT) 把整个窗格
    # 进程组放开（2026-12-17 本机 tmux 3.7b 实测），暂停就形同虚设；先停住服务它就无从插手。
    # 恢复、结束会话时都要放开它们：恢复时排在窗格程序之后，结束时排在 SIGKILL 之后，让服务自己收尾退出。
    stopped_servers = {}   # {服务 PID: socket}
    counters = {"quick_ok": 0, "quick_pause": 0, "full_checks": 0}
    log_event(root, "watch_start", interval_s=args.interval)

    def log_error(reason):
        log_event(root, "watch_error", reason=reason)

    def release_servers():
        """放开暂停时停住的 tmux 服务。必须在窗格程序恢复或被结束之后调用（见 stopped_servers 的注释）。
        发信号前再核一次命令行仍是同一 socket 的 tmux：暂停期间服务若被外部结束、PID 被复用，不去碰无关进程。"""
        for spid, sock in sorted(stopped_servers.items()):
            out = run_cmd(["ps", "-o", "args=", "-p", str(spid)])
            # ps 超时或出错（None）时照样放开：不放就再没有机会放，HUD 会话会一直停着；
            # 只有拿到了命令行、确认已不是那个 tmux 服务时才跳过。
            if out is None or (_is_tmux(out.strip()) and _hud_socket(out.strip()) == sock):
                signal_all([spid], signal.SIGCONT)
        stopped_servers.clear()

    def pause(reasons, triggers):
        """reasons 是 Msg 列表。"""
        # 快检与完整检查共用的暂停逻辑。ok_rounds 必须清零：否则上一轮已累计的合规次数加上本轮完整检查，
        # 会在同一轮就恢复，快检的暂停当场作废。
        nonlocal paused, ok_rounds
        ok_rounds = 0
        # 暂停期间每次都重发 SIGSTOP，把上一轮之后新起的子进程也一起停住。
        # 顺序不能反：先停 tmux 服务，再停窗格里的程序，否则服务会抢在被停之前把窗格放开。
        stopped_servers.update(followed)
        signal_all(sorted(followed), signal.SIGSTOP)
        signal_all(pids, signal.SIGSTOP)
        if not paused:
            paused = True
            log_event(root, "pause", reasons=[str(r) for r in reasons], pids=pids, trigger=sorted(triggers),
                      quick_ok=counters["quick_ok"], quick_pause=counters["quick_pause"])
        sep = "；" if LANG == "zh" else "; "
        notifier.send(msg("paused", reasons=sep.join(r.text() for r in reasons)))

    # 事件源（路由 socket / 测试管道 / kqueue）出错时退回定时检查，不能让看门狗整个退出、claude 失去保护。
    try:
        waiter = EventWaiter(RouteWatcher(os.environ.get("AGENT_NET_GUARD_EVENT_FIFO")), log_error)
    except OSError as exc:
        log_error("event wait unavailable, falling back to timed checks: {}".format(exc))
        waiter = SleepWaiter()
    mihomo_pid = find_mihomo_pid()
    waiter.set_pid(mihomo_pid)
    quick_device_override = os.environ.get("AGENT_NET_GUARD_QUICK_DEVICE")
    tun_device = ""  # 最近一次成功完整检查里的 TUN 网卡名；完整检查出错时保留旧值
    pending = set()  # 尚未处理的事件触发原因，0.2 s 内到达的路由事件在这里合并
    last_quick_at = -QUICK_MIN_GAP_S
    next_full_at = time.monotonic()  # 启动后立即做第一次完整检查
    ks_path = os.environ.get("AGENT_NET_GUARD_KS_STATUS") or KS_STATUS_PATH
    awake_since_wall = last_full_wall = time.time()
    ks_last_alert = None
    own_state_last = None  # 设置文件状态上次记日志时的值，只在变化时记 own_servers_config

    try:
        while not stopping["flag"] and os.getppid() == root:
            now = time.monotonic()
            # —— 事件快检：mihomo 退出不节流；路由变化与上次快检至少间隔 QUICK_MIN_GAP_S ——
            if pending and ("mihomo_exit" in pending or now - last_quick_at >= QUICK_MIN_GAP_S):
                triggers, pending = pending, set()
                reasons, new_mihomo_pid = quick_check(
                    triggers, mihomo_pid, mihomo_pid is not None and waiter.exited_pid == mihomo_pid,
                    quick_device_override or tun_device, args.probe_ip, log_error)
                # 只在 pgrep 取到新 PID 时更新：把已退出的旧 PID 再交给 set_pid 会清掉“已退出”标记，
                # 下一次等待又去注册它、立刻报 ESRCH，形成空转。
                if new_mihomo_pid != mihomo_pid:
                    mihomo_pid = new_mihomo_pid
                    waiter.set_pid(mihomo_pid)
                last_quick_at = time.monotonic()
                if reasons:
                    counters["quick_pause"] += 1
                    pause(reasons, triggers)
                else:
                    counters["quick_ok"] += 1
                # 快检之后照常进入完整检查的节拍，不跳过：PID、网卡名缓存与恢复计数都靠它推进。
                continue

            if now < next_full_at:
                timeout_s = next_full_at - now
                if pending:
                    timeout_s = min(timeout_s, last_quick_at + QUICK_MIN_GAP_S - now)
                try:
                    pending |= waiter.wait_for_event(timeout_s) - {"timer"}
                except OSError as exc:
                    log_error("event wait failed, falling back to timed checks: {}".format(exc))
                    waiter.close()
                    waiter = SleepWaiter()
                continue

            # —— 完整检查 ——
            counters["full_checks"] += 1
            tree = process_tree(root, me, followed)
            pids = tree.pids
            for spid, sock in tree.new_servers:
                log_event(root, "tmux_follow", socket=sock, server=spid)
            if tree.hud_skipped and not hud_skip_logged:
                log_event(root, "tmux_follow_skip", reason="space")
                hud_skip_logged = True
            ends &= set(pids)
            own_servers, own_state = load_own_servers(args.config)
            if own_state != own_state_last:
                log_event(root, "own_servers_config", state=own_state, count=len(own_servers))
                own_state_last = own_state
            try:
                status = check_status(args.sock, args.probe_ip, own_servers)
                direct, bad_chain, sockets = find_violations(args.sock, status, pids)
                mains = main_chain(tree.tops, tree.children, {s[0] for s in sockets}, ends)
            except Exception as exc:  # 失败即关闭：检查本身出错时宁可暂停，也不放任未经检查的流量。
                status = Status()
                status.reasons.append(Msg("check_error", err="{}: {}".format(type(exc).__name__, exc)))
                direct, bad_chain = [], []
                mains = set(tree.tops)   # 拿不到连接表：退化为 0.1.0 的“直接子进程即主进程”
            if status.device:
                tun_device = status.device

            session_killed = False
            for pid, desc in direct:
                if pid in mains:
                    # 主进程自己走了物理网卡：已建立的连接会一直绑在物理网卡上，暂停后无法恢复，只能结束会话。
                    # 用 SIGKILL 而不是 SIGTERM：被暂停的进程要先恢复才能处理 SIGTERM，恢复的那一刻还会继续发数据。
                    signal_all(pids, signal.SIGKILL)
                    release_servers()
                    session_killed = True
                    log_event(root, "kill_session", reason="direct via physical interface", conn=desc, chain=sorted(mains))
                    notifier.send(msg("killed_session", conn=desc))
                else:
                    signal_all([pid], signal.SIGKILL)
                    log_event(root, "kill_proc", reason="direct via physical interface", conn=desc, chain=sorted(mains))
                    notifier.send(msg("killed_proc", conn=desc))
            reasons = list(status.reasons)
            for conn_id, desc in bad_chain:
                try:
                    ctl_request(args.sock, "DELETE", "/connections/" + urllib.parse.quote(conn_id, safe=""))
                    reasons.append(Msg("direct_chain", desc=desc))
                except ControllerError as exc:
                    reasons.append(Msg("direct_chain_kept", desc=desc, err=exc.reason()))

            # 已结束整个会话：本轮不再暂停，免得把刚放开、正在收尾的 tmux 服务又停住。
            if reasons:
                if not session_killed:
                    pause(reasons, {"timer"})
            elif paused:
                ok_rounds += 1
                if ok_rounds >= RESUME_AFTER_OK_ROUNDS:
                    paused, ok_rounds = False, 0
                    signal_all(pids, signal.SIGCONT)
                    release_servers()
                    # 恢复后让界面重绘一次，把暂停期间写进终端的提示盖掉。
                    signal_all(sorted(mains), signal.SIGWINCH)
                    log_event(root, "resume", pids=pids)
                    notifier.send(msg("resumed"))

            # 每次完整检查后重取 mihomo PID：Clash 重启后换了新 PID，下一次等待时注册它的退出事件。
            mihomo_pid = find_mihomo_pid()
            waiter.set_pid(mihomo_pid)

            # —— 整机断网开关（A）状态提醒：只提醒，不暂停 claude ——
            now_wall = time.time()
            # 间隔调大（如测试设 5 s）时相邻完整检查本来就超过 5 s，阈值跟着放宽，否则永远判“睡过”、陈旧提醒失效。
            if now_wall - last_full_wall > max(KS_AWAKE_GAP_S, args.interval + 4):
                awake_since_wall = now_wall
            last_full_wall = now_wall
            if counters["full_checks"] % KS_CHECK_EVERY_FULL_CHECKS == 0:
                alert, alert_fields, alert_kind = read_killswitch_alert(ks_path, now_wall, awake_since_wall)
                # 失效与名单提醒共用“上次原因”：原因在两类之间切换也会重新记一条。
                if alert and alert != ks_last_alert:
                    event = "killswitch_broken" if alert_kind == "broken" else "killswitch_notice"
                    log_event(root, event, reason=str(alert), **alert_fields)
                if alert:
                    prefix = "ks_broken_prefix" if alert_kind == "broken" else "ks_notice_prefix"
                    notifier.send(msg(prefix, alert=alert.text()))
                ks_last_alert = alert

            # 最小间隔从本次完整检查结束算起，与改动前“检查完再 sleep(interval)”一致；事件只提前触发快检。
            next_full_at = time.monotonic() + args.interval
    finally:
        # 正常退出与任何异常退出都走这里（0.2.0 前异常退出时暂停中的进程树会一直停着；现在还停着 HUD 的 tmux 服务）。
        if paused:
            # 退出时进程树仍在暂停：恢复会放出流量、留着又会变成永久停住的孤儿，所以直接结束。
            try:
                pids = process_tree(root, me, followed).pids
            except Exception:  # noqa: BLE001  取不到新进程树就用最近一次的，总比不结束强
                pass
            signal_all(pids, signal.SIGKILL)
            release_servers()
            log_event(root, "kill_session", reason="watchdog exited while processes were paused", pids=pids)
        else:
            release_servers()
        log_event(root, "watch_stop", **counters)
    return EXIT_OK


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="agent-net-guard",
        description=msg("help_desc"),
        epilog=msg("help_epilog"),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command")
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    check = sub.add_parser("check", help=msg("help_check"))
    watch = sub.add_parser("watch", help=msg("help_watch"))
    for p in (check, watch):
        # 不设 choices、不设默认：名单来自文件，校验放在下面只对 check 做（watch 不看名单，见方案 §5.1 B）。
        p.add_argument("--prog", default=None, help=msg("help_prog"))
    watch.add_argument("--root", type=int, required=True, help=msg("help_root"))
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help(sys.stderr)
        return 2
    global PROG
    PROG = args.prog or ""
    if args.command == "check" and args.prog is not None:
        # 只在启动前核名单：不在名单里的名字拒绝启动（包装脚本随之退出 75）。不能放到 watch：包装脚本不核 watch
        # 是否起来就运行真程序，watch 一拒绝程序就没人看守了。放在设置 PROG 之后，refuse 日志的 prog= 才有值。
        programs, _skipped, source, used = get_programs()
        if source == "default":
            sys.stderr.write("{} {}\n".format(PREFIX, msg("programs_fallback", path=programs_file(), default=used)))
        if args.prog not in programs:
            if not PROGRAM_NAME_RE.match(PROG):
                # 手工传进来的怪名字（含换行、空格等）按 JSON 写，免得在日志里伪造出一行
                PROG = json.dumps(PROG)
            log_event(os.getppid(), "refuse", reasons=["unknown_prog"], programs_file=programs_file(), source=source)
            sys.stderr.write("{} {}\n".format(PREFIX, msg("unknown_prog", known=", ".join(programs) or "-",
                                                           path=programs_file())))
            return 2
    uid = os.getuid()
    args.sock = os.environ.get("AGENT_NET_GUARD_SOCK") or \
        "/var/run/clash-verge-service/users/{}/verge-mihomo.sock".format(uid)
    args.probe_ip = os.environ.get("AGENT_NET_GUARD_PROBE_IP") or DEFAULT_PROBE_IP
    args.config = CONFIG_PATH
    try:
        args.interval = float(os.environ.get("AGENT_NET_GUARD_INTERVAL") or DEFAULT_INTERVAL_S)
    except ValueError:
        args.interval = DEFAULT_INTERVAL_S
    return cmd_check(args) if args.command == "check" else cmd_watch(args)


if __name__ == "__main__":
    sys.exit(main())
