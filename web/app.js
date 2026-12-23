(() => {
  'use strict';

  const state = {
    tab: 'maps',
    viewMode: 'grid', // grid | table
    page: 1,
    perPage: 48,
    sort: 'popular',
    q: '',
    gametype: '',
    weapon: '',
    source: '',
    license_status: '',
    has_screenshot: false,
    has_map_source: false,
    dedupe: true,
    preset: 'all',
    filterTree: { logic: 'AND', rules: [] },
    availableTags: [],
    stats: null,
  };

  const FIELDS = [
    { id: 'tag', label: 'Tag', kind: 'select', ops: ['has', 'lacks'] },
    { id: 'server_count', label: 'Server count (total)', kind: 'number', ops: ['>=', '<=', '='] },
    { id: 'xonotic_server_count', label: 'Xonotic server count', kind: 'number', ops: ['>=', '<=', '='] },
    { id: 'rexuiz_server_count', label: 'Rexuiz server count', kind: 'number', ops: ['>=', '<=', '='] },
    { id: 'xonstat_games', label: 'XonStat games played', kind: 'number', ops: ['>=', '<=', '='] },
    { id: 'vortex_compatible', label: 'Vortex Compatible', kind: 'bool', ops: ['is'] },
    { id: 'vortex_compat_score', label: 'Compatibility score (0-100)', kind: 'number', ops: ['>=', '<='] },
    { id: 'is_popular', label: 'Popular (4+ servers)', kind: 'bool', ops: ['is'] },
    { id: 'license_status', label: 'License status', kind: 'enum', ops: ['is', 'is_not'], values: ['official_gpl', 'free_gpl_compatible', 'free_other', 'proprietary_port', 'unknown'] },
    { id: 'gametype', label: 'Gametype', kind: 'enum', ops: ['has', 'lacks'], values: ['dm', 'duel', 'tdm', 'ctf', 'ca', 'ft', 'kh', 'lms', 'ka', 'dom', 'cts', 'rc', 'nb', 'ons', 'as', 'inv'] },
    { id: 'weapon', label: 'Weapon', kind: 'enum', ops: ['has', 'lacks'], values: ['weapon_vortex', 'weapon_devastator', 'weapon_grenadelauncher', 'weapon_electro', 'weapon_crylink', 'weapon_hagar', 'weapon_machinegun', 'weapon_shotgun', 'weapon_arc', 'weapon_blaster', 'weapon_vaporizer', 'weapon_rifle', 'weapon_hook', 'weapon_minelayer', 'weapon_seeker', 'weapon_fireball'] },
    { id: 'source', label: 'Source', kind: 'enum', ops: ['has', 'lacks'], values: ['fps_gratis', 'xonotic_server', 'rexuiz_server', 'xonotic_official', 'nexuiz_official', 'rexdlc'] },
    { id: 'has_map_source', label: 'Has .map source', kind: 'bool', ops: ['is'] },
    { id: 'has_waypoints', label: 'Has bot waypoints', kind: 'bool', ops: ['is'] },
    { id: 'has_minimap', label: 'Has minimap', kind: 'bool', ops: ['is'] },
    { id: 'has_screenshot', label: 'Has screenshot', kind: 'bool', ops: ['is'] },
    { id: 'downloaded', label: 'Downloaded on S:\\', kind: 'bool', ops: ['is'] },
    { id: 'size_mb', label: 'Size (MB)', kind: 'number', ops: ['<=', '>='] },
    { id: 'spawn_count', label: 'Spawn points', kind: 'number', ops: ['>=', '<='] },
    { id: 'author', label: 'Author', kind: 'text', ops: ['contains', 'not_contains', 'is'] },
    { id: 'map_name', label: 'Map name', kind: 'text', ops: ['contains', 'not_contains', 'is'] },
    { id: 'title', label: 'Title', kind: 'text', ops: ['contains', 'not_contains'] },
    { id: 'modified_date', label: 'Date (YYYY-MM-DD)', kind: 'text', ops: ['>=', '<='] },
    { id: 'server_address', label: 'Server IP:port', kind: 'text', ops: ['contains', 'not_contains'] },
  ];

  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fmtMB = (b) => !b ? '—' : b >= 1e9 ? (b / 1e9).toFixed(2) + ' GB' : (b / 1048576).toFixed(1) + ' MB';

  function buildPayload() {
    const p = {
      page: state.page,
      per_page: state.perPage,
      sort: state.sort,
      q: state.q,
    };
    if (state.gametype) p.gametype = state.gametype;
    if (state.weapon) p.weapon = state.weapon;
    if (state.source) p.source = state.source;
    if (state.license_status) p.license_status = state.license_status;
    if (state.has_screenshot) p.has_screenshot = '1';
    if (state.has_map_source) p.has_map_source = '1';
    if (state.dedupe) p.dedupe = '1';
    if (state.filterTree && state.filterTree.rules && state.filterTree.rules.length) {
      p.filter = state.filterTree;
    }
    return p;
  }

  async function loadStats() {
    const res = await fetch('/api/stats');
    const data = await res.json();
    state.stats = data;
    state.availableTags = (data.tags || []).map((t) => t.tag);
    const m = data.maps || {};
    const s = data.servers || {};
    $('#kpi-strip').innerHTML = `
      <div class="kpi"><strong>${(m.total_maps || 0).toLocaleString()}</strong>Maps</div>
      <div class="kpi kpi-pop"><strong>${(m.popular_maps || 0).toLocaleString()}</strong>Popular (4+ srvs)</div>
      <div class="kpi kpi-compat"><strong>${(m.vortex_compatible || 0).toLocaleString()}</strong>Vortex Compat</div>
      <div class="kpi"><strong>${(s.xonotic_servers || 0) + (s.rexuiz_servers || 0)}</strong>Live Servers (${s.xonotic_servers || 0} Xon / ${s.rexuiz_servers || 0} Rex)</div>
      <div class="kpi"><strong>${(m.downloaded_maps || 0).toLocaleString()}</strong>On S:\\ (${fmtMB(m.downloaded_bytes)})</div>
    `;
    if (state.tab === 'archive') renderArchive();
  }

  async function loadMaps() {
    const res = await fetch('/api/maps/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(buildPayload()),
    });
    const data = await res.json();
    $('#results-summary').textContent = `Showing ${data.items.length} of ${data.total.toLocaleString()} matching maps (page ${data.page} of ${data.pages})`;
    renderPager($('#pager-top'), data.page, data.pages);
    renderPager($('#pager-bottom'), data.page, data.pages);
    if (state.viewMode === 'grid') {
      $('#maps-grid').classList.remove('hidden');
      $('#maps-table-wrap').classList.add('hidden');
      renderGrid(data.items);
    } else {
      $('#maps-grid').classList.add('hidden');
      $('#maps-table-wrap').classList.remove('hidden');
      renderTable(data.items);
    }
  }

  function renderPager(el, page, pages) {
    el.innerHTML = `
      <button class="btn btn-sm" ${page <= 1 ? 'disabled' : ''} data-p="${page - 1}">&larr; Prev</button>
      <span class="muted">Page ${page} / ${pages}</span>
      <button class="btn btn-sm" ${page >= pages ? 'disabled' : ''} data-p="${page + 1}">Next &rarr;</button>
    `;
    el.querySelectorAll('button[data-p]').forEach((b) => b.onclick = () => {
      state.page = Number(b.dataset.p);
      loadMaps();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  }

  function renderGrid(items) {
    const grid = $('#maps-grid');
    if (!items.length) {
      grid.innerHTML = '<p class="muted">No maps match these filters. Try relaxing one of your filter rules.</p>';
      return;
    }
    grid.innerHTML = items.map((m) => {
      const badges = [];
      if (m.is_popular) badges.push(`<span class="badge badge-pop">Popular · ${m.server_count} srvs</span>`);
      else if (m.server_count > 0) badges.push(`<span class="badge">${m.server_count} srv${m.server_count > 1 ? 's' : ''}</span>`);
      if (m.vortex_compatible) badges.push(`<span class="badge badge-compat">Vortex Compat</span>`);
      else if (m.license_status === 'proprietary_port') badges.push(`<span class="badge badge-prop">Proprietary Port</span>`);
      if (m.has_map_source) badges.push(`<span class="badge badge-src">.map src</span>`);
      if (m.downloaded) badges.push(`<span class="badge badge-dl">On S:\\</span>`);

      const gts = (m.gametypes || []).slice(0, 6).map((g) => `<span class="chip chip-gt">${esc(g)}</span>`).join('');
      const revs = (m.historical_versions || []).length;
      const revChip = revs ? `<span class="chip chip-rev">${revs} official rev${revs > 1 ? 's' : ''}</span>` : '';
      const xsChip = m.xonstat_games ? `<span class="chip">${m.xonstat_games.toLocaleString()} XonStat games</span>` : '';

      return `
        <article class="card" data-id="${m.id}">
          <div class="shot-box" data-open="${m.id}">
            ${m.mapshot_url ? `<img src="${esc(m.mapshot_url)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'shot-placeholder',textContent:'No screenshot'}))" />` : '<span class="shot-placeholder">No screenshot</span>'}
            <div class="shot-badges">${badges.join('')}</div>
          </div>
          <div class="card-body">
            <h3 class="card-title" data-open="${m.id}" title="${esc(m.title || m.map_name)}">${esc(m.title || m.map_name)}</h3>
            <p class="card-sub">${m.author ? 'by ' + esc(m.author) + ' · ' : ''}${esc(m.pk3_filename || m.map_name)}</p>
            <div class="chip-row">${gts}${revChip}${xsChip}</div>
          </div>
          <div class="card-foot">
            <span>${fmtMB(m.size_bytes)}${m.modified_date ? ' · ' + esc(m.modified_date) : ''}</span>
            <div style="display:flex; gap:5px; flex-wrap:wrap;">
              <button class="btn btn-sm btn-play" data-launch="${m.id}" title="Stage map and launch Vortex Arena">Play</button>
              <button class="btn btn-sm" data-open="${m.id}">Details</button>
              ${(m.downloaded || m.download_url) ? `<a class="btn btn-sm" href="/api/download/${m.id}">DL</a>` : ''}
            </div>
          </div>
        </article>`;
    }).join('');
    grid.querySelectorAll('[data-open]').forEach((el) => el.onclick = () => openDetail(Number(el.dataset.open)));
    grid.querySelectorAll('[data-launch]').forEach((el) => el.onclick = () => launchMap(Number(el.dataset.launch), el));
  }

  function renderTable(items) {
    const wrap = $('#maps-table-wrap');
    wrap.innerHTML = `
      <table>
        <thead>
          <tr>
            <th>Map</th><th>Author</th><th>Servers</th><th>XonStat</th>
            <th>Vortex Compat</th><th>License</th><th>Gametypes</th><th>Size</th><th>Date</th><th></th>
          </tr>
        </thead>
        <tbody>
          ${items.map((m) => `
            <tr>
              <td><a href="#" class="map-link" data-open="${m.id}">${esc(m.map_name)}</a><br><span class="muted">${esc(m.title !== m.map_name ? m.title : m.pk3_filename)}</span></td>
              <td>${esc(m.author || '—')}</td>
              <td>${m.is_popular ? `<span class="badge badge-pop">${m.server_count}</span>` : m.server_count} <span class="muted">(${m.xonotic_server_count}X/${m.rexuiz_server_count}R)</span></td>
              <td>${m.xonstat_games ? m.xonstat_games.toLocaleString() : '—'}</td>
              <td>${m.vortex_compatible ? `<span class="badge badge-compat">Yes (${m.vortex_compat_score})</span>` : `<span class="muted">No (${m.vortex_compat_score})</span>`}</td>
              <td>${esc(m.license_status)}</td>
              <td>${(m.gametypes || []).join(', ')}</td>
              <td>${fmtMB(m.size_bytes)}</td>
              <td>${esc(m.modified_date || '—')}</td>
              <td><a class="btn btn-sm" href="/api/download/${m.id}">DL</a></td>
            </tr>`).join('')}
        </tbody>
      </table>`;
    wrap.querySelectorAll('[data-open]').forEach((el) => el.onclick = (e) => { e.preventDefault(); openDetail(Number(el.dataset.open)); });
  }

  async function openDetail(id) {
    const res = await fetch(`/api/maps/${id}`);
    const m = await res.json();
    $('#detail-title').textContent = m.title || m.map_name;
    $('#detail-sub').textContent = `${m.map_name} · ${m.pk3_filename || m.slug}${m.author ? ' · by ' + m.author : ''}`;

    const shots = (m.screenshot_urls && m.screenshot_urls.length) ? m.screenshot_urls : (m.mapshot_url ? [m.mapshot_url] : []);
    const heroHtml = shots.length
      ? `<img id="hero-img" src="${esc(shots[0])}" referrerpolicy="no-referrer" />`
      : '<span class="shot-placeholder">No screenshot</span>';
    const stripHtml = shots.length > 1
      ? `<div class="thumb-strip">${shots.map((u, i) => `<img src="${esc(u)}" class="${i === 0 ? 'is-current' : ''}" data-src="${esc(u)}" referrerpolicy="no-referrer" />`).join('')}</div>`
      : '';

    const srvRows = (m.servers || []).map((s) => `
      <tr>
        <td><span class="chip">${esc(s.game)}</span></td>
        <td>${esc(s.clean_hostname || s.address)}<br><span class="muted">${esc(s.address)}</span></td>
        <td>${esc(s.discovery_method)}</td>
        <td>${s.curl_url ? `<a href="${esc(s.curl_url)}" target="_blank" rel="noopener">${esc(s.curl_url)}</a>` : '—'}</td>
      </tr>`).join('');

    const revRows = (m.historical_revisions || []).map((rv) => `
      <tr>
        <td>${esc(rv.game)}</td>
        <td><strong>${esc(rv.release_version)}</strong> ${rv.is_new_revision ? '<span class="chip chip-rev">new rev</span>' : ''}</td>
        <td><code>${esc((rv.bsp_sha256 || '').slice(0, 12))}</code></td>
        <td>${fmtMB(rv.bsp_size)}</td>
        <td class="muted">${esc(rv.pk3_origin)}</td>
      </tr>`).join('');

    const entList = Object.entries(m.entities || {}).sort((a, b) => b[1] - a[1]).slice(0, 24)
      .map(([k, v]) => `<span class="chip">${esc(k)}: <strong>${v}</strong></span>`).join('');

    $('#detail-body').innerHTML = `
      <div>
        <div class="detail-hero">${heroHtml}</div>
        ${stripHtml}
        <div class="detail-section">
          <h3>Tags</h3>
          <div class="chip-row">${(m.tags || []).map((t) => `<span class="chip chip-tag">${esc(t)}</span>`).join('')}</div>
        </div>
        <div class="detail-section">
          <h3>Live Servers Running This Map (${(m.servers || []).length})</h3>
          ${srvRows ? `<table><thead><tr><th>Game</th><th>Server</th><th>Via</th><th>FastDL</th></tr></thead><tbody>${srvRows}</tbody></table>` : '<p class="muted">Not currently listed on any probed live server.</p>'}
        </div>
        ${revRows ? `<div class="detail-section"><h3>Historical Official Revisions (${m.historical_revisions.length})</h3><table><thead><tr><th>Game</th><th>Version</th><th>BSP SHA-256</th><th>Size</th><th>Origin</th></tr></thead><tbody>${revRows}</tbody></table></div>` : ''}
      </div>
      <div>
        <div class="chip-row" style="margin-bottom:10px">
          ${m.is_popular ? `<span class="badge badge-pop">Popular (${m.server_count} servers)</span>` : ''}
          ${m.vortex_compatible ? `<span class="badge badge-compat">Vortex Compatible (${m.vortex_compat_score}/100)</span>` : `<span class="badge badge-prop">Not Auto-Compatible (${m.vortex_compat_score}/100)</span>`}
          ${m.downloaded ? '<span class="badge badge-dl">Archived on S:\\</span>' : ''}
        </div>
        ${m.description ? `<p>${esc(m.description)}</p>` : ''}
        <dl class="kv-grid">
          <dt>Map Name</dt><dd><code>${esc(m.map_name)}</code></dd>
          <dt>Pack File</dt><dd>${esc(m.pk3_filename || '—')}</dd>
          <dt>Sources</dt><dd>${(m.sources || []).join(', ')}</dd>
          <dt>License</dt><dd><strong>${esc(m.license_status)}</strong>${m.license_detail ? ' — ' + esc(m.license_detail) : ''}</dd>
          <dt>Compat Checks</dt><dd>${(m.vortex_compat_reasons || []).join(', ')}</dd>
          <dt>Gametypes</dt><dd>${(m.gametypes || []).join(', ') || '—'}</dd>
          <dt>Size / Date</dt><dd>${fmtMB(m.size_bytes)} · ${esc(m.modified_date || '—')}</dd>
          <dt>Servers</dt><dd>${m.server_count} total (${m.xonotic_server_count} Xonotic, ${m.rexuiz_server_count} Rexuiz)</dd>
          <dt>XonStat Games</dt><dd>${(m.xonstat_games || 0).toLocaleString()}</dd>
          <dt>Spawns / Flags</dt><dd>${m.spawn_count || 0} spawns, ${m.team_count || 0} teams, ${m.flag_count || 0} flags</dd>
          <dt>Extras</dt><dd>${[m.has_map_source && '.map source', m.has_waypoints && 'Waypoints', m.has_minimap && 'Minimap', m.has_strength && 'Strength', m.has_shield && 'Shield'].filter(Boolean).join(', ') || 'None'}</dd>
          <dt>Local Archive</dt><dd><code>${esc(m.local_path || '—')}</code></dd>
          <dt>SHA-1 / SHA-256</dt><dd><code>${esc(m.sha256 || m.sha1 || '—')}</code></dd>
        </dl>
        <div style="margin-top:12px; display:flex; gap:8px; flex-wrap:wrap;">
          <button class="btn btn-play" id="detail-launch-btn">Play in Vortex Arena</button>
          ${(m.downloaded || m.download_url) ? `<a class="btn btn-primary" href="/api/download/${m.id}">Download .pk3</a>` : ''}
          ${m.download_url ? `<a class="btn" href="${esc(m.download_url)}" target="_blank" rel="noopener">Upstream URL</a>` : ''}
        </div>
        ${entList ? `<div class="detail-section"><h3>Entities &amp; Weapons</h3><div class="chip-row">${entList}</div></div>` : ''}
      </div>`;

    $('#detail-body').querySelectorAll('.thumb-strip img').forEach((im) => {
      im.onclick = () => {
        $('#hero-img').src = im.dataset.src;
        $('#detail-body').querySelectorAll('.thumb-strip img').forEach((x) => x.classList.remove('is-current'));
        im.classList.add('is-current');
      };
    });

    const lb = $('#detail-launch-btn');
    if (lb) lb.onclick = () => launchMap(m.id, lb);
    $('#detail-modal').classList.remove('hidden');
  }

  let toastTimer = null;
  function showToast(msg, isErr = false) {
    const t = $('#toast');
    t.textContent = msg;
    t.className = 'toast' + (isErr ? ' is-err' : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.add('hidden'), 6500);
  }

  async function launchMap(id, btn) {
    const prev = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = 'Launching...'; }
    showToast('Staging map and launching Vortex Arena...');
    try {
      const res = await fetch(`/api/launch/${id}`, { method: 'POST' });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        showToast('Launch failed: ' + (data.error || res.statusText), true);
      } else {
        showToast(data.message || 'Vortex Arena launched!');
      }
    } catch (e) {
      showToast('Launch error: ' + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = prev; }
    }
  }

  function closeDetail() { $('#detail-modal').classList.add('hidden'); }

  // ---- Complex Filter Builder (nested AND / OR / NOT groups) ----
  function renderBuilderGroup(group, parent, idxInParent) {
    const wrap = document.createElement('div');
    wrap.className = 'b-group';

    const head = document.createElement('div');
    head.className = 'b-group-head';
    head.innerHTML = `
      <select class="b-logic">
        <option value="AND" ${group.logic === 'AND' ? 'selected' : ''}>Match ALL (AND)</option>
        <option value="OR" ${group.logic === 'OR' ? 'selected' : ''}>Match ANY (OR)</option>
        <option value="NOT" ${group.logic === 'NOT' ? 'selected' : ''}>Match NONE (NOT)</option>
      </select>
      <button type="button" class="btn btn-sm b-add-rule">+ Rule</button>
      <button type="button" class="btn btn-sm b-add-group">+ Sub-group</button>
      ${parent ? '<button type="button" class="btn btn-sm btn-ghost b-del-group">Remove group</button>' : ''}
    `;
    head.querySelector('.b-logic').onchange = (e) => { group.logic = e.target.value; };
    head.querySelector('.b-add-rule').onclick = () => {
      group.rules.push({ field: 'tag', op: 'has', value: 'popular' });
      renderBuilder();
    };
    head.querySelector('.b-add-group').onclick = () => {
      group.rules.push({ logic: 'OR', rules: [{ field: 'gametype', op: 'has', value: 'duel' }] });
      renderBuilder();
    };
    if (parent) {
      head.querySelector('.b-del-group').onclick = () => { parent.rules.splice(idxInParent, 1); renderBuilder(); };
    }
    wrap.appendChild(head);

    group.rules.forEach((item, i) => {
      if (item.rules) {
        wrap.appendChild(renderBuilderGroup(item, group, i));
        return;
      }
      const spec = FIELDS.find((f) => f.id === item.field) || FIELDS[0];
      const row = document.createElement('div');
      row.className = 'b-rule';

      const fSel = document.createElement('select');
      FIELDS.forEach((f) => {
        const o = document.createElement('option');
        o.value = f.id; o.textContent = f.label;
        if (f.id === spec.id) o.selected = true;
        fSel.appendChild(o);
      });

      const oSel = document.createElement('select');
      spec.ops.forEach((op) => {
        const o = document.createElement('option');
        o.value = op; o.textContent = op.replace('_', ' ');
        if (op === item.op) o.selected = true;
        oSel.appendChild(o);
      });

      let valEl;
      if (spec.kind === 'bool') {
        valEl = document.createElement('select');
        [['1', 'Yes (true)'], ['0', 'No (false)']].forEach(([v, lbl]) => {
          const o = document.createElement('option');
          o.value = v; o.textContent = lbl;
          if (String(item.value) === v) o.selected = true;
          valEl.appendChild(o);
        });
      } else if (spec.kind === 'enum' || spec.kind === 'select') {
        valEl = document.createElement('select');
        const vals = spec.kind === 'select' ? (state.availableTags.length ? state.availableTags : ['popular', 'vortex-compatible', 'has-source', 'official-gpl']) : spec.values;
        vals.forEach((v) => {
          const o = document.createElement('option');
          o.value = v; o.textContent = v;
          if (String(item.value) === v) o.selected = true;
          valEl.appendChild(o);
        });
      } else {
        valEl = document.createElement('input');
        valEl.type = spec.kind === 'number' ? 'number' : 'text';
        valEl.value = item.value ?? '';
        valEl.placeholder = spec.kind === 'number' ? '0' : 'value...';
      }

      fSel.onchange = () => {
        const ns = FIELDS.find((f) => f.id === fSel.value);
        item.field = ns.id;
        item.op = ns.ops[0];
        item.value = ns.kind === 'bool' ? '1' : ns.kind === 'number' ? 4 : (ns.values ? ns.values[0] : (state.availableTags[0] || ''));
        renderBuilder();
      };
      oSel.onchange = () => { item.op = oSel.value; };
      valEl.onchange = valEl.oninput = () => { item.value = valEl.value; };

      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'btn btn-sm btn-ghost';
      delBtn.textContent = '×';
      delBtn.onclick = () => { group.rules.splice(i, 1); renderBuilder(); };

      row.append(fSel, oSel, valEl, delBtn);
      wrap.appendChild(row);
    });
    return wrap;
  }

  function renderBuilder() {
    const root = $('#builder-root');
    root.innerHTML = '';
    root.appendChild(renderBuilderGroup(state.filterTree, null, -1));
  }

  // ---- Servers -> Maps Tab ----
  async function loadServers() {
    const q = encodeURIComponent($('#srv-search').value.trim());
    const game = encodeURIComponent($('#srv-game').value);
    const res = await fetch(`/api/servers?game=${game}&q=${q}`);
    const data = await res.json();
    $('#srv-count').textContent = `${data.total} servers`;
    $('#servers-table-wrap').innerHTML = `
      <table>
        <thead>
          <tr><th>Game</th><th>Server</th><th>Players</th><th>Current Map</th><th>Rotation (${'lsmaps'})</th><th>FastDL URL</th></tr>
        </thead>
        <tbody>
          ${data.items.map((s) => `
            <tr>
              <td><span class="chip">${esc(s.game)}</span></td>
              <td>
                <strong>${esc(s.clean_hostname || s.address)}</strong><br>
                <span class="muted">${esc(s.address)} · ${esc(s.gametype || s.modname || '')}</span>
                <div style="margin-top:4px"><button class="btn btn-sm" data-filter-srv="${esc(s.address)}">Show maps in catalog</button></div>
              </td>
              <td>${s.clients}/${s.maxclients}${s.bots ? ` (${s.bots}b)` : ''}</td>
              <td><code>${esc(s.current_map || '—')}</code></td>
              <td>
                <strong>${s.map_count}</strong> maps <span class="muted">(${esc(s.probe_status)})</span><br>
                <div style="max-height:110px; overflow-y:auto; margin-top:4px;">
                  ${(s.maps || []).slice(0, 120).map((mn) => `<a href="#" class="map-link" data-jump-map="${esc(mn)}">${esc(mn)}</a>`).join('')}
                  ${s.maps.length > 120 ? `<span class="muted">+${s.maps.length - 120} more</span>` : ''}
                </div>
              </td>
              <td>${s.curl_url ? `<a href="${esc(s.curl_url)}" target="_blank" rel="noopener">${esc(s.curl_url)}</a>` : '<span class="muted">—</span>'}</td>
            </tr>`).join('')}
        </tbody>
      </table>`;

    $('#servers-table-wrap').querySelectorAll('[data-filter-srv]').forEach((b) => {
      b.onclick = () => {
        state.filterTree = { logic: 'AND', rules: [{ field: 'server_address', op: 'contains', value: b.dataset.filterSrv }] };
        $('#filter-builder').classList.remove('hidden');
        renderBuilder();
        switchTab('maps');
        state.page = 1;
        loadMaps();
      };
    });
    $('#servers-table-wrap').querySelectorAll('[data-jump-map]').forEach((a) => {
      a.onclick = (e) => {
        e.preventDefault();
        $('#search-input').value = a.dataset.jumpMap;
        state.q = a.dataset.jumpMap;
        state.page = 1;
        switchTab('maps');
        loadMaps();
      };
    });
  }

  // ---- Historical Revisions Tab ----
  async function loadHistory() {
    const q = encodeURIComponent($('#hist-search').value.trim());
    const game = encodeURIComponent($('#hist-game').value);
    const res = await fetch(`/api/history?game=${game}&q=${q}`);
    const data = await res.json();
    $('#hist-count').textContent = `${data.total} official map histories`;
    $('#history-table-wrap').innerHTML = data.items.length ? `
      <table>
        <thead><tr><th>Game</th><th>Map</th><th>Author</th><th>Unique Revisions</th><th>Release Timeline (bold = geometry changed)</th></tr></thead>
        <tbody>
          ${data.items.map((h) => `
            <tr>
              <td><span class="chip">${esc(h.game)}</span></td>
              <td><a href="#" class="map-link" data-jump-map="${esc(h.map_name)}">${esc(h.map_name)}</a><br><span class="muted">${esc(h.title)}</span></td>
              <td>${esc(h.author || '—')}</td>
              <td><strong>${h.unique_revisions}</strong></td>
              <td>${h.versions.map((v) => `<span class="chip ${v.is_new_revision ? 'chip-rev' : ''}" title="SHA-256 ${esc(v.sha256)} · ${fmtMB(v.size)}">${esc(v.version)}</span>`).join(' ')}</td>
            </tr>`).join('')}
        </tbody>
      </table>` : '<p class="muted" style="padding:16px">Historical Nexuiz &amp; Xonotic releases are still archiving or not yet ingested.</p>';
    $('#history-table-wrap').querySelectorAll('[data-jump-map]').forEach((a) => {
      a.onclick = (e) => {
        e.preventDefault();
        $('#search-input').value = a.dataset.jumpMap;
        state.q = a.dataset.jumpMap;
        state.page = 1;
        switchTab('maps');
        loadMaps();
      };
    });
  }

  // ---- Archive & Downloads Tab ----
  function renderArchive() {
    const s = state.stats;
    if (!s) return;
    const m = s.maps || {};
    const dlRows = (s.downloads || []).map((d) => `
      <tr><td>${esc(d.category)}</td><td>${esc(d.status)}</td><td>${(d.cnt || 0).toLocaleString()}</td><td>${fmtMB(d.bytes)}</td></tr>`).join('');
    const histRows = (s.history || []).map((h) => `
      <tr><td>${esc(h.game)}</td><td>${h.releases}</td><td>${h.unique_maps}</td><td>${h.unique_revisions}</td><td>${h.total_snapshots}</td></tr>`).join('');
    $('#archive-panel').innerHTML = `
      <div class="stat-cards">
        <div class="stat-card"><div class="muted">Archive Storage Path</div><div style="margin-top:6px"><code>${esc(s.archive_root)}</code></div></div>
        <div class="stat-card"><div class="muted">Total Indexed Maps</div><div class="big">${(m.total_maps || 0).toLocaleString()}</div><div class="muted">${fmtMB(m.total_catalog_bytes)} total upstream</div></div>
        <div class="stat-card"><div class="muted">Downloaded Locally</div><div class="big">${(m.downloaded_maps || 0).toLocaleString()}</div><div class="muted">${fmtMB(m.downloaded_bytes)} on S:\\</div></div>
        <div class="stat-card"><div class="muted">Popular + Vortex Compatible</div><div class="big" style="color:var(--compat)">${(m.popular_and_compatible || 0).toLocaleString()}</div><div class="muted">4+ servers &amp; GPL-compatible</div></div>
      </div>
      <div class="table-wrap">
        <table><thead><tr><th>Download Category</th><th>Status</th><th>Files</th><th>Size</th></tr></thead><tbody>${dlRows}</tbody></table>
      </div>
      <div class="table-wrap">
        <table><thead><tr><th>Historical Archive</th><th>Releases Indexed</th><th>Unique Maps</th><th>Distinct BSP Revisions</th><th>Total Snapshots</th></tr></thead><tbody>${histRows || '<tr><td colspan="5" class="muted">No historical releases indexed yet.</td></tr>'}</tbody></table>
      </div>`;
  }

  function switchTab(tab) {
    state.tab = tab;
    document.querySelectorAll('.tab').forEach((b) => b.classList.toggle('is-active', b.dataset.tab === tab));
    document.querySelectorAll('.view').forEach((v) => v.classList.toggle('hidden', v.id !== `view-${tab}`));
    if (tab === 'servers') loadServers();
    if (tab === 'history') loadHistory();
    if (tab === 'archive') { loadStats(); renderArchive(); }
  }

  function applyPreset(name) {
    state.preset = name;
    state.page = 1;
    state.gametype = ''; state.weapon = ''; state.source = ''; state.license_status = '';
    state.has_screenshot = false; state.has_map_source = false;
    $('#q-gametype').value = ''; $('#q-weapon').value = ''; $('#q-source').value = ''; $('#q-license').value = '';
    $('#q-shots').checked = false; $('#q-source-only').checked = false;

    const presets = {
      all: { logic: 'AND', rules: [] },
      popular: { logic: 'AND', rules: [{ field: 'is_popular', op: 'is', value: '1' }] },
      compatible: { logic: 'AND', rules: [{ field: 'vortex_compatible', op: 'is', value: '1' }] },
      popular_compat: { logic: 'AND', rules: [{ field: 'is_popular', op: 'is', value: '1' }, { field: 'vortex_compatible', op: 'is', value: '1' }] },
      compat_source: { logic: 'AND', rules: [{ field: 'vortex_compatible', op: 'is', value: '1' }, { field: 'has_map_source', op: 'is', value: '1' }] },
      live_servers: { logic: 'AND', rules: [{ field: 'server_count', op: '>=', value: 1 }] },
      rexuiz: { logic: 'OR', rules: [{ field: 'rexuiz_server_count', op: '>=', value: 1 }, { field: 'source', op: 'has', value: 'rexdlc' }] },
      official: { logic: 'OR', rules: [{ field: 'source', op: 'has', value: 'xonotic_official' }, { field: 'source', op: 'has', value: 'nexuiz_official' }] },
      downloaded: { logic: 'AND', rules: [{ field: 'downloaded', op: 'is', value: '1' }] },
      remakes: { logic: 'AND', rules: [{ field: 'tag', op: 'has', value: 'layout-remake' }] },
      proprietary: { logic: 'AND', rules: [{ field: 'license_status', op: 'is', value: 'proprietary_port' }] },
    };
    state.filterTree = JSON.parse(JSON.stringify(presets[name] || presets.all));
    document.querySelectorAll('#presets-row .pill').forEach((b) => b.classList.toggle('is-active', b.dataset.preset === name));
    renderBuilder();
    loadMaps();
  }

  // Event wiring
  document.querySelectorAll('.tab').forEach((b) => b.onclick = () => switchTab(b.dataset.tab));
  document.querySelectorAll('#presets-row .pill').forEach((b) => b.onclick = () => applyPreset(b.dataset.preset));

  let searchTimer = null;
  $('#search-input').oninput = () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { state.q = $('#search-input').value.trim(); state.page = 1; loadMaps(); }, 180);
  };
  $('#sort-select').onchange = () => { state.sort = $('#sort-select').value; state.page = 1; loadMaps(); };
  $('#q-gametype').onchange = () => { state.gametype = $('#q-gametype').value; state.page = 1; loadMaps(); };
  $('#q-weapon').onchange = () => { state.weapon = $('#q-weapon').value; state.page = 1; loadMaps(); };
  $('#q-source').onchange = () => { state.source = $('#q-source').value; state.page = 1; loadMaps(); };
  $('#q-license').onchange = () => { state.license_status = $('#q-license').value; state.page = 1; loadMaps(); };
  $('#q-dedupe').onchange = () => { state.dedupe = $('#q-dedupe').checked; state.page = 1; loadMaps(); };
  $('#q-shots').onchange = () => { state.has_screenshot = $('#q-shots').checked; state.page = 1; loadMaps(); };
  $('#q-source-only').onchange = () => { state.has_map_source = $('#q-source-only').checked; state.page = 1; loadMaps(); };

  $('#toggle-builder-btn').onclick = () => { $('#filter-builder').classList.toggle('hidden'); renderBuilder(); };
  $('#builder-apply-btn').onclick = () => { state.page = 1; loadMaps(); };
  $('#builder-clear-btn').onclick = () => { state.filterTree = { logic: 'AND', rules: [] }; renderBuilder(); state.page = 1; loadMaps(); };
  $('#clear-filters-btn').onclick = () => { $('#search-input').value = ''; state.q = ''; applyPreset('all'); };

  $('#view-mode-btn').onclick = () => {
    state.viewMode = state.viewMode === 'grid' ? 'table' : 'grid';
    $('#view-mode-btn').textContent = state.viewMode === 'grid' ? 'Table View' : 'Card Grid View';
    loadMaps();
  };
  $('#export-csv-btn').onclick = () => {
    const p = buildPayload();
    const qs = new URLSearchParams();
    qs.set('format', 'csv');
    qs.set('sort', p.sort);
    if (p.q) qs.set('q', p.q);
    if (p.gametype) qs.set('gametype', p.gametype);
    if (p.weapon) qs.set('weapon', p.weapon);
    if (p.source) qs.set('source', p.source);
    if (p.license_status) qs.set('license_status', p.license_status);
    if (p.has_screenshot) qs.set('has_screenshot', '1');
    if (p.has_map_source) qs.set('has_map_source', '1');
    if (p.filter) qs.set('filter', JSON.stringify(p.filter));
    window.location.href = '/api/export?' + qs.toString();
  };

  let srvTimer = null;
  $('#srv-search').oninput = () => { clearTimeout(srvTimer); srvTimer = setTimeout(loadServers, 180); };
  $('#srv-game').onchange = loadServers;

  let histTimer = null;
  $('#hist-search').oninput = () => { clearTimeout(histTimer); histTimer = setTimeout(loadHistory, 180); };
  $('#hist-game').onchange = loadHistory;

  $('#modal-close').onclick = closeDetail;
  $('#modal-backdrop').onclick = closeDetail;
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeDetail(); });

  // Initial load
  loadStats().then(() => {
    renderBuilder();
    loadMaps();
  });
})();
