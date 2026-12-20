#!/usr/bin/python3
"""agent-net-guard 回归测试（方案 docs/feature/feature-net-guard.md §8 中可自动化的部分，
docs/feature/feature-killswitch.md §8 的看门狗即时触发用例 B1–B3、B5、B7，
以及 docs/feature/feature-agent-rename.md §8 的 codex 用例 T16–T18）。

前置条件：macOS；本仓库 src/ 下的包（启动时用 agent-net-guard-setup install-shim 把被测的三个文件复制到临时目录，
测的就是要发布的这一份）；tests/fakectl.py 假控制接口；
真实 Clash TUN 处于开启状态（启动时经本机 unix socket 读一次 Clash 的 /configs 取 TUN 网卡名，不发网络流量；
T7 要用真实 utun 网卡和路由，并会经 en0 向 198.51.100.1 发起一次连接）。
不改动真实 Clash：除 T7 外都通过 AGENT_NET_GUARD_SOCK 指向假控制接口。CI 不跑本脚本（没有 Clash 与 TUN）。
有其它会话在用网时，加 --skip T7,T15,T17：T7 会经物理网卡直连，T15、T17 会运行本机的 multi-claude / multi-codex
启动命令。T18 要本机装有 tmux（只起一个私有 tmux 服务，不联网），没有就 SKIP。
用法：/usr/bin/python3 <仓库>/tests/run.py [-h] [--keep] [--skip T7,T15,T17]
"""

import argparse
import contextlib
import io
import json
import os
import pty
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKECTL = os.path.join(REPO, "tests", "fakectl.py")
BIN = None   # main() 里用 install-shim 搭好的临时目录（名单里的各包装、agent-net-guard、clash-killswitch、programs.default）
REAL_SOCK = "/var/run/clash-verge-service/users/{}/verge-mihomo.sock".format(os.getuid())
INTERVAL = "0.3"

FAKE_CLAUDE = """#!/bin/sh
# 假 claude：记录 PID；第一个参数是 sleep 秒数，第二个参数（可选）是要在后台执行的命令。
echo "$$" > "$FAKE_DIR/claude.pid"
[ -n "$2" ] && sh -c "$2" &
sleep "${1:-30}"
"""


# 假 codex：仿 HUD 的 node → codex.js 的 node → 原生程序三层；前两层只转发、不联网，第三层记录 PID 后睡眠。
FAKE_CODEX = """#!/bin/sh
/bin/sh "$FAKE_DIR/codex-layer2" "$@"
"""
FAKE_CODEX_LAYER2 = """#!/bin/sh
/bin/sh "$FAKE_DIR/codex-native" "$@"
"""
FAKE_CODEX_NATIVE = """#!/bin/sh
echo "$$" > "$FAKE_DIR/codex.pid"
sleep "${1:-30}"
"""


def real_tun_device():
    out = subprocess.run(["curl", "-s", "--max-time", "2", "--unix-socket", REAL_SOCK, "http://x/configs"],
                         stdout=subprocess.PIPE).stdout
    return json.loads(out.decode())["tun"]["device"]


class Env(object):
    def __init__(self, keep):
        self.dir = tempfile.mkdtemp(prefix="net-guard-test.")
        self.keep = keep
        self.sock = os.path.join(self.dir, "fake.sock")
        self.state = os.path.join(self.dir, "state.json")
        self.deletes = os.path.join(self.dir, "deletes.log")
        fakebin = os.path.join(self.dir, "fakebin")
        os.mkdir(fakebin)
        with open(os.path.join(fakebin, "claude"), "w") as fh:
            fh.write(FAKE_CLAUDE)
        os.chmod(os.path.join(fakebin, "claude"), 0o755)
        for name, text in (("codex", FAKE_CODEX), ("codex-layer2", FAKE_CODEX_LAYER2),
                           ("codex-native", FAKE_CODEX_NATIVE)):
            path = os.path.join(fakebin if name == "codex" else self.dir, name)
            with open(path, "w") as fh:
                fh.write(text)
            os.chmod(path, 0o755)
        self.fakebin = fakebin
        self.device = real_tun_device()
        self.write_state()
        self.ctl = subprocess.Popen(["/usr/bin/python3", FAKECTL,
                                     "--sock", self.sock, "--state", self.state, "--log", self.deletes])
        for _ in range(50):
            if os.path.exists(self.sock):
                break
            time.sleep(0.05)
        # 被测目录（install-shim 搭的 bin/）由 main() 在 Env 建好后加到 PATH 最前
        self.env = dict(os.environ, PATH="{}:/usr/bin:/bin:/usr/sbin:/sbin".format(fakebin),
                        AGENT_NET_GUARD_SOCK=self.sock, AGENT_NET_GUARD_INTERVAL=INTERVAL, FAKE_DIR=self.dir,
                        AGENT_NET_GUARD_LANG="en")   # 断言按英文写；中文另见 T2–T4、C5 的 zh 一轮
        for var in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "AGENT_NET_GUARD"):
            self.env.pop(var, None)

    def write_state(self, tun=True, mode="global", leaf="N1", connections=None):
        state = {
            "configs": {"mode": mode, "tun": {"enable": tun, "device": self.device}},
            "proxies": {"GLOBAL": {"type": "Selector", "now": leaf}, "N1": {"type": "Vless"},
                        "DIRECT": {"type": "Direct"}},
            "connections": connections or [],
        }
        tmp = self.state + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(state, fh)
        os.replace(tmp, self.state)

    def close(self):
        self.ctl.terminate()
        self.ctl.wait()
        if not self.keep:
            shutil.rmtree(self.dir, ignore_errors=True)


