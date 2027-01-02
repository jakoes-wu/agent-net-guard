"""agent-net-guard-setup：把看门狗装成独立脚本、导出断网开关的 root 文件、设置输出语言。

前置条件：macOS；由 pipx / pip 安装后的入口调用（普通用户，不需要 sudo）。
职责边界（方案 docs/feature/feature-public-release.md §5.1 C、D、H）：
  - install-shim：用户名单 ~/.config/agent-net-guard/programs 不存在时用包里的默认名单生成；把默认名单复制成 DIR 里的
    programs.default（644），guard.py、killswitch_status.py 分别复制成 agent-net-guard、clash-killswitch（755），
    再把 data/agent-shim 按名单复制成各程序名（755，--programs 可选其中几个）。复制而不是链接：DIR 里的副本由系统自带的 /usr/bin/python3 直接运行，
    pipx 所用的 Python 被升级或清理时闸门不受影响。本命令自己不会被复制进 DIR，所以不会被 DIR 里的副本遮住。
  - killswitch-files：把三个 root 文件复制到 --out 目录，打印 sha256 与后续 sudo 步骤；本命令不调 sudo。
  - lang：显示或设置用户侧输出语言（~/.config/agent-net-guard/lang）。root 程序的语言另用
    sudo killswitch-root config set-lang 设置。
不改用户的 shell 启动文件，不碰断网开关的任何已装文件。
"""

import argparse
import hashlib
import os
import pwd
import shlex
import shutil
import sys
import time

from . import __version__
from . import guard

PKG_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SHIM_DIR = os.path.expanduser("~/.local/share/agent-net-guard/bin")
LANG_ENV = "AGENT_NET_GUARD_LANG"
LANG_FILE = os.path.expanduser("~/.config/agent-net-guard/lang")
ROOT_CMD = "/usr/local/libexec/clash-killswitch/killswitch-root"
STAGING = "/usr/local/libexec/clash-killswitch.staging"

# DIR 里的文件名 → 包内来源（相对 PKG_DIR）、权限。来源取包目录，不经 PATH 查找。
# 包装脚本是同一份文件，按装成的名字区分守护对象；装哪些名字取自用户名单（方案 feature-program-table.md §5.1 C）。
WRAPPER_SRC = "data/agent-shim"
DEFAULT_PROGRAMS_SRC = "data/" + guard.DEFAULT_PROGRAMS_NAME
# 顺序有意义，不要调换：升级时新开的会话随时可能用到这些文件。先放默认名单，新看门狗上位时它已在；
# 看门狗排在各包装之前，新包装上位时新看门狗已在（各包装在 cmd_install_shim 里排在这三项之后）。
SHIM_FILES = (
    (guard.DEFAULT_PROGRAMS_NAME, DEFAULT_PROGRAMS_SRC, 0o644),
    ("agent-net-guard", "guard.py", 0o755),
    ("clash-killswitch", "killswitch_status.py", 0o755),
)
# 0.1.0（claude-net-guard）的缺省包装目录：仍在 PATH 里时，旧包装脚本会排在前面接管 claude，codex 不受管。
LEGACY_SHIM_DIR = os.path.expanduser("~/.local/share/claude-net-guard/bin")
KILLSWITCH_FILES = ("killswitch-root", "install-root.sh", "io.github.jakoes-wu.clash-killswitch.plist")

