(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);

  // ---------------------------------------------------------------- pairing
  const params = new URLSearchParams(location.search);
  let token = params.get('k');
  try {
    if (token) localStorage.setItem('pb_token', token);
    else token = localStorage.getItem('pb_token');
  } catch (_) {}

  function notice(title, text, button) {
    $('notice-title').textContent = title;
    $('notice-text').textContent = text;
    $('notice').classList.remove('hidden');
    $('app').classList.add('hidden');
    $('notice-btn').classList.toggle('hidden', !button);
  }
  function hideNotice() {
    $('notice').classList.add('hidden');
    $('app').classList.remove('hidden');
  }
  if (!token) {
    notice('Not connected yet', 'Open PhoneBridge on your PC and scan its QR code with the Camera app.');
    return;
  }
  const q = `?k=${encodeURIComponent(token)}`;
  const imgUrl = (id) => `/img/${id}${q}`;

  // All the ways to reach the PC (its .local name + every IP). If the PC's
  // address changes, the page finds it again on one of the others.
  let hosts = [];
  try { hosts = JSON.parse(localStorage.getItem('pb_hosts') || '[]'); } catch (_) {}
  if (params.get('hosts')) hosts = params.get('hosts').split(',').filter(Boolean);
  function saveHosts(list) {
    if (!Array.isArray(list) || !list.length) return;
    hosts = list;
    try { localStorage.setItem('pb_hosts', JSON.stringify(list)); } catch (_) {}
  }
  saveHosts(hosts);

  async function reachable(host) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 2500);
    try {
      const r = await fetch(`https://${host}:${location.port || 443}/check${q}`, { cache: 'no-store', signal: ctl.signal });
      return r.ok;
    } catch (_) {
      return false;
    } finally {
      clearTimeout(timer);
    }
  }
  let searching = false;
  async function findPcElsewhere() {
    if (searching) return false;
    searching = true;
    setConn('looking for PC…', false);
    try {
      const others = hosts.filter((h) => h !== location.hostname);
      const results = await Promise.all(others.map(async (h) => ((await reachable(h)) ? h : null)));
      const found = results.find(Boolean);
      if (found) {
        location.replace(`https://${found}:${location.port || 443}/${q}&hosts=${encodeURIComponent(hosts.join(','))}`);
        return true;
      }
    } finally {
      searching = false;
    }
    return false;
  }

  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});

  let toastTimer;
  function toast(msg) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove('show'), 1700);
  }
  function setConn(text, on) {
    $('conn').textContent = text;
    $('conn').className = 'pill' + (on ? ' on' : '');
  }

  // ---------------------------------------------------------------- connection
  let ws = null, stopped = false, retry = 500, lastTop = null, fails = 0;

  function connect() {
    stopped = false;
    hideNotice();
    setConn('connecting…', false);
    ws = new WebSocket(`wss://${location.host}/ws/phone${q}`);
    ws.binaryType = 'arraybuffer';
    ws.onopen = () => {
      retry = 500;
      fails = 0;
      if (micReady && ctx) ws.send(JSON.stringify({ type: 'micready', sampleRate: ctx.sampleRate }));
    };
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.type === 'hello') { setConn('● ' + m.pc, true); saveHosts(m.hosts); setItems(m.items, true); }
      else if (m.type === 'hosts') saveHosts(m.hosts);
      else if (m.type === 'items') setItems(m.items, false);
      else if (m.type === 'mic') { micOn = m.on; micStream = m.stream; renderMic(); }
      else if (m.type === 'sent') toast(m.ok ? 'Sent — paste it on the PC' : 'PC clipboard busy, try again');
    };
    ws.onclose = async (e) => {
      setConn('offline', false);
      micStream = false;
      renderMic();
      if (stopped) return;
      if (e.code === 4001) {
        stopped = true;
        releaseMic(false);
        notice('Disconnected', 'Your PC disconnected this iPhone.', true);
        return;
      }
      if (e.code === 4003 || (await isUnpaired())) {
        stopped = true;
        releaseMic(false);
        notice('Pairing was reset', 'Scan the new QR code shown in PhoneBridge on your PC.');
        return;
      }
      // can't reach the PC here twice in a row: maybe its address changed
      fails += 1;
      if (fails >= 2 && hosts.length > 1 && (await findPcElsewhere())) return;
      setConn(fails >= 2 ? 'PC not found — is PhoneBridge open?' : 'reconnecting…', false);
      setTimeout(connect, retry);
      retry = Math.min(retry * 2, 5000);
    };
  }
  async function isUnpaired() {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 2500);
    try { return (await fetch('/check' + q, { cache: 'no-store', signal: ctl.signal })).status === 403; }
    catch (_) { return false; }
    finally { clearTimeout(timer); }
  }
  const sendJson = (o) => ws && ws.readyState === 1 && ws.send(JSON.stringify(o));
  $('notice-btn').addEventListener('click', connect);

  // ---------------------------------------------------------------- clipboard
  let items = [];
  const URL_RE = /https?:\/\/[^\s<>"']+/i;

  function setItems(list, initial) {
    items = list;
    render();
    const top = items[0];
    if (!initial && top && top.id !== lastTop && top.source === 'pc') toast(top.kind === 'image' ? 'New image from PC' : 'New text from PC');
    lastTop = top && top.id;
  }

  function ago(ts) {
    const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
    if (s < 45) return 'just now';
    if (s < 3600) return Math.round(s / 60) + ' min ago';
    if (s < 86400) return Math.round(s / 3600) + ' h ago';
    return new Date(ts * 1000).toLocaleDateString();
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
    } catch (_) {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:fixed;opacity:0';
      document.body.appendChild(ta);
      ta.select();
      ta.setSelectionRange(0, text.length);
      document.execCommand('copy');
      ta.remove();
    }
    toast('Copied');
  }

  const files = new Map(); // prefetched images so Share works within the tap
  function prefetch(id) {
    if (files.has(id)) return;
    files.set(id, null);
    fetch(imgUrl(id)).then((r) => r.blob())
      .then((b) => files.set(id, new File([b], `pc-${id}.png`, { type: 'image/png' })))
      .catch(() => files.delete(id));
  }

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

  function render() {
    $('empty').classList.toggle('hidden', items.length > 0);
    $('feed').replaceChildren(...items.map((it, i) => {
      const card = el('div', { class: 'item' + (i === 0 ? ' latest' : '') });
      card.append(el('div', { class: 'meta' },
        el('span', {}, it.source === 'phone' ? 'from iPhone' : 'from PC'), el('span', {}, ago(it.ts))));
      const actions = el('div', { class: 'actions' });
      if (it.kind === 'text') {
        const txt = el('div', { class: 'text' }, it.text);
        txt.addEventListener('click', () => txt.classList.toggle('expanded'));
        card.append(txt);
        actions.append(el('button', { class: 'primary', onclick: () => copyText(it.text) }, 'Copy'));
        const m = it.text.match(URL_RE);
        if (m) actions.append(el('a', { href: m[0], target: '_blank', rel: 'noopener' }, 'Open link'));
      } else {
        prefetch(it.id);
        card.append(el('img', { src: imgUrl(it.id), alt: 'Image from PC' }));
        actions.append(el('button', {
          class: 'primary',
          onclick: () => {
            const f = files.get(it.id);
            if (f && navigator.canShare && navigator.canShare({ files: [f] })) navigator.share({ files: [f] }).catch(() => {});
            else window.open(imgUrl(it.id), '_blank');
          },
        }, 'Save / Share'));
        if (window.ClipboardItem && navigator.clipboard && navigator.clipboard.write) {
          actions.append(el('button', {
            onclick: () => navigator.clipboard.write([new ClipboardItem({
              'image/png': fetch(imgUrl(it.id)).then((r) => r.blob()),
            })]).then(() => toast('Image copied'), () => toast('Could not copy image')),
          }, 'Copy'));
        }
      }
      card.append(actions);
      return card;
    }));
  }
  setInterval(() => items.length && render(), 60000);

  function sendToPc(text) {
    if (!text || !text.trim()) return toast('Nothing to send');
    if (!ws || ws.readyState !== 1) return toast('Not connected to PC');
    sendJson({ type: 'send', text });
  }
  $('send-btn').addEventListener('click', () => { sendToPc($('send-text').value); $('send-text').value = ''; });
  $('paste-send').addEventListener('click', async () => {
    try { sendToPc(await navigator.clipboard.readText()); }
    catch (_) { toast('Long-press the box to paste, then Send'); $('send-text').focus(); }
  });

  // ---------------------------------------------------------------- microphone
  // The PC decides when the mic is on. iOS needs one tap to allow it; after
  // that the mic stays ready while this page is open.
  let micOn = false, micStream = false, micReady = false;
  let ctx = null, stream = null, wakeLock = null;

  function renderMic() {
    $('mic-ask').classList.toggle('hidden', !(micOn && !micReady));
    $('mic-live').classList.toggle('hidden', !(micReady && micStream));
    $('mic-idle').classList.toggle('hidden', !(micReady && !micStream));
    if (!micStream) $('meter').style.width = '0';
    if (micReady && micStream) keepAwake(); else letSleep();
  }

  async function keepAwake() {
    try { if (!wakeLock && 'wakeLock' in navigator) wakeLock = await navigator.wakeLock.request('screen'); } catch (_) {}
  }
  function letSleep() { try { wakeLock && wakeLock.release(); } catch (_) {} wakeLock = null; }

  async function allowMic() {
    try {
      ctx = new (window.AudioContext || window.webkitAudioContext)({ latencyHint: 'interactive' });
      await ctx.resume();
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      await ctx.audioWorklet.addModule('/static/worklet.js');
      const node = new AudioWorkletNode(ctx, 'pcm-sender');
      node.port.onmessage = (e) => {
        if (!micStream) return;
        $('meter').style.width = Math.min(100, e.data.level * 400) + '%';
        if (ws && ws.readyState === 1 && ws.bufferedAmount < 32000) ws.send(e.data.pcm);
      };
      ctx.createMediaStreamSource(stream).connect(node).connect(ctx.destination);
      stream.getAudioTracks()[0].addEventListener('ended', () => releaseMic(true));
      micReady = true;
      sendJson({ type: 'micready', sampleRate: ctx.sampleRate });
      renderMic();
    } catch (err) {
      releaseMic(false);
      toast(err && err.name === 'NotAllowedError'
        ? 'Mic blocked — allow it in Settings › Safari › Microphone'
        : 'Could not start the mic');
    }
  }

  function releaseMic(tell) {
    try { stream && stream.getTracks().forEach((t) => t.stop()); } catch (_) {}
    try { ctx && ctx.close(); } catch (_) {}
    stream = ctx = null;
    const was = micReady;
    micReady = false;
    if (tell && was) sendJson({ type: 'micgone' });
    renderMic();
  }

  $('mic-ask').addEventListener('click', allowMic);
  $('mic-stop').addEventListener('click', () => sendJson({ type: 'micstop' }));
  $('mic-release').addEventListener('click', () => releaseMic(true));

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return;
    if (ctx && ctx.state !== 'running') ctx.resume().catch(() => {});
    if (!stopped && (!ws || ws.readyState > 1)) connect();
    if (micReady && micStream) keepAwake();
  });

  connect();
})();
