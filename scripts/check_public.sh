#!/usr/bin/env bash
# check_public.sh —— 公开前隐私扫描：防止真实 IP、私网地址和个人标识进入公开仓库。
#
# 前置:
#   - 在本仓库 git 工作区内运行（依赖 git ls-files / git log）；需要 grep、awk、sort。
#   - 可选本地黑名单：${CLAUDE_NET_GUARD_DENYLIST:-~/.config/claude-net-guard/public-blacklist.txt}，每行一个不区分
#     大小写的字面量（用户名、邮箱、个人目录、主机别名等），# 开头为注释。黑名单放在仓库外：提交进来就等于公开了这些词。
#     CI 里没有这个文件，只做 IPv4 白名单检查。
#   - 不应被 source。
#
# 检查项：
#   1. IPv4 白名单（方案 docs/feature/feature-public-release.md §5.1 A）：被跟踪文件里出现的 IPv4 字面量必须属于
#      回环、文档网段、fake-ip 网段、探测地址 1.1.1.1、0.0.0.0、255.255.255.255，或代码里网段定义用到的网络地址
#      （10.0.0.0、172.16.0.0、192.168.0.0、169.254.0.0、224.0.0.0、240.0.0.0）。其余私网地址也算失败。
#   2. 本地黑名单：逐行不区分大小写匹配。
#   加 --history 时，对 `git log -p --all` 的全部输出做同样的检查（首次推送前、改公开前各跑一次）。

set -euo pipefail
# macOS 的 grep / awk 在中文 locale 下会漏掉紧挨着中文字符的 IPv4（CI 的 GNU 工具不漏），统一按 C locale 匹配。
export LC_ALL=C

usage() {
  cat <<'EOF'
用法: scripts/check_public.sh [--history [<分支或提交>...]]

  （无参数）   扫描当前被 git 跟踪的文件（含暂存区里新增但未提交的文件）
  --history    改为扫描提交历史：不给分支时扫全部（git log -p --all），给了只扫这些分支能到达的提交
               （公开仓库与私有仓库共用一个 .git 时，只给要推送的分支，例如 --history public-main）
  -h, --help   显示帮助

示例:
  scripts/check_public.sh
  scripts/check_public.sh --history
  scripts/check_public.sh --history public-main
  CLAUDE_NET_GUARD_DENYLIST=~/my-denylist scripts/check_public.sh

退出码: 0 通过；1 发现问题（逐条打印 文件:行号: 命中值）；2 参数错误或不在 git 工作区。
EOF
}

MODE=tree
HISTORY_REFS=()
case "${1:-}" in
  '') ;;
  --history)
    MODE=history; shift; HISTORY_REFS=("$@"); set -- ""
    # 分支名原样交给 git log，以 - 开头的会被当成 git 选项，直接拒绝
    for ref in "${HISTORY_REFS[@]+"${HISTORY_REFS[@]}"}"; do
      [[ "${ref}" == -* ]] && { echo "[!] --history 后面只能写分支或提交，不能是选项：${ref}" >&2; exit 2; }
    done ;;
  -h|--help) usage; exit 0 ;;
  *) echo "[!] 未知参数：$1（用 --help 查看用法）" >&2; exit 2 ;;
esac

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo '[!] 不在 git 工作区内' >&2; exit 2; }
cd "${REPO_ROOT}"
DENYLIST="${CLAUDE_NET_GUARD_DENYLIST:-${HOME}/.config/claude-net-guard/public-blacklist.txt}"
FAILED=0

