// Exercise actual channel UI functions and response races without a live Hive.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const html = fs.readFileSync(path.join(__dirname, '../share/dashboard.html'), 'utf8');
const script = html.slice(html.indexOf('<script>') + 8, html.lastIndexOf('</script>'));
new vm.Script(script); // Compile the entire shipped dashboard, not a rewritten fixture.
const elements = new Map();
const $ = id => {
  if (!elements.has(id)) elements.set(id, {value: '', dataset: {}, hidden: false,
    textContent: '', innerHTML: '', classList: {add(){}, remove(){}}});
  return elements.get(id);
};
const requests = [];
const renders = [];
const context = vm.createContext({$, URLSearchParams, encodeURIComponent,
  roomScope: 'project', currentRoomTab: 'project', roomSeen: {workspace: null, project: 0, hive: 0},
  roomTargetShown: null, replyTo: null, currentWorkspace: '', updateRecipients: () => {},
  humanNames: () => new Map(), knownMentions: () => new Set(['all', 'bob']), teamGroups: () => new Map(),
  findMember: name => name === 'bob' ? {member: 'bob'} : null, memberName: name => name,
  currentChannel: '', channelQuery: '', channelEntries: [], channelBefore: null,
  channelRequest: 0, channelGeneration: null, channelViewingOlder: false,
  renderedRoomKey: null, dashboardData: {generation: 7, members: []},
  fetch: url => new Promise(resolve => requests.push({url, resolve})),
  render: () => {}, renderRoom: entries => renders.push(entries),
  esc: v => String(v).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('"', '&quot;')});
const start = script.indexOf('function roomChannel(');
const end = script.indexOf('function renderRoom(', start);
vm.runInContext(script.slice(start, end), context);
const settle = () => new Promise(resolve => setImmediate(resolve));
const respond = (request, data) => request.resolve({ok: true, json: async () => data});

