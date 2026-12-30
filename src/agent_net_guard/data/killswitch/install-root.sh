#!/bin/sh
PATH=/usr/bin:/bin:/usr/sbin:/sbin; export PATH; umask 022
# clash-killswitch · 整机断网开关（A）的 root 安装脚本。
#
# 前置条件（方案 docs/feature/feature-killswitch.md §5.1“安装”）：
#   - 只从 root 所有的暂存目录 /usr/local/libexec/clash-killswitch.staging/ 以 sudo 执行，无参数；
#     暂存目录里的三个文件由用户在 /bin/zsh -f 里用“cat 源 | sudo tee 暂存”写入、审阅并核过哈希。
#   - 本脚本不读安装源（pipx 包目录、agent-net-guard-setup killswitch-files 导出的目录都归普通用户可写，
#     AI 工具会话能改），只从自己所在的暂存目录复制。
#   - 所有命令写绝对路径：/opt/homebrew/bin、/usr/local/bin 常归普通用户，排在 /usr/bin 前会被劫持。
# 做什么：核属主与权限（含解释器链）→ 复制到 /usr/local/libexec/clash-killswitch/ 与 /Library/LaunchDaemons/
#        → 建断网开关目录 /Library/Application Support/clash-killswitch（root:wheel 755，方案 feature-public-release.md
#        §5.1 B）→ 加载守护进程 → 删暂存目录。不打开开关（打开是另一步：sudo …/killswitch-root on）。
# 提示文字中英文各打一行：本脚本不接受参数、也不解析设置文件，没法选语言（方案 §5.1 H）；
# 收尾只用 grep 看设置文件里有没有 Clash 用户的键，决定要不要打印首次安装的“下一步”。
# 卸载：sudo /usr/local/libexec/clash-killswitch/killswitch-root uninstall
set -eu

case "${1:-}" in
  -h|--help)
    /bin/echo "Usage: sudo /bin/sh /usr/local/libexec/clash-killswitch.staging/install-root.sh"
    /bin/echo "用法：sudo /bin/sh /usr/local/libexec/clash-killswitch.staging/install-root.sh"
    /bin/echo "Run it only from the root-owned staging directory, without arguments; see the operations manual."
    /bin/echo "只从 root 所有的暂存目录执行，无参数；步骤见操作手册。"
    exit 0 ;;
  "") ;;
  *) /bin/echo "install-root.sh: takes no arguments, see -h / 不接受参数，见 -h" >&2; exit 2 ;;
esac

STAGING=/usr/local/libexec/clash-killswitch.staging
DEST=/usr/local/libexec/clash-killswitch
PLIST_DEST=/Library/LaunchDaemons/io.github.jakoes-wu.clash-killswitch.plist
LABEL=io.github.jakoes-wu.clash-killswitch
PY=/Library/Developer/CommandLineTools/usr/bin/python3
CONFIG_DIR="/Library/Application Support/clash-killswitch"

# die 英文一句、中文一句，成对出现（单测 P14 检查）。
die() { /bin/echo "install-root.sh: $1" >&2; /bin/echo "install-root.sh: $2" >&2; exit 1; }

[ "$(/usr/bin/id -u)" = 0 ] || die "must run as root (sudo)" "须以 root 运行（sudo）"
self_dir=$(cd -P -- "$(/usr/bin/dirname -- "$0")" && pwd -P)
[ "${self_dir}" = "${STAGING}" ] || die "run it only from ${STAGING} (now in ${self_dir})" "只能从 ${STAGING} 执行（当前在 ${self_dir}）"

# 目录 / 文件须 root 所有、组和其他人不可写、无访问控制列表条目；allow_link=1 时允许是符号链接（解释器链）。
check_owner() {
  path=$1; allow_link=${2:-0}
  [ -e "${path}" ] || die "${path} does not exist" "${path} 不存在"
  if [ -L "${path}" ] && [ "${allow_link}" != 1 ]; then die "${path} is a symbolic link" "${path} 是符号链接"; fi
  line=$(/bin/ls -lde "${path}" | /usr/bin/head -1)
  owner=$(/bin/echo "${line}" | /usr/bin/awk '{print $3}')
  mode=$(/bin/echo "${line}" | /usr/bin/awk '{print $1}')
  [ "${owner}" = root ] || die "${path} is not owned by root (${owner})" "${path} 属主不是 root（${owner}）"
  case "${mode}" in
    ?????w????*|????????w?*) die "${path} is writable by group or others (${mode})" "${path} 组或其他人可写（${mode}）" ;;
  esac
  [ "$(/bin/ls -lde "${path}" | /usr/bin/wc -l | /usr/bin/tr -d ' ')" = 1 ] || die "${path} has ACL entries" "${path} 有访问控制列表条目"
}

check_owner /usr/local
check_owner /usr/local/libexec
check_owner "${STAGING}"
for f in killswitch-root io.github.jakoes-wu.clash-killswitch.plist install-root.sh; do
  [ -f "${STAGING}/${f}" ] || die "the staging directory lacks ${f}" "暂存目录缺 ${f}"
  check_owner "${STAGING}/${f}"
done

