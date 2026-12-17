#!/usr/bin/python3
"""claude-killswitch：只读查看整机断网开关（A）的状态，不调 sudo、不能开关。

前置条件：macOS 自带 /usr/bin/python3；A 已安装时状态文件 /var/run/claude-killswitch.status 由 root 守护进程写出（644）。
开关只能由用户输入 sudo 密码执行 root 目录里的程序，所以 claude 会话能看状态、关不掉 A。
本文件会被 claude-net-guard-setup install-shim 原样复制出去运行，只能 import 标准库，不得 import 包内模块。
方案：仓库 docs/feature/feature-killswitch.md §5.1“只读状态命令”、docs/feature/feature-public-release.md §5.1 H。

用法：claude-killswitch status | list | -h
输出语言：CLAUDE_NET_GUARD_LANG=en|zh > ~/.config/claude-net-guard/lang > 英文。
"""

import json
import os
import sys
import time

__version__ = "0.1.0"

STATUS_PATH = "/var/run/claude-killswitch.status"
ROOT_CMD = "/usr/local/libexec/claude-killswitch/killswitch-root"
LANG_ENV = "CLAUDE_NET_GUARD_LANG"
LANG_FILE = os.path.expanduser("~/.config/claude-net-guard/lang")

# 每条：(英文, 中文)，两句占位符一致。ks.* 是 root 程序写进状态文件的代码，与 guard.py 同名条目保持一致。
MSGS = {
    "usage": ("""Usage: claude-killswitch status
       claude-killswitch list

Shows the killswitch state (read-only, no sudo): setting, self-check result, allow-list size, last self-check,
Clash settings, addresses in Clash that are not on the allow list, and extra-list edits not yet applied.
list prints every allowed address and where it came from (read-only; changes show up within 10 seconds).

Turn on / off / refresh the list (needs the sudo password):
  sudo {cmd} on
  sudo {cmd} off
  sudo {cmd} reload
  sudo {cmd} allow-extra list

Output language: CLAUDE_NET_GUARD_LANG=en|zh, or claude-net-guard-setup lang zh (default English).
""", """用法：claude-killswitch status
      claude-killswitch list

查看整机断网开关状态（只读，不需要 sudo）：开关设定、自检结果、放行名单条数、上次自检时间、
Clash 设置、Clash 里不在放行名单的地址、额外名单是否改了还没生效。
list 列出放行名单的每个地址与来源（只读，不需要 sudo；名单改动最迟 10 秒后反映出来）。

开 / 关 / 刷新名单（需 sudo 密码）：
  sudo {cmd} on
  sudo {cmd} off
  sudo {cmd} reload
  sudo {cmd} allow-extra list

输出语言：CLAUDE_NET_GUARD_LANG=en|zh，或 claude-net-guard-setup lang zh（默认英文）。
"""),
    "bad_args": ("claude-killswitch: only status and list are supported, see -h",
                 "claude-killswitch：只支持 status、list，见 -h"),
    "not_installed": ("The killswitch is not installed (no {path}).", "整机断网开关未安装（没有 {path}）。"),
    "unreadable": ("Cannot parse the status file: {err}", "状态文件读不懂：{err}"),
    "unknown": ("unknown", "未知"),
    "paren": (" ({v})", "（{v}）"),
    "ago": ("{when} ({secs} s ago)", "{when}（{secs} 秒前）"),
    "intent_on": ("on", "打开"),
    "intent_off": ("off", "关闭"),
    "line_intent": ("Setting: {v}", "开关设定：{v}"),
    "line_result": ("Self-check: {v}", "自检结果：{v}"),
    "line_allow": ("Allow list: {n} entries (see claude-killswitch list); TUN device: {dev}",
                   "放行名单：{n} 条（claude-killswitch list 查看）；TUN 网卡：{dev}"),
    "line_checked": ("Last self-check: {v}", "上次自检：{v}"),
    "line_clash": ("Clash settings: {v}", "Clash 设置：{v}"),
    "clash.ok": ("ok", "正常"),
    "clash.old_root": ("unknown (the killswitch program is an older version, reinstall it)",
                       "未知（开关程序是旧版，请重装）"),
    "clash.missing": ("not configured, run sudo {cmd} config set-clash-user <user>",
                      "未配置，请运行 sudo {cmd} config set-clash-user <用户名>"),
    "clash.invalid": ("the settings file is unsafe or unreadable, run sudo {cmd} config show",
                      "设置文件不安全或读不懂，请运行 sudo {cmd} config show"),
    "line_unlisted": ("Addresses in Clash not on the allow list: {addrs} (unreachable while the killswitch is on; "
                      "run sudo {cmd} reload)",
                      "Clash 里不在放行名单的地址：{addrs}（A 打开时连不上，请 sudo {cmd} reload）"),
    "line_unlisted_error": ("Reading the Clash config: {err} (the list may be out of date; check it and run "
                            "sudo {cmd} reload)",
                            "读 Clash 配置：{err}（名单可能过期，请检查后 sudo {cmd} reload）"),
    "line_extra_pending": ("The extra list changed but was not reloaded: sudo {cmd} reload",
                           "额外名单改了还没 reload：sudo {cmd} reload"),
    "line_hint": ("On: sudo {cmd} on    Off: sudo {cmd} off    Refresh list: sudo {cmd} reload",
                  "开：sudo {cmd} on    关：sudo {cmd} off    刷新名单：sudo {cmd} reload"),
    "list_old_root": ("The killswitch program is an older version and its status has no list. Reinstall it as the "
                      "operations manual describes, or run",
                      "开关程序是旧版，状态里没有名单：请按操作手册重装，或运行"),
    "list_intent_on": ("Setting: on (the list is in effect)", "开关设定：打开（名单生效中）"),
    "list_intent_off": ("Setting: off (the list is not in effect)", "开关设定：关闭（名单未生效）"),
    "list_warn": ("Note: the self-check result is {v}, so the list may not be in effect",
                  "注意：自检结果为 {v}，名单不一定在生效"),
    "list_empty": ("The allow list is empty (as of {when}).", "放行名单为空（截至 {when}）。"),
    "list_head": ("Allow list ({n} entries, as of {when}):", "放行名单（{n} 条，截至 {when}）："),
    "src.node": ("Clash node {note}", "节点：{note}"),
    "src.clash_direct": ("Clash direct list", "Clash 直连名单"),
    "src.clash_direct_note": ("Clash direct list: {note}", "Clash 直连名单：{note}"),
    "src.extra": ("extra list", "额外名单"),
    "src.extra_note": ("extra list: {note}", "额外名单：{note}"),
    "ks.no_allow_list": ("no allow list", "没有放行名单"),
    "ks.pf_disabled": ("pf is disabled", "pf 未启用"),
    "ks.anchor_missing": ('the main ruleset lacks anchor "com.apple/*"', '主规则集缺 anchor "com.apple/*"'),
    "ks.rule_count_mismatch": ("anchor rule count does not match", "锚点规则条数与期望不符"),
    "ks.table_count_mismatch": ("ks_allow table size does not match the allow list", "ks_allow 表条数与名单不符"),
    "ks.probe_unreadable": ("cannot read the probe rule counter", "读不到探针规则计数"),
    "ks.probe_not_counted": ("the probe packet was not counted by the anchor rule (the anchor may not be evaluated)",
                             "探针包未被锚点规则计数（锚点可能未被求值）"),
    "ks.read_failed": ("read failed", "读取失败"),
    "ks.timeout": ("read timed out", "读取超时"),
    "ks.invalid": ("has entries reload cannot accept", "有 reload 无法接受的项"),
    "ks.clash_not_configured": ("not configured", "未配置"),
}


