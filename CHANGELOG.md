# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.4.2] - 2027-01-01

### Fixed

- With the killswitch on, other devices on the local network can connect to this Mac again (SSH, file sharing and so
  on). The rule for local addresses only matched connections this Mac started, so its replies to incoming
  connections were dropped and the other side timed out. What is blocked towards the internet does not change.
- A killswitch that is on during the upgrade switches to the new rules by itself: the self-check now also looks at
  how the local network rule is written, not only at the number of rules.
- The install steps printed by `killswitch-files` work on a Mac that never had `/usr/local/libexec`, have your user
  name filled in, carry no trailing comments (a clean `zsh -f` passes them on as arguments), and are split into
  numbered steps to paste one at a time.
- `killswitch-root off` no longer says "the network is back to normal" when the blocking rules could not be removed or
  the DNS servers were not all restored. It now says what is left, how to fix it, and exits with 1.

### Changed

- `config dns-guard on` without an address, the first time, now shows a complete command to copy.
- `clash-killswitch status` without the killswitch says that it is optional and how to install it.

## [0.4.1] - 2026-12-30

### Changed

- `clash-killswitch -h` lists the root commands added in 0.4.0 (`config note`, `config dns-guard on|off`,
  `rollback`) next to on / off / reload, and points to `killswitch-root -h` for the full list.
- `killswitch-root reload` refreshes the allow list in the status file right away, so `clash-killswitch list`
  shows new notes and addresses immediately instead of after the next self-check (up to 10 seconds). Only the
  list is replaced; the self-check result and the other status fields are still written by the daemon.
- `clash-killswitch status` prints the on / off / reload commands at the bottom one per line, so each can be
  copied as a whole line.

## [0.4.0] - 2026-12-30

### Added

- Killswitch DNS guard, off by default and active only while the killswitch is on:
  `sudo killswitch-root config dns-guard on IP…` sets every network service's DNS servers to the given public IPv4
  addresses (answered by Clash through the TUN) and blocks DNS queries to LAN and link-local DNS servers, which the
  killswitch otherwise allows. Turning it on checks the Clash dns section, the route of the addresses, the system
  resolver configuration and one real lookup, and restores everything if a step fails. The daemon changes the DNS
  servers back within 10 seconds when a VPN client rewrites them and keeps the rewritten value as the new original
  (a list of public DNS servers routed through Clash, such as the one Clash Verge's DNS setting keeps writing, is
  kept as it is instead of being changed back every 10 seconds);
  `config dns-guard off`, `off`, `rollback` and `uninstall` restore the originals. `clash-killswitch status` shows a
  DNS guard line.
- `sudo killswitch-root rollback`: turns the DNS guard off, then goes back to the previously installed program
  (`install-root.sh` keeps it as `killswitch-root.prev` when upgrading).
- `clash-killswitch list` and `killswitch-root reload` show a note for every allowed address. Clash nodes get their
  names from the Clash config; `sudo killswitch-root config note IP NOTE` sets a note for any address and
  `config own-server add IP NOTE` sets one while adding a server. Notes are kept in a separate `notes` field of the
  settings file, so `own_servers` stays readable by running watchdogs and older versions. After upgrading, run
  `sudo killswitch-root reload` once to fill the column.

## [0.3.0] - 2026-12-20

### Added

- The guarded programs come from a list, `~/.config/agent-net-guard/programs` (one per line: the name, then
  optionally the command that resumes the last conversation). `install-shim` creates it from the default list when it
  is missing; adding a program is one line plus `install-shim`. `AGENT_NET_GUARD_PROGRAMS` points to another list.
- Antigravity CLI (`agy`, resumed with `agy -c`) is in the default list. Its shared background server
  (`agy server start`) is not followed by the watchdog.
- `install-shim` also copies the default list to the wrapper directory as `programs.default`; the watchdog uses it
  when the user's list is missing or has no valid line, and says so.

### Changed

- `install-shim --programs` defaults to every program in the list (it was `claude,codex`); `install-shim` writes
  `programs.default` first, then the watchdog, then the wrappers, each under a temporary name and then renamed.