# 解释器链逐级核：每一级目录与最终文件都须 root 所有、不可被组和其他人写。
p=${PY}
while :; do
  check_owner "${p}" 1
  d=$(/usr/bin/dirname "${p}")
  while [ "${d}" != / ]; do
    check_owner "${d}" 1
    # 目录本身是链接时，只核链接不够：再核它指向的真实目录（逐级的真实路径也须 root 所有、不可写）。
    if [ -L "${d}" ]; then
      rd=$(cd -P -- "${d}" && pwd -P) || die "cannot resolve ${d}" "无法解析 ${d}"
      while [ "${rd}" != / ]; do check_owner "${rd}"; rd=$(/usr/bin/dirname "${rd}"); done
    fi
    d=$(/usr/bin/dirname "${d}")
  done
  [ -L "${p}" ] || break
  target=$(/usr/bin/readlink "${p}")
  case "${target}" in
    /*) p=${target} ;;
    *) p=$(/usr/bin/dirname "${p}")/${target} ;;
  esac
done

if [ -e "${DEST}" ]; then check_owner "${DEST}"; else /bin/mkdir -m 755 "${DEST}"; fi

# 留一份上一版（内容不同才留）：新版出问题时 killswitch-root rollback 或手册里的手工步骤据此退回。
if [ -f "${DEST}/killswitch-root" ] && ! /usr/bin/cmp -s "${STAGING}/killswitch-root" "${DEST}/killswitch-root"; then
  /bin/cat "${DEST}/killswitch-root" > "${DEST}/killswitch-root.prev"
  /usr/sbin/chown root:wheel "${DEST}/killswitch-root.prev"; /bin/chmod 755 "${DEST}/killswitch-root.prev"
  /bin/chmod -N "${DEST}/killswitch-root.prev"
fi

# 用 cat 新建正式文件：不保留暂存文件的元数据（访问控制列表、属主）。
/bin/cat "${STAGING}/killswitch-root" > "${DEST}/killswitch-root"
/usr/sbin/chown root:wheel "${DEST}/killswitch-root"; /bin/chmod 755 "${DEST}/killswitch-root"; /bin/chmod -N "${DEST}/killswitch-root"
/bin/cat "${STAGING}/io.github.jakoes-wu.clash-killswitch.plist" > "${PLIST_DEST}"
/usr/sbin/chown root:wheel "${PLIST_DEST}"; /bin/chmod 644 "${PLIST_DEST}"; /bin/chmod -N "${PLIST_DEST}"

# 设置目录：root:wheel 755，看门狗以普通用户身份能读不能写；设置文件由 killswitch-root config 写。
if [ -e "${CONFIG_DIR}" ]; then check_owner "${CONFIG_DIR}"; else /bin/mkdir -m 755 "${CONFIG_DIR}"; fi
/usr/sbin/chown root:wheel "${CONFIG_DIR}"; /bin/chmod 755 "${CONFIG_DIR}"

# 重装 / 升级走同一路径：已加载就先卸下再加载。
if /bin/launchctl print "system/${LABEL}" >/dev/null 2>&1; then
  /bin/launchctl bootout "system/${LABEL}"
fi
/bin/launchctl bootstrap system "${PLIST_DEST}"

# 接管 0.1.0 旧版（方案 feature-agent-rename.md §5.1 F）：先用新锚点装好同样的规则并核过，再卸旧版；
# 没有旧版时什么都不做。失败时新版这边已撤回、旧版仍在拦，暂存目录保留以便修好后重跑。
if ! "${DEST}/killswitch-root" adopt-legacy; then
  /bin/echo "install-root.sh: adopting the 0.1.0 install failed; the old version keeps running, see the manual" >&2
  /bin/echo "install-root.sh: 接管 0.1.0 旧版失败；旧版仍在运行，按手册排查" >&2
  exit 1
fi

/bin/rm -rf "${STAGING}"
/bin/echo "Installed. Check the hashes: /usr/bin/shasum -a 256 ${DEST}/killswitch-root ${PLIST_DEST}"
/bin/echo "已安装。核对哈希：/usr/bin/shasum -a 256 ${DEST}/killswitch-root ${PLIST_DEST}"
# 重装、从 0.1.0 升级时设置文件里已有 Clash 用户（接管会把旧设置复制过来），开关也按原设定装回，
# 再提示“下一步：set-clash-user、reload、on”会让人以为还得重做一遍；只有还没设过 Clash 用户时才打印。
# 看 clash_uid、clash_yaml 两个键：killswitch-root 判 Clash 设置是否有效用的就是它们（clash_config_state），
# set-clash-user 会同时写入 clash_user、clash_uid、clash_yaml。
cfg="${CONFIG_DIR}/config.json"
if [ -f "${cfg}" ] && /usr/bin/grep -q '"clash_uid"' "${cfg}" && /usr/bin/grep -q '"clash_yaml"' "${cfg}"; then
  /bin/echo "Settings kept (Clash user already set). Check with: clash-killswitch status"
  /bin/echo "设置已保留（已设过 Clash 用户）。用 clash-killswitch status 确认即可"
else
  /bin/echo "Next: sudo ${DEST}/killswitch-root config set-clash-user <user>, then reload and on"
  /bin/echo "下一步：sudo ${DEST}/killswitch-root config set-clash-user <用户名>，再 reload、on"
fi