MSGS = {
    "desc": ("Set up agent-net-guard: install the wrappers for the guarded programs, export the killswitch files, "
             "choose the language.",
             "agent-net-guard 安装工具：装受守护程序的包装脚本、导出断网开关文件、选择输出语言。"),
    "epilog": ("Examples:\n"
               "  agent-net-guard-setup install-shim                 # into ~/.local/share/agent-net-guard/bin\n"
               "  agent-net-guard-setup install-shim --dir ~/bin\n"
               "  agent-net-guard-setup install-shim --programs claude  # only the claude wrapper\n"
               "  agent-net-guard-setup install-shim --check         # are the installed copies up to date?\n"
               "  agent-net-guard-setup killswitch-files --out ~/ks  # then follow the printed sudo steps\n"
               "  agent-net-guard-setup lang zh                      # Chinese output; lang en for English\n"
               "  agent-net-guard-setup lang                         # show the current language",
               "示例：\n"
               "  agent-net-guard-setup install-shim                 # 装到 ~/.local/share/agent-net-guard/bin\n"
               "  agent-net-guard-setup install-shim --dir ~/bin\n"
               "  agent-net-guard-setup install-shim --programs claude  # 只装 claude 包装\n"
               "  agent-net-guard-setup install-shim --check         # 核对已装副本是否最新\n"
               "  agent-net-guard-setup killswitch-files --out ~/ks  # 然后照打印的 sudo 步骤安装\n"
               "  agent-net-guard-setup lang zh                      # 中文输出；lang en 改回英文\n"
               "  agent-net-guard-setup lang                         # 显示当前语言"),
    "help_shim": ("copy the wrappers for the guarded programs, the default program list and the two guard scripts "
                  "into DIR; create ~/.config/agent-net-guard/programs if it is missing",
                  "把受守护程序的包装脚本、默认名单和两个闸门脚本复制到 DIR；~/.config/agent-net-guard/programs "
                  "不存在时生成它"),
    "help_programs": ("comma-separated programs to wrap (default: every program in ~/.config/agent-net-guard/programs)",
                      "要包装的程序，逗号分隔（默认：~/.config/agent-net-guard/programs 里的全部程序）"),
    "bad_programs": ("--programs only accepts: {known}: {v}", "--programs 只接受：{known}：{v}"),
    "programs_empty": ("no program to wrap: {path} and the default list have no valid entry",
                       "没有可包装的程序：{path} 和默认名单里都没有有效项"),
    "programs_created": ("created the program list {path}", "已生成程序名单 {path}"),
    "programs_skipped": ("{path} line {n} ignored: {reason}", "{path} 第 {n} 行已忽略：{reason}"),
    "programs_missing": ("{path}: missing; run agent-net-guard-setup install-shim to create it",
                         "{path}：不存在；运行 agent-net-guard-setup install-shim 生成"),
    "reason.bad_name": ("not a valid name (lowercase letters, digits, . _ - only)",
                        "名字不合法（只能用小写字母、数字和 . _ -）"),
    "reason.reserved": ("reserved name (a guard file, a system command, or a backup / temporary file name)",
                        "保留名字（闸门自己的文件、系统命令，或备份 / 临时文件名）"),
    "reason.duplicate": ("listed twice", "重复"),
    "reason.bad_resume": ("the resume command is too long or has control characters", "续接命令过长或含控制字符"),
    "help_dir": ("target directory (default {d})", "目标目录（默认 {d}）"),
    "help_check": ("only compare DIR with the package (sha256); exit 1 if they differ",
                   "只按 sha256 比对 DIR 与包里的文件，不一致退出 1"),
    "help_ks": ("copy the three killswitch root files into --out and print the install steps",
                "把断网开关的三个 root 文件复制到 --out 并打印安装步骤"),
    "help_out": ("output directory (created if missing)", "输出目录（不存在就新建）"),
    "help_lang": ("show or set the output language (en / zh)", "显示或设置输出语言（en / zh）"),
    "backup": ("backed up {path} -> {bak}", "已备份 {path} -> {bak}"),
    "installed": ("installed {path}", "已安装 {path}"),
    "path_hint": ("Put {d} first on PATH, before the directories of the real programs, for example in ~/.zshrc:\n"
                  "  export PATH=\"{d}:$PATH\"\nThen open a new terminal and run: agent-net-guard-setup install-shim --check",
                  "请把 {d} 放到 PATH 最前、排在真正程序所在目录之前，例如在 ~/.zshrc 里加：\n"
                  "  export PATH=\"{d}:$PATH\"\n然后新开终端，运行 agent-net-guard-setup install-shim --check 核对"),
    "check_ok": ("{path}: up to date", "{path}：已是最新"),
    "check_missing": ("{path}: missing", "{path}：不存在"),
    "check_diff": ("{path}: differs from the package", "{path}：与包里的不一致"),
    "check_fail": ("After installing or upgrading, run agent-net-guard-setup install-shim again.",
                   "安装或升级后请重跑 agent-net-guard-setup install-shim。"),
    "check_path": ("Note: the first {prog} on PATH is {found}, not {want}; {prog} would start without the guard.",
                   "注意：PATH 里第一个 {prog} 是 {found}，不是 {want}；这样启动 {prog} 不经过闸门。"),
    "check_legacy": ("The 0.1.0 wrapper directory {d} is still on PATH; remove it from your shell startup file and "
                     "delete the directory.",
                     "0.1.0 的包装目录 {d} 仍在 PATH 里，请从 shell 启动文件里删掉它，并删除该目录。"),
    "ks_out": ("Exported to {d}:", "已导出到 {d}："),
    # 命令行里不带 # 说明：zsh -f 的交互模式不认注释，会把说明当成参数。sudo -v、reload 会等键盘输入，zsh -f 之后的行留在
    # 原来的 shell 里，所以这三条各自独占一步，不要与别的命令合并。
    "ks_steps": ("Install (or upgrade) the killswitch. Paste one numbered step at a time and wait for it to finish: lines pasted\n"
                 "after a command that asks for input are lost. You need the command line tools (xcode-select --install) and\n"
                 "Clash Verge Rev with TUN turned on.\n"
                 "\n"
                 "1. Open a clean shell:\n"
                 "     /bin/zsh -f\n"
                 "\n"
                 "2. Enter your password once:\n"
                 "     /usr/bin/sudo -v\n"
                 "\n"
                 "3. Copy the files to a root-owned staging directory:\n"
                 "     /usr/bin/sudo /bin/mkdir -p -m 755 /usr/local/libexec\n"
                 "     SRC={d}\n"
                 "     STG={stg}\n"
                 "     /usr/bin/sudo /bin/rm -rf $STG\n"
                 "     /usr/bin/sudo /bin/mkdir -m 755 $STG\n"
                 "     for f in install-root.sh killswitch-root io.github.jakoes-wu.clash-killswitch.plist; do\n"
                 "       /bin/cat $SRC/$f | /usr/bin/sudo /usr/bin/tee $STG/$f > /dev/null\n"
                 "     done\n"
                 "     /usr/bin/sudo /bin/chmod -N $STG/*\n"
                 "\n"
                 "4. Compare the hashes with the ones printed above. If any differs, stop here:\n"
                 "     /usr/bin/shasum -a 256 $STG/*\n"
                 "\n"
                 "5. Install. It worked only if you see \"Installed\". When upgrading, run this command, then type exit and skip\n"
                 "   the remaining steps; a killswitch that is on switches to the new rules by itself in about 10 seconds:\n"
                 "     /usr/bin/sudo /bin/sh $STG/install-root.sh\n"
                 "\n"
                 "6. First install only: say whose Clash Verge Rev to read:\n"
                 "     /usr/bin/sudo {cmd} config set-clash-user {user}\n"
                 "\n"
                 "7. Build the allow list, check it, then type yes:\n"
                 "     /usr/bin/sudo {cmd} reload\n"
                 "\n"
                 "8. Optional: turn the killswitch on:\n"
                 "     /usr/bin/sudo {cmd} on\n"
                 "\n"
                 "9. Check the result and leave the clean shell:\n"
                 "     clash-killswitch status\n"
                 "     exit",
                 "安装（或升级）断网开关。每次只粘贴一个编号里的命令，等它跑完再贴下一个：会等您输入的命令，后面一起贴进去的行会丢。\n"
                 "要先装好命令行工具（xcode-select --install），Clash Verge Rev 已打开 TUN。\n"
                 "\n"
                 "1. 开一个干净的终端环境：\n"
                 "     /bin/zsh -f\n"
                 "\n"
                 "2. 输一次开机密码：\n"
                 "     /usr/bin/sudo -v\n"
                 "\n"
                 "3. 把文件放进 root 所有的暂存目录：\n"
                 "     /usr/bin/sudo /bin/mkdir -p -m 755 /usr/local/libexec\n"
                 "     SRC={d}\n"
                 "     STG={stg}\n"
                 "     /usr/bin/sudo /bin/rm -rf $STG\n"
                 "     /usr/bin/sudo /bin/mkdir -m 755 $STG\n"
                 "     for f in install-root.sh killswitch-root io.github.jakoes-wu.clash-killswitch.plist; do\n"
                 "       /bin/cat $SRC/$f | /usr/bin/sudo /usr/bin/tee $STG/$f > /dev/null\n"
                 "     done\n"
                 "     /usr/bin/sudo /bin/chmod -N $STG/*\n"
                 "\n"
                 "4. 与上面打印的哈希逐个比对，有一个对不上就停在这里：\n"
                 "     /usr/bin/shasum -a 256 $STG/*\n"
                 "\n"
                 "5. 安装。看到“已安装”才算装好。升级的，跑完下面这条、看到“已安装”后输入 exit 退出，后面几步不用做；断网开关\n"
                 "   原来开着的，约 10 秒后自动换上新规则：\n"
                 "     /usr/bin/sudo /bin/sh $STG/install-root.sh\n"
                 "\n"
                 "6. 只在首次安装时做，指定读取哪个用户的 Clash Verge Rev：\n"
                 "     /usr/bin/sudo {cmd} config set-clash-user {user}\n"
                 "\n"
                 "7. 生成放行名单，核对后输入 yes：\n"
                 "     /usr/bin/sudo {cmd} reload\n"
                 "\n"
                 "8. 可选，打开断网开关：\n"
                 "     /usr/bin/sudo {cmd} on\n"
                 "\n"
                 "9. 核对状态，退出干净的终端环境：\n"
                 "     clash-killswitch status\n"
                 "     exit"),
    "lang_show": ("Language: {lang} (from {src})", "语言：{lang}（来自 {src}）"),
    "lang_src_env": ("environment variable {var}", "环境变量 {var}"),
    "lang_src_file": ("file {path}", "文件 {path}"),
    "lang_src_default": ("default", "默认"),
    "lang_set": ("Language set to {lang} ({path}). Running watchdogs keep their language until the next session of "
                 "the guarded program.",
                 "语言已设为 {lang}（{path}）。运行中的看门狗要到受守护程序的下一个会话才换语言。"),
    "lang_env_wins": ("Note: {var}={value} is set in this shell and takes precedence.",
                      "注意：当前终端设了 {var}={value}，它优先于文件。"),
    "error": ("agent-net-guard-setup: {err}", "agent-net-guard-setup：{err}"),
}


