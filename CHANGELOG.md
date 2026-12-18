# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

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
