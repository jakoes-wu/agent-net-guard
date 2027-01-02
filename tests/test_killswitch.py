#!/usr/bin/python3
"""整机断网开关（A）root 程序的纯函数单元测试（方案 docs/feature/feature-killswitch.md §8 U1–U6）。

前置条件：macOS 自带 /usr/bin/python3（3.9）即可；不需要 sudo，不碰 pf、网络、launchd 和任何系统文件。
只加载 src/agent_net_guard/data/killswitch/killswitch-root 模块（它的 main 只在 __main__ 下执行），调用解析 / 合并 / 规则生成等纯函数。
运行：/usr/bin/python3 -m unittest -v tests/test_killswitch.py   （在仓库根目录）
"""

import importlib.machinery
import io
import json
import ipaddress
import importlib.util
import os
import subprocess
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
        # 内网两条同样不建状态，否则别的设备连不进本机（方案 fix-killswitch-lan-inbound.md）
        self.assertIn("pass  out quick inet to <ks_lan> no state", lines)
        self.assertIn("pass  out quick inet6 to <ks_v6_ok> no state", lines)
        self.assertNotIn("pass  out quick inet to <ks_lan>", lines)
        self.assertNotIn("pass  out quick inet6 to <ks_v6_ok>", lines)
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
        self.assertIn("agent-net-guard-setup killswitch-files --out ~/clash-killswitch-files", out)

    def test_not_installed_status_en(self):
        import contextlib
        buf = io.StringIO()
        with mock.patch.object(self.ck, "STATUS_PATH", "/nonexistent/status"), \
                mock.patch.object(self.ck, "LANG", "en"), contextlib.redirect_stdout(buf):
            self.assertEqual(self.ck.main(["status"]), 0)
        self.assertIn("not installed", buf.getvalue())
        self.assertIn("agent-net-guard-setup killswitch-files --out ~/clash-killswitch-files", buf.getvalue())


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


# ———————————————————————— 查号码保护（方案 docs/feature/feature-dns-guard.md §8 第 1～12 条）————————————————————————

class D1Render(unittest.TestCase):
    def test_no_block_unchanged(self):
        base = ks.render_rules("utun1024", ["198.51.100.87"])
        self.assertEqual(ks.render_rules("utun1024", ["198.51.100.87"], dns_block=False), base)
        self.assertNotIn("port 53", base)
        self.assertEqual(len([ln for ln in base.splitlines() if ln.startswith(("pass", "block"))]), 9)

    def test_block_position(self):
        lines = ks.render_rules("utun1024", ["198.51.100.87"], dns_block=True).splitlines()
        b4 = lines.index("block return out quick inet proto { udp tcp } from any to <ks_lan> port 53")
        b6 = lines.index("block return out quick inet6 proto { udp tcp } from any to <ks_v6_ok> port 53")
        self.assertEqual(b6, b4 + 1)
        self.assertEqual(lines.index(ks.LAN_PASS), b6 + 1)       # 在放行内网之前
        self.assertLess(lines.index("pass  out quick on utun1024"), b4)                  # 经 TUN 的在前
        self.assertLess(lines.index("pass  out quick inet proto udp from any port 68 to any port 67"), b4)   # DHCP 在前
        self.assertEqual(len(lines), len(ks.render_rules("utun1024", ["198.51.100.87"]).splitlines()) + 2)