def resolve_lang():
    """返回 (语言, 来源)：环境变量 > 用户文件 > 默认英文；只认 en / zh。"""
    value = os.environ.get(LANG_ENV, "").strip().lower()
    if value:
        return ("zh" if value == "zh" else "en"), "env"
    try:
        with open(LANG_FILE, encoding="utf-8") as fh:
            value = fh.readline().strip().lower()
        return ("zh" if value == "zh" else "en"), "file"
    except (OSError, UnicodeDecodeError):
        return "en", "default"


LANG = resolve_lang()[0]


def msg(key, **kw):
    """取文字，绝不抛异常：中文失败退回英文，再失败返回 key 加参数。"""
    pair = MSGS.get(key)
    if pair:
        for text in ((pair[1], pair[0]) if LANG == "zh" else (pair[0],)):
            try:
                return text.format(**kw)
            except Exception:  # noqa: BLE001
                continue
    return "{} {}".format(key, " ".join("{}={}".format(k, v) for k, v in sorted(kw.items())))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _stamp():
    return time.strftime("%Y%m%d_%H%M%S")


def _backup(path):
    """已有的同名文件或软链先改名为 <名>.bak.<时间戳>（软链按原样改名，不跟随目标）；返回备份路径或 None。"""
    if not os.path.lexists(path):
        return None
    bak = "{}.bak.{}".format(path, _stamp())
    n = 1
    while os.path.lexists(bak):
        bak = "{}.bak.{}.{}".format(path, _stamp(), n)
        n += 1
    os.rename(path, bak)
    return bak