def proc_state(pid):
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], stdout=subprocess.PIPE).stdout.decode().strip()
    return out[:1]


def wait_for(pred, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.1)
    return pred()


def read_pid(env):
    path = os.path.join(env.dir, "claude.pid")
    wait_for(lambda: os.path.exists(path) and open(path).read().strip(), 5)
    return int(open(path).read().strip())


# 包装脚本先做启动检查（含问 Clash，最长 CTL_TIMEOUT_S=5 s）才拉起看门狗，找看门狗要留足等待。
GUARD_START_WAIT_S = 10


def guard_children(root):
    out = subprocess.run(["pgrep", "-P", str(root), "-f", "agent-net-guard watch"],
                         stdout=subprocess.PIPE).stdout.decode().split()
    return [int(x) for x in out]


RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print("{} {} {}".format("PASS" if ok else "FAIL", name, detail), flush=True)


def run_wrapper(env, args, timeout=20):
    return subprocess.run(["claude"] + args, env=env.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


REFUSE_NEEDLES = {
    "en": {"T2": "Clash TUN is off", "T3a": "Clash is in direct mode", "T3b": "GLOBAL currently selects DIRECT",
           "T4": "cannot reach the Clash controller", "C5": "proxy port 127.0.0.1:9,",
           "head": "network is not compliant"},
    "zh": {"T2": "TUN 未开启", "T3a": "直连模式", "T3b": "GLOBAL 当前选的是 DIRECT", "T4": "连不上 Clash 控制接口",
           "C5": "代理端口 127.0.0.1:9", "head": "网络不合规"},
}


def t_refuse(env):
    """T2–T4、C5：不合规时拒绝启动并返回 75，原因正确；英文、中文各跑一轮（P13），英文一轮不得出现中文（P14）。"""
    for lang in ("en", "zh"):
        env.env["AGENT_NET_GUARD_LANG"] = lang
        nd = REFUSE_NEEDLES[lang]

        def ok_text(err, key):
            if nd[key] not in err or nd["head"] not in err:
                return False
            return lang != "en" or not re.search("[\u4e00-\u9fff]", err)
        cases = [("T2 TUN 关闭", dict(tun=False), "T2"),
                 ("T3a 直连模式", dict(mode="direct"), "T3a"),
                 ("T3b 全局选 DIRECT", dict(leaf="DIRECT"), "T3b")]
        for name, kw, key in cases:
            env.write_state(**kw)
            r = run_wrapper(env, ["0"])
            err = r.stderr.decode()
            record("{} [{}]".format(name, lang), r.returncode == 75 and ok_text(err, key)
                   and not os.path.exists(os.path.join(env.dir, "claude.pid")), "rc={}".format(r.returncode))
        env.write_state()
        saved = env.env["AGENT_NET_GUARD_SOCK"]
        env.env["AGENT_NET_GUARD_SOCK"] = os.path.join(env.dir, "missing.sock")
        r = run_wrapper(env, ["0"])
        record("T4 控制接口不存在 [{}]".format(lang), r.returncode == 75 and ok_text(r.stderr.decode(), "T4"),
               "rc={}".format(r.returncode))
        env.env["AGENT_NET_GUARD_SOCK"] = saved
        env.env["HTTPS_PROXY"] = "http://127.0.0.1:9"  # discard 端口，本机不会有人监听
        r = run_wrapper(env, ["0"])
        record("C5 代理端口不通 [{}]".format(lang), r.returncode == 75 and ok_text(r.stderr.decode(), "C5"),
               "rc={}".format(r.returncode))
        del env.env["HTTPS_PROXY"]
    env.env["AGENT_NET_GUARD_LANG"] = "en"


def t_ok_and_exit_code(env):
    """T1（假 claude 版）与退出码透传、看门狗随之退出。"""
    env.write_state()
    p = subprocess.Popen(["claude", "1"], env=env.env)
    wait_for(lambda: guard_children(p.pid), GUARD_START_WAIT_S)
    guards = guard_children(p.pid)
    rc = p.wait(10)
    gone = wait_for(lambda: all(subprocess.run(["kill", "-0", str(g)], stderr=subprocess.DEVNULL).returncode
                                for g in guards), 3)
    record("T1f 合规启动与看门狗生命周期", rc == 0 and len(guards) == 1 and gone, "rc={} guards={}".format(rc, guards))


def t_pause_resume(env):
    """T5：运行中关 TUN → 暂停；恢复 → 继续。"""
    env.write_state()
    p = subprocess.Popen(["claude", "30"], env=env.env)
    pid = read_pid(env)
    env.write_state(tun=False)
    paused = wait_for(lambda: proc_state(pid) == "T", 2)
    env.write_state()
    resumed = wait_for(lambda: proc_state(pid) in ("S", "R"), 3)
    p.terminate()
    os.kill(pid, signal.SIGTERM)
    p.wait(10)
    log = open(os.path.expanduser("~/Library/Logs/agent-net-guard.log")).read()
    tail = log[-3000:]
    record("T5 运行中暂停与自动恢复", paused and resumed and "event=pause" in tail and "event=resume" in tail,
           "paused={} resumed={}".format(paused, resumed))


def t_direct_child(env):
    """T7：子进程经 en0 直连公网 → 被结束，主进程继续。"""
    env.write_state()
    # 对端用 TEST-NET-2 地址：它不在放行网段里，会被判为公网；又不属于任何真实服务，测试不会把本机 IP 暴露出去。
    cmd = ("curl -s --noproxy '*' --interface en0 --connect-timeout 20 -o /dev/null "
           "'http://198.51.100.1/' & echo $! > \"$FAKE_DIR/curl.pid\"; wait")
    p = subprocess.Popen(["claude", "8", cmd], env=env.env)
    pid = read_pid(env)
    cpath = os.path.join(env.dir, "curl.pid")
    wait_for(lambda: os.path.exists(cpath) and open(cpath).read().strip(), 3)
    curl_pid = int(open(cpath).read().strip())
    killed = wait_for(lambda: subprocess.run(["kill", "-0", str(curl_pid)], stderr=subprocess.DEVNULL).returncode != 0, 4)
    main_alive = proc_state(pid) in ("S", "R")
    os.kill(pid, signal.SIGTERM)
    p.wait(10)
    record("T7 子进程物理网卡直连被结束", killed and main_alive, "killed={} main_alive={}".format(killed, main_alive))


def t_direct_chain(env):
    """T8：mihomo 连接的出站为 DIRECT → 调 DELETE 断开并暂停。"""
    env.write_state()
    # 假 claude 后台用 nc 连本机一个监听端口，制造一条回环连接，再在假接口里登记它“走了 DIRECT”。
    # 监听端放在测试进程里并一直持有连接：用 `nc -l` 当监听端时，它的 stdin 一旦读到 EOF 就会关掉连接，
    # 导致假 claude 那一侧的连接转瞬即逝、测试偶发或稳定失败（2026-10-09 实测）。
    lst = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    lst.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    lst.bind(("127.0.0.1", 18765))
    lst.listen(1)
    held = []
    threading.Thread(target=lambda: held.append(lst.accept()[0]), daemon=True).start()
    p = subprocess.Popen(["claude", "20", "sleep 30 | nc 127.0.0.1 18765"], env=env.env)
    pid = read_pid(env)

    def local_port():
        out = subprocess.run(["lsof", "-nP", "-iTCP@127.0.0.1:18765", "-sTCP:ESTABLISHED", "-F", "pn"],
                             stdout=subprocess.PIPE).stdout.decode()
        m = re.findall(r"n127\.0\.0\.1:(\d+)->127\.0\.0\.1:18765", out)
        return int(m[0]) if m else None
    wait_for(lambda: local_port() is not None, 3)
    port = local_port()
    env.write_state(connections=[{"id": "conn-1", "chains": ["DIRECT"],
                                  "metadata": {"sourceIP": "127.0.0.1", "sourcePort": str(port), "host": "x.test"}}])
    paused = wait_for(lambda: proc_state(pid) == "T", 2)
    deleted = wait_for(lambda: os.path.exists(env.deletes) and "/connections/conn-1" in open(env.deletes).read(), 2)
    env.write_state()
    resumed = wait_for(lambda: proc_state(pid) in ("S", "R"), 3)
    os.kill(pid, signal.SIGTERM)
    p.wait(10)
    for conn in held:
        conn.close()
    lst.close()
    record("T8 直连出站被断开并暂停", paused and deleted and resumed and port is not None,
           "port={} paused={} deleted={} resumed={}".format(port, paused, deleted, resumed))


def t_pty_jobcontrol(env):
    """T6：交互 zsh 下暂停/恢复不触发 suspended，Ctrl-C 退出码 130 透传。"""
    env.write_state()
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("zsh", ["zsh", "-f", "-i"], env.env)
    buf = [b""]

    def rd(t):
        end = time.time() + t
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], 0.1)
            if r:
                try:
                    buf[0] += os.read(fd, 4096)
                except OSError:
                    return
    rd(1)
    os.write(fd, b"claude 30\n")
    rd(1.5)
    cpid = read_pid(env)
    env.write_state(tun=False)
    rd(1.5)
    paused = proc_state(cpid) == "T"
    env.write_state()
    rd(2)
    resumed = proc_state(cpid) in ("S", "R")
    os.write(fd, b"\x03")
    rd(1.5)
    os.write(fd, b"echo AFTER=$?\n")
    rd(1)
    os.write(fd, b"exit\n")
    rd(0.5)
    out = buf[0].decode(errors="replace")
    ok = paused and resumed and "suspended" not in out and "AFTER=130" in out and "[agent-net-guard]" in out
    record("T6 交互终端作业控制与 Ctrl-C", ok, "paused={} resumed={} suspended={} after130={}".format(
        paused, resumed, "suspended" in out, "AFTER=130" in out))


