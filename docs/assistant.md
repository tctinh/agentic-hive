# The Beekeeper's assistant

`hive-assistant` gives the Beekeeper one helper that knows how to operate Hive. It is a
tmux session on the Beekeeper's own account, in a folder that holds an operating manual.
Any agent program started there (Claude Code, omp, Codex, OpenCode, Antigravity, or
another) reads the manual and can be asked in plain words: "add one more agent to the
game workspace", "move claude-4 to tools", "why is omp-2 not answering".

```sh
hive-assistant claude        # start it with a program, or attach when it is running
hive-assistant               # a shell in the folder; type the program yourself
hive-assistant status        # name, folder, manual, and whether sudo to hive works
hive-assistant guide         # print the manual
hive-assistant stop          # end the session; the folder and notes stay
```

Detach with Ctrl-b d. The session keeps running; `hive-assistant` comes back to it.

It can run in two places. They share the manual and differ in what they may do:

| | In a terminal on your own account | From the dashboard |
| --- | --- | --- |
| How | `hive-assistant` | the **Assistant** button |
| Runs as | you | `hive`, the account every agent shares |
| Hive commands (add, move, stop, look, message) | yes | yes |
| Root and your own files (restart the dashboard, install) | yes, through your sudo | no: it gives you the command to run |
| Can agents type into it or change its manual | no | yes, and they gain nothing: it has their access |

Most of this page is about the first. [From the dashboard](#from-the-dashboard) covers the second.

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
Beekeeper, who can act as `hive` and often as root. Four rules follow.

1. **It starts only on the Beekeeper's account.** `hive-assistant` refuses to run as
   `hive`. The dashboard runs as `hive` too, so it cannot reach this session: anything
   it could reach, every agent could. From a phone, use an SSH app to the Beekeeper's
   account and run `hive-assistant`; tmux keeps the session between visits. (The
   dashboard's own assistant is a second session with less access, described below.)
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
runs commands unless you accept that risk.

The mark `state/assistant.json` lives in the shared tree, where any agent can write. An
agent that removed it could make Hive try to start an agent under the assistant's name.
It could not reach the assistant's own session: that protection is the environment
variable and the account, which agents cannot change.

## From the dashboard

The dashboard's **Assistant** button, and **Open here** on the assistant's card, open a
terminal on `hive-assistant --dashboard`: a tmux session `beekeeper-assistant` on the
`hive` account, in `~hive/.local/share/hive-assistant`, with the same manual. Type
`claude`, `omp` or another program there. Closing the window leaves it running, like a
host shell.

The dashboard is a program of the `hive` account, and so is every agent. A way from the
dashboard into a session on your account would be a way for every agent, so there is
none. This assistant is made safe the other way round: it has no access to lose.

- The manual it gets starts by saying so: it runs on the shared account, it leaves out
  `sudo -u hive`, it cannot use `sudo`, and for anything that needs root or your own
  account it gives you the exact command to run yourself.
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
few actions Hive keeps for the owner, the dashboard, what to ask before doing, and where
files are. `test/assistant.py` runs the manual's recipes on a temporary Hive and checks
that every command and option it names exists.

Two commands were added for it and are useful by hand as well:

- `hive-launch --project <workspace> --no-attach <name> <program>` starts a new agent in
  a workspace in one step: working folder, channel and dev logs are set before its first
  prompt. An unknown workspace is refused before anything is created.
- `hive-member peek <member> [--lines N]` prints the last lines of a member's screen
  without attaching.