def resolve_lang():
    """环境变量 > 用户文件 > 英文；只认 en / zh，读失败按英文。"""
    value = os.environ.get(LANG_ENV, "").strip().lower()
    if not value:
        try:
            with open(LANG_FILE, encoding="utf-8") as fh:
                value = fh.readline().strip().lower()
        except (OSError, UnicodeDecodeError):
            value = ""
    return "zh" if value == "zh" else "en"


LANG = resolve_lang()


def msg(key, **kw):
    """取文字，绝不抛异常：中文缺失或格式化失败退回英文，再失败返回 key 加参数。"""
    pair = MSGS.get(key)
    if pair:
        for text in ((pair[1], pair[0]) if LANG == "zh" else (pair[0],)):
            try:
                return text.format(**kw)
            except Exception:  # noqa: BLE001
                continue
    return "{} {}".format(key, " ".join("{}={}".format(k, v) for k, v in sorted(kw.items())))


def codes_text(value):
    """状态文件里的代码（逗号连接）翻成用户语言；旧版 root 程序写的中文等不认识的值原样显示。"""
    parts = []
    for code in str(value).split(","):
        code = code.strip()
        parts.append(msg("ks." + code) if ("ks." + code) in MSGS else code)
    return ("；" if LANG == "zh" else "; ").join(parts)