@unittest.skipUnless(os.path.exists(ks.PFCTL), "needs macOS pfctl")
class D1PfctlParse(unittest.TestCase):
    """用真实 pfctl 只解析、不装载（-n，不需要 root），核生成的规则在系统里是什么意思。"""

    def parse(self, text):
        r = subprocess.run([ks.PFCTL, "-o", "none", "-vnf", "-"], input=text.encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        return [ln for ln in r.stdout.decode().splitlines() if ln.startswith(("pass ", "block "))]

    def test_lan_pass_is_stateless(self):
        for dns_block, count in ((False, 9), (True, 13)):
            text = ks.render_rules("utun1024", ["198.51.100.87"], dns_block=dns_block)
            rules = self.parse(text)
            self.assertEqual(len(rules), count)
            self.assertIn("pass out quick inet from any to <ks_lan> no state", [ln.rstrip() for ln in rules])
            self.assertIn("pass out quick inet6 from any to <ks_v6_ok> no state", [ln.rstrip() for ln in rules])
            # 旧写法条数相同（旧版只按条数核对，退回后不误报），但会被补成只认首包的有状态规则
            old = self.parse(text.replace("<ks_lan> no state", "<ks_lan>"))
            self.assertEqual(len(old), count)
            self.assertIn("pass out quick inet from any to <ks_lan> flags S/SA keep state", [ln.rstrip() for ln in old])


class D2ValidateServers(unittest.TestCase):
    def test_ok_dedup(self):
        self.assertEqual(ks.validate_dns_servers(["203.0.113.53", " 203.0.113.53", "198.51.100.53"], []),
                         ["203.0.113.53", "198.51.100.53"])

    def test_rejects(self):
        for bad in (["10.0.0.0"], ["192.168.0.0"], ["169.254.0.0"], ["224.0.0.0"], ["2001:db8::1"],
                    ["example.com"], [], ["203.0.113.1", "203.0.113.2", "203.0.113.3", "203.0.113.4", "203.0.113.5"]):
            with self.assertRaises(ks.KillswitchError, msg=bad):
                ks.validate_dns_servers(bad, [])
        with self.assertRaises(ks.KillswitchError) as cm:
            ks.validate_dns_servers(["203.0.113.53"], ["203.0.113.53"])    # 在放行名单里：查询会直接出去
        self.assertEqual(cm.exception.code, "dns_server_allowed")


class D3ParseNetworksetup(unittest.TestCase):
    def test_services(self):
        text = ("An asterisk (*) denotes that a network service is disabled.\n"
                "iPhone USB  13 Pro Max\n*Old LAN\nWi-Fi\nUSB LAN \n\n")
        self.assertEqual(ks.parse_services(text), ["iPhone USB  13 Pro Max", "Old LAN", "Wi-Fi", "USB LAN "])

    def test_getdnsservers(self):
        self.assertEqual(ks.parse_getdnsservers("203.0.113.53\n198.51.100.53\n"), ["203.0.113.53", "198.51.100.53"])
        self.assertEqual(ks.parse_getdnsservers("There aren't any DNS Servers set on Wi-Fi.\n"), [])
        for bad in ("", "Wi-Fi is not a recognized network service.\n** Error: The parameters were not valid.\n"):
            self.assertIsNone(ks.parse_getdnsservers(bad))


class D4ParseClashDns(unittest.TestCase):
    def test_ok(self):
        text = ("dns:\n  enable: true\n  default-nameserver:\n  - tls://203.0.113.5\n"
                "  nameserver:\n  - https://198.51.100.8/dns-query#Proxy\n  - 'tls://dns.example.com'\n"
                "  direct-nameserver: [tls://203.0.113.5#DIRECT]\n"
                "  fallback-filter:\n    ipcidr:\n      - 240.0.0.0/4\n      - 10.0.0.0/8\n"
                "tun:\n  enable: true\n")
        self.assertEqual(ks.parse_clash_dns(text), [])

    def test_bad(self):
        text = ("dns:\n  nameserver:\n  - system\n  - dhcp://en0\n  - 10.0.0.0\n  - tls://192.168.0.0:853#DIRECT\n"
                "  proxy-server-nameserver: [203.0.113.5, 172.16.0.0]\n"
                "  nameserver-policy:\n    'geosite:cn': [203.0.113.5, 169.254.0.0]\n    '+.corp.example':\n"
                "      - https://192.168.0.0/dns-query/secret-token\n"
                "proxies:\n  - name: a\n    server: 10.0.0.0\n")
        got = ks.parse_clash_dns(text)
        self.assertEqual(got, ["nameserver: system", "nameserver: dhcp://en0", "nameserver: 10.0.0.0",
                               "nameserver: tls://192.168.0.0:853", "proxy-server-nameserver: 172.16.0.0",
                               "nameserver-policy: 169.254.0.0", "nameserver-policy: https://192.168.0.0"])
        self.assertFalse(any("secret" in g for g in got))   # 路径里的令牌不进报错

    def test_inline_policy_is_bad(self):
        self.assertEqual(ks.parse_clash_dns("dns:\n  nameserver-policy: {a: 1.1.1.1}\n"),
                         ["nameserver-policy: (inline)"])

    def test_problem(self):
        self.assertIsNone(ks.clash_dns_problem({"dns_bad": []}))
        self.assertEqual(ks.clash_dns_problem({"dns_bad": ["nameserver: system"]}).code, "dns_clash_bad")
        self.assertEqual(ks.clash_dns_problem({"error": "read_failed"}).code, "dns_clash_unreadable")


SCUTIL_SAMPLE = """DNS configuration

resolver #1
  search domain[0] : example.com
  nameserver[0] : 203.0.113.53
  flags    : Request A records

resolver #2
  domain   : local
  options  : mdns

DNS configuration (for scoped queries)

resolver #1
  nameserver[0] : 203.0.113.53
  if_index : 12 (en0)

resolver #2
  nameserver[0] : fe80::1%en6
  if_index : 20 (en6)
"""


class D5ParseScutil(unittest.TestCase):
    def test_parse(self):
        rs = ks.parse_scutil_dns(SCUTIL_SAMPLE)
        self.assertEqual([(r["scoped"], r["domain"], r["servers"]) for r in rs],
                         [(False, None, ["203.0.113.53"]), (False, "local", []), (True, None, ["203.0.113.53"]),
                          (True, None, ["fe80::1%en6"])])
        self.assertEqual(ks.scutil_default_servers(rs), ["203.0.113.53", "fe80::1%en6"])


class FakeMac(object):
    """假的系统：网络服务的手工查号台、DHCP 下发的查号台、路由、系统解析配置、试查号码、pf 锚点。run 的替身。"""

    def __init__(self):
        self.services = {"Wi-Fi": [], "USB LAN": ["192.0.2.1"]}   # 手工查号台
        self.dhcp = {"Wi-Fi": ["10.0.0.0"], "USB LAN": []}
        self.primary = "Wi-Fi"
        self.extra_scoped = []        # 额外的不带 domain 的解析器查号台（模拟 IPv6 路由器通告下发的）
        self.route_if = "utun1024"
        self.route_by_ip = {}         # 个别地址走别的网卡（模拟被排除在 TUN 外的地址）
        self.lookup_ok = True
        self.set_fail = set()
        self.anchor = []
        self.calls = []
        self.clock = [1000.0]
        self.cmd_cost = 0.0           # 每次 networksetup 让假时钟走多少秒

    def run(self, cmd, check=False, timeout=None):
        self.calls.append(list(cmd))
        exe, args = cmd[0], cmd[1:]
        if exe == ks.NETWORKSETUP:
            self.clock[0] += self.cmd_cost
            if args == ["-listallnetworkservices"]:
                return 0, "An asterisk (*) denotes that a network service is disabled.\n" + "".join(
                    n + "\n" for n in self.services)
            if args[0] == "-getdnsservers":
                if args[1] not in self.services:
                    return 4, "** Error"
                v = self.services[args[1]]
                return 0, ("".join(x + "\n" for x in v) if v else
                           "There aren't any DNS Servers set on {}.\n".format(args[1]))
            if args[0] == "-setdnsservers":
                if args[1] in self.set_fail or args[1] not in self.services:
                    return 4, "** Error: failed"
                self.services[args[1]] = [] if args[2:] == ["empty"] else list(args[2:])
                return 0, ""
        if exe == ks.ROUTE:
            if args[-1] == ks.PROBE_IP:
                return 1, ""   # 探针没有路由：check_rules 不真发包
            return 0, "   route to: {}\n  interface: {}\n".format(args[-1], self.route_by_ip.get(args[-1], self.route_if))
        if exe == ks.SCUTIL:
            used = self.services[self.primary] or self.dhcp[self.primary]
            text = "DNS configuration\n\nresolver #1\n" + "".join(
                "  nameserver[{}] : {}\n".format(i, s) for i, s in enumerate(used))
            text += "\nresolver #2\n  domain   : local\n"
            if self.extra_scoped:
                text += "\nDNS configuration (for scoped queries)\n\nresolver #1\n" + "".join(
                    "  nameserver[{}] : {}\n".format(i, s) for i, s in enumerate(self.extra_scoped))
            return 0, text
        if exe == ks.DSCACHEUTIL:
            if args[0] == "-q":
                return (0, "name: www.apple.com\nip_address: 198.18.0.7\n") if self.lookup_ok else (0, "")
            return 0, ""
        if exe == ks.KILLALL:
            return 0, ""
        if exe == ks.PFCTL:
            if args[:3] == ["-o", "none", "-nvf"]:
                return 0, "\n".join(self._expand(args[3]))
            if args[:3] == ["-o", "none", "-a"] and args[4] == "-f":
                self.anchor = self._expand(args[5])
                return 0, ""
            if args == ["-a", ks.ANCHOR, "-s", "rules"]:
                return 0, "\n".join(self.anchor)
            if args == ["-a", ks.ANCHOR, "-F", "all"]:
                self.anchor = []
                return 0, ""
            if args == ["-s", "info"]:
                return 0, "Status: Enabled\n"
            if args == ["-s", "rules"]:
                return 0, 'anchor "com.apple/*" all\n'
            if args[:4] == ["-a", ks.ANCHOR, "-t", "ks_allow"]:
                return 0, "198.51.100.87\n"
            if args == ["-E"]:
                return 0, "Token : 7\n"
        return 0, ""

    @staticmethod
    def _expand(path):
        """仿 pfctl：{ udp tcp } 展开成两条、port 53 显示成 port = 53。"""
        out = []
        with open(path, encoding="utf-8") as fh:
            for ln in fh.read().splitlines():
                if not ln.startswith(("pass", "block")):
                    continue
                ln = " ".join(ln.split()).replace("port 53", "port = 53")
                if "{ udp tcp }" in ln:
                    out += [ln.replace("{ udp tcp }", "udp"), ln.replace("{ udp tcp }", "tcp")]
                else:
                    out.append(ln)
        return out

    def sets(self):
        return [c for c in self.calls if c[:2] == [ks.NETWORKSETUP, "-setdnsservers"]]

    def has_block(self):
        return any(ln.startswith("block return") and "port = 53" in ln for ln in self.anchor)


class DnsCase(unittest.TestCase):
    """在临时目录里伪造状态目录、设置文件、安装目录，外部命令全部走 FakeMac。"""

    PATHS = ("BASE_DIR", "STATE_DIR", "CONFIG_DIR", "CONFIG_PATH", "INTENT_PATH", "ALLOW_PATH", "EXTRA_PATH",
             "TOKEN_PATH", "LOCK_PATH", "EXPECTED_PATH", "RULES_PATH", "NOTE_PATH", "SCAN_LAST_PATH",
             "SCAN_PID_PATH", "STATUS_PATH", "DNS_ORIG_PATH", "DNS_APPLIED_PATH", "LIBEXEC_DIR", "ROOT_CMD",
             "PREV_PATH", "NEXT_PATH")
    FUNCS = ("run", "log", "ensure_state_dir", "CONFIG_OWNER_UID", "LANG", "scan_clash_inline", "scan_clash_child")
    SERVERS = ["203.0.113.53", "198.51.100.53"]

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        t = self.tmp = self._tmp.name
        self.saved = {k: getattr(ks, k) for k in self.PATHS + self.FUNCS}
        ks.BASE_DIR = ks.CONFIG_DIR = t + "/base"
        ks.STATE_DIR = ks.BASE_DIR + "/state"
        ks.CONFIG_PATH = ks.CONFIG_DIR + "/config.json"
        for attr, name in (("INTENT_PATH", "intent"), ("ALLOW_PATH", "allow.json"), ("EXTRA_PATH", "allow-extra.conf"),
                           ("TOKEN_PATH", "token"), ("LOCK_PATH", "lock"), ("EXPECTED_PATH", "expected-rules"),
                           ("NOTE_PATH", "note"), ("SCAN_LAST_PATH", "scan-last"), ("SCAN_PID_PATH", "scan-pid"),
                           ("DNS_ORIG_PATH", "dns-orig.json"), ("DNS_APPLIED_PATH", "dns-applied")):
            setattr(ks, attr, ks.STATE_DIR + "/" + name)
        ks.LIBEXEC_DIR = t + "/libexec"
        ks.ROOT_CMD = ks.LIBEXEC_DIR + "/killswitch-root"
        ks.PREV_PATH = ks.ROOT_CMD + ".prev"
        ks.NEXT_PATH = ks.ROOT_CMD + ".next"
        ks.RULES_PATH = ks.LIBEXEC_DIR + "/rules.conf"
        ks.STATUS_PATH = t + "/status"
        os.makedirs(ks.STATE_DIR, 0o700)
        os.makedirs(ks.LIBEXEC_DIR)
        os.chmod(ks.BASE_DIR, 0o755)
        ks.CONFIG_OWNER_UID = os.getuid()
        ks.LANG = "en"
        self.logs = []
        ks.log = self.logs.append
        ks.ensure_state_dir = lambda: None
        ks.scan_clash_inline = lambda: {"dns_bad": [], "error": ""}
        ks.scan_clash_child = lambda: {"nodes": [], "excludes": [], "dns_bad": [], "error": ""}
        self.mac = FakeMac()
        ks.run = self.mac.run
        # 假时钟：sleep 只推进假时钟（不真等），“最多等 N 秒”的循环才会按时结束
        self._p = [mock.patch.object(ks.time, "sleep", lambda s: self.mac.clock.__setitem__(0, self.mac.clock[0] + s)),
                   mock.patch.object(ks.time, "monotonic", lambda: self.mac.clock[0]),
                   mock.patch.object(ks.time, "time", lambda: self.mac.clock[0])]
        for p in self._p:
            p.start()
        ks.DNS_RT.update({"problem": "", "fixes_add": 0, "last_fix_at": 0, "last_fix_service": "", "kept": None})
        self.write(ks.ALLOW_PATH, json.dumps({"device": "utun1024", "ips": ["198.51.100.87"]}))
        self.write(ks.EXTRA_PATH, "# extra\n")
        self.write(ks.CONFIG_PATH, json.dumps({}))
        self.write(ks.INTENT_PATH, "on")
        ks._load_rules(ks.load_allow())
        ks.write_status(intent="on", result="ok")   # 真机上守护进程早已写过状态

    def tearDown(self):
        for p in self._p:
            p.stop()
        for k, v in self.saved.items():
            setattr(ks, k, v)
        self._tmp.cleanup()

    @staticmethod
    def write(path, text):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(path, 0o644)

    @staticmethod
    def rd(path):
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def cfg(self, enabled=True, servers=None):
        self.write(ks.CONFIG_PATH, json.dumps({"dns_guard": {"enabled": enabled,
                                                             "servers": servers or self.SERVERS}}))

    def orig(self):
        with open(ks.DNS_ORIG_PATH, encoding="utf-8") as fh:
            return json.load(fh)

    def dg(self):
        return ks.read_status().get("dns_guard", {})


class D6Effective(DnsCase):
    def test_not_effective_no_set(self):
        for intent, enabled, servers in (("off", True, self.SERVERS), ("on", False, self.SERVERS),
                                         ("on", True, ["10.0.0.0"])):
            self.write(ks.INTENT_PATH, intent)
            self.write(ks.CONFIG_PATH, json.dumps({"dns_guard": {"enabled": enabled, "servers": servers}}))
            self.assertFalse(ks.dns_effective())
            ks.cmd_selfcheck()
            self.assertEqual(self.mac.sets(), [], (intent, enabled, servers))
            self.assertFalse(self.mac.has_block())
        self.write(ks.CONFIG_PATH, json.dumps({"dns_guard": {"enabled": True, "servers": []}}))
        self.write(ks.INTENT_PATH, "on")
        self.assertFalse(ks.dns_effective())

    def test_status_field_off(self):
        ks.cmd_selfcheck()
        self.assertEqual(self.dg()["enabled"], False)
        self.assertEqual(self.dg()["effective"], False)


class D7Activate(DnsCase):
    def test_success(self):
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.assertEqual(self.orig(), {"Wi-Fi": [], "USB LAN": ["192.0.2.1"]})   # 原值原样记下
        self.assertEqual(self.mac.services, {"Wi-Fi": self.SERVERS, "USB LAN": self.SERVERS})
        self.assertTrue(os.path.exists(ks.DNS_APPLIED_PATH))
        self.assertTrue(self.mac.has_block())
        self.assertEqual(len(self.mac.anchor), int(self.rd(ks.EXPECTED_PATH)))   # 期望条数按渲染结果
        # 拦截规则晚于设置生效：最后一次 setdnsservers 在装带拦截行规则之前
        calls = [" ".join(c) for c in self.mac.calls]
        last_set = max(i for i, c in enumerate(calls) if "-setdnsservers" in c)
        last_scutil = max(i for i, c in enumerate(calls) if c.startswith(ks.SCUTIL))
        load = max(i for i, c in enumerate(calls) if " -a " in c and " -f " in c)
        lookup = max(i for i, c in enumerate(calls) if "-q host" in c)
        self.assertLess(last_set, last_scutil)
        self.assertLess(last_scutil, load)
        self.assertLess(load, lookup)
        self.assertTrue(self.dg()["applied"])

    def test_scutil_fails(self):
        self.mac.extra_scoped = ["fe80::1%en0"]   # 手工查号台盖不住链路本地查号台
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 1)
        self.assertEqual(self.mac.services, {"Wi-Fi": [], "USB LAN": ["192.0.2.1"]})
        self.assertFalse(self.mac.has_block())
        self.assertFalse(any(c[:1] == [ks.DSCACHEUTIL] and c[1] == "-q" for c in self.mac.calls))
        self.assertFalse(os.path.exists(ks.DNS_ORIG_PATH))
        self.assertFalse(ks.dns_guard_config()[0])
        self.assertEqual(json.loads(self.rd(ks.CONFIG_PATH))["dns_guard"]["servers"], self.SERVERS)

    def test_trial_fails_block_removed_first(self):
        self.mac.lookup_ok = False
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 1)
        self.assertFalse(self.mac.has_block())
        self.assertEqual(self.mac.services, {"Wi-Fi": [], "USB LAN": ["192.0.2.1"]})
        calls = [" ".join(c) for c in self.mac.calls]
        reload_ = max(i for i, c in enumerate(calls) if " -a " in c and " -f " in c)
        restore = min(i for i, c in enumerate(calls) if "-setdnsservers Wi-Fi empty" in c)
        self.assertLess(reload_, restore)   # 先撤拦截再改回
        self.assertFalse(ks.dns_guard_config()[0])

    def test_route_not_tun(self):
        self.mac.route_if = "en0"
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 1)
        self.assertEqual(self.mac.sets(), [])

    def test_intent_off_only_saves(self):
        self.write(ks.INTENT_PATH, "off")
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.assertEqual(self.mac.sets(), [])
        self.assertEqual(ks.dns_guard_config(), (True, self.SERVERS))

    def test_clash_dns_rejected(self):
        ks.scan_clash_inline = lambda: {"dns_bad": ["nameserver: system"], "error": ""}
        with self.assertRaises(ks.KillswitchError) as cm:
            ks.cmd_config(["dns-guard", "on"] + self.SERVERS)
        self.assertEqual(cm.exception.code, "dns_clash_bad")
        self.assertEqual(self.mac.sets(), [])
        self.assertFalse(ks.dns_guard_config()[0])

    def test_cmd_on_with_guard(self):
        self.cfg()
        self.write(ks.INTENT_PATH, "off")
        ks._off()
        self.assertEqual(ks.cmd_on(), 0)
        self.assertTrue(self.mac.has_block())
        self.assertEqual(self.mac.services["Wi-Fi"], self.SERVERS)

    def test_cmd_off_reports_flush_failure(self):
        real = ks.run

        def flush_fails(cmd, *args, **kw):
            return (1, "pfctl: busy") if "-F" in cmd else real(cmd, *args, **kw)
        with mock.patch.object(ks, "run", flush_fails), self.assertRaises(ks.KillswitchError) as cm:
            ks.cmd_off()
        self.assertEqual(cm.exception.code, "off_flush")
        self.assertIn("pfctl -a " + ks.ANCHOR, cm.exception.text())
        self.assertEqual(ks.read_intent(), "off")           # 意图已改，自检会接着清
        with mock.patch.object(ks, "anchor_rule_lines", lambda: ["block drop out quick inet all"]), \
                self.assertRaises(ks.KillswitchError):      # 命令说成功、规则还在，也算没清掉
            ks.cmd_off()
        self.assertEqual(ks.cmd_off(), 0)

    def test_cmd_on_clash_bad_disables(self):
        self.cfg()
        ks.scan_clash_child = lambda: {"nodes": [], "excludes": [], "dns_bad": ["nameserver: 10.0.0.0"], "error": ""}
        self.assertEqual(ks.cmd_on(), 0)                 # 断网保护照样打开
        self.assertFalse(self.mac.has_block())
        self.assertEqual(self.mac.sets(), [])
        self.assertFalse(ks.dns_guard_config()[0])


