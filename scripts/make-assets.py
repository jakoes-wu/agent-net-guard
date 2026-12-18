#!/usr/bin/env python3
"""生成 README 演示动画 docs/assets/demo.gif 与分享预览图 docs/assets/social-preview.png。

前置条件：
  - 在 macOS 上运行：字体固定用 /System/Library/Fonts/Menlo.ttc 与 Helvetica.ttc，找不到就报错退出，
    不回落到其它字体——换字体会让图片尺寸和排版悄悄变化。
  - Python 3.9+，已安装 Pillow（pip install Pillow）；有 /usr/bin/python3（运行被复制出去的看门狗）。不需要网络。
  - 从仓库任意目录运行均可：用本仓库 src/ 下的包和 tests/fakectl.py 假控制接口，输出默认写到仓库的 docs/assets/。

做法（方案 docs/feature/feature-public-release.md §10 Q2：演示用打桩的真实命令输出）：
  在临时目录里建 HOME 和假 claude、codex，真实运行 agent-net-guard-setup install-shim 与复制出去的包装脚本 claude、codex；
  Clash 控制接口由 tests/fakectl.py 假扮（TUN 关闭）；clash-killswitch status 在进程内运行，只把状态文件路径
  换成临时目录里的示例文件（真实路径是 root 写的 /var/run/clash-killswitch.status）。
  输出里只把临时 HOME 的路径换成虚构的 /Users/you（不用 ~：双引号里的 ~ 不展开，照抄会错），
  status 末行三条命令提示按原输出里的四个空格拆成三行，其余原样保留。不碰真实的 Clash、断网开关与 ~/.config。
"""

import argparse
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MONO_FONT = "/System/Library/Fonts/Menlo.ttc"
SANS_FONT = "/System/Library/Fonts/Helvetica.ttc"
WRAP = 100   # 终端宽度（字符）；更长的输出行折到下一行，不截断

# 终端配色：深色背景，提示符绿色、注释灰色、输出浅色、报错红色。
BG = (30, 30, 46)
FG = (205, 214, 244)
PROMPT = (166, 227, 161)
COMMENT = (127, 132, 156)
ERROR = (243, 139, 168)
TITLE_BAR = (49, 50, 68)

EXAMPLES = """examples:
  make-assets.py                         write docs/assets/demo.gif and social-preview.png
  make-assets.py --out /tmp/assets       write the two images to another directory
  make-assets.py --print                 only print the captured terminal session
"""


