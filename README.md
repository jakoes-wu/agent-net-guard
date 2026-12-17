# claude-net-guard

**English** | [简体中文](https://github.com/jakoes-wu/claude-net-guard/blob/main/README.zh-CN.md)

[![Release](https://img.shields.io/github/v/release/jakoes-wu/claude-net-guard)](https://github.com/jakoes-wu/claude-net-guard/releases)
[![CI](https://github.com/jakoes-wu/claude-net-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/jakoes-wu/claude-net-guard/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/claude-net-guard)](https://pypi.org/project/claude-net-guard/)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](https://github.com/jakoes-wu/claude-net-guard/blob/main/LICENSE)
![Platform](https://img.shields.io/badge/platform-macOS-lightgrey)

Make sure Claude Code on your Mac reaches the internet only through Clash: `claude` refuses to start when the
network is not compliant, and is paused while it runs if Clash's TUN goes away.

```sh
pipx install claude-net-guard
claude-net-guard-setup install-shim     # copies a `claude` wrapper to ~/.local/share/claude-net-guard/bin
```

Then put that directory first on your `PATH` and keep running `claude` as usual.

![claude-net-guard demo: install the wrapper, claude refused while Clash TUN is off, killswitch status](https://raw.githubusercontent.com/jakoes-wu/claude-net-guard/main/docs/assets/demo.gif)

<sub>The demo runs against a fake Clash controller; paths and numbers are examples.</sub>

- **Checked before every start** – Clash TUN on and up, the route to the internet goes through it, Clash not in
  direct mode, the local proxy port reachable. Otherwise `claude` does not start.
- **Watched while it runs** – about once a second, and right away when routes change or the Clash core exits.
  When the network breaks, the whole `claude` process tree is paused and continues on its own once it is fixed.
- **Direct connections are stopped** – a process that talks to the internet over the physical interface is
  ended; a connection that Clash sends out through a `DIRECT` outbound is closed.
- **Optional killswitch for the whole Mac** – pf firewall rules that let traffic out only through Clash, its
  nodes and an allow list, so no app reaches the internet if Clash exits.
- **English or Chinese** – `claude-net-guard-setup lang zh` switches the messages; English is the default.

## How it works

```text
claude ──▶ wrapper `claude` (first on PATH)
             ├─ claude-net-guard check ──▶ not compliant: print reasons, exit 75
             ├─ claude-net-guard watch ──▶ pause / end processes / close connections
             └─ real claude (next one on PATH, in the foreground)
```

The wrapper is a small `sh` script. It finds the next `claude` on `PATH` that is not itself, runs the check, starts
the watchdog in the background and runs the real `claude` in the foreground, passing all arguments and the exit
code through. Launchers that call `claude` by name (for example the `claude-<account>` commands of
[multi-claude](https://github.com/jakoes-wu/multi-claude)) go through the wrapper too.

The watchdog reads Clash through the controller socket of Clash Verge Rev's service mode
(`/var/run/clash-verge-service/users/<uid>/verge-mihomo.sock`). It runs with the system `/usr/bin/python3` and
uses only the standard library. When the check itself fails, it pauses `claude` rather than letting unchecked
traffic through. When it exits while `claude` is still paused, it ends the paused processes.

The killswitch is separate and optional. A root program installs a pf anchor and a launchd daemon that checks it
every 10 seconds. The watchdog only reports a broken killswitch; it does not pause `claude` for it.

## Prerequisites

- macOS with the system Python `/usr/bin/python3` (it comes with the Command Line Tools: `xcode-select --install`).
- [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev) with **service mode** and **TUN** turned on.
- Python 3.9+ and [pipx](https://pipx.pypa.io/) to install the package (`brew install pipx`).
- The killswitch only: an administrator account. Installing it and `on` / `off` / `reload` / `config` use `sudo`;
  the wrapper, the watchdog and `claude-killswitch status` never do.

## Install

```sh
pipx install claude-net-guard
claude-net-guard-setup install-shim
```

`install-shim` copies three files (`claude`, `claude-net-guard`, `claude-killswitch`) into
`~/.local/share/claude-net-guard/bin` (choose another directory with `--dir`). They are copies, not links: the
wrapper runs them with `/usr/bin/python3`, independent of the pipx environment. An existing file with different
content is kept as `<name>.bak.<timestamp>`. Run `install-shim` again after every upgrade.

## Quick start

1. Put the wrapper directory first on `PATH`, before the directory of the real `claude` (`~/.local/bin` for the
   official installer). In `~/.zshrc`:

   ```sh
   export PATH="$HOME/.local/share/claude-net-guard/bin:$PATH"
   ```

2. Open a new terminal and check the install. It compares the copies with the package and checks that the first
   `claude` on `PATH` is the wrapper:

   ```sh
   claude-net-guard-setup install-shim --check
   ```

3. Check the network once, then use `claude` as usual:

   ```sh
   claude-net-guard check      # exit 0 when compliant, otherwise prints the reasons and exits 1
   claude
   ```

4. Optional: install the killswitch. This exports its three files and prints their hashes and the `sudo` steps to
   run in a clean shell:

   ```sh
   claude-net-guard-setup killswitch-files --out ~/claude-killswitch-files
   ```

   Follow the printed steps (`install-root.sh`, then `config set-clash-user <your user name>`, `reload`, `on`), then
   check it with `claude-killswitch status`. The full guide is the
   [killswitch manual](https://github.com/jakoes-wu/claude-net-guard/blob/main/docs/manual/killswitch-operations.md) (in Chinese).

## Commands

| Command | What it does |
| ---- | ---- |
| `claude-net-guard check` | Check once; exit 0 when compliant, 1 with the reasons otherwise |
| `claude-net-guard watch --root PID` | The runtime watchdog; started by the wrapper, not by hand |
| `claude-net-guard-setup install-shim [--dir DIR] [--check]` | Copy the wrapper files, or check them |
| `claude-net-guard-setup killswitch-files --out DIR` | Export the killswitch files with hashes and install steps |
| `claude-net-guard-setup lang [en\|zh]` | Show or set the output language for your user |
| `claude-killswitch status` / `list` | Killswitch state and allow list, read-only, no `sudo` |
| `sudo /usr/local/libexec/claude-killswitch/killswitch-root -h` | Killswitch control: `on`, `off`, `reload`, … |

The wrapper exits with 75 when it refuses to start `claude`, and with 127 when it cannot find the real `claude`
on `PATH`; otherwise it returns the exit code of `claude`.

| Environment variable | Effect |
| ---- | ---- |
| `CLAUDE_NET_GUARD=off` | Skip the check and the watchdog for this run (prints a warning) |
| `CLAUDE_NET_GUARD_LANG=en\|zh` | Output language; overrides `claude-net-guard-setup lang` |
| `CLAUDE_NET_GUARD_SOCK` | Controller socket path, if yours is not the Clash Verge Rev default |
| `CLAUDE_NET_GUARD_PROBE_IP` | Address whose route must go through TUN (default `1.1.1.1`) |
| `CLAUDE_NET_GUARD_INTERVAL` | Seconds between full checks (default 1) |

## Files

| Path | Content |
| ---- | ---- |
| `~/.local/share/claude-net-guard/bin/` | The wrapper and its two helper copies |
| `~/.config/claude-net-guard/lang` | Your language choice (`en` or `zh`) |
| `~/Library/Logs/claude-net-guard.log` | Log: `refuse`, `pause`, `resume`, `kill_session`, `kill_proc`, … |
| `/Library/Application Support/claude-net-guard/config.json` | Root-owned settings: Clash user, own servers, language |
| `/usr/local/libexec/claude-killswitch/` | Killswitch program |
| `/Library/Application Support/claude-killswitch/` | Killswitch state and allow list (root only) |
| `/Library/LaunchDaemons/com.claude.killswitch.plist` | Killswitch self-check daemon |
| `/var/run/claude-killswitch.status` | Killswitch state read by `claude-killswitch status` and the watchdog |
| `/var/log/claude-killswitch.log` | Killswitch log |

## Supported platforms

| Item | Support |
| ---- | ---- |
| macOS 27 on Apple silicon | Tested by hand on macOS 27.3 (arm64): wrapper, watchdog and killswitch |
| Other macOS versions, Intel Macs | Untested |
| Linux, Windows | Not supported: the watchdog uses macOS routing sockets and `lsof`; the killswitch uses pf and launchd |
| Clash client | Clash Verge Rev in service mode (tested); other mihomo-based clients via `CLAUDE_NET_GUARD_SOCK` (untested) |
| Python | 3.9+ for the package; the wrapper and watchdog run with `/usr/bin/python3` |

CI runs on GitHub's macOS runners with Python 3.9 and 3.12: lint, unit tests, a privacy scan, building the package
and running each command's `-h`. The end-to-end suite `tests/run.py` starts real processes and is run by hand on
a Mac (see [CONTRIBUTING](https://github.com/jakoes-wu/claude-net-guard/blob/main/CONTRIBUTING.md)).

## Security notes

- The guard runs as your user. A program running as your user can also stop it or set `CLAUDE_NET_GUARD=off`. It
  protects against mistakes and broken networks, not against a hostile process. The killswitch runs as root and
  covers the whole Mac.
- `claude` may connect directly only to your own servers listed in the root-owned settings file, changed with
  `sudo killswitch-root config own-server add|remove`. Only the killswitch program writes that file, so
  allowing your own servers needs the killswitch installed (it does not have to be turned on). Each address must also be on Clash's
  `route-exclude-address` list; Clash's running config alone is not trusted, because your user can change it.
- Install the killswitch only from files whose hashes match what `killswitch-files` printed, in a clean shell
  (`/bin/zsh -f`), as the printed steps show.

## FAQ

**Something is blocked. Where do I look first?**
Run `claude-net-guard check`; it prints every reason. Then read `~/Library/Logs/claude-net-guard.log`. For the
killswitch, run `claude-killswitch status`.

**Clash itself is broken and I need `claude update`.**
Run `CLAUDE_NET_GUARD=off claude update`. This skips the check and the watchdog for that one run.

**My session was ended, not paused.**
The `claude` main process itself connected over the physical interface. Such a connection stays on that interface,
so the session cannot be resumed safely. Fix the network and run `claude --resume`.

**Does it cover the Claude desktop app or other programs?**
The wrapper and watchdog cover only `claude` started through the wrapper. The killswitch covers every program on
the Mac.

## Uninstalling

```sh
sudo /usr/local/libexec/claude-killswitch/killswitch-root uninstall   # only if you installed the killswitch
rm -r ~/.local/share/claude-net-guard ~/.config/claude-net-guard
pipx uninstall claude-net-guard
```

Remove the `PATH` line from `~/.zshrc`. The killswitch `uninstall` removes its program, daemon, state and the
settings in `/Library/Application Support/claude-net-guard`. The logs `~/Library/Logs/claude-net-guard.log` and
`/var/log/claude-killswitch.log` are kept; delete them if you want.

## Contributing

See [CONTRIBUTING.md](https://github.com/jakoes-wu/claude-net-guard/blob/main/CONTRIBUTING.md). Unit tests:

```sh
/usr/bin/python3 -m unittest tests.test_public tests.test_killswitch
```

## License

[MIT](https://github.com/jakoes-wu/claude-net-guard/blob/main/LICENSE)