class D8Originals(DnsCase):
    def test_existing_orig_not_overwritten(self):
        ks.dns_orig_write({"Wi-Fi": ["192.0.2.7"], "USB LAN": []})
        self.mac.services["Wi-Fi"] = list(self.SERVERS)    # 上次没恢复就崩了：现在的值是我们设的
        self.cfg()
        self.assertEqual(ks.cmd_config(["dns-guard", "on"]), 0)
        self.assertEqual(self.orig()["Wi-Fi"], ["192.0.2.7"])

    def test_enforce_without_orig(self):
        self.cfg()
        ks.cmd_selfcheck()
        self.assertEqual(self.mac.sets(), [])
        self.assertEqual(self.dg()["problem"], "not_activated")


class D9FollowExternal(DnsCase):
    def test_vpn_connect_disconnect(self):
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.mac.services["Wi-Fi"] = ["10.0.0.0"] + self.SERVERS      # VPN 连上：自己的加在原有的前面
        ks.cmd_selfcheck()
        self.assertEqual(self.orig()["Wi-Fi"], ["10.0.0.0"])
        self.assertEqual(self.mac.services["Wi-Fi"], self.SERVERS)
        self.assertEqual(self.dg()["fixes"], 1)
        self.assertEqual(self.dg()["last_fix_service"], "Wi-Fi")
        self.mac.services["Wi-Fi"] = []                                   # VPN 断开：设回 empty
        ks.cmd_selfcheck()
        self.assertEqual(self.orig()["Wi-Fi"], [])
        self.assertEqual(self.mac.services["Wi-Fi"], self.SERVERS)
        self.assertEqual(self.dg()["fixes"], 2)
        self.mac.services["Wi-Fi"] = ["10.0.0.0"] + self.SERVERS
        ks.cmd_selfcheck()
        self.assertEqual(ks.cmd_config(["dns-guard", "off"]), 0)
        self.assertEqual(self.mac.services, {"Wi-Fi": ["10.0.0.0"], "USB LAN": ["192.0.2.1"]})
        self.assertFalse(os.path.exists(ks.DNS_ORIG_PATH))
        self.assertFalse(self.mac.has_block())

    def test_new_service(self):
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.mac.services["Thunderbolt Bridge"] = []
        self.mac.dhcp["Thunderbolt Bridge"] = []
        ks.cmd_selfcheck()
        self.assertEqual(self.orig()["Thunderbolt Bridge"], [])
        self.assertEqual(self.mac.services["Thunderbolt Bridge"], self.SERVERS)

    def test_change_servers_restores_first(self):
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.assertEqual(ks.cmd_config(["dns-guard", "on", "203.0.113.99"]), 0)
        self.assertEqual(self.orig(), {"Wi-Fi": [], "USB LAN": ["192.0.2.1"]})   # 旧地址没被当成原值
        self.assertEqual(self.mac.services["Wi-Fi"], ["203.0.113.99"])


