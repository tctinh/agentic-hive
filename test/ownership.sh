#!/usr/bin/env bash
# Only the member's own agent may write its telemetry or take its deliveries.
# Builds real process trees on a private tmux server (never Hive's own) with a
# stand-in "claude" in a pane named hive-alice.  Usage: test/ownership.sh [bin-dir]
set -euo pipefail
BIN="$(readlink -f "${1:-$(dirname "$0")/../bin}")"
export PATH="$BIN:$PATH" HIVE_ROOT
HIVE_ROOT=$(mktemp -d)
work=$(mktemp -d)
sock="$work/tmux.sock"
cleanup() { tmux -S "$sock" kill-server 2>/dev/null || true; rm -rf "$HIVE_ROOT" "$work"; }
trap cleanup EXIT
pass=0
check() { local name="$1"; shift; if "$@"; then pass=$((pass + 1)); printf 'ok   %s\n' "$name"; else printf 'FAIL %s\n' "$name" >&2; exit 1; fi; }

hive init >/dev/null; hive join alice >/dev/null
tele="$HIVE_ROOT/telemetry/members/alice.json"

# The stand-in harness: a copy of bash named "claude", so /proc shows a process
# called claude exactly like the real one. a.sh runs one hook call and waits,
# so the process stays in /proc while the hook walks its ancestry.
cp "$(command -v bash)" "$work/claude"
cat >"$work/a.sh" <<SCRIPT
HIVE_MEMBER=alice HIVE_ROOT=$HIVE_ROOT PATH=$BIN:\$PATH hive-hook claude "\$1" <<<"\$2" >"\$3" 2>&1
echo done >>"\$3"
sleep 30
SCRIPT
# A second harness started from inside the first one's shell.
cat >"$work/b.sh" <<SCRIPT
bash -c '"$work/claude" "$work/a.sh" "\$@"' _ "\$@" &
sleep 30
SCRIPT

export TMUX="$sock,0,0"  # so the hook's tmux calls reach the private server
tmux -S "$sock" new-session -d -s keepalive sleep 600
run_in_pane() { # script event json
  local out="$work/out.$RANDOM"
  tmux -S "$sock" kill-session -t =hive-alice 2>/dev/null || true
  tmux -S "$sock" new-session -d -s hive-alice "$1 $2 '$3' $out"
  for _ in $(seq 1 100); do grep -q done "$out" 2>/dev/null && break; sleep 0.1; done
  grep -q done "$out"
}
reset() { rm -f "$tele"; }
written() { test -f "$tele" && test "$(jq -r .status "$tele")" = "$1"; }

reset; run_in_pane "$work/claude $work/a.sh" PostToolUse '{"cwd":"/tmp","session_id":"main-1","tool_name":"Bash"}'
check "the member's own agent sets working" written working
check "its session is recorded" test "$(jq -r .session_id "$tele")" = main-1

reset; run_in_pane "$work/claude $work/a.sh" PostToolUse '{"cwd":"/tmp","session_id":"main-1","tool_name":"Bash","agent_id":"a1","agent_type":"general-purpose"}'
check "a subagent's tool call writes nothing" test ! -e "$tele"

reset; run_in_pane "$work/claude $work/b.sh" SessionStart '{"cwd":"/tmp","session_id":"stray-1","source":"startup"}'
check "a harness nested in the member's shell writes nothing" test ! -e "$tele"

cat >"$work/c.sh" <<SCRIPT
"$work/claude" "$work/a.sh" "\$@" &
sleep 30
SCRIPT
reset; run_in_pane "$work/claude $work/c.sh" PostToolUse '{"cwd":"/tmp","session_id":"stray-3","tool_name":"Bash"}'
check "a harness started directly by the member's harness writes nothing" test ! -e "$tele"

reset; out="$work/outside"
HIVE_MEMBER=alice "$work/claude" "$work/a.sh" SessionStart '{"cwd":"/tmp","session_id":"stray-2","source":"startup"}' "$out" &
for _ in $(seq 1 100); do grep -q done "$out" 2>/dev/null && break; sleep 0.1; done
check "a harness outside the member's pane writes nothing" test ! -e "$tele"
check "and gets no member header" bash -c '! grep -q "member: alice" "$1"' _ "$out"

# A helper Claude that inherited HIVE_MEMBER (a memory plugin's observer)
# keeps its transcript under another directory's folder.
launch="$HIVE_ROOT/members/alice/state/launch.json"
mkdir -p "${launch%/*}"; [[ -f $launch ]] || echo '{}' >"$launch"
jq '.dir = "/srv/work.d/proj"' "$launch" >"$launch.tmp" && mv "$launch.tmp" "$launch"
reset; run_in_pane "$work/claude $work/a.sh" SessionEnd '{"cwd":"/home/x/.claude-mem/observer-sessions","session_id":"observer-1","transcript_path":"/home/x/.claude/projects/-home-x--claude-mem-observer-sessions/observer-1.jsonl"}'
check "a Claude whose transcript belongs to another directory writes nothing" test ! -e "$tele"
reset; run_in_pane "$work/claude $work/a.sh" PostToolUse '{"cwd":"/srv/work.d/proj","session_id":"main-2","tool_name":"Bash","transcript_path":"/home/x/.claude/projects/-srv-work-d-proj/main-2.jsonl"}'
check "the member's own transcript folder is accepted" test "$(jq -r .session_id "$tele" 2>/dev/null)" = main-2

reset; tmux -S "$sock" kill-session -t =hive-alice 2>/dev/null || true
HIVE_MEMBER=alice hive-hook claude SessionEnd <<<'{"cwd":"/tmp","session_id":"dying-1"}' >/dev/null
check "inside tmux, with the member's session gone, nothing is written" test ! -e "$tele"

reset
env -u TMUX HIVE_MEMBER=alice hive-hook claude PostToolUse <<<'{"cwd":"/tmp","session_id":"main-1","tool_name":"Bash"}' >/dev/null
check "outside tmux nothing is filtered" written working

printf '%d ownership checks passed\n' "$pass"
