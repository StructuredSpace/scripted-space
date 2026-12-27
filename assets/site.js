'use strict';
const $ = (what, where = document) => where.querySelector(what);
const all = (what, where = document) => [...where.querySelectorAll(what)];
const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));

/* ---------- player ---------- */
const bar = $('#player'), audio = $('#audio'), seek = $('#seek'), toggle = $('#toggle'), speed = $('#speed');
const clock = s => { s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60; return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0'); };
let now = null, dragging = false, startAt = 0, savedAt = 0;
const memory = {
  read() { try { return JSON.parse(localStorage.getItem('player')); } catch { return null; } },
  write() { try { localStorage.setItem('player', JSON.stringify({ ...now, at: audio.currentTime || startAt })); } catch { /* private browsing */ } }
};
const length = () => Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : now ? now.seconds : 0;

function show(message) {
  const at = dragging ? +seek.value : audio.currentTime || startAt, total = length();
  if (!dragging) { seek.max = Math.max(1, Math.round(total)); seek.value = at; }
  seek.style.setProperty('--p', (total ? at / total * 100 : 0) + '%');
  seek.setAttribute('aria-valuetext', `${clock(at)} of ${clock(total)}`);
  $('#player-time').textContent = message || `${clock(at)} of ${clock(total)}`;
}
function marks() {
  const on = !audio.paused;
  all('[data-play]').forEach(b => {
    const mine = now && b.dataset.play === now.slug && on;
    b.classList.toggle('on', !!mine);
    b.setAttribute('aria-label', (mine ? 'Pause ' : 'Play ') + b.dataset.title);
    const words = b.classList.contains('wide') && $('span', b);
    if (words) { words.dataset.words ||= words.textContent; words.textContent = mine ? 'Pause' : words.dataset.words; }
  });
  toggle.classList.toggle('on', on);
  toggle.setAttribute('aria-label', on ? 'Pause' : 'Play');
}
function load(episode, at = 0) {
  now = episode; startAt = at;
  bar.hidden = false; document.body.classList.add('playing-bar');
  $('#player-title').textContent = now.title;
  $('#player-title').href = $('#player-cover').href = now.page;
  $('img', $('#player-cover')).src = now.cover;
  audio.src = now.src;
  if ('mediaSession' in navigator) navigator.mediaSession.metadata = new MediaMetadata({ title: now.title, artist: 'Scripted Space', artwork: [{ src: now.cover }] });
  show(); marks();
}
function start() {
  toggle.classList.add('waiting');
  audio.play().catch(problem => { if (problem.name !== 'AbortError') { toggle.classList.remove('waiting'); show("Couldn't play. Check your internet."); marks(); } });
}
const jump = by => { const to = clamp((audio.currentTime || startAt) + by, 0, Math.max(0, length() - 1)); if (audio.readyState) audio.currentTime = to; else startAt = to; show(); };
document.addEventListener('click', event => {
  const button = event.target.closest('[data-play]');
  if (!button) return;
  const d = button.dataset;
  if (now && now.slug === d.play) return audio.paused ? start() : audio.pause();
  const before = memory.read();
  load({ slug: d.play, src: d.src, title: d.title, seconds: +d.seconds, cover: new URL(d.cover, location.href).href, page: new URL(d.page, location.href).href }, before && before.slug === d.play ? before.at : 0);
  start();
});
toggle.addEventListener('click', () => audio.paused ? start() : audio.pause());
$('#back').addEventListener('click', () => jump(-15));
$('#forward').addEventListener('click', () => jump(30));
speed.addEventListener('click', () => {
  const steps = [1, 1.25, 1.5, 2], next = steps[(steps.indexOf(audio.playbackRate) + 1) % steps.length];
  audio.defaultPlaybackRate = audio.playbackRate = next;
  speed.textContent = next + '×'; speed.setAttribute('aria-label', `Speed, now ${next} times`);
});
seek.addEventListener('input', () => { dragging = true; show(); });
seek.addEventListener('change', () => { if (audio.readyState) audio.currentTime = +seek.value; else startAt = +seek.value; dragging = false; show(); });
audio.addEventListener('loadedmetadata', () => { if (startAt) { audio.currentTime = Math.min(startAt, Math.max(0, audio.duration - 2)); startAt = 0; } show(); });
audio.addEventListener('timeupdate', () => { show(); if (Math.abs(audio.currentTime - savedAt) > 4) { savedAt = audio.currentTime; memory.write(); } });
audio.addEventListener('waiting', () => toggle.classList.add('waiting'));
audio.addEventListener('playing', () => { toggle.classList.remove('waiting'); marks(); });
audio.addEventListener('play', marks);
audio.addEventListener('pause', () => { toggle.classList.remove('waiting'); marks(); memory.write(); });
audio.addEventListener('ended', () => { audio.currentTime = 0; marks(); memory.write(); });
if ('mediaSession' in navigator) {
  const keys = { play: start, pause: () => audio.pause(), seekbackward: () => jump(-15), seekforward: () => jump(30), seekto: e => { audio.currentTime = e.seekTime; } };
  for (const [key, does] of Object.entries(keys)) { try { navigator.mediaSession.setActionHandler(key, does); } catch { /* not on this phone */ } }
}

/* ---------- moving between pages without stopping the sound ---------- */
let leaving = null;
async function go(url, back) {
  leaving?.abort(); const mine = leaving = new AbortController();
  try {
    const reply = await fetch(url, { signal: mine.signal });
    if (!reply.ok) throw new Error(reply.status);
    const page = new DOMParser().parseFromString(await reply.text(), 'text/html');
    if (!$('main', page)) throw new Error('not a page');
    for (const name of ['src', 'href', 'data-cover', 'data-page']) all(`[${name}]`, page).forEach(e => e.setAttribute(name, new URL(e.getAttribute(name), url).href));
    all('[srcset]', page).forEach(e => { e.srcset = e.getAttribute('srcset').split(', ').map(s => { const [file, width] = s.split(' '); return new URL(file, url).href + ' ' + width; }).join(', '); });
    if (!back) history.pushState(null, '', url);
    document.title = page.title;
    const bar = document.body.classList.contains('playing-bar');
    document.body.className = page.body.className; document.body.classList.toggle('playing-bar', bar);
    for (const part of ['.top', 'main', '.foot']) $(part).replaceWith(document.adoptNode($(part, page)));
    ready(); marks();
    if (url.hash && $(url.hash)) $(url.hash).scrollIntoView(); else if (!back) scrollTo(0, 0);
    $('main').focus({ preventScroll: true });
  } catch (problem) { if (problem.name !== 'AbortError') location.href = url; }
}
document.addEventListener('click', event => {
  const link = event.target.closest('a[href]');
  if (!link || !now || audio.paused || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const url = new URL(link.href);
  if (url.origin !== location.origin || !/(\/|\.html)$/.test(url.pathname) || (url.pathname === location.pathname && url.hash)) return;
  event.preventDefault(); go(url);
});
let shownPath = location.pathname;
addEventListener('popstate', () => { if (location.pathname !== shownPath) go(new URL(location.href), true); });

/* ---------- each page ---------- */
function ready() {
  shownPath = location.pathname;
  all('img[loading=lazy]').forEach(i => { i.src = i.src; });  // full addresses, so they still work after the address changes
  const find = $('#find');
  if (find) find.addEventListener('input', () => {
    const words = find.value.toLowerCase().split(/\s+/).filter(Boolean); let count = 0;
    all('.row').forEach(row => { row.hidden = !words.every(w => row.dataset.find.includes(w)); count += !row.hidden; });
    all('.year').forEach(year => { year.hidden = !$('.row:not([hidden])', year); });
    $('#found').textContent = words.length ? (count ? `${count} episode${count > 1 ? 's' : ''} found` : 'No episode matches that. Try a shorter word.') : '';
  });
}

all('link[rel*=icon]').forEach(l => { l.href = l.href; });
const before = memory.read();
if (before && before.slug && before.at > 5 && before.at < before.seconds - 20 && /^https:/.test(before.src)) load(before, before.at);
ready();