def t_hup_cleanup(env):
    """T12：暂停中向进程组发 HUP（模拟关终端）→ 假 claude 与看门狗都退出。"""
    env.write_state()
    p = subprocess.Popen(["claude", "30"], env=env.env, start_new_session=True)
    cpid = read_pid(env)
    wait_for(lambda: guard_children(p.pid), GUARD_START_WAIT_S)
    guards = guard_children(p.pid)
    env.write_state(tun=False)
    wait_for(lambda: proc_state(cpid) == "T", 2)
    os.killpg(p.pid, signal.SIGHUP)
    p.wait(10)

    def dead(x):
        return subprocess.run(["kill", "-0", str(x)], stderr=subprocess.DEVNULL).returncode != 0
    ok = wait_for(lambda: dead(cpid) and all(dead(g) for g in guards), 3)
    env.write_state()
    record("T12 关终端无残留", ok and len(guards) == 1, "claude_dead={} guards={}".format(dead(cpid), guards))


def t_bypass(env):
    """T14：应急开关。"""
    env.write_state(tun=False)
    env.env["AGENT_NET_GUARD"] = "off"
    r = run_wrapper(env, ["0"])
    del env.env["AGENT_NET_GUARD"]
    env.write_state()
    record("T14 应急开关", r.returncode == 0 and "AGENT_NET_GUARD=off" in r.stderr.decode(), "rc={}".format(r.returncode))


LOG_PATH = os.path.expanduser("~/Library/Logs/agent-net-guard.log")