# 白名单判断：只放行明确无害的地址。新增白名单前先想清楚它会不会暴露真实环境。
ipv4_allowed() {
  local ip="$1" a b c d
  IFS=. read -r a b c d <<<"${ip}"
  for octet in "${a}" "${b}" "${c}" "${d}"; do
    # 任一段超过 3 位或大于 255 就不是 IPv4（多半是版本号之类），不当作地址
    [[ "${octet}" =~ ^[0-9]{1,3}$ ]] && (( 10#${octet} <= 255 )) || return 0
  done
  a=$((10#${a})) b=$((10#${b})) c=$((10#${c}))
  (( a == 127 )) && return 0                                  # 回环
  [[ "${ip}" == 0.0.0.0 ]] && return 0                        # 监听通配
  (( a == 192 && b == 0 && c == 2 )) && return 0              # RFC 5737 TEST-NET-1
  (( a == 198 && b == 51 && c == 100 )) && return 0           # RFC 5737 TEST-NET-2
  (( a == 203 && b == 0 && c == 113 )) && return 0            # RFC 5737 TEST-NET-3
  (( a == 198 && (b == 18 || b == 19) )) && return 0          # mihomo fake-ip 网段 198.18.0.0/15
  case "${ip}" in
    1.1.1.1|255.255.255.255) return 0 ;;                      # 路由探测地址、广播
    10.0.0.0|172.16.0.0|192.168.0.0|169.254.0.0|224.0.0.0|240.0.0.0) return 0 ;;   # 网段定义里的网络地址
  esac
  return 1
}

report() {
  echo "[!] $*"
  FAILED=1
}

# 输入：每行 "位置<TAB>文本"；位置在 tree 模式是 文件:行号，history 模式是 提交:文件。
# 用一个 awk 进程完成提取，避免逐行起子进程（仓库里单个脚本就有六千多行）。
# 输出：每行 "IP<TAB>位置<TAB>地址" 或 "DENY<TAB>位置"。
extract_hits() {
  local deny_file="$1"
  awk -F '\t' -v deny_file="${deny_file}" '
    BEGIN {
      n = 0
      if (deny_file != "") {
        while ((getline w < deny_file) > 0) {
          if (w == "" || substr(w, 1, 1) == "#") continue
          deny[++n] = tolower(w)
        }
      }
    }
    {
      where = $1
      text = substr($0, length($1) + 2)
      rest = text
      base = 0   # rest 在 text 里的起点偏移，用来取匹配前面的原文字符
      while (match(rest, /[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/)) {
        start = base + RSTART
        b1 = (start > 1) ? substr(text, start - 1, 1) : ""
        b2 = (start > 2) ? substr(text, start - 2, 1) : ""
        a1 = substr(text, start + RLENGTH, 1)
        a2 = substr(text, start + RLENGTH + 1, 1)
        ip = substr(rest, RSTART, RLENGTH)
        # 紧邻数字，或隔一个点还是数字，说明是更长串（如五段版本号）的一部分，不当作地址。
        # 只隔一个点、点外不是数字（如英文句末 "to 203.0.113.9."）仍算地址，不能放过。
        cont = (b1 ~ /[0-9]/) || (b1 == "." && b2 ~ /[0-9]/) || (a1 ~ /[0-9]/) || (a1 == "." && a2 ~ /[0-9]/)
        if (!cont) print "IP\t" where "\t" ip
        base = start + RLENGTH - 1
        rest = substr(text, base + 1)
      }
      low = tolower(text)
      for (i = 1; i <= n; i++) if (index(low, deny[i]) > 0) { print "DENY\t" where; break }
    }'
}

# 判定命中：逐行读 extract_hits 写好的结果文件（在主 shell 里跑，report 才能改到 FAILED）。
scan_hits() {
  local kind where value
  while IFS=$'\t' read -r kind where value; do
    case "${kind}" in
      IP) ipv4_allowed "${value}" || report "${where}: 非白名单 IPv4 ${value}" ;;
      DENY) report "${where}: 命中本地黑名单词" ;;
    esac
  done < "$1"
}

tree_lines() {
  local file rc
  # 扫暂存区里的内容（git show :路径），即将要提交的那一份，而不是工作区里可能还没 add 的版本。
  # 本脚本自身包含白名单 IP，显式排除。二进制文件（docs/assets 下的演示图）跳过：图里的文字由
  # scripts/make-assets.py 在临时目录里用虚构数据生成，改图时看脚本即可。
  # 内容先落到临时文件再判断：直接 `git show | grep -q` 时 grep 读到第一行就退出，大文件的 git show 写管道失败，
  # 在 pipefail 下整条管道算失败，文件会被当成二进制悄悄跳过（评审实测 3 MB 文本 50 次全漏）。
  # 调用方在 `||` 里调用本函数，bash 此时不执行 set -e，所以循环里每个会出错的命令都显式 `|| exit 1`，
  # 由 pipefail 把失败带回调用方；读不到的文件记进 UNREADABLE（循环跑在管道子 shell，report 改不了 FAILED）。
  local blob="${WORK}/blob"
  git ls-files --cached -z | while IFS= read -r -d '' file; do
    [[ "${file}" == scripts/check_public.sh ]] && continue
    git show ":${file}" > "${blob}" || { echo "${file}" >> "${UNREADABLE}" || exit 1; continue; }
    # 跳过二进制和空文件（grep 返回 1）；读文件出错（返回 2）不能当成二进制跳过，判失败
    rc=0; grep -Iq . "${blob}" || rc=$?
    (( rc == 1 )) && continue
    (( rc == 0 )) || exit 1
    awk -v f="${file}" '{ printf "%s:%d\t%s\n", f, NR, $0 }' "${blob}" || exit 1
  done
}

history_lines() {
  # 以 "提交:文件" 定位；只看新增行（+ 开头），删除行在历史里本来就看得到，同样要报，所以 - 行也扫。
  # grep -v 没有输出时返回 1，属正常；只有 2（出错）才算失败。
  local refs=(--all)
  (( ${#HISTORY_REFS[@]} )) && refs=("${HISTORY_REFS[@]}")
  git log -p "${refs[@]}" --format='commit %H' -- | awk '
    /^commit [0-9a-f]+$/ { c = substr($2, 1, 12); next }
    /^diff --git / { f = $4; sub(/^b\//, "", f); next }
    /^[+-]/ && !/^(\+\+\+|---) / { printf "%s:%s\t%s\n", c, f, substr($0, 2) }
  ' | { grep -v '^[0-9a-f]*:scripts/check_public.sh'$'\t' || [[ $? -eq 1 ]]; }
}

# 中间结果都写进临时目录并逐步检查退出码：用进程替换串起来时主 shell 拿不到各环节的退出状态，
# 某一环中途出错只会让后面读到空的或半截的输入，最后照样报“通过”。隐私门禁出错时必须判失败。
WORK="$(mktemp -d "${TMPDIR:-/tmp}/check_public.XXXXXX")"
trap 'rm -rf "${WORK}"' EXIT
UNREADABLE="${WORK}/unreadable"
: > "${UNREADABLE}"
deny_file=""
[[ -f "${DENYLIST}" ]] && deny_file="${DENYLIST}"
if [[ "${MODE}" == history ]]; then
  history_lines > "${WORK}/lines" || { echo "[!] 读取提交历史出错，扫描中止" >&2; exit 1; }
else
  tree_lines > "${WORK}/lines" || { echo "[!] 读取暂存文件出错，扫描中止" >&2; exit 1; }
fi
extract_hits "${deny_file}" < "${WORK}/lines" > "${WORK}/hits" || { echo "[!] 提取地址出错，扫描中止" >&2; exit 1; }
scan_hits "${WORK}/hits"
while IFS= read -r file; do report "${file}: 读不到暂存内容，没有扫描"; done < "${UNREADABLE}"

if [[ ! -f "${DENYLIST}" ]]; then
  echo "[*] 未找到本地黑名单 ${DENYLIST}，只做了 IPv4 白名单检查"
fi
if [[ "${FAILED}" -ne 0 ]]; then
  echo "[!] 隐私扫描未通过（mode=${MODE}）"
  exit 1
fi
echo "[+] 隐私扫描通过（mode=${MODE}）"
