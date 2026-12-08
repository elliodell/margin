import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {feedMarkup, itemAction} from '../dist/feeds.js';

const read = name => readFileSync(new URL('../dist/' + name, import.meta.url), 'utf8');

test('Feed text and addresses from the network are never rendered as markup or scripts', () => {
  const html = feedMarkup({id: 'a'.repeat(32), url: 'https://example.com/feed', title: '<img src=x onerror=1>', error: '<b>bad</b>', items: [
    {id: 'b'.repeat(32), title: '<script>x</script>', link: 'javascript:alert(1)', summary: '"quoted" & <i>tagged</i>', published: 'not a date', audio: false},
    {id: 'c'.repeat(32), title: 'Episode', link: 'https://example.com/e?a=1&b=2', summary: '', published: '2026-12-01T10:00:00+00:00', audio: true},
  ]});
  assert.ok(!/<script|<img|<i>|<b>bad/.test(html));
  assert.ok(!html.includes('javascript:'));
  assert.ok(html.includes('href="https://example.com/e?a=1&amp;b=2" target="_blank" rel="noopener noreferrer"'));
  assert.ok(html.includes('Transcribe &amp; add') || html.includes('Transcribe & add'));
  assert.ok(html.includes('Add to library'));
  assert.ok(html.includes('example.com · 2 entries'));
});

test('An entry shows its library book, its progress, or a retry after a failure', () => {
  assert.match(itemAction({id: 'x', bookId: 'd'.repeat(32)}), /href="#\/book\/d{32}"/);
  const working = itemAction({id: 'x', job: {state: 'working', percent: 40, message: 'Transcribing…'}});
  assert.ok(working.includes('Transcribing… · 40%') && !working.includes('<button'));
  const failed = itemAction({id: 'x', job: {state: 'error', message: '<b>No text</b>'}});
  assert.ok(failed.includes('Try again') && failed.includes('&lt;b&gt;No text'));
});

test('The feeds module ships with the page and the offline shell at one version', () => {
  const version = read('sw.js').match(/const VERSION='([^']+)'/)[1];
  assert.ok(read('index.html').includes(`/feeds.js?v=${version}`));
  assert.ok(read('sw.js').includes("'/feeds.js?v='+VERSION"));
  assert.ok(!read('index.html').replaceAll(version, '').match(/\?v=\d/));
});
