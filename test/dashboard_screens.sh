#!/usr/bin/env bash
# The dashboard's Room, unlock prompt, host shells and assistant on real screens:
# a folded phone, phones, a phone on its side, an unfolded fold or tablet
# (touch), and a desktop (mouse).
#
# Starts a throwaway hive-web on a temporary HIVE_ROOT and a headless Firefox,
# drives the shipped page over WebDriver BiDi, and stops both. Nothing here
# reaches a live Hive. Needs firefox and node 22+; without them it prints SKIP.
#   HIVE_SCREENSHOTS=<folder>   also save a picture of each screen
set -u
repo=$(cd "$(dirname "$0")/.." && pwd)
command -v firefox >/dev/null 2>&1 && command -v node >/dev/null 2>&1 || { echo "SKIP: needs firefox and node"; exit 0; }
node -e 'process.exit(typeof WebSocket === "function" ? 0 : 1)' 2>/dev/null || { echo "SKIP: needs node 22 or newer"; exit 0; }
E=$(mktemp -d "${TMPDIR:-/tmp}/hive-screens.XXXXXX")
mkdir -p "$E/home" "$E/tmux" "$E/tmp" "$E/hive" "$E/ffhome"
chmod 700 "$E/tmux"
port() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])'; }
WEB=$(port)
iso=(env -i HOME="$E/home" PATH=/usr/local/sbin:/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 TERM=xterm-256color
     TMUX_TMPDIR="$E/tmux" TMPDIR="$E/tmp" HIVE_ROOT="$E/hive" HIVE_SHARE="$repo/share" HIVE_BIN_DIR="$repo/bin" HIVE_USER="$(id -un)")
webpid="" ffpid="" doorpid=""
cleanup() {
  [[ -z $ffpid ]] || kill "$ffpid" 2>/dev/null
  [[ -z $webpid ]] || kill "$webpid" 2>/dev/null
  [[ -z $doorpid ]] || kill "$doorpid" 2>/dev/null
  "${iso[@]}" tmux kill-server 2>/dev/null  # the shells and the assistant this run opened, on its own tmux socket
  wait 2>/dev/null
  rm -rf "$E"
}
trap cleanup EXIT
"${iso[@]}" "$repo/bin/hive" init >"$E/init.log" 2>&1 || { cat "$E/init.log"; echo "FAIL: hive init"; exit 1; }
# Two projects, a member with no project, the Beekeeper's assistant, and a message in each conversation.
"${iso[@]}" python3 - "$repo" "$E/hive" >"$E/seed.log" 2>&1 <<'PY' || { cat "$E/seed.log"; echo "FAIL: seeding"; exit 1; }
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1] + "/share")
import hive_members, hive_messages as messages, hive_projects as projects
root = Path(sys.argv[2])
for name in ("alice", "bob", "carol", "dave", "beekeeper"):
    (root / "members" / name / "state").mkdir(parents=True, exist_ok=True)
(root / "members/helper/state").mkdir(parents=True, exist_ok=True)
(root / "members/helper/state/assistant.json").write_text("{}")  # as hive-assistant marks its name
messages.initialize(root)
projects.create(root, "agentic-hive", "Hive itself", actor="beekeeper")
projects.create(root, "tools", "Shared tools", actor="beekeeper")
for member, project in (("alice", "agentic-hive"), ("bob", "agentic-hive"), ("carol", "tools")):
    projects.switch(root, member, project)
hive_members.update(root, "bob", team="delivery")
messages.post(root, "carol", "Tools only: the linter config moved.", channel="tools")
messages.post(root, "alice", "Dashboard token is in; reviewing the Host tests next.", channel="agentic-hive")
messages.post(root, "bob", "Delivery: the shared handed-off test now covers decisions too. A longer line to see "
              "how wrapping behaves on a narrow folded screen without pushing the page sideways.", channel="agentic-hive/delivery")