class LanRulesOutdated(DnsCase):
    """开着开关从 0.4.1 升级：锚点里是条数相同的旧规则，自检要能换成新的（fix-killswitch-lan-inbound.md §5.2 B）。"""
    NEW = "pass out quick inet to <ks_lan> no state"
    OLD = "pass out quick inet from any to <ks_lan> flags S/SA keep state"

    def problems(self):
        return [p[0] for p in ks.check_rules(ks.load_allow())[0]]

    def test_only_old_rule_reported(self):
        self.assertNotIn("lan_rules_outdated", self.problems())
        self.mac.anchor[self.mac.anchor.index(self.NEW)] = self.OLD
        self.assertEqual(self.problems(), ["lan_rules_outdated"])
        self.mac.anchor = []                              # 整行缺失只由条数核对报
        self.assertEqual(self.problems(), ["rule_count_mismatch"])

    def test_selfcheck_replaces_old_rule_once(self):
        self.mac.anchor[self.mac.anchor.index(self.NEW)] = self.OLD
        ks.cmd_selfcheck()
        self.assertIn(self.NEW, self.mac.anchor)
        self.assertNotIn(self.OLD, self.mac.anchor)
        self.assertEqual(ks.read_status()["result"], "repaired")
        ks.cmd_selfcheck()
        self.assertEqual(ks.read_status()["result"], "ok")
        self.assertEqual(len([ln for ln in self.logs if "lan_rules_outdated" in ln]), 1)

    def test_dns_block_lines_not_mistaken(self):
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.assertTrue(self.mac.has_block())
        self.assertNotIn("lan_rules_outdated", self.problems())


