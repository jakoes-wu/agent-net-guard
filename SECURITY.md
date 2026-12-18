# Security Policy

## Supported versions

Only the latest release receives security fixes.

## Reporting a vulnerability

Please report vulnerabilities privately through
[GitHub Security Advisories](https://github.com/jakoes-wu/agent-net-guard/security/advisories/new)
instead of opening a public issue. Include the version, your macOS version and the steps to reproduce. You should
receive a reply within a week.

## Scope notes

- The wrapper and the watchdog run as your user. They guard against mistakes and broken networks; a program that
  runs as your user can stop them or start `claude` / `codex` with `AGENT_NET_GUARD=off`. That is not treated as a
  vulnerability. A way to make the watchdog let traffic out directly while it reports the network as compliant is.
- The watchdog reads Clash's controller socket, the process list (`ps`), open sockets of the `claude` / `codex` process
  tree (`lsof`) and routes. Besides that tree it only signals the private tmux server that Codex HUD starts for
  `codex` (paused and resumed together with it). It makes no connection to the internet itself: it only connects to a local proxy port
  named in `HTTPS_PROXY` to see that it is reachable, and asks the controller to close `DIRECT` connections of
  the guarded processes.
- The killswitch program runs as root through `sudo` and its launchd daemon. It reads the Clash Verge Rev config
  of the user set with `config set-clash-user` and refuses a file that this user does not own. Its state and allow
  list are root-only; the root-owned settings file is the only place where your own servers are listed.
- No credential is read, stored or sent. Node passwords and the controller secret in the Clash config are not
  copied into any file of this project.