def capture_session():
    """在临时 HOME 中运行演示命令，返回 [(命令或注释, [(颜色, 输出行)])]。"""
    tmp = tempfile.mkdtemp(prefix="ncg-assets-")
    ctl = None
    try:
        home = os.path.join(tmp, "home")
        fakebin = os.path.join(tmp, "fakebin")
        os.makedirs(home)
        os.makedirs(fakebin)
        with open(os.path.join(fakebin, "claude"), "w") as fh:
            fh.write("#!/bin/sh\necho 'claude would start here'\n")
        os.chmod(os.path.join(fakebin, "claude"), 0o755)
        with open(os.path.join(fakebin, "codex"), "w") as fh:
            fh.write("#!/bin/sh\necho 'codex would start here'\n")
        os.chmod(os.path.join(fakebin, "codex"), 0o755)
        shim = os.path.join(home, ".local", "share", "agent-net-guard", "bin")
        env = {"HOME": home, "PATH": os.pathsep.join([shim, fakebin, "/usr/bin", "/bin", "/usr/sbin", "/sbin"]),
               "PYTHONPATH": os.path.join(ROOT, "src"), "LC_ALL": "en_US.UTF-8", "AGENT_NET_GUARD_LANG": "en"}

        def clean(text):
            return text.rstrip("\n").replace(home, "/Users/you").splitlines()

        def run(args, color=FG):
            proc = subprocess.run(args, env=env, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  universal_newlines=True, stdin=subprocess.DEVNULL)
            return [(color, line) for line in clean(proc.stdout)]

        session = [("# pipx install agent-net-guard", [])]
        session.append(("agent-net-guard-setup install-shim",
                        run([sys.executable, "-m", "agent_net_guard.setup_cmd", "install-shim"])))

        # 假 Clash 控制接口：TUN 被误关
        sock, state = os.path.join(tmp, "ctl.sock"), os.path.join(tmp, "state.json")
        with open(state, "w") as fh:
            json.dump({"configs": {"mode": "rule", "tun": {"enable": False, "device": "utun1024"}},
                       "proxies": {"GLOBAL": {"type": "Selector", "now": "node-a"}, "node-a": {"type": "Vless"}},
                       "connections": []}, fh)
        ctl = subprocess.Popen(["/usr/bin/python3", os.path.join(ROOT, "tests", "fakectl.py"), "--sock", sock,
                                "--state", state, "--log", os.path.join(tmp, "ctl.log")])
        for _ in range(50):
            if os.path.exists(sock):
                break
            time.sleep(0.05)
        env["AGENT_NET_GUARD_SOCK"] = sock
        session.append(("# Clash TUN was switched off by mistake", []))
        session.append(("claude", run(["claude"], ERROR)))
        session.append(("codex", run(["codex"], ERROR)))

        # clash-killswitch status：在进程内运行，状态文件换成示例
        status = os.path.join(tmp, "killswitch.status")
        with open(status, "w") as fh:
            json.dump({"intent": "on", "result": "ok", "reason": "", "allow_count": 5, "device": "utun1024",
                       "clash_config": "ok", "checked_at": int(time.time()) - 4}, fh)
        sys.path.insert(0, os.path.join(ROOT, "src"))
        from agent_net_guard import killswitch_status
        killswitch_status.STATUS_PATH = status
        killswitch_status.LANG = "en"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            killswitch_status.main(["status"])
        lines = [part for line in clean(out.getvalue()) for part in line.split("    ") if part]
        # 上次自检的时刻随运行时间变化，固定成示例时刻，避免每次生成的图都不一样
        lines = [("Last self-check: 2026-12-17 09:30:04 (4 s ago)" if line.startswith("Last self-check:") else line)
                 for line in lines]
        session.append(("# optional: the killswitch blocks every app if Clash goes away", []))
        session.append(("clash-killswitch status", [(FG, line) for line in lines]))
        return session
    finally:
        if ctl is not None:
            ctl.terminate()
            ctl.wait()
        shutil.rmtree(tmp)


def wrapped(session):
    """把输出行按 WRAP 折行，返回与 session 同结构的新列表。"""
    out = []
    for command, output in session:
        lines = []
        for color, text in output:
            parts = textwrap.wrap(text, WRAP, subsequent_indent="  ", drop_whitespace=False) or [""]
            lines.extend((color, part.rstrip()) for part in parts)
        out.append((command, lines))
    return out


def load_fonts():
    for path in (MONO_FONT, SANS_FONT):
        if not os.path.exists(path):
            sys.exit("font not found: {} (this script runs on macOS only, see -h)".format(path))
    from PIL import ImageFont
    return (ImageFont.truetype(MONO_FONT, 15), ImageFont.truetype(SANS_FONT, 64), ImageFont.truetype(SANS_FONT, 30),
            ImageFont.truetype(MONO_FONT, 21))


