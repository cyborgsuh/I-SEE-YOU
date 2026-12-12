/* Motion on top of the Signal look (see wow.css): tab wipe on every page; on the search page a scan of the returned videos,
   rolling numbers, a podium for the top three, a printing receipt and hero cards that turn over to a real quote.
   Frontend only. It reads what the page already fetched (`state`) or saved searches from the API and shows nothing else.
   Off with reduced motion. Remove the wow.css / wow.js lines from a page to turn it off there. */
(() => {
  'use strict';
  const root = document.documentElement;
  const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches || root.dataset.motion === 'reduce';
  const $ = (s, p = document) => p.querySelector(s);
  const g = (f) => { try { return f(); } catch { return undefined; } };
  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') n.className = v; else n.setAttribute(k, v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) n.append(kid instanceof Node ? kid : String(kid));
    return n;
  }
  const compact = (n) => g(() => window.U.fmt(Number(n), 'compact')) || String(n);

  // ---------------------------------------------------------------- tab wipe
  const WIPE = 'wow-wipe';
  function wipe(cls) { const w = el('div', { class: `wow-wipe ${cls}`, 'aria-hidden': 'true' }, el('i'), el('i'), el('i')); root.append(w); return w; }
  if (g(() => sessionStorage.getItem(WIPE)) && !still()) {
    const w = wipe('is-out');
    setTimeout(() => w.remove(), 700);
  }
  g(() => sessionStorage.removeItem(WIPE));
  addEventListener('pageshow', (e) => { if (e.persisted) document.querySelectorAll('.wow-wipe').forEach((n) => n.remove()); });
  document.addEventListener('click', (e) => {
    if (e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || still()) return;
    const a = e.target.closest && e.target.closest('.u-appnav a[href], a.u-logo[href]');
    if (!a || a.target === '_blank') return;
    const url = new URL(a.href, location.href);
    if (url.origin !== location.origin || url.pathname.replace(/\/$/, '') === location.pathname.replace(/\/$/, '')) return;
    e.preventDefault();
    wipe('is-in');
    g(() => sessionStorage.setItem(WIPE, '1'));
    setTimeout(() => { location.href = url.href; }, 400);
  });

  // ---------------------------------------------------------------- the search page
  const STAMP = { spoken: 'Said on camera', tagged: 'In caption', seen: 'Shown', onscreen: 'On screen', sponsored: 'Sponsored', owned: 'Brand account', unverified: 'Fuzzy match' };
  const st = () => g(() => state);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // ---- scan: a black board fills with the returned videos, each stamped with how the brand appears in it
  const MAX_SHOTS = 18;
  let scan = null;
  function scanOpen(brand, live) {
    scanClose(true);
    const wall = el('div', { class: 'wow-scan-wall' }), n = el('b', {}, '0');
    const node = el('div', { class: 'wow-scan', 'aria-hidden': 'true' },
      el('div', { class: 'wow-scan-head' }, el('span', { class: 'wow-scan-eyebrow' }, live ? 'Asking Oriane' : 'Opening the saved search'),
        el('h2', {}, 'Listening for ', el('mark', {}, brand))),
      wall, el('div', { class: 'wow-scan-foot' }, n, el('span', {}, 'videos heard')), el('i', { class: 'wow-scan-line' }));
    document.body.append(node);
    scan = { node, wall, n, live, t0: performance.now(), seen: new Set(), queue: [], shown: 0, heard: 0, timer: 0, closing: false };
  }
  function scanFeed(videos) {
    if (!scan || scan.closing) return;
    scan.heard = videos.length;
    for (const v of videos) {
      if (scan.seen.has(v.id)) continue;
      scan.seen.add(v.id);
      if (v.thumb && scan.seen.size <= 60) scan.queue.push(v);
    }
    if (!scan.timer) scanNext();
  }
  function scanNext() {
    const s = scan;
    if (!s || s.closing) return;
    s.n.textContent = String(Math.min(s.heard, Math.max(Number(s.n.textContent) || 0, Math.round(s.heard * Math.min(1, (s.shown + 1) / Math.min(MAX_SHOTS, s.queue.length + s.shown || 1))))));
    const v = s.shown < MAX_SHOTS ? s.queue.shift() : null;
    if (!v) { s.timer = 0; s.n.textContent = String(s.heard); return; }
    const img = el('img', { src: v.thumb, alt: '' });
    const shot = el('figure', { class: 'wow-shot', style: `--r: ${((s.shown * 37) % 9) - 4}deg; --n: ${s.shown}` }, img, el('b', { class: `k-${v.kind}` }, STAMP[v.kind] || 'Match'));
    img.addEventListener('error', () => shot.remove());
    s.wall.append(shot);
    s.shown++;
    s.timer = setTimeout(scanNext, 70);
  }
  function scanClose(now, then) {
    const s = scan;
    if (!s || s.closing) return;
    s.closing = true;
    clearTimeout(s.timer);
    scan = null;
    if (now) { s.node.remove(); return; }
    s.n.textContent = String(s.heard);
    s.node.classList.add('is-out');
    setTimeout(() => s.node.remove(), 720);
    if (then) setTimeout(then, 300);
  }

  // ---- numbers roll into place, digit by digit from the left
  function roll(node, delay) {
    const final = node.dataset.uCount != null ? g(() => window.U.fmt(Number(node.dataset.uCount), node.dataset.uFormat || undefined)) || node.textContent : node.textContent;
    if (!/\d/.test(final)) return;
    const chars = [...final], digits = chars.filter((c) => /\d/.test(c)).length;
    const t0 = performance.now() + delay, dur = 700 + digits * 90;
    node.style.fontVariantNumeric = 'tabular-nums';
    const timer = setInterval(() => {
      const p = (performance.now() - t0) / dur;
      if (!node.isConnected) { clearInterval(timer); return; }
      if (p >= 1) { clearInterval(timer); node.textContent = final; return; }
      let seen = 0;
      node.textContent = chars.map((c) => (/\d/.test(c) ? (seen++ < Math.floor(Math.max(0, p) * (digits + 1)) ? c : String(Math.floor(Math.random() * 10))) : c)).join('');
    }, 45);
  }

  // ---- what plays when the board lifts: highlights slam, numbers roll, the top three drop in, the rest follow
  function reveal() {
    const results = $('#results');
    if (!results || results.hidden || still()) return;
    const tagged = [];
    const tag = (n, cls, i) => { n.style.setProperty('--i', String(i)); n.classList.add(cls); tagged.push([n, cls]); };
    [...document.querySelectorAll('#summary strong')].forEach((n, i) => tag(n, 'wow-slam', i));
    [...document.querySelectorAll('#stats .istat')].forEach((n, i) => tag(n, 'wow-slam-card', i));
    [...document.querySelectorAll('#summary .num')].forEach((n, i) => roll(n, i * 140));
    [...document.querySelectorAll('#stats .num')].forEach((n, i) => roll(n, 500 + i * 110));
    setTimeout(() => { for (const [n, cls] of tagged) n.classList.remove(cls); }, 3600);
    podium();
  }

  // The board sits under the headline: its rows wait, then play once they are on screen.
  let podiumIo = null;
  function podium() {
    const tbody = $('#rows');
    const rows = [...document.querySelectorAll('#rows > tr[data-key]')];
    if (podiumIo) podiumIo.disconnect();
    if (!tbody || !rows.length || !('IntersectionObserver' in window)) return;
    tbody.classList.add('wow-wait');
    podiumIo = new IntersectionObserver((es) => {
      if (!es.some((e) => e.isIntersecting)) return;
      podiumIo.disconnect();
      const now = [...document.querySelectorAll('#rows > tr[data-key]')];
      now.forEach((tr, i) => { tr.classList.remove('lk-enter'); tr.style.setProperty('--i', String(i < 3 ? i : i - 3)); tr.classList.add(i < 3 ? 'wow-drop' : 'wow-follow'); });
      const sort = $('input[name="sort"]:checked');
      if (now[0] && (!sort || sort.value === 'score') && !$('#untapped')?.checked && !$('#contactable')?.checked && now[0].firstElementChild) {
        now[0].querySelector('.wow-top')?.remove();
        now[0].firstElementChild.append(el('span', { class: 'wow-top', 'aria-hidden': 'true' }, 'Top advocate'));
      }
      const board = tbody.closest('table');
      if (board) board.classList.add('wow-thud');
      tbody.classList.remove('wow-wait');
      setTimeout(() => { for (const tr of now) tr.classList.remove('wow-drop', 'wow-follow'); if (board) board.classList.remove('wow-thud'); }, 3200);
    }, { rootMargin: '0px 0px -30% 0px' });
    podiumIo.observe(rows[0]);
  }

  // ---- when to play: a live search (rows stream in) or a saved search opening
  let lastId = null, wasLive = false, poll = 0;
  function tick() {
    const s = st(), results = $('#results');
    if (!s || !results) return;
    const live = !!s.live, id = g(() => s.data.search.id), hidden = results.hidden;
    if (still()) { wasLive = live; lastId = id; return; }
    if (live && !wasLive) { scanOpen(($('#brand') && $('#brand').value.trim()) || 'your brand', true); lastSel = null; }
    if (live) {
      if (scan && !results.classList.contains('no-data') && s.data) scanFeed(s.data.videos);
      if (scan && (performance.now() - scan.t0 > 6500 || (scan.shown >= 12 && performance.now() - scan.t0 > 2600))) scanClose(false, reveal);
      lastId = id;
    } else if (wasLive) {
      lastId = id;
      if (scan) { if (!hidden && s.data) scanFeed(s.data.videos); sleep(hidden ? 0 : 900).then(() => scanClose(false, hidden ? null : reveal)); } else if (!hidden) reveal();
    } else if (hidden) {
      lastId = null;
      if (scan && scan.live) scanClose(true);
    } else if (id != null && id !== lastId && s.data) {
      lastId = id; lastSel = null;
      scanOpen(s.data.search.brand, false);
      scanFeed(s.data.videos);
      sleep(2300).then(() => scanClose(false, reveal));
    }
    wasLive = live;
    clearInterval(poll);
    if (scan) poll = setInterval(tick, 250);
  }

  // ---- receipt: prints, and the first quote is typed out
  let lastSel = null;
  function printReceipts() {
    const s = st(), detail = $('#detail');
    if (!s || !detail || still() || !s.selected || s.selected === lastSel || s.live) return;
    const receipts = [...detail.querySelectorAll('.u-receipt')];
    if (!receipts.length) return;
    lastSel = s.selected;
    receipts.slice(0, 4).forEach((r, i) => {
      r.style.setProperty('--i', String(i)); r.classList.add('wow-print');
      r.addEventListener('animationend', () => r.classList.remove('wow-print'), { once: true });
    });
    const quote = receipts[0].querySelector('.u-quote');
    if (quote) type(quote);
  }
  function type(quote) {
    const walker = document.createTreeWalker(quote, NodeFilter.SHOW_TEXT);
    const nodes = [];
    for (let n = walker.nextNode(); n; n = walker.nextNode()) nodes.push([n, [...n.data]]);
    const total = nodes.reduce((sum, [, c]) => sum + c.length, 0);
    if (!total) return;
    const mark = quote.querySelector('mark');
    const height = quote.offsetHeight;
    quote.style.minHeight = `${height}px`;
    for (const [n] of nodes) n.data = '';
    if (mark) mark.style.visibility = 'hidden';
    quote.classList.add('wow-typing');
    const step = Math.max(1, Math.ceil(total / 40));
    let done = 0;
    const timer = setInterval(() => {
      done = Math.min(total, done + step);
      let left = done;
      for (const [n, chars] of nodes) {
        const take = Math.min(left, chars.length);
        n.data = chars.slice(0, take).join('');
        if (mark && mark.contains(n) && take && mark.style.visibility) { mark.style.visibility = ''; mark.classList.add('wow-hit'); }
        left -= take;
      }
      if (done >= total || !quote.isConnected) { clearInterval(timer); quote.classList.remove('wow-typing'); quote.style.minHeight = ''; }
    }, 30);
    setTimeout(() => { for (const [n, chars] of nodes) n.data = chars.join(''); }, 30 * 45 + 200);
  }

  // ---- hero cards: lean with the pointer; with a saved search they show its videos and turn over to the quote
  async function heroCards() {
    const hero = $('.b-hero'), mosaic = $('.hero-mosaic');
    if (!hero || !mosaic) return;
    const imgs = () => [...mosaic.querySelectorAll(':scope > div > img:first-child')].slice(0, 5);
    const cards = new Map();
    let on = null;
    const flip = (img) => {
      if (on === img) return;
      if (on) { on.classList.remove('wow-flip'); cards.get(on).node.classList.remove('is-on'); }
      on = img;
      hero.classList.toggle('wow-hot', !!img);
      if (!img) return;
      const c = cards.get(img), cs = getComputedStyle(img);
      Object.assign(c.node.style, { left: `${img.offsetLeft}px`, top: `${img.offsetTop}px`, width: `${img.offsetWidth}px`, height: `${img.offsetHeight}px`, rotate: cs.rotate, translate: cs.translate });
      c.node.style.setProperty('--d', cs.getPropertyValue('--d') || '0');
      c.rect = img.getBoundingClientRect();
      img.classList.add('wow-flip');
      c.node.classList.add('is-on');
    };
    hero.addEventListener('pointermove', (e) => {
      if (still() || e.pointerType === 'touch') return;
      const r = hero.getBoundingClientRect();
      mosaic.style.setProperty('--wx', ((e.clientX - r.left) / r.width * 2 - 1).toFixed(3));
      mosaic.style.setProperty('--wy', ((e.clientY - r.top) / r.height * 2 - 1).toFixed(3));
      const scene = $('.lk-scene', hero);
      if (scene) { scene.style.setProperty('--wx', mosaic.style.getPropertyValue('--wx')); scene.style.setProperty('--wy', mosaic.style.getPropertyValue('--wy')); }
      const inside = (b) => e.clientX >= b.left && e.clientX <= b.right && e.clientY >= b.top && e.clientY <= b.bottom;
      if (on && inside(cards.get(on).rect)) return;
      flip(e.target.closest('form, a, button, input') ? null : [...cards.keys()].find((img) => img.offsetWidth && inside(img.getBoundingClientRect())) || null);
    });
    hero.addEventListener('pointerleave', () => { flip(null); mosaic.style.setProperty('--wx', '0'); mosaic.style.setProperty('--wy', '0'); });
    hero.addEventListener('click', (e) => {
      if (!on || e.target.closest('form, a, button, input, label')) return;
      const url = cards.get(on).url;
      if (url) window.open(url, '_blank', 'noopener');
    });

    let videos = [];
    try {
      const saved = await (await fetch('/api/searches')).json();
      if (!Array.isArray(saved) || !saved.length) return;
      // One card per saved brand where possible, and a different kind of mention on each.
      const pools = (await Promise.all(saved.slice(0, 5).map(async (s) => {
        const d = await (await fetch(`/api/searches/${s.id}`)).json();
        const brand = d.search && d.search.brand;
        return (d.videos || []).filter((v) => v.thumb && ((v.quote && v.quote.text) || v.caption) && !['sponsored', 'owned', 'unverified'].includes(v.kind))
          .sort((x, y) => (y.quote ? 1 : 0) - (x.quote ? 1 : 0) || Number(y.views || 0) - Number(x.views || 0))
          .map((v) => ({ ...v, brand }));
      }))).filter((p) => p.length);
      const handles = new Set(), kinds = new Set();
      for (let i = 0; videos.length < 5 && pools.some((p) => p.length); i++) {
        const pool = pools[i % pools.length];
        const fresh = (v) => !handles.has(v.handle);
        const at = Math.max(0, [(v) => fresh(v) && !kinds.has(v.kind), (v) => fresh(v) && !kinds.has(v.brand + v.kind), fresh]
          .map((ok) => pool.findIndex(ok)).find((n) => n >= 0) ?? 0);
        const [v] = pool.splice(at, 1);
        if (!v || handles.has(v.handle)) continue;
        handles.add(v.handle); kinds.add(v.kind); kinds.add(v.brand + v.kind);
        videos.push(v);
      }
    } catch { return; }
    imgs().forEach((img, i) => {
      const v = videos[i];
      if (!v) return;
      const probe = new Image();
      probe.onload = () => {
        img.src = v.thumb;
        const q = v.quote && v.quote.text ? v.quote : { text: v.caption };
        const hit = q.hit, a = hit ? Math.max(0, hit[0] - 48) : 0, z = hit ? Math.min(q.text.length, hit[1] + 48) : Math.min(q.text.length, 110);
        const words = hit ? [(a ? '…' : '') + q.text.slice(a, hit[0]), el('mark', {}, q.text.slice(hit[0], hit[1])), q.text.slice(hit[1], z) + (z < q.text.length ? '…' : '')]
          : [q.text.slice(0, z) + (z < q.text.length ? '…' : '')];
        const node = el('aside', { class: 'wow-back', 'aria-hidden': 'true' }, el('b', {}, `${v.brand ? v.brand + ' · ' : ''}${STAMP[v.kind] || 'Match'}`),
          el('q', { dir: 'auto' }, ...words), el('span', {}, `@${v.handle}${Number(v.views) ? ` · ${compact(v.views)} views` : ''}`));
        mosaic.append(node);
        cards.set(img, { node, url: v.url, rect: null });
      };
      probe.src = v.thumb;
    });
  }

  function boot() {
    if (!root.dataset.look || !$('#results')) return;
    const summary = $('#summary'), results = $('#results'), detail = $('#detail');
    if (summary) new MutationObserver(tick).observe(summary, { childList: true });
    new MutationObserver(tick).observe(results, { attributes: true, attributeFilter: ['hidden', 'class'] });
    if (detail) new MutationObserver(printReceipts).observe(detail, { childList: true, subtree: true });
    tick();
    heroCards();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
