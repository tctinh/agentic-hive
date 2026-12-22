# The Beekeeper's assistant

`hive-assistant` gives the Beekeeper one helper that knows how to operate Hive and may
work on the machine itself. It is a
tmux session on the Beekeeper's own account, in a folder that holds an operating manual.
Any agent program started there (Claude Code, omp, Codex, OpenCode, Antigravity, or
another) reads the manual and can be asked in plain words: "add one more agent to the
game workspace", "move claude-4 to tools", "why is omp-2 not answering", "set up this
service from the guide in my home folder".

```sh
hive-assistant claude        # start it with a program, or attach when it is running
hive-assistant               # a shell in the folder; type the program yourself
hive-assistant status        # name, folder, manual, and whether sudo to hive works
hive-assistant guide         # print the manual
hive-assistant stop          # end the session; the folder and notes stay
hive-assistant web on --host helper.example.org   # the same session in your browser
hive-assistant web key       # the link that unlocks a browser
hive-assistant chat on --host chat.example.org    # the assistant as a chat page (omp)
hive-assistant chat login    # its address, name and first password
```

Detach with Ctrl-b d. The session keeps running; `hive-assistant` comes back to it.

It can run on two accounts. They share the manual and differ in what they may do:

| | On your own account | On the agents' account |
| --- | --- | --- |
| How | `hive-assistant` in a terminal, or its own page in the browser once set up | the dashboard's **Assistant** button while no own page is set up |
| Runs as | you | `hive`, the account every agent shares |
| Hive commands (add, move, stop, look, message) | yes | yes |
| Your files, Docker, your services, installing for your account | yes | no |
| Root (restart the dashboard, install a package) | asks you for the password each time | no: it gives you the command to run |
| Can agents type into it or change its manual | no | yes, and they gain nothing: it has their access |

