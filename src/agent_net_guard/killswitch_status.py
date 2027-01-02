#!/usr/bin/python3
"""clash-killswitch：只读查看整机断网开关（A）的状态，不调 sudo、不能开关。

前置条件：macOS 自带 /usr/bin/python3；A 已安装时状态文件 /var/run/clash-killswitch.status 由 root 守护进程写出（644）。
开关只能由用户输入 sudo 密码执行 root 目录里的程序，所以 AI 工具会话能看状态、关不掉 A。
本文件会被 agent-net-guard-setup install-shim 原样复制出去运行，只能 import 标准库，不得 import 包内模块。
方案：仓库 docs/feature/feature-killswitch.md §5.1“只读状态命令”、docs/feature/feature-public-release.md §5.1 H。

用法：clash-killswitch status | list | -h
输出语言：AGENT_NET_GUARD_LANG=en|zh > ~/.config/agent-net-guard/lang > 英文。
"""

import json
import os
import sys
import time
import unicodedata

__version__ = "0.4.2"

STATUS_PATH = "/var/run/clash-killswitch.status"
ROOT_CMD = "/usr/local/libexec/clash-killswitch/killswitch-root"
LANG_ENV = "AGENT_NET_GUARD_LANG"
LANG_FILE = os.path.expanduser("~/.config/agent-net-guard/lang")

