// Compare page: the setup form, saved comparisons, the side-by-side board, the split by place and the steal list.
// All numbers come from GET/POST /api/compare (backend/compare.py); nothing is computed here except bar widths.
(() => {
  const { h, fmt, date } = U;
  const $ = (sel) => document.querySelector(sel);
  const state = { board: null, place: 'cities', live: false, perBrand: 0 };
  const KIND_LABEL = { spoken: 'Said on camera', tagged: 'Tagged', onscreen: 'On screen', seen: 'Seen, not said', sponsored: 'Disclosed ad' };
  const PLATFORM = { tiktok: 'TikTok', instagram: 'Instagram', youtube: 'YouTube' };

  // ---------------------------------------------------------------- data
  async function api(path, options) {
    const res = await fetch(path, options);
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || 'Something went wrong.');
    return body;
  }

  // POST /api/compare streams one JSON event per line: a "brand" per brand resolved, then "done" with the board.
  async function runComparison(payload, onBrand) {
    const res = await fetch('/api/compare', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    if (!res.ok || !res.body) throw new Error((await res.json().catch(() => ({}))).error || 'Something went wrong.');
    const reader = res.body.getReader(), decoder = new TextDecoder();
    let buffer = '', board = null;
    const read = (line) => {
      if (!line.trim()) return;
      const event = JSON.parse(line);
      if (event.type === 'error') throw new Error(event.error);
      if (event.type === 'brand') onBrand(event);
      if (event.type === 'done') board = event.data;
    };
    for (;;) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      const lines = buffer.split('\n');
      buffer = lines.pop();
      lines.forEach(read);
      if (done) break;
    }
    read(buffer);
    if (!board) throw new Error('The comparison stopped before it finished. Run it again: brands already pulled are saved.');
    return board;
  }

  // ---------------------------------------------------------------- small pieces
  const sourcePill = (source) => (source === 'oriane'
    ? h('span', { class: 'u-pill u-pill-warn' }, 'Pulled fresh from Oriane')
    : h('span', { class: 'u-pill u-pill-ok' }, 'Loaded from storage'));
  const loveText = (love) => (love == null ? null : `${love > 0 ? '+' : ''}${love.toFixed(2)}`);
  const loveClass = (love) => (love > 0.05 ? 'love-pos' : love < -0.05 ? 'love-neg' : '');
  const scopeText = (scope) => [scope.country ? `in ${scope.country}` : 'all countries',
    scope.platform === 'all' ? 'all platforms' : PLATFORM[scope.platform], scope.days ? `last ${scope.days} days` : 'all time'].join(' · ');

  // One board cell: the value, an optional note, and a bar scaled to the biggest brand in the row.
  function cell(value, { text, note, max, lead, cls } = {}) {
    const pct = max ? Math.round((100 * value) / max) : 0;
    return h('div', { class: `cell${lead ? ' is-lead' : ''}` },
      h('div', { class: `cell-value ${cls || ''}` }, text != null ? text : fmt(value, 'compact'), note ? h('small', {}, note) : null),
      max != null ? h('div', { class: 'bar' }, h('b', { style: { '--pct': pct } })) : null);
  }

  // ---------------------------------------------------------------- the board
  // Each row: label, hint, and how to read one brand's cell. `num` rows get bars and a bold leader.
  const ROWS = [
    { group: 'Share of voice' },
    { label: 'Share of mentions', hint: 'of the mentions stored for these brands', share: 'mentions' },
    { label: 'Share of views', hint: 'of the views on those mentions', share: 'views' },
    { group: 'Reach' },
    { label: 'Mentions', hint: 'videos where the brand is really said, written or shown', num: (b) => b.mentions },
    { label: 'Total views', hint: 'on those mentions', num: (b) => b.views },
    { label: 'Creators', hint: 'distinct accounts', num: (b) => b.creators },
    { group: 'How the brand shows up' },
    { label: 'Said on camera', hint: 'spoken only: invisible to caption search', num: (b) => b.kinds.said },
    { label: 'Tagged', hint: 'in the caption, hashtags or @mentions', num: (b) => b.kinds.tagged },
    { label: 'On screen', hint: 'brand text in the frame', num: (b) => b.kinds.onScreen },
    { label: 'Seen, not said', hint: 'shown on camera with no text trace', num: (b) => b.kinds.seen },
    { label: 'Disclosed ads', hint: 'paid or co-authored with the brand', num: (b) => b.kinds.paid },
    { group: 'Audience and outreach' },
    { label: 'Audience love', hint: 'comment sentiment, -1 to +1', love: true },
    { label: 'Contact-ready', hint: 'creators with a public email', num: (b) => b.contactReady },
    { group: 'What was searched' },
    { label: 'Videos analysed', hint: "the top matches stored from Oriane's index", plain: (b) => `${fmt(b.analyzed)} of ${fmt(b.indexed)} matched` },
    { label: 'Searched', hint: 'when this brand was pulled from Oriane', plain: (b) => date(b.searchedAt) },
  ];

  function boardRow(row, brands) {
    const cols = brands.length + 1;
    if (row.group) return h('tr', { class: 'group' }, h('th', { colspan: cols, scope: 'colgroup' }, row.group));
    const values = row.num ? brands.map(row.num) : row.share ? brands.map((b) => b.share[row.share] || 0) : row.love ? brands.map((b) => b.love) : [];
    const max = Math.max(0, ...values.filter((v) => v != null));
    const cells = brands.map((b, i) => {
      const v = values[i], lead = max > 0 && v === max && values.filter((x) => x === max).length === 1;
      let body;
      if (row.plain) body = h('div', { class: 'cell' }, h('div', { class: 'cell-value' }, row.plain(b)));
      else if (row.share) body = h('div', { class: 'share' }, b.share[row.share] == null ? cell(0, { text: 'No data' }) : cell(v, { text: `${v}%`, max: 100, lead }));
      else if (row.love) body = v == null ? cell(0, { text: 'Too few comments' }) : cell(v, { text: loveText(v), note: `${b.loveVideos} videos measured`, lead, cls: loveClass(v) });
      else body = cell(v, { max, lead });
      return h('td', { class: i === 0 ? 'col-you' : null }, body);
    });
    return h('tr', {}, h('th', { scope: 'row' }, row.label, h('small', {}, row.hint)), ...cells);
  }

  function renderBoard(board) {
    const { brands } = board;
    $('#board-h').replaceChildren(h('bdi', {}, board.brand), ' vs ', ...board.rivals.flatMap((r, i) => [i ? ', ' : '', h('bdi', {}, r)]));
    $('#board-sub').textContent = `${scopeText(board.scope)} · saved ${date(board.createdAt)}`;
    $('#sources').replaceChildren(...brands.map((b) => h('span', { class: 'u-row', style: { '--gap': '6px' } }, h('b', {}, h('bdi', {}, b.brand)), sourcePill(b.source))),
      h('span', { class: 'u-stamp' }, board.spent
        ? `${board.spent} brand${board.spent > 1 ? 's' : ''} pulled from Oriane just now, the rest read from Postgres`
        : 'Read from Postgres · 0 Oriane calls'));
    $('#board').replaceChildren(
      h('thead', {}, h('tr', {}, h('th', {}, ''), ...brands.map((b, i) => h('th', { scope: 'col', class: i === 0 ? 'col-you' : null },
        h('small', {}, i === 0 ? 'Your brand' : 'Rival'), h('bdi', {}, b.brand))))),
      h('tbody', {}, ...ROWS.map((row) => boardRow(row, brands))));
    $('#board-note').textContent = `Each brand is measured on the videos stored for it: the top ${Math.max(...brands.map((b) => b.analyzed))} matches from Oriane's index for the same filters. `
      + 'Shares compare those stored mentions, not the whole internet. Every number is a count of real videos; nothing is estimated.';
  }

  // ---------------------------------------------------------------- split by place
  function renderPlaces(board) {
    const key = state.place, all = board.brands.flatMap((b) => b[key]);
    const max = Math.max(1, ...all.map((p) => p.mentions));
    $('#places').replaceChildren(...board.brands.map((b, i) => h('div', { class: `u-card u-card-pad place-col${i === 0 ? ' is-you' : ''}` },
      h('h3', {}, h('bdi', {}, b.brand)),
      b[key].length ? h('ul', { class: 'place-list' }, ...b[key].map((p) => h('li', { class: 'place-row' },
        h('div', {}, h('b', { dir: 'auto' }, p.name), h('span', {}, `${p.mentions} mention${p.mentions > 1 ? 's' : ''} · ${fmt(p.views, 'compact')} views`)),
        h('div', { class: `bar${i === 0 ? ' is-you' : ''}` }, h('b', { style: { '--pct': Math.round((100 * p.mentions) / max) } })))))
        : h('p', { class: 'u-muted' }, `No ${key === 'cities' ? 'city' : 'country'} on these videos.`))));
    $('#places-note').textContent = `Location is what Oriane has for the creator or video: ${board.brands.map((b) => `${b.located} of ${b.mentions} ${b.brand} mentions`).join(', ')} carry one.`;
  }

  // ---------------------------------------------------------------- steal list
  function stealCard(c, rank) {
    const r = c.receipt;
    const who = h('div', { class: 'steal-who' },
      h('div', { class: 'steal-id' }, h('span', { class: 'steal-rank' }, String(rank)),
        h('span', { class: 'avatar' }, c.pfp ? h('img', { src: c.pfp, alt: '', loading: 'lazy', onerror: (e) => e.target.replaceWith(c.handle[0].toUpperCase()) }) : c.handle[0].toUpperCase()),
        h('div', { class: 'steal-name' }, h('a', { href: c.profileUrl, target: '_blank', rel: 'noopener' }, h('bdi', {}, '@' + c.handle)),
          h('span', {}, [PLATFORM[c.platform] || c.platform, c.followers ? `${fmt(c.followers, 'compact')} followers` : null, c.location].filter(Boolean).join(' · ')))),
      h('div', { class: 'steal-facts' }, ...c.rivals.map((name) => h('span', { class: 'u-pill' }, 'Talks about ', h('bdi', {}, name))),
        c.paid ? h('span', { class: 'u-pill u-pill-warn', 'data-u-tip': 'At least one of these videos is a disclosed ad for the rival' }, `${c.paid} paid`) : null),
      h('div', { class: 'steal-stats' },
        h('span', {}, h('b', {}, String(c.videos)), ` video${c.videos > 1 ? 's' : ''}`),
        h('span', {}, h('b', {}, fmt(c.views, 'compact')), ' views'),
        c.said ? h('span', {}, h('b', {}, String(c.said)), ' said on camera') : null,
        h('span', { class: loveClass(c.love) }, c.love == null ? 'audience love: too few comments' : `audience love ${loveText(c.love)}`),
        h('span', { 'data-u-tip': 'Advocate score for the rival: loyalty, reach, engagement, said on camera, audience love' }, 'score ', h('b', {}, String(c.score)))),
      h('div', { class: 'steal-contact' }, c.emails.length
        ? [h('a', { href: `mailto:${c.emails[0]}` }, c.emails[0]), h('button', { type: 'button', class: 'u-btn u-btn-sm u-btn-ghost', onclick: () => U.copy(c.emails[0], 'Email copied') }, 'Copy')]
        : h('span', { class: 'u-muted' }, 'No public email')));
    const proof = U.receipt({ ...r, label: `${KIND_LABEL[r.kind] || r.kind} · ${r.rival}`, kind: r.kind === 'onscreen' || r.kind === 'seen' ? 'tagged' : r.kind,
      caption: r.quote ? null : r.caption }, { bare: true });
    return h('article', { class: 'u-card u-card-pad steal-card' }, who, proof);
  }

  function renderSteal(board) {
    const s = board.steal, rivals = board.rivals.join(', ');
    $('#steal-sub').replaceChildren(s.total
      ? `${s.total} creator${s.total > 1 ? 's' : ''} mention ${rivals} and appear in none of the ${s.checkedVideos} videos stored for `
      : `No creator here mentions ${rivals} without also being in the videos stored for `, h('bdi', {}, board.brand), '.',
      s.total > s.creators.length ? ` Showing the top ${s.creators.length}.` : '');
    $('#steal').replaceChildren(...s.creators.map((c, i) => stealCard(c, i + 1)));
  }

  // ---------------------------------------------------------------- page
  function show(board) {
    state.board = board;
    renderBoard(board);
    renderPlaces(board);
    renderSteal(board);
    $('#result').hidden = false;
    $('#empty').hidden = true;
    history.replaceState(null, '', `/compare/${board.id}`);
    document.querySelectorAll('.saved-item').forEach((el) => el.setAttribute('aria-current', String(Number(el.dataset.id) === board.id)));
  }

  async function open(id) {
    try { show(await api(`/api/compare/${id}`)); } catch (e) { U.toast(e.message, { kind: 'error' }); }
  }

  async function loadSaved() {
    const data = await api('/api/compare');
    state.live = data.live;
    state.perBrand = data.videosPerBrand;
    $('#setup-hint').textContent = data.live
      ? `Brands already saved are read from Postgres for free. A brand not stored yet is pulled from Oriane once (up to ${data.videosPerBrand} videos) and saved.`
      : 'Live search is off on this server: comparisons use the brand searches already saved in Postgres.';
    $('#saved').hidden = !data.comparisons.length;
    $('#saved-list').replaceChildren(...data.comparisons.map((c) => h('button', { type: 'button', class: 'saved-item', 'data-id': c.id,
      'aria-current': String(!!state.board && state.board.id === c.id), onclick: () => open(c.id) },
      h('b', {}, h('bdi', {}, c.brand), ' vs ', c.rivals.join(', ')), h('span', {}, `${scopeText(c.scope)} · ${date(c.createdAt)}`))));
    return data.comparisons;
  }

  $('#form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.target, go = $('#go'), progress = $('#progress');
    const payload = { brand: form.brand.value, rivals: [...form.querySelectorAll('[name=rival]')].map((el) => el.value.trim()).filter(Boolean), country: form.country.value.trim() };
    go.setAttribute('aria-busy', 'true');
    go.disabled = true;
    progress.hidden = false;
    progress.replaceChildren(h('li', { class: 'u-stamp' }, 'Checking Postgres for saved searches…'));
    let fresh = 0;
    try {
      const board = await runComparison(payload, (ev) => {
        if (!fresh && progress.firstChild && progress.firstChild.classList.contains('u-stamp')) progress.replaceChildren();
        fresh += ev.source === 'oriane';
        progress.append(h('li', { class: 'u-row', style: { '--gap': '6px' } }, h('b', {}, h('bdi', {}, ev.brand)), sourcePill(ev.source)));
      });
      board.spent = board.brands.filter((b) => b.source === 'oriane').length;
      show(board);
      await loadSaved();
      $('#result').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (err) {
      U.toast(err.message, { kind: 'error' });
    } finally {
      go.removeAttribute('aria-busy');
      go.disabled = false;
    }
  });

  document.querySelectorAll('[name=place]').forEach((el) => el.addEventListener('change', () => {
    state.place = el.value;
    if (state.board) renderPlaces(state.board);
  }));

  (async () => {
    try {
      const saved = await loadSaved();
      const wanted = Number((location.pathname.match(/\/compare\/(\d+)/) || [])[1]);
      const first = saved.find((c) => c.id === wanted) || saved[0];
      if (first) await open(first.id);
      else $('#empty').hidden = false;
    } catch (e) { U.toast(e.message, { kind: 'error' }); }
  })();
})();
