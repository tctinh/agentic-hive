// Render the actual dashboard function with a minimal DOM; no live Hive access.
const fs = require('node:fs');
const assert = require('node:assert/strict');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '../share/dashboard.html'), 'utf8');
const start = html.indexOf('function renderMembers(');
const end = html.indexOf('\nfunction toggleRoomExpanded()', start);
assert(start >= 0 && end > start);
const elements = new Map();
const $ = id => {
  if (!elements.has(id)) elements.set(id, {dataset: {}, innerHTML: '', textContent: ''});
  return elements.get(id);
};
const document = {querySelectorAll: () => []};
let currentTeam = '', memberTabChosen = true, currentMemberTab = 'inactive';
let dashboardData = {assistant_terminal: true};
const esc = value => String(value), ago = () => 'now', updateRecipients = () => {};
eval(html.slice(start, end));

renderMembers([{member: 'astra-master', state: 'unknown', running: true}]);
let card = $('members').innerHTML;
assert(card.includes('data-terminal="astra-master"'));
assert(card.includes('data-action="restart"'));
assert(!card.includes('data-action="wake"'));
assert(card.includes('running · activity unknown'));
renderMembers([{member: 'astra-master', state: 'unknown', running: true,
  telemetry_binding: 'previous-process', delivery: {review_reason: 'missing journal session identity'}}]);
card = $('members').innerHTML;
assert(card.includes('Earlier process; current activity unknown.'));
assert(card.includes('/api/inspect?member=astra-master'));
assert(card.includes('Earlier send needs review.'));

renderMembers([{member: 'astra-master', state: 'dead', running: false}]);
card = $('members').innerHTML;
assert(card.includes('data-action="wake"'));
assert(!card.includes('data-action="restart"'));
assert(!card.includes('data-terminal="astra-master"'));

renderMembers([{member: 'astra-master', state: 'unknown', running: null}]);
card = $('members').innerHTML;
assert(card.includes('Session status unavailable'));
for (const action of ['wake', 'restart', 'kill', 'delete']) {
  assert(!card.includes(`data-action="${action}"`));
}
assert(!card.includes('data-terminal="astra-master"'));
assert(card.includes('data-edit-member="astra-master"'));

renderMembers([{member: 'astra-master', state: 'dead'}]);
assert($('members').innerHTML.includes('data-action="wake"'));

// The Beekeeper's own assistant has a name here but no session Hive runs:
// its card explains where it lives and offers nothing to wake, stop or steer.
// Its one control opens the dashboard's own assistant terminal.
renderMembers([{member: 'helper', name: 'helper', state: 'never', running: false, assistant: true}]);
card = $('members').innerHTML;
assert(card.includes('<span class="badge">assistant</span>'));
assert(card.includes('<code>hive-assistant</code>'));
assert(card.includes("Opened here it runs on the agents' account, without sudo"));
for (const control of ['data-action=', 'data-terminal=', 'data-copy=', 'data-edit-member=']) assert(!card.includes(control), control);
assert.equal(card.split('<button').length - 1, 1);
assert(card.includes('data-open-assistant'));
// A dashboard installed without the launcher offers no way in that would fail.
dashboardData = {assistant_terminal: false};
renderMembers([{member: 'helper', name: 'helper', state: 'never', running: false, assistant: true}]);
assert(!$('members').innerHTML.includes('<button'));
// With the Beekeeper's own page set up, the card opens that one and claims no limits.
dashboardData = {assistant_terminal: true, assistant_url: 'https://helper.example.org/'};
renderMembers([{member: 'helper', name: 'helper', state: 'never', running: false, assistant: true}]);
card = $('members').innerHTML;
assert(card.includes('works as your account') && !card.includes("agents' account"));
assert.equal(card.split('<button').length - 1, 1);
assert(card.includes('data-open-assistant'));
dashboardData = {assistant_terminal: true};

currentMemberTab = 'idle';
renderMembers([{member: 'astra-master', state: 'idle'}]);
assert($('members').innerHTML.includes('data-terminal="astra-master"'));
console.log('Running unknown, unavailable, stopped, and older-server member controls pass.');
