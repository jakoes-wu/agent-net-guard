#!/usr/bin/python3
"""公开发布改造的单元测试（方案 docs/feature/feature-public-release.md §8 P2–P6b、P10–P15）。

前置条件：macOS（或任意有 python3 的系统，部分用例用 /usr/bin/python3 跑独立副本，没有时跳过）；
不需要 sudo，不碰 pf、网络、launchd、真实设置文件与真实状态文件：被测模块里的路径常量一律指向临时目录。
运行（仓库根目录）：python3 -m unittest -v tests.test_public
"""

import ast
import contextlib
import importlib.machinery
import importlib.util
import io
import ipaddress
import json
import os
import re
import shutil
import stat
import string
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "src", "agent_net_guard")
KS_ROOT_PATH = os.path.join(PKG, "data", "killswitch", "killswitch-root")
CJK = re.compile("[一-鿿]")
SYS_PY = "/usr/bin/python3"

# 被测模块在 import 时就按环境变量与 ~/.config/agent-net-guard/lang 定下输出语言；
# 先固定成英文，免得本机切到中文后，按英文断言的用例失败。
os.environ["AGENT_NET_GUARD_LANG"] = "en"
# 程序名单同理：兜底指向一个不存在、也不会被创建的路径，任何用例都不读写本机真实的 ~/.config/agent-net-guard/programs。
# 每个 TmpCase 用例在 setUp 里再换成自己临时目录下的路径（方案 feature-program-table.md §8，D35）。
os.environ["AGENT_NET_GUARD_PROGRAMS"] = os.path.join(tempfile.gettempdir(),
                                                      "ang-test-none-{}".format(os.urandom(6).hex()), "programs")
sys.path.insert(0, os.path.join(ROOT, "src"))
from agent_net_guard import setup_cmd  # noqa: E402


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


guard = load("t_guard", os.path.join(PKG, "guard.py"))
ckst = load("t_killswitch_status", os.path.join(PKG, "killswitch_status.py"))
ks = load("t_killswitch_root", KS_ROOT_PATH)
ks.CONFIG_OWNER_UID = os.getuid()

# 公开仓库的测试只用文档网段地址，标准库不把它们算公网；在测试里给 ks 换一个把文档网段当公网的 ipaddress。
_DOC_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]


class _DocAddr(object):
    def __init__(self, addr):
        self.addr = addr
        self.is_global = True
        self.is_multicast = False

    def __str__(self):
        return str(self.addr)


def _doc_ip_address(value):
    addr = ipaddress.ip_address(value)
    if any(addr in n for n in _DOC_NETS if n.version == addr.version):
        return _DocAddr(addr)
    return addr


DOC_IPADDRESS = types.SimpleNamespace(ip_address=_doc_ip_address, IPv4Address=ipaddress.IPv4Address,
                                      ip_network=ipaddress.ip_network)

MODULES = {"guard.py": guard, "killswitch_status.py": ckst, "setup_cmd.py": setup_cmd, "killswitch-root": ks}
SOURCES = {"guard.py": os.path.join(PKG, "guard.py"), "killswitch_status.py": os.path.join(PKG, "killswitch_status.py"),
           "setup_cmd.py": os.path.join(PKG, "setup_cmd.py"), "killswitch-root": KS_ROOT_PATH}


def capture(func, *args, **kw):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = func(*args, **kw)
    return rc, out.getvalue(), err.getvalue()


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ncg-test.")
        # 每个用例一份起初不存在的名单路径，用例之间互不影响；两个看门狗模块实例的名单缓存都清掉。
        self.programs_path = os.path.join(self.tmp, "cfg", "programs")
        env = mock.patch.dict(os.environ, {"AGENT_NET_GUARD_PROGRAMS": self.programs_path})
        env.start()
        self.addCleanup(env.stop)
        for mod in (guard, setup_cmd.guard):
            mod._programs_cache = None

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, text, mode=0o644):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(path, mode)
        return path


# ———————————————————————— P2 / P3 看门狗读设置文件 ————————————————————————

class P2OwnServersFile(TmpCase):
    def cfg(self, data, dir_mode=0o755, file_mode=0o644):
        d = os.path.join(self.tmp, "cfg")
        os.makedirs(d, exist_ok=True)
        os.chmod(d, dir_mode)
        return self.write("cfg/config.json", json.dumps(data), file_mode)

    def test_missing(self):
        self.assertEqual(guard.load_own_servers(os.path.join(self.tmp, "none", "config.json"), os.getuid()),
                         (frozenset(), "missing"))

    def test_ok(self):
        path = self.cfg({"own_servers": ["203.0.113.10", "2001:db8::1"]})
        ips, state = guard.load_own_servers(path, os.getuid())
        self.assertEqual(state, "ok")
        self.assertEqual({str(x) for x in ips}, {"203.0.113.10", "2001:db8::1"})

    def test_unsafe_variants(self):
        path = self.cfg({"own_servers": ["203.0.113.10"]}, file_mode=0o666)
        self.assertEqual(guard.load_own_servers(path, os.getuid()), (frozenset(), "unsafe"))
        os.chmod(path, 0o644)
        os.chmod(os.path.dirname(path), 0o777)
        self.assertEqual(guard.load_own_servers(path, os.getuid()), (frozenset(), "unsafe"))
        os.chmod(os.path.dirname(path), 0o755)
        # 属主不对（要求 root，实际是当前用户）
        if os.getuid() != 0:
            self.assertEqual(guard.load_own_servers(path, 0), (frozenset(), "unsafe"))
        link = os.path.join(os.path.dirname(path), "link.json")
        os.symlink(path, link)
        self.assertEqual(guard.load_own_servers(link, os.getuid()), (frozenset(), "unsafe"))

    def test_invalid_content(self):
        for text in ("{bad", json.dumps({"own_servers": ["not-an-ip"]}), json.dumps([1, 2])):
            path = self.write("cfg/config.json", text)
            os.chmod(os.path.dirname(path), 0o755)
            self.assertEqual(guard.load_own_servers(path, os.getuid()), (frozenset(), "invalid"), text)


class P3DoubleSource(unittest.TestCase):
    def test_both_required(self):
        own = frozenset(guard.ipaddress.ip_address(a) for a in ("203.0.113.10",))
        nets = guard.host_excludes(["203.0.113.10/32", "203.0.113.11/32", "198.51.100.0/24"], own)
        self.assertEqual([str(n) for n in nets], ["203.0.113.10/32"])   # 只在 Clash 名单里的不放行
        self.assertEqual(guard.host_excludes(["203.0.113.10/32"], frozenset()), [])   # 设置文件空：一个都不放


# ———————————————————————— P4 / P4b / P5 root 程序 config 与设置 ————————————————————————

class KsConfigCase(TmpCase):
    def setUp(self):
        super().setUp()
        self.saved = {k: getattr(ks, k) for k in ("CONFIG_DIR", "CONFIG_PATH", "ensure_state_dir",
                                                    "acquire_user_lock", "log", "LANG")}
        ks.CONFIG_DIR = os.path.join(self.tmp, "clash-killswitch")
        ks.CONFIG_PATH = ks.CONFIG_DIR + "/config.json"
        ks.ensure_state_dir = lambda: None
        ks.acquire_user_lock = lambda: mock.Mock()
        ks.log = lambda text: None
        ks.LANG = "en"

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(ks, k, v)
        super().tearDown()

    def config(self):
        with open(ks.CONFIG_PATH, encoding="utf-8") as fh:
            return json.load(fh)