messages.post(root, "dave", "Whole Hive: has anyone packaged a Godot build for ARM?", channel="hive")
messages.post(root, "carol", "Whole Hive: the build host reboots at 18:00.", channel="hive")
PY
"${iso[@]}" python3 "$repo/bin/hive-web" --port "$WEB" >"$E/web.log" 2>&1 &
webpid=$!
for _ in $(seq 1 100); do curl -s -o /dev/null "http://127.0.0.1:$WEB/healthz" && break; sleep 0.2; done
curl -s -o /dev/null "http://127.0.0.1:$WEB/healthz" || { tail -5 "$E/web.log"; echo "FAIL: hive-web did not start"; exit 1; }
token=$("${iso[@]}" python3 "$repo/bin/hive-web" --print-token 2>/dev/null)
# The Beekeeper's own assistant page: the same file from hive-web --assistant,
# which takes this account for the Beekeeper's when the agents' one has another name.
DOOR=$(port)
door=("${iso[@]}" HIVE_USER=the-agents-account python3 "$repo/bin/hive-web" --assistant --port "$DOOR")
key=$("${door[@]}" --print-token 2>/dev/null)
"${door[@]}" >"$E/door.log" 2>&1 &
doorpid=$!
for _ in $(seq 1 100); do curl -s -o /dev/null "http://127.0.0.1:$DOOR/healthz" && break; sleep 0.2; done
curl -s -o /dev/null "http://127.0.0.1:$DOOR/healthz" || { tail -5 "$E/door.log"; echo "FAIL: hive-web --assistant did not start"; exit 1; }
shots=${HIVE_SCREENSHOTS:-}
[[ -z $shots ]] || mkdir -p "$shots"

screens() {  # screens <coarse|fine> <WxH>...
  local pointer=$1 bidi code; shift
  bidi=$(port)
  rm -rf "$E/ff"; mkdir -p "$E/ff"
  # A touch screen answers "(pointer: coarse)"; Firefox takes that from these two settings.
  [[ $pointer != coarse ]] || printf 'user_pref("ui.primaryPointerCapabilities", 1);\nuser_pref("ui.allPointerCapabilities", 1);\n' >"$E/ff/user.js"
  env -i HOME="$E/ffhome" PATH=/usr/local/bin:/usr/bin:/bin TMPDIR="$E/tmp" MOZ_HEADLESS=1 firefox --headless --no-remote \
      --profile "$E/ff" --remote-debugging-port "$bidi" about:blank >"$E/ff.log" 2>&1 &
  ffpid=$!
  for _ in $(seq 1 150); do curl -s -o /dev/null "http://127.0.0.1:$bidi/" && break; sleep 0.2; done
  if ! curl -s -o /dev/null "http://127.0.0.1:$bidi/"; then
    echo "SKIP: headless firefox did not start here"; tail -2 "$E/ff.log"; kill "$ffpid" 2>/dev/null; ffpid=""; exit 0
  fi
  DOOR="http://127.0.0.1:$DOOR" DOOR_KEY="$key" DOOR_NAME="$(id -un)@$(uname -n)" timeout 420 node --input-type=module - "$bidi" "http://127.0.0.1:$WEB" "$token" "$pointer" "$shots" "$@" <<'JS'
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
const [,, bidiPort, base, token, pointer, shotDir, ...sizes] = process.argv;
const ws = new WebSocket(`ws://127.0.0.1:${bidiPort}/session`);
let next = 0; const waiting = new Map();
ws.onmessage = e => { const m = JSON.parse(e.data); const w = waiting.get(m.id); if (!w) return; waiting.delete(m.id);
  m.type === 'error' ? w.reject(new Error(m.error + ': ' + m.message)) : w.resolve(m.result); };
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error('cannot reach Firefox')); });
const send = (method, params = {}) => new Promise((resolve, reject) => { const id = ++next; waiting.set(id, {resolve, reject}); ws.send(JSON.stringify({id, method, params})); });
await send('session.new', {capabilities: {}});
const context = (await send('browsingContext.getTree', {})).contexts[0].context;
const evaluate = async expression => {
  const r = await send('script.evaluate', {expression, target: {context}, awaitPromise: true, resultOwnership: 'none'});
  if (r.type === 'exception') throw new Error(JSON.stringify(r.exceptionDetails).slice(0, 600));
  return r.result.value;
};
const json = async expression => JSON.parse(await evaluate(`Promise.resolve(${expression}).then(v => JSON.stringify(v === undefined ? null : v))`));
const go = url => send('browsingContext.navigate', {context, url, wait: 'complete'});
const sleep = ms => new Promise(r => setTimeout(r, ms));
const until = async (expression, ms = 10000) => { const end = Date.now() + ms; let v; while (Date.now() < end) { v = await json(expression); if (v) return v; await sleep(150); } return v; };
const shot = async name => { if (!shotDir) return; const r = await send('browsingContext.captureScreenshot', {context}); writeFileSync(`${shotDir}/${name}.png`, Buffer.from(r.data, 'base64')); };
// Each control the page asks a finger to hit or a keyboard to fill: is it on
// the screen, big enough, and safe from zoom-on-focus?
const measure = ids => json(`(() => { const w = document.documentElement.clientWidth, out = {page: document.documentElement.scrollWidth, screen: w, small: [], outside: [], zoom: []};
  for (const id of ${JSON.stringify(ids)}) { const el = document.getElementById(id); if (!el || !el.getClientRects().length) continue; const r = el.getBoundingClientRect();
    if (r.right > w + 0.5 || r.left < -0.5) out.outside.push(id + " " + Math.round(r.left) + ".." + Math.round(r.right));
    if (["BUTTON", "SELECT", "INPUT", "TEXTAREA"].includes(el.tagName)) { if (r.height < 43.5) out.small.push(id + " " + Math.round(r.height) + "px");
      if (el.tagName !== "BUTTON" && parseFloat(getComputedStyle(el).fontSize) < 16) out.zoom.push(id + " " + getComputedStyle(el).fontSize); } }
  return out; })()`);
