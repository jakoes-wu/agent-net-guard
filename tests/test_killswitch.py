#!/usr/bin/python3
"""整机断网开关（A）root 程序的纯函数单元测试（方案 docs/feature/feature-killswitch.md §8 U1–U6）。

前置条件：macOS 自带 /usr/bin/python3（3.9）即可；不需要 sudo，不碰 pf、网络、launchd 和任何系统文件。
只加载 src/agent_net_guard/data/killswitch/killswitch-root 模块（它的 main 只在 __main__ 下执行），调用解析 / 合并 / 规则生成等纯函数。
运行：/usr/bin/python3 -m unittest -v tests/test_killswitch.py   （在仓库根目录）
"""

import importlib.machinery
import json
import ipaddress
import importlib.util
import os
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KS_PATH = os.path.join(ROOT, "src", "agent_net_guard", "data", "killswitch", "killswitch-root")
_loader = importlib.machinery.SourceFileLoader("killswitch_root", KS_PATH)
_spec = importlib.util.spec_from_loader("killswitch_root", _loader)
ks = importlib.util.module_from_spec(_spec)
_loader.exec_module(ks)

# 公开仓库只用文档网段（192.0.2.0/24、198.51.100.0/24、203.0.113.0/24）当测试地址，但它们在标准库里不算公网，
# 会被 validate_host_ip 拒绝。这里只在测试进程里给 ks 换一个 ipaddress：文档网段（探针地址 198.51.100.1 除外）
# 视为公网，其余行为与标准库相同。被测程序本身不改。
_DOC_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]


class _DocIPv4(ipaddress.IPv4Address):
    @property
    def is_global(self):
        return any(self in n for n in _DOC_NETS) or ipaddress.IPv4Address.is_global.fget(self)


class _DocIPv6(ipaddress.IPv6Address):
    pass


def _doc_ip_address(value):
    addr = ipaddress.ip_address(value)
    return _DocIPv4(str(addr)) if addr.version == 4 else addr


ks.ipaddress = types.SimpleNamespace(
    IPv4Address=_DocIPv4, IPv6Address=_DocIPv6, ip_address=_doc_ip_address, ip_network=ipaddress.ip_network,
    ip_interface=ipaddress.ip_interface)

# 仿真实 clash-verge.yaml 的结构：proxies 段有与 server 同缩进的 servername 和凭据字段，
# dns 段 fallback-filter 里有 240.0.0.0/4、0.0.0.0/32（不能被读进名单），tun 段在 dns 之后。
SAMPLE_YAML = """\
mixed-port: 7897
mode: global
proxies:
  - name: node-a
    type: vless
    server: 198.51.100.87
    port: 443
    uuid: 00000000-0000-0000-0000-000000000000
    servername: example.com
  - name: node-b
    type: trojan
    server: 198.51.100.40
    password: placeholder
    servername: 1.1.1.1
dns:
  enable: true
  fallback-filter:
    geoip: true
    ipcidr:
      - 240.0.0.0/4
      - 0.0.0.0/32
tun:
  enable: true
  device: utun1024
  route-exclude-address:
  - 192.0.2.136/32
  - 192.0.2.90/32
  - 198.51.100.40/32
  - 192.0.2.169/32
  - 192.0.2.221/32
  dns-hijack:
    - any:53
rules:
  - MATCH,DIRECT
"""


def entry(ip, enabled=True, note=""):
    return {"ip": ip, "enabled": enabled, "note": note, "line": 0}


