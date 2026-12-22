// The shipped token code: the header on every POST, one prompt, and no retry loop.
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const assert = require('node:assert/strict');
const html = fs.readFileSync(path.join(__dirname, '../share/dashboard.html'), 'utf8');
const start = html.indexOf('// ---- dashboard token'), end = html.indexOf('\nfunction formatRoomBody(', start);
assert(start >= 0 && end > start);
const GOOD = 'good-token-0123456789';

// One browser tab: a minimal DOM, storage, and a server that accepts only GOOD.
function page({stored = '', hash = ''} = {}) {
  const elements = new Map(), store = new Map(stored ? [['hive-web-token', stored]] : []), calls = [], replaced = [];
  const element = () => {
    const listeners = {};
    const e = {value: '', textContent: '', hidden: false, disabled: false, open: false, returnValue: '', focus() {},
      addEventListener(type, fn, options) { (listeners[type] ||= []).push({fn, once: options?.once}); },
      fire(type) {
        const list = listeners[type] || [];
        listeners[type] = list.filter(l => !l.once);
        return Promise.all(list.map(l => l.fn({preventDefault() {}})));
      },
      showModal() { e.open = true; },
      close(value = '') { e.open = false; e.returnValue = value; e.fire('close'); }};
    return e;
  };
  const $ = id => { if (!elements.has(id)) elements.set(id, element()); return elements.get(id); };
  const fetch = async (url, init = {}) => {
    const token = (init.headers?.Authorization || '').replace(/^Bearer /, '');
    calls.push({url, token, headers: init.headers});
    if ((init.method || 'GET') !== 'POST') return {ok: true, status: 200, json: async () => ({})};
    const ok = token === GOOD;
    return {ok, status: ok ? 200 : 401, json: async () => ok ? {ok: true} : {ok: false, error: 'dashboard token required'}};
  };
  const context = vm.createContext({$, TextEncoder, btoa,
    localStorage: {getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: k => store.delete(k)},
    location: {hash, pathname: '/', search: ''},
    history: {state: null, replaceState: (...args) => { replaced.push(args); context.location.hash = ''; }},
    window: {fetch, addEventListener() {}}});
  vm.runInContext(html.slice(start, end), context);
  const post = url => context.window.fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
  const submit = value => { $('token-value').value = value; return $('token-form').fire('submit'); };
  return {context, $, store, calls, replaced, post, submit};
}
const settle = () => new Promise(resolve => setImmediate(resolve));

(async () => {
  // A fresh browser: the first change asks once, even when two are waiting,
  // sends nothing until a token is accepted, then sends both with it.
  let p = page();
  assert.equal(p.$('token-button').hidden, false);
  const first = p.post('/api/room'), second = p.post('/api/member');
  await settle();
  assert.equal(p.$('token-dialog').open, true);
  assert.deepEqual(p.calls, []);
  await p.submit('wrong-token');
  assert.equal(p.$('token-dialog').open, true);
  assert.equal(p.$('token-feedback').textContent, 'That token was not accepted.');
  assert.equal(p.store.size, 0);
  await p.submit('  ' + GOOD + ' ');
  assert.deepEqual((await Promise.all([first, second])).map(r => r.status), [200, 200]);
  assert.equal(p.store.get('hive-web-token'), GOOD);
  assert.equal(p.$('token-button').hidden, true);
  assert.equal(p.$('token-dialog').open, false);
  assert.deepEqual(p.calls.map(c => [c.url, c.token]),
    [['/api/auth', 'wrong-token'], ['/api/auth', GOOD], ['/api/room', GOOD], ['/api/member', GOOD]]);
  assert.equal(p.calls[2].headers['Content-Type'], 'application/json');  // the caller's headers are kept

  // A saved token the host no longer accepts (it was replaced): forget it, ask, retry once.
  p = page({stored: 'old-token-0123456789'});
  assert.equal(p.$('token-button').hidden, true);
  const stale = p.post('/api/room');
  await settle();
  assert.equal(p.$('token-dialog').open, true);
  assert.equal(p.$('token-feedback').textContent, 'The saved token is no longer accepted.');
  assert.equal(p.store.size, 0);
  assert.equal(p.$('token-button').hidden, false);
  await p.submit(GOOD);
  assert.equal((await stale).status, 200);
  assert.deepEqual(p.calls.map(c => c.url), ['/api/room', '/api/auth', '/api/room']);

  // Dismissing the dialog gives the caller the refusal; nothing loops.
  p = page({stored: 'old-token-0123456789'});
  const refused = p.post('/api/room');
  await settle();
  p.$('token-dialog').close();
  assert.equal((await refused).status, 401);
  assert.equal(p.calls.length, 1);
  p = page();
  const never = p.post('/api/room');
  await settle();
  p.$('token-dialog').close();
  assert.equal((await never).status, 401);
  assert.equal(p.calls.length, 1);
  assert.equal(p.calls[0].headers.Authorization, undefined);

  // Reading never carries the token and never asks for it.
  p = page({stored: GOOD});
  await p.context.window.fetch('/api/state', {cache: 'no-store'});
  await p.context.window.fetch('/api/state');
  assert.deepEqual(p.calls.map(c => c.token), ['', '']);
  p = page();
  await p.context.window.fetch('/api/state');
  assert.equal(p.$('token-dialog').open, false);

  // <address>/#token=<token> unlocks the browser and leaves no trace in the address.
  p = page({hash: '#token=' + GOOD});
  await settle();
  assert.equal(p.store.get('hive-web-token'), GOOD);
  assert.deepEqual(p.replaced.map(args => args[2]), ['/']);
  assert.equal(p.$('token-dialog').open, false);
  p = page({hash: '#token=not-the-token'});
  await settle();
  assert.equal(p.store.size, 0);
  assert.deepEqual(p.replaced.map(args => args[2]), ['/']);
  assert.equal(p.$('token-feedback').textContent, 'The token in that link was not accepted.');
  p = page({hash: '#devlogs'});
  await settle();
  assert.deepEqual([p.replaced, p.calls], [[], []]);

  // A terminal socket carries it as a subprotocol the server can decode.
  p = page({stored: 'a+b/c?d~e_0123456789'});
  const offered = vm.runInContext('[WS_PROTOCOL, WS_TOKEN_PREFIX + socketToken()]', p.context);
  assert.equal(offered[0], 'hive-terminal');
  assert.match(offered[1], /^hive-token\.[A-Za-z0-9_-]+$/);
  assert.equal(Buffer.from(offered[1].slice('hive-token.'.length), 'base64url').toString(), 'a+b/c?d~e_0123456789');

  // Text that cannot be a token is refused here, without a request that would throw.
  p = page();
  p.context.askToken();
  await p.submit('mật khẩu');
  assert.deepEqual(p.calls, []);
  assert.equal(p.$('token-feedback').textContent, 'That token was not accepted.');
  console.log('Dashboard token: prompt, header, retry, link and socket pass.');
})().catch(error => { console.error(error); process.exit(1); });