def _install_file(src, dest, mode):
    """临时名 → 原子改名；原有同名项先备份。原样复制字节，不改任何内容。"""
    tmp = "{}.tmp.{}".format(dest, os.getpid())
    shutil.copyfile(src, tmp)
    os.chmod(tmp, mode)
    bak = None
    if os.path.lexists(dest):
        if os.path.isdir(dest) and not os.path.islink(dest):
            os.unlink(tmp)
            raise OSError("{} is a directory".format(dest))
        if not (os.path.isfile(dest) and not os.path.islink(dest) and sha256(dest) == sha256(src)):
            bak = _backup(dest)
    os.rename(tmp, dest)
    return bak


def _first_on_path(name):
    """PATH 里第一个可执行的 name（不解析链接）；找不到返回 None。"""
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d:
            continue
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _parse_programs(value, known):
    """--programs 的取值：None 表示名单全部；否则逗号分隔、每个都要在名单里。不合规抛 ValueError。"""
    if value is None:
        progs = list(known)
    else:
        progs = [p.strip() for p in value.split(",") if p.strip()]
    if not progs or any(p not in known for p in progs):
        raise ValueError(value)
    return list(dict.fromkeys(progs))


def _ensure_user_programs():
    """用户名单不存在时用包里的默认名单生成（写临时名再改名）；已存在一律不动，不覆盖用户改过的。返回是否新生成。"""
    path = guard.programs_file()
    if os.path.lexists(path):
        return False
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = "{}.tmp.{}".format(path, os.getpid())
    try:
        shutil.copyfile(os.path.join(PKG_DIR, DEFAULT_PROGRAMS_SRC), tmp)
        os.chmod(tmp, 0o644)
        os.rename(tmp, path)
    except OSError:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise
    return True