class U1ParseClash(unittest.TestCase):
    def test_sample(self):
        servers, excludes, device = ks.parse_clash_yaml(SAMPLE_YAML)
        self.assertEqual(servers, ["198.51.100.87", "198.51.100.40"])   # servername 不被读入
        self.assertEqual(device, "utun1024")
        self.assertEqual(len(excludes), 5)
        self.assertNotIn("240.0.0.0/4", excludes)                         # dns 段不被读入
        nodes, excl = ks.validate_clash(servers, excludes, device)
        self.assertEqual(nodes, ["198.51.100.87", "198.51.100.40"])
        self.assertEqual(excl[-1], "192.0.2.221")

    def test_inline_list(self):
        text = "tun:\n  device: utun9\n  route-exclude-address: [203.0.113.4/32, '203.0.113.8']\n"
        _, excludes, device = ks.parse_clash_yaml(text)
        self.assertEqual(excludes, ["203.0.113.4/32", "'203.0.113.8'"])
        self.assertEqual(ks.validate_clash(["203.0.113.9"], excludes, device)[1], ["203.0.113.4", "203.0.113.8"])

    def test_no_nodes_rejected(self):
        with self.assertRaises(ks.KillswitchError):
            ks.validate_clash([], ["203.0.113.4"], "utun1024")

    def test_nested_device_ignored(self):
        text = "tun:\n  device: utun3\n  sub:\n      device: evil0\n"
        self.assertEqual(ks.parse_clash_yaml(text)[2], "utun3")

    def test_proxy_alpn_list_not_item(self):
        text = ("proxies:\n  - name: a\n    alpn:\n      - h2\n    server: 203.0.113.4\n"
                "  - name: b\n    server: 203.0.113.8\n")
        self.assertEqual(ks.parse_clash_yaml(text)[0], ["203.0.113.4", "203.0.113.8"])

    def test_proxy_server_first_key(self):
        self.assertEqual(ks.parse_clash_yaml("proxies:\n- server: 203.0.113.4\n  name: a\n")[0], ["203.0.113.4"])

    def test_proxy_quoted_key(self):
        text = "proxies:\n  - name: a\n    \"server\": 203.0.113.4\n  - name: b\n    'server': 203.0.113.8\n"
        self.assertEqual(ks.parse_clash_yaml(text)[0], ["203.0.113.4", "203.0.113.8"])

    def test_proxy_error_hides_line(self):
        text = "proxies:\n  - name: a\n    server: 203.0.113.8\n    password: SECRETX server: y\n"
        with self.assertRaises(ks.KillswitchError) as ctx:
            ks.parse_clash_yaml(text)
        self.assertNotIn("SECRETX", str(ctx.exception))
        self.assertIn("line 4", str(ctx.exception))   # 日志与 str() 是英文

    def test_proxy_inline_item_rejected(self):
        with self.assertRaises(ks.KillswitchError):
            ks.parse_clash_yaml("proxies:\n  - {name: a, server: 203.0.113.4}\n  - name: b\n    server: 203.0.113.8\n")

    def test_proxy_nested_server_rejected(self):
        text = "proxies:\n  - name: a\n    server: 203.0.113.8\n    plugin-opts:\n      server: 203.0.113.9\n"
        with self.assertRaises(ks.KillswitchError):
            ks.parse_clash_yaml(text)

    def test_proxies_flow_rejected(self):
        with self.assertRaises(ks.KillswitchError):
            ks.parse_clash_yaml("proxies: [{name: a, server: 203.0.113.4}]\n")
        self.assertEqual(ks.parse_clash_yaml("proxies: []\n")[0], [])

    def test_domain_node_rejected(self):
        with self.assertRaises(ks.KillswitchError):
            ks.validate_clash(["proxy.example.com"], [], "utun1024")

    def test_wide_cidr_rejected(self):
        with self.assertRaises(ks.KillswitchError):
            ks.validate_clash(["203.0.113.9"], ["0.0.0.0/1"], "utun1024")

    def test_private_rejected(self):
        with self.assertRaises(ks.KillswitchError):
            ks.validate_host_ip("192.168.0.0", "x")

    def test_bad_device_rejected(self):
        with self.assertRaises(ks.KillswitchError):
            ks.validate_clash(["203.0.113.9"], [], "utun1024; pass all")

    def test_unknown_inline_rejected(self):
        with self.assertRaises(ks.KillswitchError):
            ks.parse_clash_yaml("tun:\n  route-exclude-address: 203.0.113.4\n")


class U1RealCopy(unittest.TestCase):
    """读本机真实 clash-verge.yaml（只断言能通过校验，不打印任何内容，节点凭据不会出现在输出里）；文件不在就跳过。"""

    REAL = os.path.join(os.path.expanduser("~"), ks.CLASH_YAML_REL)

    @unittest.skipUnless(os.path.isfile(REAL), "本机没有 clash-verge.yaml")
    def test_real_file(self):
        old = ks.clash_settings
        ks.clash_settings = lambda: (self.REAL, os.getuid(), "tester")
        try:
            scan = ks.scan_clash_inline()
        finally:
            ks.clash_settings = old
        self.assertEqual(scan["error"], "", "真实配置未通过校验（细节不打印，手工运行 sudo killswitch-root reload 查看）")
        self.assertTrue(scan["nodes"])
        self.assertRegex(scan["device"], r"^utun[0-9]+$")