(async () => {
  $('room-message').value = 'Unsent work stays here';
  vm.runInContext('chooseChannel("combat")', context);
  assert(requests[0].url.includes('channel=combat'));
  vm.runInContext('chooseChannel("terrain")', context);
  respond(requests[1], {messages: [{id:'new', sequence:8, sender:'bob', body:'terrain', channel:'terrain'}], next_before:8});
  await settle();
  respond(requests[0], {messages: [{id:'stale', sequence:1, sender:'alice', body:'wrong channel'}]});
  await settle();
  assert.equal(context.channelEntries[0].id, 'new');
  assert.equal($('room-message').value, 'Unsent work stays here');
  assert.equal($('channel-older').hidden, false);

  vm.runInContext('loadChannel(true)', context);
  assert(requests[2].url.includes('before=8'));
  respond(requests[2], {messages:[{id:'older', sequence:3, sender:'alice', body:'old'}], next_before:null});
  await settle();
  assert.equal(context.channelEntries[0].id, 'older');
  assert.equal($('channel-latest').hidden, false);
  vm.runInContext('renderChannels({generation:9, channels:{terrain:{purpose:"<unsafe>",lead:"bob"}}})', context);
  assert.equal(requests.length, 3); // New traffic does not steal an older page.
  assert($('room-channel').innerHTML.includes('terrain'));
  assert($('channel-purpose').textContent.includes('<unsafe>')); // textContent, not HTML.

  $('channel-search').value = 'chase speed';
  vm.runInContext('searchChannels()', context);
  assert(requests[3].url.includes('q=chase+speed'));
  respond(requests[3], {messages:[], next_before:null});
  await settle();
  assert.equal(context.channelViewingOlder, false);
  assert.equal($('channel-older').hidden, true);

  assert(html.includes('data-full-message='));
  assert(html.includes('payload.kind = $("room-kind").value'));
  assert(html.includes('channel: replyTo?.channel || postChannel()'));

  // ---- The Room in two parts: the workspace's own channels, and the whole-Hive chat.
  const run = code => vm.runInContext(code, context);
  const answer = (request, ...rows) => { respond(request, {messages: rows, next_before: null}); return settle(); };
  $('channel-search').value = '';
  run(`channelQuery = ""; currentWorkspace = "game";
    dashboardData = {generation: 20, room: [], members: [{member: "bob", project: "game"}, {member: "carol", project: "tools"}, {member: "dave"}],
      workspaces: [{name: "game", registered: true, members: ["bob"]}, {name: "tools", registered: true, members: ["carol"]},
                   {name: "empty", registered: true, members: []}],
      channels: {hive: {}, game: {purpose: "The game"}, "game/art": {}, tools: {}, dm: {}}}`);
  let seen = requests.length;
  run('chooseChannel("")');  // what choosing a workspace does
  assert(requests[seen].url.includes('project=game') && !requests[seen].url.includes('channel='));
  await answer(requests[seen], {id: 'g', sequence: 20, sender: 'bob', body: 'work', channel: 'game'});
  assert.equal(context.channelEntries[0].id, 'g');
  assert.equal(run('postChannel()'), 'game');  // a new message goes to the workspace's channel
  run('renderChannels(dashboardData)');
  const options = $('room-channel').innerHTML;
  assert(options.includes('All of game') && options.includes('value="game/art"') && options.includes('value="dm"'));
  assert(!options.includes('value="tools"') && !options.includes('value="hive"'));  // the whole Hive is a tab, not an option
  assert.equal($('room-tab-project-label').textContent, 'game');
  assert.equal($('room-tab-hive-label').textContent, 'All Hive');
  assert($('room-target').innerHTML.includes('<b>game</b>'));
  assert($('channel-purpose').textContent.startsWith('game ·'));
  assert.equal($('room-channel-pick').hidden, false);

  // Traffic in another workspace or in the whole-Hive chat does not reload
  // this page; the other tab says something is new.
  seen = requests.length;
  run('renderChannels(dashboardData = {...dashboardData, generation: 22, room: [{gen: 21, channel: "tools"}, {gen: 22, channel: "hive"}]})');
  assert.equal(requests.length, seen);
  assert.equal($('room-tab-hive-new').textContent, ' · 1 new');
  assert.equal($('room-tab-project-new').textContent, '');
  // A message in the workspace's team channel does reload it.
  run('renderChannels(dashboardData = {...dashboardData, generation: 23, room: [{gen: 22, channel: "hive"}, {gen: 23, channel: "game/art"}]})');
  assert.equal(requests.length, seen + 1);
  assert(requests[seen].url.includes('project=game'));
  await answer(requests[seen], {id: 'a', sequence: 23, sender: 'bob', body: 'art', channel: 'game/art'});
  // So does a tail that no longer reaches back to the last page.
  seen = requests.length;
  run('renderChannels(dashboardData = {...dashboardData, generation: 90, room: [{gen: 89, channel: "tools"}, {gen: 90, channel: "tools"}]})');
  assert.equal(requests.length, seen + 1);
  await answer(requests[seen]);

  // The whole-Hive chat: its own page, and messages typed there go to everyone.
  seen = requests.length;
  run('currentRoomTab = "hive"; chooseRoomScope("hive")');
  assert(requests[seen].url.includes('channel=hive') && !requests[seen].url.includes('project='));
  await answer(requests[seen], {id: 'h', sequence: 22, sender: 'dave', body: 'anyone?', channel: 'hive'});
  assert.equal(run('postChannel()'), 'hive');
  run('renderChannels(dashboardData)');
  assert($('room-target').innerHTML.includes('the whole Hive'));
  assert($('room-message').placeholder.includes('the whole Hive'));
  assert($('channel-purpose').textContent.startsWith('The whole Hive'));
  assert.equal($('room-channel-pick').hidden, true);
  assert.equal($('room-tab-hive-new').textContent, '');
  // While reading it, new work in the workspace is counted on its tab.
  run('renderChannels(dashboardData = {...dashboardData, generation: 92, room: [{gen: 91, channel: "game"}, {gen: 92, channel: "tools"}]})');
  assert.equal($('room-tab-project-new').textContent, ' · 1 new');

  // Back in the workspace, a chosen team channel is where the message goes.
  seen = requests.length;
  run('currentRoomTab = "project"; chooseRoomScope("project"); chooseChannel("game/art")');
  assert(requests.at(-1).url.includes('channel=game%2Fart'));
  assert.equal(run('postChannel()'), 'game/art');
  // A reply stays in the conversation it answers.
  run('replyTo = {channel: "tools"}; updateRoomTarget()');
  assert($('room-target').innerHTML.includes('<b>tools</b>'));
  run('replyTo = null; updateRoomTarget()');
  assert($('room-target').innerHTML.includes('<b>game/art</b>'));

  // "@all" reaches the project in its channel and everyone in the whole-Hive chat.
  for (const [channel, project] of [['game', 'game'], ['game/art', 'game'], ['empty', 'empty'], ['hive', ''], ['dm', ''], ['lunch', ''], ['', '']])
    assert.equal(run(`channelProject(${JSON.stringify(channel)})`), project, channel);
  const from = script.indexOf('function mentionedNames('), to = script.indexOf('function hideMentionOptions(', from);
  vm.runInContext(script.slice(from, to), context);
  $('room-message').value = '@all please rebase';
  $('room-kind').value = '';
  const preview = () => { run('updateRecipients()'); return $('room-recipients').innerHTML; };
  run('chooseChannel("")');
  assert(preview().includes('the 1 agent of game'));
  run('roomScope = "hive"');
  assert(preview().includes('every agent in the Hive (3)'));
  run('roomScope = "project"; currentWorkspace = "empty"');
  assert(preview().includes('No agents work in empty yet'));

  // No workspace chosen: every recent message, and posts go to the whole Hive as before.
  run('currentWorkspace = ""; chooseChannel("")');
  assert.equal(run('scopedRoom()'), false);
  assert.equal(run('postChannel()'), 'hive');
  run('renderChannels(dashboardData)');
  assert.equal($('room-tab-project-label').textContent, 'Everything');
  assert($('room-channel').innerHTML.includes('All recent messages') && $('room-channel').innerHTML.includes('value="tools"'));
  for (const piece of ['data-room-tab="project"', 'data-room-tab="hive"', 'id="room-target"', 'id="room-channel-pick"'])
    assert(html.includes(piece), piece);
  console.log('Channel selection, search, pagination, response races, draft preservation and dashboard syntax pass.');
})().catch(err => { console.error(err); process.exitCode = 1; });