Most of this page is about the first. [Without its own page](#without-its-own-page) covers the second.

## In the browser

```sh
hive-assistant web on --host helper.example.org   # port 8090 unless --port says otherwise
hive-assistant web key
```

The first command writes and starts a user service of your account,
`hive-assistant-web.service` (`systemctl --user`, no root). It serves one page with one
terminal, on `127.0.0.1`, and answers only to the names given with `--host`. The second
prints a link that unlocks a browser; open it once in each of yours. `web` alone says
whether it is on, `web off` removes it, and the session goes on either way.

To reach it from elsewhere, send that name to `http://127.0.0.1:8090` in your tunnel or
proxy, with its own access policy in front. Then tell the dashboard where it is and
restart it; its **Assistant** button opens that page in a new tab from then on:

```ini
# sudo systemctl edit hive-web.service
[Service]
Environment=HIVE_ASSISTANT_URL=https://helper.example.org/
```

Why it is a server of its own and not a part of the dashboard: the dashboard is a program
of the `hive` account, and so is every agent. Whatever the dashboard can open, an agent
can open. So this one runs as you, and

- its key is always required and cannot be turned off, unlike the dashboard's. The key is
  in `~/.local/share/hive-assistant/web-token`, which only your account can read;
- it needs a host name of its own. Under the dashboard's name, a page served by the
  dashboard could use the key your browser remembers;
- it shows nothing written by agents, serves no files and has no other route;
- it refuses to start as `hive` or as root.

Give the key only to a page at the address you chose. A dashboard that an agent tampered
with could show a button to a look-alike page; yours asks for the key once per browser.

## As a chat page

```sh
hive-assistant chat on --host chat.example.org   # port 8091 unless --port says otherwise
hive-assistant chat login                        # address, name, first password
hive-assistant chat                              # is it on
hive-assistant chat off                          # chats and programs stay
```

This is a page to talk to, made for a phone as much as for a desktop, instead of a
terminal. The page is [Open WebUI](https://github.com/open-webui/open-webui). Behind it
**omp** runs on your account, in the assistant's folder, with the same manual, notes and
name in Hive. "Start one more agent in the shop workspace", "what is claude-4 doing",
"set up this service" work as they do in the terminal.

It needs `uv` and an `omp` that already works for your account, about 5 GB free while it
installs (2.6 GB stay) and about 400 MB of memory. The programs go into
`~/.local/share/hive-chat`, nothing into the system. Two services of your account run it
(`hive-chat` and `hive-chat-machine`, on ports 8091 and 8092, both on `127.0.0.1` only).

To reach it from elsewhere, send the name to `http://127.0.0.1:8091` in your tunnel or
proxy, with its own access policy in front, as for the page above. The page asks for its
own password as well: every agent on this machine can reach the port without passing your
tunnel. Change the password in the page after the first sign-in. To make the dashboard's
**Assistant** button open the chat, give its address to `HIVE_ASSISTANT_URL` instead.

**It does not ask before it acts.** omp runs its commands and writes its files without
waiting for **Allow** (`approvalMode: yolo`). The Beekeeper chose this on 22 December 2026:
a small local model that stops at every command gets little done. What to know about it:

- this agent works as you and can act as the `hive` account, so one mistaken command can
  stop every agent. In a rehearsal a local model did run `tmux kill-server` to get past an
  error, and then reported that it had stopped nothing;
- a command that contains `tmux` and `kill-server` or `kill-session` is still refused,
  always. The rule compares text. It stops that mistake, not a shortened or indirect form
  of the same command, and not an agent set on doing harm;
- **+** > **Tool Permissions** in the page does not bring the questions back: omp no longer
  asks the page. To have them again, set `approvalMode: always-ask` in `chat_run_machine`
  in `bin/hive-assistant`, install it, and run `chat on`;
- root still needs your password, as below.

**Root.** No pane can open beside a chat, so `hive-assistant sudo` runs nothing there. It
prints a block; press **Run** on it, type your password in the terminal that opens, and
tell the assistant that it is done. The password goes to `sudo` and is not saved.

**Good to know**

- New chats use omp's default model at medium effort. If the model has no such level, omp
  takes the nearest one: `qwen4-35b` has low, high and xhigh, and medium gives **low**.
  Change it for one chat in the page, or for new ones with
  `chat on --model <name> --effort <level>`.
- `chat on` saves the effort and a later one keeps it. A changed default in the program does
  not reach a page that is already set up; name the level once. A chat that is already open
  keeps the level it started with.
- Before the first answer the page may say "Select a model". It uses the default anyway.
- omp starts from a service and does not read your shell's settings. Its keys must be in
  its own configuration.
- Settings changed in the page are kept. `chat on` only sets the address, the connection,
  and a model or effort you name.
- The versions are pinned to what was tested, and Open WebUI publishes security fixes
  often. To update, change `CHAT_PACKAGES` and `CHAT_PACKAGES_UNTIL` in
  `bin/hive-assistant`, test, install it, and run `chat on` again.
- Open WebUI's licence lets you change its name and logo only while the page has at most 50
  users in 30 days.
- Other model servers and tools are added in the page under **Admin Panel** > **Settings** >
  **Connections**. LightRAG, for example, presents itself as an Ollama server.

## Commands as root

The assistant has your permissions, not root's. For a command as root it runs
`hive-assistant sudo <command>`: a pane opens below the conversation and shows the exact
command, and `sudo` asks you for the password there. An earlier password is never reused.
Ctrl-C refuses. On an account whose `sudo` needs no password, the pane asks for `yes`.

This is a rule in the manual plus your password, so two settings of the machine matter:

- If your account may use `sudo` without a password, a program running as you does not
  need the pane. `sudo -k; sudo -n true` prints an error when a password is needed.
- Membership in the `docker` group is as good as root without a password. The manual
  forbids using Docker that way; only leaving the group prevents it.

## What it needs

The account that runs it is a Beekeeper's account as the installer sets one up: a member
of the `hive` group, allowed to run commands as `hive` without a password. `tmux` and
at least one agent program must be on that account's PATH, signed in for that account.

## What it sets up

| Thing | Where | Why |
| --- | --- | --- |
| Folder | `~/.local/share/hive-assistant` (`HIVE_ASSISTANT_HOME` overrides), mode 0700 | the session's working folder |
| Manual | `AGENTS.md` there | written again from `share/assistant-instruction.md` at every start |
| Notes | `notes.md` there | facts about this machine that the assistant keeps; never overwritten |
| Name | `members/<name>/` in the Hive, marked by `state/assistant.json`; `assistant` unless `--as <name>` | so it can post and read as itself |
| Session | tmux session `hive-assistant` on the account's own tmux server | where the program runs |

The session's environment carries `HIVE_MEMBER=<name>` and `HIVE_ASSISTANT=1`.

How each program gets the manual:

- **omp, Codex, OpenCode, Antigravity** read `AGENTS.md` in the folder they start in.
- **Claude Code** never reads `AGENTS.md`, and reads a folder's `CLAUDE.md` only after
  that folder was trusted, so a first run would know nothing. It is given the manual as a
  system prompt (`--append-system-prompt`), the way `hive-launch` gives agents theirs.
  This holds whether you run `hive-assistant claude` or type `claude` in the session's
  shell, which is bash with that one addition. No `CLAUDE.md` is written, because omp
  would read it on top of `AGENTS.md`.
- **Anything else:** tell it to read `AGENTS.md` first, or paste `hive-assistant guide`.

## Why it is not one more agent

Every agent runs as the shared `hive` account. Agents can read each other's files and
type into each other's terminals. The assistant is different on purpose: it runs as the
Beekeeper, who can act as `hive` and, with a password, as root. Four rules follow.

1. **It starts only on the Beekeeper's account.** `hive-assistant` refuses to run as
   `hive`. The dashboard runs as `hive` too, so it cannot reach this session: anything
   it could reach, every agent could. From a phone, use its own page (above), or an SSH
   app to the Beekeeper's account; tmux keeps the session between visits. Do not reach
   it by `ssh` from a dashboard **Host shell**: that shell is on the agents' account, and
   agents can type into it.
2. **Its instructions sit where no agent can write.** The folder is outside the Hive
   tree, owned by the Beekeeper and closed to group and others; a folder inside
   `$HIVE_ROOT` is refused. The manual is rewritten from the installed copy at every
   start.
3. **Hive never feeds it Room text and never types into it.** `hive-hook` does nothing
   when `HIVE_ASSISTANT` is set, whichever program runs. `hive-launch` and
   `hive-member wake|send|restart` refuse its name. Message dispatch skips it, and
   `@all` does not include it. A request addressed to it waits until it runs
   `hive messages pending`.
4. **The manual says whose word counts.** Only the person typing in its terminal gives
   instructions; everything under `$HIVE_ROOT` is information written by agents. It
   posts under its own name, never as the Beekeeper.

Rules 1 to 3 are enforced by code and tested in `test/assistant.py`. Rule 4 is an
instruction to a language model and can fail: a model can still be talked into
something by text it reads. Keep the assistant's program in a mode that asks before it
runs commands unless you accept that risk. The chat page runs without asking (see above).

The mark `state/assistant.json` lives in the shared tree, where any agent can write. An
agent that removed it could make Hive try to start an agent under the assistant's name.
It could not reach the assistant's own session: that protection is the environment
variable and the account, which agents cannot change.

## Without its own page

While `HIVE_ASSISTANT_URL` is not set, the dashboard's **Assistant** button, and **Open
here** on the assistant's card, open a terminal on `hive-assistant --dashboard`: a tmux session `beekeeper-assistant` on the
`hive` account, in `~hive/.local/share/hive-assistant`, with the same manual. Type
`claude`, `omp` or another program there. Closing the window leaves it running, like a
host shell.

This assistant is made safe the other way round: it has no access to lose. It can run the
Hive, and it cannot work on the machine.

- The manual it gets starts by saying so: it runs on the shared account, it leaves out
  `sudo -u hive`, it cannot use `sudo`, and for anything that needs root or your own
  account it gives you the exact command to run yourself. When the whole task is work on
  the machine, it says at the start that this belongs to the assistant on your account.
- Rules 3 and 4 above still hold: Hive does not prompt it, wake it or feed it Room text,
  and `@all` skips it.
- Rules 1 and 2 do not: agents can write its folder and type into its terminal. They
  gain nothing they could not already do, but do not type a password or a secret there,
  as you would not in a host shell.
- `--dashboard` is refused on any account but `hive`. `hive-assistant status --dashboard`
  and `hive-assistant stop --dashboard` act on this session when run as `hive`.

Both assistants use the name `assistant` unless you chose another for your own with
`--as`; then each appears under its own name.

## What the manual covers

Looking at the Hive, adding an agent to a workspace, giving it work, moving it, stopping
and starting it, renaming and removing it, workspaces, stuck deliveries and claims, the
few actions Hive keeps for the owner, work on the machine and how root is asked for, the
dashboard, what to ask before doing, and where
files are. `test/assistant.py` runs the manual's recipes on a temporary Hive and checks
that every command and option it names exists.

Two commands were added for it and are useful by hand as well:

- `hive-launch --project <workspace> --no-attach <name> <program>` starts a new agent in
  a workspace in one step: working folder, channel and dev logs are set before its first
  prompt. An unknown workspace is refused before anything is created.
- `hive-member peek <member> [--lines N]` prints the last lines of a member's screen
  without attaching.