- `install-shim --check` also fails when the user's list is missing.
- `agent-net-guard check --prog NAME` exits 2 and logs `event=refuse` when NAME is not in the list; without `--prog`
  it only checks the network. `--prog` no longer defaults to `claude`.
- A wrapper copied to a name that is not in the list exits 75 (the check refuses it) when the real program exists,
  127 when it does not; it used to exit 2 by itself. The nested-wrapper check now recognizes any wrapper in the same
  directory by its content instead of by the names `claude` and `codex`.

## [0.2.1] - 2026-12-18

### Fixed

- `install-root.sh` no longer prints the first-install steps ("Next: set-clash-user, then reload and on") when the
  Clash user is already set, as on a reinstall or after taking over 0.1.0; it says the settings were kept instead.
- Operations manual: it is written for 0.2.0, and the "Adopted the 0.1.0 install" line comes before "Installed",
  not after it.

## [0.2.0] - 2026-12-17

The package now guards Codex CLI as well, so it was renamed. Nothing keeps the old names working; see "Upgrading
from claude-net-guard 0.1.0" in the README.

### Changed

- Renamed the package `claude-net-guard` to `agent-net-guard`: commands `agent-net-guard` and
  `agent-net-guard-setup`, Python package `agent_net_guard`, environment variables `AGENT_NET_GUARD*`, wrapper
  directory `~/.local/share/agent-net-guard/bin`, language file `~/.config/agent-net-guard/lang`, log
  `~/Library/Logs/agent-net-guard.log`.
- Renamed the killswitch to `clash-killswitch`: read-only command `clash-killswitch`, program
  `/usr/local/libexec/clash-killswitch/`, launchd label `io.github.jakoes-wu.clash-killswitch`, pf anchor
  `com.apple/clash-killswitch`, settings `/Library/Application Support/clash-killswitch/config.json` and state in
  `/Library/Application Support/clash-killswitch/state/`.

### Added

- `codex` wrapper: the same script installed under the name `codex` checks the network before `codex` starts and
  starts the watchdog; `install-shim` installs both wrappers, `--programs claude|codex` installs one.
- The watchdog follows the private tmux session that Codex HUD starts for `codex`, and pauses that tmux server
  together with the program (tmux would otherwise resume a paused pane at once). Log event `tmux_follow`.
- The main process of `codex` is found past its Node.js launchers, so a direct connection of the native binary ends
  the session while one of a tool process ends only that process. Kill log events carry the `chain` field.
- `killswitch-root adopt-legacy`, run by `install-root.sh`: takes over the settings, state and allow list of a 0.1.0
  killswitch, puts the new rules in place and checks them, then removes the old killswitch; on failure the old one
  keeps running.
- `install-shim --check` checks both wrappers and reports the 0.1.0 wrapper directory if it is still on `PATH`.
- Log lines carry `prog=claude|codex`; `agent-net-guard check|watch --prog`.

### Fixed

- The wrapper calls `dirname`, `ps`, `head`, `grep` and `tr` by absolute path, so a short or unusual `PATH` cannot
  break it.

## [0.1.0] - 2026-12-17

First public release.

### Added

- `claude` wrapper: checks the network before every start (Clash TUN on and up, route to the internet through
  TUN, Clash not in direct mode, local proxy port reachable) and refuses to start `claude` with exit code 75
  otherwise.
- Runtime watchdog `claude-net-guard watch`: pauses the whole `claude` process tree while the network is not
  compliant and resumes it afterwards; ends processes that connect directly over the physical interface; closes
  connections that Clash sends out through a `DIRECT` outbound.
- Optional pf killswitch for the whole Mac (`killswitch-root` with a launchd self-check daemon) and the read-only
  `claude-killswitch status` / `list`.
- `claude-net-guard-setup`: `install-shim [--dir] [--check]`, `killswitch-files --out DIR`, `lang [en|zh]`.
- English and Chinese messages; English by default.
- Root-owned settings file `/Library/Application Support/claude-net-guard/config.json` for the Clash user, your own
  servers and the language, changed with `sudo killswitch-root config`.
- README in English and Chinese with a demo animation (`scripts/make-assets.py`).
