# dotfiles

My [chezmoi](https://www.chezmoi.io/) configuration.

## Usage

```shell
sh -c "$(curl -fsLS https://get.chezmoi.io)" -- init --apply reiyw
```

A minimal Debian or Ubuntu installation does not include `curl`. Install the
bootstrap packages first (prefix the commands with `sudo` when not running as
root):

```shell
apt-get update
apt-get install -y ca-certificates curl git
```

On Linux, the installer then installs the remaining base packages with `apt-get`,
including `build-essential`, `gnupg`, `python3` and `zsh`. This step requires
root or passwordless `sudo`; otherwise it is skipped.

The installer installs zsh on Linux and makes it the login shell. The shell
change is non-interactive: if passwordless `sudo` is unavailable, the installer
continues without attempting a password-based `chsh`. As a fallback for
accounts where `chsh` cannot be used, the installer uses chezmoi modify scripts
to preserve the existing `~/.bash_profile` and `~/.profile` and add an
interactive-shell guard. The fallback also updates `SHELL`, so programs that
launch `$SHELL` start zsh. Non-interactive login shells (e.g. `bash -lc` from
GUI tools) are not switched to zsh; they get the CLI tool environment described
below from `~/.profile`.

A chezmoi modify script preserves the system-provided `~/.bashrc` and appends
the paths and environment needed by the installed CLI tools. The managed block
intentionally does not define aliases, so it does not hide standard commands.
Machine-specific bash configuration can be added to `~/.bashrc.local`.

The environment for the CLI tools (`PATH` entries for aqua, pnpm, cargo and
`~/.local/bin`, plus their settings, `TZ`, `CLAUDE_CODE_SHELL=/bin/bash`
so that Claude Code runs commands in bash instead of the interactive zsh setup,
and the `T3CODE_TELEMETRY_ENABLED=false` and `T3CODE_OTEL_SDK_DISABLED=true`
switches that turn off T3 Code's telemetry)
is defined once in
`.chezmoitemplates/cli-env`. It is rendered into `~/.zshrc`, `~/.bashrc`,
`~/.profile` and, on Linux, `~/.config/environment.d/999-cli-tools.conf`, so
systemd user services (such as the T3 Code server) that do not read shell
startup files see the same `PATH`. After that file changes, `chezmoi apply`
reloads the systemd user manager; restart running services to pick it up.

## Windows

On Windows, chezmoi installs only the global agent instructions and skills
under `~/.agents`, and the links to them for Claude Code, Codex, Gemini and
OpenCode. `.chezmoiignore` leaves out everything else, including the scripts,
because it is written for Linux and macOS. The homelab vault is not used there.

The links are symbolic links, which Windows lets a normal user create only
with Developer Mode turned on (Settings > System > For developers). Without
it, `chezmoi apply` fails with "A required privilege is not held by the
client".

```powershell
winget install twpayne.chezmoi
chezmoi init --apply reiyw
```

## Machine profiles

`chezmoi init` asks what the machine is used for and stores the answer as
`profile` in the chezmoi config:

- `personal`: a machine of my own.
- `lab`: a machine at the research institute.
- `work`: a machine at the company. Also used in Codespaces and dev containers.

Templates test features, such as `.chezmoitemplates/agent-vault`, rather than
the profile, so each feature's condition is written once.

Where `profile` is unset, because the machine was set up before profiles existed
or `chezmoi init` had no terminal to ask on, `chezmoi update` and `chezmoi apply`
ask for it and stop before changing anything. Run `chezmoi init --apply` to
continue: the answer cannot be used in the same run. Without a terminal, such as
in CI, they print a warning and treat the machine like `work`, except that it
keeps its `tailscaleMode`.

To change the profile, edit `~/.config/chezmoi/chezmoi.toml` and run
`chezmoi init --apply`, which also decides `tailscaleMode` again.

## GitHub CLI

`gh` is not installed with aqua, because aqua needs a GitHub token to install
packages and `gh auth login` is how a new machine gets one. Instead,
`.chezmoiexternal.toml` downloads the official release archive for Linux and
macOS (amd64 and arm64) and extracts `gh` to `~/.local/bin/gh`. This needs
neither `sudo` nor a GitHub token. Renovate updates the pinned version.

Run `gh auth login` once on each machine. Git uses `gh auth git-credential`
for `github.com` and `gist.github.com`, and aqua uses the same credential:
aqua verifies GitHub Artifact Attestations by running its own copy of `gh`,
which reads the credential that `gh auth login` stored. Since aqua v2.66.1 the
verification fails instead of being skipped when unauthenticated requests hit
the rate limit, so packages that aqua installs on first use may fail to
install until you log in.

## T3 Code

On Linux and macOS, the installer installs the `t3` CLI at the version pinned
in `run_onchange_after_03-install-t3code.sh.tmpl` and runs it as a background
service: a systemd user service on Linux (with lingering enabled), a launchd
agent on macOS. Run `t3 up` afterwards to choose how other devices reach it.

A machine with the T3 Code desktop app is skipped. The app writes its own `t3`
command to `~/.t3/bin/t3` and keeps its data in `~/.t3`, so a separately
installed CLI would share that data at a different version. Such a machine
gets T3 Code updates from the app.

On Linux, two drop-ins under `~/.config/systemd/user/t3code.service.d/`
configure the T3 Code server:

- `10-shell.conf` sets `SHELL` to zsh, so its integrated terminal starts zsh.
  The terminal runs `$SHELL` without `-l`, and a systemd user service takes
  `SHELL` from passwd, so on machines where `chsh` is unavailable it would
  otherwise start bash, which skips the zsh fallback in `~/.bash_profile`.
- `20-disable-dbus.conf` sets `DBUS_SESSION_BUS_ADDRESS=disabled:` so that
  periodic `gh auth token` calls read `~/.config/gh/hosts.yml` directly instead
  of querying a locked `gnome-keyring-daemon` over D-Bus. On headless Linux
  hosts, each failed keyring prompt leaks eventfds in `gnome-keyring-daemon`
  until it hits its file descriptor limit and stalls D-Bus requests. Because
  this blocks access to the session keyring, `gh`'s token for the account must
  be stored in `~/.config/gh/hosts.yml` (on a Linux host with a working desktop
  keyring, log in with `gh auth login --insecure-storage`).

After either file changes, `chezmoi apply` reloads the systemd user manager;
run `t3 service restart` to pick it up.

## Tailscale

Tailscale is installed on `personal` and `lab` machines, but not on `work`
machines, so that the tailnet never reaches work data. How it is installed
depends on the `tailscaleMode` that `chezmoi init` derives from the profile and
stores in the chezmoi config. It is decided once so that it does not change
between runs with the sudo credential cache:

- `system` (Linux; root, a member of `sudo`, `wheel` or `admin`, passwordless
  `sudo`, or Tailscale already installed): the installer installs Tailscale from
  its package repository and enables the `tailscaled` system service, so
  `apt-get upgrade` keeps it up to date. `chezmoi apply` asks for the `sudo`
  password if it needs one; if `sudo` fails, the script fails and the next
  `chezmoi apply` tries again.
- `userspace` (Linux; no root): aqua installs `tailscale` and `tailscaled`, and
  `tailscaled` runs as the systemd user service
  `~/.config/systemd/user/tailscaled.service` in
  [userspace networking mode](https://tailscale.com/kb/1112/userspace-networking).
  The package is listed in `~/.config/aqua/imports/tailscale.aqua.yaml`, which
  only these machines get, so aqua's link never hides the system `tailscale`
  elsewhere.
- `app` (macOS): the installer installs the Tailscale app with Homebrew.
- `none`: `work` machines and other systems.

To change the mode, for example after gaining `sudo`, run `chezmoi init` again
or edit `tailscaleMode` in `~/.config/chezmoi/chezmoi.toml`. Moving from
`userspace` to `system` stops and removes the user service. Machines set up
before `tailscaleMode` existed need `chezmoi init` (or `chezmoi apply --init`)
once.

Moving to `none` does not uninstall Tailscale. On a machine that becomes `work`,
log out and remove it by hand, over a connection that does not use the tailnet.
In `userspace` mode, do this before changing the profile, because the next
`chezmoi apply` deletes the unit file, the aqua package list and the `tailscale`
alias:

```shell
# system
sudo tailscale logout
sudo apt-get purge tailscale
# userspace
tailscale logout
systemctl --user disable --now tailscaled
```

On macOS, log out in the Tailscale app and run
`brew uninstall --cask tailscale-app`.

Joining the tailnet needs a browser login, so it is not automated. Run this
once and open the URL it prints:

```shell
sudo tailscale up --operator=$USER  # system
tailscale up                        # userspace
```

`--operator` lets later `tailscale` commands run without `sudo`. On macOS, log
in from the Tailscale app.

In userspace mode:

- The `tailscale` command is a zsh alias that adds `--socket`, because the
  user service's socket is not at the default path. A shell started before
  `chezmoi apply` added the alias does not have it; run `exec zsh` first, or
  `tailscale` fails with `dial unix /var/run/tailscale/tailscaled.sock`.
- Connections from the tailnet to this machine reach the same port on
  localhost, so SSH and development servers work as usual.
- The machine has no Tailscale network interface. Connect out to the tailnet
  with `tailscale nc`, e.g. `ProxyCommand tailscale --socket=… nc %h %p` for
  SSH. MagicDNS names resolve only through it. There is no SOCKS5/HTTP proxy,
  because other users of a shared machine could use it to reach the tailnet.
- Each host keeps its state in `~/.local/share/tailscale/<hostname>`, so hosts
  that share the home directory (such as ABCI's login nodes) are separate
  tailnet nodes, and each one needs its own `tailscale up`.
- `tailscaled` keeps running after logout only when lingering is enabled.
  `chezmoi apply` tries to enable it and reports when it cannot.
- After Renovate updates the version, run
  `systemctl --user restart tailscaled`. `chezmoi apply` does not restart it,
  because that would drop SSH sessions over the tailnet.

## Agent skills

Agent skills live under `~/.agents/skills`. Third-party skills used as they are
come in as chezmoi externals, installed and refreshed automatically by
`chezmoi apply`. Skills written here, and third-party skills copied here to be
customized, live in this repository under `dot_agents/skills`. Chezmoi also
creates links under `~/.claude/skills` and `~/.gemini/config/skills` so Claude
Code and Gemini can discover the same skills. Codex and OpenCode read
`~/.agents/skills` directly.

`obsidian-markdown` and, on Linux, `obsidian-headless` from the
[Obsidian Connectors](https://obsidian.md/help/connectors) are installed on
machines that use the agent vault. They come from a tagged archive of
[obsidianmd/obsidian-skills](https://github.com/obsidianmd/obsidian-skills),
and Renovate updates the tag.

[yomiyasu](https://github.com/nanaism/yomiyasu), for revising Japanese text,
comes from a tagged archive of that repository, and Renovate updates the tag.

Skills in `dot_agents/skills` are edited in place, and each one also needs a
link in `dot_claude/skills` and `dot_gemini/config/skills`.
`cross-model-review` has another model review a change through T3 Code's
`delegate_task`, and the reviewer follows `evidence-oriented-code-review`; the
first stops when the tool is missing, so both are installed everywhere.
`grilling` is copied from
[mattpocock/skills](https://github.com/mattpocock/skills/tree/72188b29f453b07d5759c56e303e1542cb1cea92/skills/productivity/grilling)
at commit `72188b2`, with its MIT license kept beside it.

Global agent instructions live in `~/.agents/AGENTS.md`. Chezmoi links
`~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, `~/.gemini/config/AGENTS.md` and
`~/.config/opencode/AGENTS.md` to it for Claude Code, Codex, Gemini and
OpenCode.

## Homelab vault

`~/vaults/homelab` is an Obsidian vault shared by humans and agents across
`personal` and `lab` machines as a mutable workspace (WIP notes, experiment
journals, handoffs). Agents read and write its files directly, as
`~/.agents/AGENTS.md` tells them to, and Obsidian Sync carries the changes to
the other machines. A `work` machine gets none of this: no instructions, no
skills, no `ob` and no service.

On Linux, `chezmoi apply` installs
[Obsidian Headless](https://obsidian.md/help/headless) (`ob`) and the systemd
user service `obsidian-sync.service`. Connecting a machine needs a login, so it
is not automated. Create the vault once, in the desktop app or with
`ob sync-create-remote --name homelab --encryption end-to-end`, then run this on
each Linux machine:

```shell
ob login
mkdir -p ~/vaults/homelab
ob sync-setup --vault homelab --path ~/vaults/homelab --device-name "$(hostname)"
ob sync-config --path ~/vaults/homelab --conflict-strategy conflict
systemctl --user restart obsidian-sync
```

- `--conflict-strategy conflict` keeps both versions of a note that two machines
  changed, instead of merging them.
- `ob` stores the login token and the vault key unencrypted, readable only by
  the user, in `~/.config/obsidian-headless`.
- The service holds a lock on the vault, so `ob sync` cannot run beside it. See
  its log with `journalctl --user -u obsidian-sync`.
- Deletions are synced too, and `ob` cannot restore a file. Use the version
  history in the desktop app.

On macOS, open `~/vaults/homelab` in the desktop app and connect it to the same
remote vault there. Do not sync the vault with both the app and `ob` on one
machine. On a Linux machine where the app syncs it, do not run `ob sync-setup`;
the service then does nothing.

When a machine changes to `work`, `chezmoi apply` stops and removes the service
but keeps `ob` and the vault. Remove those by hand, unlinking first so that the
deletion is not synced:

```shell
ob sync-unlink --path ~/vaults/homelab
ob logout
pnpm remove -g obsidian-headless
rm -r ~/vaults/homelab
```