class P4ConfigCommand(KsConfigCase):
    @mock.patch.object(ks, "ipaddress", DOC_IPADDRESS)
    def test_own_server_add_remove(self):
        rc, _, _ = capture(ks.cmd_config, ["own-server", "add", "203.0.113.10"])
        self.assertEqual(rc, 0)
        st = os.lstat(ks.CONFIG_PATH)
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(os.lstat(ks.CONFIG_DIR).st_mode), 0o755)
        capture(ks.cmd_config, ["own-server", "add", "2001:db8::10"])   # 公网 IPv6 可加（文档网段按公网对待）
        self.assertEqual(self.config()["own_servers"], ["203.0.113.10", "2001:db8::10"])
        with self.assertRaises(ks.KillswitchError):
            ks.cmd_config(["own-server", "add", "203.0.113.10"])          # 重复
        capture(ks.cmd_config, ["own-server", "remove", "203.0.113.10"])
        self.assertEqual(self.config()["own_servers"], ["2001:db8::10"])
        with self.assertRaises(ks.KillswitchError):
            ks.cmd_config(["own-server", "remove", "203.0.113.10"])       # 不在名单

    def test_own_server_rejects(self):
        for bad in ("10.0.0.0", "192.168.0.0", "203.0.113.0/24", "example.com", "fe80::1", "224.0.0.0", "::1"):
            with self.assertRaises(ks.KillswitchError, msg=bad):
                ks.validate_own_server(bad)

    def test_keeps_unknown_fields_and_set_lang(self):
        os.makedirs(ks.CONFIG_DIR)
        with open(ks.CONFIG_PATH, "w") as fh:
            json.dump({"future_field": 1, "lang": "en"}, fh)
        rc, out, _ = capture(ks.cmd_config, ["set-lang", "zh"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.config(), {"future_field": 1, "lang": "zh"})
        self.assertEqual(ks.config_lang(), "zh")
        self.assertTrue(CJK.search(out))   # set-lang 之后本次输出就换语言

    def test_set_clash_user(self):
        home = os.path.join(self.tmp, "home")
        yaml = os.path.join(home, ks.CLASH_YAML_REL)
        os.makedirs(os.path.dirname(yaml))
        with mock.patch.object(ks, "_lookup_user", return_value=(os.getuid(), home)):
            with self.assertRaises(ks.KillswitchError) as ctx:
                ks.cmd_config(["set-clash-user", "alice"])              # 文件还不存在
            self.assertEqual(ctx.exception.code, "user_yaml_missing")
            open(yaml, "w").close()
            rc, _, _ = capture(ks.cmd_config, ["set-clash-user", "alice"])
        self.assertEqual(rc, 0)
        cfg = self.config()
        self.assertEqual((cfg["clash_user"], cfg["clash_uid"], cfg["clash_yaml"]), ("alice", os.getuid(), yaml))
        self.assertEqual(ks.clash_config_state(), "ok")
        self.assertEqual(ks.clash_settings(), (yaml, os.getuid(), "alice"))

    def test_bad_usage_and_user(self):
        for args in ([], ["own-server", "add"], ["set-lang", "fr"], ["bogus"]):
            with self.assertRaises(ks.KillswitchError):
                ks.cmd_config(args)
        with self.assertRaises(ks.KillswitchError):
            ks.cmd_config(["set-clash-user", "-rf"])

    def test_unsafe_config_not_overwritten(self):
        os.makedirs(ks.CONFIG_DIR)
        with open(ks.CONFIG_PATH, "w") as fh:
            fh.write("{bad")
        with self.assertRaises(ks.KillswitchError) as ctx:
            ks.cmd_config(["set-lang", "zh"])
        self.assertEqual(ctx.exception.code, "config_unsafe")
        self.assertEqual(open(ks.CONFIG_PATH).read(), "{bad")


class P4bScanAndStatus(KsConfigCase):
    def test_scan_not_configured(self):
        scan = ks.scan_clash_inline()
        self.assertEqual(scan["error"], "clash_not_configured")
        self.assertEqual(scan["detail"]["code"], "clash_not_configured")
        self.assertEqual(ks.clash_config_state(), "missing")

    def test_config_states(self):
        os.makedirs(ks.CONFIG_DIR)
        with open(ks.CONFIG_PATH, "w") as fh:
            json.dump({"lang": "zh"}, fh)
        self.assertEqual(ks.clash_config_state(), "missing")
        with open(ks.CONFIG_PATH, "w") as fh:
            json.dump({"clash_yaml": 3, "clash_uid": "x"}, fh)
        self.assertEqual(ks.clash_config_state(), "invalid")
        os.chmod(ks.CONFIG_PATH, 0o666)
        self.assertEqual(ks.clash_config_state(), "invalid")
        self.assertEqual(ks.config_lang(), "en")   # 不安全的设置文件里的 lang 也不采用

    def test_write_status_off_branch_has_clash_config(self):
        saved = (ks.STATUS_PATH, ks.INTENT_PATH, ks.anchor_rule_lines, ks.ALLOW_PATH)
        ks.STATUS_PATH = os.path.join(self.tmp, "status")
        ks.INTENT_PATH = os.path.join(self.tmp, "intent")
        ks.ALLOW_PATH = os.path.join(self.tmp, "allow.json")
        ks.anchor_rule_lines = lambda: []
        try:
            status = ks._selfcheck(None, debounce=False)
        finally:
            ks.STATUS_PATH, ks.INTENT_PATH, ks.anchor_rule_lines, ks.ALLOW_PATH = saved
        self.assertEqual(status["intent"], "off")
        self.assertEqual(status["clash_config"], "missing")
        self.assertIn("reason_detail", status)

    def test_status_command_old_root(self):
        for lang, want in (("en", "Clash settings: unknown (the killswitch program is an older version, reinstall it)"),
                           ("zh", "Clash 设置：未知（开关程序是旧版，请重装）")):
            out = run_status_cmd("status", {"intent": "on", "result": "ok", "checked_at": 0}, lang)
            self.assertIn(want, out)
        out = run_status_cmd("status", {"intent": "off", "result": "off", "checked_at": 0, "clash_config": "missing"},
                             "en")
        self.assertIn("not configured, run sudo", out)

    def test_status_dns_guard_line(self):
        # 查号码保护一行（方案 feature-dns-guard.md §5.2）：旧版 root 程序没有该字段时显示“未知”，不能当成“关”
        base = {"intent": "on", "result": "ok", "checked_at": 0, "clash_config": "ok"}
        self.assertIn("DNS guard: unknown (the killswitch program is an older version)",
                      run_status_cmd("status", base, "en"))
        self.assertIn("查号码保护：未知（旧版 root 程序）", run_status_cmd("status", base, "zh"))
        off = dict(base, dns_guard={"enabled": False, "effective": False, "applied": False, "servers": [],
                                    "problem": "", "fixes": 0})
        self.assertIn("DNS guard: off", run_status_cmd("status", off, "en"))
        on = dict(base, dns_guard={"enabled": True, "effective": True, "applied": True,
                                   "servers": ["203.0.113.53"], "problem": "route", "fixes": 2,
                                   "last_fix_at": 0, "last_fix_service": "Wi-Fi"})
        out = run_status_cmd("status", on, "zh")
        self.assertIn("开，查号码改问 203.0.113.53（由 Clash 回答）", out)
        self.assertIn("已改回 2 次，最近一次 Wi-Fi", out)
        self.assertIn("问题：查号台不走 Clash 网卡", out)
        self.assertNotIn("别的程序设的公网查号台", out)
        kept = dict(on, dns_guard=dict(on["dns_guard"], kept=1))
        self.assertIn("；1 个服务用着别的程序设的公网查号台（同样由 Clash 回答）", run_status_cmd("status", kept, "zh"))


class P5ReloadNotConfigured(KsConfigCase):
    def test_reload_refused(self):
        rc, out, err = capture(ks.cmd_reload)
        self.assertEqual(rc, 2)
        self.assertIn("set-clash-user", err)


# ———————————————————————— P6 / P6b 安装命令与独立副本 ————————————————————————

class P6InstallShim(TmpCase):
    def run_setup(self, *args, path=None):
        env = {"PATH": path} if path is not None else {}
        with mock.patch.dict(os.environ, env):
            return capture(setup_cmd.main, list(args))

    def test_install_backup_check(self):
        target = os.path.join(self.tmp, "bin")
        os.makedirs(target)
        with open(os.path.join(target, "claude"), "w") as fh:
            fh.write("old wrapper\n")
        os.symlink("/nonexistent/agent-net-guard", os.path.join(target, "agent-net-guard"))
        rc, out, _ = self.run_setup("install-shim", "--dir", target)
        self.assertEqual(rc, 0)
        names = sorted(os.listdir(target))
        baks = [n for n in names if ".bak." in n]
        self.assertEqual(len(baks), 2, names)
        link_bak = [n for n in baks if n.startswith("agent-net-guard.bak.")][0]
        self.assertTrue(os.path.islink(os.path.join(target, link_bak)))   # 软链原样备份，不跟随
        wrappers = [(p, setup_cmd.WRAPPER_SRC, 0o755) for p in ("claude", "codex", "agy")]
        for name, rel, mode in list(setup_cmd.SHIM_FILES) + wrappers:
            dest = os.path.join(target, name)
            self.assertEqual(setup_cmd.sha256(dest), setup_cmd.sha256(os.path.join(PKG, rel)))
            self.assertEqual(stat.S_IMODE(os.stat(dest).st_mode), mode, name)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(target, "programs.default")).st_mode), 0o644)
        # 重装同样内容：不再产生备份
        self.run_setup("install-shim", "--dir", target)
        self.assertEqual(len([n for n in os.listdir(target) if ".bak." in n]), 2)
        rc, _, _ = self.run_setup("install-shim", "--dir", target, "--check", path=target + ":/usr/bin:/bin")
        self.assertEqual(rc, 0)
        with open(os.path.join(target, "clash-killswitch"), "a") as fh:
            fh.write("# changed\n")
        rc, out, _ = self.run_setup("install-shim", "--dir", target, "--check", path=target + ":/usr/bin:/bin")
        self.assertEqual(rc, 1)
        self.assertIn("clash-killswitch", out)
        # PATH 里第一个 claude 不是 DIR 里的：同样判不合格
        self.run_setup("install-shim", "--dir", target)
        rc, out, _ = self.run_setup("install-shim", "--dir", target, "--check", path="/usr/bin:/bin")
        self.assertEqual(rc, 1)

    def test_programs_option(self):
        target = os.path.join(self.tmp, "bin")
        rc, _, _ = self.run_setup("install-shim", "--dir", target, "--programs", "claude")
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(os.path.join(target, "claude")))
        self.assertFalse(os.path.exists(os.path.join(target, "codex")))
        rc, _, err = self.run_setup("install-shim", "--dir", target, "--programs", "claude,gemini")
        self.assertEqual(rc, 2)
        self.assertIn("gemini", err)
        # 只装了 claude 时，--check 只核 claude，不因 codex 不在而判失败
        rc, _, _ = self.run_setup("install-shim", "--dir", target, "--programs", "claude", "--check",
                                  path=target + ":/usr/bin:/bin")
        self.assertEqual(rc, 0)

    def test_check_flags_legacy_dir(self):
        target = os.path.join(self.tmp, "bin")
        legacy = os.path.join(self.tmp, "legacy")
        os.makedirs(legacy)
        self.run_setup("install-shim", "--dir", target)
        with mock.patch.object(setup_cmd, "LEGACY_SHIM_DIR", legacy):
            rc, out, _ = self.run_setup("install-shim", "--dir", target, "--check",
                                        path=target + ":" + legacy + ":/usr/bin:/bin")
            self.assertEqual(rc, 1)
            self.assertIn(legacy, out)
            rc, _, _ = self.run_setup("install-shim", "--dir", target, "--check", path=target + ":/usr/bin:/bin")
            self.assertEqual(rc, 0)

    def test_killswitch_files(self):
        out_dir = os.path.join(self.tmp, "ks")
        rc, out, _ = self.run_setup("killswitch-files", "--out", out_dir)
        self.assertEqual(rc, 0)
        for name in setup_cmd.KILLSWITCH_FILES:
            dest = os.path.join(out_dir, name)
            self.assertIn(setup_cmd.sha256(dest), out)
            self.assertEqual(setup_cmd.sha256(dest), setup_cmd.sha256(os.path.join(PKG, "data", "killswitch", name)))
        self.assertIn("install-root.sh", out)

    def steps(self, lang, user="alice"):
        """打印的步骤 → [[第 1 步的命令行…], …]：缩进 5 格的是命令，“N. ”开头的是说明。"""
        entry = mock.Mock(pw_name=user)
        with mock.patch.object(setup_cmd, "LANG", lang), mock.patch.object(setup_cmd.pwd, "getpwuid", return_value=entry), \
                mock.patch.dict(os.environ, {"AGENT_NET_GUARD_LANG": lang}):
            rc, out, _ = self.run_setup("killswitch-files", "--out", os.path.join(self.tmp, "k s"))
        self.assertEqual(rc, 0)
        groups = []
        for ln in out.splitlines():
            if re.match(r"\d+\. ", ln):
                groups.append([])
            elif ln.startswith("     "):
                groups[-1].append(ln[5:])
        return groups

    def test_killswitch_steps(self):
        en, zh = self.steps("en"), self.steps("zh")
        self.assertEqual(en, zh)                          # 中英两份命令一致
        self.assertEqual(len(en), 9)
        # 会换 shell 或等键盘输入的命令独占一步，后面没有会被吃掉的行
        root = "/usr/bin/sudo " + setup_cmd.ROOT_CMD
        for alone in ("/bin/zsh -f", "/usr/bin/sudo -v", root + " reload"):
            self.assertIn([alone], en)
        flat = [ln for g in en for ln in g]
        self.assertLess(flat.index("/usr/bin/sudo /bin/mkdir -p -m 755 /usr/local/libexec"),
                        flat.index("/usr/bin/sudo /bin/mkdir -m 755 $STG"))
        self.assertIn(root + " config set-clash-user alice", flat)
        for ln in flat:
            self.assertNotIn("#", ln)                     # zsh -f 交互模式不认注释
            self.assertNotRegex(ln, r"<[^>]*>")           # 没有要自己替换的占位符
        shell = "/bin/zsh" if os.path.exists("/bin/zsh") else "/bin/sh"
        r = subprocess.run([shell, "-n"], input="\n".join(flat).encode(), stderr=subprocess.PIPE)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_killswitch_steps_quote_user(self):
        flat = [ln for g in self.steps("en", "a b;c") for ln in g]
        self.assertIn("/usr/bin/sudo " + setup_cmd.ROOT_CMD + " config set-clash-user 'a b;c'", flat)


