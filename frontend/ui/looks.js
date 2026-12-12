/* Signal: the app's look (black on yellow, hard edges, poster type). CSS in looks.css (results page) and looks-stage.css
   (landing, shell, motion). Frontend only. It reads what the page already fetched (`state`, `videosOf`, `bestVideo`, ...),
   shows nothing the API did not return, and degrades to the plain page if any of those names go away. `?skin=0` shows the
   page without it; remove it for good by deleting the <link> and <script> lines for looks*.css / looks.js in index.html. */
(() => {
  'use strict';
  const root = document.documentElement;

  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') n.className = v;
      else if (typeof v === 'function') n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? '' : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) n.append(kid instanceof Node ? kid : String(kid));
    return n;
  }
  // The page's own script declares these at top level; a classic script can read them by name. Missing ones stay undefined.
  const g = (f) => { try { return f(); } catch { return undefined; } };
  const app = () => ({
    state: g(() => state), key: g(() => key), videosOf: g(() => videosOf), bestVideo: g(() => bestVideo), fmt: g(() => fmt), date: g(() => date),
    PLATFORM: g(() => PLATFORM), openPlayer: g(() => openPlayer), visibleCreators: g(() => visibleCreators), select: g(() => select),
    closePanel: g(() => closePanel), rowFor: g(() => rowFor), setUntapped: g(() => setUntapped), setContact: g(() => setContact), setSort: g(() => setSort),
  });

  // ---- on unless the URL says ?skin=0. Set before first paint.
  const look = new URLSearchParams(location.search).get('skin') === '0' ? 0 : 5;
  if (look) root.dataset.look = String(look);

  // ---- results rows: the quote with its timestamp and a strip of the creator's real frames (nothing when there is none)
  const FRAMES = 4;
  function excerpt(q) {
    const text = q.text || '', hit = q.hit;
    if (!(hit && text)) return [text];
    const a = Math.max(0, hit[0] - 100), z = Math.min(text.length, hit[1] + 100);
    return [(a ? '…' : '') + text.slice(a, hit[0]), el('mark', {}, text.slice(hit[0], hit[1])), text.slice(hit[1], z) + (z < text.length ? '…' : '')];
  }
  function enhanceRows() {
    const tbody = document.getElementById('rows');
    const table = tbody && tbody.closest('table');
    if (!tbody || !table) return;
    // Rows are laid out as grids, which drops native table semantics in some browsers: say it explicitly.
    const roles = look ? { table: 'table', thead: 'rowgroup', tbody: 'rowgroup', tr: 'row', th: 'columnheader', td: 'cell' } : null;
    for (const n of [table, ...table.querySelectorAll('thead, tbody, tr, th, td')]) {
      const t = n.tagName.toLowerCase();
      if (roles) n.setAttribute('role', roles[t]); else if (n.getAttribute('role') === 'table' || /^(rowgroup|row|columnheader|cell)$/.test(n.getAttribute('role') || '')) n.removeAttribute('role');
    }
    const st = app().state;
    if (!look || !st || !st.data) return;
    const key = app().key, videosOf = app().videosOf, bestVideo = app().bestVideo, fmt = app().fmt, date = app().date, PLATFORM = app().PLATFORM || {};
    const openPlayer = app().openPlayer;
    if (!key || !videosOf || !bestVideo || !fmt || !date) return;
    let fresh = 0;
    for (const tr of tbody.children) {
      if (!tr.dataset.key || tr.dataset.lk) continue;
      const c = st.data.creators.find((x) => key(x) === tr.dataset.key);
      const cell = tr.children[2];
      if (!c || !cell) continue;
      tr.dataset.lk = '1';
      tr.style.setProperty('--n', String(fresh++));
      tr.classList.add('lk-enter');
      tr.addEventListener('animationend', () => tr.classList.remove('lk-enter'), { once: true });
      cell.classList.add('lk-cell');
      const vids = videosOf(c), best = bestVideo(vids), q = best && best.quote;
      if (q && q.text) {
        cell.append(el('span', { class: 'lk-quote', dir: 'auto' }, ...excerpt(q)));
        cell.append(el('span', { class: 'lk-meta' },
          `${PLATFORM[best.platform] || best.platform}`,
          best.views ? ` · ${fmt(best.views)} views` : ' · views unavailable',
          best.publishedAt ? ` · ${date(best.publishedAt)}` : ''));
      }
      const seen = new Set(), picks = [];
      for (const v of [best, ...vids]) {
        if (!v) continue;
        const src = (v.quote && v.quote.frame) || v.thumb;
        if (!src || seen.has(src)) continue;
        seen.add(src); picks.push([v, src]);
        if (picks.length >= FRAMES) break;
      }
      if (picks.length) {
        cell.append(el('span', { class: 'lk-frames' }, ...picks.map(([v, src]) => {
          const at = v.quote && v.quote.start != null ? ` at ${Math.floor(v.quote.start / 60)}:${String(Math.floor(v.quote.start % 60)).padStart(2, '0')}` : '';
          const img = el('img', { src, alt: '', loading: 'lazy', width: 72, height: 128 });
          img.addEventListener('error', () => img.closest('.lk-frame')?.remove());
          return el('button', {
            type: 'button', class: 'lk-frame', 'aria-label': `${v.id ? 'Play' : 'Open'} the ${PLATFORM[v.platform] || v.platform} video by @${c.handle}${at}`,
            onclick: (e) => {
              e.stopPropagation();
              if (v.id && openPlayer) openPlayer(v.id, img, { start: v.quote && v.quote.start != null ? v.quote.start : null });
              else if (v.url) window.open(v.url, '_blank', 'noopener');
            },
          }, img);
        })));
      }
    }
  }

  // ---- filter bar: a result count line and a "Clear filters" chip
  function syncFilters() {
    const tools = document.querySelector('.board-tools');
    const head = document.querySelector('.board-head');
    if (!tools || !head) return;
    let clear = tools.querySelector('.lk-clear');
    if (!clear) {
      clear = el('button', {
        type: 'button', class: 'lk-clear', hidden: true, onclick: () => {
          const s = app().setUntapped, c = app().setContact, o = app().setSort;
          if (s) s(false); if (c) c(false); if (o) o('score');
        },
      }, 'Clear filters');
      tools.append(clear);
    }
    const u = document.getElementById('untapped'), c = document.getElementById('contactable');
    const sort = document.querySelector('input[name="sort"]:checked');
    clear.hidden = !((u && u.checked) || (c && c.checked) || (sort && sort.value !== 'score'));
    let count = head.querySelector('.lk-count');
    if (!count) { count = el('p', { class: 'lk-count', 'aria-live': 'polite' }); head.append(count); }
    const st = app().state, visible = app().visibleCreators;
    if (st && st.data && visible && !st.live) {
      const list = visible(), shown = st.showAll ? list.length : Math.min(25, list.length);
      count.textContent = `Showing ${shown} of ${list.length} advocate${list.length === 1 ? '' : 's'}${list.length !== st.data.creators.length ? `, filtered from ${st.data.creators.length}` : ''}`;
    } else count.textContent = '';
  }

  // ---- creator panel: a step bar (1 of N, previous, next, close) and an action bar that stays in view
  function decoratePanel() {
    const detail = document.getElementById('detail');
    const st = app().state;
    if (!detail || !st || !st.data) return;
    const body = detail.querySelector('.detail-body');
    if (!look || !body) { detail.querySelector('.lk-panelbar')?.remove(); detail.querySelector('.lk-foot')?.remove(); return; }
    const key = app().key, visible = app().visibleCreators, select = app().select, closePanel = app().closePanel, rowFor = app().rowFor;
    if (key && visible && select && !detail.querySelector('.lk-panelbar')) {
      const list = visible(), i = list.findIndex((c) => key(c) === st.selected);
      const go = (d) => {
        const next = list[i + d];
        if (!next) return;
        select(key(next));
        const tr = rowFor && rowFor(key(next));
        if (tr) { tr.scrollIntoView({ block: 'nearest' }); tr.tabIndex = 0; }
      };
      detail.prepend(el('div', { class: 'lk-panelbar' },
        el('button', { type: 'button', class: 'lk-step', 'aria-label': 'Previous creator', disabled: i <= 0, onclick: () => go(-1) }, '‹'),
        el('span', { class: 'lk-of', 'aria-live': 'polite' }, i >= 0 ? `${i + 1} of ${list.length}` : ''),
        el('button', { type: 'button', class: 'lk-step', 'aria-label': 'Next creator', disabled: i < 0 || i >= list.length - 1, onclick: () => go(1) }, '›'),
        el('span', { class: 'lk-grow' }),
        closePanel ? el('button', { type: 'button', class: 'lk-step lk-close', 'aria-label': 'Close panel', onclick: () => closePanel() }, '×') : null));
    }
    if (!detail.querySelector('.lk-foot')) {
      const copy = body.querySelector('.outreach-actions .u-btn');
      const invite = body.querySelector('.detail-invite');
      const profile = body.querySelector('.detail-links a.link');
      if (copy || invite || profile) {
        detail.append(el('div', { class: 'lk-foot' },
          copy ? el('button', { type: 'button', class: 'u-btn u-btn-sm lk-primary', onclick: () => copy.click() }, 'Copy outreach message') : null,
          invite ? el('a', { class: 'u-btn u-btn-sm', href: invite.getAttribute('href') }, 'Invite to collab') : null,
          profile ? el('a', { class: 'u-btn u-btn-sm u-btn-ghost', href: profile.getAttribute('href'), target: '_blank', rel: 'noopener' }, 'Profile ↗') : null));
      }
    }
  }

  // ---- the landing: a decorative scene behind the hero (aria-hidden), built from what the page already has
  const SVG = 'http://www.w3.org/2000/svg';
  function stage() {
    const hero = document.querySelector('.b-hero');
    if (!hero) return;
    hero.querySelectorAll(':scope > .lk-scene').forEach((n) => n.remove());
    if (!look) return;
    const scene = el('div', { class: 'lk-scene', 'aria-hidden': 'true' });
    {
      const svg = document.createElementNS(SVG, 'svg');
      svg.setAttribute('viewBox', '0 0 160 160');
      const path = document.createElementNS(SVG, 'path');
      path.setAttribute('id', 'lk-ring'); path.setAttribute('fill', 'none');
      path.setAttribute('d', 'M80,80 m-58,0 a58,58 0 1,1 116,0 a58,58 0 1,1 -116,0');
      const circle = document.createElementNS(SVG, 'circle');
      circle.setAttribute('cx', '80'); circle.setAttribute('cy', '80'); circle.setAttribute('r', '78');
      const text = document.createElementNS(SVG, 'text');
      const tp = document.createElementNS(SVG, 'textPath');
      tp.setAttribute('href', '#lk-ring');
      tp.textContent = 'Said on camera · not tagged · not paid · ';
      text.append(tp);
      const mid = document.createElementNS(SVG, 'text');
      mid.setAttribute('x', '80'); mid.setAttribute('y', '89'); mid.setAttribute('text-anchor', 'middle'); mid.setAttribute('class', 'lk-stamp-c');
      mid.textContent = '★';
      svg.append(circle, path, text, mid);
      scene.append(el('div', { class: 'lk-stamp' }, svg));
    }
    const fig = hero.querySelector(':scope > .hero-stage');
    if (fig) fig.after(scene); else hero.prepend(scene);
  }
  // How it works: each step (and its sample card) lights up as it scrolls into view, instead of the pinned scroll-through
  function storyLights() {
    const story = document.querySelector('.b-story');
    if (!story) return;
    const steps = [...story.querySelectorAll('.story-steps > li')];
    const cards = [...story.querySelectorAll('.story-visual > .bsv')];
    const light = (i) => {
      steps[i]?.classList.add('lk-lit'); cards[i]?.classList.add('lk-lit');
      story.style.setProperty('--lk-q', String(steps.filter((s) => s.classList.contains('lk-lit')).length / steps.length));
    };
    const still = matchMedia('(prefers-reduced-motion: reduce)').matches || root.dataset.motion === 'reduce' || !('IntersectionObserver' in window);
    if (still) { steps.forEach((_, i) => light(i)); return; }
    // steps that arrive together (a row of four) unlock one after another
    let queue = Promise.resolve();
    const later = (i) => { queue = queue.then(() => new Promise((r) => { light(i); setTimeout(r, 380); })); };
    const io = new IntersectionObserver((es) => {
      for (const e of es.filter((x) => x.isIntersecting).sort((x, y) => steps.indexOf(x.target) - steps.indexOf(y.target))) { later(steps.indexOf(e.target)); io.unobserve(e.target); }
    },
      { rootMargin: '0px 0px -25% 0px', threshold: 0.2 });
    steps.forEach((s) => io.observe(s));
  }

  function watch() {
    const rows = document.getElementById('rows'), detail = document.getElementById('detail');
    const run = () => { enhanceRows(); syncFilters(); };
    if (rows) new MutationObserver(run).observe(rows, { childList: true });
    if (detail) new MutationObserver(decoratePanel).observe(detail, { childList: true });
    for (const sel of ['#untapped', '#contactable', 'input[name="sort"]']) for (const n of document.querySelectorAll(sel)) n.addEventListener('change', () => setTimeout(syncFilters, 0));
    const more = document.getElementById('more');
    if (more) more.addEventListener('click', () => setTimeout(syncFilters, 0));
  }

  const boot = () => { if (!look) return; watch(); storyLights(); enhanceRows(); decoratePanel(); syncFilters(); stage(); };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