class DnsServersEmpty(DnsCase):
    def test_first_on_shows_full_command(self):
        for lang in ("en", "zh"):
            with mock.patch.object(ks, "LANG", lang):
                with self.assertRaises(ks.KillswitchError) as cm:
                    ks.validate_dns_servers([], [])
                text = cm.exception.text()                # str() 固定是英文，按当前语言显示的是 text()
                self.assertIn("sudo {} config dns-guard on 1.1.1.1".format(ks.ROOT_CMD), text)
                self.assertNotIn("{", text)
                self.assertEqual("第一次打开" in text, lang == "zh")


class D10BlockResidue(DnsCase):
    def test_marker_missing_block_removed(self):
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        os.unlink(ks.DNS_APPLIED_PATH)
        self.mac.extra_scoped = ["fe80::1%en0"]          # 补建核对不过：不建标记
        ks.cmd_selfcheck()
        self.assertFalse(self.mac.has_block())
        self.assertIn("dns_rules_mismatch", " ".join(self.logs))
        self.assertFalse(os.path.exists(ks.DNS_APPLIED_PATH))
        self.assertEqual(self.dg()["problem"], "scutil")

    def test_marker_rebuilt_then_block(self):
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        os.unlink(ks.DNS_APPLIED_PATH)
        ks.cmd_selfcheck()                                # 撤拦截；核对通过、补建标记
        self.assertTrue(os.path.exists(ks.DNS_APPLIED_PATH))
        ks.cmd_selfcheck()                                # 下一轮按标记装回拦截
        self.assertTrue(self.mac.has_block())

    def test_guard_off_by_hand_block_removed(self):
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.cfg(enabled=False)                           # 开关被关（如 rollback 写设置后中断）
        ks.cmd_selfcheck()
        self.assertFalse(self.mac.has_block())
        self.assertEqual(self.mac.services, {"Wi-Fi": [], "USB LAN": ["192.0.2.1"]})