class Session(object):
    """一次带看门狗的假 claude 会话；extra_env 只作用于本次会话。日志与真实会话共用，判据只看本例 root 的行。"""

    def __init__(self, env, extra_env, seconds=60):
        pid_file = os.path.join(env.dir, "claude.pid")
        if os.path.exists(pid_file):
            os.unlink(pid_file)
        env.write_state()
        # 日志与历次运行共用，PID 可能被复用：只读本例启动之后追加的部分。
        self.log_offset = os.path.getsize(LOG_PATH) if os.path.exists(LOG_PATH) else 0
        self.interval = float(extra_env.get("AGENT_NET_GUARD_INTERVAL", INTERVAL))
        self.p = subprocess.Popen(["claude", str(seconds)], env=dict(env.env, **extra_env), start_new_session=True)
        self.cpid = read_pid(env)
        wait_for(lambda: guard_children(self.p.pid), GUARD_START_WAIT_S)
        self.guards = guard_children(self.p.pid)

    def lines(self, event=None):
        tag = " root={} ".format(self.p.pid)
        with open(LOG_PATH, "rb") as fh:
            fh.seek(self.log_offset)
            text = fh.read().decode("utf-8", "replace")
        out = [l for l in text.splitlines(True) if tag in l]
        return [l for l in out if event is None or " event={}".format(event) in l]

    def field(self, event, name):
        """取本例第一条 event 的某个字段（JSON 解码后的值），没有返回 None。"""
        for line in self.lines(event):
            # 字段值是 json.dumps 的结果（log_event）：字符串可能含空格、列表元素可能含 "]"，
            # 用正则截取都会截断，所以从 "名=" 之后直接交给 JSON 解码器按真实格式解析。
            m = re.search(r" {}=".format(re.escape(name)), line)
            if m:
                return json.JSONDecoder().raw_decode(line, m.end())[0]
        return None

    def guard_cpu_s(self):
        if not self.guards:
            return -1.0
        out = subprocess.run(["ps", "-o", "time=", "-p", str(self.guards[0])], stdout=subprocess.PIPE).stdout.decode()
        parts = out.strip().split(":")
        return float(parts[0]) * 60 + float(parts[1]) if len(parts) == 2 else -1.0

    def end(self):
        """像关终端一样向整个进程组发 HUP，等看门狗写出 watch_stop。

        不能只 SIGKILL 假 claude：它下面暂停中的 sleep 会变成孤儿一直停着，还占着本脚本的输出管道，
        导致 `run.py | grep` 永远等不到结束（2026-10-26 实测）。HUP 时看门狗会结束暂停中的整棵进程树（同 T12）。
        """
        try:
            os.killpg(self.p.pid, signal.SIGHUP)
        except ProcessLookupError:
            pass
        self.p.wait(self.interval + 10)
        wait_for(lambda: self.lines("watch_stop"), self.interval + 5)
        try:  # 兜底：组里如仍有残留进程，一并结束
            os.killpg(self.p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def write_fifo_line(path):
    """往看门狗的事件管道写一行；看门狗以读写方式占着管道，这里非阻塞打开不会卡住。"""
    fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
    os.write(fd, b"route\n")
    return fd


def t_mihomo_exit(env):
    """B1a / B1b / B1c：假 mihomo 退出（不回收 / 立即回收 / 先来路由事件再退出）→ 1 s 内暂停，trigger 含 mihomo_exit。"""
    fifo = os.path.join(env.dir, "events.fifo")
    if not os.path.exists(fifo):
        os.mkfifo(fifo)
    for name, reap, route_first in (("B1a mihomo 退出且不回收", False, False),
                                    ("B1b mihomo 退出且立即回收", True, False),
                                    ("B1c 先路由事件再 mihomo 退出", False, True)):
        fake = subprocess.Popen(["sleep", "60"])
        extra = {"AGENT_NET_GUARD_INTERVAL": "5", "AGENT_NET_GUARD_MIHOMO_PID": str(fake.pid)}
        if route_first:
            extra["AGENT_NET_GUARD_EVENT_FIFO"] = fifo
        sess = Session(env, extra)
        time.sleep(1.5)  # 等第一次完整检查结束、看门狗进入等待并注册退出事件；下一次完整检查在 5 s 后
        wfd = write_fifo_line(fifo) if route_first else None
        t0 = time.time()
        fake.kill()
        if reap:
            fake.wait()
        paused = wait_for(lambda: proc_state(sess.cpid) == "T", 1.0)
        elapsed = time.time() - t0
        sess.end()
        if wfd is not None:
            os.close(wfd)
        if not reap:
            fake.wait()
        trigger = sess.field("pause", "trigger") or []
        record(name, paused and elapsed <= 1.0 and "mihomo_exit" in trigger,
               "paused={} elapsed={:.2f}s trigger={}".format(paused, elapsed, trigger))


def t_route_event(env):
    """B2 / B3 / B7：路由事件触发快检。"""
    fifo = os.path.join(env.dir, "events.fifo")
    if not os.path.exists(fifo):
        os.mkfifo(fifo)

    # B2：快检合规 → 不暂停，quick_ok=1；关掉写端后看门狗不空转。
    sess = Session(env, {"AGENT_NET_GUARD_EVENT_FIFO": fifo})
    time.sleep(1.0)
    wfd = write_fifo_line(fifo)
    time.sleep(1.0)
    not_paused = proc_state(sess.cpid) in ("S", "R")
    cpu0 = sess.guard_cpu_s()
    time.sleep(3.0)
    cpu_open = sess.guard_cpu_s() - cpu0
    os.close(wfd)
    cpu1 = sess.guard_cpu_s()
    time.sleep(3.0)
    cpu_closed = sess.guard_cpu_s() - cpu1
    sess.end()
    quick_ok = sess.field("watch_stop", "quick_ok")
    # 空转时 3 s 会吃满约 3 s CPU；正常只有每 0.3 s 一次完整检查的开销。
    no_spin = 0 <= cpu_closed < 1.0 and cpu_closed <= cpu_open + 0.5
    record("B2 路由事件快检合规", bool(sess.guards) and not_paused and quick_ok == 1 and no_spin,
           "not_paused={} quick_ok={} cpu_3s 写端开={:.2f}s 关={:.2f}s".format(not_paused, quick_ok, cpu_open,
                                                                         cpu_closed))

    # B3：快检用一个不存在的网卡 → 暂停，trigger 含 route_change；完整检查合规后自动恢复。
    sess = Session(env, {"AGENT_NET_GUARD_EVENT_FIFO": fifo, "AGENT_NET_GUARD_QUICK_DEVICE": "utun9999"})
    time.sleep(1.0)
    wfd = write_fifo_line(fifo)
    paused = wait_for(lambda: proc_state(sess.cpid) == "T", 1.0)
    resumed = wait_for(lambda: proc_state(sess.cpid) in ("S", "R"), 3.0)
    os.close(wfd)
    sess.end()
    trigger = sess.field("pause", "trigger") or []
    has_resume = bool(sess.lines("resume"))
    record("B3 路由事件快检发现网卡不对", paused and resumed and has_resume and "route_change" in trigger,
           "paused={} resumed={} trigger={}".format(paused, resumed, trigger))

    # B7：mihomo PID 指向 root 进程（探测得 PermissionError）→ 判存活，不暂停。
    sess = Session(env, {"AGENT_NET_GUARD_EVENT_FIFO": fifo, "AGENT_NET_GUARD_MIHOMO_PID": "1"})
    time.sleep(1.0)
    wfd = write_fifo_line(fifo)
    time.sleep(1.0)
    not_paused = proc_state(sess.cpid) in ("S", "R")
    os.close(wfd)
    sess.end()
    quick_ok, quick_pause = sess.field("watch_stop", "quick_ok"), sess.field("watch_stop", "quick_pause")
    record("B7 探测 root 进程判存活", not_paused and quick_ok == 1 and quick_pause == 0 and not sess.lines("pause"),
           "not_paused={} quick_ok={} quick_pause={}".format(not_paused, quick_ok, quick_pause))


def t_killswitch_alert(env):
    """B5：整机断网开关状态文件为 broken / 陈旧时提醒，不暂停 claude。"""
    ks = os.path.join(env.dir, "killswitch.status")
    for name, state, earliest, latest in (
            ("B5a 断网开关失效提醒", {"intent": "on", "result": "broken", "reason": "pf_disabled",
                                   "reason_detail": "anchor rules 0, expected 12"}, 0.0, 12.0),
            ("B5b 断网开关守护进程停止提醒", {"intent": "on", "result": "ok"}, 30.0, 60.0)):
        state = dict(state, allow_count=3, device="utun1024", checked_at=int(time.time()) - (60 if earliest else 0))
        with open(ks, "w") as fh:
            json.dump(state, fh)
        sess = Session(env, {"AGENT_NET_GUARD_KS_STATUS": ks}, seconds=120)
        t0 = time.time()
        seen = wait_for(lambda: sess.lines("killswitch_broken"), latest)
        elapsed = time.time() - t0
        time.sleep(8.0)  # 再等至少一个提醒周期（10 次完整检查约 5–6 s），同一原因不得重复记录
        logged = len(sess.lines("killswitch_broken"))
        not_paused = proc_state(sess.cpid) in ("S", "R")
        reason = sess.field("killswitch_broken", "reason") or ""
        sess.end()
        # 日志一律英文：失效原因代码翻成英文、附带条数细节（P13 日志字段类）
        reason_ok = ("pf is disabled (anchor rules 0, expected 12)" in reason) if not earliest else \
            ("has not checked in" in reason)
        record(name, bool(sess.guards) and seen and earliest <= elapsed <= latest and logged == 1 and not_paused
               and not sess.lines("pause") and reason_ok,
               "seen={} elapsed={:.1f}s logged={} not_paused={} guards={} pause={} reason_ok={}".format(
                   seen, elapsed, logged, not_paused, len(sess.guards), len(sess.lines("pause")), reason_ok))


def t_killswitch_notice(env):
    """B5c：状态文件带 unlisted / unlisted_error 时记 killswitch_notice（名单提醒，不是失效），不暂停 claude；
    状态陈旧时只报陈旧（killswitch_broken），旧的 unlisted 全程不得冒出来（方案 §5.1 A 状态提醒的优先级与新鲜度前提）。"""
    ks = os.path.join(env.dir, "killswitch.status")
    base = {"intent": "on", "result": "ok", "allow_count": 3, "device": "utun1024", "unlisted": [], "unlisted_error": ""}
    for name, extra, want in (
            ("B5c-a 名单外地址提醒", {"unlisted": ["203.0.113.4"]}, "203.0.113.4"),
            ("B5c-b 读 Clash 配置出错提醒", {"unlisted_error": "invalid"}, "has entries reload cannot accept")):
        with open(ks, "w") as fh:
            json.dump(dict(base, checked_at=int(time.time()), **extra), fh)
        sess = Session(env, {"AGENT_NET_GUARD_KS_STATUS": ks}, seconds=60)
        seen = wait_for(lambda: sess.lines("killswitch_notice"), 12.0)
        reason = sess.field("killswitch_notice", "reason") or ""
        not_paused = proc_state(sess.cpid) in ("S", "R")
        sess.end()
        record(name, bool(sess.guards) and seen and want in reason and not sess.lines("killswitch_broken")
               and not_paused and not sess.lines("pause"),
               "seen={} reason_ok={} broken={} not_paused={}".format(
                   bool(seen), want in reason, len(sess.lines("killswitch_broken")), not_paused))
    with open(ks, "w") as fh:
        json.dump(dict(base, unlisted=["203.0.113.4"], checked_at=int(time.time()) - 60), fh)
    sess = Session(env, {"AGENT_NET_GUARD_KS_STATUS": ks}, seconds=120)
    t0 = time.time()
    seen = wait_for(lambda: sess.lines("killswitch_broken"), 60.0)
    elapsed = time.time() - t0
    not_paused = proc_state(sess.cpid) in ("S", "R")
    sess.end()
    record("B5c-c 陈旧时只报陈旧", bool(sess.guards) and seen and elapsed >= 30.0 and not sess.lines("killswitch_notice")
           and not_paused and not sess.lines("pause"),
           "seen={} elapsed={:.1f}s notice={} not_paused={}".format(
               bool(seen), elapsed, len(sess.lines("killswitch_notice")), not_paused))


MANAGED_MARKER = "# managed-by: multi-claude account="


def t_multi_claude(env):
    """T15：multi-claude 升级后的自查——启动命令仍经 PATH 调 claude，因而仍被闸门接管。

    静态：每个受管启动命令（含 claude-auto）末尾仍是按名字 `exec claude`、没有改 PATH 或 AGENT_NET_GUARD*。
    行为：假接口设为 TUN 关闭，逐个运行 `<启动命令> --version` 与 `multi-claude run <账号> -- claude --version`，
    都必须被闸门拒绝（返回 75）。若返回 0，说明调用绕过了包装脚本，闸门已失效。
    """
    cfg_path = os.path.expanduser("~/.config/multi-claude/config.json")
    mc = shutil.which("multi-claude")
    if not os.path.exists(cfg_path) or not mc:
        print("SKIP T15 本机未安装或未配置 multi-claude", flush=True)
        return
    with open(cfg_path) as fh:
        bin_dir = os.path.expanduser(json.load(fh).get("bin_dir") or "~/.local/bin")
    launchers = []
    for name in sorted(os.listdir(bin_dir)):
        path = os.path.join(bin_dir, name)
        if name.startswith("claude-") and os.path.isfile(path):
            with open(path, errors="replace") as fh:
                text = fh.read()
            # 受管标记固定在第 2 行（multi-claude launcher.py 的 render）；用户自己的同名文件不检查。
            lines = text.split("\n")
            if len(lines) > 1 and lines[1].startswith(MANAGED_MARKER):
                launchers.append((name, path, text))
    problems = []
    for name, _path, text in launchers:
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        if not lines or not re.match(r'exec claude( |$)', lines[-1]):
            problems.append("{} 末行不是按名字 exec claude：{}".format(name, lines[-1] if lines else ""))
        if re.search(r"^\s*(export\s+)?PATH=|AGENT_NET_GUARD", text, re.M):
            problems.append("{} 改了 PATH 或 AGENT_NET_GUARD*".format(name))
    record("T15a 启动命令形态", bool(launchers) and not problems,
           "共 {} 个；{}".format(len(launchers), "；".join(problems) or "无问题"))

    env.write_state(tun=False)
    run_env = dict(env.env, PATH="{}:{}:/usr/bin:/bin:/usr/sbin:/sbin".format(BIN, bin_dir))
    bad = []
    for name, path, _text in launchers:
        r = subprocess.run([path, "--version"], env=run_env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=20)
        if r.returncode != 75:
            bad.append("{} rc={}".format(name, r.returncode))
    accounts = [n[len("claude-"):] for n, _p, t in launchers if n != "claude-auto"]
    if accounts:
        r = subprocess.run([mc, "run", accounts[0], "--", "claude", "--version"], env=run_env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        if r.returncode != 75:
            bad.append("multi-claude run rc={}".format(r.returncode))
    env.write_state()
    record("T15b 启动命令与 run 仍被闸门接管", bool(launchers) and not bad, "；".join(bad) or "全部返回 75")


def read_codex_pid(env, name="codex.pid"):
    path = os.path.join(env.dir, name)
    wait_for(lambda: os.path.exists(path) and open(path).read().strip(), 8)
    return int(open(path).read().strip())


def tree_of(pid):
    """pid 及其全部后代（只读 ps，不改任何东西）。"""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], stdout=subprocess.PIPE).stdout.decode()
    kids = {}
    for line in out.splitlines():
        a, b = line.split()
        kids.setdefault(int(b), []).append(int(a))
    found, stack = [], [pid]
    while stack:
        x = stack.pop()
        found.append(x)
        stack.extend(kids.get(x, []))
    return found