class P6ProgramList(TmpCase):
    """受守护程序名单（方案 feature-program-table.md §8 第 1～4 条）。"""

    def run_setup(self, *args, path=None):
        env = {"PATH": path} if path is not None else {}
        with mock.patch.dict(os.environ, env):
            return capture(setup_cmd.main, list(args))

    def user_file(self, text):
        os.makedirs(os.path.dirname(self.programs_path), exist_ok=True)
        with open(self.programs_path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_default_list(self):
        progs, skipped = guard.parse_programs(os.path.join(PKG, "data", "programs.default"))
        self.assertEqual(list(progs.items()), [("claude", "claude --resume"), ("codex", "codex resume --last"),
                                               ("agy", "agy -c")])
        self.assertEqual(skipped, [])

    def test_user_file_wins(self):
        self.user_file("# c\n\nfoo foo --resume\nbar\n")
        progs, skipped, source, used = guard.load_programs()
        self.assertEqual((progs, source, used), ({"foo": "foo --resume", "bar": "bar"}, "user", self.programs_path))

    def test_skipped_lines(self):
        long_resume = "x " * guard.RESUME_MAX_LEN
        self.user_file("bad*name\n../x\nAgent-Net-Guard\nClaude\nagent-net-guard\nprograms.default\nroute\nps\n"
                       "ok\nok again\nclaude.bak.1\nesc \x1b[2J\nlong " + long_resume + "\n")
        progs, skipped, source, _ = guard.load_programs()
        self.assertEqual(source, "user")
        self.assertEqual(progs, {"ok": "ok"})
        reasons = dict(skipped)
        self.assertEqual([reasons[n] for n in (1, 2, 3, 4)], ["bad_name"] * 4)
        self.assertEqual([reasons[n] for n in (5, 6, 7, 8)], ["reserved"] * 4)
        self.assertEqual(reasons[10], "duplicate")
        self.assertEqual(reasons[11], "reserved")    # 会撞上 install-shim 的备份文件名
        self.assertEqual(reasons[12], "bad_resume")
        self.assertEqual(reasons[13], "bad_resume")

    def test_fallback_to_default(self):
        cases = {"missing": None, "not utf-8": b"\xff\xfe claude\n", "only invalid": b"Bad\n# x\n"}
        for label, data in cases.items():
            with self.subTest(label):
                if os.path.lexists(self.programs_path):
                    os.unlink(self.programs_path)
                if data is not None:
                    os.makedirs(os.path.dirname(self.programs_path), exist_ok=True)
                    with open(self.programs_path, "wb") as fh:
                        fh.write(data)
                progs, _, source, used = guard.load_programs()
                self.assertEqual(source, "default")
                self.assertIn("agy", progs)
                self.assertTrue(used.endswith("programs.default"))
        os.unlink(self.programs_path)
        os.makedirs(self.programs_path)   # 目录
        self.assertEqual(guard.load_programs()[2], "default")

    def test_fifo_does_not_block(self):
        os.makedirs(os.path.dirname(self.programs_path), exist_ok=True)
        os.mkfifo(self.programs_path)
        import time as _time
        start = _time.monotonic()
        self.assertEqual(guard.load_programs()[2], "default")
        self.assertLess(_time.monotonic() - start, 1.0)

    def test_none_and_never_raises(self):
        with mock.patch.object(guard, "default_programs_paths", lambda: [os.path.join(self.tmp, "nope")]):
            self.assertEqual(guard.load_programs(), ({}, [], "none", None))
        for target in ("open", "fstat"):
            with self.subTest(target), mock.patch.object(guard.os, target, side_effect=RuntimeError("boom")):
                self.assertEqual(guard.load_programs(os.path.join(PKG, "data", "programs.default"))[2], "none")

    def test_check_refuses_unknown(self):
        log = os.path.join(self.tmp, "g.log")
        with mock.patch.object(guard, "LOG_PATH", log), \
                mock.patch.object(guard, "cmd_check", side_effect=AssertionError("must not reach")):
            rc, _, err = capture(guard.main, ["check", "--prog", "nosuch"])
        self.assertEqual(rc, 2)
        self.assertIn("nosuch is not a guarded program", err)
        self.assertIn("using the default list", err)    # 用户名单不存在 → 退回默认名单并提示
        with open(log, encoding="utf-8") as fh:
            line = fh.read()
        self.assertIn("event=refuse", line)
        self.assertIn("prog=nosuch", line)
        self.assertIn("unknown_prog", line)
        # 手工传的怪名字不能在日志里伪造出新的一行
        with mock.patch.object(guard, "LOG_PATH", log):
            self.assertEqual(capture(guard.main, ["check", "--prog", "x\nevent=fake"])[0], 2)
        with open(log, encoding="utf-8") as fh:
            self.assertFalse(any(l.startswith("event=fake") for l in fh.read().splitlines()))

    def test_check_known_and_without_prog(self):
        with mock.patch.object(guard, "cmd_check", return_value=0) as cc:
            self.assertEqual(capture(guard.main, ["check", "--prog", "agy"])[0], 0)
            self.assertEqual(cc.call_count, 1)
        guard._programs_cache = None
        with mock.patch.object(guard, "cmd_check", return_value=0) as cc, \
                mock.patch.object(guard, "load_programs", side_effect=AssertionError("must not read")):
            self.assertEqual(capture(guard.main, ["check"])[0], 0)
            self.assertEqual(cc.call_count, 1)

    def test_watch_ignores_list(self):
        self.user_file("foo\n")
        with mock.patch.object(guard, "cmd_watch", return_value=0) as cw:
            rc, _, _ = capture(guard.main, ["watch", "--prog", "nosuch", "--root", "999999"])
        self.assertEqual(rc, 0)
        self.assertEqual(cw.call_count, 1)

    def test_resume_text(self):
        with mock.patch.object(guard, "PROG", "agy"):
            self.assertIn("agy -c", guard.msg("killed_session", "en", conn="x"))
        with mock.patch.object(guard, "PROG", ""):
            self.assertIn("the program was not started", guard.msg("refuse_head", "en"))
            self.assertIn("已拒绝启动 程序", guard.msg("refuse_head", "zh"))

    def test_install_creates_and_keeps_user_file(self):
        target = os.path.join(self.tmp, "bin")
        rc, out, _ = self.run_setup("install-shim", "--dir", target)
        self.assertEqual(rc, 0)
        self.assertIn("created the program list", out)
        self.assertEqual(setup_cmd.sha256(self.programs_path),
                         setup_cmd.sha256(os.path.join(PKG, "data", "programs.default")))
        for name in ("claude", "codex", "agy", "agent-net-guard", "clash-killswitch", "programs.default"):
            self.assertTrue(os.path.isfile(os.path.join(target, name)), name)
        # 已存在不覆盖；只装名单里的
        self.user_file("claude\nfoo\nagent-net-guard\nroute\n")
        target2 = os.path.join(self.tmp, "bin2")
        rc, out, err = self.run_setup("install-shim", "--dir", target2)
        self.assertEqual(rc, 0)
        self.assertNotIn("created the program list", out)
        with open(self.programs_path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "claude\nfoo\nagent-net-guard\nroute\n")
        self.assertEqual(sorted(n for n in os.listdir(target2)),
                         ["agent-net-guard", "clash-killswitch", "claude", "foo", "programs.default"])
        self.assertEqual(setup_cmd.sha256(os.path.join(target2, "agent-net-guard")),
                         setup_cmd.sha256(os.path.join(PKG, "guard.py")))
        self.assertIn("line 3 ignored", err)
        self.assertIn("line 4 ignored", err)
        rc, _, err = self.run_setup("install-shim", "--dir", target2, "--programs", "nosuch")
        self.assertEqual(rc, 2)
        self.assertIn("claude, foo", err)

    def test_check_needs_user_file(self):
        target = os.path.join(self.tmp, "bin")
        self.run_setup("install-shim", "--dir", target)
        rc, _, _ = self.run_setup("install-shim", "--dir", target, "--check", path=target + ":/usr/bin:/bin")
        self.assertEqual(rc, 0)
        os.unlink(self.programs_path)
        rc, out, _ = self.run_setup("install-shim", "--dir", target, "--check", path=target + ":/usr/bin:/bin")
        self.assertEqual(rc, 1)
        self.assertIn("missing; run agent-net-guard-setup install-shim", out)
        self.assertFalse(os.path.lexists(self.programs_path))   # --check 不生成


@unittest.skipUnless(os.path.exists(SYS_PY), "没有 /usr/bin/python3")
class P6bStandaloneCopies(TmpCase):
    def test_copies_run_without_package(self):
        target = os.path.join(self.tmp, "bin")
        capture(setup_cmd.main, ["install-shim", "--dir", target])
        env = {"PATH": "/usr/bin:/bin", "HOME": self.tmp, "AGENT_NET_GUARD_LANG": "en",
               "AGENT_NET_GUARD_SOCK": os.path.join(self.tmp, "missing.sock")}
        cwd = self.tmp   # 不在仓库里运行，确保 import 不到包
        r = subprocess.run([SYS_PY, os.path.join(target, "agent-net-guard"), "-h"], env=env, cwd=cwd,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run([SYS_PY, os.path.join(target, "agent-net-guard"), "check"], env=env, cwd=cwd,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot reach the Clash controller", r.stderr.decode())
        # DIR 里的副本 + 没有用户名单：退回 DIR 里的 programs.default（来源不是 none），照常往下检查
        env_list = dict(env, AGENT_NET_GUARD_PROGRAMS=os.path.join(self.tmp, "no-such-dir", "programs"))
        r = subprocess.run([SYS_PY, os.path.join(target, "agent-net-guard"), "check", "--prog", "claude"],
                           env=env_list, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("using the default list " + os.path.join(target, "programs.default"), r.stderr.decode())
        self.assertIn("cannot reach the Clash controller", r.stderr.decode())
        os.unlink(os.path.join(target, "programs.default"))
        r = subprocess.run([SYS_PY, os.path.join(target, "agent-net-guard"), "check", "--prog", "claude"],
                           env=env_list, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("claude is not a guarded program", r.stderr.decode())
        r = subprocess.run([SYS_PY, os.path.join(target, "clash-killswitch"), "-h"], env=env, cwd=cwd,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(r.returncode, 0, r.stderr)
        if not os.path.exists(ckst.STATUS_PATH):
            r = subprocess.run([SYS_PY, os.path.join(target, "clash-killswitch"), "status"], env=env, cwd=cwd,
                               stdout=subprocess.PIPE)
            self.assertEqual(r.returncode, 0)
            self.assertIn("not installed", r.stdout.decode())

    def test_killswitch_help_lists_root_commands(self):
        # 0.4.0 新加的 root 命令要在免 sudo 的帮助里看得到，且确实是 root 程序认的命令
        root_usage = ks.MSGS["usage"][0]
        for text in ckst.MSGS["usage"]:
            for cmd in ("config note IP", "config dns-guard on", "config dns-guard off", "rollback", "{cmd} -h"):
                self.assertIn(cmd, text)
        for cmd in ("config note IP", "config dns-guard on", "config dns-guard off", "rollback"):
            self.assertIn(cmd, root_usage)

    def test_status_hint_one_command_per_line(self):
        # 状态末尾的命令提示每条一行、行内只有一条 sudo 命令，方便整行拷贝
        for text in ckst.MSGS["line_hint"]:
            lines = text.format(cmd="/x/killswitch-root").split("\n")
            self.assertEqual(len(lines), 3)
            for line, sub in zip(lines, ("on", "off", "reload")):
                self.assertEqual(line.count("sudo "), 1)
                self.assertTrue(line.endswith("sudo /x/killswitch-root " + sub), line)

    def test_no_package_imports(self):
        for name in ("guard.py", "killswitch_status.py"):
            tree = ast.parse(open(os.path.join(PKG, name), encoding="utf-8").read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    self.assertFalse(any(a.name.startswith("agent_net_guard") for a in node.names), name)
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(node.level or (node.module or "").startswith("agent_net_guard"), name)

    def test_versions_match(self):
        from agent_net_guard import __version__
        self.assertEqual(guard.__version__, __version__)
        self.assertEqual(ckst.__version__, __version__)


# ———————————————————————— P10 文字表 / P11 语言选择 ————————————————————————

def fields(text):
    return {f for _, f, _, _ in string.Formatter().parse(text) if f}


class P10MessageTables(unittest.TestCase):
    def test_pairs_and_placeholders(self):
        for fname, mod in MODULES.items():
            for key, pair in mod.MSGS.items():
                self.assertIsInstance(pair, tuple, (fname, key))
                self.assertEqual(len(pair), 2, (fname, key))
                self.assertEqual(fields(pair[0]), fields(pair[1]), (fname, key))
                self.assertFalse(CJK.search(pair[0]), "英文句里有中文：{} {}".format(fname, key))
                kw = {f: "x" for f in fields(pair[0])}
                for lang_text in pair:
                    lang_text.format(**kw)

    def test_shared_ks_codes_consistent(self):
        # 三处都翻译状态文件里的 ks.* 代码，条目要一致
        for key in [k for k in ckst.MSGS if k.startswith("ks.")]:
            self.assertEqual(ckst.MSGS[key][1].strip(), ks.MSGS[key][1].strip(), key)
            self.assertIn(key, guard.MSGS, key)
        # 上面从 killswitch_status 一侧查，那份漏加时查不出来，新代码单独核三份
        for mod in (ks, ckst, guard):
            self.assertEqual(len([t for t in mod.MSGS["ks.lan_rules_outdated"] if t]), 2)


class P11Language(TmpCase):
    def test_guard_and_status_resolve(self):
        lang_file = self.write("lang", "zh\n")
        for mod in (guard, ckst, setup_cmd):
            with mock.patch.object(mod, "LANG_FILE", lang_file):
                with mock.patch.dict(os.environ, {"AGENT_NET_GUARD_LANG": ""}):
                    got = mod.resolve_lang()
                    self.assertEqual(got[0] if isinstance(got, tuple) else got, "zh")
                with mock.patch.dict(os.environ, {"AGENT_NET_GUARD_LANG": "en"}):
                    got = mod.resolve_lang()
                    self.assertEqual(got[0] if isinstance(got, tuple) else got, "en")   # 环境变量优先
                with mock.patch.dict(os.environ, {"AGENT_NET_GUARD_LANG": "fr"}):
                    got = mod.resolve_lang()
                    self.assertEqual(got[0] if isinstance(got, tuple) else got, "en")   # 非法取值按英文
            with mock.patch.object(mod, "LANG_FILE", os.path.join(self.tmp, "none")), \
                    mock.patch.dict(os.environ, {"AGENT_NET_GUARD_LANG": ""}):
                got = mod.resolve_lang()
                self.assertEqual(got[0] if isinstance(got, tuple) else got, "en")       # 缺省英文

    def test_setup_lang_writes_file(self):
        lang_file = os.path.join(self.tmp, "cfg", "lang")
        with mock.patch.object(setup_cmd, "LANG_FILE", lang_file), \
                mock.patch.dict(os.environ, {"AGENT_NET_GUARD_LANG": ""}):
            rc, _, _ = capture(setup_cmd.main, ["lang", "zh"])
            self.assertEqual(rc, 0)
            self.assertEqual(open(lang_file).read(), "zh\n")
            self.assertEqual([n for n in os.listdir(os.path.dirname(lang_file)) if ".tmp." in n], [])
            rc, out, _ = capture(setup_cmd.main, ["lang"])
            self.assertIn("zh", out)
        setup_cmd.LANG = "en"

    def test_wrapper_reads_lang(self):
        # 包装脚本只认 zh：找不到真正的 claude 时的提示按语言输出
        for value, want in (("zh", "找不到真正的 claude"), ("fr", "cannot find the real claude")):
            os.makedirs(os.path.join(self.tmp, ".config", "agent-net-guard"), exist_ok=True)
            with open(os.path.join(self.tmp, ".config", "agent-net-guard", "lang"), "w") as fh:
                fh.write(value + "\n")
            empty = os.path.join(self.tmp, "empty")
            os.makedirs(empty, exist_ok=True)
            wrapper = os.path.join(self.tmp, "wbin", "claude")
            os.makedirs(os.path.dirname(wrapper), exist_ok=True)
            shutil.copy(os.path.join(PKG, "data", "agent-shim"), wrapper)
            r = subprocess.run(["/bin/sh", wrapper],
                               env={"PATH": empty, "HOME": self.tmp}, stderr=subprocess.PIPE)
            self.assertEqual(r.returncode, 127)
            self.assertIn(want, r.stderr.decode())


# ———————————————————————— P12 存储代码的显示与兼容 ————————————————————————

def run_status_cmd(cmd, content, lang):
    d = tempfile.mkdtemp()
    try:
        path = os.path.join(d, "status")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(content, fh, ensure_ascii=False)
        with mock.patch.object(ckst, "STATUS_PATH", path), mock.patch.object(ckst, "LANG", lang):
            rc, out, err = capture(ckst.main, [cmd])
        return out + err
    finally:
        shutil.rmtree(d)


class P12Display(TmpCase):
    STATE = {"intent": "on", "result": "broken", "reason": "rule_count_mismatch,probe_not_counted",
             "reason_detail": "anchor rules 3, expected 12", "unlisted_error": "timeout", "checked_at": 0,
             "allow": [{"ip": "198.51.100.87", "source": {"kind": "node", "note": ""}},
                       {"ip": "203.0.113.4", "source": {"kind": "extra", "note": "VPN-A"}},
                       {"ip": "192.0.2.221", "source": "额外名单：旧格式"}]}

    def test_status_and_list_both_languages(self):
        en = run_status_cmd("status", self.STATE, "en")
        self.assertIn("anchor rule count does not match; the probe packet was not counted", en)
        self.assertIn("(anchor rules 3, expected 12)", en)
        self.assertIn("read timed out", en)
        zh = run_status_cmd("status", self.STATE, "zh")
        self.assertIn("锚点规则条数与期望不符；探针包未被锚点规则计数", zh)
        self.assertIn("读取超时", zh)
        en = run_status_cmd("list", self.STATE, "en")
        self.assertIn("Clash node", en)
        self.assertIn("extra list: VPN-A", en)
        self.assertIn("额外名单：旧格式", en)    # 旧格式原样显示
        zh = run_status_cmd("list", self.STATE, "zh")
        self.assertIn("节点：", zh)
        self.assertIn("额外名单：VPN-A", zh)

    def test_old_format_reason_shown_as_is(self):
        out = run_status_cmd("status", dict(self.STATE, reason="pf 未启用", reason_detail=""), "en")
        self.assertIn("pf 未启用", out)

    def test_guard_alert_log_english_display_lang(self):
        path = self.write("ks.status", json.dumps({"intent": "on", "result": "broken", "reason": "pf_disabled",
                                                    "reason_detail": "table 1, list 2", "checked_at": 0}))
        alert, _, kind = guard.read_killswitch_alert(path, 0, 0)
        self.assertEqual(kind, "broken")
        self.assertEqual(str(alert), "rules not in effect: pf is disabled (table 1, list 2)")   # 日志
        self.assertEqual(alert.text("zh"), "规则失效：pf 未启用（table 1, list 2）")             # 中文通知
        path = self.write("ks2.status", json.dumps({"intent": "on", "result": "ok", "unlisted_error": "invalid",
                                                     "checked_at": __import__("time").time()}))
        alert, _, kind = guard.read_killswitch_alert(path, __import__("time").time(), 0)
        self.assertEqual(kind, "notice")
        self.assertIn("has entries reload cannot accept", str(alert))
        self.assertFalse(CJK.search(str(alert)))
        self.assertIn("有 reload 无法接受的项", alert.text("zh"))


class P12ReloadSourcesOnly(KsConfigCase):
    YAML = "proxies:\n  - name: a\n    server: 198.51.100.87\ntun:\n  device: utun9\n  route-exclude-address: []\n"

    def setUp(self):
        super().setUp()
        self.saved2 = {k: getattr(ks, k) for k in ("ALLOW_PATH", "EXTRA_PATH", "read_clash_text", "clash_settings",
                                                     "_load_rules", "validate_host_ip")}
        ks.ALLOW_PATH = os.path.join(self.tmp, "allow.json")
        ks.EXTRA_PATH = os.path.join(self.tmp, "allow-extra.conf")
        ks.read_clash_text = lambda: self.YAML
        ks.clash_settings = lambda: ("/x", 0, "alice")

        def no_reload(_):
            raise AssertionError("规则不应重装")
        ks._load_rules = no_reload
        # 文档网段在标准库里不算公网：测试里放宽成“合法 IPv4 即可”
        ks.validate_host_ip = lambda raw, what: str(ks.ipaddress.IPv4Address(raw.strip().strip("'\"")))

    def tearDown(self):
        for k, v in self.saved2.items():
            setattr(ks, k, v)
        super().tearDown()

    def test_old_sources_rewritten_without_prompt(self):
        with open(ks.ALLOW_PATH, "w") as fh:
            json.dump({"ips": ["198.51.100.87"], "device": "utun9", "sources": {"198.51.100.87": "节点"}}, fh)
        with mock.patch("builtins.input", side_effect=AssertionError("不应询问 yes")):
            rc, out, _ = capture(ks.cmd_reload)
        self.assertEqual(rc, 0)
        self.assertIn("Only the source notes changed", out)
        data = json.load(open(ks.ALLOW_PATH))
        self.assertEqual(data["sources"], {"198.51.100.87": {"kind": "node", "note": ""}})
        rc, out, _ = capture(ks.cmd_reload)   # 再来一次：完全没变化
        self.assertIn("has not changed", out)


# ———————————————————————— P14 没有漏翻译 / P15 取文字出错 ————————————————————————

def cjk_strings_outside_msgs(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body \
                and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
            skip.add(id(node.body[0].value))
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "MSGS" for t in node.targets):
            skip.update(id(x) for x in ast.walk(node.value))
    return [(n.lineno, n.value[:40]) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and CJK.search(n.value) and id(n) not in skip]


class P14NoMissedTranslation(unittest.TestCase):
    def test_python_sources(self):
        for name, path in SOURCES.items():
            self.assertEqual(cjk_strings_outside_msgs(path), [], name)

    def test_wrapper_cjk_only_in_zh_branch(self):
        lines = open(os.path.join(PKG, "data", "agent-shim"), encoding="utf-8").read().splitlines()
        for i, line in enumerate(lines):
            code = re.sub(r"\s+#.*$", "", line)   # 行尾注释不查
            if CJK.search(code) and not line.lstrip().startswith("#"):
                self.assertIn('if [ "$lang" = zh ]', lines[i - 1], "第 {} 行".format(i + 1))

    def test_install_root_pairs(self):
        lines = open(os.path.join(PKG, "data", "killswitch", "install-root.sh"), encoding="utf-8").read().splitlines()
        for i, line in enumerate(lines):
            if not CJK.search(line) or line.lstrip().startswith("#"):
                continue
            if "die " in line:
                self.assertRegex(line, r'die "[^"一-鿿]*" "[^"]*"', "第 {} 行".format(i + 1))
            elif "/bin/echo" in line and " / " not in line:
                self.assertIn("/bin/echo", lines[i - 1], "第 {} 行".format(i + 1))
                self.assertFalse(CJK.search(lines[i - 1]), "第 {} 行前一行应是英文".format(i + 1))

    def test_english_outputs(self):
        for args in (["-h"],):
            rc, out, err = capture(ckst.main, args)
            self.assertFalse(CJK.search(out + err))
        for cmd in ("status", "list"):
            out = run_status_cmd(cmd, P12Display.STATE.__class__(P12Display.STATE, allow=[
                {"ip": "198.51.100.87", "source": {"kind": "node", "note": ""}}]), "en")
            self.assertFalse(CJK.search(out), out)
        with mock.patch.object(setup_cmd, "LANG", "en"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                setup_cmd.main(["-h"])
            self.assertFalse(CJK.search(out.getvalue()))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            guard.main(["-h"])
        self.assertFalse(CJK.search(out.getvalue()))
        with mock.patch.object(ks, "config_lang", return_value="en"):
            rc, out, err = capture(ks.main, ["-h"])
        self.assertEqual(rc, 0)
        self.assertFalse(CJK.search(out))
        os.environ.update({k: v for k, v in SAVED_ENV.items()})   # ks.main 会清空环境，这里恢复


SAVED_ENV = dict(os.environ)


class P15BrokenText(TmpCase):
    def test_check_still_refuses(self):
        args = mock.Mock(sock=os.path.join(self.tmp, "missing.sock"), probe_ip="1.1.1.1")
        bad = {"refuse_head": ("{nope}", "{nope}"), "ctl_unreachable": ("{x", "{x"), "refuse_hint": ("}", "}")}
        with mock.patch.dict(guard.MSGS, bad), mock.patch.object(guard, "LOG_PATH", os.path.join(self.tmp, "g.log")):
            rc, _, err = capture(guard.cmd_check, args)
        self.assertEqual(rc, guard.EXIT_VIOLATION)
        self.assertTrue(err)

    def test_msg_never_raises(self):
        for mod in (guard, ckst, setup_cmd):
            with mock.patch.dict(mod.MSGS, {"k": ("{a} {b", "{a")}):
                self.assertIsInstance(mod.msg("k", a=1), str)
                self.assertIsInstance(mod.msg("missing-key", a=1), str)
        with mock.patch.dict(ks.MSGS, {"k": ("{a} {b", "{a")}):
            self.assertIsInstance(ks.msg("k", a=1), str)
        m = guard.Msg("paused", reasons=guard.Msg("nope-code"))
        self.assertIsInstance(m.text("zh"), str)
        self.assertIsInstance(m.key(), str)


# ———————————————————— P2 / P15 看门狗主循环：设置文件日志只记一次、文字表坏了也不崩 ————————————————————


class WatchLoop(TmpCase):
    """把 cmd_watch 依赖的外部调用全部换成替身，跑若干轮完整检查后让父进程“变化”使循环退出。"""

    def run_watch(self, rounds, status_reasons, msgs=None, tree=None, violations=None, signals=None):
        root = 424242
        log = os.path.join(self.tmp, "g.log")
        ppids = [root] * rounds + [1]
        sent = []

        def fake_status(*_a, **_k):
            st = guard.Status()
            st.reasons = list(status_reasons)
            return st

        notifier = mock.Mock()
        notifier.send.side_effect = lambda text: sent.append(text)
        patches = [
            mock.patch.object(guard, "LOG_PATH", log),
            mock.patch.object(guard.os, "getppid", side_effect=lambda: ppids.pop(0) if len(ppids) > 1 else 1),
            mock.patch.object(guard.signal, "signal"),
            mock.patch.object(guard, "Notifier", return_value=notifier),
            mock.patch.object(guard, "EventWaiter", side_effect=OSError("no route socket in tests")),
            mock.patch.object(guard, "find_mihomo_pid", return_value=None),
            (mock.patch.object(guard, "process_tree", side_effect=tree) if callable(tree) else
             mock.patch.object(guard, "process_tree", return_value=tree or guard.ProcTree([], set(), {}))),
            mock.patch.object(guard, "signal_all",
                              side_effect=(lambda pids, sig: signals.append((sorted(pids), sig))) if signals is not None
                              else None),
            mock.patch.object(guard, "load_own_servers", return_value=(frozenset(), "missing")),
            mock.patch.object(guard, "check_status", side_effect=fake_status),
            mock.patch.object(guard, "find_violations", return_value=violations or ([], [], [])),
            mock.patch.object(guard, "read_killswitch_alert", return_value=(None, {}, None)),
            mock.patch.dict(guard.MSGS, msgs or {}),
        ]
        args = mock.Mock(root=root, interval=0.001, sock="unused", probe_ip="1.1.1.1", config="unused")
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            rc = guard.cmd_watch(args)
        with open(log, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        return rc, lines, sent

    def test_own_servers_state_logged_once(self):
        rc, lines, _ = self.run_watch(5, [])
        self.assertEqual(rc, guard.EXIT_OK)
        self.assertEqual(sum("own_servers_config" in l for l in lines), 1, lines)
        self.assertTrue(any("watch_stop" in l for l in lines))

    def codex_kill(self, direct_pid):
        # codex 形态：包装 100 → HUD node 201 → codex.js node 202 → 原生 203（有连接）→ 工具 204
        tree = guard.ProcTree([201, 202, 203, 204], {201}, {100: [201], 201: [202], 202: [203], 203: [204]})
        sockets = [(203, "127.0.0.1", 50000, "127.0.0.1", 7897),
                   (direct_pid, "192.0.2.5", 50001, "203.0.113.9", 443)]
        violations = ([(direct_pid, "PID {} direct".format(direct_pid))], [], sockets)
        signals = []
        rc, lines, _ = self.run_watch(2, [], tree=tree, violations=violations, signals=signals)
        self.assertEqual(rc, guard.EXIT_OK)
        return lines, [s for s in signals if s[1] == guard.signal.SIGKILL]

    def test_codex_native_direct_kills_session(self):
        lines, kills = self.codex_kill(203)
        self.assertIn(([201, 202, 203, 204], guard.signal.SIGKILL), kills)
        self.assertTrue(any("event=kill_session" in l and "chain=[201, 202, 203]" in l for l in lines), lines)

    def test_codex_tool_direct_kills_only_tool(self):
        lines, kills = self.codex_kill(204)
        self.assertTrue(kills and all(k == ([204], guard.signal.SIGKILL) for k in kills), kills)
        self.assertTrue(any("event=kill_proc" in l for l in lines), lines)

    def test_pause_stops_tmux_server_first(self):
        # tmux 会把被停的窗格放开，所以必须先停跟随中的 tmux 服务（500），再停窗格里的程序；退出时结束后放开服务
        tree = guard.ProcTree([501, 502], {501}, {500: [501], 501: [502]})

        def fake_tree(root, me, followed=None):
            followed[500] = "/x/codex-hud/tmux/t.sock"
            return tree
        signals = []
        server_args = "tmux -S /x/codex-hud/tmux/t.sock -f /dev/null new-session -d -s h"
        with mock.patch.object(guard, "run_cmd",
                               side_effect=lambda cmd, *a, **k: server_args if cmd[:3] == ["ps", "-o", "args="] else None):
            rc, lines, _ = self.run_watch(2, [guard.Msg("tun_disabled")], signals=signals, tree=fake_tree)
        self.assertEqual(rc, guard.EXIT_OK)
        stops = [s for s in signals if s[1] == guard.signal.SIGSTOP]
        self.assertEqual(stops[0], ([500], guard.signal.SIGSTOP))
        self.assertEqual(stops[1], ([501, 502], guard.signal.SIGSTOP))
        kill = signals.index(([501, 502], guard.signal.SIGKILL))
        self.assertEqual(signals[kill + 1], ([500], guard.signal.SIGCONT))
        # 服务 PID 已被别的进程复用：放开时核对命令行不符，不发 SIGCONT
        signals = []
        with mock.patch.object(guard, "run_cmd", side_effect=lambda cmd, *a, **k: "/usr/bin/other" if cmd[:3] == ["ps", "-o", "args="] else None):
            self.run_watch(2, [guard.Msg("tun_disabled")], signals=signals, tree=fake_tree)
        self.assertNotIn(([500], guard.signal.SIGCONT), signals)
        # ps 本身失败（返回 None）：拿不到命令行也要放开，否则 HUD 会话会一直停着
        signals = []
        with mock.patch.object(guard, "run_cmd", return_value=None):
            self.run_watch(2, [guard.Msg("tun_disabled")], signals=signals, tree=fake_tree)
        kill = signals.index(([501, 502], guard.signal.SIGKILL))
        self.assertEqual(signals[kill + 1], ([500], guard.signal.SIGCONT))

    def test_crash_while_paused_cleans_up(self):
        # 看门狗主循环中途抛异常：仍要结束暂停中的进程树并放开 tmux 服务，不能留下永久停住的进程
        tree = guard.ProcTree([501, 502], {501}, {500: [501], 501: [502]})
        calls = []

        def fake_tree(root, me, followed=None):
            calls.append(1)
            if len(calls) > 1:
                raise RuntimeError("ps broke")
            followed[500] = "/x/codex-hud/tmux/t.sock"
            return tree
        signals = []
        server_args = "tmux -S /x/codex-hud/tmux/t.sock -f /dev/null new-session -d -s h"
        with mock.patch.object(guard, "run_cmd",
                               side_effect=lambda cmd, *a, **k: server_args if cmd[:3] == ["ps", "-o", "args="] else None):
            with self.assertRaises(RuntimeError):
                self.run_watch(4, [guard.Msg("tun_disabled")], signals=signals, tree=fake_tree)
        kill = signals.index(([501, 502], guard.signal.SIGKILL))
        self.assertEqual(signals[kill + 1], ([500], guard.signal.SIGCONT))

    def test_broken_text_does_not_crash_watch(self):
        bad = {"paused": ("{nope}", "{nope}"), "tun_disabled": ("{x", "{x"), "paren": ("}", "}")}
        rc, lines, sent = self.run_watch(4, [guard.Msg("tun_disabled")], bad)
        self.assertEqual(rc, guard.EXIT_OK)
        self.assertTrue(any("event=pause" in l for l in lines), lines)
        self.assertTrue(sent and all(isinstance(t, str) for t in sent))


# ———————————————————————— R3 包装脚本：按名单的各程序、嵌套与 Codex HUD ————————————————————————

FAKE_GUARD = """#!/usr/bin/python3
import os, sys
with open(os.environ["T_RECORD"], "a") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1] == "check":
    # 仿真看门狗：--prog 不在名单（T_KNOWN）里就退出 2
    if sys.argv[3] not in os.environ.get("T_KNOWN", "claude,codex,agy").split(","):
        sys.exit(2)
    sys.exit(0 if os.environ.get("T_COMPLIANT") == "1" else 1)
"""


class R3Wrapper(TmpCase):
    """临时目录：wbin（包装脚本 + 假看门狗）→ hud（假 HUD 包装，指回 wbin/codex）→ real（假 claude / codex）。"""

    def setUp(self):
        super().setUp()
        self.wbin = os.path.realpath(os.path.join(self.tmp, "wbin"))
        os.makedirs(self.wbin)
        for name in ("claude", "codex", "agy", "gemini"):
            shutil.copy(os.path.join(PKG, "data", "agent-shim"), os.path.join(self.wbin, name))
            os.chmod(os.path.join(self.wbin, name), 0o755)
        self.write("wbin/agent-net-guard", FAKE_GUARD, 0o755)
        self.record = os.path.join(self.tmp, "record")
        self.hud_hit = os.path.join(self.tmp, "hud-hit")
        # 假 HUD：仿 ~/.local/bin/codex，先导出 CODEX_HUD_CODEX_BIN（指回包装脚本），再运行它
        self.write("hud/codex", "#!/bin/sh\n# Managed by Codex HUD\nexport CODEX_HUD_CODEX_BIN={w}/codex\n"
                                "echo hit >> {h}\nexec \"$CODEX_HUD_CODEX_BIN\" \"$@\"\n".format(w=self.wbin, h=self.hud_hit),
                   0o755)
        # 假程序退出前等看门狗把调用记下（最多约 3 秒）：包装脚本在程序退出后会立即结束看门狗，
        # 慢机器（CI）上假看门狗还没写记录就被结束，calls 里会缺 watch。只在已起看门狗（变量已设）时等。
        wait = ('if [ -n "${{AGENT_NET_GUARD_ACTIVE:-}}" ]; then i=0; while [ $i -lt 30 ]; do '
                '/usr/bin/grep -q "^watch " "{r}" 2>/dev/null && break; /bin/sleep 0.1; i=$((i+1)); done; fi\n')
        # 设了 T_CALL 时，假程序再经 PATH 调用它（用来造“外层包装 → 程序 → 内层包装”的嵌套）
        call = 'if [ -n "${T_CALL:-}" ]; then "$T_CALL" --inner; fi\n'
        for name, rc in (("claude", 7), ("codex", 9), ("agy", 11), ("gemini", 13)):
            self.write("real/" + name, "#!/bin/sh\necho REAL-{n} \"$@\"\n".format(n=name) + call
                       + wait.format(r=os.path.join(self.tmp, "record")) + "exit {rc}\n".format(rc=rc), 0o755)

    @staticmethod
    def slurp(path):
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def run_wrapper(self, name, compliant=True, extra_env=None, hud=True, script=None):
        path = [self.wbin] + ([os.path.join(self.tmp, "hud")] if hud else []) + [os.path.join(self.tmp, "real"),
                                                                                  "/usr/bin", "/bin"]
        env = {"PATH": ":".join(path), "HOME": self.tmp, "T_RECORD": self.record,
               "T_COMPLIANT": "1" if compliant else "0", "AGENT_NET_GUARD_LANG": "en"}
        env.update(extra_env or {})
        r = subprocess.run(["/bin/sh", script or os.path.join(self.wbin, name), "--x"], env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=20)
        calls = self.slurp(self.record).splitlines() if os.path.exists(self.record) else []
        return r, calls

    def test_claude_compliant(self):
        r, calls = self.run_wrapper("claude", hud=False)
        self.assertEqual(r.returncode, 7)
        self.assertIn(b"REAL-claude --x", r.stdout)
        self.assertEqual(calls[0], "check --prog claude")
        self.assertTrue(calls[1].startswith("watch --prog claude --root "))

    def test_refused(self):
        r, calls = self.run_wrapper("codex", compliant=False)
        self.assertEqual(r.returncode, 75)
        self.assertEqual(calls, ["check --prog codex"])
        self.assertNotIn(b"REAL", r.stdout)

    def test_agy(self):
        r, calls = self.run_wrapper("agy", hud=False)
        self.assertEqual(r.returncode, 11)
        self.assertEqual(calls[0], "check --prog agy")
        self.assertTrue(calls[1].startswith("watch --prog agy --root "))

    def test_other_name(self):
        # 不在名单里的名字：包装脚本不自己拦，交给 check 拒绝（75），真程序不运行
        r, calls = self.run_wrapper("gemini")
        self.assertEqual(r.returncode, 75)
        self.assertEqual(calls, ["check --prog gemini"])
        self.assertNotIn(b"REAL", r.stdout)
        # PATH 里没有同名真程序：在找真程序那步就退出 127，不走 check
        os.unlink(os.path.join(self.tmp, "real", "gemini"))
        os.unlink(self.record)
        r, calls = self.run_wrapper("gemini")
        self.assertEqual(r.returncode, 127)
        self.assertEqual(calls, [])

    def test_nested_other_name(self):
        # 外层 claude 包装 → 真 claude → 内层 agy 包装：内层认出祖先是同一份包装，只检查一次、只起一个看门狗
        r, calls = self.run_wrapper("claude", hud=False, extra_env={"T_CALL": "agy"})
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assertIn(b"REAL-agy --inner", r.stdout)
        self.assertEqual([c.split()[0] for c in calls], ["check", "watch"])
        self.assertTrue(all("--prog claude" in c for c in calls), calls)
        # 反过来，外层是 agy（祖先路径是 wbin/agy，只有按内容认才认得出）
        os.unlink(self.record)
        r, calls = self.run_wrapper("agy", hud=False, extra_env={"T_CALL": "claude"})
        self.assertEqual(r.returncode, 11, r.stderr)
        self.assertIn(b"REAL-claude --inner", r.stdout)
        self.assertEqual([c.split()[0] for c in calls], ["check", "watch"])
        self.assertTrue(all("--prog agy" in c for c in calls), calls)

    def test_ancestor_with_other_content_not_nested(self):
        # 祖先命令行里虽有本目录下的路径，但那个文件内容不同：不算嵌套，内层照常检查
        self.write("wbin/other", "#!/bin/sh\nAGENT_NET_GUARD_ACTIVE=$$ /bin/sh {w}/agy \"$@\"\nexit $?\n".format(
            w=self.wbin), 0o755)
        r, calls = self.run_wrapper("agy", hud=False, script=os.path.join(self.wbin, "other"))
        self.assertEqual(r.returncode, 11, r.stderr)
        self.assertEqual(calls[0], "check --prog agy")

    def test_hud_loop_goes_through_once(self):
        # 包装 → HUD → 包装（嵌套，外层是活着的祖先）→ 跳过 HUD → 真 codex；只检查一次、只起一个看门狗
        r, calls = self.run_wrapper("codex")
        self.assertEqual(r.returncode, 9, r.stderr)
        self.assertIn(b"REAL-codex --x", r.stdout)
        self.assertEqual([c.split()[0] for c in calls], ["check", "watch"])
        self.assertEqual(self.slurp(self.hud_hit).count("hit"), 1)

    def test_stale_active_still_checks(self):
        # 继承来的 AGENT_NET_GUARD_ACTIVE 指向不存在的进程：照常检查，但仍跳过 HUD 包装
        r, calls = self.run_wrapper("codex", extra_env={"AGENT_NET_GUARD_ACTIVE": "99999999"})
        self.assertEqual(r.returncode, 9)
        self.assertEqual(calls[0], "check --prog codex")
        self.assertFalse(os.path.exists(self.hud_hit))
        r, _ = self.run_wrapper("codex", compliant=False, extra_env={"AGENT_NET_GUARD_ACTIVE": str(os.getpid())})
        self.assertEqual(r.returncode, 75)   # 本测试进程是祖先但不是包装脚本：不算嵌套

    def test_depth_limit(self):
        r, calls = self.run_wrapper("claude", extra_env={"AGENT_NET_GUARD_DEPTH": "4"})
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"nested too deeply", r.stderr)
        self.assertEqual(calls, [])

    def test_off_switch(self):
        r, calls = self.run_wrapper("claude", compliant=False, extra_env={"AGENT_NET_GUARD": "off"}, hud=False)
        self.assertEqual(r.returncode, 7)
        self.assertIn(b"AGENT_NET_GUARD=off", r.stderr)
        self.assertEqual(calls, [])


# ———————————————————————— R4 主进程链 ————————————————————————

class R4MainChain(unittest.TestCase):
    def test_claude_shape(self):
        # 包装 → claude（有连接，一个子进程 bash）：只有第一层
        children = {100: [101], 101: [102]}
        ends = set()
        self.assertEqual(guard.main_chain({101}, children, {101}, ends), {101})
        self.assertEqual(ends, {101})

    def test_codex_shape(self):
        # HUD node → codex.js node → 原生 codex（有连接）→ 工具 bash
        children = {201: [202], 202: [203], 203: [204]}
        self.assertEqual(guard.main_chain({201}, children, {203}, set()), {201, 202, 203})

    def test_loopback_only_counts_as_connection(self):
        # 监听端口模式：原生程序只有 127.0.0.1 的连接，同样算有连接，停在第三层（conn_pids 由调用方含回环算出）
        children = {201: [202], 202: [203], 203: [204]}
        self.assertNotIn(204, guard.main_chain({201}, children, {203}, set()))

    def test_ends_remembered(self):
        children = {201: [202], 202: [203], 203: [204]}
        ends = {203}
        self.assertEqual(guard.main_chain({201}, children, set(), ends), {201, 202, 203})

    def test_branching_stops(self):
        children = {201: [202, 205]}
        self.assertEqual(guard.main_chain({201}, children, set(), set()), {201})


# ———————————————————————— R5 HUD 私有 tmux 子树 ————————————————————————

class R5HudTmux(unittest.TestCase):
    SOCK = "/h/u/.codex/codex-hud/tmux/codex-hud-1.sock"

    def table(self, rows):
        return "\n".join("{} {} {}".format(*r) for r in rows) + "\n"

    def base_rows(self, client=True, server_args=None):
        rows = [(10, 1, "/bin/sh /w/codex"),        # 包装脚本 = root
                (11, 10, "node /x/cli.mjs"),
                (99, 10, "/usr/bin/python3 /w/agent-net-guard watch --prog codex --root 10")]   # 看门狗自身
        if client:
            rows.append((12, 11, "tmux -S {} attach -t codex-hud-1".format(self.SOCK)))
        rows += [(50, 1, server_args or "tmux -S {} -f /dev/null new-session -d -s codex-hud-1 node cli.mjs __run-codex"
                  .format(self.SOCK)),
                 (51, 50, "node /x/cli.mjs __run-codex --x"),
                 (52, 51, "node /y/codex.js"),
                 (53, 52, "/y/vendor/codex"),
                 (54, 50, "node /x/render-cli.mjs"),          # 面板
                 (60, 1, "tmux new-session -d -s mine"),        # 用户自己的 tmux
                 (61, 60, "zsh")]
        return rows

    def tree(self, rows, followed):
        with mock.patch.object(guard, "run_cmd", return_value=self.table(rows)):
            return guard.process_tree(10, 99, followed)

    def test_follow_and_scope(self):
        followed = {}
        t = self.tree(self.base_rows(), followed)
        self.assertEqual(followed, {50: self.SOCK})
        self.assertEqual(t.new_servers, [(50, self.SOCK)])
        self.assertEqual(set(t.pids), {11, 12, 51, 52, 53, 54})
        self.assertNotIn(50, t.pids)        # 服务本身不暂停
        self.assertNotIn(61, t.pids)        # 用户自己的 tmux 不管
        self.assertNotIn(99, t.pids)        # 看门狗自身不管
        self.assertEqual(t.tops, {11, 51})  # 面板 54 不是 top

    def test_keep_following_without_client(self):
        followed = {}
        self.tree(self.base_rows(), followed)
        t = self.tree(self.base_rows(client=False), followed)
        self.assertIn(53, t.pids)
        self.assertEqual(t.new_servers, [])

    def test_pid_reuse_drops(self):
        followed = {}
        self.tree(self.base_rows(), followed)
        rows = [r for r in self.base_rows(client=False) if r[0] != 50] + [(50, 1, "/usr/sbin/somethingelse")]
        t = self.tree(rows, followed)
        self.assertEqual(followed, {})
        self.assertNotIn(53, t.pids)

    def test_user_socket_not_followed(self):
        rows = [r for r in self.base_rows(client=False)]
        rows.append((12, 11, "tmux -S /tmp/x.sock attach"))
        rows.append((70, 1, "tmux -S /tmp/x.sock new-session -d"))
        rows.append((71, 70, "zsh"))
        followed = {}
        t = self.tree(rows, followed)
        self.assertEqual(followed, {})
        self.assertNotIn(71, t.pids)

    def test_socket_with_space_skipped(self):
        sock = "/h/a b/.codex/codex-hud/tmux/codex-hud-1.sock"
        rows = self.base_rows(client=False) + [(12, 11, "tmux -S {} attach".format(sock))]
        followed = {}
        t = self.tree(rows, followed)
        self.assertTrue(t.hud_skipped)
        self.assertEqual(followed, {})


# ———————————————————————— P8 隐私扫描：句末地址不能漏 ————————————————————————


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class CheckPublicScan(TmpCase):
    def scan(self, text, env_extra=None):
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(repo)
        with open(os.path.join(repo, "a.md"), "w") as fh:
            fh.write(text)
        env = dict(os.environ, AGENT_NET_GUARD_DENYLIST=os.path.join(self.tmp, "none"), **(env_extra or {}))
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "add", "a.md"], cwd=repo, check=True)
        return subprocess.run(["bash", os.path.join(ROOT, "scripts", "check_public.sh")], cwd=repo, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)

    def test_address_at_end_of_sentence_is_reported(self):
        # 地址分两段拼出来：写成字面量会被本仓库自己的隐私扫描拦下
        addr = "8.8." + "4.4"
        proc = self.scan("ssh to {}.\n".format(addr))
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn(addr, proc.stdout)

    def test_large_text_file_is_scanned(self):
        # 超过管道缓冲的大文件曾被当成二进制跳过；地址放在文件末尾
        addr = "8.8." + "4.4"
        proc = self.scan("filler line 203.0.113.1\n" * 120000 + "ssh to {}\n".format(addr))
        self.assertEqual(proc.returncode, 1, proc.stdout[-500:])
        self.assertIn(addr, proc.stdout)

    def test_tool_failure_is_not_a_pass(self):
        # 扫描中途出错（这里用一个必定失败的 awk）必须判失败，不能读到空结果就报“通过”
        fake = os.path.join(self.tmp, "fakebin")
        os.makedirs(fake)
        with open(os.path.join(fake, "awk"), "w") as fh:
            fh.write("#!/bin/sh\nexit 2\n")
        os.chmod(os.path.join(fake, "awk"), 0o755)
        proc = self.scan("nothing here\n", {"PATH": fake + os.pathsep + os.environ.get("PATH", "")})
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertNotIn("[+]", proc.stdout)

    def test_version_strings_and_doc_addresses_pass(self):
        proc = self.scan("version 1.2.3.4.5\nsee 203.0.113.9.\nbuild 5.6.7.8.9.10.11.12\n")
        self.assertEqual(proc.returncode, 0, proc.stdout)


# ———————————————————————— 放行名单的说明（方案 feature-allow-notes.md §8 第 3、4、5、7 条）————————————————————————

@mock.patch.object(ks, "ipaddress", DOC_IPADDRESS)
class N3ConfigNote(KsConfigCase):
    def seed(self, **extra):
        os.makedirs(ks.CONFIG_DIR, exist_ok=True)
        with open(ks.CONFIG_PATH, "w") as fh:
            json.dump(dict({"own_servers": ["203.0.113.10"], "future_field": 1,
                            "dns_guard": {"enabled": True, "servers": ["203.0.113.53"]}}, **extra), fh)

    def refused(self, code, *args):
        before = open(ks.CONFIG_PATH).read()
        with self.assertRaises(ks.KillswitchError) as ctx:
            ks.cmd_config(list(args))
        self.assertEqual(ctx.exception.code, code, args)
        self.assertEqual(open(ks.CONFIG_PATH).read(), before, args)

    def test_set_replace_delete(self):
        self.seed()
        base = self.config()
        lines = []
        ks.log = lines.append   # tearDown 会还原
        rc, out, _ = capture(ks.cmd_config, ["note", "198.51.100.40", "中转机", "A"])
        self.assertEqual(rc, 0)
        self.assertIn("reload", out)
        self.assertEqual(self.config(), dict(base, notes={"198.51.100.40": "中转机 A"}))   # 其它字段原样
        capture(ks.cmd_config, ["note", "198.51.100.40", "新说明"])
        self.assertEqual(self.config()["notes"], {"198.51.100.40": "新说明"})
        capture(ks.cmd_config, ["note", "198.51.100.40"])
        self.assertEqual(self.config(), dict(base, notes={}))
        self.assertEqual([re.sub(r" before=.* after=.*", "", l) for l in lines],
                         ["config note 198.51.100.40 " + w for w in ("set", "set", "removed")])
        self.refused("note_missing", "note", "198.51.100.40")

    def test_refused_without_writing(self):
        self.seed(notes={"192.0.2.{}".format(i + 1): "x" for i in range(ks.NOTES_MAX)})
        self.refused("own_ip_bad", "note", "10.0.0.0", "x")
        self.refused("own_ip_bad", "note", "example.com", "x")
        self.refused("note_too_long", "note", "192.0.2.1", "长" * (ks.NOTE_MAX_CHARS + 1))
        self.refused("note_unprintable", "note", "192.0.2.1", "a\nb")
        self.refused("config_usage", "note", "192.0.2.1", " ")     # 空变量不能变成删除
        self.refused("config_usage", "note")
        self.refused("notes_too_many", "note", "203.0.113.4", "x")
        self.refused("notes_too_many", "own-server", "add", "203.0.113.4", "x")
        capture(ks.cmd_config, ["note", "192.0.2.1", "满了也能改"])
        self.assertEqual(self.config()["notes"]["192.0.2.1"], "满了也能改")

    def test_own_server_with_note(self):
        self.seed()
        capture(ks.cmd_config, ["own-server", "add", "203.0.113.11", "网站", "服务器"])
        cfg = self.config()
        self.assertEqual(cfg["own_servers"], ["203.0.113.10", "203.0.113.11"])   # 必须仍是纯地址
        self.assertEqual(cfg["notes"], {"203.0.113.11": "网站 服务器"})
        ips, state = guard.load_own_servers(ks.CONFIG_PATH, os.getuid())
        self.assertEqual((state, len(ips)), ("ok", 2))
        capture(ks.cmd_config, ["own-server", "remove", "203.0.113.11"])
        capture(ks.cmd_config, ["own-server", "add", "203.0.113.11"])
        self.assertEqual(self.config()["notes"], {"203.0.113.11": "网站 服务器"})
        self.refused("own_exists", "own-server", "add", "203.0.113.11", "别的说明")
        self.refused("config_usage", "own-server", "add", "203.0.113.12", "203.0.113.13")
        self.refused("config_usage", "own-server", "add", "203.0.113.12", "")
        self.refused("config_usage", "own-server", "remove", "203.0.113.11", "x")

    def test_bad_notes_field(self):
        self.seed(notes=["不是字典"])
        self.assertEqual(ks.config_notes(self.config()), {})
        self.assertEqual(ks.config_notes({"notes": {"203.0.113.4": 1, "203.0.113.5": "x", "203.0.113.6": "\ud800x",
                                                     "203.0.113.7": "a\x1b[2J"}}), {"203.0.113.5": "x"})
        capture(ks.cmd_config, ["note", "203.0.113.4", "x"])
        self.assertEqual(self.config()["notes"], {"203.0.113.4": "x"})


def ascii_stdout():
    return io.TextIOWrapper(io.BytesIO(), encoding="ascii")


class N5ReloadNotes(P12ReloadSourcesOnly):
    YAML = ("proxies:\n  - name: 节点a\n    server: 198.51.100.87\n  - name: b\n    server: 198.51.100.87\n"
            "tun:\n  device: utun9\n  route-exclude-address:\n  - 203.0.113.10\n")
    IPS = ["198.51.100.87", "203.0.113.10"]

    def test_old_sources_rewritten_without_prompt(self):
        """0.3.0 留下的 allow.json（没有 notes）：地址没变就不问 yes、不重装规则，只补上说明。"""
        with open(ks.ALLOW_PATH, "w") as fh:
            json.dump({"ips": self.IPS, "device": "utun9", "sources": {
                "198.51.100.87": {"kind": "node", "note": ""}, "203.0.113.10": {"kind": "clash_direct", "note": ""}}}, fh)
        with mock.patch("builtins.input", side_effect=AssertionError("不应询问 yes")):
            _, out, _ = capture(ks.cmd_reload)
            self.assertIn("Only the source notes changed", out)
            self.assertIn("shared by 2 nodes: 节点a, b", out)
            self.assertRegex(out, r"203\.0\.113\.10 +Clash direct list +no note")
            self.assertIn("has not changed", capture(ks.cmd_reload)[1])
            os.makedirs(ks.CONFIG_DIR)
            with open(ks.CONFIG_PATH, "w") as fh:
                json.dump({"notes": {"203.0.113.10": "web", "198.51.100.87": "relay"}}, fh)
            _, out, _ = capture(ks.cmd_reload)
        self.assertIn("Only the source notes changed", out)
        self.assertIn("relay; shared by 2 nodes: 节点a, b", out)
        data = json.load(open(ks.ALLOW_PATH))
        self.assertEqual(data["ips"], self.IPS)
        self.assertEqual(data["notes"]["203.0.113.10"], {"note": "web", "node_names": "", "node_count": 0})

    def test_new_address_still_asks(self):
        with open(ks.ALLOW_PATH, "w") as fh:
            json.dump({"ips": self.IPS[:1], "device": "utun9", "sources": {}}, fh)
        before = open(ks.ALLOW_PATH).read()
        with mock.patch("builtins.input", return_value="no") as asked:
            rc, out, _ = capture(ks.cmd_reload)
        self.assertEqual((rc, asked.call_count), (1, 1))
        self.assertRegex(out, r"203\.0\.113\.10 .*no note   <- added")
        self.assertEqual(open(ks.ALLOW_PATH).read(), before)

    def test_ascii_terminal(self):
        os.makedirs(ks.CONFIG_DIR)
        with open(ks.CONFIG_PATH, "w") as fh:
            json.dump({"notes": {"203.0.113.10": "网站"}}, fh)
        with contextlib.redirect_stdout(ascii_stdout()):
            ks._plan_reload(None)
            ks.cmd_config(["show"])


class N7ListNotes(TmpCase):
    def entry(self, ip, kind, note="", names="", count=0):
        return {"ip": ip, "source": {"kind": kind, "note": ""}, "note": note, "node_names": names, "node_count": count}

    def listing(self, lang, *entries):
        return run_status_cmd("list", {"intent": "on", "result": "ok", "checked_at": 0, "allow": list(entries)}, lang)

    def test_columns_and_hint(self):
        rows = [self.entry("198.51.100.40", "node", "中转机", "a, b", 2), self.entry("198.51.100.41", "node", names="c", count=1),
                self.entry("203.0.113.10", "clash_direct", "网站"), self.entry("192.0.2.221", "extra")]
        zh = self.listing("zh", *rows)
        self.assertIn("  地址             来源               说明\n", zh)
        self.assertIn("  198.51.100.40    Clash 节点         中转机；2 个节点共用：a, b\n", zh)
        self.assertIn("  198.51.100.41    Clash 节点         节点名：c\n", zh)
        self.assertIn("  203.0.113.10     Clash 直连名单     网站\n", zh)
        self.assertIn("  192.0.2.221      额外名单           无说明\n", zh)
        self.assertIn("config note <地址> <说明>", zh)
        en = self.listing("en", *rows)
        self.assertIn("  198.51.100.40    Clash node         中转机; shared by 2 nodes: a, b\n", en)
        self.assertIn("config note <address> <note>", en)
        self.assertNotIn("config note", self.listing("zh", *rows[:3]))     # 都有说明就不提示

    def test_node_name_cannot_pose_as_note(self):
        names = ks.parse_node_names("proxies:\n  - name: 中转机；网站服务器\n    server: 1.1.1.1\n")["1.1.1.1"]
        self.assertIn("节点名：中转机 网站服务器\n", self.listing("zh", self.entry("1.1.1.1", "node", names=names[0], count=1)))

    def test_not_reloaded_yet(self):
        out = self.listing("zh", {"ip": "198.51.100.40", "source": {"kind": "clash_direct", "note": ""}})
        self.assertNotIn("无说明", out)
        self.assertIn("还没有说明：开关程序升级后运行一次 sudo", out)

    def test_ascii_terminal(self):
        st = {"intent": "on", "result": "ok", "checked_at": 0, "allow": [self.entry("203.0.113.10", "node", "网站", "节点", 1)]}
        with mock.patch.object(ckst, "read_status", return_value=(st, 0)), mock.patch.object(ckst, "LANG", "en"), \
                contextlib.redirect_stdout(ascii_stdout()):
            self.assertEqual(ckst.cmd_list(), 0)

    def test_same_wording_in_both_programs(self):
        for key in [k for k in ks.MSGS if k.startswith(("kind.", "desc."))]:
            self.assertEqual(ks.MSGS[key], ckst.MSGS[key], key)


if __name__ == "__main__":
    unittest.main()
