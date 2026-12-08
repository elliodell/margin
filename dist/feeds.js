// Feeds: follow RSS/Atom sources from the library page and add entries as books.
// Self-contained; the library's own refresh picks up books added from here.
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// Feed addresses are untrusted: only plain web links are ever made clickable.
const safeLink = url => /^https?:\/\//i.test(url || '') ? url : '';
const open = new Set();
let rendered = '', timer = null, busy = false;

function notify(message) {
  const toast = $('toast');
  toast.textContent = message; toast.style.display = 'block';
  clearTimeout(notify.timer); notify.timer = setTimeout(() => toast.style.display = 'none', 6000);
}
async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (!res.ok) { let message; try { message = (await res.json()).detail; } catch {} throw new Error(typeof message === 'string' ? message : `Request failed (${res.status})`); }
  return res.json();
}
const send = (path, method, body) => api(path, {method, headers: {'Content-Type': 'application/json'}, ...(body ? {body: JSON.stringify(body)} : {})});
const guard = fn => (...args) => Promise.resolve().then(() => fn(...args)).catch(e => notify(e.message));

function when(iso) {
  const date = iso ? new Date(iso) : null;
  return date && !isNaN(date) ? date.toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'}) : '';
}
function host(url) { try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return ''; } }

export function itemAction(item) {
  if (item.bookId) return `<a class="feed-open" href="#/book/${esc(item.bookId)}">Open in library</a>`;
  const job = item.job;
  if (job && job.state !== 'error') return `<span class="feed-job" role="status">${esc(job.message || 'Working…')}${job.percent ? ` · ${Number(job.percent) || 0}%` : ''}</span>`;
  const label = item.audio ? 'Transcribe & add' : 'Add to library';
  return `${job ? `<span class="feed-error" role="alert">${esc(job.message || 'Could not add this entry.')}</span>` : ''}<button class="feed-add" type="button" data-item="${esc(item.id)}">${job ? 'Try again' : label}</button>`;
}
export function feedMarkup(feed) {
  const items = feed.items.map(item => {
    const link = safeLink(item.link);
    return `<li class="feed-item"><div class="feed-item-text"><strong>${esc(item.title)}</strong><small>${[item.audio ? 'Episode' : 'Article', when(item.published)].filter(Boolean).map(esc).join(' · ')}${link ? ` · <a href="${esc(link)}" target="_blank" rel="noopener noreferrer">Original ↗</a>` : ''}</small>${item.summary ? `<p>${esc(item.summary)}</p>` : ''}</div><div class="feed-item-action">${itemAction(item)}</div></li>`;
  }).join('');
  return `<details class="feed" data-id="${esc(feed.id)}"${open.has(feed.id) ? ' open' : ''}><summary><strong>${esc(feed.title || host(feed.url) || 'Feed')}</strong><small>${esc(host(feed.url))} · ${feed.items.length} ${feed.items.length === 1 ? 'entry' : 'entries'}</small></summary>${feed.error ? `<p class="feed-error" role="alert">${esc(feed.error)}</p>` : ''}<div class="feed-tools"><button class="feed-refresh" type="button">Refresh</button><button class="feed-remove" type="button">Unfollow</button></div><ul class="feed-items">${items || '<li class="feed-item"><p>No entries yet.</p></li>'}</ul></details>`;
}

function render(data) {
  const snapshot = JSON.stringify(data);
  if (snapshot === rendered) return;
  rendered = snapshot;
  $('feed-count').textContent = data.feeds.length;
  $('feed-setup').hidden = !data.podcastSetup || !data.feeds.some(f => f.items.some(i => i.audio));
  $('feed-setup').textContent = data.podcastSetup || '';
  const container = $('feeds');
  container.innerHTML = data.feeds.map(feedMarkup).join('');
  for (const el of container.children) {
    const id = el.dataset.id;
    el.ontoggle = () => { el.open ? open.add(id) : open.delete(id); };
    el.querySelector('.feed-refresh').onclick = guard(async () => { render(await send(`/api/feeds/refresh?feed=${id}`, 'POST')); notify('Feed refreshed.'); });
    el.querySelector('.feed-remove').onclick = guard(async () => {
      if (!confirm('Unfollow this feed? Entries already in your library stay there.')) return;
      await send(`/api/feeds/${id}`, 'DELETE'); open.delete(id); await load();
    });
    el.querySelectorAll('.feed-add').forEach(button => button.onclick = guard(async () => {
      button.disabled = true;
      try { await send(`/api/feeds/${id}/items/${button.dataset.item}/import`, 'POST', {voice: $('voice').value}); }
      finally { button.disabled = false; }
      await load();
    }));
  }
  const working = data.feeds.some(f => f.items.some(i => i.job && i.job.state !== 'error'));
  clearTimeout(timer);
  if (working) timer = setTimeout(() => load().catch(() => {}), 3000);
}
async function load() { render(await api('/api/feeds')); }

async function start() {
  if (busy) return; busy = true;
  try {
    await load();
    // Feeds not checked in the last half hour are refreshed by the server.
    render(await send('/api/feeds/refresh', 'POST'));
  } catch {} finally { busy = false; }
}

if (typeof document !== 'undefined' && $('feed-form')) {
  $('feed-form').onsubmit = event => {
    event.preventDefault();
    const input = $('feed-url'), button = $('feed-follow'), url = input.value.trim();
    if (!url) return;
    button.disabled = true; button.textContent = 'Following…';
    guard(async () => {
      try {
        const feed = await send('/api/feeds', 'POST', {url});
        input.value = ''; open.add(feed.id); await load();
        notify(`Following ${feed.title}.`);
      } finally { button.disabled = false; button.textContent = 'Follow'; }
    })();
  };
  document.addEventListener('visibilitychange', () => { if (!document.hidden && document.body.dataset.page === 'library') start(); });
  start();
}
