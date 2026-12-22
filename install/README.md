# `hive-install` — portable Agentic Hive installer

`install/hive-install` is the non-NixOS equivalent of `nix/module.nix`. It
installs the Hive commands and shared assets under a prefix, creates the
non-root `hive` account and habitat root, and writes the systemd units, sudoers
rule, login profile, Claude Code hooks and tmux drop-in. All OS-specific
knowledge lives here; `bin/` and `share/` stay distro-agnostic.

```sh
sudo install/hive-install --beekeeper alice
sudo install/hive-install --beekeeper alice --port 80 --address 0.0.0.0 --allow-host hive.example.ts.net
sudo install/hive-install --beekeeper alice --uninstall
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--beekeeper <user>` | — (required) | Human account added to group `hive` and granted NOPASSWD sudo to the hive user. |
| `--hive-user <name>` | `hive` | Habitat account to create. |
| `--hive-group <name>` | `hive` | Habitat group to create. |
| `--hive-root <dir>` | `/srv/hive` | Mutable habitat root (setgid 2770 + default ACL). |
| `--prefix <dir>` | `/usr/local` | Prefix for commands (`bin`) and assets (`share/agentic-hive`). |
| `--port <n>` | `8080` | Dashboard port. Below 1024 adds `CAP_NET_BIND_SERVICE` to `hive-web.service`. |
| `--address <addr>` | `127.0.0.1` | Dashboard bind address. A non-loopback address lets other machines reach the dashboard, so a warning is printed. See [Dashboard access](#dashboard-access). |
| `--allow-host <name>` | — | Another name or address browsers use for the dashboard (a tailnet name, a LAN address). Repeatable. `127.0.0.1`, `localhost` and a specific `--address` are always served. |
| `--no-web` | off | Skip `hive-web.service`. |
| `--no-hooks` | off | Skip `/etc/claude-code/managed-settings.json`. |
| `--no-deps` | off | Skip package installation (the package list is still printed). |
| `--dry-run` | off | Print every action as `would ...`, change nothing. |
| `--uninstall` | off | Restore owned files and remove only accounts/groups created by this installer. |
| `--keep-account` | off | With `--uninstall`, keep the hive account, group and Beekeeper membership (for example when moving to the Arch package). |
| `-h`, `--help` | — | Usage. |

The root-only journal at `/var/lib/agentic-hive-install` records original files
and account ownership across reinstalls. Use the same account, habitat, prefix,
and Beekeeper options when uninstalling. Without a journal, uninstall refuses
to guess ownership. Account homes and habitat data are always retained.

Claude hooks are merged into existing managed settings. Existing permissions,
hooks, and status lines are preserved. Uninstall restores the original file
when unchanged; if policy was edited later, it removes only Hive's hooks and
status line. Other modified installed files are retained.

## Dashboard access

The dashboard drives member terminals, host shells and its assistant's terminal as the hive user, so
reaching its port is not enough to use it.

**Host names.** Every request must name a host the dashboard serves:
`127.0.0.1`, `localhost`, `::1`, the `--address` it binds (unless that is
`0.0.0.0` or `::`), and each `--allow-host <name>`. The port is ignored, so SSH
tunnels and port forwards to the loopback address keep working. Any other name
is answered `403` with these instructions. This is what stops a web page that
points its own domain at your machine (DNS rebinding). If you open the
dashboard as `http://hive.example.ts.net/` or by a tailnet or LAN address, add
exactly that name or address: reinstall with `--allow-host`, or set
`Environment=HIVE_WEB_HOSTS=hive.example.ts.net,100.64.0.7` with
`sudo systemctl edit hive-web` and restart the service.

**The Beekeeper's own assistant** is not part of this server. It has its own
(`hive-assistant web on`, run by the Beekeeper's account, port 8090) with its own
name and key; `HIVE_ASSISTANT_URL` in the dashboard's service makes the
**Assistant** button open it. See [docs/assistant.md](../docs/assistant.md).

**Behind a tunnel or reverse proxy** (`cloudflared`, `tailscale serve`, nginx):
the proxy connects from the loopback address but passes on the name the browser
used, so that public name must be allowed like any other
(`--allow-host hive.example.org`). Reading needs no token (see below), so a name
the internet can reach also needs the proxy's own access control in front of it
(Cloudflare Access, tailnet ACLs, HTTP auth).

**Token.** Terminals (`/ws/*`) and every change (every POST) also need a
secret. `hive-web` creates it on first start in `<hive-root>/state/web-token`,
mode 0600, owned by the hive user (`--token-file` or `HIVE_WEB_TOKEN_FILE`
moves it). Print it with:

```sh
sudo -u hive -i hive-web --print-token
```

In the browser, the first change you try, or **Unlock controls** in the header,
asks for the token once; that browser then remembers it. Opening
`http://<dashboard address>/#token=<token>` once does the same in one step and
removes the token from the address bar at once. The page sends it as an
`Authorization: Bearer` header (as a WebSocket subprotocol for terminals), never
as a cookie and never in a URL the server sees. Scripts send the same header:

```sh
curl -X POST -H "Authorization: Bearer $(sudo -u hive -i hive-web --print-token)" \
     -H 'Content-Type: application/json' -d '{"message":"hello"}' http://127.0.0.1:8080/api/room
```

To replace the token, delete the file and run `--print-token` again, or write
your own (16 or more printable characters, no spaces) with mode 0600. No
restart is needed; each browser asks again. If the file is readable by other
users, belongs to another user or is not a regular file, `hive-web` refuses to
start, and a running one locks its controls (`503`) until that is fixed.

**What this does not do.** Reading needs no token: anyone who can reach the
port under a served name, including other accounts on the host, can read the
dashboard, the Room, dev logs and the browsable files. Processes running as
the hive user, which is every member, can read the token; they already have
that shell. Beekeeper names stay labels, not accounts: everyone who holds the
token has the same control. The token travels with every change, so put HTTPS
in front (for example `tailscale serve`) when the dashboard crosses a network
you do not trust.

## Staging with `DESTDIR`
`DESTDIR` writes every absolute path under that prefix and skips user/group
creation, tmpfiles application, `systemctl` and package installation, so an
unprivileged user can build a staged tree:
`DESTDIR=/tmp/stage install/hive-install --beekeeper alice`.

The Dev logs reader uses `markdown-it-py` in the service's Python interpreter.
The installer includes the distribution's package and `tomli` for Python
versions before 3.11. With `--no-deps`, provide these dependencies yourself;
`python3 -c 'import markdown_it'` checks the Markdown dependency.

## Adding a package-manager family
Each family is one row in `family_row()`: `<install command>|<packages>`.
Detection (`pkg_family()`) is by which binary exists; add one case arm with the
family's package names — no other code changes.