def make_gif(session, out_path, mono):
    from PIL import Image, ImageDraw

    width, line_h, pad, top = 940, 21, 18, 34
    rows = sum(1 + len(output) for _, output in session)
    height = top + pad * 2 + rows * line_h
    lines = []  # 已经显示的 (颜色, 文本)
    frames, durations = [], []

    def render(cursor_text=None):
        image = Image.new("RGB", (width, height), BG)
        draw = ImageDraw.Draw(image)
        draw.rectangle([0, 0, width, top - 8], fill=TITLE_BAR)
        for i, color in enumerate(((243, 139, 168), (249, 226, 175), (166, 227, 161))):
            draw.ellipse([14 + i * 20, 9, 26 + i * 20, 21], fill=color)
        y = top + pad
        shown = lines + ([cursor_text] if cursor_text else [])
        for color, text in shown:
            if color == PROMPT:
                draw.text((pad, y), "$", font=mono, fill=PROMPT)
                draw.text((pad + 18, y), text, font=mono, fill=FG)
            else:
                draw.text((pad, y), text, font=mono, fill=color)
            y += line_h
        return image

    def add(image, ms):
        frames.append(image)
        durations.append(ms)

    add(render(), 600)
    for command, output in session:
        is_comment = command.startswith("#")
        color = COMMENT if is_comment else PROMPT
        # 逐字出现，每 2 个字符一帧；注释整行出现。
        if not is_comment:
            for end in range(2, len(command) + 2, 2):
                add(render((color, command[:end] + "_")), 45)
        lines.append((color, command))
        add(render(), 500 if not is_comment else 1400)
        if output:
            lines.extend(output)
            add(render(), 2400)
    add(render(), 4000)
    # 所有帧共用末帧的调色板：末帧含全部颜色（红色报错、绿色提示符），各帧单独取色会让彩色元素变灰。
    palette = frames[-1].convert("P", palette=Image.ADAPTIVE, colors=64)
    palette_frames = [frame.quantize(palette=palette) for frame in frames]
    palette_frames[0].save(out_path, save_all=True, append_images=palette_frames[1:], duration=durations,
                           loop=0, optimize=True, disposal=1)


def make_social(out_path, mono, title_font, tagline_font):
    """分享预览图：链接被分享到 X、Reddit、Slack 时显示的缩略图，字号要大到缩略图里也看得清。"""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (1280, 640), BG)
    draw = ImageDraw.Draw(image)
    draw.text((80, 70), "agent-net-guard", font=title_font, fill=FG)
    draw.text((82, 155), "Claude Code and Codex reach the internet only through Clash (macOS)", font=tagline_font,
              fill=COMMENT)
    box = [80, 260, 1200, 440]
    draw.rounded_rectangle(box, radius=14, fill=(24, 24, 37), outline=TITLE_BAR, width=2)
    y = box[1] + 32
    draw.text((box[0] + 32, y), "$", font=mono, fill=PROMPT)
    draw.text((box[0] + 58, y), "claude", font=mono, fill=FG)
    for text in ("[agent-net-guard] network is not compliant, claude was not started:", "  - Clash TUN is off"):
        y += 44
        draw.text((box[0] + 32, y), text, font=mono, fill=ERROR)
    draw.text((82, 500), "github.com/jakoes-wu/agent-net-guard", font=tagline_font, fill=PROMPT)
    image.save(out_path, optimize=True)


def main():
    parser = argparse.ArgumentParser(
        description="Generate docs/assets/demo.gif and docs/assets/social-preview.png from real agent-net-guard "
                    "commands run against a fake Clash controller in a temporary HOME (macOS, needs Pillow).",
        epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=os.path.join(ROOT, "docs", "assets"),
                        help="output directory (default: docs/assets in this repository)")
    parser.add_argument("--print", dest="print_only", action="store_true",
                        help="print the captured session and exit without drawing")
    args = parser.parse_args()

    session = wrapped(capture_session())
    if args.print_only:
        for command, output in session:
            print(command if command.startswith("#") else "$ " + command)
            for _, line in output:
                print(line)
        return 0
    if importlib.util.find_spec("PIL") is None:
        sys.exit("Pillow is required: pip install Pillow")
    mono, title_font, tagline_font, social_mono = load_fonts()
    os.makedirs(args.out, exist_ok=True)
    gif = os.path.join(args.out, "demo.gif")
    png = os.path.join(args.out, "social-preview.png")
    make_gif(session, gif, mono)
    make_social(png, social_mono, title_font, tagline_font)
    print("wrote {} ({} KB)".format(gif, os.path.getsize(gif) // 1024))
    print("wrote {} ({} KB)".format(png, os.path.getsize(png) // 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
