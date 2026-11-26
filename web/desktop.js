(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const T = new URLSearchParams(location.search).get('t') || '';
  let ws = null, S = null, clips = [], logs = [], showQr = false;

  // ------------------------------------------------------------ helpers
  let toastTimer;
  function toast(msg) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove('show'), 2000);
  }
  const send = (cmd, extra = {}) => ws && ws.readyState === 1 && ws.send(JSON.stringify({ cmd, ...extra }));
  function el(tag, attrs = {}, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === 'onclick') n.addEventListener('click', v);
      else if (k === 'class') n.className = v;
      else n.setAttribute(k, v);
    }
    for (const k of kids) n.append(k);
    return n;
  }
  function ago(ts) {
    const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
    if (s < 45) return 'just now';
    if (s < 3600) return Math.round(s / 60) + ' min ago';
    if (s < 86400) return Math.round(s / 3600) + ' h ago';
    return new Date(ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
  }
  const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

  // ------------------------------------------------------------ connection
  function connect() {
    ws = new WebSocket(`ws://${location.host}/ws/desktop?t=${encodeURIComponent(T)}`);
    ws.onopen = () => $('conn-lost').classList.add('hidden');
    ws.onclose = () => { $('conn-lost').classList.remove('hidden'); setTimeout(connect, 1500); };
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.type === 'state') { S = m; renderState(); }
      else if (m.type === 'clips') { clips = m.items; renderClips(); }
      else if (m.type === 'logs') { logs = m.recs; renderLogs(); }
      else if (m.type === 'log') { logs.push(m.rec); if (logs.length > 500) logs.shift(); appendLog(m.rec); }
      else if (m.type === 'level') { $('meter').style.width = Math.min(100, m.v * 350) + '%'; }
      else if (m.type === 'toast') toast(m.msg);
    };
  }

  // ------------------------------------------------------------ state
  function phoneIcon() {
    const d = el('div', { class: 'ic' });
    d.innerHTML = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="6" y="2" width="12" height="20" rx="3"/><path d="M11 18h2"/></svg>';
    return d;
  }
  function renderState() {
    const phones = S.phones;
    const mic = S.mic;

    // header chips
    const cp = $('chip-phone');
    cp.textContent = phones.length ? `● ${phones.length === 1 ? phones[0].name : phones.length + ' devices'} connected` : 'iPhone not connected';
    cp.className = 'chip' + (phones.length ? ' on' : '');
    const cm = $('chip-mic');
    cm.textContent = mic.live ? '● Mic live' : mic.enabled ? 'Mic waiting…' : 'Mic off';
    cm.className = 'chip' + (mic.live ? ' live' : '');

    // phones
    const box = $('phones');
    box.replaceChildren(...phones.map((p) => el('div', { class: 'phone' },
      phoneIcon(),
      el('div', { class: 'who' }, el('b', {}, p.name),
        el('span', {}, `${p.ip} · connected ${ago(p.since)}${p.mic_ready ? ' · mic allowed' : ''}`)),
      el('button', { class: 'danger small', onclick: () => send('disconnect', { id: p.id }) }, 'Disconnect'))));
    $('pair').classList.toggle('hidden', phones.length > 0 && !showQr);
    $('show-qr').classList.toggle('hidden', phones.length === 0 || showQr);
    $('qr').src = S.qr;
    const sel = $('qr-host');
    if (document.activeElement !== sel) {
      const opts = [['auto', 'Automatic (recommended)']].concat(S.addresses.map((a) => [a.ip, a.label]));
      sel.replaceChildren(...opts.map(([v, t]) => { const o = el('option', { value: v }, t); return o; }));
      sel.value = S.qr_host;
    }

    // mic
    const btn = $('mic-toggle');
    const waiting = mic.enabled && !mic.live;
    btn.classList.toggle('on', mic.live);
    btn.classList.toggle('waiting', waiting);
    $('mic-label').textContent = mic.enabled ? 'Turn mic off' : 'Turn mic on';
    const st = $('mic-status');
    st.classList.toggle('err', !!mic.error);
    if (mic.error) st.textContent = mic.error;
    else if (mic.live) st.textContent = 'Live — your iPhone is the PC microphone';
    else if (mic.enabled && !phones.length) st.textContent = 'Waiting for the iPhone to connect…';
    else if (mic.enabled) st.textContent = 'On your iPhone, tap the red “Turn on microphone” button';
    else st.textContent = 'Mic is off';
    if (!mic.live) $('meter').style.width = '0';
    if (document.activeElement !== $('gain')) {
      $('gain').value = mic.gain;
      $('gain-val').textContent = (+mic.gain).toFixed(1) + '×';
    }
    $('cable-missing').classList.toggle('hidden', mic.cable);
    $('cable-ok').classList.toggle('hidden', !mic.cable);

    // toggles / info
    $('sync').checked = S.sync;
    $('autostart').checked = S.autostart;
    $('startmin').checked = S.start_minimized;
    $('info-pc').textContent = S.pc_name;
    $('info-ip').textContent = [S.mdns].concat(S.addresses.map((a) => a.ip)).join(', ');
  }

  // ------------------------------------------------------------ clips
  function renderClips() {
    $('clip-count').textContent = clips.length || '';
    $('clips-empty').classList.toggle('hidden', clips.length > 0);
    $('clips').replaceChildren(...clips.map((c) => {
      const body = el('div', { class: 'body' });
      if (c.kind === 'text') {
        body.append(el('div', { class: 'text', title: c.text.slice(0, 2000) }, c.text));
      } else {
        body.append(el('img', { src: `/dimg/${c.id}?t=${encodeURIComponent(T)}`, alt: 'image clip' }));
      }
      const meta = el('div', { class: 'meta' },
        el('span', { class: 'tag' }, c.source === 'phone' ? 'from iPhone' : 'from PC'),
        el('span', {}, ago(c.ts)));
      if (c.kind === 'image') meta.append(el('span', {}, `${c.w}×${c.h}`));
      if (c.pinned) meta.append(el('span', { class: 'tag pin' }, 'Pinned'));
      if (c.to_phone) meta.append(el('span', {}, '✓ on iPhone'));
      body.append(meta);
      const acts = el('div', { class: 'acts' },
        el('button', { class: 'primary', onclick: () => send('copy', { id: c.id }) }, 'Copy'),
        el('button', { class: 'ghost', onclick: () => send('send_phone', { id: c.id }) }, 'Send to iPhone'),
        el('div', { class: 'row' },
          el('button', { class: 'ghost', title: c.pinned ? 'Unpin' : 'Pin (keep forever)', onclick: () => send('pin', { id: c.id, on: !c.pinned }) }, c.pinned ? 'Unpin' : 'Pin'),
          el('button', { class: 'danger', title: 'Delete', onclick: () => send('delete', { id: c.id }) }, '✕')));
      const card = el('div', { class: 'clip' }, body, acts);
      card.addEventListener('dblclick', () => send('copy', { id: c.id }));
      return card;
    }));
  }

  // ------------------------------------------------------------ logs
  const logFilter = () => $('log-filter').value;
  function logRow(r) {
    return el('div', { class: 'log ' + r.level }, el('time', {}, clock(r.t)), el('span', {}, r.msg));
  }
  function shown(r) { return logFilter() === 'all' || r.level === 'WARNING' || r.level === 'ERROR'; }
  function renderLogs() {
    const box = $('logs');
    box.replaceChildren(...logs.filter(shown).map(logRow));
    box.scrollTop = box.scrollHeight;
  }
  function appendLog(r) {
    if (!shown(r)) return;
    const box = $('logs');
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    box.append(logRow(r));
    if (atBottom) box.scrollTop = box.scrollHeight;
  }

  // ------------------------------------------------------------ events
  document.querySelectorAll('.tabs button').forEach((b) => b.addEventListener('click', () => {
    document.querySelectorAll('.tabs button').forEach((x) => x.classList.toggle('active', x === b));
    document.querySelectorAll('.panel').forEach((p) => p.classList.toggle('active', p.id === 'tab-' + b.dataset.tab));
    if (b.dataset.tab === 'logs') $('logs').scrollTop = $('logs').scrollHeight;
  }));
  $('mic-toggle').addEventListener('click', () => S && send('mic', { on: !S.mic.enabled }));
  $('gain').addEventListener('input', (e) => {
    $('gain-val').textContent = (+e.target.value).toFixed(1) + '×';
    send('gain', { value: +e.target.value });
  });
  $('get-cable').addEventListener('click', () => send('get_cable'));
  $('recheck').addEventListener('click', () => send('recheck_cable'));
  $('show-qr').addEventListener('click', () => { showQr = true; renderState(); });
  $('qr-host').addEventListener('change', (e) => { send('qr_host', { host: e.target.value }); e.target.blur(); });
  $('sync').addEventListener('change', (e) => send('sync', { on: e.target.checked }));
  $('clear-clips').addEventListener('click', () => send('clear'));
  $('log-filter').addEventListener('change', renderLogs);
  $('clear-logs').addEventListener('click', () => { logs = []; renderLogs(); send('clear_logs'); });
  $('open-log').addEventListener('click', () => send('open_log'));
  $('autostart').addEventListener('change', (e) => send('autostart', { on: e.target.checked }));
  $('startmin').addEventListener('change', (e) => send('start_minimized', { on: e.target.checked }));
  $('open-data').addEventListener('click', () => send('open_data'));
  $('forget').addEventListener('click', () => {
    if (confirm('Reset pairing? All phones will be disconnected and must scan the new QR code.')) send('forget');
  });
  // keep "x min ago" fresh
  setInterval(() => { if (S) renderState(); if (clips.length) renderClips(); }, 30000);

  connect();
})();
