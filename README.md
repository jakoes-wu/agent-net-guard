# agent-net-guard

**English** | [简体中文](https://github.com/jakoes-wu/agent-net-guard/blob/main/README.zh-CN.md)

[![Release](https://img.shields.io/github/v/release/jakoes-wu/agent-net-guard)](https://github.com/jakoes-wu/agent-net-guard/releases)
[![CI](https://github.com/jakoes-wu/agent-net-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/jakoes-wu/agent-net-guard/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/agent-net-guard)](https://pypi.org/project/agent-net-guard/)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](https://github.com/jakoes-wu/agent-net-guard/blob/main/LICENSE)
![Platform](https://img.shields.io/badge/platform-macOS-lightgrey)

Make sure Claude Code, Codex CLI and other AI command-line tools on your Mac reach the internet only through Clash:
`claude`, `codex` and `agy` (or whatever you list) refuse to start when the network is not compliant, and are paused while they run if Clash's TUN goes away. An optional
killswitch (`clash-killswitch`) blocks the whole Mac when Clash is down.

```sh
pipx install agent-net-guard
agent-net-guard-setup install-shim     # copies the wrappers to ~/.local/share/agent-net-guard/bin
```

Then put that directory first on your `PATH` and keep running `claude`, `codex` and `agy` as usual.

![agent-net-guard demo: install the wrappers, claude and codex refused while Clash TUN is off, killswitch status](https://raw.githubusercontent.com/jakoes-wu/agent-net-guard/main/docs/assets/demo.gif)

<sub>The demo runs against a fake Clash controller; paths and numbers are examples.</sub>

The package has two independent parts. Use either or both.

**The watchdog** (`agent-net-guard`, for the guarded programs started in a terminal – `claude`, `codex` and `agy` by
default, see [The program list](https://github.com/jakoes-wu/agent-net-guard#the-program-list)):

- **Checked before every start** – Clash TUN on and up, the route to the internet goes through it, Clash not in
  direct mode, the local proxy port reachable. Otherwise the program does not start.
- **Watched while it runs** – about once a second, and right away when routes change or the Clash core exits.
  When the network breaks, the whole process tree is paused and continues on its own once it is fixed.
- **Direct connections are stopped** – a process that talks to the internet over the physical interface is
  ended; a connection that Clash sends out through a `DIRECT` outbound is closed.
- **Codex HUD is covered** – when `codex` runs inside the private tmux session that
  Codex HUD starts, the watchdog follows that session too.

What the watchdog does not cover – only the killswitch protects these:

- programs that do not start through the wrappers on `PATH` (desktop apps, IDE plug-ins that run their own binary);
- `codex` that keeps running after the wrapper has exited: `codex remote-control` / `app-server`, Codex HUD started
  with `--detach`, a HUD tmux session you detached from, and HUD's cmux backend;
- Codex HUD whose state directory path contains spaces: its tmux session is not followed (logged once as
  `tmux_follow_skip`), so `codex` there gets only the start check;
- the shared background server of `agy` (`agy server start`): it leaves the wrapper's process tree, and `agy`
  sessions attached to it do their network work inside that server.

**The killswitch** (`clash-killswitch`, optional, for the whole Mac):

- pf firewall rules that let traffic out only through Clash, its nodes and an allow list, so no app – desktop apps
  and browsers included – reaches the internet if Clash exits. A launchd daemon checks the rules every 10 seconds.
- DNS guard (off by default, `sudo killswitch-root config dns-guard on IP…`): sets every network service's DNS
  servers to public addresses that Clash answers through the TUN, and blocks DNS queries to LAN DNS servers
  (VPN, hotspot, router), which the killswitch otherwise lets through. If a VPN client changes the DNS servers, the
  daemon changes them back within 10 seconds (public DNS servers routed through Clash, such as the ones Clash
  Verge's DNS setting keeps writing, are left alone); turning the guard or the killswitch off restores them.
- `sudo killswitch-root rollback` goes back to the previously installed version.
- `clash-killswitch list` shows every allowed address with its source and a note: node names come from the Clash
  config, other notes are set with `sudo killswitch-root config note IP NOTE`.

Both speak English or Chinese: `agent-net-guard-setup lang zh` switches the messages; English is the default.

## How it works

```text
claude / codex / agy ──▶ wrapper of the same name (first on PATH)
                     ├─ agent-net-guard check ──▶ not compliant: print reasons, exit 75
                     ├─ agent-net-guard watch ──▶ pause / end processes / close connections
                     └─ the real program (next one on PATH, in the foreground)
```

The wrapper is one small `sh` script installed under two names. It finds the next program of its own name on
`PATH` that is not itself, runs the check, starts the watchdog in the background and runs the real program in the
foreground, passing all arguments and the exit code through. Launchers that call `claude` or `codex` by name (for
example the per-account commands of [multi-claude](https://github.com/jakoes-wu/multi-claude) and
[multi-codex](https://github.com/jakoes-wu/multi-codex)) go through the wrapper too.

The watchdog reads Clash through the controller socket of Clash Verge Rev's service mode
(`/var/run/clash-verge-service/users/<uid>/verge-mihomo.sock`). It runs with the system `/usr/bin/python3` and
uses only the standard library. When the check itself fails, it pauses the program rather than letting unchecked
traffic through. When it exits while the program is still paused, it ends the paused processes.

When the program's main process itself connects over the physical interface, the whole session is ended (such a
connection stays on that interface and cannot be paused safely); when one of its child processes does, only that
child is ended. For `codex` the main process is found by following the single-child chain down to the first
process that has network connections, past the Node.js launchers in front of the native binary.

The killswitch is separate. A root program installs a pf anchor and the launchd daemon. The watchdog only reports a
broken killswitch; it does not pause anything for it.

## Prerequisites

- macOS with the system Python `/usr/bin/python3` (it comes with the Command Line Tools: `xcode-select --install`).
- [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev) with **service mode** and **TUN** turned on.
- Python 3.9+ and [pipx](https://pipx.pypa.io/) to install the package (`brew install pipx`).
- The killswitch only: an administrator account. Installing it and `on` / `off` / `reload` / `config` use `sudo`;
  the wrappers, the watchdog and `clash-killswitch status` never do.

## Install

```sh
pipx install agent-net-guard
agent-net-guard-setup install-shim
```

`install-shim` creates the program list `~/.config/agent-net-guard/programs` if it is missing, then copies into
`~/.local/share/agent-net-guard/bin` the default list (`programs.default`), `agent-net-guard`, `clash-killswitch`
and one wrapper per program in the list (choose another directory with `--dir`; wrap only some of them with, for
example, `--programs claude,codex`). They are copies, not links: the wrappers run them with `/usr/bin/python3`,
independent of the pipx environment. Each file is written under a temporary name and then renamed, so a session
starting during the install never sees half a file. An existing file with different content is kept as
`<name>.bak.<timestamp>`. Run `install-shim` again after every upgrade; if you copy the files by hand instead,
copy `programs.default` together with `agent-net-guard`.

If you only want the killswitch, skip `install-shim` and go to step 4 below.

## Quick start

1. Put the wrapper directory first on `PATH`, before the directories of the real programs. In
   `~/.zshrc`:

   ```sh
   export PATH="$HOME/.local/share/agent-net-guard/bin:$PATH"
   ```

2. Open a new terminal and check the install. It compares the copies with the package and checks that the first
   program of each name on `PATH` is the wrapper:

   ```sh
   agent-net-guard-setup install-shim --check
   ```

3. Check the network once, then use the programs as usual:

   ```sh
   agent-net-guard check      # exit 0 when compliant, otherwise prints the reasons and exits 1
   claude
   codex
   ```

4. Optional: install the killswitch. This exports its three files and prints their hashes and the `sudo` steps to
   run in a clean shell:

   ```sh
   agent-net-guard-setup killswitch-files --out ~/clash-killswitch-files
   ```

   Follow the printed steps, pasting one numbered step at a time; your user name is already filled in, and the last
   step checks the result with `clash-killswitch status`. The full guide is the
   [killswitch manual](https://github.com/jakoes-wu/agent-net-guard/blob/main/docs/manual/killswitch-operations.md) (in Chinese).

## Upgrading from claude-net-guard 0.1.0

The package and its commands were renamed in 0.2.0, and nothing keeps the old names working:

```sh
pipx uninstall claude-net-guard
pipx install agent-net-guard
agent-net-guard-setup install-shim
```

In `~/.zshrc`, change `~/.local/share/claude-net-guard/bin` to `~/.local/share/agent-net-guard/bin`, open a new
terminal, and run `agent-net-guard-setup install-shim --check` (it reports the old directory if it is still on
`PATH`). Then delete `~/.local/share/claude-net-guard` and `~/.config/claude-net-guard`, and set the language again
with `agent-net-guard-setup lang zh` if you used Chinese.

If the 0.1.0 killswitch is installed, install the new one as in step 4: its `install-root.sh` takes over the old
settings, state and allow list, puts the new rules in place first, then removes the old killswitch. Details are in
the [killswitch manual](https://github.com/jakoes-wu/agent-net-guard/blob/main/docs/manual/killswitch-operations.md).

## The program list

`~/.config/agent-net-guard/programs` lists the guarded programs, one per line: the name, then optionally the command
that resumes the last conversation (shown when a session has to be ended). `install-shim` creates it from the
default list:

```text
claude claude --resume
codex codex resume --last
agy agy -c
```

To guard another program, add a line and run `install-shim` again. To stop guarding one, remove its line and delete
its wrapper; until you delete the wrapper, the program refuses to start (it is never started without the watchdog).
Names must be lowercase letters, digits, `.`, `_` or `-`; the guard's own file names and names of system commands
(in `/usr/bin`, `/bin`, `/usr/sbin`, `/sbin`) are ignored, and `install-shim` prints the lines it ignored. If the file
is missing or has no valid line, the watchdog uses the `programs.default` next to it and says so.
`AGENT_NET_GUARD_PROGRAMS` points to another list (for tests).

## Commands

| Command | What it does |
| ---- | ---- |
| `agent-net-guard check [--prog NAME]` | Check once; exit 0 when compliant, 1 with the reasons otherwise; with `--prog`, exit 2 when NAME is not in the program list |
| `agent-net-guard watch --prog NAME --root PID` | The runtime watchdog; started by the wrapper, not by hand |
| `agent-net-guard-setup install-shim [--dir DIR] [--programs LIST] [--check]` | Copy the wrapper files, or check them |
| `agent-net-guard-setup killswitch-files --out DIR` | Export the killswitch files with hashes and install steps |
| `agent-net-guard-setup lang [en\|zh]` | Show or set the output language for your user |
| `clash-killswitch status` / `list` | Killswitch state and allow list, read-only, no `sudo` |
| `sudo /usr/local/libexec/clash-killswitch/killswitch-root -h` | Killswitch control: `on`, `off`, `reload`, `config dns-guard`, `rollback`, … |

A wrapper exits with 75 when it refuses to start its program, and with 127 when it cannot find the real program on
`PATH`; otherwise it returns the program's exit code.

| Environment variable | Effect |
| ---- | ---- |
| `AGENT_NET_GUARD=off` | Skip the check and the watchdog for this run (prints a warning) |
| `AGENT_NET_GUARD_LANG=en\|zh` | Output language; overrides `agent-net-guard-setup lang` |
| `AGENT_NET_GUARD_SOCK` | Controller socket path, if yours is not the Clash Verge Rev default |
| `AGENT_NET_GUARD_PROBE_IP` | Address whose route must go through TUN (default `1.1.1.1`) |
| `AGENT_NET_GUARD_INTERVAL` | Seconds between full checks (default 1) |

## Files

| Path | Content |
| ---- | ---- |
| `~/.local/share/agent-net-guard/bin/` | The two wrappers and their two helper copies |
| `~/.config/agent-net-guard/lang` | Your language choice (`en` or `zh`) |
| `~/Library/Logs/agent-net-guard.log` | Log: `refuse`, `pause`, `resume`, `kill_session`, `kill_proc`, `tmux_follow`, … |
| `/Library/Application Support/clash-killswitch/config.json` | Root-owned settings: Clash user, own servers, address notes, language |
| `/Library/Application Support/clash-killswitch/state/` | Killswitch state and allow list (root only) |
| `/usr/local/libexec/clash-killswitch/` | Killswitch program |
| `/Library/LaunchDaemons/io.github.jakoes-wu.clash-killswitch.plist` | Killswitch self-check daemon |
| `/var/run/clash-killswitch.status` | Killswitch state read by `clash-killswitch status` and the watchdog |
| `/var/log/clash-killswitch.log` | Killswitch log |

## Supported platforms

| Item | Support |
| ---- | ---- |
| macOS 27 on Apple silicon | Tested by hand on macOS 27.3 (arm64): wrappers, watchdog and killswitch |
| Other macOS versions, Intel Macs | Untested |
| Linux, Windows | Not supported: the watchdog uses macOS routing sockets and `lsof`; the killswitch uses pf and launchd |
| Clash client | Clash Verge Rev in service mode (tested); other mihomo-based clients via `AGENT_NET_GUARD_SOCK` (untested) |
| Codex HUD | Its private tmux session is followed (tested with tmux 3.7b and a stand-in for the HUD launcher) |
| Python | 3.9+ for the package; the wrappers and watchdog run with `/usr/bin/python3` |

CI runs on GitHub's macOS runners with Python 3.9 and 3.12: lint, unit tests, a privacy scan, building the package
and running each command's `-h`. The end-to-end suite `tests/run.py` starts real processes and is run by hand on
a Mac (see [CONTRIBUTING](https://github.com/jakoes-wu/agent-net-guard/blob/main/CONTRIBUTING.md)).

## Security notes

- The watchdog runs as your user. A program running as your user can also stop it or set `AGENT_NET_GUARD=off`. It
  protects against mistakes and broken networks, not against a hostile process. The killswitch runs as root and
  covers the whole Mac.
- The guarded programs may connect directly only to your own servers listed in the root-owned settings file, changed
  with `sudo killswitch-root config own-server add|remove`. Only the killswitch program writes that file, so
  allowing your own servers needs the killswitch installed (it does not have to be turned on). Each address must
  also be on Clash's `route-exclude-address` list; Clash's running config alone is not trusted, because your user
  can change it.
- Install the killswitch only from files whose hashes match what `killswitch-files` printed, in a clean shell
  (`/bin/zsh -f`), as the printed steps show.

## FAQ

**Something is blocked. Where do I look first?**
Run `agent-net-guard check`; it prints every reason. Then read `~/Library/Logs/agent-net-guard.log`. For the
killswitch, run `clash-killswitch status`.

**Clash itself is broken and I need `claude update`.**
Run `AGENT_NET_GUARD=off claude update`. This skips the check and the watchdog for that one run.

**My session was ended, not paused.**
The main process itself connected over the physical interface. Such a connection stays on that interface, so the
session cannot be resumed safely. Fix the network and resume with the program's resume command from the list
(`claude --resume`, `codex resume --last`, `agy -c` by default); the notice shows it.

**Codex HUD's screen froze.**
While `codex` is paused, the watchdog also pauses the private tmux session of Codex HUD (tmux would otherwise
resume the paused program at once). It continues when the network is compliant again.

**Does it cover desktop apps or other programs?**
The watchdog covers only the programs in the list started through the wrappers, while the wrapper is running (see
what it does not cover above). The killswitch covers every program on the Mac.

**I installed or upgraded `agy` and it is no longer guarded.**
Its installer may add `export PATH="$HOME/.local/bin:$PATH"` to your shell startup files, which puts the real
programs before the wrappers again. In every shell you use to start them, check that the wrapper comes first (for
example `zsh -lic 'command -v agy'` and `bash -lc 'command -v agy'`), then run
`agent-net-guard-setup install-shim --check`.

## Uninstalling

```sh
sudo /usr/local/libexec/clash-killswitch/killswitch-root uninstall   # only if you installed the killswitch
rm -r ~/.local/share/agent-net-guard ~/.config/agent-net-guard
pipx uninstall agent-net-guard
```

Remove the `PATH` line from `~/.zshrc`. The killswitch `uninstall` removes its program, daemon, state and settings in
`/Library/Application Support/clash-killswitch`. The logs `~/Library/Logs/agent-net-guard.log` and
`/var/log/clash-killswitch.log` are kept; delete them if you want.

## Contributing

See [CONTRIBUTING.md](https://github.com/jakoes-wu/agent-net-guard/blob/main/CONTRIBUTING.md). Unit tests:

```sh
/usr/bin/python3 -m unittest tests.test_public tests.test_killswitch
```

## License

[MIT](https://github.com/jakoes-wu/agent-net-guard/blob/main/LICENSE). Not affiliated with Anthropic, OpenAI or the
Clash projects; Claude Code, Codex and Clash are their owners' names.