class D11Budget(DnsCase):
    def test_round_budget(self):
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        for i in range(4):
            self.mac.services["Svc {}".format(i)] = ["10.0.0.{}".format(i)]
        self.mac.cmd_cost = 3.0                           # 每次 networksetup 卡 3 s：整轮不超时、照样写状态
        start = self.mac.clock[0]
        before = int(self.mac.clock[0])
        ks.cmd_selfcheck()
        self.assertLessEqual(self.mac.clock[0] - start, 10.0)
        self.assertEqual(self.dg()["problem"], "budget")
        self.assertGreaterEqual(ks.read_status()["checked_at"], before)
        self.mac.cmd_cost = 1.0                           # 慢但不卡死：每轮做一部分，剩下的下一轮继续
        for _ in range(20):                               # 起点每 10 s（假时钟）轮换一档，20 轮足够轮遍
            start = self.mac.clock[0]
            ks.cmd_selfcheck()
            self.assertLessEqual(self.mac.clock[0] - start, 10.0)
        self.assertTrue(all(self.mac.services["Svc {}".format(i)] == self.SERVERS for i in range(4)))
        self.assertEqual(self.orig()["Svc 3"], ["10.0.0.{}".format(3)])

    def test_touch_status_during_activate(self):
        stamps = []
        real = ks.atomic_write

        def spy(path, data, mode):
            if path == ks.STATUS_PATH:
                stamps.append(self.mac.clock[0])
            return real(path, data, mode)
        self.mac.cmd_cost = 2.0
        with mock.patch.object(ks, "atomic_write", spy):
            self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        gaps = [b - a for a, b in zip(stamps, stamps[1:])]
        self.assertTrue(gaps and max(gaps) < 30, gaps)


class D12RestoreFailure(DnsCase):
    def setUp(self):
        DnsCase.setUp(self)
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.mac.set_fail.add("USB LAN")

    def test_off_keeps_orig(self):
        with self.assertRaises(ks.KillswitchError) as cm:   # 没全部恢复，不能说“恢复原状”
            ks.cmd_off()
        self.assertEqual(cm.exception.code, "off_dns")
        self.assertIn("USB LAN", cm.exception.text())       # 给出手工恢复命令
        self.assertEqual(ks.read_intent(), "off")
        self.assertTrue(os.path.exists(ks.DNS_ORIG_PATH))
        self.assertEqual(self.mac.services["Wi-Fi"], [])
        self.assertEqual(self.dg()["problem"], "restore_pending")
        self.mac.set_fail.clear()
        ks.cmd_selfcheck()                                # 下一轮继续恢复
        self.assertFalse(os.path.exists(ks.DNS_ORIG_PATH))
        self.assertEqual(self.mac.services["USB LAN"], ["192.0.2.1"])

    def test_uninstall_refuses(self):
        with self.assertRaises(ks.KillswitchError) as cm:
            ks.cmd_uninstall()
        self.assertEqual(cm.exception.code, "dns_restore_incomplete")
        self.assertIn("-setdnsservers 'USB LAN' 192.0.2.1", cm.exception.text())
        self.assertTrue(os.path.exists(ks.DNS_ORIG_PATH))
        self.assertTrue(os.path.exists(ks.ALLOW_PATH))

    def test_rollback_refuses(self):
        self.write(ks.PREV_PATH, "x = 1\n")
        self.write(ks.ROOT_CMD, "y = 2\n")
        with self.assertRaises(ks.KillswitchError) as cm:
            ks.cmd_rollback()
        self.assertEqual(cm.exception.code, "dns_restore_incomplete")
        self.assertEqual(self.rd(ks.ROOT_CMD), "y = 2\n")
        self.assertFalse(self.mac.has_block())

    def test_dns_guard_off_reports(self):
        with self.assertRaises(ks.KillswitchError) as cm:
            ks.cmd_config(["dns-guard", "off"])
        self.assertEqual(cm.exception.code, "dns_restore_incomplete")


class D11RestoreSlow(DnsCase):
    def test_slow_restore_progresses(self):
        # 评审第 1 轮：恢复命令慢到一轮只做得完一个服务时，多轮后也要全部恢复（恢复好的从记录里去掉）
        for i in range(4):
            self.mac.services["Svc {}".format(i)] = ["10.0.0.{}".format(i)]
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.cfg(enabled=False)
        self.mac.cmd_cost = 1.8
        for _ in range(12):
            start = self.mac.clock[0]
            ks.cmd_selfcheck()
            self.assertLessEqual(self.mac.clock[0] - start, 10.0)
        self.assertFalse(os.path.exists(ks.DNS_ORIG_PATH))
        self.assertEqual(self.mac.services["Svc 3"], ["10.0.0.{}".format(3)])
        self.assertEqual(self.mac.services["Wi-Fi"], [])


class D12Rollback(DnsCase):
    def test_block_left_refuses(self):
        # 评审第 1 轮：撤拦截的重装失败时，不能带着拦截行换成认不出它的旧版
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.write(ks.PREV_PATH, "x = 1\n")
        self.write(ks.ROOT_CMD, "y = 2\n")
        real = self.mac.run

        def failing(cmd, check=False, timeout=None):
            if cmd[:4] == [ks.PFCTL, "-o", "none", "-a"]:
                return 1, "pfctl: failed"
            return real(cmd, check, timeout)
        ks.run = failing
        with self.assertRaises(ks.KillswitchError) as cm:
            ks.cmd_rollback()
        self.assertEqual(cm.exception.code, "rollback_block_left")
        self.assertEqual(self.rd(ks.ROOT_CMD), "y = 2\n")
        self.assertEqual(self.mac.services["Wi-Fi"], [])     # 查号台照样恢复了

    def test_cmd_on_rescans_when_child_failed(self):
        self.cfg()
        ks.scan_clash_child = lambda: {"error": "timeout"}
        self.assertEqual(ks.cmd_on(), 0)
        self.assertTrue(ks.dns_guard_config()[0])           # 偶发读取失败不把保护关掉
        self.assertTrue(self.mac.has_block())

    def test_no_prev_or_bad_prev(self):
        self.write(ks.ROOT_CMD, "y = 2\n")
        with self.assertRaises(ks.KillswitchError) as cm:
            ks.cmd_rollback()
        self.assertEqual(cm.exception.code, "rollback_no_prev")
        self.write(ks.PREV_PATH, "def broken(:\n")
        with self.assertRaises(ks.KillswitchError) as cm:
            ks.cmd_rollback()
        self.assertEqual(cm.exception.code, "rollback_prev_bad")
        self.assertEqual(self.rd(ks.ROOT_CMD), "y = 2\n")
        self.assertEqual(self.mac.sets(), [])

    def test_success(self):
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.write(ks.PREV_PATH, "x = 1\n")
        self.write(ks.ROOT_CMD, "y = 2\n")
        self.assertEqual(ks.cmd_rollback(), 0)
        self.assertEqual(self.rd(ks.ROOT_CMD), "x = 1\n")
        self.assertEqual(self.rd(ks.NEXT_PATH), "y = 2\n")
        self.assertEqual(self.mac.services, {"Wi-Fi": [], "USB LAN": ["192.0.2.1"]})
        self.assertFalse(self.mac.has_block())
        self.assertFalse(ks.dns_guard_config()[0])
        self.assertIn([ks.LAUNCHCTL, "kickstart", "-k", "system/" + ks.LAUNCHD_LABEL], self.mac.calls)


