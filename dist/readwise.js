// The token only lives in this password field until the Mac accepts it.
const element = id => document.getElementById(id);
const dialog = element('readwise-dialog');
let status = null, busy = false, poll = null, revision = 0;

async function request(method = 'GET', body, suffix = '') {
  const response = await fetch('/api/integrations/readwise' + suffix, {
    method, cache: 'no-store', signal: AbortSignal.timeout(20000),
    headers: {'Content-Type': 'application/json'},
    ...(body === undefined ? {} : {body: JSON.stringify(body)}),
  });
  const value = await response.json();
  if (!response.ok) throw new Error(typeof value.detail === 'string' ? value.detail : 'Couldn’t update Readwise. Reconnect to your Mac and try again.');
  return value;
}
function render() {
  const connected = status?.connected === true;
  element('readwise-connection').hidden = !connected;
  element('readwise-enabled').checked = status?.enabled === true;
  element('readwise-connect').textContent = connected ? 'Replace key and connect' : 'Connect Readwise';
  element('readwise-token').placeholder = connected ? 'Replacement API key' : 'Readwise API key';
  element('readwise-summary').textContent = status ? connected
    ? `${status.synced} uploaded · ${status.pending} waiting${status.syncing ? ' · Uploading…' : ''}${status.enabled ? '' : ' · Paused'}`
    : 'Readwise is not connected.' : 'Loading connection…';
  element('readwise-last').textContent = status?.lastSync ? `Last upload: ${new Date(status.lastSync).toLocaleString()}` : '';
  element('readwise-problem').textContent = status?.error || '';
  for (const button of dialog.querySelectorAll('button:not(#readwise-close), input')) button.disabled = busy;
  element('readwise-upload').disabled = busy || !status?.enabled;
}
async function refresh() {
  if (busy || !dialog.open) return;
  const started = revision;
  try {
    const value = await request();
    if (started !== revision) return;
    status = value; element('readwise-error').textContent = ''; render();
  }
  catch { if (started === revision) element('readwise-error').textContent = 'Couldn’t load Readwise settings. Reconnect to your Mac and try again.'; }
}
async function change(method, body, suffix = '') {
  if (busy) return;
  busy = true; revision++; element('readwise-error').textContent = ''; render();
  try { status = await request(method, body, suffix); element('readwise-token').value = ''; }
  catch (error) { element('readwise-error').textContent = error.message; }
  finally { busy = false; render(); }
}
element('readwise-settings').addEventListener('click', () => {
  dialog.showModal(); render(); void refresh();
  clearInterval(poll); poll = setInterval(refresh, 15000);
});
element('readwise-close').addEventListener('click', () => dialog.close());
dialog.addEventListener('close', () => { clearInterval(poll); element('readwise-token').value = ''; });
element('readwise-form').addEventListener('submit', event => {
  event.preventDefault();
  const token = element('readwise-token').value.trim();
  if (token) void change('PUT', {token, enabled: true});
});
element('readwise-enabled').addEventListener('change', event => void change('PUT', {enabled: event.target.checked}));
element('readwise-upload').addEventListener('click', () => void change('POST', undefined, '/sync'));
element('readwise-disconnect').addEventListener('click', () => void change('DELETE'));
