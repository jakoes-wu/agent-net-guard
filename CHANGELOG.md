# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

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