# ———————————————————————— 放行名单的说明（方案 feature-allow-notes.md §8 第 1、2、6 条）————————————————————————

class D13KeepPublic(DnsCase):
    """别的工具（如 Clash Verge 的“DNS 设置”）维持自己的公网查号台：走 Clash 网卡的留着不改回，避免每 10 s 来回拉锯。"""
    VERGE = ["203.0.113.114", "203.0.113.223"]

    def on(self):
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.n_sets = len(self.mac.sets())

    def test_public_list_kept_and_restored(self):
        self.on()
        self.mac.services["Wi-Fi"] = list(self.VERGE)
        ks.cmd_selfcheck()
        ks.cmd_selfcheck()
        self.assertEqual(self.mac.services["Wi-Fi"], self.VERGE)
        self.assertEqual(len(self.mac.sets()), self.n_sets)          # 一次都没改回
        self.assertEqual(self.orig()["Wi-Fi"], self.VERGE)          # 记成原值，关保护时恢复它
        self.assertEqual(self.dg()["fixes"], 0)
        self.assertEqual(self.dg()["problem"], "")
        self.assertEqual(sum("dns-guard: kept Wi-Fi" in ln for ln in self.logs), 1)   # 只在值变时记一次
        self.assertEqual(self.dg()["kept"], 1)
        self.mac.services["Wi-Fi"] = ["192.0.2.99"]   # 关之前换成别的值：恢复真的执行了，才会回到 VERGE
        ks.dns_orig_write(dict(self.orig(), **{"Wi-Fi": self.VERGE}))
        self.assertEqual(ks.cmd_config(["dns-guard", "off"]), 0)
        self.assertEqual(self.mac.services["Wi-Fi"], self.VERGE)
        self.assertIn([ks.NETWORKSETUP, "-setdnsservers", "Wi-Fi"] + self.VERGE, self.mac.sets())

    def test_overlap_not_stripped(self):
        self.on()
        self.mac.services["Wi-Fi"] = self.VERGE + [self.SERVERS[0]]   # 列表里恰好有保护的一个地址
        ks.cmd_selfcheck()
        self.assertEqual(self.orig()["Wi-Fi"], self.VERGE + [self.SERVERS[0]])
        self.assertEqual(len(self.mac.sets()), self.n_sets)

    def test_unsafe_lists_reset(self):
        self.on()
        self.mac.route_by_ip["203.0.113.99"] = "en0"
        for bad in (["203.0.113.114", "10.0.0.0"],          # 混了内网
                    ["198.51.100.87"],                         # 在放行名单里，不进 TUN
                    ["203.0.113.99"],                          # 路由不走 Clash 网卡
                    ["2001:db8::53"],                          # IPv6 不放
                    []):                                       # 空 = 交给 DHCP，会用回内网查号台
            self.mac.services["Wi-Fi"] = list(bad)
            ks.cmd_selfcheck()
            self.assertEqual(self.mac.services["Wi-Fi"], self.SERVERS, bad)

    def test_scutil_accepts_public(self):
        self.on()
        self.mac.services["Wi-Fi"] = list(self.VERGE)
        accept = ks.DnsAccept(self.SERVERS, "utun1024", ["198.51.100.87"])
        self.assertFalse(ks.dns_scutil_check(self.SERVERS)[0])
        self.assertTrue(ks.dns_scutil_check(self.SERVERS, accept)[0])
        self.mac.extra_scoped = ["fe80::1%en0"]
        self.assertFalse(ks.dns_scutil_check(self.SERVERS, accept)[0])

    def test_activate_ok_when_other_tool_rewrites(self):
        real_set = self.mac.run

        def run(cmd, check=False, timeout=None):
            rc, out = real_set(cmd, check, timeout)
            if cmd[:2] == [ks.NETWORKSETUP, "-setdnsservers"] and cmd[2] == "Wi-Fi" and cmd[3:] != ["empty"]:
                self.mac.services["Wi-Fi"] = list(self.VERGE)   # 别的工具紧跟着改回它的公网列表
            return rc, out
        ks.run = run
        self.assertEqual(ks.cmd_config(["dns-guard", "on"] + self.SERVERS), 0)
        self.assertTrue(os.path.exists(ks.DNS_APPLIED_PATH))

    def test_reordered_servers_are_ours(self):
        self.on()
        before = self.orig()["Wi-Fi"]
        self.mac.services["Wi-Fi"] = list(reversed(self.SERVERS))   # 同一组地址、顺序不同
        ks.cmd_selfcheck()
        self.assertEqual(self.orig()["Wi-Fi"], before)               # 不能被剔成空列表
        self.assertEqual(len(self.mac.sets()), self.n_sets)
        self.assertEqual(self.dg()["kept"], 0)

    def test_no_device_rejects(self):
        self.assertFalse(ks.DnsAccept(self.SERVERS, None, []).ok(self.VERGE))
        self.assertFalse(ks.DnsAccept(self.SERVERS, "", []).ok(self.VERGE))

    def test_strip_rule(self):
        self.assertEqual(ks.dns_strip(["a", "x"], ["x", "y"]), ["a", "x"])
        self.assertEqual(ks.dns_strip(["a", "x", "y"], ["x", "y"]), ["a"])