# 每条：(英文, 中文)，两句占位符一致。ks.* 是 root 程序写进状态文件的代码，与 guard.py 同名条目保持一致。
MSGS = {
    "usage": ("""Usage: clash-killswitch status
       clash-killswitch list

Shows the killswitch state (read-only, no sudo): setting, self-check result, allow-list size, last self-check,
Clash settings, addresses in Clash that are not on the allow list, and extra-list edits not yet applied.
list prints every allowed address, where it came from and its note (read-only; reload shows changes right away, the daemon refreshes it every 10 seconds).

Common root commands (need the sudo password):
  turn on:                 sudo {cmd} on
  turn off:                sudo {cmd} off
  refresh the list:        sudo {cmd} reload   (list shows the change right away)
  extra entries:           sudo {cmd} allow-extra list
  note for an address:     sudo {cmd} config note IP [NOTE]   (no NOTE clears it; then reload)
  DNS guard on:            sudo {cmd} config dns-guard on [IP...]   (lookups go to public servers, answered by Clash)
  DNS guard off:           sudo {cmd} config dns-guard off   (original DNS servers restored)
  previous root program:   sudo {cmd} rollback
All root commands: {cmd} -h (no sudo needed).

Output language: AGENT_NET_GUARD_LANG=en|zh, or agent-net-guard-setup lang zh (default English).
""", """用法：clash-killswitch status
      clash-killswitch list

查看整机断网开关状态（只读，不需要 sudo）：开关设定、自检结果、放行名单条数、上次自检时间、
Clash 设置、Clash 里不在放行名单的地址、额外名单是否改了还没生效。
list 列出放行名单的每个地址、来源与说明（只读，不需要 sudo；reload 后马上反映，守护进程每 10 秒也会刷新）。

常用的 root 命令（需 sudo 密码）：
  打开：            sudo {cmd} on
  关闭：            sudo {cmd} off
  刷新名单：        sudo {cmd} reload（list 马上能看到变化）
  额外名单：        sudo {cmd} allow-extra list
  地址说明：        sudo {cmd} config note IP [说明]（不写说明即清除，之后 reload）
  打开查号码保护：  sudo {cmd} config dns-guard on [IP...]（查号码改问由 Clash 回答的公网查号台）
  关闭查号码保护：  sudo {cmd} config dns-guard off（恢复原来的查号台）
  退回上一版：      sudo {cmd} rollback
全部 root 命令：{cmd} -h（不用 sudo）。

输出语言：AGENT_NET_GUARD_LANG=en|zh，或 agent-net-guard-setup lang zh（默认英文）。
"""),
    "bad_args": ("clash-killswitch: only status and list are supported, see -h",
                 "clash-killswitch：只支持 status、list，见 -h"),
    "not_installed": ("The killswitch is not installed (no {path}). It is optional: the guarded programs are checked "
                      "without it.\nTo install it, run this and follow the printed steps:\n"
                      "  agent-net-guard-setup killswitch-files --out ~/clash-killswitch-files",
                      "整机断网开关未安装（没有 {path}）。它是可选项，不影响受守护程序的检查。\n"
                      "要装请运行下面这条，再照打印的步骤做：\n"
                      "  agent-net-guard-setup killswitch-files --out ~/clash-killswitch-files"),
    "unreadable": ("Cannot parse the status file: {err}", "状态文件读不懂：{err}"),
    "unknown": ("unknown", "未知"),
    "paren": (" ({v})", "（{v}）"),
    "ago": ("{when} ({secs} s ago)", "{when}（{secs} 秒前）"),
    "intent_on": ("on", "打开"),
    "intent_off": ("off", "关闭"),
    "line_intent": ("Setting: {v}", "开关设定：{v}"),
    "line_result": ("Self-check: {v}", "自检结果：{v}"),
    "line_allow": ("Allow list: {n} entries (see clash-killswitch list); TUN device: {dev}",
                   "放行名单：{n} 条（clash-killswitch list 查看）；TUN 网卡：{dev}"),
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
    # 每条命令单独一行、说明放在前面：三条挤在一行时不好整条选中拷贝
    "line_hint": ("On:           sudo {cmd} on\nOff:          sudo {cmd} off\nRefresh list: sudo {cmd} reload",
                  "开：      sudo {cmd} on\n关：      sudo {cmd} off\n刷新名单：sudo {cmd} reload"),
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
    # 说明列（方案 feature-allow-notes.md §5.1 E；与 root 程序 reload 输出的同名条目一致）
    "kind.node": ("Clash node", "Clash 节点"),
    "kind.clash_direct": ("Clash direct list", "Clash 直连名单"),
    "kind.extra": ("extra list", "额外名单"),
    "desc.node": ("node: {names}", "节点名：{names}"),
    "desc.nodes": ("shared by {n} nodes: {names}", "{n} 个节点共用：{names}"),
    "desc.sep": ("; ", "；"),
    "desc.none": ("no note", "无说明"),
    "col.ip": ("Address", "地址"),
    "col.source": ("Source", "来源"),
    "col.note": ("Note", "说明"),
    "list_note_hint": ("To add a note: sudo {cmd} config note <address> <note>, then sudo {cmd} reload",
                       "补说明：sudo {cmd} config note <地址> <说明>，再 sudo {cmd} reload"),
    "list_notes_old": ("No notes yet: after upgrading the killswitch program, run sudo {cmd} reload once",
                       "还没有说明：开关程序升级后运行一次 sudo {cmd} reload"),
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
    # 查号码保护（状态文件 dns_guard 字段，方案 feature-dns-guard.md §5.2）
    "line_dns": ("DNS guard: {v}", "查号码保护：{v}"),
    "dns.old_root": ("unknown (the killswitch program is an older version)", "未知（旧版 root 程序）"),
    "dns.off": ("off", "关"),
    "dns.waiting": ("on, waits for the killswitch (DNS servers {servers})", "开，等断网开关打开后生效（查号台 {servers}）"),
    "dns.active": ("on, DNS queries go to {servers} (answered by Clash)", "开，查号码改问 {servers}（由 Clash 回答）"),
    "dns.applying": ("on, DNS servers {servers}; the block rules are not in place yet", "开，查号台 {servers}；拦截规则尚未装上"),
    "dns.kept": ("; {n} service(s) keep public DNS servers set by another program (also answered by Clash)",
                 "；{n} 个服务用着别的程序设的公网查号台（同样由 Clash 回答）"),
    "dns.fixes": ("; changed back {n} times, last {svc} at {when}", "；已改回 {n} 次，最近一次 {svc}，{when}"),
    "dns.problem": ("; problem: {v}", "；问题：{v}"),
    "dnsp.route": ("the DNS servers are not routed through the Clash TUN", "查号台不走 Clash 网卡"),
    "dnsp.not_activated": ("not turned on yet, run sudo {cmd} config dns-guard on",
                           "尚未打开，请运行 sudo {cmd} config dns-guard on"),
    "dnsp.scutil": ("the system still uses other DNS servers", "系统仍在用别的查号台"),
    "dnsp.clash_dns": ("the Clash dns section is not suitable", "Clash 的 dns 段不合适"),
    "dnsp.set_failed": ("reading or changing a network service's DNS servers failed", "读取或修改网络服务的查号台失败"),
    "dnsp.restore_pending": ("some services' DNS servers are not restored yet (retried every 10 s)",
                             "有服务的查号台还没恢复（每 10 秒重试）"),
    "dnsp.budget": ("not finished in this round, continues in the next", "本轮没做完，下一轮继续"),
    "dnsp.status_error": ("the DNS guard state could not be read (see /var/log/clash-killswitch.log)",
                          "读不到查号码保护的状态（见 /var/log/clash-killswitch.log）"),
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


def source_label(src):
    """来源列的短名（备注已在说明列里）；认不出的来源走 source_text 原样显示。"""
    key = "kind." + str(src.get("kind")) if isinstance(src, dict) else ""
    return msg(key) if key in MSGS else source_text(src)


def note_text(e):
    """说明列的文字：用户写的在前，节点名在后且总带前缀（节点名不可信，不能看起来像用户写的）。全空返回空串。"""
    note, names, count = str(e.get("note") or ""), str(e.get("node_names") or ""), e.get("node_count")
    parts = [note] if note else []
    if names:
        parts.append(msg("desc.nodes", n=count, names=names) if isinstance(count, int) and count > 1
                     else msg("desc.node", names=names))
    return msg("desc.sep").join(parts)


def pad_cell(text, width):
    """按终端显示宽度补空格（中文等宽字符占两格），列才能对齐。"""
    used = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)
    return text + " " * max(0, width - used)