def reason_text(st):
    """自检原因 + 条数细节（reason_detail，英文）；没有原因返回空串。"""
    if not st.get("reason"):
        return ""
    text = codes_text(st["reason"])
    if st.get("reason_detail"):
        text = text + msg("paren", v=st["reason_detail"])
    return text


def source_text(src):
    """allow[].source：新格式是 {kind, note}，按 kind 翻译、备注原样；旧格式字符串原样显示。"""
    if not isinstance(src, dict):
        return str(src or "")
    kind = src.get("kind")
    note = str(src.get("note") or "")
    if kind == "node":
        return msg("src.node", note=note)
    if kind in ("clash_direct", "extra"):
        return msg("src.{}_note".format(kind), note=note) if note else msg("src." + kind)
    return note or str(kind or "")


def read_status():
    """返回 (状态字典, 退出码)；状态为 None 时已打印原因。"""
    try:
        with open(STATUS_PATH, encoding="utf-8") as fh:
            return json.loads(fh.read()), 0
    except FileNotFoundError:
        print(msg("not_installed", path=STATUS_PATH))
        return None, 0
    except (OSError, ValueError) as exc:
        print(msg("unreadable", err=exc), file=sys.stderr)
        return None, 1


def cmd_status():
    st, rc = read_status()
    if st is None:
        return rc
    checked = st.get("checked_at")
    age = msg("unknown")
    if isinstance(checked, (int, float)):
        age = msg("ago", when=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(checked)),
                  secs=int(time.time() - checked))
    intent = st.get("intent")
    print(msg("line_intent", v=msg("intent_" + intent) if intent in ("on", "off") else intent))
    reason = reason_text(st)
    print(msg("line_result", v="{}{}".format(st.get("result"), msg("paren", v=reason) if reason else "")))
    print(msg("line_allow", n=st.get("allow_count", 0), dev=st.get("device") or "-"))
    print(msg("line_checked", v=age))
    cfg = st.get("clash_config")
    # 旧版 root 程序不写 clash_config：显示“未知”并提示重装，不能当成“未配置”
    print(msg("line_clash", v=msg("clash." + cfg, cmd=ROOT_CMD) if cfg in ("ok", "missing", "invalid")
              else msg("clash.old_root")))
    if st.get("unlisted"):
        print(msg("line_unlisted", addrs=", ".join(str(a) for a in st["unlisted"]), cmd=ROOT_CMD))
    if st.get("unlisted_error"):
        print(msg("line_unlisted_error", err=codes_text(st["unlisted_error"]), cmd=ROOT_CMD))
    if st.get("extra_pending"):
        print(msg("line_extra_pending", cmd=ROOT_CMD))
    print("\n" + msg("line_hint", cmd=ROOT_CMD))
    return 0


def cmd_list():
    """列出放行名单。名单由 root 自检写进状态文件的 allow 字段（每 10 秒刷新），这里只读不改。"""
    st, rc = read_status()
    if st is None:
        return rc
    entries = st.get("allow")
    if not isinstance(entries, list):
        # 旧版 root 程序不写名单；不能当成“名单为空”显示，免得误以为什么都不放行
        print(msg("list_old_root"))
        print("  sudo /bin/cat '/Library/Application Support/claude-killswitch/allow.json'")
        return 0
    on = st.get("intent") == "on"
    print(msg("list_intent_on") if on else msg("list_intent_off"))
    if on and st.get("result") not in ("ok", "repaired"):
        # 设定为打开但自检没过时，名单不一定真在防火墙里，提示一句免得误读
        reason = reason_text(st)
        print(msg("list_warn", v="{}{}".format(st.get("result"), msg("paren", v=reason) if reason else "")))
    checked = st.get("checked_at")
    when = (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(checked)) if isinstance(checked, (int, float))
            else msg("unknown"))
    entries = [e for e in entries if isinstance(e, dict)]
    if not entries:
        print(msg("list_empty", when=when))
        return 0
    print(msg("list_head", n=len(entries), when=when))
    for e in entries:
        print("  {:<16} {}".format(str(e.get("ip", "?")), source_text(e.get("source"))))
    return 0


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv in (["-h"], ["--help"]):
        print(msg("usage", cmd=ROOT_CMD), end="")
        return 0
    if argv == ["--version"]:
        print("claude-killswitch " + __version__)
        return 0
    if argv == ["status"]:
        return cmd_status()
    if argv == ["list"]:
        return cmd_list()
    print(msg("bad_args"), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