class R1ReloadRefreshesList(DnsCase):
    """方案 feature-reload-list-refresh §8：reload 写完 allow.json 后，状态文件的 allow 字段当场更新，其余字段不动。"""

    def reload(self, data, changed, sources_changed):
        with mock.patch.object(ks, "clash_settings", lambda: None), \
                mock.patch.object(ks, "_plan_reload", lambda before: (data, None, changed, sources_changed)), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            rc = ks.cmd_reload(interactive=False)
        return rc, out.getvalue()

    def status(self):
        with open(ks.STATUS_PATH, encoding="utf-8") as fh:
            return json.load(fh)

    def test_notes_only_refreshes_allow(self):
        before = self.status()
        data = {"device": "utun1024", "ips": ["198.51.100.87"], "sources": {},
                "notes": {"198.51.100.87": {"note": "exit"}}}
        rc, out = self.reload(data, changed=False, sources_changed=True)
        self.assertEqual(rc, 0)
        self.assertIn("clash-killswitch list", out)
        after = self.status()
        self.assertEqual(after["allow"][0]["note"], "exit")
        for key in set(before) - {"allow"}:   # 规则是否生效、自检时间、查号码保护计数都留给自检写
            self.assertEqual(after[key], before[key], key)
        self.assertTrue(any("status allow refreshed after reload count=1" in ln for ln in self.logs))

    def test_address_change_refreshes_allow(self):
        data = {"device": "utun1024", "ips": ["198.51.100.87", "203.0.113.9"], "sources": {}, "notes": {}}
        rc, _ = self.reload(data, changed=True, sources_changed=False)
        self.assertEqual(rc, 0)
        self.assertEqual([e["ip"] for e in self.status()["allow"]], ["198.51.100.87", "203.0.113.9"])

    def test_no_status_file_not_created(self):
        os.remove(ks.STATUS_PATH)
        data = {"device": "utun1024", "ips": ["198.51.100.87"], "sources": {}, "notes": {}}
        rc, _ = self.reload(data, changed=False, sources_changed=True)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(ks.STATUS_PATH))

    def test_refresh_failure_does_not_fail_reload(self):
        data = {"device": "utun1024", "ips": ["198.51.100.87"], "sources": {}, "notes": {}}
        with mock.patch.object(ks, "read_status", side_effect=OSError("boom")):
            rc, _ = self.reload(data, changed=False, sources_changed=True)
        self.assertEqual(rc, 0)
        self.assertTrue(any("status allow refresh failed" in ln for ln in self.logs))


class N1NodeNames(unittest.TestCase):
    def test_shared_ip_and_order(self):
        text = ("proxies:\n- name: a\n  server: 203.0.113.4\n  servername: x.example\n- type: ss\n  server: 203.0.113.4\n"
                "  plugin-opts:\n    name: nested\n  name: b\n- name: c\n  server: 203.0.113.8/32\nrules:\n- name: z\n")
        self.assertEqual(ks.parse_node_names(text), {"203.0.113.4": ["a", "b"], "203.0.113.8": ["c"]})
        self.assertEqual(ks.parse_node_names(SAMPLE_YAML), {"198.51.100.87": ["node-a"], "198.51.100.40": ["node-b"]})

    def test_nested_keys_after_real_ones(self):
        text = ("proxies:\n  - name: a\n    server: 203.0.113.4\n    plugin-opts:\n      name: nested\n"
                "      server: 203.0.113.9\n")
        self.assertEqual(ks.parse_node_names(text), {"203.0.113.4": ["a"]})

    def name(self, raw):
        return ks.parse_node_names("proxies:\n  - name: {}\n    server: 203.0.113.4\n".format(raw)).get("203.0.113.4")

    def test_quotes_comments_escapes(self):
        self.assertEqual(self.name("a b # 注释"), ["a b"])
        self.assertEqual(self.name("'it''s # 1'  # 注释"), ["it's # 1"])
        self.assertEqual(self.name(r'"a \"q\" \\ \x41\u4e2d\U0001F1FA"'), ['a "q" \\ A中\U0001F1FA'])
        self.assertEqual(self.name(r'"a \UFFFFFFFF \u12"'), [r"a \UFFFFFFFF \u12"])   # 越界、位数不足：原文保留
        self.assertEqual(self.name(r'"\ud83c x"'), ["x"])   # 单个代理字符写不进 UTF-8 文件
        self.assertIsNone(self.name("# 只有注释"))

    def test_untrusted_characters(self):
        self.assertEqual(self.name("中转机；网站;服务器\u202e\t x"), ["中转机 网站 服务器 x"])

    def test_nothing_to_read(self):
        for text in ("", "proxies: []\n", "proxies: [{name: a, server: 203.0.113.4}]\n",
                     "proxies:\n  - {name: a, server: 203.0.113.4}\n",
                     "proxies:\n  - name: a\n    server: node.example.com\n", "proxies:\n  - name: a\n"):
            self.assertEqual(ks.parse_node_names(text), {}, text)


class N2AllowNotes(unittest.TestCase):
    def test_sources_of_notes(self):
        extra = [entry("192.0.2.169", True, "VPN"), entry("203.0.113.4", True, "旧备注"),
                 entry("192.0.2.90", False, "停用的备注")]
        allow, _, _ = ks.merge_allow(["198.51.100.40"], ["192.0.2.169", "192.0.2.221"], extra)
        out = ks.allow_notes(allow, {"198.51.100.40": ["a", "b"], "192.0.2.221": ["不是节点来源"]},
                             {"198.51.100.40": "中转机", "203.0.113.4": "新说明"}, extra)
        self.assertEqual(out["198.51.100.40"], {"note": "中转机", "node_names": "a, b", "node_count": 2})
        self.assertEqual(out["192.0.2.169"]["note"], "VPN")        # 同时在直连名单里，备注不能丢
        self.assertEqual(out["203.0.113.4"]["note"], "新说明")      # config note 优先于额外名单备注
        self.assertEqual(out["192.0.2.221"], {"note": "", "node_names": "", "node_count": 0})
        self.assertNotIn("192.0.2.90", out)
        extra[0]["enabled"] = False
        out = ks.allow_notes({"192.0.2.169": {"kind": "clash_direct", "note": ""}}, {}, {}, extra)
        self.assertEqual(out["192.0.2.169"]["note"], "")           # 停用条目的备注不取

    def test_truncated(self):
        out = ks.allow_notes({"203.0.113.4": {"kind": "node", "note": ""}}, {"203.0.113.4": ["n" * 50] * 5}, {}, [])
        text = out["203.0.113.4"]["node_names"]
        self.assertEqual((len(text), text[-1], out["203.0.113.4"]["node_count"]), (ks.NOTE_MAX_CHARS, "…", 5))

    def test_allow_entries_with_notes(self):
        data = {"ips": ["198.51.100.87"], "sources": {}, "notes": {
            "198.51.100.87": {"note": "x", "node_names": "a", "node_count": 1, "junk": 1}}}
        self.assertEqual(ks.allow_entries(data), [{"ip": "198.51.100.87", "source": "", "note": "x",
                                                   "node_names": "a", "node_count": 1}])
        empty = {"ip": "198.51.100.87", "source": "", "note": "", "node_names": "", "node_count": 0}
        for bad in ({}, {"198.51.100.87": "字符串"}, {"198.51.100.87": {"node_count": "2", "note": None}}):
            self.assertEqual(ks.allow_entries(dict(data, notes=bad)), [empty], bad)
        self.assertEqual(ks.allow_entries(dict(data, notes=["列表"])), [{"ip": "198.51.100.87", "source": ""}])


if __name__ == "__main__":
    unittest.main()