const ROOM = ['room-tab-project', 'room-tab-hive', 'room-tab-for-you', 'room-channel', 'channel-search', 'room-message', 'room-kind', 'room-send', 'room-target', 'room-recipients', 'channel-purpose', 'room-panel'];
const channels = '[...document.querySelectorAll("#room .e .gen")].map(e => e.textContent.split(" · ")[0])';
await go(base + '/');
await evaluate(`localStorage.setItem("hive-web-token", ${JSON.stringify(token)}); localStorage.setItem("hive-workspace", "agentic-hive"); 1`);
const touch = await json('matchMedia("(pointer: coarse)").matches');
if (pointer === 'coarse' && !touch) console.log('NOTE: this Firefox did not report a touch screen; finger-size checks skipped');
const fits = (layout, where) => {
  assert.ok(layout.page <= layout.screen, `${where}: the page is ${layout.page}px wide on a ${layout.screen}px screen`);
  assert.deepEqual(layout.outside, [], `${where}: off the screen`);
  if (touch) { assert.deepEqual(layout.small, [], `${where}: too small for a finger`); assert.deepEqual(layout.zoom, [], `${where}: a phone would zoom on focus`); }
};
for (const size of sizes) {
  const [width, height] = size.split('x').map(Number), at = `${pointer} ${size}`;
  await send('browsingContext.setViewport', {context, viewport: {width, height}});
  await go(base + '/');
  // The Room opens on the workspace's own conversation.
  assert.ok(await until(`${channels}.length >= 2`), `${at}: the workspace's messages did not appear`);
  const project = await json(`({tab: $("room-tab-project").textContent, active: $("room-tab-project").classList.contains("active"), channels: ${channels}, target: $("room-target").textContent, picker: [...$("room-channel").options].map(o => o.value)})`);
  assert.equal(project.tab, 'agentic-hive', at);
  assert.ok(project.active && project.channels.every(c => c === 'agentic-hive' || c.startsWith('agentic-hive/')), `${at}: ${project.channels}`);
  assert.ok(project.channels.includes('agentic-hive/delivery'), `${at}: team channel missing`);
  assert.equal(project.target, 'To agentic-hive', at);
  assert.deepEqual(project.picker, ['', 'agentic-hive', 'agentic-hive/delivery'], at);  // no other workspace, and no "hive": that is a tab
  await evaluate('$("room-panel").scrollIntoView({block: "start"}); 1');
  fits(await measure(ROOM), `${at}, workspace tab`);
  const feed = await json('Math.round($("room-feed-panel").getBoundingClientRect().height)');
  assert.ok(feed >= 200, `${at}: only ${feed}px left for the messages`);
  await shot(`${pointer}-${size}-workspace`);
  await evaluate('$("room-message").value = "@all please pull the branch"; updateRecipients(); 1');
  assert.match(await json('$("room-recipients").textContent'), /the 2 agents of agentic-hive/, at);
  // The whole-Hive chat, by a real click on its tab.
  await evaluate('$("room-tab-hive").click(); 1');
  assert.ok(await until(`(c => c.length >= 2 && c.every(x => x === "hive"))(${channels})`), `${at}: the whole-Hive chat did not load`);
  const hive = await json('({active: $("room-tab-hive").classList.contains("active"), target: $("room-target").textContent, pickerShown: $("room-channel-pick").getClientRects().length > 0, all: $("room-recipients").textContent})');
  assert.ok(hive.active && !hive.pickerShown, `${at}: ${JSON.stringify(hive)}`);
  assert.match(hive.target, /the whole Hive/, at);
  assert.match(hive.all, /every agent in the Hive \(4\)/, at);
  await evaluate('$("room-panel").scrollIntoView({block: "start"}); 1');
  fits(await measure(ROOM), `${at}, All Hive tab`);
  await shot(`${pointer}-${size}-all-hive`);
  // A message typed in each part goes to that part (no mention, so nobody is prompted).
  if (size === sizes[0]) {
    await evaluate(`$("room-message").value = "from the All Hive tab, ${pointer}"; sendRoomMessage().then(() => 1)`);
    await evaluate('$("room-tab-project").click(); 1');
    assert.ok(await until('$("room-target").textContent === "To agentic-hive"'), at);
    await evaluate(`$("room-message").value = "from the workspace tab, ${pointer}"; sendRoomMessage().then(() => 1)`);
    const posted = await json('fetch("/api/messages?limit=5").then(r => r.json()).then(p => p.messages.slice(-2).map(m => [m.channel, m.body]))');
    assert.deepEqual(posted, [['hive', `from the All Hive tab, ${pointer}`], ['agentic-hive', `from the workspace tab, ${pointer}`]], at);
  }
  // The Beekeeper's assistant among all members: a note where it runs and one way in.
  await evaluate('chooseWorkspace("").then(() => 1)');
  const helper = '(c => c && {text: c.textContent, controls: c.querySelectorAll("button, a").length, left: c.getBoundingClientRect().left, right: c.getBoundingClientRect().right})(document.querySelector(\'[data-member-card="helper"]\'))';
  const assistant = await until(helper, 15000);
  assert.ok(assistant, `${at}: the assistant's card did not appear`);
  assert.match(assistant.text, /assistant[\s\S]*Opened here it runs on the agents' account[\s\S]*hive-assistant[\s\S]*Open here/, at);
  assert.equal(assistant.controls, 1, `${at}: the assistant's card offers one control, to open it`);
  const open = await json('(r => ({width: r.width, height: r.height}))(document.querySelector(\'[data-member-card="helper"] [data-open-assistant]\').getBoundingClientRect())');
  if (touch) assert.ok(open.height >= 43.5 && open.width >= 43.5, `${at}: "Open here" is ${Math.round(open.width)}x${Math.round(open.height)}px, too small for a finger`);
  const wide = await json('document.documentElement.clientWidth');
  assert.ok(assistant.left >= -0.5 && assistant.right <= wide + 0.5, `${at}: the assistant's card leaves the screen`);
  await evaluate('document.querySelector(\'[data-member-card="helper"]\').scrollIntoView({block: "center"}); 1');
  fits(await measure([]), `${at}, all members`);
  await shot(`${pointer}-${size}-assistant`);
  await evaluate('localStorage.setItem("hive-workspace", "agentic-hive"); 1');
  // The unlock prompt on this screen.
  await evaluate('$("room-message").value = ""; askToken(); 1');
  assert.ok(await until('$("token-dialog").open'), at);
  fits(await measure(['token-dialog', 'token-value', 'token-save']), `${at}, unlock prompt`);
  const box = await json('(b => ({top: b.top, bottom: b.bottom, height: innerHeight}))($("token-dialog").getBoundingClientRect())');
  assert.ok(box.top >= 0 && box.bottom <= box.height + 0.5, `${at}: the unlock prompt leaves the screen (${JSON.stringify(box)})`);
  await shot(`${pointer}-${size}-unlock`);
  await evaluate('$("token-dialog").close(); 1');
  // Host shells on this screen: the first, one more, a switch, and the end of one.
  const name = '$("term-member-name")';
  const connected = title => `${name}.textContent === ${JSON.stringify(title)} && ${name}.dataset.state === "connected"`;
  const tabs = '[...document.querySelectorAll("#term-tabs [data-shell]")].map(b => b.textContent)';
  const screenText = '(() => { const b = activeTerm.buffer.active, out = []; for (let i = 0; i < b.length; i++) out.push(b.getLine(i).translateToString(true)); return out.join("\\n"); })()';
  const why = () => json(`${name}.textContent + " / " + $("term-status").textContent + " / " + ${tabs}.join(",")`);
  await evaluate('$("shell-button").click(); 1');
  assert.ok(await until(connected('Host shell 1 (hive user)'), 20000), `${at}: the first host shell did not connect: ${await why()}`);
  assert.ok(await until(`${tabs}.length === 1 && ${tabs}[0] === "1 · bash"`), `${at}: its tab should say what runs in it: ${await why()}`);
  await evaluate('document.querySelector("#term-tabs [data-shell-new]").click(); 1');
  assert.ok(await until(connected('Host shell 2 (hive user)'), 20000), `${at}: a second shell did not open: ${await why()}`);
  assert.ok(await until(`${tabs}.length === 2`), `${at}: ${await why()}`);
  await evaluate('sendTermInput("echo in-shell-$((1+1))\\r"); 1');
  assert.ok(await until(`${screenText}.includes("in-shell-2")`), `${at}: typing did not reach shell 2`);
  const term = await json(`(() => { const rect = e => { const r = e.getBoundingClientRect(); return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height}; };
    return {w: document.documentElement.clientWidth, h: innerHeight, page: document.documentElement.scrollWidth, box: rect(document.querySelector(".term-dialog")), strip: rect($("term-tabs")), area: rect($("term-container")),
      buttons: [...document.querySelectorAll("#term-tabs button")].map(b => [b.textContent, Math.round(rect(b).width), Math.round(rect(b).height)])}; })()`);
  assert.ok(term.box.left >= -0.5 && term.box.right <= term.w + 0.5 && term.box.top >= -0.5 && term.box.bottom <= term.h + 0.5, `${at}: the terminal window leaves the screen: ${JSON.stringify(term.box)}`);
  assert.ok(term.strip.left >= term.box.left - 0.5 && term.strip.right <= term.box.right + 0.5 && term.strip.height > 0, `${at}: the shell tabs leave the window: ${JSON.stringify(term.strip)}`);
  assert.ok(term.area.height >= 150, `${at}: only ${Math.round(term.area.height)}px left for the terminal`);
  // The terminal's own rows are 32px on a small touch screen, as its key row is: every row of chrome is a row less of terminal.
  if (touch) assert.deepEqual(term.buttons.filter(b => b[1] < 39.5 || b[2] < 31.5), [], `${at}: shell tabs too small for a finger`);
  await shot(`${pointer}-${size}-shells`);
  await evaluate('document.querySelector(\'#term-tabs [data-shell="1"]\').click(); 1');
  assert.ok(await until(connected('Host shell 1 (hive user)'), 20000), `${at}: back to shell 1: ${await why()}`);
  await sleep(400);
  assert.ok(!(await json(`${screenText}.includes("in-shell-2")`)), `${at}: shell 1 shows what was typed in shell 2`);
  // Ending a shell takes two taps: the first only asks.
  await evaluate('document.querySelector(\'#term-tabs [data-shell="2"]\').click(); 1');
  assert.ok(await until(connected('Host shell 2 (hive user)'), 20000), `${at}: ${await why()}`);
  assert.ok(await until(`${screenText}.includes("in-shell-2")`), `${at}: shell 2 lost its screen`);
  await evaluate('document.querySelector("#term-tabs [data-shell-end]").click(); 1');
  assert.equal(await json('document.querySelector("#term-tabs [data-shell-end]").textContent'), 'End shell 2? Tap again', at);
  assert.equal((await json(tabs)).length, 2, `${at}: one tap ended a shell`);
  await evaluate('document.querySelector("#term-tabs [data-shell-end]").click(); 1');
  assert.ok(await until(`${tabs}.length === 1 && ${connected('Host shell 1 (hive user)')}`, 20000), `${at}: ending shell 2 should leave shell 1 open: ${await why()}`);
  await evaluate('closeTerminal(); 1');
  assert.ok(await until('$("term-modal").style.display === "none"'), `${at}: the terminal window did not close`);
  // The assistant: its own button and its own session, apart from the shells.
  assert.ok(await json('!$("assistant-button").hidden && $("assistant-button").getClientRects().length > 0'), `${at}: no Assistant button`);
  await evaluate('$("assistant-button").click(); 1');
  assert.ok(await until(connected('Hive assistant (hive user, no sudo)'), 30000), `${at}: the assistant did not open: ${await why()}`);
  assert.ok(await json('$("term-tabs").hidden'), `${at}: shell tabs shown on the assistant`);
  assert.ok(await until(`${screenText}.includes("Start an agent program here")`, 20000), `${at}: the assistant's terminal shows: ${(await json(screenText)).trim().slice(-300)}`);
  await shot(`${pointer}-${size}-assistant-terminal`);
  await evaluate('closeTerminal(); 1');
  assert.ok(await until('$("term-modal").style.display === "none"'), `${at}: the assistant's window did not close`);
  // Told where the Beekeeper's own page is, the dashboard opens that one, in a tab it keeps no hold on.
  const opened = await json('(() => { const real = window.open, calls = []; window.open = (...a) => { calls.push(a); }; dashboardData.assistant_url = "https://helper.example.org/"; $("assistant-button").click(); window.open = real; return {calls, terminal: $("term-modal").style.display}; })()');
  assert.deepEqual(opened, {calls: [['https://helper.example.org/', '_blank', 'noopener']], terminal: 'none'}, at);
  // That page on this screen: one button, the key asked for once, then the terminal.
  const door = process.env.DOOR;
  await go(door + '/');
  await evaluate('localStorage.clear(); 1');
  await go(door + '/');
  const home = await json('({app: $("app").getClientRects().length, home: $("assistant-home").getClientRects().length, text: $("assistant-home").textContent, title: document.title, terminal: $("term-modal").style.display})');
  assert.deepEqual([home.app, home.home, home.title, home.terminal], [0, 1, 'Hive assistant', 'none'], `${at}: ${JSON.stringify(home)}`);
  assert.ok(home.text.includes(process.env.DOOR_NAME), `${at}: ${home.text}`);
  fits(await measure(['assistant-home', 'assistant-enter']), `${at}, the assistant's page`);
  await shot(`${pointer}-${size}-own-page`);
  await evaluate('$("assistant-enter").click(); 1');
  assert.ok(await until('$("token-dialog").open'), `${at}: the assistant's page did not ask for its key`);
  assert.match(await json('$("token-dialog").textContent'), /hive-assistant web key/, at);
  fits(await measure(['token-dialog', 'token-value', 'token-save']), `${at}, the assistant's key`);
  await evaluate(`$("token-value").value = ${JSON.stringify(token)}; $("token-form").requestSubmit(); 1`);
  assert.ok(await until('/not accepted/.test($("token-feedback").textContent)'), `${at}: the dashboard's token must not open it`);
  await evaluate(`$("token-value").value = ${JSON.stringify(process.env.DOOR_KEY)}; $("token-form").requestSubmit(); 1`);
  assert.ok(await until(connected(`Assistant (${process.env.DOOR_NAME})`), 30000), `${at}: the assistant's own terminal did not open: ${await why()}`);
  assert.ok(await until(`${screenText}.includes("Start an agent program here")`, 20000), `${at}: it shows: ${(await json(screenText)).trim().slice(-300)}`);
  await evaluate(`sendTermInput("echo where-$HIVE_ASSISTANT_WHERE\\r"); 1`);
  assert.ok(await until(`${screenText}.includes("where-own")`), `${at}: typing did not reach the Beekeeper's own session`);
  const own = await json('(() => { const b = document.querySelector(".term-dialog").getBoundingClientRect(), a = $("term-container").getBoundingClientRect(); return {in: b.left >= -0.5 && b.right <= document.documentElement.clientWidth + 0.5 && b.top >= -0.5 && b.bottom <= innerHeight + 0.5, area: a.height, tabs: $("term-tabs").hidden}; })()');
  assert.ok(own.in && own.tabs && own.area >= 150, `${at}: ${JSON.stringify(own)}`);
  await shot(`${pointer}-${size}-own-terminal`);
  await evaluate('closeTerminal(); 1');
  assert.ok(await until('$("term-modal").style.display === "none" && $("assistant-home").getClientRects().length === 1'), `${at}: closing the terminal should show the page again`);
  assert.deepEqual(await json('[...new Set(performance.getEntriesByType("resource").map(e => new URL(e.name).pathname).filter(p => p.startsWith("/api/")))]'), ['/api/auth'], `${at}: the assistant's page asked for more than its key check`);
  console.log(`ok   ${at}: Room tabs, unlock prompt, host shells and both assistants fit${touch ? ', finger-sized' : ''}; ${feed}px of messages, ${Math.round(term.area.height)}px of terminal`);
}
await send('session.end', {}).catch(() => {});
ws.close();
process.exit(0);
JS
  code=$?
  kill "$ffpid" 2>/dev/null; wait "$ffpid" 2>/dev/null; ffpid=""
  return $code
}

screens coarse 280x653 344x882 360x740 740x360 768x1024 || { echo "FAIL: touch screens"; exit 1; }
screens fine 1280x900 || { echo "FAIL: desktop"; exit 1; }
echo "Dashboard screens pass."