class U6ScanErrors(unittest.TestCase):
    """scan_clash_inline 的三种结果：正常、有 reload 无法接受的项、读取失败（含链接与管道文件）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "clash-verge.yaml")
        self.saved = ks.clash_settings
        ks.clash_settings = lambda: (self.path, os.getuid(), "tester")

    def tearDown(self):
        ks.clash_settings = self.saved
        self.tmp.cleanup()

    def write(self, text):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_ok(self):
        self.write(SAMPLE_YAML)
        scan = ks.scan_clash_inline()
        self.assertEqual((scan["error"], scan["nodes"], scan["device"]), ("", ["198.51.100.87", "198.51.100.40"], "utun1024"))

    def test_invalid(self):
        for bad in (SAMPLE_YAML.replace("server: 198.51.100.40", "server: proxy.example.com"),
                    SAMPLE_YAML.replace("- 192.0.2.169/32", "- 0.0.0.0/1")):
            self.write(bad)
            scan = ks.scan_clash_inline()
            self.assertEqual(scan["error"], ks.SCAN_ERR_INVALID)
            self.assertEqual(ks.unlisted_from_scan(scan, [], []), ([], ks.SCAN_ERR_INVALID))

    def test_hardlink_rejected(self):
        self.write(SAMPLE_YAML)
        os.link(self.path, self.path + ".2")
        self.assertEqual(ks.scan_clash_inline()["error"], ks.SCAN_ERR_READ)

    def test_read_errors(self):
        self.assertEqual(ks.scan_clash_inline()["error"], ks.SCAN_ERR_READ)   # 不存在
        real = os.path.join(self.tmp.name, "real.yaml")
        with open(real, "w") as fh:
            fh.write(SAMPLE_YAML)
        os.symlink(real, self.path)
        self.assertEqual(ks.scan_clash_inline()["error"], ks.SCAN_ERR_READ)   # 最后一级是链接
        os.unlink(self.path)
        os.mkfifo(self.path)
        self.assertEqual(ks.scan_clash_inline()["error"], ks.SCAN_ERR_READ)   # 管道文件：不卡住、按读取失败


class U2ParseExtra(unittest.TestCase):
    def test_default(self):
        # 公开版默认额外名单只有注释，不放任何地址（P3）
        self.assertEqual(ks.parse_extra(ks.DEFAULT_EXTRA), [])

    def test_mixed(self):
        text = "# 注释\n\n203.0.113.4 VPN-A\n# 203.0.113.8/32 停用\n#203.0.113.9\n"
        entries = ks.parse_extra(text)
        self.assertEqual([(e["ip"], e["enabled"], e["note"]) for e in entries],
                         [("203.0.113.4", True, "VPN-A"), ("203.0.113.8", False, "停用"), ("203.0.113.9", False, "")])

    def test_bad_line_rejected(self):
        for text in ("example.com vpn\n", "10.0.0.0 局域网\n", "203.0.113.4 a\n203.0.113.4 b\n", "203.0.113.4 " + "长" * 121 + "\n"):
            with self.assertRaises(ks.KillswitchError, msg=text[:20]):
                ks.parse_extra(text)


class U3Merge(unittest.TestCase):
    def test_disabled_blocks_clash(self):
        allow, blocked, warnings = ks.merge_allow(["198.51.100.87"], ["192.0.2.221", "192.0.2.169"],
                                                  [entry("192.0.2.221", False), entry("203.0.113.4", True, "VPN")])
        self.assertEqual(list(allow), ["198.51.100.87", "192.0.2.169", "203.0.113.4"])
        self.assertEqual(allow["203.0.113.4"], {"kind": "extra", "note": "VPN"})
        self.assertEqual(blocked, [("192.0.2.221", {"kind": "clash_direct", "note": ""})])
        self.assertEqual(warnings, [])

    def test_disabled_node_warns(self):
        allow, blocked, warnings = ks.merge_allow(["198.51.100.87"], [], [entry("198.51.100.87", False)])
        self.assertEqual(allow, {})
        self.assertEqual(len(warnings), 1)

    def test_dedup_keeps_first_source(self):
        allow, _, _ = ks.merge_allow(["198.51.100.40"], ["198.51.100.40"], [])
        self.assertEqual(allow, {"198.51.100.40": {"kind": "node", "note": ""}})

    def test_too_many(self):
        ips = ["203.0.113.{}".format(i + 1) for i in range(ks.ALLOW_MAX + 1)]
        with self.assertRaises(ks.KillswitchError):
            ks.merge_allow(ips, [], [])


class U4ExtraEdit(unittest.TestCase):
    BASE = "# 头注释\n#192.0.2.221 用途待确认\n203.0.113.4 VPN\n"

    def test_add_keeps_lines(self):
        out = ks.extra_add(self.BASE, "203.0.113.8", " VPN-B ")
        self.assertEqual(out, self.BASE + "203.0.113.8 VPN-B\n")
        self.assertEqual(ks.extra_add("203.0.113.4 a", "203.0.113.8", ""), "203.0.113.4 a\n203.0.113.8\n")

    def test_add_existing_rejected(self):
        for ip in ("203.0.113.4", "192.0.2.221"):
            with self.assertRaises(ks.KillswitchError):
                ks.extra_add(self.BASE, ip, "x")

    def test_enable_disable(self):
        on = ks.extra_set_enabled(self.BASE, "192.0.2.221", True)
        self.assertEqual(on, "# 头注释\n192.0.2.221 用途待确认\n203.0.113.4 VPN\n")
        off = ks.extra_set_enabled(on, "203.0.113.4", False)
        self.assertEqual(off, "# 头注释\n192.0.2.221 用途待确认\n#203.0.113.4 VPN\n")
        self.assertEqual(ks.extra_set_enabled(off, "203.0.113.4", True), on)

    def test_missing_rejected(self):
        with self.assertRaises(ks.KillswitchError):
            ks.extra_set_enabled(self.BASE, "203.0.113.9", True)


class U5Render(unittest.TestCase):
    def test_rules(self):
        text = ks.render_rules("utun1024", ["198.51.100.87", "203.0.113.4"])
        lines = text.splitlines()
        self.assertEqual(lines[2], "table <ks_allow>   const { 198.51.100.87, 203.0.113.4 }")
        self.assertTrue(lines[3].startswith("block drop out quick inet proto udp to 198.51.100.1 port 9"))
        self.assertIn("pass  out quick on utun1024", lines)
        # 回环必须不建状态，否则连本机 Clash 代理端口超时（2026-12-12 实测）
        self.assertIn("pass  out quick on lo0 no state", lines)
        self.assertNotIn("pass  out quick on lo0", lines)
        self.assertEqual(lines[-2:], ["block drop out quick inet all", "block drop out quick inet6 all"])

    def test_bad_device(self):
        for dev in (None, "", "en0", "utun1 all", "utun1\npass out all"):
            with self.assertRaises(ks.KillswitchError):
                ks.render_rules(dev, ["203.0.113.4"])


class U6Status(unittest.TestCase):
    def test_unlisted(self):
        got = ks.compute_unlisted(["198.51.100.87", "203.0.113.9"], ["192.0.2.221", "203.0.113.88"],
                                  ["198.51.100.87"], [entry("192.0.2.221", False)])
        self.assertEqual(got, ["203.0.113.9", "203.0.113.88"])   # 停用条目不算 unlisted，按地址升序

    def test_unlisted_cap(self):
        ips = ["203.0.113.{}".format(i) for i in range(1, 20)]
        self.assertEqual(len(ks.compute_unlisted(ips, [], [], [])), ks.UNLISTED_MAX)

    def test_from_scan(self):
        self.assertEqual(ks.unlisted_from_scan({"error": ks.SCAN_ERR_TIMEOUT}, [], []), ([], ks.SCAN_ERR_TIMEOUT))
        self.assertEqual(ks.unlisted_from_scan({"nodes": ["203.0.113.9"], "excludes": []}, [], []), (["203.0.113.9"], ""))

    def test_extra_pending(self):
        self.assertFalse(ks.compute_extra_pending([entry("203.0.113.4"), entry("203.0.113.8", False)], ["203.0.113.4"]))
        self.assertTrue(ks.compute_extra_pending([entry("203.0.113.4")], []))             # 新增启用未 reload
        self.assertTrue(ks.compute_extra_pending([entry("203.0.113.4", False)], ["203.0.113.4"]))  # 停用后未 reload


class L1AllowEntries(unittest.TestCase):
    """方案 docs/feature/feature-killswitch-list.md §8 L1。"""

    def test_normal(self):
        data = {"ips": ["198.51.100.87", "192.0.2.221"],
                "sources": {"198.51.100.87": "节点", "192.0.2.221": "额外名单：VPN-A"}}
        self.assertEqual(ks.allow_entries(data), [{"ip": "198.51.100.87", "source": "节点"},
                                                  {"ip": "192.0.2.221", "source": "额外名单：VPN-A"}])

    def test_new_format(self):
        data = {"ips": ["198.51.100.87", "192.0.2.221"],
                "sources": {"198.51.100.87": {"kind": "node", "note": ""},
                            "192.0.2.221": {"kind": "extra", "note": "VPN-A", "junk": 1}}}
        self.assertEqual(ks.allow_entries(data), [{"ip": "198.51.100.87", "source": {"kind": "node", "note": ""}},
                                                  {"ip": "192.0.2.221", "source": {"kind": "extra", "note": "VPN-A"}}])

    def test_bad_shapes(self):
        self.assertEqual(ks.allow_entries({"ips": ["203.0.113.4"]}), [{"ip": "203.0.113.4", "source": ""}])
        self.assertEqual(ks.allow_entries({"ips": "203.0.113.4"}), [])
        self.assertEqual(ks.allow_entries(None), [])
        with self.assertRaises(TypeError):
            ks.allow_entries({"ips": [["x"]], "sources": {}})   # 由 allow_entries_safe 兜住，见下

    def test_safe_unhashable(self):
        old = ks.load_allow
        try:
            ks.load_allow = lambda: {"ips": [["x"]], "sources": {}}
            self.assertEqual(ks.allow_entries_safe(), [])
        finally:
            ks.load_allow = old

    def test_safe_bad_file(self):
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "allow.json")
            with open(bad, "w") as fh:
                fh.write("{坏")
            old = ks.ALLOW_PATH
            try:
                ks.ALLOW_PATH = bad
                self.assertEqual(ks.allow_entries_safe(), [])
                ks.ALLOW_PATH = os.path.join(d, "none.json")
                self.assertEqual(ks.allow_entries_safe(), [])
            finally:
                ks.ALLOW_PATH = old


class L2ListCommand(unittest.TestCase):
    """方案 §8 L2：clash-killswitch list 对各种状态文件的输出（把 STATUS_PATH 指向临时文件）。"""

    @classmethod
    def setUpClass(cls):
        loader = importlib.machinery.SourceFileLoader(
            "claude_killswitch", os.path.join(ROOT, "src", "agent_net_guard", "killswitch_status.py"))
        spec = importlib.util.spec_from_loader("claude_killswitch", loader)
        cls.ck = importlib.util.module_from_spec(spec)
        loader.exec_module(cls.ck)
        cls.ck.LANG = "zh"   # 本组断言中文输出；英文输出见 tests/test_public.py

    def run_list(self, content):
        import contextlib, io, json as _json
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "status")
            if content is not None:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(_json.dumps(content, ensure_ascii=False))
            old = self.ck.STATUS_PATH
            self.ck.STATUS_PATH = path
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    rc = self.ck.main(["list"])
            finally:
                self.ck.STATUS_PATH = old
        return rc, buf.getvalue()

    def test_on(self):
        rc, out = self.run_list({"intent": "on", "checked_at": 0,
                                 "allow": [{"ip": "198.51.100.87", "source": "节点"}]})
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith("开关设定：打开（名单生效中）"))
        self.assertIn("放行名单（1 条", out)
        self.assertIn("198.51.100.87", out)

    def test_off(self):
        rc, out = self.run_list({"intent": "off", "checked_at": 0,
                                 "allow": [{"ip": "192.0.2.221", "source": "额外名单：VPN-A"}]})
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith("开关设定：关闭（名单未生效）"))
        self.assertIn("192.0.2.221", out)
        rc, out = self.run_list({"intent": "off", "checked_at": 0, "allow": []})
        self.assertIn("放行名单为空", out)

    def test_broken_and_junk(self):
        rc, out = self.run_list({"intent": "on", "result": "broken", "reason": "no_allow_list", "checked_at": 0,
                                 "allow": ["垃圾", {"ip": None, "source": "节点"}]})
        self.assertEqual(rc, 0)
        self.assertIn("注意：自检结果为 broken（没有放行名单），名单不一定在生效", out)
        self.assertIn("放行名单（1 条", out)   # 非字典元素不计数
        self.assertIn("None", out)

    def test_old_version(self):
        rc, out = self.run_list({"intent": "on", "checked_at": 0})
        self.assertEqual(rc, 0)
        self.assertIn("旧版", out)
        self.assertNotIn("放行名单为空", out)

    def test_not_installed(self):
        rc, out = self.run_list(None)
        self.assertEqual(rc, 0)
        self.assertIn("未安装", out)


# ———————————————————————— R11 接管 0.1.0 旧装（方案 feature-agent-rename.md §8 R11）————————————————————————

class R11AdoptLegacy(unittest.TestCase):
    """在临时根目录里伪造新旧两套布局，外部命令（pfctl / launchctl）用假的 run 记录，不碰真实系统。"""

    PATHS = ("BASE_DIR", "STATE_DIR", "CONFIG_DIR", "CONFIG_PATH", "INTENT_PATH", "ALLOW_PATH", "EXTRA_PATH",
             "TOKEN_PATH", "LOCK_PATH", "EXPECTED_PATH", "RULES_PATH", "LEGACY_PLIST", "LEGACY_LIBEXEC_DIR",
             "LEGACY_STATE_DIR", "LEGACY_CONFIG_DIR", "LEGACY_STATUS_PATH")
    FUNCS = ("run", "log", "check_rules", "ensure_state_dir", "CONFIG_OWNER_UID", "LANG")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        t = self.tmp = self._tmp.name
        self.saved = {k: getattr(ks, k) for k in self.PATHS + self.FUNCS}
        ks.BASE_DIR = t + "/new"
        ks.STATE_DIR = ks.BASE_DIR + "/state"
        ks.CONFIG_DIR = ks.BASE_DIR
        ks.CONFIG_PATH = ks.CONFIG_DIR + "/config.json"
        for name in ("intent", "allow.json", "allow-extra.conf", "token", "lock", "expected-rules"):
            attr = {"intent": "INTENT_PATH", "allow.json": "ALLOW_PATH", "allow-extra.conf": "EXTRA_PATH",
                    "token": "TOKEN_PATH", "lock": "LOCK_PATH", "expected-rules": "EXPECTED_PATH"}[name]
            setattr(ks, attr, ks.STATE_DIR + "/" + name)
        os.makedirs(t + "/libexec")
        ks.RULES_PATH = t + "/libexec/rules.conf"
        ks.LEGACY_PLIST = t + "/old.plist"
        ks.LEGACY_LIBEXEC_DIR = t + "/old-libexec"
        ks.LEGACY_STATE_DIR = t + "/old-state"
        ks.LEGACY_CONFIG_DIR = t + "/old-config"
        ks.LEGACY_STATUS_PATH = t + "/old.status"
        ks.CONFIG_OWNER_UID = os.getuid()   # 临时文件属当前用户，让属主校验照常运行
        ks.LANG = "en"
        ks.log = lambda text: None

        def ensure():
            os.makedirs(ks.STATE_DIR, 0o700, exist_ok=True)
        ks.ensure_state_dir = ensure
        self.calls = []

        def fake_run(cmd, check=False):
            self.calls.append(" ".join(cmd))
            if cmd[1:] == ["-E"]:
                return 0, "pf enabled\nToken : 4242\n"
            return 0, ""
        ks.run = fake_run
        self.problems = []
        ks.check_rules = lambda allow: (self.problems, None)
        # 旧布局：config、intent=on、allow.json、allow-extra.conf、token、plist、libexec、状态文件
        for d in (ks.LEGACY_STATE_DIR, ks.LEGACY_CONFIG_DIR, ks.LEGACY_LIBEXEC_DIR):
            os.makedirs(d)
            os.chmod(d, 0o755)
        self.allow = {"device": "utun1024", "ips": ["198.51.100.87"]}
        self.write(ks.LEGACY_CONFIG_DIR + "/config.json", json.dumps({"clash_user": "u", "lang": "zh"}))
        self.write(ks.LEGACY_STATE_DIR + "/intent", "on")
        self.write(ks.LEGACY_STATE_DIR + "/allow.json", json.dumps(self.allow))
        self.write(ks.LEGACY_STATE_DIR + "/allow-extra.conf", "# extra\n")
        self.write(ks.LEGACY_STATE_DIR + "/token", "1717")
        self.write(ks.LEGACY_LIBEXEC_DIR + "/killswitch-root", "#old\n")
        self.write(ks.LEGACY_PLIST, "<plist/>")
        self.write(ks.LEGACY_STATUS_PATH, "{}")

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(ks, k, v)
        self._tmp.cleanup()

    @staticmethod
    def write(path, text):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(path, 0o644)

    def read(self, path):
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def test_success_order_and_content(self):
        self.assertEqual(ks.cmd_adopt_legacy(), 0)
        for name in ("intent", "allow.json", "allow-extra.conf"):
            self.assertTrue(os.path.exists(os.path.join(ks.STATE_DIR, name)), name)
        self.assertEqual(json.loads(self.read(ks.ALLOW_PATH)), self.allow)
        self.assertEqual(self.read(ks.INTENT_PATH), "on")
        self.assertEqual(json.loads(self.read(ks.CONFIG_PATH)), {"clash_user": "u", "lang": "zh"})
        load = next(i for i, c in enumerate(self.calls) if "-a " + ks.ANCHOR + " -f" in c)
        enable = self.calls.index(ks.PFCTL + " -E")
        bootout = self.calls.index(ks.LAUNCHCTL + " bootout system/" + ks.LEGACY_LABEL)
        flush = self.calls.index(ks.PFCTL + " -a " + ks.LEGACY_ANCHOR + " -F all")
        release = self.calls.index(ks.PFCTL + " -X 1717")
        self.assertEqual([load, enable, bootout, flush, release], sorted([load, enable, bootout, flush, release]))
        for path in (ks.LEGACY_PLIST, ks.LEGACY_STATUS_PATH, ks.LEGACY_STATE_DIR, ks.LEGACY_CONFIG_DIR,
                     ks.LEGACY_LIBEXEC_DIR):
            self.assertFalse(os.path.exists(path), path)
        self.assertEqual(self.read(ks.TOKEN_PATH), "4242")

    def test_existing_new_config_kept(self):
        os.makedirs(ks.CONFIG_DIR, exist_ok=True)
        self.write(ks.CONFIG_PATH, json.dumps({"clash_user": "new"}))
        self.assertEqual(ks.cmd_adopt_legacy(), 0)
        self.assertEqual(json.loads(self.read(ks.CONFIG_PATH)), {"clash_user": "new"})

    def test_check_failure_rolls_back_then_retry(self):
        self.problems = [("rules_missing", "anchor empty")]
        with self.assertRaises(ks.KillswitchError):
            ks.cmd_adopt_legacy()
        # 旧版原样：文件、标签都没动
        for path in (ks.LEGACY_PLIST, ks.LEGACY_STATUS_PATH, ks.LEGACY_STATE_DIR + "/intent",
                     ks.LEGACY_CONFIG_DIR + "/config.json", ks.LEGACY_LIBEXEC_DIR + "/killswitch-root"):
            self.assertTrue(os.path.exists(path), path)
        self.assertNotIn(ks.LAUNCHCTL + " bootout system/" + ks.LEGACY_LABEL, self.calls)
        self.assertNotIn(ks.PFCTL + " -X 1717", self.calls)
        # 新版这边撤干净：三个状态文件、令牌、期望条数都删了，新锚点清空、新令牌释放、新标签卸掉
        for name in ("intent", "allow.json", "allow-extra.conf", "token", "expected-rules"):
            self.assertFalse(os.path.exists(os.path.join(ks.STATE_DIR, name)), name)
        self.assertIn(ks.PFCTL + " -a " + ks.ANCHOR + " -F all", self.calls)
        self.assertIn(ks.PFCTL + " -X 4242", self.calls)
        self.assertIn(ks.LAUNCHCTL + " bootout system/" + ks.LAUNCHD_LABEL, self.calls)
        # 再跑一次（核规则通过）：以旧版 intent=on 为准重新装上新锚点
        self.problems, self.calls = [], []
        self.assertEqual(ks.cmd_adopt_legacy(), 0)
        self.assertTrue(any("-a " + ks.ANCHOR + " -f" in c for c in self.calls))
        self.assertEqual(self.read(ks.INTENT_PATH), "on")

    def test_intent_off_skips_rules(self):
        self.write(ks.LEGACY_STATE_DIR + "/intent", "off")
        self.assertEqual(ks.cmd_adopt_legacy(), 0)
        self.assertFalse(any("-a " + ks.ANCHOR + " -f" in c for c in self.calls))
        self.assertEqual(self.read(ks.INTENT_PATH), "off")
        self.assertFalse(os.path.exists(ks.LEGACY_STATE_DIR))

    def test_nothing_to_adopt(self):
        for d in (ks.LEGACY_STATE_DIR,):
            for n in os.listdir(d):
                os.unlink(os.path.join(d, n))
            os.rmdir(d)
        os.unlink(ks.LEGACY_PLIST)
        self.assertEqual(ks.cmd_adopt_legacy(), 0)
        self.assertEqual(self.calls, [])

    def test_unsafe_legacy_intent_stops(self):
        # 旧 intent 读不了（别人可写）：不能当成“关”去卸旧版，必须停下，旧版原样
        os.chmod(ks.LEGACY_STATE_DIR + "/intent", 0o666)
        with self.assertRaises(ks.KillswitchError):
            ks.cmd_adopt_legacy()
        self.assertTrue(os.path.exists(ks.LEGACY_PLIST))
        self.assertNotIn(ks.LAUNCHCTL + " bootout system/" + ks.LEGACY_LABEL, self.calls)

    def test_unsafe_legacy_config_stops(self):
        os.chmod(ks.LEGACY_CONFIG_DIR + "/config.json", 0o666)
        with self.assertRaises(ks.KillswitchError):
            ks.cmd_adopt_legacy()
        self.assertTrue(os.path.exists(ks.LEGACY_CONFIG_DIR + "/config.json"))
        self.assertTrue(os.path.exists(ks.LEGACY_PLIST))

    def test_residue_after_partial_step5_keeps_new_state(self):
        # 上次接管走到第 5 步中途：旧 plist 已删、旧 intent 已删，其它旧文件还在。重跑只清残留，不拿残缺旧状态覆盖新版
        self.assertEqual(ks.cmd_adopt_legacy(), 0)
        for d in (ks.LEGACY_STATE_DIR, ks.LEGACY_CONFIG_DIR):
            os.makedirs(d)
        self.write(ks.LEGACY_STATE_DIR + "/allow.json", json.dumps({"device": "utun1024", "ips": []}))
        self.write(ks.LEGACY_CONFIG_DIR + "/config.json", "{}")
        self.calls = []
        self.assertEqual(ks.cmd_adopt_legacy(), 0)
        self.assertEqual(self.read(ks.INTENT_PATH), "on")
        self.assertEqual(json.loads(self.read(ks.ALLOW_PATH)), self.allow)
        self.assertFalse(any("-a " + ks.ANCHOR + " -F" in c for c in self.calls))
        self.assertFalse(os.path.exists(ks.LEGACY_STATE_DIR))
        self.assertFalse(os.path.exists(ks.LEGACY_CONFIG_DIR))

    def test_intent_removed_last(self):
        order = []
        real_unlink = os.unlink
        with mock.patch.object(ks.os, "unlink", side_effect=lambda p: (order.append(p), real_unlink(p))):
            self.assertEqual(ks.cmd_adopt_legacy(), 0)
        legacy = [p for p in order if p.startswith(ks.LEGACY_STATE_DIR + "/")]
        self.assertEqual(legacy[-1], ks.LEGACY_STATE_DIR + "/intent")

    def test_unsafe_legacy_file_not_copied(self):
        os.chmod(ks.LEGACY_STATE_DIR + "/allow-extra.conf", 0o666)   # 别人可写的旧文件不可信，不复制
        self.assertEqual(ks.cmd_adopt_legacy(), 0)
        self.assertFalse(os.path.exists(ks.EXTRA_PATH))


if __name__ == "__main__":
    unittest.main()