def t_codex(env):
    """T16：codex 走包装脚本——不合规拒绝启动；运行中关 TUN 整树暂停（三层都停），打开后恢复。
    主进程直连结束会话、子进程直连只结束子进程的判定要经物理网卡，改由单测 WatchLoop.test_codex_* 覆盖。"""
    env.write_state(tun=False)
    r = subprocess.run(["codex", "0"], env=env.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
    err = r.stderr.decode()
    record("T16a codex 不合规拒绝启动", r.returncode == 75 and "codex was not started" in err
           and not os.path.exists(os.path.join(env.dir, "codex.pid")), "rc={}".format(r.returncode))
    env.write_state()
    p = subprocess.Popen(["codex", "30"], env=env.env, start_new_session=True)
    native = read_codex_pid(env)
    wait_for(lambda: guard_children(p.pid), GUARD_START_WAIT_S)
    guards = guard_children(p.pid)
    layers = [x for x in tree_of(p.pid) if x not in guards and x != p.pid
              and not any(x in tree_of(g) for g in guards)]
    env.write_state(tun=False)
    paused = wait_for(lambda: all(proc_state(x) == "T" for x in layers if proc_state(x)), 3)
    env.write_state()
    resumed = wait_for(lambda: all(proc_state(x) in ("S", "R", "") for x in layers), 4)
    os.killpg(p.pid, signal.SIGHUP)
    p.wait(10)
    record("T16b codex 运行中整树暂停与恢复", paused and resumed and len(guards) == 1 and native in layers,
           "layers={} paused={} resumed={}".format(len(layers), paused, resumed))
    os.unlink(os.path.join(env.dir, "codex.pid"))


FAKE_HUD = """#!/bin/sh
# Managed by Codex HUD
# 假 HUD：起私有 tmux 服务（父进程为 1），窗格里跑 __run-codex，另开一个面板窗格，然后 attach。
export CODEX_HUD_CODEX_BIN={target}
S="{sock}"
{tmux} -S "$S" -f /dev/null new-session -d -s codex-hud-t -x 80 -y 24 "/bin/sh {hudrun} __run-codex $*"
{tmux} -S "$S" split-window -d -t codex-hud-t "/bin/sh {panel}"
exec {tmux} -S "$S" attach -t codex-hud-t
"""
# 仿 HUD 的 node __run-codex：作为窗格首进程留着，以子进程方式运行 codex（不 exec）
FAKE_HUD_RUN = """#!/bin/sh
shift
"$CODEX_HUD_CODEX_BIN" "$@"
"""
FAKE_PANEL = """#!/bin/sh
echo "$$" > "$FAKE_DIR/panel.pid"
sleep 60
"""


def t_hud_tmux(env):
    """T18：仿 Codex HUD 的私有 tmux 服务（真 tmux、假 HUD 脚本，不联网）。窗格里的假 codex 与面板随整树暂停、恢复；
    CODEX_HUD_CODEX_BIN 指向假 codex 与指向包装脚本两种都要对；结束后无残留 tmux 服务与看门狗。"""
    tmux = shutil.which("tmux")
    if not tmux:
        print("SKIP T18 本机没有 tmux", flush=True)
        return
    # tmux 的 socket 路径有长度上限（约 104 字节），放在短目录里；目录名里的 codex-hud/tmux 让看门狗认得出
    short = tempfile.mkdtemp(prefix="agt.", dir="/tmp")
    sock = os.path.join(short, "codex-hud", "tmux", "t.sock")
    os.makedirs(os.path.dirname(sock))
    hud_dir = os.path.join(env.dir, "hud")
    os.makedirs(hud_dir, exist_ok=True)
    try:
        for label, target in (("假 codex", os.path.join(env.fakebin, "codex")), ("包装脚本", os.path.join(BIN, "codex"))):
            for name, text in (("hudrun", FAKE_HUD_RUN), ("panel", FAKE_PANEL)):
                with open(os.path.join(env.dir, name), "w") as fh:
                    fh.write(text)
            with open(os.path.join(hud_dir, "codex"), "w") as fh:
                fh.write(FAKE_HUD.format(target=target, sock=sock, tmux=tmux, hudrun=os.path.join(env.dir, "hudrun"),
                                         panel=os.path.join(env.dir, "panel")))
            os.chmod(os.path.join(hud_dir, "codex"), 0o755)
            for f in ("codex.pid", "panel.pid"):
                if os.path.exists(os.path.join(env.dir, f)):
                    os.unlink(os.path.join(env.dir, f))
            env.write_state()
            run_env = dict(env.env, PATH="{}:{}:{}".format(BIN, hud_dir, env.env["PATH"].split(":", 1)[1]),
                           TERM="xterm")
            pid, fd = pty.fork()
            if pid == 0:
                os.execvpe("codex", ["codex", "30"], run_env)
            stop = threading.Event()

            def drain():
                while not stop.is_set():
                    r, _, _ = select.select([fd], [], [], 0.1)
                    if r:
                        try:
                            os.read(fd, 4096)
                        except OSError:
                            return
            threading.Thread(target=drain, daemon=True).start()
            native = read_codex_pid(env)
            panel = read_codex_pid(env, "panel.pid")
            wait_for(lambda: guard_children(pid), GUARD_START_WAIT_S)
            outer = guard_children(pid)
            time.sleep(float(INTERVAL) * 3)   # 等看门狗至少一轮完整检查，发现并跟随 tmux 服务
            env.write_state(tun=False)
            # 停住后还要再观察一会儿：tmux 若把窗格放开，状态会在下一刻变回 S
            paused = wait_for(lambda: proc_state(native) == "T" and proc_state(panel) == "T", 3)
            time.sleep(1)
            paused = paused and proc_state(native) == "T" and proc_state(panel) == "T"
            env.write_state()
            resumed = wait_for(lambda: proc_state(native) in ("S", "R") and proc_state(panel) in ("S", "R"), 4)
            subprocess.run([tmux, "-S", sock, "kill-server"], stderr=subprocess.DEVNULL)
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
            stop.set()
            os.close(fd)

            def dead(x):
                return subprocess.run(["kill", "-0", str(x)], stderr=subprocess.DEVNULL).returncode != 0
            clean = wait_for(lambda: all(dead(g) for g in outer) and dead(native) and dead(panel)
                             and not subprocess.run(["pgrep", "-f", sock], stdout=subprocess.PIPE).stdout.strip(), 5)
            record("T18 HUD 私有 tmux（指向{}）".format(label), paused and resumed and len(outer) == 1 and clean,
                   "paused={} resumed={} guards={} clean={}".format(paused, resumed, outer, clean))
    finally:
        subprocess.run([tmux, "-S", sock, "kill-server"], stderr=subprocess.DEVNULL)
        shutil.rmtree(short, ignore_errors=True)


def t_multi_codex(env):
    """T17：multi-codex 的启动命令仍经 PATH 调 codex，因而仍被闸门接管（仿 T15）。
    会运行本机的启动命令（其中 multi-codex netgate 按 MULTI_CODEX_SKIP_NETCHECK=1 跳过联网检查），有其它会话时跳过。"""
    cfg_path = os.path.expanduser("~/.config/multi-codex/config.json")
    mc = shutil.which("multi-codex")
    if not os.path.exists(cfg_path) or not mc:
        print("SKIP T17 本机未安装或未配置 multi-codex", flush=True)
        return
    with open(cfg_path) as fh:
        bin_dir = os.path.expanduser(json.load(fh).get("bin_dir") or "~/.local/bin")
    launchers = []
    for name in sorted(os.listdir(bin_dir)):
        path = os.path.join(bin_dir, name)
        if name.startswith("codex-") and os.path.isfile(path):
            with open(path, errors="replace") as fh:
                text = fh.read()
            lines = text.split("\n")
            if len(lines) > 1 and lines[1].startswith("# managed-by: multi-codex account="):
                launchers.append((name, path, text))
    problems = []
    for name, _path, text in launchers:
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        if not lines or not re.match(r'exec codex( |$)', lines[-1]):
            problems.append("{} 末行不是按名字 exec codex：{}".format(name, lines[-1] if lines else ""))
        if re.search(r"^\s*(export\s+)?PATH=|AGENT_NET_GUARD", text, re.M):
            problems.append("{} 改了 PATH 或 AGENT_NET_GUARD*".format(name))
    record("T17a multi-codex 启动命令形态", bool(launchers) and not problems,
           "共 {} 个；{}".format(len(launchers), "；".join(problems) or "无问题"))
    env.write_state(tun=False)
    run_env = dict(env.env, PATH="{}:{}:/usr/bin:/bin:/usr/sbin:/sbin".format(BIN, bin_dir),
                   MULTI_CODEX_SKIP_NETCHECK="1")
    bad = []
    for name, path, _text in launchers:
        r = subprocess.run([path, "--version"], env=run_env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=30)
        if r.returncode != 75:
            bad.append("{} rc={}".format(name, r.returncode))
    env.write_state()
    record("T17b multi-codex 启动命令仍被闸门接管", bool(launchers) and not bad, "；".join(bad) or "全部返回 75")


# 可用 --skip 跳过的用例：编号 → 测试函数
SKIPPABLE = {"T7": "t_direct_child", "T15": "t_multi_claude", "T17": "t_multi_codex"}


def install_shim(target):
    """用包里的 agent-net-guard-setup install-shim 把被测文件复制到 target（与用户安装时同一条路径）。"""
    sys.path.insert(0, os.path.join(REPO, "src"))
    from agent_net_guard import setup_cmd
    with contextlib.redirect_stdout(io.StringIO()):
        rc = setup_cmd.main(["install-shim", "--dir", target, "--programs", "claude,codex,agy"])
    if rc != 0:
        raise SystemExit("install-shim failed rc={}".format(rc))


def main():
    global BIN
    parser = argparse.ArgumentParser(description="agent-net-guard 回归测试")
    parser.add_argument("--keep", action="store_true", help="保留临时目录便于排查")
    parser.add_argument("--skip", default="", help="逗号分隔要跳过的用例编号，可选 {}".format(",".join(SKIPPABLE)))
    args = parser.parse_args()
    skip = {x.strip().upper() for x in args.skip.split(",") if x.strip()}
    unknown = skip - set(SKIPPABLE)
    if unknown:
        parser.error("--skip 只认 {}".format(",".join(SKIPPABLE)))
    skip_funcs = {SKIPPABLE[x] for x in skip}
    env = Env(args.keep)
    # 程序名单放临时目录：进程内的 install_shim 在这里生成名单，看门狗子进程经 env.env 继承同一路径，
    # 不读写本机真实的 ~/.config/agent-net-guard/programs。不改 HOME：t_* 要读真实日志文件。
    programs = os.path.join(env.dir, "cfg", "programs")
    os.environ["AGENT_NET_GUARD_PROGRAMS"] = programs
    env.env["AGENT_NET_GUARD_PROGRAMS"] = programs
    BIN = os.path.join(env.dir, "bin")
    install_shim(BIN)
    env.env["PATH"] = BIN + ":" + env.env["PATH"]
    try:
        for test in (t_refuse, t_ok_and_exit_code, t_pause_resume, t_direct_child, t_direct_chain,
                     t_pty_jobcontrol, t_hup_cleanup, t_bypass, t_multi_claude, t_mihomo_exit, t_route_event,
                     t_killswitch_alert, t_killswitch_notice, t_codex, t_multi_codex, t_hud_tmux):
            if test.__name__ in skip_funcs:
                print("SKIP {}（--skip）".format(test.__name__), flush=True)
                continue
            pid_file = os.path.join(env.dir, "claude.pid")
            if os.path.exists(pid_file):
                os.unlink(pid_file)
            try:
                test(env)
            except Exception as exc:
                record(test.__name__, False, "异常 {}: {}".format(type(exc).__name__, exc))
    finally:
        env.close()
    failed = [r for r in RESULTS if not r[1]]
    print("\n合计 {} 项，失败 {} 项".format(len(RESULTS), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