def screen_text(text):
    """把终端编码编不出的字符换成 ?：节点名、说明常有中文或国旗，英文终端直接打印会抛异常。"""
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    return text.encode(enc, "replace").decode(enc, "replace")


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


def dns_text(st):
    """状态文件 dns_guard 字段 → 一行说明。旧版 root 程序不写该字段：显示“未知”，不能当成“关”。"""
    dg = st.get("dns_guard")
    if not isinstance(dg, dict):
        return msg("dns.old_root")
    servers = ", ".join(str(x) for x in dg.get("servers") or []) or "-"
    if not dg.get("enabled"):
        text = msg("dns.off")
    elif not dg.get("effective"):
        text = msg("dns.waiting", servers=servers)
    elif dg.get("applied"):
        text = msg("dns.active", servers=servers)
    else:
        text = msg("dns.applying", servers=servers)
    kept = dg.get("kept")
    if dg.get("effective") and isinstance(kept, int) and kept > 0:
        # 被留着的服务（见 killswitch-root DnsAccept）问的不是上面列的地址：要写出来，免得以为全都改成了指定查号台
        text += msg("dns.kept", n=kept)
    fixes = dg.get("fixes")
    if isinstance(fixes, int) and fixes > 0 and isinstance(dg.get("last_fix_at"), (int, float)):
        text += msg("dns.fixes", n=fixes, svc=dg.get("last_fix_service") or "?",
                    when=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(dg["last_fix_at"])))
    problem = dg.get("problem")
    if problem:
        key = "dnsp." + str(problem)
        text += msg("dns.problem", v=msg(key, cmd=ROOT_CMD) if key in MSGS else str(problem))
    return text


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
    print(msg("line_dns", v=dns_text(st)))
    print("\n" + msg("line_hint", cmd=ROOT_CMD))
    return 0


def cmd_list():
    """列出放行名单。名单由 root 自检写进状态文件的 allow 字段（每 10 秒刷新；reload 写完名单也会当场刷新），这里只读不改。"""
    st, rc = read_status()
    if st is None:
        return rc
    entries = st.get("allow")
    if not isinstance(entries, list):
        # 旧版 root 程序不写名单；不能当成“名单为空”显示，免得误以为什么都不放行
        print(msg("list_old_root"))
        print("  sudo /bin/cat '/Library/Application Support/clash-killswitch/state/allow.json'")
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
    if not any("note" in e for e in entries):
        # root 程序是旧版，或升级后还没 reload：没有说明数据，不能显示成“无说明”
        for e in entries:
            print(screen_text("  {:<16} {}".format(str(e.get("ip", "?")), source_text(e.get("source")))))
        print(msg("list_notes_old", cmd=ROOT_CMD))
        return 0
    rows = [(msg("col.ip"), msg("col.source"), msg("col.note"))]
    rows += [(str(e.get("ip", "?")), source_label(e.get("source")), note_text(e) or msg("desc.none")) for e in entries]
    for ip, source, note in rows:
        print(screen_text("  {} {} {}".format(pad_cell(ip, 16), pad_cell(source, 18), note)))
    if not all(note_text(e) for e in entries):
        print(msg("list_note_hint", cmd=ROOT_CMD))
    return 0


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv in (["-h"], ["--help"]):
        print(msg("usage", cmd=ROOT_CMD), end="")
        return 0
    if argv == ["--version"]:
        print("clash-killswitch " + __version__)
        return 0
    if argv == ["status"]:
        return cmd_status()
    if argv == ["list"]:
        return cmd_list()
    print(msg("bad_args"), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