def _report_programs(path, skipped, source, used):
    """名单里被跳过的行、退回默认名单，都打到 stderr 让用户看见；不影响退出码。"""
    for lineno, reason in skipped:
        print(msg("programs_skipped", path=path, n=lineno, reason=msg("reason." + reason)), file=sys.stderr)
    if source == "default":
        print(guard.msg("programs_fallback", lang=LANG, path=path, default=used), file=sys.stderr)


def cmd_install_shim(args):
    target = os.path.abspath(os.path.expanduser(args.dir))
    user_file = guard.programs_file()
    if not args.check and _ensure_user_programs():
        print(msg("programs_created", path=user_file))
    known, skipped, source, used = guard.load_programs(user_file)
    _report_programs(user_file, skipped, source, used)
    try:
        progs = _parse_programs(args.programs, known)
    except ValueError:
        if not known:
            print(msg("programs_empty", path=user_file), file=sys.stderr)
        else:
            print(msg("bad_programs", known=", ".join(known), v=args.programs), file=sys.stderr)
        return 2
    # 包装排在 SHIM_FILES 之后，理由见 SHIM_FILES 的注释。
    files = list(SHIM_FILES) + [(p, WRAPPER_SRC, 0o755) for p in progs]
    if args.check:
        bad = False
        if not os.path.lexists(user_file):
            print(msg("programs_missing", path=user_file))
            bad = True
        for name, rel, _mode in files:
            dest = os.path.join(target, name)
            if not os.path.isfile(dest):
                print(msg("check_missing", path=dest))
                bad = True
            elif sha256(dest) != sha256(os.path.join(PKG_DIR, rel)):
                print(msg("check_diff", path=dest))
                bad = True
            else:
                print(msg("check_ok", path=dest))
        for prog in progs:
            found = _first_on_path(prog)
            want = os.path.join(target, prog)
            if found is None or os.path.realpath(os.path.dirname(found)) != os.path.realpath(target):
                print(msg("check_path", prog=prog, found=found or "-", want=want))
                bad = True
        path_dirs = [os.path.realpath(d) for d in os.environ.get("PATH", "").split(os.pathsep) if d]
        if os.path.realpath(LEGACY_SHIM_DIR) in path_dirs and os.path.realpath(LEGACY_SHIM_DIR) != os.path.realpath(target):
            print(msg("check_legacy", d=LEGACY_SHIM_DIR))
            bad = True
        if bad:
            print(msg("check_fail"))
            return 1
        return 0
    os.makedirs(target, exist_ok=True)
    for name, rel, mode in files:
        dest = os.path.join(target, name)
        bak = _install_file(os.path.join(PKG_DIR, rel), dest, mode)
        if bak:
            print(msg("backup", path=dest, bak=bak))
        print(msg("installed", path=dest))
    print(msg("path_hint", d=target))
    return 0


