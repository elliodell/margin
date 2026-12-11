import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';

const source = readFileSync(new URL('../dist/readwise.js', import.meta.url), 'utf8');
const connected = {connected:true, enabled:true, synced:4, pending:0, error:null};
const flush = () => new Promise(resolve => setImmediate(resolve));
function settings(fetch) {
  const elements = new Map(), requests = [];
  function el(id) {
    if (!elements.has(id)) elements.set(id, {
      value:'', textContent:'', hidden:false, disabled:false, listeners:{}, open:false,
      addEventListener(name, fn) { this.listeners[name] = fn; },
      querySelectorAll() { return []; },
      showModal() { this.open = true; },
      close() { this.open = false; this.listeners.close?.(); },
    });
    return elements.get(id);
  }
  const context = {document:{getElementById:el}, AbortSignal, setInterval(){return 1;}, clearInterval(){},
    fetch:async (...args) => { requests.push(args); return fetch(...args); }};
  vm.runInNewContext(source, context);
  return {el, requests};
}
const response = data => ({ok:true, json:async()=>data});

test('connecting sends a key once, clears the field, and displays shared upload counts', async () => {
  const ui = settings(async (_, options) => response(options.method === 'PUT' ? connected : {connected:false}));
  ui.el('readwise-settings').listeners.click(); await flush();
  ui.el('readwise-token').value = 'my-secret-key';
  ui.el('readwise-form').listeners.submit({preventDefault(){}}); await flush();
  assert.equal(JSON.parse(ui.requests[1][1].body).token, 'my-secret-key');
  assert.equal(ui.el('readwise-token').value, '');
  assert.match(ui.el('readwise-summary').textContent, /4 uploaded · 0 waiting/);
  assert.equal(ui.el('readwise-connection').hidden, false);
  ui.el('readwise-token').value = 'unsaved'; ui.el('readwise-close').listeners.click();
  assert.equal(ui.el('readwise-token').value, '');
});

test('pause and disconnect use the integration API without exposing the stored key', async () => {
  const ui = settings(async (_, options) => response(options.method === 'DELETE' ? {connected:false} : connected));
  ui.el('readwise-settings').listeners.click(); await flush();
  ui.el('readwise-enabled').listeners.change({target:{checked:false}}); await flush();
  assert.deepEqual(JSON.parse(ui.requests[1][1].body), {enabled:false});
  ui.el('readwise-disconnect').listeners.click(); await flush();
  assert.equal(ui.requests[2][1].method, 'DELETE');
  assert.equal(ui.el('readwise-connection').hidden, true);
});

test('a stale status response cannot undo a successful connection', async () => {
  let resolve;
  const pending = new Promise(done => { resolve = done; });
  const ui = settings(async (_, options) => options.method === 'GET' ? pending : response(connected));
  ui.el('readwise-settings').listeners.click();
  ui.el('readwise-token').value = 'key';
  ui.el('readwise-form').listeners.submit({preventDefault(){}}); await flush();
  resolve(response({connected:false})); await flush();
  assert.equal(ui.el('readwise-connection').hidden, false);
});

test('connection errors leave settings usable and preserve the entered key for retry', async () => {
  const ui = settings(async (_, options) => options.method === 'GET' ? response({connected:false}) : {ok:false,json:async()=>({detail:'Readwise rejected this API key.'})});
  ui.el('readwise-settings').listeners.click(); await flush();
  ui.el('readwise-token').value = 'bad-key';
  ui.el('readwise-form').listeners.submit({preventDefault(){}}); await flush();
  assert.equal(ui.el('readwise-token').value, 'bad-key');
  assert.match(ui.el('readwise-error').textContent, /rejected/);
  assert.equal(ui.el('readwise-upload').disabled, true);
});