def cmd_killswitch_files(args):
    out = os.path.abspath(os.path.expanduser(args.out))
    os.makedirs(out, exist_ok=True)
    print(msg("ks_out", d=out))
    for name in KILLSWITCH_FILES:
        dest = os.path.join(out, name)
        bak = _install_file(os.path.join(PKG_DIR, "data", "killswitch", name), dest, 0o644)
        if bak:
            print(msg("backup", path=dest, bak=bak))
        print("  {}  {}".format(sha256(dest), dest))
    print()
    # 路径带空格时 SRC= 一行要加引号；shlex.quote 对普通路径原样返回
    print(msg("ks_steps", d=shlex.quote(out), stg=STAGING, cmd=ROOT_CMD,
              user=shlex.quote(pwd.getpwuid(os.getuid()).pw_name)))
    return 0


def cmd_lang(args):
    global LANG
    if args.value is None:
        lang, src = resolve_lang()
        where = {"env": msg("lang_src_env", var=LANG_ENV), "file": msg("lang_src_file", path=LANG_FILE),
                 "default": msg("lang_src_default")}[src]
        print(msg("lang_show", lang=lang, src=where))
        return 0
    os.makedirs(os.path.dirname(LANG_FILE), exist_ok=True)
    tmp = "{}.tmp.{}".format(LANG_FILE, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(args.value + "\n")
    os.rename(tmp, LANG_FILE)
    LANG = resolve_lang()[0] if os.environ.get(LANG_ENV) else args.value
    print(msg("lang_set", lang=args.value, path=LANG_FILE))
    if os.environ.get(LANG_ENV):
        print(msg("lang_env_wins", var=LANG_ENV, value=os.environ[LANG_ENV]))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="agent-net-guard-setup", description=msg("desc"), epilog=msg("epilog"),
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    sub = parser.add_subparsers(dest="command")
    p = sub.add_parser("install-shim", help=msg("help_shim"))
    p.add_argument("--dir", default=DEFAULT_SHIM_DIR, help=msg("help_dir", d=DEFAULT_SHIM_DIR))
    p.add_argument("--check", action="store_true", help=msg("help_check"))
    # 默认 None = 名单全部：名单来自文件，不能在这里算死。
    p.add_argument("--programs", default=None, help=msg("help_programs"))
    p = sub.add_parser("killswitch-files", help=msg("help_ks"))
    p.add_argument("--out", required=True, help=msg("help_out"))
    p = sub.add_parser("lang", help=msg("help_lang"))
    p.add_argument("value", nargs="?", choices=("en", "zh"))
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help(sys.stderr)
        return 2
    handler = {"install-shim": cmd_install_shim, "killswitch-files": cmd_killswitch_files, "lang": cmd_lang}
    try:
        return handler[args.command](args)
    except OSError as exc:
        print(msg("error", err=exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
